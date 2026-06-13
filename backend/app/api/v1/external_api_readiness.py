"""Read-only external API readiness status for platform admins."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok as ok_envelope
from app.services.external_skill_exposure_readiness_service import (
    resolve_external_api_readiness_for_profile,
)
from app.services.offline_report_reader import (
    load_latest_report_entries,
    load_manifest_entry,
    offline_reports_dir,
    redact,
)

router = APIRouter(prefix="/platform/external-api-readiness", tags=["external-api-readiness"])

SCHEMA_VERSION = "external-api-readiness-ui-status/v1"

REPORT_KINDS: dict[str, tuple[str, frozenset[str]]] = {
    "readiness": (
        "offline-external-api-readiness-report-",
        frozenset({"external-api-readiness-report/v1"}),
    ),
    "smoke": (
        "offline-external-api-smoke-receipt-",
        frozenset({"external-api-smoke-receipt/v1"}),
    ),
}


def _deployment_profile_from_manifest(manifest_entry: Optional[dict[str, Any]]) -> dict[str, Any] | None:
    if not manifest_entry or manifest_entry.get("status") != "ok":
        return None
    report = manifest_entry.get("report")
    if not isinstance(report, dict):
        return None
    profile = report.get("deployment_profile")
    return profile if isinstance(profile, dict) else None


@router.get("/status")
def get_external_api_readiness_status(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    """Aggregate profile readiness, latest readiness report and smoke receipt."""
    reports_dir = offline_reports_dir()
    warnings: list[str] = []
    latest_reports: dict[str, Optional[dict[str, Any]]] = {
        kind: None for kind in REPORT_KINDS
    }
    manifest_entry: Optional[dict[str, Any]] = None
    current_readiness: dict[str, Any] | None = None

    if reports_dir.is_dir():
        manifest_entry, manifest_warnings = load_manifest_entry(reports_dir)
        warnings.extend(manifest_warnings)
        latest_reports, report_warnings = load_latest_report_entries(reports_dir, REPORT_KINDS)
        warnings.extend(report_warnings)

    profile = _deployment_profile_from_manifest(manifest_entry)
    if profile is None:
        warnings.append("未找到可读 deployment_profile；请先发布/安装包含 Phase 2 profile 的交付清单")
    else:
        try:
            current_readiness = resolve_external_api_readiness_for_profile(
                conn,
                deployment_profile=profile,
            )
            current_readiness = redact(current_readiness)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"实时 readiness 计算失败: {exc}")

    blockers: list[str] = []
    next_actions: list[str] = []
    readiness_entry = latest_reports.get("readiness")
    smoke_entry = latest_reports.get("smoke")
    for kind, entry in latest_reports.items():
        if entry is None or entry.get("status") != "ok":
            continue
        blockers.extend(f"[{kind}] {item}" for item in entry.get("blockers") or [])
        next_actions.extend(f"[{kind}] {item}" for item in entry.get("next_actions") or [])

    if current_readiness:
        blockers.extend(f"[current] {item}" for item in current_readiness.get("blockers") or [])
        next_actions.extend(f"[current] {item}" for item in current_readiness.get("next_actions") or [])

    has_any_receipt = manifest_entry is not None or any(entry is not None for entry in latest_reports.values())
    current_ok = current_readiness.get("ok") if isinstance(current_readiness, dict) else None
    readiness_ok = readiness_entry.get("ok") if readiness_entry and readiness_entry.get("status") == "ok" else None
    smoke_ok = smoke_entry.get("ok") if smoke_entry and smoke_entry.get("status") == "ok" else None
    summary = {
        "ok": current_ok if current_ok is not None else readiness_ok,
        "current_ok": current_ok,
        "latest_readiness_ok": readiness_ok,
        "latest_smoke_ok": smoke_ok,
        "last_readiness_at": readiness_entry.get("created_at") if readiness_entry else None,
        "last_smoke_at": smoke_entry.get("created_at") if smoke_entry else None,
        "blocker_count": len(blockers),
        "warning_count": len(warnings)
        + sum(len(entry.get("warnings") or []) for entry in latest_reports.values() if entry),
        "empty": not has_any_receipt,
    }
    if not has_any_receipt:
        next_actions.append(
            "尚未发现外部 API readiness/smoke 回执；请执行 report_external_api_readiness.py，必要时再执行 external_api_smoke.py"
        )

    return ok_envelope(
        {
            "schema_version": SCHEMA_VERSION,
            "manifest": manifest_entry,
            "deployment_profile": profile,
            "current_readiness": current_readiness,
            "latest_reports": latest_reports,
            "summary": summary,
            "blockers": blockers,
            "next_actions": sorted(set(next_actions)),
            "warnings": warnings,
        }
    )
