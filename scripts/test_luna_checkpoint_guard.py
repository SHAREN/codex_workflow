import pathlib,sys,tempfile,unittest,json,uuid
rt=pathlib.Path(__file__).resolve().parents[1]/"codex_workflow"/"runtime"
sys.path.insert(0,str(rt))
import luna_checkpoint_guard as g
import orchestration as o

class Guard(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=pathlib.Path(self.tmp.name);self.sessions=self.root/"sessions";self.state=self.root/"state"
  self.parent,self.worker,self.turn=[str(uuid.uuid4()) for _ in range(3)]
  self.role="default_executor";self.p=self.sessions/"2026/12/08"/("rollout-"+self.worker+".jsonl");self.p.parent.mkdir(parents=True)
  self.append("session_meta",id=self.worker,parent_thread_id=self.parent,agent_role=self.role)
  self.append("event_msg",type="task_started",turn_id=self.turn)
  self.append("turn_context",turn_id=self.turn,model="gpt-6-luna")
 def append(self,kind,**payload):
  with self.p.open("a",encoding="utf8") as f:f.write(json.dumps({"type":kind,"payload":payload})+"\n")
 def responses(self,first,last):
  for i in range(first,last+1):
   self.append("token_usage_record",turn_id=self.turn,thread_id=self.worker,response_id="r"+str(i))
 def scan(self):
  return g.scan(self.parent,self.worker,self.turn,sessions=self.sessions,state=self.state)
 def hook(self,event="PreToolUse",**more):
  d={"hook_event_name":event,"session_id":self.parent,"agent_id":self.worker,"agent_type":self.role,"turn_id":self.turn,"model":"gpt-6-luna","tool_name":"Bash","tool_input":{"command":"git status"}}
  d.update(more);return g.hook(d,sessions=self.sessions,state=self.state)
 def assess(self,progress,attempts=0,reasoning=False,blocker=None):
  return g.assess(self.scan(),progress,attempts,reasoning,"test-evidence",blocker,state=self.state)
 def test_new_luna_family_keeps_all_three_evidence_guards(self):
  import routing_evidence,watchdog
  self.p.write_text(self.p.read_text(encoding="utf8").replace("gpt-6-luna","gpt-6.3-luna"),encoding="utf8")
  self.responses(1,25)
  self.assertEqual(self.scan()["iterations"],25)
  self.assertEqual(self.hook()["hookSpecificOutput"]["permissionDecision"],"deny")
  self.assertEqual(routing_evidence.count_luna(self.parent,self.role,[self.worker+":"+self.turn],self.sessions)["iterations"],25)
  w=watchdog.Worker(self.worker,self.parent,0,self.turn)
  for row in self.p.read_text(encoding="utf8").splitlines():
   record=json.loads(row);record["timestamp"]="2026-12-10T00:00:00Z";w.apply(record)
  self.assertEqual((w.model,w.responses),("gpt-6.3-luna",25))
  self.assertTrue(w.report(1,30,3)["luna_checkpoint_due"])
  self.append("turn_context",turn_id=self.turn,model="gpt-6.10-luna")
  with self.assertRaises(ValueError):self.scan()
  with self.assertRaises(ValueError):routing_evidence.count_luna(self.parent,self.role,[self.worker+":"+self.turn],self.sessions)
  w.model="gpt-6.3-terra"
  self.assertIsNone(w.report(1,30,3)["luna_checkpoint"])

 def test_25_checkpoint_blocks_and_productive_continues(self):
  self.responses(1,24);self.assertEqual(self.hook(),{})
  self.responses(25,25);self.assertEqual(self.hook()["hookSpecificOutput"]["permissionDecision"],"deny")
  cmd=g.review_command(self.scan())+" --progress progressing --attempts 0 --evidence-ref test-evidence"
  self.assertEqual(self.hook(tool_input={"command":cmd}),{})
  self.assertEqual(self.assess("progressing")["action"],"continue")
  self.assertEqual(self.hook(),{})
  self.responses(26,30);self.assertEqual(self.hook()["hookSpecificOutput"]["permissionDecision"],"deny")
 def test_stalled_30_two_attempts_hydrogen_then_terra(self):
  self.responses(1,25);self.assess("progressing")
  self.responses(26,30);r=self.assess("stalled",2,True);self.assertEqual(r["action"],"escalate")
  self.assertEqual(self.hook()["hookSpecificOutput"]["permissionDecision"],"deny")
  self.append("event_msg",type="task_complete",turn_id=self.turn)
  parent={"hook_event_name":"PreToolUse","session_id":self.parent,"tool_name":"wait_agent","model":"gpt-6-sol"}
  self.assertIn("Hydrogen High",g.hook(parent,sessions=self.sessions,state=self.state)["hookSpecificOutput"]["additionalContext"])
  kw=dict(native_role=self.role,complexity="high",existing_luna=True,luna_iterations=30,last_reviewed_iterations=30,progress_state="stalled",attempts=2,reasoning_blocker=True,ownership_released=True,hydrogen_eligible=True)
  self.assertEqual(o.next_worker(**kw)["model"],"Hydrogen")
  result=o.next_worker(**kw,hydrogen_state="cooldown",hydrogen_tried=True,hydrogen_result="rate_limited",hydrogen_evidence_ref="actual-test-receipt")
  self.assertEqual(result["model"],"Terra")
  g.resolve_handoff(self.parent,self.worker,self.turn,"terra","actual-test-result",state=self.state)
  self.assertEqual(g.pending(self.parent,self.state),[])
 def test_30_one_failure_continues_40_escalates(self):
  self.responses(1,30);self.assertEqual(self.assess("stalled",1,True)["action"],"continue")
  self.responses(31,40);self.assertEqual(self.assess("stalled",1,True)["action"],"escalate")
 def test_ordinary_blocker_never_escalates(self):
  self.responses(1,40);r=self.assess("blocked",0,False,"network");self.assertEqual(r["action"],"external_blocker");self.assertEqual(g.pending(self.parent,self.state),[])
 def test_duplicate_response_not_counted(self):
  self.responses(1,24);self.responses(1,24);self.assertEqual(self.scan()["iterations"],24);self.assertEqual(self.hook(),{})
 def test_non_reasoning_failure_rejected(self):
  self.responses(1,40)
  with self.assertRaises(ValueError):self.assess("stalled",0,False)
 def test_completed_and_no_spurious_escalation(self):
  self.responses(1,40);self.assertEqual(self.assess("completed")["action"],"complete");self.assertEqual(g.pending(self.parent,self.state),[])
 def test_terminal_hook_forces_review_once(self):
  self.responses(1,25);self.assertEqual(self.hook("SubagentStop",stop_hook_active=False)["decision"],"block");self.assertEqual(self.hook("SubagentStop",stop_hook_active=True),{})
 def test_parent_reuse_block(self):
  self.responses(1,40);self.assess("stalled",1,True)
  d={"hook_event_name":"PreToolUse","session_id":self.parent,"tool_name":"collaborationsend_input","tool_input":{"id":self.worker},"model":"gpt-6-sol"}
  self.assertEqual(g.hook(d,sessions=self.sessions,state=self.state)["hookSpecificOutput"]["permissionDecision"],"deny")
 def test_wrong_role_no_effect(self):
  self.responses(1,40)
  with self.assertRaisesRegex(ValueError,"role contradicts exact transcript"):
   self.hook(agent_type="tester")
 def test_wrong_identity(self):
  self.responses(1,40)
  with self.assertRaises(ValueError):g.scan(str(uuid.uuid4()),self.worker,self.turn,sessions=self.sessions,state=self.state)
 def test_partial_record(self):
  self.responses(1,24)
  with self.p.open("ab") as f:f.write(b'{"type":')
  self.assertEqual(self.scan()["iterations"],24)
 def test_explorer_threshold(self):
  # Fresh fixture with independently verified role.
  self.p.unlink();self.role="explorer";self.append("session_meta",id=self.worker,parent_thread_id=self.parent,agent_role=self.role);self.append("event_msg",type="task_started",turn_id=self.turn);self.append("turn_context",turn_id=self.turn,model="gpt-6-luna")
  self.responses(1,20);self.assertEqual(self.hook()["hookSpecificOutput"]["permissionDecision"],"deny");self.assess("progressing");self.responses(21,30);self.assertEqual(self.assess("stalled",1,True)["action"],"escalate")

 def test_pre_tool_infers_role_from_exact_transcript(self):
  self.responses(1,25)
  d={"hook_event_name":"PreToolUse","session_id":self.parent,"agent_id":self.worker,
     "transcript_path":str(self.p),"turn_id":self.turn,"model":"gpt-6-sol",
     "tool_name":"Bash","tool_input":{"command":"git status"}}
  r=g.hook(d,sessions=self.sessions,state=self.state)
  self.assertEqual(r["hookSpecificOutput"]["permissionDecision"],"deny")

 def test_pre_tool_uses_exact_transcript_without_advisory_agent_fields(self):
  self.responses(1,25)
  d={"hook_event_name":"PreToolUse","session_id":self.parent,
     "transcript_path":str(self.p),"turn_id":self.turn,"model":"gpt-6-sol",
     "tool_name":"Bash","tool_input":{"command":"git status"}}
  r=g.hook(d,sessions=self.sessions,state=self.state)
  self.assertEqual(r["hookSpecificOutput"]["permissionDecision"],"deny")

 def test_subagent_stop_uses_child_turn_not_parent_model(self):
  self.responses(1,25)
  d={"hook_event_name":"SubagentStop","session_id":self.parent,
     "agent_id":self.worker,"agent_type":self.role,
     "agent_transcript_path":str(self.p),"model":"gpt-6-sol",
     "stop_hook_active":False}
  r=g.hook(d,sessions=self.sessions,state=self.state)
  self.assertEqual(r["decision"],"block")

if __name__=="__main__":unittest.main(verbosity=2)
