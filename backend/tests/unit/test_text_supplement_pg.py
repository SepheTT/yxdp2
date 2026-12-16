"""Real SQL draft/receipt/apply lifecycle, temporary tables on the isolated test DB.

Canonical queue delivery is substituted; no application library or model is used.
"""

from __future__ import annotations
import copy
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
import psycopg
from psycopg.rows import dict_row
from app.services import text_supplement_service as s
from app.services.text_supplement_contract import SupplementError, MANIFEST_KEY
from app.schemas.auth import CurrentUser
from backend.tests.unit.test_text_supplement import ir


class TextSupplementPostgresTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ["TEST_PG_DSN"], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        definitions = [
            "users(user_id text PRIMARY KEY,role text,username text,display_name text)",
            "text_supplement_drafts(draft_id text,revision integer,doc_id text,payload_json text,payload_hash text,import_key text,created_by text,created_at text,PRIMARY KEY(draft_id,revision))",
            "text_supplement_events(event_id text PRIMARY KEY,event_kind text,subject_id text,doc_id text,payload_json text,actor_user_id text,created_at text)",
            "text_supplement_page_images(render_id text PRIMARY KEY,doc_id text,file_sha256 text,page_no integer,metadata_json text,png_base64 text,created_at text)",
            "document_structure_repairs(repair_id text PRIMARY KEY,source_document_id text,source_file_id text,source_file_sha256 text,base_parse_run_id text,base_document_ir_hash text,raw_artifact_hash text,source_item_id text,source_blocks_json text,candidate_hash text,repair_kind text,repair_payload_json text,source_span_receipts_json text,repair_hash text,created_by text,created_at text)",
            "document_ingest_requests(request_id text PRIMARY KEY,structure_repair_id text,request_status text,created_at text,failure_code text,failure_stage text)",
        ]
        for definition in definitions:
            self.conn.execute("CREATE TEMP TABLE " + definition)
        self.conn.execute("INSERT INTO users VALUES('owner','admin','admin','所有者')")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        import fitz

        self.path = Path(self.temp.name) / "source.pdf"
        pdf = fitz.open()
        pdf.new_page()
        pdf.save(self.path)
        pdf.close()
        self.row = {
            "doc_id": "doc",
            "source_file_id": "file",
            "file_id": "file",
            "file_sha256": hashlib.sha256(self.path.read_bytes()).hexdigest(),
            "active_parse_run_id": "p1",
            "active_retrieval_projection_id": "v1",
            "owner_user_id": "owner",
            "lifecycle_status": "active",
        }
        self.user = CurrentUser("owner", "admin", "所有者", "jwt")
        self.loaded = {"document_ir": ir(), "raw_artifact_hash": "raw"}
        self.loaded["document_ir"]["source_file_sha256"] = self.row["file_sha256"]
        self.bundle_patch = patch.object(s, "current_bundle", side_effect=lambda *_: self.loaded)
        self.bundle_patch.start()
        self.addCleanup(self.bundle_patch.stop)
        self.path_patch = patch.object(s, "require_local_path", return_value=self.path)
        self.path_patch.start()
        self.addCleanup(self.path_patch.stop)
        self.doc_patch = patch.object(s, "document", side_effect=lambda *_args, **_kwargs: self.row)
        self.doc_patch.start()
        self.addCleanup(self.doc_patch.stop)

    def payload(self):
        units = s.units_for_page(self.loaded["document_ir"], 1)
        return {
            "base": s.base_identity(self.row, self.loaded),
            "page_no": 1,
            "operation_kind": "insert_missing_lines",
            "text": "【禁忌】原图短句",
            "anchor": {
                "relation": "after",
                "anchor_unit_id": "a",
                "anchor_hash": units[0]["block_hash"],
                "next_unit_id": "b",
                "next_unit_hash": units[1]["block_hash"],
                "sequence": 0,
            },
            "ranges": [],
            "comparison_regions": [{"bbox": [1, 1, 100, 100]}],
            "bbox_space": s.BBOX_SPACE,
            "small_scope_ack": False,
            "draft_source_note": "测试原件",
        }

    def confirm(self, draft):
        image = s.render_page(self.conn, self.row, 1)
        return s.confirm(
            self.conn,
            self.row,
            self.user,
            draft["draft_id"],
            {
                "expected_revision": draft["revision"],
                "payload_hash": draft["payload_hash"],
                "render_id": image["render_id"],
                "image_sha256": image["sha256"],
            },
        )

    def test_revision_confirmation_queue_idempotency_and_inherited_active_state(self):
        draft = s.save_draft(self.conn, self.row, self.user, self.payload())
        self.assertIsNone(s.receipt_for(self.conn, draft))
        receipt = self.confirm(draft)
        self.assertEqual(receipt["confirmer_type"], "human")
        self.assertEqual(s.list_document(self.conn, self.row, self.user)["summary"]["counts"]["confirmed"], 1)
        with self.assertRaises(SupplementError):
            s.confirm(
                self.conn,
                self.row,
                self.user,
                draft["draft_id"],
                {
                    "expected_revision": draft["revision"],
                    "payload_hash": draft["payload_hash"],
                    "render_id": receipt["render_id"],
                    "image_sha256": "forged",
                },
            )

        def enqueue(_conn, **kw):
            self.conn.execute(
                "INSERT INTO document_ingest_requests VALUES('request',%s,'queued','now',NULL,NULL)",
                (kw["structure_repair_id"],),
            )
            return {"request_id": "request"}

        with patch("app.services.document_ingest_contract.unified_ingest_mode", return_value="active"), patch(
            "app.services.kb_service.enqueue_canonical_ingest", side_effect=enqueue
        ):
            selected = [{"draft_id": draft["draft_id"], "revision": 1}]
            first = s.apply_confirmed(self.conn, self.row, self.user, selected, s.pair(self.row), "batch")
            replay = s.apply_confirmed(self.conn, self.row, self.user, selected, s.pair(self.row), "batch")
        self.assertEqual(first["repair_id"], replay["repair_id"])
        self.assertEqual(self.conn.execute("SELECT count(*) AS n FROM document_structure_repairs").fetchone()["n"], 1)
        self.assertEqual(s.list_document(self.conn, self.row, self.user)["summary"]["counts"]["applying"], 1)
        repair = self.conn.execute("SELECT * FROM document_structure_repairs").fetchone()
        bundle = s.loads_json(repair["repair_payload_json"], {})
        repaired = s.build_text_repair(self.conn, self.row, self.loaded["document_ir"], repair, bundle)
        s.audit(self.conn, "served", repair["repair_id"], "doc", {"operations": repaired[MANIFEST_KEY]}, "owner")
        self.conn.execute("UPDATE document_ingest_requests SET request_status='success'")
        self.loaded["document_ir"] = repaired
        # A later table repair uses a different exact pair but retains the same operations.
        self.row.update(active_parse_run_id="later-table", active_retrieval_projection_id="later-projection")
        self.assertEqual(s.list_document(self.conn, self.row, self.user)["summary"]["counts"]["active"], 1)
        with patch("app.services.document_ingest_contract.unified_ingest_mode", return_value="active"):
            active_replay = s.apply_confirmed(
                self.conn, self.row, self.user, selected, {"parse_run_id": "p1", "projection_id": "v1"}, "batch"
            )
        self.assertEqual(active_replay["ui_state"], "active")
        self.assertEqual(active_replay["counts"]["active"], 1)
        inverse = s.revert_draft(
            self.conn, self.row, self.user, draft["draft_id"], draft["draft_id"] + ":1", s.pair(self.row)
        )
        self.assertEqual(inverse["ui_state"], "pending")
        self.assertTrue(inverse["payload"]["inverse_preview"])
        self.assertEqual(self.confirm(inverse)["decision"], "confirm_revert")

    def test_replacing_pdf_after_submit_rejects_worker_before_ir_persistence(self):
        import fitz
        from app.services import canonical_ingest_service as canonical
        from app.services import document_ingest_contract as contract
        from app.services import document_mineru_ir_service as mineru
        from app.services import document_parse_orchestrator_service as orchestrator
        from app.services import document_structure_repair_service as structure_repair

        self.loaded["document_ir"].update(
            schema_version="document_ir/v3",
            page_semantics="physical_page",
            parser_backend="mineru",
            source_alignment_contract_version=mineru.PDF_BBOX_TEXT_ALIGNMENT_VERSION,
            source_fragment_repair_version=mineru.SOURCE_FRAGMENT_REPAIR_VERSION,
            page_order_contract_version=mineru.PDF_READING_ORDER_VERSION,
        )
        draft = s.save_draft(self.conn, self.row, self.user, self.payload())
        self.confirm(draft)
        selected = [{"draft_id": draft["draft_id"], "revision": draft["revision"]}]
        active_pair = s.pair(self.row)
        with (
            patch.object(contract, "unified_ingest_mode", return_value=contract.MODE_ACTIVE),
            patch("app.services.kb_service.enqueue_canonical_ingest", return_value={"request_id": "request"}),
        ):
            submitted = s.apply_confirmed(self.conn, self.row, self.user, selected, active_pair, "batch")
        self.assertEqual(submitted["ui_state"], "applying")

        with fitz.open() as replacement:
            replacement.new_page(width=700, height=900)
            self.path.write_bytes(replacement.tobytes())

        repair = self.conn.execute("SELECT * FROM document_structure_repairs").fetchone()
        strategy = "mineru_table_first"
        frozen_policy = {"effective_strategy": strategy, "policy_mode": "local_trusted"}
        base_identity = contract.parse_fact_identity_hash(
            source_file_sha256=self.row["file_sha256"],
            effective_parse_strategy=strategy,
            parse_policy_snapshot=frozen_policy,
        )
        base_run = {
            "parse_fact_identity_hash": base_identity,
            "parse_policy_snapshot_json": s.dumps_json(frozen_policy),
            "parse_strategy": strategy,
            "source_file_id": self.row["source_file_id"],
            "source_file_sha256": self.row["file_sha256"],
            "parser_backend": "mineru",
        }
        with (
            patch.object(canonical, "fetch_one", side_effect=[repair, base_run]),
            patch.object(canonical, "execute"),
            patch.object(canonical.requests, "record_incremental_request_identity"),
            patch.object(canonical.requests, "record_stage"),
            patch.object(structure_repair, "load_document_ir", return_value=self.loaded),
            patch.object(mineru, "_pdf_text_geometry", wraps=mineru._pdf_text_geometry) as read_geometry,
            patch.object(canonical.ir_repo, "persist_document_ir", return_value={"artifact_paths": {}}) as persist_ir,
            patch.object(orchestrator, "persist_document_ir_rows") as persist_rows,
        ):
            with self.assertRaisesRegex(canonical.CanonicalIngestError, "ir_persisted:supplement_source_file_changed"):
                canonical._resolve_parse_run(
                    self.conn,
                    claimed={
                        "request_id": submitted["request_id"],
                        "structure_repair_id": submitted["repair_id"],
                        "expected_old_active_parse_run_id": active_pair["parse_run_id"],
                    },
                    document=self.row,
                    operation=contract.OPERATION_STRUCTURE_REPAIR,
                    identity_hash=base_identity,
                    parse_fact_identity_hash=base_identity,
                    resolved_policy={"snapshot": frozen_policy.copy(), "effective_strategy": strategy},
                    source_path=self.path,
                    owner_token="owner",
                    lease_epoch=1,
                    write_token="token",
                    heartbeat=MagicMock(),
                )
            read_geometry.assert_not_called()
            persist_ir.assert_not_called()
            persist_rows.assert_not_called()

    def test_round5_save_normalizes_browser_precision_before_persisting(self):
        payload = self.payload()
        payload['comparison_regions'] = [{'bbox':[371.74047657271285,452.47,489.95,580.17]}]
        draft = s.save_draft(self.conn,self.row,self.user,payload)
        self.assertEqual(draft['payload']['comparison_regions'][0]['bbox'],[371.0,452.0,490.0,581.0])
        stored = s.get_draft(self.conn,self.row['doc_id'],draft['draft_id'])
        self.assertEqual(stored['payload'],draft['payload'])

    def test_edit_invalidates_confirmation_and_import_cannot_duplicate(self):
        p = self.payload()
        p["import_key"] = "batch-item-1"
        first = s.save_draft(self.conn, self.row, self.user, p)
        self.confirm(first)
        duplicate = s.save_draft(self.conn, self.row, self.user, p)
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(first["draft_id"], duplicate["draft_id"])
        edited = {**first["payload"], "text": "修改后必须重新确认"}
        changed = s.save_draft(self.conn, self.row, self.user, edited, draft_id=first["draft_id"], expected_revision=1)
        self.assertEqual(changed["revision"], 2)
        self.assertIsNone(s.receipt_for(self.conn, changed))
        self.assertEqual(len(s.events(self.conn, first["draft_id"], "confirm")), 1)
        self.assertEqual(s.list_document(self.conn, self.row, self.user)["summary"]["counts"]["pending"], 1)

    def test_proxy_authorization_cannot_follow_an_edited_revision(self):
        first = s.save_draft(self.conn, self.row, self.user, self.payload())
        auth = s.authorize_proxy(
            self.conn,
            self.user,
            [{"doc_id": "doc", "draft_id": first["draft_id"], "revision": 1, "payload_hash": first["payload_hash"]}],
        )
        s.save_draft(
            self.conn,
            self.row,
            self.user,
            {**first["payload"], "text": "新修订"},
            draft_id=first["draft_id"],
            expected_revision=1,
        )
        with self.assertRaisesRegex(SupplementError, "revision_changed"):
            s.create_review_package(self.conn, auth["authorization_id"], executed_by="ops:1")

    def test_proxy_confirmation_binds_server_images_authorizer_and_replays_once(self):
        first = s.save_draft(self.conn, self.row, self.user, self.payload())
        auth = s.authorize_proxy(
            self.conn,
            self.user,
            [{"doc_id": "doc", "draft_id": first["draft_id"], "revision": 1, "payload_hash": first["payload_hash"]}],
        )
        package = s.create_review_package(self.conn, auth["authorization_id"], executed_by="ops:1")
        item = package["items"][0]
        result = {
            "draft_id": first["draft_id"],
            "revision": 1,
            "payload_hash": first["payload_hash"],
            "page_image_sha256": item["page_image"]["sha256"],
            "page_no": 1,
            "comparison_regions": first["payload"]["comparison_regions"],
            "decision": "confirm",
        }
        confirmed = s.confirm_proxy(
            self.conn,
            auth["authorization_id"],
            package["review_run_id"],
            [result],
            report_sha256="a" * 64,
            executed_by="ops:1",
        )[0]
        self.assertEqual(confirmed["confirmer_type"], "claude_proxy")
        self.assertEqual(confirmed["proxy_name"], "Claude")
        self.assertEqual(confirmed["authorized_by_user_id"], "owner")
        self.assertEqual(confirmed["review_run_id"], package["review_run_id"])
        self.row.update(active_parse_run_id="later", active_retrieval_projection_id="later-v")
        replay = s.confirm_proxy(
            self.conn,
            auth["authorization_id"],
            package["review_run_id"],
            [result],
            report_sha256="a" * 64,
            executed_by="ops:1",
        )[0]
        self.assertEqual(replay, confirmed)
        self.assertEqual(len(s.events(self.conn, first["draft_id"], "confirm")), 1)
        with self.assertRaises(SupplementError):
            s.confirm_proxy(
                self.conn,
                auth["authorization_id"],
                package["review_run_id"],
                [{**result, "page_image_sha256": "forged"}],
                report_sha256="a" * 64,
                executed_by="ops:1",
            )

    def test_reordering_invalidates_every_confirmation_in_the_same_gap(self):
        first = s.save_draft(self.conn, self.row, self.user, self.payload())
        second_payload = self.payload()
        second_payload["anchor"]["sequence"] = 1
        second_payload["text"] = "第二处"
        second = s.save_draft(self.conn, self.row, self.user, second_payload)
        self.confirm(first)
        self.confirm(second)
        reordered = s.reorder(
            self.conn,
            self.row,
            self.user,
            [{"draft_id": second["draft_id"], "revision": 1}, {"draft_id": first["draft_id"], "revision": 1}],
        )
        self.assertEqual([i["revision"] for i in reordered["items"]], [2, 2])
        listing = s.list_document(self.conn, self.row, self.user)
        self.assertEqual(listing["summary"]["counts"]["pending"], 2)
        self.assertEqual(listing["summary"]["counts"]["confirmed"], 0)
        for d in listing["items"]:
            self.assertIsNone(s.receipt_for(self.conn, d))

    def test_draft_save_rejects_single_hard_limits_before_insert(self):
        for change in ({"text": "字" * 257}, {"comparison_regions": [{"bbox": [0, 0, 500, 500]}]}):
            with self.subTest(change=next(iter(change))), self.assertRaises(SupplementError) as caught:
                s.save_draft(self.conn, self.row, self.user, {**self.payload(), **change})
            self.assertEqual(caught.exception.code, "text_supplement_limit_exceeded")
        self.assertEqual(self.conn.execute("SELECT count(*) AS n FROM text_supplement_drafts").fetchone()["n"], 0)
        # Soft prompts and the eventual document count do not prevent saving.
        draft = s.save_draft(self.conn, self.row, self.user, {**self.payload(), "text": "字" * 81})
        self.assertEqual(draft["ui_state"], "pending")

    def test_draft_pagination_is_stable_after_editing_earlier_item(self):
        first = s.save_draft(self.conn, self.row, self.user, self.payload())
        other = self.payload()
        other["anchor"]["sequence"] = 1
        second = s.save_draft(self.conn, self.row, self.user, other)
        page = s.list_document(self.conn, self.row, self.user, limit=1)
        earlier = page["items"][0]
        s.save_draft(
            self.conn,
            self.row,
            self.user,
            {**earlier["payload"], "text": "修改不会移动排序"},
            draft_id=earlier["draft_id"],
            expected_revision=1,
        )
        remaining = s.list_document(self.conn, self.row, self.user, limit=1, cursor=page["next_cursor"])
        self.assertEqual(len(remaining["items"]), 1)
        self.assertNotEqual(remaining["items"][0]["draft_id"], earlier["draft_id"])
        self.assertIsNone(remaining["next_cursor"])
        self.assertEqual(
            s.list_document(self.conn, self.row, self.user, limit=1)["items"][0]["draft_id"], earlier["draft_id"]
        )

    def test_proxy_reject_cannot_replace_human_confirmation(self):
        draft = s.save_draft(self.conn, self.row, self.user, self.payload())
        auth = s.authorize_proxy(
            self.conn,
            self.user,
            [{"doc_id": "doc", "draft_id": draft["draft_id"], "revision": 1, "payload_hash": draft["payload_hash"]}],
        )
        package = s.create_review_package(self.conn, auth["authorization_id"], executed_by="ops:1")
        self.confirm(draft)
        item = package["items"][0]
        result = {
            "draft_id": draft["draft_id"],
            "revision": 1,
            "payload_hash": draft["payload_hash"],
            "page_image_sha256": item["page_image"]["sha256"],
            "page_no": 1,
            "comparison_regions": draft["payload"]["comparison_regions"],
            "decision": "reject",
        }
        with self.assertRaisesRegex(SupplementError, "human_confirmation_protected"):
            s.confirm_proxy(
                self.conn,
                auth["authorization_id"],
                package["review_run_id"],
                [result],
                report_sha256="a" * 64,
                executed_by="ops:1",
            )
        listing = s.list_document(self.conn, self.row, self.user)
        self.assertEqual(listing["items"][0]["ui_state"], "confirmed")
        self.assertEqual(s.events(self.conn, draft["draft_id"], "reject"), [])

    def test_drafter_names_are_available_on_list_and_history(self):
        draft = s.save_draft(self.conn, self.row, self.user, self.payload())
        self.assertEqual(draft["created_by_name"], "所有者")
        self.assertEqual(
            s.draft_detail(self.conn, self.row, self.user, draft["draft_id"])["revision_history"][0]["created_by_name"],
            "所有者",
        )
