"""Read the selected official Codex runtime's catalog; never start a thread."""
from __future__ import annotations
import contextlib
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time

VERSION = re.compile(r"\b(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)")
WINDOWS_DISCOVERY = r"""
$rows = @()
$ancestor = [int]$env:CODEX_WORKFLOW_CATALOG_PARENT_PID
for ($depth = 0; $ancestor -gt 0 -and $depth -lt 32; $depth++) {
    $process = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $ancestor) -ErrorAction Stop
    if (-not $process) { break }
    if ($process.Name -eq 'codex.exe') {
        if (-not $process.ExecutablePath) { throw 'Cannot inspect the current Codex runtime executable' }
        $rows += [pscustomobject]@{path=$process.ExecutablePath; priority=-1; observed=$true; parent=$true}
        break
    }
    if ($process.ParentProcessId -eq $ancestor) { break }
    $ancestor = [int]$process.ParentProcessId
}
$codexHome = $env:CODEX_HOME
if (-not $codexHome) { $codexHome = Join-Path $env:USERPROFILE '.codex' }
$desktop = (Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'OpenAI\Codex\bin').ToLowerInvariant()
$managed = @(
    (Join-Path $codexHome 'packages\app-server-daemon\releases').ToLowerInvariant(),
    (Join-Path $codexHome 'packages\standalone\releases').ToLowerInvariant()
)
Get-CimInstance Win32_Process -Filter "Name='codex.exe'" | ForEach-Object {
    $p = $_.ExecutablePath
    if ($p) {
        $lower = $p.ToLowerInvariant()
        if ($lower.StartsWith($desktop + '\') -and $lower -ne (Join-Path $desktop 'codex.exe')) {
            $rows += [pscustomobject]@{path=$p; priority=0; observed=$true}
        } else {
            foreach ($root in $managed) {
                if ($lower.StartsWith($root + '\')) {
                    $rows += [pscustomobject]@{path=$p; priority=1; observed=$true}
                }
            }
        }
    }
}
Get-ChildItem -Path (Join-Path $desktop '*\codex.exe') -ErrorAction SilentlyContinue | ForEach-Object {
    $rows += [pscustomobject]@{path=$_.FullName; priority=2; observed=$false}
}
foreach ($root in $managed) {
    Get-ChildItem -Path (Join-Path $root '*\bin\codex.exe') -ErrorAction SilentlyContinue | ForEach-Object {
        $rows += [pscustomobject]@{path=$_.FullName; priority=3; observed=$false}
    }
}
ConvertTo-Json -InputObject @($rows) -Compress
"""


def version(text):
    match = VERSION.search(text or "")
    if not match:
        raise ValueError("Codex runtime did not report a version")
    return match[1]


def matches_runtime(actual, expected):
    return not expected or actual == expected


def binary_version(path):
    result = subprocess.run([str(path), "--version"], capture_output=True, text=True,
                            encoding="utf-8", timeout=5, check=True,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    return version(result.stdout)


def choose_executable(candidates, expected_runtime=None, inspect=binary_version):
    """Only an observed runtime can satisfy a known director version."""
    parents = [candidate for candidate in candidates if candidate.get("parent")]
    if parents:
        candidates = parents  # an old parent cannot borrow a newer runtime's catalog
    verified, inspected = {}, {}
    for candidate in candidates:
        if expected_runtime and not candidate.get("observed"):
            continue
        path = str(candidate["path"])
        try:
            identity = os.path.normcase(path)
            if identity not in inspected:
                inspected[identity] = inspect(path)
            observed = inspected[identity]
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
        if not matches_runtime(observed, expected_runtime):
            continue
        row = (candidate["priority"], path, observed)
        previous = verified.get(os.path.normcase(path))
        if previous is None or row[0] < previous[0]:
            verified[os.path.normcase(path)] = row
    if not verified:
        raise ValueError("no verified official Codex executable for this runtime; pass --codex-executable")
    priority = min(x[0] for x in verified.values())
    best = [x for x in verified.values() if x[0] == priority]
    versions = {x[2] for x in best}
    if len(versions) != 1:
        raise ValueError("multiple official Codex runtime versions are possible; pass --codex-executable")
    _, path, observed = sorted(best)[0]
    return path, observed


def executable_path(executable="auto", expected_runtime=None, codex_home=None):
    if executable != "auto":
        path = Path(executable).expanduser()
        if not path.is_absolute() or not path.is_file():
            raise ValueError("catalog executable must be an existing absolute path")
        observed = binary_version(path)
        if not matches_runtime(observed, expected_runtime):
            raise ValueError("catalog executable does not match the director runtime")
        return str(path), observed, "explicit_executable"
    if os.name != "nt":
        raise ValueError("pass the official native --codex-executable on this platform")
    env = os.environ.copy()
    if codex_home:
        env["CODEX_HOME"] = str(codex_home)
    env["CODEX_WORKFLOW_CATALOG_PARENT_PID"] = str(os.getpid())
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", WINDOWS_DISCOVERY],
                            env=env, capture_output=True, text=True, encoding="utf-8",
                            timeout=15, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    candidates = json.loads(result.stdout)
    if not isinstance(candidates, list):
        raise ValueError("invalid official runtime discovery result")
    path, observed = choose_executable(candidates, expected_runtime)
    scope = "current_process_ancestry" if any(row.get("parent") for row in candidates) else "official_runtime_without_parent"
    return path, observed, scope


def read_catalog(executable="auto", *, codex_home, expected_runtime=None, timeout=30):
    """One bounded process, only initialize/config-read/model-list RPCs; no cache fallback."""
    binary, observed, scope = executable_path(executable, expected_runtime, codex_home)
    env = os.environ.copy()
    env["CODEX_HOME"] = str(codex_home)
    process = subprocess.Popen([binary, "app-server"], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               env=env, cwd=str(codex_home), text=True, encoding="utf-8",
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    messages = queue.Queue(maxsize=256)

    def receive():
        try:
            for line in process.stdout:
                if len(line) > 8 * 1024 * 1024:
                    messages.put(ValueError("oversized catalog response"), timeout=1)
                    return
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                messages.put(item, timeout=1)
        except (OSError, ValueError, queue.Full):
            pass
        finally:
            try:
                messages.put(None, timeout=1)
            except queue.Full:
                pass

    reader = threading.Thread(target=receive, name="codex-catalog-reader", daemon=True)
    reader.start()
    deadline = time.monotonic() + timeout
    request_id = 0

    def request(method, params):
        nonlocal request_id
        request_id += 1
        process.stdin.write(json.dumps({"id": request_id, "method": method, "params": params}) + "\n")
        process.stdin.flush()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError("native catalog request timed out")
            try:
                message = messages.get(timeout=remaining)
            except queue.Empty:
                raise ValueError("native catalog request timed out") from None
            if message is None:
                raise ValueError("native catalog process closed")
            if isinstance(message, Exception):
                raise message
            if message.get("id") == request_id:
                if "error" in message:
                    raise ValueError("native catalog RPC rejected " + method)
                return message["result"]

    try:
        initialized = request("initialize", {"clientInfo": {"name": "workflow-model-catalog", "version": "1.0"},
                                              "capabilities": {"experimentalApi": True}})
        reported = version(initialized.get("userAgent", ""))
        if reported != observed:
            raise ValueError("catalog runtime identity changed")
        process.stdin.write('{"method":"initialized","params":{}}\n')
        process.stdin.flush()
        config = request("config/read", {"includeLayers": False}).get("config", {})
        if config.get("model_provider") not in (None, "openai"):
            raise ValueError("latest_family requires the built-in OpenAI provider")
        models, cursor = [], None
        for _ in range(10):
            params = {"limit": 100}
            if cursor:
                params["cursor"] = cursor
            result = request("model/list", params)
            models.extend(result["data"])
            cursor = result.get("nextCursor")
            if not cursor:
                break
        if cursor or not models:
            raise ValueError("native model catalog is incomplete")
        return {"source": "native_model_list", "executable": binary, "runtime_version": observed,
                "provider": "openai", "runtime_scope": scope, "models": models}
    finally:
        with contextlib.suppress(OSError, ValueError):
            process.stdin.close()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                process.terminate()  # only the child this read-only request created
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(OSError):
                    process.kill()
                process.wait(timeout=3)
        finally:
            reader.join(timeout=2)
            with contextlib.suppress(OSError, ValueError):
                process.stdout.close()
