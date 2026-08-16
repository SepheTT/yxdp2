from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.services import document_targeted_derivation_service as targeted
from app.services.document_distillation_pipeline import (
    SCOPE_ARTIFACT_MODE,
    DocumentDistillationError,
)


def _write_target(
    workbench_root: Path,
    run_id: str,
    *,
    status: str,
    document_id: str = "doc-1",
    run_kind: str = "targeted_derivation",
) -> Path:
    run_dir = workbench_root / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "source_manifest.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "run_kind": run_kind,
                "artifact_mode": SCOPE_ARTIFACT_MODE,
                "targeted_status": status,
                "document_governance": {"document_id": document_id},
            }
        ),
        encoding="utf-8",
    )
    return run_dir


class DocumentTargetedDerivationServiceTest(unittest.TestCase):
    def test_registered_targeted_run_is_not_an_execution_draft(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workbench_root = Path(temporary)
            _write_target(workbench_root, "target-1", status="prepared")
            with patch.object(
                targeted,
                "WORKBENCH_ROOT",
                workbench_root,
            ), patch.object(
                targeted,
                "fetch_all",
                return_value=[{"run_id": "target-1"}],
            ):
                active = targeted.active_targeted_execution_draft(
                    "doc-1",
                    conn=object(),
                )

        self.assertIsNone(active)

    def test_review_pending_target_does_not_block_the_next_target(self) -> None:
        """The frozen boundary: waiting for a person is not owning the pipeline."""
        with tempfile.TemporaryDirectory() as temporary:
            workbench_root = Path(temporary)
            _write_target(workbench_root, "target-1", status="review_pending")
            with patch.object(targeted, "WORKBENCH_ROOT", workbench_root), patch.object(
                targeted,
                "fetch_all",
                return_value=[],
            ):
                self.assertIsNone(
                    targeted.active_targeted_execution_draft("doc-1", conn=object())
                )
                # The same run is still a live non-terminal target for every
                # other reader; only the creation gate stopped counting it.
                self.assertEqual(
                    "target-1",
                    str(
                        (
                            targeted._active_targeted_draft("doc-1", conn=object())
                            or {}
                        ).get("run_id")
                    ),
                )

    def test_every_execution_status_still_blocks_the_next_target(self) -> None:
        for status in ("prepared", "running", "partially_failed"):
            with self.subTest(status=status):
                with tempfile.TemporaryDirectory() as temporary:
                    workbench_root = Path(temporary)
                    _write_target(workbench_root, "target-1", status=status)
                    with patch.object(
                        targeted, "WORKBENCH_ROOT", workbench_root
                    ), patch.object(targeted, "fetch_all", return_value=[]):
                        active = targeted.active_targeted_execution_draft(
                            "doc-1",
                            conn=object(),
                        )
                self.assertEqual("target-1", str((active or {}).get("run_id")))

    def test_source_stale_target_does_not_block_targeting_the_new_source(self) -> None:
        """A stale run belongs to the *old* source, so it must not hold the slot.

        Keeping it in the blocking set meant a new source version could never be
        targeted at all: the stale run has no path out except a manual discard.
        """
        with tempfile.TemporaryDirectory() as temporary:
            workbench_root = Path(temporary)
            _write_target(workbench_root, "target-1", status="source_stale")
            with patch.object(targeted, "WORKBENCH_ROOT", workbench_root), patch.object(
                targeted, "fetch_all", return_value=[]
            ):
                self.assertIsNone(
                    targeted.active_targeted_execution_draft("doc-1", conn=object())
                )
                # Still a visible, non-terminal target with its disposal hint.
                self.assertEqual(
                    "target-1",
                    str(
                        (targeted._active_targeted_draft("doc-1", conn=object()) or {}).get(
                            "run_id"
                        )
                    ),
                )
        self.assertNotIn("source_stale", targeted.TARGETED_EXECUTION_BLOCKING)
        self.assertIn("source_stale", targeted.TARGETED_NON_TERMINAL)

    def test_status_write_allowlist_still_accepts_review_pending(self) -> None:
        self.assertIn("review_pending", targeted.TARGETED_NON_TERMINAL)
        self.assertNotIn("review_pending", targeted.TARGETED_EXECUTION_BLOCKING)
        with tempfile.TemporaryDirectory() as temporary:
            workbench_root = Path(temporary)
            _write_target(workbench_root, "target-1", status="running")
            with patch.object(targeted, "WORKBENCH_ROOT", workbench_root):
                result = targeted.set_targeted_status(
                    "target-1",
                    "review_pending",
                    expected_document_id="doc-1",
                )
                self.assertEqual("review_pending", result["targeted_status"])
                # And discarding a superseded target needs no version guard.
                discarded = targeted.set_targeted_status(
                    "target-1",
                    "discarded",
                    expected_document_id="doc-1",
                )
        self.assertEqual("discarded", discarded["targeted_status"])

    def test_reviewable_target_is_addressed_by_document_and_run(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workbench_root = Path(temporary)
            # Two pending targets coexist; a directory scan would answer with
            # whichever it reached first, so identity must come from the run id.
            _write_target(workbench_root, "target-a", status="review_pending")
            _write_target(workbench_root, "target-b", status="review_pending")
            _write_target(workbench_root, "target-c", status="discarded")
            _write_target(workbench_root, "target-d", status="prepared")
            _write_target(
                workbench_root, "target-e", status="review_pending", document_id="doc-2"
            )
            with patch.object(targeted, "WORKBENCH_ROOT", workbench_root):
                for run_id in ("target-a", "target-b"):
                    self.assertEqual(
                        run_id,
                        targeted.reviewable_targeted_run("doc-1", run_id)["run_id"],
                    )
                # A discarded target and a still-executing one fail closed.
                for run_id in ("target-c", "target-d"):
                    with self.assertRaisesRegex(ValueError, "targeted_draft_conflict"):
                        targeted.reviewable_targeted_run("doc-1", run_id)
                # Another document's target is never this document's to publish.
                with self.assertRaisesRegex(
                    ValueError, "distilled_run_document_mismatch"
                ):
                    targeted.reviewable_targeted_run("doc-1", "target-e")
                with self.assertRaises(DocumentDistillationError):
                    targeted.reviewable_targeted_run("doc-1", "target-missing")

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
                patch(
                    "app.services.document_retrieval_gateway.search",
                    return_value=SimpleNamespace(
                        candidates=(
                            {
                                "chunk_id": "chunk-a",
                                "paragraph_id": "block:page-block-a:window:1",
                                "text": "推荐章节命中内容",
                                "score": 1.0,
                            },
                        ),
                        trace={
                            "retrieval_contract_version": "document_retrieval_gateway/v3",
                            "authorization_scope_hash": "sha256:test",
                        },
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
                    actor_user_id="admin-1",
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
                    actor_user_id="admin-1",
                )
        resolver.assert_not_called()

    def test_preview_requires_persisted_actor_identity(self) -> None:
        with self.assertRaisesRegex(
            ValueError, "document_retrieval_authorization_required"
        ):
            targeted.preview_targeted_scope(
                object(),
                document_id="doc-1",
                objective_text="提取妊娠期推荐",
                actor_user_id="",
            )

    def test_full_document_preview_uses_exact_structure_scan_not_top_k(self) -> None:
        source = {
            "source_run_id": "source-1",
            "parse_run_id": "parse-1",
            "source_document_id": "kb-doc-1",
            "document_ir_hash": "sha256:ir",
        }
        structure = {
            "nodes": [
                {
                    "structure_node_id": "node-1",
                    "label": "第一章",
                    "role": "section",
                    "page_numbers": [1],
                    "structural_block_ids": ["block-1"],
                    "eligible_for_distillation": True,
                }
            ]
        }
        packet = {
            "blocks": [
                {"block_id": "block-1", "parent_page_block_id": "page-block-1"}
            ]
        }
        with patch.object(
            targeted, "resolve_current_source_run", return_value=source
        ), patch.object(
            targeted,
            "_source_artifacts",
            return_value=(Path("/tmp/source-1"), {}, packet, structure),
        ), patch.object(
            targeted, "_table_statuses", return_value={}
        ), patch.object(
            targeted.scope_engine,
            "build_scope_contract",
            return_value={"scope_hash": "sha256:scope"},
        ), patch.object(
            targeted.scope_engine,
            "build_structure_units",
            return_value=[{"unit_id": "unit-1", "structure_node_id": "node-1"}],
        ), patch.object(
            targeted,
            "fetch_one",
            side_effect=[
                {
                    "source_document_id": "kb-doc-1",
                    "parse_run_id": "parse-1",
                    "projection_id": "projection-1",
                    "document_ir_hash": "sha256:ir",
                    "structure_annotation_id": "annotation-1",
                    "annotation_hash": "sha256:annotation",
                },
                None,
            ],
        ), patch(
            "app.services.document_retrieval_gateway.search"
        ) as gateway_search:
            result = targeted.preview_targeted_scope(
                object(),
                document_id="doc-1",
                objective_text="提取全文全部章节",
                actor_user_id="admin-1",
            )

        gateway_search.assert_not_called()
        self.assertEqual(result["suggested_structure_node_ids"], ["node-1"])
        receipt = result["retrieval"]["coverage_receipt"]
        self.assertTrue(receipt["complete"])
        self.assertEqual(
            receipt["contract_version"], "document_structural_completeness/v1"
        )
        self.assertEqual(receipt["projection_id"], "projection-1")
        self.assertEqual(receipt["expected_unit_ids"], ["node-1"])
        self.assertEqual(receipt["returned_unit_ids"], ["node-1"])
        self.assertIn("node-1", receipt["unit_hashes"])
        self.assertEqual(result["scope_resolution_status"], "complete")

    def test_create_fails_before_artifact_creation_on_source_anchor_drift(self) -> None:
        """The source anchor is the only creation baseline that may refuse.

        A newer *current version* must not: that is what made one target's publish
        permanently expire every other pending target.
        """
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
                        "source_run_id": "source-2",
                        "parse_run_id": "parse-2",
                        "document_ir_hash": "sha256:ir-2",
                    },
                ),
            ):
                with self.assertRaisesRegex(ValueError, "targeted_source_stale"):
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
                        created_by="admin",
                    )
            self.assertEqual([], list(workbench_root.iterdir()))

    def test_create_records_current_version_as_lineage_without_asserting_it(self) -> None:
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
                # A current version exists and is *not* what the caller had in
                # mind; creation still proceeds past this point.
                patch.object(
                    targeted,
                    "fetch_one",
                    return_value={"version_id": "version-newer"},
                ),
                patch.object(targeted, "_active_targeted_draft", return_value=None),
                patch.object(
                    targeted,
                    "require_exact_task_route",
                    side_effect=ValueError("targeted_model_route_required"),
                ),
            ):
                # The next gate is the model route, i.e. the current version was
                # read for lineage only and refused nothing.
                with self.assertRaisesRegex(ValueError, "targeted_model_route_required"):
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
                patch.object(targeted, "_read_current_version_id", return_value=None),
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
                patch.object(targeted, "_read_current_version_id", return_value=None),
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
                        created_by="admin",
                    )
            authorize.assert_not_called()
            self.assertEqual([], list(workbench_root.iterdir()))


if __name__ == "__main__":
    unittest.main()
