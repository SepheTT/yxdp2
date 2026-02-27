from __future__ import annotations

import hashlib
import json
import re
from typing import Any


_FINDING_ID_SANITIZE = re.compile(r"[^a-zA-Z0-9_-]+")


def _slug_rule_id(value: str, *, max_len: int = 48) -> str:
    text = _FINDING_ID_SANITIZE.sub("_", str(value or "").strip()).strip("_")
    return (text or "auto")[:max_len]


def ensure_finding_id(
    finding: dict[str, Any],
    *,
    index: int,
    seen: set[str] | None = None,
) -> str:
    """Ensure a finding has a stable, non-empty ID under one shared contract."""
    existing = str(finding.get("finding_id") or "").strip()
    if existing and (seen is None or existing not in seen):
        finding["finding_id"] = existing
        if seen is not None:
            seen.add(existing)
        return existing

    review_type = str(finding.get("review_type") or "review").strip() or "review"
    rule_id = str(finding.get("rule_id") or "rule").strip() or "rule"
    candidate = f"{review_type}::{_slug_rule_id(rule_id)}::{max(1, int(index))}"

    if seen is None:
        finding["finding_id"] = candidate
        return candidate

    deduped = candidate
    serial = 1
    while deduped in seen:
        serial += 1
        deduped = f"{candidate}_{serial}"
    finding["finding_id"] = deduped
    seen.add(deduped)
    return deduped


def backfill_finding_ids(findings: list[dict[str, Any]]) -> None:
    seen: set[str] = set()
    for idx, finding in enumerate(findings, start=1):
        ensure_finding_id(finding, index=idx, seen=seen)


def stable_merge_fallback_key(
    finding: dict[str, Any],
    *,
    review_type: str = "",
) -> str:
    """Create a deterministic merge key when rule/medication/finding_id are all missing."""
    rt = str(review_type or finding.get("review_type") or "review").strip() or "review"
    payload = {
        "checkpoint": str(finding.get("checkpoint") or ""),
        "finding_type": str(finding.get("finding_type") or ""),
        "reasoning_path": str(finding.get("reasoning_path") or "")[:180],
        "recommendation": str(finding.get("recommendation") or "")[:180],
        "risk_level": str(finding.get("risk_level") or ""),
        "target_medication": str(finding.get("target_medication") or ""),
        "target_medications": [str(item or "") for item in (finding.get("target_medications") or [])[:5]],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
    return f"{rt}::__auto_{digest}"
