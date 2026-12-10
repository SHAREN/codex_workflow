"""No-inference native RPC and exact-runtime selection regressions."""
from __future__ import annotations
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codex_workflow/runtime"))
import native_catalog as native


class Input(io.StringIO):
    def __init__(self, broken=False):
        super().__init__()
        self.broken, self.written = broken, ""

    def close(self):
        if not self.closed:
            self.written = self.getvalue()
            super().close()
            if self.broken:
                raise BrokenPipeError("child already exited")


class NativeCatalogTests(unittest.TestCase):
    def process(self, provider="openai", reported="0.175.0", broken=False):
        rows = [
            {"id": 1, "result": {"userAgent": "codex_cli_rs/" + reported}},
            {"id": 2, "result": {"config": {"model_provider": provider}}},
            {"id": 3, "result": {"data": [{"model": "gpt-6.3-luna",
                                          "supportedReasoningEfforts": [{"reasoningEffort": "low"}]}]}},
        ]
        process = Mock()
        process.stdin = Input(broken)
        process.stdout = io.StringIO("".join(json.dumps(row) + "\n" for row in rows))
        process.wait.return_value = 0
        return process

    def read(self, process):
        with patch.object(native, "executable_path", return_value=("/official/codex", "0.175.0", "explicit_executable")), \
                patch.object(native.subprocess, "Popen", return_value=process):
            return native.read_catalog("/official/codex", codex_home="/isolated/home")

    def test_exact_director_version_prefers_observed_matching_daemon_over_alpha_desktop(self):
        candidates = [
            {"path": "/desktop/alpha", "priority": 0, "observed": True},
            {"path": "/daemon/stable", "priority": 1, "observed": True},
            {"path": "/daemon/stable", "priority": 3, "observed": False},
        ]
        inspect = Mock(side_effect=lambda path: "0.175.0-alpha.1" if "alpha" in path else "0.175.0")
        self.assertEqual(native.choose_executable(candidates, "0.175.0", inspect),
                         ("/daemon/stable", "0.175.0"))
        self.assertEqual(inspect.call_count, 2)
        self.assertFalse(native.matches_runtime("0.175.0-alpha.1", "0.175.0"))
        with self.assertRaisesRegex(ValueError, "no verified"):
            native.choose_executable(candidates[:1], "0.175.0", inspect)

    def test_known_runtime_never_uses_unobserved_or_ambiguous_version(self):
        with self.assertRaisesRegex(ValueError, "no verified"):
            native.choose_executable([{"path": "/installed", "priority": 0, "observed": False}],
                                     "0.175.0", lambda _: "0.175.0")
        with self.assertRaisesRegex(ValueError, "multiple"):
            native.choose_executable([
                {"path": "/one", "priority": 0, "observed": True},
                {"path": "/two", "priority": 0, "observed": True}],
                inspect=lambda path: "0.173.0" if path == "/one" else "0.175.0")

    def test_actual_old_parent_never_borrows_newer_desktop_catalog(self):
        candidates = [
            {"path": "/parent/old", "priority": -1, "observed": True, "parent": True},
            {"path": "/desktop/new", "priority": 0, "observed": True},
        ]
        inspect = lambda path: "0.155.0" if "old" in path else "0.175.0"
        self.assertEqual(native.choose_executable(candidates, inspect=inspect), ("/parent/old", "0.155.0"))
        with self.assertRaisesRegex(ValueError, "no verified"):
            native.choose_executable(candidates, "0.175.0", inspect)

    def test_catalog_uses_only_metadata_rpc_and_closes_own_process(self):
        process = self.process()
        result = self.read(process)
        methods = [json.loads(line)["method"] for line in process.stdin.written.splitlines()]
        self.assertEqual(methods, ["initialize", "initialized", "config/read", "model/list"])
        self.assertEqual(result["runtime_version"], "0.175.0")
        self.assertEqual(result["models"][0]["model"], "gpt-6.3-luna")
        process.wait.assert_called_once_with(timeout=3)
        process.terminate.assert_not_called()
        process.kill.assert_not_called()
        self.assertTrue(process.stdout.closed)

    def test_provider_and_prerelease_identity_fail_before_model_list(self):
        for process, message in ((self.process(provider="codex-lb"), "built-in OpenAI"),
                                 (self.process(reported="0.175.0-alpha.1"), "identity changed")):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.read(process)
            self.assertNotIn('"method": "model/list"', process.stdin.written)
            self.assertTrue(process.stdout.closed)

    def test_broken_stdin_and_stuck_child_still_terminate_kill_and_wait(self):
        process = self.process(broken=True)
        process.wait.side_effect = [
            subprocess.TimeoutExpired("own catalog child", 3),
            subprocess.TimeoutExpired("own catalog child", 3), 0]
        self.assertEqual(self.read(process)["provider"], "openai")
        process.terminate.assert_called_once_with()
        process.kill.assert_called_once_with()
        self.assertEqual(process.wait.call_count, 3)
        self.assertTrue(process.stdout.closed)


if __name__ == "__main__":
    unittest.main()
