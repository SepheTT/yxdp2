from __future__ import annotations

import importlib.util
import re
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.document_section_service import (  # noqa: E402
    build_section_batches,
    compose_paged_text,
    load_section_preset,
    normalize_section_schema,
    scan_all_section_titles,
    scan_document_sections,
    split_document_sections,
)


_REPO_ROOT = Path(__file__).resolve().parents[3]
_LEGACY_SCAN_PATH = _REPO_ROOT / "storage/skill-templates/bingli-zhikong-new/scripts/scan_structure.py"
_FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "document_sections"


def _load_legacy_scan_module():
    spec = importlib.util.spec_from_file_location("legacy_scan_structure", _LEGACY_SCAN_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def _read_fixture(name: str) -> str:
    return (_FIXTURE_DIR / name).read_text(encoding="utf-8")


def _legacy_batches(sections: list[dict[str, Any]], checklists: dict[str, Any]) -> list[dict[str, Any]]:
    max_sections_per_batch = 8
    category_pinyin = {
        "病案首页": "binganshouye",
        "入院记录": "ruyuanjilu",
        "首次病程记录": "shoucibingcheng",
        "日常病程记录": "richangbingcheng",
        "上级医师查房记录": "shangjichafang",
        "出院记录": "chuyuanjilu",
        "知情同意书": "zhiqingtongyi",
        "检查检验报告": "jianchabaogao",
    }

    category_groups: dict[str, list[dict[str, Any]]] = {}
    for idx, section in enumerate(sections):
        category = section.get("checklist_category")
        if not category or not section.get("checklist"):
            continue
        category_groups.setdefault(category, []).append(
            {
                "section_index": idx,
                "instance_name": section["instance_name"],
                "pages": section["pages"],
                "char_count": section["char_count"],
                "text": section["text"],
            }
        )

    batches: list[dict[str, Any]] = []
    for category, items in category_groups.items():
        category_key = category_pinyin.get(category, category)
        total_chunks = (len(items) + max_sections_per_batch - 1) // max_sections_per_batch
        for chunk_start in range(0, len(items), max_sections_per_batch):
            chunk = items[chunk_start:chunk_start + max_sections_per_batch]
            if total_chunks == 1:
                batch_file = f"batch_{category_key}.json"
            else:
                batch_file = f"batch_{category_key}_{chunk_start // max_sections_per_batch + 1}.json"
            batches.append(
                {
                    "batch_file": batch_file,
                    "checklist_category": category,
                    "section_count": len(chunk),
                    "total_chars": sum(item["char_count"] for item in chunk),
                    "checklist_items": len(checklists.get(category, {}).get("items", [])),
                    "sections": chunk,
                }
            )
    return batches


def _sanitize_sections(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "section_type": item.get("section_type"),
            "checklist_category": item.get("checklist_category"),
            "instance_name": item.get("instance_name"),
            "pages": item.get("pages"),
            "char_count": item.get("char_count"),
            "text": item.get("text"),
            "evidence": item.get("evidence"),
            "checklist_instance": (item.get("checklist") or {}).get("section_instance"),
            "checklist_items": len((item.get("checklist") or {}).get("items", [])),
        }
        for item in sections
    ]


def _sanitize_batches(batches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "batch_file": item.get("batch_file"),
            "checklist_category": item.get("checklist_category"),
            "section_count": item.get("section_count"),
            "total_chars": item.get("total_chars"),
            "checklist_items": item.get("checklist_items"),
            "section_indexes": [sec.get("section_index") for sec in item.get("sections") or []],
        }
        for item in batches
    ]


def _normalize_whitespace(value: str) -> str:
    normalized = "\n".join(line.rstrip() for line in str(value or "").strip().splitlines())
    return re.sub(r"\n{2,}", "\n\n", normalized)


def _split_fixture_pages(text: str) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    current_page_no: int | None = None
    current_lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("<<<PAGE ") and line.endswith(">>>"):
            if current_page_no is not None:
                pages.append({"page_no": current_page_no, "text": "\n".join(current_lines).strip()})
            current_page_no = int(line.removeprefix("<<<PAGE ").removesuffix(">>>"))
            current_lines = []
            continue
        current_lines.append(raw_line)
    if current_page_no is not None:
        pages.append({"page_no": current_page_no, "text": "\n".join(current_lines).strip()})
    return pages


def _title_form_0603_test_schema() -> dict[str, Any]:
    return normalize_section_schema(
        {
            "schema_id": "chart_qc_0603_inpatient_cn_v1",
            "schema_name": "0603 title form test schema",
            "dedupe_window_chars": 50,
            "short_section_merge_threshold_chars": 0,
            "boundary_strategy": {
                "enabled": True,
                "enable_generic_progress_continuation": True,
                "mode": "title_form_v1",
                "head_region_chars": 700,
                "title_form_guard_section_types": [
                    "病案首页",
                    "入院记录",
                    "首次病程记录",
                    "日常病程记录",
                    "上级医师查房记录",
                    "出院记录",
                    "授权委托书",
                    "知情同意书",
                ],
            },
            "sections": [
                {
                    "section_type": "病案首页",
                    "checklist_category": "病案首页",
                    "semantic_roles": ["cover_sheet"],
                    "keywords": ["病案首页", "住院病案首页"],
                    "is_required": True,
                    "is_multi_instance": False,
                },
                {
                    "section_type": "入院记录",
                    "checklist_category": "入院记录",
                    "semantic_roles": ["admission_record"],
                    "keywords": ["入院记录"],
                    "is_required": True,
                    "is_multi_instance": False,
                },
                {
                    "section_type": "首次病程记录",
                    "checklist_category": "首次病程记录",
                    "semantic_roles": ["initial_progress_note"],
                    "keywords": ["首次病程记录", "首次病程"],
                    "is_required": True,
                    "is_multi_instance": False,
                },
                {
                    "section_type": "日常病程记录",
                    "checklist_category": "日常病程记录",
                    "semantic_roles": ["daily_progress_note"],
                    "keywords": ["日常病程记录", "病程记录"],
                    "is_required": True,
                    "is_multi_instance": True,
                },
                {
                    "section_type": "上级医师查房记录",
                    "checklist_category": "上级医师查房记录",
                    "semantic_roles": ["attending_round_note"],
                    "keywords": ["主任医师查房", "副主任医师查房", "主治医师查房", "上级医师查房"],
                    "is_required": True,
                    "is_multi_instance": True,
                },
                {
                    "section_type": "出院记录",
                    "checklist_category": "出院记录",
                    "semantic_roles": ["discharge_summary"],
                    "keywords": ["出院记录"],
                    "is_required": True,
                    "is_multi_instance": False,
                },
                {
                    "section_type": "授权委托书",
                    "checklist_category": "授权委托书",
                    "semantic_roles": ["authorization_form"],
                    "keywords": ["授权委托书"],
                    "is_required": False,
                    "is_multi_instance": True,
                },
                {
                    "section_type": "知情同意书",
                    "checklist_category": "知情同意书",
                    "semantic_roles": ["consent_form"],
                    "keywords": ["知情同意书"],
                    "is_required": False,
                    "is_multi_instance": True,
                },
            ],
        }
    )


class DocumentSectionServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.legacy = _load_legacy_scan_module()
        cls.checklists = cls.legacy.load_checklists(str(_LEGACY_SCAN_PATH.parent / "checklists"))
        cls.schema = load_section_preset("inpatient_cn_base_v1")

    def test_load_section_preset_contains_expected_defaults(self) -> None:
        self.assertEqual(self.schema["schema_id"], "inpatient_cn_base_v1")
        self.assertEqual(self.schema["dedupe_window_chars"], 50)
        self.assertEqual(self.schema["short_section_merge_threshold_chars"], 200)
        self.assertEqual(self.schema["max_sections_per_batch"], 8)
        self.assertTrue(any(item["section_type"] == "病案首页" for item in self.schema["sections"]))

    def test_sample_record_a_matches_legacy_core_outputs(self) -> None:
        text = _read_fixture("sample_inpatient_record_a.txt")
        legacy_page_map = self.legacy.build_page_map(text)
        legacy_titles = self.legacy.scan_all_titles(text)
        legacy_sections = self.legacy.attach_checklists(
            self.legacy.split_sections(text, legacy_titles, legacy_page_map),
            self.checklists,
        )
        legacy_missing = self.legacy.find_not_identified(legacy_sections)
        legacy_batches = _legacy_batches(legacy_sections, self.checklists)

        result = scan_document_sections(
            parsed_text=text,
            section_schema=self.schema,
            checklists_by_category=self.checklists,
        )

        result_sections = _sanitize_sections(result["sections"])
        legacy_sanitized = _sanitize_sections(legacy_sections)
        self.assertEqual(
            [(item["section_type"], item["pages"]) for item in result_sections],
            [(item["section_type"], item["pages"]) for item in legacy_sanitized],
        )
        self.assertLessEqual(
            abs(sum(item["char_count"] for item in result_sections) - sum(item["char_count"] for item in legacy_sanitized)),
            5,
        )
        self.assertEqual(result["not_identified_in_file"], legacy_missing)
        result_batches = _sanitize_batches(result["batches"])
        legacy_batch_summary = _sanitize_batches(legacy_batches)
        self.assertEqual(
            [{key: value for key, value in item.items() if key != "total_chars"} for item in result_batches],
            [{key: value for key, value in item.items() if key != "total_chars"} for item in legacy_batch_summary],
        )
        self.assertLessEqual(
            abs(sum(item["total_chars"] for item in result_batches) - sum(item["total_chars"] for item in legacy_batch_summary)),
            5,
        )

    def test_sample_record_b_matches_legacy_core_outputs(self) -> None:
        text = _read_fixture("sample_inpatient_record_b.txt")
        legacy_page_map = self.legacy.build_page_map(text)
        legacy_titles = self.legacy.scan_all_titles(text)
        legacy_sections = self.legacy.attach_checklists(
            self.legacy.split_sections(text, legacy_titles, legacy_page_map),
            self.checklists,
        )
        legacy_missing = self.legacy.find_not_identified(legacy_sections)
        legacy_batches = _legacy_batches(legacy_sections, self.checklists)

        result = scan_document_sections(
            parsed_text=text,
            section_schema=self.schema,
            checklists_by_category=self.checklists,
        )

        result_sections = _sanitize_sections(result["sections"])
        legacy_sanitized = _sanitize_sections(legacy_sections)
        self.assertEqual(
            [(item["section_type"], item["pages"]) for item in result_sections],
            [(item["section_type"], item["pages"]) for item in legacy_sanitized],
        )
        self.assertLessEqual(
            abs(sum(item["char_count"] for item in result_sections) - sum(item["char_count"] for item in legacy_sanitized)),
            5,
        )
        self.assertEqual(result["not_identified_in_file"], legacy_missing)
        result_batches = _sanitize_batches(result["batches"])
        legacy_batch_summary = _sanitize_batches(legacy_batches)
        self.assertEqual(
            [{key: value for key, value in item.items() if key != "total_chars"} for item in result_batches],
            [{key: value for key, value in item.items() if key != "total_chars"} for item in legacy_batch_summary],
        )
        self.assertLessEqual(
            abs(sum(item["total_chars"] for item in result_batches) - sum(item["total_chars"] for item in legacy_batch_summary)),
            5,
        )

    def test_compose_paged_text_supports_parsed_pages_input(self) -> None:
        text = _read_fixture("sample_inpatient_record_a.txt")
        pages = _split_fixture_pages(text)
        direct = scan_document_sections(
            parsed_text=text,
            section_schema=self.schema,
            checklists_by_category=self.checklists,
        )
        via_pages = scan_document_sections(
            parsed_text="",
            parsed_pages=pages,
            section_schema=self.schema,
            checklists_by_category=self.checklists,
        )
        self.assertEqual(
            [
                (item["section_type"], item["pages"], _normalize_whitespace(item["text"]))
                for item in via_pages["sections"]
            ],
            [
                (item["section_type"], item["pages"], _normalize_whitespace(item["text"]))
                for item in direct["sections"]
            ],
        )
        self.assertEqual(via_pages["total_pages"], direct["total_pages"])

    def test_0603_title_form_blocks_admission_body_mention_and_keeps_multiline_title_start(self) -> None:
        schema = _title_form_0603_test_schema()
        text = (
            "<<<PAGE 1>>>\n"
            "山东省住院病案首页\n"
            "出院医嘱：注意休息与饮食，注意预防感冒，不适随诊。\n"
            "<<<PAGE 2>>>\n"
            "现病史：第1次入院记录患者因发热入院，既往诊疗记录详见病案。\n"
            "<div align=\"center\">\n"
            "# 第6次\n"
            "入院记录\n"
            "</div>\n"
            "主诉：咳嗽、发热3天。\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["病案首页", "入院记录"],
        )
        admission = result["sections"][1]
        self.assertTrue(admission["text"].startswith("<div align=\"center\">\n# 第6次\n入院记录"))
        self.assertIn("现病史：第1次入院记录", result["sections"][0]["text"])
        self.assertIn("主诉：咳嗽", admission["text"])

    def test_0603_head_region_reclassifies_generic_progress_to_initial_progress(self) -> None:
        schema = _title_form_0603_test_schema()
        text = (
            "<<<PAGE 1>>>\n"
            "病程记录\n"
            "# 首次病程记录\n"
            "病例特点：患者入院后完善相关检查。\n"
            "鉴别诊断：病理诊断明确，无需鉴别。\n"
            "<<<PAGE 2>>>\n"
            "日常病程记录\n"
            "患者一般情况可，继续观察。\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["首次病程记录", "日常病程记录"],
        )
        self.assertIn("鉴别诊断", result["sections"][0]["text"])

    def test_0603_generic_progress_template_before_specific_title_is_dropped(self) -> None:
        schema = _title_form_0603_test_schema()
        text = (
            "<<<PAGE 1>>>\n"
            "山东省住院病案首页\n"
            "患者基本信息。\n"
            "<<<PAGE 2>>>\n"
            "<div align=\"center\">\n"
            "# 阳谷县人民医院\n"
            "</div>\n"
            "<div align=\"center\">\n"
            "# 病程记录\n"
            "</div>\n"
            "2024-02-23 11:15\n"
            "病历号：574118\n"
            "首次病程记录\n"
            "病例特点：患者入院后完善相关检查。\n"
            "鉴别诊断：病理诊断明确，无需鉴别。\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["病案首页", "首次病程记录"],
        )
        self.assertTrue(result["sections"][1]["text"].startswith("首次病程记录"))
        self.assertIn("鉴别诊断", result["sections"][1]["text"])

    def test_0603_authorization_form_is_independent_section(self) -> None:
        schema = _title_form_0603_test_schema()
        text = (
            "<<<PAGE 1>>>\n"
            "会诊记录\n"
            "请肿瘤科会诊协助诊疗。\n"
            "<<<PAGE 2>>>\n"
            "# 授权委托书\n"
            "委托人授权家属代为签署相关知情同意书。\n"
            "<<<PAGE 3>>>\n"
            "# 知情同意书\n"
            "患者家属已阅读并签署。\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["授权委托书", "知情同意书"],
        )
        self.assertIn("委托人授权", result["sections"][0]["text"])

    def test_0603_generic_progress_template_header_continues_attending_round(self) -> None:
        schema = _title_form_0603_test_schema()
        round_text = "王彦文副主任医师查房后分析病情，考虑感染及心功能不全，调整抗感染及利尿治疗。"
        continuation_text = "结合尿培养及BNP结果，继续口服抗感染治疗，加用螺内酯并密切观察尿量及电解质变化。"
        discharge_text = "患者好转出院，出院医嘱完整，已交代复诊、用药、饮食和症状加重时及时就诊。" * 3
        text = (
            "<<<PAGE 7>>>\n"
            "# 主治医师查房记录\n"
            f"2026-05-02 10:00 {round_text}\n"
            "诊疗计划：完善尿培养药敏，复查电解质。\n"
            "<<<PAGE 8>>>\n"
            "</div>\n"
            "<div align=\"center\">\n"
            "# 病程记录\n"
            "</div>\n"
            "## 姓名：张三\n"
            "病历号：574118\n"
            "床号：12床\n"
            "科室：肿瘤科\n"
            f"{continuation_text}\n"
            "医师签名：李四。\n"
            "<<<PAGE 9>>>\n"
            "# 出院记录\n"
            f"{discharge_text}\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["上级医师查房记录", "出院记录"],
        )
        attending = result["sections"][0]
        self.assertIn(8, attending["pages"])
        self.assertIn(round_text, attending["text"])
        self.assertIn(continuation_text, attending["text"])
        self.assertNotIn("# 出院记录", attending["text"])

    def test_0603_generic_progress_template_header_allows_hospital_page_header(self) -> None:
        schema = _title_form_0603_test_schema()
        initial_text = "首次病程记录：患者入院后完善相关检查，拟进一步治疗。"
        continuation_text = "垂直切缘未见肿瘤；脉管内未见癌栓。鉴别诊断：病理诊断明确，无需鉴别。"
        text = (
            "<<<PAGE 8>>>\n"
            "# 首次病程记录\n"
            f"{initial_text}\n"
            "<<<PAGE 9>>>\n"
            "<div align=\"center\">\n"
            "# 阳谷县人民医院\n"
            "</div>\n"
            "<div align=\"center\">\n"
            "# 病程记录\n"
            "</div>\n"
            "## 姓名：\n"
            "病历号：574118\n"
            f"{continuation_text}\n"
            "<<<PAGE 10>>>\n"
            "2024-02-23 20:36\n"
            "日常病程记录\n"
            "患者夜间诉喘憋，予平喘对症治疗。\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["首次病程记录", "日常病程记录"],
        )
        initial = result["sections"][0]
        self.assertIn(9, initial["pages"])
        self.assertIn(initial_text, initial["text"])
        self.assertIn(continuation_text, initial["text"])

    def test_0603_generic_progress_template_header_starts_new_dated_progress_note(self) -> None:
        schema = _title_form_0603_test_schema()
        round_text = "上级医师查房后提出继续观察、动态复查检验并调整治疗计划。" * 3
        daily_text = "患者精神可，继续当前治疗，记录症状变化、查体情况、辅助检查结果和医嘱调整理由。" * 3
        discharge_text = "患者好转出院，出院医嘱完整，已交代复诊、用药、饮食和症状加重时及时就诊。" * 3
        text = (
            "<<<PAGE 7>>>\n"
            "# 主治医师查房记录\n"
            f"2026-05-02 10:00 {round_text}\n"
            "<<<PAGE 8>>>\n"
            "# 病程记录\n"
            "姓名：张三\n"
            "病历号：574118\n"
            "床号：12床\n"
            "科室：肿瘤科\n"
            f"2026-05-03 09:00 日常病程记录：{daily_text}\n"
            "<<<PAGE 9>>>\n"
            "# 出院记录\n"
            f"{discharge_text}\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["上级医师查房记录", "日常病程记录", "出院记录"],
        )
        daily = result["sections"][1]
        self.assertIn(8, daily["pages"])
        self.assertIn("2026-05-03 09:00", daily["text"])
        self.assertNotIn("# 出院记录", daily["text"])

    def test_0603_generic_progress_template_continuation_is_schema_gated(self) -> None:
        schema = _title_form_0603_test_schema()
        schema["boundary_strategy"]["enable_generic_progress_continuation"] = False
        text = (
            "<<<PAGE 7>>>\n"
            "# 主治医师查房记录\n"
            "2026-05-02 10:00 上级医师查房并提出诊疗计划。\n"
            "<<<PAGE 8>>>\n"
            "# 病程记录\n"
            "姓名：张三\n"
            "病历号：574118\n"
            "床号：12床\n"
            "科室：肿瘤科\n"
            "继续观察尿量及电解质变化。\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["上级医师查房记录", "日常病程记录"],
        )

    def test_generic_progress_page_header_does_not_split_attending_round_continuation(self) -> None:
        schema = load_section_preset("shandong_inpatient_cn_v1")
        schema["short_section_merge_threshold_chars"] = -1
        plan_text = "继续抗心衰治疗，复查电解质，调整利尿剂剂量，记录诊疗计划和随访安排。" * 4
        discharge_text = "患者好转出院，出院医嘱完整，已交代复诊、用药、饮食和症状加重时及时就诊。" * 4
        text = (
            "<<<PAGE 7>>>\n"
            "上级医师查房记录\n"
            "2026-05-02 10:00 主治医师查房。患者心功能不全，完善B型钠尿肽前体（PRO-\n"
            "<<<PAGE 8>>>\n"
            "# 病程记录\n"
            f"BNP)测定，{plan_text}诊疗计划：复查电解质，调整利尿剂剂量。\n"
            "医师签名：张三。\n"
            "<<<PAGE 9>>>\n"
            "出院记录\n"
            f"{discharge_text}\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["上级医师查房记录", "出院记录"],
        )
        attending = result["sections"][0]
        self.assertIn(7, attending["pages"])
        self.assertIn(8, attending["pages"])
        self.assertIn("PRO-", attending["text"])
        self.assertIn("BNP)测定", attending["text"])
        self.assertIn("诊疗计划", attending["text"])

    def test_generic_progress_page_header_still_starts_new_dated_progress_note(self) -> None:
        schema = load_section_preset("shandong_inpatient_cn_v1")
        schema["short_section_merge_threshold_chars"] = -1
        round_text = "上级医师已完成病情分析，提出继续观察、动态复查检验并调整治疗计划。" * 4
        daily_text = "患者精神可，继续当前治疗，记录症状变化、查体情况、辅助检查结果和医嘱调整理由。" * 4
        discharge_text = "患者好转出院，出院医嘱完整，已交代复诊、用药、饮食和症状加重时及时就诊。" * 4
        text = (
            "<<<PAGE 7>>>\n"
            "上级医师查房记录\n"
            f"2026-05-02 10:00 主治医师查房。诊疗计划：继续观察。{round_text}\n"
            "医师签名：张三。\n"
            "<<<PAGE 8>>>\n"
            "# 病程记录\n"
            f"2026-05-03 09:00 日常病程记录：{daily_text}\n"
            "<<<PAGE 9>>>\n"
            "出院记录\n"
            f"{discharge_text}\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["上级医师查房记录", "日常病程记录", "出院记录"],
        )
        daily = result["sections"][1]
        self.assertIn(8, daily["pages"])
        self.assertIn("2026-05-03 09:00", daily["text"])

    def test_invasive_procedure_keyword_inside_admission_history_does_not_split(self) -> None:
        schema = load_section_preset("shandong_inpatient_cn_v1")
        schema["short_section_merge_threshold_chars"] = -1
        text = (
            "<<<PAGE 1>>>\n"
            "入院记录\n"
            "主诉：胸闷气短1月。\n"
            "现病史：患者近一月反复胸闷气短，活动后明显加重，夜间平卧困难，为进一步诊治入院。"
            "患者外院曾行胸腔穿刺，引流后症状缓解，后续仍需评估胸水性质及肿瘤相关情况。\n"
            "既往史：否认高血压、糖尿病史。\n"
            "个人史：无特殊。\n"
            "家族史：无类似病史。\n"
            "体格检查：T 36.3℃ P 100次/分 R 21次/分 BP 118/77mmHg。\n"
            "辅助资料：外院资料提示胸水较前增多。\n"
            "<<<PAGE 2>>>\n"
            "日常病程记录\n"
            "患者一般情况尚可，继续当前治疗。\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["入院记录", "日常病程记录"],
        )
        admission_text = result["sections"][0]["text"]
        self.assertIn("胸腔穿刺", admission_text)
        self.assertIn("体格检查", admission_text)

    def test_invasive_procedure_short_title_line_still_splits(self) -> None:
        schema = load_section_preset("shandong_inpatient_cn_v1")
        schema["short_section_merge_threshold_chars"] = -1
        text = (
            "<<<PAGE 1>>>\n"
            "入院记录\n"
            "现病史：患者入院后完善检查，结合胸部影像、检验结果和症状变化，拟进一步明确胸腔积液原因。"
            "既往史、个人史、家族史、体格检查均已记录。\n"
            "<<<PAGE 2>>>\n"
            "胸腔穿刺记录\n"
            "操作过程：常规消毒铺巾，局麻后行胸腔穿刺。\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["入院记录", "有创诊疗操作记录"],
        )

    def test_diagnostic_report_keyword_inside_admission_history_does_not_split(self) -> None:
        schema = load_section_preset("shandong_inpatient_cn_v1")
        schema["short_section_merge_threshold_chars"] = -1
        text = (
            "<<<PAGE 1>>>\n"
            "入院记录\n"
            "主诉：肺癌诊疗史8年余。\n"
            "现病史：患者复查胸部CT示肺部病灶较前增大，外院病理报告提示肺腺癌，"
            "后续完善基因检测并继续抗肿瘤治疗。\n"
            "既往史：高血压病史10余年。\n"
            "体格检查：T 36.3℃ P 100次/分 R 21次/分 BP 118/77mmHg。\n"
            "<<<PAGE 2>>>\n"
            "首次病程记录\n"
            "病例特点：老年女性，入院后继续完善检查。\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["入院记录", "首次病程记录"],
        )
        self.assertIn("胸部CT", result["sections"][0]["text"])
        self.assertIn("病理报告", result["sections"][0]["text"])

    def test_diagnostic_report_short_title_line_still_splits(self) -> None:
        schema = load_section_preset("shandong_inpatient_cn_v1")
        schema["short_section_merge_threshold_chars"] = -1
        text = (
            "<<<PAGE 1>>>\n"
            "入院记录\n"
            "现病史：患者入院后需复核既往检查结果，并结合症状、体征、既往史、个人史、"
            "家族史、体格检查和辅助检查形成完整诊疗判断。\n"
            "<<<PAGE 2>>>\n"
            "检查报告\n"
            "胸部CT：双肺多发结节，建议结合临床。\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["入院记录", "检查检验报告"],
        )

    def test_diagnostic_report_bare_ct_title_line_still_splits(self) -> None:
        schema = load_section_preset("shandong_inpatient_cn_v1")
        schema["short_section_merge_threshold_chars"] = -1
        text = (
            "<<<PAGE 1>>>\n"
            "入院记录\n"
            "现病史：患者入院后需复核既往检查结果，并结合症状、体征、既往史、个人史、"
            "家族史、体格检查和辅助检查形成完整诊疗判断。入院后继续完善血常规、肝肾功能、"
            "凝血功能及胸部影像学检查，以评估病情进展和后续治疗方案。\n"
            "<<<PAGE 2>>>\n"
            "CT报告\n"
            "胸部CT：双肺多发结节，建议结合临床。\n"
        )

        result = scan_document_sections(parsed_text=text, section_schema=schema)

        self.assertEqual(
            [section["section_type"] for section in result["sections"]],
            ["入院记录", "检查检验报告"],
        )

    def test_dedupe_window_matches_legacy_title_scan_except_strict_report_body_mentions(self) -> None:
        text = _read_fixture("sample_inpatient_record_b.txt")
        legacy_titles = self.legacy.scan_all_titles(text)
        titles = scan_all_section_titles(text, section_schema=self.schema)
        legacy_core = [
            (item["section_type"], item["char_pos"])
            for item in legacy_titles
            if item["section_type"] != "检查检验报告"
        ]
        current_core = [
            (item["section_type"], item["char_pos"])
            for item in titles
            if item["section_type"] != "检查检验报告"
        ]
        self.assertEqual(
            current_core,
            legacy_core,
        )
        self.assertIn(("检查检验报告", 1312), [(item["section_type"], item["char_pos"]) for item in legacy_titles])
        self.assertNotIn(("检查检验报告", 1312), [(item["section_type"], item["char_pos"]) for item in titles])

    def test_short_section_merge_matches_legacy_behavior(self) -> None:
        text = (
            "<<<PAGE 1>>>\n"
            "入院记录\n"
            "患者因腹痛入院。为确保文本长度足够，本段重复描述患者腹痛、恶心、既往史、体格检查、辅助检查和诊断意见。"
            "患者因腹痛入院。为确保文本长度足够，本段重复描述患者腹痛、恶心、既往史、体格检查、辅助检查和诊断意见。\n"
            "<<<PAGE 2>>>\n"
            "授权委托书\n"
            "家属代签。\n"
        )
        page_map = self.legacy.build_page_map(text)
        legacy_titles = self.legacy.scan_all_titles(text)
        legacy_sections = self.legacy.split_sections(text, legacy_titles, page_map)

        titles = scan_all_section_titles(text, section_schema=self.schema)
        sections = split_document_sections(
            text,
            titles,
            page_map=page_map,
            section_schema=self.schema,
        )
        self.assertEqual(
            [(item["section_type"], item["pages"], item["char_count"]) for item in sections],
            [(item["section_type"], item["pages"], item["char_count"]) for item in legacy_sections],
        )
        self.assertEqual(len(sections), 1)

    def test_batch_split_matches_legacy_behavior_for_multi_report_sample(self) -> None:
        # Produce enough sections to force multi-batch split under the current
        # max_sections_per_batch (=8). 10 reports → 2 batches.
        report_body = "报告内容完整，包含患者姓名、住院号、报告时间、审核签名以及临床提示。" * 8
        text = "".join(
            f"<<<PAGE {i}>>>\n检查报告\n报告{i}。{report_body}\n"
            for i in range(1, 11)
        )
        page_map = self.legacy.build_page_map(text)
        legacy_titles = self.legacy.scan_all_titles(text)
        legacy_sections = self.legacy.attach_checklists(
            self.legacy.split_sections(text, legacy_titles, page_map),
            self.checklists,
        )
        legacy_batches = _legacy_batches(legacy_sections, self.checklists)

        result = scan_document_sections(
            parsed_text=text,
            section_schema=self.schema,
            checklists_by_category=self.checklists,
        )
        self.assertEqual(_sanitize_batches(result["batches"]), _sanitize_batches(legacy_batches))
        self.assertEqual([item["batch_file"] for item in result["batches"]], ["batch_jianchabaogao_1.json", "batch_jianchabaogao_2.json"])

    def test_build_section_batches_can_run_without_checklist_bundle(self) -> None:
        text = _read_fixture("sample_inpatient_record_a.txt")
        result = scan_document_sections(
            parsed_text=text,
            section_schema=self.schema,
        )
        batches = build_section_batches(result["sections"], section_schema=self.schema)
        self.assertTrue(batches)
        self.assertTrue(all(item["checklist"] is None for item in batches))


class ClassifierRecallFloorTests(unittest.TestCase):
    """Phase 3.5 recall floor: LLM must recover >= 60% of regex titles, else fall back."""

    def setUp(self) -> None:
        self.schema = load_section_preset("inpatient_cn_base_v1")
        # Fixture with MANY section starts — so LLM "returns few" hits floor.
        self.text = _read_fixture("sample_inpatient_record_a.txt")
        self.regex_count = len(
            scan_all_section_titles(self.text, section_schema=self.schema)
        )
        # Sanity: fixture must have a real regex baseline worth testing against.
        self.assertGreater(
            self.regex_count,
            3,
            "fixture produces too few regex titles to meaningfully test recall floor",
        )

    def test_regex_classifier_returns_regex_backend(self) -> None:
        """classifier='regex' never loads the LLM classifier — baseline."""
        result = scan_document_sections(
            parsed_text=self.text, section_schema=self.schema, classifier="regex"
        )
        self.assertEqual(result["classifier_backend_used"], "regex")
        self.assertEqual(len(result["titles"]), self.regex_count)

    def test_llm_above_floor_is_used(self) -> None:
        """LLM titles >= 60% of regex count → keep LLM output (semantic names win)."""
        from unittest.mock import patch

        # Build a plausible LLM response: echo the first 80% of regex titles.
        regex_titles = scan_all_section_titles(self.text, section_schema=self.schema)
        llm_titles = regex_titles[: max(1, int(len(regex_titles) * 0.8))]
        with patch(
            "app.services.document_section_llm_classifier.classify_sections_with_llm",
            return_value=llm_titles,
        ):
            result = scan_document_sections(
                parsed_text=self.text, section_schema=self.schema, classifier="llm"
            )
        self.assertEqual(result["classifier_backend_used"], "llm")
        self.assertEqual(len(result["titles"]), len(llm_titles))

    def test_llm_below_floor_falls_back_to_regex(self) -> None:
        """LLM returning <60% of regex count is treated as hallucination — regex wins."""
        from unittest.mock import patch

        # Return 1 title when regex sees many → < 60% floor → fallback.
        regex_titles = scan_all_section_titles(self.text, section_schema=self.schema)
        llm_titles = regex_titles[:1]
        with patch(
            "app.services.document_section_llm_classifier.classify_sections_with_llm",
            return_value=llm_titles,
        ):
            result = scan_document_sections(
                parsed_text=self.text, section_schema=self.schema, classifier="llm"
            )
        self.assertEqual(result["classifier_backend_used"], "llm_fallback_to_regex")
        # Recall preserved: output count matches regex baseline.
        self.assertEqual(len(result["titles"]), self.regex_count)

    def test_llm_empty_response_falls_back_to_regex(self) -> None:
        """LLM returning [] counts as under-floor — fallback, not 'zero sections'."""
        from unittest.mock import patch

        with patch(
            "app.services.document_section_llm_classifier.classify_sections_with_llm",
            return_value=[],
        ):
            result = scan_document_sections(
                parsed_text=self.text, section_schema=self.schema, classifier="llm"
            )
        self.assertEqual(result["classifier_backend_used"], "llm_fallback_to_regex")
        self.assertEqual(len(result["titles"]), self.regex_count)

    def test_llm_exception_falls_back_to_regex(self) -> None:
        """LLM network / parse failure: catch LLMSectionClassifierError, use regex."""
        from unittest.mock import patch
        from app.services.document_section_llm_classifier import (
            LLMSectionClassifierError,
        )

        with patch(
            "app.services.document_section_llm_classifier.classify_sections_with_llm",
            side_effect=LLMSectionClassifierError("chocwell timeout"),
        ):
            result = scan_document_sections(
                parsed_text=self.text, section_schema=self.schema, classifier="llm"
            )
        self.assertEqual(result["classifier_backend_used"], "llm_fallback_to_regex")
        self.assertEqual(len(result["titles"]), self.regex_count)


if __name__ == "__main__":
    unittest.main()
