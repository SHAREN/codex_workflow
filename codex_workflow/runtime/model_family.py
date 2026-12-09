"""Native GPT nearest-generation selection. Local Codex Workflow policy, not a model launcher."""
from __future__ import annotations
import argparse
import json
import os
import re
import sys
import tomllib
from pathlib import Path

GPT = re.compile(r"gpt-(\d+)(?:\.(\d+))?-(?:sol|terra|luna|astra|chat-thinking)\Z")
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z", re.I)
NATIVE = ("default_executor", "explorer", "investigator", "tester", "archivist",
          "terra_executor", "senior_executor")
HOME = Path(__file__).resolve().parents[2]
MAX_LINE = 16 * 1024 * 1024
MAX_JOURNAL = 128 * 1024 * 1024
TAIL = 16 * 1024 * 1024
VARIANTS = {
    "senior_executor_gpt60": ("senior_executor", "gpt-6-sol"),
    "senior_executor_gpt61": ("senior_executor", "gpt-6.1-sol"),
}


def generation(model):
    m = GPT.fullmatch(model) if isinstance(model, str) else None
    if not m:
        raise ValueError("unsupported or unknown GPT model identity")
    return int(m[1]), int(m[2] or 0)


def canonical_role(agent_type):
    return VARIANTS.get(agent_type, (agent_type, None))[0]


def journal_model(thread, turn=None, sessions=None):
    """Read the exact director's journal; automatic mode requires an active turn."""
    if not UUID.fullmatch(thread or "") or (turn and not UUID.fullmatch(turn)):
        raise ValueError("exact director thread/turn UUID required")
    sessions = Path(sessions or HOME / "sessions")
    matches = list(sessions.glob(f"????/??/??/*{thread}.jsonl"))
    if len(matches) != 1:
        raise ValueError("missing or ambiguous director journal")
    p = matches[0]
    size = p.stat().st_size
    if p.is_symlink() or not p.resolve().is_relative_to(sessions.resolve()):
        raise ValueError("unsafe director journal")
    models = {}
    active = None
    with p.open("rb") as f:
        first = f.readline(MAX_LINE + 1)
        if len(first) > MAX_LINE:
            raise ValueError("oversized director metadata")
        m = json.loads(first)
        q = m.get("payload", {})
        src = q.get("source")
        if (m.get("type") != "session_meta" or q.get("id") != thread
                or q.get("parent_thread_id") or q.get("agent_role")
                or (isinstance(src, dict) and src.get("subagent"))):
            raise ValueError("journal is not the selected director")
        if turn:
            if size > MAX_JOURNAL:
                raise ValueError("director journal exceeds exact evidence limit")
        elif size > TAIL:
            f.seek(size - TAIL)
            f.readline(MAX_LINE + 1)
        while f.tell() < size:
            raw = f.readline(min(MAX_LINE + 1, size - f.tell()))
            if len(raw) > MAX_LINE:
                raise ValueError("oversized journal record")
            if not raw.endswith(b"\n"):
                break
            rec = json.loads(raw)
            q = rec.get("payload", {})
            t = q.get("turn_id")
            if rec.get("type") == "turn_context" and t:
                models.setdefault(t, set()).add(q.get("model"))
            if rec.get("type") == "event_msg":
                if q.get("type") == "task_started":
                    active = t
                elif q.get("type") in ("task_complete", "turn_aborted") and active == t:
                    active = None
    found = models.get(turn or active, set())
    if len(found) != 1:
        raise ValueError("missing or conflicting director turn model evidence")
    model = found.pop()
    generation(model)
    return model


def director_model(explicit=None, thread=None, turn=None, *, env=None, sessions=None):
    """Prefer exact journal evidence; explicit actual model is a fallback, not config default."""
    env = os.environ if env is None else env
    if thread or turn:
        observed = journal_model(thread, turn, sessions)
        if explicit and explicit != observed:
            raise ValueError("director model contradicts exact turn journal")
        return observed
    thread = env.get("CODEX_THREAD_ID")
    if thread:
        try:
            observed = journal_model(thread, env.get("CODEX_TURN_ID"), sessions)
        except (ValueError, OSError, TypeError, KeyError):
            if not explicit:
                raise
        else:
            if explicit and explicit != observed:
                raise ValueError("director model contradicts current thread journal")
            return observed
    if explicit:
        generation(explicit)
        return explicit
    raise ValueError("actual director model required; do not infer from global config")


def resolve(role, main_model, *, home=None):
    if role not in NATIVE:
        raise ValueError("unknown native Workflow role")
    home = Path(home or HOME)
    target = generation(main_model)
    if target[0] != 6:
        raise ValueError("no installed Workflow profiles for this GPT major generation")
    catalog = json.loads((home / "models_cache.json").read_text(encoding="utf-8-sig"))
    rows = {x.get("slug"): x for x in catalog["models"]}
    if main_model not in rows:
        raise ValueError("director model not present in local catalog")
    if role == "terra_executor":
        candidates = [("terra_executor", "gpt-6.1-terra", "high")]
    elif role == "senior_executor":
        candidates = [("senior_executor", "gpt-6.2-sol", "high"),
                      ("senior_executor_gpt61", "gpt-6.1-sol", "high"),
                      ("senior_executor_gpt60", "gpt-6-sol", "high")]
    else:
        candidates = [(role, "gpt-6-luna", "max" if role == "default_executor" else "xhigh")]
    # Exact generation first; otherwise nearest generation in the SAME model tier.
    # On a tie prefer the older generation. Never substitute Sol for Terra or Luna.
    candidates.sort(key=lambda c: (abs(generation(c[1])[1] - target[1]),
                                   generation(c[1]) > target))
    for agent_type, model, effort in candidates:
        if generation(model)[0] != target[0] or model not in rows:
            continue
        levels = {x.get("effort") for x in rows[model].get("supported_reasoning_levels", [])}
        if effort not in levels:
            continue
        path = home / "agents" / (agent_type + ".toml")
        if not path.is_file():
            raise ValueError("selected named role profile is missing: " + agent_type)
        profile = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        if (profile.get("name") != agent_type or profile.get("model") != model
                or profile.get("model_reasoning_effort") != effort):
            raise ValueError("selected named role profile does not match expected model/effort")
        selected = generation(model)
        fallback = "nearest_available_same_tier" if selected != target else None
        return {"main_model": main_model, "target_generation": f"{target[0]}.{target[1]}",
                "selected_generation": f"{selected[0]}.{selected[1]}",
                "canonical_role": role, "agent_type": agent_type, "model_id": model,
                "model_effort": effort, "model_family_fallback": fallback,
                "spawn_args": {"agent_type": agent_type}}
    raise ValueError("no verified installed model profile in the required model tier")


def apply_cap(decision, main_model=None, *, thread=None, turn=None, home=None, env=None):
    if decision.get("provider") == "antigravity_vps":
        return decision
    role = decision.get("role") or decision.get("canonical_role")
    if not role or (decision.get("action") != "dispatch" and not decision.get("allowed")):
        return decision
    try:
        main_model = director_model(main_model, thread, turn, env=env)
        return {**decision, **resolve(role, main_model, home=home)}
    except (ValueError, OSError, KeyError, TypeError) as e:
        return {**decision, "action": "review", "allowed": False,
                "reason": "model_family_evidence_required", "detail": str(e)[:200]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role", required=True, choices=NATIVE)
    p.add_argument("--main-model")
    p.add_argument("--main-thread")
    p.add_argument("--main-turn")
    a = p.parse_args()
    try:
        model = director_model(a.main_model, a.main_thread, a.main_turn)
        print(json.dumps(resolve(a.role, model)))
        return 0
    except (ValueError, OSError, KeyError, TypeError) as e:
        print(json.dumps({"action": "review", "allowed": False,
                          "reason": "model_family_evidence_required", "detail": str(e)[:200]}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
