"""Local controlled integration: real adapter/audit SQL/artifacts/validation.

Opt in with RUN_ISOLATED_GROUNDED_AUDIT=1. Starts a temporary socket-only PG
cluster; never uses PG_DSN or the application's pool. The model transport and
Registry resolution are fixtures, not E-real or model-qualification evidence.
"""
import contextlib
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import httpx
import psycopg
from psycopg.rows import dict_row
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.core import database_pg
from app.llm import registry_runtime
from app.services import document_distillation_pipeline as pipeline
from app.services.grounded_extraction import engine
from tests.unit import test_document_distillation_pipeline as fixtures


@unittest.skipUnless(os.environ.get("RUN_ISOLATED_GROUNDED_AUDIT") == "1", "explicit isolated PG opt-in required")
class TargetedGroundedAuditIsolatedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initdb, pg_ctl = shutil.which("initdb"), shutil.which("pg_ctl")
        if not initdb or not pg_ctl:
            raise unittest.SkipTest("local PostgreSQL binaries unavailable")
        cls.tmp = tempfile.TemporaryDirectory(prefix="yxdp2-grounded-audit-", dir="/tmp")
        cls.addClassCleanup(cls.tmp.cleanup)
        root = Path(cls.tmp.name)
        data = root / "data"
        subprocess.run([initdb, "-D", str(data), "-U", "audit_test", "-A", "trust", "--no-locale", "--encoding=UTF8"],
                       check=True, capture_output=True, text=True)
        subprocess.run([pg_ctl, "-D", str(data), "-l", str(root / "postgres.log"), "-w", "start",
                        "-o", f"-c listen_addresses='' -k {root} -c shared_buffers=16MB -c max_connections=10"],
                       check=True, capture_output=True, text=True)
        cls.addClassCleanup(lambda: subprocess.run(
            [pg_ctl, "-D", str(data), "-m", "fast", "-w", "stop"], check=True, capture_output=True))
        cls.dsn = f"host={root} user=audit_test dbname=postgres"
        with cls.connection() as conn:
            for table in (database_pg.llm_config_version, database_pg.llm_call_audit):
                conn.execute(str(CreateTable(table).compile(dialect=postgresql.dialect())))

    @classmethod
    def connection(cls):
        return psycopg.connect(cls.dsn, row_factory=dict_row)

    def setUp(self):
        self.fixture = fixtures.ScopeDrivenDocumentDistillationPipelineTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.run_dir = self.fixture.run_dir

    def test_adapter_persisted_audit_and_review_gate_with_rejection_controls(self):
        manifest = self.fixture._enable_targeted_run()
        manifest["extraction_engine"] = "langextract"
        pipeline._atomic_write_json(self.run_dir / "source_manifest.json", manifest)
        source = json.loads((self.run_dir / "structural_packet.json").read_text())["blocks"][0]
        requests = []
        real_client = httpx.Client

        def respond(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json={
                "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps({
                    "extractions": [{"recommendation": source["text"], "recommendation_attributes": {}}],
                }, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 30},
            })

        def resolve(**kwargs):
            return replace(fixtures._target(), source_context=dict(kwargs["source_context"]))

        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(registry_runtime, "get_conn", self.connection))
            stack.enter_context(patch.object(pipeline, "get_conn", self.connection))
            stack.enter_context(patch.object(registry_runtime, "resolve_chat_completion_target", side_effect=resolve))
            stack.enter_context(patch.object(pipeline, "resolve_attempt_targets",
                                             return_value=(fixtures._target(), None, manifest["registry_snapshot"])))
            stack.enter_context(patch.object(engine, "get_settings", return_value=replace(
                engine.get_settings(), model_registry_enabled="true")))
            stack.enter_context(patch.object(registry_runtime.httpx, "Client", side_effect=lambda **kwargs:
                real_client(transport=httpx.MockTransport(respond), **kwargs)))
            stack.enter_context(patch.dict(os.environ, {"LLM_EVALUATION_CAPTURE_DIR": ""}))
            result = pipeline.run_distillation_sync(self.run_dir)
            self.assertTrue(result["review_ready"])
            self.assertEqual(len(requests), 1)
            receipt = json.loads((self.run_dir / "aggregate_receipt.json").read_text())["unit_provenance"][0]
            self.assertTrue(receipt["request_hash"])
            with self.connection() as conn:
                row = conn.execute("SELECT * FROM llm_call_audit WHERE audit_call_id=%s", (receipt["audit_call_id"],)).fetchone()
            self.assertEqual(row["generation_params_json"]["audit_metadata"]["unit_id"], source["block_id"])
            self.assertEqual(row["config_version"], manifest["registry_snapshot"]["config_version"])
            self.assertEqual(row["request_hash"], receipt["request_hash"])
            items = json.loads((self.run_dir / "aggregate_artifact.json").read_text())["items"]
            self.assertTrue(items)
            decisions = [{"item_id": item["item_id"], "action": "accept",
                          "expected_item_hash": pipeline._item_hash(item),
                          "expected_source_refs_hash": pipeline.canonical_hash(item["source_refs"]),
                          "pdf_spot_check_passed": True, "evidence_support": "direct"} for item in items]
            # Constructed reviewer input tests the gate; this is not domain review.
            pipeline.save_human_content_decisions(self.run_dir, decisions, reviewer_id="fixture-reviewer",
                                                  expected_decisions_hash="")
            self.assertTrue(pipeline.validate_scope_run(self.run_dir)["go_qualified"])
            self.assertEqual(pipeline.load_state(self.run_dir)["stage"], "staging_ready")
            for field in ("logical_call_id", "audit_call_id", "task_name", "provider_id", "model_id", "request_hash"):
                with self.subTest(mismatch=field), self.assertRaisesRegex(
                    pipeline.DocumentDistillationError, "llm_audit_missing_or_mismatch"):
                    pipeline._verify_audit({**receipt, field: "wrong"}, self.run_dir.name, receipt["unit_id"])
            for run_id, unit_id in [("other-run", receipt["unit_id"]), (self.run_dir.name, "other-unit")]:
                with self.subTest(run=run_id, unit=unit_id), self.assertRaisesRegex(
                    pipeline.DocumentDistillationError, "llm_audit_missing_or_mismatch"):
                    pipeline._verify_audit(receipt, run_id, unit_id)
            with self.connection() as conn:
                conn.execute("UPDATE llm_call_audit SET status_code=503 WHERE audit_call_id=%s", (receipt["audit_call_id"],))
            with self.assertRaisesRegex(pipeline.DocumentDistillationError, "llm_audit_missing_or_mismatch"):
                pipeline.validate_scope_run(self.run_dir, write_artifacts=False)
            with self.connection() as conn:
                conn.execute("UPDATE llm_call_audit SET status_code=200 WHERE audit_call_id=%s", (receipt["audit_call_id"],))
            artifact_path = self.run_dir / "aggregate_artifact.json"
            original = json.loads(artifact_path.read_text())
            tampered = json.loads(json.dumps(original))
            tampered["items"][0]["claim_text"] = "changed after review"
            pipeline._atomic_write_json(artifact_path, tampered)
            with self.assertRaisesRegex(pipeline.DocumentDistillationError, "distillation_output_hash_mismatch"):
                pipeline.validate_scope_run(self.run_dir, write_artifacts=False)
            pipeline._atomic_write_json(artifact_path, original)
            self.assertTrue(pipeline.validate_scope_run(self.run_dir, write_artifacts=False)["go_qualified"])
            print(json.dumps({"level": "local-controlled-transport-real-PG", "run_id": self.run_dir.name,
                              "audit_call_id": receipt["audit_call_id"], "unit_id": receipt["unit_id"],
                              "request_hash": receipt["request_hash"], "transport_requests": len(requests),
                              "external_requests": 0, "go_qualified": True}, sort_keys=True))

    def test_legacy_scope_receipt_still_requires_raw_output_and_persisted_audit(self):
        manifest = pipeline.load_manifest(self.run_dir)

        def controlled_call(target, **kwargs):
            data, receipt = self.fixture._fake_call(target, **kwargs)
            audit_id = registry_runtime.record_chat_completion_attempt(
                target, logical_call_id=receipt.logical_call_id, retry_index=0,
                request_hash_value=receipt.request_hash, status_code=200, elapsed_ms=1,
            )
            return data, replace(receipt, audit_call_id=audit_id)

        with patch.object(registry_runtime, "get_conn", self.connection), patch.object(
            pipeline, "get_conn", self.connection
        ), patch.object(pipeline, "resolve_attempt_targets", return_value=(
            fixtures._target(), None, manifest["registry_snapshot"]
        )):
            self.assertTrue(pipeline.run_distillation_sync(self.run_dir, call_fn=controlled_call)["review_ready"])
            items = pipeline.load_multi_unit_artifacts(self.run_dir)["knowledge_items"]
            pipeline.save_human_content_decisions(self.run_dir, [
                {"item_id": item["item_id"], "action": "accept", "pdf_spot_check_passed": True}
                for item in items
            ], reviewer_id="fixture-reviewer", expected_decisions_hash=pipeline.human_decisions_hash(self.run_dir))
            self.assertTrue(pipeline.validate_scope_run(self.run_dir, write_artifacts=False)["go_qualified"])
            receipt = json.loads((self.run_dir / "aggregate_receipt.json").read_text())
            self.assertNotEqual(receipt["schema_version"], "document_distillation_aggregate_receipt/targeted-grounded-v1")
            raw = self.run_dir / receipt["unit_provenance"][0]["raw_output_relpath"]
            original = raw.read_bytes()
            raw.write_bytes(original + b"changed")
            with self.assertRaisesRegex(pipeline.DocumentDistillationError, "unit_provenance_hash_mismatch"):
                pipeline.validate_scope_run(self.run_dir, write_artifacts=False)
            raw.write_bytes(original)
            with self.connection() as conn:
                conn.execute("DELETE FROM llm_call_audit WHERE source_id=%s", (self.run_dir.name,))
            with self.assertRaisesRegex(pipeline.DocumentDistillationError, "llm_audit_missing_or_mismatch"):
                pipeline.validate_scope_run(self.run_dir, write_artifacts=False)
