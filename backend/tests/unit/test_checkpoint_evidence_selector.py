from __future__ import annotations

import copy
import unittest

from app.graph.nodes.checkpoint_evidence_selector import select_checkpoint_evidence_snippets


class CheckpointEvidenceSelectorTests(unittest.TestCase):
    def _policy(self) -> dict:
        return {
            "enabled": True,
            "mode": "checkpoint_snippets_v1",
            "applies_to_qc_lanes": ["content_qc", "core_system_qc"],
            "max_snippets_per_checkpoint": 2,
            "snippet_window_chars": 120,
            "max_selected_chars_per_batch": 500,
            "trace_max_chars": 4000,
        }

    def _unit(self, checkpoints: list[dict]) -> dict:
        return {
            "unit_id": "chart_qc_0519_unit_1_9",
            "unit_name": "0519·检查检验",
            "section_selectors": [
                {"by": "semantic_role", "values": ["diagnostic_report"], "required": False},
            ],
            "checkpoints": checkpoints,
        }

    def test_disabled_policy_keeps_current_prompt_path(self) -> None:
        result = select_checkpoint_evidence_snippets(
            unit=self._unit([]),
            checkpoints=[],
            section_files=[{"section_type": "检查检验报告", "text": "血红蛋白降低"}],
            role_map={"检查检验报告": ["diagnostic_report"]},
            policy={"enabled": False},
            fallback_section_texts="完整原文",
        )

        self.assertFalse(result["enabled"])
        self.assertFalse(result["use_selected_evidence"])
        self.assertEqual(result["prompt_text"], "")

    def test_all_checkpoints_hit_uses_selected_snippets_only(self) -> None:
        checkpoints = [
            {
                "id": "1.9.1",
                "qc_lane": "content_qc",
                "rule_name": "检查检验符合疾病诊断、治疗需要",
                "evidence_selectors": [
                    {
                        "keywords": ["血红蛋白", "检查检验"],
                        "section_roles": ["diagnostic_report"],
                    }
                ],
            },
            {
                "id": "1.9.2",
                "qc_lane": "content_qc",
                "rule_name": "异常检查检验结果及时处置",
                "evidence_selectors": [
                    {
                        "keywords": ["白细胞", "异常"],
                        "section_roles": ["diagnostic_report"],
                    }
                ],
            },
        ]
        sections = [
            {"section_type": "检查检验报告", "text": "血红蛋白 86g/L，提示贫血。白细胞 15.0，提示感染可能。"},
            {"section_type": "病程记录", "text": "这段不应进入 diagnostic_report selector。"},
        ]

        result = select_checkpoint_evidence_snippets(
            unit=self._unit(checkpoints),
            checkpoints=checkpoints,
            section_files=sections,
            role_map={
                "检查检验报告": ["diagnostic_report"],
                "病程记录": ["daily_progress_note"],
            },
            policy=self._policy(),
            fallback_section_texts="完整原文不应出现",
        )

        self.assertTrue(result["enabled"])
        self.assertTrue(result["use_selected_evidence"])
        self.assertIn("### 检查点 1.9.1", result["prompt_text"])
        self.assertIn("血红蛋白", result["prompt_text"])
        self.assertIn("### 检查点 1.9.2", result["prompt_text"])
        self.assertNotIn("完整原文不应出现", result["prompt_text"])
        self.assertFalse(result["trace"]["fallback_used"])
        self.assertEqual(result["trace"]["hit_count"], 2)

    def test_partial_miss_falls_back_to_original_unit_context(self) -> None:
        checkpoints = [
            {
                "id": "1.9.1",
                "qc_lane": "content_qc",
                "rule_name": "检查检验符合疾病诊断、治疗需要",
                "evidence_selectors": [{"keywords": ["血红蛋白"], "section_roles": ["diagnostic_report"]}],
            },
            {
                "id": "1.9.2",
                "qc_lane": "content_qc",
                "rule_name": "异常检查检验结果及时处置",
                "evidence_selectors": [{"keywords": ["不存在的关键词"], "section_roles": ["diagnostic_report"]}],
            },
        ]

        result = select_checkpoint_evidence_snippets(
            unit=self._unit(checkpoints),
            checkpoints=checkpoints,
            section_files=[{"section_type": "检查检验报告", "text": "血红蛋白 86g/L。"}],
            role_map={"检查检验报告": ["diagnostic_report"]},
            policy=self._policy(),
            fallback_section_texts="完整原文",
        )

        self.assertFalse(result["use_selected_evidence"])
        self.assertEqual(result["prompt_text"], "")
        self.assertTrue(result["trace"]["fallback_used"])
        self.assertEqual(result["trace"]["missed_checkpoint_ids"], ["1.9.2"])

    def test_formal_qc_checkpoint_in_mixed_batch_does_not_count_as_miss(self) -> None:
        checkpoints = [
            {
                "id": "1.9.1",
                "qc_lane": "content_qc",
                "rule_name": "检查检验符合疾病诊断、治疗需要",
                "evidence_selectors": [{"keywords": ["血红蛋白"], "section_roles": ["diagnostic_report"]}],
            },
            {
                "id": "3.1.1",
                "qc_lane": "formal_qc",
                "rule_name": "诊疗记录完整",
            },
        ]

        result = select_checkpoint_evidence_snippets(
            unit=self._unit(checkpoints),
            checkpoints=checkpoints,
            section_files=[{"section_type": "检查检验报告", "text": "血红蛋白 86g/L。"}],
            role_map={"检查检验报告": ["diagnostic_report"]},
            policy=self._policy(),
            fallback_section_texts="完整原文",
        )

        self.assertTrue(result["use_selected_evidence"])
        self.assertFalse(result["trace"]["fallback_used"])
        self.assertEqual(result["trace"]["missed_checkpoint_ids"], [])
        self.assertEqual(result["trace"]["checkpoint_count"], 1)
        self.assertIn("### 检查点 1.9.1", result["prompt_text"])
        self.assertNotIn("3.1.1", result["prompt_text"])

    def test_selector_is_read_only_for_section_files(self) -> None:
        checkpoints = [
            {
                "id": "1.9.1",
                "qc_lane": "content_qc",
                "evidence_selectors": [{"keywords": ["血红蛋白"], "section_roles": ["diagnostic_report"]}],
            }
        ]
        sections = [{"section_type": "检查检验报告", "text": "血红蛋白 86g/L。"}]
        before = copy.deepcopy(sections)

        select_checkpoint_evidence_snippets(
            unit=self._unit(checkpoints),
            checkpoints=checkpoints,
            section_files=sections,
            role_map={"检查检验报告": ["diagnostic_report"]},
            policy=self._policy(),
            fallback_section_texts="完整原文",
        )

        self.assertEqual(sections, before)


if __name__ == "__main__":
    unittest.main()
