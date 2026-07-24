from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts import default_agent_kb_retrieval_ablation as ablation  # noqa: E402


def _candidate(candidate_id: str, text: str = "") -> dict:
    return {
        "candidate_id": candidate_id,
        "source_chunk_id": candidate_id,
        "doc_id": "doc",
        "text": text,
    }


class TestDefaultAgentKbRetrievalAblation(unittest.TestCase):
    def test_split_question_units_removes_source_instruction(self) -> None:
        prompt = (
            "配伍禁忌是什么意思？奥美拉唑和5%浓度的葡萄糖可以吗？"
            "并说明pH 3.2-5.5的依据。"
            "请只依据当前可读正式知识库或文献原文回答。"
        )

        self.assertEqual(
            ablation.split_question_units(prompt),
            [
                "配伍禁忌是什么意思",
                "奥美拉唑和5%浓度的葡萄糖可以吗",
                "pH 3.2-5.5的依据",
            ],
        )

    def test_merge_candidate_sets_round_robins_and_dedupes(self) -> None:
        merged = ablation.merge_candidate_sets(
            [
                [_candidate("a"), _candidate("shared"), _candidate("c")],
                [_candidate("b"), _candidate("shared"), _candidate("d")],
            ],
            per_query_limit=2,
        )

        self.assertEqual(
            [item["candidate_id"] for item in merged],
            ["a", "b", "shared"],
        )

    def test_candidate_target_rank_is_extractive(self) -> None:
        candidates = [
            _candidate("a", "无关内容"),
            _candidate("b", "前文  注射用奥美拉唑钠 溶于5%葡萄糖注射液  后文"),
        ]

        self.assertEqual(
            ablation.candidate_target_rank(
                candidates,
                "注射用奥美拉唑钠 溶于5%葡萄糖注射液",
            ),
            2,
        )

    def test_extract_planner_query_reads_first_search_step(self) -> None:
        trace = {
            "steps": [
                {
                    "step": 1,
                    "tool": "search_skill_kb",
                    "args": {"query": "奥美拉唑 配伍禁忌 葡萄糖"},
                },
                {"step": "finalize"},
            ]
        }

        self.assertEqual(
            ablation.extract_planner_query(trace),
            "奥美拉唑 配伍禁忌 葡萄糖",
        )

    def test_query_decision_prefers_single_original_query(self) -> None:
        decision = ablation.choose_query_strategy(
            original={"fast_target_recall": 1.0},
            fanout={"fast_target_recall": 1.0},
            historical={"answer_target_recall": 0.9},
        )

        self.assertEqual(decision["status"], "GO")
        self.assertEqual(decision["strategy"], "original_question")

    def test_query_decision_fails_closed_without_full_recall(self) -> None:
        decision = ablation.choose_query_strategy(
            original={"fast_target_recall": 0.9},
            fanout={"fast_target_recall": 0.9},
            historical={"answer_target_recall": 0.9},
        )

        self.assertEqual(decision["status"], "NO_GO")
        self.assertIsNone(decision["strategy"])


if __name__ == "__main__":
    unittest.main()
