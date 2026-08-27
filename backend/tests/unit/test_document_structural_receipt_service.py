from __future__ import annotations

import hashlib
import copy
import unittest

from app.services.document_structural_receipt_service import (
    StructuralReceiptError,
    _canonical_hash,
    issue_structural_lookup_receipt,
    issue_structural_receipt,
    multi_document_exhaustive_limitation,
    replay_structural_receipt,
    structural_result,
    validate_structural_receipt,
    validate_structural_result,
)
from app.services.document_structural_qa_guard import (
    StructuralAnswerGuardError,
    assert_structural_completeness_language,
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


def _record(unit_id: str, text: str = "原文") -> dict[str, object]:
    return {
        **SCOPE,
        "unit_id": unit_id,
        "source_key": unit_id,
        "unit_kind": "projection_chunk",
        "evidence_text": text,
        "quote_text": text,
        "matched_excerpt": text,
        "evidence_text_hash": _hash(text),
    }


def _rehash_receipt(receipt: dict[str, object]) -> dict[str, object]:
    receipt["receipt_hash"] = _canonical_hash(
        {key: value for key, value in receipt.items() if key != "receipt_hash"}
    )
    return receipt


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
                    **SCOPE,
                    "unit_id": "c1",
                    "unit_kind": "projection_chunk",
                    "evidence_text": "原文",
                    "quote_text": "章节上下文\n原文",
                    "matched_excerpt": "章节上下文\n原文",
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
        with self.assertRaisesRegex(StructuralReceiptError, "unit_hash_mismatch"):
            structural_result(
                receipt=wrong_receipt_hash,
                records=[_record("c1")],
            )

    def test_full_result_validator_binds_contract_receipt_aliases_and_scope(self):
        receipt = issue_structural_lookup_receipt(
            kind="section",
            exact_document_scope=SCOPE,
            anchor_identity={},
            returned_unit_ids=["c1"],
            unit_hashes={"c1": _hash("原文")},
        )
        result = structural_result(receipt=receipt, records=[_record("c1")])
        self.assertEqual(result, validate_structural_result(result, expected_receipt=receipt))

        wrong_contract = {**result, "contract_version": "wrong"}
        with self.assertRaisesRegex(StructuralReceiptError, "structural_result_contract_mismatch"):
            validate_structural_result(wrong_contract, expected_receipt=receipt)
        wrong_alias = {**result, "complete": True}
        with self.assertRaisesRegex(StructuralReceiptError, "structural_result_alias_mismatch"):
            validate_structural_result(wrong_alias, expected_receipt=receipt)
        wrong_scope = copy.deepcopy(result)
        wrong_scope["records"][0]["projection_id"] = "projection-other"
        with self.assertRaisesRegex(StructuralReceiptError, "structural_result_scope_mismatch"):
            validate_structural_result(wrong_scope, expected_receipt=receipt)

        wrong_raw_hash = copy.deepcopy(result)
        wrong_raw_hash["records"][0]["raw_text_hash"] = _hash("另一段")
        with self.assertRaisesRegex(StructuralReceiptError, "structural_result_unit_hash_mismatch"):
            validate_structural_result(wrong_raw_hash, expected_receipt=receipt)

        chunk_only_identity = copy.deepcopy(result)
        chunk_only_identity["records"][0].pop("unit_id")
        chunk_only_identity["records"][0].pop("source_key")
        chunk_only_identity["records"][0]["chunk_id"] = "c1"
        with self.assertRaisesRegex(StructuralReceiptError, "structural_result_record_identity_invalid"):
            validate_structural_result(chunk_only_identity, expected_receipt=receipt)

    def test_structural_result_maps_malformed_receipts_to_stable_error(self):
        valid = issue_structural_lookup_receipt(
            kind="section",
            exact_document_scope=SCOPE,
            anchor_identity={},
            returned_unit_ids=["c1"],
            unit_hashes={"c1": _hash("原文")},
        )
        malformed_receipts = [
            None,
            [],
            "text",
            1,
            object(),
            {},
            {key: value for key, value in valid.items() if key != "traversal_kind"},
            {
                key: value
                for key, value in valid.items()
                if key != "completeness_state"
            },
            {**valid, "receipt_hash": "sha256:invalid"},
            {**valid, "unknown_unit_ids": ["alias-conflict"]},
        ]
        for receipt in malformed_receipts:
            with self.subTest(receipt=receipt):
                with self.assertRaisesRegex(
                    StructuralReceiptError,
                    "^structural_result_receipt_mismatch$",
                ):
                    structural_result(receipt=receipt, records=[])  # type: ignore[arg-type]

        with self.assertRaisesRegex(
            StructuralReceiptError,
            "^structural_result_record_identity_invalid$",
        ):
            structural_result(receipt=valid, records=None)  # type: ignore[arg-type]
        with self.assertRaisesRegex(
            StructuralReceiptError,
            "^structural_result_record_identity_invalid$",
        ):
            structural_result(receipt=valid, records=[None])  # type: ignore[list-item]

    def test_receipt_validator_rejects_non_dict_inputs_with_stable_error(self):
        for receipt in (None, [], "text", 1, object()):
            with self.subTest(receipt_type=type(receipt).__name__):
                with self.assertRaisesRegex(
                    StructuralReceiptError,
                    "^structural_receipt_contract_mismatch$",
                ):
                    validate_structural_receipt(receipt)  # type: ignore[arg-type]

        with self.assertRaises(StructuralReceiptError) as captured:
            validate_structural_receipt({})
        self.assertEqual(
            "structural_receipt_contract_mismatch",
            str(captured.exception),
        )

    def test_receipt_validator_rejects_invalid_nested_field_types(self):
        valid = issue_structural_lookup_receipt(
            kind="section",
            exact_document_scope=SCOPE,
            anchor_identity={},
            returned_unit_ids=[],
            unit_hashes={},
        )
        malformed = (
            ("anchor_identity", 1),
            ("predicate", []),
            ("unit_hashes", "x"),
            ("traversal_ledger", {}),
            ("traversal_ledger", [1]),
            ("returned_unit_ids", {}),
            ("exact_document_scope", []),
            ("unknown_unit_ids", {}),
        )
        for field_name, invalid_value in malformed:
            with self.subTest(field_name=field_name, invalid_value=invalid_value):
                receipt = copy.deepcopy(valid)
                receipt[field_name] = invalid_value
                _rehash_receipt(receipt)
                with self.assertRaisesRegex(
                    StructuralReceiptError,
                    f"^structural_receipt_field_type_invalid:{field_name}$",
                ):
                    validate_structural_receipt(receipt)
                with self.assertRaisesRegex(
                    StructuralReceiptError,
                    "^structural_result_receipt_mismatch$",
                ):
                    structural_result(receipt=receipt, records=[])

    def test_completeness_guard_maps_invalid_receipt_field_types(self):
        valid = issue_structural_lookup_receipt(
            kind="section",
            exact_document_scope=SCOPE,
            anchor_identity={},
            returned_unit_ids=[],
            unit_hashes={},
        )
        malformed = (
            ("anchor_identity", 1),
            ("predicate", []),
            ("unit_hashes", "x"),
            ("traversal_ledger", {}),
            ("traversal_ledger", [1]),
            ("returned_unit_ids", {}),
            ("exact_document_scope", []),
            ("unknown_unit_ids", {}),
        )
        for field_name, invalid_value in malformed:
            with self.subTest(field_name=field_name, invalid_value=invalid_value):
                receipt = copy.deepcopy(valid)
                receipt[field_name] = invalid_value
                _rehash_receipt(receipt)
                result = {
                    "contract_version": "document_structural_result/v1",
                    "complete": True,
                    "receipt": receipt,
                }
                with self.assertRaisesRegex(
                    StructuralAnswerGuardError,
                    "^structural_completeness_receipt_invalid$",
                ):
                    assert_structural_completeness_language(
                        "全部结果如下",
                        result,
                    )

    def test_full_result_validator_rejects_coverage_duplicate_unknown_and_receipt_drift(self):
        records = [_record(f"c{index}", f"原文{index}") for index in (1, 2, 3)]
        receipt = issue_structural_receipt(
            kind="section",
            exact_document_scope=SCOPE,
            anchor_identity={"structure_node_id": "section-1"},
            expected_unit_ids=["c1", "c2", "c3"],
            returned_unit_ids=["c1", "c2", "c3"],
            unit_hashes={str(item["unit_id"]): str(item["evidence_text_hash"]) for item in records},
        )
        result = structural_result(receipt=receipt, records=records)

        missing = copy.deepcopy(result)
        missing["records"] = missing["records"][:2]
        with self.assertRaisesRegex(StructuralReceiptError, "structural_result_record_coverage_mismatch"):
            validate_structural_result(missing, expected_receipt=receipt)
        duplicate = copy.deepcopy(result)
        duplicate["records"].append(copy.deepcopy(duplicate["records"][0]))
        with self.assertRaisesRegex(StructuralReceiptError, "structural_result_record_identity_invalid"):
            validate_structural_result(duplicate, expected_receipt=receipt)
        unknown = copy.deepcopy(result)
        unknown_record = _record("unknown", "其他")
        unknown["records"].append(unknown_record)
        with self.assertRaisesRegex(StructuralReceiptError, "structural_result_record_outside_receipt"):
            validate_structural_result(unknown, expected_receipt=receipt)

        other_receipt = issue_structural_receipt(
            kind="section",
            exact_document_scope=SCOPE,
            anchor_identity={"structure_node_id": "section-other"},
            expected_unit_ids=["c1", "c2", "c3"],
            returned_unit_ids=["c1", "c2", "c3"],
            unit_hashes={str(item["unit_id"]): str(item["evidence_text_hash"]) for item in records},
        )
        drift = copy.deepcopy(result)
        drift["receipt"] = other_receipt
        with self.assertRaisesRegex(StructuralReceiptError, "structural_result_receipt_mismatch"):
            validate_structural_result(drift, expected_receipt=receipt)

    def test_multi_document_exhaustive_is_explicitly_unsupported(self):
        result = multi_document_exhaustive_limitation()
        self.assertFalse(result["complete"])
        self.assertEqual(result["limitation"], "multi_document_exhaustive_unsupported")
        self.assertIsNone(result["receipt"])


if __name__ == "__main__":
    unittest.main()
