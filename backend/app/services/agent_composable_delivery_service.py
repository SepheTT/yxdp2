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


def source_coverage(state: dict[str, Any], *, delivery_requirement: dict[str, Any] | None = None) -> dict[str, Any]:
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
    if (delivery_requirement or {}).get("bounded_status_policy") == "host-bounded-status/v1":
        coverage["bounded_status_policy"] = "host-bounded-status/v1"
        coverage["policy"] += "\nUnder host-bounded-status/v1, copy the exact bounded_read_result_text in its own segment with evidence_refs=[] when a requested part cannot be verified. This is Host reading status, not source evidence. Do not add an input-absence claim or professional claim to this text. Source facts still require their own nonempty source refs."
    if (delivery_requirement or {}).get("bounded_status_policy") == "host-owned-notice/v2":
        coverage["bounded_status_policy"] = "host-owned-notice/v2"
        coverage["request_scope"] = dict(delivery_requirement or {})
        coverage["policy"] = SOURCE_COVERAGE_POLICY.split("For bounded_read_result,")[0] + "\nHost freezes and appends its own scope notice. Output cited substantive answer segments; do not copy Host scope text. Independent uncited draft remarks are untrusted, retained for review of omissions/conflicts, and never directly published. They cannot supply input facts or repair cited claims. The complete original question remains the answering obligation."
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
    text = re.sub(r"\s+|[《》]", "", text)
    return re.sub(r"\.(pdf|docx?|md|txt|rtf|csv|tsv|xlsx?|html?)$", "", text)


def _title_subject(value: str) -> str:
    # Category prefixes are navigation decoration, not evidence identity.
    return re.split(r"[-—–_:：]", value, maxsplit=1)[-1]


def _output_mode(question: str) -> str:
    """Current user operations only; source restrictions never request extraction.

    Source titles and quoted data are excluded. A positive interpretation task
    wins over a quote task in a mixed request; negated operations do not opt in.
    This is a narrow routing rule, not a classifier of answer completeness.
    """
    instructions = re.sub(r"《[^》]*》|[“\"][^”\"]*[”\"]|```[\s\S]*?```", "", question)
    operations = r"概括|总结|归纳|解释|分析|比较|说明|综合|回答|摘录|引用|展示|提供|返回|给出|列出"
    instructions = re.sub(
        r"(?:不要|无需|不需要|不用|禁止|不必)(?:再|进行)?(?:" + operations + r")(?:原文|内容|解释)?",
        "", instructions)
    instructions = re.sub(r"\b(?:do not|don't|no)\s+(?:explain|summari[sz]e|quote|extract)\b", "", instructions, flags=re.I)
    interpret = re.search(r"概括|总结|归纳|解释|分析|比较|说明|综合|回答|结论|为什么|如何|多少|哪些|怎样|怎么|是什么|\b(?:explain|summari[sz]e|compare)\b", instructions, re.I)
    quote = re.search(r"逐字(?:引用|摘录)|(?:只要|仅需|只需|只|仅)(?:提供|返回|给出|给我|列出|摘录|引用|展示)(?:完整|相关)?原文|(?:只要|仅需|只需)(?:原文|摘录)|\bonly (?:quote|extract)\b", instructions, re.I)
    return "excerpt" if quote and not interpret else "explanation"


def freeze_delivery_requirement(question: str, documents: list[dict[str, Any]],
                                history: list[dict[str, Any]] | None = None, *,
                                selected_document_ids: list[str] | None = None,
                                selected_source_classes: bool = False) -> dict[str, Any]:
    text = str(question or "")
    output_mode = _output_mode(text)
    # Qualification comes from the caller's explicit, already authorized scope.
    # None keeps ordinary A title resolution; an explicit empty scope stays empty.
    selected = set(selected_document_ids or [])
    if selected_document_ids is not None:
        documents = [doc for doc in documents if str(doc["source_document_id"]) in selected]
    content_sha = {str(doc["source_document_id"]): str(doc.get("source_file_sha256") or "") for doc in documents}

    def same_content(values: list[str]) -> list[str]:
        # Byte-identical uploads of one file (personal copy + system KB copy)
        # are one named source for navigation; each keeps its own identity.
        shas = {content_sha.get(doc_id, "") for doc_id in values}
        return values[:1] if len(values) > 1 and len(shas) == 1 and "" not in shas else values

    by_title: dict[str, list[str]] = {}
    for doc in documents:
        by_title.setdefault(_title(str(doc.get("document_title") or "")), []).append(str(doc["source_document_id"]))

    aliases: dict[str, list[str]] = {}
    for doc in documents:
        doc_id = str(doc["source_document_id"])
        filename = unicodedata.normalize("NFKC", str(doc.get("document_title") or ""))
        # Strip one upload counter only, never years or arbitrary parentheses.
        # This is name compatibility, not proof of provenance or equivalent content.
        match = re.fullmatch(r"(.+?)\s*\([1-9][0-9]{0,2}\)\.(?:pdf|docx?|md)", filename, re.I)
        if doc_id in selected and match:
            base = _title(match.group(1))
            if not re.search(r"(?:卷|册|版|vol(?:ume)?|version)\s*$", base, re.I):
                aliases.setdefault(base, []).append(doc_id)

    def selected_reference(value: str) -> bool:
        # An explicit set reference, not a singular antecedent or a title alias.
        nouns = r"(?:资料|文档|文件|共识|指南|文章)" if selected_source_classes else r"(?:资料|文档|文件)"
        modifier = r"(?:的)?(?:([一二两三四五六七八九十0-9]+)(?:份|篇|个|部))?" if selected_source_classes else ""
        return bool(re.search(r"(?:所选|已选|已选择的|选中的)" + modifier + nouns, value))

    ambiguous_ids: set[str] = set()

    def named_documents(title: str) -> list[str]:
        # The caller supplies only currently readable, version-resolved documents.
        # Preserve selected upload-copy aliases; never infer a requested version.
        if not title:
            return []
        # A selected upload copy shares the exact identity tier: its content may
        # differ from the original, so naming the shared title stays ambiguous.
        exact = by_title.get(title, []) + (aliases.get(title, []) if selected_document_ids is not None else [])
        if exact:
            return list(dict.fromkeys(exact))
        subject = _title_subject(title)
        # Strip category decoration only. A substring could silently choose a
        # year, edition, population or volume that the user never requested.
        return list(dict.fromkeys(doc_id for name, doc_ids in by_title.items()
                                  if subject and _title_subject(name) == subject for doc_id in doc_ids))

    def matches(value: str) -> tuple[list[str], bool]:
        named_choices = [named_documents(_title(name)) for name in re.findall(r"《([^》]+)》", value)]
        # Only a quoted title or a library title names a document; a source
        # verb before a generic noun is generic scope, never an unresolved name.
        # Strip definite scope operands so they are not read as unquoted
        # library titles. Quoted titles, selected sets and history references
        # use the original text.
        name_probe = re.sub(
            r"((?:根据|依据|参照|比较|对比)\s*)"
            r"(?:全部|所有)?(?:知识库(?:中|内|里)?的?|已授权的?|所选的?|已选的?|已选择的|选中的)?"
            r"(?:全部|所有)?资料"
            r"(?=$|[\s，。！？：:；;]|回答|中|里|的|及|和|与)",
            r"\1", re.sub(r"《[^》]+》", "", value))
        normalized = _title(name_probe)
        occurrences = [(m.start(), m.end(), title) for title in by_title if title
                       for m in re.finditer(re.escape(title), normalized)]
        maximal = [(start, end, title) for start, end, title in occurrences
                   if not any(a <= start and end <= b and (a, b) != (start, end)
                              for a, b, _ in occurrences)]
        # A named but unavailable parenthesized version is not its base edition.
        unavailable_version = any(normalized[end:].startswith("(") for _, end, _ in maximal)
        unquoted = [title for _, end, title in maximal if not normalized[end:].startswith("(")]
        # Unquoted mentions keep A's longest independent-occurrence rule.
        # Each complete quoted title resolves by exact, selected alias, then subject.
        choices = [same_content(values) for values in named_choices + [by_title[title] for title in unquoted]]
        ambiguous_ids.update(doc_id for values in choices if len(values) > 1 for doc_id in values)
        ids = [values[0] for values in choices if len(values) == 1]
        ambiguous = unavailable_version or any(len(values) != 1 for values in choices)
        return list(dict.fromkeys(ids)), ambiguous

    ids, unresolved = matches(text)
    selected_scope_used = selected_reference(text)
    if selected_scope_used:
        # Explicit names still have to resolve. A selected set never rescues an
        # unavailable named version or a conflicting second named document.
        ids = list(dict.fromkeys(ids + [str(d["source_document_id"]) for d in documents
                                        if str(d["source_document_id"]) in selected]))
        unresolved = unresolved or not selected or not ids
        if selected_source_classes:
            counts = re.findall(r"(?:所选|已选|已选择的|选中的)(?:的)?([一二两三四五六七八九十0-9]+)(?:份|篇|个|部)(?:资料|文档|文件|共识|指南|文章)", text)
            chinese = dict(zip("一二三四五六七八九十", range(1, 11)), 两=2)
            for count in counts:
                expected = int(count) if count.isascii() and count.isdigit() else chinese.get(count)
                unresolved = unresolved or expected != len({d["source_document_id"] for d in documents if d["source_document_id"] in selected})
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
            **({"title_resolution_policy": "selected-upload-copy-title/v1"}
               if selected_document_ids is not None else {}),
            **({"selected_scope_resolution_policy": "explicit-selected-document-set/v3" if selected_source_classes else "explicit-selected-document-set/v1"} if selected_scope_used else {}),
            "output_operation_policy": "explicit-output-operation/v2",
            "bounded_status_policy": "host-owned-notice/v2",
            "mode": output_mode,
            "target_document_ids": ids, "needs_clarification": unresolved,
            **({"title_candidates": [
                {"document_id": str(doc["source_document_id"]),
                 "document_title": str(doc.get("document_title") or "")}
                for doc in documents if str(doc["source_document_id"]) in ambiguous_ids
            ]} if ambiguous_ids else {})}


def publication_outcome(publication: dict[str, Any]) -> str:
    status = publication.get("status")
    if status == "clarification_required":
        return "needs_clarification"
    if status == "published":
        support = (publication.get("review") or {}).get("answer_support")
        return "answered" if support == "direct" else "partial" if support == "partial" else "insufficient_evidence" if (publication.get("host_status_binding") or publication.get("host_notice")) else "excerpt_only"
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


def clarification_text(base: str, requirement: dict[str, Any] | None, *, render_title=str) -> str:
    """Same-title candidates and the existing way to choose one (resend with it selected)."""
    candidates = (requirement or {}).get("title_candidates") or []
    if not candidates:
        return base
    return (base + "\n匹配到多份资料：\n"
            + "\n".join(f"- {render_title(item['document_title'])}（文档 ID：{item['document_id']}）" for item in candidates)
            + "\n请在输入框左侧“＋ → 引用资料库文件”中，为上面同名的资料选定要依据的那一份"
            + "（问题还需要的其他资料也一并选上），再重新发送完整问题。")
