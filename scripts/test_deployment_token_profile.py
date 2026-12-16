from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
REPORT_SCRIPTS = (
    REPO / "codex_workflow" / "skills" / "deployment-token-report" / "scripts"
)
sys.path.insert(0, str(REPORT_SCRIPTS))

import report_tokens  # noqa: E402


START = "2026-12-15T00:00:00Z"
END = "2026-12-15T00:00:05Z"


def token_event(
    timestamp: str,
    input_tokens: int,
    *,
    cached: int = 0,
    output: int = 1,
    total_input: int | None = None,
    event_id: str | None = None,
) -> dict[str, object]:
    info: dict[str, object] = {
        "last_token_usage": {
            "input_tokens": input_tokens,
            "cached_input_tokens": cached,
            "output_tokens": output,
        },
        "total_token_usage": {
            "input_tokens": input_tokens if total_input is None else total_input,
            "cached_input_tokens": cached,
            "output_tokens": output,
        },
    }
    if event_id:
        info["event_id"] = event_id
    return {
        "timestamp": timestamp,
        "type": "event_msg",
        "payload": {"type": "token_count", "info": info},
    }


def tool_call(timestamp: str, call_id: str, name: str, arguments: str = "{}") -> dict[str, object]:
    return {
        "timestamp": timestamp,
        "type": "response_item",
        "payload": {
            "type": "function_call",
            "call_id": call_id,
            "name": name,
            "arguments": arguments,
        },
    }


def tool_output(timestamp: str, call_id: str) -> dict[str, object]:
    return {
        "timestamp": timestamp,
        "type": "response_item",
        "payload": {"type": "function_call_output", "call_id": call_id, "output": "ok"},
    }


def write_session(
    root: Path,
    session_id: str,
    timestamp: str,
    records: list[dict[str, object]],
    *,
    parent: str | None = None,
    role: str | None = None,
    incomplete_tail: bytes = b"",
) -> Path:
    source: dict[str, object] = {}
    if parent:
        source = {
            "source": {
                "subagent": {
                    "thread_spawn": {
                        "parent_thread_id": parent,
                        "agent_role": role or "worker",
                        "agent_path": role or "worker",
                    }
                }
            }
        }
    metadata = {
        "type": "session_meta",
        "payload": {"id": session_id, "timestamp": timestamp, **source},
    }
    path = root / f"{session_id}.jsonl"
    with path.open("wb") as stream:
        for record in [metadata, *records]:
            stream.write(json.dumps(record, separators=(",", ":")).encode("utf-8"))
            stream.write(b"\n")
        stream.write(incomplete_tail)
    return path


def profile(root: Path) -> dict[str, object]:
    warnings: list[str] = []
    index = report_tokens.build_index(root, warnings)
    return report_tokens.profile_deployment(
        index["root"],
        index,
        report_tokens.parse_time(START, field="test start"),
        report_tokens.parse_time(END, field="test end"),
        warnings,
    )


class DeploymentTokenReportTests(unittest.TestCase):
    def test_inherited_history_does_not_change_workers_own_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            parent_usage = token_event(START, 100)
            parent_call = tool_call(START, "parent-call", "exec_command", "same")
            parent_wait = tool_call("2026-12-15T00:00:01Z", "parent-wait", "wait_agent")
            parent_records = [
                parent_usage,
                parent_call,
                parent_wait,
                tool_output("2026-12-15T00:00:04Z", "parent-wait"),
                {"timestamp": "2026-12-15T00:00:04Z", "type": "compacted"},
            ]
            write_session(root, "root", START, parent_records)
            for worker, spawned, usage, cached, call_id, wait_id in [
                ("worker-a", "2026-12-15T00:00:01Z", 20, 0, "call-a", "wait-a"),
                ("worker-b", "2026-12-15T00:00:02Z", 30, 0, "call-b", None),
            ]:
                copied_history = [parent_usage, parent_call, parent_wait]
                own_records = [
                    *copied_history,
                    token_event(
                        "2026-12-15T00:00:03Z" if worker == "worker-a" else "2026-12-15T00:00:04Z",
                        usage,
                        cached=cached,
                    ),
                    tool_call(
                        "2026-12-15T00:00:03Z" if worker == "worker-a" else "2026-12-15T00:00:04Z",
                        call_id,
                        "exec_command",
                        "same",
                    ),
                ]
                if wait_id:
                    own_records.extend(
                        [
                            tool_call("2026-12-15T00:00:02Z", wait_id, "wait_agent"),
                            tool_output(END, wait_id),
                        ]
                    )
                write_session(
                    root,
                    worker,
                    spawned,
                    own_records,
                    parent="root",
                    role="worker",
                )

            result = profile(root)
            totals = result["totals"]
            worker = next(row for row in result["agents"] if row["agent"] == "worker")
            self.assertEqual(totals["raw_input_tokens"], 350)
            self.assertEqual(totals["own_input_tokens"], 150)
            self.assertEqual(totals["inherited_input_tokens"], 200)
            self.assertEqual(worker["own_input_tokens"], 50)
            self.assertEqual(worker["inherited_usage_records"], 2)
            self.assertEqual(worker["tool_invocations"], 3)
            self.assertEqual(worker["inherited_tool_events"], 4)
            self.assertEqual(totals["inherited_tool_events"], 4)
            self.assertEqual(worker["counter_resets"], 0)
            self.assertEqual(totals["counter_resets"], 0)
            self.assertEqual(totals["tool_invocations"], 5)
            self.assertEqual(totals["wait_union_seconds"], 4.0)
            self.assertEqual(totals["compaction_markers"], 1)
            self.assertIsNone(totals["compaction_duration_seconds"])
            self.assertEqual(result["window"]["duration_seconds"], 5.0)
            self.assertNotIn("same", json.dumps(result))

    def test_repeated_delivery_reset_and_incomplete_tail_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = token_event(START, 100, total_input=100)
            after_reset = token_event("2026-12-15T00:00:01Z", 5, total_input=5)
            duplicate = dict(after_reset)
            write_session(
                root,
                "root",
                START,
                [
                    first,
                    after_reset,
                    duplicate,
                    tool_call("2026-12-15T00:00:02Z", "call-1", "exec_command", "same"),
                    tool_call("2026-12-15T00:00:02Z", "call-1", "exec_command", "same"),
                    tool_call("2026-12-15T00:00:03Z", "call-2", "exec_command", "same"),
                ],
                incomplete_tail=b'{"type":"event_msg"',
            )
            result = profile(root)
            totals = result["totals"]
            row = result["agents"][0]
            self.assertEqual(totals["own_input_tokens"], 110)
            self.assertEqual(totals["counter_resets"], 1)
            self.assertEqual(totals["tool_invocations"], 2)
            self.assertEqual(totals["repeated_tool_deliveries"], 1)
            self.assertEqual(row["ambiguous_token_repeats"], 1)
            self.assertTrue(any("incomplete trailing record" in item for item in result["warnings"]))
            self.assertTrue(any("ambiguous repeats" in item for item in result["warnings"]))

    def test_retimestamped_matching_payload_is_ambiguous_without_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            parent_event = token_event(START, 100)
            child_event = token_event("2026-12-15T00:00:02Z", 100)
            write_session(root, "root", START, [parent_event])
            write_session(
                root,
                "worker",
                "2026-12-15T00:00:01Z",
                [child_event],
                parent="root",
                role="worker",
            )
            result = profile(root)
            worker = next(row for row in result["agents"] if row["agent"] == "worker")
            self.assertEqual(worker["own_input_tokens"], 100)
            self.assertEqual(worker["inherited_input_tokens"], 0)
            self.assertEqual(worker["possible_inherited_token_events"], 1)
            self.assertTrue(any("replay is ambiguous" in item for item in result["warnings"]))

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            parent_event = token_event(START, 100, event_id="usage-1")
            child_event = token_event("2026-12-15T00:00:02Z", 100, event_id="usage-1")
            write_session(root, "root", START, [parent_event])
            write_session(
                root,
                "worker",
                "2026-12-15T00:00:01Z",
                [child_event],
                parent="root",
                role="worker",
            )
            identified = profile(root)
            worker = next(row for row in identified["agents"] if row["agent"] == "worker")
            self.assertEqual(worker["own_input_tokens"], 0)
            self.assertEqual(worker["inherited_input_tokens"], 100)
            self.assertEqual(worker["possible_inherited_token_events"], 0)

    def test_outer_event_ids_survive_projection_for_retimestamped_copies(self) -> None:
        for id_field in ("event_id", "record_id"):
            with self.subTest(id_field=id_field), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                parent_event = token_event(START, 100)
                child_event = token_event("2026-12-15T00:00:02Z", 100)
                parent_event[id_field] = "outer-usage-1"
                child_event[id_field] = "outer-usage-1"
                write_session(root, "root", START, [parent_event])
                write_session(
                    root,
                    "worker",
                    "2026-12-15T00:00:01Z",
                    [child_event],
                    parent="root",
                    role="worker",
                )
                result = profile(root)
                worker = next(row for row in result["agents"] if row["agent"] == "worker")
                self.assertEqual(worker["own_input_tokens"], 0)
                self.assertEqual(worker["inherited_input_tokens"], 100)
                self.assertEqual(worker["possible_inherited_token_events"], 0)

    def test_profile_flag_emits_machine_readable_summary(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_session(root, "root", START, [token_event(START, 7)])
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                status = report_tokens.main(
                    [
                        "--deployment-id",
                        "synthetic-test",
                        "--sessions-root",
                        str(root),
                        "--root-session-id",
                        "root",
                        "--start-time",
                        START,
                        "--end-time",
                        END,
                        "--profile",
                        "--format",
                        "json",
                    ]
                )
            self.assertEqual(status, 0)
            result = json.loads(output.getvalue())
            self.assertEqual(result["deployment_id"], "synthetic-test")
            self.assertEqual(result["totals"]["own_input_tokens"], 7)

    def test_descendant_replays_require_an_eligible_source_on_the_same_branch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fork = "2026-12-15T00:00:01Z"
            later = "2026-12-15T00:00:02Z"
            grandchild = "2026-12-15T00:00:03Z"
            original = token_event(START, 100, event_id="original")
            post_fork = token_event(later, 40, event_id="post-fork")
            sibling_only = token_event(later, 15, event_id="sibling-only")
            write_session(root, "root", START, [original, post_fork])
            # The intermediate session did not retain the root's history.
            write_session(root, "mid", fork, [], parent="root")
            write_session(root, "sibling", fork, [
                {**original, "timestamp": later}, sibling_only,
            ], parent="root")
            write_session(root, "grandchild", grandchild, [
                token_event(grandchild, 10, event_id="own-1"),
                {**original, "timestamp": END},
                {**post_fork, "timestamp": END},
                {**sibling_only, "timestamp": END},
                token_event(END, 20, total_input=30, event_id="own-2"),
            ], parent="mid", role="tester")
            result = profile(root)
            tester = next(row for row in result["agents"] if row["agent"] == "tester")
            self.assertEqual(result["totals"]["inherited_input_tokens"], 200)
            self.assertEqual(tester["inherited_input_tokens"], 100)
            self.assertEqual(tester["own_input_tokens"], 85)
            self.assertEqual(tester["ambiguous_token_repeats"], 2)
            self.assertEqual(tester["counter_resets"], 0)
            self.assertTrue(any("ambiguous repeats" in w for w in result["warnings"]))
            self.assertNotIn("sibling-only", json.dumps(result))

    def test_identical_calls_with_distinct_ids_and_id_collisions_are_not_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = token_event(START, 20, event_id="id-one")
            second = token_event(START, 20, event_id="id-two")
            conflicting = token_event(END, 21, event_id="id-one")
            changed_total = token_event(END, 20, total_input=41, event_id="id-one")
            write_session(root, "root", START, [first, second, conflicting, changed_total])
            write_session(root, "worker", START, [
                token_event(START, 20, event_id="id-three"),
                token_event(END, 30, event_id="id-one"),
            ], parent="root")
            result = profile(root)
            self.assertEqual(result["totals"]["own_input_tokens"], 131)
            self.assertEqual(result["totals"]["own_usage_records"], 6)
            self.assertEqual(result["totals"]["inherited_input_tokens"], 0)
            self.assertEqual(sum(row["ambiguous_token_repeats"] for row in result["agents"]), 3)
            self.assertNotIn("id-one", json.dumps(result))

    def test_redelivery_does_not_change_reset_baseline_or_resurrect_old_usage(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old = token_event("2026-12-14T23:59:59Z", 5, event_id="before-window")
            first = token_event(START, 10, total_input=15, event_id="first")
            write_session(root, "root", old["timestamp"], [
                old,
                first,
                token_event("2026-12-15T00:00:01Z", 20, total_input=35, event_id="second"),
                {**old, "timestamp": "2026-12-15T00:00:02Z"},
                {**first, "timestamp": "2026-12-15T00:00:03Z"},
                token_event("2026-12-15T00:00:04Z", 10, total_input=45, event_id="third"),
                token_event(END, 4, total_input=4, event_id="genuine-reset"),
            ])
            result = profile(root)
            self.assertEqual(result["totals"]["raw_input_tokens"], 59)
            self.assertEqual(result["totals"]["own_input_tokens"], 44)
            self.assertEqual(result["agents"][0]["repeated_token_deliveries"], 2)
            self.assertEqual(result["totals"]["counter_resets"], 1)

    def test_idless_partial_and_equal_spawn_matches_are_not_proof_of_replay(self) -> None:
        for leading_event in (True, False):
            with self.subTest(leading_event=leading_event), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                fork = "2026-12-15T00:00:02Z"
                match = token_event("2026-12-15T00:00:01Z" if leading_event else fork, 100)
                leading = [token_event(START, 10)] if leading_event else []
                write_session(root, "root", START, [*leading, match])
                write_session(root, "worker", fork, [match, token_event(END, 5)], parent="root")
                result = profile(root)
                worker = next(row for row in result["agents"] if row["agent"] == "worker")
                self.assertEqual(worker["own_input_tokens"], 105)
                self.assertEqual(worker["possible_inherited_token_events"], 1)
                self.assertEqual(worker["counter_resets"], 0)


if __name__ == "__main__":
    unittest.main()
