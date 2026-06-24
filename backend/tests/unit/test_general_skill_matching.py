"""Tests for general skill matching logic.

Pure-function tests (no DB/mock required) for _tokenize, _bm25_score,
_parse_tags, _rank_skills, and _resolve_general_skill decision flow.
Includes semantic rerank and embedding fallback tests.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.general_task_service import (
    _bm25_score,
    _newest,
    _parse_tags,
    _rank_skills,
    _resolve_general_skill,
    _tokenize,
)


# ─── _tokenize tests ────────────────────────────────────────────────


class TestTokenize(unittest.TestCase):

    def test_tokenize_english(self):
        result = _tokenize("PDF extractor")
        self.assertIn("pdf", result)
        self.assertIn("extractor", result)

    def test_tokenize_chinese_words(self):
        """jieba should produce multi-char words, not single chars."""
        result = _tokenize("提取文本")
        self.assertIn("提取", result)
        self.assertIn("文本", result)
        # Should NOT contain single chars
        self.assertNotIn("提", result)
        self.assertNotIn("取", result)

    def test_tokenize_mixed(self):
        result = _tokenize("PDF文本")
        self.assertIn("pdf", result)
        self.assertIn("文本", result)

    def test_tokenize_symbols_only(self):
        self.assertEqual(_tokenize("!!!"), [])

    def test_tokenize_preserves_numbers(self):
        result = _tokenize("波音737介绍PPT")
        self.assertIn("737", result)
        self.assertIn("ppt", result)
        self.assertIn("波音", result)
        self.assertIn("介绍", result)

    def test_tokenize_preserves_alphanumeric_mixed(self):
        result = _tokenize("A4公文模板")
        self.assertIn("a4", result)
        self.assertIn("公文", result)
        self.assertIn("模板", result)

    def test_tokenize_stopwords_filtered(self):
        """Common stopwords like 的、了、在 should be filtered."""
        result = _tokenize("帮我提取一个PDF的文本")
        self.assertNotIn("帮", result)
        self.assertNotIn("我", result)
        self.assertNotIn("的", result)
        self.assertNotIn("一", result)
        self.assertIn("pdf", result)

    def test_tokenize_cpp(self):
        """C++ should be preserved as a token."""
        result = _tokenize("C++代码审查")
        self.assertIn("c++", result)


# ─── _bm25_score tests ──────────────────────────────────────────────


class TestBm25Score(unittest.TestCase):

    def test_bm25_exact_match(self):
        tokens = ["pdf", "extractor"]
        score, matched = _bm25_score(tokens, ["pdf", "extractor", "tool"])
        self.assertGreater(score, 0)
        self.assertEqual(matched, 2)

    def test_bm25_no_match(self):
        score, matched = _bm25_score(["pdf"], ["canvas", "design"])
        self.assertEqual(score, 0.0)
        self.assertEqual(matched, 0)

    def test_bm25_empty_doc(self):
        score, matched = _bm25_score(["pdf"], [])
        self.assertEqual(score, 0.0)
        self.assertEqual(matched, 0)

    def test_bm25_repeated_term_saturates(self):
        """Higher tf → higher score, but saturates via tf/(tf+1.2)."""
        score1, _ = _bm25_score(["pdf"], ["pdf"])
        score2, _ = _bm25_score(["pdf"], ["pdf", "pdf", "pdf"])
        self.assertGreater(score2, score1)
        self.assertLess(score2, 1.0)


# ─── _parse_tags tests ──────────────────────────────────────────────


class TestParseTags(unittest.TestCase):

    def test_parse_tags_json_string(self):
        self.assertEqual(_parse_tags('["pdf", "text"]'), ["pdf", "text"])

    def test_parse_tags_already_list(self):
        self.assertEqual(_parse_tags(["pdf", "text"]), ["pdf", "text"])

    def test_parse_tags_none(self):
        self.assertEqual(_parse_tags(None), [])

    def test_parse_tags_invalid_json(self):
        self.assertEqual(_parse_tags("not json"), [])

    def test_parse_tags_non_string_elements(self):
        self.assertEqual(_parse_tags([1, 2, None]), ["1", "2", "None"])


# ─── _rank_skills tests ─────────────────────────────────────────────


def _make_candidate(skill_id, skill_name, updated_at="2026-01-01T00:00:00",
                    display_name=None, display_description=None,
                    clinical_intent=None, tags=None):
    return {
        "skill_id": skill_id,
        "skill_name": skill_name,
        "updated_at": updated_at,
        "display_name": display_name,
        "display_description": display_description,
        "clinical_intent": clinical_intent,
        "tags": tags,
    }


class TestRankSkills(unittest.TestCase):

    @patch("app.services.general_task_service.get_settings")
    def test_rank_pdf_vs_canvas(self, mock_settings):
        """'提取PDF' should rank pdf-text-extractor first."""
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=False)
        candidates = [
            _make_candidate("sk-canvas", "canvas-design",
                            display_description="设计海报和画布"),
            _make_candidate("sk-pdf", "pdf-text-extractor",
                            display_description="提取PDF文本内容"),
        ]
        ranked = _rank_skills(candidates, "提取PDF")
        self.assertEqual(ranked[0]["skill_id"], "sk-pdf")

    @patch("app.services.general_task_service.get_settings")
    def test_rank_canvas_vs_pdf(self, mock_settings):
        """'设计海报' should rank canvas-design first."""
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=False)
        candidates = [
            _make_candidate("sk-pdf", "pdf-text-extractor",
                            display_description="提取PDF文本内容"),
            _make_candidate("sk-canvas", "canvas-design",
                            display_description="设计海报和画布",
                            tags='["design", "poster", "海报"]'),
        ]
        ranked = _rank_skills(candidates, "设计海报")
        self.assertEqual(ranked[0]["skill_id"], "sk-canvas")

    @patch("app.services.general_task_service.get_settings")
    def test_rank_ppt_vs_gongwen(self, mock_settings):
        """'波音737介绍PPT' should rank PPT skill over 公文 skill."""
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=False)
        candidates = [
            _make_candidate("sk-gongwen", "公文生成A",
                            display_description="生成政府公文"),
            _make_candidate("sk-ppt", "学术演讲PPT制作",
                            display_description="制作学术演讲幻灯片",
                            tags='["PPT", "演讲", "幻灯片"]'),
        ]
        ranked = _rank_skills(candidates, "帮我做一个波音737的PPT")
        self.assertEqual(ranked[0]["skill_id"], "sk-ppt")

    @patch("app.services.general_task_service.get_settings")
    def test_rank_empty_query_all_zero(self, mock_settings):
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=False)
        candidates = [
            _make_candidate("sk-a", "skill-a"),
            _make_candidate("sk-b", "skill-b"),
        ]
        ranked = _rank_skills(candidates, "")
        for c in ranked:
            self.assertEqual(c["_score"], 0.0)

    @patch("app.services.general_task_service.get_settings")
    def test_rank_tie_prefers_newer(self, mock_settings):
        """Same score → newer updated_at wins."""
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=False)
        candidates = [
            _make_candidate("sk-old", "generic-tool",
                            updated_at="2025-01-01T00:00:00"),
            _make_candidate("sk-new", "generic-tool",
                            updated_at="2026-01-01T00:00:00"),
        ]
        ranked = _rank_skills(candidates, "generic tool")
        self.assertEqual(ranked[0]["skill_id"], "sk-new")

    @patch("app.services.general_task_service.get_settings")
    def test_rank_tags_contribute_to_score(self, mock_settings):
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=False)
        candidates = [
            _make_candidate("sk-no-tags", "tool-a"),
            _make_candidate("sk-with-tags", "tool-b",
                            tags='["pdf", "extraction"]'),
        ]
        ranked = _rank_skills(candidates, "pdf extraction")
        self.assertEqual(ranked[0]["skill_id"], "sk-with-tags")
        self.assertGreater(ranked[0]["_score"], ranked[1]["_score"])


# ─── Broad-word / no-match tests ────────────────────────────────────


class TestBroadWordNoMatch(unittest.TestCase):
    """Broad/generic queries should not mis-match specific skills."""

    @patch("app.services.general_task_service.get_settings")
    def test_broad_word_template(self, mock_settings):
        """'生成一个模板' — stopwords filtered, '模板' alone shouldn't strongly match."""
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=False)
        candidates = [
            _make_candidate("sk-ppt", "学术演讲PPT制作",
                            display_description="制作学术演讲幻灯片"),
            _make_candidate("sk-gongwen", "公文生成A",
                            display_description="生成政府公文"),
        ]
        ranked = _rank_skills(candidates, "生成一个模板")
        # Either both score 0 (correct), or at least no strong mis-match
        # Key: "生成" is a stopword, "模板" doesn't appear in either skill
        # So both should score 0 → recency fallback
        for c in ranked:
            self.assertEqual(c["_lexical_score"], 0.0,
                             f"{c['skill_name']} should not match '生成一个模板'")

    @patch("app.services.general_task_service.get_settings")
    def test_ultra_broad_query(self, mock_settings):
        """'做个东西' — all stopwords, should score 0."""
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=False)
        candidates = [
            _make_candidate("sk-a", "任意技能A"),
            _make_candidate("sk-b", "任意技能B"),
        ]
        ranked = _rank_skills(candidates, "做个东西")
        for c in ranked:
            self.assertEqual(c["_lexical_score"], 0.0)


# ─── _resolve_general_skill decision flow ────────────────────────────


class TestResolveGeneralSkill(unittest.TestCase):

    @patch("app.services.general_task_service.fetch_all", return_value=[])
    def test_resolve_no_candidates(self, mock_fetch):
        result = _resolve_general_skill(MagicMock())
        self.assertEqual(result, (None, "auto"))

    @patch("app.services.general_task_service.fetch_all", return_value=[])
    def test_resolve_sql_excludes_default_agent_substrate(self, mock_fetch):
        _resolve_general_skill(MagicMock(), input_text="hello", user_id="u1", is_admin=True)
        sql = mock_fetch.call_args.args[1]
        self.assertIn("default_chat_agent", sql)

    @patch("app.services.general_task_service.fetch_all")
    def test_resolve_single(self, mock_fetch):
        mock_fetch.return_value = [
            _make_candidate("sk-only", "only-skill"),
        ]
        skill_id, method = _resolve_general_skill(MagicMock())
        self.assertEqual(skill_id, "sk-only")
        self.assertEqual(method, "auto_single")

    @patch("app.services.general_task_service.fetch_all")
    def test_resolve_empty_input_recency(self, mock_fetch):
        mock_fetch.return_value = [
            _make_candidate("sk-old", "old", updated_at="2025-01-01T00:00:00"),
            _make_candidate("sk-new", "new", updated_at="2026-01-01T00:00:00"),
        ]
        skill_id, method = _resolve_general_skill(MagicMock(), input_text="")
        self.assertEqual(skill_id, "sk-new")
        self.assertEqual(method, "auto_recency")

    @patch("app.services.general_task_service.get_settings")
    @patch("app.services.general_task_service.fetch_all")
    def test_resolve_keyword_picks_correct(self, mock_fetch, mock_settings):
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=False)
        mock_fetch.return_value = [
            _make_candidate("sk-canvas", "canvas-design",
                            display_description="设计海报"),
            _make_candidate("sk-pdf", "pdf-text-extractor",
                            display_description="提取PDF"),
        ]
        skill_id, method = _resolve_general_skill(MagicMock(), input_text="提取PDF文本")
        self.assertEqual(skill_id, "sk-pdf")
        self.assertEqual(method, "auto_keyword")

    @patch("app.services.general_task_service.get_settings")
    @patch("app.services.general_task_service.fetch_all")
    def test_resolve_no_match_falls_back_to_recency(self, mock_fetch, mock_settings):
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=False)
        mock_fetch.return_value = [
            _make_candidate("sk-a", "skill-a", updated_at="2025-01-01T00:00:00"),
            _make_candidate("sk-b", "skill-b", updated_at="2026-06-01T00:00:00"),
        ]
        skill_id, method = _resolve_general_skill(MagicMock(), input_text="完全无关的内容xyz")
        self.assertEqual(method, "auto_recency")
        self.assertEqual(skill_id, "sk-b")


# ─── Semantic rerank / embedding fallback tests ──────────────────────


class TestSemanticRerank(unittest.TestCase):

    @patch("app.services.general_task_service.get_settings")
    def test_semantic_rerank_disabled(self, mock_settings):
        """When SKILL_MATCH_SEMANTIC_RERANK=false, no embedding call."""
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=False)
        candidates = [
            _make_candidate("sk-a", "学术演讲PPT制作",
                            display_description="制作学术演讲幻灯片",
                            tags='["PPT"]'),
        ]
        ranked = _rank_skills(candidates, "做PPT")
        # Should still work via lexical only
        self.assertGreater(ranked[0]["_lexical_score"], 0)
        # No _ranking_score set (semantic not run)
        self.assertNotIn("_ranking_score", ranked[0])

    @patch("app.llm.embedding.embed_texts_with_status")
    @patch("app.services.general_task_service.get_settings")
    def test_semantic_rerank_timeout_fallback(self, mock_settings, mock_embed):
        """Embedding timeout → falls back to lexical-only."""
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=True)
        mock_embed.return_value = ([[0.0] * 10], "timeout")

        candidates = [
            _make_candidate("sk-a", "学术演讲PPT制作", tags='["PPT"]'),
            _make_candidate("sk-b", "公文生成A"),
        ]
        ranked = _rank_skills(candidates, "做PPT")
        # Should still return results (lexical fallback)
        self.assertGreater(ranked[0]["_lexical_score"], 0)

    @patch("app.llm.embedding.embed_texts_with_status")
    @patch("app.services.general_task_service.get_settings")
    def test_semantic_rerank_placeholder_fallback(self, mock_settings, mock_embed):
        """Placeholder embedding → falls back to lexical-only."""
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=True)
        mock_embed.return_value = ([[0.0] * 10], "placeholder")

        candidates = [
            _make_candidate("sk-a", "学术演讲PPT制作", tags='["PPT"]'),
        ]
        ranked = _rank_skills(candidates, "做PPT")
        self.assertNotIn("_ranking_score", ranked[0])

    @patch("app.llm.embedding.embed_texts_with_status")
    @patch("app.services.general_task_service.get_settings")
    def test_semantic_rerank_error_fallback(self, mock_settings, mock_embed):
        """Embedding error → falls back to lexical-only."""
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=True)
        mock_embed.return_value = ([[0.0] * 10], "error")

        candidates = [
            _make_candidate("sk-a", "学术演讲PPT制作", tags='["PPT"]'),
        ]
        ranked = _rank_skills(candidates, "做PPT")
        self.assertNotIn("_ranking_score", ranked[0])

    @patch("app.llm.embedding.embed_texts_with_status")
    @patch("app.services.general_task_service.get_settings")
    def test_semantic_rerank_uses_highest_lexical_hits_for_top_k(self, mock_settings, mock_embed):
        """Top-k rerank should be chosen by lexical score, not original DB order."""
        mock_settings.return_value = MagicMock(skill_match_semantic_rerank=True)
        mock_embed.return_value = (
            [[1.0, 0.0], [1.0, 0.0]] + [[0.0, 1.0]] * 9,
            "remote_ok",
        )

        candidates = [
            _make_candidate(
                f"sk-noise-{i:02d}",
                f"noise-{i}",
                updated_at=f"2026-01-{i:02d}T00:00:00",
                display_description="ppt",
            )
            for i in range(1, 11)
        ]
        candidates.append(
            _make_candidate(
                "sk-best",
                "best-ppt-skill",
                updated_at="2026-01-31T00:00:00",
                display_description="ppt ppt ppt",
            )
        )

        ranked = _rank_skills(candidates, "ppt")
        self.assertEqual(ranked[0]["skill_id"], "sk-best")
        self.assertEqual(ranked[0]["_ranking_score"], 1.0)


if __name__ == "__main__":
    unittest.main()
