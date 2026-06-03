"""build_document_sections — independent workflow node for document section splitting.

Replaces the inline document_sections_bundle build that was previously embedded
in load_skill_version.  Adds a cache layer via case_document_sections so that
identical (case_id, case_version, section_schema_hash) combinations are reused
without re-scanning.

Cache state machine:
  - pending  → build in progress (never reused)
  - ready    → can be reused
  - failed   → not reused, will be rebuilt on next run
"""
from __future__ import annotations

import json
import logging
from typing import Any

from app.graph.state import GraphState
from app.services.document_runtime_service import build_document_scan_bundle
from app.services.document_section_service import (
    compute_section_schema_hash,
    get_cached_document_sections,
    persist_document_sections_cache,
)
from app.services.chart_qc_0603_medical_record_map_service import CHART_QC_0603_CONTRACT_ID

logger = logging.getLogger(__name__)


def _resolve_source_file(state: GraphState) -> str:
    files = state.get("files") or []
    if isinstance(files, list) and files:
        first_file = files[0] or {}
        return str(
            first_file.get("original_name")
            or first_file.get("file_name")
            or first_file.get("name")
            or ""
        ).strip()
    return ""


def build_document_sections(state: GraphState, conn: Any) -> GraphState:
    """Build document_sections_bundle for each review_type that has section_schema.

    For each review_type in skill_authoring_bundle:
      1. Check cache (case_id + case_version + section_schema_hash)
      2. If ready cache hit → reuse
      3. Otherwise → build via build_document_scan_bundle, persist to cache
    """
    if state.get("runtime_adapter") == "clinical_table_batch":
        return state

    authoring_bundle = state.get("skill_authoring_bundle") or {}
    if not authoring_bundle:
        return state

    has_parsed = bool(state.get("parsed_text") or state.get("parsed_pages"))
    if not has_parsed:
        return state

    case_id = str(state.get("case_id") or "")
    case_version = int(state.get("case_version") or 1)
    run_id = str(state.get("run_id") or "")
    source_file = _resolve_source_file(state)

    document_sections_bundle: dict[str, dict[str, Any]] = dict(
        state.get("document_sections_bundle") or {}
    )

    for review_type, authoring in authoring_bundle.items():
        if not isinstance(authoring, dict):
            continue
        section_schema = authoring.get("section_schema")
        facts_contract = authoring.get("facts_contract")
        if not section_schema:
            continue
        facts_contract_id = str((facts_contract or {}).get("contract_id") or "").strip()
        force_rebuild = (
            facts_contract_id == CHART_QC_0603_CONTRACT_ID
            and bool((state.get("runtime_options") or {}).get("rebuild_medical_record_map"))
        )

        # Already built (e.g. by a prior node or retry)
        if review_type in document_sections_bundle:
            continue

        schema_hash = compute_section_schema_hash(section_schema, facts_contract)

        # 1. Try cache
        if case_id and not force_rebuild:
            try:
                cached = get_cached_document_sections(
                    conn,
                    case_id=case_id,
                    case_version=case_version,
                    section_schema_hash=schema_hash,
                )
                if cached:
                    logger.info(
                        "build_document_sections: cache hit for case=%s version=%d schema_hash=%s",
                        case_id, case_version, schema_hash,
                    )
                    document_sections_bundle[review_type] = cached["sections"]
                    continue
            except Exception as exc:
                logger.warning(
                    "build_document_sections: cache lookup failed for case=%s: %s",
                    case_id, exc,
                )

        # 2. Mark pending (best-effort)
        if case_id:
            try:
                persist_document_sections_cache(
                    conn,
                    case_id=case_id,
                    case_version=case_version,
                    section_schema_hash=schema_hash,
                    sections_json="{}",
                    source_run_id=run_id or None,
                    section_status="pending",
                )
            except Exception as exc:
                logger.warning(
                    "build_document_sections: pending mark failed for case=%s: %s",
                    case_id, exc,
                )

        # 3. Build
        try:
            bundle = build_document_scan_bundle(
                parsed_text=str(state.get("parsed_text") or ""),
                parsed_pages=state.get("parsed_pages") or None,
                section_schema=section_schema,
                facts_contract=facts_contract,
                source_file=source_file,
            )
            document_sections_bundle[review_type] = bundle

            # 4. Persist to cache as ready
            if case_id:
                try:
                    persist_document_sections_cache(
                        conn,
                        case_id=case_id,
                        case_version=case_version,
                        section_schema_hash=schema_hash,
                        sections_json=json.dumps(bundle, ensure_ascii=False, default=str),
                        scan_summary_json=json.dumps(
                            bundle.get("scan_summary") or {},
                            ensure_ascii=False,
                            default=str,
                        ),
                        source_run_id=run_id or None,
                        section_status="ready",
                    )
                except Exception as exc:
                    logger.warning(
                        "build_document_sections: cache persist failed for case=%s: %s",
                        case_id, exc,
                    )

        except Exception as exc:
            logger.warning(
                "build_document_sections: build failed for review_type=%s: %s",
                review_type, exc,
            )
            state.setdefault("warnings", []).append(
                {
                    "node": "build_document_sections",
                    "type": "document_sections_bundle_build_failed",
                    "review_type": review_type,
                    "message": str(exc),
                }
            )
            # 5. Mark failed in cache
            if case_id:
                try:
                    persist_document_sections_cache(
                        conn,
                        case_id=case_id,
                        case_version=case_version,
                        section_schema_hash=schema_hash,
                        sections_json="{}",
                        source_run_id=run_id or None,
                        section_status="failed",
                        error_text=str(exc)[:2000],
                    )
                except Exception:
                    pass

    state["document_sections_bundle"] = document_sections_bundle
    return state
