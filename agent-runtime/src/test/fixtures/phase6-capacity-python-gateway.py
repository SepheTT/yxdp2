#!/usr/bin/env python3
"""Isolated Python owner used by the exact Phase 6 capacity gate.

The HTTP shell is deliberately test-only.  All durable authorization, tool
acceptance, job execution, Receipt, finalization, and completion work is
delegated to the production services.  The one injected dispatcher maps the
outer Default-Agent write to the existing production effect-probe effect so
the capacity gate measures a real, exact-once business mutation without
depending on a sandbox image or inventing a shadow effect table.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import sys
import tempfile
import threading
import time
import uuid
from urllib.parse import parse_qsl, urlencode, urlparse, urlsplit, urlunsplit

import psycopg
from psycopg import sql

from postgres_test_utils import get_postgres_test_dsn


SERVICE_TOKEN = "python-service-token-at-least-32-characters"
DERIVATION_KEY = "phase6-capacity-derivation-key-at-least-32-bytes"


def _schema_dsn(dsn: str, schema: str) -> str:
    parts = urlsplit(dsn)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != "options"]
    query.append(("options", f"-csearch_path={schema}"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _uuid7() -> str:
    timestamp_ms = int(time.time() * 1000) & ((1 << 48) - 1)
    random_bits = int.from_bytes(secrets.token_bytes(10), "big")
    value = timestamp_ms << 80
    value |= 0x7 << 76
    value |= ((random_bits >> 62) & 0xFFF) << 64
    value |= 0b10 << 62
    value |= random_bits & ((1 << 62) - 1)
    return str(uuid.UUID(int=value))


class CapacityOwner:
    def __init__(self) -> None:
        base_dsn = get_postgres_test_dsn()
        self.base_dsn = base_dsn
        self.schema_created = False
        self.schema = os.environ.get(
            "PHASE6_CAPACITY_PYTHON_SCHEMA",
            f"agent_phase6_capacity_py_{uuid.uuid4().hex}",
        )
        if re.fullmatch(r"[a-z][a-z0-9_]{0,62}", self.schema) is None:
            raise RuntimeError("agent_runtime_capacity_python_schema_invalid")
        self.storage_root = Path(tempfile.mkdtemp(prefix="yxdp2-phase6-capacity-"))
        try:
            self._initialize()
        except BaseException:
            self.cleanup()
            raise

    def _initialize(self) -> None:
        with psycopg.connect(self.base_dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
            self.schema_created = True
        os.environ["PG_DSN"] = _schema_dsn(self.base_dsn, self.schema)
        os.environ["AGENT_RUNTIME_PG_SCHEMA"] = self.schema
        os.environ["AGENT_RUNTIME_ENABLED"] = "true"
        os.environ["AGENT_RUNTIME_TEST_ONLY_EFFECT_PROBE_ENABLED"] = "true"
        os.environ["AGENT_RUNTIME_NODE_SERVICE_TOKEN"] = "node-service-token-at-least-32-characters"
        os.environ["AGENT_RUNTIME_PYTHON_SERVICE_TOKEN"] = SERVICE_TOKEN
        os.environ["AGENT_RUNTIME_GRANT_DERIVATION_KEY"] = DERIVATION_KEY
        os.environ["STORAGE_ROOT"] = str(self.storage_root)

        from app.core.config import get_settings
        from app.core.database import close_pool
        from app.core.database_pg import get_engine, init_pg_tables

        close_pool()
        get_settings.cache_clear()
        if get_engine.cache_info().currsize:
            get_engine().dispose()
        get_engine.cache_clear()
        init_pg_tables()

        self._lock = threading.Lock()
        self.outer: dict[str, dict[str, object]] = {}
        self.model_calls: dict[str, int] = {}
        self.crash_run_id: str | None = None
        self.crash_invocation_id: str | None = None
        self.crash_response_dropped = False
        self.crash_effect_after_commit: int | None = None
        self.crash_effect_at_reconcile: int | None = None
        self.receipt_lookups = 0
        self.executor_results: list[dict[str, object]] = []
        self.errors: list[str] = []

    def connection(self):
        from app.core.database import get_conn

        return get_conn()

    def setup(self, count: int) -> dict[str, object]:
        from app.services.agent_capability_grant_service import issue_grant
        from app.services.agent_runtime_chat_adapter import accept_turn
        from app.services.agent_session_binding_service import (
            activate_run_binding,
            activate_session_binding,
            create_run_binding,
            create_session_binding,
        )
        from app.services.agent_tool_gateway_service import create_effect_probe

        now = datetime.now(timezone.utc)
        items: list[dict[str, object]] = []
        with self.connection() as conn:
            for index in range(count):
                chat_session_id = f"capacity-write-chat-{index}"
                runtime_session_id = f"capacity-write-session-{index}"
                client_message_id = f"capacity-write-client-{index}"
                conn.execute(
                    """INSERT INTO chat_sessions
                         (session_id,title,user_id,status,message_count,runtime_kind,
                          runtime_lifecycle_state,runtime_assigned_at,created_at,updated_at)
                       VALUES (%s,%s,%s,'active',0,'pi_v1','open',%s,%s,%s)""",
                    (
                        chat_session_id,
                        f"Capacity write {index}",
                        "capacity-user",
                        now,
                        _iso(now),
                        _iso(now),
                    ),
                )
                session = create_session_binding(
                    conn,
                    request_id=f"capacity-session-request-{index}",
                    session_id=runtime_session_id,
                    subject_user_id="capacity-user",
                    department_id="capacity-department",
                    resource_kind="chat_session",
                    resource_id=chat_session_id,
                    runtime_profile="default_agent_v1",
                    owner_id=f"capacity-session-owner-{index}",
                    lease_expires_at=now + timedelta(seconds=30),
                    allow_default_agent=True,
                )
                activate_session_binding(
                    conn,
                    session_id=str(session["session_id"]),
                    owner_id=f"capacity-session-owner-{index}",
                    now=now,
                )
                turn = accept_turn(
                    conn,
                    chat_session_id=chat_session_id,
                    runtime_session_id=runtime_session_id,
                    client_message_id=client_message_id,
                    content=f"commit capacity governed write {index}",
                    dispatch_context={
                        "subject_user_id": "capacity-user",
                        "caller_role": "member",
                        "runtime_file_ids": [],
                        "kb_scope": {"mode": "capacity"},
                    },
                    request_identity={"capacity_index": index},
                )
                runtime_run_id = str(turn["runtime_run_id_planned"])
                grant = issue_grant(
                    conn,
                    subject_user_id="capacity-user",
                    department_id="capacity-department",
                    allowed_tools=["write_file"],
                    resource_scope={"resource_kind": "chat_session", "resource_ids": [chat_session_id]},
                    max_effect="artifact_write",
                    expires_at=now + timedelta(minutes=15),
                    now=now,
                    derivation_key=DERIVATION_KEY,
                )

                probe_id = str(uuid.uuid4())
                inner_session_id = f"capacity-effect-session-{index}"
                inner_run_id = f"capacity-effect-run-{index}"
                inner_attempt_id = f"capacity-effect-attempt-{index}"
                inner_invocation_id = _uuid7()
                create_effect_probe(
                    conn,
                    probe_id=probe_id,
                    owner_user_id="capacity-user",
                    owner_department_id="capacity-department",
                    allow_test_only=True,
                )
                inner_session = create_session_binding(
                    conn,
                    request_id=f"capacity-effect-session-request-{index}",
                    session_id=inner_session_id,
                    subject_user_id="capacity-user",
                    department_id="capacity-department",
                    resource_kind="effect_probe",
                    resource_id=probe_id,
                    runtime_profile="effect_probe_v1",
                    owner_id=f"capacity-effect-session-owner-{index}",
                    lease_expires_at=now + timedelta(seconds=30),
                    allow_effect_probe=True,
                )
                activate_session_binding(
                    conn,
                    session_id=str(inner_session["session_id"]),
                    owner_id=f"capacity-effect-session-owner-{index}",
                    now=now,
                )
                inner_grant = issue_grant(
                    conn,
                    subject_user_id="capacity-user",
                    department_id="capacity-department",
                    allowed_tools=["effect_probe.increment"],
                    resource_scope={"resource_kind": "effect_probe", "resource_ids": [probe_id]},
                    max_effect="external_write",
                    expires_at=now + timedelta(minutes=15),
                    now=now,
                    derivation_key=DERIVATION_KEY,
                )
                inner_prepare = {
                    "run_id": inner_run_id,
                    "session_id": inner_session_id,
                    "initial_messages": [{"role": "user", "content": "capacity exact once", "timestamp": 1}],
                    "initial_grant_id": inner_grant["grant_id"],
                    "prepare_request_id": f"capacity-effect-prepare-{index}",
                }
                inner_binding = create_run_binding(
                    conn,
                    body=inner_prepare,
                    initial_grant_id=str(inner_grant["grant_id"]),
                    owner_id=f"capacity-effect-run-owner-{index}",
                    lease_expires_at=now + timedelta(seconds=30),
                )
                activate_run_binding(
                    conn,
                    binding=inner_binding,
                    lookup={
                        "run_id": inner_run_id,
                        "session_id": inner_session_id,
                        "prepare_request_id": inner_prepare["prepare_request_id"],
                        "prepare_request_hash": inner_binding["prepare_request_hash"],
                        "initial_grant_id": inner_grant["grant_id"],
                        "operation_id": f"capacity-effect-operation-{index}",
                        "attempt_id": inner_attempt_id,
                    },
                    owner_id=f"capacity-effect-run-owner-{index}",
                    now=now,
                )
                state: dict[str, object] = {
                    "index": index,
                    "chat_session_id": chat_session_id,
                    "runtime_session_id": runtime_session_id,
                    "runtime_run_id": runtime_run_id,
                    "client_message_id": client_message_id,
                    "grant_id": str(grant["grant_id"]),
                    "grant_token": str(grant["grant_token"]),
                    "grant_expires_at": _iso(now + timedelta(minutes=15)),
                    "probe_id": probe_id,
                    "inner_run_id": inner_run_id,
                    "inner_attempt_id": inner_attempt_id,
                    "inner_invocation_id": inner_invocation_id,
                    "inner_grant_id": str(inner_grant["grant_id"]),
                    "inner_grant_token": str(inner_grant["grant_token"]),
                }
                self.outer[runtime_run_id] = state
                items.append({
                    key: state[key]
                    for key in (
                        "index", "chat_session_id", "runtime_session_id", "runtime_run_id",
                        "grant_id", "grant_token", "grant_expires_at",
                    )
                })
            conn.commit()
        self.crash_run_id = str(items[0]["runtime_run_id"]) if items else None
        return {"schema": self.schema, "items": items, "crash_run_id": self.crash_run_id}

    def activate_outer_run(self, body: dict[str, object]) -> dict[str, object]:
        from app.services.agent_session_binding_service import activate_run_binding, create_run_binding

        run_id = str(body["run_id"])
        state = self.outer[run_id]
        prepare = {
            "run_id": run_id,
            "session_id": str(state["runtime_session_id"]),
            "initial_messages": list(body["initial_messages"]),
            "initial_grant_id": str(state["grant_id"]),
            "prepare_request_id": str(body["prepare_request_id"]),
        }
        now = datetime.now(timezone.utc)
        with self.connection() as conn:
            binding = create_run_binding(
                conn,
                body=prepare,
                initial_grant_id=str(state["grant_id"]),
                owner_id=f"capacity-outer-run-owner-{state['index']}",
                lease_expires_at=now + timedelta(seconds=30),
            )
            activated = activate_run_binding(
                conn,
                binding=binding,
                lookup={
                    "run_id": run_id,
                    "session_id": state["runtime_session_id"],
                    "prepare_request_id": body["prepare_request_id"],
                    "prepare_request_hash": body["prepare_request_hash"],
                    "initial_grant_id": state["grant_id"],
                    "operation_id": body["operation_id"],
                    "attempt_id": body["attempt_id"],
                },
                owner_id=f"capacity-outer-run-owner-{state['index']}",
                now=now,
            )
            conn.commit()
            return dict(activated)

    def _effect_count(self, probe_id: str) -> int:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT effect_count FROM agent_effect_probes WHERE probe_id=%s",
                (probe_id,),
            ).fetchone()
        return int(row["effect_count"] if isinstance(row, dict) else row[0])

    def dispatch_effect(self, invocation: dict[str, object]):
        from app.services.agent_runtime_contracts import canonical_domain_hash
        from app.services.agent_tool_gateway_service import invoke_tool

        state = self.outer[str(invocation["run_id"])]
        now = datetime.now(timezone.utc)
        body: dict[str, object] = {
            "schema_version": "agent-runtime.v1",
            "invocation_id": state["inner_invocation_id"],
            "run_id": state["inner_run_id"],
            "attempt_id": state["inner_attempt_id"],
            "tool_batch_id": f"capacity-effect-batch-{state['index']}",
            "tool_batch_size": 1,
            "tool_batch_index": 0,
            "tool_name": "effect_probe.increment",
            "args": {"probe_id": state["probe_id"]},
            "args_hash": "0" * 64,
            "grant_id": state["inner_grant_id"],
            "grant_token": state["inner_grant_token"],
            "deadline_at": _iso(now + timedelta(minutes=5)),
            "cancellation_id": f"cancel:{state['inner_invocation_id']}",
            "replay_policy": "safe",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        try:
            with self.connection() as conn:
                receipt = invoke_tool(
                    conn,
                    body=body,
                    grant_token=str(state["inner_grant_token"]),
                    now=now,
                    allow_test_only=True,
                    derivation_key=DERIVATION_KEY,
                )
                conn.commit()
        except Exception as exc:
            self.errors.append(f"dispatch_effect {invocation['invocation_id']}: {type(exc).__name__}: {exc}")
            raise
        return ({
            "ok": receipt["status"] == "succeeded",
            "probe_id": state["probe_id"],
            "effect_count": receipt["result"].get("effect_count"),
            "production_effect_receipt_ref": receipt["receipt_id"],
        }, None)

    def execute_outer(self, invocation_id: str) -> dict[str, object]:
        from app.services.agent_default_tool_executor_service import execute_agent_runtime_tool_job_sync

        result = execute_agent_runtime_tool_job_sync(
            invocation_id,
            worker_id=f"capacity-python-owner-{invocation_id}",
            dispatcher=self.dispatch_effect,
        )
        self.executor_results.append(dict(result))
        return result

    def record_model(self, request: dict[str, object]) -> tuple[int, str]:
        run_id = str(request["run_id"])
        with self._lock:
            call = self.model_calls.get(run_id, 0) + 1
            self.model_calls[run_id] = call
        audit_id = f"capacity-audit-{self.outer[run_id]['index']}-{call}"
        now = datetime.now(timezone.utc)
        with self.connection() as conn:
            conn.execute(
                """INSERT INTO llm_call_audit (
                     audit_call_id,logical_call_id,retry_index,source_kind,source_id,run_id,
                     task_name,capability,provider_id,provider_name,api_base_fingerprint,
                     model_id,model_alias,model_name,config_version,status_code,created_at
                   ) VALUES (%s,%s,0,'agent_runtime_run',%s,%s,
                             'default_agent_turn_v1','chat','capacity-provider','capacity-provider','capacity-fingerprint',
                             'capacity-model','capacity-model','capacity-model',1,200,%s)""",
                (audit_id, str(request["logical_call_id"]), run_id, run_id, now),
            )
            conn.commit()
        return call, audit_id

    def evidence(self) -> dict[str, object]:
        crash_probe = str(self.outer.get(str(self.crash_run_id), {}).get("probe_id") or "")
        with self.connection() as conn:
            row = conn.execute(
                """SELECT
                     (SELECT count(*) FROM domain_tool_invocations WHERE tool_name='write_file') AS invocations,
                     (SELECT count(*) FROM domain_tool_jobs job JOIN domain_tool_invocations inv
                        ON inv.invocation_id=job.invocation_id WHERE inv.tool_name='write_file') AS jobs,
                     (SELECT count(*) FROM domain_tool_receipts receipt JOIN domain_tool_invocations inv
                        ON inv.invocation_id=receipt.invocation_id WHERE inv.tool_name='write_file') AS receipts,
                     (SELECT COALESCE(sum(effect_count),0) FROM agent_effect_probes) AS effects,
                     (SELECT count(*) FROM completion_receipts
                        WHERE completion_kind='default_agent_turn_v1' AND qualified=TRUE) AS completions,
                     (SELECT count(*) FROM assistant_finalization_receipts) AS finalizations,
                     (SELECT count(*) FROM domain_tool_jobs WHERE state <> 'terminal') AS pending_jobs,
                     (SELECT count(*) FROM agent_host_runs WHERE state <> 'terminal') AS active_hosts"""
            ).fetchone()
            per_effect = conn.execute(
                "SELECT probe_id,effect_count,source_invocation_id FROM agent_effect_probes ORDER BY probe_id"
            ).fetchall()
        normalized = dict(row) if isinstance(row, dict) else {}
        return {
            **{key: int(value) for key, value in normalized.items()},
            "per_effect": [dict(item) for item in per_effect],
            "crash_run_id": self.crash_run_id,
            "crash_invocation_id": self.crash_invocation_id,
            "crash_response_dropped": self.crash_response_dropped,
            "crash_effect_after_commit": self.crash_effect_after_commit,
            "crash_effect_at_reconcile": self.crash_effect_at_reconcile,
            "crash_reconcile_effect_delta": (
                None
                if self.crash_effect_after_commit is None or self.crash_effect_at_reconcile is None
                else self.crash_effect_at_reconcile - self.crash_effect_after_commit
            ),
            "crash_probe_effect": self._effect_count(crash_probe) if crash_probe else None,
            "receipt_lookups": self.receipt_lookups,
            "executor_results": list(self.executor_results),
            "errors": list(self.errors),
        }

    def cleanup(self) -> None:
        try:
            try:
                from app.core.config import get_settings
                from app.core.database import close_pool
                from app.core.database_pg import get_engine

                close_pool()
                get_settings.cache_clear()
                if get_engine.cache_info().currsize:
                    get_engine().dispose()
                get_engine.cache_clear()
            finally:
                if self.schema_created:
                    with psycopg.connect(self.base_dsn, autocommit=True) as conn:
                        conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(self.schema)))
                    self.schema_created = False
        finally:
            shutil.rmtree(self.storage_root, ignore_errors=True)


class Handler(BaseHTTPRequestHandler):
    owner: CapacityOwner
    server_version = "yxdp2-phase6-capacity"

    def log_message(self, _format: str, *_args: object) -> None:
        return

    def _body(self) -> dict[str, object]:
        length = int(self.headers.get("content-length") or "0")
        return json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

    def _json(self, value: object, status: int = 200) -> None:
        payload = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _authorized(self) -> bool:
        if self.headers.get("authorization") == f"Bearer {SERVICE_TOKEN}":
            return True
        self._json({"detail": {"code": "agent_runtime_service_auth_required"}}, 401)
        return False

    def _drop_response(self) -> None:
        self.close_connection = True
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.connection.close()

    def do_GET(self) -> None:  # noqa: N802
        try:
            parsed = urlparse(self.path)
            if parsed.path == "/fixture/info":
                self._json({"schema": self.owner.schema})
                return
            if parsed.path == "/fixture/evidence":
                self._json(self.owner.evidence())
                return
            if not self._authorized():
                return
            if parsed.path in {
                "/internal/agent-runtime/v1/recovery-ready",
                "/internal/agent-runtime/v1/receipt-recovery-ready",
                "/internal/agent-runtime/v1/ready",
            }:
                self._json({"ready": True})
                return
            if parsed.path.startswith("/internal/agent-runtime/v1/sessions/") and parsed.path.endswith(
                "/execution-profile"
            ):
                from app.services.agent_session_binding_service import get_session_execution_profile

                session_id = parsed.path.split("/")[-2]
                with self.owner.connection() as conn:
                    profile = get_session_execution_profile(conn, session_id=session_id)
                self._json(profile if profile is not None else {"detail": {"code": "not_found"}}, 200 if profile else 404)
                return
            if parsed.path.startswith("/internal/agent-runtime/v1/tool-invocations/") and parsed.path.endswith(
                "/receipt"
            ):
                from app.services.agent_tool_gateway_service import get_tool_receipt

                invocation_id = parsed.path.split("/")[-2]
                query = dict(parse_qsl(parsed.query))
                with self.owner.connection() as conn:
                    receipt = get_tool_receipt(
                        conn,
                        invocation_id=invocation_id,
                        run_id=str(query.get("run_id") or ""),
                        attempt_id=str(query.get("attempt_id") or ""),
                        allow_default_agent=True,
                    )
                self.owner.receipt_lookups += 1
                if invocation_id == self.owner.crash_invocation_id and self.owner.crash_run_id is not None:
                    probe = str(self.owner.outer[self.owner.crash_run_id]["probe_id"])
                    self.owner.crash_effect_at_reconcile = self.owner._effect_count(probe)
                self._json(receipt if receipt is not None else {"detail": {"code": "not_found"}}, 200 if receipt else 404)
                return
            if parsed.path.startswith("/internal/agent-runtime/v1/tool-invocations/"):
                from app.services.agent_runtime_async_tool_service import get_async_tool_status

                invocation_id = parsed.path.split("/")[-1]
                with self.owner.connection() as conn:
                    status, payload = get_async_tool_status(conn, invocation_id=invocation_id)
                self._json(payload, status)
                return
            if parsed.path.startswith("/internal/agent-runtime/v1/runs/") and parsed.path.endswith(
                "/finalization-context"
            ):
                from app.services.agent_default_finalizer_service import get_default_agent_finalization_context

                run_id = parsed.path.split("/")[-2]
                query = dict(parse_qsl(parsed.query))
                with self.owner.connection() as conn:
                    context = get_default_agent_finalization_context(
                        conn,
                        run_id=run_id,
                        attempt_id=str(query.get("attempt_id") or ""),
                        allow_default_agent=True,
                    )
                self._json(context)
                return
            self._json({"detail": {"code": "not_found"}}, 404)
        except Exception as exc:  # noqa: BLE001
            self.owner.errors.append(f"GET {self.path}: {type(exc).__name__}: {exc}")
            self._json({"detail": {"code": str(exc)[:160] or type(exc).__name__}}, int(getattr(exc, "status_code", 500)))

    def do_POST(self) -> None:  # noqa: N802
        try:
            parsed = urlparse(self.path)
            body = self._body()
            if parsed.path == "/fixture/setup":
                self._json(self.owner.setup(int(body.get("count") or 0)))
                return
            if parsed.path == "/fixture/activate-run":
                self._json(self.owner.activate_outer_run(body))
                return
            if not self._authorized():
                return
            if parsed.path.startswith("/internal/agent-runtime/v1/runs/") and parsed.path.endswith("/host/start"):
                from app.services.agent_runtime_phase6_host_service import create_default_host_run_from_binding

                run_id = parsed.path.split("/")[-3]
                with self.owner.connection() as conn:
                    row = create_default_host_run_from_binding(
                        conn,
                        runtime_run_id=run_id,
                        attempt_id=str(body["attempt_id"]),
                        allow_default_agent=True,
                    )
                    conn.commit()
                self._json({
                    "schema_version": "agent-runtime.v1",
                    "run_id": run_id,
                    "attempt_id": str(row["attempt_id"]),
                    "state": str(row["state"]),
                    "state_version": int(row["state_version"]),
                    "current_round": int(row["current_round"]),
                })
                return
            if "/host/rounds/" in parsed.path and parsed.path.endswith("/start"):
                from app.services.agent_runtime_phase6_host_service import start_host_round

                parts = parsed.path.split("/")
                run_id = parts[-5]
                round_number = int(parts[-2])
                with self.owner.connection() as conn:
                    result = start_host_round(
                        conn,
                        runtime_run_id=run_id,
                        attempt_id=str(body["attempt_id"]),
                        round_number=round_number,
                        request_hash=str(body["request_hash"]),
                    )
                    conn.commit()
                self._json(result)
                return
            if parsed.path == "/internal/agent-runtime/v1/model/stream":
                call, audit_id = self.owner.record_model(body)
                logical_call_id = str(body["logical_call_id"])
                run_id = str(body["run_id"])
                if call == 1:
                    events = [
                        {
                            "schema_version": "agent-runtime.v1",
                            "event": "model.tool_call_start",
                            "logical_call_id": logical_call_id,
                            "id": f"capacity-write-{self.owner.outer[run_id]['index']}",
                            "name": "write_file",
                        },
                        {
                            "schema_version": "agent-runtime.v1",
                            "event": "model.tool_call_done",
                            "logical_call_id": logical_call_id,
                            "id": f"capacity-write-{self.owner.outer[run_id]['index']}",
                            "name": "write_file",
                            "args": {
                                "path": f"/output/capacity-{self.owner.outer[run_id]['index']}.txt",
                                "content": "capacity governed write",
                            },
                        },
                    ]
                    stop_reason = "toolUse"
                else:
                    events = [{
                        "schema_version": "agent-runtime.v1",
                        "event": "model.delta",
                        "logical_call_id": logical_call_id,
                        "text": f"Capacity governed write {self.owner.outer[run_id]['index']} completed.",
                    }]
                    stop_reason = "stop"
                events.append({
                    "schema_version": "agent-runtime.v1",
                    "event": "model.terminal",
                    "logical_call_id": logical_call_id,
                    "stop_reason": stop_reason,
                    "error_code": None,
                    "receipt": {
                        "schema_version": "agent-runtime.v1",
                        "logical_call_id": logical_call_id,
                        "audit_call_id": audit_id,
                        "request_hash": "a" * 64,
                        "provider_id": "capacity-provider",
                        "model_id": "capacity-model",
                        "model_name": "capacity-model",
                        "config_version": 1,
                        "task_name": "default_agent_turn_v1",
                        "route_binding_id": "capacity-route",
                        "route_binding_epoch": 1,
                        "retry_index": 0,
                        "status": "succeeded",
                        "usage": {
                            "input_tokens": 5,
                            "output_tokens": 3,
                            "total_tokens": 8,
                            "usage_unavailable": False,
                        },
                        "elapsed_ms": 4,
                        "created_at": _iso(datetime.now(timezone.utc)),
                    },
                })
                payload = "".join(
                    f"data: {json.dumps(event, ensure_ascii=False, separators=(',', ':'))}\n\n"
                    for event in events
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if parsed.path == "/internal/agent-runtime/v1/tools/invoke":
                from app.services.agent_runtime_async_tool_service import accept_async_tool

                grant_token = str(self.headers.get("x-agent-grant-token") or "")
                with self.owner.connection() as conn:
                    acceptance = accept_async_tool(
                        conn,
                        body=body,
                        grant_token=grant_token,
                        derivation_key=DERIVATION_KEY,
                        allow_async=True,
                    )
                    conn.commit()
                self.owner.execute_outer(str(body["invocation_id"]))
                if str(body["run_id"]) == self.owner.crash_run_id and not self.owner.crash_response_dropped:
                    self.owner.crash_invocation_id = str(body["invocation_id"])
                    probe = str(self.owner.outer[str(body["run_id"])]["probe_id"])
                    self.owner.crash_effect_after_commit = self.owner._effect_count(probe)
                    self.owner.crash_response_dropped = True
                    self._drop_response()
                    return
                self._json(acceptance, 202)
                return
            if parsed.path.startswith("/internal/agent-runtime/v1/runs/") and parsed.path.endswith(
                "/finalize-assistant"
            ):
                from app.services.agent_default_finalizer_service import finalize_default_agent_assistant

                run_id = parsed.path.split("/")[-2]
                with self.owner.connection() as conn:
                    receipt = finalize_default_agent_assistant(
                        conn,
                        run_id=run_id,
                        body=body,
                        allow_default_agent=True,
                    )
                    conn.commit()
                self._json(receipt)
                return
            if parsed.path == "/internal/agent-runtime/v1/completions/verify":
                from app.services.agent_completion_service import verify_completion

                with self.owner.connection() as conn:
                    receipt = verify_completion(conn, body=body, allow_default_agent=True)
                    conn.commit()
                self._json(receipt)
                return
            self._json({"detail": {"code": "not_found"}}, 404)
        except Exception as exc:  # noqa: BLE001
            deadline_detail = ""
            if parsed.path == "/internal/agent-runtime/v1/tools/invoke" and body.get("deadline_at"):
                try:
                    proposed = datetime.fromisoformat(
                        str(body["deadline_at"]).replace("Z", "+00:00")
                    )
                    deadline_detail = (
                        f" proposed_deadline_ms_from_server_now="
                        f"{(proposed - datetime.now(timezone.utc)).total_seconds() * 1000:.3f}"
                    )
                except (TypeError, ValueError):
                    deadline_detail = " proposed_deadline_invalid"
            self.owner.errors.append(
                f"POST {self.path}: {type(exc).__name__}: {exc}{deadline_detail}"
            )
            self._json({"detail": {"code": str(exc)[:160] or type(exc).__name__}}, int(getattr(exc, "status_code", 500)))


def main() -> int:
    owner = CapacityOwner()
    server = None
    try:
        Handler.owner = owner
        server = ThreadingHTTPServer(("0.0.0.0", 0), Handler)
        stopping = threading.Event()

        def stop(_signum: int, _frame: object) -> None:
            if stopping.is_set():
                return
            stopping.set()
            threading.Thread(target=server.shutdown, daemon=True).start()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        port = int(server.server_address[1])
        print(f"PHASE6_CAPACITY_GATEWAY=http://127.0.0.1:{port} SCHEMA={owner.schema}", flush=True)
        server.serve_forever(poll_interval=0.1)
    finally:
        try:
            if server is not None:
                server.server_close()
        finally:
            owner.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
