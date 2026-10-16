"""F6: generic query denoising and one-hop references in fictional equipment tables."""
import unittest
from unittest.mock import Mock, call, patch

from app.llm.client import LLMCallCancelled
from app.services.check_runner import basis, cells, report, run_table_object
from app.services.check_runner.model import BasisItem, CheckItem, Group, Scope, ScopeDecision, ToolSpec, Unit
from app.services.check_runner.tools import REGISTRY
from backend.tests.unit.test_check_runner_report import object_input, sample, version


def source(ref, text, doc='manual'):
    return dict(title='某设备手册', section='技术参数', page_no=1, text=text,
                source_ref=ref, locator=dict(doc_id=doc, chunk_id=ref, provider='fixture'))


def table(ref, number=3, value='参数', content='额定功率十瓦', doc='manual', title=None):
    return source(ref, (title or f'表题：表 {number} 设备参数')
                  + f'；表格行：条目: {value}；内容: {content}', doc)


def submitted(**extra):
    return dict(dict(check_id='c1', target_id='u1', conclusion_code='manual_required',
                     explanation='缺少参数行', need='设备参数原文',
                     unit_ids=[], basis_ids=[], pair_ids=[]), **extra)


class QueryDenoisingTests(unittest.TestCase):
    def setUp(self):
        self.units = [Unit('u1', 'g1', '序号十七；地点甲；这是完整的设备记录', {'名称列': '设备甲'}, {})]
        self.group = Group('g1', '设备', ('u1',))
        self.checks = [CheckItem('c1', '参数核对', '核对额定参数', 's1', ('equipment',))]
        self.enterContext(patch.dict(REGISTRY, equipment=ToolSpec('equipment', '设备', '取参数',
            (('name', '名称', True),), {})))

    def test_need_removes_all_titles_and_only_appends_declared_name(self):
        need = '缺少《某设备手册》和《附录说明》中设备甲功率行原文'
        for bindings, suffix in [({}, ''), ({'equipment': {'name': '不存在'}}, ''),
                                 ({'equipment': {'name': '名称列'}}, ' 设备甲')]:
            with self.subTest(bindings=bindings):
                original_basis, stats = [], {}
                model = Mock(return_value={'cells': [submitted(need=need)]})
                search = Mock(return_value=[table('new')])
                result = cells.run_group(self.group, self.units, self.checks,
                    [Scope('s1', '所有设备', 'each')], [ScopeDecision('u1', ['s1'], '纳入', '符合范围')],
                    [('c1', 'u1')], original_basis, [], '核对参数', call=model, kb_search=search,
                    tool_bindings=bindings, supplement_stats=stats)
                search.assert_called_once_with('缺少和中设备甲功率行原文' + suffix, basis.SUPPLEMENT_TOP_K)
                self.assertNotIn(self.units[0].text, search.call_args.args[0])
                self.assertIn(need, model.call_args.args[0][1]['content'])
                self.assertEqual(result['c1', 'u1'].need, need)
                self.assertEqual(stats['ref_followed'], 0)

    def test_declared_only_name_has_no_fallback_and_initial_behavior_is_unchanged(self):
        for target in ('u1', 'g1'):
            self.assertEqual(basis.declared_identification_name(
                target, self.units, [self.group], self.checks, {}), '')
            self.assertEqual(basis.identification_name(
                target, self.units, [self.group], self.checks, {}), self.units[0].text[:80])
        self.assertEqual(basis.declared_identification_name('u1', self.units, [self.group], self.checks,
            {'equipment': {'name': '名称列'}}), '设备甲')
        search = Mock(return_value=[])
        basis.collect(targets=[('c1', 'u1')], units=self.units, groups=[self.group],
            check_items=self.checks, tool_bindings={}, tool_options={}, providers={}, kb_search=search)
        self.assertEqual(search.call_args_list, [call('参数核对 ' + self.units[0].text, 4),
                                                call('核对额定参数 ' + self.units[0].text, 4)])

    def test_need_survives_report_serialization_and_prompt_schema_agree(self):
        need = '缺少《某设备手册》中设备甲参数原文'
        model = Mock(return_value={'cells': [submitted(need=need)]})
        with patch('app.services.knowledge_source_projection_service.project_receipt_refs_with_usage', return_value={}):
            value = run_table_object(None, run_id='run1', version_meta=version(), obj=object_input(),
                user_id='actor', emit=Mock(), deps=dict(providers={}, kb_search=Mock(return_value=[]),
                    cells_call=model, scope_call=Mock(return_value={'decisions': [dict(
                        unit_id='u1', scope_ids=['s1'], reason_label='纳入', reason='符合范围')]})))['output_object']
        self.assertEqual(value['cells'][0]['need'], need)
        description = cells.TOOL['function']['parameters']['properties']['cells']['items']['properties']['need']['description']
        for text in (cells.SYSTEM, description):
            self.assertIn('对象（名称、剂型、条目名等）和方面', text)
            self.assertIn('不必写文档标题', text)


class TableReferenceTests(unittest.TestCase):
    def collect(self, search, **extra):
        args = dict(targets=[('c1', 'u1')], units=[Unit('u1', 'g1', '设备甲', {}, {})],
            groups=[Group('g1', '设备', ('u1',))], check_items=[CheckItem('c1', '参数', '核对参数', 's1')],
            tool_bindings={}, tool_options={}, providers={}, kb_search=search)
        return basis.collect(**{**args, **extra})

    def deliver(self, phase, triggers, candidates, **extra):
        stats, warnings = {}, []
        if phase == 'collect':
            search = Mock(side_effect=[triggers, [], candidates])
            added, stats = self.collect(search, warnings=warnings, **extra)
        else:
            search = Mock(side_effect=[triggers, candidates])
            added = basis.supplement([('c1', 'u1', '参数')], extra.pop('existing', []), search,
                                     ref_stats=stats, warnings=warnings, **extra)
        return added, stats, search, warnings

    def test_both_phases_filter_document_table_number_duplicates_and_keep_source_identity(self):
        for phase in ('collect', 'supplement'):
            for number in (1, 12):
                with self.subTest(phase=phase, number=number):
                    trigger = table('trigger', 9, content=f'同设备乙(表{number})')
                    wrong = 12 if number == 1 else 1
                    hits = [table('other-doc', number, doc='other'), table('wrong-table', wrong),
                            trigger, table('good', number, title=f'在“续表 {number} 设备参数”中'),
                            table('good', number), source('no-title', f'正文提到表{number}；表格行：条目: 参数')]
                    added, stats, search, _ = self.deliver(phase, [trigger], hits)
                    self.assertEqual([b.source_ref for b in added], ['trigger', 'good'])
                    self.assertEqual([b.basis_id for b in added], ['b1', 'b2'])
                    self.assertEqual(added[1].locator, hits[3]['locator'])
                    self.assertEqual((stats['ref_followed'], stats['ref_added']), (1, 1))
                    self.assertEqual(search.call_args, call(f'设备乙(表{number}) 表{number} 参数', basis.REF_TOP_K))

    def test_all_leads_parentheses_continuation_and_24_character_limit(self):
        for phrase in ['同设备乙(表3)', '见（表 3）', '详见续表3', '参见(续表 3)',
                       '参照表3（续）', '见' + '甲' * 24 + '表3']:
            with self.subTest(phrase=phrase):
                _, stats, search, _ = self.deliver('supplement', [table('t', 8, content=phrase)], [table('r')])
                self.assertEqual(stats['ref_followed'], 1)
                self.assertIn('表3', search.call_args.args[0])
        for phrase in ['见' + '甲' * 25 + '表3', '见' + '甲' * 24 + '续表3',
                       '见设备。表3', '见设备！表3', '参数明确']:
            search = Mock(return_value=[table('t', 8, content=phrase)])
            stats = {}
            basis.supplement([('c1', 'u1', '参数')], [], search, ref_stats=stats)
            search.assert_called_once()
            self.assertEqual(stats['ref_followed'], 0)

    def test_no_table_or_no_document_identity_or_no_reference_means_no_extra_search(self):
        for phase in ('collect', 'supplement'):
            for trigger in [source('plain', '参数：见表3'), table('row'), table('no-doc', content='见表3', doc=None)]:
                with self.subTest(phase=phase, trigger=trigger['source_ref']):
                    search = Mock(return_value=[trigger])
                    if phase == 'collect':
                        added, stats = self.collect(search)
                        self.assertEqual(search.call_count, 2)
                    else:
                        stats = {}
                        added = basis.supplement([('c1', 'u1', '参数')], [], search, ref_stats=stats)
                        search.assert_called_once()
                    self.assertEqual([b.source_ref for b in added], [trigger['source_ref']])
                    self.assertEqual((stats['ref_followed'], stats['ref_added']), (0, 0))

    def test_each_reference_keeps_at_most_six_and_followed_rows_do_not_recurse(self):
        for phase in ('collect', 'supplement'):
            with self.subTest(phase=phase):
                rows = [table(f'r{i}', content='见表4') for i in range(8)]
                added, stats, search, _ = self.deliver(phase, [table('t', 9, content='见表3')], rows)
                self.assertEqual([b.source_ref for b in added], ['t'] + [f'r{i}' for i in range(6)])
                self.assertEqual((stats['ref_followed'], stats['ref_added']), (1, 6))
                self.assertEqual(search.call_count, 3 if phase == 'collect' else 2)

    def test_independent_reference_budget_uses_deliver_and_tracks_collect_truncation(self):
        for phase in ('collect', 'supplement'):
            with self.subTest(phase=phase):
                rows = [table(f'r{i}', content='内容' * 1500) for i in range(6)]
                trigger = table('t', 9, content='见表3')
                with patch.object(basis, '_deliver', wraps=basis._deliver) as deliver:
                    added, stats, _, _ = self.deliver(phase, [trigger], rows)
                self.assertEqual(sum(len(b.text) for b in added[1:]), basis.REF_MAX_CHARS)
                self.assertEqual(added[0].text, trigger['text'])
                self.assertTrue(any(c.args[2] == basis.REF_MAX_CHARS for c in deliver.call_args_list))
                self.assertEqual(stats['ref_added'], len(added) - 1)
                if phase == 'collect':
                    originals = {row['source_ref']: row['text'] for row in rows}
                    self.assertEqual(stats['truncated'], [b.basis_id for b in added[1:]
                        if b.text != originals[b.source_ref]])

    def test_collect_only_follows_actually_delivered_text(self):
        search = Mock(side_effect=[[table('t', 9, content='见表3')], []])
        added, stats = self.collect(search, max_chars=0)
        self.assertEqual(added, [])
        self.assertEqual(stats['ref_followed'], 0)
        self.assertEqual(search.call_count, 2)
        search = Mock(side_effect=[[table('t', 9, content='见表3')], []])
        added, stats = self.collect(search, max_chars=5)
        self.assertEqual(len(added), 1)
        self.assertEqual(stats['ref_followed'], 0)

    def test_deduplicates_document_number_and_row_head_while_preserving_target_ownership(self):
        triggers = [table('t1', 8, content='见表3'), table('t2', 9, content='同表3')]
        search = Mock(side_effect=[triggers, triggers, [table('r')]])
        stats = {}
        with patch.object(basis, '_deliver', wraps=basis._deliver) as deliver:
            added = basis.supplement([('c1', 'u1', '一'), ('c2', 'u2', '二')], [], search, ref_stats=stats)
        self.assertEqual(search.call_count, 3)
        self.assertEqual((stats['ref_followed'], stats['ref_added']), (1, 1))
        self.assertEqual([b.source_ref for b in added], ['t1', 't2', 'r'])
        self.assertEqual(deliver.call_args_list[-1].args[1], {'c1': ['r'], 'c2': ['r']})

    def test_collect_follow_rows_are_assigned_to_triggering_check_and_object(self):
        units = [Unit('u1', 'g1', '设备甲', {}, {}), Unit('u2', 'g1', '设备乙', {}, {})]
        checks = [CheckItem(c, '参数', '核对参数', 's1') for c in ('c1', 'c2')]
        search = Mock(side_effect=[[table('t1', 8, value='功率', content='见表3')], [],
                                   [table('t2', 9, value='电压', content='见表4')], [],
                                   [table('r1', 3)], [table('r2', 4)]])
        with patch.object(basis, '_deliver', wraps=basis._deliver) as deliver:
            added, stats = self.collect(search, targets=[('c1', 'u1'), ('c2', 'u2')], units=units,
                groups=[Group('g1', '设备', ('u1', 'u2'))], check_items=checks)
        self.assertEqual(deliver.call_args_list[-1].args[1], {'c1': ['r1'], 'c2': ['r2']})
        self.assertEqual([b.source_ref for b in added], ['t1', 't2', 'r1', 'r2'])
        self.assertEqual((stats['ref_followed'], stats['ref_added']), (2, 2))
        self.assertTrue(search.call_args_list[-2].args[0].endswith('功率'))
        self.assertTrue(search.call_args_list[-1].args[0].endswith('电压'))

    def test_table_title_only_has_empty_row_head(self):
        _, stats, search, _ = self.deliver('supplement', [source('t', '表题：表8 参数：见表3')], [table('r')])
        self.assertEqual(stats['ref_added'], 1)
        self.assertEqual(search.call_args.args[0], '表3 表3')

    def test_multiple_references_share_one_budget_across_checks_and_targets(self):
        for phase in ('collect', 'supplement'):
            with self.subTest(phase=phase):
                triggers = [table('t1', 8, content='见表3'), table('t2', 9, content='见表4')]
                hits = [[table('r1', 3, content='甲' * 5000)], [table('r2', 4, content='乙' * 5000)]]
                stats = {}
                if phase == 'collect':
                    search = Mock(side_effect=[[triggers[0]], [], [triggers[1]], [], *hits])
                    added, stats = self.collect(search, targets=[('c1', 'u1'), ('c2', 'u1')],
                        check_items=[CheckItem(c, '参数', '核对参数', 's1') for c in ('c1', 'c2')])
                else:
                    search = Mock(side_effect=[[triggers[0]], [triggers[1]], *hits])
                    added = basis.supplement([('c1', 'u1', '一'), ('c2', 'u2', '二')], [], search, ref_stats=stats)
                self.assertEqual([(b.source_ref, len(b.text)) for b in added[2:]], [('r1', 2000), ('r2', 2000)])
                self.assertEqual((stats['ref_followed'], stats['ref_added']), (2, 2))

    def test_reference_identity_distinguishes_document_and_row_head(self):
        triggers = [table('t1', 8, value='功率', content='见表3'),
                    table('t2', 8, value='电压', content='见表3'),
                    table('t3', 8, value='功率', content='见表3', doc='second-manual')]
        search = Mock(side_effect=[triggers, [table('r1')], [table('r2')], [table('r3', doc='second-manual')]])
        stats = {}
        added = basis.supplement([('c1', 'u1', '参数')], [], search, ref_stats=stats)
        self.assertEqual((stats['ref_followed'], stats['ref_added']), (3, 3))
        self.assertEqual(search.call_count, 4)
        self.assertEqual([b.source_ref for b in added], ['t1', 't2', 't3', 'r1', 'r2', 'r3'])

    def test_supplement_excludes_existing_sources_even_when_the_old_text_was_truncated(self):
        old = BasisItem('b7', 'guideline', **table('old'))
        added, stats, _, _ = self.deliver('supplement', [table('t', 9, content='见表3')],
            [table('old'), table('new')], existing=[old], truncated_ids=['b7'])
        self.assertEqual([(b.basis_id, b.source_ref) for b in added], [('b8', 't'), ('b9', 'new')])
        self.assertEqual(stats['ref_added'], 1)

    def test_reference_search_failure_warns_without_interrupting_and_cancellation_propagates(self):
        for phase in ('collect', 'supplement'):
            with self.subTest(phase=phase):
                added, stats, _, warnings = self.deliver(phase, [table('t', 9, content='见表3')],
                    OSError('private provider detail'))
                self.assertEqual([b.source_ref for b in added], ['t'])
                self.assertEqual((stats['ref_followed'], stats['ref_added']), (1, 0))
                self.assertEqual(warnings, ['check_runner_kb_search_error'])
                with self.assertRaises(LLMCallCancelled):
                    self.deliver(phase, [table('t', 9, content='见表3')], LLMCallCancelled('cancelled'))

    def test_supplement_follows_before_one_rejudge_and_host_persists_both_phase_stats(self):
        for initial in (False, True):
            with self.subTest(initial=initial):
                trigger, followed = table('t', 9, content='见表3'), table('r')
                outcomes = [[trigger], [], [followed]] if initial else [[], [], [trigger], [followed]]
                model = Mock(side_effect=([{'cells': [submitted(conclusion_code='no_concern', basis_ids=['b2'])]}]
                    if initial else [{'cells': [submitted()]},
                                     {'cells': [submitted(conclusion_code='no_concern', need='', basis_ids=['b2'])]}]))
                with patch('app.services.knowledge_source_projection_service.project_receipt_refs_with_usage',
                           return_value={}) as projection:
                    result = run_table_object(None, run_id='run1', version_meta=version(), obj=object_input(),
                        user_id='actor', emit=Mock(), deps=dict(providers={}, kb_search=Mock(side_effect=outcomes),
                            cells_call=model, scope_call=Mock(return_value={'decisions': [dict(
                                unit_id='u1', scope_ids=['s1'], reason_label='纳入', reason='符合范围')]})))
                value = result['output_object']
                self.assertEqual(result['status'], 'success')
                self.assertEqual([b['source_ref'] for b in value['basis']], ['t', 'r'])
                stats = value['basis_gaps'] if initial else value['completion']['supplement']
                self.assertEqual((stats['ref_followed'], stats['ref_added']), (1, 1))
                self.assertEqual(value['cells'][0]['code'], 'no_concern')
                self.assertEqual(model.call_count, 1 if initial else 2)
                self.assertIn(followed['text'], model.call_args.args[0][1]['content'])
                self.assertEqual(projection.call_args.args[1], ['r'])
                report.validate_report(value, binding=value['binding'])

    def test_report_accepts_legacy_stats_and_rejects_invalid_reference_accounting(self):
        value = sample()
        stats = dict(triggered_cells=1, added_basis=1, changed_cells=0, rejudge_failed_calls=0)
        value['completion']['supplement'] = stats
        report.validate_report(value, binding=value['binding'])
        stats.update(ref_followed=1, ref_added=1)
        report.validate_report(value, binding=value['binding'])
        for fields in [dict(ref_added=2), dict(ref_followed=0), dict(ref_added=-1),
                       dict(ref_added=True), dict(ref_followed='1'), dict(ref_followed=1, triggered_cells=0, added_basis=0, ref_added=0)]:
            value['completion']['supplement'] = {**stats, **fields}
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, 'accounting_invalid'):
                report.validate_report(value, binding=value['binding'])
