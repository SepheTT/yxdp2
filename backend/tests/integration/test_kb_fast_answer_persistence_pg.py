from __future__ import annotations

from contextlib import contextmanager
import json
import sys
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.services.document_retrieval_gateway import RetrievedContextBundle
from app.services.kb_fast_answer_service import (
    CandidateSourceEligibility,
    _grounding_for_candidates,
    _persisted_fast_answer,
    find_persisted_fast_answer,
    prepare_fast_answer,
)
from app.services import kb_fast_answer_service as service


class FastAnswerPersistencePgTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = f"kb_fast_answer_{uuid.uuid4().hex[:12]}"
        cls.conn = psycopg.connect(get_settings().pg_dsn, row_factory=dict_row)
        cls.conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        cls.conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(cls.schema)))
        cls.conn.execute(
            """CREATE TABLE chat_sessions (
                 session_id TEXT PRIMARY KEY,
                 title TEXT NOT NULL,
                 user_id TEXT NOT NULL,
                 model_name TEXT,
                 status TEXT NOT NULL,
                 message_count INTEGER NOT NULL DEFAULT 0,
                 last_message_at TEXT,
                 created_at TEXT NOT NULL,
                 updated_at TEXT NOT NULL
               )"""
        )
        cls.conn.execute(
            """CREATE TABLE chat_messages (
                 message_id TEXT PRIMARY KEY,
                 session_id TEXT NOT NULL,
                 seq INTEGER NOT NULL,
                 role TEXT NOT NULL,
                 message_type TEXT NOT NULL DEFAULT 'text',
                 content TEXT NOT NULL,
                 tool_call_id TEXT,
                 tool_name TEXT,
                 tool_args_json TEXT,
                 tool_result_json TEXT,
                 attachment_ids_json TEXT,
                 attachment_snapshot_json TEXT,
                 referenced_ids_json TEXT,
                 token_count INTEGER,
                 duration_ms INTEGER,
                 model_name TEXT,
                 client_message_id TEXT,
                 runtime_session_id TEXT,
                 runtime_ref_id TEXT,
                 runtime_cursor_epoch BIGINT,
                 runtime_event_seq BIGINT,
                 created_at TEXT NOT NULL,
                 artifact_json TEXT,
                 UNIQUE(session_id, seq)
               )"""
        )
        cls.conn.commit()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.rollback()
        cls.conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(cls.schema)))
        cls.conn.commit()
        cls.conn.close()

    def setUp(self) -> None:
        self.session_id = str(uuid.uuid4())
        self.user_message_id = str(uuid.uuid4())
        now = "2026-08-30T00:00:00+00:00"
        self.conn.execute(
            "INSERT INTO chat_sessions(session_id,title,user_id,status,message_count,created_at,updated_at) VALUES(%s,'Fast','user-1','active',1,%s,%s)",
            (self.session_id, now, now),
        )
        self.conn.execute(
            "INSERT INTO chat_messages(message_id,session_id,seq,role,content,created_at) VALUES(%s,%s,1,'user','问题',%s)",
            (self.user_message_id, self.session_id, now),
        )
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.execute("DELETE FROM chat_messages WHERE session_id=%s", (self.session_id,))
        self.conn.execute("DELETE FROM chat_sessions WHERE session_id=%s", (self.session_id,))
        self.conn.commit()

    def test_final_text_receipts_and_telemetry_are_durable_and_idempotently_discoverable(self) -> None:
        candidate = {
            "doc_id": "doc-1",
            "doc_title": "指南.pdf",
            "chunk_id": "chunk-1",
            "text": "可核验原文",
            "evidence_text": "可核验原文",
            "page_no": 3,
            "retrieval_tier": "canonical",
            "source_identity": {"doc_id": "doc-1", "page_no": 3},
            "exact_evidence_scope": {
                "retrieval_tier": "canonical",
                "doc_id": "doc-1",
                "active_parse_run_id": "parse-1",
                "active_projection_id": "projection-1",
            },
        }
        bundle = RetrievedContextBundle(
            candidates=(candidate,),
            parent_contexts=(),
            resolved_scope=SimpleNamespace(doc_ids=("doc-1",)),
            trace={"provider": {"provider": "hybrid"}},
            receipt={"retrieval_status": "complete", "candidate_ids": ["chunk-1"]},
            limitations=(),
        )
        prepared = prepare_fast_answer(
            self.conn,
            question="问题",
            recent_context=[],
            selected_document_ids=[],
            selected_collection_ids=[],
            session_id=self.session_id,
            actor_user_id="user-1",
            rerank_mode="off",
            search_fn=lambda _conn, **_kwargs: bundle,
            source_preflight_fn=lambda _conn, _candidate, **_kwargs: CandidateSourceEligibility(
                True,
                file_id="file-1",
                file_sha256="a" * 64,
            ),
        )
        prepared.telemetry.update({"total_latency_ms": 12.5, "output_tokens": 8})
        grounding = _grounding_for_candidates(
            prepared,
            prepared.candidates,
            deterministic=False,
        )

        @contextmanager
        def current_schema_conn():
            yield self.conn

        with patch.object(service, "get_conn", current_schema_conn):
            assistant = _persisted_fast_answer(
                prepared=prepared,
                source_user_message_id=self.user_message_id,
                answer_mode="fast_answer",
                status="succeeded",
                final_text="回答 [1]",
                grounding=grounding,
                model_name="safe-model",
                selected_document_ids=[" doc-1 ", "doc-1"],
                selected_collection_ids=["folder-1"],
            )

        row = self.conn.execute(
            "SELECT * FROM chat_messages WHERE message_id=%s",
            (assistant["message_id"],),
        ).fetchone()
        self.assertEqual(row["content"], "回答 [1]")
        self.assertEqual(row["token_count"], 8)
        artifact = json.loads(row["artifact_json"])
        self.assertEqual(artifact["kb_fast_answer"]["run_id"], prepared.run_id)
        self.assertEqual(
            artifact["kb_fast_answer"]["request_scope"],
            {
                "selected_document_ids": ["doc-1"],
                "selected_collection_ids": ["folder-1"],
            },
        )
        self.assertEqual(artifact["kb_fast_answer"]["telemetry"]["retrieval_invocation_count"], 1)
        self.assertEqual(artifact["kb_fast_answer"]["telemetry"]["agent_runtime_invocation_count"], 0)
        self.assertEqual(artifact["knowledge_grounding"]["status"], "used")
        source = artifact["knowledge_grounding"]["sources"][0]
        self.assertEqual(source["document_id"], "doc-1")
        self.assertTrue(source["receipt_seal"])

        replay = find_persisted_fast_answer(
            self.conn,
            session_id=self.session_id,
            source_user_message_id=self.user_message_id,
        )
        self.assertEqual(replay["message_id"], assistant["message_id"])
        count = self.conn.execute(
            "SELECT COUNT(*) AS n FROM chat_messages WHERE session_id=%s AND role='assistant'",
            (self.session_id,),
        ).fetchone()["n"]
        self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()
