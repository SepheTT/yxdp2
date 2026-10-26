"""Opt-in PostgreSQL transaction tests. All tables are connection-local TEMP tables."""
import json
import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row

from app.core.config import get_settings
from app.services import chat_model_reference_service as service
from backend.tests.unit.test_chat_model_reference import missing, receipt


@unittest.skipUnless(os.environ.get("YXDP2_MODEL_REFERENCE_PG_TEST") == "1", "opt-in temp-table PostgreSQL tests")
class ReferencePostgresTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(get_settings().pg_dsn, row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.conn.execute("""CREATE TEMP TABLE chat_sessions (
            session_id text PRIMARY KEY, user_id text, runtime_kind text, session_type text,
            document_context_json text, message_count int DEFAULT 0, last_message_at text, updated_at text)""")
        self.conn.execute("""CREATE TEMP TABLE chat_messages (
            message_id text PRIMARY KEY, session_id text, seq int, role text, message_type text,
            content text, tool_call_id text, tool_name text, tool_args_json text, tool_result_json text,
            attachment_ids_json text, attachment_snapshot_json text, referenced_ids_json text,
            token_count int, duration_ms int, model_name text, client_message_id text,
            runtime_session_id text, runtime_ref_id text, runtime_cursor_epoch bigint,
            runtime_event_seq bigint, created_at text, artifact_json text,
            UNIQUE(session_id,client_message_id), UNIQUE(session_id,seq))""")
        self.conn.execute("""CREATE TEMP TABLE chat_agent_turns (
            turn_id text, chat_session_id text, runtime_run_id text, user_message_id text, state text, error_code text,
            dispatch_context_json jsonb DEFAULT '{}')""")
        self.conn.execute("CREATE TEMP TABLE agent_host_runs (runtime_run_id text, attempt_id text, state text)")
        self.conn.execute("""CREATE TEMP TABLE domain_tool_invocations (
            invocation_id text, run_id text, attempt_id text, tool_name text,
            created_at int, tool_batch_id text, tool_batch_index int)""")
        self.conn.execute("""CREATE TEMP TABLE domain_tool_receipts (
            invocation_id text, status text, effect_committed boolean, result_json jsonb)""")
        self.conn.execute("INSERT INTO chat_sessions(session_id,user_id,runtime_kind,session_type) VALUES ('s','u','pi_v1','chat')")
        self.conn.execute("""INSERT INTO chat_messages(message_id,session_id,seq,role,message_type,content,runtime_ref_id)
            VALUES ('prev','s',1,'user','text','原主题',NULL),('q','s',2,'user','text','其中的问题',NULL),
                   ('a','s',3,'assistant','text','资料不足','run:r:final')""")
        self.conn.execute("INSERT INTO chat_agent_turns(turn_id,chat_session_id,runtime_run_id,user_message_id,state,error_code) VALUES ('t','s','r','q','terminal',NULL)")
        self.conn.execute("INSERT INTO agent_host_runs VALUES ('r','attempt','terminal')")
        for i, row in enumerate([receipt("query"), missing()]):
            self.conn.execute("INSERT INTO domain_tool_invocations VALUES (%s,'r','attempt','document_source_quote',%s,'batch',%s)", (str(i), i, i))
            self.conn.execute("INSERT INTO domain_tool_receipts VALUES (%s,%s,%s,%s)", (str(i), row["status"], row["effect_committed"], json.dumps(row["result_json"])))
        self.conn.commit()

        @contextmanager
        def connection():
            try:
                yield self.conn
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise

        self.pool = patch.object(service, "get_conn", connection)
        self.pool.start()
        self.addCleanup(self.pool.stop)

    def action(self, **overrides):
        return service.create_model_reference(**{"session_id": "s", "source_message_id": "a", "user_id": "u", **overrides})

    def test_claim_commits_before_model_and_replay_never_generates_again(self):
        def generate(question, **kwargs):
            # A re-entrant replay sees the committed pending action, not a new call.
            self.assertEqual(self.action()["state"], "pending")
            self.assertEqual(question, "其中的问题")
            self.assertEqual(kwargs["previous_questions"], ["原主题"])
            self.assertTrue(kwargs["strict_route"])
            return {"answer_status": "model_general_answer", "answer_origin": "model_general_knowledge",
                    "evidence_tier": "none", "answer_text": "参考", "answer_markdown": "未经知识库文献验证\n参考",
                    "knowledge_citations": [], "raw_block_matches": [], "audit": {}}
        with patch.object(service, "build_document_model_general_answer", side_effect=generate) as model:
            first = self.action()
            self.assertEqual(first["state"], "complete")
            self.assertEqual(self.action(), first)
            model.assert_called_once()
        rows = self.conn.execute("SELECT * FROM chat_messages WHERE client_message_id IS NOT NULL").fetchall()
        self.assertEqual(len(rows), 1)
        artifact = json.loads(rows[0]["artifact_json"])
        self.assertEqual(artifact["document_grounded_answer"]["audit"]["source_assistant_message_id"], "a")
        self.assertIsNone(rows[0]["runtime_ref_id"])  # Not an evidence/runtime history entry.
        self.assertEqual(self.conn.execute("SELECT content FROM chat_messages WHERE message_id='a'").fetchone()["content"], "资料不足")

    def test_scope_validation_preserves_authenticated_admin_role(self):
        binding = {"source_document_id": "doc"}
        with patch("app.services.document_composable_chat_service.document_binding", return_value=binding), \
             patch("app.services.document_composable_chat_service.validate_document_scope") as validate, \
             patch.object(service, "build_document_model_general_answer", side_effect=TimeoutError):
            self.action(is_admin=True)
            validate.assert_called_once_with(self.conn, binding, user_id="u", is_admin=True)

    def test_native_continuation_reference_uses_original_execution_request(self):
        self.conn.execute("UPDATE chat_messages SET content='都不用，直接处理' WHERE message_id='q'")
        self.conn.execute("UPDATE chat_agent_turns SET dispatch_context_json=%s::jsonb",
            (json.dumps({"execution_request": "统计上传文件", "capability_native_opt_out": True}),))
        self.conn.commit()
        with patch.object(service, "build_document_model_general_answer", return_value={
            "answer_markdown": "原任务参考", "audit": {}}) as model:
            self.assertEqual(self.action()["state"], "complete")
        self.assertEqual(model.call_args.args[0], "统计上传文件")

    def test_failed_generation_is_durable_and_not_retried(self):
        with patch.object(service, "build_document_model_general_answer", side_effect=TimeoutError("private provider detail")) as model:
            self.assertEqual(self.action()["state"], "failed")
            self.assertEqual(self.action()["state"], "failed")
            model.assert_called_once()
        row = self.conn.execute("SELECT content,artifact_json FROM chat_messages WHERE client_message_id IS NOT NULL").fetchone()
        self.assertNotIn("private provider detail", str(row))

    def test_cross_user_forged_source_busy_and_failed_read_cannot_call_model(self):
        with patch.object(service, "build_document_model_general_answer") as model:
            for args in ({"user_id": "other"}, {"source_message_id": "q"}, {"source_message_id": "foreign"}):
                with self.assertRaises(service.ModelReferenceError):
                    self.action(**args)
            self.conn.execute("UPDATE domain_tool_receipts SET status='failed' WHERE invocation_id='0'")
            self.conn.commit()
            with self.assertRaises(service.ModelReferenceError):
                self.action()
            self.conn.execute("UPDATE domain_tool_receipts SET status='succeeded'")
            self.conn.execute("UPDATE chat_agent_turns SET state='running'")
            self.conn.commit()
            with self.assertRaises(service.ModelReferenceError):
                self.action()
            model.assert_not_called()
        self.assertEqual(self.conn.execute("SELECT count(*) AS n FROM chat_messages").fetchone()["n"], 3)


if __name__ == "__main__":
    unittest.main()
