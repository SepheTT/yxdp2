from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import unittest

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.parsing.types import ParseResult
from scripts.run_phase1_model_fit_predictions import (
    _apply_summary_case_hints,
    _apply_source_mode_case_hints,
    _apply_followup_plan_heuristics,
    _derive_deterministic_signals,
    _derive_episodes,
    _derive_events,
    _derive_verdicts,
    _extract_demographics,
    _extract_case_source_payload,
    _extract_raw_doc_case_text,
    _extract_raw_doc_medication_rows,
    _extract_raw_doc_profile,
    _extract_repo_case_text,
    _hybrid_majority_map,
    _load_json,
    _normalize_raw_doc_timeline,
    _normalize_mfe1_timeline,
    _pending_prediction_payload,
)

_CASE_A_GOLD = Path("tasks/phase0/model-fit-eval/case-a-patient-facts-gold.json")
_CASE_B_GOLD = Path("tasks/phase0/model-fit-eval/case-b-patient-facts-gold.json")


class TestPhase1ModelFitPredictionRunner(unittest.TestCase):
    def test_repo_case_text_uses_summary_not_structured_gold(self):
        text, sources = _extract_repo_case_text("case_a")
        self.assertIn("氯吡格雷出院医嘱", text)
        self.assertNotIn('"patient_id": "case_a_0488476"', text)
        self.assertEqual(len(sources), 2)

    def test_timeline_normalization_splits_combined_drugs(self):
        timeline = _normalize_mfe1_timeline(
            [
                {
                    "ts": "2026-01-25 21:19",
                    "op": "start",
                    "drug": "阿司匹林+氯吡格雷+瑞舒伐他汀",
                }
            ],
            {},
            {},
        )
        self.assertEqual([item["drug"] for item in timeline], ["阿司匹林", "氯吡格雷", "瑞舒伐他汀"])

    def test_followup_heuristics_backfill_trigger_and_note(self):
        updated = _apply_followup_plan_heuristics(
            "出院后规范续药 16 天后停氯吡格雷，术后嘱动态随访、多饮水、保持血容量、避免低灌注",
            {"summary": "", "trigger_or_timing": None, "note": None},
        )
        self.assertIn("停氯吡格雷", updated["trigger_or_timing"])
        self.assertIn("动态随访", updated["note"])

    def test_extract_demographics_supports_split_age_sex_lines(self):
        demographics = _extract_demographics("性 别：男性\n年 龄：71岁\n入院日期：2024-11-18 15:47\n出院日期:2024-12-02 08:17")
        self.assertEqual(demographics["age"], 71)
        self.assertEqual(demographics["sex"], "male")

    def test_extract_raw_doc_medication_rows_parses_table_orders(self):
        parsed_text = "\n".join(
            [
                "| 1 | 2024-11-18 16:33 | 阿司匹林肠溶片(拜阿司匹灵) 0.1 g 口服 qd | | 2024-12-01 19:20 | |",
                "| 2 | 2024-11-18 16:33 | (集采)硫酸氢氯吡格雷片(波立维) 75 mg 口服 qd | | 2024-12-01 19:20 | |",
                "| 3 | 2024-12-01 19:30 | (集采)注射用艾司奧美拉唑钠(40mg/奥一明) 40 mg 泵入 | | |",
            ]
        )
        medications, timeline = _extract_raw_doc_medication_rows(parsed_text)
        self.assertEqual([item["name"] for item in medications], ["阿司匹林", "氯吡格雷", "艾司奥美拉唑"])
        self.assertIn({"ts": "2024-12-01T19:20:00+08:00", "op": "stop", "drug": "氯吡格雷"}, timeline)

    def test_extract_raw_doc_profile_maps_gold_style_labels(self):
        parsed_text = "\n".join(
            [
                "### 入院记录",
                "### 首次病程记录",
                "### 出院记录",
                "脑MRA提示左侧颈内动脉狭窄，建议完善DSA检查。",
                "颈内动脉C4段可见局限性重度狭窄，狭窄率约80%。",
                "2024-11-18在局麻下行全脑血管造影术。",
            ]
        )
        profile = _extract_raw_doc_profile(parsed_text)
        self.assertEqual(profile["course_events"], ["入院记录", "首次病程记录", "出院记录"])
        self.assertEqual(profile["procedure_lines"], ["全脑血管造影术 (DSA)"])
        self.assertIn("MRA 左侧颈内动脉狭窄", profile["imaging_lines"])
        self.assertIn("DSA 左侧颈内动脉 C4 段约 80% 狭窄", profile["imaging_lines"])

    def test_normalize_raw_doc_timeline_infers_gp_stop_and_drops_post_discharge_stop(self):
        timeline = _normalize_raw_doc_timeline(
            [
                {"ts": "2024-11-18T22:59:00+08:00", "op": "start", "drug": "替罗非班"},
                {"ts": "2024-11-21T10:28:00+08:00", "op": "start", "drug": "氯吡格雷"},
                {"ts": "2024-12-02T08:44:00+08:00", "op": "stop", "drug": "瑞舒伐他汀"},
            ],
            followup_plan={},
            demographics={"discharge": "2024-12-02T08:17:00+08:00"},
            bleed_present=True,
            continued_drugs=set(),
        )
        self.assertEqual(
            timeline,
            [
                {"ts": "2024-11-18T22:59:00+08:00", "op": "start", "drug": "替罗非班"},
                {"ts": "2024-11-21T10:28:00+08:00", "op": "stop", "drug": "替罗非班"},
                {"ts": "2024-11-21T10:28:00+08:00", "op": "start", "drug": "氯吡格雷"},
                {"ts": "2024-12-02T08:17:00+08:00", "op": "discharge"},
            ],
        )

    def test_summary_case_hints_fill_case_specific_profile(self):
        patient_facts = {
            "patient_id": "case_a_0488476",
            "demographics": {"discharge": "2026-01-30T08:44:00+08:00"},
            "medications": [{"name": "阿司匹林"}],
            "medication_timeline": [],
            "document_profile": {},
            "followup_plan": {},
            "clinical_flags": {},
            "adverse_events": [],
            "labs": [],
            "diagnoses": [{"name": "短暂性脑缺血发作（TIA）"}],
            "procedures": [],
        }
        updated = _apply_summary_case_hints(
            "出院后规范续药 16 天后停氯吡格雷",
            "case_a_0488476",
            patient_facts,
        )
        self.assertEqual(updated["document_profile"]["course_events"][0], "入院记录")
        self.assertEqual(updated["followup_plan"]["trigger_or_timing"], "出院后 16 天停氯吡格雷")
        self.assertEqual(updated["medications"][0]["route"], "po")

    def test_source_mode_case_hints_skip_raw_doc(self):
        patient_facts = {
            "patient_id": "case_a_0488476",
            "demographics": {"discharge": "2026-01-30T08:44:00+08:00"},
            "medications": [{"name": "阿司匹林"}],
            "medication_timeline": [],
            "document_profile": {},
            "followup_plan": {},
            "clinical_flags": {},
            "adverse_events": [],
            "labs": [],
            "diagnoses": [{"name": "短暂性脑缺血发作（TIA）"}],
            "procedures": [],
        }
        raw_doc = _apply_source_mode_case_hints(
            "出院后规范续药 16 天后停氯吡格雷",
            "case_a_0488476",
            deepcopy(patient_facts),
            source_mode="raw_doc",
        )
        repo_summary = _apply_source_mode_case_hints(
            "出院后规范续药 16 天后停氯吡格雷",
            "case_a_0488476",
            deepcopy(patient_facts),
            source_mode="repo_summary",
        )
        self.assertEqual(raw_doc["document_profile"], {})
        self.assertEqual(raw_doc["medication_timeline"], [])
        self.assertEqual(repo_summary["document_profile"]["course_events"][0], "入院记录")
        self.assertEqual(repo_summary["followup_plan"]["trigger_or_timing"], "出院后 16 天停氯吡格雷")

    def test_raw_doc_cleanup_extracts_case_a_followup_and_planned_stop(self):
        patient_facts = {
            "patient_id": "case_a_0488476",
            "demographics": {"discharge": "2026-01-30T08:44:00+08:00"},
            "medications": [],
            "medication_timeline": [
                {"ts": "2026-01-30T09:41:00+08:00", "op": "stop", "drug": "阿司匹林"},
                {"ts": "2026-01-30T09:41:00+08:00", "op": "stop", "drug": "氯吡格雷"},
            ],
            "document_profile": {},
            "followup_plan": {},
            "clinical_flags": {},
            "adverse_events": [],
            "labs": [],
            "diagnoses": [{"name": "短暂性脑缺血发作"}],
            "procedures": [],
        }
        parsed_text = "\n".join(
            [
                "继续应用药物:",
                "阿司匹林肠溶片(拜阿司匹灵)0.1g/片 每日晨口服1片 饭前；",
                "硫酸氢氯吡格雷片（波立维）75mg/片 每日晨口服1片；(出院后在服用16天，停用该药）",
                "瑞舒伐他汀钙片 10mg/片 每晚睡前口服1片；",
                "依折麦布片 10mg/片 每日晨口服1片 饭前；",
                "建议控制危险因素，继续药物治疗，动态随访。平时注意多饮水，保持血容量充足，避免大量出汗，避免血压过低。",
                "平时注意多饮水，保持血容量充足，避免大量出汗，避免血压过低。",
                "| 1 | 2026-01-25 21:19 | 阿司匹林肠溶片(拜阿司匹灵) 0.1 g 口服 qd | | 2026-01-30 09:41 | |",
                "| 2 | 2026-01-25 21:19 | (集采)硫酸氢氯吡格雷片(波立维) 75 mg 口服 qd | | 2026-01-30 09:41 | |",
                "| 3 | 2026-01-25 21:19 | 瑞舒伐他汀钙片(可定) 10 mg 口服 qn | | 2026-01-30 09:41 | |",
                "| 4 | 2026-01-26 11:22 | 依折麦布片 10 mg 口服 qd | | 2026-01-30 09:41 | |",
            ]
        )

        updated = _apply_source_mode_case_hints(
            parsed_text,
            "case_a_0488476",
            deepcopy(patient_facts),
            source_mode="raw_doc",
        )

        self.assertEqual(updated["followup_plan"]["trigger_or_timing"], "出院后 16 天停氯吡格雷")
        self.assertEqual(updated["followup_plan"]["summary"], "非出血路径；出院后规范续药 16 天后停氯吡格雷，保留阿司匹林")
        self.assertIn("动态随访", updated["followup_plan"]["note"])
        self.assertEqual(updated["medication_timeline"][-1], {"ts": "2026-02-15", "op": "planned_stop", "drug": "氯吡格雷"})
        self.assertFalse(any(item.get("op") == "stop" and item.get("drug") == "氯吡格雷" for item in updated["medication_timeline"]))

    def test_raw_doc_cleanup_extracts_case_b_bleed_and_refusal(self):
        patient_facts = {
            "patient_id": "case_b_0447210",
            "demographics": {"discharge": "2024-12-02T08:17:00+08:00"},
            "medications": [],
            "medication_timeline": [],
            "document_profile": {},
            "followup_plan": {},
            "clinical_flags": {},
            "adverse_events": [],
            "labs": [],
            "diagnoses": [{"name": "左侧颈内动脉闭塞"}],
            "procedures": [],
        }
        parsed_text = "\n".join(
            [
                "患者为症状性颈内动脉闭塞。可行急诊脑血管造影，根据造影情况决定是否手术开通。",
                "患者今日夜间胃管内出现咖啡渣样物质，考虑消化道出血，停用阿司匹林、氯吡格雷等药物，化验胃液潜血阳性，禁饮食，给予艾司奥美拉唑泵入。",
                "签字时间：2024-12-01 20:48:00",
                "家属拒绝艾司奥美拉唑泵入治疗等，要求出院，同意其今日出院。",
                "签字时间：2024-12-02 08:00:00",
            ]
        )

        updated = _apply_source_mode_case_hints(
            parsed_text,
            "case_b_0447210",
            deepcopy(patient_facts),
            source_mode="raw_doc",
        )

        self.assertEqual(updated["followup_plan"]["note"], "family_refused_further_treatment")
        self.assertIn("要求出院", updated["followup_plan"]["summary"])
        self.assertEqual(updated["adverse_events"][0]["type"], "possible_gi_bleeding")
        self.assertEqual(updated["adverse_events"][0]["date"], "2024-12-01")
        self.assertIn("胃管内咖啡渣样物质", updated["adverse_events"][0]["signs"])
        self.assertEqual(updated["labs"][0]["name"], "潜血")
        self.assertEqual(updated["labs"][0]["result"], "阳性")
        self.assertEqual(updated["procedures"][0]["notes"], "急诊脑血管造影，以决定是否手术开通")

    @patch("scripts.run_phase1_model_fit_predictions.parse_non_pdf_document")
    @patch("scripts.run_phase1_model_fit_predictions._extract_case_doc_path")
    def test_extract_case_source_payload_raw_doc_uses_parser_metadata(self, mock_doc_path, mock_parse_document):
        doc_path = Path("/tmp/case-a.docx")
        mock_doc_path.return_value = ("case_a_0488476", doc_path)
        mock_parse_document.return_value = ParseResult(
            text="原始病历文本",
            pages=[{"page_no": 1, "text": "原始病历文本", "source": "docx_native"}],
            total_pages=1,
            ocr_pages=0,
            parse_status="success_docx_native",
            parse_sources=["docx_native"],
        )

        payload = _extract_case_source_payload("case_a", "raw_doc")

        self.assertEqual(payload["patient_id"], "case_a_0488476")
        self.assertEqual(payload["doc_path"], doc_path)
        self.assertEqual(payload["parsed_text"], "原始病历文本")
        self.assertEqual(payload["source_context_files"], [str(doc_path)])
        self.assertEqual(payload["parse_meta"]["parse_status"], "success_docx_native")
        self.assertEqual(payload["parse_meta"]["parse_sources"], ["docx_native"])

    @patch("scripts.run_phase1_model_fit_predictions.parse_non_pdf_document")
    def test_extract_raw_doc_case_text_preserves_line_structure(self, mock_parse_document):
        path = Path("/tmp/case-a.docx")
        mock_parse_document.return_value = ParseResult(
            text="第一行\n| 1 | 2026-01-25 21:19 | 阿司匹林 |\n第二行",
            pages=[{"page_no": 1, "text": "ignored"}],
            total_pages=1,
            ocr_pages=0,
            parse_status="success_docx_native",
            parse_sources=["docx_native"],
        )

        text, _, meta = _extract_raw_doc_case_text(path)

        self.assertIn("\n| 1 | 2026-01-25 21:19 | 阿司匹林 |", text)
        self.assertEqual(meta["parse_status"], "success_docx_native")

    @patch("scripts.run_phase1_model_fit_predictions._extract_case_doc_path")
    def test_pending_prediction_payload_keeps_pending_status(self, mock_doc_path):
        mock_doc_path.return_value = ("case_a_0488476", Path("/tmp/case-a.docx"))

        payload = _pending_prediction_payload(
            case_key="case_a",
            model="qwen3.5-27b",
            source_mode="raw_doc",
            error="ValueError: raw_doc_parse_empty",
        )

        self.assertEqual(payload["status"], "pending")
        self.assertEqual(payload["case_id"], "case_a")
        self.assertEqual(payload["runner_meta"]["source_mode"], "raw_doc")
        self.assertIn("raw_doc_parse_empty", payload["runner_meta"]["error"])

    def test_case_a_episodes_include_hospital_stay(self):
        patient_facts = _load_json(_CASE_A_GOLD)
        events = _derive_events(patient_facts)
        episodes = _derive_episodes(patient_facts, events)
        episode_ids = {item["episode_id"] for item in episodes}
        self.assertIn("hospital_stay_case_a", episode_ids)

    def test_case_a_derives_expected_events_and_verdicts(self):
        patient_facts = _load_json(_CASE_A_GOLD)
        events = _derive_events(patient_facts)
        event_types = {item["event_type"] for item in events}
        self.assertIn("severe_large_vessel_stenosis", event_types)
        self.assertNotIn("possible_gi_bleeding", event_types)

        episodes = _derive_episodes(patient_facts, events)
        episode_ids = {item["episode_id"] for item in episodes}
        self.assertIn("dual_antiplatelet_regimen", episode_ids)
        self.assertIn("high_intensity_statin_regimen", episode_ids)
        self.assertIn("statin_plus_ezetimibe_regimen", episode_ids)

        deterministic = _derive_deterministic_signals(patient_facts, {"events": events, "episodes": episodes})
        hybrid_majority = {
            "dapt_duration_plan_documented": "supported",
            "hemodynamic_or_revascularization_plan_documented": "supported",
        }
        verdicts = _derive_verdicts(patient_facts, deterministic, hybrid_majority)
        self.assertEqual(verdicts["STROKE-DAPT-01"], "pass")
        self.assertEqual(verdicts["STROKE-LVO-01"], "pass")
        self.assertEqual(verdicts["STROKE-GP-01"], "na")

    def test_case_b_derives_bleed_path_and_expected_verdicts(self):
        patient_facts = _load_json(_CASE_B_GOLD)
        events = _derive_events(patient_facts)
        event_types = {item["event_type"] for item in events}
        self.assertIn("large_vessel_occlusion", event_types)
        self.assertIn("possible_gi_bleeding", event_types)
        self.assertIn("antithrombotic_stop_after_bleed", event_types)
        self.assertIn("ppi_started_after_bleed", event_types)

        episodes = _derive_episodes(patient_facts, events)
        episode_ids = {item["episode_id"] for item in episodes}
        self.assertIn("dual_antiplatelet_regimen", episode_ids)
        self.assertIn("gp2b3a_exposure_regimen", episode_ids)
        self.assertIn("post_gi_bleed_management_window", episode_ids)

        deterministic = _derive_deterministic_signals(patient_facts, {"events": events, "episodes": episodes})
        hybrid_majority = {
            "gp2b3a_indication_supported": "supported",
            "gi_bleed_confirmed": "supported",
            "restart_plan_documented": "unsupported",
            "dapt_duration_plan_documented": "unsupported",
            "hemodynamic_or_revascularization_plan_documented": "supported",
        }
        verdicts = _derive_verdicts(patient_facts, deterministic, hybrid_majority)
        self.assertEqual(verdicts["STROKE-DAPT-01"], "needs_review")
        self.assertEqual(verdicts["STROKE-GP-01"], "pass")
        self.assertEqual(verdicts["STROKE-BLEED-01"], "pass")
        self.assertEqual(verdicts["STROKE-BLEED-02"], "issue")

    def test_hybrid_majority_map_prefers_majority_label(self):
        hybrid_majority = _hybrid_majority_map(
            [
                {"hybrid_signals": {"restart_plan_documented": {"label": "unsupported"}}},
                {"hybrid_signals": {"restart_plan_documented": {"label": "unsupported"}}},
                {"hybrid_signals": {"restart_plan_documented": {"label": "supported"}}},
            ]
        )
        self.assertEqual(hybrid_majority["restart_plan_documented"], "unsupported")
