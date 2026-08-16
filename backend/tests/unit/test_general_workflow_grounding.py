from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch


def _grounding_source(*, locator_kind: str, chunk_id=None, page_no=None) -> dict:
    return {
        "source_ref": "child-source-ref",
        "source_kind": "knowledge_base",
        "document_id": "doc-1",
        "document_name": "制度文件",
        "chunk_id": chunk_id,
        "page_no": page_no,
        "parse_run_id": "parse-1",
        "projection_id": "projection-1",
        "locator_kind": locator_kind,
        "excerpt": "原始片段",
        "usage": "citation",
        "runtime_owner": "general_prompt",
        "origin_run_id": "child-run",
    }


class TestGeneralWorkflowGrounding(unittest.TestCase):
    @patch("app.services.general_workflow_runtime.validate_knowledge_grounding")
    @patch("app.services.general_workflow_runtime.fetch_one")
    def test_child_source_is_acl_checked_and_reminted_in_parent_namespace(self, fetch, validate):
        from app.services.general_workflow_runtime import _remint_child_grounding
        from app.services.knowledge_source_projection_service import (
            HostReceiptRegistry,
            LOCATOR_KIND_CHUNK,
            RUNTIME_OWNER_WORKFLOW,
            SCOPE_SKILL_KB,
        )

        validate.return_value = {
            "status": "used",
            "scope": "skill_kb",
            "sources": [_grounding_source(locator_kind=LOCATOR_KIND_CHUNK, chunk_id="chunk-1", page_no=3)],
        }
        fetch.side_effect = [
            {"status": "success", "parent_run_id": "parent-run", "skill_id": "child-1", "skill_version_id": "child-v1", "trace_json": "{}"},
            {
                "doc_id": "doc-1",
                "doc_title": "制度文件",
                "original_name": "制度文件.pdf",
                "active_parse_run_id": "parse-1",
                "active_retrieval_projection_id": "projection-1",
            },
            {"kb_chunk_id": "chunk-1", "page_no": 3, "chunk_text": "可信片段"},
        ]
        registry = HostReceiptRegistry(request_id="parent-run", run_id="parent-run", scope=SCOPE_SKILL_KB)
        refs = _remint_child_grounding(
            MagicMock(),
            parent_skill_id="parent-skill",
            parent_run_id="parent-run",
            child_run_id="child-run",
            frozen={"skill_id": "child-1", "skill_version_id": "child-v1"},
            user_id="u1",
            is_admin=False,
            registry=registry,
        )
        self.assertEqual(len(refs), 1)
        parent_ref = next(iter(refs))
        self.assertNotEqual(parent_ref, "child-source-ref")
        receipt = registry.get(parent_ref)
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt.runtime_owner, RUNTIME_OWNER_WORKFLOW)
        self.assertEqual(receipt.origin_run_id, "child-run")
        self.assertEqual(receipt.excerpt, "可信片段")

    @patch("app.services.general_workflow_runtime.validate_knowledge_grounding")
    @patch("app.services.general_workflow_runtime.fetch_one")
    def test_missing_explicit_page_is_rejected_without_title_fallback(self, fetch, validate):
        from app.services.general_workflow_runtime import _remint_child_grounding
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, LOCATOR_KIND_PAGE, SCOPE_SKILL_KB

        validate.return_value = {
            "status": "used",
            "scope": "skill_kb",
            "sources": [_grounding_source(locator_kind=LOCATOR_KIND_PAGE, page_no=None)],
        }
        fetch.side_effect = [
            {"status": "success", "parent_run_id": "parent-run", "skill_id": "child-1", "skill_version_id": "child-v1", "trace_json": "{}"},
            {"doc_id": "doc-1", "doc_title": "同名制度", "original_name": "同名制度.pdf"},
        ]
        with self.assertRaisesRegex(ValueError, "workflow_child_grounding_mismatch"):
            _remint_child_grounding(
                MagicMock(),
                parent_skill_id="parent-skill",
                parent_run_id="parent-run",
                child_run_id="child-run",
                frozen={"skill_id": "child-1", "skill_version_id": "child-v1"},
                user_id="u1",
                is_admin=False,
                registry=HostReceiptRegistry(request_id="parent-run", scope=SCOPE_SKILL_KB),
            )
        self.assertEqual(fetch.call_count, 2)

    @patch("app.services.general_workflow_runtime.validate_knowledge_grounding")
    @patch("app.services.general_workflow_runtime.fetch_one")
    def test_child_relation_or_frozen_version_mismatch_rejects_all_sources(self, fetch, validate):
        from app.services.general_workflow_runtime import _remint_child_grounding
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB

        fetch.return_value = {"status": "success", "skill_id": "different-child", "skill_version_id": "child-v1", "trace_json": "{}"}
        with self.assertRaisesRegex(ValueError, "workflow_child_grounding_mismatch"):
            _remint_child_grounding(
                MagicMock(),
                parent_skill_id="parent-skill",
                parent_run_id="parent-run",
                child_run_id="child-run",
                frozen={"skill_id": "child-1", "skill_version_id": "child-v1"},
                user_id="u1",
                is_admin=False,
                registry=HostReceiptRegistry(request_id="parent-run", scope=SCOPE_SKILL_KB),
            )
        validate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
