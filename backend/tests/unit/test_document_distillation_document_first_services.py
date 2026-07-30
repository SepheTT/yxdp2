from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import ANY, MagicMock, patch

from app.services import document_distillation_followup_service as followup
from app.services import document_distillation_publish_service as publish
from app.services import document_distillation_workspace_service as workspace


class DocumentFirstWorkspaceServiceTests(unittest.TestCase):
    def test_legacy_parse_owner_is_projected_as_ready_source_not_old_distillation(self) -> None:
        projected = workspace._current_source_projection(  # noqa: SLF001
            {
                "run_id": "legacy-run",
                "run_kind": "legacy_full",
                "stage": "coverage_blocked",
                "next_action": "remediate_coverage",
                "candidate_count": 207,
            },
            {
                "source_run_id": "legacy-run",
                "source_file_id": "file-1",
                "source_chunk_count": 314,
            },
        )

        self.assertEqual("source_ingest", projected["run_kind"])
        self.assertEqual("source_ready", projected["stage"])
        self.assertEqual("ask_document", projected["next_action"])
        self.assertEqual(0, projected["candidate_count"])
        self.assertEqual(314, projected["completed_units"])

    def test_scan_isolates_corrupt_runs_and_ignores_symlink_escape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workbench"
            root.mkdir()
            (root / "good").mkdir()
            (root / "broken").mkdir()
            outside = Path(tmp) / "outside"
            outside.mkdir()
            (root / "escape").symlink_to(outside, target_is_directory=True)

            def read_run(path: Path):
                if path.name == "broken":
                    raise json.JSONDecodeError("bad", "{", 0)
                return {"run_id": path.name, "document_id": None, "updated_at": ""}

            with patch.object(workspace, "_read_run", side_effect=read_run):
                rows = workspace._scan_runs(root)  # noqa: SLF001 - scanner boundary
            by_id = {row["run_id"]: row for row in rows}
            self.assertEqual({"good", "broken"}, set(by_id))
            self.assertTrue(by_id["broken"]["needs_attention"])
            self.assertNotIn("escape", by_id)
            self.assertNotIn(str(outside), json.dumps(rows))

    def _list_workspace(
        self,
        *,
        runs: list[dict],
        documents: list[dict],
        results: dict[str, list[dict]] | None = None,
        merge_refs: dict | None = None,
        source: dict | None = None,
        source_error: Exception | None = None,
    ) -> dict:
        source_patch = (
            patch.object(workspace, "resolve_current_source_run", side_effect=source_error)
            if source_error is not None
            else patch.object(workspace, "resolve_current_source_run", return_value=source)
            if source is not None
            else patch.object(
                workspace,
                "resolve_current_source_run",
                side_effect=ValueError("source_run_not_ready"),
            )
        )
        with patch.object(workspace, "_scan_runs", return_value=runs), patch.object(
            workspace, "fetch_all", return_value=documents
        ), patch.object(workspace, "_document_case_counts", return_value={}), patch.object(
            workspace, "list_all_target_results", return_value=results or {}
        ), patch.object(
            workspace, "current_version_merge_refs", return_value=merge_refs
        ), source_patch:
            return workspace.list_workspace_documents(MagicMock(), Path("/unused"))

    def test_workspace_groups_documents_and_keeps_unregistered_runs_visible(self) -> None:
        runs = [
            {"run_id": "bound-run", "document_id": "doc-1", "candidate_count": 5, "decided_count": 2, "updated_at": "2026-01-02", "next_action": "review_content"},
            {"run_id": "legacy-run", "document_id": None, "candidate_count": 0, "decided_count": 0, "updated_at": "2026-01-01", "next_action": "legacy_coverage_unproven"},
        ]
        documents = [{"document_id": "doc-1", "title": "Guideline", "source_authority": "Authority", "current_version_id": None, "current_version_number": None, "current_run_id": None, "updated_at": "2026-01-01"}]
        result = self._list_workspace(runs=runs, documents=documents)
        row = result["documents"][0]
        self.assertEqual("legacy-run", result["unregistered_runs"][0]["run_id"])
        # A document row is a summary of *all* targets, so the single-run
        # `derivation_run` / `derivation_status` / `pending_review_count` fields
        # are gone rather than left as a misleading optional.
        for removed in ("derivation_status", "pending_review_count"):
            self.assertNotIn(removed, row)
        self.assertEqual(
            {
                "running_count": 0,
                "prepared_count": 0,
                "review_pending_count": 0,
                "saved_count": 0,
                "stale_count": 0,
                "failed_count": 0,
                "target_count": 0,
                "updated_since_current_count": 0,
                "latest_updated_at": None,
            },
            row["target_summary"],
        )
        self.assertIsNone(row["latest_target"])

    def test_workspace_counts_every_target_state_including_saved_results(self) -> None:
        source = {
            "source_run_id": "source-1",
            "parse_run_id": "parse-1",
            "document_ir_hash": "sha256:ir",
            "source_chunk_count": 9,
        }
        anchored = {
            "run_kind": "targeted_derivation",
            "document_id": "doc-1",
            "source_run_id": "source-1",
            "source_parse_run_id": "parse-1",
            "source_document_ir_hash": "sha256:ir",
            "candidate_count": 4,
            "decided_count": 4,
            "stage": "awaiting_human_review",
            "status": "awaiting_human_review",
        }
        runs = [
            {**anchored, "run_id": "target-saved", "targeted_status": "review_pending", "objective_text": "目标 A", "updated_at": "2026-07-29"},
            {**anchored, "run_id": "target-review", "targeted_status": "review_pending", "objective_text": "目标 B", "updated_at": "2026-07-30"},
            {**anchored, "run_id": "target-running", "targeted_status": "running", "stage": "distilling", "objective_text": "目标 C", "updated_at": "2026-07-28"},
            {**anchored, "run_id": "target-old-source", "targeted_status": "review_pending", "source_parse_run_id": "parse-0", "objective_text": "目标 D", "updated_at": "2026-07-27"},
        ]
        documents = [
            {
                "document_id": "doc-1",
                "title": "Guideline",
                "source_authority": "Authority",
                "current_version_id": "version-1",
                "current_version_number": 2,
                "current_run_id": "merge_abc",
                "updated_at": "2026-07-30",
            }
        ]
        results = {
            "doc-1": [
                {
                    "target_result_id": "result-a",
                    "target_run_id": "target-saved",
                    "document_id": "doc-1",
                    "objective_text": "目标 A",
                    "status": "saved",
                    "revision": 3,
                    "accepted_item_count": 4,
                    "result_payload_hash": "sha256:payload-a",
                    "source_run_id": "source-1",
                    "parse_run_id": "parse-1",
                    "document_ir_hash": "sha256:ir",
                    "saved_at": "2026-07-29",
                    "updated_at": "2026-07-29",
                }
            ]
        }
        merge_refs = {
            "version_id": "version-1",
            "input_refs": [{"target_result_id": "result-a", "revision": 2, "result_payload_hash": "sha256:old"}],
        }
        result = self._list_workspace(
            runs=runs, documents=documents, results=results, merge_refs=merge_refs, source=source
        )
        summary = result["documents"][0]["target_summary"]
        self.assertEqual(1, summary["saved_count"])
        self.assertEqual(1, summary["review_pending_count"])
        self.assertEqual(1, summary["running_count"])
        self.assertEqual(1, summary["stale_count"])
        self.assertEqual(4, summary["target_count"])
        # Saved at revision 3, merged at revision 2 → 有更新待合并.
        self.assertEqual(1, summary["updated_since_current_count"])
        self.assertEqual("target-review", result["documents"][0]["latest_target"]["run_id"])

    def test_workspace_exposes_queued_source_as_processing_not_index_failure(self) -> None:
        runs = [
            {
                "run_id": "source-run",
                "document_id": "doc-1",
                "run_kind": "source_ingest",
                "stage": "queued",
                "next_action": "refresh",
                "candidate_count": 0,
                "decided_count": 0,
                "updated_at": "2026-07-25",
            }
        ]
        documents = [
            {
                "document_id": "doc-1",
                "title": "Guideline",
                "source_authority": "Authority",
                "current_version_id": None,
                "current_version_number": None,
                "current_run_id": None,
                "updated_at": "2026-07-25",
            }
        ]
        result = self._list_workspace(runs=runs, documents=documents)

        row = result["documents"][0]
        self.assertEqual("processing", row["source_status"])
        self.assertEqual("source_index_failed", row["chat_status"])
        self.assertEqual("等待原文解析完成", row["current_task"])
        self.assertEqual("source-run", row["source_run"]["run_id"])

    def test_workspace_row_task_follows_the_source_not_one_target(self) -> None:
        """One target's state is not the document's state any more.

        The row's 现在要做 comes from the source (and open feedback); the targets are
        summarized as counts, so publishing or reviewing one of several targets can
        no longer relabel the whole document.
        """
        runs = [
            {
                "run_id": "target-run",
                "document_id": "doc-1",
                "run_kind": "targeted_derivation",
                "targeted_status": "review_pending",
                "stage": "completed",
                "next_action": "review_content",
                "candidate_count": 12,
                "decided_count": 0,
                "source_run_id": "source-run",
                "source_parse_run_id": "parse-1",
                "source_document_ir_hash": "sha256:ir",
                "updated_at": "2026-07-25",
            }
        ]
        documents = [
            {
                "document_id": "doc-1",
                "title": "Guideline",
                "source_authority": "Authority",
                "current_version_id": "version-1",
                "current_version_number": 1,
                "current_run_id": "merge_abc",
                "updated_at": "2026-07-25",
            }
        ]
        result = self._list_workspace(
            runs=runs,
            documents=documents,
            source={
                "source_run_id": "source-run",
                "parse_run_id": "parse-1",
                "document_ir_hash": "sha256:ir",
                "source_chunk_count": 4,
            },
        )

        row = result["documents"][0]
        self.assertEqual(1, row["target_summary"]["review_pending_count"])
        self.assertEqual(0, row["target_summary"]["saved_count"])
        self.assertEqual("ready", row["chat_status"])
        self.assertEqual("问这份文档", row["current_task"])


class DocumentFirstPublishServiceTests(unittest.TestCase):
    def _base_patches(self, *, existing_config_hash: str):
        manifest = {
            "artifact_mode": "scope_driven_v1",
            "source_id": "source-1",
            "document_governance": {"document_id": "doc-1"},
            "model_id": "model-1",
            "parse_strategy": "fast",
            "parse_run_id": "parse-1",
            "source_file_id": "file-1",
            "source_file_sha256": "sha256:file",
        }
        decisions_hash = "sha256:decisions"
        config_hash = publish._canonical_hash({  # noqa: SLF001 - deterministic contract
            "model_id": "model-1",
            "reviewer_model_id": None,
            "prompt_version": None,
            "review_prompt_version": None,
            "parse_strategy": "fast",
            "decisions_hash": decisions_hash,
        })
        fetches = [
            {"version_id": "version-1"},
            {"version_id": "version-1", "version_number": 1, "collection_id": "collection-1", "collection_content_hash": "hash-1", "lifecycle_status": "current", "distillation_config_hash": existing_config_hash, "parse_run_id": "parse-1", "coverage_hash": "sha256:published", "table_asset_hash": "sha256:tables"},
            {"content_hash": "hash-1"},
        ]
        return manifest, decisions_hash, config_hash, fetches

    def test_same_run_is_idempotent_only_when_decisions_are_unchanged(self) -> None:
        manifest, decisions_hash, config_hash, fetches = self._base_patches(existing_config_hash="")
        fetches[1]["distillation_config_hash"] = config_hash
        projection = {
            "projected_kb_doc_id": "distilled_kb_doc_version-1",
            "chunk_count": 2,
            "asset_count": 2,
            "already_applied": True,
            "_semantic_payload": [{"chunk_id": "chunk-1"}],
        }
        with patch.object(publish, "get_document", return_value={"document_id": "doc-1"}), patch.object(publish, "load_manifest", return_value=manifest), patch.object(publish, "_coverage_inputs", return_value=({"scope_hash": "scope-1"}, {"review_ready": True})), patch.object(publish, "human_decision_progress", return_value={"complete": True, "accepted_count": 1, "decisions": [{"item_id": "item-1", "action": "accept"}]}), patch.object(publish, "validate_scope_run", return_value={"go_qualified": True}), patch.object(publish, "reviewed_decisions_hash", return_value=decisions_hash), patch.object(publish, "_validate_db_coverage_gate", return_value=({"parse_run_id": "parse-1", "table_asset_hash": "sha256:tables"}, {"coverage_state_hash": "sha256:live"}, "sha256:published")), patch.object(publish, "fetch_one", side_effect=fetches), patch.object(publish, "project_current_version_to_skill_kb", return_value=projection) as project:
            result = publish.publish_reviewed_distillation_version(MagicMock(), document_id="doc-1", run_dir=Path("run-1"), actor_user_id="admin", expected_current_version_id="version-1")
        self.assertTrue(result["already_applied"])
        self.assertEqual(projection["_semantic_payload"], result["_semantic_payload"])
        project.assert_called_once_with(
            ANY,
            document_id="doc-1",
            version_id="version-1",
            apply=True,
            defer_semantic=True,
        )

    def test_same_run_with_changed_decisions_fails_closed(self) -> None:
        manifest, decisions_hash, _config_hash, fetches = self._base_patches(existing_config_hash="sha256:old-config")
        with patch.object(publish, "get_document", return_value={"document_id": "doc-1"}), patch.object(publish, "load_manifest", return_value=manifest), patch.object(publish, "_coverage_inputs", return_value=({"scope_hash": "scope-1"}, {"review_ready": True})), patch.object(publish, "human_decision_progress", return_value={"complete": True, "accepted_count": 1, "decisions": [{"item_id": "item-1", "action": "accept"}]}), patch.object(publish, "validate_scope_run", return_value={"go_qualified": True}), patch.object(publish, "reviewed_decisions_hash", return_value=decisions_hash), patch.object(publish, "_validate_db_coverage_gate", return_value=({"parse_run_id": "parse-1", "table_asset_hash": "sha256:tables"}, {"coverage_state_hash": "sha256:live"}, "sha256:published")), patch.object(publish, "fetch_one", side_effect=fetches):
            with self.assertRaisesRegex(ValueError, "distilled_publish_decision_drift"):
                publish.publish_reviewed_distillation_version(MagicMock(), document_id="doc-1", run_dir=Path("run-1"), actor_user_id="admin", expected_current_version_id="version-1")


class DocumentFirstFollowupServiceTests(unittest.TestCase):
    def test_related_candidates_exclude_zero_match_items(self) -> None:
        case = {"run_id": "run-1", "collection_id": "collection-1"}
        version = {"run_id": "run-1"}
        artifacts = {
            "knowledge_items": [
                {"item_id": "related", "claim_text": "related statement", "item_type": "recommendation", "source_refs": []},
                {"item_id": "unrelated", "claim_text": "unrelated statement", "item_type": "recommendation", "source_refs": []},
            ]
        }

        def units(value: str) -> set[str]:
            if value == "question":
                return {"topic"}
            if value.startswith("related statement"):
                return {"topic"}
            return {"other"}

        with patch.object(followup, "_case_document", return_value=(case, version)), patch.object(followup, "load_manifest", return_value={"source_id": "source-1"}), patch.object(followup, "load_multi_unit_artifacts", return_value=artifacts), patch.object(followup, "human_decision_progress", return_value={"decisions": []}), patch.object(followup, "fetch_all", return_value=[]), patch.object(followup, "_question_for_case", return_value="question"), patch.object(followup, "source_grounding_query_units", side_effect=units):
            result = followup.list_related_candidates(
                MagicMock(),
                document_id="doc-1",
                case_id="case-1",
                run_dir=Path("run-1"),
            )

        self.assertEqual(["related"], [item["candidate_item_id"] for item in result["items"]])

    def test_retest_pins_current_version_and_merges_case_context(self) -> None:
        case = {"case_id": "case-1", "context_json": json.dumps({"scope_hash": "scope-1", "source_manifest_id": "manifest-1"})}
        conn = MagicMock()
        with patch.object(followup, "_case_document", return_value=(case, {"version_id": "old"})), patch.object(followup, "current_version", return_value={"version_id": "current-1", "collection_content_hash": "content-1"}), patch.object(followup, "resolve_chat_context", return_value={"document_title": "Guideline", "version_id": "current-1"}), patch.object(followup, "create_session", return_value={"session_id": "session-1"}), patch.object(followup, "_question_for_case", return_value="Original question"), patch.object(followup, "execute") as execute:
            result = followup.create_retest_session(conn, document_id="doc-1", case_id="case-1", user_id="admin")
        self.assertEqual("Original question", result["question_text"])
        merged = json.loads(execute.call_args.args[2][0])
        self.assertEqual("scope-1", merged["scope_hash"])
        self.assertEqual("manifest-1", merged["source_manifest_id"])
        self.assertEqual("current-1", merged["retest_version_id"])


if __name__ == "__main__":
    unittest.main()
