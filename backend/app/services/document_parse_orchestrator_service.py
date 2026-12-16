from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.parsing.fast_parser import parse_pdf_fast
from app.parsing.text_layer_audit import _unmappable_text_layer_pages
from app.parsing.pdf_router import parse_pdf_routed
from app.parsing.types import ParseResult
from app.services import document_mineru_ir_service as mineru_ir
from app.services.document_distillation_scope import canonical_hash
from app.services.document_ir_repository_service import DocumentIrRepositoryError, load_document_ir
from app.services.document_source_coverage_service import (
    MUTABLE_COVERAGE_FIELDS,
    coverage_state_hash,
    finalize_coverage_ledger,
)
from app.services.document_structure_contract import graph_qa_eligible


PARSE_PLAN_SCHEMA_VERSION = "document_parse_plan/v1"
EXTERNAL_PARSE_STRATEGIES = {"vlm_ocr", "force_vlm_ocr", "mineru_table_first"}
SUPPORTED_PARSE_STRATEGIES = {"fast", *EXTERNAL_PARSE_STRATEGIES}
FULL_PAGE_STRUCTURED_STRATEGIES = {"force_vlm_ocr", "mineru_table_first"}
_TABLE_PAGE_ALIGNMENT_THRESHOLD = 0.90
_TABLE_PAGE_ALIGNMENT_COLON_TRANSLATION = str.maketrans({"∶": ":", "：": ":", "﹕": ":", "︰": ":"})
_TABLE_PAGE_ALIGNMENT_LATEX_SYMBOLS = {
    r"\alpha": "α",
    r"\mu": "μ",
    r"\triangle": "△",
    r"\cdot": "·",
    # These are display encodings, not deleted comparison operators.  The
    # original OCR/IR remains unchanged; only the alignment view is decoded.
    r"\leqslant": "≤",
    r"\leq": "≤",
    r"\geqslant": "≥",
    r"\geq": "≥",
}

logger = logging.getLogger(__name__)


class DocumentParseOrchestratorError(ValueError):
    def __init__(self, code: str, detail: dict[str, Any] | str | None = None):
        self.code = str(code)
        self.detail = detail
        super().__init__(self.code)


def _structured_repair_failure_detail(
    structured_content: dict[str, Any],
    *,
    reason: str,
    page_numbers: list[int] | None = None,
    suspect_item_count: int = 0,
) -> dict[str, Any]:
    events = [
        event
        for event in structured_content.get("structured_repair_events") or []
        if isinstance(event, dict)
    ]
    event_pages = {
        int(page_no) + 1
        for event in events
        for page_no in event.get("page_numbers") or []
        if isinstance(page_no, int) and not isinstance(page_no, bool) and page_no >= 0
    }
    requested_page_numbers = sorted(set(page_numbers or []))
    detail = {
        "reason": str(reason),
        "page_numbers": requested_page_numbers or sorted(event_pages),
        "suspect_item_count": (
            int(suspect_item_count)
            if int(suspect_item_count) > 0
            else sum(int(event.get("suspect_item_count") or 0) for event in events)
        ),
        "retry_page_count": sum(int(event.get("retry_page_count") or 0) for event in events),
        "original_call_count": sum(int(event.get("original_call_count") or 0) for event in events),
        "repair_http_attempt_limit": sum(
            int(event.get("repair_http_attempt_limit") or 0) for event in events
        ),
        "rotation_page_count": sum(int(event.get("rotation_page_count") or 0) for event in events),
        "rotation_logical_call_count": sum(
            int(event.get("rotation_logical_call_count") or 0) for event in events
        ),
        "rotation_http_attempt_limit": sum(
            int(event.get("rotation_http_attempt_limit") or 0) for event in events
        ),
    }
    pagination_reasons = structured_content.get("fallback_reasons")
    if not isinstance(pagination_reasons, list):
        pagination_reasons = [structured_content.get("fallback_reason")]
    if any(pagination_reasons):
        detail["pagination_failure_reasons"] = sorted({str(value) for value in pagination_reasons if value})
    repair_reasons = {
        str(event["reason"]) for event in events
        if event.get("success") is False and event.get("reason")
    }
    if repair_reasons:
        detail["table_repair_failure_reasons"] = sorted(repair_reasons)
    return detail


def _table_alignment_key(value: Any) -> str:
    text = str(value or "")
    # A literal TeX-escaped footnote marker is rendered as '#'. Do not erase
    # arbitrary commands or the marker itself.
    text = text.replace(r"\#", "#")
    for command, symbol in _TABLE_PAGE_ALIGNMENT_LATEX_SYMBOLS.items():
        text = re.sub(re.escape(command) + r"(?![A-Za-z])", symbol, text)
    # Literal \text groups are display wrappers. Decode only complete groups
    # without nested syntax; retain their units, numbers and footnote letters.
    # Unknown commands, escaped commands and malformed groups stay undecoded.
    text = re.sub(r"(?<!\\)\\text\{([^{}\\]*)\}", r"\1", text)
    # MinerU uses TeX groups only to represent the rendered symbol stream.  We
    # flatten simple subscripts/superscripts (B_{12}, FeSO_4, 7H_2O) and math
    # delimiters, but leave unknown commands intact so the gate still fails
    # closed rather than erasing unproven parser text.
    text = re.sub(r"([_^])\{([^{}]+)\}", r"\2", text)
    text = re.sub(r"([_^])([A-Za-z0-9]+)", r"\2", text)
    text = re.sub(r"(?<!\\)\^\*", "*", text)
    text = text.replace("$", "").replace("{", "").replace("}", "")
    return mineru_ir.coverage_text_key(text).translate(_TABLE_PAGE_ALIGNMENT_COLON_TRANSLATION)


def _table_item_cells(item: dict[str, Any]) -> list[dict[str, Any]]:
    content = item.get("content") if isinstance(item.get("content"), dict) else {}
    html = str(content.get("html") or "")
    markdown = str(content.get("markdown") or content.get("text") or "")
    return mineru_ir.parse_html_table_cells(html) or mineru_ir.parse_markdown_table_cells(markdown)


def _table_item_content_hash(item: dict[str, Any]) -> str:
    content = item.get("content") if isinstance(item.get("content"), dict) else {}
    return canonical_hash(content)


def _native_table_candidate_page_numbers(source_path: Path, *, strict: bool = False) -> set[int]:
    """Return native vector-table evidence without inferring table semantics."""
    if not source_path.is_file():
        if strict:
            raise DocumentParseOrchestratorError("structured_table_candidate_scan_unavailable")
        return set()
    try:
        import fitz
    except ImportError as exc:
        if strict:
            raise DocumentParseOrchestratorError(
                "structured_table_candidate_scan_unavailable"
            ) from exc
        return set()
    candidates: set[int] = set()
    try:
        with fitz.open(str(source_path)) as document:
            for page_idx, page in enumerate(document):
                finder = getattr(page, "find_tables", None)
                try:
                    if callable(finder) and list(finder().tables):
                        candidates.add(page_idx + 1)
                except Exception as exc:
                    logger.warning(
                        "document native table candidate probe failed for %s page %d",
                        source_path.name,
                        page_idx + 1,
                        exc_info=True,
                    )
                    if strict:
                        raise DocumentParseOrchestratorError(
                            "structured_table_candidate_scan_unavailable"
                        ) from exc
    except DocumentParseOrchestratorError:
        raise
    except Exception as exc:
        logger.warning(
            "document native table candidate probe could not open %s",
            source_path.name,
            exc_info=True,
        )
        if strict:
            raise DocumentParseOrchestratorError(
                "structured_table_candidate_scan_unavailable"
            ) from exc
    return candidates


def _partial_window_similarity(cell_key: str, page_key: str) -> float:
    if not cell_key or not page_key:
        return 0.0
    if cell_key in page_key:
        return 1.0
    if len(cell_key) >= len(page_key):
        return SequenceMatcher(None, cell_key, page_key, autojunk=False).ratio()
    window_length = len(cell_key)
    return max(
        SequenceMatcher(
            None,
            cell_key,
            page_key[start : start + window_length],
            autojunk=False,
        ).ratio()
        for start in range(0, len(page_key) - window_length + 1)
    )



def _mineru_table_admission_report(source_path: Path, structured: dict[str, Any], *, allow_table_degradation: bool) -> dict[str, Any]:
    """Keep text-layer disagreement diagnostic; isolate only broken table objects.

    Physical page coverage is checked by validate_parse_result before this call.
    The two MinerU table representations must agree on identity and content;
    neither the native PDF text nor a missing human review is an admission gate.
    """
    page_items: dict[tuple[int, str], list[dict]] = {}
    top_items: dict[tuple[int, str], list[dict]] = {}
    for page in structured["pages"]:
        for item in page["items"]:
            if str(item.get("type") or "").lower() == "table":
                identity = (page["page_idx"], str(item.get("item_id") or ""))
                if not identity[1]:
                    raise DocumentParseOrchestratorError("structured_table_identity_mismatch")
                page_items.setdefault(identity, []).append(item)
    for item in structured["tables"]:
        identity = (item["page_idx"], str(item.get("item_id") or ""))
        if not identity[1]:
            raise DocumentParseOrchestratorError("structured_table_identity_mismatch")
        top_items.setdefault(identity, []).append(item)
    invalid, parsed = [], []
    for identity in sorted(set(page_items) | set(top_items)):
        a, b = page_items.get(identity, []), top_items.get(identity, [])
        reason = None
        if len(a) != 1 or len(b) != 1:
            reason = "structured_table_identity_mismatch"
        elif _table_item_content_hash(a[0]) != _table_item_content_hash(b[0]):
            reason = "structured_table_content_mismatch"
        else:
            cells = _table_item_cells(b[0])
            if not cells:
                reason = "structured_table_matrix_empty"
            else:
                parsed.append((identity[0] + 1, cells))
        if reason:
            invalid.append({"page_no": identity[0] + 1, "source_item_id": identity[1], "reason": reason})
    if invalid and not allow_table_degradation:
        reason = invalid[0]["reason"]
        affected = [v for v in invalid if v["reason"] == reason]
        raise DocumentParseOrchestratorError(reason, _structured_repair_failure_detail(
            structured, reason=reason, page_numbers=sorted({v["page_no"] for v in affected}), suspect_item_count=len(affected)))
    native = parse_pdf_fast(source_path)
    texts = {p["page_no"]: _table_alignment_key(p.get("text") or "") for p in native.pages}
    differences, unavailable, checked = set(), set(), 0
    minimum = 1.0
    for page, cells in parsed:
        if not texts.get(page):
            unavailable.add(page)
            continue
        for cell in cells:
            key = _table_alignment_key(cell.get("text") or "")
            if len(key) < 2:
                continue
            score = _partial_window_similarity(key, texts[page])
            checked += 1
            minimum = min(minimum, score)
            if score < _TABLE_PAGE_ALIGNMENT_THRESHOLD:
                differences.add(page)
    return {"contract_version": "table_page_alignment/v2", "content_policy": "mineru_source_bound/v1",
            "checked_cell_count": checked, "minimum_similarity": minimum if checked else None,
            "threshold": _TABLE_PAGE_ALIGNMENT_THRESHOLD, "different_page_numbers": sorted(differences),
            "unavailable_page_numbers": sorted(unavailable), "excluded_table_items": invalid}


def _validate_mineru_table_page_contract(
    *,
    source_path: Path,
    structured_content: dict[str, Any],
    allow_table_page_degradation: bool = False,
) -> dict[str, Any]:
    excluded_pages: set[int] = set()
    exclusion_reasons: set[str] = set()

    def reject_or_exclude(code: str, pages: list[int], count: int) -> None:
        # A missing/ambiguous page identity cannot be repaired by excluding a
        # guessed page. Global page coverage is validated by execute_parse_plan.
        known_pages = {
            page["page_idx"] + 1 for page in structured_content.get("pages") or []
            if isinstance(page, dict) and type(page.get("page_idx")) is int
        }
        if not allow_table_page_degradation or not pages or not set(pages).issubset(known_pages):
            raise DocumentParseOrchestratorError(
                code, _structured_repair_failure_detail(
                    structured_content, reason=code, page_numbers=pages, suspect_item_count=count,
                ),
            )
        excluded_pages.update(pages)
        exclusion_reasons.add(code)

    page_table_identities: list[tuple[int, str]] = []
    top_level_table_identities: list[tuple[int, str]] = []
    page_table_items: dict[tuple[int, str], dict[str, Any]] = {}
    top_level_table_items: dict[tuple[int, str], dict[str, Any]] = {}
    invalid_item_count = 0
    for page in structured_content.get("pages") or []:
        if not isinstance(page, dict):
            invalid_item_count += 1
            continue
        page_idx = page.get("page_idx")
        if isinstance(page_idx, bool) or not isinstance(page_idx, int) or page_idx < 0:
            invalid_item_count += 1
            continue
        for item in page.get("items") or []:
            if not isinstance(item, dict) or str(item.get("type") or "").strip().lower() != "table":
                continue
            item_page_idx = item.get("page_idx")
            item_id = str(item.get("item_id") or "")
            if (
                isinstance(item_page_idx, bool)
                or not isinstance(item_page_idx, int)
                or item_page_idx != page_idx
                or not item_id
            ):
                invalid_item_count += 1
                continue
            identity = (page_idx, item_id)
            page_table_identities.append(identity)
            page_table_items.setdefault(identity, item)

    for table in structured_content.get("tables") or []:
        if not isinstance(table, dict):
            invalid_item_count += 1
            continue
        page_idx = table.get("page_idx")
        item_id = str(table.get("item_id") or "")
        if isinstance(page_idx, bool) or not isinstance(page_idx, int) or page_idx < 0 or not item_id:
            invalid_item_count += 1
            continue
        identity = (page_idx, item_id)
        top_level_table_identities.append(identity)
        top_level_table_items.setdefault(identity, table)

    parity_delta = Counter(page_table_identities) - Counter(top_level_table_identities)
    parity_delta.update(Counter(top_level_table_identities) - Counter(page_table_identities))
    duplicate_identity_count = sum(
        count - 1
        for count in (
            *Counter(page_table_identities).values(),
            *Counter(top_level_table_identities).values(),
        )
        if count > 1
    )
    if invalid_item_count or parity_delta or duplicate_identity_count:
        duplicate_pages = {
            page_idx + 1
            for identities in (page_table_identities, top_level_table_identities)
            for (page_idx, _item_id), count in Counter(identities).items() if count > 1
        }
        pages = sorted({page_idx + 1 for page_idx, _item_id in parity_delta} | duplicate_pages)
        reject_or_exclude(
            "structured_table_identity_mismatch", [] if invalid_item_count else pages,
            invalid_item_count + sum(parity_delta.values()) + duplicate_identity_count,
        )

    parsed_tables: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    empty_table_identities: set[tuple[int, str]] = set()
    mismatched_table_identities: set[tuple[int, str]] = set()
    for identity in set(page_table_identities) & set(top_level_table_identities):
        if identity[0] + 1 in excluded_pages:
            continue
        page_item = page_table_items[identity]
        top_level_item = top_level_table_items[identity]
        page_cells = _table_item_cells(page_item)
        top_level_cells = _table_item_cells(top_level_item)
        if not page_cells or not top_level_cells:
            empty_table_identities.add(identity)
            continue
        if _table_item_content_hash(page_item) != _table_item_content_hash(top_level_item):
            mismatched_table_identities.add(identity)
            continue
        parsed_tables.append((top_level_item, top_level_cells))
    if empty_table_identities:
        empty_page_numbers = sorted({page_idx + 1 for page_idx, _ in empty_table_identities})
        reject_or_exclude(
            "structured_table_matrix_empty", empty_page_numbers, len(empty_table_identities),
        )
    if mismatched_table_identities:
        mismatched_page_numbers = sorted(
            {page_idx + 1 for page_idx, _ in mismatched_table_identities}
        )
        reject_or_exclude(
            "structured_table_content_mismatch", mismatched_page_numbers, len(mismatched_table_identities),
        )

    candidate_page_numbers = _native_table_candidate_page_numbers(
        source_path,
        strict=allow_table_page_degradation,
    )
    for raw_page_idx in structured_content.get("table_candidate_pages") or []:
        if isinstance(raw_page_idx, bool) or not isinstance(raw_page_idx, int) or raw_page_idx < 0:
            invalid_item_count += 1
            continue
        candidate_page_numbers.add(raw_page_idx + 1)
    if invalid_item_count:
        raise DocumentParseOrchestratorError(
            "structured_table_identity_mismatch",
            _structured_repair_failure_detail(
                structured_content,
                reason="structured_table_identity_mismatch",
                suspect_item_count=invalid_item_count,
            ),
        )
    declared_table_page_numbers = {
        page_idx + 1 for page_idx, _ in set(page_table_identities) | set(top_level_table_identities)
    }
    missing_candidate_page_numbers = candidate_page_numbers - declared_table_page_numbers
    if missing_candidate_page_numbers:
        reject_or_exclude(
            "structured_table_candidate_missing",
            sorted(missing_candidate_page_numbers), len(missing_candidate_page_numbers),
        )

    ocr_unverified_pages = _unmappable_text_layer_pages(
        source_path, candidate_page_numbers | declared_table_page_numbers
    )
    native = parse_pdf_fast(source_path)
    native_by_page = {
        int(page.get("page_no") or 0): _table_alignment_key(page.get("text") or "")
        for page in native.pages
        if int(page.get("page_no") or 0) > 0 and _table_alignment_key(page.get("text") or "")
    } if native.parse_status == "success" else {}
    required_alignment_pages = (
        candidate_page_numbers | declared_table_page_numbers
    ) - excluded_pages - ocr_unverified_pages
    unavailable_alignment_pages = required_alignment_pages - set(native_by_page)
    if source_path.is_file() and unavailable_alignment_pages:
        reject_or_exclude(
            "structured_table_page_alignment_unavailable",
            sorted(unavailable_alignment_pages), len(unavailable_alignment_pages),
        )
    checked_cells = 0
    checked_pages: set[int] = set()
    minimum_similarity = 1.0
    failed_pages: set[int] = set()
    failed_cells = 0
    for table, cells in parsed_tables:
        page_no = int(table.get("page_idx") or 0) + 1
        if page_no in excluded_pages or page_no in ocr_unverified_pages:
            continue
        native_page_key = native_by_page.get(page_no)
        if not native_page_key:
            continue
        eligible_cells = [
            _table_alignment_key(cell.get("text") or "")
            for cell in cells
            if len(_table_alignment_key(cell.get("text") or "")) >= 2
        ]
        if not eligible_cells:
            failed_pages.add(page_no)
            continue
        checked_pages.add(page_no)
        for cell_key in eligible_cells:
            similarity = _partial_window_similarity(cell_key, native_page_key)
            checked_cells += 1
            minimum_similarity = min(minimum_similarity, similarity)
            if similarity < _TABLE_PAGE_ALIGNMENT_THRESHOLD:
                failed_cells += 1
                failed_pages.add(page_no)
    if failed_pages:
        logger.warning(
            "document table page alignment failed for %s: pages=%s failed_cells=%d",
            source_path.name,
            sorted(failed_pages),
            failed_cells,
        )
        reject_or_exclude(
            "structured_table_page_alignment_failed", sorted(failed_pages), failed_cells,
        )
    if excluded_pages:
        from app.services.document_table_page_safety_service import build_table_page_safety_receipt, preserve_verified_prose

        # Preserve the existing receipt code for alignment-only parses.
        if "structured_table_page_alignment_failed" in exclusion_reasons:
            exclusion_reasons.remove("structured_table_page_alignment_failed")
            exclusion_reasons.add("table_alignment_failed")
        receipt = build_table_page_safety_receipt(
            excluded_page_numbers=excluded_pages,
            checked_page_numbers=checked_pages,
            checked_cell_count=checked_cells,
            minimum_similarity=minimum_similarity if checked_cells else None,
            threshold=_TABLE_PAGE_ALIGNMENT_THRESHOLD,
            reason_codes=sorted(exclusion_reasons),
            ocr_unverified_page_numbers=ocr_unverified_pages,
        )
        return preserve_verified_prose(receipt, source_path=source_path, structured_content=structured_content)
    return {
        "contract_version": "table_page_alignment/v1",
        "checked_page_numbers": sorted(checked_pages),
        "checked_cell_count": checked_cells,
        "minimum_similarity": minimum_similarity if checked_cells else None,
        "threshold": _TABLE_PAGE_ALIGNMENT_THRESHOLD,
        "candidate_page_numbers": sorted(candidate_page_numbers),
        "ocr_unverified_page_numbers": sorted(ocr_unverified_pages),
    }


def _validate_coverage_ledger(ledger: dict[str, Any]) -> str:
    supplied_state_hash = str(ledger.get("coverage_state_hash") or "")
    computed_state_hash = coverage_state_hash(ledger.get("units") or [])
    if supplied_state_hash != computed_state_hash:
        raise DocumentParseOrchestratorError("coverage_state_hash_mismatch")
    unit_ids = [str(unit.get("coverage_unit_id") or "") for unit in ledger.get("units") or []]
    if not all(unit_ids) or len(unit_ids) != len(set(unit_ids)):
        raise DocumentParseOrchestratorError("coverage_unit_ids_invalid")
    return supplied_state_hash


def parse_run_id_for(manifest: dict[str, Any]) -> str:
    value = "|".join(
        str(part or "")
        for part in (
            manifest.get("run_id"),
            manifest.get("source_file_id"),
            manifest.get("source_file_sha256"),
            manifest.get("parse_strategy"),
        )
    )
    return "parse_run_" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def build_parse_plan(
    *,
    source_path: Path,
    requested_strategy: str,
    ocr_transmission_authorized: bool,
) -> dict[str, Any]:
    requested = str(requested_strategy or "fast").strip().lower()
    if source_path.suffix.lower() != ".pdf":
        effective = "fast"
    elif requested in SUPPORTED_PARSE_STRATEGIES:
        effective = requested
    else:
        raise DocumentParseOrchestratorError("parse_strategy_invalid")
    external = effective in EXTERNAL_PARSE_STRATEGIES
    if external and not ocr_transmission_authorized:
        raise DocumentParseOrchestratorError("ocr_transmission_not_authorized")
    plan = {
        "schema_version": PARSE_PLAN_SCHEMA_VERSION,
        "requested_strategy": requested,
        "effective_strategy": effective,
        "external_transmission_required": external,
        "external_transmission_authorized": bool(ocr_transmission_authorized),
        "force_all_pages": effective in {"force_vlm_ocr", "mineru_table_first"},
        "table_structure_requested": effective == "mineru_table_first",
        "fallback_policy": "fail_closed" if effective in {"force_vlm_ocr", "mineru_table_first"} else "no_external_auto_fallback",
    }
    if effective in FULL_PAGE_STRUCTURED_STRATEGIES:
        from app.services.document_ingest_contract import FULL_PAGE_PARSER_CONTRACT_VERSION

        plan["parser_contract_version"] = FULL_PAGE_PARSER_CONTRACT_VERSION
    if source_path.suffix.lower() == ".doc":
        from app.parsing.anydoc_contract import ANYDOC_VERSION
        plan["parser_contract_version"] = f"binary_word_anydoc/{ANYDOC_VERSION}/v1"
    if source_path.suffix.lower() in {".txt", ".docx"}:
        # Bind the exact local parser contract into the parse fact identity. A
        # reparse after either fidelity rule changes cannot silently reuse a
        # projection minted by an earlier lossy fallback.
        from app.parsing.non_pdf_parser import (
            DOCX_TEXT_PARSE_CONTRACT_VERSION,
            PLAIN_TEXT_PARSE_CONTRACT_VERSION,
        )

        plan["parser_contract_version"] = (
            PLAIN_TEXT_PARSE_CONTRACT_VERSION
            if source_path.suffix.lower() == ".txt"
            else DOCX_TEXT_PARSE_CONTRACT_VERSION
        )
    plan["parse_plan_hash"] = canonical_hash(plan)
    return plan


def recommend_parse_strategy(
    *,
    source_path: Path,
    table_candidate_count: int = 0,
    table_caption_count: int = 0,
) -> dict[str, Any]:
    is_pdf = source_path.suffix.lower() == ".pdf"
    table_dense = int(table_candidate_count) > 0 or int(table_caption_count) > 0
    strategy = "mineru_table_first" if is_pdf and table_dense else "fast"
    reason = "table_evidence_detected" if strategy == "mineru_table_first" else "fast_text_first"
    return {
        "recommended_parse_strategy": strategy,
        "recommendation_reason": reason,
        "requires_explicit_ocr_authorization": strategy == "mineru_table_first",
    }


def execute_parse_plan(
    *,
    source_path: Path,
    plan: dict[str, Any],
    trace_context: dict[str, Any] | None = None,
    allow_table_page_degradation: bool = False,
    progress_callback=None,
    check_cancelled=None,
) -> ParseResult:
    expected_hash = canonical_hash({key: value for key, value in plan.items() if key != "parse_plan_hash"})
    if plan.get("parse_plan_hash") != expected_hash:
        raise DocumentParseOrchestratorError("parse_plan_hash_mismatch")
    strategy = str(plan.get("effective_strategy") or "")
    if strategy not in SUPPORTED_PARSE_STRATEGIES:
        raise DocumentParseOrchestratorError("parse_strategy_invalid")
    if plan.get("external_transmission_required") and not plan.get("external_transmission_authorized"):
        raise DocumentParseOrchestratorError("ocr_transmission_not_authorized")
    result = parse_pdf_routed(source_path, parse_strategy=strategy, trace_context=trace_context,
        **({"progress_callback": progress_callback, "check_cancelled": check_cancelled}
           if progress_callback is not None or check_cancelled is not None else {}))
    if strategy not in FULL_PAGE_STRUCTURED_STRATEGIES or plan.get("parser_contract_version") == "kb_parser/v16":
        check_pdf_page_coverage(source_path=source_path, result=result, plan=plan,
                                retry=True, trace_context=trace_context)
    return validate_parse_result(source_path=source_path, plan=plan, result=result,
                                 allow_table_page_degradation=allow_table_page_degradation)


def validate_parse_result(*, source_path: Path, plan: dict[str, Any], result: ParseResult,
                          allow_table_page_degradation: bool = False) -> ParseResult:
    """Validate a fresh parse or a hash-verified saved MinerU payload identically."""
    if plan.get("parse_plan_hash") != canonical_hash({k: v for k, v in plan.items() if k != "parse_plan_hash"}):
        raise DocumentParseOrchestratorError("parse_plan_hash_mismatch")
    strategy = str(plan.get("effective_strategy") or "")
    metadata = dict(result.metadata or {})
    metadata["parse_plan"] = plan
    result.metadata = metadata
    if strategy in FULL_PAGE_STRUCTURED_STRATEGIES and result.parse_status in {"success", "partial"}:
        structured_content = metadata.get("structured_content")
        missing_payload_error = (
            "mineru_structured_payload_missing"
            if strategy == "mineru_table_first"
            else "force_vlm_ocr_structured_payload_missing"
        )
        incomplete_error = (
            "mineru_page_coverage_incomplete"
            if strategy == "mineru_table_first"
            else "force_vlm_ocr_page_coverage_incomplete"
        )
        if (
            not isinstance(structured_content, dict)
            or structured_content.get("schema_version") != "mineru_structured_content/v1"
            or not isinstance(structured_content.get("pages"), list)
            or not isinstance(structured_content.get("tables"), list)
        ):
            raise DocumentParseOrchestratorError(missing_payload_error)
        if structured_content.get("pagination_trusted") is False:
            raise DocumentParseOrchestratorError(
                "structured_pagination_untrusted",
                _structured_repair_failure_detail(
                    structured_content,
                    reason="structured_pagination_untrusted",
                ),
            )
        structured_page_index_list = [
            int(page["page_idx"])
            for page in structured_content["pages"]
            if (
                isinstance(page, dict)
                and isinstance(page.get("page_idx"), int)
                and not isinstance(page.get("page_idx"), bool)
                and int(page["page_idx"]) >= 0
            )
        ]
        structured_page_indexes = set(structured_page_index_list)
        expected_page_indexes = set(range(int(result.total_pages or len(result.pages))))
        structured_items_valid = all(
            isinstance(page, dict)
            and isinstance(page.get("page_idx"), int)
            and not isinstance(page.get("page_idx"), bool)
            and isinstance(page.get("items"), list)
            and all(
                isinstance(item, dict)
                and isinstance(item.get("page_idx"), int)
                and not isinstance(item.get("page_idx"), bool)
                and int(item["page_idx"]) == int(page["page_idx"])
                for item in page["items"]
            )
            for page in structured_content["pages"]
        )
        structured_tables_valid = all(
            isinstance(table, dict)
            and isinstance(table.get("page_idx"), int)
            and not isinstance(table.get("page_idx"), bool)
            and int(table["page_idx"]) in expected_page_indexes
            for table in structured_content["tables"]
        )
        page_table_ids = {
            (int(page["page_idx"]), str(item.get("item_id") or ""))
            for page in structured_content["pages"]
            if isinstance(page, dict) and isinstance(page.get("page_idx"), int)
            for item in page.get("items") or []
            if (
                isinstance(item, dict)
                and str(item.get("type") or "").strip().lower() == "table"
            )
        }
        top_level_table_ids = {
            (int(table["page_idx"]), str(table.get("item_id") or ""))
            for table in structured_content["tables"]
            if isinstance(table, dict) and isinstance(table.get("page_idx"), int)
        }
        structured_table_items_backed = page_table_ids == top_level_table_ids and all(
            bool(item_id) for _page_idx, item_id in page_table_ids | top_level_table_ids
        )
        structured_coverage_by_page = mineru_ir.structured_text_coverage_by_page(structured_content)
        structured_content_page_indexes = set(structured_coverage_by_page)
        parsed_text_page_indexes = {
            int(page.get("page_no") or 0) - 1
            for page in result.pages
            if int(page.get("page_no") or 0) > 0 and str(page.get("text") or "").strip()
        }
        parsed_page_index_list = [
            int(page.get("page_no") or 0) - 1
            for page in result.pages
            if int(page.get("page_no") or 0) > 0
        ]
        if (
            int(result.parse_failed_pages or 0) > len((metadata.get("page_coverage") or {}).get("missing_page_numbers", []))
            or int(result.skipped_pages or 0) > 0
            or len(structured_page_index_list) != len(structured_content["pages"])
            or len(structured_page_index_list) != len(structured_page_indexes)
            or structured_page_indexes != expected_page_indexes
            or not structured_items_valid
            or not structured_tables_valid
            or (strategy != "mineru_table_first" and not structured_table_items_backed)
            or len(parsed_page_index_list) != len(set(parsed_page_index_list))
            or set(parsed_page_index_list) != expected_page_indexes
        ):
            raise DocumentParseOrchestratorError(incomplete_error)
        excluded_page_indexes: set[int] = set()
        if strategy == "mineru_table_first":
            metadata.pop("table_page_safety", None)
            metadata.pop("table_page_alignment", None)
            table_receipt = _mineru_table_admission_report(source_path, structured_content, allow_table_degradation=allow_table_page_degradation) if plan.get("parser_contract_version") in {"kb_parser/v15", "kb_parser/v16"} else _validate_mineru_table_page_contract(
                source_path=source_path,
                structured_content=structured_content,
                allow_table_page_degradation=allow_table_page_degradation,
            )
            if table_receipt.get("contract_version") in {"table_page_safety/v1", "table_page_safety/v2"}:
                metadata["table_page_safety"] = table_receipt
                excluded_page_indexes = {page_no - 1 for page_no in table_receipt["excluded_page_numbers"]}
            else:
                metadata["table_page_alignment"] = table_receipt
            result.parse_sources = ["mineru_table_first"]
        defective_table_pages = {v["page_no"] - 1 for v in (metadata.get("table_page_alignment") or {}).get("excluded_table_items", [])}
        missing_content_indexes = {n - 1 for n in (metadata.get("page_coverage") or {}).get("missing_page_numbers", [])}
        if not (parsed_text_page_indexes - excluded_page_indexes - defective_table_pages - missing_content_indexes).issubset(structured_content_page_indexes):
            raise DocumentParseOrchestratorError(incomplete_error)
        if excluded_page_indexes and not (parsed_text_page_indexes - excluded_page_indexes):
            raise DocumentParseOrchestratorError("document_no_usable_content", metadata["table_page_safety"])
    return result


def check_pdf_page_coverage(*, source_path: Path, result: ParseResult, plan: dict,
                            retry: bool = False, trace_context: dict | None = None,
                            covered_pages: set[int] | None = None) -> dict | None:
    """Check source-bearing pages and repair missing pages with the existing OCR batch API.

    Retry at original orientation so recovered text and geometry stay together.
    Never send a fast/local-only parse to an external service.
    """
    from app.parsing.page_coverage import pdf_page_states, coverage_receipt
    from app.parsing import vlm_ocr_parser as ocr
    if source_path.suffix.lower() != ".pdf" or not source_path.is_file():
        return None
    states = pdf_page_states(source_path)
    metadata = result.metadata = dict(result.metadata or {})
    structured = metadata.get("structured_content")
    strategy = plan.get("effective_strategy")
    if strategy in FULL_PAGE_STRUCTURED_STRATEGIES and structured is not None and not isinstance(structured, dict):
        return None  # Preserve the validator's typed malformed-payload failure.

    def parsed_coverage():
        if strategy in FULL_PAGE_STRUCTURED_STRATEGIES:
            pages = {n + 1 for n in mineru_ir.structured_text_coverage_by_page(structured)}
            for page in (structured or {}).get("pages", []):
                if not isinstance(page, dict) or not isinstance(page.get("page_idx"), int):
                    continue
                if any(isinstance(item, dict) and item.get("type") in {"image", "chart", "flowchart", "diagram"} and
                       isinstance(item.get("content"), dict) and item["content"].get("image_source")
                       for item in page.get("items", [])):
                    pages.add(page["page_idx"] + 1)
            return pages
        return {p["page_no"] for p in result.pages if str(p.get("text") or "").strip()}

    covered = parsed_coverage() if covered_pages is None else covered_pages
    receipt = coverage_receipt(states, covered, previous=metadata.get("page_coverage"))
    repaired_pages: set[int] = set()
    can_retry = (retry and plan.get("external_transmission_authorized") and
                 strategy in EXTERNAL_PARSE_STRATEGIES and not metadata.get("reused_saved_mineru") and
                 not (isinstance(structured, dict) and structured.get("pagination_trusted") is False))
    if can_retry:
        settings = ocr.get_settings()
        can_retry = bool(settings.vlm_ocr_enabled and settings.vlm_ocr_internal_token and
                         sum(state != "blank" for state in states.values()) <= settings.vlm_ocr_max_pages)
    if can_retry and receipt["missing_page_numbers"]:
        import fitz
        with fitz.open(source_path) as pdf:
            for n in receipt["missing_page_numbers"]:
                row = receipt["pages"][n - 1]
                # One page repair per ingest, including post-conversion checks.
                if row["retry_count"]:
                    continue
                row["retry_count"] += 1
                try:
                    output = ocr._ocr_batch(pdf, [n - 1], source_path, trace_context=trace_context)
                    if not isinstance(output, ocr._OcrBatchOutput) or not output.texts or not output.texts[0].strip():
                        continue
                    repaired = ocr._document_scoped_item_ids(ocr._safe_remap_structured_content(output.structured_content, [n - 1]))
                    if strategy in FULL_PAGE_STRUCTURED_STRATEGIES:
                        if repaired.get("pagination_trusted") is False or n - 1 not in mineru_ir.structured_text_coverage_by_page(repaired):
                            continue
                        if not isinstance(structured, dict):
                            structured = {"schema_version": mineru_ir.MINERU_STRUCTURED_SCHEMA_VERSION,
                                          "pages": [], "tables": [], "pagination_trusted": True}
                            metadata["structured_content"] = structured
                        structured["pages"] = [p for p in structured["pages"] if p.get("page_idx") != n - 1] + repaired["pages"]
                        structured["tables"] = [t for t in structured["tables"] if t.get("page_idx") != n - 1] + repaired["tables"]
                        structured["table_count"] = len(structured["tables"])
                    result.pages = [p for p in result.pages if p.get("page_no") != n] + [
                        {"page_no": n, "text": output.texts[0], "source": "vlm_ocr"}]
                    repaired_pages.add(n)
                except Exception:
                    logger.warning("PDF page coverage retry failed: page=%d", n, exc_info=True)
        covered = parsed_coverage() if covered_pages is None else covered | repaired_pages
        receipt = coverage_receipt(states, covered, previous=receipt)
    # Retain physical slots for blanks and failed pages. Presence is not success.
    if covered_pages is None and isinstance(structured, dict):
        present = {p.get("page_idx") for p in structured.get("pages", [])}
        for n in states:
            if n - 1 not in present:
                structured.setdefault("pages", []).append({"page_idx": n - 1, "items": []})
        structured["pages"].sort(key=lambda p: p.get("page_idx", -1))
    present = {p.get("page_no") for p in result.pages}
    for n in states:
        if n not in present:
            result.pages.append({"page_no": n, "text": "", "source": "coverage_failed"})
    result.pages.sort(key=lambda p: p.get("page_no", 0))
    result.total_pages = len(states)
    result.text = "\n\n".join(p.get("text", "") for p in result.pages if p.get("text"))
    metadata["page_coverage"] = receipt
    result.parse_failed_pages = len(receipt["missing_page_numbers"])
    if receipt["missing_page_numbers"]:
        result.parse_status = "partial" if covered else "failed"
    elif covered and result.parse_status in {"partial", "failed"}:
        result.parse_status = "success"
    return receipt


def persist_page_coverage(conn: Any, *, parse_run_id: str, receipt: dict | None) -> None:
    if not receipt:
        return
    for page in receipt["pages"]:
        execute(conn, """INSERT INTO document_parse_pages
            (parse_run_id,page_no,status,failure_reason,attempts,retry_count,updated_at)
            VALUES(%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(parse_run_id,page_no) DO UPDATE SET status=EXCLUDED.status,
            failure_reason=EXCLUDED.failure_reason,attempts=EXCLUDED.attempts,
            retry_count=EXCLUDED.retry_count,updated_at=EXCLUDED.updated_at""",
            (parse_run_id, page["page_no"], page["status"], page["failure_reason"],
             1 + page["retry_count"], page["retry_count"], utc_now_iso()))


def mineru_page_text(page: dict) -> str:
    parts = []
    for item in page.get("items", []):
        content = item.get("content") or {}
        if item.get("type") == "table":
            parts.extend(str(c.get("text") or "") for c in _table_item_cells(item))
            for key in ("caption", "footnote"):
                value = content.get(key) or []
                parts.extend(value if isinstance(value, list) else [str(value)])
        else:
            parts.append(str(content.get("text") or ""))
    return "\n\n".join(p for p in parts if p)


def replay_mineru_payload(*, source_path: Path, raw_payload: dict, expected_file_sha256: str,
                         expected_raw_hash: str) -> tuple[ParseResult, dict]:
    """Rebuild from saved OCR without contacting a provider or editing old facts."""
    import copy
    import hashlib
    import fitz
    if hashlib.sha256(source_path.read_bytes()).hexdigest() != expected_file_sha256.removeprefix("sha256:"):
        raise DocumentParseOrchestratorError("source_file_changed")
    if canonical_hash(raw_payload) != expected_raw_hash:
        raise DocumentParseOrchestratorError("raw_ocr_hash_mismatch")
    if raw_payload.get("schema_version") != mineru_ir.MINERU_STRUCTURED_SCHEMA_VERSION:
        raise DocumentParseOrchestratorError("mineru_structured_payload_missing")
    with fitz.open(source_path) as pdf:
        page_count = len(pdf)
    pages = []
    for page in raw_payload.get("pages", []):
        pages.append({"page_no": page["page_idx"] + 1, "text": mineru_page_text(page), "source": "mineru_table_first"})
    result = ParseResult(text="\n\n".join(p["text"] for p in pages), pages=pages,
        total_pages=page_count, ocr_pages=page_count, parse_status="success",
        metadata={"structured_content": copy.deepcopy(raw_payload), "raw_ocr_structured_payload_hash": expected_raw_hash,
                  "reused_saved_mineru": True})
    plan = build_parse_plan(source_path=source_path, requested_strategy="mineru_table_first", ocr_transmission_authorized=True)
    plan.update(parser_execution="saved_mineru_replay", external_transmission_required=False,
                external_transmission_authorized=False)
    plan["parse_plan_hash"] = canonical_hash({k: v for k, v in plan.items() if k != "parse_plan_hash"})
    return validate_parse_result(source_path=source_path, plan=plan, result=result, allow_table_page_degradation=True), plan


def persist_parse_run(
    conn: Any,
    *,
    manifest: dict[str, Any],
    parse_plan: dict[str, Any],
    parse_result: ParseResult,
    document_ir: dict[str, Any],
    coverage_ledger: dict[str, Any],
    artifact_paths: dict[str, str],
) -> dict[str, Any]:
    governance = manifest.get("document_governance") if isinstance(manifest.get("document_governance"), dict) else {}
    document_id = str(governance.get("document_id") or "")
    if not document_id:
        raise DocumentParseOrchestratorError("parse_run_document_binding_missing")
    document = fetch_one(
        conn,
        "SELECT document_id FROM distilled_documents WHERE document_id=%s FOR UPDATE",
        (document_id,),
    )
    if not document:
        raise DocumentParseOrchestratorError("distilled_document_not_found")
    source_file_id = str(manifest.get("source_file_id") or "")
    source_file_sha256 = str(manifest.get("source_file_sha256") or "")
    file_row = fetch_one(conn, "SELECT file_sha256 FROM files WHERE file_id=%s", (source_file_id,))
    if not file_row:
        raise DocumentParseOrchestratorError("source_file_not_found")
    if str(file_row.get("file_sha256") or "") != source_file_sha256:
        raise DocumentParseOrchestratorError("source_file_hash_mismatch")
    initial_coverage_state_hash = _validate_coverage_ledger(coverage_ledger)
    parse_run_id = str(document_ir.get("parse_run_id") or parse_run_id_for(manifest))
    raw_artifact_hash = str(((parse_result.metadata or {}).get("raw_ocr_structured_payload_hash") or ""))
    table_asset_hash = canonical_hash(
        [str(table.get("table_asset_hash") or "") for table in document_ir.get("tables") or []]
    )
    immutable_identity = {
        "distillation_run_id": str(manifest.get("run_id") or ""),
        "document_id": document_id,
        "source_file_id": source_file_id,
        "source_file_sha256": source_file_sha256,
        "parse_strategy": str(parse_plan.get("effective_strategy") or manifest.get("parse_strategy") or "fast"),
        "parse_plan_hash": str(parse_plan.get("parse_plan_hash") or ""),
        "document_ir_hash": str(document_ir.get("ir_hash") or ""),
        "raw_artifact_hash": raw_artifact_hash,
        "table_asset_hash": table_asset_hash,
    }
    existing = fetch_one(conn, "SELECT * FROM document_parse_runs WHERE parse_run_id=%s", (parse_run_id,))
    if existing:
        existing_identity = {key: str(existing.get(key) or "") for key in immutable_identity}
        if existing_identity != immutable_identity:
            raise DocumentParseOrchestratorError("parse_run_artifact_hash_mismatch")
        counts = fetch_one(
            conn,
            """SELECT
              (SELECT COUNT(*) FROM document_blocks WHERE parse_run_id=%s) AS block_count,
              (SELECT COUNT(*) FROM document_tables WHERE parse_run_id=%s) AS table_count,
              (SELECT COUNT(*) FROM document_table_cells WHERE parse_run_id=%s) AS cell_count,
              (SELECT COUNT(*) FROM document_coverage_units WHERE parse_run_id=%s) AS coverage_count""",
            (parse_run_id, parse_run_id, parse_run_id, parse_run_id),
        ) or {}
        expected_counts = {
            "block_count": len(document_ir.get("blocks") or []),
            "table_count": len(document_ir.get("tables") or []),
            "cell_count": len(document_ir.get("table_cells") or []),
            "coverage_count": len(coverage_ledger.get("units") or []),
        }
        if any(int(counts.get(key) or 0) != value for key, value in expected_counts.items()):
            raise DocumentParseOrchestratorError("parse_run_artifact_rows_mismatch")
        return existing
    now = utc_now_iso()
    parser_backend = ",".join(str(value) for value in parse_result.parse_sources or []) or "unknown"
    parse_status = "success" if parse_result.parse_status == "success" else "partial" if parse_result.pages else "failed"
    execute(
        conn,
        """INSERT INTO document_parse_runs(
          parse_run_id,distillation_run_id,document_id,source_file_id,source_file_sha256,parse_strategy,
          parser_backend,parse_plan_hash,parse_status,document_ir_hash,raw_artifact_hash,table_asset_hash,
          coverage_state_hash,artifact_paths_json,created_by,created_at,updated_at)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            parse_run_id,
            str(manifest.get("run_id") or ""),
            document_id,
            source_file_id,
            source_file_sha256,
            str(parse_plan.get("effective_strategy") or manifest.get("parse_strategy") or "fast"),
            parser_backend,
            str(parse_plan.get("parse_plan_hash") or ""),
            parse_status,
            immutable_identity["document_ir_hash"],
            raw_artifact_hash or None,
            table_asset_hash,
            initial_coverage_state_hash,
            dumps_json(artifact_paths),
            str(manifest.get("created_by") or "system"),
            now,
            now,
        ),
    )
    persist_document_ir_rows(
        conn,
        parse_run_id=parse_run_id,
        document_ir=document_ir,
        coverage_ledger=coverage_ledger,
        now=now,
    )
    return fetch_one(conn, "SELECT * FROM document_parse_runs WHERE parse_run_id=%s", (parse_run_id,)) or {}


def persist_document_ir_rows(
    conn: Any,
    *,
    parse_run_id: str,
    document_ir: dict[str, Any],
    coverage_ledger: dict[str, Any],
    now: str | None = None,
) -> None:
    """Write the DB structure records of one parse run (blocks/tables/cells/coverage).

    Shared by the legacy distillation writer and the canonical ingest writer so
    both produce byte-identical structure rows from the same IR.
    """
    now = now or utc_now_iso()
    for block in document_ir.get("blocks") or []:
        execute(
            conn,
            """INSERT INTO document_blocks(document_block_id,parse_run_id,block_id,source_block_id,page_no,order_index,
              block_kind,role_hint,locator,text_hash,block_hash,source_ref_json)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                _row_id("document_block", parse_run_id, block.get("block_id")),
                parse_run_id,
                block.get("block_id"),
                block.get("source_block_id"),
                block.get("page_no"),
                int(block.get("order_index") or 0),
                str(block.get("block_kind") or "text_segment"),
                block.get("role_hint"),
                block.get("locator"),
                block.get("text_hash"),
                block.get("block_hash"),
                dumps_json(block.get("source_ref")) if block.get("source_ref") else None,
            ),
        )
    for table in document_ir.get("tables") or []:
        execute(
            conn,
            """INSERT INTO document_tables(document_table_id,parse_run_id,table_id,page_no,page_numbers_json,order_index,
              bbox_json,caption_json,footnote_json,header_rows_json,structure_status,row_count,column_count,
              matrix_status,slot_map_hash,parser_backend,table_asset_hash,raw_artifact_hash,source_block_ids_json)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                _row_id("document_table", parse_run_id, table.get("table_id")),
                parse_run_id,
                table.get("table_id"),
                table.get("page_no"),
                dumps_json(table.get("page_numbers") or []),
                int(table.get("order_index") or 0),
                dumps_json(table.get("bbox")) if table.get("bbox") is not None else None,
                dumps_json(table.get("caption") or []),
                dumps_json(table.get("footnote") or []),
                dumps_json(table.get("header_rows_json") or []),
                str(table.get("structure_status") or "needs_human_review"),
                int(table.get("row_count") or 0) or None,
                int(table.get("column_count") or 0) or None,
                table.get("matrix_status"),
                table.get("slot_map_hash"),
                str(table.get("parser") or "unknown"),
                str(table.get("table_asset_hash") or canonical_hash(table)),
                table.get("raw_artifact_hash") or None,
                dumps_json(table.get("source_block_ids") or []),
            ),
        )
    for cell in document_ir.get("table_cells") or []:
        execute(
            conn,
            """INSERT INTO document_table_cells(document_table_cell_id,parse_run_id,table_id,row_id,cell_id,page_no,
              row_index,column_index,rowspan,colspan,is_header,header_path_json,text_hash,cell_value_state,bbox_json,locator)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                _row_id("document_cell", parse_run_id, cell.get("cell_id")),
                parse_run_id,
                cell.get("table_id"),
                cell.get("row_id"),
                cell.get("cell_id"),
                cell.get("page_no"),
                int(cell.get("row_index") or 0),
                int(cell.get("column_index") or 0),
                int(cell.get("rowspan") or 1),
                int(cell.get("colspan") or 1),
                bool(cell.get("is_header")),
                dumps_json(cell.get("header_path_json") or []),
                cell.get("text_hash"),
                cell.get("cell_value_state"),
                dumps_json(cell.get("bbox")) if cell.get("bbox") is not None else None,
                cell.get("locator"),
            ),
        )
    figures_by_id = {str(figure.get("figure_id") or ""): figure for figure in document_ir.get("figures") or []}
    for figure_id, figure in figures_by_id.items():
        execute(
            conn,
            """INSERT INTO document_figures(
              document_figure_id,parse_run_id,figure_id,page_no,page_order_index,bbox_json,figure_kind,
              bbox_space,crop_transform_json,asset_ref,asset_hash,graph_extraction_status,graph_review_status,graph_hash,qa_eligible,
              source_block_id,extractor_receipt_json)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                _row_id("document_figure", parse_run_id, figure_id),
                parse_run_id,
                figure_id,
                figure.get("page_no"),
                figure.get("page_order_index"),
                dumps_json(figure.get("bbox")) if figure.get("bbox") is not None else None,
                str(figure.get("figure_kind") or "other"),
                str(figure.get("bbox_space") or "unknown"),
                dumps_json(figure.get("crop_transform")) if figure.get("crop_transform") is not None else None,
                figure.get("asset_ref") or None,
                figure.get("asset_hash") or None,
                str(figure.get("graph_extraction_status") or "unsupported"),
                str(figure.get("graph_review_status") or "unreviewed"),
                figure.get("graph_hash") or None,
                graph_qa_eligible(figure),
                figure.get("source_block_id"),
                dumps_json(figure.get("extractor_receipt") or {}),
            ),
        )
    for node in document_ir.get("figure_nodes") or []:
        execute(
            conn,
            """INSERT INTO document_figure_nodes(
              document_figure_node_id,parse_run_id,figure_id,node_id,node_kind,text,text_hash,bbox_json)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                _row_id("document_figure_node", parse_run_id, node.get("node_id")),
                parse_run_id,
                node.get("figure_id"),
                node.get("node_id"),
                str(node.get("node_kind") or "unknown"),
                node.get("text") or None,
                node.get("text_hash") or None,
                dumps_json(node.get("bbox")) if node.get("bbox") is not None else None,
            ),
        )
    for edge in document_ir.get("figure_edges") or []:
        execute(
            conn,
            """INSERT INTO document_figure_edges(
              document_figure_edge_id,parse_run_id,figure_id,edge_id,from_node_id,to_node_id,
              condition_label,label_hash,source_bbox_json)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                _row_id("document_figure_edge", parse_run_id, edge.get("edge_id")),
                parse_run_id,
                edge.get("figure_id"),
                edge.get("edge_id"),
                edge.get("from_node_id"),
                edge.get("to_node_id"),
                edge.get("condition_label") or None,
                edge.get("label_hash") or None,
                dumps_json(edge.get("source_bbox")) if edge.get("source_bbox") is not None else None,
            ),
        )
    for unit in coverage_ledger.get("units") or []:
        state_hash = canonical_hash({field: unit.get(field) for field in MUTABLE_COVERAGE_FIELDS})
        execute(
            conn,
            """INSERT INTO document_coverage_units(coverage_unit_id,parse_run_id,unit_type,source_ref_json,
              coverage_status,reason,reviewed_by,reviewed_at,candidate_item_ids_json,spot_check_decision_json,
              value_tier_override,state_hash,created_at,updated_at)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                unit.get("coverage_unit_id"),
                parse_run_id,
                unit.get("unit_type"),
                dumps_json(unit.get("source_ref") or {}),
                unit.get("coverage_status"),
                unit.get("reason") or None,
                unit.get("reviewed_by"),
                unit.get("reviewed_at"),
                dumps_json(unit.get("candidate_item_ids_json") or []),
                dumps_json(unit.get("spot_check_decision")) if unit.get("spot_check_decision") is not None else None,
                unit.get("value_tier_override"),
                state_hash,
                now,
                now,
            ),
        )


def _row_id(prefix: str, *parts: Any) -> str:
    value = "|".join(str(part or "") for part in parts)
    return prefix + "_" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def persist_coverage_ledger(
    conn: Any,
    *,
    parse_run_id: str,
    ledger: dict[str, Any],
    expected_coverage_state_hash: str,
) -> None:
    supplied_state_hash = _validate_coverage_ledger(ledger)
    parse_row = fetch_one(
        conn,
        "SELECT coverage_state_hash FROM document_parse_runs WHERE parse_run_id=%s FOR UPDATE",
        (parse_run_id,),
    )
    if not parse_row:
        raise DocumentParseOrchestratorError("parse_run_not_found")
    current_state_hash = str(parse_row.get("coverage_state_hash") or "")
    unit_ids = [str(unit["coverage_unit_id"]) for unit in ledger.get("units") or []]
    persisted_rows = fetch_all(
        conn,
        "SELECT coverage_unit_id,state_hash FROM document_coverage_units WHERE parse_run_id=%s FOR UPDATE",
        (parse_run_id,),
    )
    persisted_unit_ids = {str(row.get("coverage_unit_id") or "") for row in persisted_rows}
    if persisted_unit_ids != set(unit_ids):
        raise DocumentParseOrchestratorError("coverage_unit_rows_mismatch")
    if current_state_hash == supplied_state_hash:
        expected_unit_hashes = {
            str(unit["coverage_unit_id"]): canonical_hash(
                {field: unit.get(field) for field in MUTABLE_COVERAGE_FIELDS}
            )
            for unit in ledger.get("units") or []
        }
        persisted_unit_hashes = {
            str(row.get("coverage_unit_id") or ""): str(row.get("state_hash") or "")
            for row in persisted_rows
        }
        if persisted_unit_hashes != expected_unit_hashes:
            raise DocumentParseOrchestratorError("coverage_unit_state_hash_mismatch")
        return
    if current_state_hash != expected_coverage_state_hash:
        raise DocumentParseOrchestratorError("coverage_state_conflict")
    now = utc_now_iso()
    for unit in ledger.get("units") or []:
        state_hash = canonical_hash({field: unit.get(field) for field in MUTABLE_COVERAGE_FIELDS})
        execute(
            conn,
            """UPDATE document_coverage_units SET coverage_status=%s,reason=%s,reviewed_by=%s,reviewed_at=%s,
              candidate_item_ids_json=%s,spot_check_decision_json=%s,value_tier_override=%s,state_hash=%s,updated_at=%s
              WHERE parse_run_id=%s AND coverage_unit_id=%s""",
            (
                unit.get("coverage_status"),
                unit.get("reason") or None,
                unit.get("reviewed_by"),
                unit.get("reviewed_at"),
                dumps_json(unit.get("candidate_item_ids_json") or []),
                dumps_json(unit.get("spot_check_decision")) if unit.get("spot_check_decision") is not None else None,
                unit.get("value_tier_override"),
                state_hash,
                now,
                parse_run_id,
                unit.get("coverage_unit_id"),
            ),
        )
    execute(
        conn,
        "UPDATE document_parse_runs SET coverage_state_hash=%s,updated_at=%s WHERE parse_run_id=%s",
        (supplied_state_hash, now, parse_run_id),
    )


def load_source_coverage_ledger(
    conn: Any,
    *,
    distillation_run_id: str | None = None,
    parse_run_id: str | None = None,
    lock: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Rebuild the Phase A coverage ledger from PostgreSQL and verify its hash."""
    if bool(distillation_run_id) == bool(parse_run_id):
        raise DocumentParseOrchestratorError("coverage_run_identity_required")
    key = "parse_run_id" if parse_run_id else "distillation_run_id"
    parse_row = fetch_one(
        conn,
        f"SELECT * FROM document_parse_runs WHERE {key}=%s" + (" FOR UPDATE" if lock else ""),
        (parse_run_id or distillation_run_id,),
    )
    if not parse_row:
        raise DocumentParseOrchestratorError("parse_run_not_found")
    rows = fetch_all(
        conn,
        """SELECT coverage_unit_id,unit_type,source_ref_json,coverage_status,reason,
                  reviewed_by,reviewed_at,candidate_item_ids_json,spot_check_decision_json,
                  value_tier_override
           FROM document_coverage_units
           WHERE parse_run_id=%s
           ORDER BY coverage_unit_id""" + (" FOR UPDATE" if lock else ""),
        (parse_row["parse_run_id"],),
    )
    units = [
        {
            "coverage_unit_id": str(row.get("coverage_unit_id") or ""),
            "unit_type": str(row.get("unit_type") or ""),
            "source_ref": loads_json(row.get("source_ref_json"), {}),
            "coverage_status": str(row.get("coverage_status") or ""),
            "reason": str(row.get("reason") or ""),
            "reviewed_by": row.get("reviewed_by"),
            "reviewed_at": row.get("reviewed_at"),
            "candidate_item_ids_json": loads_json(row.get("candidate_item_ids_json"), []),
            "spot_check_decision": loads_json(row.get("spot_check_decision_json"), None),
            "value_tier_override": row.get("value_tier_override"),
        }
        for row in rows
    ]
    ledger = finalize_coverage_ledger(
        {
            "schema_version": "document_source_coverage/v1",
            "parse_run_id": str(parse_row["parse_run_id"]),
            "document_ir_hash": parse_row.get("document_ir_hash"),
            "units": units,
        }
    )
    if str(ledger["coverage_state_hash"]) != str(parse_row.get("coverage_state_hash") or ""):
        raise DocumentParseOrchestratorError("coverage_state_hash_drift")
    return parse_row, ledger


def load_document_table_preview(
    conn: Any,
    *,
    parse_run_id: str,
    table_id: str,
    document_ir: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return one table bound to the parse run, preferring verified Document IR text."""
    table = fetch_one(
        conn,
        "SELECT * FROM document_tables WHERE parse_run_id=%s AND table_id=%s",
        (parse_run_id, table_id),
    )
    if not table:
        raise DocumentParseOrchestratorError("document_table_not_found")
    if document_ir is None:
        try:
            document_ir = dict(load_document_ir(conn, parse_run_id).get("document_ir") or {})
        except DocumentIrRepositoryError:
            # Compatibility for distillation runs created before the canonical
            # repository contract. New canonical callers pass their already
            # hash-verified IR above and never depend on this legacy pointer.
            parse_row = fetch_one(
                conn,
                "SELECT artifact_paths_json FROM document_parse_runs WHERE parse_run_id=%s",
                (parse_run_id,),
            ) or {}
            document_ir = {}
            paths = loads_json(parse_row.get("artifact_paths_json"), {})
            relative_path = str(paths.get("document_ir") or "").strip() if isinstance(paths, dict) else ""
            if relative_path:
                repo_root = Path(__file__).resolve().parents[3]
                candidate = (repo_root / relative_path).resolve()
                try:
                    candidate.relative_to(repo_root)
                except ValueError as exc:
                    raise DocumentParseOrchestratorError("document_ir_path_invalid") from exc
                if candidate.is_file():
                    try:
                        parsed = json.loads(candidate.read_text(encoding="utf-8"))
                    except (OSError, ValueError) as exc:
                        raise DocumentParseOrchestratorError("document_ir_unreadable") from exc
                    if isinstance(parsed, dict) and str(parsed.get("parse_run_id") or "") == parse_run_id:
                        document_ir = parsed
    ir_table = next(
        (value for value in document_ir.get("tables") or [] if str(value.get("table_id") or "") == table_id),
        {},
    )
    ir_cells = [
        value
        for value in document_ir.get("table_cells") or []
        if str(value.get("table_id") or "") == table_id
    ]
    db_cells = fetch_all(
        conn,
        """SELECT row_id,cell_id,page_no,row_index,column_index,rowspan,colspan,is_header,
                  header_path_json,text_hash,cell_value_state,locator
           FROM document_table_cells
           WHERE parse_run_id=%s AND table_id=%s
           ORDER BY row_index,column_index,cell_id""",
        (parse_run_id, table_id),
    )
    text_by_cell = {
        str(value.get("cell_id") or ""): str(value.get("text") or "")
        for value in ir_cells
        if str(value.get("cell_id") or "")
    }
    return {
        "table_id": table_id,
        "page_no": table.get("page_no"),
        "page_numbers": loads_json(table.get("page_numbers_json"), []),
        "caption": loads_json(table.get("caption_json"), []),
        "footnote": loads_json(table.get("footnote_json"), []),
        "headers": ir_table.get("header_rows") or loads_json(table.get("header_rows_json"), []),
        "structure_status": table.get("structure_status"),
        # The immutable IR is the canonical owner of the table shape.  Legacy
        # projections can have null dimensions even though the active IR still
        # records the detected grid.  Prefer the IR so the UI can render every
        # missing legacy slot explicitly as unknown instead of showing an empty
        # table that looks like a successful expansion.
        "row_count": ir_table.get("row_count") if ir_table.get("row_count") is not None else table.get("row_count"),
        "column_count": ir_table.get("column_count") if ir_table.get("column_count") is not None else table.get("column_count"),
        "matrix_status": ir_table.get("matrix_status") or table.get("matrix_status"),
        "slot_map_hash": ir_table.get("slot_map_hash") or table.get("slot_map_hash"),
        "slot_map": ir_table.get("slot_map") or [],
        "slot_map_unknown_reasons": ir_table.get("slot_map_unknown_reasons") or [],
        "structure_html": ir_table.get("structure_html") or "",
        "structure_html_hash": ir_table.get("structure_html_hash") or "",
        "cells": [
            {
                "row_id": row.get("row_id"),
                "cell_id": row.get("cell_id"),
                "row_index": row.get("row_index"),
                "column_index": row.get("column_index"),
                "rowspan": row.get("rowspan"),
                "colspan": row.get("colspan"),
                "is_header": bool(row.get("is_header")),
                "header_path": loads_json(row.get("header_path_json"), []),
                "cell_value_state": row.get("cell_value_state"),
                "text": text_by_cell.get(str(row.get("cell_id") or ""), ""),
            }
            for row in db_cells
        ],
    }
