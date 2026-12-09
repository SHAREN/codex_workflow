#!/usr/bin/env python3
"""One-shot, metadata-only incremental Codex activity audit collector."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import workflow_monitor as _monitor


MAX_META_TOTAL = 16 * 1024 * 1024
MAX_META_BYTES = 256 * 1024
MAX_REPORT_TURNS = 12
MAX_REPORT_GROUPS = 32
DEDUPE_DAYS = 365
CURSOR_DAYS = 365
REPORT_DAYS = 90
ROLE_NAMES = frozenset(
    {
        "archivist",
        "default_executor",
        "explorer",
        "investigator",
        "main",
        "senior_executor",
        "terra_executor",
        "tester",
        "worker",
    }
)
EFFORT_NAMES = frozenset({"low", "medium", "high", "max", "xhigh"})
SAFE_MODEL = re.compile(r"[A-Za-z0-9_.-]{1,80}\Z")
SAFE_STATUS = frozenset(
    {"completed", "failed", "in_progress", "success", "error", "cancelled"}
)


class AuditError(ValueError):
    """A safe, user-facing error without journal contents or paths."""


@dataclass(frozen=True)
class ThreadMeta:
    thread_id: str
    source: str
    parent_id: str | None
    role: str

    @property
    def supported_origin(self) -> bool:
        return self.source in {"user", "agent_created_thread", "subagent"}


@dataclass
class Group:
    tier: str
    model: str
    role: str
    responses: int = 0
    usage_missing: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cache_write_input_tokens: int = 0
    user_messages: int = 0
    assistant_messages: int = 0
    final_answers: int = 0
    reasoning_items: int = 0
    agent_messages: int = 0
    tool_invocations: int = 0
    tool_outputs: int = 0
    completed_tool_items: int = 0
    command_executions: int = 0
    mcp_tool_calls: int = 0
    tool_failures: int = 0
    timed_tool_items: int = 0
    tool_duration_ms: int = 0
    task_starts: int = 0
    terminal_events: int = 0
    terminal_duration_ms: int = 0
    timed_terminal_events: int = 0
    first_utc: str | None = None
    last_utc: str | None = None

    def touch(self, timestamp: str) -> None:
        self.first_utc = min(self.first_utc, timestamp) if self.first_utc else timestamp
        self.last_utc = max(self.last_utc, timestamp) if self.last_utc else timestamp

    def public(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "model": self.model,
            "role": self.role,
            "responses": self.responses,
            "usage_missing_responses": self.usage_missing,
            "input_tokens": self.input_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "uncached_input_tokens": max(0, self.input_tokens - self.cached_input_tokens),
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "cache_write_input_tokens": self.cache_write_input_tokens,
            "user_messages": self.user_messages,
            "assistant_messages": self.assistant_messages,
            "final_answers": self.final_answers,
            "reasoning_items": self.reasoning_items,
            "agent_messages": self.agent_messages,
            "tool_invocations": self.tool_invocations,
            "tool_outputs": self.tool_outputs,
            "completed_tool_items": self.completed_tool_items,
            "command_executions": self.command_executions,
            "mcp_tool_calls": self.mcp_tool_calls,
            "tool_failures": self.tool_failures,
            "timed_tool_items": self.timed_tool_items,
            "tool_duration_ms": self.tool_duration_ms,
            "task_starts": self.task_starts,
            "terminal_events": self.terminal_events,
            "native_terminal_duration_ms": self.terminal_duration_ms,
            "timed_terminal_events": self.timed_terminal_events,
            "first_activity_utc": self.first_utc,
            "last_activity_utc": self.last_utc,
        }


@dataclass
class Turn:
    thread_id: str
    turn_id: str
    tier: str
    model: str
    role: str
    effort: str
    activity_count: int = 0
    responses: int = 0
    usage_missing: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cache_write_input_tokens: int = 0
    tool_calls: int = 0
    tool_completions: int = 0
    tool_failures: int = 0
    timed_tool_items: int = 0
    tool_duration_ms: int = 0
    first_utc: str | None = None
    last_utc: str | None = None
    started_utc: str | None = None
    terminal_type: str = "none"
    terminal_utc: str | None = None
    terminal_duration_ms: int | None = None

    def touch(self, timestamp: str) -> None:
        self.activity_count += 1
        self.first_utc = min(self.first_utc, timestamp) if self.first_utc else timestamp
        self.last_utc = max(self.last_utc, timestamp) if self.last_utc else timestamp


@dataclass
class Batch:
    groups: dict[tuple[str, str, str], Group] = field(default_factory=dict)
    turns: dict[tuple[str, str], Turn] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)
    first_utc: str | None = None
    last_utc: str | None = None
    duplicates: int = 0
    activity_count: int = 0
    event_fingerprints: list[str] = field(default_factory=list)

    def increment(self, key: str, amount: int = 1) -> None:
        self.counters[key] = self.counters.get(key, 0) + amount

    def touch(self, timestamp: str) -> None:
        self.activity_count += 1
        self.first_utc = min(self.first_utc, timestamp) if self.first_utc else timestamp
        self.last_utc = max(self.last_utc, timestamp) if self.last_utc else timestamp


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _format_time(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).isoformat(timespec="microseconds").replace(
        "+00:00", "Z"
    )


def _parse_time(value: Any) -> dt.datetime | None:
    return _monitor._parse_time(value)


def _event_hash(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()


def _state_root() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "CodexWorkflow"


def default_sessions_root() -> Path:
    return Path.home() / ".codex" / "sessions"


def default_state_path() -> Path:
    return _state_root() / "activity-audit-v1.sqlite3"


def _role(source: str, candidate: Any) -> str:
    if source == "user":
        return "owner"
    if isinstance(candidate, str) and candidate in ROLE_NAMES:
        return candidate
    return "agent"


def _parent_from(payload: dict[str, Any]) -> tuple[str | None, bool]:
    raw = payload.get("parent_thread_id")
    source = payload.get("source")
    subagent = source.get("subagent") if isinstance(source, dict) else None
    spawn = subagent.get("thread_spawn") if isinstance(subagent, dict) else None
    spawned_parent = spawn.get("parent_thread_id") if isinstance(spawn, dict) else None
    candidates = [value for value in (raw, spawned_parent) if value is not None]
    if not candidates:
        return None, True
    normalized: set[str] = set()
    for value in candidates:
        if not _monitor._valid_uuid(value):
            return None, False
        normalized.add(_monitor._norm_uuid(value))
    if len(normalized) != 1:
        return None, False
    return normalized.pop(), True


def _read_meta(
    path: Path, diagnostics: _monitor.Diagnostics
) -> tuple[ThreadMeta | None, str, int]:
    used = 0
    journal_ref = _monitor._journal_ref(path)
    try:
        with path.open("rb") as stream:
            for _ in range(_monitor.MAX_META_LINES):
                allowance = min(
                    _monitor.MAX_LINE_BYTES + 1, MAX_META_BYTES - used
                )
                if allowance <= 0:
                    diagnostics.add("metadata_prefix_cap", journal_ref=journal_ref)
                    return None, "invalid", used
                raw = stream.readline(allowance)
                if not raw:
                    diagnostics.add("session_metadata_pending", journal_ref=journal_ref)
                    return None, "pending", used
                used += len(raw)
                if len(raw) > _monitor.MAX_LINE_BYTES:
                    diagnostics.add("metadata_record_too_large", journal_ref=journal_ref)
                    return None, "invalid", used
                if not raw.endswith(b"\n"):
                    diagnostics.add("session_metadata_pending", journal_ref=journal_ref)
                    return None, "pending", used
                try:
                    record = json.loads(raw)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    diagnostics.add("invalid_session_metadata", journal_ref=journal_ref)
                    return None, "invalid", used
                if not isinstance(record, dict) or record.get("type") != "session_meta":
                    continue
                payload = record.get("payload")
                if not isinstance(payload, dict):
                    break
                session_id = payload.get("id")
                if (
                    not _monitor._valid_uuid(session_id)
                    or _monitor._norm_uuid(session_id) != _monitor._journal_uuid(path)
                ):
                    diagnostics.add("unverified_session_identity", journal_ref=journal_ref)
                    return None, "invalid", used
                source = payload.get("thread_source")
                source_value = payload.get("source")
                if not isinstance(source, str) or not (
                    (isinstance(source_value, str) and source_value)
                    or isinstance(source_value, dict)
                ):
                    diagnostics.add("unverified_session_identity", journal_ref=journal_ref)
                    return None, "invalid", used
                parent_id, parent_ok = _parent_from(payload)
                if not parent_ok:
                    diagnostics.add("unverified_session_identity", journal_ref=journal_ref)
                    return None, "invalid", used
                role = _role(source, payload.get("agent_role"))
                if role == "agent" and isinstance(payload.get("source"), dict):
                    info = payload["source"].get("subagent")
                    spawn = info.get("thread_spawn") if isinstance(info, dict) else None
                    role = _role(source, spawn.get("agent_role") if isinstance(spawn, dict) else None)
                meta = ThreadMeta(_monitor._norm_uuid(session_id), source, parent_id, role)
                return meta, "valid", used
    except OSError:
        diagnostics.add("journal_unreadable", journal_ref=journal_ref)
        return None, "invalid", used
    diagnostics.add("session_metadata_not_found", journal_ref=journal_ref)
    return None, "invalid", used


def _schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS monitor_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS journal_cursors(
            path_key TEXT PRIMARY KEY, device TEXT NOT NULL, inode TEXT NOT NULL,
            offset INTEGER NOT NULL, discard_tail INTEGER NOT NULL DEFAULT 0,
            last_seen_utc TEXT NOT NULL, session_id TEXT, thread_source TEXT,
            parent_id TEXT, role TEXT, meta_status TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS current_turns(
            thread_id TEXT PRIMARY KEY, turn_id TEXT NOT NULL, last_seen_utc TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS turn_state(
            thread_id TEXT NOT NULL, turn_id TEXT NOT NULL, model TEXT NOT NULL,
            role TEXT NOT NULL, effort TEXT NOT NULL, started_utc TEXT,
            last_activity_utc TEXT, terminal_type TEXT NOT NULL DEFAULT 'none',
            terminal_utc TEXT, terminal_duration_ms INTEGER,
            PRIMARY KEY(thread_id, turn_id)
        );
        CREATE TABLE IF NOT EXISTS seen_events(
            event_hash TEXT PRIMARY KEY, seen_utc TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS seen_responses(
            thread_id TEXT NOT NULL, turn_id TEXT NOT NULL, response_hash TEXT NOT NULL,
            seen_utc TEXT NOT NULL, PRIMARY KEY(thread_id, turn_id, response_hash)
        );
        CREATE TABLE IF NOT EXISTS batches(
            batch_id TEXT PRIMARY KEY, status TEXT NOT NULL, created_utc TEXT NOT NULL,
            claimed_utc TEXT, acknowledged_utc TEXT, report_json TEXT NOT NULL
        );
        """
    )


def _connect(path: Path | str | None) -> sqlite3.Connection:
    target = Path(path or default_state_path()).expanduser()
    if target.is_symlink():
        raise AuditError("state_path_is_symlink")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(target), timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        _schema(conn)
        return conn
    except (OSError, sqlite3.Error):
        raise AuditError("state_database_unavailable") from None


def _get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM monitor_meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO monitor_meta(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def _upsert_cursor(
    conn: sqlite3.Connection,
    path: Path,
    stat: os.stat_result,
    offset: int,
    discard_tail: bool,
    meta: ThreadMeta | None,
    status: str,
) -> None:
    conn.execute(
        """
        INSERT INTO journal_cursors(
            path_key,device,inode,offset,discard_tail,last_seen_utc,session_id,
            thread_source,parent_id,role,meta_status
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(path_key) DO UPDATE SET device=excluded.device,inode=excluded.inode,
            offset=excluded.offset,discard_tail=excluded.discard_tail,
            last_seen_utc=excluded.last_seen_utc,session_id=excluded.session_id,
            thread_source=excluded.thread_source,parent_id=excluded.parent_id,
            role=excluded.role,meta_status=excluded.meta_status
        """,
        (
            _monitor._path_key(path),
            str(stat.st_dev),
            str(stat.st_ino),
            max(0, offset),
            int(discard_tail),
            _format_time(_now()),
            meta.thread_id if meta else None,
            meta.source if meta else None,
            meta.parent_id if meta else None,
            meta.role if meta else None,
            status,
        ),
    )


def _cached_meta(row: sqlite3.Row) -> ThreadMeta:
    return ThreadMeta(row["session_id"], row["thread_source"], row["parent_id"], row["role"])


def _scope_by_ancestry(
    metas: dict[str, ThreadMeta], excluded_roots: set[str]
) -> dict[str, str]:
    """Include supported roots and descendants only through verified parent links."""
    states: dict[str, str] = {}
    visiting: set[str] = set()

    def classify(thread_id: str) -> str:
        if thread_id in excluded_roots:
            states[thread_id] = "excluded"
            return "excluded"
        if thread_id in states:
            return states[thread_id]
        meta = metas.get(thread_id)
        if meta is None or thread_id in visiting:
            return "unverified"
        if meta.source == "guardian_review":
            states[thread_id] = "excluded"
            return "excluded"
        visiting.add(thread_id)
        if meta.source == "user":
            result = "included" if meta.parent_id is None else "unverified"
        elif meta.source == "agent_created_thread":
            if meta.parent_id is None:
                result = "included"
            else:
                result = classify(meta.parent_id)
        elif meta.source == "subagent":
            if meta.parent_id is None:
                result = "unverified"
            else:
                result = classify(meta.parent_id)
        else:
            result = "unverified"
        visiting.remove(thread_id)
        states[thread_id] = result
        return result

    for thread_id in metas:
        classify(thread_id)
    return states


def _discover(
    conn: sqlite3.Connection,
    root: Path,
    diagnostics: _monitor.Diagnostics,
) -> tuple[list[tuple[Path, os.stat_result, ThreadMeta | None, str, int, bool]], int]:
    paths = _monitor._iter_journals(root, diagnostics)
    prepared = []
    metadata_bytes = 0
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            diagnostics.add("journal_stat_failed", journal_ref=_monitor._journal_ref(path))
            continue
        row = conn.execute(
            "SELECT * FROM journal_cursors WHERE path_key=?",
            (_monitor._path_key(path),),
        ).fetchone()
        reset = row is not None and (
            row["device"] != str(stat.st_dev)
            or row["inode"] != str(stat.st_ino)
            or stat.st_size < row["offset"]
        )
        if row is not None and not reset and row["meta_status"] in {"valid", "excluded", "invalid"}:
            meta = _cached_meta(row) if row["session_id"] else None
            status = "valid" if row["meta_status"] == "excluded" else row["meta_status"]
            meta_bytes_used = 0
        else:
            if metadata_bytes >= MAX_META_TOTAL:
                diagnostics.add("metadata_scan_budget_exhausted", journal_ref=_monitor._journal_ref(path))
                break
            meta, status, meta_bytes_used = _read_meta(path, diagnostics)
            metadata_bytes += meta_bytes_used
        prepared.append((path, stat, meta, status, meta_bytes_used, reset))
    return prepared, metadata_bytes


def _model_name(value: Any) -> str:
    return value if isinstance(value, str) and SAFE_MODEL.fullmatch(value) else "unknown"


def _tier(model: str) -> str:
    value = model.casefold()
    for tier in ("luna", "terra", "sol"):
        if tier in value:
            return tier
    return "other" if model != "unknown" else "unknown"


def _parse_usage(payload: dict[str, Any]) -> tuple[dict[str, int] | None, str | None]:
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return None, "usage_missing"
    required = ("input_tokens", "cached_input_tokens", "output_tokens", "total_tokens")
    values: dict[str, int] = {}
    for name in required:
        value = usage.get(name)
        if type(value) is not int or value < 0:
            return None, "usage_fields_invalid"
        values[name] = value
    for name in ("reasoning_output_tokens", "cache_write_input_tokens"):
        value = usage.get(name, 0)
        if type(value) is not int or value < 0:
            return None, "usage_fields_invalid"
        values[name] = value
    if values["cached_input_tokens"] > values["input_tokens"]:
        return None, "usage_cached_exceeds_input"
    return values, None


def _safe_effort(value: Any) -> str:
    return value if isinstance(value, str) and value in EFFORT_NAMES else "unknown"


def _ensure_turn(
    conn: sqlite3.Connection,
    meta: ThreadMeta,
    turn_id: str,
    timestamp: str,
    *,
    model: str | None = None,
    effort: str | None = None,
) -> sqlite3.Row:
    current = conn.execute(
        "SELECT * FROM turn_state WHERE thread_id=? AND turn_id=?",
        (meta.thread_id, turn_id),
    ).fetchone()
    if current is None:
        conn.execute(
            """
            INSERT INTO turn_state(thread_id,turn_id,model,role,effort,started_utc,last_activity_utc)
            VALUES(?,?,?,?,?,?,?)
            """,
            (
                meta.thread_id,
                turn_id,
                _model_name(model),
                meta.role,
                _safe_effort(effort),
                timestamp,
                timestamp,
            ),
        )
    else:
        conn.execute(
            "UPDATE turn_state SET model=COALESCE(?,model),effort=COALESCE(?,effort) "
            ",started_utc=CASE WHEN started_utc IS NULL THEN ? ELSE MIN(started_utc,?) END "
            "WHERE thread_id=? AND turn_id=?",
            (
                _model_name(model) if model is not None else None,
                _safe_effort(effort) if effort is not None else None,
                timestamp,
                timestamp,
                meta.thread_id,
                turn_id,
            ),
        )
    return conn.execute(
        "SELECT * FROM turn_state WHERE thread_id=? AND turn_id=?",
        (meta.thread_id, turn_id),
    ).fetchone()


def _current_turn(conn: sqlite3.Connection, thread_id: str) -> str | None:
    row = conn.execute("SELECT turn_id FROM current_turns WHERE thread_id=?", (thread_id,)).fetchone()
    return row["turn_id"] if row else None


def _touch_turn(
    conn: sqlite3.Connection,
    meta: ThreadMeta,
    turn_id: str | None,
    timestamp: str,
    batch: Batch,
    *,
    kind: str,
    terminal_type: str | None = None,
    duration_ms: int | None = None,
) -> Turn | None:
    if not turn_id or not _monitor._valid_uuid(turn_id):
        return None
    turn_id = _monitor._norm_uuid(turn_id)
    stored = _ensure_turn(conn, meta, turn_id, timestamp)
    model = stored["model"]
    role = stored["role"]
    effort = stored["effort"]
    key = (meta.thread_id, turn_id)
    turn = batch.turns.get(key)
    if turn is None:
        turn = Turn(
            meta.thread_id,
            turn_id,
            _tier(model),
            model,
            role,
            effort,
            started_utc=stored["started_utc"],
            terminal_type=stored["terminal_type"],
            terminal_utc=stored["terminal_utc"],
            terminal_duration_ms=stored["terminal_duration_ms"],
        )
        batch.turns[key] = turn
    turn.touch(timestamp)
    _activity_record(conn, meta, turn)
    conn.execute(
        "UPDATE turn_state SET last_activity_utc=? WHERE thread_id=? AND turn_id=?",
        (timestamp, meta.thread_id, turn_id),
    )
    group_key = (_tier(model), model, role)
    group = batch.groups.setdefault(group_key, Group(*group_key))
    group.touch(timestamp)
    batch.touch(timestamp)
    batch.increment(kind)
    if terminal_type:
        turn.terminal_type = terminal_type
        turn.terminal_utc = timestamp
        turn.terminal_duration_ms = duration_ms
        conn.execute(
            "UPDATE turn_state SET terminal_type=?,terminal_utc=?,terminal_duration_ms=? "
            "WHERE thread_id=? AND turn_id=?",
            (terminal_type, timestamp, duration_ms, meta.thread_id, turn_id),
        )
    return turn


def _claim_event(conn: sqlite3.Connection, fingerprint: str, timestamp: str, batch: Batch) -> bool:
    inserted = conn.execute(
        "INSERT OR IGNORE INTO seen_events(event_hash,seen_utc) VALUES(?,?)",
        (fingerprint, timestamp),
    ).rowcount
    if not inserted:
        batch.duplicates += 1
        return False
    batch.event_fingerprints.append(fingerprint)
    return True


def _response_event(
    conn: sqlite3.Connection,
    meta: ThreadMeta,
    payload: dict[str, Any],
    timestamp: str,
    batch: Batch,
    diagnostics: _monitor.Diagnostics,
    journal_path: Path,
) -> None:
    turn_id = payload.get("turn_id")
    response_id = payload.get("response_id")
    if (
        (payload.get("thread_id") is not None and payload.get("thread_id") != meta.thread_id)
        or (payload.get("session_id") is not None and payload.get("session_id") != meta.thread_id)
        or not _monitor._valid_uuid(turn_id)
        or not isinstance(response_id, str)
        or not response_id
        or len(response_id) > 512
    ):
        diagnostics.add("unverified_response_identity", journal_ref=_monitor._journal_ref(journal_path))
        return
    turn_id = _monitor._norm_uuid(turn_id)
    response_hash = hashlib.sha256(response_id.encode("utf-8")).hexdigest()
    inserted = conn.execute(
        "INSERT OR IGNORE INTO seen_responses(thread_id,turn_id,response_hash,seen_utc) "
        "VALUES(?,?,?,?)",
        (meta.thread_id, turn_id, response_hash, timestamp),
    ).rowcount
    if not inserted:
        batch.duplicates += 1
        return
    stored = _ensure_turn(conn, meta, turn_id, timestamp)
    if stored["model"] == "unknown":
        diagnostics.add("turn_model_missing", journal_ref=_monitor._journal_ref(journal_path))
    usage, issue = _parse_usage(payload)
    if issue:
        diagnostics.add(issue, journal_ref=_monitor._journal_ref(journal_path))
    turn = _touch_turn(conn, meta, turn_id, timestamp, batch, kind="responses")
    group = batch.groups[(_tier(stored["model"]), stored["model"], stored["role"])]
    if turn:
        turn.responses += 1
    group.responses += 1
    if usage is None:
        group.usage_missing += 1
        if turn:
            turn.usage_missing += 1
    else:
        group.input_tokens += usage["input_tokens"]
        group.cached_input_tokens += usage["cached_input_tokens"]
        group.output_tokens += usage["output_tokens"]
        group.total_tokens += usage["total_tokens"]
        group.cache_write_input_tokens += usage["cache_write_input_tokens"]
        if turn:
            turn.input_tokens += usage["input_tokens"]
            turn.cached_input_tokens += usage["cached_input_tokens"]
            turn.output_tokens += usage["output_tokens"]
            turn.total_tokens += usage["total_tokens"]
            turn.cache_write_input_tokens += usage["cache_write_input_tokens"]


def _fingerprint(
    meta: ThreadMeta,
    record: dict[str, Any],
    subtype: str,
    stable_id: Any,
    timestamp: str,
) -> str:
    ordinal = record.get("ordinal")
    if not isinstance(stable_id, str) or not stable_id or len(stable_id) > 512:
        offset = record.get("_monitor_offset")
        stable_id = f"{timestamp}:{ordinal if type(ordinal) is int else 'no-ordinal'}:{offset}"
    return _event_hash(meta.thread_id, subtype, stable_id)


def _process_record(
    conn: sqlite3.Connection,
    meta: ThreadMeta,
    record: Any,
    timestamp: dt.datetime,
    batch: Batch,
    diagnostics: _monitor.Diagnostics,
    journal_path: Path,
) -> None:
    if not isinstance(record, dict):
        diagnostics.add("non_object_record", journal_ref=_monitor._journal_ref(journal_path))
        return
    stamp = _format_time(timestamp)
    kind = record.get("type")
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return
    if kind == "turn_context":
        turn_id = payload.get("turn_id")
        if not _monitor._valid_uuid(turn_id):
            diagnostics.add("invalid_turn_context", journal_ref=_monitor._journal_ref(journal_path))
            return
        turn_id = _monitor._norm_uuid(turn_id)
        raw_model = payload.get("model")
        model = _model_name(raw_model) if raw_model is not None else None
        effort = _safe_effort(payload.get("effort"))
        _ensure_turn(conn, meta, turn_id, stamp, model=model, effort=effort)
        conn.execute(
            "INSERT INTO current_turns(thread_id,turn_id,last_seen_utc) VALUES(?,?,?) "
            "ON CONFLICT(thread_id) DO UPDATE SET turn_id=excluded.turn_id,last_seen_utc=excluded.last_seen_utc",
            (meta.thread_id, turn_id, stamp),
        )
        return

    if kind == "token_usage_record":
        _response_event(conn, meta, payload, stamp, batch, diagnostics, journal_path)
        return

    turn_id = payload.get("turn_id") if _monitor._valid_uuid(payload.get("turn_id")) else None
    if turn_id is None:
        turn_id = _current_turn(conn, meta.thread_id)
    if turn_id is not None:
        turn_id = _monitor._norm_uuid(turn_id)
    turn_row = (
        conn.execute(
            "SELECT model FROM turn_state WHERE thread_id=? AND turn_id=?",
            (meta.thread_id, turn_id),
        ).fetchone()
        if turn_id
        else None
    )
    model = turn_row["model"] if turn_row else "unknown"
    group_key = (_tier(model), model, meta.role)

    if kind == "response_item":
        item_type = payload.get("type")
        role = payload.get("role")
        if item_type == "message" and role in {"user", "assistant"}:
            event_group_key = group_key if role == "assistant" else ("unknown", "unknown", meta.role)
            event_turn = turn_id if role == "assistant" else None
            fingerprint = _fingerprint(meta, record, f"message:{role}", payload.get("id"), stamp)
            if not _claim_event(conn, fingerprint, stamp, batch):
                return
            turn = _touch_turn(
                conn,
                meta,
                event_turn,
                stamp,
                batch,
                kind="assistant_messages" if role == "assistant" else "user_messages",
            )
            group = batch.groups.setdefault(event_group_key, Group(*event_group_key))
            group.touch(stamp)
            if role == "assistant":
                group.assistant_messages += 1
                if turn is None:
                    batch.touch(stamp)
                    batch.increment("assistant_messages")
            else:
                group.user_messages += 1
                batch.touch(stamp)
                batch.increment("user_messages")
            if role == "assistant" and payload.get("phase") == "final_answer":
                group.final_answers += 1
                if turn:
                    turn.terminal_type = "final_answer"
                    turn.terminal_utc = stamp
                    conn.execute(
                        "UPDATE turn_state SET terminal_type='final_answer',terminal_utc=? "
                        "WHERE thread_id=? AND turn_id=?",
                        (stamp, meta.thread_id, event_turn),
                    )
        elif item_type in {"function_call", "custom_tool_call"}:
            fingerprint = _fingerprint(meta, record, str(item_type), payload.get("id"), stamp)
            if not _claim_event(conn, fingerprint, stamp, batch):
                return
            turn = _touch_turn(conn, meta, turn_id, stamp, batch, kind="tool_invocations")
            group = batch.groups.setdefault(group_key, Group(*group_key))
            group.touch(stamp)
            group.tool_invocations += 1
            if turn:
                turn.tool_calls += 1
            else:
                batch.touch(stamp)
                batch.increment("tool_invocations")
        elif item_type in {"function_call_output", "custom_tool_call_output"}:
            fingerprint = _fingerprint(meta, record, str(item_type), payload.get("id"), stamp)
            if not _claim_event(conn, fingerprint, stamp, batch):
                return
            turn = _touch_turn(conn, meta, turn_id, stamp, batch, kind="tool_outputs")
            group = batch.groups.setdefault(group_key, Group(*group_key))
            group.touch(stamp)
            group.tool_outputs += 1
            if turn:
                turn.tool_completions += 1
            else:
                batch.touch(stamp)
                batch.increment("tool_outputs")
        elif item_type == "reasoning":
            fingerprint = _fingerprint(meta, record, "reasoning", payload.get("id"), stamp)
            if not _claim_event(conn, fingerprint, stamp, batch):
                return
            turn = _touch_turn(conn, meta, turn_id, stamp, batch, kind="reasoning_items")
            group = batch.groups.setdefault(group_key, Group(*group_key))
            group.touch(stamp)
            group.reasoning_items += 1
            if turn is None:
                batch.touch(stamp)
                batch.increment("reasoning_items")
        elif item_type == "agent_message":
            fingerprint = _fingerprint(meta, record, "agent_message", payload.get("id"), stamp)
            if not _claim_event(conn, fingerprint, stamp, batch):
                return
            turn = _touch_turn(conn, meta, turn_id, stamp, batch, kind="agent_messages")
            group = batch.groups.setdefault(group_key, Group(*group_key))
            group.touch(stamp)
            group.agent_messages += 1
            if turn is None:
                batch.touch(stamp)
                batch.increment("agent_messages")
        return

    if kind != "event_msg":
        return
    event_type = payload.get("type")
    if event_type == "token_count":
        batch.increment("token_snapshots_ignored")
        return
    if event_type == "item_completed":
        item = payload.get("item")
        if not isinstance(item, dict) or item.get("type") not in {"CommandExecution", "McpToolCall"}:
            return
        fingerprint = _fingerprint(meta, record, f"item:{item['type']}", item.get("id"), stamp)
        if not _claim_event(conn, fingerprint, stamp, batch):
            return
        turn = _touch_turn(conn, meta, turn_id, stamp, batch, kind="completed_tool_items")
        group = batch.groups.setdefault(group_key, Group(*group_key))
        group.touch(stamp)
        group.completed_tool_items += 1
        group.command_executions += int(item["type"] == "CommandExecution")
        group.mcp_tool_calls += int(item["type"] == "McpToolCall")
        if turn:
            turn.tool_completions += 1
        else:
            batch.touch(stamp)
            batch.increment("completed_tool_items")
        status = item.get("status")
        exit_code = item.get("exit_code")
        failed = status == "failed" or (type(exit_code) is int and exit_code != 0)
        if failed:
            group.tool_failures += 1
            batch.increment("tool_failures")
            if turn:
                turn.tool_failures += 1
        started_ms, completed_ms = item.get("started_at_ms"), item.get("completed_at_ms")
        if (
            type(started_ms) is int
            and type(completed_ms) is int
            and 0 <= completed_ms - started_ms <= 7 * 24 * 60 * 60 * 1000
        ):
            elapsed = completed_ms - started_ms
            group.timed_tool_items += 1
            group.tool_duration_ms += elapsed
            if turn:
                turn.timed_tool_items += 1
                turn.tool_duration_ms += elapsed
            batch.increment("timed_tool_items")
            batch.increment("tool_duration_ms", elapsed)
        return

    if event_type in {"task_started", "task_complete", "turn_aborted"}:
        if not _monitor._valid_uuid(payload.get("turn_id")):
            return
        turn_id = _monitor._norm_uuid(payload["turn_id"])
        fingerprint = _event_hash(meta.thread_id, event_type, turn_id)
        if not _claim_event(conn, fingerprint, stamp, batch):
            return
        duration = payload.get("duration_ms")
        duration = duration if type(duration) is int and duration >= 0 else None
        if event_type == "task_started":
            _touch_turn(conn, meta, turn_id, stamp, batch, kind="task_starts")
            conn.execute(
                "INSERT INTO current_turns(thread_id,turn_id,last_seen_utc) VALUES(?,?,?) "
                "ON CONFLICT(thread_id) DO UPDATE SET turn_id=excluded.turn_id,last_seen_utc=excluded.last_seen_utc",
                (meta.thread_id, turn_id, stamp),
            )
        else:
            _touch_turn(
                conn,
                meta,
                turn_id,
                stamp,
                batch,
                kind="terminal_events",
                terminal_type=event_type,
                duration_ms=duration,
            )
            group = batch.groups[group_key]
            group.terminal_events += 1
            if duration is not None:
                group.terminal_duration_ms += duration
                group.timed_terminal_events += 1
        return

    if event_type == "thread_settings_applied":
        fingerprint = _fingerprint(meta, record, "thread_settings_applied", None, stamp)
        if _claim_event(conn, fingerprint, stamp, batch):
            if _touch_turn(conn, meta, turn_id, stamp, batch, kind="settings_events") is None:
                batch.touch(stamp)
                batch.increment("settings_events")


def _read_cursor_file(
    conn: sqlite3.Connection,
    path: Path,
    stat: os.stat_result,
    meta: ThreadMeta,
    cutoff: dt.datetime,
    diagnostics: _monitor.Diagnostics,
    batch: Batch,
    remaining: int,
) -> tuple[int, int, bool]:
    path_key = _monitor._path_key(path)
    row = conn.execute("SELECT * FROM journal_cursors WHERE path_key=?", (path_key,)).fetchone()
    reset = row is not None and (
        row["device"] != str(stat.st_dev)
        or row["inode"] != str(stat.st_ino)
        or stat.st_size < row["offset"]
    )
    if reset:
        diagnostics.add("journal_rotated_or_truncated", journal_ref=_monitor._journal_ref(path))
    offset = 0 if row is None or reset else int(row["offset"])
    discard_tail = False if row is None or reset else bool(row["discard_tail"])
    if remaining <= 0:
        diagnostics.add("scan_byte_budget_exhausted", journal_ref=_monitor._journal_ref(path))
        _upsert_cursor(conn, path, stat, offset, discard_tail, meta, "valid")
        return 0, 0, True

    byte_limit = min(_monitor.MAX_SCAN_BYTES_PER_FILE, remaining, max(0, stat.st_size - offset))
    used = record_count = 0
    backlog = False
    try:
        with path.open("rb") as stream:
            stream.seek(offset)
            end = offset + byte_limit
            if discard_tail:
                skipped = stream.readline(min(_monitor.MAX_LINE_BYTES + 1, max(0, end - stream.tell())))
                used += len(skipped)
                if skipped.endswith(b"\n"):
                    offset = stream.tell()
                    discard_tail = False
                else:
                    offset = stream.tell()
                    backlog = True
            while not discard_tail and stream.tell() < end:
                start = stream.tell()
                raw = stream.readline(min(_monitor.MAX_LINE_BYTES + 1, end - start))
                used += len(raw)
                if len(raw) > _monitor.MAX_LINE_BYTES:
                    diagnostics.add("record_line_too_large", journal_ref=_monitor._journal_ref(path))
                    if raw.endswith(b"\n"):
                        offset = stream.tell()
                    else:
                        offset = stream.tell()
                        discard_tail = True
                    continue
                if not raw.endswith(b"\n"):
                    offset = start
                    discard_tail = False
                    diagnostics.add("partial_tail", journal_ref=_monitor._journal_ref(path))
                    backlog = True
                    break
                offset = stream.tell()
                try:
                    record = json.loads(raw)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    diagnostics.add("invalid_record_json", journal_ref=_monitor._journal_ref(path))
                    continue
                record_time = _parse_time(record.get("timestamp")) if isinstance(record, dict) else None
                if record_time is None:
                    diagnostics.add("invalid_record_timestamp", journal_ref=_monitor._journal_ref(path))
                    continue
                record_count += 1
                if record_time >= cutoff:
                    if isinstance(record, dict):
                        record["_monitor_offset"] = start
                    _process_record(conn, meta, record, record_time, batch, diagnostics, path)
            current_size = path.stat().st_size
            backlog = backlog or discard_tail or current_size > offset
    except OSError:
        diagnostics.add("journal_unreadable", journal_ref=_monitor._journal_ref(path))
        backlog = True
    _upsert_cursor(conn, path, stat, offset, discard_tail, meta, "valid")
    return used, record_count, backlog


def _baseline_cursor(path: Path, size: int) -> tuple[int, bool]:
    if size <= 0:
        return 0, False
    try:
        with path.open("rb") as stream:
            stream.seek(size - 1)
            last = stream.read(1)
    except OSError:
        return size, True
    return size, last != b"\n"


def _activity_record(conn: sqlite3.Connection, meta: ThreadMeta, turn: Turn) -> None:
    row = conn.execute(
        "SELECT model,role,effort,started_utc,terminal_type,terminal_utc,terminal_duration_ms "
        "FROM turn_state WHERE thread_id=? AND turn_id=?",
        (turn.thread_id, turn.turn_id),
    ).fetchone()
    if row:
        turn.model = row["model"]
        turn.tier = _tier(turn.model)
        turn.role = row["role"]
        turn.effort = row["effort"]
        turn.started_utc = row["started_utc"]
        turn.terminal_type = row["terminal_type"]
        turn.terminal_utc = row["terminal_utc"]
        turn.terminal_duration_ms = row["terminal_duration_ms"]


def _render_report(
    batch: Batch,
    *,
    batch_id: str,
    cutoff: dt.datetime,
    scanned: dt.datetime,
    complete: bool,
    gaps: int,
    diagnostics: list[dict[str, str]],
    journal_count: int,
    records_read: int,
    bytes_read: int,
    included_threads: int,
    excluded_threads: int,
    unverified_threads: int,
) -> dict[str, Any]:
    groups = [group.public() for group in batch.groups.values()]
    groups.sort(key=lambda item: (item["responses"], item["tool_invocations"], item["assistant_messages"]), reverse=True)
    omitted_groups = max(0, len(groups) - MAX_REPORT_GROUPS)
    if len(groups) > MAX_REPORT_GROUPS:
        groups = groups[:MAX_REPORT_GROUPS]
        complete = False
        diagnostics = diagnostics[: _monitor.MAX_DIAGNOSTICS - 1] + [{"code": "report_group_cap"}]
    all_turns = sorted(
        batch.turns.values(),
        key=lambda item: (item.responses, item.activity_count, item.last_utc or ""),
        reverse=True,
    )
    omitted_turns = max(0, len(all_turns) - MAX_REPORT_TURNS)
    ordered_turns = all_turns[:MAX_REPORT_TURNS]
    labels: dict[str, str] = {}
    turns_out = []
    for index, turn in enumerate(ordered_turns, 1):
        labels.setdefault(turn.thread_id, f"thread-{len(labels) + 1:02d}")
        turns_out.append(
            {
                "thread_label": labels[turn.thread_id],
                "turn_label": f"turn-{index:02d}",
                "tier": turn.tier,
                "model": turn.model,
                "role": turn.role,
                "effort": turn.effort,
                "activity_records": turn.activity_count,
                "responses": turn.responses,
                "usage_missing_responses": turn.usage_missing,
                "input_tokens": turn.input_tokens,
                "cached_input_tokens": turn.cached_input_tokens,
                "uncached_input_tokens": max(0, turn.input_tokens - turn.cached_input_tokens),
                "output_tokens": turn.output_tokens,
                "total_tokens": turn.total_tokens,
                "cache_write_input_tokens": turn.cache_write_input_tokens,
                "tool_invocations": turn.tool_calls,
                "tool_completions": turn.tool_completions,
                "tool_failures": turn.tool_failures,
                "timed_tool_items": turn.timed_tool_items,
                "tool_duration_ms": turn.tool_duration_ms,
                "first_activity_utc": turn.first_utc,
                "last_activity_utc": turn.last_utc,
                "observed_activity_span_ms": _span_ms(turn.first_utc, turn.last_utc),
                "native_terminal_type": turn.terminal_type,
                "native_terminal_utc": turn.terminal_utc,
                "native_terminal_duration_ms": turn.terminal_duration_ms,
                "turn_context_started_utc": turn.started_utc,
            }
        )
    return {
        "schema": "codex_activity_audit_v1",
        "batch_id": batch_id,
        "created_utc": _format_time(scanned),
        "coverage": {
            "cutoff_utc": _format_time(cutoff),
            "scanned_through_utc": _format_time(scanned),
            "complete": complete,
            "gaps": gaps,
            "diagnostics": diagnostics,
            "journals_considered": journal_count,
            "records_read": records_read,
            "bytes_read": bytes_read,
            "included_threads": included_threads,
            "excluded_threads": excluded_threads,
            "unverified_threads": unverified_threads,
        },
        "activity": {
            "activity_records": batch.activity_count,
            "first_activity_utc": batch.first_utc,
            "last_activity_utc": batch.last_utc,
            "observed_batch_span_ms": _span_ms(batch.first_utc, batch.last_utc),
            "duplicate_records_ignored": batch.duplicates,
            "token_count_snapshots_ignored": batch.counters.get("token_snapshots_ignored", 0),
            "groups_by_tier_model_role": groups,
            "groups_omitted": omitted_groups,
            "high_activity_turns": turns_out,
            "high_activity_turns_omitted": omitted_turns,
            "tool_metrics": {
                "completed_items": batch.counters.get("completed_tool_items", 0),
                "command_execution_completions": sum(
                    group.command_executions for group in batch.groups.values()
                ),
                "mcp_tool_completions": sum(
                    group.mcp_tool_calls for group in batch.groups.values()
                ),
                "failures": batch.counters.get("tool_failures", 0),
                "timed_items": batch.counters.get("timed_tool_items", 0),
                "duration_ms": batch.counters.get("tool_duration_ms", 0),
            },
            "interpretation_limits": [
                "Elapsed spans are observed activity windows unless native terminal duration is present.",
                "Tool failures and time do not establish a reasoning stall.",
                "Retries are not inferred from repeated or similar calls; exact replay duplicates are suppressed.",
                "Checkpoint and escalation receipts are not inferred from activity counts; verify exact guard/router evidence separately.",
            ],
        },
    }


def _span_ms(start: str | None, end: str | None) -> int | None:
    left, right = _parse_time(start), _parse_time(end)
    if left is None or right is None:
        return None
    return max(0, int((right - left).total_seconds() * 1000))


def _open_batch(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM batches WHERE status IN ('pending','claimed') ORDER BY created_utc LIMIT 1"
    ).fetchone()


def _batch_result(row: sqlite3.Row, *, reoffered: bool) -> dict[str, Any]:
    return {
        "status": row["status"],
        "batch_id": row["batch_id"],
        "reoffered": reoffered,
        "report": json.loads(row["report_json"]),
    }


def _prune(conn: sqlite3.Connection) -> None:
    cutoff = _format_time(_now() - dt.timedelta(days=DEDUPE_DAYS))
    conn.execute("DELETE FROM seen_events WHERE seen_utc < ?", (cutoff,))
    conn.execute("DELETE FROM seen_responses WHERE seen_utc < ?", (cutoff,))
    conn.execute(
        "DELETE FROM turn_state WHERE COALESCE(last_activity_utc,started_utc) < ?",
        (_format_time(_now() - dt.timedelta(days=CURSOR_DAYS)),),
    )
    conn.execute(
        "DELETE FROM current_turns WHERE last_seen_utc < ? AND NOT EXISTS "
        "(SELECT 1 FROM journal_cursors WHERE session_id=current_turns.thread_id "
        "AND last_seen_utc >= ?)",
        (cutoff, cutoff),
    )
    conn.execute("DELETE FROM journal_cursors WHERE last_seen_utc < ?", (cutoff,))
    conn.execute(
        "DELETE FROM batches WHERE status='acknowledged' AND acknowledged_utc < ?",
        (_format_time(_now() - dt.timedelta(days=REPORT_DAYS)),),
    )


def scan_once(
    sessions_root: Path | str | None = None,
    state_path: Path | str | None = None,
    *,
    exclude_threads: list[str] | tuple[str, ...] = (),
    cutoff_utc: str | None = None,
) -> dict[str, Any]:
    root = Path(sessions_root or default_sessions_root()).expanduser()
    if not exclude_threads or any(not _monitor._valid_uuid(value) for value in exclude_threads):
        raise AuditError("exclude_thread_required")
    normalized_exclusions = sorted({_monitor._norm_uuid(value) for value in exclude_threads})
    exclusion_hash = hashlib.sha256("\n".join(normalized_exclusions).encode()).hexdigest()
    explicit_cutoff = _parse_time(cutoff_utc) if cutoff_utc is not None else None
    if cutoff_utc is not None and explicit_cutoff is None:
        raise AuditError("invalid_cutoff_utc")

    conn = _connect(state_path)
    diagnostics = _monitor.Diagnostics()
    try:
        conn.execute("BEGIN IMMEDIATE")
        pending = _open_batch(conn)
        if pending is not None:
            conn.commit()
            return _batch_result(pending, reoffered=True)
        if not root.is_dir():
            raise AuditError("sessions_root_missing")
        saved_exclusions = _get_meta(conn, "excluded_thread_set")
        if saved_exclusions is not None and saved_exclusions != exclusion_hash:
            raise AuditError("exclude_thread_set_changed")
        saved_cutoff = _get_meta(conn, "cutoff_utc")
        if saved_cutoff:
            cutoff = _parse_time(saved_cutoff)
            if cutoff is None:
                raise AuditError("invalid_saved_cutoff")
            if explicit_cutoff is not None and explicit_cutoff != cutoff:
                raise AuditError("cutoff_already_persisted")
        elif explicit_cutoff is not None:
            cutoff = explicit_cutoff
            _set_meta(conn, "cutoff_utc", _format_time(cutoff))
        else:
            cutoff = _now()
            _set_meta(conn, "cutoff_utc", _format_time(cutoff))
            _set_meta(conn, "excluded_thread_set", exclusion_hash)
            prepared, _ = _discover(conn, root, diagnostics)
            for path, stat, meta, status, _used, reset in prepared:
                offset, discard = _baseline_cursor(path, stat.st_size)
                if reset:
                    diagnostics.add("journal_rotated_or_truncated", journal_ref=_monitor._journal_ref(path))
                _upsert_cursor(
                    conn,
                    path,
                    stat,
                    offset,
                    discard,
                    meta,
                    status,
                )
            conn.commit()
            complete = diagnostics.gaps == 0
            return {
                "status": "baseline_initialized",
                "coverage": {
                    "cutoff_utc": _format_time(cutoff),
                    "complete": complete,
                    "gaps": diagnostics.gaps,
                    "diagnostics": diagnostics.render(),
                    "journals_considered": len(prepared),
                    "records_read": 0,
                },
            }

        _set_meta(conn, "excluded_thread_set", exclusion_hash)
        prepared, metadata_bytes = _discover(conn, root, diagnostics)
        by_id = {meta.thread_id: meta for _p, _s, meta, _status, _b, _r in prepared if meta}
        scope = _scope_by_ancestry(by_id, set(normalized_exclusions))
        paths_by_id = {meta.thread_id: path for path, _s, meta, _st, _b, _r in prepared if meta}
        for thread_id, state in scope.items():
            if state == "unverified":
                diagnostics.add(
                    "thread_ancestry_unverified",
                    journal_ref=_monitor._journal_ref(paths_by_id[thread_id]),
                )
        included = [
            (path, stat, meta, status, meta_bytes, reset)
            for path, stat, meta, status, meta_bytes, reset in prepared
            if meta and scope.get(meta.thread_id) == "included"
        ]
        excluded_count = sum(1 for thread_id in by_id if scope.get(thread_id) == "excluded")
        unverified_count = sum(1 for thread_id in by_id if scope.get(thread_id) == "unverified")
        batch = Batch()
        remaining = max(0, _monitor.MAX_SCAN_BYTES_TOTAL - metadata_bytes)
        bytes_read = metadata_bytes
        records_read = 0
        backlog = False
        included_path_keys = {_monitor._path_key(path) for path, *_ in included}
        for path, stat, meta, status, _meta_bytes, reset in prepared:
            if meta is None:
                if reset:
                    diagnostics.add("journal_rotated_or_truncated", journal_ref=_monitor._journal_ref(path))
                offset = 0 if status == "pending" else stat.st_size
                _upsert_cursor(conn, path, stat, offset, False, None, status)
                continue
            if _monitor._path_key(path) not in included_path_keys:
                if reset:
                    diagnostics.add("journal_rotated_or_truncated", journal_ref=_monitor._journal_ref(path))
                _upsert_cursor(conn, path, stat, stat.st_size, False, meta, "valid")
                continue
            if status != "valid":
                continue
            used, count, behind = _read_cursor_file(
                conn, path, stat, meta, cutoff, diagnostics, batch, remaining
            )
            remaining -= used
            bytes_read += used
            records_read += count
            backlog = backlog or behind

        if diagnostics.gaps:
            batch.increment("coverage_gaps", diagnostics.gaps)
        complete = diagnostics.gaps == 0 and not backlog
        scanned = _now()
        if batch.activity_count == 0:
            _prune(conn)
            conn.commit()
            return {
                "status": "idle",
                "coverage": {
                    "cutoff_utc": _format_time(cutoff),
                    "scanned_through_utc": _format_time(scanned),
                    "complete": complete,
                    "gaps": diagnostics.gaps,
                    "diagnostics": diagnostics.render(),
                    "journals_considered": len(prepared),
                    "included_threads": len(included),
                    "excluded_threads": excluded_count,
                    "unverified_threads": unverified_count,
                    "records_read": records_read,
                    "bytes_read": bytes_read,
                    "backlog": backlog,
                },
            }

        sequence = int(_get_meta(conn, "batch_sequence") or "0") + 1
        fingerprint_digest = hashlib.sha256("\n".join(sorted(batch.event_fingerprints)).encode()).hexdigest()
        batch_id = hashlib.sha256(
            f"{_format_time(cutoff)}:{sequence}:{fingerprint_digest}".encode()
        ).hexdigest()[:32]
        report = _render_report(
            batch,
            batch_id=batch_id,
            cutoff=cutoff,
            scanned=scanned,
            complete=complete,
            gaps=diagnostics.gaps,
            diagnostics=diagnostics.render(),
            journal_count=len(prepared),
            records_read=records_read,
            bytes_read=bytes_read,
            included_threads=len(included),
            excluded_threads=excluded_count,
            unverified_threads=unverified_count,
        )
        conn.execute(
            "INSERT INTO batches(batch_id,status,created_utc,report_json) VALUES(?,'pending',?,?)",
            (batch_id, _format_time(scanned), json.dumps(report, separators=(",", ":"))),
        )
        _set_meta(conn, "batch_sequence", str(sequence))
        _prune(conn)
        conn.commit()
        return {"status": "pending", "batch_id": batch_id, "reoffered": False, "report": report}
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def begin_review(batch_id: str, state_path: Path | str | None = None) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{32}", batch_id or ""):
        raise AuditError("invalid_batch_id")
    conn = _connect(state_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM batches WHERE batch_id=?", (batch_id,)).fetchone()
        if row is None:
            raise AuditError("batch_not_found")
        was_claimed = row["status"] == "claimed"
        if row["status"] == "pending":
            conn.execute(
                "UPDATE batches SET status='claimed',claimed_utc=? WHERE batch_id=? AND status='pending'",
                (_format_time(_now()), batch_id),
            )
            row = conn.execute("SELECT * FROM batches WHERE batch_id=?", (batch_id,)).fetchone()
        conn.commit()
        result = _batch_result(row, reoffered=row["status"] == "claimed")
        result["claim_status"] = "already_claimed" if was_claimed else row["status"]
        return result
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def acknowledge(batch_id: str, state_path: Path | str | None = None) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{32}", batch_id or ""):
        raise AuditError("invalid_batch_id")
    conn = _connect(state_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status FROM batches WHERE batch_id=?", (batch_id,)).fetchone()
        if row is None:
            raise AuditError("batch_not_found")
        if row["status"] != "claimed":
            raise AuditError("batch_not_claimed")
        conn.execute(
            "UPDATE batches SET status='acknowledged',acknowledged_utc=? WHERE batch_id=?",
            (_format_time(_now()), batch_id),
        )
        conn.commit()
        return {"status": "acknowledged", "batch_id": batch_id}
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def status(state_path: Path | str | None = None) -> dict[str, Any]:
    conn = _connect(state_path)
    try:
        row = _open_batch(conn)
        if row is None:
            return {"status": "idle"}
        return _batch_result(row, reoffered=True)
    finally:
        conn.close()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan", help="read newly appended local activity once")
    scan.add_argument("--sessions-root", type=Path, default=default_sessions_root())
    scan.add_argument("--state", type=Path, default=default_state_path())
    scan.add_argument("--exclude-thread", action="append", required=True)
    scan.add_argument("--cutoff-utc", help="fixed first-run cutoff for fixtures")
    begin = sub.add_parser("begin-review", help="atomically claim the pending batch")
    begin.add_argument("batch_id")
    begin.add_argument("--state", type=Path, default=default_state_path())
    ack = sub.add_parser("ack", help="acknowledge a claimed batch")
    ack.add_argument("batch_id")
    ack.add_argument("--state", type=Path, default=default_state_path())
    show = sub.add_parser("status", help="show a pending or already claimed batch")
    show.add_argument("--state", type=Path, default=default_state_path())
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "scan":
            result = scan_once(
                args.sessions_root,
                args.state,
                exclude_threads=args.exclude_thread,
                cutoff_utc=args.cutoff_utc,
            )
        elif args.command == "begin-review":
            result = begin_review(args.batch_id, args.state)
        elif args.command == "ack":
            result = acknowledge(args.batch_id, args.state)
        else:
            result = status(args.state)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 0
    except AuditError as error:
        print(json.dumps({"status": "error", "code": str(error)}, separators=(",", ":")), file=sys.stderr)
        return 2
    except sqlite3.Error:
        print(json.dumps({"status": "error", "code": "state_database_error"}, separators=(",", ":")), file=sys.stderr)
        return 2
    except OSError:
        print(json.dumps({"status": "error", "code": "io_error"}, separators=(",", ":")), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
