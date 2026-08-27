"""Replayable structural completeness receipts for one immutable document scope.

The receipt is deliberately not a retrieval trace.  ``complete=true`` is only
issued by an exhaustive owner that enumerated the exact expected set.  A
lookup may still be replayable, but it can never prove absence or completeness.
"""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
import hashlib
import json
from typing import Any


STRUCTURAL_RECEIPT_VERSION = "document_structural_completeness/v1"
STRUCTURAL_RESULT_VERSION = "document_structural_result/v1"
_KINDS = {"section", "list", "list_group", "table", "flow"}
_MODES = {"exhaustive", "lookup"}


class StructuralReceiptError(ValueError):
    pass


def _canonical_hash(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _text_hash(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _clean_ids(values: Any) -> list[str]:
    return list(
        dict.fromkeys(
            str(value or "").strip()
            for value in (values or [])
            if str(value or "").strip()
        )
    )


def _normalized_kind(value: Any) -> str:
    kind = str(value or "").strip()
    if kind not in _KINDS:
        raise StructuralReceiptError("structural_kind_invalid")
    return "list" if kind == "list_group" else kind


def canonical_structural_scope(value: Any) -> dict[str, str]:
    """Normalize all immutable identities needed to replay a structural result."""
    raw = asdict(value) if is_dataclass(value) else dict(value or {})
    scope = {
        "source_document_id": str(
            raw.get("source_document_id") or raw.get("doc_id") or ""
        ).strip(),
        "parse_run_id": str(
            raw.get("active_parse_run_id") or raw.get("parse_run_id") or ""
        ).strip(),
        "document_ir_hash": str(raw.get("document_ir_hash") or "").strip(),
        "structure_annotation_id": str(
            raw.get("structure_annotation_id") or raw.get("annotation_id") or ""
        ).strip(),
        "annotation_hash": str(raw.get("annotation_hash") or "").strip(),
        "projection_id": str(
            raw.get("active_projection_id") or raw.get("projection_id") or ""
        ).strip(),
    }
    missing = [key for key, item in scope.items() if not item]
    if missing:
        raise StructuralReceiptError(
            "structural_scope_requires_exact_canonical_document:" + ",".join(missing)
        )
    return scope


def _validate_partition(
    *,
    expected: list[str],
    returned: list[str],
    empty: list[str],
    unknown: list[str],
    partial: list[str],
) -> list[str]:
    expected_set = set(expected)
    states = {
        "returned": set(returned),
        "empty": set(empty),
        "unknown": set(unknown),
        "partial": set(partial),
    }
    for name, values in states.items():
        if not values.issubset(expected_set):
            raise StructuralReceiptError(
                f"structural_{name}_unit_outside_expected_set"
            )
    state_names = list(states)
    for index, left in enumerate(state_names):
        for right in state_names[index + 1 :]:
            if states[left] & states[right]:
                raise StructuralReceiptError("structural_unit_state_conflict")
    observed = set().union(*states.values())
    return [unit_id for unit_id in expected if unit_id not in observed]


def _receipt_state(
    *,
    mode: str,
    expected: list[str],
    returned: list[str],
    empty: list[str],
    unknown: list[str],
    partial: list[str],
    missing: list[str],
) -> tuple[str, bool]:
    if mode == "lookup":
        return ("returned" if returned else "unknown"), False
    if unknown and not (returned or empty or partial or missing):
        return "unknown", False
    if unknown or partial or missing:
        return "partial", False
    if not expected or (empty and not returned):
        return "empty", True
    return "returned", True


def _issue_receipt(
    *,
    mode: str,
    kind: str,
    exact_document_scope: Any,
    anchor_identity: dict[str, Any],
    predicate: dict[str, Any] | None,
    expected_unit_ids: list[str],
    returned_unit_ids: list[str],
    empty_observed_unit_ids: list[str] | None,
    unknown_unparsed_unit_ids: list[str] | None,
    partial_unit_ids: list[str] | None,
    unit_hashes: dict[str, str] | None,
    traversal_ledger: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    normalized_mode = str(mode or "").strip()
    if normalized_mode not in _MODES:
        raise StructuralReceiptError("structural_receipt_mode_invalid")
    normalized_kind = _normalized_kind(kind)
    scope = canonical_structural_scope(exact_document_scope)
    expected = _clean_ids(expected_unit_ids)
    returned = _clean_ids(returned_unit_ids)
    empty = _clean_ids(empty_observed_unit_ids)
    unknown = _clean_ids(unknown_unparsed_unit_ids)
    partial = _clean_ids(partial_unit_ids)
    if normalized_mode == "exhaustive":
        missing = _validate_partition(
            expected=expected,
            returned=returned,
            empty=empty,
            unknown=unknown,
            partial=partial,
        )
        hashed_ids = expected
    else:
        if expected or empty or unknown or partial:
            raise StructuralReceiptError("structural_lookup_cannot_enumerate_expected_set")
        missing = []
        hashed_ids = returned
    hashes = {
        unit_id: str((unit_hashes or {}).get(unit_id) or "").strip()
        for unit_id in hashed_ids
    }
    if any(not value for value in hashes.values()):
        raise StructuralReceiptError("structural_expected_unit_hash_required")
    state, complete = _receipt_state(
        mode=normalized_mode,
        expected=expected,
        returned=returned,
        empty=empty,
        unknown=unknown,
        partial=partial,
        missing=missing,
    )
    receipt = {
        "contract_version": STRUCTURAL_RECEIPT_VERSION,
        "receipt_mode": normalized_mode,
        "traversal_kind": normalized_kind,
        # Compatibility alias for early Gate 5 callers.
        "kind": normalized_kind,
        "exact_document_scope": scope,
        **scope,
        "anchor_identity": dict(anchor_identity or {}),
        "predicate": dict(predicate or {}),
        "expected_set_enumerated": normalized_mode == "exhaustive",
        "completeness_state": state,
        "complete": complete,
        "expected_unit_ids": expected,
        "returned_unit_ids": returned,
        "empty_observed_unit_ids": empty,
        "unknown_unparsed_unit_ids": unknown,
        # Compatibility alias; both are protected by the receipt hash.
        "unknown_unit_ids": unknown,
        "partial_unit_ids": partial,
        "missing_unit_ids": missing,
        # D11 canonical state-set names.
        "expected": expected,
        "returned": returned,
        "empty_observed": empty,
        "unknown_unparsed": unknown,
        "partial": partial,
        "missing": missing,
        "unit_hashes": hashes,
        "traversal_ledger": list(traversal_ledger or []),
    }
    receipt["receipt_hash"] = _canonical_hash(receipt)
    return receipt


def issue_structural_receipt(
    *,
    kind: str,
    exact_document_scope: Any,
    anchor_identity: dict[str, Any],
    expected_unit_ids: list[str],
    returned_unit_ids: list[str],
    empty_observed_unit_ids: list[str] | None = None,
    unknown_unparsed_unit_ids: list[str] | None = None,
    unknown_unit_ids: list[str] | None = None,
    partial_unit_ids: list[str] | None = None,
    unit_hashes: dict[str, str] | None = None,
    traversal_ledger: list[dict[str, Any]] | None = None,
    predicate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Issue a completeness receipt after exact expected-set enumeration."""
    if unknown_unparsed_unit_ids is not None and unknown_unit_ids is not None:
        if _clean_ids(unknown_unparsed_unit_ids) != _clean_ids(unknown_unit_ids):
            raise StructuralReceiptError("structural_unknown_alias_conflict")
    return _issue_receipt(
        mode="exhaustive",
        kind=kind,
        exact_document_scope=exact_document_scope,
        anchor_identity=anchor_identity,
        predicate=predicate,
        expected_unit_ids=expected_unit_ids,
        returned_unit_ids=returned_unit_ids,
        empty_observed_unit_ids=empty_observed_unit_ids,
        unknown_unparsed_unit_ids=(
            unknown_unparsed_unit_ids
            if unknown_unparsed_unit_ids is not None
            else unknown_unit_ids
        ),
        partial_unit_ids=partial_unit_ids,
        unit_hashes=unit_hashes,
        traversal_ledger=traversal_ledger,
    )


def issue_structural_lookup_receipt(
    *,
    kind: str,
    exact_document_scope: Any,
    anchor_identity: dict[str, Any],
    returned_unit_ids: list[str],
    unit_hashes: dict[str, str],
    predicate: dict[str, Any] | None = None,
    traversal_ledger: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Issue a replayable lookup receipt that never claims completeness."""
    return _issue_receipt(
        mode="lookup",
        kind=kind,
        exact_document_scope=exact_document_scope,
        anchor_identity=anchor_identity,
        predicate=predicate,
        expected_unit_ids=[],
        returned_unit_ids=returned_unit_ids,
        empty_observed_unit_ids=[],
        unknown_unparsed_unit_ids=[],
        partial_unit_ids=[],
        unit_hashes=unit_hashes,
        traversal_ledger=traversal_ledger,
    )


def _record_id(record: dict[str, Any]) -> str:
    return str(
        record.get("unit_id") or record.get("source_key") or ""
    ).strip()


def _validate_evidence_record(record: dict[str, Any]) -> None:
    evidence = str(record.get("evidence_text") or "")
    quote_text = str(record.get("quote_text") or "")
    matched_excerpt = str(record.get("matched_excerpt") or "")
    quote = quote_text or matched_excerpt
    search = str(record.get("search_text") or "")
    context = str(record.get("search_context") or record.get("context_text") or "")
    if (search and quote == search and search != evidence) or (
        context and quote == context and context != evidence
    ):
        raise StructuralReceiptError("structural_search_context_used_as_evidence")
    if (
        not evidence
        or quote_text != evidence
        or matched_excerpt != evidence
        or quote != evidence
    ):
        raise StructuralReceiptError("structural_result_evidence_not_exact")
    recomputed_hash = _text_hash(evidence)
    declared_hashes = (
        str(record.get("evidence_text_hash") or ""),
        str(record.get("raw_text_hash") or ""),
    )
    if any(value and value != recomputed_hash for value in declared_hashes):
        raise StructuralReceiptError("structural_result_unit_hash_mismatch")


def structural_result(
    *,
    receipt: dict[str, Any],
    records: list[dict[str, Any]],
    limitation: str | None = None,
) -> dict[str, Any]:
    try:
        if not isinstance(receipt, dict):
            raise StructuralReceiptError("structural_result_receipt_mismatch")
        validate_structural_receipt(receipt)
    except (StructuralReceiptError, KeyError, TypeError, ValueError) as exc:
        raise StructuralReceiptError("structural_result_receipt_mismatch") from exc
    if not isinstance(records, list) or any(
        not isinstance(record, dict) for record in records
    ):
        raise StructuralReceiptError("structural_result_record_identity_invalid")
    copied = [dict(item) for item in records]
    result = {
        "contract_version": STRUCTURAL_RESULT_VERSION,
        "kind": receipt["traversal_kind"],
        "status": receipt["completeness_state"],
        "complete": bool(receipt["complete"]),
        "records": copied,
        "limitation": str(limitation or "") or None,
        "receipt": dict(receipt),
    }
    return validate_structural_result(result, expected_receipt=receipt)


def validate_structural_result(
    result: dict[str, Any],
    *,
    expected_receipt: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate one complete structural result at its admission boundary."""

    if not isinstance(result, dict) or str(result.get("contract_version") or "") != STRUCTURAL_RESULT_VERSION:
        raise StructuralReceiptError("structural_result_contract_mismatch")
    receipt = result.get("receipt")
    if not isinstance(receipt, dict):
        raise StructuralReceiptError("structural_result_receipt_mismatch")
    try:
        validate_structural_receipt(receipt)
    except (StructuralReceiptError, TypeError, ValueError) as exc:
        raise StructuralReceiptError("structural_result_receipt_mismatch") from exc
    if expected_receipt is not None:
        if not isinstance(expected_receipt, dict):
            raise StructuralReceiptError("structural_result_receipt_mismatch")
        try:
            validate_structural_receipt(expected_receipt)
        except (StructuralReceiptError, TypeError, ValueError) as exc:
            raise StructuralReceiptError("structural_result_receipt_mismatch") from exc
        if _canonical_json(receipt) != _canonical_json(expected_receipt):
            raise StructuralReceiptError("structural_result_receipt_mismatch")
        if str(receipt.get("receipt_hash") or "") != str(expected_receipt.get("receipt_hash") or ""):
            raise StructuralReceiptError("structural_result_receipt_mismatch")

    if (
        str(result.get("kind") or "") != str(receipt.get("traversal_kind") or "")
        or str(result.get("status") or "") != str(receipt.get("completeness_state") or "")
        or not isinstance(result.get("complete"), bool)
        or result.get("complete") is not receipt.get("complete")
    ):
        raise StructuralReceiptError("structural_result_alias_mismatch")

    records = result.get("records")
    if not isinstance(records, list):
        raise StructuralReceiptError("structural_result_record_identity_invalid")
    record_ids: list[str] = []
    for record in records:
        if not isinstance(record, dict):
            raise StructuralReceiptError("structural_result_record_identity_invalid")
        unit_id = _record_id(record)
        if not unit_id or unit_id in record_ids:
            raise StructuralReceiptError("structural_result_record_identity_invalid")
        record_ids.append(unit_id)

    returned = set(_clean_ids(receipt.get("returned_unit_ids")))
    empty_observed = set(_clean_ids(receipt.get("empty_observed_unit_ids")))
    allowed = returned | empty_observed
    actual = set(record_ids)
    if actual - allowed:
        raise StructuralReceiptError("structural_result_record_outside_receipt")
    if not returned.issubset(actual):
        raise StructuralReceiptError("structural_result_record_coverage_mismatch")
    receipt_mode = str(receipt.get("receipt_mode") or "")
    result_kind = str(receipt.get("traversal_kind") or "")
    if receipt_mode == "lookup" and actual != returned:
        raise StructuralReceiptError("structural_result_record_coverage_mismatch")
    if receipt_mode == "exhaustive" and result_kind in {"table", "flow"} and actual != allowed:
        # The deterministic table/flow adapter materializes empty observations;
        # keep that stronger coverage contract instead of manufacturing records
        # for section/list projections, whose empty units have no evidence text.
        raise StructuralReceiptError("structural_result_record_coverage_mismatch")

    scope = dict(receipt.get("exact_document_scope") or {})
    compatible_unit_kinds = {
        "section": {"projection_chunk"},
        "list": {"projection_chunk"},
        "table": {"table_slot"},
        "flow": {"figure_edge", "figure_root"},
    }
    receipt_hashes = dict(receipt.get("unit_hashes") or {})
    for record in records:
        _validate_evidence_record(record)
        if any(str(record.get(key) or "") != str(value or "") for key, value in scope.items()):
            raise StructuralReceiptError("structural_result_scope_mismatch")
        if str(record.get("unit_kind") or "") not in compatible_unit_kinds.get(result_kind, set()):
            raise StructuralReceiptError("structural_result_record_identity_invalid")
        evidence = str(record.get("evidence_text") or "")
        evidence_hash = str(record.get("evidence_text_hash") or record.get("raw_text_hash") or "")
        unit_id = _record_id(record)
        if (
            not evidence_hash
            or evidence_hash != _text_hash(evidence)
            or str(receipt_hashes.get(unit_id) or "") != evidence_hash
        ):
            raise StructuralReceiptError("structural_result_unit_hash_mismatch")

    limitation = str(result.get("limitation") or "")
    if limitation and (bool(result.get("complete")) or str(result.get("status") or "") in {"returned", "empty"}):
        raise StructuralReceiptError("structural_result_alias_mismatch")
    return result


def validate_structural_receipt(receipt: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(receipt, dict):
        raise StructuralReceiptError("structural_receipt_contract_mismatch")
    if str(receipt.get("contract_version") or "") != STRUCTURAL_RECEIPT_VERSION:
        raise StructuralReceiptError("structural_receipt_contract_mismatch")
    dict_fields = (
        "exact_document_scope",
        "anchor_identity",
        "predicate",
        "unit_hashes",
    )
    list_fields = (
        "expected_unit_ids",
        "returned_unit_ids",
        "empty_observed_unit_ids",
        "unknown_unparsed_unit_ids",
        "unknown_unit_ids",
        "partial_unit_ids",
        "missing_unit_ids",
        "expected",
        "returned",
        "empty_observed",
        "unknown_unparsed",
        "partial",
        "missing",
        "traversal_ledger",
    )
    for field_name in dict_fields:
        if not isinstance(receipt.get(field_name), dict):
            raise StructuralReceiptError(
                f"structural_receipt_field_type_invalid:{field_name}"
            )
    for field_name in list_fields:
        if not isinstance(receipt.get(field_name), list):
            raise StructuralReceiptError(
                f"structural_receipt_field_type_invalid:{field_name}"
            )
    if any(
        not isinstance(item, dict)
        for item in receipt["traversal_ledger"]
    ):
        raise StructuralReceiptError(
            "structural_receipt_field_type_invalid:traversal_ledger"
        )
    expected_hash = str(receipt.get("receipt_hash") or "")
    payload = {key: value for key, value in receipt.items() if key != "receipt_hash"}
    if not expected_hash or expected_hash != _canonical_hash(payload):
        raise StructuralReceiptError("structural_receipt_hash_mismatch")
    if dict(receipt.get("exact_document_scope") or {}) != canonical_structural_scope(receipt):
        raise StructuralReceiptError("structural_receipt_scope_alias_mismatch")
    if receipt.get("unknown_unparsed_unit_ids") != receipt.get("unknown_unit_ids"):
        raise StructuralReceiptError("structural_unknown_alias_conflict")
    mode = str(receipt.get("receipt_mode") or "")
    if mode == "exhaustive":
        replayed = issue_structural_receipt(
            kind=str(receipt.get("traversal_kind") or ""),
            exact_document_scope=receipt.get("exact_document_scope"),
            anchor_identity=dict(receipt.get("anchor_identity") or {}),
            predicate=dict(receipt.get("predicate") or {}),
            expected_unit_ids=list(receipt.get("expected_unit_ids") or []),
            returned_unit_ids=list(receipt.get("returned_unit_ids") or []),
            empty_observed_unit_ids=list(receipt.get("empty_observed_unit_ids") or []),
            unknown_unparsed_unit_ids=list(receipt.get("unknown_unparsed_unit_ids") or []),
            partial_unit_ids=list(receipt.get("partial_unit_ids") or []),
            unit_hashes=dict(receipt.get("unit_hashes") or {}),
            traversal_ledger=list(receipt.get("traversal_ledger") or []),
        )
    elif mode == "lookup":
        replayed = issue_structural_lookup_receipt(
            kind=str(receipt.get("traversal_kind") or ""),
            exact_document_scope=receipt.get("exact_document_scope"),
            anchor_identity=dict(receipt.get("anchor_identity") or {}),
            predicate=dict(receipt.get("predicate") or {}),
            returned_unit_ids=list(receipt.get("returned_unit_ids") or []),
            unit_hashes=dict(receipt.get("unit_hashes") or {}),
            traversal_ledger=list(receipt.get("traversal_ledger") or []),
        )
    else:
        raise StructuralReceiptError("structural_receipt_mode_invalid")
    if replayed != receipt:
        raise StructuralReceiptError("structural_receipt_state_mismatch")
    return receipt


def replay_structural_receipt(
    receipt: dict[str, Any],
    *,
    current_scope: Any,
    current_unit_hashes: dict[str, str],
) -> dict[str, Any]:
    validate_structural_receipt(receipt)
    scope_matches = canonical_structural_scope(current_scope) == dict(
        receipt["exact_document_scope"]
    )
    mismatches = [
        unit_id
        for unit_id, expected_hash in dict(receipt.get("unit_hashes") or {}).items()
        if str(current_unit_hashes.get(unit_id) or "") != str(expected_hash or "")
    ]
    return {
        "receipt_hash": receipt["receipt_hash"],
        "replay_ok": scope_matches and not mismatches,
        "scope_matches": scope_matches,
        "mismatched_unit_ids": mismatches,
        "complete": bool(receipt["complete"]) and scope_matches and not mismatches,
    }


def structural_limitation(code: str, *, status: str = "needs_clarification") -> dict[str, Any]:
    return {
        "contract_version": STRUCTURAL_RESULT_VERSION,
        "status": status,
        "complete": False,
        "records": [],
        "limitation": str(code),
        "receipt": None,
    }


def multi_document_exhaustive_limitation() -> dict[str, Any]:
    return structural_limitation("multi_document_exhaustive_unsupported")


__all__ = [
    "STRUCTURAL_RECEIPT_VERSION",
    "STRUCTURAL_RESULT_VERSION",
    "StructuralReceiptError",
    "canonical_structural_scope",
    "issue_structural_lookup_receipt",
    "issue_structural_receipt",
    "multi_document_exhaustive_limitation",
    "replay_structural_receipt",
    "structural_limitation",
    "structural_result",
    "validate_structural_receipt",
    "validate_structural_result",
]
