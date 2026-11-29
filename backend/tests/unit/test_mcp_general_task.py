"""MCP general task tests — AC 12, 21, 22, 23."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch, ANY

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestGeneralTaskAutoMatch(unittest.TestCase):
    """AC 12, 21-23: auto-match skill when skill_id not provided."""

    # AC 12: MCP run_general_task without skill_id + available general skill → auto-match
    @patch("app.services.general_task_service._run_task")
    @patch("app.services.general_task_service._EXECUTOR")
    @patch("app.services.general_task_service.execute")
    @patch("app.services.general_task_service.fetch_one")
    @patch("app.services.general_task_service._resolve_general_skill", return_value=("sk1", "auto_keyword"))
    def test_ac12_auto_match_success(self, mock_resolve, mock_fetch_one, mock_execute, mock_executor, mock_run):
        from app.services.general_task_service import create_general_task

        conn = MagicMock()

        # Gate 1-5 queries (no longer need _resolve_general_skill fetch_one)
        mock_fetch_one.side_effect = [
            # Gate 1: skill exists
            {"skill_id": "sk1", "execution_profile": "general_flexible",
             "status": "published", "skill_name": "Test Skill"},
            # Gate 4: installed
            {"install_id": "i1"},
            # Gate 5: published version
            {"skill_version_id": "sv1", "clinical_intent": "test", "skill_md_path": None},
        ]

        result = create_general_task(conn, {"input_text": "summarize this"})
        self.assertEqual(result["status"], "queued")
        self.assertIn("run_id", result)

    # AC 21: HTTP POST without skill_id + available skill → success
    # (Same as AC12 — service layer is unified)
    @patch("app.services.general_task_service._run_task")
    @patch("app.services.general_task_service._EXECUTOR")
    @patch("app.services.general_task_service.execute")
    @patch("app.services.general_task_service.fetch_one")
    @patch("app.services.general_task_service._resolve_general_skill", return_value=("sk1", "auto_single"))
    def test_ac21_http_auto_match(self, mock_resolve, mock_fetch_one, mock_execute, mock_executor, mock_run):
        from app.services.general_task_service import create_general_task

        conn = MagicMock()
        mock_fetch_one.side_effect = [
            {"skill_id": "sk1", "execution_profile": "general_flexible",
             "status": "published", "skill_name": "Test"},
            {"install_id": "i1"},
            {"skill_version_id": "sv1", "clinical_intent": "test", "skill_md_path": None},
        ]

        # Simulate HTTP request (payload from model_dump with skill_id=None)
        payload = {"skill_id": None, "input_text": "test", "input_files": [], "options": {}}
        result = create_general_task(conn, payload)
        self.assertEqual(result["status"], "queued")

    # AC 22: HTTP POST without skill_id + no available skill → NO_MATCHING_SKILL
    @patch("app.services.general_task_service._resolve_general_skill", return_value=(None, "auto"))
    def test_ac22_no_matching_skill(self, mock_resolve):
        from app.services.general_task_service import create_general_task

        conn = MagicMock()

        with self.assertRaises(ValueError) as ctx:
            create_general_task(conn, {"input_text": "test"})
        self.assertIn("NO_MATCHING_SKILL", str(ctx.exception))

    # AC 23: MCP and HTTP get same match semantics (consistency)
    @patch("app.services.general_task_service._run_task")
    @patch("app.services.general_task_service._EXECUTOR")
    @patch("app.services.general_task_service.execute")
    @patch("app.services.general_task_service.fetch_one")
    @patch("app.services.general_task_service._resolve_general_skill", return_value=("sk1", "auto_keyword"))
    def test_ac23_mcp_http_consistency(self, mock_resolve, mock_fetch_one, mock_execute, mock_executor, mock_run):
        """Both MCP (no skill_id key) and HTTP (skill_id=None) go through same path."""
        from app.services.general_task_service import create_general_task

        conn = MagicMock()

        def reset_mocks():
            mock_fetch_one.reset_mock()
            mock_fetch_one.side_effect = [
                {"skill_id": "sk1", "execution_profile": "general_flexible",
                 "status": "published", "skill_name": "Test"},
                {"install_id": "i1"},
                {"skill_version_id": "sv1", "clinical_intent": "test", "skill_md_path": None},
            ]

        # MCP-style: no skill_id in payload
        reset_mocks()
        r1 = create_general_task(conn, {"input_text": "test"})

        # HTTP-style: skill_id=None in payload
        reset_mocks()
        r2 = create_general_task(conn, {"skill_id": None, "input_text": "test"})

        # Both succeed
        self.assertEqual(r1["status"], "queued")
        self.assertEqual(r2["status"], "queued")


class TestServiceErrorMapping(unittest.TestCase):
    """_map_service_error produces stable enum error_code, not raw message."""

    def test_no_matching_skill(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("NO_MATCHING_SKILL"))
        self.assertEqual(err.error_code, "NO_MATCHING_SKILL")
        self.assertEqual(err.result_status, "error")

    def test_skill_not_found_with_dynamic_id(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("skill not found: sk-abc-123"))
        self.assertEqual(err.error_code, "SKILL_NOT_FOUND")
        # Original message preserved for debugging
        self.assertIn("sk-abc-123", str(err))

    def test_skill_not_published(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("skill is not published"))
        self.assertEqual(err.error_code, "SKILL_NOT_PUBLISHED")

    def test_skill_not_installed(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("skill not installed"))
        self.assertEqual(err.error_code, "SKILL_NOT_INSTALLED")

    def test_skill_no_version(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("skill has no published version"))
        self.assertEqual(err.error_code, "SKILL_NO_VERSION")

    def test_profile_mismatch(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("skill is not a general_flexible skill"))
        self.assertEqual(err.error_code, "SKILL_PROFILE_MISMATCH")

    def test_unknown_error_fallback(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("something completely unexpected"))
        self.assertEqual(err.error_code, "BUSINESS_ERROR")
        # Original message NOT exposed to client
        self.assertNotIn("completely unexpected", str(err))
        self.assertEqual(str(err), "Business rule violation")

    # review_service mappings
    def test_review_types_empty(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("review_types cannot be empty"))
        self.assertEqual(err.error_code, "REVIEW_TYPES_EMPTY")

    def test_unsupported_review_types(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("unsupported review_types: ['foo']"))
        self.assertEqual(err.error_code, "REVIEW_TYPES_UNSUPPORTED")

    def test_file_not_found(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("file_id not found: f-123"))
        self.assertEqual(err.error_code, "FILE_NOT_FOUND")

    def test_selected_skills_not_found(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("selected_skill_ids not found: ['sk1']"))
        self.assertEqual(err.error_code, "SELECTED_SKILLS_NOT_FOUND")

    def test_selected_skills_no_version(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("selected skills have no published version: ['sk1']"))
        self.assertEqual(err.error_code, "SELECTED_SKILLS_NO_VERSION")

    def test_selected_skills_incompatible(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("selected skills not compatible with review_types: x"))
        self.assertEqual(err.error_code, "SELECTED_SKILLS_INCOMPATIBLE")

    def test_run_not_found(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("run not found"))
        self.assertEqual(err.error_code, "RUN_NOT_FOUND")

    def test_general_skill_wrong_endpoint(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("通用技能应通过 POST /api/v1/general-tasks 执行，不支持 POST /reviews"))
        self.assertEqual(err.error_code, "GENERAL_SKILL_WRONG_ENDPOINT")

    def test_execution_profile_conflict_real_message(self):
        """Real message from review_service has prefix before the mapped substring."""
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("所有生效技能的 execution_profile 必须一致"))
        self.assertEqual(err.error_code, "EXECUTION_PROFILE_CONFLICT")


class TestGeneralTaskErrorPropagation(unittest.TestCase):
    """E2E: business ValueError from service → stable error_code via _map_service_error."""

    @patch("app.mcp.tools.write_audit_log_safe")
    @patch("app.mcp.tools._get_conn")
    @patch("app.mcp.tools.check_tool_gate", return_value=None)
    @patch("app.mcp.tools.resolve_identity")
    @patch("app.services.general_task_service._resolve_general_skill", return_value=(None, "auto"))
    def test_no_matching_skill_preserved(self, mock_resolve_skill, mock_resolve, mock_gate, mock_conn, mock_audit):
        """run_general_task with no matching skill → error_code=NO_MATCHING_SKILL."""
        import asyncio
        import json
        from app.mcp.tools import mcp_meta_var, _map_service_error

        from app.mcp.identity import McpIdentity

        mock_resolve.return_value = McpIdentity(
            binding_id="b1", im_platform="feishu", im_user_id="u1",
            platform_user_id="p1", role="member", display_name="Test",
            im_subject="feishu:u1",
        )
        mock_conn.return_value = MagicMock()

        mcp_meta_var.set({
            "im_platform": "feishu", "im_user_id": "u1",
            "source_skill": "general-task", "tool_name": "run_general_task",
        })

        from app.mcp.tools import mcp_tool_wrapper

        @mcp_tool_wrapper("run_general_task")
        def test_tool(conn, identity, **kwargs):
            from app.services.general_task_service import create_general_task
            try:
                return create_general_task(conn, {"input_text": "test"})
            except ValueError as e:
                raise _map_service_error(e)

        with self.assertRaises(ValueError) as ctx:
            asyncio.run(test_tool())

        err = json.loads(str(ctx.exception))
        self.assertEqual(err["error_code"], "NO_MATCHING_SKILL")
        self.assertEqual(err["rpc_code"], -32002)
        self.assertTrue(err["_mcp_error"])


class TestMcpRunGeneralTaskNameResolver(unittest.TestCase):
    def test_name_resolver_reuses_policy_backed_general_skill_list(self):
        source = (Path(__file__).resolve().parents[2] / "app" / "mcp" / "tools.py").read_text(encoding="utf-8")
        start = source.index("def run_general_task(")
        end = source.index('@mcp.tool(\n        name="get_general_task_status"', start)
        block = source[start:end]
        self.assertIn("list_general_skills(", block)
        self.assertNotIn("LEFT JOIN skill_installs", block)


class TestMcpGeneralTaskStatus(unittest.TestCase):
    def test_authorized_status_uses_the_same_platform_identity_for_readback(self):
        import asyncio

        from app.mcp.identity import McpIdentity
        from app.mcp.tools import mcp_meta_var, register_tools
        from tests.unit.test_mcp_upload_file import _FakeMCP

        mcp = _FakeMCP()
        register_tools(mcp)
        actor = McpIdentity('binding', 'feishu', 'im-user', 'platform-user', 'member', None, 'feishu:im-user')
        conn = MagicMock()
        with patch('app.mcp.tools._get_conn', return_value=conn), \
             patch('app.mcp.tools.resolve_identity', return_value=actor), \
             patch('app.mcp.tools.check_tool_gate', return_value=None), \
             patch('app.mcp.tools.write_audit_log_safe'), patch('app.core.database.get_pool'), \
             patch('app.services.object_access_policy.check_object_read_access', return_value=None) as access, \
             patch('app.services.general_task_service.get_general_task', return_value={
                 'status': 'success', 'output': '离线结果', 'options': {'_workspace_material_binding': {'private': {}}},
             }) as read:
            token = mcp_meta_var.set({'im_platform': 'feishu', 'im_user_id': 'im-user',
                                      'source_skill': 'general-task', 'tool_name': 'get_general_task_status'})
            try:
                result = asyncio.run(mcp.tools['get_general_task_status'](run_id='run'))
            finally:
                mcp_meta_var.reset(token)
        self.assertEqual(access.call_args.kwargs['user_id'], actor.platform_user_id)
        read.assert_called_once_with(conn, 'run', reader_user_id=actor.platform_user_id)
        self.assertEqual(result, {'status': 'success', 'output': '离线结果', 'options': {}})


if __name__ == "__main__":
    unittest.main()
