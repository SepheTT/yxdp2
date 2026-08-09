from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services import document_distillation_publish_service as publish
from app.services import document_distillation_workbench as workbench
from app.services import document_targeted_derivation_service as targeted
from app.services.document_distillation_pipeline import SCOPE_ARTIFACT_MODE


class DocumentTargetedPublishGateTest(unittest.TestCase):
    def _write_manifest(
        self,
        run_dir: Path,
        manifest: dict,
        *,
        status: str,
        document_id: str = "doc-1",
    ) -> None:
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "source_manifest.json").write_text(
            json.dumps(
                {
                    **manifest,
                    "run_id": run_dir.name,
                    "artifact_mode": SCOPE_ARTIFACT_MODE,
                    "targeted_status": status,
                    "document_governance": {"document_id": document_id},
                }
            ),
            encoding="utf-8",
        )

    def _artifacts(self, run_dir: Path) -> tuple[dict, dict]:
        item_id = "item-1"
        quote = "妊娠期间应监测血药浓度。"
        ref = {
            "parse_run_id": "parse-1",
            "source_chunk_id": "block-1",
            "document_block_id": "document-block-1",
            "paragraph_id": "paragraph-1",
            "page_no": 1,
            "quote_text": quote,
            "quote_hash": workbench.quote_hash(quote),
        }
        manifest = {
            "run_kind": "targeted_derivation",
            "source_run_id": "source-1",
            "source_parse_run_id": "parse-1",
            "source_document_ir_hash": "sha256:ir",
            "source_file_id": "file-1",
            "source_file_sha256": "sha256:file",
        }
        scope = {
            "scope_hash": "sha256:scope",
            "completeness_policy": "selected_accounting",
        }
        coverage = {
            "scope_hash": "sha256:scope",
            "coverage_hash": "sha256:target-coverage",
            "review_ready": True,
            "nodes": [
                {
                    "structure_node_id": "node-1",
                    "in_scope": True,
                    "candidate_item_ids": [item_id],
                }
            ],
        }
        (run_dir / "scope_contract.json").write_text(json.dumps(scope))
        (run_dir / "coverage_ledger.json").write_text(json.dumps(coverage))
        (run_dir / "unit_manifest.json").write_text(
            json.dumps({"units": [{"unit_id": "unit-1"}]})
        )
        (run_dir / "targeted_unit_state.json").write_text(
            json.dumps(
                {
                    "units": {
                        "unit-1": {
                            "status": "completed_with_items",
                            "call_count": 2,
                        }
                    }
                }
            )
        )
        (run_dir / "aggregate_artifact.json").write_text(
            json.dumps({"items": [{"item_id": item_id, "source_refs": [ref]}]})
        )
        progress = {
            "complete": True,
            "accepted_count": 1,
            "decisions": [{"item_id": item_id, "action": "accept"}],
        }
        return manifest, progress

    def _fake_fetch_one(self):
        def fake_fetch_one(_conn, sql, _params):
            if "FROM document_parse_runs" in sql:
                return {
                    "parse_run_id": "parse-1",
                    "distillation_run_id": "source-1",
                    "document_id": "doc-1",
                    "document_ir_hash": "sha256:ir",
                    "parse_status": "success",
                    "source_file_id": "file-1",
                    "source_file_sha256": "sha256:file",
                    "coverage_state_hash": "sha256:source-coverage-incomplete",
                    "table_asset_hash": "sha256:tables",
                }
            if "FROM files" in sql:
                return {"file_sha256": "sha256:file"}
            if "FROM document_blocks" in sql:
                return {"block_id": "block-1"}
            if "FROM distilled_document_versions" in sql:
                return None
            self.fail(f"unexpected query: {sql}")

        return fake_fetch_one

    def test_targeted_gate_uses_selected_ledger_without_source_full_coverage(self) -> None:
        with tempfile.TemporaryDirectory(prefix="targeted-publish-") as temporary:
            workbench_root = Path(temporary)
            run_dir = workbench_root / "target-run"
            run_dir.mkdir()
            manifest, progress = self._artifacts(run_dir)
            self._write_manifest(run_dir, manifest, status="review_pending")

            with (
                patch.object(targeted, "WORKBENCH_ROOT", workbench_root),
                patch.object(publish, "fetch_one", side_effect=self._fake_fetch_one()),
                patch.object(
                    publish,
                    "load_source_coverage_ledger",
                    side_effect=AssertionError(
                        "targeted publish must not require full source coverage"
                    ),
                ),
            ):
                parse_row, coverage, coverage_hash = publish._validate_targeted_publish_gate(
                    object(),
                    document_id="doc-1",
                    derivation_run_id=run_dir.name,
                    run_dir=run_dir,
                    manifest=manifest,
                    progress=progress,
                    accepted_workbench_ids={"item-1"},
                )

        self.assertEqual("parse-1", parse_row["parse_run_id"])
        self.assertEqual("sha256:target-coverage", coverage["coverage_hash"])
        self.assertTrue(coverage_hash.startswith("sha256:"))

    def test_structural_scope_ref_resolves_parent_page_by_block_id(self) -> None:
        quote = "妊娠期间应监测血药浓度。"
        ref = {
            "parse_run_id": "parse-1",
            "source_chunk_id": "structural-block-1",
            "document_block_id": "page-block-1",
            "paragraph_id": "block:page-block-1:window:1",
            "quote_text": quote,
            "quote_hash": workbench.quote_hash(quote),
        }

        def fake_fetch_one(_conn, sql, params):
            if "FROM document_blocks" not in sql:
                self.fail(f"unexpected query: {sql}")
            if params == ("parse-1", "structural-block-1"):
                return None
            if params == ("parse-1", "page-block-1") and "AND block_id=%s" in sql:
                return {"block_id": "page-block-1"}
            return None

        with patch.object(publish, "fetch_one", side_effect=fake_fetch_one):
            self.assertTrue(
                publish._targeted_source_ref_valid(
                    object(),
                    parse_run_id="parse-1",
                    source_run_id="source-1",
                    ref=ref,
                )
            )

    def test_each_pending_target_publishes_as_itself_and_only_itself(self) -> None:
        """Two targets wait for review; the gate answers about the named one.

        The old gate asked "is the document's active draft this run?", which a
        directory scan answered with whichever draft it reached first — so the
        other pending target could never be published at all.
        """
        with tempfile.TemporaryDirectory(prefix="targeted-publish-") as temporary:
            workbench_root = Path(temporary)
            run_dirs = {}
            for name in ("target-a", "target-b", "target-cancelled"):
                run_dir = workbench_root / name
                run_dir.mkdir()
                manifest, progress = self._artifacts(run_dir)
                run_dirs[name] = (run_dir, manifest, progress)
            for name in ("target-a", "target-b"):
                self._write_manifest(run_dirs[name][0], run_dirs[name][1], status="review_pending")
            self._write_manifest(
                run_dirs["target-cancelled"][0],
                run_dirs["target-cancelled"][1],
                status="cancelled",
            )

            with (
                patch.object(targeted, "WORKBENCH_ROOT", workbench_root),
                patch.object(publish, "fetch_one", side_effect=self._fake_fetch_one()),
                patch.object(
                    publish,
                    "load_source_coverage_ledger",
                    side_effect=AssertionError("targeted publish reads its own ledger"),
                ),
            ):
                for name in ("target-a", "target-b"):
                    run_dir, manifest, progress = run_dirs[name]
                    parse_row, _coverage, _hash = publish._validate_targeted_publish_gate(
                        object(),
                        document_id="doc-1",
                        derivation_run_id=run_dir.name,
                        run_dir=run_dir,
                        manifest=manifest,
                        progress=progress,
                        accepted_workbench_ids={"item-1"},
                    )
                    self.assertEqual("parse-1", parse_row["parse_run_id"])

                # A cancelled target fails closed even while two valid pending
                # drafts sit next to it in the same workbench root.
                run_dir, manifest, progress = run_dirs["target-cancelled"]
                with self.assertRaisesRegex(ValueError, "targeted_draft_conflict"):
                    publish._validate_targeted_publish_gate(
                        object(),
                        document_id="doc-1",
                        derivation_run_id=run_dir.name,
                        run_dir=run_dir,
                        manifest=manifest,
                        progress=progress,
                        accepted_workbench_ids={"item-1"},
                    )

                # And no target belongs to a document it was not created under.
                # The parse-binding guard is the first to notice, and it is the
                # one that keeps failing closed.
                run_dir, manifest, progress = run_dirs["target-a"]
                with self.assertRaisesRegex(ValueError, "targeted_source_stale"):
                    publish._validate_targeted_publish_gate(
                        object(),
                        document_id="doc-2",
                        derivation_run_id=run_dir.name,
                        run_dir=run_dir,
                        manifest=manifest,
                        progress=progress,
                        accepted_workbench_ids={"item-1"},
                    )

    def _publish_manifest(self, run_dir: Path) -> dict:
        manifest = {
            "run_kind": "targeted_derivation",
            "artifact_mode": SCOPE_ARTIFACT_MODE,
            "targeted_status": "review_pending",
            "document_governance": {"document_id": "doc-1", "parent_version_id": "v-1"},
            "source_run_id": "source-1",
            "source_parse_run_id": "parse-1",
            "source_document_ir_hash": "sha256:ir",
            "source_file_sha256": "sha256:file",
            "expected_current_version_id": "v-1",
        }
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "source_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return manifest

    def test_superseded_target_fails_closed_without_creating_a_second_version(self) -> None:
        """A published while B held v-1 as its baseline: B must not rebase onto A."""
        with tempfile.TemporaryDirectory(prefix="targeted-publish-") as temporary:
            run_dir = Path(temporary) / "target-b"
            self._publish_manifest(run_dir)

            def fake_fetch_one(_conn, sql, _params):
                if "FROM distilled_document_versions" in sql and "lifecycle_status='current'" in sql:
                    # A already published; the current version moved on.
                    return {"version_id": "v-2"}
                self.fail(f"unexpected query: {sql}")

            with (
                patch.object(publish, "get_document", return_value={"document_id": "doc-1"}),
                patch.object(publish, "fetch_one", side_effect=fake_fetch_one),
                patch.object(publish, "register_version") as register,
                patch.object(publish, "activate_version") as activate,
                patch.object(
                    publish,
                    "import_workbench_run_to_knowledge_staging",
                ) as staging,
            ):
                with self.assertRaisesRegex(ValueError, "current_version_conflict"):
                    publish.publish_reviewed_distillation_version(
                        object(),
                        document_id="doc-1",
                        run_dir=run_dir,
                        actor_user_id="admin",
                        expected_current_version_id="v-1",
                    )

        register.assert_not_called()
        activate.assert_not_called()
        staging.assert_not_called()

    def test_repeating_one_publish_request_returns_the_same_version(self) -> None:
        with tempfile.TemporaryDirectory(prefix="targeted-publish-") as temporary:
            run_dir = Path(temporary) / "target-a"
            self._publish_manifest(run_dir)
            registered = {
                "version_id": "v-2",
                "version_number": 2,
                "collection_id": "collection-1",
                "lifecycle_status": "current",
                "parse_run_id": "parse-1",
                "table_asset_hash": "sha256:tables",
            }

            def fake_fetch_one(_conn, sql, _params):
                if "FROM distilled_document_versions" in sql and "lifecycle_status='current'" in sql:
                    return {"version_id": "v-1"}
                if "FROM distilled_document_versions" in sql and "run_id=%s" in sql:
                    return registered
                self.fail(f"unexpected query: {sql}")

            parse_row = {"parse_run_id": "parse-1", "table_asset_hash": "sha256:tables"}
            with (
                patch.object(publish, "get_document", return_value={"document_id": "doc-1"}),
                patch.object(publish, "fetch_one", side_effect=fake_fetch_one),
                patch.object(
                    publish,
                    "resolve_current_source_run",
                    return_value={
                        "source_run_id": "source-1",
                        "parse_run_id": "parse-1",
                        "document_ir_hash": "sha256:ir",
                    },
                ),
                patch.object(
                    publish,
                    "_coverage_inputs",
                    return_value=({"scope_hash": "sha256:scope"}, {"review_ready": True}),
                ),
                patch.object(
                    publish,
                    "human_decision_progress",
                    return_value={
                        "complete": True,
                        "accepted_count": 1,
                        "decisions": [{"item_id": "item-1", "action": "accept"}],
                    },
                ),
                patch.object(publish, "validate_scope_run", return_value={"go_qualified": True}),
                patch.object(publish, "reviewed_decisions_hash", return_value="sha256:decisions"),
                patch.object(
                    publish,
                    "_validate_targeted_publish_gate",
                    return_value=(parse_row, {"coverage_hash": "sha256:target"}, "sha256:coverage"),
                ),
                patch.object(
                    publish,
                    "project_current_version_to_skill_kb",
                    return_value={"status": "applied"},
                ),
                patch.object(publish, "register_version") as register,
                patch.object(publish, "activate_version") as activate,
            ):
                # The registered row carries the config hash this request rebuilds,
                # so the drift guard has to agree before the idempotent return.
                registered["coverage_hash"] = "sha256:coverage"
                registered["distillation_config_hash"] = publish._canonical_hash(
                    {
                        "model_id": None,
                        "reviewer_model_id": None,
                        "prompt_version": None,
                        "review_prompt_version": None,
                        "parse_strategy": None,
                        "decisions_hash": "sha256:decisions",
                    }
                )
                result = publish.publish_reviewed_distillation_version(
                    object(),
                    document_id="doc-1",
                    run_dir=run_dir,
                    actor_user_id="admin",
                    expected_current_version_id="v-1",
                )

        self.assertTrue(result["already_applied"])
        self.assertEqual("v-2", result["version_id"])
        register.assert_not_called()
        activate.assert_not_called()

    def test_table_reference_requires_exact_server_header_paths(self) -> None:
        ref = {
            "parse_run_id": "parse-1",
            "quote_text": "A 推荐",
            "quote_hash": workbench.quote_hash("A 推荐"),
            "table_id": "table-1",
            "row_id": "row-1",
            "cell_ids": ["cell-1", "cell-2"],
            "cell_header_paths": {
                "cell-1": ["药物"],
                "cell-2": ["推荐级别"],
            },
        }

        def fake_fetch_one(_conn, sql, _params):
            if "FROM document_tables" in sql:
                return {"structure_status": "structured"}
            self.fail(f"unexpected query: {sql}")

        cells = [
            {"cell_id": "cell-1", "header_path_json": '["药物"]'},
            {"cell_id": "cell-2", "header_path_json": '["推荐级别"]'},
        ]
        with patch.object(publish, "fetch_one", side_effect=fake_fetch_one), patch.object(
            publish,
            "fetch_all",
            return_value=cells,
        ):
            self.assertTrue(
                publish._targeted_source_ref_valid(
                    object(),
                    parse_run_id="parse-1",
                    source_run_id="source-1",
                    ref=ref,
                )
            )
            drifted = {
                **ref,
                "cell_header_paths": {
                    "cell-1": ["药物"],
                    "cell-2": ["错误表头"],
                },
            }
            self.assertFalse(
                publish._targeted_source_ref_valid(
                    object(),
                    parse_run_id="parse-1",
                    source_run_id="source-1",
                    ref=drifted,
                )
            )


if __name__ == "__main__":
    unittest.main()
