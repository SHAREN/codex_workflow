"""Read-only evidence for routing; only exact local worker/turn IDs, no transcript export."""
from pathlib import Path
import collections
import json
import os
import re
import time
try:
    from .model_family import is_luna_model
except ImportError:
    from model_family import is_luna_model

UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
TASK_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
MAX_LINE=16*1024*1024
MAX_FILE=128*1024*1024
MAX_TOTAL=256*1024*1024
class EvidenceError(ValueError): pass
def ident(s):
    if not isinstance(s,str) or not UUID.fullmatch(s):raise EvidenceError("expected exact UUID")
    return s.lower()
def count_luna(parent,role,specs,sessions=None):
    """Count unique model-response IDs, not tools; caller binds turns to same Task ID/defect."""
    parent=ident(parent)
    if role not in ("explorer","default_executor"):raise EvidenceError("not an audited Luna role")
    if not 1<=len(specs)<=16:raise EvidenceError("expected 1..16 exact worker:turn IDs")
    sessions=Path(sessions or Path.home()/".codex"/"sessions")
    grouped=collections.defaultdict(set); wanted=set()
    for spec in specs:
        pair=spec.split(":")
        if len(pair)!=2:raise EvidenceError("worker:turn required")
        w,t=map(ident,pair)
        if w==parent or (w,t) in wanted:raise EvidenceError("duplicate or parent worker")
        wanted.add((w,t));grouped[w].add(t)
    observed={};global_ids=set();total=0
    for worker,turns in grouped.items():
        matches=list(sessions.glob(f"????/??/??/*{worker}.jsonl"))
        if len(matches)!=1:raise EvidenceError("missing or ambiguous exact worker journal")
        p=matches[0]
        if p.is_symlink() or not p.resolve().is_relative_to(sessions.resolve()):raise EvidenceError("unsafe worker log path")
        size=p.stat().st_size;total+=size
        if size>MAX_FILE or total>MAX_TOTAL:raise EvidenceError("journal exceeds bounded evidence limit")
        models=collections.defaultdict(set);ids=collections.defaultdict(set);starts=set()
        with p.open("rb") as f:
            def record(line):
                try:return json.loads(line)
                except (ValueError,UnicodeError):raise EvidenceError("invalid complete journal record") from None
            first=f.readline(MAX_LINE+1);m=record(first)
            q=m.get("payload",{})
            if m.get("type")!="session_meta" or q.get("id")!=worker or q.get("parent_thread_id")!=parent or q.get("agent_role")!=role:
                raise EvidenceError("worker parent or role mismatch")
            while f.tell()<size:
                remain=size-f.tell()
                raw=f.readline(min(MAX_LINE+1,remain))
                if len(raw)>MAX_LINE:raise EvidenceError("oversized journal record")
                if not raw.endswith(b"\n"):break  # only complete records in snapshot
                r=record(raw);q=r.get("payload",{});t=q.get("turn_id")
                if t not in turns:continue
                kind=r.get("type")
                if kind=="event_msg" and q.get("type")=="task_started":starts.add(t)
                elif kind=="turn_context":models[t].add(q.get("model"))
                elif kind=="token_usage_record":
                    rid=q.get("response_id")
                    if q.get("thread_id")!=worker or not isinstance(rid,str) or not rid:
                        raise EvidenceError("missing exact response identity")
                    ids[t].add(rid)
            if p.stat().st_size<size:raise EvidenceError("journal changed during observation")
        for t in sorted(turns):
            if t not in starts or len(models[t])!=1 or not is_luna_model(next(iter(models[t]))):raise EvidenceError("turn absent or not verified Luna")
            if global_ids.intersection(ids[t]):raise EvidenceError("response ID reused across turns")
            global_ids.update(ids[t]);observed[worker+":"+t]=len(ids[t])
    return {"iterations":len(global_ids),"turns":observed,"source":"exact_local_journal","task_binding":"caller_ledger"}
def load_receipt(task_key,receipt_id,state=None):
    if not isinstance(task_key,str) or not TASK_KEY.fullmatch(task_key):raise EvidenceError("exact task key required")
    receipt_id=ident(receipt_id)
    state=Path(state or Path(os.environ.get("LOCALAPPDATA") or Path.home())/"CodexWorkflow"/"vps-acp")
    p=state/"receipts"/(receipt_id+".json")
    if p.is_symlink() or not p.resolve().is_relative_to(state.resolve()) or p.stat().st_size>8192:raise EvidenceError("invalid receipt")
    d=json.loads(p.read_text(encoding="utf-8"))
    if d.get("schema")!=1 or d.get("receipt_id")!=receipt_id or d.get("task_key")!=task_key or d.get("provider")!="antigravity_vps":
        raise EvidenceError("receipt does not match task")
    ts=d.get("created_ms")
    if type(ts) is not int or ts>time.time()*1000+60000 or time.time()*1000-ts>86400000:raise EvidenceError("receipt expired or invalid")
    if d.get("effort") not in ("low","medium","high") or not isinstance(d.get("status"),str):raise EvidenceError("invalid receipt fields")
    return {"status":d["status"],"effort":d["effort"],"receipt_id":receipt_id,"submitted":d.get("submitted")}
