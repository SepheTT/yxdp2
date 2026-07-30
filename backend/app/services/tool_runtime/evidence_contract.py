from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from app.services.tool_runtime.evidence_tokens import (
    EvidenceTokenLedger,
    PLATFORM_EVIDENCE_SOURCE_FIELDS,
    expand_token_to_evidence_item,
)


_RESULT_JSON_PATH = "/output/result.json"
_MAX_RESULT_JSON_CHARS = 8 * 1024 * 1024


@dataclass(frozen=True)
class EvidenceContractCheck:
    ok: bool
    parsed: Any | None
    rewritten: Any | None
    summary: dict[str, Any]
    error: str | None = None


def is_evidence_contract_result_json_path(path: str) -> bool:
    normalized = str(path or "").strip()
    if not normalized:
        return False
    try:
        resolved = str(PurePosixPath(normalized))
    except (TypeError, ValueError):
        return False
    return resolved == _RESULT_JSON_PATH


def validate_result_json_evidence_contract_content(
    content: str,
    *,
    ledger: EvidenceTokenLedger,
) -> EvidenceContractCheck:
    try:
        parsed = json.loads(content)
    except ValueError as exc:
        return EvidenceContractCheck(
            ok=False,
            parsed=None,
            rewritten=None,
            summary=_build_summary(ledger=ledger, status="invalid_json", violations=[
                {"reason": "invalid_json", "detail": str(exc)[:300]},
            ]),
            error=f"invalid /output/result.json: {exc}",
        )
    return rewrite_result_json_evidence_contract(parsed, ledger=ledger)


def rewrite_result_json_evidence_contract(
    result_obj: Any,
    *,
    ledger: EvidenceTokenLedger,
) -> EvidenceContractCheck:
    rewritten = _deep_copy_jsonish(result_obj)
    stats = {
        "referenced_count": 0,
        "expanded_count": 0,
        "legacy_reference_count": 0,
        "invalid_token_count": 0,
        "token_source_conflict_count": 0,
        "evidence_item_count": 0,
        "evidence_array_count": 0,
    }
    referenced_tokens: set[str] = set()
    violations: list[dict[str, Any]] = []
    _rewrite_node(
        rewritten,
        ledger=ledger,
        path="$",
        stats=stats,
        referenced_tokens=referenced_tokens,
        violations=violations,
    )
    status = "failed" if violations else "passed"
    summary = _build_summary(
        ledger=ledger,
        status=status,
        stats=stats,
        referenced_tokens=referenced_tokens,
        violations=violations,
    )
    if violations:
        return EvidenceContractCheck(
            ok=False,
            parsed=result_obj,
            rewritten=None,
            summary=summary,
            error=_format_violation_error(violations),
        )
    return EvidenceContractCheck(
        ok=True,
        parsed=result_obj,
        rewritten=rewritten,
        summary=summary,
    )


def finalize_result_json_evidence_contract(
    *,
    session: Any,
    ledger: EvidenceTokenLedger,
) -> dict[str, Any]:
    ok, raw = session.read_text_file(_RESULT_JSON_PATH, max_chars=_MAX_RESULT_JSON_CHARS)
    if not ok:
        return _build_summary(ledger=ledger, status="not_found")
    check = validate_result_json_evidence_contract_content(raw, ledger=ledger)
    if not check.ok:
        raise ValueError(check.error or "evidence token contract failed")
    rewritten = json.dumps(check.rewritten, ensure_ascii=False)
    if rewritten != raw:
        write_ok, err = session.write_text_file(_RESULT_JSON_PATH, rewritten, append=False)
        if not write_ok:
            raise ValueError(f"failed to rewrite /output/result.json evidence tokens: {err}")
    summary = dict(check.summary)
    summary["rewritten"] = rewritten != raw
    return summary


def _extract_token_id(item: dict[str, Any]) -> str | None:
    for key in ("evidence_token_id", "token_id"):
        raw = item.get(key)
        if raw is not None and str(raw).strip():
            return str(raw).strip()
    provenance = item.get("provenance")
    if isinstance(provenance, dict):
        raw = provenance.get("evidence_token_id")
        if raw is not None and str(raw).strip():
            return str(raw).strip()
    return None


def _has_platform_source_fields(item: dict[str, Any]) -> bool:
    for field in PLATFORM_EVIDENCE_SOURCE_FIELDS:
        if field not in item:
            continue
        value = item.get(field)
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return True
    provenance = item.get("provenance")
    if isinstance(provenance, dict):
        for field in PLATFORM_EVIDENCE_SOURCE_FIELDS:
            if field not in provenance:
                continue
            value = provenance.get(field)
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            return True
    return False


def _rewrite_node(
    node: Any,
    *,
    ledger: EvidenceTokenLedger,
    path: str,
    stats: dict[str, int],
    referenced_tokens: set[str],
    violations: list[dict[str, Any]],
) -> None:
    if isinstance(node, dict):
        evidence = node.get("evidence")
        if isinstance(evidence, list):
            stats["evidence_array_count"] += 1
            for idx, item in enumerate(evidence):
                item_path = f"{path}.evidence[{idx}]"
                _rewrite_evidence_item(
                    evidence,
                    idx,
                    item,
                    ledger=ledger,
                    path=item_path,
                    stats=stats,
                    referenced_tokens=referenced_tokens,
                    violations=violations,
                )
        for key, value in list(node.items()):
            if key == "evidence":
                continue
            _rewrite_node(
                value,
                ledger=ledger,
                path=f"{path}.{key}",
                stats=stats,
                referenced_tokens=referenced_tokens,
                violations=violations,
            )
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            _rewrite_node(
                item,
                ledger=ledger,
                path=f"{path}[{idx}]",
                stats=stats,
                referenced_tokens=referenced_tokens,
                violations=violations,
            )


def _rewrite_evidence_item(
    evidence: list[Any],
    idx: int,
    item: Any,
    *,
    ledger: EvidenceTokenLedger,
    path: str,
    stats: dict[str, int],
    referenced_tokens: set[str],
    violations: list[dict[str, Any]],
) -> None:
    stats["evidence_item_count"] += 1
    if not isinstance(item, dict):
        stats["legacy_reference_count"] += 1
        violations.append({"path": path, "reason": "evidence_item_not_object"})
        return

    token_id = _extract_token_id(item)
    has_source_fields = _has_platform_source_fields(item)
    if not token_id:
        if has_source_fields:
            stats["legacy_reference_count"] += 1
            violations.append({"path": path, "reason": "legacy_source_without_token"})
        return
    if has_source_fields:
        stats["token_source_conflict_count"] += 1
        violations.append({
            "path": path,
            "reason": "token_with_agent_source_fields",
            "evidence_token_id": token_id,
        })
        return
    token = ledger.resolve(token_id)
    if token is None:
        stats["invalid_token_count"] += 1
        violations.append({
            "path": path,
            "reason": "unknown_evidence_token",
            "evidence_token_id": token_id,
        })
        return
    referenced_tokens.add(token_id)
    stats["referenced_count"] += 1
    stats["expanded_count"] += 1
    evidence[idx] = expand_token_to_evidence_item(token, original_item=item)


def _build_summary(
    *,
    ledger: EvidenceTokenLedger,
    status: str,
    stats: dict[str, int] | None = None,
    referenced_tokens: set[str] | None = None,
    violations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    stats = stats or {}
    referenced_tokens = referenced_tokens or set()
    violations = violations or []
    minted_count = len(ledger)
    invalid_count = (
        int(stats.get("invalid_token_count", 0))
        + int(stats.get("legacy_reference_count", 0))
        + int(stats.get("token_source_conflict_count", 0))
    )
    summary = {
        "status": status,
        "minted_token_count": minted_count,
        "referenced_token_count": int(stats.get("referenced_count", 0)),
        "unused_token_count": max(0, minted_count - len(referenced_tokens)),
        "invalid_reference_count": invalid_count,
        "legacy_reference_count": int(stats.get("legacy_reference_count", 0)),
        "unknown_token_count": int(stats.get("invalid_token_count", 0)),
        "token_source_conflict_count": int(stats.get("token_source_conflict_count", 0)),
        "expanded_evidence_count": int(stats.get("expanded_count", 0)),
        "evidence_item_count": int(stats.get("evidence_item_count", 0)),
        "evidence_array_count": int(stats.get("evidence_array_count", 0)),
        # Host-only: the tokens the *final* result actually references, after
        # validation. Only these may become knowledge sources — a minted but
        # uncited token must never be projected. Ids are host-minted, so nothing
        # here originates in model output.
        "referenced_token_ids": sorted(referenced_tokens),
        "tokens": ledger.public_trace_summary().get("tokens", []),
    }
    if violations:
        summary["violations"] = violations[:20]
    return summary


def _format_violation_error(violations: list[dict[str, Any]]) -> str:
    first = violations[0] if violations else {}
    reason = first.get("reason") or "unknown_violation"
    path = first.get("path") or "$"
    return f"evidence token contract failed at {path}: {reason}"


def _deep_copy_jsonish(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))
