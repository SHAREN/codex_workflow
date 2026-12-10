import pathlib, sys, unittest, tempfile, subprocess, json, time, uuid, os
import contextlib, io
from unittest import mock

ROOT=pathlib.Path(__file__).resolve().parents[1]
RUNTIME=ROOT/"codex_workflow"/"runtime"
sys.path.insert(0,str(RUNTIME))
import orchestration as m
import routing_evidence as ev
file=RUNTIME/"orchestration.py"

class Routing(unittest.TestCase):
 def route(self,**kw):
  return m.next_worker(**dict(dict(ownership_released=True,hydrogen_eligible=True,hydrogen_state="unknown"),**kw))
 def cp(self,role,n,**kw):return self.route(native_role=role,luna_iterations=n,**kw)
 def stall(self,role,n,attempts=1,**kw):
  return self.cp(role,n,**dict(dict(attempts=attempts,reasoning_blocker=True,progress_state="stalled"),**kw))
 def failed(self):return dict(hydrogen_state="failed",hydrogen_result="provider_error",hydrogen_evidence_ref="actual-result-id",hydrogen_tried=True)
 def test_new_routes(self):
  self.assertEqual(self.route(complexity="low")["model"],"Luna")
  self.assertEqual(self.route(complexity="medium")["effort"],"low")
  self.assertEqual(self.route(complexity="high")["effort"],"high")
 def test_new_terra_no_luna_required(self):
  r=self.route(complexity="high",**self.failed())
  self.assertEqual((r["model"],r["admission_kind"]),("Terra","new_medium_high"))
  r=self.route(complexity="medium",hydrogen_eligible=False,hydrogen_ineligible_reason="secret_material_required")
  self.assertEqual((r["model"],r["admission_kind"]),("Terra","new_medium_high"))
 def test_confidentiality_not_fallback(self):
  for state in ("unknown","ineligible","unavailable"):
   r=self.route(complexity="high",hydrogen_state=state,hydrogen_eligible=False,hydrogen_ineligible_reason="sensitive_data")
   self.assertEqual((r["action"],r["reason"]),("review","hydrogen_confidentiality_alone_not_ineligible"))
  self.assertFalse(m.admission(requested="terra_executor",complexity="high",ownership_released=True,hydrogen_ineligible_reason="sensitive_data")["allowed"])
  self.assertEqual(self.route(complexity="high")["model"],"Hydrogen")
  self.assertEqual(self.route(complexity="medium",hydrogen_eligible=False,hydrogen_ineligible_reason="secret_material_required")["model"],"Terra")
  r=subprocess.run([sys.executable,"-B",str(file),"--request","next","--main-model","gpt-6.2-sol","--complexity","high","--hydrogen-state","unknown","--hydrogen-ineligible-reason","sensitive_data","--ownership-released"],capture_output=True,text=True)
  self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(json.loads(r.stdout)["reason"],"hydrogen_confidentiality_alone_not_ineligible")
 def test_no_assumed_unavailability(self):
  for state in ("unavailable","cooldown","failed"):
   self.assertEqual(self.route(hydrogen_state=state)["reason"],"hydrogen_provider_evidence_required")
  self.assertEqual(self.route(hydrogen_tried=True)["reason"],"hydrogen_provider_evidence_required")
  self.assertEqual(self.route(hydrogen_eligible=False,hydrogen_state="unavailable")["reason"],"hydrogen_scope_review_required")
 def test_scope_and_provider_distinct(self):
  self.assertEqual(self.route(hydrogen_state="ineligible",hydrogen_eligible=True)["reason"],"hydrogen_scope_review_required")
  self.assertEqual(self.route(hydrogen_state="ineligible",hydrogen_ineligible_reason="native_only")["model"],"Terra")
  self.assertEqual(self.route(hydrogen_ineligible_reason="sensitive_data")["reason"],"conflicting_hydrogen_scope")
  self.assertEqual(self.route(hydrogen_state="cooldown",hydrogen_result="timeout",hydrogen_evidence_ref="e")["reason"],"hydrogen_provider_state_mismatch")
  self.assertEqual(self.route(hydrogen_state="cooldown",hydrogen_result="cooldown",hydrogen_evidence_ref="actual")["model"],"Terra")
 def test_insufficient_provider_result(self):
  self.assertEqual(self.route(hydrogen_result="insufficient",hydrogen_evidence_ref="review")["model"],"Terra")
  self.assertEqual(self.route(hydrogen_result="insufficient")["action"],"review")
 def test_first_error(self):
  for role in m.AUDITED_LUNA_ROLES:
   self.assertEqual(self.route(native_role=role,attempts=1,reasoning_blocker=True)["action"],"review")
   self.assertEqual(self.stall(role,4)["action"],"continue")
 def test_missing_continuation_counter(self):
  for role in m.AUDITED_LUNA_ROLES:
   self.assertEqual(self.route(native_role=role,existing_luna=True)["reason"],"missing_luna_iteration_evidence")
   self.assertEqual(self.route(native_role=role,progress_state="progressing")["reason"],"missing_luna_iteration_evidence")
 def test_explorer_review(self):
  self.assertEqual(self.cp("explorer",19)["action"],"continue")
  self.assertEqual(self.cp("explorer",20)["action"],"review")
  self.assertEqual(self.cp("explorer",20,progress_state="progressing")["action"],"continue")
  self.assertEqual(self.cp("explorer",40,last_reviewed_iterations=30)["action"],"review")
  self.assertEqual(self.cp("explorer",60,last_reviewed_iterations=40)["checkpoint"],60)
 def test_explorer_escalation(self):
  self.assertNotEqual(self.stall("explorer",29)["action"],"dispatch")
  self.assertEqual(self.stall("explorer",30)["effort"],"high")
  r=self.stall("explorer",30,**self.failed())
  self.assertEqual((r["model"],r["scope"],r["admission_kind"]),("Terra","read_only","luna_repair"))
 def test_executor_review(self):
  self.assertEqual(self.cp("default_executor",24)["action"],"continue")
  self.assertEqual(self.cp("default_executor",25)["action"],"review")
  self.assertEqual(self.cp("default_executor",50,last_reviewed_iterations=40)["action"],"review")
  self.assertEqual(self.cp("default_executor",75,last_reviewed_iterations=50)["checkpoint"],75)
 def test_executor_escalation(self):
  self.assertNotEqual(self.stall("default_executor",29,attempts=2)["action"],"dispatch")
  self.assertNotEqual(self.stall("default_executor",30)["action"],"dispatch")
  self.assertEqual(self.stall("default_executor",30,attempts=2)["model"],"Hydrogen")
  self.assertNotEqual(self.stall("default_executor",39)["action"],"dispatch")
  self.assertEqual(self.stall("default_executor",40)["model"],"Hydrogen")
  r=self.stall("default_executor",40,complexity="low",**self.failed())
  self.assertEqual((r["model"],r["admission_kind"]),("Terra","luna_repair"))
 def test_progress_is_not_stall(self):
  for role in m.AUDITED_LUNA_ROLES:
   r=self.cp(role,150,progress_state="progressing",attempts=3,reasoning_blocker=True)
   self.assertEqual(r["action"],"continue");self.assertTrue(r["same_owner"])
   for kw in (dict(attempts=0,reasoning_blocker=True),dict(attempts=2,reasoning_blocker=False)):
    self.assertNotEqual(self.cp(role,100,progress_state="stalled",**kw)["action"],"dispatch")
 def test_external_blocker_and_owner(self):
  for role in m.AUDITED_LUNA_ROLES:
   self.assertEqual(self.stall(role,50,blocker="network")["action"],"resolve_blocker")
   self.assertEqual(self.stall(role,50,ownership_released=False)["action"],"review")
   self.assertEqual(self.stall(role,50,premium_active=True,**self.failed())["action"],"blocked")
 def test_native_boundaries(self):
  for role in ("tester","archivist"):
   self.assertEqual(self.route(native_role=role)["model"],"Luna")
  self.assertEqual(self.route(route="light")["model"],"Luna")
  self.assertEqual(self.route(substantive=False)["model"],"Luna")
  self.assertEqual(self.route(native_role="explorer",hydrogen_home_pc=True,hydrogen_home_pc_write=True)["action"],"review")
  self.assertEqual(self.route(hydrogen_home_pc=True,hydrogen_home_pc_write=True)["scope"],"home_pc_bounded_edits")
 def test_direct_admission_guard(self):
  base=dict(requested="terra_executor",ownership_released=True,complexity="medium",reasoning_blocker=True,attempts=1,progress_state="stalled",hydrogen_ineligible_reason="native_only")
  self.assertFalse(m.admission(**base)["allowed"])
  self.assertFalse(m.admission(**base,luna_iterations=30)["allowed"])
  self.assertTrue(m.admission(**base,luna_iterations=40)["allowed"])
  self.assertFalse(m.admission(**dict(base,progress_state="progressing"),luna_iterations=80)["allowed"])
  self.assertFalse(m.admission(requested="terra_executor",ownership_released=True,complexity="medium",hydrogen_state="failed")["allowed"])
 def test_premium_budgets_and_continuation(self):
  self.assertEqual(self.stall("default_executor",50,terra_used=True,**self.failed())["action"],"blocked")
  self.assertEqual(self.route(terra_used=True,terra_unresolved=True,reasoning_blocker=True,attempts=2)["model"],"Sol")
  r=self.route(terra_used=True,continuation=True)
  self.assertEqual((r["model"],r["admission_kind"]),("Terra","continuation"))
 def test_bad_counts(self):
  with self.assertRaises(ValueError):self.cp("explorer",20,last_reviewed_iterations=21)
  with self.assertRaises(ValueError):self.cp("explorer",-1)
  self.assertEqual(self.route(no_progress_calls=50,no_progress_minutes=20)["reason"],"missing_luna_iteration_evidence")
 def test_cli_no_invented_outage(self):
  r=subprocess.run([sys.executable,"-B",str(file),"--request","next","--main-model","gpt-6.2-sol","--native-role","default_executor","--complexity","high","--hydrogen-state","unavailable","--ownership-released"],capture_output=True,text=True)
  self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(json.loads(r.stdout)["action"],"review")
 def test_cli_legacy_alias(self):
  r=subprocess.run([sys.executable,"-B",str(file),"--request","next","--main-model","gpt-6.2-sol","--native-role","explorer","--complexity","low","--hydrogen-state","ineligible","--ownership-released"],capture_output=True,text=True)
  self.assertEqual(json.loads(r.stdout)["model"],"Luna")

class HydrogenSwitch(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory()
  self.path=pathlib.Path(self.tmp.name)/"settings.json"
  self.patch=mock.patch.object(m,"SETTINGS_PATH",self.path)
  self.patch.start()
 def tearDown(self):
  self.patch.stop();self.tmp.cleanup()
 def cli(self,*args):
  output=io.StringIO()
  with mock.patch.object(sys,"argv",["orchestration.py",*args]),contextlib.redirect_stdout(output):
   code=m.main()
  return code,json.loads(output.getvalue())
 def test_cli_saved_switch_is_used_for_native_routing(self):
  self.assertEqual(self.cli("--hydrogen","status")[1]["hydrogen_enabled"],True)
  self.assertFalse(self.path.exists())
  self.path.write_text('{"keep": 7}',encoding="utf-8")
  self.assertEqual(self.cli("--hydrogen","disabled")[0],0)
  self.assertEqual(json.loads(self.path.read_text()),{"keep":7,"hydrogen_enabled":False})
  with mock.patch("model_family.apply_cap",side_effect=lambda decision,*args,**kw:decision):
   code,result=self.cli("--request","next","--complexity","high","--ownership-released",
                        "--hydrogen-eligible","--hydrogen-result","disabled","--hydrogen-evidence-ref","actual-disabled-result",
                        "--main-model","gpt-6.2-astra")
  self.assertEqual((code,result["model"],result["hydrogen_disposition"]),(0,"Terra","disabled_by_user"))
  self.cli("--hydrogen","enabled")
  with mock.patch("model_family.apply_cap",side_effect=lambda decision,*args,**kw:decision):
   code,result=self.cli("--request","next","--complexity","high","--ownership-released","--hydrogen-eligible")
  self.assertEqual((code,result["model"]),(0,"Hydrogen"))
 def test_disabled_admission_needs_no_provider_receipt(self):
  for eligible in (False,True):
   result=m.admission(requested="terra_executor",complexity="medium",ownership_released=True,
                      hydrogen_enabled=False,hydrogen_eligible=eligible)
   self.assertTrue(result["allowed"])
   self.assertEqual(result["hydrogen_disposition"],"disabled_by_user")
  result=m.next_worker(complexity="high",ownership_released=True,hydrogen_eligible=True,
                       hydrogen_result="disabled",hydrogen_evidence_ref="actual-disabled-result")
  self.assertEqual((result["action"],result["reason"]),
                   ("review","hydrogen_disabled_result_requires_settings_review"))
 def test_disabled_preserves_luna_checkpoints_and_premium_gates(self):
  base=dict(hydrogen_enabled=False,ownership_released=True)
  self.assertEqual(m.next_worker(complexity="low",**base)["model"],"Luna")
  self.assertEqual(m.next_worker(native_role="tester",**base)["model"],"Luna")
  self.assertEqual(m.next_worker(complexity="high",hydrogen_enabled=False)["reason"],"release_overlapping_ownership")
  self.assertEqual(m.next_worker(complexity="high",premium_active=True,**base)["action"],"blocked")
  self.assertEqual(m.next_worker(complexity="high",terra_used=True,**base)["action"],"blocked")
  evidence=dict(existing_luna=True,luna_iterations=30,attempts=1,reasoning_blocker=True,progress_state="stalled")
  self.assertNotEqual(m.next_worker(**base,**evidence)["action"],"dispatch")
  evidence["luna_iterations"]=40
  self.assertEqual(m.next_worker(**base,**evidence)["model"],"Terra")
 def test_invalid_settings_never_dispatch(self):
  for content in ('{bad','[]','{"hydrogen_enabled":"false"}'):
   self.path.write_text(content,encoding="utf-8")
   code,result=self.cli("--request","next","--complexity","high","--ownership-released")
   self.assertEqual((code,result["reason"]),(2,"workflow_settings_invalid"))
   self.assertFalse(result["allowed"])

class Evidence(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=pathlib.Path(self.tmp.name)
  self.parent,self.worker,self.t1,self.t2=[str(uuid.uuid4()) for _ in range(4)]
  p=self.root/"2026"/"12"/"05";p.mkdir(parents=True)
  self.p=p/("rollout-"+self.worker+".jsonl")
  def record(kind,q):return {"type":kind,"payload":q}
  self.records=[record("session_meta",{"id":self.worker,"parent_thread_id":self.parent,"agent_role":"default_executor"})]
  for t,n in [(self.t1,3),(self.t2,2)]:
   self.records.extend([record("event_msg",{"type":"task_started","turn_id":t}),record("turn_context",{"turn_id":t,"model":"gpt-6-luna"})])
   for x in range(n):
    q={"thread_id":self.worker,"turn_id":t,"response_id":t+str(x)}
    self.records.extend([record("token_usage_record",q),record("token_usage_record",q)])
  self.save()
 def tearDown(self):self.tmp.cleanup()
 def save(self):self.p.write_text("".join(json.dumps(x)+"\n" for x in self.records),encoding="utf-8")
 def count(self,*turns,**kw):return ev.count_luna(kw.get("parent",self.parent),kw.get("role","default_executor"),[self.worker+":"+t for t in turns],self.root)
 def test_exact_dedup(self):
  self.assertEqual(self.count(self.t1)["iterations"],3);self.assertEqual(self.count(self.t1,self.t2)["iterations"],5)
 def test_reject_wrong_parent_role_turn(self):
  for args in ((self.t1,dict(parent=str(uuid.uuid4()))),(self.t1,dict(role="explorer")),(str(uuid.uuid4()),{})):
   with self.assertRaises(ev.EvidenceError):self.count(args[0],**args[1])
  with self.assertRaises(ev.EvidenceError):self.count(self.t1,self.t1)
 def test_reject_model_mismatch(self):
  self.records[2]["payload"]["model"]="gpt-6.1-terra";self.save()
  with self.assertRaises(ev.EvidenceError):self.count(self.t1)
 def test_receipt_identity_and_expiry(self):
  rid=str(uuid.uuid4());d=self.root/"receipts";d.mkdir()
  p=d/(rid+".json");data={"schema":1,"receipt_id":rid,"task_key":"unit:task","provider":"antigravity_vps","status":"rate_limited","effort":"high","created_ms":int(time.time()*1000),"submitted":True}
  p.write_text(json.dumps(data))
  self.assertEqual(ev.load_receipt("unit:task",rid,self.root)["status"],"rate_limited")
  with self.assertRaises(ev.EvidenceError):ev.load_receipt("different",rid,self.root)
  data["created_ms"]-=90000000;p.write_text(json.dumps(data))
  with self.assertRaises(ev.EvidenceError):ev.load_receipt("unit:task",rid,self.root)
if __name__=="__main__":unittest.main(verbosity=2)
