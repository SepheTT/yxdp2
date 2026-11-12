"""Lossless authoring checks with synthetic model responses and fake Redis."""
import json
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from tests.support import test_env as _test_env
from app.core.general_authoring_limits import AUTHORING_MESSAGE_TOO_LONG
from app.schemas.general_authoring import AuthoringTurnRequest, CreateAuthoringSessionRequest, GenerateAuthoringDraftRequest, ExperimentalAgentAuthoringRunCreateRequest
from app.services import general_authoring_session_service as svc
from app.services import runtime_capability_catalog_service as catalog
from app.services.general_authoring_agent_service import AuthoringToolLoop, SkillCandidateTools
from tests.unit.test_general_authoring_session import _store, _seed_session, _skill_snapshot
from tests.unit.test_general_authoring_clarify_refuse import Model, call, draft_rounds


def _contract_candidate(contract):
    candidate = _skill_snapshot()
    spec = candidate["skill_spec"]
    spec.pop("prompt_template")
    spec.update(runtime_mode="deep_agent", execution_protocol="tool_runtime_v1", system_prompt="按用户要求处理输入并输出结果",
                evidence_required=True, bundle_files=[dict(path="references/method.md", content="按用户要求处理输入并输出结果")])
    spec["output_schema"]["result_contract"] = contract
    return candidate


class AuthoringLimitsTests(unittest.TestCase):
    def setUp(self):
        self.store = _store()
        _seed_session(self.store)
        self.route = SimpleNamespace(provider_id="p1", model_id="m1", config_version=22, api_base="", model_name="offline")

    def run_turn(self, model, message, turn="t1"):
        with patch.object(svc, "_assert_route_stable", return_value=self.route), \
             patch.object(svc, "route_provenance", return_value={}), \
             patch.object(catalog, "build_runtime_capability_catalog", return_value=catalog.build_runtime_capability_catalog(None)), \
             patch.object(svc, "_assert_skill_operations_from_catalog", return_value=[]):
            return svc.run_turn(MagicMock(), session_id="gas_test", turn_id=turn, expected_revision=0,
                message=message, user_id="u1", is_admin=False, store=self.store, llm_client=model)

    def test_long_user_and_reply_save_and_restore_verbatim(self):
        message = "最早需求" + "中" * 31990 + "尾部规则"
        reply = "说明" * 3000
        self.run_turn(Model([call("respond_authoring_turn", turn_type="ask", text=reply)]), message)
        result = svc.get_session(MagicMock(), session_id="gas_test", user_id="u1", store=self.store)
        self.assertEqual(result["conversation"][0]["content"], message)
        self.assertEqual(result["conversation"][1]["content"], reply)

    def test_failed_turn_preserves_long_requirement(self):
        message = "要求" * 14000
        result = self.run_turn(Model([call("finalize_skill_candidate", summary="缺少候选")]), message)
        self.assertEqual(result["conversation"][0]["content"], message)
        self.assertIsNone(result["current"])

    def test_successful_draft_preserves_long_requirement(self):
        message = "需求" * 15000
        result = self.run_turn(Model(*draft_rounds()), message)
        self.assertEqual(result["revision"], 1)
        self.assertEqual(result["conversation"][0]["content"], message)

    def test_all_store_paths_keep_more_than_40_entries(self):
        for path in ("commit", "reply", "fail"):
            with self.subTest(path=path):
                store = _store()
                _seed_session(store)
                entries = [{"role": "user", "content": f"需求{i}"} for i in range(41)]
                store.begin_turn(user_id="u1", session_id="gas_test", turn_id="t1", expected_revision=0)
                args = dict(user_id="u1", session_id="gas_test", turn_id="t1", conversation_entries=entries)
                if path == "commit":
                    store.commit_turn(**args, expected_revision=0, candidate=_skill_snapshot(), diff={}, validation={})
                elif path == "reply":
                    store.complete_reply_turn(**args, turn_type="ask")
                else:
                    store.fail_turn(**args, reason_code="candidate_invalid")
                self.assertEqual(store.get_session(user_id="u1", session_id="gas_test")["conversation"], entries)

    def test_under_budget_history_has_no_fixed_entry_limit(self):
        entries = [{"role": "user", "content": f"需求{i}"} for i in range(40)]
        self.assertEqual(svc._model_conversation(entries), entries)

    def test_over_budget_keeps_first_recent_suffix_and_exact_marker(self):
        entries = [{"role": "user" if i % 2 == 0 else "assistant", "content": str(i) + "中" * 8000} for i in range(30)]
        selected = svc._model_conversation(entries, message="本轮要求")
        self.assertEqual(selected, svc._model_conversation(entries, message="本轮要求"))
        self.assertEqual(selected[0], entries[0])
        self.assertEqual(selected[-1], entries[-1])
        omitted = len(entries) - (len(selected) - 1)
        self.assertIn(f"已省略 {omitted} 条（第 2–{omitted + 1} 条）", selected[1]["content"])
        self.assertLessEqual((len(json.dumps(selected, ensure_ascii=False)) + len("本轮要求")) * 0.5, 40000)
        self.assertEqual(len(entries), 30)

    def test_trace_does_not_consume_model_history_budget(self):
        entries = [{"role": "user", "content": "需求", "tool_trace": [{"tool": "x" * 80000}]}]
        self.assertEqual(svc._model_conversation(entries), [{"role": "user", "content": "需求"}])

    def test_validators_return_all_blocking_reasons(self):
        candidate = _skill_snapshot()
        candidate["skill_spec"]["input_schema"]["fields"] = [
            {"key": f"f{i}", "label": "", "type": "text", "required": True} for i in range(45)]
        blocking = svc.validate_skill_candidate(candidate)
        self.assertGreater(len(blocking), 45)
        self.assertTrue(any("fields.44.label" in reason for reason in blocking))
        with patch.object(catalog, "build_runtime_capability_catalog", return_value=catalog.build_runtime_capability_catalog(None)), \
             patch.object(svc, "_assert_skill_operations_from_catalog", return_value=[]):
            self.assertEqual(svc.validate_candidate_for_session(MagicMock(), session={"object_type": "skill"}, candidate=candidate, user_id="u1", is_admin=False), blocking)

    def test_tool_result_delivers_tail_errors_as_complete_json(self):
        errors = [f"错误{i}" + "中" * 250 for i in range(40)]
        model = Model([call("check")], [call("done")])
        agent = AuthoringToolLoop(llm_client=model, resolved=self.route, source_context={})
        schema = {"type": "object", "properties": {}, "additionalProperties": False}
        agent.run(system_prompt="检查", user_message="需求", tool_names=["check", "done"], schemas={"check": schema, "done": schema},
                  executor=lambda name, args: {"ok": True, "blocking": errors} if name == "check" else {"ok": True}, finalize_tool="done")
        self.assertEqual(json.loads(model.seen[1]["messages"][-1]["content"])["blocking"], errors)

    def test_non_check_contract_feedback_tells_model_to_remove_check_fields(self):
        cases = (
            ({"object_collection": "table_objects", "display": {"shown": ["issue"], "counts": ["no_concern"]}}, "result_display_partition_invalid"),
            ({"object_collection": "table_objects"}, "check_items_schema_required"),
            ({"schema_version": "check_items/v1", "object_collection": "table_objects"}, "check_items_collection_invalid"),
            ({"schema_version": "check_items/v1", "checks": []}, "at least 1 item"),
            ({"schema_version": "check_runner/v1", "scopes": [], "result_scope": "issues"}, "check_runner_marker_mismatch"),
            ({"source_rows": {}}, "Field required"),
        )
        for kind in ("file", "text", "json"):
            for extra, error in cases:
                with self.subTest(kind=kind, extra=extra):
                    contract = dict(kind=kind, description="输出结果", **extra)
                    if kind == "json":
                        contract["required_keys"] = ["answer"]
                    candidate = _contract_candidate(contract)
                    tools = SkillCandidateTools(candidate=candidate, operation="create", allowed_resources={}, validate=svc.validate_skill_candidate)
                    before = deepcopy(tools.candidate)
                    result = tools.execute("validate_skill_candidate", {})
                    self.assertFalse(result["valid"])
                    self.assertIn(error, "\n".join(result["blocking"]))
                    hint = result["blocking"][-1]
                    self.assertIn(f"结果类型为 {kind}", hint)
                    self.assertIn("请删除这些字段", hint)
                    self.assertIn("kind、description", hint)
                    for field in extra:
                        self.assertIn(field, hint)
                    if kind == "json":
                        self.assertIn("required_keys（非空）", hint)
                    self.assertEqual(tools.candidate, before)
                    finalized = tools.execute("finalize_skill_candidate", {"summary": "完成"})
                    self.assertFalse(finalized["ok"])
                    self.assertEqual(finalized["blocking"], result["blocking"])
                    for field in extra:
                        del contract[field]
                    tools.execute("set_skill_spec", candidate["skill_spec"])
                    self.assertEqual(tools.execute("validate_skill_candidate", {})["blocking"], [])

    def test_valid_check_and_non_check_contracts_keep_validation_behavior(self):
        from app.services.check_items_contract import table_declaration

        contracts = [dict(kind=kind, description="输出结果") for kind in ("file", "text")]
        contracts += [dict(kind="json", description="输出结果", required_keys=["answer"]),
                      dict(kind="json", description="输出表格", required_keys=["columns", "rows"], export_formats=["xlsx"])]
        for label in ("用药", "医保收费", "检查检验"):
            contracts.append(table_declaration([dict(check_id="check1", label=label, instruction="按用户声明核对对象")], description="输出检查结果"))
        for contract in contracts:
            with self.subTest(kind=contract["kind"], description=contract["description"]):
                candidate = _contract_candidate(contract)
                before = deepcopy(candidate)
                self.assertEqual(svc.validate_skill_candidate(candidate), [])
                self.assertEqual(candidate, before)

    def test_contract_correction_does_not_mask_unrelated_errors(self):
        candidate = _skill_snapshot()
        candidate["skill_spec"]["prompt_template"] = ""
        candidate["skill_spec"]["output_schema"]["result_contract"]["display"] = {}
        blocking = svc.validate_skill_candidate(candidate)
        self.assertTrue(blocking)
        self.assertNotIn("请删除这些字段", "\n".join(blocking))

    def test_file_input_type_error_has_actionable_upload_hint_only_when_rejected(self):
        for field_type in ("file", "unknown", "text"):
            with self.subTest(field_type=field_type):
                candidate = _contract_candidate(dict(kind="file", description="输出文件"))
                candidate["skill_spec"]["input_schema"]["fields"] = [
                    dict(key="source", label="输入", type=field_type, required=True)]
                before = deepcopy(candidate)
                details = []
                errors = svc.validate_skill_candidate(candidate, issue_details=details)
                message = "\n".join(errors)
                self.assertEqual("上传文件不在输入字段里声明" in message, field_type == "file")
                if field_type == "file":
                    self.assertIn("skill_spec.input_schema.fields.0.type: Input should be", message)
                    self.assertIn("/input", message)
                    self.assertIn("kind=file", message)
                    self.assertIn("上传文件不在输入字段里声明", details[0]["message"])
                if field_type == "text":
                    self.assertEqual(errors, [])
                self.assertEqual(candidate, before)

    def test_file_export_error_retains_original_error_and_adds_correction(self):
        for kind in ("file", "text", "json"):
            with self.subTest(kind=kind):
                contract = dict(kind=kind, description="输出结果", export_formats=["xlsx"])
                if kind == "json":
                    contract["required_keys"] = ["columns", "rows"]
                candidate = _contract_candidate(contract)
                before = deepcopy(candidate)
                tools = SkillCandidateTools(candidate=candidate, operation="create", allowed_resources={}, validate=svc.validate_skill_candidate)
                result = tools.execute("validate_skill_candidate", {})
                message = "\n".join(result["blocking"])
                self.assertEqual("kind=file 不带 export_formats" in message, kind == "file")
                if kind == "file":
                    self.assertIn("table export requires json columns and rows", message)
                    self.assertIn("kind=json 加 columns、rows", message)
                    self.assertEqual(tools.execute("finalize_skill_candidate", {"summary": "完成"})["blocking"], result["blocking"])
                if kind == "json":
                    self.assertTrue(result["valid"])
                self.assertEqual(tools.candidate, before)

    def test_diff_preview_total_marker_and_full_recovery(self):
        candidate = _skill_snapshot()
        candidate["workflow_spec"] = {"workflow_definition": {"nodes": [{"id": f"n{i}", "type": "template"} for i in range(240)]}}
        stored = svc.build_diff(None, candidate)
        preview = svc._public_diff(stored)
        self.assertEqual(len(preview["entries"]), 200)
        self.assertTrue(preview["truncated"])
        self.assertEqual(preview["total"], len(stored["entries"]))
        self.assertEqual(preview["entries_all"], stored["entries"])

    def test_trace_storage_full_public_preview_marked(self):
        trace = [{"tool": f"step{i}", "ok": True} for i in range(41)]
        self.store.begin_turn(user_id="u1", session_id="gas_test", turn_id="t1", expected_revision=0)
        self.store.complete_reply_turn(user_id="u1", session_id="gas_test", turn_id="t1", turn_type="ask", conversation_entries=[{"role": "assistant", "content": "问题", "tool_trace": trace}])
        saved = self.store.get_session(user_id="u1", session_id="gas_test")
        self.assertEqual(saved["conversation"][0]["tool_trace"], trace)
        entry = svc._public_session(saved)["conversation"][0]
        self.assertEqual(len(entry["tool_trace"]), 32)
        self.assertEqual(entry["tool_trace_total"], 41)
        self.assertTrue(entry["tool_trace_truncated"])
        self.assertEqual(entry["tool_trace_all"], trace)

    def test_32000_boundary_and_chinese_segmentation_hint(self):
        for n in (31999, 32000, 32001):
            for cls, base, field in (
                (AuthoringTurnRequest, {"turn_id": "t12345678", "expected_revision": 0}, "message"),
                (CreateAuthoringSessionRequest, {"request_id": "r12345678", "object_type": "skill"}, "description"),
                (GenerateAuthoringDraftRequest, {"request_id": "r12345678", "object_type": "skill"}, "description"),
                (ExperimentalAgentAuthoringRunCreateRequest, {"run_id": "r1", "prepare_request_id": "p1", "message_timestamp_ms": 0}, "message"),
            ):
                with self.subTest(n=n, cls=cls.__name__):
                    if n <= 32000:
                        self.assertEqual(getattr(cls(**base, **{field: "中" * n}), field), "中" * n)
                    else:
                        with self.assertRaises(ValueError) as ctx:
                            cls(**base, **{field: "中" * n})
                        self.assertIn(AUTHORING_MESSAGE_TOO_LONG, str(ctx.exception))
        result = self.run_turn(Model("请补充"), "中" * 32000)
        self.assertEqual(len(result["conversation"][0]["content"]), 32000)
        with self.assertRaises(svc.AuthoringError) as ctx:
            self.run_turn(Model("不可调用"), "中" * 32001, turn="t2")
        self.assertEqual(ctx.exception.detail, AUTHORING_MESSAGE_TOO_LONG)

    def test_long_notes_and_reply_no_longer_invalidate_draft(self):
        notes = [f"{i}:" + "说明" * 2000 for i in range(12)]
        result = self.run_turn(Model(draft_rounds()[0], [call("finalize_skill_candidate", summary="说明" * 3000, open_questions=notes)]), "要求")
        self.assertEqual(result["current"]["open_questions"], notes)
        self.assertIn("说明" * 3000, result["conversation"][-1]["content"])

    def test_long_schema_fields_prompts_projected_options_are_lossless(self):
        candidate = _skill_snapshot()
        fields = [{"key": f"f{i}", "label": "名称" * 100, "type": "select", "required": True,
                   "description": "说明" * 500, "options": [{"label": "标签" * 100, "value": "取值" * 200 + str(j)} for j in range(60)]} for i in range(40)]
        candidate["skill_spec"]["input_schema"]["fields"] = fields
        candidate["skill_spec"]["prompt_template"] = "指导" * 10000
        candidate["display_name"] = "名称" * 100
        candidate["description"] = "说明" * 1000
        candidate["environment_requirements"] = [{"name": "PUBLIC_TEXT", "purpose": "说明" * 500, "default": "欢迎" * 2000}]
        self.assertEqual(svc.validate_skill_candidate(candidate), [])
        self.assertEqual(svc._projected_fields(fields), fields)

    def test_secret_and_identifier_constraints_still_reject(self):
        candidate = _skill_snapshot()
        candidate["skill_spec"]["input_schema"]["fields"][0]["key"] = "k" * 65
        self.assertTrue(svc.validate_skill_candidate(candidate))
        candidate = _skill_snapshot()
        candidate["environment_requirements"] = [{"name": "UPSTREAM_API_KEY", "purpose": "秘密"}]
        self.assertTrue(svc.validate_skill_candidate(candidate))

    def test_turn_cost_cap_is_unchanged(self):
        for i in range(20):
            self.run_turn(Model("补充说明"), "需求", turn=f"t{i}")
        with self.assertRaises(svc.AuthoringError) as ctx:
            self.run_turn(Model("不可调用"), "需求", turn="t21")
        self.assertEqual(ctx.exception.reason_code, "authoring_turn_budget_exceeded")

    def test_both_context_builders_use_the_same_budgeted_history(self):
        session = {"operation": "create", "initial_description": "最初的完整目标",
                   "conversation": [{"role": "user", "content": str(i) + "中" * 8000} for i in range(25)]}
        expected = svc._model_conversation(session["conversation"], message="继续")
        skill = json.loads(svc._skill_context_message(session, "继续"))
        workflow = json.loads(svc._workflow_v2_context_message(session, "继续", node_catalog={}, skill_catalog=[], operation_catalog={}))
        for payload in (skill, workflow):
            self.assertEqual(payload["conversation"], expected)
            self.assertEqual(payload["initial_description"], session["initial_description"])
            self.assertEqual(payload["user_request"], "继续")

    def test_api_does_not_hide_the_segmentation_hint(self):
        from fastapi import HTTPException
        from app.api.v1.general_authoring import _raise_session_error
        with self.assertRaises(HTTPException) as ctx:
            _raise_session_error(svc.AuthoringError("candidate_invalid", AUTHORING_MESSAGE_TOO_LONG))
        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.detail, AUTHORING_MESSAGE_TOO_LONG)
