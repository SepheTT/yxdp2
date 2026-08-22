from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_access_policy import HIDDEN_SKILL_FIELDS
from app.services.tool_runtime.tool_authority import (
    load_tool_runtime_tools,
    normalize_tool_runtime_tools,
)


class TestToolRuntimeToolsAuthority(unittest.TestCase):
    def test_none_and_empty_normalize_to_none(self):
        self.assertIsNone(
            normalize_tool_runtime_tools(
                None,
                runtime_mode="deep_agent",
                execution_protocol="tool_runtime_v1",
            )
        )
        self.assertIsNone(
            normalize_tool_runtime_tools(
                [],
                runtime_mode="deep_agent",
                execution_protocol="tool_runtime_v1",
            )
        )

    def test_search_skill_kb_normalizes_to_canonical_json(self):
        self.assertEqual(
            normalize_tool_runtime_tools(
                ["search_skill_kb", "search_skill_kb"],
                runtime_mode="deep_agent",
                execution_protocol="tool_runtime_v1",
            ),
            {
                "schema_version": "tool_runtime_tools_v1",
                "enabled_tools": ["search_skill_kb"],
            },
        )

    def test_answer_from_kb_survives_normalization_and_runtime_load(self):
        normalized = normalize_tool_runtime_tools(
            ["answer_from_kb"],
            runtime_mode="deep_agent",
            execution_protocol="tool_runtime_v1",
        )

        self.assertEqual(
            normalized,
            {
                "schema_version": "tool_runtime_tools_v1",
                "enabled_tools": ["answer_from_kb"],
            },
        )
        self.assertEqual(load_tool_runtime_tools(normalized), normalized)

    def test_read_case_context_normalizes_and_deduplicates_with_search(self):
        self.assertEqual(
            normalize_tool_runtime_tools(
                ["search_skill_kb", "read_case_context", "read_case_context"],
                runtime_mode="deep_agent",
                execution_protocol="tool_runtime_v1",
            ),
            {
                "schema_version": "tool_runtime_tools_v1",
                "enabled_tools": ["search_skill_kb", "read_case_context"],
            },
        )

    def test_dict_shapes_are_accepted_but_object_entries_are_rejected(self):
        self.assertEqual(
            normalize_tool_runtime_tools(
                {"enabled_tools": ["search_skill_kb"]},
                runtime_mode="deep_agent",
                execution_protocol="tool_runtime_v1",
            )["enabled_tools"],
            ["search_skill_kb"],
        )
        with self.assertRaisesRegex(ValueError, "string tool names"):
            normalize_tool_runtime_tools(
                {"enabled_tools": [{"name": "search_skill_kb", "realm": "host_process"}]},
                runtime_mode="deep_agent",
                execution_protocol="tool_runtime_v1",
            )

    def test_unknown_tools_and_wrong_runtime_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "unsupported_tool_runtime_tool:run_script"):
            normalize_tool_runtime_tools(
                ["run_script"],
                runtime_mode="deep_agent",
                execution_protocol="tool_runtime_v1",
            )
        with self.assertRaisesRegex(ValueError, "unsupported_tool_runtime_tool:task_create"):
            normalize_tool_runtime_tools(
                ["task_create"],
                runtime_mode="deep_agent",
                execution_protocol="tool_runtime_v1",
            )
        with self.assertRaisesRegex(ValueError, "tool_runtime_tools_requires_tool_runtime_v1"):
            normalize_tool_runtime_tools(
                ["search_skill_kb"],
                runtime_mode="default",
                execution_protocol="code_block_v1",
            )

    def test_tool_runtime_tools_json_is_hidden(self):
        self.assertIn("tool_runtime_tools_json", HIDDEN_SKILL_FIELDS)

    def test_create_skill_version_request_accepts_tool_runtime_tools(self):
        from app.schemas.skills import CreateSkillVersionRequest

        req = CreateSkillVersionRequest(
            runtime_mode="deep_agent",
            execution_protocol="tool_runtime_v1",
            tool_runtime_tools=["search_skill_kb", "read_case_context"],
        )

        self.assertEqual(
            req.model_dump(exclude_unset=True)["tool_runtime_tools"],
            ["search_skill_kb", "read_case_context"],
        )


if __name__ == "__main__":
    unittest.main()
