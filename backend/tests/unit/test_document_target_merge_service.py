from __future__ import annotations

import json
import unittest
import uuid
from unittest.mock import patch

from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso
from app.services import document_target_merge_service as merge
from app.services import knowledge_item_service
from app.services.document_distillation_lifecycle_service import create_document
from app.services.document_distillation_workspace_service import (
    build_document_target_projection,
)
from app.services.knowledge_item_service import quote_hash


class DocumentTargetMergeServiceTest(unittest.TestCase):
    """合并发布: several saved target results → one document-level current version."""

    def setUp(self) -> None:
        self.conn_ctx = get_conn()
        self.conn = self.conn_ctx.__enter__()
        self.token = uuid.uuid4().hex[:12]
        self.now = utc_now_iso()
        self.file_id = f"tm-file-{self.token}"
        self.parse_run_id = f"tm-parse-{self.token}"
        self.source_run_id = f"tm-source-{self.token}"
        self.ir_hash = f"sha256:ir-{self.token}"
        self.document = create_document(
            self.conn,
            title="Merge guideline",
            owner_user_id="tm-admin",
            source_authority="tm-test",
            logical_source_key=self.token,
        )
        self.document_id = str(self.document["document_id"])
        execute(
            self.conn,
            """INSERT INTO files(file_id,original_name,stored_path,storage_backend,storage_key,storage_status,
                 file_sha256,file_size_bytes,uploaded_by,created_at,visibility_scope,owner_user_id,
                 source_channel,lifecycle_status)
               VALUES(%s,'tm.pdf',%s,'local',%s,'available',%s,100,'tm-admin',%s,'user','tm-admin',
                 'document_distillation','active')""",
            (self.file_id, f"/tmp/{self.file_id}.pdf", f"tests/{self.file_id}.pdf", f"sha256:{self.token}", self.now),
        )
        execute(
            self.conn,
            """INSERT INTO document_parse_runs(parse_run_id,distillation_run_id,document_id,source_file_id,
                 source_file_sha256,parse_strategy,parser_backend,parse_plan_hash,parse_status,document_ir_hash,
                 table_asset_hash,coverage_state_hash,artifact_paths_json,created_by,created_at,updated_at)
               VALUES(%s,%s,%s,%s,%s,'mineru_table_first','mineru','sha256:plan','success',%s,%s,%s,'{}',
                 'tm-admin',%s,%s)""",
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

    def tearDown(self) -> None:
        self.conn.rollback()
        self.conn_ctx.__exit__(None, None, None)

    # ─── fixtures ────────────────────────────────────────────────────

    def _item(
        self,
        key: str,
        *,
        claim: str,
        subject: dict | None = None,
        condition: dict | None = None,
        quote: str | None = None,
    ) -> dict:
        quote_text = quote or f"原文摘录 {key}"
        ref = {
            "doc_id": f"document:{self.file_id}",
            "doc_title": "Merge guideline",
            "source_chunk_id": f"block-{key}",
            "page_no": 3,
            "paragraph_id": f"paragraph-{key}",
            "section": "page:3",
            "quote_text": quote_text,
            "quote_hash": quote_hash(quote_text),
            "owner_type": "recommendation",
            "owner_id": f"record-{key}",
            "source_type": "document_distillation_v3c",
            "parse_run_id": self.parse_run_id,
        }
        return {
            "result_item_key": f"stable-{key}",
            "workbench_item_id": f"item-{key}",
            "source_record_id": f"record-{key}",
            "item_type": "recommendation",
            "claim_text": claim,
            "original_claim_text": claim,
            "was_edited": False,
            "reviewer_attested_source_support": False,
            "subject": subject or {},
            "normalized_payload": {},
            "condition_expression": condition or {},
            "required_facts": [],
            "proposed_outlets": ["source_rag_only"],
            "page_numbers": [3],
            "parse_run_id": self.parse_run_id,
            "source_refs": [ref],
            "source_refs_hash": knowledge_item_service.canonical_hash([ref]),
        }

    def _insert_result(
        self,
        suffix: str,
        items: list[dict],
        *,
        revision: int = 1,
        status: str = "saved",
        parse_run_id: str | None = None,
    ) -> str:
        target_result_id = f"tm-result-{suffix}-{self.token}"
        execute(
            self.conn,
            """INSERT INTO document_target_results(
                 target_result_id,document_id,target_run_id,objective_text,objective_hash,
                 source_run_id,parse_run_id,document_ir_hash,coverage_state_hash,table_asset_hash,
                 scope_hash,decisions_hash,accepted_item_count,result_items_json,result_payload_hash,
                 status,revision,saved_by,saved_at,created_at,updated_at)
               VALUES(%s,%s,%s,%s,'sha256:objective',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'tm-admin',%s,%s,%s)""",
            (
                target_result_id,
                self.document_id,
                f"targeted-{suffix}-{self.token}",
                f"目标 {suffix}",
                self.source_run_id,
                parse_run_id or self.parse_run_id,
                self.ir_hash,
                f"sha256:coverage-{self.token}",
                f"sha256:tables-{self.token}",
                f"sha256:scope-{suffix}",
                f"sha256:decisions-{suffix}",
                len(items),
                json.dumps(items, ensure_ascii=False, sort_keys=True),
                f"sha256:payload-{suffix}-{revision}",
                status,
                revision,
                self.now,
                self.now,
                self.now,
            ),
        )
        return target_result_id

    def _preview(self, ids: list[str], **kwargs) -> dict:
        with patch(
            "app.services.document_target_result_service.resolve_current_source_run",
            return_value=self.source,
        ):
            return merge.preview_target_merge(
                self.conn, document_id=self.document_id, target_result_ids=ids, **kwargs
            )

    def _publish(self, ids: list[str], **kwargs) -> dict:
        with patch(
            "app.services.document_target_result_service.resolve_current_source_run",
            return_value=self.source,
        ):
            return merge.publish_target_merge(
                self.conn,
                document_id=self.document_id,
                target_result_ids=ids,
                actor_user_id="tm-admin",
                **kwargs,
            )

    # ─── planning ────────────────────────────────────────────────────

    def test_identical_candidates_are_deduplicated_without_asking_anyone(self) -> None:
        shared = self._item("shared", claim="妊娠期应使用最低有效剂量。")
        left = self._insert_result("a", [shared, self._item("a1", claim="监测血药浓度。")])
        right = self._insert_result("b", [shared, self._item("b1", claim="记录发作频率。")])
        preview = self._preview([left, right])
        self.assertEqual(4, preview["candidate_count"])
        self.assertEqual(3, preview["merged_item_count"])
        self.assertEqual(1, preview["exact_duplicate_count"])
        self.assertEqual([], preview["conflict_groups"])
        self.assertTrue(preview["publishable"])

    def test_same_topic_different_content_must_be_chosen_explicitly(self) -> None:
        subject = {"drug_ids": ["vpa"], "population_ids": ["pregnancy"]}
        left = self._insert_result(
            "a", [self._item("a1", claim="妊娠期避免丙戊酸。", subject=subject)]
        )
        right = self._insert_result(
            "b", [self._item("b1", claim="妊娠期可在监测下使用丙戊酸。", subject=subject)]
        )
        preview = self._preview([left, right])
        self.assertEqual(1, len(preview["conflict_groups"]))
        group = preview["conflict_groups"][0]
        self.assertEqual(2, len(group["candidates"]))
        self.assertEqual(
            {"妊娠期避免丙戊酸。", "妊娠期可在监测下使用丙戊酸。"},
            {candidate["statement_text"] for candidate in group["candidates"]},
        )
        # Nothing is auto-selected, and nothing is publishable until a person picks.
        self.assertEqual([group["conflict_group_id"]], preview["unresolved_conflict_group_ids"])
        self.assertIn("conflict_selection_required", preview["must_confirm"])
        self.assertFalse(preview["publishable"])
        self.assertEqual(0, preview["merged_item_count"])

        chosen = group["candidates"][1]["candidate_id"]
        resolved = self._preview(
            [left, right],
            conflict_selections={group["conflict_group_id"]: [chosen]},
        )
        self.assertTrue(resolved["publishable"])
        self.assertEqual(1, resolved["merged_item_count"])
        self.assertNotEqual(preview["merge_hash"], resolved["merge_hash"])

    def test_subjectless_narrative_candidates_are_not_forced_into_a_conflict(self) -> None:
        left = self._insert_result("a", [self._item("a1", claim="第一条无主体陈述。")])
        right = self._insert_result("b", [self._item("b1", claim="第二条无主体陈述。")])
        preview = self._preview([left, right])
        self.assertEqual([], preview["conflict_groups"])
        self.assertEqual(2, preview["merged_item_count"])

    def test_a_stale_input_is_reported_and_blocks_publish(self) -> None:
        good = self._insert_result("a", [self._item("a1", claim="保留内容。")])
        stale = self._insert_result(
            "b", [self._item("b1", claim="旧原文内容。")], parse_run_id=f"tm-parse-old-{self.token}"
        )
        preview = self._preview([good, stale])
        self.assertEqual(
            [{"target_result_id": stale, "reason": "stale"}], preview["invalid_inputs"]
        )
        self.assertFalse(preview["publishable"])
        with self.assertRaisesRegex(ValueError, "target_merge_input_stale"):
            self._publish(
                [good, stale],
                expected_current_version_id=None,
                expected_merge_hash=preview["merge_hash"],
            )

    def test_a_result_from_another_document_is_never_a_merge_input(self) -> None:
        other = create_document(
            self.conn,
            title="Other guideline",
            owner_user_id="tm-admin",
            source_authority="tm-test",
            logical_source_key=f"other-{self.token}",
        )
        mine = self._insert_result("a", [self._item("a1", claim="保留内容。")])
        execute(
            self.conn,
            "UPDATE document_target_results SET document_id=%s WHERE target_result_id=%s",
            (str(other["document_id"]), mine),
        )
        preview = self._preview([mine])
        self.assertEqual(
            [{"target_result_id": mine, "reason": "not_found_for_document"}],
            preview["invalid_inputs"],
        )

    # ─── publish ─────────────────────────────────────────────────────

    def test_publish_materializes_its_own_collection_and_records_input_refs(self) -> None:
        left = self._insert_result("a", [self._item("a1", claim="妊娠期应使用最低有效剂量。")])
        right = self._insert_result("b", [self._item("b1", claim="监测血药浓度。")])
        preview = self._preview([left, right])
        with patch.object(
            knowledge_item_service, "import_workbench_run_to_knowledge_staging"
        ) as single_run_import:
            published = self._publish(
                [left, right],
                expected_current_version_id=None,
                expected_merge_hash=preview["merge_hash"],
            )
        # The merge builds its own collection; it never goes through the
        # single-run importer, which cannot express several inputs at all.
        single_run_import.assert_not_called()

        self.assertEqual(2, published["merged_item_count"])
        version = fetch_one(
            self.conn,
            "SELECT * FROM distilled_document_versions WHERE version_id=%s",
            (published["version_id"],),
        )
        self.assertEqual("current", version["lifecycle_status"])
        # Synthetic identity, satisfying the versions table's unique/non-null
        # bindings without reusing any target run or manifest.
        self.assertEqual(f"merge_{published['merge_operation_id']}", version["run_id"])
        self.assertEqual(f"merge_{published['merge_operation_id']}", version["source_manifest_id"])
        self.assertEqual(published["collection_id"], version["collection_id"])
        self.assertNotIn(version["run_id"], {f"targeted-a-{self.token}", f"targeted-b-{self.token}"})
        self.assertIsNone(version["parent_version_id"])
        self.assertEqual(preview["merge_hash"], version["merge_hash"])
        refs = json.loads(version["merge_target_result_refs_json"])
        self.assertEqual(
            [(left, 1), (right, 1)],
            sorted((ref["target_result_id"], ref["revision"]) for ref in refs),
        )
        self.assertTrue(all(ref["result_payload_hash"] for ref in refs))
        # The collection's source summary carries the shared source anchor.
        collection = fetch_one(
            self.conn,
            "SELECT source_summary_json FROM knowledge_item_collections WHERE collection_id=%s",
            (published["collection_id"],),
        )
        summary = json.loads(collection["source_summary_json"])
        self.assertEqual(self.parse_run_id, summary["source_parse_run_id"])
        self.assertEqual("target_merge", summary["run_kind"])
        self.assertEqual(f"sha256:{self.token}", version["source_file_sha256"])
        # Every merged item is approved support-only material bound to the merge.
        items = fetch_all(
            self.conn,
            """SELECT item_id,review_status,max_execution_class,source_manifest_id
               FROM knowledge_items WHERE collection_id=%s ORDER BY item_id""",
            (published["collection_id"],),
        )
        self.assertEqual(2, len(items))
        self.assertEqual({"approved"}, {row["review_status"] for row in items})
        self.assertEqual({"support_only"}, {row["max_execution_class"] for row in items})
        self.assertEqual({version["source_manifest_id"]}, {row["source_manifest_id"] for row in items})
        # The inputs remain saved and re-savable.
        self.assertEqual(
            {"saved"},
            {
                row["status"]
                for row in fetch_all(
                    self.conn,
                    "SELECT status FROM document_target_results WHERE document_id=%s",
                    (self.document_id,),
                )
            },
        )

    def test_publishing_one_target_leaves_the_other_saved_target_usable(self) -> None:
        left = self._insert_result("a", [self._item("a1", claim="妊娠期应使用最低有效剂量。")])
        right = self._insert_result("b", [self._item("b1", claim="监测血药浓度。")])
        preview = self._preview([left])
        published = self._publish(
            [left], expected_current_version_id=None, expected_merge_hash=preview["merge_hash"]
        )
        remaining = fetch_one(
            self.conn,
            "SELECT status,revision FROM document_target_results WHERE target_result_id=%s",
            (right,),
        )
        self.assertEqual("saved", remaining["status"])
        # And merging A then A+B is still possible from the new current version.
        next_preview = self._preview([left, right])
        self.assertEqual(published["version_id"], next_preview["expected_current_version_id"])
        self.assertTrue(next_preview["publishable"])

    def test_resaving_an_input_after_publish_needs_a_new_preview_and_shows_pending_update(self) -> None:
        left = self._insert_result("a", [self._item("a1", claim="妊娠期应使用最低有效剂量。")])
        preview = self._preview([left])
        published = self._publish(
            [left], expected_current_version_id=None, expected_merge_hash=preview["merge_hash"]
        )
        # The target is reviewed again and saved: revision 2, same current version.
        execute(
            self.conn,
            """UPDATE document_target_results
               SET revision=2,result_payload_hash=%s,updated_at=%s WHERE target_result_id=%s""",
            (f"sha256:payload-a-2", utc_now_iso(), left),
        )
        current = fetch_one(
            self.conn,
            "SELECT version_id FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current'",
            (self.document_id,),
        )
        self.assertEqual(published["version_id"], current["version_id"])

        # The stale preview cannot be reused.
        with self.assertRaisesRegex(ValueError, "target_merge_conflict"):
            self._publish(
                [left],
                expected_current_version_id=published["version_id"],
                expected_merge_hash=preview["merge_hash"],
            )
        # And the workbench reports it as 有更新待合并.
        refs = merge.current_version_merge_refs(self.conn, self.document_id)
        projection = build_document_target_projection(
            runs=[],
            results=fetch_all(
                self.conn,
                "SELECT * FROM document_target_results WHERE document_id=%s",
                (self.document_id,),
            ),
            source=self.source,
            merge_refs=refs,
        )
        self.assertEqual(1, projection["target_summary"]["updated_since_current_count"])
        self.assertEqual([left], projection["updated_since_current_target_result_ids"])

        # 资料库 reads the same fact for a whole page of documents, and must read it
        # through the *same* row parser — a second interpretation here is how one
        # surface would say 有更新待合并 while the other said 已保存.
        batched = merge.current_version_merge_refs_by_document(
            self.conn, [self.document_id, f"absent-{self.token}", self.document_id]
        )
        self.assertEqual({self.document_id, f"absent-{self.token}"}, set(batched))
        self.assertEqual(refs, batched[self.document_id])
        self.assertIsNone(
            batched[f"absent-{self.token}"],
            "a document with no current version reports None, not a missing key",
        )
        library_projection = build_document_target_projection(
            runs=[],
            results=fetch_all(
                self.conn,
                "SELECT * FROM document_target_results WHERE document_id=%s",
                (self.document_id,),
            ),
            source=self.source,
            merge_refs=batched[self.document_id],
        )
        self.assertEqual(
            1, library_projection["target_summary"]["updated_since_current_count"]
        )

    def test_batched_merge_refs_use_exactly_one_query(self) -> None:
        """Per-document `current_version_merge_refs` behind a 100-row table render
        is an N+1; the batch helper must stay a single `ANY(%s)` read."""
        statements: list[str] = []
        real_fetch_all = merge.fetch_all

        def _record(conn, sql, params=()):
            statements.append(" ".join(str(sql).split()))
            return real_fetch_all(conn, sql, params)

        with patch.object(merge, "fetch_all", side_effect=_record), \
             patch.object(merge, "fetch_one", side_effect=AssertionError("per-document read")):
            merge.current_version_merge_refs_by_document(
                self.conn, [self.document_id, f"absent-{self.token}"]
            )
        self.assertEqual(1, len(statements), statements)
        self.assertIn("ANY(%s)", statements[0])
        self.assertIn("lifecycle_status='current'", statements[0])

    def test_batched_merge_refs_short_circuit_on_an_empty_page(self) -> None:
        with patch.object(merge, "fetch_all", side_effect=AssertionError("queried nothing")):
            self.assertEqual({}, merge.current_version_merge_refs_by_document(self.conn, []))
            self.assertEqual({}, merge.current_version_merge_refs_by_document(self.conn, ["", "  "]))

    def test_current_version_cas_conflict_writes_nothing(self) -> None:
        left = self._insert_result("a", [self._item("a1", claim="妊娠期应使用最低有效剂量。")])
        preview = self._preview([left])
        collections_before = fetch_all(
            self.conn,
            "SELECT collection_id FROM knowledge_item_collections WHERE source_batch_id LIKE 'merge_%%' ORDER BY collection_id",
        )
        with self.assertRaisesRegex(ValueError, "current_version_conflict"):
            self._publish(
                [left],
                expected_current_version_id="version-someone-else-published",
                expected_merge_hash=preview["merge_hash"],
            )
        self.assertEqual(
            [],
            fetch_all(
                self.conn,
                "SELECT version_id FROM distilled_document_versions WHERE document_id=%s",
                (self.document_id,),
            ),
        )
        self.assertEqual(
            collections_before,
            fetch_all(
                self.conn,
                "SELECT collection_id FROM knowledge_item_collections WHERE source_batch_id LIKE 'merge_%%' ORDER BY collection_id",
            ),
        )

    def test_unresolved_conflict_cannot_be_published(self) -> None:
        subject = {"drug_ids": ["vpa"]}
        left = self._insert_result("a", [self._item("a1", claim="避免使用。", subject=subject)])
        right = self._insert_result("b", [self._item("b1", claim="监测下使用。", subject=subject)])
        preview = self._preview([left, right])
        with self.assertRaisesRegex(ValueError, "target_merge_conflict_unresolved"):
            self._publish(
                [left, right],
                expected_current_version_id=None,
                expected_merge_hash=preview["merge_hash"],
            )

    def test_coverage_regression_must_be_confirmed_explicitly(self) -> None:
        wide = self._insert_result(
            "a",
            [
                self._item("a1", claim="第一条。", subject={"drug_ids": ["vpa"]}),
                self._item("a2", claim="第二条。", subject={"drug_ids": ["cbz"]}),
            ],
        )
        first = self._preview([wide])
        published = self._publish(
            [wide], expected_current_version_id=None, expected_merge_hash=first["merge_hash"]
        )
        narrow = self._insert_result("b", [self._item("b1", claim="只剩一条。", subject={"drug_ids": ["vpa"]})])
        preview = self._preview([narrow])
        self.assertTrue(preview["coverage_comparison"]["regression"])
        self.assertIn("coverage_regression_confirmation_required", preview["must_confirm"])
        self.assertFalse(preview["publishable"])
        with self.assertRaisesRegex(ValueError, "target_merge_coverage_regression"):
            self._publish(
                [narrow],
                expected_current_version_id=published["version_id"],
                expected_merge_hash=preview["merge_hash"],
            )
        confirmed = self._preview([narrow], allow_coverage_regression=True)
        self.assertTrue(confirmed["publishable"])
        self.assertNotEqual(preview["merge_hash"], confirmed["merge_hash"])
        replaced = self._publish(
            [narrow],
            expected_current_version_id=published["version_id"],
            expected_merge_hash=confirmed["merge_hash"],
            allow_coverage_regression=True,
        )
        self.assertEqual(1, replaced["merged_item_count"])
        superseded = fetch_one(
            self.conn,
            "SELECT lifecycle_status FROM distilled_document_versions WHERE version_id=%s",
            (published["version_id"],),
        )
        self.assertEqual("superseded", superseded["lifecycle_status"])


if __name__ == "__main__":
    unittest.main()
