from __future__ import annotations

import unittest

from app.services.chart_qc_0519_deterministic import resolve_chart_qc_0519_checkpoint


def _unit() -> dict:
    return {"unit_id": "chart_qc_0519_unit_test", "unit_name": "0519测试"}


def _checkpoint(checkpoint_id: str) -> dict:
    return {
        "id": checkpoint_id,
        "severity": "一般缺陷",
        "rule_id": f"chart_qc_0519_rule_{checkpoint_id.replace('.', '_')}",
        "check": f"0519规则 {checkpoint_id}",
    }


def _role_map() -> dict[str, list[str]]:
    return {
        "会诊记录": ["consultation_note"],
        "死亡记录": ["death_note"],
        "死亡病例讨论记录": ["death_discussion_note"],
        "病案首页": ["cover_sheet", "administrative_summary"],
        "入院记录": ["admission_record"],
        "出院记录": ["discharge_summary"],
        "首次病程记录": ["initial_progress_note"],
        "日常病程记录": ["daily_progress_note"],
        "医嘱单": ["orders"],
        "检查检验报告": ["diagnostic_report"],
        "体温单": ["nursing_temperature_sheet"],
        "手术记录": ["procedure_note"],
        "知情同意书": ["consent_form"],
        "手术安全核查表": ["surgical_safety_checklist"],
        "手术物品清点记录": ["surgical_count_sheet"],
        "麻醉记录": ["anesthesia_record"],
        "麻醉术前访视记录": ["anesthesia_preop_visit"],
        "麻醉术后访视记录": ["anesthesia_postop_visit"],
    }


class ChartQc0519DeterministicTests(unittest.TestCase):
    def test_document_completeness_reports_specific_missing_applicable_documents(self) -> None:
        sections = [
            {"index": 0, "section_type": "病案首页", "text": "病案首页 患者死亡"},
            {"index": 1, "section_type": "入院记录", "text": "入院记录"},
            {"index": 2, "section_type": "首次病程记录", "text": "首次病程记录"},
            {"index": 3, "section_type": "日常病程记录", "text": "日常病程记录"},
            {"index": 4, "section_type": "医嘱单", "text": "医嘱单 告病危"},
            {"index": 5, "section_type": "死亡记录", "text": "死亡记录 死亡时间：2024-09-18 06:30"},
        ]

        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("3.1.1"),
            section_files=sections,
            role_map=_role_map(),
            state={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "fail")
        self.assertEqual(result["source"], "deterministic_0519_document_completeness")
        self.assertIn("体温单", result["missing_required_inputs"])
        self.assertIn("病危（重）通知书", result["missing_required_inputs"])
        self.assertNotIn("出院记录", result["missing_required_inputs"])
        self.assertNotIn("手术同意书", "、".join(result["missing_required_inputs"]))
        self.assertIn("缺少：", result["reasoning"])
        self.assertIn("已找到：", result["reasoning"])
        self.assertNotIn("未找到可支持", result["reasoning"])

    def test_document_completeness_triggers_surgical_documents_only_for_surgery(self) -> None:
        sections = [
            {"index": 0, "section_type": "病案首页", "text": "病案首页"},
            {"index": 1, "section_type": "入院记录", "text": "入院记录"},
            {"index": 2, "section_type": "日常病程记录", "text": "日常病程记录"},
            {"index": 3, "section_type": "出院记录", "text": "出院记录"},
            {"index": 4, "section_type": "医嘱单", "text": "医嘱单"},
            {"index": 5, "section_type": "体温单", "text": "体温单"},
            {"index": 6, "section_type": "手术记录", "text": "手术记录：肛门病损切除术。麻醉方法：局部麻醉。"},
            {
                "index": 7,
                "section_type": "知情同意书",
                "text": (
                    "知情同意模板：非局部麻醉时需另行签署麻醉知情同意。"
                    "是否需要输血：□是 □否 ☑进一步诊治后再定。"
                    "可能使用血液制品(红细胞、血浆、血小板等)。"
                ),
            },
        ]

        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("3.1.1"),
            section_files=sections,
            role_map=_role_map(),
            state={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "fail")
        self.assertIn("手术同意书或操作同意书", result["missing_required_inputs"])
        self.assertIn("手术安全核查记录", result["missing_required_inputs"])
        self.assertIn("手术清点记录", result["missing_required_inputs"])
        self.assertNotIn("麻醉记录", result["missing_required_inputs"])
        self.assertNotIn("输血治疗知情同意书", result["missing_required_inputs"])

    def test_document_completeness_recognizes_operation_consent_wording(self) -> None:
        sections = [
            {"index": 0, "section_type": "病案首页", "text": "病案首页"},
            {"index": 1, "section_type": "入院记录", "text": "入院记录"},
            {"index": 2, "section_type": "日常病程记录", "text": "日常病程记录"},
            {"index": 3, "section_type": "出院记录", "text": "出院记录"},
            {"index": 4, "section_type": "医嘱单", "text": "医嘱单"},
            {"index": 5, "section_type": "体温单", "text": "体温单"},
            {"index": 6, "section_type": "手术记录", "text": "手术记录：肛门病损切除术。麻醉方法：局部麻醉。"},
            {"index": 7, "section_type": "手术安全核查表", "text": "手术安全核查表"},
            {"index": 8, "section_type": "手术物品清点记录", "text": "手术物品清点记录"},
            {
                "index": 9,
                "section_type": "知情同意书",
                "text": "知情同意书 医师已经告知患者将要进行的手术方式和操作方式，患者表示同意。",
            },
        ]

        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("3.1.1"),
            section_files=sections,
            role_map=_role_map(),
            state={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "pass")
        self.assertIn("手术同意书或操作同意书", result["reasoning"])

    def test_order_report_completeness_reports_missing_report_when_orders_have_tests(self) -> None:
        sections = [
            {"index": 1, "section_type": "医嘱单", "text": "长期医嘱\nJ凝血酶散 口服\n血常规\n肝肾功能\n胸部CT检查"},
            {"index": 2, "section_type": "入院记录", "text": "入院记录"},
        ]

        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("3.1.2"),
            section_files=sections,
            role_map=_role_map(),
            state={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "fail")
        self.assertEqual(result["source"], "deterministic_0519_order_report_completeness")
        self.assertEqual(result["missing_required_inputs"], ["检查检验报告单"])
        self.assertIn("医嘱中存在检查/检验相关项目", result["reasoning"])
        self.assertIn("血常规", result["reasoning"])
        self.assertNotIn("凝血酶散", result["reasoning"])
        self.assertNotIn("未找到可支持", result["reasoning"])

    def test_order_report_completeness_requests_review_for_item_matching_when_reports_exist(self) -> None:
        sections = [
            {"index": 1, "section_type": "医嘱单", "text": "临时医嘱\n心电图检查\n血气分析"},
            {"index": 2, "section_type": "检查检验报告", "text": "心电图检查报告单：窦性心律。"},
        ]

        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("3.1.2"),
            section_files=sections,
            role_map=_role_map(),
            state={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "insufficient_info")
        self.assertEqual(result["source"], "deterministic_0519_order_report_completeness")
        self.assertIn("uncertain:3.1.2", result["missing_required_inputs"][0])
        self.assertIn("逐项一一对应核对", result["reasoning"])
        self.assertNotIn("缺失内容：\n- 血气分析", result["reasoning"])

    def test_signature_checkpoint_is_review_needed_not_made_up_missing_signature(self) -> None:
        sections = [
            {"index": 1, "section_type": "入院记录", "text": "入院记录\n主诉：腹痛。"},
            {"index": 2, "section_type": "日常病程记录", "text": "日常病程记录\n继续治疗。"},
            {"index": 3, "section_type": "会诊记录", "text": "会诊记录\n建议对症处理。"},
            {"index": 4, "section_type": "知情同意书", "text": "知情同意书\n患者已了解风险。"},
        ]

        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("3.1.4"),
            section_files=sections,
            role_map=_role_map(),
            state={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "insufficient_info")
        self.assertEqual(result["source"], "deterministic_0519_signature_review_needed")
        self.assertIn("uncertain:3.1.4", result["missing_required_inputs"][0])
        self.assertIn("医师签字：", result["reasoning"])
        self.assertIn("患方签字：入院记录、知情同意书", result["reasoning"])
        self.assertNotIn("缺少必需病历内容", result["reasoning"])

    def test_consultation_timing_pairs_split_application_and_opinion_sections(self) -> None:
        sections = [
            {
                "index": 3,
                "section_type": "会诊记录",
                "text": "急会诊申请单\n会诊类型：急会诊\n申请时间：2024-09-10 16:56\n申请科室：肿瘤科",
            },
            {
                "index": 4,
                "section_type": "会诊记录",
                "text": "急会诊意见\n到达时间：17:00\n处理意见：继续对症治疗。",
            },
            {
                "index": 5,
                "section_type": "会诊记录",
                "text": "急会诊申请单\n会诊类型：急会诊\n申请时间：2024-09-17 14:47\n到达时间：14:50",
            },
        ]

        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("1.10.2"),
            section_files=sections,
            role_map=_role_map(),
            state={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "pass")
        self.assertIn("4 分钟", result["reasoning"])
        self.assertIn("3 分钟", result["reasoning"])
        self.assertEqual(result["source"], "deterministic_0519_consultation_timing")

    def test_consultation_timing_handles_cross_midnight_time_only_arrival(self) -> None:
        sections = [
            {
                "index": 3,
                "section_type": "会诊记录",
                "text": "急会诊申请单\n会诊类型：急会诊\n申请时间：2024-09-10 23:55\n申请科室：肿瘤科",
            },
            {
                "index": 4,
                "section_type": "会诊记录",
                "text": "急会诊意见\n到达时间：00:03\n处理意见：继续对症治疗。",
            },
        ]

        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("1.10.2"),
            section_files=sections,
            role_map=_role_map(),
            state={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "pass")
        self.assertIn("8 分钟", result["reasoning"])
        self.assertIn("2024-09-11 00:03", result["reasoning"])

    def test_consultation_timing_does_not_pair_mismatched_departments(self) -> None:
        sections = [
            {
                "index": 3,
                "section_type": "会诊记录",
                "text": "急会诊申请单\n会诊类型：急会诊\n邀请会诊科室：肛肠科\n申请时间：2024-09-10 16:56",
            },
            {
                "index": 4,
                "section_type": "会诊记录",
                "text": "急会诊意见\n会诊科室：心内科\n到达时间：17:00\n处理意见：继续对症治疗。",
            },
        ]

        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("1.10.2"),
            section_files=sections,
            role_map=_role_map(),
            state={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "insufficient_info")
        self.assertEqual(result["source"], "deterministic_0519_extraction_gap")
        self.assertIn("第1次急会诊缺到达/会诊时间", result["reasoning"])

    def test_death_discussion_same_day_passes(self) -> None:
        sections = [
            {"index": 1, "section_type": "死亡记录", "text": "死亡记录\n死亡时间：2024-09-18 06:30。"},
            {
                "index": 2,
                "section_type": "死亡病例讨论记录",
                "text": "死亡病例讨论记录\n讨论时间：2024-09-18 09:00\n讨论结论：肺恶性肿瘤晚期。",
            },
        ]

        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("2.6.1"),
            section_files=sections,
            role_map=_role_map(),
            state={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "pass")
        self.assertIn("间隔 0.10 天", result["reasoning"])

    def test_cover_sheet_fields_can_use_first_page_text(self) -> None:
        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("3.3.1"),
            section_files=[{"index": 0, "section_type": "病案首页", "text": "病案首页\n姓名：患者"}],
            role_map=_role_map(),
            state={
                "parsed_pages": [
                    {
                        "page_no": 1,
                        "text": (
                            "住院病案首页\n"
                            "入院 2024-09-05 16:21 出院 2024-09-18 06:30 实际住院 13 天\n"
                            "主要诊断：肺恶性肿瘤"
                        ),
                    }
                ]
            },
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "pass")
        self.assertIn("入院时间 2024-09-05 16:21", result["reasoning"])
        self.assertIn("实际住院 13 天", result["reasoning"])

    def test_cover_sheet_fields_do_not_cross_source_to_pass_when_cover_ocr_misses_top_area(self) -> None:
        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("3.3.1"),
            section_files=[
                {
                    "index": 0,
                    "section_type": "病案首页",
                    "text": "住院病案首页\n<table><tr><td>主要诊断:肺恶性肿瘤</td></tr></table>",
                },
                {
                    "index": 1,
                    "section_type": "入院记录",
                    "text": "入院记录\n职业：其他入院时间：2024-09-05 16:21记录时间：2024-09-05 16:31",
                },
                {
                    "index": 2,
                    "section_type": "死亡记录",
                    "text": "死亡记录\n死亡时间：2024-09-18 06:30 住院天数：13 入院情况：患者老年女性。",
                },
            ],
            role_map=_role_map(),
            state={"parsed_pages": [{"page_no": 1, "text": "住院病案首页\n主要诊断:肺恶性肿瘤"}]},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "insufficient_info")
        self.assertEqual(result["source"], "deterministic_0519_extraction_gap")
        self.assertIn("入院时间、出院时间、实际住院天数", result["reasoning"])
        self.assertIn("extraction_gap:3.3.1", result["missing_required_inputs"][0])
        self.assertNotIn("<td>", result["reasoning"])

    def test_progress_similarity_only_fails_at_threshold(self) -> None:
        similar_text = "日常病程记录：患者一般情况尚可，继续当前治疗，观察病情变化，注意复查血常规及肝肾功能。"
        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("3.2.2"),
            section_files=[
                {"index": 1, "section_type": "日常病程记录", "text": similar_text},
                {"index": 2, "section_type": "日常病程记录", "text": similar_text},
            ],
            role_map=_role_map(),
            state={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "fail")
        self.assertIn("最高相似度 1.000", result["reasoning"])

        different = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("3.2.2"),
            section_files=[
                {"index": 1, "section_type": "日常病程记录", "text": similar_text},
                {"index": 2, "section_type": "日常病程记录", "text": "首次病程记录：患者诊断明确，已完善胸部CT，治疗上给予止痛、营养支持及抗感染。"},
            ],
            role_map=_role_map(),
            state={},
        )

        self.assertIsNotNone(different)
        self.assertEqual(different["result"], "pass")

    def test_progress_similarity_ignores_repeated_patient_header_template(self) -> None:
        header = (
            "患者姓名：张三\n"
            "科室：ICU\n"
            "床号：009 住院号：1007313901\n"
            "性别：女 年龄：84岁\n"
        )
        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("3.2.2"),
            section_files=[
                {
                    "index": 1,
                    "section_type": "日常病程记录",
                    "text": (
                        header
                        + "2024-09-06 09:00 日常病程记录\n"
                        "患者今日腹痛较前减轻，精神状态改善，可少量进食流质饮食，"
                        "继续观察腹部体征、饮食恢复情况及生命体征变化。"
                    ),
                },
                {
                    "index": 2,
                    "section_type": "日常病程记录",
                    "text": (
                        header
                        + "2024-09-07 09:00 日常病程记录\n"
                        "患者夜间呼吸困难较前加重，给予持续吸氧并复查血气分析，"
                        "同时评估感染指标、循环状态及后续治疗反应。"
                    ),
                },
            ],
            role_map=_role_map(),
            state={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "pass")
        self.assertIn("最高相似度", result["reasoning"])

    def test_missing_extracted_time_is_extraction_gap_not_record_defect(self) -> None:
        result = resolve_chart_qc_0519_checkpoint(
            unit=_unit(),
            checkpoint=_checkpoint("2.6.1"),
            section_files=[
                {"index": 1, "section_type": "死亡记录", "text": "死亡记录\n死亡时间：2024-09-18 06:30。"},
                {"index": 2, "section_type": "死亡病例讨论记录", "text": "死亡病例讨论记录\n讨论结论：已完成讨论。"},
            ],
            role_map=_role_map(),
            state={},
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["result"], "insufficient_info")
        self.assertEqual(result["source"], "deterministic_0519_extraction_gap")
        self.assertIn("extraction_gap:2.6.1", result["missing_required_inputs"][0])
        self.assertIn("系统抽取缺口", result["reasoning"])


if __name__ == "__main__":
    unittest.main()
