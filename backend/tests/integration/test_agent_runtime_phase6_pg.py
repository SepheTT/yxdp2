from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from threading import Event, Lock, Thread, current_thread
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import patch
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.services.agent_capability_grant_service import issue_grant
from app.services.agent_completion_service import AgentCompletionError, verify_completion
from app.services.agent_default_finalizer_service import (
    KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE,
    KB_CURRENT_RUN_EVIDENCE_REQUIRED_TEXT,
    KB_EVIDENCE_BINDING_FAILED_TEXT,
    finalize_default_agent_assistant,
)
from app.services.agent_default_finalizer_service import AgentAssistantFinalizationError
from app.services.agent_default_tool_executor_service import (
    _kb_search_invocation_ordinal,
    claim_agent_runtime_tool_job,
    execute_agent_runtime_tool_job_sync,
)
from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs
from app.services.agent_runtime_async_tool_service import (
    AgentAsyncToolError,
    accept_async_tool,
    get_async_tool_status,
    reconcile_async_tool_jobs,
    request_async_tool_cancel,
)
from app.services.agent_runtime_contracts import canonical_domain_hash, canonical_sha256
from app.services.agent_runtime_phase6_host_service import (
    AgentHostPolicyError,
    capability_state_from_json,
    create_default_host_run_from_binding,
    create_host_run,
    orchestration_state_from_json,
    runtime_counters_from_json,
    start_host_round,
)
from app.api.v1.chat import _attach_capability_selection_events
from app.services.agent_session_binding_service import (
    AgentBindingError,
    activate_run_binding,
    activate_session_binding,
    create_run_binding,
    create_session_binding,
    provision_run,
)
from app.services.agent_session_lifecycle_service import (
    create_bulk_delete_request,
    create_lifecycle_operation,
    purge_lifecycle_tombstones,
    reconcile_lifecycle_operations,
)
from app.services.agent_runtime_chat_adapter import (
    AgentChatAdapterError,
    accept_turn,
    dispatch_turn,
    project_terminal_turn,
    reconcile_session,
)
from app.services.agent_runtime_chat_activity_service import project_pi_chat_activity
from app.services.agent_runtime_node_client import AgentRuntimeNodeError
from app.services.knowledge_source_projection_service import (
    RUNTIME_OWNER_TOOL_RUNTIME,
    SCOPE_SYSTEM_KB,
    USAGE_CITATION,
    HostReceiptRegistry,
)


PG_DSN = os.getenv("PG_DSN", DEFAULT_TEST_PG_DSN)


def _available() -> bool:
    try:
        with psycopg.connect(PG_DSN, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _schema_dsn(schema: str) -> str:
    parts = urlsplit(PG_DSN)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.append(("options", f"-csearch_path={schema}"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _clear_caches() -> None:
    from app.core import database, database_pg
    from app.core.config import get_settings

    database.close_pool()
    get_settings.cache_clear()
    if database_pg.get_engine.cache_info().currsize:
        database_pg.get_engine().dispose()
    database_pg.get_engine.cache_clear()


def _capability_state() -> dict:
    return {
        "schema_version": "agent-runtime.v1", "enabled": True, "phase": "idle",
        "current_round": 0, "pending_round": None, "delivered_round": None,
        "pending_candidates": [], "delivered_candidates": [], "frozen_target": None,
        "terminal": False, "terminal_reason": None, "decision_path_committed": False,
        "capability_executed": False, "capability_outcome": None,
        "first_child_skill_id": None, "capability_retryable": False,
        "capability_failure_code": None, "unavailable_matches_seen": [],
    }


def _orchestration_state() -> dict:
    return {
        "schema_version": "agent-runtime.v1", "max_child_runs": 2, "hard_cap": 2,
        "child_runs_started": 0, "max_list_skills_calls": 1, "list_skills_calls": 0,
        "list_skills_keywords_seen": [],
    }


def _runtime_counters() -> dict:
    return {
        "schema_version": "agent-runtime.v1", "tool_calls_executed": 0, "protocol_errors": 0,
        "constrained_stall_rounds": 0, "extraction_done": False,
        "html_output_write_count": 0, "auto_bootstrap_written": False,
        "prewrite_rounds_since_extraction": 0, "shadow_llm_rounds": 0,
        "shadow_frame_total_tool_calls": 0, "shadow_work_tool_calls": 0,
        "shadow_task_ops": 0, "shadow_discovery_ops": 0, "shadow_child_skill_calls": 0,
        "shadow_unknown_tool_calls": 0, "shadow_model_tool_steps_traced": 0,
        "shadow_tool_results_succeeded": 0, "shadow_tool_results_failed": 0,
        "shadow_novel_work_results": 0, "shadow_repeated_work_results": 0,
        "last_tc_sig": None, "tc_repeat_count": 0, "shadow_work_result_digests": [],
    }


class _LifecycleNode:
    def __init__(self, *, cursor_epochs: list[int] | None = None, fail_after_delete_once: bool = False) -> None:
        self.deleted: list[tuple[str, str, int]] = []
        self.delete_attempts: list[tuple[str, str, int]] = []
        self.cursor_epochs = list(cursor_epochs or [3])
        self.fail_after_delete_once = fail_after_delete_once

    def lookup_run(self, run_id: str) -> dict:
        return {"run_id": run_id, "engine_state": "terminal"}

    def cancel_run(self, run_id: str) -> dict:
        return {"run_id": run_id, "cancel_requested": True}

    def committed_messages(self, *, session_id: str, after_seq: int, limit: int) -> dict:
        cursor_epoch = self.cursor_epochs.pop(0) if len(self.cursor_epochs) > 1 else self.cursor_epochs[0]
        return {"session_id": session_id, "cursor_epoch": cursor_epoch, "items": []}

    def delete_session(self, *, session_id: str, request_id: str, expected_cursor_epoch: int) -> dict:
        candidate = (session_id, request_id, expected_cursor_epoch)
        self.delete_attempts.append(candidate)
        if candidate not in self.deleted:
            self.deleted.append(candidate)
        if self.fail_after_delete_once:
            self.fail_after_delete_once = False
            raise AgentRuntimeNodeError("agent_runtime_node_server_error", status_code=503, reachable=True)
        return {"session_id": session_id, "request_id": request_id, "deleted": True, "already_absent": False}


class _AbsentLifecycleNode(_LifecycleNode):
    def committed_messages(self, *, session_id: str, after_seq: int, limit: int) -> dict:
        raise AgentRuntimeNodeError("agent_runtime_node_not_found", status_code=404, reachable=True)


class _CursorFenceNode(_LifecycleNode):
    def delete_session(self, *, session_id: str, request_id: str, expected_cursor_epoch: int) -> dict:
        self.delete_attempts.append((session_id, request_id, expected_cursor_epoch))
        if expected_cursor_epoch == 3:
            raise AgentRuntimeNodeError(
                "agent_runtime_session_delete_precondition_failed",
                status_code=412,
                reachable=True,
            )
        return super().delete_session(
            session_id=session_id,
            request_id=request_id,
            expected_cursor_epoch=expected_cursor_epoch,
        )


class _AlwaysFailNode(_LifecycleNode):
    def delete_session(self, *, session_id: str, request_id: str, expected_cursor_epoch: int) -> dict:
        raise AgentRuntimeNodeError("agent_runtime_node_server_error", status_code=503, reachable=True)


class _ProjectionNode:
    def __init__(self, items: list[dict]) -> None:
        self.items = items

    def committed_messages(self, *, session_id: str, after_seq: int, limit: int) -> dict:
        items = [item for item in self.items if int(item.get("seq") or 0) > after_seq]
        page = items[:limit]
        return {
            "session_id": session_id,
            "cursor_epoch": 1,
            "items": page,
            "next_after_seq": int(page[-1]["seq"]) if page else after_seq,
            "has_more": len(items) > len(page),
        }


class _DispatchNode:
    def __init__(self) -> None:
        self.lock = Lock()
        self.lookups: dict[str, dict] = {}
        self.prepare_calls: dict[str, int] = {}
        self.start_calls: dict[str, int] = {}

    def prepare_run(self, *, session_id: str, body: dict, grant_expires_at: str) -> dict:
        del grant_expires_at
        run_id = str(body["run_id"])
        with self.lock:
            self.prepare_calls[run_id] = self.prepare_calls.get(run_id, 0) + 1
            lookup = {
                "run_id": run_id,
                "session_id": session_id,
                "prepare_request_id": body["prepare_request_id"],
                "prepare_request_hash": canonical_domain_hash("prepare_request_hash", body),
                "initial_grant_id": body["initial_grant_id"],
                "operation_id": f"operation-{run_id}",
                "attempt_id": f"attempt-{run_id}",
                "engine_state": "prepared",
            }
            self.lookups[run_id] = lookup
            return dict(lookup)

    def lookup_run(self, run_id: str) -> dict:
        with self.lock:
            lookup = self.lookups.get(run_id)
            if lookup is None:
                raise AgentRuntimeNodeError(
                    "agent_runtime_node_not_found",
                    status_code=404,
                    reachable=True,
                )
            started = self.start_calls.get(run_id, 0) > 0
            return {**lookup, "engine_state": "running" if started else "prepared"}

    def start_run(self, **kwargs) -> dict:
        run_id = str(kwargs["run_id"])
        with self.lock:
            self.start_calls[run_id] = self.start_calls.get(run_id, 0) + 1
        return {"run_id": run_id, "engine_state": "running"}


_FIXTURE_TABLES = ("agent_entries", "agent_registers", "agent_operation_index")
# Everything that defines the platform schema; a test that changes any of it
# (DDL on a platform table) forces a full rebuild instead of a data reset.
_SCHEMA_SIGNATURE_SQL = """
SELECT md5(coalesce(string_agg(item, '|' ORDER BY item), '')) FROM (
  SELECT 'r:' || c.relname || ':' || c.relkind::text AS item
    FROM pg_class c WHERE c.relnamespace = %(s)s::text::regnamespace
  UNION ALL
  SELECT 'c:' || table_name || '.' || column_name || ':' || data_type || ':'
         || coalesce(column_default, '') || ':' || is_nullable
    FROM information_schema.columns WHERE table_schema = %(s)s::text
  UNION ALL
  SELECT 'i:' || indexname || ':' || indexdef FROM pg_indexes WHERE schemaname = %(s)s::text
  UNION ALL
  SELECT 'k:' || conname || ':' || pg_get_constraintdef(oid)
    FROM pg_constraint WHERE connamespace = %(s)s::text::regnamespace
  UNION ALL
  SELECT 't:' || t.tgname || ':' || t.tgenabled::text || ':' || pg_get_triggerdef(t.oid)
    FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
   WHERE NOT t.tgisinternal AND c.relnamespace = %(s)s::text::regnamespace
  UNION ALL
  SELECT 'p:' || p.proname || ':' || md5(p.prosrc)
    FROM pg_proc p WHERE p.pronamespace = %(s)s::text::regnamespace
) items
"""


@unittest.skipUnless(_available(), "PostgreSQL is required")
class AgentRuntimePhase6PostgresTests(unittest.TestCase):
    """The platform tables are built once per class; every test starts from the
    same post-``init_pg_tables`` state: all rows deleted, the rows that
    initialisation seeds restored, sequences rewound and the test-owned
    runtime tables recreated."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = f"agent_phase6_{uuid.uuid4().hex[:10]}"
        cls.seed_schema = f"{cls.schema}_seed"
        cls._build_schema()

    @classmethod
    def tearDownClass(cls) -> None:
        _clear_caches()
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            cls._drop_schema(conn)

    @classmethod
    def _drop_schema(cls, conn) -> None:
        for name in (cls.schema, cls.seed_schema):
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(name)))

    @classmethod
    def _build_schema(cls) -> None:
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            cls._drop_schema(conn)
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        original = {key: os.environ.get(key) for key in ("PG_DSN", "AGENT_RUNTIME_PG_SCHEMA")}
        os.environ["PG_DSN"] = _schema_dsn(cls.schema)
        os.environ["AGENT_RUNTIME_PG_SCHEMA"] = cls.schema
        try:
            _clear_caches()
            from app.core.database_pg import init_pg_tables
            init_pg_tables()
        finally:
            for key, value in original.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            _clear_caches()
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            schema = sql.Identifier(cls.schema)
            seed = sql.Identifier(cls.seed_schema)
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(seed))
            cls.tables = [row[0] for row in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname=%s ORDER BY tablename", (cls.schema,))]
            cls.seeded_tables = []
            for table in cls.tables:
                name = sql.Identifier(table)
                if conn.execute(sql.SQL("SELECT EXISTS (SELECT 1 FROM {}.{})").format(schema, name)).fetchone()[0]:
                    conn.execute(sql.SQL("CREATE TABLE {}.{} AS TABLE {}.{}").format(seed, name, schema, name))
                    cls.seeded_tables.append(table)
            cls.sequences = conn.execute(
                "SELECT sequencename, start_value, last_value FROM pg_sequences WHERE schemaname=%s",
                (cls.schema,),
            ).fetchall()
            cls.signature = conn.execute(_SCHEMA_SIGNATURE_SQL, {"s": cls.schema}).fetchone()[0]

    @classmethod
    def _reset_schema(cls) -> None:
        """Bring the class schema back to its freshly initialised state.

        TRUNCATE is refused by the terminology release trigger, and the rows a
        test leaves behind may reference each other in any order, so rows are
        deleted with triggers (and the foreign-key triggers) disabled for this
        transaction only, then the initialisation seed is copied back."""
        schema = sql.Identifier(cls.schema)
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            for table in _FIXTURE_TABLES:
                conn.execute(sql.SQL("DROP TABLE IF EXISTS {}.{} CASCADE").format(schema, sql.Identifier(table)))
            drifted = conn.execute(_SCHEMA_SIGNATURE_SQL, {"s": cls.schema}).fetchone()[0] != cls.signature
        if drifted:
            cls._build_schema()
            return
        with psycopg.connect(PG_DSN) as conn:
            conn.execute("SET LOCAL session_replication_role = replica")
            for table in cls.tables:
                conn.execute(sql.SQL("DELETE FROM {}.{}").format(schema, sql.Identifier(table)))
            for table in cls.seeded_tables:
                name = sql.Identifier(table)
                conn.execute(sql.SQL("INSERT INTO {}.{} SELECT * FROM {}.{}").format(
                    schema, name, sql.Identifier(cls.seed_schema), name))
            for sequence, start_value, last_value in cls.sequences:
                conn.execute(
                    "SELECT setval(%s::regclass, %s, %s)",
                    (f'"{cls.schema}"."{sequence}"', start_value if last_value is None else last_value,
                     last_value is not None),
                )

    def setUp(self) -> None:
        self.original_agent_runtime_env = {
            key: os.environ.get(key) for key in (
                "AGENT_RUNTIME_ENABLED", "AGENT_RUNTIME_NODE_SERVICE_TOKEN",
                "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN", "AGENT_RUNTIME_GRANT_DERIVATION_KEY",
            )
        }
        os.environ.update({
            "AGENT_RUNTIME_ENABLED": "true",
            "AGENT_RUNTIME_NODE_SERVICE_TOKEN": "phase6-test-node-token-32-characters-minimum",
            "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN": "phase6-test-python-token-32-characters-minimum",
            "AGENT_RUNTIME_GRANT_DERIVATION_KEY": "phase6-test-grant-key-32-characters-minimum",
        })
        self._reset_schema()
        self.original_dsn = os.environ.get("PG_DSN")
        self.original_runtime_schema = os.environ.get("AGENT_RUNTIME_PG_SCHEMA")
        os.environ["PG_DSN"] = _schema_dsn(self.schema)
        os.environ["AGENT_RUNTIME_PG_SCHEMA"] = self.schema
        _clear_caches()
        self.conn = psycopg.connect(_schema_dsn(self.schema), row_factory=dict_row)
        self.conn.execute(
            sql.SQL("""CREATE TABLE {}.agent_entries (
                session_id TEXT NOT NULL,id TEXT NOT NULL,entry_type TEXT NOT NULL,payload JSONB NOT NULL,
                PRIMARY KEY(session_id,id))""").format(sql.Identifier(self.schema))
        )
        self.conn.execute(
            sql.SQL("""CREATE TABLE {}.agent_registers (
                session_id TEXT NOT NULL,namespace TEXT NOT NULL,register_key TEXT NOT NULL,value JSONB NOT NULL,
                PRIMARY KEY(session_id,namespace,register_key))""").format(sql.Identifier(self.schema))
        )
        # Node's run index (agent-runtime/src/postgres/migrations.ts). Python
        # only claims domain tool jobs whose run this runtime instance indexed
        # (agent_runtime_job_ownership_service), so the fixture runtime must too.
        self.conn.execute(
            sql.SQL("""CREATE TABLE {}.agent_operation_index (
                session_id TEXT NOT NULL,operation_id TEXT NOT NULL,run_id TEXT NULL,
                PRIMARY KEY(session_id,operation_id))""").format(sql.Identifier(self.schema))
        )
        self.now = datetime(2026, 8, 16, 3, 0, tzinfo=timezone.utc)
        self.key = "phase6-default-agent-derivation-key-at-least-32-bytes"
        self.conn.execute(
            """INSERT INTO chat_sessions
                 (session_id,title,user_id,status,message_count,runtime_kind,runtime_lifecycle_state,
                  runtime_assigned_at,created_at,updated_at)
               VALUES ('chat-1','Chat','user-1','active',1,'pi_v1','open',%s,%s,%s)""",
            (self.now, self.now.isoformat(), self.now.isoformat()),
        )
        self.conn.execute(
            """INSERT INTO chat_messages
                 (message_id,session_id,seq,role,message_type,content,client_message_id,created_at)
               VALUES ('message-1','chat-1',1,'user','text','hello','client-1',%s)""",
            (self.now.isoformat(),),
        )
        session = create_session_binding(
            self.conn, request_id="session-request-1", session_id="runtime-session-1",
            subject_user_id="user-1", department_id="department-1", resource_kind="chat_session",
            resource_id="chat-1", runtime_profile="default_agent_v1", owner_id="owner-1",
            lease_expires_at=self.now + timedelta(seconds=30), allow_default_agent=True,
        )
        activate_session_binding(self.conn, session_id=session["session_id"], owner_id="owner-1", now=self.now)
        self.grant = issue_grant(
            self.conn, subject_user_id="user-1", department_id="department-1",
            allowed_tools=["search_skill_kb", "run_skill", "execute_command"],
            resource_scope={"resource_kind": "chat_session", "resource_ids": ["chat-1"]},
            max_effect="artifact_write", expires_at=self.now + timedelta(minutes=30), now=self.now,
            derivation_key=self.key,
        )
        prepare = {
            "run_id": "runtime-run-1", "session_id": "runtime-session-1",
            "initial_messages": [{"role": "user", "content": "hello", "timestamp": 1}],
            "initial_grant_id": self.grant["grant_id"], "prepare_request_id": "prepare-1",
        }
        run = create_run_binding(
            self.conn, body=prepare, initial_grant_id=self.grant["grant_id"],
            owner_id="run-owner", lease_expires_at=self.now + timedelta(seconds=30),
        )
        activate_run_binding(
            self.conn, binding=run,
            lookup={
                "run_id": "runtime-run-1", "session_id": "runtime-session-1",
                "prepare_request_id": "prepare-1", "prepare_request_hash": run["prepare_request_hash"],
                "initial_grant_id": self.grant["grant_id"], "operation_id": "operation-1", "attempt_id": "attempt-1",
            },
            owner_id="run-owner", now=self.now,
        )
        self.conn.execute(
            sql.SQL("INSERT INTO {}.agent_operation_index VALUES (%s,%s,%s)").format(sql.Identifier(self.schema)),
            ("runtime-session-1", "operation-1", "runtime-run-1"),
        )
        self.conn.commit()

    def _get_conn(self):
        return psycopg.connect(_schema_dsn(self.schema), row_factory=dict_row)

    def tearDown(self) -> None:
        self.conn.close()
        for key, value in self.original_agent_runtime_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        if self.original_dsn is None:
            os.environ.pop("PG_DSN", None)
        else:
            os.environ["PG_DSN"] = self.original_dsn
        if self.original_runtime_schema is None:
            os.environ.pop("AGENT_RUNTIME_PG_SCHEMA", None)
        else:
            os.environ["AGENT_RUNTIME_PG_SCHEMA"] = self.original_runtime_schema
        _clear_caches()

    def _start_host(self, *, tool_specs: list[dict] | None = None) -> None:
        create_host_run(
            self.conn, runtime_run_id="runtime-run-1", attempt_id="attempt-1",
            capability_state=_capability_state(), orchestration_state=_orchestration_state(),
            runtime_counters=_runtime_counters(), frozen_target={
                "chat_session_id": "chat-1",
                "tool_specs": get_default_agent_tool_specs() if tool_specs is None else tool_specs,
            },
            now=self.now, allow_default_agent=True,
        )
        start_host_round(
            self.conn, runtime_run_id="runtime-run-1", attempt_id="attempt-1",
            round_number=1, request_hash=canonical_sha256({"round": 1}), now=self.now,
        )

    def _insert_model_audit(self, audit_id: str = "audit-1") -> None:
        self.conn.execute(
            """INSERT INTO llm_call_audit (
                 audit_call_id,logical_call_id,retry_index,source_kind,source_id,run_id,
                 task_name,capability,provider_id,provider_name,api_base_fingerprint,
                 model_id,model_alias,model_name,config_version,status_code,created_at
               ) VALUES (%s,%s,0,'agent_runtime_run','runtime-run-1','runtime-run-1',
                         'default_agent_turn_v1','chat','provider-1','provider','fingerprint',
                         'model-1','model','model',1,200,%s)""",
            (audit_id, f"logical:{audit_id}", self.now),
        )

    def _insert_tool_receipt(
        self,
        *,
        invocation_id: str,
        receipt_id: str,
        tool_name: str,
        result: dict,
        evidence_refs: list[str] | None = None,
        business_refs: list[str] | None = None,
        artifact_refs: list[str] | None = None,
        effect_committed: bool | None = None,
        termination_eligible: bool = False,
        receipt_status: str = "succeeded",
        job_state: str = "terminal",
    ) -> None:
        self.conn.execute(
            """INSERT INTO domain_tool_invocations (
                 invocation_id,run_id,attempt_id,tool_batch_id,tool_batch_size,tool_batch_index,
                 tool_name,args_json,args_hash,grant_id,deadline_at,cancellation_id,replay_policy,created_at
               ) VALUES (%s,'runtime-run-1','attempt-1',%s,1,0,%s,'{}'::jsonb,%s,%s,%s,%s,'never',%s)""",
            (
                invocation_id, f"batch:{invocation_id}", tool_name, canonical_sha256({}),
                self.grant["grant_id"], self.now + timedelta(minutes=5), f"cancel:{invocation_id}", self.now,
            ),
        )
        self.conn.execute(
            """INSERT INTO domain_tool_jobs (invocation_id,state,updated_at,terminal_at)
               VALUES (%s,%s,%s,%s)""",
            (
                invocation_id,
                job_state,
                self.now,
                self.now if job_state == "terminal" else None,
            ),
        )
        self.conn.execute(
            """INSERT INTO domain_tool_receipts (
                 receipt_id,invocation_id,tool_name,args_hash,status,replay_policy,effect_committed,
                 termination_eligible,result_json,business_refs,evidence_refs,artifact_refs,created_at
               ) VALUES (%s,%s,%s,%s,%s,'never',%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb,%s)""",
            (
                receipt_id, invocation_id, tool_name, canonical_sha256({}), receipt_status,
                receipt_status == "succeeded" if effect_committed is None else effect_committed,
                termination_eligible,
                json.dumps(result, ensure_ascii=False), json.dumps(business_refs or []),
                json.dumps(evidence_refs or []), json.dumps(artifact_refs or []), self.now,
            ),
        )

    def _create_projection_turn(self, client_message_id: str) -> dict:
        turn = accept_turn(
            self.conn,
            chat_session_id="chat-1",
            runtime_session_id="runtime-session-1",
            client_message_id=client_message_id,
            content="project the qualified result",
            dispatch_context={"caller_role": "member", "runtime_file_ids": [], "kb_scope": {}},
            request_identity={},
        )
        self.conn.execute(
            "UPDATE chat_agent_turns SET runtime_run_id='runtime-run-1',state='running' WHERE turn_id=%s",
            (turn["turn_id"],),
        )
        return turn

    @staticmethod
    def _selection_candidate(skill_id: str, version_id: str) -> dict:
        return {
            "skill_id": skill_id,
            "skill_version_id": version_id,
            "skill_name": f"Skill {skill_id}",
            "action": "dedicated",
            "validated_target": {
                "kind": "pinned_skill_chat",
                "product_entry": f"/skills/{skill_id}/chat",
                "fresh_task_endpoint": "/api/v1/chat/pinned-sessions/fresh",
            },
            "handoff_context": {"parent_run_id": "runtime-run-1"},
            "content_source": {"kind": "request"},
            "warning": "confirmation required",
        }

    def test_pi_chat_activity_uses_exact_production_rows_and_admin_boundary(self) -> None:
        self._start_host()
        self._insert_model_audit()
        self._insert_tool_receipt(
            invocation_id="00000000-0000-0000-0000-000000000101",
            receipt_id="activity-receipt-1",
            tool_name="search_skill_kb",
            result={"total": 5, "unsafe_body": "must-not-project"},
        )
        self._insert_tool_receipt(
            invocation_id="00000000-0000-0000-0000-000000000102",
            receipt_id="activity-receipt-2",
            tool_name="search_skill_kb",
            result={"total": 2},
        )
        self.conn.execute(
            "UPDATE domain_tool_invocations SET args_json=%s::jsonb WHERE invocation_id=%s",
            (json.dumps({"query": "奥美拉唑适应证", "raw_prompt": "must-not-project"}),
             "00000000-0000-0000-0000-000000000101"),
        )
        self.conn.execute(
            "UPDATE domain_tool_invocations SET args_json=%s::jsonb WHERE invocation_id=%s",
            (json.dumps({"query": "质子泵抑制剂疗程"}),
             "00000000-0000-0000-0000-000000000102"),
        )
        self.conn.commit()

        member = project_pi_chat_activity(
            self.conn, run_id="runtime-run-1", run_status="running", is_admin=False, now=self.now,
        )
        admin = project_pi_chat_activity(
            self.conn, run_id="runtime-run-1", run_status="running", is_admin=True, now=self.now,
        )

        self.assertIsNotNone(member)
        self.assertEqual(member["contract_version"], "pi_chat_activity/v1")
        self.assertEqual(member["summary"]["tool_calls"], 2)
        self.assertEqual(
            [item["title"] for item in member["actions"]],
            ["检索：奥美拉唑适应证", "检索：质子泵抑制剂疗程"],
        )
        self.assertEqual([item["status"] for item in member["actions"]], ["success", "success"])
        serialized_member = json.dumps(member, ensure_ascii=False)
        self.assertNotIn("unsafe_body", serialized_member)
        self.assertNotIn("raw_prompt", serialized_member)
        self.assertNotIn("admin", member)
        self.assertEqual(admin["admin"]["run_id"], "runtime-run-1")
        self.assertEqual(admin["admin"]["model_calls"], 1)

    def _create_generic_finalization(self) -> dict:
        self._start_host()
        self._insert_model_audit()
        candidate = "qualified host result"
        request = {
            "schema_version": "agent-runtime.v1",
            "request_id": "projection-finalize",
            "request_hash": "",
            "attempt_id": "attempt-1",
            "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode("utf-8")).hexdigest(),
            "tool_receipt_refs": [],
            "model_receipt_refs": ["audit-1"],
        }
        request["request_hash"] = canonical_domain_hash(
            "assistant_finalization_request_hash", request,
        )
        return finalize_default_agent_assistant(
            self.conn,
            run_id="runtime-run-1",
            body=request,
            now=self.now,
            allow_default_agent=True,
        )

    @staticmethod
    def _projection_item(*, entry_id: str, text: str) -> dict:
        return {
            "seq": 7,
            "entry_id": entry_id,
            "kind": "assistant",
            "ref_id": f"entry:{entry_id}",
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": text}],
                "stopReason": "stop",
            },
        }

    def _verify_with_open_task(
        self,
        *,
        finalization: dict,
        tool_receipt_refs: list[str],
        entry_id: str,
        verification_id: str,
    ) -> dict:
        message = {
            "role": "assistant",
            "content": [{"type": "text", "text": finalization["final_text"]}],
            "stopReason": "stop",
        }
        self.conn.execute(
            sql.SQL(
                "INSERT INTO {}.agent_entries (session_id,id,entry_type,payload) "
                "VALUES (%s,%s,'message',%s::jsonb)"
            ).format(sql.Identifier(self.schema)),
            (
                "runtime-session-1",
                entry_id,
                json.dumps({"message": message}, ensure_ascii=False),
            ),
        )
        self.conn.execute(
            sql.SQL(
                "INSERT INTO {}.agent_registers (session_id,namespace,register_key,value) "
                "VALUES (%s,'fact.custom',%s,%s::jsonb)"
            ).format(sql.Identifier(self.schema)),
            (
                "runtime-session-1",
                "yxdp.tasks/runtime-run-1",
                json.dumps({"tasks": [{"id": "choose", "status": "pending"}]}),
            ),
        )
        completion = {
            "schema_version": "agent-runtime.v1",
            "verification_id": verification_id,
            "request_hash": "",
            "run_id": "runtime-run-1",
            "completion_kind": "default_agent_turn_v1",
            "tool_receipt_refs": tool_receipt_refs,
            "model_receipt_refs": ["audit-1"],
            "business_refs": [
                f"assistant_finalization:{finalization['receipt_id']}",
                f"entry:{entry_id}",
            ],
        }
        completion["request_hash"] = canonical_domain_hash(
            "completion_request_hash", completion
        )
        return verify_completion(
            self.conn,
            body=completion,
            now=self.now + timedelta(seconds=3),
            allow_default_agent=True,
        )

    def test_terminal_projection_requires_python_qualified_completion_and_is_exact_once(self) -> None:
        turn = self._create_projection_turn("projection-qualified")
        finalization = self._create_generic_finalization()
        entry_id = "projection-entry-qualified"
        item = self._projection_item(entry_id=entry_id, text=finalization["final_text"])
        self.conn.execute(
            sql.SQL(
                "INSERT INTO {}.agent_entries (session_id,id,entry_type,payload) "
                "VALUES (%s,%s,'message',%s::jsonb)"
            ).format(sql.Identifier(self.schema)),
            (
                "runtime-session-1",
                entry_id,
                json.dumps({"message": item["message"]}, ensure_ascii=False),
            ),
        )
        completion_request = {
            "schema_version": "agent-runtime.v1",
            "verification_id": "projection-verify-qualified",
            "request_hash": "",
            "run_id": "runtime-run-1",
            "completion_kind": "default_agent_turn_v1",
            "tool_receipt_refs": [],
            "model_receipt_refs": ["audit-1"],
            "business_refs": [
                f"assistant_finalization:{finalization['receipt_id']}",
                f"entry:{entry_id}",
            ],
        }
        completion_request["request_hash"] = canonical_domain_hash(
            "completion_request_hash", completion_request,
        )
        completion = verify_completion(
            self.conn,
            body=completion_request,
            now=self.now,
            allow_default_agent=True,
        )
        self.assertTrue(completion["qualified"])
        self.conn.commit()

        node = _ProjectionNode([item])
        lookup = {"engine_state": "terminal", "terminal_outcome": "succeeded"}
        first = project_terminal_turn(turn_id=turn["turn_id"], lookup=lookup, node=node)
        repeated = project_terminal_turn(turn_id=turn["turn_id"], lookup=lookup, node=node)

        self.assertEqual(first["status"], "success")
        self.assertEqual(first["final_text"], finalization["final_text"])
        self.assertEqual(first["safe_result"]["contract_version"], "pi_default_agent_terminal/v1")
        self.assertNotIn("final_message_ref", first["safe_result"])
        self.assertNotIn("finalization_receipt_id", first["safe_result"])
        self.assertNotIn("completion_receipt_id", first["safe_result"])
        self.assertTrue(repeated["deduplicated"])
        self.assertEqual(repeated["status"], "success")
        counts = self.conn.execute(
            """SELECT
                 count(*) FILTER (WHERE runtime_ref_id='run:runtime-run-1:final') AS final_rows,
                 count(*) FILTER (WHERE runtime_ref_id='run:runtime-run-1:terminal') AS terminal_rows
               FROM chat_messages WHERE session_id='chat-1'"""
        ).fetchone()
        self.assertEqual(counts, {"final_rows": 1, "terminal_rows": 1})
        ordered_refs = [
            row["runtime_ref_id"]
            for row in self.conn.execute(
                """SELECT runtime_ref_id FROM chat_messages
                     WHERE session_id='chat-1'
                       AND runtime_ref_id IN ('run:runtime-run-1:terminal','run:runtime-run-1:final')
                     ORDER BY seq"""
            ).fetchall()
        ]
        self.assertEqual(
            ordered_refs,
            ["run:runtime-run-1:terminal", "run:runtime-run-1:final"],
        )

    def test_terminal_projection_blocks_false_completion_even_if_node_claims_success(self) -> None:
        turn = self._create_projection_turn("projection-false")
        finalization = self._create_generic_finalization()
        entry_id = "projection-entry-not-durable"
        item = self._projection_item(entry_id=entry_id, text=finalization["final_text"])
        completion_request = {
            "schema_version": "agent-runtime.v1",
            "verification_id": "projection-verify-false",
            "request_hash": "",
            "run_id": "runtime-run-1",
            "completion_kind": "default_agent_turn_v1",
            "tool_receipt_refs": [],
            "model_receipt_refs": ["audit-1"],
            "business_refs": [
                f"assistant_finalization:{finalization['receipt_id']}",
                f"entry:{entry_id}",
            ],
        }
        completion_request["request_hash"] = canonical_domain_hash(
            "completion_request_hash", completion_request,
        )
        completion = verify_completion(
            self.conn,
            body=completion_request,
            now=self.now,
            allow_default_agent=True,
        )
        self.assertFalse(completion["qualified"])
        self.conn.commit()

        lookup = {"engine_state": "terminal", "terminal_outcome": "succeeded"}
        first = project_terminal_turn(
            turn_id=turn["turn_id"], lookup=lookup, node=_ProjectionNode([item]),
        )
        repeated = project_terminal_turn(
            turn_id=turn["turn_id"], lookup=lookup, node=_ProjectionNode([item]),
        )

        self.assertEqual(first["status"], "failed")
        self.assertEqual(first["final_text"], "")
        self.assertEqual(
            first["safe_result"]["error_code"], "agent_chat_completion_not_qualified",
        )
        self.assertEqual(repeated["final_text"], "")
        counts = self.conn.execute(
            """SELECT
                 count(*) FILTER (WHERE runtime_ref_id='run:runtime-run-1:final') AS final_rows,
                 count(*) FILTER (WHERE runtime_ref_id='run:runtime-run-1:terminal') AS terminal_rows
               FROM chat_messages WHERE session_id='chat-1'"""
        ).fetchone()
        self.assertEqual(counts, {"final_rows": 0, "terminal_rows": 1})

    def test_failed_runtime_projection_preserves_error_and_closes_exact_host_attempt(self) -> None:
        turn = self._create_projection_turn("projection-runtime-failure")
        self._start_host()
        self.conn.commit()
        result = project_terminal_turn(
            turn_id=turn["turn_id"],
            lookup={
                "engine_state": "terminal",
                "terminal_outcome": "failed",
                "attempt_id": "attempt-1",
                "terminal_error_code": "agent_model_stream_error",
            },
            node=_ProjectionNode([]),
        )
        self.assertEqual("failed", result["status"])
        self.assertEqual("agent_model_stream_error", result["safe_result"]["error_code"])
        host = self.conn.execute(
            "SELECT state,terminal_at FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'"
        ).fetchone()
        self.assertEqual("terminal", host["state"])
        self.assertIsNotNone(host["terminal_at"])

        repeated = project_terminal_turn(
            turn_id=turn["turn_id"],
            lookup={
                "engine_state": "terminal", "terminal_outcome": "failed",
                "attempt_id": "attempt-1", "terminal_error_code": "agent_model_stream_error",
            },
            node=_ProjectionNode([]),
        )
        self.assertTrue(repeated["deduplicated"])

    def test_terminal_projection_blocks_completion_error_or_missing_receipt(self) -> None:
        turn = self._create_projection_turn("projection-missing")
        malformed = {
            "schema_version": "agent-runtime.v1",
            "verification_id": "projection-verify-error",
            "request_hash": "0" * 64,
            "run_id": "runtime-run-1",
            "completion_kind": "default_agent_turn_v1",
            "tool_receipt_refs": [],
            "model_receipt_refs": [],
            "business_refs": [],
        }
        with self.assertRaisesRegex(AgentCompletionError, "completion_request_hash_mismatch"):
            verify_completion(
                self.conn, body=malformed, now=self.now, allow_default_agent=True,
            )
        self.conn.commit()

        lookup = {"engine_state": "terminal", "terminal_outcome": "succeeded"}
        result = project_terminal_turn(
            turn_id=turn["turn_id"],
            lookup=lookup,
            node=_ProjectionNode([
                self._projection_item(entry_id="forged-entry", text="unsafe node text"),
            ]),
        )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["final_text"], "")
        counts = self.conn.execute(
            """SELECT
                 count(*) FILTER (WHERE runtime_ref_id='run:runtime-run-1:final') AS final_rows,
                 count(*) FILTER (WHERE runtime_ref_id='run:runtime-run-1:terminal') AS terminal_rows
               FROM chat_messages WHERE session_id='chat-1'"""
        ).fetchone()
        self.assertEqual(counts, {"final_rows": 0, "terminal_rows": 1})

    def test_chat_turn_ingress_is_idempotent_and_payload_conflicts_fail_closed(self) -> None:
        context = {
            "subject_user_id": "user-1",
            "caller_role": "member",
            "runtime_file_ids": ["file-1"],
            "kb_scope": {"mode": "session"},
            "skill_target": None,
        }
        first = accept_turn(
            self.conn,
            chat_session_id="chat-1",
            runtime_session_id="runtime-session-1",
            client_message_id="stable-client-1",
            content="hello durable agent",
            dispatch_context=context,
            request_identity={"file_ids": ["file-1"]},
        )
        changed_ambient_context = {
            **context,
            "runtime_file_ids": ["file-2"],
            "kb_scope": {"mode": "changed-after-first-acceptance"},
        }
        replay = accept_turn(
            self.conn,
            chat_session_id="chat-1",
            runtime_session_id="runtime-session-1",
            client_message_id="stable-client-1",
            content="hello durable agent",
            dispatch_context=changed_ambient_context,
            request_identity={"file_ids": ["file-1"]},
        )
        self.assertFalse(first["deduplicated"])
        self.assertTrue(replay["deduplicated"])
        self.assertEqual(first["turn_id"], replay["turn_id"])
        with self.assertRaisesRegex(AgentChatAdapterError, "client_message_id_conflict"):
            accept_turn(
                self.conn,
                chat_session_id="chat-1",
                runtime_session_id="runtime-session-1",
                client_message_id="stable-client-1",
                content="changed payload",
                dispatch_context=context,
                request_identity={"file_ids": ["file-1"]},
            )
        with self.assertRaisesRegex(AgentChatAdapterError, "client_message_id_conflict"):
            accept_turn(
                self.conn,
                chat_session_id="chat-1",
                runtime_session_id="runtime-session-1",
                client_message_id="stable-client-1",
                content="hello durable agent",
                dispatch_context=context,
                request_identity={"file_ids": ["file-2"]},
            )
        counts = self.conn.execute(
            """SELECT COUNT(*) FILTER (WHERE client_message_id='stable-client-1') AS users,
                      COUNT(*) FILTER (WHERE runtime_ref_id=%s) AS parents
                 FROM chat_messages WHERE session_id='chat-1'""",
            (f"turn:{first['turn_id']}:parent",),
        ).fetchone()
        self.assertEqual(int(counts["users"]), 1)
        self.assertEqual(int(counts["parents"]), 1)

    def _create_inline_selection_origin(self) -> dict:
        origin = accept_turn(
            self.conn,
            chat_session_id="chat-1",
            runtime_session_id="runtime-session-1",
            client_message_id="selection-origin-client",
            content="把刚才的答案做成两页 PPT",
            dispatch_context={
                "caller_role": "member",
                "runtime_file_ids": ["file-original"],
                "kb_scope": {"doc_ids": ["doc-original"]},
                "execution_request": "把刚才的答案做成两页 PPT",
                "content_work_context": {
                    "schema_version": 1,
                    "origin_turn_id": None,
                    "original_request": "把刚才的答案做成两页 PPT",
                    "previous_answer": {
                        "message_id": "answer-1",
                        "source_text": "冻结正文",
                        "source_text_sha256": hashlib.sha256("冻结正文".encode()).hexdigest(),
                        "source_citations": [],
                    },
                    "artifact_candidates": [],
                    "artifact_candidates_complete": True,
                    "unique_artifact_leaf_id": None,
                },
            },
            request_identity={},
        )
        self.conn.execute(
            """UPDATE chat_agent_turns
                  SET runtime_run_id='runtime-run-1',state='terminal',terminal_at=%s
                WHERE turn_id=%s""",
            (self.now, origin["turn_id"]),
        )
        self._start_host()
        self._insert_tool_receipt(
            invocation_id="018f3d2e-8f00-7abc-8def-0123456789aa",
            receipt_id="selection-inline-receipt",
            tool_name="request_skill_selection",
            result={
                "ok": True,
                "control": "request_user_selection",
                "terminal": True,
                "code": "skill_selection_required",
                "terminal_reason": "selection_required",
                "selection": {
                    "reason": "confirmation_required",
                    "candidates": [{
                        "skill_id": "skill-a",
                        "skill_version_id": "version-a",
                        "skill_name": "PPT",
                        "action": "inline",
                        "validated_target": {"kind": "current_task", "transport": "messages"},
                        "content_source": {"kind": "previous_answer"},
                        "launch_summary": "在当前对话中使用",
                    }],
                },
            },
        )
        return origin

    def test_selection_origin_is_consumed_once_and_replays_across_client_ids(self) -> None:
        origin = self._create_inline_selection_origin()
        continuation = accept_turn(
            self.conn,
            chat_session_id="chat-1",
            runtime_session_id="runtime-session-1",
            client_message_id="selection-continuation-a",
            content="使用能力：PPT",
            dispatch_context={
                "caller_role": "member",
                "runtime_file_ids": [],
                "structured_skill_target": {
                    "source": "requested",
                    "skill_id": "skill-a",
                    "skill_version_id": "version-a",
                },
            },
            request_identity={
                "requested_skill_id": "skill-a",
                "requested_skill_version_id": "version-a",
                "selection_source_turn_id": origin["turn_id"],
            },
            selection_source_turn_id=origin["turn_id"],
            selection_skill_id="skill-a",
            selection_skill_version_id="version-a",
        )
        replay = accept_turn(
            self.conn,
            chat_session_id="chat-1",
            runtime_session_id="runtime-session-1",
            client_message_id="selection-continuation-b",
            content="1",
            dispatch_context={"caller_role": "member", "runtime_file_ids": []},
            request_identity={
                "requested_skill_id": "skill-a",
                "requested_skill_version_id": "version-a",
                "selection_source_turn_id": origin["turn_id"],
            },
            selection_source_turn_id=origin["turn_id"],
            selection_skill_id="skill-a",
            selection_skill_version_id="version-a",
        )
        self.assertEqual(replay["turn_id"], continuation["turn_id"])
        self.assertTrue(replay["deduplicated"])
        frozen = self.conn.execute(
            "SELECT dispatch_context_json FROM chat_agent_turns WHERE turn_id=%s",
            (continuation["turn_id"],),
        ).fetchone()["dispatch_context_json"]
        self.assertEqual(frozen["execution_request"], "把刚才的答案做成两页 PPT")
        self.assertEqual(frozen["content_work_context"]["previous_answer"]["source_text"], "冻结正文")
        self.assertEqual(frozen["selected_content_source"], {"kind": "previous_answer"})
        origin_context = self.conn.execute(
            "SELECT dispatch_context_json FROM chat_agent_turns WHERE turn_id=%s",
            (origin["turn_id"],),
        ).fetchone()["dispatch_context_json"]
        self.assertEqual(
            origin_context["selection_resolution"]["continuation_turn_id"],
            continuation["turn_id"],
        )
        with self.assertRaisesRegex(AgentChatAdapterError, "selection_already_resolved"):
            accept_turn(
                self.conn,
                chat_session_id="chat-1",
                runtime_session_id="runtime-session-1",
                client_message_id="selection-continuation-conflict",
                content="选择另一个",
                dispatch_context={"caller_role": "member"},
                request_identity={"selection_source_turn_id": origin["turn_id"]},
                selection_source_turn_id=origin["turn_id"],
                selection_skill_id="skill-b",
                selection_skill_version_id="version-b",
            )

    def _decline_selection(self, origin: dict, *, client_id: str = "native-continuation") -> dict:
        return accept_turn(
            self.conn, chat_session_id="chat-1", runtime_session_id="runtime-session-1",
            client_message_id=client_id, content="都不用，直接处理",
            dispatch_context={"caller_role": "member", "runtime_file_ids": [], "kb_scope": {},
                "structured_skill_target": {"source": "default", "skill_id": "default", "skill_version_id": "v1"}},
            request_identity={"selection_source_turn_id": origin["turn_id"], "capability_selection_decision": "native"},
            selection_source_turn_id=origin["turn_id"], capability_selection_decision="native",
        )

    def test_explicit_text_refusal_freezes_native_path_without_a_selection_round(self):
        turn = accept_turn(self.conn, chat_session_id="chat-1", runtime_session_id="runtime-session-1",
            client_message_id="explicit-no-skill", content="只读上传的文件，不运行任何技能，请提取第1例信息。",
            dispatch_context={"runtime_file_ids": ["uploaded"]}, request_identity={})
        context = turn["dispatch_context_json"]
        self.assertTrue(context.get("capability_native_opt_out"))
        self.assertEqual(context["runtime_file_ids"], ["uploaded"])
        from app.services.agent_runtime_phase6_host_service import default_capability_state
        self.assertTrue(default_capability_state(frozen_target=context)["native_path_user_selected"])

    def test_native_selection_restores_material_and_replays_without_new_messages(self) -> None:
        origin = self._create_inline_selection_origin()
        continuation = self._decline_selection(origin)
        context = continuation["dispatch_context_json"]
        self.assertTrue(context["capability_native_opt_out"])
        self.assertEqual(context["execution_request"], "把刚才的答案做成两页 PPT")
        self.assertEqual(context["content_work_context"]["previous_answer"]["source_text"], "冻结正文")
        self.assertEqual(context["runtime_file_ids"], ["file-original"])
        self.assertEqual(context["kb_scope"], {"doc_ids": ["doc-original"]})
        self.assertNotIn("structured_skill_target", context)
        self.assertNotIn("selected_content_source", context)
        count_users = "SELECT COUNT(*) AS n FROM chat_messages WHERE role='user' AND session_id='chat-1'"
        users_before = self.conn.execute(count_users).fetchone()["n"]
        for client_id in ("native-continuation", "native-replay-new-id"):
            replay = self._decline_selection(origin, client_id=client_id)
            self.assertTrue(replay["deduplicated"])
            self.assertEqual(replay["turn_id"], continuation["turn_id"])
        resolution = self.conn.execute("SELECT dispatch_context_json FROM chat_agent_turns WHERE turn_id=%s", (origin["turn_id"],)).fetchone()["dispatch_context_json"]["selection_resolution"]
        self.assertEqual(resolution["decision"], "native")
        self.assertEqual(resolution["continuation_turn_id"], continuation["turn_id"])
        # Replays (same or new client id) reuse the continuation and write no user message.
        self.assertEqual(self.conn.execute(count_users).fetchone()["n"], users_before)
        with self.assertRaisesRegex(AgentChatAdapterError, "client_message_id_conflict"):
            accept_turn(self.conn, chat_session_id="chat-1", runtime_session_id="runtime-session-1",
                client_message_id="native-continuation", content="都不用，直接处理", dispatch_context={},
                request_identity={"selection_source_turn_id": origin["turn_id"]})
        with self.assertRaisesRegex(AgentChatAdapterError, "selection_already_resolved"):
            accept_turn(self.conn, chat_session_id="chat-1", runtime_session_id="runtime-session-1",
                client_message_id="skill-after-native", content="使用能力：PPT", dispatch_context={},
                selection_source_turn_id=origin["turn_id"], selection_skill_id="skill-a", selection_skill_version_id="version-a")
        next_turn = accept_turn(self.conn, chat_session_id="chat-1", runtime_session_id="runtime-session-1",
            client_message_id="native-next-turn", content="下一个问题",
            dispatch_context={"capability_native_opt_out": True}, request_identity={})
        self.assertNotIn("capability_native_opt_out", next_turn["dispatch_context_json"])

    def test_native_selection_requires_latest_terminal_same_session_unique_card(self) -> None:
        origin = self._create_inline_selection_origin()
        for state in ("accepted", "running"):
            self.conn.execute("UPDATE chat_agent_turns SET state=%s WHERE turn_id=%s", (state, origin["turn_id"]))
            with self.assertRaisesRegex(AgentChatAdapterError, "selection_source_stale"):
                self._decline_selection(origin)
        self.conn.execute("UPDATE chat_agent_turns SET state='terminal' WHERE turn_id=%s", (origin["turn_id"],))
        from app.services.agent_runtime_chat_adapter import _resolve_selection_origin
        with self.assertRaisesRegex(AgentChatAdapterError, "selection_source_stale"):
            _resolve_selection_origin(self.conn, chat_session_id="another-session",
                selection_source_turn_id=origin["turn_id"], skill_id="", skill_version_id="", decision="native")
        accept_turn(self.conn, chat_session_id="chat-1", runtime_session_id="runtime-session-1",
            client_message_id="later-user-turn", content="新问题", dispatch_context={}, request_identity={})
        with self.assertRaisesRegex(AgentChatAdapterError, "selection_source_stale"):
            self._decline_selection(origin)

    def test_native_selection_rejects_missing_or_multiple_selection_cards(self) -> None:
        origin = self._create_inline_selection_origin()
        result = self.conn.execute("SELECT result_json FROM domain_tool_receipts WHERE receipt_id='selection-inline-receipt'").fetchone()["result_json"]
        self.conn.execute("UPDATE domain_tool_receipts SET effect_committed=false WHERE receipt_id='selection-inline-receipt'")
        with self.assertRaisesRegex(AgentChatAdapterError, "selection_source_stale"):
            self._decline_selection(origin)
        self.conn.execute("UPDATE domain_tool_receipts SET effect_committed=true WHERE receipt_id='selection-inline-receipt'")
        self._insert_tool_receipt(invocation_id="018f3d2e-8f00-7abc-8def-0123456789ab",
            receipt_id="selection-second-receipt", tool_name="request_skill_selection", result=result)
        with self.assertRaisesRegex(AgentChatAdapterError, "selection_source_stale"):
            self._decline_selection(origin)

    def test_native_selection_cannot_consume_a_card_already_used_for_a_skill(self) -> None:
        origin = self._create_inline_selection_origin()
        accept_turn(self.conn, chat_session_id="chat-1", runtime_session_id="runtime-session-1",
            client_message_id="selected-skill-first", content="使用能力：PPT", dispatch_context={},
            request_identity={"requested_skill_id": "skill-a"}, selection_source_turn_id=origin["turn_id"],
            selection_skill_id="skill-a", selection_skill_version_id="version-a")
        with self.assertRaisesRegex(AgentChatAdapterError, "selection_already_resolved"):
            self._decline_selection(origin)

    def test_accept_turn_freezes_prepare_timestamp_from_persisted_user_message(self) -> None:
        from app.services.agent_runtime_chat_adapter import _utc_epoch_milliseconds

        turn = accept_turn(
            self.conn,
            chat_session_id="chat-1",
            runtime_session_id="runtime-session-1",
            client_message_id="timestamp-client",
            content="freeze the persisted timestamp",
            dispatch_context={"caller_role": "member"},
            request_identity={},
        )
        user = self.conn.execute(
            "SELECT created_at FROM chat_messages WHERE message_id=%s",
            (turn["user_message_id"],),
        ).fetchone()
        persisted = self.conn.execute(
            "SELECT dispatch_context_json FROM chat_agent_turns WHERE turn_id=%s",
            (turn["turn_id"],),
        ).fetchone()
        self.assertEqual(
            int(persisted["dispatch_context_json"]["initial_message_timestamp_ms"]),
            _utc_epoch_milliseconds(user["created_at"]),
        )

    def test_dispatch_and_reconciliation_join_same_prepare_for_twenty_races(self) -> None:
        node = _DispatchNode()
        settings = SimpleNamespace(
            agent_runtime_provisioning_timeout_ms=5_000,
            agent_runtime_start_timeout_ms=5_000,
            agent_runtime_grant_derivation_key=self.key,
        )
        real_provision = provision_run
        gates: dict[str, dict] = {}
        captured: dict[str, list[dict]] = {}
        capture_lock = Lock()

        def provision_with_barrier(**kwargs):
            request_id = str(kwargs["body"]["prepare_request_id"])
            with capture_lock:
                captured.setdefault(request_id, []).append(json.loads(json.dumps(kwargs["body"])))
            gate = gates[request_id]
            if current_thread().name == gate["dispatch_thread"]:
                gate["entered"].set()
                if not gate["release"].wait(timeout=10):
                    raise RuntimeError("dispatch_barrier_timeout")
            return real_provision(**kwargs)

        with patch(
            "app.services.agent_runtime_chat_adapter.get_conn", self._get_conn,
        ), patch(
            "app.services.agent_runtime_chat_adapter.ensure_route_binding",
            return_value=({"route_binding_id": "route-race"}, object()),
        ), patch(
            "app.services.agent_runtime_chat_adapter.get_default_agent_tool_specs",
            return_value=[{"name": "search_skill_kb", "max_effect": "read"}],
        ), patch(
            "app.services.agent_runtime_chat_adapter.provision_run",
            side_effect=provision_with_barrier,
        ), patch(
            "app.services.agent_session_binding_service.get_conn", self._get_conn,
        ), patch(
            "app.services.agent_session_binding_service.get_settings", return_value=settings,
        ), patch(
            "app.services.agent_prepare_envelope_service.get_settings", return_value=settings,
        ), patch(
            "app.services.agent_capability_grant_service.get_settings", return_value=settings,
        ):
            for index in range(20):
                client_id = f"stress-client-{index}"
                turn = accept_turn(
                    self.conn,
                    chat_session_id="chat-1",
                    runtime_session_id="runtime-session-1",
                    client_message_id=client_id,
                    content=f"deterministic stress turn {index}",
                    dispatch_context={"caller_role": "member", "round": index},
                    request_identity={},
                )
                self.conn.commit()
                request_id = f"chat-turn:chat-1:{client_id}"
                entered = Event()
                release = Event()
                dispatch_errors: list[str] = []
                dispatch_results: list[dict] = []
                dispatch_thread_name = f"dispatch-A-{index}"
                gates[request_id] = {
                    "entered": entered,
                    "release": release,
                    "dispatch_thread": dispatch_thread_name,
                }

                def background_dispatch() -> None:
                    try:
                        dispatch_results.append(dispatch_turn(turn_id=turn["turn_id"], node=node))
                    except Exception as exc:  # pragma: no cover - asserted below
                        dispatch_errors.append(str(exc))

                background = Thread(target=background_dispatch, name=dispatch_thread_name)
                background.start()
                self.assertTrue(entered.wait(timeout=10), f"round {index} did not reach the barrier")
                with self._get_conn() as conn:
                    paused = conn.execute(
                        "SELECT state,runtime_run_id FROM chat_agent_turns WHERE turn_id=%s",
                        (turn["turn_id"],),
                    ).fetchone()
                self.assertEqual(paused["state"], "provisioning")
                self.assertIsNone(paused["runtime_run_id"])

                reconcile_count = 2 + index % 4
                with ThreadPoolExecutor(max_workers=reconcile_count) as executor:
                    reconciled = list(executor.map(
                        lambda _value: reconcile_session(chat_session_id="chat-1", node=node),
                        range(reconcile_count),
                    ))
                release.set()
                background.join(timeout=10)
                self.assertFalse(background.is_alive())
                self.assertEqual(dispatch_errors, [])
                self.assertTrue(dispatch_results)
                self.assertTrue(all(int(item["failed"]) == 0 for item in reconciled))

                bodies = captured[request_id]
                self.assertGreaterEqual(len(bodies), 2)
                self.assertEqual(
                    len({json.dumps(body, sort_keys=True, separators=(",", ":")) for body in bodies}),
                    1,
                )
                runtime_run_id = str(turn["runtime_run_id_planned"])
                with self._get_conn() as conn:
                    binding_count = conn.execute(
                        "SELECT count(*) AS count FROM agent_run_bindings WHERE request_id=%s",
                        (request_id,),
                    ).fetchone()["count"]
                    grant_count = conn.execute(
                        """SELECT count(*) AS count FROM capability_grants grant_row
                             JOIN agent_run_bindings binding ON binding.initial_grant_id=grant_row.grant_id
                            WHERE binding.request_id=%s""",
                        (request_id,),
                    ).fetchone()["count"]
                    final_turn = conn.execute(
                        "SELECT state,runtime_run_id,error_code FROM chat_agent_turns WHERE turn_id=%s",
                        (turn["turn_id"],),
                    ).fetchone()
                    terminal_projection_count = conn.execute(
                        "SELECT count(*) AS count FROM chat_messages WHERE runtime_ref_id=%s",
                        (f"run:{runtime_run_id}:terminal",),
                    ).fetchone()["count"]
                self.assertEqual(int(binding_count), 1)
                self.assertEqual(int(grant_count), 1)
                self.assertEqual(node.prepare_calls.get(runtime_run_id), 1)
                self.assertEqual(node.start_calls.get(runtime_run_id), 1)
                self.assertEqual(final_turn["runtime_run_id"], runtime_run_id)
                self.assertNotEqual(final_turn["state"], "projection_failed")
                self.assertIsNone(final_turn["error_code"])
                self.assertLessEqual(int(terminal_projection_count), 1)
                self.conn.execute(
                    "UPDATE chat_agent_turns SET state='terminal',terminal_at=%s WHERE turn_id=%s",
                    (self.now + timedelta(seconds=index), turn["turn_id"]),
                )
                self.conn.commit()

    def test_reconcile_recovers_existing_prepare_before_turn_identity_writeback(self) -> None:
        from app.services.agent_runtime_chat_adapter import _initial_message_timestamp_ms

        node = _DispatchNode()
        settings = SimpleNamespace(
            agent_runtime_provisioning_timeout_ms=5_000,
            agent_runtime_start_timeout_ms=5_000,
            agent_runtime_grant_derivation_key=self.key,
        )
        turn = accept_turn(
            self.conn,
            chat_session_id="chat-1",
            runtime_session_id="runtime-session-1",
            client_message_id="crash-recovery-client",
            content="recover the existing prepare",
            dispatch_context={"caller_role": "member"},
            request_identity={},
        )
        self.conn.commit()
        user = self.conn.execute(
            "SELECT content,created_at FROM chat_messages WHERE message_id=%s",
            (turn["user_message_id"],),
        ).fetchone()
        context = dict(turn["dispatch_context_json"])
        body = {
            "run_id": str(turn["runtime_run_id_planned"]),
            "session_id": "runtime-session-1",
            "initial_messages": [{
                "role": "user",
                "content": user["content"],
                "timestamp": _initial_message_timestamp_ms(turn=turn, user=user, context=context),
            }],
            "prepare_request_id": "chat-turn:chat-1:crash-recovery-client",
        }
        with patch(
            "app.services.agent_runtime_chat_adapter.get_conn", self._get_conn,
        ), patch(
            "app.services.agent_runtime_chat_adapter.ensure_route_binding",
            return_value=({"route_binding_id": "route-recovery"}, object()),
        ), patch(
            "app.services.agent_runtime_chat_adapter.get_default_agent_tool_specs",
            return_value=[{"name": "search_skill_kb", "max_effect": "read"}],
        ), patch(
            "app.services.agent_session_binding_service.get_conn", self._get_conn,
        ), patch(
            "app.services.agent_session_binding_service.get_settings", return_value=settings,
        ), patch(
            "app.services.agent_prepare_envelope_service.get_settings", return_value=settings,
        ), patch(
            "app.services.agent_capability_grant_service.get_settings", return_value=settings,
        ):
            provision_run(
                body=body,
                allowed_tools=["search_skill_kb"],
                max_effect="read",
                grant_expires_at=self.now + timedelta(minutes=5),
                node=node,
                now=self.now,
            )
            still_unbound = self.conn.execute(
                "SELECT runtime_run_id FROM chat_agent_turns WHERE turn_id=%s",
                (turn["turn_id"],),
            ).fetchone()
            self.assertIsNone(still_unbound["runtime_run_id"])
            reconciled = reconcile_session(chat_session_id="chat-1", node=node)

        self.assertEqual(reconciled["failed"], 0)
        recovered = self.conn.execute(
            "SELECT state,runtime_run_id,error_code FROM chat_agent_turns WHERE turn_id=%s",
            (turn["turn_id"],),
        ).fetchone()
        self.assertEqual(recovered["runtime_run_id"], turn["runtime_run_id_planned"])
        self.assertEqual(recovered["state"], "running")
        self.assertIsNone(recovered["error_code"])
        self.assertEqual(node.prepare_calls.get(str(turn["runtime_run_id_planned"])), 1)
        self.assertEqual(node.start_calls.get(str(turn["runtime_run_id_planned"])), 1)
        counts = self.conn.execute(
            """SELECT
                 (SELECT count(*) FROM agent_run_bindings WHERE request_id=%s) AS runs,
                 (SELECT count(*) FROM capability_grants grant_row JOIN agent_run_bindings binding
                    ON binding.initial_grant_id=grant_row.grant_id WHERE binding.request_id=%s) AS grants""",
            (body["prepare_request_id"], body["prepare_request_id"]),
        ).fetchone()
        self.assertEqual(counts, {"runs": 1, "grants": 1})

    def test_true_prepare_identity_conflicts_remain_rejected(self) -> None:
        grant = issue_grant(
            self.conn,
            subject_user_id="user-1",
            department_id="department-1",
            allowed_tools=["search_skill_kb"],
            resource_scope={"resource_kind": "chat_session", "resource_ids": ["chat-1"]},
            max_effect="read",
            expires_at=self.now + timedelta(minutes=10),
            now=self.now,
            derivation_key=self.key,
        )
        second_grant = issue_grant(
            self.conn,
            subject_user_id="user-1",
            department_id="department-1",
            allowed_tools=["search_skill_kb"],
            resource_scope={"resource_kind": "chat_session", "resource_ids": ["chat-1"]},
            max_effect="read",
            expires_at=self.now + timedelta(minutes=10),
            now=self.now,
            derivation_key=self.key,
        )
        second_session = create_session_binding(
            self.conn,
            request_id="session-request-conflict",
            session_id="runtime-session-conflict",
            subject_user_id="user-1",
            department_id="department-1",
            resource_kind="chat_session",
            resource_id="chat-conflict",
            runtime_profile="default_agent_v1",
            owner_id="owner-conflict",
            lease_expires_at=self.now + timedelta(seconds=30),
            allow_default_agent=True,
        )
        activate_session_binding(
            self.conn,
            session_id=second_session["session_id"],
            owner_id="owner-conflict",
            now=self.now,
        )
        base = {
            "run_id": "run-true-conflict",
            "session_id": "runtime-session-1",
            "initial_messages": [{"role": "user", "content": "original", "timestamp": 1000}],
            "initial_grant_id": grant["grant_id"],
            "prepare_request_id": "prepare-true-conflict",
        }
        created = create_run_binding(
            self.conn,
            body=base,
            initial_grant_id=grant["grant_id"],
            owner_id="owner-true-conflict",
            lease_expires_at=self.now + timedelta(seconds=30),
        )
        self.assertEqual(created["prepare_request_hash"], canonical_domain_hash("prepare_request_hash", base))
        variants = (
            ({**base, "initial_messages": [{"role": "user", "content": "changed", "timestamp": 1000}]}, grant["grant_id"]),
            ({**base, "initial_messages": [{"role": "user", "content": "original", "timestamp": 1001}]}, grant["grant_id"]),
            ({**base, "run_id": "run-other"}, grant["grant_id"]),
            ({**base, "session_id": "runtime-session-conflict"}, grant["grant_id"]),
            ({**base, "initial_grant_id": second_grant["grant_id"]}, second_grant["grant_id"]),
        )
        for body, grant_id in variants:
            with self.subTest(body=body), self.assertRaisesRegex(
                AgentBindingError,
                "agent_run_binding_conflict",
            ):
                create_run_binding(
                    self.conn,
                    body=body,
                    initial_grant_id=grant_id,
                    owner_id="owner-conflicting-replay",
                    lease_expires_at=self.now + timedelta(seconds=30),
                )
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS count FROM agent_run_bindings WHERE request_id='prepare-true-conflict'"
            ).fetchone()["count"],
            1,
        )

    def test_default_host_snapshot_is_database_independent_and_preserves_structured_target(self) -> None:
        from app.services.agent_default_policy import (
            synthetic_default_agent_version_metadata,
            validate_synthetic_default_agent_version_metadata,
        )

        structured_target = {
            "skill_id": "skill-child",
            "skill_version_id": "version-child",
            "source": "requested",
        }
        turn = accept_turn(
            self.conn,
            chat_session_id="chat-1",
            runtime_session_id="runtime-session-1",
            client_message_id="host-snapshot-client",
            content="use the requested child skill",
            dispatch_context={
                "caller_role": "member",
                "runtime_file_ids": ["file-1"],
                "kb_scope": {"doc_ids": ["doc-1"]},
                "structured_skill_target": structured_target,
            },
            request_identity={"requested_skill_id": "skill-child"},
        )
        context = dict(turn["dispatch_context_json"])
        context["runtime_run_id"] = "runtime-run-1"
        self.conn.execute(
            "UPDATE chat_agent_turns SET dispatch_context_json=%s::jsonb WHERE turn_id=%s",
            (json.dumps(context), turn["turn_id"]),
        )
        self.conn.commit()

        host = create_default_host_run_from_binding(
            self.conn,
            runtime_run_id="runtime-run-1",
            attempt_id="attempt-1",
            now=self.now,
            allow_default_agent=True,
        )
        frozen = dict(host["frozen_target_json"])
        tool_specs = get_default_agent_tool_specs()
        expected = synthetic_default_agent_version_metadata(tool_specs=tool_specs)
        self.assertEqual(frozen["default_agent_version_metadata"], expected)
        self.assertFalse(frozen["capability_native_opt_out"])
        self.assertFalse(host["capability_state_json"]["native_path_user_selected"])
        self.assertEqual(frozen["structured_skill_target"], structured_target)
        self.assertEqual(
            dict(host["capability_state_json"])["frozen_target"],
            structured_target,
        )
        self.assertEqual(
            validate_synthetic_default_agent_version_metadata(
                dict(frozen["default_agent_version_metadata"]),
                tool_specs=tool_specs,
            ),
            expected,
        )

    def test_default_host_freezes_native_opt_out_from_persisted_dispatch_context(self) -> None:
        turn = accept_turn(self.conn, chat_session_id="chat-1", runtime_session_id="runtime-session-1",
            client_message_id="native-host-snapshot", content="都不用，直接处理", dispatch_context={}, request_identity={})
        # The binding fixture uses a fixed run id. Install the persisted context
        # produced by validated selection acceptance for that binding.
        context = {**turn["dispatch_context_json"], "runtime_run_id": "runtime-run-1", "capability_native_opt_out": True}
        self.conn.execute("UPDATE chat_agent_turns SET dispatch_context_json=%s::jsonb WHERE turn_id=%s", (json.dumps(context), turn["turn_id"]))
        host = create_default_host_run_from_binding(self.conn, runtime_run_id="runtime-run-1",
            attempt_id="attempt-1", now=self.now, allow_default_agent=True)
        self.assertTrue(host["frozen_target_json"]["capability_native_opt_out"])
        state = capability_state_from_json(dict(host["capability_state_json"]))
        self.assertTrue(state.native_path_user_selected)
        from app.services.agent_runtime_phase6_host_service import capability_state_to_json
        self.assertEqual(capability_state_to_json(state), host["capability_state_json"])
        self.conn.execute("UPDATE chat_agent_turns SET dispatch_context_json=dispatch_context_json - 'capability_native_opt_out' WHERE turn_id=%s", (turn["turn_id"],))
        replay = create_default_host_run_from_binding(self.conn, runtime_run_id="runtime-run-1",
            attempt_id="attempt-1", now=self.now, allow_default_agent=True)
        self.assertTrue(replay["capability_state_json"]["native_path_user_selected"])

    def test_prepare_recommendation_executor_receipt_history_and_frontend_chain(self) -> None:
        self._assert_prepare_recommendation_chain(retry_with_filtered_row=False)

    def test_material_prepare_zero_matches_host_tool_receipt_finalization_and_history(self) -> None:
        self._assert_material_no_match_chain(real_acl=False)

    def test_material_prepare_member_with_zero_authorized_skills_uses_real_pg_inventory(self) -> None:
        self._assert_material_no_match_chain(real_acl=True)

    def _assert_material_no_match_chain(self, *, real_acl: bool) -> None:
        from contextlib import ExitStack
        from pathlib import Path
        from unittest.mock import MagicMock
        from app.services import agent_default_tool_executor_service as executor
        from app.services.agent_material_prepare_policy import DISCOVERY_TOOLS, NO_MATCH, NO_MATCH_TEXT
        from app.services.capability_library_service import list_capability_library
        from app.services.skill_service import list_skills

        turn = self._create_projection_turn('material-no-match')
        context = {**turn['dispatch_context_json'], 'composer_skill_mode': 'prepare',
                   'composer_intent': 'material_task', 'answer_mode': 'enhanced', 'runtime_run_id': 'runtime-run-1'}
        self.conn.execute('UPDATE chat_agent_turns SET dispatch_context_json=%s::jsonb WHERE turn_id=%s',
                          (json.dumps(context), turn['turn_id']))
        if real_acl:
            # A real published catalog row exists, but belongs to another user.
            # No inventory, visibility, permission or run-config owner is mocked.
            self.conn.execute("""INSERT INTO skills (skill_id,skill_name,skill_code,skill_category,
                applicable_review_type,status,visibility_scope,owner_user_id,created_at,updated_at)
                VALUES ('private-record-check','private record check','private-record-check','test',
                'general','published','user','another-user',%s,%s)""", (self.now.isoformat(), self.now.isoformat()))
            self.assertGreater(self.conn.execute('SELECT count(*) AS n FROM skills').fetchone()['n'], 0)
            self.assertEqual(list_skills(self.conn, user_id='user-1', role='member', active_published=True), [])
            self.assertEqual(list_capability_library(self.conn, subject={'user_id': 'user-1', 'role': 'member'})['total'], 0)
        self.grant = issue_grant(self.conn, subject_user_id='user-1', department_id='department-1',
            allowed_tools=sorted(DISCOVERY_TOOLS), resource_scope={'resource_kind': 'chat_session', 'resource_ids': ['chat-1']},
            max_effect='read', expires_at=self.now + timedelta(minutes=30), now=self.now, derivation_key=self.key)
        self.conn.execute("UPDATE agent_run_bindings SET initial_grant_id=%s WHERE run_id='runtime-run-1'", (self.grant['grant_id'],))
        # Even with the QFO feature available, this material run gets no QFO contract.
        with patch('app.services.agent_controlled_excerpt_contract_service.composable_qfo_runtime_available', return_value=True), \
             patch('app.services.agent_controlled_excerpt_contract_service.build_composable_qfo_contract') as qfo:
            frozen = create_default_host_run_from_binding(self.conn, runtime_run_id='runtime-run-1',
                attempt_id='attempt-1', now=self.now, allow_default_agent=True)['frozen_target_json']
        qfo.assert_not_called()
        self.assertEqual({spec['name'] for spec in frozen['tool_specs']}, DISCOVERY_TOOLS)
        self.assertNotIn('composable_qfo_contract', frozen)
        self.conn.commit()
        refs = []
        with ExitStack() as stack:
            stack.enter_context(patch.object(executor, 'get_conn', side_effect=self._get_conn))
            workspace = Path('/tmp/material-no-match-unused')
            stack.enter_context(patch.object(executor, '_workspace', return_value=('unused', workspace, workspace)))
            manager = stack.enter_context(patch.object(executor, 'LazySandboxSessionManager', return_value=MagicMock()))
            stage = stack.enter_context(patch.object(executor, '_stage_runtime_inputs', side_effect=AssertionError('no material reads')))
            if not real_acl:
                stack.enter_context(patch('app.services.capability_library_service.list_capability_library', return_value={'items': [], 'total': 0}))
            for number, keyword in enumerate(('围手术期抗菌药物预防用药合理性检查', '抗菌药物 用药 审查'), 1):
                start_host_round(self.conn, runtime_run_id='runtime-run-1', attempt_id='attempt-1',
                    round_number=number, request_hash=canonical_sha256({'round': number}), now=self.now)
                invocation_id = f'018f3d2e-8f00-7abc-8def-{number:012x}'
                spec = next(s for s in frozen['tool_specs'] if s['name'] == 'list_skills')
                envelope = dict(schema_version='agent-runtime.v1', invocation_id=invocation_id,
                    run_id='runtime-run-1', attempt_id='attempt-1', tool_batch_id=f'batch:{invocation_id}',
                    tool_batch_size=1, tool_batch_index=0, tool_name='list_skills', args={'keyword': keyword}, args_hash='0'*64,
                    grant_id=self.grant['grant_id'], grant_token=self.grant['grant_token'],
                    deadline_at=(self.now + timedelta(milliseconds=spec['timeout_ms'])).isoformat(timespec='microseconds').replace('+00:00', 'Z'),
                    cancellation_id=f'cancel:{invocation_id}', replay_policy=spec['replay_policy'])
                envelope['args_hash'] = canonical_domain_hash('tool_args_hash', envelope)
                accept_async_tool(self.conn, body=envelope, grant_token=self.grant['grant_token'], now=self.now,
                                  derivation_key=self.key, allow_async=True)
                self.conn.commit()
                receipt = execute_agent_runtime_tool_job_sync(invocation_id, worker_id='no-match', now=self.now,
                    completion_clock=lambda: self.now + timedelta(seconds=1))
                refs.append(receipt['receipt_id'])
                self.assertEqual(receipt['result']['code'], 'capability_discovery_empty' if number == 1 else NO_MATCH)
            stage.assert_not_called()
            manager.return_value.require_session.assert_not_called()
        self.assertEqual(receipt['status'], 'succeeded')
        self.assertEqual(receipt['result']['control'], 'request_user_selection')
        self.assertFalse(receipt['termination_eligible'])
        self.assertFalse(execute_agent_runtime_tool_job_sync(invocation_id, worker_id='replay', now=self.now)['claimed'])
        self._insert_model_audit()
        candidate = '我已自行读取病历并完成核查'
        body = dict(schema_version='agent-runtime.v1', request_id='no-match-finalize', request_hash='', attempt_id='attempt-1',
            candidate_text=candidate, candidate_text_hash=hashlib.sha256(candidate.encode()).hexdigest(),
            tool_receipt_refs=refs, model_receipt_refs=['audit-1'])
        body['request_hash'] = canonical_domain_hash('assistant_finalization_request_hash', body)
        final = finalize_default_agent_assistant(self.conn, run_id='runtime-run-1', body=body, now=self.now, allow_default_agent=True)
        self.assertEqual(final['final_text'], NO_MATCH_TEXT)
        self.assertEqual(final['artifact_projection_json']['capability_status']['kind'], 'selection_no_match')
        self.assertNotIn('controlled_excerpt_publication', final['artifact_projection_json'])
        completion = self._verify_with_open_task(finalization=final, tool_receipt_refs=refs,
            entry_id='no-match-entry', verification_id='no-match-completion')
        self.assertTrue(completion['qualified'], completion)
        self.conn.commit()
        progress = {'call': dict(runId='runtime-run-1', status='success', events=[])}
        with self._get_conn() as restored:
            _attach_capability_selection_events(restored, progress)
            _attach_capability_selection_events(restored, progress)
            self.assertEqual(restored.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'], 0)
            self.assertEqual(restored.execute('SELECT count(*) AS n FROM domain_tool_invocations').fetchone()['n'], 2)
        self.assertEqual(len(progress['call']['events']), 1)
        self.assertEqual(progress['call']['events'][0]['payload']['selection']['reason'], 'no_match')
        self.assertEqual(progress['call']['events'][0]['payload']['selection']['candidates'], [])
        item = self._projection_item(entry_id='no-match-entry', text=final['final_text'])
        projected = project_terminal_turn(turn_id=turn['turn_id'],
            lookup={'engine_state': 'terminal', 'terminal_outcome': 'succeeded'}, node=_ProjectionNode([item]))
        self.assertEqual(projected['status'], 'success')
        self.assertEqual(projected['final_text'], NO_MATCH_TEXT)
        self.assertEqual(projected['safe_result']['answer_display']['mode'], 'ordinary')
        message = self.conn.execute("SELECT content,artifact_json FROM chat_messages WHERE runtime_ref_id='run:runtime-run-1:final'").fetchone()
        self.assertEqual(message['content'], NO_MATCH_TEXT)
        self.assertNotIn('enhanced', message['artifact_json'])

    def test_prepare_retry_filters_unpublished_row_then_persists_selectable_recommendation(self) -> None:
        self._assert_prepare_recommendation_chain(retry_with_filtered_row=True)

    def _assert_prepare_recommendation_chain(self, *, retry_with_filtered_row: bool) -> None:
        """Actual Host -> accepted job -> tool -> durable receipt -> TS parser/card.

        Asset inventory/config and unused sandbox transport are fixtures. Host
        reservations, candidate delivery, async execution and receipt writes use
        production code and a private PostgreSQL schema. The retry scenario has
        a complete catalog page with an unpublished row, as in the live failure.
        """
        from pathlib import Path
        import subprocess
        from unittest.mock import MagicMock
        from app.services import agent_default_tool_executor_service as executor
        from tests.unit.test_default_agent_capability_decision_protocol import _projection

        turn = accept_turn(self.conn, chat_session_id="chat-1", runtime_session_id="runtime-session-1",
            client_message_id="prepare-chain", content="检查所选病历", request_identity={},
            dispatch_context={"caller_role": "member", "composer_skill_mode": "prepare", "composer_intent": "material_task"})
        # Give this fixture the same discovery/selection grants as ordinary chat.
        self.grant = issue_grant(self.conn, subject_user_id="user-1", department_id="department-1",
            allowed_tools=["list_skills", "request_skill_selection"],
            resource_scope={"resource_kind": "chat_session", "resource_ids": ["chat-1"]},
            max_effect="artifact_write", expires_at=self.now + timedelta(minutes=30), now=self.now,
            derivation_key=self.key)
        self.conn.execute("UPDATE agent_run_bindings SET initial_grant_id=%s WHERE run_id='runtime-run-1'",
            (self.grant["grant_id"],))
        context = {**turn["dispatch_context_json"], "runtime_run_id": "runtime-run-1"}
        self.conn.execute("UPDATE chat_agent_turns SET runtime_run_id='runtime-run-1',dispatch_context_json=%s::jsonb WHERE turn_id=%s",
            (json.dumps(context), turn["turn_id"]))
        with patch("app.services.agent_controlled_excerpt_contract_service.composable_qfo_runtime_available", return_value=False):
            frozen = create_default_host_run_from_binding(self.conn, runtime_run_id="runtime-run-1",
                attempt_id="attempt-1", now=self.now, allow_default_agent=True)["frozen_target_json"]
        self.assertEqual((frozen["composer_skill_mode"], frozen["composer_intent"]), ("prepare", "material_task"))
        self.conn.commit()

        config = dict(skill_id='s0', skill_name='合成材料技能', selected_version_id='version-s0',
            selected_version_published=True, can_run=True, skill_scope='general', preferred_entry_shell='chat',
            description='公开用途', skill_category='data_analysis', launch_contract={},
            input_schema={'fields': [dict(key='PRIVATE_KEY', label='一次就诊', type='encounter', required=True)]})
        projection = _projection('s0', auto=True)
        projection['display']['category'] = 'data_analysis'
        unpublished = _projection('unpublished', auto=False)
        unpublished['resolved_version_id'] = None
        rows = [projection, unpublished, _projection('s1')] if retry_with_filtered_row else [projection]
        def inventory(*_args, **kwargs):
            if kwargs.get('query') == '首次无匹配':
                return dict(items=[], total=0)
            return dict(items=rows, total=len(rows))
        def run_config(_conn, skill_id, **_kwargs):
            if skill_id == 'unpublished':
                raise ValueError('skill_material_requirements_unavailable')
            return {**config, 'skill_id': skill_id, 'selected_version_id': f'version-{skill_id}'}
        workspace = Path('/tmp/composer-d-chain-unused')
        with patch.object(executor, 'get_conn', side_effect=self._get_conn), \
                patch.object(executor, '_workspace', return_value=('workspace:chain', workspace, workspace)), \
                patch.object(executor, 'LazySandboxSessionManager', return_value=MagicMock()), \
                patch('app.services.skill_material_requirements_service.get_run_config_v2', side_effect=run_config), \
                patch('app.services.capability_library_service.list_capability_library', side_effect=inventory):
            calls = [('list_skills', {'keyword': '病历'})]
            if retry_with_filtered_row:
                calls.insert(0, ('list_skills', {'keyword': '首次无匹配'}))
            calls.append(('request_skill_selection', dict(skill_ids=['s0'],
                reason='confirmation_required', content_source={'kind': 'request'})))
            for round_number, (name, args) in enumerate(calls, 1):
                start_host_round(self.conn, runtime_run_id='runtime-run-1', attempt_id='attempt-1',
                    round_number=round_number, request_hash=canonical_sha256({'round': round_number}), now=self.now)
                spec = next(spec for spec in frozen['tool_specs'] if spec['name'] == name)
                invocation_id = f'018f3d2e-8f00-7abc-8def-{round_number:012x}'
                envelope = dict(schema_version='agent-runtime.v1', invocation_id=invocation_id,
                    run_id='runtime-run-1', attempt_id='attempt-1', tool_batch_id=f'batch:{invocation_id}',
                    tool_batch_size=1, tool_batch_index=0, tool_name=name, args=args, args_hash='0' * 64,
                    grant_id=self.grant['grant_id'], grant_token=self.grant['grant_token'],
                    deadline_at=(self.now + timedelta(milliseconds=spec['timeout_ms'])).isoformat(
                        timespec='microseconds').replace('+00:00', 'Z'),
                    cancellation_id=f'cancel:{invocation_id}', replay_policy=spec['replay_policy'])
                envelope['args_hash'] = canonical_domain_hash('tool_args_hash', envelope)
                accept_async_tool(self.conn, body=envelope, grant_token=self.grant['grant_token'],
                    now=self.now, derivation_key=self.key, allow_async=True)
                self.conn.commit()
                receipt = execute_agent_runtime_tool_job_sync(invocation_id, worker_id='prepare-chain',
                    now=self.now, completion_clock=lambda: self.now + timedelta(seconds=1))
                result = receipt['result']
                if retry_with_filtered_row and round_number == 1:
                    self.assertEqual(receipt['status'], 'failed')
                    self.assertEqual(result['code'], 'capability_discovery_empty')
                else:
                    self.assertEqual(receipt['status'], 'succeeded', result)
                    self.assertTrue(result['ok'], result)
                    if name == 'list_skills':
                        self.assertFalse(result['truncated'])
                        self.assertEqual([row['skill_id'] for row in result['skills']],
                            ['s0', 's1'] if retry_with_filtered_row else ['s0'])
                if name == 'request_skill_selection':
                    self.assertEqual(receipt['result']['control'], 'request_user_selection')
                    self.assertTrue(receipt['effect_committed'])
                    self.assertFalse(receipt['termination_eligible'])
                    replay = execute_agent_runtime_tool_job_sync(invocation_id, worker_id='replay', now=self.now)
                    self.assertFalse(replay['claimed'])

        self.assertEqual(result['selection']['candidates'][0]['category'], 'data_analysis')
        self.assertEqual(result['selection']['candidates'][0]['material_requirements']['fields'][0]['label'], '一次就诊')
        # Read the committed receipt through a fresh connection, as SSE and a
        # subsequent session GET do. Neither path relies on in-memory candidates.
        progress = {'call': dict(runId='runtime-run-1', status='success', events=[])}
        with self._get_conn() as restored:
            _attach_capability_selection_events(restored, progress)
            _attach_capability_selection_events(restored, progress)
        self.assertEqual(len(progress['call']['events']), 1)
        self.assertEqual(self.conn.execute(
            "SELECT count(*) AS n FROM domain_tool_receipts WHERE tool_name='request_skill_selection'"
        ).fetchone()['n'], 1)
        state = self.conn.execute(
            "SELECT capability_state_json FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'"
        ).fetchone()['capability_state_json']
        self.assertNotIn('unpublished', state['delivered_candidates'])
        self.assertEqual(set(state['delivered_candidates']),
            {'s0', 's1'} if retry_with_filtered_row else {'s0'})
        self.assertEqual(state['terminal_reason'], 'selection_required')
        self.assertNotIn('PRIVATE_KEY', json.dumps(progress))
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'], 0)

        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        checked = subprocess.run(['node', '--import', 'tsx', '-e', r'''
const assert = require('node:assert/strict');
const React = require('react');
require('./src/components/chat/entry-audit-test-support.ts');
const {buildAgentActivityView} = require('./src/components/chat/agentActivity.ts');
const {SkillRecommendationCards} = require('./src/components/chat/SkillRecommendationCards.tsx');
const {render, cleanup} = require('@testing-library/react');
const fs = require('node:fs');
const progress = JSON.parse(fs.readFileSync(0, 'utf8'));
const selection = buildAgentActivityView(progress).selection;
assert.equal(selection.prepareMode, true);
assert.equal(selection.candidates[0].category, 'data_analysis');
const field = selection.candidates[0].materialRequirements.fields[0];
assert.equal(field.label, '一次就诊');
assert.equal(field.type, 'encounter');
assert.equal(field.required, true);
const view = render(React.createElement(SkillRecommendationCards, {selection, chatStatus:'ready', submitting:false}));
assert.ok(view.getByText('需提供一次就诊。'));
assert.doesNotMatch(view.container.textContent, /选择后读取|都不用，直接处理/);
assert.equal(view.queryByText('其他'), null);
cleanup();
'''], cwd=frontend, input=json.dumps(progress['call']), capture_output=True, text=True, timeout=30)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)

    def test_default_host_start_replays_after_mutable_state_advances_between_rounds(self) -> None:
        turn = accept_turn(
            self.conn,
            chat_session_id="chat-1",
            runtime_session_id="runtime-session-1",
            client_message_id="host-multi-round-client",
            content="continue for more than one model round",
            dispatch_context={"caller_role": "member"},
            request_identity={},
        )
        context = dict(turn["dispatch_context_json"])
        context["runtime_run_id"] = "runtime-run-1"
        self.conn.execute(
            "UPDATE chat_agent_turns SET dispatch_context_json=%s::jsonb WHERE turn_id=%s",
            (json.dumps(context), turn["turn_id"]),
        )
        self.conn.commit()

        initial = create_default_host_run_from_binding(
            self.conn,
            runtime_run_id="runtime-run-1",
            attempt_id="attempt-1",
            now=self.now,
            allow_default_agent=True,
        )
        round_one = start_host_round(
            self.conn,
            runtime_run_id="runtime-run-1",
            attempt_id="attempt-1",
            round_number=1,
            request_hash=canonical_sha256({"round": 1}),
            now=self.now + timedelta(seconds=1),
        )

        replay = create_default_host_run_from_binding(
            self.conn,
            runtime_run_id="runtime-run-1",
            attempt_id="attempt-1",
            now=self.now + timedelta(seconds=2),
            allow_default_agent=True,
        )

        self.assertEqual(replay["runtime_run_id"], initial["runtime_run_id"])
        self.assertEqual(replay["attempt_id"], "attempt-1")
        self.assertEqual(replay["runtime_session_id"], "runtime-session-1")
        self.assertEqual(replay["frozen_target_hash"], initial["frozen_target_hash"])
        self.assertNotEqual(replay["capability_state_hash"], initial["capability_state_hash"])
        self.assertEqual(int(replay["current_round"]), 1)
        self.assertEqual(int(replay["state_version"]), int(round_one["state_version"]))

        with self.assertRaisesRegex(AgentHostPolicyError, "agent_host_binding_invalid"):
            create_default_host_run_from_binding(
                self.conn,
                runtime_run_id="runtime-run-1",
                attempt_id="attempt-2",
                now=self.now + timedelta(seconds=3),
                allow_default_agent=True,
            )
        with self.assertRaisesRegex(AgentHostPolicyError, "agent_host_run_conflict"):
            create_host_run(
                self.conn,
                runtime_run_id="runtime-run-1",
                attempt_id="attempt-1",
                capability_state=_capability_state(),
                orchestration_state=_orchestration_state(),
                runtime_counters=_runtime_counters(),
                frozen_target={"chat_session_id": "different-target"},
                now=self.now + timedelta(seconds=4),
                allow_default_agent=True,
            )

    def test_default_host_replay_uses_frozen_target_when_live_contract_changes(self) -> None:
        turn = accept_turn(
            self.conn,
            chat_session_id="chat-1",
            runtime_session_id="runtime-session-1",
            client_message_id="host-live-contract-drift-client",
            content="read the bound source",
            dispatch_context={"caller_role": "member"},
            request_identity={},
        )
        context = dict(turn["dispatch_context_json"])
        context["runtime_run_id"] = "runtime-run-1"
        self.conn.execute(
            "UPDATE chat_agent_turns SET dispatch_context_json=%s::jsonb WHERE turn_id=%s",
            (json.dumps(context), turn["turn_id"]),
        )
        self.conn.commit()

        first_contract = {"document_context": {"documents": ["source-a"]}}
        changed_contract = {"document_context": {"documents": ["source-a", "source-b"]}}
        with patch(
            "app.services.agent_controlled_excerpt_contract_service.composable_qfo_runtime_available",
            return_value=True,
        ), patch(
            "app.services.agent_controlled_excerpt_contract_service.build_composable_qfo_contract",
            side_effect=[first_contract, changed_contract],
        ) as build_contract:
            initial = create_default_host_run_from_binding(
                self.conn,
                runtime_run_id="runtime-run-1",
                attempt_id="attempt-1",
                now=self.now,
                allow_default_agent=True,
            )
            replay = create_default_host_run_from_binding(
                self.conn,
                runtime_run_id="runtime-run-1",
                attempt_id="attempt-1",
                now=self.now + timedelta(seconds=1),
                allow_default_agent=True,
            )

        self.assertEqual(build_contract.call_count, 1)
        self.assertEqual(replay["frozen_target_hash"], initial["frozen_target_hash"])
        self.assertEqual(
            replay["frozen_target_json"]["composable_qfo_contract"],
            first_contract,
        )

    def test_bulk_delete_uses_visible_snapshot_and_reaches_durable_terminal_state(self) -> None:
        self.conn.execute(
            """INSERT INTO chat_sessions(
                 session_id,title,user_id,status,message_count,session_type,runtime_kind,
                 runtime_lifecycle_state,created_at,updated_at
               ) VALUES
                 ('legacy-visible','Visible','user-1','active',0,'chat','legacy','open',%s,%s),
                 ('legacy-hidden','Hidden','user-1','active',0,'internal_only','legacy','open',%s,%s)""",
            (self.now.isoformat(), self.now.isoformat(), self.now.isoformat(), self.now.isoformat()),
        )
        result = create_bulk_delete_request(
            self.conn,
            subject_user_id="user-1",
            department_id="department-1",
            request_id="bulk-delete-1",
            now=self.now,
        )
        self.conn.commit()
        self.assertEqual(result["accepted_count"], 2)
        self.assertEqual(result["deleted_count"], 1)
        self.assertEqual(result["pending_count"], 1)
        remaining = self.conn.execute(
            "SELECT session_id FROM chat_sessions ORDER BY session_id"
        ).fetchall()
        self.assertEqual([row["session_id"] for row in remaining], ["chat-1", "legacy-hidden"])

        node = _LifecycleNode()
        for _ in range(3):
            reconcile_lifecycle_operations(node, limit=10)
        bulk = self.conn.execute(
            """SELECT state,completed_at FROM chat_session_bulk_lifecycle_requests
                WHERE subject_user_id='user-1' AND request_id='bulk-delete-1' AND action='delete'"""
        ).fetchone()
        self.assertEqual(bulk["state"], "completed")
        self.assertIsNotNone(bulk["completed_at"])
        self.assertIsNone(self.conn.execute(
            "SELECT session_id FROM chat_sessions WHERE session_id='chat-1'"
        ).fetchone())

    def test_host_round_is_strictly_ordered_idempotent_and_hash_guarded(self) -> None:
        row = create_host_run(
            self.conn, runtime_run_id="runtime-run-1", attempt_id="attempt-1",
            capability_state=_capability_state(), orchestration_state=_orchestration_state(),
            runtime_counters=_runtime_counters(), frozen_target={"chat_session_id": "chat-1"},
            now=self.now, allow_default_agent=True,
        )
        self.assertEqual(row["state"], "active")
        request_hash = canonical_sha256({"round": 1})
        first = start_host_round(
            self.conn, runtime_run_id="runtime-run-1", attempt_id="attempt-1",
            round_number=1, request_hash=request_hash, now=self.now,
        )
        replay = start_host_round(
            self.conn, runtime_run_id="runtime-run-1", attempt_id="attempt-1",
            round_number=1, request_hash=request_hash, now=self.now,
        )
        self.assertEqual(first, replay)
        with self.assertRaisesRegex(AgentHostPolicyError, "agent_host_round_conflict"):
            start_host_round(
                self.conn, runtime_run_id="runtime-run-1", attempt_id="attempt-1",
                round_number=1, request_hash="f" * 64, now=self.now,
            )

    def test_generic_finalizer_rewrites_before_commit_and_completion_proves_entry(self) -> None:
        create_host_run(
            self.conn, runtime_run_id="runtime-run-1", attempt_id="attempt-1",
            capability_state=_capability_state(), orchestration_state=_orchestration_state(),
            runtime_counters=_runtime_counters(), frozen_target={"chat_session_id": "chat-1"},
            now=self.now, allow_default_agent=True,
        )
        start_host_round(
            self.conn, runtime_run_id="runtime-run-1", attempt_id="attempt-1",
            round_number=1, request_hash=canonical_sha256({"round": 1}), now=self.now,
        )
        self._insert_model_audit()
        candidate = "结论。\n来源：《伪造.pdf》第 2 页"
        request = {
            "schema_version": "agent-runtime.v1", "request_id": "finalize-1", "request_hash": "",
            "attempt_id": "attempt-1", "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode("utf-8")).hexdigest(),
            "tool_receipt_refs": [], "model_receipt_refs": ["audit-1"],
        }
        request["request_hash"] = canonical_domain_hash("assistant_finalization_request_hash", request)
        finalization = finalize_default_agent_assistant(
            self.conn, run_id="runtime-run-1", body=request, now=self.now,
            allow_default_agent=True,
        )
        self.assertEqual(finalization["finalization_kind"], "generic_citation_audit")
        self.assertEqual(finalization["final_text"], KB_CURRENT_RUN_EVIDENCE_REQUIRED_TEXT)
        self.assertEqual(
            finalization["artifact_projection_json"]["kb_finalization"]["failure_code"],
            KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE,
        )
        message = {
            "role": "assistant", "content": [{"type": "text", "text": finalization["final_text"]}],
            "api": "yxdp-python-gateway", "provider": "yxdp-python", "model": "default_agent_turn_v1",
            "usage": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "totalTokens": 0,
                      "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0}},
            "stopReason": "stop", "timestamp": 1,
        }
        self.conn.execute(
            sql.SQL("INSERT INTO {}.agent_entries (session_id,id,entry_type,payload) VALUES (%s,%s,'message',%s::jsonb)")
            .format(sql.Identifier(self.schema)),
            ("runtime-session-1", "entry-final-1", json.dumps({"message": message}, ensure_ascii=False)),
        )
        completion = {
            "schema_version": "agent-runtime.v1", "verification_id": "verify-1", "request_hash": "",
            "run_id": "runtime-run-1", "completion_kind": "default_agent_turn_v1",
            "tool_receipt_refs": [], "model_receipt_refs": ["audit-1"],
            "business_refs": [
                f"assistant_finalization:{finalization['receipt_id']}", "entry:entry-final-1",
            ],
        }
        completion["request_hash"] = canonical_domain_hash("completion_request_hash", completion)
        receipt = verify_completion(
            self.conn, body=completion, now=self.now, allow_default_agent=True,
        )
        self.assertTrue(receipt["qualified"])
        host = self.conn.execute(
            "SELECT state FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'"
        ).fetchone()
        self.assertEqual(host["state"], "terminal")
        replay_request = dict(completion)
        replay_request["verification_id"] = "verify-1-retry"
        replay_request["request_hash"] = canonical_domain_hash("completion_request_hash", replay_request)
        replay = verify_completion(
            self.conn, body=replay_request, now=self.now, allow_default_agent=True,
        )
        self.assertEqual(replay["completion_receipt_id"], receipt["completion_receipt_id"])
        self.assertTrue(replay["qualified"])

    def test_file_calculation_parent_deliver_restores_candidate_and_qualifies(self) -> None:
        self._assert_file_calculation_parent_closeout("deliver")

    def test_file_calculation_parent_uncertain_preserves_notice_and_qualifies(self) -> None:
        self._assert_file_calculation_parent_closeout("uncertain")

    def _assert_file_calculation_parent_closeout(self, choice: str) -> None:
        from app.services.agent_composable_parent_boundary_service import _terminal
        from app.services.agent_controlled_excerpt_contract_service import COMPOSABLE_DELIVERY_CONTRACT_VERSION
        from app.services.agent_controlled_excerpt_tool_service import SANDBOX_FILE_CALCULATION_NOTICE

        self._start_host()
        self._insert_model_audit()
        contract = {"contract_version": COMPOSABLE_DELIVERY_CONTRACT_VERSION,
            "document_context": {}, "chat_session_id": "chat-1", "actor_user_id": "user-1"}
        frozen = {"composable_qfo_contract": contract,
            "composable_qfo_contract_hash": canonical_sha256(contract), "runtime_file_ids": ["file-1"]}
        self.conn.execute(
            "UPDATE agent_host_runs SET frozen_target_json=%s::jsonb,frozen_target_hash=%s WHERE runtime_run_id='runtime-run-1'",
            (json.dumps(frozen), canonical_sha256(frozen)),
        )
        candidate = "  上传文件合计 30。 \n"
        state = {"candidate_text": candidate, "candidate_text_hash": hashlib.sha256(candidate.encode()).hexdigest()}
        self.conn.execute(
            """UPDATE agent_host_rounds SET response_json=%s::jsonb
                WHERE runtime_run_id='runtime-run-1' AND attempt_id='attempt-1' AND round=1""",
            (json.dumps({"composable_completion_preflight": state}),),
        )
        # A later round from another attempt must never supply the candidate.
        self.conn.execute(
            """INSERT INTO agent_host_rounds(runtime_run_id,attempt_id,round,request_hash,response_json,state_version)
                VALUES ('runtime-run-1','other-attempt',99,%s,%s::jsonb,1)""",
            ("a" * 64, json.dumps({"composable_completion_preflight": {
                "candidate_text": "foreign", "candidate_text_hash": hashlib.sha256(b"foreign").hexdigest()}})),
        )
        self.conn.execute("ALTER TABLE agent_entries ADD COLUMN seq BIGSERIAL")
        terminal = _terminal({"phase": "completion_review", "parent_decision": {"decision": choice,
            "continuation": {"kind": "none", "request_quote": "", "required_result_refs": []}}},
            unfinished=choice == "uncertain")
        ids = ["00000000-0000-0000-0000-000000000201", "00000000-0000-0000-0000-000000000202"]
        for invocation_id, receipt_id, name, result in (
            (ids[0], "file-execution", "execute_command", {"ok": True, "exit_code": 0,
                "sandbox_input_files": [{"file_id": "file-1", "path": "/input/data.csv"}], "stdout": "total=30"}),
            (ids[1], "parent-terminal", "document_source_quote", terminal),
        ):
            self.conn.execute(
                """INSERT INTO agent_entries(session_id,id,entry_type,payload)
                    VALUES ('runtime-session-1',%s,'message','{}'::jsonb)""", (f"batch:{invocation_id}",),
            )
            self._insert_tool_receipt(invocation_id=invocation_id, receipt_id=receipt_id, tool_name=name,
                result=result, termination_eligible=name == "document_source_quote")
        request = {"schema_version": "agent-runtime.v1", "request_id": "file-finalize", "request_hash": "",
            "attempt_id": "attempt-1", "candidate_text": "", "candidate_text_hash": hashlib.sha256(b"").hexdigest(),
            "tool_receipt_refs": ["file-execution", "parent-terminal"], "model_receipt_refs": ["audit-1"]}
        request["request_hash"] = canonical_domain_hash("assistant_finalization_request_hash", request)
        finalization = finalize_default_agent_assistant(
            self.conn, run_id="runtime-run-1", body=request, now=self.now, allow_default_agent=True)
        expected = candidate + SANDBOX_FILE_CALCULATION_NOTICE
        if choice == "uncertain":
            expected += "\n\n" + terminal["parent_unfinished_status"]
        self.assertEqual(expected, finalization["final_text"])
        basis = finalization["artifact_projection_json"]["sandbox_file_calculation"]
        self.assertEqual(1, basis["source_round"])
        self.assertEqual(state["candidate_text_hash"], basis["candidate_text_hash"])
        self.assertEqual([{"invocation_id": ids[0], "receipt_id": "file-execution"}], basis["execution_receipts"])
        completion = self._verify_with_open_task(finalization=finalization,
            tool_receipt_refs=request["tool_receipt_refs"], entry_id="file-final-entry", verification_id="file-verify")
        self.assertTrue(completion["qualified"], completion)
        self.assertTrue(any(ref.startswith("host_source_finalization:") for ref in completion["validation_refs"]))
        tasks = self.conn.execute(
            """SELECT value FROM agent_registers WHERE session_id='runtime-session-1'
                AND namespace='fact.custom' AND register_key='yxdp.tasks/runtime-run-1'""",
        ).fetchone()["value"]
        self.assertEqual("pending", tasks["tasks"][0]["status"])

    def test_ordinary_answer_cannot_use_selection_open_task_exception(self) -> None:
        finalization = self._create_generic_finalization()
        completion = self._verify_with_open_task(
            finalization=finalization,
            tool_receipt_refs=[],
            entry_id="entry-ordinary-open-task",
            verification_id="verify-ordinary-open-task",
        )
        self.assertFalse(completion["qualified"])
        self.assertIn("completion_default_tasks_open", completion["failure_codes"])

    def test_actual_child_keeps_run_skill_contract_and_open_task_gate(self) -> None:
        self._start_host()
        self._insert_model_audit()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789d1"
        self.conn.execute(
            """INSERT INTO skills (
                 skill_id,skill_name,skill_code,skill_category,applicable_review_type,
                 created_at,updated_at
               ) VALUES ('skill-child','Child','child','test','general',%s,%s)""",
            (self.now.isoformat(), self.now.isoformat()),
        )
        self.conn.execute(
            """INSERT INTO general_runs (
                 run_id,skill_id,user_id,input_text,options_json,status,created_at
               ) VALUES ('child-run-valid','skill-child','user-1','safe fixture',%s,'success',%s)""",
            (
                json.dumps({
                    "parent_agent_run_id": "runtime-run-1",
                    "parent_agent_invocation_id": invocation_id,
                }),
                self.now.isoformat(),
            ),
        )
        facts: list[dict] = []
        result = {
            "ok": True,
            "status": "success",
            "control": "continue",
            "child_run_id": "child-run-valid",
            "grounded_fact_sets": facts,
            "grounded_fact_sets_complete": True,
            "grounded_fact_sets_hash": canonical_sha256(facts),
        }
        self._insert_tool_receipt(
            invocation_id=invocation_id,
            receipt_id="tool-receipt-child-valid",
            tool_name="run_skill",
            result=result,
            business_refs=["child-run-valid"],
        )
        candidate = "child result accepted"
        request = {
            "schema_version": "agent-runtime.v1",
            "request_id": "finalize-child-valid",
            "request_hash": "",
            "attempt_id": "attempt-1",
            "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode("utf-8")).hexdigest(),
            "tool_receipt_refs": ["tool-receipt-child-valid"],
            "model_receipt_refs": ["audit-1"],
        }
        request["request_hash"] = canonical_domain_hash(
            "assistant_finalization_request_hash", request
        )
        finalization = finalize_default_agent_assistant(
            self.conn,
            run_id="runtime-run-1",
            body=request,
            now=self.now + timedelta(seconds=2),
            allow_default_agent=True,
        )
        self.assertEqual(finalization["final_text"], candidate)
        completion = self._verify_with_open_task(
            finalization=finalization,
            tool_receipt_refs=["tool-receipt-child-valid"],
            entry_id="entry-child-open-task",
            verification_id="verify-child-open-task",
        )
        self.assertFalse(completion["qualified"])
        self.assertIn("completion_default_tasks_open", completion["failure_codes"])

    def test_request_skill_selection_control_qualifies_and_hydrates_from_receipt(self) -> None:
        self._start_host()
        self._insert_model_audit()
        candidates = [
            self._selection_candidate("skill-a", "version-a"),
            self._selection_candidate("skill-b", "version-b"),
        ]
        result = {
            "ok": True,
            "code": "skill_selection_required",
            "control": "request_user_selection",
            "terminal": True,
            "terminal_reason": "selection_required",
            "selection": {"reason": "ambiguous", "candidates": candidates},
            "display_summary": "请选择一个能力继续",
        }
        self._insert_tool_receipt(
            invocation_id="018f3d2e-8f00-7abc-8def-0123456789d2",
            receipt_id="tool-receipt-request-selection",
            tool_name="request_skill_selection",
            result=result,
        )
        candidate = "请选择一个能力继续。"
        request = {
            "schema_version": "agent-runtime.v1",
            "request_id": "finalize-request-selection",
            "request_hash": "",
            "attempt_id": "attempt-1",
            "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode("utf-8")).hexdigest(),
            "tool_receipt_refs": ["tool-receipt-request-selection"],
            "model_receipt_refs": ["audit-1"],
        }
        request["request_hash"] = canonical_domain_hash(
            "assistant_finalization_request_hash", request
        )
        finalization = finalize_default_agent_assistant(
            self.conn,
            run_id="runtime-run-1",
            body=request,
            now=self.now + timedelta(seconds=2),
            allow_default_agent=True,
        )
        completion = self._verify_with_open_task(
            finalization=finalization,
            tool_receipt_refs=["tool-receipt-request-selection"],
            entry_id="entry-request-selection",
            verification_id="verify-request-selection",
        )
        self.assertTrue(completion["qualified"], completion)
        progress = {
            "tool-call": {"runId": "runtime-run-1", "status": "success", "events": []}
        }
        _attach_capability_selection_events(self.conn, progress)
        _attach_capability_selection_events(self.conn, progress)
        events = progress["tool-call"]["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["payload"]["selection"]["candidates"], candidates)

    def test_generic_finalizer_persists_ambiguous_projection_fail_closed_idempotently(self) -> None:
        self._start_host()
        self._insert_model_audit()
        registry = HostReceiptRegistry(
            request_id="ambiguous-fixture",
            scope=SCOPE_SYSTEM_KB,
            run_id="runtime-run-1",
        )
        receipts = []
        for ordinal in (1, 2):
            receipts.append(
                registry.mint(
                    document_id=f"doc-{ordinal}",
                    document_name="同名共识.pdf",
                    usage=USAGE_CITATION,
                    runtime_owner=RUNTIME_OWNER_TOOL_RUNTIME,
                    chunk_id=f"chunk-{ordinal}",
                    page_no=9,
                    exact_evidence_scope={
                        "retrieval_tier": "canonical",
                        "doc_id": f"doc-{ordinal}",
                        "active_parse_run_id": f"parse-{ordinal}",
                        "active_projection_id": f"projection-{ordinal}",
                    },
                    origin_run_id="runtime-run-1",
                ).to_public()
            )
        self._insert_tool_receipt(
            invocation_id="00000000-0000-0000-0000-000000000102",
            receipt_id="ambiguous-tool-receipt",
            tool_name="search_skill_kb",
            result={
                "_host_finalizer": {
                    "source_receipts": receipts,
                    "kb_search_audit": [
                        {
                            "status": "success",
                            "results": [
                                {"doc_title": "同名共识.pdf", "page_no": 9},
                                {"doc_title": "同名共识.pdf", "page_no": 9},
                            ],
                        }
                    ],
                }
            },
            evidence_refs=["evidence-authoritative-1"],
        )
        candidate = (
            "成人剂量每次 20 mg，每日 2 次，疗程 14 天；"
            "儿童剂量 1 mg/kg。依据：《同名共识.pdf》第 9 页。"
        )
        request = {
            "schema_version": "agent-runtime.v1",
            "request_id": "finalize-ambiguous",
            "request_hash": "",
            "attempt_id": "attempt-1",
            "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode("utf-8")).hexdigest(),
            "tool_receipt_refs": ["ambiguous-tool-receipt"],
            "model_receipt_refs": ["audit-1"],
        }
        request["request_hash"] = canonical_domain_hash(
            "assistant_finalization_request_hash",
            request,
        )

        finalization = finalize_default_agent_assistant(
            self.conn,
            run_id="runtime-run-1",
            body=request,
            now=self.now,
            allow_default_agent=True,
        )
        replay = finalize_default_agent_assistant(
            self.conn,
            run_id="runtime-run-1",
            body=request,
            now=self.now,
            allow_default_agent=True,
        )
        self.conn.commit()

        self.assertEqual(finalization["finalization_kind"], "generic_citation_audit")
        self.assertEqual(finalization["final_text"], KB_EVIDENCE_BINDING_FAILED_TEXT)
        self.assertEqual(
            finalization["final_text_hash"],
            hashlib.sha256(KB_EVIDENCE_BINDING_FAILED_TEXT.encode("utf-8")).hexdigest(),
        )
        self.assertEqual(
            finalization["artifact_projection_json"]["knowledge_grounding"],
            {"status": "not_used", "scope": "system_kb", "sources": []},
        )
        self.assertEqual(replay, finalization)
        for forbidden in (
            "成人剂量",
            "儿童剂量",
            "20 mg",
            "每日 2 次",
            "14 天",
            "1 mg/kg",
            "同名共识.pdf",
            "第 9 页",
        ):
            self.assertNotIn(forbidden, finalization["final_text"])

        stored = self.conn.execute(
            """SELECT finalization_kind,final_text,final_text_hash,
                      artifact_projection_json,evidence_refs,tool_receipt_refs,model_receipt_refs
                 FROM assistant_finalization_receipts
                WHERE run_id='runtime-run-1' AND attempt_id='attempt-1'"""
        ).fetchone()
        self.assertEqual(stored["finalization_kind"], "generic_citation_audit")
        self.assertEqual(stored["final_text"], KB_EVIDENCE_BINDING_FAILED_TEXT)
        self.assertEqual(stored["final_text_hash"], finalization["final_text_hash"])
        self.assertEqual(
            stored["artifact_projection_json"]["knowledge_grounding"],
            {"status": "not_used", "scope": "system_kb", "sources": []},
        )
        self.assertEqual(stored["evidence_refs"], ["evidence-authoritative-1"])
        self.assertEqual(stored["tool_receipt_refs"], ["ambiguous-tool-receipt"])
        self.assertEqual(stored["model_receipt_refs"], ["audit-1"])
        public_payload = json.dumps(
            stored["artifact_projection_json"], ensure_ascii=False, sort_keys=True,
        )
        self.assertNotIn("ambiguous_document_name", public_payload)
        self.assertNotIn("rejected_citations", public_payload)
        self.assertNotIn("doc-1", public_payload)
        self.assertNotIn("doc-2", public_payload)

    def test_failed_search_receipt_cannot_release_stale_citation_body(self) -> None:
        self._start_host()
        self._insert_model_audit()
        self._insert_tool_receipt(
            invocation_id="00000000-0000-0000-0000-000000000103",
            receipt_id="failed-search-tool-receipt",
            tool_name="search_skill_kb",
            receipt_status="failed",
            result={
                "ok": False,
                "error": "retrieval_deadline_exceeded",
                "_host_finalizer": {
                    "source_receipts": [],
                    "kb_search_audit": [
                        {"status": "error", "error": "search_error"}
                    ],
                },
            },
        )
        candidate = "历史医学结论仍然存在。\n依据：《旧轮指南.pdf》第 8 页。"
        request = {
            "schema_version": "agent-runtime.v1",
            "request_id": "finalize-failed-search",
            "request_hash": "",
            "attempt_id": "attempt-1",
            "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode("utf-8")).hexdigest(),
            "tool_receipt_refs": ["failed-search-tool-receipt"],
            "model_receipt_refs": ["audit-1"],
        }
        request["request_hash"] = canonical_domain_hash(
            "assistant_finalization_request_hash", request,
        )

        finalization = finalize_default_agent_assistant(
            self.conn,
            run_id="runtime-run-1",
            body=request,
            now=self.now,
            allow_default_agent=True,
        )

        self.assertEqual(finalization["final_text"], KB_CURRENT_RUN_EVIDENCE_REQUIRED_TEXT)
        self.assertEqual(
            finalization["artifact_projection_json"]["kb_finalization"]["failure_code"],
            KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE,
        )
        self.assertNotIn("历史医学结论", finalization["final_text"])
        self.assertNotIn("旧轮指南", finalization["final_text"])

    def test_empty_search_receipt_cannot_release_stale_citation_body(self) -> None:
        self._start_host()
        self._insert_model_audit()
        self._insert_tool_receipt(
            invocation_id="00000000-0000-0000-0000-000000000105",
            receipt_id="empty-search-tool-receipt",
            tool_name="search_skill_kb",
            result={
                "ok": True,
                "results": [],
                "_host_finalizer": {
                    "source_receipts": [],
                    "kb_search_audit": [
                        {"status": "empty", "results": []}
                    ],
                },
            },
        )
        candidate = "历史医学结论仍然存在。\n依据：《旧轮指南.pdf》第 8 页。"
        request = {
            "schema_version": "agent-runtime.v1",
            "request_id": "finalize-empty-search",
            "request_hash": "",
            "attempt_id": "attempt-1",
            "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode("utf-8")).hexdigest(),
            "tool_receipt_refs": ["empty-search-tool-receipt"],
            "model_receipt_refs": ["audit-1"],
        }
        request["request_hash"] = canonical_domain_hash(
            "assistant_finalization_request_hash", request,
        )

        finalization = finalize_default_agent_assistant(
            self.conn,
            run_id="runtime-run-1",
            body=request,
            now=self.now,
            allow_default_agent=True,
        )

        self.assertEqual(finalization["final_text"], KB_CURRENT_RUN_EVIDENCE_REQUIRED_TEXT)
        self.assertEqual(
            finalization["artifact_projection_json"]["kb_finalization"]["failure_code"],
            KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE,
        )
        self.assertIn(
            finalization["artifact_projection_json"].get("knowledge_grounding"),
            (None, {"status": "not_used", "scope": "system_kb", "sources": []}),
        )
        self.assertNotIn("历史医学结论", finalization["final_text"])
        self.assertNotIn("旧轮指南", finalization["final_text"])
        self.assertNotIn("依据：", finalization["final_text"])

    def test_successful_search_requires_and_accepts_restorable_current_run_source(self) -> None:
        self._start_host()
        self._insert_model_audit()
        registry = HostReceiptRegistry(
            request_id="current-evidence-fixture",
            scope=SCOPE_SYSTEM_KB,
            run_id="runtime-run-1",
        )
        receipt = registry.mint(
            document_id="current-doc",
            document_name="当前轮指南.pdf",
            usage=USAGE_CITATION,
            runtime_owner=RUNTIME_OWNER_TOOL_RUNTIME,
            chunk_id="current-chunk",
            page_no=6,
            exact_evidence_scope={
                "retrieval_tier": "canonical",
                "doc_id": "current-doc",
                "active_parse_run_id": "current-parse",
                "active_projection_id": "current-projection",
            },
            evidence_text_hash="c" * 64,
            origin_run_id="runtime-run-1",
        ).to_public()
        self._insert_tool_receipt(
            invocation_id="00000000-0000-0000-0000-000000000104",
            receipt_id="successful-search-tool-receipt",
            tool_name="search_skill_kb",
            result={
                "_host_finalizer": {
                    "source_receipts": [receipt],
                    "kb_search_audit": [
                        {
                            "status": "success",
                            "results": [
                                {"doc_title": "当前轮指南.pdf", "page_no": 6}
                            ],
                        }
                    ],
                }
            },
        )
        candidate = "当前轮可核验结论。\n依据：《当前轮指南.pdf》第 6 页。"
        request = {
            "schema_version": "agent-runtime.v1",
            "request_id": "finalize-current-evidence",
            "request_hash": "",
            "attempt_id": "attempt-1",
            "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode("utf-8")).hexdigest(),
            "tool_receipt_refs": ["successful-search-tool-receipt"],
            "model_receipt_refs": ["audit-1"],
        }
        request["request_hash"] = canonical_domain_hash(
            "assistant_finalization_request_hash", request,
        )

        finalization = finalize_default_agent_assistant(
            self.conn,
            run_id="runtime-run-1",
            body=request,
            now=self.now,
            allow_default_agent=True,
        )

        self.assertEqual(finalization["final_text"], candidate)
        grounding = finalization["artifact_projection_json"]["knowledge_grounding"]
        self.assertEqual(grounding["status"], "used")
        self.assertEqual(grounding["sources"][0]["origin_run_id"], "runtime-run-1")

    def test_default_completion_rejects_a_length_truncated_committed_message(self) -> None:
        self._start_host()
        self._insert_model_audit()
        candidate = "truncated candidate"
        request = {
            "schema_version": "agent-runtime.v1", "request_id": "finalize-length", "request_hash": "",
            "attempt_id": "attempt-1", "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode("utf-8")).hexdigest(),
            "tool_receipt_refs": [], "model_receipt_refs": ["audit-1"],
        }
        request["request_hash"] = canonical_domain_hash("assistant_finalization_request_hash", request)
        finalization = finalize_default_agent_assistant(
            self.conn, run_id="runtime-run-1", body=request, now=self.now,
            allow_default_agent=True,
        )
        message = {
            "role": "assistant", "content": [{"type": "text", "text": finalization["final_text"]}],
            "api": "yxdp-python-gateway", "provider": "yxdp-python", "model": "default_agent_turn_v1",
            "usage": {"input": 0, "output": 2000, "cacheRead": 0, "cacheWrite": 0, "totalTokens": 2000,
                      "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0}},
            "stopReason": "length", "timestamp": 1,
        }
        self.conn.execute(
            sql.SQL("INSERT INTO {}.agent_entries (session_id,id,entry_type,payload) VALUES (%s,%s,'message',%s::jsonb)")
            .format(sql.Identifier(self.schema)),
            ("runtime-session-1", "entry-final-length", json.dumps({"message": message}, ensure_ascii=False)),
        )
        completion = {
            "schema_version": "agent-runtime.v1", "verification_id": "verify-length", "request_hash": "",
            "run_id": "runtime-run-1", "completion_kind": "default_agent_turn_v1",
            "tool_receipt_refs": [], "model_receipt_refs": ["audit-1"],
            "business_refs": [
                f"assistant_finalization:{finalization['receipt_id']}", "entry:entry-final-length",
            ],
        }
        completion["request_hash"] = canonical_domain_hash("completion_request_hash", completion)
        receipt = verify_completion(
            self.conn, body=completion, now=self.now, allow_default_agent=True,
        )
        self.assertFalse(receipt["qualified"])
        self.assertIn("completion_default_committed_message_not_complete", receipt["failure_codes"])
        host = self.conn.execute(
            "SELECT state FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'"
        ).fetchone()
        self.assertEqual(host["state"], "lifecycle_blocked")

    def test_input_measurement_failure_cannot_be_qualified_by_completion_review(self) -> None:
        self._assert_controlled_failure_finalization("agent_controlled_input_measurement_unavailable", rejected=True)

    def test_on_time_source_stage_failure_allows_execution_failed_finalization(self) -> None:
        self._assert_controlled_failure_finalization("retrieval_deadline_exceeded", rejected=False)

    def test_invalid_review_decisions_persist_failure_and_host_notice(self) -> None:
        self._assert_controlled_failure_finalization(
            "limited_explanation_review_decisions_invalid", rejected=False,
            publication_status="selection_invalid",
        )

    def test_replaced_publication_persists_guard_reason(self) -> None:
        self._assert_controlled_failure_finalization(
            "retrieval_deadline_exceeded", rejected=False, damage_publication=True,
        )

    def test_completion_budget_exhaustion_persists_failure(self) -> None:
        self._assert_controlled_failure_finalization(
            "agent_controlled_completion_chain_budget_exhausted", rejected=False,
            publication_status="completion_budget_exhausted",
        )

    def test_valid_review_refusal_keeps_qualified_terminal(self) -> None:
        self._assert_controlled_failure_finalization(
            "limited_explanation_not_supported", rejected=False, publication_status="review_failed",
            legitimate_refusal=True,
        )

    def _assert_controlled_failure_finalization(
        self, code: str, *, rejected: bool, publication_status: str = "retrieval_failed",
        damage_publication: bool = False, legitimate_refusal: bool = False,
    ) -> None:
        turn = self._create_projection_turn("controlled-failure-projection")
        self.conn.execute(
            """UPDATE chat_agent_turns SET dispatch_context_json=dispatch_context_json
                  || '{"answer_mode":"enhanced"}'::jsonb WHERE turn_id=%s""",
            (turn["turn_id"],),
        )
        self._start_host()
        self._insert_model_audit()
        from backend.tests.unit.test_agent_composable_completion_loop import ComposableCompletionLoopFixedTests
        from app.services.agent_controlled_excerpt_tool_service import controlled_execution_failure_result
        fixture = ComposableCompletionLoopFixedTests()
        fixture.setUp()
        contract = {**fixture.contract, "chat_session_id": "chat-1", "actor_user_id": "user-1"}
        frozen = dict(self.conn.execute(
            "SELECT frozen_target_json FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'"
        ).fetchone()["frozen_target_json"])
        frozen.update({"composable_qfo_enabled": True, "composable_qfo_contract": contract,
                       "composable_qfo_contract_hash": canonical_sha256(contract)})
        self.conn.execute(
            "UPDATE agent_host_runs SET frozen_target_json=%s::jsonb,frozen_target_hash=%s WHERE runtime_run_id='runtime-run-1'",
            (json.dumps(frozen), canonical_sha256(frozen)),
        )
        self.conn.execute("ALTER TABLE agent_entries ADD COLUMN seq BIGSERIAL")
        for identifier in ("00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"):
            self.conn.execute(
                "INSERT INTO agent_entries(session_id,id,entry_type,payload) VALUES ('runtime-session-1',%s,'message','{}'::jsonb)",
                ("batch:" + identifier,),
            )
        failed_result = controlled_execution_failure_result(self.conn, {
            **fixture.invocation, "run_id": "runtime-run-1", "attempt_id": "attempt-1",
            "invocation_id": "00000000-0000-4000-8000-000000000001", "resource_id": "chat-1",
            "subject_user_id": "user-1", "frozen_target_json": frozen, "args_json": {"action": "query"},
        }, code)
        if not rejected:
            from app.services import agent_controlled_excerpt_tool_service as source_tool
            from app.services.document_source_reading_service import ReadingBudget
            stage_result = source_tool._fixed_terminal(
                context=contract["document_context"], phase="query", publication_status=publication_status,
                failure_kind=code, prior=[], budget=ReadingBudget(), policy=fixture.policy,
                retrieval_failure_details=(
                    {"deadline_stage": "unit_validation", "limitations": [code]}
                    if publication_status == "retrieval_failed" else None
                ))
            failed_result = source_tool._localize_terminal(stage_result, fixture.policy)
        self.assertEqual(failed_result["publication_result"]["publication"]["status"], publication_status)
        if damage_publication:
            failed_result["publication_result"]["publication"]["publication_hash"] = "invalid"
        self._insert_tool_receipt(
            invocation_id="00000000-0000-4000-8000-000000000001", receipt_id="measurement-failed",
            tool_name="document_source_quote", receipt_status="failed" if rejected else "succeeded",
            effect_committed=not rejected, result=failed_result,
        )
        self._insert_tool_receipt(
            invocation_id="00000000-0000-4000-8000-000000000002", receipt_id="completion-approved",
            tool_name="document_source_quote", termination_eligible=True,
            result={"ok": True, "phase": "completion_review", "terminal": True,
                    "status": "evidence_unavailable_after_completed_reading",
                    "terminal_reason": "default_agent_composable_evidence_unavailable_v1"},
        )
        body = {"schema_version": "agent-runtime.v1", "request_id": "measurement-finalize",
                "request_hash": "", "attempt_id": "attempt-1", "candidate_text": "",
                "candidate_text_hash": hashlib.sha256(b"").hexdigest(),
                "tool_receipt_refs": ["measurement-failed", "completion-approved"],
                "model_receipt_refs": ["audit-1"]}
        body["request_hash"] = canonical_domain_hash("assistant_finalization_request_hash", body)
        if rejected:
            with self.assertRaisesRegex(AgentAssistantFinalizationError, code):
                finalize_default_agent_assistant(self.conn, run_id="runtime-run-1", body=body,
                                                 now=self.now, allow_default_agent=True)
            self.assertEqual(self.conn.execute(
                "SELECT count(*) AS n FROM assistant_finalization_receipts WHERE run_id='runtime-run-1'"
            ).fetchone()["n"], 0)
            self.assertEqual(self.conn.execute(
                "SELECT count(*) AS n FROM completion_receipts WHERE run_id='runtime-run-1'"
            ).fetchone()["n"], 0)
            self.assertEqual(self.conn.execute(
                "SELECT state FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'"
            ).fetchone()["state"], "lifecycle_blocked")

        else:
            receipt = finalize_default_agent_assistant(self.conn, run_id="runtime-run-1", body=body,
                now=self.now, allow_default_agent=True)
            expected_error = (None if legitimate_refusal else
                              "publication_commit_validation_failed" if damage_publication else code)
            parts = receipt["artifact_projection_json"]["composable_response_parts"]
            self.assertEqual("insufficient_evidence" if legitimate_refusal else "execution_failed", parts["answer_outcome"])
            self.assertEqual(expected_error, parts.get("answer_error_code"))
            self.assertEqual([], receipt["evidence_refs"])
            host = self.conn.execute("SELECT state FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'").fetchone()
            self.assertEqual("finalizing", host["state"])
            entry_id = "entry-controlled-failure-projection"
            item = self._projection_item(entry_id=entry_id, text=receipt["final_text"])
            self.conn.execute(
                "INSERT INTO agent_entries(session_id,id,entry_type,payload) VALUES (%s,%s,'message',%s::jsonb)",
                ("runtime-session-1", entry_id, json.dumps({"message": item["message"]}, ensure_ascii=False)),
            )
            completion_request = {
                "schema_version": "agent-runtime.v1", "verification_id": "verify-controlled-failure",
                "request_hash": "", "run_id": "runtime-run-1", "completion_kind": "default_agent_turn_v1",
                "tool_receipt_refs": body["tool_receipt_refs"], "model_receipt_refs": ["audit-1"],
                "business_refs": [f"assistant_finalization:{receipt['receipt_id']}", f"entry:{entry_id}"],
            }
            completion_request["request_hash"] = canonical_domain_hash("completion_request_hash", completion_request)
            completion = verify_completion(self.conn, body=completion_request, now=self.now, allow_default_agent=True)
            self.assertTrue(completion["qualified"], completion.get("failure_codes"))
            self.conn.commit()
            node = _ProjectionNode([
                self._projection_item(entry_id="unqualified", text="UNPUBLISHED CANDIDATE"),
                item,
            ])
            lookup = {"engine_state": "terminal", "terminal_outcome": "succeeded"}
            first = project_terminal_turn(turn_id=turn["turn_id"], lookup=lookup, node=node)
            repeated = project_terminal_turn(turn_id=turn["turn_id"], lookup=lookup, node=node)
            for projected in (first, repeated):
                self.assertEqual("success" if legitimate_refusal else "failed", projected["status"])
                self.assertEqual(expected_error, projected["safe_result"]["error_code"])
                self.assertEqual(receipt["final_text"], projected["final_text"])
                if expected_error:
                    self.assertEqual("incomplete", projected["safe_result"]["answer_display"]["execution"])
            if publication_status == "selection_invalid":
                self.assertIn("原文选择结果未通过校验", first["final_text"])
            self.assertTrue(repeated["deduplicated"])
            stored = self.conn.execute(
                "SELECT state,error_code FROM chat_agent_turns WHERE turn_id=%s", (turn["turn_id"],),
            ).fetchone()
            self.assertEqual({"state": "terminal", "error_code": expected_error}, stored)
            self.assertEqual("terminal", self.conn.execute(
                "SELECT state FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'",
            ).fetchone()["state"])
            assistant_rows = self.conn.execute(
                """SELECT runtime_ref_id,content FROM chat_messages WHERE session_id='chat-1'
                     AND role='assistant' ORDER BY seq""",
            ).fetchall()
            self.assertNotIn("UNPUBLISHED CANDIDATE", [row["content"] for row in assistant_rows])
            final_rows = [row for row in assistant_rows if row["runtime_ref_id"] in {
                "run:runtime-run-1:terminal", "run:runtime-run-1:final",
            }]
            self.assertEqual(2, len(final_rows))
            self.assertEqual(expected_error, json.loads(final_rows[0]["content"])["error_code"])
            self.assertEqual(receipt["final_text"], final_rows[1]["content"])
            activity = project_pi_chat_activity(self.conn, run_id="runtime-run-1", now=self.now, is_admin=True)
            self.assertEqual("success" if legitimate_refusal else "failed", activity["run_status"])
            self.assertEqual("passed", activity["admin"]["verification"])

    def test_finalizer_is_unique_per_attempt_even_when_retry_changes_request_id(self) -> None:
        self._start_host()
        self._insert_model_audit()
        candidate = "safe candidate"
        request = {
            "schema_version": "agent-runtime.v1", "request_id": "finalize-unique-1", "request_hash": "",
            "attempt_id": "attempt-1", "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode()).hexdigest(),
            "tool_receipt_refs": [], "model_receipt_refs": ["audit-1"],
        }
        request["request_hash"] = canonical_domain_hash("assistant_finalization_request_hash", request)
        finalize_default_agent_assistant(
            self.conn, run_id="runtime-run-1", body=request, now=self.now, allow_default_agent=True,
        )
        conflict = dict(request)
        conflict["request_id"] = "finalize-unique-2"
        conflict["request_hash"] = canonical_domain_hash("assistant_finalization_request_hash", conflict)
        with self.assertRaisesRegex(AgentAssistantFinalizationError, "agent_finalization_request_conflict"):
            finalize_default_agent_assistant(
                self.conn, run_id="runtime-run-1", body=conflict, now=self.now,
                allow_default_agent=True,
            )
        count = self.conn.execute(
            "SELECT count(*) AS count FROM assistant_finalization_receipts WHERE run_id='runtime-run-1'"
        ).fetchone()
        self.assertEqual(count["count"], 1)

    def test_kb_v2_terminal_ignores_model_candidate_and_requires_durable_token(self) -> None:
        self._start_host()
        self._insert_model_audit()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789ad"
        token_id = "evtk_phase6_terminal"
        result = {
            "ok": True, "status": "success", "terminal": True, "control": "terminate",
            "terminal_reason": "default_agent_kb_v2",
            "contract_version": "default_agent_kb_decision_v2", "decision_status": "ok",
            "answerability": "direct", "output": "HOST KB OUTPUT", "error": "",
            "trace_step": {
                "step": "default_agent_kb_grounding_v2_finalize",
                "contract_version": "default_agent_kb_decision_v2", "decision_status": "ok",
                "answerability": "direct", "evidence_token_id": token_id,
            },
        }
        self._insert_tool_receipt(
            invocation_id=invocation_id, receipt_id="tool-receipt-kb-v2",
            tool_name="search_skill_kb", result=result, evidence_refs=[token_id],
            termination_eligible=True,
        )
        token = {"token_id": token_id, "quote_text": "safe fixture"}
        self.conn.execute(
            """INSERT INTO agent_host_evidence_tokens (
                 token_id,runtime_run_id,source_invocation_id,sequence,canonical_payload_json,
                 canonical_payload_hash,created_at
               ) VALUES (%s,'runtime-run-1',%s,1,%s::jsonb,%s,%s)""",
            (token_id, invocation_id, json.dumps(token), canonical_sha256(token), self.now),
        )
        candidate = "MODEL CANDIDATE MUST NOT WIN"
        request = {
            "schema_version": "agent-runtime.v1", "request_id": "finalize-kb", "request_hash": "",
            "attempt_id": "attempt-1", "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode()).hexdigest(),
            "tool_receipt_refs": ["tool-receipt-kb-v2"], "model_receipt_refs": ["audit-1"],
        }
        request["request_hash"] = canonical_domain_hash("assistant_finalization_request_hash", request)
        receipt = finalize_default_agent_assistant(
            self.conn, run_id="runtime-run-1", body=request, now=self.now, allow_default_agent=True,
        )
        self.assertEqual(receipt["finalization_kind"], "default_agent_kb_v2")
        self.assertEqual(receipt["final_text"], "HOST KB OUTPUT")

    def test_kb_v2_direct_answer_without_durable_token_blocks_finalization(self) -> None:
        self._start_host()
        self._insert_model_audit()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789b1"
        result = {
            "ok": True, "status": "success", "terminal": True, "control": "terminate",
            "terminal_reason": "default_agent_kb_v2",
            "contract_version": "default_agent_kb_decision_v2", "decision_status": "ok",
            "answerability": "direct", "output": "unsupported answer", "error": "",
            "trace_step": {
                "step": "default_agent_kb_grounding_v2_finalize",
                "contract_version": "default_agent_kb_decision_v2", "decision_status": "ok",
                "answerability": "direct",
            },
        }
        self._insert_tool_receipt(
            invocation_id=invocation_id, receipt_id="tool-receipt-kb-empty",
            tool_name="search_skill_kb", result=result, termination_eligible=True,
        )
        candidate = "MODEL CANDIDATE"
        request = {
            "schema_version": "agent-runtime.v1", "request_id": "finalize-kb-empty", "request_hash": "",
            "attempt_id": "attempt-1", "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode()).hexdigest(),
            "tool_receipt_refs": ["tool-receipt-kb-empty"], "model_receipt_refs": ["audit-1"],
        }
        request["request_hash"] = canonical_domain_hash("assistant_finalization_request_hash", request)
        with self.assertRaisesRegex(AgentAssistantFinalizationError, "agent_finalizer_kb_v2_evidence_required"):
            finalize_default_agent_assistant(
                self.conn, run_id="runtime-run-1", body=request, now=self.now,
                allow_default_agent=True,
            )
        self.conn.commit()
        host = self.conn.execute(
            "SELECT state FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'"
        ).fetchone()
        self.assertEqual(host["state"], "lifecycle_blocked")

    def test_malformed_run_skill_contract_blocks_finalization(self) -> None:
        self._start_host()
        self._insert_model_audit()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789b2"
        self._insert_tool_receipt(
            invocation_id=invocation_id, receipt_id="tool-receipt-run-skill-malformed",
            tool_name="run_skill", result={"ok": True, "status": "success"},
        )
        candidate = "candidate"
        request = {
            "schema_version": "agent-runtime.v1", "request_id": "finalize-malformed", "request_hash": "",
            "attempt_id": "attempt-1", "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode()).hexdigest(),
            "tool_receipt_refs": ["tool-receipt-run-skill-malformed"],
            "model_receipt_refs": ["audit-1"],
        }
        request["request_hash"] = canonical_domain_hash("assistant_finalization_request_hash", request)
        with self.assertRaisesRegex(
            AgentAssistantFinalizationError, "agent_finalizer_grounded_facts_contract_invalid",
        ):
            finalize_default_agent_assistant(
                self.conn, run_id="runtime-run-1", body=request, now=self.now,
                allow_default_agent=True,
            )
        self.conn.commit()
        host = self.conn.execute(
            "SELECT state FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'"
        ).fetchone()
        self.assertEqual(host["state"], "lifecycle_blocked")

    def test_incomplete_run_skill_grounded_facts_block_finalization(self) -> None:
        self._start_host()
        self._insert_model_audit()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789ae"
        result = {
            "ok": True, "status": "success", "control": "continue", "child_run_id": "child-1",
            "grounded_fact_sets": [], "grounded_fact_sets_complete": False,
            "grounded_fact_sets_hash": canonical_sha256([]),
        }
        self._insert_tool_receipt(
            invocation_id=invocation_id, receipt_id="tool-receipt-run-skill",
            tool_name="run_skill", result=result,
        )
        candidate = "candidate"
        request = {
            "schema_version": "agent-runtime.v1", "request_id": "finalize-incomplete", "request_hash": "",
            "attempt_id": "attempt-1", "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode()).hexdigest(),
            "tool_receipt_refs": ["tool-receipt-run-skill"], "model_receipt_refs": ["audit-1"],
        }
        request["request_hash"] = canonical_domain_hash("assistant_finalization_request_hash", request)
        with self.assertRaisesRegex(AgentAssistantFinalizationError, "agent_finalizer_grounded_facts_incomplete"):
            finalize_default_agent_assistant(
                self.conn, run_id="runtime-run-1", body=request, now=self.now,
                allow_default_agent=True,
            )
        self.conn.commit()
        host = self.conn.execute(
            "SELECT state FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'"
        ).fetchone()
        self.assertEqual(host["state"], "lifecycle_blocked")

    def test_async_acceptance_replay_and_never_replay_unknown_effect_suspend(self) -> None:
        self._start_host()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789ab"
        body = {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "run_id": "runtime-run-1", "attempt_id": "attempt-1", "tool_batch_id": "batch-1",
            "tool_batch_size": 1, "tool_batch_index": 0, "tool_name": "execute_command",
            "args": {"command": "true"}, "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"], "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now + timedelta(minutes=1)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": "cancel-1", "replay_policy": "never",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        first = accept_async_tool(
            self.conn, body=body, grant_token=self.grant["grant_token"], now=self.now,
            derivation_key=self.key, allow_async=True,
        )
        replay = accept_async_tool(
            self.conn, body=body, grant_token=self.grant["grant_token"], now=self.now,
            derivation_key=self.key, allow_async=True,
        )
        self.assertEqual(first, replay)
        status_code, status = get_async_tool_status(self.conn, invocation_id=invocation_id)
        self.assertEqual((status_code, status["status"]), (202, "accepted"))
        self.conn.execute(
            """UPDATE domain_tool_jobs SET state='running',lease_expires_at=%s WHERE invocation_id=%s""",
            (self.now - timedelta(seconds=1), invocation_id),
        )
        self.assertEqual(reconcile_async_tool_jobs(self.conn, now=self.now), [])
        status_code, status = get_async_tool_status(self.conn, invocation_id=invocation_id)
        self.assertEqual((status_code, status["status"], status["error_code"]), (200, "suspended_manual", "agent_tool_unknown_effect"))

    def test_async_acceptance_uses_host_frozen_tool_specs(self) -> None:
        specs = [item for item in get_default_agent_tool_specs() if item["name"] != "execute_command"]
        self._start_host(tool_specs=specs)
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789b3"
        body = {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "run_id": "runtime-run-1", "attempt_id": "attempt-1", "tool_batch_id": "batch-frozen",
            "tool_batch_size": 1, "tool_batch_index": 0, "tool_name": "execute_command",
            "args": {"command": "true"}, "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"], "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now + timedelta(minutes=1)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": "cancel-frozen", "replay_policy": "never",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        with self.assertRaisesRegex(AgentAsyncToolError, "agent_async_tool_not_registered"):
            accept_async_tool(
                self.conn, body=body, grant_token=self.grant["grant_token"], now=self.now,
                derivation_key=self.key, allow_async=True,
            )

    def test_async_acceptance_clamps_small_clock_skew_and_rejects_excess(self) -> None:
        self._start_host()
        tool_spec = next(
            item
            for item in get_default_agent_tool_specs()
            if item["name"] == "search_skill_kb"
        )
        maximum_deadline = self.now + timedelta(milliseconds=int(tool_spec["timeout_ms"]))

        def body_for(invocation_id: str, deadline: datetime) -> dict:
            body = {
                "schema_version": "agent-runtime.v1",
                "invocation_id": invocation_id,
                "run_id": "runtime-run-1",
                "attempt_id": "attempt-1",
                "tool_batch_id": f"batch-{invocation_id}",
                "tool_batch_size": 1,
                "tool_batch_index": 0,
                "tool_name": "search_skill_kb",
                "args": {"query": "safe fixture"},
                "args_hash": "0" * 64,
                "grant_id": self.grant["grant_id"],
                "grant_token": self.grant["grant_token"],
                "deadline_at": deadline.isoformat(timespec="microseconds").replace("+00:00", "Z"),
                "cancellation_id": f"cancel-{invocation_id}",
                "replay_policy": "safe",
            }
            body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
            return body

        accepted = accept_async_tool(
            self.conn,
            body=body_for(
                "018f3d2e-8f00-7abc-8def-0123456789b6",
                maximum_deadline + timedelta(milliseconds=500),
            ),
            grant_token=self.grant["grant_token"],
            now=self.now,
            derivation_key=self.key,
            allow_async=True,
        )
        self.assertEqual(
            accepted["deadline_at"],
            maximum_deadline.isoformat(timespec="microseconds").replace("+00:00", "Z"),
        )

        with self.assertRaisesRegex(AgentAsyncToolError, "agent_tool_deadline_exceeds_spec"):
            accept_async_tool(
                self.conn,
                body=body_for(
                    "018f3d2e-8f00-7abc-8def-0123456789b7",
                    maximum_deadline + timedelta(seconds=2),
                ),
                grant_token=self.grant["grant_token"],
                now=self.now,
                derivation_key=self.key,
                allow_async=True,
            )

    def test_running_tool_cancel_does_not_fabricate_prestart_receipt_and_lease_covers_deadline(self) -> None:
        self._start_host()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789b4"
        deadline = self.now + timedelta(minutes=5)
        body = {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "run_id": "runtime-run-1", "attempt_id": "attempt-1", "tool_batch_id": "batch-cancel",
            "tool_batch_size": 1, "tool_batch_index": 0, "tool_name": "run_skill",
            "args": {"skill_id": "skill-child", "input_text": "safe fixture"}, "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"], "grant_token": self.grant["grant_token"],
            "deadline_at": deadline.isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": "cancel-running", "replay_policy": "never",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        accept_async_tool(
            self.conn, body=body, grant_token=self.grant["grant_token"], now=self.now,
            derivation_key=self.key, allow_async=True,
        )
        claimed = claim_agent_runtime_tool_job(
            self.conn, invocation_id=invocation_id, worker_id="worker-live", now=self.now,
        )
        self.assertIsNotNone(claimed)
        job = self.conn.execute(
            "SELECT lease_expires_at FROM domain_tool_jobs WHERE invocation_id=%s", (invocation_id,),
        ).fetchone()
        self.assertGreater(job["lease_expires_at"], deadline)
        self.conn.execute(
            """INSERT INTO skills (
                 skill_id,skill_name,skill_code,skill_category,applicable_review_type,
                 created_at,updated_at
               ) VALUES ('skill-child','Child','child','test','general',%s,%s)""",
            (self.now.isoformat(), self.now.isoformat()),
        )
        self.conn.execute(
            """INSERT INTO general_runs (
                 run_id,skill_id,user_id,input_text,options_json,status,created_at
               ) VALUES ('child-run-cancel','skill-child','user-1','safe fixture',%s,'running',%s)""",
            (
                json.dumps({
                    "parent_agent_run_id": "runtime-run-1",
                    "parent_agent_invocation_id": invocation_id,
                }),
                self.now.isoformat(),
            ),
        )
        self.conn.commit()
        cancel = request_async_tool_cancel(
            self.conn,
            invocation_id=invocation_id,
            now=self.now + timedelta(seconds=1),
        )
        self.assertEqual(cancel["child_run_ids"], ["child-run-cancel"])
        child = self.conn.execute(
            "SELECT status,cancel_requested_at FROM general_runs WHERE run_id='child-run-cancel'"
        ).fetchone()
        self.assertEqual(child["status"], "running")
        self.assertIsNotNone(child["cancel_requested_at"])
        duplicate = claim_agent_runtime_tool_job(
            self.conn, invocation_id=invocation_id, worker_id="worker-duplicate",
            now=self.now + timedelta(seconds=1),
        )
        self.assertIsNone(duplicate)
        row = self.conn.execute(
            """SELECT job.state,receipt.receipt_id FROM domain_tool_jobs job
               LEFT JOIN domain_tool_receipts receipt ON receipt.invocation_id=job.invocation_id
               WHERE job.invocation_id=%s""",
            (invocation_id,),
        ).fetchone()
        self.assertEqual(dict(row), {"state": "running", "receipt_id": None})

    def test_never_replay_dispatch_exception_suspends_without_false_receipt(self) -> None:
        self._start_host()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789b5"
        body = {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "run_id": "runtime-run-1", "attempt_id": "attempt-1", "tool_batch_id": "batch-exception",
            "tool_batch_size": 1, "tool_batch_index": 0, "tool_name": "execute_command",
            "args": {"command": "true"}, "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"], "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now + timedelta(seconds=30)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": "cancel-exception", "replay_policy": "never",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        accept_async_tool(
            self.conn, body=body, grant_token=self.grant["grant_token"], now=self.now,
            derivation_key=self.key, allow_async=True,
        )
        self.conn.commit()

        def unknown_effect(_invocation: dict) -> tuple[dict, object]:
            raise RuntimeError("effect boundary became unknown")

        result = execute_agent_runtime_tool_job_sync(
            invocation_id, worker_id="worker-exception", now=self.now,
            completion_clock=lambda: self.now + timedelta(seconds=1), dispatcher=unknown_effect,
        )
        self.assertEqual(
            result,
            {"invocation_id": invocation_id, "claimed": False, "result_discarded": True},
        )
        row = self.conn.execute(
            """SELECT job.state,job.error_code,receipt.receipt_id,host.state AS host_state
                 FROM domain_tool_jobs job
                 JOIN domain_tool_invocations invocation ON invocation.invocation_id=job.invocation_id
                 JOIN agent_host_runs host ON host.runtime_run_id=invocation.run_id
            LEFT JOIN domain_tool_receipts receipt ON receipt.invocation_id=job.invocation_id
                WHERE job.invocation_id=%s""",
            (invocation_id,),
        ).fetchone()
        self.assertEqual(dict(row), {
            "state": "suspended_manual", "error_code": "agent_tool_dispatch_unknown_effect",
            "receipt_id": None, "host_state": "lifecycle_blocked",
        })

    def test_async_read_tool_executes_once_and_returns_durable_receipt(self) -> None:
        self._start_host()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789af"
        body = {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "run_id": "runtime-run-1", "attempt_id": "attempt-1", "tool_batch_id": "batch-read",
            "tool_batch_size": 1, "tool_batch_index": 0, "tool_name": "search_skill_kb",
            "args": {"query": "safe fixture"}, "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"], "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now + timedelta(seconds=20)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": "cancel-read", "replay_policy": "safe",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        accept_async_tool(
            self.conn, body=body, grant_token=self.grant["grant_token"], now=self.now,
            derivation_key=self.key, allow_async=True,
        )
        self.conn.commit()
        receipt = execute_agent_runtime_tool_job_sync(
            invocation_id,
            worker_id="phase6-test-worker",
            now=self.now,
            completion_clock=lambda: self.now + timedelta(seconds=1),
            dispatcher=lambda _invocation: ({"ok": True, "results": [], "terminal": False}, None),
        )
        self.assertEqual(receipt["status"], "succeeded")
        self.assertEqual(receipt["invocation_id"], invocation_id)
        self.assertEqual(receipt["result"]["_host_execution"]["dispatch_elapsed_ms"], 1000)
        replay = execute_agent_runtime_tool_job_sync(
            invocation_id,
            worker_id="phase6-test-worker-replay",
            now=self.now,
            dispatcher=lambda _invocation: self.fail("durable receipt must prevent redispatch"),
        )
        self.assertEqual(replay, {"invocation_id": invocation_id, "claimed": False})

    def test_cancelled_child_dispatch_writes_cancelled_tool_receipt(self) -> None:
        self._start_host()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789b8"
        body = {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "run_id": "runtime-run-1", "attempt_id": "attempt-1", "tool_batch_id": "batch-child-cancel",
            "tool_batch_size": 1, "tool_batch_index": 0, "tool_name": "run_skill",
            "args": {"skill_id": "skill-child", "input_text": "safe fixture"}, "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"], "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now + timedelta(minutes=1)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": "cancel-child-dispatch", "replay_policy": "never",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        accept_async_tool(
            self.conn, body=body, grant_token=self.grant["grant_token"], now=self.now,
            derivation_key=self.key, allow_async=True,
        )
        self.conn.commit()

        receipt = execute_agent_runtime_tool_job_sync(
            invocation_id,
            worker_id="cancelled-child-worker",
            now=self.now,
            completion_clock=lambda: self.now + timedelta(seconds=1),
            dispatcher=lambda _invocation: ({
                "ok": False,
                "status": "cancelled",
                "error": "user_stop",
                "child_run_id": "child-run-cancelled",
            }, None),
        )

        self.assertEqual(receipt["status"], "cancelled")
        self.assertFalse(receipt["effect_committed"])
        self.assertFalse(receipt["termination_eligible"])
        self.assertEqual(receipt["error_code"], "agent_tool_cancelled")
        self.assertEqual(receipt["business_refs"], ["child-run-cancelled"])

    def test_composable_selection_qualifies_with_open_task_and_hydrates_once(self) -> None:
        self._assert_selection_control_qualifies(composable=True)

    def test_run_skill_selection_control_qualifies_with_open_task_and_hydrates_once(self) -> None:
        self._assert_selection_control_qualifies(composable=False)

    def _assert_selection_control_qualifies(self, *, composable: bool) -> None:
        self._start_host()
        if composable:
            from app.services.agent_controlled_excerpt_contract_service import DOCTOR_TEST_CONTRACT_VERSION
            # The original Phase 6 fixture predates durable causal entry order.
            self.conn.execute("ALTER TABLE agent_entries ADD COLUMN seq BIGSERIAL")
            self.conn.execute(
                """INSERT INTO agent_entries(session_id,id,entry_type,payload)
                   VALUES ('runtime-session-1','batch-selection-control','message','{}'::jsonb)"""
            )
            contract = {
                "contract_version": DOCTOR_TEST_CONTRACT_VERSION,
                "document_context": {}, "chat_session_id": "chat-1", "actor_user_id": "user-1",
            }
            frozen = dict(self.conn.execute(
                "SELECT frozen_target_json FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'"
            ).fetchone()["frozen_target_json"])
            frozen.update({
                "chat_session_id": "chat-1", "composable_qfo_contract": contract,
                "composable_qfo_contract_hash": canonical_sha256(contract),
            })
            self.conn.execute(
                "UPDATE agent_host_runs SET frozen_target_json=%s::jsonb,frozen_target_hash=%s WHERE runtime_run_id='runtime-run-1'",
                (json.dumps(frozen), canonical_sha256(frozen)),
            )
        self._insert_model_audit()
        delivered_state = _capability_state()
        delivered_state.update({
            "phase": "delivered",
            "current_round": 1,
            "delivered_round": 1,
            "delivered_candidates": {
                "skill-a": {
                    "skill_id": "skill-a",
                    "resolved_version_id": "version-a",
                    "action": "dedicated",
                    "validated_target": {"kind": "pinned_skill_chat"},
                },
                "skill-b": {
                    "skill_id": "skill-b",
                    "resolved_version_id": "version-b",
                    "action": "dedicated",
                    "validated_target": {"kind": "pinned_skill_chat"},
                },
            },
        })
        self.conn.execute(
            """UPDATE agent_host_runs SET capability_state_json=%s::jsonb,
                      capability_state_hash=%s,current_round=1
                 WHERE runtime_run_id='runtime-run-1'""",
            (json.dumps(delivered_state), canonical_sha256(delivered_state)),
        )
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789d0"
        body = {
            "schema_version": "agent-runtime.v1",
            "invocation_id": invocation_id,
            "run_id": "runtime-run-1",
            "attempt_id": "attempt-1",
            "tool_batch_id": "batch-selection-control",
            "tool_batch_size": 1,
            "tool_batch_index": 0,
            "tool_name": "run_skill",
            "args": {"skill_id": "skill-a", "input_text": "make a deck"},
            "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"],
            "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now + timedelta(minutes=5)).isoformat(
                timespec="microseconds"
            ).replace("+00:00", "Z"),
            "cancellation_id": "cancel-selection-control",
            "replay_policy": "never",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        accept_async_tool(
            self.conn,
            body=body,
            grant_token=self.grant["grant_token"],
            now=self.now,
            derivation_key=self.key,
            allow_async=True,
        )
        self.conn.commit()

        candidates = [
            self._selection_candidate("skill-a", "version-a"),
            self._selection_candidate("skill-b", "version-b"),
        ]

        def selection_dispatch(invocation: dict) -> tuple[dict, object]:
            capability = capability_state_from_json(dict(invocation["capability_state_json"]))
            capability.terminalize("host_pre_dispatch_selection_required")
            context = SimpleNamespace(
                capability_decision_state=capability,
                orchestration_state=orchestration_state_from_json(
                    dict(invocation["orchestration_state_json"])
                ),
                counters=runtime_counters_from_json(dict(invocation["runtime_counters_json"])),
                evidence_ledger=None,
                knowledge_receipt_registry=None,
                kb_search_audit=[],
            )
            return {
                "ok": True,
                "code": "host_capability_selection_required",
                "terminal": True,
                "terminal_reason": "host_pre_dispatch_selection_required",
                "selection": {"reason": "ambiguous", "candidates": candidates},
                "display_summary": "请选择一个能力继续",
            }, context

        receipt = execute_agent_runtime_tool_job_sync(
            invocation_id,
            worker_id="selection-control-worker",
            now=self.now,
            completion_clock=lambda: self.now + timedelta(seconds=1),
            dispatcher=selection_dispatch,
        )
        self.assertEqual(receipt["status"], "succeeded")
        self.assertTrue(receipt["effect_committed"])
        self.assertFalse(receipt["termination_eligible"])
        self.assertEqual(receipt["result"]["control"], "request_user_selection")
        self.assertNotIn("child_run_id", receipt["result"])
        self.assertEqual(receipt["business_refs"], [])
        self.assertEqual(receipt["artifact_refs"], [])

        candidate_text = "请选择一个能力继续。"
        finalization_request = {
            "schema_version": "agent-runtime.v1",
            "request_id": "finalize-selection-control",
            "request_hash": "",
            "attempt_id": "attempt-1",
            "candidate_text": candidate_text,
            "candidate_text_hash": hashlib.sha256(candidate_text.encode("utf-8")).hexdigest(),
            "tool_receipt_refs": [receipt["receipt_id"]],
            "model_receipt_refs": ["audit-1"],
        }
        finalization_request["request_hash"] = canonical_domain_hash(
            "assistant_finalization_request_hash", finalization_request
        )
        finalization = finalize_default_agent_assistant(
            self.conn,
            run_id="runtime-run-1",
            body=finalization_request,
            now=self.now + timedelta(seconds=2),
            allow_default_agent=True,
        )
        self.assertEqual(
            finalization["final_text"],
            "## 其他任务结果\n\n请选择一个能力继续。" if composable else candidate_text,
        )
        self.assertNotIn("artifact_metas", finalization["artifact_projection_json"])
        self.assertNotIn(
            "document_grounded_answer", finalization["artifact_projection_json"]
        )
        message = {
            "role": "assistant",
            "content": [{"type": "text", "text": finalization["final_text"]}],
            "stopReason": "stop",
        }
        self.conn.execute(
            sql.SQL(
                "INSERT INTO {}.agent_entries (session_id,id,entry_type,payload) "
                "VALUES (%s,%s,'message',%s::jsonb)"
            ).format(sql.Identifier(self.schema)),
            (
                "runtime-session-1",
                "entry-selection-control",
                json.dumps({"message": message}, ensure_ascii=False),
            ),
        )
        self.conn.execute(
            sql.SQL(
                "INSERT INTO {}.agent_registers (session_id,namespace,register_key,value) "
                "VALUES (%s,'fact.custom',%s,%s::jsonb)"
            ).format(sql.Identifier(self.schema)),
            (
                "runtime-session-1",
                "yxdp.tasks/runtime-run-1",
                json.dumps({"tasks": [{"id": "choose", "status": "pending"}]}),
            ),
        )
        completion = {
            "schema_version": "agent-runtime.v1",
            "verification_id": "verify-selection-control",
            "request_hash": "",
            "run_id": "runtime-run-1",
            "completion_kind": "default_agent_turn_v1",
            "tool_receipt_refs": [receipt["receipt_id"]],
            "model_receipt_refs": ["audit-1"],
            "business_refs": [
                f"assistant_finalization:{finalization['receipt_id']}",
                "entry:entry-selection-control",
            ],
        }
        completion["request_hash"] = canonical_domain_hash(
            "completion_request_hash", completion
        )
        completion_receipt = verify_completion(
            self.conn,
            body=completion,
            now=self.now + timedelta(seconds=3),
            allow_default_agent=True,
        )
        self.assertTrue(completion_receipt["qualified"], completion_receipt)
        self.assertNotIn("completion_default_tasks_open", completion_receipt["failure_codes"])

        host = self.conn.execute(
            """SELECT state,capability_state_json,orchestration_state_json
                 FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'"""
        ).fetchone()
        self.assertEqual(host["state"], "terminal")
        self.assertFalse(host["capability_state_json"]["capability_executed"])
        self.assertEqual(host["orchestration_state_json"]["child_runs_started"], 1)
        self.assertEqual(
            self.conn.execute(
                """SELECT count(*) AS count FROM general_runs
                     WHERE COALESCE(options_json,'{}')::jsonb->>'parent_agent_run_id'='runtime-run-1'
                       AND COALESCE(options_json,'{}')::jsonb->>'parent_agent_invocation_id'=%s""",
                (invocation_id,),
            ).fetchone()["count"],
            0,
        )

        progress = {
            "tool-call": {"runId": "runtime-run-1", "status": "success", "events": []}
        }
        _attach_capability_selection_events(self.conn, progress)
        _attach_capability_selection_events(self.conn, progress)
        events = progress["tool-call"]["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(
            events[0]["payload"]["selection"]["candidates"],
            candidates,
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS count FROM session_artifacts WHERE source_run_id='runtime-run-1'"
            ).fetchone()["count"],
            0,
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS count FROM chat_sessions WHERE session_type='pinned_skill'"
            ).fetchone()["count"],
            0,
        )

        next_turn = accept_turn(
            self.conn,
            chat_session_id="chat-1",
            runtime_session_id="runtime-session-1",
            client_message_id="selection-next-turn",
            content="Use Skill skill-a.",
            dispatch_context={"caller_role": "member", "runtime_file_ids": [], "kb_scope": {}},
            request_identity={
                "requested_skill_id": "skill-a",
                "requested_skill_version_id": "version-a",
            },
        )
        next_run_id = next_turn["runtime_run_id_planned"]
        self.assertNotEqual(next_run_id, "runtime-run-1")
        replay = accept_turn(
            self.conn,
            chat_session_id="chat-1",
            runtime_session_id="runtime-session-1",
            client_message_id="selection-next-turn",
            content="Use Skill skill-a.",
            dispatch_context={"caller_role": "member", "runtime_file_ids": [], "kb_scope": {}},
            request_identity={
                "requested_skill_id": "skill-a",
                "requested_skill_version_id": "version-a",
            },
        )
        self.assertTrue(replay["deduplicated"])
        next_prepare = {
            "run_id": next_run_id,
            "session_id": "runtime-session-1",
            "initial_messages": [{"role": "user", "content": "Use Skill skill-a.", "timestamp": 2}],
            "initial_grant_id": self.grant["grant_id"],
            "prepare_request_id": "prepare-selection-next-turn",
        }
        next_binding = create_run_binding(
            self.conn,
            body=next_prepare,
            initial_grant_id=self.grant["grant_id"],
            owner_id="next-run-owner",
            lease_expires_at=self.now + timedelta(seconds=30),
        )
        activate_run_binding(
            self.conn,
            binding=next_binding,
            lookup={
                "run_id": next_run_id,
                "session_id": "runtime-session-1",
                "prepare_request_id": "prepare-selection-next-turn",
                "prepare_request_hash": next_binding["prepare_request_hash"],
                "initial_grant_id": self.grant["grant_id"],
                "operation_id": "operation-selection-next-turn",
                "attempt_id": "attempt-selection-next-turn",
            },
            owner_id="next-run-owner",
            now=self.now,
        )
        create_host_run(
            self.conn,
            runtime_run_id=next_run_id,
            attempt_id="attempt-selection-next-turn",
            capability_state=_capability_state(),
            orchestration_state=_orchestration_state(),
            runtime_counters=_runtime_counters(),
            frozen_target={"chat_session_id": "chat-1"},
            now=self.now,
            allow_default_agent=True,
        )
        next_host = self.conn.execute(
            """SELECT orchestration_state_json FROM agent_host_runs
                 WHERE runtime_run_id=%s""",
            (next_run_id,),
        ).fetchone()
        self.assertEqual(next_host["orchestration_state_json"]["child_runs_started"], 0)

    def test_kb_search_ordinal_survives_tool_rebuild_and_is_attempt_scoped(self) -> None:
        self._start_host()

        def accept(invocation_id: str, batch: str) -> dict:
            body = {
                "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
                "run_id": "runtime-run-1", "attempt_id": "attempt-1", "tool_batch_id": batch,
                "tool_batch_size": 1, "tool_batch_index": 0, "tool_name": "search_skill_kb",
                "args": {"query": "safe fixture"}, "args_hash": "0" * 64,
                "grant_id": self.grant["grant_id"], "grant_token": self.grant["grant_token"],
                "deadline_at": (self.now + timedelta(seconds=20)).isoformat(
                    timespec="microseconds"
                ).replace("+00:00", "Z"),
                "cancellation_id": f"cancel:{invocation_id}", "replay_policy": "safe",
            }
            body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
            accept_async_tool(
                self.conn, body=body, grant_token=self.grant["grant_token"], now=self.now,
                derivation_key=self.key, allow_async=True,
            )
            return body

        first = accept("018f3d2e-8f00-7abc-8def-012345678901", "batch-search-1")
        second = accept("018f3d2e-8f00-7abc-8def-012345678902", "batch-search-2")
        self.conn.commit()

        self.assertEqual(_kb_search_invocation_ordinal(self.conn, first), 1)
        self.assertEqual(_kb_search_invocation_ordinal(self.conn, second), 2)
        replay = accept_async_tool(
            self.conn, body=second, grant_token=self.grant["grant_token"], now=self.now,
            derivation_key=self.key, allow_async=True,
        )
        self.assertEqual(replay["invocation_id"], second["invocation_id"])
        self.assertEqual(_kb_search_invocation_ordinal(self.conn, second), 2)

    def test_never_replay_job_expired_before_dispatch_gets_failed_receipt(self) -> None:
        self._start_host()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789c0"
        body = {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "run_id": "runtime-run-1", "attempt_id": "attempt-1", "tool_batch_id": "batch-expired-before-dispatch",
            "tool_batch_size": 1, "tool_batch_index": 0, "tool_name": "execute_command",
            "args": {"command": "true"}, "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"], "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now + timedelta(seconds=20)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": "cancel-expired-before-dispatch", "replay_policy": "never",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        accept_async_tool(
            self.conn, body=body, grant_token=self.grant["grant_token"], now=self.now,
            derivation_key=self.key, allow_async=True,
        )
        self.conn.commit()

        receipt = execute_agent_runtime_tool_job_sync(
            invocation_id, worker_id="expired-before-dispatch-worker",
            now=self.now + timedelta(seconds=21),
            dispatcher=lambda _invocation: self.fail("expired job must not dispatch"),
        )
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["error_code"], "agent_tool_deadline_expired")
        self.assertFalse(receipt["effect_committed"])
        row = self.conn.execute(
            """SELECT job.state,host.state AS host_state
                 FROM domain_tool_jobs job
                 JOIN domain_tool_invocations invocation ON invocation.invocation_id=job.invocation_id
                 JOIN agent_host_runs host ON host.runtime_run_id=invocation.run_id
                WHERE job.invocation_id=%s""",
            (invocation_id,),
        ).fetchone()
        self.assertEqual(dict(row), {"state": "terminal", "host_state": "active"})

    def test_safe_read_result_after_deadline_is_discarded_without_host_write(self) -> None:
        self._start_host()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789c1"
        body = {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "run_id": "runtime-run-1", "attempt_id": "attempt-1", "tool_batch_id": "batch-late-read",
            "tool_batch_size": 1, "tool_batch_index": 0, "tool_name": "search_skill_kb",
            "args": {"query": "safe fixture"}, "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"], "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now + timedelta(seconds=20)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": "cancel-late-read", "replay_policy": "safe",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        accept_async_tool(
            self.conn, body=body, grant_token=self.grant["grant_token"], now=self.now,
            derivation_key=self.key, allow_async=True,
        )
        self.conn.commit()

        receipt = execute_agent_runtime_tool_job_sync(
            invocation_id, worker_id="late-read-worker", now=self.now,
            completion_clock=lambda: self.now + timedelta(seconds=21),
            dispatcher=lambda _invocation: ({"ok": True, "results": [{"content": "discard me"}]}, object()),
        )

        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["error_code"], "agent_tool_deadline_expired_after_dispatch")
        self.assertFalse(receipt["effect_committed"])
        self.assertTrue(receipt["result"]["discarded_after_execution"])
        row = self.conn.execute(
            """SELECT job.state,host.state AS host_state,host.current_round,
                      (SELECT count(*) FROM agent_host_evidence_tokens WHERE runtime_run_id='runtime-run-1') AS evidence_count
                 FROM domain_tool_jobs job
                 JOIN domain_tool_invocations invocation ON invocation.invocation_id=job.invocation_id
                 JOIN agent_host_runs host ON host.runtime_run_id=invocation.run_id
                WHERE job.invocation_id=%s""",
            (invocation_id,),
        ).fetchone()
        self.assertEqual(dict(row), {
            "state": "terminal", "host_state": "active", "current_round": 1, "evidence_count": 0,
        })

    def test_expired_running_read_settles_before_worker_and_late_result_cannot_replace_receipt(self) -> None:
        """E-controlled PG: normal acceptance/claim; dispatcher blocked locally."""
        self._start_host()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789d1"
        body = {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "run_id": "runtime-run-1", "attempt_id": "attempt-1", "tool_batch_id": "batch-expiry",
            "tool_batch_size": 1, "tool_batch_index": 0, "tool_name": "search_skill_kb",
            "args": {"query": "constructed source"}, "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"], "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now+timedelta(seconds=20)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": "cancel-expiry", "replay_policy": "safe",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        accept_async_tool(self.conn, body=body, grant_token=self.grant["grant_token"],
                          now=self.now, derivation_key=self.key, allow_async=True)
        self.conn.commit()
        entered, release = Event(), Event()
        def dispatch(_):
            entered.set()
            if not release.wait(5): raise AssertionError("test dispatcher timed out")
            return {"ok": True, "results": [{"content": "late source must never be adopted"}]}, None
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(execute_agent_runtime_tool_job_sync, invocation_id,
                                 worker_id="expiry-worker", now=self.now,
                                 completion_clock=lambda: self.now+timedelta(seconds=22), dispatcher=dispatch)
            try:
                self.assertTrue(entered.wait(3))
                cancelled = request_async_tool_cancel(self.conn, invocation_id=invocation_id,
                                                     now=self.now+timedelta(seconds=21))
                self.conn.commit()
                self.assertEqual(cancelled["status"], "terminal")
                code, receipt = get_async_tool_status(self.conn, invocation_id=invocation_id)
                self.assertEqual(code, 200)
                self.assertEqual(receipt["status"], "failed")
                self.assertEqual(receipt["error_code"], "agent_tool_deadline_expired")
                self.assertFalse(receipt["effect_committed"])
                self.assertEqual(receipt["evidence_refs"], [])
            finally:
                release.set()
            late = future.result(timeout=3)
        self.assertEqual(late["receipt_id"], receipt["receipt_id"])
        self.assertNotIn("late source", json.dumps(late))
        self.assertEqual(get_async_tool_status(self.conn, invocation_id=invocation_id)[1]["receipt_id"], receipt["receipt_id"])

    def test_stale_safe_read_snapshot_cannot_roll_back_new_round(self) -> None:
        self._start_host()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789c2"
        body = {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "run_id": "runtime-run-1", "attempt_id": "attempt-1", "tool_batch_id": "batch-stale-read",
            "tool_batch_size": 1, "tool_batch_index": 0, "tool_name": "search_skill_kb",
            "args": {"query": "safe fixture"}, "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"], "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now + timedelta(seconds=20)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": "cancel-stale-read", "replay_policy": "safe",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        accept_async_tool(
            self.conn, body=body, grant_token=self.grant["grant_token"], now=self.now,
            derivation_key=self.key, allow_async=True,
        )
        self.conn.commit()

        def advance_round(_invocation: dict) -> tuple[dict, None]:
            with psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row) as concurrent_conn:
                start_host_round(
                    concurrent_conn, runtime_run_id="runtime-run-1", attempt_id="attempt-1", round_number=2,
                    request_hash=canonical_sha256({"round": 2}), now=self.now + timedelta(seconds=1),
                )
                concurrent_conn.commit()
            return {"ok": True, "results": []}, None

        receipt = execute_agent_runtime_tool_job_sync(
            invocation_id, worker_id="stale-read-worker", now=self.now,
            completion_clock=lambda: self.now + timedelta(seconds=2), dispatcher=advance_round,
        )
        self.assertEqual(receipt["error_code"], "agent_host_tool_snapshot_stale")
        current_round = self.conn.execute(
            "SELECT current_round FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'"
        ).fetchone()["current_round"]
        self.assertEqual(current_round, 2)

    def test_never_replay_result_after_deadline_blocks_without_receipt(self) -> None:
        self._start_host()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789c3"
        body = {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "run_id": "runtime-run-1", "attempt_id": "attempt-1", "tool_batch_id": "batch-late-write",
            "tool_batch_size": 1, "tool_batch_index": 0, "tool_name": "execute_command",
            "args": {"command": "true"}, "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"], "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now + timedelta(seconds=20)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": "cancel-late-write", "replay_policy": "never",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        accept_async_tool(
            self.conn, body=body, grant_token=self.grant["grant_token"], now=self.now,
            derivation_key=self.key, allow_async=True,
        )
        self.conn.commit()

        result = execute_agent_runtime_tool_job_sync(
            invocation_id, worker_id="late-write-worker", now=self.now,
            completion_clock=lambda: self.now + timedelta(seconds=21),
            dispatcher=lambda _invocation: ({"ok": True}, None),
        )
        self.assertTrue(result["result_discarded"])
        row = self.conn.execute(
            """SELECT job.state,job.error_code,host.state AS host_state,receipt.receipt_id
                 FROM domain_tool_jobs job
                 JOIN domain_tool_invocations invocation ON invocation.invocation_id=job.invocation_id
                 JOIN agent_host_runs host ON host.runtime_run_id=invocation.run_id
            LEFT JOIN domain_tool_receipts receipt ON receipt.invocation_id=job.invocation_id
                WHERE job.invocation_id=%s""",
            (invocation_id,),
        ).fetchone()
        self.assertEqual(dict(row), {
            "state": "suspended_manual", "error_code": "agent_tool_late_unknown_effect",
            "host_state": "lifecycle_blocked", "receipt_id": None,
        })

    def test_run_skill_child_without_receipt_suspends_instead_of_restarting(self) -> None:
        self._start_host()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789b0"
        body = {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "run_id": "runtime-run-1", "attempt_id": "attempt-1", "tool_batch_id": "batch-child",
            "tool_batch_size": 1, "tool_batch_index": 0, "tool_name": "run_skill",
            "args": {"skill_id": "skill-child", "input_text": "safe fixture"}, "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"], "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now + timedelta(minutes=5)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": "cancel-child", "replay_policy": "never",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        accept_async_tool(
            self.conn, body=body, grant_token=self.grant["grant_token"], now=self.now,
            derivation_key=self.key, allow_async=True,
        )
        self.conn.execute(
            "UPDATE domain_tool_jobs SET state='running',started_at=%s,updated_at=%s WHERE invocation_id=%s",
            (self.now, self.now, invocation_id),
        )
        self.conn.execute(
            """INSERT INTO skills (
                 skill_id,skill_name,skill_code,skill_category,applicable_review_type,created_at,updated_at
               ) VALUES ('skill-child','Child','child','test','general',%s,%s)""",
            (self.now.isoformat(), self.now.isoformat()),
        )
        self.conn.execute(
            """INSERT INTO general_runs (
                 run_id,skill_id,user_id,input_text,options_json,status,created_at
               ) VALUES ('child-run-1','skill-child','user-1','safe fixture',%s,'success',%s)""",
            (
                json.dumps({
                    "parent_agent_run_id": "runtime-run-1",
                    "parent_agent_invocation_id": invocation_id,
                }),
                self.now.isoformat(),
            ),
        )
        claimed = claim_agent_runtime_tool_job(
            self.conn, invocation_id=invocation_id, worker_id="restart-worker", now=self.now,
        )
        self.assertIsNone(claimed)
        job = self.conn.execute(
            "SELECT state,error_code FROM domain_tool_jobs WHERE invocation_id=%s", (invocation_id,),
        ).fetchone()
        self.assertEqual(dict(job), {
            "state": "suspended_manual", "error_code": "agent_run_skill_child_without_receipt",
        })
        host = self.conn.execute(
            "SELECT state FROM agent_host_runs WHERE runtime_run_id='runtime-run-1'"
        ).fetchone()
        self.assertEqual(host["state"], "lifecycle_blocked")

    def test_reset_lifecycle_replays_durable_stages_and_retains_audit_facts(self) -> None:
        operation = create_lifecycle_operation(
            self.conn, chat_session_id="chat-1", request_id="reset-request-1", action="reset",
            subject_user_id="user-1", department_id="department-1", now=self.now,
        )
        self.conn.commit()
        node = _LifecycleNode(fail_after_delete_once=True)
        reconcile_lifecycle_operations(node)
        self.assertEqual(
            self.conn.execute(
                "SELECT state FROM agent_session_lifecycle_operations WHERE operation_id=%s",
                (operation["operation_id"],),
            ).fetchone()["state"],
            "deleting_runtime",
        )
        # Simulate a crash after the Node effect but before the Python state advance.
        reconcile_lifecycle_operations(node)
        self.assertEqual(
            self.conn.execute(
                "SELECT state FROM agent_session_lifecycle_operations WHERE operation_id=%s",
                (operation["operation_id"],),
            ).fetchone()["state"],
            "deleting_runtime",
        )
        reconcile_lifecycle_operations(node)
        self.assertEqual(
            self.conn.execute(
                "SELECT state FROM agent_session_lifecycle_operations WHERE operation_id=%s",
                (operation["operation_id"],),
            ).fetchone()["state"],
            "clearing_projection",
        )
        reconcile_lifecycle_operations(node)
        row = self.conn.execute(
            "SELECT state,error_code,incident_json FROM agent_session_lifecycle_operations WHERE operation_id=%s",
            (operation["operation_id"],),
        ).fetchone()
        session = self.conn.execute(
            "SELECT runtime_kind,runtime_lifecycle_state,message_count FROM chat_sessions WHERE session_id='chat-1'"
        ).fetchone()
        messages = self.conn.execute("SELECT count(*) AS count FROM chat_messages WHERE session_id='chat-1'").fetchone()
        binding = self.conn.execute("SELECT state FROM agent_session_bindings WHERE session_id='runtime-session-1'").fetchone()
        self.assertEqual(row["state"], "succeeded", dict(row))
        self.assertEqual(dict(session), {"runtime_kind": "pi_v1", "runtime_lifecycle_state": "open", "message_count": 0})
        self.assertEqual(messages["count"], 0)
        self.assertEqual(binding["state"], "revoked")
        self.assertEqual(node.deleted, [("runtime-session-1", operation["operation_id"], 3)])
        self.assertEqual(node.delete_attempts, [
            ("runtime-session-1", operation["operation_id"], 3),
            ("runtime-session-1", operation["operation_id"], 3),
        ])

    def test_delete_lifecycle_removes_chat_only_after_runtime_delete(self) -> None:
        operation = create_lifecycle_operation(
            self.conn, chat_session_id="chat-1", request_id="delete-request-1", action="delete",
            subject_user_id="user-1", department_id="department-1", now=self.now,
        )
        self.conn.commit()
        node = _LifecycleNode()
        for _ in range(3):
            reconcile_lifecycle_operations(node)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM chat_sessions WHERE session_id='chat-1'").fetchone())
        row = self.conn.execute(
            "SELECT state,chat_session_id FROM agent_session_lifecycle_operations WHERE operation_id=%s",
            (operation["operation_id"],),
        ).fetchone()
        self.assertEqual(dict(row), {"state": "succeeded", "chat_session_id": None})
        self.assertEqual(node.deleted, [("runtime-session-1", operation["operation_id"], 3)])

    def test_retry_after_revocation_preserves_runtime_identity(self) -> None:
        first = create_lifecycle_operation(
            self.conn, chat_session_id="chat-1", request_id="reset-request-failed", action="reset",
            subject_user_id="user-1", department_id="department-1", now=self.now,
        )
        self.conn.commit()
        reconcile_lifecycle_operations(_LifecycleNode())
        self.conn.execute(
            """UPDATE agent_session_lifecycle_operations SET state='lifecycle_failed',completed_at=%s
                WHERE operation_id=%s""",
            (self.now, first["operation_id"]),
        )
        self.conn.execute(
            "UPDATE chat_sessions SET runtime_lifecycle_state='lifecycle_failed' WHERE session_id='chat-1'"
        )
        retry = create_lifecycle_operation(
            self.conn, chat_session_id="chat-1", request_id="reset-request-retry", action="reset",
            subject_user_id="user-1", department_id="department-1", now=self.now,
        )
        self.conn.commit()
        self.assertEqual(retry["expected_runtime_session_id"], "runtime-session-1")

    def test_delete_after_successful_reset_does_not_reuse_revoked_runtime(self) -> None:
        reset = create_lifecycle_operation(
            self.conn, chat_session_id="chat-1", request_id="reset-before-delete", action="reset",
            subject_user_id="user-1", department_id="department-1", now=self.now,
        )
        self.conn.commit()
        node = _LifecycleNode()
        for _ in range(3):
            reconcile_lifecycle_operations(node)
        reset_row = self.conn.execute(
            "SELECT state FROM agent_session_lifecycle_operations WHERE operation_id=%s",
            (reset["operation_id"],),
        ).fetchone()
        self.assertEqual(reset_row["state"], "succeeded")

        delete = create_lifecycle_operation(
            self.conn, chat_session_id="chat-1", request_id="delete-after-reset", action="delete",
            subject_user_id="user-1", department_id="department-1", now=self.now,
        )
        self.conn.commit()
        self.assertIsNone(delete["expected_runtime_session_id"])
        for _ in range(3):
            reconcile_lifecycle_operations(node)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM chat_sessions WHERE session_id='chat-1'").fetchone())
        self.assertEqual(len(node.deleted), 1)

    def test_retry_treats_reachable_node_404_as_already_absent(self) -> None:
        first = create_lifecycle_operation(
            self.conn, chat_session_id="chat-1", request_id="reset-before-404", action="reset",
            subject_user_id="user-1", department_id="department-1", now=self.now,
        )
        self.conn.commit()
        reconcile_lifecycle_operations(_LifecycleNode())
        self.conn.execute(
            """UPDATE agent_session_lifecycle_operations SET state='lifecycle_failed',completed_at=%s
                WHERE operation_id=%s""",
            (self.now, first["operation_id"]),
        )
        self.conn.execute(
            "UPDATE chat_sessions SET runtime_lifecycle_state='lifecycle_failed' WHERE session_id='chat-1'"
        )
        retry = create_lifecycle_operation(
            self.conn, chat_session_id="chat-1", request_id="reset-after-404", action="reset",
            subject_user_id="user-1", department_id="department-1", now=self.now,
        )
        self.conn.commit()
        self.assertEqual(retry["expected_runtime_session_id"], "runtime-session-1")
        node = _AbsentLifecycleNode()
        for _ in range(3):
            reconcile_lifecycle_operations(node)
        row = self.conn.execute(
            "SELECT state FROM agent_session_lifecycle_operations WHERE operation_id=%s",
            (retry["operation_id"],),
        ).fetchone()
        self.assertEqual(row["state"], "succeeded")
        session = self.conn.execute(
            "SELECT runtime_lifecycle_state FROM chat_sessions WHERE session_id='chat-1'"
        ).fetchone()
        self.assertEqual(session["runtime_lifecycle_state"], "open")

    def test_missing_runtime_identity_with_durable_facts_fails_closed(self) -> None:
        operation = create_lifecycle_operation(
            self.conn, chat_session_id="chat-1", request_id="missing-runtime-id", action="delete",
            subject_user_id="user-1", department_id="department-1", now=self.now,
        )
        self.conn.execute(
            """UPDATE agent_session_lifecycle_operations
                  SET state='deleting_runtime',expected_runtime_session_id=NULL
                WHERE operation_id=%s""",
            (operation["operation_id"],),
        )
        self.conn.commit()
        node = _LifecycleNode()
        reconcile_lifecycle_operations(node)
        row = self.conn.execute(
            "SELECT state,error_code FROM agent_session_lifecycle_operations WHERE operation_id=%s",
            (operation["operation_id"],),
        ).fetchone()
        self.assertEqual(
            dict(row),
            {"state": "lifecycle_failed", "error_code": "agent_lifecycle_runtime_identity_missing"},
        )
        self.assertIsNotNone(self.conn.execute("SELECT 1 FROM chat_sessions WHERE session_id='chat-1'").fetchone())
        self.assertEqual(node.deleted, [])

    def test_lifecycle_unknown_effect_fails_closed_and_preserves_chat(self) -> None:
        self._start_host()
        invocation_id = "018f3d2e-8f00-7abc-8def-0123456789ac"
        body = {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "run_id": "runtime-run-1", "attempt_id": "attempt-1", "tool_batch_id": "batch-unknown",
            "tool_batch_size": 1, "tool_batch_index": 0, "tool_name": "execute_command",
            "args": {"command": "true"}, "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"], "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now + timedelta(minutes=1)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": "cancel-unknown", "replay_policy": "never",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        accept_async_tool(
            self.conn, body=body, grant_token=self.grant["grant_token"], now=self.now,
            derivation_key=self.key, allow_async=True,
        )
        self.conn.execute(
            """UPDATE domain_tool_jobs SET state='suspended_manual',error_code='agent_tool_unknown_effect',terminal_at=%s
                WHERE invocation_id=%s""",
            (self.now, invocation_id),
        )
        operation = create_lifecycle_operation(
            self.conn, chat_session_id="chat-1", request_id="unknown-effect-reset", action="reset",
            subject_user_id="user-1", department_id="department-1", now=self.now,
        )
        self.conn.commit()
        reconcile_lifecycle_operations(_LifecycleNode())
        row = self.conn.execute(
            "SELECT state,error_code FROM agent_session_lifecycle_operations WHERE operation_id=%s",
            (operation["operation_id"],),
        ).fetchone()
        self.assertEqual(dict(row), {"state": "lifecycle_failed", "error_code": "agent_lifecycle_unknown_effect"})
        self.assertIsNotNone(self.conn.execute("SELECT 1 FROM chat_sessions WHERE session_id='chat-1'").fetchone())

    def test_cursor_fence_refreshes_once_and_node_failures_are_bounded(self) -> None:
        operation = create_lifecycle_operation(
            self.conn, chat_session_id="chat-1", request_id="cursor-reset", action="reset",
            subject_user_id="user-1", department_id="department-1", now=self.now,
        )
        self.conn.commit()
        node = _CursorFenceNode(cursor_epochs=[3, 4])
        for _ in range(4):
            reconcile_lifecycle_operations(node)
        row = self.conn.execute(
            "SELECT state,error_code,incident_json FROM agent_session_lifecycle_operations WHERE operation_id=%s",
            (operation["operation_id"],),
        ).fetchone()
        self.assertEqual(row["state"], "succeeded", dict(row))
        self.assertEqual(node.delete_attempts[0][2], 3)
        self.assertEqual(node.delete_attempts[-1][2], 4)

        # A separate operation already at the retry ceiling must stop retrying.
        self.conn.execute(
            """INSERT INTO chat_sessions
                 (session_id,title,user_id,status,message_count,runtime_kind,runtime_lifecycle_state,
                  runtime_assigned_at,created_at,updated_at)
               VALUES ('chat-2','Chat 2','user-1','active',0,'pi_v1','resetting',%s,%s,%s)""",
            (self.now, self.now.isoformat(), self.now.isoformat()),
        )
        self.conn.execute(
            """INSERT INTO agent_session_lifecycle_operations (
                 operation_id,request_id,resource_session_id,chat_session_id,subject_user_id,
                 action,expected_runtime_session_id,state,attempt_count,incident_json,created_at,updated_at,retain_until
               ) VALUES ('lifecycle-retry-limit','retry-limit','chat-2','chat-2','user-1',
                         'reset','runtime-session-1','deleting_runtime',9,'{}'::jsonb,%s,%s,%s)""",
            (self.now, self.now, self.now + timedelta(days=30)),
        )
        self.conn.commit()
        reconcile_lifecycle_operations(_AlwaysFailNode())
        failed = self.conn.execute(
            "SELECT state,error_code,attempt_count FROM agent_session_lifecycle_operations WHERE operation_id='lifecycle-retry-limit'"
        ).fetchone()
        self.assertEqual(
            dict(failed),
            {"state": "lifecycle_failed", "error_code": "agent_lifecycle_node_retry_exhausted", "attempt_count": 10},
        )

    def test_purge_keeps_failed_tombstones(self) -> None:
        succeeded = create_lifecycle_operation(
            self.conn, chat_session_id="chat-1", request_id="purge-succeeded", action="reset",
            subject_user_id="user-1", department_id="department-1", now=self.now,
        )
        self.conn.commit()
        for _ in range(3):
            reconcile_lifecycle_operations(_LifecycleNode())
        self.conn.execute(
            "UPDATE agent_session_lifecycle_operations SET retain_until=%s WHERE operation_id=%s",
            (self.now - timedelta(days=1), succeeded["operation_id"]),
        )
        failed = create_lifecycle_operation(
            self.conn, chat_session_id="chat-1", request_id="purge-failed", action="reset",
            subject_user_id="user-1", department_id="department-1", now=self.now,
        )
        self.conn.execute(
            """UPDATE agent_session_lifecycle_operations
                  SET state='lifecycle_failed',completed_at=%s,retain_until=%s WHERE operation_id=%s""",
            (self.now, self.now - timedelta(days=1), failed["operation_id"]),
        )
        self.conn.commit()
        counts = purge_lifecycle_tombstones(now=self.now)
        self.assertEqual(counts["lifecycle_purged"], 1)
        remaining = self.conn.execute(
            "SELECT state FROM agent_session_lifecycle_operations WHERE operation_id=%s",
            (failed["operation_id"],),
        ).fetchone()
        self.assertEqual(remaining["state"], "lifecycle_failed")


if __name__ == "__main__":
    unittest.main()
