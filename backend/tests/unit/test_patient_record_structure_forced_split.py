"""patient_document_structure/5: letterhead-type cuts, fee titles, and carrying over /4 model answers."""
from tests.support import test_env  # noqa: F401
import copy
import itertools
import unittest
from unittest.mock import patch

from app.services import patient_record_structure as s
from tests.unit.test_patient_record_structure import unit
from tests.unit.test_patient_record_structure_fix1 import strong_signal_double

META = {'llm_mode': 'remote_exact', 'model_name': 'qwen3.8-27b', 'resolved_model_name': 'qwen3.8-27b'}
FEE_TABLE = '项目名称 单价 数量 金额\n' + '某项目 1.00 2 2.00\n' * 20


def placed(uid, text, page=1, kind='paragraph', top=50):
    """A unit with page geometry, so the header cluster is located by position."""
    u = unit(uid, text, page, kind)
    u['coordinates'] = {'visual_bbox': [10, top, 500, top + 20], 'geometry': {'display_height': 1000}}
    return u


def project(pages):
    raw = [({'selected_source': 'ocr'}, us) for us in pages]
    with patch.object(s, 'page_reading_view', side_effect=lambda t, us: {'units': copy.deepcopy(us)}):
        return s.reading_input(raw)


def finish(state, units, model):
    while not state.get('complete'):
        state = s.advance(state, units, 'offline', {}, model)
    return state


def no_boundary_model(task, context, *args):
    if task == s.BOUNDARY_TASK:
        raise AssertionError('boundary model must not be asked: ' + str([c['unit_id'] for c in context['candidates']]))
    return strong_signal_double(task, context, *args)


def continue_everything(task, context, *args):
    # The old failure: the boundary model judged the fee page to continue the report.
    if task == s.BOUNDARY_TASK:
        return {'decisions': [{'unit_id': c['unit_id'], 'decision': 'continue'} for c in context['candidates']]}, META
    return strong_signal_double(task, context, *args)


def report_page(start):
    return [placed(start, '示例市人民医院'), placed(start + 1, '病理检查报告单', top=80),
            placed(start + 2, '姓名：某某', top=120), placed(start + 3, '检查所见' * 30, top=300)]


class FeeTitleTests(unittest.TestCase):
    def test_fee_titles_are_titles_and_typed_by_rule(self):
        for title in ('住院患者费用汇总', '费用汇总明细清单', '费用明细清单', '住院费用清单', '费用汇总单', '费用清单-明细'):
            with self.subTest(title=title):
                self.assertEqual(s.title_text(unit(0, title)), title)
                self.assertEqual(s.rule_type([unit(0, title)]), '费用清单')
        # Narrative mentions still never become titles.
        self.assertEqual(s.title_text(unit(0, '请核对住院患者费用汇总')), '')

    def _assert_fee_cut(self, fee_page, source):
        units, roles = project([report_page(0), fee_page])
        fee_first = next(u for u in units if u['page_no'] == 2)
        self.assertEqual(fee_first['header_title_source'], source)
        state = finish(s.initial_state(units, roles), units, continue_everything)
        self.assertEqual([(n['start_page'], n['end_page'], n['document_type']) for n in state['nodes']],
                         [(1, 1, '检查报告'), (2, 2, '费用清单')])
        self.assertEqual(state['nodes'][1]['boundary_source'], 'rule')
        self.assertEqual(state['forced'], [fee_first['unit_id']])

    def test_summary_title_with_four_column_table_is_cut_from_preceding_report(self):
        # "住院患者费用汇总": was neither a title nor a >=5-column form change.
        self._assert_fee_cut([placed(10, '住院患者费用汇总', 2), placed(11, '住院号：1', 2, top=90),
                              placed(12, FEE_TABLE, 2, 'table', top=150)], 'letterhead')

    def test_title_embedded_in_table_first_row_is_cut(self):
        self._assert_fee_cut([placed(10, '费用汇总明细清单\n姓名：某某\n' + FEE_TABLE, 2, 'table', top=40)], 'embedded_table')

    def test_title_without_geometry_is_cut(self):
        units, roles = project([[unit(0, '病理检查报告单'), unit(1, '检查所见' * 30)],
                                [unit(2, '费用明细清单', 2), unit(3, FEE_TABLE, 2, 'table')]])
        self.assertEqual(units[2]['header_title_source'], 'top_lines')
        state = finish(s.initial_state(units, roles), units, continue_everything)
        self.assertEqual([n['document_type'] for n in state['nodes']], ['检查报告', '费用清单'])


class ForcedCutTests(unittest.TestCase):
    def test_families_are_derived_from_type_names(self):
        pairs = {frozenset(p) for p in itertools.combinations(s.TYPES, 2) if s.same_family(*p)}
        self.assertEqual(pairs, {frozenset(p) for p in (
            ('首次病程记录', '日常病程记录'), ('首次病程记录', '术后首次病程记录'), ('日常病程记录', '术后首次病程记录'),
            ('医嘱单（长期）', '医嘱单（临时）'), ('医嘱单（长期）', '医嘱单'), ('医嘱单（临时）', '医嘱单'))})

    def test_same_family_letterheads_are_left_to_the_model(self):
        for first, second in (('长期医嘱单', '临时医嘱单'), ('首次病程记录', '病程记录'), ('医嘱单', '长期医嘱单')):
            with self.subTest(first=first, second=second):
                units, roles = project([[placed(0, first), placed(1, '内容' * 30, top=300)],
                                        [placed(2, second, 2), placed(3, '内容' * 30, 2, top=300)]])
                state = s.initial_state(units, roles)
                self.assertEqual(state['forced'], [])
                self.assertEqual([units[i]['unit_id'] for job in state['jobs'] for i in job['targets']], ['2'])

    def test_continuation_pages_are_not_cut(self):
        # No letterhead title on page 2, and the same template on page 3: neither forces.
        units, roles = project([[placed(0, '入院记录'), placed(1, '现病史' * 30, top=300)],
                                [placed(2, '既往史' * 30, 2, top=300)],
                                [placed(3, '入院记录', 3), placed(4, '体格检查' * 30, 3, top=300)]])
        state = finish(s.initial_state(units, roles), units, continue_everything)
        self.assertEqual(state['forced'], [])
        self.assertEqual(len(state['nodes']), 1)

    def test_forced_title_is_never_split_from_its_body_by_a_same_page_candidate(self):
        units = [{**unit(0, '入院记录'), 'header_title': '入院记录', 'header_title_source': 'letterhead'},
                 unit(1, '正文' * 30),
                 {**unit(2, '出院记录', 2), 'header_title': '出院记录', 'header_title_source': 'letterhead'},
                 unit(3, '出院小结', 2), unit(4, '正文' * 30, 2)]
        self.assertIn('heading', s.signals(units, 3))
        state = s.initial_state(units, {})
        self.assertEqual(state['forced'], ['2'])
        self.assertEqual(state['jobs'], [])
        state = finish(state, units, no_boundary_model)
        self.assertEqual([n['unit_ids'] for n in state['nodes']], [['0', '1'], ['2', '3', '4']])

    def test_candidate_opening_the_title_cluster_becomes_the_rule_cut(self):
        # A same-page date/title cluster opened before the typed unit: the document starts at the cluster.
        units = [{**unit(0, '入院记录'), 'header_title': '入院记录', 'header_title_source': 'letterhead'},
                 unit(1, '正文' * 30),
                 unit(2, '2024-07-10 17:25', 2),
                 {**unit(3, '出院记录', 2), 'header_title': '出院记录', 'header_title_source': 'letterhead'},
                 unit(4, '正文' * 30, 2)]
        self.assertIn('record_start', s.signals(units, 2))
        state = s.initial_state(units, {})
        self.assertEqual((state['forced'], state['jobs']), (['2'], []))
        state = finish(state, units, no_boundary_model)
        self.assertEqual([n['unit_ids'] for n in state['nodes']], [['0', '1'], ['2', '3', '4']])
        self.assertEqual(state['nodes'][1]['boundary_source'], 'rule')

    def test_model_types_still_never_create_boundaries(self):
        units = [unit(0, '未知表单'), unit(1, '正文' * 30), unit(2, '另一未知', 2), unit(3, '正文' * 30, 2)]
        state = s.initial_state(units, {})
        self.assertEqual(state['forced'], [])


class CarryOverTests(unittest.TestCase):
    def units(self):
        return [unit(0, '入院记录'), unit(1, '正文' * 30), unit(2, '甲类表单', 2), unit(3, '正文' * 30, 2),
                unit(4, '乙类表单', 3), unit(5, '正文' * 30, 3)]

    def prior(self, decisions, nodes, degraded=0):
        return {'structure_id': 'old', 'state': {'ruleset': 'patient_document_structure/4', 'complete': True,
                'decisions': decisions, 'nodes': nodes, 'boundary_degraded_count': degraded}}

    def old_nodes(self, source='model'):
        return [{'unit_ids': ['0', '1'], 'document_type': '入院记录', 'type_source': 'rule'},
                {'unit_ids': ['2', '3'], 'document_type': '告知书', 'type_source': source},
                {'unit_ids': ['4', '5'], 'document_type': '证明', 'type_source': source}]

    def calls(self):
        seen = []
        def model(task, context, *args):
            seen.append((task, [c['unit_id'] for c in context.get('candidates', [])]))
            if task == s.BOUNDARY_TASK:
                return {'decisions': [{'unit_id': c['unit_id'], 'decision': 'new'} for c in context['candidates']]}, META
            return {'document_type': '未识别'}, META
        return seen, model

    def test_stored_answers_are_reused_without_model_calls(self):
        units = self.units()
        state = s.initial_state(units, {}, prior=self.prior({'2': 'new', '4': 'new'}, self.old_nodes()))
        self.assertEqual(state['jobs'], [])
        seen, model = self.calls()
        state = finish(state, units, model)
        self.assertEqual(seen, [])
        self.assertEqual([n['document_type'] for n in state['nodes']], ['入院记录', '告知书', '证明'])
        self.assertEqual(state['inherited'], {'from_structure_id': 'old', 'from_ruleset': 'patient_document_structure/4',
                                              'boundary_decisions': 2, 'type_documents': 2})

    def test_missing_decision_and_degraded_type_go_to_the_model(self):
        units = self.units()
        nodes = self.old_nodes()
        nodes[2]['type_source'] = 'model_degraded'
        state = s.initial_state(units, {}, prior=self.prior({'2': 'new'}, nodes))
        seen, model = self.calls()
        state = finish(state, units, model)
        self.assertEqual(seen, [(s.BOUNDARY_TASK, ['4']), (s.TYPE_TASK, [])])
        self.assertEqual(state['inherited']['boundary_decisions'], 1)
        self.assertEqual(state['inherited']['type_documents'], 1)

    def test_changed_span_is_retyped(self):
        units = self.units()
        nodes = self.old_nodes()
        nodes[1]['unit_ids'] = ['2']  # different page span than the new document
        state = s.initial_state(units, {}, prior=self.prior({'2': 'new', '4': 'new'}, nodes))
        seen, model = self.calls()
        finish(state, units, model)
        self.assertEqual([task for task, _ in seen], [s.TYPE_TASK])

    def test_uncertain_from_a_degraded_window_is_asked_again(self):
        units = self.units()
        state = s.initial_state(units, {}, prior=self.prior({'2': 'uncertain', '4': 'new'}, self.old_nodes(), degraded=1))
        self.assertEqual([units[i]['unit_id'] for job in state['jobs'] for i in job['targets']], ['2'])
        state = s.initial_state(units, {}, prior=self.prior({'2': 'uncertain', '4': 'new'}, self.old_nodes(), degraded=0))
        self.assertEqual(state['jobs'], [])

    def test_no_prior_asks_everything_and_inheritance_is_pinned_to_the_previous_ruleset(self):
        units = self.units()
        state = s.initial_state(units, {})
        self.assertNotIn('inherited', state)
        self.assertEqual([units[i]['unit_id'] for job in state['jobs'] for i in job['targets']], ['2', '4'])
        self.assertEqual(s.RULESET, 'patient_document_structure/5')
        self.assertEqual(s.INHERITS_FROM, {'patient_document_structure/5': 'patient_document_structure/4'})
        # advance() rebuilding from a foreign ruleset never inherits.
        rebuilt = s.advance({'ruleset': 'patient_document_structure/4'}, units, 'v', {}, self.calls()[1])
        self.assertNotIn('inherited', rebuilt)


if __name__ == '__main__':
    unittest.main()
