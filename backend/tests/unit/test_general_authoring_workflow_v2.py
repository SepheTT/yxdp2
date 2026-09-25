"""M4: natural-language authoring for ``general_workflow_v2``.

The frozen contract for this milestone: one authoring owner, one session store,
one node contract.  The model proposes business intent through deterministic
graph tools over safe catalogs; the host owns every id, every dependency
resolution and every validation, and Apply produces exactly one *unpublished*
exact Version without touching the baseline.

V1 and V2 are never merged into a permissive superset — each format keeps its
own schema, tools, validator and Apply owner, selected from one explicit fact.
"""

from __future__ import annotations

import json
import unittest
from copy import deepcopy
from unittest.mock import MagicMock, patch

from app.services.general_workflow_v2_registry import NODE_SPECS

_SESSION = "app.services.general_authoring_session_service"
_SERVICE = "app.services.general_authoring_service"
_V2 = "app.services.general_workflow_v2_service"

V2 = "general_workflow_v2"
V1 = "general_workflow_v1"


_fingerprint_fixture = None


def setUpModule():
    global _fingerprint_fixture
    # The scripted-model tests do not test Registry configuration.  Provide
    # its stable technical fingerprint without reading a deployed model row.
    _fingerprint_fixture = patch(
        "app.services.authoring_model_governance.qualification_model_configuration_fingerprint",
        return_value="isolated-test-model-fingerprint",
    )
    _fingerprint_fixture.start()


def tearDownModule():
    if _fingerprint_fixture is not None:
        _fingerprint_fixture.stop()


# -- fakes -----------------------------------------------------------------
class _FakePipeline:
    def __init__(self, redis):
        self.redis = redis
        self.pending: list[tuple] = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def watch(self, *_keys):
        return True

    def get(self, key):
        return self.redis.get(key)

    def multi(self):
        return True

    def set(self, key, value, **kwargs):
        self.pending.append((key, value, kwargs))

    def execute(self):
        for key, value, kwargs in self.pending:
            self.redis.set(key, value, **kwargs)
        self.pending.clear()
        return []


class _FakeRedis:
    def __init__(self):
        self.values: dict[str, str] = {}

    def ping(self):
        return True

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value, *, ex=None, nx=False):
        if nx and key in self.values:
            return False
        self.values[key] = value
        return True

    def pipeline(self):
        return _FakePipeline(self)


def _store():
    from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore

    return GeneralAuthoringDraftStore(client=_FakeRedis())


class _ScriptedModel:
    """An exact-route LLM stand-in that emits pre-written tool calls."""

    def __init__(self, rounds: list[list[dict]]):
        self._rounds = list(rounds)
        self.calls = 0
        self.last_messages: list[dict] = []
        self.last_tools: list[dict] = []

    def chat_tools_exact(self, *, task_name, resolved, messages, tools, source_context):
        self.calls += 1
        self.last_messages = list(messages)
        self.last_tools = list(tools)
        if not self._rounds:
            return {"content": "done", "tool_calls": [], "raw_tool_calls": []}
        calls = self._rounds.pop(0)
        return {
            "content": "",
            "tool_calls": [
                {"id": f"c{index}", "name": item["name"], "arguments": json.dumps(item.get("arguments") or {})}
                for index, item in enumerate(calls)
            ],
            "raw_tool_calls": [],
        }

    @property
    def model_context(self) -> dict:
        """The single user message the host built for the model."""
        for entry in self.last_messages:
            if entry.get("role") == "user":
                return json.loads(entry["content"])
        return {}


# -- graph fixtures --------------------------------------------------------
def _add(node_type: str, client_ref: str, config: dict, label: str = "步骤") -> dict:
    return {
        "name": "add_workflow_node",
        "arguments": {"type": node_type, "client_ref": client_ref, "label": label, "config": config},
    }


def _connect(source: str, target: str, port: str | None = None) -> dict:
    args = {"source_ref": source, "target_ref": target}
    if port:
        args["source_port"] = port
    return {"name": "connect_workflow_nodes", "arguments": args}


def _ref(node: str, key: str, path: list | None = None) -> dict:
    return {"scope": "node", "node_id": node, "output_key": key, "path": list(path or [])}


START = _add(
    "start_input", "s",
    {"fields": [
        {"key": "question", "label": "问题", "type": "text", "required": True},
        {"key": "files", "label": "文件", "type": "list<file>", "required": True},
    ]},
    "开始",
)
LLM = _add(
    "llm", "gen",
    {
        "prompt_template": "根据 {{ctx}} 回答",
        "inputs": {"ctx": _ref("kb", "text")},
        "output": {"mode": "text", "json_schema": None},
        "generation": {"temperature": 0.2, "max_tokens": 1024},
    },
    "生成",
)
KB = _add(
    "knowledge_retrieval", "kb",
    {"query_ref": _ref("s", "question"), "scope_refs": [{"kind": "document", "id": "doc-1"}]},
    "知识检索",
)
def _rename(node_ref: str, label: str = "改名") -> list[dict]:
    """One follow-up turn that renames an existing step."""
    return [
        {"name": "update_workflow_node", "arguments": {"node_ref": node_ref, "label": label}},
        {"name": "finalize_workflow_candidate", "arguments": {"summary": "已改名"}},
    ]


MINIMAL_ROUNDS = [
    [
        _add("start_input", "s", {"fields": [{"key": "question", "label": "问题", "type": "text", "required": True}]}, "开始"),
        _add("llm", "gen", {
            "prompt_template": "回答 {{q}}",
            "inputs": {"q": _ref("s", "question")},
            "output": {"mode": "text", "json_schema": None},
            "generation": {"temperature": 0.2, "max_tokens": 1024},
        }, "生成"),
        _add("output", "o", {"fields": [{
            "key": "answer", "label": "回答", "value_ref": _ref("gen", "text"),
            "primary": True, "nullable": False,
        }]}, "输出"),
        _connect("s", "gen"),
        _connect("gen", "o"),
        {"name": "finalize_workflow_candidate", "arguments": {"summary": "已生成问答流程"}},
    ]
]


def _codes(turn_or_validation: dict) -> list[str]:
    """The published reason codes of a round, in order."""
    validation = turn_or_validation.get("validation", turn_or_validation)
    return [item["code"] for item in (validation or {}).get("blocking", [])]


def _identity(display_name="问答流程", description="根据知识回答问题") -> dict:
    return {
        "name": "set_workflow_identity",
        "arguments": {"display_name": display_name, "description": description},
    }


def _session(
    store,
    *,
    operation="create",
    snapshot=None,
    workflow_format=V2,
    resources=None,
    base=None,
    collections=None,
):
    session = {
        "session_id": "gas_v2",
        "request_id": "req_v2testx",
        "object_type": "workflow",
        "operation": operation,
        "workflow_format": workflow_format,
        "state": "ready",
        "revision": 1 if snapshot else 0,
        "current_valid_snapshot": snapshot,
        "previous_valid_snapshot": None,
        "last_diff": None,
        "validation": {"blocking": []},
        "conversation": [],
        "active_turn": None,
        "apply_result": None,
        "authoring_model_provenance": {
            "provider_id": "p1", "model_id": "m1", "config_version": 22, "api_base_fingerprint": "abc",
        },
        "base": base,
        "resources": list(resources or []),
        "collections": list(collections or []),
        "initial_description": "根据指南回答问题",
        "runtime_model_ready": True,
    }
    return store.create_session(user_id="u1", request_id="req_v2testx", session=session)


class _TurnHarness:
    """Everything ``run_turn`` needs that is not the code under test."""

    def __init__(
        self,
        rounds,
        *,
        skill_catalog=None,
        operation_catalog=None,
        resolver=None,
        flag_enabled=True,
    ):
        self.model = _ScriptedModel(rounds)
        self.skill_catalog = skill_catalog if skill_catalog is not None else []
        self.operation_catalog = operation_catalog if operation_catalog is not None else {"connections": []}
        self.resolver = resolver
        self.flag_enabled = flag_enabled

    def __enter__(self):
        from contextlib import ExitStack

        self._stack = ExitStack()
        self._stack.enter_context(patch(f"{_SESSION}._assert_route_stable", return_value=MagicMock()))
        self._stack.enter_context(patch(f"{_V2}.workflow_v2_enabled", return_value=self.flag_enabled))
        self._stack.enter_context(
            patch(f"{_V2}.build_workflow_v2_skill_catalog", return_value=self.skill_catalog)
        )
        self._stack.enter_context(
            patch(
                "app.services.managed_external_connection_service.build_operation_catalog",
                return_value=self.operation_catalog,
            )
        )
        if self.resolver is not None:
            patched = self._stack.enter_context(patch(f"{_V2}.DbDependencyResolver"))
            for name, value in self.resolver.items():
                setattr(patched.return_value, name, MagicMock(return_value=value))
            patched.return_value.resolve_model_route.return_value = {"task_name": "general_task"}
        return self

    def __exit__(self, *args):
        self._stack.close()
        return False


def _run_turn(store, harness, *, message="请生成流程", expected_revision=0, turn_id="t_v2_0001"):
    from app.services.general_authoring_session_service import run_turn

    return run_turn(
        MagicMock(),
        session_id="gas_v2",
        turn_id=turn_id,
        expected_revision=expected_revision,
        message=message,
        user_id="u1",
        is_admin=False,
        store=store,
        llm_client=harness.model,
    )


# -- 1. safe catalog & model context ---------------------------------------
class TestSafeCatalogAndModelContext(unittest.TestCase):
    def test_the_node_catalog_the_model_sees_carries_no_host_only_field(self) -> None:
        from app.services.general_workflow_v2_service import build_workflow_v2_catalog

        catalog = build_workflow_v2_catalog()
        blob = json.dumps(catalog, ensure_ascii=False)
        self.assertEqual(len(catalog["nodes"]), len(NODE_SPECS))
        for forbidden in ("validator", "executor", "trace_projection"):
            self.assertNotIn(forbidden, blob)

    def test_the_tool_schema_is_projected_from_the_registry(self) -> None:
        from app.services.general_authoring_agent_service import workflow_v2_tool_schemas
        from app.services.general_workflow_v2_registry import NODE_SPECS

        schemas = workflow_v2_tool_schemas()
        offered = schemas["add_workflow_node"]["properties"]["type"]["enum"]
        # One contract: the tool enum is the registry, not a second copy.
        self.assertEqual(sorted(offered), sorted(NODE_SPECS))

    def test_the_turn_context_only_carries_safe_projections(self) -> None:
        store = _store()
        _session(store)
        catalog = {"connections": [{
            "connection_id": "conn-1", "display_name": "工单系统",
            "operations": [{"operation_id": "op-1", "display_name": "创建工单", "effect": "write"}],
        }]}
        with _TurnHarness(MINIMAL_ROUNDS, operation_catalog=catalog) as harness:
            _run_turn(store, harness)
            context = harness.model.model_context
            offered = sorted(item["function"]["name"] for item in harness.model.last_tools)
        # A V2 turn offers the V2 tools only — no V1 tool leaks in.
        self.assertEqual(offered, [
            "add_workflow_node", "connect_workflow_nodes", "delete_workflow_node",
            "disconnect_workflow_nodes", "finalize_workflow_candidate",
            "set_workflow_identity", "update_workflow_node", "validate_workflow_candidate",
        ])
        self.assertEqual(context["workflow_format"], V2)
        self.assertEqual(len(context["node_catalog"]["nodes"]), len(NODE_SPECS))
        self.assertEqual(context["available_external_operations"][0]["connection_id"], "conn-1")
        blob = json.dumps(context, ensure_ascii=False)
        for forbidden in ("base_url", "auth_type", "encrypted_secret", "api_key", "frozen_dependencies\": {"):
            self.assertNotIn(forbidden, blob)

    def test_a_model_written_node_id_or_frozen_manifest_is_not_reachable(self) -> None:
        from app.services.general_authoring_agent_service import workflow_v2_tool_schemas

        schemas = workflow_v2_tool_schemas()
        add = schemas["add_workflow_node"]
        self.assertFalse(add.get("additionalProperties"))
        self.assertEqual(set(add["properties"]), {"type", "client_ref", "label", "config"})
        # No tool can name a node id, a version, a publish state or a manifest.
        blob = json.dumps(schemas)
        for forbidden in ("frozen_dependencies", "skill_version_id", "is_published", "node_version"):
            self.assertNotIn(forbidden, blob)

    def test_the_host_strips_a_frozen_manifest_a_model_tries_to_carry_in(self) -> None:
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        tools = WorkflowV2GraphTools({
            "format": V2, "schema_version": 1, "nodes": [], "edges": [],
            "frozen_dependencies": {"skills": {"x": {"skill_version_id": "sv-forged"}}},
        })
        self.assertIsNone(tools.definition["frozen_dependencies"])

    def test_an_edge_id_is_derived_by_the_host_not_supplied(self) -> None:
        from app.services.general_authoring_agent_service import (
            WorkflowV2GraphTools,
            workflow_v2_tool_schemas,
        )

        connect = workflow_v2_tool_schemas()["connect_workflow_nodes"]
        self.assertEqual(set(connect["properties"]), {"source_ref", "target_ref", "source_port"})
        tools = WorkflowV2GraphTools({})
        tools.execute(*_call(START))
        tools.execute(*_call(OUT_FROM_START))
        tools.execute("connect_workflow_nodes", {
            "source_ref": "s", "target_ref": "o", "id": "e_forged",
        })
        edge = tools.definition["edges"][0]
        self.assertEqual(edge["id"], "e_start_1__default__out_2")
        self.assertEqual((edge["source"], edge["target"]), ("start_1", "out_2"))

    def test_a_forged_runtime_receipt_scope_is_rejected_by_the_validator(self) -> None:
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools
        from app.services.general_workflow_v2_service import validate_general_workflow_v2_definition

        tools = WorkflowV2GraphTools({})
        tools.execute(*_call(START))
        tools.execute(*_call(_add("template_transform", "t", {
            "template": "{{v}}",
            # Runtime source receipts are minted by the host at execution time
            # and are not an authorable reference scope.
            "inputs": {"v": {"scope": "source", "ref": "src1-deadbeef", "path": []}},
        })))
        status, issues, _normalized = validate_general_workflow_v2_definition(
            workflow_definition=tools.definition
        )
        self.assertEqual(status, "error")
        self.assertTrue(any(item.code == "workflow_value_ref_invalid" for item in issues))


# -- 2. generation and continuous editing ----------------------------------
class TestGraphToolsAndHostIds(unittest.TestCase):
    def _tools(self):
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        return WorkflowV2GraphTools({})

    def test_the_host_assigns_ids_and_rewrites_value_references(self) -> None:
        tools = self._tools()
        tools.execute(*_call(START))
        result = tools.execute(*_call(OUT_FROM_START))
        self.assertEqual(result["node_id"], "out_2")
        output_node = tools.definition["nodes"][1]
        ref = output_node["config"]["fields"][0]["value_ref"]
        # The model wrote the client handle; the host stored its own id.
        self.assertEqual(ref["node_id"], "start_1")

    def test_a_reference_to_an_unknown_step_fails_the_call(self) -> None:
        tools = self._tools()
        with self.assertRaises(ValueError) as error:
            tools.execute(*_call(_add("template_transform", "t", {
                "template": "{{v}}", "inputs": {"v": _ref("nope", "text")},
            })))
        self.assertIn("unknown step reference", str(error.exception))

    def test_a_client_ref_cannot_be_reused(self) -> None:
        tools = self._tools()
        tools.execute(*_call(START))
        with self.assertRaises(ValueError) as error:
            tools.execute(*_call(START))
        self.assertIn("duplicate client_ref", str(error.exception))

    def test_all_node_types_can_be_built_and_edited(self) -> None:
        from app.services.general_workflow_v2_registry import NODE_SPECS

        tools = self._tools()
        for call in _NODE_CALLS:
            tools.execute(*_call(call))
        built = {node["type"] for node in tools.definition["nodes"]}
        self.assertEqual(built, set(NODE_SPECS))
        # The iteration body is materialised by the host too, with its own ids.
        iteration = next(node for node in tools.definition["nodes"] if node["type"] == "iteration")
        body_ids = [child["id"] for child in iteration["config"]["body"]["nodes"]]
        self.assertTrue(all(item and item not in ("body_tpl", "") for item in body_ids))
        self.assertEqual(iteration["config"]["body"]["output_ref"]["node_id"], body_ids[0])

    def test_update_delete_and_disconnect_are_deterministic(self) -> None:
        tools = self._tools()
        tools.execute(*_call(START))
        tools.execute(*_call(OUT_FROM_START))
        tools.execute(*_call(_connect("s", "o")))
        self.assertEqual(len(tools.definition["edges"]), 1)
        tools.execute("disconnect_workflow_nodes", {"source_ref": "s", "target_ref": "o"})
        self.assertEqual(tools.definition["edges"], [])
        tools.execute("update_workflow_node", {"node_ref": "s", "label": "新的开始"})
        self.assertEqual(tools.definition["nodes"][0]["label"], "新的开始")
        tools.execute("delete_workflow_node", {"node_ref": "o"})
        self.assertEqual([node["id"] for node in tools.definition["nodes"]], ["start_1"])

    def test_deleting_a_step_removes_its_edges(self) -> None:
        tools = self._tools()
        tools.execute(*_call(START))
        tools.execute(*_call(OUT_FROM_START))
        tools.execute(*_call(_connect("s", "o")))
        tools.execute("delete_workflow_node", {"node_ref": "s"})
        self.assertEqual(tools.definition["edges"], [])


def _call(entry: dict) -> tuple:
    return entry["name"], deepcopy(entry["arguments"])


OUT_FROM_START = _add(
    "output", "o",
    {"fields": [{
        "key": "answer", "label": "回答", "value_ref": _ref("s", "question"),
        "primary": True, "nullable": False,
    }]},
    "输出",
)

_NODE_CALLS = [
    START,
    _add("document_extract", "doc", {"file_ref": _ref("s", "files"), "input_mode": "list"}),
    _add("grounded_structure_extract", "grounded", {
        "file_ref": _ref("s", "files"),
        "schema_ref": "clinical_fact/v1",
        "scope": "medication",
        "exact_only": True,
    }),
    _add("list_operator", "lst", {"list_ref": _ref("doc", "items"), "slice": {"offset": 0, "limit": 50}}),
    _add("iteration", "iter", {
        "items_ref": _ref("lst", "items"),
        "max_concurrency": 2,
        "body": {
            "nodes": [{
                "type": "template_transform", "client_ref": "body_tpl", "label": "逐项",
                "config": {"template": "摘要：{{t}}", "inputs": {"t": {"scope": "iteration", "output_key": "item", "path": ["text"]}}},
            }],
            "edges": [],
            "output_ref": _ref("body_tpl", "text"),
        },
    }),
    KB,
    LLM,
    _add("condition", "cond", {
        "left_ref": _ref("gen", "text"),
        "cases": [{"case_id": "high", "label": "高风险", "operator": "contains", "right": "高"}],
        "else_label": "其他",
    }),
    _add("external_action", "ext", {
        "connection_id": "conn-1", "operation_id": "op-1", "effect": "read", "input_mapping": {},
    }),
    _add("template_transform", "tpl", {"template": "低风险：{{v}}", "inputs": {"v": _ref("gen", "text")}}),
    _add("merge", "mrg", {
        "mode": "first_active",
        "inputs": [
            {"key": "high", "value_ref": _ref("ext", "status")},
            {"key": "low", "value_ref": _ref("tpl", "text")},
        ],
    }),
    _add("skill", "sk", {"skill_id": "sk-child", "input_mapping": {}}),
    _add("output", "o", {"fields": [{
        "key": "answer", "label": "回答", "value_ref": _ref("sk", "text"),
        "primary": True, "nullable": False,
    }]}),
]


# -- 3. catalog-only refs --------------------------------------------------
class TestCatalogOnlyReferences(unittest.TestCase):
    def _validate(self, definition, *, session_resources=None, operation_catalog=None, write_capable=None):
        from app.services.general_authoring_session_service import validate_candidate_for_session

        candidate = {
            "object_type": "workflow",
            "display_name": "流程",
            "description": "d",
            "workflow_spec": {"format": V2, "workflow_definition": definition},
            "environment_requirements": [],
        }
        session = {
            "object_type": "workflow", "operation": "create", "workflow_format": V2,
            "resources": list(session_resources or []), "base": None,
        }
        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value=operation_catalog or {"connections": []},
             ), \
             patch(f"{_V2}.workflow_v2_write_capable_skill_ids", return_value=set(write_capable or ())):
            return validate_candidate_for_session(
                MagicMock(), session=session, candidate=candidate, user_id="u1", is_admin=False,
            )

    def _kb_graph(self, doc_id="doc-1"):
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        tools = WorkflowV2GraphTools({})
        tools.execute(*_call(_add("start_input", "s", {"fields": [
            {"key": "question", "label": "问题", "type": "text", "required": True}]})))
        tools.execute(*_call(_add("knowledge_retrieval", "kb", {
            "query_ref": _ref("s", "question"),
            "scope_refs": [{"kind": "document", "id": doc_id}],
        })))
        tools.execute(*_call(_add("output", "o", {"fields": [{
            "key": "answer", "label": "回答", "value_ref": _ref("kb", "text"),
            "primary": True, "nullable": False}]})))
        tools.execute(*_call(_connect("s", "kb")))
        tools.execute(*_call(_connect("kb", "o")))
        return tools.definition

    def test_a_document_outside_the_session_resources_is_denied(self) -> None:
        with patch(f"{_V2}.DbDependencyResolver") as resolver:
            resolver.return_value.resolve_knowledge_scope.return_value = {
                "scope_refs": [], "resolved_doc_ids": ["doc-9"], "documents": [],
            }
            resolver.return_value.resolve_model_route.return_value = {"task_name": "general_task"}
            blocking = self._validate(self._kb_graph("doc-9"), session_resources=[{"doc_id": "doc-1"}])
        self.assertTrue(any("resource_access_denied" in item for item in blocking))

    def test_an_authorized_document_passes(self) -> None:
        with patch(f"{_V2}.DbDependencyResolver") as resolver:
            resolver.return_value.resolve_knowledge_scope.return_value = {
                "scope_refs": [], "resolved_doc_ids": ["doc-1"], "documents": [],
            }
            resolver.return_value.resolve_model_route.return_value = {"task_name": "general_task"}
            blocking = self._validate(self._kb_graph("doc-1"), session_resources=[{"doc_id": "doc-1"}])
        self.assertEqual(blocking, [])

    def test_an_unresolvable_document_blocks_the_candidate(self) -> None:
        from app.services.general_workflow_v2_service import DependencyUnavailable

        with patch(f"{_V2}.DbDependencyResolver") as resolver:
            resolver.return_value.resolve_knowledge_scope.side_effect = DependencyUnavailable(
                "workflow_knowledge_not_indexed", "document doc-1 is not indexed",
            )
            resolver.return_value.resolve_model_route.return_value = {"task_name": "general_task"}
            blocking = self._validate(self._kb_graph("doc-1"), session_resources=[{"doc_id": "doc-1"}])
        self.assertTrue(any("workflow_knowledge_not_indexed" in item for item in blocking))

    def test_a_collection_that_is_not_an_authorized_resource_needs_configuration(self) -> None:
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        tools = WorkflowV2GraphTools({})
        tools.execute(*_call(_add("start_input", "s", {"fields": [
            {"key": "question", "label": "问题", "type": "text", "required": True}]})))
        tools.execute(*_call(_add("knowledge_retrieval", "kb", {
            "query_ref": _ref("s", "question"),
            "scope_refs": [{"kind": "collection", "id": "folder-1"}],
        })))
        tools.execute(*_call(_add("output", "o", {"fields": [{
            "key": "answer", "label": "回答", "value_ref": _ref("kb", "text"),
            "primary": True, "nullable": False}]})))
        tools.execute(*_call(_connect("s", "kb")))
        tools.execute(*_call(_connect("kb", "o")))
        with patch(f"{_V2}.DbDependencyResolver") as resolver:
            resolver.return_value.resolve_knowledge_scope.return_value = {
                "scope_refs": [], "resolved_doc_ids": ["doc-1"], "documents": [],
            }
            resolver.return_value.resolve_model_route.return_value = {"task_name": "general_task"}
            blocking = self._validate(tools.definition, session_resources=[{"doc_id": "doc-1"}])
        self.assertTrue(any("needs_configuration" in item for item in blocking))

    def _external_graph(self, operation_id="op-1"):
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        tools = WorkflowV2GraphTools({})
        tools.execute(*_call(_add("start_input", "s", {"fields": [
            {"key": "question", "label": "问题", "type": "text", "required": True}]})))
        tools.execute(*_call(_add("external_action", "ext", {
            "connection_id": "conn-1", "operation_id": operation_id, "effect": "read", "input_mapping": {},
        })))
        tools.execute(*_call(_add("output", "o", {"fields": [{
            "key": "answer", "label": "回答", "value_ref": _ref("ext", "status"),
            "primary": True, "nullable": False}]})))
        tools.execute(*_call(_connect("s", "ext")))
        tools.execute(*_call(_connect("ext", "o")))
        return tools.definition

    def _catalog(self, operation_id="op-1"):
        return {"connections": [{
            "connection_id": "conn-1", "display_name": "工单系统",
            "operations": [{"operation_id": operation_id, "display_name": "查询", "effect": "read"}],
        }]}

    def test_an_operation_outside_the_catalog_needs_configuration(self) -> None:
        with patch(f"{_V2}.DbDependencyResolver") as resolver:
            resolver.return_value.resolve_external_operation.return_value = {
                "connection_id": "conn-1", "operation_id": "op-9", "effect": "read",
                "config_revision": 1, "contract_snapshot": {"effect": "read", "request_fields": []},
            }
            blocking = self._validate(
                self._external_graph("op-9"), operation_catalog=self._catalog("op-1"),
            )
        self.assertTrue(any("needs_configuration" in item for item in blocking))

    def test_an_inactive_or_unready_connection_blocks_the_candidate(self) -> None:
        from app.services.general_workflow_v2_service import DependencyUnavailable

        with patch(f"{_V2}.DbDependencyResolver") as resolver:
            resolver.return_value.resolve_external_operation.side_effect = DependencyUnavailable(
                "connection_not_ready", "connection conn-1 must be checked again",
            )
            blocking = self._validate(
                self._external_graph(), operation_catalog=self._catalog(),
            )
        self.assertTrue(any("connection_not_ready" in item for item in blocking))

    def test_a_catalog_operation_passes(self) -> None:
        with patch(f"{_V2}.DbDependencyResolver") as resolver:
            resolver.return_value.resolve_external_operation.return_value = {
                "connection_id": "conn-1", "operation_id": "op-1", "effect": "read",
                "config_revision": 1, "contract_snapshot": {"effect": "read", "request_fields": []},
            }
            blocking = self._validate(self._external_graph(), operation_catalog=self._catalog())
        self.assertEqual(blocking, [])


# -- 4. the M3 write-capable child boundary --------------------------------
class TestWriteCapableChildBoundary(unittest.TestCase):
    def _skill_graph(self):
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        tools = WorkflowV2GraphTools({})
        tools.execute(*_call(_add("start_input", "s", {"fields": [
            {"key": "question", "label": "问题", "type": "text", "required": True}]})))
        tools.execute(*_call(_add("skill", "sk", {"skill_id": "sk-child", "input_mapping": {}})))
        tools.execute(*_call(_add("output", "o", {"fields": [{
            "key": "answer", "label": "回答", "value_ref": _ref("sk", "text"),
            "primary": True, "nullable": False}]})))
        tools.execute(*_call(_connect("s", "sk")))
        tools.execute(*_call(_connect("sk", "o")))
        return tools.definition

    def _validate(self, *, write_capable):
        from app.services.general_authoring_session_service import validate_candidate_for_session

        candidate = {
            "object_type": "workflow", "display_name": "流程", "description": "d",
            "workflow_spec": {"format": V2, "workflow_definition": self._skill_graph()},
            "environment_requirements": [],
        }
        session = {
            "object_type": "workflow", "operation": "create", "workflow_format": V2,
            "resources": [], "base": None,
        }
        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value={"connections": []},
             ), \
             patch(f"{_V2}.DbDependencyResolver") as resolver, \
             patch(
                 f"{_V2}.build_workflow_v2_skill_catalog",
                 return_value=[{
                     "skill_id": "sk-child", "display_name": "子能力",
                     "callable": not write_capable, "input_fields": [],
                 }],
             ), \
             patch(
                 f"{_V2}.workflow_v2_write_capable_skill_ids",
                 return_value={"sk-child"} if write_capable else set(),
             ):
            resolver.return_value.resolve_skill.return_value = {
                "skill_id": "sk-child", "skill_version_id": "sv-child", "version_label": "v1",
                "runtime_mode": "default",
                "external_bindings": [],
                "external_write_capable": write_capable,
                "input_schema": {"fields": []},
            }
            return validate_candidate_for_session(
                MagicMock(), session=session, candidate=candidate, user_id="u1", is_admin=False,
            )

    def test_a_write_capable_child_is_blocked_at_authoring_time(self) -> None:
        blocking = self._validate(write_capable=True)
        self.assertTrue(any("unsupported_runtime_capability" in item for item in blocking))
        # The author is told what to use instead, not left with a graph that
        # only fails at run time.
        self.assertTrue(any("获取外部数据或写入外部系统" in item for item in blocking))

    def test_a_read_only_child_freezes_normally(self) -> None:
        self.assertEqual(self._validate(write_capable=False), [])

    def test_the_catalog_marks_a_write_capable_capability_as_not_callable(self) -> None:
        from app.services.general_workflow_v2_service import build_workflow_v2_skill_catalog

        rows = [{"skill_id": "sk-a", "skill_name": "只读能力"}, {"skill_id": "sk-b", "skill_name": "会写能力"}]
        resolved = {
            "sk-a": {"input_schema": {"fields": []}, "external_write_capable": False},
            "sk-b": {"input_schema": {"fields": []}, "external_write_capable": True},
        }
        with patch(f"{_V2}.fetch_all", return_value=rows), \
             patch(f"{_V2}.DbDependencyResolver") as resolver:
            resolver.return_value.resolve_skill.side_effect = lambda *, node_id, skill_id: resolved[skill_id]
            catalog = build_workflow_v2_skill_catalog(MagicMock(), user_id="u1", is_admin=False)
        by_id = {item["skill_id"]: item for item in catalog}
        self.assertTrue(by_id["sk-a"]["callable"])
        self.assertFalse(by_id["sk-b"]["callable"])
        self.assertEqual(by_id["sk-b"]["not_callable_reason"], "external_write")


# -- 5. format dispatch and the feature flag -------------------------------
class TestFormatDispatch(unittest.TestCase):
    def test_a_new_workflow_is_v2_only_while_the_flag_is_on(self) -> None:
        from app.services.general_authoring_session_service import create_session

        for enabled, expected in ((True, V2), (False, V1)):
            store = _store()
            with patch(f"{_SESSION}._resolve_route", return_value=MagicMock()), \
                 patch(f"{_SESSION}.route_is_qualified", return_value=True), \
                 patch(f"{_SESSION}._runtime_model_ready", return_value=True), \
                 patch(f"{_V2}.workflow_v2_enabled", return_value=enabled):
                session = create_session(
                    MagicMock(),
                    payload={
                        "request_id": "req_v2testx", "object_type": "workflow",
                        "operation": "create", "description": "流程", "resources": [],
                    },
                    user_id="u1", is_admin=False, store=store,
                )
            self.assertEqual(session["workflow_format"], expected)

    def test_a_v1_baseline_stays_v1_and_is_never_auto_upgraded(self) -> None:
        from app.services.general_authoring_session_service import project_baseline_snapshot

        row = _baseline_row(json.dumps({"format": V1, "nodes": [], "edges": []}))
        with patch(f"{_SESSION}.fetch_one", return_value=row):
            projected = project_baseline_snapshot(
                MagicMock(), skill_id="sk-1", version_id="sv-1", user_id="u1", is_admin=False,
            )
        self.assertEqual(projected["base"]["workflow_format"], V1)
        self.assertNotIn("format", projected["snapshot"]["workflow_spec"])

    def test_a_v2_baseline_projects_a_v2_candidate(self) -> None:
        from app.services.general_authoring_session_service import project_baseline_snapshot

        definition = {
            "format": V2, "schema_version": 1,
            "nodes": [{"id": "start_1", "type": "start_input", "node_version": 1, "label": "开始",
                       "position": {"x": 0, "y": 0}, "config": {"fields": []},
                       "error_policy": {"mode": "stop", "max_attempts": 1}}],
            "edges": [],
            "frozen_dependencies": {"skills": {}, "knowledge_scopes": {}},
        }
        row = _baseline_row(json.dumps(definition), is_published=1)
        with patch(f"{_SESSION}.fetch_one", return_value=row), \
             patch(f"{_V2}.workflow_v2_enabled", return_value=True):
            projected = project_baseline_snapshot(
                MagicMock(), skill_id="sk-1", version_id="sv-1", user_id="u1", is_admin=False,
            )
        self.assertEqual(projected["base"]["workflow_format"], V2)
        self.assertTrue(projected["base"]["was_active_published"])
        spec = projected["snapshot"]["workflow_spec"]
        self.assertEqual(spec["format"], V2)
        # The baseline's frozen manifest is never carried into an editable draft.
        self.assertIsNone(spec["workflow_definition"]["frozen_dependencies"])

    def test_a_v2_baseline_is_blocked_while_the_flag_is_off(self) -> None:
        from app.services.general_authoring_session_service import (
            AuthoringError,
            project_baseline_snapshot,
        )

        row = _baseline_row(json.dumps({"format": V2, "schema_version": 1, "nodes": [], "edges": []}))
        with patch(f"{_SESSION}.fetch_one", return_value=row), \
             patch(f"{_V2}.workflow_v2_enabled", return_value=False):
            with self.assertRaises(AuthoringError) as error:
                project_baseline_snapshot(
                    MagicMock(), skill_id="sk-1", version_id="sv-1", user_id="u1", is_admin=False,
                )
        self.assertEqual(error.exception.reason_code, "workflow_v2_disabled")

    def test_an_unknown_baseline_format_is_refused(self) -> None:
        from app.services.general_authoring_session_service import (
            AuthoringError,
            project_baseline_snapshot,
        )

        row = _baseline_row(json.dumps({"format": "general_workflow_v9", "nodes": [], "edges": []}))
        with patch(f"{_SESSION}.fetch_one", return_value=row):
            with self.assertRaises(AuthoringError) as error:
                project_baseline_snapshot(
                    MagicMock(), skill_id="sk-1", version_id="sv-1", user_id="u1", is_admin=False,
                )
        self.assertEqual(error.exception.reason_code, "unsupported_runtime_capability")

    def test_a_v2_turn_is_blocked_while_the_flag_is_off(self) -> None:
        store = _store()
        _session(store)
        from app.services.general_authoring_session_service import run_turn

        with patch(f"{_SESSION}._assert_route_stable", return_value=MagicMock()), \
             patch(f"{_V2}.workflow_v2_enabled", return_value=False), \
             patch(f"{_V2}.build_workflow_v2_skill_catalog", return_value=[]), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value={"connections": []},
             ):
            updated = run_turn(
                MagicMock(), session_id="gas_v2", turn_id="t_v2_0001", expected_revision=0,
                message="生成流程", user_id="u1", is_admin=False, store=store,
                llm_client=_ScriptedModel(MINIMAL_ROUNDS),
            )
        self.assertEqual(updated["revision"], 0)
        self.assertEqual(updated["active_turn"]["state"], "failed")


def _baseline_row(compiled_dsl_json: str, *, is_published: int = 0) -> dict:
    return {
        "skill_id": "sk-1", "skill_name": "流程", "execution_profile": "general_flexible",
        "owner_user_id": "u1", "updated_by": "u1", "visibility_scope": "user", "status": "published",
        "skill_version_id": "sv-1", "runtime_mode": "workflow", "execution_protocol": None,
        "is_published": is_published, "clinical_intent": "说明", "logic_notes": "",
        "input_schema_json": "{}", "output_schema_json": "{}",
        "compiled_dsl_json": compiled_dsl_json, "bundle_root_path": None, "package_id": None,
        "agent_policy_json": None, "authoring_meta_json": None,
    }


# -- 6. turn atomicity -----------------------------------------------------
class TestTurnAtomicity(unittest.TestCase):
    def test_a_first_turn_produces_one_validated_revision(self) -> None:
        store = _store()
        _session(store)
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            updated = _run_turn(store, harness)
        self.assertEqual(updated["revision"], 1)
        self.assertEqual(updated["workflow_format"], V2)
        definition = updated["current"]["workflow_spec"]["workflow_definition"]
        self.assertEqual(definition["format"], V2)
        self.assertEqual(len(definition["nodes"]), 3)

    def test_an_invalid_candidate_leaves_the_previous_revision_untouched(self) -> None:
        store = _store()
        _session(store)
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            _run_turn(store, harness)
        broken = [[
            _add("llm", "orphan", {
                "prompt_template": "x {{q}}",
                "inputs": {"q": _ref("nope", "question")},
                "output": {"mode": "text", "json_schema": None},
                "generation": {"temperature": 0.2, "max_tokens": 1024},
            }),
            {"name": "finalize_workflow_candidate", "arguments": {"summary": "坏图"}},
        ]]
        with _TurnHarness(broken) as harness:
            updated = _run_turn(store, harness, expected_revision=1, turn_id="t_v2_0002")
        self.assertEqual(updated["revision"], 1)
        self.assertEqual(updated["active_turn"]["state"], "failed")
        self.assertEqual(len(updated["current"]["workflow_spec"]["workflow_definition"]["nodes"]), 3)

    def test_a_second_turn_edits_the_same_candidate_and_keeps_host_ids(self) -> None:
        store = _store()
        _session(store)
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            first = _run_turn(store, harness)
        first_ids = [node["id"] for node in first["current"]["workflow_spec"]["workflow_definition"]["nodes"]]
        self.assertEqual(first_ids, ["start_1", "gen_2", "out_3"])
        with _TurnHarness([_rename("gen_2")]) as harness:
            # The second turn's model context carries the host ids it must edit.
            second = _run_turn(store, harness, expected_revision=1, turn_id="t_v2_0002")
            self.assertEqual(
                [node["id"] for node in harness.model.model_context["current_graph"]["nodes"]],
                first_ids,
            )
        second_nodes = second["current"]["workflow_spec"]["workflow_definition"]["nodes"]
        self.assertEqual(second["revision"], 2)
        self.assertEqual([node["id"] for node in second_nodes], first_ids)
        self.assertEqual(next(n for n in second_nodes if n["id"] == "gen_2")["label"], "改名")

    def test_a_stale_client_handle_from_an_earlier_turn_does_not_resolve(self) -> None:
        store = _store()
        _session(store)
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            _run_turn(store, harness)
        with _TurnHarness([_rename("gen")]) as harness:
            updated = _run_turn(store, harness, expected_revision=1, turn_id="t_v2_0002")
        self.assertEqual(updated["revision"], 1)
        self.assertEqual(updated["active_turn"]["state"], "failed")
        nodes = updated["current"]["workflow_spec"]["workflow_definition"]["nodes"]
        self.assertEqual(next(n for n in nodes if n["id"] == "gen_2")["label"], "生成")

    def test_a_cancelled_turn_cannot_be_committed_late(self) -> None:
        from app.services.general_authoring_draft_store import DraftConflict
        from app.services.general_authoring_session_service import cancel_turn

        store = _store()
        _session(store)
        store.begin_turn(user_id="u1", session_id="gas_v2", turn_id="t_v2_0001", expected_revision=0)
        cancel_turn(MagicMock(), session_id="gas_v2", turn_id="t_v2_0001", user_id="u1", store=store)
        with self.assertRaises(DraftConflict):
            store.commit_turn(
                user_id="u1", session_id="gas_v2", turn_id="t_v2_0001", expected_revision=0,
                candidate={"object_type": "workflow"}, diff={"kind": "turn", "entries": []},
                validation={"blocking": []},
            )

    def test_undo_and_discard_stay_on_the_shared_session_owner(self) -> None:
        from app.services.general_authoring_session_service import discard_session, undo_session

        store = _store()
        _session(store)
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            _run_turn(store, harness)
        with _TurnHarness([_rename("gen_2")]) as harness:
            _run_turn(store, harness, expected_revision=1, turn_id="t_v2_0002")
        undone = undo_session(MagicMock(), session_id="gas_v2", expected_revision=2, user_id="u1", store=store)
        self.assertEqual(undone["revision"], 3)
        self.assertEqual(
            next(
                node for node in undone["current"]["workflow_spec"]["workflow_definition"]["nodes"]
                if node["id"] == "gen_2"
            )["label"],
            "生成",
        )
        discarded = discard_session(
            MagicMock(), session_id="gas_v2", expected_revision=3, user_id="u1", store=store,
        )
        self.assertIsNone(discarded["current"])


# -- 7. PUT /candidate shares the V2 validator -----------------------------
class TestManualCandidateSubmit(unittest.TestCase):
    def test_the_canvas_submit_uses_the_same_v2_validator(self) -> None:
        from app.services.general_authoring_session_service import submit_candidate

        store = _store()
        _session(store)
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            first = _run_turn(store, harness)
        candidate = deepcopy(first["current"])
        candidate["display_name"] = "手工改名"
        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value={"connections": []},
             ):
            updated = submit_candidate(
                MagicMock(), session_id="gas_v2", expected_revision=1, candidate=candidate,
                user_id="u1", is_admin=False, store=store,
            )
        self.assertEqual(updated["revision"], 2)
        self.assertEqual(updated["current"]["display_name"], "手工改名")

    def test_a_hand_written_invalid_graph_is_rejected_by_the_same_validator(self) -> None:
        from app.services.general_authoring_session_service import AuthoringError, submit_candidate

        store = _store()
        _session(store)
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            first = _run_turn(store, harness)
        candidate = deepcopy(first["current"])
        # Remove the output step: statically illegal under the frozen contract.
        definition = candidate["workflow_spec"]["workflow_definition"]
        definition["nodes"] = [node for node in definition["nodes"] if node["type"] != "output"]
        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value={"connections": []},
             ):
            with self.assertRaises(AuthoringError) as error:
                submit_candidate(
                    MagicMock(), session_id="gas_v2", expected_revision=1, candidate=candidate,
                    user_id="u1", is_admin=False, store=store,
                )
        self.assertEqual(error.exception.reason_code, "candidate_invalid")


# -- 8. Apply --------------------------------------------------------------
class TestApply(unittest.TestCase):
    def _candidate(self):
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        tools = WorkflowV2GraphTools({})
        tools.execute(*_call(_add("start_input", "s", {"fields": [
            {"key": "question", "label": "问题", "type": "text", "required": True}]})))
        tools.execute(*_call(_add("llm", "gen", {
            "prompt_template": "回答 {{q}}",
            "inputs": {"q": _ref("s", "question")},
            "output": {"mode": "text", "json_schema": None},
            "generation": {"temperature": 0.2, "max_tokens": 1024},
        })))
        tools.execute(*_call(_add("output", "o", {"fields": [{
            "key": "answer", "label": "回答", "value_ref": _ref("gen", "text"),
            "primary": True, "nullable": False}]})))
        tools.execute(*_call(_connect("s", "gen")))
        tools.execute(*_call(_connect("gen", "o")))
        return {
            "object_type": "workflow", "display_name": "问答流程", "description": "说明",
            "workflow_spec": {"format": V2, "workflow_definition": tools.definition},
            "environment_requirements": [],
        }

    def _session_payload(self, *, operation="create", base=None):
        return {
            "session_id": "gas_v2", "request_id": "req_v2testx", "object_type": "workflow",
            "operation": operation, "workflow_format": V2,
            "current_valid_snapshot": self._candidate(),
            "authoring_model_provenance": {"model_id": "m1", "provider_id": "p1", "config_version": 1},
            "resources": [], "base": base,
        }

    def _apply(self, session, *, existing=None, create_calls=None):
        from app.services.general_authoring_service import apply_session_candidate

        conn = MagicMock()
        conn.transaction.return_value.__enter__ = lambda _s: None
        conn.transaction.return_value.__exit__ = lambda _s, *a: False
        recorded: dict = {}

        def create_version(conn_arg, skill_id, payload, *, caller_is_admin=False):
            recorded["skill_id"] = skill_id
            recorded["payload"] = payload
            (create_calls if create_calls is not None else []).append(payload)
            return "sv-new"

        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value={"connections": []},
             ), \
             patch(f"{_SERVICE}._find_existing_apply", return_value=existing), \
             patch(f"{_SERVICE}._runtime_model_ready", return_value=True), \
             patch(f"{_SERVICE}._create_skill_record", return_value="sk-new"), \
             patch(f"{_SERVICE}._bind_resources"), \
             patch(f"{_SERVICE}._assert_baseline_unchanged"), \
             patch("app.services.skill_service.create_skill_version", side_effect=create_version), \
             patch("app.core.database.execute") as executed, \
             patch("app.core.database.fetch_one", return_value={
                 "skill_id": "sk-base", "visibility_scope": "user",
                 "owner_user_id": "u1", "updated_by": "u1",
             }):
            result = apply_session_candidate(conn, session=session, user_id="u1", is_admin=False)
        return result, recorded, executed

    def test_create_apply_writes_one_unpublished_v2_version(self) -> None:
        result, recorded, executed = self._apply(self._session_payload())
        self.assertEqual(result["skill_id"], "sk-new")
        self.assertEqual(result["version_id"], "sv-new")
        self.assertEqual(recorded["payload"]["runtime_mode"], "workflow")
        self.assertEqual(recorded["payload"]["workflow_definition"]["format"], V2)
        # The frozen manifest is produced by the host at Apply, not by the model.
        self.assertIsInstance(recorded["payload"]["workflow_definition"]["frozen_dependencies"], dict)
        statements = [str(call.args[1]) for call in executed.call_args_list]
        self.assertTrue(any("is_published = 0" in item for item in statements))
        self.assertFalse(any("is_published = 1" in item for item in statements))

    def test_the_editor_url_points_at_the_exact_v2_version(self) -> None:
        result, _recorded, _executed = self._apply(self._session_payload())
        self.assertIn("format=general_workflow_v2", result["editor_url"])
        self.assertIn("version_id=sv-new", result["editor_url"])
        self.assertIn("/skill-studio/flow/sk-new", result["editor_url"])

    def test_revise_creates_a_new_version_without_touching_the_baseline(self) -> None:
        base = {"skill_id": "sk-base", "version_id": "sv-base", "snapshot_hash": "h1"}
        result, recorded, executed = self._apply(
            self._session_payload(operation="revise", base=base)
        )
        self.assertEqual(result["skill_id"], "sk-base")
        self.assertEqual(result["version_id"], "sv-new")
        self.assertEqual(recorded["payload"]["version_label"], "authoring-revise")
        statements = [str(call.args[1]) for call in executed.call_args_list]
        # Exactly one write, and it targets the new version only.
        self.assertEqual(len(statements), 1)
        self.assertIn("is_published = 0", statements[0])
        self.assertEqual(executed.call_args_list[0].args[2][2], "sv-new")

    def test_an_apply_replay_returns_the_same_exact_version(self) -> None:
        existing = {"skill_id": "sk-new", "version_id": "sv-first"}
        result, _recorded, executed = self._apply(self._session_payload(), existing=existing)
        self.assertEqual(result["version_id"], "sv-first")
        self.assertIn("version_id=sv-first", result["editor_url"])
        self.assertIn("format=general_workflow_v2", result["editor_url"])
        executed.assert_not_called()

    def test_apply_revalidates_the_candidate_at_the_write_boundary(self) -> None:
        session = self._session_payload()
        definition = session["current_valid_snapshot"]["workflow_spec"]["workflow_definition"]
        definition["nodes"] = [node for node in definition["nodes"] if node["type"] != "output"]
        with self.assertRaises(ValueError) as error:
            self._apply(session)
        self.assertIn("candidate_invalid", str(error.exception))

    def test_apply_never_publishes_or_writes_a_test_proof(self) -> None:
        import inspect

        from app.services import general_authoring_service

        source = inspect.getsource(general_authoring_service)
        self.assertNotIn("workflow_v2_proof", source)
        self.assertNotIn("assert_workflow_v2_publish_proof", source)
        self.assertNotIn("publish_version", source)


# -- 9. V1 compatibility ---------------------------------------------------
class TestV1NotRegressed(unittest.TestCase):
    def test_the_v1_tool_contract_is_unchanged(self) -> None:
        from app.services.general_authoring_agent_service import _WORKFLOW_TOOL_SCHEMAS

        self.assertEqual(
            sorted(_WORKFLOW_TOOL_SCHEMAS),
            [
                "add_workflow_node", "connect_workflow_nodes", "delete_workflow_node",
                "disconnect_workflow_nodes", "finalize_workflow_candidate",
                "set_condition_branch", "update_workflow_node", "validate_workflow_candidate",
            ],
        )
        # V1 keeps its own six-node enum and its own `data`/`patch` arguments.
        self.assertEqual(
            _WORKFLOW_TOOL_SCHEMAS["add_workflow_node"]["properties"]["type"]["enum"],
            ["start_input", "knowledge_retrieval", "llm", "skill", "condition", "output"],
        )
        self.assertIn("data", _WORKFLOW_TOOL_SCHEMAS["add_workflow_node"]["properties"])

    def test_the_two_formats_do_not_share_a_tool_description(self) -> None:
        from app.services.general_authoring_agent_service import (
            _TOOL_DESCRIPTIONS,
            _V2_TOOL_DESCRIPTIONS,
            _tool_definitions,
            _WORKFLOW_TOOL_SCHEMAS,
            workflow_v2_tool_schemas,
        )

        v1 = _tool_definitions(["add_workflow_node"], _WORKFLOW_TOOL_SCHEMAS, _TOOL_DESCRIPTIONS)
        v2 = _tool_definitions(["add_workflow_node"], workflow_v2_tool_schemas(), _V2_TOOL_DESCRIPTIONS)
        self.assertIn("六类节点", v1[0]["function"]["description"])
        self.assertNotEqual(v1[0]["function"]["description"], v2[0]["function"]["description"])

    def test_a_v1_session_still_routes_to_the_v1_turn(self) -> None:
        from app.services.general_authoring_session_service import session_workflow_format

        self.assertEqual(session_workflow_format({"workflow_format": V1}), V1)
        # A session created before this build has no format and stays V1.
        self.assertEqual(session_workflow_format({}), V1)

    def test_candidate_format_is_read_from_the_snapshot_not_guessed(self) -> None:
        from app.services.general_authoring_session_service import candidate_workflow_format

        self.assertEqual(candidate_workflow_format({"workflow_spec": {"format": V2}}), V2)
        self.assertEqual(
            candidate_workflow_format({"workflow_spec": {"workflow_definition": {"format": V2}}}), V2
        )
        self.assertEqual(candidate_workflow_format({"workflow_spec": {}}), V1)
        self.assertEqual(candidate_workflow_format({}), V1)


# -- 10. one failed call fails the whole round (P1-1) ----------------------
class TestTurnIsAllOrNothing(unittest.TestCase):
    """A V2 round is a transaction.

    The editor mutates a graph in place, so "report the error and carry on" —
    which is right for whole-object setters — would let the model finalize a
    candidate that is half of what it asked for.
    """

    def test_a_failed_first_call_stops_the_round_before_finalize(self) -> None:
        store = _store()
        _session(store)
        rounds = [[
            # References a step that does not exist: the call fails...
            _add("llm", "orphan", {
                "prompt_template": "x {{q}}",
                "inputs": {"q": _ref("nope", "question")},
                "output": {"mode": "text", "json_schema": None},
                "generation": {"temperature": 0.2, "max_tokens": 1024},
            }),
            # ...and everything after it must not be applied either.
            *MINIMAL_ROUNDS[0],
        ]]
        with _TurnHarness(rounds) as harness:
            updated = _run_turn(store, harness)
        self.assertEqual(updated["revision"], 0)
        self.assertIsNone(updated["current"])
        self.assertEqual(updated["active_turn"]["state"], "failed")
        self.assertIsNone(updated["last_diff"])

    def test_a_failed_later_call_does_not_commit_the_edits_before_it(self) -> None:
        store = _store()
        _session(store)
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            first = _run_turn(store, harness)
        before = deepcopy(first["current"])
        rounds = [[
            {"name": "update_workflow_node", "arguments": {"node_ref": "gen_2", "label": "不应提交的改名"}},
            # New config points at a step that does not exist.
            {"name": "update_workflow_node", "arguments": {
                "node_ref": "gen_2",
                "config": {
                    "prompt_template": "x {{q}}",
                    "inputs": {"q": _ref("nope", "question")},
                    "output": {"mode": "text", "json_schema": None},
                    "generation": {"temperature": 0.2, "max_tokens": 1024},
                },
            }},
            {"name": "finalize_workflow_candidate", "arguments": {"summary": "半图"}},
        ]]
        with _TurnHarness(rounds) as harness:
            updated = _run_turn(store, harness, expected_revision=1, turn_id="t_v2_0002")
        self.assertEqual(updated["revision"], 1)
        self.assertEqual(updated["active_turn"]["state"], "failed")
        self.assertEqual(updated["current"], before)
        self.assertEqual(updated["last_diff"], first["last_diff"])

    def test_a_rejected_tool_argument_also_fails_the_round(self) -> None:
        store = _store()
        _session(store)
        rounds = [[
            {"name": "add_workflow_node", "arguments": {
                "type": "start_input", "client_ref": "s", "label": "开始",
                "config": {"fields": []}, "position": {"x": 10, "y": 20},
            }},
            *MINIMAL_ROUNDS[0],
        ]]
        with _TurnHarness(rounds) as harness:
            updated = _run_turn(store, harness)
        self.assertEqual(updated["revision"], 0)
        self.assertIsNone(updated["current"])

    def test_an_unknown_tool_name_fails_the_round(self) -> None:
        store = _store()
        _session(store)
        rounds = [[{"name": "publish_workflow", "arguments": {}}, *MINIMAL_ROUNDS[0]]]
        with _TurnHarness(rounds) as harness:
            updated = _run_turn(store, harness)
        self.assertEqual(updated["revision"], 0)
        self.assertIsNone(updated["current"])

    def test_a_failed_builder_call_leaves_no_partial_editor_state(self) -> None:
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        tools = WorkflowV2GraphTools({})
        tools.execute(*_call(START))
        broken_iteration = _add("iteration", "iter", {
            "items_ref": _ref("s", "files"),
            "max_concurrency": 2,
            "body": {
                "nodes": [{
                    "type": "template_transform", "client_ref": "body_tpl", "label": "逐项",
                    "config": {"template": "{{t}}", "inputs": {"t": {"scope": "iteration", "output_key": "item", "path": []}}},
                }],
                # The edge names a step that does not exist, so the call fails
                # after the body child was already registered.
                "edges": [{"source_ref": "body_tpl", "target_ref": "nope"}],
                "output_ref": _ref("body_tpl", "text"),
            },
        })
        with self.assertRaises(ValueError):
            tools.execute(*_call(broken_iteration))
        self.assertEqual([node["id"] for node in tools.definition["nodes"]], ["start_1"])
        # The burnt client handle is free again: nothing from the failed call survived.
        tools.execute(*_call(broken_iteration | {"arguments": {
            **broken_iteration["arguments"],
            "config": {
                **broken_iteration["arguments"]["config"],
                "body": {**broken_iteration["arguments"]["config"]["body"], "edges": []},
            },
        }}))
        self.assertEqual([node["type"] for node in tools.definition["nodes"]], ["start_input", "iteration"])

    def test_the_tolerant_loop_contract_is_unchanged_for_the_other_formats(self) -> None:
        """V1/Skill tools are whole-object setters; they keep repair-and-retry."""
        from app.services.general_authoring_agent_service import AuthoringToolLoop

        calls: list[str] = []

        def executor(name, args):
            calls.append(name)
            if name == "boom":
                raise ValueError("nope")
            return {"ok": True, "summary": "done"}

        schemas = {"boom": {"type": "object", "properties": {}, "required": []},
                   "done": {"type": "object", "properties": {}, "required": []}}
        loop = AuthoringToolLoop(
            llm_client=_ScriptedModel([[{"name": "boom", "arguments": {}}, {"name": "done", "arguments": {}}]]),
            resolved=MagicMock(),
            source_context={},
        )
        result = loop.run(
            system_prompt="s", user_message="u", tool_names=list(schemas), schemas=schemas,
            executor=executor, finalize_tool="done",
        )
        self.assertEqual(calls, ["boom", "done"])
        self.assertEqual(result["trace"][0], {"tool": "boom", "ok": False})


# -- 11. the host owns the format (P1-2) -----------------------------------
class TestFormatIsLockedByTheHost(unittest.TestCase):
    def _candidate(self, declared):
        candidate = {
            "object_type": "workflow", "display_name": "流程", "description": "d",
            "workflow_spec": {"workflow_definition": {"format": V2, "nodes": [], "edges": []}},
            "environment_requirements": [],
        }
        if declared is not None:
            candidate["workflow_spec"]["format"] = declared
        return candidate

    def _validate(self, session_format, declared):
        from app.services.general_authoring_session_service import validate_candidate_for_session

        session = {
            "object_type": "workflow", "operation": "create",
            "workflow_format": session_format, "resources": [], "base": None,
        }
        with patch(f"{_V2}.workflow_v2_enabled", return_value=True):
            return validate_candidate_for_session(
                MagicMock(), session=session, candidate=self._candidate(declared),
                user_id="u1", is_admin=False,
            )

    def test_a_v2_session_refuses_a_candidate_that_claims_v1(self) -> None:
        blocking = self._validate(V2, V1)
        self.assertTrue(any("流程格式与当前会话不一致" in item for item in blocking))

    def test_a_v1_session_refuses_a_candidate_that_claims_v2(self) -> None:
        blocking = self._validate(V1, V2)
        self.assertTrue(any("流程格式与当前会话不一致" in item for item in blocking))

    def test_an_unknown_declared_format_is_refused(self) -> None:
        blocking = self._validate(V2, "general_workflow_v9")
        self.assertTrue(any("general_workflow_v9" in item for item in blocking))

    def test_a_session_created_before_this_build_still_validates_as_v1(self) -> None:
        from app.services.general_authoring_session_service import validate_candidate_for_session

        session = {"object_type": "workflow", "operation": "create", "resources": [], "base": None}
        legacy = {
            "object_type": "workflow", "display_name": "流程", "description": "d",
            "workflow_spec": {"workflow_definition": {"format": V1, "nodes": [], "edges": []}},
            "environment_requirements": [],
        }
        with patch(f"{_SESSION}.validate_workflow_candidate", return_value=["v1_called"]) as v1:
            blocking = validate_candidate_for_session(
                MagicMock(), session=session, candidate=legacy, user_id="u1", is_admin=False,
            )
        self.assertEqual(blocking, ["v1_called"])
        self.assertEqual(v1.call_count, 1)

    def test_apply_refuses_a_candidate_whose_format_was_swapped(self) -> None:
        """The exact reproduction from the interim audit."""
        from app.services.general_authoring_service import apply_session_candidate

        session = _apply_session(operation="create")
        session["current_valid_snapshot"]["workflow_spec"]["format"] = V1
        conn = _apply_conn()
        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(f"{_SERVICE}._find_existing_apply", return_value=None), \
             patch("app.services.skill_service.create_skill_version") as create_version:
            with self.assertRaises(ValueError) as error:
                apply_session_candidate(conn, session=session, user_id="u1", is_admin=False)
        self.assertIn("candidate_invalid", str(error.exception))
        create_version.assert_not_called()

    def test_a_put_cannot_declare_another_format(self) -> None:
        from app.services.general_authoring_session_service import AuthoringError, submit_candidate

        store = _store()
        _session(store)
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            first = _run_turn(store, harness)
        candidate = deepcopy(first["current"])
        candidate["workflow_spec"]["format"] = V1
        with patch(f"{_V2}.workflow_v2_enabled", return_value=True):
            with self.assertRaises(AuthoringError) as error:
                submit_candidate(
                    MagicMock(), session_id="gas_v2", expected_revision=1, candidate=candidate,
                    user_id="u1", is_admin=False, store=store,
                )
        self.assertEqual(error.exception.reason_code, "candidate_invalid")
        self.assertEqual(
            store.get_session(user_id="u1", session_id="gas_v2")["revision"], 1
        )


# -- 12. knowledge collections are library folders (P1-3) ------------------
class TestKnowledgeCollections(unittest.TestCase):
    def _collection_graph(self, collection_id="folder-1"):
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        tools = WorkflowV2GraphTools({})
        tools.execute(*_call(_add("start_input", "s", {"fields": [
            {"key": "question", "label": "问题", "type": "text", "required": True}]})))
        tools.execute(*_call(_add("knowledge_retrieval", "kb", {
            "query_ref": _ref("s", "question"),
            "scope_refs": [{"kind": "collection", "id": collection_id}],
        })))
        tools.execute(*_call(_add("output", "o", {"fields": [{
            "key": "answer", "label": "回答", "value_ref": _ref("kb", "text"),
            "primary": True, "nullable": False}]})))
        tools.execute(*_call(_connect("s", "kb")))
        tools.execute(*_call(_connect("kb", "o")))
        return tools.definition

    def _validate(self, definition, *, session, collections):
        from app.services.general_authoring_session_service import validate_candidate_for_session

        candidate = {
            "object_type": "workflow", "display_name": "流程", "description": "d",
            "workflow_spec": {"format": V2, "workflow_definition": definition},
            "environment_requirements": [],
        }
        payload = {**session, "collections": collections}
        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value={"connections": []},
             ), \
             patch(f"{_V2}.DbDependencyResolver") as resolver:
            resolver.return_value.resolve_knowledge_scope.return_value = {
                "scope_refs": [], "resolved_doc_ids": ["doc-1", "doc-2"], "documents": [],
            }
            resolver.return_value.resolve_model_route.return_value = {"task_name": "general_task"}
            return validate_candidate_for_session(
                MagicMock(), session=payload, candidate=candidate, user_id="u1", is_admin=False,
            )

    def test_a_collection_the_author_picked_is_usable(self) -> None:
        blocking = self._validate(
            self._collection_graph(),
            session={"object_type": "workflow", "operation": "create", "workflow_format": V2,
                     "resources": [], "base": None},
            collections=[{"collection_id": "folder-1", "display_name": "指南库"}],
        )
        self.assertEqual(blocking, [])

    def test_a_collection_outside_the_session_catalog_needs_configuration(self) -> None:
        blocking = self._validate(
            self._collection_graph("folder-9"),
            session={"object_type": "workflow", "operation": "create", "workflow_format": V2,
                     "resources": [], "base": None},
            collections=[{"collection_id": "folder-1"}],
        )
        self.assertTrue(any("needs_configuration" in item for item in blocking))

    def test_a_revise_keeps_the_baseline_collection_scope(self) -> None:
        blocking = self._validate(
            self._collection_graph(),
            session={"object_type": "workflow", "operation": "revise", "workflow_format": V2,
                     "resources": [], "base": {"skill_id": "sk-1"}},
            collections=[{"collection_id": "folder-1", "editable": False}],
        )
        self.assertEqual(blocking, [])

    def test_a_revise_cannot_widen_the_scope_with_a_new_collection(self) -> None:
        blocking = self._validate(
            self._collection_graph("folder-9"),
            session={"object_type": "workflow", "operation": "revise", "workflow_format": V2,
                     "resources": [], "base": {"skill_id": "sk-1"}},
            collections=[{"collection_id": "folder-1", "editable": False}],
        )
        self.assertTrue(any("原本就没有引用该知识集合" in item for item in blocking))

    def test_an_unsupported_scope_kind_is_rejected(self) -> None:
        definition = self._collection_graph()
        node = next(item for item in definition["nodes"] if item["type"] == "knowledge_retrieval")
        node["config"]["scope_refs"] = [{"kind": "everything", "id": "x"}]
        blocking = self._validate(
            definition,
            session={"object_type": "workflow", "operation": "create", "workflow_format": V2,
                     "resources": [], "base": None},
            collections=[],
        )
        self.assertTrue(any("不支持的知识范围类型" in item for item in blocking))

    def test_a_create_session_authorises_folders_through_the_library_owner(self) -> None:
        from app.services.general_authoring_session_service import create_session

        store = _store()
        with patch(f"{_SESSION}._resolve_route", return_value=MagicMock()), \
             patch(f"{_SESSION}.route_is_qualified", return_value=True), \
             patch(f"{_SESSION}._runtime_model_ready", return_value=True), \
             patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(
                 "app.services.library_folder_service.list_folders",
                 return_value=[{"folder_id": "folder-1", "folder_name": "指南库"}],
             ), \
             patch(
                 f"{_V2}.workflow_v2_collection_readiness",
                 return_value={"ready": True, "reason_code": None, "document_count": 3},
             ):
            session = create_session(
                MagicMock(),
                payload={
                    "request_id": "req_v2testx", "object_type": "workflow", "operation": "create",
                    "description": "流程", "resources": [],
                    "collections": [{"collection_id": "folder-1"}],
                },
                user_id="u1", is_admin=False, store=store,
            )
        self.assertEqual(session["collections"], [{
            "collection_id": "folder-1", "display_name": "指南库", "editable": True,
            "ready": True, "reason_code": None, "document_count": 3,
        }])

    def test_a_folder_the_user_cannot_see_is_refused(self) -> None:
        from app.services.general_authoring_session_service import create_session

        store = _store()
        with patch(f"{_SESSION}._resolve_route", return_value=MagicMock()), \
             patch(f"{_SESSION}.route_is_qualified", return_value=True), \
             patch(f"{_SESSION}._runtime_model_ready", return_value=True), \
             patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch("app.services.library_folder_service.list_folders", return_value=[]):
            with self.assertRaises(ValueError) as error:
                create_session(
                    MagicMock(),
                    payload={
                        "request_id": "req_v2testx", "object_type": "workflow", "operation": "create",
                        "description": "流程", "resources": [],
                        "collections": [{"collection_id": "folder-9"}],
                    },
                    user_id="u1", is_admin=False, store=store,
                )
        self.assertIn("resource_not_accessible", str(error.exception))

    def test_readiness_comes_from_the_m3_resolver_not_a_second_retriever(self) -> None:
        from app.services.general_workflow_v2_service import (
            DependencyUnavailable,
            workflow_v2_collection_readiness,
        )

        with patch(f"{_V2}.DbDependencyResolver") as resolver:
            resolver.return_value._readable_collection_documents.side_effect = DependencyUnavailable(
                "workflow_knowledge_not_indexed", "still indexing",
            )
            unready = workflow_v2_collection_readiness(
                MagicMock(), collection_id="folder-1", user_id="u1", is_admin=False,
            )
            resolver.return_value._readable_collection_documents.side_effect = None
            resolver.return_value._readable_collection_documents.return_value = [{}, {}]
            ready = workflow_v2_collection_readiness(
                MagicMock(), collection_id="folder-1", user_id="u1", is_admin=False,
            )
        self.assertEqual(unready, {"ready": False, "reason_code": "workflow_knowledge_not_indexed", "document_count": 0})
        self.assertEqual(ready, {"ready": True, "reason_code": None, "document_count": 2})

    def test_the_baseline_scope_is_captured_when_a_revise_session_starts(self) -> None:
        from app.services.general_authoring_session_service import _baseline_collection_ids

        snapshot = {"workflow_spec": {"workflow_definition": self._collection_graph("folder-7")}}
        self.assertEqual(
            _baseline_collection_ids(snapshot),
            [{"collection_id": "folder-7", "editable": False}],
        )

    def test_the_model_only_sees_opaque_collection_ids(self) -> None:
        store = _store()
        _session(store, collections=[{
            "collection_id": "folder-1", "display_name": "指南库", "ready": True, "document_count": 3,
        }])
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            _run_turn(store, harness)
            context = harness.model.model_context
        self.assertEqual(
            context["available_collections"],
            [{"id": "folder-1", "display_name": "指南库", "ready": True}],
        )
        self.assertNotIn("doc-1", json.dumps(context, ensure_ascii=False))


# -- 13. the tool contract is the registry (P1-4) --------------------------
class TestToolContractIsProjected(unittest.TestCase):
    def _tools(self):
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        return WorkflowV2GraphTools({})

    def test_every_node_type_takes_exactly_the_registry_config_keys(self) -> None:
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools
        from app.services.general_workflow_v2_registry import NODE_SPECS

        for node_type, spec in NODE_SPECS.items():
            legal = {key: None for key in spec.required_config_keys}
            with self.assertRaises(ValueError) as unknown:
                WorkflowV2GraphTools._assert_config_keys(node_type, {**legal, "forged": 1})
            self.assertIn("unknown fields", str(unknown.exception))
            if spec.required_config_keys:
                with self.assertRaises(ValueError) as missing:
                    WorkflowV2GraphTools._assert_config_keys(node_type, {})
                self.assertIn("missing required fields", str(missing.exception))
            # And the accepted set is the registry's, not a copy of it.
            WorkflowV2GraphTools._assert_config_keys(
                node_type, {key: None for key in spec.config_keys}
            )

    def test_an_unknown_config_field_fails_the_call(self) -> None:
        tools = self._tools()
        with self.assertRaises(ValueError) as error:
            tools.execute(*_call(_add("start_input", "s", {
                "fields": [{"key": "q", "label": "问题", "type": "text", "required": True}],
                "retention_days": 30,
            })))
        self.assertIn("retention_days", str(error.exception))
        self.assertEqual(tools.definition["nodes"], [])

    def test_a_condition_branch_must_be_one_the_node_declares(self) -> None:
        tools = self._tools()
        tools.execute(*_call(START))
        tools.execute(*_call(LLM_FROM_START))
        tools.execute(*_call(_add("condition", "cond", {
            "left_ref": _ref("gen", "text"),
            "cases": [{"case_id": "high", "label": "高风险", "operator": "contains", "right": "高"}],
            "else_label": "其他",
        })))
        tools.execute(*_call(OUT_FROM_START))
        for bad_port in (None, "default", "case:missing", "yes"):
            with self.assertRaises(ValueError):
                tools.execute(*_call(_connect("cond", "o", bad_port)))
        tools.execute(*_call(_connect("cond", "o", "case:high")))
        tools.execute(*_call(_connect("cond", "gen", "else")))
        self.assertEqual(
            sorted(edge["source_port"] for edge in tools.definition["edges"]),
            ["case:high", "else"],
        )

    def test_a_fixed_port_step_rejects_an_invented_branch(self) -> None:
        tools = self._tools()
        tools.execute(*_call(START))
        tools.execute(*_call(OUT_FROM_START))
        with self.assertRaises(ValueError) as error:
            tools.execute(*_call(_connect("s", "o", "else")))
        self.assertIn("no branch named", str(error.exception))

    def test_an_iteration_body_refuses_the_types_the_contract_forbids(self) -> None:
        from app.services.general_workflow_v2_registry import ITERATION_FORBIDDEN_TYPES

        tools = self._tools()
        tools.execute(*_call(START))
        for forbidden in sorted(ITERATION_FORBIDDEN_TYPES):
            with self.assertRaises(ValueError) as error:
                tools.execute(*_call(_add("iteration", f"iter_{forbidden}", {
                    "items_ref": _ref("s", "files"),
                    "max_concurrency": 2,
                    "body": {
                        "nodes": [{"type": forbidden, "client_ref": "child", "label": "x", "config": {}}],
                        "edges": [],
                        "output_ref": _ref("child", "text"),
                    },
                })))
            self.assertIn("iteration body", str(error.exception))

    def test_the_tool_schema_names_the_registry_config_keys(self) -> None:
        from app.services.general_authoring_agent_service import workflow_v2_tool_schemas
        from app.services.general_workflow_v2_registry import CASE_PORT_PREFIX, NODE_SPECS

        schemas = workflow_v2_tool_schemas()
        described = schemas["add_workflow_node"]["properties"]["config"]["description"]
        for node_type, spec in NODE_SPECS.items():
            self.assertIn(node_type, described)
            for key in spec.config_keys:
                self.assertIn(key, described)
        port = schemas["connect_workflow_nodes"]["properties"]["source_port"]["description"]
        self.assertIn(CASE_PORT_PREFIX, port)


LLM_FROM_START = _add("llm", "gen", {
    "prompt_template": "回答 {{q}}",
    "inputs": {"q": _ref("s", "question")},
    "output": {"mode": "text", "json_schema": None},
    "generation": {"temperature": 0.2, "max_tokens": 1024},
}, "生成")


# -- 14. Apply replay after a crash (P1-5) ---------------------------------
def _apply_conn():
    conn = MagicMock()
    conn.transaction.return_value.__enter__ = lambda _s: None
    conn.transaction.return_value.__exit__ = lambda _s, *a: False
    return conn


def _apply_candidate():
    from app.services.general_authoring_agent_service import WorkflowV2GraphTools

    tools = WorkflowV2GraphTools({})
    tools.execute(*_call(START))
    tools.execute(*_call(LLM_FROM_START))
    tools.execute(*_call(_add("output", "o", {"fields": [{
        "key": "answer", "label": "回答", "value_ref": _ref("gen", "text"),
        "primary": True, "nullable": False}]})))
    tools.execute(*_call(_connect("s", "gen")))
    tools.execute(*_call(_connect("gen", "o")))
    return {
        "object_type": "workflow", "display_name": "问答流程", "description": "说明",
        "workflow_spec": {"format": V2, "workflow_definition": tools.definition},
        "environment_requirements": [],
    }


def _apply_session(*, operation="create", base=None):
    return {
        "session_id": "gas_v2", "request_id": "req_v2testx", "object_type": "workflow",
        "operation": operation, "workflow_format": V2,
        "current_valid_snapshot": _apply_candidate(),
        "authoring_model_provenance": {"model_id": "m1", "provider_id": "p1", "config_version": 1},
        "resources": [], "collections": [], "base": base,
    }


class TestApplyReplayAfterACrash(unittest.TestCase):
    """DB committed, Redis ``finish`` lost, lease expired, user retries.

    A create Apply is found again through its stable skill_code.  A revise never
    creates a Skill, so it has to be found through the Version's own authoring
    meta — otherwise the retry silently produces a second Version.
    """

    def _run(self, session, *, versions, create_calls, conn=None):
        from app.services.general_authoring_service import apply_session_candidate

        conn = conn if conn is not None else _apply_conn()

        def create_version(conn_arg, skill_id, payload, *, caller_is_admin=False):
            create_calls.append(payload)
            return "sv-new"

        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value={"connections": []},
             ), \
             patch(f"{_SERVICE}.fetch_all", return_value=versions), \
             patch(f"{_SERVICE}._runtime_model_ready", return_value=True), \
             patch(f"{_SERVICE}._create_skill_record", return_value="sk-new"), \
             patch(f"{_SERVICE}._bind_resources"), \
             patch(f"{_SERVICE}._assert_baseline_unchanged"), \
             patch("app.services.skill_service.create_skill_version", side_effect=create_version), \
             patch("app.core.database.execute") as executed, \
             patch("app.core.database.fetch_one", return_value={
                 "skill_id": "sk-base", "visibility_scope": "user",
                 "owner_user_id": "u1", "updated_by": "u1",
             }):
            return apply_session_candidate(conn, session=session, user_id="u1", is_admin=False), executed

    def _committed_version(self, version_id="sv-new"):
        return [{
            "skill_id": "sk-base",
            "skill_version_id": version_id,
            "authoring_meta_json": json.dumps({
                "general_authoring_session_id": "gas_v2",
                "general_authoring_draft_id": "gas_v2",
            }),
        }]

    def _revise_replay(self, *, was_active_published):
        base = {
            "skill_id": "sk-base", "version_id": "sv-base", "snapshot_hash": "h1",
            "was_active_published": was_active_published,
        }
        session = _apply_session(operation="revise", base=base)
        first_calls: list = []
        first, _executed = self._run(session, versions=[], create_calls=first_calls)
        # The crash window: the Version above is committed, the session lease is
        # not.  The retry must find it instead of writing a second Version.
        second_calls: list = []
        second, executed = self._run(
            session, versions=self._committed_version(), create_calls=second_calls
        )
        self.assertEqual(len(first_calls), 1)
        self.assertEqual(second_calls, [])
        self.assertEqual(first["version_id"], second["version_id"])
        self.assertEqual(second["skill_id"], "sk-base")
        executed.assert_not_called()
        return second

    def test_a_revise_replay_on_a_published_baseline_returns_the_same_version(self) -> None:
        result = self._revise_replay(was_active_published=True)
        self.assertIn("version_id=sv-new", result["editor_url"])
        self.assertIn("format=general_workflow_v2", result["editor_url"])

    def test_a_revise_replay_on_an_unpublished_baseline_returns_the_same_version(self) -> None:
        self._revise_replay(was_active_published=False)

    def test_a_revise_replay_ignores_a_version_from_another_session(self) -> None:
        base = {"skill_id": "sk-base", "version_id": "sv-base", "snapshot_hash": "h1"}
        other = [{
            "skill_id": "sk-base", "skill_version_id": "sv-other",
            "authoring_meta_json": json.dumps({"general_authoring_session_id": "gas_other"}),
        }]
        calls: list = []
        result, _executed = self._run(
            _apply_session(operation="revise", base=base), versions=other, create_calls=calls,
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["version_id"], "sv-new")

    def test_a_create_replay_still_resolves_through_the_stable_skill_code(self) -> None:
        from app.services.general_authoring_service import apply_session_candidate

        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value={"connections": []},
             ), \
             patch(
                 f"{_SERVICE}._find_existing_apply",
                 return_value={"skill_id": "sk-new", "version_id": "sv-first"},
             ) as create_lookup, \
             patch(f"{_SERVICE}._find_existing_revise_apply") as revise_lookup, \
             patch("app.services.skill_service.create_skill_version") as create_version:
            result = apply_session_candidate(
                _apply_conn(), session=_apply_session(), user_id="u1", is_admin=False,
            )
        self.assertEqual(result["version_id"], "sv-first")
        self.assertEqual(create_lookup.call_count, 1)
        revise_lookup.assert_not_called()
        create_version.assert_not_called()

    def test_the_revise_version_records_the_session_that_produced_it(self) -> None:
        base = {"skill_id": "sk-base", "version_id": "sv-base", "snapshot_hash": "h1"}
        calls: list = []
        self._run(_apply_session(operation="revise", base=base), versions=[], create_calls=calls)
        meta = calls[0]["authoring_meta"]
        self.assertEqual(meta["general_authoring_session_id"], "gas_v2")

    def test_the_revise_lookup_reads_the_exact_base_skill(self) -> None:
        from app.services.general_authoring_service import _find_existing_revise_apply

        with patch(f"{_SERVICE}.fetch_all", return_value=self._committed_version()) as fetched:
            found = _find_existing_revise_apply(
                MagicMock(), draft_id="gas_v2", skill_id="sk-base", user_id="u1",
            )
        self.assertEqual(found, {"skill_id": "sk-base", "version_id": "sv-new"})
        self.assertEqual(fetched.call_args.args[2], ("sk-base", "u1"))


# -- 15. this round's own reason (P1-6) ------------------------------------
class TestRoundLevelBlockingIsVisible(unittest.TestCase):
    """A later failed round must explain itself.

    ``session.validation`` belongs to the last *valid* candidate — overwriting
    it would make an applicable draft look unapplicable.  So the round's own
    findings live on ``active_turn`` instead of collapsing to a generic code.
    """

    def _first_revision(self, store):
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            return _run_turn(store, harness)

    def _failing_round(self, store, rounds, **harness_kwargs):
        with _TurnHarness(rounds, **harness_kwargs) as harness:
            return _run_turn(store, harness, expected_revision=1, turn_id="t_v2_0002")

    def _kb_round(self, doc_id="doc-9"):
        return [[
            _add("knowledge_retrieval", "kb", {
                "query_ref": _ref("start_1", "question"),
                "scope_refs": [{"kind": "document", "id": doc_id}],
            }),
            _connect("start_1", "kb"),
            {"name": "finalize_workflow_candidate", "arguments": {"summary": "加检索"}},
        ]]

    def test_a_missing_external_operation_reports_needs_configuration(self) -> None:
        store = _store()
        _session(store)
        first = self._first_revision(store)
        rounds = [[
            _add("external_action", "ext", {
                "connection_id": "conn-1", "operation_id": "op-9",
                "effect": "read", "input_mapping": {},
            }),
            _connect("start_1", "ext"),
            {"name": "finalize_workflow_candidate", "arguments": {"summary": "加外部操作"}},
        ]]
        updated = self._failing_round(
            store, rounds,
            resolver={"resolve_external_operation": {
                "connection_id": "conn-1", "operation_id": "op-9", "effect": "read",
                "config_revision": 1, "contract_snapshot": {"effect": "read", "request_fields": []},
            }},
        )
        turn = updated["active_turn"]
        self.assertEqual(updated["revision"], 1)
        self.assertEqual(turn["reason_code"], "needs_configuration")
        self.assertIn("needs_configuration", _codes(turn))
        # The last valid candidate stays applicable.
        self.assertEqual(updated["validation"], first["validation"])
        self.assertEqual(updated["current"], first["current"])

    def test_an_unauthorised_document_reports_resource_access_denied(self) -> None:
        store = _store()
        _session(store, resources=[{"doc_id": "doc-1", "display_name": "指南"}])
        self._first_revision(store)
        updated = self._failing_round(
            store, self._kb_round("doc-9"),
            resolver={"resolve_knowledge_scope": {
                "scope_refs": [], "resolved_doc_ids": ["doc-9"], "documents": [],
            }},
        )
        self.assertEqual(updated["active_turn"]["reason_code"], "resource_access_denied")
        self.assertTrue(updated["active_turn"]["validation"]["blocking"])

    def test_a_disabled_feature_flag_reports_its_own_code(self) -> None:
        store = _store()
        _session(store)
        self._first_revision(store)
        updated = self._failing_round(store, self._kb_round("doc-1"), flag_enabled=False)
        self.assertEqual(updated["active_turn"]["reason_code"], "workflow_v2_disabled")

    def test_a_structurally_invalid_graph_still_reports_candidate_invalid(self) -> None:
        store = _store()
        _session(store)
        first = self._first_revision(store)
        rounds = [[
            {"name": "delete_workflow_node", "arguments": {"node_ref": "out_3"}},
            {"name": "finalize_workflow_candidate", "arguments": {"summary": "删掉输出"}},
        ]]
        updated = self._failing_round(store, rounds)
        turn = updated["active_turn"]
        self.assertEqual(turn["reason_code"], "candidate_invalid")
        self.assertTrue(turn["validation"]["blocking"])
        self.assertEqual(updated["current"], first["current"])

    def test_the_round_reason_leaks_no_address_secret_or_internal_path(self) -> None:
        store = _store()
        _session(store)
        self._first_revision(store)
        updated = self._failing_round(store, self._kb_round("doc-9"))
        blob = json.dumps(updated, ensure_ascii=False)
        for forbidden in ("base_url", "http", "/Users/", "api_key", "encrypted", "receipt"):
            self.assertNotIn(forbidden, blob)

    def test_an_unexpected_failure_reports_only_a_stable_code(self) -> None:
        from app.services.general_authoring_session_service import run_turn

        store = _store()
        _session(store)
        with patch(f"{_SESSION}._assert_route_stable", return_value=MagicMock()), \
             patch(f"{_SESSION}._run_workflow_v2_turn", side_effect=RuntimeError("/secret/path")):
            updated = run_turn(
                MagicMock(), session_id="gas_v2", turn_id="t_v2_0001", expected_revision=0,
                message="生成流程", user_id="u1", is_admin=False, store=store,
                llm_client=_ScriptedModel([]),
            )
        self.assertEqual(_codes(updated["active_turn"]), ["authoring_failed"])
        self.assertNotIn("/secret/path", json.dumps(updated, ensure_ascii=False))

    def test_the_stable_reason_is_a_fixed_vocabulary(self) -> None:
        from app.services.general_authoring_session_service import _stable_turn_reason

        self.assertEqual(_stable_turn_reason(["needs_configuration: x"]), "needs_configuration")
        self.assertEqual(_stable_turn_reason(["workflow_graph_invalid: x"]), "candidate_invalid")
        self.assertEqual(_stable_turn_reason(["随便一句话"]), "candidate_invalid")


# -- 16. PUT /candidate is a strict contract (P1-7) ------------------------
class TestManualSubmitIsStrict(unittest.TestCase):
    def _prepared(self):
        store = _store()
        _session(store)
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            first = _run_turn(store, harness)
        return store, first

    def _submit(self, store, candidate, *, expected_revision=1):
        from app.services.general_authoring_session_service import submit_candidate

        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value={"connections": []},
             ):
            return submit_candidate(
                MagicMock(), session_id="gas_v2", expected_revision=expected_revision,
                candidate=candidate, user_id="u1", is_admin=False, store=store,
            )

    def test_forged_host_owned_fields_fail_the_whole_submit(self) -> None:
        from app.services.general_authoring_session_service import AuthoringError

        for forged in (
            {"owner_user_id": "u2"},
            {"visibility_scope": "system"},
            {"is_published": 1},
            {"runtime_receipt": {"token": "t"}},
            {"skill_version_id": "sv-forged"},
            {"authoring_model_provenance": {"model_id": "m9"}},
            {"api_key": "sk-live"},
        ):
            store, first = self._prepared()
            candidate = {**deepcopy(first["current"]), **forged}
            with self.assertRaises(AuthoringError) as error:
                self._submit(store, candidate)
            self.assertEqual(error.exception.reason_code, "candidate_invalid")
            self.assertEqual(
                store.get_session(user_id="u1", session_id="gas_v2")["revision"], 1
            )

    def test_a_forged_frozen_manifest_is_refused(self) -> None:
        from app.services.general_authoring_session_service import AuthoringError

        store, first = self._prepared()
        candidate = deepcopy(first["current"])
        candidate["workflow_spec"]["workflow_definition"]["frozen_dependencies"] = {
            "skills": {"sk": {"skill_version_id": "sv-forged"}}
        }
        with self.assertRaises(AuthoringError) as error:
            self._submit(store, candidate)
        self.assertEqual(error.exception.reason_code, "candidate_invalid")
        self.assertIn("frozen_dependencies", error.exception.detail)

    def test_an_unknown_workflow_spec_field_is_refused(self) -> None:
        from app.services.general_authoring_session_service import AuthoringError

        store, first = self._prepared()
        candidate = deepcopy(first["current"])
        candidate["workflow_spec"]["publish_now"] = True
        with self.assertRaises(AuthoringError) as error:
            self._submit(store, candidate)
        self.assertIn("publish_now", error.exception.detail)

    def test_a_submit_with_no_business_change_does_not_burn_a_revision(self) -> None:
        from app.services.general_authoring_session_service import AuthoringError

        store, first = self._prepared()
        with self.assertRaises(AuthoringError) as error:
            self._submit(store, deepcopy(first["current"]))
        self.assertEqual(error.exception.reason_code, "candidate_unchanged")
        self.assertEqual(
            store.get_session(user_id="u1", session_id="gas_v2")["revision"], 1
        )

    def test_legal_canvas_edits_still_submit(self) -> None:
        store, first = self._prepared()
        candidate = deepcopy(first["current"])
        node = candidate["workflow_spec"]["workflow_definition"]["nodes"][1]
        node["position"] = {"x": 420, "y": 180}
        node["label"] = "生成答复"
        candidate["display_name"] = "手工改名"
        updated = self._submit(store, candidate)
        self.assertEqual(updated["revision"], 2)
        self.assertEqual(updated["current"]["display_name"], "手工改名")
        self.assertEqual(
            updated["current"]["workflow_spec"]["workflow_definition"]["nodes"][1]["position"],
            {"x": 420, "y": 180},
        )

    def test_the_v1_candidate_contract_is_not_narrowed(self) -> None:
        from app.services.general_authoring_session_service import submit_candidate

        store = _store()
        _session(store, workflow_format=V1)
        candidate = {
            "object_type": "workflow", "display_name": "V1 流程", "description": "d",
            "workflow_spec": {
                "input_schema": [{"key": "q", "label": "问题", "type": "text", "required": True}],
                "output_schema": [],
                "workflow_definition": {"format": V1, "nodes": [], "edges": []},
            },
            "environment_requirements": [],
        }
        with patch(f"{_SESSION}.validate_workflow_candidate", return_value=[]):
            updated = submit_candidate(
                MagicMock(), session_id="gas_v2", expected_revision=0, candidate=candidate,
                user_id="u1", is_admin=False, store=store,
            )
        self.assertEqual(updated["revision"], 1)
        self.assertEqual(updated["current"]["workflow_spec"]["input_schema"][0]["key"], "q")


# -- 17. business identity is authorable (P1-8) ----------------------------
class TestWorkflowIdentity(unittest.TestCase):
    def test_the_first_turn_names_the_workflow_through_the_tool(self) -> None:
        store = _store()
        _session(store)
        rounds = [[_identity("门诊用药咨询", "回答门诊用药问题"), *MINIMAL_ROUNDS[0]]]
        with _TurnHarness(rounds) as harness:
            updated = _run_turn(store, harness)
        self.assertEqual(updated["current"]["display_name"], "门诊用药咨询")
        self.assertEqual(updated["current"]["description"], "回答门诊用药问题")

    def test_a_later_turn_can_rename_and_it_enters_the_diff_and_undo(self) -> None:
        from app.services.general_authoring_session_service import undo_session

        store = _store()
        _session(store)
        with _TurnHarness([[_identity("旧名字", "旧说明"), *MINIMAL_ROUNDS[0]]]) as harness:
            _run_turn(store, harness)
        rounds = [[
            _identity("新名字", "新说明"),
            {"name": "finalize_workflow_candidate", "arguments": {"summary": "已改名"}},
        ]]
        with _TurnHarness(rounds) as harness:
            renamed = _run_turn(store, harness, expected_revision=1, turn_id="t_v2_0002")
        self.assertEqual(renamed["current"]["display_name"], "新名字")
        changed = {entry.get("path") for entry in (renamed["last_diff"] or {}).get("entries", [])}
        self.assertIn("display_name", changed)
        self.assertIn("description", changed)
        undone = undo_session(
            MagicMock(), session_id="gas_v2", expected_revision=2, user_id="u1", store=store,
        )
        self.assertEqual(undone["current"]["display_name"], "旧名字")

    def test_the_model_sees_the_current_name_it_is_asked_to_change(self) -> None:
        store = _store()
        _session(store)
        with _TurnHarness([[_identity("旧名字", "旧说明"), *MINIMAL_ROUNDS[0]]]) as harness:
            _run_turn(store, harness)
        with _TurnHarness([_rename("gen_2")]) as harness:
            _run_turn(store, harness, expected_revision=1, turn_id="t_v2_0002")
            self.assertEqual(harness.model.model_context["current_display_name"], "旧名字")

    def test_the_identity_tool_cannot_write_a_database_identity(self) -> None:
        from app.services.general_authoring_agent_service import workflow_v2_tool_schemas

        schema = workflow_v2_tool_schemas()["set_workflow_identity"]
        self.assertEqual(set(schema["properties"]), {"display_name", "description"})
        self.assertFalse(schema.get("additionalProperties"))

    def test_an_empty_name_fails_the_round(self) -> None:
        store = _store()
        _session(store)
        rounds = [[_identity("", "说明"), *MINIMAL_ROUNDS[0]]]
        with _TurnHarness(rounds) as harness:
            updated = _run_turn(store, harness)
        self.assertEqual(updated["revision"], 0)
        self.assertEqual(updated["active_turn"]["state"], "failed")


# -- 18. the V2 turn budget (P1-9) -----------------------------------------
def _twelve_node_first_turn() -> list[dict]:
    """A legal 12-step graph with a condition branch that merges back."""
    return [
        _identity("病历质控流程", "读取病历、检索指南、判断风险并汇总"),
        _add("start_input", "s", {"fields": [
            {"key": "question", "label": "问题", "type": "text", "required": True},
            {"key": "files", "label": "病历文件", "type": "list<file>", "required": True},
        ]}, "开始"),
        _add("document_extract", "doc", {"file_ref": _ref("s", "files"), "input_mode": "list"}, "读取文档"),
        _add("list_operator", "lst", {"list_ref": _ref("doc", "items"), "slice": {"offset": 0, "limit": 20}}, "整理清单"),
        _add("iteration", "iter", {
            "items_ref": _ref("lst", "items"),
            "max_concurrency": 2,
            "body": {
                "nodes": [{
                    "type": "template_transform", "client_ref": "body_tpl", "label": "逐项摘要",
                    "config": {
                        "template": "摘要：{{t}}",
                        "inputs": {"t": {"scope": "iteration", "output_key": "item", "path": ["text"]}},
                    },
                }],
                "edges": [],
                "output_ref": _ref("body_tpl", "text"),
            },
        }, "逐份处理"),
        _add("knowledge_retrieval", "kb", {
            "query_ref": _ref("s", "question"),
            "scope_refs": [{"kind": "document", "id": "doc-1"}],
        }, "检索指南"),
        _add("llm", "gen", {
            "prompt_template": "根据 {{ctx}} 给出风险判断",
            "inputs": {"ctx": _ref("kb", "text")},
            "output": {"mode": "text", "json_schema": None},
            "generation": {"temperature": 0.2, "max_tokens": 1024},
        }, "生成判断"),
        _add("condition", "cond", {
            "left_ref": _ref("gen", "text"),
            "cases": [{"case_id": "high", "label": "高风险", "operator": "contains", "right": "高"}],
            "else_label": "其他",
        }, "风险分流"),
        _add("external_action", "ext", {
            "connection_id": "conn-1", "operation_id": "op-1", "effect": "read", "input_mapping": {},
        }, "查询工单"),
        _add("template_transform", "tpl", {
            "template": "低风险：{{v}}", "inputs": {"v": _ref("gen", "text")},
        }, "低风险说明"),
        _add("merge", "mrg", {
            "mode": "first_active",
            "inputs": [
                {"key": "high", "value_ref": _ref("ext", "status")},
                {"key": "low", "value_ref": _ref("tpl", "text")},
            ],
        }, "汇总分支"),
        _add("skill", "sk", {"skill_id": "sk-child", "input_mapping": {}}, "调用能力"),
        _add("output", "o", {"fields": [{
            "key": "answer", "label": "结论", "value_ref": _ref("sk", "text"),
            "primary": True, "nullable": False,
        }]}, "输出"),
        _connect("s", "doc"),
        _connect("doc", "lst"),
        _connect("lst", "iter"),
        _connect("iter", "kb"),
        _connect("kb", "gen"),
        _connect("gen", "cond"),
        _connect("cond", "ext", "case:high"),
        _connect("cond", "tpl", "else"),
        _connect("ext", "mrg"),
        _connect("tpl", "mrg"),
        _connect("mrg", "sk"),
        _connect("sk", "o"),
        {"name": "finalize_workflow_candidate", "arguments": {"summary": "已生成质控流程"}},
    ]


_TWELVE_NODE_RESOLVER = {
    "resolve_knowledge_scope": {
        "scope_refs": [], "resolved_doc_ids": ["doc-1"], "documents": [],
    },
    "resolve_external_operation": {
        "connection_id": "conn-1", "operation_id": "op-1", "effect": "read",
        "config_revision": 1, "contract_snapshot": {"effect": "read", "request_fields": []},
    },
    "resolve_skill": {
        "skill_id": "sk-child", "skill_version_id": "sv-child", "version_label": "v1",
        "runtime_mode": "default", "external_bindings": [], "external_write_capable": False,
        "input_schema": {"fields": []},
    },
}

_TWELVE_NODE_CATALOG = {"connections": [{
    "connection_id": "conn-1", "display_name": "工单系统",
    "operations": [{"operation_id": "op-1", "display_name": "查询工单", "effect": "read"}],
}]}

_TWELVE_NODE_SKILLS = [{
    "skill_id": "sk-child", "display_name": "子能力", "callable": True, "input_fields": [],
}]


class TestV2TurnBudget(unittest.TestCase):
    def test_a_twelve_step_branch_and_merge_first_turn_completes(self) -> None:
        """Through the real tool loop, not by calling the editor directly."""
        store = _store()
        _session(store, resources=[{"doc_id": "doc-1", "display_name": "指南"}])
        with _TurnHarness(
            [_twelve_node_first_turn()],
            resolver=_TWELVE_NODE_RESOLVER,
            operation_catalog=_TWELVE_NODE_CATALOG,
            skill_catalog=_TWELVE_NODE_SKILLS,
        ) as harness:
            updated = _run_turn(store, harness)
        self.assertEqual(updated["active_turn"]["state"], "succeeded")
        self.assertEqual(updated["revision"], 1)
        definition = updated["current"]["workflow_spec"]["workflow_definition"]
        self.assertEqual(len(definition["nodes"]), 12)
        self.assertEqual(len(definition["edges"]), 12)
        self.assertEqual(updated["current"]["display_name"], "病历质控流程")
        ports = {edge["source_port"] for edge in definition["edges"]}
        self.assertIn("case:high", ports)
        self.assertIn("else", ports)

    def test_that_first_turn_does_not_fit_the_skill_and_v1_budget(self) -> None:
        from app.services.general_authoring_agent_service import MAX_TOOL_CALLS

        self.assertEqual(MAX_TOOL_CALLS, 24)
        self.assertGreater(len(_twelve_node_first_turn()), MAX_TOOL_CALLS)

    def test_the_v2_budget_is_derived_from_the_frozen_graph_limits(self) -> None:
        from app.services.general_authoring_agent_service import workflow_v2_max_tool_calls
        from app.services.general_workflow_v2_registry import (
            MAX_TOP_LEVEL_EDGES,
            MAX_TOP_LEVEL_NODES,
        )

        budget = workflow_v2_max_tool_calls()
        self.assertGreaterEqual(budget, MAX_TOP_LEVEL_NODES + MAX_TOP_LEVEL_EDGES + 2)
        # Derived, not a second constant: it moves with the limits.
        self.assertEqual(budget - (MAX_TOP_LEVEL_NODES + MAX_TOP_LEVEL_EDGES), 4)

    def test_the_v2_budget_is_still_bounded(self) -> None:
        store = _store()
        _session(store)
        from app.services.general_authoring_agent_service import workflow_v2_max_tool_calls

        flood = [[
            _add("start_input", f"s{index}", {"fields": [
                {"key": "q", "label": "问题", "type": "text", "required": True}]})
            for index in range(workflow_v2_max_tool_calls() + 1)
        ]]
        with _TurnHarness(flood) as harness:
            updated = _run_turn(store, harness)
        self.assertEqual(updated["active_turn"]["reason_code"], "authoring_turn_budget_exceeded")
        self.assertEqual(updated["revision"], 0)


class TestValueRefContractIsConsumable(unittest.TestCase):
    """P1-49: the model must be able to *write* a ValueRef, not just be told no.

    The registry validated the frozen ValueRef object but never stated it: the
    safe catalog showed `kind: "value_ref"` and nothing more, and the system
    prompt only said "put the client_ref in node_id". The real model fell back to
    the `{{step.output}}` spelling it knows from other products, the graph editor
    stored that string verbatim (a string is not a dict, so the rewriter passed
    it through) and answered `ok`, and only the whole-graph validator objected —
    with a message that named the defect but not the shape. The model rewrote the
    same string until the turn ran out of budget.
    """

    # -- the contract is published, from the registry, to everyone ----------
    def test_the_safe_catalog_states_the_whole_value_ref_shape(self) -> None:
        from app.services.general_workflow_v2_registry import MAX_VALUE_PATH_DEPTH
        from app.services.general_workflow_v2_service import build_workflow_v2_catalog

        contract = build_workflow_v2_catalog()["value_ref_contract"]
        self.assertEqual(
            contract["node_scope"]["example"],
            {"scope": "node", "node_id": "gen", "output_key": "text", "path": []},
        )
        self.assertEqual(
            set(contract["node_scope"]["shape"]), {"scope", "node_id", "output_key", "path"},
        )
        self.assertEqual(contract["iteration_scope"]["shape"]["scope"], "iteration")
        rules = " ".join(contract["node_scope"]["rules"])
        self.assertIn(str(MAX_VALUE_PATH_DEPTH), rules, "the depth limit comes from the registry")
        # And it warns off the spelling the model actually used.
        self.assertIn("{{", contract["description"])

    def test_every_ref_slot_in_the_catalog_now_has_a_shape_to_point_at(self) -> None:
        """A `kind` with no shape is exactly what left the model guessing."""
        from app.services.general_workflow_v2_service import build_workflow_v2_catalog

        catalog = build_workflow_v2_catalog()
        ref_kinds = set()

        def walk(schema):
            if not isinstance(schema, dict):
                return
            for group in ("fields", "item_fields"):
                for field in (schema.get(group) or {}).values():
                    if str(field.get("kind") or "").startswith("value_ref"):
                        ref_kinds.add(field["kind"])
                    walk(field)

        for node in catalog["nodes"]:
            walk(node["config_schema"])
        self.assertEqual(ref_kinds, {"value_ref", "value_ref_map"})
        self.assertIn("value_ref_contract", catalog)

    def test_the_model_context_carries_the_contract_and_the_prompt_states_it(self) -> None:
        from app.services.general_authoring_session_service import (
            _WORKFLOW_V2_SYSTEM_PROMPT,
            _workflow_v2_context_message,
        )
        from app.services.general_workflow_v2_service import build_workflow_v2_catalog

        payload = json.loads(_workflow_v2_context_message(
            {"operation": "create", "initial_description": "x", "resources": [], "collections": []},
            "建一个流程",
            node_catalog=build_workflow_v2_catalog(), skill_catalog=[],
            operation_catalog={"connections": []},
        ))
        self.assertIn("value_ref_contract", payload["node_catalog"])
        self.assertIn('"scope":"node"', _WORKFLOW_V2_SYSTEM_PROMPT.replace(" ", ""))
        self.assertIn("output_key", _WORKFLOW_V2_SYSTEM_PROMPT)
        self.assertIn("iteration", _WORKFLOW_V2_SYSTEM_PROMPT)

    # -- the authoring boundary converts, strictly --------------------------
    def _tools(self):
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        tools = WorkflowV2GraphTools({})
        tools.execute("add_workflow_node", {"type": "start_input", "client_ref": "s", "label": "开始",
            "config": {"fields": [{"key": "q", "label": "问题", "type": "text",
                                    "required": True, "description": ""}]}})
        return tools

    def test_a_template_string_becomes_the_frozen_object_in_ref_slots(self) -> None:
        tools = self._tools()
        tools.execute("add_workflow_node", {"type": "llm", "client_ref": "gen", "label": "生成", "config": {
            "prompt_template": "答：{{q}}", "inputs": {"q": "{{s.q}}"},
            "generation": {"temperature": 0.2, "max_tokens": 500}, "output": {"mode": "text"}}})
        tools.execute("add_workflow_node", {"type": "output", "client_ref": "out", "label": "输出", "config": {
            "fields": [{"key": "answer", "label": "回答", "primary": True, "nullable": False,
                        "value_ref": "{{gen.text}}"}]}})
        nodes = {node["type"]: node for node in tools.definition["nodes"]}
        # value_ref_map slot
        self.assertEqual(nodes["llm"]["config"]["inputs"]["q"],
                         {"scope": "node", "node_id": "start_1", "output_key": "q", "path": []})
        # value_ref slot inside a list's item_fields
        self.assertEqual(nodes["output"]["config"]["fields"][0]["value_ref"],
                         {"scope": "node", "node_id": "gen_2", "output_key": "text", "path": []})
        # The persisted shape is the frozen object and nothing else.
        for ref in (nodes["llm"]["config"]["inputs"]["q"],
                    nodes["output"]["config"]["fields"][0]["value_ref"]):
            self.assertEqual(set(ref), {"scope", "node_id", "output_key", "path"})

    def test_a_dotted_path_is_parsed_into_the_frozen_path_array(self) -> None:
        tools = self._tools()
        tools.execute("add_workflow_node", {"type": "output", "client_ref": "out", "label": "输出", "config": {
            "fields": [{"key": "a", "label": "回答", "primary": True, "nullable": False,
                        "value_ref": "{{s.q.items.0.name}}"}]}})
        node = [n for n in tools.definition["nodes"] if n["type"] == "output"][0]
        self.assertEqual(node["config"]["fields"][0]["value_ref"]["path"], ["items", 0, "name"])

    def test_the_object_form_still_works_unchanged(self) -> None:
        tools = self._tools()
        tools.execute("add_workflow_node", {"type": "output", "client_ref": "out", "label": "输出", "config": {
            "fields": [{"key": "a", "label": "回答", "primary": True, "nullable": False,
                        "value_ref": {"scope": "node", "node_id": "s", "output_key": "q", "path": []}}]}})
        node = [n for n in tools.definition["nodes"] if n["type"] == "output"][0]
        self.assertEqual(node["config"]["fields"][0]["value_ref"],
                         {"scope": "node", "node_id": "start_1", "output_key": "q", "path": []})

    def test_an_unknown_handle_fails_closed_at_the_tool(self) -> None:
        tools = self._tools()
        with self.assertRaises(ValueError) as error:
            tools.execute("add_workflow_node", {"type": "output", "client_ref": "out", "label": "输出",
                "config": {"fields": [{"key": "a", "label": "回答", "primary": True, "nullable": False,
                                        "value_ref": "{{nowhere.text}}"}]}})
        self.assertIn("unknown step reference", str(error.exception))
        self.assertEqual([n["type"] for n in tools.definition["nodes"]], ["start_input"])

    def test_anything_that_is_not_a_reference_spelling_is_left_alone(self) -> None:
        """No guessing: a non-reference string stays a string for the validator."""
        tools = self._tools()
        for bad in ("{{s}}", "just text", "{{s.q | upper}}", "{{ s.q }} 和 {{s.q}}", "{{s.q.}}"):
            tools.execute("update_workflow_node", {"node_ref": "s", "label": "开始"})
            tools.execute("add_workflow_node", {"type": "template_transform", "client_ref": f"t{abs(hash(bad))%997}",
                "label": "组合", "config": {"template": "x", "inputs": {"a": bad}}})
            node = tools.definition["nodes"][-1]
            self.assertEqual(node["config"]["inputs"]["a"], bad, f"{bad!r} must not be guessed at")

    def test_only_registry_declared_ref_slots_are_converted(self) -> None:
        """A template *text* field keeps its braces — it is not a reference slot."""
        tools = self._tools()
        tools.execute("add_workflow_node", {"type": "template_transform", "client_ref": "t", "label": "组合",
            "config": {"template": "问题是 {{s.q}}", "inputs": {"a": "{{s.q}}"}}})
        node = [n for n in tools.definition["nodes"] if n["type"] == "template_transform"][0]
        self.assertEqual(node["config"]["template"], "问题是 {{s.q}}", "template_text is not a ref slot")
        self.assertEqual(node["config"]["inputs"]["a"]["scope"], "node", "but its inputs are")

    def test_the_iteration_reference_contract_does_not_degrade(self) -> None:
        """No string spelling is invented for the iteration scope."""
        tools = self._tools()
        tools.execute("add_workflow_node", {"type": "iteration", "client_ref": "loop", "label": "逐项", "config": {
            "items_ref": "{{s.q}}",
            "max_concurrency": 1,
            "body": {"nodes": [{"type": "template_transform", "client_ref": "inner", "label": "拼接",
                                "config": {"template": "{{item}}",
                                            "inputs": {"item": {"scope": "iteration", "output_key": "item", "path": []}}}}],
                      "edges": [], "output_ref": [{"key": "out", "value_ref":
                                {"scope": "node", "node_id": "inner", "output_key": "text", "path": []}}]}}})
        node = [n for n in tools.definition["nodes"] if n["type"] == "iteration"][0]
        # The outer items_ref converted; the iteration-scope ref inside the body
        # is untouched and keeps its two-key frozen form.
        self.assertEqual(node["config"]["items_ref"]["scope"], "node")
        inner = node["config"]["body"]["nodes"][0]
        self.assertEqual(inner["config"]["inputs"]["item"],
                         {"scope": "iteration", "output_key": "item", "path": []})

    def test_an_iteration_scope_is_never_produced_from_a_string(self) -> None:
        """`{{iteration.item}}` is not a spelling this boundary knows.

        No string form is invented for the iteration scope, because `{{item}}`
        would be ambiguous with a step whose client_ref is `item`. A string that
        *looks* like a reference but names no known step fails closed at the tool
        — the model is told the handle is unknown instead of getting an `ok` for
        a reference the platform quietly could not make.
        """
        tools = self._tools()
        with self.assertRaises(ValueError) as error:
            tools.execute("add_workflow_node", {"type": "template_transform", "client_ref": "t", "label": "组合",
                "config": {"template": "x", "inputs": {"a": "{{iteration.item}}"}}})
        self.assertIn("unknown step reference: iteration", str(error.exception))
        self.assertEqual([n["type"] for n in tools.definition["nodes"]], ["start_input"],
                         "and nothing was written")

    # -- and the whole first turn now closes, with no scripted repair -------
    def test_the_real_model_shape_finishes_without_being_taught_the_object(self) -> None:
        """One call per round, `{{ref.key}}` strings, and no repair step at all."""
        def ref_string(handle: str, key: str) -> str:
            return "{{" + f"{handle}.{key}" + "}}"

        rounds = [
            [{"name": "set_workflow_identity",
              "arguments": {"display_name": "内部验证流程", "description": "接收问题、生成回答并输出"}}],
            [_add("start_input", "start_input_1", {"fields": [
                {"key": "user_question", "label": "问题", "type": "text", "required": True, "description": ""}]})],
            [_add("llm", "llm_1", {
                "prompt_template": "请简洁回答：{{user_question}}",
                "inputs": {"user_question": ref_string("start_input_1", "user_question")},
                "generation": {"temperature": 0.7, "max_tokens": 500},
                "output": {"mode": "text"}})],
            [_add("output", "output_1", {"fields": [
                {"key": "answer", "label": "回答", "primary": True, "nullable": False,
                 "value_ref": ref_string("llm_1", "text")}]})],
            [_connect("start_input_1", "llm_1")],
            [_connect("llm_1", "output_1")],
            [{"name": "validate_workflow_candidate", "arguments": {}}],
            [{"name": "finalize_workflow_candidate", "arguments": {"summary": "已生成三步流程"}}],
        ]
        store = _store()
        _session(store)
        with _TurnHarness(rounds) as harness:
            updated = _run_turn(store, harness)

        self.assertEqual(updated["active_turn"]["state"], "succeeded")
        self.assertEqual(updated["revision"], 1)
        self.assertEqual(updated["validation"]["blocking"], [])
        definition = updated["current"]["workflow_spec"]["workflow_definition"]
        self.assertEqual([node["type"] for node in definition["nodes"]],
                         ["start_input", "llm", "output"])
        output = next(node for node in definition["nodes"] if node["type"] == "output")
        stored = output["config"]["fields"][0]["value_ref"]
        self.assertEqual(set(stored), {"scope", "node_id", "output_key", "path"})
        self.assertEqual(stored["output_key"], "text")

    def test_a_string_that_is_not_a_reference_still_fails_the_whole_turn(self) -> None:
        """The conversion is not a licence to write anything in a ref slot."""
        rounds = [
            [{"name": "set_workflow_identity", "arguments": {"display_name": "流程", "description": "d"}}],
            [_add("start_input", "s", {"fields": [
                {"key": "q", "label": "问题", "type": "text", "required": True, "description": ""}]})],
            [_add("output", "o", {"fields": [
                {"key": "a", "label": "回答", "primary": True, "nullable": False,
                 "value_ref": "上一步的结果"}]})],
            [_connect("s", "o")],
            [{"name": "validate_workflow_candidate", "arguments": {}}],
            [{"name": "finalize_workflow_candidate", "arguments": {"summary": "x"}}],
        ]
        store = _store()
        _session(store)
        with _TurnHarness(rounds) as harness:
            updated = _run_turn(store, harness)
        self.assertEqual(updated["revision"], 0, "an unparsed string never becomes a candidate")
        self.assertIsNone(updated["current"])


class TestV2NoToolCallProtocolCorrection(unittest.TestCase):
    """P1-51: one channel slip must not cost the whole turn — and only one.

    The qualified route occasionally *writes* the call instead of emitting it:
    `content='set_workflow_identity(display_name="…")'` with `tool_calls=[]`.
    The loop correctly refuses to execute prose, so the user lost the turn on
    roughly one attempt in four. Telling the model harder in the prompt did not
    close it (real samples: API 6/8, UI 5/6).

    So the host offers exactly one correction, V2 only. The prose is never
    parsed, never executed, and the second slip fails the turn exactly as before.
    """

    @staticmethod
    def _prose(text: str = 'set_workflow_identity(display_name="内部验证流程")') -> dict:
        """A response the model wrote as text — no tool call channel at all."""
        return {"content": text, "tool_calls": [], "raw_tool_calls": []}

    def _minimal_rounds(self) -> list[list[dict]]:
        def ref(handle: str, key: str) -> dict:
            return {"scope": "node", "node_id": handle, "output_key": key, "path": []}
        return [
            [{"name": "set_workflow_identity",
              "arguments": {"display_name": "内部验证流程", "description": "接收问题、生成回答并输出"}}],
            [_add("start_input", "s", {"fields": [
                {"key": "q", "label": "问题", "type": "text", "required": True, "description": ""}]})],
            [_add("llm", "gen", {"prompt_template": "答：{{q}}", "inputs": {"q": ref("s", "q")},
                                  "generation": {"temperature": 0.2, "max_tokens": 500},
                                  "output": {"mode": "text"}})],
            [_add("output", "out", {"fields": [{"key": "answer", "label": "回答", "primary": True,
                                                 "nullable": False, "value_ref": ref("gen", "text")}]})],
            [_connect("s", "gen")],
            [_connect("gen", "out")],
            [{"name": "validate_workflow_candidate", "arguments": {}}],
            [{"name": "finalize_workflow_candidate", "arguments": {"summary": "已生成三步流程"}}],
        ]

    # -- V2: one slip is survivable ----------------------------------------
    def test_a_first_prose_reply_is_corrected_and_the_turn_still_succeeds(self) -> None:
        store = _store()
        _session(store)
        model = _ScriptedModel(self._minimal_rounds())
        original = model.chat_tools_exact
        state = {"served": False}

        def with_one_prose_reply(**kwargs):
            if not state["served"]:
                state["served"] = True
                return self._prose()
            return original(**kwargs)

        with _TurnHarness([]) as harness:
            harness.model.chat_tools_exact = with_one_prose_reply  # type: ignore[assignment]
            updated = _run_turn(store, harness)

        self.assertEqual(updated["active_turn"]["state"], "succeeded")
        self.assertEqual(updated["revision"], 1)
        definition = updated["current"]["workflow_spec"]["workflow_definition"]
        self.assertEqual([node["type"] for node in definition["nodes"]],
                         ["start_input", "llm", "output"])

    def test_the_correction_is_host_authored_and_never_parses_the_prose(self) -> None:
        from app.services.general_authoring_agent_service import (
            NO_TOOL_CALL_CORRECTION,
            AuthoringToolLoop,
        )

        seen: list[list[dict]] = []
        executed: list[str] = []

        class Model:
            def __init__(self) -> None:
                self.calls = 0

            def chat_tools_exact(self, *, messages, **_kwargs):
                self.calls += 1
                seen.append([dict(item) for item in messages])
                if self.calls == 1:
                    return {"content": 'delete_workflow_node(node_ref="s")',
                            "tool_calls": [], "raw_tool_calls": []}
                return {"content": "", "raw_tool_calls": [],
                        "tool_calls": [{"id": "c1", "name": "finalize", "arguments": "{}"}]}

        model = Model()
        loop = AuthoringToolLoop(llm_client=model, resolved=MagicMock(), source_context={})
        result = loop.run(
            system_prompt="s", user_message="u", tool_names=["finalize"],
            schemas={"finalize": {"type": "object", "properties": {}, "required": [],
                                   "additionalProperties": False}},
            executor=lambda name, _args: (executed.append(name), {"ok": True, "summary": "done"})[1],
            finalize_tool="finalize",
            protocol_correction=True,
        )
        self.assertEqual(result["summary"], "done")
        # The prose named a destructive tool; it was never executed.
        self.assertEqual(executed, ["finalize"])
        # And what the host said back is its own fixed sentence.
        second_round = seen[1]
        self.assertEqual(second_round[-1], {"role": "user", "content": NO_TOOL_CALL_CORRECTION})
        self.assertIn("函数调用", NO_TOOL_CALL_CORRECTION)

    def test_two_prose_replies_in_a_row_still_fail_the_whole_turn(self) -> None:
        store = _store()
        _session(store)
        with _TurnHarness([]) as harness:
            harness.model.chat_tools_exact = lambda **_kw: self._prose()  # type: ignore[assignment]
            updated = _run_turn(store, harness)
        self.assertEqual(updated["active_turn"]["state"], "failed")
        self.assertEqual(updated["active_turn"]["reason_code"], "candidate_invalid")
        self.assertEqual(updated["revision"], 0, "an uncorrected slip commits nothing")
        self.assertIsNone(updated["current"])

    def test_the_correction_is_offered_exactly_once_per_turn(self) -> None:
        """A later slip, after real work, is not a second free pass."""
        from app.services.general_authoring_agent_service import (
            AuthoringToolLoop,
            AuthoringTurnError,
        )

        class Model:
            def __init__(self) -> None:
                self.calls = 0

            def chat_tools_exact(self, **_kwargs):
                self.calls += 1
                if self.calls in (1, 3):
                    return {"content": "在写了", "tool_calls": [], "raw_tool_calls": []}
                return {"content": "", "raw_tool_calls": [],
                        "tool_calls": [{"id": "c", "name": "noop", "arguments": "{}"}]}

        model = Model()
        loop = AuthoringToolLoop(llm_client=model, resolved=MagicMock(), source_context={})
        with self.assertRaises(AuthoringTurnError) as error:
            loop.run(
                system_prompt="s", user_message="u", tool_names=["noop"],
                schemas={"noop": {"type": "object", "properties": {}, "required": [],
                                   "additionalProperties": False}},
                executor=lambda _n, _a: {"ok": True},
                finalize_tool="finalize", protocol_correction=True,
            )
        self.assertEqual(error.exception.reason_code, "candidate_invalid")
        self.assertEqual(model.calls, 3, "corrected once, then the next slip ends it")

    # -- Skill and V1 are untouched ----------------------------------------
    def test_skill_and_v1_fail_on_the_very_first_prose_reply(self) -> None:
        from app.services.general_authoring_agent_service import (
            AuthoringToolLoop,
            AuthoringTurnError,
        )

        class Model:
            def __init__(self) -> None:
                self.calls = 0

            def chat_tools_exact(self, **_kwargs):
                self.calls += 1
                return {"content": "我直接说好了", "tool_calls": [], "raw_tool_calls": []}

        for label in ("skill", "workflow_v1"):
            model = Model()
            loop = AuthoringToolLoop(llm_client=model, resolved=MagicMock(), source_context={})
            with self.assertRaises(AuthoringTurnError) as error:
                # Exactly how `_run_skill_turn` / `_run_workflow_turn` call it:
                # no `protocol_correction`, so the default keeps them strict.
                loop.run(system_prompt="s", user_message="u", tool_names=["noop"],
                         schemas={"noop": {"type": "object", "properties": {}, "required": [],
                                            "additionalProperties": False}},
                         executor=lambda _n, _a: {"ok": True}, finalize_tool="finalize")
            self.assertEqual(error.exception.reason_code, "candidate_invalid", label)
            self.assertEqual(model.calls, 1, f"{label} must not get a second chance")

    def test_only_the_v2_turn_opts_in(self) -> None:
        import inspect

        from app.services import general_authoring_session_service as session_service

        v2 = inspect.getsource(session_service._run_workflow_v2_turn)
        self.assertIn("protocol_correction=True", v2)
        for turn in (session_service._run_skill_turn, session_service._run_workflow_turn):
            self.assertNotIn("protocol_correction", inspect.getsource(turn), turn.__name__)

    # -- the correction buys nothing else ----------------------------------
    def test_the_correction_adds_no_tool_call_allowance(self) -> None:
        from app.services.general_authoring_agent_service import (
            AuthoringToolLoop,
            AuthoringTurnError,
        )

        class Model:
            def __init__(self) -> None:
                self.calls = 0

            def chat_tools_exact(self, **_kwargs):
                self.calls += 1
                if self.calls == 1:
                    return {"content": "文字", "tool_calls": [], "raw_tool_calls": []}
                return {"content": "", "raw_tool_calls": [],
                        "tool_calls": [{"id": "c", "name": "noop", "arguments": "{}"}]}

        model = Model()
        loop = AuthoringToolLoop(llm_client=model, resolved=MagicMock(), source_context={},
                                 max_tool_calls=2, max_model_rounds=20)
        with self.assertRaises(AuthoringTurnError) as error:
            loop.run(system_prompt="s", user_message="u", tool_names=["noop"],
                     schemas={"noop": {"type": "object", "properties": {}, "required": [],
                                        "additionalProperties": False}},
                     executor=lambda _n, _a: {"ok": True}, finalize_tool="finalize",
                     protocol_correction=True)
        self.assertEqual(error.exception.reason_code, "authoring_turn_budget_exceeded")
        self.assertEqual(error.exception.detail, "tool call budget")

    def test_the_correction_still_costs_a_model_round(self) -> None:
        from app.services.general_authoring_agent_service import (
            AuthoringToolLoop,
            AuthoringTurnError,
        )

        class Model:
            def __init__(self) -> None:
                self.calls = 0

            def chat_tools_exact(self, **_kwargs):
                self.calls += 1
                if self.calls == 1:
                    return {"content": "文字", "tool_calls": [], "raw_tool_calls": []}
                return {"content": "", "raw_tool_calls": [],
                        "tool_calls": [{"id": "c", "name": "noop", "arguments": "{}"}]}

        model = Model()
        loop = AuthoringToolLoop(llm_client=model, resolved=MagicMock(), source_context={},
                                 max_model_rounds=3)
        with self.assertRaises(AuthoringTurnError) as error:
            loop.run(system_prompt="s", user_message="u", tool_names=["noop"],
                     schemas={"noop": {"type": "object", "properties": {}, "required": [],
                                        "additionalProperties": False}},
                     executor=lambda _n, _a: {"ok": True}, finalize_tool="finalize",
                     protocol_correction=True)
        self.assertEqual(error.exception.reason_code, "authoring_turn_budget_exceeded")
        self.assertEqual(error.exception.detail, "model rounds")
        self.assertEqual(model.calls, 3, "the correction consumed one of the three rounds")

    def test_the_wall_clock_and_cancellation_still_win(self) -> None:
        from app.services.general_authoring_agent_service import (
            AuthoringToolLoop,
            AuthoringTurnError,
            TURN_BUDGET_SECONDS,
        )

        prose = {"content": "文字", "tool_calls": [], "raw_tool_calls": []}
        schema = {"noop": {"type": "object", "properties": {}, "required": [],
                            "additionalProperties": False}}

        # Wall clock: the correction round is still inside the 60 seconds.
        ticks = iter([0.0, 1.0] + [TURN_BUDGET_SECONDS + 1.0] * 20)
        loop = AuthoringToolLoop(
            llm_client=type("M", (), {"chat_tools_exact": lambda self, **_k: dict(prose)})(),
            resolved=MagicMock(), source_context={}, clock=lambda: next(ticks))
        with self.assertRaises(AuthoringTurnError) as error:
            loop.run(system_prompt="s", user_message="u", tool_names=["noop"], schemas=schema,
                     executor=lambda _n, _a: {"ok": True}, finalize_tool="finalize",
                     protocol_correction=True)
        self.assertEqual(error.exception.detail, "time budget")

        # Cancellation: a cancel between the slip and the retry lands at once.
        calls = {"n": 0}

        def cancel_after_first() -> None:
            calls["n"] += 1
            if calls["n"] > 1:
                raise AuthoringTurnError("cancelled_by_user", "stop")

        loop = AuthoringToolLoop(
            llm_client=type("M", (), {"chat_tools_exact": lambda self, **_k: dict(prose)})(),
            resolved=MagicMock(), source_context={})
        with self.assertRaises(AuthoringTurnError) as error:
            loop.run(system_prompt="s", user_message="u", tool_names=["noop"], schemas=schema,
                     executor=lambda _n, _a: {"ok": True}, finalize_tool="finalize",
                     should_continue=cancel_after_first, protocol_correction=True)
        self.assertEqual(error.exception.reason_code, "cancelled_by_user")


class TestV2OneToolCallPerRound(unittest.TestCase):
    """P1-48: the round budget must be able to deliver the tool budget.

    The qualified authoring route emits **one tool call per response**. The
    existing budget tests put a whole graph in a single scripted response, so
    they proved the tool-call budget and nothing about the round budget — and the
    round budget was still the global 8. A minimal three-step flow therefore
    spent identity + three adds + two connects + validate + one repair and died
    before it could revalidate or finalize: 「本轮超出构建预算」 on the simplest
    thing a user can ask for.

    These drive the loop the way the real route does: one call per round.
    """

    @staticmethod
    def _ref(node: str, key: str) -> dict:
        return {"scope": "node", "node_id": node, "output_key": key, "path": []}

    def _minimal_first_turn_rounds(self, *, broken_first: bool) -> list[list[dict]]:
        """`start_input -> llm -> output`, one tool call per model response.

        With ``broken_first`` the output step is wired the way the real model
        wired it — a string instead of a value reference — so the round really
        contains a validate → repair → revalidate cycle rather than a happy path.
        """
        answer = {
            "key": "answer", "label": "回答", "primary": True, "nullable": False,
            "value_ref": "gen.text" if broken_first else self._ref("gen", "text"),
        }
        calls = [
            {"name": "set_workflow_identity",
             "arguments": {"display_name": "内部验证流程", "description": "接收问题、生成回答并输出"}},
            _add("start_input", "s", {"fields": [
                {"key": "question", "label": "问题", "type": "text", "required": True, "description": ""}]}),
            _add("llm", "gen", {
                "prompt_template": "请简洁回答：{{question}}",
                "inputs": {"question": self._ref("s", "question")},
                "generation": {"temperature": 0.2, "max_tokens": 800},
                "output": {"mode": "text"},
            }),
            _add("output", "out", {"fields": [answer]}),
            _connect("s", "gen"),
            _connect("gen", "out"),
            {"name": "validate_workflow_candidate", "arguments": {}},
        ]
        if broken_first:
            calls.append({"name": "update_workflow_node", "arguments": {
                "node_ref": "out",
                "config": {"fields": [{
                    "key": "answer", "label": "回答", "primary": True, "nullable": False,
                    "value_ref": self._ref("gen", "text"),
                }]},
            }})
            calls.append({"name": "validate_workflow_candidate", "arguments": {}})
        calls.append({"name": "finalize_workflow_candidate", "arguments": {"summary": "已生成三步流程"}})
        # One call per response is the whole point of this fixture.
        return [[call] for call in calls]

    def test_the_minimal_flow_survives_a_validate_repair_revalidate_finalize(self) -> None:
        rounds = self._minimal_first_turn_rounds(broken_first=True)
        self.assertEqual(len(rounds), 10, "identity+3 adds+2 connects+validate+repair+revalidate+finalize")
        self.assertGreater(len(rounds), 8, "and it does not fit the Skill/V1 round budget")

        store = _store()
        _session(store)
        with _TurnHarness(rounds) as harness:
            updated = _run_turn(store, harness)

        self.assertEqual(updated["active_turn"]["state"], "succeeded")
        self.assertEqual(updated["revision"], 1, "a real, appliable candidate")
        definition = updated["current"]["workflow_spec"]["workflow_definition"]
        self.assertEqual([node["type"] for node in definition["nodes"]],
                         ["start_input", "llm", "output"])
        self.assertEqual(len(definition["edges"]), 2)
        self.assertEqual(updated["current"]["display_name"], "内部验证流程")
        # The repair really was needed: the first wiring was rejected by the host.
        output = next(node for node in definition["nodes"] if node["type"] == "output")
        self.assertEqual(output["config"]["fields"][0]["value_ref"]["node_id"],
                         next(n["id"] for n in definition["nodes"] if n["type"] == "llm"))
        self.assertEqual(updated["validation"]["blocking"], [])

    def test_a_clean_minimal_flow_needs_no_repair(self) -> None:
        store = _store()
        _session(store)
        with _TurnHarness(self._minimal_first_turn_rounds(broken_first=False)) as harness:
            updated = _run_turn(store, harness)
        self.assertEqual(updated["revision"], 1)

    def test_the_v2_round_budget_is_derived_from_the_tool_budget(self) -> None:
        from app.services.general_authoring_agent_service import (
            MAX_MODEL_ROUNDS,
            workflow_v2_max_model_rounds,
            workflow_v2_max_tool_calls,
        )

        # One call per round means rounds needed == tool calls needed. Anything
        # smaller is a budget that cannot deliver its own tool allowance.
        self.assertEqual(workflow_v2_max_model_rounds(), workflow_v2_max_tool_calls())
        self.assertGreater(workflow_v2_max_model_rounds(), MAX_MODEL_ROUNDS)

    def test_skill_and_v1_round_budgets_are_untouched(self) -> None:
        import inspect

        from app.services.general_authoring_agent_service import MAX_MODEL_ROUNDS
        from app.services import general_authoring_session_service as session_service

        self.assertEqual(MAX_MODEL_ROUNDS, 8)
        for turn in (session_service._run_skill_turn, session_service._run_workflow_turn):
            source = inspect.getsource(turn)
            self.assertNotIn("max_model_rounds", source, turn.__name__)
            self.assertNotIn("max_tool_calls", source, turn.__name__)

    def test_a_skill_turn_still_stops_after_eight_rounds(self) -> None:
        """The widened budget is V2-only: Skill still fails at the ninth round."""
        from app.services.general_authoring_agent_service import (
            AuthoringToolLoop,
            AuthoringTurnError,
        )

        rounds = [[{"name": "noop", "arguments": {}}] for _ in range(12)]
        model = _ScriptedModel(rounds)
        loop = AuthoringToolLoop(
            llm_client=model, resolved=MagicMock(), source_context={},
        )
        with self.assertRaises(AuthoringTurnError) as error:
            loop.run(
                system_prompt="s", user_message="u",
                tool_names=["noop"], schemas={"noop": {"type": "object", "properties": {},
                                                        "required": [], "additionalProperties": False}},
                executor=lambda _name, _args: {"ok": True},
                finalize_tool="finalize",
            )
        self.assertEqual(error.exception.reason_code, "authoring_turn_budget_exceeded")
        self.assertEqual(model.calls, 8, "Skill/V1 still stop at the global eight rounds")

    def test_the_v2_round_budget_is_still_a_hard_bound(self) -> None:
        """Widened, not removed: a model that never finalizes still fails."""
        from app.services.general_authoring_agent_service import workflow_v2_max_model_rounds

        store = _store()
        _session(store)
        # One legal, harmless call per round, forever — never a finalize.
        rounds = [[_add("start_input", f"s{index}", {"fields": [
            {"key": "q", "label": "问题", "type": "text", "required": True}]})]
            for index in range(workflow_v2_max_model_rounds() + 5)]
        with _TurnHarness(rounds) as harness:
            updated = _run_turn(store, harness)
        self.assertEqual(updated["active_turn"]["reason_code"], "authoring_turn_budget_exceeded")
        self.assertEqual(updated["revision"], 0, "an over-budget turn commits nothing")
        self.assertIsNone(updated["current"])

    def test_the_wall_clock_still_ends_a_slow_turn_before_the_rounds_do(self) -> None:
        """The extra rounds must not become an extra minute of wall clock."""
        from app.services.general_authoring_agent_service import (
            AuthoringToolLoop,
            AuthoringTurnError,
            TURN_BUDGET_SECONDS,
            workflow_v2_max_model_rounds,
        )

        ticks = iter([0.0] + [TURN_BUDGET_SECONDS + 1.0] * 50)
        loop = AuthoringToolLoop(
            llm_client=_ScriptedModel([[{"name": "noop", "arguments": {}}]] * 50),
            resolved=MagicMock(),
            source_context={},
            max_model_rounds=workflow_v2_max_model_rounds(),
            clock=lambda: next(ticks),
        )
        with self.assertRaises(AuthoringTurnError) as error:
            loop.run(
                system_prompt="s", user_message="u", tool_names=["noop"],
                schemas={"noop": {"type": "object", "properties": {}, "required": [],
                                   "additionalProperties": False}},
                executor=lambda _name, _args: {"ok": True},
                finalize_tool="finalize",
            )
        self.assertEqual(error.exception.reason_code, "authoring_turn_budget_exceeded")
        self.assertEqual(error.exception.detail, "time budget")

    def test_cancellation_still_ends_the_turn_immediately(self) -> None:
        """More rounds must not make a cancel take longer to land."""
        from app.services.general_authoring_agent_service import (
            AuthoringToolLoop,
            AuthoringTurnError,
            workflow_v2_max_model_rounds,
        )

        model = _ScriptedModel([[{"name": "noop", "arguments": {}}]] * 50)
        loop = AuthoringToolLoop(
            llm_client=model, resolved=MagicMock(), source_context={},
            max_model_rounds=workflow_v2_max_model_rounds(),
        )

        def _cancelled() -> None:
            raise AuthoringTurnError("cancelled_by_user", "stop")

        with self.assertRaises(AuthoringTurnError) as error:
            loop.run(
                system_prompt="s", user_message="u", tool_names=["noop"],
                schemas={"noop": {"type": "object", "properties": {}, "required": [],
                                   "additionalProperties": False}},
                executor=lambda _name, _args: {"ok": True},
                finalize_tool="finalize",
                should_continue=_cancelled,
            )
        self.assertEqual(error.exception.reason_code, "cancelled_by_user")
        self.assertEqual(model.calls, 0, "cancelled before the model was ever called")


# -- 19. a child capability must come from this round's catalog (P1-10) ----
class TestChildCapabilityCatalog(unittest.TestCase):
    def _skill_graph(self, skill_id="sk-child"):
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        tools = WorkflowV2GraphTools({})
        tools.execute(*_call(_add("start_input", "s", {"fields": [
            {"key": "question", "label": "问题", "type": "text", "required": True}]})))
        tools.execute(*_call(_add("skill", "sk", {"skill_id": skill_id, "input_mapping": {}})))
        tools.execute(*_call(_add("output", "o", {"fields": [{
            "key": "answer", "label": "回答", "value_ref": _ref("sk", "text"),
            "primary": True, "nullable": False}]})))
        tools.execute(*_call(_connect("s", "sk")))
        tools.execute(*_call(_connect("sk", "o")))
        return tools.definition

    def _validate(self, *, catalog, write_capable=(), skill_id="sk-child"):
        from app.services.general_authoring_session_service import validate_candidate_for_session

        candidate = {
            "object_type": "workflow", "display_name": "流程", "description": "d",
            "workflow_spec": {"format": V2, "workflow_definition": self._skill_graph(skill_id)},
            "environment_requirements": [],
        }
        session = {
            "object_type": "workflow", "operation": "create", "workflow_format": V2,
            "resources": [], "collections": [], "base": None,
        }
        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value={"connections": []},
             ), \
             patch(f"{_V2}.DbDependencyResolver") as resolver, \
             patch(f"{_V2}.build_workflow_v2_skill_catalog", return_value=catalog), \
             patch(f"{_V2}.workflow_v2_write_capable_skill_ids", return_value=set(write_capable)):
            # Deliberately resolvable: "the resolver can reach it" must not be
            # what decides whether an author may name it.
            resolver.return_value.resolve_skill.return_value = {
                "skill_id": skill_id, "skill_version_id": "sv-child", "version_label": "v1",
                "runtime_mode": "default", "external_bindings": [],
                "external_write_capable": skill_id in set(write_capable),
                "input_schema": {"fields": []},
            }
            return validate_candidate_for_session(
                MagicMock(), session=session, candidate=candidate, user_id="u1", is_admin=False,
            )

    def test_a_capability_outside_the_catalog_is_refused_though_it_resolves(self) -> None:
        blocking = self._validate(
            catalog=[{"skill_id": "sk-shown", "display_name": "展示过的能力", "callable": True}],
            skill_id="sk-guessed",
        )
        self.assertTrue(any("resource_access_denied" in item for item in blocking))
        self.assertTrue(any("不在本次可选能力目录中" in item for item in blocking))

    def test_a_catalog_read_only_capability_passes(self) -> None:
        blocking = self._validate(
            catalog=[{"skill_id": "sk-child", "display_name": "子能力", "callable": True}],
        )
        self.assertEqual(blocking, [])

    def test_a_catalog_write_capable_capability_points_at_external_action(self) -> None:
        blocking = self._validate(
            catalog=[{
                "skill_id": "sk-child", "display_name": "子能力",
                "callable": False, "not_callable_reason": "external_write",
            }],
            write_capable=("sk-child",),
        )
        self.assertTrue(any("unsupported_runtime_capability" in item for item in blocking))
        self.assertTrue(any("获取外部数据或写入外部系统" in item for item in blocking))
        # Exactly one reason: the write boundary, not a duplicate catalog miss.
        self.assertEqual(len(blocking), 1)

    def test_a_capability_listed_but_not_callable_is_refused(self) -> None:
        blocking = self._validate(
            catalog=[{"skill_id": "sk-child", "display_name": "子能力", "callable": False}],
        )
        self.assertTrue(any("不在本次可选能力目录中" in item for item in blocking))

    def test_apply_rechecks_the_catalog_instead_of_trusting_the_turn(self) -> None:
        from app.services.general_authoring_service import apply_session_candidate

        session = _apply_session()
        session["current_valid_snapshot"]["workflow_spec"]["workflow_definition"] = self._skill_graph()
        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value={"connections": []},
             ), \
             patch(f"{_V2}.DbDependencyResolver") as resolver, \
             patch(f"{_V2}.build_workflow_v2_skill_catalog", return_value=[]), \
             patch(f"{_V2}.workflow_v2_write_capable_skill_ids", return_value=set()), \
             patch(f"{_SERVICE}._find_existing_apply", return_value=None), \
             patch("app.services.skill_service.create_skill_version") as create_version:
            resolver.return_value.resolve_skill.return_value = {
                "skill_id": "sk-child", "skill_version_id": "sv-child", "version_label": "v1",
                "runtime_mode": "default", "external_bindings": [],
                "external_write_capable": False, "input_schema": {"fields": []},
            }
            with self.assertRaises(ValueError) as error:
                apply_session_candidate(
                    _apply_conn(), session=session, user_id="u1", is_admin=False,
                )
        self.assertIn("candidate_invalid", str(error.exception))
        create_version.assert_not_called()


# -- 20. the editable envelope is validated too (P1-11) --------------------
_SECRET_DEFAULT = "Bearer sk-ABCDEFGHIJKLMNOPQRSTUVWX"


class TestManualEnvelopeIsValidated(unittest.TestCase):
    """`PUT /candidate` reaches Redis, the public session, the diff and undo.

    The graph validator only ever sees ``workflow_definition``, so the rest of
    the envelope has to be parsed against the contracts the authoring layer
    already owns — otherwise a manual submit is a way around
    ``EnvironmentRequirement``, which exists precisely to keep secret-shaped
    defaults out of the draft store.
    """

    def _prepared(self):
        store = _store()
        _session(store)
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            first = _run_turn(store, harness)
        return store, first

    def _submit(self, store, candidate, *, expected_revision=1):
        from app.services.general_authoring_session_service import submit_candidate

        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value={"connections": []},
             ):
            return submit_candidate(
                MagicMock(), session_id="gas_v2", expected_revision=expected_revision,
                candidate=candidate, user_id="u1", is_admin=False, store=store,
            )

    def _rejected(self, mutate) -> dict:
        """Submit a mutated candidate, assert nothing moved, return the session."""
        from app.services.general_authoring_session_service import AuthoringError

        store, first = self._prepared()
        candidate = deepcopy(first["current"])
        mutate(candidate)
        with self.assertRaises(AuthoringError) as error:
            self._submit(store, candidate)
        self.assertEqual(error.exception.reason_code, "candidate_invalid")
        after = store.get_session(user_id="u1", session_id="gas_v2")
        self.assertEqual(after["revision"], 1)
        self.assertEqual(after["current_valid_snapshot"], first["current"])
        self.assertEqual(after["last_diff"], first["last_diff"])
        return after

    def test_a_secret_shaped_environment_default_never_reaches_the_store(self) -> None:
        """The exact reproduction from the first Codex review."""
        after = self._rejected(lambda candidate: candidate.update({
            "environment_requirements": [{
                "name": "UPSTREAM_HEADER",
                "purpose": "上游鉴权头",
                "required": True,
                "default": _SECRET_DEFAULT,
            }],
        }))
        blob = json.dumps(after, ensure_ascii=False)
        self.assertNotIn(_SECRET_DEFAULT, blob)
        self.assertNotIn("sk-ABCDEFGHIJKLMNOPQRSTUVWX", blob)

    def test_an_unknown_environment_field_is_refused(self) -> None:
        self._rejected(lambda candidate: candidate.update({
            "environment_requirements": [{
                "name": "UPSTREAM_HOST", "purpose": "上游地址",
                "required": True, "injected_secret_ref": "vault://x",
            }],
        }))

    def test_a_sensitive_environment_name_is_refused(self) -> None:
        self._rejected(lambda candidate: candidate.update({
            "environment_requirements": [
                {"name": "UPSTREAM_API_KEY", "purpose": "上游密钥", "required": True},
            ],
        }))

    def test_too_many_environment_declarations_are_refused(self) -> None:
        self._rejected(lambda candidate: candidate.update({
            "environment_requirements": [
                {"name": f"VAR_{index}", "purpose": "说明", "required": False}
                for index in range(33)
            ],
        }))

    def test_an_over_long_name_or_description_cannot_bypass_the_tool_limits(self) -> None:
        from app.schemas.general_authoring import GeneralAuthoringModelDraft

        self._rejected(lambda candidate: candidate.update({"display_name": "长" * 121}))
        self._rejected(lambda candidate: candidate.update({"description": "长" * 1001}))
        self._rejected(lambda candidate: candidate.update({"display_name": ""}))
        self._rejected(lambda candidate: candidate.update({"description": ""}))
        # And the limits are the natural-language contract's, not a second copy.
        from app.schemas.general_authoring import WorkflowV2ManualCandidate

        for field in ("display_name", "description"):
            self.assertEqual(
                WorkflowV2ManualCandidate.model_fields[field].metadata,
                GeneralAuthoringModelDraft.model_fields[field].metadata,
            )

    def test_a_caller_cannot_self_report_host_derived_resource_state(self) -> None:
        from app.services.general_authoring_session_service import AuthoringError

        store = _store()
        _session(store, resources=[{
            "file_id": "f-1", "role": "reference", "display_name": "指南.pdf",
            "doc_id": "doc-1", "index_status": "success", "searchable": True,
        }])
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            first = _run_turn(store, harness)
        candidate = deepcopy(first["current"])
        candidate["display_name"] = "改个名字"
        candidate["resources"] = [{
            "file_id": "f-1", "role": "reference",
            # Host-derived: the caller may echo the catalog, never invent it.
            "index_status": "success", "searchable": True, "doc_id": "doc-9",
        }]
        with self.assertRaises(AuthoringError) as error:
            self._submit(store, candidate)
        self.assertEqual(error.exception.reason_code, "candidate_invalid")
        self.assertIn("doc_id", error.exception.detail)
        self.assertEqual(
            store.get_session(user_id="u1", session_id="gas_v2")["revision"], 1
        )

    def test_an_unknown_resource_field_is_refused_rather_than_dropped(self) -> None:
        from app.services.general_authoring_session_service import AuthoringError

        store, first = self._prepared()
        candidate = deepcopy(first["current"])
        candidate["display_name"] = "改个名字"
        candidate["resources"] = [{"file_id": "f-1", "role": "reference", "owner_user_id": "u2"}]
        with self.assertRaises(AuthoringError) as error:
            self._submit(store, candidate)
        # Not silently dropped and then reported as "no business change".
        self.assertEqual(error.exception.reason_code, "candidate_invalid")

    def test_a_legal_environment_declaration_still_submits(self) -> None:
        store, first = self._prepared()
        candidate = deepcopy(first["current"])
        candidate["environment_requirements"] = [
            {"name": "UPSTREAM_HOST", "purpose": "上游地址", "required": True, "default": "10.0.0.1"},
        ]
        updated = self._submit(store, candidate)
        self.assertEqual(updated["revision"], 2)
        self.assertEqual(
            updated["current"]["environment_requirements"],
            [{"name": "UPSTREAM_HOST", "purpose": "上游地址", "required": True, "default": "10.0.0.1"}],
        )

    def test_a_legal_resource_echo_of_the_catalog_still_submits(self) -> None:
        store = _store()
        catalog_entry = {
            "file_id": "f-1", "role": "reference", "display_name": "指南.pdf",
            "doc_id": "doc-1", "index_status": "success", "searchable": True,
        }
        _session(store, resources=[catalog_entry])
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            first = _run_turn(store, harness)
        candidate = deepcopy(first["current"])
        candidate["display_name"] = "改个名字"
        candidate["resources"] = [dict(catalog_entry)]
        updated = self._submit(store, candidate)
        self.assertEqual(updated["revision"], 2)
        self.assertEqual(updated["current"]["resources"], [catalog_entry])

    def test_the_v1_manual_contract_is_not_narrowed(self) -> None:
        from app.services.general_authoring_session_service import submit_candidate

        store = _store()
        _session(store, workflow_format=V1)
        candidate = {
            "object_type": "workflow", "display_name": "V1 流程", "description": "d",
            "workflow_spec": {
                "input_schema": [{"key": "q", "label": "问题", "type": "text", "required": True}],
                "output_schema": [],
                "workflow_definition": {"format": V1, "nodes": [], "edges": []},
            },
            "environment_requirements": [],
        }
        with patch(f"{_SESSION}.validate_workflow_candidate", return_value=[]):
            updated = submit_candidate(
                MagicMock(), session_id="gas_v2", expected_revision=0, candidate=candidate,
                user_id="u1", is_admin=False, store=store,
            )
        self.assertEqual(updated["revision"], 1)


# -- 21. failure text is never echoed back (P1-12) -------------------------
_HOSTILE = "https://internal.example/Users/ryan/private?api_key=sk-ABCDEFGHIJKLMNOPQRST"
_HOSTILE_FRAGMENTS = (
    "internal.example", "/Users/ryan", "api_key", "sk-ABCDEFGHIJKLMNOPQRST", "https://",
)


class TestFailureDetailIsNotEchoed(unittest.TestCase):
    """A round's public reason is host-authored, not a copy of the input.

    Every builder error, compiler message and catalog rejection quotes the
    candidate's own step references, resource ids and config values — all of
    which a model or a hand-written candidate chooses.  So the publication
    boundary keeps the host-owned code and drops the text entirely; there is no
    pattern list to defeat.
    """

    def _assert_clean(self, session: dict) -> None:
        blob = json.dumps(session, ensure_ascii=False)
        for fragment in _HOSTILE_FRAGMENTS:
            self.assertNotIn(fragment, blob)

    def test_a_builder_argument_carrying_a_url_path_and_secret_is_not_echoed(self) -> None:
        """The exact reproduction from the first Codex review."""
        store = _store()
        _session(store)
        rounds = [[
            _add("llm", "gen", {
                "prompt_template": "x {{q}}",
                "inputs": {"q": _ref(_HOSTILE, "question")},
                "output": {"mode": "text", "json_schema": None},
                "generation": {"temperature": 0.2, "max_tokens": 1024},
            }),
            {"name": "finalize_workflow_candidate", "arguments": {"summary": "坏图"}},
        ]]
        with _TurnHarness(rounds) as harness:
            updated = _run_turn(store, harness)
        self.assertEqual(updated["revision"], 0)
        self.assertEqual(updated["active_turn"]["state"], "failed")
        self.assertEqual(_codes(updated["active_turn"]), ["candidate_invalid"])
        self._assert_clean(updated)
        # The whole stored session, not just the public projection.
        self._assert_clean(store.get_session(user_id="u1", session_id="gas_v2"))

    def test_a_hostile_config_field_name_is_not_echoed(self) -> None:
        store = _store()
        _session(store)
        rounds = [[
            {"name": "add_workflow_node", "arguments": {
                "type": "start_input", "client_ref": "s", "label": "开始",
                "config": {"fields": [], _HOSTILE: 1},
            }},
            {"name": "finalize_workflow_candidate", "arguments": {"summary": "坏图"}},
        ]]
        with _TurnHarness(rounds) as harness:
            updated = _run_turn(store, harness)
        self._assert_clean(updated)

    def test_a_hostile_document_id_is_not_echoed_by_the_catalog_check(self) -> None:
        store = _store()
        _session(store, resources=[{"doc_id": "doc-1", "display_name": "指南"}])
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            _run_turn(store, harness)
        rounds = [[
            _add("knowledge_retrieval", "kb", {
                "query_ref": _ref("start_1", "question"),
                "scope_refs": [{"kind": "document", "id": _HOSTILE}],
            }),
            _connect("start_1", "kb"),
            {"name": "finalize_workflow_candidate", "arguments": {"summary": "加检索"}},
        ]]
        with _TurnHarness(
            rounds,
            resolver={"resolve_knowledge_scope": {
                "scope_refs": [], "resolved_doc_ids": [_HOSTILE], "documents": [],
            }},
        ) as harness:
            updated = _run_turn(store, harness, expected_revision=1, turn_id="t_v2_0002")
        # Still the specific, actionable category (the dangling step is reported
        # too, which is correct — both are real problems with this round)...
        self.assertEqual(updated["active_turn"]["reason_code"], "resource_access_denied")
        self.assertIn("resource_access_denied", _codes(updated["active_turn"]))
        # ...with none of the untrusted value.
        self._assert_clean(updated)

    def test_a_hostile_operation_id_is_not_echoed(self) -> None:
        store = _store()
        _session(store)
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            _run_turn(store, harness)
        rounds = [[
            _add("external_action", "ext", {
                "connection_id": "conn-1", "operation_id": _HOSTILE,
                "effect": "read", "input_mapping": {},
            }),
            _connect("start_1", "ext"),
            {"name": "finalize_workflow_candidate", "arguments": {"summary": "加操作"}},
        ]]
        with _TurnHarness(
            rounds,
            resolver={"resolve_external_operation": {
                "connection_id": "conn-1", "operation_id": _HOSTILE, "effect": "read",
                "config_revision": 1, "contract_snapshot": {"effect": "read", "request_fields": []},
            }},
        ) as harness:
            updated = _run_turn(store, harness, expected_revision=1, turn_id="t_v2_0002")
        self.assertEqual(updated["active_turn"]["reason_code"], "needs_configuration")
        self._assert_clean(updated)

    def test_a_hostile_child_capability_id_is_not_echoed(self) -> None:
        store = _store()
        _session(store)
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            _run_turn(store, harness)
        rounds = [[
            _add("skill", "sk", {"skill_id": _HOSTILE, "input_mapping": {}}),
            _connect("start_1", "sk"),
            {"name": "finalize_workflow_candidate", "arguments": {"summary": "加能力"}},
        ]]
        with _TurnHarness(
            rounds,
            resolver={"resolve_skill": {
                "skill_id": _HOSTILE, "skill_version_id": "sv-child", "version_label": "v1",
                "runtime_mode": "default", "external_bindings": [],
                "external_write_capable": False, "input_schema": {"fields": []},
            }},
        ) as harness:
            updated = _run_turn(store, harness, expected_revision=1, turn_id="t_v2_0002")
        self.assertEqual(updated["active_turn"]["reason_code"], "resource_access_denied")
        self._assert_clean(updated)

    def test_the_four_categories_still_differ_after_redaction(self) -> None:
        from app.services.general_authoring_session_service import _public_blocking

        cases = {
            "needs_configuration": ["needs_configuration: 该外部操作不可用（op-9）"],
            "resource_access_denied": ["resource_access_denied: doc-9"],
            "workflow_v2_disabled": ["workflow_v2_disabled: general_workflow_v2 is disabled"],
            "workflow_graph_invalid": ["workflow_graph_invalid: output node must exist"],
        }
        for expected, blocking in cases.items():
            published = _public_blocking("candidate_invalid", blocking)
            self.assertEqual([item["code"] for item in published], [expected])
            self.assertTrue(published[0]["message"])
            # The message is host-authored, never the validator's text.
            self.assertNotIn(blocking[0].split(": ", 1)[1], published[0]["message"])

    def test_an_unpublishable_code_falls_back_to_the_round_reason(self) -> None:
        from app.services.general_authoring_session_service import _public_blocking

        published = _public_blocking("candidate_invalid", [f"{_HOSTILE}: 随便什么"])
        self.assertEqual([item["code"] for item in published], ["candidate_invalid"])
        self._assert_clean({"blocking": published})

    def test_the_publishable_codes_are_derived_from_host_constants(self) -> None:
        from app.services.general_authoring_session_service import _publishable_codes
        from app.services.general_workflow_v2_registry import NODE_SPECS

        codes = _publishable_codes()
        for spec in NODE_SPECS.values():
            for code in spec.error_codes:
                self.assertIn(code, codes)
        self.assertIn("workflow_dependency_unresolved", codes)

    def test_a_failed_round_still_leaves_the_previous_candidate_appliable(self) -> None:
        store = _store()
        _session(store, resources=[{"doc_id": "doc-1", "display_name": "指南"}])
        with _TurnHarness(MINIMAL_ROUNDS) as harness:
            first = _run_turn(store, harness)
        rounds = [[
            _add("knowledge_retrieval", "kb", {
                "query_ref": _ref("start_1", "question"),
                "scope_refs": [{"kind": "document", "id": _HOSTILE}],
            }),
            _connect("start_1", "kb"),
            {"name": "finalize_workflow_candidate", "arguments": {"summary": "加检索"}},
        ]]
        with _TurnHarness(
            rounds,
            resolver={"resolve_knowledge_scope": {
                "scope_refs": [], "resolved_doc_ids": [_HOSTILE], "documents": [],
            }},
        ) as harness:
            updated = _run_turn(store, harness, expected_revision=1, turn_id="t_v2_0002")
        self.assertEqual(updated["revision"], 1)
        self.assertEqual(updated["current"], first["current"])
        self.assertEqual(updated["validation"], first["validation"])

    def test_the_conversation_and_diff_carry_no_untrusted_value(self) -> None:
        store = _store()
        _session(store)
        rounds = [[
            _add("llm", "gen", {
                "prompt_template": "x {{q}}",
                "inputs": {"q": _ref(_HOSTILE, "question")},
                "output": {"mode": "text", "json_schema": None},
                "generation": {"temperature": 0.2, "max_tokens": 1024},
            }),
            {"name": "finalize_workflow_candidate", "arguments": {"summary": "坏图"}},
        ]]
        with _TurnHarness(rounds) as harness:
            updated = _run_turn(store, harness, message="请加一步生成")
        self._assert_clean({"c": updated["conversation"], "d": updated["last_diff"]})


# -- 22. admin revise replay (P1-13) ---------------------------------------
class TestAdminReviseReplay(unittest.TestCase):
    """An admin may revise a Skill they do not own.

    The replay lookup therefore cannot key on ownership: if it does, every admin
    retry after a lost Redis ``finish`` writes a second Version on someone
    else's Skill.
    """

    def _run(self, session, *, versions, create_calls, is_admin, executed_calls=None):
        from app.services.general_authoring_service import apply_session_candidate

        def create_version(conn_arg, skill_id, payload, *, caller_is_admin=False):
            create_calls.append(payload)
            return f"sv-new-{len(create_calls)}"

        recorded_params: list = []
        #: The Skill under revise belongs to a member, not to the admin running
        #: Apply.  The fake honours the owner predicate the way PostgreSQL would,
        #: so an ownership-keyed lookup really does come back empty here.
        skill_owner = "member-1"

        def fetch_all(conn_arg, sql, params=None):
            recorded_params.append((sql, params))
            if "COALESCE(s.owner_user_id, s.updated_by) = %s" in sql:
                if (params or (None, None))[1] != skill_owner:
                    return []
            return versions

        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value={"connections": []},
             ), \
             patch(f"{_SERVICE}.fetch_all", side_effect=fetch_all), \
             patch(f"{_SERVICE}._runtime_model_ready", return_value=True), \
             patch(f"{_SERVICE}._assert_baseline_unchanged"), \
             patch("app.services.skill_service.create_skill_version", side_effect=create_version), \
             patch("app.core.database.execute") as executed, \
             patch("app.core.database.fetch_one", return_value={
                 "skill_id": "sk-owned-by-member", "visibility_scope": "user",
                 "owner_user_id": "member-1", "updated_by": "member-1",
             }):
            result = apply_session_candidate(
                _apply_conn(), session=session, user_id="admin-1", is_admin=is_admin,
            )
        if executed_calls is not None:
            executed_calls.append(executed)
        return result, recorded_params, executed

    def _session(self, *, was_active_published):
        return _apply_session(operation="revise", base={
            "skill_id": "sk-owned-by-member", "version_id": "sv-base", "snapshot_hash": "h1",
            "was_active_published": was_active_published,
        })

    def _committed(self, version_id):
        return [{
            "skill_id": "sk-owned-by-member",
            "skill_version_id": version_id,
            "authoring_meta_json": json.dumps({"general_authoring_session_id": "gas_v2"}),
        }]

    def _crash_window(self, *, was_active_published):
        session = self._session(was_active_published=was_active_published)
        first_calls: list = []
        first, _params, _executed = self._run(
            session, versions=[], create_calls=first_calls, is_admin=True,
        )
        second_calls: list = []
        second, params, executed = self._run(
            session, versions=self._committed(first["version_id"]),
            create_calls=second_calls, is_admin=True,
        )
        self.assertEqual(len(first_calls), 1)
        self.assertEqual(second_calls, [], "the replay created a second Version")
        self.assertEqual(first["version_id"], second["version_id"])
        executed.assert_not_called()
        return params

    def test_an_admin_replay_on_a_published_baseline_returns_the_same_version(self) -> None:
        """The exact reproduction from the first Codex review."""
        params = self._crash_window(was_active_published=True)
        sql, args = params[0]
        # The owner predicate is what made the admin replay blind; it is gone,
        # and the lookup is keyed on the exact base Skill alone.
        self.assertNotIn("owner_user_id", sql)
        self.assertEqual(args, ("sk-owned-by-member",))

    def test_an_admin_replay_on_an_unpublished_baseline_returns_the_same_version(self) -> None:
        self._crash_window(was_active_published=False)

    def test_a_member_still_only_sees_their_own_skill(self) -> None:
        from app.services.general_authoring_service import _find_existing_revise_apply

        with patch(f"{_SERVICE}.fetch_all", return_value=[]) as fetched:
            _find_existing_revise_apply(
                MagicMock(), draft_id="gas_v2", skill_id="sk-1", user_id="u1", is_admin=False,
            )
        sql, args = fetched.call_args.args[1], fetched.call_args.args[2]
        self.assertIn("COALESCE(s.owner_user_id, s.updated_by) = %s", sql)
        self.assertEqual(args, ("sk-1", "u1"))

    def test_an_admin_replay_still_refuses_a_version_from_another_session(self) -> None:
        other = [{
            "skill_id": "sk-owned-by-member", "skill_version_id": "sv-other",
            "authoring_meta_json": json.dumps({"general_authoring_session_id": "gas_other"}),
        }]
        calls: list = []
        result, _params, _executed = self._run(
            self._session(was_active_published=True), versions=other,
            create_calls=calls, is_admin=True,
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["version_id"], "sv-new-1")


# -- 23. the visible summary of a successful round (P1-14) -----------------
class TestSuccessSummaryIsHostOwned(unittest.TestCase):
    """A valid graph is no evidence that the prose beside it is publishable.

    The model's ``finalize`` summary is persisted in Redis and shown in the
    conversation, so on the V2 path it is dropped and rebuilt from facts the
    host owns: which of its own tools ran, and what the graph now looks like
    under the registry's own labels.
    """

    def _rounds(self, summary: str) -> list[list[dict]]:
        rounds = deepcopy(MINIMAL_ROUNDS)
        rounds[0] = [_identity("问答流程", "根据知识回答问题"), *rounds[0]]
        rounds[0][-1] = {"name": "finalize_workflow_candidate", "arguments": {"summary": summary}}
        return rounds

    def test_a_hostile_summary_on_a_valid_graph_is_not_persisted(self) -> None:
        """The exact reproduction from the second Codex review."""
        hostile = f"已连接 {_HOSTILE}"
        store = _store()
        _session(store)
        with _TurnHarness(self._rounds(hostile)) as harness:
            updated = _run_turn(store, harness)
        # The round genuinely succeeded: the candidate is saved and applicable.
        self.assertEqual(updated["revision"], 1)
        self.assertEqual(updated["active_turn"]["state"], "succeeded")
        self.assertEqual(
            len(updated["current"]["workflow_spec"]["workflow_definition"]["nodes"]), 3
        )
        # ...and none of the model's prose survived anywhere.
        for blob in (
            json.dumps(updated, ensure_ascii=False),
            json.dumps(store.get_session(user_id="u1", session_id="gas_v2"), ensure_ascii=False),
        ):
            for fragment in _HOSTILE_FRAGMENTS:
                self.assertNotIn(fragment, blob)
            self.assertNotIn("已连接", blob)

    def test_the_host_summary_still_reads_as_a_business_sentence(self) -> None:
        store = _store()
        _session(store)
        with _TurnHarness(self._rounds("随便什么")) as harness:
            updated = _run_turn(store, harness)
        summary = updated["conversation"][-1]["content"]
        self.assertEqual(updated["conversation"][-1]["role"], "assistant")
        self.assertIn("已更新流程", summary)
        self.assertIn("新增 3 个步骤", summary)
        self.assertIn("新增 2 条流转", summary)
        self.assertIn("更新了流程名称与说明", summary)
        self.assertIn("当前共 3 个步骤、2 条流转", summary)
        # Node names come from the registry, not from the candidate's labels.
        self.assertIn("开始", summary)

    def test_a_later_round_describes_only_what_it_changed(self) -> None:
        store = _store()
        _session(store)
        with _TurnHarness(self._rounds("首轮")) as harness:
            _run_turn(store, harness)
        with _TurnHarness([_rename("gen_2")]) as harness:
            updated = _run_turn(store, harness, expected_revision=1, turn_id="t_v2_0002")
        summary = updated["conversation"][-1]["content"]
        self.assertIn("修改 1 个步骤", summary)
        self.assertNotIn("新增", summary)
        self.assertNotIn("已改名", summary)

    def test_the_summary_carries_no_step_id_label_or_config_value(self) -> None:
        store = _store()
        _session(store)
        rounds = self._rounds("首轮")
        # A hostile *label* is business data the canvas shows, but it must not be
        # spliced into the platform's own sentence either.
        rounds[0][1]["arguments"]["label"] = _HOSTILE
        with _TurnHarness(rounds) as harness:
            updated = _run_turn(store, harness)
        summary = updated["conversation"][-1]["content"]
        for fragment in (*_HOSTILE_FRAGMENTS, "start_1", "gen_2", "out_3"):
            self.assertNotIn(fragment, summary)

    def test_the_tool_trace_stays_name_and_ok_only(self) -> None:
        store = _store()
        _session(store)
        with _TurnHarness(self._rounds("首轮")) as harness:
            updated = _run_turn(store, harness)
        trace = updated["conversation"][-1]["tool_trace"]
        self.assertTrue(trace)
        for entry in trace:
            self.assertEqual(set(entry), {"tool", "ok"})
            self.assertIsInstance(entry["ok"], bool)

    def test_the_summary_is_built_from_the_trace_and_the_graph_only(self) -> None:
        from app.services.general_authoring_session_service import _workflow_v2_turn_summary

        summary = _workflow_v2_turn_summary(
            trace=[
                {"tool": "add_workflow_node", "ok": True},
                {"tool": "add_workflow_node", "ok": True},
                # A failed call is not something the round "did".
                {"tool": "delete_workflow_node", "ok": False},
            ],
            definition={
                "nodes": [
                    {"id": "start_1", "type": "start_input", "label": _HOSTILE},
                    {"id": "out_2", "type": "output", "label": _HOSTILE},
                ],
                "edges": [{"id": "e1"}],
            },
        )
        self.assertIn("新增 2 个步骤", summary)
        self.assertNotIn("删除", summary)
        self.assertIn("当前共 2 个步骤、1 条流转", summary)
        for fragment in _HOSTILE_FRAGMENTS:
            self.assertNotIn(fragment, summary)

    def test_a_round_that_changed_nothing_says_so_without_the_model_prose(self) -> None:
        from app.services.general_authoring_session_service import _workflow_v2_turn_summary

        summary = _workflow_v2_turn_summary(
            trace=[{"tool": "validate_workflow_candidate", "ok": True}],
            definition={"nodes": [], "edges": []},
        )
        self.assertIn("本轮没有改动流程", summary)
        self.assertIn("不在可选目录里", summary)

    def test_the_v2_prompt_no_longer_promises_the_model_a_visible_summary(self) -> None:
        from app.services.general_authoring_session_service import _WORKFLOW_V2_SYSTEM_PROMPT

        self.assertIn("不会展示给用户", _WORKFLOW_V2_SYSTEM_PROMPT)


class TestOtherFormatsKeepTheirSummary(unittest.TestCase):
    """Only the V2 summary owner is tightened; Skill and V1 are untouched."""

    def _skill_session(self, store):
        session = {
            "session_id": "gas_skill", "request_id": "req_skilltest",
            "object_type": "skill", "operation": "create", "state": "ready", "revision": 0,
            "current_valid_snapshot": None, "previous_valid_snapshot": None, "last_diff": None,
            "validation": {"blocking": []}, "conversation": [], "active_turn": None,
            "apply_result": None,
            "authoring_model_provenance": {
                "provider_id": "p1", "model_id": "m1", "config_version": 22,
                "api_base_fingerprint": "abc",
            },
            "base": None, "resources": [], "collections": [],
            "initial_description": "写一个问答能力", "runtime_model_ready": True,
        }
        return store.create_session(user_id="u1", request_id="req_skilltest", session=session)

    def test_a_skill_turn_still_shows_the_model_summary(self) -> None:
        from app.services.general_authoring_session_service import run_turn

        store = _store()
        self._skill_session(store)
        model = _ScriptedModel([[
            {"name": "set_skill_identity", "arguments": {
                "display_name": "制度问答", "description": "根据制度回答问题",
            }},
            {"name": "set_skill_spec", "arguments": {
                "runtime_mode": "default",
                "input_schema": {"fields": [
                    {"key": "question", "label": "问题", "type": "text", "required": True},
                ]},
                "output_schema": {"result_contract": {"kind": "text", "description": "文本回答"}},
                "prompt_template": "回答 {{question}}",
            }},
            {"name": "finalize_skill_candidate", "arguments": {"summary": "已按要求生成问答能力"}},
        ]])
        with patch(f"{_SESSION}._assert_route_stable", return_value=MagicMock()):
            updated = run_turn(
                MagicMock(), session_id="gas_skill", turn_id="t_skill_0001", expected_revision=0,
                message="做一个问答能力", user_id="u1", is_admin=False, store=store,
                llm_client=model,
            )
        self.assertEqual(updated["revision"], 1)
        self.assertEqual(updated["conversation"][-1]["content"], "已按要求生成问答能力")

    def test_a_v1_workflow_turn_still_shows_the_model_summary(self) -> None:
        from app.services.general_authoring_session_service import run_turn

        store = _store()
        snapshot = {
            "object_type": "workflow", "display_name": "V1 流程", "description": "说明",
            "workflow_spec": {
                "input_schema": [{"key": "q", "label": "问题", "type": "text", "required": True}],
                "output_schema": [],
                "workflow_definition": {
                    "format": V1,
                    "nodes": [{"id": "start_1", "type": "start_input", "data": {"label": "开始"}}],
                    "edges": [],
                },
            },
            "environment_requirements": [],
        }
        _session(store, snapshot=snapshot, workflow_format=V1)
        model = _ScriptedModel([[
            {"name": "update_workflow_node", "arguments": {
                "node_ref": "start_1", "patch": {"label": "新的开始"},
            }},
            {"name": "finalize_workflow_candidate", "arguments": {"summary": "已重命名起始节点"}},
        ]])
        with patch(f"{_SESSION}._assert_route_stable", return_value=MagicMock()), \
             patch(f"{_SESSION}.validate_workflow_candidate", return_value=[]), \
             patch(
                 "app.services.general_authoring_service._workflow_skill_catalog",
                 return_value=[],
             ):
            updated = run_turn(
                MagicMock(), session_id="gas_v2", turn_id="t_v1_0002", expected_revision=1,
                message="把起始节点改名", user_id="u1", is_admin=False, store=store,
                llm_client=model,
            )
        self.assertEqual(updated["revision"], 2)
        self.assertEqual(updated["conversation"][-1]["content"], "已重命名起始节点")


if __name__ == "__main__":
    unittest.main()
