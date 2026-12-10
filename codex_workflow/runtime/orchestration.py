"""Deterministic worker routing and premium-package admission. Not a scheduler.
Local owner policy: small Luna; medium/complex Hydrogen advisory then Terra.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROLES = ("default_executor", "terra_executor", "senior_executor")
NATIVE_ROLES = ("default_executor", "explorer", "investigator", "tester", "archivist")
HYDROGEN_STATES = ("unknown", "ready", "unavailable", "cooldown", "failed")
HYDROGEN_INPUT_STATES = (*HYDROGEN_STATES, "ineligible")
SETTINGS_PATH = Path(__file__).resolve().parents[1] / "settings.json"


def hydrogen_setting(enabled=None):
    """Read or change the user-owned switch; never submit a model request."""
    try:
        settings = json.loads(SETTINGS_PATH.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        settings = {}
    if not isinstance(settings, dict) or type(settings.get("hydrogen_enabled", True)) is not bool:
        raise ValueError("settings.json hydrogen_enabled must be a boolean")
    if enabled is not None:
        settings["hydrogen_enabled"] = enabled
        SETTINGS_PATH.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return settings.get("hydrogen_enabled", True)

def normalize_hydrogen_scope(state, eligible):
    """Legacy ineligible means out-of-scope, not provider outage; fail closed."""
    if state == "ineligible":
        return "unknown", False
    if state not in HYDROGEN_STATES:
        raise ValueError("invalid Hydrogen provider state")
    return state, eligible

SCOPE_REASONS = ("secret_material_required", "external_processing_not_authorized",
                 "required_execution_outside_grant", "host_root_outside_grant", "native_only")
SCOPE_INPUT_REASONS = (*SCOPE_REASONS, "sensitive_data")
PROVIDER_RESULTS = ("cooldown", "busy", "region_blocked", "auth_required", "rate_limited",
                    "model_unavailable", "transport_error", "timeout", "provider_error",
                    "invalid_result", "scope_violation", "cancelled", "invalid_request",
                    "tool_denied", "tool_missing", "client_error", "uncertain_result", "insufficient", "disabled")

def hydrogen_gate(state, eligible, tried, scope_reason, result, evidence_ref):
    """No implicit scope refusal or invented provider outage on a premium route."""
    if result == "disabled":
        return "hydrogen_disabled_result_requires_settings_review"
    # Legacy broad confidentiality label is not a provider restriction.
    if not eligible:
        if scope_reason == "sensitive_data":
            return "hydrogen_confidentiality_alone_not_ineligible"
        if scope_reason not in SCOPE_REASONS:
            return "hydrogen_scope_review_required"
        return None
    if scope_reason:
        return "conflicting_hydrogen_scope"
    if result is None and state in ("unknown", "ready") and not tried:
        return None
    if result not in PROVIDER_RESULTS or not isinstance(evidence_ref, str) or not evidence_ref.strip():
        return "hydrogen_provider_evidence_required"
    if state == "cooldown" and result not in ("cooldown", "rate_limited"):
        return "hydrogen_provider_state_mismatch"
    return None

NON_REASONING_BLOCKERS = frozenset({"network", "toolchain", "permissions", "missing_input",
                                   "elapsed_time", "build", "external"})
INDEPENDENT_ROLES = frozenset({"tester", "archivist"})
AUDITED_LUNA_ROLES = frozenset({"explorer", "default_executor"})
PROGRESS_STATES = ("unknown", "progressing", "stalled")


def luna_checkpoint(*, native_role, luna_iterations=None, last_reviewed_iterations=0,
                    progress_state="unknown", attempts=0, reasoning_blocker=False):
    """Assess one existing Luna package, never infer failure from volume/time.
    Iterations are unique model response IDs, accumulated over the same package.
    Progress state must come from an actual acceptance-evidence review.
    """
    if native_role not in AUDITED_LUNA_ROLES:
        raise ValueError("role has no audited Luna checkpoint policy")
    if progress_state not in PROGRESS_STATES:
        raise ValueError("invalid progress state")
    if attempts < 0 or last_reviewed_iterations < 0:
        raise ValueError("negative checkpoint counter")
    if luna_iterations is None:
        return {"action": "review", "reason": "missing_luna_iteration_evidence"}
    if luna_iterations < 0 or last_reviewed_iterations > luna_iterations:
        raise ValueError("invalid or regressed iteration count")
    n = luna_iterations
    first, normal, repeat, interval = ((20, 30, 40, 20) if native_role == "explorer"
                                      else (25, 40, 50, 25))
    points = [first, normal, repeat]
    if native_role == "default_executor":
        points.append(30)  # early escalation requires two distinct failed repairs
    if n >= repeat:
        points.append(repeat + ((n - repeat) // interval) * interval)
    checkpoint = max((p for p in points if p <= n), default=0)
    due = checkpoint > last_reviewed_iterations
    meta = {"iterations": n, "checkpoint": checkpoint, "review_due": due,
            "first_review": first, "escalation_threshold": normal, "repeat_review": repeat}
    eligible = n >= normal or (native_role == "default_executor" and n >= 30 and attempts >= 2)
    if eligible and progress_state == "stalled" and reasoning_blocker and attempts >= 1:
        return {"action": "escalate", "reason": "audited_luna_stall", **meta}
    if due and progress_state == "unknown":
        return {"action": "review", "reason": "luna_checkpoint_due", **meta}
    if progress_state == "stalled" and n >= first:
        return {"action": "review" if due else "continue",
                "reason": "stall_requires_bounded_evidence_review" if due else "same_owner_revised_hypothesis",
                **meta}
    return {"action": "continue", "reason": "productive_luna" if progress_state == "progressing"
            else "luna_below_checkpoint_or_already_reviewed", **meta}



def admission(*, requested, route="heavy", substantive=True, exceptional=False,
              attempts=0, reasoning_blocker=False, blocker=None, terra_used=False,
              senior_used=False, premium_active=False, terra_unresolved=False,
              ownership_released=False, continuation=False,
              hydrogen_state="unknown", hydrogen_eligible=False, hydrogen_tried=False,
              complexity="low", native_role="default_executor",
              luna_iterations=None, last_reviewed_iterations=0, progress_state="unknown",
              existing_luna=False, hydrogen_ineligible_reason=None, hydrogen_result=None,
              hydrogen_evidence_ref=None, hydrogen_enabled=True):
    """Decide on a bounded premium package, without spawning or widening access."""
    hydrogen_state, hydrogen_eligible = normalize_hydrogen_scope(hydrogen_state, hydrogen_eligible)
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
        audited = native_role in AUDITED_LUNA_ROLES and (existing_luna or luna_iterations is not None or attempts > 0 or reasoning_blocker or progress_state != "unknown")
        if audited and not continuation:
            cp = luna_checkpoint(native_role=native_role, luna_iterations=luna_iterations,
                                 last_reviewed_iterations=last_reviewed_iterations,
                                 progress_state=progress_state, attempts=attempts,
                                 reasoning_blocker=reasoning_blocker)
            if cp["action"] != "escalate":
                return {"allowed": False, "reason": cp["reason"]}
            focused = True
        else:
            focused = reasoning_blocker and (attempts >= 2 or (attempts >= 1 and complexity in ("medium", "high")))
        medium_or_high = complexity in ("medium", "high")
        if not (focused or medium_or_high):
            return {"allowed": False, "reason": "insufficient_luna_evidence"}
        if hydrogen_enabled and not continuation:
            gate = hydrogen_gate(hydrogen_state, hydrogen_eligible, hydrogen_tried,
                                 hydrogen_ineligible_reason, hydrogen_result, hydrogen_evidence_ref)
            if gate:
                return {"allowed": False, "reason": gate}
            if hydrogen_state in ("ready", "unknown") and hydrogen_eligible and not hydrogen_tried and hydrogen_result is None:
                return {"allowed": False, "reason": "try_hydrogen_first"}
        return {"allowed": True, "reason": "focused_reasoning_repair" if focused else
                ("hydrogen_unavailable_or_scope_ineligible" if hydrogen_enabled else "hydrogen_disabled_by_user"),
                "admission_kind": "continuation" if continuation else ("luna_repair" if focused else "new_medium_high"),
                "hydrogen_disposition": (hydrogen_result if hydrogen_eligible else hydrogen_ineligible_reason)
                if hydrogen_enabled else "disabled_by_user"}
    if not exceptional and not (terra_unresolved and reasoning_blocker):
        return {"allowed": False, "reason": "not_exceptionally_difficult"}
    return {"allowed": True, "reason": "exceptional_reasoning_package"}


def next_worker(*, native_role="default_executor", complexity="medium",
                hydrogen_state="unknown", hydrogen_eligible=False,
                hydrogen_tried=False, no_progress_calls=0,
                no_progress_minutes=0, luna_iterations=None, last_reviewed_iterations=0,
                progress_state="unknown", hydrogen_home_pc=False, hydrogen_home_pc_write=False,
                existing_luna=False, hydrogen_ineligible_reason=None, hydrogen_result=None,
                hydrogen_evidence_ref=None, hydrogen_enabled=True, **evidence):
    """Choose one next action from verified, task-scoped observations.
    Unknown permits one actual eligible task, not a separate quota probe.
    Hydrogen is an advisory remote worker, not a local mutable owner.
    """
    hydrogen_state, hydrogen_eligible = normalize_hydrogen_scope(hydrogen_state, hydrogen_eligible)
    if native_role not in NATIVE_ROLES:
        raise ValueError("unknown native role")
    if hydrogen_enabled and hydrogen_home_pc_write and (not hydrogen_home_pc or native_role!="default_executor"):
        return {"action":"review","reason":"write_grant_requires_executor_and_home_pc_scope"}
    if complexity not in ("low", "medium", "high") or hydrogen_state not in HYDROGEN_STATES:
        raise ValueError("invalid complexity or provider state")
    if no_progress_calls < 0 or no_progress_minutes < 0:
        raise ValueError("negative progress counters")
    if evidence.get("blocker") in NON_REASONING_BLOCKERS:
        return {"action": "resolve_blocker", "reason": "ordinary_or_external_blocker"}
    attempts = evidence.get("attempts", 0)
    if attempts < 0:
        raise ValueError("negative attempts")
    reasoning = evidence.get("reasoning_blocker", False)
    heavy = evidence.get("route", "heavy") == "heavy" and evidence.get("substantive", True)
    audited = (heavy and native_role in AUDITED_LUNA_ROLES
               and not evidence.get("terra_unresolved", False)
               and not evidence.get("continuation", False)
               and (existing_luna or luna_iterations is not None or attempts > 0 or reasoning
                    or progress_state != "unknown" or no_progress_calls > 0 or no_progress_minutes > 0))
    checkpoint_args = dict(native_role=native_role, luna_iterations=luna_iterations,
                           last_reviewed_iterations=last_reviewed_iterations,
                           progress_state=progress_state)
    stuck = reasoning and (attempts >= 2 or (attempts >= 1 and complexity in ("medium", "high")))
    if audited:
        cp = luna_checkpoint(**checkpoint_args, attempts=attempts, reasoning_blocker=reasoning)
        if cp["action"] != "escalate":
            return {**cp, "provider": "openai", "role": native_role, "model": "Luna",
                    "same_owner": True}
        stuck = True
    elif (no_progress_calls >= 15 or no_progress_minutes >= 5 or attempts >= 2) and not stuck:
        return {"action": "review", "reason": "checkpoint_no_proven_reasoning_failure"}

    def luna(reason):
        return {"action": "dispatch", "provider": "openai", "role": native_role,
                "model": "Luna", "effort": "max" if native_role == "default_executor" else "xhigh",
                "reason": reason}

    if not heavy:
        return luna("preserve_non_heavy_route")
    if native_role in INDEPENDENT_ROLES:
        if stuck:
            return {"action": "review", "reason": "preserve_role_boundary",
                    "recommendation": "separate_bounded_hydrogen_or_terra_diagnosis_then_original_verifier"}
        return luna("independent_native_verifier")
    if complexity == "low" and not stuck:
        return luna("routine_small_package")

    if not evidence.get("ownership_released", False):
        return {"action": "review", "reason": "release_overlapping_ownership"}

    # Same defect cannot spend premium budgets again by renaming/restarting.
    if evidence.get("terra_unresolved", False):
        if not evidence.get("terra_used", False) or not reasoning:
            return {"action": "review", "reason": "missing_terra_attempt_evidence"}
        decision = admission(requested="senior_executor", complexity=complexity, **evidence)
        return {"action": "dispatch" if decision["allowed"] else "blocked",
                "provider": "openai", "role": "senior_executor",
                "model": "Sol", "effort": "high", **decision}
    if evidence.get("terra_used", False) and not evidence.get("continuation", False):
        return {"action": "blocked", "reason": "package_budget_consumed"}

    if hydrogen_enabled and not evidence.get("continuation", False):
        gate = hydrogen_gate(hydrogen_state, hydrogen_eligible, hydrogen_tried,
                             hydrogen_ineligible_reason, hydrogen_result, hydrogen_evidence_ref)
        if gate:
            return {"action": "review", "reason": gate}
    google_ready = (hydrogen_enabled and hydrogen_state in ("ready", "unknown") and hydrogen_eligible and
                    not hydrogen_tried and hydrogen_result is None and not evidence.get("continuation", False))
    if google_ready:
        return {"action": "dispatch", "provider": "antigravity_vps", "role": native_role,
                "model": "Hydrogen", "effort": "high" if stuck or complexity == "high" else "low",
                "scope": "home_pc_bounded_edits" if hydrogen_home_pc_write else ("home_pc_bounded_commands" if hydrogen_home_pc else "text_only_advisory"),
                "reason": "hydrogen_before_terra" if stuck else "hydrogen_first"}

    decision = admission(requested="terra_executor", complexity=complexity,
                         hydrogen_state=hydrogen_state, hydrogen_eligible=hydrogen_eligible,
                         hydrogen_tried=hydrogen_tried, existing_luna=existing_luna,
                         hydrogen_ineligible_reason=hydrogen_ineligible_reason,
                         hydrogen_result=hydrogen_result, hydrogen_evidence_ref=hydrogen_evidence_ref,
                         hydrogen_enabled=hydrogen_enabled,
                         **checkpoint_args, **evidence)
    return {"action": "dispatch" if decision["allowed"] else "blocked",
            "provider": "openai", "role": "terra_executor", "model": "Terra",
            "effort": "high", "original_role": native_role,
            "scope": "read_only" if native_role in ("explorer", "investigator") else "native_owned",
            **decision}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", choices=(*ROLES, "next"))
    parser.add_argument("--hydrogen", choices=("status", "enabled", "disabled"),
                        help="Read/change the user-owned Hydrogen switch; does not launch a model.")
    parser.add_argument("--main-model", help="Actual director model, not global config")
    parser.add_argument("--main-thread", help="Exact director thread UUID")
    parser.add_argument("--main-turn", help="Exact director turn UUID")
    parser.add_argument("--runtime-version", help="Exact current native runtime, independent of the historical session creation version")
    parser.add_argument("--codex-executable", help="Explicit official native executable for catalog metadata")
    parser.add_argument("--route", choices=("light", "medium", "heavy"), default="heavy")
    parser.add_argument("--leaf", action="store_true")
    parser.add_argument("--attempts", type=int, default=0)
    parser.add_argument("--blocker", choices=sorted(NON_REASONING_BLOCKERS))
    parser.add_argument("--native-role", choices=NATIVE_ROLES, default="default_executor")
    parser.add_argument("--complexity", choices=("low", "medium", "high"))
    parser.add_argument("--hydrogen-state", choices=HYDROGEN_INPUT_STATES, default="unknown",
                        help="Provider availability; compatibility alias ineligible means unknown + scope not eligible (never dispatch Hydrogen).")
    parser.add_argument("--hydrogen-home-pc", action="store_true", help="An explicitly reviewed Home PC command grant exists; only affects an eligible Hydrogen route.")
    parser.add_argument("--hydrogen-home-pc-write", action="store_true", help="Explicit exact-file write grant and exclusive Executor worktree; requires --hydrogen-home-pc.")
    parser.add_argument("--existing-luna", action="store_true", help="Same Luna Task ID/defect, including follow-ups")
    parser.add_argument("--parent-thread", help="Exact native parent UUID for journal evidence")
    parser.add_argument("--luna-worker-turn", action="append", default=[], help="Exact worker UUID:turn UUID; repeat for same package only")
    parser.add_argument("--hydrogen-ineligible-reason", choices=SCOPE_INPUT_REASONS, help="Concrete remaining scope restriction. Legacy sensitive_data triggers review, not fallback.")
    parser.add_argument("--hydrogen-result", choices=PROVIDER_RESULTS, help="Observed fallback result, not a guessed outage")
    parser.add_argument("--hydrogen-evidence-ref", help="Exact actual result/capability evidence reference; no sensitive text")
    parser.add_argument("--hydrogen-task-key", help="Unique non-sensitive Task ID/defect key")
    parser.add_argument("--hydrogen-receipt", help="Local MCP receipt UUID for that task key")
    parser.add_argument("--no-progress-calls", type=int, default=0)
    parser.add_argument("--no-progress-minutes", type=float, default=0)
    parser.add_argument("--luna-iterations", type=int, help="Verified cumulative unique model responses for the same Luna package")
    parser.add_argument("--last-reviewed-iterations", type=int, default=0)
    parser.add_argument("--progress-state", choices=PROGRESS_STATES, default="unknown")
    for flag in ("exceptional", "reasoning-blocker", "terra-used", "senior-used",
                 "premium-active", "terra-unresolved", "ownership-released", "continuation",
                 "hydrogen-eligible", "hydrogen-tried"):
        parser.add_argument("--"+flag, action="store_true")
    values = vars(parser.parse_args())
    switch = values.pop("hydrogen")
    if switch and values["request"]:
        parser.error("--hydrogen cannot be combined with --request")
    if not switch and not values["request"]:
        parser.error("--request is required unless --hydrogen is used")
    try:
        enabled = hydrogen_setting(None if switch in (None, "status") else switch == "enabled")
    except (ValueError, OSError) as error:
        print(json.dumps({"action": "review", "allowed": False, "reason": "workflow_settings_invalid",
                          "detail": str(error)[:200]}))
        return 2
    if switch:
        print(json.dumps({"hydrogen_enabled": enabled, "settings_path": str(SETTINGS_PATH)}))
        return 0
    values["hydrogen_enabled"] = enabled
    values["requested"] = values.pop("request")
    from model_family import apply_cap
    main_model = values.pop("main_model")
    main_thread = values.pop("main_thread")
    main_turn = values.pop("main_turn")
    runtime_version = values.pop("runtime_version")
    executable = values.pop("codex_executable")
    parent = values.pop("parent_thread")
    specs = values.pop("luna_worker_turn")
    task_key = values.pop("hydrogen_task_key")
    receipt_id = values.pop("hydrogen_receipt")
    iteration_evidence = None
    if specs or receipt_id:
        from routing_evidence import count_luna, load_receipt
        try:
            if specs:
                if not parent or values["luna_iterations"] is not None:
                    raise ValueError("use parent + worker:turn IDs instead of manual count")
                iteration_evidence = count_luna(parent, values["native_role"], specs)
                values["luna_iterations"] = iteration_evidence["iterations"]
                values["existing_luna"] = True
            if receipt_id:
                receipt = load_receipt(task_key, receipt_id)
                observed = receipt["status"]
                # A successful provider response is not a failure. The parent
                # may attest inadequate evidence with a distinct review ref.
                if observed == "ok":
                    if values["hydrogen_result"] != "insufficient" or not values["hydrogen_evidence_ref"]:
                        raise ValueError("successful receipt is not fallback evidence")
                elif observed not in PROVIDER_RESULTS or (values["hydrogen_result"] and values["hydrogen_result"] != observed):
                    raise ValueError("receipt result mismatch")
                else:
                    values["hydrogen_result"] = observed
                    values["hydrogen_evidence_ref"] = "receipt:" + receipt_id
                values["hydrogen_tried"] = True
        except (ValueError, OSError, TypeError, KeyError) as e:
            print(json.dumps({"action":"review","allowed":False,"reason":"invalid_routing_evidence","detail":str(e)[:200]}))
            return 2
    if parent and not specs:
        parser.error("--parent-thread requires exact --luna-worker-turn")
    if task_key and not receipt_id:
        parser.error("--hydrogen-task-key requires --hydrogen-receipt on a routing decision")
    values["complexity"] = values["complexity"] or ("medium" if values["requested"] == "next" else "low")
    values["substantive"] = not values.pop("leaf")
    if min(values["attempts"], values["no_progress_calls"], values["no_progress_minutes"], values["last_reviewed_iterations"]) < 0:
        parser.error("counters cannot be negative")
    if values["luna_iterations"] is not None and values["luna_iterations"] < values["last_reviewed_iterations"]:
        parser.error("iteration counter negative or regressed")
    if values["requested"] == "next":
        values.pop("requested")
        decision = apply_cap(next_worker(**values), main_model, thread=main_thread, turn=main_turn,
                             runtime_version=runtime_version, executable=executable)
        if iteration_evidence is not None: decision["iteration_evidence"] = iteration_evidence
        print(json.dumps(decision))
        return 2 if decision["action"] == "blocked" or decision.get("reason") == "model_family_evidence_required" else 0
    for key in ("no_progress_calls", "no_progress_minutes", "hydrogen_home_pc", "hydrogen_home_pc_write"):
        values.pop(key)
    decision = admission(**values)
    if decision.get("allowed"):
        decision = apply_cap({**decision, "role": values["requested"]}, main_model, thread=main_thread, turn=main_turn,
                             runtime_version=runtime_version, executable=executable)
    if iteration_evidence is not None: decision["iteration_evidence"] = iteration_evidence
    print(json.dumps(decision))
    return 0 if decision["allowed"] else 2


if __name__ == "__main__":
    sys.exit(main())
