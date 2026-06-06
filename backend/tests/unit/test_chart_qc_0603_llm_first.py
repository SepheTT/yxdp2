from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


class ChartQc0603PackageTests(unittest.TestCase):
    def test_generated_package_uses_check_rule_contract(self) -> None:
        root = Path(__file__).resolve().parents[3] / "backend/app/chart_platform/method_packages/chart_qc_0603_v1"
        rules = json.loads((root / "source/rules_0603.json").read_text(encoding="utf-8"))["rules"]
        self.assertEqual(len(rules), 68)
        self.assertEqual(sum(1 for rule in rules if rule.get("default_pass")), 26)
        self.assertEqual(sum(1 for rule in rules if str(rule.get("check_rule") or "").strip()), 42)
        rule_111 = next(rule for rule in rules if rule["rule_code"] == "1.1.1")
        self.assertIn("入院记录包括", rule_111["rule_name"])
        self.assertNotEqual(rule_111["rule_name"], rule_111["rule_title"])
        rule_161 = next(rule for rule in rules if rule["rule_code"] == "1.6.1")
        self.assertTrue(rule_161["default_pass"])
        self.assertEqual(rule_161["rule_name"], "默认符合（检查规则为空，未实际核查）")
        facts_contract = json.loads((root / "source/facts_contract.json").read_text(encoding="utf-8"))
        self.assertEqual(facts_contract["contract_id"], "chart_qc_0603_v1")

    def test_package_does_not_declare_legacy_v2_pipeline_or_reference_kb(self) -> None:
        root = Path(__file__).resolve().parents[3] / "backend/app/chart_platform/method_packages/chart_qc_0603_v1"
        config = json.loads((root / "source/skill_config.json").read_text(encoding="utf-8"))
        self.assertNotIn("pipeline", config)
        self.assertNotIn("pipeline_plan", config)
        self.assertNotIn("pipeline_plan_status", config)
        self.assertNotIn("required_assets", config)
        self.assertEqual(config.get("evidence_policy"), {"priority": ["case_chunk"]})

        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="skill-0603",
            capability_type="chart_qc",
            skill_version={"skill_config_json": json.dumps(config)},
            settings=SimpleNamespace(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("skill-0603",),
                v2_runner_capability_allowlist=("chart_qc",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "no_pipeline_plan")


class ChartQc0603MapTests(unittest.TestCase):
    def _schema(self) -> dict:
        return {
            "sections": [
                {"section_type": "病案首页", "is_required": True, "semantic_roles": ["cover_sheet"], "keywords": ["病案首页"]},
                {"section_type": "入院记录", "is_required": True, "semantic_roles": ["admission_record"], "keywords": ["入院记录"]},
                {"section_type": "出院记录", "is_required": True, "semantic_roles": ["discharge_summary"], "keywords": ["出院记录"]},
            ]
        }

    def test_quote_validation_accepts_normalized_ocr_text(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import quote_lands_in_text

        self.assertTrue(quote_lands_in_text("出院医嘱：不适随诊", "出 院 医 嘱 ：\n 不适 随诊。"))
        self.assertFalse(quote_lands_in_text("授权委托书", "入院记录 主诉 现病史"))

    def test_candidate_fact_items_extracts_admission_record_fields(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import _candidate_fact_items, build_ocr_line_index

        line_index = build_ocr_line_index(
            [
                {
                    "global_page_no": 1,
                    "text": "\n".join(
                        [
                            "# 入院记录",
                            "患者姓名：张三 性别：女 年龄：84岁 民族：汉族 婚姻：已婚 入院时间：2024-09-05 16:21 记录时间：2024-09-05 16:31 病史陈述者：家属",
                            "主诉：肺癌诊疗史8年余，进食差半月。",
                            "现病史：患者半月前食欲下降。",
                            "既往史：高血压病史10余年。",
                            "个人史：久居当地，无烟酒嗜好。",
                            "月经及婚姻史：已绝经，适龄结婚。",
                            "家族史：否认遗传疾病。",
                            "## 体格检查",
                            "T 36.3℃ P 100次/分 R 21次/分 BP 118/77mmHg",
                        ]
                    ),
                }
            ]
        )

        facts = _candidate_fact_items(line_index)
        keys = {fact["fact_key"] for fact in facts}

        self.assertIn("admission_record_general_info_present", keys)
        self.assertIn("admission_record_chief_complaint_present", keys)
        self.assertIn("admission_record_past_history_present", keys)
        self.assertIn("admission_record_menstrual_reproductive_history_present", keys)
        self.assertIn("admission_physical_vitals_present", keys)

    def test_structured_output_coerces_map_builder_wrappers(self) -> None:
        from app.llm.structured_output import ChartQc0603MapBuilderResult

        parsed = ChartQc0603MapBuilderResult.model_validate(
            {
                "medical_record_map": {
                    "documents": {
                        "a": {
                            "doc_type": "出院记录",
                            "title": "出院记录",
                            "start_page": "2",
                            "start_line": "1",
                            "end_page": "2",
                            "end_line": "3",
                            "evidence_quote": "出院记录",
                        }
                    },
                    "qc_ready_facts": {
                        "discharge_followup_instruction_present": {
                            "value": True,
                            "evidence_quote": "出院医嘱：不适随诊",
                        }
                    },
                }
            }
        ).model_dump()

        self.assertEqual(parsed["documents"][0]["doc_type"], "出院记录")
        self.assertEqual(parsed["qc_ready_facts"][0]["fact_key"], "discharge_followup_instruction_present")

    def test_structured_output_coerces_map_builder_scalar_ids(self) -> None:
        from app.llm.structured_output import ChartQc0603MapBuilderResult

        parsed = ChartQc0603MapBuilderResult.model_validate(
            {
                "documents": [
                    {
                        "doc_id": 1,
                        "doc_type": "入院记录",
                        "title": "入院记录",
                        "start_page": "3",
                        "start_line": "5",
                        "end_page": "4",
                        "end_line": "9",
                        "evidence_quote": "入院记录",
                    }
                ],
                "qc_ready_facts": [
                    {
                        "fact_key": 123,
                        "doc_id": 1,
                        "page": "3",
                        "line": "8",
                        "evidence_quote": "主诉：肺癌诊疗史8年余",
                    }
                ],
            }
        ).model_dump()

        self.assertEqual(parsed["documents"][0]["doc_id"], "1")
        self.assertEqual(parsed["documents"][0]["start_page"], 3)
        self.assertEqual(parsed["qc_ready_facts"][0]["fact_key"], "123")
        self.assertEqual(parsed["qc_ready_facts"][0]["doc_id"], "1")

    def test_structured_output_coerces_map_builder_warning_strings(self) -> None:
        from app.llm.structured_output import ChartQc0603MapBuilderResult

        parsed = ChartQc0603MapBuilderResult.model_validate(
            {
                "documents": [],
                "warnings": ["窗口截断不确定", {"code": "partial", "message": "部分识别"}],
            }
        ).model_dump()

        self.assertEqual(parsed["warnings"][0]["code"], "llm_warning")
        self.assertEqual(parsed["warnings"][0]["message"], "窗口截断不确定")
        self.assertEqual(parsed["warnings"][1]["code"], "partial")

    def test_structured_output_coerces_map_builder_inventory_strings(self) -> None:
        from app.llm.structured_output import ChartQc0603MapBuilderResult

        parsed = ChartQc0603MapBuilderResult.model_validate(
            {
                "documents": [],
                "document_inventory": ["病案首页", {"label": "入院记录", "status": "present"}],
            }
        ).model_dump()

        self.assertEqual(parsed["document_inventory"][0]["label"], "病案首页")
        self.assertEqual(parsed["document_inventory"][0]["status"], "uncertain")
        self.assertEqual(parsed["document_inventory"][1]["label"], "入院记录")

    def test_llm_map_builder_validates_quotes_and_facts(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import build_medical_record_map_with_llm

        class FakeClient:
            def call_structured(self, **kwargs):
                if kwargs.get("task_name") == "chart_qc_0603_fact_extractor":
                    return (
                        {
                            "extracted_facts": [
                                {
                                    "fact_key": "discharge_followup_instruction_present",
                                    "value": True,
                                    "value_text": "存在",
                                    "doc_id": "doc_0001",
                                    "page": 2,
                                    "line": 3,
                                    "evidence_quote": "出院医嘱：不适随诊",
                                    "confidence": 0.9,
                                }
                            ],
                            "qc_ready_facts": [
                                {
                                    "fact_key": "discharge_followup_instruction_present",
                                    "value": True,
                                    "value_text": "存在",
                                    "doc_id": "doc_0001",
                                    "page": 2,
                                    "line": 3,
                                    "evidence_quote": "出院医嘱：不适随诊",
                                    "confidence": 0.9,
                                }
                            ],
                            "timeline": [],
                            "warnings": [],
                        },
                        {"llm_mode": "test"},
                    )
                return (
                    {
                        "documents": [
                            {
                                "doc_id": "out",
                                "doc_type": "出院记录",
                                "title": "出院记录",
                                "start_page": 2,
                                "start_line": 1,
                                "end_page": 2,
                                "end_line": 3,
                                "evidence_quote": "出院记录",
                                "confidence": 0.92,
                            }
                        ],
                        "warnings": [],
                    },
                    {"llm_mode": "test"},
                )

        with patch("app.llm.client.get_llm_client", return_value=FakeClient()):
            medical_map, warnings, stats = build_medical_record_map_with_llm(
                case_id="case-1",
                case_version=1,
                run_id="run-1",
                section_schema_hash="schema",
                section_schema=self._schema(),
                parsed_pages=[
                    {"global_page_no": 2, "text": "出院记录\n出院诊断：肺炎\n出院医嘱：不适随诊。"}
                ],
            )

        self.assertEqual(medical_map["source"], "llm")
        self.assertEqual(stats["llm_calls"], 1)
        self.assertEqual(stats["fact_extractor_llm_calls"], 1)
        self.assertEqual(medical_map["documents"][0]["classification"]["status"], "present")
        self.assertEqual(medical_map["qc_ready_facts"][0]["validation_status"], "validated")
        self.assertEqual(medical_map["normalization_debug"]["schema_version"], "chart_qc_0603_normalization_debug_v1")
        self.assertGreaterEqual(medical_map["normalization_debug"]["counts"]["candidate_hints"], 1)
        self.assertEqual(warnings, [])

    def test_fact_extractor_quote_failure_downgrades_fact_to_uncertain(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import build_medical_record_map_with_llm

        class FakeClient:
            def call_structured(self, **kwargs):
                if kwargs.get("task_name") == "chart_qc_0603_fact_extractor":
                    return (
                        {
                            "extracted_facts": [],
                            "qc_ready_facts": [
                                {
                                    "fact_key": "discharge_followup_instruction_present",
                                    "value": True,
                                    "value_text": "存在",
                                    "doc_id": "doc_0001",
                                    "page": 2,
                                    "line": 3,
                                    "evidence_quote": "模型编造的随诊告知",
                                    "confidence": 0.9,
                                }
                            ],
                            "timeline": [],
                            "warnings": [],
                        },
                        {"llm_mode": "test"},
                    )
                return (
                    {
                        "documents": [
                            {
                                "doc_id": "out",
                                "doc_type": "出院记录",
                                "title": "出院记录",
                                "start_page": 2,
                                "start_line": 1,
                                "end_page": 2,
                                "end_line": 3,
                                "evidence_quote": "出院记录",
                                "confidence": 0.92,
                            }
                        ],
                        "warnings": [],
                    },
                    {"llm_mode": "test"},
                )

        with patch("app.llm.client.get_llm_client", return_value=FakeClient()):
            medical_map, warnings, stats = build_medical_record_map_with_llm(
                case_id="case-1",
                case_version=1,
                run_id="run-1",
                section_schema_hash="schema",
                section_schema=self._schema(),
                parsed_pages=[
                    {"global_page_no": 2, "text": "出院记录\n出院诊断：肺炎\n出院医嘱：注意休息。"}
                ],
            )

        self.assertEqual(stats["fact_extractor_llm_calls"], 1)
        self.assertEqual(medical_map["qc_ready_facts"][0]["validation_status"], "uncertain")
        self.assertTrue(any(warning.get("code") == "llm_fact_quote_validation_failed" for warning in warnings))

    def test_llm_map_empty_response_repairs_from_candidate_hints(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import build_medical_record_map_with_llm

        class FakeClient:
            def call_structured(self, **_kwargs):
                return (
                    {
                        "documents": [],
                        "document_inventory": [],
                        "possible_case_features": {},
                        "case_features": {},
                        "extracted_facts": [],
                        "qc_ready_facts": [],
                        "timeline": [],
                        "warnings": [],
                    },
                    {"llm_mode": "test"},
                )

        with patch("app.llm.client.get_llm_client", return_value=FakeClient()):
            medical_map, warnings, stats = build_medical_record_map_with_llm(
                case_id="case-1",
                case_version=1,
                run_id="run-1",
                section_schema_hash="schema",
                section_schema=self._schema(),
                parsed_pages=[
                    {
                        "global_page_no": 2,
                        "text": "# 出院记录\n出院诊断：肺炎\n出院医嘱：注意休息，不适随诊。",
                    }
                ],
            )

        self.assertEqual(medical_map["source"], "llm_candidate_repair")
        self.assertTrue(stats["candidate_repair_used"])
        self.assertGreaterEqual(medical_map["counts"]["validated_documents"], 1)
        self.assertEqual(medical_map["qc_ready_facts"][0]["fact_key"], "discharge_followup_instruction_present")
        self.assertEqual(medical_map["qc_ready_facts"][0]["validation_status"], "validated")
        self.assertEqual(warnings[0]["code"], "llm_map_empty_repaired_from_candidates")

    def test_candidate_facts_extract_upper_round_time_and_plan(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import _candidate_fact_items, build_ocr_line_index

        line_index = build_ocr_line_index(
            [
                {
                    "global_page_no": 5,
                    "text": "2024-09-06 08:30\n副主任医师查房记录\n分析病情后嘱继续抗感染治疗，完善尿培养，密切观察病情变化。",
                }
            ]
        )

        facts = _candidate_fact_items(line_index)
        by_key = {item["fact_key"]: item for item in facts}

        self.assertIn("first_superior_round_time", by_key)
        self.assertIn("first_superior_round_has_plan", by_key)
        self.assertIn("2024-09-06 08:30", by_key["first_superior_round_time"]["evidence_quote"])
        self.assertIn("继续抗感染治疗", by_key["first_superior_round_has_plan"]["evidence_quote"])

    def test_candidate_facts_extract_consultation_and_death_times(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import _candidate_fact_items, build_ocr_line_index

        line_index = build_ocr_line_index(
            [
                {
                    "global_page_no": 13,
                    "text": "会诊类型：急会诊\n申请时间：2024-09-10 16:56\n急会诊到达时间：2024-09-10 17:00:00 记录时间：2024-09-10 17:00",
                },
                {
                    "global_page_no": 46,
                    "text": "死亡时间：2024-09-18 06:30\n死亡病例讨论结论记录\n讨论日期：2024-9-18 09:00",
                },
            ]
        )

        facts = _candidate_fact_items(line_index)
        by_key = {item["fact_key"]: item for item in facts}

        self.assertIn("consultation_request_time", by_key)
        self.assertIn("consultation_arrival_time", by_key)
        self.assertIn("consultation_opinion_time", by_key)
        self.assertIn("death_time", by_key)
        self.assertIn("death_discussion_time", by_key)
        self.assertIn("2024-09-10 16:56", by_key["consultation_request_time"]["value_text"])
        self.assertIn("2024-9-18 09:00", by_key["death_discussion_time"]["value_text"])

    def test_candidate_facts_are_scoped_to_required_document_type(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import (
            _candidate_fact_items,
            _scope_candidate_fact_items,
            build_ocr_line_index,
        )

        line_index = build_ocr_line_index(
            [
                {"global_page_no": 1, "text": "病案首页\n入院日期：2024-09-05 16:21"},
                {"global_page_no": 2, "text": "入院记录\n入院时间：2024-09-05 16:21"},
            ]
        )
        docs = [
            {
                "doc_id": "doc_cover",
                "section_type": "病案首页",
                "display_name": "病案首页",
                "source_ranges": [{"start_page": 1, "start_line": 1, "end_page": 1, "end_line": 2}],
                "classification": {"status": "present"},
            },
            {
                "doc_id": "doc_admission",
                "section_type": "入院记录",
                "display_name": "入院记录",
                "source_ranges": [{"start_page": 2, "start_line": 1, "end_page": 2, "end_line": 2}],
                "classification": {"status": "present"},
            },
        ]

        scoped = _scope_candidate_fact_items(_candidate_fact_items(line_index), docs)
        cover_facts = [item for item in scoped if item.get("fact_key") == "cover_sheet_admission_time"]

        self.assertTrue(any(item.get("doc_id") == "doc_cover" and item.get("source_scope_status") == "validated" for item in cover_facts))
        self.assertTrue(any(item.get("doc_id") == "doc_admission" and item.get("source_scope_status") == "source_scope_mismatch" for item in cover_facts))

    def test_derive_case_features_includes_rescue_inventory_signal(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import derive_possible_case_features

        features = derive_possible_case_features("", [{"section_type": "抢救记录"}])

        self.assertTrue(features["has_rescue"])

    def test_llm_map_partial_documents_are_augmented_from_candidate_hints(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import build_medical_record_map_with_llm

        class FakeClient:
            def call_structured(self, **_kwargs):
                return (
                    {
                        "documents": [
                            {
                                "doc_id": "out",
                                "doc_type": "出院记录",
                                "title": "出院记录",
                                "start_page": 3,
                                "start_line": 1,
                                "end_page": 3,
                                "end_line": 2,
                                "evidence_quote": "出院记录",
                                "confidence": 0.92,
                            }
                        ],
                        "warnings": [],
                    },
                    {"llm_mode": "test"},
                )

        with patch("app.llm.client.get_llm_client", return_value=FakeClient()):
            medical_map, warnings, stats = build_medical_record_map_with_llm(
                case_id="case-1",
                case_version=1,
                run_id="run-1",
                section_schema_hash="schema",
                section_schema=self._schema(),
                parsed_pages=[
                    {"global_page_no": 1, "text": "病案首页\n入院时间 2024-01-01"},
                    {"global_page_no": 2, "text": "入院记录\n主诉：咳嗽"},
                    {"global_page_no": 3, "text": "出院记录\n出院医嘱：不适随诊。"},
                ],
            )

        self.assertEqual(medical_map["source"], "llm_candidate_augmented")
        self.assertTrue(stats["candidate_augmented_used"])
        self.assertGreaterEqual(stats["candidate_supplement_count"], 2)
        self.assertGreaterEqual(medical_map["counts"]["validated_documents"], 3)
        self.assertEqual(warnings[0]["code"], "llm_map_augmented_from_candidates")

    def test_candidate_supplement_stops_before_existing_llm_document(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import (
            _candidate_document_hints,
            _raw_documents_from_candidate_hints,
            build_ocr_line_index,
        )

        line_index = build_ocr_line_index(
            [
                {"global_page_no": 7, "text": "病程记录\n患者今日一般情况尚可。"},
                {"global_page_no": 8, "text": "继续病程内容。"},
                {"global_page_no": 9, "text": "手术记录\n手术名称：深静脉置管术。"},
                {"global_page_no": 10, "text": "术后记录内容。"},
            ]
        )
        allowed_types = [
            {"label": "日常病程记录", "keywords": ["病程记录"]},
            {"label": "手术记录", "keywords": ["手术记录"]},
        ]
        hints = _candidate_document_hints(line_index["lines"], allowed_types)
        docs = _raw_documents_from_candidate_hints(
            hints,
            line_index,
            boundary_docs=[
                {
                    "doc_id": "llm_surgery",
                    "doc_type": "手术记录",
                    "start_page": 9,
                    "start_line": 1,
                    "end_page": 10,
                    "end_line": 1,
                    "evidence_quote": "手术记录",
                }
            ],
        )

        progress_doc = next(doc for doc in docs if doc["doc_type"] == "日常病程记录")
        self.assertEqual(progress_doc["start_page"], 7)
        self.assertEqual(progress_doc["end_page"], 8)

    def test_candidate_supplement_is_capped_when_no_next_boundary_exists(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import (
            _candidate_document_hints,
            _raw_documents_from_candidate_hints,
            build_ocr_line_index,
        )

        line_index = build_ocr_line_index(
            [
                {"global_page_no": 7, "text": "病程记录\n患者今日一般情况尚可。"},
                {"global_page_no": 8, "text": "继续病程内容。"},
                {"global_page_no": 9, "text": "检查报告内容。"},
                {"global_page_no": 10, "text": "医嘱单内容。"},
            ]
        )
        hints = _candidate_document_hints(
            line_index["lines"],
            [{"label": "日常病程记录", "keywords": ["病程记录"]}],
        )
        docs = _raw_documents_from_candidate_hints(hints, line_index)

        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0]["start_page"], 7)
        self.assertEqual(docs[0]["end_page"], 8)

    def test_page1_cover_sheet_fallback_creates_homepage_document_and_scopes_facts(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import build_medical_record_map_with_llm

        class FakeClient:
            def call_structured(self, **kwargs):
                if kwargs.get("task_name") == "chart_qc_0603_fact_extractor":
                    return ({"extracted_facts": [], "qc_ready_facts": [], "timeline": [], "warnings": []}, {"llm_mode": "test"})
                return (
                    {
                        "documents": [
                            {
                                "doc_id": "admission",
                                "doc_type": "入院记录",
                                "title": "入院记录",
                                "start_page": 3,
                                "start_line": 1,
                                "end_page": 3,
                                "end_line": 2,
                                "evidence_quote": "入院记录",
                                "confidence": 0.9,
                            }
                        ],
                        "warnings": [],
                    },
                    {"llm_mode": "test"},
                )

        with patch("app.llm.client.get_llm_client", return_value=FakeClient()):
            medical_map, warnings, stats = build_medical_record_map_with_llm(
                case_id="case-1",
                case_version=1,
                run_id="run-1",
                section_schema_hash="schema",
                section_schema=self._schema(),
                parsed_pages=[
                    {
                        "global_page_no": 1,
                        "text": "住院号 123 入院时间2024-09-05 16:21 出院时间2024-09-18 06:30 实际住院13天\n肺恶性肿瘤主要诊断：C34.900x001",
                    },
                    {"global_page_no": 2, "text": "手术及操作编码 肛门病损切除术 离院方式：死亡"},
                    {"global_page_no": 3, "text": "入院记录\n主诉：进食差半月。"},
                ],
            )

        cover_doc = next(doc for doc in medical_map["documents"] if doc["section_type"] == "病案首页")
        self.assertEqual(cover_doc["source_ranges"][0]["start_page"], 1)
        self.assertEqual(cover_doc["source_ranges"][0]["end_page"], 2)
        inventory = {item["label"]: item for item in medical_map["document_inventory"]}
        self.assertEqual(inventory["病案首页"]["status"], "present")
        cover_facts = [fact for fact in medical_map["qc_ready_facts"] if str(fact.get("fact_key") or "").startswith("cover_sheet_")]
        self.assertTrue(cover_facts)
        self.assertTrue(all(fact.get("validation_status") == "validated" for fact in cover_facts))
        self.assertTrue(stats["cover_sheet_page1_fallback_used"])
        self.assertTrue(any(warning.get("code") == "cover_sheet_page1_fallback" for warning in warnings))

    def test_llm_map_quote_failure_raises_for_fallback(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import build_medical_record_map_with_llm

        class FakeClient:
            def call_structured(self, **_kwargs):
                return (
                    {
                        "documents": [
                            {
                                "doc_type": "出院记录",
                                "title": "出院记录",
                                "start_page": 1,
                                "start_line": 1,
                                "end_page": 1,
                                "end_line": 1,
                                "evidence_quote": "不存在的标题",
                                "confidence": 0.95,
                            }
                        ]
                    },
                    {"llm_mode": "test"},
                )

        with patch("app.llm.client.get_llm_client", return_value=FakeClient()):
            with self.assertRaises(ValueError):
                build_medical_record_map_with_llm(
                    case_id="case-1",
                    case_version=1,
                    run_id="run-1",
                    section_schema_hash="schema",
                    section_schema=self._schema(),
                    parsed_pages=[{"global_page_no": 1, "text": "主诉：咳嗽。现病史：发热三天。"}],
                )

    def test_llm_map_document_validation_can_use_title_when_quote_drifts(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import build_medical_record_map_with_llm

        class FakeClient:
            def call_structured(self, **_kwargs):
                return (
                    {
                        "documents": [
                            {
                                "doc_type": "出院记录",
                                "title": "出院记录",
                                "start_page": 2,
                                "start_line": 1,
                                "end_page": 2,
                                "end_line": 3,
                                "evidence_quote": "模型给了不存在的长quote",
                                "confidence": 0.9,
                            }
                        ]
                    },
                    {"llm_mode": "test"},
                )

        with patch("app.llm.client.get_llm_client", return_value=FakeClient()):
            medical_map, warnings, _stats = build_medical_record_map_with_llm(
                case_id="case-1",
                case_version=1,
                run_id="run-1",
                section_schema_hash="schema",
                section_schema=self._schema(),
                parsed_pages=[{"global_page_no": 2, "text": "出院记录\n出院诊断：肺炎\n出院医嘱：不适随诊。"}],
            )

        self.assertEqual(medical_map["documents"][0]["classification"]["status"], "present")
        self.assertEqual(medical_map["documents"][0]["evidence_quote"], "出院记录")
        self.assertEqual(warnings, [])

    def test_ensure_map_falls_back_to_rule_sections_when_llm_map_fails(self) -> None:
        from app.graph.nodes.chart_qc_0603 import ensure_current_medical_record_map

        state = {
            "case_id": "",
            "case_version": 1,
            "run_id": "run-1",
            "runtime_options": {"rebuild_medical_record_map": True},
            "parsed_pages": [{"global_page_no": 1, "text": "病案首页"}],
            "review_types": ["chart_qc_case_review"],
            "skill_authoring_bundle": {
                "chart_qc_case_review": {
                    "facts_contract": {"contract_id": "chart_qc_0603_v1"},
                    "section_schema": self._schema(),
                }
            },
            "document_sections_bundle": {
                "chart_qc_case_review": {
                    "scan_summary": {"total_chars": 20, "total_pages": 1, "sections_found": 1},
                    "section_files": [
                        {"index": 0, "section_type": "病案首页", "pages": [1], "text": "病案首页 入院时间", "char_count": 20}
                    ],
                }
            },
        }
        with patch("app.graph.nodes.chart_qc_0603.build_medical_record_map_with_llm", side_effect=ValueError("bad-map")):
            new_state = ensure_current_medical_record_map(state, conn=None)

        self.assertEqual(new_state["chart_qc_0603_medical_record_map"]["source"], "fallback_rule")
        self.assertEqual(new_state["chart_qc_0603_map_generation_stats"]["source"], "fallback_rule")

    def test_core_document_absent_requires_clean_map(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import build_medical_record_map_from_sections

        medical_map, warnings = build_medical_record_map_from_sections(
            case_id="case-1",
            case_version=1,
            run_id="run-1",
            section_schema_hash="schema",
            section_schema=self._schema(),
            document_sections={
                "scan_summary": {"total_chars": 100, "total_pages": 2, "sections_found": 2},
                "section_files": [
                    {"index": 0, "section_type": "病案首页", "pages": [1], "text": "住院病案首页 入院时间 2024-01-01", "char_count": 30},
                    {"index": 1, "section_type": "入院记录", "pages": [2], "text": "入院记录 主诉 现病史", "char_count": 20},
                ],
            },
            source="test",
        )
        self.assertEqual(warnings, [])
        inventory = {item["label"]: item for item in medical_map["document_inventory"]}
        self.assertEqual(inventory["出院记录"]["status"], "absent")
        self.assertEqual(inventory["出院记录"]["confidence_level"], "high")

    def test_body_field_anchor_does_not_downgrade_absent_to_uncertain(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import build_medical_record_map_from_sections

        medical_map, _warnings = build_medical_record_map_from_sections(
            case_id="case-1",
            case_version=1,
            run_id="run-1",
            section_schema_hash="schema",
            section_schema=self._schema(),
            document_sections={
                "scan_summary": {"total_chars": 100, "total_pages": 2, "sections_found": 2},
                "section_files": [
                    {"index": 0, "section_type": "病案首页", "pages": [1], "text": "住院病案首页", "char_count": 10},
                    {"index": 1, "section_type": "入院记录", "pages": [2], "text": "入院记录 出院诊断 出院医嘱", "char_count": 30},
                ],
            },
            source="test",
        )
        inventory = {item["label"]: item for item in medical_map["document_inventory"]}
        self.assertEqual(inventory["出院记录"]["status"], "absent")
        self.assertEqual(inventory["出院记录"]["confidence_level"], "high")

    def test_page_title_anchor_downgrades_absent_to_uncertain(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import build_medical_record_map_from_sections

        medical_map, _warnings = build_medical_record_map_from_sections(
            case_id="case-1",
            case_version=1,
            run_id="run-1",
            section_schema_hash="schema",
            section_schema=self._schema(),
            document_sections={
                "scan_summary": {"total_chars": 100, "total_pages": 2, "sections_found": 2},
                "section_files": [
                    {"index": 0, "section_type": "病案首页", "pages": [1], "text": "住院病案首页", "char_count": 10},
                    {"index": 1, "section_type": "入院记录", "pages": [2], "text": "# 出院记录\n出院诊断 出院医嘱", "char_count": 30},
                ],
            },
            source="test",
        )
        inventory = {item["label"]: item for item in medical_map["document_inventory"]}
        self.assertEqual(inventory["出院记录"]["status"], "uncertain")

    def test_cover_sheet_body_field_anchor_does_not_downgrade_absent_to_uncertain(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import build_medical_record_map_from_sections

        medical_map, _warnings = build_medical_record_map_from_sections(
            case_id="case-1",
            case_version=1,
            run_id="run-1",
            section_schema_hash="schema",
            section_schema=self._schema(),
            document_sections={
                "scan_summary": {"total_chars": 100, "total_pages": 2, "sections_found": 2},
                "section_files": [
                    {"index": 0, "section_type": "入院记录", "pages": [1], "text": "住院号 123 入院时间 2024-01-01 出院诊断 肺炎", "char_count": 40},
                    {"index": 1, "section_type": "出院记录", "pages": [2], "text": "出院记录 出院诊断 出院医嘱", "char_count": 30},
                ],
            },
            source="test",
        )
        inventory = {item["label"]: item for item in medical_map["document_inventory"]}
        self.assertEqual(inventory["病案首页"]["status"], "absent")
        self.assertEqual(inventory["病案首页"]["confidence_level"], "high")

    def test_candidate_document_hints_only_use_page_title_region(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import (
            _allowed_document_types,
            _candidate_document_hints,
            build_ocr_line_index,
        )

        line_index = build_ocr_line_index(
            [
                {
                    "global_page_no": 1,
                    "text": "\n".join(
                        [
                            "# 手术记录",
                            "患者姓名：张三",
                            "手术经过：顺利。",
                            "麻醉方法：局部麻醉。",
                            "体格检查：体温36.5℃，血压120/80mmHg。",
                        ]
                    ),
                },
                {"global_page_no": 2, "text": "# 体温单\n体温 脉搏 呼吸 血压"},
            ]
        )
        hints = _candidate_document_hints(
            line_index["lines"],
            _allowed_document_types(
                {
                    "sections": [
                        {"section_type": "手术记录", "keywords": ["手术记录"], "semantic_roles": ["procedure_note"]},
                        {"section_type": "麻醉记录", "keywords": ["麻醉记录"], "semantic_roles": ["anesthesia_record"]},
                        {"section_type": "体温单", "keywords": ["体温单"], "semantic_roles": ["temperature_chart"]},
                    ]
                }
            ),
        )
        doc_types = {hint["doc_type"] for hint in hints}
        self.assertIn("手术记录", doc_types)
        self.assertIn("体温单", doc_types)
        self.assertNotIn("麻醉记录", doc_types)

    def test_candidate_document_hints_use_normalized_title_rank_after_html_noise(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import (
            _allowed_document_types,
            _candidate_document_hints,
            build_ocr_line_index,
        )

        line_index = build_ocr_line_index(
            [
                {
                    "global_page_no": 3,
                    "text": "\n".join(
                        [
                            "<div>聊城市人民医院</div>",
                            "<div>住院号：123</div>",
                            "<div>姓名：张三</div>",
                            "<div>科室：肿瘤科</div>",
                            "<div>第 1 页</div>",
                            "<div>打印时间：2024-09-05</div>",
                            "<div>床号：12</div>",
                            "<div>医师：王某</div>",
                            "<div align=\"center\"># 入院记录</div>",
                            "主诉：进食差半月。",
                        ]
                    ),
                }
            ]
        )
        hints = _candidate_document_hints(
            line_index["lines"],
            _allowed_document_types({"sections": [{"section_type": "入院记录", "keywords": ["入院记录"], "semantic_roles": ["admission_record"]}]}),
        )

        self.assertEqual(len(hints), 1)
        self.assertEqual(hints[0]["doc_type"], "入院记录")
        self.assertEqual(hints[0]["line"], 9)
        self.assertEqual(hints[0]["title_rank"], 9)
        self.assertEqual(hints[0]["title_text"], "# 入院记录")
        self.assertEqual(hints[0]["strength"], "strong")

    def test_candidate_document_hints_accept_numbered_and_hospital_title_prefixes(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import (
            _allowed_document_types,
            _candidate_document_hints,
            build_ocr_line_index,
        )

        line_index = build_ocr_line_index(
            [
                {
                    "global_page_no": 11,
                    "text": "\n".join(
                        [
                            "## 4. 手术记录",
                            "手术名称：深静脉置管术。",
                            "聊城市人民医院东昌府院区聊城市东昌府人民医院知情同意书",
                            "# 深静脉置管术知情同意书",
                            "患者签字：",
                        ]
                    ),
                }
            ]
        )
        hints = _candidate_document_hints(
            line_index["lines"],
            _allowed_document_types(
                {
                    "sections": [
                        {"section_type": "手术记录", "keywords": ["手术记录"], "semantic_roles": ["procedure_note"]},
                        {"section_type": "知情同意书", "keywords": ["知情同意书"], "semantic_roles": ["consent"]},
                    ]
                }
            ),
        )
        by_type = {hint["doc_type"]: hint for hint in hints}

        self.assertEqual(by_type["手术记录"]["strength"], "strong")
        self.assertEqual(by_type["知情同意书"]["strength"], "strong")

    def test_candidate_document_hints_prefer_long_title_aliases(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import (
            _allowed_document_types,
            _candidate_document_hints,
            build_ocr_line_index,
        )

        line_index = build_ocr_line_index(
            [
                {
                    "global_page_no": 1,
                    "text": "聊城市人民医院东昌府院区聊城市东昌府人民医院出院病案首页\n主要诊断：肺恶性肿瘤",
                }
            ]
        )
        hints = _candidate_document_hints(line_index["lines"], _allowed_document_types(self._schema()))

        self.assertEqual(len(hints), 1)
        self.assertEqual(hints[0]["doc_type"], "病案首页")
        self.assertEqual(hints[0]["matched_keyword"], "出院病案首页")
        self.assertEqual(hints[0]["strength"], "strong")

    def test_transfusion_feature_ignores_safety_checklist_option_word(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import derive_possible_case_features

        features = derive_possible_case_features(
            "手术安全核查表：是否需要输血，是□否□。术前备血：是□否□。",
            [{"section_type": "手术安全核查表"}],
        )

        self.assertFalse(features["has_transfusion"])

    def test_initial_progress_heading_corrects_daily_progress_map_doc(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import build_medical_record_map_from_sections

        medical_map, _warnings = build_medical_record_map_from_sections(
            case_id="case-1",
            case_version=1,
            run_id="run-1",
            section_schema_hash="schema",
            section_schema={
                "sections": [
                    {"section_type": "首次病程记录", "is_required": True, "semantic_roles": ["initial_progress_note"], "keywords": ["首次病程记录"]},
                    {"section_type": "日常病程记录", "is_required": True, "semantic_roles": ["daily_progress_note"], "keywords": ["日常病程记录", "病程记录"]},
                ]
            },
            document_sections={
                "scan_summary": {"total_chars": 100, "total_pages": 1, "sections_found": 1},
                "section_files": [
                    {
                        "index": 0,
                        "section_type": "日常病程记录",
                        "pages": [1],
                        "text": "# 首次病程记录\n病例特点：患者入院。鉴别诊断：病理诊断明确，无需鉴别。",
                        "char_count": 50,
                    }
                ],
            },
            source="test",
        )

        self.assertEqual(medical_map["documents"][0]["section_type"], "首次病程记录")
        inventory = {item["label"]: item for item in medical_map["document_inventory"]}
        self.assertEqual(inventory["首次病程记录"]["status"], "present")

    def test_map_source_section_index_falls_back_when_input_index_is_none(self) -> None:
        from app.services.chart_qc_0603_medical_record_map_service import build_medical_record_map_from_sections

        medical_map, _warnings = build_medical_record_map_from_sections(
            case_id="case-1",
            case_version=1,
            run_id="run-1",
            section_schema_hash="schema",
            section_schema={
                "sections": [
                    {"section_type": "会诊记录", "is_required": False, "semantic_roles": ["consultation_note"], "keywords": ["会诊记录"]},
                ]
            },
            document_sections={
                "scan_summary": {"total_chars": 100, "total_pages": 1, "sections_found": 1},
                "section_files": [
                    {
                        "index": None,
                        "section_type": "会诊记录",
                        "pages": [1],
                        "text": "会诊记录 申请时间：2024-02-25 09:00 会诊时间：2024-02-25 09:05",
                        "char_count": 45,
                    }
                ],
            },
            source="test",
        )

        self.assertEqual(medical_map["documents"][0]["source_section_index"], 0)

    def test_recognition_detail_returns_current_map_for_run(self) -> None:
        from app.services.skill_run_router_service import get_chart_qc_0603_recognition_detail

        review_row = {
            "run_id": "run-0603",
            "case_id": "case-1",
            "result_schema_version": "chart_qc_0603_v1",
            "final_outcome": "review_needed",
            "analysis_result_json": json.dumps(
                {
                    "chart_qc_0603_result": {
                        "counts": {"review_needed": 1},
                        "performance": {"map_source": "llm"},
                        "overall_summary": "0603完成",
                    }
                }
            ),
        }
        map_record = {
            "case_id": "case-1",
            "status": "ready",
            "source_run_id": "run-0603",
            "updated_at": "2026-06-04T10:00:00Z",
            "created_at": "2026-06-04T09:59:00Z",
            "error_text": None,
            "warnings": [],
            "map_json": {
                "schema_version": "chart_qc_0603_medical_record_map_v1",
                "source": "llm_candidate_augmented",
                "documents": [{"doc_id": "doc_0001", "doc_type": "病案首页"}],
                "document_inventory": [{"label": "病案首页", "status": "present"}],
                "qc_ready_facts": [{"fact_key": "cover_sheet_admission_time", "value_text": "2024-09-05 16:21"}],
                "timeline": [{"event_type": "admission", "time": "2024-09-05 16:21"}],
                "counts": {"documents": 1},
            },
        }

        with patch("app.services.skill_run_router_service._ensure_case_skill_run_access", return_value=review_row), patch(
            "app.services.skill_run_router_service.load_current_medical_record_map",
            return_value=map_record,
        ):
            detail = get_chart_qc_0603_recognition_detail(
                conn=None,
                run_id="run-0603",
                user_id="user-1",
                role="admin",
                department=None,
                is_department_head=False,
            )

        self.assertEqual(detail["map_record"]["status"], "ready")
        self.assertTrue(detail["map_record"]["is_current_run_source"])
        self.assertEqual(detail["medical_record_map"]["documents"][0]["doc_type"], "病案首页")
        self.assertEqual(detail["medical_record_map"]["qc_ready_facts"][0]["fact_key"], "cover_sheet_admission_time")
        self.assertEqual(detail["chart_qc_0603_result"]["counts"], {"review_needed": 1})


class ChartQc0603RunnerTests(unittest.TestCase):
    def test_llm_jsonish_code_fence_is_parsed(self) -> None:
        from app.llm.client import _loads_jsonish_object

        parsed = _loads_jsonish_object(
            '好的，结果如下：\n```json\n{"results":[{"code":"1.1.1","status":"pass"}]}\n```'
        )

        self.assertEqual(parsed["results"][0]["code"], "1.1.1")

    def test_single_rule_result_recovers_missing_or_wrong_code(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _results_by_code

        wrong_code = _results_by_code(
            [{"code": "入院记录完整", "status": "pass", "summary": "符合"}],
            ["1.1.1"],
        )
        missing_code = _results_by_code(
            [{"status": "pass", "summary": "符合"}],
            ["1.1.1"],
        )

        self.assertEqual(wrong_code["1.1.1"]["code"], "1.1.1")
        self.assertEqual(missing_code["1.1.1"]["code"], "1.1.1")

    def test_structured_output_coerces_loose_problem_items(self) -> None:
        from app.llm.structured_output import ChartQc0603ReviewResult

        parsed = ChartQc0603ReviewResult.model_validate(
            {
                "results": {
                    "1.1.1": {
                        "status": "issue",
                        "summary": "缺少既往史",
                        "problem_items": ["既往史"],
                        "evidence_refs": ["未见既往史"],
                    }
                }
            }
        ).model_dump()

        self.assertEqual(parsed["results"][0]["code"], "1.1.1")
        self.assertEqual(parsed["results"][0]["problem_items"][0]["label"], "既往史")
        self.assertEqual(parsed["results"][0]["evidence_refs"][0]["quote"], "未见既往史")

    def test_structured_output_preserves_missing_target_fields(self) -> None:
        from app.llm.structured_output import ChartQc0603ReviewResult

        parsed = ChartQc0603ReviewResult.model_validate(
            {
                "results": [
                    {
                        "code": "1.3.1",
                        "status": "issue",
                        "summary": "漏诊化疗后骨髓抑制",
                        "missing_target": "化疗后骨髓抑制",
                        "problem_items": [
                            {"label": "漏诊", "missing_target": "化疗后骨髓抑制"}
                        ],
                    }
                ]
            }
        ).model_dump()

        self.assertEqual(parsed["results"][0]["missing_target"], "化疗后骨髓抑制")
        self.assertEqual(parsed["results"][0]["problem_items"][0]["missing_target"], "化疗后骨髓抑制")

    def test_structured_output_accepts_single_top_level_rule_result(self) -> None:
        from app.llm.structured_output import ChartQc0603ReviewResult

        parsed = ChartQc0603ReviewResult.model_validate(
            {"code": "2.2.2", "status": "pass", "summary": "符合", "reasoning": "已核查"}
        ).model_dump()

        self.assertEqual(parsed["results"][0]["code"], "2.2.2")
        self.assertEqual(parsed["results"][0]["status"], "pass")

    def test_review_runtime_options_preserve_rebuild_flag(self) -> None:
        from app.schemas.reviews import RuntimeOptions

        options = RuntimeOptions(rebuild_medical_record_map=True)
        self.assertTrue(options.model_dump()["rebuild_medical_record_map"])

    def test_document_context_uses_relevant_full_section_text(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _document_context

        long_tail = "甲" * 1900 + " 末尾字段 医师签名"
        docs = _document_context(
            {
                "documents": [
                    {"doc_id": "doc_in", "display_name": "入院记录", "section_type": "入院记录", "text_preview": "短预览"},
                    {"doc_id": "doc_out", "display_name": "出院记录", "section_type": "出院记录", "text_preview": "出院短预览"},
                ]
            },
            doc_text={"doc_in": f"入院记录 完整既往史 个人史 家族史 体格检查 {long_tail}", "doc_out": "出院记录 出院医嘱"},
            rules=[{"rule_code": "1.1.1", "rule_group_name": "入院", "check_rule": "入院记录包括既往史和体格检查"}],
        )

        self.assertEqual([doc["doc_id"] for doc in docs], ["doc_in"])
        self.assertIn("完整既往史", docs[0]["text_preview"])
        self.assertIn("医师签名", docs[0]["text_preview"])
        self.assertNotIn("短预览", docs[0]["text_preview"])

    def test_document_context_adds_targeted_tail_snippet_for_visible_evidence(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _document_context

        tail_evidence = "乙" * 6500 + " 出院医嘱：患者不适随诊，定期复查。"
        docs = _document_context(
            {
                "documents": [
                    {"doc_id": "doc_out", "display_name": "出院记录", "section_type": "出院记录", "text_preview": "短预览"},
                ]
            },
            doc_text={"doc_out": tail_evidence},
            rules=[{"rule_code": "1.2.3", "rule_group_name": "出院", "check_rule": "出院记录中应有出院医嘱，注明不适随诊。"}],
        )

        self.assertIn("相关证据片段", docs[0]["text_preview"])
        self.assertIn("不适随诊", docs[0]["text_preview"])

    def test_document_context_prioritizes_specific_required_document_before_generic_progress(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _document_context

        source_docs = [
            {"doc_id": f"doc_{index:04d}", "display_name": "日常病程记录", "section_type": "日常病程记录", "text_preview": "病程"}
            for index in range(1, 14)
        ]
        source_docs.append({"doc_id": "doc_0014", "display_name": "会诊记录", "section_type": "会诊记录", "text_preview": "会诊记录原文"})

        docs = _document_context(
            {"documents": source_docs},
            doc_text={doc["doc_id"]: doc["text_preview"] for doc in source_docs},
            rules=[{"rule_code": "1.10.2", "rule_group_name": "会诊", "check_rule": "会诊类型为急会诊时检查申请时间和到达时间"}],
        )

        self.assertEqual(docs[0]["doc_id"], "doc_0014")
        self.assertIn("doc_0014", [doc["doc_id"] for doc in docs])

    def test_cover_sheet_doc_text_includes_original_page_text(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _doc_text_by_id

        doc_text = _doc_text_by_id(
            {
                "documents": [
                    {
                        "doc_id": "doc_0001",
                        "source_section_index": 0,
                        "display_name": "病案首页",
                        "section_type": "病案首页",
                        "pages": [1],
                    }
                ]
            },
            {"section_files": [{"index": 0, "text": "病案首页 表格诊断"}]},
            parsed_pages=[{"global_page_no": 1, "text": "首页原页 入院 2024-09-05 出院 2024-09-18 实际住院13天"}],
        )

        self.assertIn("病案首页 表格诊断", doc_text["doc_0001"])
        self.assertIn("实际住院13天", doc_text["doc_0001"])

    def test_doc_text_by_id_falls_back_to_doc_ordinal_for_legacy_maps(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _doc_text_by_id

        doc_text = _doc_text_by_id(
            {
                "documents": [
                    {"doc_id": "doc_0001", "display_name": "病案首页", "section_type": "病案首页"},
                    {"doc_id": "doc_0002", "display_name": "会诊记录", "section_type": "会诊记录"},
                ]
            },
            {
                "section_files": [
                    {"index": 0, "text": "病案首页"},
                    {"index": 1, "text": "会诊记录 申请时间：2024-02-25 09:00 会诊时间：2024-02-25 09:05"},
                ]
            },
        )

        self.assertIn("会诊记录", doc_text["doc_0002"])
        self.assertIn("09:05", doc_text["doc_0002"])

    def test_llm_map_doc_text_uses_source_ranges_from_ocr_pages(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _doc_text_by_id

        doc_text = _doc_text_by_id(
            {
                "documents": [
                    {
                        "doc_id": "doc_0001",
                        "display_name": "出院记录",
                        "section_type": "出院记录",
                        "source_ranges": [{"start_page": 2, "start_line": 1, "end_page": 2, "end_line": 3}],
                    }
                ]
            },
            {"section_files": []},
            parsed_pages=[{"global_page_no": 2, "text": "出院记录\n出院诊断：肺炎\n出院医嘱：不适随诊。"}],
        )

        self.assertIn("出院记录", doc_text["doc_0001"])
        self.assertIn("不适随诊", doc_text["doc_0001"])

    def test_qc_ready_fact_can_resolve_rule_without_review_llm(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        result = _resolve_0603_fact_layer_rule(
            {"rule_code": "1.2.3", "rule_title": "预后随访告知", "check_rule": "有复诊、复查、随诊医嘱即算符合"},
            medical_record_map={
                "documents": [{"doc_id": "doc_0001", "display_name": "出院记录", "section_type": "出院记录"}],
                "document_inventory": [],
                "qc_ready_facts": [
                    {
                        "fact_key": "discharge_followup_instruction_present",
                        "value": True,
                        "value_text": "存在",
                        "doc_id": "doc_0001",
                        "evidence_quote": "出院医嘱：不适随诊",
                        "validation_status": "validated",
                    }
                ],
            },
            doc_text={"doc_0001": "出院记录\n出院医嘱：不适随诊。"},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["source"], "llm_map_fact_verified")
        self.assertIn("不适随诊", result["evidence_refs"][0]["quote"])

    def test_runner_reuses_qc_ready_fact_without_review_llm_call(self) -> None:
        from app.graph.nodes.chart_qc_0603 import run_chart_qc_0603

        state = {
            "case_id": "case-1",
            "case_version": 1,
            "run_id": "run-1",
            "review_types": ["chart_qc_case_review"],
            "skill_authoring_bundle": {
                "chart_qc_case_review": {
                    "facts_contract": {"contract_id": "chart_qc_0603_v1"},
                    "rules_catalog": {
                        "rules": [
                            {
                                "rule_code": "1.2.3",
                                "rule_title": "出院随诊告知",
                                "rule_group_name": "出院",
                                "check_rule": "出院记录中应有出院医嘱，注明不适随诊。",
                            }
                        ]
                    },
                }
            },
            "chart_qc_0603_medical_record_map": {
                "source": "llm",
                "documents": [
                    {
                        "doc_id": "doc_0001",
                        "display_name": "出院记录",
                        "section_type": "出院记录",
                        "source_ranges": [{"start_page": 2, "start_line": 1, "end_page": 2, "end_line": 3}],
                    }
                ],
                "document_inventory": [],
                "qc_ready_facts": [
                    {
                        "fact_key": "discharge_followup_instruction_present",
                        "value": True,
                        "value_text": "存在",
                        "doc_id": "doc_0001",
                        "page": 2,
                        "line": 3,
                        "evidence_quote": "出院医嘱：不适随诊",
                        "validation_status": "validated",
                    }
                ],
                "generation_stats": {"llm_calls": 1, "fact_extractor_llm_calls": 1},
            },
            "document_sections_bundle": {"chart_qc_case_review": {"section_files": []}},
            "parsed_pages": [{"global_page_no": 2, "text": "出院记录\n出院诊断：肺炎\n出院医嘱：不适随诊。"}],
        }

        with patch("app.graph.nodes.chart_qc_0603.get_llm_client", side_effect=AssertionError("review LLM should not be called")):
            new_state = run_chart_qc_0603(state, conn=None)

        result = new_state["chart_qc_0603_result"]
        self.assertEqual(result["counts"]["pass"], 1)
        self.assertEqual(result["performance"]["review_llm_calls"], 0)
        self.assertEqual(result["performance"]["fact_layer_result_count"], 1)
        self.assertEqual(result["performance"]["fact_extractor_llm_calls"], 1)

    def test_qc_ready_fact_with_bad_quote_does_not_resolve_rule(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        result = _resolve_0603_fact_layer_rule(
            {"rule_code": "1.2.3", "rule_title": "预后随访告知", "check_rule": "有复诊、复查、随诊医嘱即算符合"},
            medical_record_map={
                "documents": [{"doc_id": "doc_0001", "display_name": "出院记录", "section_type": "出院记录"}],
                "document_inventory": [],
                "qc_ready_facts": [
                    {
                        "fact_key": "discharge_followup_instruction_present",
                        "value": True,
                        "doc_id": "doc_0001",
                        "evidence_quote": "不存在的随诊",
                        "validation_status": "validated",
                    }
                ],
            },
            doc_text={"doc_0001": "出院记录\n出院医嘱：注意休息。"},
        )

        self.assertIsNone(result)

    def test_admission_record_complete_fields_can_resolve_without_review_llm(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        facts = [
            ("admission_record_general_info_present", "患者姓名：张三 性别：女 年龄：84岁 民族：汉族 婚姻：已婚 入院时间：2024-09-05 16:21"),
            ("admission_record_chief_complaint_present", "主诉：肺癌诊疗史8年余，进食差半月。"),
            ("admission_record_present_illness_present", "现病史：患者半月前食欲下降。"),
            ("admission_record_past_history_present", "既往史：高血压病史10余年。"),
            ("admission_record_personal_history_present", "个人史：久居当地，无烟酒嗜好。"),
            ("admission_record_marriage_history_present", "月经及婚姻史：已绝经，适龄结婚。"),
            ("admission_record_menstrual_reproductive_history_present", "月经及婚姻史：已绝经，适龄结婚。"),
            ("admission_record_family_history_present", "家族史：否认遗传疾病。"),
            ("admission_record_physical_exam_present", "体格检查：T 36.3℃ P 100次/分 R 21次/分 BP 118/77mmHg。"),
            ("admission_record_specialty_exam_present", "专科情况：安宁疗护评估。"),
            ("admission_record_auxiliary_exam_present", "辅助检查：胸水细胞块病理检查：肺腺癌。"),
            ("admission_record_initial_diagnosis_present", "初步诊断：肺恶性肿瘤。"),
            ("admission_record_doctor_signature_present", "医师签名：吴医生"),
        ]
        result = _resolve_0603_fact_layer_rule(
            {"rule_code": "1.1.1", "rule_title": "入院记录完整", "check_rule": "入院记录包括所有必要项目"},
            medical_record_map={
                "documents": [{"doc_id": "doc_in", "display_name": "入院记录", "section_type": "入院记录"}],
                "document_inventory": [],
                "qc_ready_facts": [
                    {
                        "fact_key": key,
                        "value": True,
                        "value_text": "存在",
                        "doc_id": "doc_in",
                        "evidence_quote": quote,
                        "validation_status": "validated",
                    }
                    for key, quote in facts
                ],
            },
            doc_text={"doc_in": "\n".join(quote for _key, quote in facts)},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["source"], "llm_map_fact_verified")

    def test_admission_record_partial_fields_return_fact_gap(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        facts = [
            ("admission_record_chief_complaint_present", "主诉：肺癌诊疗史8年余，进食差半月。"),
            ("admission_record_past_history_present", "既往史：高血压病史10余年。"),
            ("admission_record_physical_exam_present", "体格检查：T 36.3℃ P 100次/分 R 21次/分 BP 118/77mmHg。"),
        ]
        result = _resolve_0603_fact_layer_rule(
            {"rule_code": "1.1.1", "rule_title": "入院记录完整", "check_rule": "入院记录包括所有必要项目"},
            medical_record_map={
                "documents": [{"doc_id": "doc_in", "display_name": "入院记录", "section_type": "入院记录"}],
                "document_inventory": [],
                "qc_ready_facts": [
                    {
                        "fact_key": key,
                        "value": True,
                        "value_text": "存在",
                        "doc_id": "doc_in",
                        "evidence_quote": quote,
                        "validation_status": "validated",
                    }
                    for key, quote in facts
                ],
            },
            doc_text={"doc_in": "\n".join(quote for _key, quote in facts)},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "review_needed")
        self.assertEqual(result["source"], "llm_map_fact_gap")
        self.assertIn("规则要求", result["summary"])
        self.assertIn("已在入院记录中找到", result["summary"])
        self.assertIn("还没有自动确认", result["summary"])
        self.assertIn("医师签名", result["summary"])
        self.assertNotIn("事实层", result["summary"])

    def test_physical_exam_partial_fields_return_plain_review_summary(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        facts = [
            ("admission_physical_vitals_present", "T 36.3℃ P 100次/分 R 21次/分 BP 118/77mmHg"),
            ("admission_physical_general_condition_present", "一般情况：慢性病容。"),
            ("admission_physical_chest_present", "胸部：胸廓对称。"),
        ]
        result = _resolve_0603_fact_layer_rule(
            {"rule_code": "1.1.2", "rule_title": "体格检查完整", "check_rule": "体格检查完整规范"},
            medical_record_map={
                "documents": [{"doc_id": "doc_in", "display_name": "入院记录", "section_type": "入院记录"}],
                "document_inventory": [],
                "qc_ready_facts": [
                    {
                        "fact_key": key,
                        "value": True,
                        "value_text": "存在",
                        "doc_id": "doc_in",
                        "evidence_quote": quote,
                        "validation_status": "validated",
                    }
                    for key, quote in facts
                ],
            },
            doc_text={"doc_in": "\n".join(quote for _key, quote in facts)},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "review_needed")
        self.assertIn("规则要求", result["summary"])
        self.assertIn("已在体格检查中找到", result["summary"])
        self.assertIn("还没有自动确认", result["summary"])
        self.assertIn("全身浅表淋巴结", result["summary"])
        self.assertNotIn("事实层", result["summary"])

    def test_superior_round_fact_layer_computes_within_48_hours(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        result = _resolve_0603_fact_layer_rule(
            {"rule_code": "2.2.3", "rule_title": "首次上级医师查房", "check_rule": "首次上级医师查房应在入院48小时内完成且有诊疗计划"},
            medical_record_map={
                "documents": [
                    {"doc_id": "doc_cover", "display_name": "病案首页", "section_type": "病案首页"},
                    {"doc_id": "doc_round", "display_name": "上级医师查房记录", "section_type": "上级医师查房记录"},
                ],
                "document_inventory": [],
                "timeline": [
                    {
                        "event_key": "admission_time",
                        "time_text": "2024-09-05 16:21",
                        "doc_id": "doc_cover",
                        "evidence_quote": "入院日期：2024-09-05 16:21",
                        "validation_status": "validated",
                    }
                ],
                "qc_ready_facts": [
                    {
                        "fact_key": "first_superior_round_time",
                        "value_text": "2024-09-06 08:30",
                        "doc_id": "doc_round",
                        "evidence_quote": "2024-09-06 08:30",
                        "validation_status": "validated",
                    },
                    {
                        "fact_key": "first_superior_round_has_plan",
                        "value": True,
                        "value_text": "继续抗感染治疗，密切观察。",
                        "doc_id": "doc_round",
                        "evidence_quote": "继续抗感染治疗，密切观察。",
                        "validation_status": "validated",
                    },
                ],
            },
            doc_text={
                "doc_cover": "病案首页\n入院日期：2024-09-05 16:21",
                "doc_round": "上级医师查房记录\n2024-09-06 08:30\n继续抗感染治疗，密切观察。",
            },
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["source"], "llm_map_fact_verified")

    def test_superior_round_fact_layer_uses_earliest_validated_round_after_admission(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        result = _resolve_0603_fact_layer_rule(
            {"rule_code": "2.2.3", "rule_title": "首次上级医师查房", "check_rule": "首次上级医师查房应在入院48小时内完成且有诊疗计划"},
            medical_record_map={
                "documents": [
                    {"doc_id": "doc_cover", "display_name": "病案首页", "section_type": "病案首页"},
                    {"doc_id": "doc_round", "display_name": "上级医师查房记录", "section_type": "上级医师查房记录"},
                ],
                "document_inventory": [],
                "timeline": [
                    {
                        "event_key": "admission_time",
                        "time_text": "2024-09-05 16:21",
                        "doc_id": "doc_cover",
                        "evidence_quote": "入院日期：2024-09-05 16:21",
                        "validation_status": "validated",
                    }
                ],
                "qc_ready_facts": [
                    {
                        "fact_key": "first_superior_round_time",
                        "value_text": "2024-09-08 15:44",
                        "doc_id": "doc_round",
                        "evidence_quote": "2024-09-08 15:44",
                        "validation_status": "validated",
                    },
                    {
                        "fact_key": "first_superior_round_time",
                        "value_text": "2024-09-06 11:09",
                        "doc_id": "doc_round",
                        "evidence_quote": "2024-09-06 11:09",
                        "validation_status": "validated",
                    },
                    {
                        "fact_key": "first_superior_round_has_plan",
                        "value": True,
                        "value_text": "完善尿培养药敏，口服头孢克肟。",
                        "doc_id": "doc_round",
                        "evidence_quote": "完善尿培养药敏，口服头孢克肟。",
                        "validation_status": "validated",
                    },
                ],
            },
            doc_text={
                "doc_cover": "病案首页\n入院日期：2024-09-05 16:21",
                "doc_round": "上级医师查房记录\n2024-09-08 15:44\n2024-09-06 11:09\n完善尿培养药敏，口服头孢克肟。",
            },
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertIn("18.8 小时", result["summary"])

    def test_consultation_fact_layer_computes_urgent_arrival_minutes(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        result = _resolve_0603_fact_layer_rule(
            {"rule_code": "1.10.2", "rule_title": "会诊时限", "check_rule": "急会诊在会诊请求发出后10分钟内到位，普通会诊24小时内完成"},
            medical_record_map={
                "documents": [
                    {"doc_id": "doc_consult_1", "display_name": "会诊记录", "section_type": "会诊记录"},
                    {"doc_id": "doc_consult_2", "display_name": "会诊记录", "section_type": "会诊记录"},
                ],
                "document_inventory": [],
                "qc_ready_facts": [
                    {
                        "fact_key": "consultation_request_time",
                        "value_text": "2024-09-10 16:56",
                        "doc_id": "doc_consult_1",
                        "page": 13,
                        "evidence_quote": "申请时间：2024-09-10 16:56",
                        "validation_status": "validated",
                    },
                    {
                        "fact_key": "consultation_arrival_time",
                        "value_text": "2024-09-10 17:00:00",
                        "doc_id": "doc_consult_1",
                        "page": 13,
                        "evidence_quote": "急会诊到达时间：2024-09-10 17:00:00",
                        "validation_status": "validated",
                    },
                    {
                        "fact_key": "consultation_request_time",
                        "value_text": "2024-09-17 14:47",
                        "doc_id": "doc_consult_2",
                        "page": 14,
                        "evidence_quote": "申请时间：2024-09-17 14:47",
                        "validation_status": "validated",
                    },
                    {
                        "fact_key": "consultation_arrival_time",
                        "value_text": "2024-09-17 14:50:00",
                        "doc_id": "doc_consult_2",
                        "page": 14,
                        "evidence_quote": "急会诊到达时间：2024-09-17 14:50:00",
                        "validation_status": "validated",
                    },
                ],
            },
            doc_text={
                "doc_consult_1": "申请时间：2024-09-10 16:56\n急会诊到达时间：2024-09-10 17:00:00",
                "doc_consult_2": "申请时间：2024-09-17 14:47\n急会诊到达时间：2024-09-17 14:50:00",
            },
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["source"], "llm_map_fact_verified")
        self.assertIn("2 次会诊", result["summary"])

    def test_death_discussion_fact_layer_computes_within_seven_days(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        result = _resolve_0603_fact_layer_rule(
            {"rule_code": "2.6.1", "rule_title": "死亡病例讨论", "check_rule": "死亡病例讨论在患者死亡1周内完成"},
            medical_record_map={
                "documents": [
                    {"doc_id": "doc_death", "display_name": "死亡记录", "section_type": "死亡记录"},
                    {"doc_id": "doc_discussion", "display_name": "死亡病例讨论记录", "section_type": "死亡病例讨论记录"},
                ],
                "document_inventory": [],
                "qc_ready_facts": [
                    {
                        "fact_key": "death_time",
                        "value_text": "2024-09-18 06:30",
                        "doc_id": "doc_death",
                        "evidence_quote": "死亡时间：2024-09-18 06:30",
                        "validation_status": "validated",
                    },
                    {
                        "fact_key": "death_discussion_time",
                        "value_text": "2024-09-18 09:00",
                        "doc_id": "doc_discussion",
                        "evidence_quote": "讨论日期：2024-9-18 09:00",
                        "validation_status": "validated",
                    },
                ],
            },
            doc_text={
                "doc_death": "死亡记录\n死亡时间：2024-09-18 06:30",
                "doc_discussion": "死亡病例讨论结论记录\n讨论日期：2024-9-18 09:00",
            },
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["source"], "llm_map_fact_verified")

    def test_cover_sheet_fact_layer_uses_validated_field_facts_not_truthy(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        facts = [
            ("cover_sheet_admission_time", "入院日期：2024-09-05 16:21"),
            ("cover_sheet_discharge_time", "出院日期：2024-09-18 06:30"),
            ("cover_sheet_actual_stay_days", "住院天数：13"),
            ("cover_sheet_primary_diagnosis", "主要诊断：肺恶性肿瘤"),
        ]
        result = _resolve_0603_fact_layer_rule(
            {"rule_code": "3.3.1", "rule_title": "首页填写完整", "check_rule": "首页填写完整、准确"},
            medical_record_map={
                "documents": [{"doc_id": "doc_cover", "display_name": "病案首页", "section_type": "病案首页"}],
                "document_inventory": [],
                "qc_ready_facts": [
                    {
                        "fact_key": key,
                        "value_text": quote,
                        "doc_id": "doc_cover",
                        "evidence_quote": quote,
                        "validation_status": "validated",
                    }
                    for key, quote in facts
                ],
            },
            doc_text={"doc_cover": "\n".join(quote for _key, quote in facts)},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["source"], "llm_map_fact_verified")

    def test_cover_sheet_fact_gap_returns_review_needed_without_review_llm(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        result = _resolve_0603_fact_layer_rule(
            {"rule_code": "3.3.1", "rule_title": "首页填写完整", "check_rule": "病案首页填写完整准确"},
            medical_record_map={
                "documents": [{"doc_id": "doc_cover", "display_name": "病案首页", "section_type": "病案首页"}],
                "document_inventory": [],
                "qc_ready_facts": [
                    {
                        "fact_key": "cover_sheet_admission_time",
                        "value_text": "入院日期：2024-09-05 16:21",
                        "doc_id": "doc_cover",
                        "evidence_quote": "入院日期：2024-09-05 16:21",
                        "validation_status": "validated",
                    },
                    {
                        "fact_key": "cover_sheet_actual_stay_days",
                        "value_text": "住院天数：13",
                        "doc_id": "doc_cover",
                        "evidence_quote": "住院天数：13",
                        "validation_status": "validated",
                    },
                ],
            },
            doc_text={"doc_cover": "病案首页\n入院日期：2024-09-05 16:21\n住院天数：13"},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "review_needed")
        self.assertEqual(result["source"], "llm_map_fact_gap")
        self.assertIn("出院时间", result["summary"])

    def test_diagnosis_consistency_gap_returns_review_needed_without_review_llm(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        result = _resolve_0603_fact_layer_rule(
            {"rule_code": "3.3.2", "rule_title": "诊断一致", "check_rule": "首页主要诊断与出院诊断一致"},
            medical_record_map={
                "documents": [{"doc_id": "doc_cover", "display_name": "病案首页", "section_type": "病案首页"}],
                "document_inventory": [{"label": "出院记录", "status": "uncertain"}],
                "qc_ready_facts": [
                    {
                        "fact_key": "cover_sheet_primary_diagnosis",
                        "value_text": "主要诊断：肺恶性肿瘤",
                        "doc_id": "doc_cover",
                        "evidence_quote": "主要诊断：肺恶性肿瘤",
                        "validation_status": "validated",
                    }
                ],
            },
            doc_text={"doc_cover": "病案首页\n主要诊断：肺恶性肿瘤"},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "review_needed")
        self.assertEqual(result["source"], "llm_map_fact_gap")

    def test_diagnosis_consistency_death_case_can_pass_against_death_diagnosis(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        result = _resolve_0603_fact_layer_rule(
            {"rule_code": "3.3.2", "rule_title": "诊断一致", "check_rule": "首页主要诊断与出院记录一致"},
            medical_record_map={
                "documents": [
                    {"doc_id": "doc_cover", "display_name": "病案首页", "section_type": "病案首页"},
                    {"doc_id": "doc_death", "display_name": "死亡病例讨论记录", "section_type": "死亡病例讨论记录"},
                ],
                "document_inventory": [{"label": "出院记录", "status": "uncertain"}],
                "qc_ready_facts": [
                    {
                        "fact_key": "cover_sheet_primary_diagnosis",
                        "value_text": "肺恶性肿瘤主要诊断：C34.900x001",
                        "doc_id": "doc_cover",
                        "evidence_quote": "肺恶性肿瘤主要诊断：C34.900x001",
                        "validation_status": "validated",
                    }
                ],
            },
            doc_text={
                "doc_cover": "病案首页\n肺恶性肿瘤主要诊断：C34.900x001",
                "doc_death": "死亡病例讨论记录\n死亡诊断为：1. 肺恶性肿瘤 肝继发恶性肿瘤。",
            },
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["source"], "deterministic_0603_death_diagnosis_consistency")

    def test_record_completeness_excludes_death_discharge_and_local_anesthesia_docs(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        documents = [
            ("doc_cover", "病案首页", "病案首页 入院时间2024-09-05 出院时间2024-09-18 实际住院13天"),
            ("doc_in", "入院记录", "入院记录 主诉 现病史"),
            ("doc_progress", "首次病程记录", "首次病程记录 鉴别诊断"),
            ("doc_order", "医嘱单", "医嘱单 长期医嘱 临时医嘱"),
            ("doc_temp", "体温单", "体温单 体温 脉搏 呼吸 血压"),
            ("doc_death", "死亡记录", "死亡记录 死亡时间：2024-09-18 06:30"),
            ("doc_discussion", "死亡病例讨论记录", "死亡病例讨论记录 死亡诊断：肺恶性肿瘤"),
            ("doc_rescue", "抢救记录", "抢救记录 心肺复苏"),
            ("doc_surgery", "手术记录", "手术记录 麻醉方法：局部麻醉 手术名称：肛门病损切除术"),
            ("doc_safety", "手术安全核查表", "手术安全核查表"),
            ("doc_count", "手术物品清点记录", "手术物品清点记录"),
            ("doc_consent", "知情同意书", "深静脉置管术知情同意书\n病危病重通知书"),
        ]
        medical_map = {
            "possible_case_features": {"has_death": True, "has_surgery": True, "has_rescue": True},
            "documents": [
                {"doc_id": doc_id, "display_name": label, "section_type": label}
                for doc_id, label, _text in documents
            ],
            "document_inventory": [{"label": label, "status": "present", "confidence_level": "high"} for _doc_id, label, _text in documents],
        }
        doc_text = {doc_id: text for doc_id, _label, text in documents}

        result = _resolve_0603_deterministic_rule(
            {"rule_code": "3.1.1", "rule_title": "病历资料完整性", "check_rule": "诊疗记录完整齐全"},
            medical_record_map=medical_map,
            doc_text=doc_text,
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["source"], "deterministic_0603_record_completeness")

    def test_record_completeness_gap_lists_remaining_applicable_documents_only(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        documents = [
            ("doc_cover", "病案首页", "病案首页 入院时间2024-09-05"),
            ("doc_in", "入院记录", "入院记录 主诉 现病史"),
            ("doc_progress", "首次病程记录", "首次病程记录"),
            ("doc_discharge", "出院记录", "出院记录"),
            ("doc_order", "医嘱单", "医嘱单"),
            ("doc_death", "死亡记录", "死亡记录 死亡时间：2024-09-18 06:30"),
            ("doc_discussion", "死亡病例讨论记录", "死亡病例讨论记录"),
            ("doc_surgery", "手术记录", "手术记录 麻醉方法：局部麻醉"),
            ("doc_safety", "手术安全核查表", "手术安全核查表 手术知情同意：是"),
            ("doc_count", "手术物品清点记录", "手术物品清点记录"),
            ("doc_critical", "病危病重通知书", "病危病重通知书"),
        ]
        medical_map = {
            "possible_case_features": {"has_death": True, "has_surgery": True},
            "documents": [
                {"doc_id": doc_id, "display_name": label, "section_type": label}
                for doc_id, label, _text in documents
            ],
            "document_inventory": [
                {"label": label, "status": "present", "confidence_level": "high"}
                for _doc_id, label, _text in documents
            ] + [{"label": "体温单", "status": "absent", "confidence_level": "medium"}],
        }
        doc_text = {doc_id: text for doc_id, _label, text in documents}
        doc_text["source_section_0039"] = "检查检验报告\n入住重症医学科（ICU）知情同意书\n深静脉置管术知情同意书\n气管插管和机械通气知情同意书"

        result = _resolve_0603_deterministic_rule(
            {"rule_code": "3.1.1", "rule_title": "病历资料完整性", "check_rule": "诊疗记录完整齐全"},
            medical_record_map=medical_map,
            doc_text=doc_text,
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "issue")
        self.assertIn("不符合", result["summary"])
        self.assertIn("未找到：体温单", result["summary"])
        self.assertTrue(any("体温单" in item.get("label", "") for item in result["problem_items"]))
        missing_part = result["summary"].split("。", 1)[0]
        self.assertNotIn("出院记录", missing_part)
        self.assertNotIn("麻醉记录", missing_part)
        self.assertIn("手术/操作知情同意书", result["summary"])
        self.assertIn("已找到", result["summary"])

    def test_record_completeness_does_not_treat_unchecked_anesthesia_options_as_general_anesthesia(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        documents = [
            ("doc_cover", "病案首页", "病案首页 入院时间2024-09-05"),
            ("doc_in", "入院记录", "入院记录 主诉 现病史"),
            ("doc_progress", "首次病程记录", "首次病程记录"),
            ("doc_discharge", "出院记录", "出院记录"),
            ("doc_order", "医嘱单", "医嘱单"),
            ("doc_temp", "体温单", "体温单"),
            ("doc_surgery", "手术记录", "手术记录 麻醉方法：局部麻醉"),
            (
                "doc_safety",
                "手术安全核查表",
                "手术安全核查表 麻醉方式：局部麻醉 ☐全麻 ☐硬膜外麻醉 手术知情同意：是",
            ),
            ("doc_count", "手术物品清点记录", "手术物品清点记录"),
            ("doc_consent", "手术/操作知情同意书", "深静脉置管术知情同意书"),
        ]
        medical_map = {
            "possible_case_features": {"has_surgery": True},
            "documents": [
                {"doc_id": doc_id, "display_name": label, "section_type": label}
                for doc_id, label, _text in documents
            ],
            "document_inventory": [
                {"label": label, "status": "present", "confidence_level": "high"}
                for _doc_id, label, _text in documents
            ],
        }
        result = _resolve_0603_deterministic_rule(
            {"rule_code": "3.1.1", "rule_title": "病历资料完整性", "check_rule": "诊疗记录完整齐全"},
            medical_record_map=medical_map,
            doc_text={doc_id: text for doc_id, _label, text in documents},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertIn("符合", result["summary"])
        self.assertNotIn("麻醉记录", result["summary"])

    def test_issue_without_landed_evidence_becomes_review_needed(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _normalize_llm_result

        result = _normalize_llm_result(
            {
                "code": "1.1.1",
                "status": "issue",
                "summary": "缺少既往史",
                "problem_items": [{"label": "既往史", "evidence_refs": []}],
                "evidence_refs": [],
            },
            rule_by_code={"1.1.1": {"rule_title": "入院记录完整", "check_rule": "入院记录包括既往史"}},
            medical_record_map={"document_inventory": [], "documents": []},
            doc_text={},
        )
        self.assertEqual(result["status"], "review_needed")
        self.assertEqual(result["problem_items"], [])

    def test_missing_diagnosis_claim_is_downgraded_when_target_exists_in_sources(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _normalize_llm_result

        result = _normalize_llm_result(
            {
                "code": "1.3.1",
                "status": "issue",
                "summary": "不符合：入院诊断漏诊化疗后骨髓抑制。",
                "missing_target": "化疗后骨髓抑制",
                "problem_items": [
                    {
                        "label": "漏诊",
                        "missing_target": "化疗后骨髓抑制",
                        "evidence_refs": [{"source_kind": "document_quote", "doc_id": "doc_0001", "quote": "入院诊断：肺癌，化疗后骨髓抑制"}],
                    }
                ],
                "evidence_refs": [],
            },
            rule_by_code={"1.3.1": {"rule_title": "诊断完整", "check_rule": "入院诊断不能漏诊"}},
            medical_record_map={"document_inventory": [], "documents": [{"doc_id": "doc_0001", "display_name": "入院记录", "section_type": "入院记录"}]},
            doc_text={"doc_0001": "入院记录 入院诊断：肺癌，化疗后骨髓抑制。"},
        )

        self.assertEqual(result["status"], "pass")
        self.assertIn("符合", result["summary"])
        self.assertIn("诊断来源文书中找到", result["summary"])
        self.assertNotIn("模型声称", result["summary"])
        self.assertNotIn("需复核", result["summary"])
        self.assertIn("化疗后骨髓抑制", result["summary"])
        self.assertTrue(result["evidence_refs"])
        self.assertTrue(any("claimed_missing_target_present" in error for error in result["evidence_validation_errors"]))

    def test_missing_diagnosis_claim_uses_quoted_target_when_structured_field_missing(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _normalize_llm_result

        result = _normalize_llm_result(
            {
                "code": "1.3.1",
                "status": "issue",
                "summary": "入院诊断未包含'化疗后骨髓抑制'，存在漏诊。",
                "reasoning": "入院记录和首次病程记录均未列出该诊断。",
                "problem_items": [
                    {
                        "label": "入院诊断遗漏'化疗后骨髓抑制'",
                        "evidence_refs": [
                            {
                                "source_kind": "document_quote",
                                "doc_id": "doc_0002",
                                "quote": "白细胞1.59，中性粒细胞绝对数0.37",
                            }
                        ],
                    }
                ],
            },
            rule_by_code={
                "1.3.1": {
                    "rule_title": "入院诊断准确、全面",
                    "check_rule": "根据入院记录的现病史和疾病史，推断是否存在漏诊断的情况",
                }
            },
            medical_record_map={
                "document_inventory": [],
                "documents": [
                    {"doc_id": "doc_0001", "display_name": "病案首页", "section_type": "病案首页"},
                    {"doc_id": "doc_0002", "display_name": "入院记录", "section_type": "入院记录"},
                ],
            },
            doc_text={
                "doc_0001": "入院诊断：食管恶性肿瘤 化疗后骨髓抑制",
                "doc_0002": "白细胞1.59，中性粒细胞绝对数0.37",
            },
        )

        self.assertEqual(result["status"], "pass")
        self.assertIn("符合", result["summary"])
        self.assertIn("诊断来源文书中找到", result["summary"])
        self.assertNotIn("模型声称", result["summary"])
        self.assertNotIn("需复核", result["summary"])
        self.assertIn("化疗后骨髓抑制", result["summary"])
        self.assertTrue(result["evidence_refs"])

    def test_issue_claiming_missing_target_is_downgraded_when_validated_quote_contains_it(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _normalize_llm_result

        result = _normalize_llm_result(
            {
                "code": "1.3.3",
                "status": "issue",
                "summary": "首次病程记录中缺少鉴别诊断内容。",
                "problem_items": [
                    {
                        "label": "首次病程记录缺少鉴别诊断",
                        "detail": "首次病程记录缺少鉴别诊断",
                        "evidence_refs": [
                            {
                                "source_kind": "document_quote",
                                "doc_id": "doc_0004",
                                "quote": "鉴别诊断：病理诊断明确，无需鉴别。",
                            }
                        ],
                    }
                ],
                "evidence_refs": [],
            },
            rule_by_code={
                "1.3.3": {
                    "rule_title": "首次病程记录中有鉴别诊断",
                    "check_rule": "首次病程记录中有鉴别诊断",
                }
            },
            medical_record_map={
                "document_inventory": [],
                "documents": [{"doc_id": "doc_0004", "display_name": "首次病程记录", "section_type": "首次病程记录"}],
            },
            doc_text={"doc_0004": "首次病程记录\n鉴别诊断：病理诊断明确，无需鉴别。\n诊疗计划：继续治疗。"},
        )

        self.assertEqual(result["status"], "pass")
        self.assertIn("符合", result["summary"])
        self.assertIn("原文证据中找到", result["summary"])
        self.assertIn("鉴别诊断", result["summary"])
        self.assertNotIn("模型声称", result["summary"])
        self.assertNotIn("需复核", result["summary"])
        self.assertTrue(result["evidence_refs"])
        self.assertTrue(
            any("claimed_missing_target_present_in_validated_quote" in error for error in result["evidence_validation_errors"])
        )

    def test_3_3_2_issue_requires_stable_discharge_record(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _normalize_llm_result

        result = _normalize_llm_result(
            {
                "code": "3.3.2",
                "status": "issue",
                "summary": "首页主要诊断与出院记录不一致。",
                "problem_items": [
                    {
                        "label": "诊断不一致",
                        "evidence_refs": [
                            {"source_kind": "document_quote", "doc_id": "doc_0001", "quote": "主要诊断：恶性肿瘤支持治疗"},
                            {"source_kind": "document_quote", "doc_id": "doc_0001", "quote": "出院诊断：食管恶性肿瘤"},
                        ],
                    }
                ],
            },
            rule_by_code={
                "3.3.2": {
                    "rule_title": "诊断信息准确",
                    "check_rule": "首页主要诊断与出院记录一致",
                }
            },
            medical_record_map={
                "document_inventory": [
                    {"label": "出院记录", "status": "uncertain", "confidence_level": "low", "doc_ids": []},
                ],
                "documents": [
                    {"doc_id": "doc_0001", "display_name": "病案首页", "section_type": "病案首页"},
                ],
            },
            doc_text={
                "doc_0001": "主要诊断：恶性肿瘤支持治疗\n出院诊断：食管恶性肿瘤",
            },
        )

        self.assertEqual(result["status"], "review_needed")
        self.assertIn("没有稳定识别到正式出院记录文书", result["summary"])
        self.assertIn("出院记录在病历地图中为", result["reasoning"])

    def test_issue_with_any_problem_item_missing_evidence_becomes_review_needed(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _normalize_llm_result

        result = _normalize_llm_result(
            {
                "code": "1.1.1",
                "status": "issue",
                "summary": "缺少既往史并疑似缺少家族史",
                "problem_items": [
                    {"label": "既往史", "evidence_refs": [{"source_kind": "document_quote", "doc_id": "doc_0001", "quote": "未见既往史"}]},
                    {"label": "家族史", "evidence_refs": [{"source_kind": "document_quote", "doc_id": "doc_0001", "quote": "不存在的引文"}]},
                ],
                "evidence_refs": [],
            },
            rule_by_code={"1.1.1": {"rule_title": "入院记录完整", "check_rule": "入院记录包括既往史"}},
            medical_record_map={"document_inventory": [], "documents": [{"doc_id": "doc_0001"}]},
            doc_text={"doc_0001": "入院记录：未见既往史。"},
        )
        self.assertEqual(result["status"], "review_needed")
        self.assertEqual(result["problem_items"], [])
        self.assertIn("没有可落地的原文证据", result["summary"])
        self.assertIn("家族史", result["summary"])
        self.assertTrue(any("problem_1" in error and "家族史" in error for error in result["evidence_validation_errors"]))

    def test_top_level_landed_evidence_no_longer_supports_problem_item(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _normalize_llm_result

        result = _normalize_llm_result(
            {
                "code": "1.1.1",
                "status": "issue",
                "summary": "缺少既往史",
                "problem_items": [{"label": "既往史", "detail": "入院记录未见既往史"}],
                "evidence_refs": [{"source_kind": "document_quote", "doc_id": "doc_0001", "quote": "未见既往史"}],
            },
            rule_by_code={"1.1.1": {"rule_title": "入院记录完整", "check_rule": "入院记录包括既往史"}},
            medical_record_map={"document_inventory": [], "documents": [{"doc_id": "doc_0001"}]},
            doc_text={"doc_0001": "入院记录：未见既往史。"},
        )

        self.assertEqual(result["status"], "review_needed")
        self.assertEqual(result["problem_items"], [])
        self.assertIn("没有可落地的原文证据", result["summary"])
        self.assertIn("既往史", result["summary"])

    def test_signature_rules_pass_when_ocr_signature_is_present(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        result = _resolve_0603_fact_layer_rule(
            {
                "rule_code": "3.4.2",
                "rule_title": "重要事项履行告知义务",
                "check_rule": "所有知情同意书应该有医师签字和患方签字；如果患方签字不是患者本人，应该有授权委托书。",
            },
            medical_record_map={
                "documents": [
                    {"doc_id": "doc_consent", "display_name": "知情同意书", "section_type": "知情同意书"},
                    {"doc_id": "doc_auth", "display_name": "授权委托书", "section_type": "授权委托书"},
                ],
                "document_inventory": [],
                "qc_ready_facts": [],
            },
            doc_text={
                "doc_consent": "知情同意书\n医师签名：王医生\n患者签名：张三家属",
                "doc_auth": "授权委托书\n被授权人：张三家属\n委托人签字：张三",
            },
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["source"], "deterministic_0603_ocr_signature_pass")

    def test_fact_without_doc_id_does_not_fallback_to_all_documents(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_fact_layer_rule

        result = _resolve_0603_fact_layer_rule(
            {"rule_code": "3.3.1", "rule_title": "首页填写完整", "check_rule": "首页填写完整、准确"},
            medical_record_map={
                "documents": [{"doc_id": "doc_cover", "display_name": "病案首页", "section_type": "病案首页"}],
                "document_inventory": [],
                "qc_ready_facts": [
                    {
                        "fact_key": "cover_sheet_admission_time",
                        "value_text": "入院日期：2024-09-05 16:21",
                        "evidence_quote": "入院日期：2024-09-05 16:21",
                        "validation_status": "validated",
                    },
                    {
                        "fact_key": "cover_sheet_discharge_time",
                        "value_text": "出院日期：2024-09-18 06:30",
                        "evidence_quote": "出院日期：2024-09-18 06:30",
                        "validation_status": "validated",
                    },
                    {
                        "fact_key": "cover_sheet_actual_stay_days",
                        "value_text": "住院天数：13",
                        "evidence_quote": "住院天数：13",
                        "validation_status": "validated",
                    },
                    {
                        "fact_key": "cover_sheet_primary_diagnosis",
                        "value_text": "主要诊断：肺恶性肿瘤",
                        "evidence_quote": "主要诊断：肺恶性肿瘤",
                        "validation_status": "validated",
                    },
                ],
            },
            doc_text={"doc_cover": "病案首页\n入院日期：2024-09-05 16:21\n出院日期：2024-09-18 06:30\n住院天数：13\n主要诊断：肺恶性肿瘤"},
        )

        self.assertIsNone(result)

    def test_first_course_traceability_defaults_to_pass_when_not_proven_late(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        result = _resolve_0603_deterministic_rule(
            {"rule_code": "2.1.2", "rule_title": "首诊记录", "check_rule": "首次病程记录的记录时间-入院时间>8小时则认为是不符合，其他情况默认符合"},
            medical_record_map={
                "documents": [
                    {"doc_id": "doc_0001", "display_name": "入院记录", "section_type": "入院记录"},
                    {"doc_id": "doc_0002", "display_name": "首次病程记录", "section_type": "首次病程记录"},
                ]
            },
            doc_text={"doc_0001": "入院时间：2024-09-05 16:21", "doc_0002": "首次病程记录 未见记录时间"},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertIn("默认符合", result["summary"])

    def test_transfusion_followups_are_na_when_no_transfusion_feature(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        result = _resolve_0603_deterministic_rule(
            {"rule_code": "1.11.2", "rule_title": "输血记录", "check_rule": "有输血记录单"},
            medical_record_map={"documents": [], "possible_case_features": {"has_transfusion": False}},
            doc_text={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "na")

    def test_death_case_discharge_instruction_is_na(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        result = _resolve_0603_deterministic_rule(
            {"rule_code": "1.2.2", "rule_title": "出院医嘱", "check_rule": "有出院医嘱，如有药物注明用法和用量。"},
            medical_record_map={"documents": [], "possible_case_features": {"has_death": True}},
            doc_text={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "na")
        self.assertIn("死亡病例", result["summary"])

    def test_death_case_followup_instruction_is_na(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        result = _resolve_0603_deterministic_rule(
            {"rule_code": "1.2.3", "rule_title": "预后随访告知", "check_rule": "有复诊、复查、随诊医嘱即算符合"},
            medical_record_map={"documents": [], "possible_case_features": {"has_death": True}},
            doc_text={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "na")
        self.assertEqual(result["source"], "deterministic_0603_death_no_discharge_instruction")

    def test_discharge_followup_instruction_passes_when_discharge_advice_has_followup(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        result = _resolve_0603_deterministic_rule(
            {"rule_code": "1.2.3", "rule_title": "预后随访告知", "check_rule": "有复诊、复查、随诊医嘱即算符合"},
            medical_record_map={"documents": [{"doc_id": "doc_0001", "display_name": "日常病程记录", "section_type": "日常病程记录"}]},
            doc_text={"doc_0001": "患者家属要求出院，自动出院，出院医嘱：注意休息与饮食，注意预防感冒，不适随诊。"},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["source"], "deterministic_0603_discharge_followup_instruction")
        self.assertIn("不适随诊", result["evidence_refs"][0]["quote"])

    def test_progress_interval_passes_when_max_gap_not_over_three_days(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        result = _resolve_0603_deterministic_rule(
            {"rule_code": "2.2.2", "rule_title": "查房频次", "check_rule": "超过3天没有病程记录，即认为不符合"},
            medical_record_map={
                "documents": [
                    {"doc_id": "doc_0001", "display_name": "首次病程记录", "section_type": "首次病程记录"},
                    {"doc_id": "doc_0002", "display_name": "日常病程记录", "section_type": "日常病程记录"},
                    {"doc_id": "doc_0003", "display_name": "日常病程记录", "section_type": "日常病程记录"},
                ]
            },
            doc_text={
                "doc_0001": "首次病程记录 2024-09-06 11:09 入院时间：2024-09-05 16:21",
                "doc_0002": "病程记录 2024-09-08 15:44 继续治疗。病程记录 2024-09-10 17:30 处理便血。",
                "doc_0003": "病程记录 2024-09-13 08:08 复查。病程记录 2024-09-16 10:19 观察。病程记录 2024-09-18 06:30 死亡时间：2024-09-18 06:30",
            },
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["source"], "deterministic_0603_progress_interval")

    def test_common_condition_rules_become_na_when_not_applicable(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        result = _resolve_0603_deterministic_rule(
            {"rule_code": "1.5.1", "rule_title": "术前讨论", "check_rule": "术前讨论记录时间<手术医嘱时间"},
            medical_record_map={"documents": [], "possible_case_features": {"has_surgery": False}},
            doc_text={"doc_in": "入院记录 主诉：咳嗽。诊疗计划：内科保守治疗。"},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "na")
        self.assertEqual(result["source"], "deterministic_0603_no_surgery_not_applicable")

    def test_consultation_recorded_in_progress_can_pass_without_review_llm(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        result = _resolve_0603_deterministic_rule(
            {"rule_code": "1.10.3", "rule_title": "会诊记入病程", "check_rule": "病程记录中有会诊记录则认为符合，次数与会诊记录单次数应保持一致。"},
            medical_record_map={
                "documents": [
                    {"doc_id": "doc_consult", "display_name": "会诊记录", "section_type": "会诊记录"},
                    {"doc_id": "doc_progress", "display_name": "日常病程记录", "section_type": "日常病程记录"},
                ],
                "possible_case_features": {"has_consultation": True},
            },
            doc_text={
                "doc_consult": "会诊记录\n申请时间：2024-09-10 16:56\n会诊意见：建议对症处理。",
                "doc_progress": "日常病程记录\n2024-09-10 17:30 已请肛肠科会诊，会诊意见已执行。",
            },
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["source"], "deterministic_0603_consultation_recorded_in_progress")

    def test_discharge_diagnosis_consistency_can_pass_against_discharge_record(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        result = _resolve_0603_deterministic_rule(
            {"rule_code": "3.3.2", "rule_title": "主要诊断一致", "check_rule": "首页中主要诊断与出院记录一致"},
            medical_record_map={
                "documents": [
                    {"doc_id": "doc_cover", "display_name": "病案首页", "section_type": "病案首页"},
                    {"doc_id": "doc_discharge", "display_name": "出院记录", "section_type": "出院记录"},
                ],
                "document_inventory": [],
                "qc_ready_facts": [
                    {
                        "fact_key": "cover_sheet_primary_diagnosis",
                        "value_text": "肺恶性肿瘤",
                        "doc_id": "doc_cover",
                        "evidence_quote": "主要诊断：肺恶性肿瘤",
                        "validation_status": "validated",
                    }
                ],
            },
            doc_text={
                "doc_cover": "病案首页\n主要诊断：肺恶性肿瘤",
                "doc_discharge": "出院记录\n出院诊断：肺恶性肿瘤；高血压病。",
            },
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["source"], "deterministic_0603_discharge_diagnosis_consistency")

    def test_special_drug_rules_are_na_when_no_special_drug_signal(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        result = _resolve_0603_deterministic_rule(
            {"rule_code": "1.7.4", "rule_title": "特殊级抗菌药会诊", "check_rule": "医嘱中有特殊使用级抗生素，在会诊记录中有关于抗生素的会诊意见"},
            medical_record_map={"documents": [], "possible_case_features": {}},
            doc_text={"doc_order": "医嘱单\n0.9%氯化钠注射液 静滴。"},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "na")
        self.assertEqual(result["source"], "deterministic_0603_no_special_drug_not_applicable")

    def test_special_drug_condition_ignores_non_order_template_mentions(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        result = _resolve_0603_deterministic_rule(
            {"rule_code": "1.7.3", "rule_title": "特殊药物知情同意", "check_rule": "医嘱中有特殊使用级抗生素、抗肿瘤药物时，有知情同意书"},
            medical_record_map={
                "documents": [
                    {"doc_id": "doc_order", "display_name": "医嘱单", "section_type": "医嘱单"},
                    {"doc_id": "doc_progress", "display_name": "病程记录", "section_type": "病程记录"},
                ],
                "possible_case_features": {},
            },
            doc_text={
                "doc_order": "医嘱单\n0.9%氯化钠注射液 静滴。",
                "doc_progress": "病程记录\n既往有化疗后骨髓抑制病史。知情同意模板列有万古霉素、靶向药物等选项。",
            },
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "na")
        self.assertEqual(result["source"], "deterministic_0603_no_special_drug_not_applicable")

    def test_progress_similarity_deterministic_pass_below_threshold(self) -> None:
        from app.graph.nodes.chart_qc_0603 import _resolve_0603_deterministic_rule

        result = _resolve_0603_deterministic_rule(
            {"rule_code": "3.2.2", "rule_title": "病程记录复制粘贴", "check_rule": "两次及以上病程记录内容相似度≥95%"},
            medical_record_map={
                "documents": [
                    {"doc_id": "doc_0001", "display_name": "首次病程记录", "section_type": "首次病程记录"},
                    {"doc_id": "doc_0002", "display_name": "日常病程记录", "section_type": "日常病程记录"},
                ]
            },
            doc_text={
                "doc_0001": "首次病程记录 患者肺癌病史多年，本次因进食差入院，计划完善检查。",
                "doc_0002": "病程记录 患者今日出现便血，已请肛肠科会诊并予对症处理。",
            },
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["source"], "deterministic_0603_progress_similarity")

    def test_runner_cancel_check_raises_inside_long_loop(self) -> None:
        from app.graph.cancellation import ReviewRunCancelled
        from app.graph.nodes.chart_qc_0603 import _raise_if_cancel_requested

        with patch("app.graph.nodes.chart_qc_0603.fetch_one", return_value={"cancel_requested_at": "2026-06-03T10:39:12Z"}):
            with self.assertRaises(ReviewRunCancelled):
                _raise_if_cancel_requested(object(), {"run_id": "run-cancel"})

    def test_prompt_allows_landed_pass_when_map_boundary_is_uncertain(self) -> None:
        root = Path(__file__).resolve().parents[3]
        prompt = (root / "backend/app/llm/prompts/tasks/chart_qc_0603_review.md").read_text(encoding="utf-8")

        self.assertIn("即使对应文书边界 uncertain，也应该返回 pass", prompt)
        self.assertIn("相关证据片段", prompt)


class ChartQc0603FinalizeTests(unittest.TestCase):
    def test_finalize_persists_0603_payload_and_schema(self) -> None:
        from app.graph.nodes.finalize_run import finalize_run

        calls = []

        def _record_execute(_conn, _sql, params=()):
            calls.append(params)

        state = {
            "run_id": "run-1",
            "case_id": "case-1",
            "case_version": 1,
            "flags": {},
            "errors": [],
            "warnings": [],
            "report": {"final_outcome": "review_needed", "overall_summary": "0603 done"},
            "result_schema_version": "chart_qc_0603_v1",
            "chart_qc_0603_result": {"schema_version": "chart_qc_0603_v1", "counts": {"review_needed": 1}},
        }
        with patch("app.graph.nodes.finalize_run.execute", side_effect=_record_execute):
            finalize_run(state, object(), datetime.now(timezone.utc))
        self.assertTrue(calls)
        params = calls[-1]
        self.assertEqual(params[6], "chart_qc_0603_v1")
        payload = json.loads(params[7])
        self.assertIn("chart_qc_0603_result", payload)


if __name__ == "__main__":
    unittest.main()
