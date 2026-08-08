"""M2: the single shared external operation executor.

Covers field mapping, auth headers, redirect refusal, the 2 MiB ceiling, the
timeout contract, the stable error vocabulary, redaction and the
commit-before-network single-send write guard.
"""

from __future__ import annotations

import json
import unittest
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock, patch

import httpx

from app.services import managed_external_operation_executor as ex
from app.services.external_operation_skill_tools import (
    redact_external_tool_args,
    redact_external_tool_result,
)
from app.services.managed_external_connection_service import ResolvedOperation, normalize_operation

from backend.tests.unit.test_managed_external_connection_service import (
    read_operation,
    write_operation,
)


def resolved(operation: dict[str, Any], **overrides: Any) -> ResolvedOperation:
    kwargs = {
        "connection_id": "his",
        "connection_display_name": "院内 HIS",
        "base_url": "https://his.example.internal",
        "auth_type": "bearer_token",
        "auth_config": {},
        "secret": {"token": "super-secret-token"},
        "operation": normalize_operation(operation),
        "config_revision": 1,
    }
    kwargs.update(overrides)
    return ResolvedOperation(**kwargs)


class FakeStream:
    def __init__(self, *, status_code: int, chunks: list[bytes]) -> None:
        self.status_code = status_code
        self._chunks = chunks

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_bytes(self):
        yield from self._chunks


class FakeClient:
    """Records the single outbound call and replays a canned response."""

    last_call: dict[str, Any] = {}
    init_kwargs: dict[str, Any] = {}

    def __init__(self, *, response: Any = None, raises: Exception | None = None) -> None:
        self._response = response
        self._raises = raises

    def factory(self):
        outer = self

        class _Client:
            def __init__(self, **kwargs):
                FakeClient.init_kwargs = kwargs

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def stream(self, method, url, params=None, json=None, headers=None):
                FakeClient.last_call = {
                    "method": method,
                    "url": url,
                    "params": params,
                    "json": json,
                    "headers": headers,
                }
                if outer._raises is not None:
                    raise outer._raises
                return outer._response

        return _Client


@contextmanager
def http(*, status_code: int = 200, body: Any = None, chunks: list[bytes] | None = None, raises=None):
    payload = chunks if chunks is not None else [json.dumps(body or {}).encode("utf-8")]
    fake = FakeClient(response=FakeStream(status_code=status_code, chunks=payload), raises=raises)
    with patch.object(httpx, "Client", fake.factory()):
        yield FakeClient


class ReadPathTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = MagicMock()

    def _run(self, *, inputs, operation=None, **http_kwargs):
        target = resolved(operation or read_operation())
        with patch.object(ex, "_resolve_target", return_value=target), \
             http(**http_kwargs):
            return ex.execute_external_operation(
                connection_id="his",
                operation_id="get_patient",
                effect="read",
                inputs=inputs,
            )

    def test_success_projects_only_declared_fields(self):
        result = self._run(
            inputs={"patient_no": "P-1"},
            body={"data": {"name": "张三", "id_card": "SENSITIVE"}, "extra": "ignored"},
        )
        self.assertEqual(result.status, "success")
        self.assertEqual(result.data, {"patient_name": "张三"})
        self.assertNotIn("id_card", json.dumps(result.to_dict(), ensure_ascii=False))

    def test_path_placeholder_is_substituted_and_quoted(self):
        self._run(inputs={"patient_no": "P/1"}, body={"data": {"name": "x"}})
        self.assertEqual(
            FakeClient.last_call["url"], "https://his.example.internal/api/v1/patients/P%2F1"
        )

    def test_get_sends_no_body(self):
        self._run(inputs={"patient_no": "P-1"}, body={"data": {"name": "x"}})
        self.assertIsNone(FakeClient.last_call["json"])

    def test_auth_header_is_attached(self):
        self._run(inputs={"patient_no": "P-1"}, body={"data": {"name": "x"}})
        self.assertEqual(
            FakeClient.last_call["headers"]["Authorization"], "Bearer super-secret-token"
        )

    def test_undeclared_input_fields_are_dropped(self):
        operation = read_operation(
            path="/api/v1/patients",
            request_fields=[
                {
                    "field_key": "patient_no",
                    "display_name": "编号",
                    "type": "text",
                    "required": True,
                    "location": "query",
                }
            ],
        )
        self._run(
            operation=operation,
            inputs={"patient_no": "P-1", "base_url": "http://evil", "admin": True},
            body={"data": {"name": "x"}},
        )
        self.assertEqual(FakeClient.last_call["params"], {"patient_no": "P-1"})

    def test_missing_required_field_is_invalid_input(self):
        result = self._run(inputs={}, body={})
        self.assertEqual((result.status, result.error_code), ("failed", "invalid_input"))

    def test_wrong_type_is_invalid_input_without_coercion(self):
        result = self._run(inputs={"patient_no": 42}, body={})
        self.assertEqual((result.status, result.error_code), ("failed", "invalid_input"))

    def test_missing_required_response_field_is_response_invalid(self):
        result = self._run(inputs={"patient_no": "P-1"}, body={"data": {}})
        self.assertEqual((result.status, result.error_code), ("failed", "response_invalid"))

    def test_non_json_body_is_response_invalid(self):
        result = self._run(inputs={"patient_no": "P-1"}, chunks=[b"<html>nope</html>"])
        self.assertEqual((result.status, result.error_code), ("failed", "response_invalid"))

    def test_401_is_authentication_failed(self):
        result = self._run(inputs={"patient_no": "P-1"}, status_code=401, body={})
        self.assertEqual((result.status, result.error_code), ("failed", "authentication_failed"))

    def test_500_is_remote_rejected(self):
        result = self._run(inputs={"patient_no": "P-1"}, status_code=500, body={})
        self.assertEqual((result.status, result.error_code), ("failed", "remote_rejected"))

    def test_redirect_is_refused(self):
        result = self._run(inputs={"patient_no": "P-1"}, status_code=302, body={})
        self.assertEqual((result.status, result.error_code), ("failed", "remote_rejected"))
        self.assertIs(FakeClient.init_kwargs["follow_redirects"], False)

    def test_timeout_is_network_timeout(self):
        result = self._run(inputs={"patient_no": "P-1"}, raises=httpx.ReadTimeout("slow"))
        self.assertEqual((result.status, result.error_code), ("failed", "network_timeout"))

    def test_oversized_response_is_capped(self):
        chunk = b"a" * (1024 * 1024)
        result = self._run(inputs={"patient_no": "P-1"}, chunks=[chunk, chunk, chunk])
        self.assertEqual((result.status, result.error_code), ("failed", "response_too_large"))

    def test_fixed_timeout_contract(self):
        self._run(inputs={"patient_no": "P-1"}, body={"data": {"name": "x"}})
        timeout = FakeClient.init_kwargs["timeout"]
        self.assertEqual(timeout.connect, 5.0)
        self.assertEqual(timeout.read, 30.0)

    def test_connection_errors_map_to_stable_codes(self):
        from app.services.managed_external_connection_service import ManagedConnectionError

        for code in ("connection_not_found", "connection_inactive", "connection_not_ready", "operation_not_found"):
            with patch.object(
                ex,
                "_resolve_target",
                side_effect=ManagedConnectionError(code, code),
            ):
                result = ex.execute_external_operation(
                    connection_id="his",
                    operation_id="get_patient",
                    effect="read",
                    inputs={},
                )
            self.assertEqual(result.error_code, code)

    def test_every_error_code_is_in_the_frozen_vocabulary(self):
        result = self._run(inputs={}, body={})
        self.assertIn(result.error_code, ex.EXTERNAL_OPERATION_ERROR_CODES)


class FakeGuardConn:
    """In-memory stand-in for the dedicated write-guard connection."""

    def __init__(self, store: dict[str, Any]) -> None:
        self.store = store
        self.uncommitted: list[dict[str, Any]] = []
        self.commits = 0

    def execute(self, sql: str, params: tuple = ()):
        result = MagicMock()
        if not self.store["run_exists"]:
            result.fetchone.return_value = None
        elif "run_purpose" in sql:
            result.fetchone.return_value = {"run_purpose": self.store["run_purpose"]}
        else:
            result.fetchone.return_value = {"run_id": params[0]}
        return result

    def commit(self) -> None:
        self.commits += 1
        self.store["events"].extend(self.uncommitted)
        self.uncommitted = []

    def rollback(self) -> None:
        self.uncommitted = []


class WriteGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = MagicMock()
        self.store: dict[str, Any] = {"events": [], "run_exists": True, "run_purpose": "production_review"}
        self.guards: list[FakeGuardConn] = []

    @contextmanager
    def _patched_guard(self):
        store = self.store
        guards = self.guards

        @contextmanager
        def _guard():
            guard = FakeGuardConn(store)
            guards.append(guard)
            yield guard

        def _append(conn, run_id, *, event_type, status, label="", detail="", payload=None):
            conn.uncommitted.append(
                {"event_type": event_type, "status": status, "payload_json": json.dumps(payload or {})}
            )
            return {"seq": len(store["events"]) + len(conn.uncommitted)}

        def _fetch_all(conn, sql, params=()):
            return list(store["events"])

        with patch.object(ex, "_guard_connection", _guard), \
             patch.object(ex, "append_general_run_event", _append), \
             patch.object(ex, "fetch_all", _fetch_all):
            yield

    def _write(self, *, invocation=None, **http_kwargs):
        target = resolved(write_operation())
        invocation = invocation or ex.SkillWriteInvocation(run_id="run-1")
        with patch.object(ex, "_resolve_target", return_value=target), \
             self._patched_guard(), http(**http_kwargs):
            return ex.execute_external_operation(
                connection_id="his",
                operation_id="create_ticket",
                effect="write",
                inputs={"summary": "药品短缺"},
                invocation=invocation,
            )

    def test_successful_write_returns_declared_field(self):
        result = self._write(body={"data": {"ticket_id": "WO-1"}})
        self.assertEqual(result.status, "success")
        self.assertEqual(result.data, {"ticket_id": "WO-1"})

    def test_started_event_is_committed_before_the_network_call(self):
        target = resolved(write_operation())
        order: list[str] = []
        store = self.store
        guards = self.guards

        @contextmanager
        def _guard():
            guard = FakeGuardConn(store)
            original_commit = guard.commit

            def _commit():
                order.append("commit")
                original_commit()

            guard.commit = _commit
            guards.append(guard)
            yield guard

        def _append(conn, run_id, *, event_type, status, label="", detail="", payload=None):
            order.append(f"append:{event_type}")
            conn.uncommitted.append(
                {"event_type": event_type, "status": status, "payload_json": json.dumps(payload or {})}
            )
            return {"seq": 1}

        def _send(*args, **kwargs):
            order.append("network")
            return {"data": {"ticket_id": "WO-1"}}, None, ""

        with patch.object(ex, "_resolve_target", return_value=target), \
             patch.object(ex, "_guard_connection", _guard), \
             patch.object(ex, "append_general_run_event", _append), \
             patch.object(ex, "fetch_all", lambda conn, sql, params=(): list(store["events"])), \
             patch.object(ex, "_send", _send):
            ex.execute_external_operation(
                connection_id="his",
                operation_id="create_ticket",
                effect="write",
                inputs={"summary": "x"},
                invocation=ex.SkillWriteInvocation(run_id="run-1"),
            )
        self.assertEqual(
            order[:3],
            ["append:external_write_started", "commit", "network"],
        )

    def test_second_call_with_the_same_key_is_blocked(self):
        first = self._write(body={"data": {"ticket_id": "WO-1"}})
        self.assertEqual(first.status, "success")
        second = self._write(body={"data": {"ticket_id": "WO-2"}})
        self.assertEqual((second.status, second.error_code), ("failed", "duplicate_write_blocked"))

    def test_started_without_terminal_needs_manual_confirmation(self):
        self.store["events"] = [
            {
                "event_type": "external_write_started",
                "status": "running",
                "payload_json": json.dumps({"invocation_key": "skill:run-1:his:create_ticket"}),
            }
        ]
        result = self._write(body={"data": {"ticket_id": "WO-1"}})
        self.assertEqual(
            (result.status, result.error_code),
            ("needs_manual_confirmation", "write_result_unknown"),
        )

    def test_timeout_after_send_is_unknown_not_failed(self):
        result = self._write(raises=httpx.ReadTimeout("slow"))
        self.assertEqual(
            (result.status, result.error_code),
            ("needs_manual_confirmation", "write_result_unknown"),
        )

    def test_a_different_operation_in_the_same_run_is_not_blocked(self):
        self.store["events"] = [
            {
                "event_type": "external_write_finished",
                "status": "success",
                "payload_json": json.dumps({"invocation_key": "skill:run-1:his:other_write"}),
            }
        ]
        result = self._write(body={"data": {"ticket_id": "WO-1"}})
        self.assertEqual(result.status, "success")

    def test_write_without_invocation_is_refused(self):
        target = resolved(write_operation())
        with patch.object(ex, "_resolve_target", return_value=target):
            result = ex.execute_external_operation(
                connection_id="his",
                operation_id="create_ticket",
                effect="write",
                inputs={"summary": "x"},
            )
        self.assertEqual((result.status, result.error_code), ("failed", "invalid_input"))

    def test_missing_run_row_refuses_the_write(self):
        self.store["run_exists"] = False
        result = self._write(body={"data": {"ticket_id": "WO-1"}})
        self.assertEqual((result.status, result.error_code), ("failed", "invalid_input"))

    def test_events_carry_field_names_only(self):
        self._write(body={"data": {"ticket_id": "WO-1"}})
        encoded = json.dumps(self.store["events"], ensure_ascii=False)
        self.assertNotIn("药品短缺", encoded)
        self.assertNotIn("WO-1", encoded)
        self.assertNotIn("super-secret-token", encoded)
        self.assertIn("summary", encoded)
        self.assertIn("ticket_id", encoded)

    def test_workflow_invocation_key_is_per_node_and_iteration(self):
        key_a = ex.WorkflowWriteInvocation(run_id="r", node_id="n1", iteration_index=0).invocation_key(
            "his", "create_ticket"
        )
        key_b = ex.WorkflowWriteInvocation(run_id="r", node_id="n2", iteration_index=0).invocation_key(
            "his", "create_ticket"
        )
        key_c = ex.WorkflowWriteInvocation(run_id="r", node_id="n1", iteration_index=1).invocation_key(
            "his", "create_ticket"
        )
        key_top = ex.WorkflowWriteInvocation(run_id="r", node_id="n1").invocation_key(
            "his", "create_ticket"
        )
        self.assertEqual(len({key_a, key_b, key_c, key_top}), 4)


class SampleModeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = MagicMock()

    def test_sample_write_never_opens_a_socket_or_claims_the_key(self):
        target = resolved(write_operation())
        with patch.object(ex, "_resolve_target", return_value=target), \
             patch.object(ex, "_send", side_effect=AssertionError("sample must not send")), \
             patch.object(ex, "_claim_write", side_effect=AssertionError("sample must not claim")), \
             patch.object(ex, "_load_run_purpose", return_value="studio_eval"), \
             patch.object(ex, "_record_sample_write") as recorded:
            result = ex.execute_external_operation(
                connection_id="his",
                operation_id="create_ticket",
                effect="write",
                inputs={"summary": "x"},
                invocation=ex.SkillWriteInvocation(run_id="run-1"),
                test_mode=ex.TEST_MODE_SAMPLE,
            )
        self.assertEqual(result.status, "success")
        self.assertEqual(result.data, {"ticket_id": "WO-DEMO-001"})
        self.assertIn("样例", result.message)
        self.assertEqual(recorded.call_count, 1)

    def test_sample_is_refused_outside_a_studio_eval_run(self):
        """P1-3: the persisted run purpose is the trust boundary, not options."""

        target = resolved(write_operation())
        for purpose in ("production_review", "chat_tool", "scheduled_task", ""):
            with patch.object(ex, "_resolve_target", return_value=target), \
                 patch.object(ex, "_send", side_effect=AssertionError("must not send")), \
                 patch.object(ex, "_record_sample_write", side_effect=AssertionError("must not audit")), \
                 patch.object(ex, "_load_run_purpose", return_value=purpose):
                result = ex.execute_external_operation(
                    connection_id="his",
                    operation_id="create_ticket",
                    effect="write",
                    inputs={"summary": "x"},
                    invocation=ex.SkillWriteInvocation(run_id="run-1"),
                    test_mode=ex.TEST_MODE_SAMPLE,
                )
            self.assertEqual((result.status, result.error_code), ("failed", "invalid_input"), purpose)

    def test_sample_is_refused_for_reads(self):
        target = resolved(read_operation())
        with patch.object(ex, "_resolve_target", return_value=target), \
             patch.object(ex, "_send", side_effect=AssertionError("must not send")):
            result = ex.execute_external_operation(
                connection_id="his",
                operation_id="get_patient",
                effect="read",
                inputs={"patient_no": "P-1"},
                test_mode=ex.TEST_MODE_SAMPLE,
            )
        self.assertEqual((result.status, result.error_code), ("failed", "invalid_input"))

    def test_sample_without_configured_sample_response_fails(self):
        target = resolved(write_operation(sample_response=None))
        with patch.object(ex, "_resolve_target", return_value=target), \
             patch.object(ex, "_load_run_purpose", return_value="studio_eval"):
            result = ex.execute_external_operation(
                connection_id="his",
                operation_id="create_ticket",
                effect="write",
                inputs={"summary": "x"},
                invocation=ex.SkillWriteInvocation(run_id="run-1"),
                test_mode=ex.TEST_MODE_SAMPLE,
            )
        self.assertEqual((result.status, result.error_code), ("failed", "response_invalid"))


class OwnerLookupTransactionTests(unittest.TestCase):
    """P1-5: no database transaction may be open while the request is in flight."""

    def test_lookup_uses_a_private_connection_and_ends_it_before_sending(self):
        order: list[str] = []
        lookup_conn = MagicMock()
        lookup_conn.rollback.side_effect = lambda: order.append("lookup_rollback")

        @contextmanager
        def _guard():
            order.append("lookup_open")
            try:
                yield lookup_conn
            finally:
                order.append("lookup_close")

        target = resolved(read_operation())

        def _resolve(conn, **kwargs):
            order.append("owner_select")
            return target

        def _send(*args, **kwargs):
            order.append("network")
            return {"data": {"name": "x"}}, None, ""

        with patch.object(ex, "_guard_connection", _guard), \
             patch.object(ex, "resolve_operation_for_execution", _resolve), \
             patch.object(ex, "_send", _send):
            result = ex.execute_external_operation(
                connection_id="his",
                operation_id="get_patient",
                effect="read",
                inputs={"patient_no": "P-1"},
            )
        self.assertEqual(result.status, "success")
        self.assertEqual(
            order,
            ["lookup_open", "owner_select", "lookup_rollback", "lookup_close", "network"],
        )

    def test_caller_connection_is_not_part_of_the_signature(self):
        import inspect

        parameters = inspect.signature(ex.execute_external_operation).parameters
        self.assertNotIn("conn", parameters)
        self.assertTrue(
            all(param.kind is param.KEYWORD_ONLY for param in parameters.values())
        )


class ExecutedWriteModeTests(unittest.TestCase):
    """P1-4: publish-eligible modes come from host-written events only."""

    def _modes(self, events):
        conn = MagicMock()
        with patch.object(ex, "fetch_all", return_value=events):
            return ex.executed_external_write_modes(conn, "run-1")

    @staticmethod
    def _event(event_type, status, connection_id="workorder", operation_id="create_ticket"):
        return {
            "event_type": event_type,
            "status": status,
            "payload_json": json.dumps(
                {"connection_id": connection_id, "operation_id": operation_id}
            ),
        }

    def test_never_called_yields_nothing(self):
        self.assertEqual(self._modes([]), {})

    def test_failed_write_is_not_a_test(self):
        self.assertEqual(self._modes([self._event("external_write_finished", "failed")]), {})

    def test_unknown_write_is_not_a_test(self):
        self.assertEqual(self._modes([self._event("external_write_finished", "unknown")]), {})

    def test_successful_real_write_counts_as_real(self):
        self.assertEqual(
            self._modes([self._event("external_write_finished", "success")]),
            {"workorder:create_ticket": "real"},
        )

    def test_successful_sample_write_counts_as_sample(self):
        self.assertEqual(
            self._modes([self._event("external_write_sample", "success")]),
            {"workorder:create_ticket": "sample"},
        )

    def test_real_wins_over_sample_for_the_same_operation(self):
        modes = self._modes(
            [
                self._event("external_write_sample", "success"),
                self._event("external_write_finished", "success"),
            ]
        )
        self.assertEqual(modes, {"workorder:create_ticket": "real"})

    def test_only_write_events_are_considered(self):
        conn = MagicMock()
        captured: dict[str, Any] = {}

        def _fetch_all(conn_, sql, params=()):
            captured["sql"] = " ".join(sql.split())
            captured["params"] = params
            return []

        with patch.object(ex, "fetch_all", _fetch_all):
            ex.executed_external_write_modes(conn, "run-1")
        self.assertIn("FROM general_run_events", captured["sql"])
        self.assertEqual(
            captured["params"], ("run-1", "external_write_finished", "external_write_sample")
        )


class RedactionTests(unittest.TestCase):
    def test_args_redaction_keeps_only_field_names(self):
        projected = redact_external_tool_args(
            {"operation_id": "create_ticket", "inputs": {"summary": "患者信息", "id_card": "x"}}
        )
        self.assertEqual(
            projected, {"operation_id": "create_ticket", "input_field_keys": ["id_card", "summary"]}
        )

    def test_result_redaction_drops_business_values(self):
        projected = redact_external_tool_result(
            {
                "status": "success",
                "connection_id": "his",
                "operation_id": "create_ticket",
                "effect": "write",
                "error_code": None,
                "data": {"ticket_id": "WO-1"},
                "duration_ms": 12,
            }
        )
        self.assertEqual(projected["response_field_keys"], ["ticket_id"])
        self.assertNotIn("WO-1", json.dumps(projected, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
