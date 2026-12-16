"""Offline regressions for the read-only task status command."""

from __future__ import annotations

import argparse
import json
from contextlib import closing, redirect_stdout
import io
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "codex_workflow"
sys.path.insert(0, str(PACKAGE))
sys.path.insert(0, str(ROOT / "scripts"))

from runtime import check_evidence, task_status, workflow
from runtime.layout import PackageLayout
import package_release


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        check=True,
        text=True,
    )
    return result.stdout.strip()


class TaskStatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name) / "project"
        self.project.mkdir()
        (self.project / ".gitignore").write_text(".task/\n", encoding="utf-8")
        (self.project / "source.txt").write_text("one\n", encoding="utf-8")
        git(self.project, "init", "-q")
        git(self.project, "config", "user.name", "Task Status Test")
        git(self.project, "config", "user.email", "task-status@example.invalid")
        git(self.project, "add", ".gitignore", "source.txt")
        git(self.project, "commit", "-m", "baseline")
        self.head = git(self.project, "rev-parse", "HEAD")
        self.evidence = self.project / ".task" / "check-evidence"

    def _report(self, **kwargs):
        with patch.object(
            task_status,
            "_read_gitnexus",
            return_value={"state": "unknown", "source": "gitnexus status --json"},
        ):
            return task_status.build_status(self.project, **kwargs)

    def _record_cleanup(
        self, check_id: str, script_text: str, *, blocked_exit_code: int | None = None
    ):
        script = Path(self.temporary.name) / f"{check_id}-command.py"
        script.write_text(script_text, encoding="utf-8")
        record, path, status = check_evidence.run_check(
            argparse.Namespace(
                root=self.project,
                evidence_dir=self.evidence,
                check=check_id,
                input=[script],
                tool_version=[f"python={platform.python_version()}"],
                dependency=[],
                env=[],
                sensitive_env=[],
                inputs_complete=True,
                log=None,
                command=[sys.executable, "-B", str(script)],
                blocked_exit_code=blocked_exit_code,
            )
        )
        return record, path, status, script

    def _write_check(self, *, revision: str, outcome: str = "passed") -> Path:
        self.evidence.mkdir(parents=True, exist_ok=True)
        path = self.evidence / "unit-20261215T000000Z.json"
        path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "check": "unit",
                    "finished_at": "2026-12-15T00:00:00Z",
                    "revision": revision,
                    "outcome": outcome,
                    "exit_code": 0 if outcome == "passed" else 1,
                    "duration_ms": 123,
                    "reusable": True,
                    "stable_during_run": True,
                    "coverage_complete": True,
                    "log": {"path": ".task/logs/unit.log"},
                }
            ),
            encoding="utf-8",
        )
        return path

    def test_old_green_check_is_stale_after_a_new_commit(self) -> None:
        self._write_check(revision=self.head)
        (self.project / "source.txt").write_text("two\n", encoding="utf-8")
        git(self.project, "add", "source.txt")
        git(self.project, "commit", "-m", "new source")

        report = self._report(evidence_dir=self.evidence)

        self.assertEqual(report["checks"]["results"][0]["outcome"], "passed")
        self.assertEqual(report["checks"]["results"][0]["freshness"], "stale")
        self.assertEqual(report["merge_readiness"]["state"], "unknown")
        self.assertFalse(report["github_polled"])

    def test_pr_and_queue_snapshots_are_read_only_and_revision_bound(self) -> None:
        merge_db = Path(self.temporary.name) / "merge.sqlite"
        with closing(sqlite3.connect(merge_db)) as db:
            db.execute(
                "CREATE TABLE merge_tasks(task TEXT PRIMARY KEY, repo TEXT, pr INTEGER, "
                "head TEXT, goal TEXT, status TEXT, detail TEXT, observed REAL, required_checks TEXT)"
            )
            db.execute(
                "INSERT INTO merge_tasks VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    "WF11",
                    "owner/project",
                    11,
                    "a" * 40,
                    "merged",
                    "READY_FOR_QUEUE",
                    "last recorded aggregate",
                    1790000000.0,
                    json.dumps(["Build", "Unit"]),
                ),
            )
            db.commit()
        before = merge_db.read_bytes()

        queue_db = Path(self.temporary.name) / "queue.sqlite"
        with closing(sqlite3.connect(queue_db)) as db:
            db.execute("CREATE TABLE snapshots(repo TEXT, pr INTEGER, data TEXT)")
            db.execute(
                "INSERT INTO snapshots VALUES(?,?,?)",
                (
                    "owner/project",
                    11,
                    json.dumps(
                        {
                            "head": "b" * 40,
                            "status": "WAITING_QUEUE_CONDITIONS",
                            "reason": "stored fixture",
                            "observed_at": "2026-12-14T20:00:00Z",
                        }
                    ),
                ),
            )
            db.commit()

        report = self._report(merge_db=merge_db, queue_db=queue_db, task_id="WF11")

        self.assertEqual(report["pull_request"]["status"], "READY_FOR_QUEUE")
        self.assertEqual(report["pull_request"]["required_checks"], ["Build", "Unit"])
        self.assertEqual(report["pull_request"]["freshness"], "stale")
        self.assertEqual(report["mergify_queue"]["freshness"], "stale")
        self.assertEqual(merge_db.read_bytes(), before)
        self.assertFalse(report["github_polled"])
        self.assertFalse(report["github_mutated"])

    def test_missing_service_keeps_local_results_visible(self) -> None:
        self._write_check(revision=self.head)
        invalid = self.evidence / "broken.json"
        invalid.write_text("{", encoding="utf-8")

        report = self._report(
            evidence_dir=self.evidence,
            merge_db=Path(self.temporary.name) / "missing.sqlite",
        )

        self.assertEqual(report["checkout"]["state"], "available")
        self.assertEqual(report["checks"]["results"][0]["freshness"], "revision_matches")
        self.assertEqual(report["checks"]["invalid_records"], 1)
        self.assertEqual(report["pull_request"]["state"], "unknown")
        self.assertEqual(report["cleanup"]["state"], "unknown")
        self.assertEqual(report["mergify_queue"]["state"], "unknown")

    def test_invalid_utf8_keeps_other_status_sections_and_blocks_cleanup(self) -> None:
        self._write_check(revision=self.head)
        (self.evidence / "broken.json").write_bytes(b"\xff")
        report = self._report(evidence_dir=self.evidence, cleanup_check_id="unit")
        self.assertEqual(report["checkout"]["state"], "available")
        self.assertEqual(report["checks"]["invalid_records"], 1)
        self.assertEqual(report["checks"]["results"][0]["check"], "unit")
        self.assertEqual(report["cleanup"]["status"], "unknown")

    def test_exact_cleanup_id_reports_available_blocked_record(self) -> None:
        record, path, status, _script = self._record_cleanup(
            "browser-cleanup",
            "raise SystemExit(75)\n",
            blocked_exit_code=75,
        )
        self.assertEqual(status, 75)
        self.assertEqual(record["outcome"], "blocked")

        cleanup = self._report(
            evidence_dir=self.evidence, cleanup_check_id="browser-cleanup"
        )["cleanup"]

        self.assertEqual(cleanup["state"], "available")
        self.assertEqual(cleanup["check_id"], "browser-cleanup")
        self.assertEqual(cleanup["status"], "blocked")
        self.assertEqual(cleanup["freshness"], "unknown")
        self.assertEqual(cleanup["source"], path.relative_to(self.project).as_posix())
        self.assertEqual(cleanup["observed_at"], task_status._timestamp(record["finished_at"]))

        near_match = self._report(
            evidence_dir=self.evidence, cleanup_check_id="browser-clean"
        )["cleanup"]
        self.assertEqual(near_match["state"], "unknown")
        self.assertEqual(near_match["status"], "missing")

    def test_exact_cleanup_id_reports_stale_record(self) -> None:
        record, path, status, script = self._record_cleanup(
            "browser-cleanup", "print('cleanup complete')\n"
        )
        self.assertEqual(status, 0)
        self.assertEqual(record["outcome"], "passed")
        script.write_text("print('cleanup inputs changed')\n", encoding="utf-8")

        cleanup = self._report(
            evidence_dir=self.evidence, cleanup_check_id="browser-cleanup"
        )["cleanup"]

        self.assertEqual(cleanup["state"], "available")
        self.assertEqual(cleanup["status"], "stale")
        self.assertEqual(cleanup["freshness"], "stale")
        self.assertEqual(cleanup["source"], path.relative_to(self.project).as_posix())
        self.assertEqual(cleanup["observed_at"], task_status._timestamp(record["finished_at"]))

    def test_gitnexus_staleness_is_reported_when_commit_metadata_matches(self) -> None:
        response = subprocess.CompletedProcess(
            ["gitnexus", "status", "--json"],
            0,
            json.dumps(
                {
                    "index": {"commit": self.head},
                    "current": {"commit": self.head},
                    "status": "stale",
                }
            ),
            "",
        )
        with (
            patch.object(task_status.shutil, "which", return_value="gitnexus.exe"),
            patch.object(task_status.subprocess, "run", return_value=response),
        ):
            result = task_status._read_gitnexus(self.project)

        self.assertEqual(result["state"], "available")
        self.assertEqual(result["freshness"], "stale")

    def test_workflow_command_and_release_package_include_status_module(self) -> None:
        package = PackageLayout.resolve(PACKAGE)
        self.assertTrue((package.root / "runtime" / "task_status.py").is_file())
        self.assertTrue((package.root / "operate" / "task_status.md").is_file())

        names = [
            name.rstrip("/")
            for _path, name, is_directory in package_release._source_entries(PACKAGE)
            if not is_directory
        ]
        package_release._verify_member_names(names)
        names.remove("codex_workflow/runtime/task_status.py")
        with self.assertRaisesRegex(package_release.ReleaseError, "archive is missing"):
            package_release._verify_member_names(names)

    def test_workflow_cli_emits_json_without_github_access(self) -> None:
        output = io.StringIO()
        with (
            patch.object(
                task_status,
                "_read_gitnexus",
                return_value={"state": "unknown", "source": "gitnexus status --json"},
            ),
            patch.object(
                sys,
                "argv",
                [
                    "workflow.py",
                    "task-status",
                    "--project",
                    str(self.project),
                    "--cleanup-check-id",
                    "browser-cleanup",
                ],
            ),
            redirect_stdout(output),
        ):
            result = workflow.main()

        report = json.loads(output.getvalue())
        self.assertEqual(result, 0)
        self.assertTrue(report["read_only"])
        self.assertFalse(report["github_polled"])
        self.assertEqual(report["checkout"]["revision"], self.head)
        self.assertEqual(report["cleanup"]["check_id"], "browser-cleanup")
        self.assertEqual(report["cleanup"]["status"], "missing")


if __name__ == "__main__":
    unittest.main()
