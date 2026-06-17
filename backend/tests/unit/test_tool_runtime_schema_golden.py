from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


EXPECTED_SANDBOX_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file from /skill, /input, /work, or /output.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "offset": {
                        "type": "integer",
                        "default": 0,
                        "description": "Optional character offset for chunked reading.",
                    },
                    "max_chars": {
                        "type": "integer",
                        "default": 12000,
                        "description": "Maximum characters to read in this chunk.",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write a UTF-8 text file to /work or /output. For large outputs, create the file first and then append more chunks with append=true.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "overwrite": {"type": "boolean", "default": True},
                    "append": {
                        "type": "boolean",
                        "default": False,
                        "description": "Append content instead of replacing the file.",
                    },
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List files in a directory under /skill, /input, /work, or /output.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "recursive": {"type": "boolean", "default": False},
                    "max_entries": {"type": "integer", "default": 200},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "execute_command",
            "description": "Execute a shell command inside the sandbox using /work or /skill/scripts as cwd. timeout_seconds is capped at 30.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "cwd": {"type": "string", "default": "/work"},
                    "timeout_seconds": {"type": "integer", "default": 30},
                },
                "required": ["command"],
            },
        },
    },
]


class TestToolRuntimeSchemaGolden(unittest.TestCase):
    def test_literal_schema_golden_matches_prompt_contract(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_schemas

        self.assertEqual(_build_tool_schemas(), EXPECTED_SANDBOX_TOOL_SCHEMAS)

    def test_registry_schema_matches_existing_tool_schema_exactly(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext

        tool_set = _build_tool_runtime_tool_set(
            run_ctx=RunToolContext(run_id="r1", user_id="u1", is_admin=False),
            dispatch_ctx=SandboxDispatchContext(
                session=object(),
                warnings=[],
                trace_steps=[],
                emit=lambda *a, **k: None,
                strategy={},
                version_meta={},
            ),
        )

        self.assertEqual(tool_set.schemas, EXPECTED_SANDBOX_TOOL_SCHEMAS)


if __name__ == "__main__":
    unittest.main()
