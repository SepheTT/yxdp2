from __future__ import annotations

import hashlib
import re
import unittest

from app.qc_verifier.fingerprint import (
    compute_bundle_fingerprint,
    compute_finding_fingerprint,
    compute_synth_qc_finding_id,
)


class TestQcVerifierFingerprint(unittest.TestCase):
    def test_synth_qc_finding_id_matches_joint_formula(self) -> None:
        raw = "|".join(["rr-1", "content_qc", "ER-C", "bundle", "bundle:abc", "abc"])
        expected = f"rr-1::synth::{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"

        self.assertEqual(
            compute_synth_qc_finding_id(
                review_run_id="rr-1",
                qc_type="content_qc",
                rule_code="ER-C",
                subject_type="bundle",
                subject_ref="bundle:abc",
                bundle_fingerprint="abc",
            ),
            expected,
        )

    def test_bundle_fingerprint_is_order_independent(self) -> None:
        left = compute_bundle_fingerprint(
            qc_type="cross_document_qc",
            rule_code="ER-X",
            subject_type="bundle",
            subject_ref=None,
            chart_document_ids=["doc-b", "doc-a", "doc-a"],
        )
        right = compute_bundle_fingerprint(
            qc_type="cross_document_qc",
            rule_code="ER-X",
            subject_type="bundle",
            subject_ref=None,
            chart_document_ids=["doc-a", "doc-b"],
        )
        self.assertEqual(left, right)
        self.assertRegex(left, r"^[0-9a-f]{24}$")

    def test_fingerprint_inputs_change_output(self) -> None:
        base = compute_finding_fingerprint(
            qc_type="content_qc",
            rule_code="ER-A",
            subject_type="document",
            subject_ref="doc",
            bundle_fingerprint=None,
            evidence_quotes=["quote"],
        )
        changed = compute_finding_fingerprint(
            qc_type="content_qc",
            rule_code="ER-B",
            subject_type="document",
            subject_ref="doc",
            bundle_fingerprint=None,
            evidence_quotes=["quote"],
        )
        self.assertNotEqual(base, changed)
        self.assertTrue(re.fullmatch(r"[0-9a-f]{24}", base))


if __name__ == "__main__":
    unittest.main()
