"""A4c rubric extension: conclusion-type-aware verifier prompt + status in payload.

Pure unit tests — no LLM, no KB, no DB. Covers:
1. _build_verifier_messages includes finding status in user payload JSON.
2. _VERIFIER_SYSTEM contains conclusion-type-aware clauses (reasonable / needs_review /
   indirect_partial).
3. User payload keys are exactly {conclusion, dimension, status, evidence} — no leakage.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # backend/ on path for `app` under discover


def _ev_sb(ref="r1", title="说明书A", quote="原文片段X"):
    """Source-backed evidence item (has quote_text + doc_title, not a lead)."""
    return {"source_type": "kb", "doc_title": title, "quote_text": quote, "ref_id": ref}


class TestVerifierRubricPayload(unittest.TestCase):
    def test_build_verifier_messages_includes_status(self):
        from app.services.evidence_convergence_service import (
            _build_verifier_messages,
            _source_backed_evidence,
        )

        finding = {
            "finding_id": "f1",
            "conclusion": "无相互作用",
            "dimension": "ddi",
            "status": "reasonable",
            "reasoning": "基于查阅说明书未发现配伍禁忌",
            "evidence": [_ev_sb()],
        }
        sb = _source_backed_evidence(finding)
        messages = _build_verifier_messages(finding, sb)

        # find the user-role message
        user_msg = next(m for m in messages if m["role"] == "user")
        payload = json.loads(user_msg["content"])

        self.assertEqual(payload["status"], "reasonable")
        self.assertIn("conclusion", payload)
        self.assertIn("dimension", payload)
        self.assertIsInstance(payload["evidence"], list)
        self.assertGreater(len(payload["evidence"]), 0)

    def test_system_prompt_is_conclusion_type_aware(self):
        from app.services.evidence_convergence_service import _VERIFIER_SYSTEM

        self.assertIn("reasonable", _VERIFIER_SYSTEM,
                      "_VERIFIER_SYSTEM must mention 'reasonable' status branch")
        self.assertIn("indirect_partial", _VERIFIER_SYSTEM,
                      "_VERIFIER_SYSTEM must mention 'indirect_partial' in context of reasonable findings")
        self.assertIn("needs_review", _VERIFIER_SYSTEM,
                      "_VERIFIER_SYSTEM must mention 'needs_review' status branch")

    def test_payload_carries_no_extra_case_fields(self):
        from app.services.evidence_convergence_service import (
            _build_verifier_messages,
            _source_backed_evidence,
        )

        finding = {
            "finding_id": "f99",
            "conclusion": "剂量合理",
            "dimension": "dosage",
            "status": "reasonable",
            "reasoning": "按体重计算在推荐范围内",
            "risk_level": "low",
            "evidence": [_ev_sb(ref="r99", title="药典", quote="推荐剂量0.1mg/kg")],
        }
        sb = _source_backed_evidence(finding)
        messages = _build_verifier_messages(finding, sb)

        user_msg = next(m for m in messages if m["role"] == "user")
        payload = json.loads(user_msg["content"])

        expected_keys = {"conclusion", "dimension", "status", "evidence"}
        self.assertEqual(
            set(payload.keys()),
            expected_keys,
            f"Payload keys should be exactly {expected_keys}, got {set(payload.keys())}",
        )


if __name__ == "__main__":
    unittest.main()
