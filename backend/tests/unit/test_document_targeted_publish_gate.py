from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services import document_distillation_publish_service as publish
from app.services import document_distillation_workbench as workbench


class DocumentTargetedPublishGateTest(unittest.TestCase):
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

    def test_targeted_gate_uses_selected_ledger_without_source_full_coverage(self) -> None:
        with tempfile.TemporaryDirectory(prefix="targeted-publish-") as temporary:
            run_dir = Path(temporary) / "target-run"
            run_dir.mkdir()
            manifest, progress = self._artifacts(run_dir)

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

            with (
                patch.object(publish, "fetch_one", side_effect=fake_fetch_one),
                patch.object(
                    publish,
                    "active_targeted_draft",
                    return_value={"run_id": run_dir.name},
                ),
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
