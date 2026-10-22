"""Identity/authority checks. Full native delivery is exercised in the evidence harness."""
import copy
import unittest
from unittest.mock import patch
from app.services import agent_composable_parent_boundary_service as parent
from app.services import agent_controlled_excerpt_tool_service as tool
from app.services.agent_runtime_contracts import canonical_sha256


class ParentBoundaryTests(unittest.TestCase):
    def setUp(self):
        from backend.tests.unit.test_composable_delivery_boundary import DeliveryStateTransitions
        f = DeliveryStateTransitions().fixture()
        self.inv = copy.deepcopy(f.invocation)
        self.inv.update(host_current_round=1, tool_name="document_source_quote", invocation_id="first")
        self.inv["frozen_target_json"].update(composable_parent_boundary_version=parent.VERSION,
            composable_parent_runtime_contract={"max_model_attempts": 48},
            execution_request="根据该共识回答，并写一段不含医疗事实的会议通知，也查另一份资料，交给某 Skill 整理。")
        self.rows=[]
        self.patches=[patch.object(parent, "_rows", side_effect=lambda *a:self.rows),
            patch.object(parent, "fetch_all", return_value=[]),
            patch.object(tool, "_completion_preflight_secret", return_value=b"offline-boundary-test")]
        for p in self.patches:p.start();self.addCleanup(p.stop)
        state={"request_scope":[0,8], "local_task_start_index":0}
        local={"phase":"query", "status":"success", "local_completion":True,
            "publication_result":{"publication":{"status":"clarification_required","publication_hash":"hash", "body_markdown":"请指定资料"}},
            "evidence_result_ref":"evidence_result_1", "_host_state":state,"_host_state_hash":canonical_sha256(state)}
        self.local=parent.attach(object(), self.inv, local)
        self.rows=[self.row(self.local,"first")]
        self.inv["invocation_id"]="decision";self.inv["host_current_round"]=2

    def row(self, result, id):
        return {"status":"succeeded","effect_committed":True,"invocation_id":id,
            "tool_name":"document_source_quote","result_json":result}

    def args(self, choice="deliver", kind="none", quote="", refs=None):
        return {"action":"completion_review","completion_token":self.local["parent_boundary"]["completion_token"],
            "boundary_decision":choice,"continuation":{"kind":kind,"request_quote":quote,"required_result_refs":refs or []}}

    def test_deliver_is_native_terminal_not_answered_label(self):
        r=parent.execute(object(), self.inv, self.args())
        self.assertEqual("terminate",r["control"]);self.assertEqual("",r["output"])
        self.assertNotIn("answer_outcome",r)

    def test_independent_phrase_not_whole_sentence_can_continue_without_tools(self):
        r=parent.execute(object(),self.inv,self.args("continue","ordinary_text","写一段不含医疗事实的会议通知"))
        self.assertEqual("continue",r["control"]);self.assertEqual([],r["parent_decision"]["allowed_tools"])
        self.rows.append(self.row(r,"decision"))
        for name in ("execute_command","web_search","list_skills","run_skill"):
            with self.assertRaisesRegex(ValueError,"tool_not_offered"):
                parent.enforce(object(),{**self.inv,"tool_name":name,"args_json":{}})

    def test_missing_dependency_ends_with_real_partial_status(self):
        r=parent.execute(object(),self.inv,self.args("continue","skill","交给某 Skill 整理",["evidence_result_1"]))
        self.assertEqual("terminate",r["control"])
        self.assertEqual("dependency_not_delivered",r["parent_decision"]["host_limit_reason"])
        self.assertIn("尚未完成",r["parent_unfinished_status"])

    def test_binding_drift_round_attempt_request_and_result(self):
        for kind in ("round","attempt","request","result","signature"):
            with self.subTest(kind=kind):
                inv=copy.deepcopy(self.inv);rows=copy.deepcopy(self.rows);args=self.args()
                if kind=="round":inv["host_current_round"]+=1
                if kind=="attempt":inv["attempt_id"]="another"
                if kind=="signature":args["completion_token"]+="x"
                if kind in {"request","result"}:
                    b=rows[0]["result_json"]["parent_boundary"]
                    b["user_request" if kind=="request" else "result_state_hash"]="changed"
                with patch.object(parent,"_rows",return_value=rows),self.assertRaises(ValueError):
                    parent.execute(object(),inv,args)

    def test_restart_uses_persisted_receipt_and_replay_cannot_decide_again(self):
        result=parent.execute(object(),copy.deepcopy(self.inv),self.args())
        self.rows.append(self.row(result,"decision"))
        with self.assertRaisesRegex(ValueError,"not_pending"):
            parent.execute(object(),self.inv,self.args())

    def test_exact_closed_goal_cannot_be_relabeled_ordinary(self):
        request=self.inv["frozen_target_json"]["execution_request"]
        with self.assertRaisesRegex(ValueError,"closed_goal_replay"):
            parent.execute(object(),self.inv,self.args("continue","ordinary_text",request[:8]))

    def test_file_calculation_can_continue_after_a_source_miss(self):
        self.inv["frozen_target_json"].update(execution_request="统计上传文件", runtime_file_ids=["file"])
        execution = {"invocation_id": "calculation", "receipt_id": "calculation-receipt", "tool_name": "execute_command",
            "status": "succeeded", "effect_committed": True, "result_json": {"ok": True, "exit_code": 0,
                "stdout": "count=2,total=30", "sandbox_input_files": [{"file_id": "file", "path": "/input/data.csv"}]}}
        self.rows = [execution]
        local = {k:v for k,v in self.local.items() if k != "parent_boundary"}
        self.local = parent.attach(object(), {**self.inv, "host_current_round": 1}, local)
        self.rows.append(self.row(self.local, "first"))
        if self.inv["frozen_target_json"]["composable_parent_boundary_version"] == parent.CURRENT_VERSION:
            projection = self.inv["host_context"]
            projection["dispatched_parent_boundary_hash"] = canonical_sha256(self.local["parent_boundary"])
            projection["dispatched_parent_completion_token"] = self.local["parent_boundary"]["completion_token"]
            projection["context_hash"] = canonical_sha256({k:v for k,v in projection.items() if k != "context_hash"})
        self.assertEqual(self.local["parent_boundary"]["sandbox_execution_results"][0]["receipt_id"], "calculation-receipt")
        result = parent.execute(object(), self.inv, self.args("continue", "ordinary_text", "统计上传文件"))
        self.assertEqual(result["control"], "continue")
        self.assertEqual(result["parent_decision"]["allowed_tools"], [])

    def test_other_evidence_phrase_grants_only_qfo_and_binds_first_action(self):
        r=parent.execute(object(),self.inv,self.args("continue","evidence","查另一份资料"))
        self.rows.append(self.row(r,"decision"))
        inv={**self.inv,"invocation_id":"new-query","host_current_round":3,"args_json":{"action":"query","query_text":"查另一份资料"}}
        parent.enforce(object(),inv)
        self.assertEqual("查另一份资料",inv["_host_boundary_new_request"])
        with self.assertRaisesRegex(ValueError,"evidence_scope_invalid"):
            parent.enforce(object(),{**inv,"args_json":{"action":"query","query_text":"renamed goal"}})

    def test_parent_capacity_cannot_be_refreshed_by_continue(self):
        self.inv["host_current_round"]=47
        inv={**self.inv,"host_current_round":46}
        self.local=parent.attach(object(),inv,{k:v for k,v in self.local.items() if k!="parent_boundary"})
        self.rows=[self.row(self.local,"first")]
        r=parent.execute(object(),self.inv,self.args("continue","ordinary_text","写一段不含医疗事实的会议通知"))
        self.assertEqual("terminate",r["control"])
        self.assertEqual("parent_capacity_reserved",r["parent_decision"]["host_limit_reason"])

class DispatchedParentBoundaryTests(ParentBoundaryTests):
    def setUp(self):
        super().setUp()
        self.inv['frozen_target_json']['composable_parent_boundary_version']=parent.CURRENT_VERSION
        self.rows=[]
        local={k:v for k,v in self.local.items() if k!='parent_boundary'}
        local['_host_state']={k:v for k,v in local['_host_state'].items() if k!='parent_boundary'}
        local['_host_state_hash']=canonical_sha256(local['_host_state'])
        self.local=parent.attach(object(),{**self.inv,'host_current_round':1,'invocation_id':'first'},local)
        self.rows=[self.row(self.local,'first')]
        b=self.local['parent_boundary']
        from backend.tests.unit.test_composable_delivery_boundary import DeliveryStateTransitions
        projection=copy.deepcopy(DeliveryStateTransitions().fixture().invocation['host_context'])
        projection.update(schema_version='agent-terminal-input-budget/v4',
            dispatched_parent_boundary_hash=canonical_sha256(b),dispatched_parent_completion_token=b['completion_token'],
            dispatched_model_audit_call_id='audit-exact',dispatched_model_logical_call_id='logical-exact')
        projection['context_hash']=canonical_sha256({k:v for k,v in projection.items() if k!='context_hash'})
        self.inv['host_context']=projection
        self.audit={'logical_call_id':'logical-exact','source_kind':'agent_runtime_run','source_id':self.inv['run_id'],'error_kind':None}
        p=patch('app.core.database.fetch_one',side_effect=lambda *a:self.audit);p.start();self.addCleanup(p.stop)

    def args(self,*a,**kw):
        value=super().args(*a,**kw);value.pop('completion_token');return value

    def test_binding_drift_round_attempt_request_and_result(self):
        # inherited cases use model-token mutation; this version forbids that field entirely.
        for field,value in [('host_current_round',3),('attempt_id','other'),('run_id','other'),('resource_id','other'),('subject_user_id','other')]:
            with self.subTest(field=field),self.assertRaises(ValueError):
                parent.execute(object(),{**self.inv,field:value},self.args())
        for field in ['dispatched_parent_completion_token','dispatched_parent_boundary_hash','dispatched_model_logical_call_id']:
            inv=copy.deepcopy(self.inv);inv['host_context'][field]='wrong'
            inv['host_context']['context_hash']=canonical_sha256({k:v for k,v in inv['host_context'].items() if k!='context_hash'})
            with self.subTest(field=field),self.assertRaises(ValueError):parent.execute(object(),inv,self.args())
        with self.assertRaises(ValueError):parent.execute(object(),self.inv,{**self.args(),'completion_token':self.local['parent_boundary']['completion_token']})

    def test_parent_capacity_cannot_be_refreshed_by_continue(self):
        # Capacity is already covered with v1; a v2 snapshot from an old round cannot be refreshed.
        with self.assertRaises(ValueError):parent.execute(object(),{**self.inv,'host_current_round':47},self.args())

    def test_wrong_model_receipt_cannot_borrow_current_pending_token(self):
        for field,value in [('source_id','other-run'),('logical_call_id','old-request'),('error_kind','transport_error')]:
            old=copy.deepcopy(self.audit);self.audit[field]=value
            with self.assertRaisesRegex(ValueError,'model_receipt_mismatch'):parent.execute(object(),self.inv,self.args())
            self.audit=old
