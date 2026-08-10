from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from app.services.content_release_contract import ContentReleaseError, sha256_uri
from app.services.content_release_service import (
    _editable_workflow_definition,
    _normalize_selection,
    _portable_clinical_method,
    _portable_knowledge_markdown,
    _require_v1_pilot_executable,
)
from app.services.portable_method_package_export_service import PortableMethodPackageExport


class ContentReleaseServiceTests(unittest.TestCase):
    def test_v1_executable_scope_accepts_only_proven_logical_assets(self) -> None:
        _require_v1_pilot_executable("clinical_method_bundle", "chart_qc_0603")
        _require_v1_pilot_executable(
            "general_workflow_v2", "ga_1abf081037716457cd092613"
        )
        with self.assertRaises(ContentReleaseError) as raised:
            _require_v1_pilot_executable("clinical_method_bundle", "test_skill")
        self.assertEqual(raised.exception.code, "unsupported_asset_family")

    def test_selection_is_exact_and_rejects_unknown_family(self) -> None:
        self.assertEqual(
            _normalize_selection(
                {
                    "family": "clinical_method_bundle",
                    "skill_id": "skill-1",
                    "skill_version_id": "version-1",
                }
            ),
            {
                "family": "clinical_method_bundle",
                "skill_id": "skill-1",
                "skill_version_id": "version-1",
                "required": True,
            },
        )
        with self.assertRaises(ContentReleaseError) as raised:
            _normalize_selection({"family": "workflow_v1"})
        self.assertEqual(raised.exception.code, "unsupported_asset_family")

    def test_workflow_export_removes_source_frozen_dependencies(self) -> None:
        source = {
            "format": "general_workflow_v2",
            "schema_version": 1,
            "nodes": [{"id": "start", "type": "start_input", "config": {}}],
            "edges": [],
            "frozen_dependencies": {
                "model_routes": {"llm": {"provider_id": "source-secret-identity"}}
            },
        }
        editable = _editable_workflow_definition(source)
        self.assertIsNone(editable["frozen_dependencies"])
        self.assertIsNotNone(source["frozen_dependencies"])

    def test_workflow_export_rejects_external_operation(self) -> None:
        with self.assertRaises(ContentReleaseError) as raised:
            _editable_workflow_definition(
                {
                    "format": "general_workflow_v2",
                    "nodes": [{"id": "write", "type": "external_action", "config": {}}],
                    "edges": [],
                }
            )
        self.assertEqual(raised.exception.code, "workflow_v2_external_operation_unsupported")

    @patch("app.services.content_release_service.export_portable_method_package")
    @patch("app.services.content_release_service.fetch_one")
    def test_clinical_export_declares_bound_uploaded_knowledge_dependency(
        self, fetch_one, export_portable
    ) -> None:
        export_portable.return_value = PortableMethodPackageExport(
            skill_id="skill-source",
            version_id="version-source",
            package_hash="sha256:" + "a" * 64,
            manifest={},
            files={
                "dependencies/kb_dependencies.json": json.dumps(
                    {
                        "schema_version": "kb-dependencies/v1",
                        "dependencies": [
                            {
                                "doc_id": "doc-source",
                                "required": True,
                                "binding_scope": "specific_skill",
                                "priority": 3,
                                "binding_role": "reference",
                            }
                        ],
                    }
                ).encode("utf-8")
            },
        )
        fetch_one.return_value = {
            "skill_code": "chart_qc_0603",
            "skill_name": "病历质控0603",
            "applicable_review_type": "medication_analysis_case_review",
            "is_published": True,
            "runtime_adapter": "clinical_case",
            "snapshot_digest": "sha256:" + "b" * 64,
            "authoring_source": "manual",
            "facts_contract_id": None,
            "catalog_id": None,
            "report_template_id": None,
            "facts_contract_json": json.dumps({}),
        }

        payload = _portable_clinical_method(
            MagicMock(),
            {"skill_id": "skill-source", "skill_version_id": "version-source"},
            exported_at="2026-08-10T00:00:00Z",
        )

        self.assertEqual(payload.manifest["dependencies"], ["kb:doc-source"])
        metadata = json.loads(next(
            value.decode("utf-8")
            for path, value in payload.files.items()
            if path.endswith("/asset.json")
        ))
        self.assertEqual(metadata["kb_binding_dependencies"], [
            {
                "asset_key": "kb:doc-source",
                "binding_role": "reference",
                "binding_scope": "specific_skill",
                "enabled": True,
                "priority": 3,
                "source_doc_id": "doc-source",
            }
        ])

    def test_portable_markdown_is_deterministic_and_contains_no_item_body_reordering(self) -> None:
        items = [
            {
                "stable_item_key": sha256_uri(b"a"),
                "item_type": "recommendation",
                "claim_text": "建议一",
                "evidence_grade": "A",
                "source_refs_hash": sha256_uri(b"refs"),
            },
            {
                "stable_item_key": sha256_uri(b"b"),
                "item_type": "definition",
                "claim_text": "定义二",
                "evidence_grade": "B",
                "source_refs_hash": sha256_uri(b"refs-2"),
            },
        ]
        first = _portable_knowledge_markdown("测试知识", items)
        second = _portable_knowledge_markdown("测试知识", json.loads(json.dumps(items)))
        self.assertEqual(first, second)
        self.assertLess(first.find("建议一".encode()), first.find("定义二".encode()))


if __name__ == "__main__":
    unittest.main()
