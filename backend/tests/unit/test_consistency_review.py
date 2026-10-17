"""A fresh-context review sends conclusions that contradict the skill rules back for one correction."""
from tests.support import test_env  # noqa: F401
import json
import unittest
from unittest import mock

from app.services import consistency_review_service as service
from app.services.check_items_contract import CODES, table_declaration
from app.services.common_result_exit_service import _patient_floor
from app.services.consistency_review_service import ReportReview, review
from app.services.patient_record_result_contract import flag_inconsistent, review_conclusions
from app.services.structured_table_result_service import TableRowAccumulator

RULES = '## 判定口径\n对象没有写明的情况不推测。\n缺少前提条件时判问题。\n'
RULE = '对象没有写明的情况不推测。'
CHECKS = [dict(check_id=f'c{i}', label=f'合成检查{i}', instruction='按要点核对', source_quote=f'要点{i}') for i in (1, 2)]


def reply(items, calls=None):
    def call(messages):
        if calls is not None:
            calls.append(messages)
        return dict(content='```json\n' + json.dumps(dict(contradictions=items), ensure_ascii=False) + '\n```')
    return call


def failing(messages):
    raise RuntimeError('provider down')


class ReviewServiceTests(unittest.TestCase):
    CONCLUSIONS = [dict(key='item0', label='合成检查1', conclusion='no_concern', reason='推测存在前提', quotes=['对象原文甲']),
                   dict(key='item1', label='合成检查2', conclusion='issue', reason='缺少前提', quotes=['对象原文乙写明已具备前提'])]

    def test_only_contradictions_quoting_the_rules_or_cited_originals_are_kept(self):
        found = review(reply([
            dict(key='item0', rule_quote=RULE, expected_conclusion='issue', why='理由靠推测'),
            dict(key='item1', rule_quote='规则里没有的一句话', expected_conclusion='no_concern', why='编造'),
            dict(key='item1', rule_quote='对象原文', why='片段太短'),
            dict(key='unknown', rule_quote=RULE),
        ]), rules=RULES, conclusions=self.CONCLUSIONS, codes=CODES)
        self.assertEqual(list(found), ['item0'])
        self.assertEqual(found['item0']['expected_conclusion'], 'issue')
        quoting_original = review(reply([dict(key='item1', rule_quote='对象原文乙写明', expected_conclusion='bogus')]),
                                  rules=RULES, conclusions=self.CONCLUSIONS, codes=CODES)
        self.assertIsNone(quoting_original['item1']['expected_conclusion'])

    def test_no_rules_or_unparsable_output_finds_nothing(self):
        self.assertEqual(review(reply([]), rules=RULES, conclusions=self.CONCLUSIONS, codes=CODES), {})
        self.assertEqual(review(lambda m: dict(content='无法判断'), rules=RULES, conclusions=self.CONCLUSIONS), {})
        calls = []
        self.assertEqual(review(reply([dict(key='item0', rule_quote=RULE)], calls), rules=' ', conclusions=self.CONCLUSIONS), {})
        self.assertEqual(calls, [])

    def test_many_conclusions_are_reviewed_in_bounded_slices(self):
        calls = []
        many = [dict(key=f'item{i}', label='检查', conclusion='issue', reason='理由' * 20, quotes=[]) for i in range(40)]
        with mock.patch.object(service, 'CHUNK_CHARS', 1000):
            review(reply([], calls), rules=RULES, conclusions=many)
        self.assertGreater(len(calls), 1)
        seen = [item['key'] for m in calls for item in json.loads(m[1]['content'])['saved_items']]
        self.assertEqual(seen, [c['key'] for c in many])


class AccumulatorReviewTests(unittest.TestCase):
    def accumulator(self, reviewer):
        acc = TableRowAccumulator(run_id='run', item_contract=table_declaration(CHECKS, description='结果'))
        acc.item_snapshot = dict(object_ids=['o1'], check_ids=['c1', 'c2'])
        acc.steps = []
        for check, code in (('c1', 'no_concern'), ('c2', 'issue')):
            acc.item_rows[('o1', check)] = dict(object_id='o1', check_id=check, conclusion_code=code, conclusion='合成结论',
                reason='【合成】理由', recommendation='', basis=[dict(role='object_original', quote='对象原文')],
                gap_reasons=[], review_reasons=[], evidence_floor_verdict='已核对依据')
            acc.item_findings[('o1', check)] = dict(gap_reasons=[], review_reasons=[], verdict='已核对依据')
        acc.reviewer, acc.review_rules = reviewer, RULES
        return acc

    def test_a_contradiction_becomes_needs_manual_and_is_offered_for_one_correction(self):
        calls = []
        acc = self.accumulator(reply([dict(key='item0', rule_quote=RULE, expected_conclusion='issue', why='理由靠推测')], calls))
        acc._review_saved_items()
        acc._review_saved_items()  # only once per run
        self.assertEqual(len(calls), 1)
        item = acc.item_rows[('o1', 'c1')]
        self.assertEqual((item['conclusion_code'], item['proposed_conclusion_code']), ('manual_required', 'no_concern'))
        self.assertIn('rule_inconsistent', item['gap_reasons'])
        self.assertEqual(acc.item_correction_pending, {('o1', 'c1')})
        [row] = acc.item_correction_rows()
        self.assertEqual(row['code'], 'rule_inconsistent')
        self.assertEqual(row['gaps'][0]['rule_quote'], RULE)
        self.assertEqual(acc.item_rows[('o1', 'c2')]['conclusion_code'], 'issue')
        self.assertEqual(acc.steps[-1]['contradictions'], 1)

    def test_review_waits_for_full_coverage_and_never_blocks_on_failure(self):
        acc = self.accumulator(failing)
        saved = acc.item_rows.pop(('o1', 'c2'))
        acc._review_saved_items()
        self.assertFalse(acc.reviewed)
        acc.item_rows[('o1', 'c2')] = saved
        acc._review_saved_items()
        self.assertEqual(acc.steps[-1], dict(tool='consistency_review', status='skipped', error_type='RuntimeError'))
        self.assertEqual(acc.item_rows[('o1', 'c1')]['conclusion_code'], 'no_concern')


def record_result(reasoning='依据规则推定已完成'):
    facts = [dict(fact_id='f1', record_evidence_status='verified', assertion='合成事实',
                  record_refs=[dict(source_ref='r1', excerpt='对象原文丙', original_source_url='u1')])]
    issues = [dict(issue_id='I1', problem='合成问题甲', trigger='缺少一份文书', reasoning=reasoning, fact_ids=['f1'],
                   basis_refs=[dict(source_ref='k1', excerpt='参考资料写明本项不适用')], recommendation='补充',
                   record_evidence_status='verified', basis_status='source_verified'),
              dict(issue_id='I2', problem='合成问题乙', trigger='', reasoning='', fact_ids=[], basis_refs=[],
                   record_evidence_status='blocked', basis_status='not_found')]
    report = dict(facts=facts, issues=issues, unreferenced_issue_count=0, ledger=[], ledger_status='complete', gaps=[],
                  record_evidence_status='verified', basis_status='source_verified')
    return dict(status='success', output='', output_object=report, patient_record_report_active=True)


class RecordReportReviewTests(unittest.TestCase):
    def test_issues_carry_their_reasoning_and_cited_originals_and_blocked_ones_are_skipped(self):
        [entry] = review_conclusions(record_result())
        self.assertEqual((entry['key'], entry['label']), ('I1', '合成问题甲'))
        self.assertEqual(entry['quotes'], ['参考资料写明本项不适用', '对象原文丙'])

    def test_an_issue_resubmitted_unchanged_after_the_challenge_stays_needs_manual(self):
        calls = []
        checker = ReportReview(reply([dict(key='I1', rule_quote=RULE, why='靠推定')], calls), RULES,
                               conclusions=review_conclusions, flag=flag_inconsistent)
        [challenge] = checker.challenge(record_result())
        self.assertEqual((challenge['key'], challenge['label'], challenge['rule_quote']), ('I1', '合成问题甲', RULE))
        self.assertIsNone(checker.challenge(record_result()))  # once
        unchanged = record_result()
        self.assertEqual(checker.settle(unchanged), 1)
        issue = unchanged['output_object']['issues'][0]
        self.assertEqual(issue['evidence_floor_verdict'], '需人工')
        self.assertIn('【需人工】', unchanged['output'])
        _patient_floor(unchanged, {})  # the evidence floor keeps the review decision
        self.assertEqual(issue['evidence_floor_verdict'], '需人工')
        self.assertTrue(unchanged['output_object']['evidence_floor']['needs_manual'])
        rejudged = record_result(reasoning='规则写明：缺少前提条件时判问题。')
        self.assertEqual(checker.settle(rejudged), 0)
        self.assertNotIn('consistency_review', rejudged['output_object']['issues'][0])
        self.assertEqual(len(calls), 1)

    def test_a_report_closed_without_a_challenge_is_reviewed_once_and_contradictions_stay_needs_manual(self):
        checker = ReportReview(reply([dict(key='I1', rule_quote='参考资料写明本项不适用', why='与所引原文相反')]), RULES,
                               conclusions=review_conclusions, flag=flag_inconsistent)
        result = record_result()
        self.assertEqual(checker.settle(result), 1)
        self.assertEqual(checker.step['kept_after_challenge'], 1)

    def test_a_failing_reviewer_leaves_the_report_untouched(self):
        checker = ReportReview(failing, RULES, conclusions=review_conclusions, flag=flag_inconsistent)
        result = record_result()
        self.assertIsNone(checker.challenge(result))
        self.assertEqual(checker.settle(result), 0)
        self.assertEqual(checker.step['status'], 'skipped')
        self.assertNotIn('consistency_review', result['output_object']['issues'][0])


if __name__ == '__main__':
    unittest.main()
