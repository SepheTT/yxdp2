from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

KB_CITATION_UNVERIFIED_WARNING = "tool_runtime_kb_citation_unverified"
KB_CITATION_UNVERIFIED_NOTICE = "⚠️ 原回答包含未核验出处，系统已移除相关引用；以下内容需人工核实。"

_CITATION_CONTEXT_RE = re.compile(r"(依据|参考|来源|根据|出自)\s*[:：]?")
_CITATION_RE = re.compile(r"《([^》]{1,80})》(?:\s*第\s*(\d+)\s*页)?")
_WHITESPACE_RE = re.compile(r"[\s\u3000]+")
_LEADING_BRACKET_RE = re.compile(r"^(?:【[^】]{1,40}】|\[[^\]]{1,40}\])\s*")
_DOCUMENT_EXTENSION_RE = re.compile(r"\.(?:pdf|md|docx?|txt)$", re.IGNORECASE)


@dataclass(frozen=True)
class AuditOutcome:
    new_text: str
    warnings: list[str]
    trace_step: dict[str, Any] | None


def audit_kb_citations(output_text: str, audit_events: list[dict[str, Any]] | None) -> AuditOutcome:
    text = str(output_text or "")
    events = [event for event in (audit_events or []) if isinstance(event, dict)]
    returned = _returned_sources(events)
    cited = _extract_citations(text)
    trace_step = _build_trace_step(events=events, cited=cited, returned=returned, stripped=[])
    if not cited:
        return AuditOutcome(new_text=text, warnings=[], trace_step=trace_step)

    stripped: list[dict[str, Any]] = []
    verified: list[dict[str, Any]] = []
    for citation in cited:
        page_no = citation.get("page_no")
        is_verified = _citation_is_verified(citation, returned)
        item = {"doc_title": citation["doc_title"], "page_no": page_no}
        if is_verified:
            verified.append(item)
        else:
            stripped.append(item)

    trace_step = _build_trace_step(events=events, cited=cited, returned=returned, stripped=stripped)
    if not stripped:
        return AuditOutcome(new_text=text, warnings=[], trace_step=trace_step)

    cleaned = _strip_unverified_citations(text, stripped)
    if KB_CITATION_UNVERIFIED_NOTICE not in cleaned:
        cleaned = f"{KB_CITATION_UNVERIFIED_NOTICE}\n\n{cleaned.lstrip()}"
    return AuditOutcome(
        new_text=cleaned,
        warnings=[KB_CITATION_UNVERIFIED_WARNING],
        trace_step=trace_step,
    )


def _normalize_title(value: Any) -> str:
    return _WHITESPACE_RE.sub(" ", str(value or "").strip())


def _canonical_title(value: Any) -> str:
    title = _normalize_title(value).rsplit("/", 1)[-1]
    title = _LEADING_BRACKET_RE.sub("", title)
    title = _DOCUMENT_EXTENSION_RE.sub("", title)
    return _normalize_title(title)


def _citation_is_verified(citation: dict[str, Any], returned: list[dict[str, Any]]) -> bool:
    title_norm = str(citation.get("doc_title_norm") or "")
    page_no = citation.get("page_no")
    if page_no is None and any(item.get("doc_title_norm") == title_norm for item in returned):
        return True
    if page_no is not None and any(
        item.get("doc_title_norm") == title_norm and item.get("page_no") == page_no
        for item in returned
    ):
        return True

    canonical = _canonical_title(title_norm)
    if not canonical:
        return False
    candidates = [item for item in returned if item.get("canonical_title") == canonical]
    unique_titles = {str(item.get("doc_title_norm") or "") for item in candidates}
    if len(unique_titles) != 1:
        return False
    if page_no is None:
        return True
    return any(item.get("page_no") == page_no for item in candidates)


def _normalize_page_no(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _returned_sources(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    returned: list[dict[str, Any]] = []
    seen: set[tuple[str, int | None]] = set()
    for event in events:
        if event.get("status") != "success":
            continue
        results = event.get("results")
        if not isinstance(results, list):
            continue
        for result in results:
            if not isinstance(result, dict):
                continue
            title = _normalize_title(result.get("doc_title"))
            page_no = _normalize_page_no(result.get("page_no"))
            key = (title, page_no)
            if not title or key in seen:
                continue
            seen.add(key)
            returned.append(
                {
                    "doc_title": title,
                    "doc_title_norm": title,
                    "canonical_title": _canonical_title(title),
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
    if not events and not cited:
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
    return {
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
