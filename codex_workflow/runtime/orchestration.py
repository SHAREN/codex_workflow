"""Conservative, deterministic premium-package admission. Not a scheduler."""
from __future__ import annotations

import argparse
import json
import sys

ROLES = ("default_executor", "terra_executor", "senior_executor")
NON_REASONING_BLOCKERS = frozenset({"network", "toolchain", "permissions", "missing_input",
                                   "elapsed_time", "build", "external"})


def admission(*, requested, route="heavy", substantive=True, exceptional=False,
              attempts=0, reasoning_blocker=False, blocker=None, terra_used=False,
              senior_used=False, premium_active=False, terra_unresolved=False,
              ownership_released=False, continuation=False):
    """Decide on a new bounded package; counts come from the main's task queue.

    This does not spawn workers or verify the truth of the caller's evidence.
    An allowed continuation never grants an additional premium package.
    """
    if requested not in ROLES:
        return {"allowed": False, "reason": "unknown_role"}
    if requested == "default_executor":
        return {"allowed": True, "reason": "ordinary_owner"}
    if route != "heavy" or not substantive:
        return {"allowed": False, "reason": "heavy_deployment_only"}
    if premium_active:
        return {"allowed": False, "reason": "premium_turn_active"}
    if not ownership_released:
        return {"allowed": False, "reason": "overlapping_ownership_not_released"}
    if blocker in NON_REASONING_BLOCKERS:
        return {"allowed": False, "reason": "ordinary_or_external_blocker"}
    used = terra_used if requested == "terra_executor" else senior_used
    if used and not continuation:
        return {"allowed": False, "reason": "package_budget_consumed"}
    if continuation and not used:
        return {"allowed": False, "reason": "unknown_continuation"}
    if requested == "terra_executor":
        if attempts < 2 or not reasoning_blocker:
            return {"allowed": False, "reason": "insufficient_luna_evidence"}
        return {"allowed": True, "reason": "focused_reasoning_repair"}
    if not exceptional and not (terra_unresolved and reasoning_blocker):
        return {"allowed": False, "reason": "not_exceptionally_difficult"}
    return {"allowed": True, "reason": "exceptional_reasoning_package"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", choices=ROLES, required=True)
    parser.add_argument("--route", choices=("light", "medium", "heavy"), default="heavy")
    parser.add_argument("--leaf", action="store_true")
    parser.add_argument("--attempts", type=int, default=0)
    parser.add_argument("--blocker", choices=sorted(NON_REASONING_BLOCKERS))
    for flag in ("exceptional", "reasoning-blocker", "terra-used", "senior-used",
                 "premium-active", "terra-unresolved", "ownership-released", "continuation"):
        parser.add_argument("--"+flag, action="store_true")
    values = vars(parser.parse_args())
    values["requested"] = values.pop("request")
    values["substantive"] = not values.pop("leaf")
    if values["attempts"] < 0:
        parser.error("attempts cannot be negative")
    decision = admission(**values)
    print(json.dumps(decision))
    return 0 if decision["allowed"] else 2


if __name__ == "__main__":
    sys.exit(main())
