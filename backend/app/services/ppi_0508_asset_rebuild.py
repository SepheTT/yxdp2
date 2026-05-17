from __future__ import annotations

from typing import Any

from app.core.database import fetch_all, fetch_one
from app.services.skill_lifecycle_service import archive_skill

PRODUCT_ID = "clinical_table_batch_review"
REVIEW_TYPE = "ppi_medication_review"
RUNTIME_ADAPTER = "clinical_table_batch"
CANONICAL_SKILL_CODE = "platform-ppi-table-batch-v1"
DEFAULT_INTENT = "批量点评 PPI 处方，输入 Excel"
REPLACEMENT_REASON = (
    "PPI 0508 asset rebuilt to clinical_table_batch_review / "
    "ppi_medication_review / clinical_table_batch"
)


def _loads_json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        import json

        parsed = json.loads(value)
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _authoring_product_id(row: dict[str, Any]) -> str:
    for key in ("authoring_bundle_json", "authoring_meta_json"):
        payload = _loads_json_object(row.get(key))
        product_id = str(payload.get("product_id") or "").strip()
        if product_id:
            return product_id
    return ""


def _canonical_axes(row: dict[str, Any]) -> dict[str, str]:
    return {
        "product_id": _authoring_product_id(row),
        "review_type": str(row.get("applicable_review_type") or "").strip(),
        "runtime_adapter": str(row.get("runtime_adapter") or "").strip(),
    }


def _looks_like_ppi_0508_asset(row: dict[str, Any]) -> bool:
    text = " ".join(
        str(row.get(key) or "")
        for key in ("skill_id", "skill_name", "skill_code", "clinical_intent")
    )
    has_0508_marker = "0508" in text
    has_ppi_marker = "ppi" in text.lower()
    return has_0508_marker and (
        has_ppi_marker
        or str(row.get("applicable_review_type") or "").strip() == REVIEW_TYPE
    )


def classify_ppi_0508_candidate(row: dict[str, Any]) -> dict[str, Any]:
    """Classify a candidate skill against the canonical PPI table-batch axes."""
    axes = _canonical_axes(row)
    mismatches: list[str] = []
    if axes["product_id"] != PRODUCT_ID:
        mismatches.append("product_id")
    if axes["review_type"] != REVIEW_TYPE:
        mismatches.append("review_type")
    if axes["runtime_adapter"] != RUNTIME_ADAPTER:
        mismatches.append("runtime_adapter")

    status = str(row.get("status") or "").strip()
    replaced_by_skill_id = str(row.get("replaced_by_skill_id") or "").strip()
    return {
        "skill_id": row.get("skill_id"),
        "skill_name": row.get("skill_name"),
        "skill_code": row.get("skill_code"),
        "status": status,
        "replaced_by_skill_id": replaced_by_skill_id or None,
        "axes": axes,
        "classification": "canonical" if not mismatches else "rebuild_required",
        "mismatched_axes": mismatches,
        "rebuild_required": bool(mismatches),
    }


def _skill_select_sql(where_sql: str) -> str:
    return f"""
        SELECT s.skill_id,
               s.skill_name,
               s.skill_code,
               s.status,
               s.applicable_review_type,
               s.replaced_by_skill_id,
               s.updated_at,
               sv.skill_version_id,
               sv.is_published,
               sv.runtime_adapter,
               sv.authoring_bundle_json,
               sv.authoring_meta_json,
               sv.clinical_intent
          FROM skills s
          LEFT JOIN LATERAL (
              SELECT skill_version_id,
                     is_published,
                     runtime_adapter,
                     authoring_bundle_json,
                     authoring_meta_json,
                     clinical_intent,
                     created_at
                FROM skill_versions
               WHERE skill_id = s.skill_id
               ORDER BY is_published DESC, created_at DESC
               LIMIT 1
          ) sv ON TRUE
         WHERE {where_sql}
    """


def load_ppi_0508_skill(conn: Any, skill_id: str) -> dict[str, Any]:
    row = fetch_one(conn, _skill_select_sql("s.skill_id = %s"), (skill_id,))
    if not row:
        raise ValueError("ppi_0508_skill_not_found")
    return row


def find_ppi_0508_candidates(conn: Any) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        _skill_select_sql(
            """
            (
                s.skill_name ILIKE %s
                OR s.skill_code ILIKE %s
                OR COALESCE(sv.clinical_intent, '') ILIKE %s
            )
            AND (
                s.skill_name ILIKE %s
                OR s.skill_code ILIKE %s
                OR COALESCE(sv.clinical_intent, '') ILIKE %s
                OR s.applicable_review_type = %s
            )
            """
        )
        + " ORDER BY s.updated_at DESC",
        ("%0508%", "%0508%", "%0508%", "%PPI%", "%ppi%", "%PPI%", REVIEW_TYPE),
    )
    return [classify_ppi_0508_candidate(row) for row in rows]


def load_canonical_replacement_skill(conn: Any, replacement_skill_id: str | None = None) -> dict[str, Any]:
    if replacement_skill_id:
        row = fetch_one(conn, _skill_select_sql("s.skill_id = %s"), (replacement_skill_id,))
    else:
        row = fetch_one(conn, _skill_select_sql("s.skill_code = %s"), (CANONICAL_SKILL_CODE,))
    if not row:
        raise ValueError("canonical_ppi_table_batch_skill_not_found")

    classified = classify_ppi_0508_candidate(row)
    if classified["classification"] != "canonical":
        raise ValueError("canonical_ppi_table_batch_skill_axes_invalid")
    if str(row.get("status") or "") != "published":
        raise ValueError("canonical_ppi_table_batch_skill_not_published")
    if not bool(row.get("is_published")):
        raise ValueError("canonical_ppi_table_batch_version_not_published")
    return row


def build_ppi_0508_replacement_plan(
    conn: Any,
    *,
    old_skill_id: str,
    replacement_skill_id: str | None = None,
) -> dict[str, Any]:
    old_row = load_ppi_0508_skill(conn, old_skill_id)
    if not _looks_like_ppi_0508_asset(old_row):
        raise ValueError("ppi_0508_skill_identity_mismatch")
    old_classification = classify_ppi_0508_candidate(old_row)
    if not old_classification["rebuild_required"]:
        raise ValueError("ppi_0508_skill_already_canonical")
    if old_classification.get("replaced_by_skill_id"):
        raise ValueError("ppi_0508_skill_already_replaced")

    replacement_row = load_canonical_replacement_skill(conn, replacement_skill_id)
    replacement_classification = classify_ppi_0508_candidate(replacement_row)
    return {
        "intent": DEFAULT_INTENT,
        "old_skill": old_classification,
        "replacement_skill": replacement_classification,
        "replacement_reason": REPLACEMENT_REASON,
        "ready_to_execute": True,
    }


def execute_ppi_0508_replacement(
    conn: Any,
    *,
    old_skill_id: str,
    replacement_skill_id: str | None = None,
    actor_user_id: str = "system",
    execute: bool = False,
    confirm_replacement: bool = False,
) -> dict[str, Any]:
    plan = build_ppi_0508_replacement_plan(
        conn,
        old_skill_id=old_skill_id,
        replacement_skill_id=replacement_skill_id,
    )
    if not execute:
        return {"mode": "dry_run", **plan}
    if not confirm_replacement:
        raise ValueError("ppi_0508_replacement_confirmation_required")

    result = archive_skill(
        conn,
        old_skill_id,
        archived_by=actor_user_id,
        reason=REPLACEMENT_REASON,
        replaced_by_skill_id=str(plan["replacement_skill"]["skill_id"]),
        replacement_reason=REPLACEMENT_REASON,
    )
    return {"mode": "execute", **plan, "archive_result": result}


__all__ = [
    "CANONICAL_SKILL_CODE",
    "PRODUCT_ID",
    "REPLACEMENT_REASON",
    "REVIEW_TYPE",
    "RUNTIME_ADAPTER",
    "build_ppi_0508_replacement_plan",
    "classify_ppi_0508_candidate",
    "execute_ppi_0508_replacement",
    "find_ppi_0508_candidates",
    "load_canonical_replacement_skill",
]
