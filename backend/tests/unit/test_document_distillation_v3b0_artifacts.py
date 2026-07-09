from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from app.skills_runtime.structured_asset_provenance import quote_hash


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "scripts" / "document_distillation_v3b0_generate_artifacts.py"
ARTIFACT_DIR = ROOT / "tasks" / "document-distillation-v3b0-pilot"


def _load_generator_module():
    spec = importlib.util.spec_from_file_location("document_distillation_v3b0_generate_artifacts", SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load {SCRIPT_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DocumentDistillationV3b0ArtifactTests(unittest.TestCase):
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

    def test_generates_temp_pack_with_required_contracts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            fixture_dir = tmp / "fixtures"
            out_dir = tmp / "pilot"

            summary = self.generator.build_all_artifacts(ROOT, fixture_dir, out_dir)

            self.assertEqual(summary["source_count"], 3)
            self.assertEqual(summary["draft_count"], 9)
            self.assertEqual(summary["item_count"], 9)
            self.assertEqual(summary["route_count"], 9)
            self.generator.validate_artifact_pack(out_dir)

            manifest = _json(out_dir / "source_manifest.json")
            profiles = _json(out_dir / "document_profiles.json")
            drafts = _json(out_dir / "distillation_drafts.json")
            items = _json(out_dir / "knowledge_item_drafts.json")
            routes = _json(out_dir / "usage_routing_report.json")
            closeout = (out_dir / "closeout.md").read_text(encoding="utf-8")

        self.assertEqual(len(manifest["sources"]), 3)
        self.assertLessEqual(sum(1 for source in manifest["sources"] if "ppi" in source["source_id"]), 1)
        self.assertTrue(all(source["contains_phi"] is False for source in manifest["sources"]))
        self.assertTrue(all(source["ingestion_coverage"] == "fixture_only_not_proven" for source in manifest["sources"]))

        self.assertTrue(all(profile["distillation_status"] == "hand_authored_contract_only" for profile in profiles["profiles"]))
        self.assertTrue(all(profile["distillation_quality"] == "not_proven_pipeline" for profile in profiles["profiles"]))
        self.assertEqual(drafts["distillation_status"], "hand_authored_contract_only")
        self.assertEqual(drafts["distillation_quality"], "not_proven_pipeline")
        self.assertFalse(drafts["distillation_pipeline_run"])

        self.assertEqual({item["review_status"] for item in items["items"]}, {"pending"})
        self.assertEqual({item["artifact_status"] for item in items["items"]}, {"draft"})
        self.assertNotIn("draft", {item["review_status"] for item in items["items"]})
        self.assertEqual(len({item["stable_item_key"] for item in items["items"]}), len(items["items"]))

        selected_lanes = {lane for route in routes["routes"] for lane in route["selected_lanes"]}
        for lane in ("validator_candidate", "structured_rag", "checklist_candidate", "gap_required_facts", "needs_human_review"):
            self.assertIn(lane, selected_lanes)
        item_by_id = {item["item_id"]: item for item in items["items"]}
        for route in routes["routes"]:
            if item_by_id[route["item_id"]]["max_execution_class"] == "support_only":
                self.assertFalse(route["hard_finding_allowed"])
            if route["hard_finding_allowed"]:
                self.assertIn("validator_candidate", route["selected_lanes"])

        self.assertIn("db_writes=false", closeout)
        self.assertIn("source_json_modified=false", closeout)
        self.assertIn("rule_assets_written=0", closeout)
        self.assertIn("not real multi-document distillation quality", closeout)
        self.assertNotIn("distillation pipeline proven", closeout.lower())

    def test_committed_artifact_pack_validates_and_preserves_quote_hashes(self) -> None:
        self.generator.validate_artifact_pack(ARTIFACT_DIR)
        capsules = _json(ARTIFACT_DIR / "evidence_capsule_drafts.json")["capsules"]
        self.assertGreaterEqual(len(capsules), 9)
        for capsule in capsules:
            self.assertEqual(capsule["quote_hash"], quote_hash(capsule["quote_text"]))

    def test_validator_rejects_false_distillation_claim_and_bad_quote_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "pilot"
            shutil.copytree(ARTIFACT_DIR, out_dir)
            closeout = out_dir / "closeout.md"
            closeout.write_text(closeout.read_text(encoding="utf-8") + "\nDistillation pipeline proven.\n", encoding="utf-8")

            with self.assertRaisesRegex(AssertionError, "distillation pipeline proven"):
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


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))
