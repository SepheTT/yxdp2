import unittest

from app.services.default_agent_preflight_service import decide_default_agent_route


class DefaultAgentPreflightServiceTests(unittest.TestCase):
    def test_simple_short_question_routes_direct_chat(self):
        decision = decide_default_agent_route(
            user_message="PPI 是什么？",
            runtime_file_ids=[],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "direct_chat")
        self.assertEqual(decision.matched_rule, "simple_message")
        self.assertEqual(decision.confidence, "high")

    def test_translation_request_routes_direct_chat(self):
        decision = decide_default_agent_route(
            user_message="把这句话翻译成英文：质子泵抑制剂",
            runtime_file_ids=[],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "direct_chat")
        self.assertEqual(decision.matched_rule, "simple_message")

    def test_explanation_request_routes_direct_chat(self):
        decision = decide_default_agent_route(
            user_message="解释一下 PPI 是什么",
            runtime_file_ids=[],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "direct_chat")
        self.assertEqual(decision.matched_rule, "simple_message")

    def test_definition_request_routes_direct_chat(self):
        decision = decide_default_agent_route(
            user_message="质子泵抑制剂的定义是什么",
            runtime_file_ids=[],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "direct_chat")
        self.assertEqual(decision.matched_rule, "simple_message")

    def test_empty_message_routes_direct_chat(self):
        decision = decide_default_agent_route(
            user_message="  ",
            runtime_file_ids=[],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "direct_chat")
        self.assertEqual(decision.matched_rule, "empty_message")

    def test_files_route_agent(self):
        decision = decide_default_agent_route(
            user_message="总结这个文件",
            runtime_file_ids=["upload-1"],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "agent_run")
        self.assertEqual(decision.matched_rule, "runtime_files")

    def test_default_skill_routes_agent(self):
        decision = decide_default_agent_route(
            user_message="你好",
            runtime_file_ids=[],
            has_default_skill=True,
        )

        self.assertEqual(decision.route, "agent_run")
        self.assertEqual(decision.matched_rule, "default_skill")

    def test_long_message_routes_agent(self):
        decision = decide_default_agent_route(
            user_message="请解释一下" + ("药学点评系统的能力边界。" * 30),
            runtime_file_ids=[],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "agent_run")
        self.assertEqual(decision.matched_rule, "long_message")

    def test_multiline_message_routes_agent(self):
        decision = decide_default_agent_route(
            user_message="第一步：查找能力\n第二步：生成报告",
            runtime_file_ids=[],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "agent_run")
        self.assertEqual(decision.matched_rule, "multiline_message")

    def test_structured_bullet_message_routes_agent(self):
        decision = decide_default_agent_route(
            user_message="- 查找能力 - 生成文件",
            runtime_file_ids=[],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "agent_run")
        self.assertEqual(decision.matched_rule, "structured_message")

    def test_planning_keyword_routes_agent(self):
        decision = decide_default_agent_route(
            user_message="帮我拆解一下这个需求",
            runtime_file_ids=[],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "agent_run")
        self.assertEqual(decision.matched_rule, "planning_or_tasks")

    def test_research_keyword_routes_agent(self):
        decision = decide_default_agent_route(
            user_message="做一个 PPI 领域调研",
            runtime_file_ids=[],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "agent_run")
        self.assertEqual(decision.matched_rule, "research_or_comparison")

    def test_file_keyword_routes_agent(self):
        decision = decide_default_agent_route(
            user_message="生成一份 HTML 预览文件",
            runtime_file_ids=[],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "agent_run")
        self.assertEqual(decision.matched_rule, "file_or_artifact")

    def test_code_generation_request_routes_agent(self):
        decision = decide_default_agent_route(
            user_message="写个 Python 程序算 BMI",
            runtime_file_ids=[],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "agent_run")
        self.assertEqual(decision.matched_rule, "file_or_artifact")

    def test_tool_keyword_routes_agent(self):
        decision = decide_default_agent_route(
            user_message="调用合适的能力处理一下",
            runtime_file_ids=[],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "agent_run")
        self.assertEqual(decision.matched_rule, "skill_or_tool")

    def test_previous_context_keyword_routes_agent(self):
        decision = decide_default_agent_route(
            user_message="继续上面的结果",
            runtime_file_ids=[],
            has_default_skill=False,
        )

        self.assertEqual(decision.route, "agent_run")
        self.assertEqual(decision.matched_rule, "previous_context")


if __name__ == "__main__":
    unittest.main()
