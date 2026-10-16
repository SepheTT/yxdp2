"""DDI / compatibility / administration-constraint distillation tests for PPI.

These tests cover the 2026-05-27 distillation that expanded the catalog from 12 to 36
interacting drugs and the administration_constraints from 3 to 6 PPI subtypes by
re-scanning the 18 KB documents bound to the PPI 表格批量点评 skill.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook


PACKAGE_ROOT = (
    Path(__file__).resolve().parents[2]
    / "app"
    / "chart_platform"
    / "method_packages"
    / "ppi_table_batch_v1"
)
DATA_ROOT = (
    Path(__file__).resolve().parents[2]
    / "app"
    / "skills_runtime"
    / "prescription_review_engine"
    / "data"
    / "clinical_dictionaries"
)


def _load_rule_pack() -> dict:
    return json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))


def _make_workbook(path: Path, rows: list[list[object]]) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "PPI明细"
    sheet.append([
        "住院号",
        "患者姓名",
        "药品名称",
        "剂量",
        "频次",
        "给药途径",
        "诊断",
    ])
    for row in rows:
        sheet.append(row)
    workbook.save(path)




def _ddi_assets(finding: dict) -> list[dict]:
    return [a for a in finding["payload"]["matched_assets"] if a.get("asset_type") == "ddi_catalog_entry"]


def _evidence_candidate_with_asset_ref(finding: dict) -> dict | None:
    for cand in finding.get("_evidence_candidates", []) or []:
        ref = cand.get("structured_asset_ref")
        if isinstance(ref, dict) and ref:
            return cand
    return None


class PpiDdiCompatibilityDistillationTests(unittest.TestCase):
    # ---------------------------------------------------------------------
    # Required DDI coverage
    # ---------------------------------------------------------------------






    # ---------------------------------------------------------------------
    # Newly-added drugs (expanded coverage)
    # ---------------------------------------------------------------------




    # ---------------------------------------------------------------------
    # Administration constraints
    # ---------------------------------------------------------------------



    # ---------------------------------------------------------------------
    # Provenance / source_refs invariants
    # ---------------------------------------------------------------------
    def test_every_catalog_entry_has_source_refs(self) -> None:
        catalog = json.loads((DATA_ROOT / "ddi_catalog.json").read_text(encoding="utf-8"))
        entries = catalog.get("interacting_drugs") or []
        self.assertGreater(len(entries), 30, msg="expanded catalog must have >30 entries")
        for entry in entries:
            refs = entry.get("source_refs") or []
            self.assertTrue(refs, msg=f"{entry['drug']} has no source_refs")
            for ref in refs:
                self.assertTrue(ref.get("doc_id"), msg=f"{entry['drug']} ref missing doc_id")
                self.assertTrue(ref.get("doc_title"), msg=f"{entry['drug']} ref missing doc_title")
                self.assertTrue(ref.get("quote_text"), msg=f"{entry['drug']} ref missing quote_text")
                self.assertTrue(
                    ref.get("source_chunk_id") or ref.get("paragraph_id"),
                    msg=f"{entry['drug']} ref missing source_chunk_id and paragraph_id",
                )
                self.assertIn(
                    ref.get("source_type"),
                    {
                        "drug_label_ddi_distillation",
                        "guideline_ddi_distillation",
                        "drug_label_compatibility_distillation",
                        "guideline_compatibility_distillation",
                        "drug_label_admin_constraint_distillation",
                        "guideline_admin_constraint_distillation",
                        # back-compat for older entries that still cite either type
                        "ddi_kb_distillation",
                        "ddi_guideline_kb_distillation",
                    },
                )


    def test_catalog_entry_with_missing_source_refs_is_rejected(self) -> None:
        """Tampered entry without source_refs must not flow into matched_assets evidence."""
        from app.skills_runtime.structured_asset_provenance import matched_asset

        tampered = {"drug": "fake_drug", "severity": "high"}
        asset = matched_asset(asset_type="ddi_catalog_entry", asset_id="fake_drug", asset=tampered)
        # source_refs defaults to empty list when missing
        self.assertEqual(asset["source_refs"], [])
        from app.skills_runtime.structured_asset_provenance import evidence_candidates_from_matched_assets
        candidates = evidence_candidates_from_matched_assets([asset], rule_ref="test")
        # No source refs → no evidence candidates ⇒ runtime guardrails block the finding.
        self.assertEqual(candidates, [])

    # ---------------------------------------------------------------------
    # P1-1: per-PPI catalog scoping must not broadcast to other PPI subtypes
    # ---------------------------------------------------------------------





    # ---------------------------------------------------------------------
    # P1-2 + P1-3: finding severity propagation and multi-target aggregation
    # ---------------------------------------------------------------------


    # ---------------------------------------------------------------------
    # P1-4: external projection conclusion surfaces specific clinical action
    # ---------------------------------------------------------------------

    # ---------------------------------------------------------------------
    # Package source ↔ runtime fallback parity (regression on PR29/30 invariant)
    # ---------------------------------------------------------------------
    def test_package_source_matches_runtime_fallback(self) -> None:
        from app.skills_runtime.prescription_review_engine.facts import load_clinical_dictionaries_from_root

        package_root = PACKAGE_ROOT / "source" / "clinical_dictionaries"
        builtin_root = DATA_ROOT
        self.assertEqual(
            load_clinical_dictionaries_from_root(package_root),
            load_clinical_dictionaries_from_root(builtin_root),
        )


if __name__ == "__main__":
    unittest.main()
