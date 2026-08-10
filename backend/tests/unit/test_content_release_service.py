from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from app.services.content_release_contract import ContentReleaseError, sha256_uri
from app.services.content_release_service import (
    _editable_workflow_definition,
    _normalize_selection,
    _portable_knowledge_markdown,
    _require_v1_pilot_executable,
)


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
