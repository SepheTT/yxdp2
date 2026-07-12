from __future__ import annotations

import unittest

from app.qc_verifier import _actions
from app.qc_verifier.rule_gate import check_evidence_integrity


def verdict_for(**overrides):
    finding = overrides.pop("finding", {"finding_id": "f1", "finding_type": "issue", "reasoning_path": "原始判断"})
    return check_evidence_integrity(
        finding,
        overrides.pop("evidence_spans", []),
        overrides.pop("evidence", [{"source_scope": "kb"}]),
        overrides.pop("runtime_options", {"strict_mode": True}),
        kb_scope=overrides.pop("kb_scope", "guideline"),
        kb_candidate_count=overrides.pop("kb_candidate_count", 1),
        kb_available_doc_count=overrides.pop("kb_available_doc_count", 1),
        kb_selected_doc_count=overrides.pop("kb_selected_doc_count", 1),
        has_kb_evidence=overrides.pop("has_kb_evidence", True),
    )


class TestCheckEvidenceIntegrity(unittest.TestCase):
    def test_skip_insufficient_info(self):
        self.assertEqual(verdict_for(finding={"finding_type": "insufficient_info"}).action, _actions.SKIP_BINDING)

    def test_skip_source_unit(self):
        self.assertEqual(verdict_for(finding={"finding_type": "issue", "_source_unit": True}).action, _actions.SKIP_BINDING)

    def test_annotate_when_only_evidence_spans_exist(self):
        verdict = verdict_for(evidence=[], evidence_spans=["病历证据"])
        self.assertEqual(verdict.action, _actions.ANNOTATE_HAS_EVIDENCE_SPANS)
        self.assertIn("病历内提取的证据段落", verdict.reasoning_path or "")

    def test_apply_insufficient_when_no_evidence_at_all(self):
        verdict = verdict_for(evidence=[], evidence_spans=[])
        self.assertEqual(verdict.action, _actions.APPLY_INSUFFICIENT_TEMPLATE)
        self.assertEqual(verdict.cause, "evidence_missing")
        self.assertEqual(verdict.reason, "无可验证证据（检索与病历均未命中）")
        self.assertEqual(verdict.warning["node"], "bind_evidence")

    def test_hard_block_when_strict_and_no_kb_scope(self):
        verdict = verdict_for(
            evidence=[{"source_scope": "case"}],
            has_kb_evidence=False,
            kb_scope="",
            kb_candidate_count=0,
            runtime_options={"strict_mode": True, "allow_case_only": False},
        )
        self.assertEqual(verdict.action, _actions.HARD_BLOCK)

    def test_soft_degrade_when_case_only_allowed(self):
        verdict = verdict_for(
            evidence=[{"source_scope": "case"}],
            has_kb_evidence=False,
            kb_scope="",
            kb_candidate_count=0,
            runtime_options={"strict_mode": True, "allow_case_only": True},
        )
        self.assertEqual(verdict.action, _actions.SOFT_DEGRADE_NO_KB)
        self.assertIn("未检索到可用知识库证据", verdict.reasoning_path or "")

    def test_hard_block_with_warning_when_kb_scope_expected_but_missing(self):
        verdict = verdict_for(evidence=[{"source_scope": "case"}], has_kb_evidence=False, kb_scope="guideline", kb_candidate_count=2)
        self.assertEqual(verdict.action, _actions.HARD_BLOCK_WITH_WARNING)
        self.assertEqual(verdict.warning["message"], "finding f1 missing kb evidence")

    def test_source_single_soft_degrade(self):
        verdict = verdict_for(kb_available_doc_count=2, kb_selected_doc_count=1, has_kb_evidence=True)
        self.assertEqual(verdict.action, _actions.SOFT_DEGRADE_SOURCE_SINGLE)
        self.assertIn("来源偏单一", verdict.reasoning_path or "")

    def test_structured_rule_authority_does_not_require_two_documents(self):
        verdict = verdict_for(
            finding={
                "finding_id": "f-dose",
                "finding_type": "issue",
                "requires_structured_kb_evidence": True,
            },
            evidence=[
                {"source_scope": "case"},
                {
                    "source_scope": "kb",
                    "source_id": "doc-1",
                    "quote_hash": "sha256:abc",
                    "structured_asset_ref": {
                        "asset_type": "dose_regimen",
                        "asset_id": "dose-1",
                    },
                },
            ],
            kb_available_doc_count=4,
            kb_selected_doc_count=1,
            has_kb_evidence=True,
        )
        self.assertEqual(verdict.action, _actions.PASS_THROUGH)

    def test_empty_structured_ref_does_not_bypass_source_diversity(self):
        verdict = verdict_for(
            finding={
                "finding_id": "f-dose",
                "finding_type": "issue",
                "requires_structured_kb_evidence": True,
            },
            evidence=[{"source_scope": "kb", "structured_asset_ref": {}}],
            kb_available_doc_count=2,
            kb_selected_doc_count=1,
            has_kb_evidence=True,
        )
        self.assertEqual(verdict.action, _actions.SOFT_DEGRADE_SOURCE_SINGLE)


if __name__ == "__main__":
    unittest.main()
