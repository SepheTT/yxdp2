"""Observe the actual ASGI response boundary using independent PostgreSQL readers."""
from tests.support import test_env  # noqa: F401

import asyncio
from contextlib import contextmanager
import os
import unittest
import uuid
from unittest.mock import patch

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.deps import get_current_user, get_db
from app.main import app as production_app
from app.schemas.auth import CurrentUser


class _CommitFailureConnection:
    """Keep real PG rollback/visibility while deterministically failing commit."""

    def __init__(self, conn):
        self.conn = conn

    @property
    def row_factory(self):
        return self.conn.row_factory

    @row_factory.setter
    def row_factory(self, value):
        self.conn.row_factory = value

    def __getattr__(self, name):
        return getattr(self.conn, name)

    def commit(self):
        raise RuntimeError("injected commit failure")


class RequestTransactionPgTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.schema = "request_tx_" + uuid.uuid4().hex
        self.admin = psycopg.connect(os.environ["TEST_PG_DSN"], autocommit=True, row_factory=dict_row)
        self.admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.admin.execute(sql.SQL("CREATE TABLE {}.writes (value text)").format(sql.Identifier(self.schema)))
        self.app = FastAPI()
        # Exercise the production middleware registration without startup/jobs.
        self.app.user_middleware = production_app.user_middleware.copy()
        self.app.state.startup_complete = False
        self.connections = []
        self.commit_failure = False
        self.at_start = []
        self.messages = []
        self.background_values = []

        @contextmanager
        def connection():
            with psycopg.connect(os.environ["TEST_PG_DSN"], row_factory=dict_row) as conn:
                conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(self.schema)))
                self.connections.append(conn)
                yield _CommitFailureConnection(conn) if self.commit_failure else conn

        pool = type("Pool", (), {"connection": staticmethod(connection)})()
        self.pool_patch = patch("app.api.deps.get_pool", return_value=pool)
        self.pool_patch.start()
        self.addCleanup(self.pool_patch.stop)

        @self.app.post("/write")
        async def write(conn=Depends(get_db)):
            conn.execute("INSERT INTO writes (value) VALUES ('handler')")
            return {"saved": True}

        @self.app.post("/error")
        async def error(conn=Depends(get_db)):
            conn.execute("INSERT INTO writes (value) VALUES ('aborted')")
            raise RuntimeError("handler failed")

        @self.app.post("/reject")
        async def reject(conn=Depends(get_db)):
            conn.execute("INSERT INTO writes (value) VALUES ('rejected')")
            raise HTTPException(409, "cannot save")

        @self.app.post("/returned-error")
        async def returned_error(conn=Depends(get_db)):
            conn.execute("INSERT INTO writes (value) VALUES ('rejected')")
            return JSONResponse(status_code=409, content={"saved": False})

        @self.app.post("/stream")
        async def stream(conn=Depends(get_db)):
            conn.execute("INSERT INTO writes (value) VALUES ('prepared')")

            async def content():
                self.assertFalse(conn.closed)
                self.assertEqual(self.read_values(), ["prepared"])
                conn.execute("INSERT INTO writes (value) VALUES ('stream')")
                yield b"first\n"
                self.assertFalse(conn.closed)
                conn.execute("INSERT INTO writes (value) VALUES ('stream-explicit')")
                conn.commit()  # Existing stream owners can retain explicit commits.
                yield b"last\n"

            return StreamingResponse(content(), media_type="text/plain")

        @self.app.post("/background")
        async def background(tasks: BackgroundTasks, conn=Depends(get_db)):
            conn.execute("INSERT INTO writes (value) VALUES ('prepared')")

            def follow_up():
                self.assertFalse(conn.closed)
                self.background_values.extend(self.read_values())
                conn.execute("INSERT INTO writes (value) VALUES ('background')")

            tasks.add_task(follow_up)
            return {"saved": True}

        @self.app.post("/authenticated")
        async def authenticated(user=Depends(get_current_user), conn=Depends(get_db)):
            conn.execute("INSERT INTO writes (value) VALUES ('business')")
            return {"user_id": user.user_id}

    def tearDown(self):
        self.admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))
        self.admin.close()

    def read_values(self):
        return [row["value"] for row in self.admin.execute(
            sql.SQL("SELECT value FROM {}.writes ORDER BY value").format(sql.Identifier(self.schema))
        ).fetchall()]

    async def request(self, path):
        request_sent = False

        async def receive():
            nonlocal request_sent
            if not request_sent:
                request_sent = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await asyncio.Event().wait()

        async def send(message):
            if message["type"] == "http.response.start":
                self.at_start.append((message["status"], self.read_values()))
            self.messages.append(message.copy())

        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1", "method": "POST", "scheme": "http",
            "path": path, "raw_path": path.encode(), "root_path": "", "query_string": b"",
            "headers": [], "client": ("127.0.0.1", 1), "server": ("test", 80),
        }
        try:
            await self.app(scope, receive, send)
        except RuntimeError as exc:
            return exc
        return None

    async def test_write_visible_to_independent_reader_at_response_start(self):
        self.assertIsNone(await self.request("/write"))
        self.assertEqual(self.at_start, [(200, ["handler"])])

    async def test_commit_failure_cannot_send_success_headers(self):
        self.commit_failure = True
        error = await self.request("/write")
        self.assertIsNotNone(error)
        self.assertEqual(self.at_start, [(500, [])])
        self.assertEqual(self.read_values(), [])

    async def test_handler_exception_rolls_back_before_error_response(self):
        self.assertIsNotNone(await self.request("/error"))
        self.assertEqual(self.at_start, [(500, [])])
        self.assertEqual(self.read_values(), [])

    async def test_http_exception_preserves_handled_status_and_rolls_back(self):
        self.assertIsNone(await self.request("/reject"))
        self.assertEqual(self.at_start, [(409, [])])
        self.assertEqual(self.read_values(), [])
        self.assertIsNone(await self.request("/returned-error"))
        # A normally returned error response can intentionally save diagnostics.
        # Keep that existing commit policy, while moving it before the headers.
        self.assertEqual(self.at_start, [(409, []), (409, ["rejected"])])
        self.assertEqual(self.read_values(), ["rejected"])

    async def test_concurrent_requests_never_commit_each_others_transaction(self):
        ready = asyncio.Event()
        release = asyncio.Event()

        @self.app.post("/paused")
        async def paused(conn=Depends(get_db)):
            conn.execute("INSERT INTO writes (value) VALUES ('paused')")
            ready.set()
            await release.wait()
            return {"saved": True}

        # Exercise concurrent request ownership without a third PG connection.
        committed = []

        class Connection:
            closed = False

            def __init__(self):
                self.pending = []

            def execute(self, statement):
                self.pending.append("paused" if "paused" in statement else "handler")

            def commit(self):
                committed.extend(self.pending)
                self.pending.clear()

            def rollback(self):
                self.pending.clear()

        @contextmanager
        def connection():
            conn = Connection()
            try:
                yield conn
            finally:
                conn.closed = True

        pool = type("Pool", (), {"connection": staticmethod(connection)})()
        with patch("app.api.deps.get_pool", return_value=pool), patch.object(self, "read_values", side_effect=lambda: sorted(committed)):
            pending = asyncio.create_task(self.request("/paused"))
            try:
                await asyncio.wait_for(ready.wait(), timeout=3)
                self.assertIsNone(await self.request("/write"))
                self.assertEqual(self.at_start, [(200, ["handler"])])
            finally:
                release.set()
                await pending
            self.assertEqual(self.at_start, [(200, ["handler"]), (200, ["handler", "paused"])])

    async def test_stream_preparation_commits_before_headers_connection_remains_open(self):
        self.assertIsNone(await self.request("/stream"))
        self.assertEqual(self.at_start, [(200, ["prepared"])])
        self.assertEqual(self.read_values(), ["prepared", "stream", "stream-explicit"])
        self.assertEqual(b"".join(m.get("body", b"") for m in self.messages), b"first\nlast\n")

    async def test_background_still_has_connection_and_sees_committed_handler_write(self):
        self.assertIsNone(await self.request("/background"))
        self.assertEqual(self.at_start, [(200, ["prepared"])])
        self.assertEqual(self.background_values, ["prepared"])
        self.assertEqual(self.read_values(), ["background", "prepared"])

    async def test_auth_and_route_share_cached_dependency_connection(self):
        def resolve(_authorization, _x_user_id, conn):
            conn.execute("INSERT INTO writes (value) VALUES ('auth')")
            return CurrentUser(user_id="synthetic", role="member", display_name="Synthetic", auth_method="debug")

        with patch("app.api.deps._resolve_current_user", side_effect=resolve):
            self.assertIsNone(await self.request("/authenticated"))
        self.assertEqual(len(self.connections), 1)
        self.assertEqual(self.at_start, [(200, ["auth", "business"])])
