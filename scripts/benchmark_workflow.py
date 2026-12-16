"""Compare approved aggregate profiles or benchmark trusted local Git revisions."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import re
import sys

BEFORE = "224d5e0de797c6b0c85adc9778e87e6427eb66a6"  # PR #15 first parent
AFTER = "b1dfae27ec1c290817f5f249f128039c136cec34"  # PR #22 merge
SCOPES = ("director", "workers", "archivist")
FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "usage_records")
MATCH = ("task", "prompt", "tools", "platform", "provider", "route", "reporter")


def require(ok: object, reason: str) -> None:
    if not ok:
        raise ValueError(reason)


def number(n: object) -> bool:
    return type(n) in (float, int) and math.isfinite(n) and n > 0


def summarize(profile: dict) -> dict:
    """Whitelist output fields. Never emit profile identifiers, warnings or labels."""
    require(profile.get("schema_version") == 1 and isinstance(profile.get("agents"), list)
            and profile["agents"],
            "expected an aggregate profile, not a legacy table or session")
    duration = profile["window"]["duration_seconds"]
    require(number(duration) and isinstance(profile["warnings"], list), "invalid observation")
    groups = {name: dict.fromkeys((*FIELDS, "sessions"), 0) for name in (*SCOPES, "total")}
    seen = set()
    for row in profile["agents"]:
        role = row["agent"]
        require(isinstance(role, str) and role.strip() and role not in seen, "invalid role")
        seen.add(role)
        name = {"main agent": "director", "archivist": "archivist"}.get(role, "workers")
        values = {key: row["own_" + key] for key in FIELDS}
        values["sessions"] = row["sessions"]
        require(all(type(v) is int and v >= 0 for v in values.values()) and values["sessions"]
                and values["cached_input_tokens"] <= values["input_tokens"],
                "inconsistent token counts")
        for key, value in values.items():
            groups[name][key] += value
            groups["total"][key] += value
    require(all(groups["total"][key] == profile["totals"]["own_" + key] for key in FIELDS),
            "role totals disagree with the profile")
    for group in groups.values():
        group["net_input_tokens"] = group["input_tokens"] - group["cached_input_tokens"]
    return {"observed_seconds": duration, "warning_count": len(profile["warnings"]),
            "scopes": groups}


def validate_case(profile: dict, phase: str) -> tuple[dict, datetime, datetime]:
    summary = summarize(profile)
    meta = profile.get("benchmark", {})
    require(meta.get("phase") == phase and re.fullmatch("[0-9a-f]{40}", meta.get("revision", "")),
            "missing or wrong phase/revision; rollout observations are not a pair")
    require(not summary["warning_count"] and summary["scopes"]["director"]["sessions"] == 1 and all(
        summary["scopes"][scope]["usage_records"] > 0 for scope in SCOPES
    ), "warnings or missing director, worker or archivist usage")
    match = meta["match"]
    roles = match["roles"]
    require(set(roles) == {a["agent"] for a in profile["agents"]}, "missing role settings")
    labels = [match[k] for k in MATCH]
    for agent in profile["agents"]:
        require(agent["agent"] != "unclassified", "unclassified role")
        role = roles[agent["agent"]]
        labels.extend([role["model"], role["effort"]])
        require(not any(agent[k] for k in (
            "possible_inherited_token_events", "ambiguous_token_repeats", "counter_resets"
        )), "ambiguous usage or reset")
    require(all(isinstance(s, str) and s.strip().lower() not in ("", "unknown", "n/a")
                for s in labels), "incomplete match metadata")
    require(isinstance(match["checks"], dict) and match["checks"]
            and all(name.strip() and passed is True for name, passed in match["checks"].items()),
            "missing or failed acceptance checks")
    window = profile["window"]
    try:
        start, cutoff = (datetime.fromisoformat(window[key]) for key in ("start", "cutoff"))
    except ValueError:
        raise ValueError("invalid profile timestamps") from None
    wall = meta["wall_seconds"]
    require(start.tzinfo and cutoff.tzinfo and start < cutoff and number(wall)
            and summary["observed_seconds"] <= (cutoff - start).total_seconds() + 0.001
            and wall + 0.001 >= (cutoff - start).total_seconds(), "invalid timing evidence")
    return dict(summary, wall_seconds=wall, revision=meta["revision"]), start, cutoff


def compare(first: dict, second: dict) -> dict:
    before, _, end = validate_case(first, "before")
    after, start, _ = validate_case(second, "after")
    require(before["revision"] != after["revision"] and end <= start, "not distinct ordered runs")
    require(first["benchmark"]["match"] == second["benchmark"]["match"],
            "task, settings or acceptance do not match")
    delta = {
        role: {k: after["scopes"][role][k] - v for k, v in row.items()}
        for role, row in before["scopes"].items()
    }
    return {"kind": "operator-labeled aggregate pair; not billing or quota",
            "before": before, "after": after, "after_minus_before": {
                "wall_seconds": round(after["wall_seconds"] - before["wall_seconds"], 3),
                "scopes": delta}}


def read_profile(path: Path) -> dict:
    require(path.suffix.lower() == ".json", "only explicit aggregate JSON files are accepted")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    commands.add_parser("profile", help="describe a single observation").add_argument("file", type=Path)
    pair = commands.add_parser("compare", help="compare two privately labeled profiles")
    pair.add_argument("before", type=Path)
    pair.add_argument("after", type=Path)
    demo = commands.add_parser("synthetic", help="execute trusted local revisions on generated fixtures")
    demo.add_argument("--before", default=BEFORE)
    demo.add_argument("--after", default=AFTER)
    demo.add_argument("--runs", default=3, type=int)
    args = parser.parse_args(argv)
    try:
        if args.mode == "profile":
            result = {"kind": "single observation; not a comparison or quota",
                      **summarize(read_profile(args.file))}
        elif args.mode == "compare":
            result = compare(read_profile(args.before), read_profile(args.after))
        else:
            from benchmark_workflow_synthetic import benchmark
            result = benchmark(args.before, args.after, args.runs)
    except (OSError, KeyError, TypeError, AttributeError, OverflowError, json.JSONDecodeError,
            UnicodeError) as error:
        print(f"benchmark: incomplete or invalid data ({type(error).__name__})", file=sys.stderr)
        return 2
    except (ValueError, RuntimeError) as error:
        print(f"benchmark: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
