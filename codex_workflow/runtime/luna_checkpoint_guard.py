"""Native lifecycle checkpoint guard. No model calls, no thread mutation, no transcript export."""
from __future__ import annotations
import argparse, datetime, json, os, re, sys, tempfile
from pathlib import Path
import orchestration as routing
try:
    from .model_family import is_luna_model
except ImportError:
    from model_family import is_luna_model

HOME=Path(__file__).resolve().parents[2]
SESSIONS=HOME/"sessions"
STATE=Path(os.environ.get("LOCALAPPDATA") or Path.home())/"CodexWorkflow"/"luna-checkpoints-v1"
UUID=re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z",re.I)
ROLES={"explorer","default_executor"}
MAX_LINE=16*1024*1024
MAX_LOG=128*1024*1024
MAX_IDS=8192

def uid(value):
    if not isinstance(value,str) or not UUID.fullmatch(value):
        raise ValueError("expected exact worker/parent/turn UUID")
    return value.lower()

def path_for(worker,sessions):
    root=Path(sessions).resolve()
    found=list(root.glob(f"????/??/??/*{uid(worker)}.jsonl"))
    if len(found)!=1:raise ValueError("missing or ambiguous exact worker journal")
    p=found[0]
    if p.is_symlink() or not p.resolve().is_relative_to(root):raise ValueError("unsafe journal")
    return p

def atomic(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=path.parent,delete=False) as f:
        tmp=Path(f.name);json.dump(data,f,separators=(",",":"));f.flush();os.fsync(f.fileno())
    try:os.replace(tmp,path)
    finally:
        if tmp.exists():tmp.unlink()

def load(path):
    if not path.exists():return {}
    if path.is_symlink() or path.stat().st_size>4*1024*1024:raise ValueError("invalid checkpoint state")
    d=json.loads(path.read_text(encoding="utf8"))
    if not isinstance(d,dict):raise ValueError("invalid checkpoint state")
    return d

def key(parent,worker,turn,state):
    return Path(state)/uid(parent)/(uid(worker)+"_"+uid(turn))

def scan(parent,worker,turn,*,sessions=SESSIONS,state=STATE):
    """Incrementally read only complete records for this exact worker turn."""
    parent,worker,turn=map(uid,(parent,worker,turn))
    p=path_for(worker,sessions);st=p.stat();size=st.st_size
    if size>MAX_LOG:raise ValueError("bounded journal size exceeded")
    prefix=key(parent,worker,turn,state)
    cache=prefix.with_suffix(".count.json")
    with p.open("rb") as f:
        raw=f.readline(MAX_LINE+1)
        if len(raw)>MAX_LINE:raise ValueError("oversized session metadata")
        m=json.loads(raw);q=m.get("payload",{});role=q.get("agent_role")
        if m.get("type")!="session_meta" or q.get("id")!=worker or q.get("parent_thread_id")!=parent or role not in ROLES:
            raise ValueError("worker identity/parent/role mismatch")
        start=f.tell();ident=[str(p.resolve()),st.st_dev,st.st_ino]
        c=load(cache)
        if c.get("identity")!=ident or not isinstance(c.get("offset"),int) or not start<=c["offset"]<=size:
            c={"identity":ident,"offset":start,"ids":[],"models":[],"started":False,"terminal":False}
        ids=set(c["ids"]);models=set(c["models"])
        f.seek(c["offset"])
        while f.tell()<size:
            raw=f.readline(min(MAX_LINE+1,size-f.tell()))
            if len(raw)>MAX_LINE:raise ValueError("oversized journal record")
            if not raw.endswith(b"\n"):break
            d=json.loads(raw);q=d.get("payload",{});typ=d.get("type")
            if q.get("turn_id")==turn:
                if typ=="turn_context":models.add(q.get("model"))
                elif typ=="event_msg" and q.get("type")=="task_started":c["started"]=True
                elif typ=="event_msg" and q.get("type") in ("task_complete","turn_aborted"):c["terminal"]=True
                elif typ=="token_usage_record":
                    rid=q.get("response_id")
                    if q.get("thread_id")!=worker or not isinstance(rid,str) or not rid:raise ValueError("unverified response ID")
                    ids.add(rid)
                    if len(ids)>MAX_IDS:raise ValueError("response evidence exceeds bound")
            c["offset"]=f.tell()
        c["ids"]=sorted(ids);c["models"]=sorted(models,key=str)
        atomic(cache,c)
    if not c["started"] or len(models)!=1 or not is_luna_model(next(iter(models))):raise ValueError("not a verified Luna turn")
    return {"parent":parent,"worker":worker,"turn":turn,"role":role,"iterations":len(ids),"terminal":c["terminal"]}

def review_path(s,state):return key(s["parent"],s["worker"],s["turn"],state).with_suffix(".review.json")

def status(s,state):
    r=load(review_path(s,state));last=r.get("checkpoint",0)
    if type(last) is not int or last<0 or last>s["iterations"]:raise ValueError("review counter mismatch")
    cp=routing.luna_checkpoint(native_role=s["role"],luna_iterations=s["iterations"],last_reviewed_iterations=last)
    return r,cp

def assess(s,progress,attempts,reasoning,evidence,blocker=None,*,state=STATE):
    if not isinstance(evidence,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}",evidence):
        raise ValueError("provide a short non-sensitive evidence reference")
    if attempts<0 or attempts>1000:raise ValueError("invalid distinct attempt count")
    r,cp=status(s,state)
    if r.get("action") in ("escalate","complete","external_blocker"):
        return r  # immutable terminal handoff for this worker turn
    if not cp.get("review_due") and not r:
        raise ValueError("first review milestone not reached")
    if progress=="blocked":
        if blocker not in routing.NON_REASONING_BLOCKERS:raise ValueError("external blocker reason required")
        action="external_blocker";reason=blocker
    elif progress=="completed":
        action="complete";reason="acceptance_evidence_reported"
    else:
        if progress not in ("progressing","stalled"):raise ValueError("progress evidence required")
        if progress=="stalled" and (not reasoning or attempts<1):raise ValueError("stalled requires distinct failed reasoning approach and evidence")
        cp=routing.luna_checkpoint(native_role=s["role"],luna_iterations=s["iterations"],
                 last_reviewed_iterations=r.get("checkpoint",0),progress_state=progress,
                 attempts=attempts,reasoning_blocker=reasoning)
        action=cp["action"];reason=cp["reason"]
        # A reviewed stall below admission threshold may continue with a revised approach.
        if action=="review":action="continue"
    result={**s,"checkpoint":cp.get("checkpoint",0),"action":action,"reason":reason,
            "progress_state":progress,"attempts":attempts,"reasoning_blocker":bool(reasoning),
            "evidence_ref":evidence,"reviewed_utc":datetime.datetime.now(datetime.timezone.utc).isoformat()}
    if action=="escalate":
        result["preferred_route"]="Hydrogen High -> Terra High only on actual failure or concrete scope restriction"
        result["parent_cli_args"]=["--request","next","--native-role",s["role"],"--complexity","high",
          "--existing-luna","--parent-thread",s["parent"],"--luna-worker-turn",s["worker"]+":"+s["turn"],
          "--last-reviewed-iterations",str(result["checkpoint"]),"--progress-state","stalled",
          "--attempts",str(attempts),"--reasoning-blocker"]
    atomic(review_path(s,state),result)
    return result

def review_command(s,script=None):
    script=str(script or Path(__file__).resolve()).replace("\\","/")
    return f'python -B "{script}" review --parent {s["parent"]} --worker {s["worker"]} --turn {s["turn"]}'

def pending(parent,state):
    p=Path(state)/uid(parent)
    out=[]
    if not p.is_dir():return out
    for f in sorted(p.glob("*.review.json"))[-64:]:
        r=load(f)
        if r.get("parent")==parent and r.get("action")=="escalate" and not f.with_name(f.name.replace(".review.json",".resolved.json")).exists():
            out.append(r)
    return out

def resolve_handoff(parent,worker,turn,outcome,evidence,*,state=STATE):
    p=key(parent,worker,turn,state);r=load(p.with_suffix(".review.json"))
    if r.get("action")!="escalate" or r.get("parent")!=parent:raise ValueError("no matching escalation handoff")
    if outcome not in ("hydrogen","terra","blocked","accepted"):
        raise ValueError("invalid handoff resolution")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}",evidence or ""):
        raise ValueError("actual tool/result/acceptance evidence reference required")
    # Explicit parent attestation, not provider proof; existing routing receipt gate remains authoritative.
    atomic(p.with_suffix(".resolved.json"),{"parent":parent,"worker":worker,"turn":turn,"outcome":outcome,"evidence_ref":evidence,"source":"parent_attestation"})
    return {"status":"recorded","outcome":outcome,"evidence_ref":evidence}

def hook_context(event,message):
    return {"hookSpecificOutput":{"hookEventName":event,"additionalContext":message}}

def deny(message):
    return {"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":message,"additionalContext":message}}

def _transcript_identity(raw_path,*,sessions):
    if not isinstance(raw_path,str) or not raw_path:
        return None
    root=Path(sessions).resolve()
    path=Path(raw_path).expanduser()
    if path.is_symlink() or not path.is_file():
        raise ValueError("hook transcript is missing or unsafe")
    path=path.resolve()
    if not path.is_relative_to(root):
        raise ValueError("hook transcript is outside the exact sessions root")
    match=re.search(r"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\.jsonl$",path.name,re.I)
    if not match:
        raise ValueError("hook transcript has no exact worker identity")
    worker=uid(match.group(1))
    if path_for(worker,sessions)!=path:
        raise ValueError("hook transcript does not match the unique worker journal")
    with path.open("rb") as f:
        raw=f.readline(MAX_LINE+1)
    if len(raw)>MAX_LINE:
        raise ValueError("oversized worker metadata")
    metadata=json.loads(raw);q=metadata.get("payload",{})
    if metadata.get("type")!="session_meta" or q.get("id")!=worker:
        raise ValueError("hook transcript worker metadata mismatch")
    parent=q.get("parent_thread_id")
    if not parent:
        return worker,None,None
    parent=uid(parent);role=q.get("agent_role")
    if role not in ROLES:
        raise ValueError("hook transcript has no audited worker role")
    return worker,parent,role

def _latest_started_turn(worker,*,sessions):
    path=path_for(worker,sessions)
    if path.stat().st_size>MAX_LOG:
        raise ValueError("bounded journal size exceeded")
    turns=[]
    with path.open("rb") as f:
        f.readline(MAX_LINE+1)
        while True:
            raw=f.readline(MAX_LINE+1)
            if not raw:break
            if len(raw)>MAX_LINE:raise ValueError("oversized journal record")
            if not raw.endswith(b"\n"):break
            row=json.loads(raw);q=row.get("payload",{})
            if row.get("type")=="event_msg" and q.get("type")=="task_started" and q.get("turn_id"):
                turns.append(uid(q["turn_id"]))
    if not turns:return None
    return turns[-1]

def worker_notice(s,cp):
    return (f'LUNA CHECKPOINT {cp["checkpoint"]}: verified {s["iterations"]} unique responses; do not continue ordinary tool work before review. '
        f'Run exactly one checkpoint command: {review_command(s)} --progress progressing|stalled|completed|blocked '
        '--attempts N --evidence-ref SHORT_NON_SENSITIVE_REF [--reasoning-blocker] [--blocker network|toolchain|permissions|missing_input|elapsed_time|build|external]. '
        'Replace placeholders with actual facts. Stalled means a failed reasoning approach, not network/build/permission failure. '
        'If result says escalate, return the compact handoff to parent immediately and relinquish mutable work; do not launch other agents yourself.')

def parent_notice(r):
    return ('LUNA ESCALATION HANDOFF: worker '+r["worker"]+' turn '+r["turn"]+
      f' has {r["iterations"]} unique responses, {r["attempts"]} distinct failed approaches, evidence '+r["evidence_ref"]+
      '. Review actual report, confirm terminal/released ownership, then run installed orchestration.py with these exact arguments: '+
      ' '.join(r["parent_cli_args"])+' --ownership-released --hydrogen-eligible --hydrogen-state unknown (if scope eligible). '
      'Attempt real Hydrogen High once; if actual provider failure/insufficient result, use existing receipt/evidence flags for Terra High. '
      'Do not resume unchanged Luna work. If ineligible, use a concrete permitted scope reason. After actual outcome record it via luna_checkpoint_guard.py resolve --parent '+r["parent"]+' --worker '+r["worker"]+' --turn '+r["turn"]+
      ' --outcome hydrogen|terra|blocked|accepted --evidence-ref ACTUAL_RESULT_REFERENCE. Do not invent evidence; blocked or accepted requires a concrete reason.')

def hook(payload,*,sessions=SESSIONS,state=STATE):
    event=payload.get("hook_event_name")
    if event not in ("PreToolUse","SubagentStop","Stop"):return {}
    worker=None;role=None;parent=payload.get("session_id");turn=payload.get("turn_id")
    if event in ("PreToolUse","SubagentStop"):
        transcript=(payload.get("agent_transcript_path") if event=="SubagentStop"
                    else payload.get("transcript_path"))
        identity=_transcript_identity(transcript,sessions=sessions) if transcript else None
        supplied_worker=payload.get("agent_id")
        if identity is None and supplied_worker:
            exact=path_for(supplied_worker,sessions)
            identity=_transcript_identity(str(exact),sessions=sessions)
        if identity is not None:
            worker,actual_parent,role=identity
            if actual_parent is not None:
                if supplied_worker and uid(supplied_worker)!=worker:
                    raise ValueError("hook worker ID contradicts exact transcript")
                supplied_role=payload.get("agent_type")
                if supplied_role and supplied_role!=role:
                    raise ValueError("hook worker role contradicts exact transcript")
                if parent and parent not in (actual_parent,worker):
                    raise ValueError("hook session identity mismatch")
                parent=actual_parent
                if turn:
                    turn=uid(turn)
                elif event=="SubagentStop":
                    turn=_latest_started_turn(worker,sessions=sessions)
                else:
                    turn=None
    if worker and role in ROLES and parent and turn:
        # The journal, not the hook's possibly parent-scoped model field, proves
        # the exact worker role, Luna model, parent, and turn.
        s=scan(parent,worker,turn,sessions=sessions,state=state)
        r,cp=status(s,state)
        if event=="PreToolUse":
            tool=payload.get("tool_name","");inp=payload.get("tool_input") or {};cmd=inp.get("command","") if isinstance(inp,dict) else ""
            # Review command itself is allowed; no approval or sandbox changes.
            is_review=isinstance(cmd,str) and "luna_checkpoint_guard.py" in cmd and re.search(r"\breview\b",cmd) and all(x in cmd for x in (s["worker"],s["turn"],s["parent"]))
            if r.get("action") in ("escalate","complete","external_blocker"):
                return deny("Luna review has ended this package: "+str(r["action"])+". Return evidence-linked terminal report to parent; no further tool work.")
            if cp.get("review_due") and not is_review:return deny(worker_notice(s,cp))
        if event=="SubagentStop" and cp.get("review_due") and not r.get("action") in ("escalate","complete","external_blocker"):
            if not payload.get("stop_hook_active"):
                return {"decision":"block","reason":worker_notice(s,cp)}
        return {}
    if event in ("PreToolUse","Stop") and isinstance(parent,str) and UUID.fullmatch(parent):
        rows=pending(parent,state)
        if not rows:return {}
        message=parent_notice(rows[0])
        if event=="Stop":
            if not payload.get("stop_hook_active"):return {"decision":"block","reason":message}
            return {"systemMessage":"Unresolved Luna escalation handoff: "+rows[0]["worker"]+". Report blocker if no authorized route."}
        tool=str(payload.get("tool_name",""));inp=payload.get("tool_input") or {}
        if re.search(r"send_input|send_message|resume_agent",tool,re.I):
            raw=json.dumps(inp)
            if any(r["worker"] in raw for r in rows):return deny(message)
        if re.search(r"wait_agent|wait_on_agent_messages|spawn_agent",tool,re.I):
            return hook_context(event,message)
    return {}

def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest="action",required=True)
    sub.add_parser("hook")
    for action in ("review","resolve","inspect"):
        a=sub.add_parser(action)
        for k in ("parent","worker","turn"):a.add_argument("--"+k,required=True)
        if action=="review":
            a.add_argument("--progress",required=True,choices=("progressing","stalled","completed","blocked"))
            a.add_argument("--attempts",type=int,required=True);a.add_argument("--reasoning-blocker",action="store_true")
            a.add_argument("--blocker",choices=sorted(routing.NON_REASONING_BLOCKERS));a.add_argument("--evidence-ref",required=True)
        if action=="resolve":
            a.add_argument("--outcome",required=True,choices=("hydrogen","terra","blocked","accepted"));a.add_argument("--evidence-ref",required=True)
    a=p.parse_args()
    try:
        if a.action=="hook":
            d=json.load(sys.stdin);print(json.dumps(hook(d),ensure_ascii=False));return 0
        if a.action=="resolve":r=resolve_handoff(uid(a.parent),uid(a.worker),uid(a.turn),a.outcome,a.evidence_ref)
        else:
            s=scan(a.parent,a.worker,a.turn)
            if a.action=="inspect":
                r,cp=status(s,STATE);r={**s,"assessment":r,"checkpoint":cp}
            else:r=assess(s,a.progress,a.attempts,a.reasoning_blocker,a.evidence_ref,a.blocker)
        print(json.dumps(r,ensure_ascii=False));return 0
    except (ValueError,OSError,TypeError,KeyError) as e:
        # Never deny a tool from ambiguous or missing log evidence. Surface diagnostic.
        if a.action=="hook":print(json.dumps({"systemMessage":"Luna checkpoint guard observation unavailable: "+str(e)[:150]}));return 0
        print(json.dumps({"status":"review_required","reason":str(e)[:200]}));return 2

if __name__=="__main__":sys.exit(main())
