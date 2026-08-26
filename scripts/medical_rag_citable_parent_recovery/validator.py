from __future__ import annotations

import copy
import hashlib
import json
from typing import Any


CURRENT_RECEIPT_CONTRACT = "document_retrieval_receipt/v1"
MAX_PARENTS = 2
MAX_MEMBERS_PER_PARENT = 8
MAX_RECOVERED_CANDIDATES = 12

_DISALLOWED_MEMBER_KINDS = {
    "table",
    "table_cell",
    "table_row",
    "table_header",
    "table_caption",
    "table_footnote",
    "footnote",
    "flow",
    "graph",
    "figure",
    "image",
    "visual",
    "approved_knowledge",
    "semantic_search_unit",
}
_ALLOWED_MEMBER_KINDS = {"body", "heading", "paragraph", "prose"}


def stable_hash(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def text_hash(value: str) -> str:
    return "sha256:" + hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def exact_scope(
    *,
    doc_id: str,
    parse_run_id: str,
    projection_id: str,
) -> dict[str, str]:
    return {
        "doc_id": str(doc_id),
        "active_parse_run_id": str(parse_run_id),
        "active_projection_id": str(projection_id),
        "retrieval_tier": "canonical",
    }


def _member_kind(member: dict[str, Any]) -> str:
    return str(
        member.get("source_type")
        or member.get("unit_kind")
        or member.get("chunk_kind")
        or "paragraph"
    ).strip().lower()


def validate_recovery_group(
    *,
    parent: dict[str, Any],
    members: list[dict[str, Any]],
    requested_scope: dict[str, Any],
    gold_chunk_id: str | None = None,
    gold_quote: str | None = None,
) -> dict[str, Any]:
    """Validate authority only; this function never creates candidates."""

    errors: list[str] = []
    parent_id = str(parent.get("semantic_parent_id") or "").strip()
    declared_ids = [str(value or "").strip() for value in parent.get("child_chunk_ids") or []]
    if not parent_id:
        errors.append("parent_identity_missing")
    if not declared_ids or any(not value for value in declared_ids):
        errors.append("authoritative_member_ids_missing")
    if len(declared_ids) != len(set(declared_ids)):
        errors.append("member_id_conflict")
    if len(declared_ids) > MAX_MEMBERS_PER_PARENT:
        errors.append("member_bound_exceeded")

    member_by_id: dict[str, dict[str, Any]] = {}
    for member in members:
        chunk_id = str(member.get("chunk_id") or member.get("kb_chunk_id") or "").strip()
        if not chunk_id or chunk_id in member_by_id:
            errors.append("member_id_conflict")
            continue
        member_by_id[chunk_id] = member
    if set(member_by_id) != set(declared_ids):
        errors.append("authoritative_membership_mismatch")

    observed_orders: list[int] = []
    for order, chunk_id in enumerate(declared_ids):
        member = member_by_id.get(chunk_id)
        if member is None:
            continue
        try:
            observed_order = int(member.get("child_order_in_parent"))
        except (TypeError, ValueError):
            observed_order = -1
        observed_orders.append(observed_order)
        if observed_order != order:
            errors.append("member_order_conflict")
        if str(member.get("semantic_parent_id") or "") != parent_id:
            errors.append("member_parent_identity_conflict")
        member_scope = member.get("exact_evidence_scope")
        if not isinstance(member_scope, dict):
            member_scope = exact_scope(
                doc_id=str(member.get("doc_id") or ""),
                parse_run_id=str(member.get("parse_run_id") or ""),
                projection_id=str(member.get("projection_id") or ""),
            )
        if member_scope != requested_scope:
            errors.append("member_scope_conflict")
        if str(member.get("retrieval_tier") or "") != "canonical":
            errors.append("member_not_canonical")
        evidence_text = str(member.get("evidence_text") or member.get("text") or "")
        evidence_hash = str(member.get("evidence_text_hash") or "")
        if not evidence_text or text_hash(evidence_text) != evidence_hash:
            errors.append("member_evidence_hash_mismatch")
        member_kind = _member_kind(member)
        if (
            member_kind in _DISALLOWED_MEMBER_KINDS
            or member_kind not in _ALLOWED_MEMBER_KINDS
        ):
            errors.append("member_kind_out_of_scope")

    if len(observed_orders) != len(set(observed_orders)):
        errors.append("member_order_conflict")

    gold_id = str(gold_chunk_id or "").strip()
    if gold_id:
        gold = member_by_id.get(gold_id)
        if gold is None:
            errors.append("gold_not_authoritative_member")
        elif gold_quote is not None and str(gold_quote) not in str(
            gold.get("evidence_text") or gold.get("text") or ""
        ):
            errors.append("gold_quote_not_in_child")

    return {
        "authorized": not errors,
        "errors": sorted(set(errors)),
        "semantic_parent_id": parent_id or None,
        "ordered_member_ids": declared_ids,
        "member_count": len(declared_ids),
        "membership_hash": stable_hash(
            {
                "semantic_parent_id": parent_id,
                "ordered_member_ids": declared_ids,
                "exact_evidence_scope": requested_scope,
            }
        ),
    }


def audit_receipt_coverage(
    *,
    receipt: dict[str, Any],
    chunk_id: str,
    candidate_scope: dict[str, Any],
) -> dict[str, Any]:
    candidate_ids = receipt.get("candidate_ids")
    scope_hashes = receipt.get("candidate_scope_hashes")
    expected_scope_hash = stable_hash(candidate_scope)
    pairs: list[tuple[str, str]] = []
    if isinstance(candidate_ids, list) and isinstance(scope_hashes, list):
        pairs = [
            (str(candidate_id or ""), str(scope_hash or ""))
            for candidate_id, scope_hash in zip(candidate_ids, scope_hashes)
        ]
    covered = (str(chunk_id), expected_scope_hash) in pairs
    contract_version = str(receipt.get("contract_version") or "")
    return {
        "chunk_id": str(chunk_id),
        "candidate_scope_hash": expected_scope_hash,
        "covered": covered,
        "receipt_extension_required": not covered,
        "receipt_contract_version": contract_version or None,
        "current_main_receipt_contract": CURRENT_RECEIPT_CONTRACT,
        "current_main_contract_compatible": contract_version == CURRENT_RECEIPT_CONTRACT,
    }


def deterministic_hard_negative_results() -> list[dict[str, Any]]:
    scope = exact_scope(doc_id="doc-a", parse_run_id="parse-a", projection_id="projection-a")
    parent = {
        "semantic_parent_id": "parent-a",
        "child_chunk_ids": ["child-a", "child-b"],
    }
    members = [
        {
            "chunk_id": "child-a",
            "semantic_parent_id": "parent-a",
            "child_order_in_parent": 0,
            "doc_id": "doc-a",
            "parse_run_id": "parse-a",
            "projection_id": "projection-a",
            "retrieval_tier": "canonical",
            "source_type": "paragraph",
            "evidence_text": "alpha",
            "evidence_text_hash": text_hash("alpha"),
            "exact_evidence_scope": scope,
        },
        {
            "chunk_id": "child-b",
            "semantic_parent_id": "parent-a",
            "child_order_in_parent": 1,
            "doc_id": "doc-a",
            "parse_run_id": "parse-a",
            "projection_id": "projection-a",
            "retrieval_tier": "canonical",
            "source_type": "paragraph",
            "evidence_text": "gold",
            "evidence_text_hash": text_hash("gold"),
            "exact_evidence_scope": scope,
        },
    ]

    def gate(
        name: str,
        *,
        parent_value: dict[str, Any] | None = None,
        member_values: list[dict[str, Any]] | None = None,
        requested_scope: dict[str, Any] | None = None,
        gold_chunk_id: str = "child-b",
        gold_quote: str | None = "gold",
        expected: str,
    ) -> dict[str, Any]:
        result = validate_recovery_group(
            parent=copy.deepcopy(parent if parent_value is None else parent_value),
            members=copy.deepcopy(members if member_values is None else member_values),
            requested_scope=copy.deepcopy(scope if requested_scope is None else requested_scope),
            gold_chunk_id=gold_chunk_id,
            gold_quote=gold_quote,
        )
        return {
            "case": name,
            "expected": expected,
            "observed_errors": result["errors"],
            "passed": expected in result["errors"] and result["authorized"] is False,
            "model_calls": 0,
        }

    old_projection = copy.deepcopy(members)
    old_projection[1]["projection_id"] = "projection-old"
    old_projection[1]["exact_evidence_scope"] = exact_scope(
        doc_id="doc-a", parse_run_id="parse-a", projection_id="projection-old"
    )
    wrong_doc = copy.deepcopy(members)
    wrong_doc[1]["doc_id"] = "doc-b"
    wrong_doc[1]["exact_evidence_scope"] = exact_scope(
        doc_id="doc-b", parse_run_id="parse-a", projection_id="projection-a"
    )
    wrong_parse = copy.deepcopy(members)
    wrong_parse[1]["parse_run_id"] = "parse-b"
    wrong_parse[1]["exact_evidence_scope"] = exact_scope(
        doc_id="doc-a", parse_run_id="parse-b", projection_id="projection-a"
    )
    wrong_hash = copy.deepcopy(members)
    wrong_hash[1]["evidence_text_hash"] = text_hash("not-gold")
    table_member = copy.deepcopy(members)
    table_member[1]["source_type"] = "table_row"
    flow_member = copy.deepcopy(members)
    flow_member[1]["source_type"] = "flow"
    duplicate_order = copy.deepcopy(members)
    duplicate_order[1]["child_order_in_parent"] = 0
    same_text_other_doc = copy.deepcopy(members)
    same_text_other_doc[1]["doc_id"] = "doc-other"
    same_text_other_doc[1]["exact_evidence_scope"] = exact_scope(
        doc_id="doc-other", parse_run_id="parse-a", projection_id="projection-a"
    )

    results = [
        gate(
            "parent_text_contains_target_but_not_member",
            gold_chunk_id="child-not-member",
            expected="gold_not_authoritative_member",
        ),
        gate("member_old_projection", member_values=old_projection, expected="member_scope_conflict"),
        gate("member_different_doc", member_values=wrong_doc, expected="member_scope_conflict"),
        gate("member_different_parse", member_values=wrong_parse, expected="member_scope_conflict"),
        gate("member_evidence_hash_mismatch", member_values=wrong_hash, expected="member_evidence_hash_mismatch"),
        gate(
            "parent_without_authoritative_member_ids",
            parent_value={"semantic_parent_id": "parent-a", "child_chunk_ids": []},
            member_values=[],
            expected="authoritative_member_ids_missing",
        ),
        gate("table_member", member_values=table_member, expected="member_kind_out_of_scope"),
        gate("flow_member", member_values=flow_member, expected="member_kind_out_of_scope"),
        gate("recovered_child_missing_gold_quote", gold_quote="absent", expected="gold_quote_not_in_child"),
        gate("same_text_different_document", member_values=same_text_other_doc, expected="member_scope_conflict"),
        gate("duplicate_or_conflicting_member_order", member_values=duplicate_order, expected="member_order_conflict"),
    ]
    missing_receipt = audit_receipt_coverage(
        receipt={
            "contract_version": CURRENT_RECEIPT_CONTRACT,
            "candidate_ids": ["child-a"],
            "candidate_scope_hashes": [stable_hash(scope)],
        },
        chunk_id="child-b",
        candidate_scope=scope,
    )
    results.append(
        {
            "case": "recovered_candidate_not_in_receipt",
            "expected": "receipt_extension_required",
            "observed_errors": ["receipt_extension_required"]
            if missing_receipt["receipt_extension_required"]
            else [],
            "passed": missing_receipt["receipt_extension_required"] is True,
            "model_calls": 0,
        }
    )
    return results
