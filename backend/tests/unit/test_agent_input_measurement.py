from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
import unittest
import uuid
from unittest.mock import patch
from types import SimpleNamespace
import httpx

from app.services import agent_controlled_excerpt_tool_service as svc
from app.services.agent_controlled_excerpt_contract_service import MEASURED_BOUNDED_CONTRACT_VERSION, controlled_contract_policy
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.agent_runtime_node_client import AgentRuntimeNodeClient, AgentRuntimeNodeError
from app.services.agent_input_measurement_client import AgentInputMeasurementClient, AgentInputMeasurementError
from app.services.document_source_quote_publication_service import bind_controlled_excerpt_publication
from app.services.document_source_reading_service import ReadingBudget


class InputMeasurementTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("app.services.agent_input_measurement_client.get_settings", return_value=SimpleNamespace(
            agent_runtime_python_gateway_url="http://backend:8000", agent_runtime_python_service_token="p" * 32)))
        self.projection = {
            "schema_version": "agent-terminal-input-budget/v1",
            "current_model_payload_hash": "a" * 64, "current_model_input_bytes": 100,
            "terminal_request_prefix_bytes": 226_000, "terminal_request_suffix_bytes": 10,
            "isolated_context_request_prefix_bytes": 100, "isolated_context_request_suffix_bytes": 100,
            "next_request_measurement": "node-projected-request/v1",
        }
        self.projection["context_hash"] = canonical_sha256(self.projection)
        self.invocation = {"run_id": "run", "attempt_id": "attempt", "invocation_id": "invocation", "host_context": self.projection}
        self.policy = {**controlled_contract_policy(MEASURED_BOUNDED_CONTRACT_VERSION),
                       "cumulative_model_input_limit_enabled": False, "max_single_model_input_bytes": 192_000}
        self.context = bind_controlled_excerpt_publication({
            "context_type": "document_source_qa", "source_document_id": "doc", "document_title": "test.txt",
            "parse_run_id": "parse", "retrieval_projection_id": "projection", "source_file_id": "file",
            "source_file_sha256": "sha256:" + "b" * 64, "document_ir_hash": "sha256:" + "c" * 64,
        })

    def receipt(self, run_id, body, *, size=145_653):
        return {**{k: v for k, v in body.items() if k != "public_result"}, "run_id": run_id,
                "input_bytes": size, "measured_template_hash": "d" * 64}

    def budget(self, **public):
        return svc._budgeted_result(object(), invocation=self.invocation, context=self.context,
                                    prior=[], budget=ReadingBudget(24_000, 7), policy=self.policy,
                                    phase="read", status="read", allowed_actions=["read", "select", "stop"],
                                    host_state={"model_input_bytes": 90_000}, **public)

    def test_exact_measurement_preserves_result_and_accepts_boundary(self):
        units = [{"unit_ref": str(i), "text": "完整限定原文"} for i in range(10)]
        for size in (145_653, 192_000):
            with self.subTest(size=size), patch.object(svc, "AgentInputMeasurementClient") as factory:
                client = factory.return_value
                client.measure_next_input.side_effect = lambda run, body: self.receipt(run, body, size=size)
                result = self.budget(units=units)
                self.assertEqual(units, result["units"])
                self.assertEqual(["read", "select", "stop"], result["allowed_actions"])
                audit = result["_host_state"]["terminal_input_budget"]
                self.assertEqual(size, audit["next_terminal_input_bytes"])
                self.assertEqual(canonical_sha256({k: v for k, v in result.items() if not k.startswith("_host_")}),
                                 result["_host_next_input_measurement"]["public_result_hash"])
                factory.assert_called_once_with(timeout_seconds=3.0)
                client.close.assert_called_once()

    def test_true_overlimit_rejected_after_action_candidates(self):
        with patch.object(svc, "AgentInputMeasurementClient") as factory:
            factory.return_value.measure_next_input.side_effect = lambda run, body: self.receipt(run, body, size=192_001)
            result = self.budget(units=[])
        self.assertTrue(result["terminal"])
        self.assertEqual("budget_exhausted", result["publication_result"]["publication"]["status"])
        self.assertEqual(2, factory.call_count)

    def test_callback_uses_remaining_tool_deadline_and_never_renews_it(self):
        now = datetime(2026, 9, 15, tzinfo=timezone.utc)
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now
        self.invocation["deadline_at"] = (now + timedelta(seconds=26)).isoformat()
        with patch.object(svc, "datetime", Clock), patch.object(svc, "AgentInputMeasurementClient") as factory:
            factory.return_value.measure_next_input.side_effect = self.receipt
            self.budget(units=[])
            factory.assert_called_once_with(timeout_seconds=26.0)
        self.invocation["deadline_at"] = (now - timedelta(seconds=1)).isoformat()
        with patch.object(svc, "datetime", Clock), patch.object(svc, "AgentInputMeasurementClient") as factory:
            with self.assertRaisesRegex(svc.AgentControlledExcerptToolError, "deadline_expired"):
                self.budget(units=[])
            factory.assert_not_called()

    def test_late_measurement_is_rejected_even_when_http_succeeds(self):
        now = datetime(2026, 9, 15, tzinfo=timezone.utc)
        times = iter([now, now + timedelta(seconds=2)])
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return next(times)
        self.invocation["deadline_at"] = (now + timedelta(seconds=1)).isoformat()
        with patch.object(svc, "datetime", Clock), patch.object(svc, "AgentInputMeasurementClient") as factory:
            factory.return_value.measure_next_input.side_effect = self.receipt
            with self.assertRaisesRegex(svc.AgentControlledExcerptToolError, "deadline_expired"):
                self.budget(units=[])
            factory.return_value.close.assert_called_once()

    def test_delayed_gateway_response_within_tool_deadline_preserves_exact_receipt(self):
        """Real HTTP delay reproduces backend wait exceeding the old 3s cap."""
        calls = []
        receipt = self.receipt
        class Handler(BaseHTTPRequestHandler):
            def do_POST(inner):
                body = json.loads(inner.rfile.read(int(inner.headers["Content-Length"])))
                calls.append(body)
                time.sleep(3.3)
                payload = json.dumps(receipt("run", body)).encode()
                inner.send_response(200)
                inner.send_header("Content-Type", "application/json")
                inner.send_header("Content-Length", str(len(payload)))
                inner.end_headers()
                inner.wfile.write(payload)
            def log_message(inner, *_args):
                pass
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                self.invocation["deadline_at"] = datetime.now(timezone.utc) + timedelta(seconds=30)
                with patch("app.services.agent_input_measurement_client.get_settings", return_value=SimpleNamespace(
                    agent_runtime_python_gateway_url=f"http://127.0.0.1:{server.server_port}",
                    agent_runtime_python_service_token="p" * 32,
                )):
                    result = self.budget(units=[{"unit_ref": "unit:1", "text": "完整原文"}])
                self.assertEqual(1, len(calls))
                self.assertEqual(145_653, result["_host_next_input_measurement"]["input_bytes"])
                self.assertEqual([{"unit_ref": "unit:1", "text": "完整原文"}], result["units"])
            finally:
                server.shutdown()
                thread.join(timeout=2)

    def test_measured_result_roundtrips_through_next_round_history_validation(self):
        self.policy.update(cumulative_model_input_limit_enabled=True, max_cumulative_model_input_bytes=300_000)
        with patch.object(svc, "AgentInputMeasurementClient") as factory:
            factory.return_value.measure_next_input.side_effect = self.receipt
            result = self.budget(units=[])
        self.assertIn("_host_next_input_measurement", result)
        self.assertNotIn("next_request_measurement", result["_host_state"]["terminal_input_budget"])
        restored = svc._prior_results(object(), self.invocation, self.policy, rows_override=[{
            "invocation_id": self.invocation["invocation_id"], "status": "succeeded", "effect_committed": True,
            "result_json": result,
        }])
        self.assertEqual([result], restored)

    def test_response_identity_size_and_hash_are_bound(self):
        for field, wrong in [("run_id", "other"), ("attempt_id", "other"), ("invocation_id", "other"),
                             ("current_model_payload_hash", "b" * 64), ("public_result_hash", "b" * 64),
                             ("input_bytes", True), ("input_bytes", 0), ("measured_template_hash", "oops")]:
            with self.subTest(field=field), patch.object(svc, "AgentInputMeasurementClient") as factory:
                factory.return_value.measure_next_input.side_effect = lambda run, body: {**self.receipt(run, body), field: wrong}
                with self.assertRaisesRegex(svc.AgentControlledExcerptToolError, "input_measurement_invalid"):
                    self.budget(units=[])
                factory.return_value.close.assert_called_once()

    def test_unavailable_never_falls_back_to_estimation_or_success(self):
        with patch.object(svc, "AgentInputMeasurementClient") as factory:
            factory.return_value.measure_next_input.side_effect = AgentInputMeasurementError("agent_runtime_node_unreachable")
            with self.assertRaisesRegex(svc.AgentControlledExcerptToolError, "input_measurement_unavailable") as raised:
                self.budget(units=[])
            factory.return_value.close.assert_called_once()
        with patch.object(svc, "_execute_controlled_excerpt_tool", side_effect=raised.exception):
            result = svc._execute_with_measurement_failure(object(), self.invocation)
        self.assertEqual({"ok": False, "status": "failed", "error": "agent_controlled_input_measurement_unavailable",
                          "_host_input_measurement_error": {"measurement_error_code": "agent_runtime_node_unreachable"}}, result)

    def test_measurement_transport_failure_is_typed_without_retry(self):
        calls = []
        def fail(request):
            calls.append(request)
            raise httpx.RemoteProtocolError("connection closed")
        with httpx.Client(transport=httpx.MockTransport(fail)) as http:
            client = AgentRuntimeNodeClient(base_url="http://127.0.0.1:8091", service_token="a" * 32, client=http)
            with self.assertRaisesRegex(AgentRuntimeNodeError, "node_unreachable"):
                client.measure_next_input("run/id", {})
        self.assertEqual(1, len(calls))
        self.assertEqual("/internal/v1/runs/run%2Fid/measure-next-input", calls[0].url.raw_path.decode())

    def test_database_uuid_crosses_real_http_serialization_as_text(self):
        self.invocation["invocation_id"] = uuid.UUID("01a09f29-b1ec-772d-8c6f-819bf81c5c9f")
        def respond(request):
            import json
            body = json.loads(request.content)
            self.assertEqual(str(self.invocation["invocation_id"]), body["invocation_id"])
            return httpx.Response(200, json=self.receipt("run", body))
        with httpx.Client(transport=httpx.MockTransport(respond)) as http:
            client = AgentInputMeasurementClient(client=http)
            with patch.object(svc, "AgentInputMeasurementClient", return_value=client):
                self.assertEqual(145_653, self.budget(units=[])["_host_state"]["terminal_input_budget"]["next_terminal_input_bytes"])

    def test_legacy_projection_and_isolated_reviewer_do_not_call_node(self):
        with patch.object(svc, "AgentInputMeasurementClient") as factory:
            with patch.object(svc, "_next_model_input_bytes", return_value=1000) as legacy:
                self.budget(reviewer_context={"frozen": True})
                legacy.assert_called_once()
            old = copy.deepcopy(self.projection)
            old.pop("next_request_measurement")
            old["context_hash"] = canonical_sha256({k: v for k, v in old.items() if k != "context_hash"})
            self.invocation["host_context"] = old
            self.budget(units=[])
            factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
