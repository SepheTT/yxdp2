from __future__ import annotations

import difflib
import hashlib
import re
import unicodedata
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from app.parsing.text_layer_audit import _unmappable_text_layer_pages
from app.services.document_distillation_scope import canonical_hash, canonical_json, sha256_uri
from app.services.document_structure_contract import CELL_PARSE_UNKNOWN, CELL_SOURCE_BLANK, CELL_SOURCE_VALUE


MINERU_STRUCTURED_SCHEMA_VERSION = "mineru_structured_content/v1"
PDF_BBOX_TEXT_ALIGNMENT_VERSION = "pdf_bbox_text_alignment/v3"
OCR_ACCEPTED_UNMAPPABLE_TEXT_LAYER_VERSION = "ocr_accepted_unmappable_text_layer/v1"
MINERU_CONTENT_POLICY = "mineru_source_bound/v1"
PDF_READING_ORDER_VERSION = "pdf_reading_regions/v6"
_MIN_SPANNER_GUTTER_CLEARANCE = 32.0
SOURCE_FRAGMENT_REPAIR_VERSION = "source_fragment_repair/v2"
PDF_BBOX_TEXT_MIN_SIMILARITY = 1.0
PDF_BBOX_TEXT_MIN_LENGTH_RATIO = 1.0
PDF_BBOX_TEXT_MAX_LENGTH_RATIO = 1.0
SOURCE_FRAGMENT_REPAIR_MAX_PAGES = 2
SOURCE_FRAGMENT_GUTTER_MIN_GAP = 24.0
SOURCE_FRAGMENT_BODY_Y_MIN = 75.0
SOURCE_FRAGMENT_BODY_Y_MAX = 950.0
SOURCE_FRAGMENT_SALVAGE_MIN_KEY_LENGTH = 32
SOURCE_FRAGMENT_SALVAGE_MIN_COVERAGE = 0.2
_HEADER_TYPES = {"header", "page_header"}
_FOOTER_TYPES = {"footer", "page_footer", "page_number"}
SUSPECTED_TABLE_DETECTOR_VERSION = "suspected_table/v2"


def source_boundary_admitted(status: Any) -> bool:
    """Admit source-bound text while retaining its exact verification status."""
    return isinstance(status, str) and status in {"verified", "ocr_accepted", "confirmed_text"}


def _stable_id(prefix: str, payload: Any, *, length: int = 24) -> str:
    digest = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:length]
    return f"{prefix}_{digest}"


def _normalize_text(value: Any) -> str:
    return re.sub(r"[ \t]+\n", "\n", str(value or "").replace("\r\n", "\n").replace("\r", "\n")).strip()


def _semantic_text_key(value: Any) -> str:
    return re.sub(r"\s+", "", _normalize_text(value)).casefold()


def _alignment_text_key(value: Any) -> str:
    """Retain source-bearing letters/numbers for PDF/OCR alignment."""
    # MinerU serializes typographic wrappers such as ``\mathsf{pH}`` while
    # the PDF text layer contains only ``pH``. The command name is markup, not
    # source text; braces and citation punctuation disappear by category below.
    without_latex_commands = re.sub(r"\\[A-Za-z]+", "", str(value or ""))
    normalized = unicodedata.normalize("NFKC", without_latex_commands).casefold()
    return "".join(
        character
        for character in normalized
        if unicodedata.category(character)[:1] in {"L", "N"}
    )


def _unresolved_boundary_receipt(
    *,
    reason: str,
    page_no: int | None,
    bbox: Any,
    parser_text: str,
    source_file_sha256: str,
) -> dict[str, Any]:
    return {
        "contract_version": PDF_BBOX_TEXT_ALIGNMENT_VERSION,
        "status": "unresolved",
        "reason": str(reason),
        "page_no": page_no,
        "bbox": list(bbox) if isinstance(bbox, (list, tuple)) else None,
        "bbox_space": "mineru_normalized_1000",
        "source_file_sha256": str(source_file_sha256 or ""),
        "parser_text_hash": sha256_uri(parser_text),
        "source_page_text_hash": None,
        "source_bbox_text_hash": None,
        "normalized_similarity": None,
        "normalized_length_ratio": None,
        "verifier_engine": None,
    }


def _pdf_text_geometry(source_path: str | Path | None) -> dict[int, dict[str, Any]]:
    """Load native PDF words in MinerU's normalized-1000 coordinate space.

    No file path is persisted. Missing or unreadable text layers yield no
    geometry, which the per-block verifier records as unresolved.
    """
    if source_path is None or Path(source_path).suffix.lower() != ".pdf":
        return {}
    try:
        import fitz

        geometry: dict[int, dict[str, Any]] = {}
        with fitz.open(str(source_path)) as document:
            for page_index, page in enumerate(document):
                width = float(page.rect.width)
                height = float(page.rect.height)
                if width <= 0 or height <= 0:
                    continue
                words: list[dict[str, Any]] = []
                for raw in page.get_text("words") or []:
                    if len(raw) < 8 or not str(raw[4] or "").strip():
                        continue
                    words.append(
                        {
                            "bbox": [
                                float(raw[0]) * 1000.0 / width,
                                float(raw[1]) * 1000.0 / height,
                                float(raw[2]) * 1000.0 / width,
                                float(raw[3]) * 1000.0 / height,
                            ],
                            "text": str(raw[4]),
                            "block_no": int(raw[5]),
                            "line_no": int(raw[6]),
                            "word_no": int(raw[7]),
                        }
                    )
                page_text = " ".join(
                    word["text"]
                    for word in sorted(
                        words,
                        key=lambda word: (
                            word["block_no"],
                            word["line_no"],
                            word["word_no"],
                        ),
                    )
                )
                geometry[page_index + 1] = {
                    "words": words,
                    "source_page_text_hash": sha256_uri(page_text),
                    "verifier_engine": "pymupdf/"
                    + str(getattr(fitz, "VersionBind", "unknown")),
                }
        return geometry
    except Exception:  # noqa: BLE001 - typed unresolved state is safer than trusting OCR
        return {}


def _word_center(word: dict[str, Any]) -> tuple[float, float]:
    bbox = word.get("bbox") or [0.0, 0.0, 0.0, 0.0]
    return (
        (float(bbox[0]) + float(bbox[2])) / 2.0,
        (float(bbox[1]) + float(bbox[3])) / 2.0,
    )


def _valid_normalized_bbox(value: Any) -> list[float] | None:
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 4
        or any(
            not isinstance(part, (int, float)) or isinstance(part, bool)
            for part in value
        )
    ):
        return None
    bbox = [float(part) for part in value]
    if (
        not all(0.0 <= part <= 1000.0 for part in bbox)
        or bbox[0] >= bbox[2]
        or bbox[1] >= bbox[3]
    ):
        return None
    return bbox


def _bbox_contains_center(bbox: list[float], word: dict[str, Any], *, pad: float = 0.0) -> bool:
    x, y = _word_center(word)
    return (
        bbox[0] - pad <= x <= bbox[2] + pad
        and bbox[1] - pad <= y <= bbox[3] + pad
    )


def _bbox_union(words: list[dict[str, Any]]) -> list[float]:
    boxes = [word["bbox"] for word in words]
    return [
        round(min(float(value[0]) for value in boxes), 3),
        round(min(float(value[1]) for value in boxes), 3),
        round(max(float(value[2]) for value in boxes), 3),
        round(max(float(value[3]) for value in boxes), 3),
    ]


def _native_words_text(words: list[dict[str, Any]]) -> str:
    """Serialize native PDF words without inventing cross-line adjacency."""
    lines: list[str] = []
    current_key: tuple[int, int] | None = None
    current: list[str] = []
    for word in sorted(
        words,
        key=lambda item: (
            int(item.get("block_no") or 0),
            int(item.get("line_no") or 0),
            int(item.get("word_no") or 0),
        ),
    ):
        key = (int(word.get("block_no") or 0), int(word.get("line_no") or 0))
        if current_key is not None and key != current_key:
            lines.append(" ".join(current).strip())
            current = []
        current_key = key
        current.append(str(word.get("text") or ""))
    if current:
        lines.append(" ".join(current).strip())
    return "\n".join(value for value in lines if value).strip()


def _source_heading_label_fact(native_text: str) -> tuple[str | None, str | None]:
    """Recover a heading label together with the source fact that proved it."""
    value = str(native_text or "").strip()
    if not value:
        return None, None

    def compact_part(part: str) -> str:
        compacted = re.sub(r"\s+", " ", part).strip()
        return re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", compacted)

    em_parts = [compact_part(part) for part in value.split("\u2003")]
    if len(em_parts) >= 2 and re.fullmatch(r"\d+(?:\.\d+){0,7}", em_parts[0]):
        label = f"{em_parts[0]} {em_parts[1]}".strip()
        return (label, "em_separator") if len(label) <= 180 else (None, None)
    first_line = re.sub(r"\s+", " ", value.splitlines()[0]).strip()
    if re.match(r"^第[一二三四五六七八九十百千零〇0-9]+[章节篇部]", first_line):
        return (
            (first_line, "first_visual_line")
            if len(first_line) <= 120
            else (None, None)
        )
    numbered = re.match(r"^(\d+(?:\.\d+){0,7})\s+(.+)$", first_line)
    if numbered:
        numbering = numbered.group(1)
        remainder = numbered.group(2).lstrip()
        if "." in numbering and len(first_line) <= 180:
            return first_line, "first_visual_line"
        if (
            len(numbering) == 1
            and len(first_line) <= 24
            and not re.match(
                r"^(?:周|小时|时|天|日|月|年|例|项|次|个|%|％|h\b|d\b|min\b)",
                remainder,
                flags=re.IGNORECASE,
            )
        ):
            return first_line, "first_visual_line"
    return None, None


def _source_heading_label(native_text: str) -> str | None:
    """Compatibility accessor for callers that only need the label text."""
    return _source_heading_label_fact(native_text)[0]


def _looks_like_numbered_heading_line(text: str) -> bool:
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    if not value or len(value) > 180:
        return False
    if re.match(r"^第[一二三四五六七八九十百千零〇0-9]+[章节篇部]", value):
        return True
    match = re.match(r"^(\d+(?:\.\d+){0,7})\s*(\D.+)$", value)
    if not match:
        return False
    numbering = match.group(1)
    return "." in numbering or len(value) <= 32


def _gutter_from_extents(extents: list[tuple[float, float]]) -> float | None:
    candidates: list[tuple[tuple[int, int, int, float], float]] = []
    for left_edge in sorted({round(end, 3) for _, end in extents}):
        for right_edge in sorted({round(start, 3) for start, _ in extents}):
            gap = right_edge - left_edge
            midpoint = (left_edge + right_edge) / 2.0
            if gap < SOURCE_FRAGMENT_GUTTER_MIN_GAP or not 350.0 <= midpoint <= 650.0:
                continue
            left_count = sum(1 for _, end in extents if end <= left_edge + 1.0)
            right_count = sum(1 for start, _ in extents if start >= right_edge - 1.0)
            crossing_count = sum(
                1 for start, end in extents if start < midpoint < end
            )
            if left_count < 3 or right_count < 3:
                continue
            candidates.append(
                (
                    (
                        min(left_count, right_count),
                        left_count + right_count,
                        -crossing_count,
                        -abs(midpoint - 500.0),
                    ),
                    midpoint,
                )
            )
    if not candidates:
        return None
    return max(candidates, key=lambda value: value[0])[1]


def _page_gutter(words: list[dict[str, Any]]) -> float | None:
    by_block: dict[int, list[dict[str, Any]]] = {}
    for word in words:
        if (
            SOURCE_FRAGMENT_BODY_Y_MIN
            <= _word_center(word)[1]
            <= SOURCE_FRAGMENT_BODY_Y_MAX
        ):
            by_block.setdefault(int(word.get("block_no") or 0), []).append(word)
    return _gutter_from_extents(
        [
            (
                min(float(word["bbox"][0]) for word in block_words),
                max(float(word["bbox"][2]) for word in block_words),
            )
            for block_words in by_block.values()
            if block_words
        ]
    )


def _unit_bbox_gutter(units: list[tuple[str, dict[str, Any]]]) -> float | None:
    """Fallback gutter inferred from already-normalized parser unit boxes."""
    extents: list[tuple[float, float]] = []
    for _kind, value in units:
        role = str(value.get("role_hint") or "").strip().lower()
        bbox = _valid_normalized_bbox(value.get("bbox"))
        if (
            bbox is None
            or role in {"header", "footer", "page_number"}
            or bbox[3] < SOURCE_FRAGMENT_BODY_Y_MIN
            or bbox[1] > SOURCE_FRAGMENT_BODY_Y_MAX
        ):
            continue
        extents.append((bbox[0], bbox[2]))
    return _gutter_from_extents(extents)


def _word_region(word: dict[str, Any], gutter: float | None) -> int:
    if gutter is None:
        return 0
    return 0 if _word_center(word)[0] < gutter else 1


def _selected_bbox_words(
    page_geometry: dict[str, Any] | None,
    bbox: Any,
) -> list[dict[str, Any]]:
    normalized_bbox = _valid_normalized_bbox(bbox)
    if normalized_bbox is None or not isinstance(page_geometry, dict):
        return []
    selected = [
        word
        for word in page_geometry.get("words") or []
        if isinstance(word, dict) and _bbox_contains_center(normalized_bbox, word)
    ]
    return sorted(
        selected,
        key=lambda word: (
            int(word.get("block_no") or 0),
            int(word.get("line_no") or 0),
            int(word.get("word_no") or 0),
        ),
    )


def _native_word_lines(words: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    lines: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    current_key: tuple[int, int] | None = None
    for word in words:
        key = (int(word.get("block_no") or 0), int(word.get("line_no") or 0))
        if current and key != current_key:
            lines.append(current)
            current = []
        current_key = key
        current.append(word)
    if current:
        lines.append(current)
    return lines


def _line_starts_numbered_heading(words: list[dict[str, Any]]) -> bool:
    line = _native_words_text(words)
    label, _kind = _source_heading_label_fact(line)
    if not label:
        return False
    normalized = re.sub(r"(?<=\d)\s*[.．]\s*(?=\d)", ".", label)
    match = re.match(r"^(\d+(?:\.\d+){0,7})\s+(.+)$", normalized)
    if not match:
        return False
    title_key = _alignment_text_key(match.group(2))
    if re.match(
        r"^(?:mg|g|ml|mmhg|h|d|min|周|小时|天|日|月|年|例|项|次|个|%|％)\b",
        match.group(2),
        flags=re.IGNORECASE,
    ):
        return False
    return len(title_key) >= 4 and not title_key.isdigit()


def _verified_fragment_receipt(
    *,
    native_text: str,
    parser_text: str,
    page_no: int,
    words: list[dict[str, Any]],
    page_geometry: dict[str, Any],
    source_file_sha256: str,
    repair_kind: str,
    fragment_index: int,
    fragment_count: int,
    coverage_status: str,
    coverage_ratio: float,
) -> dict[str, Any]:
    first = words[0]
    last = words[-1]
    source_heading_label, source_heading_label_kind = _source_heading_label_fact(
        native_text
    )
    return {
        "contract_version": PDF_BBOX_TEXT_ALIGNMENT_VERSION,
        "repair_contract_version": SOURCE_FRAGMENT_REPAIR_VERSION,
        "reading_order_version": PDF_READING_ORDER_VERSION,
        "status": "verified",
        "reason": None,
        "repair_kind": repair_kind,
        "fragment_index": fragment_index,
        "fragment_count": fragment_count,
        "source_fragment_coverage_status": coverage_status,
        "source_fragment_coverage_ratio": round(float(coverage_ratio), 6),
        "page_no": page_no,
        "bbox": _bbox_union(words),
        "bbox_space": "mineru_normalized_1000",
        "source_file_sha256": str(source_file_sha256 or ""),
        "parser_text_hash": sha256_uri(native_text),
        "source_item_parser_text_hash": sha256_uri(parser_text),
        "source_page_text_hash": str(page_geometry.get("source_page_text_hash") or ""),
        "source_bbox_text_hash": sha256_uri(native_text),
        "normalized_similarity": 1.0,
        "normalized_length_ratio": 1.0,
        "verifier_engine": str(page_geometry.get("verifier_engine") or ""),
        "native_word_span": {
            "start": [
                int(first.get("block_no") or 0),
                int(first.get("line_no") or 0),
                int(first.get("word_no") or 0),
            ],
            "end": [
                int(last.get("block_no") or 0),
                int(last.get("line_no") or 0),
                int(last.get("word_no") or 0),
            ],
        },
        "source_heading_label": source_heading_label,
        "source_heading_label_kind": source_heading_label_kind,
    }


def _verified_compound_heading_fragments(
    *,
    parser_text: str,
    page_no: int | None,
    bbox: Any,
    source_file_sha256: str,
    page_geometry: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Split one exact bbox block only when two native lines prove headings."""
    if not isinstance(page_no, int) or page_no <= 0 or not isinstance(page_geometry, dict):
        return []
    selected = _selected_bbox_words(page_geometry, bbox)
    lines = _native_word_lines(selected)
    heading_indexes = [
        index for index, words in enumerate(lines) if _line_starts_numbered_heading(words)
    ]
    if len(heading_indexes) < 2:
        return []
    boundaries = sorted({0, *heading_indexes, len(lines)})
    word_groups = [
        [word for line in lines[start:end] for word in line]
        for start, end in zip(boundaries, boundaries[1:])
        if end > start
    ]
    if len(word_groups) < 2 or any(not group for group in word_groups):
        return []
    native_text = _native_words_text(selected)
    if _alignment_text_key(native_text) != _alignment_text_key(parser_text):
        return []
    gutter = _page_gutter(list(page_geometry.get("words") or []))
    fragments: list[dict[str, Any]] = []
    for index, words in enumerate(word_groups, start=1):
        text = _native_words_text(words)
        receipt = _verified_fragment_receipt(
            native_text=text,
            parser_text=parser_text,
            page_no=page_no,
            words=words,
            page_geometry=page_geometry,
            source_file_sha256=source_file_sha256,
            repair_kind="compound_heading_split",
            fragment_index=index,
            fragment_count=len(word_groups),
            coverage_status="complete",
            coverage_ratio=len(_alignment_text_key(text))
            / max(1, len(_alignment_text_key(parser_text))),
        )
        fragments.append(
            {
                "page_no": page_no,
                "bbox": receipt["bbox"],
                "text": text,
                "source_heading_label": receipt["source_heading_label"],
                "source_heading_label_kind": receipt["source_heading_label_kind"],
                "source_boundary_receipt": receipt,
                "source_fragment_coverage_status": "complete",
                "region_ordinal": _word_region(words[0], gutter),
                "native_word_span": receipt["native_word_span"],
            }
        )
    if "".join(_alignment_text_key(item["text"]) for item in fragments) != _alignment_text_key(
        parser_text
    ):
        return []
    return fragments


def _partial_bbox_salvage_fragments(
    *,
    parser_text: str,
    page_no: int | None,
    bbox: Any,
    source_file_sha256: str,
    page_geometry: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Recover an exact native-bbox substring and retain the parser remainder."""
    if not isinstance(page_no, int) or page_no <= 0 or not isinstance(page_geometry, dict):
        return []
    selected = _selected_bbox_words(page_geometry, bbox)
    if not selected:
        return []
    native_text = _native_words_text(selected)
    native_key = _alignment_text_key(native_text)
    parser_key = _alignment_text_key(parser_text)
    if (
        len(native_key) < SOURCE_FRAGMENT_SALVAGE_MIN_KEY_LENGTH
        or not parser_key
        or native_key == parser_key
        or parser_key.count(native_key) != 1
    ):
        return []
    coverage_ratio = len(native_key) / len(parser_key)
    if coverage_ratio < SOURCE_FRAGMENT_SALVAGE_MIN_COVERAGE:
        return []
    gutter = _page_gutter(list(page_geometry.get("words") or []))
    salvage_receipt = _verified_fragment_receipt(
        native_text=native_text,
        parser_text=parser_text,
        page_no=page_no,
        words=selected,
        page_geometry=page_geometry,
        source_file_sha256=source_file_sha256,
        repair_kind="source_bbox_salvage",
        fragment_index=1,
        fragment_count=2,
        coverage_status="partial",
        coverage_ratio=coverage_ratio,
    )
    remainder_receipt = _unresolved_boundary_receipt(
        reason="source_fragment_partial_remainder",
        page_no=page_no,
        bbox=bbox,
        parser_text=parser_text,
        source_file_sha256=source_file_sha256,
    )
    remainder_receipt.update(
        {
            "repair_contract_version": SOURCE_FRAGMENT_REPAIR_VERSION,
            "reading_order_version": PDF_READING_ORDER_VERSION,
            "repair_kind": "source_bbox_salvage_remainder",
            "fragment_index": 2,
            "fragment_count": 2,
            "source_fragment_coverage_status": "discarded",
            "source_fragment_coverage_ratio": round(1.0 - coverage_ratio, 6),
            "source_page_text_hash": str(page_geometry.get("source_page_text_hash") or ""),
            "source_bbox_text_hash": sha256_uri(native_text),
            "salvaged_text_hash": sha256_uri(native_text),
            "verifier_engine": str(page_geometry.get("verifier_engine") or ""),
        }
    )
    return [
        {
            "page_no": page_no,
            "bbox": salvage_receipt["bbox"],
            "text": native_text,
            "source_heading_label": salvage_receipt["source_heading_label"],
            "source_heading_label_kind": salvage_receipt["source_heading_label_kind"],
            "source_boundary_receipt": salvage_receipt,
            "source_fragment_coverage_status": "partial",
            "region_ordinal": _word_region(selected[0], gutter),
            "native_word_span": salvage_receipt["native_word_span"],
        },
        {
            "page_no": page_no,
            "bbox": list(bbox) if isinstance(bbox, (list, tuple)) else None,
            "text": _normalize_text(parser_text),
            "source_heading_label": None,
            "source_heading_label_kind": None,
            "source_boundary_receipt": remainder_receipt,
            "source_fragment_coverage_status": "discarded",
            "region_ordinal": _word_region(selected[0], gutter),
            "native_word_span": None,
            "block_kind": "source_remainder",
            "role_hint": "source_remainder",
        },
    ]


def _verified_sentence_salvage_fragments(*, parser_text: str, page_no: int | None,
                                        bbox: Any, source_file_sha256: str,
                                        page_geometry: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Keep exact complete sentences; never accept the mismatching remainder.

    This is partial source recovery, not correction of either OCR transcript.
    Delimiters are sentence ends, never commas, decimals or reference brackets.
    """
    if type(page_no) is not int or page_no <= 0 or not isinstance(page_geometry, dict):
        return []
    words = _selected_bbox_words(page_geometry, bbox)
    if not words:
        return []
    native_text = _native_words_text(words)
    def sentences(text: str) -> list[str]:
        return re.findall(r"[^。！？]*[。！？]", text)
    def sentence_key(text: str) -> str:
        # Unlike the legacy block key, retain operators and punctuation.
        # Normalize only whitespace, compatibility glyphs and range typography.
        text = unicodedata.normalize("NFKC", text)
        text = re.sub(r"[~～—–]", "-", text)
        return re.sub(r"\s+", "", text)
    parser_sentences = sentences(parser_text)
    keys = [sentence_key(text) for text in parser_sentences]
    matches = []
    last_index = -1
    for text in sentences(native_text):
        key = sentence_key(text)
        if len(key) < SOURCE_FRAGMENT_SALVAGE_MIN_KEY_LENGTH or keys.count(key) != 1:
            continue
        index = keys.index(key)
        if index <= last_index:
            return []
        last_index = index
        matches.append(text.strip())
    if not matches or _alignment_text_key(native_text) == _alignment_text_key(parser_text):
        return []
    total = len(_alignment_text_key(parser_text))
    result = []
    for index, text in enumerate(matches, start=1):
        receipt = _verified_fragment_receipt(
            native_text=text, parser_text=parser_text, page_no=page_no, words=words,
            page_geometry=page_geometry, source_file_sha256=source_file_sha256,
            repair_kind="exact_sentence_salvage", fragment_index=index,
            fragment_count=len(matches)+1, coverage_status="partial",
            coverage_ratio=len(_alignment_text_key(text))/max(1,total),
        )
        receipt["repair_contract_version"] = "source_sentence_salvage/v1"
        receipt["native_text_character_range"] = [native_text.index(text), native_text.index(text)+len(text)]
        result.append({"page_no":page_no,"bbox":receipt["bbox"],"text":text,
                       "source_boundary_receipt":receipt,
                       "source_fragment_coverage_status":"partial",
                       "native_word_span":receipt["native_word_span"]})
    remainder = _unresolved_boundary_receipt(reason="source_fragment_partial_remainder",
        page_no=page_no,bbox=bbox,parser_text=parser_text,source_file_sha256=source_file_sha256)
    remainder.update({"repair_contract_version":"source_sentence_salvage/v1",
        "repair_kind":"exact_sentence_salvage_remainder","fragment_index":len(matches)+1,
        "fragment_count":len(matches)+1,"source_fragment_coverage_status":"discarded"})
    result.append({"page_no":page_no,"bbox":bbox,"text":parser_text,
                   "source_boundary_receipt":remainder,"source_fragment_coverage_status":"discarded",
                   "block_kind":"source_remainder","role_hint":"source_remainder"})
    return result


def _table_bboxes_by_page(structured_content: dict[str, Any]) -> dict[int, list[list[float]]]:
    result: dict[int, list[list[float]]] = {}
    for table in structured_content.get("tables") or []:
        if not isinstance(table, dict) or not isinstance(table.get("page_idx"), int):
            continue
        bbox = _valid_normalized_bbox(table.get("bbox"))
        if bbox is not None:
            # MinerU's table bbox usually starts below the native caption and
            # ends above a native footnote. Both are table evidence handled by
            # the table path and must not interrupt a prose continuation.
            result.setdefault(int(table["page_idx"]) + 1, []).append(
                [
                    max(0.0, bbox[0] - 12.0),
                    max(0.0, bbox[1] - 14.0),
                    min(1000.0, bbox[2] + 12.0),
                    min(1000.0, bbox[3] + 40.0),
                ]
            )
    return result


def _repair_parser_text_fragments(
    *,
    parser_text: str,
    declared_page_no: int | None,
    declared_bbox: Any,
    source_file_sha256: str,
    pdf_geometry: dict[int, dict[str, Any]],
    table_bboxes_by_page: dict[int, list[list[float]]],
) -> list[dict[str, Any]]:
    """Map one polluted parser item to unique, ordered native-PDF fragments."""
    if not isinstance(declared_page_no, int) or declared_page_no <= 0:
        return []
    start_bbox = _valid_normalized_bbox(declared_bbox)
    parser_key = _alignment_text_key(parser_text)
    if start_bbox is None or not parser_key:
        return []

    stream_parts: list[str] = []
    stream_words: list[dict[str, Any]] = []
    boundaries: set[int] = {0}
    cursor = 0
    per_page_words: dict[int, list[dict[str, Any]]] = {}
    for page_no in range(
        declared_page_no,
        declared_page_no + SOURCE_FRAGMENT_REPAIR_MAX_PAGES,
    ):
        geometry = pdf_geometry.get(page_no)
        if not isinstance(geometry, dict):
            continue
        boxes = table_bboxes_by_page.get(page_no, [])
        words: list[dict[str, Any]] = []
        for raw_word in geometry.get("words") or []:
            if not isinstance(raw_word, dict):
                continue
            _, center_y = _word_center(raw_word)
            if not SOURCE_FRAGMENT_BODY_Y_MIN <= center_y <= SOURCE_FRAGMENT_BODY_Y_MAX:
                continue
            if any(_bbox_contains_center(box, raw_word) for box in boxes):
                continue
            key = _alignment_text_key(raw_word.get("text"))
            if not key:
                continue
            word = {**raw_word, "page_no": page_no, "alignment_key": key}
            words.append(word)
        words.sort(
            key=lambda item: (
                int(item.get("block_no") or 0),
                int(item.get("line_no") or 0),
                int(item.get("word_no") or 0),
            )
        )
        per_page_words[page_no] = words
        for word in words:
            key = str(word["alignment_key"])
            word["stream_start"] = cursor
            cursor += len(key)
            word["stream_end"] = cursor
            stream_parts.append(key)
            stream_words.append(word)
            boundaries.add(cursor)
    stream = "".join(stream_parts)
    occurrences: list[int] = []
    offset = stream.find(parser_key)
    while offset >= 0:
        if offset in boundaries and offset + len(parser_key) in boundaries:
            occurrences.append(offset)
        offset = stream.find(parser_key, offset + 1)
    if len(occurrences) != 1:
        return []
    start = occurrences[0]
    end = start + len(parser_key)
    selected = [
        word
        for word in stream_words
        if int(word["stream_start"]) >= start and int(word["stream_end"]) <= end
    ]
    if not selected or not _bbox_contains_center(start_bbox, selected[0], pad=18.0):
        return []
    if "".join(str(word["alignment_key"]) for word in selected) != parser_key:
        return []

    gutters = {
        page_no: _page_gutter(words) for page_no, words in per_page_words.items()
    }
    groups: list[list[dict[str, Any]]] = []
    group: list[dict[str, Any]] = []
    group_key: tuple[int, int] | None = None
    for word in selected:
        page_no = int(word["page_no"])
        region = _word_region(word, gutters.get(page_no))
        key = (page_no, region)
        line_start = not group or (
            int(word.get("block_no") or 0), int(word.get("line_no") or 0)
        ) != (
            int(group[-1].get("block_no") or 0),
            int(group[-1].get("line_no") or 0),
        )
        heading_boundary = bool(
            group
            and line_start
            and _looks_like_numbered_heading_line(str(word.get("text") or ""))
        )
        if group and (key != group_key or heading_boundary):
            groups.append(group)
            group = []
        group_key = key
        group.append(word)
    if group:
        groups.append(group)

    if len(groups) <= 1:
        return []
    fragments: list[dict[str, Any]] = []
    for fragment_index, words in enumerate(groups, start=1):
        page_no = int(words[0]["page_no"])
        native_text = _native_words_text(words)
        native_key = _alignment_text_key(native_text)
        if not native_key:
            return []
        bbox = _bbox_union(words)
        page_geometry = pdf_geometry[page_no]
        first = words[0]
        last = words[-1]
        repair_kind = (
            "column_and_page_split"
            if any(int(item["page_no"]) != declared_page_no for item in selected)
            and len({(_word_region(item, gutters.get(int(item["page_no"])))) for item in selected}) > 1
            else "page_continuation"
            if any(int(item["page_no"]) != declared_page_no for item in selected)
            else "column_split"
        )
        source_heading_label, source_heading_label_kind = _source_heading_label_fact(
            native_text
        )
        receipt = {
            "contract_version": PDF_BBOX_TEXT_ALIGNMENT_VERSION,
            "repair_contract_version": SOURCE_FRAGMENT_REPAIR_VERSION,
            "reading_order_version": PDF_READING_ORDER_VERSION,
            "status": "verified",
            "reason": None,
            "repair_kind": repair_kind,
            "fragment_index": fragment_index,
            "fragment_count": len(groups),
            "source_fragment_coverage_status": "complete",
            "source_fragment_coverage_ratio": round(
                len(native_key) / max(1, len(parser_key)), 6
            ),
            "page_no": page_no,
            "bbox": bbox,
            "bbox_space": "mineru_normalized_1000",
            "source_file_sha256": str(source_file_sha256 or ""),
            "parser_text_hash": sha256_uri(native_text),
            "source_item_parser_text_hash": sha256_uri(parser_text),
            "source_page_text_hash": str(page_geometry.get("source_page_text_hash") or ""),
            "source_bbox_text_hash": sha256_uri(native_text),
            "normalized_similarity": 1.0,
            "normalized_length_ratio": 1.0,
            "verifier_engine": str(page_geometry.get("verifier_engine") or ""),
            "native_word_span": {
                "start": [
                    int(first.get("block_no") or 0),
                    int(first.get("line_no") or 0),
                    int(first.get("word_no") or 0),
                ],
                "end": [
                    int(last.get("block_no") or 0),
                    int(last.get("line_no") or 0),
                    int(last.get("word_no") or 0),
                ],
            },
            "source_heading_label": source_heading_label,
            "source_heading_label_kind": source_heading_label_kind,
        }
        fragments.append(
            {
                "page_no": page_no,
                "bbox": bbox,
                "text": native_text,
                "source_heading_label": receipt["source_heading_label"],
                "source_heading_label_kind": receipt[
                    "source_heading_label_kind"
                ],
                "source_boundary_receipt": receipt,
                "source_fragment_coverage_status": "complete",
                "region_ordinal": _word_region(first, gutters.get(page_no)),
                "native_word_span": receipt["native_word_span"],
            }
        )
    if "".join(_alignment_text_key(item["text"]) for item in fragments) != parser_key:
        return []
    return fragments


def source_bound_quality_issues(*, alignment_receipt=None, **kwargs) -> list[str]:
    """OCR and confirmed text use the same PDF text-layer comparison."""
    if (alignment_receipt is None
            and (kwargs.get("page_geometry") or {}).get("text_layer_unmappable")
            and _valid_normalized_bbox(kwargs.get("bbox")) is not None):
        return ["text_layer_unmappable"]
    reason = (alignment_receipt if alignment_receipt is not None
              else pdf_bbox_text_alignment_receipt(**kwargs)).get("reason")
    return [reason] if reason else []


def pdf_bbox_text_alignment_receipt(
    *,
    parser_text: str,
    page_no: int | None,
    bbox: Any,
    source_file_sha256: str,
    page_geometry: dict[str, Any] | None,
) -> dict[str, Any]:
    """Prove that a MinerU text item belongs to its declared page and bbox.

    PDF word centres must lie inside the normalized bbox. This avoids accepting
    adjacent-column text while tolerating tiny renderer differences at glyph
    edges. After removing only whitespace, typography and LaTeX command names,
    verification requires exact letters/numbers equality. A one-character
    unexplained tail therefore fails closed rather than passing a fuzzy score.
    """
    text = _normalize_text(parser_text)
    safe_page_no = (
        page_no
        if isinstance(page_no, int)
        and not isinstance(page_no, bool)
        and page_no > 0
        else None
    )

    def unresolved(reason: str) -> dict[str, Any]:
        return _unresolved_boundary_receipt(
            reason=reason,
            page_no=safe_page_no,
            bbox=bbox,
            parser_text=text,
            source_file_sha256=source_file_sha256,
        )

    if safe_page_no is None:
        return unresolved("source_page_missing")
    if (
        not isinstance(bbox, (list, tuple))
        or len(bbox) != 4
        or any(
            not isinstance(value, (int, float)) or isinstance(value, bool)
            for value in bbox
        )
    ):
        return unresolved("source_bbox_missing_or_invalid")
    normalized_bbox = [float(value) for value in bbox]
    if (
        not all(0.0 <= value <= 1000.0 for value in normalized_bbox)
        or normalized_bbox[0] >= normalized_bbox[2]
        or normalized_bbox[1] >= normalized_bbox[3]
    ):
        return unresolved("source_bbox_missing_or_invalid")
    if not isinstance(page_geometry, dict):
        return unresolved("source_pdf_text_geometry_unavailable")

    selected = _selected_bbox_words(page_geometry, normalized_bbox)
    source_bbox_text = _native_words_text(selected)
    parser_key = _alignment_text_key(text)
    source_key = _alignment_text_key(source_bbox_text)
    if not parser_key or not source_key:
        return unresolved("source_pdf_bbox_text_unavailable")
    similarity = difflib.SequenceMatcher(
        None,
        parser_key,
        source_key,
        autojunk=False,
    ).ratio()
    length_ratio = len(parser_key) / len(source_key)
    status = (
        "verified"
        if similarity >= PDF_BBOX_TEXT_MIN_SIMILARITY
        and PDF_BBOX_TEXT_MIN_LENGTH_RATIO
        <= length_ratio
        <= PDF_BBOX_TEXT_MAX_LENGTH_RATIO
        else "unresolved"
    )
    source_heading_label, source_heading_label_kind = _source_heading_label_fact(
        source_bbox_text
    )
    return {
        "contract_version": PDF_BBOX_TEXT_ALIGNMENT_VERSION,
        "repair_contract_version": SOURCE_FRAGMENT_REPAIR_VERSION,
        "reading_order_version": PDF_READING_ORDER_VERSION,
        "status": status,
        "reason": None if status == "verified" else "source_pdf_bbox_text_mismatch",
        "repair_kind": None,
        "fragment_index": 1,
        "fragment_count": 1,
        "source_fragment_coverage_status": "complete",
        "source_fragment_coverage_ratio": 1.0,
        "page_no": safe_page_no,
        "bbox": normalized_bbox,
        "bbox_space": "mineru_normalized_1000",
        "source_file_sha256": str(source_file_sha256 or ""),
        "parser_text_hash": sha256_uri(text),
        "source_page_text_hash": str(page_geometry.get("source_page_text_hash") or ""),
        "source_bbox_text_hash": sha256_uri(source_bbox_text),
        "normalized_similarity": round(float(similarity), 6),
        "normalized_length_ratio": round(float(length_ratio), 6),
        "verifier_engine": str(page_geometry.get("verifier_engine") or ""),
        "native_word_span": (
            {
                "start": [
                    int(selected[0].get("block_no") or 0),
                    int(selected[0].get("line_no") or 0),
                    int(selected[0].get("word_no") or 0),
                ],
                "end": [
                    int(selected[-1].get("block_no") or 0),
                    int(selected[-1].get("line_no") or 0),
                    int(selected[-1].get("word_no") or 0),
                ],
            }
            if selected
            else None
        ),
        "source_heading_label": source_heading_label,
        "source_heading_label_kind": source_heading_label_kind,
    }


def _positive_int(value: Any, *, default: int = 1) -> int:
    try:
        return max(1, int(str(value)))
    except (TypeError, ValueError):
        return default


class _TableHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[dict[str, Any]]] = []
        self._row: list[dict[str, Any]] | None = None
        self._cell: dict[str, Any] | None = None
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "tr":
            self._row = []
        elif tag in {"td", "th"} and self._row is not None:
            attrs_by_name = {str(key).lower(): value for key, value in attrs if key}
            self._cell = {
                "is_header": tag == "th",
                "rowspan": _positive_int(attrs_by_name.get("rowspan")),
                "colspan": _positive_int(attrs_by_name.get("colspan")),
            }
            self._parts = []
        elif self._cell is not None and tag in {"br", "p", "div"}:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"td", "th"} and self._cell is not None and self._row is not None:
            self._cell["text"] = re.sub(r"\s+", " ", "".join(self._parts)).strip()
            self._row.append(self._cell)
            self._cell = None
            self._parts = []
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None


def parse_html_table_cells(html: str) -> list[dict[str, Any]]:
    parser = _TableHtmlParser()
    try:
        parser.feed(str(html or ""))
        parser.close()
    except (ValueError, TypeError):
        return []
    cells: list[dict[str, Any]] = []
    occupied: set[tuple[int, int]] = set()
    for row_index, row in enumerate(parser.rows, start=1):
        column_index = 1
        for raw in row:
            while (row_index, column_index) in occupied:
                column_index += 1
            rowspan = _positive_int(raw.get("rowspan"))
            colspan = _positive_int(raw.get("colspan"))
            for occupied_row in range(row_index, row_index + rowspan):
                for occupied_column in range(column_index, column_index + colspan):
                    occupied.add((occupied_row, occupied_column))
            cells.append(
                {
                    "row_index": row_index,
                    "column_index": column_index,
                    "rowspan": rowspan,
                    "colspan": colspan,
                    "is_header": bool(raw.get("is_header")),
                    "text": _normalize_text(raw.get("text")),
                    "cell_value_state": (
                        CELL_SOURCE_VALUE if _normalize_text(raw.get("text")) else CELL_SOURCE_BLANK
                    ),
                }
            )
            column_index += colspan
    return cells


def promote_captioned_td_header_rows(
    table_cells: list[dict[str, Any]],
    caption: list[str],
) -> list[int]:
    """Promote a complete leading td-only header band from a numbered MinerU table."""
    if not table_cells or any(cell.get("is_header") for cell in table_cells):
        return []
    caption_text = " ".join(_normalize_text(value) for value in caption)
    if not re.search(r"(?:表\s*\d+|table\s*\d+)", caption_text, flags=re.IGNORECASE):
        return []

    row_indexes = sorted({int(cell.get("row_index") or 0) for cell in table_cells})
    column_count = max(
        (
            int(cell.get("column_index") or 0) + int(cell.get("colspan") or 1) - 1
            for cell in table_cells
        ),
        default=0,
    )
    if len(row_indexes) < 2 or row_indexes[0] != 1 or column_count < 2:
        return []

    first_row = [cell for cell in table_cells if int(cell.get("row_index") or 0) == 1]
    if not first_row or any(not _normalize_text(cell.get("text")) for cell in first_row):
        return []
    first_row_columns = {
        column
        for cell in first_row
        for column in range(
            int(cell.get("column_index") or 0),
            int(cell.get("column_index") or 0) + int(cell.get("colspan") or 1),
        )
    }
    if first_row_columns != set(range(1, column_count + 1)):
        return []

    header_depth = max(
        1,
        max((int(cell.get("rowspan") or 1) for cell in first_row), default=1),
        2 if any(int(cell.get("colspan") or 1) > 1 for cell in first_row) else 1,
    )
    if header_depth >= max(row_indexes):
        return []

    full_columns = set(range(1, column_count + 1))
    for header_row in range(1, header_depth + 1):
        active_cells = [
            cell
            for cell in table_cells
            if int(cell.get("row_index") or 0) <= header_row
            < int(cell.get("row_index") or 0) + int(cell.get("rowspan") or 1)
        ]
        covered_columns = {
            column
            for cell in active_cells
            for column in range(
                int(cell.get("column_index") or 0),
                int(cell.get("column_index") or 0) + int(cell.get("colspan") or 1),
            )
        }
        starting_cells = [
            cell for cell in active_cells if int(cell.get("row_index") or 0) == header_row
        ]
        # An empty corner under a named first-row column is a positional
        # placeholder, not a missing column. All non-corner headers stay named.
        if covered_columns != full_columns or any(
            not _normalize_text(cell.get("text")) and int(cell.get("column_index") or 0) != 1
            for cell in starting_cells
        ):
            return []

    promoted_rows = list(range(1, header_depth + 1))
    for cell in table_cells:
        if int(cell.get("row_index") or 0) in promoted_rows:
            cell["is_header"] = True
    return promoted_rows


def parse_markdown_table_cells(markdown: str) -> list[dict[str, Any]]:
    rows: list[list[str]] = []
    for raw_line in str(markdown or "").splitlines():
        line = raw_line.strip()
        if line.count("|") < 2:
            continue
        values = [part.strip() for part in line.strip("|").split("|")]
        if values and all(re.fullmatch(r":?-{3,}:?", value.replace(" ", "")) for value in values):
            continue
        rows.append(values)
    if len(rows) < 2:
        return []
    return [
        {
            "row_index": row_index,
            "column_index": column_index,
            "rowspan": 1,
            "colspan": 1,
            "is_header": row_index == 1,
            "text": _normalize_text(value),
            # Markdown has no explicit source-cell boundary for an empty
            # value, so an empty token remains unknown. Non-empty values are
            # still safe source values.
            "cell_value_state": CELL_SOURCE_VALUE if _normalize_text(value) else CELL_PARSE_UNKNOWN,
        }
        for row_index, row in enumerate(rows, start=1)
        for column_index, value in enumerate(row, start=1)
    ]


def page_item_order_map(structured_content: dict[str, Any] | None) -> dict[tuple[int, str], int]:
    """Map every page item to its in-page order (IR v2 `page_order_index`).

    D4 rule 1/2: the anchor is the item's own position inside its page, taken
    from the parser when it supplies `order_index` and otherwise from the item's
    position in `pages[].items[]`. Tables read the *same* map, so a table can no
    longer be ordered by "which table it is in the document".
    """
    anchors: dict[tuple[int, str], int] = {}
    if not isinstance(structured_content, dict):
        return anchors
    for page in structured_content.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_idx = page.get("page_idx")
        if not isinstance(page_idx, int) or isinstance(page_idx, bool):
            continue
        items = page.get("items")
        if not isinstance(items, list):
            continue
        for position, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("item_id") or "")
            if not item_id:
                continue
            raw_order = item.get("order_index")
            order = (
                int(raw_order)
                if isinstance(raw_order, int) and not isinstance(raw_order, bool)
                else position
            )
            anchors.setdefault((int(page_idx), item_id), order)
    return anchors


def normalize_mineru_blocks(
    *,
    manifest: dict[str, Any],
    structured_content: dict[str, Any] | None,
    source_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    if not isinstance(structured_content, dict):
        return []
    if structured_content.get("schema_version") != MINERU_STRUCTURED_SCHEMA_VERSION:
        return []
    blocks: list[dict[str, Any]] = []
    pages = structured_content.get("pages")
    if not isinstance(pages, list):
        return []
    # A parser role alone cannot prove a running header. Unique clinical prose
    # is sometimes labelled page_header across an entire short final page.
    margin_text_pages: dict[str, set[int]] = {}
    for page in pages:
        if not isinstance(page, dict):
            continue
        for item in page.get('items') or []:
            if not isinstance(item, dict):
                continue
            if str(item.get('type') or '').lower() in _HEADER_TYPES | _FOOTER_TYPES:
                content = item.get('content') or {}
                key = _semantic_text_key(content.get('text')) if isinstance(content, dict) else ''
                if key and type(page.get('page_idx')) is int:
                    margin_text_pages.setdefault(key, set()).add(page['page_idx'])
    page_anchors = page_item_order_map(structured_content)
    pdf_geometry = _pdf_text_geometry(source_path)
    source_bound = manifest.get("mineru_content_policy") == MINERU_CONTENT_POLICY
    source_matches = False
    if source_bound and source_path is not None:
        source_matches = hashlib.sha256(Path(source_path).read_bytes()).hexdigest() == str(manifest.get("source_file_sha256") or "").removeprefix("sha256:")
    unmappable_pages = _unmappable_text_layer_pages(
        Path(source_path) if source_path is not None else Path(""),
        {int(page["page_idx"]) + 1 for page in pages
         if isinstance(page, dict) and type(page.get("page_idx")) is int and page["page_idx"] >= 0},
    ) if source_path is not None else set()
    table_bboxes = _table_bboxes_by_page(structured_content)
    table_context_by_page: dict[int, set[str]] = {}
    for table in structured_content.get("tables") or []:
        if not isinstance(table, dict) or not isinstance(table.get("page_idx"), int):
            continue
        content = table.get("content") if isinstance(table.get("content"), dict) else {}
        keys = {
            _semantic_text_key(value)
            for value in [*_string_list(content.get("caption")), *_string_list(content.get("footnote"))]
            if _semantic_text_key(value)
        }
        if keys:
            table_context_by_page.setdefault(int(table["page_idx"]), set()).update(keys)
    for page in pages:
        if not isinstance(page, dict):
            continue
        page_idx = page.get("page_idx")
        page_no = int(page_idx) + 1 if isinstance(page_idx, int) and page_idx >= 0 else None
        for item in page.get("items") or []:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "unknown").strip().lower()
            if item_type == "table":
                continue
            content = item.get("content") if isinstance(item.get("content"), dict) else {}
            text = _normalize_text(content.get("text"))
            if item_type in _HEADER_TYPES | _FOOTER_TYPES and text:
                box = _valid_normalized_bbox(item.get('bbox'))
                in_margin = box is not None and (
                    box[3] <= 50 if item_type in _HEADER_TYPES else box[1] >= 950)
                repeated = len(margin_text_pages.get(_semantic_text_key(text), set())) >= 2
                administrative = bool(re.match(
                    r'(?i)^(?:\d+|Reference ID\s*:\s*\d+|This label may not be the latest approved by FDA\..*|'
                    r'For current labeling information,.*)$', text.strip()))
                if not (in_margin and (repeated or administrative)):
                    item_type = 'paragraph'
            is_figure = item_type in {"image", "chart", "flowchart", "diagram"}
            if not text and not is_figure:
                continue
            item_page_idx = item.get("page_idx")
            item_page_no = int(item_page_idx) + 1 if isinstance(item_page_idx, int) and item_page_idx >= 0 else page_no
            effective_page_idx = item_page_idx if isinstance(item_page_idx, int) else page_idx
            if (
                item_type in {"text", "paragraph", "title", "section_title", "list", "list_item", "unknown"}
                and isinstance(effective_page_idx, int)
                and _semantic_text_key(text) in table_context_by_page.get(effective_page_idx, set())
            ):
                continue
            bbox = item.get("bbox")
            item_id = str(item.get("item_id") or "")
            boundary_receipt = (
                {
                    "contract_version": PDF_BBOX_TEXT_ALIGNMENT_VERSION,
                    "status": "not_applicable",
                    "reason": "non_retrievable_parser_unit",
                    "page_no": item_page_no,
                    "bbox": list(bbox) if isinstance(bbox, (list, tuple)) else None,
                    "bbox_space": "mineru_normalized_1000",
                    "source_file_sha256": str(
                        manifest.get("source_file_sha256") or ""
                    ),
                    "parser_text_hash": sha256_uri(text),
                    "verifier_engine": None,
                }
                if is_figure
                or item_type in _HEADER_TYPES
                or item_type in _FOOTER_TYPES
                else {
                    "contract_version": OCR_ACCEPTED_UNMAPPABLE_TEXT_LAYER_VERSION,
                    "status": "ocr_accepted",
                    "reason": "text_layer_unmappable",
                    "page_no": item_page_no,
                    "bbox": _valid_normalized_bbox(bbox),
                    "bbox_space": "mineru_normalized_1000",
                    "source_file_sha256": str(manifest.get("source_file_sha256") or ""),
                    "parser_text_hash": sha256_uri(text),
                    "source_fragment_coverage_status": "complete",
                    "verifier_engine": None,
                }
                if (type(page_idx) is int
                    and (item_page_idx is None or type(item_page_idx) is int)
                    and item_page_no == page_no and item_page_no in unmappable_pages
                    and _valid_normalized_bbox(bbox) is not None)
                else pdf_bbox_text_alignment_receipt(
                    parser_text=text,
                    page_no=item_page_no,
                    bbox=bbox,
                    source_file_sha256=str(
                        manifest.get("source_file_sha256") or ""
                    ),
                    page_geometry=pdf_geometry.get(item_page_no),
                )
            )
            if source_bound and not is_figure and item_type not in _HEADER_TYPES | _FOOTER_TYPES:
                # Preserve the parser's complete text and item boundaries. Native
                # text comparison reports a quality issue, never rewrites OCR.
                issue = boundary_receipt.get("reason")
                identity_ok = (source_matches and bool(item_id) and type(page_idx) is int
                    and item_page_no == page_no and item_page_no in pdf_geometry
                    and (item_page_idx is None or type(item_page_idx) is int)
                    and (bbox is None or _valid_normalized_bbox(bbox) is not None))
                boundary_receipt = {
                    "contract_version": MINERU_CONTENT_POLICY,
                    "status": "ocr_accepted" if identity_ok else "unresolved",
                    "reason": "mineru_source_bound" if identity_ok else "mineru_source_identity_invalid",
                    "page_no": item_page_no, "bbox": _valid_normalized_bbox(bbox),
                    "bbox_space": "mineru_normalized_1000", "source_item_id": item_id,
                    "source_page_count": len(pdf_geometry),
                    "source_file_sha256": str(manifest.get("source_file_sha256") or ""),
                    "parser_text_hash": sha256_uri(text), "verifier_engine": None,
                    "source_fragment_coverage_status": "complete" if identity_ok else "discarded",
                    "quality_issues": source_bound_quality_issues(alignment_receipt=boundary_receipt),
                }
            compound_fragments = (
                _verified_compound_heading_fragments(
                    parser_text=text,
                    page_no=item_page_no,
                    bbox=bbox,
                    source_file_sha256=str(manifest.get("source_file_sha256") or ""),
                    page_geometry=pdf_geometry.get(item_page_no),
                )
                if not source_bound and boundary_receipt.get("status") == "verified"
                and not is_figure
                and item_type not in _HEADER_TYPES
                and item_type not in _FOOTER_TYPES
                else []
            )
            repaired = (
                _repair_parser_text_fragments(
                    parser_text=text,
                    declared_page_no=item_page_no,
                    declared_bbox=bbox,
                    source_file_sha256=str(manifest.get("source_file_sha256") or ""),
                    pdf_geometry=pdf_geometry,
                    table_bboxes_by_page=table_bboxes,
                )
                if not source_bound and boundary_receipt.get("status") == "unresolved"
                and not is_figure
                and item_type not in _HEADER_TYPES
                and item_type not in _FOOTER_TYPES
                else []
            )
            if (
                not source_bound and boundary_receipt.get("status") == "unresolved"
                and not repaired
                and not is_figure
                and item_type not in _HEADER_TYPES
                and item_type not in _FOOTER_TYPES
            ):
                repaired = _partial_bbox_salvage_fragments(
                    parser_text=text,
                    page_no=item_page_no,
                    bbox=bbox,
                    source_file_sha256=str(manifest.get("source_file_sha256") or ""),
                    page_geometry=pdf_geometry.get(item_page_no),
                )
            if (not source_bound and boundary_receipt.get("status") == "unresolved" and not repaired
                and not is_figure and item_type not in _HEADER_TYPES and item_type not in _FOOTER_TYPES):
                repaired = _verified_sentence_salvage_fragments(
                    parser_text=text, page_no=item_page_no, bbox=bbox,
                    source_file_sha256=str(manifest.get("source_file_sha256") or ""),
                    page_geometry=pdf_geometry.get(item_page_no),
                )
            source_fragments = compound_fragments or repaired
            emissions = source_fragments or [
                {
                    "page_no": item_page_no,
                    "bbox": bbox,
                    "text": text,
                    "source_heading_label": boundary_receipt.get("source_heading_label"),
                    "source_heading_label_kind": boundary_receipt.get(
                        "source_heading_label_kind"
                    ),
                    "source_boundary_receipt": boundary_receipt,
                    "source_fragment_coverage_status": boundary_receipt.get(
                        "source_fragment_coverage_status"
                    )
                    or (
                        "complete"
                        if source_boundary_admitted(boundary_receipt.get("status"))
                        else "discarded"
                    ),
                    "region_ordinal": None,
                    "native_word_span": boundary_receipt.get("native_word_span"),
                }
            ]
            for fragment_index, emission in enumerate(emissions, start=1):
                emission_page_no = emission.get("page_no")
                emission_page_idx = (
                    int(emission_page_no) - 1
                    if isinstance(emission_page_no, int) and emission_page_no > 0
                    else effective_page_idx
                )
                emission_text = _normalize_text(emission.get("text"))
                if (
                    isinstance(emission_page_idx, int)
                    and _semantic_text_key(emission_text)
                    in table_context_by_page.get(emission_page_idx, set())
                ):
                    continue
                emission_bbox = emission.get("bbox")
                emission_receipt = dict(emission["source_boundary_receipt"])
                source_heading_label = str(
                    emission.get("source_heading_label") or ""
                ).strip() or None
                source_heading_label_kind = str(
                    emission.get("source_heading_label_kind") or ""
                ).strip() or None
                block_kind = str(emission.get("block_kind") or "").strip() or (
                    "section_heading" if source_heading_label else _mineru_block_kind(item_type)
                )
                role_hint = str(emission.get("role_hint") or "").strip() or (
                    "header"
                    if item_type in _HEADER_TYPES
                    else "footer"
                    if item_type in _FOOTER_TYPES
                    else "heading"
                    if block_kind == "section_heading"
                    else "body"
                )
                block_id = _stable_id(
                    "dblock",
                    [
                        manifest.get("source_file_sha256"),
                        item_id,
                        fragment_index,
                        emission_page_no,
                        emission_bbox,
                        emission.get("native_word_span"),
                        sha256_uri(emission_text),
                        PDF_READING_ORDER_VERSION,
                        PDF_BBOX_TEXT_ALIGNMENT_VERSION,
                        SOURCE_FRAGMENT_REPAIR_VERSION,
                    ],
                )
                source_ref = {
                    "source_type": "mineru_document_block",
                    "source_item_id": item_id,
                    "source_item_page_no": item_page_no,
                    "source_item_bbox": bbox,
                    "page_no": emission_page_no,
                    "bbox": emission_bbox,
                    "bbox_space": "mineru_normalized_1000",
                    "fragment_index": emission_receipt.get("fragment_index") or 1,
                    "fragment_count": emission_receipt.get("fragment_count") or 1,
                    "native_word_span": emission.get("native_word_span"),
                    "source_fragment_coverage_status": emission.get(
                        "source_fragment_coverage_status"
                    ),
                    "source_boundary_receipt": emission_receipt,
                }
                order_index = len(blocks) + 1
                page_order_index = page_anchors.get(
                    (int(emission_page_idx), item_id)
                    if isinstance(emission_page_idx, int) and item_id
                    else (-1, ""),
                    order_index,
                )
                blocks.append(
                    {
                        "block_id": block_id,
                        "source_block_id": item_id or None,
                        "page_no": emission_page_no,
                        "order_index": order_index,
                        "page_order_index": page_order_index,
                        "page_order_source": (
                            PDF_READING_ORDER_VERSION
                            if source_fragments
                            else "parser_page_item"
                        ),
                        "region_ordinal": emission.get("region_ordinal"),
                        "unit_kind": "block",
                        "source_item_id": item_id or None,
                        "source_fragment_index": emission_receipt.get("fragment_index") or 1,
                        "bbox": emission_bbox,
                        "bbox_space": "mineru_normalized_1000",
                        "block_kind": block_kind,
                        "role_hint": role_hint,
                        "source_heading_label": source_heading_label,
                        "source_heading_label_kind": source_heading_label_kind,
                        "locator": _block_locator(
                            emission_page_no, item.get("order_index"), emission_bbox
                        ),
                        "text": emission_text,
                        "text_hash": sha256_uri(emission_text),
                        "block_hash": canonical_hash(
                            {"source_ref": source_ref, "text_hash": sha256_uri(emission_text)}
                        ),
                        "source_ref": source_ref,
                        "source_boundary_status": emission_receipt["status"],
                        "source_boundary_reason": emission_receipt.get("reason"),
                        "source_boundary_receipt": emission_receipt,
                        "source_fragment_coverage_status": emission.get(
                            "source_fragment_coverage_status"
                        ),
                        "figure_kind": item_type if is_figure else None,
                        "asset_ref": str(
                            item.get("asset_ref")
                            or content.get("image_source")
                            or content.get("src")
                            or ""
                        ),
                        "asset_hash": str(content.get("asset_hash") or ""),
                    }
                )
    return blocks


def assign_page_order_indices(
    *,
    blocks: list[dict[str, Any]],
    tables: list[dict[str, Any]],
    source_path: str | Path | None,
) -> None:
    """Assign one deterministic, geometry-derived order to every page unit."""
    geometry = _pdf_text_geometry(source_path)
    units_by_page: dict[int, list[tuple[str, dict[str, Any]]]] = {}
    for kind, values in (("block", blocks), ("table", tables)):
        for value in values:
            page_no = value.get("page_no")
            if isinstance(page_no, int) and not isinstance(page_no, bool) and page_no > 0:
                units_by_page.setdefault(page_no, []).append((kind, value))
    for page_no, units in units_by_page.items():
        gutter = _page_gutter(list((geometry.get(page_no) or {}).get("words") or []))
        if gutter is None:
            gutter = _unit_bbox_gutter(units)

        def is_body_spanner(value: dict[str, Any]) -> bool:
            bbox = _valid_normalized_bbox(value.get("bbox"))
            role = str(value.get("role_hint") or "").strip().lower()
            return bool(
                bbox is not None
                and gutter is not None
                and not isinstance(value.get("region_ordinal"), int)
                and role not in {"header", "footer", "page_number"}
                # MinerU boxes can protrude a few normalized units into the
                # gutter even when the source text is wholly inside one
                # column.  Treating any overlap as a page-wide separator can
                # place a left-column root heading after its right-column
                # children.  A real spanner must cross materially into both
                # sides of the gutter.
                and bbox[0] < gutter - _MIN_SPANNER_GUTTER_CLEARANCE
                and bbox[2] > gutter + _MIN_SPANNER_GUTTER_CLEARANCE
            )

        spanners = sorted(
            [
                value
                for _kind, value in units
                if is_body_spanner(value)
            ],
            key=lambda value: (
                (_valid_normalized_bbox(value.get("bbox")) or [0, 0, 0, 0])[1],
                (_valid_normalized_bbox(value.get("bbox")) or [0, 0, 0, 0])[0],
                str(value.get("block_id") or value.get("table_id") or ""),
            ),
        )
        spanner_rank = {id(value): index for index, value in enumerate(spanners)}
        spanner_bottoms = [
            (_valid_normalized_bbox(value.get("bbox")) or [0, 0, 0, 0])[3]
            for value in spanners
        ]

        def region_for(value: dict[str, Any]) -> int:
            bbox = _valid_normalized_bbox(value.get("bbox"))
            role = str(value.get("role_hint") or "").strip().lower()
            if role in {"header", "page_number"}:
                return -2
            if role == "footer":
                return 3
            if isinstance(value.get("region_ordinal"), int):
                return int(value["region_ordinal"])
            if bbox is None or gutter is None:
                return 0
            if id(value) in spanner_rank:
                return -1 if bbox[1] < 200.0 else 2
            # A single-column parser box can overlap the estimated gutter by
            # a few units.  Once it has failed the material-spanner test, its
            # centre determines the column instead of treating it as a third
            # page-wide region.
            return 0 if (bbox[0] + bbox[2]) / 2.0 < gutter else 1

        def order_key(entry: tuple[str, dict[str, Any]]) -> tuple[Any, ...]:
            kind, value = entry
            bbox = _valid_normalized_bbox(value.get("bbox"))
            region = region_for(value)
            top = bbox[1] if bbox is not None else 1 << 20
            left = bbox[0] if bbox is not None else 1 << 20
            role = str(value.get("role_hint") or "").strip().lower()
            if role in {"header", "page_number"}:
                zone = 0
                band = 0
                phase = 0
                column = 0
            elif role == "footer":
                zone = 2
                band = 0
                phase = 0
                column = 0
            elif id(value) in spanner_rank:
                zone = 1
                band = spanner_rank[id(value)]
                phase = 1
                column = 0
            else:
                zone = 1
                band = sum(1 for bottom in spanner_bottoms if bottom <= top)
                phase = 0
                column = region if region in {0, 1} else 0
            return (
                zone,
                band,
                phase,
                column,
                top,
                left,
                0 if kind == "block" else 1,
                int(value.get("order_index") or 0),
                int(value.get("source_fragment_index") or 0),
                str(value.get("block_id") or value.get("table_id") or ""),
            )

        for page_order_index, (kind, value) in enumerate(
            sorted(units, key=order_key), start=1
        ):
            value["page_order_index"] = page_order_index
            value["page_order_source"] = PDF_READING_ORDER_VERSION
            resolved_region = region_for(value)
            if resolved_region in {0, 1}:
                value["region_ordinal"] = resolved_region
            if kind == "table":
                existing_page_orders = {
                    str(key): item
                    for key, item in dict(
                        value.get("page_order_index_by_page") or {}
                    ).items()
                }
                value["page_order_index_by_page"] = {
                    **existing_page_orders,
                    str(page_no): page_order_index,
                }


def _mineru_block_kind(item_type: str) -> str:
    if item_type in {"title", "section_title"}:
        return "section_heading"
    if item_type in {"list", "list_item"}:
        return "list_item"
    if item_type in {"equation", "interline_equation"}:
        return "equation"
    if item_type in {"image", "chart", "flowchart", "diagram"}:
        return "figure"
    return "text_segment"


def detect_suspected_table_candidates(
    *,
    document_ir: dict[str, Any],
    structured_content: dict[str, Any] | None,
    raw_artifact_hash: str = "",
) -> list[dict[str, Any]]:
    """Return read-only missing-table review candidates for one exact IR/raw pair.

    This detector deliberately never mutates the IR and never upgrades a raw
    item into a table.  A candidate is useful only while the source item is
    still represented by one or more text blocks and has not already been
    consumed by a table (including a manual structure repair).
    """
    if not isinstance(structured_content, dict):
        return []
    if structured_content.get("schema_version") != MINERU_STRUCTURED_SCHEMA_VERSION:
        return []

    all_blocks = [block for block in document_ir.get("blocks") or [] if isinstance(block, dict)]
    blocks_by_item: dict[str, list[dict[str, Any]]] = {}
    for block in all_blocks:
        if not isinstance(block, dict):
            continue
        source_ref = block.get("source_ref") if isinstance(block.get("source_ref"), dict) else {}
        source_item_id = str(
            block.get("source_item_id")
            or source_ref.get("source_item_id")
            or block.get("source_block_id")
            or ""
        ).strip()
        if source_item_id:
            blocks_by_item.setdefault(source_item_id, []).append(block)

    consumed_item_ids: set[str] = set()
    for table in document_ir.get("tables") or []:
        if not isinstance(table, dict):
            continue
        for value in [table.get("source_item_id"), *(table.get("source_item_ids") or [])]:
            item_id = str(value or "").strip()
            if item_id:
                consumed_item_ids.add(item_id)

    candidates: list[dict[str, Any]] = []
    for page in structured_content.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_idx = page.get("page_idx")
        page_no = int(page_idx) + 1 if isinstance(page_idx, int) and not isinstance(page_idx, bool) else None
        for item in page.get("items") or []:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "unknown").strip().lower()
            source_item_id = str(item.get("item_id") or "").strip()
            derived_blocks = blocks_by_item.get(source_item_id, [])
            if (
                not source_item_id
                or item_type == "table"
                or source_item_id in consumed_item_ids
                or not derived_blocks
            ):
                continue
            content = item.get("content") if isinstance(item.get("content"), dict) else {}
            text = _normalize_text(content.get("text") or content.get("markdown"))
            item_key = _alignment_text_key(text)
            direct_block_ids = {str(block.get("block_id") or "") for block in derived_blocks}
            # Source-fragment salvage may emit an unmapped/source-remainder
            # sibling without the original source_item_id. Consume it only
            # when its complete, sufficiently long text is inside this item.
            derived_blocks = [
                *derived_blocks,
                *[
                    block
                    for block in all_blocks
                    if str(block.get("block_id") or "") not in direct_block_ids
                    and block.get("page_no") == page_no
                    and str(block.get("block_kind") or "")
                    in {"source_remainder", "unmapped_source_text"}
                    and len(_alignment_text_key(block.get("text"))) >= 32
                    and _alignment_text_key(block.get("text")) in item_key
                ],
            ]
            bbox = _valid_normalized_bbox(item.get("bbox"))
            reason_codes: list[str] = []
            if item_type == "code":
                reason_codes.append("mineru_code_in_pdf")
            if bbox is not None and bbox[2] - bbox[0] >= 600.0:
                reason_codes.append("wide_region")
            nonempty_lines = [line for line in text.splitlines() if line.strip()]
            if len(nonempty_lines) >= 3:
                reason_codes.append("multiline_region")
            numbered_lines = sum(
                1
                for line in nonempty_lines
                if re.match(r"^\s*[（(]?\d{1,3}[）).、]", line)
            )
            if numbered_lines >= 3:
                reason_codes.append("repeated_numbered_rows")
            tabular_column_counts = [
                len([value for value in line.split("\t")])
                for line in nonempty_lines
                if "\t" in line
            ]
            stable_tabular_delimiter = (
                len(tabular_column_counts) >= 2
                and min(tabular_column_counts) >= 2
                and len(set(tabular_column_counts)) == 1
            )
            markdown_rows = [
                [value.strip() for value in line.strip().strip("|").split("|")]
                for line in nonempty_lines
                if line.count("|") >= 2
            ]

            def markdown_separator(row: list[str]) -> bool:
                return bool(row) and all(
                    len(value.replace(" ", "").strip(":")) >= 3
                    and set(value.replace(" ", "").strip(":")) == {"-"}
                    for value in row
                )

            stable_markdown_table = any(markdown_separator(row) for row in markdown_rows) and any(
                not markdown_separator(row) and len(row) >= 2 for row in markdown_rows
            )
            if stable_tabular_delimiter or stable_markdown_table:
                reason_codes.append("stable_tabular_delimiter")
            if any(str(block.get("source_boundary_status") or "") == "unresolved" for block in derived_blocks):
                reason_codes.append("source_boundary_unresolved")

            if "stable_tabular_delimiter" not in reason_codes:
                continue
            shape_reasons = {
                "wide_region",
                "multiline_region",
                "repeated_numbered_rows",
                "source_boundary_unresolved",
            }
            if item_type != "code" and len(shape_reasons.intersection(reason_codes)) < 2:
                continue
            ordered_blocks = sorted(
                derived_blocks,
                key=lambda block: (
                    int(block.get("page_order_index") or block.get("order_index") or 0),
                    str(block.get("block_id") or ""),
                ),
            )
            block_identities = [
                {
                    "block_id": str(block.get("block_id") or ""),
                    "block_hash": str(block.get("block_hash") or ""),
                    "text_hash": str(block.get("text_hash") or ""),
                }
                for block in ordered_blocks
            ]
            identity = {
                "detector_version": SUSPECTED_TABLE_DETECTOR_VERSION,
                "source_file_sha256": str(document_ir.get("source_file_sha256") or ""),
                "document_ir_hash": str(document_ir.get("ir_hash") or ""),
                "raw_artifact_hash": str(raw_artifact_hash or ""),
                "source_item_id": source_item_id,
                "source_item_type": item_type,
                "source_item_content_hash": canonical_hash(content),
                "page_no": page_no,
                "bbox": bbox,
                "derived_blocks": block_identities,
                "reason_codes": sorted(reason_codes),
            }
            candidates.append(
                {
                    "candidate_kind": "table",
                    "status": "review_required",
                    "candidate_hash": canonical_hash(identity),
                    "detector_version": SUSPECTED_TABLE_DETECTOR_VERSION,
                    "parse_run_id": str(document_ir.get("parse_run_id") or ""),
                    "source_document_id": str(document_ir.get("source_document_id") or ""),
                    "source_file_sha256": str(document_ir.get("source_file_sha256") or ""),
                    "source_item_id": source_item_id,
                    "source_item_type": item_type,
                    "source_item_content_hash": identity["source_item_content_hash"],
                    "page_no": page_no,
                    "bbox": bbox,
                    "bbox_space": "mineru_normalized_1000",
                    "text": text,
                    "reason_codes": sorted(reason_codes),
                    "derived_blocks": block_identities,
                    "display_block_id": block_identities[0]["block_id"],
                    "raw_artifact_hash": str(raw_artifact_hash or ""),
                    "document_ir_hash": str(document_ir.get("ir_hash") or ""),
                }
            )
    return sorted(
        candidates,
        key=lambda value: (
            int(value.get("page_no") or 0),
            str(value.get("source_item_id") or ""),
        ),
    )


STRICT_TABLE_SHAPE_REASONS = frozenset(
    {"wide_region", "multiline_region", "repeated_numbered_rows", "source_boundary_unresolved"}
)


def strict_table_candidate_source_item_ids(
    *,
    document_ir: dict[str, Any],
    structured_content: dict[str, Any] | None,
    raw_artifact_hash: str = "",
) -> set[str]:
    """High-precision isolation subset; deliberately narrower than UI hints."""
    return {
        str(candidate.get("source_item_id") or "")
        for candidate in detect_suspected_table_candidates(
            document_ir=document_ir,
            structured_content=structured_content,
            raw_artifact_hash=raw_artifact_hash,
        )
        if str(candidate.get("source_item_type") or "") == "code"
        and len(STRICT_TABLE_SHAPE_REASONS.intersection(candidate.get("reason_codes") or [])) >= 2
        and str(candidate.get("source_item_id") or "")
    }


def _block_locator(page_no: int | None, order_index: Any, bbox: Any) -> str:
    parts = []
    if page_no is not None:
        parts.append(f"page:{page_no}")
    if order_index is not None:
        parts.append(f"item:{order_index}")
    if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
        parts.append("bbox:" + ",".join(str(value) for value in bbox))
    return ";".join(parts)


def _running_margin_keys(structured_content):
    """Use repeated margin text, including parser-mislabelled titles."""
    pages_by_text = {}
    for page in structured_content.get('pages') or []:
        for item in page.get('items') or []:
            content = item.get('content') or {}
            box = _valid_normalized_bbox(item.get('bbox'))
            text = content.get('text') if isinstance(content, dict) else ''
            if text and box and (box[3] <= 50 or box[1] >= 950):
                pages_by_text.setdefault(_semantic_text_key(text), set()).add(page.get('page_idx'))
    return {key for key, pages in pages_by_text.items() if len(pages) >= 2}


def _is_running_caption(text, margin_keys):
    return (_semantic_text_key(text) in margin_keys or bool(re.match(
        r'(?is)^(?:This label may not be the latest approved by FDA\..*|'
        r'For current labeling information,.*|Reference ID\s*:\s*\d+)$', text.strip())))


def _table_caption(item, structured_content, margin_keys):
    content = item.get('content') or {}
    raw = _string_list(content.get('caption'))
    clean = [text for text in raw if not _is_running_caption(text, margin_keys)]
    if clean:
        return clean, False
    # A separate numbered caption must be physically adjacent to this table.
    box = _valid_normalized_bbox(item.get('bbox'))
    candidates = []
    if box:
        for page in structured_content.get('pages') or []:
            if page.get('page_idx') != item.get('page_idx'):
                continue
            for block in page.get('items') or []:
                c = block.get('content') or {}
                text = c.get('text', '') if isinstance(c, dict) else ''
                b = _valid_normalized_bbox(block.get('bbox'))
                if (not b or not re.match(r'(?i)^(?:table\s*\d+|表\s*\d+)', text.strip())
                        or _is_running_caption(text, margin_keys)):
                    continue
                gap = box[1] - b[3] if b[3] <= box[1] else b[1] - box[3] if b[1] >= box[3] else -1
                if 0 <= gap <= 60 and b[0] < box[2] and b[2] > box[0]:
                    candidates.append((gap, text))
    return ([min(candidates)[1]] if candidates else []), bool(raw)


def _restore_continuation_captions(fragments):
    previous = None
    for fragment in sorted(fragments, key=lambda f: (f.get('page_no') or 0, f['order_index'])):
        box = _valid_normalized_bbox(fragment.get('bbox'))
        old_box = _valid_normalized_bbox(previous.get('bbox')) if previous else None
        if (previous and not fragment['caption'] and fragment.get('discarded_running_caption')
                and previous['caption'] and fragment['page_no'] == previous['page_no'] + 1
                and box and old_box and box[1] <= 100 and old_box[3] >= 900):
            headers = [c for c in previous['cells'] if c.get('is_header')]
            depth = max((c['row_index'] for c in headers), default=0)
            current = [c for c in fragment['cells'] if c['row_index'] <= depth]
            signature = lambda cells: sorted((c['row_index'], c['column_index'], c.get('rowspan', 1),
                c.get('colspan', 1), _semantic_text_key(c.get('text'))) for c in cells)
            if headers and signature(headers) == signature(current):
                fragment['caption'] = list(previous['caption'])
                fragment['table_type'] = 'continuation'
                promote_captioned_td_header_rows(fragment['cells'], fragment['caption'])
        previous = fragment


def normalize_mineru_structured_content(
    *,
    manifest: dict[str, Any],
    structured_content: dict[str, Any] | None,
    raw_artifact_hash: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(structured_content, dict):
        return [], []
    if structured_content.get("schema_version") != MINERU_STRUCTURED_SCHEMA_VERSION:
        return [], []
    fragments: list[dict[str, Any]] = []
    page_anchors = page_item_order_map(structured_content)
    margin_keys = _running_margin_keys(structured_content)
    for order_index, item in enumerate(structured_content.get("tables") or [], start=1):
        if not isinstance(item, dict):
            continue
        content = item.get("content") if isinstance(item.get("content"), dict) else {}
        html = str(content.get("html") or "")
        markdown = str(content.get("markdown") or content.get("text") or "")
        parsed_cells = parse_html_table_cells(html) or parse_markdown_table_cells(markdown)
        page_idx = item.get("page_idx")
        page_no = int(page_idx) + 1 if isinstance(page_idx, int) and page_idx >= 0 else None
        item_order = item.get("order_index") if type(item.get("order_index")) is int else order_index
        caption, discarded = _table_caption(item, structured_content, margin_keys)
        footnote = _string_list(content.get("footnote"))
        if html:
            promote_captioned_td_header_rows(parsed_cells, caption)
        fragment_key = [
            manifest.get("source_file_sha256"),
            item.get("item_id"),
            page_no,
            item.get("order_index", order_index),
            sha256_uri(html or markdown),
        ]
        fragments.append(
            {
                "fragment_id": _stable_id("dtable_fragment", fragment_key),
                "source_item_id": item.get("item_id"),
                "page_no": page_no,
                "page_idx_source": item.get("page_idx_source") or "unknown",
                "order_index": item_order,
                # D4 rule 2: the table's in-page position is the page item's own
                # anchor, never "the Nth table of the document".
                "page_order_index": page_anchors.get(
                    (int(page_idx), str(item.get("item_id") or ""))
                    if isinstance(page_idx, int) and item.get("item_id")
                    else (-1, ""),
                    item_order,
                ),
                "bbox": item.get("bbox"),
                "caption": caption,
                "discarded_running_caption": discarded,
                "footnote": footnote,
                "image_source": str(content.get("image_source") or ""),
                "table_type": str(content.get("table_type") or ""),
                "html_hash": sha256_uri(html) if html else "",
                "text_hash": sha256_uri(markdown) if markdown else "",
                "raw_artifact_hash": raw_artifact_hash,
                "cells": parsed_cells,
                "matrix_source_version": "v3",
                "needs_human_review": not parsed_cells or page_no is None or item.get("bbox") is None,
            }
        )
    _restore_continuation_captions(fragments)
    return _merge_table_fragments(manifest, fragments)


def _string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [_normalize_text(value)] if _normalize_text(value) else []
    if not isinstance(value, list):
        return []
    return [_normalize_text(part) for part in value if _normalize_text(part)]


def coverage_text_key(value: Any) -> str:
    """Normalize whitespace and Markdown cell separators without erasing clinical symbols."""
    normalized = unicodedata.normalize("NFKC", _normalize_text(value)).casefold()
    return "".join(character for character in normalized if not character.isspace() and character != "|")


def _content_coverage_fragments(item: dict[str, Any]) -> list[str]:
    content = item.get("content") if isinstance(item.get("content"), dict) else {}
    item_type = str(item.get("type") or "").strip().lower()
    html = str(content.get("html") or "")
    markdown = str(content.get("markdown") or content.get("text") or "")
    fragments = _string_list(content.get("caption"))
    if item_type == "table" or html:
        cells = parse_html_table_cells(html) or parse_markdown_table_cells(markdown)
        cell_texts = [
            str(cell.get("text") or "")
            for cell in cells
            if str(cell.get("text") or "").strip()
        ]
        if cell_texts:
            fragments.extend(cell_texts)
        elif markdown.strip():
            fragments.append(markdown)
    else:
        for key in ("text", "markdown"):
            value = content.get(key)
            if isinstance(value, str) and value.strip():
                fragments.append(value)
    fragments.extend(_string_list(content.get("footnote")))
    return fragments


def _coverage_order_index(item: dict[str, Any], default: int) -> int:
    value = item.get("order_index")
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return default


def structured_text_coverage_by_page(
    structured_content: dict[str, Any] | None,
) -> dict[int, tuple[str, ...]]:
    """Return ordered structured fragment keys without erasing item or cell boundaries."""
    if not isinstance(structured_content, dict):
        return {}
    records: dict[int, list[tuple[int, str, int, str]]] = {}
    top_level_tables: dict[tuple[int, str], dict[str, Any]] = {}
    for position, table in enumerate(structured_content.get("tables") or [], start=1):
        if not isinstance(table, dict):
            continue
        page_idx = table.get("page_idx")
        if isinstance(page_idx, bool) or not isinstance(page_idx, int) or page_idx < 0:
            continue
        table_id = str(table.get("item_id") or f"top-table-{position}")
        top_level_tables[(page_idx, table_id)] = table

    consumed_table_contracts: set[tuple[int, str]] = set()
    for page in structured_content.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_idx = page.get("page_idx")
        if isinstance(page_idx, bool) or not isinstance(page_idx, int) or page_idx < 0:
            continue
        for position, item in enumerate(page.get("items") or [], start=1):
            if not isinstance(item, dict):
                continue
            item_page_idx = item.get("page_idx")
            effective_page_idx = (
                item_page_idx
                if isinstance(item_page_idx, int) and not isinstance(item_page_idx, bool)
                else page_idx
            )
            if effective_page_idx != page_idx:
                continue
            item_id = str(item.get("item_id") or f"page-item-{position}")
            coverage_item = item
            table_identity = (page_idx, item_id)
            if str(item.get("type") or "").strip().lower() == "table" and table_identity in top_level_tables:
                table_contract = top_level_tables[table_identity]
                page_content = item.get("content") if isinstance(item.get("content"), dict) else {}
                contract_content = (
                    table_contract.get("content")
                    if isinstance(table_contract.get("content"), dict)
                    else {}
                )
                coverage_item = {
                    **item,
                    **table_contract,
                    "content": {**page_content, **contract_content},
                }
                consumed_table_contracts.add(table_identity)
            order_index = _coverage_order_index(coverage_item, position)
            for fragment_index, fragment in enumerate(_content_coverage_fragments(coverage_item), start=1):
                key = coverage_text_key(fragment)
                if key:
                    records.setdefault(page_idx, []).append(
                        (order_index, item_id, fragment_index, key)
                    )
    for position, ((page_idx, table_id), table) in enumerate(top_level_tables.items(), start=1):
        if (page_idx, table_id) in consumed_table_contracts:
            continue
        order_index = _coverage_order_index(table, position)
        for fragment_index, fragment in enumerate(
            _content_coverage_fragments({**table, "type": "table"}),
            start=1,
        ):
            key = coverage_text_key(fragment)
            if key:
                records.setdefault(page_idx, []).append(
                    (order_index, table_id, fragment_index, key)
                )

    result: dict[int, tuple[str, ...]] = {}
    for page_idx, page_records in records.items():
        seen_identities: set[str] = set()
        ordered_keys: list[str] = []
        for _order_index, item_id, fragment_index, key in sorted(
            page_records,
            key=lambda value: (value[0], value[1], value[2]),
        ):
            identity = f"{item_id}:{fragment_index}"
            if identity in seen_identities:
                continue
            seen_identities.add(identity)
            ordered_keys.append(key)
        if ordered_keys:
            result[page_idx] = tuple(ordered_keys)
    return result


def _coverage_source_segments(value: Any) -> list[str]:
    text = unicodedata.normalize("NFKC", _normalize_text(value)).casefold()
    return [segment for part in re.split(r"\n\s*\n+", text) if (segment := part.strip())]


def _compact_text_with_boundaries(value: Any) -> tuple[str, set[int]]:
    compact: list[str] = []
    boundary_positions: set[int] = set()
    pending_boundary = False
    normalized = unicodedata.normalize("NFKC", _normalize_text(value)).casefold()
    for character in normalized:
        if character.isspace() or character == "|":
            pending_boundary = bool(compact)
            continue
        if pending_boundary:
            boundary_positions.add(len(compact))
            pending_boundary = False
        compact.append(character)
    return "".join(compact), boundary_positions


def _find_complete_fragment_span(
    source_text: str,
    coverage_fragments: tuple[str, ...],
    *,
    start_fragment_index: int,
) -> tuple[int, int] | None:
    source_key, source_boundaries = _compact_text_with_boundaries(source_text)
    if not source_key:
        return None
    for start_index in range(max(0, start_fragment_index), len(coverage_fragments)):
        if not source_key.startswith(coverage_fragments[start_index]):
            continue
        combined_parts: list[str] = []
        combined_length = 0
        required_boundaries: set[int] = set()
        for end_index in range(start_index, len(coverage_fragments)):
            fragment_key = coverage_fragments[end_index]
            if combined_parts:
                required_boundaries.add(combined_length)
            combined_parts.append(fragment_key)
            combined_length += len(fragment_key)
            if combined_length > len(source_key):
                break
            if (
                combined_length == len(source_key)
                and "".join(combined_parts) == source_key
                and required_boundaries.issubset(source_boundaries)
            ):
                return start_index, end_index + 1
    return None


def structured_text_match_end(
    text: Any,
    coverage_fragments: tuple[str, ...],
    *,
    start_fragment_index: int = 0,
) -> int | None:
    """Return the next fragment cursor when every source segment has an ordered exact match."""
    source_segments = _coverage_source_segments(text)
    if not source_segments or not coverage_fragments:
        return None
    cursor = max(0, start_fragment_index)
    for source_segment in source_segments:
        span = _find_complete_fragment_span(
            source_segment,
            coverage_fragments,
            start_fragment_index=cursor,
        )
        if span is None:
            return None
        cursor = span[1]
    return cursor


def text_is_covered_by_structured_page(text: Any, coverage_fragments: tuple[str, ...]) -> bool:
    return structured_text_match_end(text, coverage_fragments) is not None


def structured_table_page_indexes(structured_content: dict[str, Any] | None) -> set[int]:
    indexes: set[int] = set()
    if not isinstance(structured_content, dict):
        return indexes
    for table in structured_content.get("tables") or []:
        if not isinstance(table, dict):
            continue
        page_idx = table.get("page_idx")
        if isinstance(page_idx, int) and not isinstance(page_idx, bool) and page_idx >= 0:
            indexes.add(page_idx)
    for page in structured_content.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_idx = page.get("page_idx")
        if isinstance(page_idx, bool) or not isinstance(page_idx, int) or page_idx < 0:
            continue
        if any(
            isinstance(item, dict) and str(item.get("type") or "").strip().lower() == "table"
            for item in page.get("items") or []
        ):
            indexes.add(page_idx)
    return indexes


def _caption_key(fragment: dict[str, Any]) -> str:
    return re.sub(r"\s+", "", " ".join(fragment.get("caption") or [])).casefold()


def _numbered_continuation(caption: str) -> tuple[str, str] | None:
    caption = caption.strip()
    chinese = re.fullmatch(r"续\s*表\s*(\d+)|表\s*(\d+)\s*[（(]\s*续\s*[）)]", caption)
    if chinese:
        return "表", chinese.group(1) or chinese.group(2)
    english = re.fullmatch(r"table\s*(\d+)\s*(?:\(\s*continued\s*\)|continued)", caption, re.IGNORECASE)
    if english:
        return "table", english.group(1)
    return None


def _is_continuation(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    previous_page = previous.get("page_numbers", [None])[-1]
    current_page = current.get("page_no")
    if not isinstance(previous_page, int) or not isinstance(current_page, int) or current_page != previous_page + 1:
        return False
    table_type = str(current.get("table_type") or "").strip().lower()
    caption = _caption_key(current)
    current_column_count = max(
        (
            int(cell.get("column_index") or 0) + int(cell.get("colspan") or 1) - 1
            for cell in current.get("cells") or []
        ),
        default=0,
    )
    previous_column_count = int(previous.get("column_count") or 0)
    columns_compatible = bool(
        current_column_count
        and previous_column_count
        and current_column_count == previous_column_count
    )
    numbered = _numbered_continuation(" ".join(current.get("caption") or []))
    if numbered:
        previous_caption = " ".join(previous.get("caption") or []).strip()
        prefix = r"表\s*" if numbered[0] == "表" else r"table\s*"
        match = re.match(prefix + r"(\d+)(?!\d)", previous_caption, re.IGNORECASE)
        if match:
            return bool(columns_compatible and int(match.group(1)) == int(numbered[1]))
    if table_type in {"continued", "continuation", "cross_page"}:
        return columns_compatible
    return bool(
        caption
        and caption == str(previous.get("caption_key") or "")
        and columns_compatible
    )


def _merge_table_fragments(
    manifest: dict[str, Any],
    fragments: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    tables: list[dict[str, Any]] = []
    cells: list[dict[str, Any]] = []
    for fragment in sorted(fragments, key=lambda value: (int(value.get("page_no") or 0), int(value.get("order_index") or 0))):
        target = tables[-1] if tables and _is_continuation(tables[-1], fragment) else None
        if target is None:
            table_id = _stable_id(
                "dtable",
                [manifest.get("source_file_sha256"), fragment.get("fragment_id")],
            )
            target = {
                "table_id": table_id,
                "source_item_ids": [fragment.get("source_item_id")],
                "source_fragment_ids": [fragment.get("fragment_id")],
                "deduplicated_header_rows": [],
                "page_no": fragment.get("page_no"),
                "page_numbers": [fragment.get("page_no")] if fragment.get("page_no") else [],
                "order_index": len(tables) + 1,
                # IR v2: the table's anchor on its first page, plus one anchor per
                # continued page so a cross-page row sorts inside *its* page.
                "page_order_index": fragment.get("page_order_index"),
                "page_order_index_by_page": (
                    {int(fragment["page_no"]): fragment.get("page_order_index")}
                    if fragment.get("page_no")
                    else {}
                ),
                "unit_kind": "table",
                "bbox": fragment.get("bbox"),
                "fragment_bboxes": [fragment.get("bbox")],
                "caption": list(fragment.get("caption") or []),
                "caption_key": _caption_key(fragment),
                "footnote": list(fragment.get("footnote") or []),
                "image_sources": [fragment.get("image_source")] if fragment.get("image_source") else [],
                "html_hashes": [fragment.get("html_hash")] if fragment.get("html_hash") else [],
                "text_hashes": [fragment.get("text_hash")] if fragment.get("text_hash") else [],
                "raw_artifact_hash": fragment.get("raw_artifact_hash") or "",
                "structure_status": "needs_human_review" if fragment.get("needs_human_review") else "structured",
                "parser": "mineru_structured_content",
                "source_block_ids": [],
                "row_count": 0,
                "column_count": 0,
                "matrix_source_version": "v3",
            }
            tables.append(target)
            row_offset = 0
        else:
            row_offset = int(target.get("row_count") or 0)
            target["source_item_ids"].append(fragment.get("source_item_id"))
            target["source_fragment_ids"].append(fragment.get("fragment_id"))
            if fragment.get("page_no"):
                target["page_numbers"].append(fragment["page_no"])
                target.setdefault("page_order_index_by_page", {}).setdefault(
                    int(fragment["page_no"]), fragment.get("page_order_index")
                )
            target["fragment_bboxes"].append(fragment.get("bbox"))
            target["footnote"] = list(dict.fromkeys([*target["footnote"], *(fragment.get("footnote") or [])]))
            if fragment.get("image_source"):
                target["image_sources"].append(fragment["image_source"])
            if fragment.get("html_hash"):
                target["html_hashes"].append(fragment["html_hash"])
            if fragment.get("text_hash"):
                target["text_hashes"].append(fragment["text_hash"])
            if fragment.get("needs_human_review"):
                target["structure_status"] = "needs_human_review"
        skipped_rows = 0
        if row_offset:
            target_cells = [cell for cell in cells if cell["table_id"] == target["table_id"]]
            header_rows = assign_table_header_paths(target_cells)
            source_rows: dict[int, list[dict[str, Any]]] = {}
            target_rows: dict[int, list[dict[str, Any]]] = {}
            for raw_cell in fragment.get("cells") or []:
                source_rows.setdefault(int(raw_cell["row_index"]), []).append(raw_cell)
            for target_cell in target_cells:
                target_rows.setdefault(int(target_cell["row_index"]), []).append(target_cell)

            def row_signature(row_cells: list[dict[str, Any]]) -> list[tuple[int, int, int, str]]:
                return sorted(
                    (
                        int(cell["column_index"]), int(cell.get("colspan") or 1),
                        int(cell.get("rowspan") or 1), _normalize_text(cell.get("text")),
                    )
                    for cell in row_cells
                )

            for source_row, header_row in zip(sorted(source_rows), header_rows):
                if source_row != skipped_rows + 1 or header_row != skipped_rows + 1:
                    break
                if row_signature(source_rows[source_row]) != row_signature(target_rows[header_row]):
                    break
                skipped_rows += 1
            if skipped_rows:
                target["deduplicated_header_rows"].append({
                    "page_no": fragment.get("page_no"),
                    "source_fragment_id": fragment.get("fragment_id"),
                    "row_count": skipped_rows,
                    "source_row_indices": list(range(1, skipped_rows + 1)),
                    "covered_by_row_indices": list(range(1, skipped_rows + 1)),
                })
        for cell_index, raw_cell in enumerate(fragment.get("cells") or [], start=1):
            if int(raw_cell["row_index"]) <= skipped_rows:
                continue
            row_index = row_offset + int(raw_cell["row_index"]) - skipped_rows
            column_index = int(raw_cell["column_index"])
            text = _normalize_text(raw_cell.get("text"))
            cell_id = _stable_id(
                "dcell",
                [target["table_id"], fragment.get("fragment_id"), cell_index, row_index, column_index, text],
            )
            cell = {
                "cell_id": cell_id,
                "table_id": target["table_id"],
                "page_no": fragment.get("page_no"),
                "row_index": row_index,
                "column_index": column_index,
                "rowspan": int(raw_cell.get("rowspan") or 1),
                "colspan": int(raw_cell.get("colspan") or 1),
                "is_header": bool(raw_cell.get("is_header")),
                "text": text,
                "cell_value_state": str(
                    raw_cell.get("cell_value_state")
                    or (CELL_SOURCE_VALUE if text else CELL_SOURCE_BLANK)
                ),
                "text_hash": sha256_uri(text),
                "bbox": None,
                "locator": _cell_locator(target["table_id"], fragment, row_index, column_index),
                "source": "mineru_html" if fragment.get("html_hash") else "mineru_markdown",
            }
            cells.append(cell)
            target["row_count"] = max(int(target.get("row_count") or 0), row_index)
            target["column_count"] = max(
                int(target.get("column_count") or 0),
                column_index + int(raw_cell.get("colspan") or 1) - 1,
            )
    for table in tables:
        table_cells = [cell for cell in cells if cell["table_id"] == table["table_id"]]
        table["header_rows_json"] = assign_table_header_paths(table_cells)
        if (
            table.get("structure_status") == "structured"
            and table_header_structure_needs_review(
                table_cells,
                table["header_rows_json"],
            )
        ):
            table["structure_status"] = "needs_human_review"
        table["table_asset_hash"] = canonical_hash(
            {
                "table_id": table["table_id"],
                "page_numbers": table["page_numbers"],
                "bbox": table["bbox"],
                "fragment_bboxes": table["fragment_bboxes"],
                **({"deduplicated_header_rows": table["deduplicated_header_rows"]}
                   if table["deduplicated_header_rows"] else {}),
                "caption": table["caption"],
                "footnote": table["footnote"],
                "header_rows_json": table["header_rows_json"],
                "image_sources": table["image_sources"],
                "html_hashes": table["html_hashes"],
                "structure_status": table["structure_status"],
                "raw_artifact_hash": table["raw_artifact_hash"],
                "cells": [
                    {
                        key: cell.get(key)
                        for key in (
                            "cell_id",
                            "row_index",
                            "column_index",
                            "rowspan",
                            "colspan",
                            "text_hash",
                            "header_path_json",
                        )
                    }
                    for cell in table_cells
                ],
            }
        )
        table.pop("caption_key", None)
    return tables, cells


def assign_table_header_paths(table_cells: list[dict[str, Any]]) -> list[int]:
    """Expand explicit multi-row headers into auditable column/row header paths."""
    if not table_cells:
        return []
    rows: dict[int, list[dict[str, Any]]] = {}
    for cell in table_cells:
        rows.setdefault(int(cell.get("row_index") or 0), []).append(cell)

    header_rows: set[int] = set()
    for row_index in sorted(rows):
        row_cells = rows[row_index]
        has_explicit_header = any(cell.get("is_header") for cell in row_cells)
        has_nonempty_data_cell = any(
            not cell.get("is_header") and _normalize_text(cell.get("text"))
            for cell in row_cells
        )
        if not row_cells or not has_explicit_header or has_nonempty_data_cell:
            break
        header_rows.add(row_index)

    headers = sorted(
        [cell for cell in table_cells if cell.get("is_header") and _normalize_text(cell.get("text"))],
        key=lambda value: (int(value.get("row_index") or 0), int(value.get("column_index") or 0)),
    )
    for cell in table_cells:
        cell_row = int(cell.get("row_index") or 0)
        cell_column = int(cell.get("column_index") or 0)
        cell_column_end = cell_column + int(cell.get("colspan") or 1) - 1
        path: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for header in headers:
            if header is cell:
                continue
            header_row = int(header.get("row_index") or 0)
            header_column = int(header.get("column_index") or 0)
            header_column_end = header_column + int(header.get("colspan") or 1) - 1
            column_header = (
                header_row in header_rows
                and header_row < cell_row
                and header_column <= cell_column_end
                and cell_column <= header_column_end
            )
            row_header = (
                header_row not in header_rows
                and header_column < cell_column
                and header_row <= cell_row < header_row + int(header.get("rowspan") or 1)
            )
            if not column_header and not row_header:
                continue
            axis = "column" if column_header else "row"
            dedupe_key = (axis, str(header.get("cell_id") or ""))
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            path.append(
                {
                    "axis": axis,
                    "cell_id": header.get("cell_id"),
                    "text": _normalize_text(header.get("text")),
                    "row_index": header_row,
                    "column_index": header_column,
                }
            )
        cell["header_path_json"] = path
    return sorted(header_rows)


def table_header_structure_needs_review(
    table_cells: list[dict[str, Any]],
    header_rows: list[int],
) -> bool:
    """Fail closed when a multi-column table has no parser-proven column header row."""
    if not table_cells:
        return True
    row_indexes = {int(cell.get("row_index") or 0) for cell in table_cells}
    column_indexes = {int(cell.get("column_index") or 0) for cell in table_cells}
    if len(row_indexes) < 2 or len(column_indexes) < 2:
        return False
    return not header_rows


def _cell_locator(table_id: str, fragment: dict[str, Any], row_index: int, column_index: int) -> str:
    parts = [f"table:{table_id}", f"row:{row_index}", f"column:{column_index}"]
    if fragment.get("page_no"):
        parts.insert(0, f"page:{fragment['page_no']}")
    if fragment.get("bbox"):
        parts.append("bbox:" + ",".join(str(value) for value in fragment["bbox"]))
    return ";".join(parts)
