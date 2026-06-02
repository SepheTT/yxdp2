"""Runtime semantics of required section roles (role-wise AND, Phase E).

Guarantees:
  - _select_sections reports which required roles weren't covered by any
    section, carrying both semantic_role and display_name so the caller can
    write a doctor-readable rationale.
  - When a reasoning unit has unmet required section roles, its checkpoints
    resolve to `insufficient` without firing the LLM.
"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from app.graph.cancellation import ReviewRunCancelled
from app.graph.nodes.run_reasoning_units import (
    _assemble_prompt,
    _build_llm_checkpoint_batches,
    _reconcile_expected_checkpoint_outcomes,
    _resolve_reasoning_max_parallel,
    _resolve_standalone_deterministic_policy,
    _select_sections,
    execute_review_unit_standalone,
    log_deterministic_hint_policy_diagnostics,
    run_reasoning_units,
)


def _orders_only_sections() -> list[dict]:
    return [
        {"section_type": "医嘱单", "text": "阿司匹林 100mg qd"},
    ]


def _role_map() -> dict[str, list[str]]:
    # Mirror the real inpatient_cn_base_v1 preset well enough for these tests
    return {
        "医嘱单": ["orders"],
        "病程记录": ["daily_progress_note"],
        "出院记录": ["discharge_summary"],
        "护理记录": ["nursing_note"],
        "检查检验报告": ["diagnostic_report"],
    }


class ReasoningMaxParallelResolutionTests(unittest.TestCase):
    def test_defaults_to_serial_without_explicit_chart_qc_opt_in(self):
        self.assertEqual(
            _resolve_reasoning_max_parallel(
                {"reasoning_units": []},
                {"current_capability_type": "chart_qc"},
                "chart_qc_case_review",
            ),
            1,
        )

    def test_allows_chart_qc_schema_opt_in(self):
        self.assertEqual(
            _resolve_reasoning_max_parallel(
                {"max_parallel": 2, "reasoning_units": []},
                {"current_capability_type": "chart_qc"},
                "chart_qc_case_review",
            ),
            2,
        )

    def test_ignores_non_chart_qc_schema_opt_in(self):
        self.assertEqual(
            _resolve_reasoning_max_parallel(
                {"max_parallel": 4, "reasoning_units": []},
                {"current_capability_type": "medication_review"},
                "ppi_medication_review",
            ),
            1,
        )

    def test_clamps_chart_qc_opt_in_to_safe_cap(self):
        self.assertEqual(
            _resolve_reasoning_max_parallel(
                {"max_parallel": 99, "reasoning_units": []},
                {"current_capability_type": "chart_qc"},
                "chart_qc_case_review",
            ),
            4,
        )

    def test_invalid_chart_qc_opt_in_stays_serial(self):
        for raw in ("", "fast", 0, -2, None):
            with self.subTest(raw=raw):
                self.assertEqual(
                    _resolve_reasoning_max_parallel(
                        {"max_parallel": raw, "reasoning_units": []},
                        {"current_capability_type": "chart_qc"},
                        "chart_qc_case_review",
                    ),
                    1,
                )


class CheckpointBatchingTests(unittest.TestCase):
    def test_full_relevant_section_checkpoints_are_isolated_into_own_batches(self):
        checkpoints = [
            {"id": "1.3.1", "evidence_selectors": [{"keywords": ["诊断"]}]},
            {
                "id": "1.3.3",
                "evidence_selectors": [
                    {"type": "full_relevant_sections", "section_roles": ["initial_progress_note"]}
                ],
            },
            {"id": "1.3.4", "evidence_selectors": [{"keywords": ["计划"]}]},
        ]

        batches = _build_llm_checkpoint_batches(checkpoints, max_checkpoints_per_batch=3)

        self.assertEqual(
            [[cp["id"] for cp in batch] for batch in batches],
            [["1.3.1"], ["1.3.3"], ["1.3.4"]],
        )


class RunReasoningUnitsMaxParallelIntegrationTests(unittest.TestCase):
    def _unit(self, unit_id: str) -> dict:
        return {
            "unit_id": unit_id,
            "unit_name": unit_id,
            "unit_type": "review",
            "task_template": "判断一个检查点",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {"id": f"{unit_id}-CP", "check": "是否合理", "severity": "需关注"},
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }

    def test_chart_qc_schema_opt_in_reaches_parallel_branch(self):
        review_type = "chart_qc_case_review"
        state = {
            "current_capability_type": "chart_qc",
            "review_types": [review_type],
            "skill_meta_bundle": {
                review_type: {
                    "reasoning_mode": "platform_prompt",
                    "reasoning_schema": {
                        "max_parallel": 2,
                        "reasoning_units": [self._unit("u1"), self._unit("u2")],
                    },
                    "clinical_intent": "山东病历质控",
                    "logic_notes": "",
                }
            },
            "skill_authoring_bundle": {
                review_type: {"section_schema": {"sections": [{"section_type": "医嘱单", "semantic_roles": ["orders"]}]}}
            },
            "document_sections_bundle": {
                review_type: {"section_files": [{"section_type": "医嘱单", "text": "长期医嘱"}]}
            },
            "patient_facts": {},
            "clinical_decision_facts": {},
        }

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm, patch(
            "app.graph.nodes.run_reasoning_units.logger.info"
        ) as mock_info:
            mock_llm.return_value = (
                '{"results":[{"id":"u1-CP","result":"pass","reasoning":"ok","recommendation":""}]}',
                {"parse_ok": True, "checkpoint_ids": ["u1-CP"], "batch_id": "1/1"},
            )
            result = run_reasoning_units(state)

        self.assertTrue(result.get("platform_reasoning_executed"))
        self.assertEqual(mock_llm.call_count, 2)
        self.assertTrue(
            any(
                call.args and call.args[0] == "Executing %d units in parallel (max %d)" and call.args[2] == 2
                for call in mock_info.call_args_list
            ),
            f"expected parallel branch log, got {mock_info.call_args_list}",
        )


class AssemblePromptJsonStabilityContractTests(unittest.TestCase):
    def test_selected_evidence_appears_before_fallback_case_text(self):
        prompt = _assemble_prompt(
            unit={
                "unit_id": "selector-unit",
                "unit_type": "review",
                "task_template": "判断一个检查点",
                "checkpoints": [{"id": "CP-1", "check": "是否完整", "severity": "severe"}],
            },
            clinical_intent="病历质控",
            logic_notes="",
            section_texts="完整病历原文",
            fact_data="",
            selected_evidence_text="### 检查点 CP-1\n- 证据1 [入院记录#0] 关键片段",
        )

        self.assertIn("## 精选病历证据", prompt)
        self.assertIn("## 病历原文", prompt)
        self.assertLess(prompt.index("## 精选病历证据"), prompt.index("## 病历原文"))

    def test_ignores_missing_json_stability_contract(self):
        prompt = _assemble_prompt(
            unit={
                "unit_id": "plain-unit",
                "unit_type": "review",
                "task_template": "判断一个检查点",
                "checkpoints": [{"id": "CP-1", "check": "是否完整", "severity": "severe"}],
            },
            clinical_intent="病历质控",
            logic_notes="",
            section_texts="病历内容",
            fact_data="",
        )

        self.assertNotIn("## 本单元 JSON 稳定性约束", prompt)

    def test_appends_string_json_stability_contract(self):
        prompt = _assemble_prompt(
            unit={
                "unit_id": "fragile-unit",
                "unit_type": "review",
                "task_template": "判断一个检查点",
                "checkpoints": [{"id": "CP-1", "check": "是否完整", "severity": "severe"}],
                "json_stability_contract": "只输出短 JSON。",
            },
            clinical_intent="病历质控",
            logic_notes="",
            section_texts="病历内容",
            fact_data="",
        )

        self.assertIn("## 本单元 JSON 稳定性约束", prompt)
        self.assertIn("只输出短 JSON。", prompt)

    def test_ignores_unsupported_json_stability_contract_type(self):
        prompt = _assemble_prompt(
            unit={
                "unit_id": "fragile-unit",
                "unit_type": "review",
                "task_template": "判断一个检查点",
                "checkpoints": [{"id": "CP-1", "check": "是否完整", "severity": "severe"}],
                "json_stability_contract": ["bad"],
            },
            clinical_intent="病历质控",
            logic_notes="",
            section_texts="病历内容",
            fact_data="",
        )

        self.assertNotIn("## 本单元 JSON 稳定性约束", prompt)

    def test_appends_per_unit_json_stability_contract_after_default_output_rules(self):
        prompt = _assemble_prompt(
            unit={
                "unit_id": "fragile-unit",
                "unit_name": "Fragile Unit",
                "unit_type": "review",
                "task_template": "判断一个检查点",
                "checkpoints": [{"id": "CP-1", "check": "是否完整", "severity": "severe"}],
                "json_stability_contract": {
                    "observed_failure_mode": "偶发 truncated JSON",
                    "instructions": ["只输出一个短 JSON 对象", "每个 reasoning 不超过 180 字"],
                    "max_reasoning_chars": 180,
                    "max_recommendation_chars": 60,
                    "max_quote_chars": 60,
                    "max_kb_query_hints": 1,
                },
            },
            clinical_intent="病历质控",
            logic_notes="",
            section_texts="入院记录：患者情况稳定。",
            fact_data="",
        )

        self.assertIn("## 输出要求", prompt)
        self.assertIn("## 本单元 JSON 稳定性约束", prompt)
        self.assertIn("触发原因：偶发 truncated JSON", prompt)
        self.assertIn("reasoning 最大字数: 180", prompt)
        self.assertIn("以本节更短、更保守的要求为准", prompt)
        self.assertLess(prompt.index("## 输出要求"), prompt.index("## 本单元 JSON 稳定性约束"))


class SelectSectionsMissingRolesTests(unittest.TestCase):
    def test_returns_missing_required_role_with_display_name(self):
        """必看 role 在 section_files 里没有对应段时，应出现在 missing 列表里。"""
        unit = {
            "unit_id": "u1",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
                {"by": "semantic_role", "values": ["daily_progress_note"], "required": True, "display_name": "病程记录"},
            ],
        }
        result = _select_sections(unit, _orders_only_sections(), _role_map())

        # 新返回形状：(text, ids, missing_required_roles)
        self.assertEqual(len(result), 3, f"expected 3-tuple, got {result}")
        text, ids, missing = result

        # 医嘱单命中
        self.assertIn("阿司匹林", text)

        # 病程记录缺失，必须带 semantic_role + 原始中文名
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["semantic_role"], "daily_progress_note")
        self.assertEqual(missing[0]["display_name"], "病程记录")

    def test_all_required_roles_present_returns_empty_missing(self):
        unit = {
            "unit_id": "u1",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
        }
        _text, _ids, missing = _select_sections(unit, _orders_only_sections(), _role_map())
        self.assertEqual(missing, [])

    def test_optional_role_missing_is_not_reported(self):
        """参考 role 没命中不计入 missing — 参考只是加分项。"""
        unit = {
            "unit_id": "u1",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
                {"by": "semantic_role", "values": ["diagnostic_report"], "required": False, "display_name": "影像报告"},
            ],
        }
        _text, _ids, missing = _select_sections(unit, _orders_only_sections(), _role_map())
        self.assertEqual(missing, [])


class ExecuteReviewUnitMissingRolesTests(unittest.TestCase):
    def _unit(self) -> dict:
        return {
            "unit_id": "抗栓主线",
            "unit_name": "抗栓主线单元",
            "unit_type": "review",
            "task_template": "请只判断一个问题：抗栓主线是否合理",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
                {"by": "semantic_role", "values": ["daily_progress_note"], "required": True, "display_name": "病程记录"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {"id": "CL-01", "check": "抗栓主线是否与病因匹配", "severity": "需关注"},
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }

    def test_evidence_selection_policy_replaces_full_section_context_for_hit_batch(self):
        unit = {
            "unit_id": "chart_qc_0519_unit_1_9",
            "unit_name": "0519·检查检验",
            "unit_type": "review",
            "task_template": "请判断检查检验是否规范",
            "section_selectors": [
                {"by": "semantic_role", "values": ["diagnostic_report"], "required": False},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "1.9.1",
                    "check": "检查检验符合疾病诊断、治疗需要",
                    "severity": "一般缺陷",
                    "qc_lane": "content_qc",
                    "evidence_selectors": [
                        {"keywords": ["血红蛋白"], "section_roles": ["diagnostic_report"]}
                    ],
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [
            {"section_type": "检查检验报告", "text": "血红蛋白 86g/L，提示贫血。"},
        ]
        state = {}

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"1.9.1","result":"pass","reasoning":"ok","recommendation":""}]}',
                {"parse_ok": True, "checkpoint_ids": ["1.9.1"], "batch_id": "1/1", "model_name": "test-model"},
            )
            _findings, outcomes, events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map={"检查检验报告": ["diagnostic_report"]},
                patient_facts={},
                clinical_facts={},
                clinical_intent="病历质控",
                logic_notes="",
                review_type="chart_qc_case_review",
                state=state,
                settings=object(),
                total_units=1,
                evidence_selection_policy={
                    "enabled": True,
                    "applies_to_qc_lanes": ["content_qc", "core_system_qc"],
                    "max_snippets_per_checkpoint": 2,
                    "snippet_window_chars": 120,
                },
            )

        prompt = mock_llm.call_args.args[0]
        self.assertIn("## 精选病历证据", prompt)
        self.assertNotIn("## 病历原文（用于补充验证）", prompt)
        self.assertEqual(outcomes[0]["status"], "pass")
        self.assertEqual(events[0]["checkpoint_evidence_selector"]["hit_count"], 1)
        self.assertFalse(events[0]["checkpoint_evidence_selector"]["fallback_used"])

    def test_missing_required_role_produces_insufficient_without_calling_llm(self):
        """缺 required role → 直接 insufficient，不跑 LLM，rationale 带中文 + 英文 role。"""
        unit = self._unit()

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            findings, outcomes, llm_events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=_orders_only_sections(),  # missing daily_progress_note
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="卒中住院药学点评",
                logic_notes="",
                review_type="clinical_review",
                state={},
                settings=object(),
                total_units=1,
            )

            mock_llm.assert_not_called()

        # 每个 checkpoint 必须各产出一条 insufficient outcome
        self.assertEqual(len(outcomes), 1)
        o = outcomes[0]
        self.assertEqual(o["status"], "insufficient")
        self.assertEqual(o["source"], "completion_policy")
        # rationale 必须同时包含中文原名和 semantic_role，方便医生/作者回看
        self.assertIn("病程记录", o["rationale"])
        self.assertIn("daily_progress_note", o["rationale"])
        # missing_required_inputs 里也要挂上，下游统计用
        self.assertTrue(
            any("daily_progress_note" in str(m) or "病程记录" in str(m)
                for m in o.get("missing_required_inputs") or []),
            f"missing_required_inputs should flag the unmet role, got {o.get('missing_required_inputs')}",
        )

    def test_missing_required_role_emits_unit_progress_without_calling_llm(self):
        unit = self._unit()
        events = []
        state = {"_progress_callback": events.append}

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            _findings, outcomes, _llm_events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=_orders_only_sections(),
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="卒中住院药学点评",
                logic_notes="",
                review_type="clinical_review",
                state=state,
                settings=object(),
                total_units=1,
            )

        mock_llm.assert_not_called()
        self.assertEqual(outcomes[0]["status"], "insufficient")
        self.assertEqual(
            [(event.node, event.status) for event in events],
            [("run_reasoning_units.unit", "start"), ("run_reasoning_units.unit", "skip")],
        )
        self.assertIn("质控单元 1/1", events[0].label)
        self.assertIn("缺少必看病历类别", events[1].detail)

    def test_default_outcome_pass_skips_llm_and_keeps_distinct_conclusion(self):
        unit = {
            "unit_id": "chart_qc_0519_unit_1_1",
            "unit_name": "0519·病历资料",
            "unit_type": "review",
            "task_template": "检查两个质控点",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "1.1.3",
                    "check": "默认符合规则",
                    "severity": "一般缺陷",
                    "rule_code": "1.1.3",
                    "rule_name": "规则表默认符合",
                    "default_outcome": {
                        "enabled": True,
                        "status": "pass",
                        "raw_result": "pass",
                        "source": "rule_table_default",
                        "reason": "规则表检查字段为默认符合。",
                        "conclusion": "默认符合（未实际核查）",
                        "confidence": None,
                        "policy_source": "xlsx_check_field_default_pass_v1",
                    },
                },
                {
                    "id": "1.1.1",
                    "check": "需要 LLM 核查",
                    "severity": "一般缺陷",
                    "rule_code": "1.1.1",
                    "rule_name": "入院记录完整性",
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [{"section_type": "医嘱单", "text": "长期医嘱"}]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"1.1.1","result":"pass","reasoning":"ok","recommendation":""}]}',
                {"parse_ok": True, "checkpoint_ids": ["1.1.1"], "batch_id": "1/1"},
            )
            _findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map={"医嘱单": ["orders"]},
                patient_facts={},
                clinical_facts={},
                clinical_intent="病历质控",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
            )

        self.assertEqual(mock_llm.call_count, 1)
        batch_unit = mock_llm.call_args.args[1]
        self.assertEqual([cp["id"] for cp in batch_unit["checkpoints"]], ["1.1.1"])
        by_id = {outcome["checkpoint_id"]: outcome for outcome in outcomes}
        self.assertEqual(by_id["1.1.3"]["source"], "rule_table_default")
        self.assertEqual(by_id["1.1.3"]["status"], "pass")
        self.assertIsNone(by_id["1.1.3"]["confidence"])
        self.assertEqual(by_id["1.1.3"]["conclusion"], "默认符合（未实际核查）")
        self.assertEqual(by_id["1.1.1"]["source"], "llm")

    def test_conditional_default_rule_converts_insufficient_to_pass(self):
        unit = {
            "unit_id": "chart_qc_0519_unit_1_7",
            "unit_name": "0519·合理用药",
            "unit_type": "review",
            "task_template": "检查合理用药",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "1.7.1",
                    "check": "药物使用指征明确",
                    "severity": "一般缺陷",
                    "rule_code": "1.7.1",
                    "rule_name": "药物使用指征明确，药物类型、给药方式、用药时间等合理，无超范围使用情况",
                    "check_rule": (
                        "1）入院记录中如果有过敏药物，但是医嘱中有相关的医嘱，认为不符合。"
                        "2）如果医嘱中有抗生素，需要在病程记录中记录抗生素的适用征，"
                        "如果没有则认为不符合；否则默认符合"
                    ),
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [{"section_type": "医嘱单", "text": "长期医嘱"}]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"1.7.1","result":"insufficient_info","reasoning":"无法确认是否存在用药问题","recommendation":""}]}',
                {"parse_ok": True, "checkpoint_ids": ["1.7.1"], "batch_id": "1/1"},
            )
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map={"医嘱单": ["orders"]},
                patient_facts={},
                clinical_facts={},
                clinical_intent="病历质控",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
            )

        self.assertEqual(findings, [])
        self.assertEqual(len(outcomes), 1)
        self.assertEqual(outcomes[0]["checkpoint_id"], "1.7.1")
        self.assertEqual(outcomes[0]["status"], "pass")
        self.assertEqual(outcomes[0]["raw_result"], "pass")
        self.assertEqual(outcomes[0]["source"], "conditional_rule_default")
        self.assertIn("否则默认符合", outcomes[0]["rationale"])

    def test_conditional_default_rule_keeps_explicit_fail(self):
        unit = {
            "unit_id": "chart_qc_0519_unit_2_1",
            "unit_name": "0519·首诊负责制度",
            "unit_type": "review",
            "task_template": "检查首诊记录时限",
            "section_selectors": [
                {"by": "semantic_role", "values": ["initial_progress_note"], "required": True, "display_name": "首次病程记录"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "2.1.2",
                    "check": "首次病程记录及时完成",
                    "severity": "一般缺陷",
                    "rule_code": "2.1.2",
                    "rule_name": "首诊医师做好医疗记录，保障医疗行为可追溯",
                    "check_rule": "首次病程记录的记录时间-入院时间>8小时则认为是不符合，其他情况默认符合",
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [{"section_type": "首次病程记录", "text": "首次病程记录记录时间超过入院后8小时"}]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"2.1.2","result":"fail","reasoning":"病历具体情况：首次病程记录记录时间超过入院后8小时","recommendation":"补记原因"}]}',
                {"parse_ok": True, "checkpoint_ids": ["2.1.2"], "batch_id": "1/1"},
            )
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map={"首次病程记录": ["initial_progress_note"]},
                patient_facts={},
                clinical_facts={},
                clinical_intent="病历质控",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
            )

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["finding_type"], "issue")
        self.assertEqual(outcomes[0]["status"], "issue")
        self.assertEqual(outcomes[0]["raw_result"], "fail")
        self.assertEqual(outcomes[0]["source"], "llm")

    def test_condition_obligation_na_for_non_full_anesthesia_converts_to_pass(self):
        unit = {
            "unit_id": "chart_qc_0519_unit_1_5",
            "unit_name": "0519·手术",
            "unit_type": "review",
            "task_template": "检查手术麻醉记录",
            "section_selectors": [
                {"by": "semantic_role", "values": ["procedure_note"], "required": True, "display_name": "手术记录"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "1.5.3",
                    "check": "麻醉方式、用药等合理，麻醉风险及应对措施评估充分",
                    "severity": "一般缺陷",
                    "rule_code": "1.5.3",
                    "rule_name": "麻醉方式、用药等合理，麻醉风险及应对措施评估充分",
                    "check_rule": "全麻患者有麻醉术前访视和麻醉术后访视、麻醉记录单",
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [{"section_type": "手术记录", "text": "麻醉方法：局部麻醉"}]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"1.5.3","result":"na","reasoning":"结论：[na] 患者手术采用局部麻醉，非全麻，本检查点不适用。","recommendation":""}]}',
                {"parse_ok": True, "checkpoint_ids": ["1.5.3"], "batch_id": "1/1"},
            )
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map={"手术记录": ["procedure_note"]},
                patient_facts={},
                clinical_facts={},
                clinical_intent="病历质控",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
            )

        self.assertEqual(findings, [])
        self.assertEqual(outcomes[0]["status"], "pass")
        self.assertEqual(outcomes[0]["raw_result"], "pass")
        self.assertEqual(outcomes[0]["source"], "conditional_na_as_pass")
        self.assertIn("非全麻", outcomes[0]["rationale"])

    def test_condition_obligation_na_for_absent_triggers_converts_to_pass(self):
        unit = {
            "unit_id": "chart_qc_0519_condition_obligations",
            "unit_name": "0519·条件义务",
            "unit_type": "review",
            "task_template": "检查条件义务",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "1.4.3",
                    "check": "有充分风险评估，未造成患者明显损害",
                    "severity": "一般缺陷",
                    "rule_code": "1.4.3",
                    "rule_name": "有充分风险评估，未造成患者明显损害",
                    "check_rule": "诊断中有手术并发症的诊断并且入院病情为“无”",
                },
                {
                    "id": "1.7.3",
                    "check": "特殊药物使用合理、规范，并签署知情同意书",
                    "severity": "一般缺陷",
                    "rule_code": "1.7.3",
                    "rule_name": "特殊使用级抗生素、抗肿瘤药物、免疫制剂、靶向药物、大剂量激素、贵重药品等特殊药物使用合理、规范，并签署知情同意书",
                    "check_rule": "医嘱中有特殊使用级抗生素、抗肿瘤药物、免疫制剂、靶向药物时，有知情同意书",
                },
                {
                    "id": "1.7.4",
                    "check": "落实特殊使用级抗菌药物应用会诊制度",
                    "severity": "一般缺陷",
                    "rule_code": "1.7.4",
                    "rule_name": "实行抗菌药物分级管理，落实处方授权管理、特殊使用级抗菌药物应用会诊制度",
                    "check_rule": "医嘱中有特殊使用级抗生素，在会诊记录中有关于抗生素的会诊意见或者在病程记录中记录特殊使用级抗菌药使用的意见",
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [{"section_type": "医嘱", "text": "长期医嘱"}]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":['
                '{"id":"1.4.3","result":"na","reasoning":"结论：[na] 诊断中无手术并发症诊断，因此该检查点不适用。","recommendation":""},'
                '{"id":"1.7.3","result":"na","reasoning":"结论：[na] 病历中未见特殊使用级抗生素、抗肿瘤药物、免疫制剂、靶向药物等特殊药物使用记录。","recommendation":""},'
                '{"id":"1.7.4","result":"na","reasoning":"结论：[na] 病历中未见特殊使用级抗生素的使用。","recommendation":""}'
                ']}',
                {"parse_ok": True, "checkpoint_ids": ["1.4.3", "1.7.3", "1.7.4"], "batch_id": "1/1"},
            )
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map={"医嘱": ["orders"]},
                patient_facts={},
                clinical_facts={},
                clinical_intent="病历质控",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
            )

        self.assertEqual(findings, [])
        by_id = {outcome["checkpoint_id"]: outcome for outcome in outcomes}
        for checkpoint_id in ("1.4.3", "1.7.3", "1.7.4"):
            self.assertEqual(by_id[checkpoint_id]["status"], "pass")
            self.assertEqual(by_id[checkpoint_id]["raw_result"], "pass")
            self.assertEqual(by_id[checkpoint_id]["source"], "conditional_na_as_pass")

    def test_true_not_applicable_death_discharge_keeps_na(self):
        unit = {
            "unit_id": "chart_qc_0519_unit_1_2",
            "unit_name": "0519·出院",
            "unit_type": "review",
            "task_template": "检查出院医嘱",
            "section_selectors": [
                {"by": "semantic_role", "values": ["discharge_summary"], "required": True, "display_name": "出院记录"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "1.2.2",
                    "check": "出院医嘱规范、系统、全面，出院带药用法、用量明确",
                    "severity": "一般缺陷",
                    "rule_code": "1.2.2",
                    "rule_name": "出院医嘱规范、系统、全面，出院带药用法、用量明确",
                    "check_rule": "有出院医嘱，如有药物注明用法和用量。",
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [{"section_type": "出院记录", "text": "患者抢救无效临床死亡。"}]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"1.2.2","result":"na","reasoning":"结论：[na] 患者死亡，无出院医嘱，故该检查点不适用。","recommendation":""}]}',
                {"parse_ok": True, "checkpoint_ids": ["1.2.2"], "batch_id": "1/1"},
            )
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map={"出院记录": ["discharge_summary"]},
                patient_facts={},
                clinical_facts={},
                clinical_intent="病历质控",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
            )

        self.assertEqual(findings, [])
        self.assertEqual(outcomes[0]["status"], "na")
        self.assertEqual(outcomes[0]["raw_result"], "na")
        self.assertEqual(outcomes[0]["source"], "llm")

    def test_missing_required_role_preserves_default_pass_for_default_checkpoint(self):
        unit = self._unit()
        unit["checkpoints"].append({
            "id": "CL-DEFAULT",
            "check": "默认符合规则",
            "severity": "一般缺陷",
            "default_outcome": {
                "enabled": True,
                "status": "pass",
                "source": "rule_table_default",
                "reason": "规则表检查字段为默认符合。",
                "conclusion": "默认符合（未实际核查）",
            },
        })

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            _findings, outcomes, _llm_events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=_orders_only_sections(),
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="卒中住院药学点评",
                logic_notes="",
                review_type="clinical_review",
                state={},
                settings=object(),
                total_units=1,
            )

        mock_llm.assert_not_called()
        by_id = {outcome["checkpoint_id"]: outcome for outcome in outcomes}
        self.assertEqual(by_id["CL-DEFAULT"]["source"], "rule_table_default")
        self.assertEqual(by_id["CL-DEFAULT"]["status"], "pass")
        self.assertEqual(by_id["CL-01"]["status"], "insufficient")

    def test_reconcile_expected_checkpoint_outcomes_fills_catalog_gap(self):
        units = [
            {
                "unit_id": "u1",
                "unit_name": "单元1",
                "unit_type": "review",
                "checkpoints": [
                    {"id": "R-1", "check": "已返回", "rule_code": "R-1"},
                    {"id": "R-2", "check": "遗漏", "rule_code": "R-2", "rule_name": "遗漏规则"},
                ],
            }
        ]
        existing = [
            {
                "unit_id": "u1",
                "unit_name": "单元1",
                "checkpoint_id": "R-1",
                "status": "pass",
                "source": "llm",
                "rule_code": "R-1",
            }
        ]

        reconciled = _reconcile_expected_checkpoint_outcomes(units=units, checkpoint_outcomes=existing)

        self.assertEqual({outcome["checkpoint_id"] for outcome in reconciled}, {"R-1", "R-2"})
        added = [outcome for outcome in reconciled if outcome["checkpoint_id"] == "R-2"][0]
        self.assertEqual(added["source"], "completion_policy")
        self.assertEqual(added["status"], "insufficient")
        self.assertTrue(added["completion_reconciled"])

    def test_all_required_roles_present_still_runs_llm(self):
        """所有必看 role 都命中时，不应被这个短路挡住。"""
        unit = self._unit()
        sections = [
            {"section_type": "医嘱单", "text": "阿司匹林 100mg qd"},
            {"section_type": "病程记录", "text": "患者生命体征稳定"},
        ]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"CL-01","result":"pass","reasoning":"ok","recommendation":""}]}',
                {"parse_ok": True, "checkpoint_ids": ["CL-01"], "batch_id": "1/1"},
            )
            _findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="",
                logic_notes="",
                review_type="clinical_review",
                state={},
                settings=object(),
                total_units=1,
            )
            mock_llm.assert_called()

    def test_llm_batch_emits_progress_events(self):
        unit = self._unit()
        sections = [
            {"section_type": "医嘱单", "text": "阿司匹林 100mg qd"},
            {"section_type": "病程记录", "text": "患者生命体征稳定"},
        ]
        events = []
        state = {"_progress_callback": events.append}

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"CL-01","result":"pass","reasoning":"ok","recommendation":""}]}',
                {"parse_ok": True, "checkpoint_ids": ["CL-01"], "batch_id": "1/1"},
            )
            _findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="",
                logic_notes="",
                review_type="clinical_review",
                state=state,
                settings=object(),
                total_units=1,
            )

        self.assertEqual(outcomes[0]["status"], "pass")
        self.assertEqual(
            [(event.node, event.status) for event in events],
            [
                ("run_reasoning_units.unit", "start"),
                ("run_reasoning_units.batch", "start"),
                ("run_reasoning_units.batch", "done"),
                ("run_reasoning_units.unit", "done"),
            ],
        )
        self.assertIn("批次 1/1", events[1].label)
        self.assertIn("CL-01", events[1].detail)

    def test_cancel_check_stops_before_llm_batch(self):
        unit = self._unit()
        sections = [
            {"section_type": "医嘱单", "text": "阿司匹林 100mg qd"},
            {"section_type": "病程记录", "text": "患者生命体征稳定"},
        ]
        checks = {"count": 0}

        def _cancel_on_batch_boundary() -> None:
            checks["count"] += 1
            if checks["count"] >= 2:
                raise ReviewRunCancelled("rr-1")

        state = {"_cancel_check": _cancel_on_batch_boundary}

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            with self.assertRaises(ReviewRunCancelled):
                execute_review_unit_standalone(
                    unit_idx=0,
                    unit=unit,
                    section_files=sections,
                    role_map=_role_map(),
                    patient_facts={},
                    clinical_facts={},
                    clinical_intent="",
                    logic_notes="",
                    review_type="clinical_review",
                    state=state,
                    settings=object(),
                    total_units=1,
                )

        mock_llm.assert_not_called()

    def test_llm_cancel_emits_cancelled_unit_progress_not_error(self):
        unit = self._unit()
        sections = [
            {"section_type": "医嘱单", "text": "阿司匹林 100mg qd"},
            {"section_type": "病程记录", "text": "患者生命体征稳定"},
        ]
        events = []
        state = {"_progress_callback": events.append}

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.side_effect = ReviewRunCancelled("rr-1")
            with self.assertRaises(ReviewRunCancelled):
                execute_review_unit_standalone(
                    unit_idx=0,
                    unit=unit,
                    section_files=sections,
                    role_map=_role_map(),
                    patient_facts={},
                    clinical_facts={},
                    clinical_intent="",
                    logic_notes="",
                    review_type="clinical_review",
                    state=state,
                    settings=object(),
                    total_units=1,
                )

        self.assertEqual(
            [(event.node, event.status) for event in events],
            [
                ("run_reasoning_units.unit", "start"),
                ("run_reasoning_units.batch", "start"),
                ("run_reasoning_units.batch", "cancelled"),
            ],
        )

    def test_invalid_json_degrades_unit_and_records_diagnostics(self):
        unit = self._unit()
        sections = [
            {"section_type": "医嘱单", "text": "阿司匹林 100mg qd"},
            {"section_type": "病程记录", "text": "患者生命体征稳定"},
        ]
        state = {}

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"CL-01","reasoning":"unterminated}]}',
                {"parse_ok": True, "checkpoint_ids": ["CL-01"], "batch_id": "1/1", "model_name": "test-model"},
            )
            findings, outcomes, events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="",
                logic_notes="",
                review_type="clinical_review",
                state=state,
                settings=object(),
                total_units=1,
            )

        self.assertEqual(findings, [])
        self.assertEqual(outcomes[0]["source"], "parser")
        self.assertEqual(outcomes[0]["status"], "error")
        self.assertEqual(outcomes[0]["raw_result"], "json_parse_truncated")
        self.assertEqual(events[0]["parse_ok"], False)
        self.assertEqual(events[0]["error_code"], "json_parse_truncated")
        self.assertEqual(events[0]["parse_detail"]["unit_id"], unit["unit_id"])
        self.assertEqual(events[0]["parse_detail"]["model_name"], "test-model")
        diagnostics = state.get("runtime_diagnostics") or []
        self.assertEqual(diagnostics[0]["code"], "json_parse_truncated")
        self.assertEqual(diagnostics[0]["detail"]["raw_digest"], events[0]["parse_detail"]["raw_digest"])

    def test_chart_qc_parse_failure_retries_current_batch_once(self):
        unit = self._unit()
        sections = [
            {"section_type": "医嘱单", "text": "阿司匹林 100mg qd"},
            {"section_type": "病程记录", "text": "患者生命体征稳定"},
        ]
        state = {"current_capability_type": "chart_qc"}

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.side_effect = [
                (
                    '{"results":[{"id":"CL-01","reasoning":"unterminated}]}',
                    {"parse_ok": True, "checkpoint_ids": ["CL-01"], "batch_id": "1/1", "model_name": "test-model"},
                ),
                (
                    '{"results":[{"id":"CL-01","result":"pass","reasoning":"ok","recommendation":""}]}',
                    {"parse_ok": True, "checkpoint_ids": ["CL-01"], "batch_id": "1/1", "model_name": "test-model"},
                ),
            ]
            findings, outcomes, events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="",
                logic_notes="",
                review_type="chart_qc_case_review",
                state=state,
                settings=object(),
                total_units=1,
            )

        self.assertEqual(findings, [])
        self.assertEqual(outcomes[0]["status"], "pass")
        self.assertEqual(mock_llm.call_count, 2)
        self.assertIn("JSON 输出重试硬约束", mock_llm.call_args_list[1].args[0])
        initial_source_context = mock_llm.call_args_list[0].kwargs["source_context"]
        self.assertNotIn("retry_attempt", initial_source_context)
        self.assertNotIn("retry_reason", initial_source_context)
        self.assertNotIn("retry_of_batch_id", initial_source_context)
        retry_source_context = mock_llm.call_args_list[1].kwargs["source_context"]
        self.assertEqual(retry_source_context["retry_attempt"], 1)
        self.assertEqual(retry_source_context["retry_reason"], "json_parse_failure")
        self.assertEqual(retry_source_context["retry_of_batch_id"], "1/1")
        self.assertEqual(events[0]["parse_ok"], False)
        self.assertEqual(events[0]["error_code"], "json_parse_truncated")
        self.assertTrue(events[0]["parse_retry_attempted"])
        self.assertTrue(events[0]["parse_retry_superseded"])
        self.assertTrue(events[0]["parse_retry_recovered"])
        self.assertTrue(events[1]["parse_retry_success"])
        self.assertEqual(state.get("runtime_diagnostics") or [], [])

    def test_hybrid_mode_resolves_high_confidence_fail_without_llm(self):
        unit = {
            "unit_id": "sd_homepage",
            "unit_name": "病案首页",
            "unit_type": "review",
            "task_template": "检查首页字段",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "SD-001",
                    "check": "出院时间是否完整",
                    "severity": "严重缺陷",
                    "source": "shandong_checklist",
                    "field": "出院时间",
                    "suggestion": "补录完整的出院时间。",
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [
            {
                "section_type": "医嘱单",
                "text": "出院时间：",
                "field_hints": [
                    {
                        "item_id": "SD-001",
                        "suggested_result": "fail",
                        "confidence": "high",
                        "reason": "empty_value",
                        "evidence": "出院时间：",
                        "notes": ["字段已出现但值为空。"],
                        "observed_labels": ["出院时间"],
                    }
                ],
            }
        ]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            findings, outcomes, llm_events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="山东 chart QC",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
                hybrid_deterministic_first=True,
            )

        mock_llm.assert_not_called()
        self.assertEqual(llm_events, [])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["finding_type"], "issue")
        self.assertIn("结构化字段提示", findings[0]["reasoning_path"])
        self.assertEqual(len(outcomes), 1)
        self.assertEqual(outcomes[0]["source"], "deterministic_hint")
        self.assertEqual(outcomes[0]["status"], "issue")

    def test_policy_threshold_allows_medium_confidence_fail_without_llm(self):
        unit = {
            "unit_id": "sd_homepage",
            "unit_name": "病案首页",
            "unit_type": "review",
            "task_template": "检查首页字段",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "SD-001",
                    "check": "出院时间是否完整",
                    "severity": "严重缺陷",
                    "source": "shandong_checklist",
                    "field": "出院时间",
                    "suggestion": "补录完整的出院时间。",
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [
            {
                "section_type": "医嘱单",
                "text": "出院时间：",
                "field_hints": [
                    {
                        "item_id": "SD-001",
                        "suggested_result": "fail",
                        "confidence": "medium",
                        "reason": "empty_value",
                        "evidence": "出院时间：",
                    }
                ],
            }
        ]
        policy = {
            "enabled": True,
            "hint_source": "document_field_hints",
            "fail_confidence_min": "medium",
            "pass_confidence_min": "medium",
            "unresolved_action": "fallback_to_llm",
            "policy_source": "policy",
            "warnings": [],
            "audit_events": [],
        }

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="山东 chart QC",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
                hybrid_deterministic_first=True,
                deterministic_hint_policy=policy,
            )

        mock_llm.assert_not_called()
        self.assertEqual(len(findings), 1)
        self.assertEqual(outcomes[0]["source"], "deterministic_hint")

    def test_policy_enabled_does_not_short_circuit_non_shandong_checkpoint(self):
        unit = {
            "unit_id": "other_source",
            "unit_name": "其它来源",
            "unit_type": "review",
            "task_template": "检查字段",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "SD-001",
                    "check": "出院时间是否完整",
                    "severity": "严重缺陷",
                    "source": "custom_checklist",
                    "field": "出院时间",
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [
            {
                "section_type": "医嘱单",
                "text": "出院时间：",
                "field_hints": [
                    {
                        "item_id": "SD-001",
                        "suggested_result": "fail",
                        "confidence": "high",
                        "reason": "empty_value",
                        "evidence": "出院时间：",
                    }
                ],
            }
        ]
        policy = {
            "enabled": True,
            "hint_source": "document_field_hints",
            "fail_confidence_min": "medium",
            "pass_confidence_min": "medium",
            "unresolved_action": "fallback_to_llm",
            "policy_source": "policy",
            "warnings": [],
            "audit_events": [],
        }

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"SD-001","result":"pass","reasoning":"ok","recommendation":""}]}',
                {"parse_ok": True, "checkpoint_ids": ["SD-001"], "batch_id": "1/1"},
            )
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="山东 chart QC",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
                hybrid_deterministic_first=True,
                deterministic_hint_policy=policy,
            )

        mock_llm.assert_called_once()
        self.assertEqual(findings, [])
        self.assertEqual(outcomes[0]["source"], "llm")

    def test_explicit_formal_qc_marker_short_circuits_non_shandong_checkpoint(self):
        unit = {
            "unit_id": "formal_marker",
            "unit_name": "显式形式质控",
            "unit_type": "review",
            "task_template": "检查字段",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "FORMAL-001",
                    "check": "出院时间是否完整",
                    "severity": "严重缺陷",
                    "source": "chart_qc_0516_formal_qc",
                    "field": "出院时间",
                    "suggestion": "补录完整的出院时间。",
                    "deterministic_formal_qc": {
                        "enabled": True,
                        "engine": "document_field_hints_v1",
                        "checker_type": "formal_qc",
                        "unresolved_action": "fallback_to_llm",
                    },
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [
            {
                "section_type": "医嘱单",
                "text": "出院时间：",
                "field_hints": [
                    {
                        "item_id": "FORMAL-001",
                        "suggested_result": "fail",
                        "confidence": "high",
                        "reason": "empty_value",
                        "evidence": "出院时间：",
                    }
                ],
            }
        ]
        policy = {
            "enabled": True,
            "hint_source": "document_field_hints",
            "fail_confidence_min": "high",
            "pass_confidence_min": "medium",
            "unresolved_action": "fallback_to_llm",
            "policy_source": "policy",
            "warnings": [],
            "audit_events": [],
        }

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="山东 chart QC",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
                hybrid_deterministic_first=True,
                deterministic_hint_policy=policy,
            )

        mock_llm.assert_not_called()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["_checkpoint_id"], "FORMAL-001")
        self.assertIn("形式质控规则引擎", findings[0]["reasoning_path"])
        self.assertEqual(outcomes[0]["source"], "deterministic_formal_qc")
        self.assertEqual(outcomes[0]["status"], "issue")
        self.assertIn("engine=document_field_hints_v1", outcomes[0]["rationale"])

    def test_formal_qc_marker_compiles_review_empty_value_to_issue(self):
        full_checkpoint = {
            "id": "FORMAL-EMPTY",
            "check": "出院时间是否完整",
            "severity": "严重缺陷",
            "source": "chart_qc_0516_formal_qc",
            "field": "出院时间",
            "suggestion": "补录完整的出院时间。",
            "deterministic_formal_qc": {
                "enabled": True,
                "engine": "document_field_hints_v1",
                "checker_type": "formal_qc",
                "unresolved_action": "fallback_to_llm",
            },
        }
        unit = {
            "unit_id": "formal_marker",
            "unit_name": "显式形式质控",
            "unit_type": "review",
            "task_template": "检查字段",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "FORMAL-EMPTY",
                    "check": "形式质控代码规则：出院时间是否完整",
                    "severity": "严重缺陷",
                    "source": "formal_rules",
                    "formal_rule_id": "formal_rule_empty",
                    "deterministic_formal_qc": {
                        "enabled": True,
                        "engine": "document_field_hints_v1",
                        "checker_type": "formal_qc",
                        "unresolved_action": "fallback_to_llm",
                    },
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [
            {
                "section_type": "医嘱单",
                "text": "出院时间：",
                "field_hints": [
                    {
                        "item_id": "FORMAL-EMPTY",
                        "suggested_result": "review",
                        "confidence": "medium",
                        "reason": "empty_value",
                        "evidence": "出院时间：",
                        "notes": ["字段已出现但值为空。"],
                        "observed_labels": ["出院时间"],
                    }
                ],
            }
        ]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="山东 chart QC",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
                hybrid_deterministic_first=True,
                formal_rules_by_checkpoint={
                    "formal_rule_empty": {
                        "formal_rule_id": "formal_rule_empty",
                        "checkpoint_id": "FORMAL-EMPTY",
                        "checkpoint": full_checkpoint,
                    },
                    "FORMAL-EMPTY": {
                        "formal_rule_id": "formal_rule_empty",
                        "checkpoint_id": "FORMAL-EMPTY",
                        "checkpoint": full_checkpoint,
                    },
                },
            )

        mock_llm.assert_not_called()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["_checkpoint_id"], "FORMAL-EMPTY")
        self.assertIn("原始提示结果=review", findings[0]["reasoning_path"])
        self.assertEqual(outcomes[0]["source"], "deterministic_formal_qc")
        self.assertEqual(outcomes[0]["status"], "issue")
        self.assertEqual(outcomes[0]["raw_result"], "fail")

    def test_formal_qc_marker_does_not_compile_low_confidence_value_present_pass(self):
        full_checkpoint = {
            "id": "FORMAL-PRESENT",
            "check": "出院记录诊断字段是否可判定",
            "severity": "一般缺陷",
            "source": "chart_qc_0516_formal_qc",
            "field": "诊断",
            "deterministic_formal_qc": {
                "enabled": True,
                "engine": "document_field_hints_v1",
                "checker_type": "formal_qc",
                "unresolved_action": "fallback_to_llm",
            },
        }
        unit = {
            "unit_id": "formal_marker",
            "unit_name": "显式形式质控",
            "unit_type": "review",
            "task_template": "检查字段",
            "section_selectors": [
                {"by": "semantic_role", "values": ["discharge_summary"], "required": True, "display_name": "出院记录"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "FORMAL-PRESENT",
                    "check": "形式质控代码规则：出院记录诊断字段是否可判定",
                    "severity": "一般缺陷",
                    "source": "formal_rules",
                    "formal_rule_id": "formal_rule_present",
                    "deterministic_formal_qc": {
                        "enabled": True,
                        "engine": "document_field_hints_v1",
                        "checker_type": "formal_qc",
                        "unresolved_action": "fallback_to_llm",
                    },
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [
            {
                "section_type": "出院记录",
                "text": "出院诊断：冠心病",
                "field_hints": [
                    {
                        "item_id": "FORMAL-PRESENT",
                        "suggested_result": "pass",
                        "confidence": "low",
                        "reason": "value_present",
                        "evidence": "出院诊断：冠心病",
                    }
                ],
            }
        ]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"FORMAL-PRESENT","result":"pass","reasoning":"ok","recommendation":""}]}',
                {"parse_ok": True, "checkpoint_ids": ["FORMAL-PRESENT"], "batch_id": "1/1"},
            )
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="山东 chart QC",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
                hybrid_deterministic_first=True,
                formal_rules_by_checkpoint={
                    "formal_rule_present": {
                        "formal_rule_id": "formal_rule_present",
                        "checkpoint_id": "FORMAL-PRESENT",
                        "checkpoint": full_checkpoint,
                    },
                    "FORMAL-PRESENT": {
                        "formal_rule_id": "formal_rule_present",
                        "checkpoint_id": "FORMAL-PRESENT",
                        "checkpoint": full_checkpoint,
                    },
                },
            )

        mock_llm.assert_called_once()
        batch_unit = mock_llm.call_args.args[1]
        self.assertEqual(batch_unit["checkpoints"][0]["check"], "出院记录诊断字段是否可判定")
        self.assertEqual(batch_unit["checkpoints"][0]["source"], "chart_qc_0516_formal_qc")
        self.assertEqual(findings, [])
        self.assertEqual(outcomes[0]["source"], "llm")

    def test_formal_qc_marker_requires_case_evidence_before_compiling_issue(self):
        unit = {
            "unit_id": "formal_marker",
            "unit_name": "显式形式质控",
            "unit_type": "review",
            "task_template": "检查字段",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "FORMAL-NO-EVIDENCE",
                    "check": "出院时间是否完整",
                    "severity": "严重缺陷",
                    "source": "chart_qc_0516_formal_qc",
                    "field": "出院时间",
                    "deterministic_formal_qc": {
                        "enabled": True,
                        "engine": "document_field_hints_v1",
                        "checker_type": "formal_qc",
                        "unresolved_action": "fallback_to_llm",
                    },
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [
            {
                "section_type": "医嘱单",
                "text": "医嘱单正文",
                "field_hints": [
                    {
                        "item_id": "FORMAL-NO-EVIDENCE",
                        "suggested_result": "review",
                        "confidence": "medium",
                        "reason": "empty_value",
                        "evidence": "",
                    }
                ],
            }
        ]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"FORMAL-NO-EVIDENCE","result":"insufficient_info","reasoning":"need evidence","recommendation":""}]}',
                {"parse_ok": True, "checkpoint_ids": ["FORMAL-NO-EVIDENCE"], "batch_id": "1/1"},
            )
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="山东 chart QC",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
                hybrid_deterministic_first=True,
            )

        mock_llm.assert_called_once()
        self.assertEqual(findings[0]["finding_type"], "insufficient_info")
        self.assertEqual(outcomes[0]["source"], "llm")

    def test_formal_qc_unresolved_direct_missing_items_becomes_issue_without_llm(self):
        unit = {
            "unit_id": "formal_marker",
            "unit_name": "显式形式质控",
            "unit_type": "review",
            "task_template": "检查字段",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "FORMAL-UNRESOLVED",
                    "check": "核心文书是否齐全",
                    "severity": "一般缺陷",
                    "source": "chart_qc_0516_formal_qc",
                    "field": "核心文书",
                    "check_field": "出院记录、入院记录",
                    "check_rule": "1.应该有出院记录；2.应该有入院记录",
                    "deterministic_formal_qc": {
                        "enabled": True,
                        "engine": "document_field_hints_v1",
                        "checker_type": "formal_qc",
                        "unresolved_action": "insufficient_info",
                    },
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [
            {
                "section_type": "医嘱单",
                "text": "医嘱单正文",
                "field_hints": [
                    {
                        "item_id": "FORMAL-UNRESOLVED",
                        "suggested_result": "review",
                        "confidence": "medium",
                        "reason": "field_not_found",
                        "evidence": "",
                    }
                ],
            }
        ]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="山东 chart QC",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
                hybrid_deterministic_first=True,
            )

        mock_llm.assert_not_called()
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["finding_type"], "issue")
        self.assertIn("缺失：", findings[0]["reasoning_path"])
        self.assertEqual(len(outcomes), 1)
        self.assertEqual(outcomes[0]["checkpoint_id"], "FORMAL-UNRESOLVED")
        self.assertEqual(outcomes[0]["status"], "issue")
        self.assertEqual(outcomes[0]["raw_result"], "fail")
        self.assertEqual(outcomes[0]["source"], "deterministic_formal_qc_missing")
        self.assertIn("缺失：", outcomes[0]["rationale"])
        self.assertIn("- 出院记录", outcomes[0]["rationale"])
        self.assertIn("- 入院记录", outcomes[0]["rationale"])
        self.assertNotIn("未确认", outcomes[0]["rationale"])
        self.assertNotIn("结构化字段", outcomes[0]["rationale"])
        self.assertIn("出院记录", outcomes[0]["missing_required_inputs"])
        self.assertIn("入院记录", outcomes[0]["missing_required_inputs"])

    def test_formal_qc_comparison_and_timing_rules_defer_to_llm_or_scoped_calculators(self):
        unit = {
            "unit_id": "chart_qc_0519_unit_3_x",
            "unit_name": "0519·病历书写",
            "unit_type": "review",
            "task_template": "检查形式质控规则",
            "section_selectors": [
                {"by": "semantic_role", "values": ["daily_progress_note"], "required": True, "display_name": "病程记录"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "3.2.1",
                    "check": "病历书写及时",
                    "severity": "一般缺陷",
                    "source": "chart_qc_0519_xlsx",
                    "check_field": "病程记录，医嘱",
                    "check_rule": (
                        "1.入院记录记录时间-入院时间<24小时；"
                        "2.首次病程记录记录时间-入院时间<8小时；"
                        "3.至少3天有一次病程记录；"
                        "4，如果医嘱中下“病危”在“停病危”之前，每天至少一次病程记录"
                    ),
                    "deterministic_formal_qc": {
                        "enabled": True,
                        "engine": "document_field_hints_v1",
                        "checker_type": "formal_qc",
                        "unresolved_action": "insufficient_info",
                    },
                },
                {
                    "id": "3.2.2",
                    "check": "病程记录完整，无粘贴复制情况",
                    "severity": "一般缺陷",
                    "source": "chart_qc_0519_xlsx",
                    "check_field": "病程记录",
                    "check_rule": "两次及以上病程记录内容相似度≥95%，则认为存在复制粘贴问题",
                    "deterministic_formal_qc": {
                        "enabled": True,
                        "engine": "document_field_hints_v1",
                        "checker_type": "formal_qc",
                        "unresolved_action": "insufficient_info",
                    },
                },
                {
                    "id": "3.3.2",
                    "check": "主要诊断编码选择正确，与病历书写相符",
                    "severity": "一般缺陷",
                    "source": "chart_qc_0519_xlsx",
                    "check_field": "病案首页，出院记录",
                    "check_rule": "首页中主要诊断与出院记录一致",
                    "deterministic_formal_qc": {
                        "enabled": True,
                        "engine": "document_field_hints_v1",
                        "checker_type": "formal_qc",
                        "unresolved_action": "insufficient_info",
                    },
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [
            {
                "section_type": "病程记录",
                "text": "2026-05-01 日常病程记录：患者病情平稳。\n2026-05-04 日常病程记录：继续观察。",
            }
        ]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":['
                '{"id":"3.2.1","result":"pass","reasoning":"LLM checked timing","recommendation":""},'
                '{"id":"3.3.2","result":"pass","reasoning":"LLM checked diagnosis consistency","recommendation":""}'
                ']}',
                {"parse_ok": True, "checkpoint_ids": ["3.2.1", "3.3.2"], "batch_id": "1/1"},
            )
            _findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="病历质控0519",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
                hybrid_deterministic_first=True,
            )

        mock_llm.assert_called_once()
        self.assertEqual([outcome["checkpoint_id"] for outcome in outcomes], ["3.2.2", "3.2.1", "3.3.2"])
        self.assertEqual(outcomes[0]["source"], "deterministic_0519_progress_similarity")
        self.assertEqual(outcomes[0]["status"], "pass")
        self.assertEqual({outcome["source"] for outcome in outcomes[1:]}, {"llm"})
        self.assertNotIn("deterministic_formal_qc_missing", {outcome["source"] for outcome in outcomes})
        self.assertFalse(any("缺失：" in str(outcome.get("rationale") or "") for outcome in outcomes))

    def test_chart_qc_0519_scoped_calculator_runs_before_generic_formal_hint(self):
        unit = {
            "unit_id": "chart_qc_0519_unit_3_x",
            "unit_name": "0519·病历书写",
            "unit_type": "review",
            "task_template": "检查形式质控规则",
            "section_selectors": [
                {"by": "semantic_role", "values": ["daily_progress_note"], "required": True, "display_name": "病程记录"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "3.2.2",
                    "check": "病程记录完整，无粘贴复制情况",
                    "severity": "一般缺陷",
                    "source": "chart_qc_0519_xlsx",
                    "check_field": "病程记录",
                    "check_rule": "两次及以上病程记录内容相似度≥95%，则认为存在复制粘贴问题",
                    "deterministic_formal_qc": {
                        "enabled": True,
                        "engine": "document_field_hints_v1",
                        "checker_type": "formal_qc",
                        "unresolved_action": "insufficient_info",
                    },
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [
            {
                "section_type": "病程记录",
                "text": "2026-05-01 日常病程记录：患者病情平稳。\n2026-05-04 日常病程记录：继续观察。",
                "field_hints": [
                    {
                        "item_id": "3.2.2",
                        "suggested_result": "fail",
                        "confidence": "high",
                        "reason": "legacy_hint_should_not_win",
                        "evidence": "旧字段提示误报复制粘贴",
                    }
                ],
            }
        ]
        policy = {
            "enabled": True,
            "hint_source": "document_field_hints",
            "fail_confidence_min": "high",
            "pass_confidence_min": "medium",
            "unresolved_action": "fallback_to_llm",
            "policy_source": "policy",
            "warnings": [],
            "audit_events": [],
        }

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            _findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="病历质控0519",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
                hybrid_deterministic_first=True,
                deterministic_hint_policy=policy,
            )

        mock_llm.assert_not_called()
        self.assertEqual(len(outcomes), 1)
        self.assertEqual(outcomes[0]["checkpoint_id"], "3.2.2")
        self.assertEqual(outcomes[0]["source"], "deterministic_0519_progress_similarity")
        self.assertEqual(outcomes[0]["status"], "pass")
        self.assertNotEqual(outcomes[0]["source"], "deterministic_formal_qc")

    def test_formal_rule_lookup_missing_fails_closed_without_llm(self):
        unit = {
            "unit_id": "formal_marker",
            "unit_name": "显式形式质控",
            "unit_type": "review",
            "task_template": "检查字段",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "FORMAL-MISSING",
                    "check": "形式质控代码规则：SD-0010",
                    "severity": "严重缺陷",
                    "source": "formal_rules",
                    "formal_rule_id": "formal_rule_missing",
                    "deterministic_formal_qc": {
                        "enabled": True,
                        "engine": "document_field_hints_v1",
                        "checker_type": "formal_qc",
                        "unresolved_action": "fallback_to_llm",
                    },
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        state: dict = {}

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm, patch(
            "app.graph.nodes.run_reasoning_units.audit_logger.warning"
        ) as mock_audit:
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=[{"section_type": "医嘱单", "text": "出院时间："}],
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="山东 chart QC",
                logic_notes="",
                review_type="chart_qc_case_review",
                state=state,
                settings=object(),
                total_units=1,
                hybrid_deterministic_first=True,
                formal_rules_by_checkpoint={},
            )

        mock_llm.assert_not_called()
        mock_audit.assert_called_once()
        self.assertEqual(findings, [])
        self.assertEqual(len(outcomes), 1)
        self.assertEqual(outcomes[0]["checkpoint_id"], "FORMAL-MISSING")
        self.assertEqual(outcomes[0]["status"], "insufficient")
        self.assertEqual(outcomes[0]["source"], "formal_rules")
        self.assertEqual(outcomes[0]["raw_result"], "formal_rule_lookup_missing")
        self.assertEqual(state["runtime_diagnostics"][0]["code"], "formal_rule_lookup_missing")
        self.assertIn("formal_rule_missing", state["runtime_diagnostics"][0]["detail"]["formal_rule_id"])

    def test_formal_qc_progress_marks_transition_to_llm_semantic_work(self):
        full_checkpoint = {
            "id": "FORMAL-EMPTY",
            "check": "出院时间是否完整",
            "severity": "严重缺陷",
            "source": "chart_qc_0516_formal_qc",
            "field": "出院时间",
            "deterministic_formal_qc": {
                "enabled": True,
                "engine": "document_field_hints_v1",
                "checker_type": "formal_qc",
                "unresolved_action": "fallback_to_llm",
            },
        }
        unit = {
            "unit_id": "formal_marker",
            "unit_name": "显式形式质控",
            "unit_type": "review",
            "task_template": "检查字段",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "FORMAL-EMPTY",
                    "check": "形式质控代码规则：SD-0010",
                    "severity": "严重缺陷",
                    "source": "formal_rules",
                    "formal_rule_id": "formal_rule_empty",
                    "deterministic_formal_qc": {
                        "enabled": True,
                        "engine": "document_field_hints_v1",
                        "checker_type": "formal_qc",
                        "unresolved_action": "fallback_to_llm",
                    },
                },
                {
                    "id": "SEMANTIC-001",
                    "check": "诊疗叙事是否一致",
                    "severity": "一般缺陷",
                    "source": "semantic_review",
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        state = {"_progress_callback": list().append}
        events: list = []
        state["_progress_callback"] = events.append
        sections = [
            {
                "section_type": "医嘱单",
                "text": "出院时间：",
                "field_hints": [
                    {
                        "item_id": "FORMAL-EMPTY",
                        "suggested_result": "review",
                        "confidence": "medium",
                        "reason": "empty_value",
                        "evidence": "出院时间：",
                    }
                ],
            }
        ]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"SEMANTIC-001","result":"pass","reasoning":"ok","recommendation":""}]}',
                {"parse_ok": True, "checkpoint_ids": ["SEMANTIC-001"], "batch_id": "1/1"},
            )
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="山东 chart QC",
                logic_notes="",
                review_type="chart_qc_case_review",
                state=state,
                settings=object(),
                total_units=1,
                hybrid_deterministic_first=True,
                formal_rules_by_checkpoint={
                    "formal_rule_empty": {
                        "formal_rule_id": "formal_rule_empty",
                        "checkpoint_id": "FORMAL-EMPTY",
                        "checkpoint": full_checkpoint,
                    },
                },
            )

        mock_llm.assert_called_once()
        self.assertEqual(len(findings), 1)
        self.assertEqual({outcome["checkpoint_id"] for outcome in outcomes}, {"FORMAL-EMPTY", "SEMANTIC-001"})
        self.assertTrue(
            any(
                event.status == "progress" and "进入 LLM 语义判断" in event.detail
                for event in events
            )
        )

    def test_policy_diagnostics_are_logged_once_per_resolver_call(self):
        policy = {
            "enabled": True,
            "policy_source": "policy",
            "warnings": [{"code": "deterministic_hint_policy.confidence_invalid"}],
            "audit_events": [{"event": "unresolved_action_unknown"}],
        }

        with patch("app.graph.nodes.run_reasoning_units.logger.warning") as mock_warning, patch(
            "app.graph.nodes.run_reasoning_units.audit_logger.warning"
        ) as mock_audit:
            log_deterministic_hint_policy_diagnostics(
                policy,
                context={
                    "caller": "run_reasoning_units",
                    "review_type": "chart_qc_case_review",
                    "unit_count": 8,
                },
            )

        mock_warning.assert_called_once()
        mock_audit.assert_called_once()
        warning_payload = mock_warning.call_args.args[1]
        audit_payload = mock_audit.call_args.args[1]
        self.assertEqual(warning_payload["unit_count"], 8)
        self.assertEqual(audit_payload["unit_count"], 8)
        self.assertEqual(warning_payload["code"], "deterministic_hint_policy.confidence_invalid")
        self.assertEqual(audit_payload["event"], "unresolved_action_unknown")

    def test_policy_takes_precedence_over_legacy_bool_conflict(self):
        policy = {
            "enabled": False,
            "policy_source": "policy",
            "warnings": [],
            "audit_events": [],
        }

        with patch("app.graph.nodes.run_reasoning_units.logger.warning") as mock_warning:
            resolved = _resolve_standalone_deterministic_policy(
                deterministic_hint_policy=policy,
                hybrid_deterministic_first=True,
                unit_name="病案首页",
            )

        self.assertFalse(resolved["enabled"])
        self.assertIn(
            "deterministic_hint_policy.legacy_bool_conflict",
            {item.get("code") for item in resolved["warnings"]},
        )
        mock_warning.assert_called_once()

    def test_hybrid_mode_only_sends_unresolved_checkpoints_to_llm(self):
        unit = {
            "unit_id": "sd_homepage",
            "unit_name": "病案首页",
            "unit_type": "review",
            "task_template": "检查首页字段",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "SD-001",
                    "check": "出院时间是否完整",
                    "severity": "严重缺陷",
                    "source": "shandong_checklist",
                    "field": "出院时间",
                    "suggestion": "补录完整的出院时间。",
                },
                {
                    "id": "SD-002",
                    "check": "签名是否完整",
                    "severity": "一般缺陷",
                    "source": "shandong_checklist",
                    "field": "签名",
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [
            {
                "section_type": "医嘱单",
                "text": "出院时间：",
                "field_hints": [
                    {
                        "item_id": "SD-001",
                        "suggested_result": "fail",
                        "confidence": "high",
                        "reason": "empty_value",
                        "evidence": "出院时间：",
                        "notes": ["字段已出现但值为空。"],
                        "observed_labels": ["出院时间"],
                    },
                    {
                        "item_id": "SD-002",
                        "suggested_result": "review",
                        "confidence": "medium",
                        "reason": "field_not_found",
                        "evidence": "",
                        "notes": ["当前规则没有稳定命中字段标签。"],
                        "observed_labels": [],
                    },
                ],
            }
        ]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"SD-002","result":"pass","reasoning":"结论：[pass] 签名完整","recommendation":""}]}',
                {"parse_ok": True, "checkpoint_ids": ["SD-002"], "batch_id": "1/1"},
            )
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="山东 chart QC",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                total_units=1,
                hybrid_deterministic_first=True,
            )

        mock_llm.assert_called_once()
        batch_unit = mock_llm.call_args.args[1]
        self.assertEqual([cp["id"] for cp in batch_unit["checkpoints"]], ["SD-002"])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["_checkpoint_id"], "SD-001")
        self.assertEqual({outcome["checkpoint_id"] for outcome in outcomes}, {"SD-001", "SD-002"})
        self.assertEqual(
            {outcome["source"] for outcome in outcomes},
            {"deterministic_hint", "llm"},
        )


if __name__ == "__main__":
    unittest.main()
