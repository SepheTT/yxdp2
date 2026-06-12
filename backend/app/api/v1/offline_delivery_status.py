"""Read-only offline delivery status API (Phase 1 PR6).

Single GET endpoint that aggregates the hospital offline deployment receipts
published by the delivery scripts (PR2-PR4/PR7) into
``<storage_root>/offline-reports/``:

  - DEPLOYMENT_MANIFEST.json            (hospital-offline-delivery/v1)
  - offline-install-report-*.json       (offline-install-report/v1)
  - offline-import-report-*.json        (offline-import-report/v1)
  - offline-verify-report-*.json        (offline-verify-report/v1)
  - offline-config-check-report-*.json  (offline-config-check-report/v1, PR7)
  - offline-rollback-report-*.json      (offline-rollback-report/v1, PR3)
  - middle-sync-report-*.json           (middle-sync-report/v1; usually absent
                                         in-hospital — absence is NOT a failure)

Scope notes (intentional, keep it this way):
  - READ-ONLY: this module must never expose write/trigger operations.
  - No DB access — pure filesystem reads of the receipts directory.
  - config_check / rollback are deliberate additions over the original
    four-kind plan: their receipts already exist on disk and the whole point
    of this UI is to display receipts; same endpoint, same schema_version.
  - Defense-in-depth redaction: report writers already filter secrets, but we
    re-mask common secret patterns before returning anything to the browser.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends

from app.api.deps import require_role
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.schemas.common import ok as ok_envelope

router = APIRouter(prefix="/platform/offline-delivery", tags=["offline-delivery"])

SCHEMA_VERSION = "offline-delivery-ui-status/v1"

# Directory name is a contract with scripts/lib/offline-report.sh — it must be
# "offline-reports" (NOT "reports", which restore.sh wipes on rollback).
OFFLINE_REPORTS_DIRNAME = "offline-reports"

MANIFEST_FILENAME = "DEPLOYMENT_MANIFEST.json"
MANIFEST_KNOWN_SCHEMAS = frozenset({"hospital-offline-delivery/v1"})

# kind -> (filename prefix, known schema_versions)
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
}

# Reports are small JSON receipts; anything above this is malformed output.
MAX_REPORT_BYTES = 5 * 1024 * 1024

REDACTED = "***redacted***"

# Timestamp embedded in receipt filenames: offline-<kind>-report-YYYYmmdd-HHMMSS.json
_TS_RE = re.compile(r"^(\d{8}-\d{6})")

# String-content (regex, replacement) masking applied anywhere a string appears
# (defense in depth: the writer is supposed to never emit secrets, but a
# warning/detail free-text like "POSTGRES_PASSWORD=hunter2" or
# "https://user:pw@host" must not reach the UI). Replacement may reference groups
# so the key name / scheme stays visible while only the secret value is dropped.
_SECRET_VALUE_PATTERNS = (
    (re.compile(r"sk-[A-Za-z0-9]{8,}"), REDACTED),
    (re.compile(r"Bearer\s+\S+"), REDACTED),
    # KEY=VALUE / KEY: VALUE free-text where the key name looks sensitive; keep
    # the key + separator (group 1), drop the value.
    (
        re.compile(
            r"(?i)([A-Za-z0-9_]*"
            r"(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|"
            r"private[_-]?key|encryption[_-]?key|credential)"
            r"[A-Za-z0-9_]*\s*[=:]\s*)\S+"
        ),
        r"\1" + REDACTED,
    ),
    # URL basic-auth: scheme://user:password@host -> keep scheme://user: and @host.
    (re.compile(r"(?i)([a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s/@]+(@)"), r"\1" + REDACTED + r"\2"),
)

# Field-NAME fragments that denote a SECRET VALUE holder: such a field's string
# value is wholesale-masked. Bare "key"/"keys" are intentionally NOT here - in
# these receipts a field literally named "key" holds a config item NAME (e.g.
# {"key": "DOMAIN_NAME"}), and keys_requiring_manual_entry is a list of key NAMES
# (operator hints). Masking those would hide exactly what the status page exists
# to show. Actual secret VALUES are still caught by the string-content patterns
# regardless of field name. Booleans/numbers always pass through.
_SENSITIVE_KEY_SUBSTRINGS = (
    "password",
    "passwd",
    "secret",
    "token",
    "credential",
    "apikey",
    "api_key",
    "private_key",
    "access_key",
    "encryption_key",
    "authorization",
)


def _key_is_sensitive(key: str) -> bool:
    k = key.lower()
    if k in ("key", "keys"):
        # Structural field holding a config item NAME, not a secret value.
        return False
    if any(s in k for s in _SENSITIVE_KEY_SUBSTRINGS):
        return True
    # Fields ending in "key" (signing_key, llm_key, *_api_key, ...) hold a value.
    return k.endswith("key")


def _mask_string(value: str) -> str:
    for pattern, replacement in _SECRET_VALUE_PATTERNS:
        value = pattern.sub(replacement, value)
    return value


def _redact(value: Any, *, key: str = "") -> Any:
    """Recursively mask secret-looking content in a parsed report."""
    if isinstance(value, dict):
        return {str(k): _redact(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(item, key=key) for item in value]
    if isinstance(value, str):
        if key and _key_is_sensitive(key):
            return REDACTED
        return _mask_string(value)
    # bool / int / float / None pass through (configured flags, counters).
    return value


def _offline_reports_dir() -> Path:
    return Path(get_settings().storage_root) / OFFLINE_REPORTS_DIRNAME


def _iso_mtime(path: Path) -> Optional[str]:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(
            timespec="seconds"
        )
    except OSError:
        return None


def _timestamp_key(name: str, prefix: str) -> str:
    """Extract the YYYYmmdd-HHMMSS portion after the kind prefix ('' if absent)."""
    match = _TS_RE.match(name[len(prefix):])
    return match.group(1) if match else ""


def _pick_latest(
    reports_dir: Path, prefix: str
) -> tuple[Optional[Path], Optional[str]]:
    """Latest receipt of one kind: newest filename timestamp; ties (same
    timestamp, different file) resolved by mtime with a warning."""
    try:
        candidates = [
            p
            for p in reports_dir.iterdir()
            # isascii(): receipt filenames are pure ASCII by contract; this also
            # keeps surrogate-escaped (non-UTF-8) names out of the JSON response.
            if p.is_file()
            and p.name.isascii()
            and p.name.startswith(prefix)
            and p.name.endswith(".json")
        ]
    except OSError:
        return None, None
    if not candidates:
        return None, None

    def sort_key(path: Path) -> tuple[str, float]:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        return (_timestamp_key(path.name, prefix), mtime)

    candidates.sort(key=sort_key, reverse=True)
    latest = candidates[0]
    warning: Optional[str] = None
    if len(candidates) > 1:
        latest_ts = _timestamp_key(latest.name, prefix)
        runner_up = candidates[1]
        if latest_ts and _timestamp_key(runner_up.name, prefix) == latest_ts:
            warning = (
                f"发现同时间戳回执 {latest.name} 与 {runner_up.name}，"
                f"已按文件修改时间选取 {latest.name}"
            )
    return latest, warning


def _load_entry(path: Path, kind: str, known_schemas: frozenset[str]) -> dict[str, Any]:
    """Read one receipt file into a tolerant entry envelope. Never raises."""
    entry: dict[str, Any] = {
        "kind": kind,
        "file": path.name,
        "status": "ok",
        "reason": None,
        "schema_version": None,
        "created_at": None,
        "ok": None,
        "blockers": [],
        "warnings": [],
        "next_actions": [],
        "mtime": _iso_mtime(path),
        "report": None,
    }
    try:
        size = path.stat().st_size
    except OSError as exc:
        entry["status"] = "unreadable"
        entry["reason"] = f"无法读取文件属性: {exc}"
        return entry
    if size > MAX_REPORT_BYTES:
        entry["status"] = "oversize"
        entry["reason"] = (
            f"回执文件 {size} 字节，超过 {MAX_REPORT_BYTES} 字节上限，已跳过读取；"
            "请检查生成脚本是否把大对象写进了回执"
        )
        return entry
    try:
        raw = path.read_text(encoding="utf-8")
        parsed = json.loads(raw)
    # RecursionError: json.loads on pathologically deep nesting is NOT a
    # JSONDecodeError; it must not break the whole status endpoint.
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        entry["status"] = "unreadable"
        entry["reason"] = f"JSON 解析失败（文件损坏或写入未完成）: {exc}"
        return entry
    if not isinstance(parsed, dict):
        entry["status"] = "unreadable"
        entry["reason"] = "回执顶层不是 JSON 对象"
        return entry

    schema = parsed.get("schema_version")
    entry["schema_version"] = schema if isinstance(schema, str) else None
    if entry["schema_version"] not in known_schemas:
        entry["status"] = "unknown_schema"
        entry["reason"] = (
            f"schema_version 不在已知集合 {sorted(known_schemas)} 中: {schema!r}"
        )
        return entry

    try:
        report = _redact(parsed)
    except RecursionError:
        # Parse succeeded just under the recursion limit but redaction starts
        # from a deeper frame; treat as unreadable rather than 500.
        entry["status"] = "unreadable"
        entry["reason"] = "回执嵌套层级过深，无法安全脱敏，已跳过"
        return entry
    entry["report"] = report
    created_at = report.get("created_at")
    entry["created_at"] = created_at if isinstance(created_at, str) else None
    if isinstance(report.get("ok"), bool):
        entry["ok"] = report["ok"]
    for field in ("blockers", "warnings", "next_actions"):
        value = report.get(field)
        if isinstance(value, list):
            entry[field] = [str(item) for item in value]
    return entry


_EMPTY_NEXT_ACTIONS = [
    "尚未发现任何离线交付回执。请在医院侧交付目录依次执行 ./check-env.sh、"
    "./install.sh、./import-seed.sh --execute、./verify.sh，"
    "回执会自动发布到 <storage_root>/offline-reports/ 并在此页面展示。",
]


@router.get("/status")
def get_offline_delivery_status(
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    """Aggregate the latest offline delivery receipts (read-only).

    Always returns HTTP 200: a missing/empty receipts directory is a normal
    "not yet deployed" state, and a single broken receipt never breaks the
    others.
    """
    reports_dir = _offline_reports_dir()
    warnings: list[str] = []

    latest_reports: dict[str, Optional[dict[str, Any]]] = {
        kind: None for kind in REPORT_KINDS
    }
    manifest_entry: Optional[dict[str, Any]] = None

    if reports_dir.is_dir():
        manifest_path = reports_dir / MANIFEST_FILENAME
        if manifest_path.is_file():
            manifest_entry = _load_entry(manifest_path, "manifest", MANIFEST_KNOWN_SCHEMAS)
            if manifest_entry["status"] != "ok":
                warnings.append(
                    f"[manifest] {MANIFEST_FILENAME}: {manifest_entry['reason']}"
                )
        for kind, (prefix, known_schemas) in REPORT_KINDS.items():
            latest_path, tie_warning = _pick_latest(reports_dir, prefix)
            if latest_path is None:
                continue
            if tie_warning:
                warnings.append(f"[{kind}] {tie_warning}")
            entry = _load_entry(latest_path, kind, known_schemas)
            latest_reports[kind] = entry
            if entry["status"] != "ok":
                warnings.append(f"[{kind}] {entry['file']}: {entry['reason']}")

    has_any_receipt = manifest_entry is not None or any(
        entry is not None for entry in latest_reports.values()
    )
    empty = not has_any_receipt

    # middle-sync receipts normally live on the middle machine, not in the
    # hospital storage volume — absence must NOT degrade the summary.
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
    summary = {
        "ok": verify_entry["ok"] if verify_readable else None,
        "last_verified_at": verify_entry["created_at"] if verify_readable else None,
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
