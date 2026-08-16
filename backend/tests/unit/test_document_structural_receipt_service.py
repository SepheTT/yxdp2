from __future__ import annotations

import hashlib
import unittest

from app.services.document_structural_receipt_service import (
    StructuralReceiptError,
    issue_structural_lookup_receipt,
    issue_structural_receipt,
    multi_document_exhaustive_limitation,
    replay_structural_receipt,
    structural_result,
    validate_structural_receipt,
)


SCOPE = {
    "source_document_id": "doc-1",
    "parse_run_id": "run-1",
    "document_ir_hash": "sha256:ir",
    "structure_annotation_id": "annotation-1",
    "annotation_hash": "sha256:annotation",
    "projection_id": "projection-1",
}


def _hash(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


class DocumentStructuralReceiptServiceTests(unittest.TestCase):
    def test_complete_empty_and_empty_observed_are_replayable(self):
        complete = issue_structural_receipt(
            kind="section",
            exact_document_scope=SCOPE,
            anchor_identity={"structure_node_id": "section-1"},
            expected_unit_ids=["u1", "u2"],
            returned_unit_ids=["u1", "u2"],
            unit_hashes={"u1": "h1", "u2": "h2"},
            traversal_ledger=[{"node": "section-1", "visited": ["u1", "u2"]}],
        )
        self.assertTrue(complete["complete"])
        self.assertEqual(complete["completeness_state"], "returned")
        self.assertEqual(validate_structural_receipt(complete), complete)
        replay = replay_structural_receipt(
            complete,
            current_scope=SCOPE,
            current_unit_hashes={"u1": "h1", "u2": "h2"},
        )
        self.assertTrue(replay["replay_ok"])

        empty_set = issue_structural_receipt(
            kind="list",
            exact_document_scope=SCOPE,
            anchor_identity={"structure_node_id": "list-1"},
            expected_unit_ids=[],
            returned_unit_ids=[],
        )
        self.assertEqual(empty_set["completeness_state"], "empty")
        self.assertTrue(empty_set["complete"])

        observed = issue_structural_receipt(
            kind="table",
            exact_document_scope=SCOPE,
            anchor_identity={"table_id": "table-1"},
            expected_unit_ids=["slot-1"],
            returned_unit_ids=[],
            empty_observed_unit_ids=["slot-1"],
            unit_hashes={"slot-1": "h-empty"},
        )
        self.assertEqual(observed["completeness_state"], "empty")
        self.assertTrue(observed["complete"])

    def test_unknown_partial_and_lookup_never_claim_complete(self):
        unknown = issue_structural_receipt(
            kind="table",
            exact_document_scope=SCOPE,
            anchor_identity={"table_id": "table-1"},
            expected_unit_ids=["slot-1"],
            returned_unit_ids=[],
            unknown_unparsed_unit_ids=["slot-1"],
            unit_hashes={"slot-1": "h1"},
        )
        self.assertEqual(unknown["completeness_state"], "unknown")
        self.assertFalse(unknown["complete"])

        partial = issue_structural_receipt(
            kind="flow",
            exact_document_scope=SCOPE,
            anchor_identity={"figure_id": "figure-1"},
            expected_unit_ids=["edge-1", "edge-2"],
            returned_unit_ids=["edge-1"],
            partial_unit_ids=["edge-2"],
            unit_hashes={"edge-1": "h1", "edge-2": "h2"},
        )
        self.assertEqual(partial["completeness_state"], "partial")
        self.assertFalse(partial["complete"])

        lookup = issue_structural_lookup_receipt(
            kind="table",
            exact_document_scope=SCOPE,
            anchor_identity={"slot_id": "slot-1"},
            returned_unit_ids=["slot-1"],
            unit_hashes={"slot-1": "h1"},
        )
        self.assertEqual(lookup["completeness_state"], "returned")
        self.assertFalse(lookup["complete"])
        self.assertFalse(lookup["expected_set_enumerated"])

    def test_tamper_cross_scope_and_current_hash_drift_fail_closed(self):
        receipt = issue_structural_receipt(
            kind="section",
            exact_document_scope=SCOPE,
            anchor_identity={"structure_node_id": "section-1"},
            expected_unit_ids=["u1"],
            returned_unit_ids=["u1"],
            unit_hashes={"u1": "h1"},
        )
        receipt["returned_unit_ids"] = []
        with self.assertRaisesRegex(StructuralReceiptError, "hash_mismatch"):
            validate_structural_receipt(receipt)

        fresh = issue_structural_receipt(
            kind="section",
            exact_document_scope=SCOPE,
            anchor_identity={"structure_node_id": "section-1"},
            expected_unit_ids=["u1"],
            returned_unit_ids=["u1"],
            unit_hashes={"u1": "h1"},
        )
        cross_doc = {**SCOPE, "source_document_id": "doc-2"}
        self.assertFalse(
            replay_structural_receipt(
                fresh, current_scope=cross_doc, current_unit_hashes={"u1": "h1"}
            )["replay_ok"]
        )
        cross_projection = {**SCOPE, "projection_id": "projection-2"}
        self.assertFalse(
            replay_structural_receipt(
                fresh,
                current_scope=cross_projection,
                current_unit_hashes={"u1": "h1"},
            )["replay_ok"]
        )
        drift = replay_structural_receipt(
            fresh, current_scope=SCOPE, current_unit_hashes={"u1": "changed"}
        )
        self.assertFalse(drift["replay_ok"])
        self.assertEqual(drift["mismatched_unit_ids"], ["u1"])

    def test_search_or_context_text_cannot_be_evidence(self):
        receipt = issue_structural_lookup_receipt(
            kind="section",
            exact_document_scope=SCOPE,
            anchor_identity={},
            returned_unit_ids=["c1"],
            unit_hashes={"c1": _hash("原文")},
        )
        with self.assertRaisesRegex(StructuralReceiptError, "search_context_used"):
            structural_result(
                receipt=receipt,
                records=[{
                    "unit_id": "c1",
                    "evidence_text": "原文",
                    "quote_text": "章节上下文\n原文",
                    "search_text": "章节上下文\n原文",
                    "evidence_text_hash": _hash("原文"),
                }],
            )

        wrong_receipt_hash = issue_structural_lookup_receipt(
            kind="section",
            exact_document_scope=SCOPE,
            anchor_identity={},
            returned_unit_ids=["c1"],
            unit_hashes={"c1": _hash("另一段")},
        )
        with self.assertRaisesRegex(StructuralReceiptError, "receipt_unit_hash_mismatch"):
            structural_result(
                receipt=wrong_receipt_hash,
                records=[{
                    "unit_id": "c1",
                    "evidence_text": "原文",
                    "quote_text": "原文",
                    "evidence_text_hash": _hash("原文"),
                }],
            )

    def test_multi_document_exhaustive_is_explicitly_unsupported(self):
        result = multi_document_exhaustive_limitation()
        self.assertFalse(result["complete"])
        self.assertEqual(result["limitation"], "multi_document_exhaustive_unsupported")
        self.assertIsNone(result["receipt"])


if __name__ == "__main__":
    unittest.main()
