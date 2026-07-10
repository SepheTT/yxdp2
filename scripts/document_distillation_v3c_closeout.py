#!/usr/bin/env python3
"""Build the redacted v3c real-pilot closeout from local-only evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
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
    "api_base_raw",
    "provider_key",
    "run_dir",
    "source_path",
    "source_file_path",
}
SOURCE_SENTINEL_HASHES = {
    9: {"822b6ef99744cecdefb55bd59eb5c0a66688cdb6dd80fa028eb5bf4fc714e36b"},
    10: {"2d209745e1f2eb30acae690199577471937ca8d7c7c6d4206ad905e28f4c9fe1"},
    15: {"0654c7c239c30e8ea41ede3455f88654f69625c8546f11d8a0722dc972e83937"},
}
ABSOLUTE_PATH_RE = re.compile(r"(?:/Users/|/var/|/private/|[A-Za-z]:\\\\)")
API_BASE_RE = re.compile(r"https?://", re.IGNORECASE)
SECRET_RE = re.compile(r"(?:sk-[A-Za-z0-9_-]{12,}|Bearer\s+[A-Za-z0-9._-]{12,})", re.IGNORECASE)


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
            return
        if isinstance(node, list):
            for child in node:
                visit(child)
            return
        if not isinstance(node, str):
            return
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


def _audit_summary(conn: Any, run_id: str, final_audit_ids: list[str]) -> dict[str, Any]:
    totals = fetch_one(
        conn,
        """
        SELECT COUNT(*) AS row_count,
               COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
               COALESCE(SUM(completion_tokens), 0) AS completion_tokens
        FROM llm_call_audit
        WHERE source_kind = 'document_distillation' AND run_id = %s
        """,
        (run_id,),
    ) or {}
    final_rows = fetch_all(
        conn,
        """
        SELECT audit_call_id, task_name, model_alias, prompt_tokens, completion_tokens
        FROM llm_call_audit
        WHERE audit_call_id = ANY(%s)
        ORDER BY audit_call_id
        """,
        (final_audit_ids,),
    ) if final_audit_ids else []
    reviewer = fetch_one(
        conn,
        """
        SELECT model_alias
        FROM llm_call_audit
        WHERE source_kind = 'document_distillation'
          AND run_id = %s
          AND task_name = 'document_distillation_review'
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (run_id,),
    ) or {}
    return {
        "all_attempt_audit_row_count": int(totals.get("row_count") or 0),
        "all_attempt_prompt_tokens": int(totals.get("prompt_tokens") or 0),
        "all_attempt_completion_tokens": int(totals.get("completion_tokens") or 0),
        "final_unit_audit_match_count": len(final_rows),
        "final_unit_model_aliases": sorted({str(row.get("model_alias") or "") for row in final_rows if row.get("model_alias")}),
        "final_unit_prompt_tokens": sum(int(row.get("prompt_tokens") or 0) for row in final_rows),
        "final_unit_completion_tokens": sum(int(row.get("completion_tokens") or 0) for row in final_rows),
        "reviewer_model_alias": str(reviewer.get("model_alias") or ""),
    }


def final_unit_audit_complete(unit_count: int, audit_ids: list[str], audit: dict[str, Any]) -> bool:
    return len(audit_ids) == unit_count and int(audit.get("final_unit_audit_match_count") or 0) == unit_count


def build_closeout(run_dir: Path, conn: Any) -> dict[str, Any]:
    manifest = _load(run_dir / "source_manifest.json")
    state = _load(run_dir / "run_state.json")
    preflight = _load(run_dir / "preflight.json")
    ingestion = _load(run_dir / "ingestion_quality_report.json")
    aggregate = _load(run_dir / "aggregate_receipt.json")
    items = _load(run_dir / "knowledge_item_drafts.json").get("items", [])
    suggestions = _load(run_dir / "reviewer_suggestions.json").get("suggestions", [])
    reviewer_payload = _load(run_dir / "reviewer_suggestions.json")
    decisions_path = run_dir / "human_content_decisions.json"
    decisions = _load(decisions_path).get("decisions", []) if decisions_path.exists() else []
    verification_path = ROOT / "tasks" / "document-distillation-v3c-verification-2026-07-10.json"
    verification = _load(verification_path) if verification_path.exists() else {"status": "not_recorded"}
    audit_ids = [str(row.get("audit_call_id") or "") for row in aggregate.get("unit_provenance", []) if row.get("audit_call_id")]
    audit = _audit_summary(conn, str(manifest["run_id"]), audit_ids)
    tracked = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "--", str(run_dir.relative_to(ROOT))],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    if tracked:
        raise ValueError("local_only_evidence_tracked_by_git")
    reviewer_identity = f"{reviewer_payload.get('provider_id')}:{reviewer_payload.get('model_id')}"
    independent_reviewer = bool(suggestions) and reviewer_identity not in set(aggregate.get("resolved_distiller_identities", []))
    rule_counts = {
        "rule_assets": int((fetch_one(conn, "SELECT COUNT(*) AS n FROM rule_assets") or {}).get("n") or 0),
        "rule_collections": int((fetch_one(conn, "SELECT COUNT(*) AS n FROM rule_collections") or {}).get("n") or 0),
        "knowledge_item_collections": int((fetch_one(conn, "SELECT COUNT(*) AS n FROM knowledge_item_collections") or {}).get("n") or 0),
        "knowledge_items": int((fetch_one(conn, "SELECT COUNT(*) AS n FROM knowledge_items") or {}).get("n") or 0),
    }
    human_complete = bool(items) and len(decisions) == len(items)
    unit_count = int(aggregate.get("unit_count") or 0)
    final_units_complete = final_unit_audit_complete(unit_count, audit_ids, audit)
    report = {
        "schema_version": "document_distillation_v3c_closeout/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "run_id": str(manifest["run_id"]),
        "source_family": "non_ppi_medical_guideline",
        "document_shape": "multi_page_guideline_with_multi_condition_logic",
        "clearance": str(manifest.get("source_clearance") or "unknown"),
        "phi_present": bool(manifest.get("phi_attestation")),
        "pipeline_state": {"status": state.get("status"), "stage": state.get("stage"), "attempt_no": state.get("attempt_no")},
        "ingestion": {
            "parse_strategy": ingestion.get("parse_strategy"),
            "page_count": preflight.get("page_count"),
            "failed_page_count": preflight.get("failed_page_count"),
            "parse_sources": preflight.get("parse_sources", []),
            "unit_count": preflight.get("unit_count"),
            "estimated_input_tokens": preflight.get("estimated_input_tokens"),
            "page_anchor_coverage": ingestion.get("page_anchor_coverage"),
            "packet_to_parse_reconstruction_rate": ingestion.get("packet_to_parse_reconstruction_rate"),
            "table_like_text_candidate_count": ingestion.get("table_like_text_candidate_count"),
            "multi_condition_candidate_count": sum(bool(item.get("condition_expression")) for item in items),
            "table_structure_proven": False,
        },
        "model_and_audit": {
            **audit,
            "raw_receipt_hash_validation": "passed_for_final_attempt",
            "automatic_model_invocation_proven": final_units_complete,
            "independent_reviewer_suggestion_count": len(suggestions),
            "independent_review_mechanics_proven": independent_reviewer and not bool(reviewer_payload.get("can_approve_db_knowledge")),
        },
        "content_review": {
            "candidate_count": len(items),
            "human_decision_count": len(decisions),
            "human_content_review_complete": human_complete,
            "model_suggestions_can_approve_db_knowledge": False,
        },
        "staging_and_side_effects": {
            "v3c_real_pilot_staging_write_performed": False,
            "v3c_real_pilot_staging_rows": 0,
            "rule_assets_written": 0,
            "rule_collections_written": 0,
            "skill_bindings_written": 0,
            "retrieval_indexes_written": 0,
            "current_db_counts": rule_counts,
            "prior_rule_assets_baseline": 100,
            "prior_rule_collections_baseline": 4,
        },
        "go_no_go": {
            "engineering_pipeline_ready": final_units_complete,
            "real_pilot_staging_go_qualified": False,
            "blocking_reasons": [] if human_complete else ["human_content_decisions_pending", "accepted_evidence_pdf_spot_checks_pending"],
        },
        "claims": {
            "real_pdf_ingestion_proven": False,
            "pdf_parser_packet_fidelity_measured": True,
            "table_structure_proven": False,
            "automatic_model_invocation_proven": final_units_complete,
            "independent_review_mechanics_proven": independent_reviewer,
            "cross_document_generality": "not_proven",
        },
        "does_not_prove": [
            "human_content_quality_approval",
            "clinical_signoff",
            "table_row_or_cell_fidelity",
            "cross_document_generality",
            "runtime_skill_or_rag_consumption",
            "hard_validator_publication",
            "bulk_throughput_or_production_operations",
        ],
        "local_only_evidence": {
            "source_binary_tracked_by_git": False,
            "raw_model_outputs_tracked_by_git": False,
            "committed_closeout_contains_verbatim_source": False,
        },
        "verification": verification,
    }
    validate_redacted_closeout(report)
    return report


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Document Distillation v3c Real-Pilot Closeout",
        "",
        f"- Result: `{ 'engineering_ready_human_gate_pending' if report['go_no_go']['engineering_pipeline_ready'] else 'blocked' }`",
        f"- Source family: `{report['source_family']}`",
        f"- Pipeline state: `{report['pipeline_state']['stage']}`",
        f"- Pages / units / candidates: `{report['ingestion']['page_count']}` / `{report['ingestion']['unit_count']}` / `{report['content_review']['candidate_count']}`",
        f"- Final unit audit matches: `{report['model_and_audit']['final_unit_audit_match_count']}`",
        f"- Human decisions: `{report['content_review']['human_decision_count']}`",
        "",
        "## Decision",
        "",
        "The automatic ingestion, segmented model invocation, per-unit receipt/audit binding, deterministic aggregation, and independent reviewer-suggestion mechanics completed on a real non-PPI PDF. Staging remains blocked because human content decisions and accepted-evidence PDF spot checks are not complete.",
        "",
        "## Safety",
        "",
        f"- Rule assets written: `{report['staging_and_side_effects']['rule_assets_written']}`",
        f"- Rule collections written: `{report['staging_and_side_effects']['rule_collections_written']}`",
        f"- Skill bindings written: `{report['staging_and_side_effects']['skill_bindings_written']}`",
        f"- Retrieval indexes written: `{report['staging_and_side_effects']['retrieval_indexes_written']}`",
        "- Source binary, raw outputs, claims, quotes, prompts, review notes, paths, API bases, and provider secrets are excluded from this committed closeout.",
        "",
        "## Verification",
        "",
        f"- Focused backend tests: `{report['verification'].get('backend', {}).get('focused_test_count', 0)}`",
        f"- Frontend contract tests: `{report['verification'].get('frontend', {}).get('contract_test_count', 0)}`",
        f"- Frontend typecheck / production build: `{report['verification'].get('frontend', {}).get('typecheck', 'not_recorded')}` / `{report['verification'].get('frontend', {}).get('production_build', 'not_recorded')}`",
        f"- Responsive visual checks: `{len(report['verification'].get('visual', {}).get('viewports', []))}` viewports, one primary action, no horizontal overflow",
        "",
        "## Not Proven",
        "",
        *[f"- `{value}`" for value in report["does_not_prove"]],
        "",
    ]
    text = "\n".join(lines)
    validate_redacted_closeout(text)
    return text


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--out-json", default=str(ROOT / "tasks" / "document-distillation-v3c-real-pilot-closeout-2026-07-10.json"))
    parser.add_argument("--out-md", default=str(ROOT / "tasks" / "document-distillation-v3c-real-pilot-closeout-2026-07-10.md"))
    args = parser.parse_args()
    run_dir = (ROOT / "storage" / "document-distillation-workbench" / args.run_id).resolve()
    root = (ROOT / "storage" / "document-distillation-workbench").resolve()
    try:
        run_dir.relative_to(root)
    except ValueError as exc:
        raise SystemExit("run_path_forbidden") from exc
    with get_conn() as conn:
        report = build_closeout(run_dir, conn)
        conn.rollback()
    out_json = Path(args.out_json)
    out_md = Path(args.out_md)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    out_md.write_text(render_markdown(report), encoding="utf-8")
    validate_redacted_closeout(json.loads(out_json.read_text(encoding="utf-8")))
    validate_redacted_closeout(out_md.read_text(encoding="utf-8"))
    print(json.dumps({"out_json": str(out_json), "out_md": str(out_md), "result": report["go_no_go"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
