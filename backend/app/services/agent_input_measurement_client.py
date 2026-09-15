"""Worker-safe measurement callback through the authenticated Python gateway.

Only backend shares Node's loopback network namespace in production. Workers
must reach backend over the service network; Node stays loopback-only.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import get_settings


class AgentInputMeasurementError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class AgentInputMeasurementClient:
    def __init__(self, *, timeout_seconds: float = 3.0, client: httpx.Client | None = None) -> None:
        settings = get_settings()
        self.base_url = settings.agent_runtime_python_gateway_url.rstrip("/")
        self.service_token = settings.agent_runtime_python_service_token
        if len(self.service_token) < 32:
            raise AgentInputMeasurementError("agent_input_measurement_service_token_invalid")
        self._client = client or httpx.Client(timeout=timeout_seconds, trust_env=False)

    def measure_next_input(self, run_id: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.post(
                f"{self.base_url}/internal/agent-runtime/v1/runs/{quote(run_id, safe='')}/measure-next-input",
                headers={"Authorization": f"Bearer {self.service_token}"},
                json=body,
            )
        except httpx.TransportError as exc:
            raise AgentInputMeasurementError("agent_input_measurement_gateway_unreachable") from exc
        try:
            payload = response.json()
        except ValueError as exc:
            raise AgentInputMeasurementError("agent_input_measurement_gateway_invalid_response") from exc
        if not isinstance(payload, dict):
            raise AgentInputMeasurementError("agent_input_measurement_gateway_invalid_response")
        if response.status_code != 200:
            detail = payload.get("detail")
            code = detail.get("code") if isinstance(detail, dict) else None
            # Only propagate machine codes, never an upstream error body.
            if not isinstance(code, str) or not code.startswith("agent_") or not code.replace("_", "").isalnum():
                code = "agent_input_measurement_gateway_rejected"
            raise AgentInputMeasurementError(code[:160])
        return payload

    def close(self) -> None:
        self._client.close()
