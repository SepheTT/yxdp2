"""Shared offline report reader and redactor for read-only admin status APIs."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.core.config import get_settings


OFFLINE_REPORTS_DIRNAME = "offline-reports"
MANIFEST_FILENAME = "DEPLOYMENT_MANIFEST.json"
MANIFEST_KNOWN_SCHEMAS = frozenset({"hospital-offline-delivery/v1"})
MAX_REPORT_BYTES = 5 * 1024 * 1024
REDACTED = "***redacted***"

_TS_RE = re.compile(r"^(\d{8}-\d{6})")
_SECRET_VALUE_PATTERNS = (
    (re.compile(r"sk-[A-Za-z0-9]{8,}"), REDACTED),
    (re.compile(r"Bearer\s+\S+"), REDACTED),
    (
        re.compile(
            r"(?i)([A-Za-z0-9_]*"
            r"(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|"
            r"private[_-]?key|encryption[_-]?key|credential)"
            r"[A-Za-z0-9_]*\s*[=:]\s*)\S+"
        ),
        r"\1" + REDACTED,
    ),
    (re.compile(r"(?i)([a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s/@]+(@)"), r"\1" + REDACTED + r"\2"),
)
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
    "key_prefix",
)


def offline_reports_dir() -> Path:
    return Path(get_settings().storage_root) / OFFLINE_REPORTS_DIRNAME


def key_is_sensitive(key: str) -> bool:
    k = key.lower()
    if k in ("key", "keys"):
        return False
    if any(s in k for s in _SENSITIVE_KEY_SUBSTRINGS):
        return True
    return k.endswith("key")


def mask_string(value: str) -> str:
    for pattern, replacement in _SECRET_VALUE_PATTERNS:
        value = pattern.sub(replacement, value)
    return value


def redact(value: Any, *, key: str = "") -> Any:
    """Recursively mask secret-looking content in a parsed report."""
    if isinstance(value, dict):
        return {str(k): redact(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(item, key=key) for item in value]
    if isinstance(value, str):
        if key and key_is_sensitive(key):
            return REDACTED
        return mask_string(value)
    return value


def iso_mtime(path: Path) -> Optional[str]:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds")
    except OSError:
        return None


def timestamp_key(name: str, prefix: str) -> str:
    match = _TS_RE.match(name[len(prefix):])
    return match.group(1) if match else ""


def pick_latest(reports_dir: Path, prefix: str) -> tuple[Optional[Path], Optional[str]]:
    """Pick latest receipt by filename timestamp, breaking same-ts ties by mtime."""
    try:
        candidates = [
            p
            for p in reports_dir.iterdir()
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
        return (timestamp_key(path.name, prefix), mtime)

    candidates.sort(key=sort_key, reverse=True)
    latest = candidates[0]
    warning: Optional[str] = None
    if len(candidates) > 1:
        latest_ts = timestamp_key(latest.name, prefix)
        runner_up = candidates[1]
        if latest_ts and timestamp_key(runner_up.name, prefix) == latest_ts:
            warning = (
                f"发现同时间戳回执 {latest.name} 与 {runner_up.name}，"
                f"已按文件修改时间选取 {latest.name}"
            )
    return latest, warning


def load_entry(path: Path, kind: str, known_schemas: frozenset[str]) -> dict[str, Any]:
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
        "mtime": iso_mtime(path),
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
        parsed = json.loads(path.read_text(encoding="utf-8"))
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
        entry["reason"] = f"schema_version 不在已知集合 {sorted(known_schemas)} 中: {schema!r}"
        return entry

    try:
        report = redact(parsed)
    except RecursionError:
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


def load_manifest_entry(reports_dir: Path) -> tuple[Optional[dict[str, Any]], list[str]]:
    warnings: list[str] = []
    manifest_path = reports_dir / MANIFEST_FILENAME
    if not manifest_path.is_file():
        return None, warnings
    entry = load_entry(manifest_path, "manifest", MANIFEST_KNOWN_SCHEMAS)
    if entry["status"] != "ok":
        warnings.append(f"[manifest] {MANIFEST_FILENAME}: {entry['reason']}")
    return entry, warnings


def load_latest_report_entries(
    reports_dir: Path,
    report_kinds: dict[str, tuple[str, frozenset[str]]],
) -> tuple[dict[str, Optional[dict[str, Any]]], list[str]]:
    warnings: list[str] = []
    latest_reports: dict[str, Optional[dict[str, Any]]] = {kind: None for kind in report_kinds}
    if not reports_dir.is_dir():
        return latest_reports, warnings
    for kind, (prefix, known_schemas) in report_kinds.items():
        latest_path, tie_warning = pick_latest(reports_dir, prefix)
        if latest_path is None:
            continue
        if tie_warning:
            warnings.append(f"[{kind}] {tie_warning}")
        entry = load_entry(latest_path, kind, known_schemas)
        latest_reports[kind] = entry
        if entry["status"] != "ok":
            warnings.append(f"[{kind}] {entry['file']}: {entry['reason']}")
    return latest_reports, warnings
