"""Durable, deterministic PR lifecycle adapter. Never launches agents or mutates GitHub."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import time

REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
SHA = re.compile(r"[0-9a-f]{40}")
TASK = re.compile(r"[A-Za-z0-9_.:-]{1,160}")
ACTIONABLE = {"HEAD_CHANGED", "CONFLICT", "CLOSED", "PREFLIGHT_FAILED",
              "DEQUEUED", "MERGE_UNVERIFIED", "RELEASE_REVIEW_REQUIRED",
              "EVIDENCE_UNAVAILABLE", "READY_FOR_QUEUE"}
GOALS = ("prepared", "merged", "deployed", "verified")


def register_parser(commands):
    cli = commands.add_parser("merge-task", help="track an explicitly bound PR without LLM polling")
    cli.add_argument("--db", type=Path, required=True, help="persistent task database outside checkout")
    cli.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    sub = cli.add_subparsers(dest="merge_action", required=True)
    bind = sub.add_parser("bind")
    bind.add_argument("--task", required=True)
    bind.add_argument("--repo", required=True)
    bind.add_argument("--pr", required=True, type=int)
    bind.add_argument("--head", required=True)
    bind.add_argument("--goal", choices=GOALS, default="merged")
    bind.add_argument("--replace-head", action="store_true", help="explicit owner-approved revised head")
    bind.add_argument("--required-check", action="append", help="Exact required GitHub Actions check name; repeat for each required check. Default: pr-preflight.")
    poll = sub.add_parser("poll")
    poll.add_argument("--task", required=True)
    poll.add_argument("--queue-db", type=Path, help="optional read-only Mergify monitor database")
    pending = sub.add_parser("pending")
    pending.add_argument("--task", required=True)
    ack = sub.add_parser("ack")
    ack.add_argument("--task", required=True)
    ack.add_argument("--event", required=True, type=int)


def connect(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS merge_tasks(
        task TEXT PRIMARY KEY, repo TEXT NOT NULL, pr INTEGER NOT NULL,
        head TEXT NOT NULL, goal TEXT NOT NULL, status TEXT, detail TEXT, observed REAL NOT NULL DEFAULT 0)""")
    columns = {row["name"] for row in db.execute("PRAGMA table_info(merge_tasks)")}
    if "required_checks" not in columns:
        db.execute("""ALTER TABLE merge_tasks ADD COLUMN required_checks TEXT NOT NULL DEFAULT '["pr-preflight"]'""")
    db.execute("""CREATE TABLE IF NOT EXISTS merge_events(
        id INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT NOT NULL, head TEXT NOT NULL,
        status TEXT NOT NULL, detail TEXT NOT NULL, ack INTEGER NOT NULL DEFAULT 0)""")
    db.commit()
    return db


def normalize_checks(names):
    if names is None:
        names = ["pr-preflight"]
    if not isinstance(names, (list, tuple)) or not 1 <= len(names) <= 64:
        raise ValueError("one to 64 exact required checks are needed")
    if any(not isinstance(n, str) or not n.strip() or n != n.strip()
           or len(n) > 200 or any(ord(c) < 32 for c in n) for n in names):
        raise ValueError("invalid required check name")
    if len(set(names)) != len(names):
        raise ValueError("duplicate required check names")
    return sorted(names)


def bind(db, task, repo, pr, head, goal, replace=False, required_checks=None):
    if not TASK.fullmatch(task) or not REPO.fullmatch(repo) or not SHA.fullmatch(head) or pr < 1 or goal not in GOALS:
        raise ValueError("invalid binding")
    names = normalize_checks(required_checks)
    db.execute("BEGIN IMMEDIATE")
    old = db.execute("SELECT * FROM merge_tasks WHERE task=?", (task,)).fetchone()
    if old:
        if (old["repo"], old["pr"], old["goal"]) != (repo, pr, goal):
            raise ValueError("task identity or goal differs; use a new task ID")
        if normalize_checks(json.loads(old["required_checks"])) != names:
            raise ValueError("required checks changed; use a new task ID")
        if old["head"] == head:
            db.commit()
            return
        if not replace:
            raise ValueError("head changed; explicit --replace-head required")
        db.execute("UPDATE merge_events SET ack=1 WHERE task=?", (task,))
    db.execute("INSERT OR REPLACE INTO merge_tasks(task,repo,pr,head,goal,status,detail,observed,required_checks) "
               "VALUES(?,?,?,?,?,NULL,NULL,0,?)", (task, repo, pr, head, goal, json.dumps(names)))
    db.commit()


def gh_json(endpoint):
    p = subprocess.run(["gh", "api", endpoint], capture_output=True, text=True,
                       encoding="utf-8", check=True, timeout=45)
    return json.loads(p.stdout)


def trusted_check(checks, name, app):
    found = [c for c in checks if c.get("name") == name
             and (c.get("app") or {}).get("slug") == app]
    if len(found) != 1 or found[0].get("status") != "completed":
        return None
    return found[0].get("conclusion")


def queue_snapshot(path, task):
    if path is None or not path.is_file():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT data FROM snapshots WHERE repo=? AND pr=?",
                         (task["repo"], task["pr"])).fetchone()
    snapshot = json.loads(row[0]) if row else {}
    return snapshot if snapshot.get("head") == task["head"] else {}


def evaluate(task, pr, checks, queue):
    if (pr.get("number") != task["pr"]
            or ((pr.get("base") or {}).get("repo") or {}).get("full_name") != task["repo"]):
        return "EVIDENCE_UNAVAILABLE", "PR identity mismatch"
    if (pr.get("head") or {}).get("sha") != task["head"]:
        return "HEAD_CHANGED", "owner must review and explicitly bind the new head"
    if pr.get("merged") is True:
        merge_sha = pr.get("merge_commit_sha") or ""
        if (not SHA.fullmatch(merge_sha) or not pr.get("merged_at")
                or (pr.get("base") or {}).get("ref") != "main"
                or (pr.get("merged_by") or {}).get("login") != "mergify[bot]"):
            return "MERGE_UNVERIFIED", "GitHub did not attest a Mergify main merge"
        if task["goal"] in ("deployed", "verified"):
            return "RELEASE_REVIEW_REQUIRED", merge_sha
        return "COMPLETE", merge_sha
    if pr.get("state") == "closed":
        return "CLOSED", "not merged"
    if (pr.get("base") or {}).get("ref") != "main":
        return "EVIDENCE_UNAVAILABLE", "unexpected target branch"
    if pr.get("mergeable") is False:
        return "CONFLICT", "GitHub reports a conflict"
    labels = {l["name"] for l in pr.get("labels") or []}
    if "dequeued" in labels:
        return "DEQUEUED", str(queue.get("reason") or "inspect current Mergify evidence")
    if "queued" in labels:
        return "WAITING", "Mergify owns the queue"
    try:
        names = normalize_checks(json.loads(task.get("required_checks", '["pr-preflight"]')))
    except (ValueError, TypeError):
        return "EVIDENCE_UNAVAILABLE", "invalid stored required checks"
    results = {name: trusted_check(checks, name, "github-actions") for name in names}
    failed = {name: status for name, status in results.items()
              if status in ("failure", "timed_out", "cancelled", "action_required", "startup_failure")}
    if failed:
        return "PREFLIGHT_FAILED", json.dumps(failed, sort_keys=True)
    if queue.get("status") == "WAITING_QUEUE_CONDITIONS" and trusted_check(checks, "Mergify Merge Queue", "mergify") is None:
        return "WAITING", "queue request accepted; waiting for conditions"
    if pr.get("draft") or pr.get("mergeable") is not True:
        return "WAITING", "draft or mergeability unknown"
    if (all(status == "success" for status in results.values())
            and trusted_check(checks, "Mergify Merge Protections", "mergify") in ("success", "neutral", "skipped")
            and trusted_check(checks, "Mergify Merge Queue", "mergify") == "neutral"):
        if task["goal"] == "prepared":
            return "COMPLETE", "current preflight passed"
        return "READY_FOR_QUEUE", "owning task may explicitly request queue"
    return "WAITING", "current preflight or Mergify evidence pending"


def poll(task, queue_db):
    try:
        prefix = "repos/" + task["repo"]
        pr = gh_json(f"{prefix}/pulls/{task['pr']}")
        checks = gh_json(f"{prefix}/commits/{task['head']}/check-runs?filter=latest&per_page=100")
        if checks.get("total_count", 0) > 100:
            raise ValueError("truncated check evidence")
        return evaluate(task, pr, checks["check_runs"], queue_snapshot(queue_db, task))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError) as error:
        return "EVIDENCE_UNAVAILABLE", type(error).__name__


def record(db, task, status, detail, observed):
    db.execute("BEGIN IMMEDIATE")
    current = db.execute("SELECT * FROM merge_tasks WHERE task=?", (task["task"],)).fetchone()
    if not current or current["head"] != task["head"]:
        raise ValueError("task binding changed during poll")
    if current["observed"] >= observed:
        db.commit()
        return dict(current)
    if (current["status"], current["detail"]) != (status, detail):
        db.execute("UPDATE merge_tasks SET status=?,detail=? WHERE task=?",
                   (status, detail, task["task"]))
        # Superseded events must not wake a worker after recovery.
        db.execute("UPDATE merge_events SET ack=1 WHERE task=? AND ack=0", (task["task"],))
        if status in ACTIONABLE or status == "COMPLETE":
            db.execute("INSERT INTO merge_events(task,head,status,detail) VALUES(?,?,?,?)",
                       (task["task"], task["head"], status, detail))
    db.execute("UPDATE merge_tasks SET observed=? WHERE task=?", (observed, task["task"]))
    db.commit()
    return dict(db.execute("SELECT * FROM merge_tasks WHERE task=?", (task["task"],)).fetchone())


def pending(db, task):
    return [dict(row) for row in db.execute(
        "SELECT id,task,head,status,detail FROM merge_events WHERE task=? AND ack=0 ORDER BY id", (task,))]


def run(args):
    with closing(connect(args.db)) as db, db:
        if args.merge_action == "bind":
            bind(db, args.task, args.repo, args.pr, args.head, args.goal, args.replace_head, args.required_check)
        row = db.execute("SELECT * FROM merge_tasks WHERE task=?", (args.task,)).fetchone()
        if row is None:
            raise ValueError("unknown task")
        task = dict(row)
        if args.merge_action == "poll":
            observed = time.time()
            status, detail = poll(task, args.queue_db)
            task = record(db, task, status, detail, observed)
        if args.merge_action == "ack":
            changed = db.execute("UPDATE merge_events SET ack=1 WHERE task=? AND head=? AND id=? AND ack=0",
                                 (args.task, task["head"], args.event)).rowcount
            if changed != 1:
                raise ValueError("unknown, stale or already acknowledged event")
        result = {"task": task, "events": pending(db, args.task),
                  "llm_required": any(e["status"] in ACTIONABLE for e in pending(db, args.task)),
                  "github_mutated": False}
    print(json.dumps(result, ensure_ascii=False))
    return 0
