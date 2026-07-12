#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from app.core.database import fetch_all, get_conn
from app.services.document_grounded_chat_service import build_document_grounded_answer


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURE = ROOT / "backend/tests/fixtures/document_distillation_chat_acceptance_v1.json"
PERSISTENT_ARTIFACTS = (
    "structural_packet.json",
    "structure_map.json",
    "scope_contract.json",
    "coverage_ledger.json",
    "reviewer_decisions.json",
)


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _artifact_hashes(run_dir: Path) -> dict[str, str]:
    return {name: _sha256(run_dir / name) for name in PERSISTENT_ARTIFACTS if (run_dir / name).is_file()}


def _db_fingerprint(conn: Any, collection_id: str) -> str:
    items = fetch_all(
        conn,
        """
        SELECT item_id, review_status, stale, source_refs_hash, updated_at::text
        FROM knowledge_items WHERE collection_id = %s ORDER BY item_id
        """,
        (collection_id,),
    )
    capsules = fetch_all(
        conn,
        """
        SELECT capsule_id, review_status, quote_hash, updated_at::text
        FROM evidence_capsules WHERE collection_id = %s ORDER BY capsule_id
        """,
        (collection_id,),
    )
    payload = json.dumps({"items": items, "capsules": capsules}, ensure_ascii=False, sort_keys=True, default=str)
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _selected_cases(fixture: dict[str, Any], phase: str) -> list[dict[str, Any]]:
    cases = list(fixture.get("cases") or [])
    if phase == "calibration":
        return [row for row in cases if not row.get("holdout")]
    if phase == "holdout":
        return [row for row in cases if row.get("holdout")]
    return cases


def evaluate(run_dir: Path, collection_id: str, fixture: dict[str, Any], *, phase: str) -> dict[str, Any]:
    artifact_before = _artifact_hashes(run_dir)
    results: list[dict[str, Any]] = []
    with get_conn() as conn:
        db_before = _db_fingerprint(conn, collection_id)
        for case in _selected_cases(fixture, phase):
            answer = build_document_grounded_answer(
                conn,
                {"collection_id": collection_id},
                str(case["question"]),
                run_dir,
            )
            actual = str(answer.get("answer_status") or "")
            citations = list(answer.get("knowledge_citations") or [])
            raw_matches = list(answer.get("raw_block_matches") or [])
            actual_item_ids = [str(row.get("item_id") or "") for row in citations if row.get("item_id")]
            expected_item_ids = [str(value) for value in case.get("expected_item_ids") or []]
            item_ids_correct = not expected_item_ids or all(value in actual_item_ids for value in expected_item_ids)
            first_raw = raw_matches[0] if raw_matches else {}
            status_pass = actual == case["expected_status"] and item_ids_correct
            gap_recall_pass = case["expected_status"] == "possible_distillation_gap" and actual == "possible_distillation_gap"
            direct_locator_pass = gap_recall_pass and first_raw.get("locator_quality") == "direct"
            strict_pass = status_pass and (
                case["expected_status"] != "possible_distillation_gap" or direct_locator_pass
            )
            results.append(
                {
                    "case_no": int(case["case_no"]),
                    "holdout": bool(case.get("holdout")),
                    "question": str(case["question"]),
                    "expected_status": str(case["expected_status"]),
                    "actual_status": actual,
                    "expected_item_ids": expected_item_ids,
                    "actual_item_ids": actual_item_ids,
                    "status_pass": status_pass,
                    "gap_recall_pass": gap_recall_pass,
                    "direct_locator_pass": direct_locator_pass,
                    "strict_pass": strict_pass,
                    "first_raw_block_id": str(first_raw.get("block_id") or ""),
                    "first_raw_page": first_raw.get("page_no"),
                    "first_raw_role": str(first_raw.get("source_role") or ""),
                    "first_locator_quality": str(first_raw.get("locator_quality") or ""),
                    "first_match_strength": first_raw.get("match_strength") or {},
                }
            )
        conn.rollback()
        db_after = _db_fingerprint(conn, collection_id)
    artifact_after = _artifact_hashes(run_dir)

    expected_counts = Counter(row["expected_status"] for row in results)
    actual_counts = Counter(row["actual_status"] for row in results)
    approved = [row for row in results if row["expected_status"] == "covered_by_approved_knowledge"]
    gaps = [row for row in results if row["expected_status"] == "possible_distillation_gap"]
    negatives = [row for row in results if row["expected_status"] == "not_found_in_document"]
    metrics = {
        "question_count": len(results),
        "status_pass_count": sum(bool(row["status_pass"]) for row in results),
        "strict_pass_count": sum(bool(row["strict_pass"]) for row in results),
        "approved_pass_count": sum(bool(row["status_pass"]) for row in approved),
        "approved_total": len(approved),
        "gap_recall_count": sum(bool(row["gap_recall_pass"]) for row in gaps),
        "gap_total": len(gaps),
        "direct_locator_count": sum(bool(row["direct_locator_pass"]) for row in gaps),
        "negative_pass_count": sum(bool(row["status_pass"]) for row in negatives),
        "negative_total": len(negatives),
        "expected_status_counts": dict(expected_counts),
        "actual_status_counts": dict(actual_counts),
    }
    thresholds = fixture.get("go_thresholds") or {
        "approved": 6,
        "gap_recall": 16,
        "direct_locator": 14,
        "negatives": 6,
        "strict": 26,
    }
    go_qualified = phase in {"all", "holdout"} and all(
        (
            metrics["approved_pass_count"] == int(thresholds["approved"]),
            metrics["gap_recall_count"] >= int(thresholds["gap_recall"]),
            metrics["direct_locator_count"] >= int(thresholds["direct_locator"]),
            metrics["negative_pass_count"] == int(thresholds["negatives"]),
            metrics["strict_pass_count"] >= int(thresholds["strict"]),
            db_before == db_after,
            artifact_before == artifact_after,
        )
    )
    return {
        "schema_version": "document_distillation_chat_acceptance/v2",
        "date": date.today().isoformat(),
        "phase": phase,
        "run_id": run_dir.name,
        "collection_id": collection_id,
        "holdout_policy": fixture.get("calibration_holdout_policy"),
        "go_thresholds": thresholds,
        "metrics": metrics,
        "go_qualified": go_qualified,
        "knowledge_mutated": db_before != db_after,
        "persistent_artifacts_mutated": artifact_before != artifact_after,
        "artifact_hashes_before": artifact_before,
        "artifact_hashes_after": artifact_after,
        "results": results,
    }


def _write_markdown(path: Path, report: dict[str, Any]) -> None:
    metrics = report["metrics"]
    lines = [
        "# Document Distillation Chat Retrieval Acceptance",
        "",
        f"- Phase: `{report['phase']}`",
        f"- Go qualified: `{str(report['go_qualified']).lower()}`",
        f"- Status pass: `{metrics['status_pass_count']} / {metrics['question_count']}`",
        f"- Strict pass: `{metrics['strict_pass_count']} / {metrics['question_count']}`",
        f"- Approved: `{metrics['approved_pass_count']} / {metrics['approved_total']}`",
        f"- Gap recall: `{metrics['gap_recall_count']} / {metrics['gap_total']}`",
        f"- Direct locator: `{metrics['direct_locator_count']} / {metrics['gap_total']}`",
        f"- Negatives: `{metrics['negative_pass_count']} / {metrics['negative_total']}`",
        f"- Knowledge mutated: `{str(report['knowledge_mutated']).lower()}`",
        f"- Persistent artifacts mutated: `{str(report['persistent_artifacts_mutated']).lower()}`",
        "- Holdout: discipline-based engineering holdout, not blind evaluation",
        "",
        "| # | Expected | Actual | Item | Locator | Strict | Question |",
        "|---:|---|---|---|---|---|---|",
    ]
    for row in report["results"]:
        lines.append(
            f"| {row['case_no']} | {row['expected_status']} | {row['actual_status']} | "
            f"{'yes' if row['status_pass'] else 'no'} | {row['first_locator_quality'] or '-'} | "
            f"{'PASS' if row['strict_pass'] else 'FAIL'} | {row['question']} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--collection-id", required=True)
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--phase", choices=("calibration", "holdout", "all"), default="all")
    parser.add_argument("--out-json", type=Path)
    parser.add_argument("--out-md", type=Path)
    args = parser.parse_args()
    fixture = json.loads(args.fixture.read_text(encoding="utf-8"))
    report = evaluate(args.run_dir.resolve(), args.collection_id, fixture, phase=args.phase)
    if args.out_json:
        args.out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.out_md:
        _write_markdown(args.out_md, report)
    print(json.dumps({"metrics": report["metrics"], "go_qualified": report["go_qualified"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
