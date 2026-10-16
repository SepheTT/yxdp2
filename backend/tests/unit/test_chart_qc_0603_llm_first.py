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



class ChartQc0603RunnerTests(unittest.TestCase):
    def test_llm_jsonish_code_fence_is_parsed(self) -> None:
        from app.llm.client import _loads_jsonish_object

        parsed = _loads_jsonish_object(
            '好的，结果如下：\n```json\n{"results":[{"code":"1.1.1","status":"pass"}]}\n```'
        )

        self.assertEqual(parsed["results"][0]["code"], "1.1.1")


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















































    def test_prompt_allows_landed_pass_when_map_boundary_is_uncertain(self) -> None:
        root = Path(__file__).resolve().parents[3]
        prompt = (root / "backend/app/llm/prompts/tasks/chart_qc_0603_review.md").read_text(encoding="utf-8")

        self.assertIn("即使对应文书边界 uncertain，也应该返回 pass", prompt)
        self.assertIn("相关证据片段", prompt)




if __name__ == "__main__":
    unittest.main()
