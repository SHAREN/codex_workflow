"""Read a compact task snapshot from local Git and recorded check/PR evidence."""

from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

from runtime import check_evidence


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _timestamp(value: object) -> str | None:
    if isinstance(value, (int, float)) and value > 0:
        try:
            return datetime.fromtimestamp(value, timezone.utc).isoformat(
                timespec="seconds"
            ).replace("+00:00", "Z")
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace(
            "+00:00", "Z"
        )
    return None


def _display_path(path: Path, root: Path) -> str:
    resolved = path.expanduser().resolve(strict=False)
    try:
        return resolved.relative_to(root.resolve(strict=False)).as_posix()
    except ValueError:
        return str(resolved)


def _git(root: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(root), *arguments],
        check=True,
        capture_output=True,
        timeout=20,
    )


def _read_checkout(project: Path) -> dict[str, object]:
    try:
        root = Path(os.fsdecode(_git(project, "rev-parse", "--show-toplevel").stdout.strip())).resolve()
        revision = _git(root, "rev-parse", "--verify", "HEAD").stdout.decode("ascii").strip()
        branch = os.fsdecode(_git(root, "branch", "--show-current").stdout.strip())
        status = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all").stdout
    except (OSError, UnicodeError, subprocess.SubprocessError, ValueError):
        return {
            "state": "unknown",
            "source": "git",
            "observed_at": _now(),
            "reason": "Git checkout state could not be read",
        }

    changes = [os.fsdecode(item) for item in status.split(b"\0") if item]
    return {
        "state": "available",
        "source": "git",
        "observed_at": _now(),
        "root": str(root),
        "branch": branch or "detached",
        "revision": revision,
        "dirty": bool(changes),
        "changed_files": changes[:25],
        "changed_files_truncated": len(changes) > 25,
    }


def _first_json(text: str) -> dict[str, object] | None:
    decoder = json.JSONDecoder()
    for offset, character in enumerate(text):
        if character != "{":
            continue
        try:
            value, _end = decoder.raw_decode(text[offset:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _read_gitnexus(root: Path) -> dict[str, object]:
    candidates = [shutil.which("gitnexus"), shutil.which("gitnexus.ps1")]
    executable = next(
        (candidate for candidate in candidates if candidate and not candidate.lower().endswith((".cmd", ".bat"))),
        None,
    )
    if os.name == "nt" and executable is None and candidates[0]:
        candidate = Path(candidates[0])
        powershell_script = candidate.with_suffix(".ps1")
        if powershell_script.is_file():
            executable = str(powershell_script)
    if not executable:
        return {
            "state": "unknown",
            "source": "gitnexus status --json",
            "observed_at": _now(),
            "reason": "GitNexus launcher format is unsupported"
            if any(candidates)
            else "GitNexus CLI is unavailable",
        }

    command = [executable, "status", "--json"]
    if os.name == "nt" and executable.lower().endswith(".ps1"):
        powershell = shutil.which("pwsh") or shutil.which("powershell")
        if not powershell:
            return {
                "state": "unknown",
                "source": "gitnexus status --json",
                "observed_at": _now(),
                "reason": "PowerShell is unavailable for the GitNexus launcher",
            }
        command = [powershell, "-NoLogo", "-NoProfile", "-File", executable, "status", "--json"]
    try:
        result = subprocess.run(
            command,
            cwd=root,
            check=False,
            capture_output=True,
            timeout=45,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return {
            "state": "unknown",
            "source": "gitnexus status --json",
            "observed_at": _now(),
            "reason": "GitNexus status could not be read",
        }
    payload = _first_json(result.stdout)
    if result.returncode != 0 or payload is None:
        return {
            "state": "unknown",
            "source": "gitnexus status --json",
            "observed_at": _now(),
            "reason": "GitNexus returned no usable status",
        }

    index = payload.get("index") if isinstance(payload.get("index"), dict) else {}
    current = payload.get("current") if isinstance(payload.get("current"), dict) else {}
    status = payload.get("status")
    indexed_revision = index.get("commit")
    current_revision = current.get("commit")
    freshness = (
        "current"
        if status == "up-to-date"
        else "stale"
        if status == "stale"
        or (indexed_revision and current_revision and indexed_revision != current_revision)
        else "unknown"
    )
    return {
        "state": "available" if index else "unknown",
        "source": "gitnexus status --json",
        "observed_at": _now(),
        "status": status or payload.get("error") or "unknown",
        "freshness": freshness,
        "indexed_revision": indexed_revision,
        "current_revision": current_revision,
    }


def _read_checks(evidence_dir: Path, root: Path, checkout: dict[str, object]) -> dict[str, object]:
    source = _display_path(evidence_dir, root)
    if not evidence_dir.is_dir():
        return {
            "state": "unknown",
            "source": source,
            "reason": "check evidence directory is missing",
            "results": [],
        }

    latest: dict[str, tuple[str, Path, dict[str, object]]] = {}
    invalid = 0
    for path in sorted(evidence_dir.glob("*.json")):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            invalid += 1
            continue
        if (
            not isinstance(value, dict)
            or value.get("schema_version") != 1
            or not isinstance(value.get("check"), str)
            or not isinstance(value.get("finished_at"), str)
        ):
            invalid += 1
            continue
        check = value["check"]
        candidate = (value["finished_at"], path, value)
        if check not in latest or candidate[:2] > latest[check][:2]:
            latest[check] = candidate

    if not latest:
        result: dict[str, object] = {
            "state": "unknown",
            "source": source,
            "reason": "no valid check records were found",
            "results": [],
        }
        if invalid:
            result["invalid_records"] = invalid
        return result

    head = checkout.get("revision")
    dirty = checkout.get("dirty") is True
    results: list[dict[str, object]] = []
    for check, (finished_at, path, record) in sorted(latest.items()):
        revision = record.get("revision")
        inputs = record.get("inputs")
        binding = inputs.get("cleanup_for") if isinstance(inputs, dict) else None
        target = binding.get("check") if isinstance(binding, dict) else None
        attempt = latest.get(target) if isinstance(target, str) else None
        if not isinstance(head, str) or not isinstance(revision, str):
            freshness = "unknown"
        elif revision != head:
            freshness = "stale"
        elif binding is not None and (
            not attempt or binding != check_evidence.attempt_reference(attempt[1], attempt[2])
        ):
            freshness = "stale"
        elif (
            dirty
            or record.get("reusable") is not True
            or record.get("stable_during_run") is not True
            or record.get("coverage_complete") is not True
        ):
            freshness = "unknown"
        else:
            freshness = "revision_matches"
        results.append(
            {
                "check": check,
                "outcome": record.get("outcome", "unknown"),
                "exit_code": record.get("exit_code"),
                "revision": revision,
                "revision_matches_checkout": revision == head if isinstance(head, str) else None,
                "freshness": freshness,
                "finished_at": finished_at,
                "duration_ms": record.get("duration_ms"),
                "record": _display_path(path, root),
                "log": (record.get("log") or {}).get("path")
                if isinstance(record.get("log"), dict)
                else None,
            }
        )
    result = {
        "state": "available",
        "source": source,
        "results": results,
    }
    if invalid:
        result["invalid_records"] = invalid
    return result


def _read_cleanup(
    evidence_dir: Path,
    root: Path,
    checkout: dict[str, object],
    check_id: str | None,
    cleanup_for: str | None = None,
) -> dict[str, object]:
    source = _display_path(evidence_dir, root)
    if not check_id:
        return {
            "state": "unknown",
            "check_id": None,
            "status": "unknown",
            "freshness": "unknown",
            "source": source,
            "observed_at": None,
            "reason": "exact cleanup check ID was not provided",
        }
    try:
        summary, _status = check_evidence.gate_check(
            argparse.Namespace(
                root=root, evidence_dir=evidence_dir,
                checks=[check_id, cleanup_for] if cleanup_for is not None else [check_id],
                require_cleanup=[f"{check_id}={cleanup_for}"] if cleanup_for is not None else [],
            )
        )
        result = summary["checks"][0]
    except (OSError, ValueError, KeyError, TypeError):
        return {
            "state": "unknown",
            "check_id": check_id,
            "status": "unknown",
            "freshness": "unknown",
            "source": source,
            "observed_at": None,
            "reason": "cleanup evidence could not be read",
        }

    status = result.get("status", "unknown")
    record_ref = result.get("record")
    if status == "missing" or not isinstance(record_ref, str):
        return {
            "state": "unknown",
            "check_id": check_id,
            "status": "missing",
            "freshness": "unknown",
            "source": source,
            "observed_at": None,
            "reason": result.get("reason", "no evidence"),
        }

    record_path = Path(record_ref)
    if not record_path.is_absolute():
        record_path = root / record_path
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        record = None
    if not isinstance(record, dict) or record.get("check") != check_id:
        return {
            "state": "unknown",
            "check_id": check_id,
            "status": "unknown",
            "freshness": "unknown",
            "source": source,
            "observed_at": None,
            "reason": "exact cleanup check record is unavailable",
        }

    revision = record.get("revision")
    current_revision = checkout.get("revision")
    freshness = (
        "current"
        if status == "passed"
        else "stale"
        if status == "stale"
        or (
            isinstance(revision, str)
            and isinstance(current_revision, str)
            and revision != current_revision
        )
        else "unknown"
    )
    return {
        "state": "available",
        "check_id": check_id,
        "status": status,
        "freshness": freshness,
        "revision": revision,
        "revision_matches_checkout": revision == current_revision
        if isinstance(current_revision, str)
        else None,
        "source": _display_path(record_path, root),
        "observed_at": _timestamp(record.get("finished_at")),
        "reason": result.get("reason"),
        "exit_code": record.get("exit_code"),
        "log": record.get("log"),
    }


def _readonly_db(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.expanduser().resolve().as_uri() + "?mode=ro", uri=True, timeout=2)


def _read_merge_task(database: Path | None, task_id: str | None, checkout: dict[str, object]) -> dict[str, object]:
    if database is None:
        return {"state": "unknown", "source": None, "reason": "merge task database was not provided"}
    if not database.is_file():
        return {"state": "unknown", "source": str(database), "reason": "merge task database is missing"}
    if not task_id:
        return {"state": "unknown", "source": str(database), "reason": "--task is required with --merge-db"}

    try:
        with closing(_readonly_db(database)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "merge_tasks" not in tables:
                return {"state": "unknown", "source": str(database), "reason": "merge task table is missing"}
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM merge_tasks WHERE task=?", (task_id,)).fetchone()
    except (OSError, sqlite3.Error, ValueError):
        return {"state": "unknown", "source": str(database), "reason": "merge task database could not be read"}
    if row is None:
        return {"state": "unknown", "source": str(database), "reason": "task is not bound to a pull request"}

    task = dict(row)
    bound_head = task.get("head")
    current_head = checkout.get("revision")
    observed_at = _timestamp(task.get("observed"))
    required_checks = ["pr-preflight"]
    checks_state = "aggregate_only" if task.get("status") else "unknown"
    if isinstance(task.get("required_checks"), str):
        try:
            checks = json.loads(task["required_checks"])
            if isinstance(checks, list) and all(isinstance(item, str) for item in checks):
                required_checks = checks
            else:
                checks_state = "unknown"
        except json.JSONDecodeError:
            checks_state = "unknown"
    freshness = (
        "stale"
        if isinstance(bound_head, str) and isinstance(current_head, str) and bound_head != current_head
        else "unknown"
        if not observed_at or not isinstance(bound_head, str)
        else "cached"
    )
    status = task.get("status")
    state = (
        "pending"
        if not status or not observed_at
        else "failed"
        if status in {"PREFLIGHT_FAILED", "CONFLICT", "CLOSED", "MERGE_UNVERIFIED"}
        else "unknown"
        if status == "EVIDENCE_UNAVAILABLE"
        else "recorded"
    )
    return {
        "state": state,
        "source": str(database),
        "task": task_id,
        "repository": task.get("repo"),
        "pull_request": task.get("pr"),
        "bound_revision": bound_head,
        "checkout_revision_matches": bound_head == current_head if isinstance(current_head, str) else None,
        "freshness": freshness,
        "status": status or "pending",
        "detail": task.get("detail"),
        "required_checks": required_checks,
        "required_checks_state": checks_state,
        "observed_at": observed_at,
    }


def _read_queue(database: Path | None, pull_request: dict[str, object]) -> dict[str, object]:
    if database is None:
        return {"state": "unknown", "source": None, "reason": "Mergify snapshot database was not provided"}
    if not database.is_file():
        return {"state": "unknown", "source": str(database), "reason": "Mergify snapshot database is missing"}
    repository = pull_request.get("repository")
    number = pull_request.get("pull_request")
    if not repository or not number:
        return {"state": "unknown", "source": str(database), "reason": "pull request binding is unavailable"}
    try:
        with closing(_readonly_db(database)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "snapshots" not in tables:
                return {"state": "unknown", "source": str(database), "reason": "snapshot table is missing"}
            row = db.execute(
                "SELECT data FROM snapshots WHERE repo=? AND pr=?",
                (repository, number),
            ).fetchone()
    except (OSError, sqlite3.Error, ValueError):
        return {"state": "unknown", "source": str(database), "reason": "Mergify snapshot database could not be read"}
    if row is None:
        return {"state": "unknown", "source": str(database), "reason": "no saved Mergify snapshot was found"}
    try:
        snapshot = json.loads(row[0])
    except (TypeError, json.JSONDecodeError):
        return {"state": "unknown", "source": str(database), "reason": "saved Mergify snapshot is invalid"}
    if not isinstance(snapshot, dict):
        return {"state": "unknown", "source": str(database), "reason": "saved Mergify snapshot is invalid"}

    expected_head = pull_request.get("bound_revision")
    observed_at = next(
        (_timestamp(snapshot.get(key)) for key in ("observed_at", "observed", "captured_at", "timestamp") if snapshot.get(key) is not None),
        None,
    )
    snapshot_head = snapshot.get("head")
    freshness = (
        "stale"
        if isinstance(snapshot_head, str) and isinstance(expected_head, str) and snapshot_head != expected_head
        else "cached"
        if observed_at and isinstance(snapshot_head, str) and snapshot_head == expected_head
        else "unknown"
    )
    return {
        "state": "recorded" if freshness == "cached" else freshness,
        "source": str(database),
        "status": snapshot.get("status", "unknown"),
        "reason": snapshot.get("reason"),
        "snapshot_revision": snapshot_head,
        "expected_revision": expected_head,
        "freshness": freshness,
        "observed_at": observed_at,
    }


def build_status(
    project: Path,
    *,
    evidence_dir: Path | None = None,
    merge_db: Path | None = None,
    queue_db: Path | None = None,
    task_id: str | None = None,
    cleanup_check_id: str | None = None,
    cleanup_for: str | None = None,
) -> dict[str, object]:
    checkout = _read_checkout(project.expanduser().resolve())
    root = Path(str(checkout.get("root", project.expanduser().resolve())))
    checks_path = evidence_dir or root / ".task" / "check-evidence"
    checks = _read_checks(checks_path.expanduser().resolve(strict=False), root, checkout)
    cleanup = _read_cleanup(
        checks_path.expanduser().resolve(strict=False), root, checkout, cleanup_check_id, cleanup_for
    )
    pull_request = _read_merge_task(merge_db, task_id, checkout)
    queue = _read_queue(queue_db, pull_request)
    return {
        "generated_at": _now(),
        "read_only": True,
        "github_polled": False,
        "github_mutated": False,
        "checkout": checkout,
        "gitnexus": _read_gitnexus(root),
        "checks": checks,
        "cleanup": cleanup,
        "pull_request": pull_request,
        "mergify_queue": queue,
        "merge_readiness": {
            "state": "unknown",
            "reason": "this snapshot does not refresh GitHub or decide merge eligibility",
        },
    }


def register_parser(commands: argparse._SubParsersAction) -> None:
    cli = commands.add_parser("task-status", help="show a read-only task and PR snapshot")
    cli.add_argument("--project", type=Path, default=Path.cwd())
    cli.add_argument("--evidence-dir", type=Path)
    cli.add_argument("--merge-db", type=Path)
    cli.add_argument("--queue-db", type=Path)
    cli.add_argument("--task")
    cli.add_argument("--cleanup-check-id", help="exact cleanup check ID from check evidence")
    cli.add_argument("--cleanup-for", metavar="TEST", help="require cleanup for the latest TEST attempt")


def run(args: argparse.Namespace) -> int:
    result = build_status(
        args.project,
        evidence_dir=args.evidence_dir,
        merge_db=args.merge_db,
        queue_db=args.queue_db,
        task_id=args.task,
        cleanup_check_id=args.cleanup_check_id,
        cleanup_for=getattr(args, "cleanup_for", None),
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--evidence-dir", type=Path)
    parser.add_argument("--merge-db", type=Path)
    parser.add_argument("--queue-db", type=Path)
    parser.add_argument("--task")
    parser.add_argument("--cleanup-check-id")
    parser.add_argument("--cleanup-for")
    raise SystemExit(run(parser.parse_args()))
