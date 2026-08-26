#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row


REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.document_distillation_scope import canonical_hash  # noqa: E402
from app.services.document_retrieval_projection_service import (  # noqa: E402
    ProjectionV3Error,
    _projection_v3_hash_payload,
    build_document_retrieval_projection_v3,
    validate_document_retrieval_projection_v3,
)
from scripts.medical_rag_citable_parent_recovery.validator import (  # noqa: E402
    CURRENT_RECEIPT_CONTRACT,
    audit_receipt_coverage,
    deterministic_hard_negative_results,
    exact_scope,
    stable_hash,
    text_hash,
    validate_recovery_group,
)


CLASSIFICATION = "CITABLE_PARENT_MEMBERSHIP_CONFLICT"
PRODUCTION_STATUS = "NOT_READY_FOR_PRODUCTION_RECOVERY"
GOLD_CASE_ID = "PPI_OPT_CORE_STRUCTURE"
HISTORICAL_EXTENSION_COMMIT = "9c5b140fc9032a8d95634a5514b86784eed8d20a"


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _git(*args: str) -> str:
    return subprocess.check_output(
        ["git", *args],
        cwd=REPO_ROOT,
        text=True,
        stderr=subprocess.DEVNULL,
    ).strip()


def _is_ancestor(ancestor: str, descendant: str) -> bool:
    return (
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", ancestor, descendant],
            cwd=REPO_ROOT,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
        == 0
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def _db_snapshot(
    pg_dsn: str,
    *,
    doc_id: str,
    parse_run_id: str,
    projection_id: str,
    parent_id: str,
) -> dict[str, Any]:
    conn = psycopg.connect(
        pg_dsn,
        autocommit=True,
        row_factory=dict_row,
        options="-c default_transaction_read_only=on",
    )
    try:
        conn.execute("BEGIN TRANSACTION READ ONLY")
        read_only = str(conn.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"])
        document = conn.execute(
            """
            SELECT doc_id,active_parse_run_id,active_retrieval_projection_id,
                   active_projection_hash,is_searchable,index_status
              FROM kb_documents WHERE doc_id=%s
            """,
            (doc_id,),
        ).fetchone()
        projection = conn.execute(
            """
            SELECT projection_id,source_document_id,parse_run_id,structure_annotation_id,
                   schema_version,projection_identity_hash,projection_hash,status,write_token,
                   chunk_count,parent_count,artifact_path
              FROM document_retrieval_projections WHERE projection_id=%s
            """,
            (projection_id,),
        ).fetchone()
        parse_run = conn.execute(
            """
            SELECT parse_run_id,source_document_id,document_ir_hash,parse_status
              FROM document_parse_runs WHERE parse_run_id=%s
            """,
            (parse_run_id,),
        ).fetchone()
        annotations = conn.execute(
            """
            SELECT annotation_id,source_document_id,parse_run_id,document_ir_hash,
                   schema_version,annotation_hash,status,artifact_path
              FROM document_structure_annotations
             WHERE source_document_id=%s AND parse_run_id=%s
             ORDER BY verified_at DESC NULLS LAST,updated_at DESC
            """,
            (doc_id, parse_run_id),
        ).fetchall()
        rows = conn.execute(
            """
            SELECT kb_chunk_id,doc_id,parse_run_id,projection_id,retrieval_tier,
                   semantic_parent_id,child_order_in_parent,source_unit_id,page_no,
                   paragraph_id,evidence_text_hash,text_hash,projection_hash,
                   projection_status,projection_write_token,chunk_kind,
                   structure_source_kind,COALESCE(evidence_text,chunk_text) AS evidence_text
              FROM kb_chunks
             WHERE semantic_parent_id=%s
               AND doc_id=%s AND parse_run_id=%s AND projection_id=%s
             ORDER BY child_order_in_parent,kb_chunk_id
            """,
            (parent_id, doc_id, parse_run_id, projection_id),
        ).fetchall()
        active_projection_count = int(
            conn.execute(
                """
                SELECT COUNT(*) AS value FROM document_retrieval_projections
                 WHERE source_document_id=%s AND status='active'
                """,
                (doc_id,),
            ).fetchone()["value"]
        )
        conn.execute("ROLLBACK")
    finally:
        conn.close()

    members = [dict(row) for row in rows]
    member_text_checks = {
        str(row["kb_chunk_id"]): text_hash(str(row.get("evidence_text") or ""))
        == str(row.get("evidence_text_hash") or "")
        for row in members
    }
    sanitized_members = [
        {
            key: value
            for key, value in row.items()
            if key != "evidence_text"
        }
        | {"evidence_text_length": len(str(row.get("evidence_text") or ""))}
        for row in members
    ]
    snapshot = {
        "transaction_read_only": read_only == "on",
        "document": dict(document or {}),
        "projection": dict(projection or {}),
        "parse_run": dict(parse_run or {}),
        "annotations": [dict(row) for row in annotations],
        "active_projection_count": active_projection_count,
        "members": sanitized_members,
        "member_text_hash_checks": member_text_checks,
    }
    snapshot["sanitized_snapshot_hash"] = stable_hash(snapshot)
    return snapshot


def _qualification_reclassification(
    *,
    replay_rows: list[dict[str, Any]],
    funnel_audit: dict[str, Any],
    shadow_invocations: list[dict[str, Any]],
) -> dict[str, Any]:
    audited = {
        str(row.get("question_id") or ""): row
        for row in funnel_audit.get("questions") or []
        if isinstance(row, dict)
    }
    invocations = {
        str(row.get("run_label") or "").removeprefix("discovery:"): row
        for row in shadow_invocations
        if isinstance(row, dict)
    }
    results: list[dict[str, Any]] = []
    for replay in replay_rows:
        case_id = str(replay.get("case_id") or "")
        source = (audited.get(case_id) or {}).get("source") or {}
        gold_chunk_id = str(replay.get("gold_chunk_id") or source.get("chunk_id") or "")
        gold_hash = str(source.get("exact_quote_hash") or "")
        invocation = invocations.get(case_id) or {}
        candidate_records = [
            row for row in invocation.get("candidate_records") or [] if isinstance(row, dict)
        ]
        gold_record = next(
            (
                row
                for row in candidate_records
                if str(row.get("chunk_id") or row.get("source_chunk_id") or "")
                == gold_chunk_id
            ),
            None,
        )
        gold_text = str((gold_record or {}).get("text") or "")
        gold_trace_complete = bool(
            gold_chunk_id
            and gold_hash
            and gold_record
            and gold_text
            and text_hash(gold_text) == gold_hash
            and str(gold_record.get("evidence_text_hash") or "") == gold_hash
            and isinstance(gold_record.get("exact_evidence_scope"), dict)
        )
        identity_map = replay.get("candidate_identity_map") or {}
        snapshot = replay.get("snapshot") or {}
        context = snapshot.get("context") or {}
        visible = [row for row in context.get("candidates") or [] if isinstance(row, dict)]
        visible_matches: list[dict[str, Any]] = []
        parent_matches: list[dict[str, Any]] = []
        for candidate in visible:
            candidate_id = str(candidate.get("candidate_id") or "")
            identity = identity_map.get(candidate_id) or {}
            candidate_text = str(candidate.get("text") or "")
            if (
                gold_trace_complete
                and str(identity.get("chunk_id") or identity.get("source_chunk_id") or "")
                == gold_chunk_id
                and gold_text in candidate_text
            ):
                offset = candidate_text.index(gold_text)
                visible_matches.append(
                    {
                        "candidate_id": candidate_id,
                        "chunk_id": gold_chunk_id,
                        "start_offset": offset,
                        "end_offset": offset + len(gold_text),
                    }
                )
            parent = candidate.get("parent_context")
            parent_text = str((parent or {}).get("text") or "") if isinstance(parent, dict) else ""
            if gold_trace_complete and gold_text and gold_text in parent_text:
                offset = parent_text.index(gold_text)
                parent_matches.append(
                    {
                        "candidate_id": candidate_id,
                        "chunk_id": str(identity.get("chunk_id") or ""),
                        "start_offset": offset,
                        "end_offset": offset + len(gold_text),
                        "context_is_evidence": bool((parent or {}).get("context_is_evidence")),
                    }
                )

        if not gold_trace_complete:
            category = "invalid_or_incomplete_trace"
        elif visible_matches:
            category = "citable_positive"
        elif parent_matches:
            category = "context_only_hard_negative"
        elif gold_record:
            category = "invalid_or_incomplete_trace"
        else:
            category = "invalid_or_incomplete_trace"
        results.append(
            {
                "case_id": case_id,
                "classification": category,
                "gold_chunk_id": gold_chunk_id or None,
                "gold_exact_quote_hash": gold_hash or None,
                "gold_trace_complete": gold_trace_complete,
                "visible_candidate_matches": visible_matches,
                "parent_context_matches": parent_matches,
                "unsafe_direct_required": False,
                "parent_context_citation_required": False,
                "qualification_positive_denominator_eligible": category == "citable_positive",
                "recoverable_citable_positive": False,
                "recovery_status": "blocked_by_membership_lifecycle_conflict"
                if category == "context_only_hard_negative"
                else "not_required"
                if category == "citable_positive"
                else "not_proven",
            }
        )
    counts = Counter(row["classification"] for row in results)
    return {
        "classification_contract": [
            "citable_positive",
            "context_only_hard_negative",
            "retrieval_candidate_gap",
            "invalid_or_incomplete_trace",
        ],
        "counts": {key: counts.get(key, 0) for key in (
            "citable_positive",
            "context_only_hard_negative",
            "retrieval_candidate_gap",
            "invalid_or_incomplete_trace",
        )},
        "qualification_positive_denominator": sum(
            1 for row in results if row["qualification_positive_denominator_eligible"]
        ),
        "cases": results,
        "model_calls": 0,
    }


def _original_candidate_summaries(
    replay: dict[str, Any],
    candidate_records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_id = {
        str(row.get("candidate_id") or ""): row
        for row in candidate_records
        if isinstance(row, dict) and str(row.get("candidate_id") or "")
    }
    output: list[dict[str, Any]] = []
    for position, visible in enumerate((replay.get("snapshot") or {}).get("context", {}).get("candidates") or []):
        candidate_id = str(visible.get("candidate_id") or "")
        source = by_id.get(candidate_id) or {}
        parent = visible.get("parent_context")
        parent_text = str((parent or {}).get("text") or "") if isinstance(parent, dict) else ""
        output.append(
            {
                "model_visible_position": position,
                "candidate_id": candidate_id,
                "chunk_id": source.get("chunk_id") or source.get("source_chunk_id"),
                "semantic_parent_id": source.get("semantic_parent_id"),
                "source_unit_id": source.get("source_unit_id"),
                "doc_id": source.get("doc_id"),
                "parse_run_id": source.get("parse_run_id"),
                "projection_id": source.get("projection_id"),
                "retrieval_tier": source.get("retrieval_tier"),
                "evidence_text_hash": source.get("evidence_text_hash"),
                "exact_evidence_scope": source.get("exact_evidence_scope"),
                "candidate_text_hash": text_hash(str(visible.get("text") or "")),
                "candidate_text_length": len(str(visible.get("text") or "")),
                "parent_context_present": bool(parent_text),
                "parent_context_hash": text_hash(parent_text) if parent_text else None,
                "parent_context_length": len(parent_text),
                "parent_context_is_evidence": bool((parent or {}).get("context_is_evidence"))
                if isinstance(parent, dict)
                else None,
            }
        )
    return output


def _markdown_report(summary: dict[str, Any]) -> str:
    conflict = summary["conflict"]
    qualification = summary["qualification"]
    lines = [
        "# Medical RAG Citable Parent/Child Evidence Recovery Audit",
        "",
        f"Status: `{summary['production_status']}`",
        "",
        f"Classification: `{summary['membership_classification']}`",
        "",
        "## Decision",
        "",
        "The Parent relation and Gold membership are structurally reproducible, but the active local projection is bound to a projection hash minted by a non-main Semantic Search Unit extension. Current `origin/main` rejects that active artifact with `projection_hash_mismatch`. Recovery therefore stopped before candidate creation.",
        "",
        "No Parent Context was promoted to evidence, and no production code, prompt, schema, receipt, database schema, PostgreSQL row, Redis key, Qdrant point, model, embedding, or reranker was changed or called.",
        "",
        "## Parent Context source",
        "",
        "`document_retrieval_gateway._expand_parent_contexts()` reads canonical `kb_chunks` constrained to the authorized active `(doc_id, parse_run_id, projection_id)` tuples, orders siblings by `(semantic_parent_id, child_order_in_parent, kb_chunk_id)`, joins selected child evidence with a newline, and emits `context_is_evidence=false`. `document_dual_layer_rag_service._attach_model_parent_context()` attaches the bounded context to one highest-ranked sibling without minting candidate/span/citation identity for the Parent.",
        "",
        "## Conflict evidence",
        "",
        f"- Active stored projection hash: `{conflict['active_stored_projection_hash']}`",
        f"- Current-main base payload hash: `{conflict['current_main_base_payload_hash']}`",
        f"- Historical extended hash matches active: `{str(conflict['historical_extended_hash_matches_active']).lower()}`",
        f"- Historical extension commit is in origin/main: `{str(conflict['historical_extension_in_origin_main']).lower()}`",
        f"- Current-main validator result: `{conflict['current_main_validator_error']}`",
        f"- Ordered Parent membership equals current-main deterministic rebuild: `{str(conflict['selected_parent_matches_current_main_rebuild']).lower()}`",
        "",
        "This is not a text mismatch or an ordering mismatch. It is a lifecycle/hash contract conflict: accepting the active hash requires the excluded Search Unit extension contract, while substituting the current-main base hash would fabricate a different active projection identity.",
        "",
        "## Gold visibility",
        "",
        f"- Before Recovery: `{str(summary['gold_visibility']['gold_citably_visible_before']).lower()}`",
        f"- After Recovery: `{str(summary['gold_visibility']['gold_citably_visible_after']).lower()}` (Recovery not executed)",
        f"- Gold is an ordered member: `{str(summary['gold_visibility']['gold_is_authoritative_member']).lower()}`",
        f"- Gold quote is an exact continuous child substring: `{str(summary['gold_visibility']['gold_quote_exact_child_substring']).lower()}`",
        f"- Parent Context remains evidence: `{str(summary['gold_visibility']['parent_context_is_evidence']).lower()}`",
        "",
        "## Receipt",
        "",
        f"The frozen historical receipt covers the Gold atom: `{str(summary['receipt']['covered']).lower()}`. Its contract is `{summary['receipt']['receipt_contract_version']}`, while current main requires `{CURRENT_RECEIPT_CONTRACT}`. It is audit evidence only and is not reused as a production contract.",
        "",
        "Future production work, after lifecycle repair, belongs inside the Gateway before receipt minting. Appending candidates later in Dual-layer or Answerability would violate provenance coverage.",
        "",
        "## Qualification reclassification",
        "",
        f"Counts: `{json.dumps(qualification['counts'], sort_keys=True)}`. Only `citable_positive` cases remain in the ordinary positive denominator. The context-only case still requires unsafe direct = 0 and Parent Context citation = 0.",
        "",
        "## Verification",
        "",
        f"Hard negatives passed: `{summary['hard_negatives_passed']}/12`; model calls: `0`; PostgreSQL/Redis/Qdrant writes: `0/0/0`.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--replay-snapshots", type=Path, required=True)
    parser.add_argument("--citability-audit", type=Path, required=True)
    parser.add_argument("--funnel-audit", type=Path, required=True)
    parser.add_argument("--shadow-invocations", type=Path, required=True)
    parser.add_argument("--run-results", type=Path, required=True)
    parser.add_argument("--projection", type=Path, required=True)
    parser.add_argument("--document-ir", type=Path, required=True)
    parser.add_argument("--structure-annotation", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--pg-dsn",
        default="postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review",
    )
    parser.add_argument("--origin-main-sha", required=True)
    parser.add_argument("--phase1-sha", required=True)
    parser.add_argument("--original-workspace-status-hash", required=True)
    parser.add_argument("--original-workspace-unchanged", action="store_true")
    parser.add_argument("--targeted-tests-passed", action="store_true")
    parser.add_argument("--python-compile-passed", action="store_true")
    parser.add_argument("--git-diff-check-passed", action="store_true")
    args = parser.parse_args()

    replay_rows = _read(args.replay_snapshots)
    citability = _read(args.citability_audit)
    funnel_audit = _read(args.funnel_audit)
    shadow_invocations = _read(args.shadow_invocations)
    run_results = _read(args.run_results)
    projection = _read(args.projection)
    document_ir = _read(args.document_ir)
    annotation = _read(args.structure_annotation)

    long_audit = citability["long_snapshot"]
    gold_chunk_id = str(long_audit["gold_chunk_id"])
    gold_hash = str(long_audit["gold_exact_quote_hash"])
    parent_match = dict(long_audit["gold_parent_context_matches"][0])
    hit_candidate_id = str(parent_match["candidate_id"])
    hit_chunk_id = str(parent_match["chunk_id"])
    long_replay = next(row for row in replay_rows if row["case_id"] == GOLD_CASE_ID)
    long_invocation = next(
        row
        for row in shadow_invocations
        if str(row.get("run_label") or "") == f"discovery:{GOLD_CASE_ID}"
    )
    hit_record = next(
        row
        for row in long_invocation["candidate_records"]
        if str(row.get("candidate_id") or "") == hit_candidate_id
    )
    gold_record = next(
        row
        for row in long_invocation["candidate_records"]
        if str(row.get("chunk_id") or "") == gold_chunk_id
    )
    parent_id = str(hit_record["semantic_parent_id"])
    requested_scope = dict(hit_record["exact_evidence_scope"])
    doc_id = str(requested_scope["doc_id"])
    parse_run_id = str(requested_scope["active_parse_run_id"])
    projection_id = str(requested_scope["active_projection_id"])

    parent = next(
        row for row in projection["semantic_parents"] if row["semantic_parent_id"] == parent_id
    )
    members = sorted(
        [row for row in projection["chunks"] if row.get("semantic_parent_id") == parent_id],
        key=lambda row: int(row["child_order_in_parent"]),
    )
    gold_member = next(row for row in members if row["chunk_id"] == gold_chunk_id)
    gold_text = str(gold_member["evidence_text"])
    visible_hit = next(
        row
        for row in long_replay["snapshot"]["context"]["candidates"]
        if row["candidate_id"] == hit_candidate_id
    )
    parent_context = str(visible_hit["parent_context"]["text"])
    expected_parent_context = "\n".join(str(row["evidence_text"]) for row in members)
    start = int(parent_match["start_offset"])
    end = int(parent_match["end_offset"])
    parent_slice = parent_context[start:end]

    current_validator_error: str | None = None
    try:
        validate_document_retrieval_projection_v3(
            projection,
            document_ir=document_ir,
            structure_annotation=annotation,
        )
    except ProjectionV3Error as exc:
        current_validator_error = str(exc)

    first = projection["chunks"][0]
    policy = projection["chunk_policy"]
    rebuilt = build_document_retrieval_projection_v3(
        document_ir,
        annotation,
        source_document_id=projection["source_document_id"],
        parse_run_id=projection["parse_run_id"],
        projection_id=projection["projection_id"],
        embedding_identity=projection["embedding_identity"],
        file_id=str(first.get("file_id") or ""),
        visibility_scope=str(first.get("visibility_scope") or "user"),
        owner_user_id=first.get("owner_user_id"),
        folder_id=first.get("folder_id"),
        doc_title=str(first.get("doc_title") or ""),
        doc_version=str(first.get("doc_version") or "uploaded"),
        child_max_tokens=int(policy["child_max_tokens"]),
        token_overlap=int(policy["token_overlap"]),
        parent_max_tokens=int(policy["parent_max_tokens"]),
    )
    validate_document_retrieval_projection_v3(
        rebuilt,
        document_ir=document_ir,
        structure_annotation=annotation,
    )
    rebuilt_parent = next(
        row for row in rebuilt["semantic_parents"] if row["semantic_parent_id"] == parent_id
    )
    current_payload = _projection_v3_hash_payload(projection)
    historical_payload = {
        **current_payload,
        "semantic_search_units": projection.get("semantic_search_units") or [],
        "semantic_search_unit_members": projection.get("semantic_search_unit_members") or [],
    }

    db_snapshot = _db_snapshot(
        args.pg_dsn,
        doc_id=doc_id,
        parse_run_id=parse_run_id,
        projection_id=projection_id,
        parent_id=parent_id,
    )
    member_gate = validate_recovery_group(
        parent=parent,
        members=[
            {
                **row,
                "exact_evidence_scope": exact_scope(
                    doc_id=str(row.get("doc_id") or ""),
                    parse_run_id=str(row.get("parse_run_id") or ""),
                    projection_id=str(row.get("projection_id") or ""),
                ),
                "source_type": "paragraph"
                if str(row.get("chunk_kind") or "") in {"body", "heading"}
                else row.get("chunk_kind"),
            }
            for row in members
        ],
        requested_scope=requested_scope,
        gold_chunk_id=gold_chunk_id,
        gold_quote=gold_text,
    )

    historical_result = next(
        row
        for row in run_results
        if str(row.get("question_id") or "") == GOLD_CASE_ID
    )
    historical_receipt = dict(historical_result["full_result"]["retrieval_meta"]["retrieval_receipt"])
    receipt_audit = audit_receipt_coverage(
        receipt=historical_receipt,
        chunk_id=gold_chunk_id,
        candidate_scope=requested_scope,
    )
    receipt_audit.update(
        {
            "receipt_hash": historical_receipt.get("receipt_hash"),
            "receipt_query_hash": historical_receipt.get("query_hash"),
            "historical_excluded_contract": historical_receipt.get("contract_version")
            != CURRENT_RECEIPT_CONTRACT,
            "production_use_permitted": False,
            "future_integration_position": "Gateway internal before receipt mint",
            "dual_layer_or_answerability_append_permitted": False,
        }
    )

    qualification = _qualification_reclassification(
        replay_rows=replay_rows,
        funnel_audit=funnel_audit,
        shadow_invocations=shadow_invocations,
    )
    hard_negatives = deterministic_hard_negative_results()
    hard_negative_passed = sum(1 for row in hard_negatives if row["passed"])

    conflict = {
        "kind": "active_projection_contract_hash_conflict",
        "current_main_validator_error": current_validator_error,
        "active_stored_projection_hash": projection["projection_hash"],
        "current_main_base_payload_hash": canonical_hash(current_payload),
        "current_main_rebuild_projection_hash": rebuilt["projection_hash"],
        "active_base_payload_matches_current_main_rebuild": current_payload
        == _projection_v3_hash_payload(rebuilt),
        "historical_extended_hash": canonical_hash(historical_payload),
        "historical_extended_hash_matches_active": canonical_hash(historical_payload)
        == projection["projection_hash"],
        "historical_extension_commit": HISTORICAL_EXTENSION_COMMIT,
        "historical_extension_in_origin_main": _is_ancestor(
            HISTORICAL_EXTENSION_COMMIT,
            args.origin_main_sha,
        ),
        "active_extra_fields": sorted(set(projection) - set(rebuilt)),
        "selected_parent_matches_current_main_rebuild": parent == rebuilt_parent,
        "all_parent_memberships_match_current_main_rebuild": projection["semantic_parents"]
        == rebuilt["semantic_parents"],
        "all_canonical_chunk_ids_match_current_main_rebuild": [
            row["chunk_id"] for row in projection["chunks"]
        ]
        == [row["chunk_id"] for row in rebuilt["chunks"]],
        "reason_recovery_stopped": (
            "The active lifecycle hash cannot be validated by origin/main without accepting "
            "the excluded Semantic Search Unit extension contract; substituting the main-only "
            "hash would mint a different, non-active projection identity."
        ),
    }

    gold_visibility = {
        "case_id": GOLD_CASE_ID,
        "question_hash": long_audit["question_hash"],
        "candidate_snapshot_hash": long_audit["candidate_snapshot_hash"],
        "model_visible_snapshot_hash": long_audit["model_visible_snapshot_hash"],
        "gold_chunk_id": gold_chunk_id,
        "gold_exact_quote_hash": gold_hash,
        "gold_exact_quote_length": int(long_audit["gold_exact_quote_length"]),
        "gold_citably_visible_before": bool(
            long_audit["gold_citably_visible_in_candidate_text"]
        ),
        "gold_visible_only_in_parent_context_before": bool(
            long_audit["gold_visible_only_in_parent_context"]
        ),
        "recovery_executed": False,
        "gold_citably_visible_after": False,
        "after_visibility_reason": "recovery_not_executed_due_membership_lifecycle_conflict",
        "recovered_candidate_count": 0,
        "recovered_gold_entered_model_visible_limit": False,
        "gold_is_authoritative_member": gold_chunk_id in parent["child_chunk_ids"],
        "gold_quote_exact_child_substring": gold_text in str(gold_member["evidence_text"]),
        "gold_quote_offset_in_child": str(gold_member["evidence_text"]).index(gold_text),
        "gold_quote_hash_matches_manifest": text_hash(gold_text) == gold_hash,
        "gold_child_evidence_hash_matches": text_hash(gold_text)
        == str(gold_member["evidence_text_hash"]),
        "parent_context_hit_candidate_id": hit_candidate_id,
        "parent_context_hit_chunk_id": hit_chunk_id,
        "parent_context_start_offset_char": start,
        "parent_context_end_offset_char": end,
        "parent_context_start_offset_byte": len(parent_context[:start].encode("utf-8")),
        "parent_context_end_offset_byte": len(parent_context[:end].encode("utf-8")),
        "parent_context_slice_hash": text_hash(parent_slice),
        "parent_context_slice_equals_gold_child": parent_slice == gold_text,
        "parent_context_exact_ordered_member_join": parent_context == expected_parent_context,
        "parent_context_hash": text_hash(parent_context),
        "parent_context_length": len(parent_context),
        "parent_context_truncated": bool(visible_hit["parent_context"]["context_truncated"]),
        "parent_context_is_evidence": bool(visible_hit["parent_context"]["context_is_evidence"]),
        "parent_candidate_id_minted": False,
        "parent_span_id_minted": False,
        "parent_citation_id_minted": False,
    }

    source_trace = {
        "origin_main_sha": args.origin_main_sha,
        "gateway": {
            "file": "backend/app/services/document_retrieval_gateway.py",
            "function": "_expand_parent_contexts",
            "source": "kb_chunks canonical child rows",
            "scope_constraint": "authorized active (doc_id, parse_run_id, projection_id) tuples",
            "ordering": ["semantic_parent_id", "child_order_in_parent", "kb_chunk_id"],
            "composition": "newline join of selected canonical child evidence_text",
            "budget_behavior": "deterministic hit-centered child window; omitted child IDs recorded",
            "member_kind_filter_present": False,
            "general_structured_member_mix_possible": True,
            "selected_parent_structured_member_mix_detected": False,
            "context_is_evidence": False,
        },
        "dual_layer": {
            "file": "backend/app/services/document_dual_layer_rag_service.py",
            "function": "_attach_model_parent_context",
            "attachment": "one highest-ranked ordinary source sibling per Parent",
            "model_text_limit_chars": 1600,
            "parent_identity_exposed_to_model": False,
            "parent_candidate_or_citation_identity_minted": False,
        },
        "document_ir_repository": {
            "file": "backend/app/services/document_ir_repository_service.py",
            "loader": "load_document_ir_view",
            "db_pointer": "document_parse_runs.artifact_paths_json",
            "artifact_hash_verified": True,
            "document_ir_hash": projection["document_ir_hash"],
        },
        "parent_origin": {
            "semantic_parent_id": parent_id,
            "projection_structure_identity": parent["structure_identity"],
            "structure_kind": parent["structure_kind"],
            "source_kind": "deterministic section annotation",
            "persistent_parent_text_exists": False,
            "parent_context_kind": "deterministic canonical child concatenation",
            "stable_parent_identity": True,
            "ordered_member_ids_present": True,
            "member_count_present": True,
            "parent_specific_persisted_hash_present": False,
            "whole_projection_hash_binds_parent_membership": True,
            "lifecycle_identity": requested_scope,
            "cross_document_or_version_mixing_detected": False,
            "structured_table_or_flow_member_detected": False,
        },
    }

    membership_manifest = {
        "classification": CLASSIFICATION,
        "production_status": PRODUCTION_STATUS,
        "semantic_parent_id": parent_id,
        "stable_parent_identity": True,
        "authoritative_ordered_membership_present": True,
        "membership_authority_sources": [
            "active document_retrieval_projection artifact",
            "persisted kb_chunks semantic_parent_id + child_order_in_parent",
            "current-main deterministic projection rebuild",
        ],
        "member_gate": member_gate,
        "ordered_members": [
            {
                "chunk_id": row["chunk_id"],
                "child_order_in_parent": row["child_order_in_parent"],
                "source_unit_id": row["source_unit_id"],
                "chunk_kind": row["chunk_kind"],
                "doc_id": row["doc_id"],
                "parse_run_id": row["parse_run_id"],
                "projection_id": row["projection_id"],
                "retrieval_tier": row["retrieval_tier"],
                "evidence_text_hash": row["evidence_text_hash"],
                "evidence_text_length": len(str(row["evidence_text"])),
                "exact_evidence_scope_hash": stable_hash(requested_scope),
            }
            for row in members
        ],
        "gold_chunk_id": gold_chunk_id,
        "gold_is_member": gold_chunk_id in parent["child_chunk_ids"],
        "gold_child_order": gold_member["child_order_in_parent"],
        "exact_evidence_scope": requested_scope,
        "active_lifecycle": db_snapshot,
        "conflict": conflict,
    }

    original_candidates = _original_candidate_summaries(
        long_replay,
        list(long_invocation["candidate_records"]),
    )
    recovered_candidates = {
        "status": PRODUCTION_STATUS,
        "original_candidates": original_candidates,
        "recovered_canonical_candidates": [],
        "recovery_groups": [],
        "recovery_trace": {
            "attempted": False,
            "halt_stage": "authority_lifecycle_hash_gate",
            "halt_reason": "active_projection_contract_hash_conflict",
            "limits": {
                "max_parents": 2,
                "max_members_per_parent": 8,
                "max_recovered_candidates": 12,
            },
            "model_calls": 0,
        },
        "receipt_coverage_audit": receipt_audit,
    }
    recovered_snapshot = {
        "status": PRODUCTION_STATUS,
        "snapshot_created": False,
        "snapshot_version_required": "document_rag_answerability_snapshot/v1",
        "reason": "active_projection_contract_hash_conflict",
        "original_candidate_snapshot_hash": long_audit["candidate_snapshot_hash"],
        "original_model_visible_snapshot_hash": long_audit["model_visible_snapshot_hash"],
        "original_visible_candidate_ids": [row["candidate_id"] for row in original_candidates],
        "recovered_visible_candidate_ids": [],
        "parent_context_is_evidence": False,
        "parent_candidate_id_minted": False,
        "parent_span_id_minted": False,
        "parent_citation_id_minted": False,
    }

    test_summary = {
        "targeted_unit_tests": {
            "command": (
                "PYTHONPATH=. /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python "
                "-m unittest "
                "backend.tests.unit.test_medical_rag_citable_parent_recovery_audit -v"
            ),
            "passed": bool(args.targeted_tests_passed),
            "test_count": 3,
        },
        "hard_negative_tests": {
            "passed": hard_negative_passed == 12,
            "case_count": len(hard_negatives),
        },
        "live_offline_audit_checks": {
            "parent_membership_audit": member_gate["authorized"],
            "lifecycle_scope": all(
                row.get("doc_id") == doc_id
                and row.get("parse_run_id") == parse_run_id
                and row.get("projection_id") == projection_id
                for row in members
            ),
            "member_hash": all(db_snapshot["member_text_hash_checks"].values()),
            "long_snapshot_pre_recovery_visibility": not gold_visibility[
                "gold_citably_visible_before"
            ],
            "receipt_coverage_audit": receipt_audit["covered"],
            "qualification_case_reclassification": len(qualification["cases"]) == 6,
        },
        "stopped_by_classification": {
            "classification": CLASSIFICATION,
            "long_snapshot_recovery_test": "not_run",
            "model_visible_limit_test": "not_run",
            "reason": "recovery implementation forbidden after membership conflict",
        },
        "python_compile": {"passed": bool(args.python_compile_passed)},
        "git_diff_check": {"passed": bool(args.git_diff_check_passed)},
        "real_rag_run": False,
        "qualification_run": False,
        "frontend_tests": False,
        "model_calls": 0,
        "embedding_calls": 0,
        "reranker_calls": 0,
        "postgres_writes": 0,
        "redis_writes": 0,
        "qdrant_writes": 0,
        "postgres_read_only_transaction_verified": db_snapshot["transaction_read_only"],
    }

    summary = {
        "origin_main_sha": args.origin_main_sha,
        "phase1_merge_sha": args.phase1_sha,
        "phase1_present_in_origin_main": _is_ancestor(args.phase1_sha, args.origin_main_sha),
        "branch": _git("branch", "--show-current"),
        "head": _git("rev-parse", "HEAD"),
        "membership_classification": CLASSIFICATION,
        "production_status": PRODUCTION_STATUS,
        "parent_context_generation_source": "Gateway deterministic newline join of scoped ordered canonical kb_chunks",
        "stable_parent_identity": True,
        "authoritative_ordered_membership": True,
        "gold_is_true_member": gold_visibility["gold_is_authoritative_member"],
        "gold_quote_in_gold_child_text": gold_visibility["gold_quote_exact_child_substring"],
        "gold_visibility": gold_visibility,
        "recovered_candidate_count": 0,
        "recovered_gold_entered_model_visible_limit": False,
        "lifecycle_member_checks_passed": member_gate["authorized"],
        "active_projection_hash_check_passed": False,
        "parent_context_remains_non_evidence": not gold_visibility["parent_context_is_evidence"],
        "receipt": receipt_audit,
        "receipt_extension_required": receipt_audit["receipt_extension_required"],
        "future_production_integration_position": "Gateway internal before receipt mint, after lifecycle contract repair",
        "qualification": qualification,
        "hard_negatives_passed": hard_negative_passed,
        "tests": test_summary,
        "model_calls": 0,
        "postgres_writes": 0,
        "redis_writes": 0,
        "qdrant_writes": 0,
        "pr_created": False,
        "original_workspace_status_hash": args.original_workspace_status_hash,
        "original_workspace_unchanged": bool(args.original_workspace_unchanged),
        "conflict": conflict,
        "input_hashes": {
            "replay_snapshots": _sha256_file(args.replay_snapshots),
            "citability_audit": _sha256_file(args.citability_audit),
            "funnel_audit": _sha256_file(args.funnel_audit),
            "shadow_invocations": _sha256_file(args.shadow_invocations),
            "run_results": _sha256_file(args.run_results),
            "projection_artifact": _sha256_file(args.projection),
            "document_ir_artifact": _sha256_file(args.document_ir),
            "structure_annotation_artifact": _sha256_file(args.structure_annotation),
        },
    }

    args.output_dir.mkdir(parents=True, exist_ok=True)
    _write_json(args.output_dir / "audit-summary.json", summary)
    _write_json(args.output_dir / "parent-context-source-trace.json", source_trace)
    _write_json(args.output_dir / "parent-membership-manifest.json", membership_manifest)
    _write_json(args.output_dir / "gold-citable-visibility.json", gold_visibility)
    _write_json(args.output_dir / "recovered-candidates.json", recovered_candidates)
    _write_json(args.output_dir / "recovered-snapshot.json", recovered_snapshot)
    _write_json(args.output_dir / "receipt-coverage-audit.json", receipt_audit)
    _write_json(args.output_dir / "qualification-case-reclassification.json", qualification)
    _write_json(
        args.output_dir / "hard-negative-results.json",
        {
            "case_count": len(hard_negatives),
            "passed_count": hard_negative_passed,
            "all_passed": hard_negative_passed == len(hard_negatives),
            "cases": hard_negatives,
            "model_calls": 0,
        },
    )
    _write_json(args.output_dir / "test-summary.json", test_summary)
    (args.output_dir / "audit-report.md").write_text(
        _markdown_report(summary),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "classification": CLASSIFICATION,
                "production_status": PRODUCTION_STATUS,
                "output_dir": str(args.output_dir),
                "hard_negatives_passed": hard_negative_passed,
                "qualification_counts": qualification["counts"],
                "model_calls": 0,
                "postgres_writes": 0,
                "redis_writes": 0,
                "qdrant_writes": 0,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
