from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services import document_targeted_derivation_service as targeted


class DocumentTargetedDerivationServiceTest(unittest.TestCase):
    def test_registered_targeted_run_is_not_an_active_draft(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workbench_root = Path(temporary)
            run_dir = workbench_root / "target-1"
            run_dir.mkdir()
            (run_dir / "source_manifest.json").write_text(
                json.dumps(
                    {
                        "run_id": "target-1",
                        "run_kind": "targeted_derivation",
                        "targeted_status": "review_pending",
                        "document_governance": {"document_id": "doc-1"},
                    }
                ),
                encoding="utf-8",
            )
            with patch.object(
                targeted,
                "WORKBENCH_ROOT",
                workbench_root,
            ), patch.object(
                targeted,
                "fetch_all",
                return_value=[{"run_id": "target-1"}],
            ):
                active = targeted.active_targeted_draft(
                    "doc-1",
                    conn=object(),
                )

        self.assertIsNone(active)

    def test_preview_is_read_only_and_reports_exact_selected_unit_budget(self) -> None:
        packet = {
            "blocks": [
                {
                    "block_id": "structural-a",
                    "parent_page_block_id": "page-block-a",
                },
                {
                    "block_id": "structural-b",
                    "parent_page_block_id": "page-block-b",
                    "source_ref": {"table_id": "table-b"},
                },
                {
                    "block_id": "structural-c",
                    "parent_page_block_id": "page-block-c",
                },
            ]
        }
        structure = {
            "structure_map_hash": "sha256:structure",
            "nodes": [
                {
                    "structure_node_id": "node-a",
                    "label": "推荐章节",
                    "role": "recommendation",
                    "page_numbers": [1],
                    "structural_block_ids": ["structural-a"],
                    "eligible_for_distillation": True,
                },
                {
                    "structure_node_id": "node-b",
                    "label": "表格章节",
                    "role": "table_candidate",
                    "page_numbers": [2],
                    "structural_block_ids": ["structural-b"],
                    "eligible_for_distillation": True,
                },
                {
                    "structure_node_id": "node-c",
                    "label": "参考文献",
                    "role": "bibliography",
                    "page_numbers": [3],
                    "structural_block_ids": ["structural-c"],
                    "eligible_for_distillation": False,
                },
            ],
        }
        source = {
            "document_id": "doc-1",
            "source_run_id": "source-1",
            "parse_run_id": "parse-1",
            "document_ir_hash": "sha256:ir",
            "source_file_id": "file-1",
            "source_file_sha256": "sha256:file",
            "parse_status": "success",
            "source_index_status": "ready",
            "source_chunk_count": 3,
        }
        units = [
            {"unit_id": "unit-a-1", "structure_node_id": "node-a"},
            {"unit_id": "unit-a-2", "structure_node_id": "node-a"},
        ]
        with tempfile.TemporaryDirectory() as temporary:
            workbench_root = Path(temporary)
            with (
                patch.object(targeted, "WORKBENCH_ROOT", workbench_root),
                patch.object(targeted, "resolve_current_source_run", return_value=source),
                patch.object(
                    targeted,
                    "_source_artifacts",
                    return_value=(
                        workbench_root / "source-1",
                        {"source_file_sha256": "sha256:file"},
                        packet,
                        structure,
                    ),
                ),
                patch.object(
                    targeted,
                    "search_document_source_hybrid",
                    return_value=(
                        [
                            {
                                "chunk_id": "chunk-a",
                                "paragraph_id": "block:page-block-a:window:1",
                                "text": "推荐章节命中内容",
                                "score": 1.0,
                            }
                        ],
                        {"retrieval_mode": "hybrid"},
                    ),
                ),
                patch.object(
                    targeted,
                    "_table_statuses",
                    return_value={"table-b": "needs_human_review"},
                ),
                patch.object(
                    targeted.scope_engine,
                    "build_scope_contract",
                    return_value={"scope_hash": "sha256:scope"},
                ),
                patch.object(
                    targeted.scope_engine,
                    "build_structure_units",
                    return_value=units,
                ),
                patch.object(targeted, "fetch_one", return_value=None),
            ):
                result = targeted.preview_targeted_scope(
                    object(),
                    document_id="doc-1",
                    objective_text="提取妊娠期推荐",
                )

            self.assertEqual(["node-a"], result["suggested_structure_node_ids"])
            self.assertEqual(2, result["estimated_unit_count"])
            self.assertEqual(4, result["maximum_model_calls"])
            rows = {row["structure_node_id"]: row for row in result["full_directory"]}
            self.assertEqual(2, rows["node-a"]["estimated_unit_count"])
            self.assertEqual("table_structure_untrusted", rows["node-b"]["blocking_reason"])
            self.assertEqual("scope_not_eligible", rows["node-c"]["blocking_reason"])
            self.assertEqual([], list(workbench_root.iterdir()))

    def test_objective_is_required_before_any_retrieval(self) -> None:
        with patch.object(targeted, "resolve_current_source_run") as resolver:
            with self.assertRaisesRegex(ValueError, "targeted_objective_required"):
                targeted.preview_targeted_scope(
                    object(),
                    document_id="doc-1",
                    objective_text=" ",
                )
        resolver.assert_not_called()

    def test_create_fails_before_artifact_creation_on_current_version_conflict(self) -> None:
        objective = "提取妊娠期推荐"
        with tempfile.TemporaryDirectory() as temporary:
            workbench_root = Path(temporary)
            with (
                patch.object(targeted, "WORKBENCH_ROOT", workbench_root),
                patch.object(
                    targeted,
                    "get_document",
                    return_value={
                        "document_id": "doc-1",
                        "title": "文档",
                        "logical_source_key": "logical-1",
                    },
                ),
                patch.object(
                    targeted,
                    "resolve_current_source_run",
                    return_value={
                        "source_run_id": "source-1",
                        "parse_run_id": "parse-1",
                        "document_ir_hash": "sha256:ir",
                    },
                ),
                patch.object(
                    targeted,
                    "_validate_expected_current",
                    side_effect=ValueError("current_version_conflict"),
                ),
            ):
                with self.assertRaisesRegex(ValueError, "current_version_conflict"):
                    targeted.create_targeted_derivation(
                        object(),
                        document_id="doc-1",
                        objective_text=objective,
                        objective_hash=targeted._hash(objective),
                        source_run_id="source-1",
                        parse_run_id="parse-1",
                        document_ir_hash="sha256:ir",
                        selected_structure_node_ids=["node-1"],
                        model_transmission_authorized=True,
                        expected_current_version_id=None,
                        created_by="admin",
                    )
            self.assertEqual([], list(workbench_root.iterdir()))

    def test_create_rejects_second_active_draft_before_model_resolution(self) -> None:
        objective = "提取妊娠期推荐"
        with tempfile.TemporaryDirectory() as temporary:
            workbench_root = Path(temporary)
            with (
                patch.object(targeted, "WORKBENCH_ROOT", workbench_root),
                patch.object(
                    targeted,
                    "get_document",
                    return_value={
                        "document_id": "doc-1",
                        "title": "文档",
                        "logical_source_key": "logical-1",
                    },
                ),
                patch.object(
                    targeted,
                    "resolve_current_source_run",
                    return_value={
                        "source_run_id": "source-1",
                        "parse_run_id": "parse-1",
                        "document_ir_hash": "sha256:ir",
                    },
                ),
                patch.object(targeted, "_validate_expected_current"),
                patch.object(
                    targeted,
                    "_active_targeted_draft",
                    return_value={"run_id": "existing-target"},
                ),
                patch.object(targeted, "bind_model_authorization") as authorize,
            ):
                with self.assertRaisesRegex(ValueError, "targeted_draft_already_active"):
                    targeted.create_targeted_derivation(
                        object(),
                        document_id="doc-1",
                        objective_text=objective,
                        objective_hash=targeted._hash(objective),
                        source_run_id="source-1",
                        parse_run_id="parse-1",
                        document_ir_hash="sha256:ir",
                        selected_structure_node_ids=["node-1"],
                        model_transmission_authorized=True,
                        expected_current_version_id=None,
                        created_by="admin",
                    )
            authorize.assert_not_called()
            self.assertEqual([], list(workbench_root.iterdir()))

    def test_create_rejects_missing_exact_extract_route_before_artifacts(self) -> None:
        objective = "提取妊娠期推荐"
        with tempfile.TemporaryDirectory() as temporary:
            workbench_root = Path(temporary)
            with (
                patch.object(targeted, "WORKBENCH_ROOT", workbench_root),
                patch.object(
                    targeted,
                    "get_document",
                    return_value={
                        "document_id": "doc-1",
                        "title": "文档",
                        "logical_source_key": "logical-1",
                    },
                ),
                patch.object(
                    targeted,
                    "resolve_current_source_run",
                    return_value={
                        "source_run_id": "source-1",
                        "parse_run_id": "parse-1",
                        "document_ir_hash": "sha256:ir",
                    },
                ),
                patch.object(targeted, "_validate_expected_current"),
                patch.object(
                    targeted,
                    "_active_targeted_draft",
                    return_value=None,
                ),
                patch.object(
                    targeted,
                    "require_exact_task_route",
                    side_effect=ValueError("targeted_model_route_required"),
                ),
                patch.object(targeted, "bind_model_authorization") as authorize,
            ):
                with self.assertRaisesRegex(
                    ValueError,
                    "targeted_model_route_required",
                ):
                    targeted.create_targeted_derivation(
                        object(),
                        document_id="doc-1",
                        objective_text=objective,
                        objective_hash=targeted._hash(objective),
                        source_run_id="source-1",
                        parse_run_id="parse-1",
                        document_ir_hash="sha256:ir",
                        selected_structure_node_ids=["node-1"],
                        model_transmission_authorized=True,
                        expected_current_version_id=None,
                        created_by="admin",
                    )
            authorize.assert_not_called()
            self.assertEqual([], list(workbench_root.iterdir()))


if __name__ == "__main__":
    unittest.main()
