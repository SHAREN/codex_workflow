"""Read-only, bounded Codex worker event observer. Never sends a turn or a message."""
from __future__ import annotations

import argparse
import collections
import dataclasses
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
MAX_LINE = 16 * 1024 * 1024
MAX_INITIAL = 128 * 1024 * 1024
MAX_BATCH = 32 * 1024 * 1024
MAX_COMMANDS = 1024
MAX_RESPONSE_IDS = 8192
BUDGET_RESPONSES = 120
BUDGET_SECONDS = 3600


class ObservationError(ValueError):
    """Observation cannot be trusted; use native lifecycle tools."""


def ident(value):
    if not isinstance(value, str) or not UUID.fullmatch(value):
        raise ObservationError("expected UUID")
    return value.lower()


def timestamp(value):
    if not isinstance(value, str):
        raise ObservationError("missing timestamp")
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ObservationError("timestamp needs timezone")
    return parsed.timestamp()


@dataclasses.dataclass
class Worker:
    thread: str
    parent: str
    since: float
    expected_turn: str | None = None
    turn: str | None = None
    status: str = "not_observed"
    last_activity: float | None = None
    started: float | None = None
    model: str | None = None
    role: str | None = None
    running: set = dataclasses.field(default_factory=set)
    failures: collections.Counter = dataclasses.field(default_factory=collections.Counter)
    commands: int = 0
    failed_commands: int = 0
    metadata_seen: bool = False
    observed: int = 0
    responses: int = 0
    response_ids: set = dataclasses.field(default_factory=set)
    completed_ids: set = dataclasses.field(default_factory=set)
    terminal_at: float | None = None
    error_count: int = 0
    uncertainty: bool = False

    def apply(self, record):
        kind = record.get("type")
        p = record.get("payload")
        if not isinstance(p, dict):
            return
        if kind == "session_meta":
            if ident(p.get("id")) != self.thread or ident(p.get("parent_thread_id")) != self.parent:
                raise ObservationError("worker identity or parent mismatch")
            self.role = p.get("agent_role")
            self.metadata_seen = True
            return
        if not self.metadata_seen:
            raise ObservationError("worker metadata absent")
        ts = timestamp(record.get("timestamp"))
        if ts < self.since:
            return
        event = p.get("type")
        turn = p.get("turn_id")
        if kind == "event_msg" and event == "task_started":
            turn = ident(turn)
            if self.expected_turn and turn != self.expected_turn:
                return
            if self.turn == turn:
                return
            # A later reuse must not overwrite an already-observed assignment.
            if self.turn is not None:
                self.uncertainty = True
                return
            self.turn = turn
            self.status = "active"
            self.started = self.last_activity = ts
            return
        if self.turn is None or self.status != "active":
            return
        if turn is not None and turn != self.turn:
            return
        if kind == "turn_context":
            if turn == self.turn:
                model = p.get("model")
                if isinstance(model, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", model):
                    self.model = model
            return
        if kind == "token_usage_record" and turn == self.turn:
            response_id = p.get("response_id")
            if isinstance(response_id, str):
                if response_id in self.response_ids:
                    return
                if len(self.response_ids) >= MAX_RESPONSE_IDS:
                    self.uncertainty = True
                    return
                self.response_ids.add(response_id)
            self.responses += 1
            self.last_activity = max(self.last_activity or ts, ts)
            self.observed += 1
            return
        if kind != "event_msg":
            return
        if event in ("task_complete", "turn_aborted") and turn == self.turn:
            self.status = "completed" if event == "task_complete" else "aborted"
            self.terminal_at = self.last_activity = ts
            self.running.clear()
            return
        if event == "error":
            self.error_count += 1
            return  # Non-terminal errors are not proof of failure.
        if turn != self.turn:
            return
        if event not in ("item_started", "item_completed"):
            return
        item = p.get("item")
        if not isinstance(item, dict):
            return
        typ = item.get("type")
        item_id = item.get("id")
        if event == "item_completed" and isinstance(item_id, str):
            if item_id in self.completed_ids:
                return
            if len(self.completed_ids) >= MAX_RESPONSE_IDS:
                self.uncertainty = True
                return
            self.completed_ids.add(item_id)
        if typ == "CommandExecution" and isinstance(item_id, str):
            if event == "item_started":
                if len(self.running) >= MAX_COMMANDS:
                    self.uncertainty = True
                else:
                    self.running.add(item_id)
            else:
                self.running.discard(item_id)
                self.commands += 1
                code = item.get("exit_code")
                cmd = item.get("command")
                # Hash commands and cwd in RAM only; never export command text/hash.
                key = (hashlib.sha256(json.dumps([cmd, item.get("cwd")],
                       ensure_ascii=False).encode("utf-8")).digest()
                       if isinstance(cmd, (list, str)) else None)
                if isinstance(code, int) and not isinstance(code, bool) and code != 0:
                    self.failed_commands += 1
                    if key is not None and (key in self.failures or len(self.failures) < MAX_COMMANDS):
                        self.failures[key] += 1
                elif code == 0 and key is not None:
                    # An unrelated successful read does not fix a failed build.
                    self.failures.pop(key, None)
        if event == "item_completed" and typ == "FileChange" and item.get("status") == "completed":
            self.failures.clear()
        if typ in ("CommandExecution", "FileChange", "McpToolCall", "SubAgentActivity", "AgentMessage"):
            self.last_activity = max(self.last_activity or ts, ts)
            self.observed += 1

    def report(self, now, stale_after, repeat_threshold):
        idle = max(0, int(now - self.last_activity)) if self.last_activity is not None else None
        repeat = max(self.failures.values(), default=0)
        signal = None
        if self.uncertainty:
            signal = "observation_uncertain"
        elif self.status == "aborted":
            signal = "aborted"
        elif self.status == "active":
            if repeat >= repeat_threshold:
                signal = "repeated_failure_review"
            elif idle is not None and idle >= stale_after and not self.running:
                signal = "inactivity_review"
        elapsed = max(0, int((self.terminal_at or now) - self.started)) if self.started is not None else None
        budget_due = self.status == "active" and (self.responses >= BUDGET_RESPONSES or
                      (elapsed is not None and elapsed >= BUDGET_SECONDS))
        # Budget is advisory, not a reason to interrupt a productive worker.
        checkpoint = max(self.responses // BUDGET_RESPONSES, (elapsed or 0) // BUDGET_SECONDS)
        # Separate exact Luna milestones from the generic 120-response budget.
        luna = None
        try:
            from .model_family import is_luna_model
        except ImportError:
            from model_family import is_luna_model
        if self.role in ("explorer", "default_executor") and is_luna_model(self.model) and self.turn and not self.uncertainty:
            try:
                try:
                    from . import orchestration as _routing
                    from . import luna_checkpoint_guard as _guard
                except ImportError:
                    import orchestration as _routing
                    import luna_checkpoint_guard as _guard
                review = _guard.load(_guard.review_path({"parent": self.parent, "worker": self.thread, "turn": self.turn}, _guard.STATE))
                last = review.get("checkpoint", 0)
                if type(last) is not int or not 0 <= last <= self.responses:
                    raise ValueError("review counter mismatch")
                luna = _routing.luna_checkpoint(native_role=self.role, luna_iterations=self.responses, last_reviewed_iterations=last)
                luna["assessment_action"] = review.get("action")
                if review.get("action") in ("escalate", "complete", "external_blocker"):
                    luna["review_due"] = False
            except (OSError, ValueError, TypeError, ImportError, KeyError):
                luna = {"review_due": True, "reason": "luna_checkpoint_evidence_unavailable"}
        return {"worker": self.thread, "turn": self.turn, "status": self.status,
                "role": self.role, "luna_checkpoint": luna,
                "luna_checkpoint_due": bool(luna and luna.get("review_due")),
                "model": self.model, "idle_seconds": idle, "elapsed_seconds": elapsed,
                "last_activity_utc": (dt.datetime.fromtimestamp(self.last_activity, dt.timezone.utc).isoformat()
                                      if self.last_activity is not None else None),
                "observed_events": self.observed, "model_responses": self.responses,
                "budget_review_due": budget_due, "budget_checkpoint": checkpoint,
                "commands": self.commands,
                "failed_commands": self.failed_commands, "repeated_failures": repeat,
                "running_commands_observed": len(self.running),
                "nonterminal_errors": self.error_count, "signal": signal,
                "delivery_key": f"{self.thread}:{self.turn}:{signal or self.status}"}


class Tail:
    """Incremental reader: keep incomplete trailing records for the next poll."""
    def __init__(self, path, worker):
        self.path = path
        self.worker = worker
        self.offset = 0
        self.identity = None

    def poll(self, *, max_bytes=MAX_BATCH):
        st = self.path.stat()
        key = (st.st_dev, st.st_ino)
        if self.identity is None:
            self.identity = key
            if st.st_size > MAX_INITIAL:
                raise ObservationError("initial log exceeds bounded read limit")
        if key != self.identity or st.st_size < self.offset:
            raise ObservationError("log replaced or truncated")
        consumed = 0
        with self.path.open("rb") as f:
            f.seek(self.offset)
            while consumed < max_bytes and self.offset < st.st_size:
                raw = f.readline(MAX_LINE + 1)
                if not raw:
                    break
                if len(raw) > MAX_LINE:
                    raise ObservationError("log record exceeds bounded read limit")
                if not raw.endswith(b"\n"):
                    break
                try:
                    record = json.loads(raw)
                    if not isinstance(record, dict):
                        raise ObservationError("invalid log record")
                    self.worker.apply(record)
                except (ValueError, TypeError, UnicodeError) as exc:
                    raise ObservationError("invalid or incompatible log record") from exc
                self.offset = f.tell()
                consumed += len(raw)
        # A writer can append during the scan; only claim the captured prefix.
        return self.offset >= st.st_size


def locate(sessions, thread):
    # Explicit UUID only. Never traverse all project files or log payloads.
    matches = list(sessions.glob(f"????/??/??/*{thread}.jsonl"))
    if len(matches) > 1:
        raise ObservationError("multiple logs for worker")
    if not matches:
        return None
    p = matches[0]
    if p.is_symlink() or not p.resolve().is_relative_to(sessions.resolve()):
        raise ObservationError("unsafe log path")
    return p


def decide(reports, mode):
    if any(r.get("luna_checkpoint_due") and r["status"] == "active" for r in reports):
        return "review"
    if any(r["signal"] for r in reports):
        return "review"
    completed = sum(r["status"] == "completed" for r in reports)
    if completed == len(reports) or (mode == "any" and completed):
        return "completed"
    return None


def progress_checkpoint(reports, previous, stale_after, fully_read):
    """Compare only matching observed turns; never count missing evidence as progress."""
    previous = previous or {}
    if not isinstance(previous, dict) or len(previous) > 32:
        raise ObservationError("invalid previous checkpoint")
    checkpoint = {}
    for r in reports:
        if r["status"] != "active" or not fully_read or r["signal"] == "observation_uncertain":
            continue
        key = r["worker"]
        current = {"turn": r["turn"], "observed_events": r["observed_events"],
                   "model_responses": r["model_responses"], "commands": r["commands"],
                   "last_activity_utc": r["last_activity_utc"], "unchanged_intervals": 0}
        prior = previous.get(key)
        if isinstance(prior, dict) and prior.get("turn") == r["turn"]:
            counts = ("observed_events", "model_responses", "commands")
            if any(type(prior.get(k)) is not int or prior[k] < 0 or prior[k] > current[k] for k in counts):
                raise ObservationError("checkpoint counters regressed or invalid")
            old_intervals = prior.get("unchanged_intervals", 0)
            if type(old_intervals) is not int or not 0 <= old_intervals <= 1000000:
                raise ObservationError("invalid interval count")
            if all(prior[k] == current[k] for k in counts) and prior.get("last_activity_utc") == current["last_activity_utc"]:
                current["unchanged_intervals"] = min(old_intervals + 1, 1000000)
        elif r["idle_seconds"] is not None and r["idle_seconds"] >= stale_after:
            current["unchanged_intervals"] = 1
        checkpoint[key] = current
    return checkpoint


def recovery_action(reports, fully_read, checkpoint=None):
    """Advisory action for a single timeout checkpoint, never a native mutation."""
    if not fully_read or any(r["status"] == "not_observed" or
                             r["signal"] == "observation_uncertain" for r in reports):
        return "reconcile_native_state"
    if any(r["status"] in ("completed", "aborted") for r in reports):
        return "collect_terminal_reports"
    if any(r["signal"] for r in reports):
        return "review_blocker"
    if any((checkpoint or {}).get(r["worker"], {}).get("unchanged_intervals", 0) >= 2
           and not r["running_commands_observed"] for r in reports):
        return "review_no_progress"
    if any(r.get("luna_checkpoint_due") for r in reports):
        return "review_luna_checkpoint"
    if any(r["budget_review_due"] for r in reports):
        return "review_budget_checkpoint"
    return "compare_progress_then_native_wait"


def observe(sessions, parent, specs, since, *, timeout=1200, interval=30,
            stale_after=900, repeat_threshold=3, mode="all", previous=None):
    parent = ident(parent)
    workers = {}
    for spec in specs:
        thread, sep, turn = spec.partition(":")
        thread = ident(thread)
        if thread == parent or thread in workers:
            raise ObservationError("invalid or duplicate worker")
        workers[thread] = Worker(thread, parent, since, ident(turn) if sep else None)
    if not workers or len(workers) > 32:
        raise ObservationError("expected 1..32 explicit workers")
    if not sessions.is_dir():
        raise ObservationError("sessions directory not found")
    tails = {}
    deadline = time.monotonic() + timeout
    while True:
        fully_read = True
        for thread, worker in workers.items():
            if thread not in tails:
                path = locate(sessions, thread)
                if path is not None:
                    tails[thread] = Tail(path, worker)
            if thread in tails:
                # A zero-timeout snapshot must drain the bounded initial prefix,
                # not silently stop at the incremental 32 MiB poll limit.
                fully_read = tails[thread].poll(max_bytes=MAX_INITIAL if timeout == 0 else MAX_BATCH) and fully_read
            else:
                fully_read = False
        reports = [w.report(time.time(), stale_after, repeat_threshold) for w in workers.values()]
        outcome = decide(reports, mode) if fully_read else None
        if outcome or time.monotonic() >= deadline:
            checkpoint = progress_checkpoint(reports, previous, stale_after, fully_read)
            return {"schema": 2, "parent": parent,
                    "outcome": outcome or "timeout", "workers": reports,
                    "complete_snapshot": fully_read,
                    "recovery_action": recovery_action(reports, fully_read, checkpoint),
                    "progress_checkpoint": checkpoint,
                    "authoritative": False, "native_confirmation_required": True}
        time.sleep(min(interval, max(0, deadline - time.monotonic())))


def probe(binary):
    """Feature presence is not a functional wake test."""
    p = subprocess.run([binary, "features", "list"], capture_output=True,
                       encoding="utf-8", errors="replace", timeout=15)
    if p.returncode:
        raise ObservationError("Codex feature probe failed")
    features = {}
    for line in p.stdout.splitlines():
        bits = line.split()
        if bits and bits[0] in ("multi_agent", "multi_agent_v2", "wake_on_agent_messages"):
            features[bits[0]] = bits[-1] if bits[-1] in ("true", "false") else "unknown"
    return {"features": features, "live_wake_verified": False,
            "delivery_mode": "native_wait", "external_thread_mutation": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    check = sub.add_parser("probe")
    check.add_argument("--codex", default="codex")
    watch = sub.add_parser("wait")
    watch.add_argument("--sessions", type=Path, default=Path.home()/".codex"/"sessions")
    watch.add_argument("--parent", required=True)
    watch.add_argument("--worker", action="append", required=True, help="UUID[:turn UUID]")
    watch.add_argument("--since", required=True, help="UTC timestamp captured before dispatch")
    watch.add_argument("--timeout", type=int, default=1200, choices=range(0, 1801), metavar="0..1800")
    watch.add_argument("--interval", type=float, default=30)
    watch.add_argument("--stale-after", type=int, default=900)
    watch.add_argument("--repeat-threshold", type=int, default=3)
    watch.add_argument("--mode", choices=("all", "any"), default="all")
    watch.add_argument("--previous-checkpoint", help="Compact progress_checkpoint JSON from previous empty wait")
    args = parser.parse_args()
    try:
        if args.action == "probe":
            result = probe(args.codex)
        else:
            if not (0.1 <= args.interval <= 60 and 60 <= args.stale_after <= 86400
                    and 2 <= args.repeat_threshold <= 20):
                raise ObservationError("observation bounds invalid")
            if args.previous_checkpoint and len(args.previous_checkpoint) > 32768:
                raise ObservationError("previous checkpoint too large")
            previous = json.loads(args.previous_checkpoint) if args.previous_checkpoint else None
            result = observe(args.sessions, args.parent, args.worker, timestamp(args.since),
                             timeout=args.timeout, interval=args.interval,
                             stale_after=args.stale_after, repeat_threshold=args.repeat_threshold,
                             mode=args.mode, previous=previous)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (ObservationError, OSError, ValueError, subprocess.SubprocessError):
        print(json.dumps({"schema": 2, "outcome": "observer_unavailable",
                          "complete_snapshot": False, "recovery_action": "reconcile_native_state",
                          "native_confirmation_required": True, "delivery_mode": "native_wait"}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
