from __future__ import annotations

import sqlite3

from app.core.database import fetch_one, loads_json
from app.graph.state import GraphState


def _normalize_selected_skill_ids(state: GraphState) -> list[str]:
    runtime_options = state.get("runtime_options", {}) or {}
    raw = runtime_options.get("selected_skill_ids", [])
    if not isinstance(raw, list):
        return []

    selected: list[str] = []
    seen: set[str] = set()
    for item in raw:
        skill_id = str(item or "").strip()
        if not skill_id or skill_id in seen:
            continue
        seen.add(skill_id)
        selected.append(skill_id)
    return selected


def _find_selected_published_skill(
    conn: sqlite3.Connection, review_type: str, selected_skill_ids: list[str]
) -> dict | None:
    if not selected_skill_ids:
        return None
    placeholders = ",".join("?" for _ in selected_skill_ids)
    return fetch_one(
        conn,
        f"""
        SELECT s.skill_id, s.skill_code, sv.skill_version_id, sv.version_label,
               sv.compiled_dsl_json, sv.validation_result,
               COALESCE(kb.bound_doc_count, 0) AS bound_doc_count
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        LEFT JOIN (
          SELECT skill_id, COUNT(1) AS bound_doc_count
          FROM skill_kb_bindings
          GROUP BY skill_id
        ) kb ON kb.skill_id = s.skill_id
        WHERE s.applicable_review_type = ? AND sv.is_published = 1
          AND s.skill_id IN ({placeholders})
        ORDER BY COALESCE(kb.bound_doc_count, 0) DESC, sv.created_at DESC
        LIMIT 1
        """,
        tuple([review_type, *selected_skill_ids]),
    )


def _find_auto_published_skill(conn: sqlite3.Connection, review_type: str) -> dict | None:
    return fetch_one(
        conn,
        """
        SELECT s.skill_id, s.skill_code, sv.skill_version_id, sv.version_label,
               sv.compiled_dsl_json, sv.validation_result,
               COALESCE(kb.bound_doc_count, 0) AS bound_doc_count
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        LEFT JOIN (
          SELECT skill_id, COUNT(1) AS bound_doc_count
          FROM skill_kb_bindings
          GROUP BY skill_id
        ) kb ON kb.skill_id = s.skill_id
        WHERE s.applicable_review_type = ? AND sv.is_published = 1
        ORDER BY COALESCE(kb.bound_doc_count, 0) DESC, sv.created_at DESC
        LIMIT 1
        """,
        (review_type,),
    )


def _find_bound_doc_fallback_skill(conn: sqlite3.Connection) -> dict | None:
    return fetch_one(
        conn,
        """
        SELECT s.skill_id, s.skill_code, sv.skill_version_id, sv.version_label,
               sv.compiled_dsl_json, sv.validation_result,
               COALESCE(kb.bound_doc_count, 0) AS bound_doc_count
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        JOIN (
          SELECT skill_id, COUNT(1) AS bound_doc_count
          FROM skill_kb_bindings
          GROUP BY skill_id
        ) kb ON kb.skill_id = s.skill_id
        WHERE sv.is_published = 1
        ORDER BY kb.bound_doc_count DESC, sv.created_at DESC
        LIMIT 1
        """,
    )


def load_skill_version(state: GraphState, conn: sqlite3.Connection) -> GraphState:
    versions: list[str] = []
    skill_ids: list[str] = []
    skill_dsl_bundle: dict[str, dict] = {}
    skill_meta_bundle: dict[str, dict] = {}
    selected_skill_ids = _normalize_selected_skill_ids(state)

    for review_type in state.get("review_types", []):
        row_source = "auto"
        row = _find_selected_published_skill(conn, review_type, selected_skill_ids)
        if row:
            row_source = "selected"
        if not row:
            row = _find_auto_published_skill(conn, review_type)
        if not row:
            state.setdefault("flags", {})["blocked"] = True
            state.setdefault("errors", []).append(
                {"node": "load_skill_version", "message": f"published skill not found for {review_type}"}
            )
            continue

        if row_source != "selected" and int(row.get("bound_doc_count") or 0) <= 0:
            fallback = _find_bound_doc_fallback_skill(conn)
            if fallback and int(fallback.get("bound_doc_count") or 0) > 0:
                row = fallback

        skill_ids.append(str(row["skill_id"]))
        versions.append(str(row["version_label"]))
        skill_dsl_bundle[review_type] = loads_json(row.get("compiled_dsl_json"), {}) if row.get("compiled_dsl_json") else {}
        skill_meta_bundle[review_type] = {
            "skill_id": str(row.get("skill_id")),
            "skill_code": str(row.get("skill_code") or ""),
            "skill_version_id": str(row.get("skill_version_id") or ""),
            "version_label": str(row.get("version_label") or ""),
            "validation_result": str(row.get("validation_result") or ""),
            "bound_doc_count": int(row.get("bound_doc_count") or 0),
        }

    state["skill_versions_used"] = versions
    state["skill_ids_used"] = skill_ids
    state["skill_dsl_bundle"] = skill_dsl_bundle
    state["skill_meta_bundle"] = skill_meta_bundle
    return state
