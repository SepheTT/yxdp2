"""Tests for Skill Editor backend: model config extraction, system prompt priority,
publish_version sandbox skip for general_flexible, and skill_test API endpoints."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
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
        self.assertEqual(result, "Logic notes prompt")

    def test_empty_logic_notes_falls_through(self):
        version = {
            "logic_notes": "   ",
            "clinical_intent": "Clinical intent used",
        }
        result = self._fn(version)
        self.assertEqual(result, "Clinical intent used")

    def test_none_logic_notes_falls_through(self):
        version = {
            "logic_notes": None,
            "clinical_intent": "Intent here",
        }
        result = self._fn(version)
        self.assertEqual(result, "Intent here")

    def test_fallback_to_default(self):
        result = self._fn({})
        self.assertEqual(result, "You are a helpful assistant.")

    @patch("app.services.general_task_service._read_skill_md_safe")
    def test_skill_md_path_used_when_no_logic_notes(self, mock_read):
        mock_read.return_value = "Markdown content"
        version = {"skill_md_path": "/path/to/skill.md"}
        result = self._fn(version)
        self.assertEqual(result, "Markdown content")
        mock_read.assert_called_once_with("/path/to/skill.md")


# ─── publish_version sandbox skip tests ──────────────────────────────

class TestPublishVersionGeneralFlexible(unittest.TestCase):
    """Test that general_flexible skills skip sandbox requirement in publish_version."""

    @patch("app.services.skill_service.utc_now_iso", return_value="2026-01-01T00:00:00Z")
    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service.fetch_one")
    def test_general_flexible_skips_sandbox(self, mock_fetch_one, mock_execute, _mock_now):
        """general_flexible skill should publish without sandbox run."""
        from app.services.skill_service import publish_version

        call_count = [0]

        def side_effect(conn, sql, params=()):
            call_count[0] += 1
            sql_lower = sql.strip().lower()
            # First call: version lookup
            if "from skill_versions" in sql_lower and call_count[0] == 1:
                return {
                    "validation_result": "ok",
                    "clinical_intent": "test",
                    "rule_templates_json": "[]",
                    "input_schema_json": "{}",
                }
            # Second call: execution_profile lookup
            if "execution_profile" in sql_lower:
                return {"execution_profile": "general_flexible"}
            # KB binding count
            if "skill_kb_bindings" in sql_lower:
                return {"cnt": 0}
            return None

        mock_fetch_one.side_effect = side_effect
        mock_conn = MagicMock()

        warnings = publish_version(mock_conn, "skill-1", "v-1", "release note")
        self.assertIsInstance(warnings, list)

        # Verify sandbox_runs was never queried
        sandbox_calls = [
            c for c in mock_fetch_one.call_args_list
            if "sandbox_runs" in str(c)
        ]
        self.assertEqual(len(sandbox_calls), 0, "sandbox_runs should not be queried for general_flexible")

    @patch("app.services.skill_service.utc_now_iso", return_value="2026-01-01T00:00:00Z")
    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service.fetch_one")
    def test_non_general_requires_sandbox(self, mock_fetch_one, mock_execute, _mock_now):
        """Non-general skill without sandbox should raise."""
        from app.services.skill_service import publish_version

        call_count = [0]

        def side_effect(conn, sql, params=()):
            call_count[0] += 1
            sql_lower = sql.strip().lower()
            if "from skill_versions" in sql_lower and call_count[0] == 1:
                return {
                    "validation_result": "ok",
                    "clinical_intent": "test",
                    "rule_templates_json": "[]",
                    "input_schema_json": "{}",
                }
            if "execution_profile" in sql_lower:
                return {"execution_profile": "medical_review"}
            if "sandbox_runs" in sql_lower:
                return None  # No sandbox run
            return None

        mock_fetch_one.side_effect = side_effect
        mock_conn = MagicMock()

        with self.assertRaises(ValueError) as ctx:
            publish_version(mock_conn, "skill-1", "v-1", "release note")
        self.assertIn("sandbox", str(ctx.exception).lower())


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


# ─── api_list_models endpoint test ───────────────────────────────────

class TestApiListModels(unittest.TestCase):
    """Test GET /skills/models endpoint."""

    def _make_client(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.api.v1.skill_test import router

        app = FastAPI()
        app.include_router(router)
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

        app = FastAPI()
        app.include_router(router)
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


if __name__ == "__main__":
    unittest.main()
