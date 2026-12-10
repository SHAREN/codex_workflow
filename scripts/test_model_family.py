"""Offline policy, role preservation and portable exec regressions."""
from __future__ import annotations
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "codex_workflow" / "runtime"))
import model_family as family
import orchestration


def catalog(models=None, runtime="0.175.0"):
    if models is None:
        models = {f"gpt-6.{minor}-{kind}": ("low", "medium", "high", "xhigh", "max")
                  for kind in ("luna", "terra", "sol") for minor in (3, 10)}
        models["gpt-6.2-sol"] = ("high", "xhigh")
    return {"source": "native_model_list", "provider": "openai", "runtime_version": runtime,
            "executable": "/official/codex", "models": [
                {"id": name, "model": name, "supportedReasoningEfforts": [
                    {"reasoningEffort": effort} for effort in levels]}
                for name, levels in models.items()]}


class ModelFamilyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        (self.home / "agents").mkdir()
        (self.home / "codex_workflow/templates/agents").mkdir(parents=True)
        self.settings = self.home / "codex_workflow/settings.json"
        self.settings.write_text(json.dumps({"hydrogen_enabled": False, "unrelated": 123,
                                            "model_update_policy": "latest_family"}))
        self.config = self.home / "config.toml"
        self.config.write_bytes(b'model_provider = "openai"\r\nmodel_reasoning_effort = "xhigh"\r\n'
                                b'[agents]\r\ndefault_subagent_model = "gpt-6-luna" # preserve\r\n'
                                b'default_subagent_reasoning_effort = "medium"\r\n')
        for name in family.ALL_ROLES:
            kind = family.role_family(name)
            effort = "low" if name == "default_executor" else "medium" if kind == "luna" else "high"
            self.write_profile(name, "gpt-6-" + kind, effort)
        self.write_profile("archivist", "gpt-6-luna", "high")
        self.write_profile("senior_executor_gpt61", "gpt-6.1-sol", "high")

    def write_profile(self, name, model, effort):
        text = (f'name = "{name}"\r\nmodel = "{model}" # keep comment\r\n'
                f'model_reasoning_effort = "{effort}"\r\nsandbox_mode = "read-only"\r\n'
                'developer_instructions = """Keep owner scope, budget and acceptance."""\r\n')
        for root in ("agents", "codex_workflow/templates/agents"):
            (self.home / root / (name + ".toml")).write_bytes(text.encode())

    def snapshot(self):
        return {path.relative_to(self.home).as_posix(): path.read_bytes()
                for path in self.home.rglob("*") if path.is_file() and path.suffix in (".toml", ".json")}

    def test_latest_numeric_models_preserve_families_efforts_and_all_nine_names(self):
        settings_before = self.settings.read_bytes()
        for role in family.ALL_ROLES:
            with self.subTest(role=role):
                path = self.home / "agents" / (role + ".toml")
                before = path.read_bytes()
                parsed = tomllib.loads(before.decode())
                result = family.resolve(role, home=self.home, catalog=catalog())
                selected = "gpt-6.10-" + family.role_family(role)
                self.assertEqual(result["model_id"], selected)
                self.assertEqual(result["model_effort"], parsed["model_reasoning_effort"])
                self.assertEqual(result["spawn_args"], {"agent_type": role})
                self.assertEqual(result["canonical_role"], family.canonical_role(role))
                self.assertEqual(path.read_bytes(), before.replace(parsed["model"].encode(), selected.encode()))
        self.assertEqual(self.settings.read_bytes(), settings_before)
        configured = tomllib.loads(self.config.read_text())
        self.assertNotIn("model", configured)
        self.assertEqual(configured["model_reasoning_effort"], "xhigh")
        self.assertEqual(configured["agents"]["default_subagent_model"], "gpt-6.10-luna")

    def test_only_luna_low_catalog_does_not_block_or_rewrite_other_profiles(self):
        before = self.snapshot()
        result = family.resolve("default_executor", home=self.home,
                                catalog=catalog({"gpt-6.3-luna": ("low",)}))
        self.assertEqual(result["model_id"], "gpt-6.3-luna")
        self.assertIn("medium", result["profile_sync_skipped"][0]["reason"])
        changed = {key for key, value in self.snapshot().items() if value != before[key]}
        self.assertEqual(changed, {"agents/default_executor.toml",
                                  "codex_workflow/templates/agents/default_executor.toml"})

    def test_newer_requested_profile_is_not_downgraded_before_any_write(self):
        self.write_profile("default_executor", "gpt-6.3-luna", "low")
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "downgrade"):
            family.resolve("default_executor", home=self.home,
                           catalog=catalog({"gpt-6.2-luna": ("low", "medium")}))
        self.assertEqual(self.snapshot(), before)

    def test_newer_optional_default_is_skipped_without_blocking_requested_role(self):
        self.config.write_bytes(self.config.read_bytes().replace(b"gpt-6-luna", b"gpt-6.10-luna"))
        before = self.config.read_bytes()
        result = family.resolve("default_executor", home=self.home,
                                catalog=catalog({"gpt-6.3-luna": ("low", "medium")}))
        self.assertEqual(result["model_id"], "gpt-6.3-luna")
        self.assertIn("downgrade", result["profile_sync_skipped"][0]["reason"])
        self.assertEqual(self.config.read_bytes(), before)

    def test_missing_requested_effort_and_wrong_family_require_review_without_writes(self):
        for models in ({"gpt-6.3-luna": ("low",)}, {"gpt-6.3-sol": ("high",)}):
            before = self.snapshot()
            with self.assertRaisesRegex(ValueError, "no advertised terra"):
                family.resolve("terra_executor", home=self.home, catalog=catalog(models))
            self.assertEqual(self.snapshot(), before)

    def test_template_mismatch_is_validated_before_writes(self):
        target = self.home / "codex_workflow/templates/agents/default_executor.toml"
        target.write_bytes(target.read_bytes().replace(b'"low"', b'"unsupported"'))
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "supports effort"):
            family.resolve("default_executor", home=self.home, catalog=catalog())
        self.assertEqual(self.snapshot(), before)

    def test_pinned_lb_uses_manual_profile_without_rpc_or_writes(self):
        family.set_policy(self.home, "pinned")
        self.config.write_bytes(self.config.read_bytes().replace(b'"openai"', b'"codex-lb"'))
        before = self.snapshot()
        with patch.object(family, "load_catalog", side_effect=AssertionError("RPC is forbidden")), \
                patch.object(family, "atomic_replace", side_effect=AssertionError("write is forbidden")):
            result = family.apply_cap({"action": "dispatch", "role": "senior_executor_gpt61"},
                                      home=self.home, env={})
            chosen = family.select_family("luna", "low", home=self.home, pinned_model="gpt-6-luna")
        self.assertEqual(result["spawn_args"], {"agent_type": "senior_executor_gpt61"})
        self.assertEqual(result["model_id"], "gpt-6.1-sol")
        self.assertEqual(chosen["model_id"], "gpt-6-luna")
        self.assertEqual(self.snapshot(), before)

    def test_auto_setting_preserves_hydrogen_and_other_owner_values(self):
        family.set_policy(self.home, "pinned")
        family.set_policy(self.home, "latest_family")
        self.assertEqual(json.loads(self.settings.read_text()), {
            "hydrogen_enabled": False, "unrelated": 123, "model_update_policy": "latest_family"})

    def test_exact_runtime_and_native_provenance_reject_mixed_catalog_before_write(self):
        for fixture in (catalog(runtime="0.175.0-alpha.1"),
                        {**catalog(), "source": "shared_cache"},
                        {**catalog(), "provider": "codex-lb"}):
            before = self.snapshot()
            with self.assertRaises(ValueError):
                family.resolve("default_executor", home=self.home, catalog=fixture,
                               expected_runtime="0.175.0")
            self.assertEqual(self.snapshot(), before)

    def test_hydrogen_disabled_route_uses_latest_terra_with_same_admission(self):
        decision = orchestration.next_worker(complexity="high", ownership_released=True,
                                             hydrogen_enabled=False)
        result = family.apply_cap(decision, "gpt-6.2-sol", home=self.home,
                                  env={}, catalog=catalog(), runtime_version="0.175.0")
        self.assertEqual(result["action"], "dispatch")
        self.assertEqual(result["reason"], "hydrogen_disabled_by_user")
        self.assertEqual(result["model_id"], "gpt-6.10-terra")
        self.assertEqual(result["model_effort"], "high")
        self.assertEqual(result["spawn_args"], {"agent_type": "terra_executor"})

    def test_failed_second_write_rolls_back_only_own_first_write(self):
        before = self.snapshot()
        real = family.atomic_replace
        template = self.home / "codex_workflow/templates/agents/default_executor.toml"
        def fail_template(path, old, new):
            if path == template:
                raise OSError("simulated template write failure")
            return real(path, old, new)
        with patch.object(family, "atomic_replace", side_effect=fail_template):
            with self.assertRaisesRegex(OSError, "template"):
                family.resolve("default_executor", home=self.home, catalog=catalog())
        self.assertEqual(self.snapshot(), before)

    def test_compare_and_swap_rejects_concurrent_change(self):
        path = self.home / "agents/default_executor.toml"
        before = path.read_bytes()
        path.write_bytes(before + b"# concurrent owner edit\r\n")
        with self.assertRaisesRegex(ValueError, "concurrently"):
            family.atomic_replace(path, before, b"not permitted")
        self.assertTrue(path.read_bytes().endswith(b"# concurrent owner edit\r\n"))

    def test_family_cli_exec_has_no_stdout_and_preserves_native_arguments(self):
        argv = ["model_family.py", "--home", str(self.home), "--family", "luna", "--effort", "low",
                "--codex-executable", "/official/codex", "--exec-codex", "--",
                "app-server", "--disable", "apps", "--disable", "plugins"]
        output = io.StringIO()
        with patch.object(sys, "argv", argv), patch.object(family, "load_catalog", return_value=catalog()) as rpc, \
                patch.object(os, "execvpe", side_effect=SystemExit(0)) as execute, contextlib.redirect_stdout(output):
            with self.assertRaises(SystemExit):
                family.main()
        self.assertEqual(rpc.call_count, 1)
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(execute.call_args.args[1], [
            "/official/codex", "app-server", "-c", 'model="gpt-6.10-luna"',
            "-c", 'model_reasoning_effort="low"', "--disable", "apps", "--disable", "plugins"])

    def test_role_cli_passes_explicit_account_home_to_the_catalog(self):
        argv = ["model_family.py", "--home", str(self.home), "--role", "default_executor",
                "--main-model", "gpt-6.2-sol", "--codex-home", str(self.home / "actual-account")]
        with patch.object(sys, "argv", argv), patch.object(family, "load_catalog", return_value=catalog()) as rpc, \
                contextlib.redirect_stdout(io.StringIO()), patch.dict(os.environ, {}, clear=True):
            self.assertEqual(family.main(), 0)
        self.assertEqual(rpc.call_args.args[-1], self.home / "actual-account")

    def test_exec_rejects_conflicting_overrides_and_nonserver_commands(self):
        for args in (["exec"], ["app-server", "-m", "x"],
                     ["app-server", "-c", 'model="x"'],
                     ["app-server", '--config=model_provider="codex-lb"'],
                     ["app-server", '-cmodel_reasoning_effort="high"']):
            with self.subTest(args=args), self.assertRaises(ValueError):
                family.exec_arguments("/official/codex", "gpt-6-luna", "low", args)

    def test_director_model_and_runtime_come_from_exact_active_journal(self):
        thread, turn = str(uuid.uuid4()), str(uuid.uuid4())
        sessions = self.home / "sessions/2026/12/10"
        sessions.mkdir(parents=True)
        rows = [
            {"type": "session_meta", "payload": {"id": thread, "cli_version": "0.155.0"}},
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": turn}},
            {"type": "turn_context", "payload": {"turn_id": turn, "model": "gpt-6.2-sol"}},
        ]
        (sessions / f"rollout-{thread}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
        self.assertEqual(family.director_model(thread=thread, sessions=self.home / "sessions", env={}),
                         "gpt-6.2-sol")
        self.assertEqual(family.director_runtime(thread, home=self.home), "0.155.0")
        result = family.apply_cap({"action": "dispatch", "role": "default_executor"},
                                  thread=thread, home=self.home, env={}, catalog=catalog(),
                                  runtime_version="0.175.0")
        self.assertEqual(result["action"], "dispatch")
        self.assertEqual(result["catalog_runtime_version"], "0.175.0")
        with self.assertRaisesRegex(ValueError, "contradicts"):
            family.director_model("gpt-6-sol", thread, sessions=self.home / "sessions", env={})


if __name__ == "__main__":
    unittest.main()
