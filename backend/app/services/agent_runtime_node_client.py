"""Bounded service-authenticated client for the loopback Node Agent Runtime."""

from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
import logging
import re
from typing import Any, Literal
from urllib.parse import quote, urlencode

import httpx

from app.core.config import get_settings


logger = logging.getLogger(__name__)
_reconcile_lookup: ContextVar[bool] = ContextVar("agent_runtime_reconcile_lookup", default=False)


@contextmanager
def reconcile_lookup_logging():
    """Only known failures of batch GET lookups belong to the reconcile summary."""
    context = _reconcile_lookup.set(True)
    try:
        yield
    finally:
        _reconcile_lookup.reset(context)


def _is_summarized_lookup(method: str, path: str, *, status=None, error=None) -> bool:
    return (
        _reconcile_lookup.get() and method == "GET"
        and re.fullmatch(r"/internal/v1/(?:runs|sessions)/[^/?]+", path) is not None
        and (status == 404 or (status is not None and status >= 500)
             or isinstance(error, (httpx.TimeoutException, httpx.NetworkError)))
    )


class SuccessfulPollingFilter(logging.Filter):
    """Suppress only httpx's successful polling receipts for this runtime URL."""

    def __init__(self, base_url: str) -> None:
        super().__init__()
        self.base_url = base_url
        self.route = re.compile(
            re.escape(base_url) + r"/internal/v1/runs/[^/?]+(?:/(?:events|live))?$"
        )

    def filter(self, record: logging.LogRecord) -> bool:
        # Leave unfamiliar formats and all warnings/errors visible (fail open).
        if (record.levelno != logging.INFO
                or record.msg != 'HTTP Request: %s %s "%s %d %s"'
                or not isinstance(record.args, tuple) or len(record.args) != 5):
            return True
        method, url, _, status, _ = record.args
        if (method == "GET" and isinstance(status, int)
                and _is_summarized_lookup(method, str(url).removeprefix(self.base_url), status=status)):
            return False
        return not (
            method == "GET" and isinstance(status, int) and 200 <= status < 300
            and self.route.fullmatch(str(url).split("?", 1)[0]) is not None
        )


def _install_polling_filter(base_url: str) -> None:
    http_logger = logging.getLogger("httpx")
    if not any(isinstance(item, SuccessfulPollingFilter) and item.base_url == base_url
               for item in http_logger.filters):
        http_logger.addFilter(SuccessfulPollingFilter(base_url))


def _log_request_failure(method: str, path: str, *, status: int | None = None,
                         error: BaseException | None = None) -> None:
    if _is_summarized_lookup(method, path, status=status, error=error):
        return
    # Do not include URL, query, credentials, response body or exception text.
    route = re.sub(r"(/(?:runs|sessions)/)[^/]+", r"\1:id", path.split("?", 1)[0])
    logger.warning("agent_runtime_request_failed method=%s route=%s status=%s error_type=%s",
                   method, route, status, type(error).__name__ if error else None)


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
        _install_polling_filter(self.base_url)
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
        except Exception as exc:
            _log_request_failure(method, path, error=exc)
            if isinstance(exc, (httpx.TimeoutException, httpx.NetworkError)):
                raise AgentRuntimeNodeError("agent_runtime_node_unreachable") from exc
            raise
        if not 200 <= response.status_code < 300:
            _log_request_failure(method, path, status=response.status_code)
        if response.status_code == 404:
            raise AgentRuntimeNodeError("agent_runtime_node_not_found", status_code=404, reachable=True)
        if response.status_code >= 500:
            raise AgentRuntimeNodeError("agent_runtime_node_server_error", status_code=response.status_code, reachable=True)
        if response.status_code >= 400:
            try:
                payload = response.json()
            except ValueError:
                payload = {}
            code = str(payload.get("error_code") or payload.get("error") or payload.get("code") or "agent_runtime_node_request_rejected")
            raise AgentRuntimeNodeError(code, status_code=response.status_code, reachable=True)
        try:
            payload = response.json()
        except ValueError as exc:
            _log_request_failure(method, path, error=exc)
            raise AgentRuntimeNodeError("agent_runtime_node_invalid_response", reachable=True) from exc
        if not isinstance(payload, dict):
            _log_request_failure(method, path, error=TypeError())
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

    def measure_next_input(self, run_id: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._request(
                "POST", f"/internal/v1/runs/{quote(run_id, safe='')}/measure-next-input",
                json_body=body,
            )
        except httpx.TransportError as exc:
            raise AgentRuntimeNodeError("agent_runtime_node_unreachable") from exc

    def events(self, run_id: str, *, after_seq: int = 0) -> dict[str, Any]:
        return self._request(
            "GET",
            f"/internal/v1/runs/{quote(run_id, safe='')}/events?{urlencode({'after_seq': after_seq})}",
        )

    def live_events(self, run_id: str, *, after_live_seq: int = 0) -> list[dict[str, Any]]:
        path = f"/internal/v1/runs/{quote(run_id, safe='')}/live?{urlencode({'after_live_seq': after_live_seq})}"
        try:
            with self._client.stream(
                "GET",
                f"{self.base_url}{path}",
                headers={"Authorization": f"Bearer {self.service_token}"},
            ) as response:
                if not 200 <= response.status_code < 300:
                    _log_request_failure("GET", path, status=response.status_code)
                if response.status_code >= 400:
                    raise AgentRuntimeNodeError(
                        "agent_runtime_node_request_rejected",
                        status_code=response.status_code,
                        reachable=True,
                    )
                result: list[dict[str, Any]] = []
                for line in response.iter_lines():
                    if not line.startswith("data: "):
                        continue
                    try:
                        payload = json.loads(line[6:])
                    except ValueError as exc:
                        raise AgentRuntimeNodeError("agent_runtime_node_invalid_response", reachable=True) from exc
                    if not isinstance(payload, dict):
                        raise AgentRuntimeNodeError("agent_runtime_node_invalid_response", reachable=True)
                    result.append(payload)
                return result
        except AgentRuntimeNodeError as exc:
            if exc.status_code is None:
                _log_request_failure("GET", path, error=exc)
            raise
        except Exception as exc:
            _log_request_failure("GET", path, error=exc)
            if isinstance(exc, (httpx.TimeoutException, httpx.NetworkError)):
                raise AgentRuntimeNodeError("agent_runtime_node_unreachable") from exc
            raise

    def delete_session(
        self,
        *,
        session_id: str,
        request_id: str,
        expected_cursor_epoch: int,
    ) -> dict[str, Any]:
        return self._request(
            "DELETE",
            f"/internal/v1/sessions/{quote(session_id, safe='')}?{urlencode({'request_id': request_id, 'expected_cursor_epoch': expected_cursor_epoch})}",
        )

    def committed_messages(self, *, session_id: str, after_seq: int = 0, limit: int = 100) -> dict[str, Any]:
        return self._request(
            "GET",
            f"/internal/v1/sessions/{quote(session_id, safe='')}/messages?{urlencode({'after_seq': after_seq, 'limit': limit})}",
        )

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        return self._request("POST", f"/internal/v1/runs/{quote(run_id, safe='')}/cancel", json_body={})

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
