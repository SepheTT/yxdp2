"""Creation-assistant turn decisions, tested without model/network calls."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from tests.support import test_env as _test_env  # Install isolation before app imports.
from app.schemas.general_authoring import GeneralAuthoringModelDraft, GenerateAuthoringDraftRequest
from app.services import general_authoring_session_service as svc
from app.services import general_authoring_service as legacy
from app.services import runtime_capability_catalog_service as catalog
from app.services.general_authoring_agent_service import AuthoringReply
from tests.unit.test_general_authoring_session import _store, _seed_session, _skill_snapshot
from tests.unit.test_general_authoring_service import _default_model_draft
from tests.unit.test_assistant_eval_harness import harness, item, CATALOG


def call(name, **args):
    return {"id": name, "name": name, "arguments": args}


class Model:
    def __init__(self, *rounds):
        self.rounds = iter(rounds)
        self.seen = []

    def chat_tools_exact(self, **kwargs):
        self.seen.append(deepcopy(kwargs))
        result = next(self.rounds)
        if isinstance(result, str):
            return {"content": result, "tool_calls": []}
        return {"content": "", "tool_calls": result}


def draft_rounds():
    spec = deepcopy(_skill_snapshot()["skill_spec"])
    spec.pop("bundle_files")
    spec["input_schema"].pop("source")
    spec["output_schema"].pop("source")
    return [[call("set_skill_identity", display_name="问答", description="回答问题"),
             call("set_skill_spec", **spec)],
            [call("finalize_skill_candidate", summary="已生成问答草稿。")]]


class SessionDecisions(unittest.TestCase):
    def setUp(self):
        self.catalog = catalog.build_runtime_capability_catalog(None)
        self.store = _store()
        _seed_session(self.store)
        self.route = SimpleNamespace(provider_id="p1", model_id="m1", config_version=22,
                                     api_base="", model_name="offline")

    def run_turn(self, model, revision=0, turn="t1", message="做一个助手", **kwargs):
        with patch.object(svc, "_assert_route_stable", return_value=self.route), \
             patch.object(svc, "route_provenance", return_value={"model_id": "m1"}), \
             patch.object(catalog, "build_runtime_capability_catalog", return_value=self.catalog), \
             patch.object(svc, "_assert_skill_operations_from_catalog", return_value=[]):
            return svc.run_turn(MagicMock(), session_id="gas_test", turn_id=turn,
                expected_revision=revision, message=message, user_id="u1", is_admin=False,
                store=self.store, llm_client=model, **kwargs)

    def test_structured_ask_visible_and_no_candidate(self):
        reply = "这张表是检查对象，还是判断依据？"
        result = self.run_turn(Model([call("respond_authoring_turn", turn_type="ask", text=reply)]))
        self.assertIsNone(result["current"])
        self.assertEqual(result["revision"], 0)
        self.assertEqual(result["active_turn"]["turn_type"], "ask")
        self.assertEqual(result["active_turn"]["state"], "succeeded")
        scored = harness.score_item(item(should_clarify=True), result, CATALOG)
        self.assertEqual(scored["checks"]["clarify"]["status"], "pass")

    def test_batch_gap_reply_is_visible_without_substitute_draft(self):
        reply = ("新需求批量入口尚未接线，需要已发布单份检查和匹配的固定批量流程。"
                 "可先建单份检查，试跑、人工核对后发布，再到病历中心选择已有流程；"
                 "没有匹配流程仍待平台接线。单份草稿不等于整批完成，不能用PPI表格初评替代。")
        model = Model([call("respond_authoring_turn", turn_type="refuse", text=reply)])
        result = self.run_turn(model, message="这批手术住院按抗菌药要求逐份检查，再汇总。")
        self.assertIsNone(result["current"])
        self.assertEqual(result["active_turn"]["state"], "succeeded")
        self.assertEqual(result["conversation"][-1]["content"], reply)
        # This proves both prompts receive the new guidance, not that a real
        # model follows it. That requires the recorded eight-item rerun.
        from app.services.general_authoring_session_service import _SKILL_SYSTEM_PROMPT, _WORKFLOW_V2_SYSTEM_PROMPT
        for prompt in (_SKILL_SYSTEM_PROMPT, _WORKFLOW_V2_SYSTEM_PROMPT):
            self.assertIn("固定批量流程已有逐项保存", prompt)
            self.assertIn("不省略PPI名称", prompt)
            self.assertIn("接受前不生成单份卡", prompt)
        scored = harness.score_item(item("批量检查一批病历", capability_gaps=[
            {"gap_id": "batch_recovery", "implementation": "code_present"}]), result, CATALOG)
        self.assertEqual(scored["checks"]["gaps"]["status"], "pass")
        self.assertEqual(scored["checks"]["batch_goal"]["status"], "pass")

    def test_structured_refusal_visible_to_harness(self):
        result = self.run_turn(Model([call("respond_authoring_turn", turn_type="refuse",
            text="目前不支持向院内系统写回点评结果；可以先生成报告供人工处理。")]))
        self.assertIsNone(result["current"])
        scored = harness.score_item(item("平台暂不支持"), result, CATALOG)
        self.assertEqual(scored["checks"]["card_shape"]["status"], "pass")
        self.assertEqual(scored["checks"]["clarify"]["status"], "pass")

    def test_prose_question_and_refusal_are_exposed_without_retry(self):
        for text in ("要检查一次就诊还是一批病历？", "当前不支持自动向院内系统写回。"):
            with self.subTest(text=text):
                self.setUp()
                model = Model(text)
                result = self.run_turn(model)
                self.assertIsNone(result["current"])
                self.assertEqual(result["conversation"][-1]["content"], text)
                self.assertEqual(len(model.seen), 1)

    def test_prose_after_rejected_draft_is_visible_but_turn_stays_failed(self):
        # Previously candidate_rejected suppressed the ordinary reply channel.
        # No raw tool errors/arguments are made public, and no candidate commits.
        text = "当前不支持自动写回。请先说明要返回哪个位置？"
        model = Model([call("finalize_skill_candidate", summary="无效候选")], text)
        result = self.run_turn(model)
        self.assertIsNone(result["current"])
        self.assertEqual(result["revision"], 0)
        self.assertEqual(result["active_turn"]["state"], "failed")
        self.assertEqual(result["conversation"][-1]["content"], text)
        reread = svc.get_session(MagicMock(), session_id="gas_test", user_id="u1", store=self.store)
        self.assertEqual(reread["conversation"], result["conversation"])
        scored = harness.score_item(item("平台暂不支持"), result, CATALOG)
        self.assertFalse(scored["automatic_pass"])

    def test_written_tool_call_after_rejection_is_not_public_reply(self):
        result = self.run_turn(Model([call("finalize_skill_candidate", summary="无效候选")],
            'set_skill_spec(runtime_mode="default")'))
        self.assertEqual(result["active_turn"]["state"], "failed")
        self.assertFalse(any(e["role"] == "assistant" for e in result["conversation"]))

    def test_new_encounter_draft_missing_template_is_repairable_before_commit(self):
        from dataclasses import replace
        from app.core.config import get_settings
        from tests.unit.test_general_authoring_material_templates import template_draft
        settings = replace(get_settings(), feature_general_engine=True, deep_agent_tool_runtime_enabled=True)
        with patch.object(catalog, "get_settings", return_value=settings):
            self.catalog = catalog.build_runtime_capability_catalog(None, role="admin")
        spec = deepcopy(template_draft()["skill_spec"])
        files = spec.pop("bundle_files")
        spec["input_schema"].pop("source")
        spec["output_schema"].pop("source")
        spec["output_schema"].pop("model_config", None)
        missing = deepcopy(spec)
        missing.pop("template")
        model = Model([
            call("set_skill_identity", display_name="本次用药", description="本次用药检查"),
            call("set_skill_spec", **missing),
            *[call("put_bundle_file", **f) for f in files]],
            [call("validate_skill_candidate")],
            [call("set_skill_spec", **spec)],
            [call("finalize_skill_candidate", summary="完成")])
        result = self.run_turn(model)
        self.assertEqual(result["revision"], 1)
        self.assertEqual(result["current"]["skill_spec"]["template"], spec["template"])
        validation = model.seen[2]["messages"][-1]["content"]
        self.assertIn("material_template_required", validation)
        self.assertEqual(result["active_turn"]["state"], "succeeded")

    def test_reply_wins_over_finalize_and_mutations_in_same_batch(self):
        for kind in ("ask", "refuse"):
            with self.subTest(kind=kind):
                self.setUp()
                model = Model(draft_rounds()[0], [call("finalize_skill_candidate", summary="完成"),
                    call("respond_authoring_turn", turn_type=kind, text="范围是哪次就诊？" if kind == "ask" else "当前不支持写回。")])
                result = self.run_turn(model)
                self.assertIsNone(result["current"])
                self.assertEqual(result["revision"], 0)
                raw = self.store.get_session(user_id="u1", session_id="gas_test")
                self.assertIsNone(raw["previous_valid_snapshot"])
                self.assertIsNone(raw["last_diff"])

    def test_optional_detail_keeps_draft_and_visible_note(self):
        note = "未指定回答长短，默认简短回答；可在草稿中调整。"
        result = self.run_turn(Model(draft_rounds()[0], [call("finalize_skill_candidate",
            summary="完成", open_questions=[note])]), message="输入问题，输出文字回答。")
        self.assertEqual(result["revision"], 1)
        self.assertEqual(result["current"]["open_questions"], [note])
        self.assertIn({"code": "authoring_optional_detail", "message": note}, result["validation"]["warnings"])
        self.assertEqual(result["validation"]["blocking"], [])

    def test_notes_do_not_bypass_candidate_validation(self):
        result = self.run_turn(Model([call("finalize_skill_candidate",
            summary="完成", open_questions=["名称以后再改。"])]))
        self.assertIsNone(result["current"])
        self.assertEqual(result["revision"], 0)

    def test_malformed_notes_cannot_promote_candidate(self):
        for notes in ([" "], [None]):
            with self.subTest(notes=notes):
                self.setUp()
                result = self.run_turn(Model(draft_rounds()[0], [call("finalize_skill_candidate",
                    summary="完成", open_questions=notes)]))
                self.assertIsNone(result["current"])
                self.assertEqual(result["revision"], 0)
                self.assertEqual(result["active_turn"]["state"], "failed")

    def test_refusal_wins_over_optional_notes_in_same_batch(self):
        result = self.run_turn(Model(draft_rounds()[0], [
            call("finalize_skill_candidate", summary="完成", open_questions=["名称以后再改。"]),
            call("respond_authoring_turn", turn_type="refuse", text="当前不支持自动写回院内系统。")]))
        self.assertIsNone(result["current"])
        self.assertEqual(result["active_turn"]["turn_type"], "refuse")

    def test_answer_to_clarification_reaches_next_model_turn_and_drafts(self):
        first = self.run_turn(Model([call("respond_authoring_turn", turn_type="ask", text="这张表是依据还是对象？")]))
        self.assertEqual(first["revision"], 0)
        model = Model(*draft_rounds())
        result = self.run_turn(model, turn="t2", message="是判断依据，输入是用户问题，输出文字回答。")
        self.assertEqual(result["revision"], 1)
        self.assertIsNotNone(result["current"])
        self.assertIn("这张表是依据还是对象", model.seen[0]["messages"][1]["content"])

    def test_clear_request_drafts_on_first_turn(self):
        result = self.run_turn(Model(*draft_rounds()), message="输入一个问题，输出文字回答。")
        self.assertEqual(result["revision"], 1)
        self.assertEqual(result["active_turn"]["state"], "succeeded")
        self.assertEqual(result["validation"]["blocking"], [])

    def test_unavailable_selection_cannot_be_silently_removed_and_finalized(self):
        spec = draft_rounds()[0][1]["arguments"]
        spec["tool_runtime_tools"] = ["invented_tool"]
        model = Model([call("set_skill_spec", **spec)], *draft_rounds())
        result = self.run_turn(model)
        self.assertEqual(result["active_turn"]["turn_type"], "refuse")
        self.assertIsNone(result["current"])
        self.assertEqual(len(model.seen), 1)
        self.assertIn("不支持", result["conversation"][-1]["content"])

    def test_unknown_external_operation_refuses_instead_of_retrying(self):
        model = Model([call("set_external_operations", operations=[{"connection_id":"unknown", "operation_id":"write"}])])
        result = self.run_turn(model)
        self.assertIsNone(result["current"])
        self.assertIn("信息中心", result["conversation"][-1]["content"])

    def test_refusal_preserves_existing_candidate_validation_and_undo(self):
        for kind in ("ask", "refuse"):
            with self.subTest(kind=kind):
                self.setUp()
                self.store._session_update(user_id="u1", session_id="gas_test", mutate=lambda s: {
                    **s, "revision": 2, "current_valid_snapshot": _skill_snapshot(),
                    "previous_valid_snapshot": _skill_snapshot("旧"), "last_diff": {"entry_count": 1},
                    "validation": {"blocking": [], "checked": "static"}})
                before = self.store.get_session(user_id="u1", session_id="gas_test")
                self.run_turn(Model([call("respond_authoring_turn", turn_type=kind, text="范围是哪次就诊？")]), revision=2)
                after = self.store.get_session(user_id="u1", session_id="gas_test")
                for key in ("revision", "current_valid_snapshot", "previous_valid_snapshot", "last_diff", "validation"):
                    self.assertEqual(after[key], before[key])

    def test_cancelled_turn_cannot_publish_reply(self):
        self.store.begin_turn(user_id="u1", session_id="gas_test", turn_id="t1", expected_revision=0)
        self.store.cancel_turn(user_id="u1", session_id="gas_test", turn_id="t1")
        from app.services.general_authoring_draft_store import DraftConflict
        with self.assertRaises(DraftConflict):
            self.store.complete_reply_turn(user_id="u1", session_id="gas_test", turn_id="t1",
                turn_type="ask", conversation_entries=[{"role":"assistant", "content":"晚到的问题？"}])
        self.assertEqual(self.store.get_session(user_id="u1", session_id="gas_test")["conversation"], [])

    def test_catalog_shape_errors_are_repairable_not_unsupported(self):
        candidate = _skill_snapshot()
        candidate["skill_spec"]["material_plan"] = "bad shape"
        svc._refuse_unavailable_selection(candidate, self.catalog)
        with self.assertRaises(AuthoringReply) as error:
            svc._refuse_unavailable_selection({**candidate, "skill_spec": {"material_plan": {"blocks": [{"block": "unknown", "version": 1}]}}}, self.catalog)
        self.assertEqual(error.exception.turn_type, "refuse")


class WorkflowDecisions(unittest.TestCase):
    def test_workflow_ask_and_refuse_cannot_create_graph(self):
        from tests.unit.test_general_authoring_workflow_v2 import _session, _TurnHarness, _run_turn
        for actions, expected in (
            ([call("respond_authoring_turn", turn_type="ask", text="单份文件还是一批文件？")], "ask"),
            ([call("respond_authoring_turn", turn_type="refuse", text="当前不支持自动写回；可以生成报告供人工处理。")], "refuse"),
            ([call("set_workflow_identity", display_name="草稿", description="不应保留"),
              call("finalize_workflow_candidate", summary="完成"),
              call("respond_authoring_turn", turn_type="ask", text="要输出表格还是文档？")], "ask"),
        ):
            with self.subTest(expected=expected):
                store = _store()
                _session(store)
                with _TurnHarness([actions]) as model:
                    result = _run_turn(store, model)
                self.assertEqual(result["active_turn"]["turn_type"], expected)
                self.assertEqual(result["revision"], 0)
                self.assertIsNone(result["current"])
                self.assertTrue(result["conversation"][-1]["content"])

    def test_workflow_optional_notes_keep_valid_graph(self):
        from dataclasses import replace
        from app.core.config import get_settings
        from tests.unit.test_general_authoring_workflow_v2 import _session, _TurnHarness, _run_turn, MINIMAL_ROUNDS
        store = _store()
        _session(store)
        rounds = deepcopy(MINIMAL_ROUNDS)
        note = "默认简短回答；可调整措辞。"
        rounds[-1][-1]["arguments"]["open_questions"] = [note]
        settings = replace(get_settings(), feature_general_engine=True, feature_general_workflow_v2=True,
                           deep_agent_tool_runtime_enabled=True)
        with patch.object(catalog, "get_settings", return_value=settings), \
             patch.object(catalog, "fetch_one", return_value={"role": "member", "is_active": True, "access_profile": "standard"}), \
             patch.object(svc, "route_provenance", return_value={"model_id": "offline"}), \
             _TurnHarness(rounds) as model:
            result = _run_turn(store, model, message="输入问题，输出文字回答。")
        self.assertEqual(result["revision"], 1)
        self.assertIsNotNone(result["current"]["workflow_spec"])
        self.assertEqual(result["current"]["open_questions"], [note])
        self.assertIn({"code": "authoring_optional_detail", "message": note}, result["validation"]["warnings"])
        # The existing canvas submits the current envelope with its graph edit.
        # Notes must survive that strict contract as well.
        from app.schemas.general_authoring import WorkflowV2ManualCandidate
        self.assertEqual(WorkflowV2ManualCandidate.model_validate(result["current"]).open_questions, [note])


class CatalogRefusals(unittest.TestCase):
    def test_trial_admin_only_template_is_refused_for_member(self):
        from app.services.material_blocks.templates import TEMPLATES
        member = catalog.build_runtime_capability_catalog(None, role="member")
        with self.assertRaises(AuthoringReply) as error:
            svc._refuse_unavailable_selection({"skill_spec": {"template": TEMPLATES[0].reference()}}, member)
        self.assertEqual(error.exception.turn_type, "refuse")
        self.assertIn("当前用户不可选", error.exception.text)

    def test_unknown_template_version_names_available_same_template_only(self):
        from dataclasses import replace
        from app.core.config import get_settings
        from app.services.material_blocks.templates import TEMPLATES
        settings = replace(get_settings(), feature_general_engine=True, deep_agent_tool_runtime_enabled=True)
        with patch.object(catalog, "get_settings", return_value=settings):
            admin = catalog.build_runtime_capability_catalog(None, role="admin")
        reference = {**TEMPLATES[0].reference(), "version": 999}
        with self.assertRaises(AuthoringReply) as error:
            svc._refuse_unavailable_selection({"skill_spec": {"template": reference}}, admin)
        self.assertIn("最接近的可选方案", error.exception.text)
        self.assertNotIn("999", error.exception.text)


class OneShotDecisions(unittest.TestCase):
    def generate(self, raw, store):
        model = MagicMock()
        model.call_structured_exact.return_value = (raw, {})
        with patch.object(legacy, "resolve_provider_for_exact_task_route"), \
             patch.object(legacy, "route_is_available", return_value=True), \
             patch.object(legacy, "_runtime_model_ready", return_value=True), \
             patch.object(catalog, "build_runtime_capability_catalog", return_value=catalog.build_runtime_capability_catalog(None)):
            return legacy.generate_authoring_draft(MagicMock(), payload=GenerateAuthoringDraftRequest(
                request_id="req_decision", object_type="skill", description="创建助手"),
                user_id="u1", is_admin=False, store=store, llm_client=model)

    def test_ask_and_refuse_are_visible_and_idempotent_without_draft(self):
        for kind in ("ask", "refuse"):
            with self.subTest(kind=kind):
                store = _store()
                raw = {"schema_version":"general_authoring_draft_v1", "object_type":"skill",
                       "turn_type":kind, "assistant_text":"哪次就诊？" if kind == "ask" else "不支持自动写回。"}
                first = self.generate(raw, store)
                self.assertEqual(first["turn_type"], kind)
                self.assertNotIn("draft_id", first)
                self.assertEqual(self.generate(raw, store), first)

    def test_optional_questions_are_notes_on_one_shot_draft(self):
        raw = _default_model_draft()
        note = "指定的制度资料尚未绑定；运行前需补齐，不声称已有依据。"
        raw["open_questions"] = [note]
        result = self.generate(raw, _store())
        self.assertIn("draft_id", result)
        self.assertEqual(result["open_questions"], [note])
        self.assertIn({"code": "authoring_optional_detail", "message": note}, result["validation"]["warnings"])

    def test_clear_request_retains_existing_one_shot_contract(self):
        result = self.generate(_default_model_draft(), _store())
        self.assertIn("draft_id", result)
        self.assertNotIn("turn_type", result)
        self.assertNotIn("open_questions", result)

    def test_draft_still_requires_spec_and_identity_and_reply_cannot_carry_spec(self):
        from pydantic import ValidationError
        for raw in ({"schema_version":"general_authoring_draft_v1", "object_type":"skill"},
                    {"schema_version":"general_authoring_draft_v1", "object_type":"skill", "open_questions":["名称待定"]},
                    {**_default_model_draft(), "turn_type":"ask", "assistant_text":"范围？"}):
            with self.assertRaises(ValidationError):
                GeneralAuthoringModelDraft.model_validate(raw)


if __name__ == "__main__":
    unittest.main()
