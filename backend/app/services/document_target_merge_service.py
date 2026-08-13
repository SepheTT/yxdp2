"""合并发布: turn several saved target results into the document's one current 整理结果.

This is the *only* producer of a merge `distilled_document_versions` row. It is
neither a front-end payload stitched together at request time nor a fake publish
of one target run: every submit gets its own synthetic identity
(`merge_operation_id`, `run_id = merge_<id>`, `source_manifest_id = merge_<id>`,
its own collection), so the versions table's non-null/unique `run_id`,
`source_manifest_id` and collection bindings hold without reusing any target run.

Saved target results are inputs, not versions. After a merge they stay saved and
re-savable; a newer `revision` than the one recorded in the current version is
what surfaces as “有更新待合并”.

Determinism, on purpose: identical candidates are deduplicated by normalized
content, condition and evidence hash; anything else that shares a topic must be
chosen by a person. No model arbitration in this phase.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.services.document_distillation_lifecycle_service import (
    activate_version,
    get_document,
    mark_in_review,
    projected_kb_doc_id,
    register_version,
)
from app.services.document_distillation_publish_service import (
    coverage_regression as compute_coverage_regression,
    version_coverage_summary,
)
from app.services.document_distillation_skill_projection_service import (
    stage_version_projection,
)
from app.services.document_target_result_service import (
    canonical_hash,
    canonical_json,
    normalized_statement,
    resolve_document_target_results,
    result_items_of,
)
from app.services.knowledge_item_service import (
    allowed_workbench_usage_tags,
    apply_knowledge_item_review_decisions,
    build_approved_source_grounding_candidates,
    compute_item_hash,
    compute_workbench_staging_collection_hash,
    db_item_type_for_workbench_item,
    dumps_json,
    export_knowledge_item_reviewer_pack,
    normalization_status_for_subject,
    source_ref_from_capsule,
    source_ref_provenance_complete,
    upsert_evidence_capsule_row,
    upsert_knowledge_item_row,
    validate_knowledge_item_row,
)


def _short(value: str, size: int = 32) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:size]


def _candidate_id(target_result_id: str, item: dict[str, Any]) -> str:
    return "cand_" + _short(
        f"{target_result_id}|{item.get('result_item_key')}|{item.get('workbench_item_id')}", 24
    )


def _dedup_key(item: dict[str, Any]) -> str:
    """Exact-duplicate identity: same normalized claim, condition and evidence."""
    return canonical_hash(
        {
            "claim": normalized_statement(item.get("claim_text")),
            "condition": item.get("condition_expression") or {},
            "source_refs_hash": str(item.get("source_refs_hash") or ""),
        }
    )


def _topic_key(item: dict[str, Any]) -> str | None:
    """The conflict-group identity, or None when the candidate has no topic.

    A conflict group only exists where there is an actual topic signal — a
    subject or a condition. Grouping subject-less, condition-less narrative
    candidates together would manufacture conflicts between unrelated sentences
    and force the user to discard real content to publish at all.
    """
    subject = item.get("subject") if isinstance(item.get("subject"), dict) else {}
    condition = item.get("condition_expression") if isinstance(item.get("condition_expression"), dict) else {}
    if not subject and not condition:
        return None
    return "conflict_" + _short(
        canonical_json(
            {
                "item_type": str(item.get("item_type") or "other"),
                "subject": subject,
                "condition": condition,
            }
        ),
        24,
    )


# ─── input resolution ────────────────────────────────────────────────


def _normalized_ids(target_result_ids: list[str]) -> list[str]:
    ids = [str(value or "").strip() for value in target_result_ids]
    if any(not value for value in ids):
        raise ValueError("target_merge_input_invalid")
    deduped = list(dict.fromkeys(ids))
    if not deduped:
        raise ValueError("target_merge_input_required")
    return deduped


def _resolve_inputs(
    conn: Any,
    *,
    document_id: str,
    target_result_ids: list[str],
    lock: bool,
) -> dict[str, Any]:
    resolved = resolve_document_target_results(conn, document_id, lock=lock)
    by_id = {str(row["target_result_id"]): row for row in resolved["results"]}
    requested = _normalized_ids(target_result_ids)
    invalid: list[dict[str, Any]] = []
    usable: list[dict[str, Any]] = []
    for target_result_id in requested:
        row = by_id.get(target_result_id)
        if row is None:
            invalid.append({"target_result_id": target_result_id, "reason": "not_found_for_document"})
            continue
        if str(row.get("status") or "") != "saved":
            invalid.append({"target_result_id": target_result_id, "reason": "stale"})
            continue
        usable.append(row)
    if resolved["source"] is None:
        raise ValueError("source_run_not_ready")
    return {
        "source": resolved["source"],
        "inputs": sorted(usable, key=lambda row: str(row["target_result_id"])),
        "invalid": invalid,
        "staled_run_ids": resolved["staled_run_ids"],
    }


# ─── merge planning ──────────────────────────────────────────────────


def _plan(
    inputs: list[dict[str, Any]],
    *,
    conflict_selections: dict[str, list[str]],
) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []
    for row in inputs:
        target_result_id = str(row["target_result_id"])
        for item in result_items_of(row):
            candidates.append(
                {
                    "candidate_id": _candidate_id(target_result_id, item),
                    "target_result_id": target_result_id,
                    "target_run_id": str(row["target_run_id"]),
                    "objective_text": str(row.get("objective_text") or ""),
                    "item": item,
                }
            )
    candidates.sort(key=lambda row: (row["target_result_id"], row["candidate_id"]))

    # Exact duplicates collapse onto their first candidate in canonical order.
    by_dedup: dict[str, list[dict[str, Any]]] = {}
    for candidate in candidates:
        by_dedup.setdefault(_dedup_key(candidate["item"]), []).append(candidate)
    unique: list[dict[str, Any]] = []
    duplicate_groups: list[dict[str, Any]] = []
    for key in sorted(by_dedup):
        group = by_dedup[key]
        unique.append(group[0])
        if len(group) > 1:
            duplicate_groups.append(
                {
                    "kept_candidate_id": group[0]["candidate_id"],
                    "claim_text": group[0]["item"].get("claim_text"),
                    "dropped_candidate_ids": [row["candidate_id"] for row in group[1:]],
                    "target_result_ids": sorted({row["target_result_id"] for row in group}),
                }
            )
    unique.sort(key=lambda row: (row["target_result_id"], row["candidate_id"]))

    # Same topic, different content: a person decides.
    by_topic: dict[str, list[dict[str, Any]]] = {}
    for candidate in unique:
        topic = _topic_key(candidate["item"])
        if topic:
            by_topic.setdefault(topic, []).append(candidate)
    conflict_groups: list[dict[str, Any]] = []
    conflicted_ids: set[str] = set()
    for topic in sorted(by_topic):
        group = by_topic[topic]
        if len(group) < 2:
            continue
        conflict_groups.append(
            {
                "conflict_group_id": topic,
                "item_type": str(group[0]["item"].get("item_type") or "other"),
                "subject": group[0]["item"].get("subject") or {},
                "condition_expression": group[0]["item"].get("condition_expression") or {},
                "candidates": [
                    {
                        "candidate_id": row["candidate_id"],
                        "target_result_id": row["target_result_id"],
                        "objective_text": row["objective_text"],
                        # Public document-distillation responses intentionally
                        # strip the internal ``claim_text`` key.  Preserve a
                        # display-safe projection so the merge UI can show what
                        # a reviewer is actually choosing between.
                        "statement_text": row["item"].get("claim_text"),
                        "claim_text": row["item"].get("claim_text"),
                        "page_numbers": row["item"].get("page_numbers") or [],
                    }
                    for row in group
                ],
            }
        )
        conflicted_ids.update(row["candidate_id"] for row in group)

    selected_by_group: dict[str, list[str]] = {}
    unresolved: list[str] = []
    for group in conflict_groups:
        group_id = str(group["conflict_group_id"])
        allowed = {row["candidate_id"] for row in group["candidates"]}
        chosen = [value for value in dict.fromkeys(conflict_selections.get(group_id) or []) if value in allowed]
        if len(chosen) != len(dict.fromkeys(conflict_selections.get(group_id) or [])):
            raise ValueError("target_merge_conflict_selection_invalid")
        if not chosen:
            unresolved.append(group_id)
        selected_by_group[group_id] = sorted(chosen)
    unknown_groups = sorted(set(conflict_selections) - {str(group["conflict_group_id"]) for group in conflict_groups})
    if unknown_groups:
        raise ValueError("target_merge_conflict_selection_invalid")

    keep_ids = {row["candidate_id"] for row in unique if row["candidate_id"] not in conflicted_ids}
    for chosen in selected_by_group.values():
        keep_ids.update(chosen)
    merged = [row for row in unique if row["candidate_id"] in keep_ids]
    return {
        "candidates": candidates,
        "unique": unique,
        "duplicate_groups": duplicate_groups,
        "conflict_groups": conflict_groups,
        "conflict_selections": {key: value for key, value in sorted(selected_by_group.items())},
        "unresolved_conflict_group_ids": unresolved,
        "merged": merged,
    }


def merge_hash_for(
    *,
    document_id: str,
    inputs: list[dict[str, Any]],
    conflict_selections: dict[str, list[str]],
    allow_coverage_regression: bool,
) -> str:
    """Canonical identity of one merge submission, recomputed server-side.

    Covers each input at the revision and payload it was previewed at, the final
    conflict choices, and the coverage-regression confirmation. Re-saving any
    input after the preview changes this hash, which is what makes publish refuse
    a stale preview instead of silently publishing older content.
    """
    return canonical_hash(
        {
            "document_id": document_id,
            "inputs": [
                {
                    "target_result_id": str(row["target_result_id"]),
                    "revision": int(row.get("revision") or 0),
                    "result_payload_hash": str(row.get("result_payload_hash") or ""),
                }
                for row in sorted(inputs, key=lambda row: str(row["target_result_id"]))
            ],
            "conflict_selections": [
                {"conflict_group_id": key, "selected_candidate_ids": sorted(value)}
                for key, value in sorted(conflict_selections.items())
            ],
            "allow_coverage_regression": bool(allow_coverage_regression),
        }
    )


def _input_refs(inputs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "target_result_id": str(row["target_result_id"]),
            "target_run_id": str(row["target_run_id"]),
            "objective_text": str(row.get("objective_text") or ""),
            "revision": int(row.get("revision") or 0),
            "result_payload_hash": str(row.get("result_payload_hash") or ""),
        }
        for row in sorted(inputs, key=lambda row: str(row["target_result_id"]))
    ]


def _coverage_comparison(
    conn: Any,
    *,
    document_id: str,
    merged: list[dict[str, Any]],
    parse_run_id: str,
) -> dict[str, Any]:
    current = fetch_one(
        conn,
        "SELECT * FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current'",
        (document_id,),
    )
    candidate_rows = [
        {"subject_json": dumps_json(row["item"].get("subject") or {})} for row in merged
    ]
    return compute_coverage_regression(
        version_coverage_summary(conn, current),
        version_coverage_summary(
            conn,
            {"collection_id": None, "parse_run_id": parse_run_id},
            item_rows=candidate_rows,
        ),
    )


def preview_target_merge(
    conn: Any,
    *,
    document_id: str,
    target_result_ids: list[str],
    conflict_selections: dict[str, list[str]] | None = None,
    allow_coverage_regression: bool = False,
) -> dict[str, Any]:
    get_document(conn, document_id)
    resolved = _resolve_inputs(
        conn, document_id=document_id, target_result_ids=target_result_ids, lock=False
    )
    inputs = resolved["inputs"]
    plan = _plan(inputs, conflict_selections=conflict_selections or {})
    current = fetch_one(
        conn,
        "SELECT version_id,version_number FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current'",
        (document_id,),
    )
    coverage = (
        _coverage_comparison(
            conn,
            document_id=document_id,
            merged=plan["merged"],
            parse_run_id=str(resolved["source"]["parse_run_id"]),
        )
        if plan["merged"]
        else {"old": version_coverage_summary(conn, None), "new": version_coverage_summary(conn, None), "regression": False, "reasons": []}
    )
    must_confirm: list[str] = []
    if plan["unresolved_conflict_group_ids"]:
        must_confirm.append("conflict_selection_required")
    if coverage["regression"] and not allow_coverage_regression:
        must_confirm.append("coverage_regression_confirmation_required")
    if not plan["merged"]:
        must_confirm.append("merge_result_empty")
    return {
        "document_id": document_id,
        "expected_current_version_id": str((current or {}).get("version_id") or "") or None,
        "current_version_number": (current or {}).get("version_number"),
        "merge_hash": merge_hash_for(
            document_id=document_id,
            inputs=inputs,
            conflict_selections=plan["conflict_selections"],
            allow_coverage_regression=allow_coverage_regression,
        ),
        "input_refs": _input_refs(inputs),
        "invalid_inputs": resolved["invalid"],
        "staled_run_ids": resolved["staled_run_ids"],
        "candidate_count": len(plan["candidates"]),
        "merged_item_count": len(plan["merged"]),
        "exact_duplicate_count": sum(
            len(group["dropped_candidate_ids"]) for group in plan["duplicate_groups"]
        ),
        "duplicate_groups": plan["duplicate_groups"],
        "conflict_groups": plan["conflict_groups"],
        "conflict_selections": plan["conflict_selections"],
        "unresolved_conflict_group_ids": plan["unresolved_conflict_group_ids"],
        "coverage_comparison": coverage,
        "allow_coverage_regression": bool(allow_coverage_regression),
        "must_confirm": must_confirm,
        "publishable": not must_confirm and not resolved["invalid"],
    }


# ─── the merge collection materializer ───────────────────────────────


def _capsules_for_merged_candidate(
    *,
    collection_id: str,
    item_id: str,
    candidate: dict[str, Any],
    source: dict[str, Any],
    document_title: str,
    now: str,
) -> list[dict[str, Any]]:
    item = candidate["item"]
    capsules: list[dict[str, Any]] = []
    for index, ref in enumerate(item.get("source_refs") or []):
        if not isinstance(ref, dict) or not source_ref_provenance_complete(ref):
            raise ValueError("target_merge_source_ref_incomplete")
        capsules.append(
            {
                "capsule_id": "capsule_" + _short(f"{collection_id}|{item_id}|{index}|{ref.get('quote_hash')}"),
                "collection_id": collection_id,
                "source_doc_id": str(ref.get("doc_id") or ""),
                "source_doc_type": "other",
                "source_title": str(ref.get("doc_title") or document_title),
                "page_no": int(ref["page_no"]) if ref.get("page_no") is not None else None,
                "section": str(ref.get("section") or ""),
                "source_chunk_id": str(ref.get("source_chunk_id") or ""),
                "quote_text": str(ref.get("quote_text") or ""),
                "quote_hash": str(ref.get("quote_hash") or ""),
                "owner_type": str(ref.get("owner_type") or ""),
                "owner_id": str(ref.get("owner_id") or ""),
                "paragraph_id": str(ref.get("paragraph_id") or ""),
                "source_type": str(ref.get("source_type") or ""),
                "retrieval_score": ref.get("retrieval_score"),
                "evidence_grade": "",
                "detected_topics_json": dumps_json(
                    {
                        "merge_candidate_id": candidate["candidate_id"],
                        "target_result_id": candidate["target_result_id"],
                        "target_run_id": candidate["target_run_id"],
                        "parse_run_id": str(source.get("parse_run_id") or ""),
                        "table_id": str(ref.get("table_id") or "") or None,
                        "row_id": str(ref.get("row_id") or "") or None,
                        "cell_ids": list(ref.get("cell_ids") or []),
                    }
                ),
                "extraction_status": "ok",
                "review_status": "pending",
                "quality_flags_json": dumps_json([]),
                "created_at": now,
                "updated_at": now,
            }
        )
    if not capsules:
        raise ValueError("target_merge_source_ref_incomplete")
    return capsules


def _item_row_for_merged_candidate(
    *,
    collection_id: str,
    source_manifest_id: str,
    source_authority: str,
    candidate: dict[str, Any],
    capsules: list[dict[str, Any]],
    document_title: str,
    now: str,
) -> dict[str, Any]:
    item = candidate["item"]
    db_item_type = db_item_type_for_workbench_item(item)
    subject = item.get("subject") if isinstance(item.get("subject"), dict) else {}
    original_refs = [ref for ref in item.get("source_refs") or [] if isinstance(ref, dict)]
    source_refs = [
        {**dict(ref), **source_ref_from_capsule(capsule)}
        for ref, capsule in zip(original_refs, capsules)
    ]
    normalized_payload = dict(item.get("normalized_payload") or {})
    normalized_payload["_workbench"] = {
        "workbench_item_id": str(item.get("workbench_item_id") or ""),
        "workbench_item_type": str(item.get("item_type") or "other"),
        "workbench_max_execution_class": "support_only",
        "review_action": "accept",
        "original_statement_text": str(item.get("original_claim_text") or ""),
        "revised_statement_text": (
            str(item.get("claim_text") or "") if item.get("was_edited") else ""
        ),
        "reviewer_attested_source_support": bool(item.get("reviewer_attested_source_support")),
    }
    normalized_payload["_target_merge"] = {
        "merge_candidate_id": candidate["candidate_id"],
        "target_result_id": candidate["target_result_id"],
        "target_run_id": candidate["target_run_id"],
        "objective_text": candidate["objective_text"],
    }
    item_id = "merge_item_" + _short(
        f"{source_manifest_id}|{item.get('result_item_key')}|{candidate['candidate_id']}"
    )
    row = {
        "item_id": item_id,
        "collection_id": collection_id,
        "source_doc_id": str((original_refs[0] if original_refs else {}).get("doc_id") or ""),
        "source_authority": source_authority,
        "source_manifest_id": source_manifest_id,
        "source_record_id": str(item.get("source_record_id") or ""),
        "stable_item_key": str(item.get("result_item_key") or ""),
        "identity_quality": "source_record_id",
        "domain": "clinical",
        "knowledge_scope": "document_distillation",
        "source_doc_type": "other",
        "evidence_capsule_ids_json": dumps_json([capsule["capsule_id"] for capsule in capsules]),
        "item_type": db_item_type,
        "subject_json": dumps_json(subject),
        "claim_text": str(item.get("claim_text") or ""),
        "normalized_payload_json": dumps_json(normalized_payload),
        "applicability_json": dumps_json({}),
        "condition_expression_json": dumps_json(item.get("condition_expression") or {}),
        "required_facts_json": dumps_json(item.get("required_facts") or []),
        "evidence_grade": "",
        "alert_level": "",
        "source_refs_json": dumps_json(source_refs),
        "source_refs_hash": canonical_hash(source_refs),
        # Merge output is source-grounding support material only. Nothing in this
        # phase may promote a merged candidate to an executable rule.
        "max_execution_class": "support_only",
        "usage_tags_json": dumps_json(
            sorted(
                set(
                    allowed_workbench_usage_tags(
                        {"proposed_outlets": item.get("proposed_outlets") or []}, db_item_type
                    )
                )
                | {"source_rag"}
            )
        ),
        "runtime_projection_json": dumps_json({}),
        "capability_match_json": dumps_json({}),
        "intended_consumers_json": dumps_json([]),
        "review_status": "pending",
        "quality_flags_json": dumps_json(["target_merge_published"]),
        "normalization_status": normalization_status_for_subject(subject),
        "stale": False,
        "created_at": now,
        "updated_at": now,
        "review_decision_json": dumps_json(
            {
                "source": "document_target_merge",
                "action": "accept",
                "merge_candidate_id": candidate["candidate_id"],
                "target_result_id": candidate["target_result_id"],
                "final_statement_text": str(item.get("claim_text") or ""),
                "original_statement_text": str(item.get("original_claim_text") or ""),
                "reviewer_attested_source_support": bool(
                    item.get("reviewer_attested_source_support")
                ),
            }
        ),
    }
    row["item_hash"] = compute_item_hash(row)
    validation = validate_knowledge_item_row(row, capsules)
    if validation.errors:
        raise ValueError("target_merge_item_invalid:" + ";".join(validation.errors))
    return row


def _materialize_merge_collection(
    conn: Any,
    *,
    document: dict[str, Any],
    collection_id: str,
    source_manifest_id: str,
    merge_operation_id: str,
    merge_hash: str,
    merged: list[dict[str, Any]],
    input_refs: list[dict[str, Any]],
    source: dict[str, Any],
    owner_user_id: str,
) -> dict[str, Any]:
    if fetch_one(
        conn,
        "SELECT collection_id FROM knowledge_item_collections WHERE collection_id=%s",
        (collection_id,),
    ):
        raise ValueError("target_merge_collection_conflict")
    now = utc_now_iso()
    document_title = str(document.get("title") or "")
    source_authority = str(document.get("source_authority") or "unknown")
    collection_summary = {
        "run_kind": "target_merge",
        "source_id": str(source.get("source_document_id") or source.get("source_run_id") or ""),
        "source_authority": source_authority,
        "source_manifest_id": source_manifest_id,
        "source_title": document_title,
        "source_doc_type": "other",
        "source_doc_type_db": "other",
        "merge_operation_id": merge_operation_id,
        "merge_hash": merge_hash,
        "merge_input_refs": input_refs,
        # The shared source anchor every input agreed on.
        "source_run_id": str(source.get("source_run_id") or ""),
        "source_document_id": str(source.get("source_document_id") or ""),
        "source_parse_run_id": str(source.get("parse_run_id") or ""),
        "source_document_ir_hash": str(source.get("document_ir_hash") or ""),
        "source_file_id": str(source.get("source_file_id") or ""),
        "source_file_sha256": str(source.get("source_file_sha256") or ""),
        "objective_text": "；".join(
            dict.fromkeys(str(ref.get("objective_text") or "").strip() for ref in input_refs if str(ref.get("objective_text") or "").strip())
        ),
        "objective_hash": canonical_hash(
            [str(ref.get("target_result_id") or "") for ref in input_refs]
        ),
        "go_qualified": True,
    }
    execute(
        conn,
        """INSERT INTO knowledge_item_collections(
             collection_id, collection_name, domain, knowledge_scope, source_batch_id,
             source_summary_json, status, version, content_hash, stale, owner_user_id,
             created_at, updated_at
           ) VALUES(%s,%s,%s,%s,%s,%s,'in_review',%s,%s,FALSE,%s,%s,%s)""",
        (
            collection_id,
            f"Document target merge: {document_title}",
            "clinical",
            "document_distillation",
            source_manifest_id,
            dumps_json(collection_summary),
            merge_operation_id[:19],
            "",
            owner_user_id,
            now,
            now,
        ),
    )
    built_items: list[dict[str, Any]] = []
    built_capsules: list[dict[str, Any]] = []
    for candidate in merged:
        item_id = "merge_item_" + _short(
            f"{source_manifest_id}|{candidate['item'].get('result_item_key')}|{candidate['candidate_id']}"
        )
        capsules = _capsules_for_merged_candidate(
            collection_id=collection_id,
            item_id=item_id,
            candidate=candidate,
            source=source,
            document_title=document_title,
            now=now,
        )
        row = _item_row_for_merged_candidate(
            collection_id=collection_id,
            source_manifest_id=source_manifest_id,
            source_authority=source_authority,
            candidate=candidate,
            capsules=capsules,
            document_title=document_title,
            now=now,
        )
        if row["item_id"] != item_id:
            raise RuntimeError("target_merge_item_identity_mismatch")
        if fetch_one(conn, "SELECT item_id FROM knowledge_items WHERE item_id=%s", (item_id,)):
            raise ValueError("target_merge_item_conflict")
        for capsule in capsules:
            upsert_evidence_capsule_row(conn, capsule)
        upsert_knowledge_item_row(conn, row)
        built_items.append(row)
        built_capsules.extend(capsules)
    if not built_items:
        raise ValueError("target_merge_result_empty")
    content_hash = compute_workbench_staging_collection_hash(
        collection_summary, built_capsules, built_items
    )
    execute(
        conn,
        "UPDATE knowledge_item_collections SET content_hash=%s,updated_at=%s WHERE collection_id=%s",
        (content_hash, now, collection_id),
    )
    return {
        "collection_id": collection_id,
        "item_count": len(built_items),
        "capsule_count": len(built_capsules),
        "content_hash": content_hash,
        "items": built_items,
    }


def publish_target_merge(
    conn: Any,
    *,
    document_id: str,
    target_result_ids: list[str],
    expected_current_version_id: str | None,
    expected_merge_hash: str,
    conflict_selections: dict[str, list[str]] | None = None,
    allow_coverage_regression: bool = False,
    actor_user_id: str,
) -> dict[str, Any]:
    """Materialize → approve → register → stage → activate, all in one transaction.

    Nothing partial survives a failure: a CAS mismatch or a projection that does
    not verify aborts before activation, and the caller's rollback removes both
    the staged version and the collection it was built from.
    """
    document = get_document(conn, document_id, lock=True)
    resolved = _resolve_inputs(
        conn, document_id=document_id, target_result_ids=target_result_ids, lock=True
    )
    if resolved["invalid"]:
        raise ValueError("target_merge_input_stale")
    inputs = resolved["inputs"]
    source = resolved["source"]
    plan = _plan(inputs, conflict_selections=conflict_selections or {})
    if plan["unresolved_conflict_group_ids"]:
        raise ValueError("target_merge_conflict_unresolved")
    if not plan["merged"]:
        raise ValueError("target_merge_result_empty")
    merge_hash = merge_hash_for(
        document_id=document_id,
        inputs=inputs,
        conflict_selections=plan["conflict_selections"],
        allow_coverage_regression=allow_coverage_regression,
    )
    if str(expected_merge_hash or "") != merge_hash:
        # An input was re-saved, or the selections/confirmation changed after the
        # preview. Publishing the old plan anyway is exactly the silent overwrite
        # this guard exists to prevent.
        raise ValueError("target_merge_conflict")

    current = fetch_one(
        conn,
        "SELECT * FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current' FOR UPDATE",
        (document_id,),
    )
    current_id = str((current or {}).get("version_id") or "") or None
    if current_id != (expected_current_version_id or None):
        raise ValueError("current_version_conflict")

    coverage = _coverage_comparison(
        conn,
        document_id=document_id,
        merged=plan["merged"],
        parse_run_id=str(source["parse_run_id"]),
    )
    if coverage["regression"] and not allow_coverage_regression:
        raise ValueError("target_merge_coverage_regression")

    merge_operation_id = _short(f"{document_id}|{merge_hash}|{current_id or ''}")
    run_id = f"merge_{merge_operation_id}"
    source_manifest_id = f"merge_{merge_operation_id}"
    collection_id = f"knowledge-merge-{merge_operation_id[:24]}"
    input_refs = _input_refs(inputs)

    materialized = _materialize_merge_collection(
        conn,
        document=document,
        collection_id=collection_id,
        source_manifest_id=source_manifest_id,
        merge_operation_id=merge_operation_id,
        merge_hash=merge_hash,
        merged=plan["merged"],
        input_refs=input_refs,
        source=source,
        owner_user_id=str(document.get("owner_user_id") or actor_user_id),
    )

    pack = export_knowledge_item_reviewer_pack(conn, collection_id)
    pack_items = list(pack.get("items") or [])
    if len(pack_items) != int(materialized["item_count"]):
        raise ValueError("target_merge_item_count_mismatch")
    review = apply_knowledge_item_review_decisions(
        conn,
        {
            "collection_id": collection_id,
            "source_manifest_id": source_manifest_id,
            "reviewer_user_id": actor_user_id,
            "decisions": [
                {
                    "item_id": entry["item_id"],
                    "decision": "approved",
                    "review_note": "Accepted in target review; merged as support-only.",
                    "expected_collection_id": collection_id,
                    "expected_source_manifest_id": source_manifest_id,
                    "expected_item_hash": (entry.get("drift_guard") or {}).get("item_hash"),
                    "expected_source_refs_hash": (entry.get("drift_guard") or {}).get("source_refs_hash"),
                }
                for entry in pack_items
            ],
        },
        dry_run=False,
    )
    if int(review.get("blocked_count") or 0) or int(review.get("applied_count") or 0) != len(pack_items):
        raise ValueError("target_merge_knowledge_review_blocked")
    if not build_approved_source_grounding_candidates(conn, collection_id, limit=1):
        raise ValueError("distilled_version_no_consumable_items")

    config_hash = canonical_hash(
        {
            "merge_operation_id": merge_operation_id,
            "merge_hash": merge_hash,
            "input_refs": input_refs,
        }
    )
    version = register_version(
        conn,
        document_id=document_id,
        run_id=run_id,
        collection_id=collection_id,
        source_manifest_id=source_manifest_id,
        source_file_sha256=str(source.get("source_file_sha256") or ""),
        scope_hash=canonical_hash(
            sorted(str(row.get("scope_hash") or "") for row in inputs)
        ),
        parse_run_id=str(source["parse_run_id"]),
        coverage_hash=canonical_hash(
            {
                "source_parse_run_id": str(source["parse_run_id"]),
                "source_document_ir_hash": str(source["document_ir_hash"]),
                "merge_hash": merge_hash,
            }
        ),
        table_asset_hash=str(
            (inputs[0] if inputs else {}).get("table_asset_hash") or ""
        ),
        distillation_config_hash=config_hash,
        coverage_complete=True,
        structure_blocker_count=0,
        unsupported_table_count=0,
        # A merge version descends from the current version this CAS confirmed,
        # never from any target's creation-time parent.
        parent_version_id=current_id,
        created_by=actor_user_id,
        operation_id=f"target-merge:{merge_operation_id}",
        merge_target_result_refs=input_refs,
        merge_hash=merge_hash,
    )
    version = mark_in_review(conn, document_id, str(version["version_id"]), actor=actor_user_id)
    projection = stage_version_projection(conn, document=document, version=version, searchable=False)
    if projection["projected_kb_doc_id"] != projected_kb_doc_id(str(version["version_id"])):
        raise RuntimeError("distilled_skill_projection_identity_mismatch")
    if int(projection.get("chunk_count") or 0) <= 0 or int(projection.get("asset_count") or 0) != int(
        projection.get("chunk_count") or 0
    ):
        raise RuntimeError("distilled_skill_projection_verification_failed")
    activated = activate_version(
        conn,
        document_id,
        str(version["version_id"]),
        actor=actor_user_id,
        reason="publish merged document knowledge",
        expected_current_version_id=current_id,
    )
    return {
        "document_id": document_id,
        "document_title": document.get("title"),
        "version_id": activated["version_id"],
        "version_number": activated["version_number"],
        "collection_id": collection_id,
        "source_manifest_id": source_manifest_id,
        "run_id": run_id,
        "merge_operation_id": merge_operation_id,
        "merge_hash": merge_hash,
        "input_refs": input_refs,
        "merged_item_count": int(materialized["item_count"]),
        "exact_duplicate_count": sum(
            len(group["dropped_candidate_ids"]) for group in plan["duplicate_groups"]
        ),
        "coverage_comparison": coverage,
        "collection_content_hash": activated.get("collection_content_hash"),
        **projection,
    }


_CURRENT_VERSION_MERGE_REF_COLUMNS = (
    "version_id,version_number,merge_hash,merge_target_result_refs_json"
)


def _merge_refs_from_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """The single interpretation of one `lifecycle_status='current'` version row.

    Both the single-document read and the batch read go through here on purpose.
    A second copy of these rules is how "有更新待合并" would mean one thing in the
    document workspace and another in the library: empty refs, unparsable JSON and
    a non-list `input_refs` all have to keep failing closed to `None`/`[]`.
    """
    if not row or not str(row.get("merge_target_result_refs_json") or "").strip():
        return None
    try:
        refs = json.loads(str(row["merge_target_result_refs_json"]))
    except (TypeError, ValueError):
        return None
    return {
        "version_id": str(row["version_id"]),
        "version_number": row.get("version_number"),
        "merge_hash": str(row.get("merge_hash") or ""),
        "input_refs": refs if isinstance(refs, list) else [],
    }


def current_version_merge_refs(conn: Any, document_id: str) -> dict[str, Any] | None:
    """Which saved target results, at which revision, produced today's current 版本."""
    row = fetch_one(
        conn,
        f"""SELECT {_CURRENT_VERSION_MERGE_REF_COLUMNS}
           FROM distilled_document_versions
           WHERE document_id=%s AND lifecycle_status='current'""",
        (document_id,),
    )
    return _merge_refs_from_row(row)


def current_version_merge_refs_by_document(
    conn: Any, document_ids: list[str]
) -> dict[str, dict[str, Any] | None]:
    """The same answer for a whole page of documents, in exactly one query.

    The library projection needs `updated_since_current_count` for up to 100
    documents at once. Calling `current_version_merge_refs` per document would be
    a hidden N+1 behind a page render, so the row parser is shared and only the
    read is batched.
    """
    unique = [str(value) for value in dict.fromkeys(document_ids) if str(value or "").strip()]
    if not unique:
        return {}
    rows = fetch_all(
        conn,
        f"""SELECT document_id,{_CURRENT_VERSION_MERGE_REF_COLUMNS}
           FROM distilled_document_versions
           WHERE document_id = ANY(%s) AND lifecycle_status='current'""",
        (unique,),
    )
    resolved: dict[str, dict[str, Any] | None] = {document_id: None for document_id in unique}
    for row in rows:
        document_id = str(row.get("document_id") or "")
        if document_id in resolved:
            resolved[document_id] = _merge_refs_from_row(row)
    return resolved
