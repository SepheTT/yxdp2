from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import os
from threading import Lock
import time
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import patch

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.services.agent_capability_grant_service import (
    AgentGrantError,
    issue_grant,
    rotate_resume_grant,
    verify_model_grant,
)
from app.services.agent_runtime_contracts import resume_request_id
from app.services.agent_runtime_node_client import AgentRuntimeNodeError
from app.services.agent_prepare_envelope_service import store_prepare_envelope
from app.services.agent_model_gateway_service import ensure_route_binding, rebind_route
from app.services.agent_session_binding_service import (
    AgentBindingError,
    activate_run_binding,
    activate_session_binding,
    create_run_binding,
    create_session_binding,
    provision_run,
    provision_session,
    reconcile_once,
)

PG_DSN = os.getenv("PG_DSN", DEFAULT_TEST_PG_DSN)


def _available() -> bool:
    try:
        with psycopg.connect(PG_DSN, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


@unittest.skipUnless(_available(), "PostgreSQL is required")
class AgentRuntimePhase3PostgresTests(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = f"agent_phase3_{uuid.uuid4().hex[:12]}"
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.conn = psycopg.connect(
            PG_DSN,
            row_factory=dict_row,
            options=f"-csearch_path={self.schema}",
        )
        self.conn.execute(
            """
            CREATE TABLE agent_session_bindings (
              session_id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
              subject_user_id TEXT NOT NULL, department_id TEXT NOT NULL,
              resource_kind TEXT NOT NULL, resource_id TEXT NOT NULL, runtime_profile TEXT NOT NULL,
              state TEXT NOT NULL, provisioning_owner_id TEXT, provisioning_lease_expires_at TIMESTAMPTZ,
              absence_observed_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
              activated_at TIMESTAMPTZ, failed_at TIMESTAMPTZ, revoked_at TIMESTAMPTZ
            );
            CREATE TABLE capability_grants (
              grant_id TEXT PRIMARY KEY, parent_grant_id TEXT UNIQUE, resume_request_id TEXT UNIQUE,
              token_nonce TEXT NOT NULL, scope_hash TEXT NOT NULL, grant_token_hash TEXT NOT NULL UNIQUE,
              derivation_key_fingerprint TEXT NOT NULL, subject_user_id TEXT NOT NULL,
              department_id TEXT NOT NULL, allowed_tools JSONB NOT NULL, resource_scope JSONB NOT NULL,
              max_effect TEXT NOT NULL, issued_at TIMESTAMPTZ NOT NULL, expires_at TIMESTAMPTZ NOT NULL,
              revoked_at TIMESTAMPTZ, superseded_at TIMESTAMPTZ
            );
            CREATE TABLE agent_run_bindings (
              run_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, request_id TEXT NOT NULL UNIQUE,
              prepare_request_hash TEXT NOT NULL, initial_grant_id TEXT NOT NULL,
              operation_id TEXT, attempt_id TEXT, state TEXT NOT NULL,
              provisioning_owner_id TEXT, provisioning_lease_expires_at TIMESTAMPTZ,
              absence_observed_at TIMESTAMPTZ, prepare_attempt_count INTEGER NOT NULL DEFAULT 0,
              last_prepare_attempt_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
              activated_at TIMESTAMPTZ, start_owner_id TEXT, start_lease_expires_at TIMESTAMPTZ,
              started_at TIMESTAMPTZ, terminal_confirmed_at TIMESTAMPTZ, failed_at TIMESTAMPTZ
            );
            CREATE TABLE chat_agent_turns (runtime_run_id TEXT PRIMARY KEY, state TEXT NOT NULL);
            CREATE TABLE agent_run_prepare_envelopes (
              run_id TEXT PRIMARY KEY REFERENCES agent_run_bindings(run_id) ON DELETE CASCADE,
              request_id TEXT NOT NULL UNIQUE, prepare_request_hash TEXT NOT NULL,
              prepare_body_cipher TEXT NOT NULL, derivation_key_fingerprint TEXT NOT NULL,
              created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            CREATE TABLE agent_model_route_bindings (
              route_binding_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, task_name TEXT NOT NULL,
              binding_epoch INTEGER NOT NULL, state TEXT NOT NULL, provider_id TEXT NOT NULL,
              model_id TEXT NOT NULL, model_name TEXT NOT NULL, api_base_fingerprint TEXT NOT NULL,
              technical_config_fingerprint TEXT NOT NULL, route_fingerprint TEXT NOT NULL,
              qualification_config_version BIGINT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
              superseded_at TIMESTAMPTZ
            );
            CREATE UNIQUE INDEX uq_agent_model_route_active
              ON agent_model_route_bindings(session_id, task_name) WHERE state = 'active'
            """
        )
        self.conn.commit()
        self.now = datetime(2026, 8, 15, 1, 2, 3, 4000, tzinfo=timezone.utc)
        self.key = "phase3-derivation-key-at-least-32-bytes"

    def tearDown(self) -> None:
        self.conn.close()
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(self.schema)))

    def _session(self) -> dict:
        row = create_session_binding(
            self.conn,
            request_id="session-request-1",
            session_id="session-1",
            subject_user_id="user-1",
            department_id="department-1",
            resource_kind="authoring_draft",
            resource_id="draft-1",
            runtime_profile="authoring_revision_v1",
            owner_id="owner-1",
            lease_expires_at=self.now + timedelta(seconds=30),
            allow_authoring=True,
        )
        return activate_session_binding(self.conn, session_id=row["session_id"], owner_id="owner-1", now=self.now)

    def _prepare_body(self, grant_id: str) -> dict:
        return {
            "run_id": "run-1",
            "session_id": "session-1",
            "initial_messages": [{"role": "user", "content": "safe fixture", "timestamp": 1}],
            "initial_grant_id": grant_id,
            "prepare_request_id": "prepare-1",
        }

    def _get_conn(self):
        return psycopg.connect(PG_DSN, row_factory=dict_row, options=f"-csearch_path={self.schema}")

    def test_grant_token_is_transport_only_and_resume_rotation_is_idempotent(self) -> None:
        self._session()
        parent = issue_grant(
            self.conn,
            subject_user_id="user-1",
            department_id="department-1",
            allowed_tools=["authoring.draft.get", "authoring.draft.revise"],
            resource_scope={"resource_kind": "authoring_draft", "resource_ids": ["draft-1"]},
            max_effect="draft_write",
            expires_at=self.now + timedelta(minutes=15),
            now=self.now,
            derivation_key=self.key,
        )
        binding = create_run_binding(
            self.conn,
            body=self._prepare_body(parent["grant_id"]),
            initial_grant_id=parent["grant_id"],
            owner_id="run-owner-1",
            lease_expires_at=self.now + timedelta(seconds=30),
        )
        active = activate_run_binding(
            self.conn,
            binding=binding,
            lookup={
                "run_id": "run-1", "session_id": "session-1", "prepare_request_id": "prepare-1",
                "prepare_request_hash": binding["prepare_request_hash"], "initial_grant_id": parent["grant_id"],
                "operation_id": "operation-1", "attempt_id": "attempt-1",
            },
            owner_id="run-owner-1",
            now=self.now,
        )
        verify_model_grant(
            self.conn,
            run_id="run-1",
            session_id="session-1",
            attempt_id=active["attempt_id"],
            grant_id=parent["grant_id"],
            grant_token=parent["grant_token"],
            now=self.now,
            derivation_key=self.key,
        )
        persisted = self.conn.execute("SELECT * FROM capability_grants WHERE grant_id = %s", (parent["grant_id"],)).fetchone()
        self.assertNotIn(parent["grant_token"], str(persisted))

        request_id = resume_request_id("run-1", "attempt-1", parent["grant_id"])
        child = rotate_resume_grant(
            self.conn,
            run_id="run-1",
            attempt_id="attempt-1",
            parent_grant_id=parent["grant_id"],
            requested_resume_id=request_id,
            now=self.now + timedelta(seconds=1),
            derivation_key=self.key,
        )
        replay = rotate_resume_grant(
            self.conn,
            run_id="run-1",
            attempt_id="attempt-1",
            parent_grant_id=parent["grant_id"],
            requested_resume_id=request_id,
            now=self.now + timedelta(seconds=2),
            derivation_key=self.key,
        )
        self.assertEqual(replay["grant_id"], child["grant_id"])
        self.assertEqual(replay["grant_token"], child["grant_token"])
        self.assertEqual(child["expires_at"], parent["expires_at"])
        self.assertEqual(child["allowed_tools"], parent["allowed_tools"])
        parent_row = self.conn.execute(
            "SELECT superseded_at FROM capability_grants WHERE grant_id = %s", (parent["grant_id"],)
        ).fetchone()
        self.assertIsNotNone(parent_row["superseded_at"])
        with self.assertRaisesRegex(AgentGrantError, "agent_resume_request_id_mismatch"):
            rotate_resume_grant(
                self.conn,
                run_id="run-1",
                attempt_id="attempt-1",
                parent_grant_id=parent["grant_id"],
                requested_resume_id=str(uuid.uuid4()),
                now=self.now + timedelta(seconds=3),
                derivation_key=self.key,
            )
        self.conn.execute(
            "UPDATE capability_grants SET revoked_at = %s WHERE grant_id = %s",
            (self.now + timedelta(seconds=3), parent["grant_id"]),
        )
        with self.assertRaisesRegex(AgentGrantError, "agent_grant_invalid"):
            verify_model_grant(
                self.conn,
                run_id="run-1",
                session_id="session-1",
                attempt_id="attempt-1",
                grant_id=child["grant_id"],
                grant_token=child["grant_token"],
                now=self.now + timedelta(seconds=4),
                derivation_key=self.key,
            )
        self.conn.execute("UPDATE agent_session_bindings SET state = 'revoked' WHERE session_id = 'session-1'")
        with self.assertRaisesRegex(AgentGrantError, "agent_resume_authorization_denied"):
            rotate_resume_grant(
                self.conn,
                run_id="run-1",
                attempt_id="attempt-1",
                parent_grant_id=parent["grant_id"],
                requested_resume_id=request_id,
                now=self.now + timedelta(seconds=4),
                derivation_key=self.key,
            )

    def test_model_grant_must_belong_to_the_run_lineage_not_only_match_scope(self) -> None:
        self._session()
        grants = [
            issue_grant(
                self.conn,
                subject_user_id="user-1",
                department_id="department-1",
                allowed_tools=["authoring.draft.get"],
                resource_scope={"resource_kind": "authoring_draft", "resource_ids": ["draft-1"]},
                max_effect="read",
                expires_at=self.now + timedelta(minutes=5),
                now=self.now,
                derivation_key=self.key,
            )
            for _index in range(2)
        ]
        for index, grant in enumerate(grants, start=1):
            body = {
                "run_id": f"run-lineage-{index}",
                "session_id": "session-1",
                "initial_messages": [{"role": "user", "content": "safe fixture", "timestamp": index}],
                "initial_grant_id": grant["grant_id"],
                "prepare_request_id": f"prepare-lineage-{index}",
            }
            binding = create_run_binding(
                self.conn,
                body=body,
                initial_grant_id=grant["grant_id"],
                owner_id=f"owner-lineage-{index}",
                lease_expires_at=self.now + timedelta(seconds=30),
            )
            activate_run_binding(
                self.conn,
                binding=binding,
                lookup={
                    **{key: body[key] for key in ("run_id", "session_id", "prepare_request_id", "initial_grant_id")},
                    "prepare_request_hash": binding["prepare_request_hash"],
                    "operation_id": f"operation-lineage-{index}",
                    "attempt_id": f"attempt-lineage-{index}",
                },
                owner_id=f"owner-lineage-{index}",
                now=self.now,
            )
        with self.assertRaisesRegex(AgentGrantError, "agent_grant_invalid"):
            verify_model_grant(
                self.conn,
                run_id="run-lineage-2",
                session_id="session-1",
                attempt_id="attempt-lineage-2",
                grant_id=grants[0]["grant_id"],
                grant_token=grants[0]["grant_token"],
                now=self.now,
                derivation_key=self.key,
            )

    def test_concurrent_resume_rotation_returns_one_child_and_one_token(self) -> None:
        self._session()
        parent = issue_grant(
            self.conn,
            subject_user_id="user-1",
            department_id="department-1",
            allowed_tools=["authoring.draft.get"],
            resource_scope={"resource_kind": "authoring_draft", "resource_ids": ["draft-1"]},
            max_effect="read",
            expires_at=self.now + timedelta(minutes=5),
            now=self.now,
            derivation_key=self.key,
        )
        binding = create_run_binding(
            self.conn,
            body=self._prepare_body(parent["grant_id"]),
            initial_grant_id=parent["grant_id"],
            owner_id="owner-concurrent-resume",
            lease_expires_at=self.now + timedelta(seconds=30),
        )
        activate_run_binding(
            self.conn,
            binding=binding,
            lookup={
                "run_id": "run-1", "session_id": "session-1", "prepare_request_id": "prepare-1",
                "prepare_request_hash": binding["prepare_request_hash"], "initial_grant_id": parent["grant_id"],
                "operation_id": "operation-concurrent-resume", "attempt_id": "attempt-concurrent-resume",
            },
            owner_id="owner-concurrent-resume",
            now=self.now,
        )
        self.conn.commit()
        request_id = resume_request_id("run-1", "attempt-concurrent-resume", parent["grant_id"])

        def rotate() -> tuple[str, str]:
            with self._get_conn() as conn:
                child = rotate_resume_grant(
                    conn,
                    run_id="run-1",
                    attempt_id="attempt-concurrent-resume",
                    parent_grant_id=parent["grant_id"],
                    requested_resume_id=request_id,
                    now=self.now + timedelta(seconds=1),
                    derivation_key=self.key,
                )
                conn.commit()
                return str(child["grant_id"]), str(child["grant_token"])

        with ThreadPoolExecutor(max_workers=2) as executor:
            children = list(executor.map(lambda _index: rotate(), range(2)))
        self.assertEqual(children[0], children[1])
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS count FROM capability_grants WHERE parent_grant_id = %s",
                (parent["grant_id"],),
            ).fetchone()["count"],
            1,
        )

    def test_prepare_contract_and_node_identity_mismatch_fail_before_activation(self) -> None:
        self._session()
        grant = issue_grant(
            self.conn,
            subject_user_id="user-1",
            department_id="department-1",
            allowed_tools=["authoring.draft.get"],
            resource_scope={"resource_kind": "authoring_draft", "resource_ids": ["draft-1"]},
            max_effect="read",
            expires_at=self.now + timedelta(minutes=5),
            now=self.now,
            derivation_key=self.key,
        )
        invalid = self._prepare_body(grant["grant_id"])
        invalid["unknown"] = True
        with self.assertRaisesRegex(AgentBindingError, "agent_run_prepare_schema_invalid"):
            create_run_binding(
                self.conn,
                body=invalid,
                initial_grant_id=grant["grant_id"],
                owner_id="owner-run",
                lease_expires_at=self.now + timedelta(seconds=30),
            )
        binding = create_run_binding(
            self.conn,
            body=self._prepare_body(grant["grant_id"]),
            initial_grant_id=grant["grant_id"],
            owner_id="owner-run",
            lease_expires_at=self.now + timedelta(seconds=30),
        )
        with self.assertRaisesRegex(AgentBindingError, "agent_run_node_binding_mismatch"):
            activate_run_binding(
                self.conn,
                binding=binding,
                lookup={
                    "run_id": "run-other", "session_id": "session-1", "prepare_request_id": "prepare-1",
                    "prepare_request_hash": binding["prepare_request_hash"], "initial_grant_id": grant["grant_id"],
                    "operation_id": "operation-1", "attempt_id": "attempt-1",
                },
                owner_id="owner-run",
                now=self.now,
            )

    def test_provision_run_injects_python_owned_grant_and_is_idempotent(self) -> None:
        self._session()
        self.conn.commit()

        class _Node:
            prepare_calls = 0
            start_calls = 0

            def prepare_run(inner, *, session_id, body, grant_expires_at):
                inner.prepare_calls += 1
                self.assertEqual(session_id, "session-1")
                self.assertTrue(str(body["initial_grant_id"]).startswith("grant_"))
                self.assertTrue(str(grant_expires_at).endswith("Z"))
                from app.services.agent_runtime_contracts import canonical_domain_hash
                return {
                    "run_id": body["run_id"],
                    "session_id": body["session_id"],
                    "prepare_request_id": body["prepare_request_id"],
                    "prepare_request_hash": canonical_domain_hash("prepare_request_hash", body),
                    "initial_grant_id": body["initial_grant_id"],
                    "operation_id": "operation-1",
                    "attempt_id": "attempt-1",
                    "engine_state": "prepared",
                }

            def start_run(inner, **kwargs):
                inner.start_calls += 1
                self.assertNotIn(kwargs["grant_token"], str(self.conn.execute("SELECT * FROM capability_grants").fetchall()))
                return {"run_id": kwargs["run_id"], "engine_state": "running"}

            def lookup_run(inner, run_id):
                return {"run_id": run_id, "engine_state": "running"}

        node = _Node()
        request = {
            "run_id": "run-provisioned",
            "session_id": "session-1",
            "initial_messages": [{"role": "user", "content": "safe fixture", "timestamp": 1}],
            "prepare_request_id": "prepare-provisioned",
        }
        settings = SimpleNamespace(
            agent_runtime_provisioning_timeout_ms=30_000,
            agent_runtime_start_timeout_ms=30_000,
            agent_runtime_grant_derivation_key=self.key,
        )
        with patch("app.services.agent_session_binding_service.get_conn", self._get_conn), patch(
            "app.services.agent_session_binding_service.get_settings", return_value=settings
        ), patch(
            "app.services.agent_prepare_envelope_service.get_settings", return_value=settings
        ), patch("app.services.agent_capability_grant_service.get_settings", return_value=settings):
            first = provision_run(
                body=request,
                allowed_tools=["authoring.draft.get"],
                max_effect="read",
                grant_expires_at=self.now + timedelta(minutes=5),
                node=node,
                now=self.now,
            )
            replay = provision_run(
                body=request,
                allowed_tools=["authoring.draft.get"],
                max_effect="read",
                # Expiry is not part of the prepare request identity. A retry
                # reuses the already-issued Grant instead of moving its TTL.
                grant_expires_at=self.now + timedelta(minutes=15),
                node=node,
                now=self.now + timedelta(seconds=1),
            )
        self.assertEqual(first["binding"]["run_id"], "run-provisioned")
        self.assertEqual(replay["binding"]["run_id"], "run-provisioned")
        self.assertEqual(node.prepare_calls, 1)
        self.assertEqual(node.start_calls, 1)
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS count FROM agent_run_bindings").fetchone()["count"],
            1,
        )
        grant_row = self.conn.execute(
            "SELECT count(*) AS count, min(expires_at) AS expires_at FROM capability_grants"
        ).fetchone()
        self.assertEqual(grant_row["count"], 1)
        self.assertEqual(grant_row["expires_at"], self.now + timedelta(minutes=5))

    def test_concurrent_session_binding_is_one_stable_prefix(self) -> None:
        def create(index: int) -> tuple[str, str, str]:
            with self._get_conn() as conn:
                row = create_session_binding(
                    conn,
                    request_id="session-request-concurrent",
                    session_id="session-concurrent",
                    subject_user_id="user-1",
                    department_id="department-1",
                    resource_kind="authoring_draft",
                    resource_id="draft-1",
                    runtime_profile="authoring_revision_v1",
                    owner_id=f"owner-{index}",
                    lease_expires_at=self.now + timedelta(seconds=30),
                    allow_authoring=True,
                )
                conn.commit()
                return str(row["session_id"]), str(row["request_id"]), str(row["provisioning_owner_id"])

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(create, range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS count FROM agent_session_bindings").fetchone()["count"],
            1,
        )

    def test_concurrent_session_provisioning_dispatches_once_and_returns_active(self) -> None:
        lock = Lock()

        class _ConcurrentSessionNode:
            create_calls = 0
            created = False

            def create_session(inner, *, session_id):
                with lock:
                    inner.create_calls += 1
                time.sleep(0.05)
                with lock:
                    inner.created = True
                return {"session_id": session_id, "engine_state": "ready"}

            def lookup_session(inner, session_id):
                with lock:
                    if not inner.created:
                        raise AgentRuntimeNodeError(
                            "agent_runtime_node_not_found",
                            status_code=404,
                            reachable=True,
                        )
                return {"session_id": session_id, "engine_state": "ready"}

        node = _ConcurrentSessionNode()
        settings = SimpleNamespace(agent_runtime_provisioning_timeout_ms=5_000)

        def provision() -> dict:
            return provision_session(
                request_id="session-request-provision-concurrent",
                session_id="session-provision-concurrent",
                subject_user_id="user-1",
                department_id="department-1",
                resource_kind="authoring_draft",
                resource_id="draft-1",
                runtime_profile="authoring_revision_v1",
                node=node,
                now=self.now,
                allow_authoring=True,
            )

        with patch("app.services.agent_session_binding_service.get_conn", self._get_conn), patch(
            "app.services.agent_session_binding_service.get_settings", return_value=settings
        ), ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _index: provision(), range(2)))
        self.assertEqual(results[0]["session_id"], results[1]["session_id"])
        self.assertEqual(results[0]["state"], "active")
        self.assertEqual(results[1]["state"], "active")
        self.assertEqual(node.create_calls, 1)
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS count FROM agent_session_bindings").fetchone()["count"],
            1,
        )

    def test_concurrent_run_provisioning_creates_one_grant_operation_and_attempt(self) -> None:
        self._session()
        self.conn.commit()
        lock = Lock()

        class _ConcurrentNode:
            prepare_calls = 0
            start_calls = 0
            lookup: dict | None = None
            started = False

            def prepare_run(inner, *, session_id, body, grant_expires_at):
                with lock:
                    inner.prepare_calls += 1
                time.sleep(0.05)
                from app.services.agent_runtime_contracts import canonical_domain_hash
                lookup = {
                    "run_id": body["run_id"],
                    "session_id": session_id,
                    "prepare_request_id": body["prepare_request_id"],
                    "prepare_request_hash": canonical_domain_hash("prepare_request_hash", body),
                    "initial_grant_id": body["initial_grant_id"],
                    "operation_id": "operation-concurrent",
                    "attempt_id": "attempt-concurrent",
                    "engine_state": "prepared",
                }
                with lock:
                    inner.lookup = lookup
                return lookup

            def lookup_run(inner, _run_id):
                with lock:
                    if inner.lookup is None:
                        raise AgentRuntimeNodeError(
                            "agent_runtime_node_not_found",
                            status_code=404,
                            reachable=True,
                        )
                    return {
                        **inner.lookup,
                        "engine_state": "running" if inner.started else "prepared",
                    }

            def start_run(inner, **kwargs):
                with lock:
                    inner.start_calls += 1
                    inner.started = True
                return {"run_id": kwargs["run_id"], "engine_state": "running"}

        node = _ConcurrentNode()
        request = {
            "run_id": "run-concurrent",
            "session_id": "session-1",
            "initial_messages": [{"role": "user", "content": "safe fixture", "timestamp": 1}],
            "prepare_request_id": "prepare-concurrent",
        }
        settings = SimpleNamespace(
            agent_runtime_provisioning_timeout_ms=5_000,
            agent_runtime_start_timeout_ms=5_000,
            agent_runtime_grant_derivation_key=self.key,
        )

        def provision() -> dict:
            return provision_run(
                body=request,
                allowed_tools=["authoring.draft.get"],
                max_effect="read",
                grant_expires_at=self.now + timedelta(minutes=5),
                node=node,
                now=self.now,
            )

        with patch("app.services.agent_session_binding_service.get_conn", self._get_conn), patch(
            "app.services.agent_session_binding_service.get_settings", return_value=settings
        ), patch(
            "app.services.agent_prepare_envelope_service.get_settings", return_value=settings
        ), patch(
            "app.services.agent_capability_grant_service.get_settings", return_value=settings
        ), ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _index: provision(), range(2)))

        identities = {
            (
                result["binding"]["run_id"],
                result["binding"]["operation_id"],
                result["binding"]["attempt_id"],
                result["node"]["engine_state"],
            )
            for result in results
        }
        self.assertEqual(identities, {("run-concurrent", "operation-concurrent", "attempt-concurrent", "running")})
        self.assertEqual(node.prepare_calls, 1)
        self.assertEqual(node.start_calls, 1)
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS count FROM agent_run_bindings").fetchone()["count"],
            1,
        )
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS count FROM capability_grants").fetchone()["count"],
            1,
        )
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS count FROM agent_run_prepare_envelopes").fetchone()["count"],
            0,
        )

    def test_reconciler_uses_three_total_prepare_attempts_and_fresh_double_404(self) -> None:
        self._session()
        grant = issue_grant(
            self.conn,
            subject_user_id="user-1",
            department_id="department-1",
            allowed_tools=["authoring.draft.get"],
            resource_scope={"resource_kind": "authoring_draft", "resource_ids": ["draft-1"]},
            max_effect="read",
            expires_at=self.now + timedelta(minutes=10),
            now=self.now,
            derivation_key=self.key,
        )
        prepare_body = {
            "run_id": "run-reconcile",
            "session_id": "session-1",
            "initial_messages": [{"role": "user", "content": "safe fixture", "timestamp": 1}],
            "initial_grant_id": grant["grant_id"],
            "prepare_request_id": "prepare-reconcile",
        }
        binding = create_run_binding(
            self.conn,
            body=prepare_body,
            initial_grant_id=grant["grant_id"],
            owner_id="dead-owner",
            lease_expires_at=self.now - timedelta(seconds=60),
        )
        self.conn.execute(
            """
            UPDATE agent_run_bindings
            SET prepare_attempt_count = 1, last_prepare_attempt_at = %s, absence_observed_at = %s
            WHERE run_id = %s
            """,
            (self.now - timedelta(seconds=60), self.now - timedelta(seconds=60), binding["run_id"]),
        )
        self.conn.commit()

        class _NeverAcceptingNode:
            prepare_calls = 0

            def lookup_session(inner, _session_id):
                return {"session_id": "session-1"}

            def lookup_run(inner, _run_id):
                raise AgentRuntimeNodeError("agent_runtime_node_not_found", status_code=404, reachable=True)

            def prepare_run(inner, **_kwargs):
                inner.prepare_calls += 1
                raise AgentRuntimeNodeError("agent_runtime_node_unreachable")

        node = _NeverAcceptingNode()
        settings = SimpleNamespace(
            agent_runtime_provisioning_timeout_ms=30_000,
            agent_runtime_start_timeout_ms=30_000,
            agent_runtime_grant_derivation_key=self.key,
        )
        with patch("app.services.agent_session_binding_service.get_conn", self._get_conn), patch(
            "app.services.agent_session_binding_service.get_settings", return_value=settings
        ), patch("app.services.agent_capability_grant_service.get_settings", return_value=settings):
            for offset in (0, 31, 62, 93, 124):
                reconcile_once(
                    node=node,
                    prepare_body_loader=lambda _binding: prepare_body,
                    now=self.now + timedelta(seconds=offset),
                )
        row = self.conn.execute(
            "SELECT state, prepare_attempt_count FROM agent_run_bindings WHERE run_id = %s",
            (binding["run_id"],),
        ).fetchone()
        self.assertEqual(row, {"state": "failed", "prepare_attempt_count": 3})
        self.assertEqual(node.prepare_calls, 2)

    def test_production_reconciler_recovers_from_encrypted_prepare_envelope(self) -> None:
        self._session()
        grant = issue_grant(
            self.conn,
            subject_user_id="user-1",
            department_id="department-1",
            allowed_tools=["authoring.draft.get"],
            resource_scope={"resource_kind": "authoring_draft", "resource_ids": ["draft-1"]},
            max_effect="read",
            expires_at=self.now + timedelta(minutes=10),
            now=self.now,
            derivation_key=self.key,
        )
        prepare_body = {
            "run_id": "run-envelope-recovery",
            "session_id": "session-1",
            "initial_messages": [{"role": "user", "content": "sensitive recovery fixture", "timestamp": 1}],
            "initial_grant_id": grant["grant_id"],
            "prepare_request_id": "prepare-envelope-recovery",
        }
        settings = SimpleNamespace(
            agent_runtime_provisioning_timeout_ms=30_000,
            agent_runtime_start_timeout_ms=30_000,
            agent_runtime_grant_derivation_key=self.key,
        )
        with patch("app.services.agent_prepare_envelope_service.get_settings", return_value=settings):
            binding = create_run_binding(
                self.conn,
                body=prepare_body,
                initial_grant_id=grant["grant_id"],
                owner_id="dead-owner",
                lease_expires_at=self.now - timedelta(seconds=60),
            )
            store_prepare_envelope(
                self.conn,
                body=prepare_body,
                prepare_request_hash=binding["prepare_request_hash"],
            )
        self.conn.execute(
            """
            UPDATE agent_run_bindings
            SET prepare_attempt_count = 1, last_prepare_attempt_at = %s, absence_observed_at = %s
            WHERE run_id = %s
            """,
            (self.now - timedelta(seconds=60), self.now - timedelta(seconds=60), binding["run_id"]),
        )
        self.conn.commit()
        envelope_text = self.conn.execute(
            "SELECT prepare_body_cipher FROM agent_run_prepare_envelopes WHERE run_id = %s",
            (binding["run_id"],),
        ).fetchone()["prepare_body_cipher"]
        self.assertNotIn("sensitive recovery fixture", envelope_text)

        class _RecoveringNode:
            lookup = None
            started = False
            resume_calls = 0

            def lookup_run(inner, _run_id):
                if inner.lookup is None:
                    raise AgentRuntimeNodeError("agent_runtime_node_not_found", status_code=404, reachable=True)
                return {
                    **inner.lookup,
                    "engine_state": "running" if inner.started else "prepared",
                }

            def prepare_run(inner, *, session_id, body, grant_expires_at):
                from app.services.agent_runtime_contracts import canonical_domain_hash
                inner.lookup = {
                    "run_id": body["run_id"],
                    "session_id": session_id,
                    "prepare_request_id": body["prepare_request_id"],
                    "prepare_request_hash": canonical_domain_hash("prepare_request_hash", body),
                    "initial_grant_id": body["initial_grant_id"],
                    "operation_id": "operation-envelope-recovery",
                    "attempt_id": "attempt-envelope-recovery",
                    "engine_state": "prepared",
                }
                return inner.lookup

            def start_run(inner, **kwargs):
                inner.resume_calls += int(bool(kwargs.get("resume")))
                inner.started = True
                return {"run_id": kwargs["run_id"], "engine_state": "running"}

        node = _RecoveringNode()
        with patch("app.services.agent_session_binding_service.get_conn", self._get_conn), patch(
            "app.services.agent_session_binding_service.get_settings", return_value=settings
        ), patch(
            "app.services.agent_prepare_envelope_service.get_settings", return_value=settings
        ), patch(
            "app.services.agent_capability_grant_service.get_settings", return_value=settings
        ):
            counts = reconcile_once(node=node, now=self.now)
            replay = provision_run(
                body={
                    "run_id": prepare_body["run_id"],
                    "session_id": prepare_body["session_id"],
                    "initial_messages": prepare_body["initial_messages"],
                    "prepare_request_id": prepare_body["prepare_request_id"],
                },
                allowed_tools=["authoring.draft.get"],
                max_effect="read",
                grant_expires_at=self.now + timedelta(minutes=10),
                node=node,
                now=self.now + timedelta(seconds=1),
            )
        self.assertEqual(counts["runs_reprepared"], 1)
        self.assertEqual(counts["runs_started"], 1)
        self.assertEqual(node.resume_calls, 1)
        self.assertEqual(replay["binding"]["operation_id"], "operation-envelope-recovery")
        self.assertEqual(replay["binding"]["attempt_id"], "attempt-envelope-recovery")
        recovered = self.conn.execute(
            "SELECT state, operation_id, attempt_id, started_at FROM agent_run_bindings WHERE run_id = %s",
            (binding["run_id"],),
        ).fetchone()
        self.assertEqual(recovered["state"], "active")
        self.assertEqual(recovered["operation_id"], "operation-envelope-recovery")
        self.assertEqual(recovered["attempt_id"], "attempt-envelope-recovery")
        self.assertIsNotNone(recovered["started_at"])
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS count FROM agent_run_prepare_envelopes WHERE run_id = %s",
                (binding["run_id"],),
            ).fetchone()["count"],
            0,
        )

    def test_production_reconciler_owns_started_run_recovery_by_grant_state(self) -> None:
        self._session()

        def started_run(suffix: str, *, expires_at: datetime, controller_active: bool = False) -> dict:
            grant = issue_grant(
                self.conn,
                subject_user_id="user-1",
                department_id="department-1",
                allowed_tools=["authoring.draft.get"],
                resource_scope={"resource_kind": "authoring_draft", "resource_ids": ["draft-1"]},
                max_effect="read",
                expires_at=expires_at,
                now=self.now,
                derivation_key=self.key,
            )
            body = {
                "run_id": f"run-recovery-{suffix}",
                "session_id": "session-1",
                "initial_messages": [{"role": "user", "content": "safe recovery fixture", "timestamp": 1}],
                "initial_grant_id": grant["grant_id"],
                "prepare_request_id": f"prepare-recovery-{suffix}",
            }
            binding = create_run_binding(
                self.conn,
                body=body,
                initial_grant_id=grant["grant_id"],
                owner_id=f"owner-{suffix}",
                lease_expires_at=self.now + timedelta(seconds=30),
            )
            active = activate_run_binding(
                self.conn,
                binding=binding,
                lookup={
                    "run_id": body["run_id"],
                    "session_id": "session-1",
                    "prepare_request_id": body["prepare_request_id"],
                    "prepare_request_hash": binding["prepare_request_hash"],
                    "initial_grant_id": grant["grant_id"],
                    "operation_id": f"operation-{suffix}",
                    "attempt_id": f"attempt-{suffix}",
                },
                owner_id=f"owner-{suffix}",
                now=self.now,
            )
            self.conn.execute(
                "UPDATE agent_run_bindings SET started_at = %s WHERE run_id = %s",
                (self.now, active["run_id"]),
            )
            return {**active, "grant": grant, "controller_active": controller_active}

        active = started_run("active", expires_at=self.now + timedelta(minutes=10))
        expired = started_run("expired", expires_at=self.now + timedelta(seconds=1))
        revoked = started_run("revoked", expires_at=self.now + timedelta(minutes=10))
        healthy = started_run("healthy", expires_at=self.now + timedelta(minutes=10), controller_active=True)
        self.conn.execute(
            "UPDATE capability_grants SET revoked_at = %s WHERE grant_id = %s",
            (self.now + timedelta(seconds=1), revoked["grant"]["grant_id"]),
        )
        self.conn.commit()

        class _RecoveryNode:
            calls: list[dict] = []

            def lookup_run(inner, run_id):
                source = {
                    active["run_id"]: active,
                    expired["run_id"]: expired,
                    revoked["run_id"]: revoked,
                    healthy["run_id"]: healthy,
                }[run_id]
                return {
                    "run_id": run_id,
                    "engine_state": "running",
                    "controller_active": source["controller_active"],
                }

            def start_run(inner, **kwargs):
                inner.calls.append(kwargs)
                state = "waiting_authorization" if kwargs["reconciliation_mode"] == "authorization_denied" else "running"
                return {"run_id": kwargs["run_id"], "engine_state": state}

        node = _RecoveryNode()
        settings = SimpleNamespace(
            agent_runtime_provisioning_timeout_ms=30_000,
            agent_runtime_start_timeout_ms=30_000,
            agent_runtime_grant_derivation_key=self.key,
        )
        with patch("app.services.agent_session_binding_service.get_conn", self._get_conn), patch(
            "app.services.agent_session_binding_service.get_settings", return_value=settings
        ), patch("app.services.agent_capability_grant_service.get_settings", return_value=settings):
            counts = reconcile_once(node=node, now=self.now + timedelta(seconds=2))

        calls = {call["run_id"]: call for call in node.calls}
        self.assertEqual(set(calls), {active["run_id"], expired["run_id"], revoked["run_id"]})
        self.assertEqual(calls[active["run_id"]]["reconciliation_mode"], "authorized")
        self.assertTrue(calls[active["run_id"]]["grant_token"])
        self.assertEqual(calls[expired["run_id"]]["reconciliation_mode"], "receipt_only")
        self.assertEqual(calls[expired["run_id"]]["grant_token"], "")
        self.assertEqual(calls[revoked["run_id"]]["reconciliation_mode"], "authorization_denied")
        self.assertEqual(calls[revoked["run_id"]]["grant_token"], "")
        self.assertEqual(counts["runs_resumed"], 1)
        self.assertEqual(counts["runs_receipt_reconciled"], 1)
        self.assertEqual(counts["runs_waiting_authorization"], 1)
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS count FROM agent_run_bindings WHERE start_owner_id IS NOT NULL"
            ).fetchone()["count"],
            0,
        )

    def test_route_binding_ignores_global_version_churn_and_requires_explicit_rebind_for_drift(self) -> None:
        self._session()
        stable_identity = {
            "provider_id": "provider-1",
            "model_id": "model-1",
            "model_name": "model-name-1",
            "api_base_fingerprint": "a" * 64,
            "legacy_api_base_fingerprint": "legacy-1",
            "technical_config_fingerprint": "b" * 64,
            "route_fingerprint": "c" * 64,
        }
        with patch(
            "app.services.agent_model_gateway_service._resolve_current",
            return_value=(SimpleNamespace(config_version=1), stable_identity, True),
        ):
            first, _resolved = ensure_route_binding(self.conn, session_id="session-1")
            self.conn.commit()
        with patch(
            "app.services.agent_model_gateway_service._resolve_current",
            return_value=(SimpleNamespace(config_version=999), stable_identity, True),
        ):
            unchanged, _resolved = ensure_route_binding(self.conn, session_id="session-1")
            self.conn.commit()
        self.assertEqual(first["route_binding_id"], unchanged["route_binding_id"])
        self.assertEqual(unchanged["binding_epoch"], 1)

        drift_identity = {**stable_identity, "model_id": "model-2", "route_fingerprint": "d" * 64}
        descriptor = {
            "provider_id": "provider-1",
            "model_name": "model-name-2",
            "api_base_fingerprint": "a" * 64,
            "qualification_status": "qualified",
            "qualification_checked_at": "2026-08-15T01:02:03.004000Z",
            "expected_new_route_fingerprint": "d" * 64,
        }
        with patch(
            "app.services.agent_model_gateway_service._resolve_current",
            return_value=(SimpleNamespace(config_version=1000), drift_identity, True),
        ), patch("app.services.agent_model_gateway_service.route_change_descriptor", return_value=descriptor):
            active, observed = ensure_route_binding(self.conn, session_id="session-1")
            self.conn.commit()
        self.assertIsNone(active)
        self.assertEqual(observed, descriptor)

        with patch(
            "app.services.agent_model_gateway_service._resolve_current",
            return_value=(SimpleNamespace(config_version=1000), drift_identity, True),
        ):
            rebound = rebind_route(
                self.conn,
                session_id="session-1",
                expected_new_route_fingerprint="d" * 64,
            )
            self.conn.commit()
        self.assertEqual(rebound["binding_epoch"], 2)
        self.assertEqual(rebound["route_fingerprint"], "d" * 64)
        states = self.conn.execute(
            "SELECT binding_epoch, state FROM agent_model_route_bindings ORDER BY binding_epoch"
        ).fetchall()
        self.assertEqual(states, [{"binding_epoch": 1, "state": "superseded"}, {"binding_epoch": 2, "state": "active"}])

    def test_concurrent_first_route_binding_creates_one_epoch_one_row(self) -> None:
        self._session()
        self.conn.commit()
        identity = {
            "provider_id": "provider-1",
            "model_id": "model-1",
            "model_name": "model-name-1",
            "api_base_fingerprint": "a" * 64,
            "legacy_api_base_fingerprint": "legacy-1",
            "technical_config_fingerprint": "b" * 64,
            "route_fingerprint": "c" * 64,
        }

        def bind() -> str:
            with self._get_conn() as conn:
                row, _resolved = ensure_route_binding(conn, session_id="session-1")
                conn.commit()
                return str(row["route_binding_id"])

        with patch(
            "app.services.agent_model_gateway_service._resolve_current",
            return_value=(SimpleNamespace(config_version=1), identity, True),
        ), ThreadPoolExecutor(max_workers=2) as executor:
            ids = list(executor.map(lambda _index: bind(), range(2)))
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS count FROM agent_model_route_bindings").fetchone()["count"],
            1,
        )
