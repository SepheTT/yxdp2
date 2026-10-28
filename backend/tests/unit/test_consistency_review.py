"""A fresh-context review sends conclusions that contradict the skill rules back for one correction."""
from tests.support import test_env  # noqa: F401
import json
import unittest
from unittest import mock

from app.services import consistency_review_service as service
from app.services.check_items_contract import LABELS, table_declaration
from app.services.common_result_exit_service import _patient_floor
from app.services.consistency_review_service import ReportReview, review
from app.services.patient_record_result_contract import REVIEW_CONCLUSIONS, flag_inconsistent, review_conclusions
from app.services.structured_table_result_service import TableRowAccumulator

RULES = '## 判定口径\n对象没有写明的情况不推测。\n缺少前提条件时判问题。\n'
RULE = '对象没有写明的情况不推测。'
ALLOWED = tuple(LABELS.values())
CHECKS = [dict(check_id=f'c{i}', label=f'合成检查{i}', instruction='按要点核对', source_quote=f'要点{i}') for i in (1, 2)]


def reply(items, calls=None):
    """items: [(key, deciding_rule, rule_conclusion)] as the reviewer would answer."""
    def call(messages):
        if calls is not None:
            calls.append(messages)
        answer = [dict(key=k, deciding_rule=q, rule_conclusion=c, why='合成说明') for k, q, c in items]
        return dict(content='```json\n' + json.dumps(dict(items=answer), ensure_ascii=False) + '\n```')
    return call


def failing(messages):
    raise RuntimeError('provider down')


class ReviewServiceTests(unittest.TestCase):
    CONCLUSIONS = [dict(key='item0', label='合成检查1', conclusion='未见可疑', reason='推测存在前提', quotes=['对象原文甲']),
                   dict(key='item1', label='合成检查2', conclusion='问题提示', reason='缺少前提', quotes=['对象原文乙写明已具备前提'])]

    def find(self, answer, **kwargs):
        return review(reply(answer), rules=kwargs.get('rules', RULES), conclusions=self.CONCLUSIONS, allowed=ALLOWED)

    def test_a_contradiction_is_the_rule_named_by_the_reviewer_implying_another_allowed_conclusion(self):
        found = self.find([('item0', RULE, '问题提示'), ('item1', '缺少前提条件时判问题。', '问题提示')])
        self.assertEqual(list(found), ['item0'])
        self.assertEqual((found['item0']['rule_quote'], found['item0']['expected_conclusion']), (RULE, '问题提示'))

    def test_invented_fragmentary_or_unknown_answers_are_dropped(self):
        self.assertEqual(self.find([('item0', '规则里没有的一句话', '问题提示'),   # not in the rules
                                    ('item0', '对象原文', '问题提示'),            # a fragment
                                    ('item0', RULE, '自创结论'),                  # not an allowed conclusion
                                    ('item0', '', '问题提示'),                    # no deciding rule
                                    ('unknown', RULE, '问题提示')]), {})

    def test_a_quote_from_the_cited_original_counts_and_markdown_or_spacing_do_not_matter(self):
        self.assertIn('item1', self.find([('item1', '对象原文乙写明已具备前提', '未见可疑')]))
        bold = review(reply([('item0', '缺少前提条件时 判问题', '问题提示')]), rules='缺少前提条件时**判问题**。',
                      conclusions=self.CONCLUSIONS, allowed=ALLOWED)
        self.assertIn('item0', bold)

    def test_a_short_locator_label_before_a_verbatim_rule_still_counts(self):
        # Reviewers name where a rule sits, e.g. "本院口径第6条：", which the rules text does not contain.
        self.assertIn('item0', self.find([('item0', '判定口径第1条：' + RULE, '问题提示')]))
        self.assertIn('item0', self.find([('item0', 'Rule 1: ' + RULE, '问题提示')]))
        self.assertEqual(self.find([('item0', '判定口径第1条：对象没有', '问题提示'),            # label + fragment
                                    ('item0', '判定口径第1条：规则里没有的一句话', '问题提示')]), {})

    def test_joined_or_elided_rule_sentences_count_only_when_every_piece_is_verbatim(self):
        # Reviewers often join two rule sentences or cut the middle with "……".
        self.assertIn('item0', self.find([('item0', RULE + '缺少前提条件时判问题。', '问题提示')]))
        self.assertIn('item0', self.find([('item0', '对象没有写明的情况……判问题。', '问题提示')]))
        self.assertEqual(self.find([('item0', RULE + '……规则里没有的一句话', '问题提示'),
                                    ('item0', '对象没有……判问题', '问题提示')]), {})  # only fragments

    def test_every_saved_item_gets_an_answer_slot(self):
        # Asking only for differing items let the model omit agreeing ones, often all of them.
        calls = []
        review(reply([], calls), rules=RULES, conclusions=self.CONCLUSIONS, allowed=ALLOWED)
        template = json.loads(calls[0][1]['content'])['answer_template']['items']
        self.assertEqual([t['key'] for t in template], ['item0', 'item1'])

    def test_no_rules_or_unparsable_output_finds_nothing(self):
        self.assertEqual(review(lambda m: dict(content='无法判断'), rules=RULES, conclusions=self.CONCLUSIONS, allowed=ALLOWED), {})
        calls = []
        self.assertEqual(review(reply([('item0', RULE, '问题提示')], calls), rules=' ', conclusions=self.CONCLUSIONS,
                                allowed=ALLOWED), {})
        self.assertEqual(calls, [])

    def test_many_conclusions_are_reviewed_in_bounded_slices(self):
        calls = []
        many = [dict(key=f'item{i}', label='检查', conclusion='问题提示', reason='理由', quotes=[]) for i in range(40)]
        review(reply([], calls), rules=RULES, conclusions=many, allowed=ALLOWED)
        self.assertEqual([len(json.loads(m[1]['content'])['saved_items']) for m in calls], [12, 12, 12, 4])
        with mock.patch.object(service, 'CHUNK_CHARS', 300):
            calls.clear()
            review(reply([], calls), rules=RULES, conclusions=many, allowed=ALLOWED)
        self.assertGreater(len(calls), 4)
        seen = [item['key'] for m in calls for item in json.loads(m[1]['content'])['saved_items']]
        self.assertEqual(seen, [c['key'] for c in many])

    def check(self, call):
        warnings = []
        findings, step = service.checked(call, rules=RULES, conclusions=self.CONCLUSIONS,
                                         allowed=ALLOWED, warnings=warnings)
        return findings, step, warnings

    def test_exception_is_skipped_and_warns(self):
        findings, step, warnings = self.check(failing)
        self.assertEqual(findings, {})
        self.assertEqual(step, dict(tool='consistency_review', status='skipped', error_type='RuntimeError'))
        self.assertEqual(warnings, [service.INCOMPLETE_WARNING])

    def test_non_json_or_wrong_items_shape_is_partial_and_warns(self):
        for content in ('无法判断', '{"items":{}}', '{"items":[null, {"key":["item0"]}]}'):
            with self.subTest(content=content):
                findings, step, warnings = self.check(lambda m: dict(content=content))
                self.assertEqual(findings, {})
                self.assertEqual((step['status'], step['checked'], step['unreviewed']), ('partial', 0, 2))
                self.assertEqual(warnings, [service.INCOMPLETE_WARNING])

    def test_missing_answer_is_counted_once_and_valid_findings_are_kept(self):
        findings, step, warnings = self.check(reply([('item0', RULE, '问题提示'),
                                                   ('item0', RULE, '问题提示'), ('unknown', '', '')]))
        self.assertEqual(list(findings), ['item0'])
        self.assertEqual((step['status'], step['checked'], step['unreviewed']), ('partial', 1, 1))
        self.assertEqual(warnings, [service.INCOMPLETE_WARNING])

    def test_complete_answers_without_contradictions_are_done_without_warning(self):
        findings, step, warnings = self.check(reply([('item0', RULE, '未见可疑'),
                                                   ('item1', '', '问题提示')]))
        self.assertEqual(findings, {})
        self.assertEqual(step, dict(tool='consistency_review', status='done', checked=2, contradictions=0))
        self.assertEqual(warnings, [])

    def test_compact_equal_answers_are_all_reviewed(self):
        calls = []
        def compact(messages):
            calls.append(messages)
            return dict(content=json.dumps(dict(items=[dict(key=c['key'], rule_conclusion=c['conclusion'])
                for c in self.CONCLUSIONS])))
        findings, step, warnings = self.check(compact)
        self.assertEqual(findings, {})
        self.assertEqual((step['status'], step['checked'], step.get('unreviewed', 0)), ('done', 2, 0))
        self.assertEqual(warnings, [])
        self.assertIn('相同的项也不能省略', calls[0][0]['content'])

    def test_key_without_conclusion_is_unreviewed_but_unquoted_difference_is_answered(self):
        answer = dict(items=[dict(key='item0'), dict(key='item1', rule_conclusion='未见可疑')])
        findings, step, _ = self.check(lambda m: dict(content=json.dumps(answer)))
        self.assertEqual(findings, {})
        self.assertEqual((step['checked'], step['unreviewed']), (1, 1))

    def test_answers_from_another_chunk_do_not_hide_omissions(self):
        with mock.patch.object(service, 'CHUNK_ITEMS', 1):
            _, step, warnings = self.check(reply([('item0', RULE, '未见可疑')]))
        self.assertEqual((step['status'], step['unreviewed']), ('partial', 1))
        self.assertEqual(warnings, [service.INCOMPLETE_WARNING])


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
        acc = self.accumulator(reply([('item0', RULE, '问题提示'), ('item1', '缺少前提条件时判问题。', '问题提示')], calls))
        acc._review_saved_items()
        acc._review_saved_items()  # only once per run
        self.assertEqual(len(calls), 1)
        item = acc.item_rows[('o1', 'c1')]
        self.assertEqual((item['conclusion_code'], item['proposed_conclusion_code']), ('manual_required', 'no_concern'))
        self.assertIn('rule_inconsistent', item['gap_reasons'])
        self.assertEqual(acc.item_correction_pending, {('o1', 'c1'): ['rule_inconsistent']})
        [row] = acc.item_correction_rows()
        self.assertEqual(row['code'], 'rule_inconsistent')
        self.assertEqual(row['gaps'][0]['rule_quote'], RULE)
        self.assertEqual(acc.item_rows[('o1', 'c2')]['conclusion_code'], 'issue')
        self.assertEqual(acc.steps[-1]['contradictions'], 1)
        sent = json.loads(calls[0][1]['content'])['saved_items']
        self.assertEqual([i['conclusion'] for i in sent], ['未见可疑', '问题提示'])  # labels, as the rules write them

    def test_review_waits_for_full_coverage_and_never_blocks_on_failure(self):
        acc = self.accumulator(failing)
        saved = acc.item_rows.pop(('o1', 'c2'))
        acc._review_saved_items()
        self.assertFalse(acc.reviewed)
        acc.item_rows[('o1', 'c2')] = saved
        acc._review_saved_items()
        self.assertEqual(acc.steps[-1], dict(tool='consistency_review', status='skipped', error_type='RuntimeError'))
        self.assertEqual(acc.item_rows[('o1', 'c1')]['conclusion_code'], 'no_concern')
        self.assertEqual(acc.warnings, [service.INCOMPLETE_WARNING])

    def test_partial_review_warns_without_changing_unreviewed_conclusions(self):
        acc = self.accumulator(reply([('item0', RULE, '未见可疑')]))
        acc._review_saved_items()
        self.assertEqual((acc.steps[-1]['status'], acc.steps[-1]['unreviewed']), ('partial', 1))
        self.assertEqual(acc.warnings, [service.INCOMPLETE_WARNING])
        self.assertEqual(acc.item_rows[('o1', 'c2')]['conclusion_code'], 'issue')

    def test_table_submission_preserves_review_warning(self):
        from tests.unit.test_table_check_items import TableItems
        from app.services.common_result_exit_service import submit_result
        fixture = TableItems()
        fixture.setUp()
        fixture.acc.reviewer, fixture.acc.review_rules = failing, RULES
        fixture.append([fixture.row(), fixture.row('c1'), fixture.row('c2')])
        result = fixture.finish()
        self.assertIn(service.INCOMPLETE_WARNING, result['warnings'])
        self.assertEqual(result['status'], 'success')
        self.assertEqual([i['conclusion_code'] for i in result['output_object']['items']], ['no_concern'] * 3)
        adopted = submit_result(result, version=fixture.version, original_input={'input': 'host'}, run_id='run')
        self.assertIn(service.INCOMPLETE_WARNING, adopted['warnings'])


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
        checker = ReportReview(reply([('I1', RULE, '不列为问题')], calls), RULES,
                               conclusions=review_conclusions, flag=flag_inconsistent, allowed=REVIEW_CONCLUSIONS)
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
        checker = ReportReview(reply([('I1', '参考资料写明本项不适用', '需人工')]), RULES,
                               conclusions=review_conclusions, flag=flag_inconsistent, allowed=REVIEW_CONCLUSIONS)
        result = record_result()
        self.assertEqual(checker.settle(result), 1)
        self.assertEqual(checker.step['kept_after_challenge'], 1)

    def test_a_failing_reviewer_leaves_the_report_untouched(self):
        checker = ReportReview(failing, RULES, conclusions=review_conclusions, flag=flag_inconsistent,
                               allowed=REVIEW_CONCLUSIONS)
        result = record_result()
        self.assertIsNone(checker.challenge(result))
        self.assertEqual(checker.settle(result), 0)
        self.assertEqual(checker.step['status'], 'skipped')
        self.assertEqual(checker.warnings, [service.INCOMPLETE_WARNING])
        self.assertNotIn('consistency_review', result['output_object']['issues'][0])

    def test_partial_report_warns_through_the_bound_run_warning_list(self):
        warnings = []
        checker = ReportReview(reply([]), RULES, conclusions=review_conclusions, flag=flag_inconsistent,
                               allowed=REVIEW_CONCLUSIONS, warnings=warnings)
        result = record_result()
        self.assertEqual(checker.settle(result), 0)
        self.assertEqual((checker.step['status'], checker.step['unreviewed']), ('partial', 1))
        self.assertEqual(warnings, [service.INCOMPLETE_WARNING])
        self.assertEqual(result, record_result())


if __name__ == '__main__':
    unittest.main()
