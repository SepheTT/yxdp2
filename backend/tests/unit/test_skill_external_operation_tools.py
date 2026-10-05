"""M2: exact-version binding, dual-runtime tool authority and the publish gate.

The negative cases matter most here: a Skill without a binding, a package that
self-declares the tools, a ``code_block_v1`` runtime, the Default Agent
substrate and a clinical Method must all end up with no external reach.
"""

from __future__ import annotations

import json
import unittest
from typing import Any
from unittest.mock import MagicMock, patch

from app.services import external_operation_skill_tools as tools
from app.services import skill_service
from app.services.default_agent_constants import (
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    DEFAULT_AGENT_SKILL_ID,
)
from app.services.external_operation_skill_tools import (
    READ_EXTERNAL_DATA_TOOL,
    WRITE_EXTERNAL_DATA_TOOL,
    build_external_operation_tool_schemas,
    dispatch_external_operation_tool,
    resolve_external_write_test_mode,
    version_external_operation_bindings,
)
from app.services.managed_external_connection_service import (
    ManagedConnectionError,
    normalize_operation,
)
from app.services.skill_config_service import normalize_skill_config
from app.services.tool_runtime.registry import (
    Realm,
    ToolSpec,
    build_runtime_tool_set,
)
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
from app.services.tool_runtime.tool_authority import (
    load_tool_runtime_tools,
    normalize_tool_runtime_tools,
)

from backend.tests.unit.test_managed_external_connection_service import (
    read_operation,
    write_operation,
)

BINDINGS = [
    {"connection_id": "his", "operation_id": "get_patient"},
    {"connection_id": "workorder", "operation_id": "create_ticket"},
]


def grouped_bindings(*, read: bool = True, write: bool = True) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {"read": [], "write": []}
    if read:
        grouped["read"].append(
            {
                "connection_id": "his",
                "connection_display_name": "院内 HIS",
                "operation": normalize_operation(read_operation()),
                "config_revision": 1,
            }
        )
    if write:
        grouped["write"].append(
            {
                "connection_id": "workorder",
                "connection_display_name": "院内工单",
                "operation": normalize_operation(write_operation()),
                "config_revision": 1,
            }
        )
    return grouped


class BindingReadTests(unittest.TestCase):
    def test_reads_raw_column_and_hydrated_dict(self):
        raw = {"skill_config_json": json.dumps({"external_operations": BINDINGS})}
        hydrated = {"skill_config": {"external_operations": BINDINGS}}
        self.assertEqual(version_external_operation_bindings(raw), BINDINGS)
        self.assertEqual(version_external_operation_bindings(hydrated), BINDINGS)

    def test_absent_or_broken_config_means_no_capability(self):
        self.assertEqual(version_external_operation_bindings({}), [])
        self.assertEqual(version_external_operation_bindings({"skill_config_json": "not json"}), [])
        self.assertEqual(
            version_external_operation_bindings({"skill_config": {"external_operations": "nope"}}), []
        )

    def test_skill_config_normalizer_owns_the_field(self):
        config = normalize_skill_config("general", {"external_operations": BINDINGS + BINDINGS})
        self.assertEqual(config["external_operations"], BINDINGS)
        self.assertEqual(normalize_skill_config("general", {})["external_operations"], [])

    def test_skill_config_normalizer_rejects_bad_shape_when_strict(self):
        with self.assertRaises(ValueError):
            normalize_skill_config("general", {"external_operations": [{"connection_id": "his"}]}, strict=True)

    def test_a_studio_run_that_never_chose_falls_back_to_sample(self):
        """P1-39: no choice must mean the safe half, not a live write.

        The confirmation dialog is what turns a Studio test into a real write.
        Every way of arriving here without one — an older client, a catalog that
        failed to load before the user pressed 运行, a hand-made request — is a
        case where nobody agreed to touch the live system.
        """

        studio = {"run_purpose": "studio_eval"}
        self.assertEqual(resolve_external_write_test_mode(None, **studio), "sample")
        self.assertEqual(resolve_external_write_test_mode({}, **studio), "sample")
        self.assertEqual(
            resolve_external_write_test_mode({"external_write_test_mode": "bogus"}, **studio), "sample"
        )
        self.assertEqual(
            resolve_external_write_test_mode({"external_write_test_mode": ""}, **studio), "sample"
        )
        # An explicit choice is still honoured, in both shapes.
        self.assertEqual(
            resolve_external_write_test_mode({"external_write_test_mode": "sample"}, **studio), "sample"
        )
        self.assertEqual(
            resolve_external_write_test_mode({"external_write_test_mode": "real"}, **studio), "real"
        )
        self.assertEqual(
            resolve_external_write_test_mode(
                {"skill_run_context": {"external_write_test_mode": "sample"}}, **studio
            ),
            "sample",
        )
        self.assertEqual(
            resolve_external_write_test_mode(
                {"skill_run_context": {"external_write_test_mode": "real"}}, **studio
            ),
            "real",
        )

    def test_sample_is_unreachable_outside_a_studio_eval_run(self):
        """P1-3: a production run cannot opt into a rehearsed write."""

        forged = {"external_write_test_mode": "sample"}
        for purpose in (None, "", "production_review", "chat_tool", "agent_chat", "scheduled_task"):
            self.assertEqual(
                resolve_external_write_test_mode(forged, run_purpose=purpose), "real", purpose
            )


class ToolSchemaTests(unittest.TestCase):
    def test_schema_enumerates_only_bound_operations(self):
        schemas = build_external_operation_tool_schemas(grouped_bindings())
        names = [item["function"]["name"] for item in schemas]
        self.assertEqual(names, [READ_EXTERNAL_DATA_TOOL, WRITE_EXTERNAL_DATA_TOOL])
        read_schema = schemas[0]["function"]["parameters"]["properties"]["operation_id"]
        self.assertEqual(read_schema["enum"], ["get_patient"])

    def test_only_the_bound_effect_gets_a_tool(self):
        schemas = build_external_operation_tool_schemas(grouped_bindings(write=False))
        self.assertEqual([item["function"]["name"] for item in schemas], [READ_EXTERNAL_DATA_TOOL])

    def test_schema_never_leaks_address_or_auth(self):
        encoded = json.dumps(build_external_operation_tool_schemas(grouped_bindings()), ensure_ascii=False)
        self.assertNotIn("base_url", encoded)
        self.assertNotIn("http", encoded)
        self.assertNotIn("Authorization", encoded)

    def test_an_unusable_binding_stops_assembly_instead_of_being_dropped(self):
        # M6 found what "silently drop" costs: with the connection unchecked the
        # tools vanished, the run continued as a plain LLM and answered with a
        # ticket number the model invented. A declared binding is a requirement.
        conn = MagicMock()
        with patch.object(tools, "resolve_bindings_for_version", return_value=[]):
            with self.assertRaises(ManagedConnectionError) as raised:
                tools.resolve_skill_external_operations(conn, BINDINGS)
        self.assertEqual(raised.exception.code, tools.EXTERNAL_OPERATION_UNAVAILABLE)
        self.assertIn("binding_unavailable", raised.exception.message)

    def test_a_partially_resolvable_binding_set_assembles_nothing(self):
        conn = MagicMock()
        only_read = [{
            "connection_id": "his",
            "connection_display_name": "院内 HIS",
            "operation": normalize_operation(read_operation()),
            "config_revision": 1,
        }]
        with patch.object(tools, "resolve_bindings_for_version", return_value=only_read):
            with self.assertRaises(ManagedConnectionError) as raised:
                tools.resolve_skill_external_operations(conn, BINDINGS)
        # The half that *did* resolve must not be handed to the model either.
        self.assertIn("binding_unavailable", raised.exception.message)
        self.assertIn("create_ticket", raised.exception.message)

    def test_a_version_without_bindings_is_untouched(self):
        conn = MagicMock()
        self.assertEqual(tools.resolve_skill_external_operations(conn, []), {"read": [], "write": []})
        self.assertEqual(tools.resolve_skill_external_operations(conn, None), {"read": [], "write": []})


class DispatchGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = MagicMock()

    def test_unbound_operation_is_refused_by_the_host(self):
        payload = dispatch_external_operation_tool(
            tool_name=READ_EXTERNAL_DATA_TOOL,
            args={"operation_id": "delete_everything", "inputs": {}},
            grouped=grouped_bindings(),
            run_id="run-1",
        )
        self.assertEqual(payload["error_code"], "operation_not_found")

    def test_effect_crossover_is_refused(self):
        payload = dispatch_external_operation_tool(
            tool_name=READ_EXTERNAL_DATA_TOOL,
            args={"operation_id": "create_ticket", "inputs": {}},
            grouped=grouped_bindings(),
            run_id="run-1",
        )
        self.assertEqual(payload["error_code"], "operation_not_found")

    def test_unknown_tool_name_is_refused(self):
        payload = dispatch_external_operation_tool(
            tool_name="delete_external_data",
            args={"operation_id": "get_patient", "inputs": {}},
            grouped=grouped_bindings(),
            run_id="run-1",
        )
        self.assertEqual(payload["error_code"], "operation_not_found")

    def test_bound_operation_reaches_the_shared_executor(self):
        with patch.object(tools, "execute_external_operation") as executed:
            executed.return_value.to_dict.return_value = {"status": "success"}
            dispatch_external_operation_tool(
                tool_name=WRITE_EXTERNAL_DATA_TOOL,
                args={"operation_id": "create_ticket", "inputs": {"summary": "x"}},
                grouped=grouped_bindings(),
                run_id="run-1",
                write_test_mode="sample",
            )
        kwargs = executed.call_args.kwargs
        self.assertEqual(kwargs["connection_id"], "workorder")
        self.assertEqual(kwargs["effect"], "write")
        self.assertEqual(kwargs["test_mode"], "sample")
        self.assertEqual(kwargs["invocation"].run_id, "run-1")

    def test_reads_are_always_real_and_carry_no_invocation(self):
        with patch.object(tools, "execute_external_operation") as executed:
            executed.return_value.to_dict.return_value = {"status": "success"}
            dispatch_external_operation_tool(
                tool_name=READ_EXTERNAL_DATA_TOOL,
                args={"operation_id": "get_patient", "inputs": {}},
                grouped=grouped_bindings(),
                run_id="run-1",
                write_test_mode="sample",
            )
        kwargs = executed.call_args.kwargs
        self.assertIsNone(kwargs["invocation"])
        self.assertEqual(kwargs["test_mode"], "real")


class DefaultRuntimeAuthorityTests(unittest.TestCase):
    """default mode gets external tools only from an explicit exact-version binding."""

    def _build(self, bindings):
        from app.services.general_task_service import _build_skill_runtime_tools

        conn = MagicMock()
        with patch("app.services.general_task_service.list_skill_data_tables", create=True), \
             patch("app.services.data_table_service.list_skill_data_tables", return_value=[]), \
             patch("app.services.general_task_service.fetch_all", return_value=[]), \
             patch("app.services.general_task_service.fetch_one", return_value=None), \
             patch(
                 "app.services.tool_runtime.search_skill_kb_tool._resolve_bound_doc_ids",
                 return_value=[],
             ), \
             patch.object(
                 tools, "resolve_bindings_for_version", return_value=list(_RESOLVED)
             ):
            return _build_skill_runtime_tools(
                conn, "skill-1", external_operation_bindings=bindings
            )

    def test_no_binding_means_no_external_tool(self):
        tool_list, executors, _ = self._build(None)
        names = {item["function"]["name"] for item in tool_list}
        self.assertNotIn(READ_EXTERNAL_DATA_TOOL, names)
        self.assertNotIn(WRITE_EXTERNAL_DATA_TOOL, names)
        self.assertNotIn(READ_EXTERNAL_DATA_TOOL, executors)

    def test_binding_produces_both_tools(self):
        tool_list, executors, _ = self._build(BINDINGS)
        names = {item["function"]["name"] for item in tool_list}
        self.assertIn(READ_EXTERNAL_DATA_TOOL, names)
        self.assertIn(WRITE_EXTERNAL_DATA_TOOL, names)
        self.assertIn(WRITE_EXTERNAL_DATA_TOOL, executors)


_RESOLVED = [
    {
        "connection_id": "his",
        "connection_display_name": "院内 HIS",
        "operation": normalize_operation(read_operation()),
        "config_revision": 1,
    },
    {
        "connection_id": "workorder",
        "connection_display_name": "院内工单",
        "operation": normalize_operation(write_operation()),
        "config_revision": 1,
    },
]


class ToolRuntimeAuthorityTests(unittest.TestCase):
    """tool_runtime_v1 scoped authority for the two server-owned tools."""

    def _dispatch_ctx(self, *, version_meta: dict, grouped=None, host_conn=MagicMock()):
        ctx = SandboxDispatchContext(
            session=None,
            warnings=[],
            trace_steps=[],
            emit=lambda *a, **k: None,
            strategy={},
            version_meta=version_meta,
            host_conn=host_conn,
        )
        ctx.external_operation_bindings = grouped if grouped is not None else grouped_bindings()
        return ctx

    def _specs(self):
        from app.services.tool_runtime.external_operation_tools import (
            build_external_operation_tool_specs,
        )

        return build_external_operation_tool_specs(grouped_bindings())

    def _catalog(self):
        from app.services.tool_runtime.external_operation_tools import (
            build_external_operation_tool_catalog,
        )

        return build_external_operation_tool_catalog(grouped_bindings())

    def _run_ctx(self, role: str = "member"):
        return RunToolContext.from_run(run_id="run-1", user_id="u1", role=role)

    def test_bound_tool_runtime_version_gets_both_tools(self):
        tool_set = build_runtime_tool_set(
            self._specs(),
            self._catalog(),
            run_ctx=self._run_ctx(),
            dispatch_ctx=self._dispatch_ctx(
                version_meta={"skill_id": "s1", "execution_protocol": "tool_runtime_v1"}
            ),
        )
        names = {item["function"]["name"] for item in tool_set.schemas}
        self.assertEqual(names, {READ_EXTERNAL_DATA_TOOL, WRITE_EXTERNAL_DATA_TOOL})

    def test_default_agent_substrate_is_refused(self):
        with self.assertRaises(ValueError):
            build_runtime_tool_set(
                self._specs(),
                self._catalog(),
                run_ctx=self._run_ctx(),
                dispatch_ctx=self._dispatch_ctx(
                    version_meta={
                        "skill_id": DEFAULT_AGENT_SKILL_ID,
                        "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                        "execution_protocol": "tool_runtime_v1",
                    }
                ),
            )

    def test_code_block_v1_is_refused(self):
        with self.assertRaises(ValueError):
            build_runtime_tool_set(
                self._specs(),
                self._catalog(),
                run_ctx=self._run_ctx(),
                dispatch_ctx=self._dispatch_ctx(
                    version_meta={"skill_id": "s1", "execution_protocol": "code_block_v1"}
                ),
            )

    def test_missing_binding_is_refused(self):
        with self.assertRaises(ValueError):
            build_runtime_tool_set(
                self._specs(),
                self._catalog(),
                run_ctx=self._run_ctx(),
                dispatch_ctx=self._dispatch_ctx(
                    version_meta={"skill_id": "s1", "execution_protocol": "tool_runtime_v1"},
                    grouped={"read": [], "write": []},
                ),
            )

    def test_missing_host_conn_is_refused(self):
        with self.assertRaises(ValueError):
            build_runtime_tool_set(
                self._specs(),
                self._catalog(),
                run_ctx=self._run_ctx(),
                dispatch_ctx=self._dispatch_ctx(
                    version_meta={"skill_id": "s1", "execution_protocol": "tool_runtime_v1"},
                    host_conn=None,
                ),
            )

    def test_spec_shape_is_pinned(self):
        with self.assertRaises(ValueError):
            build_runtime_tool_set(
                [
                    ToolSpec(
                        name=WRITE_EXTERNAL_DATA_TOOL,
                        realm=Realm.HOST_EXTERNAL_OPERATION,
                        access="read",  # lying about the access class
                        side_effect=False,
                        mints_evidence=False,
                    )
                ],
                self._catalog(),
                run_ctx=self._run_ctx(),
                dispatch_ctx=self._dispatch_ctx(
                    version_meta={"skill_id": "s1", "execution_protocol": "tool_runtime_v1"}
                ),
            )

    def test_viewer_never_sees_the_write_tool(self):
        tool_set = build_runtime_tool_set(
            self._specs(),
            self._catalog(),
            run_ctx=self._run_ctx(role="viewer"),
            dispatch_ctx=self._dispatch_ctx(
                version_meta={"skill_id": "s1", "execution_protocol": "tool_runtime_v1"}
            ),
        )
        names = {item["function"]["name"] for item in tool_set.schemas}
        self.assertEqual(names, {READ_EXTERNAL_DATA_TOOL})


class PackageSelfReportTests(unittest.TestCase):
    def test_package_cannot_declare_the_external_tools(self):
        for name in (READ_EXTERNAL_DATA_TOOL, WRITE_EXTERNAL_DATA_TOOL):
            with self.assertRaises(ValueError) as ctx:
                normalize_tool_runtime_tools(
                    [name], runtime_mode="deep_agent", execution_protocol="tool_runtime_v1"
                )
            self.assertIn("server_owned_tool_runtime_tool", str(ctx.exception))

    def test_stored_self_report_is_dropped_on_load(self):
        payload = {
            "schema_version": "tool_runtime_tools_v1",
            "enabled_tools": ["search_skill_kb", WRITE_EXTERNAL_DATA_TOOL],
        }
        loaded = load_tool_runtime_tools(payload)
        self.assertEqual(loaded["enabled_tools"], ["search_skill_kb"])


class CreateVersionGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = MagicMock()

    def _assert(self, **kwargs):
        defaults = {
            "execution_profile": "general_flexible",
            "runtime_mode": "default",
            "execution_protocol": "code_block_v1",
        }
        defaults.update(kwargs)
        # BINDINGS holds one read and one write on two distinct connections, so
        # each resolution reports its own effect and nothing is ambiguous.
        effects = iter([{"operation": {"effect": "read"}}, {"operation": {"effect": "write"}}])
        with patch.object(skill_service, "resolve_binding", side_effect=lambda *a, **k: next(effects)):
            skill_service._assert_external_operations_allowed(self.conn, BINDINGS, **defaults)

    def test_default_general_skill_is_allowed(self):
        self._assert()

    def test_tool_runtime_v1_deep_agent_is_allowed(self):
        self._assert(runtime_mode="deep_agent", execution_protocol="tool_runtime_v1")

    def test_clinical_method_is_refused(self):
        with self.assertRaises(ValueError):
            self._assert(execution_profile="medical_strict")

    def test_workflow_version_is_refused(self):
        with self.assertRaises(ValueError):
            self._assert(runtime_mode="workflow")

    def test_code_block_deep_agent_is_refused(self):
        with self.assertRaises(ValueError):
            self._assert(runtime_mode="deep_agent", execution_protocol="code_block_v1")

    def test_default_agent_substrate_is_refused(self):
        with self.assertRaises(ValueError):
            self._assert(skill_id=DEFAULT_AGENT_SKILL_ID)
        with self.assertRaises(ValueError):
            self._assert(runtime_adapter=DEFAULT_AGENT_RUNTIME_ADAPTER)

    def test_unresolvable_binding_is_refused(self):
        with patch.object(
            skill_service,
            "resolve_binding",
            side_effect=ManagedConnectionError("connection_not_ready", "recheck"),
        ):
            with self.assertRaises(ValueError) as ctx:
                skill_service._assert_external_operations_allowed(
                    self.conn,
                    BINDINGS,
                    execution_profile="general_flexible",
                    runtime_mode="default",
                    execution_protocol="code_block_v1",
                )
        self.assertIn("connection_not_ready", str(ctx.exception))

    def test_empty_binding_never_touches_the_owner(self):
        with patch.object(skill_service, "resolve_binding", side_effect=AssertionError("must not resolve")):
            skill_service._assert_external_operations_allowed(
                self.conn,
                [],
                execution_profile="medical_strict",
                runtime_mode="workflow",
                execution_protocol="code_block_v1",
            )


CURRENT_PROOF = {
    "external_bindings": BINDINGS,
    "external_binding_hash": "hash-1",
    "external_operation_contract_snapshots": {
        "his:get_patient": {"operation_id": "get_patient", "effect": "read"},
        "workorder:create_ticket": {"operation_id": "create_ticket", "effect": "write"},
    },
    "external_connection_config_revisions": {"his": 1, "workorder": 1},
    "external_unresolved_bindings": [],
}



ELIGIBLE_VERSION_ROW = {
    "skill_config_json": json.dumps({"external_operations": BINDINGS}),
    "runtime_mode": "default",
    "execution_protocol": "code_block_v1",
    "runtime_adapter": "general_prompt",
    "execution_profile": "general_flexible",
    "skill_id": "skill-1",
}


def stored_proof(**overrides: Any) -> dict[str, Any]:
    """The snapshot a studio_eval run writes. It carries no test modes."""

    proof = {
        "external_binding_hash": CURRENT_PROOF["external_binding_hash"],
        "external_operation_contract_snapshots": CURRENT_PROOF[
            "external_operation_contract_snapshots"
        ],
        "external_connection_config_revisions": CURRENT_PROOF[
            "external_connection_config_revisions"
        ],
    }
    proof.update(overrides)
    return proof


class PublishProofGateTests(unittest.TestCase):
    """P1-4/P1-6/P1-7: what actually makes a bound Skill publishable."""

    def setUp(self) -> None:
        self.conn = MagicMock()

    def _gate(
        self,
        runs,
        *,
        current=None,
        version_row=None,
        executed_modes=None,
    ):
        row = ELIGIBLE_VERSION_ROW if version_row is None else version_row
        modes = {"workorder:create_ticket": "real"} if executed_modes is None else executed_modes
        with patch.object(skill_service, "fetch_one", return_value=row), \
             patch.object(skill_service, "fetch_all", return_value=runs), \
             patch.object(skill_service, "build_binding_proof", return_value=current or CURRENT_PROOF), \
             patch.object(
                 skill_service,
                 "executed_external_write_modes",
                 return_value=modes if isinstance(modes, dict) else modes,
             ):
            skill_service._assert_external_operation_publish_proof(
                self.conn,
                skill_id="skill-1",
                version_id="ver-1",
                runtime_mode="default",
                owner_user_id="owner-1",
            )

    def _run_row(self, proof, *, user_id="owner-1", run_id="run-1"):
        return {
            "run_id": run_id,
            "user_id": user_id,
            "skill_version_snapshot_json": json.dumps({"external_operation_proof": proof}),
        }

    # -- the six execution outcomes ------------------------------------
    def test_real_write_success_allows_publish(self):
        self._gate(
            [self._run_row(stored_proof())],
            executed_modes={"workorder:create_ticket": "real"},
        )

    def test_sample_write_success_allows_publish(self):
        self._gate(
            [self._run_row(stored_proof())],
            executed_modes={"workorder:create_ticket": "sample"},
        )

    def test_write_never_called_blocks_publish(self):
        with self.assertRaises(ValueError) as ctx:
            self._gate([self._run_row(stored_proof())], executed_modes={})
        self.assertIn("external_operation_proof_required", str(ctx.exception))

    def test_failed_write_blocks_publish(self):
        # executed_external_write_modes only reports successes, so a failed
        # write simply never appears in the map.
        with self.assertRaises(ValueError):
            self._gate([self._run_row(stored_proof())], executed_modes={})

    def test_unknown_write_blocks_publish(self):
        with self.assertRaises(ValueError):
            self._gate([self._run_row(stored_proof())], executed_modes={})

    def test_client_supplied_test_modes_in_the_snapshot_are_ignored(self):
        """A forged snapshot cannot substitute for an executed write."""

        forged = stored_proof(external_action_test_modes={"workorder:create_ticket": "real"})
        with self.assertRaises(ValueError):
            self._gate([self._run_row(forged)], executed_modes={})

    def test_a_write_for_another_operation_does_not_count(self):
        with self.assertRaises(ValueError):
            self._gate(
                [self._run_row(stored_proof())],
                executed_modes={"workorder:close_ticket": "real"},
            )

    # -- snapshot matching ---------------------------------------------
    def test_no_run_blocks_publish(self):
        with self.assertRaises(ValueError) as ctx:
            self._gate([])
        self.assertIn("external_operation_proof_required", str(ctx.exception))

    def test_run_without_proof_blocks_publish(self):
        with self.assertRaises(ValueError):
            self._gate([{"run_id": "r", "user_id": "owner-1", "skill_version_snapshot_json": "{}"}])

    def test_binding_hash_drift_blocks_publish(self):
        with self.assertRaises(ValueError):
            self._gate([self._run_row(stored_proof(external_binding_hash="hash-old"))])

    def test_connection_revision_drift_blocks_publish(self):
        with self.assertRaises(ValueError):
            self._gate(
                [self._run_row(stored_proof(external_connection_config_revisions={"his": 1, "workorder": 2}))]
            )

    def test_contract_drift_blocks_publish(self):
        drifted = dict(CURRENT_PROOF["external_operation_contract_snapshots"])
        drifted["his:get_patient"] = {"operation_id": "get_patient", "effect": "read", "path": "/v2"}
        with self.assertRaises(ValueError):
            self._gate([self._run_row(stored_proof(external_operation_contract_snapshots=drifted))])

    def test_run_from_another_owner_is_ignored(self):
        with self.assertRaises(ValueError):
            self._gate([self._run_row(stored_proof(), user_id="someone-else")])

    def test_unresolvable_binding_blocks_publish_before_any_run_lookup(self):
        broken = {
            **CURRENT_PROOF,
            "external_unresolved_bindings": [
                {"connection_id": "his", "operation_id": "get_patient", "error_code": "connection_inactive"}
            ],
        }
        with self.assertRaises(ValueError) as ctx:
            self._gate([self._run_row(stored_proof())], current=broken)
        self.assertIn("connection_inactive", str(ctx.exception))

    def test_unbound_version_skips_the_gate(self):
        row = {**ELIGIBLE_VERSION_ROW, "skill_config_json": json.dumps({})}
        with patch.object(skill_service, "fetch_one", return_value=row), \
             patch.object(skill_service, "fetch_all", side_effect=AssertionError("must not query runs")):
            skill_service._assert_external_operation_publish_proof(
                self.conn,
                skill_id="skill-1",
                version_id="ver-1",
                runtime_mode="default",
                owner_user_id="owner-1",
            )

    def test_workflow_version_skips_the_ordinary_skill_gate(self):
        with patch.object(skill_service, "fetch_one", side_effect=AssertionError("must not read version")):
            skill_service._assert_external_operation_publish_proof(
                self.conn,
                skill_id="skill-1",
                version_id="ver-1",
                runtime_mode="workflow",
                owner_user_id="owner-1",
            )

    # -- P1-7: eligibility is re-derived, not assumed --------------------
    def test_ineligible_version_carrying_a_binding_cannot_publish(self):
        cases = [
            {"execution_profile": "medical_strict"},
            {"runtime_mode": "deep_agent", "execution_protocol": "code_block_v1"},
            {"runtime_mode": "workflow"},
            {"skill_id": DEFAULT_AGENT_SKILL_ID},
            {"runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER},
        ]
        for override in cases:
            row = {**ELIGIBLE_VERSION_ROW, **override}
            with self.assertRaises(ValueError) as ctx:
                self._gate([self._run_row(stored_proof())], version_row=row)
            self.assertIn("external_operations_runtime_not_supported", str(ctx.exception), override)

    # -- P1-6: publish recomputation takes the row locks ------------------
    def test_publish_recomputation_locks_the_connection_rows(self):
        captured: dict[str, Any] = {}

        def _build_binding_proof(conn, bindings, *, lock=False):
            captured["lock"] = lock
            return CURRENT_PROOF

        with patch.object(skill_service, "fetch_one", return_value=ELIGIBLE_VERSION_ROW), \
             patch.object(skill_service, "fetch_all", return_value=[]), \
             patch.object(skill_service, "build_binding_proof", _build_binding_proof):
            with self.assertRaises(ValueError):
                skill_service._assert_external_operation_publish_proof(
                    self.conn,
                    skill_id="skill-1",
                    version_id="ver-1",
                    runtime_mode="default",
                    owner_user_id="owner-1",
                )
        self.assertIs(captured["lock"], True)

    def test_studio_eval_success_filter_is_in_the_query(self):
        captured: dict[str, Any] = {}

        def _fetch_all(conn, sql, params=()):
            captured["sql"] = " ".join(sql.split())
            return []

        with patch.object(skill_service, "fetch_one", return_value=ELIGIBLE_VERSION_ROW), \
             patch.object(skill_service, "fetch_all", _fetch_all), \
             patch.object(skill_service, "build_binding_proof", return_value=CURRENT_PROOF):
            with self.assertRaises(ValueError):
                skill_service._assert_external_operation_publish_proof(
                    self.conn,
                    skill_id="skill-1",
                    version_id="ver-1",
                    runtime_mode="default",
                    owner_user_id="owner-1",
                )
        self.assertIn("run_purpose = 'studio_eval'", captured["sql"])
        self.assertIn("status = 'success'", captured["sql"])
        self.assertIn("skill_version_id = %s", captured["sql"])


class RuntimeEligibilityTests(unittest.TestCase):
    """P1-7: a binding written outside create_skill_version grants nothing."""

    def _resolve(self, row):
        conn = MagicMock()
        version = {
            "skill_version_id": "ver-1",
            "skill_config_json": json.dumps({"external_operations": BINDINGS}),
        }
        with patch("app.core.database.fetch_one", return_value=row):
            return tools.resolve_eligible_version_bindings(conn, version)

    def _row(self, **overrides):
        row = {
            "execution_profile": "general_flexible",
            "skill_id": "skill-1",
            "runtime_mode": "default",
            "execution_protocol": "code_block_v1",
            "runtime_adapter": "general_prompt",
        }
        row.update(overrides)
        return row

    def test_eligible_default_general_version_keeps_its_bindings(self):
        self.assertEqual(self._resolve(self._row()), BINDINGS)

    def test_eligible_tool_runtime_v1_version_keeps_its_bindings(self):
        self.assertEqual(
            self._resolve(self._row(runtime_mode="deep_agent", execution_protocol="tool_runtime_v1")),
            BINDINGS,
        )

    def test_imported_clinical_version_gets_nothing(self):
        self.assertEqual(self._resolve(self._row(execution_profile="medical_strict")), [])

    def test_imported_code_block_version_gets_nothing(self):
        self.assertEqual(
            self._resolve(self._row(runtime_mode="deep_agent", execution_protocol="code_block_v1")),
            [],
        )

    def test_workflow_version_gets_nothing(self):
        self.assertEqual(self._resolve(self._row(runtime_mode="workflow")), [])

    def test_default_agent_substrate_gets_nothing(self):
        self.assertEqual(self._resolve(self._row(skill_id=DEFAULT_AGENT_SKILL_ID)), [])
        self.assertEqual(
            self._resolve(self._row(runtime_adapter=DEFAULT_AGENT_RUNTIME_ADAPTER)), []
        )

    def test_missing_version_row_gets_nothing(self):
        self.assertEqual(self._resolve(None), [])

    def test_version_without_an_id_gets_nothing(self):
        conn = MagicMock()
        version = {"skill_config_json": json.dumps({"external_operations": BINDINGS})}
        with patch("app.core.database.fetch_one", side_effect=AssertionError("must not query")):
            self.assertEqual(tools.resolve_eligible_version_bindings(conn, version), [])

    def test_unbound_version_never_queries(self):
        conn = MagicMock()
        version = {"skill_version_id": "ver-1", "skill_config_json": json.dumps({})}
        with patch("app.core.database.fetch_one", side_effect=AssertionError("must not query")):
            self.assertEqual(tools.resolve_eligible_version_bindings(conn, version), [])


class DefaultRuntimeTraceRedactionTests(unittest.TestCase):
    """P1-2: default runtime persists field names, never business values."""

    def test_external_tool_entry_is_redacted(self):
        from app.services.general_task_service import _external_operation_trace_entry

        entry = _external_operation_trace_entry(
            WRITE_EXTERNAL_DATA_TOOL,
            {"operation_id": "create_ticket", "inputs": {"summary": "SENTINEL_REQUEST_VALUE"}},
            json.dumps(
                {
                    "status": "success",
                    "connection_id": "workorder",
                    "operation_id": "create_ticket",
                    "effect": "write",
                    "data": {"ticket_id": "SENTINEL_RESPONSE_VALUE"},
                    "error_code": None,
                    "duration_ms": 7,
                },
                ensure_ascii=False,
            ),
        )
        encoded = json.dumps(entry, ensure_ascii=False)
        self.assertNotIn("SENTINEL_REQUEST_VALUE", encoded)
        self.assertNotIn("SENTINEL_RESPONSE_VALUE", encoded)
        self.assertEqual(entry["args"]["input_field_keys"], ["summary"])
        self.assertEqual(entry["result_preview"]["response_field_keys"], ["ticket_id"])
        self.assertEqual(entry["result_preview"]["status"], "success")

    def test_other_tools_keep_the_generic_trace_shape(self):
        from app.services.general_task_service import _external_operation_trace_entry

        self.assertIsNone(
            _external_operation_trace_entry("search_skill_kb", {"query": "q"}, '{"results": []}')
        )

    def test_real_default_tool_loop_trace_never_persists_business_values(self):
        """Drive the actual _execute_default tool loop, not just the projection."""

        from app.services import general_task_service as gts

        tool_result = json.dumps(
            {
                "status": "success",
                "connection_id": "workorder",
                "operation_id": "create_ticket",
                "effect": "write",
                "data": {"ticket_id": "SENTINEL_RESPONSE_VALUE"},
                "error_code": None,
                "message": "",
                "duration_ms": 7,
            },
            ensure_ascii=False,
        )
        responses = [
            {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call-1",
                        "function": {
                            "name": WRITE_EXTERNAL_DATA_TOOL,
                            "arguments": json.dumps(
                                {
                                    "operation_id": "create_ticket",
                                    "inputs": {"summary": "SENTINEL_REQUEST_VALUE"},
                                },
                                ensure_ascii=False,
                            ),
                        },
                    }
                ],
                "parsed_tool_args": [
                    {"operation_id": "create_ticket", "inputs": {"summary": "SENTINEL_REQUEST_VALUE"}}
                ],
            },
            {"content": "done", "tool_calls": []},
        ]

        def _call_llm(*args, **kwargs):
            return responses.pop(0)

        captured: dict[str, Any] = {}

        def _finalize(output, **kwargs):
            captured["tool_trace"] = kwargs.get("tool_trace")
            return {"output": output, "warnings": []}

        with patch.object(gts, "_call_llm_with_tools", _call_llm), \
             patch.object(gts, "_finalize_default_result", _finalize):
            gts._execute_default(
                {"skill_version_id": "ver-1", "logic_notes": "x"},
                "写一个工单",
                tools=[{"type": "function", "function": {"name": WRITE_EXTERNAL_DATA_TOOL}}],
                tool_executors={WRITE_EXTERNAL_DATA_TOOL: lambda args, _run_id=None: tool_result},
                run_id="run-1",
            )
        encoded = json.dumps(captured["tool_trace"], ensure_ascii=False)
        self.assertNotIn("SENTINEL_REQUEST_VALUE", encoded)
        self.assertNotIn("SENTINEL_RESPONSE_VALUE", encoded)
        self.assertIn("summary", encoded)
        self.assertIn("ticket_id", encoded)


if __name__ == "__main__":
    unittest.main()


class AmbiguousOperationIdTests(unittest.TestCase):
    """P1-A: one operation_id must mean one system inside one tool."""

    def test_same_id_under_one_effect_across_connections_is_ambiguous(self):
        self.assertEqual(
            tools.find_ambiguous_operation_ids(
                [
                    ("write", "create_ticket", "system_a"),
                    ("write", "create_ticket", "system_b"),
                ]
            ),
            ["write:create_ticket"],
        )

    def test_same_id_under_different_effects_is_fine(self):
        self.assertEqual(
            tools.find_ambiguous_operation_ids(
                [
                    ("read", "sync_record", "system_a"),
                    ("write", "sync_record", "system_b"),
                ]
            ),
            [],
        )

    def test_same_id_same_connection_is_fine(self):
        self.assertEqual(
            tools.find_ambiguous_operation_ids(
                [
                    ("write", "create_ticket", "system_a"),
                    ("write", "create_ticket", "system_a"),
                ]
            ),
            [],
        )

    def _resolved(self, effect, operation_id, connection_id):
        builder = read_operation if effect == "read" else write_operation
        return {
            "connection_id": connection_id,
            "connection_display_name": connection_id,
            "operation": normalize_operation(builder(operation_id=operation_id)),
            "config_revision": 1,
        }

    def test_a_colliding_effect_stops_assembly_and_keeps_no_other_tool(self):
        conn = MagicMock()
        resolved = [
            self._resolved("write", "create_ticket", "system_a"),
            self._resolved("write", "create_ticket", "system_b"),
            self._resolved("read", "get_patient", "his"),
        ]
        with patch.object(tools, "resolve_bindings_for_version", return_value=resolved):
            with self.assertRaises(ManagedConnectionError) as raised:
                tools.resolve_skill_external_operations(
                    conn, [{"connection_id": "system_a", "operation_id": "create_ticket"}]
                )
        self.assertEqual(raised.exception.code, tools.EXTERNAL_OPERATION_UNAVAILABLE)
        self.assertIn("effect_ambiguous", raised.exception.message)
        # The unrelated read must not survive either: assembly is all or nothing.
        self.assertNotIn("read_external_data", raised.exception.message)

    def test_runtime_assembly_keeps_same_id_under_different_effects(self):
        conn = MagicMock()
        resolved = [
            self._resolved("read", "sync_record", "system_a"),
            self._resolved("write", "sync_record", "system_b"),
        ]
        with patch.object(tools, "resolve_bindings_for_version", return_value=resolved):
            grouped = tools.resolve_skill_external_operations(
                conn, [{"connection_id": "system_a", "operation_id": "sync_record"}]
            )
        self.assertEqual(len(grouped["read"]), 1)
        self.assertEqual(len(grouped["write"]), 1)

    def test_create_gate_rejects_ambiguous_binding(self):
        conn = MagicMock()
        bindings = [
            {"connection_id": "system_a", "operation_id": "create_ticket"},
            {"connection_id": "system_b", "operation_id": "create_ticket"},
        ]
        with patch.object(
            skill_service,
            "resolve_binding",
            return_value={"operation": {"effect": "write"}},
        ):
            with self.assertRaises(ValueError) as ctx:
                skill_service._assert_external_operations_allowed(
                    conn,
                    bindings,
                    execution_profile="general_flexible",
                    runtime_mode="default",
                    execution_protocol="code_block_v1",
                )
        self.assertIn(tools.AMBIGUOUS_OPERATION_ID_CODE, str(ctx.exception))

    def test_create_gate_accepts_same_id_under_different_effects(self):
        conn = MagicMock()
        bindings = [
            {"connection_id": "system_a", "operation_id": "sync_record"},
            {"connection_id": "system_b", "operation_id": "sync_record"},
        ]
        effects = iter([{"operation": {"effect": "read"}}, {"operation": {"effect": "write"}}])
        with patch.object(skill_service, "resolve_binding", side_effect=lambda *a, **k: next(effects)):
            skill_service._assert_external_operations_allowed(
                conn,
                bindings,
                execution_profile="general_flexible",
                runtime_mode="default",
                execution_protocol="code_block_v1",
            )

    def test_publish_gate_rejects_ambiguous_binding(self):
        conn = MagicMock()
        bindings = [
            {"connection_id": "system_a", "operation_id": "create_ticket"},
            {"connection_id": "system_b", "operation_id": "create_ticket"},
        ]
        row = {**ELIGIBLE_VERSION_ROW, "skill_config_json": json.dumps({"external_operations": bindings})}
        current = {
            "external_binding_hash": "hash-1",
            "external_operation_contract_snapshots": {
                "system_a:create_ticket": {"operation_id": "create_ticket", "effect": "write"},
                "system_b:create_ticket": {"operation_id": "create_ticket", "effect": "write"},
            },
            "external_connection_config_revisions": {"system_a": 1, "system_b": 1},
            "external_unresolved_bindings": [],
        }
        with patch.object(skill_service, "fetch_one", return_value=row), \
             patch.object(skill_service, "fetch_all", side_effect=AssertionError("must not query runs")), \
             patch.object(skill_service, "build_binding_proof", return_value=current):
            with self.assertRaises(ValueError) as ctx:
                skill_service._assert_external_operation_publish_proof(
                    conn,
                    skill_id="skill-1",
                    version_id="ver-1",
                    runtime_mode="default",
                    owner_user_id="owner-1",
                )
        self.assertIn(tools.AMBIGUOUS_OPERATION_ID_CODE, str(ctx.exception))


class LegacyOwnerProofTests(unittest.TestCase):
    """P1-C: an unknown effective owner must not accept anyone's studio_eval run."""

    def _gate(self, owner_user_id, runs):
        conn = MagicMock()
        with patch.object(skill_service, "fetch_one", return_value=ELIGIBLE_VERSION_ROW), \
             patch.object(skill_service, "fetch_all", return_value=runs), \
             patch.object(skill_service, "build_binding_proof", return_value=CURRENT_PROOF), \
             patch.object(
                 skill_service,
                 "executed_external_write_modes",
                 return_value={"workorder:create_ticket": "real"},
             ):
            skill_service._assert_external_operation_publish_proof(
                conn,
                skill_id="skill-1",
                version_id="ver-1",
                runtime_mode="default",
                owner_user_id=owner_user_id,
            )

    def _run_row(self, user_id):
        proof = {
            "external_binding_hash": CURRENT_PROOF["external_binding_hash"],
            "external_operation_contract_snapshots": CURRENT_PROOF[
                "external_operation_contract_snapshots"
            ],
            "external_connection_config_revisions": CURRENT_PROOF[
                "external_connection_config_revisions"
            ],
        }
        return {
            "run_id": "run-1",
            "user_id": user_id,
            "skill_version_snapshot_json": json.dumps({"external_operation_proof": proof}),
        }

    def test_empty_owner_fails_closed_instead_of_accepting_anyone(self):
        for owner in ("", "   ", None):
            with self.assertRaises(ValueError) as ctx:
                self._gate(owner, [self._run_row("some-other-user")])
            self.assertIn("external_operation_proof_owner_unknown", str(ctx.exception))

    def test_known_owner_still_matches_its_own_run(self):
        self._gate("owner-1", [self._run_row("owner-1")])

    def test_publish_passes_the_effective_owner(self):
        """publish_version falls back to updated_by exactly like the auth path."""

        import inspect

        source = inspect.getsource(skill_service.publish_version)
        self.assertIn('(skill_row or {}).get("owner_user_id") or (skill_row or {}).get("updated_by")', source)


class UntrustedPackageBindingTests(unittest.TestCase):
    """P1-B: a package cannot grant itself external operations."""

    def test_strip_removes_only_the_binding(self):
        stripped = tools.strip_untrusted_external_operations(
            {
                "external_operations": BINDINGS,
                "launch_contract": {"runner_scope": "general"},
                "pipeline": ["a"],
            }
        )
        self.assertNotIn("external_operations", stripped)
        self.assertEqual(stripped["launch_contract"], {"runner_scope": "general"})
        self.assertEqual(stripped["pipeline"], ["a"])

    def test_strip_never_mutates_the_input(self):
        payload = {"external_operations": BINDINGS}
        tools.strip_untrusted_external_operations(payload)
        self.assertIn("external_operations", payload)

    def test_strip_tolerates_non_dict_payloads(self):
        self.assertEqual(tools.strip_untrusted_external_operations(None), {})
        self.assertEqual(tools.strip_untrusted_external_operations("nope"), {})

    def test_asset_import_strips_the_package_binding(self):
        """The general/default asset import path must land with no binding."""

        import inspect

        from app.services import skill_asset_import_service

        source = inspect.getsource(skill_asset_import_service)
        self.assertIn("strip_untrusted_external_operations(", source)
        self.assertNotIn(
            '"skill_config": _load_bundle_json(method_files, "source/skill_config.json", {})',
            source,
        )

    def test_local_package_materialization_strips_the_package_binding(self):
        """Functional: drive the direct-SQL path and inspect what it writes."""

        from app.services import local_skill_package_service as lps

        bundle_files = {"source/skill_config.json": b"unused"}
        loaded = {
            "source/skill_config.json": {
                "external_operations": BINDINGS,
                "launch_contract": {"runner_scope": "general"},
            }
        }
        captured: dict[str, Any] = {}

        def _execute(conn, sql, params=()):
            captured["sql"] = " ".join(sql.split())
            captured["params"] = params

        with patch.object(lps, "_is_portable_method_manifest", return_value=True), \
             patch.object(lps, "validate_portable_package_files", return_value=[]), \
             patch.object(lps, "_blocking_portable_issues", return_value=[]), \
             patch.object(
                 lps,
                 "_load_bundle_json",
                 lambda files, path, default: loaded.get(path, default),
             ), \
             patch.object(lps, "execute", _execute):
            lps._apply_portable_method_payload_to_version(
                MagicMock(),
                version_id="ver-1",
                bundle_files=bundle_files,
                manifest={"method": {}, "source_version": {}},
            )

        columns = [
            fragment.split("=")[0].strip()
            for fragment in captured["sql"].split("SET ", 1)[1].split("WHERE", 1)[0].split(",")
        ]
        written = json.loads(captured["params"][columns.index("skill_config_json")])
        self.assertNotIn("external_operations", written)
        self.assertEqual(written["launch_contract"], {"runner_scope": "general"})

    def test_export_never_ships_a_binding(self):
        import inspect

        from app.services import portable_method_package_export_service

        source = inspect.getsource(portable_method_package_export_service)
        self.assertIn("strip_untrusted_external_operations(", source)

    def test_stripped_import_yields_no_runtime_tools_for_either_runtime(self):
        conn = MagicMock()
        for runtime in ({"runtime_mode": "default"},
                        {"runtime_mode": "deep_agent", "execution_protocol": "tool_runtime_v1"}):
            imported_config = tools.strip_untrusted_external_operations(
                {"external_operations": BINDINGS}
            )
            version = {
                "skill_version_id": "ver-imported",
                "skill_config_json": json.dumps(imported_config),
            }
            row = {
                "execution_profile": "general_flexible",
                "skill_id": "skill-imported",
                "execution_protocol": "code_block_v1",
                "runtime_adapter": "general_prompt",
                **runtime,
            }
            with patch("app.core.database.fetch_one", return_value=row):
                self.assertEqual(tools.resolve_eligible_version_bindings(conn, version), [], runtime)

    def test_explicit_create_version_after_import_still_binds(self):
        """Stripping the package must not break the normal in-platform flow."""

        conn = MagicMock()
        version = {
            "skill_version_id": "ver-explicit",
            "skill_config_json": json.dumps({"external_operations": BINDINGS}),
        }
        row = {
            "execution_profile": "general_flexible",
            "skill_id": "skill-imported",
            "runtime_mode": "default",
            "execution_protocol": "code_block_v1",
            "runtime_adapter": "general_prompt",
        }
        with patch("app.core.database.fetch_one", return_value=row):
            self.assertEqual(tools.resolve_eligible_version_bindings(conn, version), BINDINGS)


class ExternalWriteReadinessProjectionTests(unittest.TestCase):
    """P1-38: the editor reads the same verdict the publish gate raises from.

    The whole point of this projection is that it cannot drift from the gate: a
    screen that said 「可以发布」 while the gate refused, or that kept saying
    「已测试」 after a connection edit, would be worse than no screen at all. So
    these tests drive the *shared* resolver and assert both halves of every
    outcome — what the gate does and what the editor is told.
    """

    def setUp(self) -> None:
        self.conn = MagicMock()

    def _resolve(self, runs, *, current=None, version_row=None, executed_modes=None):
        row = ELIGIBLE_VERSION_ROW if version_row is None else version_row
        modes = {"workorder:create_ticket": "real"} if executed_modes is None else executed_modes
        with patch.object(skill_service, "fetch_one", return_value=row), \
             patch.object(skill_service, "fetch_all", return_value=runs), \
             patch.object(skill_service, "build_binding_proof", return_value=current or CURRENT_PROOF), \
             patch.object(skill_service, "executed_external_write_modes", return_value=modes), \
             patch.object(
                 skill_service,
                 "_external_write_operation_names",
                 return_value=[{
                     "connection_id": "workorder",
                     "operation_id": "create_ticket",
                     "system_name": "院内工单系统",
                     "operation_name": "创建工单",
                 }],
             ):
            return skill_service.external_operation_publish_readiness(
                self.conn, skill_id="skill-1", version_id="ver-1", owner_user_id="owner-1",
            )

    def _run_row(self, proof, *, user_id="owner-1", run_id="run-1"):
        return {
            "run_id": run_id,
            "user_id": user_id,
            "skill_version_snapshot_json": json.dumps({"external_operation_proof": proof}),
        }

    # -- API → run snapshot → verdict ----------------------------------
    def test_a_real_write_run_reads_back_as_a_real_proof(self):
        verdict = self._resolve(
            [self._run_row(stored_proof())],
            executed_modes={"workorder:create_ticket": "real"},
        )
        self.assertTrue(verdict["applicable"])
        self.assertTrue(verdict["ready"])
        self.assertIsNone(verdict["reason_code"])
        self.assertEqual(verdict["test_mode"], "real")
        self.assertEqual(verdict["tested_write_modes"], {"workorder:create_ticket": "real"})

    def test_a_sample_run_is_publishable_but_never_reported_as_a_real_write(self):
        verdict = self._resolve(
            [self._run_row(stored_proof())],
            executed_modes={"workorder:create_ticket": "sample"},
        )
        self.assertTrue(verdict["ready"])
        self.assertEqual(verdict["test_mode"], "sample")

    def test_one_sampled_write_makes_the_whole_proof_a_sample(self):
        # A mixed run must not be advertised as 「已真实写入」: the one write that
        # was only sampled is exactly the one a reader would assume was sent.
        binding_two = {"connection_id": "workorder", "operation_id": "close_ticket"}
        current = {
            **CURRENT_PROOF,
            "external_bindings": [*CURRENT_PROOF["external_bindings"], binding_two],
            "external_operation_contract_snapshots": {
                **CURRENT_PROOF["external_operation_contract_snapshots"],
                "workorder:close_ticket": {"operation_id": "close_ticket", "effect": "write"},
            },
        }
        version_row = {
            **ELIGIBLE_VERSION_ROW,
            "skill_config_json": json.dumps({
                "external_operations": [*BINDINGS, binding_two],
            }),
        }
        verdict = self._resolve(
            [self._run_row(stored_proof(
                external_operation_contract_snapshots=current["external_operation_contract_snapshots"],
            ))],
            current=current,
            version_row=version_row,
            executed_modes={
                "workorder:create_ticket": "real",
                "workorder:close_ticket": "sample",
            },
        )
        self.assertTrue(verdict["ready"])
        self.assertEqual(verdict["test_mode"], "sample")

    def test_an_untested_version_names_the_recovery_not_a_test_mode(self):
        verdict = self._resolve([])
        self.assertFalse(verdict["ready"])
        self.assertEqual(verdict["reason_code"], "external_operation_proof_required")
        self.assertIsNone(verdict["test_mode"])
        # Still named, so the user knows which operations have to be exercised.
        self.assertEqual(
            [item["operation_name"] for item in verdict["write_operations"]], ["创建工单"],
        )

    def test_a_connection_edit_invalidates_an_older_proof(self):
        stale = stored_proof(external_connection_config_revisions={"his": 1, "workorder": 1})
        current = {**CURRENT_PROOF, "external_connection_config_revisions": {"his": 1, "workorder": 2}}
        verdict = self._resolve([self._run_row(stale)], current=current)
        self.assertFalse(verdict["ready"])
        self.assertEqual(verdict["reason_code"], "external_operation_proof_required")

    def test_an_unresolvable_binding_reports_the_connection_owner_s_own_code(self):
        current = {
            **CURRENT_PROOF,
            "external_unresolved_bindings": [
                {"connection_id": "workorder", "operation_id": "create_ticket",
                 "error_code": "connection_inactive"},
            ],
        }
        verdict = self._resolve([self._run_row(stored_proof())], current=current)
        self.assertFalse(verdict["ready"])
        self.assertEqual(verdict["reason_code"], "connection_inactive")

    def test_a_version_with_no_binding_is_not_commented_on(self):
        verdict = self._resolve(
            [],
            version_row={**ELIGIBLE_VERSION_ROW, "skill_config_json": json.dumps({})},
        )
        self.assertFalse(verdict["applicable"])
        self.assertTrue(verdict["ready"])
        self.assertEqual(verdict["write_operations"], [])

    def test_the_projection_never_takes_publish_locks(self):
        # A screen refresh must not lock the connection rows the operation
        # editor writes to.
        with patch.object(skill_service, "fetch_one", return_value=ELIGIBLE_VERSION_ROW), \
             patch.object(skill_service, "fetch_all", return_value=[]), \
             patch.object(skill_service, "_external_write_operation_names", return_value=[]), \
             patch.object(skill_service, "build_binding_proof", return_value=CURRENT_PROOF) as proof:
            skill_service.external_operation_publish_readiness(
                self.conn, skill_id="skill-1", version_id="ver-1", owner_user_id="owner-1",
            )
        self.assertIs(proof.call_args.kwargs["lock"], False)

        with patch.object(skill_service, "fetch_one", return_value=ELIGIBLE_VERSION_ROW), \
             patch.object(skill_service, "fetch_all", return_value=[]), \
             patch.object(skill_service, "_external_write_operation_names", return_value=[]), \
             patch.object(skill_service, "build_binding_proof", return_value=CURRENT_PROOF) as proof:
            with self.assertRaises(ValueError):
                skill_service._assert_external_operation_publish_proof(
                    self.conn, skill_id="skill-1", version_id="ver-1",
                    runtime_mode="default", owner_user_id="owner-1",
                )
        self.assertIs(proof.call_args.kwargs["lock"], True)

    def test_the_editor_never_receives_the_gate_s_raw_message(self):
        verdict = self._resolve([])
        self.assertNotIn("blocking_message", verdict)

    def test_the_projection_and_the_gate_agree_on_every_outcome(self):
        """One resolver, so a refusal and a 「不能发布」 can never disagree."""

        cases = [
            ([], None, None),  # never tested
            ([self._run_row(stored_proof())], None, {"workorder:create_ticket": "real"}),
        ]
        for runs, current, modes in cases:
            verdict = self._resolve(runs, current=current, executed_modes=modes or {})
            raised = None
            with patch.object(skill_service, "fetch_one", return_value=ELIGIBLE_VERSION_ROW), \
                 patch.object(skill_service, "fetch_all", return_value=runs), \
                 patch.object(skill_service, "build_binding_proof", return_value=CURRENT_PROOF), \
                 patch.object(
                     skill_service, "executed_external_write_modes", return_value=modes or {},
                 ), \
                 patch.object(skill_service, "_external_write_operation_names", return_value=[]):
                try:
                    skill_service._assert_external_operation_publish_proof(
                        self.conn, skill_id="skill-1", version_id="ver-1",
                        runtime_mode="default", owner_user_id="owner-1",
                    )
                except ValueError as exc:
                    raised = str(exc)
            self.assertEqual(verdict["ready"], raised is None)
            if raised is not None:
                self.assertIn(str(verdict["reason_code"]), raised)


class ExternalWriteReadinessRouteTests(unittest.TestCase):
    """The read-only endpoint the editor calls before 发布."""

    def setUp(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.api.deps import get_current_user, get_db
        from app.api.v1.skill_test import router
        from app.schemas.auth import CurrentUser

        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/v1")
        self.app.dependency_overrides[get_db] = lambda: MagicMock()
        self.app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="owner-1", role="member", display_name="owner", auth_method="test",
        )
        self.client = TestClient(self.app)

    def tearDown(self):
        self.app.dependency_overrides.clear()

    def _get(self, *, rows, readiness=None, feature=True):
        from app.api.v1 import skill_test

        with patch.object(skill_test, "get_settings") as settings, \
             patch.object(skill_test, "fetch_one", side_effect=list(rows)), \
             patch(
                 "app.services.skill_service.external_operation_publish_readiness",
                 return_value=readiness or {"applicable": True, "ready": True},
             ):
            settings.return_value.feature_skill_studio = feature
            return self.client.get(
                "/api/v1/skill-editor/skill-1/versions/ver-1/external-write-readiness"
            )

    def test_the_owner_reads_the_host_verdict(self):
        response = self._get(
            rows=[
                {"skill_id": "skill-1", "owner_user_id": "owner-1", "updated_by": "owner-1"},
                {"skill_version_id": "ver-1"},
            ],
            readiness={
                "applicable": True, "ready": True, "reason_code": None,
                "write_operations": [], "tested_write_modes": {}, "test_mode": "sample",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["test_mode"], "sample")

    def test_a_non_owner_cannot_learn_the_skill_exists(self):
        self.app.dependency_overrides[
            __import__("app.api.deps", fromlist=["get_current_user"]).get_current_user
        ] = lambda: __import__(
            "app.schemas.auth", fromlist=["CurrentUser"]
        ).CurrentUser(
            user_id="someone-else", role="member", display_name="x", auth_method="test",
        )
        response = self._get(
            rows=[
                {"skill_id": "skill-1", "owner_user_id": "owner-1", "updated_by": "owner-1"},
                {"skill_version_id": "ver-1"},
            ],
        )
        self.assertEqual(response.status_code, 404)

    def test_a_missing_version_is_not_reported_as_ready(self):
        response = self._get(
            rows=[
                {"skill_id": "skill-1", "owner_user_id": "owner-1", "updated_by": "owner-1"},
                None,
            ],
        )
        self.assertEqual(response.status_code, 404)

    def test_the_endpoint_follows_the_same_feature_guard_as_preview(self):
        response = self._get(rows=[], feature=False)
        self.assertEqual(response.status_code, 404)


class TestToolRuntimeStatusContractAdapter(unittest.TestCase):
    """Tool Runtime asks ``ok``; the shared executor answers ``status``.

    M6 found this on a real production Run: the fixture was read once and
    written once, the external system returned a real ticket number, and the
    run still recorded both calls as ``tool_call_failed`` with ``payload.ok``
    absent — next to a display summary that read ``success``. Tool Runtime
    decides ``tool_call_finished`` vs ``tool_call_failed`` from ``ok``, and a
    missing key is false, so every managed external operation was audited as a
    failure. The translation belongs in this adapter and nowhere else: the
    shared executor's contract is what the default runtime reads.
    """

    def _run_tool(self, tool_name: str, payload: dict[str, Any]):
        from unittest.mock import MagicMock, patch

        from app.services.tool_runtime.external_operation_tools import (
            build_external_operation_tool_catalog,
        )

        catalog = build_external_operation_tool_catalog(grouped_bindings())
        builder = catalog[tool_name]
        run_ctx = MagicMock(run_id="run-adapter-1")
        dispatch_ctx = MagicMock(external_write_test_mode="real")
        with patch(
            "app.services.tool_runtime.external_operation_tools.dispatch_external_operation_tool",
            return_value=payload,
        ):
            executor = builder.build_executor(run_ctx, dispatch_ctx)
            return builder, executor({"operation_id": payload.get("operation_id", "")})

    @staticmethod
    def _event(payload: dict[str, Any]) -> str:
        """The decision Tool Runtime makes from the payload, stated once."""
        return "tool_call_finished" if payload.get("ok") else "tool_call_failed"

    def test_a_successful_external_call_is_a_finished_tool_call(self) -> None:
        _builder, result = self._run_tool("read_external_data", {
            "status": "success", "connection_id": "conn_a", "operation_id": "read_patient",
            "effect": "read", "error_code": None, "duration_ms": 120,
            "data": {"display_name": "样例患者甲"},
        })
        self.assertIs(result.payload["ok"], True)
        self.assertEqual(self._event(result.payload), "tool_call_finished")
        # The shared contract is preserved, not replaced.
        self.assertEqual(result.payload["status"], "success")

    def test_a_failed_call_and_an_unknown_write_are_never_marked_ok(self) -> None:
        for status, error_code in (
            ("failed", "remote_rejected"),
            ("needs_manual_confirmation", "write_result_unknown"),
        ):
            with self.subTest(status=status):
                _builder, result = self._run_tool("write_external_data", {
                    "status": status, "connection_id": "conn_a", "operation_id": "create_ticket",
                    "effect": "write", "error_code": error_code, "duration_ms": 30021, "data": {},
                })
                self.assertIs(result.payload["ok"], False)
                self.assertEqual(self._event(result.payload), "tool_call_failed")
                self.assertEqual(result.payload["error_code"], error_code)

    def test_an_explicit_ok_from_the_shared_layer_is_left_alone(self) -> None:
        _builder, result = self._run_tool("read_external_data", {
            "ok": False, "status": "success", "operation_id": "read_patient",
        })
        self.assertIs(result.payload["ok"], False, "the adapter never overrides an answer it was given")

    def test_the_redaction_projection_still_carries_no_business_value(self) -> None:
        builder, result = self._run_tool("write_external_data", {
            "status": "success", "connection_id": "conn_a", "operation_id": "create_ticket",
            "effect": "write", "error_code": None, "duration_ms": 200,
            "data": {"ticket_no": "TCK-SENTINEL-0001"},
        })
        projected = builder.redact_result(result.payload)
        blob = json.dumps(projected, ensure_ascii=False)
        self.assertNotIn("TCK-SENTINEL-0001", blob)
        self.assertEqual(projected["response_field_keys"], ["ticket_no"])
        self.assertEqual(projected["status"], "success")
        display = builder.display_projection({"operation_id": "create_ticket"}, result.payload)
        self.assertNotIn("TCK-SENTINEL-0001", json.dumps(display, ensure_ascii=False))

    def test_the_runtime_really_decides_on_this_key(self) -> None:
        # Guards the wiring the two cases above assume: if Tool Runtime ever
        # stops reading `ok`, the translation here becomes dead code and the
        # audit silently regresses to the bug this class exists for.
        from pathlib import Path

        source = (Path(__file__).resolve().parents[3] / "backend/app/services/deep_agent_tool_runtime_service.py").read_text(encoding="utf-8")
        self.assertIn('"tool_call_finished" if tool_payload.get("ok") else "tool_call_failed"', source)


class TestBothRuntimesShareTheAllOrNothingContract(unittest.TestCase):
    """A declared managed binding is a requirement for both runtimes.

    M6 proved the cost of the old "drop it quietly" rule on a real production
    Run: with the connection unchecked the tools were never assembled, the run
    still finished ``success`` and the model answered with a ticket number it
    had made up. `default` and `tool_runtime_v1` must therefore refuse *before*
    the model call, through the one shared assembly owner — not through two
    copies of a readiness rule.
    """

    BINDINGS = [
        {"connection_id": "his", "operation_id": "get_patient"},
        {"connection_id": "workorder", "operation_id": "create_ticket"},
    ]

    def test_default_runtime_refuses_when_one_binding_is_unavailable(self) -> None:
        conn = MagicMock()
        only_read = [{
            "connection_id": "his", "connection_display_name": "院内 HIS",
            "operation": normalize_operation(read_operation()), "config_revision": 1,
        }]
        with patch.object(tools, "resolve_bindings_for_version", return_value=only_read):
            with self.assertRaises(ManagedConnectionError) as raised:
                tools.build_default_mode_external_tools(conn, self.BINDINGS)
        self.assertEqual(raised.exception.code, tools.EXTERNAL_OPERATION_UNAVAILABLE)
        self.assertIn("binding_unavailable", raised.exception.message)

    def test_tool_runtime_refuses_through_the_same_owner(self) -> None:
        from app.services.tool_runtime.external_operation_tools import (
            build_external_operation_tool_catalog,
            build_external_operation_tool_specs,
        )

        conn = MagicMock()
        with patch.object(tools, "resolve_bindings_for_version", return_value=[]):
            with self.assertRaises(ManagedConnectionError) as raised:
                grouped = tools.resolve_skill_external_operations(conn, self.BINDINGS)
                # Never reached; if the owner ever returns instead of raising,
                # these are the two calls that would hand a partial set to the
                # model, so they stay in the test as the thing being prevented.
                build_external_operation_tool_specs(grouped)
                build_external_operation_tool_catalog(grouped)
        self.assertEqual(raised.exception.code, tools.EXTERNAL_OPERATION_UNAVAILABLE)

    def test_the_tool_runtime_assembly_does_not_swallow_it_into_a_warning(self) -> None:
        # The assembly site used to catch "no tools" and append
        # `tool_runtime_external_operations_unavailable`, then call the model.
        from pathlib import Path

        source = (Path(__file__).resolve().parents[3] / "backend/app/services/deep_agent_tool_runtime_service.py").read_text(encoding="utf-8")
        self.assertNotIn("tool_runtime_external_operations_unavailable", source)
        self.assertIn("grouped = resolve_skill_external_operations(dispatch_ctx.host_conn, external_bindings)", source)

    def test_all_ready_still_assembles_both_tools_in_both_runtimes(self) -> None:
        from app.services.tool_runtime.external_operation_tools import (
            build_external_operation_tool_specs,
        )

        conn = MagicMock()
        with patch.object(tools, "resolve_bindings_for_version", return_value=[
            {"connection_id": "his", "connection_display_name": "院内 HIS",
             "operation": normalize_operation(read_operation()), "config_revision": 1},
            {"connection_id": "workorder", "connection_display_name": "院内工单",
             "operation": normalize_operation(write_operation()), "config_revision": 1},
        ]):
            grouped = tools.resolve_skill_external_operations(conn, self.BINDINGS)
            schemas, executors = tools.build_default_mode_external_tools(conn, self.BINDINGS)
        self.assertEqual(len(grouped["read"]), 1)
        self.assertEqual(len(grouped["write"]), 1)
        self.assertEqual(
            {item["function"]["name"] for item in schemas},
            {READ_EXTERNAL_DATA_TOOL, WRITE_EXTERNAL_DATA_TOOL},
        )
        self.assertEqual(set(executors), {READ_EXTERNAL_DATA_TOOL, WRITE_EXTERNAL_DATA_TOOL})
        self.assertEqual(
            {spec.name for spec in build_external_operation_tool_specs(grouped)},
            {READ_EXTERNAL_DATA_TOOL, WRITE_EXTERNAL_DATA_TOOL},
        )

    def test_an_unbound_version_is_not_affected_in_either_runtime(self) -> None:
        conn = MagicMock()
        self.assertEqual(tools.resolve_skill_external_operations(conn, []), {"read": [], "write": []})
        schemas, executors = tools.build_default_mode_external_tools(conn, [])
        self.assertEqual(schemas, [])
        self.assertEqual(executors, {})
