"""PR7: LinearRAG unit tests (T-L1 ~ T-L12 + T-R5)."""
from __future__ import annotations
from tests.support.document_source_qualification import mock_current_sources

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch, call

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _mock_conn_cm(conn: MagicMock | None = None) -> MagicMock:
    """Return a context manager mock compatible with get_conn()."""
    ctx = MagicMock()
    ctx.__enter__.return_value = conn or MagicMock()
    ctx.__exit__.return_value = False
    return ctx


# PR13: Query that passes the router gate (has DRUG entity + relation keyword)
_ROUTER_PASSTHROUGH_QUERY = "阿司匹林的禁忌"


class TestRuleBasedNER(unittest.TestCase):
    """T-L1: _rule_based_ner extracts drugs/diseases/lab items."""

    def test_drug_chinese(self) -> None:
        from app.retrieval.linearrag.medical_ner import _rule_based_ner

        entities = _rule_based_ner("患者服用阿莫西林胶囊和布洛芬片")
        types = {e.type for e in entities}
        texts = {e.text for e in entities}
        self.assertIn("DRUG", types)
        # Regex may capture preceding CJK chars; verify suffix match
        self.assertTrue(any("胶囊" in t for t in texts), f"No 胶囊 drug found in {texts}")
        self.assertTrue(any("布洛芬片" in t for t in texts), f"No 布洛芬片 found in {texts}")

    def test_drug_english(self) -> None:
        from app.retrieval.linearrag.medical_ner import _rule_based_ner

        entities = _rule_based_ner("Take aspirin and metformin daily")
        texts = {e.text.lower() for e in entities}
        self.assertTrue(any("aspirin" in t for t in texts))

    def test_disease(self) -> None:
        from app.retrieval.linearrag.medical_ner import _rule_based_ner

        entities = _rule_based_ner("诊断为冠心病和高血压病")
        types = {e.type for e in entities}
        self.assertIn("DISEASE", types)
        # Verify disease entities contain expected suffixes
        texts = {e.text for e in entities}
        self.assertTrue(any("心病" in t for t in texts), f"No 心病 found in {texts}")
        self.assertTrue(any("血压病" in t for t in texts), f"No 血压病 found in {texts}")

    def test_lab(self) -> None:
        from app.retrieval.linearrag.medical_ner import _rule_based_ner

        entities = _rule_based_ner("ALT 45 U/L, Cr 120 umol/L, HbA1c 7.2%")
        types = {e.type for e in entities}
        self.assertIn("LAB", types)
        texts = {e.text for e in entities}
        self.assertTrue(any("ALT" in t for t in texts))
        self.assertTrue(any("Cr" in t for t in texts))
        self.assertTrue(any("HbA1c" in t for t in texts))

    def test_procedure(self) -> None:
        from app.retrieval.linearrag.medical_ner import _rule_based_ner

        entities = _rule_based_ner("行冠脉支架植入术后PCI")
        types = {e.type for e in entities}
        self.assertIn("PROCEDURE", types)


class TestExtractEntitiesNoSpacy(unittest.TestCase):
    """T-L2: extract_entities works without spaCy (rule-based fallback)."""

    def test_fallback_without_spacy(self) -> None:
        import app.retrieval.linearrag.medical_ner as ner_mod

        # Force spaCy to be unavailable
        original_nlp = ner_mod._spacy_nlp
        original_loaded = ner_mod._spacy_loaded
        ner_mod._spacy_nlp = None
        ner_mod._spacy_loaded = True
        try:
            entities = ner_mod.extract_entities("患者服用阿司匹林片治疗冠心病")
            self.assertTrue(len(entities) > 0)
            types = {e.type for e in entities}
            self.assertTrue(types.intersection({"DRUG", "DISEASE"}))
        finally:
            ner_mod._spacy_nlp = original_nlp
            ner_mod._spacy_loaded = original_loaded


class TestBuildTrigraphEmpty(unittest.TestCase):
    """T-L3: build_trigraph_for_document with empty document."""

    @patch("app.retrieval.linearrag.trigraph_builder.fetch_all", return_value=[])
    @patch("app.retrieval.linearrag.trigraph_builder.execute")
    def test_empty_doc(self, mock_execute: MagicMock, mock_fetch: MagicMock) -> None:
        from app.retrieval.linearrag.trigraph_builder import build_trigraph_for_document

        conn = MagicMock()
        result = build_trigraph_for_document(conn, doc_id="doc-empty")
        self.assertEqual(result["entities"], 0)
        self.assertEqual(result["contain_edges"], 0)
        self.assertEqual(result["mention_edges"], 0)


class TestBuildTrigraphWithChunks(unittest.TestCase):
    """T-L4: build_trigraph_for_document with real chunks."""

    @patch("app.retrieval.linearrag.trigraph_builder.execute")
    @patch("app.retrieval.linearrag.trigraph_builder.fetch_all")
    def test_with_chunks(self, mock_fetch: MagicMock, mock_execute: MagicMock) -> None:
        from app.retrieval.linearrag.trigraph_builder import build_trigraph_for_document

        mock_fetch.return_value = [
            {"kb_chunk_id": "c1", "chunk_text": "患者服用阿司匹林片治疗冠心病。血肌酐正常。", "chunk_order": 0},
            {"kb_chunk_id": "c2", "chunk_text": "ALT升高需调整阿莫西林胶囊剂量", "chunk_order": 1},
        ]

        conn = MagicMock()
        result = build_trigraph_for_document(conn, doc_id="doc-1")
        self.assertGreater(result["entities"], 0)
        self.assertGreater(result["contain_edges"], 0)


class TestActivateEntitiesEmpty(unittest.TestCase):
    """T-L5: activate_entities with empty query returns ({}, None)."""

    def test_empty_query(self) -> None:
        from app.retrieval.linearrag.entity_activation import activate_entities

        conn = MagicMock()
        result, embed_status = activate_entities(conn, query="", doc_ids=["d1"])
        self.assertEqual(result, {})
        self.assertIsNone(embed_status)

    def test_empty_doc_ids(self) -> None:
        from app.retrieval.linearrag.entity_activation import activate_entities

        conn = MagicMock()
        result, embed_status = activate_entities(conn, query="aspirin", doc_ids=[])
        self.assertEqual(result, {})
        self.assertIsNone(embed_status)


class TestRetrievePassagesEmpty(unittest.TestCase):
    """T-L6: retrieve_passages with empty activation returns []."""

    def test_empty_activation(self) -> None:
        from app.retrieval.linearrag.passage_retrieval import retrieve_passages

        conn = MagicMock()
        result = retrieve_passages(conn, activated_entities={}, doc_ids=["d1"])
        self.assertEqual(result, [])

    def test_empty_doc_ids(self) -> None:
        from app.retrieval.linearrag.passage_retrieval import retrieve_passages

        conn = MagicMock()
        result = retrieve_passages(conn, activated_entities={"e1": 1.0}, doc_ids=[])
        self.assertEqual(result, [])


class TestFlagOffUsesHybrid(unittest.TestCase):
    """T-L7: retrieve_evidence consumes the gateway's provider decision."""

    @patch("app.graph.nodes.retrieve_evidence.llm_rerank_evidence")
    @patch("app.graph.nodes.retrieve_evidence.search_documents")
    @patch("app.graph.nodes.retrieve_evidence.search_case_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    @patch("app.graph.nodes.retrieve_evidence.check_kb_readiness")
    @patch("app.graph.nodes.retrieve_evidence.index_case_chunks")
    @patch("app.graph.nodes.retrieve_evidence.get_settings")
    def test_hybrid_gateway_trace_is_not_reported_as_linearrag(
        self,
        mock_settings: MagicMock,
        mock_index: MagicMock,
        mock_check_kb: MagicMock,
        mock_bound_docs: MagicMock,
        mock_case: MagicMock,
        mock_gateway: MagicMock,
        mock_rerank: MagicMock,
    ) -> None:
        from types import SimpleNamespace
        from app.graph.nodes.retrieve_evidence import retrieve_evidence

        mock_settings.return_value = SimpleNamespace(
            vector_backend="qdrant", feature_linearrag=False,
        )
        mock_check_kb.return_value = {"ready": True, "reason": "ok", "detail": "ready"}
        mock_bound_docs.side_effect = lambda conn, skill_ids, **kwargs: ["doc-kb-1"]
        mock_case.return_value = []
        mock_gateway.return_value = SimpleNamespace(
            candidates=({'doc_id': 'd1',
                "chunk_id": "kb-1", "source_scope": "kb", "doc_title": "KB Doc",
                "page_no": 1, "paragraph_id": "p1", "text": "阿司匹林用法",
                "retrieval_score": 0.8,
            },),
            parent_contexts=(),
            trace={"provider": {"provider": "hybrid", "fallback_reason": None}},
            receipt={},
        )
        mock_rerank.return_value = (
            {"selected_chunk_ids": ["kb-1"], "rationale": "ok"},
            {"task": "rerank"},
        )

        state = {
            "run_id": "run-1", "user_id": "u1", "chunks": [], "skill_ids_used": ["s1"],
            "runtime_options": {}, "warnings": [], "errors": [],
            "flags": {"blocked": False, "insufficient_info": False},
            "findings": [{
                "finding_id": "f-1", "finding_type": "issue",
                "review_type": "test_review",
                "trigger_conditions": {"target_medications": ["阿司匹林"], "title": "test"},
                "evidence_queries": ["阿司匹林"],
            }],
        }
        out = retrieve_evidence(state, MagicMock())

        mock_gateway.assert_called()
        # trace_entry should show linearrag_used=False
        trace = (out.get("retrieval_trace") or [{}])[0]
        self.assertFalse(trace.get("linearrag_used", True))


class TestFallbackScenarios(unittest.TestCase):
    """T-L8: Three degradation scenarios fall back to search_kb_hybrid."""
    def setUp(self):
        mock_current_sources(self)


    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[{'doc_id': 'd1', "chunk_id": "fallback"}])
    def test_no_activated_entities(self, mock_hybrid: MagicMock) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        with patch("app.core.database.get_conn", return_value=_mock_conn_cm()), \
             patch("app.retrieval.linearrag.entity_activation.activate_entities", return_value=({}, None)):
            hits, meta = search_kb_linearrag_with_meta(query=_ROUTER_PASSTHROUGH_QUERY, doc_ids=["d1"])
            self.assertEqual(meta["fallback_reason"], "no_activated_entities")
            self.assertEqual(mock_hybrid.call_count, 2)
            self.assertFalse(mock_hybrid.call_args_list[0].kwargs["semantic_enabled"])
            self.assertTrue(mock_hybrid.call_args_list[1].kwargs["semantic_enabled"])

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[{'doc_id': 'd1', "chunk_id": "fallback"}])
    def test_empty_passages(self, mock_hybrid: MagicMock) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        with patch("app.core.database.get_conn", return_value=_mock_conn_cm()), \
             patch("app.retrieval.linearrag.entity_activation.activate_entities", return_value=({"e1": 1.0}, None)), \
             patch("app.retrieval.linearrag.passage_retrieval.retrieve_passages", return_value=[]):
            hits, meta = search_kb_linearrag_with_meta(query=_ROUTER_PASSTHROUGH_QUERY, doc_ids=["d1"])
            self.assertEqual(meta["fallback_reason"], "empty_passages")
            self.assertEqual(mock_hybrid.call_count, 2)
            self.assertFalse(mock_hybrid.call_args_list[0].kwargs["semantic_enabled"])
            self.assertTrue(mock_hybrid.call_args_list[1].kwargs["semantic_enabled"])

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[{'doc_id': 'd1', "chunk_id": "fallback"}])
    def test_activation_exception(self, mock_hybrid: MagicMock) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        with patch("app.core.database.get_conn", return_value=_mock_conn_cm()), \
             patch("app.retrieval.linearrag.entity_activation.activate_entities", side_effect=RuntimeError("boom")):
            hits, meta = search_kb_linearrag_with_meta(query=_ROUTER_PASSTHROUGH_QUERY, doc_ids=["d1"])
            self.assertEqual(meta["fallback_reason"], "activation_error")
            self.assertEqual(mock_hybrid.call_count, 2)
            self.assertFalse(mock_hybrid.call_args_list[0].kwargs["semantic_enabled"])
            self.assertTrue(mock_hybrid.call_args_list[1].kwargs["semantic_enabled"])


def _legacy_scope(doc_ids: list[str]):
    """A pre-canonical document set: no active parse run, so `run_id IS NULL`."""
    from app.services.document_version_scope_service import DocumentVersionScope

    return DocumentVersionScope(legacy_doc_ids=tuple(doc_ids))


class TestEmbeddingHardTimeout(unittest.TestCase):
    """Probe: verify 2s timeout is passed to httpx and returns "timeout" status."""

    @patch("app.retrieval.linearrag.entity_activation.fetch_all")
    def test_httpx_timeout_returns_timeout_status(self, mock_fetch: MagicMock) -> None:
        import httpx as _httpx

        # Mock: fetch_all returns candidate entities for semantic fallback
        mock_fetch.return_value = [{"entity_id": "e1", "entity_text": "aspirin"}]

        # Simulate httpx raising ReadTimeout — this is what happens when the
        # socket-level timeout fires. embed_texts re-raises it because an
        # explicit timeout= was passed by _semantic_activation.
        with patch("app.llm.embedding.httpx.post", side_effect=_httpx.ReadTimeout("read timed out")), \
             patch("app.llm.embedding.get_settings") as mock_settings:
            mock_settings.return_value = MagicMock(
                embedding_model_name="test", embedding_api_key="key",
                llm_api_key="key", embedding_api_base="http://localhost",
                llm_api_base="http://localhost", embedding_dim=256,
            )

            from app.retrieval.linearrag.entity_activation import _semantic_activation

            activated: dict[str, float] = {}
            # The version scope is resolved once by activate_entities and passed
            # down; here it is supplied directly so this test stays focused on
            # the embedding timeout contract.
            status = _semantic_activation(
                MagicMock(),
                query="aspirin",
                doc_ids=["d1"],
                activated=activated,
                scope=_legacy_scope(["d1"]),
            )

            self.assertEqual(status, "timeout")
            self.assertEqual(activated, {})  # no entities activated

    @patch("app.retrieval.linearrag.entity_activation.fetch_all")
    def test_embed_texts_receives_2s_timeout(self, mock_fetch: MagicMock) -> None:
        """Verify embed_texts is called with timeout=2.0, not the global default."""
        mock_fetch.return_value = [{"entity_id": "e1", "entity_text": "aspirin"}]

        with patch("app.llm.embedding.embed_texts", wraps=lambda texts, **kw: kw) as mock_embed:
            # We need to actually intercept the call to check kwargs.
            # Use a side_effect that records the timeout arg.
            call_kwargs: dict = {}

            def _capture_embed(texts, **kwargs):
                call_kwargs.update(kwargs)
                return [[0.1] * 256 for _ in texts]

            with patch("app.llm.embedding.embed_texts", side_effect=_capture_embed):
                from app.retrieval.linearrag.entity_activation import _semantic_activation
                activated: dict[str, float] = {}
                _semantic_activation(
                    MagicMock(),
                    query="aspirin",
                    doc_ids=["d1"],
                    activated=activated,
                    scope=_legacy_scope(["d1"]),
                )
                self.assertEqual(call_kwargs.get("timeout"), 2.0)


class TestEmbeddingRealNetworkTimeout(unittest.TestCase):
    """Verify that httpx.ConnectTimeout from embed_texts propagates correctly.

    Pure mock — no external network dependency. Patches embed_texts to raise
    httpx.ConnectTimeout, then asserts _semantic_activation returns "timeout".
    """

    @patch("app.retrieval.linearrag.entity_activation.fetch_all")
    @patch("app.llm.embedding.embed_texts")
    def test_connect_timeout_returns_timeout_status(self, mock_embed: MagicMock, mock_fetch: MagicMock) -> None:
        import httpx

        mock_fetch.return_value = [{"entity_id": "e1", "entity_text": "aspirin"}]
        mock_embed.side_effect = httpx.ConnectTimeout("connect timeout")

        from app.retrieval.linearrag.entity_activation import _semantic_activation

        activated: dict[str, float] = {}
        status = _semantic_activation(
            MagicMock(), query="aspirin", doc_ids=["d1"], activated=activated,
            scope=_legacy_scope(["d1"]),
        )

        self.assertEqual(status, "timeout")
        self.assertEqual(activated, {})
        mock_embed.assert_called_once()


class TestOutputFieldCompatibility(unittest.TestCase):
    """T-L9: Output fields are compatible with search_kb_hybrid format."""
    def setUp(self):
        mock_current_sources(self)


    REQUIRED_FIELDS = {
        "chunk_id", "text", "doc_id", "doc_title", "doc_version",
        "page_no", "paragraph_id", "source_scope", "retrieval_score",
    }

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid")
    def test_linearrag_output_fields(self, mock_hybrid: MagicMock) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        mock_hit = {
            "chunk_id": "c1", "text": "test text", "doc_id": "d1",
            "doc_title": "Test Doc", "doc_version": "v1",
            "page_no": 1, "paragraph_id": "p1",
            "source_scope": "kb", "retrieval_score": 0.9,
            "_lexical_score": 0.0, "_semantic_score": 0.0,
        }

        with patch("app.core.database.get_conn", return_value=_mock_conn_cm()), \
             patch("app.retrieval.linearrag.entity_activation.activate_entities", return_value=({"e1": 1.0}, None)), \
             patch("app.retrieval.linearrag.passage_retrieval.retrieve_passages", return_value=[mock_hit]):
            hits, meta = search_kb_linearrag_with_meta(query=_ROUTER_PASSTHROUGH_QUERY, doc_ids=["d1"])
            self.assertIsNone(meta["fallback_reason"])
            self.assertEqual(len(hits), 1)
            for field in self.REQUIRED_FIELDS:
                self.assertIn(field, hits[0], f"Missing field: {field}")


class TestMedicalGraphLexicalSafetyNet(unittest.TestCase):
    def setUp(self):
        mock_current_sources(self)

    def test_successful_medical_graph_merges_precomputed_lexical_baseline(self) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        graph_hit = {'doc_id': 'd1',
            "chunk_id": "graph-spec",
            "text": "奥美拉唑规格20mg。",
            "retrieval_score": 0.9,
        }
        lexical_hit = {'doc_id': 'd1',
            "chunk_id": "lexical-indication",
            "text": "奥美拉唑适应症包括胃溃疡。",
            "retrieval_score": 0.8,
        }
        with patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid",
            return_value=[lexical_hit],
        ) as hybrid, patch(
            "app.retrieval.linearrag.entity_activation.activate_entities",
            return_value=({"entity-1": 1.0}, None),
        ), patch(
            "app.retrieval.linearrag.passage_retrieval.retrieve_passages",
            return_value=[graph_hit],
        ), patch(
            "app.retrieval.pg_qdrant_stack.enrich_kb_search_hits",
            return_value=[graph_hit],
        ):
            hits, meta = search_kb_linearrag_with_meta(
                query="奥美拉唑的适应症",
                doc_ids=["d1"],
                top_k=18,
                conn=MagicMock(),
                resolved_scope=_legacy_scope(["d1"]),
                prioritize_query_terms=True,
                query_facet_ranking=True,
            )

        self.assertEqual(
            {item["chunk_id"] for item in hits},
            {"graph-spec", "lexical-indication"},
        )
        self.assertEqual(hybrid.call_count, 1)
        self.assertFalse(hybrid.call_args.kwargs["semantic_enabled"])
        self.assertIsNotNone(hybrid.call_args.kwargs["candidate_postprocessor"])
        self.assertEqual(meta["medical_graph_hit_count"], 1)
        self.assertEqual(meta["lexical_safety_net_count"], 1)
        self.assertTrue(meta["graph_lexical_merged"])
        self.assertEqual(meta["merged_candidate_count"], 2)

    def test_medical_graph_merge_deduplicates_and_keeps_top_k(self) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        graph_hits = [
            {'doc_id': 'd1', "chunk_id": "shared", "text": "graph", "retrieval_score": 0.9},
            {'doc_id': 'd1', "chunk_id": "graph-only", "text": "graph", "retrieval_score": 0.8},
        ]
        lexical_hits = [
            {'doc_id': 'd1', "chunk_id": "shared", "text": "lexical", "retrieval_score": 0.7},
            {'doc_id': 'd1', "chunk_id": "lexical-only", "text": "lexical", "retrieval_score": 0.6},
        ]
        with patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid",
            return_value=lexical_hits,
        ), patch(
            "app.retrieval.linearrag.entity_activation.activate_entities",
            return_value=({"entity-1": 1.0}, None),
        ), patch(
            "app.retrieval.linearrag.passage_retrieval.retrieve_passages",
            return_value=graph_hits,
        ), patch(
            "app.retrieval.pg_qdrant_stack.enrich_kb_search_hits",
            return_value=graph_hits,
        ):
            hits, meta = search_kb_linearrag_with_meta(
                query="奥美拉唑的适应症",
                doc_ids=["d1"],
                top_k=2,
                conn=MagicMock(),
                resolved_scope=_legacy_scope(["d1"]),
            )

        self.assertEqual(len(hits), 2)
        self.assertEqual(len({item["chunk_id"] for item in hits}), 2)
        self.assertEqual(meta["merged_candidate_count"], 2)


class TestSavepointIsolation(unittest.TestCase):
    """T-L10: Trigraph build failure doesn't block main indexing."""

    @patch("app.services.trigraph_orchestrator.get_settings")
    @patch("app.core.config.get_settings")
    @patch("app.retrieval.linearrag.trigraph_builder.build_trigraph_for_document", side_effect=RuntimeError("SQL error"))
    def test_savepoint_rollback(self, mock_build: MagicMock, mock_settings: MagicMock, mock_orch_settings: MagicMock) -> None:
        from app.parsing.types import ParseResult

        settings = MagicMock()
        settings.feature_linearrag = True
        settings.feature_linearrag_general_enabled = False
        mock_settings.return_value = settings
        mock_orch_settings.return_value = settings

        # Track execute calls across both kb_service and trigraph_orchestrator
        conn = MagicMock()
        execute_calls: list[str] = []

        def track_execute(c, sql, params=()):
            execute_calls.append(sql.strip())

        with patch("app.services.kb_service.execute", side_effect=track_execute), \
             patch("app.services.trigraph_orchestrator.execute", side_effect=track_execute), \
             patch("app.services.trigraph_orchestrator.fetch_one", return_value=None), \
             patch("app.services.trigraph_orchestrator.fetch_all", return_value=[]), \
             patch(
                 "app.services.kb_service.fetch_one",
                 side_effect=[
                     {
                         "doc_title": "test",
                         "doc_version": "v1",
                         "visibility_scope": "system",
                         "owner_user_id": "system",
                         "source_file_id": "file-1",
                         "doc_type": "guideline",
                     },
                     {"folder_id": None},
                     {"ok": 1},
                 ],
             ), \
             patch("app.services.kb_service.fetch_all", return_value=[]), \
             patch(
                 "app.services.kb_service._parse_kb_source_document",
                 return_value=ParseResult(
                     text="test",
                     pages=[],
                     total_pages=1,
                     ocr_pages=0,
                     parse_status="success_docling",
                 ),
             ), \
             patch("app.services.kb_service._build_document_chunks", return_value=[{"text": "t", "page_no": 1}]), \
             patch("app.services.kb_service._replace_kb_chunk_rows"), \
             patch("app.services.kb_service.index_kb_chunks"), \
             patch("app.services.ingest_service.should_build_trigraph", return_value=True):

            from app.services.kb_service import _index_document_chunks

            result = _index_document_chunks(conn, doc_id="d1", stored_path="/fake")
            # Main indexing should succeed (returns chunk count)
            self.assertIsNotNone(result)
            # SAVEPOINT and ROLLBACK TO SAVEPOINT should have been called
            self.assertTrue(any("SAVEPOINT" in s for s in execute_calls))
            self.assertTrue(any("ROLLBACK TO SAVEPOINT" in s for s in execute_calls))


class TestWithMetaAllReasons(unittest.TestCase):
    """T-L11: _with_meta produces all 5 fallback reason values."""
    def setUp(self):
        mock_current_sources(self)


    def test_no_doc_ids(self) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        hits, meta = search_kb_linearrag_with_meta(query="test", doc_ids=[])
        self.assertEqual(meta["fallback_reason"], "no_doc_ids")
        self.assertEqual(hits, [])

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[])
    def test_no_activated_entities(self, mock_hybrid: MagicMock) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        with patch("app.core.database.get_conn", return_value=_mock_conn_cm()), \
             patch("app.retrieval.linearrag.entity_activation.activate_entities", return_value=({}, None)):
            _, meta = search_kb_linearrag_with_meta(query=_ROUTER_PASSTHROUGH_QUERY, doc_ids=["d1"])
            self.assertEqual(meta["fallback_reason"], "no_activated_entities")

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[])
    def test_activation_timeout(self, mock_hybrid: MagicMock) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        with patch("app.core.database.get_conn", return_value=_mock_conn_cm()), \
             patch("app.retrieval.linearrag.entity_activation.activate_entities", return_value=({}, "timeout")):
            _, meta = search_kb_linearrag_with_meta(query=_ROUTER_PASSTHROUGH_QUERY, doc_ids=["d1"])
            self.assertEqual(meta["fallback_reason"], "activation_timeout")

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[])
    def test_activation_error(self, mock_hybrid: MagicMock) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        with patch("app.core.database.get_conn", return_value=_mock_conn_cm()), \
             patch("app.retrieval.linearrag.entity_activation.activate_entities", side_effect=RuntimeError("boom")):
            _, meta = search_kb_linearrag_with_meta(query=_ROUTER_PASSTHROUGH_QUERY, doc_ids=["d1"])
            self.assertEqual(meta["fallback_reason"], "activation_error")

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[])
    def test_empty_passages(self, mock_hybrid: MagicMock) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        with patch("app.core.database.get_conn", return_value=_mock_conn_cm()), \
             patch("app.retrieval.linearrag.entity_activation.activate_entities", return_value=({"e1": 1.0}, None)), \
             patch("app.retrieval.linearrag.passage_retrieval.retrieve_passages", return_value=[]):
            _, meta = search_kb_linearrag_with_meta(query=_ROUTER_PASSTHROUGH_QUERY, doc_ids=["d1"])
            self.assertEqual(meta["fallback_reason"], "empty_passages")


class TestTraceEntryAuditFields(unittest.TestCase):
    """T-L12: retrieve_evidence() trace_entry contains linearrag audit fields at runtime."""

    @patch("app.graph.nodes.retrieve_evidence.llm_rerank_evidence")
    @patch("app.graph.nodes.retrieve_evidence.search_documents")
    @patch("app.graph.nodes.retrieve_evidence.search_case_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    @patch("app.graph.nodes.retrieve_evidence.check_kb_readiness")
    @patch("app.graph.nodes.retrieve_evidence.index_case_chunks")
    @patch("app.graph.nodes.retrieve_evidence.get_settings")
    def test_flag_on_trace_has_linearrag_fields(
        self,
        mock_settings: MagicMock,
        mock_index: MagicMock,
        mock_check_kb: MagicMock,
        mock_bound_docs: MagicMock,
        mock_case: MagicMock,
        mock_gateway: MagicMock,
        mock_rerank: MagicMock,
    ) -> None:
        from types import SimpleNamespace
        from app.graph.nodes.retrieve_evidence import retrieve_evidence

        mock_settings.return_value = SimpleNamespace(
            vector_backend="qdrant", feature_linearrag=True,
        )
        mock_check_kb.return_value = {"ready": True, "reason": "ok", "detail": "ready"}
        mock_bound_docs.side_effect = lambda conn, skill_ids, **kwargs: ["doc-kb-1"]
        mock_case.return_value = []
        mock_gateway.return_value = SimpleNamespace(
            candidates=({"chunk_id": "kb-lr-1", "source_scope": "kb", "doc_title": "KB Doc",
              "doc_id": "doc-kb-1", "doc_version": "v1",
              "page_no": 1, "paragraph_id": "p1", "text": "阿司匹林用法",
              "retrieval_score": 0.9, "_lexical_score": 0.0, "_semantic_score": 0.0},),
            parent_contexts=(),
            trace={"provider": {"provider": "linearrag", "fallback_reason": None}},
            receipt={},
        )
        mock_rerank.return_value = (
            {"selected_chunk_ids": ["kb-lr-1"], "rationale": "ok"},
            {"task": "rerank"},
        )

        state = {
            "run_id": "run-1", "user_id": "u1", "chunks": [], "skill_ids_used": ["s1"],
            "runtime_options": {}, "warnings": [], "errors": [],
            "flags": {"blocked": False, "insufficient_info": False},
            "findings": [{
                "finding_id": "f-1", "finding_type": "issue",
                "review_type": "test_review",
                "trigger_conditions": {"target_medications": ["阿司匹林"], "title": "test"},
                "evidence_queries": ["阿司匹林"],
            }],
        }
        out = retrieve_evidence(state, MagicMock())

        mock_gateway.assert_called()

        # trace_entry must contain audit fields with correct values
        trace = (out.get("retrieval_trace") or [{}])[0]
        self.assertIn("linearrag_used", trace)
        self.assertIn("linearrag_fallback_reason", trace)
        self.assertTrue(trace["linearrag_used"])
        self.assertIsNone(trace["linearrag_fallback_reason"])


class TestFeatureLinearragDefault(unittest.TestCase):
    """T-R5: feature_linearrag defaults to False."""

    def test_default_false(self) -> None:
        from app.core import config

        config.get_settings.cache_clear()
        try:
            with patch.object(config, "_load_env_file", return_value=None), \
                 patch.dict(config.os.environ, {}, clear=True):
                settings = config.get_settings()
                self.assertFalse(settings.feature_linearrag)
        finally:
            config.get_settings.cache_clear()


if __name__ == "__main__":
    unittest.main()
