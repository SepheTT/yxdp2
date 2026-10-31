from __future__ import annotations

import unittest
from copy import deepcopy
from typing import Any
from unittest.mock import MagicMock, patch

from app.services.general_workflow_v2_service import (
    DependencyUnavailable,
    WorkflowV2Conflict,
    WorkflowV2Error,
    autosave_workflow_v2_draft,
    compute_draft_etag_hash,
    compute_execution_definition_hash,
    compute_input_schema_hash,
    normalize_workflow_v2_definition,
    validate_general_workflow_v2_definition,
    validate_restricted_json_schema,
    workflow_v2_hashes,
)


# -- builders --------------------------------------------------------------
def node(node_id: str, node_type: str, config: dict, **kwargs: Any) -> dict:
    return {
        "id": node_id,
        "type": node_type,
        "node_version": kwargs.get("node_version", 1),
        "label": kwargs.get("label", node_id),
        "position": kwargs.get("position", {"x": 0, "y": 0}),
        "config": config,
        "error_policy": kwargs.get("error_policy", {"mode": "stop", "max_attempts": 1}),
    }


def edge(edge_id: str, source: str, target: str, port: str = "default") -> dict:
    return {
        "id": edge_id,
        "source": source,
        "source_port": port,
        "target": target,
        "target_port": "control",
    }


def ref(node_id: str, output_key: str, path: list | None = None) -> dict:
    return {"scope": "node", "node_id": node_id, "output_key": output_key, "path": path or []}


def iteration_ref(output_key: str, path: list | None = None) -> dict:
    return {"scope": "iteration", "output_key": output_key, "path": path or []}


def graph(nodes: list[dict], edges: list[dict]) -> dict:
    return {
        "format": "general_workflow_v2",
        "schema_version": 1,
        "nodes": nodes,
        "edges": edges,
        "frozen_dependencies": None,
    }


def start_node(node_id: str = "start", fields: list | None = None) -> dict:
    return node(node_id, "start_input", {
        "fields": fields
        or [{"key": "question", "label": "问题", "type": "text", "required": True, "description": ""}],
    })


def output_node(value_ref: dict, node_id: str = "out") -> dict:
    return node(node_id, "output", {
        "fields": [
            {"key": "answer", "label": "回答", "value_ref": value_ref, "primary": True, "nullable": False},
        ],
    })


def llm_config(inputs: dict, mode: str = "text", schema: Any = None) -> dict:
    template = "请回答" + "".join(f"{{{{{key}}}}}" for key in inputs)
    return {
        "prompt_template": template,
        "inputs": inputs,
        "output": {"mode": mode, "json_schema": schema},
        "generation": {"temperature": 0.2, "max_tokens": 2048},
    }


def linear_graph(middle: dict, output_ref: dict, extra_nodes: list | None = None) -> dict:
    """start → <middle> → out, plus optional already-wired extra nodes."""
    nodes = [start_node(), middle, output_node(output_ref)]
    edges = [edge("e1", "start", middle["id"]), edge("e2", middle["id"], "out")]
    for item in extra_nodes or []:
        nodes.insert(-1, item)
    return graph(nodes, edges)


def body_chain(prefix: str, count: int) -> tuple[list[dict], list[dict], str]:
    nodes = [node(f"{prefix}_1", "llm", llm_config({"item": iteration_ref("item")}))]
    edges = []
    for index in range(2, count + 1):
        nodes.append(node(f"{prefix}_{index}", "llm", llm_config({"prev": ref(f"{prefix}_{index - 1}", "text")})))
        edges.append(edge(f"{prefix}_e{index}", f"{prefix}_{index - 1}", f"{prefix}_{index}"))
    return nodes, edges, f"{prefix}_{count}"


def full_graph() -> dict:
    """One graph exercising all twelve node types."""
    body_nodes, body_edges, body_last = body_chain("body", 1)
    nodes = [
        start_node(fields=[
            {"key": "question", "label": "问题", "type": "text", "required": True, "description": ""},
            {"key": "files", "label": "附件", "type": "list<file>", "required": False, "description": ""},
        ]),
        node("extract", "document_extract", {"file_ref": ref("start", "files"), "input_mode": "list"}),
        node("list_step", "list_operator", {
            "list_ref": ref("extract", "items"),
            "slice": {"offset": 0, "limit": 10},
        }),
        node("iter", "iteration", {
            "items_ref": ref("list_step", "items"),
            "max_concurrency": 2,
            "body": {
                "nodes": body_nodes,
                "edges": body_edges,
                "output_ref": ref(body_last, "text"),
            },
        }),
        node("kb", "knowledge_retrieval", {
            "query_ref": ref("start", "question"),
            "scope_refs": [{"kind": "document", "id": "doc-1"}],
        }),
        node("gen", "llm", llm_config(
            {"context": ref("kb", "text"), "question": ref("start", "question")},
            mode="object",
            schema={
                "type": "object",
                "properties": {"risk": {"type": "string", "enum": ["high", "low"]}},
                "required": ["risk"],
            },
        )),
        node("cond", "condition", {
            "left_ref": ref("gen", "object", ["risk"]),
            "cases": [{"case_id": "high", "label": "高风险", "operator": "equals", "right": "high"}],
            "else_label": "其他",
        }),
        node("high_step", "template_transform", {
            "template": "风险：{{risk}}",
            "inputs": {"risk": ref("gen", "object", ["risk"])},
        }),
        node("ext", "external_action", {
            "connection_id": "conn-1",
            "operation_id": "op-1",
            "effect": "read",
            "input_mapping": {"patient_id": ref("start", "question")},
        }),
        node("merge1", "merge", {
            "mode": "first_active",
            "inputs": [
                {"key": "high", "value_ref": ref("high_step", "text")},
                {"key": "other", "value_ref": ref("ext", "status")},
            ],
        }),
        node("skill_step", "skill", {
            "skill_id": "child-1",
            "input_mapping": {"input": ref("merge1", "value")},
        }),
        node("merge2", "merge", {
            "mode": "wait_all",
            "inputs": [
                {"key": "batch", "value_ref": ref("iter", "items")},
                {"key": "answer", "value_ref": ref("skill_step", "text")},
            ],
        }),
        node("out", "output", {
            "fields": [
                {
                    "key": "answer",
                    "label": "回答",
                    "value_ref": ref("merge2", "values", ["answer"]),
                    "primary": True,
                    "nullable": False,
                },
                {
                    "key": "batch",
                    "label": "逐项结果",
                    "value_ref": ref("merge2", "values", ["batch"]),
                    "primary": False,
                    "nullable": True,
                },
            ],
        }),
    ]
    edges = [
        edge("e1", "start", "extract"),
        edge("e2", "extract", "list_step"),
        edge("e3", "list_step", "iter"),
        edge("e4", "start", "kb"),
        edge("e5", "kb", "gen"),
        edge("e6", "gen", "cond"),
        edge("e7", "cond", "high_step", "case:high"),
        edge("e8", "cond", "ext", "else"),
        edge("e9", "high_step", "merge1"),
        edge("e10", "ext", "merge1"),
        edge("e11", "merge1", "skill_step"),
        edge("e12", "skill_step", "merge2"),
        edge("e13", "iter", "merge2"),
        edge("e14", "merge2", "out"),
    ]
    return graph(nodes, edges)


def validate(definition: dict, **kwargs: Any):
    return validate_general_workflow_v2_definition(
        None,
        workflow_definition=definition,
        user_id="user-1",
        is_admin=False,
        **kwargs,
    )


def codes(issues) -> list[str]:
    return [item.code for item in issues]


class StubResolver:
    def __init__(self, *, external_available: bool = False) -> None:
        self.external_available = external_available

    def resolve_skill(self, *, node_id: str, skill_id: str) -> dict:
        return {
            "skill_id": skill_id,
            "skill_version_id": "ver-1",
            "version_label": "v1",
            "input_schema": {"fields": [{"key": "input", "required": True}]},
        }

    def resolve_knowledge_scope(self, *, node_id: str, scope_refs: list[dict]) -> dict:
        return {
            "scope_refs": scope_refs,
            "resolved_doc_ids": ["doc-1"],
            "display": [{"doc_id": "doc-1", "doc_title": "指南"}],
        }

    def resolve_model_route(self, *, node_id: str) -> dict:
        return {"task_name": "general_task", "capability": "chat"}

    def resolve_external_operation(self, *, node_id: str, connection_id: str, operation_id: str, effect: str) -> dict:
        if not self.external_available:
            raise DependencyUnavailable("external_operation_resolver_unavailable", "not wired yet")
        return {"connection_id": connection_id, "operation_id": operation_id, "effect": effect}


# -- happy path ------------------------------------------------------------
class TestHappyPath(unittest.TestCase):
    def test_llm_token_budget_accepts_16384_and_keeps_integer_boundaries(self) -> None:
        for budget in (200, 4096, 8192, 16384, 199, 16385, True, 16384.0):
            with self.subTest(budget=budget):
                config = llm_config({'question': ref('start', 'question')})
                config['generation']['max_tokens'] = budget
                definition = linear_graph(node('gen', 'llm', config), ref('gen', 'text'))
                status, issues, _ = validate(definition)
                if type(budget) is int and 200 <= budget <= 16384:
                    self.assertEqual((status, codes(issues)), ('pass', []))
                else:
                    self.assertEqual(status, 'error')
                    self.assertIn('workflow_node_invalid', codes(issues))

    def test_full_twelve_node_graph_validates(self) -> None:
        status, issues, normalized = validate(full_graph())
        self.assertEqual((status, codes(issues)), ("pass", []))
        self.assertEqual(normalized["format"], "general_workflow_v2")
        self.assertIsNone(normalized["frozen_dependencies"])

    def test_normalize_fills_only_documented_defaults(self) -> None:
        raw = {
            "format": "general_workflow_v2",
            "nodes": [{"id": "start", "type": "start_input", "node_version": 1, "config": {"fields": []}}],
        }
        normalized = normalize_workflow_v2_definition(raw)
        self.assertEqual(normalized["schema_version"], 1)
        self.assertEqual(normalized["edges"], [])
        self.assertIsNone(normalized["frozen_dependencies"])
        self.assertEqual(normalized["nodes"][0]["error_policy"], {"mode": "stop", "max_attempts": 1})
        self.assertEqual(normalized["nodes"][0]["position"], {"x": 0, "y": 0})
        self.assertEqual(normalized["nodes"][0]["label"], "")

    def test_normalize_does_not_invent_node_version(self) -> None:
        definition = graph([{"id": "start", "type": "start_input", "config": {"fields": []}}], [])
        status, issues, _ = validate(definition)
        self.assertEqual(status, "error")
        self.assertIn("workflow_node_invalid", codes(issues))


# -- minimal legal config per node ----------------------------------------
class TestMinimalLegalConfigPerNode(unittest.TestCase):
    """Every node type must validate with its smallest legal configuration."""

    def _assert_pass(self, definition: dict) -> None:
        status, issues, _ = validate(definition)
        self.assertEqual((status, codes(issues)), ("pass", []))

    def test_start_input_and_output(self) -> None:
        definition = graph(
            [start_node(), output_node(ref("start", "question"))],
            [edge("e1", "start", "out")],
        )
        self._assert_pass(definition)

    def test_document_extract_single(self) -> None:
        start = start_node(fields=[{"key": "file", "label": "文件", "type": "file", "required": True, "description": ""}])
        middle = node("extract", "document_extract", {"file_ref": ref("start", "file"), "input_mode": "single"})
        definition = graph(
            [start, middle, output_node(ref("extract", "text"))],
            [edge("e1", "start", "extract"), edge("e2", "extract", "out")],
        )
        self._assert_pass(definition)

    def test_knowledge_retrieval(self) -> None:
        middle = node("kb", "knowledge_retrieval", {
            "query_ref": ref("start", "question"),
            "scope_refs": [{"kind": "collection", "id": "col-1"}],
        })
        self._assert_pass(linear_graph(middle, ref("kb", "text")))

    def test_llm_text_mode(self) -> None:
        middle = node("gen", "llm", llm_config({"question": ref("start", "question")}))
        self._assert_pass(linear_graph(middle, ref("gen", "text")))

    def test_template_transform(self) -> None:
        middle = node("tpl", "template_transform", {
            "template": "问题：{{question}}",
            "inputs": {"question": ref("start", "question")},
        })
        self._assert_pass(linear_graph(middle, ref("tpl", "text")))

    def test_list_operator(self) -> None:
        start = start_node(fields=[{"key": "files", "label": "附件", "type": "list<file>", "required": True, "description": ""}])
        middle = node("list_step", "list_operator", {
            "list_ref": ref("start", "files"),
            "slice": {"offset": 0, "limit": 10},
        })
        definition = graph(
            [start, middle, output_node(ref("list_step", "count"))],
            [edge("e1", "start", "list_step"), edge("e2", "list_step", "out")],
        )
        self._assert_pass(definition)

    def test_skill(self) -> None:
        middle = node("child", "skill", {
            "skill_id": "child-1",
            "input_mapping": {"input": ref("start", "question")},
        })
        self._assert_pass(linear_graph(middle, ref("child", "text")))

    def test_condition_with_merge(self) -> None:
        definition = graph(
            [
                start_node(),
                node("cond", "condition", {
                    "left_ref": ref("start", "question"),
                    "cases": [{"case_id": "hit", "label": "命中", "operator": "equals", "right": "yes"}],
                    "else_label": "其他",
                }),
                node("a", "template_transform", {"template": "A{{q}}", "inputs": {"q": ref("start", "question")}}),
                node("b", "template_transform", {"template": "B{{q}}", "inputs": {"q": ref("start", "question")}}),
                node("m", "merge", {
                    "mode": "first_active",
                    "inputs": [
                        {"key": "a", "value_ref": ref("a", "text")},
                        {"key": "b", "value_ref": ref("b", "text")},
                    ],
                }),
                output_node(ref("m", "value")),
            ],
            [
                edge("e1", "start", "cond"),
                edge("e2", "cond", "a", "case:hit"),
                edge("e3", "cond", "b", "else"),
                edge("e4", "a", "m"),
                edge("e5", "b", "m"),
                edge("e6", "m", "out"),
            ],
        )
        self._assert_pass(definition)

    def test_iteration(self) -> None:
        start = start_node(fields=[{"key": "files", "label": "附件", "type": "list<file>", "required": True, "description": ""}])
        body_nodes, body_edges, last = body_chain("b", 2)
        middle = node("iter", "iteration", {
            "items_ref": ref("start", "files"),
            "max_concurrency": 1,
            "body": {"nodes": body_nodes, "edges": body_edges, "output_ref": ref(last, "text")},
        })
        definition = graph(
            [start, middle, output_node(ref("iter", "items"))],
            [edge("e1", "start", "iter"), edge("e2", "iter", "out")],
        )
        self._assert_pass(definition)

    def test_external_action_read(self) -> None:
        middle = node("ext", "external_action", {
            "connection_id": "conn-1",
            "operation_id": "op-1",
            "effect": "read",
            "input_mapping": {"patient_id": ref("start", "question")},
        })
        self._assert_pass(linear_graph(middle, ref("ext", "status")))


# -- representative invalid config per node -------------------------------
class TestInvalidConfigPerNode(unittest.TestCase):
    def _codes(self, definition: dict) -> list[str]:
        status, issues, _ = validate(definition)
        self.assertEqual(status, "error")
        return codes(issues)

    def test_start_input_rejects_duplicate_and_unsupported_field_types(self) -> None:
        definition = graph(
            [
                start_node(fields=[
                    {"key": "a", "label": "A", "type": "artifact", "required": True, "description": ""},
                    {"key": "a", "label": "A", "type": "text", "required": True, "description": ""},
                ]),
                output_node(ref("start", "a")),
            ],
            [edge("e1", "start", "out")],
        )
        self.assertIn("workflow_input_invalid", self._codes(definition))

    def test_start_input_enum_requires_options(self) -> None:
        definition = graph(
            [
                start_node(fields=[{"key": "a", "label": "A", "type": "enum", "required": True, "description": "", "options": []}]),
                output_node(ref("start", "a")),
            ],
            [edge("e1", "start", "out")],
        )
        self.assertIn("workflow_input_invalid", self._codes(definition))

    def test_document_extract_list_mode_rejects_a_single_file(self) -> None:
        start = start_node(fields=[{"key": "file", "label": "文件", "type": "file", "required": True, "description": ""}])
        middle = node("extract", "document_extract", {"file_ref": ref("start", "file"), "input_mode": "list"})
        definition = graph(
            [start, middle, output_node(ref("extract", "items"))],
            [edge("e1", "start", "extract"), edge("e2", "extract", "out")],
        )
        self.assertIn("workflow_type_mismatch", self._codes(definition))

    def test_knowledge_retrieval_rejects_an_empty_scope(self) -> None:
        middle = node("kb", "knowledge_retrieval", {"query_ref": ref("start", "question"), "scope_refs": []})
        self.assertIn("workflow_knowledge_scope_empty", self._codes(linear_graph(middle, ref("kb", "text"))))

    def test_knowledge_retrieval_rejects_unknown_scope_kinds(self) -> None:
        middle = node("kb", "knowledge_retrieval", {
            "query_ref": ref("start", "question"),
            "scope_refs": [{"kind": "whole_library", "id": "*"}],
        })
        self.assertIn("workflow_node_invalid", self._codes(linear_graph(middle, ref("kb", "text"))))

    def test_llm_rejects_a_template_variable_without_an_input(self) -> None:
        config = llm_config({"question": ref("start", "question")})
        config["prompt_template"] = "回答 {{question}} 和 {{missing}}"
        self.assertIn("workflow_node_invalid", self._codes(linear_graph(node("gen", "llm", config), ref("gen", "text"))))

    def test_llm_object_mode_rejects_a_schema_outside_the_allowed_subset(self) -> None:
        config = llm_config(
            {"question": ref("start", "question")},
            mode="object",
            schema={"type": "object", "properties": {"a": {"$ref": "#/x"}}, "required": ["a"]},
        )
        self.assertIn("workflow_llm_output_invalid", self._codes(linear_graph(node("gen", "llm", config), ref("gen", "object"))))

    def test_llm_rejects_an_out_of_range_temperature(self) -> None:
        config = llm_config({"question": ref("start", "question")})
        config["generation"]["temperature"] = 3
        self.assertIn("workflow_node_invalid", self._codes(linear_graph(node("gen", "llm", config), ref("gen", "text"))))

    def test_template_transform_rejects_an_unused_input(self) -> None:
        middle = node("tpl", "template_transform", {
            "template": "固定文本",
            "inputs": {"question": ref("start", "question")},
        })
        self.assertIn("workflow_template_invalid", self._codes(linear_graph(middle, ref("tpl", "text"))))

    def test_list_operator_requires_at_least_one_rule(self) -> None:
        start = start_node(fields=[{"key": "files", "label": "附件", "type": "list<file>", "required": True, "description": ""}])
        middle = node("list_step", "list_operator", {"list_ref": ref("start", "files")})
        definition = graph(
            [start, middle, output_node(ref("list_step", "count"))],
            [edge("e1", "start", "list_step"), edge("e2", "list_step", "out")],
        )
        self.assertIn("workflow_list_rule_invalid", self._codes(definition))

    def test_list_operator_rejects_an_exists_filter_with_a_value(self) -> None:
        start = start_node(fields=[{"key": "files", "label": "附件", "type": "list<file>", "required": True, "description": ""}])
        middle = node("list_step", "list_operator", {
            "list_ref": ref("start", "files"),
            "filter": {"path": ["name"], "operator": "exists", "value": "x"},
        })
        definition = graph(
            [start, middle, output_node(ref("list_step", "count"))],
            [edge("e1", "start", "list_step"), edge("e2", "list_step", "out")],
        )
        self.assertIn("workflow_list_rule_invalid", self._codes(definition))

    def test_list_operator_rejects_a_non_list_input(self) -> None:
        middle = node("list_step", "list_operator", {
            "list_ref": ref("start", "question"),
            "slice": {"offset": 0, "limit": 5},
        })
        self.assertIn("workflow_list_input_invalid", self._codes(linear_graph(middle, ref("list_step", "count"))))

    def test_skill_requires_a_selected_capability(self) -> None:
        middle = node("child", "skill", {"skill_id": "", "input_mapping": {}})
        self.assertIn("workflow_skill_input_invalid", self._codes(linear_graph(middle, ref("child", "text"))))

    def test_condition_rejects_a_value_ref_as_the_right_operand(self) -> None:
        definition = graph(
            [
                start_node(),
                node("cond", "condition", {
                    "left_ref": ref("start", "question"),
                    "cases": [{"case_id": "hit", "label": "命中", "operator": "equals", "right": ref("start", "question")}],
                    "else_label": "其他",
                }),
                node("a", "template_transform", {"template": "A{{q}}", "inputs": {"q": ref("start", "question")}}),
                node("b", "template_transform", {"template": "B{{q}}", "inputs": {"q": ref("start", "question")}}),
                node("m", "merge", {
                    "mode": "first_active",
                    "inputs": [
                        {"key": "a", "value_ref": ref("a", "text")},
                        {"key": "b", "value_ref": ref("b", "text")},
                    ],
                }),
                output_node(ref("m", "value")),
            ],
            [
                edge("e1", "start", "cond"),
                edge("e2", "cond", "a", "case:hit"),
                edge("e3", "cond", "b", "else"),
                edge("e4", "a", "m"),
                edge("e5", "b", "m"),
                edge("e6", "m", "out"),
            ],
        )
        self.assertIn("workflow_condition_invalid", self._codes(definition))

    def test_condition_rejects_a_numeric_operator_on_text(self) -> None:
        definition = graph(
            [
                start_node(),
                node("cond", "condition", {
                    "left_ref": ref("start", "question"),
                    "cases": [{"case_id": "hit", "label": "命中", "operator": "gt", "right": 3}],
                    "else_label": "其他",
                }),
                node("a", "template_transform", {"template": "A{{q}}", "inputs": {"q": ref("start", "question")}}),
                node("b", "template_transform", {"template": "B{{q}}", "inputs": {"q": ref("start", "question")}}),
                node("m", "merge", {
                    "mode": "first_active",
                    "inputs": [
                        {"key": "a", "value_ref": ref("a", "text")},
                        {"key": "b", "value_ref": ref("b", "text")},
                    ],
                }),
                output_node(ref("m", "value")),
            ],
            [
                edge("e1", "start", "cond"),
                edge("e2", "cond", "a", "case:hit"),
                edge("e3", "cond", "b", "else"),
                edge("e4", "a", "m"),
                edge("e5", "b", "m"),
                edge("e6", "m", "out"),
            ],
        )
        self.assertIn("workflow_condition_type_mismatch", self._codes(definition))

    def test_merge_first_active_rejects_mixed_types(self) -> None:
        start = start_node(fields=[
            {"key": "question", "label": "问题", "type": "text", "required": True, "description": ""},
            {"key": "count", "label": "数量", "type": "number", "required": True, "description": ""},
        ])
        definition = graph(
            [
                start,
                node("cond", "condition", {
                    "left_ref": ref("start", "question"),
                    "cases": [{"case_id": "hit", "label": "命中", "operator": "exists"}],
                    "else_label": "其他",
                }),
                node("a", "template_transform", {"template": "A{{q}}", "inputs": {"q": ref("start", "question")}}),
                node("b", "list_operator", {"list_ref": ref("start", "question"), "slice": {"offset": 0, "limit": 5}}),
                node("m", "merge", {
                    "mode": "first_active",
                    "inputs": [
                        {"key": "a", "value_ref": ref("a", "text")},
                        {"key": "b", "value_ref": ref("b", "count")},
                    ],
                }),
                output_node(ref("m", "value")),
            ],
            [
                edge("e1", "start", "cond"),
                edge("e2", "cond", "a", "case:hit"),
                edge("e3", "cond", "b", "else"),
                edge("e4", "a", "m"),
                edge("e5", "b", "m"),
                edge("e6", "m", "out"),
            ],
        )
        self.assertIn("workflow_merge_invalid", self._codes(definition))

    def test_external_action_rejects_an_unknown_effect(self) -> None:
        middle = node("ext", "external_action", {
            "connection_id": "conn-1",
            "operation_id": "op-1",
            "effect": "delete",
            "input_mapping": {},
        })
        self.assertIn("workflow_node_invalid", self._codes(linear_graph(middle, ref("ext", "status"))))

    def test_output_requires_exactly_one_primary_field(self) -> None:
        out = node("out", "output", {
            "fields": [
                {"key": "a", "label": "A", "value_ref": ref("start", "question"), "primary": True, "nullable": False},
                {"key": "b", "label": "B", "value_ref": ref("start", "question"), "primary": True, "nullable": False},
            ],
        })
        definition = graph([start_node(), out], [edge("e1", "start", "out")])
        self.assertIn("workflow_output_missing", self._codes(definition))


# -- fail-closed on unknown things ----------------------------------------
class TestUnknownInputsFailClosed(unittest.TestCase):
    def test_unknown_node_type_is_rejected(self) -> None:
        definition = graph(
            [start_node(), node("x", "http_request", {}), output_node(ref("start", "question"))],
            [edge("e1", "start", "x"), edge("e2", "x", "out")],
        )
        status, issues, _ = validate(definition)
        self.assertEqual(status, "error")
        self.assertIn("workflow_node_invalid", codes(issues))

    def test_unknown_node_version_is_rejected(self) -> None:
        definition = graph(
            [start_node(), output_node(ref("start", "question"), node_id="out")],
            [edge("e1", "start", "out")],
        )
        definition["nodes"][1]["node_version"] = 2
        status, issues, _ = validate(definition)
        self.assertEqual(status, "error")
        self.assertIn("workflow_node_invalid", codes(issues))

    def test_unknown_config_field_is_rejected(self) -> None:
        definition = graph(
            [start_node(), output_node(ref("start", "question"))],
            [edge("e1", "start", "out")],
        )
        definition["nodes"][0]["config"]["top_k"] = 5
        status, issues, _ = validate(definition)
        self.assertEqual(status, "error")
        self.assertIn("workflow_node_invalid", codes(issues))

    def test_unknown_node_envelope_field_is_rejected(self) -> None:
        definition = graph(
            [start_node(), output_node(ref("start", "question"))],
            [edge("e1", "start", "out")],
        )
        definition["nodes"][0]["frozen_versions"] = {}
        status, issues, _ = validate(definition)
        self.assertEqual(status, "error")
        self.assertIn("workflow_node_invalid", codes(issues))

    def test_unknown_top_level_field_and_format_are_rejected(self) -> None:
        definition = graph([start_node(), output_node(ref("start", "question"))], [edge("e1", "start", "out")])
        definition["extensions"] = {"anything": True}
        definition["format"] = "general_workflow_v1"
        status, issues, _ = validate(definition)
        self.assertEqual(status, "error")
        self.assertEqual(codes(issues).count("workflow_definition_invalid"), 2)

    def test_unknown_edge_field_is_rejected(self) -> None:
        definition = graph([start_node(), output_node(ref("start", "question"))], [edge("e1", "start", "out")])
        definition["edges"][0]["sourceHandle"] = "yes"
        status, issues, _ = validate(definition)
        self.assertEqual(status, "error")
        self.assertIn("workflow_edge_invalid", codes(issues))


# -- topology --------------------------------------------------------------
class TestTopology(unittest.TestCase):
    def _codes(self, definition: dict) -> list[str]:
        status, issues, _ = validate(definition)
        self.assertEqual(status, "error")
        return codes(issues)

    def test_exactly_one_start_and_one_output(self) -> None:
        definition = graph(
            [start_node(), start_node("start2"), output_node(ref("start", "question"))],
            [edge("e1", "start", "out"), edge("e2", "start2", "out")],
        )
        self.assertIn("workflow_graph_invalid", self._codes(definition))

    def test_cycles_are_rejected(self) -> None:
        definition = graph(
            [
                start_node(),
                node("a", "template_transform", {"template": "{{q}}", "inputs": {"q": ref("start", "question")}}),
                node("b", "template_transform", {"template": "{{q}}", "inputs": {"q": ref("start", "question")}}),
                output_node(ref("start", "question")),
            ],
            [
                edge("e1", "start", "a"),
                edge("e2", "a", "b"),
                edge("e3", "b", "a"),
                edge("e4", "b", "out"),
            ],
        )
        self.assertIn("workflow_graph_invalid", self._codes(definition))

    def test_a_plain_node_may_not_have_two_control_upstreams(self) -> None:
        definition = graph(
            [
                start_node(),
                node("a", "template_transform", {"template": "{{q}}", "inputs": {"q": ref("start", "question")}}),
                node("b", "template_transform", {"template": "{{q}}", "inputs": {"q": ref("start", "question")}}),
                node("c", "template_transform", {"template": "{{q}}", "inputs": {"q": ref("start", "question")}}),
                output_node(ref("c", "text")),
            ],
            [
                edge("e1", "start", "a"),
                edge("e2", "start", "b"),
                edge("e3", "a", "c"),
                edge("e4", "b", "c"),
                edge("e5", "c", "out"),
            ],
        )
        self.assertIn("workflow_graph_invalid", self._codes(definition))

    def test_condition_branch_ports_must_exist_and_stay_unique(self) -> None:
        definition = graph(
            [
                start_node(),
                node("cond", "condition", {
                    "left_ref": ref("start", "question"),
                    "cases": [{"case_id": "hit", "label": "命中", "operator": "exists"}],
                    "else_label": "其他",
                }),
                node("a", "template_transform", {"template": "{{q}}", "inputs": {"q": ref("start", "question")}}),
                output_node(ref("a", "text")),
            ],
            [
                edge("e1", "start", "cond"),
                edge("e2", "cond", "a", "case:unknown"),
                edge("e3", "a", "out"),
            ],
        )
        self.assertIn("workflow_edge_invalid", self._codes(definition))

    def test_merge_requires_at_least_two_upstreams(self) -> None:
        middle = node("m", "merge", {
            "mode": "wait_all",
            "inputs": [
                {"key": "a", "value_ref": ref("start", "question")},
                {"key": "b", "value_ref": ref("start", "question")},
            ],
        })
        self.assertIn("workflow_graph_invalid", codes(validate(linear_graph(middle, ref("m", "values")))[1]))

    def test_unreachable_nodes_are_rejected(self) -> None:
        definition = full_graph()
        definition["edges"] = [item for item in definition["edges"] if item["id"] != "e1"]
        self.assertIn("workflow_graph_invalid", self._codes(definition))

    def test_node_and_edge_limits(self) -> None:
        nodes = [start_node()]
        edges = []
        previous = "start"
        for index in range(1, 21):
            node_id = f"n{index}"
            nodes.append(node(node_id, "template_transform", {
                "template": "{{q}}",
                "inputs": {"q": ref("start", "question")},
            }))
            edges.append(edge(f"e{index}", previous, node_id))
            previous = node_id
        nodes.append(output_node(ref(previous, "text")))
        edges.append(edge("e_out", previous, "out"))
        self.assertIn("workflow_graph_invalid", self._codes(graph(nodes, edges)))


# -- value references ------------------------------------------------------
class TestValueReferences(unittest.TestCase):
    def _codes(self, definition: dict) -> list[str]:
        status, issues, _ = validate(definition)
        self.assertEqual(status, "error")
        return codes(issues)

    def test_downstream_reference_is_rejected(self) -> None:
        definition = graph(
            [
                start_node(),
                node("a", "template_transform", {"template": "{{q}}", "inputs": {"q": ref("b", "text")}}),
                node("b", "template_transform", {"template": "{{q}}", "inputs": {"q": ref("start", "question")}}),
                output_node(ref("b", "text")),
            ],
            [edge("e1", "start", "a"), edge("e2", "a", "b"), edge("e3", "b", "out")],
        )
        self.assertIn("workflow_value_ref_invalid", self._codes(definition))

    def test_unknown_output_key_is_rejected(self) -> None:
        middle = node("tpl", "template_transform", {
            "template": "{{q}}",
            "inputs": {"q": ref("start", "not_a_field")},
        })
        self.assertIn("workflow_value_ref_invalid", self._codes(linear_graph(middle, ref("tpl", "text"))))

    def test_path_may_not_exceed_eight_levels(self) -> None:
        middle = node("tpl", "template_transform", {
            "template": "{{q}}",
            "inputs": {"q": ref("start", "question", ["a"] * 9)},
        })
        self.assertIn("workflow_value_ref_invalid", self._codes(linear_graph(middle, ref("tpl", "text"))))

    def test_path_into_a_scalar_is_rejected(self) -> None:
        middle = node("tpl", "template_transform", {
            "template": "{{q}}",
            "inputs": {"q": ref("start", "question", ["field"])},
        })
        self.assertIn("workflow_type_mismatch", self._codes(linear_graph(middle, ref("tpl", "text"))))

    def test_iteration_scope_is_rejected_at_the_top_level(self) -> None:
        middle = node("tpl", "template_transform", {
            "template": "{{q}}",
            "inputs": {"q": iteration_ref("item")},
        })
        self.assertIn("workflow_value_ref_invalid", self._codes(linear_graph(middle, ref("tpl", "text"))))

    def test_only_body_root_steps_may_read_the_current_item(self) -> None:
        start = start_node(fields=[{"key": "files", "label": "附件", "type": "list<file>", "required": True, "description": ""}])
        body_nodes = [
            node("b1", "llm", llm_config({"item": iteration_ref("item")})),
            node("b2", "llm", llm_config({"item": iteration_ref("item")})),
        ]
        middle = node("iter", "iteration", {
            "items_ref": ref("start", "files"),
            "max_concurrency": 1,
            "body": {
                "nodes": body_nodes,
                "edges": [edge("be1", "b1", "b2")],
                "output_ref": ref("b2", "text"),
            },
        })
        definition = graph(
            [start, middle, output_node(ref("iter", "items"))],
            [edge("e1", "start", "iter"), edge("e2", "iter", "out")],
        )
        self.assertIn("workflow_value_ref_invalid", self._codes(definition))

    def test_body_may_read_a_step_upstream_of_the_iteration(self) -> None:
        start = start_node(fields=[
            {"key": "question", "label": "问题", "type": "text", "required": True, "description": ""},
            {"key": "files", "label": "附件", "type": "list<file>", "required": True, "description": ""},
        ])
        body_nodes = [node("b1", "llm", llm_config({"q": ref("start", "question")}))]
        middle = node("iter", "iteration", {
            "items_ref": ref("start", "files"),
            "max_concurrency": 1,
            "body": {"nodes": body_nodes, "edges": [], "output_ref": ref("b1", "text")},
        })
        definition = graph(
            [start, middle, output_node(ref("iter", "items"))],
            [edge("e1", "start", "iter"), edge("e2", "iter", "out")],
        )
        status, issues, _ = validate(definition)
        self.assertEqual((status, codes(issues)), ("pass", []))


# -- iteration -------------------------------------------------------------
class TestIteration(unittest.TestCase):
    def _iteration_graph(self, body: dict, *, concurrency: int = 1) -> dict:
        start = start_node(fields=[{"key": "files", "label": "附件", "type": "list<file>", "required": True, "description": ""}])
        middle = node("iter", "iteration", {
            "items_ref": ref("start", "files"),
            "max_concurrency": concurrency,
            "body": body,
        })
        return graph(
            [start, middle, output_node(ref("iter", "items"))],
            [edge("e1", "start", "iter"), edge("e2", "iter", "out")],
        )

    def _codes(self, definition: dict) -> list[str]:
        status, issues, _ = validate(definition)
        self.assertEqual(status, "error")
        return codes(issues)

    def test_nested_iteration_is_rejected(self) -> None:
        inner = node("inner", "iteration", {
            "items_ref": iteration_ref("item"),
            "max_concurrency": 1,
            "body": {"nodes": [node("x", "llm", llm_config({"i": iteration_ref("item")}))], "edges": [], "output_ref": ref("x", "text")},
        })
        definition = self._iteration_graph({"nodes": [inner], "edges": [], "output_ref": ref("inner", "items")})
        self.assertIn("workflow_node_invalid", self._codes(definition))

    def test_start_and_output_are_rejected_inside_a_body(self) -> None:
        definition = self._iteration_graph({
            "nodes": [start_node("inner_start")],
            "edges": [],
            "output_ref": ref("inner_start", "question"),
        })
        self.assertIn("workflow_node_invalid", self._codes(definition))

    def test_body_size_limit(self) -> None:
        body_nodes, body_edges, last = body_chain("b", 11)
        definition = self._iteration_graph({"nodes": body_nodes, "edges": body_edges, "output_ref": ref(last, "text")})
        self.assertIn("workflow_iteration_body_invalid", self._codes(definition))

    def test_concurrency_limit(self) -> None:
        body_nodes, body_edges, last = body_chain("b", 1)
        definition = self._iteration_graph(
            {"nodes": body_nodes, "edges": body_edges, "output_ref": ref(last, "text")},
            concurrency=9,
        )
        self.assertIn("workflow_iteration_body_invalid", self._codes(definition))
        definition['nodes'][1]['config']['max_concurrency'] = 8
        self.assertEqual(validate(definition)[0], "pass")

    def test_every_body_step_must_reach_the_result_step(self) -> None:
        body_nodes = [
            node("b1", "llm", llm_config({"item": iteration_ref("item")})),
            node("b2", "llm", llm_config({"item": iteration_ref("item")})),
        ]
        definition = self._iteration_graph({"nodes": body_nodes, "edges": [], "output_ref": ref("b1", "text")})
        self.assertIn("workflow_iteration_body_invalid", self._codes(definition))

    def test_node_ids_are_unique_across_the_whole_definition(self) -> None:
        body_nodes = [node("start", "llm", llm_config({"item": iteration_ref("item")}))]
        definition = self._iteration_graph({"nodes": body_nodes, "edges": [], "output_ref": ref("start", "text")})
        self.assertIn("workflow_node_id_duplicate", self._codes(definition))

    def test_total_node_execution_budget(self) -> None:
        start = start_node(fields=[{"key": "files", "label": "附件", "type": "list<file>", "required": True, "description": ""}])
        first_nodes, first_edges, first_last = body_chain("p", 6)
        second_nodes, second_edges, second_last = body_chain("q", 6)
        definition = graph(
            [
                start,
                node("iter1", "iteration", {
                    "items_ref": ref("start", "files"),
                    "max_concurrency": 1,
                    "body": {"nodes": first_nodes, "edges": first_edges, "output_ref": ref(first_last, "text")},
                }),
                node("iter2", "iteration", {
                    "items_ref": ref("start", "files"),
                    "max_concurrency": 1,
                    "body": {"nodes": second_nodes, "edges": second_edges, "output_ref": ref(second_last, "text")},
                }),
                output_node(ref("iter2", "items")),
            ],
            [
                edge("e1", "start", "iter1"),
                edge("e2", "iter1", "iter2"),
                edge("e3", "iter2", "out"),
            ],
        )
        self.assertIn("workflow_graph_invalid", self._codes(definition))


# -- error policy ----------------------------------------------------------
class TestErrorPolicy(unittest.TestCase):
    def _codes(self, definition: dict) -> list[str]:
        status, issues, _ = validate(definition)
        self.assertEqual(status, "error")
        return codes(issues)

    def test_retry_is_rejected_on_nodes_without_retryable_errors(self) -> None:
        middle = node(
            "tpl",
            "template_transform",
            {"template": "{{q}}", "inputs": {"q": ref("start", "question")}},
            error_policy={"mode": "retry_then_stop", "max_attempts": 2},
        )
        self.assertIn("workflow_node_invalid", self._codes(linear_graph(middle, ref("tpl", "text"))))

    def test_retry_is_allowed_on_the_llm_node(self) -> None:
        middle = node(
            "gen",
            "llm",
            llm_config({"question": ref("start", "question")}),
            error_policy={"mode": "retry_then_stop", "max_attempts": 3},
        )
        status, issues, _ = validate(linear_graph(middle, ref("gen", "text")))
        self.assertEqual((status, codes(issues)), ("pass", []))

    def test_external_write_must_stay_single_shot(self) -> None:
        middle = node(
            "ext",
            "external_action",
            {
                "connection_id": "conn-1",
                "operation_id": "op-1",
                "effect": "write",
                "input_mapping": {"patient_id": ref("start", "question")},
            },
            error_policy={"mode": "retry_then_stop", "max_attempts": 2},
        )
        self.assertIn("workflow_node_invalid", self._codes(linear_graph(middle, ref("ext", "status"))))

    def test_max_attempts_upper_bound(self) -> None:
        middle = node(
            "gen",
            "llm",
            llm_config({"question": ref("start", "question")}),
            error_policy={"mode": "retry_then_stop", "max_attempts": 4},
        )
        self.assertIn("workflow_node_invalid", self._codes(linear_graph(middle, ref("gen", "text"))))


# -- restricted JSON Schema ------------------------------------------------
class TestRestrictedJsonSchema(unittest.TestCase):
    def test_accepts_the_frozen_subset(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "risk": {"type": "string", "enum": ["high", "low"]},
                "items": {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}}}},
            },
            "required": ["risk"],
        }
        self.assertEqual(validate_restricted_json_schema(schema), [])

    def test_rejects_refs_and_combinators(self) -> None:
        self.assertTrue(validate_restricted_json_schema({"type": "object", "properties": {"a": {"$ref": "#/x"}}}))
        self.assertTrue(validate_restricted_json_schema({"oneOf": [{"type": "object"}]}))

    def test_rejects_a_non_object_root(self) -> None:
        self.assertTrue(validate_restricted_json_schema({"type": "string"}))

    def test_rejects_depth_beyond_four(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "a": {
                    "type": "object",
                    "properties": {
                        "b": {
                            "type": "object",
                            "properties": {"c": {"type": "object", "properties": {"d": {"type": "string"}}}},
                        }
                    },
                }
            },
        }
        self.assertTrue(validate_restricted_json_schema(schema))

    def test_rejects_more_than_fifty_fields(self) -> None:
        schema = {"type": "object", "properties": {f"f{index}": {"type": "string"} for index in range(51)}}
        self.assertTrue(validate_restricted_json_schema(schema))


# -- hashes ----------------------------------------------------------------
class TestHashes(unittest.TestCase):
    def test_existing_graph_hashes_match_main_before_s1(self):
        # Captured by loading the main (3f40d2d53) hash implementation against
        # this existing graph. New optional types/pins must not change it.
        self.assertEqual(workflow_v2_hashes(full_graph()), {
            'dependency_manifest_hash': '44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a',
            'draft_etag_hash': '79e5f3db7d9cee3ab4b4c20a7e7fa6963f9a5b1c6721e18cf65f5b5273b6e50c',
            'execution_definition_hash': 'dabdaf25f97327df257e6c3456fabd3098dc973fd84fd5fb2df943612a905fe4',
            'input_schema_hash': '5e4501d9a255873cc6cce2f6659b4e94e0cd44d30f070ea6af7fdedcde087735',
        })

    def test_position_only_changes_do_not_invalidate_the_execution_hash(self) -> None:
        original = full_graph()
        moved = deepcopy(original)
        moved["nodes"][0]["position"] = {"x": 512, "y": 128}
        self.assertEqual(
            compute_execution_definition_hash(original),
            compute_execution_definition_hash(moved),
        )
        self.assertNotEqual(compute_draft_etag_hash(original), compute_draft_etag_hash(moved))

    def test_body_position_only_changes_are_excluded_too(self) -> None:
        original = full_graph()
        moved = deepcopy(original)
        moved["nodes"][3]["config"]["body"]["nodes"][0]["position"] = {"x": 42, "y": 42}
        self.assertEqual(
            compute_execution_definition_hash(original),
            compute_execution_definition_hash(moved),
        )
        self.assertNotEqual(compute_draft_etag_hash(original), compute_draft_etag_hash(moved))

    def test_semantic_changes_invalidate_both_hashes(self) -> None:
        original = full_graph()
        edited = deepcopy(original)
        edited["nodes"][5]["config"]["generation"]["temperature"] = 0.9
        self.assertNotEqual(
            compute_execution_definition_hash(original),
            compute_execution_definition_hash(edited),
        )
        self.assertNotEqual(compute_draft_etag_hash(original), compute_draft_etag_hash(edited))

    def test_array_order_is_not_semantics(self) -> None:
        original = full_graph()
        reordered = deepcopy(original)
        reordered["nodes"].reverse()
        reordered["edges"].reverse()
        self.assertEqual(
            compute_execution_definition_hash(original),
            compute_execution_definition_hash(reordered),
        )
        self.assertEqual(compute_draft_etag_hash(original), compute_draft_etag_hash(reordered))

    def test_frozen_dependencies_are_excluded_from_the_execution_hash(self) -> None:
        original = full_graph()
        frozen = deepcopy(original)
        frozen["frozen_dependencies"] = {"schema_version": 1, "skills": {"skill_step": {"skill_version_id": "v1"}}}
        self.assertEqual(
            compute_execution_definition_hash(original),
            compute_execution_definition_hash(frozen),
        )
        self.assertNotEqual(compute_draft_etag_hash(original), compute_draft_etag_hash(frozen))

    def test_input_schema_hash_tracks_the_start_form_only(self) -> None:
        original = full_graph()
        other = deepcopy(original)
        other["nodes"][5]["config"]["generation"]["max_tokens"] = 1024
        self.assertEqual(compute_input_schema_hash(original), compute_input_schema_hash(other))
        changed = deepcopy(original)
        changed["nodes"][0]["config"]["fields"][0]["required"] = False
        self.assertNotEqual(compute_input_schema_hash(original), compute_input_schema_hash(changed))

    def test_hash_bundle_exposes_the_four_frozen_hashes(self) -> None:
        bundle = workflow_v2_hashes(full_graph())
        self.assertEqual(
            set(bundle),
            {"draft_etag_hash", "execution_definition_hash", "input_schema_hash", "dependency_manifest_hash"},
        )


# -- dependency manifest ---------------------------------------------------
class TestDependencyManifest(unittest.TestCase):
    def test_freeze_records_resolved_skill_knowledge_and_model_routes(self) -> None:
        definition = full_graph()
        # Drop the external step: M1 cannot prove an operation contract yet.
        definition["nodes"] = [item for item in definition["nodes"] if item["id"] != "ext"]
        definition["nodes"] = [
            item if item["id"] != "merge1" else node("merge1", "merge", {
                "mode": "first_active",
                "inputs": [
                    {"key": "high", "value_ref": ref("high_step", "text")},
                    {"key": "other", "value_ref": ref("low_step", "text")},
                ],
            })
            for item in definition["nodes"]
        ]
        definition["nodes"].append(node("low_step", "template_transform", {
            "template": "低风险：{{risk}}",
            "inputs": {"risk": ref("gen", "object", ["risk"])},
        }))
        definition["edges"] = [item for item in definition["edges"] if item["id"] not in {"e8", "e10"}]
        definition["edges"].append(edge("e8", "cond", "low_step", "else"))
        definition["edges"].append(edge("e10", "low_step", "merge1"))

        status, issues, normalized = validate(
            definition,
            freeze_dependencies=True,
            dependency_resolver=StubResolver(),
        )
        self.assertEqual((status, codes(issues)), ("pass", []))
        manifest = normalized["frozen_dependencies"]
        self.assertEqual(manifest["skills"]["skill_step"]["skill_version_id"], "ver-1")
        self.assertEqual(manifest["knowledge_scopes"]["kb"]["resolved_doc_ids"], ["doc-1"])
        self.assertEqual(manifest["model_routes"]["gen"], {"task_name": "general_task", "capability": "chat"})
        self.assertEqual(manifest["external_operations"], {})

    def test_unresolvable_external_operation_fails_closed(self) -> None:
        status, issues, normalized = validate(
            full_graph(),
            freeze_dependencies=True,
            dependency_resolver=StubResolver(),
        )
        self.assertEqual(status, "error")
        self.assertIn("workflow_dependency_unresolved", codes(issues))
        self.assertIsNone(normalized["frozen_dependencies"])

    def test_manifest_hash_is_order_independent(self) -> None:
        from app.services.general_workflow_v2_service import compute_dependency_manifest_hash

        left = {
            "schema_version": 1,
            "skills": {"a": {"skill_version_id": "v1"}, "b": {"skill_version_id": "v2"}},
            "knowledge_scopes": {},
            "model_routes": {},
            "external_operations": {},
        }
        right = {
            "external_operations": {},
            "model_routes": {},
            "knowledge_scopes": {},
            "skills": {"b": {"skill_version_id": "v2"}, "a": {"skill_version_id": "v1"}},
            "schema_version": 1,
        }
        self.assertEqual(
            compute_dependency_manifest_hash(left),
            compute_dependency_manifest_hash(right),
        )
        self.assertNotEqual(
            compute_dependency_manifest_hash(left),
            compute_dependency_manifest_hash({**left, "skills": {"a": {"skill_version_id": "v9"}}}),
        )

    def test_missing_required_child_inputs_are_reported(self) -> None:
        middle = node("child", "skill", {"skill_id": "child-1", "input_mapping": {}})
        status, issues, _ = validate(
            linear_graph(middle, ref("child", "text")),
            dependency_resolver=StubResolver(),
        )
        self.assertEqual(status, "error")
        self.assertIn("workflow_skill_input_invalid", codes(issues))


# -- compile-time input contracts (skill / external_action) ----------------
_OBJECT_SCHEMA = {
    "type": "object",
    "properties": {"risk": {"type": "string"}},
    "required": ["risk"],
}

class _TypedChildResolver(StubResolver):
    """A child Skill that declares real input types."""

    def __init__(self, fields: list[dict]) -> None:
        super().__init__(external_available=True)
        self.fields = fields

    def resolve_skill(self, *, node_id: str, skill_id: str) -> dict:
        return {
            "skill_id": skill_id,
            "skill_version_id": "ver-1",
            "version_label": "v1",
            "runtime_mode": "default",
            "external_write_capable": False,
            "input_schema": {"fields": self.fields},
        }


class TestChildSkillInputContract(unittest.TestCase):
    """The graph, not the child run, is where a wrong input type is caught."""

    def _validate(self, mapping: dict, fields: list[dict], *, source: dict | None = None):
        middle = node("child", "skill", {"skill_id": "child-1", "input_mapping": mapping})
        extra = [node("num", "llm", llm_config({"q": ref("start", "question")}, "object", _OBJECT_SCHEMA))]
        wired = linear_graph(middle, ref("child", "text"))
        if source is not None:
            wired["nodes"][0]["config"]["fields"] = [dict(key="question", label="问题", required=True, **source)]
        wired["nodes"].insert(1, extra[0])
        wired["edges"] = [
            edge("e1", "start", "num"),
            edge("e1b", "num", "child"),
            edge("e2", "child", "out"),
        ]
        return validate(wired, dependency_resolver=_TypedChildResolver(fields))

    def test_a_matching_text_input_passes(self) -> None:
        status, issues, _ = self._validate(
            {"input": ref("start", "question")},
            [{"key": "input", "type": "text", "required": True}],
        )
        self.assertEqual((status, codes(issues)), ("pass", []))

    def test_an_object_cannot_be_passed_where_text_is_declared(self) -> None:
        status, issues, _ = self._validate(
            {"input": ref("num", "object")},
            [{"key": "input", "type": "text", "required": True}],
        )
        self.assertEqual(status, "error")
        self.assertIn("workflow_skill_input_invalid", codes(issues))

    def test_a_text_cannot_be_passed_where_a_number_is_declared(self) -> None:
        status, issues, _ = self._validate(
            {"input": ref("start", "question")},
            [{"key": "input", "type": "number", "required": True}],
        )
        self.assertEqual(status, "error")
        self.assertIn("workflow_skill_input_invalid", codes(issues))

    def test_an_unknown_child_input_is_rejected(self) -> None:
        status, issues, _ = self._validate(
            {"nope": ref("start", "question")},
            [{"key": "input", "type": "text", "required": False}],
        )
        self.assertEqual(status, "error")
        self.assertIn("workflow_skill_input_invalid", codes(issues))

    def test_a_child_that_declares_no_usable_type_is_not_second_guessed(self) -> None:
        status, issues, _ = self._validate(
            {"input": ref("num", "object")},
            [{"key": "input", "required": True}],
        )
        self.assertEqual((status, codes(issues)), ("pass", []))

    def test_child_binding_keys_are_literal_and_still_checked_against_schema(self) -> None:
        for key in ("request.主要适应证", "实际费用"):
            with self.subTest(key=key):
                status, issues, _ = self._validate(
                    {key: ref("start", "question")}, [{"key": key, "type": "text"}])
                self.assertEqual((status, codes(issues)), ("pass", []))
        for key in ("未声明", "", 12):
            with self.subTest(key=key):
                status, issues, _ = self._validate(
                    {key: ref("start", "question")}, [{"key": "input", "type": "text"}])
                self.assertEqual(status, "error")

    def test_select_accepts_text_enum_and_boolean_only_for_boolean_options(self) -> None:
        boolean_select = dict(key="input", type="select", decision_input="flag",
            options=[dict(value="true", label="是"), dict(value="false", label="否")])
        for source in (dict(type="text"), dict(type="enum", options=["true", "false"]), dict(type="boolean")):
            with self.subTest(source=source):
                status, issues, _ = self._validate(
                    {"input": ref("start", "question")}, [boolean_select], source=source)
                self.assertEqual((status, codes(issues)), ("pass", []))
        for field in (dict(key="input", type="text"),
                      dict(key="input", type="select", options=[dict(value="high"), dict(value="low")]),
                      {**boolean_select, "options": [dict(value="true")]},
                      {**boolean_select, "options": None}):
            with self.subTest(field=field):
                status, issues, _ = self._validate(
                    {"input": ref("start", "question")}, [field], source=dict(type="boolean"))
                self.assertEqual(status, "error")
                self.assertIn("workflow_skill_input_invalid", codes(issues))


class _OperationResolver(StubResolver):
    def __init__(self, request_fields: list[dict]) -> None:
        super().__init__(external_available=True)
        self.request_fields = request_fields

    def resolve_external_operation(self, *, node_id, connection_id, operation_id, effect) -> dict:
        return {
            "connection_id": connection_id,
            "connection_display_name": "系统",
            "operation_id": operation_id,
            "operation_display_name": "操作",
            "effect": effect,
            "config_revision": 1,
            "contract_snapshot": {"effect": effect, "request_fields": self.request_fields},
        }


class TestExternalOperationFieldContract(unittest.TestCase):
    """``input_mapping`` must match the operation's declared request fields."""

    def _validate(self, mapping: dict, request_fields: list[dict]):
        middle = node("ext", "external_action", {
            "connection_id": "conn-1",
            "operation_id": "op-1",
            "effect": "read",
            "input_mapping": mapping,
        })
        wired = linear_graph(middle, ref("ext", "status"))
        wired["nodes"].insert(1, node("num", "llm", llm_config({"q": ref("start", "question")}, "object", _OBJECT_SCHEMA)))
        wired["edges"] = [
            edge("e1", "start", "num"),
            edge("e1b", "num", "ext"),
            edge("e2", "ext", "out"),
        ]
        return validate(
            wired,
            freeze_dependencies=True,
            dependency_resolver=_OperationResolver(request_fields),
        )

    def _field(self, key="patient_no", type_="text", required=True) -> dict:
        return {"field_key": key, "type": type_, "required": required, "location": "path"}

    def test_a_matching_mapping_passes(self) -> None:
        status, issues, _ = self._validate(
            {"patient_no": ref("start", "question")}, [self._field()],
        )
        self.assertEqual((status, codes(issues)), ("pass", []))

    def test_an_unknown_field_is_rejected_at_graph_validation(self) -> None:
        status, issues, _ = self._validate(
            {"patient_no": ref("start", "question"), "extra": ref("start", "question")},
            [self._field()],
        )
        self.assertEqual(status, "error")
        self.assertIn("workflow_node_invalid", codes(issues))

    def test_a_missing_required_field_is_rejected(self) -> None:
        status, issues, _ = self._validate({}, [self._field()])
        self.assertEqual(status, "error")
        self.assertIn("workflow_node_invalid", codes(issues))

    def test_a_wrong_field_type_is_rejected(self) -> None:
        status, issues, _ = self._validate(
            {"patient_no": ref("num", "object")}, [self._field(type_="text")],
        )
        self.assertEqual(status, "error")
        self.assertIn("workflow_type_mismatch", codes(issues))

    def test_an_optional_field_may_be_omitted(self) -> None:
        status, issues, _ = self._validate({}, [self._field(required=False)])
        self.assertEqual((status, codes(issues)), ("pass", []))


class TestDbDependencyResolver(unittest.TestCase):
    def test_collections_and_external_operations_are_reported_unavailable(self) -> None:
        from app.services.general_workflow_v2_service import DbDependencyResolver

        resolver = DbDependencyResolver(MagicMock(), user_id="u1", is_admin=False)
        with self.assertRaises(DependencyUnavailable):
            resolver.resolve_external_operation(node_id="ext", connection_id="c", operation_id="o", effect="read")
        with patch("app.services.general_workflow_v2_service.fetch_one", return_value=None):
            with self.assertRaises(DependencyUnavailable):
                resolver.resolve_knowledge_scope(node_id="kb", scope_refs=[{"kind": "collection", "id": "col-1"}])

    def test_unreadable_and_unindexed_documents_are_rejected(self) -> None:
        from app.services.general_workflow_v2_service import DbDependencyResolver

        resolver = DbDependencyResolver(MagicMock(), user_id="u1", is_admin=False)
        with patch("app.services.general_workflow_v2_service.fetch_one", return_value=None):
            with self.assertRaises(DependencyUnavailable) as unreadable:
                resolver.resolve_knowledge_scope(node_id="kb", scope_refs=[{"kind": "document", "id": "doc-1"}])
        self.assertEqual(unreadable.exception.code, "workflow_knowledge_unreadable")

        row = {"doc_id": "doc-1", "doc_title": "指南", "index_status": "pending", "is_searchable": False}
        with patch("app.services.general_workflow_v2_service.fetch_one", return_value=row):
            with self.assertRaises(DependencyUnavailable) as unindexed:
                resolver.resolve_knowledge_scope(node_id="kb", scope_refs=[{"kind": "document", "id": "doc-1"}])
        self.assertEqual(unindexed.exception.code, "workflow_knowledge_not_indexed")

    def test_a_published_readable_child_skill_resolves(self) -> None:
        from app.services.general_workflow_v2_service import DbDependencyResolver

        resolver = DbDependencyResolver(MagicMock(), user_id="u1", is_admin=False)
        row = {
            "skill_id": "child-1",
            "skill_name": "子能力",
            "visibility_scope": "shared",
            "owner_user_id": "someone",
            "updated_by": "someone",
            "skill_version_id": "ver-9",
            "version_label": "v9",
            "runtime_mode": "default",
            "execution_profile": "general_flexible",
            "runtime_status": "ready",
            "skill_config_json": None,
            "input_schema_json": '{"fields": [{"key": "input", "required": true}]}',
        }
        with patch("app.services.general_workflow_v2_service.fetch_one", return_value=row):
            resolved = resolver.resolve_skill(node_id="child", skill_id="child-1")
        self.assertEqual(resolved["skill_version_id"], "ver-9")
        self.assertNotIn("frozen_at", resolved)

    def test_dependency_snapshots_are_deterministic_and_contain_no_wall_clock(self) -> None:
        from app.services.general_workflow_v2_service import (
            DbDependencyResolver,
            compute_dependency_manifest_hash,
        )

        resolver = DbDependencyResolver(MagicMock(), user_id="u1", is_admin=False)
        skill_row = {
            "skill_id": "child-1",
            "visibility_scope": "shared",
            "owner_user_id": "u2",
            "updated_by": "u2",
            "skill_version_id": "ver-9",
            "version_label": "v9",
            "runtime_mode": "default",
            "execution_profile": "general_flexible",
            "runtime_status": "ready",
            "skill_config_json": None,
            "input_schema_json": '{"fields": []}',
        }
        doc_row = {
            "doc_id": "doc-1",
            "doc_title": "指南",
            "index_status": "success",
            "is_searchable": True,
        }
        with patch("app.services.general_workflow_v2_service.fetch_one", side_effect=[skill_row, doc_row]):
            first = {
                "skill": resolver.resolve_skill(node_id="child", skill_id="child-1"),
                "knowledge": resolver.resolve_knowledge_scope(
                    node_id="kb",
                    scope_refs=[{"kind": "document", "id": "doc-1"}],
                ),
            }
        with patch("app.services.general_workflow_v2_service.fetch_one", side_effect=[skill_row, doc_row]):
            second = {
                "skill": resolver.resolve_skill(node_id="child", skill_id="child-1"),
                "knowledge": resolver.resolve_knowledge_scope(
                    node_id="kb",
                    scope_refs=[{"kind": "document", "id": "doc-1"}],
                ),
            }
        self.assertEqual(first, second)
        self.assertEqual(
            compute_dependency_manifest_hash(first),
            compute_dependency_manifest_hash(second),
        )
        self.assertNotIn("frozen_at", first["skill"])
        self.assertNotIn("resolved_at", first["knowledge"])

    def test_a_workflow_skill_cannot_be_called_as_a_step(self) -> None:
        from app.services.general_workflow_v2_service import DbDependencyResolver

        resolver = DbDependencyResolver(MagicMock(), user_id="u1", is_admin=False)
        row = {
            "skill_id": "child-1",
            "visibility_scope": "shared",
            "owner_user_id": "u1",
            "updated_by": "u1",
            "skill_version_id": "ver-9",
            "version_label": "v9",
            "runtime_mode": "workflow",
            "input_schema_json": "{}",
        }
        with patch("app.services.general_workflow_v2_service.fetch_one", return_value=row):
            with self.assertRaises(DependencyUnavailable):
                resolver.resolve_skill(node_id="child", skill_id="child-1")


# -- autosave CAS ----------------------------------------------------------
class TestAutosaveCas(unittest.TestCase):
    def setUp(self) -> None:
        self.definition = linear_graph(node("format", "template_transform", {"template": "{{q}}", "inputs": {"q": ref("start", "question")}}), ref("format", "text"))
        self.row = {
            "skill_version_id": "ver-1",
            "skill_id": "skill-1",
            "is_published": 0,
            "compiled_dsl_json": None,
            "owner_user_id": "user-1",
            "updated_by": "user-1",
            "visibility_scope": "user",
        }
        import json

        self.row["compiled_dsl_json"] = json.dumps(self.definition, ensure_ascii=False)

    def _autosave(self, *, definition: dict, expected: str, user_id: str = "user-1", is_admin: bool = False, row=None):
        with patch("app.services.general_workflow_v2_service.workflow_v2_enabled", return_value=True), \
             patch("app.services.general_workflow_v2_service.fetch_one", return_value=row if row is not None else self.row), \
             patch("app.services.general_workflow_v2_service.execute") as executed:
            result = autosave_workflow_v2_draft(
                MagicMock(),
                skill_id="skill-1",
                version_id="ver-1",
                workflow_definition=definition,
                expected_draft_etag_hash=expected,
                user_id=user_id,
                is_admin=is_admin,
            )
        return result, executed

    def test_matching_etag_writes_the_new_draft(self) -> None:
        moved = deepcopy(self.definition)
        moved["nodes"][0]["position"] = {"x": 99, "y": 99}
        result, executed = self._autosave(
            definition=moved,
            expected=compute_draft_etag_hash(self.definition),
        )
        self.assertEqual(result["validation_result"], "pass")
        self.assertEqual(result["draft_etag_hash"], compute_draft_etag_hash(moved))
        self.assertEqual(
            result["execution_definition_hash"],
            compute_execution_definition_hash(self.definition),
        )
        self.assertEqual(executed.call_count, 1)

    def test_stale_etag_raises_a_conflict_with_the_current_definition(self) -> None:
        with self.assertRaises(WorkflowV2Conflict) as conflict:
            self._autosave(definition=self.definition, expected="stale")
        self.assertEqual(conflict.exception.current_draft_etag_hash, compute_draft_etag_hash(self.definition))
        self.assertEqual(conflict.exception.current_definition["format"], "general_workflow_v2")

    def test_published_versions_are_immutable(self) -> None:
        row = dict(self.row, is_published=1)
        with self.assertRaises(WorkflowV2Error) as error:
            self._autosave(definition=self.definition, expected=compute_draft_etag_hash(self.definition), row=row)
        self.assertEqual(error.exception.code, "version_immutable")

    def test_only_the_owner_or_an_admin_may_autosave(self) -> None:
        with self.assertRaises(WorkflowV2Error) as error:
            self._autosave(
                definition=self.definition,
                expected=compute_draft_etag_hash(self.definition),
                user_id="someone-else",
            )
        self.assertEqual(error.exception.code, "resource_access_denied")

    def test_a_v1_draft_is_never_autosaved_through_the_v2_owner(self) -> None:
        import json

        row = dict(self.row, compiled_dsl_json=json.dumps({"format": "general_workflow_v1", "nodes": [], "edges": []}))
        with self.assertRaises(WorkflowV2Error) as error:
            self._autosave(definition=self.definition, expected="anything", row=row)
        self.assertEqual(error.exception.code, "workflow_format_unsupported")

    def test_autosave_is_blocked_while_the_flag_is_off(self) -> None:
        with patch("app.services.general_workflow_v2_service.workflow_v2_enabled", return_value=False):
            with self.assertRaises(WorkflowV2Error) as error:
                autosave_workflow_v2_draft(
                    MagicMock(),
                    skill_id="skill-1",
                    version_id="ver-1",
                    workflow_definition=self.definition,
                    expected_draft_etag_hash="x",
                    user_id="user-1",
                    is_admin=False,
                )
        self.assertEqual(error.exception.code, "workflow_v2_disabled")

    def test_an_invalid_draft_is_stored_with_its_issues(self) -> None:
        broken = deepcopy(self.definition)
        broken["nodes"][0]["config"]["fields"] = []
        result, executed = self._autosave(
            definition=broken,
            expected=compute_draft_etag_hash(self.definition),
        )
        self.assertEqual(result["validation_result"], "error")
        self.assertTrue(result["validation_messages"])
        self.assertEqual(executed.call_count, 1)


if __name__ == "__main__":
    unittest.main()
