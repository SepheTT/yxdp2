"""Run a local table repair through HTTP and the worker against a test database."""
from __future__ import annotations

from tests.support import test_env  # noqa: F401

import asyncio
import hashlib
import os
import tempfile
import unittest
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import fitz
from arq import create_pool
from arq.connections import RedisSettings
from arq.jobs import Job
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.api.v1.library import router
from app.core.config import get_settings
from app.core.database import get_conn
from app.kb_worker import index_kb_document
from app.schemas.auth import CurrentUser
from app.services import canonical_ingest_service as canonical
from app.services import document_ingest_contract as ingest
from app.services import document_ingest_request_service as requests
from app.services import document_local_table_repair as local
from app.services import document_retrieval_projection_service as projections
from app.services.document_distillation_scope import canonical_hash, sha256_uri
from app.services.document_ir_repository_service import load_document_ir
from app.services.document_parse_orchestrator_service import replay_mineru_payload
from app.services.document_non_body_policy import NON_BODY_POLICY
from app.services.kb_service import KB_INGEST_QUEUE_NAME


async def deliver_job(job_id):
    pool = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
    try:
        job = await Job(job_id, pool, _queue_name=KB_INGEST_QUEUE_NAME).info()
        if job is None or job.function != "index_kb_document":
            raise AssertionError("Missing local table repair job")
        return await index_kb_document({}, *job.args)
    finally:
        await pool.aclose()


class LocalTableRepairPgTests(unittest.TestCase):
    def test_confirm_builds_and_activates_a_new_parse(self):
        self._run_repair()

    def test_changed_prose_outside_target_keeps_old_pair_active(self):
        self._run_repair(change_outside_target=True)

    def _run_repair(self, *, change_outside_target=False):
        settings = replace(get_settings(), embedding_model_revision="local-table-pg-test")
        with tempfile.TemporaryDirectory() as artifacts, patch.dict(os.environ, {
            "DOCUMENT_IR_UNIFIED_INGEST_MODE": "active",
            "DOCUMENT_IR_STORAGE_ROOT": str(Path(artifacts) / "ir"),
            "DOCUMENT_STRUCTURE_ANNOTATION_STORAGE_ROOT": str(Path(artifacts) / "annotations"),
            "DOCUMENT_RETRIEVAL_PROJECTION_STORAGE_ROOT": str(Path(artifacts) / "projections"),
        }), patch("app.core.config.get_settings", return_value=settings):
            self._check_repair(change_outside_target=change_outside_target)

    def _seed_source(self):
        file_id = doc_id = uuid4().hex
        key = f"local-table-test/{file_id}.pdf"
        path = get_settings().storage_root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        items = []
        with fitz.open() as pdf:
            page = pdf.new_page(width=1000, height=1000)
            for order, (y, text) in enumerate((
                (90, "The test documentation contains a comparison below."),
                (460, "The rest of the documentation is preserved."),
                (560, "[QR Code]"),
            ), start=1):
                page.insert_text((510, y), text)
                items.append({"item_id": f"paragraph-{order}", "page_idx": 0, "order_index": order,
                              "type": "paragraph", "bbox": [500, y - 22, 900, y + 4],
                              "content": {"text": text}})
            pdf.save(path)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        raw = {"schema_version": "mineru_structured_content/v1", "tables": [],
               "pages": [{"page_idx": 0, "items": items}]}
        replayed = replay_mineru_payload(source_path=path, raw_payload=raw,
                                        expected_file_sha256=sha, expected_raw_hash=canonical_hash(raw))

        with get_conn() as conn:
            conn.execute("""INSERT INTO files (file_id,original_name,storage_key,file_sha256,
                           file_size_bytes,created_at,visibility_scope,storage_status,source_channel)
                           VALUES (%s,'test.pdf',%s,%s,%s,now()::text,'system','available','kb_upload')""",
                         (file_id, key, sha, path.stat().st_size))
            conn.execute("""INSERT INTO documents (document_id,owner_kind,created_at)
                           VALUES (%s,'knowledge',now()::text)""", (doc_id,))
            conn.execute("""INSERT INTO kb_documents (doc_id,source_file_id,doc_title,doc_type,
                           upload_status,parse_status,index_status,created_at,visibility_scope,source_channel,parse_strategy)
                           VALUES (%s,%s,'Test document','unknown','uploaded','pending','pending',now()::text,
                                   'system','kb_upload','fast')""", (doc_id, file_id))
            request = requests.create_ingest_request(conn, doc_id=doc_id)
            conn.commit()
            # Build the historical projection with the QR rule disabled.
            with patch.object(canonical, "_parse_source", return_value=replayed), \
                 patch.object(canonical, "cutover_allowed", return_value=True), \
                 patch.object(projections, "projection_parser_self_description_ids", return_value=set()):
                baseline = canonical.run_canonical_ingest(conn, request_id=request["request_id"])
            self.assertEqual(baseline["status"], "success", baseline)
            ir = load_document_ir(conn, baseline["parse_run_id"])["document_ir"]
        return file_id, baseline, ir

    def _check_repair(self, *, change_outside_target):
        file_id, baseline, ir = self._seed_source()
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser("default", "admin", "Admin", "test")
        route = f"{router.prefix}/files/{file_id}/parsed-content"
        before, after, qr = ir["blocks"]
        cells = []
        for row, values in enumerate((("Measure", "Value"), ("A", "-")), start=1):
            for col, value in enumerate(values, start=1):
                x, y = 500 + (col - 1) * 200, 200 + (row - 1) * 100
                cells.append({"row_index": row, "column_index": col, "rowspan": 1, "colspan": 1,
                              "text": value, "bbox": [x, y, x + 200, y + 100]})
        draft = {"edit": {
            "operation": "add_table", "page_no": 1, "crop": [490, 130, 910, 420],
            "bbox": [500, 200, 900, 400], "caption": "Table 1. Comparison",
            "caption_bbox": [500, 150, 900, 185], "before": before["block_id"], "after": after["block_id"],
            "row_count": 2, "column_count": 2, "cells": cells,
        }}
        derive = local.derive

        def corrupt_candidate(*args):
            repaired, target, consumed = derive(*args)
            if patched_derive.call_count == 1:
                block = next(block for block in repaired["blocks"] if block["block_id"] == after["block_id"])
                block["text"] = "The rest of the documentation is discarded."
                block["text_hash"] = sha256_uri(block["text"])
                block["source_boundary_receipt"]["parser_text_hash"] = projections.chunk_text_hash(block["text"])
            return repaired, target, consumed

        inject_change = patch.object(local, "derive", side_effect=corrupt_candidate)
        with TestClient(app) as client:
            preview = client.post(route + "/local-table-repairs/preview", json=draft)
            self.assertEqual(preview.status_code, 200, preview.text[:300])
            preview = preview.json()["data"]
            decision = {key: preview[key] for key in ("edit", "base", "confirmation_hash")}
            response = client.post(route + "/local-table-repairs/confirm", json=decision)
            self.assertEqual(response.status_code, 202, response.text)
            queued = response.json()["data"]
            request_id = queued["request_id"]
            with get_conn() as conn:
                pending = conn.execute("SELECT * FROM document_ingest_requests WHERE request_id=%s",
                                       (request_id,)).fetchone()
            with inject_change if change_outside_target else nullcontext() as patched_derive:
                outcome = asyncio.run(deliver_job(queued["job_id"]))
            status = client.get(route + "/structure-repairs/" + queued["repair_id"])
            self.assertEqual(status.status_code, 200, status.text)
            if change_outside_target:
                data = status.json()["data"]
                self.assertEqual(data["failure_code"], "local_table_repaired_ir_changed", data)
                self.assertEqual(data["last_completed_stage"], ingest.STAGE_VERIFIED)
                with get_conn() as conn:
                    pointers = conn.execute("""SELECT active_parse_run_id,active_retrieval_projection_id
                                              FROM kb_documents WHERE doc_id=%s""", (file_id,)).fetchone()
                self.assertEqual(pointers["active_parse_run_id"], baseline["parse_run_id"])
                self.assertEqual(pointers["active_retrieval_projection_id"], baseline["projection_id"])
                return
            self.assertEqual(outcome["status"], "success", status.json()["data"])
            self.assertEqual(status.json()["data"]["status"], "active")
            retry = client.post(route + "/local-table-repairs/confirm", json=decision)
            self.assertEqual(retry.json()["data"]["request_id"], request_id)

        self.assertIsNone(pending["target_parse_run_id"])
        self.assertEqual(pending["expected_old_active_parse_run_id"], baseline["parse_run_id"])
        self.assertEqual(pending["expected_old_active_retrieval_projection_id"], baseline["projection_id"])
        with get_conn() as conn:
            request = conn.execute("SELECT * FROM document_ingest_requests WHERE request_id=%s",
                                   (request_id,)).fetchone()
            pointers = conn.execute("""SELECT active_parse_run_id,active_retrieval_projection_id
                                      FROM kb_documents WHERE doc_id=%s""", (file_id,)).fetchone()
            table = conn.execute("SELECT 1 FROM document_tables WHERE parse_run_id=%s AND table_id=%s",
                                 (outcome["parse_run_id"], preview["table_id"])).fetchone()
            active_ir = load_document_ir(conn, outcome["parse_run_id"])["document_ir"]
            base_projection_ids = conn.execute(
                "SELECT projection_id FROM document_retrieval_projections WHERE parse_run_id=%s",
                (baseline["parse_run_id"],),
            ).fetchall()
        self.assertEqual(request["last_completed_stage"], ingest.STAGE_ACTIVATED)
        self.assertNotEqual(request["target_parse_run_id"], baseline["parse_run_id"])
        self.assertEqual(request["target_parse_run_id"], pointers["active_parse_run_id"])
        self.assertEqual(request["target_projection_id"], pointers["active_retrieval_projection_id"])
        self.assertIsNotNone(table)
        self.assertEqual(base_projection_ids, [{"projection_id": baseline["projection_id"]}])
        self.assertIn(qr, active_ir["blocks"])
        replay = requests.load_stage_receipts(request)[ingest.STAGE_ACTIVATED]["outputs"]["projection_rule_replay"]
        self.assertEqual(status.json()["data"]["projection_rule_replay"], replay)
        self.assertNotIn("parser_self_description_policy", replay["base_rules"]["chunk_policy"])
        self.assertEqual(replay["current_rules"]["chunk_policy"]["parser_self_description_policy"],
                         NON_BODY_POLICY)
        # The source contains an authored literal [QR Code] in a body block.
        # New rules must retain it through both repair and rule replay.
        self.assertEqual(replay["excluded_evidence_count"], 0)
        self.assertEqual(replay["added_evidence_count"], 0)
        self.assertEqual(replay["excluded_evidence_by_reason"], {})
