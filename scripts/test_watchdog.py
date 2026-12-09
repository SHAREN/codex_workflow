"""Offline tests for the read-only worker observer and decision filter."""
from __future__ import annotations

import datetime as dt
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
import sys
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codex_workflow"))
from runtime.watchdog import ObservationError, Tail, Worker, decide, observe, probe, timestamp

PARENT = "11111111-1111-4111-8111-111111111111"
W1 = "22222222-2222-4222-8222-222222222222"
W2 = "33333333-3333-4333-8333-333333333333"
T1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
T2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
BASE = time.time() - 3


def row(kind, payload, ts=BASE):
    return {"type": kind, "timestamp": dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat(),
            "payload": payload}


def meta(worker=W1, parent=PARENT):
    return row("session_meta", {"id": worker, "parent_thread_id": parent})


def event(kind, turn=T1, ts=BASE, **kw):
    return row("event_msg", {"type": kind, "turn_id": turn, **kw}, ts)


def command(index, code=1, kind="item_completed", turn=T1, ts=BASE):
    return event(kind, turn, ts, item={"type": "CommandExecution", "id": str(index),
                 "command": ["private command", "SECRET"], "cwd": "PRIVATE",
                 "exit_code": code, "aggregated_output": "private output"})


def write_rows(path, records, append=False):
    with path.open("ab" if append else "wb") as file:
        for record in records:
            file.write(json.dumps(record).encode() + b"\n")


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.day = self.root / "2026/12/03"
        self.day.mkdir(parents=True)
        self.log = self.day / ("rollout-" + W1 + ".jsonl")

    def state(self, expected=T1):
        w = Worker(W1, PARENT, BASE - 1, expected)
        w.apply(meta())
        w.apply(event("task_started"))
        return w

    def observe(self, workers=None, **kw):
        return observe(self.root, PARENT, workers or [W1 + ":" + T1], BASE - 1,
                       interval=.1, timeout=kw.pop("timeout", 0), **kw)

    def test_completion_and_privacy(self):
        write_rows(self.log, [meta(), event("task_started"), command(1, 0),
                             event("task_complete", last_agent_message="SECRET")])
        r = self.observe()
        self.assertEqual(r["outcome"], "completed")
        self.assertEqual(r["workers"][0]["commands"], 1)
        self.assertNotIn("SECRET", json.dumps(r))
        self.assertTrue(r["native_confirmation_required"])

    def test_batch_and_any(self):
        write_rows(self.log, [meta(), event("task_started"), event("task_complete")])
        p = self.day / ("rollout-" + W2 + ".jsonl")
        write_rows(p, [meta(W2), event("task_started", T2)])
        args = [W1 + ":" + T1, W2 + ":" + T2]
        self.assertEqual(self.observe(args)["outcome"], "timeout")
        self.assertEqual(self.observe(args, mode="any")["outcome"], "completed")
        write_rows(p, [event("task_complete", T2)], True)
        self.assertEqual(self.observe(args)["outcome"], "completed")

    def test_partial_record_and_incremental_read(self):
        write_rows(self.log, [meta(), event("task_started")])
        w = Worker(W1, PARENT, BASE - 1, T1)
        t = Tail(self.log, w)
        self.assertTrue(t.poll())
        raw = json.dumps(event("task_complete")).encode() + b"\n"
        with self.log.open("ab") as f:
            f.write(raw[:15])
        self.assertFalse(t.poll())
        self.assertEqual(w.status, "active")
        with self.log.open("ab") as f:
            f.write(raw[15:])
        self.assertTrue(t.poll())
        self.assertEqual(w.status, "completed")
        self.assertTrue(t.poll())
        self.assertEqual(w.status, "completed")

    def test_wait_returns_early_without_llm(self):
        write_rows(self.log, [meta(), event("task_started")])
        def finish():
            time.sleep(.2)
            write_rows(self.log, [event("task_complete", ts=time.time())], True)
        thread = threading.Thread(target=finish)
        thread.start()
        self.addCleanup(thread.join)
        start = time.monotonic()
        result = self.observe(timeout=3)
        self.assertEqual(result["outcome"], "completed")
        self.assertLess(time.monotonic() - start, 2)

    def test_wrong_parent_fails_closed(self):
        write_rows(self.log, [meta(parent=W2), event("task_started")])
        with self.assertRaises(ObservationError):
            self.observe()

    def test_stale_turn_does_not_finish_new_assignment(self):
        write_rows(self.log, [meta(), event("task_started", T2),
                             event("task_complete", T2)])
        self.assertEqual(self.observe()["outcome"], "timeout")
        self.assertEqual(self.observe()["workers"][0]["status"], "not_observed")

    def test_reuse_without_exact_turn_is_uncertain(self):
        write_rows(self.log, [meta(), event("task_started"), event("task_complete"),
                             event("task_started", T2)])
        self.assertEqual(self.observe([W1])["workers"][0]["signal"], "observation_uncertain")

    def test_old_records_ignored(self):
        write_rows(self.log, [meta(), event("task_started", ts=BASE-10),
                             event("task_complete", ts=BASE-9)])
        self.assertEqual(self.observe()["outcome"], "timeout")

    def test_repeated_failure_only_advisory(self):
        w = self.state()
        for i in range(3):
            w.apply(command(i))
        r = w.report(BASE+1, 900, 3)
        self.assertEqual(r["signal"], "repeated_failure_review")
        self.assertEqual(decide([r], "all"), "review")
        self.assertNotIn("SECRET", json.dumps(r))
        w.apply(command(4, 0))
        self.assertIsNone(w.report(BASE+1, 900, 3)["signal"])

    def test_progress_resets_repeated_error(self):
        w = self.state()
        for i in range(3):
            w.apply(command(i))
        w.apply(event("item_completed", item={"type": "FileChange", "status": "completed"}))
        self.assertIsNone(w.report(BASE+1, 900, 3)["signal"])

    def test_running_command_not_stalled(self):
        w = self.state()
        w.apply(command(1, kind="item_started"))
        self.assertIsNone(w.report(BASE+1000, 900, 3)["signal"])
        w.apply(command(1, 0, ts=BASE+1001))
        self.assertEqual(w.report(BASE+2002, 900, 3)["signal"], "inactivity_review")

    def test_abort_and_nonterminal_error(self):
        w = self.state()
        w.apply(event("error"))
        self.assertIsNone(w.report(BASE+1, 900, 3)["signal"])
        w.apply(event("turn_aborted"))
        self.assertEqual(w.report(BASE+1, 900, 3)["signal"], "aborted")

    def test_log_truncation(self):
        write_rows(self.log, [meta(), event("task_started")])
        t = Tail(self.log, Worker(W1, PARENT, BASE-1, T1))
        t.poll()
        self.log.write_bytes(b"")
        with self.assertRaises(ObservationError):
            t.poll()

    def test_missing_log_and_duplicate(self):
        self.assertEqual(self.observe()["outcome"], "timeout")
        with self.assertRaises(ObservationError):
            self.observe([W1, W1])

    def test_snapshot_drains_bounded_initial_prefix(self):
        write_rows(self.log, [meta(), event("task_started"),
                             row("ignored", {"padding": "x"*4096}),
                             event("task_complete")])
        with patch("runtime.watchdog.MAX_BATCH", 32):
            result = self.observe(timeout=0)
        self.assertTrue(result["complete_snapshot"])
        self.assertEqual(result["recovery_action"], "collect_terminal_reports")

    def test_incomplete_snapshot_and_missing_worker_never_claim_success(self):
        write_rows(self.log, [meta(), event("task_started"), event("task_complete")])
        missing = self.observe([W1+":"+T1, W2+":"+T2], mode="any")
        self.assertFalse(missing["complete_snapshot"])
        self.assertEqual(missing["recovery_action"], "reconcile_native_state")
        with self.log.open("ab") as f:
            f.write(b'{"partial":')
        partial = self.observe()
        self.assertFalse(partial["complete_snapshot"])
        self.assertEqual(partial["recovery_action"], "reconcile_native_state")
        self.assertNotEqual(partial["outcome"], "completed")

    def test_duplicate_records_do_not_inflate_progress(self):
        w = self.state()
        token = row("token_usage_record", {"turn_id":T1, "response_id":"r1"})
        w.apply(token)
        w.apply(token)
        w.apply(command(1, 0))
        w.apply(command(1, 0))
        report = w.report(BASE+1, 900, 3)
        self.assertEqual(report["model_responses"], 1)
        self.assertEqual(report["commands"], 1)
        self.assertEqual(report["observed_events"], 2)

    def test_unrelated_success_does_not_hide_repeated_failure(self):
        w = self.state()
        for i in range(3):
            w.apply(command(i))
            ok = command(100+i, 0)
            ok["payload"]["item"]["command"] = ["different", "read"]
            w.apply(ok)
        self.assertEqual(w.report(BASE+1, 900, 3)["signal"], "repeated_failure_review")

    def test_budget_is_advisory_for_active_worker(self):
        w = self.state()
        for i in range(120):
            w.apply(row("token_usage_record", {"turn_id":T1, "response_id":str(i)}))
        r = w.report(BASE+1, 900, 3)
        self.assertTrue(r["budget_review_due"])
        self.assertEqual(r["budget_checkpoint"], 1)
        self.assertIsNone(r["signal"])
        self.assertEqual(r["status"], "active")

    def test_checkpoint_repeated_empty_wait_and_real_progress(self):
        write_rows(self.log, [meta(), event("task_started")])
        first = self.observe()
        self.assertEqual(first["recovery_action"], "compare_progress_then_native_wait")
        second = self.observe(previous=first["progress_checkpoint"])
        third = self.observe(previous=second["progress_checkpoint"])
        self.assertEqual(third["recovery_action"], "review_no_progress")
        write_rows(self.log, [command(4, 0)], True)
        progressed = self.observe(previous=third["progress_checkpoint"])
        self.assertEqual(progressed["progress_checkpoint"][W1]["unchanged_intervals"], 0)
        self.assertEqual(progressed["recovery_action"], "compare_progress_then_native_wait")

    def test_checkpoint_regression_fails_closed(self):
        write_rows(self.log, [meta(), event("task_started")])
        prior = self.observe()["progress_checkpoint"]
        prior[W1]["commands"] = 100
        with self.assertRaises(ObservationError):
            self.observe(previous=prior)

    def test_known_running_command_is_not_no_progress_blocker(self):
        write_rows(self.log, [meta(), event("task_started"),
                             command(1, kind="item_started")])
        first = self.observe()
        second = self.observe(previous=first["progress_checkpoint"])
        third = self.observe(previous=second["progress_checkpoint"])
        self.assertEqual(third["recovery_action"], "compare_progress_then_native_wait")
        self.assertEqual(third["workers"][0]["running_commands_observed"], 1)

    def test_feature_probe_does_not_claim_verified_wake(self):
        fake = Mock(returncode=0, stdout="multi_agent stable true\nwake_on_agent_messages under development false\n")
        with patch("runtime.watchdog.subprocess.run", return_value=fake) as run:
            result = probe("codex")
            self.assertFalse(result["live_wake_verified"])
            self.assertEqual(result["delivery_mode"], "native_wait")
            self.assertEqual(run.call_args.args[0], ["codex", "features", "list"])


if __name__ == "__main__":
    unittest.main()
