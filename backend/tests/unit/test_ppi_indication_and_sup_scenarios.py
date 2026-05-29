"""Conditional indications, SUP risk weighting, and negative-boundary scenarios.

These tests pin the 2026-05-27 refactor that:
* makes ``_structured_patient_tags`` weight-aware so a single minor SRMD risk factor
  (e.g. 地塞米松 alone) no longer broadcasts the ``stress_ulcer_prophylaxis`` indication;
* adds the ``chemo_induced_gi_support`` conditional indication (requires BOTH a
  chemotherapy keyword AND a GI pathology / symptom keyword);
* records every indication tag decision (positive / conditional / negative_blocked)
  on ``patient.indication_decisions`` and the engine summary for audit;
* surfaces the ``chemo_routine_prophylaxis_not_recommended`` negative boundary inside
  the ``ppi_indication_required_v1`` finding's expected_vs_actual when the rule fires
  for a chemotherapy prescription without supporting indications.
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


def _load_rule_pack() -> dict:
    return json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))


def _make_workbook(path: Path, rows: list[list[object]]) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "PPI明细"
    sheet.append([
        "住院号", "患者姓名", "年龄", "药品名称", "剂量", "频次", "给药途径", "诊断",
    ])
    for row in rows:
        sheet.append(row)
    workbook.save(path)


def _run_engine(rows: list[list[object]]) -> tuple[list[dict], dict, list[dict]]:
    from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
    from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
    from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

    rule_pack = _load_rule_pack()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ppi.xlsx"
        _make_workbook(path, rows)
        sheet = parse_table_file(path, file_id="file-ind", file_name="ppi.xlsx", parser_preset={})
    patients, _ = build_table_patient_facts(sheet)
    findings, summary = run_ppi_rule_engine({
        "table_patient_facts": patients,
        "skill_dsl_bundle": {
            "ppi_medication_review": {"rules": rule_pack["rules"]},
        },
    })
    return findings, summary, patients


def _patient_tags(patient: dict) -> set[str]:
    return set(patient.get("indication_tags") or [])


def _decision_tags(patient: dict, kind: str | None = None) -> list[dict]:
    decisions = patient.get("indication_decisions") or []
    if kind is None:
        return list(decisions)
    return [d for d in decisions if d.get("kind") == kind]


def _ppi_indication_finding(findings: list[dict]) -> dict | None:
    for f in findings:
        if f.get("rule_id") == "ppi_indication_required_v1":
            return f
    return None


class PpiIndicationAndSupScenariosTests(unittest.TestCase):
    # =====================================================================
    # A. Positive support
    # =====================================================================
    def test_chemo_with_gi_injury_satisfies_conditional_indication(self) -> None:
        """肿瘤 + 化疗 + 糖皮质激素 + 胃黏膜损伤 + PPI: PPI-IND-001 does NOT fire.

        The conditional indication ``chemo_induced_gi_support`` must be added with
        source_refs traceable to PPI 2020 §4.6.1.
        """
        findings, _, patients = _run_engine([
            ["p-chemo-gi", "测试甲", "60岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "肺癌化疗；化疗药引起急性胃黏膜损伤"],
            ["p-chemo-gi", "测试甲", "60岁", "地塞米松片", "10mg", "qd", "口服", "肺癌化疗"],
        ])
        # Rule must NOT fire because chemo + GI injury is a guideline-supported scenario.
        self.assertIsNone(_ppi_indication_finding(findings), msg="conditional indication should suppress PPI-IND-001")

        patient = patients[0]
        self.assertIn("chemo_induced_gi_support", _patient_tags(patient))
        conditional_decisions = _decision_tags(patient, "conditional")
        self.assertTrue(conditional_decisions, msg="expected at least one conditional decision")
        chemo_decision = next(
            (d for d in conditional_decisions if d.get("tag") == "chemo_induced_gi_support"),
            None,
        )
        self.assertIsNotNone(chemo_decision)
        # Provenance: must reference PPI 2020 临床应用指导原则 chunk 9 (§4.6.1)
        refs = chemo_decision.get("source_refs") or []
        self.assertTrue(refs, msg="conditional decision must carry source_refs")
        self.assertEqual(refs[0]["doc_id"], "0c2dcfaf-9aa3-4ae3-b41e-6496aa33a599")
        self.assertIn("4.6.1", refs[0]["quote_text"])

    def test_chemo_with_srmd_two_minor_factors_satisfies_sup(self) -> None:
        """肿瘤 + 化疗 + (糖皮质激素 + NSAID) + PPI: SUP tag fires via 2 minor factors."""
        findings, _, patients = _run_engine([
            ["p-chemo-srmd", "测试乙", "62岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃癌化疗"],
            ["p-chemo-srmd", "测试乙", "62岁", "地塞米松片", "10mg", "qd", "口服", "化疗预处理；大剂量糖皮质激素"],
            ["p-chemo-srmd", "测试乙", "62岁", "塞来昔布胶囊", "200mg", "qd", "口服", "癌痛；NSAID 镇痛"],
        ])
        patient = patients[0]
        self.assertIn("stress_ulcer_prophylaxis", _patient_tags(patient))
        # PPI indication rule should not fire.
        self.assertIsNone(_ppi_indication_finding(findings))
        sup_positive = [
            d
            for d in _decision_tags(patient, "positive")
            if d.get("tag") == "stress_ulcer_prophylaxis" and d.get("source") == "sup_risk_factors"
        ]
        self.assertTrue(sup_positive)
        decision = sup_positive[0]
        self.assertEqual(decision["trigger"], "two_or_more_minor")
        factor_ids = {item.get("factor_id") for item in decision.get("matched_factors") or []}
        self.assertEqual(factor_ids, {"high_dose_steroid", "nsaid_exposure"})

    # =====================================================================
    # B. Negative boundary
    # =====================================================================
    def test_chemo_without_gi_injury_or_srmd_fires_with_negative_boundary(self) -> None:
        """化疗 + 地塞米松 + PPI without GI injury → PPI-IND-001 fires AND payload
        includes the chemo_routine_prophylaxis_not_recommended boundary."""
        findings, _, patients = _run_engine([
            ["p-chemo-bare", "测试丙", "55岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "肺癌化疗"],
            ["p-chemo-bare", "测试丙", "55岁", "地塞米松片", "10mg", "qd", "口服", "化疗预处理"],
        ])
        finding = _ppi_indication_finding(findings)
        self.assertIsNotNone(finding, msg="PPI-IND-001 must fire for chemo without supporting indication")
        actual = finding["payload"]["expected_vs_actual"]["actual"]
        decisions = actual.get("indication_decisions") or []
        boundary_decisions = [d for d in decisions if d.get("kind") == "negative_blocked"]
        boundary_ids = {d.get("boundary_id") for d in boundary_decisions}
        self.assertIn("chemo_routine_prophylaxis_not_recommended", boundary_ids)
        reason = finding["payload"]["expected_vs_actual"]["reason"]
        self.assertIn("常规化疗前预防", reason + "".join(part.get("notes", "") for part in boundary_decisions))

        patient = patients[0]
        # The 2020 guideline negative boundary doesn't add any indication tag.
        self.assertNotIn("stress_ulcer_prophylaxis", _patient_tags(patient))
        self.assertNotIn("chemo_induced_gi_support", _patient_tags(patient))

    def test_pneumonia_with_dexamethasone_does_not_silently_pass(self) -> None:
        """肺炎 + 地塞米松 alone must NOT satisfy any PPI indication.

        Steroid-only is a single minor SRMD factor; PPI-IND-001 must fire.
        """
        findings, _, patients = _run_engine([
            ["p-pneu", "测试丁", "70岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "重症肺炎；化脓性肺炎"],
            ["p-pneu", "测试丁", "70岁", "地塞米松片", "10mg", "qd", "口服", "肺炎抗炎"],
        ])
        finding = _ppi_indication_finding(findings)
        self.assertIsNotNone(finding, msg="steroid-alone must NOT silently satisfy SUP indication")
        patient = patients[0]
        self.assertNotIn("stress_ulcer_prophylaxis", _patient_tags(patient))
        # Single minor decision present (informational), not the SUP positive decision.
        single_minor_decisions = [
            d
            for d in patient.get("indication_decisions") or []
            if d.get("kind") == "informational" and d.get("trigger") == "single_minor_not_eligible"
        ]
        self.assertTrue(single_minor_decisions)

    def test_chemo_with_explicit_routine_prophylaxis_phrase_still_fires(self) -> None:
        """Even when 'chemo + 预防' phrasing appears, without GI injury / SRMD risk the
        rule must fire (regression for over-keyword-generalization)."""
        findings, _, _ = _run_engine([
            ["p-chemo-pro", "测试戊", "58岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "肺癌化疗预防性使用 PPI"],
        ])
        self.assertIsNotNone(_ppi_indication_finding(findings))

    # =====================================================================
    # C. SUP risk weighting
    # =====================================================================
    def test_single_major_sup_factor_triggers_indication(self) -> None:
        """单条 major (机械通气>48h) 即可触发 SUP indication."""
        findings, _, patients = _run_engine([
            ["p-major", "测试己", "50岁", "雷贝拉唑钠肠溶片", "20mg", "qd", "口服", "机械通气超过48h；ICU"],
        ])
        patient = patients[0]
        self.assertIn("stress_ulcer_prophylaxis", _patient_tags(patient))
        self.assertIsNone(_ppi_indication_finding(findings))
        sup_decisions = [
            d
            for d in _decision_tags(patient, "positive")
            if d.get("tag") == "stress_ulcer_prophylaxis" and d.get("source") == "sup_risk_factors"
        ]
        self.assertTrue(sup_decisions)
        self.assertEqual(sup_decisions[0]["trigger"], "major_factor")

    def test_two_minor_sup_factors_trigger_indication(self) -> None:
        """糖皮质激素 + 抗凝（华法林）两个不同 minor 因子组合可触发 SUP."""
        findings, _, patients = _run_engine([
            ["p-two-minor", "测试庚", "60岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "肺癌化疗"],
            ["p-two-minor", "测试庚", "60岁", "地塞米松片", "10mg", "qd", "口服", "化疗预处理"],
            ["p-two-minor", "测试庚", "60岁", "华法林片", "2.5mg", "qd", "口服", "房颤抗凝"],
        ])
        patient = patients[0]
        self.assertIn("stress_ulcer_prophylaxis", _patient_tags(patient))
        self.assertIsNone(_ppi_indication_finding(findings))
        sup_decisions = [
            d
            for d in _decision_tags(patient, "positive")
            if d.get("tag") == "stress_ulcer_prophylaxis" and d.get("source") == "sup_risk_factors"
        ]
        self.assertTrue(sup_decisions)
        factor_ids = {item.get("factor_id") for item in sup_decisions[0].get("matched_factors") or []}
        self.assertEqual(factor_ids, {"high_dose_steroid", "anticoagulant_or_antiplatelet"})

    def test_single_minor_sup_factor_does_not_trigger(self) -> None:
        """糖皮质激素 alone (single minor_contextual) MUST NOT trigger SUP."""
        findings, _, patients = _run_engine([
            ["p-single-minor", "测试辛", "55岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "支气管哮喘"],
            ["p-single-minor", "测试辛", "55岁", "地塞米松片", "10mg", "qd", "口服", "支气管哮喘抗炎"],
        ])
        patient = patients[0]
        self.assertNotIn("stress_ulcer_prophylaxis", _patient_tags(patient))
        # Informational decision recorded but rule fires.
        self.assertIsNotNone(_ppi_indication_finding(findings))
        single_minor = [
            d
            for d in patient.get("indication_decisions") or []
            if d.get("trigger") == "single_minor_not_eligible"
        ]
        self.assertTrue(single_minor)
        factor_ids = {item.get("factor_id") for item in single_minor[0].get("matched_factors") or []}
        self.assertEqual(factor_ids, {"high_dose_steroid"})

    # =====================================================================
    # D. Existing positive-path regressions
    # =====================================================================
    def test_classic_gerd_diagnosis_still_satisfies_indication(self) -> None:
        findings, _, patients = _run_engine([
            ["p-gerd-reg", "测试壬", "40岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流病；反流性食管炎"],
        ])
        self.assertIsNone(_ppi_indication_finding(findings))
        self.assertIn("GERD", _patient_tags(patients[0]))

    def test_chronic_gastritis_with_heartburn_still_requires_indication_review(self) -> None:
        """慢性胃炎 + 烧心: 烧心只能作为症状线索，不能单独放行 PPI 适应证。"""
        findings, _, patients = _run_engine([
            ["p-gastritis-heartburn", "症状线索", "30岁", "注射用泮托拉唑钠", "40mg", "qd", "静脉滴注", "慢性胃炎伴烧心"],
        ])
        finding = _ppi_indication_finding(findings)
        self.assertIsNotNone(finding)
        patient = patients[0]
        self.assertIn("symptomatic_gerd", _patient_tags(patient))
        actual = finding["payload"]["expected_vs_actual"]["actual"]
        self.assertEqual(actual["supporting_indication_tags"], [])
        self.assertEqual(actual["symptom_only_indication_tags"], ["symptomatic_gerd"])
        self.assertIn("症状线索", finding["payload"]["expected_vs_actual"]["reason"])
        self.assertIn("慢性胃炎伴烧心", finding["payload"]["expected_vs_actual"]["reason"])

    def test_antithrombotic_combo_still_triggers_gastroprotection_tag(self) -> None:
        findings, _, patients = _run_engine([
            ["p-anti", "测试癸", "75岁", "泮托拉唑钠肠溶片", "40mg", "qd", "口服", "冠心病双联抗血小板"],
            ["p-anti", "测试癸", "75岁", "阿司匹林肠溶片", "100mg", "qd", "口服", "冠心病抗血小板"],
            ["p-anti", "测试癸", "75岁", "氯吡格雷片", "75mg", "qd", "口服", "冠心病抗血小板"],
        ])
        patient = patients[0]
        self.assertIn("antithrombotic_gastroprotection", _patient_tags(patient))
        self.assertIsNone(_ppi_indication_finding(findings))

    # =====================================================================
    # E. Output / provenance contract
    # =====================================================================
    def test_engine_summary_carries_indication_decisions(self) -> None:
        """Internal summary must expose patient-level indication_decisions for audit."""
        _, summary, _ = _run_engine([
            ["p-summary", "测试日", "60岁", "雷贝拉唑钠肠溶片", "20mg", "qd", "口服", "机械通气超过48h"],
        ])
        self.assertEqual(summary["patient_count"], 1)
        summary_patient = summary["patients"][0]
        self.assertIn("indication_decisions", summary_patient)
        decisions = summary_patient["indication_decisions"]
        sup_decisions = [d for d in decisions if d.get("tag") == "stress_ulcer_prophylaxis"]
        self.assertTrue(sup_decisions)
        refs = sup_decisions[0].get("source_refs") or []
        self.assertTrue(refs)
        self.assertEqual(refs[0]["doc_id"], "0c2dcfaf-9aa3-4ae3-b41e-6496aa33a599")

    def test_indication_concepts_no_longer_broadcasts_corticosteroid(self) -> None:
        """Removing 糖皮质激素/抗凝/抗血小板/抗栓 from nsaid_gastroprotection concept keywords:
        a corticosteroid-only diagnosis must NOT inflate any concept tag."""
        from app.skills_runtime.prescription_review_engine.facts import indication_tags

        tags = indication_tags("肺炎", "地塞米松片")
        # Tag space must NOT include nsaid_gastroprotection nor stress_ulcer_prophylaxis
        # from concept keyword matching alone.
        self.assertNotIn("nsaid_gastroprotection", tags)
        self.assertNotIn("stress_ulcer_prophylaxis", tags)

    def test_indication_concept_sup_keyword_no_longer_matches_risk_factor_word(self) -> None:
        """SUP concept keyword list cleanup: 机械通气/ICU 等风险因素词不再让 stress_ulcer_prophylaxis
        通过 indication_concepts 直接命中。SUP tag 必须经 sup_risk_factors weight 逻辑产生。"""
        from app.skills_runtime.prescription_review_engine.facts import indication_tags

        # indication_tags only consults indication_concepts.keywords.
        tags = indication_tags("机械通气超过48h", "雷贝拉唑")
        self.assertNotIn("stress_ulcer_prophylaxis", tags)

    # =====================================================================
    # F. Route-gated negative boundaries (post-review hotfix)
    # =====================================================================
    def test_oral_ppi_single_minor_does_not_fire_iv_boundary(self) -> None:
        """口服 PPI + 单条 minor (糖皮质激素 only) MUST NOT trigger the IV-PPI boundary.

        Reviewer complaint: previously the boundary 'single_minor_sup_risk_iv_ppi_not_recommended'
        was emitted for purely oral PPI prescriptions because route was ignored. The boundary
        now carries a medication_route_any signal so it only fires when at least one PPI in
        the prescription has route_normalized in {iv, iv_drip, intravenous}.
        """
        _, _, patients = _run_engine([
            ["p-oral-single-minor", "口服阴性", "55岁", "泮托拉唑钠肠溶片", "40mg", "qd", "口服", "肺炎"],
            ["p-oral-single-minor", "口服阴性", "55岁", "地塞米松片", "10mg", "qd", "口服", "肺炎"],
        ])
        patient = patients[0]
        iv_boundary = [
            d
            for d in patient.get("indication_decisions") or []
            if d.get("boundary_id") == "single_minor_sup_risk_iv_ppi_not_recommended"
        ]
        self.assertFalse(
            iv_boundary,
            msg=f"oral PPI must not trigger the IV-PPI single-minor boundary; got {iv_boundary}",
        )

    def test_iv_ppi_single_minor_fires_iv_boundary(self) -> None:
        """静脉 PPI + 单条 minor (糖皮质激素) MUST trigger the IV-PPI boundary."""
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        rule_pack = _load_rule_pack()
        sheet = {
            "rows": [
                {
                    "row_idx": 2,
                    "mapped_values": {
                        "patient_id": "p-iv-single-minor",
                        "medications.raw_name": "注射用泮托拉唑钠",
                        "medications.dose": "40mg",
                        "medications.frequency": "qd",
                        "medications.route": "静脉滴注",
                        "diagnoses": "肺炎",
                    },
                    "cell_evidence": {
                        "medications.raw_name": {
                            "source_kind": "table_cell",
                            "source_scope": "case",
                            "source_id": "iv:p1",
                            "text": "注射用泮托拉唑钠",
                        }
                    },
                },
                {
                    "row_idx": 3,
                    "mapped_values": {
                        "patient_id": "p-iv-single-minor",
                        "medications.raw_name": "地塞米松片",
                        "medications.dose": "10mg",
                        "medications.frequency": "qd",
                        "medications.route": "口服",
                        "diagnoses": "肺炎",
                    },
                    "cell_evidence": {
                        "medications.raw_name": {
                            "source_kind": "table_cell",
                            "source_scope": "case",
                            "source_id": "iv:steroid",
                            "text": "地塞米松片",
                        }
                    },
                },
            ]
        }
        patients, _ = build_table_patient_facts(sheet)
        # Run the engine through the standard wiring so its summary path is exercised.
        findings, summary = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {"ppi_medication_review": {"rules": rule_pack["rules"]}},
        })
        del findings, summary  # not asserted here; boundary is recorded on patient decisions
        iv_boundary = [
            d
            for d in patients[0].get("indication_decisions") or []
            if d.get("boundary_id") == "single_minor_sup_risk_iv_ppi_not_recommended"
        ]
        self.assertEqual(
            len(iv_boundary),
            1,
            msg=f"IV PPI + single-minor MUST fire the boundary exactly once; got {iv_boundary}",
        )

    # =====================================================================
    # G. Source-ref normalization (quote_hash + retrieval_score)
    # =====================================================================
    def test_indication_decision_source_refs_carry_quote_hash_and_retrieval_score(self) -> None:
        """Every source_ref attached to an indication decision must carry quote_hash
        (computed via structured_asset_provenance.quote_hash) plus retrieval_score
        when the raw entry provides one. Without this, downstream audit cannot trace
        each tag back to a hashed guideline passage."""
        _, _, patients = _run_engine([
            ["p-prov", "证据测试", "60岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "肺癌化疗；化疗药引起急性胃黏膜损伤"],
        ])
        patient = patients[0]
        decisions = patient.get("indication_decisions") or []
        # Check the conditional decision picked up provenance.
        conditional = next(
            (d for d in decisions if d.get("source") == "conditional_indications"),
            None,
        )
        self.assertIsNotNone(conditional, msg="expected a conditional_indications decision")
        refs = conditional.get("source_refs") or []
        self.assertTrue(refs, msg="conditional decision must carry source_refs")
        for ref in refs:
            self.assertTrue(ref.get("quote_hash", "").startswith("sha256:"),
                            msg=f"quote_hash missing/malformed on conditional decision: {ref}")
            # retrieval_score is preserved through normalization when present in raw JSON.
            self.assertIn("retrieval_score", ref,
                          msg=f"retrieval_score must be preserved on normalized ref: {ref}")
            self.assertGreater(float(ref["retrieval_score"]), 0.0)
            self.assertTrue(ref.get("doc_id"))
            self.assertTrue(ref.get("source_chunk_id"))

    def test_negative_boundary_source_refs_carry_quote_hash(self) -> None:
        """Negative-boundary decisions must surface normalized source_refs the same way
        positive/conditional decisions do."""
        _, _, patients = _run_engine([
            ["p-neg-prov", "负向证据", "60岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "肺癌化疗"],
        ])
        decisions = patients[0].get("indication_decisions") or []
        negative = [d for d in decisions if d.get("source") == "negative_boundaries"]
        self.assertTrue(negative, msg="negative_blocked decision should fire for chemo-without-support")
        for decision in negative:
            for ref in decision.get("source_refs") or []:
                self.assertTrue(ref.get("quote_hash", "").startswith("sha256:"),
                                msg=f"negative boundary ref missing quote_hash: {ref}")
                self.assertTrue(ref.get("source_chunk_id") or ref.get("paragraph_id"))


if __name__ == "__main__":
    unittest.main()
