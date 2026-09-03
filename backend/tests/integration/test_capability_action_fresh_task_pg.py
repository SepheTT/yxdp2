from __future__ import annotations

import copy
import asyncio
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

from app.api.v1.chat import api_create_fresh_dedicated_skill_task, api_send_message
from app.core.database import execute, fetch_all, fetch_one, get_conn
from app.schemas.auth import CurrentUser
from app.schemas.chat import CreateFreshDedicatedSkillTaskRequest, SendMessageRequest
from app.services.knowledge_item_service import utc_now_iso
from backend.tests.support.pg_temp_schema import (
    set_up_temp_pg_schema,
    tear_down_temp_pg_schema,
)


TARGET = {
    "kind": "pinned_skill_chat",
    "fresh_task_endpoint": "/api/v1/chat/pinned-sessions/fresh",
    "product_entry": "/skills/skill-ppt/chat",
}


class FreshDedicatedSkillTaskPgTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        set_up_temp_pg_schema(cls, prefix="test_capability_fresh_task")

    @classmethod
    def tearDownClass(cls) -> None:
        tear_down_temp_pg_schema(cls)

    def setUp(self) -> None:
        self.actor = CurrentUser(
            user_id="user-1",
            role="admin",
            display_name="Admin",
            auth_method="test",
        )
        self._action_patcher = patch(
            "app.api.v1.chat._resolve_fresh_dedicated_action",
            return_value=(
                {"skill_id": "skill-ppt", "skill_name": "Presentation Skill"},
                {"skill_version_id": "version-ppt", "is_published": True},
                {"action": "dedicated", "target": copy.deepcopy(TARGET)},
            ),
        )
        self._parent_patcher = patch(
            "app.api.v1.chat._load_parent_handoff_snapshot",
            return_value=self._parent_snapshot(),
        )
        self._scope_patcher = patch(
            "app.api.v1.chat._validate_fresh_dedicated_scope",
            return_value=[
                {"file_id": "file-1", "original_name": "upload.pptx"},
                {"file_id": "file-2", "original_name": "reference.pdf"},
            ],
        )
        self._action_mock = self._action_patcher.start()
        self._parent_mock = self._parent_patcher.start()
        self._scope_mock = self._scope_patcher.start()
        now = utc_now_iso()
        with get_conn() as conn:
            execute(
                conn,
                """INSERT INTO chat_sessions(
                       session_id,title,user_id,status,session_type,pinned_skill_id,
                       message_count,created_at,updated_at
                   ) VALUES('old-session','Old task','user-1','active','pinned_skill',
                            'skill-ppt',1,%s,%s)""",
                (now, now),
            )
            execute(
                conn,
                """INSERT INTO chat_messages(
                       message_id,session_id,seq,role,message_type,content,
                       artifact_json,created_at
                   ) VALUES('old-message','old-session',1,'assistant','text','old output',
                            '{"artifact_ids":["old-artifact"]}',%s)""",
                (now,),
            )
            conn.commit()

    def tearDown(self) -> None:
        with get_conn() as conn:
            for table in ("mcp_audit_log", "chat_messages", "chat_sessions"):
                execute(conn, f"DELETE FROM {table}")
            conn.commit()
        self._scope_patcher.stop()
        self._parent_patcher.stop()
        self._action_patcher.stop()

    def _request(
        self,
        *,
        client_request_id: str = "request-1",
        archive_existing_active: bool = False,
    ) -> CreateFreshDedicatedSkillTaskRequest:
        return CreateFreshDedicatedSkillTaskRequest(
            skill_id="skill-ppt",
            skill_version_id="version-ppt",
            client_request_id=client_request_id,
            original_request="Build the requested presentation.",
            file_ids=["file-1"],
            referenced_file_ids=["file-2"],
            selected_document_ids=["doc-1"],
            selected_collection_ids=["collection-1"],
            parent_run_id="parent-run",
            parent_session_id="parent-session",
            validated_target=copy.deepcopy(TARGET),
            archive_existing_active=archive_existing_active,
        )

    def _parent_snapshot(self) -> dict:
        return {
            "original_request": "Build the requested presentation.",
            "file_ids": ["file-1"],
            "referenced_file_ids": ["file-2"],
            "selected_document_ids": ["doc-1"],
            "selected_collection_ids": ["collection-1"],
        }

    def _call(self, req: CreateFreshDedicatedSkillTaskRequest) -> dict:
        return api_create_fresh_dedicated_skill_task(req, self.actor)

    def test_archive_requires_explicit_confirmation_and_preserves_old_history(self) -> None:
        with self.assertRaises(HTTPException) as caught:
            self._call(self._request())
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(caught.exception.detail, "dedicated_active_task_archive_confirmation_required")

        created = self._call(self._request(archive_existing_active=True))
        self.assertFalse(created["replayed"])
        self.assertNotEqual(created["session_id"], "old-session")
        self.assertEqual(created["session"]["session_type"], "pinned_skill")
        self.assertEqual(created["session"]["message_count"], 0)
        self.assertEqual(created["first_turn"]["requestedSkillVersionId"], "version-ppt")
        self.assertEqual(created["first_turn"]["selectedDocumentIds"], ["doc-1"])
        self.assertEqual(created["first_turn"]["selectedCollectionIds"], ["collection-1"])
        self.assertEqual(created["first_turn"]["files"][0]["fileId"], "file-1")
        self.assertEqual(created["first_turn"]["referencedFiles"][0]["fileId"], "file-2")
        self.assertIn("existing_active_task_archived_history_preserved", created["warnings"])

        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, "SELECT status FROM chat_sessions WHERE session_id='old-session'")["status"], "archived")
            self.assertEqual(fetch_one(conn, "SELECT COUNT(*) AS n FROM chat_messages WHERE session_id='old-session'")["n"], 1)
            self.assertEqual(fetch_one(conn, "SELECT COUNT(*) AS n FROM chat_messages WHERE session_id=%s", (created["session_id"],))["n"], 0)
            self.assertEqual(fetch_one(conn, "SELECT COUNT(*) AS n FROM general_runs")["n"], 0)

    def test_replay_returns_same_session_and_never_duplicates_first_turn(self) -> None:
        first = self._call(self._request(archive_existing_active=True))
        replay = self._call(self._request(archive_existing_active=False))
        self.assertEqual(first["session_id"], replay["session_id"])
        self.assertTrue(replay["replayed"])
        self.assertEqual(first["first_turn"]["submissionId"], replay["first_turn"]["submissionId"])
        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, "SELECT COUNT(*) AS n FROM chat_sessions WHERE pinned_skill_id='skill-ppt'")["n"], 2)
            self.assertEqual(fetch_one(conn, "SELECT COUNT(*) AS n FROM mcp_audit_log")["n"], 1)

    def test_first_turn_refresh_inserts_one_user_message_and_starts_one_handler(self) -> None:
        self._parent_mock.return_value = {
            "original_request": "Build the requested presentation.",
            "file_ids": [],
            "referenced_file_ids": [],
            "selected_document_ids": [],
            "selected_collection_ids": [],
        }
        self._scope_mock.return_value = []
        create_req = self._request(
            client_request_id="first-turn-1",
            archive_existing_active=True,
        )
        create_req.file_ids = []
        create_req.referenced_file_ids = []
        create_req.selected_document_ids = []
        create_req.selected_collection_ids = []
        created = self._call(create_req)
        first_turn = created["first_turn"]
        send_req = SendMessageRequest(
            content=first_turn["content"],
            client_message_id=first_turn["submissionId"],
            requested_skill_id=first_turn["requestedSkillId"],
            requested_skill_version_id=first_turn["requestedSkillVersionId"],
        )
        calls: list[dict] = []

        async def fake_handler(**kwargs):
            calls.append(kwargs)
            yield '0:"ok"\n'

        async def execute_twice() -> None:
            request = Request({"type": "http", "method": "POST", "path": "/", "headers": []})
            first = await api_send_message(created["session_id"], send_req, request, self.actor)
            _ = [chunk async for chunk in first.body_iterator]
            second = await api_send_message(created["session_id"], send_req, request, self.actor)
            _ = [chunk async for chunk in second.body_iterator]

        with patch("app.api.v1.chat._handle_pinned_skill_turn", side_effect=fake_handler):
            asyncio.run(execute_twice())

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["requested_skill_version_id"], "version-ppt")
        with get_conn() as conn:
            self.assertEqual(
                fetch_one(
                    conn,
                    "SELECT COUNT(*) AS n FROM chat_messages WHERE session_id=%s AND role='user'",
                    (created["session_id"],),
                )["n"],
                1,
            )
            self.assertEqual(fetch_one(conn, "SELECT COUNT(*) AS n FROM general_runs")["n"], 0)

    def test_concurrent_double_click_creates_one_new_session(self) -> None:
        req = self._request(client_request_id="concurrent-1", archive_existing_active=True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _index: self._call(req), range(2)))
        self.assertEqual(len({row["session_id"] for row in results}), 1)
        self.assertEqual(sorted(row["replayed"] for row in results), [False, True])
        with get_conn() as conn:
            rows = fetch_all(
                conn,
                "SELECT session_id FROM chat_sessions WHERE pinned_skill_id='skill-ppt' AND session_id<>'old-session'",
            )
            self.assertEqual(len(rows), 1)

    def test_request_contract_rejects_parent_result_fields(self) -> None:
        payload = self._request().model_dump()
        for field in (
            "parent_answer",
            "parent_receipt",
            "parent_citation",
            "parent_grounding",
            "old_child_output",
        ):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                CreateFreshDedicatedSkillTaskRequest(**payload, **{field: "forbidden"})

    def test_target_and_parent_snapshot_are_revalidated(self) -> None:
        stale = self._request(archive_existing_active=True)
        stale.validated_target = {"kind": "pinned_skill_chat", "product_entry": "/wrong"}
        with self.assertRaises(HTTPException) as target_error:
            self._call(stale)
        self.assertEqual(target_error.exception.detail, "dedicated_target_stale")

        with patch(
            "app.api.v1.chat._resolve_fresh_dedicated_action",
            return_value=(
                {"skill_id": "skill-ppt", "skill_name": "Presentation Skill"},
                {"skill_version_id": "version-ppt", "is_published": True},
                {"action": "dedicated", "target": copy.deepcopy(TARGET)},
            ),
        ), patch(
            "app.api.v1.chat._load_parent_handoff_snapshot",
            return_value={**self._parent_snapshot(), "original_request": "different"},
        ):
            with self.assertRaises(HTTPException) as parent_error:
                api_create_fresh_dedicated_skill_task(
                    self._request(archive_existing_active=True), self.actor
                )
        self.assertEqual(parent_error.exception.detail, "dedicated_parent_handoff_mismatch")


if __name__ == "__main__":
    unittest.main()
