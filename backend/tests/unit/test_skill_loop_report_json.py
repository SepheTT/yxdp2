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


if __name__ == '__main__':
    unittest.main()
