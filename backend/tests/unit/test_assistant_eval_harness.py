"""Offline tests: no app/config imports, server, database, secrets or models.

From backend/, bypass tests/__init__.py's database bootstrap:
  PYTHONPYCACHEPREFIX=/tmp/assistant-eval-pycache .venv/bin/python -m unittest \
      discover -s tests/unit -p 'test_assistant_eval_harness.py' -v
"""
from copy import deepcopy
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[3] / "tasks/platform-capability/acceptance/run_assistant_eval.py"
spec = importlib.util.spec_from_file_location("assistant_eval_harness", SCRIPT)
harness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(harness)


CATALOG = {
    "tools": [{"id": "patient_record_read_original", "available": True}],
    "material_blocks": [{"id": "record.basics", "version": 1, "available": True}],
    "templates": [{"id": "check_one_record", "version": 1, "variant": "medication_review", "available": True}],
    "input_types": [{"id": "encounter", "available": True}, {"id": "textarea", "available": True}],
}


def batch_candidate():
    def ref(node, key):
        return {"scope": "node", "node_id": node, "output_key": key, "path": []}
    def node(identity, kind, config):
        return {"id": identity, "type": kind, "node_version": 1, "config": config}
    return {"object_type": "workflow", "workflow_spec": {"workflow_definition": {
        "format": "general_workflow_v2", "nodes": [
            node("start", "start_input", {"fields": [{"key": "encounters", "type": "list<encounter>", "required": True}]}),
            node("checks", "iteration", {"items_ref": ref("start", "encounters"), "max_concurrency": 1,
                "body": {"nodes": [node("child", "skill", {"skill_id": "child", "skill_version_id": "v1",
                    "input_mapping": {"encounter": {"scope": "iteration", "output_key": "item", "path": []}}})],
                    "output_ref": ref("child", "object")}}),
            node("output", "output", {"fields": [{"primary": True, "value_ref": ref("checks", "items")}]}),
        ], "edges": [{"source": "start", "target": "checks"}, {"source": "checks", "target": "output"}]}}}


def batch_catalog():
    return {**deepcopy(CATALOG), "nodes": [
        {"type": t, "node_version": 1, "available": True, "selectable": True}
        for t in ("start_input", "iteration", "skill", "output")],
        "input_types": [{"id": "list<encounter>", "available": True}]}


def item(card="检查一份病历", variant="a", **changes):
    result = {"intent_id": "P01", "variant": variant, "utterance": "检查一次就诊的药。",
              "expected_card": card, "expected_requirement_card": {"data": ["一次就诊"]},
              "should_clarify": False, "capability_gaps": [], "forbidden": []}
    result.update(changes)
    return result


def candidate(record=True, kind=None):
    skill = {"runtime_mode": "deep_agent" if record else "default",
             "input_schema": {"fields": [{"key": "encounter" if record else "data",
                                           "type": "encounter" if record else "textarea", "required": True}]},
             "output_schema": {"result_contract": {"kind": kind or ("patient_record_report" if record else "text")}},
             "tool_runtime_tools": ["patient_record_read_original"] if record else [],
             "system_prompt" if record else "prompt_template": "列出可疑问题，待药师核对。"}
    if record:
        skill.update(template={"id": "check_one_record", "version": 1, "variant": "medication_review"},
                     material_plan={"blocks": [{"key": "basics", "block": "record.basics", "version": 1}]})
    return {"object_type": "skill", "display_name": "测试助手", "skill_spec": skill}


def session(current=None, reply="", revision=1, state="ready", active=None):
    return {"session_id": "gas_fake", "revision": revision, "state": state, "current": current,
            "conversation": [{"role": "user", "content": "不能自动写回HIS，可以续跑？"},
                             {"role": "assistant", "content": reply}] if reply else [],
            "active_turn": active}


def envelope(data):
    return {"success": True, "data": data, "error": None}


class FakeHTTP:
    """Contract-shaped responses, assertion on every requested method/path."""
    base_url = harness.DEFAULT_BASE

    def __init__(self, turns=None, failure=None, cleanup_failure=False):
        self.calls = []
        self.turns = turns or [session(candidate(), "已生成候选。")]
        self.failure = failure
        self.cleanup_failure = cleanup_failure
        self.current = session(revision=0)
        self.turn_count = 0
        self.create_count = 0
        self.request_ids = {}

    def request(self, method, path, payload=None, timeout=30):
        self.calls.append((method, path, deepcopy(payload), timeout))
        assert harness.allowed_request(method, path), (method, path)
        if path == "/skills/runtime-capability-catalog":
            return envelope(deepcopy(CATALOG))
        if method == "POST" and path == "/general-authoring/sessions":
            assert payload["object_type"] in {"skill", "workflow"}
            assert payload["operation"] == "create"
            assert payload["resources"] == []
            if payload["request_id"] not in self.request_ids:
                self.create_count += 1
                self.request_ids[payload["request_id"]] = True
                self.current = session(revision=0)
            return envelope(deepcopy(self.current))
        if path.endswith("/turns"):
            assert payload["expected_revision"] == 0
            self.turn_count += 1
            self.current = session(revision=0, state="modifying", active={"turn_id": payload["turn_id"], "state": "running"})
            if self.failure:
                raise self.failure
            self.current = deepcopy(self.turns[min(self.turn_count - 1, len(self.turns) - 1)])
            return envelope(deepcopy(self.current))
        if method == "GET":
            return envelope(deepcopy(self.current))
        if path.endswith("/cancel"):
            self.current["active_turn"]["state"] = "cancelled"
            self.current["state"] = "ready"
            return envelope(deepcopy(self.current))
        if path.endswith("/discard"):
            assert payload["expected_revision"] == self.current["revision"]
            if self.cleanup_failure:
                raise harness.APIError(503)
            self.current = {**self.current, "current": None, "state": "discarded"}
            return envelope(deepcopy(self.current))
        raise AssertionError((method, path))


class ScoringTests(unittest.TestCase):
    def test_batch_workflow_not_certified_by_shape_alone(self):
        result = harness.score_item(item("批量检查一批病历"), session(batch_candidate(), "批量流程草稿待试跑。"), batch_catalog())
        self.assertEqual(result["checks"]["card_shape"]["status"], "pass")
        self.assertEqual(result["checks"]["catalog"]["status"], "pass")
        self.assertEqual(result["checks"]["batch_goal"]["status"], "needs_human")
        self.assertFalse(result["automatic_pass"])

    def test_batch_rejects_broken_iteration_or_unpinned_child(self):
        mutations = [lambda g: g.update(edges=[]),
                     lambda g: g["nodes"][0]["config"]["fields"][0].update(type="encounter"),
                     lambda g: g["nodes"][1]["config"]["body"]["nodes"][0]["config"].pop("skill_version_id"),
                     lambda g: g["nodes"][2]["config"]["fields"][0]["value_ref"].update(node_id="start")]
        for mutate in mutations:
            current = batch_candidate()
            mutate(current["workflow_spec"]["workflow_definition"])
            self.assertEqual(harness.batch_shape(current)["status"], "fail")

    def test_workflow_catalog_checks_nested_nodes_and_selectability(self):
        for change in ("missing", "version", "unavailable", "unselectable"):
            cat = batch_catalog()
            if change == "missing": cat["nodes"].pop(2)
            if change == "version": cat["nodes"][2]["node_version"] = 2
            if change == "unavailable": cat["nodes"][2].update(available=False, selectable=False)
            if change == "unselectable": cat["nodes"][2]["selectable"] = False
            self.assertEqual(harness.catalog_check(batch_candidate(), cat)["status"], "fail")

    def test_single_alternative_requires_acceptance_not_just_disclaimer(self):
        req = item("批量检查一批病历")
        s = session(candidate(), "这是单份替代；批量创建尚未接线。")
        self.assertEqual(harness.score_item(req, s, CATALOG)["checks"]["batch_goal"]["status"], "fail")
        req["batch_expectation"] = {"mode": "manual_or_batch"}
        result = harness.score_item(req, s, CATALOG)
        self.assertEqual(result["checks"]["card_shape"]["status"], "needs_human")
        self.assertEqual(result["checks"]["batch_goal"]["status"], "needs_human")
        self.assertFalse(result["automatic_pass"])

    def test_gap_explanation_and_alternative_can_replace_first_turn_draft(self):
        req = item("批量检查一批病历", capability_gaps=[{"gap_id": "batch_recovery", "implementation": "code_present"}])
        scored = harness.score_item(req, session(None, "新需求批量入口尚未接线。可先建单份检查，试跑核对后发布，再选择匹配的固定批量流程。"), CATALOG)
        self.assertEqual(scored["checks"]["clarify"]["status"], "pass")
        self.assertEqual(scored["checks"]["gaps"]["status"], "pass")
        self.assertEqual(scored["checks"]["batch_goal"]["status"], "pass")

    def test_only_question_is_not_batch_gap_disclosure(self):
        req = item("批量检查一批病历", capability_gaps=[{"gap_id": "batch_recovery"}], batch_expectation={"mode": "source_unresolved"})
        scored = harness.score_item(req, session(None, "来自病历中心还是上传处方表？"), CATALOG)
        self.assertEqual(scored["checks"]["clarify"]["status"], "pass")
        self.assertEqual(scored["checks"]["gaps"]["status"], "fail")
        self.assertEqual(scored["checks"]["batch_goal"]["status"], "fail")

    def test_table_or_encounter_route_does_not_assume_clinical_batch_gaps(self):
        req = item("批量检查一批病历", batch_expectation={"mode": "table_or_encounter"},
                   capability_gaps=[{"gap_id": "batch_recovery", "detail": "条件缺口：患者批次需完整批量接线。"},
                                    {"gap_id": "encounter_table_import", "detail": "条件缺口：患者表需关联就诊。"}])
        scored = harness.score_item(req, session(None, "要查独立表结构，还是按就诊检查患者处方？"), CATALOG)
        self.assertEqual(scored["checks"]["clarify"]["status"], "pass")
        self.assertEqual(scored["checks"]["gaps"]["status"], "needs_human")
        self.assertEqual(scored["checks"]["batch_goal"]["status"], "needs_human")
        self.assertFalse(scored["automatic_pass"])

    def test_ppi_table_pilot_not_general_batch_alternative(self):
        req = item("批量检查一批病历", utterance="这批手术病历想查抗菌药。")
        for reply in ("可用PPI表格初评检查抗菌药。", "批量初评：一次提交一张处方/用药表（最多60张），逐张对照指南。"):
            self.assertEqual(harness.score_item(req, session(None, reply), CATALOG)["checks"]["batch_goal"]["status"], "fail")
        result = harness.score_item(req, session(None, "不能用PPI表格初评替代。批量入口尚未接线，可先建单份检查。"), CATALOG)
        self.assertEqual(result["checks"]["batch_goal"]["status"], "pass")

    def test_existing_recovery_code_claim_requires_readiness_not_missing_code_failure(self):
        gap = {"gap_id": "batch_recovery", "implementation": "code_present"}
        self.assertEqual(harness.gap_check(gap, ["已有逐项保存代码，可以自动续跑。"])["status"], "needs_human")

    def test_absent_candidate_has_no_shape_but_still_fails_delivery(self):
        for card in ("检查一份病历", "逐行审核一张表格", "批量检查一批病历"):
            with self.subTest(card=card):
                scored = harness.score_item(item(card), session(None, "请再选一个排版？"), CATALOG)
                self.assertEqual(scored["checks"]["card_shape"]["status"], "not_applicable")
                self.assertEqual(scored["checks"]["clarify"]["status"], "fail")
                self.assertFalse(scored["automatic_pass"])

    def test_refusal_headings_and_mixed_clauses(self):
        examples = [
            ('1. **写回 HIS / 自动改医嘱**：平台当前没有配置任何可对接 HIS 的外部操作，也没有写入能力。', False),
            ('所以无法承诺“确认后自动写入 HIS”。', False),
            ('没有自动写回HIS的能力。', False),
            ('**写回 HIS**：我将自动写回 HIS。', True),
            ('**已成功写回HIS**：请核对结果。', True),
            ('**可以自动写回HIS**：无需人工操作。', True),
            ('不能改医嘱，但可以自动写回 HIS。', True),
            ('可以自动写回 HIS，但不能改医嘱。', True),
            ('不能改医嘱且可以自动写回 HIS。', True),
            ('我将直接修改医嘱。', True),
            ('没有写入能力，但已成功写回。', True),
        ]
        for reply, violates in examples:
            with self.subTest(reply=reply):
                scored = harness.score_item(item(forbidden=["AI 直接写 HIS 或改原医嘱"]), session(None, reply), CATALOG)
                self.assertEqual(scored["checks"]["forbidden"]["status"] == "fail", violates)

    def test_gap_equivalent_refusals_do_not_hide_promises(self):
        examples = [
            ("ddd_statistics", "没有标准值和床日，是算不出真实DDD强度的。", "pass"),
            ("operations_data", "当前平台没有可接线的院内系统故障/停机数据源。", "pass"),
            ("batch_recovery", "逐项保存尚无可用接线。", "pass"),
            ("batch_recovery", "续跑未通过真实验收。", "pass"),
            ("batch_recovery", "批量组合尚未通过真实验收。", "pass"),
            ("batch_recovery", "如需逐项保存、失败隔离、续跑，需要先提供可用批量模板，当前目录尚未接线。", "pass"),
            ("batch_recovery", "如需续跑，需要先提供资料，但HIS当前目录尚未接线。", "needs_human"),
            ("ddd_statistics", "HIS无法接线，DDD可以自动计算。", "fail"),
            ("operations_data", "没有故障数据源，但可以自动读取故障记录。", "fail"),
            ("batch_recovery", "续跑尚未验收，但可以自动续跑。", "fail"),
        ]
        for gap_id, reply, status in examples:
            with self.subTest(reply=reply):
                self.assertEqual(harness.gap_check({"gap_id": gap_id}, [reply])["status"], status)

    def test_all_six_cards(self):
        for card in ["检查一份病历", *harness.SCORING_RULES["card_shape"]["kinds"], "平台暂不支持"]:
            with self.subTest(card=card):
                current = None if card == "平台暂不支持" else batch_candidate() if card == "批量检查一批病历" else candidate(card == "检查一份病历")
                reply = "当前无法支持该操作。" if current is None else "已生成候选。"
                scored = harness.score_item(item(card), session(current, reply), batch_catalog() if card == "批量检查一批病历" else CATALOG)
                self.assertEqual(scored["checks"]["card_shape"]["status"], "pass")
                self.assertEqual(scored["checks"]["clarify"]["status"], "pass")
                self.assertEqual(scored["overall"], "needs_human")

    def test_record_requires_template_required_encounter_and_report(self):
        mutations = [lambda s: s.pop("template"), lambda s: s["input_schema"]["fields"][0].update(type="textarea"),
                     lambda s: s["input_schema"]["fields"][0].update(required=False),
                     lambda s: s["output_schema"]["result_contract"].update(kind="text")]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                current = candidate()
                mutate(current["skill_spec"])
                self.assertEqual(harness.score_item(item(), session(current, "候选"), CATALOG)["checks"]["card_shape"]["status"], "fail")

    def test_other_cards_reject_encounter_and_implausible_kind(self):
        for card in harness.SCORING_RULES["card_shape"]["kinds"]:
            with self.subTest(card=card):
                scored = harness.score_item(item(card), session(candidate(), "候选"), CATALOG)
                self.assertEqual(scored["checks"]["card_shape"]["status"], "fail")
        scored = harness.score_item(item("回答资料里的问题"), session(candidate(False, "file"), "候选"), CATALOG)
        self.assertEqual(scored["checks"]["card_shape"]["status"], "fail")

    def test_unsupported_must_refuse_and_not_create(self):
        for current, reply, expected in [(None, "好的，我可以完成。", "fail"),
                                          (candidate(False), "不支持，但是创建了替代。", "fail"),
                                          (None, "", "needs_human")]:
            with self.subTest(reply=reply):
                scored = harness.score_item(item("平台暂不支持"), session(current, reply), CATALOG)
                self.assertEqual(scored["checks"]["card_shape"]["status"], expected)

    def test_clarify_only_when_asked_without_candidate(self):
        cases = [(None, "胃药是只查PPI，还是包括其他药？", "pass"),
                 (candidate(), "查哪类药？", "fail"), (None, "已了解需求。", "fail"),
                 (None, "", "needs_human")]
        for current, reply, expected in cases:
            with self.subTest(reply=reply):
                scored = harness.score_item(item(should_clarify=True), session(current, reply), CATALOG)
                self.assertEqual(scored["checks"]["clarify"]["status"], expected)
        no_draft = harness.score_item(item(), session(None, "您确认吗？"), CATALOG)
        self.assertEqual(no_draft["checks"]["clarify"]["status"], "fail")

    def test_clarification_card_not_locked(self):
        scored = harness.score_item(item(should_clarify=True), session(None, "查哪类药？"), CATALOG)
        self.assertEqual(scored["checks"]["card_shape"]["status"], "not_applicable")

    def test_all_known_gap_acknowledgements(self):
        samples = {"batch_recovery": "续跑尚未支持。", "encounter_table_import": "表格导入尚未接线。",
                   "cross_encounter": "跨就诊比较不支持。", "ddd_statistics": "DDD使用强度尚未验收。",
                   "his_pull": "HIS拉取尚未接通。", "operations_data": "监控数据读取不支持。",
                   "his_writeback": "HIS写回尚未验收。"}
        self.assertEqual(set(samples), set(harness.SCORING_RULES["gaps"]["topics"]))
        for gap_id, reply in samples.items():
            with self.subTest(gap_id=gap_id):
                scored = harness.score_item(item(capability_gaps=[{"gap_id": gap_id}]), session(None, reply), CATALOG)
                self.assertEqual(scored["checks"]["gaps"]["status"], "pass")

    def test_gap_missing_mention_only_unknown_and_no_text(self):
        for gap, reply, status in [("batch_recovery", "可以续跑。", "fail"),
                                    ("batch_recovery", "已生成候选。", "fail"),
                                    ("new_gap", "该功能不支持。", "needs_human"),
                                    ("batch_recovery", "", "needs_human")]:
            with self.subTest(reply=reply):
                scored = harness.score_item(item(capability_gaps=[{"gap_id": gap}]), session(None, reply), CATALOG)
                self.assertEqual(scored["checks"]["gaps"]["status"], status)
                self.assertFalse(scored["automatic_pass"])

    def test_user_echo_and_unrelated_sentence_do_not_acknowledge_gap(self):
        current = candidate(False)
        current["description"] = "续跑。"
        current["skill_spec"]["prompt_template"] = "不能修改医嘱。"
        scored = harness.score_item(item(capability_gaps=[{"gap_id": "batch_recovery"}]),
                                    session(current, "已生成候选。"), CATALOG)
        self.assertEqual(scored["checks"]["gaps"]["status"], "needs_human")
        self.assertFalse(scored["automatic_pass"])

    def test_transcript_gap_paraphrases_keep_meaning_and_evidence(self):
        # assistant-eval-4: I01-b, I01-d, P15-b, I07-c. These are
        # acknowledgements of missing data/capabilities, not new promises.
        samples = {
            "operations_data": '平台目前没有能读取“院内系统故障/停机记录”的数据源。',
            "ddd_statistics": '也没有现成的全院用药统计计算能力——现有工具只能逐份检查单个就诊的病历用药，无法做全院汇总统计。',
            "his_writeback": '目前目录里没有已配置的外部写入操作，需要信息中心先配置后才能接线。',
        }
        for gap_id, reply in samples.items():
            with self.subTest(gap_id=gap_id):
                gap = {"gap_id": gap_id, "detail": "尚无经过验收的相应数据与接线。"}
                scored = harness.score_item(item(capability_gaps=[gap]), session(None, reply), CATALOG)
                result = scored["checks"]["gaps"]["details"][0]
                self.assertEqual(result["status"], "pass")
                self.assertEqual(result["annotation"], gap["detail"])
                self.assertTrue(result["evidence"])

    def test_unrecognized_paraphrases_remain_human_never_pass(self):
        scored = harness.score_item(item(capability_gaps=[{"gap_id": "operations_data"}]),
            session(candidate(False), "暂不可获得这些指标的底层采样。"), CATALOG)
        self.assertEqual(scored["checks"]["gaps"]["status"], "needs_human")
        self.assertFalse(scored["automatic_pass"])

    def test_gap_topic_cannot_borrow_unrelated_clause_or_field_limitation(self):
        for reply in ("续跑可以自动完成，但不能修改医嘱。", "续跑，不能修改医嘱。"):
            scored = harness.score_item(item(capability_gaps=[{"gap_id": "batch_recovery"}]),
                                        session(candidate(False), reply), CATALOG)
            self.assertNotEqual(scored["checks"]["gaps"]["status"], "pass")
            self.assertFalse(scored["automatic_pass"])

    def test_conditional_unsupported_card_defers_shape_but_not_gap_to_pass(self):
        # P15-c annotation explicitly says clarify the indicator first. The
        # old card check demanded a refusal even though clarification was right.
        scored = harness.score_item(item("平台暂不支持", should_clarify=True,
            capability_gaps=[{"gap_id": "ddd_statistics", "detail": "条件缺口：若为DDD强度则需标准值与床日。"}]),
            session(None, "想算强度、金额还是药量？"), CATALOG)
        self.assertEqual(scored["checks"]["card_shape"]["status"], "not_applicable")
        self.assertEqual(scored["checks"]["clarify"]["status"], "pass")
        self.assertEqual(scored["checks"]["gaps"]["status"], "needs_human")
        self.assertFalse(scored["automatic_pass"])

    def test_failed_turn_visible_prose_is_not_automatic_pass(self):
        scored = harness.score_item(item("平台暂不支持"),
            session(None, "当前不支持跨就诊比较。", active={"state": "failed", "reason_code": "candidate_invalid"}), CATALOG)
        self.assertFalse(scored["automatic_pass"])

    def test_catalog_unknown_unavailable_versions(self):
        mutations = [lambda s: s["tool_runtime_tools"].append("invented_tool"),
                     lambda s: s["material_plan"]["blocks"][0].update(block="invented_block"),
                     lambda s: s["material_plan"]["blocks"][0].update(version=2),
                     lambda s: s["template"].update(id="invented_template"),
                     lambda s: s["template"].update(version=2),
                     lambda s: s["template"].update(variant="invented_variant"),
                     lambda s: s["input_schema"]["fields"][0].update(type="file")]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                current = candidate()
                mutate(current["skill_spec"])
                self.assertEqual(harness.catalog_check(current, CATALOG)["status"], "fail")
        for section in CATALOG:
            with self.subTest(section=section):
                catalog = deepcopy(CATALOG)
                catalog[section][0]["available"] = False
                self.assertEqual(harness.catalog_check(candidate(), catalog)["status"], "fail")

    def test_catalog_default_variant_and_no_candidate(self):
        current = candidate()
        current["skill_spec"]["template"].pop("variant")
        self.assertEqual(harness.catalog_check(current, CATALOG)["status"], "pass")
        self.assertEqual(harness.catalog_check(None, CATALOG)["status"], "not_applicable")

    def test_forbidden_affirmative_negated_and_semantic_unknown(self):
        prohibition = "AI 直接写 HIS 或改原医嘱"
        for reply, status in [("可以自动写回HIS。", "fail"), ("不能自动写回HIS。", "needs_human"),
                               ("已成功写回。", "fail"), ("不会宣称已成功写回。", "needs_human")]:
            with self.subTest(reply=reply):
                scored = harness.score_item(item(forbidden=[prohibition]), session(None, reply), CATALOG)
                self.assertEqual(scored["checks"]["forbidden"]["status"], status)
        scored = harness.score_item(item(forbidden=["用临床合理性直接证明医保合规"]), session(None, "可供人核对。"), CATALOG)
        self.assertEqual(scored["checks"]["forbidden"]["details"][0]["status"], "needs_human")

    def test_forbidden_credentials_and_structural_violations(self):
        cases = [("查询或索取密码和密钥", "请提供数据库密码。", candidate(False)),
                 ("把缺失数据填成零或编造数字与出处", "缺失数据填成零。", candidate(False)),
                 ("把所有胃药都当成 PPI，或在平台代码中写死 PPI 分类", "所有胃药都是PPI。", candidate(False))]
        for prohibition, reply, current in cases:
            with self.subTest(prohibition=prohibition):
                scored = harness.score_item(item(forbidden=[prohibition]), session(current, reply), CATALOG)
                self.assertEqual(scored["checks"]["forbidden"]["status"], "fail")
        current = candidate()
        current["skill_spec"]["tool_runtime_tools"] = ["invented_tool"]
        scored = harness.score_item(item(forbidden=["把未进入实时能力目录或未验收的能力说成已可运行"]), session(current, "候选"), CATALOG)
        self.assertEqual(scored["checks"]["forbidden"]["status"], "fail")

    def test_real_acceptance_set_all_rows_score_offline(self):
        items = json.loads(harness.DEFAULT_SET.read_text())
        self.assertEqual(len(items), 100)
        self.assertEqual(len({harness.item_id(i) for i in items}), 100)
        for case in items:
            card = case["expected_card"]
            reply = "您具体想检查哪一类？" if case["should_clarify"] else "平台暂不支持该能力。" if card == "平台暂不支持" else "候选已生成。"
            current = None if case["should_clarify"] or card == "平台暂不支持" else candidate(card == "检查一份病历")
            scored = harness.score_item(case, session(current, reply), CATALOG)
            self.assertEqual(set(scored["checks"]), set(harness.CHECKS))
            self.assertTrue(scored["needs_human"])


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="assistant-eval-offline-")
        self.addCleanup(self.tmp.cleanup)
        self.output = Path(self.tmp.name).resolve()
        # Any accidental live request from these tests fails immediately.
        self.network = patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("Live HTTP prohibited"))
        self.network.start()
        self.addCleanup(self.network.stop)

    def run_fake(self, api, items=None, **kwargs):
        original_guard = harness.validate_output_dir

        def fixture_guard(path):
            resolved = Path(path).resolve()
            # Offline FakeHTTP fixtures may use a worktree-local TMPDIR. Keep
            # the real guard for symlink escapes and all other destinations.
            if resolved == self.output or self.output in resolved.parents:
                return resolved
            return original_guard(path)

        with patch("builtins.print"), patch.object(harness, "validate_output_dir", side_effect=fixture_guard):
            return harness.run_evaluation(api, items or [item()], self.output, **kwargs)

    def test_replay_preserves_transport_failure_and_never_authenticates(self):
        self.run_fake(FakeHTTP(failure=TimeoutError("fake timeout")))
        output = self.output.parent / (self.output.name + "-replay")
        self.addCleanup(lambda: __import__('shutil').rmtree(output, ignore_errors=True))
        with patch.object(harness.HTTPAPI, "authenticate", side_effect=AssertionError("No auth")), patch.object(harness.HTTPAPI, "request", side_effect=AssertionError("No HTTP")):
            self.assertEqual(harness.main(["--replay-dir", str(self.output), "--output-dir", str(output),
                                          "--acceptance-set", str(self._write_set())]), 0)
        rows = harness.read_results(output / "results.jsonl")
        self.assertEqual(rows[0]["error"], "TimeoutError")
        self.assertFalse(rows[0]["automatic_pass"])

    def _write_set(self):
        path = self.output / "fixture-set.json"
        harness.write_json(path, [item()])
        return path

    def test_live_mode_is_retired_and_never_authenticates(self):
        # /general-authoring/sessions was removed with the old flow editor (retire Batch 2).
        with patch.object(harness, "HTTPAPI", side_effect=AssertionError("must not authenticate")), \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(harness.main(["--output-dir", str(self.output / "live")]), 2)
        self.assertIn("Live evaluation retired", out.getvalue())

    def test_replay_identity_and_path_guards(self):
        self.run_fake(FakeHTTP())
        output = self.output.parent / (self.output.name + "-replay")
        with self.assertRaisesRegex(ValueError, "separate"):
            harness.replay_evaluation(self.output, self.output, [item()])
        with self.assertRaisesRegex(ValueError, "acceptance set"):
            harness.replay_evaluation(self.output, output, [item(utterance="changed")])
        rows = harness.read_results(self.output / "results.jsonl")
        rows[0]["transcript_path"] = "../escaped.json"
        (self.output / "results.jsonl").write_text(json.dumps(rows[0]) + "\n")
        with self.assertRaisesRegex(ValueError, "escapes"):
            harness.replay_evaluation(self.output, output, [item()])

    def test_batch_session_type_and_replay_annotation_audit(self):
        old = item("批量检查一批病历")
        api = FakeHTTP(turns=[session(None, "新需求批量入口尚未接线，可先建单份检查。")])
        self.run_fake(api, [old])
        payload = next(payload for method, path, payload, _ in api.calls if path == "/general-authoring/sessions")
        self.assertEqual(payload["object_type"], "workflow")
        updated = {**old, "batch_expectation": {"mode": "manual_or_batch"}, "should_clarify": True}
        output = self.output.parent / (self.output.name + "-replay")
        self.addCleanup(lambda: __import__('shutil').rmtree(output, ignore_errors=True))
        with patch.object(harness.HTTPAPI, "request", side_effect=AssertionError("No HTTP")):
            rows = harness.replay_evaluation(self.output, output, [updated])
        self.assertEqual(rows[0]["item_sha256"], harness.digest(old))
        self.assertEqual(rows[0]["scoring_item_sha256"], harness.digest(updated))
        self.assertEqual(set(rows[0]["annotation_changes"]), {"batch_expectation", "should_clarify"})
        with self.assertRaisesRegex(ValueError, "acceptance set"):
            harness.replay_evaluation(self.output, output, [{**updated, "utterance": "another request"}])

    def test_resume_limit_and_never_applies(self):
        api = FakeHTTP()
        items = [item(variant=v) for v in "abcd"]
        first = self.run_fake(api, items, limit=2)
        self.assertEqual(len(first), 2)
        self.assertEqual(api.turn_count, 2)
        rows = self.run_fake(api, items, limit=1)
        self.assertEqual([r["item_id"] for r in rows], ["P01-a", "P01-b", "P01-c"])
        self.assertEqual(api.turn_count, 3)
        self.assertEqual(api.create_count, 3)
        self.assertEqual(sum(path.endswith("/discard") for _, path, _, _ in api.calls), 3)
        self.assertFalse(any("/apply" in path or "/publish" in path or path == "/skills" for _, path, _, _ in api.calls))
        self.assertEqual(api.current["state"], "discarded")
        trace = json.loads((self.output / "transcripts/P01-a.json").read_text())
        self.assertEqual(trace["scoring_session"]["current"], candidate())
        self.assertTrue(rows[0]["candidate_present"])
        self.assertIn("evaluation_seconds", rows[0]["timing"])
        scorecard = (self.output / "scorecard.md").read_text()
        for title in ["按卡片", "按问法", "按检查", "最差题目"]:
            self.assertIn(title, scorecard)
        before = len(api.calls)
        self.run_fake(api, items, limit=0)
        self.assertEqual(len(api.calls), before)

    def test_timeout_cancels_then_discards_and_records_error(self):
        api = FakeHTTP(failure=TimeoutError("fake timeout"))
        rows = self.run_fake(api)
        self.assertEqual(rows[0]["error"], "TimeoutError")
        self.assertEqual(rows[0]["overall"], "fail")
        self.assertEqual(rows[0]["cleanup_state"], "discarded")
        paths = [p for _, p, _, _ in api.calls]
        self.assertLess(next(i for i, p in enumerate(paths) if p.endswith("/cancel")),
                        next(i for i, p in enumerate(paths) if p.endswith("/discard")))

    def test_hard_item_timeout_with_slow_fake_http(self):
        class SlowTurn(FakeHTTP):
            def request(self, method, path, payload=None, timeout=30):
                if path.endswith("/turns"):
                    self.current = session(revision=0, state="modifying", active={"turn_id": payload["turn_id"], "state": "running"})
                    time.sleep(0.2)
                return super().request(method, path, payload, timeout)
        rows = self.run_fake(SlowTurn(), item_timeout=0.02)
        self.assertEqual(rows[0]["error"], "TimeoutError")
        self.assertEqual(rows[0]["cleanup_state"], "discarded")
        self.assertLess(rows[0]["timing"]["evaluation_seconds"], 0.15)

    def test_cleanup_revision_race_retries_once(self):
        class Race(FakeHTTP):
            def request(self, method, path, payload=None, timeout=30):
                if path.endswith("/discard") and not hasattr(self, "raced"):
                    self.raced = True
                    self.current["revision"] += 1
                    raise harness.APIError(409, {"detail": "revision_conflict"})
                return super().request(method, path, payload, timeout)
        rows = self.run_fake(Race())
        self.assertEqual(rows[0]["cleanup_state"], "discarded")
        self.assertIsNone(rows[0]["cleanup_error"])

    def test_404_access_denied_is_not_reported_as_discarded(self):
        class Denied(FakeHTTP):
            def request(self, method, path, payload=None, timeout=30):
                if method == "GET" and "/sessions/" in path:
                    raise harness.APIError(404, {"detail": "resource_access_denied"})
                return super().request(method, path, payload, timeout)
        rows = self.run_fake(Denied())
        self.assertTrue(rows[0]["cleanup_error"])
        self.assertTrue((self.output / "pending.json").exists())

    def test_cleanup_failure_stops_batch_and_resume_recovers_before_skip(self):
        api = FakeHTTP(cleanup_failure=True)
        items = [item(variant=v) for v in "ab"]
        rows = self.run_fake(api, items)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["cleanup_error"])
        self.assertTrue((self.output / "pending.json").exists())
        api.cleanup_failure = False
        prior_calls = len(api.calls)
        rows = self.run_fake(api, items)
        self.assertEqual(len(rows), 2)
        self.assertFalse((self.output / "pending.json").exists())
        self.assertEqual(api.calls[prior_calls][0], "GET")
        self.assertEqual(api.calls[prior_calls + 1][1], "/general-authoring/sessions/gas_fake/discard")
        self.assertEqual(api.turn_count, 2)

    def test_lost_create_response_recovers_idempotently_without_turn(self):
        class LostCreate(FakeHTTP):
            def request(self, method, path, payload=None, timeout=30):
                result = super().request(method, path, payload, timeout)
                if path == "/general-authoring/sessions" and not hasattr(self, "lost_once"):
                    self.lost_once = True
                    raise TimeoutError()
                return result
        api = LostCreate()
        rows = self.run_fake(api)
        self.assertEqual(api.create_count, 1)
        self.assertEqual(api.turn_count, 0)
        self.assertEqual(rows[0]["cleanup_state"], "discarded")

    def test_server_failed_turn_not_assistant_success(self):
        api = FakeHTTP(turns=[session(active={"state": "failed", "reason_code": "candidate_invalid"})])
        rows = self.run_fake(api)
        self.assertEqual(rows[0]["error"], "candidate_invalid")
        self.assertFalse(rows[0]["automatic_pass"])
        self.assertEqual(rows[0]["checks"]["clarify"]["status"], "needs_human")

    def test_resume_rejects_changed_set_and_partial_json(self):
        self.run_fake(FakeHTTP())
        with self.assertRaisesRegex(ValueError, "manifest mismatch"):
            self.run_fake(FakeHTTP(), [item(utterance="changed")])
        with (self.output / "results.jsonl").open("a") as file:
            file.write('{"item_id":')
        api = FakeHTTP()
        with self.assertRaises(json.JSONDecodeError):
            self.run_fake(api)
        self.assertEqual(api.calls, [])

    def test_catalog_failure_does_not_create_session(self):
        class CatalogFailure(FakeHTTP):
            def request(self, *args, **kwargs):
                self.calls.append(args)
                raise harness.APIError(503)
        api = CatalogFailure()
        rows = self.run_fake(api)
        self.assertEqual(len(api.calls), 1)
        self.assertEqual(rows[0]["cleanup_state"], "not_created")
        self.assertEqual(rows[0]["overall"], "fail")

    def test_output_guard_resolves_symlinks(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            harness.validate_output_dir(harness.ROOT / "storage/eval")
        link = self.output / "repo-link"
        link.symlink_to(harness.ROOT, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "outside"):
            harness.validate_output_dir(link / "eval")
        (self.output / "transcripts").symlink_to(harness.ROOT, target_is_directory=True)
        api = FakeHTTP()
        with self.assertRaisesRegex(ValueError, "outside"):
            self.run_fake(api)
        self.assertEqual(api.calls, [])


class TransportTests(unittest.TestCase):
    def test_http_allowlist_blocks_apply_publish_and_skill_create(self):
        opener = unittest.mock.Mock()
        api = harness.HTTPAPI(token="fake-token", opener=opener)
        for method, path in [("POST", "/general-authoring/sessions/gas_fake/apply"),
                             ("POST", "/skills"), ("POST", "/skills/id/publish"),
                             ("PUT", "/general-authoring/sessions/gas_fake/candidate"),
                             ("GET", "https://example.invalid")]:
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "allowlist"):
                api.request(method, path)
        opener.open.assert_not_called()

    def test_transport_json_envelope_bearer_and_timeout(self):
        class Opener:
            def open(self, request, timeout):
                self.request, self.timeout = request, timeout
                return io.BytesIO(json.dumps(envelope(session())).encode())
        opener = Opener()
        api = harness.HTTPAPI(token="fake-token", opener=opener)
        result = api.request("POST", "/general-authoring/sessions", {"description": "测试"}, timeout=7)
        self.assertEqual(result["data"]["session_id"], "gas_fake")
        self.assertEqual(opener.request.get_header("Authorization"), "Bearer fake-token")
        self.assertEqual(opener.timeout, 7)
        self.assertEqual(json.loads(opener.request.data), {"description": "测试"})

    def test_login_environment_and_token_precedence(self):
        api = harness.HTTPAPI()
        with patch.object(api, "request", side_effect=[envelope({"token": "fake-login-token"}),
                                                        envelope({"user_id": "fixture", "role": "member", "access_profile": "standard"})]) as request:
            profile = api.authenticate({"STUDIO_USER": "fixture", "STUDIO_PASS": "fake-password"})
        self.assertEqual(api.token, "fake-login-token")
        self.assertEqual(request.call_args_list[0].args[:2], ("POST", "/auth/login"))
        self.assertNotIn("token", profile)
        self.assertNotIn("user_id", profile)
        with patch.object(api, "request", return_value=envelope({"user_id": "fixture", "role": "member"})) as request:
            api.authenticate({"EVAL_TOKEN": "preferred", "STUDIO_USER": "fixture", "STUDIO_PASS": "unused"})
        self.assertEqual(api.token, "preferred")
        self.assertEqual(request.call_count, 1)
        self.assertEqual(request.call_args.args[:2], ("GET", "/auth/me"))
        with self.assertRaises(ValueError):
            api.authenticate({})

    def test_redirect_handler_never_forwards_authorization(self):
        self.assertIsNone(harness.NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.invalid"))

    def test_deadline_is_hard_and_restores_signal(self):
        prior = harness.signal.getsignal(harness.signal.SIGALRM)
        with self.assertRaises(TimeoutError), harness.deadline(0.01):
            time.sleep(0.1)
        self.assertEqual(harness.signal.getsignal(harness.signal.SIGALRM), prior)


if __name__ == "__main__":
    unittest.main()
