"""Host same-name groups in record writing: pure core, adapters, runtime delivery and budget withdrawal.

Synthetic rows and transport only: no database, no real model, no patient data.
"""
from tests.support import test_env  # noqa: F401

from datetime import date
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from app.services.material_blocks import object_groups as core, record_writing as writing
from tests.unit.test_record_writing_date_slice import (
    ANCHOR, BudgetTests, LT, TM, bodies, decl, draft_context_only, run, sizes, slice_engine,
)

D = date.fromisoformat
LABELS = {'x': dict(name='记录', interval='区间记录', point='单日记录')}
ON = {writing.OBJECT_GROUPS_ENV: 'true'}


def iv(name, start, end, ref, obj='x', shown=('1片',)):
    return dict(object=obj, kind=core.INTERVAL, name=name, ref=ref, start=start and D(start), end=end and D(end),
        shown=list(shown))


def pt(name, day, ref, obj='x', shown=()):
    return dict(object=obj, kind=core.POINT, name=name, ref=ref, day=day and D(day), shown=list(shown))


class CoreTests(unittest.TestCase):
    """Review P1-1/P1-2: only recomputable record facts, no use/stop/duplicate conclusion."""

    def test_same_range_and_partial_overlap(self):
        [g], _ = core.build([iv('甲', '2025-11-19', '2025-11-25', 'S5'), iv('甲', '2025-11-19', '2025-11-25', 'S9')])
        self.assertEqual(g['overlaps'], [dict(range=['2025-11-19', '2025-11-25'], days=7, refs=['S5', 'S9'])])
        [g], _ = core.build([iv('乙', '2025-11-13', '2025-11-24', 'S1'), iv('乙', '2025-11-21', '2025-11-25', 'S2')])
        self.assertEqual(g['overlaps'][0]['range'], ['2025-11-21', '2025-11-24'])
        line, refs = core.render(g, LABELS['x'])
        self.assertIn('日期区间相交：2025-11-21至2025-11-24（S1、S2）', line)
        self.assertIn('最晚结束日为 2025-11-25（S2）', line)
        self.assertEqual(refs, ['S1', 'S2'])

    def test_same_day_touch_is_listed_on_its_own_never_dropped(self):
        [g], _ = core.build([iv('丙', '2025-11-13', '2025-11-17', 'S3'), iv('丙', '2025-11-17', '2025-11-19', 'S4')])
        self.assertEqual((g['overlaps'], g['touches']), ([], [dict(day='2025-11-17', ended='S3', started='S4')]))
        line, _ = core.render(g, LABELS['x'])
        self.assertIn('S3 的结束日与 S4 的开始日同为 2025-11-17', line)
        self.assertIn('最晚结束日为 2025-11-19（S4）', line)
        for word in ('同时', '停用', '已停', '交接', '重复', '没有'):
            self.assertNotIn(word, line)

    def test_disjoint_shared_ranges_are_split(self):
        entries = [iv('丁', '2025-01-01', '2025-01-03', 'S1'), iv('丁', '2025-01-02', '2025-01-03', 'S2'),
                   iv('丁', '2025-01-01', '2025-01-10', 'S3'), iv('丁', '2025-01-08', '2025-01-09', 'S4')]
        [g], _ = core.build(entries)
        self.assertEqual([o['range'] for o in g['overlaps']], [['2025-01-01', '2025-01-03'], ['2025-01-08', '2025-01-09']])
        self.assertEqual(g['overlaps'][1]['refs'], ['S3', 'S4'])

    def test_gap_then_same_name_again(self):
        [g], _ = core.build([iv('戊', '2024-12-30', '2024-12-31', 'S1'), iv('戊', '2025-01-02', '2025-01-05', 'S2'),
                             iv('戊', '2025-01-06', '2025-01-07', 'S3')])
        self.assertEqual(g['gaps'], [dict(ended='S1', end='2024-12-31', started='S2', start='2025-01-02')])
        self.assertIn('S1 结束于 2024-12-31，之后 S2 于 2025-01-02 另有同名区间记录', core.render(g, LABELS['x'])[0])

    def test_points_are_listed_with_their_days(self):
        [g], _ = core.build([pt('己', '2024-12-31', 'S7'), pt('己', '2025-01-01', 'S8')])
        line, refs = core.render(g, LABELS['x'])
        self.assertIn('己（单日记录 2 条）：S7 2024-12-31；S8 2025-01-01。', line)
        self.assertEqual(refs, ['S7', 'S8'])

    def test_single_rows_are_not_listed(self):
        self.assertEqual(core.listing([iv('甲', '2025-01-01', '2025-01-02', 'S1'), pt('乙', '2025-01-01', 'S2')],
                                      LABELS)['lines'], [])

    def test_bad_dates_mark_the_group_and_drop_the_latest_end(self):
        for bad in (iv('甲', '2025-11-14', '2025-11-13', 'S2'), iv('甲', None, '2025-11-13', 'S2'), pt('甲', None, 'S2')):
            with self.subTest(bad=bad):
                [g], _ = core.build([iv('甲', '2025-11-10', '2025-11-20', 'S1'), bad])
                line, refs = core.render(g, LABELS['x'])
                self.assertIn('S2 1片 日期无法核对' if bad['kind'] == core.INTERVAL else 'S2 日期无法核对', line)
                self.assertIn('本组有 1 条日期或内容无法核对', line)
                self.assertNotIn('最晚结束日', line)
                self.assertEqual(refs, ['S1', 'S2'])

    def test_unknown_names_are_counted_and_drop_every_latest_end(self):
        listed = core.listing([iv('甲', '2025-11-10', '2025-11-20', 'S1'), iv('甲', '2025-11-10', '2025-11-12', 'S2'),
                               iv(None, '2025-11-21', '2025-11-22', 'S3'), iv('甲', '2025-11-21', '2025-11-22', None)],
                              LABELS)
        self.assertEqual(listed['unnamed'], 2)
        self.assertEqual(listed['lines'][0], '另有 2 条记录名称或内容无法核对，未归入任何组，可能与下列同名，请按原文核对。')
        self.assertNotIn('最晚结束日', listed['lines'][1])
        self.assertEqual(listed['refs'], ['S1', 'S2'])

    def test_name_key_folds_only_whitespace_and_width(self):
        self.assertEqual(core.name_key(' 氯化钾　颗 粒 '), '氯化钾颗粒')
        self.assertEqual(core.name_key('ＡＢＣ１０mg'), 'ABC10mg')
        self.assertNotEqual(core.name_key('ABC'), core.name_key('abc'))
        self.assertNotEqual(core.name_key('维立西呱'), core.name_key('维立西呱片'))
        self.assertIsNone(core.name_key('  '))

    def test_whole_groups_by_priority_within_limits_and_the_tail_counts_the_rest(self):
        entries = [pt('点', '2025-01-01', f'P{i}') for i in range(3)]
        entries += [iv('叠', '2025-01-01', '2025-01-05', 'A1'), iv('叠', '2025-01-03', '2025-01-06', 'A2')]
        entries += [iv('隔', '2025-01-01', '2025-01-02', 'B1'), iv('隔', '2025-01-05', '2025-01-06', 'B2')]
        full = core.listing(entries, LABELS)
        self.assertEqual([line[0] for line in full['lines']], ['叠', '隔', '点'])
        self.assertEqual((full['groups'], full['listed'], full['cut']), (3, 3, False))
        first = len(full['lines'][0])
        small = core.listing(entries, LABELS, max_chars=first + 5)
        self.assertEqual(small['lines'], [full['lines'][0], '另有 2 组同名记录未列出，请按原文核对。'])
        self.assertEqual(small['refs'], ['A1', 'A2'])
        self.assertEqual(core.listing(entries, LABELS, max_refs=4)['refs'], ['A1', 'A2', 'B1', 'B2'])

    def test_an_oversized_single_group_is_cut_and_says_so(self):
        entries = [iv('大', f'2025-01-{d:02d}', f'2025-01-{d+1:02d}', f'S{d}') for d in range(1, 21)]
        listed = core.listing(entries, LABELS, max_chars=300)
        self.assertTrue(listed['cut'])
        self.assertLessEqual(listed['chars'], 300)
        line = listed['lines'][0]
        self.assertIn('未列全：本组另有', line)
        self.assertNotIn('最晚结束日', line)
        self.assertNotIn('另有同名', line)  # a gap read from a prefix could be filled by an unlisted row
        self.assertEqual(len(listed['refs']), 20 - int(line.split('本组另有 ')[1].split(' ')[0]))
        cut_by_refs = core.listing(entries, LABELS, max_refs=5)
        self.assertEqual(cut_by_refs['refs'], ['S1', 'S2', 'S3', 'S4', 'S5'])

    def test_core_knows_no_object(self):
        source = Path(core.__file__).read_text()
        for word in ('MEDICATION', 'TREATMENT', 'LAB_ITEM', 'FEE', '收费', '用药', '药', '检验', '医嘱', '出院'):
            self.assertNotIn(word, source)


class AdapterGeneralityTests(unittest.TestCase):
    """R16/R42: the same core with only a different declaration (not wired in this PR)."""

    def test_lab_items_keyed_by_code_not_by_name(self):
        labels = {'lab': dict(name='检验结果', interval='区间', point='检验')}
        rows = [dict(code='RDWCV', ref='S1'), dict(code='RDWSD', ref='S2'), dict(code='RDWCV', ref='S3')]
        listed = core.listing([pt(r['code'], '2025-01-01', r['ref'], obj='lab') for r in rows], labels)
        self.assertEqual((listed['groups'], listed['refs']), (1, ['S1', 'S3']))
        # Keyed by the shared display name instead, the two different items would merge: the key is the adapter's.
        by_name = core.listing([pt('红细胞分布宽度', '2025-01-01', r['ref'], obj='lab') for r in rows], labels)
        self.assertEqual(by_name['refs'], ['S1', 'S2', 'S3'])

    def test_treatment_orders_same_day(self):
        labels = {'treat': dict(name='治疗医嘱', interval='长期治疗', point='临时治疗')}
        listed = core.listing([pt('纤维支气管镜检查', '2025-01-01', f'S{i}', obj='treat') for i in range(3)], labels)
        self.assertIn('（临时治疗 3 条）：S0 2025-01-01；S1 2025-01-01；S2 2025-01-01。', listed['lines'][0])

    def test_synthetic_charge_rows(self):
        labels = {'fee': dict(name='收费明细', interval='区间', point='计费')}
        listed = core.listing([pt('CODE-1', '2025-01-01', 'F1', obj='fee'), pt('CODE-1', '2025-01-01', 'F2', obj='fee'),
                               pt('CODE-2', '2025-01-01', 'F3', obj='fee')], labels)
        self.assertEqual(listed['refs'], ['F1', 'F2'])
        self.assertTrue(listed['lines'][0].startswith('CODE-1（计费 2 条）'))

    def test_objects_never_merge(self):
        labels = {'a': LABELS['x'], 'b': LABELS['x']}
        listed = core.listing([pt('同名', '2025-01-01', 'S1', obj='a'), pt('同名', '2025-01-01', 'S2', obj='b')], labels)
        self.assertEqual(listed['groups'], 0)


def long_order(name, start, end, dose='1片', extra=''):
    return (f'# 药品信息\n- 药品名称: {name}\n- 剂量: {dose}\n- 给药途径: 口服\n- 给药频次: qd\n'
            f'- 医嘱开始日期: {start}\n- 医嘱结束日期: {end}{extra}')


def temp_order(name, day, dose='5mg'):
    return f'# 药品信息\n- 药品名称: {name}\n- 剂量: {dose}\n- 给药途径: 静推\n- 给药频次: 临时\n- 执行日期: {day}'


ROWS = [('病程记录：入院第一天一般情况可。', None, '2026-08-25'),
        (long_order('甲药', '2026-08-25', '2026-08-28', '50mg'), LT, '2026-08-25'),
        (long_order('甲药', '2026-08-26', '2026-08-28', '100mg'), LT, '2026-08-26'),
        (long_order('乙药', '2026-08-25', '2026-08-26 10:00'), LT, '2026-08-25'),
        (long_order('乙药', '2026-08-26', '2026-08-29'), LT, '2026-08-26'),
        (temp_order('丙药', '2026-08-25'), TM, '2026-08-25'),
        (temp_order('丙 药', '2026-08-26'), TM, '2026-08-26'),
        (long_order('丁药', '2026-08-25', '2026-08-26'), LT, '2026-08-25')]


def group_engine(rows=ROWS, slices=None, *, enabled=True, windowed=False):
    e = slice_engine(rows, slices=slices, windowed=windowed)
    if enabled:
        e.find_object_groups(e.batches[0])
    return e


def prepare(e, env=ON):
    """The real prepare over the engine's originals, with the switch as given."""
    e.reader.read.side_effect = [dict(items=[dict(item)], complete=True) for item in e.originals]
    with patch.dict(os.environ, env), patch.object(writing.full_read, 'verify_originals'), \
            patch.object(writing.RecordWriting, 'slice_anchor', return_value=(ANCHOR, None)):
        e.original_aliases, e.original_index, e.source_claims = {}, {}, {}
        e.originals = []
        e.prepare()
    return e


def limited(slices=None, *, enabled=True, max_input=None, max_total=None, windowed=False, rows=ROWS):
    e = group_engine(rows, slices, enabled=enabled, windowed=windowed)
    e.budget.use_host_direct_close_input_reserve()
    if max_input is not None:
        e.budget.max_input = max_input
    e.budget.max_total_input = max_total
    return e


class AdapterTests(unittest.TestCase):
    def test_medication_rows_are_read_from_their_own_labelled_lines(self):
        e = group_engine()
        listed = e.object_groups
        self.assertEqual((listed['groups'], listed['listed'], listed['unnamed']), (3, 3, 0))
        self.assertEqual(listed['refs'], ['S2', 'S3', 'S4', 'S5', 'S6', 'S7'])
        joined = '\n'.join(listed['lines'])
        self.assertIn('甲药（长期医嘱 2 条）：S2 50mg 口服 qd 2026-08-25至2026-08-28；S3 100mg 口服 qd 2026-08-26至2026-08-28。'
                      '日期区间相交：2026-08-26至2026-08-28（S2、S3）。', joined)
        self.assertIn('S4 的结束日与 S5 的开始日同为 2026-08-26', joined)
        self.assertIn('丙药（临时医嘱 2 条）：S6 5mg 静推 临时 2026-08-25；S7 5mg 静推 临时 2026-08-26。', joined)
        self.assertNotIn('丁药', joined)
        step = next(s for s in e.steps if s['step'] == 'record_writing_object_groups')
        self.assertEqual((step['rows'], step['groups'], step['refs']), (7, 3, 6))

    def test_split_rows_or_repeated_labels_are_unverifiable(self):
        rows = list(ROWS)
        rows[2] = (long_order('甲药', '2026-08-26', '2026-08-28') + '\n- 药品名称: 甲药', LT, '2026-08-26')
        e = slice_engine(rows)
        e.manifest['units'][1]['row_complete'] = False
        with patch.dict(os.environ, ON):
            e.find_object_groups(e.batches[0])
        self.assertEqual(e.object_groups['unnamed'], 2)
        self.assertNotIn('S2', e.object_groups['refs'])
        self.assertTrue(e.object_groups['lines'][0].startswith('另有 2 条用药医嘱名称或内容无法核对'))

    def test_switch_is_strict_and_off_by_default(self):
        with patch.dict(os.environ, {writing.OBJECT_GROUPS_ENV: ''}):
            self.assertFalse(writing.object_groups_enabled())
        with patch.dict(os.environ, {writing.OBJECT_GROUPS_ENV: 'yes'}), self.assertRaises(ValueError):
            writing.object_groups_enabled()


class RuntimeTests(unittest.TestCase):
    def test_off_keeps_requests_steps_and_report_byte_identical(self):
        for slices in (None, {'ticketing': [decl(LT, TM)]}):
            with self.subTest(slices=slices):
                base = prepare(slice_engine(ROWS, slices=slices), {})
                os.environ.pop(writing.OBJECT_GROUPS_ENV, None)
                base_result, base_calls = run(base)
                e = prepare(slice_engine(ROWS, slices=slices), {writing.OBJECT_GROUPS_ENV: 'false'})
                result, calls = run(e)
                self.assertIsNone(e.object_groups)
                self.assertEqual(calls, base_calls)
                untimed = lambda steps: [{k: v for k, v in s.items() if k != 'seconds'} for s in steps]
                self.assertEqual(untimed(e.steps), untimed(base.steps))
                self.assertEqual(json.dumps(result['output_object'], sort_keys=True, default=str),
                                 json.dumps(base_result['output_object'], sort_keys=True, default=str))

    def test_off_engine_is_unchanged_on_a_mda_record(self):
        base, base_calls = run(slice_engine(ROWS))
        e = slice_engine(ROWS)
        result, calls = run(e)
        self.assertEqual(calls, base_calls)
        self.assertEqual(json.dumps(result['output_object'], sort_keys=True, default=str),
                         json.dumps(base['output_object'], sort_keys=True, default=str))
        self.assertFalse(any('object_groups' in s['step'] for s in e.steps))

    def test_every_section_request_carries_the_groups_and_the_report_freezes_delivery(self):
        e = group_engine()
        result, calls = run(e)
        listed = [b for b in bodies(calls) if 'object_groups' in b]
        self.assertEqual([b['sections'][0]['key'] for b in listed], ['context', 'ticketing', 'handoff'])
        refs = [row['ref'] for row in listed[0]['materials'] if row['ref'] not in e.run_input_rows]
        self.assertEqual(refs[:6], e.object_groups['refs'])
        self.assertTrue(all(writing.OBJECT_GROUPS_INSTRUCTION in c[0]['content'] for c in calls))
        rw = result['output_object']['record_writing']
        frozen = rw['object_groups']
        self.assertEqual((frozen['delivered'], frozen['sections_carried'], frozen['withdrawals']),
                         ('complete', ['context', 'ticketing', 'handoff'], []))
        self.assertTrue(all(p['object_groups']['refs_sent'] == e.object_groups['refs'] for p in rw['generation_parts']))
        self.assertNotIn('lines', frozen)
        self.assertIn('S6', rw['source_claims'])  # listed originals stay resolvable after the seal

    def test_whole_mode_and_slices_side_by_side(self):
        e = group_engine(slices={'ticketing': [decl(TM)]})
        e.generation_mode = 'whole'
        body = e.generation_batch()['body']
        self.assertEqual(list(body)[-2:], ['date_slices', 'object_groups'])
        self.assertNotIn('object_groups', e.batches[0]['body'])

    def test_pdf_record_has_no_groups(self):
        e = slice_engine(ROWS)
        e.context['source_kind'] = 'pdf'
        e.reader.read.side_effect = [dict(items=[dict(item)], complete=True) for item in e.originals]
        with patch.dict(os.environ, ON), patch.object(writing.full_read, 'verify_originals'):
            e.original_aliases, e.original_index, e.source_claims, e.originals = {}, {}, {}, []
            e.prepare()
        self.assertIsNone(e.object_groups)

    def test_prepare_drops_the_groups_first_and_keeps_the_slices_when_that_suffices(self):
        e = group_engine(slices={'ticketing': [decl(LT, TM)]})
        schemas = e.generation_tools()
        e.groups_hold = True
        lean = [e.request_size(e.generation_messages(s.key), schemas) for s in e.shape.sections]
        e.groups_hold = False
        e.budget.max_input = max(lean)
        prepare(e)
        self.assertEqual(e.draft_batches, [])
        self.assertEqual(e.object_groups['withdrawals'], [dict(stage='prepare', sections=None)])
        self.assertEqual(e.date_slices[0].get('withdrawn_at'), None)
        body = e.generation_batch('ticketing')['body']
        self.assertIn('date_slices', body)
        self.assertNotIn('object_groups', body)

    def test_prepare_drops_both_when_only_the_plain_task_fits(self):
        e = group_engine(slices={'ticketing': [decl(LT, TM)]})
        schemas = e.generation_tools()
        e.slice_hold = True
        plain = [e.request_size(e.generation_messages(s.key), schemas) for s in e.shape.sections]
        e.slice_hold = False
        e.budget.max_input = max(plain)
        prepare(e)
        self.assertEqual(e.draft_batches, [])
        self.assertEqual(e.object_groups['withdrawals'], [dict(stage='prepare', sections=None)])
        self.assertEqual(e.date_slices[0]['withdrawn_at'], 'prepare')
        self.assertNotIn('object_groups', e.generation_batch('ticketing')['body'])


def draft_all(ref, system):
    if writing.DRAFT_SUPPLEMENT in system:
        return '{"sections":{}}'
    return writing.encoded(dict(sections={key: ['整理。[' + ref + ']'] for key in ('context', 'ticketing', 'handoff')}))


class WindowedTests(unittest.TestCase):
    def test_drafts_never_carry_groups_and_composition_does(self):
        e = group_engine(windowed=True)
        result, calls = run(e, draft_all)
        self.assertFalse(any('object_groups' in b for b in bodies(calls) if 'drafts' not in b))
        composed = [b for b in bodies(calls) if 'drafts' in b]
        self.assertTrue(composed)
        self.assertTrue(all(set(e.object_groups['refs']) <= {r['ref'] for r in b['materials']} for b in composed))
        self.assertEqual(result['output_object']['record_writing']['object_groups']['delivered'], 'complete')

    def test_groups_alone_never_make_an_undrafted_section_compose_or_skip_its_supplement(self):
        _, base = run(slice_engine(ROWS, windowed=True), draft_context_only)
        e = group_engine(windowed=True)
        result, calls = run(e, draft_context_only)
        supplements = [c for c in calls if writing.DRAFT_SUPPLEMENT in c[0]['content']]
        self.assertEqual(len(supplements), len([c for c in base if writing.DRAFT_SUPPLEMENT in c[0]['content']]))
        self.assertTrue(supplements)
        handoff = [b for b in bodies(calls) if 'drafts' in b and b['sections'][0]['key'] == 'handoff']
        base_handoff = [b for b in bodies(base) if 'drafts' in b and b['sections'][0]['key'] == 'handoff']
        self.assertEqual(len(handoff), len(base_handoff))


GROUP_BIG = [(f'病程记录第{i}段：' + '一般情况可。' * 120, None, '2026-08-26') for i in range(4)] + [
    (long_order('甲药', f'2026-08-2{5 + i % 2}', '2026-08-28', extra='\n- 备注: ' + '用法说明。' * 120), LT, '2026-08-25')
    for i in range(4)]


class BudgetTests_(unittest.TestCase):
    """Review P1-3: the five paths; whatever the groups cost, a run the baseline completes still completes."""

    def test_drafting_reserve_drops_the_groups_and_matches_the_baseline(self):
        cap = BudgetTests.needed(self, GROUP_BIG)
        base = slice_engine(GROUP_BIG, windowed=True)
        e = group_engine(GROUP_BIG, windowed=True)
        for engine_ in (base, e):
            engine_.budget.use_host_direct_close_input_reserve()
            engine_.budget.max_total_input = cap
        base_result, base_calls = run(base, draft_context_only)
        result, calls = run(e, draft_context_only)
        rw = result['output_object']['record_writing']
        self.assertIsNone(rw['stop_reason'])
        self.assertEqual(rw['object_groups']['withdrawals'], [dict(stage='drafting', sections=None)])
        self.assertEqual(rw['object_groups']['delivered'], 'not_sent')
        self.assertEqual(bodies(calls), bodies(base_calls))
        self.assertEqual([s['completed'] for s in rw['sections']],
                         [s['completed'] for s in base_result['output_object']['record_writing']['sections']])

    def test_drafting_reserve_keeps_the_author_slices_when_dropping_the_groups_suffices(self):
        slices = {'handoff': [decl(LT)]}
        cap = BudgetTests.needed(self, GROUP_BIG, slices)
        e = group_engine(GROUP_BIG, slices=slices, windowed=True)
        e.budget.use_host_direct_close_input_reserve()
        e.budget.max_total_input = cap
        result, _ = run(e, draft_context_only)
        rw = result['output_object']['record_writing']
        self.assertIsNone(rw['stop_reason'])
        self.assertEqual(rw['object_groups']['withdrawals'], [dict(stage='drafting', sections=None)])
        self.assertEqual(rw['date_slices'][0]['delivered'], 'complete')

    def cumulative_case(self, *, windowed, draft=None, reask=()):
        with patch.object(writing.RecordWriting, 'draft_limit', return_value=None):
            base = limited(enabled=False, windowed=windowed)
            run(base, draft, charge=True, reask=reask)
            total = base.budget.total_input
            listed = limited(windowed=windowed)
            run(listed, draft, charge=True, reask=reask)
            needed = listed.budget.total_input
            self.assertGreater(needed, total)
            for cap in (total, (total + needed) // 2, needed - 1):
                with self.subTest(cap=cap):
                    base = limited(enabled=False, max_total=cap, windowed=windowed)
                    base_result, _ = run(base, draft, charge=True, reask=reask)
                    e = limited(max_total=cap, windowed=windowed)
                    result, _ = run(e, draft, charge=True, reask=reask)
                    base_rw, rw = (r['output_object']['record_writing'] for r in (base_result, result))
                    self.assertTrue(base_rw['completed'], base_rw['stop_reason'])
                    self.assertIsNone(rw['stop_reason'])
                    self.assertTrue(rw['completed'])
                    self.assertTrue(rw['object_groups']['withdrawals'])
                    self.assertTrue(all(w['stage'] == 'composition' for w in rw['object_groups']['withdrawals']))
            roomy = limited(max_total=2 * needed, windowed=windowed)
            roomy_result, _ = run(roomy, draft, charge=True, reask=reask)
        roomy_rw = roomy_result['output_object']['record_writing']
        self.assertTrue(roomy_rw['completed'])
        self.assertEqual((roomy_rw['object_groups']['delivered'], roomy_rw['object_groups']['withdrawals']),
                         ('complete', []))

    def test_direct_composition_never_takes_the_room_a_later_section_needs(self):
        self.cumulative_case(windowed=False)

    def test_format_reask_of_a_later_section_does_not_cost_it(self):
        self.cumulative_case(windowed=False, reask={'handoff'})

    def test_format_reask_of_the_first_section_does_not_cost_the_last(self):
        self.cumulative_case(windowed=False, reask={'context'})

    def test_windowed_composition_never_takes_later_room(self):
        self.cumulative_case(windowed=True, draft=draft_all)

    def test_per_request_cap_at_send_time_drops_groups_and_matches_the_baseline(self):
        base = limited(enabled=False)
        _, base_calls = run(base)
        cap = max(sizes(base, base_calls))
        base = limited(enabled=False, max_input=cap)
        base_result, base_calls = run(base)
        e = limited(max_input=cap)
        result, calls = run(e)
        rw = result['output_object']['record_writing']
        self.assertTrue(rw['completed'])
        self.assertTrue(rw['object_groups']['withdrawals'])
        self.assertTrue(all(sizes(e, [c])[0] <= cap for c in calls))
        self.assertTrue(base_result['output_object']['record_writing']['completed'])


if __name__ == '__main__':
    unittest.main()
