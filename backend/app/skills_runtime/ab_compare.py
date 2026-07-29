from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from typing import Any


# Plan §2.1.4 acceptance keys.
# finding key:    rule_code + source + evidence_status + capability_type
# evidence key:   anchor_owner_kind + source_kind + source_id + page_no
# artifact key:   artifact_kind + block_count
FindingKey = tuple[str, str, str, str]
EvidenceKey = tuple[str, str, str, str, str]
ArtifactKey = tuple[str, int]


@dataclass(frozen=True)
class RuntimeComparison:
    missing_findings: tuple[FindingKey, ...] = ()
    extra_findings: tuple[FindingKey, ...] = ()
    missing_evidence: tuple[EvidenceKey, ...] = ()
    extra_evidence: tuple[EvidenceKey, ...] = ()
    missing_artifacts: tuple[ArtifactKey, ...] = ()
    extra_artifacts: tuple[ArtifactKey, ...] = ()
    baseline_breakdown: dict[str, int] | None = None
    candidate_breakdown: dict[str, int] | None = None

    @property
    def is_equivalent(self) -> bool:
        return (
            not self.missing_findings
            and not self.extra_findings
            and not self.missing_evidence
            and not self.extra_evidence
            and not self.missing_artifacts
            and not self.extra_artifacts
            and self.baseline_breakdown == self.candidate_breakdown
        )


def compare_runtime_payloads(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
) -> RuntimeComparison:
    """Compare hardcoded-vs-declarative runtime outputs.

    Volatile identifiers and timestamps are intentionally ignored. The key set
    follows tasks/v1-v2-next-branches-2026-04-26.md §2.1.4 acceptance:
        - finding key:  rule_code + source + evidence_status + capability_type
        - evidence key: anchor_owner_kind + source_kind + source_id + page_no
        - artifact key: artifact_kind + block_count
    plus the audit ``evidence_status_breakdown``. Anything else (chunk ids,
    quote text wording, generated finding ids, timestamps) is intentionally
    out of scope so a wording-only diff doesn't trip the comparator.
    """
    baseline_findings = _finding_key_set(_extract_findings(baseline))
    candidate_findings = _finding_key_set(_extract_findings(candidate))
    baseline_evidence = _evidence_key_set(_extract_evidence(baseline))
    candidate_evidence = _evidence_key_set(_extract_evidence(candidate))
    baseline_artifacts = _artifact_key_set(_extract_artifacts(baseline))
    candidate_artifacts = _artifact_key_set(_extract_artifacts(candidate))
    baseline_breakdown = _extract_breakdown(baseline)
    candidate_breakdown = _extract_breakdown(candidate)

    return RuntimeComparison(
        missing_findings=tuple(sorted(baseline_findings - candidate_findings)),
        extra_findings=tuple(sorted(candidate_findings - baseline_findings)),
        missing_evidence=tuple(sorted(baseline_evidence - candidate_evidence)),
        extra_evidence=tuple(sorted(candidate_evidence - baseline_evidence)),
        missing_artifacts=tuple(sorted(baseline_artifacts - candidate_artifacts)),
        extra_artifacts=tuple(sorted(candidate_artifacts - baseline_artifacts)),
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


def _coerce_payload_dict(row: dict[str, Any]) -> dict[str, Any]:
    """Return the finding's payload as a dict, regardless of how the caller
    handed us the row.

    Three shapes are supported so callers can pass raw DB rows directly
    without first normalizing them:
      1. ``row['payload']`` is already a dict (the harness path).
      2. ``row['payload_json']`` is a JSON string (raw DB row from
         ``findings.payload_json``). Parsed lazily; malformed JSON returns
         ``{}`` so the comparator degrades gracefully.
      3. neither field — payload is absent, return ``{}``.
    """
    payload = row.get("payload")
    if isinstance(payload, dict):
        return payload
    raw = row.get("payload_json")
    if isinstance(raw, (str, bytes)):
        try:
            decoded = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        if isinstance(decoded, dict):
            return decoded
    return {}


def _finding_key(row: dict[str, Any]) -> FindingKey:
    payload = _coerce_payload_dict(row)
    # Plan §2.1.4 names this slot ``rule_code``, but the V1 hardcoded path
    # and the V2 declarative path label the same "rule identification" field
    # differently: V1 chart_qc compiler emits ``rule_code`` directly, V2
    # rule_engine emits ``rule_id`` (mirrored under the persisted
    # ``payload_json``), and earlier general-skill paths used ``checkpoint_id``
    # / ``_checkpoint_id``. Reading only the literal ``rule_code`` collapses
    # all V2 chart_qc blocked findings into a single bucket, hiding genuine
    # rule-level drift behind a count match. The fallback chain below treats
    # them as one logical key so missing/extra findings fingerprint the
    # actual rule, regardless of which path produced the row.
    rule_key = (
        row.get("rule_code")
        or payload.get("rule_code")
        or row.get("rule_id")
        or payload.get("rule_id")
        or row.get("checkpoint_id")
        or payload.get("checkpoint_id")
        or payload.get("_checkpoint_id")
    )
    return (
        _str(rule_key),
        _str(row.get("source")),
        _str(row.get("evidence_status")),
        _str(row.get("capability_type")),
    )


def _evidence_key_set(evidence: list[dict[str, Any]]) -> set[EvidenceKey]:
    return {_evidence_key(row) for row in evidence}


def _evidence_key(row: dict[str, Any]) -> EvidenceKey:
    return (
        _str(row.get("anchor_owner_kind")),
        _str(row.get("source_kind")),
        _str(row.get("source_id") or row.get("source_chunk_id") or row.get("kb_chunk_id")),
        # D11: the parse version is part of the identity. Without it, the same
        # source id from two different parses would compare as equal and an A/B
        # run could report "no evidence change" across a reparse.
        _str(row.get("source_parse_run_id") or row.get("parse_run_id")),
        _str(row.get("page_no")),
    )


def _extract_artifacts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    raw = payload.get("artifacts") if isinstance(payload, dict) else []
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, dict)]


def _artifact_key_set(artifacts: list[dict[str, Any]]) -> set[ArtifactKey]:
    counts: Counter[str] = Counter()
    for item in artifacts:
        kind = _str(item.get("artifact_kind"))
        counts[kind] += _block_count(item)
    return {(kind, count) for kind, count in counts.items()}


def _block_count(artifact: dict[str, Any]) -> int:
    content = artifact.get("content") or artifact.get("content_json") or artifact
    if isinstance(content, dict):
        sections = content.get("sections")
        if isinstance(sections, list):
            return len(sections)
    blocks = artifact.get("blocks")
    if isinstance(blocks, list):
        return len(blocks)
    return 1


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
