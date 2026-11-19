"""Opt-in JSON review transport with exact source positions and Host binding.

Positions are navigation within the frozen evidence, never new evidence or an
entailment proof. The existing review validator and publication gate decide.
"""
from __future__ import annotations

import copy
import json
import re
from typing import Any

from jsonschema import Draft202012Validator

from app.services import document_source_limited_explanation_service as review
from app.services.document_evidence_status_service import POLICY

JSON_REVIEW_VERSION = "document-source-json-review/v1"
SEGMENT_BOUND_REVIEW_VERSION = "document-source-json-review/segment-bound-v4"
MAX_JSON_BYTES = 65_536
JSON_OUTPUT_POLICY = """# Review output contract
Return exactly one JSON object matching response_schema, preferably bare JSON. No tool calls, commentary, copied passages, hashes, or replacement answer. Use action=review with segment_checks in candidate segment order, answer_support and applicability_boundary; or return only {"action":"stop"} if you cannot perform the check. segment_id is optional; if present it must equal the corresponding frozen candidate segment_id, never introduce or reorder a segment.
For each segment, select source_span_ids supporting its FULL text and give supported/unsupported/conflict/unknown. The Host assigned IDs to consecutive exact parts of each original unit; text_spans in order reconstruct its entire text without omissions or normalization. Read across spans and page fragments. Each ID belongs only to its displayed unit_ref. A supported segment must select at least one span and may select ONLY spans from THAT segment's existing evidence_unit_refs. Other delivered sources may diagnose a failure but cannot repair support or the candidate's citations. Every factual clause and qualification must follow from the selected text, not just share its topic. For unsupported/conflict/unknown, selected IDs may be empty or point to diagnostic sources. These pointers never become new support.
Give answer_support=direct if the requested facts are answered, partial if some are answered and the gaps are explicit, none if only missing support/reading scope/unrelated facts are described, unknown if not established. A partial answer still requires every published claim to be supported. The Host binds segment identities, sources and hashes and derives summary fields. Uncertainty is a valid decision, not a request to keep solving the question.
A Host reading_unit joins verified page fragments for continuous reading. Select IDs from the corresponding original units, never the reading_unit_id. Claims spanning fragments need the corresponding source spans. group_not_fully_read covers only the displayed independent fragments. Program verification proves source organization, not human review or clinical correctness.
"""


def source_positions(context: dict[str, Any]) -> tuple[dict[str, list], dict[str, dict]]:
    parts, mapping = {}, {}
    for index, unit in enumerate(context["evidence"]["units"], 1):
        text = unit["text"]
        ends = [m.end() for m in re.finditer(r"[。；;！？!?]|\.(?=\s|$)", text)]
        if not ends or ends[-1] != len(text):
            ends.append(len(text))
        start, spans = 0, []
        for number, end in enumerate(ends, 1):
            key = f"u{index}s{number}"
            spans.append({"span_id": key, "text": text[start:end]})
            mapping[key] = {"unit_ref": unit["unit_ref"], "document_ref": unit["document_ref"],
                "content_hash": unit["content_hash"], "start": start, "end": end}
            start = end
        parts[unit["unit_ref"]] = spans
    return parts, mapping


def _contract(context: dict[str, Any], *, segment_bound: bool = False) -> dict[str, Any]:
    parts, mapping = source_positions(context)
    view = copy.deepcopy(context["evidence_model_view"])
    for unit in view["units"]:
        unit.pop("text", None)
        unit["text_spans"] = parts[unit["unit_ref"]]
    schema = {
        "type": "object", "additionalProperties": False, "required": ["action"],
        "properties": {
            "action": {"type": "string", "enum": ["review", "stop"]},
            "answer_support": {"type": "string", "enum": ["direct", "partial", "none", "unknown"]},
            "applicability_boundary": {"type": "string", "enum": context["review_contract"]["applicability_boundaries"]},
            "segment_checks": {
                "type": "array", "minItems": len(context["candidate"]["segments"]),
                "maxItems": len(context["candidate"]["segments"]),
                "items": {"type": "object", "additionalProperties": False,
                    "required": ["source_span_ids", "verdict"], "properties": {
                        "segment_id": {"type": "string", "enum": [s["segment_id"] for s in context["candidate"]["segments"]]},
                        "verdict": {"type": "string", "enum": ["supported", "unsupported", "conflict", "unknown"]},
                        "source_span_ids": {"type": "array", "uniqueItems": True, "maxItems": len(mapping),
                            "items": {"type": "string", "enum": list(mapping)}},
                    },
                    "allOf": [{"if": {"properties": {"verdict": {"const": "supported"}}},
                               "then": {"properties": {"source_span_ids": {"minItems": 1}}}}],
                },
            },
        },
        "oneOf": [
            {"properties": {"action": {"const": "stop"}}, "maxProperties": 1},
            {"properties": {"action": {"const": "review"}},
             "required": ["answer_support", "applicability_boundary", "segment_checks"]},
        ],
    }
    if "source_coverage" in context["evidence"]:
        item = schema["properties"]["segment_checks"]["items"]
        item["required"].append("support_basis")
        item["properties"]["support_basis"] = {
            "type": "string", "enum": ["source_text", "bounded_read_result", "whole_source_coverage"],
            "description": "Classify the full claim, including any absence clause: explicit positive/negative source fact; this run's bounded lack of support; or exhaustive document/KB absence. Topic-related citations cannot prove exhaustive absence.",
        }
    bounded = context["evidence"].get("source_coverage", {}).get("bounded_status_policy") == "host-bounded-status/v1"
    if bounded:
        # Empty spans are eligible only for the exact independently Host-bound text.
        # Subsequent binding rejects source_text with zero refs and any free prose.
        schema["properties"]["segment_checks"]["items"]["allOf"][0]["if"] = {
            "properties": {"verdict": {"const": "supported"}, "support_basis": {"enum": ["source_text", "whole_source_coverage"]}},
            "required": ["verdict", "support_basis"]}
    notice = context["evidence"].get("source_coverage", {}).get("bounded_status_policy") == "host-owned-notice/v2"
    if notice and not context["candidate"]["segments"]:
        schema["properties"]["segment_checks"]["items"] = False
    if segment_bound:
        if not notice:
            raise ValueError("limited_explanation_json_version_unsupported")
        # Position and support eligibility must agree with the existing Host
        # validator. Keep every source visible for contradiction/unknown checks.
        rows = schema["properties"]["segment_checks"]
        if context["candidate"]["segments"]:
            template = rows["items"]
            rows["prefixItems"] = []
            for segment in context["candidate"]["segments"]:
                item = copy.deepcopy(template)
                item["properties"]["segment_id"] = {"const": segment["segment_id"]}
                allowed = [key for key, identity in mapping.items()
                           if identity["unit_ref"] in segment["evidence_unit_refs"]]
                item["allOf"][0]["then"]["properties"]["source_span_ids"].update(
                    items={"type": "string", "enum": allowed} if allowed else False)
                rows["prefixItems"].append(item)
            rows["items"] = False
        return {"schema_version": SEGMENT_BOUND_REVIEW_VERSION, "source_view": view, "response_schema": schema}
    return {"schema_version": "document-source-json-review/host-notice-v3" if notice else "document-source-json-review/host-status-v2" if bounded else JSON_REVIEW_VERSION, "source_view": view, "response_schema": schema}


def _prompt(context: dict[str, Any]) -> str:
    output = JSON_OUTPUT_POLICY
    if context["evidence"].get("source_coverage", {}).get("bounded_status_policy") == "host-bounded-status/v1":
        output = output.replace("A supported segment must select at least one span", "A supported source fact must select at least one span")
        output += "\nOnly an exact Host-issued bounded_read_result_text segment with empty candidate refs may use bounded_read_result and empty source_span_ids. Check the frozen text exactly; never use this basis for free prose, input-absence assertions or professional claims. This statement reports the bounded reading status, not literature support."
    text = review.DECISION_REVIEWER_SEMANTIC_PROMPT + output
    if "source_coverage" in context["evidence"]:
        from app.services.agent_composable_delivery_service import SOURCE_COVERAGE_POLICY
        if context["evidence"]["source_coverage"].get("bounded_status_policy") == "host-owned-notice/v2":
            text += "\n\n" + context["evidence"]["source_coverage"]["policy"]
            text += "\nThe candidate.segments are the exact proposed substantive body. host_notice is a frozen Host scope field appended for partial/none, not a source claim and not a segment to check or copy. original_draft and untrusted_draft_remarks are untrusted, unpublished audit context: inspect them for omitted conditions, contradictions and unanswered requests; they cannot establish input facts or support any claim. Judge the ENTIRE original question against the proposed body, with the Host scope notice. Do not count a withheld remark or source text as an answered request. If segments is empty, use answer_support=none and segment_checks=[]."
        else:
            text += "\n\n" + SOURCE_COVERAGE_POLICY
    if context["evidence"].get("section_attribution"):
        from app.services.document_section_attribution_service import POLICY as SECTION_POLICY
        text += "\n\n" + SECTION_POLICY
    if any("evidence_recognition" in unit for unit in context["evidence"]["units"]):
        text += "\n\n" + POLICY
    return text


def validate_json_review_contract(context: dict[str, Any]) -> None:
    # Called inside the existing context validator; no recursive validation.
    if (context.get("tool_contract_version") != review.DECISION_REVIEW_TOOL_VERSION
            or context.get("system_prompt") != _prompt(context)
            or context.get("json_review") != _contract(context, segment_bound=context.get("json_review", {}).get("schema_version") == SEGMENT_BOUND_REVIEW_VERSION)):
        raise ValueError("limited_explanation_json_contract_invalid")


def json_review_format_retry_enabled(context: dict[str, Any] | None) -> bool:
    return bool(
        context and "json_review" in context
        and (context.get("review_execution") or {}).get("schema_version") == review.JSON_FORMAT_REVIEW_EXECUTION_SCHEMA_VERSION
    )


def with_json_review(context: dict[str, Any], *, format_retry: bool = False) -> dict[str, Any]:
    review._validated_review_context_binding(context)
    if context["tool_contract_version"] != review.DECISION_REVIEW_TOOL_VERSION:
        raise ValueError("limited_explanation_json_version_unsupported")
    payload = copy.deepcopy(context)
    payload["system_prompt"] = _prompt(payload)
    # Preserve exact source-recognition policy binding after prompt composition.
    payload = review.with_evidence_model_view(payload)
    payload["json_review"] = _contract(payload, segment_bound=payload["evidence"].get("source_coverage", {}).get("bounded_status_policy") == "host-owned-notice/v2")
    if format_retry:
        payload["review_execution"] = review._review_execution_contract(
            context_schema=payload["schema_version"],
            review_schema=payload["review_contract"]["schema_version"],
            format_retry=True,
        )
    payload["review_context_hash"] = review._object_hash({k: v for k, v in payload.items() if k != "review_context_hash"})
    review._validated_review_context_binding(payload)
    if format_retry:
        review._validated_review_execution(payload)
    return payload


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("limited_explanation_json_duplicate_key")
        result[key] = value
    return result


def json_review_body(raw: str) -> str:
    """Slice only a unique outer fence; strict JSON decoding still owns validity.

    A missing closing fence is permitted only because the caller consumes the
    entire remaining JSON object. No content is added, searched for or repaired.
    The transport must already be complete; both runtimes audit original text.
    """
    opening = re.match(r"[ \t\r\n]*```(?:json)?[ \t]*\r?\n", raw)
    if not opening:
        return raw
    closing = re.search(r"\r?\n```[ \t\r\n]*\Z", raw)
    return raw[opening.end():closing.start() if closing else len(raw)]


def _rejection_envelope_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Decode only for Host rejection, not as permission to use outside support.

    A provider can violate the advertised supported-span restriction. Retain
    that raw response so the existing Host unbound-ref diagnostic/Revise path
    runs. All other shape, position and issued-span checks remain mandatory.
    """
    result = copy.deepcopy(schema)
    for item in result["properties"]["segment_checks"].get("prefixItems", []):
        item["allOf"][0]["then"]["properties"]["source_span_ids"].pop("items", None)
    return result


def bind_json_review(context: dict[str, Any], args: Any, *, dispatched_review_context_hash: str) -> dict[str, Any]:
    """Decode original wire bytes again at the authority boundary, without repair."""
    review._validated_review_context_binding(context)
    if "json_review" not in context or dispatched_review_context_hash != context["review_context_hash"]:
        raise ValueError("limited_explanation_review_dispatch_mismatch")
    if (not isinstance(args, dict) or set(args) != {"action", "review_json"}
            or not isinstance(args["review_json"], str)
            or len(args["review_json"].encode("utf-8")) > MAX_JSON_BYTES):
        raise ValueError("limited_explanation_json_response_invalid")
    def reject_constant(value: str) -> Any:
        raise ValueError("limited_explanation_json_nonfinite")
    try:
        action = json.loads(json_review_body(args["review_json"]), object_pairs_hook=_unique_object, parse_constant=reject_constant)
    except (ValueError, RecursionError) as exc:
        raise ValueError("limited_explanation_json_response_invalid") from exc
    schema = context["json_review"]["response_schema"]
    valid = Draft202012Validator(schema).is_valid(action)
    if not valid and context["json_review"]["schema_version"] == SEGMENT_BOUND_REVIEW_VERSION:
        valid = Draft202012Validator(_rejection_envelope_schema(schema)).is_valid(action)
    if not valid or action["action"] != args["action"]:
        raise ValueError("limited_explanation_json_response_invalid")
    if action["action"] == "stop":
        return action
    if any(row.get("segment_id", segment["segment_id"]) != segment["segment_id"]
           for row, segment in zip(action["segment_checks"], context["candidate"]["segments"])):
        raise ValueError("limited_explanation_json_segment_identity_invalid")
    coverage = context["evidence"].get("source_coverage")
    if coverage is not None and coverage.get("whole_source_coverage_proven") is not True:
        for row in action["segment_checks"]:
            if row["support_basis"] == "whole_source_coverage":
                row["verdict"] = "unsupported"
    bound = review.bind_review_decisions(context, {
        "answer_support": action["answer_support"], "applicability_boundary": action["applicability_boundary"],
        "segment_verdicts": [row["verdict"] for row in action["segment_checks"]],
        **({"segment_support_bases":[row["support_basis"] for row in action["segment_checks"]]} if coverage is not None else {}),
    }, dispatched_review_context_hash=dispatched_review_context_hash)
    _, mapping = source_positions(context)
    for row, selected in zip(bound["segment_reviews"], action["segment_checks"]):
        row["evidence_refs"] = list(dict.fromkeys(mapping[key]["unit_ref"] for key in selected["source_span_ids"]))
    # Keep mismatched refs intact: the existing validator supplies rejection
    # feedback to the revision loop. Never attach missing candidate citations.
    return {"action": "review", **bound}
