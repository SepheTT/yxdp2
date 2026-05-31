import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase

class TestPatientDb(SkillTestCase):
    def _conn(self):
        import appeal_utils as au
        return au.open_ro(self.enc_path)

    def test_demographics(self):
        import patient_db
        d = patient_db.get_demographics(self._conn())
        self.assertEqual(d["gender"], "男")
        self.assertEqual(d["age"], 40)

    def test_billed_items_dedup(self):
        import patient_db
        codes = [it["mi_code"] for it in patient_db.iter_billed_items(self._conn())]
        self.assertEqual(sorted(codes), ["A-CHILD", "C-CLIN", "G-FEM", "P-MULTI", "P-OK", "P-OVER", "R-DUP", "S-ADDON"])  # R-DUP 去重为一项

    def test_daily_count_is_fee_lines(self):
        import patient_db
        self.assertEqual(patient_db.daily_count(self._conn(), "R-DUP")["2026-03-29"], 3)

    def test_over_limit_lines(self):
        import patient_db
        over = patient_db.over_limit_lines(self._conn(), "P-OVER", 240.0)
        self.assertEqual(len(over), 1)
        self.assertEqual(over[0]["unit_price"], 300.0)
        self.assertEqual(patient_db.over_limit_lines(self._conn(), "P-OK", 240.0), [])  # 240==240 不超

    def test_demographic_evidence_falls_back_to_structured_patient_row(self):
        import patient_db
        records = patient_db.demographic_evidence_records(self._conn())
        self.assertEqual(records[0]["evidence_type"], "structured_patient_demographics")
        self.assertIn("患者年龄：40岁", records[0]["excerpt"])
