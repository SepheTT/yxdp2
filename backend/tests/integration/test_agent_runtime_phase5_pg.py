from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

from datetime import datetime, timedelta, timezone
import os
import unittest
import uuid
from unittest.mock import patch

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.services.agent_authoring_revision_service import create_authoring_draft
from app.services.agent_capability_grant_service import issue_grant
from app.services.agent_completion_service import verify_completion
from app.services.agent_runtime_contracts import canonical_domain_hash
from app.services.agent_session_binding_service import (
    AgentBindingError,
    activate_run_binding,
    activate_session_binding,
    create_run_binding,
    create_session_binding,
)
from app.services.agent_tool_gateway_service import get_tool_receipt, invoke_tool


PG_DSN = os.getenv("PG_DSN", DEFAULT_TEST_PG_DSN)


def _available() -> bool:
    try:
        with psycopg.connect(PG_DSN, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _candidate() -> dict:
    return {
        "object_type": "skill",
        "display_name": "用药审核",
        "description": "所有结论必须绑定证据",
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
            "prompt_template": "仅依据输入和证据进行用药审核。",
            "external_operations": [],
        },
        "environment_requirements": [],
    }


@unittest.skipUnless(_available(), "PostgreSQL is required")
class AgentRuntimePhase5PostgresTests(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = f"agent_phase5_{uuid.uuid4().hex[:12]}"
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.conn = psycopg.connect(
            PG_DSN,
            row_factory=dict_row,
            options=f"-csearch_path={self.schema}",
        )
        self.conn.execute(
            """
            -- Plan 3.2/4: authoring validation now resolves its live actor.
            CREATE TABLE users (
              user_id TEXT PRIMARY KEY, role TEXT NOT NULL,
              access_profile TEXT NOT NULL, is_active BOOLEAN NOT NULL
            );
            INSERT INTO users VALUES ('user-1', 'member', 'standard', TRUE);
            CREATE TABLE agent_session_bindings (
              session_id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
              subject_user_id TEXT NOT NULL, department_id TEXT NOT NULL,
              resource_kind TEXT NOT NULL, resource_id TEXT NOT NULL, runtime_profile TEXT NOT NULL,
              state TEXT NOT NULL, provisioning_owner_id TEXT, provisioning_lease_expires_at TIMESTAMPTZ,
              absence_observed_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
              activated_at TIMESTAMPTZ, failed_at TIMESTAMPTZ, revoked_at TIMESTAMPTZ
            );
            CREATE UNIQUE INDEX uq_agent_authoring_active_session_per_draft
              ON agent_session_bindings(resource_kind, resource_id, runtime_profile)
              WHERE resource_kind = 'authoring_draft'
                AND runtime_profile = 'authoring_revision_v1'
                AND state IN ('provisioning','active');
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
            CREATE TABLE authoring_drafts (
              draft_id UUID PRIMARY KEY, create_request_id UUID NOT NULL,
              object_type TEXT NOT NULL, owner_user_id TEXT NOT NULL, owner_department_id TEXT NOT NULL,
              state TEXT NOT NULL, current_revision INTEGER NOT NULL,
              applied_at TIMESTAMPTZ, published_at TIMESTAMPTZ,
              created_at TIMESTAMPTZ NOT NULL, updated_at TIMESTAMPTZ NOT NULL,
              UNIQUE(owner_user_id, create_request_id)
            );
            CREATE TABLE authoring_draft_revisions (
              draft_id UUID NOT NULL, revision INTEGER NOT NULL, snapshot_json JSONB NOT NULL,
              content_hash TEXT NOT NULL, editable_projection_hash TEXT NOT NULL,
              validation_status TEXT NOT NULL, validation_refs JSONB NOT NULL,
              source_kind TEXT NOT NULL, source_invocation_id UUID,
              created_by_user_id TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL,
              PRIMARY KEY(draft_id, revision), UNIQUE(draft_id, source_invocation_id)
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
        self.now = datetime(2026, 8, 15, 6, 0, 0, tzinfo=timezone.utc)
        self.key = "phase5-authoring-derivation-key-at-least-32-bytes"
        self.create_request_id = str(uuid.uuid4())
        self.draft = create_authoring_draft(
            self.conn,
            create_request_id=self.create_request_id,
            candidate_snapshot=_candidate(),
            owner_user_id="user-1",
            owner_department_id="department-1",
            now=self.now,
            allow_authoring=True,
        )
        session = create_session_binding(
            self.conn,
            request_id="session-request-1",
            session_id="session-1",
            subject_user_id="user-1",
            department_id="department-1",
            resource_kind="authoring_draft",
            resource_id=self.draft["draft_id"],
            runtime_profile="authoring_revision_v1",
            owner_id="session-owner-1",
            lease_expires_at=self.now + timedelta(seconds=30),
            allow_authoring=True,
        )
        activate_session_binding(self.conn, session_id="session-1", owner_id="session-owner-1", now=self.now)
        self.grant = issue_grant(
            self.conn,
            subject_user_id="user-1",
            department_id="department-1",
            allowed_tools=["authoring.draft.get", "authoring.draft.revise"],
            resource_scope={"resource_kind": "authoring_draft", "resource_ids": [self.draft["draft_id"]]},
            max_effect="draft_write",
            expires_at=self.now + timedelta(minutes=15),
            now=self.now,
            derivation_key=self.key,
        )
        prepare = {
            "run_id": "run-1", "session_id": "session-1",
            "initial_messages": [{"role": "user", "content": "revise draft", "timestamp": 1}],
            "initial_grant_id": self.grant["grant_id"], "prepare_request_id": "prepare-1",
        }
        run = create_run_binding(
            self.conn, body=prepare, initial_grant_id=self.grant["grant_id"],
            owner_id="run-owner-1", lease_expires_at=self.now + timedelta(seconds=30),
        )
        activate_run_binding(
            self.conn,
            binding=run,
            lookup={
                "run_id": "run-1", "session_id": "session-1", "prepare_request_id": "prepare-1",
                "prepare_request_hash": run["prepare_request_hash"],
                "initial_grant_id": self.grant["grant_id"],
                "operation_id": "operation-1", "attempt_id": "attempt-1",
            },
            owner_id="run-owner-1", now=self.now,
        )
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(self.schema)))

    def _invocation(self, invocation_id: str, tool_name: str, args: dict, *, batch_size: int = 1) -> dict:
        body = {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "run_id": "run-1", "attempt_id": "attempt-1", "tool_batch_id": f"batch-{invocation_id}",
            "tool_batch_size": batch_size, "tool_batch_index": 0, "tool_name": tool_name,
            "args": args, "args_hash": "0" * 64, "grant_id": self.grant["grant_id"],
            "grant_token": self.grant["grant_token"],
            "deadline_at": (self.now + timedelta(minutes=5)).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "cancellation_id": f"cancel:{invocation_id}", "replay_policy": "safe",
        }
        body["args_hash"] = canonical_domain_hash("tool_args_hash", body)
        return body

    def _completion(self, receipt: dict) -> dict:
        body = {
            "schema_version": "agent-runtime.v1", "verification_id": f"verify:{receipt['invocation_id']}",
            "request_hash": "0" * 64, "run_id": "run-1",
            "completion_kind": "authoring_revision_v1",
            "tool_receipt_refs": [receipt["receipt_id"]], "model_receipt_refs": [],
            "business_refs": receipt["business_refs"],
        }
        body["request_hash"] = canonical_domain_hash("completion_request_hash", body)
        return body

    def test_get_revise_receipt_outbox_completion_and_replay_are_one_truth(self) -> None:
        get_body = self._invocation(
            "018f47a1-7b2c-7abc-8def-1234567890ab",
            "authoring.draft.get",
            {"draft_id": self.draft["draft_id"]},
        )
        get_receipt = invoke_tool(
            self.conn, body=get_body, grant_token=self.grant["grant_token"], now=self.now,
            allow_authoring=True, derivation_key=self.key,
        )
        self.assertEqual(get_receipt["status"], "succeeded")
        self.assertFalse(get_receipt["termination_eligible"])
        base = get_receipt["result"]
        revise_body = self._invocation(
            "018f47a1-7b2c-7abc-8def-1234567890ac",
            "authoring.draft.revise",
            {
                "draft_id": self.draft["draft_id"],
                "base_revision": {"revision": base["revision"], "content_hash": base["content_hash"]},
                "commands": [{
                    "name": "set_skill_identity",
                    "arguments": {
                        "display_name": "抗菌药物用药审核",
                        "description": "所有结论必须绑定证据并形成可审计修订",
                    },
                }],
            },
        )
        receipt = invoke_tool(
            self.conn, body=revise_body, grant_token=self.grant["grant_token"],
            now=self.now + timedelta(seconds=1), allow_authoring=True, derivation_key=self.key,
        )
        replay = invoke_tool(
            self.conn, body=revise_body, grant_token=self.grant["grant_token"],
            now=self.now + timedelta(seconds=2), allow_authoring=True, derivation_key=self.key,
        )
        completion = verify_completion(
            self.conn, body=self._completion(receipt), now=self.now + timedelta(seconds=3),
            allow_authoring=True,
        )
        second_body = self._invocation(
            "018f47a1-7b2c-7abc-8def-1234567890ae",
            "authoring.draft.revise",
            {
                "draft_id": self.draft["draft_id"],
                "base_revision": {
                    "revision": receipt["result"]["new_revision"],
                    "content_hash": receipt["result"]["content_hash"],
                },
                "commands": [{
                    "name": "set_skill_identity",
                    "arguments": {"display_name": "不应提交", "description": "同一 Run 的第二次修订"},
                }],
            },
        )
        second = invoke_tool(
            self.conn, body=second_body, grant_token=self.grant["grant_token"],
            now=self.now + timedelta(seconds=4), allow_authoring=True, derivation_key=self.key,
        )
        self.conn.commit()
        self.assertEqual(receipt, replay)
        self.assertTrue(receipt["effect_committed"])
        self.assertTrue(receipt["termination_eligible"])
        self.assertTrue(completion["qualified"], completion)
        self.assertEqual(second["status"], "rejected")
        self.assertEqual(second["error_code"], "authoring_run_revision_already_committed")
        self.assertEqual(receipt["result"]["new_revision"], 1)
        row = self.conn.execute(
            """
            SELECT draft.current_revision, draft.applied_at, draft.published_at,
                   revision.source_invocation_id, revision.snapshot_json,
                   (SELECT count(*) FROM authoring_draft_revisions) AS revisions,
                   (SELECT count(*) FROM domain_outbox) AS outbox,
                   (SELECT count(*) FROM completion_receipts WHERE qualified) AS completions
            FROM authoring_drafts draft
            JOIN authoring_draft_revisions revision
              ON revision.draft_id = draft.draft_id AND revision.revision = 1
            """
        ).fetchone()
        self.assertEqual(row["current_revision"], 1)
        self.assertIsNone(row["applied_at"])
        self.assertIsNone(row["published_at"])
        self.assertEqual(str(row["source_invocation_id"]), revise_body["invocation_id"])
        self.assertEqual(row["snapshot_json"]["display_name"], "抗菌药物用药审核")
        self.assertEqual(row["revisions"], 2)
        self.assertEqual(row["outbox"], 1)
        self.assertEqual(row["completions"], 1)
        lookup = get_tool_receipt(
            self.conn,
            invocation_id=revise_body["invocation_id"], run_id="run-1", attempt_id="attempt-1",
            allow_authoring=True,
        )
        self.assertEqual(lookup, receipt)

    def test_create_replay_is_stable_after_live_validator_drift_and_changed_hash_conflicts(self) -> None:
        with patch(
            "app.services.agent_authoring_revision_service.validate_authoring_snapshot",
            return_value=["needs_configuration"],
        ) as validator:
            replay = create_authoring_draft(
                self.conn,
                create_request_id=self.create_request_id,
                candidate_snapshot=_candidate(),
                owner_user_id="user-1",
                owner_department_id="department-1",
                now=self.now + timedelta(minutes=1),
                allow_authoring=True,
            )
        self.assertEqual(replay, self.draft)
        validator.assert_not_called()

        changed = _candidate()
        changed["description"] = "same request id with a different canonical hash"
        with self.assertRaisesRegex(Exception, "authoring_draft_create_conflict"):
            create_authoring_draft(
                self.conn,
                create_request_id=self.create_request_id,
                candidate_snapshot=changed,
                owner_user_id="user-1",
                owner_department_id="department-1",
                now=self.now + timedelta(minutes=1),
                allow_authoring=True,
            )

    def test_rejections_commit_receipt_without_revision_pointer_or_outbox(self) -> None:
        stale = self._invocation(
            "018f47a1-7b2c-7abc-8def-1234567890ad",
            "authoring.draft.revise",
            {
                "draft_id": self.draft["draft_id"],
                "base_revision": {"revision": 9, "content_hash": "a" * 64},
                "commands": [{
                    "name": "set_skill_identity",
                    "arguments": {"display_name": "x", "description": "y"},
                }],
            },
        )
        rejected = invoke_tool(
            self.conn, body=stale, grant_token=self.grant["grant_token"], now=self.now,
            allow_authoring=True, derivation_key=self.key,
        )
        self.conn.commit()
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(rejected["error_code"], "authoring_revision_conflict")
        counts = self.conn.execute(
            """
            SELECT (SELECT current_revision FROM authoring_drafts) AS current_revision,
                   (SELECT count(*) FROM authoring_draft_revisions) AS revisions,
                   (SELECT count(*) FROM domain_tool_invocations) AS invocations,
                   (SELECT count(*) FROM domain_tool_receipts) AS receipts,
                   (SELECT count(*) FROM domain_outbox) AS outbox
            """
        ).fetchone()
        self.assertEqual(counts, {
            "current_revision": 0, "revisions": 1, "invocations": 1, "receipts": 1, "outbox": 0,
        })

    def test_authoring_tool_rejects_a_resource_match_under_the_wrong_runtime_profile(self) -> None:
        self.conn.execute(
            "UPDATE agent_session_bindings SET runtime_profile = 'effect_probe_v1' WHERE session_id = 'session-1'"
        )
        body = self._invocation(
            "018f47a1-7b2c-7abc-8def-1234567890af",
            "authoring.draft.get",
            {"draft_id": self.draft["draft_id"]},
        )
        rejected = invoke_tool(
            self.conn,
            body=body,
            grant_token=self.grant["grant_token"],
            now=self.now,
            allow_authoring=True,
            derivation_key=self.key,
        )
        self.conn.commit()
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(rejected["error_code"], "agent_authoring_profile_mismatch")
        self.assertFalse(rejected["effect_committed"])

    def test_second_active_authoring_session_has_stable_conflict(self) -> None:
        with self.assertRaises(AgentBindingError) as caught:
            create_session_binding(
                self.conn,
                request_id="session-request-2", session_id="session-2",
                subject_user_id="user-1", department_id="department-1",
                resource_kind="authoring_draft", resource_id=self.draft["draft_id"],
                runtime_profile="authoring_revision_v1", owner_id="session-owner-2",
                lease_expires_at=self.now + timedelta(seconds=30), allow_authoring=True,
            )
        self.assertEqual(caught.exception.code, "agent_authoring_session_already_active")


if __name__ == "__main__":
    unittest.main()
