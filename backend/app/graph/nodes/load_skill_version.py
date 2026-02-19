from __future__ import annotations

import sqlite3

from app.core.database import fetch_one
from app.graph.state import GraphState


def load_skill_version(state: GraphState, conn: sqlite3.Connection) -> GraphState:
    versions: list[str] = []
    skill_ids: list[str] = []

    for review_type in state.get("review_types", []):
        row = fetch_one(
            conn,
            """
            SELECT s.skill_id, sv.version_label
            FROM skill_versions sv
            JOIN skills s ON s.skill_id = sv.skill_id
            WHERE s.applicable_review_type = ? AND sv.is_published = 1
            ORDER BY sv.created_at DESC
            LIMIT 1
            """,
            (review_type,),
        )
        if not row:
            state.setdefault("flags", {})["blocked"] = True
            state.setdefault("errors", []).append(
                {"node": "load_skill_version", "message": f"published skill not found for {review_type}"}
            )
            continue

        skill_ids.append(str(row["skill_id"]))
        versions.append(str(row["version_label"]))

    state["skill_versions_used"] = versions
    state["skill_ids_used"] = skill_ids
    return state
