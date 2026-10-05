from __future__ import annotations

import importlib.util
import sys
import re
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.document_runtime_service import build_document_scan_bundle  # noqa: E402
from app.services.skill_authoring_service import (  # noqa: E402
    load_facts_contract_preset,
)
from app.services.document_section_service import load_section_preset  # noqa: E402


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
    max_sections_per_batch = 3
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
                    "file": batch_file,
                    "checklist_category": category,
                    "section_count": len(chunk),
                    "total_chars": sum(item["char_count"] for item in chunk),
                    "checklist_items": len(checklists.get(category, {}).get("items", [])),
                }
            )
    return batches


def _sanitize_section_files(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "index": item.get("index"),
            "section_type": item.get("section_type"),
            "instance_name": item.get("instance_name"),
            "pages": item.get("pages"),
            "checklist_items": len((item.get("checklist") or {}).get("items", [])),
        }
        for item in sections
    ]


class DocumentRuntimeServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.legacy = _load_legacy_scan_module()
        cls.schema = load_section_preset("inpatient_cn_base_v1")
        cls.contract = load_facts_contract_preset("chart_qc_inpatient_v1")
        cls.checklists = cls.legacy.load_checklists(str(_LEGACY_SCAN_PATH.parent / "checklists"))

    def test_build_document_scan_bundle_matches_legacy_summary_contract(self) -> None:
        text = _read_fixture("sample_inpatient_record_a.txt")
        legacy_page_map = self.legacy.build_page_map(text)
        legacy_titles = self.legacy.scan_all_titles(text)
        legacy_sections = self.legacy.attach_checklists(
            self.legacy.split_sections(text, legacy_titles, legacy_page_map),
            self.checklists,
        )
        # Platform section extraction strips boundary whitespace (56f8b1410).
        for section in legacy_sections:
            section["text"] = section["text"].strip()
            section["char_count"] = len(section["text"])
        legacy_missing = self.legacy.find_not_identified(legacy_sections)
        legacy_batches = _legacy_batches(legacy_sections, self.checklists)

        bundle = build_document_scan_bundle(
            parsed_text=text,
            section_schema=self.schema,
            facts_contract=self.contract,
            source_file="sample_inpatient_record_a.parsed.txt",
        )

        self.assertEqual(bundle["schema_id"], "inpatient_cn_base_v1")
        self.assertEqual(bundle["facts_contract_id"], "chart_qc_inpatient_v1")
        self.assertEqual(bundle["scan_summary"]["source_file"], "sample_inpatient_record_a.parsed.txt")
        self.assertEqual(bundle["scan_summary"]["sections_found"], len(legacy_sections))
        self.assertEqual(bundle["scan_summary"]["not_identified_in_file"], legacy_missing)
        self.assertEqual(
            [{k: v for k, v in batch.items() if k != "total_chars"} for batch in bundle["scan_summary"]["batches"]],
            [{k: v for k, v in batch.items() if k != "total_chars"} for batch in legacy_batches],
        )
        # Title-boundary hardening may remove a redundant newline (72f88d508,
        # 2a2183885); preserve every non-whitespace character, not legacy offsets.
        self.assertEqual(
            [re.sub(r"\s+", "", item["text"]) for item in bundle["section_files"]],
            [re.sub(r"\s+", "", item["text"]) for item in legacy_sections],
        )
        for item in bundle["section_files"]:
            self.assertEqual(item["char_count"], len(item["text"]))
        self.assertEqual(sum(item["total_chars"] for item in bundle["scan_summary"]["batches"]),
                         sum(item["char_count"] for item in bundle["section_files"] if item["checklist"]))
        self.assertEqual(bundle["contract_summary"]["contract_id"], "chart_qc_inpatient_v1")
        self.assertGreater(len(bundle["contract_summary"]["expected_result_files"]), 0)
        self.assertGreater(len(bundle["result_template_files"]), 0)
        first_template = bundle["result_template_files"][0]
        self.assertTrue(str(first_template["template_file"]).startswith("result_template_"))
        self.assertTrue(str(first_template["result_file"]).startswith("result_"))
        self.assertIn("section_results", first_template["payload"])
        self.assertIn("_contract", first_template["payload"])
        self.assertEqual(
            _sanitize_section_files(bundle["section_files"]),
            _sanitize_section_files(
                [
                    {
                        "index": index,
                        "section_type": item.get("section_type"),
                        "instance_name": item.get("instance_name"),
                        "pages": item.get("pages"),
                        "char_count": item.get("char_count"),
                        "checklist": item.get("checklist"),
                    }
                    for index, item in enumerate(legacy_sections)
                ]
            ),
        )
