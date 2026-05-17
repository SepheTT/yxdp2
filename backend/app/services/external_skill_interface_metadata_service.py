from __future__ import annotations

import argparse
from typing import Any

from pydantic import ValidationError

from app.core.database import dumps_json, fetch_all, fetch_one, get_conn, utc_now_iso
from app.schemas.external_interface import EXTERNAL_INTERFACE_SCHEMA_VERSION, ExternalInterfaceV1


BACKFILL_AUDIT_CAPABILITIES = (
    "insurance_appeal",
    "follow_up",
    "medication_analysis_general",
)

BACKFILL_SOURCE = "batch1_backfill"
BACKFILL_CREATED_BY = "external_facade_batch1"


def insurance_appeal_external_interface_payload() -> dict[str, Any]:
    return {
        "schema_version": EXTERNAL_INTERFACE_SCHEMA_VERSION,
        "accepts_text": True,
        "accepts_files": True,
        "files_required": True,
        "file_count": {"min": 1, "max": 5},
        "file_policy": {
            "allowed_content_types": ["application/pdf"],
            "max_file_size_bytes": 50 * 1024 * 1024,
        },
        "domain_shape": "general_task",
        "runtime_file_purpose": "appeal_materials",
        "result_shape": "general_result",
        "caller_supplied_fields": ["input.input_text", "files"],
        "admin_fixed_fields": ["skill_id", "skill_version_id"],
    }


BACKFILL_INTERFACE_BY_CAPABILITY = {
    "insurance_appeal": insurance_appeal_external_interface_payload,
}


def validate_external_interface_payload(payload: dict[str, Any]) -> ExternalInterfaceV1:
    return ExternalInterfaceV1.model_validate(payload)


def audit_external_interface_backfill_candidates(conn: Any) -> dict[str, Any]:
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
            sv.created_at,
            EXISTS (
                SELECT 1
                FROM skill_version_external_interfaces ei
                WHERE ei.skill_version_id = sv.skill_version_id
            ) AS has_external_interface
        FROM skills s
        JOIN skill_versions sv ON sv.skill_id = s.skill_id
        WHERE s.capability_type = ANY(%s)
        ORDER BY s.capability_type, sv.is_published DESC, sv.created_at DESC, sv.skill_version_id DESC
        """,
        (list(BACKFILL_AUDIT_CAPABILITIES),),
    )

    by_capability: dict[str, list[dict[str, Any]]] = {capability: [] for capability in BACKFILL_AUDIT_CAPABILITIES}
    for row in rows:
        capability = str(row.get("capability_type") or "").strip()
        if capability in by_capability:
            by_capability[capability].append(dict(row))

    report: dict[str, Any] = {"capabilities": {}}
    for capability in BACKFILL_AUDIT_CAPABILITIES:
        capability_rows = by_capability.get(capability) or []
        published_ready = [
            row
            for row in capability_rows
            if _is_published(row.get("is_published"))
            and str(row.get("execution_profile") or "") == "general_flexible"
            and _ready_or_blank(row.get("runtime_status"))
            and _ready_or_blank(row.get("bundle_status"))
        ]
        selected = published_ready[0] if published_ready else None
        if not capability_rows:
            skip_reason = "no_current_db_evidence"
        elif not selected:
            skip_reason = "no_published_ready_general_version"
        elif capability not in BACKFILL_INTERFACE_BY_CAPABILITY:
            skip_reason = "not_enabled_for_batch1_backfill"
        else:
            skip_reason = None
        report["capabilities"][capability] = {
            "candidate_count": len(capability_rows),
            "selected": selected,
            "skip_reason": skip_reason,
        }
    return report


def backfill_external_interface_metadata(conn: Any, *, dry_run: bool = False) -> dict[str, Any]:
    audit = audit_external_interface_backfill_candidates(conn)
    inserted: list[dict[str, Any]] = []
    existing: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for capability, item in audit["capabilities"].items():
        selected = item.get("selected")
        skip_reason = item.get("skip_reason")
        if skip_reason or not selected:
            skipped.append({"capability_type": capability, "reason": skip_reason or "not_selected"})
            continue
        payload_factory = BACKFILL_INTERFACE_BY_CAPABILITY.get(capability)
        if not payload_factory:
            skipped.append({"capability_type": capability, "reason": "not_enabled_for_batch1_backfill"})
            continue
        payload = validate_external_interface_payload(payload_factory()).public_contract()
        if selected.get("has_external_interface"):
            existing.append(
                {
                    "capability_type": capability,
                    "skill_id": selected.get("skill_id"),
                    "skill_version_id": selected.get("skill_version_id"),
                }
            )
            continue
        if dry_run:
            inserted.append(
                {
                    "capability_type": capability,
                    "skill_id": selected.get("skill_id"),
                    "skill_version_id": selected.get("skill_version_id"),
                    "dry_run": True,
                }
            )
            continue

        now = utc_now_iso()
        row = fetch_one(
            conn,
            """
            INSERT INTO skill_version_external_interfaces(
                skill_version_id,
                skill_id,
                schema_version,
                interface_json,
                source,
                created_by,
                created_at,
                updated_at
            )
            VALUES (%s, %s, %s, %s::jsonb, %s, %s, %s, %s)
            ON CONFLICT (skill_version_id) DO NOTHING
            RETURNING skill_version_id, skill_id
            """,
            (
                selected["skill_version_id"],
                selected["skill_id"],
                EXTERNAL_INTERFACE_SCHEMA_VERSION,
                dumps_json(payload),
                BACKFILL_SOURCE,
                BACKFILL_CREATED_BY,
                now,
                now,
            ),
        )
        if row:
            inserted.append(
                {
                    "capability_type": capability,
                    "skill_id": row.get("skill_id"),
                    "skill_version_id": row.get("skill_version_id"),
                    "dry_run": False,
                }
            )
        else:
            existing.append(
                {
                    "capability_type": capability,
                    "skill_id": selected.get("skill_id"),
                    "skill_version_id": selected.get("skill_version_id"),
                }
            )

    return {
        "schema_version": EXTERNAL_INTERFACE_SCHEMA_VERSION,
        "dry_run": dry_run,
        "audit": audit,
        "inserted": inserted,
        "existing": existing,
        "skipped": skipped,
    }


def _is_published(value: Any) -> bool:
    if value is True:
        return True
    return str(value).strip().lower() in {"1", "true", "t", "yes", "published"}


def _ready_or_blank(value: Any) -> bool:
    normalized = str(value or "").strip().lower()
    return normalized in {"", "ready"}


def _format_markdown_report(report: dict[str, Any]) -> str:
    lines = [
        "# External Interface Metadata Backfill Report",
        "",
        f"- schema_version: `{report['schema_version']}`",
        f"- dry_run: `{report['dry_run']}`",
        "",
        "## Capability Audit",
        "",
    ]
    for capability, item in report["audit"]["capabilities"].items():
        selected = item.get("selected") or {}
        lines.append(f"### {capability}")
        lines.append("")
        lines.append(f"- candidate_count: `{item.get('candidate_count')}`")
        lines.append(f"- skip_reason: `{item.get('skip_reason')}`")
        if selected:
            lines.extend(
                [
                    f"- skill_name: `{selected.get('skill_name')}`",
                    f"- skill_code: `{selected.get('skill_code')}`",
                    f"- skill_id: `{selected.get('skill_id')}`",
                    f"- skill_version_id: `{selected.get('skill_version_id')}`",
                    f"- version_label: `{selected.get('version_label')}`",
                    f"- runtime_mode: `{selected.get('runtime_mode')}`",
                    f"- runtime_adapter: `{selected.get('runtime_adapter')}`",
                    f"- runtime_status: `{selected.get('runtime_status')}`",
                    f"- bundle_status: `{selected.get('bundle_status')}`",
                    f"- has_external_interface: `{selected.get('has_external_interface')}`",
                ]
            )
        lines.append("")
    lines.append("## Mutation Summary")
    lines.append("")
    lines.append(f"- inserted: `{len(report['inserted'])}`")
    lines.append(f"- existing: `{len(report['existing'])}`")
    lines.append(f"- skipped: `{len(report['skipped'])}`")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill external-interface/v1 metadata rows.")
    parser.add_argument("--dry-run", action="store_true", help="Audit and report without inserting rows.")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    args = parser.parse_args(argv)

    with get_conn() as conn:
        try:
            report = backfill_external_interface_metadata(conn, dry_run=args.dry_run)
        except ValidationError as exc:
            raise SystemExit(f"external interface payload validation failed: {exc}") from exc
        if args.dry_run:
            conn.rollback()
        else:
            conn.commit()

    if args.format == "markdown":
        print(_format_markdown_report(report), end="")
    else:
        print(dumps_json(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
