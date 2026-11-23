"""Versioned, lossless presentation of existing Host-owned evidence.

No aliases, evidence selection, authorization, or publication decisions live here.
The version is frozen in the document context; historical contexts stay unchanged.
"""
import copy
from typing import Any

VERSION = "document-evidence-presentation/v1"
VERIFIED_TEXT_VERSION = "document-evidence-presentation/v2"
CURRENT_VERSION = "document-evidence-presentation/v3"
CONTEXT_KEY = "evidence_presentation_version"
SECTION_POLICY = (
    "section_context is the canonical unit's organizational path, not an additional "
    "read or citable unit. Use it to distinguish a subsection's scope from adjacent "
    "recommendations. A heading's additional claims require their own Read and refs. "
    "Preserve conditions that materially qualify the requested answer; do not treat "
    "separate follow-up situations as exhaustive exceptions, or include every read "
    "unit and research background merely because it is related."
)
_REFERENCE_RULES = (
    "evidence_refs selects exact units[].unit_ref values only. read_ref and "
    "window_read_ref are navigation capabilities, never evidence refs. Never change "
    "a sha256: navigation prefix to unit: or otherwise derive an evidence ref. "
)
_REFERENCE_NAVIGATION = (
    "If a preview supplies a needed claim, Read its handle first, then select the "
    "returned unit_ref. "
)
_INVALID_REFERENCE_RULE = "Invalid refs are rejected, never guessed or repaired."
REFERENCE_POLICY = _REFERENCE_RULES + _REFERENCE_NAVIGATION + _INVALID_REFERENCE_RULE


def enabled(context: dict[str, Any]) -> bool:
    version = context.get(CONTEXT_KEY)
    if version is not None and version not in {VERSION, VERIFIED_TEXT_VERSION, CURRENT_VERSION}:
        raise ValueError("document_evidence_presentation_version_invalid")
    return version in {VERSION, VERIFIED_TEXT_VERSION, CURRENT_VERSION}


def section_context(unit: dict[str, Any]) -> dict[str, Any]:
    # Read constructs this identity from the frozen canonical projection; Review
    # re-reads and compares the ENTIRE identity before accepting its result.
    path = (unit.get("source_identity") or {}).get("section_path_json", [])
    if not isinstance(path, list) or any(not isinstance(item, str) for item in path):
        raise ValueError("document_evidence_section_path_invalid")
    return {"role": "organization_only_not_citable", "path": copy.deepcopy(path)}


def compact_source_coverage(payload: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(payload)
    coverage = result.get("source_coverage")
    sources = coverage.get("sources") if isinstance(coverage, dict) else None
    if not isinstance(sources, list):
        return result
    availability = result.get("source_availability")
    summary = coverage.get("unread_sources_summary")
    if isinstance(availability, list) and isinstance(summary, dict):
        # A Host coverage summary replaces unread per-document metadata. Match
        # by identity before the usual redundancy check, not by list position.
        by_id = {item["doc_id"]: item for item in availability}
        visible_ids = {source["doc_id"] for source in sources}
        unread = [item for item in availability if item["doc_id"] not in visible_ids]
        if (len(by_id) == len(availability)
                and len(unread) == summary.get("source_count")
                and all(sum(int(item.get(key) or 0) for item in unread) == summary.get(key)
                        for key in ("projected_unit_count", "excluded_unit_count", "unresolved_projected_unit_count"))
                and all(source["doc_id"] in by_id for source in sources)):
            availability = [by_id[source["doc_id"]] for source in sources]
    if (isinstance(availability, list) and len(availability) == len(sources)
            and all(isinstance(a, dict) and isinstance(s, dict)
                    and all(k in s and s[k] == v for k, v in a.items())
                    for a, s in zip(availability, sources))):
        # Record exact keys for the retained details; unread details, if any,
        # are represented solely by the Host summary above.
        result["source_availability_projection"] = {
            "from": "source_coverage.sources", "keys": [list(a) for a in availability]}
        del result["source_availability"]
    instructions = [s.get("instruction") for s in sources if isinstance(s, dict)]
    if (len(instructions) == len(sources) and len(sources) > 1
            and isinstance(instructions[0], str) and instructions[0]
            and all(value == instructions[0] for value in instructions)):
        coverage["shared_source_instruction"] = instructions[0]
        for source in sources:
            del source["instruction"]
            source["instruction_ref"] = "source_coverage.shared_source_instruction"
    return result


def generator_view(
    payload: dict[str, Any], version: str = VERSION, *, navigation_allowed: bool = True,
) -> dict[str, Any]:
    result = compact_source_coverage(payload)
    result[CONTEXT_KEY] = version
    result["section_context_policy"] = SECTION_POLICY
    result["evidence_reference_policy"] = (
        REFERENCE_POLICY if navigation_allowed else _REFERENCE_RULES + _INVALID_REFERENCE_RULE
    )
    if version in {VERIFIED_TEXT_VERSION, CURRENT_VERSION}:
        result["section_context_policy"] = (
            VERIFIED_TEXT_POLICY if navigation_allowed else _VERIFIED_TEXT_SCOPE + _VERIFIED_TEXT_FACTS
        )
    units = result.get("units") or []
    if version in {VERIFIED_TEXT_VERSION, CURRENT_VERSION}:
        for unit in units:
            unit.pop("section_context", None)
    policies = [unit["recognition_policy"] for unit in units if "recognition_policy" in unit]
    if len(policies) > 1 and all(policy == policies[0] for policy in policies):
        result["table_recognition_policy"] = policies[0]
        for unit in units:
            if "recognition_policy" in unit:
                del unit["recognition_policy"]
                unit["recognition_policy_ref"] = "table_recognition_policy"
    return result


_VERIFIED_TEXT_SCOPE = (
    "Only formally Read, source-verified units supply evidence text. Organization paths "
    "are retained by the Host and omitted here: their headings are not implicitly read. "
)
_VERIFIED_TEXT_NAVIGATION = (
    "Use normal navigation and Read to obtain a canonical heading or verified complete "
    "reading unit when necessary context is missing, then cite its actual unit_ref. "
)
_VERIFIED_TEXT_FACTS = (
    "Never infer scope or conditions from a child paragraph alone. A fully read heading "
    "and verified table context remain legitimate evidence. Preserve materially relevant "
    "conditions; independent follow-up recommendations are not exhaustive prerequisites."
)
VERIFIED_TEXT_POLICY = _VERIFIED_TEXT_SCOPE + _VERIFIED_TEXT_NAVIGATION + _VERIFIED_TEXT_FACTS

SEGMENT_REVIEW_POLICY = (
    "For each frozen segment, resolve ONLY that segment's evidence_refs to the supplied "
    "units and check every clause against those texts (including their verified table "
    "or reading-unit context). Do not pool another segment's citations. A correct fact "
    "elsewhere in the workset cannot repair this segment's binding. First assess this "
    "per-segment support; separately compare the entire candidate against the ORIGINAL "
    "user_question, including every question and controversy, not just the candidate's "
    "chosen topics. Unread necessary evidence is a remaining gap, not a compression loss. "
    "Finally distinguish an explicit negative fact in the cited source from a statement "
    "about what this limited search did not establish. Positive general recommendations "
    "alone never establish document-wide or knowledge-base-wide absence of a subgroup "
    "recommendation. Mixed positive and absence clauses must both pass. Use the existing "
    "verdict, answer_support and segment_support_bases fields; do not rewrite the candidate."
)
