"""Offline tests for conservative premium-package admission."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codex_workflow"))
from runtime.orchestration import admission

class AdmissionTests(unittest.TestCase):
    def terra(self, **kw):
        return admission(**dict({"requested":"terra_executor", "attempts":2,
                                  "reasoning_blocker":True, "ownership_released":True}, **kw))
    def senior(self, **kw):
        return admission(**dict({"requested":"senior_executor", "exceptional":True,
                                  "ownership_released":True}, **kw))
    def test_normal_luna(self):
        self.assertTrue(admission(requested="default_executor")["allowed"])
    def test_focused_terra(self):
        self.assertTrue(self.terra()["allowed"])
        self.assertFalse(self.terra(attempts=1)["allowed"])
        self.assertFalse(self.terra(reasoning_blocker=False)["allowed"])
    def test_ordinary_blockers(self):
        for blocker in ("network","toolchain","permissions","missing_input","elapsed_time","build","external"):
            self.assertFalse(self.terra(blocker=blocker)["allowed"])
            self.assertFalse(self.senior(blocker=blocker)["allowed"])
    def test_budget_and_ownership(self):
        for key in ("premium_active","terra_used"):
            self.assertFalse(self.terra(**{key:True})["allowed"])
        self.assertFalse(self.terra(ownership_released=False)["allowed"])
        self.assertFalse(self.senior(senior_used=True)["allowed"])
        self.assertFalse(self.senior(premium_active=True)["allowed"])
    def test_heavy_only(self):
        self.assertFalse(self.terra(route="medium")["allowed"])
        self.assertFalse(self.senior(substantive=False)["allowed"])
    def test_senior_exception(self):
        self.assertTrue(self.senior()["allowed"])
        self.assertFalse(self.senior(exceptional=False)["allowed"])
        self.assertTrue(self.senior(exceptional=False, terra_unresolved=True, reasoning_blocker=True)["allowed"])
    def test_continuation_does_not_grant_new_package(self):
        self.assertFalse(self.terra(continuation=True)["allowed"])
        self.assertTrue(self.terra(continuation=True, terra_used=True)["allowed"])
        self.assertFalse(self.terra(continuation=True, terra_used=True, premium_active=True)["allowed"])

if __name__ == "__main__":
    unittest.main()
