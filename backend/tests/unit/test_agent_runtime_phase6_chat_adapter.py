from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import inspect
import json
import unittest
from unittest.mock import ANY, MagicMock, patch

from fastapi import HTTPException

from app.services.agent_runtime_chat_adapter import progress_events
from app.schemas.chat import SendMessageRequest


class AgentRuntimePhase6ChatAdapterTests(unittest.TestCase):
    @staticmethod
    def _conn_context() -> tuple[MagicMock, MagicMock]:
        conn = MagicMock()
        context = MagicMock()
        context.__enter__.return_value = conn
        context.__exit__.return_value = False
        return conn, context

    def test_native_selection_request_rejects_unbound_or_mixed_targets_with_422(self) -> None:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.services.agent_runtime_chat_adapter import AgentChatAdapterError, accept_turn

        app = FastAPI()
        @app.post("/messages")
        def send(req: SendMessageRequest):
            return {"decision": req.capability_selection_decision}

        valid = {"content": "都不用，直接处理", "capability_selection_decision": "native", "selection_source_turn_id": "origin"}
        client = TestClient(app)
        self.assertEqual(client.post("/messages", json=valid).status_code, 200)
        for override in ({"selection_source_turn_id": None}, {"selection_source_turn_id": " "},
                         {"requested_skill_id": "skill-a"}, {"requested_skill_version_id": "v1"},
                         {"requested_skill_id": ""}, {"capability_selection_decision": "other"}):
            with self.subTest(override=override):
                self.assertEqual(client.post("/messages", json={**valid, **override}).status_code, 422)
        with self.assertRaises(AgentChatAdapterError) as invalid:
            accept_turn(object(), chat_session_id="s", runtime_session_id="r", client_message_id="native-without-origin",
                content="都不用", dispatch_context={}, capability_selection_decision="native")
        self.assertEqual(invalid.exception.status_code, 422)

    def test_runtime_terminal_error_projection_accepts_only_sanitized_codes(self) -> None:
        from app.services.agent_runtime_chat_adapter import _runtime_terminal_error_code

        self.assertEqual(
            "agent_model_stream_error",
            _runtime_terminal_error_code({"terminal_error_code": "agent_model_stream_error"}),
        )
        self.assertEqual(
            "",
            _runtime_terminal_error_code({"terminal_error_code": "unsafe error with secret=value"}),
        )
        for code in ("agent_review_output_truncated", "agent_review_incomplete:invalid_main_response"):
            self.assertEqual(code, _runtime_terminal_error_code({"terminal_error_code": code}))

    def test_failed_host_reconciliation_targets_exact_attempt(self) -> None:
        from app.services.agent_runtime_chat_adapter import _reconcile_failed_host_run

        conn = MagicMock()
        with patch("app.services.agent_runtime_chat_adapter.execute") as execute:
            _reconcile_failed_host_run(
                conn,
                runtime_run_id="run-1",
                attempt_id="attempt-1",
                terminal_status="failed",
            )
        sql = " ".join(execute.call_args.args[1].split())
        self.assertIn("runtime_run_id=%s AND attempt_id=%s", sql)
        self.assertIn("state IN ('active','finalizing','lifecycle_blocked')", sql)
        self.assertEqual(execute.call_args.args[2][-2:], ("run-1", "attempt-1"))

        with patch("app.services.agent_runtime_chat_adapter.execute") as execute:
            _reconcile_failed_host_run(
                conn,
                runtime_run_id="run-1",
                attempt_id="attempt-1",
                terminal_status="success",
            )
        execute.assert_not_called()

    def test_create_session_is_pi_only_and_defaults_to_source_qa_with_wildcard(self) -> None:
        from app.api.v1.chat import api_create_session
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import CreateSessionRequest
        from types import SimpleNamespace

        conn, context = self._conn_context()
        session = {
            "session_id": "chat-pi-1",
            "runtime_kind": "pi_v1",
            "runtime_lifecycle_state": "open",
        }
        node = MagicMock()
        with patch("app.api.v1.chat.get_conn", return_value=context), patch(
            "app.api.v1.chat.get_settings", return_value=SimpleNamespace(
                source_qa_enabled=True, source_qa_default_enabled=True, source_qa_allowed_user_ids=("*",)),
        ), patch(
            "app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready",
            return_value="pi_v1",
        ), patch(
            "app.services.agent_runtime_chat_adapter.validate_pi_model",
        ) as validate_model, patch(
            "app.api.v1.chat.create_session", return_value=session,
        ) as create, patch(
            "app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding",
            return_value={"session_id": "runtime-pi-1"},
        ) as provision, patch(
            "app.services.agent_runtime_node_client.AgentRuntimeNodeClient",
            return_value=node,
        ):
            result = api_create_session(
                CreateSessionRequest(title="Pi", model_name="qualified-model"),
                CurrentUser("user-1", "member", "User", "debug", department="dept-1"),
            )

        self.assertEqual(result, session)
        self.assertEqual(result["source_qa_preferences"], {"default": "source-qa/v2"})
        validate_model.assert_called_once_with(conn, "qualified-model")
        self.assertEqual(create.call_args.kwargs["runtime_kind"], "pi_v1")
        self.assertEqual(create.call_args.kwargs["session_type"], "chat")
        provision.assert_called_once_with(
            chat_session_id="chat-pi-1",
            subject_user_id="user-1",
            department_id="dept-1",
            node=node,
        )
        node.close.assert_called_once_with()

    def test_create_knowledge_query_skips_agent_runtime_provisioning(self) -> None:
        from app.api.v1.chat import api_create_session
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import CreateSessionRequest

        conn, context = self._conn_context()
        session = {
            "session_id": "knowledge-1",
            "session_type": "knowledge_query",
            "runtime_kind": "legacy",
        }
        with patch("app.api.v1.chat.get_conn", return_value=context), patch(
            "app.api.v1.chat.create_session", return_value=session,
        ) as create, patch(
            "app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready",
        ) as require_runtime, patch(
            "app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding",
        ) as provision:
            result = api_create_session(
                CreateSessionRequest(title="查证", session_type="knowledge_query"),
                CurrentUser("user-1", "member", "User", "debug"),
            )

        self.assertEqual(result, session)
        create.assert_called_once_with(
            conn,
            user_id="user-1",
            title="查证",
            runtime_kind="legacy",
            session_type="knowledge_query",
        )
        require_runtime.assert_not_called()
        provision.assert_not_called()

    def test_create_session_contract_defaults_to_chat_and_rejects_knowledge_agent_options(self) -> None:
        from app.api.v1.chat import api_create_session
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import CreateSessionRequest
        from pydantic import ValidationError

        self.assertEqual(CreateSessionRequest().session_type, "chat")
        with self.assertRaises(ValidationError):
            CreateSessionRequest(session_type="mixed")
        user = CurrentUser("user-1", "member", "User", "debug")
        for request, detail in (
            (
                CreateSessionRequest(
                    session_type="knowledge_query",
                    default_skill_id="skill-1",
                ),
                "knowledge_query_default_skill_not_allowed",
            ),
            (
                CreateSessionRequest(
                    session_type="knowledge_query",
                    model_name="model-1",
                ),
                "knowledge_query_model_selection_not_allowed",
            ),
        ):
            with self.subTest(detail=detail), self.assertRaises(HTTPException) as raised:
                api_create_session(request, user)
            self.assertEqual(raised.exception.status_code, 422)
            self.assertEqual(raised.exception.detail, detail)

    def test_create_not_ready_has_zero_session_write(self) -> None:
        from app.api.v1.chat import api_create_session
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import CreateSessionRequest
        from app.services.agent_runtime_chat_adapter import AgentChatAdapterError

        with patch(
            "app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready",
            side_effect=AgentChatAdapterError("agent_default_runtime_not_ready", status_code=503),
        ), patch("app.api.v1.chat.create_session") as create:
            with self.assertRaises(HTTPException) as raised:
                api_create_session(
                    CreateSessionRequest(title="Pi"),
                    CurrentUser("user-1", "member", "User", "debug"),
                )
        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(raised.exception.detail, "agent_default_runtime_not_ready")
        create.assert_not_called()

    def test_history_activity_survives_node_progress_unavailability(self) -> None:
        from app.services.agent_runtime_chat_adapter import session_progress

        node = MagicMock()
        node.events.side_effect = RuntimeError("node unavailable")
        activity = {
            "contract_version": "pi_chat_activity/v1",
            "snapshot_seq": 4,
            "revision": "a" * 64,
            "run_status": "running",
            "actions": [],
            "summary": {"tool_calls": 0, "adopted_documents": 0, "verification": "pending"},
        }
        with patch(
            "app.services.agent_runtime_chat_adapter.fetch_all",
            return_value=[{
                "client_message_id": "client-1",
                "runtime_run_id": "run-1",
                "state": "running",
                "last_heartbeat_at": None,
            }],
        ), patch(
            "app.services.agent_runtime_chat_activity_service.project_pi_chat_activity",
            return_value=activity,
        ) as project:
            result = session_progress(
                MagicMock(), chat_session_id="chat-1", is_admin=True, node=node,
            )

        self.assertEqual(result["default-agent:client-1"]["activity"], activity)
        self.assertEqual(result["default-agent:client-1"]["events"], [])
        project.assert_called_once_with(
            ANY,
            run_id="run-1",
            run_status="running",
            is_admin=True,
        )

    def test_history_terminal_uses_persisted_product_outcome_when_node_is_down(self) -> None:
        from app.services.agent_runtime_chat_adapter import session_progress

        for status in ("success", "failed", "cancelled"):
            with self.subTest(status=status):
                node = MagicMock()
                node.events.side_effect = RuntimeError("node unavailable")
                run_id = f"run-{status}"
                client_id = f"client-{status}"
                activity = {
                    "contract_version": "pi_chat_activity/v1",
                    "snapshot_seq": 8,
                    "revision": "b" * 64,
                    "run_status": status,
                    "actions": [],
                    "summary": {"tool_calls": 0, "adopted_documents": 0, "verification": "pending"},
                }
                with patch(
                    "app.services.agent_runtime_chat_adapter.fetch_all",
                    return_value=[{
                        "client_message_id": client_id,
                        "runtime_run_id": run_id,
                        "state": "terminal",
                        "error_code": None if status == "success" else f"agent_run_{status}",
                        "last_heartbeat_at": None,
                    }],
                ), patch(
                    "app.services.agent_runtime_chat_adapter.fetch_one",
                    return_value={
                        "tool_result_json": json.dumps({
                            "contract_version": "pi_default_agent_terminal/v1",
                            "run_id": run_id,
                            "status": status,
                            "error_code": None if status == "success" else f"agent_run_{status}",
                        }),
                    },
                ), patch(
                    "app.services.agent_runtime_chat_activity_service.project_pi_chat_activity",
                    return_value=activity,
                ) as project:
                    result = session_progress(
                        MagicMock(), chat_session_id="chat-1", node=node,
                    )

                restored = result[f"default-agent:{client_id}"]
                self.assertEqual(restored["status"], status)
                self.assertEqual(restored["activity"]["run_status"], status)
                project.assert_called_once_with(
                    ANY,
                    run_id=run_id,
                    run_status=status,
                    is_admin=False,
                )

    def test_initial_provision_failure_archives_only_the_empty_session(self) -> None:
        from app.api.v1.chat import api_create_session
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import CreateSessionRequest

        _conn, context = self._conn_context()
        session = {
            "session_id": "chat-failed-1",
            "runtime_kind": "pi_v1",
            "runtime_lifecycle_state": "open",
        }
        node = MagicMock()
        with patch("app.api.v1.chat.get_conn", return_value=context), patch(
            "app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready",
            return_value="pi_v1",
        ), patch(
            "app.services.agent_runtime_chat_adapter.validate_pi_model",
        ), patch(
            "app.api.v1.chat.create_session", return_value=session,
        ), patch(
            "app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding",
            side_effect=RuntimeError("node unavailable"),
        ), patch(
            "app.services.agent_runtime_node_client.AgentRuntimeNodeClient",
            return_value=node,
        ), patch("app.api.v1.chat.execute") as execute:
            with self.assertRaises(HTTPException) as raised:
                api_create_session(
                    CreateSessionRequest(title="Pi"),
                    CurrentUser("user-1", "member", "User", "debug"),
                )

        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(raised.exception.detail, "agent_default_session_provision_failed")
        update_sql = " ".join(execute.call_args.args[1].split())
        self.assertIn("status='archived'", update_sql)
        self.assertIn("runtime_lifecycle_state='lifecycle_failed'", update_sql)
        self.assertIn("message_count=0", update_sql)
        self.assertEqual(execute.call_args.args[2][1], "chat-failed-1")
        node.close.assert_called_once_with()

    def test_non_pi_and_conflicting_ingress_reject_before_message_or_run_write(self) -> None:
        from app.api.v1.chat import api_send_message
        from app.schemas.auth import CurrentUser

        cases = (
            ({"runtime_kind": "legacy", "session_type": "knowledge_query"}, "knowledge_query_agent_handoff_required"),
            ({"runtime_kind": "legacy", "session_type": "chat"}, "legacy_default_agent_removed"),
            ({"runtime_kind": "legacy", "session_type": "scheduled_notify"}, "notification_session_user_send_forbidden"),
            ({
                "runtime_kind": "pi_v1", "session_type": "pinned_skill",
                "pinned_skill_id": "skill-1",
            }, "chat_session_runtime_unsupported"),
            ({
                "runtime_kind": "pi_v1", "session_type": "chat",
                "document_context_json": '{"context_type":"document_source_qa","source_document_id":"doc-1"}',
            }, "chat_session_runtime_unsupported"),
            ({
                "runtime_kind": "legacy", "session_type": "pinned_skill",
                "pinned_skill_id": "skill-1",
                "document_context_json": '{"context_type":"document_source_qa","source_document_id":"doc-1"}',
            }, "chat_session_runtime_unsupported"),
            ({"runtime_kind": "unknown", "session_type": "chat"}, "chat_session_runtime_unsupported"),
        )
        user = CurrentUser("user-1", "member", "User", "debug")
        for session, detail in cases:
            with self.subTest(detail=detail, session=session):
                _conn, context = self._conn_context()
                with patch("app.api.v1.chat.get_conn", return_value=context), patch(
                    "app.api.v1.chat._require_session_owner", return_value=session,
                ), patch(
                    "app.services.auth_service.get_user_by_id", return_value=None,
                ), patch("app.services.chat_composer_policy_service.require_composer_send_allowed"), patch("app.api.v1.chat._load_attachment_contents") as load, patch(
                    "app.api.v1.chat._accept_specialized_user_message",
                ) as accept, patch(
                    "app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding",
                ) as provision:
                    with self.assertRaises(HTTPException) as raised:
                        asyncio.run(api_send_message(
                            "chat-1",
                            SendMessageRequest(
                                content="must reject",
                                file_ids=["file-1"],
                                client_message_id="client-1",
                            ),
                            MagicMock(),
                            user,
                        ))
                self.assertEqual(raised.exception.status_code, 409)
                self.assertEqual(raised.exception.detail, detail)
                load.assert_not_called()
                accept.assert_not_called()
                provision.assert_not_called()

    @staticmethod
    async def _collect(stream):
        return [chunk async for chunk in stream]

    class _ConnectedRequest:
        async def is_disconnected(self) -> bool:
            return False

    def test_projection_error_streams_terminal_metadata_without_assistant_text(self) -> None:
        from app.api.v1.chat import _handle_pi_default_agent_turn

        node = MagicMock()
        with patch(
            "app.services.agent_runtime_node_client.AgentRuntimeNodeClient",
            return_value=node,
        ), patch(
            "app.services.agent_runtime_chat_adapter.dispatch_turn",
            side_effect=RuntimeError("completion unavailable"),
        ):
            chunks = asyncio.run(self._collect(_handle_pi_default_agent_turn(
                turn_id="turn-1",
                client_message_id="client-1",
                request=MagicMock(),
            )))

        self.assertFalse(any(chunk.startswith("0:") for chunk in chunks))
        self.assertTrue(any("agent_chat_projection_failed" in chunk for chunk in chunks))
        node.close.assert_called_once_with()

    def test_terminal_completion_gate_controls_sse_text_projection(self) -> None:
        from app.api.v1.chat import _handle_pi_default_agent_turn

        cases = (
            (
                {"status": "failed", "final_text": "", "safe_result": {
                    "contract_version": "pi_default_agent_terminal/v1",
                    "run_id": "run-1", "status": "failed",
                    "error_code": "agent_chat_completion_not_qualified",
                }},
                0,
            ),
            *(
                ({"status": "failed", "final_text": "", "safe_result": {
                    "contract_version": "pi_default_agent_terminal/v1",
                    "run_id": "run-1", "status": "failed", "error_code": code,
                }}, 0)
                for code in ("agent_review_output_truncated", "agent_review_incomplete:invalid_main_response")
            ),
            (
                {
                    "status": "success",
                    "final_text": "qualified host text",
                    "knowledge_grounding_message_id": "assistant-message-1",
                    "knowledge_grounding": {
                        "status": "used",
                        "scope": "skill_kb",
                        "sources": [{"source_ref": "source-1"}],
                    },
                    "safe_result": {
                        "contract_version": "pi_default_agent_terminal/v1",
                        "run_id": "run-1", "status": "success", "error_code": None,
                    },
                },
                1,
            ),
        )
        for projection, expected_text_deltas in cases:
            with self.subTest(status=projection["status"]):
                node = MagicMock()
                node.events.return_value = {"events": []}
                node.lookup_run.return_value = {
                    "run_id": "run-1",
                    "engine_state": "terminal",
                    "terminal_outcome": "succeeded",
                }
                with patch(
                    "app.services.agent_runtime_node_client.AgentRuntimeNodeClient",
                    return_value=node,
                ), patch(
                    "app.services.agent_runtime_chat_adapter.dispatch_turn",
                    return_value={"binding": {"runtime_run_id": "run-1"}, "node": {}},
                ), patch(
                    "app.services.agent_runtime_chat_adapter.project_terminal_turn",
                    return_value=projection,
                ), patch(
                    "app.services.agent_runtime_chat_activity_service.project_pi_chat_activity",
                    return_value=None,
                ), patch(
                    "app.api.v1.chat.get_conn", return_value=self._conn_context()[1],
                ), patch(
                    "app.api.v1.chat._attach_capability_selection_events",
                ):
                    chunks = asyncio.run(self._collect(_handle_pi_default_agent_turn(
                        turn_id="turn-1",
                        client_message_id="client-1",
                        request=self._ConnectedRequest(),
                    )))
                self.assertEqual(
                    sum(chunk.startswith("0:") for chunk in chunks),
                    expected_text_deltas,
                )
                grounding_chunks = [
                    chunk for chunk in chunks
                    if chunk.startswith("2:") and '"type": "knowledge_grounding"' in chunk
                ]
                self.assertEqual(len(grounding_chunks), 1 if projection["status"] == "success" else 0)
                serialized_stream = "".join(chunks)
                if str(projection["safe_result"].get("error_code") or "").startswith("agent_review_"):
                    self.assertIn(projection["safe_result"]["error_code"], serialized_stream)
                self.assertNotIn("final_message_ref", serialized_stream)
                self.assertNotIn("finalization_receipt_id", serialized_stream)
                self.assertNotIn("completion_receipt_id", serialized_stream)
                if projection["status"] == "success":
                    tool_call_index = next(i for i, chunk in enumerate(chunks) if chunk.startswith("9:"))
                    text_index = next(i for i, chunk in enumerate(chunks) if chunk.startswith("0:"))
                    grounding_index = chunks.index(grounding_chunks[0])
                    result_index = next(i for i, chunk in enumerate(chunks) if chunk.startswith("a:"))
                    finish_index = next(i for i, chunk in enumerate(chunks) if chunk.startswith("d:"))
                    self.assertLess(tool_call_index, result_index)
                    self.assertLess(result_index, text_index)
                    self.assertLess(text_index, grounding_index)
                    self.assertLess(grounding_index, finish_index)
                    self.assertIn("qualified host text", chunks[text_index])
                    self.assertIn("assistant-message-1", grounding_chunks[0])
                    self.assertIn('\\"status\\":\\"success\\"', chunks[result_index])

    def test_pi_retry_replays_before_loading_deleted_attachments_or_provisioning(self) -> None:
        from app.api.v1.chat import api_send_message
        from app.schemas.auth import CurrentUser

        _conn, context = self._conn_context()
        replay = {"turn_id": "turn-existing", "deduplicated": True}

        async def replay_stream(**_kwargs):
            yield "d:{}\n"

        with patch("app.api.v1.chat.get_conn", return_value=context), patch(
            "app.api.v1.chat._require_session_owner",
            return_value={
                "session_id": "chat-1",
                "runtime_kind": "pi_v1",
                "runtime_lifecycle_state": "open",
                "session_type": None,
            },
        ), patch(
            "app.services.auth_service.get_user_by_id", return_value=None,
        ), patch(
            "app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready",
            return_value="pi_v1",
        ), patch(
            "app.services.agent_runtime_chat_adapter.replay_accepted_turn",
            return_value=replay,
        ) as replay_turn, patch(
            "app.api.v1.chat._load_attachment_contents",
            side_effect=AssertionError("deleted attachment must not be reloaded"),
        ) as load, patch(
            "app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding",
        ) as provision, patch(
            "app.api.v1.chat._handle_pi_default_agent_turn",
            side_effect=replay_stream,
        ):
            response = asyncio.run(api_send_message(
                "chat-1",
                SendMessageRequest(
                    content="retry",
                    file_ids=["deleted-file"],
                    selected_collection_ids=["collection-1"],
                    client_message_id="stable-client",
                ),
                MagicMock(),
                CurrentUser("user-1", "member", "User", "debug"),
            ))
            chunks = asyncio.run(self._collect(response.body_iterator))

        self.assertEqual(chunks, ["d:{}\n"])
        replay_turn.assert_called_once()
        self.assertEqual(
            replay_turn.call_args.kwargs["request_identity"]["selected_collection_ids"],
            ["collection-1"],
        )
        load.assert_not_called()
        provision.assert_not_called()

    def test_progress_projection_is_stable_and_omits_message_content(self) -> None:
        projected = progress_events({"events": [
            {"seq": 1, "event_type": "run.accepted", "payload": {}},
            {"seq": 2, "event_type": "model.started", "payload": {}},
            {"seq": 3, "event_type": "message.committed", "payload": {"text": "secret"}},
            {
                "seq": 4,
                "event_type": "tool.completed",
                "payload": {"tool_label": "检索", "succeeded": False, "error_code": "tool_failed"},
            },
            {"seq": 5, "event_type": "run.completed", "payload": {}},
        ]})
        self.assertEqual([item["event_type"] for item in projected], [
            "announce", "llm_wait", "tool_call_failed", "completed",
        ])
        self.assertEqual(projected[2]["status"], "error")
        self.assertEqual(projected[2]["detail"], "tool_failed")
        self.assertNotIn("secret", repr(projected))

    def test_initial_message_timestamp_normalization_is_utc_millisecond_stable(self) -> None:
        from app.services.agent_runtime_chat_adapter import _utc_epoch_milliseconds

        values = (
            datetime(1970, 1, 1, 0, 0, 1, 234999, tzinfo=timezone.utc),
            datetime(1970, 1, 1, 8, 0, 1, 234999, tzinfo=timezone(timedelta(hours=8))),
            datetime(1970, 1, 1, 0, 0, 1, 234999),
            "1970-01-01T00:00:01.234999+00:00",
            "1970-01-01T00:00:01.234999Z",
            "1970-01-01T08:00:01.234999+08:00",
        )
        self.assertEqual({_utc_epoch_milliseconds(value) for value in values}, {1234})

    def test_initial_message_timestamp_fails_closed_when_persisted_values_are_invalid(self) -> None:
        from app.services.agent_runtime_chat_adapter import (
            AgentChatAdapterError,
            _initial_message_timestamp_ms,
            _utc_epoch_milliseconds,
        )

        for value in (None, "", "not-a-timestamp", 123, object()):
            with self.subTest(value=repr(value)), self.assertRaisesRegex(
                AgentChatAdapterError,
                "agent_chat_initial_message_timestamp_unavailable",
            ):
                _utc_epoch_milliseconds(value)
        with self.assertRaisesRegex(
            AgentChatAdapterError,
            "agent_chat_initial_message_timestamp_unavailable",
        ):
            _initial_message_timestamp_ms(
                turn={"created_at": "also-invalid"},
                user={"created_at": "invalid"},
                context={},
            )

    def test_initial_message_timestamp_prefers_frozen_context_and_supports_legacy_turns(self) -> None:
        from app.services.agent_runtime_chat_adapter import (
            AgentChatAdapterError,
            _initial_message_timestamp_ms,
        )

        self.assertEqual(
            _initial_message_timestamp_ms(
                turn={"created_at": "1970-01-01T00:00:09Z"},
                user={"created_at": "1970-01-01T00:00:08Z"},
                context={"initial_message_timestamp_ms": 7000},
            ),
            7000,
        )
        self.assertEqual(
            _initial_message_timestamp_ms(
                turn={"created_at": "invalid"},
                user={"created_at": "1970-01-01T00:00:08.765432Z"},
                context={},
            ),
            8765,
        )
        self.assertEqual(
            _initial_message_timestamp_ms(
                turn={"created_at": "1970-01-01T00:00:09.999999Z"},
                user={"created_at": "invalid"},
                context={},
            ),
            9999,
        )
        for frozen in (True, -1, 1.5, "1000"):
            with self.subTest(frozen=frozen), self.assertRaisesRegex(
                AgentChatAdapterError,
                "agent_chat_initial_message_timestamp_unavailable",
            ):
                _initial_message_timestamp_ms(
                    turn={"created_at": "1970-01-01T00:00:09Z"},
                    user={"created_at": "1970-01-01T00:00:08Z"},
                    context={"initial_message_timestamp_ms": frozen},
                )

    def test_dispatch_freezes_model_route_before_starting_node_run(self) -> None:
        from app.services.agent_runtime_chat_adapter import dispatch_turn

        conn, context = self._conn_context()
        turn = {
            "turn_id": "turn-1",
            "runtime_session_id": "runtime-session-1",
            "runtime_run_id": None,
            "user_message_id": "message-1",
            "chat_session_id": "chat-1",
            "client_message_id": "client-1",
            "dispatch_context_json": {
                "runtime_run_id": "runtime-run-1",
                "initial_message_timestamp_ms": 1788220800123,
            },
        }
        updated = {**turn, "runtime_run_id": "runtime-run-1", "state": "running"}
        order = MagicMock()
        with patch(
            "app.services.agent_runtime_chat_adapter.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_runtime_chat_adapter.fetch_one",
            side_effect=[
                turn,
                {"content": "read only", "created_at": "2026-09-01T00:00:00.123456Z"},
                updated,
            ],
        ), patch(
            "app.services.agent_runtime_chat_adapter.ensure_route_binding",
            return_value=({"route_binding_id": "route-1"}, object()),
        ) as freeze_route, patch(
            "app.services.agent_runtime_chat_adapter.execute",
        ), patch(
            "app.services.agent_runtime_chat_adapter.get_default_agent_tool_specs",
            return_value=[{"name": "task_list", "max_effect": "read"}],
        ), patch(
            "app.services.agent_runtime_chat_adapter.provision_run",
            return_value={
                "binding": {"run_id": "runtime-run-1"},
                "node": {"engine_state": "running"},
            },
        ) as start_node:
            order.attach_mock(freeze_route, "freeze_route")
            order.attach_mock(start_node, "start_node")
            result = dispatch_turn(turn_id="turn-1", node=MagicMock())

        self.assertEqual(result["node"]["engine_state"], "running")
        self.assertEqual(
            [call[0] for call in order.mock_calls],
            ["freeze_route", "start_node"],
        )
        freeze_route.assert_called_once_with(conn, session_id="runtime-session-1")
        prepare_body = start_node.call_args.kwargs["body"]
        self.assertEqual(prepare_body["initial_messages"][0]["timestamp"], 1788220800123)
        self.assertNotIn("time.time", inspect.getsource(dispatch_turn))

    def test_specialized_retry_reuses_message_and_conflict_is_409(self) -> None:
        from app.api.v1.chat import _accept_specialized_user_message

        replay = {"message_id": "message-1", "_deduplicated": True}
        with patch("app.api.v1.chat.append_message", return_value=replay) as append:
            accepted = _accept_specialized_user_message(
                MagicMock(),
                session_id="chat-1",
                content="retry me",
                client_message_id="client-1",
                message_meta={},
            )
        self.assertEqual(accepted, replay)
        self.assertEqual(append.call_count, 1)

        with patch(
            "app.api.v1.chat.append_message",
            side_effect=ValueError("client_message_id_conflict"),
        ):
            with self.assertRaises(HTTPException) as raised:
                _accept_specialized_user_message(
                    MagicMock(),
                    session_id="chat-1",
                    content="different content",
                    client_message_id="client-1",
                    message_meta={},
                )
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail, "client_message_id_conflict")

    def test_ingress_classifier_is_mutually_exclusive_and_fail_closed(self) -> None:
        from app.api.v1.chat import _classify_chat_message_ingress

        self.assertEqual(_classify_chat_message_ingress({
            "runtime_kind": "pi_v1", "session_type": None,
        }), "pi_ordinary")
        self.assertEqual(_classify_chat_message_ingress({
            "runtime_kind": "legacy", "session_type": "chat",
        }), "legacy_ordinary")
        self.assertEqual(_classify_chat_message_ingress({
            "runtime_kind": "legacy", "session_type": "scheduled_notify",
        }), "notify")
        self.assertEqual(_classify_chat_message_ingress({
            "runtime_kind": "legacy", "session_type": "pinned_skill",
            "pinned_skill_id": "skill-1",
        }), "pinned")
        self.assertEqual(_classify_chat_message_ingress({
            "runtime_kind": "pi_v1", "session_type": "pinned_skill",
            "pinned_skill_id": "skill-1",
        }), "unsupported")
        self.assertEqual(_classify_chat_message_ingress({
            "runtime_kind": "legacy", "session_type": "mystery",
        }), "unsupported")


if __name__ == "__main__":
    unittest.main()
