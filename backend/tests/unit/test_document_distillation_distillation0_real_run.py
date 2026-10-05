from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "scripts" / "document_distillation_distillation0_real_run.py"
RUN_DIR = ROOT / "tasks" / "document-distillation-distillation0-real-run-local-only"
SUMMARY_PATH = ROOT / "tasks" / "document-distillation-distillation0-real-run-redacted-summary-2026-07-09.json"
ANTI_SEIZURE_RUN_DIR = ROOT / "tasks" / "document-distillation-distillation0-anti-seizure-adr-real-run-local-only"
ANTI_SEIZURE_SUMMARY_PATH = (
    ROOT / "tasks" / "document-distillation-distillation0-anti-seizure-adr-real-run-redacted-summary-2026-07-09.json"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("document_distillation_distillation0_real_run", SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load {SCRIPT_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class DocumentDistillation0RealRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.runner = _load_module()

    def test_real_run_script_is_artifact_only(self) -> None:
        source = SCRIPT_PATH.read_text(encoding="utf-8")

        self.assertNotIn("app.core.database", source)
        self.assertNotIn("get_conn", source)
        self.assertNotIn("psycopg", source)
        self.assertNotIn("INSERT INTO", source)
        self.assertNotIn("UPDATE ", source)
        self.assertNotIn("DELETE FROM", source)

    @unittest.skipUnless(RUN_DIR.is_dir() and ANTI_SEIZURE_RUN_DIR.is_dir(),
                         "local external model capture packs are not delivered by Git; real-run qualification needs both original packs")
    def test_local_only_real_run_validates_and_summary_is_redacted(self) -> None:
        for run_dir, summary_path, expected_doc_type in [
            (RUN_DIR, SUMMARY_PATH, "expert_consensus"),
            (ANTI_SEIZURE_RUN_DIR, ANTI_SEIZURE_SUMMARY_PATH, "guideline"),
        ]:
            with self.subTest(run_dir=run_dir.name):
                quality = self.runner.validate_pack(run_dir)
                summary = _json(summary_path)

                self.assertTrue(quality["go_qualified"])
                self.assertTrue(quality["single_document_real_run"])
                self.assertFalse(quality["cross_document_generality"])
                self.assertFalse(quality["raw_pdf_ingestion_proven"])
                self.assertTrue(quality["raw_outputs_are_external_model_capture"])
                self.assertTrue(quality["reviewer_decisions_are_independent"])
                self.assertEqual(quality["source_doc_type"], expected_doc_type)
                self.assertEqual(quality["parsed_item_count"], 10)
                self.assertGreaterEqual(quality["accepted_count"], 4)
                self.assertEqual(quality["hard_gates"]["missing_source_ref_rate_for_accepted_non_archival"], 0)
                self.assertEqual(quality["hard_gates"]["wrong_evidence_accepted_count"], 0)
                self.assertEqual(quality["hard_gates"]["support_only_hard_finding_violation_count"], 0)
                self.assertEqual(quality["limits"]["rule_assets_written"], 0)
                self.assertFalse(quality["limits"]["db_writes"])
                self.assertFalse(quality["limits"]["source_json_modified"])
                self.assertFalse(quality["limits"]["clinical_signoff"])

                self.assertEqual(summary["commit_policy"], "redacted_summary_only")
                self.assertNotIn("quote_text", json.dumps(summary, ensure_ascii=False))
                self.assertNotIn("raw_model_output_text", summary)
                self.assertNotIn("raw_output_file_contents", summary)
                self.assertFalse(summary["cross_document_generality"])
                self.assertFalse(summary["raw_pdf_ingestion_proven"])
                attestation = summary["provenance_attestation"]
                for key in ["prompt_hash", "source_packet_hash", "raw_output_hash"]:
                    self.assertTrue(attestation[key].startswith("sha256:"))
                    self.assertEqual(attestation[key], quality[key])
                self.assertEqual(attestation["distiller_session_id"], quality["distiller_session_id"])
                self.assertEqual(attestation["reviewer_session_id"], quality["reviewer_session_id"])
                self.assertNotEqual(attestation["distiller_session_id"], attestation["reviewer_session_id"])
                self.assertEqual(attestation["model_or_agent_used"], quality["model_or_agent_used"])
                self.assertEqual(attestation["reviewer_id"], quality["reviewer_id"])

    def test_validator_rejects_receipt_hash_mismatch_same_session_review_and_bad_accepted_quote(self) -> None:
        from tests.support.workbench_fixture import build_run
        fixture_root = tempfile.TemporaryDirectory(prefix="testdebt-validator-")
        self.addCleanup(fixture_root.cleanup)
        synthetic_run = build_run(Path(fixture_root.name) / "run", doc_type="expert_consensus")
        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(synthetic_run, copied)
            receipt_path = copied / "raw_model_outputs" / "ppi_expert_consensus_2022_single_doc_v1.receipt.json"
            receipt = _json(receipt_path)
            receipt["raw_output_hash"] = "sha256:bad"
            receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")

            with self.assertRaisesRegex(AssertionError, "raw_output_hash mismatch"):
                self.runner.validate_pack(copied)

        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(synthetic_run, copied)
            decisions_path = copied / "reviewer_decisions" / "ppi_expert_consensus_2022_single_doc_v1.reviewer_decisions.json"
            decisions = _json(decisions_path)
            decisions["reviewer_session_id"] = decisions["distiller_session_id"]
            decisions_path.write_text(json.dumps(decisions, ensure_ascii=False, indent=2), encoding="utf-8")

            with self.assertRaisesRegex(AssertionError, "reviewer session must differ"):
                self.runner.validate_pack(copied)

        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(synthetic_run, copied)
            items_path = copied / "knowledge_item_drafts.json"
            items = _json(items_path)
            first_ref = items["items"][0]["source_refs"][0]
            first_ref["quote_text"] = "This quote is not in the source packet."
            first_ref["quote_hash"] = self.runner.quote_hash(first_ref["quote_text"])
            items_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")

            with self.assertRaisesRegex(AssertionError, "accepted quote cannot be traced"):
                self.runner.validate_pack(copied)


if __name__ == "__main__":
    unittest.main()
