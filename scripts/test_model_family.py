"""Offline tests for exact and nearest-generation native profiles."""
from __future__ import annotations

import json
import sys
import tempfile
import tomllib
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "codex_workflow" / "runtime"
sys.path.insert(0, str(RUNTIME))
import model_family as family


class ModelFamilyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        (self.home / "agents").mkdir()
        self.models = {
            "gpt-6-sol": {"high"},
            "gpt-6.1-sol": {"high"},
            "gpt-6.2-sol": {"high"},
            "gpt-6.1-terra": {"high"},
            "gpt-6-luna": {"max", "xhigh"},
            "gpt-6.1-luna": {"max", "xhigh"},
            "gpt-6.2-luna": {"max", "xhigh"},
        }
        self.write_catalog()
        self.write_profile("senior_executor", "gpt-6.2-sol", "high")
        self.write_profile("senior_executor_gpt61", "gpt-6.1-sol", "high")
        self.write_profile("senior_executor_gpt60", "gpt-6-sol", "high")
        self.write_profile("terra_executor", "gpt-6.1-terra", "high")

    def write_catalog(self) -> None:
        catalog = {
            "models": [
                {"slug": slug, "supported_reasoning_levels": [{"effort": x} for x in efforts]}
                for slug, efforts in self.models.items()
            ]
        }
        (self.home / "models_cache.json").write_text(json.dumps(catalog), encoding="utf-8")

    def write_profile(self, name: str, model: str, effort: str) -> None:
        text = (
            f'name = "{name}"\n'
            f'model = "{model}"\n'
            f'model_reasoning_effort = "{effort}"\n'
            'sandbox_mode = "workspace-write"\n'
        )
        (self.home / "agents" / f"{name}.toml").write_text(text, encoding="utf-8")

    def test_exact_senior_profile_is_selected(self) -> None:
        for director, agent_type, model in (
            ("gpt-6.2-sol", "senior_executor", "gpt-6.2-sol"),
            ("gpt-6.1-sol", "senior_executor_gpt61", "gpt-6.1-sol"),
            ("gpt-6-sol", "senior_executor_gpt60", "gpt-6-sol"),
        ):
            with self.subTest(director=director):
                result = family.resolve("senior_executor", director, home=self.home)
                self.assertEqual((result["agent_type"], result["model_id"]), (agent_type, model))
                self.assertEqual(result["spawn_args"], {"agent_type": agent_type})

    def test_nearest_tie_prefers_older_same_tier_profile(self) -> None:
        self.models.pop("gpt-6.1-sol")
        (self.home / "agents" / "senior_executor_gpt61.toml").unlink()
        self.write_catalog()
        result = family.resolve("senior_executor", "gpt-6.1-luna", home=self.home)
        self.assertEqual(result["agent_type"], "senior_executor_gpt60")
        self.assertEqual(result["model_id"], "gpt-6-sol")
        self.assertEqual(result["model_family_fallback"], "nearest_available_same_tier")

    def test_terra_stays_in_terra_tier(self) -> None:
        result = family.resolve("terra_executor", "gpt-6.2-sol", home=self.home)
        self.assertEqual((result["agent_type"], result["model_id"]),
                         ("terra_executor", "gpt-6.1-terra"))

    def test_candidate_profiles_match_role_catalog(self) -> None:
        profiles = ROOT / "codex_workflow" / "agents"
        expected = {
            "senior_executor": ("gpt-6.2-sol", "high"),
            "senior_executor_gpt61": ("gpt-6.1-sol", "high"),
            "senior_executor_gpt60": ("gpt-6-sol", "high"),
            "terra_executor": ("gpt-6.1-terra", "high"),
        }
        parsed = {
            name: tomllib.loads((profiles / f"{name}.toml").read_text(encoding="utf-8"))
            for name in expected
        }
        for name, (model, effort) in expected.items():
            with self.subTest(profile=name):
                self.assertEqual(parsed[name]["name"], name)
                self.assertEqual(parsed[name]["model"], model)
                self.assertEqual(parsed[name]["model_reasoning_effort"], effort)
        canonical = parsed["senior_executor"]
        for alias in ("senior_executor_gpt60", "senior_executor_gpt61"):
            self.assertEqual(parsed[alias]["sandbox_mode"], canonical["sandbox_mode"])
            self.assertIn("generation-matched alias", parsed[alias]["developer_instructions"])
            self.assertIn("You are `senior_executor`", parsed[alias]["developer_instructions"])
        self.assertIn("There is no Luna prerequisite", parsed["terra_executor"]["developer_instructions"])

    def test_aliases_keep_canonical_role(self) -> None:
        self.assertEqual(family.canonical_role("senior_executor_gpt60"), "senior_executor")
        self.assertEqual(family.canonical_role("senior_executor_gpt61"), "senior_executor")
        self.assertEqual(family.generation("gpt-6-luna"), (6, 0))

    def test_missing_profile_fails_closed(self) -> None:
        (self.home / "agents" / "senior_executor_gpt61.toml").unlink()
        with self.assertRaisesRegex(ValueError, "profile is missing"):
            family.resolve("senior_executor", "gpt-6.1-sol", home=self.home)

    def test_apply_cap_returns_exact_spawn_profile(self) -> None:
        decision = {"action": "dispatch", "provider": "openai", "role": "senior_executor"}
        result = family.apply_cap(decision, "gpt-6-sol", home=self.home, env={})
        self.assertEqual(result["agent_type"], "senior_executor_gpt60")
        self.assertEqual(result["model_effort"], "high")

    def test_director_model_comes_from_exact_active_journal(self) -> None:
        thread, turn = str(uuid.uuid4()), str(uuid.uuid4())
        sessions = self.home / "sessions" / "2026" / "12" / "09"
        sessions.mkdir(parents=True)
        journal = sessions / f"rollout-{thread}.jsonl"
        rows = [
            {"type": "session_meta", "payload": {"id": thread}},
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": turn}},
            {"type": "turn_context", "payload": {"turn_id": turn, "model": "gpt-6.2-sol"}},
        ]
        journal.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        self.assertEqual(family.director_model(thread=thread, sessions=self.home / "sessions", env={}),
                         "gpt-6.2-sol")
        with self.assertRaisesRegex(ValueError, "contradicts"):
            family.director_model("gpt-6-sol", thread, sessions=self.home / "sessions", env={})


if __name__ == "__main__":
    unittest.main(verbosity=2)
