from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from app.skills_runtime.structured_asset_provenance import quote_hash


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "scripts" / "document_distillation_distillation0_generate_artifacts.py"
ARTIFACT_DIR = ROOT / "tasks" / "document-distillation-distillation0-pilot"


def _load_generator_module():
    spec = importlib.util.spec_from_file_location("document_distillation_distillation0_generate_artifacts", SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load {SCRIPT_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class DocumentDistillation0ArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = _load_generator_module()

    def test_generator_is_artifact_only_and_does_not_import_database_helpers(self) -> None:
        source = SCRIPT_PATH.read_text(encoding="utf-8")

        self.assertNotIn("app.core.database", source)
        self.assertNotIn("get_conn", source)
        self.assertNotIn("psycopg", source)
        self.assertNotIn("INSERT INTO", source)
        self.assertNotIn("UPDATE ", source)
        self.assertNotIn("DELETE FROM", source)

    def test_generates_temp_pack_with_go_gates_and_real_source_shapes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "pilot"
            summary = self.generator.build_all_artifacts(ROOT, out_dir)

            self.assertEqual(summary["source_count"], 3)
            self.assertEqual(summary["item_count"], 9)
            self.assertEqual(summary["accepted_count"], 7)
            self.assertFalse(summary["go_qualified"])
            self.generator.validate_artifact_pack(out_dir)

            manifest = _json(out_dir / "source_manifest.json")
            quality = _json(out_dir / "distillation_quality_report.json")
            items = _json(out_dir / "knowledge_item_drafts.json")["items"]
            routes = _json(out_dir / "usage_routing_report.json")["routes"]
            decisions = _json(out_dir / "reviewer_decisions.json")["decisions"]
            closeout = (out_dir / "closeout.md").read_text(encoding="utf-8")

        self.assertEqual(len(manifest["sources"]), 3)
        self.assertEqual({source["source_doc_type"] for source in manifest["sources"]}, {"drug_label", "guideline", "policy"})
        self.assertTrue(all(source["contains_phi"] is False for source in manifest["sources"]))
        self.assertTrue(all(source["commit_policy"] == "commit_allowed" for source in manifest["sources"]))
        self.assertLessEqual(sum(1 for source in manifest["sources"] if "ppi" in source["source_id"].lower()), 1)
        self.assertIn("multi_condition_thresholds", {source["hard_shape"] for source in manifest["sources"]})
        self.assertEqual(quality["excerpt_representativeness"], "adequate")
        self.assertFalse(quality["raw_output_captured"])
        self.assertFalse(quality["distillation_pipeline_run"])
        self.assertTrue(quality["structural_gates_passed"])
        self.assertFalse(quality["go_qualified"])
        self.assertIn("scaffold fixtures", quality["not_proven_reason"])
        self.assertEqual(quality["hard_gates"]["missing_source_ref_rate_for_accepted_non_archival"], 0)
        self.assertEqual(quality["hard_gates"]["wrong_evidence_accepted_count"], 0)
        self.assertEqual(quality["hard_gates"]["support_only_hard_finding_violation_count"], 0)
        self.assertGreaterEqual(quality["accepted_rate"], 0.40)
        self.assertLessEqual(quality["unsupported_claim_rate"], 0.20)
        self.assertGreaterEqual(quality["document_types_with_repeatable_structure"], 2)

        route_by_id = {route["item_id"]: route for route in routes}
        decision_by_id = {decision["item_id"]: decision for decision in decisions}
        for item in items:
            route = route_by_id[item["item_id"]]
            decision = decision_by_id[item["item_id"]]
            if item["max_execution_class"] == "support_only":
                self.assertFalse(route["hard_finding_allowed"])
            if decision["action"] == "accept" and item["max_execution_class"] != "archival_only":
                self.assertTrue(item["source_refs"])
                self.assertNotIn(decision["evidence_support"], {"wrong", "missing"})
                for ref in item["source_refs"]:
                    self.assertEqual(ref["quote_hash"], quote_hash(ref["quote_text"]))

        self.assertIn("result: scaffold_not_proven", closeout)
        self.assertIn("raw_outputs_are_external_model_capture: false", closeout)
        self.assertIn("reviewer_decisions_are_independent: false", closeout)
        self.assertIn("go_qualified: false", closeout)
        self.assertIn("db_writes=false", closeout)
        self.assertIn("source_json_modified=false", closeout)
        self.assertIn("rule_assets_written=0", closeout)
        self.assertIn("clinical_approval_complete: false", closeout)
        self.assertIn("pdf_ingestion_proven: false", closeout)
        self.assertNotIn("pdf ingestion proven", closeout.lower())

    def test_committed_artifact_pack_validates_and_preserves_quote_hashes(self) -> None:
        self.generator.validate_artifact_pack(ARTIFACT_DIR)
        capsules = _json(ARTIFACT_DIR / "evidence_capsule_drafts.json")["capsules"]
        self.assertGreaterEqual(len(capsules), 9)
        for capsule in capsules:
            self.assertEqual(capsule["quote_hash"], quote_hash(capsule["quote_text"]))

    def test_validator_rejects_false_claims_bad_hash_and_go_gate_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "pilot"
            shutil.copytree(ARTIFACT_DIR, out_dir)
            closeout = out_dir / "closeout.md"
            closeout.write_text(closeout.read_text(encoding="utf-8") + "\nPDF ingestion proven.\n", encoding="utf-8")

            with self.assertRaisesRegex(AssertionError, "forbidden closeout claim"):
                self.generator.validate_artifact_pack(out_dir)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "pilot"
            shutil.copytree(ARTIFACT_DIR, out_dir)
            capsules_path = out_dir / "evidence_capsule_drafts.json"
            payload = _json(capsules_path)
            payload["capsules"][0]["quote_hash"] = "sha256:bad"
            capsules_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

            with self.assertRaisesRegex(AssertionError, "bad quote hash"):
                self.generator.validate_artifact_pack(out_dir)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "pilot"
            shutil.copytree(ARTIFACT_DIR, out_dir)
            decisions_path = out_dir / "reviewer_decisions.json"
            decisions = _json(decisions_path)
            for decision in decisions["decisions"]:
                if decision["action"] == "accept":
                    decision["evidence_support"] = "wrong"
                    break
            decisions_path.write_text(json.dumps(decisions, ensure_ascii=False, indent=2), encoding="utf-8")

            with self.assertRaisesRegex(AssertionError, "accepted item has bad evidence support"):
                self.generator.validate_artifact_pack(out_dir)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "pilot"
            shutil.copytree(ARTIFACT_DIR, out_dir)
            items_path = out_dir / "knowledge_item_drafts.json"
            items = _json(items_path)
            for item in items["items"]:
                decision = next(d for d in _json(out_dir / "reviewer_decisions.json")["decisions"] if d["item_id"] == item["item_id"])
                if decision["action"] == "accept":
                    item["source_refs"] = []
                    break
            items_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")

            with self.assertRaisesRegex(AssertionError, "accepted item missing source refs"):
                self.generator.validate_artifact_pack(out_dir)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "pilot"
            shutil.copytree(ARTIFACT_DIR, out_dir)
            closeout = out_dir / "closeout.md"
            closeout.write_text(closeout.read_text(encoding="utf-8") + "\n- result: go_qualified\n", encoding="utf-8")

            with self.assertRaisesRegex(AssertionError, "closeout claims go_qualified"):
                self.generator.validate_artifact_pack(out_dir)
