#!/usr/bin/env python3
"""One-shot, metadata-only observer for Workflow deployment and Luna events.

The monitor never starts or resumes work. It reads local session JSONL and the
installed checkpoint state, then persists bounded cursors and explicit
acknowledgements in a small SQLite database.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


UUID_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z", re.I)
UUID_SUFFIX_RE = re.compile(
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\Z",
    re.I,
)
MARKER_RE = re.compile(
    r"<!-- codex-workflow-deployment-start: ([a-z0-9][a-z0-9_-]{0,63}) -->\Z"
)
EVIDENCE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}\Z")
ROLES = frozenset({"explorer", "default_executor"})
ARCHIVE_DIRS = frozenset({"archive", "archived", "archives", "trash"})
MAX_LINE_BYTES = 16 * 1024 * 1024
MAX_META_BYTES = 256 * 1024
MAX_META_LINES = 128
MAX_FILES = 4096
MAX_SCAN_BYTES_PER_FILE = 32 * 1024 * 1024
MAX_SCAN_BYTES_TOTAL = 128 * 1024 * 1024
MAX_CHECKPOINT_FILE_BYTES = 4 * 1024 * 1024
MAX_RESPONSE_IDS_PER_TURN = 8192
MAX_OUTPUT_EVENTS = 500
MAX_DIAGNOSTICS = 100
TERMINAL_TURN_RETENTION_DAYS = 30
ACKNOWLEDGED_EVENT_RETENTION_DAYS = 90
JOURNAL_CURSOR_RETENTION_DAYS = 90
TOMBSTONE_RETENTION_DAYS = 365


class MonitorError(ValueError):
    """A safe, user-facing monitor error without journal content."""


@dataclass(frozen=True)
class SessionMeta:
    session_id: str
    thread_source: str
    is_root: bool
    parent_id: str | None = None
    role: str | None = None


class Diagnostics:
    def __init__(self) -> None:
        self.items: list[dict[str, str]] = []
        self.total = 0
        self.gaps = 0

    def add(self, code: str, *, journal_ref: str | None = None) -> None:
        self.total += 1
        self.gaps += 1
        if len(self.items) < MAX_DIAGNOSTICS:
            item = {"code": code}
            if journal_ref:
                item["journal_ref"] = journal_ref
            self.items.append(item)

    def render(self) -> list[dict[str, str]]:
        if self.total > len(self.items):
            return self.items + [{"code": "diagnostics_truncated"}]
        return self.items


def _user_state_root() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "CodexWorkflow"


def default_sessions_root() -> Path:
    return Path.home() / ".codex" / "sessions"


def default_state_path() -> Path:
    return _user_state_root() / "workflow-monitor-v1.sqlite3"


def default_checkpoint_state() -> Path:
    return _user_state_root() / "luna-checkpoints-v1"


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _format_time(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).isoformat(timespec="microseconds").replace(
        "+00:00", "Z"
    )


def _parse_time(raw: Any) -> dt.datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(dt.timezone.utc)


def _valid_uuid(value: Any) -> bool:
    return isinstance(value, str) and UUID_RE.fullmatch(value) is not None


def _norm_uuid(value: str) -> str:
    return value.lower()


def _journal_uuid(path: Path) -> str | None:
    match = UUID_SUFFIX_RE.search(path.stem)
    return match.group(1).lower() if match else None


def _journal_ref(path: Path) -> str:
    # The dashboard never returns paths or cwd values.
    return hashlib.sha256(str(path.resolve()).casefold().encode("utf-8")).hexdigest()[:16]


def _path_key(path: Path) -> str:
    return hashlib.sha256(str(path.resolve()).casefold().encode("utf-8")).hexdigest()


def _event_id(kind: str, *parts: str) -> str:
    raw = "\0".join((kind, *parts)).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _archived(path: Path, root: Path) -> bool:
    try:
        parts = path.resolve().relative_to(root.resolve()).parts[:-1]
    except (OSError, ValueError):
        return True
    return any(part.casefold() in ARCHIVE_DIRS for part in parts)


def _parse_meta(record: Any, path: Path) -> SessionMeta | None:
    if not isinstance(record, dict) or record.get("type") != "session_meta":
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return None
    session_id = payload.get("id")
    filename_id = _journal_uuid(path)
    if not _valid_uuid(session_id) or filename_id is None:
        return None
    session_id = _norm_uuid(session_id)
    if session_id != filename_id:
        return None

    thread_source = payload.get("thread_source")
    source = payload.get("source")
    if thread_source == "user" and isinstance(source, str) and source:
        return SessionMeta(session_id, "user", True)
    if thread_source != "subagent" or not isinstance(source, dict):
        return None
    subagent = source.get("subagent")
    spawn = subagent.get("thread_spawn") if isinstance(subagent, dict) else None
    if not isinstance(spawn, dict):
        return None
    parent_id = spawn.get("parent_thread_id")
    role = spawn.get("agent_role")
    if not _valid_uuid(parent_id) or role not in ROLES:
        return None
    return SessionMeta(session_id, "subagent", False, _norm_uuid(parent_id), role)


def _read_meta(
    path: Path,
    diagnostics: Diagnostics,
    *,
    remaining_budget: int,
) -> tuple[SessionMeta | None, str, int]:
    """Read only a capped prefix to verify session_meta against the filename."""
    journal_ref = _journal_ref(path)
    used = 0
    try:
        with path.open("rb") as stream:
            for _ in range(MAX_META_LINES):
                allowance = min(MAX_LINE_BYTES + 1, MAX_META_BYTES - used, remaining_budget - used)
                if allowance <= 0:
                    diagnostics.add("metadata_prefix_cap", journal_ref=journal_ref)
                    return None, "invalid", used
                raw = stream.readline(allowance)
                if not raw:
                    return None, "pending", used
                used += len(raw)
                if len(raw) > MAX_LINE_BYTES:
                    diagnostics.add("oversized_metadata_record", journal_ref=journal_ref)
                    return None, "invalid", used
                if not raw.endswith(b"\n"):
                    return None, "pending", used
                try:
                    record = json.loads(raw)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    diagnostics.add("invalid_metadata_json", journal_ref=journal_ref)
                    return None, "invalid", used
                if isinstance(record, dict) and record.get("type") == "session_meta":
                    meta = _parse_meta(record, path)
                    if meta is None:
                        diagnostics.add("unverified_session_identity", journal_ref=journal_ref)
                        return None, "invalid", used
                    return meta, "valid", used
    except OSError:
        diagnostics.add("journal_unreadable", journal_ref=journal_ref)
        return None, "invalid", used
    diagnostics.add("session_metadata_not_found", journal_ref=journal_ref)
    return None, "invalid", used


def _baseline_cursor(path: Path, size: int) -> tuple[int, bool]:
    """Position a first-activation cursor without reading historical records."""
    if size <= 0:
        return 0, False
    try:
        with path.open("rb") as stream:
            stream.seek(size - 1)
            last_byte = stream.read(1)
    except OSError:
        return size, True
    return size, last_byte != b"\n"


def _iter_journals(root: Path, diagnostics: Diagnostics) -> list[Path]:
    if not root.is_dir():
        raise MonitorError("sessions_root_missing")
    root = root.resolve()
    found: list[Path] = []
    try:
        for directory, names, files in os.walk(root, followlinks=False):
            base = Path(directory)
            names[:] = sorted(
                (
                    name
                    for name in names
                    if name.casefold() not in ARCHIVE_DIRS
                    and not (base / name).is_symlink()
                ),
                reverse=True,
            )
            for name in sorted(files, reverse=True):
                if not name.lower().endswith(".jsonl"):
                    continue
                path = base / name
                if path.is_symlink() or _journal_uuid(path) is None or _archived(path, root):
                    continue
                found.append(path)
                if len(found) > MAX_FILES:
                    diagnostics.add("journal_file_cap")
                    return sorted(found[:MAX_FILES])
    except OSError:
        diagnostics.add("sessions_enumeration_incomplete")
    return sorted(found)


def _schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS monitor_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS journal_cursors (
            path_key TEXT PRIMARY KEY,
            device TEXT NOT NULL,
            inode TEXT NOT NULL,
            offset INTEGER NOT NULL,
            discard_tail INTEGER NOT NULL DEFAULT 0,
            last_seen_utc TEXT NOT NULL,
            session_id TEXT,
            thread_source TEXT,
            parent_id TEXT,
            role TEXT,
            meta_status TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS turns (
            parent_id TEXT NOT NULL,
            worker_id TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            role TEXT NOT NULL,
            model TEXT,
            deployment_id TEXT,
            started INTEGER NOT NULL DEFAULT 0,
            started_utc TEXT,
            response_count INTEGER NOT NULL DEFAULT 0,
            last_response_utc TEXT,
            terminal_type TEXT,
            terminal_utc TEXT,
            PRIMARY KEY(parent_id, worker_id, turn_id)
        );
        CREATE TABLE IF NOT EXISTS response_ids (
            parent_id TEXT NOT NULL,
            worker_id TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            response_hash TEXT NOT NULL,
            PRIMARY KEY(parent_id, worker_id, turn_id, response_hash)
        );
        CREATE TABLE IF NOT EXISTS monitor_events (
            event_id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            status TEXT NOT NULL,
            occurred_utc TEXT NOT NULL,
            parent_id TEXT,
            thread_id TEXT,
            worker_id TEXT,
            turn_id TEXT,
            deployment_id TEXT,
            role TEXT,
            verdict TEXT,
            checkpoint INTEGER,
            response_count INTEGER,
            attempt_count INTEGER,
            terminal_type TEXT,
            acknowledged_utc TEXT
        );
        CREATE TABLE IF NOT EXISTS event_tombstones (
            event_id TEXT PRIMARY KEY,
            created_utc TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS turn_tombstones (
            parent_id TEXT NOT NULL,
            worker_id TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            created_utc TEXT NOT NULL,
            PRIMARY KEY(parent_id, worker_id, turn_id)
        );
        """
    )
    cursor_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(journal_cursors)")
    }
    if "last_seen_utc" not in cursor_columns:
        conn.execute(
            "ALTER TABLE journal_cursors ADD COLUMN last_seen_utc TEXT NOT NULL DEFAULT ''"
        )
        conn.execute(
            "UPDATE journal_cursors SET last_seen_utc=? WHERE last_seen_utc=''",
            (_format_time(_now()),),
        )
    turn_columns = {row["name"] for row in conn.execute("PRAGMA table_info(turns)")}
    if "deployment_id" not in turn_columns:
        conn.execute("ALTER TABLE turns ADD COLUMN deployment_id TEXT")
    event_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(monitor_events)")
    }
    if "checkpoint" not in event_columns:
        conn.execute("ALTER TABLE monitor_events ADD COLUMN checkpoint INTEGER")
    for table in ("event_tombstones", "turn_tombstones"):
        columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if "created_utc" not in columns:
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN created_utc TEXT NOT NULL DEFAULT ''"
            )
            conn.execute(
                f"UPDATE {table} SET created_utc=? WHERE created_utc=''",
                (_format_time(_now()),),
            )


def _connect(state_path: Path) -> sqlite3.Connection:
    state_path = Path(state_path)
    if state_path.is_symlink():
        raise MonitorError("state_path_is_symlink")
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(state_path), timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        _schema(conn)
        return conn
    except (OSError, sqlite3.Error):
        raise MonitorError("state_database_unavailable") from None


def _get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute(
        "SELECT value FROM monitor_meta WHERE key = ?", (key,)
    ).fetchone()
    return row["value"] if row else None


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO monitor_meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def _meta_values(meta: SessionMeta | None) -> tuple[Any, ...]:
    if meta is None:
        return (None, None, None, None)
    return (
        meta.session_id,
        meta.thread_source,
        meta.parent_id,
        meta.role,
    )


def _insert_cursor(
    conn: sqlite3.Connection,
    path: Path,
    stat: os.stat_result,
    offset: int,
    discard_tail: bool,
    meta: SessionMeta | None,
    meta_status: str,
) -> None:
    conn.execute(
        """
        INSERT INTO journal_cursors(
            path_key, device, inode, offset, discard_tail, last_seen_utc,
            session_id, thread_source, parent_id, role, meta_status
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(path_key) DO UPDATE SET
            device=excluded.device, inode=excluded.inode, offset=excluded.offset,
            discard_tail=excluded.discard_tail, session_id=excluded.session_id,
            last_seen_utc=excluded.last_seen_utc,
            thread_source=excluded.thread_source, parent_id=excluded.parent_id,
            role=excluded.role, meta_status=excluded.meta_status
        """,
        (
            _path_key(path),
            str(stat.st_dev),
            str(stat.st_ino),
            max(0, int(offset)),
            int(discard_tail),
            _format_time(_now()),
            *_meta_values(meta),
            meta_status,
        ),
    )


def _prepare_journals(
    conn: sqlite3.Connection,
    paths: list[Path],
    diagnostics: Diagnostics,
) -> tuple[list[Path], int]:
    """Verify identity, then process parent journals before their child journals."""
    prepared: list[tuple[int, str, Path]] = []
    budget = MAX_SCAN_BYTES_TOTAL
    used_total = 0
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            diagnostics.add("journal_stat_failed", journal_ref=_journal_ref(path))
            continue
        key = _path_key(path)
        row = conn.execute(
            "SELECT * FROM journal_cursors WHERE path_key=?", (key,)
        ).fetchone()
        reset = row is not None and (
            row["device"] != str(stat.st_dev)
            or row["inode"] != str(stat.st_ino)
            or stat.st_size < row["offset"]
        )
        meta: SessionMeta | None = None
        meta_status = row["meta_status"] if row is not None and not reset else "pending"
        offset = int(row["offset"]) if row is not None and not reset else 0
        discard = bool(row["discard_tail"]) if row is not None and not reset else False
        if row is not None and not reset and meta_status == "valid":
            if row["thread_source"] == "user":
                meta = SessionMeta(row["session_id"], "user", True)
            else:
                meta = SessionMeta(
                    row["session_id"],
                    "subagent",
                    False,
                    row["parent_id"],
                    row["role"],
                )
        elif row is not None and not reset and meta_status == "invalid":
            continue
        else:
            if reset:
                diagnostics.add("journal_rotated_or_truncated", journal_ref=_journal_ref(path))
            if budget <= 0:
                diagnostics.add("metadata_scan_budget_exhausted", journal_ref=_journal_ref(path))
                break
            meta, meta_status, used = _read_meta(
                path, diagnostics, remaining_budget=budget
            )
            budget -= used
            used_total += used
            if meta_status == "pending":
                diagnostics.add("session_metadata_pending", journal_ref=_journal_ref(path))
            _insert_cursor(
                conn, path, stat, offset, discard, meta, meta_status
            )
        if meta_status != "valid" or meta is None:
            continue
        priority = 0 if meta.is_root else 1
        prepared.append((priority, path.name.casefold(), path))
    prepared.sort(key=lambda item: (item[0], item[1]))
    return [path for _priority, _name, path in prepared], used_total


def _add_event(conn: sqlite3.Connection, event: dict[str, Any]) -> None:
    if conn.execute(
        "SELECT 1 FROM event_tombstones WHERE event_id=?",
        (event["event_id"],),
    ).fetchone():
        return
    columns = (
        "event_id",
        "kind",
        "status",
        "occurred_utc",
        "parent_id",
        "thread_id",
        "worker_id",
        "turn_id",
        "deployment_id",
        "role",
        "verdict",
        "checkpoint",
        "response_count",
        "attempt_count",
        "terminal_type",
        "acknowledged_utc",
    )
    conn.execute(
        f"INSERT INTO monitor_events({','.join(columns)}) "
        f"VALUES({','.join('?' for _ in columns)}) "
        "ON CONFLICT(event_id) DO UPDATE SET "
        "occurred_utc=MIN(monitor_events.occurred_utc, excluded.occurred_utc), "
        "response_count=MAX(COALESCE(monitor_events.response_count, 0), "
        "COALESCE(excluded.response_count, 0)), "
        "attempt_count=MAX(COALESCE(monitor_events.attempt_count, 0), "
        "COALESCE(excluded.attempt_count, 0)), "
        "checkpoint=COALESCE(monitor_events.checkpoint, excluded.checkpoint), "
        "terminal_type=COALESCE(monitor_events.terminal_type, excluded.terminal_type), "
        "status=CASE WHEN monitor_events.status IN "
        "('acknowledged','resolved','reviewed') THEN monitor_events.status "
        "ELSE excluded.status END",
        tuple(event.get(column) for column in columns),
    )


def _event_rows(conn: sqlite3.Connection) -> dict[str, Any]:
    count = conn.execute(
        "SELECT COUNT(*) AS count FROM monitor_events "
        "WHERE status='pending' AND acknowledged_utc IS NULL"
    ).fetchone()["count"]
    rows = conn.execute(
        """
        SELECT * FROM monitor_events
        WHERE status='pending' AND acknowledged_utc IS NULL
        ORDER BY occurred_utc, event_id LIMIT ?
        """,
        (MAX_OUTPUT_EVENTS + 1,),
    ).fetchall()
    events: list[dict[str, Any]] = []
    for row in rows[:MAX_OUTPUT_EVENTS]:
        item: dict[str, Any] = {
            "event_id": row["event_id"],
            "type": row["kind"],
            "status": row["status"],
            "timestamp_utc": row["occurred_utc"],
        }
        for key in (
            "thread_id",
            "parent_id",
            "worker_id",
            "turn_id",
            "deployment_id",
            "role",
            "verdict",
            "checkpoint",
            "response_count",
            "attempt_count",
            "terminal_type",
        ):
            if row[key] is not None:
                item[key] = row[key]
        item["automatic_action"] = False
        if row["kind"] == "luna_handoff":
            item["requires_parent_review"] = True
        events.append(item)
    return {
        "events": events,
        "pending_count": int(count),
        "events_truncated": count > MAX_OUTPUT_EVENTS,
    }


def _deployment_for(
    conn: sqlite3.Connection, parent_id: str, before_utc: str
) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT * FROM monitor_events
        WHERE kind='deployment_start' AND thread_id=? AND occurred_utc<=?
        ORDER BY occurred_utc DESC, event_id LIMIT 1
        """,
        (parent_id, before_utc),
    ).fetchone()


def _deployment_event(
    conn: sqlite3.Connection, parent_id: str, deployment_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM monitor_events WHERE kind='deployment_start' "
        "AND thread_id=? AND deployment_id=? LIMIT 1",
        (parent_id, deployment_id),
    ).fetchone()


def _turn_tombstoned(
    conn: sqlite3.Connection, parent_id: str, worker_id: str, turn_id: str
) -> bool:
    return conn.execute(
        "SELECT 1 FROM turn_tombstones WHERE parent_id=? AND worker_id=? AND turn_id=?",
        (parent_id, worker_id, turn_id),
    ).fetchone() is not None


def _prune_state(conn: sqlite3.Connection) -> None:
    """Prune stale state while retaining pending events and active turns."""
    now = _now()
    now_text = _format_time(now)
    terminal_cutoff = _format_time(
        now - dt.timedelta(days=TERMINAL_TURN_RETENTION_DAYS)
    )
    event_cutoff = _format_time(
        now - dt.timedelta(days=ACKNOWLEDGED_EVENT_RETENTION_DAYS)
    )
    cursor_cutoff = _format_time(
        now - dt.timedelta(days=JOURNAL_CURSOR_RETENTION_DAYS)
    )
    tombstone_cutoff = _format_time(
        now - dt.timedelta(days=TOMBSTONE_RETENTION_DAYS)
    )

    stale_turns = conn.execute(
        """
        SELECT parent_id, worker_id, turn_id FROM turns AS t
        WHERE terminal_utc IS NOT NULL AND terminal_utc < ?
          AND NOT EXISTS (
              SELECT 1 FROM monitor_events AS e
              WHERE e.parent_id=t.parent_id AND e.worker_id=t.worker_id
                AND e.turn_id=t.turn_id AND e.status='pending'
          )
        """,
        (terminal_cutoff,),
    ).fetchall()
    conn.executemany(
        "INSERT OR IGNORE INTO turn_tombstones(parent_id, worker_id, turn_id, created_utc) "
        "VALUES(?, ?, ?, ?)",
        [(row["parent_id"], row["worker_id"], row["turn_id"], now_text) for row in stale_turns],
    )
    for row in stale_turns:
        key = (row["parent_id"], row["worker_id"], row["turn_id"])
        conn.execute(
            "DELETE FROM response_ids WHERE parent_id=? AND worker_id=? AND turn_id=?",
            key,
        )
        conn.execute(
            "DELETE FROM turns WHERE parent_id=? AND worker_id=? AND turn_id=?", key
        )

    stale_events = conn.execute(
        """
        SELECT event_id FROM monitor_events
        WHERE kind <> 'deployment_start' AND status IN ('acknowledged','resolved','reviewed')
          AND COALESCE(acknowledged_utc, occurred_utc) < ?
        """,
        (event_cutoff,),
    ).fetchall()
    conn.executemany(
        "INSERT OR IGNORE INTO event_tombstones(event_id, created_utc) VALUES(?, ?)",
        [(row["event_id"], now_text) for row in stale_events],
    )
    conn.executemany(
        "DELETE FROM monitor_events WHERE event_id=?",
        [(row["event_id"],) for row in stale_events],
    )
    conn.execute(
        """
        DELETE FROM journal_cursors
        WHERE last_seen_utc < ?
          AND NOT EXISTS (
              SELECT 1 FROM turns
              WHERE turns.worker_id=journal_cursors.session_id
                AND turns.terminal_utc IS NULL
          )
        """,
        (cursor_cutoff,),
    )
    conn.execute("DELETE FROM event_tombstones WHERE created_utc < ?", (tombstone_cutoff,))
    conn.execute("DELETE FROM turn_tombstones WHERE created_utc < ?", (tombstone_cutoff,))


def _markers_from_text(text: str) -> list[str]:
    markers: list[str] = []
    fence: str | None = None
    for line_number, line in enumerate(text.splitlines()):
        match = re.match(r"^( {0,3})([\x60]{3,}|~{3,})", line)
        if match:
            marker = match.group(2)
            if fence is None:
                fence = marker[0] * len(marker)
            elif marker[0] == fence[0] and len(marker) >= len(fence):
                fence = None
            continue
        if fence is not None:
            continue
        marker_match = MARKER_RE.fullmatch(line)
        if marker_match and line_number == 0:
            markers.append(marker_match.group(1))
    return markers


def _record_time(record: dict[str, Any]) -> dt.datetime | None:
    return _parse_time(record.get("timestamp"))


def _upsert_turn(
    conn: sqlite3.Connection,
    parent_id: str,
    worker_id: str,
    turn_id: str,
    role: str,
    *,
    model: str | None = None,
    deployment_id: str | None = None,
    started_utc: str | None = None,
    terminal_type: str | None = None,
    terminal_utc: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO turns(
            parent_id, worker_id, turn_id, role, model, deployment_id,
            started, started_utc, response_count, last_response_utc,
            terminal_type, terminal_utc
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?)
        ON CONFLICT(parent_id, worker_id, turn_id) DO UPDATE SET
            role=excluded.role,
            model=COALESCE(excluded.model, turns.model),
            deployment_id=COALESCE(excluded.deployment_id, turns.deployment_id),
            started=MAX(turns.started, excluded.started),
            started_utc=COALESCE(turns.started_utc, excluded.started_utc),
            terminal_type=COALESCE(excluded.terminal_type, turns.terminal_type),
            terminal_utc=COALESCE(excluded.terminal_utc, turns.terminal_utc)
        """,
        (
            parent_id,
            worker_id,
            turn_id,
            role,
            model,
            deployment_id,
            int(started_utc is not None),
            started_utc,
            terminal_type,
            terminal_utc,
        ),
    )


def _process_record(
    conn: sqlite3.Connection,
    record: Any,
    meta: SessionMeta,
    cutoff: dt.datetime,
    diagnostics: Diagnostics,
    journal_ref: str,
) -> tuple[int, bool]:
    if not isinstance(record, dict):
        diagnostics.add("non_object_record", journal_ref=journal_ref)
        return 0, False
    timestamp = _record_time(record)
    if timestamp is None:
        if record.get("type") in {"response_item", "event_msg", "turn_context", "token_usage_record"}:
            diagnostics.add("invalid_record_timestamp", journal_ref=journal_ref)
        return 0, False
    stamp = _format_time(timestamp)
    if timestamp < cutoff:
        return 0, True

    kind = record.get("type")
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return 0, True

    if meta.is_root:
        if (
            kind != "response_item"
            or payload.get("type") != "message"
            or payload.get("role") != "assistant"
            or payload.get("phase") != "commentary"
        ):
            return 0, True
        content = payload.get("content")
        if not isinstance(content, list):
            return 0, True
        added = 0
        for item in content:
            if not isinstance(item, dict) or item.get("type") != "output_text":
                continue
            text = item.get("text")
            if not isinstance(text, str):
                continue
            for deployment_id in _markers_from_text(text):
                _add_event(
                    conn,
                    {
                        "event_id": _event_id(
                            "deployment_start", meta.session_id, deployment_id
                        ),
                        "kind": "deployment_start",
                        "status": "pending",
                        "occurred_utc": stamp,
                        "thread_id": meta.session_id,
                        "deployment_id": deployment_id,
                        "verdict": "observed",
                    },
                )
                added += 1
        return added, True

    if meta.parent_id is None or meta.role is None:
        return 0, True

    turn_id = payload.get("turn_id")
    if kind == "event_msg":
        event_type = payload.get("type")
        if not _valid_uuid(turn_id):
            return 0, True
        turn_id = _norm_uuid(turn_id)
        if _turn_tombstoned(conn, meta.parent_id, meta.session_id, turn_id):
            return 0, True
        if event_type == "task_started":
            deployment = _deployment_for(conn, meta.parent_id, stamp)
            if deployment is None:
                return 0, True
            _upsert_turn(
                conn,
                meta.parent_id,
                meta.session_id,
                turn_id,
                meta.role,
                deployment_id=deployment["deployment_id"],
                started_utc=stamp,
            )
        elif event_type in {"task_complete", "turn_aborted"}:
            current = conn.execute(
                """
            SELECT started, deployment_id FROM turns
                WHERE parent_id=? AND worker_id=? AND turn_id=?
                """,
                (meta.parent_id, meta.session_id, turn_id),
            ).fetchone()
            if (
                current is None
                or not current["started"]
                or not current["deployment_id"]
                or _deployment_event(conn, meta.parent_id, current["deployment_id"]) is None
            ):
                return 0, True
            _upsert_turn(
                conn,
                meta.parent_id,
                meta.session_id,
                turn_id,
                meta.role,
                terminal_type=event_type,
                terminal_utc=stamp,
            )
        return 0, True

    if kind == "turn_context":
        if _valid_uuid(turn_id):
            turn_id = _norm_uuid(turn_id)
            current = conn.execute(
                """
                SELECT started, deployment_id FROM turns
                WHERE parent_id=? AND worker_id=? AND turn_id=?
                """,
                (meta.parent_id, meta.session_id, turn_id),
            ).fetchone()
            if (
                current is None
                or not current["started"]
                or not current["deployment_id"]
                or _deployment_event(conn, meta.parent_id, current["deployment_id"]) is None
                or _turn_tombstoned(conn, meta.parent_id, meta.session_id, turn_id)
            ):
                return 0, True
            model = payload.get("model")
            if isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", model):
                _upsert_turn(
                    conn,
                    meta.parent_id,
                    meta.session_id,
                    turn_id,
                    meta.role,
                    model=model,
                )
        return 0, True

    if kind == "token_usage_record":
        if payload.get("thread_id") != meta.session_id or not _valid_uuid(turn_id):
            diagnostics.add("unverified_response_identity", journal_ref=journal_ref)
            return 0, True
        response_id = payload.get("response_id")
        if not isinstance(response_id, str) or not response_id or len(response_id) > 512:
            diagnostics.add("unverified_response_id", journal_ref=journal_ref)
            return 0, True
        turn_id = _norm_uuid(turn_id)
        if _turn_tombstoned(conn, meta.parent_id, meta.session_id, turn_id):
            return 0, True
        turn = conn.execute(
            """
            SELECT * FROM turns
            WHERE parent_id=? AND worker_id=? AND turn_id=?
            """,
            (meta.parent_id, meta.session_id, turn_id),
        ).fetchone()
        if (
            turn is None
            or not turn["started"]
            or not turn["deployment_id"]
            or _deployment_event(conn, meta.parent_id, turn["deployment_id"]) is None
            or turn["model"] != "gpt-6-luna"
        ):
            diagnostics.add("unverified_luna_turn", journal_ref=journal_ref)
            return 0, True
        if turn["response_count"] >= MAX_RESPONSE_IDS_PER_TURN:
            diagnostics.add("response_id_cap", journal_ref=journal_ref)
            return 0, True
        response_hash = hashlib.sha256(response_id.encode("utf-8")).hexdigest()
        inserted = conn.execute(
            """
            INSERT OR IGNORE INTO response_ids(parent_id, worker_id, turn_id, response_hash)
            VALUES(?, ?, ?, ?)
            """,
            (meta.parent_id, meta.session_id, turn_id, response_hash),
        ).rowcount
        if inserted:
            conn.execute(
                """
                UPDATE turns SET response_count=response_count+1,
                    last_response_utc=?
                WHERE parent_id=? AND worker_id=? AND turn_id=?
                """,
                (stamp, meta.parent_id, meta.session_id, turn_id),
            )
        return int(bool(inserted)), True

    return 0, True


def _read_file_records(
    conn: sqlite3.Connection,
    path: Path,
    cutoff: dt.datetime,
    diagnostics: Diagnostics,
    *,
    total_remaining: int,
) -> tuple[int, int, int, bool]:
    """Read complete appended records only, advancing a persistent byte cursor."""
    journal_ref = _journal_ref(path)
    try:
        stat = path.stat()
    except OSError:
        diagnostics.add("journal_stat_failed", journal_ref=journal_ref)
        return 0, 0, 0, False
    key = _path_key(path)
    row = conn.execute(
        "SELECT * FROM journal_cursors WHERE path_key=?", (key,)
    ).fetchone()
    meta: SessionMeta | None = None
    meta_status = "pending"
    meta_bytes = 0
    offset = 0
    discard_tail = False
    reset = False
    if row is not None:
        if (
            row["device"] != str(stat.st_dev)
            or row["inode"] != str(stat.st_ino)
            or stat.st_size < row["offset"]
        ):
            diagnostics.add("journal_rotated_or_truncated", journal_ref=journal_ref)
            reset = True
        else:
            offset = int(row["offset"])
            discard_tail = bool(row["discard_tail"])
            meta_status = row["meta_status"]
            if meta_status == "valid":
                if row["thread_source"] == "user":
                    meta = SessionMeta(row["session_id"], "user", True)
                else:
                    meta = SessionMeta(
                        row["session_id"],
                        "subagent",
                        False,
                        row["parent_id"],
                        row["role"],
                    )
    if row is None or reset or meta_status == "pending":
        meta, meta_status, meta_bytes = _read_meta(
            path, diagnostics, remaining_budget=max(0, total_remaining)
        )
        total_remaining -= meta_bytes
        if row is None:
            offset = 0
        if reset:
            offset = 0
            discard_tail = False
    if meta_status != "valid" or meta is None:
        if meta_status == "invalid" and row is None:
            offset = int(stat.st_size)
        _insert_cursor(
            conn, path, stat, offset, discard_tail, meta, meta_status
        )
        return meta_bytes, 0, 0, False

    if row is None or reset:
        offset = 0
    if total_remaining <= 0:
        diagnostics.add("scan_byte_budget_exhausted", journal_ref=journal_ref)
        _insert_cursor(conn, path, stat, offset, discard_tail, meta, "valid")
        return meta_bytes, 0, 0, True

    per_file_limit = min(
        MAX_SCAN_BYTES_PER_FILE, total_remaining, max(0, stat.st_size - offset)
    )
    if per_file_limit <= 0:
        if discard_tail:
            diagnostics.add("partial_tail", journal_ref=journal_ref)
        _insert_cursor(conn, path, stat, offset, discard_tail, meta, "valid")
        return meta_bytes, 0, 0, stat.st_size > offset or discard_tail

    read_bytes = meta_bytes
    records = event_count = 0
    incomplete = False
    try:
        with path.open("rb") as stream:
            stream.seek(offset)
            end_at = offset + per_file_limit
            if discard_tail:
                remaining = max(0, end_at - stream.tell())
                skipped = stream.readline(min(MAX_LINE_BYTES + 1, remaining))
                read_bytes += len(skipped)
                if skipped.endswith(b"\n"):
                    offset = stream.tell()
                    discard_tail = False
                else:
                    offset = stream.tell()
                    incomplete = True
                    diagnostics.add("partial_tail", journal_ref=journal_ref)
            if discard_tail:
                current_size = path.stat().st_size
                backlog = current_size > offset
                _insert_cursor(conn, path, stat, offset, True, meta, "valid")
                return read_bytes, 0, 0, backlog or incomplete
            while stream.tell() < end_at:
                start = stream.tell()
                allowance = min(MAX_LINE_BYTES + 1, end_at - start)
                raw = stream.readline(allowance)
                if not raw:
                    break
                read_bytes += len(raw)
                if not raw.endswith(b"\n"):
                    if len(raw) > MAX_LINE_BYTES:
                        diagnostics.add("oversized_partial_record", journal_ref=journal_ref)
                        offset = stream.tell()
                        discard_tail = True
                    elif stream.tell() >= end_at and end_at < stat.st_size:
                        # The bounded read window ended mid-record; resume there later.
                        offset = start
                        diagnostics.add("scan_window_split_record", journal_ref=journal_ref)
                    else:
                        offset = start
                        incomplete = True
                    break
                offset = stream.tell()
                discard_tail = False
                if len(raw) > MAX_LINE_BYTES:
                    diagnostics.add("oversized_record_skipped", journal_ref=journal_ref)
                    records += 1
                    continue
                try:
                    record = json.loads(raw)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    diagnostics.add("invalid_json_record_skipped", journal_ref=journal_ref)
                    records += 1
                    continue
                records += 1
                added, _verified = _process_record(
                    conn, record, meta, cutoff, diagnostics, journal_ref
                )
                event_count += added
    except OSError:
        diagnostics.add("journal_read_failed", journal_ref=journal_ref)
        _insert_cursor(conn, path, stat, offset, discard_tail, meta, "valid")
        return read_bytes, records, event_count, True

    try:
        current_size = path.stat().st_size
    except OSError:
        current_size = stat.st_size
    backlog = current_size > offset
    if backlog:
        diagnostics.add("journal_backlog_remaining", journal_ref=journal_ref)
    if incomplete:
        diagnostics.add("partial_tail", journal_ref=journal_ref)
    _insert_cursor(conn, path, stat, offset, discard_tail, meta, "valid")
    return read_bytes, records, event_count, backlog or incomplete


def _baseline(
    conn: sqlite3.Connection,
    sessions_root: Path,
    diagnostics: Diagnostics,
) -> tuple[int, int]:
    """Persist a start horizon and skip bytes already present."""
    paths = _iter_journals(sessions_root, diagnostics)
    meta_budget = MAX_SCAN_BYTES_TOTAL
    bytes_read = files = 0
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            diagnostics.add("journal_stat_failed", journal_ref=_journal_ref(path))
            continue
        meta, status, used = _read_meta(
            path, diagnostics, remaining_budget=max(0, meta_budget)
        )
        meta_budget = max(0, meta_budget - used)
        offset, discard = _baseline_cursor(path, stat.st_size)
        if discard:
            diagnostics.add("partial_tail", journal_ref=_journal_ref(path))
        _insert_cursor(conn, path, stat, offset, discard, meta, status)
        files += 1
        bytes_read += used
    cutoff = _format_time(_now())
    _set_meta(conn, "cutoff_utc", cutoff)
    _set_meta(conn, "baseline_complete", "1")
    return files, bytes_read


def _review_path(
    checkpoint_root: Path, parent_id: str, worker_id: str, turn_id: str
) -> Path:
    return checkpoint_root / parent_id / f"{worker_id}_{turn_id}.review.json"


def _credible_review(
    checkpoint_root: Path,
    parent_id: str,
    worker_id: str,
    turn_id: str,
    expected_role: str,
    threshold: int,
) -> tuple[bool | None, dict[str, Any] | None]:
    path = _review_path(checkpoint_root, parent_id, worker_id, turn_id)
    if checkpoint_root.is_symlink():
        return None, None
    if not checkpoint_root.exists():
        return False, None
    try:
        if path.parent.is_symlink() or path.is_symlink():
            return None, None
        if not path.exists():
            return False, None
        if path.stat().st_size > MAX_CHECKPOINT_FILE_BYTES:
            return None, None
        record = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False, None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, None
    if not isinstance(record, dict):
        return None, None
    if (
        record.get("parent") != parent_id
        or record.get("worker") != worker_id
        or record.get("turn") != turn_id
        or record.get("role") != expected_role
        or type(record.get("checkpoint")) is not int
        or record.get("checkpoint", 0) < threshold
        or record.get("progress_state")
        not in {"progressing", "stalled", "completed", "blocked"}
        or record.get("action")
        not in {"continue", "escalate", "complete", "external_blocker"}
        or type(record.get("attempts")) is not int
        or record.get("attempts", -1) < 0
        or not isinstance(record.get("reasoning_blocker"), bool)
        or not isinstance(record.get("evidence_ref"), str)
        or EVIDENCE_RE.fullmatch(record.get("evidence_ref", "")) is None
        or _parse_time(record.get("reviewed_utc")) is None
    ):
        return None, None
    action = record["action"]
    progress = record["progress_state"]
    if (
        (action == "escalate" and (progress != "stalled" or not record["reasoning_blocker"]))
        or (action == "complete" and progress != "completed")
        or (action == "external_blocker" and progress != "blocked")
    ):
        return None, None
    return True, record


def _resolved_handoff(
    checkpoint_root: Path, parent_id: str, worker_id: str, turn_id: str
) -> tuple[bool | None, str | None]:
    path = checkpoint_root / parent_id / f"{worker_id}_{turn_id}.resolved.json"
    if checkpoint_root.is_symlink():
        return None, None
    if not checkpoint_root.exists():
        return False, None
    try:
        if path.parent.is_symlink() or path.is_symlink():
            return None, None
        if not path.exists():
            return False, None
        if path.stat().st_size > MAX_CHECKPOINT_FILE_BYTES:
            return None, None
        record = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False, None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, None
    if not isinstance(record, dict):
        return None, None
    if (
        record.get("parent") != parent_id
        or record.get("worker") != worker_id
        or record.get("turn") != turn_id
        or record.get("outcome") not in {"hydrogen", "terra", "blocked", "accepted"}
        or record.get("source") != "parent_attestation"
        or not isinstance(record.get("evidence_ref"), str)
        or EVIDENCE_RE.fullmatch(record.get("evidence_ref", "")) is None
    ):
        return None, None
    return True, record["outcome"]


def _terminal_evidence(
    conn: sqlite3.Connection,
    checkpoint_root: Path,
    sessions_root: Path,
    parent_id: str,
    worker_id: str,
    turn_id: str,
    role: str,
) -> str | None:
    row = conn.execute(
        """
        SELECT terminal_type FROM turns
        WHERE parent_id=? AND worker_id=? AND turn_id=? AND role=?
        """,
        (parent_id, worker_id, turn_id, role),
    ).fetchone()
    if row and row["terminal_type"] in {"task_complete", "turn_aborted"}:
        return row["terminal_type"]

    cache = checkpoint_root / parent_id / f"{worker_id}_{turn_id}.count.json"
    if not cache.exists() or cache.is_symlink():
        return None
    try:
        if cache.stat().st_size > MAX_CHECKPOINT_FILE_BYTES:
            return None
        data = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if (
        not isinstance(data, dict)
        or data.get("started") is not True
        or data.get("terminal") is not True
        or data.get("models") != ["gpt-6-luna"]
        or not isinstance(data.get("ids"), list)
        or len(data["ids"]) > 8192
        or any(not isinstance(item, str) or not item for item in data["ids"])
    ):
        return None
    identity = data.get("identity")
    if not isinstance(identity, list) or len(identity) != 3:
        return None
    journal_id = _norm_uuid(worker_id)
    try:
        candidates = [
            path
            for path in _iter_journals(sessions_root, Diagnostics())
            if _journal_uuid(path) == journal_id
        ]
        if len(candidates) != 1:
            return None
        path = candidates[0]
        stat = path.stat()
        if (
            str(path.resolve()) != identity[0]
            or stat.st_dev != identity[1]
            or stat.st_ino != identity[2]
        ):
            return None
        meta, meta_status, _ = _read_meta(
            path, Diagnostics(), remaining_budget=MAX_META_BYTES
        )
        if (
            meta_status != "valid"
            or meta is None
            or meta.session_id != journal_id
            or meta.parent_id != parent_id
            or meta.role != role
        ):
            return None
    except OSError:
        return None
    return "verified_guard_terminal"


def _read_checkpoint_state(
    conn: sqlite3.Connection,
    checkpoint_root: Path,
    sessions_root: Path,
    cutoff: dt.datetime,
    diagnostics: Diagnostics,
) -> None:
    if not checkpoint_root.exists():
        diagnostics.add("checkpoint_state_missing")
        return
    if not checkpoint_root.is_dir() or checkpoint_root.is_symlink():
        diagnostics.add("checkpoint_state_unavailable")
        return
    try:
        parent_dirs = sorted(checkpoint_root.iterdir())
    except OSError:
        diagnostics.add("checkpoint_state_unavailable")
        return
    count = 0
    deployments = conn.execute(
        "SELECT thread_id FROM monitor_events WHERE kind='deployment_start'"
    ).fetchall()
    marked_parents = {row["thread_id"] for row in deployments}

    # A parent resolution suppresses a formerly pending handoff.
    for row in conn.execute(
        "SELECT event_id, parent_id, worker_id, turn_id FROM monitor_events "
        "WHERE kind='luna_handoff' AND status='pending'"
    ).fetchall():
        resolved, _ = _resolved_handoff(
            checkpoint_root, row["parent_id"], row["worker_id"], row["turn_id"]
        )
        if resolved is True:
            conn.execute(
                "UPDATE monitor_events SET status='resolved' WHERE event_id=?",
                (row["event_id"],),
            )

    for parent_dir in parent_dirs:
        if count >= MAX_FILES:
            diagnostics.add("checkpoint_file_cap")
            break
        parent_id = parent_dir.name.lower()
        if not _valid_uuid(parent_id) or parent_dir.is_symlink() or parent_id not in marked_parents:
            continue
        try:
            reviews = sorted(parent_dir.glob("*.review.json"))
        except OSError:
            diagnostics.add("checkpoint_state_unavailable")
            continue
        for review_path in reviews:
            count += 1
            if count > MAX_FILES:
                diagnostics.add("checkpoint_file_cap")
                break
            if review_path.is_symlink():
                diagnostics.add("unsafe_checkpoint_file")
                continue
            match = re.fullmatch(
                r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})_"
                r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.review\.json",
                review_path.name,
                re.I,
            )
            if not match:
                continue
            worker_id, turn_id = (part.lower() for part in match.groups())
            try:
                if review_path.stat().st_size > MAX_CHECKPOINT_FILE_BYTES:
                    diagnostics.add("checkpoint_file_too_large")
                    continue
                review = json.loads(review_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                diagnostics.add("checkpoint_file_unreadable")
                continue
            if not isinstance(review, dict):
                diagnostics.add("unverified_checkpoint_handoff")
                continue
            if (
                review.get("parent") != parent_id
                or review.get("worker") != worker_id
                or review.get("turn") != turn_id
                or review.get("role") not in ROLES
                or review.get("action") != "escalate"
                or review.get("progress_state") != "stalled"
                or review.get("reasoning_blocker") is not True
                or type(review.get("attempts")) is not int
                or review.get("attempts", 0) < 1
                or type(review.get("iterations")) is not int
                or review.get("iterations", 0) < 0
                or type(review.get("checkpoint")) is not int
                or review.get("checkpoint", 0) < 30
                or review.get("iterations", 0) < review.get("checkpoint", 0)
                or (
                    review.get("role") == "default_executor"
                    and review.get("checkpoint") == 30
                    and review.get("attempts", 0) < 2
                )
                or not isinstance(review.get("evidence_ref"), str)
                or EVIDENCE_RE.fullmatch(review.get("evidence_ref", "")) is None
            ):
                diagnostics.add("unverified_checkpoint_handoff")
                continue
            reviewed = _parse_time(review.get("reviewed_utc"))
            if reviewed is None or reviewed < cutoff:
                continue
            reviewed_stamp = _format_time(reviewed)
            tracked_turn = conn.execute(
                """
                SELECT role, deployment_id, started_utc FROM turns
                WHERE parent_id=? AND worker_id=? AND turn_id=?
                """,
                (parent_id, worker_id, turn_id),
            ).fetchone()
            started = _parse_time(tracked_turn["started_utc"]) if tracked_turn else None
            if (
                tracked_turn is None
                or tracked_turn["role"] != review["role"]
                or not isinstance(tracked_turn["deployment_id"], str)
                or started is None
                or started < cutoff
            ):
                diagnostics.add("handoff_outside_monitor_horizon")
                continue
            deployment = _deployment_event(
                conn, parent_id, tracked_turn["deployment_id"]
            )
            if deployment is None:
                continue
            resolved, _ = _resolved_handoff(
                checkpoint_root, parent_id, worker_id, turn_id
            )
            handoff_id = _event_id("luna_handoff", parent_id, worker_id, turn_id)
            if resolved is True:
                conn.execute(
                    "UPDATE monitor_events SET status='resolved' WHERE event_id=?",
                    (handoff_id,),
                )
                continue
            if resolved is None:
                diagnostics.add("unverified_checkpoint_resolution")
                continue
            terminal = _terminal_evidence(
                conn,
                checkpoint_root,
                sessions_root,
                parent_id,
                worker_id,
                turn_id,
                review["role"],
            )
            if terminal is None:
                diagnostics.add("handoff_not_terminal")
                continue
            _add_event(
                conn,
                {
                    "event_id": handoff_id,
                    "kind": "luna_handoff",
                    "status": "pending",
                    "occurred_utc": reviewed_stamp,
                    "parent_id": parent_id,
                    "thread_id": parent_id,
                    "worker_id": worker_id,
                    "turn_id": turn_id,
                    "deployment_id": deployment["deployment_id"],
                    "role": review["role"],
                    "verdict": "stalled",
                    "checkpoint": review["checkpoint"],
                    "response_count": review["iterations"],
                    "attempt_count": review["attempts"],
                    "terminal_type": terminal,
                },
            )


def _add_checkpoint_observations(
    conn: sqlite3.Connection,
    checkpoint_root: Path,
    cutoff: dt.datetime,
    diagnostics: Diagnostics,
) -> None:
    rows = conn.execute(
        """
        SELECT parent_id, worker_id, turn_id, role, model, started,
               started_utc, deployment_id, response_count, last_response_utc
        FROM turns
        WHERE started=1 AND model='gpt-6-luna' AND role IN ('explorer','default_executor')
        """
    ).fetchall()
    for row in rows:
        threshold = 20 if row["role"] == "explorer" else 25
        turn_id = row["turn_id"]
        parent_id = row["parent_id"]
        worker_id = row["worker_id"]
        last_activity = _parse_time(row["last_response_utc"])
        started = _parse_time(row["started_utc"])
        if row["response_count"] < threshold or last_activity is None:
            continue
        deployment_id = row["deployment_id"]
        if not isinstance(deployment_id, str):
            diagnostics.add("turn_outside_marked_deployment")
            continue
        deployment = _deployment_event(conn, parent_id, deployment_id)
        if deployment is None:
            continue
        review_state, _review = _credible_review(
            checkpoint_root, parent_id, worker_id, turn_id, row["role"], threshold
        )
        event_id = _event_id(
            "checkpoint_review_due", parent_id, worker_id, turn_id, str(threshold)
        )
        if review_state is True:
            conn.execute(
                "UPDATE monitor_events SET status='reviewed' "
                "WHERE event_id=? AND status='pending'",
                (event_id,),
            )
            continue
        if review_state is None:
            diagnostics.add("checkpoint_review_unverified")
            continue
        if started is None or started < cutoff:
            diagnostics.add("turn_predates_monitor_horizon")
            continue
        _add_event(
            conn,
            {
                "event_id": event_id,
                "kind": "checkpoint_review_due",
                "status": "pending",
                "occurred_utc": _format_time(last_activity),
                "parent_id": parent_id,
                "thread_id": parent_id,
                "worker_id": worker_id,
                "turn_id": turn_id,
                "deployment_id": deployment["deployment_id"],
                "role": row["role"],
                "verdict": "review_due_advisory",
                "checkpoint": threshold,
                "response_count": row["response_count"],
            },
        )


def scan_once(
    sessions_root: Path | str | None = None,
    state_path: Path | str | None = None,
    checkpoint_state: Path | str | None = None,
    cutoff_utc: str | None = None,
) -> dict[str, Any]:
    """Scan one bounded journal window and return metadata-only JSON data."""
    sessions_root = Path(sessions_root or default_sessions_root()).expanduser()
    state_path = Path(state_path or default_state_path()).expanduser()
    checkpoint_state = Path(checkpoint_state or default_checkpoint_state()).expanduser()
    diagnostics = Diagnostics()
    explicit_cutoff = _parse_time(cutoff_utc) if cutoff_utc is not None else None
    if cutoff_utc is not None and explicit_cutoff is None:
        raise MonitorError("invalid_cutoff_utc")

    conn = _connect(state_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        saved_cutoff = _get_meta(conn, "cutoff_utc")
        if saved_cutoff is not None:
            cutoff = _parse_time(saved_cutoff)
            if cutoff is None:
                raise MonitorError("invalid_saved_cutoff")
            if explicit_cutoff is not None and explicit_cutoff != cutoff:
                raise MonitorError("cutoff_already_persisted")
            baseline = False
        elif explicit_cutoff is not None:
            cutoff = explicit_cutoff
            _set_meta(conn, "cutoff_utc", _format_time(cutoff))
            _set_meta(conn, "baseline_complete", "0")
            baseline = False
        else:
            before_files, baseline_bytes = _baseline(conn, sessions_root, diagnostics)
            cutoff = _parse_time(_get_meta(conn, "cutoff_utc")) or _now()
            conn.commit()
            return {
                "status": "baseline_initialized",
                "coverage": {
                    "cutoff_utc": _format_time(cutoff),
                    "scanned_utc": _format_time(cutoff),
                    "evidence_horizon": {
                        "from_utc": _format_time(cutoff),
                        "through_utc": _format_time(cutoff),
                        "complete": diagnostics.gaps == 0,
                    },
                    "complete": diagnostics.gaps == 0,
                    "journal_files": before_files,
                    "records_read": 0,
                    "bytes_read": baseline_bytes,
                    "gaps": diagnostics.gaps,
                },
                "diagnostics": diagnostics.render(),
                **_event_rows(conn),
            }

        if not sessions_root.is_dir():
            raise MonitorError("sessions_root_missing")
        discovered = _iter_journals(sessions_root, diagnostics)
        paths, metadata_bytes = _prepare_journals(conn, discovered, diagnostics)
        remaining = max(0, MAX_SCAN_BYTES_TOTAL - metadata_bytes)
        files_read = records_read = 0
        bytes_read = metadata_bytes
        has_backlog = False
        for path in paths:
            if remaining <= 0:
                diagnostics.add("scan_byte_budget_exhausted", journal_ref=_journal_ref(path))
                has_backlog = True
                break
            read_bytes, records, events, backlog = _read_file_records(
                conn,
                path,
                cutoff,
                diagnostics,
                total_remaining=remaining,
            )
            remaining -= read_bytes
            bytes_read += read_bytes
            records_read += records
            files_read += 1
            has_backlog = has_backlog or backlog

        _add_checkpoint_observations(conn, checkpoint_state, cutoff, diagnostics)
        _read_checkpoint_state(
            conn, checkpoint_state, sessions_root, cutoff, diagnostics
        )
        _prune_state(conn)
        scan_time = _format_time(_now())
        conn.commit()
        complete = diagnostics.gaps == 0 and not has_backlog
        return {
            "status": "scanned",
            "coverage": {
                "cutoff_utc": _format_time(cutoff),
                "scanned_utc": scan_time,
                "evidence_horizon": {
                    "from_utc": _format_time(cutoff),
                    "through_utc": scan_time,
                    "complete": complete,
                },
                "complete": complete,
                "journal_files": len(discovered),
                "files_read": files_read,
                "records_read": records_read,
                "bytes_read": bytes_read,
                "gaps": diagnostics.gaps,
            },
            "diagnostics": diagnostics.render(),
            **_event_rows(conn),
        }
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def list_pending(state_path: Path | str | None = None) -> dict[str, Any]:
    conn = _connect(Path(state_path or default_state_path()).expanduser())
    try:
        cutoff = _get_meta(conn, "cutoff_utc")
        if cutoff is None:
            raise MonitorError("state_not_initialized")
        return {
            "status": "listed",
            "coverage": {"cutoff_utc": cutoff},
            **_event_rows(conn),
        }
    finally:
        conn.close()


def acknowledge(event_id: str, state_path: Path | str | None = None) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{64}", event_id or ""):
        raise MonitorError("invalid_event_id")
    conn = _connect(Path(state_path or default_state_path()).expanduser())
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT status FROM monitor_events WHERE event_id=?", (event_id,)
        ).fetchone()
        if row is None:
            raise MonitorError("event_not_found")
        if row["status"] == "pending":
            conn.execute(
                "UPDATE monitor_events SET status='acknowledged', acknowledged_utc=? "
                "WHERE event_id=?",
                (_format_time(_now()), event_id),
            )
            status = "acknowledged"
        else:
            status = row["status"]
        conn.commit()
        return {"status": status, "event_id": event_id}
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan", help="read one bounded journal window")
    scan.add_argument("--sessions-root", type=Path, default=default_sessions_root())
    scan.add_argument("--state", type=Path, default=default_state_path())
    scan.add_argument("--checkpoint-state", type=Path, default=default_checkpoint_state())
    scan.add_argument(
        "--cutoff-utc",
        help="set a fixed initial UTC horizon (useful for controlled replay and fixtures)",
    )
    listing = sub.add_parser("list", help="list unacknowledged events")
    listing.add_argument("--state", type=Path, default=default_state_path())
    ack = sub.add_parser("ack", help="acknowledge one listed event ID")
    ack.add_argument("event_id")
    ack.add_argument("--state", type=Path, default=default_state_path())
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "scan":
            result = scan_once(
                args.sessions_root,
                args.state,
                args.checkpoint_state,
                args.cutoff_utc,
            )
        elif args.command == "list":
            result = list_pending(args.state)
        else:
            result = acknowledge(args.event_id, args.state)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 0
    except MonitorError as error:
        print(
            json.dumps({"status": "error", "code": str(error)}, separators=(",", ":")),
            file=sys.stderr,
        )
        return 2
    except sqlite3.Error:
        print(
            json.dumps({"status": "error", "code": "state_database_error"}, separators=(",", ":")),
            file=sys.stderr,
        )
        return 2
    except OSError:
        print(
            json.dumps({"status": "error", "code": "io_error"}, separators=(",", ":")),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
