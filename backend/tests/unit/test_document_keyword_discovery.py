"""Frozen fixtures: cross-document discovery and the existing Find/Read boundary."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row

from app.services import agent_controlled_excerpt_tool_service as tool
from app.services import document_retrieval_gateway as gateway
from app.services import document_source_reading_service as reading
from app.services.agent_controlled_excerpt_contract_service import (
    COMPOSABLE_REVIEW_DECISIONS_CONTRACT_VERSION as VERSION,
    controlled_contract_limits, controlled_contract_policy,
)
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.document_source_quote_publication_service import bind_controlled_excerpt_publication
from app.services.document_version_scope_service import CanonicalDocumentScope
from backend.tests.unit import test_agent_controlled_excerpt_native_service as native_fixtures
from backend.tests.unit.test_document_source_reading_service import _row

GATEWAY = "app.services.document_retrieval_gateway."
TOOL = "app.services.agent_controlled_excerpt_tool_service."


class KeywordDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.base = native_fixtures.NativeControlledExcerptFixedEvidenceTests()
        self.base.setUp()
        self.contexts = [{
            **self.base.context, "source_document_id": f"doc-{i}", "document_title": f"Document {i}",
            "parse_run_id": f"parse-{i}", "retrieval_projection_id": f"projection-{i}",
        } for i in range(1, 11)]
        self.current = {c["source_document_id"]: CanonicalDocumentScope(
            c["source_document_id"], c["parse_run_id"], c["retrieval_projection_id"]
        ) for c in self.contexts}
        self.auth = tool._authorization(self.base.invocation)
        self.binding = reading.authorization_run_binding_id(self.auth)
        self.budget = reading.ReadingBudget(max_total_bytes=24_000, max_actions=7)

    def resolve(self, conn, auth, requested):
        self.assertEqual(reading.authorization_run_binding_id(auth), self.binding)
        self.assertEqual(auth.actor_user_id, self.auth.actor_user_id)
        ids = requested.requested_doc_ids
        return gateway.ResolvedRetrievalScope(
            authorization_scope_hash="scope:" + ",".join(ids), authorization_kind="agent_run",
            actor_user_id="user-1", canonical_scopes=tuple(self.current[i] for i in ids if i in self.current),
            approved_derived_scopes=(), seed_scopes=(), document_source_scopes=(),
            denied_requested_ids=tuple(i for i in ids if i not in self.current), denied_source_run_ids=(),
            _display_metadata=tuple(gateway._DocumentDisplayMetadata(c["source_document_id"], c["document_title"])
                                    for c in self.contexts if c["source_document_id"] in ids),
            _seal=gateway._RESOLVED_SCOPE_SEAL,
        )

    def row(self, doc_id, *, index=1, text="The keyword condition is in this complete source unit."):
        scope = self.current[doc_id]
        return {**_row(chunk_id=f"{doc_id}-chunk-{index}", text=text),
                "doc_id": doc_id, "parse_run_id": scope.active_parse_run_id,
                "projection_id": scope.active_projection_id}

    def find(self, *, contexts=None, invocation=None, **kwargs):
        return tool._find_knowledge_base_units(
            object(), invocation=invocation or self.base.invocation,
            contexts=contexts or self.contexts[:2], authorization_context=self.auth,
            keyword="keyword", budget=self.budget, binding_id=self.binding,
            supported_source_types={"paragraph"},
            **kwargs,
        )

    def test_pages_recover_hits_beyond_per_document_and_document_quotas(self):
        for document_count in (4, 10):
            with self.subTest(document_count=document_count):
                contexts = self.contexts[:document_count]
                all_rows = {c["source_document_id"]: [self.row(c["source_document_id"], index=i)
                            for i in range(3)] for c in contexts}
                def discover(conn, **kw):
                    docs = [d for d, rows in all_rows.items() if any(
                        r["kb_chunk_id"] not in kw["exclude_chunk_ids"] for r in rows)]
                    return [{"doc_id": d, "total_document_matches": len(docs)} for d in docs[:kw["limit"]]]
                def fetch(conn, **kw):
                    self.assertEqual("keyword portable devices", kw["ranking_query"])
                    rows = [r for r in all_rows[kw["exact_scope"].doc_id] if r["kb_chunk_id"] not in kw["exclude_chunk_ids"]]
                    return [{**r, "total_unit_matches": len(rows)} for r in rows[:kw["limit"]]]
                seen, refs = [], []
                with (patch(GATEWAY + "resolve_retrieval_scope", side_effect=self.resolve),
                      patch(GATEWAY + "discover_canonical_documents_literal", side_effect=discover),
                      patch(GATEWAY + "find_canonical_children_literal", side_effect=fetch)):
                    for _ in range(7):
                        self.budget = reading.ReadingBudget(max_total_bytes=24_000, max_actions=7)
                        found = self.find(contexts=contexts, exclude_chunk_ids=seen, ranking_query="keyword portable devices")
                        self.assertLessEqual(len(found["matches"]), 8)
                        seen += found["_scanned_chunk_ids"]
                        refs += [m["open_ref"] for m in found["matches"]]
                        if not found["has_more"]:
                            break
                self.assertFalse(found["has_more"])
                self.assertEqual(document_count * 3, len(set(seen)))
                self.assertEqual(len(refs), len(set(refs)))

    def test_host_progress_survives_intervening_reads_and_stops_exhausted_find(self):
        state = {"reading_request_hashes": []}
        request = dict(action="find", keyword="keyword", refs=[], cursor_ref="")
        tool._record_read_request(state, **request)
        state["find_progress"] = {"keyword": {"scanned_chunk_ids": ["chunk-1"], "has_more": True}}
        next_state = tool._base_continuable_state([{"_host_state": state}], phase="read", budget=self.budget, model_input_bytes=0)
        tool._record_read_request(next_state, **request)
        next_state["find_progress"]["keyword"] = {"scanned_chunk_ids": ["chunk-1", "chunk-2"], "has_more": False}
        with self.assertRaisesRegex(tool.AgentControlledExcerptToolError, "repeated_read_request"):
            tool._record_read_request(next_state, **request)

    def test_new_document_uses_real_find_descriptor_and_revalidated_read(self):
        row = self.row("doc-2")
        with (patch(GATEWAY + "resolve_retrieval_scope", side_effect=self.resolve),
              patch(GATEWAY + "fetch_all", return_value=[{"doc_id": "doc-2", "total_document_matches": 1}]) as discovery,
              patch(GATEWAY + "find_canonical_children_literal", return_value=[row]) as previews):
            found = self.find()
            self.assertEqual("matched", found["status"])
            self.assertEqual(1, self.budget.action_count)
            self.assertEqual(1, discovery.call_count)
            self.assertEqual(["doc-1", "doc-2"], discovery.call_args.args[2][1])
            self.assertEqual("doc-2", previews.call_args.kwargs["exact_scope"].doc_id)
            descriptor = found["matches"][0]
            self.assertEqual("navigation_only", descriptor["evidence_role"])
            self.assertFalse(descriptor["complete_unit"])
            opened = reading.open_bound_units(
                object(), context=self.contexts[1], authorization_context=self.auth,
                descriptors=[descriptor], selected_open_refs=[descriptor["open_ref"]],
                budget=self.budget, authorization_binding_id=self.binding,
                fetch_fn=lambda *_args: [row], supported_source_types={"paragraph"},
            )
        self.assertEqual(row["evidence_text"], opened["complete_units"][0]["text"])
        self.assertEqual(row["evidence_text_hash"], opened["complete_units"][0]["evidence_text_hash"])
        self.assertEqual(2, self.budget.action_count)

    def test_revoked_and_changed_versions_are_excluded_without_expanding_scope(self):
        del self.current["doc-1"]
        self.current["doc-2"] = replace(self.current["doc-2"], active_projection_id="new-projection")
        with (patch(GATEWAY + "resolve_retrieval_scope", side_effect=self.resolve),
              patch(GATEWAY + "fetch_all") as sql,
              patch(TOOL + "find_bound_units") as previews):
            found = self.find()
        sql.assert_not_called()
        previews.assert_not_called()
        self.assertEqual([], found["matches"])
        self.assertTrue(found["keyword_discovery"]["scope_changed"])
        self.assertTrue(found["truncated"])

    def test_discovery_cannot_inject_a_document_outside_the_frozen_scope(self):
        with (patch(GATEWAY + "resolve_retrieval_scope", side_effect=self.resolve),
              patch(GATEWAY + "fetch_all", return_value=[{"doc_id": "doc-10", "total_document_matches": 1}]),
              patch(TOOL + "find_bound_units") as previews):
            with self.assertRaisesRegex(reading.DocumentSourceReadingError, "reading_scope_escape"):
                self.find()
        previews.assert_not_called()

    def test_global_document_unit_and_preview_limits_are_not_multiplied(self):
        documents = [{"doc_id": c["source_document_id"], "total_document_matches": 10} for c in self.contexts[:8]]
        def rows(conn, **kwargs):
            doc = kwargs["exact_scope"].doc_id
            return [{**self.row(doc, index=i), "total_unit_matches": 20} for i in range(kwargs["limit"])]
        with (patch(GATEWAY + "resolve_retrieval_scope", side_effect=self.resolve),
              patch(GATEWAY + "fetch_all", return_value=documents),
              patch(GATEWAY + "find_canonical_children_literal", side_effect=rows) as previews):
            found = self.find(contexts=self.contexts)
        self.assertEqual(8, len(found["matches"]))
        self.assertEqual(8, len({m["_document_context"]["source_document_id"] for m in found["matches"]}))
        self.assertEqual(8, previews.call_count)
        self.assertLessEqual(self.budget.consumed_bytes, reading.MAX_FIND_PREVIEW_BYTES)
        self.assertEqual(1, self.budget.action_count)
        self.assertTrue(found["keyword_discovery"]["document_limit_truncated"])
        self.assertTrue(found["has_more"])

    def test_elapsed_invocation_deadline_stops_before_acl_or_sql(self):
        with patch(GATEWAY + "resolve_retrieval_scope") as resolve:
            found = self.find(invocation={"deadline_at": datetime.now(timezone.utc) - timedelta(seconds=1)})
        resolve.assert_not_called()
        self.assertEqual("budget_exhausted", found["status"])
        self.assertTrue(found["keyword_discovery"]["deadline_exceeded"])
        self.assertIsNone(found["keyword_discovery"]["matched_document_count"])

    def test_preview_timeout_is_not_reported_as_complete_no_match(self):
        for stage in ("discovery", "preview"):
            with self.subTest(stage=stage), \
                 patch(GATEWAY + "resolve_retrieval_scope", side_effect=self.resolve), \
                 patch(GATEWAY + "fetch_all", return_value=[{"doc_id": "doc-2", "total_document_matches": 1}],
                       side_effect=gateway._RetrievalDeadlineExceeded(stage) if stage == "discovery" else None), \
                 patch(GATEWAY + "find_canonical_children_literal", side_effect=gateway._RetrievalDeadlineExceeded(stage)):
                found = self.find()
            self.assertEqual("budget_exhausted", found["status"])
            self.assertTrue(found["keyword_discovery"]["deadline_exceeded"])
            self.assertTrue(found["truncated"])

    def test_zero_matches_has_no_preview_and_keeps_the_inspected_scope_explicit(self):
        with (patch(GATEWAY + "resolve_retrieval_scope", side_effect=self.resolve),
              patch(GATEWAY + "fetch_all", return_value=[]),
              patch(TOOL + "find_bound_units") as previews):
            found = self.find()
        previews.assert_not_called()
        self.assertEqual("no_match", found["status"])
        self.assertEqual(0, found["keyword_discovery"]["matched_document_count"])
        self.assertFalse(found["truncated"])

    def test_v22_find_after_empty_or_partial_query_adds_new_document_and_read_handle(self):
        scope = bind_controlled_excerpt_publication({
            "context_type": "controlled_document_scope_qa", "scope_kind": "knowledge_base",
            "documents": self.contexts[:2], "document_count": 2,
        })
        policy = controlled_contract_policy(VERSION)
        contract = {**self.base.contract, "contract_version": VERSION, "mode": policy["mode"],
                    "limits": controlled_contract_limits(VERSION), "document_context": scope}
        for discovered in ([], ["doc-1"]):
            with self.subTest(discovered=discovered):
                previous = self.base._query_result()
                previous["_host_state"].update(scope_kind="knowledge_base", discovered_document_ids=discovered,
                    browse_cursors=[], local_start_parent_round=0, parent_model_round=1)
                invocation = {**self.base.invocation, "host_current_round": 2,
                    "args_json": {"action": "find", "literal_keyword": "keyword", "evidence_gap": "Find the missed document"},
                    "frozen_target_json": {"execution_request": "Locate keyword", "composable_qfo_enabled": True,
                        "composable_qfo_contract": contract, "composable_qfo_contract_hash": canonical_sha256(contract)}}
                with (patch(TOOL + "_prior_results", return_value=[previous]),
                      patch(TOOL + "get_settings", return_value=self.base._settings()),
                      patch("app.services.chat_content_work_context_service._current_evidence_rows", return_value=({}, [])),
                      patch(GATEWAY + "resolve_retrieval_scope", side_effect=self.resolve),
                      patch(GATEWAY + "fetch_all", return_value=[{"doc_id": "doc-2", "total_document_matches": 1}]),
                      patch(GATEWAY + "find_canonical_children_literal", return_value=[self.row("doc-2")])):
                    found = tool.execute_controlled_excerpt_tool(object(), invocation)
                self.assertNotIn("publication_result", found, found.get("publication_result"))
                self.assertEqual("find", found["phase"])
                self.assertEqual([*discovered, "doc-2"], found["_host_state"]["discovered_document_ids"])
                self.assertIn("read", found["allowed_actions"])
                self.assertEqual("doc-2", found["matches"][0]["document_id"])
                self.assertFalse(found["incomplete"]["absence_inference_allowed"])
                self.assertEqual(2, found["keyword_discovery"]["scope_document_count"])
                self.assertFalse(found.get("local_completion", False))
                read_invocation = {**invocation, "host_current_round": 3, "invocation_id": "read-new-document",
                    "args_json": {"action": "read", "read_ref": found["matches"][0]["read_ref"],
                                  "evidence_gap": "Read the newly discovered source"}}
                with (patch(TOOL + "_prior_results", return_value=[previous, found]),
                      patch(TOOL + "get_settings", return_value=self.base._settings()),
                      patch("app.services.chat_content_work_context_service._current_evidence_rows", return_value=({}, [])),
                      patch(GATEWAY + "resolve_retrieval_scope", side_effect=self.resolve),
                      patch(GATEWAY + "open_canonical_children", return_value=[self.row("doc-2")])):
                    opened = tool.execute_controlled_excerpt_tool(object(), read_invocation)
                self.assertNotIn("publication_result", opened, opened.get("publication_result"))
                self.assertEqual("read", opened["phase"])
                self.assertEqual("doc-2", opened["_host_state"]["read_units"][0]["doc_id"])
                self.assertEqual(self.row("doc-2")["evidence_text_hash"], opened["_host_state"]["read_units"][0]["evidence_text_hash"])
                self.assertIn("explain", opened["allowed_actions"])


class DiscoveryGatewayTests(unittest.TestCase):
    def test_real_postgres_ranks_question_qualifiers_before_page_and_paginates_exact_scope(self):
        from app.core.config import get_settings
        try:
            conn = psycopg.connect(get_settings().pg_dsn, connect_timeout=3, row_factory=dict_row)
        except psycopg.OperationalError:
            self.skipTest("local PostgreSQL unavailable")
        f = KeywordDiscoveryTests()
        f.setUp()
        resolved = f.resolve(None, f.auth, gateway.RequestedScope(requested_doc_ids=("doc-1",)))
        try:
            conn.execute("CREATE TEMP TABLE kb_chunks AS SELECT * FROM public.kb_chunks WITH NO DATA")
            conn.execute("CREATE TEMP TABLE kb_documents(doc_id text,source_version_state text,default_retrieval_excluded boolean)")
            conn.execute("INSERT INTO kb_documents VALUES ('doc-1','current',false)")
            for needle, question, distractor, target in (
                ("offline", "portable devices offline", "stationary devices offline", "portable devices offline"),
                ("离线", "哪些便携设备支持离线模式", "固定设备支持离线模式", "便携设备支持离线模式"),
            ):
                conn.execute("TRUNCATE pg_temp.kb_chunks")
                for ident, doc, parse, projection, page, text in (
                    ("first", "doc-1", "parse-1", "projection-1", 1, distractor),
                    ("wanted", "doc-1", "parse-1", "projection-1", 9, target),
                    ("foreign", "doc-2", "parse-2", "projection-2", 1, target),
                    ("stale", "doc-1", "old-parse", "projection-1", 1, target),
                ):
                    conn.execute("INSERT INTO kb_chunks (kb_chunk_id,doc_id,parse_run_id,projection_id,page_no,evidence_text,search_text,evidence_text_hash) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                                 (ident, doc, parse, projection, page, text, text, reading._text_hash(text)))
                args = dict(resolved_scope=resolved, exact_scope=resolved.canonical_scopes[0], literal_keyword=needle, limit=1)
                self.assertEqual("first", gateway.find_canonical_children_literal(conn, **args)[0]["kb_chunk_id"])
                first = gateway.find_canonical_children_literal(conn, **args, ranking_query=question)
                self.assertEqual(["wanted"], [r["kb_chunk_id"] for r in first])
                self.assertEqual(target, first[0]["evidence_text"])
                self.assertEqual(reading._text_hash(target), first[0]["evidence_text_hash"])
                second = gateway.find_canonical_children_literal(conn, **args, ranking_query=question, exclude_chunk_ids=["wanted"])
                self.assertEqual(["first"], [r["kb_chunk_id"] for r in second])
                self.assertEqual(1, second[0]["total_unit_matches"])
                exhausted = gateway.discover_canonical_documents_literal(conn, resolved_scope=resolved,
                    exact_scopes=resolved.canonical_scopes, literal_keyword=needle, limit=8, exclude_chunk_ids=["wanted", "first"])
                self.assertEqual([], exhausted)
        finally:
            conn.rollback()
            conn.close()

    def test_unsealed_or_out_of_scope_triples_never_reach_sql(self):
        f = KeywordDiscoveryTests()
        f.setUp()
        resolved = f.resolve(None, f.auth, gateway.RequestedScope(requested_doc_ids=("doc-1",)))
        for scope, exact in ((replace(resolved, _seal=None), resolved.canonical_scopes),
                             (resolved, (f.current["doc-2"],))):
            with patch(GATEWAY + "fetch_all") as sql, self.assertRaisesRegex(ValueError, "untrusted_resolved_scope"):
                gateway.discover_canonical_documents_literal(None, resolved_scope=scope,
                    exact_scopes=exact, literal_keyword="keyword", limit=8)
            sql.assert_not_called()

    def test_real_postgres_literal_discovery_filters_exact_versions_and_bounds_results(self):
        from app.core.config import get_settings
        try:
            conn = psycopg.connect(get_settings().pg_dsn, connect_timeout=3, row_factory=dict_row)
        except psycopg.OperationalError:
            self.skipTest("local PostgreSQL unavailable")
        f = KeywordDiscoveryTests()
        f.setUp()
        resolved = f.resolve(None, f.auth, gateway.RequestedScope(requested_doc_ids=("doc-1", "doc-2")))
        # Connection-local synthetic table shadows kb_chunks. No product rows
        # are read or written, and all fixture DDL/data is rolled back.
        try:
            conn.execute("CREATE TEMP TABLE kb_chunks (doc_id text,parse_run_id text,projection_id text,evidence_text text,chunk_text text,kb_chunk_id text DEFAULT 'fixture')")
            rows = [
                ("doc-1", "parse-1", "projection-1", "needle\n%_ condition", None),
                ("doc-2", "parse-2", "projection-2", "needle%_ exact condition", None),
                ("doc-3", "parse-3", "projection-3", "needle%_ unauthorized document", None),
                ("doc-2", "old-parse", "projection-2", "old_only", None),
                ("doc-1", "parse-1", "old-projection", "old_only", None),
                ("doc-1", "parse-1", "projection-1", "needleAB would only match a LIKE wildcard", None),
            ]
            with conn.cursor() as cursor:
                cursor.executemany("INSERT INTO kb_chunks (doc_id,parse_run_id,projection_id,evidence_text,chunk_text) VALUES (%s,%s,%s,%s,%s)", rows)
            found = gateway.discover_canonical_documents_literal(conn, resolved_scope=resolved,
                exact_scopes=resolved.canonical_scopes, literal_keyword="needle%_", limit=1)
            self.assertEqual(["doc-2"], [r["doc_id"] for r in found])
            self.assertEqual(2, found[0]["total_document_matches"])
            self.assertTrue(found[0]["exact_match"])
            found = gateway.discover_canonical_documents_literal(conn, resolved_scope=resolved,
                exact_scopes=resolved.canonical_scopes, literal_keyword="old_only", limit=8)
            self.assertEqual([], found)
        finally:
            conn.rollback()
            conn.close()

    def test_real_postgres_discovery_timeout_preserves_outer_transaction(self):
        from app.core.config import get_settings
        try:
            conn = psycopg.connect(get_settings().pg_dsn, connect_timeout=3, row_factory=dict_row)
        except psycopg.OperationalError:
            self.skipTest("local PostgreSQL unavailable")
        f = KeywordDiscoveryTests()
        f.setUp()
        try:
            conn.execute("SET LOCAL statement_timeout='1200ms'")
            def slow_sql(guarded, *_args, **_kwargs):
                guarded.execute("SELECT pg_sleep(1)")
                self.fail("discovery SQL should have timed out")
            with (patch(GATEWAY + "resolve_retrieval_scope", side_effect=f.resolve),
                  patch(GATEWAY + "fetch_all", side_effect=slow_sql)):
                found = tool._find_knowledge_base_units(
                    conn, invocation={"deadline_at": datetime.now(timezone.utc) + timedelta(seconds=0.18)},
                    contexts=f.contexts[:2], authorization_context=f.auth, keyword="keyword",
                    budget=f.budget, binding_id=f.binding, supported_source_types={"paragraph"},
                )
            self.assertTrue(found["keyword_discovery"]["deadline_exceeded"])
            self.assertEqual("budget_exhausted", found["status"])
            self.assertEqual("1200ms", conn.execute("SHOW statement_timeout").fetchone()["statement_timeout"])
            self.assertEqual(1, conn.execute("SELECT 1 AS alive").fetchone()["alive"])
        finally:
            conn.rollback()
            conn.close()
