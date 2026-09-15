from __future__ import annotations

import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx

from app.api.internal import agent_runtime as api
from app.services import agent_input_measurement_client as client_module
from app.services.agent_runtime_node_client import AgentRuntimeNodeClient, AgentRuntimeNodeError


SETTINGS = SimpleNamespace(
    agent_runtime_python_gateway_url="http://backend:8000",
    agent_runtime_python_service_token="python-service-test-token-" + "p" * 32,
    agent_runtime_node_url="http://127.0.0.1:8091",
    agent_runtime_node_service_token="node-service-test-token-" + "n" * 32,
)


class InputMeasurementGatewayTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(api.router)
        self.gateway = TestClient(app)
        self.addCleanup(self.gateway.close)
        self.enterContext(patch.object(client_module, "get_settings", return_value=SETTINGS))
        self.enterContext(patch.object(api, "get_settings", return_value=SETTINGS))
        self.body = {"schema_version": "agent-next-input-measurement/v1", "attempt_id": "attempt",
                     "invocation_id": "invocation", "current_model_payload_hash": "a" * 64,
                     "public_result_hash": "b" * 64, "public_result": {"units": [{"text": "原文"}]}}

    def test_worker_uses_python_auth_and_backend_alone_uses_node_auth(self):
        receipt = {**{k: v for k, v in self.body.items() if k != "public_result"},
                   "run_id": "run", "input_bytes": 12345, "measured_template_hash": "c" * 64}
        requests = []

        def node_handler(request):
            requests.append(request)
            self.assertEqual(request.url.host, "127.0.0.1")
            self.assertEqual(request.headers["authorization"], "Bearer " + SETTINGS.agent_runtime_node_service_token)
            self.assertEqual(json.loads(request.content), self.body)
            return httpx.Response(200, json=receipt)

        def backend_handler(request):
            self.assertEqual(request.url.host, "backend")
            self.assertEqual(request.headers["authorization"], "Bearer " + SETTINGS.agent_runtime_python_service_token)
            return self.gateway.post(request.url.path, content=request.content, headers=dict(request.headers))

        with httpx.Client(transport=httpx.MockTransport(node_handler)) as node_http, \
             httpx.Client(transport=httpx.MockTransport(backend_handler)) as worker_http:
            node = AgentRuntimeNodeClient(base_url=SETTINGS.agent_runtime_node_url,
                                          service_token=SETTINGS.agent_runtime_node_service_token, client=node_http)
            with patch.object(api, "AgentRuntimeNodeClient", return_value=node) as factory:
                worker = client_module.AgentInputMeasurementClient(client=worker_http)
                self.assertEqual(worker.measure_next_input("run", self.body), receipt)
                factory.assert_called_once_with(timeout_seconds=2.0)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].url.path, "/internal/v1/runs/run/measure-next-input")

    def test_relay_requires_python_service_auth_before_contacting_node(self):
        for token in (None, "wrong", SETTINGS.agent_runtime_node_service_token):
            with self.subTest(token=bool(token)), patch.object(api, "AgentRuntimeNodeClient") as node:
                response = self.gateway.post("/internal/agent-runtime/v1/runs/run/measure-next-input",
                    json=self.body, headers={"Authorization": "Bearer " + token} if token else {})
                self.assertEqual(response.status_code, 401)
                node.assert_not_called()

    def test_relay_preserves_node_error_and_closes_without_retry(self):
        for status, code in ((409, "agent_runtime_input_measurement_identity_mismatch"),
                             (None, "agent_runtime_node_unreachable")):
            with self.subTest(code=code), patch.object(api, "AgentRuntimeNodeClient") as factory:
                node = factory.return_value
                node.measure_next_input.side_effect = AgentRuntimeNodeError(code, status_code=status)
                response = self.gateway.post("/internal/agent-runtime/v1/runs/run/measure-next-input",
                    json=self.body, headers={"Authorization": "Bearer " + SETTINGS.agent_runtime_python_service_token})
                self.assertEqual(response.status_code, status or 503)
                self.assertEqual(response.json(), {"detail": {"code": code}})
                node.measure_next_input.assert_called_once_with("run", self.body)
                node.close.assert_called_once()

    def test_worker_propagates_only_machine_codes_and_rejects_malformed_responses(self):
        cases = [(httpx.Response(503, json={"detail": {"code": "agent_runtime_node_unreachable"}}), "node_unreachable"),
                 (httpx.Response(401, json={"detail": {"code": "secret body"}}), "gateway_rejected"),
                 (httpx.Response(200, text="not JSON"), "gateway_invalid_response"),
                 (httpx.Response(200, json=[]), "gateway_invalid_response"),
                 (httpx.Response(302, json={}), "gateway_rejected")]
        for response, code in cases:
            with self.subTest(code=code), httpx.Client(transport=httpx.MockTransport(lambda _: response)) as http:
                client = client_module.AgentInputMeasurementClient(client=http)
                with self.assertRaisesRegex(client_module.AgentInputMeasurementError, code):
                    client.measure_next_input("run", self.body)

    def test_worker_transport_failures_never_retry_or_call_loopback(self):
        for error in (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError):
            calls = []
            def fail(request):
                calls.append(request)
                raise error("network failed")
            with httpx.Client(transport=httpx.MockTransport(fail)) as http:
                client = client_module.AgentInputMeasurementClient(client=http)
                with self.assertRaisesRegex(client_module.AgentInputMeasurementError, "gateway_unreachable") as caught:
                    client.measure_next_input("run/id", self.body)
                self.assertEqual(error.__name__, caught.exception.transport_kind)
                self.assertIsInstance(caught.exception.elapsed_ms, int)
                self.assertGreaterEqual(caught.exception.elapsed_ms, 0)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0].url.host, "backend")
            self.assertIn("run%2Fid", calls[0].url.raw_path.decode())


if __name__ == "__main__":
    unittest.main()
