#!/usr/bin/env python3
"""Compile deployment-scoped Codex rollout token usage without reading prose."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator


DEPLOYMENT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MARKER_PREFIX = "codex-workflow-deployment-start:"
TOOL_OUTPUT_TYPES = frozenset({"function_call_output", "custom_tool_call_output"})
WAIT_TOOL_NAMES = frozenset({"wait", "wait_agent", "sleep", "clock__sleep"})
COMPACTION_TYPES = frozenset(
    {"compacted", "compaction", "compaction_started", "compaction_completed"}
)


class ReportError(ValueError):
    """Raised when rollout evidence cannot support a trustworthy report."""


@dataclass(frozen=True)
class Session:
    session_id: str
    path: Path
    timestamp: datetime
    parent_id: str | None
    task_name: str | None
    role: str | None


@dataclass
class Usage:
    rollouts: int = 0
    cached_input_tokens: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, other: "Usage") -> None:
        self.rollouts += other.rollouts
        self.cached_input_tokens += other.cached_input_tokens
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens


@dataclass
class Row:
    agent: str
    quantity: int
    usage: Usage
    first_activity: datetime


@dataclass
class ProfileRow:
    agent: str
    sessions: int = 0
    raw_usage: Usage = field(default_factory=Usage)
    own_usage: Usage = field(default_factory=Usage)
    inherited_usage: Usage = field(default_factory=Usage)
    inherited_token_events: int = 0
    possible_inherited_token_events: int = 0
    unmeasured_token_events: int = 0
    repeated_token_deliveries: int = 0
    ambiguous_token_repeats: int = 0
    counter_resets: int = 0
    tool_call_ids: set[str] = field(default_factory=set)
    inherited_tool_events: int = 0
    repeated_tool_deliveries: int = 0
    unattributed_tool_events: int = 0
    wait_call_ids: set[str] = field(default_factory=set)
    wait_intervals: list[tuple[datetime, datetime]] = field(default_factory=list)
    unresolved_waits: int = 0
    compaction_markers: int = 0


def parse_time(raw: str, *, field: str) -> datetime:
    if not isinstance(raw, str) or not raw:
        raise ReportError(f"{field} must be a non-empty RFC3339 timestamp")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as error:
        raise ReportError(f"invalid {field}: {raw!r}") from error
    if parsed.tzinfo is None:
        raise ReportError(f"{field} must include a timezone: {raw!r}")
    return parsed.astimezone(timezone.utc)


def iter_jsonl(path: Path, warnings: list[str]) -> Iterator[dict[str, Any]]:
    try:
        with path.open("rb") as stream:
            line_number = 0
            while True:
                line = stream.readline()
                if not line:
                    break
                line_number += 1
                try:
                    value = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    if not line.endswith(b"\n"):
                        warnings.append(
                            f"ignored incomplete trailing record in {path.name}"
                        )
                        break
                    raise ReportError(
                        f"malformed JSONL record {path.name}:{line_number}"
                    ) from error
                if not isinstance(value, dict):
                    raise ReportError(
                        f"JSONL record is not an object: {path.name}:{line_number}"
                    )
                yield value
    except OSError as error:
        raise ReportError(f"cannot read rollout {path}: {error}") from error


def session_from_path(path: Path, warnings: list[str]) -> Session | None:
    for index, record in enumerate(iter_jsonl(path, warnings)):
        if record.get("type") != "session_meta":
            if index >= 127:
                break
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict):
            raise ReportError(f"invalid session metadata in {path.name}")
        session_id = payload.get("id") or payload.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            raise ReportError(f"session metadata has no ID in {path.name}")
        timestamp = parse_time(
            payload.get("timestamp") or record.get("timestamp"),
            field=f"session timestamp in {path.name}",
        )
        parent_id = task_name = role = None
        source = payload.get("source")
        if isinstance(source, dict):
            subagent = source.get("subagent")
            if isinstance(subagent, dict):
                spawn = subagent.get("thread_spawn")
                if isinstance(spawn, dict):
                    parent_id = _optional_string(spawn.get("parent_thread_id"))
                    task_name = _optional_string(spawn.get("agent_path"))
                    role = _optional_string(spawn.get("agent_role"))
        return Session(session_id, path, timestamp, parent_id, task_name, role)
    return None


def _optional_string(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def build_index(sessions_root: Path, warnings: list[str]) -> dict[str, Session]:
    if not sessions_root.is_dir():
        raise ReportError(f"Codex sessions directory is missing: {sessions_root}")
    result: dict[str, Session] = {}
    for path in sessions_root.rglob("*.jsonl"):
        if not path.is_file():
            continue
        session = session_from_path(path, warnings)
        if session is None:
            continue
        previous = result.get(session.session_id)
        if previous is not None and previous.path != session.path:
            raise ReportError(f"duplicate rollout session ID: {session.session_id}")
        result[session.session_id] = session
    return result


def message_texts(
    record: dict[str, Any], *, roles: frozenset[str]
) -> Iterable[str]:
    if record.get("type") != "response_item":
        return ()
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return ()
    if payload.get("type") != "message" or payload.get("role") not in roles:
        return ()
    content = payload.get("content")
    if not isinstance(content, list):
        return ()
    return tuple(
        item.get("text")
        for item in content
        if isinstance(item, dict)
        and item.get("type") in {"input_text", "output_text"}
        and isinstance(item.get("text"), str)
    )


def user_texts(record: dict[str, Any]) -> Iterable[str]:
    return message_texts(record, roles=frozenset({"user"}))


def record_time(record: dict[str, Any], *, path: Path) -> datetime:
    return parse_time(record.get("timestamp"), field=f"record timestamp in {path.name}")


def find_boundary(
    root: Session, deployment_id: str, warnings: list[str]
) -> datetime:
    marker = f"{MARKER_PREFIX} {deployment_id}"
    marker_pattern = re.compile(re.escape(marker) + r"(?![a-z0-9_-])")
    marker_times: list[datetime] = []
    for record in iter_jsonl(root.path, warnings):
        texts = message_texts(record, roles=frozenset({"assistant"}))
        if any(marker_pattern.search(text) for text in texts):
            marker_times.append(record_time(record, path=root.path))
    if not marker_times:
        raise ReportError(
            f"deployment marker {marker!r} was not found in the main-agent rollout"
        )
    marker_time = min(marker_times)

    candidates: list[datetime] = []
    for record in iter_jsonl(root.path, warnings):
        timestamp = record_time(record, path=root.path)
        if timestamp > marker_time:
            continue
        if tuple(user_texts(record)):
            candidates.append(timestamp)
    if not candidates:
        raise ReportError("no main-agent user turn precedes the deployment marker")
    return max(candidates)


def descendants(root_id: str, index: dict[str, Session]) -> list[Session]:
    by_parent: dict[str, list[Session]] = defaultdict(list)
    for session in index.values():
        if session.parent_id is not None:
            by_parent[session.parent_id].append(session)
    result: list[Session] = []
    queue = deque([root_id])
    seen = {root_id}
    while queue:
        parent = queue.popleft()
        for child in sorted(
            by_parent.get(parent, ()), key=lambda item: (item.timestamp, item.session_id)
        ):
            if child.session_id in seen:
                raise ReportError(f"cycle in session ancestry at {child.session_id}")
            seen.add(child.session_id)
            result.append(child)
            queue.append(child.session_id)
    return result


def _token_integer(value: Any, *, field: str, path: Path) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ReportError(f"invalid {field} in {path.name}")
    return value


def usage_from_record(record: dict[str, Any], path: Path) -> Usage | None:
    if record.get("type") != "event_msg":
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict) or payload.get("type") != "token_count":
        return None
    info = payload.get("info")
    if not isinstance(info, dict):
        return None
    usage = info.get("last_token_usage")
    if not isinstance(usage, dict):
        return None
    input_tokens = _token_integer(
        usage.get("input_tokens"), field="input token count", path=path
    )
    output_tokens = _token_integer(
        usage.get("output_tokens"), field="output token count", path=path
    )
    cached = usage.get("cached_input_tokens")
    if cached is None:
        details = usage.get("input_tokens_details")
        if isinstance(details, dict):
            cached = details.get("cached_tokens")
    cached_tokens = _token_integer(
        cached, field="cached-input token count", path=path
    )
    if cached_tokens > input_tokens:
        raise ReportError(f"cached-input tokens exceed input tokens in {path.name}")
    return Usage(1, cached_tokens, input_tokens, output_tokens)


def aggregate_session(
    session: Session,
    start: datetime,
    end: datetime,
    warnings: list[str],
) -> Usage:
    total = Usage()
    for record in iter_jsonl(session.path, warnings):
        usage = usage_from_record(record, session.path)
        if usage is None:
            continue
        timestamp = record_time(record, path=session.path)
        if start <= timestamp <= end:
            total.add(usage)
    return total


def compile_rows(
    root: Session,
    index: dict[str, Session],
    start: datetime,
    end: datetime,
    warnings: list[str],
    usage_by_session: dict[str, Usage] | None = None,
) -> list[Row]:
    grouped_usage: dict[str, Usage] = defaultdict(Usage)
    grouped_tasks: dict[str, set[str]] = defaultdict(set)
    first_activity: dict[str, datetime] = {}

    for child in descendants(root.session_id, index):
        usage = (usage_by_session[child.session_id] if usage_by_session is not None
                 else aggregate_session(child, start, end, warnings))
        spawned_in_window = start <= child.timestamp <= end
        if not spawned_in_window and usage.rollouts == 0:
            continue
        role = child.role or "unclassified"
        task_name = child.task_name or f"session:{child.session_id}"
        grouped_usage[role].add(usage)
        grouped_tasks[role].add(task_name)
        activity = max(start, child.timestamp)
        first_activity[role] = min(first_activity.get(role, activity), activity)

    rows = [
        Row(role, len(grouped_tasks[role]), usage, first_activity[role])
        for role, usage in grouped_usage.items()
    ]
    rows.sort(key=lambda row: (row.first_activity, row.agent))
    root_usage = (usage_by_session[root.session_id] if usage_by_session is not None
                  else aggregate_session(root, start, end, warnings))
    rows.append(Row("main agent", 1, root_usage, start))
    return rows


def _is_token_count_record(record: dict[str, Any]) -> bool:
    payload = record.get("payload")
    return (
        record.get("type") == "event_msg"
        and isinstance(payload, dict)
        and payload.get("type") == "token_count"
    )


def _record_signature(
    record: dict[str, Any], *, include_timestamp: bool = False
) -> str:
    fields = record if include_timestamp else {
        key: value for key, value in record.items() if key != "timestamp"
    }
    return json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _stable_event_id(record: dict[str, Any]) -> str | None:
    payload = record.get("payload")
    candidates = [record]
    if isinstance(payload, dict):
        candidates.append(payload)
        info = payload.get("info")
        if isinstance(info, dict):
            candidates.append(info)
    for candidate in candidates:
        for key in ("event_id", "record_id"):
            value = candidate.get(key)
            if isinstance(value, str) and value:
                return value
    return None


def _tool_call(record: dict[str, Any]) -> tuple[str | None, str] | None:
    if record.get("type") != "response_item":
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return None
    kind = payload.get("type")
    if not isinstance(kind, str) or not kind.endswith("_call"):
        return None
    call_id = payload.get("call_id") or payload.get("id")
    if not isinstance(call_id, str) or not call_id:
        call_id = None
    name = payload.get("name") or payload.get("tool_name")
    return call_id, name if isinstance(name, str) and name else str(kind)


def _is_wait_tool(name: str) -> bool:
    leaf = name.rsplit(".", 1)[-1].split("__")[-1]
    return leaf in WAIT_TOOL_NAMES


def _tool_output_id(record: dict[str, Any]) -> str | None:
    if record.get("type") != "response_item":
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict) or payload.get("type") not in TOOL_OUTPUT_TYPES:
        return None
    call_id = payload.get("call_id")
    return call_id if isinstance(call_id, str) and call_id else None


def _compaction_marker(record: dict[str, Any]) -> bool:
    if record.get("type") in COMPACTION_TYPES:
        return True
    payload = record.get("payload")
    return isinstance(payload, dict) and payload.get("type") in COMPACTION_TYPES


def _profile_timestamp(
    record: dict[str, Any], path: Path, warnings: list[str]
) -> datetime | None:
    raw = record.get("timestamp")
    if not isinstance(raw, str) or not raw:
        warnings.append(f"profile event has no timestamp in {path.name}")
        return None
    try:
        return parse_time(raw, field=f"record timestamp in {path.name}")
    except ReportError:
        warnings.append(f"profile event has an invalid timestamp in {path.name}")
        return None


def _token_events(
    session: Session,
    records: list[dict[str, Any]],
    timestamps: dict[int, datetime | None],
) -> list[tuple[dict[str, Any], datetime | None, Usage | None]]:
    return [
        (record, timestamps[id(record)], usage_from_record(record, session.path))
        for record in records
        if _is_token_count_record(record)
    ]


def _inherited_prefix_length(
    child_events: list[tuple[dict[str, Any], datetime | None, Usage | None]],
    parent_events: list[tuple[dict[str, Any], datetime | None, Usage | None]],
    child_start: datetime,
) -> tuple[int, int]:
    history = [
        event for event in parent_events
        if event[1] is not None and event[1] <= child_start
    ]
    matched = 0
    for child_event, parent_event in zip(child_events, history):
        if _record_signature(child_event[0]) != _record_signature(parent_event[0]):
            break
        matched += 1
    if not matched:
        return 0, 0
    # A matching payload alone cannot prove inheritance: a child's first
    # response can have identical counters but a different event timestamp.
    unchanged_timestamps = all(
        child_events[index][1] == history[index][1]
        for index in range(matched)
    )
    stable_identities = all(
        _stable_event_id(child_events[index][0]) is not None
        and _stable_event_id(child_events[index][0])
        == _stable_event_id(history[index][0])
        for index in range(matched)
    )
    if unchanged_timestamps or stable_identities:
        return matched, 0
    return 0, matched


def _cumulative_counters(record: dict[str, Any]) -> dict[str, int] | None:
    payload = record.get("payload")
    info = payload.get("info") if isinstance(payload, dict) else None
    totals = info.get("total_token_usage") if isinstance(info, dict) else None
    if not isinstance(totals, dict):
        return None
    result: dict[str, int] = {}
    for field in ("input_tokens", "output_tokens"):
        value = totals.get(field)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        result[field] = value
    cached = totals.get("cached_input_tokens")
    if cached is None:
        details = totals.get("input_tokens_details")
        cached = details.get("cached_tokens") if isinstance(details, dict) else None
    if isinstance(cached, int) and not isinstance(cached, bool) and cached >= 0:
        result["cached_input_tokens"] = cached
    return result


def _interval_union_seconds(
    intervals: list[tuple[datetime, datetime]],
) -> float:
    if not intervals:
        return 0.0
    merged: list[list[datetime]] = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        elif end > merged[-1][1]:
            merged[-1][1] = end
    return sum((end - start).total_seconds() for start, end in merged)


def profile_deployment(
    root: Session,
    index: dict[str, Session],
    start: datetime,
    cutoff: datetime,
    warnings: list[str],
    usage_by_session: dict[str, Usage] | None = None,
) -> dict[str, Any]:
    """Profile local rollout metadata without reading message text."""
    sessions = [root, *descendants(root.session_id, index)]
    records_by_session: dict[str, list[dict[str, Any]]] = {}
    observed_end = start
    for session in sessions:
        selected: list[dict[str, Any]] = []
        standard_usage = Usage()
        for record in iter_jsonl(session.path, warnings):
            if usage_by_session is not None:
                usage = usage_from_record(record, session.path)
                if usage is not None and start <= record_time(record, path=session.path) <= cutoff:
                    standard_usage.add(usage)
            raw_timestamp = record.get("timestamp")
            if isinstance(raw_timestamp, str) and raw_timestamp:
                try:
                    observed = parse_time(
                        raw_timestamp, field=f"record timestamp in {session.path.name}"
                    )
                except ReportError:
                    observed = None
                if observed is not None and observed <= cutoff and observed > observed_end:
                    observed_end = observed

            if _is_token_count_record(record):
                token_event = {
                    "timestamp": raw_timestamp,
                    "type": "event_msg",
                    "payload": record.get("payload"),
                }
                for key in ("event_id", "record_id"):
                    value = record.get(key)
                    if isinstance(value, str) and value:
                        token_event[key] = value
                selected.append(token_event)
                continue
            call = _tool_call(record)
            if call is not None:
                call_id, name = call
                selected.append(
                    {
                        "timestamp": raw_timestamp,
                        "type": "response_item",
                        "payload": {
                            "type": record["payload"].get("type"),
                            "call_id": call_id,
                            "name": name,
                        },
                    }
                )
                continue
            output_id = _tool_output_id(record)
            if output_id is not None:
                selected.append(
                    {
                        "timestamp": raw_timestamp,
                        "type": "response_item",
                        "payload": {
                            "type": record["payload"].get("type"),
                            "call_id": output_id,
                        },
                    }
                )
                continue
            if _compaction_marker(record):
                payload = record.get("payload")
                marker: dict[str, Any] = {"timestamp": raw_timestamp}
                if record.get("type") in COMPACTION_TYPES:
                    marker["type"] = record.get("type")
                elif isinstance(payload, dict):
                    marker["type"] = "event_msg"
                    marker["payload"] = {"type": payload.get("type")}
                selected.append(marker)
        records_by_session[session.session_id] = selected
        if usage_by_session is not None:
            usage_by_session[session.session_id] = standard_usage
    timestamps_by_session: dict[str, dict[int, datetime | None]] = {}
    events_by_session: dict[
        str, list[tuple[dict[str, Any], datetime | None, Usage | None]]
    ] = {}
    for session in sessions:
        records = records_by_session[session.session_id]
        timestamps: dict[int, datetime | None] = {}
        for record in records:
            if (
                _is_token_count_record(record)
                or _tool_call(record) is not None
                or _tool_output_id(record) is not None
                or _compaction_marker(record)
            ):
                timestamps[id(record)] = _profile_timestamp(
                    record, session.path, warnings
                )
        timestamps_by_session[session.session_id] = timestamps
        events_by_session[session.session_id] = _token_events(
            session, records, timestamps
        )

    profile_rows: dict[str, ProfileRow] = {}
    all_wait_intervals: list[tuple[datetime, datetime]] = []
    for session in sessions:
        agent = "main agent" if session.session_id == root.session_id else (
            session.role or "unclassified"
        )
        row = profile_rows.setdefault(agent, ProfileRow(agent))
        row.sessions += 1
        records = records_by_session[session.session_id]
        timestamps = timestamps_by_session[session.session_id]
        token_events = events_by_session[session.session_id]

        parent = index.get(session.parent_id) if session.parent_id else None
        parent_records = records_by_session.get(parent.session_id, []) if parent else []
        parent_times = timestamps_by_session.get(parent.session_id, {}) if parent else {}
        parent_token_events = events_by_session.get(parent.session_id, []) if parent else []
        inherited_count = 0
        possible_inherited_count = 0
        if parent is not None:
            inherited_count, possible_inherited_count = _inherited_prefix_length(
                token_events, parent_token_events, session.timestamp
            )

        seen_token_ids: set[str] = set()
        seen_token_records: set[str] = set()
        for event_index, (record, timestamp, usage) in enumerate(token_events):
            if timestamp is None or not start <= timestamp <= cutoff:
                continue
            if usage is None:
                row.unmeasured_token_events += 1
                continue
            row.raw_usage.add(usage)
            if event_index < inherited_count:
                row.inherited_usage.add(usage)
                row.inherited_token_events += 1
                continue
            if event_index < inherited_count + possible_inherited_count:
                row.possible_inherited_token_events += 1
            event_id = _stable_event_id(record)
            if event_id is not None:
                if event_id in seen_token_ids:
                    row.repeated_token_deliveries += 1
                    continue
                seen_token_ids.add(event_id)
            else:
                signature = _record_signature(record, include_timestamp=True)
                if signature in seen_token_records:
                    row.ambiguous_token_repeats += 1
                else:
                    seen_token_records.add(signature)
            row.own_usage.add(usage)

        previous_counters: dict[str, int] | None = None
        own_history_start = inherited_count + possible_inherited_count
        for event_index, (record, timestamp, _usage) in enumerate(token_events):
            if event_index < own_history_start:
                continue
            counters = _cumulative_counters(record)
            if counters is None:
                continue
            if previous_counters is not None and any(
                counters[key] < previous_counters[key]
                for key in counters.keys() & previous_counters.keys()
            ):
                if timestamp is not None and start <= timestamp <= cutoff:
                    row.counter_resets += 1
            previous_counters = counters

        parent_call_ids: set[str] = set()
        if parent is not None:
            for record in parent_records:
                call = _tool_call(record)
                timestamp = parent_times.get(id(record))
                if (
                    call is not None
                    and call[0] is not None
                    and timestamp is not None
                    and timestamp <= session.timestamp
                ):
                    parent_call_ids.add(call[0])

        seen_tool_ids: set[str] = set()
        wait_starts: dict[str, datetime] = {}
        matched_wait_outputs: set[str] = set()
        for record in records:
            call = _tool_call(record)
            if call is None:
                continue
            call_id, name = call
            timestamp = timestamps.get(id(record))
            in_window = timestamp is not None and start <= timestamp <= cutoff
            if call_id is None:
                if in_window:
                    row.unattributed_tool_events += 1
                    if _is_wait_tool(name):
                        row.unresolved_waits += 1
                continue
            if call_id in parent_call_ids:
                if in_window:
                    row.inherited_tool_events += 1
                continue
            if call_id in seen_tool_ids:
                if in_window:
                    row.repeated_tool_deliveries += 1
                continue
            seen_tool_ids.add(call_id)
            if in_window:
                row.tool_call_ids.add(call_id)
            if _is_wait_tool(name) and timestamp is not None:
                if in_window:
                    row.wait_call_ids.add(call_id)
                wait_starts[call_id] = timestamp

        for record in records:
            call_id = _tool_output_id(record)
            if call_id is None or call_id not in wait_starts or call_id in matched_wait_outputs:
                continue
            output_time = timestamps.get(id(record))
            if output_time is None:
                continue
            wait_start = wait_starts[call_id]
            if output_time < wait_start:
                matched_wait_outputs.add(call_id)
                row.unresolved_waits += 1
                warnings.append(
                    f"{session.path.name}: wait output precedes its invocation timestamp"
                )
                continue
            clipped_start = max(start, wait_start)
            clipped_end = min(cutoff, output_time)
            if clipped_end > clipped_start:
                interval = (clipped_start, clipped_end)
                row.wait_intervals.append(interval)
                all_wait_intervals.append(interval)
            matched_wait_outputs.add(call_id)

        for call_id, wait_start in wait_starts.items():
            if call_id in matched_wait_outputs or wait_start > cutoff:
                continue
            clipped_start = max(start, wait_start)
            if cutoff > clipped_start:
                interval = (clipped_start, cutoff)
                row.wait_intervals.append(interval)
                all_wait_intervals.append(interval)
            row.unresolved_waits += 1

        for record in records:
            if not _compaction_marker(record):
                continue
            timestamp = timestamps.get(id(record))
            if timestamp is not None and start <= timestamp <= cutoff:
                row.compaction_markers += 1

    rows = sorted(profile_rows.values(), key=lambda item: (item.agent != "main agent", item.agent))
    raw_total = Usage()
    own_total = Usage()
    inherited_total = Usage()
    for row in rows:
        raw_total.add(row.raw_usage)
        own_total.add(row.own_usage)
        inherited_total.add(row.inherited_usage)
        if row.possible_inherited_token_events:
            warnings.append(
                f"{row.agent}: {row.possible_inherited_token_events} token records resemble a parent prefix but remain in own totals because replay is ambiguous"
            )
        if row.ambiguous_token_repeats:
            warnings.append(
                f"{row.agent}: identical token records without stable event IDs were counted and flagged as ambiguous repeats"
            )
        if row.unmeasured_token_events:
            warnings.append(
                f"{row.agent}: token-count records without last-token usage were excluded from token totals"
            )
        if row.unattributed_tool_events:
            warnings.append(
                f"{row.agent}: tool events without stable call IDs cannot be deduplicated"
            )
        if row.unresolved_waits:
            warnings.append(
                f"{row.agent}: one or more wait intervals have no matching output and are reported only through the cutoff"
            )
        if row.compaction_markers:
            warnings.append(
                f"{row.agent}: compaction markers have no paired duration in the observed records"
            )

    if observed_end < start:
        observed_end = start
    return {
        "schema_version": 1,
        "deployment_id": None,
        "root_session_id": root.session_id,
        "measurement_scope": "Local rollout metadata only; this is not billed usage or quota consumption.",
        "token_semantics": "Input tokens include cached input; cached input is a subset.",
        "window": {
            "start": start.isoformat(),
            "cutoff": cutoff.isoformat(),
            "observed_end": observed_end.isoformat(),
            "duration_seconds": round((observed_end - start).total_seconds(), 3),
        },
        "totals": {
            "raw_usage_records": raw_total.rollouts,
            "raw_input_tokens": raw_total.input_tokens,
            "raw_cached_input_tokens": raw_total.cached_input_tokens,
            "raw_output_tokens": raw_total.output_tokens,
            "own_usage_records": own_total.rollouts,
            "own_input_tokens": own_total.input_tokens,
            "own_cached_input_tokens": own_total.cached_input_tokens,
            "own_output_tokens": own_total.output_tokens,
            "inherited_usage_records": inherited_total.rollouts,
            "inherited_input_tokens": inherited_total.input_tokens,
            "inherited_cached_input_tokens": inherited_total.cached_input_tokens,
            "inherited_output_tokens": inherited_total.output_tokens,
            "tool_invocations": sum(len(row.tool_call_ids) for row in rows),
            "inherited_tool_events": sum(row.inherited_tool_events for row in rows),
            "repeated_tool_deliveries": sum(row.repeated_tool_deliveries for row in rows),
            "wait_invocations": sum(len(row.wait_call_ids) for row in rows),
            "wait_union_seconds": round(_interval_union_seconds(all_wait_intervals), 3),
            "compaction_markers": sum(row.compaction_markers for row in rows),
            "compaction_duration_seconds": None,
            "counter_resets": sum(row.counter_resets for row in rows),
        },
        "agents": [
            {
                "agent": row.agent,
                "sessions": row.sessions,
                "raw_usage_records": row.raw_usage.rollouts + row.unmeasured_token_events,
                "raw_input_tokens": row.raw_usage.input_tokens,
                "raw_cached_input_tokens": row.raw_usage.cached_input_tokens,
                "raw_output_tokens": row.raw_usage.output_tokens,
                "own_usage_records": row.own_usage.rollouts,
                "own_input_tokens": row.own_usage.input_tokens,
                "own_cached_input_tokens": row.own_usage.cached_input_tokens,
                "own_output_tokens": row.own_usage.output_tokens,
                "inherited_usage_records": row.inherited_usage.rollouts,
                "inherited_input_tokens": row.inherited_usage.input_tokens,
                "inherited_cached_input_tokens": row.inherited_usage.cached_input_tokens,
                "inherited_output_tokens": row.inherited_usage.output_tokens,
                "possible_inherited_token_events": row.possible_inherited_token_events,
                "repeated_token_deliveries": row.repeated_token_deliveries,
                "ambiguous_token_repeats": row.ambiguous_token_repeats,
                "tool_invocations": len(row.tool_call_ids),
                "inherited_tool_events": row.inherited_tool_events,
                "repeated_tool_deliveries": row.repeated_tool_deliveries,
                "unattributed_tool_events": row.unattributed_tool_events,
                "wait_invocations": len(row.wait_call_ids),
                "wait_union_seconds": round(_interval_union_seconds(row.wait_intervals), 3),
                "unresolved_waits": row.unresolved_waits,
                "compaction_markers": row.compaction_markers,
                "compaction_duration_seconds": None,
                "counter_resets": row.counter_resets,
            }
            for row in rows
        ],
        "warnings": sorted(set(warnings)),
    }


def profile_markdown(profile: dict[str, Any]) -> str:
    window = profile["window"]
    totals = profile["totals"]
    lines = [
        "# Local deployment profile",
        "",
        f"Observed duration: {window['duration_seconds']:.3f} seconds.",
        "Input totals: {:,} raw; {:,} own; {:,} inherited.".format(
            totals["raw_input_tokens"],
            totals["own_input_tokens"],
            totals["inherited_input_tokens"],
        ),
        "Input includes cached input; cached input is shown as a subset.",
        f"Wait intervals (overlap-aware union): {totals['wait_union_seconds']:.3f} seconds.",
        "Compaction duration: unavailable unless the journal contains paired interval records.",
        "",
        "| Agent | Sessions | Own usage records | Inherited records | Raw input | Inherited input | Own input | Cached input | Own output | Tool calls | Inherited tool events | Repeat tool deliveries | Wait union (s) | Compactions | Counter resets |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in profile["agents"]:
        lines.append(
            "| {} | {:,} | {:,} | {:,} | {:,} | {:,} | {:,} | {:,} | {:,} | {:,} | {:,} | {:,} | {:.3f} | {:,} | {:,} |".format(
                row["agent"],
                row["sessions"],
                row["own_usage_records"],
                row["inherited_usage_records"],
                row["raw_input_tokens"],
                row["inherited_input_tokens"],
                row["own_input_tokens"],
                row["own_cached_input_tokens"],
                row["own_output_tokens"],
                row["tool_invocations"],
                row["inherited_tool_events"],
                row["repeated_tool_deliveries"],
                row["wait_union_seconds"],
                row["compaction_markers"],
                row["counter_resets"],
            )
        )
    if profile["warnings"]:
        lines.extend(["", "Limitations:"])
        lines.extend(f"- {warning}" for warning in profile["warnings"])
    lines.extend(["", profile["measurement_scope"]])
    return "\n".join(lines)


def markdown(rows: list[Row]) -> str:
    lines = [
        "| Agent | Quantity | Rollouts | Cached input | Input | Output |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        lines.append(
            "| {} | {:,} | {:,} | {:,} | {:,} | {:,} |".format(
                row.agent,
                row.quantity,
                row.usage.rollouts,
                row.usage.cached_input_tokens,
                row.usage.input_tokens,
                row.usage.output_tokens,
            )
        )
    return "\n".join(lines)


def json_output(
    deployment_id: str,
    root: Session,
    start: datetime,
    end: datetime,
    rows: list[Row],
    warnings: list[str],
) -> str:
    payload = {
        "schema_version": 1,
        "deployment_id": deployment_id,
        "root_session_id": root.session_id,
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "rows": [
            {
                "agent": row.agent,
                "quantity": row.quantity,
                "rollouts": row.usage.rollouts,
                "cached_input_tokens": row.usage.cached_input_tokens,
                "input_tokens": row.usage.input_tokens,
                "output_tokens": row.usage.output_tokens,
            }
            for row in rows
        ],
        "warnings": sorted(set(warnings)),
    }
    return json.dumps(payload, indent=2, sort_keys=True)


def write_profile(path: Path, profile: dict[str, Any]) -> None:
    if not path.is_absolute() or path.is_symlink():
        raise ReportError("profile output must be a new absolute path outside Git repositories")
    path = path.resolve()
    if any((parent / ".git").exists() for parent in path.parents):
        raise ReportError("profile output must be outside Git repositories")
    try:
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(profile, stream, indent=2, sort_keys=True)
            stream.write("\n")
    except OSError as error:
        raise ReportError(f"cannot create profile output: {error}") from error


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--deployment-id", required=True)
    result.add_argument(
        "--sessions-root",
        type=Path,
        default=Path.home() / ".codex" / "sessions",
    )
    result.add_argument("--caller-session-id")
    result.add_argument("--root-session-id")
    result.add_argument("--start-time")
    result.add_argument("--end-time")
    result.add_argument("--format", choices=("markdown", "json"), default="markdown")
    result.add_argument(
        "--profile",
        action="store_true",
        help="report local token, tool, wait, compaction, and replay metadata",
    )
    result.add_argument("--profile-output", type=Path, help="write an aggregate JSON profile to a new absolute path outside Git repositories")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if not DEPLOYMENT_ID.fullmatch(args.deployment_id):
            raise ReportError(
                f"invalid deployment ID {args.deployment_id!r}; expected "
                "[a-z0-9][a-z0-9_-]{0,63}"
            )
        if (args.root_session_id is None) != (args.start_time is None):
            raise ReportError("--root-session-id and --start-time must be used together")
        warnings: list[str] = []
        index = build_index(args.sessions_root.expanduser().resolve(), warnings)
        end = (
            parse_time(args.end_time, field="end time")
            if args.end_time
            else datetime.now(timezone.utc)
        )
        if args.root_session_id:
            root = index.get(args.root_session_id)
            if root is None:
                raise ReportError(f"root session was not found: {args.root_session_id}")
            start = parse_time(args.start_time, field="start time")
        else:
            caller_id = args.caller_session_id or os.environ.get("CODEX_THREAD_ID")
            if not caller_id:
                raise ReportError(
                    "CODEX_THREAD_ID is unavailable; pass --caller-session-id"
                )
            caller = index.get(caller_id)
            if caller is None:
                raise ReportError(f"caller session was not found: {caller_id}")
            if caller.parent_id is None or caller.role != "archivist":
                raise ReportError("the caller is not a spawned Archivist session")
            root = index.get(caller.parent_id)
            if root is None:
                raise ReportError(
                    f"parent main-agent session is missing: {caller.parent_id}"
                )
            start = find_boundary(root, args.deployment_id, warnings)
        if start > end:
            raise ReportError("deployment start is after report cutoff")
        if args.profile and args.profile_output is not None:
            raise ReportError("--profile and --profile-output cannot be combined")
        if args.profile:
            profile = profile_deployment(root, index, start, end, warnings)
            profile["deployment_id"] = args.deployment_id
            if args.format == "json":
                print(json.dumps(profile, indent=2, sort_keys=True))
            else:
                print(profile_markdown(profile))
            return 0
        usage_by_session = None
        profile = None
        if args.profile_output is not None:
            usage_by_session = {}
            profile = profile_deployment(root, index, start, end, list(warnings), usage_by_session)
            profile["deployment_id"] = args.deployment_id
        rows = compile_rows(root, index, start, end, warnings, usage_by_session)
        if profile is not None:
            write_profile(args.profile_output, profile)
        if args.format == "json":
            print(json_output(args.deployment_id, root, start, end, rows, warnings))
        else:
            print(markdown(rows))
            for warning in sorted(set(warnings)):
                print(f"Warning: {warning}", file=sys.stderr)
        return 0
    except ReportError as error:
        print(f"deployment-token-report: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
