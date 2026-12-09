"""Synthetic tests for the metadata-only activity audit collector."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "codex_workflow" / "runtime"))
import activity_audit as audit


SERVICE = "11111111-1111-4111-8111-111111111111"
CHILD = "22222222-2222-4222-8222-222222222222"
GRANDCHILD = "33333333-3333-4333-8333-333333333333"
OWNER = "44444444-4444-4444-8444-444444444444"
AGENT_ROOT = "55555555-5555-4555-8555-555555555555"
TURN = "66666666-6666-4666-8666-666666666666"
TURN_NEXT = "77777777-7777-4777-8777-777777777777"
EXCLUDED = "99999999-9999-4999-8999-999999999999"
CUTOFF = "2026-12-09T04:00:00Z"


def line(record: dict[str, Any]) -> bytes:
    return (json.dumps(record, separators=(",", ":")) + "\n").encode("utf-8")


def meta_record(
    thread_id: str,
    *,
    source: str = "vscode",
    thread_source: str = "user",
    parent: str | None = None,
    role: str | None = None,
) -> dict[str, Any]:
    source_value: Any = source
    if thread_source in {"subagent", "guardian_review"}:
        source_value = {
            "subagent": {
                "thread_spawn": {
                    "parent_thread_id": parent,
                    "agent_role": role or "default_executor",
                }
            }
        }
    payload: dict[str, Any] = {
        "id": thread_id,
        "thread_source": thread_source,
        "source": source_value,
        "cwd": "DO_NOT_LEAK_PATH",
        "title": "DO_NOT_LEAK_TITLE",
    }
    if role:
        payload["agent_role"] = role
    if parent:
        payload["parent_thread_id"] = parent
    return {
        "timestamp": "2026-12-09T04:00:00Z",
        "type": "session_meta",
        "payload": payload,
    }


def record(stamp: str, kind: str, payload: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"timestamp": stamp, "type": kind, "payload": payload, **extra}


def turn_context(
    thread_id: str,
    turn_id: str,
    *,
    stamp: str = "2026-12-09T04:01:00Z",
    model: str = "gpt-6-luna",
    effort: str = "low",
) -> dict[str, Any]:
    return record(stamp, "turn_context", {"turn_id": turn_id, "model": model, "effort": effort})


def message_record(
    role: str,
    *,
    stamp: str,
    item_id: str,
    phase: str | None = None,
    body: str = "DO_NOT_LEAK_MESSAGE",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "type": "message",
        "role": role,
        "id": item_id,
        "content": [{"type": "output_text", "text": body}],
    }
    if phase:
        payload["phase"] = phase
    return record(stamp, "response_item", payload)


def token_record(
    thread_id: str,
    turn_id: str,
    response_id: str,
    *,
    stamp: str = "2026-12-09T04:01:03Z",
    input_tokens: int = 100,
    cached_tokens: int = 60,
    output_tokens: int = 30,
) -> dict[str, Any]:
    payload = {
        "thread_id": thread_id,
        "session_id": thread_id,
        "turn_id": turn_id,
        "response_id": response_id,
        "usage": {
            "input_tokens": input_tokens,
            "cached_input_tokens": cached_tokens,
            "cache_write_input_tokens": 4,
            "output_tokens": output_tokens,
            "reasoning_output_tokens": 5,
            "total_tokens": input_tokens + output_tokens,
        },
        # These are cumulative snapshots. They must never be added to the report.
        "turn_token_usage": {
            "input_tokens": 900000,
            "cached_input_tokens": 800000,
            "output_tokens": 700000,
            "total_tokens": 1600000,
        },
        "thread_token_usage": {
            "input_tokens": 9900000,
            "cached_input_tokens": 8800000,
            "output_tokens": 7700000,
            "total_tokens": 17600000,
        },
    }
    return record(stamp, "token_usage_record", payload)


def activity_records(
    thread_id: str,
    turn_id: str = TURN,
    *,
    model: str = "gpt-6-luna",
    body: str = "DO_NOT_LEAK_MESSAGE",
    padding: int = 0,
) -> list[dict[str, Any]]:
    return [
        turn_context(thread_id, turn_id, model=model),
        message_record("user", stamp="2026-12-09T04:01:01Z", item_id=f"user-{turn_id}", body=body),
        message_record(
            "assistant",
            stamp="2026-12-09T04:01:02Z",
            item_id=f"answer-{turn_id}",
            phase="final_answer",
            body=body + ("x" * padding),
        ),
        token_record(thread_id, turn_id, f"response-{turn_id}"),
        record(
            "2026-12-09T04:01:04Z",
            "event_msg",
            {
                "type": "item_completed",
                "turn_id": turn_id,
                "item": {
                    "id": f"tool-{turn_id}",
                    "type": "CommandExecution",
                    "status": "failed",
                    "exit_code": 2,
                    "started_at_ms": 1000,
                    "completed_at_ms": 1550,
                    "command": "DO_NOT_LEAK_COMMAND",
                    "stdout": "DO_NOT_LEAK_OUTPUT",
                },
            },
        ),
        record(
            "2026-12-09T04:01:05Z",
            "event_msg",
            {"type": "task_complete", "turn_id": turn_id, "duration_ms": 4000, "time_to_first_token_ms": 500},
        ),
    ]


def journal_path(root: Path, thread_id: str) -> Path:
    result = root / "2026" / "12" / "09" / f"rollout-2026-12-09T04-00-00-{thread_id}.jsonl"
    result.parent.mkdir(parents=True, exist_ok=True)
    return result


def write_journal(path: Path, records: list[dict[str, Any]], *, append: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab" if append else "wb") as stream:
        for item in records:
            stream.write(line(item))


class ActivityAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.sessions = self.root / "sessions"
        self.sessions.mkdir()
        self.state = self.root / "service-state" / "audit.sqlite3"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def scan(self, *, cutoff: str | None = CUTOFF) -> dict[str, Any]:
        return audit.scan_once(
            self.sessions,
            self.state,
            exclude_threads=[SERVICE],
            cutoff_utc=cutoff,
        )

    def only_group(self, report: dict[str, Any], *, model: str) -> dict[str, Any]:
        return next(
            group
            for group in report["activity"]["groups_by_tier_model_role"]
            if group["model"] == model
        )

    def test_idle_baseline_then_noop(self) -> None:
        path = journal_path(self.sessions, OWNER)
        write_journal(path, [meta_record(OWNER)] + activity_records(OWNER))
        first = self.scan(cutoff=None)
        self.assertEqual(first["status"], "baseline_initialized")
        second = self.scan(cutoff=None)
        self.assertEqual(second["status"], "idle")
        self.assertEqual(second["coverage"]["gaps"], 0)
        self.assertTrue(second["coverage"]["complete"])

    def test_cumulative_token_count_snapshot_alone_is_not_activity(self) -> None:
        path = journal_path(self.sessions, OWNER)
        write_journal(
            path,
            [
                meta_record(OWNER),
                record(
                    "2026-12-09T04:01:00Z",
                    "event_msg",
                    {
                        "type": "token_count",
                        "info": {"total_token_usage": {"input_tokens": 900000, "output_tokens": 800000}},
                    },
                ),
            ],
        )
        result = self.scan()
        self.assertEqual(result["status"], "idle")
        self.assertEqual(result["coverage"]["gaps"], 0)

    def test_user_and_independent_agent_created_activity_are_included(self) -> None:
        owner_path = journal_path(self.sessions, OWNER)
        agent_path = journal_path(self.sessions, AGENT_ROOT)
        write_journal(owner_path, [meta_record(OWNER)] + activity_records(OWNER))
        write_journal(
            agent_path,
            [meta_record(AGENT_ROOT, thread_source="agent_created_thread")]
            + activity_records(AGENT_ROOT, model="gpt-6.2-sol"),
        )

        result = self.scan()
        report = result["report"]
        coverage = report["coverage"]
        self.assertEqual(coverage["included_threads"], 2)
        groups = report["activity"]["groups_by_tier_model_role"]
        self.assertEqual(sum(item["responses"] for item in groups), 2)
        self.assertEqual({item["role"] for item in groups if item["responses"]}, {"owner", "agent"})
        self.assertEqual({item["tier"] for item in groups if item["responses"]}, {"luna", "sol"})

    def test_service_root_and_all_children_are_excluded(self) -> None:
        service_path = journal_path(self.sessions, SERVICE)
        child_path = journal_path(self.sessions, CHILD)
        grandchild_path = journal_path(self.sessions, GRANDCHILD)
        owner_path = journal_path(self.sessions, OWNER)
        write_journal(
            service_path,
            [meta_record(SERVICE, thread_source="agent_created_thread")] + activity_records(SERVICE),
        )
        write_journal(
            child_path,
            [meta_record(CHILD, thread_source="subagent", parent=SERVICE, role="default_executor")]
            + activity_records(CHILD),
        )
        write_journal(
            grandchild_path,
            [meta_record(GRANDCHILD, thread_source="agent_created_thread", parent=CHILD)]
            + activity_records(GRANDCHILD),
        )
        write_journal(owner_path, [meta_record(OWNER)] + activity_records(OWNER))

        report = self.scan()["report"]
        self.assertEqual(report["coverage"]["included_threads"], 1)
        self.assertEqual(report["coverage"]["excluded_threads"], 3)
        self.assertEqual(sum(group["responses"] for group in report["activity"]["groups_by_tier_model_role"]), 1)
        rendered = json.dumps(report)
        for hidden in (SERVICE, CHILD, GRANDCHILD, "DO_NOT_LEAK_MESSAGE", "DO_NOT_LEAK_COMMAND", "DO_NOT_LEAK_PATH"):
            self.assertNotIn(hidden, rendered)

    def test_verified_luna_child_is_counted_but_guardian_lineage_is_not(self) -> None:
        owner_path = journal_path(self.sessions, OWNER)
        child_path = journal_path(self.sessions, CHILD)
        guardian_path = journal_path(self.sessions, GRANDCHILD)
        write_journal(owner_path, [meta_record(OWNER)] + activity_records(OWNER))
        write_journal(
            child_path,
            [meta_record(CHILD, thread_source="subagent", parent=OWNER, role="default_executor")]
            + activity_records(CHILD, model="gpt-6-luna"),
        )
        write_journal(
            guardian_path,
            [meta_record(GRANDCHILD, thread_source="guardian_review", parent=CHILD)]
            + activity_records(GRANDCHILD, model="gpt-6-sol"),
        )

        report = self.scan()["report"]
        self.assertEqual(report["coverage"]["included_threads"], 2)
        self.assertEqual(report["coverage"]["excluded_threads"], 1)
        self.assertEqual(report["coverage"]["unverified_threads"], 0)
        groups = report["activity"]["groups_by_tier_model_role"]
        child_group = next(group for group in groups if group["role"] == "default_executor")
        self.assertEqual(child_group["model"], "gpt-6-luna")
        self.assertEqual(child_group["responses"], 1)
        self.assertEqual(child_group["input_tokens"], 100)
        self.assertEqual(sum(group["responses"] for group in groups), 2)
        rendered = json.dumps(report)
        for hidden in (CHILD, GRANDCHILD, "DO_NOT_LEAK"):
            self.assertNotIn(hidden, rendered)

    def test_unverified_parent_is_skipped_and_not_attributed_late(self) -> None:
        child_path = journal_path(self.sessions, CHILD)
        owner_path = journal_path(self.sessions, OWNER)
        write_journal(
            child_path,
            [meta_record(CHILD, thread_source="subagent", parent=OWNER, role="default_executor")]
            + activity_records(CHILD),
        )

        first = self.scan()
        self.assertEqual(first["status"], "idle")
        self.assertEqual(first["coverage"]["unverified_threads"], 1)
        self.assertEqual(first["coverage"]["gaps"], 1)
        self.assertIn(
            "thread_ancestry_unverified",
            {item["code"] for item in first["coverage"]["diagnostics"]},
        )

        write_journal(owner_path, [meta_record(OWNER)])
        write_journal(child_path, activity_records(CHILD, turn_id=TURN_NEXT), append=True)
        second = self.scan()
        self.assertEqual(second["status"], "pending")
        self.assertEqual(second["report"]["coverage"]["unverified_threads"], 0)
        self.assertEqual(sum(item["responses"] for item in second["report"]["activity"]["groups_by_tier_model_role"]), 1)

    def test_per_response_usage_tool_evidence_and_sensitive_text_are_sanitized(self) -> None:
        path = journal_path(self.sessions, OWNER)
        records = [meta_record(OWNER)] + activity_records(OWNER)
        records.append(token_record(OWNER, TURN, f"response-{TURN}"))  # exact replay duplicate
        write_journal(path, records)

        result = self.scan()
        report = result["report"]
        group = self.only_group(report, model="gpt-6-luna")
        self.assertEqual(group["responses"], 1)
        self.assertEqual(group["input_tokens"], 100)
        self.assertEqual(group["cached_input_tokens"], 60)
        self.assertEqual(group["uncached_input_tokens"], 40)
        self.assertEqual(group["output_tokens"], 30)
        self.assertEqual(group["total_tokens"], 130)
        self.assertEqual(group["cache_write_input_tokens"], 4)
        self.assertEqual(report["activity"]["duplicate_records_ignored"], 1)
        self.assertEqual(report["activity"]["tool_metrics"]["failures"], 1)
        self.assertEqual(report["activity"]["tool_metrics"]["duration_ms"], 550)
        self.assertEqual(report["activity"]["tool_metrics"]["command_execution_completions"], 1)
        turn = report["activity"]["high_activity_turns"][0]
        self.assertEqual(turn["native_terminal_type"], "task_complete")
        self.assertEqual(turn["native_terminal_duration_ms"], 4000)
        self.assertEqual(turn["observed_activity_span_ms"], 3000)
        rendered = json.dumps(report)
        for hidden in (
            OWNER,
            TURN,
            "DO_NOT_LEAK",
            '"command":',
            '"stdout":',
            str(self.sessions),
        ):
            self.assertNotIn(hidden, rendered)

    def test_missing_per_response_usage_never_falls_back_to_cumulative_maps(self) -> None:
        path = journal_path(self.sessions, OWNER)
        write_journal(
            path,
            [
                meta_record(OWNER),
                turn_context(OWNER, TURN),
                record(
                    "2026-12-09T04:02:00Z",
                    "token_usage_record",
                    {
                        "thread_id": OWNER,
                        "turn_id": TURN,
                        "response_id": "no-usage-response",
                        "turn_token_usage": {"input_tokens": 100000, "output_tokens": 90000},
                        "thread_token_usage": {"input_tokens": 900000, "output_tokens": 800000},
                    },
                ),
            ],
        )
        report = self.scan()["report"]
        group = self.only_group(report, model="gpt-6-luna")
        self.assertEqual(group["responses"], 1)
        self.assertEqual(group["usage_missing_responses"], 1)
        self.assertEqual(group["input_tokens"], 0)
        self.assertEqual(group["output_tokens"], 0)
        self.assertEqual(group["total_tokens"], 0)
        self.assertFalse(report["coverage"]["complete"])

    def test_claim_is_atomic_report_stable_and_next_scan_catches_appends(self) -> None:
        path = journal_path(self.sessions, OWNER)
        write_journal(path, [meta_record(OWNER)] + activity_records(OWNER))
        first = self.scan()
        first_id = first["batch_id"]
        first_report = first["report"]

        write_journal(
            path,
            [
                turn_context(OWNER, TURN_NEXT, stamp="2026-12-09T04:02:00Z", model="gpt-6.2-sol"),
                message_record(
                    "assistant",
                    stamp="2026-12-09T04:02:01Z",
                    item_id="next-answer",
                    phase="final_answer",
                ),
                token_record(
                    OWNER,
                    TURN_NEXT,
                    "next-response",
                    stamp="2026-12-09T04:02:02Z",
                    input_tokens=20,
                    cached_tokens=5,
                    output_tokens=4,
                ),
            ],
            append=True,
        )
        still_first = self.scan()
        self.assertEqual(still_first["batch_id"], first_id)
        self.assertEqual(still_first["report"], first_report)

        claimed = audit.begin_review(first_id, self.state)
        self.assertEqual(claimed["status"], "claimed")
        self.assertEqual(claimed["claim_status"], "claimed")
        repeated_claim = audit.begin_review(first_id, self.state)
        self.assertEqual(repeated_claim["claim_status"], "already_claimed")
        self.assertEqual(repeated_claim["report"], first_report)
        self.assertEqual(audit.status(self.state)["batch_id"], first_id)
        self.assertEqual(audit.acknowledge(first_id, self.state)["status"], "acknowledged")

        next_batch = self.scan()
        self.assertEqual(next_batch["status"], "pending")
        self.assertNotEqual(next_batch["batch_id"], first_id)
        sol = self.only_group(next_batch["report"], model="gpt-6.2-sol")
        self.assertEqual(sol["responses"], 1)
        self.assertEqual(sol["input_tokens"], 20)

    def test_partial_line_waits_for_complete_record_across_scans(self) -> None:
        path = journal_path(self.sessions, OWNER)
        write_journal(path, [meta_record(OWNER)])
        self.assertEqual(self.scan()["status"], "idle")

        encoded = line(message_record("user", stamp="2026-12-09T04:02:00Z", item_id="partial"))
        split = len(encoded) - 7
        with path.open("ab") as stream:
            stream.write(encoded[:split])
        partial = self.scan()
        self.assertEqual(partial["status"], "idle")
        self.assertFalse(partial["coverage"]["complete"])
        self.assertIn("partial_tail", [item["code"] for item in partial["coverage"]["diagnostics"]])

        with path.open("ab") as stream:
            stream.write(encoded[split:])
        complete = self.scan()
        self.assertEqual(complete["status"], "pending")
        self.assertEqual(complete["report"]["activity"]["groups_by_tier_model_role"][0]["user_messages"], 1)

    def test_rotation_replay_keeps_responses_idempotent(self) -> None:
        path = journal_path(self.sessions, OWNER)
        old_records = [meta_record(OWNER)] + activity_records(OWNER, padding=4096)
        write_journal(path, old_records)
        first = self.scan()
        first_id = first["batch_id"]
        audit.begin_review(first_id, self.state)
        audit.acknowledge(first_id, self.state)

        replacement = [meta_record(OWNER)] + activity_records(OWNER, padding=0)
        replacement.append(
            message_record("user", stamp="2026-12-09T04:03:00Z", item_id="after-rotation")
        )
        write_journal(path, replacement)
        replay = self.scan()
        self.assertEqual(replay["status"], "pending")
        self.assertEqual(replay["report"]["activity"]["duplicate_records_ignored"], 5)
        self.assertTrue(any(d["code"] == "journal_rotated_or_truncated" for d in replay["report"]["coverage"]["diagnostics"]))
        self.assertEqual(sum(g["responses"] for g in replay["report"]["activity"]["groups_by_tier_model_role"]), 0)

    def test_cli_emits_json_and_requires_explicit_service_exclusion(self) -> None:
        with self.assertRaises(audit.AuditError):
            audit.scan_once(self.sessions, self.state, cutoff_utc=CUTOFF)

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(
                audit.main(
                    [
                        "scan",
                        "--sessions-root",
                        str(self.sessions),
                        "--state",
                        str(self.state),
                        "--exclude-thread",
                        SERVICE,
                        "--cutoff-utc",
                        CUTOFF,
                    ]
                ),
                0,
            )
        parsed = json.loads(output.getvalue())
        self.assertEqual(parsed["status"], "idle")


if __name__ == "__main__":
    unittest.main()
