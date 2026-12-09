"""Behavioral tests for the metadata-only Workflow monitor."""

from __future__ import annotations

import datetime as dt
import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "codex_workflow" / "runtime"))
import workflow_monitor as monitor


PARENT = "11111111-1111-4111-8111-111111111111"
WORKER = "22222222-2222-4222-8222-222222222222"
TURN = "33333333-3333-4333-8333-333333333333"
EXPLORER_WORKER = "55555555-5555-4555-8555-555555555555"
EXPLORER_TURN = "66666666-6666-4666-8666-666666666666"
CUTOFF = "2026-12-09T04:00:00Z"
DEPLOYMENT = "monitor_test_20261209"
MARKER = f"<!-- codex-workflow-deployment-start: {DEPLOYMENT} -->"


def record_line(record: dict[str, Any]) -> bytes:
    return (json.dumps(record, separators=(",", ":")) + "\n").encode("utf-8")


def metadata(session_id: str, *, parent: str | None = None, role: str | None = None) -> dict[str, Any]:
    if parent is None:
        source: Any = "cli"
        thread_source = "user"
    else:
        source = {
            "subagent": {
                "thread_spawn": {
                    "parent_thread_id": parent,
                    "agent_role": role,
                    "agent_path": "/root/test",
                }
            }
        }
        thread_source = "subagent"
    return {
        "timestamp": "2026-12-09T04:00:00Z",
        "type": "session_meta",
        "payload": {
            "id": session_id,
            "source": source,
            "thread_source": thread_source,
        },
    }


def message(
    timestamp: str,
    text: str,
    *,
    role: str = "assistant",
    phase: str = "commentary",
    item_type: str = "output_text",
) -> dict[str, Any]:
    return {
        "timestamp": timestamp,
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": role,
            "phase": phase,
            "content": [
                {
                    "annotations": [],
                    "logprobs": None,
                    "text": text,
                    "type": item_type,
                }
            ],
        },
    }


def main_path(root: Path, session_id: str = PARENT) -> Path:
    path = root / "2026" / "12" / "09" / f"rollout-2026-12-09T04-00-00-{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def child_path(root: Path, session_id: str = WORKER) -> Path:
    path = root / "2026" / "12" / "09" / f"rollout-2026-12-09T03-00-00-{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def write_records(path: Path, records: list[dict[str, Any]], *, append: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "ab" if append else "wb"
    with path.open(mode) as stream:
        for record in records:
            stream.write(record_line(record))


def add_marker(path: Path, deployment_id: str = DEPLOYMENT, stamp: str = "2026-12-09T04:01:00Z") -> None:
    write_records(
        path,
        [
            message(
                stamp,
                f"<!-- codex-workflow-deployment-start: {deployment_id} -->\nStarting.",
            )
        ],
        append=True,
    )


def turn_records(
    *,
    count: int,
    start: str = "2026-12-09T04:02:00Z",
    worker_id: str = WORKER,
    turn_id: str = TURN,
    terminal: str | None = None,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = [
        {
            "timestamp": start,
            "type": "event_msg",
            "payload": {"type": "task_started", "turn_id": turn_id},
        },
        {
            "timestamp": start,
            "type": "turn_context",
            "payload": {"turn_id": turn_id, "model": "gpt-6-luna"},
        },
    ]
    for index in range(count):
        records.append(
            {
                "timestamp": f"2026-12-09T04:03:{index % 60:02d}Z",
                "type": "token_usage_record",
                "payload": {
                    "thread_id": worker_id,
                    "turn_id": turn_id,
                    "response_id": f"response-{index:03d}",
                },
            }
        )
    if terminal:
        records.append(
            {
                "timestamp": "2026-12-09T04:10:00Z",
                "type": "event_msg",
            "payload": {"type": terminal, "turn_id": turn_id},
            }
        )
    return records


def review_record(
    *,
    action: str,
    progress: str,
    role: str = "default_executor",
    parent: str = PARENT,
    worker: str = WORKER,
    turn: str = TURN,
    checkpoint: int = 25,
    iterations: int = 25,
    attempts: int = 0,
    reasoning_blocker: bool = False,
) -> dict[str, Any]:
    return {
        "parent": parent,
        "worker": worker,
        "turn": turn,
        "role": role,
        "iterations": iterations,
        "checkpoint": checkpoint,
        "action": action,
        "progress_state": progress,
        "attempts": attempts,
        "reasoning_blocker": reasoning_blocker,
        "evidence_ref": "review-20261209",
        "reviewed_utc": "2026-12-09T04:11:00Z",
    }


class WorkflowMonitorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.sessions = self.root / "sessions"
        self.state = self.root / "state" / "monitor.sqlite3"
        self.checkpoints = self.root / "checkpoints"
        self.checkpoints.mkdir()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def scan(self, *, cutoff: str | None = CUTOFF) -> dict[str, Any]:
        return monitor.scan_once(
            self.sessions,
            self.state,
            self.checkpoints,
            cutoff,
        )

    def root_with_marker(self) -> Path:
        path = main_path(self.sessions)
        write_records(path, [metadata(PARENT)])
        add_marker(path)
        return path

    def child_with_turn(self, count: int, *, terminal: str | None = None) -> Path:
        path = child_path(self.sessions)
        write_records(
            path,
            [metadata(WORKER, parent=PARENT, role="default_executor")]
            + turn_records(count=count, terminal=terminal),
        )
        return path

    def test_only_exact_main_commentary_marker_is_reported(self) -> None:
        root = main_path(self.sessions)
        fence = chr(96) * 3
        inline = chr(96) + MARKER + chr(96)
        records = [
            metadata(PARENT),
            message("2026-12-09T04:00:30Z", MARKER, role="user"),
            message("2026-12-09T04:00:31Z", MARKER, phase="analysis"),
            {
                "timestamp": "2026-12-09T04:00:32Z",
                "type": "response_item",
                "payload": {
                    "type": "tool_output",
                    "role": "assistant",
                    "phase": "commentary",
                    "content": [{"type": "output_text", "text": MARKER}],
                },
            },
            message("2026-12-09T04:00:33Z", f"Quoted marker follows:\n{MARKER}"),
            message("2026-12-09T04:00:34Z", f"> {MARKER}"),
            message("2026-12-09T04:00:35Z", f"{fence}\n{MARKER}\n{fence}"),
            message("2026-12-09T04:00:36Z", inline),
            message("2026-12-09T04:01:00Z", f"{MARKER}\nStarting. DO_NOT_LEAK"),
        ]
        write_records(root, records)
        child = child_path(self.sessions)
        write_records(
            child,
            [
                metadata(WORKER, parent=PARENT, role="default_executor"),
                message("2026-12-09T04:01:01Z", MARKER),
            ],
        )
        archived = self.sessions / "archive" / "rollout-2026-12-09T04-00-00-44444444-4444-4444-8444-444444444444.jsonl"
        write_records(
            archived,
            [
                metadata("44444444-4444-4444-8444-444444444444"),
                message("2026-12-09T04:01:02Z", MARKER),
            ],
        )

        result = self.scan()
        events = result["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["type"], "deployment_start")
        self.assertEqual(events[0]["deployment_id"], DEPLOYMENT)
        self.assertEqual(events[0]["thread_id"], PARENT)
        rendered = json.dumps(result)
        for private_field in ("DO_NOT_LEAK", "agent_path", "cwd", "title", "evidence_ref"):
            self.assertNotIn(private_field, rendered)
        self.assertEqual(result["coverage"]["cutoff_utc"], "2026-12-09T04:00:00.000000Z")

    def test_default_first_activation_persists_cutoff_and_skips_old_bytes(self) -> None:
        root = main_path(self.sessions)
        write_records(
            root,
            [
                metadata(PARENT),
                message("2026-12-08T04:00:00Z", "<!-- codex-workflow-deployment-start: old -->"),
            ],
        )
        first = self.scan(cutoff=None)
        self.assertEqual(first["status"], "baseline_initialized")
        self.assertEqual(first["events"], [])
        cutoff = first["coverage"]["cutoff_utc"]
        self.assertTrue(cutoff.endswith("Z"))

        parsed = dt.datetime.fromisoformat(cutoff.replace("Z", "+00:00"))
        next_stamp = (parsed + dt.timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
        add_marker(root, "new_after_cutoff", next_stamp)
        second = self.scan(cutoff=None)
        self.assertEqual([event["deployment_id"] for event in second["events"]], ["new_after_cutoff"])
        with self.assertRaises(monitor.MonitorError):
            self.scan(cutoff="2026-12-08T00:00:00Z")

    def test_partial_line_restart_duplicate_and_ack_are_idempotent(self) -> None:
        root = main_path(self.sessions)
        root.write_bytes(record_line(metadata(PARENT)))
        encoded = record_line(message("2026-12-09T04:01:00Z", MARKER))
        split = len(encoded) - 9
        with root.open("ab") as stream:
            stream.write(encoded[:split])

        first = self.scan()
        self.assertEqual(first["events"], [])
        self.assertIn("partial_tail", [item["code"] for item in first["diagnostics"]])
        self.assertFalse(first["coverage"]["complete"])
        with root.open("ab") as stream:
            stream.write(encoded[split:])

        second = self.scan()
        self.assertEqual(len(second["events"]), 1)
        event_id = second["events"][0]["event_id"]
        third = self.scan()
        self.assertEqual([event["event_id"] for event in third["events"]], [event_id])

        acked = monitor.acknowledge(event_id, self.state)
        self.assertEqual(acked["status"], "acknowledged")
        self.assertEqual(monitor.list_pending(self.state)["events"], [])
        add_marker(root, DEPLOYMENT)
        self.assertEqual(self.scan()["events"], [])

    def test_missing_checkpoint_root_is_a_coverage_gap(self) -> None:
        self.root_with_marker()
        self.checkpoints.rmdir()
        result = monitor.scan_once(
            self.sessions,
            self.state,
            self.checkpoints,
            CUTOFF,
        )
        self.assertFalse(result["coverage"]["complete"])
        self.assertEqual(result["coverage"]["gaps"], 1)
        self.assertIn("checkpoint_state_missing", [d["code"] for d in result["diagnostics"]])

    def test_rotation_or_truncation_is_reported_and_replay_is_deduplicated(self) -> None:
        root = main_path(self.sessions)
        write_records(root, [metadata(PARENT), message("2026-12-09T04:01:00Z", MARKER)])
        first = self.scan()
        self.assertEqual(len(first["events"]), 1)
        root.write_bytes(record_line(metadata(PARENT)))
        second = self.scan()
        self.assertIn("journal_rotated_or_truncated", [d["code"] for d in second["diagnostics"]])
        self.assertEqual(len(second["events"]), 1)
        self.assertEqual(second["events"][0]["event_id"], first["events"][0]["event_id"])

    def test_cli_scan_list_and_ack_use_persistent_state(self) -> None:
        self.root_with_marker()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(
                monitor.main(
                    [
                        "scan",
                        "--sessions-root",
                        str(self.sessions),
                        "--checkpoint-state",
                        str(self.checkpoints),
                        "--state",
                        str(self.state),
                        "--cutoff-utc",
                        CUTOFF,
                    ]
                ),
                0,
            )
        scanned = json.loads(output.getvalue())
        deployment = next(
            event for event in scanned["events"] if event["type"] == "deployment_start"
        )
        self.assertEqual(deployment["deployment_id"], DEPLOYMENT)

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(monitor.main(["list", "--state", str(self.state)]), 0)
        listed = json.loads(output.getvalue())
        self.assertEqual(listed["events"][0]["event_id"], deployment["event_id"])

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(
                monitor.main(
                    ["ack", deployment["event_id"], "--state", str(self.state)]
                ),
                0,
            )
        self.assertEqual(json.loads(output.getvalue())["status"], "acknowledged")
        self.assertEqual(monitor.list_pending(self.state)["pending_count"], 0)

    def test_long_lived_turn_count_survives_monitor_restarts(self) -> None:
        self.root_with_marker()
        child = self.child_with_turn(24)
        first = self.scan()
        self.assertFalse(any(e["type"] == "checkpoint_review_due" for e in first["events"]))

        with child.open("ab") as stream:
            stream.write(
                record_line(
                    {
                        "timestamp": "2026-12-09T04:04:00Z",
                        "type": "token_usage_record",
                        "payload": {
                            "thread_id": WORKER,
                            "turn_id": TURN,
                            "response_id": "response-024",
                        },
                    }
                )
            )
        second = self.scan()
        due = [e for e in second["events"] if e["type"] == "checkpoint_review_due"]
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["response_count"], 25)
        self.assertEqual(due[0]["verdict"], "review_due_advisory")
        self.assertFalse(due[0]["automatic_action"])

        with child.open("ab") as stream:
            stream.write(
                record_line(
                    {
                        "timestamp": "2026-12-09T04:05:00Z",
                        "type": "token_usage_record",
                        "payload": {
                            "thread_id": WORKER,
                            "turn_id": TURN,
                            "response_id": "response-024",
                        },
                    }
                )
            )
        third = self.scan()
        due = [e for e in third["events"] if e["type"] == "checkpoint_review_due"]
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["response_count"], 25)

    def test_explorer_first_checkpoint_uses_twenty_unique_responses(self) -> None:
        self.root_with_marker()
        path = child_path(self.sessions, EXPLORER_WORKER)
        write_records(
            path,
            [metadata(EXPLORER_WORKER, parent=PARENT, role="explorer")]
            + turn_records(
                count=20,
                worker_id=EXPLORER_WORKER,
                turn_id=EXPLORER_TURN,
            ),
        )
        result = self.scan()
        due = [event for event in result["events"] if event["type"] == "checkpoint_review_due"]
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["checkpoint"], 20)
        self.assertEqual(due[0]["response_count"], 20)
        self.assertEqual(due[0]["role"], "explorer")

    def test_productive_blocked_stalled_and_unverified_reviews_are_not_escalations(self) -> None:
        cases = (
            ("productive", "continue", "progressing", 0, False, True),
            ("blocked", "external_blocker", "blocked", 0, False, True),
            ("stalled_reviewed", "continue", "stalled", 1, True, True),
            ("unverified", "continue", "progressing", 0, False, False),
        )
        for name, action, progress, attempts, reasoning, valid in cases:
            with self.subTest(name=name):
                case_root = self.root / name
                case_root.mkdir()
                sessions = case_root / "sessions"
                state = case_root / "monitor.sqlite3"
                checkpoints = case_root / "checkpoints" / PARENT
                checkpoints.mkdir(parents=True)
                main = main_path(sessions)
                write_records(main, [metadata(PARENT), message("2026-12-09T04:01:00Z", MARKER)])
                child = child_path(sessions)
                write_records(
                    child,
                    [metadata(WORKER, parent=PARENT, role="default_executor")]
                    + turn_records(count=25),
                )
                review = review_record(
                    action=action,
                    progress=progress,
                    attempts=attempts,
                    reasoning_blocker=reasoning,
                )
                if not valid:
                    review["parent"] = "99999999-9999-4999-8999-999999999999"
                (checkpoints / f"{WORKER}_{TURN}.review.json").write_text(
                    json.dumps(review),
                    encoding="utf-8",
                )
                result = monitor.scan_once(sessions, state, case_root / "checkpoints", CUTOFF)
                due = [e for e in result["events"] if e["type"] == "checkpoint_review_due"]
                handoffs = [e for e in result["events"] if e["type"] == "luna_handoff"]
                self.assertEqual(due, [])
                self.assertEqual(handoffs, [])
                if not valid:
                    self.assertIn("checkpoint_review_unverified", [d["code"] for d in result["diagnostics"]])

    def test_unreviewed_due_is_advisory_and_unverified_child_is_ignored(self) -> None:
        self.root_with_marker()
        self.child_with_turn(25)
        result = self.scan()
        due = [event for event in result["events"] if event["type"] == "checkpoint_review_due"]
        self.assertEqual(len(due), 1)
        self.assertFalse(due[0]["automatic_action"])
        self.assertEqual(due[0]["verdict"], "review_due_advisory")

        invalid_root = self.root / "invalid"
        sessions = invalid_root / "sessions"
        state = invalid_root / "monitor.sqlite3"
        checkpoints = invalid_root / "checkpoints"
        main = main_path(sessions)
        write_records(main, [metadata(PARENT), message("2026-12-09T04:01:00Z", MARKER)])
        child = child_path(sessions)
        write_records(
            child,
            [metadata("99999999-9999-4999-8999-999999999999", parent=PARENT, role="default_executor")]
            + turn_records(count=25),
        )
        invalid = monitor.scan_once(sessions, state, checkpoints, CUTOFF)
        self.assertFalse(any(e["type"] == "checkpoint_review_due" for e in invalid["events"]))
        self.assertIn("unverified_session_identity", [d["code"] for d in invalid["diagnostics"]])

    def test_unmarked_and_late_marked_children_are_not_persisted(self) -> None:
        cases = ("no_marker", "marker_after_start")
        for name in cases:
            with self.subTest(name=name):
                case_root = self.root / name
                case_root.mkdir()
                sessions = case_root / "sessions"
                state = case_root / "monitor.sqlite3"
                checkpoints = case_root / "checkpoints"
                main = main_path(sessions)
                records = [metadata(PARENT)]
                if name == "marker_after_start":
                    records.append(
                        message(
                            "2026-12-09T04:05:00Z",
                            MARKER,
                        )
                    )
                write_records(main, records)

                child = child_path(sessions)
                child_turn = turn_records(count=25, start="2026-12-09T04:02:00Z")
                if name == "marker_after_start":
                    child_turn[1]["timestamp"] = "2026-12-09T04:06:00Z"
                    for item in child_turn[2:]:
                        item["timestamp"] = "2026-12-09T04:07:00Z"
                write_records(
                    child,
                    [metadata(WORKER, parent=PARENT, role="default_executor")]
                    + child_turn,
                )
                result = monitor.scan_once(sessions, state, checkpoints, CUTOFF)
                self.assertFalse(any(e["type"] == "checkpoint_review_due" for e in result["events"]))
                conn = sqlite3.connect(state)
                try:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0], 0)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM response_ids").fetchone()[0], 0)
                finally:
                    conn.close()

    def test_escalation_handoff_requires_terminal_evidence_and_resolution_suppresses_it(self) -> None:
        self.root_with_marker()
        self.child_with_turn(1)
        checkpoint_parent = self.checkpoints / PARENT
        checkpoint_parent.mkdir(parents=True)
        review = review_record(
            action="escalate",
            progress="stalled",
            checkpoint=30,
            iterations=30,
            attempts=2,
            reasoning_blocker=True,
        )
        review_path = checkpoint_parent / f"{WORKER}_{TURN}.review.json"
        review_path.write_text(json.dumps(review), encoding="utf-8")

        first = self.scan()
        self.assertFalse(any(e["type"] == "luna_handoff" for e in first["events"]))
        self.assertIn("handoff_not_terminal", [d["code"] for d in first["diagnostics"]])

        child = child_path(self.sessions)
        write_records(
            child,
            [
                {
                    "timestamp": "2026-12-09T04:10:00Z",
                    "type": "event_msg",
                    "payload": {"type": "task_complete", "turn_id": TURN},
                }
            ],
            append=True,
        )
        second = self.scan()
        handoffs = [event for event in second["events"] if event["type"] == "luna_handoff"]
        self.assertEqual(len(handoffs), 1)
        self.assertEqual(handoffs[0]["terminal_type"], "task_complete")
        self.assertTrue(handoffs[0]["requires_parent_review"])
        self.assertFalse(handoffs[0]["automatic_action"])
        self.assertNotIn("evidence_ref", handoffs[0])

        (checkpoint_parent / f"{WORKER}_{TURN}.resolved.json").write_text(
            json.dumps(
                {
                    "parent": PARENT,
                    "worker": WORKER,
                    "turn": TURN,
                    "outcome": "accepted",
                    "evidence_ref": "parent-result",
                    "source": "parent_attestation",
                }
            ),
            encoding="utf-8",
        )
        third = self.scan()
        self.assertFalse(any(event["type"] == "luna_handoff" for event in third["events"]))

    def test_retention_prunes_stale_terminal_and_acknowledged_state_only(self) -> None:
        self.root_with_marker()
        self.child_with_turn(25, terminal="task_complete")
        checkpoint_parent = self.checkpoints / PARENT
        checkpoint_parent.mkdir(parents=True)
        (checkpoint_parent / f"{WORKER}_{TURN}.review.json").write_text(
            json.dumps(
                review_record(
                    action="continue",
                    progress="progressing",
                    checkpoint=25,
                    iterations=25,
                )
            ),
            encoding="utf-8",
        )
        self.scan()

        old = monitor._format_time(monitor._now() - dt.timedelta(days=100))
        active_turn = "44444444-4444-4444-8444-444444444444"
        stale_session = "77777777-7777-4777-8777-777777777777"
        stale_event = monitor._event_id("stale_test", PARENT)
        pending_event = monitor._event_id("pending_test", PARENT)
        conn = sqlite3.connect(self.state)
        try:
            conn.execute(
                "UPDATE turns SET terminal_utc=? WHERE parent_id=? AND worker_id=? AND turn_id=?",
                (old, PARENT, WORKER, TURN),
            )
            conn.execute(
                "INSERT INTO turns(parent_id,worker_id,turn_id,role,model,deployment_id,started,started_utc,response_count) "
                "VALUES(?,?,?,?,?,?,1,?,0)",
                (
                    PARENT,
                    WORKER,
                    active_turn,
                    "default_executor",
                    "gpt-6-luna",
                    DEPLOYMENT,
                    old,
                ),
            )
            conn.execute(
                "UPDATE journal_cursors SET last_seen_utc=? WHERE session_id=?",
                (old, WORKER),
            )
            conn.execute(
                "INSERT INTO journal_cursors(path_key,device,inode,offset,discard_tail,last_seen_utc,session_id,meta_status) "
                "VALUES('stale-path','1','1',0,0,?,?,'invalid')",
                (old, stale_session),
            )
            conn.execute(
                "INSERT INTO monitor_events(event_id,kind,status,occurred_utc,acknowledged_utc) "
                "VALUES(?, 'test_event', 'acknowledged', ?, ?)",
                (stale_event, old, old),
            )
            conn.execute(
                "INSERT INTO monitor_events(event_id,kind,status,occurred_utc) "
                "VALUES(?, 'test_event', 'pending', ?)",
                (pending_event, old),
            )
            conn.commit()
        finally:
            conn.close()

        self.scan()
        conn = sqlite3.connect(self.state)
        try:
            turns = {
                row[0]
                for row in conn.execute(
                    "SELECT turn_id FROM turns WHERE parent_id=? AND worker_id=?",
                    (PARENT, WORKER),
                )
            }
            self.assertNotIn(TURN, turns)
            self.assertIn(active_turn, turns)
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM response_ids WHERE turn_id=?", (TURN,)
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM turn_tombstones WHERE turn_id=?", (TURN,)
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM monitor_events WHERE event_id=?", (stale_event,)
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM event_tombstones WHERE event_id=?", (stale_event,)
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM monitor_events WHERE event_id=?", (pending_event,)
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM journal_cursors WHERE session_id=?", (stale_session,)
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM journal_cursors WHERE session_id=?", (WORKER,)
                ).fetchone()[0],
                1,
            )
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
