"""Synthetic task receipts: deployment probes must wait for their own ingest."""
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.services import content_deployment_service as service


class ContentInstallProbeWaitTests(unittest.TestCase):
    def setUp(self):
        self.conn = MagicMock()
        self.conn.execute.return_value.rowcount = 1
        self.row = dict(import_id="dep", status="indexing", job_generation=1,
                        job_id="content-reconcile:dep:1")
        self.refs = dict(kb_doc_id="doc", ingest_request_id="request",
                         retrieval_probe={"query": "public fixture"})
        self.item = dict(asset_type="knowledge", asset_key="kb:fixture",
                         family="uploaded_knowledge", status="indexing")
        # Old searchable data is deliberately present while a new task runs.
        self.doc = dict(doc_id="doc", index_status="success", is_searchable=True,
                        availability_state="ready", active_parse_run_id="parse")
        self.request = dict(request_status="success")
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(service, "_load_deployment", return_value=self.row))
        stack.enter_context(patch.object(service, "_items", side_effect=self.items))
        stack.enter_context(patch.object(service, "fetch_one", side_effect=self.fetch))
        stack.enter_context(patch.object(service, "get_content_deployment", side_effect=self.project))
        stack.enter_context(patch.object(service, "_release_content_write_fence_if_owned", return_value=True))
        self.search = stack.enter_context(patch(
            "app.services.document_retrieval_gateway.search",
            return_value=SimpleNamespace(candidates=[{"doc_id": "doc"}],
                                         trace={"retrieval_status": "complete"}, receipt={}),
        ))

    def test_probe_uses_the_skill_run_retrieval_deadline(self):
        from app.services.document_retrieval_gateway import MAX_RETRIEVAL_DEADLINE_SECONDS
        self.refs.pop("ingest_request_id")
        with patch.object(service.time, "monotonic", return_value=100.0):
            self.reconcile()
        self.assertEqual(self.search.call_args.kwargs["deadline_monotonic"], 100.0 + MAX_RETRIEVAL_DEADLINE_SECONDS)

    def items(self, *args):
        return [{**self.item, "target_refs_json": json.dumps(self.refs)}]

    def fetch(self, conn, sql, params=None):
        if "FROM kb_documents" in sql:
            self.assertEqual(params, (self.refs.get("ingest_request_id"), "doc"))
            self.assertIn("r.source_document_id=d.doc_id", sql)
            return {**self.doc, "ingest_request_status": (self.request or {}).get("request_status"), "ingest_failure_code": (self.request or {}).get("failure_code")}
        if "COUNT(*)" in sql:
            return {"n": 0}
        return None

    def project(self, *args):
        result = {"status": "indexing"}
        for call in self.conn.execute.call_args_list:
            sql, params = call.args
            if "UPDATE skill_asset_imports" not in sql:
                continue
            if "status='install_failed'" in sql:
                result = dict(status="install_failed", error_code=params[0])
            elif "SET status=%s" in sql:
                result = {"status": params[0]}
        return result

    def reconcile(self):
        return service.reconcile_content_deployment(self.conn, "dep", generation=1)

    def test_queued_task_waits_despite_searchable_document(self):
        self.request["request_status"] = "queued"
        self.assertEqual(self.reconcile()["status"], "indexing")
        self.search.assert_not_called()

    def test_distilled_knowledge_waits_for_its_task_too(self):
        self.item["family"] = "distilled_knowledge"
        self.request["request_status"] = "running"
        self.assertEqual(self.reconcile()["status"], "indexing")
        self.search.assert_not_called()

    def test_running_task_waits_then_success_probes_without_reinstall(self):
        self.request["request_status"] = "running"
        self.assertEqual(self.reconcile()["status"], "indexing")
        self.search.assert_not_called()
        self.request["request_status"] = "success"
        self.assertEqual(self.reconcile()["status"], "ready_to_activate")
        self.search.assert_called_once()

    def test_successful_task_and_probe_hit_validates_asset(self):
        self.assertEqual(self.reconcile()["status"], "ready_to_activate")
        proofs = [json.loads(c.args[1][0]) for c in self.conn.execute.call_args_list
                  if "proof_refs_json=%s" in c.args[0]]
        self.assertEqual(len(proofs), 1)
        self.assertEqual(proofs[0]["doc_id"], "doc")

    def test_successful_task_and_probe_miss_keeps_failure_semantics(self):
        self.search.return_value.candidates = []
        self.assertEqual(self.reconcile(), dict(status="install_failed", error_code="content_kb_probe_no_match"))

    def test_miss_from_failed_or_degraded_retrieval_is_retryable(self):
        for status in ("failed", "degraded", None):
            with self.subTest(status=status):
                self.search.return_value.trace = {"retrieval_status": status,
                                                  "deadline_stage": "lexical_sql"}
                self.search.return_value.candidates = []
                with patch.object(service, "_mark_content_install_failed") as mark:
                    self.reconcile()
                error = mark.call_args.args[2]
                self.assertTrue(error.code == "content_kb_probe_failed", "wrong probe failure code")
                self.assertTrue(error.category == "retryable", "probe failure is not retryable")
                self.assertTrue("lexical_sql" in error.detail, "deadline stage missing")
                self.assertTrue(not any("proof_refs_json=%s" in c.args[0]
                                       for c in self.conn.execute.call_args_list), "failed probe saved proof")

    def test_hit_from_degraded_retrieval_still_proves_searchable(self):
        for status in ("degraded", "failed"):
            with self.subTest(status=status):
                self.search.return_value.trace = {"retrieval_status": status, "deadline_exceeded": True}
                self.search.return_value.candidates = [{"doc_id": "doc"}]
                self.assertEqual(self.reconcile()["status"], "ready_to_activate")

    def test_deadline_flag_rejects_otherwise_complete_retrieval(self):
        self.search.return_value.trace = dict(retrieval_status="complete", deadline_exceeded=True,
                                               deadline_stage="lexical_sql")
        self.search.return_value.candidates = []
        with patch.object(service, "_mark_content_install_failed") as mark:
            self.reconcile()
        error = mark.call_args.args[2]
        self.assertTrue(error.code == "content_kb_probe_failed", "deadline reported as no match")
        self.assertTrue(error.category == "retryable", "deadline is not retryable")
        self.assertTrue("lexical_sql" in error.detail, "deadline stage missing")

    def test_retrieval_exception_is_retryable(self):
        self.search.side_effect = TimeoutError("lexical_sql")
        with patch.object(service, "_mark_content_install_failed") as mark:
            self.reconcile()
        error = mark.call_args.args[2]
        self.assertTrue(error.code == "content_kb_probe_failed" and error.category == "retryable",
                        "retrieval exception classification changed")

    def test_failed_task_reports_index_failure_despite_searchable_document(self):
        self.request["request_status"] = "failed"
        self.assertEqual(self.reconcile(), dict(status="install_failed", error_code="content_kb_index_failed"))
        self.search.assert_not_called()

    def test_ocr_rejection_requires_a_new_source_even_with_old_searchable_data(self):
        from app.services.document_ocr_quality import REJECT_CODE
        self.request = {"request_status": "failed", "failure_code": REJECT_CODE}
        with patch.object(service, "_mark_content_install_failed") as mark:
            self.reconcile()
        error = mark.call_args.args[2]
        self.assertEqual(error.code, REJECT_CODE)
        self.assertEqual(error.category, "remediation_required")
        self.assertIn("需更换原件", error.detail)
        self.search.assert_not_called()
        self.row.update(status="install_failed", error_code=REJECT_CODE)
        self.assertEqual(service._project_deployment(self.conn, self.row)["allowed_actions"], [])
        with self.assertRaisesRegex(service.ContentReleaseError, REJECT_CODE):
            service.install_content_deployment(self.conn, "dep", maintenance_confirmed=True)
        with self.assertRaisesRegex(service.ContentReleaseError, REJECT_CODE):
            service.preflight_content_deployment(self.conn, "dep")

    def test_unavailable_rejected_asset_without_current_request_requires_replacement(self):
        from app.services.document_ocr_quality import REJECT_CODE
        self.refs["ingest_request_id"] = None
        self.doc.update(index_status="failed", is_searchable=False, availability_state="failed",
                        ingest_warning_codes_json=[REJECT_CODE])
        self.assertEqual(self.reconcile(), dict(status="install_failed", error_code=REJECT_CODE))
        self.search.assert_not_called()

    def test_missing_receipt_does_not_release_probe(self):
        self.request = None
        self.assertEqual(self.reconcile()["status"], "indexing")
        self.search.assert_not_called()

    def test_partial_task_reports_not_activated_instead_of_waiting(self):
        self.request = {"request_status": "partial", "failure_code": "ocr_policy_not_configured"}
        result = self.reconcile()
        self.assertEqual(result["status"], "install_failed")
        self.assertEqual(result["error_code"], "content_kb_index_not_activated")
        self.search.assert_not_called()

    def test_running_retry_does_not_fail_on_previous_document_error(self):
        self.request["request_status"] = "running"
        self.doc.update(index_status="failed", is_searchable=False, availability_state="failed")
        self.assertEqual(self.reconcile()["status"], "indexing")
        self.search.assert_not_called()

    def test_successful_task_still_requires_document_readiness(self):
        self.doc.update(index_status="pending", is_searchable=False, availability_state="processing")
        self.assertEqual(self.reconcile()["status"], "indexing")
        self.search.assert_not_called()

    def test_partial_evidence_completes_or_retries_the_release_probe(self):
        from app.services.document_ocr_quality import PARTIAL_CODE
        self.doc.update(availability_state="ready_with_warnings", ingest_warning_codes_json=[PARTIAL_CODE])
        self.assertEqual(self.reconcile()["status"], "ready_to_activate")
        self.search.side_effect = TimeoutError("lexical_sql")
        with patch.object(service, "_mark_content_install_failed") as mark:
            self.reconcile()
        self.assertEqual(mark.call_args.args[2].category, "retryable")

    def test_existing_ready_asset_without_new_ingest_can_probe(self):
        self.refs.pop("ingest_request_id")
        self.refs["ingest_required"] = False
        self.assertEqual(self.reconcile()["status"], "ready_to_activate")
        self.search.assert_called_once()

    def test_existing_asset_current_request_is_also_a_dependency(self):
        self.refs.pop("ingest_request_id")
        self.doc["current_ingest_request_id"] = "request"
        self.request["request_status"] = "running"
        self.assertEqual(self.reconcile()["status"], "indexing")
        self.search.assert_not_called()

    def test_deferred_enqueue_without_receipt_keeps_waiting(self):
        self.refs["ingest_request_id"] = None
        self.assertEqual(self.reconcile()["status"], "indexing")
        self.search.assert_not_called()

    def test_install_persists_exact_ingest_dependency_before_reconcile_enqueue(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            archive = Path(directory) / "release.zip"
            archive.write_bytes(b"public fixture")
            self.row.update(status="preflight_passed", archive_path=str(archive),
                            target_environment_key="fixture", manifest_hash="fixture", job_generation=0)
            self.refs.pop("ingest_request_id")
            stack.enter_context(patch.object(service, "_acquire_content_write_fence"))
            stack.enter_context(patch.object(service, "_check_target_decisions", return_value=({}, [], [])))
            stack.enter_context(patch.object(service, "_renew_content_install_lease_or_raise"))
            stack.enter_context(patch.object(service, "_staged_target_refs_exist", return_value=True))
            stack.enter_context(patch.object(service, "extract_validated_content_archive"))
            stack.enter_context(patch.object(service, "_read_json_file", return_value={"manifest_hash": "fixture"}))
            stack.enter_context(patch.object(service, "_manifest_asset", return_value={}))
            stack.enter_context(patch("app.services.kb_service.enqueue_canonical_ingest",
                                      return_value={"request_id": "request", "status": "queued"}))

            def enqueue(*args, **kwargs):
                saved = [json.loads(c.args[1][0]) for c in self.conn.execute.call_args_list
                         if "SET target_refs_json=%s" in c.args[0]]
                self.assertEqual(saved[-1]["ingest_request_id"], "request")

            stack.enter_context(patch("app.services.kb_service._sync_enqueue", side_effect=enqueue))
            service.install_content_deployment(self.conn, "dep", maintenance_confirmed=True)
        saved = [json.loads(c.args[1][0]) for c in self.conn.execute.call_args_list
                 if "SET target_refs_json=%s" in c.args[0]]
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["ingest_request_id"], "request")
        self.conn.rollback.assert_not_called()


if __name__ == "__main__":
    unittest.main()
