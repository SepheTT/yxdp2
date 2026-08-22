from __future__ import annotations

import unittest

from app.services.default_agent_turn_tool_policy import (
    allowed_default_agent_tool_names,
    is_default_agent_kb_turn,
)


class DefaultAgentTurnToolPolicyTests(unittest.TestCase):
    def test_clinical_and_out_of_scope_policy_questions_use_only_terminal_kb_tool(self) -> None:
        all_names = ["answer_from_kb", "list_files", "list_skills", "execute_command"]
        for question in (
            "老年患者使用PPI如何调整剂量和疗程？",
            "2026年北京儿童流感疫苗报销政策和接种门诊有哪些？",
        ):
            with self.subTest(question=question):
                self.assertTrue(is_default_agent_kb_turn(question))
                self.assertEqual(
                    allowed_default_agent_tool_names(
                        question=question, dispatch_context={}, all_tool_names=all_names,
                    ),
                    ["answer_from_kb"],
                )

    def test_general_creation_request_keeps_general_tool_catalog(self) -> None:
        names = ["answer_from_kb", "list_files", "create_rich_artifact"]
        self.assertFalse(is_default_agent_kb_turn("请帮我创建一个项目周报幻灯片"))
        self.assertEqual(
            allowed_default_agent_tool_names(
                question="请帮我创建一个项目周报幻灯片",
                dispatch_context={}, all_tool_names=names,
            ),
            names,
        )

    def test_explicit_kb_scope_is_authoritative(self) -> None:
        self.assertTrue(is_default_agent_kb_turn("总结一下", {"kb_scope": {"doc_ids": ["doc-1"]}}))


if __name__ == "__main__":
    unittest.main()
