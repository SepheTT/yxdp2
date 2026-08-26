from __future__ import annotations

import unittest

from scripts.medical_rag_citable_parent_recovery.validator import (
    CURRENT_RECEIPT_CONTRACT,
    audit_receipt_coverage,
    deterministic_hard_negative_results,
    exact_scope,
    stable_hash,
    text_hash,
    validate_recovery_group,
)


class CitableParentRecoveryAuditTests(unittest.TestCase):
    def test_authoritative_ordered_membership_accepts_exact_canonical_scope(self) -> None:
        scope = exact_scope(doc_id="doc", parse_run_id="parse", projection_id="projection")
        parent = {"semantic_parent_id": "parent", "child_chunk_ids": ["a", "b"]}
        members = [
            {
                "chunk_id": chunk_id,
                "semantic_parent_id": "parent",
                "child_order_in_parent": order,
                "doc_id": "doc",
                "parse_run_id": "parse",
                "projection_id": "projection",
                "retrieval_tier": "canonical",
                "source_type": "paragraph",
                "evidence_text": value,
                "evidence_text_hash": text_hash(value),
                "exact_evidence_scope": scope,
            }
            for order, (chunk_id, value) in enumerate((("a", "alpha"), ("b", "gold")))
        ]
        result = validate_recovery_group(
            parent=parent,
            members=members,
            requested_scope=scope,
            gold_chunk_id="b",
            gold_quote="gold",
        )
        self.assertTrue(result["authorized"])
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["ordered_member_ids"], ["a", "b"])

    def test_all_twelve_required_hard_negatives_fail_closed(self) -> None:
        results = deterministic_hard_negative_results()
        self.assertEqual(len(results), 12)
        self.assertTrue(all(result["passed"] for result in results), results)
        self.assertTrue(all(result["model_calls"] == 0 for result in results))

    def test_receipt_coverage_requires_chunk_and_exact_scope_hash(self) -> None:
        scope = exact_scope(doc_id="doc", parse_run_id="parse", projection_id="projection")
        receipt = {
            "contract_version": CURRENT_RECEIPT_CONTRACT,
            "candidate_ids": ["chunk"],
            "candidate_scope_hashes": [stable_hash(scope)],
        }
        covered = audit_receipt_coverage(
            receipt=receipt,
            chunk_id="chunk",
            candidate_scope=scope,
        )
        self.assertTrue(covered["covered"])
        self.assertFalse(covered["receipt_extension_required"])

        wrong_scope = exact_scope(doc_id="doc", parse_run_id="old", projection_id="projection")
        rejected = audit_receipt_coverage(
            receipt=receipt,
            chunk_id="chunk",
            candidate_scope=wrong_scope,
        )
        self.assertFalse(rejected["covered"])
        self.assertTrue(rejected["receipt_extension_required"])


if __name__ == "__main__":
    unittest.main()
