"""Small hand-built cases for the deterministic M4 scorer."""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


SCORER = Path(__file__).resolve().parents[3] / "tasks/patient-record-platform/evaluation/score_m4.py"
SPEC = importlib.util.spec_from_file_location("score_m4", SCORER)
m4 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m4)


def gold(index, dimension="lab_result", page=1, **fields):
    entry = {"dimension": dimension, "fields": fields, "certainty": "clear"}
    return {"page": page, "dimension": dimension, "fields": fields,
            "entry": entry, "source_index": [page, index]}


def system(index, dimension="lab_result", page=1, quality="confirmed", **fields):
    entry = {"dimension": dimension, "fields": fields, "quality": quality,
             "sources": [{"page_no": page}], "fact_id": f"fact-{index}"}
    return {"page": page, "dimension": dimension, "fields": fields,
            "entry": entry, "source_index": index, "fact_id": f"fact-{index}"}


class ScoreM4Tests(unittest.TestCase):
    def test_normalize_and_long_text(self):
        self.assertEqual(m4.normalize("Ａ  1\n２"), "A12")
        self.assertTrue(m4.field_equal("dose", " 1 ｍｇ ", "1mg"))
        self.assertFalse(m4.field_equal("dose", "1.0mg", "1mg"))
        self.assertTrue(m4.long_text_equal("abcdefghij", "xxabcdefghyy"))
        self.assertFalse(m4.long_text_equal("abcdefghij", "abcdefg---"))

    def test_exact_first_then_containment_and_one_to_one(self):
        gs = [gold(0, name="血红蛋白", result="102"), gold(1, name="★血红蛋白", result="102")]
        ss = [system(0, name="★血红蛋白", result="102"), system(1, name="血红蛋白", result="102")]
        self.assertEqual(m4.align(gs, ss)[0], [(0, 1, "exact"), (1, 0, "exact")])
        self.assertEqual(m4.align(gs[:1], ss[:1])[0], [(0, 0, "containment")])
        self.assertEqual(m4.align(gs[:1], [system(2, name="★血红蛋白", result="103")])[0], [])
        self.assertEqual(m4.align(gs[:1], [system(3, name="血红蛋白", result="102", page=2)])[0], [])

    def test_metric_shared_fields_only_and_needs_review(self):
        gs = [gold(0, name="血红蛋白", result="102", unit="g/L")]
        ss = [system(0, name="血红蛋白", result="102", unit="mg/L", reference_range="90-120", quality="needs_review")]
        m = m4.metric(gs, ss)
        self.assertEqual((m["recall_n"], m["recall_d"]), (1, 1))
        # Revision 2: result and unit are one field; both sides carry a unit, so it differs.
        self.assertEqual((m["field_n"], m["field_d"]), (1, 2))
        self.assertEqual(m["needs_review"], 1)
        # A side without any unit compares on the value alone; the missing unit is still
        # listed for adjudication but is incompleteness, not a field error.
        self.assertEqual(m4.different_fields(gs[0], system(1, name="血红蛋白", result="102")), ["unit"])

    def test_adjudications_recompute_denominators_and_sampled_both_wrong(self):
        gs = [gold(0, name="甲", result="1", unit="real"), gold(1, name="乙", result="2"),
              gold(2, name="丙", result="3"), gold(3, name="丁", result="4")]
        ss = [system(0, name="甲", result="1", unit="wrong"),
              system(1, name="乙", result="2"), system(2, name="戊", result="5"),
              system(3, name="己", result="6")]
        disagreements, agreements = m4.initial_comparison("s1", gs, ss)
        sampled = m4.agreement_sample(agreements)
        by_type = {d["type"]: [] for d in disagreements}
        for d in disagreements:
            by_type[d["type"]].append(d)
        decisions = {
            by_type["field_mismatch"][0]["id"]: {"verdict": "system_correct"},
            next(d["id"] for d in by_type["missed"] if d["gold"]["fields"]["name"] == "丙"):
                {"verdict": "not_countable"},
            next(d["id"] for d in by_type["missed"] if d["gold"]["fields"]["name"] == "丁"):
                {"verdict": "undecidable", "note": "字迹无法辨认"},
            next(d["id"] for d in by_type["extra"] if d["system"]["fields"]["name"] == "戊"):
                {"verdict": "system_correct"},
            next(d["id"] for d in by_type["extra"] if d["system"]["fields"]["name"] == "己"):
                {"verdict": "gold_correct"},
            sampled[0]["id"]: {"verdict": "both_wrong", "corrected":
                               {"fields": {"name": "乙", "result": "2", "unit": "real"}}},
        }
        adjusted_g, adjusted_s, undecidable, awaiting = m4.apply_adjudications(
            "s1", gs, ss, disagreements, sampled, decisions)
        result = m4.metric(adjusted_g, adjusted_s)
        self.assertEqual((result["recall_n"], result["recall_d"]), (3, 3))
        # Revision 2: unit folds into result, so 甲/乙/戊 contribute name+result each.
        self.assertEqual((result["field_n"], result["field_d"]), (6, 6))
        self.assertEqual(len(undecidable), 1)
        self.assertEqual(awaiting, [])
        self.assertEqual(undecidable[0]["reason"], "字迹无法辨认")

    def test_both_wrong_without_correction_is_pending_not_scored(self):
        gs = [gold(0, name="甲", result="1")]
        ss = [system(0, name="甲", result="1")]
        disagreements, agreements = m4.initial_comparison("s1", gs, ss)
        adjusted_g, adjusted_s, undecidable, awaiting = m4.apply_adjudications(
            "s1", gs, ss, disagreements, agreements,
            {agreements[0]["id"]: {"verdict": "both_wrong", "note": "原页待修正"}})
        self.assertEqual((len(adjusted_g), len(adjusted_s), len(undecidable), len(awaiting)), (0, 0, 0, 1))

    def test_confirmed_critical_error_requires_adjudication(self):
        gs = [gold(0, dimension="medication_order", name="阿司匹林", dose="10mg")]
        ss = [system(0, dimension="medication_order", name="阿司匹林", dose="20mg")]
        disagreements, sampled = m4.initial_comparison("s1", gs, ss)
        self.assertEqual(m4.critical_errors("s1", gs, ss, disagreements, sampled, {}), [])
        decisions = {disagreements[0]["id"]: {"verdict": "gold_correct"}}
        errors = m4.critical_errors("s1", gs, ss, disagreements, sampled, decisions)
        self.assertEqual(errors[0]["fields"], ["dose"])
        ss[0]["entry"]["quality"] = "needs_review"
        self.assertEqual(m4.critical_errors("s1", gs, ss, disagreements, sampled, decisions), [])

    def test_agreement_sampling_is_stable_and_at_least_ten_percent(self):
        items = [{"id": f"id-{n}"} for n in range(11)]
        first = m4.agreement_sample(items)
        self.assertEqual(first, m4.agreement_sample(list(reversed(items))))
        self.assertEqual(len(first), 2)

    def test_only_frozen_pages_with_gold_and_first_source_page(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            folder = base / "gold-candidates/s3"
            folder.mkdir(parents=True)
            (folder / "p025.json").write_text(json.dumps({"sample": "s3", "page": 25,
                "facts": [{"dimension": "lab_result", "fields": {"name": "钾", "result": "4"},
                           "certainty": "clear"}], "illegible": []}), encoding="utf-8")
            (base / "system-facts-r12").mkdir()
            data = [
                {"dimension": "lab_result", "fields": {"name": "钾", "result": "4"},
                 "page_no": 99, "sources": [{"page_no": 25}], "quality": "confirmed"},
                {"dimension": "lab_result", "fields": {"name": "钠", "result": "5"},
                 "page_no": 25, "sources": [{"page_no": 26}], "quality": "confirmed"},
                {"dimension": "lab_result", "fields": {"name": "氯", "result": "6"},
                 "page_no": 23, "sources": [{"page_no": 23}], "quality": "confirmed"},
            ]
            (base / "system-facts-r12/s3.json").write_text(json.dumps(data), encoding="utf-8")
            gs, pages, _ = m4.load_gold(base, "s3")
            ss = m4.load_system(base, "s3", pages)
            self.assertEqual(pages, [25])
            self.assertEqual(len(ss), 1)
            self.assertEqual(m4.metric(gs, ss)["recall_n"], 1)


if __name__ == "__main__":
    unittest.main()


class DoseUnitJointComparisonTests(unittest.TestCase):
    def test_dose_and_unit_compare_as_one_value(self):
        from importlib import util
        from pathlib import Path
        path = Path(__file__).resolve().parents[3] / "tasks/patient-record-platform/evaluation/score_m4.py"
        spec = util.spec_from_file_location("score_m4_joint", path)
        mod = util.module_from_spec(spec); spec.loader.exec_module(mod)
        gold = {"dimension": "medication_order", "fields": {"name": "氢氯噻嗪片", "dose": "25mg"}}
        system = {"dimension": "medication_order", "fields": {"name": "氢氯噻嗪片", "dose": "25", "unit": "mg"}}
        self.assertEqual(mod.different_fields(gold, system), [])
        system["fields"]["unit"] = "g"
        self.assertEqual(mod.different_fields(gold, system), ["dose"])

    def test_value_and_unit_compare_as_one_value_for_vitals_and_labs(self):
        gold = {"page": 3, "dimension": "vital_sign", "fields": {"name": "T", "value": "37.2", "unit": "℃"}}
        system = {"page": 3, "dimension": "vital_sign", "fields": {"name": "T", "value": "37.2℃"}}
        self.assertEqual(m4.match_kind(gold, system), "exact")
        self.assertEqual(m4.different_fields(gold, system), [])
        lab_g = {"page": 11, "dimension": "lab_result", "fields": {"name": "总蛋白", "result": "54.70", "unit": "g/L"}}
        lab_s = {"page": 11, "dimension": "lab_result", "fields": {"name": "总蛋白", "result": "54.70 g/L", "unit": "g/L"}}
        self.assertEqual(m4.match_kind(lab_g, lab_s), "exact")
