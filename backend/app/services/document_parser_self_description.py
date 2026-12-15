"""Parser self-descriptions are not document text.

The MinerU VLM sometimes answers a text-free region (QR code, ruler line,
colour bar) with a sentence about the image instead of the region's text, e.g.
"The image provided is a QR code. ... no textual content can be extracted
...". Raw payload and IR keep it verbatim for traceability; the retrieval
projection excludes it.

Matching is deliberately template-based. Each pattern must match the *whole*
block, and every template ends in a parser-specific refusal (no text could be
extracted / the OCR output is empty / an exact placeholder). Words such as
"OCR", "QR code", "legible" or "blurry" are never sufficient on their own, so
authored English prose ("The image below shows the QR code used to verify
...") is never matched. A block containing any CJK character never matches.
Templates were collected from the frozen 12-15 sample (middle machine 312+22
chunks, local 22); widen them only with a new real sample plus negatives.
"""
from __future__ import annotations

import re
from typing import Any

PARSER_SELF_DESCRIPTION_POLICY = "parser_self_description_exclusion/v1"
PARSER_SELF_DESCRIPTION_REASON = "projection_policy_parser_self_description"
# Text produced by the document parser. Human-confirmed supplements and every
# other source keep their text even if it happens to read like a refusal.
PARSER_TEXT_SOURCE_TYPES = frozenset({"mineru_document_block", "structured_page_text_fallback"})

_CJK = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
_MAX_CHARS = 1000

# Whole-block placeholders asserting the region holds no text. Placeholders
# that say text exists but could not be read ("[Unreadable]", "[Illegible]")
# are an OCR-quality signal and are deliberately kept.
_PLACEHOLDER = re.compile(r"\[(?:QR Code|Barcode|No text(?: detected)?|Empty)\]", re.IGNORECASE)
_NO_TEXT = r"no (?:discernible |legible |readable )?text(?: or (?:characters|symbols))?"
_TEMPLATES = tuple(
    re.compile(pattern, re.DOTALL)
    for pattern in (
        # QR-code refusal.
        r"The image provided is a QR code(?:\.| and)[^\n]{0,400}?"
        r"no textual content can be extracted"
        r"(?: from this image| or converted)?(?: according to the specified guidelines)?\.",
        # Bare "no text" statement, optionally explaining ignored lines.
        r"The image contains " + _NO_TEXT + r"\."
        r"(?: The (?:vertical|horizontal) lines? (?:is|are) (?:a )?stylistic or background elements?"
        r" and must be ignored according to the rules\.)?",
        r"The image is too blurry to recognize any text content\.",
        # Any self-description ending in the parser's empty-output declaration
        # (also catches leaked prompt rules such as "Rule 4 (Edge Noise Strategy)").
        r"The image (?:contains|displays|provided|is)\b.{0,600}?"
        r"Therefore, the correct(?:ed)? OCR (?:output|text) is(?: an empty string| empty)?[.:]\s*"
        r"(?:\(No text to output\)|```text\s*\[No text detected\](?:\s*```)?)",
        # Description of a non-text graphic ending in an explicit no-text finding.
        r"The image (?:contains|displays) [^\n]{0,400}?"
        r"(?:but no textual content is present to extract\."
        r"|There is no actual text or punctuation present in the image that should be transcribed[^.\n]{0,40}\."
        r"|No readable text or reaction conditions are present\.)",
    )
)


def is_parser_self_description(text: Any) -> bool:
    value = str(text or "").strip()
    if not value or len(value) > _MAX_CHARS or _CJK.search(value):
        return False
    if _PLACEHOLDER.fullmatch(value):
        return True
    return any(template.fullmatch(value) for template in _TEMPLATES)


def parser_self_description_block_ids(
    document_ir: dict[str, Any],
    *,
    skip_roles: frozenset[str] = frozenset(),
    skip_kinds: frozenset[str] = frozenset(),
) -> set[str]:
    """Block IDs of parser-produced text blocks that are self-descriptions.

    ``skip_roles``/``skip_kinds`` let the projection ignore blocks another
    rule already excludes, so its identity changes only where this rule
    changes the output.
    """
    hits: set[str] = set()
    for block in document_ir.get("blocks") or []:
        if not isinstance(block, dict):
            continue
        ref = block.get("source_ref") if isinstance(block.get("source_ref"), dict) else {}
        if str(ref.get("source_type") or "").strip() not in PARSER_TEXT_SOURCE_TYPES:
            continue
        role = str(block.get("role_hint") or block.get("source_role") or "").strip().lower()
        kind = str(block.get("block_kind") or "").strip().lower()
        if role in skip_roles or kind in skip_kinds:
            continue
        if str(block.get("retrieval_exclusion_reason") or "").strip():
            continue
        if is_parser_self_description(block.get("text")):
            hits.add(str(block.get("block_id") or ""))
    hits.discard("")
    return hits
