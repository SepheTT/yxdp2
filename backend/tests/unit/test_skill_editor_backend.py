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


# ─── api_list_models endpoint test ───────────────────────────────────


# ─── api_update_skill endpoint test ──────────────────────────────────


# ─── Rate limiter tests ──────────────────────────────────────────────


# ─── GET /sandbox/runs/latest tests ──────────────────────────────────


if __name__ == "__main__":
    unittest.main()
