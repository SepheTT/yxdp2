from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.graph.cancellation import ReviewRunCancelled
from app.graph.nodes.extract_patient_facts import extract_patient_facts, _extract_frequency_text, _segment_max_chars_for_state
from app.skills_runtime.rule_engine import run_rules


REQUIRED_PATIENT_FACT_KEYS = {
    "schema_version",
    "manual_notes",
    "manual_notes_user",
    "chief_complaint",
    "known_allergies",
    "allergies",
    "comorbidities",
    "diagnoses",
    "medications",
    "lab_results",
    "vitals",
    "procedures",
    "course_events",
    "text_length",
    "document_profile",
    "clinical_flags",
    "document_signals",
    "missing_fields",
    "source_refs",
}


class TestExtractPatientFactsSchema(unittest.TestCase):
    @staticmethod
    def _mock_settings() -> SimpleNamespace:
        return SimpleNamespace(
            llm_enabled=False,
            llm_mock_mode=True,
            llm_api_key="",
            llm_api_base="http://127.0.0.1:8000",
            llm_task_model_overrides={},
        )

    @staticmethod
    def _direct_llm_settings() -> SimpleNamespace:
        return SimpleNamespace(
            llm_enabled=True,
            llm_mock_mode=False,
            llm_api_key="test-key",
            llm_api_base="http://127.0.0.1:8000",
            llm_task_model_overrides={},
            llm_timeout_seconds=90,
            model_registry_enabled="false",
        )

    def _build_state(self, *, parsed_text: str, manual_notes: str = "") -> dict:
        return {
            "patient_context": {
                "manual_notes": manual_notes,
                "chief_complaint": "",
                "known_allergies": "",
                "comorbidities": [],
            },
            "parsed_text": parsed_text,
            "chunks": [
                {
                    "chunk_id": "chunk-1",
                    "text": "2024-01-02 入院，给予阿司匹林 100mg qd，继续抗血小板治疗。",
                },
                {
                    "chunk_id": "chunk-2",
                    "text": "出院诊断：急性脑梗死；高血压。",
                },
            ],
            "llm_events": [],
            "flags": {},
        }

    def test_extract_patient_facts_emits_frozen_v1_schema(self) -> None:
        parsed_text = (
            "主诉：头痛伴左侧乏力3天。\n"
            "过敏史：青霉素过敏。\n"
            "出院诊断：急性脑梗死；高血压。\n"
            "2024-01-02 入院，给予阿司匹林 100mg qd。\n"
            "2024-01-03 行CTA检查。\n"
            "LDL-C 1.3 mmol/L。\n"
            "BP 150/90 mmHg。\n"
            "病程记录：症状逐渐好转，继续抗血小板治疗。病程记录：症状逐渐好转，继续抗血小板治疗。\n"
        )
        state = self._build_state(parsed_text=parsed_text, manual_notes="人工备注：入院后启动抗血小板治疗。")

        with (
            patch(
                "app.core.config.get_settings",
                return_value=self._mock_settings(),
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.search_chunks",
                return_value=[{"chunk_id": "chunk-1", "text": state["chunks"][0]["text"]}],
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.llm_extract_segment_facts",
                return_value=(
                    {
                        "diagnoses": ["急性脑梗死"],
                        "medications": [
                            {
                                "name": "阿司匹林",
                                "dose": "100mg",
                                "frequency": "qd",
                                "route": "po",
                            }
                        ],
                        "lab_results": [
                            {
                                "item": "LDL-C",
                                "value": "1.3",
                                "unit": "mmol/L",
                                "time": "2024-01-02",
                            }
                        ],
                        "vitals": [
                            {
                                "item": "BP",
                                "value": "150/90 mmHg",
                                "time": "2024-01-02",
                            }
                        ],
                        "procedures": ["CTA"],
                        "course_events": [
                            {"time": "2024-01-02", "event": "入院"},
                            {"time": "2024-01-03", "event": "CTA检查"},
                        ],
                        "allergies": "青霉素",
                        "comorbidities": ["高血压"],
                        "chief_complaint": "头痛伴左侧乏力3天",
                    },
                    {"task": "extract_segment_facts"},
                ),
            ),
        ):
            result = extract_patient_facts(state)

        patient_facts = result["patient_facts"]
        self.assertTrue(REQUIRED_PATIENT_FACT_KEYS.issubset(patient_facts.keys()))
        self.assertEqual(patient_facts["schema_version"], "patient_facts_v2")
        self.assertEqual(patient_facts["manual_notes_user"], "人工备注：入院后启动抗血小板治疗。")
        self.assertEqual(patient_facts["manual_notes"], "人工备注：入院后启动抗血小板治疗。")
        self.assertEqual(patient_facts["chief_complaint"], "头痛伴左侧乏力3天")
        self.assertEqual(patient_facts["known_allergies"], "青霉素")
        self.assertEqual(patient_facts["allergies"], "青霉素")
        self.assertEqual(patient_facts["diagnoses"], ["急性脑梗死", "高血压"])
        self.assertEqual(patient_facts["medications"][0]["name"], "阿司匹林")
        self.assertEqual(patient_facts["lab_results"][0]["item"], "LDL-C")
        self.assertEqual(patient_facts["vitals"][0]["item"], "BP")
        self.assertEqual(patient_facts["course_events"][0]["event"], "入院")
        self.assertEqual(patient_facts["source_refs"][0]["chunk_id"], "chunk-1")
        self.assertIn("阿司匹林", patient_facts["document_profile"]["medication_names"])

    def test_extract_patient_facts_falls_back_to_document_profile_views(self) -> None:
        parsed_text = (
            "主诉：头痛伴左侧乏力3天。\n"
            "过敏史：青霉素过敏。\n"
            "出院诊断：急性脑梗死；高血压。\n"
            "2024-01-02 入院，给予阿司匹林 100mg qd、阿托伐他汀 20mg qn。\n"
            "2024-01-03 行CTA检查。\n"
            "病程记录：症状逐渐好转，继续抗血小板治疗。病程记录：症状逐渐好转，继续抗血小板治疗。\n"
        )
        state = self._build_state(parsed_text=parsed_text)

        with (
            patch(
                "app.core.config.get_settings",
                return_value=self._mock_settings(),
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.search_chunks",
                return_value=[{"chunk_id": "chunk-2", "text": state["chunks"][1]["text"]}],
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.llm_extract_segment_facts",
                return_value=({}, {"task": "extract_segment_facts"}),
            ),
        ):
            result = extract_patient_facts(state)

        patient_facts = result["patient_facts"]
        medication_names = [item["name"] for item in patient_facts["medications"]]

        self.assertEqual(patient_facts["schema_version"], "patient_facts_v2")
        self.assertIn("急性脑梗死", patient_facts["diagnoses"])
        self.assertIn("阿司匹林", medication_names)
        self.assertTrue(patient_facts["course_events"])
        self.assertTrue(
            any("2024-01-02" in item.get("event", "") for item in patient_facts["course_events"])
        )
        self.assertIsInstance(patient_facts["procedures"], list)
        self.assertEqual(patient_facts["source_refs"][0]["chunk_id"], "chunk-2")
        self.assertIsInstance(patient_facts["missing_fields"], list)
        self.assertIsInstance(patient_facts["lab_results"], list)
        self.assertIsInstance(patient_facts["vitals"], list)

    def test_extract_patient_facts_fallback_preserves_order_core_and_key_labs(self) -> None:
        parsed_text = (
            "患者男，67岁，体重70kg。\n"
            "2024-01-02 入院，给予奥美拉唑 20mg bid 口服。\n"
            "检验：肌酐 80 umol/L。\n"
        )
        state = self._build_state(parsed_text=parsed_text)
        state["chunks"] = [
            {
                "chunk_id": "chunk-med",
                "text": parsed_text,
            }
        ]

        with (
            patch(
                "app.core.config.get_settings",
                return_value=self._mock_settings(),
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.search_chunks",
                return_value=[{"chunk_id": "chunk-med", "text": parsed_text}],
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.llm_extract_segment_facts",
                return_value=({}, {"task": "extract_segment_facts"}),
            ),
        ):
            result = extract_patient_facts(state)

        patient_facts = result["patient_facts"]
        pharmacy_core = patient_facts["pharmacy_core"]
        order = pharmacy_core["medication_orders"][0]

        self.assertEqual(order["raw_name"], "奥美拉唑")
        self.assertEqual(order["dose_text"], "20mg")
        self.assertEqual(order["dose_value"], 20.0)
        self.assertEqual(order["frequency"].lower(), "bid")
        self.assertEqual(order["route"], "口服")
        self.assertTrue(order["source_refs"])
        self.assertEqual(pharmacy_core["patient_basics"]["weight_kg"], 70.0)
        self.assertEqual(pharmacy_core["key_labs"][0]["name"], "肌酐")
        self.assertEqual(pharmacy_core["key_labs"][0]["value_text"], "80")
        missing_keys = {item["key"] for item in pharmacy_core["missingness"]}
        self.assertNotIn("missing_medication_order_core_fields", missing_keys)
        self.assertNotIn("missing_renal_function_lab", missing_keys)

    def test_extract_patient_facts_fallback_preserves_adjacent_route_frequency_order_core(self) -> None:
        parsed_text = (
            "患者男，67岁，体重70kg。\n"
            "2024-01-02 入院，给予阿司匹林 100mg 口服qd。\n"
            "2024-01-03 给予头孢哌酮 2g 静脉滴注q12h。\n"
            "检验：肌酐 80 umol/L。\n"
        )
        state = self._build_state(parsed_text=parsed_text)
        state["chunks"] = [{"chunk_id": "chunk-adjacent-frequency", "text": parsed_text}]

        with (
            patch(
                "app.core.config.get_settings",
                return_value=self._mock_settings(),
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.search_chunks",
                return_value=[{"chunk_id": "chunk-adjacent-frequency", "text": parsed_text}],
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.llm_extract_segment_facts",
                return_value=({}, {"task": "extract_segment_facts"}),
            ),
        ):
            result = extract_patient_facts(state)

        pharmacy_core = result["patient_facts"]["pharmacy_core"]
        orders = pharmacy_core["medication_orders"]
        self.assertGreaterEqual(len(orders), 2)
        self.assertEqual(orders[0]["frequency"].lower(), "qd")
        self.assertEqual(orders[0]["route"], "口服")
        self.assertEqual(orders[1]["frequency"].lower(), "q12h")
        self.assertEqual(orders[1]["route"], "静脉滴注")
        self.assertTrue(all(order.get("source_refs") for order in orders[:2]))
        missing_keys = {item["key"] for item in pharmacy_core["missingness"]}
        self.assertNotIn("missing_medication_order_core_fields", missing_keys)

    def test_extract_patient_facts_fallback_preserves_weight_header_unit_and_renal_context(self) -> None:
        parsed_text = (
            "患者女，72岁。\n"
            "基本信息：体质量（kg）72.5。\n"
            "2024-01-02 给予阿司匹林 100mg 口服qd。\n"
            "肾功能：肾小球滤过率 65 ml/min/1.73m2，胱抑素C 1.2 mg/L。\n"
        )
        state = self._build_state(parsed_text=parsed_text)
        state["chunks"] = [{"chunk_id": "chunk-renal-context", "text": parsed_text}]

        with (
            patch(
                "app.core.config.get_settings",
                return_value=self._mock_settings(),
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.search_chunks",
                return_value=[{"chunk_id": "chunk-renal-context", "text": parsed_text}],
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.llm_extract_segment_facts",
                return_value=({}, {"task": "extract_segment_facts"}),
            ),
        ):
            result = extract_patient_facts(state)

        pharmacy_core = result["patient_facts"]["pharmacy_core"]
        basics = pharmacy_core["patient_basics"]
        key_lab_names = {item["name"] for item in pharmacy_core["key_labs"]}
        missing_keys = {item["key"] for item in pharmacy_core["missingness"]}

        self.assertEqual(basics["weight_kg"], 72.5)
        self.assertTrue(basics["source_refs_by_field"]["weight_kg"])
        self.assertIn("肾小球滤过率", key_lab_names)
        self.assertIn("胱抑素C", key_lab_names)
        self.assertNotIn("missing_weight", missing_keys)
        self.assertNotIn("missing_renal_function_lab", missing_keys)

    def test_extract_patient_facts_weight_header_unit_ignores_non_patient_mass_context(self) -> None:
        parsed_text = (
            "患者女，30岁。\n"
            "产科记录：胎儿体质量（kg）3.0，身体质量指数 22 kg/m2，干体质量（kg）3.1。\n"
            "2024-01-02 给予阿司匹林 100mg 口服qd。\n"
            "肾功能：肾小球滤过率 65 ml/min/1.73m2。\n"
        )
        state = self._build_state(parsed_text=parsed_text)
        state["chunks"] = [{"chunk_id": "chunk-non-patient-weight", "text": parsed_text}]

        with (
            patch(
                "app.core.config.get_settings",
                return_value=self._mock_settings(),
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.search_chunks",
                return_value=[{"chunk_id": "chunk-non-patient-weight", "text": parsed_text}],
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.llm_extract_segment_facts",
                return_value=({}, {"task": "extract_segment_facts"}),
            ),
        ):
            result = extract_patient_facts(state)

        pharmacy_core = result["patient_facts"]["pharmacy_core"]
        self.assertIsNone(pharmacy_core["patient_basics"]["weight_kg"])
        self.assertIn("missing_weight", {item["key"] for item in pharmacy_core["missingness"]})

    def test_pharmacy_frequency_extracts_latin_token_after_chinese_route(self) -> None:
        self.assertEqual(_extract_frequency_text("阿司匹林 100 mg 口服qd"), "qd")
        self.assertEqual(_extract_frequency_text("头孢哌酮 2 g 静脉滴注q12h"), "q12h")
        self.assertEqual(_extract_frequency_text("布洛芬 10 ml 口服tid"), "tid")

    def test_pharmacy_frequency_does_not_match_latin_token_inside_words(self) -> None:
        for text in ["100qd", "qd5", "Aqd", "qdA", "Qid_token", "stride", "qdate", "abide"]:
            with self.subTest(text=text):
                self.assertEqual(_extract_frequency_text(text), "")

    def test_extract_patient_facts_fallback_does_not_treat_labs_as_medications(self) -> None:
        parsed_text = (
            "患者男，67岁，体重70kg。\n"
            "检验：白蛋白 35 g/L，血红蛋白 120 g/L，总蛋白 65 g/L，CRP 8 mg/L，HbA1c 6.5%，APTT 31 s。\n"
            "2024-01-02 入院，给予奥美拉唑 20mg bid 口服。\n"
        )
        state = self._build_state(parsed_text=parsed_text)
        state["chunks"] = [{"chunk_id": "chunk-lab", "text": parsed_text}]

        with (
            patch(
                "app.core.config.get_settings",
                return_value=self._mock_settings(),
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.search_chunks",
                return_value=[{"chunk_id": "chunk-lab", "text": parsed_text}],
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.llm_extract_segment_facts",
                return_value=({}, {"task": "extract_segment_facts"}),
            ),
        ):
            result = extract_patient_facts(state)

        patient_facts = result["patient_facts"]
        med_names = {item["name"] for item in patient_facts["medications"]}
        lab_names = [item["name"] for item in patient_facts["pharmacy_core"]["key_labs"]]

        self.assertIn("奥美拉唑", med_names)
        self.assertNotIn("白蛋白", med_names)
        self.assertNotIn("血红蛋白", med_names)
        self.assertNotIn("总蛋白", med_names)
        self.assertIn("白蛋白", lab_names)
        self.assertIn("血红蛋白", lab_names)
        self.assertIn("CRP", lab_names)
        self.assertIn("APTT", lab_names)
        self.assertNotIn("Cr", lab_names)
        self.assertNotIn("Hb", lab_names)
        self.assertNotIn("PT", lab_names)

    def test_extract_patient_facts_skips_exclusion_style_differential_text(self) -> None:
        parsed_text = (
            "主诉：右侧肢体乏力。\n"
            "出院诊断：急性脑梗死；脑出血：多有高血压病史，活动中发病，有头痛，本病人可排除。\n"
            "2024-12-01 入院，给予阿司匹林 100mg qd。\n"
        )
        state = self._build_state(parsed_text=parsed_text)

        with (
            patch(
                "app.core.config.get_settings",
                return_value=self._mock_settings(),
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.search_chunks",
                return_value=[{"chunk_id": "chunk-2", "text": state["chunks"][1]["text"]}],
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.llm_extract_segment_facts",
                return_value=({}, {"task": "extract_segment_facts"}),
            ),
        ):
            result = extract_patient_facts(state)

        self.assertEqual(result["patient_facts"]["diagnoses"], ["急性脑梗死"])

    def test_cancel_check_stops_before_segment_llm_call(self) -> None:
        state = self._build_state(parsed_text="病程记录：患者入院后完善检查，继续观察。\n")
        checks = {"count": 0}

        def _cancel_on_segment_boundary() -> None:
            checks["count"] += 1
            if checks["count"] >= 2:
                raise ReviewRunCancelled("rr-1")

        state["_cancel_check"] = _cancel_on_segment_boundary

        with (
            patch(
                "app.core.config.get_settings",
                return_value=self._mock_settings(),
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.search_chunks",
                return_value=[],
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.llm_extract_segment_facts",
            ) as mock_segment_llm,
        ):
            with self.assertRaises(ReviewRunCancelled):
                extract_patient_facts(state)

        self.assertGreaterEqual(checks["count"], 2)
        mock_segment_llm.assert_not_called()

    def test_chart_qc_uses_smaller_segment_size(self) -> None:
        self.assertEqual(
            _segment_max_chars_for_state({"current_capability_type": "chart_qc"}),
            2500,
        )
        self.assertEqual(
            _segment_max_chars_for_state({"review_types": ["chart_qc_case_review"]}),
            2500,
        )
        self.assertEqual(
            _segment_max_chars_for_state({"current_capability_type": "medication_review"}),
            3500,
        )

    def test_direct_segment_extraction_uses_chart_qc_json_parser_repairs(self) -> None:
        state = self._build_state(parsed_text="病程记录：患者诊断高血压，给予氨氯地平。\n")
        response_content = (
            "模型输出如下：```json\n"
            '{"diagnoses":["高血压"],"medications":[{"name":"氨氯地平"}]}\n'
            "``` 以上为结构化结果。"
        )

        with (
            patch(
                "app.core.config.get_settings",
                return_value=self._direct_llm_settings(),
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.search_chunks",
                return_value=[],
            ),
            patch(
                "app.llm.registry_runtime.post_chat_completion",
                return_value={"choices": [{"message": {"content": response_content}}]},
            ),
        ):
            result = extract_patient_facts(state)

        self.assertIn("高血压", result["patient_facts"]["diagnoses"])
        medication_names = [item["name"] for item in result["patient_facts"]["medications"]]
        self.assertIn("氨氯地平", medication_names)
        self.assertEqual(result.get("runtime_diagnostics"), None)

    def test_direct_segment_json_parse_failure_records_runtime_diagnostic(self) -> None:
        state = self._build_state(parsed_text="病程记录：患者诊断高血压，给予氨氯地平。\n")

        with (
            patch(
                "app.core.config.get_settings",
                return_value=self._direct_llm_settings(),
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.search_chunks",
                return_value=[],
            ),
            patch(
                "app.llm.registry_runtime.post_chat_completion",
                return_value={"choices": [{"message": {"content": '{"diagnoses":["高血压"'}}]},
            ) as mock_post,
            patch(
                "app.graph.nodes.extract_patient_facts.llm_extract_patient_facts",
                return_value=({"diagnoses": ["高血压"], "medications": []}, {"task": "extract_patient_facts"}),
            ),
        ):
            result = extract_patient_facts(state)

        diagnostics = result.get("runtime_diagnostics") or []
        self.assertEqual(diagnostics[0]["node"], "extract_patient_facts")
        self.assertEqual(diagnostics[0]["task"], "extract_segment_facts")
        self.assertEqual(diagnostics[0]["code"], "json_parse_truncated")
        self.assertTrue(result.get("flags", {}).get("llm_runtime_degraded"))
        self.assertEqual(result["llm_events"][0]["error_code"], "json_parse_truncated")
        self.assertTrue(result["llm_events"][0]["parse_retry_attempted"])
        self.assertFalse(result["llm_events"][0]["parse_retry_recovered"])
        self.assertEqual(mock_post.call_count, 2)

    def test_direct_segment_json_parse_failure_retries_and_recovers(self) -> None:
        state = self._build_state(
            parsed_text='<div align="center">病程记录</div>患者诊断高血压，给予氨氯地平。\n'
        )
        state["current_capability_type"] = "chart_qc"
        recovered_content = '{"diagnoses":["高血压"],"medications":[{"name":"氨氯地平"}]}'

        with (
            patch(
                "app.core.config.get_settings",
                return_value=self._direct_llm_settings(),
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.search_chunks",
                return_value=[],
            ),
            patch(
                "app.llm.registry_runtime.post_chat_completion",
                side_effect=[
                    {"choices": [{"message": {"content": '{"diagnoses":["高血压"'}}]},
                    {"choices": [{"message": {"content": recovered_content}}]},
                ],
            ) as mock_post,
            patch(
                "app.graph.nodes.extract_patient_facts.llm_extract_patient_facts",
            ) as mock_fallback,
        ):
            result = extract_patient_facts(state)

        self.assertIn("高血压", result["patient_facts"]["diagnoses"])
        medication_names = [item["name"] for item in result["patient_facts"]["medications"]]
        self.assertIn("氨氯地平", medication_names)
        self.assertEqual(result.get("runtime_diagnostics"), None)
        self.assertFalse(result.get("flags", {}).get("llm_runtime_degraded"))
        self.assertEqual(mock_post.call_count, 2)
        initial_message = mock_post.call_args_list[0].kwargs["messages"][0]["content"]
        self.assertNotIn("<div", initial_message)
        retry_message = mock_post.call_args_list[1].kwargs["messages"][0]["content"]
        self.assertIn("JSON 修复重试要求", retry_message)
        self.assertIn("必须保留的 JSON 字段模板", retry_message)
        self.assertIn("绝不要返回空白内容", retry_message)
        self.assertNotIn("患者背景", retry_message)
        self.assertNotIn("<div", retry_message)
        self.assertNotIn("retry_attempt", mock_post.call_args_list[0].kwargs["source_context"])
        retry_context = mock_post.call_args_list[1].kwargs["source_context"]
        self.assertEqual(retry_context["retry_attempt"], 1)
        self.assertEqual(retry_context["retry_reason"], "json_parse_failure")
        self.assertEqual(retry_context["retry_of_segment_index"], 1)
        mock_fallback.assert_not_called()
        self.assertTrue(result["llm_events"][0]["parse_retry_attempted"])
        self.assertTrue(result["llm_events"][0]["parse_retry_recovered"])
        self.assertEqual(result["llm_events"][0]["initial_error_code"], "json_parse_truncated")

    def test_direct_segment_json_retry_exception_records_single_diagnostic(self) -> None:
        state = self._build_state(parsed_text="病程记录：患者诊断高血压，给予氨氯地平。\n")

        with (
            patch(
                "app.core.config.get_settings",
                return_value=self._direct_llm_settings(),
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.search_chunks",
                return_value=[],
            ),
            patch(
                "app.llm.registry_runtime.post_chat_completion",
                side_effect=[
                    {"choices": [{"message": {"content": '{"diagnoses":["高血压"'}}]},
                    RuntimeError("retry transport failed"),
                ],
            ) as mock_post,
            patch(
                "app.graph.nodes.extract_patient_facts.llm_extract_patient_facts",
                return_value=({"diagnoses": ["高血压"], "medications": []}, {"task": "extract_patient_facts"}),
            ),
        ):
            result = extract_patient_facts(state)

        diagnostics = result.get("runtime_diagnostics") or []
        self.assertEqual(len(diagnostics), 1)
        self.assertEqual(diagnostics[0]["code"], "json_parse_truncated")
        detail = diagnostics[0]["detail"]
        self.assertTrue(detail["parse_retry_attempted"])
        self.assertFalse(detail["parse_retry_recovered"])
        self.assertEqual(detail["initial_error_code"], "json_parse_truncated")
        self.assertIn("retry transport failed", detail["retry_exception"])
        self.assertEqual(mock_post.call_count, 2)

    def test_direct_segment_json_retry_cancel_propagates(self) -> None:
        state = self._build_state(parsed_text="病程记录：患者诊断高血压，给予氨氯地平。\n")

        with (
            patch(
                "app.core.config.get_settings",
                return_value=self._direct_llm_settings(),
            ),
            patch(
                "app.graph.nodes.extract_patient_facts.search_chunks",
                return_value=[],
            ),
            patch(
                "app.llm.registry_runtime.post_chat_completion",
                side_effect=[
                    {"choices": [{"message": {"content": '{"diagnoses":["高血压"'}}]},
                    ReviewRunCancelled("run-1"),
                ],
            ) as mock_post,
        ):
            with self.assertRaises(ReviewRunCancelled):
                extract_patient_facts(state)

        self.assertEqual(mock_post.call_count, 2)
        self.assertEqual(state.get("runtime_diagnostics"), None)


class TestRuleEngineTopLevelViews(unittest.TestCase):
    def test_run_rules_uses_top_level_medications_for_compiled_skill_matching(self) -> None:
        patient_facts = {
            "chief_complaint": "脑梗死后用药复核",
            "known_allergies": "",
            "comorbidities": ["高血压"],
            "diagnoses": ["急性脑梗死"],
            "medications": [{"name": "阿司匹林"}],
            "course_events": [{"time": "2024-01-02", "event": "入院后启动阿司匹林"}],
            "text_length": 420,
            "missing_fields": [],
            "document_profile": {
                "coverage": {
                    "domain_hit_count": 2,
                    "diagnosis_count": 1,
                    "medication_count": 1,
                    "lab_line_count": 0,
                    "vital_line_count": 0,
                    "imaging_line_count": 0,
                    "procedure_line_count": 0,
                    "course_event_count": 1,
                },
                "diagnoses": [],
                "medication_names": [],
                "medication_lines": [],
                "course_events": [],
                "focus_terms": [],
            },
            "document_signals": {"meaningful_char_count": 180},
            "clinical_flags": {},
        }
        skill_dsl_bundle = {
            "stroke_medication_review": {
                "rules": [
                    {
                        "id": "aspirin_rule",
                        "check": "阿司匹林 剂量核验",
                        "condition": "阿司匹林用于脑梗死二级预防时需核验剂量",
                        "action": "核对阿司匹林适应证与剂量",
                        "severity": "C",
                    }
                ]
            }
        }

        findings = run_rules(
            ["stroke_medication_review"],
            patient_facts,
            False,
            skill_dsl_bundle=skill_dsl_bundle,
        )

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["rule_id"], "aspirin_rule")
        self.assertEqual(findings[0]["review_type"], "stroke_medication_review")
        self.assertIn("阿司匹林", findings[0]["related_medications"])


if __name__ == "__main__":
    unittest.main()
