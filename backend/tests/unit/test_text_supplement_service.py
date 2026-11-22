from __future__ import annotations
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from datetime import datetime, timedelta, timezone
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.schemas.auth import CurrentUser
from app.api.deps import get_current_user, get_db
from app.api.v1.text_supplements import router
from app.services import text_supplement_service as s
from app.services.document_source_public_view import source_view, publication_view, neutral_note
from app.services.text_supplement_contract import *
from backend.tests.unit.test_text_supplement import ir, operation, range_for

USER = CurrentUser("owner", "admin", "所有者", "jwt")
ROW = {
    "doc_id": "doc",
    "source_file_id": "file",
    "file_id": "file",
    "file_sha256": "sha",
    "active_parse_run_id": "p1",
    "active_retrieval_projection_id": "v1",
    "owner_user_id": "owner",
    "lifecycle_status": "active",
    "original_name": "示例.pdf",
}


class ServiceSafetyTests(unittest.TestCase):
    def test_authority_fields_rejected_by_public_route(self):
        app = FastAPI()
        app.include_router(router, prefix="/library")
        app.dependency_overrides[get_current_user] = lambda: USER
        app.dependency_overrides[get_db] = lambda: MagicMock()
        client = TestClient(app)
        body = {"expected_revision": 1, "payload_hash": "hash", "render_id": "image", "image_sha256": "hash"}
        for field in ("confirmer_type", "confirmation_receipt", "status", "authorized_by", "confirmed_at"):
            with self.subTest(field=field):
                self.assertEqual(
                    client.post(
                        "/library/documents/doc/text-supplements/d/confirm", json={**body, field: "forged"}
                    ).status_code,
                    422,
                )
        self.assertFalse(any("confirm_proxy" in route.path for route in router.routes))

    def test_only_real_owner_admin_can_write(self):
        row = {**ROW, "source_file_id": "file", "file_owner_user_id": "owner"}
        for identity in ({"user_id": "owner", "role": "member"}, {"user_id": "other", "role": "admin"}):
            with patch.object(s, "fetch_one", return_value=row), patch(
                "app.services.library_file_service.get_file_or_raise", return_value={}
            ), patch.object(s, "actor_snapshot", return_value=identity):
                with self.assertRaises(SupplementError) as e:
                    s.document(MagicMock(), "doc", USER, write=True)
                self.assertEqual(e.exception.status, 403)

    def test_rollback_preview_write_permission_uses_backing_file_scope_and_owner(self):
        app = FastAPI()
        app.include_router(router, prefix="/library")
        conn = MagicMock()
        app.dependency_overrides[get_db] = lambda: conn
        client = TestClient(app)
        body = {
            "target_pair": {"parse_run_id": "p0", "projection_id": "v0"},
            "expected_active_pair": {"parse_run_id": "p1", "projection_id": "v1"},
        }
        cases = (
            ("admin", "system", "system", "active", 200, None),
            ("admin", "user", "owner", "active", 200, None),
            ("admin", "user", "other", "active", 403, "supplement_permission_denied"),
            ("member", "system", "system", "active", 403, "supplement_permission_denied"),
            ("admin", "system", "system", "archived", 409, "supplement_file_not_active"),
        )
        for role, scope, file_owner, lifecycle, status, code in cases:
            user = CurrentUser("owner", role, "示例用户", "jwt")
            app.dependency_overrides[get_current_user] = lambda: user
            # The backing file is authoritative even if older document metadata differs.
            row = {
                **ROW,
                "visibility_scope": "user" if scope == "system" else "system",
                "owner_user_id": "system" if scope == "system" else "owner",
                "file_owner_user_id": file_owner,
                "lifecycle_status": lifecycle,
            }
            file = {"visibility_scope": scope, "owner_user_id": file_owner}
            with self.subTest(role=role, scope=scope, file_owner=file_owner, lifecycle=lifecycle), patch.object(
                s, "fetch_one", return_value=row
            ), patch("app.services.library_file_service.get_file_or_raise", return_value=file), patch.object(
                s, "actor_snapshot", return_value={"user_id": user.user_id, "role": role}
            ), patch.object(s, "rollback_preview", return_value={"can_rollback": True}) as preview:
                self.assertEqual(s.can_write(s.document(conn, "doc", user), user), status == 200)
                response = client.post("/library/documents/doc/body-versions/rollback-preview", json=body)
                self.assertEqual(response.status_code, status)
                if code:
                    self.assertEqual(response.json()["detail"]["code"], code)
                    preview.assert_not_called()
                else:
                    self.assertTrue(response.json()["data"]["can_rollback"])
                    preview.assert_called_once()

    def test_authorization_id_is_not_an_identity(self):
        with patch.object(s, "events", return_value=[]):
            with self.assertRaises(SupplementError) as e:
                s.proxy_authorization(None, "forged")
            self.assertEqual(e.exception.status, 403)

    def test_expired_and_revoked_authorizations_rejected(self):
        auth = {
            "expires_at": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
            "authorized_by_user_id": "owner",
        }
        for records in (
            [{"event_kind": "authorize_proxy", "payload": auth}],
            [{"event_kind": "authorize_proxy", "payload": auth}, {"event_kind": "revoke_proxy", "payload": {}}],
        ):
            with patch.object(s, "events", return_value=records), self.assertRaises(SupplementError):
                s.proxy_authorization(None, "id")

    def test_review_run_and_server_image_must_match(self):
        auth = {"items": []}
        item = {
            "draft_id": "d",
            "revision": 1,
            "payload_hash": "h",
            "page_image": {"sha256": "img"},
            "payload": {"page_no": 1, "comparison_regions": []},
        }
        run = {"authorization_id": "a", "executed_by": "ops:1", "items": [item]}
        with patch.object(s, "proxy_authorization", return_value=(auth, USER)), patch.object(
            s, "events", return_value=[{"payload": run}]
        ):
            for change in ({"page_image_sha256": "wrong"}, {"revision": 2}, {"page_no": 2}):
                result = {
                    **item,
                    "page_image_sha256": "img",
                    "page_no": 1,
                    "comparison_regions": [],
                    "decision": "confirm",
                    **change,
                }
                with self.assertRaisesRegex(SupplementError, "review_changed"):
                    s.confirm_proxy(None, "a", "run", [result], report_sha256="a" * 64, executed_by="ops:1")

    def test_proxy_old_review_cannot_reject_a_new_revision(self):
        item = {
            "doc_id": "doc",
            "draft_id": "d",
            "revision": 1,
            "payload_hash": "h",
            "page_image": {"sha256": "img"},
            "payload": {"page_no": 1, "comparison_regions": []},
        }
        run = {"authorization_id": "a", "executed_by": "ops:1", "items": [item]}
        result = {
            "draft_id": "d",
            "revision": 1,
            "payload_hash": "h",
            "page_image_sha256": "img",
            "page_no": 1,
            "comparison_regions": [],
            "decision": "reject",
        }
        changed = {"draft_id": "d", "revision": 2, "payload_hash": "new", "payload": {"operation_kind": "correct_text"}}
        with patch.object(s, "proxy_authorization", return_value=({}, USER)), patch.object(
            s, "events", return_value=[{"payload": run}]
        ), patch.object(s, "document", return_value=ROW), patch.object(
            s, "get_draft", return_value=changed
        ), patch.object(
            s, "audit"
        ) as audit:
            with self.assertRaisesRegex(SupplementError, "revision_changed"):
                s.confirm_proxy(None, "a", "run", [result], report_sha256="a" * 64, executed_by="ops:1")
            audit.assert_not_called()

    def test_proxy_revert_requires_explicit_revert_decision(self):
        item = {
            "doc_id": "doc",
            "draft_id": "d",
            "revision": 1,
            "payload_hash": "h",
            "page_image": {"sha256": "img"},
            "payload": {"page_no": 1, "comparison_regions": []},
        }
        run = {"authorization_id": "a", "executed_by": "ops:1", "items": [item]}
        result = {
            "draft_id": "d",
            "revision": 1,
            "payload_hash": "h",
            "page_image_sha256": "img",
            "page_no": 1,
            "comparison_regions": [],
            "decision": "confirm",
        }
        draft = {"draft_id": "d", "revision": 1, "payload_hash": "h", "payload": {"operation_kind": "revert"}}
        with patch.object(s, "proxy_authorization", return_value=({}, USER)), patch.object(
            s, "events", return_value=[{"payload": run}]
        ), patch.object(s, "document", return_value=ROW), patch.object(
            s, "get_draft", return_value=draft
        ), patch.object(
            s, "audit"
        ) as audit:
            with self.assertRaisesRegex(SupplementError, "decision_invalid"):
                s.confirm_proxy(None, "a", "run", [result], report_sha256="a" * 64, executed_by="ops:1")
            audit.assert_not_called()

    def test_reparse_ack_binds_manifest_pair_file_and_intent(self):
        base = ir()
        p = operation()
        p["operation_id"] = "d:1"
        base = apply_operations(base, [p])
        row = {**ROW, "file_owner_user_id": "owner", "file_visibility_scope": "user"}
        with patch.object(
            s, "fetch_one", side_effect=lambda *args: row if "kb_documents" in args[1] else {"draft_id": "d"}
        ), patch.object(s, "current_bundle", return_value={"document_ir": base}), patch.object(
            s, "actor_snapshot", return_value={"role": "admin", "user_id": "owner", "username": "admin"}
        ):
            info = s.reparse_preflight(None, ROW, "kb_reparse")
            with self.assertRaisesRegex(SupplementError, "confirmation_required"):
                s.guard_reparse(None, "doc", intent="kb_reparse", ack=None, expected_active_pair=s.pair(ROW))
            proof = s.guard_reparse(
                None,
                "doc",
                intent="kb_reparse",
                ack={"acknowledged": True, "ack_hash": info["ack_hash"]},
                expected_active_pair=s.pair(ROW),
                actor_user_id="owner",
            )
            self.assertEqual(proof["ack_hash"], info["ack_hash"])
            with self.assertRaises(SupplementError):
                s.guard_reparse(
                    None,
                    "doc",
                    intent="library_reprocess",
                    ack={"acknowledged": True, "ack_hash": info["ack_hash"]},
                    expected_active_pair=s.pair(ROW),
                )
            changed = {**ROW, "active_retrieval_projection_id": "v2"}
            with patch.object(
                s, "fetch_one", side_effect=lambda *args: changed if "kb_documents" in args[1] else {"draft_id": "d"}
            ), self.assertRaises(SupplementError):
                s.guard_reparse(
                    None,
                    "doc",
                    intent="kb_reparse",
                    ack={"acknowledged": True, "ack_hash": info["ack_hash"]},
                    expected_active_pair=s.pair(ROW),
                )

    def test_reparse_confirmation_uses_backing_file_scope_and_owner(self):
        entry = operation()
        entry["operation_id"] = "d:1"
        bundle = {"document_ir": apply_operations(ir(), [entry])}
        cases = (
            ("system", "system", "user", "system", True),
            ("user", "other", "system", "owner", False),
        )
        for file_scope, file_owner, doc_scope, doc_owner, allowed in cases:
            row = {
                **ROW,
                "visibility_scope": doc_scope,
                "owner_user_id": doc_owner,
                "file_visibility_scope": file_scope,
                "file_owner_user_id": file_owner,
            }
            with self.subTest(file_scope=file_scope), patch.object(
                s, "fetch_one", side_effect=[row, {"draft_id": "d"}]
            ), patch.object(s, "current_bundle", return_value=bundle), patch.object(
                s, "actor_snapshot", return_value={"role": "admin", "user_id": "owner", "username": "admin"}
            ):
                info = s.reparse_preflight(None, row, "kb_reparse")
                self.assertTrue(info["requires_confirmation"])
                args = {
                    "intent": "kb_reparse",
                    "ack": {"acknowledged": True, "ack_hash": info["ack_hash"]},
                    "expected_active_pair": s.pair(row),
                    "actor_user_id": "owner",
                }
                if allowed:
                    proof = s.guard_reparse(None, "doc", **args)
                    self.assertEqual(proof["actor_user_id"], "owner")
                    self.assertEqual(proof["ack_hash"], info["ack_hash"])
                    self.assertEqual(proof["expected_active_pair"], s.pair(row))
                else:
                    with self.assertRaises(SupplementError) as denied:
                        s.guard_reparse(None, "doc", **args)
                    self.assertEqual(denied.exception.status, 403)
                    self.assertEqual(denied.exception.code, "supplement_permission_denied")

    def test_activation_rechecks_saved_ack(self):
        req = {
            "operation_kind": "reparse",
            "request_id": "r",
            "source_document_id": "doc",
            "expected_old_active_parse_run_id": "p1",
        }
        with patch.object(
            s,
            "events",
            return_value=[
                {"payload": {"intent": "kb_reparse", "ack_hash": "old", "expected_active_pair": s.pair(ROW)}}
            ],
        ), patch.object(s, "guard_reparse", side_effect=SupplementError("changed", 409)) as guard:
            with self.assertRaisesRegex(SupplementError, "changed"):
                s.guard_activation(None, req, "p2")
            self.assertEqual(guard.call_args.kwargs["ack"]["ack_hash"], "old")

    def test_projection_rebuild_does_not_require_reparse_ack(self):
        with patch.object(s, "guard_reparse") as guard:
            s.guard_activation(None, {"operation_kind": "projection_repair"}, "p1")
            guard.assert_not_called()

    def test_public_and_model_sources_drop_nested_authority(self):
        source = {
            "unit_ref": "u",
            "text": "原文",
            "page_no": 1,
            "provenance": {"confirmer_type": "claude_proxy"},
            "draft_id": "d",
            "structural_ref": {
                "unit_kind": "block",
                "block_id": "b",
                "provenance": {"authorized_by": "x"},
                "source_boundary_receipt": {"report_sha256": "private"},
            },
            "evidence_recognition": {
                "schema_version": "document-evidence-recognition/v2",
                "origin": "program_recognized",
                "human_review": "unknown",
                "issue_codes": ["text_layer_unmappable"],
                "review_receipts": [],
            },
        }
        before = copy.deepcopy(source)
        visible = source_view(source)
        serialized = json.dumps(visible)
        for key in (
            "confirmer_type",
            "provenance",
            "draft_id",
            "authorized_by",
            "report_sha256",
            "confirmed_by",
            "source_proof",
        ):
            self.assertNotIn(key, serialized)
        self.assertEqual(visible["evidence_recognition"]["issue_codes"], ["text_layer_unmappable"])
        self.assertEqual(source, before)

    def test_host_segment_proof_detects_tamper(self):
        base = ir()
        base["source_file_sha256"] = "sha"
        p = operation()
        receipt = p["confirmation_receipt"]
        receipt["receipt_hash"] = canonical_hash(receipt)
        result = apply_operations(base, [p])
        block = next(b for b in result["blocks"] if b["text"] == "补录")
        validate_segmented_source(block, result)
        block["text"] = "冒充"
        with self.assertRaises(SupplementError):
            validate_segmented_source(block, result)

    def test_page_image_is_server_rendered_and_immutable(self):
        import fitz

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sample.pdf"
            pdf = fitz.open()
            pdf.new_page(width=200, height=100)
            pdf.save(path)
            pdf.close()
            row = {**ROW, "file_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            with patch.object(s, "require_local_path", return_value=path), patch.object(s, "execute") as execute:
                first = s.render_page(None, row, 1)
                second = s.render_page(None, row, 1)
                self.assertEqual(first, second)
                self.assertEqual(first["width_px"], 400)
                self.assertEqual(first["height_px"], 200)
                self.assertIn("ON CONFLICT(render_id) DO NOTHING", execute.call_args.args[1])

    def test_release_lists_all_inherited_supplements(self):
        base = apply_operations(ir(), [operation()])
        base["tables"] = [{"table_id": "table", "repair_id": "table-repair"}]
        rows = [{**ROW, "doc_id": "one"}, {**ROW, "doc_id": "two"}]
        with patch.object(s, "fetch_all", return_value=rows), patch.object(
            s, "load_document_ir", return_value={"document_ir": base}
        ):
            self.assertEqual([x["doc_id"] for x in s.release_blockers(None, ["one", "two"])], ["one", "two"])

    def test_reject_keeps_explicit_replace_file_message(self):
        d = {"draft_id": "d", "revision": 1, "payload": operation()}
        state = s.state_for(
            d,
            base_matches=True,
            active=[],
            history=[],
            request=None,
            rejected={"reason": "replace_file"},
            confirmed=None,
            writable=True,
        )
        self.assertEqual((state["ui_state"], state["message"]), ("rejected", "应换文件"))

    def test_publication_view_preserves_ordinary_body_risks(self):
        status = {
            "schema_version": "document-evidence-recognition/v2",
            "origin": "program_recognized",
            "human_review": "unknown",
            "issue_codes": ["text_layer_unmappable"],
            "review_receipts": [],
        }
        p = {"evidence_status_by_source_ref": {"u": status}, "excerpts": []}
        visible = publication_view(p)
        self.assertEqual(visible["evidence_status_by_source_ref"]["u"]["kind"], "body")
        self.assertEqual(visible["evidence_status_by_source_ref"]["u"]["issue_codes"], ["text_layer_unmappable"])
        self.assertNotIn("human_review", visible["evidence_status_by_source_ref"]["u"])

    def test_heading_inverse_restores_original_structure_and_sources(self):
        base = ir()
        base["source_file_sha256"] = "sha"
        p = operation(text="【禁忌】", kind="restore_heading")
        p["anchor"] = None
        p["ranges"] = [range_for(base, "a", 3, 5), range_for(base, "b", 0, 2)]
        p["comparison_regions"] = [
            {"bbox": [1, 1, 100, 100], "range_index": 0},
            {"bbox": [200, 1, 300, 100], "range_index": 1},
        ]
        p["confirmation_receipt"]["receipt_hash"] = canonical_hash(p["confirmation_receipt"])
        result = apply_operations(base, [p])
        original = result[MANIFEST_KEY][0]
        undo = {
            **p,
            "operation_id": "undo:1",
            "operation_kind": "revert",
            "text": "",
            "ranges": [],
            "reverts_operation_id": p["operation_id"],
            "inverse": original["inverse"],
        }
        restored = apply_operations(result, [undo])
        self.assertEqual([b["text"] for b in restored["blocks"]], [b["text"] for b in base["blocks"]])
        self.assertEqual(len(effective_operations(restored)), 0)
        self.assertEqual(len(effective_inverse_operations(restored)), 1)
        for block in restored["blocks"]:
            validate_segmented_source(block, restored)

    def test_single_heading_in_middle_splits_and_preserves_both_sides(self):
        base = ir()
        base["blocks"][0]["text"] = "前文【错标题】后文"
        p = operation(text="【标题】", kind="restore_heading")
        p["anchor"] = None
        p["ranges"] = [range_for(base, "a", 2, 7)]
        result = apply_operations(base, [p])
        self.assertEqual([b["text"] for b in result["blocks"]][:3], ["前文", "【标题】", "后文"])
        self.assertEqual([b["block_kind"] for b in result["blocks"]][:3], ["paragraph", "section_heading", "paragraph"])

    def test_old_publication_notice_still_validates_without_rewriting(self):
        from backend.tests.unit.test_document_evidence_recognition import setup
        from app.services import document_source_quote_publication_service as quote
        from app.services import document_evidence_status_service as status

        context, unit = setup(False)
        new = quote._publication(
            context=context, status="published", excerpts=[quote._validate_full_unit(context, unit)]
        )
        core = status.validate_extension(new)
        old = copy.deepcopy(new)
        old.update(
            schema_version="document-source-excerpt-publication/v8",
            template_version="document-source-excerpt-literal-markdown/v8",
        )
        old["body_markdown"] = core["body_markdown"] + status.recognition_note(
            old["evidence_status_by_source_ref"], old["excerpts"]
        )
        old["rendered_body_hash"] = status.text_hash(old["body_markdown"])
        old["publication_hash"] = status.object_hash({k: v for k, v in old.items() if k != "publication_hash"})
        before = copy.deepcopy(old)
        quote._validate_publication(old, context=context)
        self.assertEqual(old, before)

    def test_real_ir_annotation_projection_reads_supplement_without_parallel_index(self):
        from backend.tests.unit.test_canonical_ingest_v3 import _ir
        from app.services.document_distillation_ir_service import rebuild_document_ir_derived_fields
        from app.services.document_structure_annotation_service import build_document_structure_annotation
        from app.services.document_retrieval_projection_service import (
            build_document_retrieval_projection_v3,
            validate_document_retrieval_projection_v3,
        )

        base = _ir()
        base.update(
            source_file_sha256="sha",
            page_semantics="physical_page",
            source_alignment_contract_version="fixture",
            source_fragment_repair_version="fixture",
            page_order_contract_version="fixture",
        )
        for b in base["blocks"]:
            b["source_ref"] = {"source_type": "fixture"}
        units = units_for_page(base, 1)
        p = operation(text="【禁忌】", kind="restore_heading")
        p["anchor"] = {
            "relation": "after",
            "anchor_unit_id": "h1",
            "anchor_hash": units[0]["block_hash"],
            "next_unit_id": "b1",
            "next_unit_hash": units[1]["block_hash"],
            "sequence": 0,
        }
        p["confirmation_receipt"]["receipt_hash"] = canonical_hash(p["confirmation_receipt"])
        repaired = apply_operations(base, [p])
        repaired["parse_run_id"] = "prun-2"
        rebuild_document_ir_derived_fields(repaired)
        annotation = build_document_structure_annotation(
            repaired, source_document_id="doc-1", parse_run_id="prun-2", annotation_id="a2"
        )
        projection = build_document_retrieval_projection_v3(
            repaired,
            annotation,
            source_document_id="doc-1",
            parse_run_id="prun-2",
            projection_id="v2",
            embedding_identity={"model": "embed", "revision": "r", "dimension": 16},
        )
        validate_document_retrieval_projection_v3(projection, document_ir=repaired)
        self.assertTrue(
            any("【禁忌】" in c["evidence_text"] and c["chunk_kind"] == "heading" for c in projection["chunks"])
        )
        for chunk in projection["chunks"]:
            self.assertNotIn(
                "text_supplement",
                json.dumps(
                    source_view(
                        {
                            "unit_ref": chunk["chunk_id"],
                            "text": chunk["evidence_text"],
                            "structural_ref": chunk["source_ref"],
                        }
                    )
                ),
            )

    def test_rollback_preview_covers_table_figure_and_partial_text_changes(self):
        current = {
            "current": True,
            "parse_run_id": "p1",
            "projection_id": "v1",
            "ir_hash": "current",
            "blocked_reason": None,
            "repair_manifest": [
                {"change_id": "text", "text": "剩下半句"},
                {"change_id": "table-new", "change_kind": "table_repair"},
                {"change_id": "figure", "change_kind": "figure_repair"},
            ],
        }
        target = {
            "current": False,
            "parse_run_id": "old",
            "projection_id": "old-v",
            "ir_hash": "old",
            "can_rollback": True,
            "blocked_reason": None,
            "repair_manifest": [
                {"change_id": "text", "text": "完整原句"},
                {"change_id": "table-old", "change_kind": "table_repair"},
                {"change_id": "figure", "change_kind": "figure_repair"},
            ],
        }
        with patch.object(s, "body_versions", return_value={"versions": [current, target]}), patch.object(
            s,
            "fetch_one",
            side_effect=[{"structure_annotation_id": "a", "write_token": "token"}, {"annotation_id": "a"}],
        ), patch(
            "app.services.document_structure_annotation_repository_service.load_structure_annotation", return_value={}
        ), patch(
            "app.services.document_retrieval_projection_repository_service.load_retrieval_projection", return_value={}
        ), patch(
            "app.services.canonical_ingest_service._verify_three_way_v3"
        ):
            preview = s.rollback_preview(
                None, ROW, USER, {"parse_run_id": "old", "projection_id": "old-v"}, s.pair(ROW)
            )
        self.assertEqual({x["change_id"] for x in preview["removed_changes"]}, {"text", "table-new"})
        self.assertEqual({x["change_id"] for x in preview["restored_changes"]}, {"text", "table-old"})
        self.assertEqual(preview["retained_count"], 1)
        self.assertTrue(preview["preview_hash"])

    def test_generic_numbered_heading_repair_scopes_following_body_until_next_heading(self):
        from backend.tests.unit.test_canonical_ingest_v3 import _ir
        from app.services.document_distillation_ir_service import rebuild_document_ir_derived_fields
        from app.services.document_structure_annotation_service import build_document_structure_annotation
        from app.services.document_retrieval_projection_service import (
            build_document_retrieval_projection_v3,
            validate_document_retrieval_projection_v3,
        )

        base = _ir()
        base.update(
            source_file_sha256="sha",
            page_semantics="physical_page",
            source_alignment_contract_version="fixture",
            source_fragment_repair_version="fixture",
            page_order_contract_version="fixture",
        )
        base["blocks"][0].update(text="2 适用要求")
        base["blocks"][1].update(text="适用背景。2.1 适用范")
        for block_id, order, kind, text in [
            ("b2", 3, "paragraph", "围适用于机构甲。"),
            ("h2", 4, "section_heading", "2.2 例外"),
            ("b3", 5, "paragraph", "机构乙不适用。"),
        ]:
            base["blocks"].append(
                {
                    "block_id": block_id,
                    "page_no": 1,
                    "page_order_index": order,
                    "order_index": order,
                    "block_kind": kind,
                    "role_hint": "heading" if kind == "section_heading" else "body",
                    "text": text,
                }
            )
        for b in base["blocks"]:
            b["source_ref"] = {"source_type": "fixture"}
        p = operation(text="2.1 适用范围", kind="restore_heading")
        p["anchor"] = None
        p["ranges"] = [range_for(base, "b1", 5, len(base["blocks"][1]["text"])), range_for(base, "b2", 0, 1)]
        p["comparison_regions"] = [
            {"bbox": [1, 1, 100, 100], "range_index": 0},
            {"bbox": [101, 1, 200, 100], "range_index": 1},
        ]
        p["confirmation_receipt"]["receipt_hash"] = canonical_hash(p["confirmation_receipt"])
        repaired = apply_operations(base, [p])
        repaired["parse_run_id"] = "prun-2"
        rebuild_document_ir_derived_fields(repaired)
        annotation = build_document_structure_annotation(
            repaired, source_document_id="doc-1", parse_run_id="prun-2", annotation_id="a2"
        )
        by_id = {a["unit_id"]: a for a in annotation["unit_annotations"]}
        self.assertIn("2.1 适用范围", by_id["b2"]["section_path_json"])
        self.assertNotIn("2.1 适用范围", by_id["b3"]["section_path_json"])
        self.assertIn("2.2 例外", by_id["b3"]["section_path_json"])
        projection = build_document_retrieval_projection_v3(
            repaired,
            annotation,
            source_document_id="doc-1",
            parse_run_id="prun-2",
            projection_id="v2",
            embedding_identity={"model": "embed", "revision": "r", "dimension": 16},
        )
        validate_document_retrieval_projection_v3(projection, document_ir=repaired)
        self.assertTrue(
            any("2.1 适用范围" in c["evidence_text"] and c["chunk_kind"] == "heading" for c in projection["chunks"])
        )

    def test_rollback_requires_reason_and_fresh_preview(self):
        body = {"target_pair": {}, "expected_active_pair": {}, "preview_hash": "old", "reason": ""}
        with patch("app.services.canonical_ingest_service.rollback_active_projection_pair") as execute:
            with self.assertRaisesRegex(SupplementError, "reason_required"):
                s.rollback(None, ROW, USER, body)
            with patch.object(s, "rollback_preview", return_value={"preview_hash": "new"}), self.assertRaisesRegex(
                SupplementError, "preview_changed"
            ):
                s.rollback(None, ROW, USER, {**body, "reason": "原因"})
            execute.assert_not_called()

    def test_version_details_include_cumulative_table_and_figure_repairs(self):
        version = {
            "parse_run_id": "p1",
            "projection_id": "v1",
            "status": "active",
            "created_at": "2026-11-04",
            "parse_created_at": "2026-11-04",
            "activated_at": "2026-11-04",
            "repair_kind": "figure_graph",
            "structure_repair_id": "figure-fix",
            "parse_actor": None,
        }
        base = ir()
        base["tables"] = [
            {
                "table_id": "table",
                "page_no": 1,
                "repair_id": "table-fix",
                "repair_hash": "th",
                "caption": [],
                "row_count": 2,
                "column_count": 3,
            }
        ]
        base["figures"] = [
            {
                "figure_id": "figure",
                "page_no": 2,
                "repair_id": "figure-fix",
                "repair_hash": "fh",
                "caption": ["适用流程"],
            }
        ]
        record = {"repair_id": "figure-fix", "created_by": "owner", "created_at": "2026-11-04"}
        with patch.object(s, "fetch_all", side_effect=[[version], [record]]), patch.object(
            s, "load_document_ir", return_value={"document_ir": base}
        ), patch.object(s, "events", return_value=[]), patch.object(s, "fetch_one", return_value={"display_name":"王药师","username":"owner"}):
            result = s.body_versions(None, ROW, USER)["versions"][0]
        self.assertEqual(result["actor"], "系统/历史记录未提供")
        self.assertEqual(result["delta_repairs"][0]["change_id"], "figure-fix")
        repairs = {m["change_id"]: m for m in result["repair_manifest"]}
        self.assertEqual(repairs["table-fix"]["text"], "2 行 × 3 列")
        self.assertEqual(repairs["table-fix"]["confirmation_type"], "unknown")
        self.assertEqual(repairs["figure-fix"]["text"], "适用流程")
        self.assertEqual(repairs["figure-fix"]["confirmed_by"], "王药师")

    def test_release_blocks_cached_packages_and_distilled_source_dependencies(self):
        from app.services import content_release_service as release

        blockers = [{"doc_id": "source", "file_id": "file", "title": "说明书", "effective_count": 1}]
        with patch.object(release, "fetch_all", return_value=[{"source_document_id": "source"}]), patch.object(
            s, "release_blockers", return_value=blockers
        ) as gate:
            with self.assertRaises(release.TextSupplementReleaseError) as error:
                release._block_cached_supplemented_release(
                    None, {"result_json": {"sealed_collection": [{"source_identity": {"document_id": "distilled"}}]}}
                )
            self.assertEqual(gate.call_args.args[1], ["source"])
            self.assertEqual(error.exception.as_dict()["blocking_documents"], blockers)
            self.assertEqual(error.exception.as_dict()["next_action"], "manual_import_and_reconfirm")

    def test_file_metadata_requires_explicit_library_summary_request(self):
        from app.api.v1 import library as api
        from app.api.deps import get_user_id, get_is_admin

        app = FastAPI()
        app.include_router(api.router, prefix="/api/v1")
        app.dependency_overrides[get_current_user] = lambda: USER
        app.dependency_overrides[get_db] = lambda: MagicMock()
        app.dependency_overrides[get_user_id] = lambda: "owner"
        app.dependency_overrides[get_is_admin] = lambda: True
        summary = {"counts": empty_counts(), "effective_count": 0, "can_write": True, "actionable_pending_count": 0}
        with patch.object(api, "get_file_or_raise", return_value=ROW), patch.object(
            api, "refresh_storage_status_for_rows", side_effect=lambda _c, rows: rows
        ), patch.object(api, "_attach_latest_ingest_request_fields"), patch.object(
            api, "_serialize_library_file_row", return_value={"file_id": "file"}
        ), patch.object(
            api, "_attach_document_knowledge_summary"
        ), patch.object(
            api, "_attach_document_source_qa_summary"
        ), patch.object(
            api, "resolve_document_knowledge_availability", return_value={}
        ), patch(
            "app.services.document_ir_repository_service.load_document_ir", return_value={"document_ir": {}}
        ), patch.object(
            s, "document", return_value=ROW
        ), patch.object(
            s, "list_document", return_value={"summary": summary}
        ) as listing:
            client = TestClient(app)
            plain = client.get("/api/v1/library/files/file").json()["data"]
            self.assertNotIn("text_supplement_summary", plain)
            listing.assert_not_called()
            private = client.get("/api/v1/library/files/file?include_text_supplement_summary=true").json()["data"]
            self.assertEqual(private["text_supplement_summary"], summary)


class RoundTwoServiceTests(unittest.TestCase):
    def test_non_owner_admin_preflight_uses_read_permission_without_supplements(self):
        app = FastAPI()
        app.include_router(router, prefix="/library")
        app.dependency_overrides[get_current_user] = lambda: CurrentUser("other", "admin", "其他管理员", "jwt")
        app.dependency_overrides[get_db] = lambda: MagicMock()
        with patch.object(s, "document", return_value=ROW) as document, patch.object(
            s, "current_bundle", return_value={"document_ir": ir()}
        ):
            response = TestClient(app).post("/library/documents/doc/reparse-preflight", json={"intent": "kb_reparse"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["data"]["requires_confirmation"])
        self.assertFalse(document.call_args.kwargs["write"])
        with patch.object(s, "fetch_one", side_effect=[ROW, None]), patch.object(s, "actor_snapshot") as actor:
            self.assertIsNone(
                s.guard_reparse(
                    None, "doc", intent="kb_reparse", ack=None, expected_active_pair=None, actor_user_id="other"
                )
            )
            actor.assert_not_called()

    def test_compact_payload_retains_figure_window_capability(self):
        from app.services.source_qa_model_view import compact_payload

        figure = {"complete_node": False, "window": {"start": 0, "end": 10}, "window_count": 2, "text_only": True}
        result = compact_payload(
            {"sources": [{"source_type": "figure_text", "text": "图字", "figure_text": figure}], "reading_scope": {}}
        )
        self.assertEqual(result["sources"][0]["figure_text"], figure)

    def test_mixed_source_notice_matches_public_recognition_and_neutral_note(self):
        from app.services.source_qa_contract import source_recognition_notice
        from app.services.document_source_public_view import recognition_view

        status = {
            "schema_version": "document-evidence-recognition/v2",
            "origin": "program_recognized",
            "human_review": "unknown",
            "issue_codes": ["source_pdf_text_layer_differs"],
            "review_receipts": [],
        }
        self.assertIn("source_pdf_text_layer_differs", recognition_view(status)["issue_codes"])
        self.assertIn(
            "PDF 文字层核对未确认一致", source_recognition_notice({"S1": {"evidence_recognition": status}}, ["S1"])
        )
        self.assertIn("PDF 文字层核对未确认一致", neutral_note({"S1": status}))

    def test_tool_figure_notice_is_the_same_neutral_boundary(self):
        from app.services.tool_runtime.kb_delivery import figure_text_notice
        from app.services.document_source_public_view import FIGURE_NOTICE

        self.assertEqual(figure_text_notice({"source_type": "figure_text"}), {"notice": FIGURE_NOTICE})
        self.assertIn("不包含图中连线或路径", FIGURE_NOTICE)

    def test_trace_for_untouched_document_does_not_read_ir(self):
        with patch.object(s, "fetch_one", side_effect=[{"projection_id": "v1"}, None]), patch.object(
            s, "load_document_ir"
        ) as load:
            self.assertEqual(s.trace(None, ROW, 0, "p1", "v1")["items"], [])
            load.assert_not_called()

    def test_unreadable_ir_is_isolated_for_document_and_library(self):
        from app.services.document_ir_repository_service import DocumentIrRepositoryError

        for error in (
            SupplementError("supplement_body_unavailable", 409),
            DocumentIrRepositoryError("missing"),
            FileNotFoundError(),
        ):
            with self.subTest(error=type(error).__name__), patch.object(s, "current_bundle", side_effect=error):
                self.assertTrue(s.list_document(None, ROW, USER)["summary"]["unavailable"])
        good = {
            "items": [{"draft_id": "d", "ui_state": "pending"}],
            "summary": {"counts": {**empty_counts(), "pending": 1}, "actionable_pending_count": 1},
            "next_cursor": None,
        }
        with patch.object(
            s,
            "fetch_all",
            return_value=[
                {"doc_id": "bad", "source_file_id": "f1", "original_name": "不可用"},
                {"doc_id": "good", "source_file_id": "f2", "original_name": "正常"},
            ],
        ), patch.object(s, "document", return_value=ROW), patch.object(
            s, "list_document", side_effect=[s.unavailable_listing(ROW), good]
        ):
            result = s.all_library(None, USER, ui_states=["pending"], only_mine=True, q="", cursor=None, limit=20)
            self.assertEqual(len(result["groups"]), 2)
            self.assertTrue(result["groups"][0]["unavailable"])
            self.assertEqual(result["counts_by_state"]["pending"], 1)

    def test_retry_disabled_mode_returns_conflict_without_enqueue(self):
        with patch("app.services.document_ingest_contract.unified_ingest_mode", return_value="paused"), patch(
            "app.services.kb_service.enqueue_canonical_ingest"
        ) as enqueue:
            with self.assertRaises(SupplementError) as caught:
                s.retry(None, ROW, USER, "d")
            self.assertEqual(caught.exception.status, 409)
            enqueue.assert_not_called()
        state = s.state_for(
            {"draft_id": "d", "revision": 1, "payload": operation()},
            base_matches=True,
            active=[],
            history=[],
            request={"request_status": "failed", "failure_code": "queue_unavailable"},
            rejected=None,
            confirmed={},
            writable=True,
            apply_enabled=False,
        )
        self.assertFalse(state["can_retry"])

    def test_ensure_migration_and_reparse_guard_before_request_or_pointer_writes(self):
        from app.services import document_ingest_request_service as request

        for operation_kind in ("ensure", "migration", "reparse"):
            with self.subTest(operation_kind=operation_kind), patch.object(
                request, "fetch_one", return_value=ROW
            ), patch.object(request, "execute") as write, patch.object(
                s, "guard_reparse", side_effect=SupplementError("text_supplement_reparse_confirmation_required", 409)
            ):
                with self.assertRaises(SupplementError):
                    request.create_ingest_request(MagicMock(), doc_id="doc", operation_kind=operation_kind)
                write.assert_not_called()

    def test_reparse_guard_race_restores_committed_status(self):
        from app.services import kb_service as kb

        conn = MagicMock()
        with patch.object(
            kb,
            "fetch_one",
            side_effect=[{**ROW, "doc_title": "资料"}, {"parse_status": "success", "last_parse_error_text": "prior"}],
        ), patch.object(kb, "execute") as execute, patch.object(
            kb, "_check_doc_ingest_lock", return_value=False
        ), patch.object(
            s, "guard_reparse"
        ), patch.object(
            kb, "enqueue_canonical_ingest", side_effect=SupplementError("changed", 409)
        ):
            with self.assertRaises(SupplementError):
                kb.reparse_kb_document(conn, "doc", current_user_id="owner")
            self.assertEqual(execute.call_args.args[2], ("success", "prior", "doc"))
            conn.rollback.assert_called_once()

    def test_automatic_recovery_skips_supplemented_document_before_status_changes(self):
        from app.services import kb_service as kb

        with patch.object(
            s, "guard_reparse", side_effect=SupplementError("text_supplement_reparse_confirmation_required", 409)
        ):
            self.assertTrue(kb._supplement_blocks_automatic_parse(None, "doc"))
        conn = MagicMock()
        with patch.object(kb, "fetch_all", return_value=[{"doc_id": "doc"}]), patch.object(
            kb, "_supplement_blocks_automatic_parse", return_value=True
        ), patch.object(kb, "execute") as execute, patch.object(kb, "enqueue_canonical_ingest") as enqueue:
            result = kb.resume_deferred_ingest(conn)
            self.assertEqual(result["resumed"], 0)
            execute.assert_not_called()
            enqueue.assert_not_called()

    def test_ops_batch_reports_skipped_supplement_and_continues(self):
        from backend.tests.unit.test_ops_refresh_stale_documents import ops

        conn = MagicMock()
        with patch(
            "app.services.document_ingest_request_service.create_ingest_request",
            side_effect=[SupplementError("text_supplement_reparse_confirmation_required", 409), {"request_id": "next"}],
        ), patch("app.services.canonical_ingest_service.run_canonical_ingest", return_value={"status": "success"}):
            self.assertEqual(ops.run(conn, {"doc_id": "supplemented", "action": "reparse"})["status"], "skipped")
            self.assertEqual(ops.run(conn, {"doc_id": "next", "action": "reparse"})["status"], "success")
