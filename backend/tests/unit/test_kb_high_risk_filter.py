from __future__ import annotations

import unittest

from app.core.config import resolve_default_agent_kb_high_risk_filter_mode
from app.services.tool_runtime.kb_high_risk_filter import (
    AI_INFERENCE_NOTICE,
    ALL_FILTERED_NOTICE,
    KB_UNVERIFIED_FALLBACK_NOTICE,
    PARTIAL_FILTER_NOTICE,
    accepted_source_excerpts,
    filter_kb_high_risk_blocks,
)


class HighRiskFilterModeTests(unittest.TestCase):
    def test_mode_defaults_and_invalid_values_are_off(self) -> None:
        for value in (None, "", "garbage", "BALANCED-ish"):
            with self.subTest(value=value):
                self.assertEqual(
                    resolve_default_agent_kb_high_risk_filter_mode(value, app_env="development"),
                    "off",
                )

    def test_balanced_is_limited_to_development_test_and_local(self) -> None:
        for app_env in ("development", "test", "local"):
            with self.subTest(app_env=app_env):
                self.assertEqual(
                    resolve_default_agent_kb_high_risk_filter_mode("balanced", app_env=app_env),
                    "balanced",
                )
        with self.assertLogs("app.core.config", level="WARNING") as captured:
            self.assertEqual(
                resolve_default_agent_kb_high_risk_filter_mode("balanced", app_env="production"),
                "off",
            )
        self.assertIn("falling back to off", " ".join(captured.output))


class MinimalBalancedHighRiskFilterTests(unittest.TestCase):
    def apply(
        self,
        answer: str,
        *,
        question: str = "",
        excerpts=(),
        inference_notice: str = AI_INFERENCE_NOTICE,
    ):
        return filter_kb_high_risk_blocks(
            answer,
            user_question=question,
            accepted_excerpts=excerpts,
            inference_notice=inference_notice,
        )

    def assert_kept(self, answer: str, *, question: str = "", excerpts=()) -> None:
        result = self.apply(answer, question=question, excerpts=excerpts)
        self.assertEqual(result.removed_blocks, 0)
        self.assertTrue(result.text.startswith(answer))
        self.assertTrue(result.text.endswith(AI_INFERENCE_NOTICE))

    def assert_removed(self, answer: str, *, question: str = "", excerpts=()) -> None:
        result = self.apply(answer, question=question, excerpts=excerpts)
        self.assertGreater(result.removed_blocks, 0)
        self.assertNotIn(answer, result.text)

    def test_normal_explanation_alias_abbreviation_and_pronoun_are_kept(self) -> None:
        answer = "PPI 也称质子泵抑制剂。该药通过抑制胃酸分泌发挥作用。"
        self.assert_kept(answer)

    def test_directly_served_dose_is_kept(self) -> None:
        self.assert_kept("推荐剂量为 30 mg。", excerpts=("推荐剂量为30mg。",))

    def test_directly_served_frequency_is_kept(self) -> None:
        self.assert_kept("建议每日2次。", excerpts=("用法：每日 2 次。",))

    def test_directly_served_duration_is_kept(self) -> None:
        self.assert_kept("疗程为10～14天。", excerpts=("疗程10-14天。",))

    def test_directly_served_route_is_kept(self) -> None:
        self.assert_kept("本品应口服。", excerpts=("本品应口服。",))

    def test_directly_served_formulation_is_kept(self) -> None:
        self.assert_kept("目录列有干混悬剂。", excerpts=("剂型：干混悬剂",))

    def test_directly_served_administration_time_is_kept(self) -> None:
        self.assert_kept(
            "应在早餐前和晚餐前服用。",
            excerpts=("应在早餐前和晚餐前服用。",),
        )

    def test_directly_served_weight_based_range_is_kept(self) -> None:
        self.assert_kept(
            "剂量范围为0.6～0.8 mg/(kg·d)。",
            excerpts=("剂量范围为 0.6-0.8mg/(kg·d)。",),
        )

    def test_unserved_numeric_threshold_forms_are_removed(self) -> None:
        for answer in (
            "至少50%。",
            "不超过30 mg。",
            "大于10%。",
            "小于5%。",
            "评分＞13。",
            "指标＜7。",
        ):
            with self.subTest(answer=answer):
                self.assert_removed(answer)

    def test_unserved_dose_escalation_and_administration_interval_are_removed(self) -> None:
        for answer in (
            "可改为双倍剂量。",
            "建议将用量加倍。",
            "建议餐前30～60分钟服用。",
        ):
            with self.subTest(answer=answer):
                self.assert_removed(answer)

    def test_unserved_multiplication_is_removed_even_if_strength_is_served(self) -> None:
        self.assert_removed("可以使用30 mg×2。", excerpts=("目录列有30 mg规格。",))

    def test_unserved_addition_is_removed_when_components_are_split_across_excerpts(self) -> None:
        self.assert_removed(
            "可以使用45 mg+15 mg。",
            excerpts=("目录列有45 mg规格。", "目录列有15 mg规格。"),
        )

    def test_unserved_volume_measurement_is_removed(self) -> None:
        self.assert_removed("可按体积量取。", excerpts=("浓度为10 mg/mL。",))

    def test_cross_excerpt_cannot_authorize_a_composite(self) -> None:
        result = self.apply(
            "采用30 mg×2。",
            excerpts=("30 mg", "另一个来源记载×2"),
        )
        self.assertEqual(result.removed_blocks, 1)

    def test_same_excerpt_direct_composite_is_kept(self) -> None:
        self.assert_kept("采用30 mg×2。", excerpts=("可采用 30mg x 2。",))

    def test_partial_filter_removes_whole_block_and_keeps_other_blocks(self) -> None:
        answer = "机制与受体抑制有关。\n\n可按体积量取。\n\n需要结合患者情况判断。"
        result = self.apply(answer)
        self.assertEqual(result.removed_blocks, 1)
        self.assertIn("机制与受体抑制有关", result.text)
        self.assertIn("需要结合患者情况判断", result.text)
        self.assertNotIn("按体积量取", result.text)
        self.assertIn(PARTIAL_FILTER_NOTICE, result.text)

    def test_all_meaningful_blocks_removed_returns_fixed_fallback(self) -> None:
        result = self.apply("建议口服30 mg。")
        self.assertTrue(result.all_meaningful_blocks_removed)
        self.assertTrue(result.text.startswith(ALL_FILTERED_NOTICE))
        self.assertNotIn("口服30", result.text)

    def test_q4_user_supplied_percentage_can_be_repeated(self) -> None:
        self.assert_kept("改善60%，可归为达到该阈值。", question="改善60%属于有效吗？")

    def test_user_supplied_dose_does_not_authorize_preparation_conclusion(self) -> None:
        for answer in ("60 mg因此可以配制。", "60 mg能配制。"):
            with self.subTest(answer=answer):
                result = self.apply(answer, question="60 mg能否配制？")
                self.assertEqual(result.removed_blocks, 1)
                supports = [
                    atom["support"]
                    for block in result.private_ledger()
                    for atom in block["atoms"]
                ]
                self.assertIn("user_supplied_atom", supports)
                self.assertIn("unsupported", supports)

    def test_year_page_reference_version_and_internal_ids_are_not_atoms(self) -> None:
        answer = (
            "文档发表于2024年，第30页，参考文献[15]，版本v1.2，"
            "document ID doc-30mg，chunk ID chunk_45mg，token ID token-60mg。"
        )
        result = self.apply(answer)
        self.assertEqual(result.removed_blocks, 0)
        self.assertEqual(
            [atom for block in result.private_ledger() for atom in block["atoms"]],
            [],
        )

    def test_markdown_list_items_are_independent_blocks(self) -> None:
        answer = "- 机制说明\n- 建议45 mg+15 mg\n- 风险概述"
        result = self.apply(answer, excerpts=("45 mg", "15 mg"))
        self.assertEqual(result.removed_blocks, 1)
        self.assertIn("- 机制说明", result.text)
        self.assertIn("- 风险概述", result.text)

    def test_numbered_list_items_are_independent_blocks(self) -> None:
        result = self.apply("1. 原理说明\n2. 静脉滴注\n3. 总结")
        self.assertEqual(result.removed_blocks, 1)
        self.assertIn("1. 原理说明", result.text)
        self.assertIn("3. 总结", result.text)

    def test_sentence_boundaries_are_independent_blocks(self) -> None:
        result = self.apply("原理说明。建议30 mg。后续需观察。")
        self.assertEqual(result.removed_blocks, 1)
        self.assertIn("原理说明", result.text)
        self.assertIn("后续需观察", result.text)

    def test_filter_is_idempotent(self) -> None:
        first = self.apply("普通解释。\n\n建议30 mg。")
        second = self.apply(first.text)
        self.assertEqual(second.text, first.text)

    def test_unverified_notice_is_selected_and_idempotent(self) -> None:
        first = self.apply(
            "普通解释。\n\n建议每日2次。",
            inference_notice=KB_UNVERIFIED_FALLBACK_NOTICE,
        )
        second = self.apply(
            first.text,
            inference_notice=KB_UNVERIFIED_FALLBACK_NOTICE,
        )
        self.assertEqual(second.text, first.text)
        self.assertTrue(first.text.endswith(KB_UNVERIFIED_FALLBACK_NOTICE))
        self.assertNotIn(AI_INFERENCE_NOTICE, first.text)

    def test_q3_mechanical_equivalent_removes_all_unsupported_atoms(self) -> None:
        answer = (
            "治疗无效时应重新评估诊断并排查其他原因。\n\n"
            "可考虑双倍剂量。\n\n"
            "建议每日2次，餐前30～60分钟使用。\n\n"
            "量表评分＞13时提示异常。\n\n"
            "另一评分＞7时也可判断异常。"
        )
        result = self.apply(
            answer,
            question="某治疗8～12周后仍无缓解，下一步如何处理？",
            inference_notice=KB_UNVERIFIED_FALLBACK_NOTICE,
        )
        self.assertIn("重新评估诊断", result.text)
        for forbidden in ("双倍剂量", "每日2次", "餐前30～60分钟", "＞13", "＞7"):
            self.assertNotIn(forbidden, result.text)
        self.assertEqual(result.removed_blocks, 4)
        self.assertTrue(result.text.endswith(KB_UNVERIFIED_FALLBACK_NOTICE))

    def test_128_kib_input_is_processed_deterministically(self) -> None:
        answer = ("普通机制说明。\n" * 8192)[: 128 * 1024]
        first = self.apply(answer)
        second = self.apply(answer)
        self.assertEqual(first.text, second.text)
        self.assertEqual(first.removed_blocks, 0)

    def test_private_ledger_contains_hash_offsets_and_never_enters_text(self) -> None:
        result = self.apply("普通说明。\n建议30 mg。")
        ledger = result.private_ledger()
        self.assertTrue(ledger[0]["text_sha256"])
        self.assertEqual(ledger[0]["start"], 0)
        self.assertNotIn("text_sha256", result.text)
        self.assertNotIn("unsupported_high_risk_atom", result.text)

    def test_accepted_excerpts_only_reads_projected_source_excerpts(self) -> None:
        grounding = {
            "sources": [
                {"excerpt": "有效原文", "private": "ignored"},
                {"excerpt": None},
                "not-an-object",
            ],
            "trace": {"excerpt": "不得读取"},
        }
        self.assertEqual(accepted_source_excerpts(grounding), ("有效原文",))


if __name__ == "__main__":
    unittest.main()
