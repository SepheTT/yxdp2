from __future__ import annotations

from dataclasses import dataclass
from typing import Any


FindingKey = tuple[str, str, str, str, str]
EvidenceKey = tuple[str, str, str, str, str, str, str]


@dataclass(frozen=True)
class RuntimeComparison:
    missing_findings: tuple[FindingKey, ...] = ()
    extra_findings: tuple[FindingKey, ...] = ()
    missing_evidence: tuple[EvidenceKey, ...] = ()
    extra_evidence: tuple[EvidenceKey, ...] = ()
    baseline_breakdown: dict[str, int] | None = None
    candidate_breakdown: dict[str, int] | None = None

    @property
    def is_equivalent(self) -> bool:
        return (
            not self.missing_findings
            and not self.extra_findings
            and not self.missing_evidence
            and not self.extra_evidence
            and self.baseline_breakdown == self.candidate_breakdown
        )


def compare_runtime_payloads(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
) -> RuntimeComparison:
    """Compare hardcoded-vs-declarative runtime outputs.

    Volatile identifiers and timestamps are intentionally ignored. The key set
    mirrors the V2 migration acceptance: finding semantics, evidence anchoring,
    and audit evidence-status buckets must stay stable unless a PR explicitly
    documents the difference.
    """
    baseline_findings = _finding_key_set(_extract_findings(baseline))
    candidate_findings = _finding_key_set(_extract_findings(candidate))
    baseline_evidence = _evidence_key_set(_extract_evidence(baseline))
    candidate_evidence = _evidence_key_set(_extract_evidence(candidate))
    baseline_breakdown = _extract_breakdown(baseline)
    candidate_breakdown = _extract_breakdown(candidate)

    return RuntimeComparison(
        missing_findings=tuple(sorted(baseline_findings - candidate_findings)),
        extra_findings=tuple(sorted(candidate_findings - baseline_findings)),
        missing_evidence=tuple(sorted(baseline_evidence - candidate_evidence)),
        extra_evidence=tuple(sorted(candidate_evidence - baseline_evidence)),
        baseline_breakdown=baseline_breakdown,
        candidate_breakdown=candidate_breakdown,
    )


def _extract_findings(payload: dict[str, Any]) -> list[dict[str, Any]]:
    findings = payload.get("findings") if isinstance(payload, dict) else []
    return [dict(item) for item in findings if isinstance(item, dict)] if isinstance(findings, list) else []


def _extract_evidence(payload: dict[str, Any]) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    raw_evidence = payload.get("evidence") if isinstance(payload, dict) else []
    if isinstance(raw_evidence, list):
        evidence.extend(dict(item) for item in raw_evidence if isinstance(item, dict))
    for finding in _extract_findings(payload):
        nested = finding.get("evidence")
        if isinstance(nested, list):
            evidence.extend(dict(item) for item in nested if isinstance(item, dict))
    return evidence


def _finding_key_set(findings: list[dict[str, Any]]) -> set[FindingKey]:
    return {_finding_key(row) for row in findings}


def _finding_key(row: dict[str, Any]) -> FindingKey:
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    return (
        _str(row.get("rule_code") or payload.get("rule_code") or row.get("checkpoint_id")),
        _str(row.get("source")),
        _str(row.get("evidence_status")),
        _str(row.get("capability_type")),
        _str(row.get("finding_type")),
    )


def _evidence_key_set(evidence: list[dict[str, Any]]) -> set[EvidenceKey]:
    return {_evidence_key(row) for row in evidence}


def _evidence_key(row: dict[str, Any]) -> EvidenceKey:
    return (
        _str(row.get("anchor_owner_kind")),
        _str(row.get("source_kind")),
        _str(row.get("source_id")),
        _str(row.get("source_chunk_id") or row.get("kb_chunk_id")),
        _str(row.get("chart_section_id")),
        _str(row.get("page_no")),
        _clean_quote(row.get("quote_text")),
    )


def _extract_breakdown(payload: dict[str, Any]) -> dict[str, int]:
    raw = payload.get("evidence_status_breakdown")
    if not isinstance(raw, dict):
        audit = payload.get("audit")
        if isinstance(audit, dict):
            raw = audit.get("evidence_status_breakdown")
    if not isinstance(raw, dict):
        return {}
    return {
        str(key): int(value or 0)
        for key, value in raw.items()
        if str(key)
    }


def _str(value: Any) -> str:
    return str(value or "").strip()


def _clean_quote(value: Any) -> str:
    return " ".join(_str(value).split())
