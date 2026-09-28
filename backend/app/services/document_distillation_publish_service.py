from __future__ import annotations

from app.services.document_figure_text_access import exclude_figure_text_sql

import hashlib
import json
from pathlib import Path
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.services import document_distillation_workbench as workbench
from app.services.document_distillation_lifecycle_service import (
    activate_version,
    get_document,
    mark_in_review,
    projected_kb_doc_id,
    register_version,
    resolve_current_source_run,
)
from app.services.document_distillation_pipeline import (
    SCOPE_ARTIFACT_MODE,
    human_decision_progress,
    human_decisions_hash,
    load_manifest,
    validate_scope_run,
)
from app.services.document_distillation_skill_projection_service import (
    project_current_version_to_skill_kb,
    stage_version_projection,
)
from app.services.document_parse_orchestrator_service import load_source_coverage_ledger
from app.services.document_targeted_derivation_service import reviewable_targeted_run
from app.services.knowledge_item_service import (
    apply_knowledge_item_review_decisions,
    build_approved_source_grounding_candidates,
    export_knowledge_item_reviewer_pack,
    import_workbench_run_to_knowledge_staging,
)


def _canonical_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def reviewed_decisions_hash(run_dir: Path, manifest: dict[str, Any] | None = None) -> str:
    """The publish gate's `expected_decisions_hash` and the review page's
    snapshot hash are the same fact, so they read from one definition."""
    return human_decisions_hash(run_dir, manifest)


def _coverage_inputs(run_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    scope = json.loads((run_dir / "scope_contract.json").read_text(encoding="utf-8"))
    coverage = json.loads((run_dir / "coverage_ledger.json").read_text(encoding="utf-8"))
    return scope, coverage


def _accepted_workbench_item_ids(progress: dict[str, Any]) -> set[str]:
    return {
        str(value.get("item_id") or "")
        for value in progress.get("decisions") or []
        if isinstance(value, dict)
        and str(value.get("action") or "") == "accept"
        and str(value.get("item_id") or "")
    }


def _validate_db_coverage_gate(
    conn: Any,
    *,
    document_id: str,
    run_id: str,
    manifest: dict[str, Any],
    accepted_workbench_ids: set[str],
    expected_parse_run_id: str | None,
    expected_coverage_state_hash: str | None,
    expected_table_asset_hash: str | None,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    parse_row, ledger = load_source_coverage_ledger(conn, distillation_run_id=run_id, lock=True)
    parse_run_id = str(parse_row.get("parse_run_id") or "")
    bindings = {
        "document_id": (str(parse_row.get("document_id") or ""), document_id),
        "distillation_run_id": (str(parse_row.get("distillation_run_id") or ""), run_id),
        "source_file_id": (str(parse_row.get("source_file_id") or ""), str(manifest.get("source_file_id") or "")),
        "source_file_sha256": (
            str(parse_row.get("source_file_sha256") or ""),
            str(manifest.get("source_file_sha256") or ""),
        ),
    }
    if any(actual != expected or not actual for actual, expected in bindings.values()):
        raise ValueError("distilled_publish_parse_binding_mismatch")
    manifest_parse_run_id = str(manifest.get("parse_run_id") or "")
    if not manifest_parse_run_id or manifest_parse_run_id != parse_run_id:
        raise ValueError("distilled_publish_parse_binding_mismatch")
    file_row = fetch_one(
        conn,
        "SELECT file_sha256 FROM files WHERE file_id=%s",
        (parse_row["source_file_id"],),
    )
    if not file_row or str(file_row.get("file_sha256") or "") != str(parse_row.get("source_file_sha256") or ""):
        raise ValueError("distilled_publish_source_file_drift")
    if str(parse_row.get("parse_status") or "") != "success":
        raise ValueError("distilled_publish_parse_incomplete")
    if expected_parse_run_id is not None and expected_parse_run_id != parse_run_id:
        raise ValueError("distilled_publish_parse_run_drift")
    coverage_state = str(ledger.get("coverage_state_hash") or "")
    table_asset_hash = str(parse_row.get("table_asset_hash") or "")
    if expected_coverage_state_hash is not None and expected_coverage_state_hash != coverage_state:
        raise ValueError("distilled_publish_coverage_state_drift")
    if expected_table_asset_hash is not None and expected_table_asset_hash != table_asset_hash:
        raise ValueError("distilled_publish_table_asset_drift")
    units = list(ledger.get("units") or [])
    if not units:
        raise ValueError("distilled_publish_coverage_empty")
    if ledger.get("coverage_complete") is not True:
        raise ValueError("distilled_publish_coverage_blocked")
    coverage_candidate_ids = {
        str(item_id)
        for unit in units
        if unit.get("coverage_status") == "extracted"
        for item_id in unit.get("candidate_item_ids_json") or []
        if str(item_id)
    }
    if not accepted_workbench_ids.issubset(coverage_candidate_ids):
        raise ValueError("distilled_publish_coverage_item_drift")
    coverage_hash = _canonical_hash(
        {
            "parse_run_id": parse_run_id,
            "coverage_state_hash": coverage_state,
            "coverage_complete": True,
        }
    )
    return parse_row, ledger, coverage_hash


def _approved_item_mapping(conn: Any, collection_id: str) -> tuple[set[str], list[dict[str, Any]]]:
    rows = fetch_all(
        conn,
        """SELECT item_id,subject_json,normalized_payload_json
           FROM knowledge_items
           WHERE collection_id=%s AND review_status='approved' AND stale IS FALSE""",
        (collection_id,),
    )
    mapped: set[str] = set()
    for row in rows:
        payload = loads_json(row.get("normalized_payload_json"), {})
        workbench_payload = payload.get("_workbench") if isinstance(payload, dict) else None
        item_id = str((workbench_payload or {}).get("workbench_item_id") or "")
        if item_id:
            mapped.add(item_id)
    return mapped, rows


def _validate_referenced_tables_confirmed(
    source_coverage: dict[str, Any],
    accepted_workbench_ids: set[str],
) -> None:
    table_units: dict[str, dict[str, Any]] = {}
    referenced_table_ids: set[str] = set()
    for unit in source_coverage.get("units") or []:
        source_ref = unit.get("source_ref") if isinstance(unit.get("source_ref"), dict) else {}
        table_id = str(source_ref.get("table_id") or "")
        if not table_id:
            continue
        if unit.get("unit_type") == "table":
            table_units[table_id] = unit
        candidate_ids = {
            str(item_id)
            for item_id in unit.get("candidate_item_ids_json") or []
            if str(item_id)
        }
        if unit.get("coverage_status") == "extracted" and candidate_ids & accepted_workbench_ids:
            referenced_table_ids.add(table_id)
    for table_id in sorted(referenced_table_ids):
        table_unit = table_units.get(table_id)
        if not table_unit or table_unit.get("spot_check_decision") != "confirmed":
            raise ValueError("distilled_publish_table_unconfirmed")


def _subject_ids(subject: Any, key: str) -> set[str]:
    if not isinstance(subject, dict):
        return set()
    raw = subject.get(key) or []
    if not isinstance(raw, list):
        raw = [raw]
    return {str(value) for value in raw if str(value or "").strip()}


def _version_coverage_summary(conn: Any, version: dict[str, Any] | None, *, item_rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if not version:
        return {"approved_item_count": 0, "drug_ids": [], "population_ids": [], "structured_table_count": None}
    rows = item_rows if item_rows is not None else fetch_all(
        conn,
        """SELECT subject_json FROM knowledge_items
           WHERE collection_id=%s AND review_status='approved' AND stale IS FALSE""",
        (version["collection_id"],),
    )
    drug_ids: set[str] = set()
    population_ids: set[str] = set()
    for row in rows:
        subject = loads_json(row.get("subject_json"), {})
        drug_ids |= _subject_ids(subject, "drug_ids")
        population_ids |= _subject_ids(subject, "population_ids")
    parse_run_id = str(version.get("parse_run_id") or "")
    table_count = None
    if parse_run_id:
        table_count = int(
            (fetch_one(conn, "SELECT COUNT(*) AS n FROM document_tables WHERE parse_run_id=%s", (parse_run_id,)) or {}).get("n")
            or 0
        )
    return {
        "approved_item_count": len(rows),
        "drug_ids": sorted(drug_ids),
        "population_ids": sorted(population_ids),
        "structured_table_count": table_count,
    }


def version_coverage_summary(
    conn: Any,
    version: dict[str, Any] | None,
    *,
    item_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Coverage facts of a version (or a candidate version), for merge preview too."""
    return _version_coverage_summary(conn, version, item_rows=item_rows)


def coverage_regression(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """One definition of "this replacement drops coverage", shared with merge."""
    return _coverage_regression(old, new)


def _coverage_regression(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    reasons: list[str] = []
    if int(new["approved_item_count"]) < int(old["approved_item_count"]):
        reasons.append("approved_item_count_decreased")
    if not set(old["drug_ids"]).issubset(new["drug_ids"]):
        reasons.append("drug_ids_removed")
    if not set(old["population_ids"]).issubset(new["population_ids"]):
        reasons.append("population_ids_removed")
    if old["structured_table_count"] is not None and new["structured_table_count"] is not None:
        if int(new["structured_table_count"]) < int(old["structured_table_count"]):
            reasons.append("structured_table_count_decreased")
    return {"old": old, "new": new, "regression": bool(reasons), "reasons": reasons}


def _targeted_source_ref_valid(
    conn: Any,
    *,
    parse_run_id: str,
    source_run_id: str = "",
    source_document_id: str = "",
    ref: dict[str, Any],
) -> bool:
    if (
        str(ref.get("parse_run_id") or "") != parse_run_id
        or str(ref.get("quote_hash") or "")
        != workbench.quote_hash(str(ref.get("quote_text") or ""))
    ):
        return False
    table_id = str(ref.get("table_id") or "")
    if table_id:
        table = fetch_one(
            conn,
            """SELECT structure_status FROM document_tables
               WHERE parse_run_id=%s AND table_id=%s""",
            (parse_run_id, table_id),
        )
        if not table or str(table.get("structure_status") or "") != "structured":
            return False
        row_id = str(ref.get("row_id") or "")
        cell_ids = [str(value) for value in ref.get("cell_ids") or [] if str(value)]
        if not row_id or not cell_ids:
            return False
        cells = fetch_all(
            conn,
            """SELECT cell_id,header_path_json FROM document_table_cells
               WHERE parse_run_id=%s AND table_id=%s AND row_id=%s
                 AND cell_id = ANY(%s)""",
            (parse_run_id, table_id, row_id, cell_ids),
        )
        if {str(cell.get("cell_id") or "") for cell in cells} != set(cell_ids):
            return False
        expected_paths = (
            ref.get("cell_header_paths")
            if isinstance(ref.get("cell_header_paths"), dict)
            else {}
        )
        if set(expected_paths) != set(cell_ids):
            return False
        for cell in cells:
            actual = loads_json(cell.get("header_path_json"), [])
            if expected_paths.get(str(cell["cell_id"])) != actual:
                return False
        return True
    source_chunk_id = str(ref.get("source_chunk_id") or "")
    if not source_chunk_id:
        return False
    block = fetch_one(
        conn,
        """SELECT block_id FROM document_blocks
           WHERE parse_run_id=%s AND block_id=%s""",
        (parse_run_id, source_chunk_id),
    )
    if block:
        return True
    # Structural scope refs retain the original page block's ``block_id`` in
    # ``document_block_id``.  The database also has a different, internal
    # ``document_block_id`` column, so comparing the artifact value with that
    # column rejects otherwise valid paragraph evidence.
    document_block_id = str(ref.get("document_block_id") or "")
    if document_block_id:
        block = fetch_one(
            conn,
            """SELECT block_id FROM document_blocks
               WHERE parse_run_id=%s AND block_id=%s""",
            (parse_run_id, document_block_id),
        )
        if block:
            return True
    # Older scope artifacts only have paragraph identity. Require an indexed source row.
    from app.retrieval.pg_fts import get_retrieval_chunks_table

    table_name = get_retrieval_chunks_table()
    if source_document_id:
        return bool(
            fetch_one(
                conn,
                f"""SELECT chunk_id FROM {table_name}
                    WHERE doc_id=%s AND run_id=%s AND source_scope='kb'
                      AND {exclude_figure_text_sql("source_ref_json")}
                      AND paragraph_id=%s AND is_searchable IS TRUE
                      AND lifecycle_status='active'
                    LIMIT 1""",
                (source_document_id, parse_run_id, str(ref.get("paragraph_id") or "")),
            )
        )
    return bool(
        fetch_one(
            conn,
            f"""SELECT chunk_id FROM {table_name}
                WHERE run_id=%s AND source_scope='document_source'
                  AND paragraph_id=%s AND is_searchable IS TRUE
                LIMIT 1""",
            (source_run_id, str(ref.get("paragraph_id") or "")),
        )
    )


def _validate_targeted_publish_gate(
    conn: Any,
    *,
    document_id: str,
    derivation_run_id: str,
    run_dir: Path,
    manifest: dict[str, Any],
    progress: dict[str, Any],
    accepted_workbench_ids: set[str],
    require_reviewable: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    source_run_id = str(manifest.get("source_run_id") or "")
    source_document_id = str(manifest.get("source_document_id") or "")
    source_parse_run_id = str(manifest.get("source_parse_run_id") or "")
    source_ir_hash = str(manifest.get("source_document_ir_hash") or "")
    parse_row = fetch_one(
        conn,
        """SELECT * FROM document_parse_runs
           WHERE parse_run_id=%s FOR UPDATE""",
        (source_parse_run_id,),
    )
    parse_owner_matches = bool(parse_row) and (
        str(parse_row.get("source_document_id") or "") == source_document_id
        if source_document_id
        else str(parse_row.get("document_id") or "") == document_id
        and str(parse_row.get("distillation_run_id") or "") == source_run_id
    )
    active_canonical_matches = True
    if source_document_id:
        active = fetch_one(
            conn,
            "SELECT active_parse_run_id FROM kb_documents WHERE doc_id=%s",
            (source_document_id,),
        )
        active_canonical_matches = str((active or {}).get("active_parse_run_id") or "") == source_parse_run_id
    if not parse_row or not parse_owner_matches or not active_canonical_matches or any(
        (
            str(parse_row.get("document_ir_hash") or "") != source_ir_hash,
            str(parse_row.get("parse_status") or "") != "success",
        )
    ):
        raise ValueError("targeted_source_stale")
    file_row = fetch_one(
        conn,
        "SELECT file_sha256 FROM files WHERE file_id=%s",
        (parse_row["source_file_id"],),
    )
    if (
        not file_row
        or str(parse_row.get("source_file_id") or "")
        != str(manifest.get("source_file_id") or "")
        or str(parse_row.get("source_file_sha256") or "")
        != str(manifest.get("source_file_sha256") or "")
        or str(file_row.get("file_sha256") or "")
        != str(parse_row.get("source_file_sha256") or "")
    ):
        raise ValueError("targeted_source_stale")

    scope, coverage = _coverage_inputs(run_dir)
    if (
        scope.get("completeness_policy") != "selected_accounting"
        or coverage.get("scope_hash") != scope.get("scope_hash")
        or coverage.get("review_ready") is not True
    ):
        raise ValueError("targeted_units_incomplete")
    unit_manifest = json.loads((run_dir / "unit_manifest.json").read_text(encoding="utf-8"))
    unit_state = json.loads((run_dir / "targeted_unit_state.json").read_text(encoding="utf-8"))
    units = unit_state.get("units") if isinstance(unit_state.get("units"), dict) else {}
    expected_unit_ids = {
        str(unit.get("unit_id") or "")
        for unit in unit_manifest.get("units") or []
        if str(unit.get("unit_id") or "")
    }
    if not expected_unit_ids or set(units) != expected_unit_ids:
        raise ValueError("targeted_units_incomplete")
    successful = {"completed_with_items", "completed_no_relevant_content"}
    if any(
        (units[unit_id].get("status") not in successful)
        or int(units[unit_id].get("call_count") or 0) > 2
        for unit_id in expected_unit_ids
    ):
        raise ValueError("targeted_units_incomplete")
    if progress.get("complete") is not True or not accepted_workbench_ids:
        raise ValueError("human_decisions_incomplete")
    aggregate = json.loads((run_dir / "aggregate_artifact.json").read_text(encoding="utf-8"))
    aggregate_items = {
        str(item.get("item_id") or ""): item
        for item in aggregate.get("items") or []
        if str(item.get("item_id") or "")
    }
    ledger_item_ids = {
        str(item_id)
        for node in coverage.get("nodes") or []
        if node.get("in_scope")
        for item_id in node.get("candidate_item_ids") or []
        if str(item_id)
    }
    if not accepted_workbench_ids.issubset(set(aggregate_items) & ledger_item_ids):
        raise ValueError("targeted_candidate_mapping_drift")
    for item_id in accepted_workbench_ids:
        refs = aggregate_items[item_id].get("source_refs") or []
        if not refs or not all(
            isinstance(ref, dict)
            and _targeted_source_ref_valid(
                conn,
                parse_run_id=source_parse_run_id,
                source_run_id=source_run_id,
                source_document_id=source_document_id,
                ref=ref,
            )
            for ref in refs
        ):
            raise ValueError("targeted_source_ref_invalid")
    registered = (
        None
        if require_reviewable
        else fetch_one(
            conn,
            """SELECT lifecycle_status FROM distilled_document_versions
               WHERE document_id=%s AND run_id=%s""",
            (document_id, derivation_run_id),
        )
    )
    if not registered or registered.get("lifecycle_status") != "current":
        # Not already the current version, so this run has to prove on its own
        # manifest that it is a `review_pending` target of *this* document. A
        # cancelled, discarded or still-executing run fails closed here, and a
        # second pending target is neither blocked by nor confused with it.
        reviewable_targeted_run(document_id, derivation_run_id)
    coverage_hash = _canonical_hash(
        {
            "source_parse_run_id": source_parse_run_id,
            "source_document_ir_hash": source_ir_hash,
            "target_scope_hash": scope.get("scope_hash"),
            "target_coverage_hash": coverage.get("coverage_hash"),
            "target_unit_state_hash": _canonical_hash(unit_state),
        }
    )
    return parse_row, coverage, coverage_hash


def validate_targeted_result_gate(
    conn: Any,
    *,
    document_id: str,
    run_dir: Path,
    manifest: dict[str, Any],
    progress: dict[str, Any],
    accepted_workbench_ids: set[str],
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """The targeted-side gate, shared by 独立保存 and the legacy single-run publish.

    Saving a target result must prove exactly what publishing one proved about the
    run itself — source anchor, table trust, unit ledger, candidate mapping and
    evidence refs. Duplicating those checks in the save path is how the two would
    drift, so there is one definition and save always requires a reviewable run.
    """
    return _validate_targeted_publish_gate(
        conn,
        document_id=document_id,
        derivation_run_id=run_dir.name,
        run_dir=run_dir,
        manifest=manifest,
        progress=progress,
        accepted_workbench_ids=accepted_workbench_ids,
        require_reviewable=True,
    )


def _persist_targeted_collection_summary(
    conn: Any,
    *,
    collection_id: str,
    manifest: dict[str, Any],
) -> None:
    collection = fetch_one(
        conn,
        "SELECT source_summary_json FROM knowledge_item_collections WHERE collection_id=%s FOR UPDATE",
        (collection_id,),
    )
    if not collection:
        raise ValueError("knowledge_collection_missing")
    summary = loads_json(collection.get("source_summary_json"), {})
    summary.update(
        {
            "run_kind": "targeted_derivation",
            "objective_text": str(manifest.get("objective_text") or ""),
            "objective_hash": str(manifest.get("objective_hash") or ""),
            "source_run_id": str(manifest.get("source_run_id") or ""),
            "source_document_id": str(manifest.get("source_document_id") or ""),
            "source_parse_run_id": str(manifest.get("source_parse_run_id") or ""),
            "source_document_ir_hash": str(
                manifest.get("source_document_ir_hash") or ""
            ),
        }
    )
    execute(
        conn,
        """UPDATE knowledge_item_collections
           SET source_summary_json=%s,updated_at=%s WHERE collection_id=%s""",
        (
            json.dumps(summary, ensure_ascii=False, sort_keys=True),
            utc_now_iso(),
            collection_id,
        ),
    )


def publish_reviewed_distillation_version(
    conn: Any,
    *,
    document_id: str,
    run_dir: Path,
    actor_user_id: str,
    expected_current_version_id: str | None = None,
    expected_scope_hash: str | None = None,
    expected_decisions_hash: str | None = None,
    expected_parse_run_id: str | None = None,
    expected_coverage_state_hash: str | None = None,
    expected_table_asset_hash: str | None = None,
    allow_coverage_regression: bool = False,
    enforce_coverage_regression: bool = True,
) -> dict[str, Any]:
    """Publish one reviewed run and its PG projection in the caller's transaction."""
    document = get_document(conn, document_id, lock=True)
    manifest = load_manifest(run_dir)
    governance = manifest.get("document_governance")
    if not isinstance(governance, dict) or str(governance.get("document_id") or "") != document_id:
        raise ValueError("distilled_run_document_mismatch")
    if manifest.get("artifact_mode") != SCOPE_ARTIFACT_MODE:
        raise ValueError("legacy_coverage_unproven")
    targeted = manifest.get("run_kind") == "targeted_derivation"
    current = fetch_one(
        conn,
        "SELECT * FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current' FOR UPDATE",
        (document_id,),
    )
    current_id = str((current or {}).get("version_id") or "") or None
    if targeted:
        if expected_current_version_id != current_id:
            raise ValueError("current_version_conflict")
        current_source = resolve_current_source_run(conn, document_id, lock=False)
        if any(
            str(current_source.get(current_key) or "")
            != str(manifest.get(manifest_key) or "")
            for current_key, manifest_key in (
                ("source_document_id", "source_document_id"),
                ("source_run_id", "source_run_id"),
                ("parse_run_id", "source_parse_run_id"),
                ("document_ir_hash", "source_document_ir_hash"),
            )
        ):
            raise ValueError("targeted_source_stale")
    scope, file_coverage = _coverage_inputs(run_dir)
    scope_hash = str(scope.get("scope_hash") or "")
    if expected_scope_hash is not None and expected_scope_hash != scope_hash:
        raise ValueError("distilled_publish_scope_drift")
    if file_coverage.get("review_ready") is not True:
        raise ValueError("coverage_not_review_ready")
    progress = human_decision_progress(run_dir)
    if progress.get("complete") is not True or int(progress.get("accepted_count") or 0) <= 0:
        raise ValueError("human_decisions_incomplete")
    accepted_workbench_ids = _accepted_workbench_item_ids(progress)
    if len(accepted_workbench_ids) != int(progress.get("accepted_count") or 0):
        raise ValueError("distilled_publish_accepted_count_mismatch")
    quality = validate_scope_run(run_dir)
    if quality.get("go_qualified") is not True:
        raise ValueError("workbench_pack_not_go_qualified")
    decisions_hash = reviewed_decisions_hash(run_dir, manifest)
    if expected_decisions_hash is not None and expected_decisions_hash != decisions_hash:
        raise ValueError("distilled_publish_decision_drift")
    if targeted:
        parse_row, target_coverage, coverage_hash = _validate_targeted_publish_gate(
            conn,
            document_id=document_id,
            derivation_run_id=run_dir.name,
            run_dir=run_dir,
            manifest=manifest,
            progress=progress,
            accepted_workbench_ids=accepted_workbench_ids,
        )
        source_coverage: dict[str, Any] = {
            "coverage_state_hash": str(parse_row.get("coverage_state_hash") or ""),
            "target_coverage_hash": str(target_coverage.get("coverage_hash") or ""),
        }
    else:
        parse_row, source_coverage, coverage_hash = _validate_db_coverage_gate(
            conn,
            document_id=document_id,
            run_id=run_dir.name,
            manifest=manifest,
            accepted_workbench_ids=accepted_workbench_ids,
            expected_parse_run_id=expected_parse_run_id,
            expected_coverage_state_hash=expected_coverage_state_hash,
            expected_table_asset_hash=expected_table_asset_hash,
        )
    config_hash = _canonical_hash(
        {
            "model_id": manifest.get("model_id"),
            "reviewer_model_id": manifest.get("reviewer_model_id"),
            "prompt_version": manifest.get("prompt_version"),
            "review_prompt_version": manifest.get("review_prompt_version"),
            "parse_strategy": manifest.get("parse_strategy"),
            "decisions_hash": decisions_hash,
        }
    )
    if not targeted and expected_current_version_id is not None and expected_current_version_id != current_id:
        raise ValueError("distilled_version_expected_current_mismatch")
    existing = fetch_one(
        conn,
        "SELECT * FROM distilled_document_versions WHERE document_id=%s AND run_id=%s FOR UPDATE",
        (document_id, run_dir.name),
    )
    if existing:
        if existing.get("lifecycle_status") != "current":
            raise ValueError("distilled_run_already_registered")
        if str(existing.get("distillation_config_hash") or "") != config_hash:
            raise ValueError("distilled_publish_decision_drift")
        if any(
            str(existing.get(key) or "") != expected
            for key, expected in (
                ("parse_run_id", str(parse_row["parse_run_id"])),
                ("coverage_hash", coverage_hash),
                ("table_asset_hash", str(parse_row.get("table_asset_hash") or "")),
            )
        ):
            raise ValueError("distilled_publish_version_drift")
        projection = project_current_version_to_skill_kb(
            conn,
            document_id=document_id,
            version_id=str(existing["version_id"]),
            apply=True,
            defer_semantic=True,
        )
        if projection.get("status") == "failed":
            raise RuntimeError(str(projection.get("error_code") or "distilled_skill_projection_failed"))
        return {
            **projection,
            "document_id": document_id,
            "version_id": existing["version_id"],
            "version_number": existing["version_number"],
            "collection_id": existing["collection_id"],
            "accepted_count": int(progress.get("accepted_count") or 0),
            "decisions_hash": decisions_hash,
            "parse_run_id": parse_row["parse_run_id"],
            "coverage_state_hash": source_coverage["coverage_state_hash"],
            "coverage_hash": coverage_hash,
            "table_asset_hash": parse_row.get("table_asset_hash"),
            "already_applied": True,
            "current": True,
        }

    imported = import_workbench_run_to_knowledge_staging(
        conn,
        run_dir,
        owner_user_id=actor_user_id,
        dry_run=False,
        accepted_subset=True,
    )
    collection_id = str(imported["collection_id"])
    if targeted:
        _persist_targeted_collection_summary(
            conn,
            collection_id=collection_id,
            manifest=manifest,
        )
    pack = export_knowledge_item_reviewer_pack(conn, collection_id)
    items = list(pack.get("items") or [])
    if len(items) != int(progress.get("accepted_count") or 0):
        raise ValueError("distilled_publish_accepted_count_mismatch")
    source_manifest_id = str((pack.get("collection") or {}).get("source_manifest_id") or imported["source_manifest_id"])
    decision_pack = {
        "collection_id": collection_id,
        "source_manifest_id": source_manifest_id,
        "reviewer_user_id": actor_user_id,
        "decisions": [
            {
                "item_id": item["item_id"],
                "decision": "approved",
                "review_note": "Accepted in document content review; support-only.",
                "expected_collection_id": collection_id,
                "expected_source_manifest_id": source_manifest_id,
                "expected_item_hash": (item.get("drift_guard") or {}).get("item_hash"),
                "expected_source_refs_hash": (item.get("drift_guard") or {}).get("source_refs_hash"),
            }
            for item in items
        ],
    }
    review = apply_knowledge_item_review_decisions(conn, decision_pack, dry_run=False)
    if int(review.get("blocked_count") or 0) or int(review.get("applied_count") or 0) != len(items):
        raise ValueError("distilled_publish_knowledge_review_blocked")
    if not build_approved_source_grounding_candidates(conn, collection_id, limit=1):
        raise ValueError("distilled_version_no_consumable_items")
    mapped_ids, approved_rows = _approved_item_mapping(conn, collection_id)
    if mapped_ids != accepted_workbench_ids:
        raise ValueError("distilled_publish_coverage_item_mapping_drift")
    if not targeted:
        _validate_referenced_tables_confirmed(source_coverage, accepted_workbench_ids)

    candidate_version = {
        "collection_id": collection_id,
        "parse_run_id": parse_row["parse_run_id"],
    }
    regression = (
        {
            "old": _version_coverage_summary(conn, current),
            "new": _version_coverage_summary(
                conn,
                candidate_version,
                item_rows=approved_rows,
            ),
            "regression": False,
            "reasons": [],
            "not_applicable": "targeted_derivation",
        }
        if targeted
        else _coverage_regression(
            _version_coverage_summary(conn, current),
            _version_coverage_summary(conn, candidate_version, item_rows=approved_rows),
        )
    )
    if (
        not targeted
        and regression["regression"]
        and enforce_coverage_regression
        and not allow_coverage_regression
    ):
        raise ValueError("distilled_publish_coverage_regression")

    version = register_version(
        conn,
        document_id=document_id,
        run_id=run_dir.name,
        collection_id=collection_id,
        source_manifest_id=source_manifest_id,
        source_file_sha256=str(manifest.get("source_file_sha256") or ""),
        scope_hash=scope_hash,
        parse_run_id=str(parse_row["parse_run_id"]),
        coverage_hash=coverage_hash,
        table_asset_hash=str(parse_row.get("table_asset_hash") or ""),
        distillation_config_hash=config_hash,
        coverage_complete=True,
        structure_blocker_count=0,
        unsupported_table_count=0,
        parent_version_id=str(governance.get("parent_version_id") or "") or current_id,
        created_by=actor_user_id,
        operation_id=f"publish-reviewed:{run_dir.name}:{decisions_hash}",
    )
    version = mark_in_review(conn, document_id, str(version["version_id"]), actor=actor_user_id)
    projection = stage_version_projection(conn, document=document, version=version, searchable=False)
    if projection["projected_kb_doc_id"] != projected_kb_doc_id(str(version["version_id"])):
        raise RuntimeError("distilled_skill_projection_identity_mismatch")
    if int(projection.get("chunk_count") or 0) <= 0 or int(projection.get("asset_count") or 0) != int(projection.get("chunk_count") or 0):
        raise RuntimeError("distilled_skill_projection_verification_failed")
    activated = activate_version(
        conn,
        document_id,
        str(version["version_id"]),
        actor=actor_user_id,
        reason="publish reviewed document knowledge",
        expected_current_version_id=current_id,
    )
    return {
        "document_id": document_id,
        "document_title": document.get("title"),
        "version_id": activated["version_id"],
        "version_number": activated["version_number"],
        "collection_id": collection_id,
        "source_manifest_id": source_manifest_id,
        "collection_content_hash": activated.get("collection_content_hash"),
        "accepted_count": len(items),
        "decisions_hash": decisions_hash,
        "scope_hash": scope_hash,
        "parse_run_id": parse_row["parse_run_id"],
        "coverage_state_hash": source_coverage["coverage_state_hash"],
        "coverage_hash": coverage_hash,
        "table_asset_hash": parse_row.get("table_asset_hash"),
        "coverage_regression": regression,
        "run_kind": manifest.get("run_kind") or "legacy_full",
        "already_applied": False,
        "current": True,
        **projection,
    }
