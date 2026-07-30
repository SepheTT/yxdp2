from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from app.core.database import execute, fetch_one, get_conn, utc_now_iso
from app.services import document_distillation_publish_service as publish
from app.services import document_target_result_service as results
from app.services import document_targeted_derivation_service as targeted
from app.services.document_distillation_lifecycle_service import (
    create_document,
    resolve_chat_context,
)
from app.services.document_distillation_pipeline import SCOPE_ARTIFACT_MODE
from app.services.knowledge_item_service import quote_hash


class DocumentTargetResultServiceTest(unittest.TestCase):
    """独立保存: one mutable saved result per target, closed by the source anchor."""

    def setUp(self) -> None:
        self.conn_ctx = get_conn()
        self.conn = self.conn_ctx.__enter__()
        self.token = uuid.uuid4().hex[:12]
        self.now = utc_now_iso()
        self.file_id = f"tr-file-{self.token}"
        self.parse_run_id = f"tr-parse-{self.token}"
        self.source_run_id = f"tr-source-{self.token}"
        self.ir_hash = f"sha256:ir-{self.token}"
        self.document = create_document(
            self.conn,
            title="Target result guideline",
            owner_user_id="tr-admin",
            source_authority="tr-test",
            logical_source_key=self.token,
        )
        self.document_id = str(self.document["document_id"])
        execute(
            self.conn,
            """INSERT INTO files(file_id,original_name,stored_path,storage_backend,storage_key,storage_status,
                 file_sha256,file_size_bytes,uploaded_by,created_at,visibility_scope,owner_user_id,
                 source_channel,lifecycle_status)
               VALUES(%s,'tr.pdf',%s,'local',%s,'available',%s,100,'tr-admin',%s,'user','tr-admin',
                 'document_distillation','active')""",
            (self.file_id, f"/tmp/{self.file_id}.pdf", f"tests/{self.file_id}.pdf", f"sha256:{self.token}", self.now),
        )
        execute(
            self.conn,
            """INSERT INTO document_parse_runs(parse_run_id,distillation_run_id,document_id,source_file_id,
                 source_file_sha256,parse_strategy,parser_backend,parse_plan_hash,parse_status,document_ir_hash,
                 table_asset_hash,coverage_state_hash,artifact_paths_json,created_by,created_at,updated_at)
               VALUES(%s,%s,%s,%s,%s,'mineru_table_first','mineru','sha256:plan','success',%s,%s,%s,'{}',
                 'tr-admin',%s,%s)""",
            (
                self.parse_run_id,
                self.source_run_id,
                self.document_id,
                self.file_id,
                f"sha256:{self.token}",
                self.ir_hash,
                f"sha256:tables-{self.token}",
                f"sha256:coverage-{self.token}",
                self.now,
                self.now,
            ),
        )
        self.source = {
            "document_id": self.document_id,
            "source_run_id": self.source_run_id,
            "parse_run_id": self.parse_run_id,
            "document_ir_hash": self.ir_hash,
            "source_file_id": self.file_id,
            "source_file_sha256": f"sha256:{self.token}",
        }
        self.parse_row = {
            "parse_run_id": self.parse_run_id,
            "coverage_state_hash": f"sha256:coverage-{self.token}",
            "table_asset_hash": f"sha256:tables-{self.token}",
        }

    def tearDown(self) -> None:
        self.conn.rollback()
        self.conn_ctx.__exit__(None, None, None)

    # ─── fixtures ────────────────────────────────────────────────────

    def _run_dir(self, root: Path, run_id: str, *, item_ids: list[str]) -> Path:
        run_dir = root / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "source_manifest.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "run_kind": "targeted_derivation",
                    "artifact_mode": SCOPE_ARTIFACT_MODE,
                    "targeted_status": "review_pending",
                    "document_governance": {"document_id": self.document_id},
                    "objective_text": "提取妊娠期推荐",
                    "objective_hash": "sha256:objective",
                    "source_run_id": self.source_run_id,
                    "source_parse_run_id": self.parse_run_id,
                    "source_document_ir_hash": self.ir_hash,
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "scope_contract.json").write_text(
            json.dumps({"scope_hash": "sha256:scope", "completeness_policy": "selected_accounting"}),
            encoding="utf-8",
        )
        (run_dir / "aggregate_artifact.json").write_text(
            json.dumps({"items": [self._aggregate_item(item_id) for item_id in item_ids]}),
            encoding="utf-8",
        )
        return run_dir

    def _aggregate_item(self, item_id: str, *, claim: str | None = None) -> dict:
        quote = f"原文摘录 {item_id}"
        return {
            "item_id": item_id,
            "stable_item_key": f"stable-{item_id}",
            "source_record_id": f"record-{item_id}",
            "item_type": "recommendation",
            "claim_text": claim or f"陈述 {item_id}",
            "subject": {"drug_ids": ["asm"]},
            "normalized_payload": {},
            "condition_expression": {},
            "required_facts": [],
            "proposed_outlets": ["source_rag_only"],
            "source_refs": [
                {
                    "doc_id": f"document:{self.file_id}",
                    "doc_title": "Target result guideline",
                    "source_chunk_id": f"block-{item_id}",
                    "page_no": 3,
                    "paragraph_id": f"paragraph-{item_id}",
                    "section": "page:3",
                    "quote_text": quote,
                    "quote_hash": quote_hash(quote),
                    "owner_type": "recommendation",
                    "owner_id": f"record-{item_id}",
                    "source_type": "document_distillation_v3c",
                    "parse_run_id": self.parse_run_id,
                }
            ],
        }

    def _progress(self, item_ids: list[str], *, revised: dict[str, str] | None = None) -> dict:
        revised = revised or {}
        return {
            "complete": True,
            "candidate_count": len(item_ids),
            "decided_count": len(item_ids),
            "accepted_count": len(item_ids),
            "decisions": [
                {
                    "item_id": item_id,
                    "action": "accept",
                    **(
                        {"revised_statement_text": revised[item_id], "reviewer_attested_source_support": True}
                        if item_id in revised
                        else {}
                    ),
                }
                for item_id in item_ids
            ],
        }

    def _save(
        self,
        run_dir: Path,
        *,
        progress: dict,
        expected_result_revision: int | None,
        decisions_hash: str = "sha256:decisions",
        scope_hash: str = "sha256:scope",
        parse_run_id: str | None = None,
        coverage_state_hash: str | None = None,
        table_asset_hash: str | None = None,
        source: dict | None = None,
        gate_error: Exception | None = None,
    ) -> dict:
        gate = (
            patch.object(publish, "validate_targeted_result_gate", side_effect=gate_error)
            if gate_error
            else patch.object(
                publish,
                "validate_targeted_result_gate",
                return_value=(self.parse_row, {"coverage_hash": "sha256:target-coverage"}, "sha256:coverage-hash"),
            )
        )
        with patch.object(
            results, "resolve_current_source_run", return_value=source or self.source
        ), patch.object(results, "human_decision_progress", return_value=progress), patch.object(
            publish, "reviewed_decisions_hash", return_value="sha256:decisions"
        ), patch.object(
            targeted, "WORKBENCH_ROOT", run_dir.parent
        ), gate:
            return results.save_target_result(
                self.conn,
                document_id=self.document_id,
                run_id=run_dir.name,
                run_dir=run_dir,
                actor_user_id="tr-admin",
                expected_scope_hash=scope_hash,
                expected_decisions_hash=decisions_hash,
                expected_parse_run_id=parse_run_id or self.parse_run_id,
                expected_coverage_state_hash=coverage_state_hash or self.parse_row["coverage_state_hash"],
                expected_table_asset_hash=table_asset_hash or self.parse_row["table_asset_hash"],
                expected_result_revision=expected_result_revision,
            )

    # ─── tests ───────────────────────────────────────────────────────

    def test_first_save_stores_reviewed_items_and_leaves_the_run_reviewable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._run_dir(Path(tmp), f"targeted-{self.token}", item_ids=["item-1", "item-2"])
            saved = self._save(
                run_dir, progress=self._progress(["item-1", "item-2"]), expected_result_revision=None
            )
            self.assertEqual("saved", saved["status"])
            self.assertEqual(1, saved["revision"])
            self.assertEqual(2, saved["accepted_item_count"])
            self.assertFalse(saved["already_saved"])
            row = fetch_one(
                self.conn,
                "SELECT * FROM document_target_results WHERE target_run_id=%s",
                (run_dir.name,),
            )
            stored = json.loads(row["result_items_json"])
            self.assertEqual(
                ["stable-item-1", "stable-item-2"], [item["result_item_key"] for item in stored]
            )
            # Structured evidence anchors and pages are kept; raw model output is not.
            self.assertEqual([3], stored[0]["page_numbers"])
            self.assertTrue(stored[0]["source_refs"][0]["quote_hash"])
            self.assertNotIn("raw_model_output", row["result_items_json"])
            # The run itself stays `review_pending`, and saving registers no version.
            manifest = json.loads((run_dir / "source_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual("review_pending", manifest["targeted_status"])
            self.assertIsNone(
                fetch_one(
                    self.conn,
                    "SELECT version_id FROM distilled_document_versions WHERE run_id=%s",
                    (run_dir.name,),
                )
            )

    def test_identical_resave_is_idempotent_and_edited_resave_bumps_one_revision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._run_dir(Path(tmp), f"targeted-{self.token}", item_ids=["item-1"])
            first = self._save(run_dir, progress=self._progress(["item-1"]), expected_result_revision=None)
            again = self._save(run_dir, progress=self._progress(["item-1"]), expected_result_revision=1)
            self.assertTrue(again["already_saved"])
            self.assertEqual(1, again["revision"])

            edited = self._save(
                run_dir,
                progress=self._progress(["item-1"], revised={"item-1": "编辑后的陈述"}),
                expected_result_revision=1,
            )
            self.assertFalse(edited["already_saved"])
            self.assertEqual(2, edited["revision"])
            self.assertNotEqual(first["result_payload_hash"], edited["result_payload_hash"])
            rows = fetch_one(
                self.conn,
                "SELECT COUNT(*) AS n FROM document_target_results WHERE target_run_id=%s",
                (run_dir.name,),
            )
            # One mutable row, not a version list.
            self.assertEqual(1, int(rows["n"]))

    def test_revision_conflict_does_not_overwrite_someone_elses_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._run_dir(Path(tmp), f"targeted-{self.token}", item_ids=["item-1"])
            self._save(run_dir, progress=self._progress(["item-1"]), expected_result_revision=None)
            self._save(
                run_dir,
                progress=self._progress(["item-1"], revised={"item-1": "第二次保存"}),
                expected_result_revision=1,
            )
            with self.assertRaisesRegex(ValueError, "target_result_conflict"):
                self._save(
                    run_dir,
                    progress=self._progress(["item-1"], revised={"item-1": "过期页面的保存"}),
                    expected_result_revision=1,
                )
            row = fetch_one(
                self.conn,
                "SELECT revision,result_items_json FROM document_target_results WHERE target_run_id=%s",
                (run_dir.name,),
            )
            self.assertEqual(2, int(row["revision"]))
            self.assertIn("第二次保存", row["result_items_json"])

    def test_first_save_with_a_revision_guess_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._run_dir(Path(tmp), f"targeted-{self.token}", item_ids=["item-1"])
            with self.assertRaisesRegex(ValueError, "target_result_conflict"):
                self._save(run_dir, progress=self._progress(["item-1"]), expected_result_revision=1)

    def test_every_drift_snapshot_mismatch_fails_closed(self) -> None:
        cases = {
            "distilled_publish_scope_drift": {"scope_hash": "sha256:other-scope"},
            "distilled_publish_decision_drift": {"decisions_hash": "sha256:other-decisions"},
            "distilled_publish_parse_run_drift": {"parse_run_id": "parse-other"},
            "distilled_publish_coverage_state_drift": {"coverage_state_hash": "sha256:other-coverage"},
            "distilled_publish_table_asset_drift": {"table_asset_hash": "sha256:other-tables"},
        }
        for expected_error, override in cases.items():
            with self.subTest(error=expected_error), tempfile.TemporaryDirectory() as tmp:
                run_dir = self._run_dir(Path(tmp), f"targeted-{self.token}", item_ids=["item-1"])
                with self.assertRaisesRegex(ValueError, expected_error):
                    self._save(
                        run_dir,
                        progress=self._progress(["item-1"]),
                        expected_result_revision=None,
                        **override,
                    )
                self.assertIsNone(
                    fetch_one(
                        self.conn,
                        "SELECT target_result_id FROM document_target_results WHERE target_run_id=%s",
                        (run_dir.name,),
                    )
                )

    def test_no_retained_item_and_incomplete_review_cannot_be_saved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._run_dir(Path(tmp), f"targeted-{self.token}", item_ids=["item-1"])
            with self.assertRaisesRegex(ValueError, "target_result_no_retained_items"):
                self._save(
                    run_dir,
                    progress={
                        "complete": True,
                        "decisions": [{"item_id": "item-1", "action": "reject"}],
                    },
                    expected_result_revision=None,
                )
            with self.assertRaisesRegex(ValueError, "human_decisions_incomplete"):
                self._save(
                    run_dir,
                    progress={"complete": False, "decisions": []},
                    expected_result_revision=None,
                )

    def test_candidate_mapping_drift_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # A decision points at a candidate the aggregate artifact no longer has.
            run_dir = self._run_dir(Path(tmp), f"targeted-{self.token}", item_ids=["item-1"])
            with self.assertRaisesRegex(ValueError, "targeted_candidate_mapping_drift"):
                self._save(
                    run_dir,
                    progress=self._progress(["item-1", "item-missing"]),
                    expected_result_revision=None,
                )

    def test_source_anchor_drift_refuses_the_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._run_dir(Path(tmp), f"targeted-{self.token}", item_ids=["item-1"])
            with self.assertRaisesRegex(ValueError, "targeted_source_stale"):
                self._save(
                    run_dir,
                    progress=self._progress(["item-1"]),
                    expected_result_revision=None,
                    source={**self.source, "parse_run_id": "parse-newer", "document_ir_hash": "sha256:ir-new"},
                )

    def test_a_target_of_another_document_is_never_this_document_s_to_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._run_dir(Path(tmp), f"targeted-{self.token}", item_ids=["item-1"])
            manifest = json.loads((run_dir / "source_manifest.json").read_text(encoding="utf-8"))
            manifest["document_governance"] = {"document_id": "doc-somewhere-else"}
            (run_dir / "source_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "distilled_run_document_mismatch"):
                self._save(run_dir, progress=self._progress(["item-1"]), expected_result_revision=None)

    def test_a_run_that_is_not_review_pending_cannot_be_saved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._run_dir(Path(tmp), f"targeted-{self.token}", item_ids=["item-1"])
            manifest = json.loads((run_dir / "source_manifest.json").read_text(encoding="utf-8"))
            manifest["targeted_status"] = "running"
            (run_dir / "source_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "targeted_draft_conflict"):
                self._save(run_dir, progress=self._progress(["item-1"]), expected_result_revision=None)

    # ─── the one staleness rule ──────────────────────────────────────

    def _insert_result(self, *, run_id: str, parse_run_id: str, revision: int = 1, status: str = "saved") -> str:
        target_result_id = f"result-{run_id}"
        execute(
            self.conn,
            """INSERT INTO document_target_results(
                 target_result_id,document_id,target_run_id,objective_text,objective_hash,
                 source_run_id,parse_run_id,document_ir_hash,coverage_state_hash,table_asset_hash,
                 scope_hash,decisions_hash,accepted_item_count,result_items_json,result_payload_hash,
                 status,revision,saved_by,saved_at,created_at,updated_at)
               VALUES(%s,%s,%s,'目标','sha256:objective',%s,%s,%s,%s,%s,'sha256:scope','sha256:decisions',
                 1,'[]',%s,%s,%s,'tr-admin',%s,%s,%s)""",
            (
                target_result_id,
                self.document_id,
                run_id,
                self.source_run_id,
                parse_run_id,
                self.ir_hash,
                self.parse_row["coverage_state_hash"],
                self.parse_row["table_asset_hash"],
                f"sha256:payload-{run_id}",
                status,
                revision,
                self.now,
                self.now,
                self.now,
            ),
        )
        return target_result_id

    def test_only_the_source_anchor_stales_a_saved_result_and_db_closes_first(self) -> None:
        fresh_run = f"targeted-fresh-{self.token}"
        old_run = f"targeted-old-{self.token}"
        self._insert_result(run_id=fresh_run, parse_run_id=self.parse_run_id)
        self._insert_result(run_id=old_run, parse_run_id=f"tr-parse-old-{self.token}")
        with patch.object(results, "resolve_current_source_run", return_value=self.source):
            resolved = results.resolve_document_target_results(self.conn, self.document_id)
        by_run = {str(row["target_run_id"]): row for row in resolved["results"]}
        self.assertEqual("saved", by_run[fresh_run]["status"])
        self.assertEqual("stale", by_run[old_run]["status"])
        self.assertEqual("source_anchor_changed", by_run[old_run]["stale_reason"])
        self.assertEqual([old_run], resolved["staled_run_ids"])
        # The DB row is closed before any manifest write is attempted...
        persisted = fetch_one(
            self.conn,
            "SELECT status FROM document_target_results WHERE target_run_id=%s",
            (old_run,),
        )
        self.assertEqual("stale", persisted["status"])
        # ...and a manifest write that cannot happen at all does not resurrect it.
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            targeted, "WORKBENCH_ROOT", Path(tmp)
        ):
            self.assertEqual([old_run], results.sync_stale_target_run_manifests([old_run], document_id=self.document_id))
        with patch.object(results, "resolve_current_source_run", return_value=self.source):
            again = results.resolve_document_target_results(self.conn, self.document_id)
        self.assertEqual(
            "stale",
            {str(row["target_run_id"]): row for row in again["results"]}[old_run]["status"],
        )
        # Already closed, so no repeated manifest sync is requested.
        self.assertEqual([], again["staled_run_ids"])

    def test_an_unresolvable_source_never_rewrites_a_saved_result(self) -> None:
        run_id = f"targeted-{self.token}"
        self._insert_result(run_id=run_id, parse_run_id=self.parse_run_id)
        with patch.object(
            results, "resolve_current_source_run", side_effect=ValueError("source_run_not_ready")
        ):
            resolved = results.resolve_document_target_results(self.conn, self.document_id)
        self.assertIsNone(resolved["source"])
        self.assertEqual("saved", resolved["results"][0]["status"])
        self.assertEqual([], resolved["staled_run_ids"])

    def test_source_chat_context_is_unaffected_by_a_running_target(self) -> None:
        """原文问答 reads the current source, never a target's state."""
        from app.retrieval.pg_fts import get_retrieval_chunks_table

        execute(
            self.conn,
            f"""INSERT INTO {get_retrieval_chunks_table()}(chunk_id,doc_id,doc_title,chunk_text,chunk_tsv,
                  run_id,source_scope,paragraph_id,is_searchable,lifecycle_status,created_at,updated_at)
                VALUES(%s,%s,'Target result guideline','原文切片',to_tsvector('simple','原文切片'),%s,
                  'document_source',%s,TRUE,'active',NOW(),NOW())""",
            (
                f"tr-chunk-{self.token}",
                f"document:{self.file_id}",
                self.source_run_id,
                f"paragraph-{self.token}",
            ),
        )
        # A target is executing; the document still answers from its source.
        self._insert_result(run_id=f"targeted-{self.token}", parse_run_id=self.parse_run_id)
        context = resolve_chat_context(self.conn, self.document_id)
        self.assertEqual("document_source_qa", context["context_type"])
        self.assertEqual(self.source_run_id, context["source_run_id"])
        self.assertEqual(self.parse_run_id, context["parse_run_id"])


if __name__ == "__main__":
    unittest.main()
