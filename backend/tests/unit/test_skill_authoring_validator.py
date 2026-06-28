from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "docs" / "skill-authoring" / "validator"))

from validate_skill_package import validate_skill_package


ROOT = Path(__file__).resolve().parents[3]
PPI_V2 = ROOT / "storage" / "skill-templates" / "ppi-single-agentic-v2"
TOKEN_DEMO = ROOT / "storage" / "skill-templates" / "search-kb-evidence-token-demo-v1"
DRUG_LABEL_QA = ROOT / "storage" / "skill-templates" / "authoring-trial-drug-label-kb-qa-v1"
PPI_TABLE = ROOT / "storage" / "skill-templates" / "ppi-prescription-table-review-v1"


class TestSkillAuthoringValidator(unittest.TestCase):
    def test_validator_accepts_real_ppi_v2(self):
        result = validate_skill_package(PPI_V2)

        self.assertTrue(result["ok"], result)
        self.assertIsNone(result["facts"]["tool_runtime_tools"])
        self.assertEqual(result["facts"]["pack_format"], "deep_agent_bundle")

    def test_validator_accepts_search_kb_evidence_token_demo(self):
        result = validate_skill_package(TOKEN_DEMO)

        self.assertTrue(result["ok"], result)
        self.assertEqual(
            result["facts"]["tool_runtime_tools"],
            {"schema_version": "tool_runtime_tools_v1", "enabled_tools": ["search_skill_kb"]},
        )

    def test_validator_accepts_drug_label_kb_qa_template(self):
        result = validate_skill_package(DRUG_LABEL_QA)

        self.assertTrue(result["ok"], result)
        self.assertEqual(
            result["facts"]["tool_runtime_tools"],
            {"schema_version": "tool_runtime_tools_v1", "enabled_tools": ["search_skill_kb"]},
        )

    def test_validator_accepts_ppi_table_output_artifact_contract(self):
        result = validate_skill_package(PPI_TABLE)

        self.assertTrue(result["ok"], result)
        self.assertEqual(
            result["facts"]["output_artifact_contract"],
            {
                "schema_version": "output_artifact_contract_v1",
                "required_artifacts": [{"path": "result.json"}],
            },
        )

    def test_validator_rejects_unknown_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "bad"
            shutil.copytree(TOKEN_DEMO, package)
            manifest_path = package / "skill.pkg.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["tool_runtime_tools"] = ["run_shell_on_host"]
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

            result = validate_skill_package(package)

        self.assertFalse(result["ok"])
        self.assertEqual(result["errors"][0]["code"], "invalid_tool_runtime_tools")

    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.execute")
    @patch("app.services.local_skill_package_service.create_skill_from_markdown")
    @patch("app.services.local_skill_package_service.get_skill_package")
    def test_demo_materialize_seam_preserves_tool_runtime_tools(
        self,
        mock_get_package,
        mock_create_from_markdown,
        _mock_execute,
        _mock_update_package,
    ):
        from app.services.local_skill_package_service import materialize_local_skill_package

        manifest = json.loads((TOKEN_DEMO / "skill.pkg.json").read_text(encoding="utf-8"))
        mock_get_package.side_effect = [
            {
                "package_id": "pkg-demo",
                "bundle_root_path": str(TOKEN_DEMO),
                "pack_format": "deep_agent_bundle",
                "compatibility_status": "compatible",
                "compatibility_report": {
                    "suggested_runtime_mode": "deep_agent",
                    "suggested_execution_protocol": "tool_runtime_v1",
                },
                "manifest": manifest,
                "materialized_skill_id": None,
                "materialized_version_id": None,
                "source_ref": "skill.pkg.json",
            },
            {
                "package_id": "pkg-demo",
                "materialized_skill_id": "skill-demo",
                "materialized_version_id": "ver-demo",
            },
        ]
        mock_create_from_markdown.return_value = {
            "skill_id": "skill-demo",
            "version_id": "ver-demo",
            "skill_name": "Search KB Evidence Token Demo",
        }

        materialize_local_skill_package(
            MagicMock(),
            package_id="pkg-demo",
            owner_user_id="user-1",
            is_admin=False,
        )

        overrides = mock_create_from_markdown.call_args.kwargs["overrides"]
        self.assertEqual(
            overrides["tool_runtime_tools"],
            {"schema_version": "tool_runtime_tools_v1", "enabled_tools": ["search_skill_kb"]},
        )
        self.assertEqual(overrides["launch_contract"], manifest["launch_contract"])
        self.assertEqual(overrides["runtime_mode"], "deep_agent")
        self.assertEqual(overrides["execution_protocol"], "tool_runtime_v1")

    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.execute")
    @patch("app.services.local_skill_package_service.create_skill_from_markdown")
    @patch("app.services.local_skill_package_service.get_skill_package")
    def test_ppi_table_materialize_seam_preserves_launch_contract(
        self,
        mock_get_package,
        mock_create_from_markdown,
        _mock_execute,
        _mock_update_package,
    ):
        from app.services.local_skill_package_service import materialize_local_skill_package

        manifest = json.loads((PPI_TABLE / "skill.pkg.json").read_text(encoding="utf-8"))
        mock_get_package.side_effect = [
            {
                "package_id": "pkg-ppi-table",
                "bundle_root_path": str(PPI_TABLE),
                "pack_format": "deep_agent_bundle",
                "compatibility_status": "compatible",
                "compatibility_report": {
                    "suggested_runtime_mode": "deep_agent",
                    "suggested_execution_protocol": "tool_runtime_v1",
                },
                "manifest": manifest,
                "materialized_skill_id": None,
                "materialized_version_id": None,
                "source_ref": "skill.pkg.json",
            },
            {
                "package_id": "pkg-ppi-table",
                "materialized_skill_id": "skill-ppi-table",
                "materialized_version_id": "ver-ppi-table",
            },
        ]
        mock_create_from_markdown.return_value = {
            "skill_id": "skill-ppi-table",
            "version_id": "ver-ppi-table",
            "skill_name": "PPI Prescription Table Review",
        }

        materialize_local_skill_package(
            MagicMock(),
            package_id="pkg-ppi-table",
            owner_user_id="user-1",
            is_admin=False,
        )

        overrides = mock_create_from_markdown.call_args.kwargs["overrides"]
        self.assertEqual(overrides["launch_contract"], manifest["launch_contract"])
        self.assertEqual(overrides["output_artifact_contract"], manifest["output_artifact_contract"])
        self.assertEqual(overrides["runtime_mode"], "deep_agent")
        self.assertEqual(overrides["execution_protocol"], "tool_runtime_v1")


if __name__ == "__main__":
    unittest.main()
