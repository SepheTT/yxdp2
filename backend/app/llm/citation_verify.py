"""Citation verification using Instructor + Pydantic.

Validates that LLM-generated findings contain real citations by
checking that quote_text is a substring of the source context.
This prevents hallucinated citations — a critical issue in medical reviews.

Usage:
    from app.llm.citation_verify import verify_finding_citations, CitedFinding

    finding = CitedFinding(
        finding_type="drug_interaction",
        reasoning="阿司匹林与氯吡格雷双联抗血小板...",
        citations=[
            Citation(
                quote="推荐双联抗血小板治疗至少3个月",
                source_doc_title="脑卒中指南"
            )
        ],
    )
    result = verify_finding_citations(finding, source_texts={"脑卒中指南": "..."})
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from pydantic import BaseModel, field_validator, model_validator

logger = logging.getLogger(__name__)


# ─── Citation Models ─────────────────────────────────────────────────

class Citation(BaseModel):
    """A single citation with a verifiable source quote."""

    quote: str
    """Exact substring from the source document (case-insensitive match)."""

    source_doc_title: str = ""
    """Title of the source document this quote is from."""

    page_no: Optional[int] = None
    """Page number if available."""

    verified: bool = False
    """Set to True after verification passes."""


class CitedFinding(BaseModel):
    """A finding with citation verification."""

    finding_type: str
    risk_level: str = "medium"
    reasoning: str = ""
    recommendation: str = ""
    citations: list[Citation] = []

    # Source texts injected before validation
    _source_texts: dict[str, str] = {}

    @field_validator("citations", mode="after")
    @classmethod
    def validate_citations_not_empty(cls, v: list[Citation]) -> list[Citation]:
        """Warn if no citations provided (don't reject — some findings are valid without)."""
        if not v:
            logger.debug("Finding has no citations")
        return v


class VerificationResult(BaseModel):
    """Result of citation verification for a single finding."""

    finding_type: str
    total_citations: int
    verified_count: int
    unverified_count: int
    unverified_quotes: list[str]
    verification_ratio: float
    is_trustworthy: bool


# ─── Verification Functions ──────────────────────────────────────────

def _normalize_for_matching(text: str) -> str:
    """Normalize text for fuzzy substring matching."""
    import re
    text = text.lower().strip()
    # Collapse whitespace
    text = re.sub(r"\s+", "", text)
    return text


def _is_quote_in_source(quote: str, source_text: str, fuzzy_threshold: float = 0.8) -> bool:
    """Check if the quote appears in the source text.

    Uses exact substring match first, then falls back to fuzzy matching
    for minor differences (e.g., whitespace, punctuation).
    """
    if not quote or not source_text:
        return False

    norm_quote = _normalize_for_matching(quote)
    norm_source = _normalize_for_matching(source_text)

    # Exact normalized substring match
    if norm_quote in norm_source:
        return True

    # Short quotes: allow partial match (>80% of chars present)
    if len(norm_quote) < 20:
        # For very short quotes, require at least 80% char overlap
        match_chars = sum(1 for c in norm_quote if c in norm_source)
        if len(norm_quote) > 0 and match_chars / len(norm_quote) >= fuzzy_threshold:
            return True

    return False


def verify_finding_citations(
    finding: dict[str, Any],
    source_texts: dict[str, str],
    *,
    min_verification_ratio: float = 0.5,
) -> VerificationResult:
    """Verify citations in a finding against source texts.

    Args:
        finding: Finding dict with 'evidence' list of {quote_text, doc_title}.
        source_texts: Map of doc_title -> full document text.
        min_verification_ratio: Minimum fraction of citations that must verify.

    Returns:
        VerificationResult with verification statistics.
    """
    evidence = finding.get("evidence", [])
    total = len(evidence)
    verified = 0
    unverified_quotes: list[str] = []

    for item in evidence:
        quote = str(item.get("quote_text") or "").strip()
        doc_title = str(item.get("doc_title") or "").strip()

        if not quote:
            continue

        # Try matching against specific doc first, then all sources
        matched = False
        if doc_title and doc_title in source_texts:
            matched = _is_quote_in_source(quote, source_texts[doc_title])

        if not matched:
            for source_text in source_texts.values():
                if _is_quote_in_source(quote, source_text):
                    matched = True
                    break

        if matched:
            verified += 1
            item["_citation_verified"] = True
        else:
            unverified_quotes.append(quote[:100])
            item["_citation_verified"] = False

    ratio = verified / total if total > 0 else 1.0

    return VerificationResult(
        finding_type=str(finding.get("finding_type", "")),
        total_citations=total,
        verified_count=verified,
        unverified_count=total - verified,
        unverified_quotes=unverified_quotes,
        verification_ratio=ratio,
        is_trustworthy=ratio >= min_verification_ratio,
    )


def verify_all_findings(
    findings: list[dict[str, Any]],
    source_texts: dict[str, str],
    *,
    min_verification_ratio: float = 0.5,
) -> list[VerificationResult]:
    """Verify citations across all findings. Returns verification results."""
    results: list[VerificationResult] = []
    for finding in findings:
        result = verify_finding_citations(
            finding,
            source_texts,
            min_verification_ratio=min_verification_ratio,
        )
        results.append(result)

        if not result.is_trustworthy:
            logger.warning(
                "Finding '%s' has low citation verification: %d/%d (%.0f%%)",
                finding.get("finding_type", "unknown"),
                result.verified_count,
                result.total_citations,
                result.verification_ratio * 100,
            )

    return results


def build_source_texts_from_evidence(
    hits: list[dict[str, Any]],
) -> dict[str, str]:
    """Build source_texts lookup from evidence candidate hits.

    Groups hit texts by doc_title for citation verification.
    """
    source_map: dict[str, list[str]] = {}
    for hit in hits:
        doc_title = str(hit.get("doc_title") or "untitled")
        text = str(hit.get("text") or "")
        if text.strip():
            source_map.setdefault(doc_title, []).append(text)

    return {title: "\n".join(texts) for title, texts in source_map.items()}
