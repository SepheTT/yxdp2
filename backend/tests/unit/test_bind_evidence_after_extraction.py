from __future__ import annotations

import unittest

from app.graph.nodes.bind_evidence import bind_evidence_node


def kb_chunk(title: str = "指南A") -> dict:
    return {
        "_evidence_source": "kb",
        "source_scope": "kb",
        "doc_title": title,
        "text": "指南推荐阿司匹林抗血小板治疗，需结合出血风险评估。",
        "page_no": 1,
        "paragraph_id": title,
    }


def case_chunk() -> dict:
    return {
        "_evidence_source": "case",
        "source_scope": "case",
        "doc_title": "病历",
        "text": "医嘱记录阿司匹林口服治疗，Hb稳定，未见明显出血。",
        "page_no": 2,
        "paragraph_id": "case-1",
    }


def table_cell_chunk() -> dict:
    return {
        "_evidence_source": "table_cell",
        "source_kind": "table_cell",
        "source_id": "file-1:U2hlZXQx:C2",
        "quote_text": "奥美拉唑",
        "provenance": {
            "row_idx": 2,
            "sheet_name": "Sheet1",
            "col_letter": "C",
            "raw_value": "奥美拉唑",
            "evidence_subtype": "primary",
        },
    }


def run_state(finding: dict, *, trace: dict | None = None, runtime_options: dict | None = None):
    payload = {
        "flags": {},
        "findings": [finding],
        "retrieval_trace": [trace] if trace else [],
        "runtime_options": runtime_options or {"strict_mode": True, "allow_case_only": False},
    }
    return bind_evidence_node(payload)


class TestBindEvidenceAfterExtraction(unittest.TestCase):
    def test_skip_insufficient_info(self):
        finding = {"finding_id": "f1", "finding_type": "insufficient_info", "_evidence_candidates": [kb_chunk()]}
        state = run_state(finding)
        self.assertIn("evidence", state["findings"][0])
        self.assertNotIn("blocked", state["findings"][0])

    def test_skip_source_unit(self):
        finding = {"finding_id": "f1", "finding_type": "issue", "_source_unit": True, "_evidence_candidates": [kb_chunk()]}
        state = run_state(finding)
        self.assertNotIn("blocked", state["findings"][0])

    def test_annotate_evidence_spans_without_links(self):
        finding = {
            "finding_id": "f1",
            "finding_type": "issue",
            "reasoning_path": "原始",
            "trigger_conditions": {"evidence_spans": ["病历证据"]},
            "_evidence_candidates": [],
        }
        state = run_state(finding)
        self.assertIn("病历内提取的证据段落", state["findings"][0]["reasoning_path"])

    def test_apply_insufficient_template_without_any_evidence(self):
        finding = {"finding_id": "f1", "finding_type": "issue", "reasoning_path": "原始", "_evidence_candidates": []}
        state = run_state(finding)
        output = state["findings"][0]
        self.assertEqual(output["finding_type"], "insufficient")
        self.assertEqual(output["insufficient_cause"], "evidence_missing")
        self.assertEqual(state["warnings"][0]["node"], "bind_evidence")

    def test_hard_block_uses_legacy_blocked_fields(self):
        finding = {"finding_id": "f1", "finding_type": "issue", "_evidence_candidates": [case_chunk()]}
        state = run_state(finding, trace={"finding_id": "f1", "kb_scope": "", "kb_candidate_count": 0})
        output = state["findings"][0]
        self.assertTrue(output["blocked"])
        self.assertTrue(state["flags"]["blocked"])
        self.assertNotIn("status", output)

    def test_soft_degrade_when_case_only_allowed(self):
        finding = {"finding_id": "f1", "finding_type": "reasonable", "risk_level": "", "_evidence_candidates": [case_chunk()]}
        state = run_state(
            finding,
            trace={"finding_id": "f1", "kb_scope": "", "kb_candidate_count": 0},
            runtime_options={"strict_mode": True, "allow_case_only": True},
        )
        output = state["findings"][0]
        self.assertEqual(output["finding_type"], "insufficient")
        self.assertEqual(output["risk_level"], "medium")
        self.assertIn("病历证据输出待核验结论", output["reasoning_path"])

    def test_hard_block_with_warning_when_kb_expected(self):
        finding = {"finding_id": "f1", "finding_type": "issue", "_evidence_candidates": [case_chunk()]}
        state = run_state(finding, trace={"finding_id": "f1", "kb_scope": "guideline", "kb_candidate_count": 2})
        self.assertTrue(state["findings"][0]["blocked"])
        self.assertEqual(state["warnings"][0]["message"], "finding f1 missing kb evidence")

    def test_source_single_degrades_low_risk(self):
        finding = {"finding_id": "f1", "finding_type": "reasonable", "risk_level": "low", "_evidence_candidates": [case_chunk(), kb_chunk()]}
        state = run_state(finding, trace={"finding_id": "f1", "kb_available_doc_count": 2})
        output = state["findings"][0]
        self.assertEqual(output["finding_type"], "insufficient")
        self.assertEqual(output["risk_level"], "medium")
        self.assertIn("来源偏单一", output["reasoning_path"])

    def test_table_cell_candidates_pass_through_as_case_evidence(self):
        finding = {
            "finding_id": "f1",
            "finding_type": "issue",
            "_evidence_candidates": [table_cell_chunk(), kb_chunk()],
        }
        state = run_state(
            finding,
            trace={"finding_id": "f1", "kb_available_doc_count": 1, "kb_candidate_count": 1},
        )
        evidence = state["findings"][0]["evidence"]
        table_cell = next(item for item in evidence if item.get("source_kind") == "table_cell")
        self.assertEqual(table_cell["source_scope"], "case")
        self.assertEqual(table_cell["source_chunk_id"], None)
        self.assertEqual(table_cell["provenance"]["sheet_name"], "Sheet1")


if __name__ == "__main__":
    unittest.main()
