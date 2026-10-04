"""FEATURE_GENERAL_WORKFLOW_V2 default, projection and fail-closed dispatch.

The released backend capability defaults ON and appears in the audited
``/features`` projection.  An explicit OFF still gates every V2 entry, and
neither a V2 definition nor an unknown format may ever be handed to a V1
executor.
"""

from __future__ import annotations

import json
import os
import unittest
from unittest.mock import MagicMock, patch

_SVC = "app.services.general_task_service"
_V2 = "app.services.general_workflow_v2_service"


def _settings(env: dict):
    clean = {key: value for key, value in os.environ.items() if key != "FEATURE_GENERAL_WORKFLOW_V2"}
    clean.update(env)
    with patch("app.core.config._load_env_file"), patch.dict(os.environ, clean, clear=True):
        from app.core.config import get_settings

        get_settings.cache_clear()
        try:
            return get_settings()
        finally:
            get_settings.cache_clear()


def _v2_version() -> dict:
    definition = {
        "format": "general_workflow_v2",
        "schema_version": 1,
        "nodes": [],
        "edges": [],
        "frozen_dependencies": None,
    }
    return {
        "skill_version_id": "sv-1",
        "skill_id": "sk-1",
        "runtime_mode": "workflow",
        "logic_notes": "",
        "output_schema_json": None,
        "clinical_intent": None,
        "skill_md_path": None,
        "compiled_dsl_json": json.dumps(definition, ensure_ascii=False),
    }


class TestFlagDefault(unittest.TestCase):
    def test_released_workflow_defaults_on(self) -> None:
        self.assertTrue(_settings({}).feature_general_workflow_v2)

    def test_env_on(self) -> None:
        self.assertTrue(_settings({"FEATURE_GENERAL_WORKFLOW_V2": "true"}).feature_general_workflow_v2)

    def test_env_off_explicit(self) -> None:
        self.assertFalse(_settings({"FEATURE_GENERAL_WORKFLOW_V2": "false"}).feature_general_workflow_v2)


class TestFeatureProjection(unittest.TestCase):
    def test_flag_is_part_of_the_audited_projection(self) -> None:
        from app.api.v1.features import AUDITED_FEATURE_FLAG_KEYS, _assert_audited_feature_payload

        self.assertIn("general_workflow_v2", AUDITED_FEATURE_FLAG_KEYS)
        payload = {key: False for key in AUDITED_FEATURE_FLAG_KEYS}
        payload["studio_max_files"] = 8
        _assert_audited_feature_payload(payload)


class TestCatalogEndpointGate(unittest.TestCase):
    def test_catalog_is_absent_while_the_flag_is_off(self) -> None:
        from fastapi import HTTPException

        from app.api.v1.general_authoring import get_workflow_v2_catalog_endpoint

        with patch("app.api.v1.general_authoring.workflow_v2_enabled", return_value=False):
            with self.assertRaises(HTTPException) as error:
                get_workflow_v2_catalog_endpoint(_current_user=MagicMock())
        self.assertEqual(error.exception.status_code, 404)
        self.assertEqual(error.exception.detail, "workflow_v2_disabled")

    def test_catalog_is_served_while_the_flag_is_on(self) -> None:
        from app.api.v1.general_authoring import get_workflow_v2_catalog_endpoint

        with patch("app.api.v1.general_authoring.workflow_v2_enabled", return_value=True):
            # Plan 4: this endpoint now receives an injected DB and live actor.
            from app.schemas.auth import CurrentUser
            actor = CurrentUser('catalog-test', 'member', 'Catalog Test', 'jwt')
            with patch('app.services.runtime_capability_catalog_service.fetch_one', return_value={
                    'role': 'member', 'access_profile': 'standard', 'is_active': True}), \
                 patch('app.services.runtime_capability_catalog_sources.read_resource_definitions', return_value=[]):
                payload = get_workflow_v2_catalog_endpoint(conn=MagicMock(), _current_user=actor)
        catalog = payload["data"] if "data" in payload else payload
        from app.services.general_workflow_v2_registry import NODE_SPECS
        self.assertEqual(len(catalog['nodes']), len(NODE_SPECS))
        self.assertEqual({node['type'] for node in catalog['nodes']}, set(NODE_SPECS))


class TestCompileGate(unittest.TestCase):
    def test_create_and_publish_compilation_is_blocked_while_the_flag_is_off(self) -> None:
        from app.services.general_workflow_v2_service import (
            WorkflowV2Error,
            compile_workflow_v2_for_version,
        )

        with patch(f"{_V2}.workflow_v2_enabled", return_value=False):
            with self.assertRaises(WorkflowV2Error) as error:
                compile_workflow_v2_for_version(
                    MagicMock(),
                    parent_skill={"skill_id": "sk-1"},
                    workflow_definition={"format": "general_workflow_v2"},
                    user_id="u1",
                    is_admin=False,
                    freeze_dependencies=False,
                )
        self.assertEqual(error.exception.code, "workflow_v2_disabled")


class TestSyncRuntimeDispatch(unittest.TestCase):
    """The synchronous run entry dispatches on format before anything else."""

    def _run(self):
        from app.services.general_task_service import run_skill_sync

        conn = MagicMock()
        conn.commit = MagicMock()
        return run_skill_sync(
            conn,
            skill_id="sk-1",
            version=_v2_version(),
            input_text="hi",
            lifecycle_enforcement="allow_non_active",
            run_purpose="eval",
        )

    @patch(f"{_SVC}._execute_workflow")
    def test_flag_off_returns_workflow_v2_disabled_and_never_runs_v1(self, execute_workflow) -> None:
        with patch(f"{_V2}.workflow_v2_enabled", return_value=False):
            with self.assertRaises(ValueError) as error:
                self._run()
        self.assertEqual(str(error.exception), "general_workflow_v2 is disabled")
        self.assertEqual(getattr(error.exception, "code", None), "workflow_v2_disabled")
        execute_workflow.assert_not_called()

    @patch(f"{_SVC}._execute_workflow")
    def test_flag_on_reaches_the_v2_runtime_and_never_v1(self, execute_workflow) -> None:
        from app.services import general_workflow_v2_runtime as v2_runtime

        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch.object(
                 v2_runtime,
                 "execute_general_workflow_v2",
                 return_value={"status": "success", "output": "ok", "workflow_trace": {}},
             ) as v2:
            self._run()
        self.assertEqual(v2.call_count, 1)
        execute_workflow.assert_not_called()

    @patch(f"{_SVC}._execute_workflow")
    def test_flag_on_still_fails_closed_on_an_invalid_v2_definition(self, execute_workflow) -> None:
        # The empty fixture graph has no 开始/输出 step; the runtime must reject
        # it with a V2 code rather than degrade to a V1 executor.
        with patch(f"{_V2}.workflow_v2_enabled", return_value=True):
            with self.assertRaises(ValueError) as error:
                self._run()
        self.assertEqual(getattr(error.exception, "code", None), "workflow_definition_invalid")
        execute_workflow.assert_not_called()

    @patch(f"{_SVC}._execute_workflow")
    def test_unknown_format_never_falls_back_to_v1(self, execute_workflow) -> None:
        from app.services.general_task_service import run_skill_sync

        version = _v2_version()
        version["compiled_dsl_json"] = json.dumps({"format": "general_workflow_v9", "nodes": [], "edges": []})
        conn = MagicMock()
        conn.commit = MagicMock()
        with self.assertRaises(ValueError) as error:
            run_skill_sync(
                conn,
                skill_id="sk-1",
                version=version,
                input_text="hi",
                lifecycle_enforcement="allow_non_active",
                run_purpose="eval",
            )
        self.assertEqual(str(error.exception), "workflow_format_unsupported")
        execute_workflow.assert_not_called()


class TestBackgroundRuntimeDispatch(unittest.TestCase):
    """The background worker uses the same fail-closed dispatch."""

    def _failure_texts(self, fetch_one) -> list[str]:
        return [
            str(call.args[2][0])
            for call in fetch_one.call_args_list
            if len(call.args) > 1 and "SET status = 'failed'" in str(call.args[1])
        ]

    def _run_background(self, *, enabled: bool):
        from app.services.general_task_service import _run_task

        conn = MagicMock()
        conn.commit = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        ctx.__exit__.return_value = False
        run_row = {
            "bound_files_snapshot_json": None,
            "input_files_json": None,
            "user_id": "u1",
            "caller_is_admin": 0,
            "file_role_context_snapshot": "",
            "run_purpose": "studio_eval",
            "skill_status": "published",
            "skill_archived_at": None,
        }
        with patch(f"{_V2}.workflow_v2_enabled", return_value=enabled), \
             patch(f"{_SVC}._execute_workflow") as execute_workflow, \
             patch(f"{_SVC}.build_general_run_trace_payload", return_value={}), \
             patch(f"{_SVC}.append_general_run_event"), \
             patch(f"{_SVC}.execute"), \
             patch(f"{_SVC}.get_conn", return_value=ctx), \
             patch(f"{_SVC}._enrich_version_with_skill_metadata", side_effect=lambda conn, version, skill_id=None: version), \
             patch(f"{_SVC}.fetch_one", side_effect=[{"run_id": "run-1"}, run_row, {"run_id": "run-1"}]) as fetch_one:
            _run_task("run-1", {"input_text": "hi", "safe_mode": False}, _v2_version())
        return execute_workflow, fetch_one

    def test_flag_off_records_workflow_v2_disabled(self) -> None:
        execute_workflow, fetch_one = self._run_background(enabled=False)
        execute_workflow.assert_not_called()
        self.assertTrue(any("disabled" in text for text in self._failure_texts(fetch_one)))

    def test_flag_on_records_a_v2_definition_error_without_touching_v1(self) -> None:
        # The background worker uses the same V2 dispatch; an invalid V2 graph
        # is recorded as a V2 failure, never handed to a V1 executor.
        execute_workflow, fetch_one = self._run_background(enabled=True)
        execute_workflow.assert_not_called()
        self.assertTrue(
            any("workflow_definition_invalid" in text for text in self._failure_texts(fetch_one))
        )


class TestLifecycleFactsReachTheRuntime(unittest.TestCase):
    """The Version identity the runtime needs comes from the host, not a flag."""

    def test_the_sync_entry_passes_the_exact_version_and_publish_state(self) -> None:
        from app.services import general_workflow_v2_runtime as v2_runtime
        from app.services.general_task_service import run_skill_sync

        version = _v2_version()
        version["is_published"] = 1
        conn = MagicMock()
        conn.commit = MagicMock()
        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch.object(
                 v2_runtime,
                 "execute_general_workflow_v2",
                 return_value={"status": "success", "output": "ok", "workflow_trace": {}},
             ) as v2:
            run_skill_sync(
                conn,
                skill_id="sk-1",
                version=version,
                input_text="hi",
                lifecycle_enforcement="allow_non_active",
                run_purpose="studio_eval",
            )
        kwargs = v2.call_args.kwargs
        self.assertEqual(kwargs["skill_version_id"], "sv-1")
        self.assertTrue(kwargs["version_is_published"])
        # V2 never takes a per-request model or temperature override.
        self.assertNotIn("model_override", kwargs)
        self.assertNotIn("temperature_override", kwargs)


class TestCancellationTerminalContract(unittest.TestCase):
    """A cancelled V2 run must persist as cancelled, not as failed."""

    _CANCELLED = {
        "status": "cancelled",
        "output": "",
        "output_object": {},
        "error": "user_stop",
        "artifacts": [],
        "warnings": [],
        "workflow_trace": {"nodes": [{"node_id": "start", "status": "success"}]},
    }

    def test_the_sync_entry_writes_the_cancelled_terminal_state(self) -> None:
        from app.services import general_workflow_v2_runtime as v2_runtime
        from app.services.general_task_service import run_skill_sync

        conn = MagicMock()
        conn.commit = MagicMock()
        statements: list[str] = []

        def fetch_one(conn_arg, sql, params=None):
            statements.append(str(sql))
            if "cancel_requested_at" in str(sql):
                return {"status": "running", "cancel_requested_at": None}
            return {"run_id": "run-1"}

        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch.object(v2_runtime, "execute_general_workflow_v2", return_value=self._CANCELLED), \
             patch(f"{_SVC}.append_general_run_event"), \
             patch(f"{_SVC}.execute"), \
             patch(f"{_SVC}.fetch_one", side_effect=fetch_one):
            result = run_skill_sync(
                conn,
                skill_id="sk-1",
                version=_v2_version(),
                input_text="hi",
                lifecycle_enforcement="allow_non_active",
                run_purpose="studio_eval",
            )
        self.assertEqual(result["status"], "cancelled")
        self.assertTrue(any("SET status = 'cancelled'" in item for item in statements))
        self.assertFalse(any("SET status = 'failed'" in item for item in statements))

    def test_the_background_entry_writes_the_cancelled_terminal_state(self) -> None:
        from app.services import general_workflow_v2_runtime as v2_runtime
        from app.services.general_task_service import _run_task

        conn = MagicMock()
        conn.commit = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        ctx.__exit__.return_value = False
        run_row = {
            "bound_files_snapshot_json": None,
            "input_files_json": None,
            "user_id": "u1",
            "caller_is_admin": 0,
            "file_role_context_snapshot": "",
            "run_purpose": "studio_eval",
            "skill_status": "published",
            "skill_archived_at": None,
        }
        terminal: list[tuple] = []

        def fetch_one(conn_arg, sql, params=None):
            text = str(sql)
            if "SET status = %s" in text:
                terminal.append((text, params))
            return {"run_id": "run-1"} if "UPDATE" in text else run_row

        with patch(f"{_V2}.workflow_v2_enabled", return_value=True), \
             patch.object(v2_runtime, "execute_general_workflow_v2", return_value=self._CANCELLED), \
             patch(f"{_SVC}.build_general_run_trace_payload", return_value={}), \
             patch(f"{_SVC}.append_general_run_event"), \
             patch(f"{_SVC}.execute"), \
             patch(f"{_SVC}.get_conn", return_value=ctx), \
             patch(f"{_SVC}._enrich_version_with_skill_metadata", side_effect=lambda conn, version, skill_id=None: version), \
             patch(f"{_SVC}._validate_general_authoring_result_contract"), \
             patch(f"{_SVC}.fetch_one", side_effect=fetch_one):
            _run_task("run-1", {"input_text": "hi", "safe_mode": False}, _v2_version())

        self.assertTrue(terminal, "the worker never wrote a terminal status")
        self.assertEqual(terminal[-1][1][0], "cancelled")
        # The partial workflow trace survives the cancellation.
        self.assertTrue(any("workflow_trace_json" in item[0] for item in terminal))


def _skill_node_version() -> dict:
    """A V2 Version whose only real step calls a read-only child capability."""

    from tests.support.workflow_v2_graphs import definition, edge, node, output, ref, start

    graph = definition(
        [
            start(),
            node("skill", "skill", {"skill_id": "sk-child", "input_mapping": {}}),
            output("out", fields=[{
                "key": "answer", "label": "回答", "value_ref": ref("skill", "text"),
                "primary": True, "nullable": False,
            }]),
        ],
        [edge("e1", "start", "skill"), edge("e2", "skill", "out")],
        frozen={"skills": {"skill": {
            "skill_id": "sk-child",
            "skill_version_id": "sv-child",
            "external_write_capable": False,
            "external_bindings": [],
        }}},
    )
    version = _v2_version()
    version["is_published"] = 1
    version["compiled_dsl_json"] = json.dumps(graph, ensure_ascii=False)
    return version


class TestUnconfirmedChildWriteTerminal(unittest.TestCase):
    """A run that cannot account for a child's external writes fails closed.

    These drive the whole production chain — run entry → format dispatch → V2
    Coordinator → ``exec_skill`` → the shared write-event reader — rather than
    injecting a ready-made runtime error, so they prove the terminal state the
    operator really sees.
    """

    def _child_patches(self):
        """Everything below ``exec_skill``: the child itself never really runs."""

        return [
            patch(
                "app.services.general_workflow_service._accessible_frozen_child",
                return_value={
                    "skill_id": "sk-child",
                    "skill_version_id": "sv-child",
                    "input_schema_json": "{}",
                },
            ),
            patch("app.services.skill_run_service.validate_inputs", return_value=[]),
            patch("app.services.skill_run_service._build_input_text", return_value="in"),
            # Replaces only the *lazy* import inside exec_skill; the outer entry
            # under test keeps its own reference to the real function.
            patch(
                f"{_SVC}.run_skill_sync",
                side_effect=lambda conn, **kwargs: {
                    "run_id": kwargs.get("run_id_override") or "child-1",
                    "status": "success",
                    "output": "子结果",
                    "artifacts": [],
                },
            ),
            patch(
                "app.services.general_workflow_runtime._remint_child_grounding",
                return_value=set(),
            ),
            # The host cannot read the child's write log at all.
            patch(
                "app.services.managed_external_operation_executor.unconfirmed_external_writes",
                side_effect=RuntimeError("event store unavailable"),
            ),
            patch(f"{_V2}.workflow_v2_enabled", return_value=True),
            patch(f"{_V2}._assert_frozen_manifest_still_runnable"),
            patch(
                f"{_V2}.resolve_workflow_v2_model",
                return_value=(None, {"used": False}),
            ),
            patch(f"{_V2}.fetch_one", return_value={"skill_version_snapshot_json": "{}"}),
            patch(f"{_V2}.execute"),
            patch("app.services.general_workflow_v2_runtime.execute"),
            patch(
                "app.services.general_workflow_v2_runtime.fetch_one",
                return_value={"status": "running", "cancel_requested_at": None},
            ),
        ]

    def test_the_sync_entry_records_the_unknown_write(self) -> None:
        from contextlib import ExitStack

        from app.services.general_task_service import run_skill_sync

        conn = MagicMock()
        conn.commit = MagicMock()
        statements: list[tuple] = []

        def fetch_one(conn_arg, sql, params=None):
            statements.append((str(sql), params))
            if "cancel_requested_at" in str(sql):
                return {"status": "running", "cancel_requested_at": None}
            return {"run_id": "run-1"}

        with ExitStack() as stack:
            for item in self._child_patches():
                stack.enter_context(item)
            stack.enter_context(patch(f"{_SVC}.append_general_run_event"))
            stack.enter_context(patch(f"{_SVC}.execute"))
            stack.enter_context(patch(f"{_SVC}.fetch_one", side_effect=fetch_one))
            with self.assertRaises(ValueError) as error:
                run_skill_sync(
                    conn,
                    skill_id="sk-1",
                    version=_skill_node_version(),
                    input_text="hi",
                    lifecycle_enforcement="allow_non_active",
                    run_purpose="studio_eval",
                )

        self.assertIn("write_result_unknown", str(error.exception))
        failed = [item for item in statements if "SET status = 'failed'" in item[0]]
        self.assertTrue(failed, "an unaccountable external write must not be a silent success")
        self.assertTrue(any("write_result_unknown" in str(item[1]) for item in failed))
        self.assertFalse(any("SET status = 'cancelled'" in item[0] for item in statements))

    def test_the_background_entry_records_the_unknown_write(self) -> None:
        from contextlib import ExitStack

        from app.services.general_task_service import _run_task

        conn = MagicMock()
        conn.commit = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        ctx.__exit__.return_value = False
        run_row = {
            "bound_files_snapshot_json": None,
            "input_files_json": None,
            "user_id": "u1",
            "caller_is_admin": 0,
            "file_role_context_snapshot": "",
            "run_purpose": "studio_eval",
            "skill_status": "published",
            "skill_archived_at": None,
        }
        statements: list[tuple] = []

        def fetch_one(conn_arg, sql, params=None):
            text = str(sql)
            if "UPDATE general_runs" in text:
                statements.append((text, params))
                return {"run_id": "run-1"}
            return run_row

        with ExitStack() as stack:
            for item in self._child_patches():
                stack.enter_context(item)
            stack.enter_context(patch(f"{_SVC}.build_general_run_trace_payload", return_value={}))
            stack.enter_context(patch(f"{_SVC}.append_general_run_event"))
            stack.enter_context(patch(f"{_SVC}.execute"))
            stack.enter_context(patch(f"{_SVC}.get_conn", return_value=ctx))
            stack.enter_context(patch(
                f"{_SVC}._enrich_version_with_skill_metadata",
                side_effect=lambda conn, version, skill_id=None: version,
            ))
            stack.enter_context(patch(f"{_SVC}.fetch_one", side_effect=fetch_one))
            _run_task("run-1", {"input_text": "hi", "safe_mode": False}, _skill_node_version())

        failure_texts = [
            str(params[0]) for text, params in statements if "SET status = 'failed'" in text
        ]
        self.assertTrue(any("write_result_unknown" in item for item in failure_texts))

    def test_no_child_or_forwarder_thread_survives_the_terminal_state(self) -> None:
        import threading
        from contextlib import ExitStack

        from app.services.general_task_service import run_skill_sync

        conn = MagicMock()
        conn.commit = MagicMock()

        with ExitStack() as stack:
            for item in self._child_patches():
                stack.enter_context(item)
            stack.enter_context(patch(f"{_SVC}.append_general_run_event"))
            stack.enter_context(patch(f"{_SVC}.execute"))
            stack.enter_context(patch(f"{_SVC}.fetch_one", return_value={"run_id": "run-1"}))
            with self.assertRaises(ValueError):
                run_skill_sync(
                    conn,
                    skill_id="sk-1",
                    version=_skill_node_version(),
                    input_text="hi",
                    lifecycle_enforcement="allow_non_active",
                    run_purpose="studio_eval",
                )

        leftover = [
            item.name for item in threading.enumerate()
            if item.name.startswith("workflow-v2-child-cancel")
        ]
        self.assertEqual(leftover, [])


if __name__ == "__main__":
    unittest.main()
