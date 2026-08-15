"""Bounded service-authenticated client for the loopback Node Agent Runtime."""

from __future__ import annotations

from typing import Any, Literal

import httpx

from app.core.config import get_settings


class AgentRuntimeNodeError(RuntimeError):
    def __init__(self, code: str, *, status_code: int | None = None, reachable: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code
        self.reachable = reachable


class AgentRuntimeNodeClient:
    def __init__(
        self,
        *,
        base_url: str | None = None,
        service_token: str | None = None,
        timeout_seconds: float = 10.0,
        client: httpx.Client | None = None,
    ) -> None:
        settings = get_settings()
        self.base_url = (base_url or settings.agent_runtime_node_url).rstrip("/")
        self.service_token = service_token or settings.agent_runtime_node_service_token
        if len(self.service_token) < 32:
            raise AgentRuntimeNodeError("agent_runtime_node_service_token_invalid")
        self._client = client or httpx.Client(timeout=httpx.Timeout(timeout_seconds, connect=min(timeout_seconds, 3.0)))

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        transport_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        try:
            response = self._client.request(
                method,
                f"{self.base_url}{path}",
                headers={"Authorization": f"Bearer {self.service_token}", **(transport_headers or {})},
                json=json_body,
            )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise AgentRuntimeNodeError("agent_runtime_node_unreachable") from exc
        if response.status_code == 404:
            raise AgentRuntimeNodeError("agent_runtime_node_not_found", status_code=404, reachable=True)
        if response.status_code >= 500:
            raise AgentRuntimeNodeError("agent_runtime_node_server_error", status_code=response.status_code, reachable=True)
        if response.status_code >= 400:
            try:
                payload = response.json()
            except ValueError:
                payload = {}
            code = str(payload.get("error") or payload.get("code") or "agent_runtime_node_request_rejected")
            raise AgentRuntimeNodeError(code, status_code=response.status_code, reachable=True)
        try:
            payload = response.json()
        except ValueError as exc:
            raise AgentRuntimeNodeError("agent_runtime_node_invalid_response", reachable=True) from exc
        if not isinstance(payload, dict):
            raise AgentRuntimeNodeError("agent_runtime_node_invalid_response", reachable=True)
        return payload

    def create_session(self, *, session_id: str) -> dict[str, Any]:
        return self._request("POST", "/internal/v1/sessions", json_body={"session_id": session_id})

    def lookup_session(self, session_id: str) -> dict[str, Any]:
        return self._request("GET", f"/internal/v1/sessions/{session_id}")

    def prepare_run(self, *, session_id: str, body: dict[str, Any], grant_expires_at: str) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/internal/v1/sessions/{session_id}/runs/prepare",
            json_body=body,
            transport_headers={"X-Agent-Grant-Expires-At": grant_expires_at},
        )

    def lookup_run(self, run_id: str) -> dict[str, Any]:
        return self._request("GET", f"/internal/v1/runs/{run_id}")

    def start_run(
        self,
        *,
        run_id: str,
        attempt_id: str,
        grant_id: str,
        grant_token: str,
        grant_expires_at: str,
        resume: bool = False,
        reconciliation_mode: Literal["authorized", "receipt_only", "authorization_denied"] = "authorized",
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/internal/v1/runs/{run_id}/{'resume' if resume else 'start'}",
            json_body={"attempt_id": attempt_id, "grant_id": grant_id, "grant_token": grant_token},
            transport_headers={
                "X-Agent-Grant-Expires-At": grant_expires_at,
                "X-Agent-Reconciliation-Mode": reconciliation_mode,
            },
        )

    def close(self) -> None:
        self._client.close()
