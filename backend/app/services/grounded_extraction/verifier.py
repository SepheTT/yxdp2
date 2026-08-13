from __future__ import annotations

from typing import Any

from app.parsing.native_document_packet import sha256_uri
from app.services.document_distillation_scope import canonical_hash, verify_evidence_span
from app.services.grounded_extraction.schemas import (
    ExtractionCandidate,
    GroundedFact,
    GroundedSourceRef,
    SourceUnit,
)


def verify_candidate(
    candidate: ExtractionCandidate,
    *,
    source_unit: SourceUnit,
    expected_source_version: str | None = None,
) -> GroundedFact:
    reason_codes: list[str] = []
    alignment = str(candidate.alignment_status or "unaligned").lower()
    if expected_source_version and source_unit.locator.source_version != expected_source_version:
        reason_codes.append("source_version_drift")
    if source_unit.text_hash != sha256_uri(source_unit.text):
        reason_codes.append("source_hash_mismatch")
    if source_unit.locator.source_text_hash != source_unit.text_hash:
        reason_codes.append("source_hash_mismatch")
    # LangExtract may omit its char interval and report ``unaligned`` even
    # when the returned text is a unique verbatim span.  The platform's own
    # source verifier is authoritative in that case; fuzzy/lesser/greater
    # alignment remains non-promotable.
    if alignment not in {"match_exact", "exact", "unaligned"}:
        reason_codes.append("alignment_not_exact")

    verified_span: dict[str, Any] | None = None
    if not reason_codes:
        try:
            verified_span = verify_evidence_span(source_unit.text, candidate.extraction_text)
        except ValueError as exc:
            reason_codes.append(str(exc))
    if verified_span is not None and candidate.char_start is not None and candidate.char_end is not None:
        if (
            int(candidate.char_start) != int(verified_span["raw_start_offset"])
            or int(candidate.char_end) != int(verified_span["raw_end_offset"])
        ):
            reason_codes.append("interval_mismatch")
            verified_span = None

    if "source_version_drift" in reason_codes or "source_hash_mismatch" in reason_codes:
        alignment_status = "source_drift"
    elif "evidence_span_ambiguous" in reason_codes:
        alignment_status = "ambiguous"
    elif alignment in {"match_fuzzy", "match_greater", "match_lesser", "fuzzy"}:
        alignment_status = "fuzzy"
    elif verified_span is not None and not reason_codes:
        alignment_status = "exact"
    else:
        alignment_status = "unaligned"

    source_refs = []
    if verified_span is not None and not reason_codes:
        source_refs = [
            GroundedSourceRef(
                locator=source_unit.locator,
                quote_text=str(verified_span["quote_text"]),
                quote_hash=str(verified_span["quote_hash"]),
                raw_start_offset=int(verified_span["raw_start_offset"]),
                raw_end_offset=int(verified_span["raw_end_offset"]),
                normalized_match_hash=str(verified_span["normalized_match_hash"]),
            )
        ]

    fact_payload = {
        "fact_type": candidate.fact_type,
        "extraction_text": candidate.extraction_text,
        "attributes": candidate.attributes,
        "source_unit_id": source_unit.unit_id,
    }
    return GroundedFact(
        fact_id="gfact_" + canonical_hash(fact_payload).split(":", 1)[-1][:24],
        fact_type=candidate.fact_type,
        value={"text": candidate.extraction_text, **candidate.attributes},
        status="verified" if source_refs and not reason_codes else "review_required",
        alignment_status=alignment_status,
        source_refs=source_refs,
        reason_codes=list(dict.fromkeys(reason_codes)),
    )
