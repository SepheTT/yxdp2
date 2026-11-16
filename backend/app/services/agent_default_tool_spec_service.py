"""Python-owned ToolSpecs for the hidden ``default_agent_v1`` profile.

The schemas are projected from the existing tool-runtime catalogs.  This file
only adds transport metadata (owner, timeout, replay and effect ceiling); it
does not duplicate tool executors or their authorization rules.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Iterable

from app.core.config import get_settings
from app.services.deep_agent_tool_runtime_service import build_sandbox_tool_catalog
from app.services.tool_runtime.network_tools import build_network_tool_catalog
from app.services.tool_runtime.orchestration_tools import build_orchestration_tool_catalog
from app.services.tool_runtime.rich_artifact_tools import build_rich_artifact_tool_catalog
from app.services.tool_runtime.search_skill_kb_tool import SEARCH_SKILL_KB_SCHEMA
from app.services.tool_runtime.task_tools import build_task_tool_catalog


NODE_LOCAL_TOOLS = frozenset({"task_create", "task_update", "task_list", "task_get"})
DOCUMENT_VISUAL_PAGE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "document_read_visual_page",
        "description": (
            "Look at the original page's figure or table in this session's fixed document. "
            "Use for requests such as 看第 N 页图/表. Include the page number and the complete "
            "visual question in question. The Host publishes the original vision answer with "
            "verified openable sources; this completes the turn. Text-only questions use document_source_quote."
        ),
        "parameters": {
            "type": "object", "additionalProperties": False,
            "required": ["question", "kind"],
            "properties": {
                "question": {"type": "string", "minLength": 1, "maxLength": 1200},
                "kind": {"type": "string", "enum": ["flow", "table"]},
            },
        },
    },
}
# A process crash can happen after these tools changed a workspace/child run
# but before PostgreSQL received the terminal receipt.  The existing executors
# do not accept an invocation id as an idempotency key, so replay is unsafe.
NEVER_REPLAY_TOOLS = frozenset({"write_file", "create_rich_artifact", "execute_command", "run_skill"})
ARTIFACT_WRITE_TOOLS = frozenset({
    "write_file", "execute_command", "create_rich_artifact",
    "run_skill",
})


CONTROLLED_DOCUMENT_SOURCE_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "document_source_quote",
        "description": (
            "Read the one Host-bound document and either select complete issued "
            "paragraph units for controlled publication or stop. Query must be first."
        ),
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["query", "find", "open", "select", "stop"],
                },
                "literal_keyword": {"type": "string", "maxLength": 200},
                "unit_refs": {
                    "type": "array",
                    "maxItems": 4,
                    "uniqueItems": True,
                    "items": {"type": "string", "minLength": 1},
                },
            },
        },
    },
}


CONTROLLED_BOUNDED_READING_SCHEMA: dict[str, Any] = deepcopy(
    CONTROLLED_DOCUMENT_SOURCE_SCHEMA
)
CONTROLLED_BOUNDED_READING_SCHEMA["function"]["description"] = (
    "Read the one Host-bound document through bounded Query, repeatable literal "
    "Find, exact Open, or sequential cursor Open; select only complete units "
    "actually delivered in this run, or stop. Query must be first."
)
CONTROLLED_BOUNDED_READING_SCHEMA["function"]["parameters"]["properties"][
    "cursor_ref"
] = {"type": "string", "minLength": 1, "maxLength": 96}

CONTROLLED_SELF_REVIEW_EXPLANATION_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "document_source_quote",
        "description": (
            "One sequential Host-bound document action. Call exactly once per response. "
            "query starts; find uses literal_keyword; open uses open_refs or cursor_ref; "
            "select uses select_refs; explain submits non-public plain-text segments with "
            "read evidence refs; review assesses the exact frozen candidate; stop ends safely."
        ),
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["query", "find", "open", "select", "explain", "review", "stop"],
                    "description": "Choose exactly one action from Host allowed_actions.",
                },
                "literal_keyword": {
                    "type": "string", "maxLength": 200,
                    "description": "Find only: one literal string to locate in the bound document. Layout whitespace differences are tolerated; other characters are not rewritten. Matches are navigation only: Read the issued handle before citing its original source.",
                },
                "open_refs": {
                    "type": "array", "maxItems": 4, "uniqueItems": True,
                    "items": {"type": "string", "minLength": 1},
                    "description": "Open only: exact navigation refs issued by Find; never use for Select.",
                },
                "select_refs": {
                    "type": "array", "maxItems": 4, "uniqueItems": True,
                    "items": {"type": "string", "minLength": 1},
                    "description": "Select only: complete unit refs already delivered to the model.",
                },
                "cursor_ref": {
                    "type": "string", "minLength": 1, "maxLength": 96,
                    "description": "Open only: one current Host-issued sequential reading cursor.",
                },
                "explanation_segments": {
                    "type": "array", "minItems": 1, "maxItems": 6,
                    "description": "Explain only: plain-text claims; never source text, title, Markdown or source-card fields.",
                    "items": {
                        "type": "object", "additionalProperties": False,
                        "required": ["text", "evidence_refs"],
                        "properties": {
                            "text": {"type": "string", "minLength": 1, "maxLength": 1200},
                            "evidence_refs": {
                                "type": "array", "minItems": 1, "maxItems": 4,
                                "uniqueItems": True,
                                "items": {"type": "string", "minLength": 1},
                            },
                        },
                    },
                },
                "candidate_hash": {
                    "type": "string", "pattern": "^sha256:[0-9a-f]{64}$",
                    "description": "Review only: exact Host-issued frozen explanation candidate hash.",
                },
                "coverage": {
                    "type": "string", "enum": ["complete", "partial", "unsupported", "unknown"],
                    "description": "Review only: whether the cited source fully supports the requested limited answer.",
                },
                "segment_reviews": {
                    "type": "array", "minItems": 1, "maxItems": 6,
                    "description": "Review only: one ordered verdict for every frozen segment.",
                    "items": {
                        "type": "object", "additionalProperties": False,
                        "required": ["segment_id", "verdict", "evidence_refs"],
                        "properties": {
                            "segment_id": {"type": "string", "pattern": "^segment-[1-6]$"},
                            "verdict": {"type": "string", "enum": ["supported", "unsupported", "conflict", "unknown"]},
                            "evidence_refs": {
                                "type": "array", "maxItems": 4, "uniqueItems": True,
                                "items": {"type": "string", "minLength": 1},
                            },
                        },
                    },
                },
            },
        },
    },
}


CONTROLLED_LIMITED_EXPLANATION_SCHEMA: dict[str, Any] = deepcopy(
    CONTROLLED_SELF_REVIEW_EXPLANATION_SCHEMA
)
_limited_function = CONTROLLED_LIMITED_EXPLANATION_SCHEMA["function"]
_limited_function["description"] = (
    "One sequential Host-bound document action. Query/Find/Open read; Select "
    "publishes complete units; Explain proposes a frozen candidate; an isolated "
    "review context may Review or Stop; one rejected review may permit Revise."
)
_limited_properties = _limited_function["parameters"]["properties"]
_limited_properties["action"]["enum"] = [
    "query", "find", "open", "select", "explain", "review", "revise", "stop"
]
_limited_properties["evidence_hash"] = {
    "type": "string", "pattern": "^sha256:[0-9a-f]{64}$",
    "description": "Review only: exact Host-issued authoritative evidence-object hash.",
}
_limited_properties["support_assessment"] = {
    "type": "string",
    "enum": ["complete", "partial", "unsupported", "conflict", "unknown"],
}
_limited_properties["task_completeness"] = {
    "type": "string",
    "enum": ["complete", "partial", "not_answered", "unknown"],
}
_limited_properties["applicability_boundary"] = {
    "type": "string",
    "enum": [
        "within_source_scope", "overreaches_source_scope", "not_applicable", "unknown"
    ],
}


# v7 deliberately gives the generator one unambiguous read locator.  The Host
# owns the opaque handle -> exact-hit/cursor mapping; the model can neither
# submit both locator kinds nor see reviewer-only verdict fields.
CONTROLLED_UNIFIED_READ_SCHEMA: dict[str, Any] = deepcopy(
    CONTROLLED_LIMITED_EXPLANATION_SCHEMA
)
_unified_function = CONTROLLED_UNIFIED_READ_SCHEMA["function"]
_unified_function["description"] = (
    "One sequential Host-bound evidence action. Query starts; Find uses one "
    "literal_keyword; Read uses exactly one Host-issued read_ref; Select uses "
    "complete delivered select_refs; Explain/Revise submit non-public segments; "
    "Stop ends safely. Reviewer fields are available only in the isolated review context."
)
_unified_properties = _unified_function["parameters"]["properties"]
_unified_properties["action"]["enum"] = [
    "query", "find", "read", "select", "explain", "revise", "stop"
]
_unified_properties["literal_keyword"]["description"] = (
    "Find only: one literal keyword to locate source text in the frozen authorized scope, "
    "including documents missed by Query. When incomplete.find_continuation_available is true, repeat the "
    "same keyword for the next unseen matches. Matches are navigation previews; use Read for complete evidence."
)
for _review_or_legacy_field in (
    "open_refs", "cursor_ref", "candidate_hash", "coverage", "evidence_hash",
    "support_assessment", "task_completeness", "applicability_boundary",
    "segment_reviews",
):
    _unified_properties.pop(_review_or_legacy_field, None)
_unified_properties["read_ref"] = {
    "type": "string",
    "minLength": 1,
    "maxLength": 128,
    "description": "Read only: exactly one opaque locator previously issued by the Host in this run.",
}
_unified_properties["evidence_gap"] = {
    "type": "string",
    "minLength": 1,
    "maxLength": 400,
    "description": (
        "Find/Read only in the current short-path contract: the concrete unresolved "
        "evidence gap this read is intended to close. It never proves sufficiency."
    ),
}
_unified_properties["base_candidate_hash"] = {
    "type": "string",
    "pattern": "^sha256:[0-9a-f]{64}$",
    "description": "Revise only: exact rejected candidate frozen by the Host.",
}
_unified_properties["segment_revisions"] = {
    "type": "array",
    "minItems": 1,
    "maxItems": 6,
    "description": "Revise only: replace or delete named rejected segments; unchanged segments stay frozen.",
    "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["segment_id", "operation"],
        "properties": {
            "segment_id": {"type": "string", "pattern": "^segment-[1-6]$"},
            "operation": {"type": "string", "enum": ["replace", "delete"]},
            "text": {"type": "string", "minLength": 1, "maxLength": 1200},
            "evidence_refs": {
                "type": "array", "minItems": 1, "maxItems": 4,
                "uniqueItems": True,
                "items": {"type": "string", "minLength": 1},
            },
        },
    },
}

# Pi validates returned tool calls against the tool schema installed in the
# harness, not the request-local schema sent to the provider.  The isolated
# reviewer therefore needs an executor-only superset that accepts its sealed
# ``review`` action.  Node projects this back to CONTROLLED_UNIFIED_READ_SCHEMA
# before every generator request, so reviewer-only fields never become part of
# the generator's model-visible contract.
CONTROLLED_UNIFIED_READ_EXECUTOR_SCHEMA: dict[str, Any] = deepcopy(
    CONTROLLED_UNIFIED_READ_SCHEMA
)
_unified_executor_properties = CONTROLLED_UNIFIED_READ_EXECUTOR_SCHEMA[
    "function"
]["parameters"]["properties"]
CONTROLLED_UNIFIED_READ_EXECUTOR_SCHEMA["function"]["parameters"]["properties"][
    "action"
]["enum"].append("review")
for _review_field in (
    "candidate_hash", "evidence_hash", "support_assessment",
    "task_completeness", "applicability_boundary", "segment_reviews",
):
    _unified_executor_properties[_review_field] = deepcopy(
        _limited_properties[_review_field]
    )

COMPOSABLE_QFO_EXECUTOR_SCHEMA: dict[str, Any] = deepcopy(
    CONTROLLED_UNIFIED_READ_EXECUTOR_SCHEMA
)
_composable_function = COMPOSABLE_QFO_EXECUTOR_SCHEMA["function"]
_composable_function["parameters"]["properties"]["table_route_exit"] = {
    "type": "object", "additionalProperties": False, "required": ["reason", "detail"],
    "properties": {"reason": {"type":"string", "enum":["not_applicable", "needs_clarification"]},
                   "detail": {"type":"string", "minLength":1, "maxLength":400}},
    "description": "Exit the Host table-plan stage when the operation cannot faithfully answer the question. Ordinary Q&A resumes; this is not Stop. Describe the concrete mismatch or ambiguity, never invent a filtering value."}
_composable_function["parameters"]["properties"]["table_filter"] = {
    "type": "object", "additionalProperties": False,
    "required": ["unit_ref", "column", "equals", "output_column"],
    "description": "Explain alternative to explanation_segments for a single already located table: the Host reads its complete bounded rows, filters one exact raw column value, and constructs the INITIAL list with each row's own citations for normal Review. Do not supply rewritten list prose. Use only when this operation answers the user's question; complex interpretation stays on the normal path.",
    "properties": {k: {"type": "string", "minLength": 1, "maxLength": 256, "description": d}
                   for k,d in {
                       "unit_ref": "Issued complete table-row unit identifying the exact table/version.",
                       "column": "Exact source column header, not a synonym.",
                       "equals": "Exact nonempty raw cell value; blank is not a negative.",
                       "output_column": "Exact source column header containing the requested item names."
                   }.items()},
}
_composable_function["parameters"]["properties"]["explanation_segments"]["items"]["properties"]["evidence_refs"]["minItems"] = 0
_composable_function["parameters"]["properties"]["segment_verdicts"] = {
    "type": "array", "minItems": 1, "maxItems": 6,
    "items": {"type": "string", "enum": ["supported", "unsupported", "conflict", "unknown"]},
}
# Executor-only optional feedback: request-local v23 has the descriptive shape;
# Python discards bad diagnostics without losing an otherwise valid rejection.
# Old contracts still reject this field and generator projection excludes it.
_composable_function["parameters"]["properties"]["diagnostics"] = {}
_composable_function["parameters"]["properties"]["review_json"] = {
    "type": "string", "maxLength": 65536,
    "description": "Host-only carrier for a complete isolated JSON review; never a generator argument.",
}
_composable_function["parameters"]["properties"]["segment_updates"] = {
    "type": "array", "minItems": 1, "maxItems": 6,
    "description": (
        "Revise only: replace text and/or the complete evidence_refs list of named current segments. "
        "Omitted fields and segments stay byte-for-byte unchanged. Supply this OR complete explanation_segments, "
        "never both. The Host rebuilds and reviews the entire candidate; this is not approval."
    ),
    "items": {
        "type": "object", "additionalProperties": False, "required": ["segment_id"],
        "anyOf": [{"required": ["text"]}, {"required": ["evidence_refs"]}],
        "properties": {
            "segment_id": {"type": "string", "pattern": "^segment-[1-6]$"},
            "text": {"type": "string", "minLength": 1, "maxLength": 1200},
            "evidence_refs": {"type": "array", "minItems": 1, "maxItems": 4, "uniqueItems": True,
                              "items": {"type": "string", "minLength": 1}},
        },
    },
}
_composable_function["description"] = (
    "Read the current Host-authorized knowledge-base scope inside an ordinary Chat turn. "
    "Query starts or restarts one local evidence task; Find and Read continue it; Select, "
    "Explain/Review, and Stop complete only that evidence task so other Chat or Skill work may continue. "
    "With relevant source units already delivered, use Explain to submit explanation_segments with text "
    "and evidence_refs copied verbatim from each supporting unit's unit_ref. Do not end with ordinary "
    "source-answer prose before source verification and publication. For candidate_ref_not_issued, correct "
    "invalid_refs in the same candidate and resubmit Explain (Revise after a rejected review); do not Query "
    "just to repair identifiers. Keep unsupported gaps as 本轮未核实."
)
_composable_function["parameters"]["properties"]["query_text"] = {
    "type": "string",
    "minLength": 1,
    "maxLength": 1200,
    "description": "Query only: current evidence search. Rephrasing retains the current task's budget. After a completed task, a separate task requires an exact disjoint complete clause from the original user request. Omit to use the full request; reuse read evidence without searching again.",
}
_composable_properties = _composable_function["parameters"]["properties"]
_composable_properties["request_part"] = {
    "type": "string", "minLength": 1, "maxLength": 1200,
    "description": "v24 Query/Explain only: optional exact complete clause from the original user request identifying an independent requested deliverable. Fill only when starting a new independent clause task; omit when continuing the current task. After local completion, only a previously unstarted disjoint clause can get its own bounded task. Use Explain with existing unit refs to reuse evidence without retrieval. Never invent or paraphrase this field.",
}
_composable_properties["segment_support_bases"] = {
    "type":"array", "minItems":1, "maxItems":6,
    "items":{"type":"string","enum":["source_text","bounded_read_result","whole_source_coverage"]},
    "description":"v24 Review only: one source-coverage basis per candidate segment, in original order.",
}
_composable_properties["answer_support"] = {
    "type": "string", "enum": ["direct", "partial", "none", "unknown"],
    "description": "Review only: whether the candidate actually answers the current question, not merely describes the reading scope.",
}
_composable_properties["action"]["enum"].append("completion_review")
_composable_properties["completion_token"] = {
    "type": "string",
    "minLength": 32,
    "maxLength": 131_072,
    "description": "Completion review only: the exact opaque Host token from the isolated preflight context.",
}
COMPOSABLE_COMPLETION_REQUIREMENTS = (
    "not_required", "publication_only", "required", "uncertain",
)
_composable_properties["evidence_requirement"] = {
    "type": "string",
    # Executor superset: the request-local preflight still restricts this by
    # version. Pi validates here before Python can verify the signed decision.
    "enum": list(COMPOSABLE_COMPLETION_REQUIREMENTS),
    "description": (
        "Completion review only: whether any user-visible candidate claim or requested "
        "subtask still depends on authorized source evidence not represented by a Host publication."
    ),
}
_composable_properties["delivery_coverage"] = {
    "type": "string", "enum": ["complete", "partial", "undetermined"],
    "description": "v24 completion review only: coverage of ALL requested deliverables by the exact bound publications plus allowed ordinary result. A direct local answer is not proof of whole-request completion.",
}
_composable_properties["boundary_decision"] = {
    "type": "string", "enum": ["deliver", "continue", "uncertain"],
    "description": "Versioned Host parent boundary only; never a generator argument.",
}
_composable_properties["continuation"] = {
    "type": "object", "additionalProperties": False,
    "required": ["kind", "request_quote", "required_result_refs"],
    "properties": {
        "kind": {"type": "string", "enum": ["none", "ordinary_text", "evidence", "skill"]},
        "request_quote": {"type": "string"},
        "required_result_refs": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
    },
}


def _catalog_schemas(*, include_web_search: bool) -> list[dict[str, Any]]:
    catalogs = [
        build_task_tool_catalog(),
        build_sandbox_tool_catalog(),
        build_rich_artifact_tool_catalog(),
        build_orchestration_tool_catalog(),
        build_network_tool_catalog(web_search_enabled=include_web_search),
    ]
    schemas: list[dict[str, Any]] = [SEARCH_SKILL_KB_SCHEMA]
    for catalog in catalogs:
        schemas.extend(builder.schema for builder in catalog.values())
    return schemas


def _timeout_ms(name: str) -> int:
    settings = get_settings()
    if name == "document_read_visual_page":
        return 180_000
    if name == "run_skill":
        # The worker still clamps this against the immutable invocation
        # deadline and its own ARQ timeout.  V1's contract ceiling is 30 min;
        # the existing two-hour general-run janitor is a recovery backstop, not
        # an interactive tool deadline.
        return 1_800_000
    if name in {"read_file", "write_file", "list_files", "execute_command", "create_rich_artifact"}:
        return min(1_800_000, max(1_000, int(settings.sandbox_timeout_seconds) * 1_000))
    return 30_000


def _max_effect(name: str) -> str:
    if name in ARTIFACT_WRITE_TOOLS:
        return "artifact_write"
    if name in {"task_create", "task_update"}:
        return "draft_write"
    return "read"


def _descriptor(schema: dict[str, Any]) -> dict[str, Any]:
    function = schema.get("function") if isinstance(schema, dict) else None
    if not isinstance(function, dict):
        raise ValueError("agent_default_tool_schema_invalid")
    name = str(function.get("name") or "").strip()
    description = str(function.get("description") or "").strip()
    parameters = function.get("parameters")
    if not name or not description or not isinstance(parameters, dict):
        raise ValueError("agent_default_tool_schema_invalid")
    owner = "node" if name in NODE_LOCAL_TOOLS else "python"
    return {
        "name": name,
        "label": name.replace("_", " "),
        "description": description,
        "parameters": deepcopy(parameters),
        "owner": owner,
        "execution_mode": "immediate" if owner == "node" else "async_job",
        "timeout_ms": _timeout_ms(name),
        "replay_policy": "never" if name in NEVER_REPLAY_TOOLS else "safe",
        "max_effect": _max_effect(name),
    }


def controlled_document_source_tool_spec(
    controlled_contract: dict[str, Any] | None = None,
    *,
    composable: bool = False,
) -> dict[str, Any]:
    from app.services.agent_controlled_excerpt_contract_service import (
        controlled_contract_policy,
    )

    if composable:
        schema = COMPOSABLE_QFO_EXECUTOR_SCHEMA
    elif controlled_contract is None:
        schema = CONTROLLED_DOCUMENT_SOURCE_SCHEMA
    else:
        policy = controlled_contract_policy(
            controlled_contract.get("contract_version")
        )
        schema = (
            CONTROLLED_UNIFIED_READ_EXECUTOR_SCHEMA
            if policy.get("unified_read_ref")
            else CONTROLLED_LIMITED_EXPLANATION_SCHEMA
            if policy.get("isolated_reviewer_context")
            else CONTROLLED_SELF_REVIEW_EXPLANATION_SCHEMA
            if policy.get("limited_explanation")
            else CONTROLLED_BOUNDED_READING_SCHEMA
            if policy["continuable_reading"]
            else CONTROLLED_DOCUMENT_SOURCE_SCHEMA
        )
    return _descriptor(schema)


def get_default_agent_tool_specs(
    *,
    include_web_search: bool | None = None,
    controlled_contract: dict[str, Any] | None = None,
    composable_qfo: bool = False,
    fixed_document: bool = False,
    material_prepare: bool = False,
) -> list[dict[str, Any]]:
    """Return the stable, sorted execution-profile ToolSpec projection."""

    if material_prepare:
        from app.services.agent_material_prepare_policy import DISCOVERY_TOOLS
        return sorted((_descriptor(schema) for schema in _catalog_schemas(include_web_search=False)
                       if schema['function']['name'] in DISCOVERY_TOOLS), key=lambda spec: spec['name'])

    if controlled_contract is not None:
        return [controlled_document_source_tool_spec(controlled_contract)]

    enabled = bool(getattr(get_settings(), "tool_runtime_network_tools_enabled", False))
    include_search = enabled if include_web_search is None else bool(include_web_search)
    schemas = _catalog_schemas(include_web_search=include_search)
    if fixed_document:
        if not composable_qfo:
            raise ValueError("document_composable_runtime_unavailable")
        # Same native executor; this entry cannot grant a second reading scope
        # through web, sandbox or child tools. Ordinary Chat is unchanged.
        schemas = [s for s in schemas if s["function"]["name"] in NODE_LOCAL_TOOLS]
    if composable_qfo:
        schemas = [
            schema for schema in schemas
            if str((schema.get("function") or {}).get("name") or "") != "search_skill_kb"
        ]
    values = [_descriptor(schema) for schema in schemas]
    if fixed_document:
        values.append(_descriptor(DOCUMENT_VISUAL_PAGE_SCHEMA))
    if composable_qfo:
        values.append(controlled_document_source_tool_spec(composable=True))
    names = [item["name"] for item in values]
    if len(names) != len(set(names)):
        raise ValueError("agent_default_tool_schema_duplicate")
    return sorted(values, key=lambda item: item["name"])


def python_owned_default_agent_tool_names(specs: Iterable[dict[str, Any]] | None = None) -> frozenset[str]:
    values = list(specs) if specs is not None else get_default_agent_tool_specs()
    return frozenset(str(item["name"]) for item in values if item.get("owner") == "python")
