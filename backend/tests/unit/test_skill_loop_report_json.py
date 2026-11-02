"""Skill-loop report JSON: syntax-only repair, never completion."""
import unittest
from app.services.material_blocks.skill_loop_report_json import parse


class SkillLoopReportJsonTests(unittest.TestCase):
    def test_bare_quotes_inside_clinical_prose_are_escaped(self):
        raw = '{"issues": [{"problem": "病历仅记录"继续给予抗生素预防感染"，未记录药名"}], "facts": []}'
        warnings = []
        report = parse(raw, None, warnings)
        self.assertEqual(report['issues'][0]['problem'], '病历仅记录"继续给予抗生素预防感染"，未记录药名')
        self.assertEqual(warnings, ['report_json_syntax_repaired'])

    def test_truncated_report_is_never_completed(self):
        with self.assertRaises(ValueError):
            parse('{"issues": [{"problem": "未完', None, [])
        with self.assertRaises(ValueError):
            parse('{"issues": [{"problem": "未完', None, [], model_stopped=True)

    def test_model_ended_reply_missing_only_final_brace_is_closed(self):
        raw = '{"facts": [], "issues": [], "notes": [{"text": "说明", "fact_ids": ["f1"]}]'
        warnings = []
        self.assertEqual(parse(raw, None, warnings, model_stopped=True),
                         dict(facts=[], issues=[], notes=[dict(text='说明', fact_ids=['f1'])]))
        self.assertEqual(warnings, ['report_json_closing_brace_added'])

    def test_missing_final_brace_stays_truncated_when_cut_or_more_is_missing(self):
        raw = '{"facts": [], "issues": []'
        with self.assertRaises(ValueError):
            parse(raw, None, [])  # Cut at max_tokens or unknown: never completed.
        for partial in ('{"facts": [], "issues": [', '{"facts": [], "issues": [],', '{"facts": [], "notes": "未完'):
            with self.subTest(partial=partial), self.assertRaises(ValueError):
                parse(partial, None, [], model_stopped=True)


if __name__ == '__main__':
    unittest.main()
