"""A5 Phase 1: ingest parsing + de-identification (synthetic rows, NO real PHI).

Verifies the pure parse: 序号-grouping (patient row + drug rows), column → input
contract mapping, direct-identifier drop (患者ID/处方号/医生工号/姓名), PPI filter,
and that the corpus record / mapping never carry an identifier value.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

# scripts/a5 is not on the normal backend path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "a5"))
import ingest  # noqa: E402


def _row(seq="", date="", rx_no="", pid="", sex="", age="", dept="", doc="", dx="",
         drug="", abx="", spec="", qty="", pkg="", dose="", freq="", route="", amt=""):
    return [seq, date, rx_no, pid, sex, age, dept, doc, dx,
            drug, abx, spec, qty, pkg, dose, freq, route, amt]


# presc 1: PPI (雷贝拉唑) + a non-PPI drug row; presc 2: non-PPI only (匹维溴铵)
ROWS = [
    _row(seq="1", rx_no="RX111", pid="c0983814", sex="女", age="27岁", dept="消化内科门诊",
         doc="001409", dx="食管炎", drug="(集采)雷贝拉唑钠肠溶片(10mg)", spec="10mg*28",
         dose="10.0 mg", freq="qd", route="口服(口服)", amt="7.18"),
    _row(drug="(集采)康复新液(120ml)", spec="120ml", dose="10.0 ml", freq="tid", route="口服(口服)", amt="8.64"),
    _row(seq="2", rx_no="RX222", pid="c0984270", sex="男", age="22岁", dept="消化内科门诊",
         doc="000825", dx="腹痛", drug="匹维溴铵片(得舒特)", spec="50mg*15",
         dose="50.0 mg", freq="tid", route="口服(口服)", amt="25.31"),
]


class TestA5Ingest(unittest.TestCase):
    def setUp(self):
        self.all = ingest.parse_rows(ROWS)
        self.ppi = ingest.filter_ppi(self.all)

    def test_grouping(self):
        self.assertEqual(len(self.all), 2)                       # two prescriptions
        self.assertEqual(len(self.all[0]["drugs"]), 2)           # presc1: PPI + 康复新液
        self.assertEqual(len(self.all[1]["drugs"]), 1)           # presc2: 匹维溴铵

    def test_ppi_filter_drops_non_ppi_prescription(self):
        self.assertEqual(len(self.ppi), 1)
        self.assertEqual(self.ppi[0]["record_id"], "a5_0001")

    def test_record_id_synthetic_not_prescription_no(self):
        for r in self.all:
            self.assertTrue(r["record_id"].startswith("a5_"))
            self.assertNotIn("RX", r["record_id"])

    def test_patient_block_clinical_fields_only(self):
        p = self.ppi[0]["patient"]
        self.assertEqual(set(p.keys()), {"sex", "age", "department", "diagnosis"})
        self.assertEqual(p["sex"], "女")
        self.assertEqual(p["diagnosis"], "食管炎")

    def test_corpus_record_carries_no_identifier(self):
        blob = json.dumps(ingest.to_corpus_record(self.ppi[0]), ensure_ascii=False)
        for ident in ("c0983814", "RX111", "001409"):   # patient_id / 处方号 / 医生工号
            self.assertNotIn(ident, blob)
        self.assertNotIn("_seq", blob)                   # internal seq stripped

    def test_drug_mapped_to_contract_keys(self):
        d = self.ppi[0]["drugs"][0]
        self.assertEqual(set(d.keys()), {"drug_name", "spec", "dose", "frequency", "route"})
        self.assertIn("雷贝拉唑", d["drug_name"])

    def test_mapping_keyed_on_seq_not_prescription_no(self):
        # the local mapping uses xlsx 序号, never 处方号
        self.assertEqual(self.ppi[0]["_seq"], "1")


if __name__ == "__main__":
    unittest.main()
