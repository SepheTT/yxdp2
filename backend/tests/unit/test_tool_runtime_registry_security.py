from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.registry import Realm, ToolBuilder, ToolDispatchResult, ToolSpec, build_runtime_tool_set
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


def _run_ctx() -> RunToolContext:
    return RunToolContext(run_id="r1", user_id="u1", is_admin=False)


def _run_ctx_with_case_context() -> RunToolContext:
    return RunToolContext(
        run_id="r1",
        user_id="u1",
        is_admin=False,
        case_context_snapshot={"schema_version": "case_context_snapshot_v1", "source": "synthetic_eval"},
    )


def _dispatch_ctx(version_meta: dict | None = None) -> SandboxDispatchContext:
    return SandboxDispatchContext(
        session=object(),
        warnings=[],
        trace_steps=[],
        emit=lambda *a, **k: None,
        strategy={},
        version_meta=version_meta or {},
    )


class TestToolRuntimeRegistrySecurity(unittest.TestCase):
    def test_patient_tools_require_host_context_even_when_declared(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set
        from app.services.tool_runtime.patient_record_tool_catalog import PATIENT_RECORD_TOOL_NAMES
        from app.services.tool_runtime.tool_authority import normalize_tool_runtime_tools
        meta={'runtime_adapter':'deep_agent','execution_protocol':'tool_runtime_v1',
              'tool_runtime_tools_json':normalize_tool_runtime_tools(list(PATIENT_RECORD_TOOL_NAMES),
                  runtime_mode='deep_agent',execution_protocol='tool_runtime_v1')}
        dispatch=_dispatch_ctx(meta);dispatch.host_conn=object()
        absent=_build_tool_runtime_tool_set(run_ctx=_run_ctx(),dispatch_ctx=dispatch)
        self.assertFalse(PATIENT_RECORD_TOOL_NAMES & set(absent.executors))
        run=RunToolContext(run_id='r1',user_id='u1',is_admin=False,
            encounter_context={'general_run_id':'r1','user_id':'u1','encounter_id':'e','version_id':'v'})
        present=_build_tool_runtime_tool_set(run_ctx=run,dispatch_ctx=dispatch)
        self.assertTrue(PATIENT_RECORD_TOOL_NAMES <= set(present.executors))

    def test_patient_spec_cannot_expand_realm_effect_or_consumer(self):
        from dataclasses import replace
        from app.services.tool_runtime.patient_record_tool_catalog import tool_specs,tool_catalog
        dispatch=_dispatch_ctx({'runtime_adapter':'deep_agent','execution_protocol':'tool_runtime_v1'})
        dispatch.host_conn=object()
        run=RunToolContext(run_id='r1',user_id='u1',is_admin=False,
            encounter_context={'general_run_id':'r1','user_id':'u1','encounter_id':'e','version_id':'v'})
        good=tool_specs({'patient_record_read_original'})[0]
        for bad in (replace(good,realm=Realm.HOST_DB),replace(good,access='write'),
                    replace(good,side_effect=True),replace(good,mints_evidence=False),
                    replace(good,required_context=())):
            with self.subTest(spec=bad),self.assertRaises(ValueError):
                build_runtime_tool_set([bad],tool_catalog(),run_ctx=run,dispatch_ctx=dispatch)
        for ctx in ({**run.encounter_context,'general_run_id':'other'},
                    {**run.encounter_context,'user_id':'other'}):
            with self.assertRaises(ValueError):
                build_runtime_tool_set([good],tool_catalog(),run_ctx=replace(run,encounter_context=ctx),dispatch_ctx=dispatch)
        dispatch.version_meta={'runtime_adapter':'default_agent','execution_protocol':'tool_runtime_v1'}
        with self.assertRaises(ValueError):build_runtime_tool_set([good],tool_catalog(),run_ctx=run,dispatch_ctx=dispatch)

    def test_b1a_exposes_only_existing_sandbox_tools(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        tool_set = _build_tool_runtime_tool_set(run_ctx=_run_ctx(), dispatch_ctx=_dispatch_ctx())

        self.assertEqual(
            [schema["function"]["name"] for schema in tool_set.schemas],
            ["read_file", "write_file", "list_files", "execute_command"],
        )
        self.assertEqual(set(tool_set.executors), {"read_file", "write_file", "list_files", "execute_command"})
        self.assertNotIn("run_script", tool_set.executors)

    def test_version_metadata_allowed_tools_cannot_add_tools_in_b1a(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        tool_set = _build_tool_runtime_tool_set(
            run_ctx=_run_ctx(),
            dispatch_ctx=_dispatch_ctx({"allowed_tools": ["run_script"], "tools": ["host_db_query"]}),
        )

        self.assertEqual(set(tool_set.executors), {"read_file", "write_file", "list_files", "execute_command"})

    def test_create_rich_artifact_is_default_agent_only(self):
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set
        from app.services.tool_runtime.rich_artifact_tools import CREATE_RICH_ARTIFACT_TOOL_NAME
        from app.services.tool_runtime.rich_document_draft_tools import UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME

        regular_tool_set = _build_tool_runtime_tool_set(
            run_ctx=_run_ctx(),
            dispatch_ctx=_dispatch_ctx({"skill_id": "ordinary", "runtime_adapter": "tool_runtime"}),
        )
        default_agent_tool_set = _build_tool_runtime_tool_set(
            run_ctx=_run_ctx(),
            dispatch_ctx=_dispatch_ctx({
                "skill_id": DEFAULT_AGENT_SKILL_ID,
                "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
            }),
        )

        self.assertNotIn(CREATE_RICH_ARTIFACT_TOOL_NAME, regular_tool_set.executors)
        self.assertNotIn(UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME, regular_tool_set.executors)
        self.assertIn(CREATE_RICH_ARTIFACT_TOOL_NAME, default_agent_tool_set.executors)
        self.assertIn(UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME, default_agent_tool_set.executors)

    def test_host_realm_specs_fail_closed(self):
        cases = [
            ToolSpec("host_tool", Realm.HOST_DB, "write", True, False),
            ToolSpec("host_tool", Realm.HOST_PROCESS, "write", True, False),
            ToolSpec("read_case_context", Realm.HOST_DB, "read", False, False),
            ToolSpec("read_case_context", Realm.HOST_CONTEXT, "write", True, False),
            ToolSpec("run_script", Realm.RUN_STATE, "write", True, False),
            ToolSpec("task_create", Realm.RUN_STATE, "read", False, False),
        ]
        for spec in cases:
            with self.subTest(spec=spec):
                catalog = {
                    spec.name: ToolBuilder(
                        schema={"type": "function", "function": {"name": spec.name}},
                        build_executor=lambda _rctx, _dctx: lambda args: ToolDispatchResult({"ok": True}),
                    )
                }

                with self.assertRaisesRegex(ValueError, "not allowed|realm/access"):
                    build_runtime_tool_set(
                        [spec],
                        catalog,
                        run_ctx=_run_ctx_with_case_context(),
                        dispatch_ctx=_dispatch_ctx(),
                    )

    def test_unknown_tool_is_safe_payload(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        tool_set = _build_tool_runtime_tool_set(run_ctx=_run_ctx(), dispatch_ctx=_dispatch_ctx())

        result = tool_set.dispatch("run_script", {"script_name": "x.py"})

        self.assertEqual(result.payload, {"ok": False, "error": "未知工具: run_script"})

    def test_file_tools_require_operator_kill_switches(self):
        from app.core.config import get_settings
        from app.services.deep_agent_tool_runtime_service import _resolve_file_tools_enabled

        with patch.dict(os.environ, {
            "TOOL_RUNTIME_SQLITE_TOOLS_ENABLED": "false",
            "TOOL_RUNTIME_VALIDATION_TOOLS_ENABLED": "false",
        }, clear=False):
            get_settings.cache_clear()
            warnings: list[str] = []
            sqlite_enabled, validation_enabled = _resolve_file_tools_enabled(
                agent_policy={"sqlite_tools_enabled": True, "validation_tools_enabled": True},
                warnings=warnings,
            )
        self.addCleanup(get_settings.cache_clear)

        self.assertFalse(sqlite_enabled)
        self.assertFalse(validation_enabled)
        self.assertIn("tool_runtime_sqlite_tools_disabled", warnings)
        self.assertIn("tool_runtime_validation_tools_disabled", warnings)

    def test_file_tools_enabled_when_policy_and_operator_switches_are_on(self):
        from app.core.config import get_settings
        from app.services.deep_agent_tool_runtime_service import _resolve_file_tools_enabled

        with patch.dict(os.environ, {
            "TOOL_RUNTIME_SQLITE_TOOLS_ENABLED": "true",
            "TOOL_RUNTIME_VALIDATION_TOOLS_ENABLED": "true",
        }, clear=False):
            get_settings.cache_clear()
            warnings: list[str] = []
            sqlite_enabled, validation_enabled = _resolve_file_tools_enabled(
                agent_policy={"sqlite_tools_enabled": True, "validation_tools_enabled": True},
                warnings=warnings,
            )
        self.addCleanup(get_settings.cache_clear)

        self.assertTrue(sqlite_enabled)
        self.assertTrue(validation_enabled)
        self.assertEqual(warnings, [])

    def test_operator_kill_switch_false_keeps_file_tools_out_of_runtime_tool_set(self):
        from app.core.config import get_settings
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set, _resolve_file_tools_enabled
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext

        with patch.dict(os.environ, {
            "TOOL_RUNTIME_SQLITE_TOOLS_ENABLED": "false",
            "TOOL_RUNTIME_VALIDATION_TOOLS_ENABLED": "false",
        }, clear=False):
            get_settings.cache_clear()
            warnings: list[str] = []
            sqlite_enabled, validation_enabled = _resolve_file_tools_enabled(
                agent_policy={"sqlite_tools_enabled": True, "validation_tools_enabled": True},
                warnings=warnings,
            )
            tool_set = _build_tool_runtime_tool_set(
                run_ctx=RunToolContext(run_id="r1", user_id="u1", is_admin=False),
                dispatch_ctx=SandboxDispatchContext(
                    session=object(),
                    warnings=[],
                    trace_steps=[],
                    emit=lambda *a, **k: None,
                    strategy={},
                    version_meta={},
                ),
                sqlite_tools_enabled=sqlite_enabled,
                validation_tools_enabled=validation_enabled,
            )
        self.addCleanup(get_settings.cache_clear)

        self.assertIn("tool_runtime_sqlite_tools_disabled", warnings)
        self.assertIn("tool_runtime_validation_tools_disabled", warnings)
        self.assertNotIn("query_sqlite_readonly", tool_set.executors)
        self.assertNotIn("validate_json_schema", tool_set.executors)


if __name__ == "__main__":
    unittest.main()
