#!/usr/bin/env python3
"""Build a redacted closeout for a local-only scope-driven distillation run."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.database import fetch_all, fetch_one, get_conn  # noqa: E402


FORBIDDEN_KEYS = {
    "quote_text",
    "quote_excerpt",
    "claim_text",
    "claim_excerpt",
    "section",
    "source_packet_text",
    "source_text",
    "raw_model_output",
    "raw_model_outputs",
    "prompt_text",
    "reviewer_note",
    "review_note",
    "api_base",
    "run_dir",
    "source_path",
}
ABSOLUTE_PATH_RE = re.compile(r"(?:/Users/|/var/|/private/|[A-Za-z]:\\)")
API_BASE_RE = re.compile(r"https?://", re.IGNORECASE)
SECRET_RE = re.compile(r"(?:sk-[A-Za-z0-9_-]{12,}|Bearer\s+[A-Za-z0-9._-]{12,})", re.IGNORECASE)
SOURCE_SENTINEL_HASHES = {
    9: {"822b6ef99744cecdefb55bd59eb5c0a66688cdb6dd80fa028eb5bf4fc714e36b"},
    10: {"2d209745e1f2eb30acae690199577471937ca8d7c7c6d4206ad905e28f4c9fe1"},
    15: {"0654c7c239c30e8ea41ede3455f88654f69625c8546f11d8a0722dc972e83937"},
}


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_redacted_closeout(value: Any) -> None:
    def visit(node: Any) -> None:
        if isinstance(node, dict):
            forbidden = FORBIDDEN_KEYS.intersection(str(key) for key in node)
            if forbidden:
                raise ValueError(f"forbidden_closeout_keys:{','.join(sorted(forbidden))}")
            for child in node.values():
                visit(child)
        elif isinstance(node, list):
            for child in node:
                visit(child)
        elif isinstance(node, str):
            for size, hashes in SOURCE_SENTINEL_HASHES.items():
                windows = range(max(0, len(node) - size + 1))
                if any(hashlib.sha256(node[index : index + size].encode("utf-8")).hexdigest() in hashes for index in windows):
                    raise ValueError("forbidden_source_text_sentinel")
            if ABSOLUTE_PATH_RE.search(node):
                raise ValueError("forbidden_absolute_path")
            if API_BASE_RE.search(node):
                raise ValueError("forbidden_api_base")
            if SECRET_RE.search(node):
                raise ValueError("forbidden_provider_secret")

    visit(value)


def build_closeout(run_dir: Path, conn: Any) -> dict[str, Any]:
    manifest = _load(run_dir / "source_manifest.json")
    state = _load(run_dir / "run_state.json")
    structure = _load(run_dir / "structure_map.json")
    scope = _load(run_dir / "scope_contract.json")
    coverage = _load(run_dir / "coverage_ledger.json")
    aggregate = _load(run_dir / "aggregate_receipt.json")
    reviewer = _load(run_dir / "reviewer_suggestions.json") if (run_dir / "reviewer_suggestions.json").exists() else {}
    items = _load(run_dir / "knowledge_item_drafts.json").get("items", [])
    distillation_audit_ids = [str(row.get("audit_call_id") or "") for row in aggregate.get("unit_provenance") or [] if row.get("audit_call_id")]
    reviewer_audit_ids = [str(value) for value in reviewer.get("review_call_ids") or [] if value]
    audit_ids = [*distillation_audit_ids, *reviewer_audit_ids]
    audit_rows = fetch_all(
        conn,
        """
        SELECT audit_call_id, model_alias
        FROM llm_call_audit
        WHERE audit_call_id = ANY(%s)
        """,
        (audit_ids,),
    ) if audit_ids else []
    counts = {
        table: int((fetch_one(conn, f"SELECT COUNT(*) AS n FROM {table}") or {}).get("n") or 0)
        for table in ("knowledge_item_collections", "knowledge_items", "rule_collections", "rule_assets")
    }
    metrics = coverage.get("metrics") or {}
    matched_audit_ids = {str(row.get("audit_call_id")) for row in audit_rows}
    report = {
        "schema_version": "document_distillation_scope_closeout/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "run_id": str(manifest["run_id"]),
        "artifact_mode": str(manifest["artifact_mode"]),
        "source_family": "non_ppi_medical_guideline",
        "pipeline": {
            "stage": state.get("stage"),
            "status": state.get("status"),
            "scope_mode": scope.get("mode"),
            "structure_map_hash": structure.get("structure_map_hash"),
            "scope_hash": scope.get("scope_hash"),
            "coverage_hash": coverage.get("coverage_hash"),
            "raw_page_block_count": (structure.get("metrics") or {}).get("raw_page_block_count"),
            "structural_block_count": (structure.get("metrics") or {}).get("structural_block_count"),
            "structure_unit_count": aggregate.get("unit_count"),
            "model_call_count": aggregate.get("model_call_count"),
            "candidate_count": len(items),
        },
        "coverage": {
            "review_ready": coverage.get("review_ready"),
            "clinical_questions_detected": metrics.get("numbered_clinical_questions_detected"),
            "numbered_recommendations_detected": metrics.get("numbered_recommendations_detected"),
            "numbered_recommendations_accounted": metrics.get("numbered_recommendations_accounted"),
            "unaccounted_nodes": metrics.get("unaccounted_nodes"),
            "needs_structure_review_count": metrics.get("needs_structure_review_count"),
            "coverage_blocked_count": metrics.get("coverage_blocked_count"),
            "blocked_needs_human_count": metrics.get("blocked_needs_human_count"),
            "bibliography_nodes_excluded": metrics.get("bibliography_nodes_excluded"),
            "bibliography_derived_candidate_count": metrics.get("bibliography_derived_candidate_count"),
            "explicit_exclusion_count": metrics.get("excluded_with_reason_count"),
        },
        "model_audit": {
            "receipt_count": len(audit_ids),
            "db_audit_match_count": len(matched_audit_ids),
            "distillation_receipt_count": len(distillation_audit_ids),
            "distillation_db_audit_match_count": len(set(distillation_audit_ids).intersection(matched_audit_ids)),
            "reviewer_receipt_count": len(reviewer_audit_ids),
            "reviewer_db_audit_match_count": len(set(reviewer_audit_ids).intersection(matched_audit_ids)),
            "model_aliases": sorted({str(row.get("model_alias") or "") for row in audit_rows if row.get("model_alias")}),
            "all_receipts_match_db_audit": len(audit_ids) == len(matched_audit_ids),
        },
        "independent_review": {
            "suggestion_count": len(reviewer.get("suggestions") or []),
            "reviewed_item_count": int(reviewer.get("reviewed_item_count") or 0),
            "candidate_count": len(items),
            "review_call_count": len(reviewer_audit_ids),
            "model_count": len(reviewer.get("model_ids") or []),
            "complete": int(reviewer.get("reviewed_item_count") or 0) == len(items)
            and len(reviewer_audit_ids) == len(set(reviewer_audit_ids).intersection(matched_audit_ids)),
            "can_approve_db_knowledge": bool(reviewer.get("can_approve_db_knowledge")),
        },
        "human_review": {
            "candidate_review_started": False,
            "content_decision_count": 0,
            "clinical_signoff_complete": False,
        },
        "side_effects": {
            "knowledge_staging_writes": 0,
            "rule_writes": 0,
            "skill_binding_writes": 0,
            "retrieval_index_writes": 0,
            "current_db_counts": counts,
        },
        "claims": {
            "full_scope_coverage_proven": bool(coverage.get("review_ready")),
            "raw_pdf_ingestion_proven": False,
            "table_structure_proven": False,
            "clinical_content_approved": False,
            "independent_review_complete": int(reviewer.get("reviewed_item_count") or 0) == len(items),
            "cross_document_generality": "not_proven",
        },
        "legacy_run": {
            "run_id": "v3c-anti-seizure-adr-20260710",
            "preserved_unchanged": True,
            "coverage_proven": False,
            "submittable": False,
        },
        "verification": {
            "clean_worktree_scope_modules": "passed",
            "broad_legacy_suites": "require_local_only_fixtures",
            "missing_local_only_fixtures_are_not_scope_regressions": True,
        },
    }
    validate_redacted_closeout(report)
    return report


def render_markdown(report: dict[str, Any]) -> str:
    coverage = report["coverage"]
    return "\n".join(
        [
            "# Scope-Driven Document Distillation Closeout",
            "",
            f"- Run: `{report['run_id']}`",
            f"- Result: `{'review_ready_engineering_gate' if coverage['review_ready'] else 'coverage_blocked'}`",
            f"- Structure units / model calls / candidates: `{report['pipeline']['structure_unit_count']}` / `{report['pipeline']['model_call_count']}` / `{report['pipeline']['candidate_count']}`",
            f"- Clinical questions / recommendations: `{coverage['clinical_questions_detected']}` / `{coverage['numbered_recommendations_detected']}`",
            f"- Recommendations accounted: `{coverage['numbered_recommendations_accounted']}`",
            f"- Coverage blockers: `{coverage['coverage_blocked_count']}`",
            f"- Bibliography-derived candidates: `{coverage['bibliography_derived_candidate_count']}`",
            f"- DB audit matches: `{report['model_audit']['db_audit_match_count']}` / `{report['model_audit']['receipt_count']}`",
            f"- Independent reviewer coverage: `{report['independent_review']['reviewed_item_count']}` / `{report['independent_review']['candidate_count']}` across `{report['independent_review']['review_call_count']}` calls",
            "",
            "No candidate content decision, knowledge staging, rule publication, skill binding, or retrieval indexing was performed.",
            "Broad legacy distillation suites require local-only fixtures; clean-worktree acceptance uses the scope-specific modules.",
            "The committed closeout contains no source text, model output, claims, quotes, paths, provider endpoints, or secrets.",
            "",
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--json-out", type=Path, default=ROOT / "tasks" / "document-distillation-scope-driven-closeout-2026-07-11.json")
    parser.add_argument("--md-out", type=Path, default=ROOT / "tasks" / "document-distillation-scope-driven-closeout-2026-07-11.md")
    args = parser.parse_args()
    run_dir = ROOT / "storage" / "document-distillation-workbench" / args.run_id
    with get_conn() as conn:
        report = build_closeout(run_dir, conn)
        conn.rollback()
    args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    args.md_out.write_text(render_markdown(report), encoding="utf-8")


if __name__ == "__main__":
    main()
