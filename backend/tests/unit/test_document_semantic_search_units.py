from __future__ import annotations

import unittest

from app.services.document_retrieval_projection_service import chunk_text_hash
from app.services.document_semantic_search_unit_service import (
    SemanticSearchUnitError,
    build_semantic_search_units,
    validate_semantic_search_units,
)


def _chunk(
    chunk_id: str,
    text: str,
    *,
    kind: str = "body",
    parent: str = "parent-1",
    page: int = 2,
    source_ref: dict | None = None,
) -> dict:
    return {
        "chunk_id": chunk_id,
        "projection_id": "proj-1",
        "parse_run_id": "run-1",
        "doc_id": "doc-1",
        "doc_title": "测试文档",
        "doc_version": "uploaded",
        "chunk_kind": kind,
        "semantic_parent_id": parent,
        "evidence_text": text,
        "evidence_text_hash": chunk_text_hash(text),
        "search_text": text,
        "search_text_hash": chunk_text_hash(text),
        "section_path_json": ["2 质子泵抑制剂临床优化使用", "2.2.1 消化性溃疡"],
        "page_no": page,
        "token_count": max(1, len(text)),
        "source_ref": source_ref or {"unit_kind": "block", "page_no": page},
        "visibility_scope": "user",
    }


class DocumentSemanticSearchUnitTests(unittest.TestCase):
    def test_recommendation_metadata_is_one_non_citable_unit(self):
        projection = {
            "projection_id": "proj-1",
            "source_document_id": "doc-1",
            "parse_run_id": "run-1",
            "structure_annotation_id": "ann-1",
            "chunks": [
                _chunk("c1", "2.2.1 消化性溃疡", kind="heading"),
                _chunk("c2", "【优化建议】通常口服常规剂量 PPIs，每日 1 次。"),
                _chunk("c3", "推荐强度：强推荐"),
                _chunk("c4", "同意率：100%"),
            ],
        }
        units, memberships = build_semantic_search_units(projection, document_ir={})
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0]["unit_kind"], "recommendation")
        self.assertFalse(units[0]["is_citable"])
        self.assertIsNone(units[0]["source_ref"])
        self.assertIn("强推荐", units[0]["search_text"])
        self.assertIn("100%", units[0]["search_text"])
        self.assertEqual([item["member_order"] for item in memberships], [0, 1, 2, 3])

    def test_table_row_binds_caption_and_footnote_without_embedding_html(self):
        table_ref = {"unit_kind": "table_row", "table_id": "t1", "page_no": 12}
        chunks = [
            _chunk("cap", "表题：表 1 老年糖尿病的诊断标准", kind="table_caption", parent="table:t1", page=12, source_ref={"unit_kind": "table_caption", "table_id": "t1", "page_no": 12}),
            _chunk("row", "诊断指标：空腹血糖；诊断标准：≥7.0 mmol/L", kind="table_row", parent="table:t1", page=12, source_ref=table_ref),
            _chunk("note", "表注：空腹血糖指至少 8 h 未进食热量。", kind="table_footnote", parent="table:t1", page=12, source_ref={"unit_kind": "table_footnote", "table_id": "t1", "page_no": 12}),
        ]
        projection = {
            "projection_id": "proj-1",
            "source_document_id": "doc-1",
            "parse_run_id": "run-1",
            "structure_annotation_id": "ann-1",
            "chunks": chunks,
        }
        units, memberships = build_semantic_search_units(projection, document_ir={})
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0]["unit_kind"], "table_row")
        self.assertIn("≥7.0 mmol/L", units[0]["search_text"])
        self.assertIn("至少 8 h", units[0]["search_text"])
        self.assertNotIn("<table", units[0]["search_text"])
        self.assertEqual([item["membership_role"] for item in memberships], ["caption", "row", "footnote"])

    def test_validation_rejects_citation_identity_on_search_unit(self):
        projection = {
            "projection_id": "proj-1",
            "source_document_id": "doc-1",
            "parse_run_id": "run-1",
            "structure_annotation_id": "ann-1",
            "chunks": [_chunk("c1", "完整事实：患者需要每年复查。")],
        }
        units, memberships = build_semantic_search_units(projection, document_ir={})
        units[0]["source_ref"] = {"page_no": 2}
        with self.assertRaisesRegex(SemanticSearchUnitError, "citation_leak"):
            validate_semantic_search_units(projection, units=units, memberships=memberships)

    def test_identical_repeated_facts_keep_distinct_member_bound_units(self):
        projection = {
            "projection_id": "proj-1",
            "source_document_id": "doc-1",
            "parse_run_id": "run-1",
            "structure_annotation_id": "ann-1",
            "chunks": [
                _chunk("c1", "患者应当每年复查一次肾功能和肝功能。", parent="parent-1"),
                _chunk("c2", "患者应当每年复查一次肾功能和肝功能。", parent="parent-2", page=3),
            ],
        }
        units, memberships = build_semantic_search_units(projection, document_ir={})
        self.assertEqual(len(units), 2)
        self.assertEqual(len({unit["search_unit_id"] for unit in units}), 2)
        self.assertEqual(
            {member["member_chunk_id"] for member in memberships},
            {"c1", "c2"},
        )

    def test_heading_metadata_and_references_never_become_standalone_units(self):
        heading = _chunk("h1", "2.2.1 消化性溃疡", kind="heading", parent="heading-parent")
        body = _chunk("b1", "通常口服常规剂量 PPIs，每日 1 次。", parent="body-parent")
        metadata = _chunk("m1", "推荐强度：强推荐", parent="metadata-parent")
        references = _chunk("r1", "[1] 参考文献条目", parent="reference-parent")
        references["section_path_json"] = ["参考文献"]
        projection = {
            "projection_id": "proj-1",
            "source_document_id": "doc-1",
            "parse_run_id": "run-1",
            "structure_annotation_id": "ann-1",
            "chunks": [heading, body, metadata, references],
        }

        units, memberships = build_semantic_search_units(projection, document_ir={})

        self.assertEqual(len(units), 1)
        self.assertEqual(units[0]["unit_kind"], "recommendation")
        self.assertEqual(units[0]["member_count"], 3)
        self.assertIn("消化性溃疡", units[0]["search_text"])
        self.assertIn("强推荐", units[0]["search_text"])
        self.assertNotIn("参考文献条目", units[0]["search_text"])
        self.assertEqual(
            [member["membership_role"] for member in memberships],
            ["heading", "content", "content"],
        )

    def test_metadata_only_tail_never_stands_alone_and_fact_leads_search_text(self):
        fact = _chunk(
            "f1",
            "对于高骨折风险患者，使用 PPIs 时应关注血钙并严格控制疗程。",
            parent="recommendation-parent",
        )
        strength = _chunk("m1", "推荐强度：弱推荐", parent="recommendation-parent")
        agreement = _chunk("m2", "同意率：92.59%", parent="recommendation-parent")
        quality = _chunk("m3", "证据质量：B", parent="recommendation-parent")
        orphan_strength = _chunk("m4", "推荐强度：强推荐", parent="metadata-only-parent")
        orphan_quality = _chunk("m5", "证据质量：C", parent="metadata-only-parent")
        projection = {
            "projection_id": "proj-1",
            "source_document_id": "doc-1",
            "parse_run_id": "run-1",
            "structure_annotation_id": "ann-1",
            "chunks": [
                fact,
                strength,
                agreement,
                quality,
                orphan_strength,
                orphan_quality,
            ],
        }

        units, memberships = build_semantic_search_units(projection, document_ir={})

        self.assertEqual(len(units), 1)
        self.assertEqual(units[0]["member_count"], 6)
        self.assertLess(
            units[0]["search_text"].index("对于高骨折风险患者"),
            units[0]["search_text"].index("推荐强度：弱推荐"),
        )
        self.assertFalse(units[0]["search_text"].startswith("推荐强度"))
        self.assertIn("证据质量：C", units[0]["search_text"])
        self.assertEqual(len(memberships), 6)


if __name__ == "__main__":
    unittest.main()
