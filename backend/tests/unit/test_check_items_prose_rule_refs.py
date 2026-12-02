"""Walkthrough 11-30 (F5): rule handles named in prose must not read as joined material names."""
import unittest

from app.services.check_items_batch_report import _display_prose


class ProseRuleRefTests(unittest.TestCase):
    def test_uncited_rule_handles_read_as_the_skill_rule(self):
        self.assertEqual(_display_prose('信息不足，依据规则E0172及E0173判定为需人工。', {}),
                         '信息不足，依据技能规则（此条依据未核实）判定为需人工。')
        self.assertEqual(_display_prose('根据规则E0175，一次性记录不计。', {}), '根据技能规则（此条依据未核实），一次性记录不计。')

    def test_cited_handles_keep_their_own_labels(self):
        labels = {'E0001': '病历原文第1条', 'E0172': '作者规则'}
        self.assertEqual(_display_prose('原文E0001；依据规则E0172。', labels), '原文病历原文第1条；依据规则作者规则。')
        self.assertEqual(_display_prose('见E0029。', {}), '（出处待核对）。')


if __name__ == '__main__':
    unittest.main()
