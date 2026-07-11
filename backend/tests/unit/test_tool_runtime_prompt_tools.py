from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


_SANDBOX_SCHEMAS = [
    {"type": "function", "function": {"name": "read_file"}},
    {"type": "function", "function": {"name": "write_file"}},
    {"type": "function", "function": {"name": "list_files"}},
    {"type": "function", "function": {"name": "execute_command"}},
]


class TestToolRuntimePromptTools(unittest.TestCase):
    def _prompt(self, *, tool_schemas=None, evidence_contract_active: bool = False):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_prompt

        with patch(
            "app.services.sandbox_build_service.get_active_packages_for_prompt",
            return_value={"python": [], "npm": []},
        ):
            return _build_tool_runtime_prompt(
                base_prompt="system",
                bound_files=[],
                runtime_files=None,
                version_meta={},
                agent_policy={"network_enabled": False, "max_steps": 6},
                tool_schemas=tool_schemas,
                evidence_contract_active=evidence_contract_active,
            )

    def test_prompt_defaults_to_four_sandbox_tools_without_host_tool(self):
        prompt = self._prompt()

        self.assertIn("你可用的工具：read_file、write_file、list_files、execute_command", prompt)
        self.assertNotIn("仅拥有 4 个工具", prompt)
        self.assertNotIn("search_skill_kb", prompt)

    def test_tool_runtime_max_steps_defaults_to_300_and_preserves_explicit_value(self):
        from app.services.deep_agent_tool_runtime_service import (
            _build_tool_runtime_prompt,
            _resolve_tool_runtime_max_steps,
        )

        self.assertEqual(_resolve_tool_runtime_max_steps({}), 300)
        self.assertEqual(_resolve_tool_runtime_max_steps({"max_steps": 24}), 24)
        with patch(
            "app.services.sandbox_build_service.get_active_packages_for_prompt",
            return_value={"python": [], "npm": []},
        ):
            prompt = _build_tool_runtime_prompt(
                base_prompt="system",
                bound_files=[],
                runtime_files=None,
                version_meta={},
                agent_policy={"network_enabled": False},
                tool_schemas=None,
            )

        self.assertIn("最多 300 个工具步骤", prompt)

    def test_prompt_renders_declared_host_tool_without_token_contract_when_inactive(self):
        prompt = self._prompt(
            tool_schemas=[
                *_SANDBOX_SCHEMAS,
                {"type": "function", "function": {"name": "search_skill_kb"}},
            ]
        )

        self.assertIn("search_skill_kb", prompt)
        self.assertNotIn("最终 `/output/result.json` 的 `evidence` 项只能引用", prompt)
        self.assertNotIn("不要把工具结果里的 `content`", prompt)
        self.assertIn(
            "你可用的工具：read_file、write_file、list_files、execute_command、search_skill_kb",
            prompt,
        )
        self.assertNotIn("仅拥有 4 个工具", prompt)

    def test_prompt_renders_token_contract_only_when_contract_active(self):
        prompt = self._prompt(
            tool_schemas=[
                *_SANDBOX_SCHEMAS,
                {"type": "function", "function": {"name": "search_skill_kb"}},
            ],
            evidence_contract_active=True,
        )

        self.assertIn("search_skill_kb", prompt)
        self.assertIn("最终 `/output/result.json` 的 `evidence` 项只能引用", prompt)
        self.assertIn("不要把工具结果里的 `content`", prompt)
        self.assertIn(
            "你可用的工具：read_file、write_file、list_files、execute_command、search_skill_kb",
            prompt,
        )
        self.assertNotIn("仅拥有 4 个工具", prompt)

    def test_prompt_renders_case_context_evidence_boundary(self):
        prompt = self._prompt(
            tool_schemas=[
                *_SANDBOX_SCHEMAS,
                {"type": "function", "function": {"name": "read_case_context"}},
            ]
        )

        self.assertIn("read_case_context", prompt)
        self.assertIn("病例事实只用于推理", prompt)
        self.assertIn("不要把病例事实写入最终", prompt)

    def test_code_block_nudge_uses_same_dynamic_tool_list(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_call_only_nudge

        nudge = _build_tool_call_only_nudge(
            [
                *_SANDBOX_SCHEMAS,
                {"type": "function", "function": {"name": "search_skill_kb"}},
            ]
        )

        self.assertIn("search_skill_kb", nudge)
        self.assertNotIn("read_file、write_file、list_files、execute_command。", nudge)


if __name__ == "__main__":
    unittest.main()
