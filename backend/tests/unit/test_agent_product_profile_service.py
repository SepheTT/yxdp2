from __future__ import annotations

import unittest

from app.services.agent_product_profile_service import validate_agent_product_profile


def enabled_profile(**overrides):
    value = {
        "schema_version": "agent_product_profile_v1",
        "agent_enabled": True,
        "display_name": "处方点评助手",
        "short_description": "帮助药师完成处方合理性点评并整理依据。",
        "use_cases": ["门诊处方点评"],
        "product_category": "medication_review",
        "tags": ["药学"],
    }
    value.update(overrides)
    return value


class AgentProductProfileValidationTests(unittest.TestCase):
    def assert_code(self, raw, code):
        result = validate_agent_product_profile(raw)
        self.assertFalse(result["valid"])
        self.assertIn(code, {item["code"] for item in result["errors"]})

    def test_missing_and_non_object_are_distinct(self):
        self.assert_code(None, "agent_profile_missing")
        self.assert_code([], "agent_profile_not_object")

    def test_disabled_partial_draft_is_valid_and_trimmed(self):
        result = validate_agent_product_profile({
            "schema_version": "agent_product_profile_v1",
            "agent_enabled": False,
            "display_name": "  草稿名称  ",
        })
        self.assertTrue(result["valid"])
        self.assertEqual(result["profile"]["display_name"], "草稿名称")
        self.assertFalse(result["profile"]["agent_enabled"])

    def test_enabled_requires_complete_business_copy(self):
        self.assert_code(
            {"schema_version": "agent_product_profile_v1", "agent_enabled": True},
            "agent_profile_field_required",
        )

    def test_unknown_fields_and_wrong_category_are_rejected(self):
        self.assert_code(enabled_profile(generated_copy="forbidden"), "agent_profile_unknown_field")
        self.assert_code(enabled_profile(product_category="department_agent"), "agent_profile_category_invalid")

    def test_bounds_types_counts_and_duplicates_have_stable_codes(self):
        self.assert_code(enabled_profile(display_name="x"), "agent_profile_field_length_invalid")
        self.assert_code(enabled_profile(tags="药学"), "agent_profile_field_type_invalid")
        self.assert_code(enabled_profile(use_cases=[]), "agent_profile_item_count_invalid")
        self.assert_code(enabled_profile(tags=["药学", " 药学 "]), "agent_profile_duplicate_item")

    def test_service_preserves_internal_wording_and_order(self):
        result = validate_agent_product_profile(enabled_profile(
            use_cases=["先核对适应证", "再检查相互作用"],
            short_description="  保留作者内部  空格与表达，只裁剪首尾。  ",
        ))
        self.assertTrue(result["valid"])
        self.assertEqual(result["profile"]["use_cases"], ["先核对适应证", "再检查相互作用"])
        self.assertEqual(result["profile"]["short_description"], "保留作者内部  空格与表达，只裁剪首尾。")


if __name__ == "__main__":
    unittest.main()
