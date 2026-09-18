"""Host-owned delivery and document references, never a clinical answer classifier.

Only explicit literal-only requests opt out of Explain/Review. Title matching
resolves navigation identities; it never normalizes or manufactures evidence.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any


SOURCE_COVERAGE_POLICY = """Host source coverage is availability metadata, never medical evidence.
Distinguish (1) an explicit negative recommendation/fact in cited source text,
(2) support not obtained in the delivered reading workset, and (3) a claim that
the entire document/KB contains no such fact. Case (1) can be supported normally.
Case (2) must stay bounded to this run and cannot establish case (3). A complete
workset means every delivered unit is shown, NOT every source unit was readable
or read. Excluded or unread ranges can contain the answer. When whole-source
coverage is not proven, reject source-wide absence claims even in a partial
answer. Preserve supported facts and express the remaining gap as this run's
insufficient support. Refusing to transfer one indication/population's regimen
does not prove absence for a different indication/population throughout the KB.
For bounded_read_result, only the exact Host-issued bounded_read_result_text
is eligible. Keep it in a separate segment beside supported source facts.
Free prose, including mixed fact/absence paragraphs, cannot use that basis.
"""


def bounded_read_result_text(coverage: dict[str, Any]) -> str:
    """A scope statement, never a claim that an unread source lacks a fact."""
    sources = coverage.get("sources") or []
    count = sum(int(item.get("read_unit_count") or 0) for item in sources)
    read_documents = sum(int(item.get("read_unit_count") or 0) > 0 for item in sources)
    scope = f"本次查证已读取 {read_documents} 份资料中的 {count} 个完整资料单元。" if sources else "本次结论仅限已交付的完整资料单元。"
    return scope + "尚未回答的部分仍未核实，不能据此断言全文没有相关内容。"


def source_coverage(state: dict[str, Any]) -> dict[str, Any]:
    """Derive review/generator coverage from this run's Host-issued receipts."""
    units = state.get("read_units") or []
    sources = []
    for availability in state.get("source_availability") or []:
        doc_id = availability["doc_id"]
        read = {str(u.get("chunk_id") or u.get("source_unit_id") or u.get("candidate_id"))
                for u in units if u.get("doc_id") == doc_id}
        sources.append({**availability, "read_unit_count": len(read),
                        "unread_projected_unit_count": max(0, availability["projected_unit_count"] - len(read))})
    coverage = {"schema_version": "host-source-coverage/v1", "sources": sources,
            "availability_known": bool(sources), "whole_source_coverage_proven": False,
            "policy": SOURCE_COVERAGE_POLICY}
    coverage["bounded_read_result_text"] = bounded_read_result_text(coverage)
    return coverage


def request_scope(request: str, query: str) -> tuple[int, int]:
    """Bind a sub-question only to an exact, complete user-written clause.

    A reformulation has no authority to mint a new task. No clinical labels,
    inferred intentions or model-created task keys participate in this binding.
    """
    query = query.strip()
    matches = [m for m in re.finditer(re.escape(query), request)] if query else []
    if len(matches) == 1:
        start, end = matches[0].span()
        left = request[:start].rstrip(" \t")
        right = request[end:].lstrip(" \t")
        # Sentence/list boundaries come from the immutable user request. Do
        # not accept an arbitrary word as an independent requested task.
        if (not left or left[-1] in "\n；;。！？?!") and (
                not right or right[0] in "\n；;。！？?!" or query[-1] in "。！？?!"):
            return start, end
    return 0, len(request)


def independent_request_scope(request: str, query: str, prior_scopes: list[list[int]]) -> tuple[int, int] | None:
    scope = request_scope(request, query)
    if scope[0] == scope[1]:
        return None
    if any(scope[0] < end and start < scope[1] for start, end in prior_scopes):
        return None
    return scope


def remaining_request_parts(request: str, prior_scopes: list[list[int]]) -> list[str]:
    """Expose unused literal request clauses, not inferred tasks or answers."""
    clauses = re.findall(r"[^\n；;。！？?!]+[；;。！？?!]?", request)
    return [part for clause in clauses if (part := clause.strip()) and len(part) <= 1200
            and independent_request_scope(request, part, prior_scopes) is not None]


def _title(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold()
    text = re.sub(r"\.(pdf|docx?|md)$", "", text)
    return re.sub(r"\s+|[《》]", "", text)


def freeze_delivery_requirement(question: str, documents: list[dict[str, Any]],
                                history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    text = str(question or "")
    positive = re.sub(r"(?:不要|无需|不需要|不用)(?:解释|分析|说明)|no explanation", "", text, flags=re.I)
    literal = bool(re.search(r"(?:只要|仅需|只需|只|仅)(?:提供|返回|给出|给我|要|列出|摘录|引用|展示)*[^。！？\n]{0,12}(?:原文|摘录)|\bonly (?:quote|extract)\b", positive, re.I))
    mixed = bool(re.search(r"解释|分析|比较|说明|总结|归纳|综合|回答|结论|告诉|为什么|如何|多少|怎样|怎么|是什么|然后|同时|还要|explain|summari[sz]e|compare", positive, re.I))
    by_title: dict[str, list[str]] = {}
    for doc in documents:
        by_title.setdefault(_title(str(doc.get("document_title") or "")), []).append(str(doc["source_document_id"]))

    def matches(value: str) -> tuple[list[str], bool]:
        named = re.findall(r"《([^》]+)》", value)
        # Explicit titles identify authorized documents exactly, never by prefix.
        titles = [_title(name) for name in named]
        normalized = _title(re.sub(r"《[^》]+》", "", value))
        occurrences = [(m.start(), m.end(), title) for title in by_title if title
                       for m in re.finditer(re.escape(title), normalized)]
        maximal = [(start, end, title) for start, end, title in occurrences
                   if not any(a <= start and end <= b and (a, b) != (start, end)
                              for a, b, _ in occurrences)]
        # A named but unavailable parenthesized version is not its base edition.
        unavailable_version = any(normalized[end:].startswith("(") for _, end, _ in maximal)
        titles += [title for _, end, title in maximal if not normalized[end:].startswith("(")]
        if (not titles and not re.search(r"(?:该|这份|这个|上述|前述)(?:共识|指南|文档|资料|文章)", value)
                and re.search(r"(?:根据|依据|参照|比较|对比)\s*[^，。！？\n]*(?:共识|指南|文档|资料|文章)", value)):
            return [], True
        ids = [doc_id for title in titles for doc_id in by_title.get(title, [])]
        ambiguous = unavailable_version or any(len(by_title.get(title, [])) != 1 for title in titles)
        return list(dict.fromkeys(ids)), ambiguous

    ids, unresolved = matches(text)
    deictic = bool(re.search(r"(?:该|这份|这个|上述|前述)(?:共识|指南|文档|资料|文章)|\b(?:this|that) (?:document|guideline|consensus)\b", text, re.I))
    if not ids and not unresolved and deictic:
        for message in reversed(history or []):
            # The latest explicit title is a navigation antecedent only.
            # Never promote historical medical prose into evidence. Multiple
            # named sources remain ambiguous for a singular reference.
            if message.get("role") not in {"user", "assistant"}:
                continue
            previous, uncertain = matches(str(message.get("content") or ""))
            if previous or uncertain:
                ids, unresolved = previous, uncertain or len(previous) != 1
                break
            if message.get("role") == "user":
                # Only the immediately preceding exchange can supply an
                # antecedent. An intervening independent request invalidates
                # older titles; lexical search through the entire conversation
                # cannot establish that a topic continued.
                break
        if not ids and len(documents) == 1:
            ids = [str(documents[0]["source_document_id"])]
        unresolved = unresolved or not ids
    return {"schema_version": "composable-delivery-requirement/v1",
            "mode": "excerpt" if literal and not mixed else "explanation",
            "target_document_ids": ids, "needs_clarification": unresolved}


def publication_outcome(publication: dict[str, Any]) -> str:
    status = publication.get("status")
    if status == "clarification_required":
        return "needs_clarification"
    if status == "published":
        support = (publication.get("review") or {}).get("answer_support")
        return "answered" if support == "direct" else "partial" if support == "partial" else "excerpt_only"
    if status in {"no_qualified_excerpt", "review_failed", "budget_exhausted", "completion_budget_exhausted"}:
        return "insufficient_evidence"
    return "execution_failed"


def combined_outcome(publications: list[dict[str, Any]], requirement: str = "", failed_local_count: int = 0,
                     delivery_coverage: str = "") -> str:
    outcomes = {publication_outcome(item) for item in publications}
    if failed_local_count:
        outcomes.add("execution_failed")
    if "answered" in outcomes or "partial" in outcomes:
        return "answered" if delivery_coverage == "complete" and requirement not in {"required", "uncertain"} else "partial"
    for status in ("needs_clarification", "execution_failed", "insufficient_evidence", "excerpt_only"):
        if status in outcomes:
            return status
    return "insufficient_evidence"


def bound_delivery_verdict(rows: list[dict[str, Any]], *, publications_hash: str,
                           candidate_hash: str) -> tuple[str, str]:
    """A coverage verdict applies only to the exact committed delivery set."""
    from app.services.agent_runtime_contracts import canonical_sha256
    for row in reversed(rows):
        result = row.get("result_json") or {}
        if result.get("phase") != "completion_review":
            continue
        completion = result.get("completion_preflight") or {}
        state = result.get("_host_state") or {}
        requirement = str(completion.get("evidence_requirement") or "")
        if (row.get("status") != "succeeded" or row.get("effect_committed") is not True
                or result.get("terminal") is not True or result.get("control") != "terminate"
                or canonical_sha256(state) != result.get("_host_state_hash")
                or any(completion.get(key) != state.get(key) for key in
                       ("publications_hash", "candidate_text_hash", "evidence_requirement", "delivery_coverage"))
                or completion.get("publications_hash") != publications_hash
                or (requirement == "not_required" and completion.get("candidate_text_hash") != candidate_hash)):
            return "", ""
        return requirement, str(completion.get("delivery_coverage") or "")
    return "", ""
