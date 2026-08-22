"""Single terminal Default-Agent tool for evidence-constrained KB answers."""
from __future__ import annotations

import re
import time
from typing import Any, Callable

from app.core.database import fetch_all
from app.services.document_dual_layer_rag_service import (
    DocumentRagGenerationError,
    _json_answerability_retry_call,
    assess_answerability,
    retrieve_dual_layer_candidates,
)
from app.services.document_rag_question_plan_service import build_question_plan
from app.services.document_retrieval_gateway import AuthorizationContext
from app.retrieval.pg_fts import lexical_terms
from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult


ANSWER_FROM_KB_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "answer_from_kb",
        "description": (
            "使用本轮已授权知识库完成一次问题规划、检索、证据判定与回答。"
            "问题由宿主冻结，工具不接受模型改写的查询；本工具是知识问答的唯一终结动作。"
        ),
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
}

_GROUP_LIMIT = 8
_ATOM_LIMIT = 24
_GROUP_COLLECTION_LIMIT = 32
_ATOM_COLLECTION_LIMIT = 96
_UNIT_RETRIEVAL_LIMIT = 8
_RETRIEVAL_BUDGET_SECONDS = 30.0
_VISIBLE_CITATION_PATTERNS = (
    re.compile(r"《[^》\n]{1,120}》(?:\s*第\s*\d+\s*页)?"),
    re.compile(r"(?<![\w\d])第\s*\d+\s*页"),
    re.compile(r"(?:\[\s*\d+(?:\s*[-,，]\s*\d+)*\s*\]|【\s*\d+(?:\s*[-,，]\s*\d+)*\s*】)"),
    re.compile(r"(?:参考文献|文献)\s*\d+", re.IGNORECASE),
    re.compile(r"https?://\S+", re.IGNORECASE),
    re.compile(r"\bdoi\s*:\s*10\.\d{4,9}/\S+", re.IGNORECASE),
)


def redact_answer_from_kb_trace_payload(payload: dict[str, Any]) -> dict[str, Any]:
    redacted = dict(payload or {})
    redacted.pop("adopted_sources", None)
    if isinstance(redacted.get("output"), str):
        redacted["output"] = {"chars": len(redacted["output"])}
    trace = redacted.get("trace_step")
    if isinstance(trace, dict) and isinstance(trace.get("question_plan"), dict):
        plan = dict(trace["question_plan"])
        plan["units"] = [
            {
                "unit_id": str(item.get("unit_id") or ""),
                "status": str(item.get("status") or ""),
            }
            for item in plan.get("units") or []
            if isinstance(item, dict)
        ]
        trace = dict(trace)
        trace["question_plan"] = plan
        redacted["trace_step"] = trace
    return redacted


def _readable_documents(
    conn: Any,
    scope: dict[str, list[str]],
) -> list[dict[str, str]]:
    doc_ids = list(dict.fromkeys([
        *(scope.get("ordinary_kb_doc_ids") or []),
        *(scope.get("distilled_kb_doc_ids") or []),
    ]))
    if not doc_ids:
        return []
    return [
        {
            "doc_id": str(row.get("doc_id") or ""),
            "doc_title": str(row.get("doc_title") or ""),
        }
        for row in fetch_all(
            conn,
            "SELECT doc_id,doc_title FROM kb_documents WHERE doc_id = ANY(%s)",
            (doc_ids,),
        )
    ]


def _group_key(candidate: dict[str, Any], position: int) -> str:
    return str(candidate.get("retrieval_group_id") or candidate.get("candidate_id") or f"candidate:{position}")


_TABLE_NOTE_BOUNDARY_RE = re.compile(
    r"(?:^|[\n；;。])\s*(?:表注|备注|注)\s*[:：]"
)


def _candidate_rank_text(candidate: dict[str, Any]) -> str:
    """Return the fact-bearing portion of one retrieval-group atom.

    Footnotes remain visible/citable evidence, but they are not row identity:
    a note mentioning object A must not turn every sibling row into an A row.
    Legacy projections may append notes to a row/paragraph instead of emitting
    a dedicated atom, so the same role boundary is recovered from note markers.
    """

    membership_role = str(candidate.get("membership_role") or "").strip()
    structural_kind = str((candidate.get("structural_ref") or {}).get("unit_kind") or "").strip()
    source_type = str(candidate.get("source_type") or "").strip()
    if membership_role == "footnote" or structural_kind == "table_footnote" or source_type == "table_footnote":
        return ""
    text = str(candidate.get("text") or "")
    boundary = _TABLE_NOTE_BOUNDARY_RE.search(text)
    if boundary:
        text = text[:boundary.start()]
    # Canonical search text may append a note without a preceding sentence
    # boundary.  Limit this permissive split to table-row atoms.
    if membership_role == "row" or structural_kind == "table_row" or source_type == "table_row":
        text = re.split(r"\s*(?:表注|备注|注)\s*[:：]", text, maxsplit=1)[0]
    return text


def _unit_group_score(
    group: list[dict[str, Any]],
    unit: dict[str, Any],
    *,
    page_text: dict[tuple[str, Any], str] | None = None,
) -> tuple[int, int, int, int, int, int, int, int, float]:
    core_text = " ".join(_candidate_rank_text(candidate) for candidate in group).casefold()

    def contains(values: list[Any]) -> int:
        return sum(
            1 for value in values
            if str(value or "").strip().casefold() in core_text
        )

    qualifier_hits = contains(list(unit.get("context_qualifiers") or []))
    dimension_hits = contains(list(unit.get("requested_dimensions") or []))
    retrieval_term_hits = contains(list(unit.get("retrieval_terms") or []))
    direct_target_hits = contains(list(unit.get("fact_targets") or []))
    inherited_target_hits = 0
    if not direct_target_hits and page_text is not None:
        inherited_target_hits = max(
            (
                sum(
                    1 for value in unit.get("fact_targets") or []
                    if str(value or "").strip().casefold() in page_text.get(
                        (str(candidate.get("doc_id") or ""), candidate.get("page_no")),
                        "",
                    )
                )
                for candidate in group
            ),
            default=0,
        )
    answer_form_hits = 0
    if str(unit.get("answer_form") or "") == "enumerate":
        answer_form_hits = min(
            4,
            sum(core_text.count(marker) for marker in ("包括", "如下", "分为", "；", ";")),
        )
    unit_id = str(unit.get("unit_id") or "")
    constraint_match = any(
        isinstance(match, dict) and str(match.get("unit_id") or "") == unit_id
        for candidate in group
        if _candidate_rank_text(candidate)
        for match in candidate.get("constraint_matches") or []
    )
    constraint_conflict = any(
        isinstance(conflict, dict) and str(conflict.get("unit_id") or "") == unit_id
        for candidate in group
        if _candidate_rank_text(candidate)
        for conflict in candidate.get("constraint_conflicts") or []
    )
    rerank_score = max(
        (float(candidate.get("_rerank_score") or 0.0) for candidate in group),
        default=0.0,
    )
    return (
        int(constraint_match),
        qualifier_hits,
        direct_target_hits,
        inherited_target_hits,
        dimension_hits,
        answer_form_hits,
        retrieval_term_hits,
        -int(constraint_conflict),
        rerank_score,
    )


def _merge_complete_groups(
    candidate_sets: list[list[dict[str, Any]]],
    *,
    diagnostics: list[dict[str, Any]] | None = None,
    group_limit: int = _GROUP_LIMIT,
    atom_limit: int = _ATOM_LIMIT,
) -> list[dict[str, Any]]:
    """Round-robin whole groups; oversize groups become explicit diagnostics."""
    grouped_sets: list[list[list[dict[str, Any]]]] = []
    for candidates in candidate_sets:
        groups: list[list[dict[str, Any]]] = []
        indexes: dict[str, int] = {}
        for position, candidate in enumerate(candidates):
            key = _group_key(candidate, position)
            if key not in indexes:
                indexes[key] = len(groups)
                groups.append([])
            groups[indexes[key]].append(candidate)
        grouped_sets.append(groups)

    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    while len({_group_key(item, index) for index, item in enumerate(output)}) < group_limit:
        progressed = False
        for groups in grouped_sets:
            if not groups:
                continue
            group = groups.pop(0)
            new_items = [
                item for item in group
                if str(item.get("candidate_id") or item.get("chunk_id") or "") not in seen
            ]
            if not new_items:
                continue
            if len(new_items) > atom_limit or len(output) + len(new_items) > atom_limit:
                if diagnostics is not None:
                    diagnostics.append({
                        "code": "group_oversize",
                        "retrieval_group_id": _group_key(new_items[0], 0),
                        "atom_count": len(new_items),
                    })
                continue
            for item in new_items:
                seen.add(str(item.get("candidate_id") or item.get("chunk_id") or ""))
            output.extend(new_items)
            progressed = True
            if len({_group_key(item, index) for index, item in enumerate(output)}) >= group_limit:
                break
        if not progressed:
            break
    return output


def _rank_question_plan_groups(
    candidates: list[dict[str, Any]],
    *,
    question_plan: dict[str, Any],
) -> list[dict[str, Any]]:
    """Rank complete groups by host-planned facets before the model bound.

    A paragraph may omit its subject because a preceding heading supplies it.
    Subject coverage therefore propagates only within the same authoritative
    document page.  Context qualifiers do not propagate: doing so would make
    an unrelated table on the same page look population-specific.
    """

    groups: list[list[dict[str, Any]]] = []
    indexes: dict[str, int] = {}
    for position, candidate in enumerate(candidates):
        key = _group_key(candidate, position)
        if key not in indexes:
            indexes[key] = len(groups)
            groups.append([])
        groups[indexes[key]].append(candidate)

    page_text: dict[tuple[str, Any], str] = {}
    for group in groups:
        for candidate in group:
            page_key = (str(candidate.get("doc_id") or ""), candidate.get("page_no"))
            page_text[page_key] = " ".join((
                page_text.get(page_key, ""),
                str(candidate.get("doc_title") or ""),
                str(candidate.get("text") or ""),
            )).casefold()

    def score(group: list[dict[str, Any]]) -> tuple[int, int, int, int, int, int, int, int, float]:
        totals = [0, 0, 0, 0, 0, 0, 0, 0, 0.0]
        for unit in question_plan.get("units") or []:
            if not isinstance(unit, dict):
                continue
            unit_score = _unit_group_score(group, unit, page_text=page_text)
            totals = [left + right for left, right in zip(totals, unit_score)]
        return tuple(totals)  # type: ignore[return-value]

    ordered = sorted(
        enumerate(groups),
        key=lambda item: (*score(item[1]), -item[0]),
        reverse=True,
    )
    return [candidate for _index, group in ordered for candidate in group]


def _limit_complete_groups(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return _merge_complete_groups(
        [candidates],
        group_limit=_GROUP_LIMIT,
        atom_limit=_ATOM_LIMIT,
    )


def _limit_question_plan_groups(
    candidates: list[dict[str, Any]],
    *,
    question_plan: dict[str, Any],
) -> list[dict[str, Any]]:
    """Reserve one whole ranked group for every unit × required-source lane.

    Global relevance ranking alone can fill the bounded model window with one
    document or with one unit's evidence.  Required sources are therefore
    coverage constraints, not score features.  Each lane selects the group's
    relevance against that unit (not the global aggregate), then remaining
    capacity is filled in the existing global order.
    """

    groups: list[list[dict[str, Any]]] = []
    indexes: dict[str, int] = {}
    for position, candidate in enumerate(candidates):
        key = _group_key(candidate, position)
        if key not in indexes:
            indexes[key] = len(groups)
            groups.append([])
        groups[indexes[key]].append(candidate)

    selected_indexes: list[int] = []
    selected_atoms = 0

    def add_group(index: int) -> bool:
        nonlocal selected_atoms
        if index in selected_indexes:
            return True
        group = groups[index]
        if len(selected_indexes) >= _GROUP_LIMIT or selected_atoms + len(group) > _ATOM_LIMIT:
            return False
        selected_indexes.append(index)
        selected_atoms += len(group)
        return True

    for unit in question_plan.get("units") or []:
        if not isinstance(unit, dict):
            continue
        required_doc_ids = list(dict.fromkeys(
            str(source.get("doc_id") or "")
            for source in unit.get("source_constraints") or []
            if isinstance(source, dict) and str(source.get("doc_id") or "")
        ))
        for doc_id in required_doc_ids:
            eligible = [
                (index, group)
                for index, group in enumerate(groups)
                if any(str(candidate.get("doc_id") or "") == doc_id for candidate in group)
            ]
            if not eligible:
                continue
            best_index, _best_group = max(
                eligible,
                key=lambda item: (*_unit_group_score(item[1], unit), -item[0]),
            )
            add_group(best_index)
            if unit.get("relation_frames"):
                for target in unit.get("fact_targets") or []:
                    target_key = str(target or "").strip().casefold()
                    target_eligible = [
                        (index, group)
                        for index, group in eligible
                        if target_key and target_key in " ".join(
                            _candidate_rank_text(candidate) for candidate in group
                        ).casefold()
                    ]
                    if not target_eligible:
                        continue
                    def membership_score(group: list[dict[str, Any]]) -> int:
                        text = " ".join(
                            _candidate_rank_text(candidate) for candidate in group
                        ).casefold()
                        return int(bool(re.search(
                            rf"{re.escape(target_key)}[a-z0-9]{{0,2}}.{{0,16}}"
                            r"(?:包括|包含|属于|分为|之一)",
                            text,
                        )))

                    participant_index, _participant_group = max(
                        target_eligible,
                        key=lambda item: (
                            membership_score(item[1]),
                            *_unit_group_score(item[1], unit),
                            -item[0],
                        ),
                    )
                    add_group(participant_index)

    for index in range(len(groups)):
        if len(selected_indexes) >= _GROUP_LIMIT:
            break
        add_group(index)
    return [candidate for index in selected_indexes for candidate in groups[index]]


def _range_contains(expression: str, value: float) -> bool:
    normalized = re.sub(r"\s+", "", expression).replace("～", "~").replace("至", "~")
    range_match = re.fullmatch(r"([<>≤≥]?)(\d+(?:\.\d+)?)[~-](\d+(?:\.\d+)?)", normalized)
    if range_match:
        marker, lower_raw, upper_raw = range_match.groups()
        lower, upper = float(lower_raw), float(upper_raw)
        return (value > lower if marker == ">" else value >= lower) and value <= upper
    bound_match = re.fullmatch(r"([<>≤≥]?)(\d+(?:\.\d+)?)", normalized)
    if not bound_match:
        return True
    marker, bound_raw = bound_match.groups()
    bound = float(bound_raw)
    return {
        "<": value < bound,
        "≤": value <= bound,
        ">": value > bound,
        "≥": value >= bound,
        "": value == bound,
    }[marker]


def _annotate_hard_constraint_conflicts(
    candidates: list[dict[str, Any]],
    *,
    question_plan: dict[str, Any],
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for candidate in candidates:
        item = dict(candidate)
        text = str(item.get("text") or "")
        conflicts: list[dict[str, Any]] = []
        matches: list[dict[str, Any]] = []
        for unit in question_plan.get("units") or []:
            if not isinstance(unit, dict):
                continue
            for constraint in unit.get("hard_constraints") or []:
                if not isinstance(constraint, dict):
                    continue
                token = str(constraint.get("unit_token") or "").strip()
                try:
                    value = float(constraint.get("value"))
                except (TypeError, ValueError):
                    continue
                if not token:
                    continue
                pattern = re.compile(
                    rf"([<>≤≥]?\s*\d+(?:\.\d+)?(?:\s*[~～至-]\s*\d+(?:\.\d+)?)?)\s*{re.escape(token)}",
                    re.IGNORECASE,
                )
                ranges = [match.group(1) for match in pattern.finditer(text)]
                if not ranges:
                    continue
                result = {
                        "unit_id": str(unit.get("unit_id") or ""),
                        "constraint_span": str(constraint.get("question_span") or ""),
                }
                if any(_range_contains(expression, value) for expression in ranges):
                    matches.append({**result, "reason_code": "hard_constraint_match"})
                else:
                    conflicts.append({**result, "reason_code": "hard_constraint_violation"})
        if conflicts:
            item["constraint_conflicts"] = conflicts
        if matches:
            item["constraint_matches"] = matches
        output.append(item)
    return output


def _prioritize_constraint_groups(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Move matching applicability groups ahead without splitting a group."""

    groups: list[list[dict[str, Any]]] = []
    indexes: dict[str, int] = {}
    for position, candidate in enumerate(candidates):
        key = _group_key(candidate, position)
        if key not in indexes:
            indexes[key] = len(groups)
            groups.append([])
        groups[indexes[key]].append(candidate)

    def priority(group: list[dict[str, Any]]) -> int:
        if any(item.get("constraint_matches") for item in group):
            return 0
        if all(item.get("constraint_conflicts") for item in group):
            return 2
        return 1

    ordered = sorted(enumerate(groups), key=lambda item: (priority(item[1]), item[0]))
    return [candidate for _index, group in ordered for candidate in group]


def _lexical_order_rerank(
    query: str,
    candidates: list[dict[str, Any]],
    *,
    top_k: int,
    text_key: str = "_rerank_text",
    score_key: str = "_rerank_score",
    **_kwargs: Any,
) -> list[dict[str, Any]]:
    terms = lexical_terms(query, limit=16)
    ranked: list[tuple[float, int, dict[str, Any]]] = []
    for index, candidate in enumerate(candidates):
        item = dict(candidate)
        text = str(item.get(text_key) or item.get("text") or "").lower()
        score = float(sum(max(1, len(term)) ** 2 for term in terms if term.lower() in text))
        item[score_key] = score
        ranked.append((score, -index, item))
    ranked.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return [item for _score, _index, item in ranked[: max(1, int(top_k))]]


def _unit_query(unit: dict[str, Any]) -> str:
    atomic_values = [
        *(str(value) for value in unit.get("fact_targets") or []),
        *(str(value) for value in unit.get("context_qualifiers") or []),
        *(str(value) for value in unit.get("requested_dimensions") or []),
        *(
            str(item.get("unit_token") or "")
            for item in unit.get("hard_constraints") or []
            if isinstance(item, dict)
        ),
    ]
    values = [value for value in atomic_values if value.strip()]
    if not values and str(unit.get("retrieval_query") or "").strip():
        values = [str(unit.get("retrieval_query") or "")]
    if not values:
        values = [str(unit.get("question_span") or "")]
    return " ".join(dict.fromkeys(value.strip() for value in values if value.strip()))


def _unit_queries(unit: dict[str, Any]) -> list[str]:
    targets = [str(value).strip() for value in unit.get("fact_targets") or [] if str(value).strip()]
    qualifiers = [
        str(value).strip() for value in unit.get("context_qualifiers") or []
        if str(value).strip()
    ]
    dimensions = [
        str(value).strip() for value in unit.get("requested_dimensions") or []
        if str(value).strip()
    ]
    constraint_tokens = [
        str(item.get("unit_token") or "").strip()
        for item in unit.get("hard_constraints") or []
        if isinstance(item, dict) and str(item.get("unit_token") or "").strip()
    ]
    retrieval_terms = [
        str(value).strip() for value in unit.get("retrieval_terms") or []
        if str(value).strip()
    ]
    retrieval_query = str(unit.get("retrieval_query") or "").strip()
    variants: list[list[str]] = []
    if qualifiers:
        variants.append([*qualifiers, *constraint_tokens])
        variants.append([*targets, *qualifiers, *constraint_tokens])
    if dimensions:
        variants.append([*targets, *dimensions, *constraint_tokens])
    if unit.get("relation_frames"):
        # Relation rows may name a concrete instance while another chunk in
        # the same source proves its planned class membership.
        variants.extend([[target, "包括"] for target in targets])
    output: list[str] = [retrieval_query] if retrieval_query else []
    variants.append([*targets, *qualifiers, *dimensions, *constraint_tokens])
    queries = [
        " ".join(dict.fromkeys(value for value in values if value))
        for values in variants
    ]
    output = list(dict.fromkeys([*output, *(query for query in queries if query)]))
    return output or [_unit_query(unit)]


def _scope_for_doc(
    scope: dict[str, list[str]],
    doc_id: str,
) -> dict[str, list[str]]:
    return {
        "ordinary_kb_doc_ids": [doc_id]
        if doc_id in (scope.get("ordinary_kb_doc_ids") or []) else [],
        "distilled_kb_doc_ids": [doc_id]
        if doc_id in (scope.get("distilled_kb_doc_ids") or []) else [],
        "document_source_run_ids": list(scope.get("document_source_run_ids") or []),
    }


def _retrieve_unit_candidates(
    conn: Any,
    *,
    question: str,
    question_plan: dict[str, Any],
    scope: dict[str, list[str]],
    authorization_context: AuthorizationContext,
    deadline_monotonic: float,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    initial, initial_meta = retrieve_dual_layer_candidates(
        conn,
        query=question,
        scope=scope,
        top_k=_GROUP_LIMIT,
        authorization_context=authorization_context,
        deadline_monotonic=deadline_monotonic,
        require_preloaded_reranker=True,
        candidate_pool_limit=36,
    )
    candidate_sets: list[list[dict[str, Any]]] = [initial]
    coverage_errors: list[dict[str, str]] = []
    query_audit: list[dict[str, Any]] = []
    for unit in question_plan.get("units") or []:
        if not isinstance(unit, dict):
            continue
        unit_id = str(unit.get("unit_id") or "")
        queries = _unit_queries(unit)
        sources = [
            str(item.get("doc_id") or "")
            for item in unit.get("source_constraints") or []
            if isinstance(item, dict) and str(item.get("doc_id") or "")
        ]
        scoped_targets = sources or [""]
        for doc_id in scoped_targets:
            for query_index, query in enumerate(queries, start=1):
                if time.monotonic() >= deadline_monotonic:
                    coverage_errors.append({"unit_id": unit_id, "code": "deadline_exhausted"})
                    break
                try:
                    target_scope = _scope_for_doc(scope, doc_id) if doc_id else scope
                    candidates, meta = retrieve_dual_layer_candidates(
                        conn,
                        query=query,
                        scope=target_scope,
                        top_k=_UNIT_RETRIEVAL_LIMIT,
                        rerank_fn=_lexical_order_rerank,
                        authorization_context=authorization_context,
                        deadline_monotonic=deadline_monotonic,
                        semantic_enabled=False,
                        candidate_pool_limit=24,
                    )
                    candidate_sets.append(candidates)
                    query_audit.append({
                        "unit_id": unit_id,
                        "query_index": query_index,
                        "doc_id": doc_id,
                        "candidate_count": len(candidates),
                        "retrieval_status": str(meta.get("retrieval_status") or "complete"),
                    })
                except Exception as exc:  # noqa: BLE001 - initial retrieval remains usable
                    coverage_errors.append({"unit_id": unit_id, "code": type(exc).__name__})
    group_diagnostics: list[dict[str, Any]] = []
    merged = _merge_complete_groups(
        candidate_sets,
        diagnostics=group_diagnostics,
        group_limit=_GROUP_COLLECTION_LIMIT,
        atom_limit=_ATOM_COLLECTION_LIMIT,
    )
    annotated = _annotate_hard_constraint_conflicts(merged, question_plan=question_plan)
    ranked = _rank_question_plan_groups(annotated, question_plan=question_plan)
    bounded = _limit_question_plan_groups(ranked, question_plan=question_plan)
    return _prioritize_constraint_groups(bounded), {
        **initial_meta,
        "coverage_error_codes": coverage_errors,
        "coverage_query_audit": query_audit,
        "group_diagnostics": group_diagnostics,
        "coverage_candidate_count": len(merged),
    }


def _strip_model_citations(text: Any) -> tuple[str, int]:
    output = str(text or "").strip()
    removed = 0
    for pattern in _VISIBLE_CITATION_PATTERNS:
        output, count = pattern.subn("", output)
        removed += count
    output = re.sub(r"[ \t]{2,}", " ", output)
    output = re.sub(r"\n{3,}", "\n\n", output).strip(" \n；;,，")
    return output, removed


def _host_output(
    answerability: str,
    answer_text: str,
    adopted: list[dict[str, Any]],
    *,
    unanswered_spans: list[str] | None = None,
) -> str:
    if answerability == "none":
        return "当前已授权知识库中没有足够证据回答这个问题。"
    if answerability == "source_blocked":
        return "用户指定的来源中没有找到足够依据，暂不能据此回答。"
    if answerability == "constraint_blocked":
        return "现有依据不适用于问题中给出的具体条件，暂不能据此作答。"
    if answerability == "generation_error":
        return "知识答案生成失败，请重试。"
    if answerability == "needs_clarification":
        return answer_text or "现有问题信息不足，请补充需要核对的具体对象或条件。"
    if answerability == "conflict":
        prefix = answer_text or "检索到的资料存在冲突，无法给出唯一结论。"
    elif answerability == "partial":
        prefix = answer_text or "现有资料只能回答部分问题。"
        missing = [span.strip() for span in unanswered_spans or [] if span.strip()]
        if missing:
            prefix += "\n\n尚未获得充分依据的部分：\n" + "\n".join(
                f"- {span}" for span in dict.fromkeys(missing)
            )
    else:
        prefix = answer_text
    source_lines: list[str] = []
    seen: set[tuple[str, Any]] = set()
    for item in adopted:
        key = (str(item.get("doc_title") or ""), item.get("page_no"))
        if key in seen:
            continue
        seen.add(key)
        locator = f"（第 {key[1]} 页）" if key[1] is not None else ""
        source_lines.append(f"- {key[0]}{locator}")
    return f"{prefix}\n\n依据来源：\n" + "\n".join(source_lines) if source_lines else prefix


def _generation_error_result(*, question_plan: dict[str, Any], reason_code: str) -> ToolDispatchResult:
    unit_outcomes = [
        {
            "unit_id": str(item.get("unit_id") or ""),
            "question_span": str(item.get("question_span") or ""),
            "status": "generation_error",
            "claim_ids": [],
            "dimension_outcomes": [],
            "reason_codes": [reason_code],
        }
        for item in question_plan.get("units") or []
        if isinstance(item, dict)
    ]
    return ToolDispatchResult({
        "ok": True,
        "contract_version": "default_agent_kb_decision_v2",
        "status": "success",
        "decision_status": "error",
        "answerability": "generation_error",
        "output": _host_output("generation_error", "", []),
        "error": "",
        "terminal": True,
        "control": "terminate",
        "terminal_reason": "default_agent_kb_v2",
        "trace_step": {
            "step": "default_agent_kb_grounding_v2_finalize",
            "contract_version": "default_agent_kb_decision_v2",
            "decision_status": "error",
            "answerability": "generation_error",
            "reason_code": reason_code,
            "question_plan": {
                "plan_status": question_plan.get("plan_status"),
                "units": unit_outcomes,
            },
            "unit_outcomes": unit_outcomes,
            "removed_citation_count": 0,
        },
        "resolved_claims": [],
        "adopted_sources": [],
        "adopted_source_refs": [],
        "evidence_refs": [],
    })


def build_answer_from_kb_runtime_tool(
    conn: Any,
    *,
    user_id: str,
    question: str,
    dual_layer_scope: dict[str, list[str]],
    receipt_minter: Callable[[dict[str, Any]], str | None],
    invocation_ordinal: int = 1,
) -> ToolBuilder | None:
    if not any(dual_layer_scope.get(key) for key in (
        "ordinary_kb_doc_ids", "distilled_kb_doc_ids", "document_source_run_ids"
    )):
        return None

    def _dispatch(_args: dict[str, Any], dispatch_ctx: Any) -> ToolDispatchResult:
        if int(invocation_ordinal) > 1:
            return ToolDispatchResult({"ok": False, "error": "answer_from_kb_already_invoked"})
        frozen_question = str(question or "").strip()
        if not frozen_question:
            return ToolDispatchResult({"ok": False, "error": "answer_from_kb_question_missing"})
        registry = getattr(dispatch_ctx, "knowledge_receipt_registry", None)
        authorization_context = AuthorizationContext(
            kind="user_chat", actor_user_id=str(user_id or "").strip()
        )
        try:
            question_plan, planner_meta = build_question_plan(
                question=frozen_question,
                readable_documents=_readable_documents(conn, dual_layer_scope),
            )
        except Exception as exc:  # noqa: BLE001
            if registry is not None:
                registry.record_access(channel="answer_from_kb", status="error", detail=type(exc).__name__)
            return ToolDispatchResult({"ok": False, "error": "answer_from_kb_question_plan_failed"})

        if question_plan.get("plan_status") in {"too_complex", "needs_clarification"}:
            source_ambiguous = question_plan.get("plan_status") == "needs_clarification"
            return ToolDispatchResult({
                "ok": True,
                "contract_version": "default_agent_kb_decision_v2",
                "status": "success",
                "decision_status": "ok",
                "answerability": "needs_clarification",
                "output": (
                    "无法唯一确定你所指的文档范围，请明确选择或写出文档标题后重试。"
                    if source_ambiguous
                    else "问题包含的独立核对项过多，请拆成更小的问题后重试。"
                ),
                "error": "",
                "terminal": True,
                "control": "terminate",
                "terminal_reason": "default_agent_kb_v2",
                "trace_step": {
                    "step": "default_agent_kb_grounding_v2_finalize",
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "needs_clarification",
                    "question_plan": question_plan,
                },
                "resolved_claims": [],
                "adopted_sources": [],
                "adopted_source_refs": [],
                "evidence_refs": [],
            })

        retrieval_deadline = time.monotonic() + _RETRIEVAL_BUDGET_SECONDS
        try:
            candidates, retrieval_meta = _retrieve_unit_candidates(
                conn,
                question=frozen_question,
                question_plan=question_plan,
                scope=dual_layer_scope,
                authorization_context=authorization_context,
                deadline_monotonic=retrieval_deadline,
            )
        except Exception as exc:  # noqa: BLE001
            if registry is not None:
                registry.record_access(channel="answer_from_kb", status="error", detail=type(exc).__name__)
            return ToolDispatchResult({"ok": False, "error": "answer_from_kb_retrieval_failed"})

        try:
            decision, model_meta = assess_answerability(
                question=frozen_question,
                candidates=candidates,
                allow_retry=True,
                retry_call_fn=_json_answerability_retry_call,
                question_plan=question_plan,
            )
        except DocumentRagGenerationError:
            if registry is not None:
                registry.record_access(
                    channel="answer_from_kb",
                    status="error",
                    detail="document_answer_generation_failed",
                )
            return _generation_error_result(
                question_plan=question_plan,
                reason_code="document_answer_generation_failed",
            )
        except Exception as exc:  # noqa: BLE001
            if registry is not None:
                registry.record_access(channel="answer_from_kb", status="error", detail=type(exc).__name__)
            return ToolDispatchResult({"ok": False, "error": "answer_from_kb_contract_failed"})

        selected_ids = set(str(item) for item in decision.get("selected_candidate_ids") or [])
        selected = [
            candidate for candidate in candidates
            if str(candidate.get("candidate_id") or "") in selected_ids
        ]
        answerability = str(decision.get("answerability") or "none")
        if registry is not None:
            registry.record_access(
                channel="answer_from_kb",
                status="success" if candidates else "empty",
            )
        ledger = getattr(dispatch_ctx, "evidence_ledger", None)
        adopted: list[dict[str, Any]] = []
        for index, candidate in enumerate(selected):
            item = {
                "doc_title": str(candidate.get("doc_title") or ""),
                "page_no": candidate.get("page_no"),
                "content": str(candidate.get("text") or ""),
                "source_chunk_id": candidate.get("source_chunk_id") or candidate.get("chunk_id"),
                "ref_id": candidate.get("ref_id"),
                "score": (candidate.get("retrieval_scores") or {}).get("reranker")
                or (candidate.get("retrieval_scores") or {}).get("lexical"),
            }
            source_ref = receipt_minter(candidate)
            if not source_ref:
                return ToolDispatchResult({"ok": False, "error": "answer_from_kb_source_receipt_failed"})
            item["source_ref"] = source_ref
            if isinstance(ledger, EvidenceTokenLedger):
                token = ledger.mint_search_result(
                    tool_name="answer_from_kb",
                    query=frozen_question,
                    result_index=index,
                    result=item,
                )
                item["evidence_token_id"] = token.token_id
            adopted.append(item)

        from app.retrieval.query_priority_terms import dosage_evidence_sufficient

        audit = getattr(dispatch_ctx, "kb_search_audit", None)
        if isinstance(audit, list):
            if adopted:
                sufficiency = dosage_evidence_sufficient(frozen_question, adopted)
                audit.append({
                    "query": frozen_question[:200],
                    "status": "success",
                    "retrieval_status": str(retrieval_meta.get("retrieval_status") or "complete"),
                    "results": [
                        {"doc_title": item["doc_title"], "page_no": item.get("page_no")}
                        for item in adopted
                    ],
                    **(
                        {
                            "dosage_evidence_sufficient": bool(sufficiency),
                            "dosage_evidence_reason": (
                                "entity_and_dosage_signal_present"
                                if sufficiency else "entity_or_dosage_signal_missing"
                            ),
                        }
                        if sufficiency is not None else {}
                    ),
                })
            else:
                audit.append({
                    "query": frozen_question[:200],
                    "status": "empty",
                    "retrieval_status": str(retrieval_meta.get("retrieval_status") or "complete"),
                    "total": 0,
                })

        clean_answer, removed_count = _strip_model_citations(decision.get("answer_text"))
        unanswered_spans = list(decision.get("unanswered_question_spans") or [])
        output = _host_output(
            answerability,
            clean_answer,
            adopted,
            unanswered_spans=unanswered_spans,
        )
        trace_step = {
            "step": "default_agent_kb_grounding_v2_finalize",
            "contract_version": "default_agent_kb_decision_v2",
            "decision_status": "ok",
            "answerability": answerability,
            "retrieval_status": retrieval_meta.get("retrieval_status"),
            "retrieval_candidate_count": len(candidates),
            "coverage_candidate_count": retrieval_meta.get("coverage_candidate_count"),
            "coverage_query_audit": retrieval_meta.get("coverage_query_audit") or [],
            "visible_candidate_count": model_meta.get("visible_candidate_count"),
            "removed_citation_count": removed_count,
            "question_plan": {
                "plan_status": question_plan.get("plan_status"),
                "planner_mode": planner_meta.get("planner_mode"),
                "units": question_plan.get("units") or [],
            },
            "unit_outcomes": decision.get("unit_outcomes") or [],
            "unanswered_unit_count": len(unanswered_spans),
            "coverage_error_codes": retrieval_meta.get("coverage_error_codes") or [],
            "group_diagnostics": retrieval_meta.get("group_diagnostics") or [],
            "structured_retry_count": model_meta.get("structured_retry_count"),
            "attempt_candidate_ids": model_meta.get("attempt_candidate_ids") or [],
            "attempt_rejection_codes": model_meta.get("attempt_rejection_codes") or [],
            "attempt_proposed_comparison_items": (
                model_meta.get("attempt_proposed_comparison_items") or []
            ),
            "support_rejection_codes": decision.get("support_rejection_codes") or [],
            "host_fallback_codes": decision.get("host_fallback_codes") or [],
        }
        return ToolDispatchResult({
            "ok": True,
            "contract_version": "default_agent_kb_decision_v2",
            "status": "success",
            "decision_status": "ok",
            "answerability": answerability,
            "output": output,
            "error": "",
            "terminal": True,
            "control": "terminate",
            "terminal_reason": "default_agent_kb_v2",
            "trace_step": trace_step,
            "resolved_claims": decision.get("resolved_claims") or [],
            "adopted_sources": adopted,
            "adopted_source_refs": [
                str(item["source_ref"]) for item in adopted if item.get("source_ref")
            ],
            "evidence_refs": [
                str(item["evidence_token_id"]) for item in adopted if item.get("evidence_token_id")
            ],
        })

    return ToolBuilder(
        schema=ANSWER_FROM_KB_SCHEMA,
        build_executor=lambda _run_ctx, dispatch_ctx: (
            lambda args: _dispatch(args, dispatch_ctx)
        ),
        redact_result=redact_answer_from_kb_trace_payload,
        display_projection=lambda _args, _payload=None: {
            "display_title": "核对知识库依据",
            "display_summary": "检索并核验可用于回答的文献证据",
        },
    )
