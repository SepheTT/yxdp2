"""Independently savable, re-savable work results for one targeted derivation.

A `document_target_results` row is *not* a version. Many rows may coexist for one
document, each may be overwritten after further review, and none of them is the
document's current 整理结果 — only 合并发布 produces that. Keeping the two apart is
what lets target A be saved, merged and re-saved without expiring target B.

Staleness has exactly one cause: the document's source anchor moved. Legacy rows
use `source_run_id + parse_run_id + document_ir_hash`; canonical rows use
`source_document_id + parse_run_id + document_ir_hash`. No listener watches
for that; every read/save/merge path runs through `resolve_document_target_results`
below, which closes the DB status first and leaves the run manifest sync to a
best-effort post-commit step. A manifest that fails to update cannot resurrect a
stale result, because the next read compares anchors again.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.services.document_distillation_lifecycle_service import (
    get_document,
    resolve_current_source_run,
)
from app.services.document_distillation_pipeline import (
    human_decision_progress,
    load_manifest,
)


SOURCE_ANCHOR_KEYS = (
    "source_document_id",
    "source_run_id",
    "parse_run_id",
    "document_ir_hash",
)


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def canonical_hash(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _target_result_id(document_id: str, run_id: str) -> str:
    digest = hashlib.sha256(f"{document_id}|{run_id}".encode("utf-8")).hexdigest()[:32]
    return f"target_result_{digest}"


def normalized_statement(value: Any) -> str:
    return " ".join(str(value or "").split())


# ─── result payload ──────────────────────────────────────────────────


def _result_item(
    item: dict[str, Any],
    decision: dict[str, Any],
    *,
    parse_run_id: str,
) -> dict[str, Any]:
    """One retained candidate, with its structured evidence anchors.

    Raw model output is deliberately absent: what is stored is the reviewed
    claim, the item's structured identity and the evidence refs the review page
    already proved against the parse run. That is what a later merge needs, and
    it survives run-directory cleanup.
    """
    refs = [ref for ref in item.get("source_refs") or [] if isinstance(ref, dict)]
    revised = str(decision.get("revised_statement_text") or "").strip()
    original = str(item.get("claim_text") or "").strip()
    return {
        "result_item_key": str(item.get("stable_item_key") or ""),
        "workbench_item_id": str(item.get("item_id") or ""),
        "source_record_id": str(item.get("source_record_id") or ""),
        "item_type": str(item.get("item_type") or "other"),
        "claim_text": revised or original,
        "original_claim_text": original,
        "was_edited": bool(revised and revised != original),
        "reviewer_attested_source_support": bool(
            decision.get("reviewer_attested_source_support")
        ),
        "subject": item.get("subject") if isinstance(item.get("subject"), dict) else {},
        "normalized_payload": (
            item.get("normalized_payload")
            if isinstance(item.get("normalized_payload"), dict)
            else {}
        ),
        "condition_expression": (
            item.get("condition_expression")
            if isinstance(item.get("condition_expression"), dict)
            else {}
        ),
        "required_facts": (
            item.get("required_facts") if isinstance(item.get("required_facts"), list) else []
        ),
        "proposed_outlets": [
            str(value)
            for value in item.get("proposed_outlets") or item.get("usage_tags") or []
            if str(value)
        ],
        "page_numbers": sorted(
            {
                int(ref["page_no"])
                for ref in refs
                if ref.get("page_no") is not None
            }
        ),
        "parse_run_id": parse_run_id,
        "source_refs": refs,
        "source_refs_hash": canonical_hash(refs),
    }


def build_result_items(
    run_dir: Path,
    *,
    progress: dict[str, Any],
    parse_run_id: str,
) -> list[dict[str, Any]]:
    aggregate = json.loads((run_dir / "aggregate_artifact.json").read_text(encoding="utf-8"))
    items_by_id = {
        str(item.get("item_id") or ""): item
        for item in aggregate.get("items") or []
        if isinstance(item, dict) and str(item.get("item_id") or "")
    }
    accepted = [
        value
        for value in progress.get("decisions") or []
        if isinstance(value, dict) and str(value.get("action") or "") == "accept"
    ]
    result_items: list[dict[str, Any]] = []
    for decision in accepted:
        item = items_by_id.get(str(decision.get("item_id") or ""))
        if item is None:
            raise ValueError("targeted_candidate_mapping_drift")
        result_items.append(_result_item(item, decision, parse_run_id=parse_run_id))
    if not result_items:
        raise ValueError("target_result_no_retained_items")
    if any(not row["result_item_key"] or not row["claim_text"] for row in result_items):
        raise ValueError("target_result_item_incomplete")
    return sorted(result_items, key=lambda row: (row["result_item_key"], row["workbench_item_id"]))


def result_payload_hash(
    *,
    objective_hash: str,
    scope_hash: str,
    decisions_hash: str,
    source_anchor: dict[str, Any],
    result_items: list[dict[str, Any]],
) -> str:
    return canonical_hash(
        {
            "objective_hash": objective_hash,
            "scope_hash": scope_hash,
            "decisions_hash": decisions_hash,
            "source_anchor": {key: str(source_anchor.get(key) or "") for key in SOURCE_ANCHOR_KEYS},
            "items": result_items,
        }
    )


# ─── reads and the one staleness rule ────────────────────────────────


def target_result_summary(row: dict[str, Any]) -> dict[str, Any]:
    """The only shape a list or detail response may carry.

    `result_items_json` never leaves this module's save/merge callers: the
    document overview and the library activity count must not ship a payload.
    """
    return {
        "target_result_id": str(row["target_result_id"]),
        "target_run_id": str(row["target_run_id"]),
        "document_id": str(row["document_id"]),
        "source_document_id": str(row.get("source_document_id") or "") or None,
        "source_run_id": str(row.get("source_run_id") or "") or None,
        "objective_text": str(row.get("objective_text") or ""),
        "status": str(row.get("status") or "saved"),
        "stale_reason": str(row.get("stale_reason") or "") or None,
        "revision": int(row.get("revision") or 0),
        "accepted_item_count": int(row.get("accepted_item_count") or 0),
        "result_payload_hash": str(row.get("result_payload_hash") or ""),
        "saved_at": str(row.get("saved_at") or ""),
        "updated_at": str(row.get("updated_at") or ""),
    }


def _anchor_matches(row: dict[str, Any], source: dict[str, Any]) -> bool:
    return all(str(row.get(key) or "") == str(source.get(key) or "") for key in SOURCE_ANCHOR_KEYS)


def apply_source_anchor_rule(
    conn: Any,
    *,
    results: list[dict[str, Any]],
    source: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """The one staleness rule, applied wherever target results are read.

    When the source anchor moved, the DB row is closed to ``stale`` inside the
    caller's transaction and its run id is returned so the caller can sync the run
    manifest *after* committing. When the source cannot be resolved at all nothing
    is rewritten: a broken parse is not evidence that a saved result is obsolete,
    and save/merge already fail closed on their own.
    """
    if source is None:
        return list(results), []
    staled_run_ids: list[str] = []
    resolved: list[dict[str, Any]] = []
    now = utc_now_iso()
    for row in results:
        if str(row.get("status") or "") == "saved" and not _anchor_matches(row, source):
            execute(
                conn,
                """UPDATE document_target_results
                   SET status='stale',stale_reason='source_anchor_changed',updated_at=%s
                   WHERE target_result_id=%s""",
                (now, row["target_result_id"]),
            )
            row = {**row, "status": "stale", "stale_reason": "source_anchor_changed", "updated_at": now}
            staled_run_ids.append(str(row["target_run_id"]))
        resolved.append(row)
    return resolved, staled_run_ids


def resolve_document_target_results(
    conn: Any,
    document_id: str,
    *,
    lock: bool = False,
) -> dict[str, Any]:
    """Every saved result for a document, with the anchor rule already applied.

    Returns ``{"source", "results", "staled_run_ids"}``.
    """
    get_document(conn, document_id)
    try:
        source: dict[str, Any] | None = resolve_current_source_run(conn, document_id)
    except ValueError:
        source = None
    rows = fetch_all(
        conn,
        f"""SELECT * FROM document_target_results WHERE document_id=%s
            ORDER BY updated_at DESC,target_result_id{' FOR UPDATE' if lock else ''}""",
        (document_id,),
    )
    resolved, staled_run_ids = apply_source_anchor_rule(conn, results=rows, source=source)
    return {"source": source, "results": resolved, "staled_run_ids": staled_run_ids}


def list_all_target_results(conn: Any) -> dict[str, list[dict[str, Any]]]:
    """Every document's target results in one read, for the cross-document list."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in fetch_all(
        conn,
        "SELECT * FROM document_target_results ORDER BY document_id,updated_at DESC,target_result_id",
    ):
        grouped.setdefault(str(row["document_id"]), []).append(row)
    return grouped


def sync_stale_target_run_manifests(run_ids: list[str], *, document_id: str) -> list[str]:
    """Best-effort, idempotent `source_stale` manifest writes after commit.

    The database status is authoritative. A manifest that cannot be written is
    logged by the caller and nothing else: the next read re-derives staleness
    from the anchors, so a failed write cannot make a stale result usable.
    """
    from app.services.document_targeted_derivation_service import (
        TARGETED_TERMINAL,
        set_targeted_status,
    )

    failed: list[str] = []
    for run_id in dict.fromkeys(run_ids):
        try:
            manifest = load_manifest(
                Path(_run_dir_for_status(run_id))
            )
            if str(manifest.get("targeted_status") or "") in TARGETED_TERMINAL | {"source_stale"}:
                continue
            set_targeted_status(run_id, "source_stale", expected_document_id=document_id)
        except Exception:  # noqa: BLE001 - the DB status already closed this result
            failed.append(run_id)
    return failed


def _run_dir_for_status(run_id: str) -> Path:
    from app.services.document_targeted_derivation_service import _run_dir

    return _run_dir(run_id)


def load_target_result(conn: Any, document_id: str, target_result_id: str, *, lock: bool = False) -> dict[str, Any]:
    row = fetch_one(
        conn,
        f"""SELECT * FROM document_target_results
            WHERE target_result_id=%s{' FOR UPDATE' if lock else ''}""",
        (target_result_id,),
    )
    if not row:
        raise ValueError("target_result_not_found")
    if str(row.get("document_id") or "") != str(document_id):
        raise ValueError("target_result_document_mismatch")
    return row


def result_items_of(row: dict[str, Any]) -> list[dict[str, Any]]:
    items = loads_json(row.get("result_items_json"), [])
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


# ─── save ────────────────────────────────────────────────────────────


def save_target_result(
    conn: Any,
    *,
    document_id: str,
    run_id: str,
    run_dir: Path,
    actor_user_id: str,
    expected_scope_hash: str,
    expected_decisions_hash: str,
    expected_parse_run_id: str,
    expected_coverage_state_hash: str,
    expected_table_asset_hash: str,
    expected_result_revision: int | None,
) -> dict[str, Any]:
    """Write or overwrite this target's one saved result, in one transaction.

    Deliberately does **not** touch the run's `review_pending` status, register a
    version, project into any KB, or call the legacy single-run publish. "已保存"
    is a fact about `document_target_results` and nothing else, which is what
    keeps the target re-openable and re-savable.
    """
    from app.services.document_distillation_publish_service import (
        reviewed_decisions_hash,
        validate_targeted_result_gate,
    )
    from app.services.document_targeted_derivation_service import reviewable_targeted_run

    get_document(conn, document_id, lock=True)
    manifest = load_manifest(run_dir)
    # Proves run_kind, document ownership and `review_pending` in one place.
    reviewable_targeted_run(document_id, run_id)
    governance = manifest.get("document_governance")
    if not isinstance(governance, dict) or str(governance.get("document_id") or "") != document_id:
        raise ValueError("distilled_run_document_mismatch")

    scope = json.loads((run_dir / "scope_contract.json").read_text(encoding="utf-8"))
    scope_hash = str(scope.get("scope_hash") or "")
    if expected_scope_hash != scope_hash:
        raise ValueError("distilled_publish_scope_drift")
    decisions_hash = reviewed_decisions_hash(run_dir, manifest)
    if expected_decisions_hash != decisions_hash:
        raise ValueError("distilled_publish_decision_drift")

    progress = human_decision_progress(run_dir)
    if progress.get("complete") is not True:
        raise ValueError("human_decisions_incomplete")
    accepted_ids = {
        str(value.get("item_id") or "")
        for value in progress.get("decisions") or []
        if isinstance(value, dict) and str(value.get("action") or "") == "accept"
    }
    if not accepted_ids:
        raise ValueError("target_result_no_retained_items")

    # Source anchor must still be the document's current source *now*.
    source = resolve_current_source_run(conn, document_id, lock=False)
    if any(
        str(source.get(key) or "") != str(manifest.get(manifest_key) or "")
        for key, manifest_key in (
            ("source_document_id", "source_document_id"),
            ("source_run_id", "source_run_id"),
            ("parse_run_id", "source_parse_run_id"),
            ("document_ir_hash", "source_document_ir_hash"),
        )
    ):
        raise ValueError("targeted_source_stale")
    if expected_parse_run_id != str(source.get("parse_run_id") or ""):
        raise ValueError("distilled_publish_parse_run_drift")

    # Candidate mapping, table trust, unit ledger and evidence refs: one gate,
    # shared with the legacy publish path so the two cannot drift apart.
    parse_row, _target_coverage, _coverage_hash = validate_targeted_result_gate(
        conn,
        document_id=document_id,
        run_dir=run_dir,
        manifest=manifest,
        progress=progress,
        accepted_workbench_ids=accepted_ids,
    )
    if expected_coverage_state_hash != str(parse_row.get("coverage_state_hash") or ""):
        raise ValueError("distilled_publish_coverage_state_drift")
    if expected_table_asset_hash != str(parse_row.get("table_asset_hash") or ""):
        raise ValueError("distilled_publish_table_asset_drift")

    result_items = build_result_items(
        run_dir, progress=progress, parse_run_id=str(source["parse_run_id"])
    )
    if len(result_items) != len(accepted_ids):
        raise ValueError("targeted_candidate_mapping_drift")
    objective_hash = str(manifest.get("objective_hash") or "")
    payload_hash = result_payload_hash(
        objective_hash=objective_hash,
        scope_hash=scope_hash,
        decisions_hash=decisions_hash,
        source_anchor=source,
        result_items=result_items,
    )

    now = utc_now_iso()
    existing = fetch_one(
        conn,
        "SELECT * FROM document_target_results WHERE target_run_id=%s FOR UPDATE",
        (run_id,),
    )
    if existing and str(existing.get("document_id") or "") != document_id:
        raise ValueError("target_result_document_mismatch")
    if existing is None:
        if expected_result_revision is not None:
            raise ValueError("target_result_conflict")
        target_result_id = _target_result_id(document_id, run_id)
        execute(
            conn,
            """INSERT INTO document_target_results(
                 target_result_id,document_id,target_run_id,objective_text,objective_hash,
                 source_run_id,source_document_id,parse_run_id,document_ir_hash,coverage_state_hash,table_asset_hash,
                 scope_hash,decisions_hash,accepted_item_count,result_items_json,result_payload_hash,
                 status,stale_reason,revision,saved_by,saved_at,created_at,updated_at
               ) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'saved',NULL,1,%s,%s,%s,%s)""",
            (
                target_result_id,
                document_id,
                run_id,
                str(manifest.get("objective_text") or ""),
                objective_hash,
                str(source.get("source_run_id") or "") or None,
                str(source.get("source_document_id") or "") or None,
                str(source["parse_run_id"]),
                str(source["document_ir_hash"]),
                str(parse_row.get("coverage_state_hash") or ""),
                str(parse_row.get("table_asset_hash") or ""),
                scope_hash,
                decisions_hash,
                len(result_items),
                canonical_json(result_items),
                payload_hash,
                actor_user_id,
                now,
                now,
                now,
            ),
        )
        saved = load_target_result(conn, document_id, target_result_id)
        return {**target_result_summary(saved), "already_saved": False}

    if int(existing.get("revision") or 0) != int(expected_result_revision or 0):
        # Someone else saved this target between the page load and this submit.
        raise ValueError("target_result_conflict")
    if str(existing.get("result_payload_hash") or "") == payload_hash and str(existing.get("status") or "") == "saved":
        return {**target_result_summary(existing), "already_saved": True}
    execute(
        conn,
        """UPDATE document_target_results
           SET objective_text=%s,objective_hash=%s,source_run_id=%s,source_document_id=%s,parse_run_id=%s,document_ir_hash=%s,
               coverage_state_hash=%s,table_asset_hash=%s,scope_hash=%s,decisions_hash=%s,
               accepted_item_count=%s,result_items_json=%s,result_payload_hash=%s,
               status='saved',stale_reason=NULL,revision=revision+1,saved_by=%s,saved_at=%s,updated_at=%s
           WHERE target_result_id=%s AND revision=%s""",
        (
            str(manifest.get("objective_text") or ""),
            objective_hash,
            str(source.get("source_run_id") or "") or None,
            str(source.get("source_document_id") or "") or None,
            str(source["parse_run_id"]),
            str(source["document_ir_hash"]),
            str(parse_row.get("coverage_state_hash") or ""),
            str(parse_row.get("table_asset_hash") or ""),
            scope_hash,
            decisions_hash,
            len(result_items),
            canonical_json(result_items),
            payload_hash,
            actor_user_id,
            now,
            now,
            existing["target_result_id"],
            int(existing.get("revision") or 0),
        ),
    )
    saved = load_target_result(conn, document_id, str(existing["target_result_id"]))
    if int(saved.get("revision") or 0) != int(existing.get("revision") or 0) + 1:
        raise ValueError("target_result_conflict")
    return {**target_result_summary(saved), "already_saved": False}
