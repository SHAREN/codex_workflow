"""Run with python -B scripts/benchmark_workflow_test.py. No session data needed."""

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import benchmark_workflow as bench
from benchmark_workflow_synthetic import ROOT, benchmark, reporter


def sample(phase="before"):
    day = 1 if phase == "before" else 2
    agents = [
        {"agent": role, "sessions": 1, "own_input_tokens": count, "own_cached_input_tokens": 5,
         "own_output_tokens": 2, "own_usage_records": 1, "possible_inherited_token_events": 0,
         "ambiguous_token_repeats": 0, "counter_resets": 0, "raw_input_tokens": count + 100}
        for role, count in (("main agent", 50), ("tester", 40), ("executor", 30), ("archivist", 20))
    ]
    match = {k: "fixture-" + k for k in bench.MATCH}
    match["checks"] = {"valid": True, "reject-invalid": True}
    match["roles"] = {a["agent"]: {"model": "fixture", "effort": "low"} for a in agents}
    return {
        "schema_version": 1, "agents": agents, "root_session_id": "private-id", "warnings": [],
        "totals": {"own_" + k: sum(a["own_" + k] for a in agents) for k in bench.FIELDS},
        "window": {"duration_seconds": 5, "start": f"2026-01-0{day}T00:00:00Z",
                   "cutoff": f"2026-01-0{day}T00:00:06Z"},
        "benchmark": {"phase": phase, "revision": bench.BEFORE if day == 1 else bench.AFTER,
                      "match": match, "wall_seconds": 10 - day},
    }


class WorkflowBenchmarkTest(unittest.TestCase):
    def test_compare_cli_uses_own_counts_includes_archivist_and_hides_labels(self):
        before, after = sample(), sample("after")
        after["agents"][2]["own_input_tokens"] -= 10
        after["totals"]["own_input_tokens"] -= 10
        with tempfile.TemporaryDirectory() as temp:
            files = [Path(temp) / name for name in ("before.json", "after.json")]
            for filename, data in zip(files, (before, after)):
                filename.write_text(json.dumps(data), encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(bench.main(["compare", *map(str, files)]), 0)
        self.assertNotIn("private-id", output.getvalue())
        self.assertNotIn("fixture-", output.getvalue())
        result = json.loads(output.getvalue())
        rows = result["before"]["scopes"]
        self.assertEqual([rows[k]["net_input_tokens"] for k in bench.SCOPES], [45, 60, 15])
        self.assertEqual(rows["total"]["input_tokens"], 140)
        self.assertEqual(rows["total"]["cached_input_tokens"], 20)
        self.assertEqual(result["after_minus_before"]["wall_seconds"], -1)
        self.assertEqual(result["after_minus_before"]["scopes"]["total"]["net_input_tokens"], -10)

    def test_rollout_is_diagnostic_only(self):
        p = sample()
        p["warnings"] = ["private-warning"]
        del p["benchmark"]
        self.assertNotIn("private", json.dumps(bench.summarize(p)))
        with self.assertRaisesRegex(ValueError, "phase"):
            bench.compare(p, sample("after"))

    def test_mismatched_workload_or_role_settings_are_not_comparable(self):
        for key in (*bench.MATCH, "model", "effort", "checks"):
            with self.subTest(key=key):
                after = sample("after")
                match = after["benchmark"]["match"]
                if key in ("model", "effort"):
                    match["roles"]["tester"][key] = "changed"
                elif key == "checks":
                    match[key] = {"other": True}
                else:
                    match[key] = "changed"
                with self.assertRaisesRegex(ValueError, "do not match"):
                    bench.compare(sample(), after)

    def test_reject_partial_or_untrustworthy_pairs(self):
        for key in ("warning", "cached", "sum", "unaccepted", "wall", "overlap", "replay",
                    "rollout", "archivist", "revision"):
            with self.subTest(key=key):
                p = sample("after")
                meta = p["benchmark"]
                if key == "warning":
                    p["warnings"].append("ambiguous")
                if key == "cached":
                    p["agents"][0]["own_cached_input_tokens"] = 100
                if key == "sum":
                    p["totals"]["own_input_tokens"] += 1
                if key == "unaccepted":
                    meta["match"]["checks"]["valid"] = False
                if key == "wall":
                    meta["wall_seconds"] = 1
                if key == "overlap":
                    p["window"] = sample()["window"]
                if key == "replay":
                    p["agents"][1]["possible_inherited_token_events"] = 1
                if key == "rollout":
                    meta["phase"] = "during"
                if key == "archivist":
                    p["agents"][-1]["own_usage_records"] = 0
                    p["totals"]["own_usage_records"] -= 1
                if key == "revision":
                    meta["revision"] = bench.BEFORE
                with self.assertRaises(ValueError):
                    bench.compare(sample(), p)

    def test_require_trusted_distinct_pins_and_positive_repetitions(self):
        for args in (("HEAD", bench.AFTER, 1), (bench.BEFORE, bench.BEFORE, 1),
                     (bench.BEFORE, bench.AFTER, 0)):
            with self.assertRaises(ValueError):
                benchmark(*args)

    def test_synthetic_replay_control_through_package_reporter(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as temp:
            result = reporter(Path(temp) / "generated", ROOT / "codex_workflow")
        self.assertEqual(result["profile_own_input"], 150)


if __name__ == "__main__":
    unittest.main()
