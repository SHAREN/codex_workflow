"""Offline, disposable CLI fixtures for benchmark_workflow.py synthetic."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PYTHON = [sys.executable, "-I", "-B"]
CASES = ("cold", "repeat_pass", "break", "repeat_failure", "repair", "fresh")
EXIT_CODES = (0, 0, 1, 1, 0, 0)


def execute(cwd: Path, args: list, expected: int = 0) -> bytes:
    # Never direct a fixture commit into an enclosing Git worktree or run global hooks.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "CODEX_"))}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0",
               CODEX_HOME=str(cwd / ".unused"))
    try:
        run = subprocess.run(args, cwd=cwd, env=env, capture_output=True, timeout=90)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("fixture command timed out") from error
    if run.returncode != expected:
        name = "git " + args[1] if args[0] == "git" else Path(args[3]).name
        hint = "; both commits must be present locally" if "archive" in args else ""
        raise RuntimeError(f"{name} exited {run.returncode}, expected {expected}{hint}")
    return run.stdout


def snapshot(directory: Path, sha: str) -> Path:
    data = execute(ROOT, ["git", "--no-replace-objects", "archive", "--format=zip", sha,
                          "codex_workflow"])
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        archive.extractall(directory)
    return directory / "codex_workflow"


def trial(root: Path, runtime: Path, fixture: Path, sha: str) -> dict:
    shutil.copytree(fixture, root / "package")
    execute(root, ["git", "init", "-q"])
    execute(root, ["git", "add", "package"])
    execute(root, ["git", "-c", "user.name=Fixture", "-c", "user.email=bench@example.invalid",
                   "commit", "-qm", "synthetic input"])
    target = root / "package" / "operate" / "VERSION"
    original = target.read_bytes()
    check = [*PYTHON, runtime / "workflow.py", "validate", "--package-root", "package", "--json"]
    helper = runtime / "check_evidence.py"
    strategy = "direct"
    if helper.exists():
        strategy = "ensure" if b"ensure" in execute(root, [*PYTHON, helper, "--help"]) else "inspect"
    common = ["--root", ".", "--evidence-dir", "evidence", "--check", "package"]
    options = [*common, "--inputs-complete", "--tool-version", "python=" + platform.python_version(),
               "--dependency", "runtime=" + sha]
    calls = 0
    elapsed = {}
    decisions = []
    for case, code in zip(CASES, EXIT_CODES):
        if case == "break":
            target.write_bytes(b"invalid\n")
        if case == "repair":
            target.write_bytes(original)
        start = time.perf_counter()
        calls += 1
        decision = "ran"
        if strategy == "direct":
            payload = json.loads(execute(root, check, code))
        else:
            if strategy == "ensure":
                fresh = ["--fresh-required"] if case == "fresh" else []
                reply = json.loads(execute(root, [*PYTHON, helper, "ensure", *options,
                                                  *fresh, "--", *check], code))
                decision = reply["decision"]
                record = reply.get("prior", reply)
            else:
                # The older two-step interface can already reuse prior results.
                reply = {"decision": "run"}
                if case not in ("cold", "fresh"):
                    reply = json.loads(execute(root, [*PYTHON, helper, "inspect", *options,
                                                      "--", *check]))
                    calls += int(reply["decision"] == "run")
                if reply["decision"] == "reuse":
                    decision = "reused"
                    record = reply["prior"]
                else:
                    log = "evidence/" + case + ".log"
                    record = json.loads(execute(root, [*PYTHON, helper, "run", *options,
                                                       "--log", log, "--", *check], code))
            if record["exit_code"] != code or record["outcome"] != ("failed" if code else "passed"):
                raise RuntimeError(f"{case}: evidence lost the original command outcome")
            payload = json.loads((root / record["log"]["path"]).read_bytes())
        elapsed[case] = (time.perf_counter() - start) * 1000
        decisions.append(decision)
        if code:
            if "invalid package VERSION" not in payload.get("error", ""):
                raise RuntimeError(f"{case}: unexpected failure reason")
        elif payload.get("valid") is not True or payload.get("version") != original.decode().strip():
            raise RuntimeError(f"{case}: package not accepted")
        if strategy != "direct" and case in ("repeat_failure", "fresh"):
            start = time.perf_counter()
            gate = json.loads(execute(root, [*PYTHON, helper, "gate", *common], 4 if code else 0))
            elapsed["gate_" + case] = (time.perf_counter() - start) * 1000
            if gate["status"] != ("blocked" if code else "complete"):
                raise RuntimeError(f"{case}: unexpected gate status")
    expected = ["reused" if strategy != "direct" and case.startswith("repeat") else "ran"
                for case in CASES]
    if decisions != expected:
        raise RuntimeError("unexpected reuse, invalidation or mandatory-fresh behavior")
    if helper.exists() and len(list((root / "evidence").glob("*.log"))) != decisions.count("ran"):
        raise RuntimeError("check decisions disagree with saved logs")
    elapsed["requests_with_gates"] = sum(elapsed.values())
    elapsed["requests"] = sum(elapsed[key] for key in CASES)
    return {"strategy": strategy, "request_cli_calls": calls,
            "validation_runs": decisions.count("ran"), "reused": decisions.count("reused"),
            "gate_calls": sum(key.startswith("gate_") for key in elapsed), "ms": elapsed}


def reporter(root: Path, package: Path) -> dict:
    """Compare counting on a fixed synthetic replay; this is not a usage measurement."""
    root.mkdir()
    t = "2026-01-01T00:00:0{}Z"
    parent = None
    for i, (role, n) in enumerate((("main", 100), ("worker", 30), ("archivist", 20))):
        meta = {"id": role, "timestamp": t.format(i)}
        if i:
            meta["source"] = {"subagent": {"thread_spawn": {
                "parent_thread_id": "main", "agent_role": role, "agent_path": role}}}
        own = {"timestamp": t.format(i), "type": "event_msg", "event_id": f"event-{i}",
               "payload": {"type": "token_count", "info": {"last_token_usage": {
                   "input_tokens": n, "cached_input_tokens": n // 2, "output_tokens": 1}}}}
        records = [{"type": "session_meta", "payload": meta}]
        if i:
            records.append(parent)
        else:
            parent = own
        records.append(own)
        (root / f"{role}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records),
                                            encoding="utf-8")
    script = package / "skills" / "deployment-token-report" / "scripts" / "report_tokens.py"
    command = [*PYTHON, script, "--deployment-id", "fixture", "--sessions-root", root,
               "--root-session-id", "main", "--start-time", t.format(0), "--end-time",
               t.format(3), "--format", "json"]
    table = json.loads(execute(root, command))
    total = sum(row["input_tokens"] for row in table["rows"])
    own = None
    if b"--profile" in execute(root, [*PYTHON, script, "--help"]):
        profile = json.loads(execute(root, [*command, "--profile"]))
        own = profile["totals"]["own_input_tokens"]
        if own != 150 or profile["totals"]["raw_input_tokens"] != 350:
            raise RuntimeError("generated replay was not separated from own usage")
    return {"plain_table_input": total, "profile_own_input": own}


def benchmark(before: str, after: str, runs: int) -> dict:
    if before == after or not all(re.fullmatch("[0-9a-f]{40}", sha) for sha in (before, after)):
        raise ValueError("use two distinct full lowercase trusted local commit IDs")
    if runs < 1:
        raise ValueError("--runs must be positive")
    result = {"kind": "synthetic CLI work; no model, subscription or quota measurement",
              "python": platform.python_version(), "platform": platform.system(),
              "git": execute(ROOT, ["git", "--version"]).decode().strip(),
              "runs_per_arm": runs, "expected_exit_codes": dict(zip(CASES, EXIT_CODES)),
              "acceptance": "passed", "reporter_fixture": {"own_input": 150, "raw_input": 350}}
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".bench-") as directory:
        base = Path(directory)
        pins = {"before": before, "after": after}
        packages = {side: snapshot(base / side, sha) for side, sha in pins.items()}
        samples = {side: [] for side in pins}
        for i in range(runs):
            for side in (reversed(pins) if i % 2 else pins):
                samples[side].append(trial(base / f"{side}-{i}", packages[side] / "runtime",
                                           packages["after"], pins[side]))
        for side, rows in samples.items():
            times = [row.pop("ms") for row in rows]
            if any(row != rows[0] for row in rows):
                raise RuntimeError("non-repeatable check decisions")
            result[side] = {"revision": pins[side], **rows[0],
                            "median_ms": {k: round(statistics.median(t[k] for t in times), 2)
                                          for k in times[0]}}
            result["reporter_fixture"][side] = reporter(base / ("report-" + side), packages[side])
    return result
