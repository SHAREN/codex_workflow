import sqlite3
from contextlib import closing
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codex_workflow"))
from runtime import merge_tasks as m


class MergeTaskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "state.sqlite"
        self.db = m.connect(self.path)
        self.addCleanup(self.db.close)
        self.head = "a" * 40
        self.repo = "owner/repo"
        m.bind(self.db, "task", self.repo, 1, self.head, "merged")
        self.task = dict(self.db.execute("SELECT * FROM merge_tasks").fetchone())
        self.pr = {"number": 1, "state": "open", "merged": False, "draft": False,
                   "mergeable": True, "head": {"sha": self.head},
                   "base": {"ref": "main", "repo": {"full_name": self.repo}}}
        self.checks = [{"name": n, "app": {"slug": a}, "status": "completed", "conclusion": c}
                       for n, a, c in [("pr-preflight", "github-actions", "success"),
                                       ("Mergify Merge Protections", "mergify", "neutral"),
                                       ("Mergify Merge Queue", "mergify", "neutral")]]

    def test_ready_wait_and_failure(self):
        self.assertEqual(m.evaluate(self.task, self.pr, self.checks, {})[0], "READY_FOR_QUEUE")
        self.pr["labels"] = [{"name": "queued"}]
        self.assertEqual(m.evaluate(self.task, self.pr, self.checks, {})[0], "WAITING")
        self.pr["labels"] = [{"name": "dequeued"}]
        self.assertEqual(m.evaluate(self.task, self.pr, self.checks, {"reason": "timeout"}), ("DEQUEUED", "timeout"))

    def test_exact_merge_and_release_distinction(self):
        self.pr.update(merged=True, merged_at="2026-01-01", merge_commit_sha="b"*40, merged_by={"login": "mergify[bot]"})
        self.assertEqual(m.evaluate(self.task, self.pr, [], {})[0], "COMPLETE")
        self.assertEqual(m.evaluate(dict(self.task, goal="deployed"), self.pr, [], {})[0], "RELEASE_REVIEW_REQUIRED")
        self.pr["merged_by"]["login"] = "human"
        self.assertEqual(m.evaluate(self.task, self.pr, [], {})[0], "MERGE_UNVERIFIED")
        self.pr["head"]["sha"] = "c"*40
        self.assertEqual(m.evaluate(self.task, self.pr, [], {})[0], "HEAD_CHANGED")

    def test_no_spoofed_or_stale_preflight(self):
        self.checks[0]["app"]["slug"] = "other"
        self.assertEqual(m.evaluate(self.task, self.pr, self.checks, {})[0], "WAITING")
        self.checks[0]["app"]["slug"] = "github-actions"
        self.checks[0]["conclusion"] = "failure"
        self.assertEqual(m.evaluate(self.task, self.pr, self.checks, {})[0], "PREFLIGHT_FAILED")

    def test_project_specific_required_checks(self):
        names = ["verify", "integration"]
        m.bind(self.db, "multi", self.repo, 1, self.head, "merged", required_checks=names)
        task = dict(self.db.execute("SELECT * FROM merge_tasks WHERE task='multi'").fetchone())
        checks = self.checks[1:] + [{"name": "verify", "app": {"slug": "github-actions"},
                                    "status": "completed", "conclusion": "success"}]
        self.assertEqual(m.evaluate(task, self.pr, checks, {})[0], "WAITING")
        checks.append({"name": "integration", "app": {"slug": "other"},
                       "status": "completed", "conclusion": "success"})
        self.assertEqual(m.evaluate(task, self.pr, checks, {})[0], "WAITING")
        checks[-1]["app"]["slug"] = "github-actions"
        self.assertEqual(m.evaluate(task, self.pr, checks, {})[0], "READY_FOR_QUEUE")
        checks[-1]["conclusion"] = "failure"
        self.assertEqual(m.evaluate(task, self.pr, checks, {})[0], "PREFLIGHT_FAILED")
        with self.assertRaises(ValueError):
            m.bind(self.db, "multi", self.repo, 1, self.head, "merged", required_checks=["verify"])
        self.db.rollback()

    def test_legacy_db_migrates_default_check(self):
        path = Path(self.temp.name) / "legacy.sqlite"
        with closing(sqlite3.connect(path)) as old, old:
            old.execute("CREATE TABLE merge_tasks(task TEXT PRIMARY KEY, repo TEXT NOT NULL, "
                        "pr INTEGER NOT NULL, head TEXT NOT NULL, goal TEXT NOT NULL, "
                        "status TEXT, detail TEXT, observed REAL NOT NULL DEFAULT 0)")
            old.execute("INSERT INTO merge_tasks(task,repo,pr,head,goal) VALUES(?,?,?,?,?)",
                        ("legacy", self.repo, 1, self.head, "merged"))
        with closing(m.connect(path)) as db:
            task = dict(db.execute("SELECT * FROM merge_tasks").fetchone())
            self.assertEqual(m.evaluate(task, self.pr, self.checks, {})[0], "READY_FOR_QUEUE")

    def test_waiting_request_and_conflict(self):
        self.checks[2]["status"] = "in_progress"
        self.assertEqual(m.evaluate(self.task, self.pr, self.checks, {"status": "WAITING_QUEUE_CONDITIONS"})[0], "WAITING")
        self.pr["mergeable"] = False
        self.assertEqual(m.evaluate(self.task, self.pr, self.checks, {})[0], "CONFLICT")

    def test_durable_dedup_and_replay(self):
        m.record(self.db, self.task, "PREFLIGHT_FAILED", "failure", 10)
        event = m.pending(self.db, "task")[0]
        m.record(self.db, self.task, "PREFLIGHT_FAILED", "failure", 11)
        self.assertEqual(m.pending(self.db, "task"), [event])
        with closing(m.connect(self.path)) as reopened:
            self.assertEqual(m.pending(reopened, "task"), [event])
        m.record(self.db, self.task, "WAITING", "queued", 12)
        self.assertEqual(m.pending(self.db, "task"), [])
        m.record(self.db, self.task, "PREFLIGHT_FAILED", "failure", 9)
        self.assertEqual(m.pending(self.db, "task"), [])

    def test_explicit_rebind(self):
        m.record(self.db, self.task, "DEQUEUED", "timeout", 10)
        with self.assertRaises(ValueError):
            m.bind(self.db, "task", self.repo, 1, "b"*40, "merged")
        self.db.rollback()
        m.bind(self.db, "task", self.repo, 1, "b"*40, "merged", True)
        self.assertEqual(m.pending(self.db, "task"), [])
        with self.assertRaises(ValueError):
            m.record(self.db, self.task, "COMPLETE", "old", 20)

    def test_poll_api_failure_is_not_completion(self):
        with patch.object(m, "gh_json", side_effect=OSError("network")):
            self.assertEqual(m.poll(self.task, None)[0], "EVIDENCE_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
