"""Tests for Skill Editor backend: model config extraction, system prompt priority,
publish_version sandbox skip for general_flexible, and skill_test API endpoints."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


# ─── _extract_model_config tests ─────────────────────────────────────

class TestExtractModelConfig(unittest.TestCase):
    """Test _extract_model_config helper in general_task_service."""

    def _fn(self, version: dict) -> dict:
        from app.services.general_task_service import _extract_model_config
        return _extract_model_config(version)

    def test_valid_prompt_editor_config(self):
        cfg = {"model": "gpt-4", "temperature": 0.5, "max_tokens": 1024}
        schema = json.dumps({"source": "prompt_editor", "model_config": cfg})
        result = self._fn({"output_schema_json": schema})
        self.assertEqual(result, cfg)

    def test_non_prompt_editor_source(self):
        schema = json.dumps({"source": "other", "model_config": {"model": "x"}})
        result = self._fn({"output_schema_json": schema})
        self.assertEqual(result, {})

    def test_empty_output_schema(self):
        self.assertEqual(self._fn({}), {})
        self.assertEqual(self._fn({"output_schema_json": None}), {})
        self.assertEqual(self._fn({"output_schema_json": ""}), {})

    def test_malformed_json(self):
        self.assertEqual(self._fn({"output_schema_json": "not json"}), {})

    def test_dict_already_parsed(self):
        data = {"source": "prompt_editor", "model_config": {"model": "test"}}
        result = self._fn({"output_schema_json": data})
        self.assertEqual(result, {"model": "test"})

    def test_no_model_config_key(self):
        schema = json.dumps({"source": "prompt_editor"})
        result = self._fn({"output_schema_json": schema})
        self.assertEqual(result, {})


# ─── _build_system_prompt tests ──────────────────────────────────────

class TestBuildSystemPrompt(unittest.TestCase):
    """Test logic_notes priority in _build_system_prompt."""

    def _fn(self, version: dict) -> str:
        from app.services.general_task_service import _build_system_prompt
        return _build_system_prompt(version)

    def test_logic_notes_highest_priority(self):
        version = {
            "logic_notes": "  Logic notes prompt  ",
            "skill_md_path": "/some/path.md",
            "clinical_intent": "Some clinical intent",
        }
        result = self._fn(version)
        self.assertEqual(result.split("\n\n【平台资料判断边界】", 1)[0], "Logic notes prompt")

    def test_empty_logic_notes_falls_through(self):
        version = {
            "logic_notes": "   ",
            "clinical_intent": "Clinical intent used",
        }
        result = self._fn(version)
        self.assertEqual(result.split("\n\n【平台资料判断边界】", 1)[0], "Clinical intent used")

    def test_none_logic_notes_falls_through(self):
        version = {
            "logic_notes": None,
            "clinical_intent": "Intent here",
        }
        result = self._fn(version)
        self.assertEqual(result.split("\n\n【平台资料判断边界】", 1)[0], "Intent here")

    def test_fallback_to_default(self):
        result = self._fn({})
        self.assertEqual(result.split("\n\n【平台资料判断边界】", 1)[0], "You are a helpful assistant.")

    @patch("app.services.general_task_service._read_skill_md_safe")
    def test_skill_md_path_used_when_no_logic_notes(self, mock_read):
        mock_read.return_value = "Markdown content"
        version = {"skill_md_path": "/path/to/skill.md"}
        result = self._fn(version)
        self.assertEqual(result.split("\n\n【平台资料判断边界】", 1)[0], "Markdown content")
        mock_read.assert_called_once_with("/path/to/skill.md")


# ─── publish_version sandbox skip tests ──────────────────────────────

class TestPublishVersionGeneralFlexible(unittest.TestCase):
    """Test that general_flexible skills skip sandbox requirement in publish_version."""

    def _publish_with_rows(self, *, version_row: dict, skill_row: dict, binding_count: int = 0):
        from app.services.skill_service import publish_version

        with patch("app.services.skill_service.fetch_one") as mock_fetch_one, \
            patch("app.services.skill_service.execute"), \
            patch("app.services.skill_service.utc_now_iso", return_value="2026-01-01T00:00:00Z"), \
            patch("app.services.skill_service._run_deep_agent_preflight", return_value=("ready", None)) as mock_preflight, \
            patch("app.services.skill_snapshot_service.create_version_snapshot", return_value={}), \
            patch("app.services.skill_normalizer.publish_gate.validate_skill_publish") as mock_validate_publish, \
            patch("app.services.skill_normalizer.publish_readiness.resolve_publish_readiness") as mock_readiness:
            mock_readiness.return_value = SimpleNamespace(
                kind="sandbox_required",
                approved=True,
                source_run_id="sandbox-1",
                reason=None,
            )

            def side_effect(_conn, sql, _params=()):
                sql_lower = sql.lower()
                if "from skill_versions" in sql_lower:
                    return version_row
                if "from skills" in sql_lower:
                    return skill_row
                if "skill_kb_bindings" in sql_lower:
                    return {"cnt": binding_count}
                return None

            mock_fetch_one.side_effect = side_effect
            warnings = publish_version(MagicMock(), "skill-1", "v-1", "release note", user_id="author-1")

        return warnings, mock_preflight, mock_validate_publish, mock_readiness

    def test_file_only_tool_runtime_publish_suppresses_missing_kb_warning(self):
        version_row = {
            "skill_version_id": "v-1",
            "validation_result": "ok",
            "runtime_mode": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "tool_runtime_tools_json": None,
            "origin_listing_id": None,
            "compiled_dsl_json": None,
            "logic_notes": None,
            "bundle_root_path": "/tmp/bundle",
        }
        skill_row = {
            "skill_id": "skill-1",
            "skill_code": "file-skill",
            "status": "draft",
            "archived_at": None,
            "execution_profile": "general_flexible",
            "visibility_scope": "private",
            "owner_user_id": "author-1",
            "updated_by": "author-1",
            "publish_restricted": 0,
            "applicable_review_type": "general",
            "capability_type": "general",
        }

        warnings, mock_preflight, mock_validate_publish, mock_readiness = self._publish_with_rows(
            version_row=version_row,
            skill_row=skill_row,
        )

        self.assertNotIn("该 Skill 尚未绑定任何知识库文档，推理时将缺少指南证据支持", warnings)
        mock_preflight.assert_called_once()
        mock_validate_publish.assert_called_once()
        mock_readiness.assert_called_once()

    def test_search_skill_kb_tool_runtime_publish_keeps_missing_kb_warning(self):
        version_row = {
            "skill_version_id": "v-1",
            "validation_result": "ok",
            "runtime_mode": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "tool_runtime_tools_json": json.dumps(
                {"schema_version": "tool_runtime_tools_v1", "enabled_tools": ["search_skill_kb"]}
            ),
            "origin_listing_id": None,
            "compiled_dsl_json": None,
            "logic_notes": None,
            "bundle_root_path": "/tmp/bundle",
        }
        skill_row = {
            "skill_id": "skill-1",
            "skill_code": "kb-skill",
            "status": "draft",
            "archived_at": None,
            "execution_profile": "general_flexible",
            "visibility_scope": "private",
            "owner_user_id": "author-1",
            "updated_by": "author-1",
            "publish_restricted": 0,
            "applicable_review_type": "general",
            "capability_type": "general",
        }

        warnings, _mock_preflight, _mock_validate_publish, _mock_readiness = self._publish_with_rows(
            version_row=version_row,
            skill_row=skill_row,
        )

        self.assertIn("该 Skill 尚未绑定任何知识库文档，推理时将缺少指南证据支持", warnings)

    def test_malformed_tool_runtime_tools_publish_keeps_missing_kb_warning(self):
        version_row = {
            "skill_version_id": "v-1",
            "validation_result": "ok",
            "runtime_mode": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "tool_runtime_tools_json": "{bad json",
            "origin_listing_id": None,
            "compiled_dsl_json": None,
            "logic_notes": None,
            "bundle_root_path": "/tmp/bundle",
        }
        skill_row = {
            "skill_id": "skill-1",
            "skill_code": "malformed-tool-skill",
            "status": "draft",
            "archived_at": None,
            "execution_profile": "general_flexible",
            "visibility_scope": "private",
            "owner_user_id": "author-1",
            "updated_by": "author-1",
            "publish_restricted": 0,
            "applicable_review_type": "general",
            "capability_type": "general",
        }

        warnings, _mock_preflight, _mock_validate_publish, _mock_readiness = self._publish_with_rows(
            version_row=version_row,
            skill_row=skill_row,
        )

        self.assertIn("该 Skill 尚未绑定任何知识库文档，推理时将缺少指南证据支持", warnings)




    @patch("app.services.skill_service.utc_now_iso", return_value="2026-01-01T00:00:00Z")
    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service.fetch_one")
    def test_general_flexible_skips_sandbox(self, mock_fetch_one, mock_execute, _mock_now):
        """general_flexible skill should publish without sandbox run."""
        from app.services.skill_service import publish_version

        def side_effect(conn, sql, params=()):
            sql_lower = sql.strip().lower()
            if "from skills" in sql_lower:
                return {
                    "skill_id": "skill-1",
                    "status": "draft",
                    "archived_at": None,
                    "execution_profile": "general_flexible",
                }
            if "from skill_versions" in sql_lower:
                return {
                    "skill_version_id": "v-1",
                    "validation_result": "ok",
                    "clinical_intent": "test",
                    "rule_templates_json": "[]",
                    "input_schema_json": "{}",
                }
            # KB binding count
            if "skill_kb_bindings" in sql_lower:
                return {"cnt": 0}
            return None

        mock_fetch_one.side_effect = side_effect
        mock_conn = MagicMock()

        warnings = publish_version(mock_conn, "skill-1", "v-1", "release note", user_id="author-1")
        self.assertIsInstance(warnings, list)

        # Verify sandbox_runs was never queried
        sandbox_calls = [
            c for c in mock_fetch_one.call_args_list
            if "sandbox_runs" in str(c)
        ]
        self.assertEqual(len(sandbox_calls), 0, "sandbox_runs should not be queried for general_flexible")



# ─── _parse_token_map tests ──────────────────────────────────────────

class TestParseTokenMap(unittest.TestCase):
    """Test _parse_token_map from api/deps.py."""

    def _fn(self, raw: str) -> dict:
        from app.api.deps import _parse_token_map
        return _parse_token_map(raw)

    def test_normal(self):
        result = self._fn("alice:tok1,bob:tok2")
        self.assertEqual(result, {"tok1": "alice", "tok2": "bob"})

    def test_empty(self):
        self.assertEqual(self._fn(""), {})

    def test_whitespace(self):
        result = self._fn("  alice : tok1 , bob : tok2 ")
        self.assertEqual(result, {"tok1": "alice", "tok2": "bob"})

    def test_missing_colon(self):
        result = self._fn("nocolon,alice:tok1")
        self.assertEqual(result, {"tok1": "alice"})


# ─── Template substitution tests ─────────────────────────────────────

class TestTemplateSubstitution(unittest.TestCase):
    """Test the regex-based {{var}} substitution used in test-prompt."""

    def _substitute(self, template: str, inputs: dict) -> str:
        import re
        return re.sub(
            r"\{\{(\w+)\}\}",
            lambda m: inputs.get(m.group(1), ""),
            template,
        )

    def test_basic_replacement(self):
        result = self._substitute("Hello {{name}}", {"name": "World"})
        self.assertEqual(result, "Hello World")

    def test_multiple_vars(self):
        result = self._substitute("{{a}} and {{b}}", {"a": "X", "b": "Y"})
        self.assertEqual(result, "X and Y")

    def test_missing_var_becomes_empty(self):
        result = self._substitute("Hello {{missing}}", {})
        self.assertEqual(result, "Hello ")

    def test_no_vars(self):
        result = self._substitute("plain text", {})
        self.assertEqual(result, "plain text")


class TestDeepAgentTemplateResolution(unittest.TestCase):
    def test_auto_injects_bound_file_path_for_deep_agent(self):
        from app.api.v1.skill_test import _resolve_prompt_template

        resolved = _resolve_prompt_template(
            "读取 {{file_path}} 并查询 {{query_content}}",
            {"query_content": "张三"},
            runtime_mode="deep_agent",
            bound_files=[{
                "file_id": "f1",
                "stored_path": "/tmp/abc.csv",
                "original_name": "contacts.csv",
            }],
        )
        self.assertIn("/input/contacts.csv", resolved)
        self.assertIn("张三", resolved)

    def test_auto_injects_storage_key_filename_for_deep_agent(self):
        from app.api.v1.skill_test import _resolve_prompt_template

        resolved = _resolve_prompt_template(
            "读取 {{file_path}}",
            {},
            runtime_mode="deep_agent",
            bound_files=[{
                "file_id": "f1",
                "storage_key": "uploads/runtime/report.pdf",
                "stored_path": None,
                "original_name": None,
            }],
        )

        self.assertIn("/input/report.pdf", resolved)


# ─── api_list_models endpoint test ───────────────────────────────────

class TestApiListModels(unittest.TestCase):
    """Test GET /skills/models endpoint."""

    def _make_client(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.api.v1.skill_test import router

        for target, value in [("get_available_llm_models", ["model-a", "model-b", "model-c"] if self.__class__.__name__ == "TestApiListModels" else ["model-a", "model-b", "model-c", "deepseek-v4-flash"]), ("get_effective_llm_model", "model-b")]:
            catalog_patch = patch("app.services.system_settings_service." + target, return_value=value)
            catalog_patch.start()
            self.addCleanup(catalog_patch.stop)
        app = FastAPI()
        app.include_router(router)
        from app.api.deps import get_current_user, CurrentUser
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="testuser", role="admin", display_name="test actor", department=None,
            is_department_head=False, access_profile="standard",
            is_clinical_reviewer=False, auth_method="test")
        return TestClient(app, raise_server_exceptions=False)

    @patch("app.api.v1.skill_test.get_settings")
    @patch("app.api.deps.get_settings")
    def test_list_models(self, mock_deps_settings, mock_settings):
        mock_deps_settings.return_value.auth_debug_mode = True
        mock_deps_settings.return_value.auth_user_tokens = ""

        s = MagicMock()
        s.chat_available_models = "model-a,model-b,model-c"
        s.llm_model_name = "model-b"
        mock_settings.return_value = s

        client = self._make_client()
        resp = client.get("/skill-editor/models", headers={"X-User-Id": "testuser"})
        self.assertEqual(resp.status_code, 200)

        data = resp.json()
        self.assertEqual(len(data), 3)
        names = [m["id"] for m in data]
        self.assertIn("model-a", names)
        self.assertIn("model-b", names)
        # Check default flag
        defaults = [m for m in data if m["default"]]
        self.assertEqual(len(defaults), 1)
        self.assertEqual(defaults[0]["id"], "model-b")


# ─── api_update_skill endpoint test ──────────────────────────────────

class TestApiUpdateSkill(unittest.TestCase):
    """Test PATCH /skills/{skill_id} endpoint."""

    def _make_client(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.api.v1.skill_test import router

        for target, value in [("get_available_llm_models", ["model-a", "model-b", "model-c"] if self.__class__.__name__ == "TestApiListModels" else ["model-a", "model-b", "model-c", "deepseek-v4-flash"]), ("get_effective_llm_model", "model-b")]:
            catalog_patch = patch("app.services.system_settings_service." + target, return_value=value)
            catalog_patch.start()
            self.addCleanup(catalog_patch.stop)
        app = FastAPI()
        app.include_router(router)
        from app.api.deps import get_current_user, CurrentUser
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="testuser", role="admin", display_name="test actor", department=None,
            is_department_head=False, access_profile="standard",
            is_clinical_reviewer=False, auth_method="test")
        return TestClient(app, raise_server_exceptions=False)

    @patch("app.api.v1.skill_test.utc_now_iso", return_value="2026-01-01T00:00:00Z")
    @patch("app.api.v1.skill_test.execute")
    @patch("app.api.v1.skill_test.fetch_one")
    @patch("app.api.v1.skill_test.get_conn")
    @patch("app.api.deps.get_settings")
    def test_update_skill_name(self, mock_deps_settings, mock_get_conn, mock_fetch_one, mock_execute, _mock_now):
        mock_deps_settings.return_value.auth_debug_mode = True
        mock_deps_settings.return_value.auth_user_tokens = ""

        mock_conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        mock_fetch_one.return_value = {"skill_id": "s1"}

        client = self._make_client()
        resp = client.patch(
            "/skill-editor/s1",
            json={"skill_name": "New Name"},
            headers={"X-User-Id": "testuser"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["skill_id"], "s1")
        self.assertTrue(data["updated"])

    @patch("app.api.v1.skill_test.fetch_one")
    @patch("app.api.v1.skill_test.get_conn")
    @patch("app.api.deps.get_settings")
    def test_update_skill_not_found(self, mock_deps_settings, mock_get_conn, mock_fetch_one):
        mock_deps_settings.return_value.auth_debug_mode = True
        mock_deps_settings.return_value.auth_user_tokens = ""

        mock_conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        mock_fetch_one.return_value = None

        client = self._make_client()
        resp = client.patch(
            "/skill-editor/nonexistent",
            json={"skill_name": "New"},
            headers={"X-User-Id": "testuser"},
        )
        self.assertEqual(resp.status_code, 404)

    @patch("app.api.v1.skill_test.fetch_one")
    @patch("app.api.v1.skill_test.get_conn")
    @patch("app.api.deps.get_settings")
    def test_update_skill_no_fields(self, mock_deps_settings, mock_get_conn, mock_fetch_one):
        mock_deps_settings.return_value.auth_debug_mode = True
        mock_deps_settings.return_value.auth_user_tokens = ""

        mock_conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        mock_fetch_one.return_value = {"skill_id": "s1"}

        client = self._make_client()
        resp = client.patch(
            "/skill-editor/s1",
            json={},
            headers={"X-User-Id": "testuser"},
        )
        self.assertEqual(resp.status_code, 422)


class TestApiTestPromptDeepAgent(unittest.TestCase):
    def _make_client(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.api.v1.skill_test import router

        for target, value in [("get_available_llm_models", ["model-a", "model-b", "model-c"] if self.__class__.__name__ == "TestApiListModels" else ["model-a", "model-b", "model-c", "deepseek-v4-flash"]), ("get_effective_llm_model", "model-b")]:
            catalog_patch = patch("app.services.system_settings_service." + target, return_value=value)
            catalog_patch.start()
            self.addCleanup(catalog_patch.stop)
        app = FastAPI()
        app.include_router(router)
        from app.api.deps import get_current_user, CurrentUser
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="testuser", role="admin", display_name="test actor", department=None,
            is_department_head=False, access_profile="standard",
            is_clinical_reviewer=False, auth_method="test")
        return TestClient(app, raise_server_exceptions=False)

    @patch("app.api.deps.get_settings")
    def test_deep_agent_requires_skill_id(self, mock_deps_settings):
        mock_deps_settings.return_value.auth_debug_mode = True
        mock_deps_settings.return_value.auth_user_tokens = ""

        client = self._make_client()
        resp = client.post(
            "/skill-editor/test-prompt",
            json={
                "prompt_template": "读取 {{file_path}}",
                "inputs": {},
                "runtime_mode": "deep_agent",
                "agent_policy": {
                    "sandbox_image": "python:3.11-slim",
                    "allow_code_execution": True,
                    "max_steps": 8,
                },
            },
            headers={"X-User-Id": "testuser"},
        )
        self.assertEqual(resp.status_code, 422)
        self.assertIn("先保存 Skill", resp.text)

    @patch("app.api.v1.skill_test.run_deep_agent")
    @patch("app.api.v1.skill_test.resolve_bound_files")
    @patch("app.api.v1.skill_test.subprocess.run")
    @patch("app.api.v1.skill_test.load_rule_citation_registry_from_db")
    @patch("app.api.v1.skill_test.get_conn")
    @patch("app.api.v1.skill_test.get_settings")
    @patch("app.api.deps.get_settings")
    def test_deep_agent_uses_bound_files_in_runtime_test(
        self,
        mock_deps_settings,
        mock_settings,
        mock_get_conn,
        mock_load_citations,
        mock_subprocess,
        mock_resolve,
        mock_run,
    ):
        mock_deps_settings.return_value.auth_debug_mode = True
        mock_deps_settings.return_value.auth_user_tokens = ""

        settings = MagicMock()
        settings.llm_model_name = "model-a"
        settings.llm_temperature = 0.1
        settings.llm_max_tokens = 2500
        settings.chat_available_models = "model-a,model-b"
        settings.sandbox_image = "python:3.11-slim"
        mock_settings.return_value = settings
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=MagicMock())
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        mock_subprocess.return_value = MagicMock(returncode=0)
        mock_load_citations.return_value = {"规则0038": [{"doc_title": "chart_qc_rules.xlsx"}]}
        mock_resolve.return_value = [{
            "file_id": "f1",
            "stored_path": "/tmp/f1.csv",
            "file_sha256": "abc",
            "original_name": "contacts.csv",
        }]
        mock_run.return_value = {
            "output": "找到联系人",
            "warnings": ["仅返回前 1 条"],
            "artifacts": [{"name": "result.csv", "path": "result.csv", "size_bytes": 12}],
        }

        client = self._make_client()
        resp = client.post(
            "/skill-editor/test-prompt",
            json={
                "prompt_template": "读取 {{file_path}} 并搜索 {{query_content}}",
                "inputs": {"query_content": "张三"},
                "runtime_mode": "deep_agent",
                "skill_id": "s1",
                "capability_type": "chart_qc",
                "rule_scope": {"collection_ids": ["rc-1"], "rule_ids": ["rule-0038"]},
                "agent_policy": {
                    "sandbox_image": "python:3.11-slim",
                    "allow_code_execution": True,
                    "max_steps": 8,
                },
                "model_config": {
                    "model": "model-b",
                    "temperature": 0.2,
                    "max_tokens": 1024,
                },
            },
            headers={"X-User-Id": "testuser"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Warnings", resp.text)
        self.assertIn("Artifacts", resp.text)
        self.assertIn("result.csv", resp.text)

        kwargs = mock_run.call_args.kwargs
        self.assertEqual(kwargs["system_prompt"].split("\n\n【平台资料判断边界】", 1)[0], "读取 /input/contacts.csv 并搜索 张三")
        self.assertEqual(kwargs["bound_files"][0]["original_name"], "contacts.csv")
        self.assertEqual(kwargs["llm_config"]["model"], "model-b")
        self.assertEqual(kwargs["version_meta"]["rule_citation_registry"]["规则0038"][0]["doc_title"], "chart_qc_rules.xlsx")
        self.assertEqual(mock_load_citations.call_args.kwargs["collection_ids"], ["rc-1"])
        self.assertEqual(mock_load_citations.call_args.kwargs["rule_ids"], ["rule-0038"])
        self.assertEqual(kwargs["version_meta"]["resolved_rule_scope"]["requested_collection_ids"], ["rc-1"])

    @patch("app.api.v1.skill_test.resolve_bound_files", return_value=[])
    @patch("app.api.v1.skill_test.get_conn")
    @patch("app.api.v1.skill_test.get_settings")
    @patch("app.api.deps.get_settings")
    def test_deep_agent_without_bound_files_returns_conflict(
        self,
        mock_deps_settings,
        mock_settings,
        mock_get_conn,
        _mock_resolve,
    ):
        mock_deps_settings.return_value.auth_debug_mode = True
        mock_deps_settings.return_value.auth_user_tokens = ""

        settings = MagicMock()
        settings.llm_model_name = "model-a"
        settings.llm_temperature = 0.1
        settings.llm_max_tokens = 2500
        settings.chat_available_models = "model-a"
        settings.sandbox_image = "python:3.11-slim"
        mock_settings.return_value = settings
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=MagicMock())
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        client = self._make_client()
        resp = client.post(
            "/skill-editor/test-prompt",
            json={
                "prompt_template": "test",
                "inputs": {},
                "runtime_mode": "deep_agent",
                "skill_id": "s1",
                "agent_policy": {
                    "sandbox_image": "python:3.11-slim",
                    "allow_code_execution": True,
                    "max_steps": 8,
                },
            },
            headers={"X-User-Id": "testuser"},
        )
        self.assertEqual(resp.status_code, 409)
        self.assertIn("已绑定文件", resp.text)

    @patch("app.api.v1.skill_test.run_deep_agent")
    @patch("app.api.v1.skill_test.resolve_bound_files")
    @patch("app.api.v1.skill_test.subprocess.run")
    @patch("app.api.v1.skill_test.fetch_one")
    @patch("app.api.v1.skill_test.get_conn")
    @patch("app.api.v1.skill_test.get_settings")
    @patch("app.api.deps.get_settings")
    def test_deep_agent_threads_required_capabilities(
        self,
        mock_deps_settings,
        mock_settings,
        mock_get_conn,
        mock_fetch_one,
        mock_subprocess,
        mock_resolve,
        mock_run,
    ):
        """When skill_version_id is provided, required_capabilities from
        compatibility_report_json should reach run_deep_agent via version_meta."""
        mock_deps_settings.return_value.auth_debug_mode = True
        mock_deps_settings.return_value.auth_user_tokens = ""

        settings = MagicMock()
        settings.llm_model_name = "model-a"
        settings.llm_temperature = 0.1
        settings.llm_max_tokens = 2500
        settings.chat_available_models = "model-a"
        settings.sandbox_image = "skill-runtime:latest"
        mock_settings.return_value = settings
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=MagicMock())
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        import json as _json
        mock_fetch_one.return_value = {
            "skill_version_id": "sv1",
            "skill_id": "s1",
            "bundle_root_path": "/tmp/bundle",
            "agent_policy_json": _json.dumps({
                "sandbox_image": "skill-runtime:latest",
                "allow_code_execution": True,
                "max_steps": 12,
            }),
            "compatibility_report_json": _json.dumps({
                "required_capabilities": ["code_execution", "node_runtime"],
            }),
        }
        mock_subprocess.return_value = MagicMock(returncode=0)
        mock_resolve.return_value = [{
            "file_id": "f1",
            "stored_path": "/tmp/f1.csv",
            "file_sha256": "abc",
            "original_name": "data.csv",
        }]
        mock_run.return_value = {"output": "ok", "warnings": [], "artifacts": []}

        client = self._make_client()
        resp = client.post(
            "/skill-editor/test-prompt",
            json={
                "prompt_template": "analyze data",
                "inputs": {},
                "runtime_mode": "deep_agent",
                "skill_id": "s1",
                "skill_version_id": "sv1",
            },
            headers={"X-User-Id": "testuser"},
        )
        self.assertEqual(resp.status_code, 200)

        kwargs = mock_run.call_args.kwargs
        caps = kwargs["version_meta"].get("required_capabilities", [])
        self.assertIn("node_runtime", caps)
        # compatibility_report_json should NOT be passed through
        self.assertNotIn("compatibility_report_json", kwargs["version_meta"])

    @patch("app.api.v1.skill_test.resolve_bound_files")
    @patch("app.api.v1.skill_test.subprocess.run")
    @patch("app.api.v1.skill_test.fetch_one")
    @patch("app.api.v1.skill_test.get_conn")
    @patch("app.api.v1.skill_test.get_settings")
    @patch("app.api.deps.get_settings")
    def test_deep_agent_rejects_image_without_node_for_js_skill(
        self,
        mock_deps_settings,
        mock_settings,
        mock_get_conn,
        mock_fetch_one,
        mock_subprocess,
        mock_resolve,
    ):
        """Testing a node_runtime skill with an image lacking Node should return 422."""
        mock_deps_settings.return_value.auth_debug_mode = True
        mock_deps_settings.return_value.auth_user_tokens = ""

        settings = MagicMock()
        settings.llm_model_name = "model-a"
        settings.llm_temperature = 0.1
        settings.llm_max_tokens = 2500
        settings.chat_available_models = "model-a"
        settings.sandbox_image = "skill-runtime:latest"
        mock_settings.return_value = settings
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=MagicMock())
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        import json as _json
        mock_fetch_one.return_value = {
            "skill_version_id": "sv1",
            "skill_id": "s1",
            "bundle_root_path": "/tmp/bundle",
            "agent_policy_json": _json.dumps({
                "sandbox_image": "skill-runtime:latest",
                "allow_code_execution": True,
                "max_steps": 12,
            }),
            "compatibility_report_json": _json.dumps({
                "required_capabilities": ["code_execution", "node_runtime"],
            }),
        }
        # First subprocess call: docker image inspect (policy validation) → OK
        # Second subprocess call: docker run node --version → fails (no Node)
        mock_subprocess.side_effect = [
            MagicMock(returncode=0),  # docker image inspect
            MagicMock(returncode=127),  # node --version fails
        ]
        mock_resolve.return_value = [{
            "file_id": "f1",
            "stored_path": "/tmp/f1.csv",
            "file_sha256": "abc",
            "original_name": "data.csv",
        }]

        client = self._make_client()
        resp = client.post(
            "/skill-editor/test-prompt",
            json={
                "prompt_template": "analyze data",
                "inputs": {},
                "runtime_mode": "deep_agent",
                "skill_id": "s1",
                "skill_version_id": "sv1",
                "agent_policy": {
                    "sandbox_image": "python:3.11-slim",
                    "allow_code_execution": True,
                    "max_steps": 8,
                },
            },
            headers={"X-User-Id": "testuser"},
        )
        self.assertEqual(resp.status_code, 422)
        self.assertIn("Node.js", resp.text)

    @patch("app.api.v1.skill_test.run_tool_runtime_agent")
    @patch("app.api.v1.skill_test.resolve_bound_files")
    @patch("app.api.v1.skill_test.subprocess.run")
    @patch("app.api.v1.skill_test.fetch_one")
    @patch("app.api.v1.skill_test.get_conn")
    @patch("app.api.v1.skill_test.get_settings")
    @patch("app.api.deps.get_settings")
    def test_tool_runtime_test_prompt_does_not_require_allow_code_execution(
        self,
        mock_deps_settings,
        mock_settings,
        mock_get_conn,
        mock_fetch_one,
        mock_subprocess,
        mock_resolve,
        mock_run_tool_runtime,
    ):
        mock_deps_settings.return_value.auth_debug_mode = True
        mock_deps_settings.return_value.auth_user_tokens = ""

        settings = MagicMock()
        settings.llm_model_name = "model-a"
        settings.llm_temperature = 0.1
        settings.llm_max_tokens = 2500
        settings.chat_available_models = "model-a"
        settings.sandbox_image = "skill-runtime:latest"
        mock_settings.return_value = settings
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=MagicMock())
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        import json as _json
        mock_fetch_one.return_value = {
            "skill_version_id": "sv1",
            "skill_id": "s1",
            "bundle_root_path": "/tmp/bundle",
            "execution_protocol": "tool_runtime_v1",
            "agent_policy_json": _json.dumps({
                "sandbox_image": "skill-runtime:latest",
                "max_steps": 12,
            }),
            "compatibility_report_json": _json.dumps({
                "required_capabilities": ["code_execution"],
            }),
        }
        mock_subprocess.return_value = MagicMock(returncode=0)
        mock_resolve.return_value = [{
            "file_id": "f1",
            "stored_path": "/tmp/f1.csv",
            "file_sha256": "abc",
            "original_name": "data.csv",
        }]
        mock_run_tool_runtime.return_value = {"output": "ok", "warnings": [], "artifacts": []}

        client = self._make_client()
        resp = client.post(
            "/skill-editor/test-prompt",
            json={
                "prompt_template": "analyze data",
                "inputs": {"purpose": "introduce", "cost": "0"},
                "runtime_mode": "deep_agent",
                "skill_id": "s1",
                "skill_version_id": "sv1",
            },
            headers={"X-User-Id": "testuser"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(mock_run_tool_runtime.called)
        self.assertEqual(mock_run_tool_runtime.call_args.kwargs['evidence_input'],
                         dict(general_input=dict(purpose='introduce', cost='0')))

    @patch("app.api.v1.skill_test.run_tool_runtime_agent")
    @patch("app.api.v1.skill_test.resolve_bound_files")
    @patch("app.api.v1.skill_test.subprocess.run")
    @patch("app.api.v1.skill_test.fetch_one")
    @patch("app.api.v1.skill_test.get_conn")
    @patch("app.api.v1.skill_test.get_settings")
    @patch("app.api.deps.get_settings")
    def test_tool_runtime_test_prompt_threads_unsaved_authoring_overrides(
        self,
        mock_deps_settings,
        mock_settings,
        mock_get_conn,
        mock_fetch_one,
        mock_subprocess,
        mock_resolve,
        mock_run_tool_runtime,
    ):
        mock_deps_settings.return_value.auth_debug_mode = True
        mock_deps_settings.return_value.auth_user_tokens = ""

        settings = MagicMock()
        settings.llm_model_name = "model-a"
        settings.llm_temperature = 0.1
        settings.llm_max_tokens = 2500
        settings.chat_available_models = "model-a"
        settings.sandbox_image = "skill-runtime:latest"
        mock_settings.return_value = settings
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=MagicMock())
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        import json as _json
        mock_fetch_one.return_value = {
            "skill_version_id": "sv1",
            "skill_id": "s1",
            "bundle_root_path": "/tmp/bundle",
            "execution_protocol": "code_block_v1",
            "agent_policy_json": _json.dumps({
                "sandbox_image": "skill-runtime:latest",
                "max_steps": 12,
            }),
            "compatibility_report_json": _json.dumps({
                "required_capabilities": ["code_execution"],
            }),
            "section_schema_json": _json.dumps({"schema_id": "stored"}),
            "facts_contract_json": _json.dumps({"contract_id": "stored"}),
            "report_template_json": _json.dumps({"template_id": "stored"}),
            "authoring_meta_json": _json.dumps({"preset_refs": {"section_schema_id": "stored"}}),
            "capability_type": "directory_query",
            "applicable_review_type": "chart_qc_case_review",
        }
        mock_subprocess.return_value = MagicMock(returncode=0)
        mock_resolve.return_value = [{
            "file_id": "f1",
            "stored_path": "/tmp/f1.csv",
            "file_sha256": "abc",
            "original_name": "data.csv",
        }]
        mock_run_tool_runtime.return_value = {"output": "ok", "warnings": [], "artifacts": []}

        client = self._make_client()
        resp = client.post(
            "/skill-editor/test-prompt",
            json={
                "prompt_template": "analyze data",
                "inputs": {},
                "runtime_mode": "deep_agent",
                "execution_protocol": "tool_runtime_v1",
                "skill_id": "s1",
                "skill_version_id": "sv1",
                "capability_type": "chart_qc",
                "section_schema": {"schema_id": "draft-schema"},
                "facts_contract": {"contract_id": "draft-contract"},
                "report_template": {"template_id": "draft-template"},
                "authoring_meta": None,
            },
            headers={"X-User-Id": "testuser"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(mock_run_tool_runtime.called)

        kwargs = mock_run_tool_runtime.call_args.kwargs
        self.assertEqual(kwargs["version_meta"]["capability_type"], "chart_qc")
        self.assertEqual(kwargs["version_meta"]["section_schema"]["schema_id"], "draft-schema")
        self.assertEqual(kwargs["version_meta"]["facts_contract"]["contract_id"], "draft-contract")
        self.assertEqual(kwargs["version_meta"]["report_template"]["template_id"], "draft-template")
        self.assertIn("authoring_bundle", kwargs["version_meta"])
        self.assertEqual(kwargs["version_meta"]["authoring_bundle"]["section_schema"]["schema_id"], "draft-schema")
        self.assertIsNone(kwargs["version_meta"]["authoring_bundle"]["authoring_meta"])


# ─── Rate limiter tests ──────────────────────────────────────────────

class TestRateLimiter(unittest.TestCase):
    """Test the in-memory rate limiter functions."""

    def test_acquire_and_release(self):
        from app.api.v1.skill_test import _acquire_test_slot, _active_tests, _release_test_slot

        _active_tests.clear()
        self.assertTrue(_acquire_test_slot("user1"))
        self.assertFalse(_acquire_test_slot("user1"))  # Already held
        self.assertTrue(_acquire_test_slot("user2"))  # Different user OK
        _release_test_slot("user1")
        self.assertTrue(_acquire_test_slot("user1"))  # Released, can acquire again
        _active_tests.clear()

    def test_expired_slot_cleaned(self):
        import time

        from app.api.v1.skill_test import _acquire_test_slot, _active_tests

        _active_tests.clear()
        _active_tests["old_user"] = time.time() - 200  # Expired (>120s)
        self.assertTrue(_acquire_test_slot("old_user"))  # Should clean and re-acquire
        _active_tests.clear()


# ─── GET /sandbox/runs/latest tests ──────────────────────────────────








if __name__ == "__main__":
    unittest.main()
