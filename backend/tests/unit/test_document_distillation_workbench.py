from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.services import document_distillation_workbench as workbench


ROOT = Path(__file__).resolve().parents[3]
WORKBENCH_SCRIPT = ROOT / "scripts" / "document_distillation_workbench.py"
COMPAT_SCRIPT = ROOT / "scripts" / "document_distillation_distillation0_real_run.py"
SERVICE_PATH = ROOT / "backend" / "app" / "services" / "document_distillation_workbench.py"
PPI_RUN_DIR = ROOT / "tasks" / "document-distillation-distillation0-real-run-local-only"
ANTI_SEIZURE_RUN_DIR = ROOT / "tasks" / "document-distillation-distillation0-anti-seizure-adr-real-run-local-only"


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _run_cli(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(WORKBENCH_SCRIPT), *args],
        cwd=str(cwd),
        check=False,
        text=True,
        capture_output=True,
    )



_fixture_root = None

def setUpModule():
    global _fixture_root, PPI_RUN_DIR, ANTI_SEIZURE_RUN_DIR
    from tests.support.workbench_fixture import build_run
    _fixture_root = tempfile.TemporaryDirectory(prefix="testdebt-workbench-")
    root = Path(_fixture_root.name)
    PPI_RUN_DIR = build_run(root / "ppi", doc_type="expert_consensus")
    ANTI_SEIZURE_RUN_DIR = build_run(root / "guideline", doc_type="guideline")

def tearDownModule():
    if _fixture_root is not None:
        _fixture_root.cleanup()

class DocumentDistillationWorkbenchTests(unittest.TestCase):
    def test_workbench_code_is_artifact_only_and_does_not_import_database_helpers(self) -> None:
        for path in [WORKBENCH_SCRIPT, COMPAT_SCRIPT, SERVICE_PATH]:
            with self.subTest(path=path.name):
                source = path.read_text(encoding="utf-8")
                self.assertNotIn("app.core.database", source)
                self.assertNotIn("get_conn", source)
                self.assertNotIn("psycopg", source)
                self.assertNotIn("INSERT INTO", source)
                self.assertNotIn("UPDATE ", source)
                self.assertNotIn("DELETE FROM", source)
                self.assertNotIn("raw_model_outputs()", source)
                self.assertNotIn("reviewer_decision_for", source)

    def test_cli_run_validates_ppi_and_non_ppi_runs_with_redacted_provenance(self) -> None:
        for run_dir, expected_doc_type in [(PPI_RUN_DIR, "expert_consensus"), (ANTI_SEIZURE_RUN_DIR, "guideline")]:
            with self.subTest(run_dir=run_dir.name):
                with tempfile.TemporaryDirectory() as tmpdir:
                    copied = Path(tmpdir) / "run"
                    shutil.copytree(run_dir, copied)
                    summary_path = Path(tmpdir) / "redacted_summary.json"

                    result = _run_cli("run", "--run-dir", str(copied), "--write-redacted-summary", str(summary_path))
                    self.assertEqual(result.returncode, 0, result.stderr)

                    payload = json.loads(result.stdout)
                    self.assertTrue(payload["go_qualified"])
                    self.assertEqual(payload["item_count"], 10)

                    summary = _json(summary_path)
                    self.assertEqual(summary["source_doc_type"], expected_doc_type)
                    self.assertTrue(summary["go_qualified"])
                    self.assertEqual(summary["commit_policy"], "redacted_summary_only")
                    summary_text = json.dumps(summary, ensure_ascii=False)
                    self.assertNotIn("quote_text", summary_text)
                    self.assertNotIn("claim_text", summary_text)
                    self.assertNotIn("review_note", summary_text)
                    self.assertNotIn("reviewer_note", summary_text)
                    self.assertNotIn("raw_model_output_text", summary)
                    self.assertNotIn("raw_output_file_contents", summary)

                    attestation = summary["provenance_attestation"]
                    for key in ["prompt_hash", "source_packet_hash", "raw_output_hash"]:
                        self.assertTrue(attestation[key].startswith("sha256:"))
                    self.assertNotEqual(attestation["distiller_session_id"], attestation["reviewer_session_id"])

    def test_seal_computes_receipt_hashes_from_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(PPI_RUN_DIR, copied)
            manifest = workbench.load_manifest(copied)
            receipt_path = workbench.raw_receipt_path(copied, manifest["source_id"])
            receipt = _json(receipt_path)
            for key in ["captured_at", "prompt_hash", "source_packet_hash", "raw_output_hash"]:
                receipt.pop(key, None)
            receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")

            sealed = workbench.seal_raw_receipt(copied)

            self.assertEqual(sealed["prompt_hash"], manifest["prompt_hash"])
            self.assertEqual(sealed["source_packet_hash"], manifest["source_packet_hash"])
            self.assertEqual(sealed["raw_output_hash"], workbench.sha256_uri_bytes(workbench.raw_output_path(copied).read_bytes()))
            self.assertIn("captured_at", sealed)
            self.assertTrue(workbench.validate_pack(copied)["go_qualified"])

    def test_validate_fails_if_raw_changes_after_seal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(PPI_RUN_DIR, copied)

            workbench.seal_raw_receipt(copied)
            raw_path = workbench.raw_output_path(copied)
            raw_path.write_text(raw_path.read_text(encoding="utf-8") + "\n\npost-seal tamper\n", encoding="utf-8")

            with self.assertRaisesRegex(AssertionError, "raw_output_hash mismatch"):
                workbench.validate_pack(copied)

    def test_ensure_parsed_artifacts_reparses_when_sealed_raw_hash_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(PPI_RUN_DIR, copied)
            manifest = workbench.load_manifest(copied)
            parsed_path = copied / "parsed_outputs" / f"{manifest['source_id']}.parsed.json"
            old_parsed = _json(parsed_path)

            raw_path = workbench.raw_output_path(copied, manifest["source_id"])
            raw_path.write_text(raw_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            workbench.seal_raw_receipt(copied)

            artifacts = workbench.ensure_parsed_artifacts(copied)
            new_parsed = _json(parsed_path)

            self.assertNotEqual(old_parsed["raw_output_hash"], new_parsed["raw_output_hash"])
            self.assertEqual(new_parsed["raw_output_hash"], workbench.validate_raw_receipt(copied, manifest)["raw_output_hash"])
            self.assertEqual(len(artifacts["knowledge_items"]), 10)

    def test_cli_fails_closed_for_missing_raw_missing_receipt_and_same_session_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(PPI_RUN_DIR, copied)
            manifest = workbench.load_manifest(copied)
            workbench.raw_output_path(copied, manifest["source_id"]).unlink()

            result = _run_cli("validate", "--run-dir", str(copied))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("missing independent raw output", result.stderr)

        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(PPI_RUN_DIR, copied)
            manifest = workbench.load_manifest(copied)
            workbench.raw_receipt_path(copied, manifest["source_id"]).unlink()

            result = _run_cli("validate", "--run-dir", str(copied))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("missing raw output receipt", result.stderr)

        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(PPI_RUN_DIR, copied)
            manifest = workbench.load_manifest(copied)
            receipt = _json(workbench.raw_receipt_path(copied, manifest["source_id"]))
            decisions_path = workbench.reviewer_decisions_path(copied, manifest["source_id"])
            decisions = _json(decisions_path)
            decisions["reviewer_session_id"] = receipt["distiller_session_id"]
            decisions_path.write_text(json.dumps(decisions, ensure_ascii=False, indent=2), encoding="utf-8")

            result = _run_cli("validate", "--run-dir", str(copied))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("reviewer session must differ", result.stderr)

    def test_support_only_hard_finding_violation_prevents_go_qualified(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(ANTI_SEIZURE_RUN_DIR, copied)
            routes_path = copied / "usage_routing_report.json"
            routes = _json(routes_path)
            routes["routes"][0]["hard_finding_allowed"] = True
            routes_path.write_text(json.dumps(routes, ensure_ascii=False, indent=2), encoding="utf-8")

            quality = workbench.compute_quality(copied)

            self.assertFalse(quality["go_qualified"])
            self.assertGreater(quality["hard_gates"]["support_only_hard_finding_violation_count"], 0)

    def test_local_only_real_run_directories_are_not_tracked_by_git(self) -> None:
        if not (ROOT / ".git").exists():
            self.skipTest("git archive has no index; private-recording tracking check requires a checkout")
        result = subprocess.run(
            [
                "git",
                "ls-files",
                "tasks/document-distillation-distillation0-real-run-local-only/*",
                "tasks/document-distillation-distillation0-anti-seizure-adr-real-run-local-only/*",
            ],
            cwd=str(ROOT),
            check=False,
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
