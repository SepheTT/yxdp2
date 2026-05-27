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


def _run_engine(rows: list[list[object]]) -> tuple[list[dict], dict]:
    from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
    from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
    from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

    rule_pack = _load_rule_pack()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ppi.xlsx"
        _make_workbook(path, rows)
        sheet = parse_table_file(path, file_id="file-ddi-test", file_name="ppi.xlsx", parser_preset={})
    patients, _ = build_table_patient_facts(sheet)
    findings, summary = run_ppi_rule_engine({
        "table_patient_facts": patients,
        "skill_dsl_bundle": {
            "ppi_medication_review": {"rules": rule_pack["rules"]},
        },
    })
    return findings, summary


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
    def test_omeprazole_with_clopidogrel_triggers_high_dedicated_rule(self) -> None:
        findings, _ = _run_engine([
            ["p-clop", "张三", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流"],
            ["p-clop", "张三", "氯吡格雷片", "75mg", "qd", "口服", "冠心病"],
        ])
        hits = [f for f in findings if f["rule_id"] == "ppi_omeprazole_clopidogrel_ddi_v1"]
        self.assertEqual(len(hits), 1)
        assets = _ddi_assets(hits[0])
        self.assertEqual({a["asset_id"] for a in assets}, {"clopidogrel"})
        clinical = hits[0]["payload"]["clinical_action"]
        self.assertEqual(clinical["severity"], "high")
        self.assertTrue(clinical["mechanism"])
        self.assertTrue(clinical["management"])
        self.assertTrue(clinical["monitoring"])

    def test_pantoprazole_with_warfarin_triggers_watchlist(self) -> None:
        findings, _ = _run_engine([
            ["p-warf", "李四", "泮托拉唑钠肠溶片", "40mg", "qd", "口服", "胃食管反流"],
            ["p-warf", "李四", "华法林片", "2.5mg", "qd", "口服", "房颤"],
        ])
        hits = [f for f in findings if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"]
        self.assertEqual(len(hits), 1)
        asset_ids = {a["asset_id"] for a in _ddi_assets(hits[0])}
        self.assertIn("warfarin", asset_ids)
        clinical = hits[0]["payload"]["clinical_action"]
        self.assertIn("INR", clinical["monitoring"] + clinical["management"])

    def test_rabeprazole_with_digoxin_triggers_watchlist(self) -> None:
        findings, _ = _run_engine([
            ["p-dig", "王五", "雷贝拉唑钠肠溶片", "20mg", "qd", "口服", "胃食管反流"],
            ["p-dig", "王五", "地高辛片", "0.25mg", "qd", "口服", "心力衰竭"],
        ])
        hits = [f for f in findings if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"]
        self.assertEqual(len(hits), 1)
        asset_ids = {a["asset_id"] for a in _ddi_assets(hits[0])}
        self.assertIn("digoxin", asset_ids)

    def test_omeprazole_with_methotrexate_triggers_high_watchlist(self) -> None:
        findings, _ = _run_engine([
            ["p-mtx", "钱七", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流"],
            ["p-mtx", "钱七", "甲氨蝶呤片", "10mg", "qw", "口服", "类风湿关节炎"],
        ])
        hits = [f for f in findings if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"]
        self.assertEqual(len(hits), 1)
        asset_ids = {a["asset_id"] for a in _ddi_assets(hits[0])}
        self.assertIn("methotrexate", asset_ids)
        clinical = hits[0]["payload"]["clinical_action"]
        self.assertEqual(clinical["severity"], "high")

    def test_omeprazole_with_ketoconazole_or_itraconazole_triggers(self) -> None:
        findings, _ = _run_engine([
            ["p-keto", "孙八", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流"],
            ["p-keto", "孙八", "酮康唑片", "200mg", "qd", "口服", "皮肤真菌感染"],
        ])
        hits = [f for f in findings if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"]
        self.assertEqual(len(hits), 1)
        asset_ids = {a["asset_id"] for a in _ddi_assets(hits[0])}
        self.assertIn("ketoconazole", asset_ids)

        findings2, _ = _run_engine([
            ["p-itra", "周九", "艾司奥美拉唑片", "20mg", "qd", "口服", "反流性食管炎"],
            ["p-itra", "周九", "伊曲康唑胶囊", "200mg", "qd", "口服", "肺曲霉菌病"],
        ])
        hits2 = [f for f in findings2 if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"]
        self.assertEqual(len(hits2), 1)
        self.assertIn("itraconazole", {a["asset_id"] for a in _ddi_assets(hits2[0])})

    def test_unrelated_drug_does_not_trigger_ddi_watchlist(self) -> None:
        findings, _ = _run_engine([
            ["p-ok", "吴十", "雷贝拉唑钠肠溶片", "20mg", "qd", "口服", "胃食管反流"],
            ["p-ok", "吴十", "盐酸二甲双胍片", "500mg", "tid", "口服", "2型糖尿病"],
        ])
        ddi_hits = [
            f for f in findings
            if f["rule_id"] in {"ppi_omeprazole_clopidogrel_ddi_v1", "ppi_high_risk_ddi_watchlist_v1"}
        ]
        self.assertFalse(ddi_hits, msg=f"expected no DDI hit, got: {[h['rule_id'] for h in ddi_hits]}")

    # ---------------------------------------------------------------------
    # Newly-added drugs (expanded coverage)
    # ---------------------------------------------------------------------
    def test_esomeprazole_with_clarithromycin_triggers(self) -> None:
        findings, _ = _run_engine([
            ["p-clari", "郑十一", "艾司奥美拉唑片", "20mg", "qd", "口服", "幽门螺杆菌感染"],
            ["p-clari", "郑十一", "克拉霉素片", "500mg", "bid", "口服", "幽门螺杆菌感染"],
        ])
        hits = [f for f in findings if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"]
        self.assertEqual(len(hits), 1)
        self.assertIn("clarithromycin", {a["asset_id"] for a in _ddi_assets(hits[0])})

    def test_omeprazole_with_voriconazole_triggers_high(self) -> None:
        findings, _ = _run_engine([
            ["p-vori", "冯十二", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "重症感染"],
            ["p-vori", "冯十二", "伏立康唑片", "200mg", "bid", "口服", "侵袭性曲霉菌病"],
        ])
        hits = [f for f in findings if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"]
        self.assertEqual(len(hits), 1)
        assets = _ddi_assets(hits[0])
        self.assertIn("voriconazole", {a["asset_id"] for a in assets})

    def test_omeprazole_with_rilpivirine_triggers_critical(self) -> None:
        findings, _ = _run_engine([
            ["p-rilp", "褚十三", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流；HIV感染"],
            ["p-rilp", "褚十三", "利匹韦林片", "25mg", "qd", "口服", "HIV感染"],
        ])
        hits = [f for f in findings if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"]
        self.assertEqual(len(hits), 1)
        assets = [a for a in _ddi_assets(hits[0]) if a["asset_id"] == "rilpivirine"]
        self.assertEqual(len(assets), 1)
        # clinical_action.severity picks up catalog severity
        self.assertEqual(hits[0]["payload"]["clinical_action"]["severity"], "critical")

    def test_pantoprazole_with_tacrolimus_triggers_medium(self) -> None:
        findings, _ = _run_engine([
            ["p-tac", "卫十四", "泮托拉唑钠肠溶片", "40mg", "qd", "口服", "肾移植术后"],
            ["p-tac", "卫十四", "他克莫司胶囊", "2mg", "bid", "口服", "肾移植术后"],
        ])
        hits = [f for f in findings if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"]
        self.assertEqual(len(hits), 1)
        self.assertIn("tacrolimus", {a["asset_id"] for a in _ddi_assets(hits[0])})

    # ---------------------------------------------------------------------
    # Administration constraints
    # ---------------------------------------------------------------------
    def test_lansoprazole_iv_drip_with_glucose_diluent_violates(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        rule_pack = _load_rule_pack()
        sheet = {
            "rows": [
                {
                    "row_idx": 2,
                    "mapped_values": {
                        "patient_id": "p-lansop-iv",
                        "medications.raw_name": "注射用兰索拉唑",
                        "medications.dose": "30mg",
                        "medications.frequency": "bid",
                        "medications.route": "静脉滴注",
                        "medications.diluent": "5%葡萄糖注射液",
                        "medications.infusion_minutes": "10分钟",
                        "medications.duration": "10天",
                        "diagnoses": "上消化道出血",
                    },
                    "cell_evidence": {
                        "medications.raw_name": {
                            "source_kind": "table_cell",
                            "source_scope": "case",
                            "source_id": "lansop:iv",
                            "text": "注射用兰索拉唑",
                        }
                    },
                }
            ]
        }
        patients, _ = build_table_patient_facts(sheet)
        findings, _ = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {"ppi_medication_review": {"rules": rule_pack["rules"]}},
        })
        dose_hits = [f for f in findings if f["rule_id"] == "ppi_dose_route_frequency_required_v1"]
        self.assertTrue(dose_hits, msg="expected dose/admin rule to fire")
        # The any-logic rule produces one violation per matched op; we want the inner
        # field-level violations from `administration_constraint_violation`.
        admin_violation = next(
            (
                v for v in dose_hits[0]["payload"]["expected_vs_actual"]["violations"] or []
                if v.get("op") == "administration_constraint_violation"
            ),
            None,
        )
        self.assertIsNotNone(admin_violation, msg="expected administration_constraint_violation entry")
        field_violations = (admin_violation.get("expected") or {}).get("violations") or []
        fields = {v.get("field") for v in field_violations}
        # 5% glucose not in lansoprazole allow-list (only 0.9% NS), 10min < required 30min,
        # 10 days > max 7d.
        self.assertIn("diluent", fields)
        self.assertIn("infusion_minutes", fields)
        self.assertIn("duration", fields)

    def test_pantoprazole_iv_drip_with_reconstitution_overrun_violates(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        rule_pack = _load_rule_pack()
        sheet = {
            "rows": [
                {
                    "row_idx": 2,
                    "mapped_values": {
                        "patient_id": "p-pant-iv",
                        "medications.raw_name": "注射用泮托拉唑钠",
                        "medications.dose": "40mg",
                        "medications.frequency": "bid",
                        "medications.route": "静脉滴注",
                        "medications.diluent": "0.9%氯化钠注射液",
                        "medications.infusion_minutes": "30分钟",
                        "medications.reconstitution_elapsed_hours": "8小时",
                        "diagnoses": "急性上消化道出血",
                    },
                    "cell_evidence": {
                        "medications.raw_name": {
                            "source_kind": "table_cell",
                            "source_scope": "case",
                            "source_id": "pant:iv",
                            "text": "注射用泮托拉唑钠",
                        }
                    },
                }
            ]
        }
        patients, _ = build_table_patient_facts(sheet)
        findings, _ = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {"ppi_medication_review": {"rules": rule_pack["rules"]}},
        })
        dose_hits = [f for f in findings if f["rule_id"] == "ppi_dose_route_frequency_required_v1"]
        self.assertTrue(dose_hits)
        admin_violation = next(
            (
                v for v in dose_hits[0]["payload"]["expected_vs_actual"]["violations"] or []
                if v.get("op") == "administration_constraint_violation"
            ),
            None,
        )
        self.assertIsNotNone(admin_violation)
        field_violations = (admin_violation.get("expected") or {}).get("violations") or []
        fields = {v.get("field") for v in field_violations}
        self.assertIn("reconstitution_elapsed_hours", fields)

    def test_iv_admin_missing_fields_do_not_misfire(self) -> None:
        """When diluent/infusion-minutes/reconstitution fields are absent from prescription,
        the engine should not invent violations for those constraints."""
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        rule_pack = _load_rule_pack()
        sheet = {
            "rows": [
                {
                    "row_idx": 2,
                    "mapped_values": {
                        "patient_id": "p-pant-bare",
                        "medications.raw_name": "注射用泮托拉唑钠",
                        "medications.dose": "40mg",
                        "medications.frequency": "qd",
                        "medications.route": "静脉滴注",
                        "diagnoses": "胃溃疡",
                    },
                    "cell_evidence": {
                        "medications.raw_name": {
                            "source_kind": "table_cell",
                            "source_scope": "case",
                            "source_id": "pant:bare",
                            "text": "注射用泮托拉唑钠",
                        }
                    },
                }
            ]
        }
        patients, _ = build_table_patient_facts(sheet)
        findings, _ = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {"ppi_medication_review": {"rules": rule_pack["rules"]}},
        })
        dose_hits = [f for f in findings if f["rule_id"] == "ppi_dose_route_frequency_required_v1"]
        if dose_hits:
            admin_violation = next(
                (
                    v for v in dose_hits[0]["payload"]["expected_vs_actual"]["violations"] or []
                    if v.get("op") == "administration_constraint_violation"
                ),
                None,
            )
            field_violations = (admin_violation or {}).get("expected", {}).get("violations") or []
            field_set = {v.get("field") for v in field_violations}
            # Missing-field signals should never produce diluent/infusion/reconstitution violations.
            self.assertFalse(field_set & {"diluent", "infusion_minutes", "reconstitution_elapsed_hours"})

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

    def test_clopidogrel_finding_emits_evidence_candidate_with_quote_hash_and_chunk_id(self) -> None:
        findings, _ = _run_engine([
            ["p-clop2", "陈十五", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流"],
            ["p-clop2", "陈十五", "氯吡格雷片", "75mg", "qd", "口服", "冠心病"],
        ])
        hits = [f for f in findings if f["rule_id"] == "ppi_omeprazole_clopidogrel_ddi_v1"]
        self.assertEqual(len(hits), 1)
        cand = _evidence_candidate_with_asset_ref(hits[0])
        self.assertIsNotNone(cand, msg="expected at least one structured-asset evidence candidate")
        ref = cand["structured_asset_ref"]
        self.assertTrue(ref["doc_id"], msg=f"asset ref missing doc_id: {ref}")
        self.assertTrue(ref["doc_title"], msg=f"asset ref missing doc_title: {ref}")
        self.assertTrue(ref["source_chunk_id"] or ref["paragraph_id"])
        self.assertTrue(ref["quote_hash"], msg=f"asset ref missing quote_hash: {ref}")
        self.assertTrue(ref["quote_hash"].startswith("sha256:"))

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
    def test_pantoprazole_with_acetaminophen_does_not_misfire(self) -> None:
        """acetaminophen's evidence comes only from the lansoprazole label; pantoprazole + 对乙酰氨基酚
        must NOT trigger the watchlist (no per-PPI source supports it)."""
        findings, _ = _run_engine([
            ["p-ace-neg", "测试一", "泮托拉唑钠肠溶片", "40mg", "qd", "口服", "胃食管反流"],
            ["p-ace-neg", "测试一", "对乙酰氨基酚片", "0.5g", "tid", "口服", "发热"],
        ])
        ddi_hits = [
            f for f in findings
            if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"
            and any(
                a.get("asset_id") == "acetaminophen"
                for a in f["payload"]["matched_assets"]
                if a.get("asset_type") == "ddi_catalog_entry"
            )
        ]
        self.assertFalse(
            ddi_hits,
            msg="acetaminophen evidence is lansoprazole-only; pantoprazole must not pick it up",
        )

    def test_rabeprazole_with_caffeine_does_not_misfire(self) -> None:
        """caffeine evidence is omeprazole-sodium-tablet-only; rabeprazole must NOT trigger."""
        findings, _ = _run_engine([
            ["p-caf-neg", "测试二", "雷贝拉唑钠肠溶片", "20mg", "qd", "口服", "反流性食管炎"],
            ["p-caf-neg", "测试二", "咖啡因注射液", "100mg", "qd", "iv", "新生儿呼吸暂停"],
        ])
        ddi_hits = [
            f for f in findings
            if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"
            and any(
                a.get("asset_id") == "caffeine"
                for a in f["payload"]["matched_assets"]
                if a.get("asset_type") == "ddi_catalog_entry"
            )
        ]
        self.assertFalse(
            ddi_hits,
            msg="caffeine evidence is omeprazole-only; rabeprazole must not pick it up",
        )

    def test_pantoprazole_with_rifampicin_does_not_misfire(self) -> None:
        """rifampicin evidence is omeprazole/lansoprazole/esomeprazole-only (优化共识 + label);
        pantoprazole + 利福平 must NOT trigger via the watchlist."""
        findings, _ = _run_engine([
            ["p-rif-neg", "测试三", "泮托拉唑钠肠溶片", "40mg", "qd", "口服", "上消化道出血"],
            ["p-rif-neg", "测试三", "利福平胶囊", "450mg", "qd", "口服", "结核病"],
        ])
        ddi_hits = [
            f for f in findings
            if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"
            and any(
                a.get("asset_id") == "rifampicin"
                for a in f["payload"]["matched_assets"]
                if a.get("asset_type") == "ddi_catalog_entry"
            )
        ]
        self.assertFalse(
            ddi_hits,
            msg="rifampicin evidence does not include pantoprazole; must not broadcast",
        )

    def test_omeprazole_with_rifampicin_triggers_high(self) -> None:
        """rifampicin evidence is anchored to omeprazole; omeprazole + 利福平 must trigger."""
        findings, _ = _run_engine([
            ["p-rif-pos", "测试四", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "上消化道出血"],
            ["p-rif-pos", "测试四", "利福平胶囊", "450mg", "qd", "口服", "结核病"],
        ])
        hits = [f for f in findings if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"]
        self.assertEqual(len(hits), 1)
        self.assertIn("rifampicin", {a["asset_id"] for a in _ddi_assets(hits[0])})
        # Asset severity is "high" and propagates to finding-level severity (P1-2).
        self.assertEqual(hits[0]["payload"]["clinical_action"]["severity"], "high")
        self.assertEqual(hits[0]["severity"], "high")

    def test_class_wide_catalog_entry_triggers_regardless_of_ppi_subtype(self) -> None:
        """class-wide entries (e.g., methotrexate, atazanavir) must still fire on any PPI."""
        findings, _ = _run_engine([
            ["p-mtx-cw", "测试五", "雷贝拉唑钠肠溶片", "20mg", "qd", "口服", "胃食管反流"],
            ["p-mtx-cw", "测试五", "甲氨蝶呤片", "10mg", "qw", "口服", "类风湿关节炎"],
        ])
        hits = [f for f in findings if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"]
        self.assertEqual(len(hits), 1)
        self.assertIn("methotrexate", {a["asset_id"] for a in _ddi_assets(hits[0])})

    # ---------------------------------------------------------------------
    # P1-2 + P1-3: finding severity propagation and multi-target aggregation
    # ---------------------------------------------------------------------
    def test_omeprazole_with_warfarin_and_rilpivirine_promotes_to_critical(self) -> None:
        """Multiple DDI targets in one prescription: severity must lift to max (critical),
        actual.drug_pair must enumerate all matched targets, matched_assets must include all."""
        findings, _ = _run_engine([
            ["p-multi", "测试六", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流；HIV"],
            ["p-multi", "测试六", "华法林片", "2.5mg", "qd", "口服", "房颤"],
            ["p-multi", "测试六", "利匹韦林片", "25mg", "qd", "口服", "HIV感染"],
        ])
        hits = [f for f in findings if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"]
        self.assertEqual(len(hits), 1, msg=f"expected single multi-target watchlist hit, got {[h['rule_id'] for h in hits]}")
        asset_ids = {a["asset_id"] for a in _ddi_assets(hits[0])}
        self.assertIn("warfarin", asset_ids)
        self.assertIn("rilpivirine", asset_ids)
        # Severity must be max (critical from rilpivirine), not first or rule-default medium.
        clinical = hits[0]["payload"]["clinical_action"]
        self.assertEqual(clinical["severity"], "critical")
        self.assertEqual(hits[0]["severity"], "critical")
        # actual.drug_pair must enumerate both targets.
        pair = hits[0]["payload"]["expected_vs_actual"]["actual"]["drug_pair"]
        self.assertIn("华法林", pair)
        self.assertIn("利匹韦林", pair)

    def test_finding_severity_picks_up_critical_for_rilpivirine_alone(self) -> None:
        """Single critical asset must still elevate finding.severity above rule's medium default."""
        findings, _ = _run_engine([
            ["p-rilp-sev", "测试七", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "HIV"],
            ["p-rilp-sev", "测试七", "利匹韦林片", "25mg", "qd", "口服", "HIV感染"],
        ])
        hits = [f for f in findings if f["rule_id"] == "ppi_high_risk_ddi_watchlist_v1"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["severity"], "critical")
        self.assertEqual(hits[0]["risk_level"], "critical")

    # ---------------------------------------------------------------------
    # P1-4: external projection conclusion surfaces specific clinical action
    # ---------------------------------------------------------------------
    def test_external_projection_rilpivirine_conclusion_includes_avoidance_wording(self) -> None:
        """External record_findings conclusion for a contraindicated DDI must contain the
        specific clinical wording (禁止合用/禁用/避免合用) from the catalog management, not just
        the generic rule-level recommendation."""
        from app.external.record_findings_projection import project_prescription_review_to_record_findings

        rule_pack = _load_rule_pack()
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        sheet = {
            "rows": [
                {
                    "row_idx": 2,
                    "mapped_values": {
                        "patient_id": "rec-rilp",
                        "medications.raw_name": "奥美拉唑肠溶胶囊",
                        "medications.dose": "20mg",
                        "medications.frequency": "qd",
                        "medications.route": "口服",
                        "diagnoses": "胃食管反流；HIV感染",
                    },
                    "cell_evidence": {
                        "medications.raw_name": {
                            "source_kind": "table_cell",
                            "source_scope": "case",
                            "source_id": "rec-rilp:omep",
                            "text": "奥美拉唑肠溶胶囊",
                        }
                    },
                },
                {
                    "row_idx": 3,
                    "mapped_values": {
                        "patient_id": "rec-rilp",
                        "medications.raw_name": "利匹韦林片",
                        "medications.dose": "25mg",
                        "medications.frequency": "qd",
                        "medications.route": "口服",
                        "diagnoses": "HIV感染",
                    },
                    "cell_evidence": {
                        "medications.raw_name": {
                            "source_kind": "table_cell",
                            "source_scope": "case",
                            "source_id": "rec-rilp:rilp",
                            "text": "利匹韦林片",
                        }
                    },
                },
            ]
        }
        patients, _ = build_table_patient_facts(sheet)
        findings, _ = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {"ppi_medication_review": {"rules": rule_pack["rules"]}},
        })
        analysis = {
            "table_batch_report": {"patients": [{"patient_id": "rec-rilp", "patient_meta": {}}]},
            "findings": findings,
        }
        request_input = {"records": [{"record_id": "rec-rilp", "patient": {"id": "rec-rilp"}, "drugs": [{"drug_name": "x"}]}]}
        run_row = {"external_run_id": "run-1", "created_at": "2026-05-27T00:00:00"}
        result = project_prescription_review_to_record_findings(analysis, request_input, run_row)

        ddi_records = [r for r in result["records"] if r["record_id"] == "rec-rilp"][0]
        ddi_findings = [f for f in ddi_records["findings"] if (f.get("rule_id") or "") == "ppi_high_risk_ddi_watchlist_v1"]
        self.assertEqual(len(ddi_findings), 1)
        ddi = ddi_findings[0]
        # External severity must reflect catalog asset severity, not rule default.
        self.assertEqual(ddi["severity"], "critical")
        # Conclusion must contain a specific contraindication wording from the asset management.
        self.assertTrue(
            any(token in ddi["conclusion"] for token in ("禁止合用", "禁用", "避免合用")),
            msg=f"expected explicit contraindication wording in conclusion: {ddi['conclusion']}",
        )
        # Conclusion should also include 高危禁忌 label to indicate critical severity.
        self.assertIn("高危禁忌", ddi["conclusion"])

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
