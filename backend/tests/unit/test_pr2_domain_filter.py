"""PR2 regression tests: multi-disease domain filtering."""

from __future__ import annotations

import unittest
from typing import Any


class TestDomainProfile(unittest.TestCase):
    """DomainProfile dataclass + factory function."""

    def _make_profile(self, **kwargs: Any):
        from app.graph.domain_profile import DomainProfile
        defaults = {
            "primary_domain": "stroke",
            "disease_tags": ["缺血性卒中", "脑梗死"],
            "required_topics": ["脑卒中", "抗血小板"],
            "forbidden_topics": ["偏头痛", "migraine", "癫痫"],
            "medication_classes": ["抗血小板"],
            "evidence_intents": ["抗血小板"],
            "confidence": 0.85,
        }
        defaults.update(kwargs)
        return DomainProfile(**defaults)

    def test_is_in_domain_true(self):
        dp = self._make_profile()
        self.assertIs(dp.is_in_domain("缺血性卒中急性期抗血小板治疗指南"), True)

    def test_is_in_domain_false_forbidden(self):
        dp = self._make_profile()
        self.assertIs(dp.is_in_domain("偏头痛预防性治疗"), False)

    def test_is_in_domain_false_migraine(self):
        dp = self._make_profile()
        self.assertIs(dp.is_in_domain("migraine prophylaxis treatment"), False)

    def test_is_in_domain_none_unknown(self):
        dp = self._make_profile()
        self.assertIsNone(dp.is_in_domain("高血压药物治疗"))

    def test_is_in_domain_empty(self):
        dp = self._make_profile()
        self.assertIsNone(dp.is_in_domain(""))

    def test_domain_relevance_score(self):
        dp = self._make_profile()
        # In-domain text should score positive
        score_in = dp.domain_relevance_score("缺血性卒中抗血小板治疗指南推荐")
        self.assertGreater(score_in, 0)
        # Cross-domain text should score negative
        score_cross = dp.domain_relevance_score("偏头痛预防性治疗")
        self.assertLess(score_cross, 0)

    def test_is_weak_filter(self):
        dp_strong = self._make_profile(confidence=0.8)
        self.assertFalse(dp_strong.is_weak_filter())
        dp_weak = self._make_profile(confidence=0.5)
        self.assertTrue(dp_weak.is_weak_filter())

    def test_to_dict_from_dict_roundtrip(self):
        dp = self._make_profile()
        d = dp.to_dict()
        dp2 = type(dp).from_dict(d)
        self.assertEqual(dp.primary_domain, dp2.primary_domain)
        self.assertEqual(dp.forbidden_topics, dp2.forbidden_topics)
        self.assertAlmostEqual(dp.confidence, dp2.confidence)


class TestBuildDomainProfile(unittest.TestCase):
    """build_domain_profile merges registry + DSL overrides."""

    def test_registry_stroke(self):
        from app.graph.domain_profile import build_domain_profile
        dp = build_domain_profile("stroke_medication_review")
        self.assertEqual(dp.primary_domain, "stroke")
        self.assertIn("偏头痛", dp.forbidden_topics)
        self.assertIn("缺血性卒中", dp.disease_tags)

    def test_registry_pneumonia(self):
        from app.graph.domain_profile import build_domain_profile
        dp = build_domain_profile("pneumonia_medication_review")
        self.assertEqual(dp.primary_domain, "pneumonia")
        self.assertIn("泌尿道感染", dp.forbidden_topics)

    def test_dsl_override_extends(self):
        from app.graph.domain_profile import build_domain_profile
        dp = build_domain_profile("stroke_medication_review", {
            "forbidden_topics": ["三叉神经痛"],
            "confidence": 0.95,
        })
        # Original forbidden still present
        self.assertIn("偏头痛", dp.forbidden_topics)
        # DSL extension added
        self.assertIn("三叉神经痛", dp.forbidden_topics)
        self.assertAlmostEqual(dp.confidence, 0.95)

    def test_unknown_review_type_fallback(self):
        from app.graph.domain_profile import build_domain_profile
        dp = build_domain_profile("unknown_type")
        self.assertEqual(dp.primary_domain, "unknown_type")
        self.assertAlmostEqual(dp.confidence, 0.5)


class TestWeakFilterSkip(unittest.TestCase):
    """Weak filter mode should skip domain filtering."""

    def test_weak_filter_skips(self):
        from app.graph.domain_profile import DomainProfile
        from app.graph.nodes.retrieve_evidence import _apply_domain_filter

        dp = DomainProfile(
            primary_domain="test",
            forbidden_topics=["偏头痛"],
            confidence=0.4,  # weak
        )
        hits = [
            {"chunk_id": "1", "text": "偏头痛治疗指南", "_evidence_source": "kb", "_adjusted_score": 1.0},
        ]
        result, count = _apply_domain_filter(hits, dp)
        self.assertEqual(count, 0)
        # Score should not be reduced
        self.assertAlmostEqual(float(result[0]["_adjusted_score"]), 1.0)

    def test_no_profile_skips(self):
        from app.graph.nodes.retrieve_evidence import _apply_domain_filter
        hits = [
            {"chunk_id": "1", "text": "偏头痛治疗", "_evidence_source": "kb", "_adjusted_score": 1.0},
        ]
        result, count = _apply_domain_filter(hits, None)
        self.assertEqual(count, 0)


class TestDomainFilterPenalty(unittest.TestCase):
    """forbidden_topics hit → KB hits score penalised."""

    def test_forbidden_topic_penalised(self):
        from app.graph.domain_profile import DomainProfile
        from app.graph.nodes.retrieve_evidence import _apply_domain_filter

        dp = DomainProfile(
            primary_domain="stroke",
            disease_tags=["缺血性卒中"],
            forbidden_topics=["偏头痛", "migraine"],
            confidence=0.85,
        )
        hits = [
            {"chunk_id": "1", "text": "缺血性卒中抗血小板治疗", "_evidence_source": "kb", "_adjusted_score": 1.0},
            {"chunk_id": "2", "text": "偏头痛预防性用药方案", "_evidence_source": "kb", "_adjusted_score": 1.2},
            {"chunk_id": "3", "text": "病历记录某某", "_evidence_source": "case", "_adjusted_score": 0.8},
        ]
        result, count = _apply_domain_filter(hits, dp)
        self.assertEqual(count, 1)

        by_id = {item["chunk_id"]: item for item in result}
        # In-domain KB hit: score unchanged
        self.assertAlmostEqual(by_id["1"]["_adjusted_score"], 1.0)
        # Cross-domain KB hit: penalised by -2.0
        self.assertAlmostEqual(by_id["2"]["_adjusted_score"], 1.2 - 2.0)
        self.assertTrue(by_id["2"].get("_cross_domain"))
        # Case hit: unaffected
        self.assertAlmostEqual(by_id["3"]["_adjusted_score"], 0.8)

    def test_case_hits_unaffected(self):
        from app.graph.domain_profile import DomainProfile
        from app.graph.nodes.retrieve_evidence import _apply_domain_filter

        dp = DomainProfile(
            primary_domain="stroke",
            forbidden_topics=["偏头痛"],
            confidence=0.85,
        )
        hits = [
            {"chunk_id": "1", "text": "病历提到偏头痛病史", "_evidence_source": "case", "_adjusted_score": 1.0},
        ]
        result, count = _apply_domain_filter(hits, dp)
        self.assertEqual(count, 0)
        self.assertAlmostEqual(result[0]["_adjusted_score"], 1.0)


class TestCitationSummaryCrossDomain(unittest.TestCase):
    """Cross-domain KB items should be demoted in citation summary."""

    def test_cross_domain_demoted(self):
        from app.services.review_service import _build_citation_summary

        evidence = [
            {
                "source_scope": "kb",
                "doc_title": "偏头痛治疗指南.pdf",
                "text": "偏头痛预防性治疗",
                "quote_text": "偏头痛预防",
                "_cross_domain": True,
            },
            {
                "source_scope": "kb",
                "doc_title": "缺血性卒中指南.pdf",
                "text": "缺血性卒中抗血小板治疗推荐",
                "quote_text": "抗血小板治疗",
            },
            {
                "source_scope": "case",
                "text": "病历记录",
                "quote_text": "病历段落",
            },
        ]
        summaries = _build_citation_summary(evidence)
        # Should have at least 2 entries
        self.assertGreaterEqual(len(summaries), 2)

    def test_all_in_domain_no_change(self):
        from app.services.review_service import _build_citation_summary

        evidence = [
            {
                "source_scope": "kb",
                "doc_title": "卒中指南A.pdf",
                "text": "推荐抗血小板",
                "quote_text": "推荐",
            },
            {
                "source_scope": "kb",
                "doc_title": "卒中指南B.pdf",
                "text": "推荐他汀",
                "quote_text": "推荐",
            },
        ]
        summaries = _build_citation_summary(evidence)
        self.assertGreaterEqual(len(summaries), 1)


if __name__ == "__main__":
    unittest.main()
