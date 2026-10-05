import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase
from . import fixtures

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

    def test_fee_amount_summary_includes_negative_reversals(self):
        fixtures.add_same_type_nursing_reversal_case(self.enc_path)
        import patient_db
        summary = patient_db.fee_amount_summary(self._conn(), "会阴护理", by="name")
        self.assertEqual(summary["positive_amount"], 20.0)
        self.assertEqual(summary["negative_amount"], -20.0)
        self.assertEqual(summary["net_amount"], 0.0)
        self.assertEqual(summary["reversal_status"], "fully_reversed")
        self.assertEqual(summary["positive_dates"], ["2025-08-24", "2025-08-25"])

    def test_fee_amount_summary_matches_roman_and_chinese_grade_variants(self):
        fixtures.add_child_surcharge_reversal_case(self.enc_path, self.rule_path)
        import patient_db
        self.assertIn("一级护理-儿童（加收）", patient_db.item_name_variants("Ⅰ级护理-儿童（加收）"))
        summary = patient_db.fee_amount_summary(self._conn(), "Ⅰ级护理-儿童（加收）", by="name")
        self.assertEqual(summary["line_count"], 4)
        self.assertEqual(summary["positive_amount"], 24.0)
        self.assertEqual(summary["negative_amount"], -24.0)
        self.assertEqual(summary["net_amount"], 0.0)
        self.assertEqual(summary["reversal_status"], "fully_reversed")

    def test_overlap_summary_reports_same_day_overlap_and_net_amounts(self):
        fixtures.add_same_type_nursing_reversal_case(self.enc_path)
        import patient_db
        summary = patient_db.overlap_summary_for_items(self._conn(), ["会阴护理", "一级护理"])
        self.assertEqual(summary["overlap_dates"], ["2025-08-24", "2025-08-25"])
        perineal = next(item for item in summary["items"] if item["target"] == "会阴护理")
        level1 = next(item for item in summary["items"] if item["target"] == "一级护理")
        self.assertEqual(perineal["reversal_status"], "fully_reversed")
        self.assertEqual(level1["net_amount"], 126.0)
