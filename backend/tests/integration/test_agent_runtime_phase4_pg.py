from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
import unittest
import uuid

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.services.agent_capability_grant_service import issue_grant
from app.services.agent_completion_service import AgentCompletionError, verify_completion
from app.services.agent_runtime_contracts import canonical_domain_hash
from app.services.agent_session_binding_service import (
    activate_run_binding,
    activate_session_binding,
    create_run_binding,
    create_session_binding,
)
from app.services.agent_tool_gateway_service import (
    AgentToolGatewayError,
    create_effect_probe,
    get_tool_receipt,
    invoke_tool,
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
class AgentRuntimePhase4PostgresTests(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = f"agent_phase4_{uuid.uuid4().hex[:12]}"
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.conn = self._connection()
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
              started_at TIMESTAMPTZ, failed_at TIMESTAMPTZ
            );
            CREATE TABLE domain_tool_invocations (
              invocation_id UUID PRIMARY KEY, run_id TEXT NOT NULL, attempt_id TEXT NOT NULL,
              tool_batch_id TEXT NOT NULL, tool_batch_size INTEGER NOT NULL, tool_batch_index INTEGER NOT NULL,
              tool_name TEXT NOT NULL, args_json JSONB NOT NULL, args_hash TEXT NOT NULL,
              grant_id TEXT NOT NULL, deadline_at TIMESTAMPTZ NOT NULL, cancellation_id TEXT NOT NULL,
              replay_policy TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            CREATE TABLE domain_tool_receipts (
              receipt_id TEXT PRIMARY KEY, invocation_id UUID NOT NULL UNIQUE,
              tool_name TEXT NOT NULL, args_hash TEXT NOT NULL, status TEXT NOT NULL,
              replay_policy TEXT NOT NULL, effect_committed BOOLEAN NOT NULL,
              termination_eligible BOOLEAN NOT NULL, result_json JSONB NOT NULL,
              error_code TEXT, error_message_safe TEXT, business_refs JSONB NOT NULL,
              evidence_refs JSONB NOT NULL, artifact_refs JSONB NOT NULL,
              created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            CREATE TABLE domain_outbox (
              outbox_id TEXT PRIMARY KEY, invocation_id UUID NOT NULL UNIQUE,
              event_type TEXT NOT NULL, aggregate_kind TEXT NOT NULL, aggregate_id TEXT NOT NULL,
              payload_json JSONB NOT NULL, state TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
              published_at TIMESTAMPTZ
            );
            CREATE TABLE agent_effect_probes (
              probe_id UUID PRIMARY KEY, owner_user_id TEXT NOT NULL, owner_department_id TEXT,
              effect_count INTEGER NOT NULL DEFAULT 0, source_invocation_id UUID UNIQUE,
              created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            CREATE TABLE completion_receipts (
              completion_receipt_id TEXT PRIMARY KEY, verification_id TEXT NOT NULL,
              request_hash TEXT NOT NULL, run_id TEXT NOT NULL, completion_kind TEXT NOT NULL,
              qualified BOOLEAN NOT NULL, tool_receipt_refs JSONB NOT NULL,
              model_receipt_refs JSONB NOT NULL, business_refs JSONB NOT NULL,
              validation_refs JSONB NOT NULL, failure_codes JSONB NOT NULL,
              created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
              UNIQUE(run_id, completion_kind, verification_id)
            );
            CREATE UNIQUE INDEX uq_completion_receipt_qualified
              ON completion_receipts(run_id, completion_kind) WHERE qualified = TRUE;
            """
        )
        self.conn.commit()
        self.now = datetime(2026, 8, 15, 2, 3, 4, 5000, tzinfo=timezone.utc)
        self.key = "phase4-derivation-key-at-least-32-bytes"
        self.probe_id = str(uuid.uuid4())
        self.invocation_id = "018f47a1-7b2c-7abc-8def-1234567890ab"
        create_effect_probe(
            self.conn,
            probe_id=self.probe_id,
            owner_user_id="user-1",
            owner_department_id="department-1",
            allow_test_only=True,
        )
        session = create_session_binding(
            self.conn,
            request_id="session-request-1",
            session_id="session-1",
            subject_user_id="user-1",
            department_id="department-1",
            resource_kind="effect_probe",
            resource_id=self.probe_id,
            runtime_profile="effect_probe_v1",
            owner_id="session-owner-1",
            lease_expires_at=self.now + timedelta(seconds=30),
            allow_effect_probe=True,
        )
        activate_session_binding(self.conn, session_id=session["session_id"], owner_id="session-owner-1", now=self.now)
        self.grant = issue_grant(
            self.conn,
            subject_user_id="user-1",
            department_id="department-1",
            allowed_tools=["effect_probe.increment"],
            resource_scope={"resource_kind": "effect_probe", "resource_ids": [self.probe_id]},
            max_effect="external_write",
            expires_at=self.now + timedelta(minutes=15),
            now=self.now,
            derivation_key=self.key,
        )
        prepare = {
            "run_id": "run-1",
            "session_id": "session-1",
            "initial_messages": [{"role": "user", "content": "increment the authorized probe", "timestamp": 1}],
            "initial_grant_id": self.grant["grant_id"],
            "prepare_request_id": "prepare-1",
        }
        binding = create_run_binding(
            self.conn,
            body=prepare,
            initial_grant_id=self.grant["grant_id"],
            owner_id="run-owner-1",
            lease_expires_at=self.now + timedelta(seconds=30),
        )
        activate_run_binding(
            self.conn,
            binding=binding,
            lookup={
                "run_id": "run-1",
                "session_id": "session-1",
                "prepare_request_id": "prepare-1",
                "prepare_request_hash": binding["prepare_request_hash"],
                "initial_grant_id": self.grant["grant_id"],
                "operation_id": "operation-1",
                "attempt_id": "attempt-1",
            },
            owner_id="run-owner-1",
            now=self.now,
        )
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(self.schema)))

    def _connection(self):
        return psycopg.connect(PG_DSN, row_factory=dict_row, options=f"-csearch_path={self.schema}")

    def _invocation(self, *, invocation_id: str | None = None, probe_id: str | None = None, batch_size: int = 1) -> dict:
        body = {
            "schema_version": "agent-runtime.v1",
            "invocation_id": invocation_id or self.invocation_id,
            "run_id": "run-1",
            "attempt_id": "attempt-1",
            "tool_batch_id": "assistant-entry-1",
            "tool_batch_size": batch_size,
            "tool_batch_index": 0,
            "tool_name": "effect_probe.increment",
            "args": {"probe_id": probe_id or self.probe_id},
            "args_hash": "0" * 64,
            "grant_id": self.grant["grant_id"],
            "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now + timedelta(minutes=5)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": f"cancel:{invocation_id or self.invocation_id}",
            "replay_policy": "safe",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        return body

    def _completion(self, receipt: dict, *, verification_id: str = "verify-1") -> dict:
        body = {
            "schema_version": "agent-runtime.v1",
            "verification_id": verification_id,
            "request_hash": "0" * 64,
            "run_id": "run-1",
            "completion_kind": "effect_probe_v1",
            "tool_receipt_refs": [receipt["receipt_id"]],
            "model_receipt_refs": [],
            "business_refs": receipt["business_refs"],
        }
        body["request_hash"] = canonical_domain_hash("completion_request_hash", body)
        return body

    def test_effect_receipt_outbox_and_completion_are_idempotent(self) -> None:
        body = self._invocation()
        first = invoke_tool(
            self.conn,
            body=body,
            grant_token=self.grant["grant_token"],
            now=self.now,
            allow_test_only=True,
            derivation_key=self.key,
        )
        self.conn.commit()
        replay = invoke_tool(
            self.conn,
            body=body,
            grant_token=self.grant["grant_token"],
            now=self.now + timedelta(seconds=1),
            allow_test_only=True,
            derivation_key=self.key,
        )
        completion = verify_completion(
            self.conn,
            body=self._completion(first),
            now=self.now + timedelta(seconds=2),
            allow_test_only=True,
        )
        completion_replay = verify_completion(
            self.conn,
            body=self._completion(first),
            now=self.now + timedelta(seconds=3),
            allow_test_only=True,
        )
        self.conn.commit()
        self.assertEqual(first, replay)
        self.assertEqual(completion, completion_replay)
        self.assertTrue(completion["qualified"])
        counts = self.conn.execute(
            """
            SELECT
              (SELECT effect_count FROM agent_effect_probes WHERE probe_id = %s) AS effects,
              (SELECT count(*) FROM domain_tool_invocations) AS invocations,
              (SELECT count(*) FROM domain_tool_receipts) AS receipts,
              (SELECT count(*) FROM domain_outbox) AS outbox,
              (SELECT count(*) FROM completion_receipts WHERE qualified = TRUE) AS completions
            """,
            (self.probe_id,),
        ).fetchone()
        self.assertEqual(counts, {"effects": 1, "invocations": 1, "receipts": 1, "outbox": 1, "completions": 1})
        lookup = get_tool_receipt(
            self.conn,
            invocation_id=self.invocation_id,
            run_id="run-1",
            attempt_id="attempt-1",
            allow_test_only=True,
        )
        self.assertEqual(lookup, first)

    def test_gate_batch_scope_and_conflict_fail_before_duplicate_effect(self) -> None:
        body = self._invocation(batch_size=2)
        rejected = invoke_tool(
            self.conn,
            body=body,
            grant_token=self.grant["grant_token"],
            now=self.now,
            allow_test_only=True,
            derivation_key=self.key,
        )
        self.conn.commit()
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(rejected["error_code"], "agent_effect_probe_write_tool_must_be_sole_call")
        self.assertEqual(self.conn.execute("SELECT effect_count FROM agent_effect_probes").fetchone()["effect_count"], 0)

        second_id = "018f47a1-7b2c-7abc-8def-1234567890ac"
        second = self._invocation(invocation_id=second_id, probe_id=str(uuid.uuid4()))
        scope_rejected = invoke_tool(
            self.conn,
            body=second,
            grant_token=self.grant["grant_token"],
            now=self.now,
            allow_test_only=True,
            derivation_key=self.key,
        )
        self.conn.commit()
        self.assertEqual(scope_rejected["error_code"], "agent_grant_resource_forbidden")
        with self.assertRaisesRegex(AgentToolGatewayError, "test_only_forbidden"):
            invoke_tool(
                self.conn,
                body=self._invocation(invocation_id="018f47a1-7b2c-7abc-8def-1234567890ad"),
                grant_token=self.grant["grant_token"],
                now=self.now,
                allow_test_only=False,
                derivation_key=self.key,
            )
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS count FROM domain_tool_invocations WHERE invocation_id = %s",
                ("018f47a1-7b2c-7abc-8def-1234567890ad",),
            ).fetchone()["count"],
            0,
        )

    def test_python_transaction_rolls_back_effect_receipt_and_outbox_together(self) -> None:
        self.conn.execute(
            """
            CREATE FUNCTION reject_phase4_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'phase4 injected outbox failure'; END $$;
            CREATE TRIGGER reject_phase4_outbox BEFORE INSERT ON domain_outbox
              FOR EACH ROW EXECUTE FUNCTION reject_phase4_outbox()
            """
        )
        self.conn.commit()
        with self.assertRaisesRegex(Exception, "phase4 injected outbox failure"):
            invoke_tool(
                self.conn,
                body=self._invocation(),
                grant_token=self.grant["grant_token"],
                now=self.now,
                allow_test_only=True,
                derivation_key=self.key,
            )
            self.conn.commit()
        self.conn.rollback()
        state = self.conn.execute(
            """
            SELECT
              (SELECT effect_count FROM agent_effect_probes) AS effects,
              (SELECT count(*) FROM domain_tool_invocations) AS invocations,
              (SELECT count(*) FROM domain_tool_receipts) AS receipts,
              (SELECT count(*) FROM domain_outbox) AS outbox
            """
        ).fetchone()
        self.assertEqual(state, {"effects": 0, "invocations": 0, "receipts": 0, "outbox": 0})

    def test_concurrent_invocation_and_completion_converge_to_one_fact(self) -> None:
        body = self._invocation()

        def invoke_once() -> dict:
            with self._connection() as conn:
                receipt = invoke_tool(
                    conn,
                    body=body,
                    grant_token=self.grant["grant_token"],
                    now=self.now,
                    allow_test_only=True,
                    derivation_key=self.key,
                )
                conn.commit()
                return receipt

        with ThreadPoolExecutor(max_workers=2) as executor:
            receipts = list(executor.map(lambda _index: invoke_once(), range(2)))
        self.assertEqual(receipts[0], receipts[1])

        def verify_once(index: int) -> dict:
            request = self._completion(receipts[0], verification_id=f"verify-concurrent-{index}")
            with self._connection() as conn:
                receipt = verify_completion(conn, body=request, now=self.now, allow_test_only=True)
                conn.commit()
                return receipt

        with ThreadPoolExecutor(max_workers=2) as executor:
            completions = list(executor.map(verify_once, range(2)))
        self.assertEqual(completions[0]["completion_receipt_id"], completions[1]["completion_receipt_id"])
        self.assertTrue(completions[0]["qualified"])
        state = self.conn.execute(
            """
            SELECT
              (SELECT effect_count FROM agent_effect_probes) AS effects,
              (SELECT count(*) FROM domain_tool_receipts) AS receipts,
              (SELECT count(*) FROM completion_receipts WHERE qualified = TRUE) AS completions
            """
        ).fetchone()
        self.assertEqual(state, {"effects": 1, "receipts": 1, "completions": 1})

    def test_completion_verification_id_conflict_is_fail_closed(self) -> None:
        receipt = invoke_tool(
            self.conn,
            body=self._invocation(),
            grant_token=self.grant["grant_token"],
            now=self.now,
            allow_test_only=True,
            derivation_key=self.key,
        )
        first = self._completion(receipt)
        verify_completion(self.conn, body=first, now=self.now, allow_test_only=True)
        self.conn.commit()
        conflict = dict(first)
        conflict["business_refs"] = [f"effect_probe:{uuid.uuid4()}"]
        conflict["request_hash"] = canonical_domain_hash("completion_request_hash", conflict)
        with self.assertRaisesRegex(AgentCompletionError, "verification_conflict"):
            verify_completion(self.conn, body=conflict, now=self.now, allow_test_only=True)

    def test_owner_department_and_revoked_grant_variants_have_zero_business_effect(self) -> None:
        self.conn.execute(
            "UPDATE agent_effect_probes SET owner_department_id = 'department-other' WHERE probe_id = %s",
            (self.probe_id,),
        )
        owner_rejected = invoke_tool(
            self.conn,
            body=self._invocation(),
            grant_token=self.grant["grant_token"],
            now=self.now,
            allow_test_only=True,
            derivation_key=self.key,
        )
        self.conn.commit()
        self.assertEqual(owner_rejected["error_code"], "agent_effect_probe_owner_mismatch")
        self.assertFalse(owner_rejected["effect_committed"])
        self.assertEqual(
            self.conn.execute("SELECT effect_count FROM agent_effect_probes").fetchone()["effect_count"],
            0,
        )

        self.conn.execute(
            "UPDATE agent_effect_probes SET owner_department_id = 'department-1' WHERE probe_id = %s",
            (self.probe_id,),
        )
        self.conn.execute(
            "UPDATE capability_grants SET revoked_at = %s WHERE grant_id = %s",
            (self.now, self.grant["grant_id"]),
        )
        revoked_rejected = invoke_tool(
            self.conn,
            body=self._invocation(invocation_id="018f47a1-7b2c-7abc-8def-1234567890ae"),
            grant_token=self.grant["grant_token"],
            now=self.now,
            allow_test_only=True,
            derivation_key=self.key,
        )
        self.conn.commit()
        self.assertEqual(revoked_rejected["error_code"], "agent_grant_invalid")
        self.assertFalse(revoked_rejected["effect_committed"])
        self.assertEqual(
            self.conn.execute("SELECT effect_count FROM agent_effect_probes").fetchone()["effect_count"],
            0,
        )

    def test_ineligible_or_sibling_batch_receipt_cannot_qualify_completion(self) -> None:
        rejected = invoke_tool(
            self.conn,
            body=self._invocation(batch_size=2),
            grant_token=self.grant["grant_token"],
            now=self.now,
            allow_test_only=True,
            derivation_key=self.key,
        )
        completion = verify_completion(
            self.conn,
            body=self._completion(rejected, verification_id="verify-rejected-batch"),
            now=self.now,
            allow_test_only=True,
        )
        self.conn.commit()
        self.assertFalse(completion["qualified"])
        self.assertIn("completion_tool_receipt_not_eligible", completion["failure_codes"])
        self.assertIn("completion_tool_batch_not_exclusive", completion["failure_codes"])
        self.assertEqual(
            self.conn.execute("SELECT effect_count FROM agent_effect_probes").fetchone()["effect_count"],
            0,
        )


if __name__ == "__main__":
    unittest.main()
