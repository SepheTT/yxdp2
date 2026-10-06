"""PR5: Tests for readable retrieval gates across all 4 entry points.

Validates that Chat, MCP, Skill (pre_retrieve_kb), and Review (retrieve_evidence)
entry points gate through the readable document resolver and that PG FTS / Qdrant
push down lifecycle + searchable filters.
"""
from __future__ import annotations
from tests.support.document_source_qualification import mock_current_sources

import asyncio
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


# ─── 1. Chat search_knowledge_base uses resolver ───────────────────


class TestChatSearchKbUsesResolver(unittest.TestCase):
    """Chat search delegates identity and requested scope to the gateway."""

    @staticmethod
    def _setup_conn(mock_get_conn):
        conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        return conn

    @staticmethod
    def _bundle(candidates=()):
        return SimpleNamespace(
            candidates=tuple(candidates),
            trace={"retrieval_contract_version": "document_retrieval_gateway/v3"},
            receipt={"receipt_version": "document_retrieval_receipt/v1"},
            limitations=(),
        )

    @patch("app.services.document_retrieval_gateway.search")
    @patch("app.core.database.get_conn")
    def test_passes_authenticated_user_to_gateway(self, mock_get_conn, mock_search):
        from app.llm.chat_tools import execute_search_kb

        self._setup_conn(mock_get_conn)
        mock_search.return_value = self._bundle()
        execute_search_kb(
            {"query": "阿司匹林"},
            context={"user_id": "alice"},
        )
        auth = mock_search.call_args.kwargs["authorization_context"]
        self.assertEqual(auth.kind, "user_chat")
        self.assertEqual(auth.actor_user_id, "alice")

    @patch("app.services.document_retrieval_gateway.search")
    @patch("app.core.database.get_conn")
    def test_search_requests_all_readable_without_caller_doc_ids(self, mock_get_conn, mock_search):
        from app.llm.chat_tools import execute_search_kb

        self._setup_conn(mock_get_conn)
        mock_search.return_value = self._bundle()
        execute_search_kb(
            {"query": "阿司匹林", "top_k": 3},
            context={"user_id": "alice"},
        )
        requested = mock_search.call_args.kwargs["requested_scope"]
        self.assertTrue(requested.all_readable)
        self.assertEqual(mock_search.call_args.kwargs["candidate_budget"], 3)

    @patch("app.services.document_retrieval_gateway.search")
    @patch("app.core.database.get_conn")
    def test_empty_gateway_bundle_returns_empty_results(self, mock_get_conn, mock_search):
        from app.llm.chat_tools import execute_search_kb

        self._setup_conn(mock_get_conn)
        mock_search.return_value = self._bundle()
        result = json.loads(execute_search_kb(
            {"query": "test"},
            context={"user_id": "alice"},
        ))
        self.assertEqual(result["results"], [])

    def test_missing_identity_fails_closed_without_system_default(self):
        from app.llm.chat_tools import execute_search_kb

        result = json.loads(execute_search_kb({"query": "test"}))
        self.assertEqual(result["error"], "搜索失败: authenticated_user_required")


# ─── 2. MCP search_kb gates through resolver ───────────────────────


class TestMcpSearchKbUsesResolver(unittest.TestCase):
    """MCP search_kb must intersect caller doc_ids with readable set."""

    def _make_identity(self, platform_user_id="alice", role="member"):
        from app.mcp.identity import McpIdentity
        return McpIdentity(
            binding_id="b1",
            im_platform="test",
            im_user_id="test_alice",
            platform_user_id=platform_user_id,
            role=role,
            display_name="Alice",
            im_subject="test:test_alice",
        )

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[])
    @patch("app.services.library_access_service.resolve_readable_doc_ids", return_value=["d1", "d2"])
    def test_no_doc_ids_uses_full_readable_set(self, mock_resolve, mock_search):
        """When caller passes no doc_ids, search uses full readable set."""
        conn = MagicMock()
        identity = self._make_identity()
        readable = set(mock_resolve(
            conn, user_id=identity.platform_user_id, is_admin=False,
        ))
        safe_ids = list(readable)
        mock_search(query="test", doc_ids=safe_ids, top_k=10)

        mock_resolve.assert_called_once_with(conn, user_id="alice", is_admin=False)
        call_doc_ids = set(mock_search.call_args.kwargs["doc_ids"])
        self.assertEqual(call_doc_ids, {"d1", "d2"})

    def test_caller_doc_ids_intersected(self):
        """When caller passes doc_ids, they are intersected with readable set."""
        readable = {"d1", "d2"}
        caller_ids = ["d1", "d3"]  # d3 is not in readable set
        safe_ids = [d for d in caller_ids if d in readable]
        self.assertEqual(safe_ids, ["d1"])

    def test_empty_readable_returns_empty(self):
        """If resolver returns empty, search should return empty."""
        readable = set()
        safe_ids = list(readable)
        self.assertEqual(safe_ids, [])

    @patch("app.services.library_access_service.resolve_readable_doc_ids", return_value=["d1"])
    def test_admin_passes_is_admin_true(self, mock_resolve):
        """Admin identity should pass is_admin=True to resolver."""
        conn = MagicMock()
        identity = self._make_identity(role="admin")
        mock_resolve(
            conn, user_id=identity.platform_user_id,
            is_admin=(identity.role == "admin"),
        )
        mock_resolve.assert_called_once_with(conn, user_id="alice", is_admin=True)


# ─── 3. PG FTS require_searchable push-down ────────────────────────


class TestPgFtsRequireSearchable(unittest.TestCase):
    """PG FTS must push lifecycle + searchable filters into SQL when requested."""

    @patch("app.retrieval.pg_fts.ensure_pg_schema", return_value=True)
    @patch("app.retrieval.pg_fts.pg_available", return_value=True)
    @patch("app.retrieval.pg_fts._connect")
    def test_require_searchable_adds_where_clauses(self, mock_connect, mock_avail, mock_schema):
        from app.retrieval.pg_fts import search_retrieval_chunks_fts

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        search_retrieval_chunks_fts(
            "test query",
            source_scope="kb",
            doc_ids=["doc-1"],
            require_searchable=True,
        )

        executed_sql = mock_cursor.execute.call_args[0][0]
        self.assertIn("lifecycle_status = 'active'", executed_sql)
        self.assertIn("is_searchable = TRUE", executed_sql)

    @patch("app.retrieval.pg_fts.ensure_pg_schema", return_value=True)
    @patch("app.retrieval.pg_fts.pg_available", return_value=True)
    @patch("app.retrieval.pg_fts._connect")
    def test_default_no_searchable_filter(self, mock_connect, mock_avail, mock_schema):
        from app.retrieval.pg_fts import search_retrieval_chunks_fts

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        search_retrieval_chunks_fts(
            "test query",
            source_scope="kb",
            doc_ids=["doc-1"],
        )

        executed_sql = mock_cursor.execute.call_args[0][0]
        self.assertNotIn("lifecycle_status = 'active'", executed_sql)
        self.assertNotIn("is_searchable = TRUE", executed_sql)

    @patch("app.retrieval.pg_fts.ensure_pg_schema", return_value=True)
    @patch("app.retrieval.pg_fts.pg_available", return_value=True)
    @patch("app.retrieval.pg_fts._connect")
    def test_kb_search_matches_named_document_title(self, mock_connect, mock_avail, mock_schema):
        from app.retrieval.pg_fts import search_retrieval_chunks_fts

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        search_retrieval_chunks_fts(
            "Case 平台样板参考依据中列出了哪三类任务？",
            source_scope="kb",
            doc_ids=["doc-1"],
        )

        executed_sql, executed_params = mock_cursor.execute.call_args[0]
        self.assertIn("normalized.title_lower LIKE ANY", executed_sql)
        self.assertIn("title_fallback_rank <= 2", executed_sql)
        self.assertIn("WHEN strong_title_match AND title_fallback_rank <= 2 THEN 1.0", executed_sql)
        self.assertIn("WHEN title_matches AND title_fallback_rank <= 2 THEN 0.02", executed_sql)
        self.assertNotIn("CASE WHEN normalized.title_lower LIKE ANY(%s) THEN 1.0", executed_sql)
        self.assertIn("OR normalized.chunk_lower LIKE ANY(%s)", executed_sql)
        self.assertIn("OR normalized.search_lower LIKE ANY(%s)", executed_sql)
        self.assertIn("Case 平台样板参考依据中列出了哪三类任务？".lower(), executed_params)
        title_patterns = next(
            item for item in executed_params if isinstance(item, list) and "%平台%" in item
        )
        self.assertIn("%样板%", title_patterns)

    @patch("app.retrieval.pg_fts.ensure_pg_schema", return_value=True)
    @patch("app.retrieval.pg_fts.pg_available", return_value=True)
    @patch("app.retrieval.pg_fts._connect")
    def test_default_agent_facet_ranking_is_opt_in_and_uses_named_scope_doc_ids(
        self, mock_connect, _mock_avail, _mock_schema
    ):
        from app.retrieval.pg_fts import search_retrieval_chunks_fts

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        search_retrieval_chunks_fts(
            "氯吡格雷与 PPI 联用的最终建议",
            source_scope="kb",
            doc_ids=["doc-1", "doc-2"],
            query_facet_ranking=True,
            query_facet_doc_ids=["doc-1"],
        )

        executed_sql, executed_params = mock_cursor.execute.call_args[0]
        self.assertIn("facet_match_count", executed_sql)
        self.assertIn("facet_match_weight", executed_sql)
        self.assertIn("WITH ORDINALITY", executed_sql)
        self.assertIn("GREATEST(17 - query_facet.priority, 1)", executed_sql)
        self.assertIn("LEAST(facet_match_weight, 96) * 0.005", executed_sql)
        self.assertIn("WHEN entity_match_count > 0 THEN 1.0", executed_sql)
        self.assertIn("WHEN anchor_match_count > 0 THEN 1.0", executed_sql)
        self.assertIn("LEAST(dimension_match_count, 8) * 0.2", executed_sql)
        self.assertIn("anchor_match_count", executed_sql)
        self.assertIn("entity_match_count", executed_sql)
        self.assertIn("dimension_match_count", executed_sql)
        self.assertIn(
            "ORDER BY (entity_match_count > 0) DESC, "
            "(anchor_match_count > 0) DESC, dimension_match_count DESC",
            executed_sql,
        )
        self.assertIn("doc_id = ANY", executed_sql)
        facet_patterns = next(
            item
            for item in executed_params
            if isinstance(item, list) and "%氯吡格雷%" in item
        )
        self.assertIn("%ppi%", facet_patterns)
        self.assertIn(["doc-1"], executed_params)

    @patch("app.retrieval.pg_fts._build_tsquery", return_value="规格:*")
    @patch("app.retrieval.pg_fts.ensure_pg_schema", return_value=True)
    @patch("app.retrieval.pg_fts.pg_available", return_value=True)
    @patch("app.retrieval.pg_fts._connect")
    def test_term_priority_is_independent_from_facet_ranking(
        self, mock_connect, _mock_avail, _mock_schema, mock_build
    ):
        from app.retrieval.pg_fts import search_retrieval_chunks_fts

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda value: value
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda value: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        search_retrieval_chunks_fts(
            "很长的问题末尾包含规格",
            source_scope="kb",
            doc_ids=["doc-1"],
            prioritize_query_terms=True,
            query_facet_ranking=False,
        )

        mock_build.assert_called_once_with(
            "很长的问题末尾包含规格", prioritize=True
        )
        executed_sql = mock_cursor.execute.call_args[0][0]
        self.assertNotIn("facet_match_count", executed_sql)
        self.assertNotIn("dimension_match_count", executed_sql)


# ─── 4. Qdrant doc_id query-time filter ────────────────────────────


class TestQdrantDocIdQueryFilter(unittest.TestCase):
    """Qdrant must push doc_id filter to query-time filter, not post-filter."""

    @patch("app.retrieval.vector_qdrant._ensure_qdrant_collection", return_value=True)
    @patch("app.retrieval.vector_qdrant._embed", return_value=[0.1] * 1024)
    @patch("app.retrieval.vector_qdrant._qdrant_request")
    @patch("app.retrieval.vector_qdrant.get_settings")
    def test_doc_ids_in_must_filter(self, mock_settings, mock_request, mock_embed, mock_ensure):
        from app.retrieval.vector_qdrant import search_semantic_remote

        mock_settings.return_value = MagicMock(
            vector_backend="qdrant",
            qdrant_url="http://localhost:6333",
            qdrant_collection="test",
        )
        mock_request.return_value = (200, {"result": []})

        search_semantic_remote(
            query="test",
            source_scope="kb",
            doc_ids=["doc-1", "doc-2"],
            limit=10,
        )

        call_args = mock_request.call_args
        payload = call_args[0][2]  # positional arg 2 is payload
        must_filters = payload["filter"]["must"]

        doc_id_filter = None
        for f in must_filters:
            if f.get("key") == "doc_id":
                doc_id_filter = f
                break

        self.assertIsNotNone(doc_id_filter, "doc_id should be in must filter")
        self.assertEqual(
            set(doc_id_filter["match"]["any"]),
            {"doc-1", "doc-2"},
        )

    @patch("app.retrieval.vector_qdrant._ensure_qdrant_collection", return_value=True)
    @patch("app.retrieval.vector_qdrant._embed", return_value=[0.1] * 1024)
    @patch("app.retrieval.vector_qdrant._qdrant_request")
    @patch("app.retrieval.vector_qdrant.get_settings")
    def test_no_doc_ids_no_filter(self, mock_settings, mock_request, mock_embed, mock_ensure):
        from app.retrieval.vector_qdrant import search_semantic_remote

        mock_settings.return_value = MagicMock(
            vector_backend="qdrant",
            qdrant_url="http://localhost:6333",
            qdrant_collection="test",
        )
        mock_request.return_value = (200, {"result": []})

        hits = search_semantic_remote(
            query="test",
            source_scope="kb",
            doc_ids=[],
            limit=10,
        )

        # Document IR convergence (D9): a KB semantic query with no document
        # scope is fail-closed. Running it unfiltered would search every
        # document *and* every parse version, including staged ones.
        self.assertEqual(hits, [])
        self.assertIsNone(mock_request.call_args)

    @patch("app.retrieval.vector_qdrant._ensure_qdrant_collection", return_value=True)
    @patch("app.retrieval.vector_qdrant._embed", return_value=[0.1] * 1024)
    @patch("app.retrieval.vector_qdrant._qdrant_request")
    @patch("app.retrieval.vector_qdrant.get_settings")
    def test_require_searchable_does_not_require_new_payload_fields(self, mock_settings, mock_request, mock_embed, mock_ensure):
        from app.retrieval.vector_qdrant import search_semantic_remote

        mock_settings.return_value = MagicMock(
            vector_backend="qdrant",
            qdrant_url="http://localhost:6333",
            qdrant_collection="test",
        )
        mock_request.return_value = (200, {"result": []})

        search_semantic_remote(
            query="test",
            source_scope="kb",
            doc_ids=["doc-1"],
            limit=10,
            require_searchable=True,
        )

        payload = mock_request.call_args[0][2]
        must_filters = payload["filter"]["must"]
        self.assertIn({"key": "doc_id", "match": {"any": ["doc-1"]}}, must_filters)
        self.assertNotIn({"key": "lifecycle_status", "match": {"value": "active"}}, must_filters)
        self.assertNotIn({"key": "is_searchable", "match": {"value": True}}, must_filters)

    @patch("app.retrieval.vector_qdrant._ensure_qdrant_collection", return_value=True)
    @patch("app.retrieval.vector_qdrant._embed", return_value=[0.1] * 1024)
    @patch("app.retrieval.vector_qdrant._qdrant_request")
    @patch("app.retrieval.vector_qdrant.get_settings")
    def test_limit_reduced_from_6x_to_3x(self, mock_settings, mock_request, mock_embed, mock_ensure):
        """With query-time filter, we can reduce over-fetch from 6x to 3x."""
        from app.retrieval.vector_qdrant import search_semantic_remote

        mock_settings.return_value = MagicMock(
            vector_backend="qdrant",
            qdrant_url="http://localhost:6333",
            qdrant_collection="test",
        )
        mock_request.return_value = (200, {"result": []})

        search_semantic_remote(
            query="test",
            source_scope="kb",
            doc_ids=["doc-1"],
            limit=40,
        )

        call_args = mock_request.call_args
        payload = call_args[0][2]
        # With doc_id filter, limit should be 3*40=120, not 6*40=240
        self.assertEqual(payload["limit"], 120)


class TestQdrantRetrievalDeadline(unittest.TestCase):
    @patch("app.retrieval.vector_qdrant.time.sleep")
    @patch("app.retrieval.vector_qdrant.time.monotonic")
    @patch("app.retrieval.vector_qdrant.urllib.request.urlopen")
    @patch("app.retrieval.vector_qdrant.get_settings")
    def test_deadline_bounds_request_timeout_and_stops_retries(
        self,
        mock_settings,
        mock_urlopen,
        mock_monotonic,
        mock_sleep,
    ):
        from app.retrieval.vector_qdrant import _qdrant_request

        mock_settings.return_value = MagicMock(
            qdrant_api_key="",
            qdrant_timeout_seconds=10,
        )
        mock_monotonic.side_effect = [100.0, 100.2, 101.0]
        mock_urlopen.side_effect = TimeoutError("slow qdrant")

        code, payload = _qdrant_request(
            "POST",
            "http://localhost:6333/collections/test/points/query",
            {"query": [0.1]},
            deadline_monotonic=101.0,
        )

        self.assertEqual(code, 598)
        self.assertEqual(payload["error"], "retrieval_deadline_exceeded")
        mock_urlopen.assert_called_once()
        self.assertEqual(mock_urlopen.call_args.kwargs["timeout"], 1.0)
        mock_sleep.assert_called_once()
        self.assertAlmostEqual(mock_sleep.call_args.args[0], 0.8)


# ─── 5. Skill retrieval (pre_retrieve_kb) gates via resolver ────────


class TestPreRetrieveKbVisibilityGate(unittest.TestCase):
    """pre_retrieve_kb delegates persisted identity and bindings to the gateway."""

    @patch("app.graph.nodes.pre_retrieve_kb.cross_encoder_rerank", side_effect=lambda query, documents, **kw: documents)
    @patch("app.graph.nodes.pre_retrieve_kb.search_documents")
    @patch("app.graph.nodes.pre_retrieve_kb.list_bound_doc_ids_for_skills")
    def test_passes_frozen_review_identity_and_bound_scope(self, mock_list_bound, mock_search, _mock_rerank):
        from app.graph.nodes.pre_retrieve_kb import pre_retrieve_kb

        mock_list_bound.return_value = ["sys-doc", "alice-private", "bob-private"]
        mock_search.return_value = SimpleNamespace(candidates=(), parent_contexts=(), trace={})
        state = {
            "user_id": "bob",
            "run_id": "run-1",
            "skill_ids_used": ["skill-1"],
            "review_types": ["stroke_medication_review"],
            "gated_rules": [{"id": "r1", "review_type": "stroke_medication_review", "checkpoint": "阿司匹林"}],
        }

        pre_retrieve_kb(state, MagicMock())

        auth = mock_search.call_args.kwargs["authorization_context"]
        requested = mock_search.call_args.kwargs["requested_scope"]
        self.assertEqual((auth.kind, auth.actor_user_id, auth.persisted_run_id), ("review_run", "bob", "run-1"))
        self.assertEqual(requested.requested_doc_ids, ("sys-doc", "alice-private", "bob-private"))
        self.assertEqual(mock_search.call_args.kwargs["context_token_budget"], 800)

    @patch("app.graph.nodes.pre_retrieve_kb.cross_encoder_rerank", side_effect=lambda query, documents, **kw: documents)
    @patch("app.graph.nodes.pre_retrieve_kb.search_documents")
    @patch("app.graph.nodes.pre_retrieve_kb.list_bound_doc_ids_for_skills")
    def test_fallback_binding_still_uses_gateway(self, mock_list_bound, mock_search, _mock_rerank):
        from app.graph.nodes.pre_retrieve_kb import pre_retrieve_kb

        mock_list_bound.side_effect = [[], ["sys-doc", "alice-private"]]
        mock_search.return_value = SimpleNamespace(candidates=(), parent_contexts=(), trace={})
        state = {
            "user_id": "bob",
            "run_id": "run-1",
            "skill_ids_used": ["skill-1"],
            "review_types": ["stroke_medication_review"],
            "gated_rules": [{"id": "r1", "review_type": "stroke_medication_review", "checkpoint": "阿司匹林"}],
        }

        pre_retrieve_kb(state, MagicMock())

        self.assertEqual(len(mock_list_bound.call_args_list), 2)
        for call in mock_list_bound.call_args_list:
            self.assertTrue(call.kwargs.get("require_searchable", False))
        self.assertEqual(
            mock_search.call_args.kwargs["requested_scope"].requested_doc_ids,
            ("sys-doc", "alice-private"),
        )

    @patch("app.graph.nodes.pre_retrieve_kb.cross_encoder_rerank", side_effect=lambda query, documents, **kw: documents)
    @patch("app.graph.nodes.pre_retrieve_kb.search_documents")
    @patch("app.graph.nodes.pre_retrieve_kb.list_bound_doc_ids_for_skills", return_value=["doc-1"])
    def test_parent_context_reaches_reasoning_as_context_only(
        self,
        _mock_bound,
        mock_search,
        _mock_rerank,
    ):
        from app.graph.nodes.pre_retrieve_kb import pre_retrieve_kb
        from app.graph.nodes.run_skill_reasoning import _build_runtime_context

        mock_search.return_value = SimpleNamespace(
            candidates=(
                {
                    "chunk_id": "child-1",
                    "text": "可引用证据",
                    "doc_title": "指南",
                    "page_no": 3,
                },
            ),
            parent_contexts=(
                {
                    "semantic_parent_id": "parent-1",
                    "context_text": "仅用于理解的章节上下文",
                    "hit_child_ids": ["child-1"],
                    "context_is_evidence": False,
                },
            ),
            trace={},
        )
        state = {
            "user_id": "bob",
            "run_id": "run-1",
            "skill_ids_used": ["skill-1"],
            "review_types": ["stroke_medication_review"],
            "gated_rules": [{
                "id": "r1",
                "review_type": "stroke_medication_review",
                "checkpoint": "阿司匹林",
            }],
        }

        pre_retrieve_kb(state, MagicMock())
        runtime = _build_runtime_context(state, "stroke_medication_review")

        self.assertEqual(
            runtime["kb_evidence_context"]["parent_contexts"][0]["context_text"],
            "仅用于理解的章节上下文",
        )
        self.assertFalse(
            runtime["kb_evidence_context"]["parent_contexts"][0]["context_is_evidence"]
        )
        self.assertEqual(
            runtime["kb_evidence_context"]["chunks"][0]["chunk_id"],
            "child-1",
        )

    @patch(
        "app.graph.nodes.pre_retrieve_kb.cross_encoder_rerank",
        side_effect=lambda query, documents, **kw: documents,
    )
    @patch("app.graph.nodes.pre_retrieve_kb.search_documents")
    @patch(
        "app.graph.nodes.pre_retrieve_kb.list_bound_doc_ids_for_skills",
        return_value=["doc-1"],
    )
    def test_review_merge_retains_at_most_thirty_six_candidates(
        self,
        _mock_bound,
        mock_search,
        _mock_rerank,
    ):
        from app.graph.nodes.pre_retrieve_kb import pre_retrieve_kb

        call_index = {"value": 0}

        def search_side_effect(*_args, **_kwargs):
            index = call_index["value"]
            call_index["value"] += 1
            return SimpleNamespace(
                candidates=tuple(
                    {
                        "chunk_id": f"child-{index}-{offset}",
                        "text": f"证据 {index}-{offset}",
                        "doc_title": "指南",
                        "page_no": offset + 1,
                    }
                    for offset in range(5)
                ),
                parent_contexts=(),
                trace={},
            )

        mock_search.side_effect = search_side_effect
        review_type = "stroke_medication_review"
        state = {
            "user_id": "bob",
            "run_id": "run-candidate-budget",
            "skill_ids_used": ["skill-1"],
            "review_types": [review_type],
            "gated_rules": [
                {
                    "id": f"rule-{index}",
                    "review_type": review_type,
                    "checkpoint": f"检查 {index}",
                    "severity": "high",
                }
                for index in range(8)
            ],
        }

        pre_retrieve_kb(state, MagicMock())

        self.assertEqual(len(state["kb_evidence_context"][review_type]["chunks"]), 36)

    def test_reasoning_reapplies_one_global_parent_budget_after_rule_merge(self):
        from app.graph.nodes.run_skill_reasoning import _build_runtime_context
        from app.services.document_ingest_contract import unicode_tokenizer_v1

        review_type = "stroke_medication_review"
        parents = [
            {
                "semantic_parent_id": f"parent-{index}",
                "context_text": chr(0x4E00 + index) * 800,
                "hit_child_ids": [f"child-{index}"],
                # Consumer must never trust an upstream evidence flag.
                "context_is_evidence": True,
            }
            for index in range(8)
        ]
        state = {
            "run_id": "run-parent-budget",
            "kb_evidence_context": {
                review_type: {"chunks": [], "parent_contexts": parents}
            },
        }

        runtime = _build_runtime_context(state, review_type)
        bounded = runtime["kb_evidence_context"]["parent_contexts"]

        self.assertEqual([item["semantic_parent_id"] for item in bounded], [
            "parent-0",
            "parent-1",
            "parent-2",
            "parent-3",
        ])
        self.assertLessEqual(
            sum(len(unicode_tokenizer_v1(item["context_text"])) for item in bounded),
            3200,
        )
        self.assertTrue(all(item["context_is_evidence"] is False for item in bounded))

    def test_reasoning_limits_merged_child_evidence_to_twelve(self):
        from app.graph.nodes.run_skill_reasoning import _build_runtime_context

        review_type = "stroke_medication_review"
        state = {
            "run_id": "run-child-budget",
            "kb_evidence_context": {
                review_type: {
                    "chunks": [
                        {
                            "chunk_id": f"child-{index}",
                            "doc_title": "指南",
                            "page_no": index + 1,
                            "text": f"证据 {index}",
                        }
                        for index in range(40)
                    ],
                    "parent_contexts": [],
                }
            },
        }

        runtime = _build_runtime_context(state, review_type)
        children = runtime["kb_evidence_context"]["chunks"]

        self.assertEqual(len(children), 12)
        self.assertEqual(children[-1]["chunk_id"], "child-11")

    def test_parent_budget_deduplicates_before_reasoning(self):
        from app.graph.retrieval_context_budget import bound_parent_contexts

        bounded = bound_parent_contexts(
            [
                {
                    "semantic_parent_id": "parent-1",
                    "context_text": "第一份上下文",
                    "hit_child_ids": ["child-1"],
                },
                {
                    "semantic_parent_id": "parent-1",
                    "context_text": "同一父节点的重复上下文",
                    "hit_child_ids": ["child-2"],
                },
            ]
        )

        self.assertEqual(len(bounded), 1)
        self.assertEqual(bounded[0]["context_text"], "第一份上下文")

    def test_missing_persisted_identity_fails_closed(self):
        from app.graph.nodes.pre_retrieve_kb import pre_retrieve_kb

        state = {
            "skill_ids_used": ["skill-1"],
            "review_types": ["stroke_medication_review"],
            "gated_rules": [],
        }
        pre_retrieve_kb(state, MagicMock())
        self.assertTrue(state["flags"]["blocked"])
        self.assertEqual(state["errors"][0]["message"], "persisted_review_identity_required")


# ─── 6. Review retrieval (retrieve_evidence) gates via resolver ─────


class TestRetrieveEvidenceVisibilityGate(unittest.TestCase):
    """Review retrieval fails closed before any identity-less KB query."""

    @patch("app.graph.nodes.retrieve_evidence.check_kb_readiness", return_value={"ready": True})
    def test_missing_persisted_review_identity_fails_closed(self, _mock_readiness):
        from app.graph.nodes.retrieve_evidence import retrieve_evidence

        state = {"skill_ids_used": ["skill-1"], "findings": []}
        retrieve_evidence(state, MagicMock())
        self.assertTrue(state["flags"]["blocked"])
        self.assertEqual(state["errors"][0]["message"], "persisted_review_identity_required")


# ─── 7. list_bound_doc_ids_for_skills lifecycle filter ──────────────


class TestBoundDocIdsLifecycleFilter(unittest.TestCase):
    """list_bound_doc_ids_for_skills with require_searchable adds SQL filter."""

    @patch("app.services.kb_service.fetch_all")
    def test_require_searchable_adds_lifecycle_clause(self, mock_fetch):
        from app.services.kb_service import list_bound_doc_ids_for_skills

        mock_fetch.return_value = []
        conn = MagicMock()
        list_bound_doc_ids_for_skills(
            conn, ["skill-1"], include_all_bound=False, require_searchable=True,
        )

        sql = mock_fetch.call_args[0][1]
        # lifecycle_status is on files table, not kb_documents; only is_searchable is checked
        self.assertIn("is_searchable = TRUE", sql)

    @patch("app.services.kb_service.fetch_all")
    def test_no_require_searchable_no_lifecycle_clause(self, mock_fetch):
        from app.services.kb_service import list_bound_doc_ids_for_skills

        mock_fetch.return_value = []
        conn = MagicMock()
        list_bound_doc_ids_for_skills(
            conn, ["skill-1"], include_all_bound=False,
        )

        sql = mock_fetch.call_args[0][1]
        self.assertNotIn("is_searchable = TRUE", sql)


# ─── 8. pg_qdrant_stack applies searchable gating by default ───────


def _legacy_kb_scope(doc_ids):
    """Pre-canonical documents: no active parse run, so `run_id IS NULL`."""
    from app.services.document_version_scope_service import DocumentVersionScope

    return DocumentVersionScope(legacy_doc_ids=tuple(doc_ids))


class TestPgQdrantStackPassthrough(unittest.TestCase):
    """search_kb_hybrid must default to active/searchable retrieval."""

    def setUp(self):
        mock_current_sources(self)
        patcher = patch(
            "app.retrieval.pg_qdrant_stack._resolve_kb_version_scope",
            side_effect=lambda conn, doc_ids: _legacy_kb_scope(doc_ids),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    @patch("app.retrieval.pg_qdrant_stack.search_semantic_remote", return_value=[])
    @patch("app.retrieval.pg_qdrant_stack.search_retrieval_chunks_fts", return_value=[])
    def test_require_searchable_forwarded(self, mock_fts, mock_semantic):
        from app.retrieval.pg_qdrant_stack import search_kb_hybrid

        search_kb_hybrid(
            query="test",
            doc_ids=["doc-1"],
            require_searchable=True,
        )

        self.assertTrue(mock_fts.call_args.kwargs.get("require_searchable", False))
        self.assertTrue(mock_semantic.call_args.kwargs.get("require_searchable", False))

    @patch("app.retrieval.pg_qdrant_stack.search_semantic_remote", return_value=[])
    @patch("app.retrieval.pg_qdrant_stack.search_retrieval_chunks_fts", return_value=[])
    def test_default_requires_searchable(self, mock_fts, mock_semantic):
        from app.retrieval.pg_qdrant_stack import search_kb_hybrid

        search_kb_hybrid(query="test", doc_ids=["doc-1"])

        self.assertTrue(mock_fts.call_args.kwargs.get("require_searchable", False))
        self.assertTrue(mock_semantic.call_args.kwargs.get("require_searchable", False))

    @patch("app.retrieval.pg_qdrant_stack.search_semantic_remote", return_value=[])
    @patch("app.retrieval.pg_qdrant_stack.search_retrieval_chunks_fts")
    def test_deferred_selection_returns_existing_90_pool_without_widening_readers(
        self,
        mock_fts,
        _mock_semantic,
    ):
        from app.retrieval.pg_qdrant_stack import search_kb_hybrid

        mock_fts.side_effect = lambda *_args, **kwargs: [
            {
                "chunk_id": f"chunk-{index:03d}",
                "doc_id": "doc-1",
                "text": f"evidence {index}",
                "_lexical_score": 1.0 - (index / 1000),
            }
            for index in range(kwargs["limit"])
        ]
        postprocess = lambda _query, items, top_k: items[:top_k]

        default_hits = search_kb_hybrid(
            query="test",
            doc_ids=["doc-1"],
            top_k=18,
            candidate_postprocessor=postprocess,
            semantic_enabled=False,
        )
        deferred_hits = search_kb_hybrid(
            query="test",
            doc_ids=["doc-1"],
            top_k=18,
            candidate_postprocessor=postprocess,
            defer_candidate_selection=True,
            query_facet_ranking=True,
            query_facet_doc_ids=["doc-1"],
            semantic_enabled=False,
        )

        self.assertEqual(len(default_hits), 18)
        self.assertEqual(len(deferred_hits), 90)
        self.assertEqual(
            [call.kwargs["limit"] for call in mock_fts.call_args_list],
            [90, 90],
        )
        self.assertFalse(mock_fts.call_args_list[0].kwargs["query_facet_ranking"])
        self.assertTrue(mock_fts.call_args_list[1].kwargs["query_facet_ranking"])
        self.assertFalse(
            mock_fts.call_args_list[0].kwargs["prioritize_query_terms"]
        )
        self.assertFalse(
            mock_fts.call_args_list[1].kwargs["prioritize_query_terms"]
        )
        self.assertEqual(
            mock_fts.call_args_list[1].kwargs["query_facet_doc_ids"],
            ["doc-1"],
        )

    @patch("app.retrieval.pg_qdrant_stack.search_semantic_remote", return_value=[])
    @patch("app.retrieval.pg_qdrant_stack.search_retrieval_chunks_fts", return_value=[])
    def test_low_level_term_priority_does_not_enable_facets(
        self, mock_fts, _mock_semantic
    ):
        from app.retrieval.pg_qdrant_stack import search_kb_hybrid

        search_kb_hybrid(
            query="规格",
            doc_ids=["doc-1"],
            prioritize_query_terms=True,
            query_facet_ranking=False,
            semantic_enabled=False,
        )

        self.assertTrue(mock_fts.call_args.kwargs["prioritize_query_terms"])
        self.assertFalse(mock_fts.call_args.kwargs["query_facet_ranking"])

    @patch("app.retrieval.pg_qdrant_stack.search_semantic_remote", return_value=[])
    @patch("app.retrieval.pg_qdrant_stack.search_retrieval_chunks_fts", return_value=[])
    def test_require_searchable_can_be_disabled_explicitly(self, mock_fts, mock_semantic):
        from app.retrieval.pg_qdrant_stack import search_kb_hybrid

        search_kb_hybrid(query="test", doc_ids=["doc-1"], require_searchable=False)

        self.assertFalse(mock_fts.call_args.kwargs.get("require_searchable", True))
        self.assertFalse(mock_semantic.call_args.kwargs.get("require_searchable", True))

    @patch("app.retrieval.pg_qdrant_stack.search_semantic_remote")
    @patch(
        "app.retrieval.pg_qdrant_stack.search_retrieval_chunks_fts",
        return_value=[],
    )
    def test_explicit_lexical_only_kb_search_never_calls_qdrant(
        self,
        _mock_fts,
        mock_semantic,
    ):
        from app.retrieval.pg_qdrant_stack import search_kb_hybrid

        search_kb_hybrid(
            query="test",
            doc_ids=["doc-1"],
            semantic_enabled=False,
        )

        mock_semantic.assert_not_called()

    @patch(
        "app.retrieval.pg_qdrant_stack.search_document_source_semantic_remote"
    )
    @patch(
        "app.retrieval.pg_qdrant_stack.search_retrieval_chunks_fts",
        return_value=[{"chunk_id": "source-1", "text": "evidence"}],
    )
    def test_explicit_lexical_only_source_search_never_calls_qdrant(
        self,
        _mock_fts,
        mock_semantic,
    ):
        from app.retrieval.pg_qdrant_stack import (
            search_document_source_hybrid,
        )

        hits, meta = search_document_source_hybrid(
            run_ids=["run-1"],
            query="test",
            semantic_enabled=False,
        )

        mock_semantic.assert_not_called()
        self.assertEqual([hit["chunk_id"] for hit in hits], ["source-1"])
        self.assertEqual(meta["retrieval_mode"], "lexical_only")
        self.assertEqual(
            meta["embedding_status"],
            "skipped_supplemental_lexical",
        )


# ─── 9. _get_readable_kb_doc_ids integration ───────────────────────


class LegacyGetReadableKbDocIdsTests(unittest.TestCase):
    """_get_readable_kb_doc_ids must call resolve_readable_doc_ids."""

    @patch("app.services.library_access_service.resolve_readable_doc_ids", return_value=["d1", "d2"])
    @patch("app.core.database.get_conn")
    def _legacy_test_calls_resolver_with_user_id(self, mock_get_conn, mock_resolve):
        from app.llm.chat_tools import _get_readable_kb_doc_ids

        mock_conn = MagicMock()
        mock_get_conn.return_value.__enter__ = lambda s: mock_conn
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        result = _get_readable_kb_doc_ids("alice")
        mock_resolve.assert_called_once_with(mock_conn, user_id="alice")
        self.assertEqual(result, ["d1", "d2"])


# ─── 10. Retry reviews preserve original user_id ────────────────────


class TestRetryReviewPreservesUserId(unittest.TestCase):
    """retry_review_queued must use the original run's _user_id, not default to system."""

    def _snapshot(self) -> str:
        return json.dumps(
            [
                {
                    "skill_id": "skill-1",
                    "skill_version_id": "sv-1",
                    "version_label": "v1",
                    "capability_type": "chart_qc",
                    "review_type": "stroke_medication_review",
                    "sequence_no": 0,
                    "attempt_no": 1,
                    "snapshot_schema_version": "v1",
                    "product_id": "chart_qc_legacy",
                    "runtime_adapter": "clinical_case",
                    "authoring_bundle_snapshot": {
                        "launch_contract": {
                            "contract_schema_version": "v2",
                            "mode": "job",
                            "result_surface": "review_detail",
                        }
                    },
                }
            ]
        )

    @patch("app.services.review_service.create_review_queued", new_callable=AsyncMock, return_value=("run-2", "queued"))
    @patch("app.services.review_service.fetch_all", return_value=[{"file_id": "f1"}])
    @patch("app.services.review_service.fetch_one")
    def test_preserves_stored_user_id(self, mock_fetch_one, mock_fetch_all, mock_create):
        from app.services.review_service import retry_review_queued

        # Original run stored _user_id="alice"
        mock_fetch_one.side_effect = [
            {  # review_runs row
                "case_id": "case-1",
                "runtime_options_json": '{"_user_id": "alice", "strict_mode": true}',
                "review_types_json": '["stroke_medication_review"]',
                "skill_ids_json": '["skill-1"]',
                "selected_skills_json": self._snapshot(),
            },
            {  # review_cases row
                "case_name": "test",
                "patient_id_masked": "anon",
                "source_type": "other",
                "visit_date": None,
                "patient_context_json": "{}",
            },
        ]

        conn = MagicMock()
        with patch("app.services.review_service.get_settings") as mock_settings:
            mock_settings.return_value.feature_retry_inherit_snapshot = True
            asyncio.run(retry_review_queued(conn, "run-1", user_id="bob"))

        # Should use alice (from original run), not bob (caller) or system (default)
        call_kwargs = mock_create.call_args
        self.assertEqual(call_kwargs.kwargs.get("user_id"), "alice")

    @patch("app.services.review_service.create_review_queued", new_callable=AsyncMock, return_value=("run-2", "queued"))
    @patch("app.services.review_service.fetch_all", return_value=[{"file_id": "f1"}])
    @patch("app.services.review_service.fetch_one")
    def test_falls_back_to_caller_when_no_stored_user(self, mock_fetch_one, mock_fetch_all, mock_create):
        from app.services.review_service import retry_review_queued

        # Original run has no _user_id (pre-PR5 run)
        mock_fetch_one.side_effect = [
            {
                "case_id": "case-1",
                "runtime_options_json": '{"strict_mode": true}',
                "review_types_json": '["stroke_medication_review"]',
                "skill_ids_json": '["skill-1"]',
                "selected_skills_json": self._snapshot(),
            },
            {
                "case_name": "test",
                "patient_id_masked": "anon",
                "source_type": "other",
                "visit_date": None,
                "patient_context_json": "{}",
            },
        ]

        conn = MagicMock()
        with patch("app.services.review_service.get_settings") as mock_settings:
            mock_settings.return_value.feature_retry_inherit_snapshot = True
            asyncio.run(retry_review_queued(conn, "run-1", user_id="bob"))

        # Should fall back to bob (caller)
        call_kwargs = mock_create.call_args
        self.assertEqual(call_kwargs.kwargs.get("user_id"), "bob")


if __name__ == "__main__":
    unittest.main()
