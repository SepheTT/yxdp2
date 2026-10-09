from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.database import dumps_json


_SKILL_SVC = "app.services.skill_service"


def _mock_conn():
    conn = MagicMock()
    conn.commit = MagicMock()
    return conn


def _skill_row() -> dict:
    return {
        "skill_id": "sk-1",
        "execution_profile": "general_flexible",
        "skill_scope": "general",
        "capability_type": "general",
        "applicable_review_type": "general",
    }


def _prev_version() -> dict:
    return {
        "execution_protocol": "tool_runtime_v1",
        "bundle_root_path": "/bundle/sk-1",
        "package_id": "pkg-1",
    }


def _prev_structured(**extra) -> dict:
    row = {
        "section_schema_json": None,
        "facts_contract_json": None,
        "report_template_json": None,
        "authoring_meta_json": None,
        "reasoning_schema_json": None,
        "input_schema_json": "{}",
        "output_schema_json": "{}",
        "skill_config_json": "{}",
        "rule_templates_json": "[]",
        "risk_mapping_rules_json": "[]",
        "compiled_dsl_json": dumps_json({"rules": []}),
        "validation_result": "warn",
        "validation_messages_json": dumps_json(["not compiled"]),
        "logic_notes": "",
        "runtime_mode": "deep_agent",
        "evidence_convergence_json": None,
        "tool_runtime_tools_json": None,
    }
    row.update(extra)
    return row


def _insert_columns(mock_exec):
    sql, params = mock_exec.call_args.args[1:3]
    match = re.search(r"INSERT INTO skill_versions\((.*?)\)\s*VALUES", sql, re.S)
    if match is None:
        raise AssertionError("skill version INSERT missing")
    columns = [name.strip() for name in match.group(1).split(",")]
    if len(columns) != len(params) or len(set(columns)) != len(columns):
        raise AssertionError("skill version INSERT column/parameter mismatch")
    return dict(zip(columns, params))


class TestToolRuntimeToolsPlumbing(unittest.TestCase):
    def setUp(self):
        # Plan 3.2/4: saving a declaration now checks live feature readiness.
        from dataclasses import replace
        from app.core.config import get_settings
        settings = replace(get_settings(), feature_general_engine=True, deep_agent_tool_runtime_enabled=True)
        fixture = patch('app.services.runtime_capability_catalog_service.get_settings', return_value=settings)
        fixture.start()
        self.addCleanup(fixture.stop)

    @patch(f"{_SKILL_SVC}.fetch_one")
    @patch(f"{_SKILL_SVC}.execute")
    def test_create_skill_version_persists_explicit_tool_runtime_tools(self, mock_exec, mock_fetch):
        from app.services.skill_service import create_skill_version

        mock_fetch.side_effect = [
            _skill_row(),
            _prev_version(),
            _prev_structured(),
            {"output_schema_json": "{}", "logic_notes": ""},
        ]

        create_skill_version(
            _mock_conn(),
            "sk-1",
            {
                "version_label": "v1",
                "runtime_mode": "deep_agent",
                "execution_protocol": "tool_runtime_v1",
                "tool_runtime_tools": ["search_skill_kb"],
            },
        )

        stored = _insert_columns(mock_exec)
        self.assertEqual(
            json.loads(stored["tool_runtime_tools_json"]),
            {"schema_version": "tool_runtime_tools_v1", "enabled_tools": ["search_skill_kb"]},
        )

    @patch(f"{_SKILL_SVC}.fetch_one")
    @patch(f"{_SKILL_SVC}.execute")
    def test_create_skill_version_inherits_tool_runtime_tools_when_omitted(self, mock_exec, mock_fetch):
        from app.services.skill_service import create_skill_version

        canonical = dumps_json(
            {"schema_version": "tool_runtime_tools_v1", "enabled_tools": ["search_skill_kb"]}
        )
        mock_fetch.side_effect = [
            _skill_row(),
            _prev_version(),
            _prev_structured(tool_runtime_tools_json=canonical),
            {"output_schema_json": "{}", "logic_notes": ""},
        ]

        create_skill_version(
            _mock_conn(),
            "sk-1",
            {
                "version_label": "v2",
                "runtime_mode": "deep_agent",
                "execution_protocol": "tool_runtime_v1",
            },
        )

        stored = _insert_columns(mock_exec)
        self.assertEqual(stored["tool_runtime_tools_json"], canonical)

    @patch(f"{_SKILL_SVC}.fetch_one")
    @patch(f"{_SKILL_SVC}.execute")
    def test_wrong_runtime_explicit_tool_runtime_tools_fails(self, _mock_exec, mock_fetch):
        from app.services.skill_service import create_skill_version

        mock_fetch.side_effect = [
            _skill_row(),
            {"execution_protocol": "code_block_v1", "bundle_root_path": None, "package_id": None},
            _prev_structured(),
        ]

        with self.assertRaisesRegex(ValueError, "tool_runtime_tools_requires_tool_runtime_v1"):
            create_skill_version(
                _mock_conn(),
                "sk-1",
                {
                    "version_label": "v1",
                    "runtime_mode": "default",
                    "tool_runtime_tools": ["search_skill_kb"],
                },
            )


if __name__ == "__main__":
    unittest.main()
