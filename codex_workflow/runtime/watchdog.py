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
    running: set = dataclasses.field(default_factory=set)
    failures: collections.Counter = dataclasses.field(default_factory=collections.Counter)
    commands: int = 0
    failed_commands: int = 0
    metadata_seen: bool = False
    observed: int = 0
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
                if isinstance(code, int) and not isinstance(code, bool) and code != 0:
                    self.failed_commands += 1
                    # Hash commands and cwd in RAM only; never export command text/hash.
                    if isinstance(cmd, (list, str)):
                        key = hashlib.sha256(json.dumps([cmd, item.get("cwd")],
                            ensure_ascii=False).encode("utf-8")).digest()
                        if key in self.failures or len(self.failures) < MAX_COMMANDS:
                            self.failures[key] += 1
                elif code == 0:
                    self.failures.clear()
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
        return {"worker": self.thread, "turn": self.turn, "status": self.status,
                "model": self.model, "idle_seconds": idle, "commands": self.commands,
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

    def poll(self):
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
            while consumed < MAX_BATCH:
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
    if any(r["signal"] for r in reports):
        return "review"
    completed = sum(r["status"] == "completed" for r in reports)
    if completed == len(reports) or (mode == "any" and completed):
        return "completed"
    return None


def observe(sessions, parent, specs, since, *, timeout=1200, interval=30,
            stale_after=900, repeat_threshold=3, mode="all"):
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
                fully_read = tails[thread].poll() and fully_read
        reports = [w.report(time.time(), stale_after, repeat_threshold) for w in workers.values()]
        outcome = decide(reports, mode) if fully_read else None
        if outcome or time.monotonic() >= deadline:
            return {"schema": 1, "parent": parent,
                    "outcome": outcome or "timeout", "workers": reports,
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
    args = parser.parse_args()
    try:
        if args.action == "probe":
            result = probe(args.codex)
        else:
            if not (0.1 <= args.interval <= 60 and 60 <= args.stale_after <= 86400
                    and 2 <= args.repeat_threshold <= 20):
                raise ObservationError("observation bounds invalid")
            result = observe(args.sessions, args.parent, args.worker, timestamp(args.since),
                             timeout=args.timeout, interval=args.interval,
                             stale_after=args.stale_after, repeat_threshold=args.repeat_threshold,
                             mode=args.mode)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (ObservationError, OSError, ValueError, subprocess.SubprocessError):
        print(json.dumps({"schema": 1, "outcome": "observer_unavailable",
                          "native_confirmation_required": True, "delivery_mode": "native_wait"}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
