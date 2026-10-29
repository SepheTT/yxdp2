from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


class TestDocumentIrRepositoryService(unittest.TestCase):
    def test_ocr_alignment_pages_are_persisted_and_hash_verified(self) -> None:
        from app.services.document_ir_repository_service import (
            TABLE_PAGE_ALIGNMENT_FILE, DocumentIrRepositoryError,
            persist_document_ir, verify_document_ir_artifacts,
        )

        alignment = {"contract_version": "table_page_alignment/v1",
                     "ocr_unverified_page_numbers": [1, 3]}
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            "os.environ", {"DOCUMENT_IR_STORAGE_ROOT": temp_dir}
        ):
            persisted = persist_document_ir(
                source_document_id="doc-1", parse_run_id="run-1",
                projection_write_token="token-1", manifest={}, source_packet={},
                document_ir={"ir_hash": "base-ir"}, table_page_alignment=alignment,
            )
            paths = persisted["artifact_paths"]
            self.assertEqual(verify_document_ir_artifacts(paths)[TABLE_PAGE_ALIGNMENT_FILE], alignment)
            Path(paths["files"][TABLE_PAGE_ALIGNMENT_FILE]).write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(DocumentIrRepositoryError, "artifact_hash_mismatch"):
                verify_document_ir_artifacts(paths)

    def test_table_page_safety_is_optional_hash_verified_artifact(self) -> None:
        from app.services.document_ir_repository_service import (
            TABLE_PAGE_SAFETY_FILE,
            persist_document_ir,
            verify_document_ir_artifacts,
        )
        from app.services.document_table_page_safety_service import (
            build_table_page_safety_receipt,
        )

        receipt = build_table_page_safety_receipt(
            excluded_page_numbers=[2],
            checked_page_numbers=[2],
            checked_cell_count=1,
            minimum_similarity=0.2,
            threshold=0.9,
        )
        document_ir = {"schema_version": "document_ir/v3", "ir_hash": "base-ir"}
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            "os.environ", {"DOCUMENT_IR_STORAGE_ROOT": temp_dir}
        ):
            persisted = persist_document_ir(
                source_document_id="doc-1",
                parse_run_id="run-1",
                projection_write_token="token-1",
                manifest={},
                source_packet={},
                document_ir=document_ir,
                table_page_safety=receipt,
            )
            paths = persisted["artifact_paths"]
            loaded = verify_document_ir_artifacts(paths, expected_document_ir_hash="base-ir")

        self.assertEqual(loaded[TABLE_PAGE_SAFETY_FILE], receipt)
        self.assertEqual(
            persisted["manifest"]["table_page_safety_hash"],
            paths["hashes"][TABLE_PAGE_SAFETY_FILE],
        )

    def test_visual_shadow_is_hash_verified_but_separate_from_document_ir(self) -> None:
        from app.services.document_ir_repository_service import (
            VISUAL_STRUCTURE_SHADOW_FILE,
            persist_document_ir,
            verify_document_ir_artifacts,
        )

        document_ir = {"schema_version": "document_ir/v3", "ir_hash": "base-ir"}
        shadow = {
            "schema_version": "document_visual_structure_shadow/v1",
            "base_document_ir_hash": "base-ir",
            "figures": [{"figure_id": "figure-1", "graph_extraction_status": "structured"}],
        }
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            "os.environ", {"DOCUMENT_IR_STORAGE_ROOT": temp_dir}
        ):
            persisted = persist_document_ir(
                source_document_id="doc-1",
                parse_run_id="run-1",
                projection_write_token="token-1",
                manifest={},
                source_packet={},
                document_ir=document_ir,
                structural_packet={},
                structure_map={},
                visual_structure_shadow=shadow,
            )
            paths = persisted["artifact_paths"]
            loaded = verify_document_ir_artifacts(
                paths,
                expected_document_ir_hash="base-ir",
            )

        self.assertEqual(loaded[VISUAL_STRUCTURE_SHADOW_FILE], shadow)
        self.assertEqual(loaded["document_ir.json"], document_ir)
        self.assertIn(VISUAL_STRUCTURE_SHADOW_FILE, paths["hashes"])

    def test_lightweight_ir_view_reads_and_verifies_only_document_ir(self) -> None:
        from app.services.document_ir_repository_service import (
            RAW_OCR_FILE,
            load_document_ir_view,
            persist_document_ir,
        )

        document_ir = {"schema_version": "document_ir/v3", "ir_hash": "base-ir"}
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            "os.environ", {"DOCUMENT_IR_STORAGE_ROOT": temp_dir}
        ):
            persisted = persist_document_ir(
                source_document_id="doc-1",
                parse_run_id="run-1",
                projection_write_token="token-1",
                manifest={},
                source_packet={},
                document_ir=document_ir,
                raw_ocr_payload={"large": "payload"},
            )
            paths = persisted["artifact_paths"]
            Path(paths["files"][RAW_OCR_FILE]).write_text("not json", encoding="utf-8")
            row = {
                "parse_run_id": "run-1",
                "source_document_id": "doc-1",
                "document_ir_hash": "base-ir",
                "artifact_paths_json": json.dumps(paths),
            }
            with patch(
                "app.services.document_ir_repository_service.fetch_one",
                return_value=row,
            ):
                loaded = load_document_ir_view(object(), "run-1")

        self.assertEqual(loaded["document_ir"], document_ir)

    def test_shared_ir_view_is_reused_until_file_or_identity_changes(self) -> None:
        import os
        from app.services import document_ir_repository_service as repo

        document_ir = {"schema_version": "document_ir/v3", "ir_hash": "base-ir"}
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            "os.environ", {"DOCUMENT_IR_STORAGE_ROOT": temp_dir}
        ), patch.object(repo, "_SHARED_VIEWS", repo.OrderedDict()), patch.object(repo, "_shared_view_bytes", 0):
            paths = repo.persist_document_ir(source_document_id="doc-1", parse_run_id="run-1",
                projection_write_token="token-1", manifest={}, source_packet={},
                document_ir=document_ir, raw_ocr_payload={})["artifact_paths"]
            row = {"parse_run_id": "run-1", "source_document_id": "doc-1", "document_ir_hash": "base-ir",
                   "artifact_paths_json": json.dumps(paths)}
            ir_path = Path(paths["files"][repo.DOCUMENT_IR_FILE])
            with patch.object(repo, "fetch_one", return_value=row), \
                    patch.object(repo, "_read_json", wraps=repo._read_json) as read:
                first = repo.load_document_ir_view(object(), "run-1", shared=True)
                self.assertIs(repo.load_document_ir_view(object(), "run-1", shared=True), first)
                self.assertIsNot(repo.load_document_ir_view(object(), "run-1"), first)
                self.assertEqual(read.call_count, 2)
                # A rewritten file is re-verified, so tampering still fails closed.
                ir_path.write_text(json.dumps({**document_ir, "extra": 1}), encoding="utf-8")
                os.utime(ir_path, ns=(1, 1))
                with self.assertRaisesRegex(repo.DocumentIrRepositoryError, "artifact_hash_mismatch"):
                    repo.load_document_ir_view(object(), "run-1", shared=True)
            with patch.object(repo, "fetch_one", return_value={**row, "document_ir_hash": "other-ir"}):
                with self.assertRaisesRegex(repo.DocumentIrRepositoryError, "artifact_hash_mismatch"):
                    repo.load_document_ir_view(object(), "run-1", shared=True)

    def test_shared_ir_cache_evicts_oldest_over_budget(self) -> None:
        from app.services import document_ir_repository_service as repo

        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            "os.environ", {"DOCUMENT_IR_STORAGE_ROOT": temp_dir}
        ), patch.object(repo, "_SHARED_VIEWS", repo.OrderedDict()), patch.object(repo, "_shared_view_bytes", 0):
            rows = {}
            for index in range(3):
                run = f"run-{index}"
                ir = {"schema_version": "document_ir/v3", "ir_hash": run, "pad": "x" * 100}
                paths = repo.persist_document_ir(source_document_id="doc", parse_run_id=run,
                    projection_write_token=run, manifest={}, source_packet={}, document_ir=ir,
                    raw_ocr_payload={})["artifact_paths"]
                rows[run] = {"parse_run_id": run, "source_document_id": "doc", "document_ir_hash": run,
                             "artifact_paths_json": json.dumps(paths)}
            size = Path(json.loads(rows["run-0"]["artifact_paths_json"])["files"][repo.DOCUMENT_IR_FILE]).stat().st_size
            with patch.object(repo, "_SHARED_VIEWS_MAX_FILE_BYTES", size * 2), \
                    patch.object(repo, "fetch_one", side_effect=lambda _c, _q, args: rows[args[0]]):
                for run in rows:
                    repo.load_document_ir_view(object(), run, shared=True)
                self.assertEqual([key[0] for key in repo._SHARED_VIEWS], ["run-1", "run-2"])
                self.assertLessEqual(repo._shared_view_bytes, size * 2)


if __name__ == "__main__":
    unittest.main()
