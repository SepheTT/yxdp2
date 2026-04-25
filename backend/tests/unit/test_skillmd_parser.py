"""Tests for skillmd_parser — SKILL.md parsing and profile inference."""
from __future__ import annotations

import unittest

from app.skills_runtime.skillmd_parser import SkillMdParseResult, parse_skill_md


_STANDARD_SKILL_MD = """\
---
name: File Organizer
description: Organize files in a directory by type
version: "1.0"
tags:
  - utility
  - files
author: Claude Community
license: MIT
---

You are a file organization assistant. When given a directory path, analyze the files...
"""

_PHARMA_SKILL_MD = """\
---
name: Stroke Review
description: 脑卒中二级预防用药点评
pharma-profile: medical_strict
pharma-review-type: stroke_medication_review
pharma-category: drug
tags:
  - pharma
---

# 脑卒中二级预防

## 点评规则
...
"""

_EXPLICIT_GENERAL_MD = """\
---
name: Translator
description: Multi-language translator
execution_profile: general_flexible
---

You are a translator...
"""

_IMPLICIT_PHARMA_MD = """\
---
name: PPI Review
description: PPI用药合理性评估
review_type: ppi_medication_review
---

# PPI 用药审核

规则...
"""

_NO_FRONTMATTER_MD = """\
# 脑卒中用药点评

这是一份没有 frontmatter 的 markdown。
"""

_MINIMAL_MD = """\
---
name: Minimal
description: Bare minimum
---

Body here.
"""

_DECLARATIVE_CASE_MD = """\
---
name: Medication Analysis
description: Review medication risks
skill_scope: case
capability_type: pharma_analysis
runtime_mode: default
pipeline:
  - parse_pdf
  - step: pre_retrieve_kb
    binding: pharma_kb_v1
    top_k: 30
  - catalog_evaluate
---

# Review
"""

_DECLARATIVE_BAD_PRIVATE_STEP_MD = """\
---
name: Medication Analysis
description: Review medication risks
skill_scope: case
capability_type: pharma_analysis
pipeline:
  - parse_pdf
  - populate_chart_assets
  - catalog_evaluate
---

# Review
"""


class TestParseSkillMd(unittest.TestCase):
    """Test parse_skill_md for various SKILL.md formats."""

    def test_standard_skill_md(self):
        """Standard SKILL.md (name+description only) → general_flexible."""
        result = parse_skill_md(_STANDARD_SKILL_MD)
        self.assertIsInstance(result, SkillMdParseResult)
        self.assertEqual(result.overrides["skill_name"], "File Organizer")
        self.assertEqual(result.overrides["execution_profile"], "general_flexible")
        self.assertFalse(result.is_pharma_skill)
        self.assertEqual(result.overrides.get("version_label"), "1.0")
        self.assertEqual(result.overrides.get("tags"), ["utility", "files"])
        self.assertEqual(result.overrides["extra_meta"]["author"], "Claude Community")
        self.assertEqual(result.overrides["extra_meta"]["license"], "MIT")
        self.assertIn("file organization assistant", result.body)
        self.assertEqual(result.full_content, _STANDARD_SKILL_MD)

    def test_pharma_skill_md(self):
        """Pharma SKILL.md (pharma-* fields) → medical_strict."""
        result = parse_skill_md(_PHARMA_SKILL_MD)
        self.assertTrue(result.is_pharma_skill)
        self.assertEqual(result.overrides["execution_profile"], "medical_strict")
        self.assertEqual(result.overrides["applicable_review_type"], "stroke_medication_review")
        self.assertEqual(result.overrides["skill_category"], "drug")

    def test_explicit_general_flexible(self):
        """Explicit execution_profile=general_flexible."""
        result = parse_skill_md(_EXPLICIT_GENERAL_MD)
        self.assertEqual(result.overrides["execution_profile"], "general_flexible")
        self.assertFalse(result.is_pharma_skill)

    def test_implicit_pharma_via_review_type(self):
        """Implicit medical_strict when review_type field present."""
        result = parse_skill_md(_IMPLICIT_PHARMA_MD)
        self.assertTrue(result.is_pharma_skill)
        self.assertEqual(result.overrides["execution_profile"], "medical_strict")
        self.assertEqual(result.overrides["applicable_review_type"], "ppi_medication_review")

    def test_no_frontmatter(self):
        """No frontmatter → empty overrides, warning."""
        result = parse_skill_md(_NO_FRONTMATTER_MD)
        self.assertEqual(result.frontmatter, {})
        self.assertEqual(result.overrides, {})
        self.assertFalse(result.is_pharma_skill)
        self.assertTrue(any("no frontmatter" in w for w in result.warnings))

    def test_minimal_defaults_to_general(self):
        """Minimal frontmatter (name+description only) → general_flexible."""
        result = parse_skill_md(_MINIMAL_MD)
        self.assertEqual(result.overrides["execution_profile"], "general_flexible")
        self.assertFalse(result.is_pharma_skill)

    def test_body_separation(self):
        """Body should not contain frontmatter."""
        result = parse_skill_md(_STANDARD_SKILL_MD)
        self.assertNotIn("---", result.body.strip()[:10])
        self.assertNotIn("name:", result.body)

    def test_full_content_preserved(self):
        """full_content should be the exact raw input."""
        result = parse_skill_md(_STANDARD_SKILL_MD)
        self.assertEqual(result.full_content, _STANDARD_SKILL_MD)

    def test_invalid_yaml_returns_empty(self):
        """Invalid YAML frontmatter returns empty frontmatter."""
        bad = "---\n: [invalid\n---\nbody"
        result = parse_skill_md(bad)
        self.assertEqual(result.frontmatter, {})

    def test_name_truncated_to_120(self):
        """Long name is truncated to 120 chars."""
        long_name = "A" * 200
        md = f"---\nname: {long_name}\ndescription: desc\n---\nbody"
        result = parse_skill_md(md)
        self.assertEqual(len(result.overrides["skill_name"]), 120)

    def test_declarative_case_skill_fields_and_pipeline(self):
        """V2 skill.md metadata is preserved for dynamic orchestration."""
        result = parse_skill_md(_DECLARATIVE_CASE_MD)
        self.assertEqual(result.overrides["skill_scope"], "case")
        self.assertEqual(result.overrides["capability_type"], "pharma_analysis")
        self.assertEqual(result.pipeline[0]["step"], "parse_pdf")
        self.assertEqual(result.pipeline[1]["step"], "pre_retrieve_kb")
        self.assertEqual(result.pipeline[1]["config"]["binding"], "pharma_kb_v1")
        self.assertEqual(result.pipeline[1]["config"]["top_k"], 30)
        self.assertEqual(
            result.overrides["skill_config"]["pipeline"],
            result.pipeline,
        )
        plan = result.overrides["skill_config"]["pipeline_plan"]
        self.assertTrue(plan["is_valid"])
        self.assertEqual(plan["steps"][0]["scope"], "shared")

    def test_non_chart_pipeline_warns_on_chart_qc_private_step(self):
        result = parse_skill_md(_DECLARATIVE_BAD_PRIVATE_STEP_MD)
        self.assertTrue(
            any("populate_chart_assets is only supported for: chart_qc" in warning for warning in result.warnings)
        )
        self.assertEqual(result.overrides["skill_config"]["pipeline_plan_status"], "invalid")


if __name__ == "__main__":
    unittest.main()
