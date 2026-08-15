#!/usr/bin/env python3
"""Run the Phase 5 host E2E in an isolated schema and call no business operation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import uuid

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.core.config import get_settings
from app.core.database import get_conn
from app.services.agent_authoring_revision_service import create_authoring_draft
from app.services.agent_capability_grant_service import issue_grant
from app.services.agent_completion_service import verify_completion
from app.services.agent_runtime_contracts import canonical_domain_hash
from app.services.agent_session_binding_service import (
    activate_run_binding,
    activate_session_binding,
    create_run_binding,
    create_session_binding,
)
from app.services.agent_tool_gateway_service import invoke_tool
from app.services.managed_external_connection_service import (
    build_operation_catalog,
    check_connection,
    create_connection,
)


def _schema_dsn(dsn: str, schema: str) -> str:
    parts = urlsplit(dsn)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.append(("options", f"-csearch_path={schema}"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _clear_database_caches() -> None:
    from app.core import database_pg

    get_settings.cache_clear()
    if database_pg.get_engine.cache_info().currsize:
        database_pg.get_engine().dispose()
    database_pg.get_engine.cache_clear()


def _candidate(connection_id: str, operation_id: str) -> dict:
    return {
        "object_type": "skill",
        "display_name": "Phase 5 外部目录保持验证",
        "description": "验证 Authoring 修订保留现有外部操作绑定但绝不调用该操作",
        "skill_spec": {
            "runtime_mode": "default",
            "input_schema": {
                "fields": [{
                    "key": "case_text", "label": "病历文本", "type": "textarea", "required": True,
                }],
            },
            "output_schema": {
                "fields": [],
                "model_config": {},
                "result_contract": {"kind": "text", "description": "审查结果"},
            },
            "prompt_template": "仅依据输入和证据进行审核。",
            "external_operations": [{
                "connection_id": connection_id,
                "operation_id": operation_id,
            }],
        },
        "environment_requirements": [],
    }


def _invocation(
    *,
    invocation_id: str,
    tool_name: str,
    args: dict,
    grant_id: str,
    grant_token: str,
    now: datetime,
) -> dict:
    body = {
        "schema_version": "agent-runtime.v1",
        "invocation_id": invocation_id,
        "run_id": "phase5-validation-run",
        "attempt_id": "phase5-validation-attempt",
        "tool_batch_id": f"batch-{invocation_id}",
        "tool_batch_size": 1,
        "tool_batch_index": 0,
        "tool_name": tool_name,
        "args": args,
        "args_hash": "0" * 64,
        "grant_id": grant_id,
        "grant_token": grant_token,
        "deadline_at": (now + timedelta(minutes=5)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
        "cancellation_id": f"cancel:{invocation_id}",
        "replay_policy": "safe",
    }
    body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
    return body


def main() -> int:
    base_dsn = get_settings().pg_dsn
    with psycopg.connect(base_dsn, row_factory=dict_row) as conn:
        user = conn.execute(
            """
            SELECT user_id, role, department
            FROM users
            WHERE role <> 'admin' AND department IS NOT NULL AND btrim(department) <> ''
            ORDER BY CASE WHEN role = 'member' THEN 0 ELSE 1 END, user_id
            LIMIT 1
            """
        ).fetchone()
    if user is None:
        raise RuntimeError("phase5_validation_department_user_missing")

    observed_paths: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            observed_paths.append(self.path)
            payload = json.dumps({"ok": True}, separators=(",", ":")).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _format: str, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    suffix = uuid.uuid4().hex[:12]
    schema = f"agent_phase5_validation_{suffix}"
    connection_id = f"phase5_loopback_{suffix}"
    operation_id = "read_never_called"
    original_dsn = os.environ.get("PG_DSN")
    cleanup = False
    result: dict[str, object] = {}
    try:
        with psycopg.connect(base_dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        os.environ["PG_DSN"] = _schema_dsn(base_dsn, schema)
        _clear_database_caches()
        from app.core.database_pg import init_pg_tables

        init_pg_tables()
        now = datetime.now(timezone.utc)
        derivation_key = "phase5-validation-derivation-key-at-least-32-bytes"
        with get_conn() as conn:
            created_connection = create_connection(
                conn,
                {
                    "connection_id": connection_id,
                    "display_name": "Phase 5 loopback validation",
                    "base_url": f"http://127.0.0.1:{server.server_port}",
                    "auth_type": "none",
                    "auth_config": {},
                    "operations": [{
                        "operation_id": operation_id,
                        "display_name": "Never called read operation",
                        "status": "active",
                        "effect": "read",
                        "method": "GET",
                        "path": "/business/never-called",
                        "request_fields": [],
                        "response_format": "json",
                        "response_fields": [{
                            "field_key": "ok",
                            "display_name": "OK",
                            "type": "boolean",
                            "required": True,
                            "source_path": ["ok"],
                        }],
                        "sample_response": {"ok": True},
                    }],
                },
                actor=str(user["user_id"]),
            )
            checked = check_connection(conn, connection_id, actor=str(user["user_id"]))
            catalog = build_operation_catalog(conn)
            if observed_paths != ["/"]:
                raise RuntimeError(f"phase5_validation_unexpected_http_paths:{observed_paths!r}")
            if not checked["check_result"]["ok"]:
                raise RuntimeError("phase5_validation_connection_check_failed")
            if checked["last_checked_revision"] != checked["config_revision"]:
                raise RuntimeError("phase5_validation_connection_revision_mismatch")
            catalog_binding = next(
                operation
                for connection in catalog["connections"]
                if connection["connection_id"] == connection_id
                for operation in connection["operations"]
                if operation["operation_id"] == operation_id
            )

            draft = create_authoring_draft(
                conn,
                create_request_id=str(uuid.uuid4()),
                candidate_snapshot=_candidate(connection_id, operation_id),
                owner_user_id=str(user["user_id"]),
                owner_department_id=str(user["department"]),
                now=now,
                allow_authoring=True,
            )
            session = create_session_binding(
                conn,
                request_id="phase5-validation-session-request",
                session_id="phase5-validation-session",
                subject_user_id=str(user["user_id"]),
                department_id=str(user["department"]),
                resource_kind="authoring_draft",
                resource_id=str(draft["draft_id"]),
                runtime_profile="authoring_revision_v1",
                owner_id="phase5-validation-session-owner",
                lease_expires_at=now + timedelta(seconds=30),
                allow_authoring=True,
            )
            activate_session_binding(
                conn,
                session_id=str(session["session_id"]),
                owner_id="phase5-validation-session-owner",
                now=now,
            )
            grant = issue_grant(
                conn,
                subject_user_id=str(user["user_id"]),
                department_id=str(user["department"]),
                allowed_tools=["authoring.draft.get", "authoring.draft.revise"],
                resource_scope={"resource_kind": "authoring_draft", "resource_ids": [str(draft["draft_id"])]},
                max_effect="draft_write",
                expires_at=now + timedelta(minutes=15),
                now=now,
                derivation_key=derivation_key,
            )
            prepare = {
                "run_id": "phase5-validation-run",
                "session_id": "phase5-validation-session",
                "initial_messages": [{"role": "user", "content": "revise identity only", "timestamp": 1}],
                "initial_grant_id": str(grant["grant_id"]),
                "prepare_request_id": "phase5-validation-prepare",
            }
            run = create_run_binding(
                conn,
                body=prepare,
                initial_grant_id=str(grant["grant_id"]),
                owner_id="phase5-validation-run-owner",
                lease_expires_at=now + timedelta(seconds=30),
            )
            activate_run_binding(
                conn,
                binding=run,
                lookup={
                    "run_id": "phase5-validation-run",
                    "session_id": "phase5-validation-session",
                    "prepare_request_id": "phase5-validation-prepare",
                    "prepare_request_hash": run["prepare_request_hash"],
                    "initial_grant_id": str(grant["grant_id"]),
                    "operation_id": "phase5-validation-operation",
                    "attempt_id": "phase5-validation-attempt",
                },
                owner_id="phase5-validation-run-owner",
                now=now,
            )
            get_body = _invocation(
                invocation_id="018f47a1-7b2c-7abc-8def-2234567890ab",
                tool_name="authoring.draft.get",
                args={"draft_id": str(draft["draft_id"])},
                grant_id=str(grant["grant_id"]),
                grant_token=str(grant["grant_token"]),
                now=now,
            )
            get_receipt = invoke_tool(
                conn,
                body=get_body,
                grant_token=str(grant["grant_token"]),
                now=now,
                allow_authoring=True,
                derivation_key=derivation_key,
            )
            revise_body = _invocation(
                invocation_id="018f47a1-7b2c-7abc-8def-2234567890ac",
                tool_name="authoring.draft.revise",
                args={
                    "draft_id": str(draft["draft_id"]),
                    "base_revision": {
                        "revision": get_receipt["result"]["revision"],
                        "content_hash": get_receipt["result"]["content_hash"],
                    },
                    "commands": [{
                        "name": "set_skill_identity",
                        "arguments": {
                            "display_name": "Phase 5 修订后名称",
                            "description": "只改变身份字段并保留外部操作绑定",
                        },
                    }],
                },
                grant_id=str(grant["grant_id"]),
                grant_token=str(grant["grant_token"]),
                now=now,
            )
            revise_receipt = invoke_tool(
                conn,
                body=revise_body,
                grant_token=str(grant["grant_token"]),
                now=now + timedelta(seconds=1),
                allow_authoring=True,
                derivation_key=derivation_key,
            )
            completion_body = {
                "schema_version": "agent-runtime.v1",
                "verification_id": "verify:phase5-validation",
                "request_hash": "0" * 64,
                "run_id": "phase5-validation-run",
                "completion_kind": "authoring_revision_v1",
                "tool_receipt_refs": [revise_receipt["receipt_id"]],
                "model_receipt_refs": [],
                "business_refs": revise_receipt["business_refs"],
            }
            completion_body["request_hash"] = canonical_domain_hash(
                "completion_request_hash", completion_body,
            )
            completion = verify_completion(
                conn,
                body=completion_body,
                now=now + timedelta(seconds=2),
                allow_authoring=True,
            )
            revisions = conn.execute(
                """
                SELECT revision, snapshot_json, source_invocation_id
                FROM authoring_draft_revisions
                WHERE draft_id = %s ORDER BY revision
                """,
                (draft["draft_id"],),
            ).fetchall()
            outbox_count = conn.execute("SELECT count(*) AS count FROM domain_outbox").fetchone()["count"]
            if len(revisions) != 2 or outbox_count != 1 or not completion["qualified"]:
                raise RuntimeError("phase5_validation_revision_truth_failed")
            before_bindings = revisions[0]["snapshot_json"]["skill_spec"]["external_operations"]
            after_bindings = revisions[1]["snapshot_json"]["skill_spec"]["external_operations"]
            if before_bindings != after_bindings:
                raise RuntimeError("phase5_validation_external_binding_changed")
            if observed_paths != ["/"]:
                raise RuntimeError(f"phase5_validation_business_operation_called:{observed_paths!r}")
            conn.commit()

            result = {
                "schema_version": "phase5-validation.v1",
                "selected_user": {
                    "role": str(user["role"]),
                    "department_present": True,
                    "user_id_sha256": hashlib.sha256(str(user["user_id"]).encode("utf-8")).hexdigest(),
                },
                "loopback_connection": {
                    "status": created_connection["status"],
                    "check_ok": checked["check_result"]["ok"],
                    "config_revision": checked["config_revision"],
                    "last_checked_revision": checked["last_checked_revision"],
                    "catalog_effect": catalog_binding["effect"],
                    "observed_http_paths": list(observed_paths),
                    "business_operation_called": False,
                },
                "authoring": {
                    "revision_count": len(revisions),
                    "external_operation_preserved": before_bindings == after_bindings,
                    "source_invocation_matches": str(revisions[1]["source_invocation_id"]) == revise_body["invocation_id"],
                    "outbox_count": outbox_count,
                    "completion_qualified": completion["qualified"],
                    "applied_or_published": False,
                },
            }
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)
        if original_dsn is None:
            os.environ.pop("PG_DSN", None)
        else:
            os.environ["PG_DSN"] = original_dsn
        _clear_database_caches()
        with psycopg.connect(base_dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
        cleanup = True

    result["cleanup"] = {"isolated_schema_dropped": cleanup}
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
