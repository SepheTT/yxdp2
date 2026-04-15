"""Tests for LinearRAG generalisation (T-G1 ~ T-G40).

Covers NER strategy abstraction, general NER, router domain gating,
builder/activation domain parameters, and integration.
"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch


# ── Stage 1: NER Strategy ────────────────────────────────────────────


class TestGeneralNerStrategy(unittest.TestCase):
    """T-G1: GeneralNerStrategy extracts entities from non-medical Chinese text."""

    def test_extract_general_entities(self) -> None:
        from app.retrieval.linearrag.ner_strategy import GeneralNerStrategy, NerEntity

        strategy = GeneralNerStrategy()
        text = "北京大学的张三教授在人工智能领域发表了关于自然语言处理的重要研究成果"
        entities = strategy.extract_entities(text)

        self.assertIsInstance(entities, list)
        self.assertTrue(len(entities) >= 1, f"Expected >=1 entities, got {len(entities)}")
        for e in entities:
            self.assertIsInstance(e, NerEntity)
            self.assertIn(e.type, {"PERSON", "LOCATION", "ORGANIZATION", "CONCEPT", "KEYWORD"})

    def test_empty_text(self) -> None:
        from app.retrieval.linearrag.ner_strategy import GeneralNerStrategy

        strategy = GeneralNerStrategy()
        self.assertEqual(strategy.extract_entities(""), [])
        self.assertEqual(strategy.extract_entities("   "), [])


class TestMedicalNerStrategyIdentity(unittest.TestCase):
    """T-G2: MedicalNerStrategy returns identical objects to extract_entities."""

    def test_identity(self) -> None:
        from app.retrieval.linearrag.medical_ner import extract_entities
        from app.retrieval.linearrag.ner_strategy import MedicalNerStrategy

        strategy = MedicalNerStrategy()
        text = "阿司匹林用于冠心病的治疗"
        direct = extract_entities(text)
        via_strategy = strategy.extract_entities(text)
        self.assertEqual(direct, via_strategy)
        # Same types
        for a, b in zip(direct, via_strategy):
            self.assertIs(type(a), type(b))


class TestGeneralNerGracefulDegrade(unittest.TestCase):
    """T-G3: GeneralNerStrategy works when spaCy is unavailable."""

    def test_degrade_without_spacy(self) -> None:
        from app.retrieval.linearrag.ner_strategy import GeneralNerStrategy

        strategy = GeneralNerStrategy()
        # Force spaCy unavailable
        strategy._spacy_nlp = None

        text = "清华大学计算机科学与技术系的研究人员开发了一种新的深度学习算法"
        entities = strategy.extract_entities(text)
        # Should still produce entities via jieba (and possibly n-gram)
        self.assertTrue(len(entities) >= 1)


# ── Stage 1: NER helpers ─────────────────────────────────────────────


class TestNormalizeDomain(unittest.TestCase):
    """T-G34: _normalize_domain handles all variants."""

    def test_variants(self) -> None:
        from app.retrieval.linearrag.ner_strategy import _normalize_domain

        self.assertEqual(_normalize_domain(None), "medical")
        self.assertEqual(_normalize_domain(""), "medical")
        self.assertEqual(_normalize_domain("medical"), "medical")
        self.assertEqual(_normalize_domain("medical_v2"), "medical")
        self.assertEqual(_normalize_domain("general"), "general")
        self.assertEqual(_normalize_domain("general_v2"), "general")
        self.assertEqual(_normalize_domain("GENERAL"), "general")
        self.assertEqual(_normalize_domain("unknown"), "medical")


class TestIsMeaningful(unittest.TestCase):
    """T-G22 helper: _is_meaningful filters correctly."""

    def test_filter_rules(self) -> None:
        from app.retrieval.linearrag.ner_strategy import NerEntity, _is_meaningful

        # Too short
        self.assertFalse(_is_meaningful(NerEntity("人", "CONCEPT", 0, 1)))
        # Digit only
        self.assertFalse(_is_meaningful(NerEntity("123", "CONCEPT", 0, 3)))
        # Stopword
        self.assertFalse(_is_meaningful(NerEntity("的", "CONCEPT", 0, 1)))
        # Good entity
        self.assertTrue(_is_meaningful(NerEntity("人工智能", "CONCEPT", 0, 4)))


class TestGetNerStrategy(unittest.TestCase):
    """Factory returns correct strategy type."""

    def test_medical(self) -> None:
        from app.retrieval.linearrag.ner_strategy import MedicalNerStrategy, get_ner_strategy

        s = get_ner_strategy("medical")
        self.assertIsInstance(s, MedicalNerStrategy)

    def test_general(self) -> None:
        from app.retrieval.linearrag.ner_strategy import GeneralNerStrategy, get_ner_strategy

        s = get_ner_strategy("general")
        self.assertIsInstance(s, GeneralNerStrategy)

    def test_unknown_falls_back_to_medical(self) -> None:
        from app.retrieval.linearrag.ner_strategy import MedicalNerStrategy, get_ner_strategy

        # Unknown domain normalises to "medical" via _normalize_domain
        s = get_ner_strategy("fantasy")
        self.assertIsInstance(s, MedicalNerStrategy)


# ── Stage 0: Config / Orchestrator ───────────────────────────────────


class TestConfigLinearragGeneral(unittest.TestCase):
    """T-G38: config validation rejects invalid mode."""

    def test_invalid_mode_raises(self) -> None:
        from app.core.config import _validate_linearrag_general

        settings = MagicMock()
        settings.feature_linearrag_general_enabled = True
        settings.feature_linearrag = True
        settings.linearrag_general_mode = "invalid"

        with self.assertRaises(RuntimeError):
            _validate_linearrag_general(settings)

    def test_valid_modes_pass(self) -> None:
        from app.core.config import _validate_linearrag_general

        for mode in ("off", "shadow", "live"):
            settings = MagicMock()
            settings.feature_linearrag_general_enabled = True
            settings.feature_linearrag = True
            settings.linearrag_general_mode = mode
            _validate_linearrag_general(settings)  # should not raise

    def test_general_requires_linearrag(self) -> None:
        from app.core.config import _validate_linearrag_general

        settings = MagicMock()
        settings.feature_linearrag_general_enabled = True
        settings.feature_linearrag = False
        settings.linearrag_general_mode = "live"

        with self.assertRaises(RuntimeError):
            _validate_linearrag_general(settings)


class TestInferDomainFromBindings(unittest.TestCase):
    """T-G33/T-G34: _infer_domain_from_bindings priority rules."""

    @patch("app.services.trigraph_orchestrator.fetch_all")
    def test_medical_strict_priority(self, mock_fetch: MagicMock) -> None:
        from app.services.trigraph_orchestrator import _infer_domain_from_bindings

        mock_fetch.return_value = [
            {"execution_profile": "medical_strict"},
            {"execution_profile": "general_flexible"},
        ]
        self.assertEqual(_infer_domain_from_bindings(MagicMock(), "doc1"), "medical")

    @patch("app.services.trigraph_orchestrator.fetch_all")
    def test_general_only(self, mock_fetch: MagicMock) -> None:
        from app.services.trigraph_orchestrator import _infer_domain_from_bindings

        mock_fetch.return_value = [{"execution_profile": "general_flexible"}]
        self.assertEqual(_infer_domain_from_bindings(MagicMock(), "doc1"), "general")

    @patch("app.services.trigraph_orchestrator.fetch_all")
    def test_no_bindings_returns_none(self, mock_fetch: MagicMock) -> None:
        from app.services.trigraph_orchestrator import _infer_domain_from_bindings

        mock_fetch.return_value = []
        self.assertIsNone(_infer_domain_from_bindings(MagicMock(), "doc1"))


class TestCheckGraphDomainDrift(unittest.TestCase):
    """T-G26/T-G27/T-G28: drift detection and stale clearing."""

    @patch("app.services.trigraph_orchestrator.get_settings")
    @patch("app.services.trigraph_orchestrator.fetch_one")
    @patch("app.services.trigraph_orchestrator.execute")
    @patch("app.services.trigraph_orchestrator._infer_domain_from_bindings", return_value="general")
    def test_marks_stale_on_drift(self, mock_infer, mock_exec, mock_fetch, mock_settings) -> None:
        from app.services.trigraph_orchestrator import _check_graph_domain_drift

        mock_settings.return_value = MagicMock(feature_linearrag_general_enabled=True)
        mock_fetch.return_value = {
            "graph_domain": "medical", "graph_status": "success", "graph_domain_stale": False,
        }

        _check_graph_domain_drift(MagicMock(), "doc1")
        # Should have called execute to SET stale = TRUE
        self.assertTrue(mock_exec.called)
        sql = mock_exec.call_args[0][1]
        self.assertIn("graph_domain_stale = TRUE", sql)

    @patch("app.services.trigraph_orchestrator.get_settings")
    @patch("app.services.trigraph_orchestrator.fetch_one")
    @patch("app.services.trigraph_orchestrator.execute")
    @patch("app.services.trigraph_orchestrator._infer_domain_from_bindings", return_value="medical")
    def test_clears_stale_when_back_in_sync(self, mock_infer, mock_exec, mock_fetch, mock_settings) -> None:
        from app.services.trigraph_orchestrator import _check_graph_domain_drift

        mock_settings.return_value = MagicMock(feature_linearrag_general_enabled=True)
        mock_fetch.return_value = {
            "graph_domain": "medical", "graph_status": "success", "graph_domain_stale": True,
        }

        _check_graph_domain_drift(MagicMock(), "doc1")
        self.assertTrue(mock_exec.called)
        sql = mock_exec.call_args[0][1]
        self.assertIn("graph_domain_stale = FALSE", sql)

    @patch("app.services.trigraph_orchestrator.get_settings")
    @patch("app.services.trigraph_orchestrator.fetch_one")
    @patch("app.services.trigraph_orchestrator.execute")
    @patch("app.services.trigraph_orchestrator._infer_domain_from_bindings", return_value=None)
    def test_skips_no_binding(self, mock_infer, mock_exec, mock_fetch, mock_settings) -> None:
        from app.services.trigraph_orchestrator import _check_graph_domain_drift

        mock_settings.return_value = MagicMock(feature_linearrag_general_enabled=True)
        mock_fetch.return_value = {
            "graph_domain": "medical", "graph_status": "success", "graph_domain_stale": False,
        }

        _check_graph_domain_drift(MagicMock(), "doc1")
        # Should NOT call execute (no binding → skip)
        mock_exec.assert_not_called()


class TestShouldBuildTrigraphGeneral(unittest.TestCase):
    """T-G10/T-G11: should_build_trigraph general branch."""

    @patch("app.services.ingest_service.get_settings")
    def test_general_enabled_accepts_any_doctype(self, mock_settings: MagicMock) -> None:
        from app.services.ingest_service import should_build_trigraph

        mock_settings.return_value = MagicMock(feature_linearrag_general_enabled=True)
        # 'report' is NOT in TRIGRAPH_ELIGIBLE_DOC_TYPES but should pass with general enabled
        self.assertTrue(should_build_trigraph(doc_type="report", chunk_count=5))

    @patch("app.services.ingest_service.get_settings")
    def test_general_disabled_rejects_unknown_doctype(self, mock_settings: MagicMock) -> None:
        from app.services.ingest_service import should_build_trigraph

        mock_settings.return_value = MagicMock(feature_linearrag_general_enabled=False)
        self.assertFalse(should_build_trigraph(doc_type="report", chunk_count=5))

    @patch("app.services.ingest_service.get_settings")
    def test_general_still_requires_min_chunks(self, mock_settings: MagicMock) -> None:
        from app.services.ingest_service import should_build_trigraph

        mock_settings.return_value = MagicMock(feature_linearrag_general_enabled=True)
        self.assertFalse(should_build_trigraph(doc_type="report", chunk_count=1))

    @patch("app.services.ingest_service.get_settings")
    def test_general_disabled_still_accepts_active_kb_upload(self, mock_settings: MagicMock) -> None:
        from app.services.ingest_service import should_build_trigraph

        mock_settings.return_value = MagicMock(feature_linearrag_general_enabled=False)
        self.assertTrue(
            should_build_trigraph(
                doc_type="report",
                chunk_count=5,
                source_channel="library_upload",
            )
        )


# ── Stage 2: Router domain gating ────────────────────────────────────


class TestRouterMedicalUnchanged(unittest.TestCase):
    """T-G7: Router medical behaviour unchanged."""

    def test_medical_route_with_keyword_and_entity(self) -> None:
        from app.retrieval.linearrag.medical_ner import MedicalEntity
        from app.retrieval.linearrag.query_router import should_use_linearrag

        entities = [MedicalEntity(text="阿司匹林", type="DRUG", start=0, end=4)]
        decision = should_use_linearrag("阿司匹林的禁忌", entities)
        self.assertTrue(decision.use_linearrag)
        self.assertEqual(decision.domain, "medical")

    def test_medical_route_no_keyword(self) -> None:
        from app.retrieval.linearrag.medical_ner import MedicalEntity
        from app.retrieval.linearrag.query_router import should_use_linearrag

        entities = [MedicalEntity(text="阿司匹林", type="DRUG", start=0, end=4)]
        decision = should_use_linearrag("阿司匹林是什么", entities)
        self.assertFalse(decision.use_linearrag)
        self.assertEqual(decision.reason, "no_relation_keyword")


class TestRouterGeneralGating(unittest.TestCase):
    """T-G4/T-G5/T-G6: General domain multi-layer gating."""

    def test_general_qualified(self) -> None:
        from app.retrieval.linearrag.ner_strategy import NerEntity
        from app.retrieval.linearrag.query_router import should_use_linearrag

        entities = [
            NerEntity(text="人工智能", type="CONCEPT", start=0, end=4),
            NerEntity(text="深度学习", type="CONCEPT", start=5, end=9),
        ]
        decision = should_use_linearrag(
            "人工智能和深度学习的最新进展", entities,
            domain="general", has_trigraph_data=True,
        )
        self.assertTrue(decision.use_linearrag)
        self.assertEqual(decision.reason, "general_qualified")
        self.assertEqual(decision.domain, "general")

    def test_general_insufficient_entities(self) -> None:
        from app.retrieval.linearrag.ner_strategy import NerEntity
        from app.retrieval.linearrag.query_router import should_use_linearrag

        entities = [NerEntity(text="计算", type="CONCEPT", start=0, end=2)]
        decision = should_use_linearrag(
            "计算的方法是什么", entities,
            domain="general", has_trigraph_data=True,
        )
        self.assertFalse(decision.use_linearrag)
        self.assertEqual(decision.reason, "insufficient_entities")

    def test_general_short_query(self) -> None:
        from app.retrieval.linearrag.ner_strategy import NerEntity
        from app.retrieval.linearrag.query_router import should_use_linearrag

        entities = [
            NerEntity(text="人工", type="CONCEPT", start=0, end=2),
            NerEntity(text="智能", type="CONCEPT", start=2, end=4),
        ]
        decision = should_use_linearrag(
            "人工智能", entities,
            domain="general", has_trigraph_data=True,
        )
        self.assertFalse(decision.use_linearrag)
        self.assertEqual(decision.reason, "query_too_short")

    def test_general_no_trigraph_data(self) -> None:
        from app.retrieval.linearrag.ner_strategy import NerEntity
        from app.retrieval.linearrag.query_router import should_use_linearrag

        entities = [
            NerEntity(text="人工智能", type="CONCEPT", start=0, end=4),
            NerEntity(text="深度学习", type="CONCEPT", start=5, end=9),
        ]
        decision = should_use_linearrag(
            "人工智能和深度学习", entities,
            domain="general", has_trigraph_data=False,
        )
        self.assertFalse(decision.use_linearrag)
        self.assertEqual(decision.reason, "no_trigraph_data")


class TestBuilderDomain(unittest.TestCase):
    """T-G8/T-G9: Builder respects domain parameter."""

    @patch("app.retrieval.linearrag.trigraph_builder.fetch_all", return_value=[])
    @patch("app.retrieval.linearrag.trigraph_builder.execute")
    def test_medical_uses_medical_ner(self, mock_exec, mock_fetch) -> None:
        from app.retrieval.linearrag.trigraph_builder import build_trigraph_for_document

        result = build_trigraph_for_document(MagicMock(), doc_id="d1", domain="medical")
        self.assertEqual(result["entities"], 0)  # no chunks → 0 entities

    @patch("app.retrieval.linearrag.trigraph_builder.fetch_all", return_value=[])
    @patch("app.retrieval.linearrag.trigraph_builder.execute")
    def test_general_domain_accepted(self, mock_exec, mock_fetch) -> None:
        from app.retrieval.linearrag.trigraph_builder import build_trigraph_for_document

        result = build_trigraph_for_document(MagicMock(), doc_id="d1", domain="general")
        self.assertEqual(result["entities"], 0)


class TestActivationDomain(unittest.TestCase):
    """T-G23 equiv: activate_entities respects domain parameter."""

    @patch("app.retrieval.linearrag.entity_activation.fetch_all", return_value=[])
    def test_general_skips_drug_normalization(self, mock_fetch) -> None:
        from app.retrieval.linearrag.entity_activation import activate_entities

        with patch("app.retrieval.linearrag.entity_activation.normalize_query_drug_terms") as mock_norm, \
             patch("app.retrieval.linearrag.entity_activation.extract_drug_aliases_from_query") as mock_alias:
            activate_entities(
                MagicMock(), query="人工智能深度学习", doc_ids=["d1"], domain="general",
            )
            # General domain should NOT call drug normalization
            mock_norm.assert_not_called()
            mock_alias.assert_not_called()

    @patch("app.retrieval.linearrag.entity_activation.fetch_all", return_value=[])
    def test_medical_calls_drug_normalization(self, mock_fetch) -> None:
        from app.retrieval.linearrag.entity_activation import activate_entities

        with patch("app.retrieval.linearrag.entity_activation.normalize_query_drug_terms", return_value=[]) as mock_norm, \
             patch("app.retrieval.linearrag.entity_activation.extract_drug_aliases_from_query", return_value=[]) as mock_alias:
            activate_entities(
                MagicMock(), query="阿司匹林禁忌", doc_ids=["d1"], domain="medical",
            )
            mock_norm.assert_called_once()
            mock_alias.assert_called_once()


class TestHasTrigraphData(unittest.TestCase):
    """Regression: general router helper must work without a caller-provided conn."""

    @patch("app.core.database.fetch_one", return_value={"ok": 1})
    @patch("app.core.database.get_conn")
    def test_opens_connection_when_conn_missing(self, mock_get_conn, mock_fetch) -> None:
        from app.retrieval.pg_qdrant_stack import _has_trigraph_data

        conn = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        ctx.__exit__.return_value = False
        mock_get_conn.return_value = ctx

        self.assertTrue(_has_trigraph_data(None, ["doc-1"], "general"))
        mock_fetch.assert_called_once()
        self.assertIs(mock_fetch.call_args[0][0], conn)


class TestFixEntityCounts(unittest.TestCase):
    """Regression: sentinel rows must be excluded by entity_type, not entity_text."""

    @patch("app.core.database.execute")
    @patch("app.core.database.get_conn")
    def test_excludes_backfill_sentinel_by_entity_type(self, mock_get_conn, mock_execute) -> None:
        from app.retrieval.linearrag.backfill import fix_entity_counts

        conn = MagicMock()
        conn.execute.return_value.fetchall.return_value = [{"doc_id": "doc-1", "cnt": 0}]
        conn.commit = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        ctx.__exit__.return_value = False
        mock_get_conn.return_value = ctx

        result = fix_entity_counts()

        select_sql = conn.execute.call_args[0][0]
        self.assertIn("te.entity_type !=", select_sql)
        self.assertNotIn("te.entity_text !=", select_sql)
        self.assertEqual(result["updated"], 1)
        mock_execute.assert_called_once_with(
            conn,
            "UPDATE kb_documents SET graph_entity_count = %s WHERE doc_id = %s",
            (0, "doc-1"),
        )


if __name__ == "__main__":
    unittest.main()
