from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class P0P1RegressionTests(unittest.TestCase):

    @patch("app.services.kb_service.fetch_all")
    def test_bound_doc_ids_scope_uses_global_or_selected(self, mock_fetch_all) -> None:
        from app.services.kb_service import list_bound_doc_ids_for_skills

        mock_fetch_all.return_value = [
            {"doc_id": "d1"},
            {"doc_id": "d2"},
        ]

        out = list_bound_doc_ids_for_skills(object(), ["skill-1"], include_all_bound=False)
        self.assertEqual(out, ["d1", "d2"])

        sql = mock_fetch_all.call_args[0][1]
        params = mock_fetch_all.call_args[0][2]
        self.assertIn("binding_scope = 'global' OR skb.skill_id IN", sql)
        self.assertIn("enabled IS TRUE", sql)
        self.assertEqual(params, ("skill-1",))

    @patch("app.services.kb_service.fetch_all")
    def test_bound_doc_ids_all_bound_fallback_uses_unscoped_query(self, mock_fetch_all) -> None:
        from app.services.kb_service import list_bound_doc_ids_for_skills

        mock_fetch_all.return_value = [{"doc_id": "d9"}]
        out = list_bound_doc_ids_for_skills(object(), ["skill-1"], include_all_bound=True)
        self.assertEqual(out, ["d9"])

        sql = mock_fetch_all.call_args[0][1]
        params = mock_fetch_all.call_args[0][2]
        self.assertIn("enabled IS TRUE", sql)
        self.assertEqual(params, tuple())

















    def test_bind_evidence_keeps_case_anchor_when_candidates_exist(self) -> None:
        from app.tools.bind_evidence import bind_evidence

        finding = {
            "finding_id": "f_bind_case",
            "finding_type": "issue",
            "target_medication": "阿司匹林",
            "trigger_conditions": {"target_medications": ["阿司匹林"]},
        }
        evidence_chunks = [
            {
                "chunk_id": "kb-1",
                "_evidence_source": "kb",
                "doc_id": "doc-kb-1",
                "doc_title": "卒中指南",
                "paragraph_id": "g1",
                "page_no": 3,
                "text": "指南推荐抗血小板用于缺血性卒中二级预防，需评估出血风险。",
                "retrieval_score": 0.95,
            },
            {
                "chunk_id": "case-1",
                "_evidence_source": "case",
                "file_id": "file-case-1",
                "doc_title": "病历记录",
                "paragraph_id": "c1",
                "page_no": 1,
                "text": "w:tab w:spacing 病历显示阿司匹林100mg qd，后续出现胃管咖啡渣样物。",
                "retrieval_score": 0.7,
            },
        ]
        bound = bind_evidence(finding, evidence_chunks)
        scopes = [str(item.get("source_scope") or "").lower() for item in bound]
        case_item = next((item for item in bound if str(item.get("source_scope") or "").lower() == "case"), None)
        kb_item = next((item for item in bound if str(item.get("source_scope") or "").lower() == "kb"), None)
        self.assertIn("case", scopes)
        self.assertIsNotNone(case_item)
        self.assertIsNotNone(kb_item)
        assert case_item is not None
        assert kb_item is not None
        self.assertEqual(case_item.get("source_kind"), "case")
        self.assertEqual(case_item.get("source_id"), "file-case-1")
        self.assertIsNone(case_item.get("source_chunk_id"))
        self.assertEqual(kb_item.get("source_kind"), "kb")
        self.assertEqual(kb_item.get("source_id"), "doc-kb-1")
        self.assertEqual(kb_item.get("source_chunk_id"), "kb-1")

    def test_bind_evidence_accepts_json_table_cell_source_ids(self) -> None:
        from app.tools.bind_evidence import bind_evidence

        finding = {
            "finding_id": "f_ppi_json_cell",
            "finding_type": "issue",
            "target_medication": "艾司奥美拉唑",
        }
        bound = bind_evidence(
            finding,
            [
                {
                    "source_kind": "table_cell",
                    "_evidence_source": "table_cell",
                    "source_scope": "case",
                    "source_id": "job-1:record-1:drug-1:medications.dose",
                    "quote_text": "20mg",
                    "provenance": {
                        "row_idx": 1,
                        "sheet_name": "JSON",
                        "col_letter": "medications.dose",
                        "raw_value": "20mg",
                        "evidence_subtype": "json_primary",
                    },
                },
                {
                    "_evidence_source": "kb",
                    "source_kind": "kb",
                    "doc_id": "doc-kb-ppi",
                    "doc_title": "艾司奥美拉唑说明书",
                    "text": "艾司奥美拉唑反流性食管炎治疗剂量为40mg每日1次。",
                },
            ],
        )

        case_item = next((item for item in bound if item.get("source_kind") == "table_cell"), None)
        self.assertIsNotNone(case_item)
        assert case_item is not None
        self.assertEqual(case_item["source_scope"], "case")
        self.assertEqual(case_item["quote_text"], "20mg")

    def test_bind_evidence_rejects_malformed_table_cell_source_ids(self) -> None:
        from app.tools.bind_evidence import bind_evidence

        finding = {
            "finding_id": "f_bad_cell",
            "finding_type": "issue",
            "target_medication": "艾司奥美拉唑",
        }

        for source_id in ("a:b", "::a:b"):
            with self.subTest(source_id=source_id):
                bound = bind_evidence(
                    finding,
                    [
                        {
                            "source_kind": "table_cell",
                            "_evidence_source": "table_cell",
                            "source_scope": "case",
                            "source_id": source_id,
                            "quote_text": "20mg",
                            "provenance": {"row_idx": 1, "sheet_name": "JSON", "col_letter": "dose"},
                        }
                    ],
                )
                self.assertFalse(any(item.get("source_kind") == "table_cell" for item in bound))







if __name__ == "__main__":
    unittest.main()
