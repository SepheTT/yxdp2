"""Closed node registry for ``general_workflow_v2`` (schema_version=1).

This module is the single fact source for the thirteen frozen node types.  The
validator/compiler (``general_workflow_v2_service``), the future runtime
dispatcher, the natural-language authoring tools and the frontend node palette
all project from here; none of them may re-declare a node contract.

Every entry declares exactly the fields required by the frozen contract:
``type / node_version / config_schema / input_ports / output_schema /
validator / executor / side_effect / supports_sample_test /
retryable_error_codes / trace_projection / user_label / user_description /
category``.

The registry is a compile-time closed set: no database payload, package
manifest or plugin can add another type or a new field.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from app.core.execution_settings import MAX_ITERATION_CONCURRENCY

WORKFLOW_V2_FORMAT = "general_workflow_v2"
WORKFLOW_V2_SCHEMA_VERSION = 1
WORKFLOW_V2_NODE_VERSION = 1
CATALOG_SCHEMA_VERSION = 1

# -- type system -----------------------------------------------------------
# Frozen base types.  ``list<T>`` is the only container form; there is no
# implicit conversion between any two of them.
TYPE_TEXT = "text"
TYPE_NUMBER = "number"
TYPE_BOOLEAN = "boolean"
TYPE_ENUM = "enum"
TYPE_OBJECT = "object"
TYPE_FILE = "file"
TYPE_ARTIFACT = "artifact"
TYPE_ENCOUNTER = "encounter"

BASE_TYPES: frozenset[str] = frozenset({
    TYPE_TEXT,
    TYPE_NUMBER,
    TYPE_BOOLEAN,
    TYPE_ENUM,
    TYPE_OBJECT,
    TYPE_FILE,
    TYPE_ARTIFACT,
    TYPE_ENCOUNTER,
})

# ``unknown`` is not part of the authored type vocabulary.  It is the internal
# marker for a value reached through a ``path`` segment, whose concrete type
# cannot be proven statically.
TYPE_UNKNOWN = "unknown"

# Field types a start_input form may declare.
START_FIELD_TYPES: frozenset[str] = frozenset({
    TYPE_TEXT,
    TYPE_NUMBER,
    TYPE_BOOLEAN,
    TYPE_ENUM,
    TYPE_FILE,
    "list<file>",
    TYPE_ENCOUNTER,
    "list<encounter>",
})


def list_of(element_type: str) -> str:
    return f"list<{element_type}>"


def is_list_type(value: str) -> bool:
    return isinstance(value, str) and value.startswith("list<") and value.endswith(">")


def element_type_of(value: str) -> str:
    return value[5:-1] if is_list_type(value) else TYPE_UNKNOWN


def is_declared_type(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    if value in BASE_TYPES:
        return True
    if is_list_type(value):
        return element_type_of(value) in BASE_TYPES
    return False


# -- graph vocabulary ------------------------------------------------------
CONTROL_PORT = "control"
DEFAULT_OUTPUT_PORT = "default"
ELSE_OUTPUT_PORT = "else"
CASE_PORT_PREFIX = "case:"

SIDE_EFFECT_NONE = "none"
SIDE_EFFECT_READ = "read"
SIDE_EFFECT_WRITE = "write"
SIDE_EFFECT_ORDER = (SIDE_EFFECT_NONE, SIDE_EFFECT_READ, SIDE_EFFECT_WRITE)

ERROR_POLICY_MODES: frozenset[str] = frozenset({"stop", "retry_then_stop"})

# Frozen graph limits (node catalog freeze §5.3 / node contract §1).
MAX_TOP_LEVEL_NODES = 20
MAX_TOP_LEVEL_EDGES = 40
MAX_ITERATION_BODY_NODES = 10
MAX_ITERATION_ITEMS = 50
MAX_NODE_EXECUTIONS = 500
MAX_VALUE_PATH_DEPTH = 8
MAX_RUN_SECONDS = 600


#: Business names for the output keys a node can produce.
#:
#: The key stays the machine contract every ``value_ref`` is written against;
#: this is only how the platform *names* that result to a person. It lives here
#: rather than in the editor so a picker can never invent a second, drifting
#: vocabulary for the same node — the frozen boundary is explicit that an
#: ordinary user never reads an output key, a node id or a runtime field.
#: The frozen ValueRef object, published as data.
#:
#: The registry already *validates* this shape; what it did not do was *state*
#: it. The authoring model was shown `kind: "value_ref"` and nothing else, so it
#: fell back to the `{{step.output}}` string it knows from other products, the
#: graph editor stored the string verbatim, and only the whole-graph validator
#: rejected it — with a message that said the shape was wrong without saying what
#: the right shape is. The model then rewrote the same string until the turn ran
#: out of budget.
#:
#: Publishing the contract here keeps one owner: the safe catalog, the model
#: context, the authoring-boundary parser and the tests all read this.
VALUE_REF_CONTRACT: dict[str, Any] = {
    "description": (
        "引用上游步骤的输出时，必须写成对象，不能写成 {{步骤.输出}} 这样的字符串模板。"
    ),
    "node_scope": {
        "shape": {"scope": "node", "node_id": "<client_ref 或平台已给出的步骤 ID>",
                   "output_key": "<上游步骤的公开输出键>", "path": []},
        "example": {"scope": "node", "node_id": "gen", "output_key": "text", "path": []},
        "rules": [
            "node_id 只能是本轮 client_ref 或平台已返回的步骤 ID，且必须是拓扑上游。",
            "output_key 只能取自该上游步骤 output_schema 里的 key。",
            f"path 是数组，用于深入取值，最深 {MAX_VALUE_PATH_DEPTH} 层；不深入时写 []。",
            "path 的字符串段是字段名，整数段是数组下标（非负）。",
        ],
    },
    "iteration_scope": {
        "shape": {"scope": "iteration", "output_key": "item", "path": []},
        "rules": [
            "只能出现在 iteration 的 body 内部。",
            "output_key 只能是 item 或 index。",
        ],
    },
    "not_a_value_ref": [
        "常量不要伪装成引用；需要常量时用该步骤 config 里的字面量字段。",
    ],
}


OUTPUT_KEY_LABELS: dict[str, str] = {
    "text": "文本内容",
    "object": "结构化结果",
    "data": "返回的数据",
    "status": "执行结果",
    "operation_record": "操作记录",
    "hits": "找到的资料",
    "source_refs": "可引用的来源",
    "used_source_refs": "实际采用的来源",
    "artifacts": "生成的文件",
    "matched_case": "命中的分支",
    "matched": "是否命中",
    "items": "条目列表",
    "item_statuses": "每条的结果",
    "first": "第一条",
    "last": "最后一条",
    "count": "条目数量",
    "values": "各步骤的结果",
    "selected_key": "采用的分支",
    "value": "采用的内容",
    "metadata": "文件信息",
    "records": "事实记录",
    "coverage": "抽取覆盖",
    "unresolved": "待处理项",
}


def output_key_label(key: str) -> str:
    """The business name for one output key, or a neutral fallback."""

    return OUTPUT_KEY_LABELS.get(str(key), "结果")


@dataclass(frozen=True)
class OutputField:
    """One publicly referenceable output of a node."""

    key: str
    type: str
    nullable: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "type": self.type,
            "nullable": self.nullable,
            "user_label": output_key_label(self.key),
        }


@dataclass(frozen=True)
class NodeSpec:
    type: str
    node_version: int
    category: str
    user_label: str
    user_description: str
    config_schema: dict[str, Any]
    input_ports: tuple[str, ...]
    output_ports: tuple[str, ...]
    output_schema: tuple[OutputField, ...]
    # How the concrete output types are derived when they are not static.
    output_resolution: str
    validator: str
    executor: str
    side_effect: str
    supports_sample_test: bool
    retryable_error_codes: tuple[str, ...]
    error_codes: tuple[str, ...]
    trace_projection: tuple[str, ...]
    # condition owns its control ports; every other type has a fixed set.
    dynamic_output_ports: bool = False
    # external_action re-derives its effect from the host operation contract.
    side_effect_from_config: bool = False
    limits: dict[str, Any] = field(default_factory=dict)

    @property
    def config_keys(self) -> frozenset[str]:
        return frozenset(self.config_schema.get("fields", {}))

    @property
    def required_config_keys(self) -> frozenset[str]:
        return frozenset(
            key
            for key, spec in self.config_schema.get("fields", {}).items()
            if spec.get("required")
        )


def _config(**fields: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "additional_fields": False, "fields": dict(fields)}


_NODE_SPECS: tuple[NodeSpec, ...] = (
    NodeSpec(
        type="start_input",
        node_version=WORKFLOW_V2_NODE_VERSION,
        category="input",
        user_label="开始",
        user_description="收集本次运行需要用户填写或上传的内容。",
        config_schema=_config(
            fields={
                "kind": "form_field_list",
                "required": True,
                "min_items": 1,
                "max_items": 20,
                "item_fields": {
                    "key": {"kind": "identifier", "required": True},
                    "label": {"kind": "text", "required": True},
                    "type": {"kind": "enum", "required": True, "options": sorted(START_FIELD_TYPES)},
                    "required": {"kind": "boolean", "required": True},
                    "description": {"kind": "text", "required": False},
                    "options": {"kind": "text_list", "required": False, "only_for_type": TYPE_ENUM},
                },
            },
        ),
        input_ports=(),
        output_ports=(DEFAULT_OUTPUT_PORT,),
        output_schema=(),
        output_resolution="start_fields",
        validator="start_input",
        executor="start_input",
        side_effect=SIDE_EFFECT_NONE,
        supports_sample_test=True,
        retryable_error_codes=(),
        error_codes=("workflow_input_invalid", "workflow_input_file_unreadable"),
        trace_projection=("field_keys", "provided_field_keys"),
        limits={"max_fields": 20},
    ),
    NodeSpec(
        type="document_extract",
        node_version=WORKFLOW_V2_NODE_VERSION,
        category="document",
        user_label="读取文档",
        user_description="读取上传的文件并取出可用文本。",
        config_schema=_config(
            file_ref={"kind": "value_ref", "required": True, "value_types": [TYPE_FILE, "list<file>"]},
            input_mode={"kind": "enum", "required": True, "options": ["single", "list"]},
        ),
        input_ports=(CONTROL_PORT,),
        output_ports=(DEFAULT_OUTPUT_PORT,),
        output_schema=(),
        output_resolution="extract_mode",
        validator="document_extract",
        executor="document_extract",
        side_effect=SIDE_EFFECT_READ,
        supports_sample_test=True,
        retryable_error_codes=(),
        error_codes=(
            "workflow_document_unreadable",
            "workflow_document_not_parsed",
            "workflow_document_extract_failed",
        ),
        trace_projection=("input_mode", "file_count", "text_length"),
        limits={"max_files": 50},
    ),
    NodeSpec(
        type="grounded_structure_extract",
        node_version=WORKFLOW_V2_NODE_VERSION,
        category="document",
        user_label="结构化事实抽取",
        user_description="从文件中提取可回查原文的结构化事实；普通知识检索不会自动触发此节点。",
        config_schema=_config(
            file_ref={"kind": "value_ref", "required": True, "value_types": [TYPE_FILE]},
            schema_ref={"kind": "opaque_ref", "required": True},
            scope={
                "kind": "enum",
                "required": True,
                "options": ["medication", "lab", "diagnosis", "guideline", "custom"],
            },
            exact_only={"kind": "boolean", "required": True, "const": True},
        ),
        input_ports=(CONTROL_PORT,),
        output_ports=(DEFAULT_OUTPUT_PORT,),
        output_schema=(
            OutputField("object", TYPE_OBJECT),
            OutputField("records", list_of(TYPE_OBJECT)),
            OutputField("source_refs", list_of(TYPE_TEXT)),
            OutputField("coverage", TYPE_OBJECT),
            OutputField("unresolved", list_of(TYPE_OBJECT)),
        ),
        output_resolution="static",
        validator="grounded_structure_extract",
        executor="grounded_structure_extract",
        side_effect=SIDE_EFFECT_READ,
        supports_sample_test=True,
        retryable_error_codes=("workflow_grounded_extraction_unavailable",),
        error_codes=(
            "workflow_grounded_extraction_invalid",
            "workflow_grounded_extraction_unavailable",
            "workflow_grounded_extraction_budget_exceeded",
            "workflow_grounded_extraction_failed",
        ),
        trace_projection=(
            "scope",
            "file_count",
            "eligible_units",
            "processed_units",
            "verified_fact_count",
            "review_required_count",
            "source_ref_count",
            "coverage_complete",
        ),
        limits={"max_files": 1, "max_chars": 80000, "max_model_calls": 20},
    ),
    NodeSpec(
        type="knowledge_retrieval",
        node_version=WORKFLOW_V2_NODE_VERSION,
        category="knowledge",
        user_label="知识检索",
        user_description="在选定的知识文档或知识集合内查找相关内容。",
        config_schema=_config(
            query_ref={"kind": "value_ref", "required": True, "value_types": [TYPE_TEXT]},
            scope_refs={
                "kind": "resource_ref_list",
                "required": True,
                "min_items": 1,
                "item_fields": {
                    "kind": {"kind": "enum", "required": True, "options": ["document", "collection"]},
                    "id": {"kind": "opaque_ref", "required": True},
                },
            },
        ),
        input_ports=(CONTROL_PORT,),
        output_ports=(DEFAULT_OUTPUT_PORT,),
        output_schema=(
            OutputField("text", TYPE_TEXT),
            OutputField("hits", list_of(TYPE_OBJECT)),
            OutputField("source_refs", list_of(TYPE_TEXT)),
        ),
        output_resolution="static",
        validator="knowledge_retrieval",
        executor="knowledge_retrieval",
        side_effect=SIDE_EFFECT_READ,
        supports_sample_test=True,
        # Only the "retrieval stack is temporarily unavailable" case is
        # transient; an actual retrieval failure is deterministic here.
        retryable_error_codes=("workflow_retrieval_unavailable",),
        error_codes=(
            "workflow_knowledge_scope_empty",
            "workflow_knowledge_unreadable",
            "workflow_knowledge_not_indexed",
            "workflow_retrieval_unavailable",
            "workflow_retrieval_failed",
        ),
        trace_projection=("scope_count", "hit_count", "source_ref_count"),
    ),
    NodeSpec(
        type="llm",
        node_version=WORKFLOW_V2_NODE_VERSION,
        category="generate",
        user_label="生成或判断",
        user_description="让模型根据上游内容生成文本或结构化结果。",
        config_schema=_config(
            prompt_template={"kind": "template_text", "required": True, "min_length": 1, "max_length": 8000},
            inputs={"kind": "value_ref_map", "required": True, "min_items": 1, "max_items": 30},
            output={
                "kind": "object",
                "required": True,
                "item_fields": {
                    "mode": {"kind": "enum", "required": True, "options": ["text", "object"]},
                    "json_schema": {"kind": "restricted_json_schema", "required": False},
                },
            },
            generation={
                "kind": "object",
                "required": True,
                "item_fields": {
                    "temperature": {"kind": "number", "required": True, "minimum": 0, "maximum": 2},
                    "max_tokens": {"kind": "integer", "required": True, "minimum": 200, "maximum": 16384},
                },
            },
        ),
        input_ports=(CONTROL_PORT,),
        output_ports=(DEFAULT_OUTPUT_PORT,),
        output_schema=(),
        output_resolution="llm_mode",
        validator="llm",
        executor="llm",
        side_effect=SIDE_EFFECT_NONE,
        supports_sample_test=True,
        retryable_error_codes=("workflow_llm_failed",),
        error_codes=(
            "workflow_llm_route_unavailable",
            "workflow_llm_failed",
            "workflow_llm_output_invalid",
            "workflow_llm_source_ref_invalid",
        ),
        trace_projection=("output_mode", "used_source_ref_count", "text_length"),
        limits={"max_prompt_chars": 8000, "max_inputs": 30, "max_schema_depth": 4, "max_schema_fields": 50},
    ),
    NodeSpec(
        type="template_transform",
        node_version=WORKFLOW_V2_NODE_VERSION,
        category="content",
        user_label="组合内容",
        user_description="把多个步骤的结果按固定模板拼成一段文本。",
        config_schema=_config(
            template={"kind": "template_text", "required": True, "min_length": 1, "max_length": 16000},
            inputs={"kind": "value_ref_map", "required": True, "min_items": 1, "max_items": 30},
        ),
        input_ports=(CONTROL_PORT,),
        output_ports=(DEFAULT_OUTPUT_PORT,),
        output_schema=(OutputField("text", TYPE_TEXT),),
        output_resolution="static",
        validator="template_transform",
        executor="template_transform",
        side_effect=SIDE_EFFECT_NONE,
        supports_sample_test=True,
        retryable_error_codes=(),
        error_codes=("workflow_template_invalid", "workflow_template_value_missing"),
        trace_projection=("variable_keys", "text_length"),
        limits={"max_template_chars": 16000},
    ),
    NodeSpec(
        type="list_operator",
        node_version=WORKFLOW_V2_NODE_VERSION,
        category="content",
        user_label="处理列表",
        user_description="对一组数据做筛选、去重、排序和截取。",
        config_schema=_config(
            list_ref={"kind": "value_ref", "required": True, "value_types": ["list<*>"]},
            filter={
                "kind": "object",
                "required": False,
                "item_fields": {
                    "path": {"kind": "value_path", "required": True},
                    "operator": {
                        "kind": "enum",
                        "required": True,
                        "options": ["exists", "equals", "not_equals", "contains", "gt", "gte", "lt", "lte"],
                    },
                    "value": {"kind": "literal", "required": False},
                },
            },
            sort={
                "kind": "object",
                "required": False,
                "item_fields": {
                    "path": {"kind": "value_path", "required": True},
                    "direction": {"kind": "enum", "required": True, "options": ["asc", "desc"]},
                },
            },
            slice={
                "kind": "object",
                "required": False,
                "item_fields": {
                    "offset": {"kind": "integer", "required": True, "minimum": 0, "maximum": 499},
                    "limit": {"kind": "integer", "required": True, "minimum": 1, "maximum": 50},
                },
            },
            unique_by={
                "kind": "object",
                "required": False,
                "item_fields": {"path": {"kind": "value_path", "required": True}},
            },
        ),
        input_ports=(CONTROL_PORT,),
        output_ports=(DEFAULT_OUTPUT_PORT,),
        output_schema=(),
        output_resolution="list_element",
        validator="list_operator",
        executor="list_operator",
        side_effect=SIDE_EFFECT_NONE,
        supports_sample_test=True,
        retryable_error_codes=(),
        error_codes=(
            "workflow_list_input_invalid",
            "workflow_list_rule_invalid",
            "workflow_list_value_missing",
        ),
        trace_projection=("input_count", "output_count"),
        limits={"max_offset": 499, "max_limit": 50},
    ),
    NodeSpec(
        type="skill",
        node_version=WORKFLOW_V2_NODE_VERSION,
        category="capability",
        user_label="调用能力",
        user_description="调用一个已发布的能力并使用它的结果。",
        config_schema=_config(
            skill_id={"kind": "opaque_ref", "required": True},
            skill_version_id={"kind": "opaque_ref", "required": False},
            input_mapping={"kind": "value_ref_map", "required": True, "min_items": 0, "max_items": 30},
            input_encoding={"kind": "encoding_map", "required": False, "max_items": 30, "options": ["json_text"]},
        ),
        input_ports=(CONTROL_PORT,),
        output_ports=(DEFAULT_OUTPUT_PORT,),
        output_schema=(
            OutputField("text", TYPE_TEXT, nullable=True),
            OutputField("object", TYPE_OBJECT, nullable=True),
            OutputField("artifacts", list_of(TYPE_ARTIFACT)),
            OutputField("source_refs", list_of(TYPE_TEXT)),
        ),
        output_resolution="static",
        validator="skill",
        executor="skill",
        # A child run is scheduled like a read: its own external writes are
        # protected by the shared invocation-key guard, not by node ordering.
        side_effect=SIDE_EFFECT_READ,
        supports_sample_test=True,
        retryable_error_codes=(),
        error_codes=(
            "workflow_skill_unavailable",
            "workflow_skill_version_drift",
            "workflow_skill_input_invalid",
            "workflow_skill_run_failed",
            "workflow_skill_source_invalid",
        ),
        trace_projection=("child_run_id", "terminal_status", "source_ref_count"),
    ),
    NodeSpec(
        type="condition",
        node_version=WORKFLOW_V2_NODE_VERSION,
        category="control",
        user_label="条件判断",
        user_description="按业务条件把流程分到不同分支。",
        config_schema=_config(
            left_ref={"kind": "value_ref", "required": True},
            cases={
                "kind": "case_list",
                "required": True,
                "min_items": 1,
                "max_items": 10,
                "item_fields": {
                    "case_id": {"kind": "identifier", "required": True},
                    "label": {"kind": "text", "required": True},
                    "operator": {
                        "kind": "enum",
                        "required": True,
                        "options": [
                            "exists", "is_empty", "equals", "not_equals",
                            "contains", "gt", "gte", "lt", "lte",
                        ],
                    },
                    "right": {"kind": "literal", "required": False},
                },
            },
            else_label={"kind": "text", "required": True},
        ),
        input_ports=(CONTROL_PORT,),
        output_ports=(ELSE_OUTPUT_PORT,),
        output_schema=(
            OutputField("matched_case", TYPE_TEXT),
            OutputField("matched", TYPE_BOOLEAN),
        ),
        output_resolution="static",
        validator="condition",
        executor="condition",
        side_effect=SIDE_EFFECT_NONE,
        supports_sample_test=True,
        retryable_error_codes=(),
        error_codes=(
            "workflow_condition_input_missing",
            "workflow_condition_type_mismatch",
            "workflow_condition_invalid",
        ),
        trace_projection=("matched_case", "matched"),
        dynamic_output_ports=True,
        limits={"max_cases": 10},
    ),
    NodeSpec(
        type="merge",
        node_version=WORKFLOW_V2_NODE_VERSION,
        category="control",
        user_label="汇总分支",
        user_description="把多个分支或多个独立步骤的结果汇到一起。",
        config_schema=_config(
            mode={"kind": "enum", "required": True, "options": ["first_active", "wait_all"]},
            inputs={
                "kind": "merge_input_list",
                "required": True,
                "min_items": 2,
                "max_items": 10,
                "item_fields": {
                    "key": {"kind": "identifier", "required": True},
                    "value_ref": {"kind": "value_ref", "required": True},
                },
            },
        ),
        input_ports=(CONTROL_PORT,),
        output_ports=(DEFAULT_OUTPUT_PORT,),
        output_schema=(),
        output_resolution="merge_mode",
        validator="merge",
        executor="merge",
        side_effect=SIDE_EFFECT_NONE,
        supports_sample_test=True,
        retryable_error_codes=(),
        error_codes=(
            "workflow_merge_invalid",
            "workflow_merge_no_active_input",
            "workflow_merge_multiple_active_inputs",
            "workflow_merge_upstream_failed",
        ),
        trace_projection=("mode", "selected_key"),
        limits={"max_inputs": 10},
    ),
    NodeSpec(
        type="iteration",
        node_version=WORKFLOW_V2_NODE_VERSION,
        category="control",
        user_label="逐项处理",
        user_description="对列表中的每一项执行同一组步骤。",
        config_schema=_config(
            items_ref={"kind": "value_ref", "required": True, "value_types": ["list<*>"]},
            max_concurrency={
                "kind": "integer",
                "required": True,
                "minimum": 1,
                "maximum": MAX_ITERATION_CONCURRENCY,
            },
            body={
                "kind": "sub_graph",
                "required": True,
                "item_fields": {
                    "nodes": {"kind": "node_list", "required": True, "min_items": 1, "max_items": MAX_ITERATION_BODY_NODES},
                    "edges": {"kind": "edge_list", "required": True},
                    "output_ref": {"kind": "value_ref", "required": True},
                },
            },
        ),
        input_ports=(CONTROL_PORT,),
        output_ports=(DEFAULT_OUTPUT_PORT,),
        output_schema=(),
        output_resolution="iteration_element",
        validator="iteration",
        executor="iteration",
        # The effective effect is the strongest effect inside the body; see
        # ``resolve_side_effect``.
        side_effect=SIDE_EFFECT_NONE,
        supports_sample_test=True,
        retryable_error_codes=(),
        error_codes=(
            "workflow_iteration_input_invalid",
            "workflow_iteration_limit_exceeded",
            "workflow_iteration_body_invalid",
            "workflow_iteration_item_failed",
        ),
        trace_projection=("item_count", "failed_index"),
        limits={
            "max_items": MAX_ITERATION_ITEMS,
            "max_concurrency": MAX_ITERATION_CONCURRENCY,
            "max_body_nodes": MAX_ITERATION_BODY_NODES,
        },
    ),
    NodeSpec(
        type="external_action",
        node_version=WORKFLOW_V2_NODE_VERSION,
        category="external",
        user_label="获取外部数据或写入外部系统",
        user_description="调用信息中心配置好的外部系统操作。",
        config_schema=_config(
            connection_id={"kind": "opaque_ref", "required": True},
            operation_id={"kind": "opaque_ref", "required": True},
            effect={"kind": "enum", "required": True, "options": [SIDE_EFFECT_READ, SIDE_EFFECT_WRITE]},
            input_mapping={"kind": "value_ref_map", "required": True, "min_items": 0, "max_items": 30},
        ),
        input_ports=(CONTROL_PORT,),
        output_ports=(DEFAULT_OUTPUT_PORT,),
        output_schema=(
            OutputField("data", TYPE_OBJECT),
            OutputField("status", TYPE_TEXT),
            OutputField("operation_record", TYPE_OBJECT),
        ),
        output_resolution="static",
        validator="external_action",
        executor="external_action",
        side_effect=SIDE_EFFECT_WRITE,
        side_effect_from_config=True,
        supports_sample_test=True,
        # Reads are not auto-retried in this version and writes are strictly
        # single-shot.  The stable error codes come from the shared
        # ``ExternalOperationResult`` contract owned by M2, so this node does
        # not declare a private network error vocabulary.
        retryable_error_codes=(),
        error_codes=(),
        trace_projection=("connection_display_name", "operation_display_name", "effect", "status"),
    ),
    NodeSpec(
        type="output",
        node_version=WORKFLOW_V2_NODE_VERSION,
        category="output",
        user_label="输出",
        user_description="决定这个流程最终返回什么内容。",
        config_schema=_config(
            fields={
                "kind": "output_field_list",
                "required": True,
                "min_items": 1,
                "max_items": 20,
                "item_fields": {
                    "key": {"kind": "identifier", "required": True},
                    "label": {"kind": "text", "required": True},
                    "value_ref": {"kind": "value_ref", "required": True},
                    "primary": {"kind": "boolean", "required": True},
                    "nullable": {"kind": "boolean", "required": True},
                },
            },
        ),
        input_ports=(CONTROL_PORT,),
        output_ports=(),
        output_schema=(),
        output_resolution="static",
        validator="output",
        executor="output",
        side_effect=SIDE_EFFECT_NONE,
        supports_sample_test=False,
        retryable_error_codes=(),
        error_codes=(
            "workflow_output_missing",
            "workflow_output_type_invalid",
            "workflow_output_source_invalid",
        ),
        trace_projection=("field_keys", "primary_key", "source_ref_count"),
        limits={"max_fields": 20},
    ),
)


_NODE_SPECS += tuple(NodeSpec(
    type=kind, node_version=1, category=category, user_label=label,
    user_description=description, config_schema=_config(**fields),
    input_ports=(CONTROL_PORT,), output_ports=(DEFAULT_OUTPUT_PORT,),
    output_schema=outputs, output_resolution="static", validator=kind, executor=kind,
    side_effect=effect, supports_sample_test=True, retryable_error_codes=(),
    error_codes=("workflow_table_input_invalid", "workflow_table_freeze_drift"),
    trace_projection=("item_count",),
) for kind, category, label, description, fields, outputs, effect in (
    ("table_prepare", "material", "表格输入与分组", "读取用户表格，按确认的列对应和分组键准备对象。",
     {"file_ref": {"kind": "value_ref", "required": True},
      "mapping_ref": {"kind": "value_ref", "required": True},
      "mode": {"kind": "string", "required": False}},
     (OutputField("items", "list<object>"), OutputField("preview", TYPE_OBJECT)), SIDE_EFFECT_READ),
    ("table_review_result", "transform", "展示子结果", "转换子 skill 已核验的结果供页面和导出展示。",
     {"prescription_ref": {"kind": "value_ref", "required": True},
      "result_ref": {"kind": "value_ref", "required": True},
      "review_mode": {"kind": "string", "required": False},
      "result_format": {"kind": "object", "required": False},
      "mode": {"kind": "string", "required": False}},
     (OutputField("object", TYPE_OBJECT),), SIDE_EFFECT_NONE),
))

_NODE_SPECS += tuple(NodeSpec(
    type=kind, node_version=1, category='material', user_label=label,
    user_description=label, config_schema=_config(**fields),
    input_ports=(CONTROL_PORT,), output_ports=(DEFAULT_OUTPUT_PORT,), output_schema=outputs,
    output_resolution='static', validator=kind, executor=kind, side_effect=SIDE_EFFECT_READ,
    supports_sample_test=True, retryable_error_codes=(), error_codes=('document_section_identity_drift',),
    trace_projection=('item_count',),
) for kind,label,fields,outputs in (
    ('document_prepare','准备文档章节对象',{},(OutputField('items','list<object>'),)),
    ('document_merge','汇总章节整理表格',{'items_ref':{'kind':'value_ref','required':True}},(OutputField('object',TYPE_OBJECT),)),
))

# Forms can display both table host gates. Legacy fixed compositions remain
# view-only; the editor entry owner checks their mode before granting editing.
FORM_EDITABLE_NODE_TYPES = frozenset(spec.type for spec in _NODE_SPECS)

NODE_SPECS: dict[str, NodeSpec] = {spec.type: spec for spec in _NODE_SPECS}
NODE_TYPES: frozenset[str] = frozenset(NODE_SPECS)
# Types that may never appear inside an iteration body (node contract §2.10).
ITERATION_FORBIDDEN_TYPES: frozenset[str] = frozenset(
    {"start_input", "output", "iteration", "grounded_structure_extract", "table_prepare", "document_prepare", "document_merge"}
)


def get_node_spec(node_type: Any) -> NodeSpec | None:
    return NODE_SPECS.get(node_type) if isinstance(node_type, str) else None


def resolve_side_effect(node: dict[str, Any]) -> str:
    """Effective side effect of a concrete node instance.

    ``external_action`` carries its effect in config (the host re-derives it
    from the operation contract before execution); ``iteration`` inherits the
    strongest effect present in its body.
    """
    spec = get_node_spec((node or {}).get("type"))
    if spec is None:
        return SIDE_EFFECT_WRITE
    config = node.get("config") if isinstance(node.get("config"), dict) else {}
    if spec.side_effect_from_config:
        effect = str(config.get("effect") or "")
        return effect if effect in {SIDE_EFFECT_READ, SIDE_EFFECT_WRITE} else SIDE_EFFECT_WRITE
    if spec.type == "iteration":
        body = config.get("body") if isinstance(config.get("body"), dict) else {}
        nodes = body.get("nodes") if isinstance(body.get("nodes"), list) else []
        strongest = SIDE_EFFECT_NONE
        for child in nodes:
            if not isinstance(child, dict):
                continue
            candidate = resolve_side_effect(child)
            if SIDE_EFFECT_ORDER.index(candidate) > SIDE_EFFECT_ORDER.index(strongest):
                strongest = candidate
        return strongest
    return spec.side_effect


# Execution contracts remain available for immutable historical versions.
AUTHORABLE_NODE_TYPES = frozenset({
    'start_input', 'document_extract', 'skill', 'table_prepare', 'iteration',
    'condition', 'list_operator', 'template_transform', 'merge',
    'table_review_result', 'document_prepare', 'document_merge', 'output',
})


def authoring_node_issues(definition):
    """Recursive write-boundary gate; runtime validation remains compatible."""
    issues = []
    def visit(nodes):
        for node in nodes if isinstance(nodes, list) else []:
            if not isinstance(node, dict):
                continue
            kind, config = node.get('type'), node.get('config') or {}
            reason = None
            if kind not in AUTHORABLE_NODE_TYPES:
                reason = '新流程仅组合已有 skill；判断、检索和外部操作请放入 skill。'
            elif kind == 'table_prepare' and config.get('mode') != 'user_table_review/v1':
                reason = '新流程请使用通用表格输入与分组。'
            elif kind == 'table_review_result' and (config.get('mode') != 'user_table_review/v1' or config.get('review_mode') != 'call_skill'):
                reason = '新表格流程仅展示子 skill 已核验的结果。'
            if reason:
                issues.append((str(node.get('id') or ''), reason))
            if kind == 'iteration':
                visit((config.get('body') or {}).get('nodes'))
    visit((definition or {}).get('nodes'))
    return issues


def build_safe_node_catalog() -> dict[str, Any]:
    """Member-safe projection of the registry.

    Validator hooks, executor keys and any other host-internal identifier are
    intentionally absent: the frontend only needs labels, ports, the config
    schema and the stable error vocabulary.
    """
    nodes = []
    for spec in _NODE_SPECS:
        nodes.append({
            "type": spec.type,
            "node_version": spec.node_version,
            "selectable": spec.type in AUTHORABLE_NODE_TYPES,
            "category": spec.category,
            "user_label": spec.user_label,
            "user_description": spec.user_description,
            "config_schema": spec.config_schema,
            "input_ports": list(spec.input_ports),
            "output_ports": list(spec.output_ports),
            "dynamic_output_ports": spec.dynamic_output_ports,
            "output_schema": [item.as_dict() for item in spec.output_schema],
            "output_resolution": spec.output_resolution,
            # Business names for the keys a *dynamically* resolved output can
            # produce, so the editor names them the same way the platform does
            # without keeping its own copy of the vocabulary.
            "output_key_labels": dict(OUTPUT_KEY_LABELS),
            "side_effect": spec.side_effect,
            "side_effect_from_config": spec.side_effect_from_config,
            "supports_sample_test": spec.supports_sample_test,
            "retryable_error_codes": list(spec.retryable_error_codes),
            "error_codes": list(spec.error_codes),
            "limits": dict(spec.limits),
        })
    return {
        "format": WORKFLOW_V2_FORMAT,
        "schema_version": WORKFLOW_V2_SCHEMA_VERSION,
        "catalog_schema_version": CATALOG_SCHEMA_VERSION,
        "types": sorted(BASE_TYPES) + ["list<T>"],
        "graph_limits": {
            "max_nodes": MAX_TOP_LEVEL_NODES,
            "max_edges": MAX_TOP_LEVEL_EDGES,
            "max_iteration_body_nodes": MAX_ITERATION_BODY_NODES,
            "max_iteration_items": MAX_ITERATION_ITEMS,
            "max_iteration_concurrency": MAX_ITERATION_CONCURRENCY,
            "max_node_executions": MAX_NODE_EXECUTIONS,
            "max_value_path_depth": MAX_VALUE_PATH_DEPTH,
            "max_run_seconds": MAX_RUN_SECONDS,
        },
        "error_policy_modes": sorted(ERROR_POLICY_MODES),
        # Published once, next to the schemas that reference it: every
        # `kind: "value_ref"` / `"value_ref_map"` slot below is filled with this
        # object. Without it the schema names a kind whose shape appears nowhere.
        "value_ref_contract": copy.deepcopy(VALUE_REF_CONTRACT),
        "nodes": nodes,
    }
