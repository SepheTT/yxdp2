"""Commit request-owned database writes before exposing an HTTP response."""
from __future__ import annotations

from contextvars import ContextVar

from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Message, Receive, Scope, Send


REQUEST_DB_CONNECTIONS = "yxdp2.request_db_connections"
_request_connections = ContextVar('request_db_connections', default=None)


def request_connections():
    return tuple(_request_connections.get() or ())


class RequestTransactionMiddleware:
    """Keep request-scoped connections alive while fixing the commit boundary.

    FastAPI's request-scoped yield dependencies close after the response and its
    background tasks. Closing the connection earlier would break those users.
    Only the handler's transaction is finished here; stream/background writes
    retain their existing explicit commits and dependency cleanup.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # The scope is shared by sync dependency threads and the async sender,
        # and is private to this request (unlike a thread-local/context copy).
        connections = scope.setdefault(REQUEST_DB_CONNECTIONS, [])

        async def send_after_transaction(message: Message) -> None:
            if message["type"] == "http.response.start":
                for conn in tuple(connections):
                    # Failure propagates before any success headers are sent.
                    await run_in_threadpool(conn.commit)
            await send(message)

        token = _request_connections.set(connections)
        try:
            await self.app(scope, receive, send_after_transaction)
        finally:
            _request_connections.reset(token)
