from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _mock_member():
    from app.schemas.auth import CurrentUser

    return CurrentUser(
        user_id="member-1",
        role="member",
        display_name="Member",
        auth_method="test",
        department="pharmacy",
        is_department_head=False,
    )


RECORD_VERSION = {
    "skill_version_id": "v-record",
    "runtime_mode": "deep_agent",
    "input_schema_json": json.dumps({
        "fields": [
            {"key": "encounter", "type": "encounter", "required": True},
            {"key": "focus_scope", "type": "textarea", "required": False},
        ]
    }),
    "skill_config_json": "{}",
}


class _ConversationApiBase(unittest.TestCase):
    def setUp(self):
        from app.api.v1.skill_conversations import router

        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/v1")
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.mock_conn = object()
        from app.api.deps import get_current_user, get_db

        self.app.dependency_overrides[get_db] = lambda: self.mock_conn
        self.app.dependency_overrides[get_current_user] = _mock_member

    def tearDown(self):
        self.app.dependency_overrides.clear()

    def _target(self, version=None, can_run=True):
        return {
            "skill": {"skill_id": "s-record", "skill_name": "入院药学评估"},
            "version": version or RECORD_VERSION,
            "can_run": can_run,
            "reason": None if can_run else "skill_not_runnable",
        }


class TestConversationTurn(_ConversationApiBase):
    @patch("app.services.skill_conversation_service.resolve_public_run_target")
    def test_record_skill_requires_a_bound_record(self, mock_target):
        mock_target.return_value = self._target()

        resp = self.client.post("/api/v1/skill-conversations/turns", json={
            "skill_id": "s-record",
            "content": "本次关注出血风险",
        })

        self.assertEqual(resp.status_code, 422)
        self.assertEqual(resp.json()["detail"]["error"], "record_binding_required")

    @patch("app.services.skill_conversation_service.create_general_task")
    @patch("app.services.skill_conversation_service.resolve_public_run_target")
    def test_turn_binds_record_and_primary_text_then_queues(self, mock_target, mock_create):
        mock_target.return_value = self._target()
        mock_create.return_value = {"run_id": "run-turn-1", "status": "queued"}

        resp = self.client.post("/api/v1/skill-conversations/turns", json={
            "skill_id": "s-record",
            "skill_version_id": "v-record",
            "encounter_id": "e1",
            "version_id": "pv1",
            "content": "本次关注出血风险",
        })

        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()["data"]
        self.assertEqual(data["run_id"], "run-turn-1")
        payload = mock_create.call_args.args[1]
        self.assertEqual(payload["general_input"]["encounter"], {"encounter_id": "e1", "version_id": "pv1"})
        self.assertEqual(payload["general_input"]["focus_scope"], "本次关注出血风险")
        self.assertEqual(payload["options"]["_source"], "skill_conversation")
        self.assertEqual(payload["options"]["skill_conversation_content"], "本次关注出血风险")
        self.assertIn(":s-record:e1:pv1", payload["options"]["skill_conversation_key"])
        self.assertEqual(mock_create.call_args.kwargs["skill_version_id"], "v-record")

    @patch("app.services.skill_conversation_service.resolve_public_run_target")
    def test_disabled_conversation_entry_is_refused(self, mock_target):
        version = {**RECORD_VERSION, "skill_config_json": json.dumps({"conversation_entry": {"enabled": False}})}
        mock_target.return_value = self._target(version=version)

        resp = self.client.post("/api/v1/skill-conversations/turns", json={
            "skill_id": "s-record", "encounter_id": "e1", "version_id": "pv1", "content": "问",
        })

        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["detail"]["error"], "conversation_entry_disabled")


class TestConversationHistory(_ConversationApiBase):
    @patch("app.services.hospital_summary_report.fetch_one")
    @patch("app.services.run_report_service.fetch_all")
    @patch("app.services.skill_conversation_service.fetch_all")
    def test_history_reads_the_conversation_key_in_order(self, mock_fetch_all, mock_material, mock_run):
        turn = {
            "run_id": "run-turn-1",
            "status": "success",
            "question": "本次关注出血风险",
            "conclusion": "未见明显问题",
            "saved": False,
            "error": "",
            "created_at": "2026-11-10T01:00:00Z",
            "ended_at": "2026-11-10T01:03:00Z",
        }
        material = {"run_id": "run-turn-1", "output": "病历分析报告\n未见明显问题",
                    "author_result_json": None, "agent_trace_json": None, "trace_json": None}
        mock_fetch_all.return_value = [turn]
        mock_material.return_value = [material]
        mock_run.return_value = {**material, "user_id": "u1", "output_object_json": None}

        resp = self.client.get(
            "/api/v1/skill-conversations/turns?skill_id=s-record&encounter_id=e1&version_id=pv1"
        )

        self.assertEqual(resp.status_code, 200, resp.text)
        items = resp.json()["data"]["items"]
        self.assertEqual(items[0]["run_id"], "run-turn-1")
        self.assertEqual(items[0]["conclusion"], "未见明显问题")
        # 没有逐条出处的运行照常显示原文，并写明没有出处可展开
        self.assertTrue(items[0]["report"].startswith("病历分析报告\n未见明显问题"))
        self.assertIn("没有逐条出处", items[0]["report"])
        self.assertFalse(items[0]["saved"])
        self.assertEqual(items[0]["error"], "")
        params = mock_fetch_all.call_args.args[2]
        self.assertEqual(params[1], "s-record")
        self.assertIn(":s-record:e1:pv1", params[2])


if __name__ == "__main__":
    unittest.main()
