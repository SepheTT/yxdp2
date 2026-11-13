from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

KB_CITATION_UNVERIFIED_WARNING = "tool_runtime_kb_citation_unverified"
KB_CITATION_UNVERIFIED_NOTICE = "⚠️ 原回答包含未核验出处，系统已移除相关引用；以下内容需人工核实。"

# Generic-chat visible-citation audit. Separate constant on purpose: the notice
# above is a Default Agent / deep-agent user-facing contract and is never
# injected into generic chat text.
CHAT_VISIBLE_CITATION_REMOVED_WARNING = "chat_visible_citation_removed"

_CITATION_CONTEXT_RE = re.compile(r"(依据|参考|来源|根据|出自)\s*[:：]?")
_CITATION_RE = re.compile(r"《([^》]{1,160})》(?:\s*[,，]?\s*第\s*(\d+)\s*页)?")
_WHITESPACE_RE = re.compile(r"[\s\u3000]+")
_SAFE_RELEASE_PREFIX_RE = re.compile(
    r"^(?:【|\[)\s*\d{4}年(?:\d{1,2}月)?(?:\d{1,2}日)?\s*"
    r"(?:发布|修订|更新|版)\s*(?:】|\])\s*"
)
_DOCUMENT_EXTENSION_RE = re.compile(r"\.(?:pdf|md|docx?|txt)$", re.IGNORECASE)
# What is left of a basis line once its unverified locator and quotes are removed.
_EMPTY_LOCATOR_LINE_RE = re.compile(
    r"\s*(?:(?:依据|参考|来源|根据|出自|原文|引用原文)\s*[:：]?|第\s*\d+(?:\s*[-–—~至]\s*\d+)?\s*页|[\s、，,；;])*")
_STRIPPED_BASIS_NOTE = "依据：出处未核实，待人工核对"


@dataclass(frozen=True)
class AuditOutcome:
    new_text: str
    warnings: list[str]
    trace_step: dict[str, Any] | None
    # Citations this audit accepted against the returned search results, as
    # `{"doc_title", "page_no"}`. Kept as a field (not re-derived from
    # `trace_step`) so a grounding projection can be gated on the audit verdict.
    verified: tuple[dict[str, Any], ...] = ()


def audit_kb_citations(output_text: str, audit_events: list[dict[str, Any]] | None,
                       *, registry: Any = None, records: dict | None = None, read_windows=()) -> AuditOutcome:
    """Adapt S1's delivered-passage matcher to the legacy visible audit/notice.

    A title mention claims neither a page nor a quote. Only child_basis (also
    used by the common result exit) decides whether a locator/quote is supported.
    Never re-read the full chunk to validate text the model was not served.
    """
    from app.services.table_finding_evidence import (
        child_basis, _same_document, _unavailable, object_original_quotes, ORIGINAL_QUOTE_LINE, ITEM_HEADING_LINE,
    )
    from app.services.evidence_floor_service import delivered_sources

    text = str(output_text or "")
    object_ranges = object_original_quotes(text, records or {})
    events = [event for event in (audit_events or []) if isinstance(event, dict)]
    returned = _returned_sources(events)
    sources = [
        dict(source_ref=f"audit-{index}", document_id=item.get("document_id") or "",
             document_name=item["doc_title"], page_no=item["page_no"],
             excerpt=item.get("excerpt") or "") for index, item in enumerate(returned)]
    if registry is not None:
        sources.extend(delivered_sources(registry))
    # Keep the original text offsets: identical locators can have one genuine
    # quote and one forged quote, and must not be stripped as a title/page set.
    matches = list(_CITATION_RE.finditer(text))
    cited, verified, stripped, mentions, patches, renames = [], [], [], [], [], []
    claim_ranges = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        segment = text[match.start():end]
        # A later paragraph's quote/marker is not part of this title mention.
        segment = re.split(r"\n[ \t]*\n", segment, maxsplit=1)[0]
        next_item = ITEM_HEADING_LINE.search(segment)
        if next_item:
            segment = segment[:next_item.start()]
        claim_ranges.append((match.start(), match.start() + len(segment)))
        item = {"doc_title": _normalize_title(match.group(1)),
                "page_no": _normalize_page_no(match.group(2))}
        claim = re.sub(r"\[\[source:[^\]]+\]\]", "", segment)
        if _unavailable(text[:match.start()], segment[match.end() - match.start():]):
            basis, rejected = [], []
        else:
            basis, rejected = child_basis(claim, sources, getattr(registry, "run_id", ""),
                quote_names_document=True, read_windows=read_windows)
        cited.append(item)
        if rejected:
            stripped.append(item)
            patches.append((match.start(), match.end()))
            # Remove claimed verbatim passages as well as their locator. Keep
            # unrelated answer prose and valid citations on the same line.
            for quote in re.finditer(r'[“「"]([^”」"\n]+)[”」"]', segment):
                patches.append((match.start() + quote.start(), match.start() + quote.end()))
            for quote in ORIGINAL_QUOTE_LINE.finditer(segment):
                patches.append((match.start() + quote.start(), match.start() + quote.end()))
        elif basis:
            verified.append(item)
            names = {b["document_name"] for b in basis}
            name = next(iter(names))
            if len(names) == 1 and not _same_document(match.group(1), name, _canonical_title):
                # The quote identified a delivered document the model misnamed;
                # show its real title so the citation resolves to its receipt.
                renames.append((match.start(1), match.end(1), name))
                item["doc_title"] = _normalize_title(name)
        else:
            mentions.append(item)
    # Explicit quotes outside locator paragraphs still need delivery support.
    for quote in ORIGINAL_QUOTE_LINE.finditer(text):
        if any(start <= quote.start() < end for start, end in claim_ranges):
            continue
        if any(start == quote.start() and end == quote.end() for start, end, _ in object_ranges):
            continue
        _, rejected = child_basis(quote.group(), sources, getattr(registry, "run_id", ""), read_windows=read_windows)
        if rejected:
            stripped.append({"doc_title": "", "page_no": None})
            patches.append((quote.start(), quote.end()))
    trace_step = _build_trace_step(events=events, cited=cited, returned=returned, stripped=stripped)
    if trace_step is not None:
        trace_step["verified"] = verified
        if mentions:
            trace_step["mentions"] = mentions
    if not patches:
        for start, end, name in reversed(renames):
            text = text[:start] + name + text[end:]
        return AuditOutcome(text, [], trace_step, tuple(verified))
    # Union overlapping ranges before deleting them.
    merged = []
    for start, end in sorted(patches):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    cleaned = text
    edits = [(start, end, "") for start, end in merged] + renames
    for start, end, replacement in sorted(edits, reverse=True):
        cleaned = cleaned[:start] + replacement + cleaned[end:]
    lines = []
    for line in cleaned.splitlines():
        if _EMPTY_LOCATOR_LINE_RE.fullmatch(line) and line.strip():
            if "依据" not in line:
                continue
            line = _STRIPPED_BASIS_NOTE
        lines.append(line)
    cleaned = "\n".join(lines).strip()
    if KB_CITATION_UNVERIFIED_NOTICE not in cleaned:
        cleaned = f"{KB_CITATION_UNVERIFIED_NOTICE}\n\n{cleaned.lstrip()}"
    return AuditOutcome(cleaned, [KB_CITATION_UNVERIFIED_WARNING], trace_step, tuple(verified))


def record_kb_search_accesses(registry: Any, audit_events: list[dict[str, Any]] | None) -> bool:
    """Feed this run's `kb_search_audit` into `registry`'s access log.

    `kb_search_audit` already is the record of what the host tried and what it
    served, so it — not a second call site in the dispatch path — is what the
    `unavailable` / `error` statuses are resolved from. Idempotent: a registry that
    already carries accesses is left untouched, so a second finalize pass (or a
    caller that runs both the audited-citation and the marker projection) cannot
    inflate the counts.

    Returns True when the registry ends up with at least one access, i.e. when this
    run really reached the KB. A run that never searched keeps an empty access log,
    which is what lets a caller leave a non-KB answer's payload untouched.
    """
    from app.services.knowledge_source_projection_service import (
        ACCESS_STATUSES,
        HostReceiptRegistry,
    )

    if not isinstance(registry, HostReceiptRegistry):
        raise TypeError("host_receipt_registry_required")
    if registry.accesses:
        return True
    for event in audit_events or []:
        if not isinstance(event, dict):
            continue
        status = str(event.get("status") or "")
        if status not in ACCESS_STATUSES:
            continue
        registry.record_access(
            channel=str(event.get('tool') or 'search_skill_kb'),
            status=status,
            detail=str(event.get("error") or ""),
        )
    return bool(registry.accesses)


@dataclass(frozen=True)
class KbCitationGrounding:
    """Public projection + host-only trace for an audited tool-runtime answer."""

    knowledge_grounding: dict[str, Any]
    trace: dict[str, Any]


def project_audited_kb_citations(
    outcome: AuditOutcome,
    registry: Any,
    audit_events: list[dict[str, Any]] | None = None,
) -> KbCitationGrounding | None:
    """Project already-audited KB citations onto this run's host receipts.

    Unlike `audit_chat_visible_citations` this never touches the answer text:
    `audit_kb_citations` has already removed every citation it could not verify.
    Display eligibility needs *both* gates to pass:

    1. the audit verified the visible citation against the titles/pages the KB
       search actually returned this run, and
    2. that title/page resolves to exactly one receipt the host minted for a hit
       it returned this run (`HostReceiptRegistry.find_by_document_name`).

    So an invented title, a real title cited with a page the host never served, a
    title shared by two documents, and a candidate the host retrieved but never
    handed to the model all fail to produce a source. Returns `None` when the run
    never accessed the KB, so a non-KB answer keeps today's payload verbatim.
    """
    from app.services.knowledge_source_projection_service import (
        CitationValidation,
        SourceReceipt,
        build_grounding_trace,
        project_knowledge_grounding,
    )

    if not record_kb_search_accesses(registry, audit_events):
        return None

    returned = _returned_sources(
        [event for event in (audit_events or []) if isinstance(event, dict)]
    )
    accepted: list[SourceReceipt] = []
    accepted_refs: set[str] = set()
    rejected: list[dict[str, Any]] = []
    projected: list[dict[str, Any]] = []
    for item in outcome.verified:
        title = _normalize_title(item.get("doc_title"))
        page_no = _normalize_page_no(item.get("page_no"))
        authoritative_title = _authoritative_returned_title(
            title,
            page_no,
            returned,
        )
        receipt, reason = registry.find_by_document_name(
            authoritative_title or title,
            page_no,
        )
        if receipt is None:
            rejected.append({"document_name": title, "page_no": page_no, "reason": reason})
            continue
        projected.append({"doc_title": title, "page_no": page_no})
        if receipt.source_ref not in accepted_refs:
            accepted_refs.add(receipt.source_ref)
            accepted.append(receipt)

    validation = CitationValidation(accepted=tuple(accepted), rejected=tuple(rejected))
    trace = build_grounding_trace(registry, validation)
    trace["step"] = "kb_citation_grounding"
    trace["audited_citations"] = {
        "verified": [dict(item) for item in outcome.verified],
        "projected": projected,
    }
    return KbCitationGrounding(
        knowledge_grounding=project_knowledge_grounding(registry, validation),
        trace=trace,
    )


def _authoritative_returned_title(
    cited_title: str,
    page_no: int | None,
    returned: list[dict[str, Any]],
) -> str | None:
    """Map an already-verified visible alias back to one served title.

    The audit deliberately accepts harmless Unicode, extension and release-prefix
    variants only when they identify one authoritative returned title.  Receipt
    projection must use that title instead of the normalized model spelling;
    otherwise NFKC-normalized parentheses or an omitted ``.pdf`` pass the audit
    but incorrectly project ``not_used``.
    """

    from app.services.table_finding_evidence import _same_document

    titles = {str(item.get("doc_title") or "") for item in returned
              if _same_document(cited_title, item.get("doc_title"), _canonical_title)
              and (page_no is None or item.get("page_no") == page_no)}
    return next(iter(titles)) if len(titles) == 1 else None


@dataclass(frozen=True)
class VisibleCitationAudit:
    """Result of the generic-chat visible-citation audit.

    `new_text` is the only thing a caller may stream or persist: every citation
    the host could not verify against the registry is already gone from it.
    `knowledge_grounding` is the frozen public projection (status/scope/sources),
    built solely from host receipts. `trace` is host-only diagnostics.
    """

    new_text: str
    knowledge_grounding: dict[str, Any]
    trace: dict[str, Any]
    warnings: list[str]


def audit_chat_visible_citations(
    output_text: str,
    registry: Any,
) -> VisibleCitationAudit:
    """Verify human-visible citations (`来源：《文档名》第 N 页`) in chat text.

    Every citation is resolved through `registry.find_by_document_name`, which is
    all-or-nothing: an unknown title, a page the host never served, and a title
    matching several served receipts all fail. Failing citations are stripped from
    the text before any caller can stream or persist it; verified ones stay. No
    user-facing banner is inserted — the removal is reported through `warnings`
    and `trace` only.

    Output sources come exclusively from the matched receipts, so a title the
    model invented can never become a source entry.
    """
    from app.services.knowledge_source_projection_service import (
        REJECT_PAGE_NOT_SERVED,
        CitationValidation,
        HostReceiptRegistry,
        SourceReceipt,
        build_grounding_trace,
        project_knowledge_grounding,
    )

    text = str(output_text or "")
    if not isinstance(registry, HostReceiptRegistry):
        raise TypeError("host_receipt_registry_required")

    cited = _extract_citations(text)
    accepted: list[SourceReceipt] = []
    accepted_refs: set[str] = set()
    rejected: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    verified: list[dict[str, Any]] = []

    for citation in cited:
        title = citation["doc_title"]
        page_no = citation.get("page_no")
        public = {"doc_title": title, "page_no": page_no}
        if page_no is not None and page_no <= 0:
            receipt, reason = None, REJECT_PAGE_NOT_SERVED
        else:
            receipt, reason = registry.find_by_document_name(title, page_no)
        if receipt is None:
            rejected.append({"document_name": title, "page_no": page_no, "reason": reason})
            removed.append(public)
            continue
        verified.append(public)
        if receipt.source_ref not in accepted_refs:
            accepted_refs.add(receipt.source_ref)
            accepted.append(receipt)

    validation = CitationValidation(accepted=tuple(accepted), rejected=tuple(rejected))
    cleaned = _strip_unverified_citations(text, removed) if removed else text

    trace = build_grounding_trace(registry, validation)
    trace["step"] = "chat_visible_citation_audit"
    trace["visible_citations"] = {
        "cited": [{"doc_title": item["doc_title"], "page_no": item.get("page_no")} for item in cited],
        "verified": verified,
        "removed": removed,
        "ok": not removed,
    }
    return VisibleCitationAudit(
        new_text=cleaned,
        knowledge_grounding=project_knowledge_grounding(registry, validation),
        trace=trace,
        warnings=[CHAT_VISIBLE_CITATION_REMOVED_WARNING] if removed else [],
    )


def _normalize_title(value: Any) -> str:
    normalized = unicodedata.normalize("NFKC", str(value or ""))
    return _WHITESPACE_RE.sub(" ", normalized.strip())


def _canonical_title(value: Any) -> str:
    title = _normalize_title(value).rsplit("/", 1)[-1]
    title = _SAFE_RELEASE_PREFIX_RE.sub("", title)
    title = _DOCUMENT_EXTENSION_RE.sub("", title)
    return _normalize_title(title)



def _normalize_page_no(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _returned_sources(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    returned: list[dict[str, Any]] = []
    seen: set[tuple[str, int | None, str]] = set()
    for event in events:
        if event.get("status") != "success":
            continue
        results = event.get("results")
        if not isinstance(results, list):
            continue
        for result in results:
            if not isinstance(result, dict):
                continue
            authoritative_title = str(result.get("doc_title") or "").strip()
            title = _normalize_title(authoritative_title)
            page_no = _normalize_page_no(result.get("page_no"))
            excerpt = str(result.get("content") or result.get("excerpt") or "")
            key = (title, page_no, excerpt)
            if not title or key in seen:
                continue
            seen.add(key)
            returned.append(
                {
                    "doc_title": authoritative_title,
                    "doc_title_norm": title,
                    "excerpt": excerpt,
                    "document_id": result.get("doc_id") or result.get("document_id"),
                    "page_no": page_no,
                }
            )
    return returned


def _extract_citations(text: str) -> list[dict[str, Any]]:
    citations: list[dict[str, Any]] = []
    for line_idx, line in enumerate(str(text or "").splitlines()):
        if not _CITATION_CONTEXT_RE.search(line):
            continue
        for match in _CITATION_RE.finditer(line):
            title = _normalize_title(match.group(1))
            if not title:
                continue
            citations.append(
                {
                    "line_idx": line_idx,
                    "start": match.start(),
                    "end": match.end(),
                    "doc_title": title,
                    "doc_title_norm": title,
                    "page_no": _normalize_page_no(match.group(2)),
                }
            )
    return citations


def _strip_unverified_citations(text: str, stripped: list[dict[str, Any]]) -> str:
    stripped_keys = {
        (_normalize_title(item.get("doc_title")), _normalize_page_no(item.get("page_no")))
        for item in stripped
    }
    cleaned_lines: list[str] = []
    for line in str(text or "").splitlines():
        if not _CITATION_CONTEXT_RE.search(line):
            cleaned_lines.append(line)
            continue
        line_citations = []
        for match in _CITATION_RE.finditer(line):
            key = (_normalize_title(match.group(1)), _normalize_page_no(match.group(2)))
            line_citations.append((match, key))
        fake_matches = [match for match, key in line_citations if key in stripped_keys]
        if not fake_matches:
            cleaned_lines.append(line)
            continue
        if len(fake_matches) == len(line_citations):
            continue
        new_line = line
        for match in reversed(fake_matches):
            new_line = new_line[:match.start()] + new_line[match.end():]
        new_line = re.sub(r"\s*([、，,；;])\s*([、，,；;])+", r"\1", new_line)
        new_line = re.sub(r"(依据|参考|来源|根据|出自)\s*[:：]?\s*$", "", new_line).strip()
        new_line = new_line.strip("、，,；; ")
        if new_line:
            cleaned_lines.append(new_line)
    return "\n".join(cleaned_lines).strip()


def _build_trace_step(
    *,
    events: list[dict[str, Any]],
    cited: list[dict[str, Any]],
    returned: list[dict[str, Any]],
    stripped: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if not events and not cited and not stripped:
        return None
    returned_public = [
        {"doc_title": item["doc_title"], "page_no": item["page_no"]}
        for item in returned
    ]
    cited_public = [
        {"doc_title": item["doc_title"], "page_no": item.get("page_no")}
        for item in cited
    ]
    stripped_public = [
        {"doc_title": item["doc_title"], "page_no": item.get("page_no")}
        for item in stripped
    ]
    verified_public = [
        item for item in cited_public if item not in stripped_public
    ]
    trace = {
        "step": "kb_citation_audit",
        "returned": returned_public,
        "search_count": len(events),
        "empty_count": sum(1 for event in events if event.get("status") == "empty"),
        "error_count": sum(1 for event in events if event.get("status") == "error"),
        "cited": cited_public,
        "verified": verified_public,
        "stripped": stripped_public,
        "ok": not stripped_public,
    }

    errors = [{key: event[key] for key in ("query", "error", "error_code", "retrieval_status")
               if key in event} for event in events if event.get("status") == "error"]
    if errors:
        trace["search_errors"] = errors
    return trace
