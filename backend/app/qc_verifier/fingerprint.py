"""Deterministic identifiers for Chart QC verifier rows."""
from __future__ import annotations

import hashlib
from typing import Iterable


def _clean(value: object) -> str:
    return " ".join(str(value or "").split()).strip()


def _stable_list(values: Iterable[object] | None) -> list[str]:
    return sorted({text for value in values or [] for text in [_clean(value)] if text})


def _digest(parts: list[str]) -> str:
    raw = "\0".join(parts).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def compute_bundle_fingerprint(
    *,
    qc_type: str,
    rule_code: str,
    subject_type: str | None,
    subject_ref: str | None,
    chart_document_ids: list[str] | None = None,
    chart_section_ids: list[str] | None = None,
    source_file_ids: list[str] | None = None,
) -> str:
    parts = [
        "bundle",
        _clean(qc_type),
        _clean(rule_code),
        _clean(subject_type),
        _clean(subject_ref),
        "chart_documents",
        *(_stable_list(chart_document_ids)),
        "chart_sections",
        *(_stable_list(chart_section_ids)),
        "source_files",
        *(_stable_list(source_file_ids)),
    ]
    return _digest(parts)


def compute_finding_fingerprint(
    *,
    qc_type: str,
    rule_code: str,
    subject_type: str | None,
    subject_ref: str | None,
    bundle_fingerprint: str | None,
    evidence_quotes: list[str] | None = None,
) -> str:
    parts = [
        "finding",
        _clean(qc_type),
        _clean(rule_code),
        _clean(subject_type),
        _clean(subject_ref),
        _clean(bundle_fingerprint),
        "quotes",
        *(_stable_list(evidence_quotes)),
    ]
    return _digest(parts)


def compute_synth_qc_finding_id(
    *,
    review_run_id: str,
    qc_type: str,
    rule_code: str,
    subject_type: str | None,
    subject_ref: str | None,
    bundle_fingerprint: str | None,
) -> str:
    raw = "|".join(
        [
            review_run_id,
            qc_type,
            rule_code,
            subject_type or "",
            subject_ref or "",
            bundle_fingerprint or "",
        ]
    )
    return f"{review_run_id}::synth::{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"
