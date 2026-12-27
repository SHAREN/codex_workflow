"""Read-only advice for selecting ready work from the main agent's queue."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from runtime.errors import WorkflowError


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ValueError("invalid JSON constant")


def read_plan(path: str) -> object:
    """Read UTF-8 JSON without including input contents in error messages."""
    try:
        data = sys.stdin.buffer.read() if path == "-" else Path(path).read_bytes()
        return json.loads(
            data.decode("utf-8-sig"),
            object_pairs_hook=_unique_object,
            parse_constant=_invalid_constant,
        )
    except (OSError, UnicodeError, ValueError):
        raise WorkflowError("cannot read valid UTF-8 JSON plan") from None


def _object(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= value.keys() or (
        value.keys() - set(required) - set(optional)
    ):
        raise WorkflowError("invalid plan object fields")
    return value


def _text(value):
    if not isinstance(value, str) or not value or value != value.strip() or not value.isprintable():
        raise WorkflowError("invalid plan identifier or reference")
    return value


def _list(value):
    if not isinstance(value, list):
        raise WorkflowError("invalid plan list")
    return value


def _names(value):
    names = [_text(item) for item in _list(value)]
    if len(set(names)) != len(names):
        raise WorkflowError("duplicate plan identifier")
    return names


def _inputs(value):
    if not isinstance(value, dict):
        raise WorkflowError("invalid claim inputs")
    return {_text(key): _text(version) for key, version in value.items()}


def _count(value):
    if type(value) is not int or value < 0:
        raise WorkflowError("capacity counts must be nonnegative integers")
    return value


def select_ready(plan: object) -> dict:
    """Select in queue order. The caller must reserve claims before dispatch."""
    plan = _object(plan, ("milestones", "signals", "tasks", "capacity", "claims"))
    milestones = {}
    for entry in _list(plan["milestones"]):
        entry = _object(entry, ("id", "producer", "version"))
        key, producer, version = (_text(entry[field]) for field in ("id", "producer", "version"))
        if key in milestones:
            raise WorkflowError("duplicate milestone ID")
        milestones[key] = (producer, version)

    signals = {}
    for entry in _list(plan["signals"]):
        entry = _object(entry, ("id", "producer", "version", "state"), ("evidence",))
        key, producer, version, state = (
            _text(entry[field]) for field in ("id", "producer", "version", "state")
        )
        if state not in ("ready", "blocked", "withdrawn", "progress"):
            raise WorkflowError("invalid signal state")
        if state == "ready" or "evidence" in entry:
            _text(entry.get("evidence"))
        # Progress is informational and cannot release or revoke a milestone.
        if state != "progress" and milestones.get(key) == (producer, version):
            signals.setdefault(key, set()).add(state)

    capacity = _object(plan["capacity"], ("budget", "charged", "occupied"))
    budget, charged = _count(capacity["budget"]), _count(capacity["charged"])
    occupied = set(_names(capacity["occupied"]))

    claims = {}
    for entry in _list(plan["claims"]):
        entry = _object(entry, ("task", "inputs", "state"))
        task, state = _text(entry["task"]), _text(entry["state"])
        if state not in ("claimed", "uncertain", "completed"):
            raise WorkflowError("invalid claim state")
        claims.setdefault(task, []).append((_inputs(entry["inputs"]), state))

    tasks = []
    seen = set()
    for entry in _list(plan["tasks"]):
        entry = _object(entry, ("id", "requires", "eligible", "resources"))
        task = _text(entry["id"])
        if task in seen:
            raise WorkflowError("duplicate task ID")
        seen.add(task)
        requires = _names(entry["requires"])
        if any(key not in milestones for key in requires):
            raise WorkflowError("task requires an unknown milestone")
        if type(entry["eligible"]) is not bool:
            raise WorkflowError("task eligibility must be explicit")
        tasks.append((task, requires, entry["eligible"], set(_names(entry["resources"]))))

    active = {task for task, entries in claims.items()
              if any(state in ("claimed", "uncertain") for _, state in entries)}
    for task, _, _, resources in tasks:
        if task in active:
            occupied.update(resources)
    slots = max(0, budget - max(charged, len(active)))

    ready, deferred = [], []
    for task, requires, eligible, resources in tasks:
        inputs = {key: milestones[key][1] for key in sorted(requires)}
        if not eligible:
            deferred.append({"task": task, "reason": "ineligible"})
            continue
        dependencies = []
        for key in requires:
            states = signals.get(key, set())
            state = next((s for s in ("withdrawn", "blocked", "ready") if s in states), "missing")
            if state != "ready":
                dependencies.append({"id": key, "state": state})
        if dependencies:
            deferred.append({"task": task, "reason": "dependency", "dependencies": dependencies})
            continue
        existing = claims.get(task, [])
        claim_state = next(
            (state for state in ("uncertain", "claimed", "completed")
             if any(s == state and (s != "completed" or old == inputs) for old, s in existing)),
            None,
        )
        if claim_state:
            deferred.append({"task": task, "reason": claim_state})
            continue
        conflicts = sorted(resources & occupied)
        if conflicts:
            deferred.append({"task": task, "reason": "resource", "resources": conflicts})
            continue
        if not slots:
            deferred.append({"task": task, "reason": "capacity"})
            continue
        ready.append({"task": task, "inputs": inputs})
        occupied.update(resources)
        slots -= 1
    return {"ready": ready, "deferred": deferred, "remaining_slots": slots}
