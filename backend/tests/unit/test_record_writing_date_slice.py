"""Author date slices in record writing: pure core, runtime delivery, budget and confirmation binding.

Synthetic rows and transport only: no database, no real model, no patient data.
"""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from app.services.material_blocks import date_slice, record_writing as writing
from tests.unit.test_record_writing import engine, original, record_resolver

LT, TM, DAY = 'LONGTERM_ORDER:MEDICATION', 'TEMPORARY_ORDER:MEDICATION', 'LONGTERM_ORDER:V_MEDICATION'
LABELS = {LT: '长期医嘱里的用药', TM: '临时医嘱里的用药', DAY: '每日用药执行记录'}
ANCHOR = date(2026, 8, 25)


def decl(*categories, start='admission_day', low=0, high=0):
    return dict(categories=list(categories), start=start, from_day=low, to_day=high)


def day(offset):
    return date.fromordinal(ANCHOR.toordinal() + offset)


class CoreTests(unittest.TestCase):
    """P1-1: every category keeps its own state; the slice status is only derived."""

    def test_mixed_missing_category_is_not_swallowed(self):
        entries = [(LT, f'S{i}', day(0)) for i in range(1, 9)] + [(LT, 'S9', day(3))]
        got = date_slice.select_slice(entries, ANCHOR, decl(LT, TM), LABELS)
        self.assertEqual([(c['id'], c['state'], c['hits']) for c in got['categories']],
                         [(LT, 'complete', 8), (TM, 'no_data', 0)])
        self.assertEqual(got['status'], 'incomplete')
        lines = [date_slice.category_line(c) for c in got['categories']]
        self.assertIn('本病历没有这类结构化记录', lines[1])
        self.assertNotIn('这段时间没有记录', lines[1])

    def test_zero_hits_differs_from_no_data(self):
        entries = [(TM, f'S{i}', day(2)) for i in range(1, 58)]
        got = date_slice.select_slice(entries, ANCHOR, decl(TM), LABELS)
        category = got['categories'][0]
        self.assertEqual((category['state'], category['hits'], got['status'], got['refs']), ('complete', 0, 'complete', []))
        line = date_slice.category_line(category)
        self.assertIn('这段时间没有记录', line)
        self.assertNotIn('没有这类结构化记录', line)

    def test_partial_category_keeps_other_hits(self):
        treatment = 'LONGTERM_ORDER:TREATMENT'
        entries = ([(treatment, f'T{i}', day(0)) for i in range(5)] + [(treatment, f'U{i}', None) for i in range(29)]
                   + [(treatment, None, day(0))] + [(LT, 'S1', day(0))])
        got = date_slice.select_slice(entries, ANCHOR, decl(treatment, LT), LABELS)
        self.assertEqual([(c['state'], c['hits'], c['unverifiable']) for c in got['categories']],
                         [('partial', 5, 30), ('complete', 1, 0)])
        self.assertEqual(got['status'], 'incomplete')
        self.assertEqual(got['refs'], ['T0', 'T1', 'T2', 'T3', 'T4', 'S1'])
        self.assertIn('另有 30 条日期或内容无法核对', date_slice.category_line(got['categories'][0]))

    def test_first_record_ignores_no_data_but_blocks_on_partial(self):
        complete = [(LT, 'S1', day(-2)), (LT, 'S2', day(1)), (LT, 'S3', day(2))]
        got = date_slice.select_slice(complete, ANCHOR, decl(LT, TM, start='first_record'), LABELS)
        self.assertEqual(got['window'], [day(1).isoformat(), day(1).isoformat()])
        self.assertEqual((got['refs'], got['categories'][1]['state']), (['S2'], 'no_data'))
        gap = complete + [(TM, 'S4', None)]
        got = date_slice.select_slice(gap, ANCHOR, decl(LT, TM, start='first_record'), LABELS)
        self.assertEqual((got['status'], got['reason'], got['refs']), ('unavailable', 'first_record_gap', []))
        got = date_slice.select_slice([], ANCHOR, decl(LT, TM, start='first_record'), LABELS)
        self.assertEqual(got['status'], 'no_data')

    def test_first_record_without_any_day_after_admission(self):
        got = date_slice.select_slice([(LT, 'S1', day(-1))], ANCHOR, decl(LT, start='first_record'), LABELS)
        self.assertEqual((got['status'], got['reason']), ('unavailable', 'no_start_day'))

    def test_no_anchor_or_host_reason_is_unavailable(self):
        entries = [(LT, 'S1', day(0))]
        self.assertEqual(date_slice.select_slice(entries, None, decl(LT), LABELS)['reason'], 'no_anchor')
        self.assertEqual(date_slice.select_slice(entries, ANCHOR, decl(LT), LABELS, reason='pdf')['status'], 'unavailable')

    def test_declaration_is_checked_and_normalised(self):
        catalog = [LT, TM, DAY]
        self.assertEqual(date_slice.check_declaration(decl(TM, LT, low=0, high=2), catalog)['categories'], [LT, TM])
        for bad in (decl(), decl('X:Y'), decl(LT, LT), decl(LT, low=3, high=1), decl(LT, high=31),
                    decl(LT, low=-1), dict(decl(LT), start='discharge'), dict(decl(LT), from_day=True),
                    dict(decl(LT), extra=1), decl(['nested']), decl({'x': 1})):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                date_slice.check_declaration(bad, catalog)

    def test_core_knows_no_object_and_takes_a_synthetic_charge_category(self):
        source = Path(date_slice.__file__).read_text()
        for word in ('MEDICATION', 'TREATMENT', 'LAB_ITEM', 'FEE', '收费', '用药', '检验'):
            self.assertNotIn(word, source)
        fee = 'FEE_DETAIL:FEE_ITEM'
        entries = [(fee, 'F1', day(0)), (fee, 'F2', day(1)), (fee, None, day(0)), (fee, 'F4', None),
                   ('LABORATORY_REPORT:LAB_ITEM', 'L1', day(0))]
        got = date_slice.select_slice(entries, ANCHOR, decl(fee, 'LABORATORY_REPORT:LAB_ITEM'), {fee: '收费明细'})
        self.assertEqual([(c['state'], c['refs'], c['unverifiable']) for c in got['categories']],
                         [('partial', ['F1'], 2), ('complete', ['L1'], 0)])

    def test_delivery_is_judged_per_request(self):
        selected = dict(slice_id='a:1', status='complete', refs=['S1', 'S2'])
        full = dict(sent=True, date_slices=[dict(slice_id='a:1', refs_sent=['S1', 'S2'])])
        short = dict(sent=True, date_slices=[dict(slice_id='a:1', refs_sent=['S1'])])
        self.assertEqual(date_slice.delivery(selected, [full, full]), 'complete')
        # Two requests together carry both, one alone does not: still a gap.
        self.assertEqual(date_slice.delivery(selected, [full, short]), 'gap')
        self.assertEqual(date_slice.delivery(selected, [full, dict(sent=True)]), 'gap')
        self.assertEqual(date_slice.delivery(selected, []), 'not_sent')
        self.assertEqual(date_slice.delivery(dict(selected, refs=[]), [dict(sent=True,
            date_slices=[dict(slice_id='a:1', refs_sent=[])])]), 'empty')
        self.assertEqual(date_slice.delivery(dict(selected, status='unavailable'), [full]), 'not_sent')

    def test_reader_notes_only_for_gaps(self):
        complete = date_slice.select_slice([(LT, 'S1', day(0))], ANCHOR, decl(LT), LABELS)
        self.assertEqual(date_slice.notes([dict(complete, delivered='complete')]), [])
        mixed = date_slice.select_slice([(LT, 'S1', day(0)), (DAY, None, day(0))], ANCHOR, decl(LT, TM, DAY), LABELS)
        notes = date_slice.notes([dict(mixed, delivered='complete')])
        self.assertEqual(len(notes), 2)
        self.assertIn('没有“临时医嘱里的用药”这类记录', notes[0])
        self.assertIn('不能据此判断没有发生', date_slice.category_line(mixed['categories'][1]))
        self.assertIn('“每日用药执行记录”有 1 条看不清日期', notes[1])
        withdrawn = dict(complete, status='unavailable', reason='capacity', section_title='场地交接')
        self.assertEqual(date_slice.notes([withdrawn]),
                         ['先列出的记录：“场地交接”这一节，内容较多，这次没有先列出入院那天的记录，已按全部病历来写。'])
        self.assertTrue(all(note.startswith(date_slice.NOTE_PREFIX) for note in notes))
        self.assertEqual(date_slice.notes(None), [])  # an older report has none


ROWS = [('病程记录：入院第一天一般情况可。', None, '2026-08-25'),
        ('长期医嘱 甲药 每日一次', LT, '2026-08-25'),
        ('长期医嘱 乙药 每日两次', LT, '2026-08-26'),
        ('临时医嘱 丙药 立即', TM, '2026-08-25'),
        ('长期医嘱 丁药 日期缺失', LT, None),
        ('长期医嘱 戊药 日期写错', LT, '2026-02-30')]


def slice_engine(rows=ROWS, slices=None, *, anchor=ANCHOR, windowed=False):
    materials = []
    for index, (text, _, when) in enumerate(rows):
        material = original(text, f'u{index}', f'r{index}')
        if when:
            material['source']['source_date'] = when
        materials.append(material)
    e = engine(materials)
    e.context.update(source_kind='mda_medcase', version_revision=1)
    for unit, (_, category, _) in zip(e.manifest['units'], rows):
        if category:
            source, kind = category.split(':')
            unit.update(data_source=source, data_type=kind, representation='structured_row', row_complete=True)
    e.semantic_review = e.optional_missing_check = False
    e.generation_mode, e.section_requirements = 'sections', e.requirements()
    if slices is not None:
        e.version['skill_config']['writing_section_date_slices'] = slices
        with patch.object(writing.RecordWriting, 'slice_anchor', return_value=(anchor, None)):
            e.find_date_slices(e.batches[0])
    if windowed:
        e.draft_batches = [e.subset(e.batches[0], [ref]) for ref in e.batches[0]['mapping']]
    return e


def compose_text(body):
    title = body['sections'][0]['title']
    if body.get('drafts'):
        return '## ' + title + '\n' + body['drafts'][0]
    listed = [ref for entry in body.get('date_slices', ()) for ref in entry['refs']]
    ref = listed[0] if listed else body['materials'][0]['ref']
    return '## ' + title + '\n按记录整理。[' + ref + ']'


def run(e, draft=None, *, charge=False, reask=()):
    """Direct or windowed run through the real host; ``draft(ref, system)`` answers draft windows.

    ``charge`` makes every call consume the cumulative budget as a real transport does; a section in
    ``reask`` first answers with an empty chapter.
    """
    calls, asked = [], set()

    def model(messages, tools, **kwargs):
        if charge:
            e.budget.reserve_attempt(e.budget.payload(messages, tools, kwargs))
        e.budget.input_sent(messages)
        calls.append(deepcopy(messages))
        e.charged = [*getattr(e, 'charged', []), e.budget.total_input]
        body = json.loads(messages[1]['content'])
        if 'drafts' in body or not e.draft_batches:
            key = body['sections'][0]['key']
            if key in reask and key not in asked:
                asked.add(key)  # an empty chapter: the host asks once more
                return dict(content='## ' + body['sections'][0]['title'], finish_reason='stop')
            return dict(content=compose_text(body), finish_reason='stop')
        answer = draft(body['materials'][0]['ref'], messages[0]['content']) if draft else '{"sections":{}}'
        return dict(content=answer, finish_reason='stop')

    def report(conn, run_id, report, registry, **kwargs):
        return dict(output_object=deepcopy(report), output='', audit=dict(rejections=[]), warnings=[])

    e.call_model, e.prepare = model, (lambda: e.draft_batches or e.batches)
    e.save = lambda: writing.RecordWriting.save(e)
    with record_resolver(e), patch('app.services.material_blocks.transaction.validate_report', side_effect=report):
        result = e.run()
    return result, calls


def bodies(calls):
    return [json.loads(c[1]['content']) for c in calls]


class RuntimeTests(unittest.TestCase):
    def test_rows_become_categories_with_checkable_dates_only(self):
        e = slice_engine(slices={'ticketing': [decl(LT, TM)]})
        [selected] = e.date_slices
        self.assertEqual([(c['id'], c['state'], c['candidates'], c['unverifiable'], c['refs'])
                          for c in selected['categories']],
                         [(LT, 'partial', 4, 2, ['S2']), (TM, 'complete', 1, 0, ['S4'])])
        self.assertEqual(selected['refs'], ['S2', 'S4'])
        self.assertEqual(selected['slice_id'], 'ticketing:1')

    def test_split_or_shared_rows_are_not_checkable(self):
        e = slice_engine(slices={'ticketing': [decl(LT)]})
        e.manifest['units'][1]['row_complete'] = False
        with patch.object(writing.RecordWriting, 'slice_anchor', return_value=(ANCHOR, None)):
            e.find_date_slices(e.batches[0])
        category = e.date_slices[0]['categories'][0]
        self.assertEqual((category['unverifiable'], category['refs']), (3, []))

    def test_pdf_record_falls_back_to_the_whole_record(self):
        e = slice_engine()
        e.context['source_kind'] = 'pdf'
        e.version['skill_config']['writing_section_date_slices'] = {'ticketing': [decl(LT)]}
        e.find_date_slices(e.batches[0])
        self.assertEqual((e.date_slices[0]['status'], e.date_slices[0]['reason']), ('unavailable', 'pdf'))
        self.assertNotIn('date_slices', e.generation_batch('ticketing')['body'])

    def test_anchor_is_the_record_versions_own_admission_day(self):
        e = slice_engine()
        row = dict(status='active', revision=1, source_kind='mda_medcase')
        with patch.object(writing, 'fetch_one', return_value=row), patch(
                'app.services.patient_record_snapshots.version_visit_date', return_value='2026-08-25') as visit:
            self.assertEqual(e.slice_anchor(), (ANCHOR, None))
            self.assertIs(visit.call_args.args[1], row)
            e.context['version_revision'] = 2  # the frozen record changed since binding: no anchor
            self.assertEqual(e.slice_anchor(), (None, None))
        e.context['source_kind'] = 'pdf'
        self.assertEqual(e.slice_anchor(), (None, 'pdf'))

    def test_direct_sections_carry_the_listing_only_where_declared_and_report_delivery(self):
        e = slice_engine(slices={'ticketing': [decl(LT, TM)]})
        result, calls = run(e)
        listed = [b for b in bodies(calls) if 'date_slices' in b]
        self.assertEqual([b['sections'][0]['key'] for b in listed], ['ticketing'])
        body = listed[0]
        runs = set(e.run_input_rows)
        refs = [row['ref'] for row in body['materials'] if row['ref'] not in runs]
        self.assertEqual(refs[:2], ['S2', 'S4'])  # listed originals first, record otherwise unchanged
        self.assertEqual(sorted(refs), sorted(e.batches[0]['mapping']))
        system = next(c[0]['content'] for c in calls if 'date_slices' in json.loads(c[1]['content']))
        self.assertIn('不能据此推断未记载、未发生或已停用', system)
        rw = result['output_object']['record_writing']
        [frozen] = rw['date_slices']
        self.assertEqual((frozen['delivered'], frozen['status']), ('complete', 'incomplete'))
        part = next(p for p in rw['generation_parts'] if p['section_key'] == 'ticketing')
        self.assertEqual(part['date_slices'], [dict(slice_id='ticketing:1', refs_sent=['S2', 'S4'])])

    def test_no_declaration_keeps_requests_and_report_byte_identical(self):
        base, base_calls = run(slice_engine())
        e = slice_engine(slices={})
        result, calls = run(e)
        self.assertEqual(calls, base_calls)
        self.assertNotIn('date_slices', result['output_object']['record_writing'])
        self.assertEqual(json.dumps(result['output_object'], sort_keys=True, default=str),
                         json.dumps(base['output_object'], sort_keys=True, default=str))

    def test_whole_mode_lists_every_section_slice(self):
        e = slice_engine(slices={'ticketing': [decl(LT)], 'handoff': [decl(TM)]})
        e.generation_mode = 'whole'
        body = e.generation_batch()['body']
        self.assertEqual([entry['section'] for entry in body['date_slices']], ['票务安排', '场地交接'])
        self.assertIsNot(body, e.batches[0]['body'])
        self.assertNotIn('date_slices', e.batches[0]['body'])

    def test_capacity_at_prepare_withdraws_only_when_the_listing_alone_overflows(self):
        e = slice_engine(slices={'ticketing': [decl(LT, TM)]})
        schemas = e.generation_tools()
        e.slice_hold = True
        plain = [e.request_size(e.generation_messages(s.key), schemas) for s in e.shape.sections]
        e.slice_hold = False
        listed = [e.request_size(e.generation_messages(s.key), schemas) for s in e.shape.sections]
        self.assertGreater(max(listed), max(plain))
        e.budget.max_input = max(plain)
        e.reader.read.side_effect = [dict(items=[deepcopy(item)], complete=True) for item in e.originals]
        with patch.object(writing.full_read, 'verify_originals'), \
                patch.object(writing.RecordWriting, 'slice_anchor', return_value=(ANCHOR, None)):
            e.original_aliases, e.original_index, e.source_claims = {}, {}, {}
            e.originals = []
            e.prepare()
        self.assertEqual(e.draft_batches, [])
        self.assertEqual((e.date_slices[0]['status'], e.date_slices[0]['withdrawn_at']), ('unavailable', 'prepare'))
        self.assertNotIn('date_slices', e.generation_batch('ticketing')['body'])

    def test_compact_seal_keeps_listed_originals_resolvable(self):
        e = slice_engine(slices={'ticketing': [decl(LT, TM)]})
        result, _ = run(e)
        rw = result['output_object']['record_writing']
        self.assertIn('checkpoint_seal', rw)
        cited = {a for s in rw['segments'] for a in s['evidence_refs']}
        self.assertNotIn('S4', cited)
        self.assertIn('S4', rw['source_claims'])


def draft_context_only(ref, system):
    if writing.DRAFT_SUPPLEMENT in system:
        return '{"sections":{}}'
    return writing.encoded(dict(sections={'context': ['整理。[' + ref + ']'], 'ticketing': ['整理。[' + ref + ']']}))


class WindowedTests(unittest.TestCase):
    """Closure P1-1 and P1-2: drafts never carry the listing; a listed tail section composes once."""

    def test_drafts_never_carry_the_listing_and_composition_does(self):
        e = slice_engine(slices={'ticketing': [decl(LT, TM)]}, windowed=True)
        result, calls = run(e, draft_context_only)
        drafts = [b for b in bodies(calls) if 'drafts' not in b]
        self.assertTrue(drafts)
        self.assertFalse(any('date_slices' in b for b in drafts))
        composed = [b for b in bodies(calls) if 'drafts' in b and b['sections'][0]['key'] == 'ticketing']
        self.assertTrue(composed)
        self.assertTrue(all(b['date_slices'][0]['refs'] == ['S2', 'S4'] for b in composed))
        self.assertTrue(all({'S2', 'S4'} <= {row['ref'] for row in b['materials']} for b in composed))
        self.assertEqual(result['output_object']['record_writing']['date_slices'][0]['delivered'], 'complete')

    def test_listed_tail_section_without_drafts_composes_once_and_is_not_supplemented(self):
        e = slice_engine(slices={'handoff': [decl(LT, TM)]}, windowed=True)
        result, calls = run(e, draft_context_only)
        rw = result['output_object']['record_writing']
        handoff = [b for b in bodies(calls) if 'drafts' in b and b['sections'][0]['key'] == 'handoff']
        self.assertEqual(len(handoff), 1)
        self.assertEqual(handoff[0]['drafts'], [])
        self.assertFalse([c for c in calls if writing.DRAFT_SUPPLEMENT in c[0]['content']])
        self.assertIsNone(rw.get('supplement'))
        self.assertEqual(rw['date_slices'][0]['delivered'], 'complete')

    def test_zero_hit_or_withdrawn_listing_keeps_the_supplement_round(self):
        for case in ('zero', 'withdrawn'):
            with self.subTest(case=case):
                window = decl(LT, TM, low=20, high=20) if case == 'zero' else decl(LT, TM)
                e = slice_engine(slices={'handoff': [window]}, windowed=True)
                if case == 'withdrawn':
                    e.withdraw_slices(stage='drafting')
                result, calls = run(e, draft_context_only)
                self.assertTrue([c for c in calls if writing.DRAFT_SUPPLEMENT in c[0]['content']])
                self.assertEqual(result['output_object']['record_writing']['date_slices'][0]['delivered'], 'not_sent')

    def test_no_declaration_supplement_is_unchanged(self):
        _, base = run(slice_engine(windowed=True), draft_context_only)
        _, calls = run(slice_engine(slices={}, windowed=True), draft_context_only)
        self.assertEqual(calls, base)
        self.assertTrue([c for c in calls if writing.DRAFT_SUPPLEMENT in c[0]['content']])

    def test_supplement_floor_counts_listed_originals(self):
        e = slice_engine(slices={'handoff': [decl(LT, TM)]}, windowed=True)
        section = e.shape.sections[2]
        with_listing = e.section_size(section, e.section_batch(section, [], prior=[],
            required=e.name_list_refs('handoff') | e.slice_refs('handoff')))
        plain = e.section_size(section, e.section_batch(section, [], prior=[]))
        self.assertGreater(with_listing, plain)


class BudgetTests(unittest.TestCase):
    """v3 P1-2 with closure: over the run's cumulative limit only because of the listing -> drop it, finish."""

    def big_rows(self):
        rows = [(f'病程记录第{i}段：' + '一般情况可。' * 120, None, '2026-08-26') for i in range(4)]
        return rows + [(f'长期医嘱 药品{i} ' + '用法说明。' * 120, LT, '2026-08-25') for i in range(4)]

    def needed(self, rows, slices=None):
        """The largest draft-time projection a run actually checks, without any limit."""
        probe = slice_engine(rows, slices=slices, windowed=True)
        probe.budget.use_host_direct_close_input_reserve()
        seen, limit = [], writing.RecordWriting.draft_limit

        def record(self, size):
            seen.append(self.budget.total_input + size + self.composition_reserve())
            return limit(self, size)

        with patch.object(writing.RecordWriting, 'draft_limit', record):
            result, _ = run(probe, draft_context_only)
        self.assertIsNone(result['output_object']['record_writing']['stop_reason'])
        return max(seen)

    def test_listing_over_cumulative_cap_is_withdrawn_and_the_task_completes_like_baseline(self):
        rows = self.big_rows()
        cap = self.needed(rows)
        base = slice_engine(rows, windowed=True)
        e = slice_engine(rows, slices={'handoff': [decl(LT)]}, windowed=True)
        self.assertGreater(self.needed(rows, {'handoff': [decl(LT)]}), cap)  # the listing alone crosses it
        for engine_ in (base, e):
            engine_.budget.use_host_direct_close_input_reserve()  # as the writing runtime sets it
            engine_.budget.max_total_input = cap
        base_result, base_calls = run(base, draft_context_only)
        result, calls = run(e, draft_context_only)
        rw = result['output_object']['record_writing']
        self.assertIsNone(rw['stop_reason'])
        self.assertEqual(rw['reading']['source_read_complete'], True)
        self.assertEqual((rw['date_slices'][0]['status'], rw['date_slices'][0]['withdrawn_at']),
                         ('unavailable', 'drafting'))
        self.assertEqual(rw['date_slices'][0]['delivered'], 'not_sent')
        self.assertTrue(any(s['step'] == 'record_writing_date_slice_withdrawn' for s in e.steps))
        self.assertFalse(any('date_slices' in b for b in bodies(calls)))
        # After the withdrawal the run sends exactly what the run without a declaration sends.
        self.assertEqual(bodies(calls), bodies(base_calls))
        self.assertEqual([s['completed'] for s in rw['sections']],
                         [s['completed'] for s in base_result['output_object']['record_writing']['sections']])

    def test_still_over_without_the_listing_stops_as_before(self):
        base = slice_engine(self.big_rows(), windowed=True)
        e = slice_engine(self.big_rows(), slices={'handoff': [decl(LT)]}, windowed=True)
        size = e.request_size(e.draft_messages(e.draft_batches[0]))
        e.slice_hold = True
        without = e.composition_reserve()
        e.slice_hold = False
        for engine_ in (base, e):
            engine_.budget.max_total_input = size + without - 1
        self.assertEqual(base.draft_limit(size), 'cumulative_input_cap')
        self.assertEqual(e.draft_limit(size), 'cumulative_input_cap')

    def test_no_declaration_draft_limit_is_unchanged(self):
        e = slice_engine(self.big_rows(), windowed=True)
        size = e.request_size(e.draft_messages(e.draft_batches[0]))
        reserve = e.composition_reserve()
        for cap, expected in ((size + reserve, None), (size + reserve - 1, 'cumulative_input_cap')):
            e.budget.max_total_input = cap
            self.assertEqual(e.draft_limit(size), expected)
        self.assertFalse(any(s['step'] == 'record_writing_date_slice_withdrawn' for s in e.steps))


def sizes(e, calls):
    return [e.request_size(c, e.generation_tools()) for c in calls]


def limited(slices, *, max_input=None, max_total=None, windowed=False):
    e = slice_engine(slices=slices, windowed=windowed)
    e.budget.use_host_direct_close_input_reserve()  # as the writing runtime sets it
    if max_input is not None:
        e.budget.max_input = max_input
    e.budget.max_total_input = max_total
    return e


class SendTimeAdmissionTests(unittest.TestCase):
    """Review P1-1: the real composition request (with prior sections) is admitted before it is sent."""

    def test_listing_over_the_per_request_cap_at_send_time_is_withdrawn_and_matches_baseline(self):
        base = limited(None)
        base_result, base_calls = run(base)
        cap = max(sizes(base, base_calls))
        e = limited({'handoff': [decl(LT, TM)]}, max_input=cap)
        base = limited(None, max_input=cap)
        base_result, base_calls = run(base)
        result, calls = run(e)
        rw = result['output_object']['record_writing']
        self.assertIsNone(rw['stop_reason'])
        self.assertTrue(rw['completed'])
        self.assertEqual((rw['date_slices'][0]['status'], rw['date_slices'][0]['reason'],
                          rw['date_slices'][0]['withdrawn_at']), ('unavailable', 'capacity', 'composition'))
        self.assertEqual(calls, base_calls)  # the last section sends exactly the baseline request
        self.assertTrue(base_result['output_object']['record_writing']['completed'])

    def test_listing_over_the_remaining_cumulative_budget_at_send_time_is_withdrawn(self):
        base = limited(None)
        run(base, charge=True)
        total = base.budget.total_input
        base = limited(None, max_total=total)
        base_result, base_calls = run(base, charge=True)
        self.assertTrue(base_result['output_object']['record_writing']['completed'])
        e = limited({'handoff': [decl(LT, TM)]}, max_total=total)
        result, calls = run(e, charge=True)
        rw = result['output_object']['record_writing']
        self.assertIsNone(rw['stop_reason'])
        self.assertTrue(rw['completed'])
        self.assertEqual(rw['date_slices'][0]['withdrawn_at'], 'composition')
        self.assertEqual(calls, base_calls)

    def test_windowed_composition_after_the_last_draft_is_admitted_with_the_real_charge(self):
        base = limited(None, windowed=True)
        _, unlimited = run(base, draft_context_only, charge=True)
        # Exactly the room the baseline used up to its drafted section's composition.
        index = next(i for i, c in enumerate(unlimited) if json.loads(c[1]['content']).get('drafts') is not None
                     and json.loads(c[1]['content'])['sections'][0]['key'] == 'ticketing')
        total = base.charged[index]
        # The draft-time reserve is only a projection: switch it off so the final admission alone decides.
        with patch.object(writing.RecordWriting, 'draft_limit', return_value=None):
            base = limited(None, max_total=total, windowed=True)
            base_result, base_calls = run(base, draft_context_only, charge=True)
            e = limited({'ticketing': [decl(LT, TM)]}, max_total=total, windowed=True)
            result, calls = run(e, draft_context_only, charge=True)
        rw = result['output_object']['record_writing']
        self.assertEqual(rw['stop_reason'], base_result['output_object']['record_writing']['stop_reason'])
        self.assertTrue(next(s for s in rw['sections'] if s['key'] == 'ticketing')['completed'])
        self.assertEqual((rw['date_slices'][0]['status'], rw['date_slices'][0]['withdrawn_at'],
                          rw['date_slices'][0]['refs']), ('unavailable', 'composition', []))
        self.assertEqual(calls, base_calls)

    def cumulative_case(self, windowed, draft=None, reask=()):
        """Only a middle section declares a listing.

        Every limit from what the run without it uses up to just under what the run with it uses
        (the review's 4160/10474/5500 cases sit there) drops the listing and finishes exactly like
        the run without it; with room the listing is still sent.
        """
        with patch.object(writing.RecordWriting, 'draft_limit', return_value=None):
            base = limited(None, windowed=windowed)
            run(base, draft, charge=True, reask=reask)
            total = base.budget.total_input
            listed = limited({'ticketing': [decl(TM)]}, windowed=windowed)
            run(listed, draft, charge=True, reask=reask)
            needed = listed.budget.total_input
            self.assertGreater(needed, total)  # sending the listing takes room the last section needs
            for cap in (total, (total + needed) // 2, needed - 1):
                with self.subTest(cap=cap):
                    base = limited(None, max_total=cap, windowed=windowed)
                    base_result, base_calls = run(base, draft, charge=True, reask=reask)
                    e = limited({'ticketing': [decl(TM)]}, max_total=cap, windowed=windowed)
                    result, calls = run(e, draft, charge=True, reask=reask)
                    base_rw, rw = (r['output_object']['record_writing'] for r in (base_result, result))
                    self.assertTrue(base_rw['completed'], base_rw['stop_reason'])
                    self.assertIsNone(rw['stop_reason'])
                    self.assertTrue(rw['completed'])
                    self.assertEqual((rw['date_slices'][0]['status'], rw['date_slices'][0]['reason'],
                                      rw['date_slices'][0]['withdrawn_at']), ('unavailable', 'capacity', 'composition'))
                    self.assertEqual(calls, base_calls)
            roomy = limited({'ticketing': [decl(TM)]}, max_total=2 * needed, windowed=windowed)
            roomy_result, _ = run(roomy, draft, charge=True, reask=reask)
        roomy_rw = roomy_result['output_object']['record_writing']
        self.assertTrue(roomy_rw['completed'])
        self.assertEqual(roomy_rw['date_slices'][0]['delivered'], 'complete')

    def test_one_format_reask_of_the_listed_section_does_not_cost_the_last_section(self):
        self.cumulative_case(windowed=False, reask={'ticketing'})

    def test_one_format_reask_of_a_later_section_does_not_cost_it(self):
        self.cumulative_case(windowed=False, reask={'handoff'})

    def test_a_middle_listing_never_takes_the_room_a_later_section_needs(self):
        self.cumulative_case(windowed=False)

    def test_a_middle_listing_never_takes_later_composition_room_in_windows(self):
        def draft_all(ref, system):
            if writing.DRAFT_SUPPLEMENT in system:
                return '{"sections":{}}'
            return writing.encoded(dict(sections={key: ['整理。[' + ref + ']']
                                                  for key in ('context', 'ticketing', 'handoff')}))
        self.cumulative_case(windowed=True, draft=draft_all)

    def test_a_listing_that_fits_is_still_sent(self):
        e = limited({'handoff': [decl(LT, TM)]})
        result, calls = run(e, charge=True)
        self.assertEqual(result['output_object']['record_writing']['date_slices'][0]['delivered'], 'complete')
        self.assertFalse(any(s['step'] == 'record_writing_date_slice_withdrawn' for s in e.steps))


class RealQuotaTests(unittest.TestCase):
    """The production quota (O=16384, C=360000, S=60000 or 100000): short chapters keep their listings."""

    def six_sections(self, max_input):
        titles = ['入院情况', '入院用药', '首日医嘱', '用药重整', '监护要点', '结论']
        keys = [f's{i}' for i in range(6)]
        e = slice_engine()
        config = e.version['skill_config']
        config['writing_section_requirements'] = {k: f'按原文整理{t}。' for k, t in zip(keys, titles)}
        e.version['output_schema']['author_shape']['sections'] = [dict(key=k, title=t) for k, t in zip(keys, titles)]
        config['writing_section_date_slices'] = {k: [decl(LT, TM)] for k in keys[:4]}
        e.shape = writing.declaration(e.version)
        e.section_requirements = e.requirements()
        e.batches = [e.batch(e.originals, set())]
        with patch.object(writing.RecordWriting, 'slice_anchor', return_value=(ANCHOR, None)):
            e.find_date_slices(e.batches[0])
        e.kwargs['max_tokens'] = 16384
        e.budget.use_host_direct_close_input_reserve()
        e.budget.max_input, e.budget.max_total_input = max_input, 360000
        return e

    def test_early_listings_are_sent_under_the_production_quota(self):
        for max_input in (60000, 100000):
            with self.subTest(max_input=max_input):
                e = self.six_sections(max_input)
                result, _ = run(e, charge=True)
                rw = result['output_object']['record_writing']
                self.assertTrue(rw['completed'])
                self.assertEqual([s['delivered'] for s in rw['date_slices']], ['complete'] * 4)


class PartialWithdrawalTests(unittest.TestCase):
    """Review P1-2: a section's withdrawn listing leaves no refs, no sealed claims and a note naming it."""

    def test_two_sections_same_day_one_withdrawn(self):
        from app.services import author_result_service as author
        reference = limited({'ticketing': [decl(TM)]})
        _, reference_calls = run(reference)
        cap = max(sizes(reference, reference_calls))
        e = limited({'ticketing': [decl(TM)], 'handoff': [decl(LT, TM)]}, max_input=cap)
        result, calls = run(e)
        listed = {json.loads(c[1]['content'])['sections'][0]['key']: json.loads(c[1]['content']).get('date_slices')
                  for c in calls}
        self.assertEqual(listed['ticketing'][0]['refs'], ['S4'])
        self.assertIsNone(listed['handoff'])
        rw = result['output_object']['record_writing']
        kept, dropped = rw['date_slices']
        self.assertEqual((kept['status'], kept['delivered'], kept['refs']), ('complete', 'complete', ['S4']))
        self.assertEqual((dropped['status'], dropped['delivered'], dropped['refs']), ('unavailable', 'not_sent', []))
        self.assertEqual([c['refs'] for c in dropped['categories']], [[], []])
        withdrawn = next(s for s in e.steps if s['step'] == 'record_writing_date_slice_withdrawn')
        self.assertEqual(withdrawn['slices'], [dict(slice_id='handoff:1', refs=2)])
        self.assertIn('S4', rw['source_claims'])
        self.assertNotIn('S2', rw['source_claims'])
        projected = author.project_record_writing(e.version, json.loads(writing.encoded(result['output_object'])))
        self.assertEqual(projected['result_completion']['state'], 'complete')  # the seal still verifies
        notes = [n for n in projected['notes'] if n.startswith(date_slice.NOTE_PREFIX)]
        self.assertEqual(len([n for n in notes if '“场地交接”这一节，内容较多' in n]), 1)
        self.assertFalse(any('票务安排' in n and '内容较多' in n for n in notes))
        # A refreshed saved view keeps exactly the fresh notes, never an older wording beside them.
        saved = dict(projected, notes=[*projected['notes'], date_slice.NOTE_PREFIX + '旧的说法。'])
        refreshed = author.saved_record_writing_presentation(saved)
        self.assertEqual([n for n in refreshed['notes'] if n.startswith(date_slice.NOTE_PREFIX)], notes)


class ConfirmationTests(unittest.TestCase):
    """v3 P1-3: the confirmation receipt is bound to the date declaration at all three sites."""

    def form(self, slices=None):
        from app.schemas.authoring_form import AuthoringFormInput
        from tests.unit.test_authoring_entry_writing import writing_form
        data = writing_form().model_dump()
        if slices is not None:
            data['writing_section_date_slices'] = slices
        return AuthoringFormInput.model_validate(data)

    def confirm(self, form):
        from app.schemas.author_shape import ShapeConfirmation, output_hash, shape_hash
        from app.schemas.authoring_writing import writing_confirmation_inputs
        return form.model_copy(update={'author_shape_confirmation': ShapeConfirmation(
            shape_hash=shape_hash(form.author_shape),
            output_hash=output_hash(form.output, form.batch_report, **writing_confirmation_inputs(form)))})

    def changed(self, form, slices):
        from app.schemas.authoring_form import AuthoringFormInput
        return AuthoringFormInput.model_validate({**form.model_dump(), 'writing_section_date_slices': slices})

    def test_only_window_or_category_change_invalidates_and_order_does_not(self):
        from app.services.authoring_writing import retained_shape_confirmation, writing_form_issue
        from app.services.authoring_form_assembler import form_shape
        adopted = self.confirm(self.form({'writing_0': [decl(LT, TM)]}))
        self.assertIsNone(writing_form_issue(adopted))
        self.assertIsNotNone(form_shape(adopted))
        for slices in ({'writing_0': [decl(LT, TM, high=1)]}, {'writing_0': [decl(LT)]},
                       {'writing_0': [decl(LT, TM, start='first_record')]}, {'writing_1': [decl(LT, TM)]}, {}):
            with self.subTest(slices=slices):
                moved = self.changed(adopted, slices)
                self.assertEqual(writing_form_issue(moved), 'form_shape_unconfirmed')   # validation
                self.assertIsNone(form_shape(moved))                                    # validation (assembler)
                self.assertIsNone(retained_shape_confirmation(adopted, moved))          # retention
        reordered = self.changed(adopted, {'writing_0': [decl(TM, LT)]})
        self.assertIsNone(writing_form_issue(reordered))
        self.assertEqual(retained_shape_confirmation(adopted, reordered), adopted.author_shape_confirmation)

    def test_no_declaration_hash_is_the_plain_text_hash(self):
        from app.schemas.author_shape import _digest, output_hash
        form = self.form()
        self.assertEqual(output_hash(form.output, None, writing_source_priorities=None, writing_date_slices=None),
                         _digest(form.output))
        self.assertEqual(output_hash(form.output, None, writing_date_slices={}), _digest(form.output))
        self.assertNotIn('writing_section_date_slices', form.model_dump())

    def test_generation_site_binds_the_declaration(self):
        from app.services import authoring_assist_service as assist
        from app.services.authoring_writing import writing_form_issue
        form = self.form({'writing_0': [decl(LT)]})
        captured = {}

        def update(conn, **kwargs):
            captured.update(kwargs)
            return dict(revision=2)

        with patch.object(assist, '_current_form', return_value=form), \
                patch('app.services.authoring_form_service._owned', return_value={'form_json': {}}), \
                patch('app.services.authoring_form_service.is_question_form', return_value=False), \
                patch('app.services.authoring_form_service.update_form', side_effect=update):
            assist.confirm_form_shape(None, form_draft_id='d', expected_revision=1,
                shape=form.author_shape.model_dump(), user_id='u')
        confirmed = captured['form']
        self.assertIsNone(writing_form_issue(confirmed))
        self.assertEqual(writing_form_issue(self.changed(confirmed, {'writing_0': [decl(LT, high=2)]})),
                         'form_shape_unconfirmed')

    def test_schema_rejects_bad_declarations(self):
        from pydantic import ValidationError
        for bad in ({'other': [decl(LT)]}, {'writing_0': [decl('X:Y')]}, {'writing_0': [decl(LT, high=31)]},
                    {'writing_0': [decl(LT)] * 4}, {'writing_0': decl(LT)}):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValidationError, 'writing_section_date_slices'):
                self.form(bad)

    def test_workspace_sections_carry_the_declaration_through_revision(self):
        from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
        from app.services import authoring_workspace_writing as workspace
        text = '整理入院当天在用药品，逐条对照入院前用药。'
        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=text))
        sections = [dict(key='s', title='入院用药', source_quotes=[text], date_slices=[decl(TM, LT, high=1)])]
        prepared, shape = workspace.prepare_form(form, {'sections': sections})
        expected = {'s': [decl(LT, TM, high=1)]}
        self.assertEqual(prepared.writing_section_date_slices, expected)
        self.assertEqual(shape['sections'][0]['date_slices'], expected['s'])
        self.assertIsNone(prepared.author_shape_confirmation)
        revised, revised_shape = workspace.revise_form(prepared, shape, text, [], [])
        self.assertEqual(revised.writing_section_date_slices, expected)
        plain, plain_shape = workspace.prepare_form(form, {'sections': [dict(sections[0], date_slices=[])]})
        self.assertIsNone(plain.writing_section_date_slices)
        self.assertNotIn('date_slices', plain_shape['sections'][0])

    def test_declaration_survives_compilation_into_version_config(self):
        from app.services import authoring_form_assembler as assembler
        from app.services import general_authoring_service as authoring
        from app.services import general_authoring_session_service as sessions
        slices = {'writing_0': [decl(LT, TM, low=0, high=1)]}
        form = self.confirm(self.form(slices))
        candidate = assembler.assemble_form_candidate(form, checks=[], resources=[], bundle_files=[], inherited_bundle=True)
        self.assertEqual(candidate['skill_spec']['writing_section_date_slices'], slices)
        self.assertEqual(sessions.validate_skill_candidate(candidate, inherited_bundle=True, canonicalize=True), [])
        config = authoring._draft_skill_config(candidate)
        self.assertEqual(config['writing_section_date_slices'], slices)
        version = dict(skill_config=config, output_schema=candidate['skill_spec']['output_schema'])
        self.assertTrue(writing.has_declaration(version))


if __name__ == '__main__':
    unittest.main()
