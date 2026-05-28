from __future__ import annotations

import json
from typing import Any

from app.core.database import fetch_all, utc_now_iso
from app.schemas.external_interface import EXTERNAL_INTERFACE_SCHEMA_VERSION
from app.services.external_interface_profile_service import match_external_interface_profile, profile_by_id


def build_external_interface_profile_drift_report(conn: Any) -> dict[str, Any]:
    rows = fetch_all(
        conn,
        """
        SELECT
            s.skill_id,
            s.skill_name,
            s.skill_code,
            s.capability_type,
            s.execution_profile,
            s.status AS skill_status,
            sv.skill_version_id,
            sv.version_label,
            sv.is_published,
            sv.runtime_mode,
            sv.runtime_adapter,
            sv.runtime_status,
            sv.bundle_status,
            ei.schema_version AS external_interface_schema_version,
            ei.interface_json,
            ei.source,
            ei.updated_at
        FROM skill_version_external_interfaces ei
        JOIN skill_versions sv ON sv.skill_version_id = ei.skill_version_id
        JOIN skills s ON s.skill_id = sv.skill_id
        ORDER BY s.capability_type, s.skill_id, sv.created_at DESC, sv.skill_version_id DESC
        """,
        (),
    )
    items = [_classify_row(dict(row)) for row in rows]
    counts: dict[str, int] = {}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    return {
        "schema_version": EXTERNAL_INTERFACE_SCHEMA_VERSION,
        "generated_at": utc_now_iso(),
        "row_count": len(items),
        "counts": counts,
        "items": items,
    }


def format_external_interface_profile_drift_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# External Interface Profile Drift Report",
        "",
        f"- generated_at: `{report.get('generated_at')}`",
        f"- schema_version: `{report.get('schema_version')}`",
        f"- row_count: `{report.get('row_count')}`",
        "",
        "## Counts",
        "",
    ]
    counts = report.get("counts") if isinstance(report.get("counts"), dict) else {}
    if counts:
        for status, count in sorted(counts.items()):
            lines.append(f"- `{status}`: `{count}`")
    else:
        lines.append("- none")
    lines.extend(["", "## Rows", ""])
    items = report.get("items") if isinstance(report.get("items"), list) else []
    if not items:
        lines.append("- none")
        return "\n".join(lines)
    for item in items:
        reasons = ", ".join(item.get("reasons") or []) or "none"
        lines.append(
            f"- `{item.get('status')}` skill_id=`{item.get('skill_id')}` "
            f"skill_version_id=`{item.get('skill_version_id')}` "
            f"matched_profile=`{item.get('matched_profile_id')}` "
            f"source_profile=`{item.get('source_profile_id')}` reasons={reasons}"
        )
    return "\n".join(lines)


def _classify_row(row: dict[str, Any]) -> dict[str, Any]:
    source_kind, source_profile_id = _parse_profile_source(row.get("source"))
    matched_profile = match_external_interface_profile(row)
    source_profile = profile_by_id(source_profile_id or "") if source_profile_id else None
    expected_profile = source_profile or matched_profile
    actual_payload = _loads_interface_json(row.get("interface_json"))
    expected_payload = expected_profile.contract().public_contract() if expected_profile else None

    reasons: list[str] = []
    profile_version_known = bool(source_profile_id and source_profile is not None)
    if source_profile_id and source_profile is None:
        reasons.append("source_profile_unknown")
    if source_kind == "legacy":
        reasons.append("legacy_source")
    if matched_profile is None:
        reasons.append("current_profile_not_matched")
    if matched_profile and source_profile_id and matched_profile.profile_id != source_profile_id:
        reasons.append("profile_id_drift")
    if expected_payload is not None and _canonical(actual_payload) != _canonical(expected_payload):
        reasons.append("contract_drift")
    if not reasons:
        status = "in_sync"
    elif "contract_drift" in reasons or "profile_id_drift" in reasons:
        status = "drift"
    elif "current_profile_not_matched" in reasons:
        status = "profile_not_matched"
    else:
        status = "legacy_or_unknown"

    return {
        "status": status,
        "reasons": reasons,
        "skill_id": row.get("skill_id"),
        "skill_name": row.get("skill_name"),
        "skill_code": row.get("skill_code"),
        "skill_version_id": row.get("skill_version_id"),
        "version_label": row.get("version_label"),
        "source": row.get("source"),
        "source_kind": source_kind,
        "source_profile_id": source_profile_id,
        "matched_profile_id": matched_profile.profile_id if matched_profile else None,
        "profile_version_known": profile_version_known,
        "updated_at": row.get("updated_at"),
    }


def _parse_profile_source(raw: Any) -> tuple[str, str | None]:
    value = str(raw or "").strip()
    if ":" not in value:
        return "legacy", None
    kind, profile_id = value.split(":", 1)
    return kind.strip() or "unknown", profile_id.strip() or None


def _loads_interface_json(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    try:
        loaded = json.loads(str(value or "{}"))
    except (TypeError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _canonical(value: Any) -> str:
    return json.dumps(_strip_none(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _strip_none(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _strip_none(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_strip_none(item) for item in value]
    return value
