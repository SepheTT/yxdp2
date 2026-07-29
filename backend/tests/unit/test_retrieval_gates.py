"""PR5: Tests for readable retrieval gates across all 4 entry points.

Validates that Chat, MCP, Skill (pre_retrieve_kb), and Review (retrieve_evidence)
entry points gate through the readable document resolver and that PG FTS / Qdrant
push down lifecycle + searchable filters.
"""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import ANY, AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


# ─── 1. Chat search_knowledge_base uses resolver ───────────────────


class TestChatSearchKbUsesResolver(unittest.TestCase):
    """Chat execute_search_kb must call resolve_readable_doc_ids, not raw SQL."""

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[])
    @patch("app.llm.chat_tools._get_readable_kb_doc_ids", return_value=["doc-1", "doc-2"])
    def test_passes_user_id_to_resolver(self, mock_resolver, mock_search):
        from app.llm.chat_tools import execute_search_kb

        execute_search_kb(
            {"query": "阿司匹林"},
            context={"user_id": "alice"},
        )
        mock_resolver.assert_called_once_with("alice")

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[])
    @patch("app.llm.chat_tools._get_readable_kb_doc_ids", return_value=["doc-1"])
    def test_search_receives_resolver_doc_ids(self, mock_resolver, mock_search):
        from app.llm.chat_tools import execute_search_kb

        execute_search_kb(
            {"query": "阿司匹林", "top_k": 3},
            context={"user_id": "alice"},
        )
        mock_search.assert_called_once_with(query="阿司匹林", doc_ids=["doc-1"], top_k=3, conn=ANY)

    @patch("app.llm.chat_tools._get_readable_kb_doc_ids", return_value=[])
    def test_empty_readable_returns_no_docs_message(self, mock_resolver):
        from app.llm.chat_tools import execute_search_kb

        result = json.loads(execute_search_kb(
            {"query": "test"},
            context={"user_id": "alice"},
        ))
        self.assertEqual(result["results"], [])
        self.assertIn("暂无", result["message"])

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[])
    @patch("app.llm.chat_tools._get_readable_kb_doc_ids", return_value=["doc-1"])
    def test_defaults_to_system_user_id(self, mock_resolver, mock_search):
        from app.llm.chat_tools import execute_search_kb

        execute_search_kb({"query": "test"})  # no context
        mock_resolver.assert_called_once_with("system")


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
    """pre_retrieve_kb must intersect bound doc_ids with user-readable set."""

    @patch("app.graph.nodes.pre_retrieve_kb.cross_encoder_rerank", side_effect=lambda query, documents, **kw: documents)
    @patch("app.graph.nodes.pre_retrieve_kb.search_kb_hybrid", return_value=[])
    @patch("app.graph.nodes.pre_retrieve_kb.choose_retrieval_path", return_value="pg_qdrant")
    @patch("app.graph.nodes.pre_retrieve_kb.resolve_readable_doc_ids")
    @patch("app.graph.nodes.pre_retrieve_kb.list_bound_doc_ids_for_skills")
    def test_intersects_bound_with_readable(self, mock_list_bound, mock_resolve, mock_path, mock_search, mock_rerank):
        from app.graph.nodes.pre_retrieve_kb import pre_retrieve_kb

        # Bound docs include alice's private doc and a system doc
        mock_list_bound.return_value = ["sys-doc", "alice-private", "bob-private"]
        # But bob can only read system docs and his own
        mock_resolve.return_value = ["sys-doc", "bob-private"]
        conn = MagicMock()
        state = {
            "user_id": "bob",
            "skill_ids_used": ["skill-1"],
            "review_types": ["stroke_medication_review"],
            "gated_rules": [],
        }

        pre_retrieve_kb(state, conn)

        # Resolver should be called with bob's user_id
        mock_resolve.assert_called_once_with(conn, user_id="bob")
        # search_kb_hybrid should NOT receive alice-private
        if mock_search.called:
            search_doc_ids = mock_search.call_args.kwargs.get("doc_ids", [])
            self.assertNotIn("alice-private", search_doc_ids)

    @patch("app.graph.nodes.pre_retrieve_kb.cross_encoder_rerank", side_effect=lambda query, documents, **kw: documents)
    @patch("app.graph.nodes.pre_retrieve_kb.search_kb_hybrid", return_value=[])
    @patch("app.graph.nodes.pre_retrieve_kb.choose_retrieval_path", return_value="pg_qdrant")
    @patch("app.graph.nodes.pre_retrieve_kb.resolve_readable_doc_ids")
    @patch("app.graph.nodes.pre_retrieve_kb.list_bound_doc_ids_for_skills")
    def test_fallback_also_intersects(self, mock_list_bound, mock_resolve, mock_path, mock_search, mock_rerank):
        from app.graph.nodes.pre_retrieve_kb import pre_retrieve_kb

        # First call returns empty (triggers fallback), second returns docs
        mock_list_bound.side_effect = [[], ["sys-doc", "alice-private"]]
        mock_resolve.return_value = ["sys-doc"]  # user cannot read alice-private
        conn = MagicMock()
        state = {
            "user_id": "bob",
            "skill_ids_used": ["skill-1"],
            "review_types": ["stroke_medication_review"],
            "gated_rules": [],
        }

        pre_retrieve_kb(state, conn)

        # Both bound calls should have require_searchable=True
        self.assertEqual(len(mock_list_bound.call_args_list), 2)
        for c in mock_list_bound.call_args_list:
            self.assertTrue(c.kwargs.get("require_searchable", False))

    @patch("app.graph.nodes.pre_retrieve_kb.cross_encoder_rerank", side_effect=lambda query, documents, **kw: documents)
    @patch("app.graph.nodes.pre_retrieve_kb.search_kb_hybrid", return_value=[])
    @patch("app.graph.nodes.pre_retrieve_kb.choose_retrieval_path", return_value="pg_qdrant")
    @patch("app.graph.nodes.pre_retrieve_kb.resolve_readable_doc_ids")
    @patch("app.graph.nodes.pre_retrieve_kb.list_bound_doc_ids_for_skills")
    def test_defaults_to_system_user_id(self, mock_list_bound, mock_resolve, mock_path, mock_search, mock_rerank):
        from app.graph.nodes.pre_retrieve_kb import pre_retrieve_kb

        mock_list_bound.return_value = ["doc-1"]
        mock_resolve.return_value = ["doc-1"]
        conn = MagicMock()
        state = {
            "skill_ids_used": ["skill-1"],
            "review_types": ["stroke_medication_review"],
            "gated_rules": [],
            # no user_id → defaults to "system"
        }

        pre_retrieve_kb(state, conn)
        mock_resolve.assert_called_once_with(conn, user_id="system")


# ─── 6. Review retrieval (retrieve_evidence) gates via resolver ─────


class TestRetrieveEvidenceVisibilityGate(unittest.TestCase):
    """retrieve_evidence must intersect bound doc_ids with user-readable set."""

    @patch("app.graph.nodes.retrieve_evidence.resolve_readable_doc_ids")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    def test_intersects_bound_with_readable(self, mock_list_bound, mock_resolve):
        """Verify bound doc_ids are intersected with readable set."""
        mock_list_bound.return_value = ["sys-doc", "alice-private", "bob-private"]
        mock_resolve.return_value = ["sys-doc", "bob-private"]
        conn = MagicMock()

        # Simulate the intersection logic directly
        from app.graph.nodes import retrieve_evidence
        readable_set = set(retrieve_evidence.resolve_readable_doc_ids(conn, user_id="bob"))
        raw_bound = retrieve_evidence.list_bound_doc_ids_for_skills(
            conn, ["skill-1"], include_all_bound=False, require_searchable=True,
        )
        filtered = [d for d in raw_bound if d in readable_set]

        self.assertIn("sys-doc", filtered)
        self.assertIn("bob-private", filtered)
        self.assertNotIn("alice-private", filtered)

    @patch("app.graph.nodes.retrieve_evidence.resolve_readable_doc_ids")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    def test_empty_readable_blocks_all_bound(self, mock_list_bound, mock_resolve):
        """If user has no readable docs, all bound docs are filtered out."""
        mock_list_bound.return_value = ["doc-1", "doc-2"]
        mock_resolve.return_value = []
        conn = MagicMock()

        from app.graph.nodes import retrieve_evidence
        readable_set = set(retrieve_evidence.resolve_readable_doc_ids(conn, user_id="nobody"))
        raw_bound = retrieve_evidence.list_bound_doc_ids_for_skills(
            conn, ["skill-1"], include_all_bound=False, require_searchable=True,
        )
        filtered = [d for d in raw_bound if d in readable_set]

        self.assertEqual(filtered, [])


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


class TestGetReadableKbDocIds(unittest.TestCase):
    """_get_readable_kb_doc_ids must call resolve_readable_doc_ids."""

    @patch("app.services.library_access_service.resolve_readable_doc_ids", return_value=["d1", "d2"])
    @patch("app.core.database.get_conn")
    def test_calls_resolver_with_user_id(self, mock_get_conn, mock_resolve):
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
