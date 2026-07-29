from __future__ import annotations

import json
import logging
from collections import defaultdict
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.graph.evidence_utils import normalize_evidence_source_scope
from app.skill_runtime.education_artifacts import (
    DEFAULT_ARTIFACT_KIND,
    EDUCATION_CAPABILITY_TYPE,
    artifact_kind_for_unit_type,
    is_education_artifact,
)

logger = logging.getLogger(__name__)


def persist_platform_document_outputs(conn: Any, state: dict[str, Any]) -> list[str]:
    """Persist platform document outputs as review artifacts.

    The legacy graph can produce document-style outputs for summary/education
    units. V1 keeps those outputs doctor-visible by projecting them into the
    first-class review_artifact table, scoped to the owning case_skill_run.
    """
    review_run_id = str(state.get("run_id") or "").strip()
    if not review_run_id:
        return []

    outputs = [
        item
        for item in (state.get("platform_document_outputs") or [])
        if isinstance(item, dict)
    ]
    if not outputs:
        return []

    case_skill_runs = _active_case_skill_runs(conn, review_run_id)
    if not case_skill_runs:
        return []

    by_skill_id = {
        str(row.get("skill_id")): row
        for row in case_skill_runs
        if row.get("skill_id")
    }
    by_capability: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in case_skill_runs:
        capability_type = str(row.get("capability_type") or "").strip()
        if capability_type:
            by_capability[capability_type].append(row)

    selected_skill_by_review_type = _selected_skill_by_review_type(state)
    artifact_contract_by_review_type = _artifact_contract_by_review_type(state)

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    artifact_owner_ids = set(_artifact_capable_case_skill_run_ids(
        selected_skill_by_review_type=selected_skill_by_review_type,
        artifact_contract_by_review_type=artifact_contract_by_review_type,
        by_skill_id=by_skill_id,
    ))

    for output in outputs:
        target = _target_case_skill_run(
            output,
            selected_skill_by_review_type=selected_skill_by_review_type,
            artifact_contract_by_review_type=artifact_contract_by_review_type,
            by_skill_id=by_skill_id,
            by_capability=by_capability,
            default_case_skill_run=case_skill_runs[0],
        )
        if not target:
            continue
        target_id = str(target.get("case_skill_run_id") or "").strip()
        if not target_id:
            continue
        artifact_owner_ids.add(target_id)
        groups[target_id].append(output)

    for case_skill_run_id in artifact_owner_ids:
        _delete_case_skill_run_artifacts(conn, case_skill_run_id)

    persisted_ids: list[str] = []
    for case_skill_run_id, group_outputs in groups.items():
        for index, output in enumerate(group_outputs, start=1):
            row = _artifact_row(
                review_run_id=review_run_id,
                case_skill_run_id=case_skill_run_id,
                output=output,
                index=index,
                artifact_contract_by_review_type=artifact_contract_by_review_type,
            )
            requested_template_id = str(row.get("template_id") or "").strip()
            row["template_id"] = _existing_template_id(conn, requested_template_id)
            if requested_template_id and not row["template_id"]:
                logger.warning(
                    "artifact template_id %r is missing; persisting artifact %r without template_id",
                    requested_template_id,
                    row["artifact_id"],
                )
            execute(
                conn,
                """
                INSERT INTO review_artifact(
                  artifact_id, review_run_id, case_skill_run_id, artifact_kind,
                  template_id, title, status, content_json, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    row["artifact_id"],
                    row["review_run_id"],
                    row["case_skill_run_id"],
                    row["artifact_kind"],
                    row["template_id"],
                    row["title"],
                    row["status"],
                    json.dumps(row["content_json"], ensure_ascii=False, default=str),
                    row["created_at"],
                    row["updated_at"],
                ),
            )
            _persist_artifact_block_evidence(conn, artifact_id=row["artifact_id"], content=row["content_json"])
            persisted_ids.append(row["artifact_id"])

    return persisted_ids


def _existing_template_id(conn: Any, template_id: Any) -> str | None:
    template = str(template_id or "").strip()
    if not template:
        return None
    row = fetch_one(
        conn,
        "SELECT template_id FROM artifact_template WHERE template_id = %s",
        (template,),
    )
    return template if row else None


def _active_case_skill_runs(conn: Any, review_run_id: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in fetch_all(
            conn,
            """
            SELECT case_skill_run_id, review_run_id, skill_id, capability_type,
                   sequence_no, attempt_no, is_active
              FROM case_skill_run
             WHERE review_run_id = %s
               AND is_active = TRUE
             ORDER BY sequence_no ASC, attempt_no ASC, case_skill_run_id ASC
            """,
            (review_run_id,),
        )
    ]


def _selected_skill_by_review_type(state: dict[str, Any]) -> dict[str, str]:
    selected: dict[str, str] = {}
    for item in state.get("selected_skills") or []:
        if not isinstance(item, dict):
            continue
        review_type = str(item.get("review_type") or "").strip()
        skill_id = str(item.get("skill_id") or "").strip()
        if review_type and skill_id:
            selected[review_type] = skill_id
    if selected:
        return selected

    meta_bundle = state.get("skill_meta_bundle") or {}
    if isinstance(meta_bundle, dict):
        for review_type, meta in meta_bundle.items():
            if not isinstance(meta, dict):
                continue
            skill_id = str(meta.get("skill_id") or "").strip()
            if review_type and skill_id:
                selected[str(review_type)] = skill_id
    return selected


def _artifact_contract_by_review_type(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    contracts: dict[str, dict[str, Any]] = {}
    config_bundle = state.get("skill_config_bundle") or {}
    if isinstance(config_bundle, dict):
        for review_type, config in config_bundle.items():
            if not isinstance(config, dict):
                continue
            contract = config.get("artifact_contract")
            if isinstance(contract, dict) and contract.get("emits_artifact"):
                contracts[str(review_type)] = dict(contract)

    dsl_bundle = state.get("skill_dsl_bundle") or {}
    if isinstance(dsl_bundle, dict):
        for review_type, dsl in dsl_bundle.items():
            if str(review_type) in contracts or not isinstance(dsl, dict):
                continue
            artifact = dsl.get("artifact")
            if isinstance(artifact, dict):
                contracts[str(review_type)] = {
                    "emits_artifact": True,
                    "artifact_kind": artifact.get("artifact_kind"),
                    "template_id": artifact.get("template_id"),
                }
    return contracts


def _artifact_capable_case_skill_run_ids(
    *,
    selected_skill_by_review_type: dict[str, str],
    artifact_contract_by_review_type: dict[str, dict[str, Any]],
    by_skill_id: dict[str, dict[str, Any]],
) -> list[str]:
    ids: list[str] = []
    for review_type in artifact_contract_by_review_type:
        skill_id = selected_skill_by_review_type.get(review_type)
        row = by_skill_id.get(str(skill_id or ""))
        case_skill_run_id = str((row or {}).get("case_skill_run_id") or "").strip()
        if case_skill_run_id:
            ids.append(case_skill_run_id)
    return ids


def _target_case_skill_run(
    output: dict[str, Any],
    *,
    selected_skill_by_review_type: dict[str, str],
    artifact_contract_by_review_type: dict[str, dict[str, Any]],
    by_skill_id: dict[str, dict[str, Any]],
    by_capability: dict[str, list[dict[str, Any]]],
    default_case_skill_run: dict[str, Any],
) -> dict[str, Any] | None:
    review_type = str(output.get("review_type") or "").strip()
    if review_type:
        skill_id = selected_skill_by_review_type.get(review_type)
        if skill_id and skill_id in by_skill_id:
            return by_skill_id[skill_id]

    capability_type = _capability_for_output(output, artifact_contract_by_review_type.get(review_type))
    if capability_type:
        rows = by_capability.get(capability_type) or []
        if len(rows) == 1:
            return rows[0]

    return default_case_skill_run


def _capability_for_output(output: dict[str, Any], contract: dict[str, Any] | None) -> str | None:
    explicit = str(output.get("capability_type") or "").strip()
    if explicit:
        return explicit
    unit_type = str(output.get("unit_type") or "").strip()
    artifact_kind = str(
        output.get("artifact_kind")
        or ((output.get("output") or {}) if isinstance(output.get("output"), dict) else {}).get("artifact_kind")
        or (contract or {}).get("artifact_kind")
        or artifact_kind_for_unit_type(unit_type)
    )
    if is_education_artifact(artifact_kind=artifact_kind, unit_type=unit_type):
        return EDUCATION_CAPABILITY_TYPE
    return None


def _artifact_row(
    *,
    review_run_id: str,
    case_skill_run_id: str,
    output: dict[str, Any],
    index: int,
    artifact_contract_by_review_type: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    review_type = str(output.get("review_type") or "").strip()
    contract = artifact_contract_by_review_type.get(review_type) or {}
    raw_content = output.get("output")
    content = dict(raw_content) if isinstance(raw_content, dict) else {"value": raw_content}
    unit_type = str(output.get("unit_type") or "").strip()
    artifact_kind = str(
        content.get("artifact_kind")
        or output.get("artifact_kind")
        or contract.get("artifact_kind")
        or artifact_kind_for_unit_type(unit_type, default=DEFAULT_ARTIFACT_KIND)
    )
    title = str(
        content.get("title")
        or output.get("title")
        or output.get("unit_name")
        or artifact_kind
    )
    content.setdefault("artifact_kind", artifact_kind)
    content.setdefault("title", title)
    content.setdefault(
        "source",
        {
            "unit_name": output.get("unit_name"),
            "unit_type": output.get("unit_type"),
            "review_type": output.get("review_type"),
        },
    )
    now = utc_now_iso()
    return {
        "artifact_id": f"{review_run_id}::{case_skill_run_id}::artifact::{index}",
        "review_run_id": review_run_id,
        "case_skill_run_id": case_skill_run_id,
        "artifact_kind": artifact_kind,
        "template_id": content.get("template_id") or output.get("template_id") or contract.get("template_id"),
        "title": title,
        "status": "blocked" if output.get("error") else "degraded" if output.get("degraded") else "completed",
        "content_json": content,
        "created_at": now,
        "updated_at": now,
    }


def _delete_case_skill_run_artifacts(conn: Any, case_skill_run_id: str) -> None:
    execute(
        conn,
        """
        DELETE FROM evidence_links
         WHERE anchor_owner_kind = 'artifact_block'
           AND anchor_owner_id IN (
             SELECT block_evidence_id
               FROM artifact_block_evidence
              WHERE artifact_id IN (
                SELECT artifact_id FROM review_artifact WHERE case_skill_run_id = %s
              )
           )
        """,
        (case_skill_run_id,),
    )
    execute(
        conn,
        """
        DELETE FROM artifact_block_evidence
         WHERE artifact_id IN (
           SELECT artifact_id FROM review_artifact WHERE case_skill_run_id = %s
         )
        """,
        (case_skill_run_id,),
    )
    execute(
        conn,
        "DELETE FROM review_artifact WHERE case_skill_run_id = %s",
        (case_skill_run_id,),
    )


def _persist_artifact_block_evidence(conn: Any, *, artifact_id: str, content: dict[str, Any]) -> None:
    sections = content.get("sections")
    if not isinstance(sections, list):
        return
    for section_index, section in enumerate(sections, start=1):
        if not isinstance(section, dict):
            continue
        block_id = str(section.get("section_id") or section.get("id") or f"sections[{section_index - 1}]")
        evidences = _section_evidence(section)
        for evidence_index, evidence in enumerate(evidences, start=1):
            from app.services.evidence_version_anchor import anchored_values

            # D11: artifact-block evidence carries the same parse-version anchor.
            source_parse_run_id, version_anchor = anchored_values(evidence)
            provenance = evidence.get("provenance")
            if version_anchor:
                provenance = {**(provenance if isinstance(provenance, dict) else {}), **version_anchor}
            provenance_json = json.dumps(provenance, ensure_ascii=False) if isinstance(provenance, dict) else None
            block_evidence_id = f"{artifact_id}::block::{section_index}::evidence::{evidence_index}"
            evidence_id = f"{block_evidence_id}::link"
            now = utc_now_iso()
            execute(
                conn,
                """
                INSERT INTO evidence_links(
                  evidence_id, finding_id, doc_title, doc_version, page_no,
                  paragraph_id, quote_text, source_scope, source_kind, source_id,
                  source_chunk_id, retrieval_score, is_cross_domain, source_subkind,
                  chart_document_id, chart_section_id, kb_chunk_id, source_parse_run_id,
                  provenance_json, anchor_owner_kind, anchor_owner_id, created_at
                ) VALUES (%s, NULL, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    evidence_id,
                    evidence.get("doc_title"),
                    evidence.get("doc_version"),
                    evidence.get("page_no"),
                    evidence.get("paragraph_id"),
                    evidence.get("quote_text"),
                    _source_scope(evidence),
                    evidence.get("source_kind"),
                    evidence.get("source_id"),
                    evidence.get("source_chunk_id"),
                    evidence.get("retrieval_score"),
                    bool(evidence.get("_cross_domain") or evidence.get("is_cross_domain")),
                    evidence.get("source_subkind"),
                    evidence.get("chart_document_id"),
                    evidence.get("chart_section_id"),
                    evidence.get("kb_chunk_id") or evidence.get("source_chunk_id"),
                    source_parse_run_id,
                    provenance_json,
                    "artifact_block",
                    block_evidence_id,
                    now,
                ),
            )
            execute(
                conn,
                """
                INSERT INTO artifact_block_evidence(
                  block_evidence_id, artifact_id, block_id, evidence_id, created_at
                ) VALUES (%s, %s, %s, %s, %s)
                """,
                (block_evidence_id, artifact_id, block_id, evidence_id, now),
            )


def _section_evidence(section: dict[str, Any]) -> list[dict[str, Any]]:
    raw_items: list[Any] = []
    for key in ("evidence", "case_evidence", "kb_evidence"):
        value = section.get(key)
        if isinstance(value, list):
            raw_items.extend(value)
    return [dict(item) for item in raw_items if isinstance(item, dict)]


def _source_scope(evidence: dict[str, Any]) -> str | None:
    return normalize_evidence_source_scope(evidence) or None
