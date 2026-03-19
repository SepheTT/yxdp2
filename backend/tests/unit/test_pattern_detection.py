"""Unit tests for pattern detection engine and normalize_skill_meta."""
from __future__ import annotations

import unittest

from app.skills_runtime.skillmd_parser import (
    VALID_PATTERNS,
    _normalize_pattern_list,
    _strip_fenced_blocks,
    detect_patterns,
    normalize_skill_meta,
)


class TestNormalizePatternList(unittest.TestCase):
    def test_filters_invalid(self):
        self.assertEqual(_normalize_pattern_list(["reviewer", "bogus", "pipeline"]),
                         ["pipeline", "reviewer"])

    def test_deduplicates(self):
        self.assertEqual(_normalize_pattern_list(["reviewer", "reviewer"]), ["reviewer"])

    def test_sorts_by_priority(self):
        self.assertEqual(
            _normalize_pattern_list(["generator", "pipeline", "reviewer"]),
            ["pipeline", "reviewer", "generator"],
        )

    def test_non_string_ignored(self):
        self.assertEqual(_normalize_pattern_list([123, None, "reviewer"]), ["reviewer"])

    def test_empty(self):
        self.assertEqual(_normalize_pattern_list([]), [])


class TestStripFencedBlocks(unittest.TestCase):
    def test_removes_code_fence(self):
        text = "before\n```python\nStep 1\n```\nafter"
        result = _strip_fenced_blocks(text)
        self.assertNotIn("Step 1", result)
        self.assertIn("before", result)
        self.assertIn("after", result)

    def test_removes_blockquote(self):
        text = "normal\n> ## Step 1 quoted\nnext"
        result = _strip_fenced_blocks(text)
        self.assertNotIn("Step 1", result)

    def test_removes_inline_code(self):
        text = "use `search_skill_kb` tool"
        result = _strip_fenced_blocks(text)
        self.assertNotIn("search_skill_kb", result)


class TestDetectPatterns(unittest.TestCase):
    # --- Pipeline ---
    def test_pipeline_two_steps(self):
        body = "## Step 1 — Read\nDo things\n## Step 2 — Write\nMore things"
        self.assertIn("pipeline", detect_patterns({}, body))

    def test_pipeline_chinese(self):
        body = "## 步骤 1 — 读取\n...\n## 步骤 2 — 写入\n..."
        self.assertIn("pipeline", detect_patterns({}, body))

    def test_pipeline_one_step_not_enough(self):
        body = "## Step 1 — Only one"
        self.assertNotIn("pipeline", detect_patterns({}, body))

    def test_pipeline_in_code_fence_ignored(self):
        body = "```\n## Step 1\n## Step 2\n```\nNormal text"
        self.assertNotIn("pipeline", detect_patterns({}, body))

    # --- Reviewer ---
    def test_reviewer_numbered_list_with_review_kw(self):
        body = (
            "按以下清单检查：\n"
            "1. SQL 注入 → severity: error\n"
            "2. 硬编码密钥 → severity: error\n"
            "3. 未使用 import → severity: info\n"
        )
        self.assertIn("reviewer", detect_patterns({}, body))

    def test_reviewer_numbered_list_without_keywords(self):
        body = "1. first item\n2. second item\n3. third item\n"
        self.assertNotIn("reviewer", detect_patterns({}, body))

    # --- Generator ---
    def test_generator_frontmatter_output_template(self):
        fm = {"output-template": "report.md"}
        self.assertIn("generator", detect_patterns(fm, ""))

    def test_generator_body_template_keywords(self):
        body = (
            "按以下模板输出：\n"
            "## 概述\n## 数据分析\n## 结论\n"
        )
        self.assertIn("generator", detect_patterns({}, body))

    def test_generator_not_triggered_by_steps(self):
        body = "template\n## Step 1\n## Step 2\n## Step 3\n"
        # Headings contain Step, so non_step_headings < 3
        self.assertNotIn("generator", detect_patterns({}, body))

    def test_generator_nested_metadata_output_format(self):
        fm = {"metadata": {"output-format": "markdown"}}
        self.assertIn("generator", detect_patterns(fm, ""))

    def test_generator_nested_metadata_output_template(self):
        fm = {"metadata": {"output-template": "report.md"}}
        self.assertIn("generator", detect_patterns(fm, ""))

    # --- Tool Wrapper ---
    def test_tool_wrapper_frontmatter_references(self):
        fm = {"references": ["guide.md"]}
        self.assertIn("tool-wrapper", detect_patterns(fm, ""))

    def test_tool_wrapper_nested_metadata_references(self):
        fm = {"metadata": {"references": ["guide.md"]}}
        self.assertIn("tool-wrapper", detect_patterns(fm, ""))

    def test_tool_wrapper_body_keywords(self):
        body = "使用 search_skill_kb 查询知识库，需要时查询相关内容"
        self.assertIn("tool-wrapper", detect_patterns({}, body))

    def test_tool_wrapper_single_keyword_not_enough(self):
        body = "search_skill_kb is available"
        self.assertNotIn("tool-wrapper", detect_patterns({}, body))

    # --- Inversion ---
    def test_inversion_phase_and_gate(self):
        body = "## Phase 1 — 需求收集\nQ1: xxx\n在执行前确认所有信息"
        self.assertIn("inversion", detect_patterns({}, body))

    def test_inversion_no_gate_keyword(self):
        body = "## Phase 1\nQ1: xxx"
        self.assertNotIn("inversion", detect_patterns({}, body))

    # --- Combination ---
    def test_combination_pipeline_reviewer(self):
        body = (
            "## Step 1 — 数据读取\n...\n"
            "## Step 2 — 质量审查\n"
            "按以下清单检查：\n"
            "1. 完整性 → error\n"
            "2. 一致性 → warning\n"
            "3. 格式 → info\n"
        )
        patterns = detect_patterns({}, body)
        self.assertIn("pipeline", patterns)
        self.assertIn("reviewer", patterns)

    # --- Case insensitive ---
    def test_case_insensitive_step(self):
        body = "## STEP 1\n...\n## STEP 2\n..."
        self.assertIn("pipeline", detect_patterns({}, body))


class TestNormalizeSkillMeta(unittest.TestCase):
    def test_basic_declared(self):
        meta = normalize_skill_meta("reviewer", {}, "", "frontmatter")
        self.assertEqual(meta["declared_patterns"], ["reviewer"])
        self.assertIn("reviewer", meta["detected_patterns"])
        self.assertEqual(meta["pattern_source"], "frontmatter")

    def test_declared_list(self):
        meta = normalize_skill_meta(["pipeline", "reviewer"], {}, "", "studio")
        self.assertEqual(meta["declared_patterns"], ["pipeline", "reviewer"])
        self.assertEqual(meta["pattern_source"], "studio")

    def test_declared_none(self):
        meta = normalize_skill_meta(None, {}, "", "api")
        self.assertEqual(meta["declared_patterns"], [])
        self.assertEqual(meta["pattern_source"], "none")

    def test_invalid_values_filtered(self):
        meta = normalize_skill_meta(["reviewer", "bogus"], {}, "", "studio")
        self.assertEqual(meta["declared_patterns"], ["reviewer"])

    def test_detected_includes_declared(self):
        meta = normalize_skill_meta(["generator"], {"output-template": "x"}, "", "frontmatter")
        self.assertIn("generator", meta["detected_patterns"])
        self.assertIn("generator", meta["declared_patterns"])

    def test_engine_extra_triggers_combined_source(self):
        body = "## Step 1\n...\n## Step 2\n..."
        meta = normalize_skill_meta(["reviewer"], {}, body, "studio")
        self.assertIn("pipeline", meta["detected_patterns"])
        self.assertIn("reviewer", meta["detected_patterns"])
        self.assertEqual(meta["pattern_source"], "studio+rule_engine")

    def test_empty_array_clears(self):
        meta = normalize_skill_meta([], {}, "", "studio")
        self.assertEqual(meta["declared_patterns"], [])

    def test_string_coercion(self):
        meta = normalize_skill_meta("pipeline", {}, "", "frontmatter")
        self.assertEqual(meta["declared_patterns"], ["pipeline"])

    def test_detected_at_present(self):
        meta = normalize_skill_meta(None, {}, "", "api")
        self.assertIn("detected_at", meta)
        self.assertIsInstance(meta["detected_at"], str)


if __name__ == "__main__":
    unittest.main()
