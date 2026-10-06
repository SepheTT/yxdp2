"""PR13: Tests for DRUG normalization and query router.

Covers:
- DRUG normalization: brand name -> canonical, English -> canonical, identity
- Ingest writes canonical_name field
- Query-side canonicalization matching
- Router positive cases: relation keywords + entity
- Router negative cases: generic words, no entity
- Fallback to hybrid stability
"""
from __future__ import annotations
from tests.support.document_source_qualification import mock_current_sources

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch, call

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


# ═══════════════════════════════════════════════════════════════════════
# 1. DRUG Normalization
# ═══════════════════════════════════════════════════════════════════════

class TestDrugNormalization(unittest.TestCase):
    """normalize_drug_name maps aliases to Chinese generic names."""

    def test_brand_to_canonical(self):
        from app.retrieval.linearrag.drug_normalizer import normalize_drug_name
        self.assertEqual(normalize_drug_name("拜阿司匹灵"), "阿司匹林")
        self.assertEqual(normalize_drug_name("波立维"), "氯吡格雷")
        self.assertEqual(normalize_drug_name("立普妥"), "阿托伐他汀")
        self.assertEqual(normalize_drug_name("倍他乐克"), "美托洛尔")
        self.assertEqual(normalize_drug_name("络活喜"), "氨氯地平")
        self.assertEqual(normalize_drug_name("代文"), "缬沙坦")

    def test_english_to_canonical(self):
        from app.retrieval.linearrag.drug_normalizer import normalize_drug_name
        self.assertEqual(normalize_drug_name("aspirin"), "阿司匹林")
        self.assertEqual(normalize_drug_name("Aspirin"), "阿司匹林")  # case insensitive
        self.assertEqual(normalize_drug_name("metformin"), "二甲双胍")
        self.assertEqual(normalize_drug_name("atorvastatin"), "阿托伐他汀")
        self.assertEqual(normalize_drug_name("warfarin"), "华法林")
        self.assertEqual(normalize_drug_name("clopidogrel"), "氯吡格雷")

    def test_canonical_identity(self):
        from app.retrieval.linearrag.drug_normalizer import normalize_drug_name
        self.assertEqual(normalize_drug_name("阿司匹林"), "阿司匹林")
        self.assertEqual(normalize_drug_name("华法林"), "华法林")
        self.assertEqual(normalize_drug_name("二甲双胍"), "二甲双胍")

    def test_unknown_returns_none(self):
        from app.retrieval.linearrag.drug_normalizer import normalize_drug_name
        self.assertIsNone(normalize_drug_name("不存在的药物"))
        self.assertIsNone(normalize_drug_name(""))
        self.assertIsNone(normalize_drug_name("XYZ123"))

    def test_salt_form_normalization(self):
        from app.retrieval.linearrag.drug_normalizer import normalize_drug_name
        self.assertEqual(normalize_drug_name("阿托伐他汀钙"), "阿托伐他汀")
        self.assertEqual(normalize_drug_name("盐酸二甲双胍"), "二甲双胍")
        self.assertEqual(normalize_drug_name("华法林钠"), "华法林")
        self.assertEqual(normalize_drug_name("氯沙坦钾"), "氯沙坦")


class TestNormalizeQueryDrugTerms(unittest.TestCase):
    """normalize_query_drug_terms processes MedicalEntity list."""

    def test_drug_entities_normalized(self):
        from app.retrieval.linearrag.drug_normalizer import normalize_query_drug_terms
        from app.retrieval.linearrag.medical_ner import MedicalEntity

        entities = [
            MedicalEntity(text="aspirin", type="DRUG", start=0, end=7),
            MedicalEntity(text="高血压", type="DISEASE", start=10, end=13),
            MedicalEntity(text="拜阿司匹灵", type="DRUG", start=20, end=25),
        ]
        result = normalize_query_drug_terms(entities)
        # aspirin -> 阿司匹林, 拜阿司匹灵 -> 阿司匹林 (deduped)
        self.assertEqual(result, ["阿司匹林"])

    def test_non_drug_ignored(self):
        from app.retrieval.linearrag.drug_normalizer import normalize_query_drug_terms
        from app.retrieval.linearrag.medical_ner import MedicalEntity

        entities = [
            MedicalEntity(text="高血压", type="DISEASE", start=0, end=3),
            MedicalEntity(text="ALT", type="LAB", start=5, end=8),
        ]
        result = normalize_query_drug_terms(entities)
        self.assertEqual(result, [])

    def test_unknown_drug_kept_lowercase(self):
        from app.retrieval.linearrag.drug_normalizer import normalize_query_drug_terms
        from app.retrieval.linearrag.medical_ner import MedicalEntity

        entities = [
            MedicalEntity(text="某新药缓释片", type="DRUG", start=0, end=6),
        ]
        result = normalize_query_drug_terms(entities)
        self.assertEqual(result, ["某新药缓释片"])


class TestGetCanonicalForEntity(unittest.TestCase):
    """get_canonical_for_entity only canonicalizes DRUG entities."""

    def test_drug_entity(self):
        from app.retrieval.linearrag.drug_normalizer import get_canonical_for_entity
        self.assertEqual(get_canonical_for_entity("aspirin", "DRUG"), "阿司匹林")
        self.assertEqual(get_canonical_for_entity("阿司匹林", "DRUG"), "阿司匹林")

    def test_non_drug_returns_none(self):
        from app.retrieval.linearrag.drug_normalizer import get_canonical_for_entity
        self.assertIsNone(get_canonical_for_entity("高血压", "DISEASE"))
        self.assertIsNone(get_canonical_for_entity("ALT", "LAB"))
        self.assertIsNone(get_canonical_for_entity("PCI", "PROCEDURE"))


class TestAliasResourceLoading(unittest.TestCase):
    """Drug alias resource file loads correctly."""

    def test_alias_map_loaded(self):
        from app.retrieval.linearrag.drug_normalizer import _ALIAS_MAP
        self.assertGreater(len(_ALIAS_MAP), 50)

    def test_alias_accessible_via_importlib(self):
        import importlib.resources
        ref = importlib.resources.files("app.retrieval.linearrag.resources").joinpath("drug_aliases.txt")
        text = ref.read_text(encoding="utf-8")
        lines = [l for l in text.splitlines() if l.strip() and not l.strip().startswith("#") and "|" in l]
        self.assertGreater(len(lines), 50)


# ═══════════════════════════════════════════════════════════════════════
# 2. Ingest: canonical_name written to trigraph
# ═══════════════════════════════════════════════════════════════════════

class TestIngestCanonical(unittest.TestCase):
    """Trigraph builder writes canonical_name for DRUG entities."""

    @patch("app.retrieval.linearrag.trigraph_builder.execute")
    @patch("app.retrieval.linearrag.trigraph_builder.fetch_all")
    def test_drug_entity_gets_canonical(self, mock_fetch, mock_execute):
        from app.retrieval.linearrag.trigraph_builder import build_trigraph_for_document

        mock_fetch.return_value = [
            {"kb_chunk_id": "c1", "chunk_text": "患者服用阿司匹林治疗冠心病", "chunk_order": 0},
        ]

        conn = MagicMock()
        result = build_trigraph_for_document(conn, doc_id="doc-1")
        self.assertGreater(result["entities"], 0)

        # Find INSERT calls for trigraph_entities
        entity_inserts = [
            c for c in mock_execute.call_args_list
            if "trigraph_entities" in str(c) and "INSERT" in str(c)
        ]
        self.assertGreater(len(entity_inserts), 0)

        # Check that DRUG entities have canonical_name set
        drug_inserts = []
        for c in entity_inserts:
            args = c[0][2] if len(c[0]) > 2 else c[1].get("params", ())
            # args format: (entity_id, entity_text, entity_type, doc_id, canonical_name, created_at)
            if len(args) >= 5 and args[2] == "DRUG":
                drug_inserts.append(args)

        if drug_inserts:
            # At least one DRUG entity should have canonical = 阿司匹林
            canonicals = [a[4] for a in drug_inserts]
            self.assertTrue(
                any(c == "阿司匹林" for c in canonicals),
                f"Expected canonical '阿司匹林' in {canonicals}",
            )

    @patch("app.retrieval.linearrag.trigraph_builder.execute")
    @patch("app.retrieval.linearrag.trigraph_builder.fetch_all")
    def test_disease_entity_no_canonical(self, mock_fetch, mock_execute):
        from app.retrieval.linearrag.trigraph_builder import build_trigraph_for_document

        mock_fetch.return_value = [
            {"kb_chunk_id": "c1", "chunk_text": "诊断为冠心病和高血压", "chunk_order": 0},
        ]

        conn = MagicMock()
        build_trigraph_for_document(conn, doc_id="doc-1")

        entity_inserts = [
            c for c in mock_execute.call_args_list
            if "trigraph_entities" in str(c) and "INSERT" in str(c)
        ]

        for c in entity_inserts:
            args = c[0][2] if len(c[0]) > 2 else c[1].get("params", ())
            if len(args) >= 5 and args[2] == "DISEASE":
                # DISEASE entities should have canonical_name = None
                self.assertIsNone(args[4], f"DISEASE entity should not have canonical: {args}")


# ═══════════════════════════════════════════════════════════════════════
# 3. Query Router
# ═══════════════════════════════════════════════════════════════════════

class TestQueryRouterPositive(unittest.TestCase):
    """Router triggers LinearRAG for pharma-relation queries with entities."""

    def _make_entities(self, *specs):
        from app.retrieval.linearrag.medical_ner import MedicalEntity
        result = []
        pos = 0
        for text, typ in specs:
            result.append(MedicalEntity(text=text, type=typ, start=pos, end=pos + len(text)))
            pos += len(text) + 1
        return result

    def test_contraindication_with_drug(self):
        from app.retrieval.linearrag.query_router import should_use_linearrag
        entities = self._make_entities(("阿司匹林", "DRUG"))
        decision = should_use_linearrag("阿司匹林的禁忌", entities)
        self.assertTrue(decision.use_linearrag)
        self.assertIn("禁忌", decision.matched_keywords)
        self.assertTrue(decision.has_drug)

    def test_interaction_with_drug(self):
        from app.retrieval.linearrag.query_router import should_use_linearrag
        entities = self._make_entities(("华法林", "DRUG"), ("阿司匹林", "DRUG"))
        decision = should_use_linearrag("华法林和阿司匹林的相互作用", entities)
        self.assertTrue(decision.use_linearrag)
        self.assertIn("相互作用", decision.matched_keywords)

    def test_indication_with_drug(self):
        from app.retrieval.linearrag.query_router import should_use_linearrag
        entities = self._make_entities(("二甲双胍", "DRUG"))
        decision = should_use_linearrag("二甲双胍的适应证有哪些", entities)
        self.assertTrue(decision.use_linearrag)

    def test_combination_with_drug(self):
        from app.retrieval.linearrag.query_router import should_use_linearrag
        entities = self._make_entities(("氨氯地平", "DRUG"), ("缬沙坦", "DRUG"))
        decision = should_use_linearrag("氨氯地平和缬沙坦联合用药", entities)
        self.assertTrue(decision.use_linearrag)

    def test_dose_adjustment_with_disease(self):
        from app.retrieval.linearrag.query_router import should_use_linearrag
        entities = self._make_entities(("肾功能不全", "DISEASE"))
        decision = should_use_linearrag("肾功能不全时的剂量调整", entities)
        self.assertTrue(decision.use_linearrag)
        self.assertTrue(decision.has_disease)

    def test_adverse_reaction_with_drug(self):
        from app.retrieval.linearrag.query_router import should_use_linearrag
        entities = self._make_entities(("他汀类药物片", "DRUG"))
        decision = should_use_linearrag("他汀类药物片的不良反应", entities)
        self.assertTrue(decision.use_linearrag)

    def test_hepatic_function_with_drug(self):
        from app.retrieval.linearrag.query_router import should_use_linearrag
        entities = self._make_entities(("甲氨蝶呤", "DRUG"))
        decision = should_use_linearrag("甲氨蝶呤对肝功能的影响", entities)
        self.assertTrue(decision.use_linearrag)

    def test_renal_function_with_drug(self):
        from app.retrieval.linearrag.query_router import should_use_linearrag
        entities = self._make_entities(("万古霉素", "DRUG"))
        decision = should_use_linearrag("万古霉素在肾功能不全时的用法", entities)
        self.assertTrue(decision.use_linearrag)

    def test_compatibility_with_drug(self):
        from app.retrieval.linearrag.query_router import should_use_linearrag
        entities = self._make_entities(("头孢曲松", "DRUG"))
        decision = should_use_linearrag("头孢曲松的配伍禁忌", entities)
        self.assertTrue(decision.use_linearrag)


class TestQueryRouterAliasOnly(unittest.TestCase):
    """Router activates LinearRAG for alias-only drug names not in NER dictionary.

    These drug names only exist in drug_aliases.txt, not in the NER regex/dictionary.
    The router must detect them via the alias map fallback.
    """

    def test_brand_name_nouxinuo_triggers(self):
        """诺欣妥 (brand for sacubitril/valsartan) — alias-only, not in NER dict."""
        from app.retrieval.linearrag.query_router import should_use_linearrag
        # NER won't recognize 诺欣妥 as DRUG (no suffix like 片/胶囊)
        decision = should_use_linearrag("诺欣妥联合用药", [])
        self.assertTrue(decision.use_linearrag, f"Expected LinearRAG but got: {decision}")
        self.assertTrue(decision.has_drug)
        self.assertIn("联合用药", decision.matched_keywords)

    def test_brand_name_gehuazhi_triggers(self):
        """格华止 (brand for metformin) — alias-only, not in NER dict."""
        from app.retrieval.linearrag.query_router import should_use_linearrag
        decision = should_use_linearrag("格华止的不良反应", [])
        self.assertTrue(decision.use_linearrag, f"Expected LinearRAG but got: {decision}")
        self.assertTrue(decision.has_drug)

    def test_english_name_aspirin_triggers(self):
        """English INN 'aspirin' should be detected via alias map."""
        from app.retrieval.linearrag.query_router import should_use_linearrag
        decision = should_use_linearrag("aspirin的禁忌", [])
        self.assertTrue(decision.use_linearrag, f"Expected LinearRAG but got: {decision}")
        self.assertTrue(decision.has_drug)

    def test_brand_name_without_relation_keyword_rejected(self):
        """Alias-only drug without relation keyword should still be rejected."""
        from app.retrieval.linearrag.query_router import should_use_linearrag
        decision = should_use_linearrag("诺欣妥是什么药", [])
        self.assertFalse(decision.use_linearrag)
        self.assertEqual(decision.reason, "no_relation_keyword")


class TestQueryRouterNegative(unittest.TestCase):
    """Router rejects generic queries."""

    def _make_entities(self, *specs):
        from app.retrieval.linearrag.medical_ner import MedicalEntity
        result = []
        pos = 0
        for text, typ in specs:
            result.append(MedicalEntity(text=text, type=typ, start=pos, end=pos + len(text)))
            pos += len(text) + 1
        return result

    def test_why_alone_rejected(self):
        """'为什么' without relation keyword should not trigger."""
        from app.retrieval.linearrag.query_router import should_use_linearrag
        entities = self._make_entities(("阿司匹林", "DRUG"))
        decision = should_use_linearrag("为什么要用阿司匹林", entities)
        self.assertFalse(decision.use_linearrag)
        self.assertEqual(decision.reason, "no_relation_keyword")

    def test_relationship_alone_rejected(self):
        """'关系' without relation keyword should not trigger."""
        from app.retrieval.linearrag.query_router import should_use_linearrag
        entities = self._make_entities(("冠心病", "DISEASE"))
        decision = should_use_linearrag("冠心病和用药的关系", entities)
        self.assertFalse(decision.use_linearrag)

    def test_no_entity_rejected(self):
        """Relation keyword without DRUG/DISEASE should not trigger."""
        from app.retrieval.linearrag.query_router import should_use_linearrag
        decision = should_use_linearrag("什么情况下有禁忌", [])
        self.assertFalse(decision.use_linearrag)
        self.assertEqual(decision.reason, "no_drug_or_disease_entity")

    def test_generic_question_rejected(self):
        from app.retrieval.linearrag.query_router import should_use_linearrag
        decision = should_use_linearrag("今天天气怎么样", [])
        self.assertFalse(decision.use_linearrag)

    def test_empty_query_rejected(self):
        from app.retrieval.linearrag.query_router import should_use_linearrag
        decision = should_use_linearrag("", [])
        self.assertFalse(decision.use_linearrag)
        self.assertEqual(decision.reason, "empty_query")

    def test_lab_only_no_relation_rejected(self):
        """LAB entity without relation keyword should not trigger."""
        from app.retrieval.linearrag.query_router import should_use_linearrag
        entities = self._make_entities(("ALT", "LAB"))
        decision = should_use_linearrag("ALT升高怎么办", entities)
        self.assertFalse(decision.use_linearrag)

    def test_relation_keyword_with_lab_only_rejected(self):
        """Relation keyword + LAB (no DRUG/DISEASE) should not trigger."""
        from app.retrieval.linearrag.query_router import should_use_linearrag
        entities = self._make_entities(("ALT", "LAB"))
        decision = should_use_linearrag("ALT的不良反应", entities)
        self.assertFalse(decision.use_linearrag)
        self.assertEqual(decision.reason, "no_drug_or_disease_entity")


# ═══════════════════════════════════════════════════════════════════════
# 4. Router integration with search_kb_linearrag_with_meta
# ═══════════════════════════════════════════════════════════════════════

class TestRouterIntegration(unittest.TestCase):
    """Router gates LinearRAG in search_kb_linearrag_with_meta."""
    def setUp(self):
        mock_current_sources(self)


    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[{'doc_id': 'd1', "chunk_id": "hybrid-1"}])
    def test_generic_query_falls_back_to_hybrid(self, mock_hybrid):
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        hits, meta = search_kb_linearrag_with_meta(query="今天天气如何", doc_ids=["d1"])
        self.assertTrue(meta["fallback_reason"].startswith("router_rejected:"))
        self.assertEqual([False, True], [call.kwargs["semantic_enabled"] for call in mock_hybrid.call_args_list])

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[{'doc_id': 'd1', "chunk_id": "hybrid-1"}])
    def test_why_query_falls_back(self, mock_hybrid):
        """'为什么用阿司匹林' should fall back — no relation keyword."""
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        hits, meta = search_kb_linearrag_with_meta(
            query="为什么要用阿司匹林", doc_ids=["d1"],
        )
        self.assertTrue(meta["fallback_reason"].startswith("router_rejected:"))

    @patch("app.core.database.get_conn")
    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[{'doc_id': 'd1', "chunk_id": "hybrid-1"}])
    @patch("app.retrieval.linearrag.entity_activation.activate_entities", return_value=({}, None))
    def test_relation_query_activates_linearrag(self, mock_activate, mock_hybrid, mock_conn):
        """'阿司匹林的禁忌' should activate LinearRAG (then fall back due to no entities)."""
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        hits, meta = search_kb_linearrag_with_meta(
            query="阿司匹林的禁忌", doc_ids=["d1"],
        )
        # Router passed, activation was attempted
        mock_activate.assert_called_once()
        # But no entities activated -> falls back to hybrid
        self.assertEqual(meta["fallback_reason"], "no_activated_entities")

    @patch("app.core.database.get_conn")
    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[{'doc_id': 'd1', "chunk_id": "hybrid-1"}])
    @patch("app.retrieval.linearrag.entity_activation.activate_entities", return_value=({}, None))
    def test_alias_only_drug_activates_linearrag(self, mock_activate, mock_hybrid, mock_conn):
        """'诺欣妥联合用药' — alias-only drug should pass router and reach activation."""
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        hits, meta = search_kb_linearrag_with_meta(
            query="诺欣妥联合用药", doc_ids=["d1"],
        )
        # Router passed (via alias map), activation was attempted
        mock_activate.assert_called_once()
        # Falls back due to no graph data, but the point is it got past the router
        self.assertEqual(meta["fallback_reason"], "no_activated_entities")


# ═══════════════════════════════════════════════════════════════════════
# 5. Query-side canonical matching in entity_activation
# ═══════════════════════════════════════════════════════════════════════

class TestQueryCanonicalMatching(unittest.TestCase):
    """Entity activation uses canonical names for matching."""

    @patch("app.retrieval.linearrag.entity_activation.fetch_all")
    def test_canonical_term_added_to_query(self, mock_fetch):
        """When query has '拜阿司匹灵' (brand name), canonical '阿司匹林' is also searched."""
        from app.retrieval.linearrag.entity_activation import activate_entities
        from app.services.document_version_scope_service import DocumentVersionScope

        # exact match returns a hit; propagation returns empty
        def side_effect(conn, sql, params=()):
            if "lower(entity_text)" in sql or "canonical_name" in sql:
                return [{"entity_id": "e1", "entity_text": "拜阿司匹灵", "entity_type": "DRUG"}]
            return []  # propagation and other queries

        mock_fetch.side_effect = side_effect

        conn = MagicMock()
        # '拜阿司匹灵' is in the drug dictionary, NER extracts it as DRUG
        # drug_normalizer maps it to canonical '阿司匹林'
        activated, _ = activate_entities(
            conn,
            query="拜阿司匹灵的禁忌",
            doc_ids=["d1"],
            resolved_scope=DocumentVersionScope(legacy_doc_ids=("d1",)),
        )

        # Verify that queries included canonical term '阿司匹林'
        all_calls = mock_fetch.call_args_list
        all_params = [str(c) for c in all_calls]
        params_text = " ".join(all_params)
        self.assertTrue(
            "阿司匹林" in params_text,
            f"Canonical term '阿司匹林' not found in fetch_all params: {params_text}",
        )

    @patch("app.retrieval.linearrag.entity_activation.fetch_all")
    def test_alias_only_canonical_reaches_activation(self, mock_fetch):
        """When query has '诺欣妥' (alias-only, not in NER dict), canonical term is still searched."""
        from app.retrieval.linearrag.entity_activation import activate_entities
        from app.retrieval.linearrag.drug_normalizer import normalize_drug_name
        from app.services.document_version_scope_service import DocumentVersionScope

        # Verify 诺欣妥 has a canonical mapping
        canonical = normalize_drug_name("诺欣妥")
        self.assertIsNotNone(canonical, "诺欣妥 should be in alias map")

        def side_effect(conn, sql, params=()):
            if "lower(entity_text)" in sql or "canonical_name" in sql:
                return [{"entity_id": "e1", "entity_text": canonical, "entity_type": "DRUG"}]
            return []

        mock_fetch.side_effect = side_effect

        conn = MagicMock()
        activated, _ = activate_entities(
            conn,
            query="诺欣妥联合用药",
            doc_ids=["d1"],
            resolved_scope=DocumentVersionScope(legacy_doc_ids=("d1",)),
        )

        # Verify canonical term reached fetch_all params
        all_calls = mock_fetch.call_args_list
        params_text = " ".join(str(c) for c in all_calls)
        self.assertTrue(
            canonical.lower() in params_text.lower(),
            f"Canonical term '{canonical}' not found in fetch_all params: {params_text}",
        )
        # Entity was activated
        self.assertTrue(len(activated) > 0, "Should have activated entities via canonical match")


# ═══════════════════════════════════════════════════════════════════════
# 6. Fallback stability
# ═══════════════════════════════════════════════════════════════════════

class TestFallbackStability(unittest.TestCase):
    """LinearRAG failures still fall back to hybrid safely."""
    def setUp(self):
        mock_current_sources(self)


    @patch("app.core.database.get_conn")
    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[{'doc_id': 'd1', "chunk_id": "fb"}])
    def test_activation_exception_falls_back(self, mock_hybrid, mock_conn):
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        with patch("app.retrieval.linearrag.entity_activation.activate_entities",
                   side_effect=RuntimeError("boom")):
            hits, meta = search_kb_linearrag_with_meta(
                query="阿司匹林的禁忌证有哪些", doc_ids=["d1"],
            )
            self.assertEqual(meta["fallback_reason"], "activation_error")
            self.assertEqual([False, True], [call.kwargs["semantic_enabled"] for call in mock_hybrid.call_args_list])
            self.assertEqual(len(hits), 1)

    @patch("app.core.database.get_conn")
    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[{'doc_id': 'd1', "chunk_id": "fb"}])
    def test_empty_passages_falls_back(self, mock_hybrid, mock_conn):
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        with patch("app.retrieval.linearrag.entity_activation.activate_entities",
                   return_value=({"e1": 1.0}, None)), \
             patch("app.retrieval.linearrag.passage_retrieval.retrieve_passages",
                   return_value=[]):
            hits, meta = search_kb_linearrag_with_meta(
                query="阿司匹林的不良反应", doc_ids=["d1"],
            )
            self.assertEqual(meta["fallback_reason"], "empty_passages")
            self.assertEqual([False, True], [call.kwargs["semantic_enabled"] for call in mock_hybrid.call_args_list])


class TestRouterDecisionAuditability(unittest.TestCase):
    """RouterDecision provides all fields for audit trail."""

    def test_decision_fields(self):
        from app.retrieval.linearrag.query_router import should_use_linearrag, RouterDecision
        from app.retrieval.linearrag.medical_ner import MedicalEntity

        entities = [MedicalEntity(text="阿司匹林", type="DRUG", start=0, end=4)]
        decision = should_use_linearrag("阿司匹林的禁忌", entities)

        self.assertIsInstance(decision, RouterDecision)
        self.assertIsInstance(decision.use_linearrag, bool)
        self.assertIsInstance(decision.reason, str)
        self.assertIsInstance(decision.matched_keywords, list)
        self.assertIsInstance(decision.has_drug, bool)
        self.assertIsInstance(decision.has_disease, bool)


if __name__ == "__main__":
    unittest.main()
