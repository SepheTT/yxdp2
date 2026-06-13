"""Read-only offline delivery status API."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends

from app.api.deps import require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok as ok_envelope
from app.services.offline_report_reader import (
    MANIFEST_FILENAME,
    load_latest_report_entries,
    load_manifest_entry,
    offline_reports_dir,
)

router = APIRouter(prefix="/platform/offline-delivery", tags=["offline-delivery"])

SCHEMA_VERSION = "offline-delivery-ui-status/v1"

REPORT_KINDS: dict[str, tuple[str, frozenset[str]]] = {
    "sync": ("middle-sync-report-", frozenset({"middle-sync-report/v1"})),
    "install": ("offline-install-report-", frozenset({"offline-install-report/v1"})),
    "import": ("offline-import-report-", frozenset({"offline-import-report/v1"})),
    "verify": ("offline-verify-report-", frozenset({"offline-verify-report/v1"})),
    "config_check": (
        "offline-config-check-report-",
        frozenset({"offline-config-check-report/v1"}),
    ),
    "rollback": ("offline-rollback-report-", frozenset({"offline-rollback-report/v1"})),
    "business_regression": (
        "offline-business-regression-report-",
        frozenset({"business-regression-report/v1"}),
    ),
}

_EMPTY_NEXT_ACTIONS = [
    "尚未发现任何离线交付回执。请在医院侧交付目录依次执行 ./check-env.sh、"
    "./install.sh、./import-seed.sh --execute、./verify.sh，"
    "回执会自动发布到 <storage_root>/offline-reports/ 并在此页面展示。",
]


@router.get("/status")
def get_offline_delivery_status(
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    """Aggregate the latest offline delivery receipts (read-only)."""
    reports_dir = offline_reports_dir()
    warnings: list[str] = []
    latest_reports: dict[str, Optional[dict[str, Any]]] = {
        kind: None for kind in REPORT_KINDS
    }
    manifest_entry: Optional[dict[str, Any]] = None

    if reports_dir.is_dir():
        manifest_entry, manifest_warnings = load_manifest_entry(reports_dir)
        warnings.extend(manifest_warnings)
        latest_reports, report_warnings = load_latest_report_entries(reports_dir, REPORT_KINDS)
        warnings.extend(report_warnings)

    has_any_receipt = manifest_entry is not None or any(
        entry is not None for entry in latest_reports.values()
    )
    empty = not has_any_receipt
    sync_report_available = latest_reports["sync"] is not None

    blockers: list[str] = []
    next_actions: list[str] = []
    blocker_count = 0
    warning_count = 0
    for kind, entry in latest_reports.items():
        if entry is None or entry["status"] != "ok":
            continue
        blocker_count += len(entry["blockers"])
        warning_count += len(entry["warnings"])
        blockers.extend(f"[{kind}] {item}" for item in entry["blockers"])
        next_actions.extend(f"[{kind}] {item}" for item in entry["next_actions"])

    verify_entry = latest_reports["verify"]
    verify_readable = verify_entry is not None and verify_entry["status"] == "ok"
    business_regression_entry = latest_reports["business_regression"]
    business_regression_readable = (
        business_regression_entry is not None and business_regression_entry["status"] == "ok"
    )
    summary = {
        "ok": verify_entry["ok"] if verify_readable else None,
        "last_verified_at": verify_entry["created_at"] if verify_readable else None,
        "business_regression_ok": (
            business_regression_entry["ok"] if business_regression_readable else None
        ),
        "last_business_regression_at": (
            business_regression_entry["created_at"] if business_regression_readable else None
        ),
        "blocker_count": blocker_count,
        "warning_count": warning_count,
        "empty": empty,
    }

    if empty:
        next_actions = list(_EMPTY_NEXT_ACTIONS)
    elif not verify_readable:
        next_actions.append(
            "尚无可读的 verify 回执。请在医院侧交付目录执行 ./verify.sh 生成部署验证回执。"
        )

    if manifest_entry is None and reports_dir.is_dir() and (reports_dir / MANIFEST_FILENAME).exists():
        # load_manifest_entry should only return None when the file is absent.
        warnings.append("[manifest] 交付清单存在但无法读取")

    return ok_envelope(
        {
            "schema_version": SCHEMA_VERSION,
            "manifest": manifest_entry,
            "sync_report_available": sync_report_available,
            "latest_reports": latest_reports,
            "summary": summary,
            "blockers": blockers,
            "next_actions": next_actions,
            "warnings": warnings,
        }
    )
