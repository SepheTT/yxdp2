"""Real PostgreSQL ACL/Query/Open replay of two same-parent CAP list shapes.

All objects are connection-local temporary fixtures in pharmacy_review_test.
No application/production document, index, or model is accessed.
"""
import unittest

import psycopg
from psycopg.rows import dict_row

from app.core.config import get_settings
from app.services import document_source_reading_service as reading
from app.services import source_qa_service as qa
from app.services.document_retrieval_gateway import AuthorizationContext, open_canonical_children


class ParentSiblingPostgresTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(get_settings().pg_dsn, row_factory=dict_row, connect_timeout=3)
        self.addCleanup(self.conn.close)
        self.conn.execute("CREATE TEMP TABLE users (user_id text, role text, is_active boolean)")
        self.conn.execute("CREATE TEMP TABLE chat_sessions (session_id text, user_id text, document_context_json text)")
        self.conn.execute("CREATE TEMP TABLE files (file_id text, lifecycle_status text)")
        self.conn.execute("""CREATE TEMP TABLE kb_documents (
            doc_id text, doc_title text, source_file_id text, is_searchable boolean,
            kb_tier text, visibility_scope text, owner_user_id text,
            active_parse_run_id text, active_retrieval_projection_id text,
            retrieval_tier text, lifecycle_identity text, lifecycle_hash text,
            source_version_state text NOT NULL DEFAULT 'current',
            default_retrieval_excluded boolean NOT NULL DEFAULT false)""")
        self.conn.execute("""CREATE TEMP TABLE document_blocks (
            parse_run_id text, block_id text, block_kind text, role_hint text)""")
        self.conn.execute("""CREATE TEMP TABLE kb_chunks (
            kb_chunk_id text, doc_id text, parse_run_id text, projection_id text,
            retrieval_tier text, lifecycle_identity text, lifecycle_hash text,
            source_unit_id text, page_no integer, paragraph_id text,
            chunk_order integer, semantic_parent_id text, child_order_in_parent integer,
            evidence_text text, evidence_text_hash text, section_path_json text,
            source_ref_json text, chunk_kind text, chunk_text text)""")
        self.conn.execute("INSERT INTO users VALUES ('fixture-user','admin',true)")
        self.conn.execute("INSERT INTO chat_sessions(session_id,user_id) VALUES ('fixture-session','fixture-user')")
        self.conn.execute("""INSERT INTO kb_documents
            (doc_id, doc_title, source_file_id, is_searchable, kb_tier, visibility_scope,
             owner_user_id, active_parse_run_id, active_retrieval_projection_id,
             retrieval_tier, lifecycle_identity, lifecycle_hash) VALUES
            ('fixture-doc','Fixture CAP guideline',NULL,true,NULL,'user','fixture-user',
             'fixture-parse','fixture-projection','canonical',NULL,NULL)""")
        self.context = {"source_document_id": "fixture-doc", "document_title": "Fixture CAP guideline",
                        "parse_run_id": "fixture-parse", "retrieval_projection_id": "fixture-projection"}
        self.auth = AuthorizationContext(kind="user_chat", actor_user_id="fixture-user",
                                         session_id="fixture-session")

    def add_parent(self, parent, texts):
        for order, text in enumerate(texts):
            block = f"{parent}-block-{order}"
            self.conn.execute("INSERT INTO document_blocks VALUES (%s,%s,'paragraph',NULL)",
                              ("fixture-parse", block))
            self.conn.execute("""INSERT INTO kb_chunks
                (kb_chunk_id,doc_id,parse_run_id,projection_id,retrieval_tier,
                 source_unit_id,page_no,paragraph_id,chunk_order,semantic_parent_id,
                 child_order_in_parent,evidence_text,evidence_text_hash,section_path_json,
                 source_ref_json,chunk_kind,chunk_text)
                VALUES (%s,'fixture-doc','fixture-parse','fixture-projection','canonical',
                        %s,2,%s,%s,%s,%s,%s,%s,'[]','{}','body',%s)""",
                (f"{parent}-{order}", f"{parent}-unit-{order}", f"block:{block}:window:0",
                 order, parent, order, text, reading._text_hash(text), text))

    def replay(self, parent, seed_order, *, omitted=False, bounded=False):
        resolved, exact = reading._resolve_bound_canonical_scope(
            self.conn, context=self.context, authorization_context=self.auth)
        seed_row = open_canonical_children(self.conn, resolved_scope=resolved,
                                            exact_scope=exact, chunk_ids=[f"{parent}-{seed_order}"])[0]
        seed = reading._candidate_from_row(context=self.context, exact=exact,
                                            row=seed_row, unit_ref="query-seed")
        question = "fixture question"
        receipt = {"contract_version": reading.QUERY_RECEIPT_VERSION,
                   "authorization_scope_hash": resolved.authorization_scope_hash,
                   "query_hash": reading._hash_payload(question),
                   "candidate_ids": [seed["chunk_id"]],
                   "candidate_scope_hashes": [reading._hash_payload(seed["exact_evidence_scope"])],
                   "retrieval_status": "complete",
                   "omitted_parent_ids": [parent] if omitted else []}
        receipt["receipt_hash"] = reading._hash_payload(receipt)
        meta = {"retrieval_status": "complete", "authorization_scope_hash": resolved.authorization_scope_hash,
                "retrieval_receipt": receipt}
        budget = reading.ReadingBudget()
        query = reading.prepare_query_read(conn=self.conn, context=self.context,
                authorization_context=self.auth, question=question, candidates=[seed],
                retrieval_meta=meta, budget=budget)
        self.assertEqual([u["chunk_id"] for u in query["citeable_units"]], [seed["chunk_id"]])
        siblings = reading.read_bound_parent_siblings(self.conn, context=self.context,
                authorization_context=self.auth, seeds=query["citeable_units"],
                budget=budget, check_execution=lambda: None,
                **({"max_delivered_per_parent": 6, "max_bytes_per_parent": 6000,
                    "reserve_actions": 1, "reserve_bytes": 4096,
                    "skip_invalid_parents": True} if bounded else {}))
        delivered = [*query["citeable_units"], *siblings["citeable_units"]]
        frozen = {"hash": "fixture", "actor_user_id": "fixture-user",
                  "chat_session_id": "fixture-session", "context": {"documents": [self.context]}}
        sources = {}
        qa.admit_units(frozen, sources, delivered)
        qa.revalidate(self.conn, frozen, sources)
        self.assertEqual(len(sources), len(delivered))
        self.assertEqual(siblings["unread_siblings"], [])
        self.assertEqual(budget.action_count, 2)
        self.assertEqual(budget.consumed_bytes, sum(len(u["text"].encode()) for u in delivered))
        self.assertTrue(all(u["doc_id"] == "fixture-doc" and u["projection_id"] == "fixture-projection"
                            for u in delivered))
        return delivered, budget

    def test_q1_five_member_list_including_missing_conditions(self):
        texts = ["CAP 临床诊断标准", "1. 社区发病。", "2. 肺炎相关临床表现。",
                 "3. 胸部影像学检查显示新出现的浸润影。", "符合 1、3 及 2 中任何 1 项并除外其他疾病。"]
        self.add_parent("q1-parent", texts)
        units, budget = self.replay("q1-parent", 4)
        self.assertEqual([u["child_order_in_parent"] for u in units], [4, 0, 1, 2, 3])
        self.assertEqual([u["text"] for u in units], [texts[4], *texts[:4]])
        self.assertLess(budget.consumed_bytes, 24_000)

    def test_q2_parent_omitted_before_ranking_is_still_read(self):
        texts = ["三、重症 CAP 的诊断标准", "符合一项主要标准或三项次要标准。"]
        self.add_parent("q2-parent", texts)
        units, _ = self.replay("q2-parent", 1, omitted=True)
        self.assertEqual([u["text"] for u in units], [texts[1], texts[0]])

    def test_new_policy_keeps_q1_q2_and_one_action_for_lookup(self):
        q1 = ["CAP 临床诊断标准", "1. 社区发病。", "2. 肺炎相关临床表现。",
              "3. 胸部影像学检查。", "符合 1、3 及 2 中任何 1 项。"]
        q2 = ["重症 CAP 的诊断标准", "符合一项主要标准或三项次要标准。"]
        for parent, texts, anchor in [("q1-new", q1, 4), ("q2-new", q2, 1)]:
            with self.subTest(parent=parent):
                self.add_parent(parent, texts)
                units, budget = self.replay(parent, anchor, bounded=True)
                self.assertEqual({u["text"] for u in units}, set(texts))
                self.assertEqual(budget.action_count, 2)
                self.assertGreaterEqual(budget.max_actions-budget.action_count, 1)
                self.assertGreaterEqual(budget.remaining_bytes, 4096)

    def tearDown(self):
        self.conn.rollback()


if __name__ == "__main__":
    unittest.main()
