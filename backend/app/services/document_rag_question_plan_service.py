from __future__ import annotations

import re
import unicodedata
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.llm.client import get_llm_client
from app.llm.model_router import resolve_task_model
from app.retrieval.pg_fts import lexical_terms


QUESTION_PLAN_TASK = "document_rag_question_plan"
MAX_QUESTION_UNITS = 8
MAX_PLANNER_TITLES = 20


class QuestionPlanAnnotation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit_id: str
    fact_targets: list[str] = Field(default_factory=list)
    context_qualifiers: list[str] = Field(default_factory=list)
    requested_dimensions: list[str] = Field(default_factory=list)


class QuestionPlanAnnotationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    units: list[QuestionPlanAnnotation] = Field(default_factory=list)


class QuestionPlanError(RuntimeError):
    pass


_MAJOR_BOUNDARY_RE = re.compile(r"[；;。！？?\n]+")
_MINOR_BOUNDARY_RE = re.compile(r"、|以及|和|及|与")
_LATIN_ANCHOR_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[-_.][A-Za-z0-9]+)*")
_NUMBER_TOKEN_RE = re.compile(
    r"(?<!\d)(\d+(?:\.\d+)?)\s*"
    r"([A-Za-z%][A-Za-z0-9/%²^.\-]{0,7}|[\u3400-\u9fff])",
    re.UNICODE,
)
_COMPARISON_INTENT_RE = re.compile(r"比较|对比|差异|不同|相同|区别|异同")
_COMPARISON_JOIN_RE = re.compile(r"与|和|及|跟|同|、")
_RELATION_JOIN_RE = re.compile(r"与|和|及|跟|同|、|加|联合|联用")
_RELATION_SIGNAL_RE = re.compile(
    r"联用|联合|合用|配伍|组合|双联|共同使用|同时使用|方案|建议|用法"
)
_RELATION_QUESTION_SUFFIX_RE = re.compile(
    r"(?:应)?(?:如何|怎么|怎样)(?:使用|应用|用药)?[\u3002！!？?]?$"
)
_DIRECT_RELATION_JOIN_RE = re.compile(r"加|联合|联用")
_MIXED_IDENTIFIER_RE = re.compile(
    r"[\u3400-\u9fff]{0,8}[A-Za-z][A-Za-z0-9_.\-]{0,31}"
)
_ENUMERATION_INTENT_RE = re.compile(r"哪些|有哪些|包括什么|包括哪些|列举|分别")
_STRONG_ENUMERATION_INTENT_RE = re.compile(r"哪些|有哪些|包括什么|包括哪些|列举")
_GENERIC_ENTITY_ROLE_SUFFIX_RE = re.compile(r"(?:患儿|患者|病人|人群|病例|对象)$")
_COMPARISON_SUFFIX_RE = re.compile(
    r"(?:的)?(?:有)?(?:哪些)?(?:异同|差异|不同|区别|相同点|不同点)[。！!？?]?$",
    re.IGNORECASE,
)
_SCOPED_SOURCE_REFERENCE_RE = re.compile(
    r"(?P<count>两|二|2|三|3|四|4|五|5|全部|所有|这些|上述|本轮)"
    r"\s*份?\s*(?P<label>[^，。；！？?\n]{0,24}?)"
    r"(?P<kind>共识|指南|文档|资料|文件)"
)
_SOURCE_COUNT = {"两": 2, "二": 2, "2": 2, "三": 3, "3": 3, "四": 4, "4": 4, "五": 5, "5": 5}


def _is_ignored_coverage_char(value: str) -> bool:
    return bool(value.isspace() or unicodedata.category(value).startswith("P"))


def _normalized_title(value: Any) -> str:
    text = str(value or "").strip()
    text = re.sub(r"\.pdf$", "", text, flags=re.IGNORECASE)
    return text.strip()


def _find_source_constraints(
    question: str,
    readable_documents: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    exact_matches: list[dict[str, Any]] = []
    for document in readable_documents:
        title = str(document.get("doc_title") or "").strip()
        variants = list(dict.fromkeys(
            value for value in (title, _normalized_title(title)) if value
        ))
        variants.sort(key=len, reverse=True)
        matched = next(
            ((question.find(value), value) for value in variants if question.find(value) >= 0),
            None,
        )
        if matched is None:
            continue
        start, literal = matched
        exact_matches.append({
            "doc_id": str(document.get("doc_id") or ""),
            "doc_title": title,
            "question_span": literal,
            "start_offset": start,
            "end_offset": start + len(literal),
        })

    # A bounded Chat scope is also source authority.  References such as
    # “两份 PPI 共识” or “这些文档” are deterministic only when the requested
    # count/descriptor resolves to one exact subset of the readable scope.
    # Ambiguous references remain unbound; they must never silently degrade to
    # an unrestricted single-source answer.
    scoped_matches: list[dict[str, Any]] = []
    for match in _SCOPED_SOURCE_REFERENCE_RE.finditer(question):
        count_token = str(match.group("count") or "")
        label = re.sub(r"[《》\s]", "", str(match.group("label") or ""))
        kind = str(match.group("kind") or "")
        expected_count = _SOURCE_COUNT.get(count_token)
        scoped_kind_matches = [
            document for document in readable_documents
            if kind not in {"共识", "指南"}
            or kind in _normalized_title(document.get("doc_title"))
        ]
        if expected_count is not None and len(scoped_kind_matches) == expected_count:
            # The selected Chat scope itself uniquely resolves “the two ...”.
            # A shorthand label need not repeat the literal long-form titles.
            candidates = scoped_kind_matches
        else:
            candidates = []
            for document in scoped_kind_matches:
                title = _normalized_title(document.get("doc_title"))
                compact_title = re.sub(r"[《》\s]", "", title).casefold()
                if label and label.casefold() not in compact_title:
                    continue
                candidates.append(document)
        if expected_count is not None and len(candidates) != expected_count:
            continue
        if expected_count is None and not candidates:
            continue
        for document in candidates:
            scoped_matches.append({
                "doc_id": str(document.get("doc_id") or ""),
                "doc_title": str(document.get("doc_title") or ""),
                "question_span": match.group(0),
                "start_offset": match.start(),
                "end_offset": match.end(),
                "reference_kind": "scoped_group",
            })

    # Prefer a literal title whenever a group phrase overlaps it.  Equal group
    # intervals intentionally retain one record per document.
    matches = list(exact_matches)
    for item in scoped_matches:
        interval = (int(item["start_offset"]), int(item["end_offset"]))
        if any(
            interval[0] < int(exact["end_offset"])
            and int(exact["start_offset"]) < interval[1]
            for exact in exact_matches
        ):
            continue
        matches.append(item)
    matches.sort(key=lambda item: (int(item["start_offset"]), -len(str(item["question_span"])), str(item["doc_id"])))
    output: list[dict[str, Any]] = []
    occupied: list[tuple[int, int]] = []
    seen: set[tuple[str, int, int]] = set()
    for item in matches:
        interval = (int(item["start_offset"]), int(item["end_offset"]))
        identity = (str(item.get("doc_id") or ""), *interval)
        if identity in seen:
            continue
        if any(
            interval != (start, end)
            and interval[0] < end and start < interval[1]
            for start, end in occupied
        ):
            continue
        seen.add(identity)
        if interval not in occupied:
            occupied.append(interval)
        output.append(item)
        if len(output) >= MAX_PLANNER_TITLES:
            break
    return output


def _unresolved_scoped_source_references(
    question: str,
    source_constraints: list[dict[str, Any]],
) -> list[str]:
    resolved_intervals = {
        (int(item.get("start_offset") or 0), int(item.get("end_offset") or 0))
        for item in source_constraints
        if str(item.get("reference_kind") or "") == "scoped_group"
    }
    return [
        match.group(0)
        for match in _SCOPED_SOURCE_REFERENCE_RE.finditer(question)
        if (match.start(), match.end()) not in resolved_intervals
    ]


def _mask_intervals(text: str, intervals: list[tuple[int, int]]) -> str:
    chars = list(text)
    for start, end in intervals:
        for index in range(max(0, start), min(len(chars), end)):
            chars[index] = "\uFFF0"
    return "".join(chars)


def _split_intervals(question: str, source_constraints: list[dict[str, Any]]) -> list[tuple[int, int]]:
    protected = [
        (int(item["start_offset"]), int(item["end_offset"]))
        for item in source_constraints
    ]
    masked = _mask_intervals(question, protected)
    major: list[tuple[int, int]] = []
    cursor = 0
    for match in _MAJOR_BOUNDARY_RE.finditer(masked):
        end = match.end()
        if question[cursor:end].strip():
            major.append((cursor, end))
        cursor = end
    if cursor < len(question) and question[cursor:].strip():
        major.append((cursor, len(question)))
    if not major and question.strip():
        major = [(0, len(question))]

    output: list[tuple[int, int]] = []
    for start, end in major:
        segment_masked = masked[start:end]
        latin_count = len(_LATIN_ANCHOR_RE.findall(segment_masked.replace("\uFFF0", "")))
        minor_matches = list(_MINOR_BOUNDARY_RE.finditer(segment_masked))
        if len(source_constraints) >= 2:
            first_source_start = min(int(item["start_offset"]) for item in source_constraints)
            last_source_end = max(int(item["end_offset"]) for item in source_constraints)
            minor_matches = [
                match for match in minor_matches
                if not (
                    first_source_start <= start + match.start()
                    and start + match.end() <= last_source_end
                )
            ]
        # A comparison connector expresses one relation and is not an atomic
        # question boundary ("A 与 B 的异同").  Delimiter splitting remains for
        # parallel enumerations such as "A、B 和 C 的阈值".
        should_split = bool(
            ("、" in segment_masked or latin_count >= 3)
            and not _COMPARISON_INTENT_RE.search(segment_masked)
        )
        if not should_split or not minor_matches:
            output.append((start, end))
            continue
        local_cursor = 0
        for match in minor_matches:
            boundary_end = match.end()
            if question[start + local_cursor:start + boundary_end].strip():
                output.append((start + local_cursor, start + boundary_end))
            local_cursor = boundary_end
        if question[start + local_cursor:end].strip():
            output.append((start + local_cursor, end))
    return output


def _constraints_for_span(
    question: str,
    start: int,
    end: int,
    *,
    excluded_intervals: list[tuple[int, int]] | None = None,
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for match in _NUMBER_TOKEN_RE.finditer(question, start, end):
        if any(
            match.start() < excluded_end and excluded_start < match.end()
            for excluded_start, excluded_end in (excluded_intervals or [])
        ):
            continue
        token = str(match.group(2) or "").strip()
        if not token:
            continue
        output.append({
            "value": float(match.group(1)),
            "value_text": str(match.group(1)),
            "unit_token": token,
            "question_span": match.group(0),
            "start_offset": match.start(),
            "end_offset": match.end(),
        })
    return output


def _latin_anchors_for_span(
    question: str,
    start: int,
    end: int,
    source_constraints: list[dict[str, Any]],
) -> list[str]:
    protected = [
        (int(item["start_offset"]), int(item["end_offset"]))
        for item in source_constraints
    ]
    protected.extend(
        (match.start(), match.end())
        for match in _NUMBER_TOKEN_RE.finditer(question, start, end)
    )
    output: list[str] = []
    for match in _LATIN_ANCHOR_RE.finditer(question, start, end):
        if any(match.start() < protected_end and protected_start < match.end()
               for protected_start, protected_end in protected):
            continue
        value = match.group(0)
        if len(value) >= 2 and value.casefold() not in {item.casefold() for item in output}:
            output.append(value)
    return output


def _default_plan_call(context: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return get_llm_client().call_structured(
        task_name=QUESTION_PLAN_TASK,
        context=context,
        output_model=QuestionPlanAnnotationResult,
        model_override=resolve_task_model(QUESTION_PLAN_TASK),
        deterministic=True,
        response_json_schema=QuestionPlanAnnotationResult.model_json_schema(),
    )


def _json_plan_retry_call(context: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return get_llm_client().call_structured(
        task_name=QUESTION_PLAN_TASK,
        context=context,
        output_model=QuestionPlanAnnotationResult,
        model_override=resolve_task_model(QUESTION_PLAN_TASK),
        deterministic=True,
        response_json_schema=None,
    )


def _text_values(values: Any, *, container: str) -> list[str]:
    output: list[str] = []
    seen: set[str] = set()
    for value in list(values or []):
        text = str(value or "").strip()
        key = unicodedata.normalize("NFKC", text).casefold()
        if not text or text not in container or key in seen:
            continue
        seen.add(key)
        output.append(text)
    return output


def _is_source_namespace_value(value: str, source_literals: list[str]) -> bool:
    key = unicodedata.normalize("NFKC", str(value or "")).strip().casefold()
    for source in source_literals:
        source_key = unicodedata.normalize("NFKC", str(source or "")).strip().casefold()
        if not key or not source_key:
            continue
        if key == source_key or source_key in key:
            return True
        # Long title fragments are source labels; short acronyms can also be
        # the actual relation participant ("两份PPI共识对PPI与...").
        if len(key) >= 4 and key in source_key:
            return True
    return False


def _canonical_enumeration_targets(span: str, targets: list[str]) -> list[str]:
    """Keep the class being enumerated separate from its generic role noun.

    In member/category questions, a planner may return ``儿童流感患儿`` while
    the source states ``儿童流感高危人群包括...``.  The shared fact entity is
    ``儿童流感``; ``患儿`` and ``人群`` describe roles on either side.  Canonicalize
    only explicit enumeration questions, require a sufficiently specific
    literal core, and never introduce text absent from the frozen span.
    """

    if not _ENUMERATION_INTENT_RE.search(span):
        return targets
    canonical: list[str] = []
    for target in targets:
        core = _GENERIC_ENTITY_ROLE_SUFFIX_RE.sub("", target).strip()
        if core != target and len(unicodedata.normalize("NFKC", core)) >= 4 and core in span:
            target = core
        if target not in canonical:
            canonical.append(target)
    return canonical


def _relation_frames_for_unit(
    span: str,
    targets: list[str],
    *,
    required_source_count: int,
) -> list[dict[str, Any]]:
    """Freeze one literal relation instead of multiplying participant axes.

    ``A与B联用建议的异同`` asks about one relation, whereas
    ``A和B的剂量差异`` asks for two independent entity attributes.  The
    same distinction applies to non-comparison questions such as
    ``A加B双联方案如何使用``.  The host uses only frozen syntax:
    participants must be joined literally and the following predicate must
    describe their joint relation.  No entity or domain alias is introduced.
    """

    is_comparison = bool(_COMPARISON_INTENT_RE.search(span))
    if len(targets) < 2 or (is_comparison and required_source_count < 2):
        return []
    ordered = sorted(
        ((span.rfind(target), target) for target in targets if span.rfind(target) >= 0),
        key=lambda item: item[0],
    )
    if len(ordered) != 2:
        return []
    (left_start, left), (right_start, right) = ordered
    connector = span[left_start + len(left):right_start].strip()
    if not connector or _RELATION_JOIN_RE.fullmatch(connector) is None:
        return []
    tail = span[right_start + len(right):].strip()
    if not tail or tail.startswith("的"):
        return []
    if (
        not is_comparison
        and connector not in {"加", "联合", "联用"}
        and _RELATION_SIGNAL_RE.search(tail) is None
    ):
        return []
    predicate = _COMPARISON_SUFFIX_RE.sub("", tail)
    predicate = _RELATION_QUESTION_SUFFIX_RE.sub("", predicate)
    predicate = predicate.strip("的 ，,。；;：:？?")
    if not predicate or predicate not in span:
        return []
    comparison_modes: list[str] = []
    if is_comparison:
        comparison_modes = ["difference"]
        if "异同" in span or ("相同点" in span and "不同点" in span):
            comparison_modes = ["similarity", "difference"]
    return [{
        "relation_id": "relation_1",
        "participants": list(targets),
        "predicate_span": predicate,
        "comparison_modes": comparison_modes,
    }]


def _host_literal_relation_frame(
    span: str,
    *,
    required_source_count: int = 0,
) -> list[dict[str, Any]]:
    """Recover an explicit joint relation without semantic model output.

    This is intentionally narrow: a direct relation connector must be frozen
    in the question, and both participants plus the following predicate must
    be literal spans.  It is a planning fallback, never evidence.
    """

    is_comparison = bool(
        required_source_count >= 2 and _COMPARISON_INTENT_RE.search(span)
    )
    search_span = span
    if is_comparison and "》" in search_span:
        search_span = search_span[search_span.rfind("》") + 1:]
    join_pattern = _RELATION_JOIN_RE if is_comparison else _DIRECT_RELATION_JOIN_RE
    for match in join_pattern.finditer(search_span):
        left_fragment = re.split(
            r"[，,。；;：:\n]", search_span[:match.start()]
        )[-1].strip()
        left_fragment = re.sub(r"^(?:请)?(?:比较|对比|对|关于)\s*", "", left_fragment)
        right_tail = search_span[match.end():].strip()
        signal = _RELATION_SIGNAL_RE.search(right_tail)
        question_suffix = _RELATION_QUESTION_SUFFIX_RE.search(right_tail)
        boundary = min(
            [
                value for value in (
                    signal.start() if signal else None,
                    question_suffix.start() if question_suffix else None,
                )
                if value is not None and value > 0
            ]
            or [len(right_tail)]
        )
        right_fragment = right_tail[:boundary].strip("的 ，,。；;：:？?")
        left_latin = _LATIN_ANCHOR_RE.findall(left_fragment)
        right_latin = _LATIN_ANCHOR_RE.findall(right_fragment)
        left_mixed = _MIXED_IDENTIFIER_RE.findall(left_fragment)
        right_mixed = _MIXED_IDENTIFIER_RE.findall(right_fragment)
        left = (
            left_latin[-1]
            if left_latin else left_mixed[-1] if left_mixed else left_fragment
        ).strip()
        right = (
            right_latin[0]
            if right_latin else right_mixed[0] if right_mixed else right_fragment
        ).strip()
        if not left or not right or left not in search_span or right not in search_span:
            continue
        predicate_tail = right_tail[boundary:]
        predicate = _RELATION_QUESTION_SUFFIX_RE.sub("", predicate_tail)
        predicate = predicate.strip("的 ，,。；;：:？?")
        predicate = _COMPARISON_SUFFIX_RE.sub("", predicate).strip("的 ，,。；;：:？?")
        if not predicate or predicate not in search_span:
            continue
        comparison_modes: list[str] = []
        if is_comparison:
            comparison_modes = ["difference"]
            if "异同" in span or ("相同点" in span and "不同点" in span):
                comparison_modes = ["similarity", "difference"]
        return [{
            "relation_id": "relation_1",
            "participants": [left, right],
            "predicate_span": predicate,
            "comparison_modes": comparison_modes,
        }]
    return []


def _annotations_are_semantically_complete(
    validated: dict[str, Any],
    *,
    proposed_units: list[dict[str, Any]],
) -> bool:
    """Reject structurally valid planner output that cannot drive retrieval.

    The planner is advisory, but accepting an empty unit or a one-sided
    comparison is worse than retrying: it silently turns a host-owned atomic
    question into an unscoped full-sentence search.  This check uses only the
    frozen unit spans and generic comparison grammar, never domain aliases.
    """

    proposed_by_id = {
        str(item.get("unit_id") or ""): item
        for item in proposed_units
        if str(item.get("unit_id") or "")
    }
    annotations = [
        item for item in validated.get("units") or []
        if isinstance(item, dict)
    ]
    annotation_ids = [str(item.get("unit_id") or "") for item in annotations]
    if len(annotation_ids) != len(set(annotation_ids)):
        return False
    if set(annotation_ids) != set(proposed_by_id):
        return False

    for annotation in annotations:
        unit_id = str(annotation.get("unit_id") or "")
        proposed_unit = proposed_by_id[unit_id]
        span = str(proposed_unit.get("question_span") or "")
        targets = _text_values(annotation.get("fact_targets"), container=span)
        dimensions = _text_values(annotation.get("requested_dimensions"), container=span)
        source_literals = [
            str(item.get("question_span") or "")
            for item in proposed_unit.get("source_constraints") or []
            if isinstance(item, dict) and str(item.get("question_span") or "")
        ]
        constraint_spans = [
            str(item.get("question_span") or "")
            for item in proposed_unit.get("hard_constraints") or []
            if isinstance(item, dict) and str(item.get("question_span") or "")
        ]
        constraint_tokens = {
            str(item.get("unit_token") or "").casefold()
            for item in proposed_unit.get("hard_constraints") or []
            if isinstance(item, dict) and str(item.get("unit_token") or "")
        }
        targets = [
            target for target in targets
            if not _is_source_namespace_value(target, source_literals)
            and target.casefold() not in constraint_tokens
            and not any(target.startswith(value) for value in constraint_spans)
        ]
        if not targets and not dimensions:
            return False
        if len(targets) >= 2 and not _COMPARISON_INTENT_RE.search(span):
            ordered_offsets = sorted(
                (span.find(target), target)
                for target in targets
                if span.find(target) >= 0
            )
            if len(ordered_offsets) != len(targets):
                return False
            for (left_offset, left), (right_offset, _right) in zip(
                ordered_offsets,
                ordered_offsets[1:],
            ):
                between = span[left_offset + len(left):right_offset]
                if not re.search(r"、|以及|和|及|与|跟|同|加|联合|联用|[/／]", between):
                    # Multiple objects without an explicit parallel/comparison
                    # connector usually mix the requested entity with a disease
                    # or scenario ("患流感，奥司他韦的剂量").  Fail to the
                    # exact-literal fallback instead of multiplying dimensions
                    # across an unproven target axis.
                    return False
        if _COMPARISON_INTENT_RE.search(span) and _COMPARISON_JOIN_RE.search(span):
            source_count = len(proposed_unit.get("source_constraints") or [])
            has_complete_object_axis = len(targets) >= 2 or (
                not targets and source_count >= 2
            )
            if not has_complete_object_axis or not dimensions:
                return False
    return True


def _fallback_retrieval_query(
    span: str,
    *,
    source_literals: list[str],
    constraint_spans: list[str],
) -> str:
    """Build domain-neutral recall terms without pretending they are facts.

    These terms are used only for retrieval/ranking when semantic annotation
    failed.  Source titles and host-owned numeric constraints stay in their
    own namespaces.  The shared lexical analyzer makes this deterministic and
    avoids a topic vocabulary or question-specific aliases.
    """

    searchable = str(span or "")
    for literal in [*source_literals, *constraint_spans]:
        if literal:
            searchable = searchable.replace(literal, " ")
    searchable = re.sub(r"[《》]", " ", searchable)
    searchable = re.sub(r"\s+", " ", searchable).strip()
    return searchable


def _fallback_retrieval_terms(searchable: str) -> list[str]:
    output: list[str] = []
    for term in lexical_terms(searchable, limit=64):
        normalized = unicodedata.normalize("NFKC", term).strip()
        if len(normalized) < 2 and not re.search(r"[A-Za-z0-9]", normalized):
            continue
        if normalized and normalized not in output:
            output.append(normalized)
        if len(output) >= 32:
            break
    return output


def _answer_form_for_unit(span: str, targets: list[str]) -> str:
    if _COMPARISON_INTENT_RE.search(span):
        return "compare"
    if _STRONG_ENUMERATION_INTENT_RE.search(span):
        return "enumerate"
    # “A、B 的阈值分别是多少” is a set of scalar cells, not a request to
    # enumerate every list-looking item near B in the source.  After host
    # segmentation, a single-target remainder can still contain “分别”; only
    # retain enumeration semantics when the unit itself has multiple targets.
    if "分别" in span and len(targets) >= 2:
        return "enumerate"
    return "scalar"


def build_question_plan(
    *,
    question: str,
    readable_documents: list[dict[str, Any]],
    call_fn: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] | None = _default_plan_call,
) -> tuple[dict[str, Any], dict[str, Any]]:
    frozen_question = str(question or "").strip()
    if not frozen_question:
        raise QuestionPlanError("question_plan_question_missing")
    source_constraints = _find_source_constraints(frozen_question, readable_documents)
    unresolved_source_references = _unresolved_scoped_source_references(
        frozen_question,
        source_constraints,
    )
    if unresolved_source_references:
        return {
            "plan_status": "needs_clarification",
            "question": frozen_question,
            "units": [],
            "reason_codes": ["source_reference_ambiguous"],
            "unresolved_source_references": unresolved_source_references,
        }, {"planner_mode": "not_called", "planner_call_count": 0}
    intervals = _split_intervals(frozen_question, source_constraints)
    if len(intervals) > MAX_QUESTION_UNITS:
        return {
            "plan_status": "too_complex",
            "question": frozen_question,
            "units": [],
            "reason_codes": ["plan_too_complex"],
        }, {"planner_mode": "not_called", "planner_call_count": 0}

    proposed: list[dict[str, Any]] = []
    for index, (start, end) in enumerate(intervals, start=1):
        span = frozen_question[start:end]
        # Explicitly named readable documents constrain the whole user turn.
        # Keeping the source namespace global prevents a leading “根据《…》”
        # clause from losing authority when the following questions split into
        # multiple atomic units.
        unit_sources = [dict(item) for item in source_constraints]
        proposed.append({
            "unit_id": f"unit_{index}",
            "question_span": span,
            "start_offset": start,
            "end_offset": end,
            "source_constraints": unit_sources,
            "fact_targets": _latin_anchors_for_span(
                frozen_question, start, end, source_constraints
            ),
            "context_qualifiers": [],
            "hard_constraints": _constraints_for_span(
                frozen_question,
                start,
                end,
                excluded_intervals=[
                    (int(source["start_offset"]), int(source["end_offset"]))
                    for source in source_constraints
                ],
            ),
            "requested_dimensions": [],
            "origin": "host_segment",
        })

    planner_meta: dict[str, Any] = {"planner_mode": "host_only", "planner_call_count": 0}
    annotations: dict[str, dict[str, Any]] = {}
    if callable(call_fn) and proposed:
        try:
            raw, raw_meta = call_fn({
                "source_kind": "document_rag_question_plan",
                "source_id": "document-rag-question-plan",
                "question": frozen_question,
                "proposed_units": [
                    {
                        "unit_id": item["unit_id"],
                        "question_span": item["question_span"],
                    }
                    for item in proposed
                ],
                "matched_readable_titles": [
                    {
                        "doc_id": item["doc_id"],
                        "doc_title": item["doc_title"],
                        "question_span": item["question_span"],
                    }
                    for item in source_constraints
                ][:MAX_PLANNER_TITLES],
            })
            validated = QuestionPlanAnnotationResult.model_validate(raw).model_dump()
            if not _annotations_are_semantically_complete(
                validated,
                proposed_units=proposed,
            ):
                raise QuestionPlanError("question_plan_annotation_incomplete")
            annotations = {
                str(item.get("unit_id") or ""): item
                for item in validated.get("units") or []
            }
            planner_meta = {
                **dict(raw_meta or {}),
                "planner_mode": str((raw_meta or {}).get("llm_mode") or "remote"),
                "planner_call_count": 1,
            }
        except Exception as exc:  # noqa: BLE001 - host units are the fail-safe plan
            retry_error: Exception | None = None
            if call_fn is _default_plan_call:
                try:
                    raw, raw_meta = _json_plan_retry_call({
                        "source_kind": "document_rag_question_plan",
                        "source_id": "document-rag-question-plan-retry",
                        "question": frozen_question,
                        "proposed_units": [
                            {"unit_id": item["unit_id"], "question_span": item["question_span"]}
                            for item in proposed
                        ],
                        "matched_readable_titles": [
                            {
                                "doc_id": item["doc_id"],
                                "doc_title": item["doc_title"],
                                "question_span": item["question_span"],
                            }
                            for item in source_constraints
                        ][:MAX_PLANNER_TITLES],
                    })
                    validated = QuestionPlanAnnotationResult.model_validate(raw).model_dump()
                    if not _annotations_are_semantically_complete(
                        validated,
                        proposed_units=proposed,
                    ):
                        raise QuestionPlanError("question_plan_annotation_incomplete")
                    annotations = {
                        str(item.get("unit_id") or ""): item
                        for item in validated.get("units") or []
                    }
                    planner_meta = {
                        **dict(raw_meta or {}),
                        "planner_mode": str((raw_meta or {}).get("llm_mode") or "remote"),
                        "planner_call_count": 2,
                        "structured_retry_count": 1,
                    }
                except Exception as retry_exc:  # noqa: BLE001
                    retry_error = retry_exc
            if not annotations:
                planner_error = retry_error or exc
                planner_meta = {
                    "planner_mode": "fallback_host_units",
                    "planner_call_count": 2 if retry_error is not None else 1,
                    "planner_error_code": (
                        str(planner_error)
                        if isinstance(planner_error, QuestionPlanError)
                        else type(planner_error).__name__
                    ),
                }

    units: list[dict[str, Any]] = []
    for item in proposed:
        annotation = annotations.get(item["unit_id"], {})
        span = str(item["question_span"])
        model_targets = _text_values(annotation.get("fact_targets"), container=span)
        model_qualifiers = _text_values(annotation.get("context_qualifiers"), container=frozen_question)
        model_dimensions = _text_values(annotation.get("requested_dimensions"), container=frozen_question)
        source_literals = [
            str(source.get("question_span") or "")
            for source in item.get("source_constraints") or []
            if isinstance(source, dict) and str(source.get("question_span") or "")
        ]
        model_targets = [
            target for target in model_targets
            if not _is_source_namespace_value(target, source_literals)
        ]
        constraint_spans = [
            str(constraint.get("question_span") or "").strip()
            for constraint in item.get("hard_constraints") or []
            if isinstance(constraint, dict)
            and str(constraint.get("question_span") or "").strip()
        ]
        constraint_tokens = {
            str(constraint.get("unit_token") or "").strip().casefold()
            for constraint in item.get("hard_constraints") or []
            if isinstance(constraint, dict)
            and str(constraint.get("unit_token") or "").strip()
        }
        model_qualifiers = [
            qualifier for qualifier in model_qualifiers
            if not _is_source_namespace_value(qualifier, source_literals)
            and qualifier.casefold() not in constraint_tokens
            and not any(qualifier.startswith(value) for value in constraint_spans)
        ]
        # A numeric qualifier is an applicability constraint, never the fact
        # subject.  Keeping the namespaces disjoint prevents a model from
        # binding a dosage row to "18 kg" instead of to the drug or finding
        # being asked about.  This is based on host-owned offsets/tokens, not a
        # domain vocabulary or question-specific alias.
        model_targets = [
            target for target in model_targets
            if target.casefold() not in constraint_tokens
            and not any(target.startswith(span) for span in constraint_spans)
        ]
        semantic_fallback = not bool(annotations)
        targets = (
            [] if semantic_fallback
            else list(dict.fromkeys([*item["fact_targets"], *model_targets]))
        )
        targets = _canonical_enumeration_targets(span, targets)
        relation_frames = _relation_frames_for_unit(
            span,
            targets,
            required_source_count=len(item.get("source_constraints") or []),
        )
        if not relation_frames:
            relation_frames = _host_literal_relation_frame(
                span,
                required_source_count=len(item.get("source_constraints") or []),
            )
            if relation_frames:
                targets = list(relation_frames[0]["participants"])
        if relation_frames:
            model_dimensions = (
                [relation_frames[0]["predicate_span"]]
                if relation_frames[0].get("comparison_modes") else []
            )
        retrieval_query = (
            _fallback_retrieval_query(
                span,
                source_literals=source_literals,
                constraint_spans=constraint_spans,
            )
            if semantic_fallback else ""
        )
        retrieval_terms = (
            _fallback_retrieval_terms(retrieval_query)
            if semantic_fallback else []
        )
        units.append({
            **item,
            "fact_targets": targets,
            "context_qualifiers": model_qualifiers,
            "requested_dimensions": model_dimensions,
            "relation_frames": relation_frames,
            "answer_form": _answer_form_for_unit(span, targets),
            "retrieval_query": retrieval_query,
            "retrieval_terms": retrieval_terms,
            "origin": "host_semantic_fallback" if semantic_fallback else item["origin"],
        })

    # Source/numeric namespaces are removed after the model schema validates.
    # Re-check the final semantic axes here; otherwise a comparison can pass
    # with two model targets and silently collapse to one after a source title
    # is filtered out.  A degraded unit falls back independently so healthy
    # sibling units keep their annotations.
    degraded_unit_ids: list[str] = []
    if annotations:
        for unit in units:
            if _annotations_are_semantically_complete(
                {"units": [{
                    "unit_id": unit["unit_id"],
                    "fact_targets": list(unit.get("fact_targets") or []),
                    "context_qualifiers": list(unit.get("context_qualifiers") or []),
                    "requested_dimensions": list(unit.get("requested_dimensions") or []),
                }]},
                proposed_units=[{
                    "unit_id": unit["unit_id"],
                    "question_span": unit["question_span"],
                    "source_constraints": list(unit.get("source_constraints") or []),
                }],
            ):
                continue
            degraded_unit_ids.append(str(unit["unit_id"]))
            source_literals = [
                str(source.get("question_span") or "")
                for source in unit.get("source_constraints") or []
                if isinstance(source, dict) and str(source.get("question_span") or "")
            ]
            constraint_spans = [
                str(constraint.get("question_span") or "")
                for constraint in unit.get("hard_constraints") or []
                if isinstance(constraint, dict) and str(constraint.get("question_span") or "")
            ]
            retrieval_query = _fallback_retrieval_query(
                str(unit.get("question_span") or ""),
                source_literals=source_literals,
                constraint_spans=constraint_spans,
            )
            literal_relation_frames = _host_literal_relation_frame(
                str(unit.get("question_span") or ""),
                required_source_count=len(unit.get("source_constraints") or []),
            )
            unit.update({
                "fact_targets": (
                    list(literal_relation_frames[0]["participants"])
                    if literal_relation_frames else []
                ),
                "context_qualifiers": [],
                "requested_dimensions": (
                    [literal_relation_frames[0]["predicate_span"]]
                    if literal_relation_frames
                    and literal_relation_frames[0].get("comparison_modes")
                    else []
                ),
                "relation_frames": literal_relation_frames,
                "retrieval_query": retrieval_query,
                "retrieval_terms": _fallback_retrieval_terms(retrieval_query),
                "origin": "host_semantic_fallback",
            })
    if degraded_unit_ids:
        planner_meta = {
            **planner_meta,
            "planner_mode": "fallback_host_units",
            "planner_error_code": "question_plan_annotation_incomplete_after_filter",
            "degraded_unit_ids": degraded_unit_ids,
        }

    # A postposed predicate belongs to every item in a delimiter-separated
    # list ("A、B 的阈值").  Segmentation remains a lossless partition of the
    # raw question, while the semantic dimension is propagated backwards over
    # the explicit list delimiters.  This is syntax-driven and independent of
    # any domain vocabulary.
    for index in range(len(units) - 1, -1, -1):
        dimensions = list(units[index].get("requested_dimensions") or [])
        if not dimensions:
            continue
        cursor = index - 1
        while cursor >= 0:
            previous_span = str(units[cursor].get("question_span") or "").rstrip()
            if not previous_span.endswith(("、", "和", "及", "与")):
                break
            if not units[cursor].get("requested_dimensions"):
                units[cursor]["requested_dimensions"] = list(dimensions)
            cursor -= 1

    # Full coverage is host-owned.  The intervals above partition every raw
    # character; this audit deliberately ignores only Unicode whitespace and
    # punctuation, never stop words or short spans.
    covered = [False] * len(frozen_question)
    for item in units:
        for index in range(int(item["start_offset"]), int(item["end_offset"])):
            covered[index] = True
    uncovered = [
        index for index, char in enumerate(frozen_question)
        if not covered[index] and not _is_ignored_coverage_char(char)
    ]
    if uncovered:
        raise QuestionPlanError("question_plan_coverage_incomplete")

    status: Literal["planned", "fallback_host_units"] = (
        "planned" if annotations and not degraded_unit_ids else "fallback_host_units"
    )
    return {
        "plan_status": status,
        "question": frozen_question,
        "units": units,
        "reason_codes": [] if status == "planned" else ["plan_fallback_host_units"],
    }, planner_meta
