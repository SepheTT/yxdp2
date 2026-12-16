"""Missing draft sections get one supplement round through a synthetic transport."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

from app.services.check_result_completion import _writing_window_coverage, derive
from app.services.material_blocks import record_writing as writing
from app.services.tool_loop_budget import ToolLoopBudgetExceeded
from tests.unit.test_record_writing import record_resolver
from tests.unit.test_record_writing_date_slice import LT, decl, run as run_date_slice, slice_engine
from tests.unit.test_record_writing_name_list import FIELD, LIST, ROWS
from tests.unit.test_record_writing_window_recovery import INVALID_JSON, window_engine

TEXTS = ['用药记录。', '收费记录。']
TITLES = dict(context='活动背景', ticketing='票务安排', handoff='场地交接')


def cited(ref, *keys, text='补充整理。'):
    return writing.encoded(dict(sections={key: [text + '[' + ref + ']'] for key in keys}))


def supplement_run(supplement=None, *, first=None, compose=None, texts=TEXTS, baseline=False,
                   semantic=False, run=True, hook=None, configure=None, charge=False):
    """First round drafts only ``context``; ``supplement(ref, calls)`` answers the supplement round.

    ``baseline`` disables the trigger, the same inputs otherwise.
    """
    e = window_engine(texts)
    e.semantic_review = semantic
    if configure:
        configure(e)
    calls, saves = [], []

    def model(messages, tools, **kwargs):
        if charge:
            e.budget.reserve_attempt(e.budget.payload(messages, tools, kwargs))
        e.budget.input_sent(messages)
        calls.append(deepcopy(messages))
        body = json.loads(messages[1]['content'])
        if 'drafts' in body:
            key = body['sections'][0]['key']
            answer = compose(key, body) if compose else None
            if isinstance(answer, Exception):
                raise answer
            return dict(content=answer if answer is not None else
                '## ' + body['sections'][0]['title'] + '\n' + (
                    body['drafts'][0] if body['drafts'] else
                    body['materials'][0]['text'] + '[' + body['materials'][0]['ref'] + ']'),
                finish_reason='stop')
        ref = body['materials'][0]['ref']
        if writing.DRAFT_SUPPLEMENT in messages[0]['content']:
            answer = supplement(ref, calls) if supplement else '{"sections":{}}'
            if hook:
                hook(e, ref)
            if isinstance(answer, Exception):
                raise answer
            return answer if isinstance(answer, dict) else dict(content=answer, finish_reason='stop')
        answer = first(ref) if first else None
        return dict(content=answer if answer is not None else cited(ref, 'context', text=texts[int(ref[1:]) - 1]),
            finish_reason='stop')

    def original_report(conn, run_id, draft, registry, **kwargs):
        return dict(output_object=deepcopy(draft), output='', audit=dict(rejections=[]), warnings=[])

    def save():
        result = writing.RecordWriting.save(e)
        saves.append(deepcopy(result['output_object']['record_writing']))
        return result

    e.call_model, e.prepare, e.save = model, (lambda: e.draft_batches), save
    trigger = (patch.object(writing, 'missing_draft_sections', return_value=[]) if baseline
        else patch.object(writing, 'missing_draft_sections', wraps=writing.missing_draft_sections))
    with record_resolver(e), trigger, patch('app.services.material_blocks.transaction.validate_report',
            side_effect=original_report):
        if run:
            result = e.run()
        else:
            e.generate()
            result = None
    return e, result, calls, saves


def supplement_calls(calls):
    return [c for c in calls if writing.DRAFT_SUPPLEMENT in c[0]['content']]


def compose_keys(calls):
    return [json.loads(c[1]['content'])['sections'][0]['key'] for c in calls
        if 'drafts' in json.loads(c[1]['content'])]


def writing_of(result):
    return result['output_object']['record_writing']


def without_supplement(rw):
    return {k: v for k, v in rw.items() if k not in ('supplement', 'checkpoint_seal')}


def section(rw, key):
    return next(s for s in rw['sections'] if s['key'] == key)


class TriggerTests(unittest.TestCase):
    def test_only_a_missing_tail_after_some_draft_triggers(self):
        keys = ['a', 'b', 'c']
        drafted = lambda *k: [dict(status='processed', drafts={x: [1] for x in k})]
        self.assertEqual(writing.missing_draft_sections(drafted('a'), keys), ['b', 'c'])
        self.assertEqual(writing.missing_draft_sections(drafted('a', 'c'), keys), [])  # tail-only selector
        self.assertEqual(writing.missing_draft_sections(drafted(), keys), [])          # nothing drafted
        self.assertEqual(writing.missing_draft_sections(drafted('a', 'b', 'c'), keys), [])
        self.assertEqual(writing.missing_draft_sections(drafted('a'), keys, ['c']), [])  # name list breaks the tail
        # A name-list section before the tail composes in order with the drafted ones.
        self.assertEqual(writing.missing_draft_sections(drafted('a'), keys, ['b']), ['c'])
        self.assertEqual(writing.missing_draft_sections(
            [dict(status='failed', drafts={'b': [1]}), *drafted('a')], keys), ['b', 'c'])
        # Saved projections carry counts instead of rows.
        self.assertEqual(writing.missing_draft_sections([dict(status='processed', drafts={'a': 2, 'b': 0})], keys),
            ['b', 'c'])


class SupplementTests(unittest.TestCase):
    def test_supplement_writes_the_missing_tail_after_drafted_sections(self):
        e, result, calls, _ = supplement_run(lambda ref, _: cited(ref, 'ticketing', 'handoff'))
        rw = writing_of(result)
        self.assertTrue(rw['completed'], rw['sections'])
        self.assertEqual(rw['supplement']['status'], 'processed')
        self.assertEqual(rw['supplement']['sections'], ['ticketing', 'handoff'])
        sent = supplement_calls(calls)
        self.assertEqual(len(sent), 2)
        for c in sent:
            self.assertEqual([s['key'] for s in json.loads(c[1]['content'])['sections']], ['ticketing', 'handoff'])
        self.assertEqual(compose_keys(calls), ['context', 'ticketing', 'handoff'])
        # Drafted sections compose before any supplement request.
        first_supplement = calls.index(sent[0])
        self.assertEqual(compose_keys(calls[:first_supplement]), ['context'])
        self.assertEqual([w['index'] for w in rw['draft_windows']], [1, 2, 3, 4])
        self.assertEqual(rw['supplement']['windows'], [3, 4])

    def test_empty_supplement_keeps_baseline_without_third_round(self):
        _, base, _, _ = supplement_run(baseline=True)
        e, result, calls, _ = supplement_run(lambda ref, _: '{"sections":{"ticketing":[],"handoff":[]}}')
        rw = writing_of(result)
        self.assertEqual(rw['supplement']['status'], 'no_candidates')
        self.assertEqual(len(supplement_calls(calls)), 2)
        self.assertFalse(rw['completed'])
        self.assertEqual(section(rw, 'handoff')['status'], 'pending')
        self.assertEqual(without_supplement(rw), without_supplement(writing_of(base)))
        self.assertNotIn('supplement', writing_of(base))

    # P1-1
    def test_only_cited_rows_of_target_sections_become_candidates(self):
        def answer(ref, calls):
            if ref != 'S1':
                return '{"sections":{}}'
            sections = dict(ticketing=['有出处的票务。[S1]', '没有出处的票务。'])
            if writing.DRAFT_FORMAT_CORRECTION not in calls[-1][0]['content']:
                sections['context'] = ['已有节夹带。[S1]']
            return writing.encoded(dict(sections=sections))

        _, result, calls, _ = supplement_run(answer)
        rw = writing_of(result)
        window = rw['draft_windows'][2]
        self.assertEqual(len(supplement_calls(calls)), 3)
        first, retry, later = supplement_calls(calls)
        self.assertEqual(first[1], retry[1])
        self.assertIn(writing.DRAFT_FORMAT_CORRECTION, retry[0]['content'])
        self.assertNotIn(writing.DRAFT_FORMAT_CORRECTION, later[0]['content'])
        self.assertEqual(window['attempts'][0]['shape_error'], 'unknown_section')
        self.assertEqual(window['attempts'][0]['response_format'], 'json_object')
        self.assertNotIn('response_format', window['attempts'][1])
        self.assertNotIn('response_format', rw['draft_windows'][3]['attempts'][0])
        self.assertEqual(window['drafts'], dict(ticketing=[dict(text='有出处的票务。[S1]', refs=['S1'])]))
        self.assertEqual([d['code'] for d in window['diagnostics']],
            ['draft_citation_missing', 'supplement_uncited_dropped'])
        ticketing = [json.loads(c[1]['content']) for c in calls if 'drafts' in json.loads(c[1]['content'])
            and json.loads(c[1]['content'])['sections'][0]['key'] == 'ticketing']
        self.assertEqual(len(ticketing), 1)
        self.assertNotIn('没有出处的票务。', writing.encoded(ticketing[0]['drafts']))
        self.assertEqual(rw['supplement']['sections'], ['ticketing'])

    def test_all_uncited_supplement_is_dropped_without_a_citation_retry(self):
        answer = writing.encoded(dict(sections=dict(ticketing=['本窗未见相关记录。'])))
        e, result, calls, _ = supplement_run(lambda ref, _: answer)
        rw = writing_of(result)
        self.assertEqual(rw['supplement']['status'], 'no_candidates')
        self.assertEqual(rw['supplement']['calls'], 2)
        self.assertEqual(len(supplement_calls(calls)), 2)
        self.assertEqual(len(rw['draft_windows']), 2)
        self.assertEqual(rw['section_plans']['ticketing'], dict(expected=0))

    def test_truncated_supplement_is_not_split_and_discards_the_round(self):
        _, base, _, _ = supplement_run(baseline=True)
        e, result, calls, _ = supplement_run(lambda ref, _: dict(content='', finish_reason='length'))
        rw = writing_of(result)
        self.assertEqual((rw['supplement']['status'], rw['supplement']['reason']), ('discarded', 'output_truncated'))
        self.assertEqual(len(supplement_calls(calls)), 1)
        self.assertIsNone(rw['stop_reason'])
        self.assertEqual(without_supplement(rw), without_supplement(writing_of(base)))

    def test_hidden_supplemented_section_does_not_borrow_report_wide_credit(self):
        def compose(key, body):
            if key == 'ticketing':
                return '## 票务安排\n票务另有安排。[S999]'
        e, result, _, _ = supplement_run(lambda ref, _: cited(ref, 'ticketing', 'handoff'), compose=compose)
        rw = writing_of(result)
        self.assertTrue(section(rw, 'context')['completed'])
        self.assertTrue(section(rw, 'handoff')['completed'])
        self.assertFalse(section(rw, 'ticketing')['completed'])
        self.assertFalse(rw['completed'])

    def test_supplemented_section_with_only_uncited_sentences_is_not_complete(self):
        def compose(key, body):
            if key == 'ticketing':
                return '## 票务安排\n票务另行通知。'
        e, result, _, _ = supplement_run(lambda ref, _: cited(ref, 'ticketing', 'handoff'), compose=compose)
        rw = writing_of(result)
        self.assertFalse(section(rw, 'ticketing')['completed'])
        self.assertFalse(rw['completed'])

    # P1-A
    def test_supplemented_body_never_flips_a_hidden_drafted_section(self):
        def compose(key, body):
            if key == 'context':
                return '## 活动背景\n交接事项另有安排。[S999]'
        _, base, _, _ = supplement_run(baseline=True, compose=compose)
        e, result, _, _ = supplement_run(lambda ref, _: cited(ref, 'ticketing', 'handoff'), compose=compose)
        before, after = writing_of(base), writing_of(result)
        self.assertFalse(section(before, 'context')['completed'])
        self.assertFalse(section(after, 'context')['completed'])
        self.assertTrue(section(after, 'ticketing')['completed'])
        self.assertTrue(section(after, 'handoff')['completed'])
        self.assertFalse(after['completed'])
        self.assertTrue(writing.writing_checkpoint_valid(after, run_id='run'))
        self.assertTrue(_writing_window_coverage(after, after['reading'], compact=True))

    # P1-B
    def test_semantic_review_runs_never_supplement(self):
        _, _, base_calls, _ = supplement_run(baseline=True, semantic=True, run=False)
        e, _, calls, _ = supplement_run(lambda ref, _: cited(ref, 'ticketing', 'handoff'), semantic=True, run=False)
        self.assertEqual(supplement_calls(calls), [])
        self.assertIsNone(getattr(e, 'supplement', None))
        self.assertEqual(calls, base_calls)
        self.assertEqual(len(e.draft_windows), 2)

    # P1-2
    def test_round_not_sent_when_the_whole_round_and_composition_floor_do_not_fit(self):
        _, base, _, _ = supplement_run(baseline=True)
        original = writing.RecordWriting.supplement_missing

        def capped(self, processed):
            self.budget.max_total_input = self.budget.total_input + 1
            return original(self, processed)

        with patch.object(writing.RecordWriting, 'supplement_missing', capped):
            e, result, calls, _ = supplement_run(lambda ref, _: cited(ref, 'ticketing', 'handoff'))
        rw = writing_of(result)
        self.assertEqual(rw['supplement'], dict(status='not_sent', targets=['ticketing', 'handoff'], sections=[],
            windows_sent=0, calls=0, reason='cumulative_input_cap'))
        self.assertEqual(supplement_calls(calls), [])
        self.assertEqual(without_supplement(rw), without_supplement(writing_of(base)))

    def test_format_retry_is_checked_before_it_is_sent(self):
        def cap(e, ref):
            e.budget.max_total_input = e.budget.total_input + 1
        e, result, calls, _ = supplement_run(lambda ref, _: INVALID_JSON, hook=cap)
        rw = writing_of(result)
        self.assertEqual((rw['supplement']['status'], rw['supplement']['reason']), ('discarded', 'cumulative_input_cap'))
        self.assertEqual(len(supplement_calls(calls)), 1)
        self.assertEqual(len(rw['draft_windows']), 2)

    def test_composition_recomputed_before_adoption(self):
        _, base, _, _ = supplement_run(baseline=True)

        def cap(e, ref):
            if ref == 'S2':
                e.budget.max_total_input = e.budget.total_input + 1
        e, result, calls, _ = supplement_run(lambda ref, _: cited(ref, 'ticketing', 'handoff'), hook=cap)
        rw = writing_of(result)
        self.assertEqual((rw['supplement']['status'], rw['supplement']['reason'], rw['supplement']['limit']),
            ('discarded', 'composition_budget', 'cumulative_input_cap'))
        self.assertEqual(compose_keys(calls), ['context'])
        self.assertEqual(without_supplement(rw), without_supplement(writing_of(base)))

    def test_composition_stop_stays_on_the_supplemented_section(self):
        _, base, _, _ = supplement_run(baseline=True)

        def compose(key, body):
            if key == 'ticketing':
                return ToolLoopBudgetExceeded('cumulative_input_cap')
        e, result, calls, _ = supplement_run(lambda ref, _: cited(ref, 'ticketing', 'handoff'), compose=compose)
        rw = writing_of(result)
        self.assertIsNone(rw['stop_reason'])
        self.assertEqual(rw['supplement']['composition_stop'], 'cumulative_input_cap')
        self.assertEqual(rw['section_plans']['ticketing']['error'], 'cumulative_input_cap')
        self.assertEqual(rw['section_plans']['handoff'], dict(expected=0))
        self.assertEqual(compose_keys(calls), ['context', 'ticketing'])
        self.assertEqual(section(rw, 'context'), section(writing_of(base), 'context'))

    def test_section_shape_failure_stops_later_supplemented_sections(self):
        def compose(key, body):
            if key == 'ticketing':
                return '没有标题的正文。'
        e, result, calls, _ = supplement_run(lambda ref, _: cited(ref, 'ticketing', 'handoff'), compose=compose)
        rw = writing_of(result)
        self.assertEqual(rw['supplement']['composition_stop'], writing.SECTION_SHAPE_ERROR)
        self.assertNotIn('handoff', compose_keys(calls))
        self.assertIsNone(rw['stop_reason'])

    def test_drafted_requests_match_baseline_byte_for_byte(self):
        _, base, _, _ = supplement_run(baseline=True)
        e, result, _, _ = supplement_run(lambda ref, _: cited(ref, 'ticketing', 'handoff'))
        before, after = writing_of(base), writing_of(result)
        self.assertEqual([w['request_hashes'] for w in after['draft_windows'][:2]],
            [w['request_hashes'] for w in before['draft_windows']])
        context = lambda rw: [p['request_hashes'] for p in rw['generation_parts'] if p['section_key'] == 'context']
        self.assertEqual(context(after), context(before))

    def test_adoption_batch_over_the_request_cap_discards_without_a_run_stop(self):
        _, base, _, _ = supplement_run(baseline=True)
        long_row = '很长的补充票务说明' * 400 + '。'  # one sentence: one oversized candidate

        def supplement(ref, calls):
            return cited(ref, 'ticketing', text=long_row) if ref == 'S1' else '{"sections":{}}'

        def shrink(e, ref):
            if ref == 'S2':  # after the last supplement request was admitted
                e.budget.max_input = 1500
        e, result, calls, saves = supplement_run(supplement, hook=shrink)
        rw = writing_of(result)
        self.assertEqual((rw['supplement']['status'], rw['supplement']['reason'], rw['supplement']['limit']),
            ('discarded', 'composition_budget', 'input_cap'))
        self.assertIsNone(rw['stop_reason'])
        self.assertEqual(compose_keys(calls), ['context'])
        self.assertEqual(len(supplement_calls(calls)), 2)
        self.assertTrue(all(w.get('supplement_sections') is None for s in saves for w in s.get('draft_windows') or []))
        self.assertEqual(len(rw['draft_windows']), 2)
        self.assertEqual(without_supplement(rw), without_supplement(writing_of(base)))
        self.assertTrue(writing.writing_checkpoint_valid(rw, run_id='run'))

    def test_counts_only_requests_that_reached_the_model(self):
        original = writing.RecordWriting.supplement_missing

        def refused(self, processed):
            def admit(payload, **kwargs):
                raise ToolLoopBudgetExceeded('cumulative_input_cap')
            self.budget.admit = admit
            return original(self, processed)

        with patch.object(writing.RecordWriting, 'supplement_missing', refused):
            e, result, calls, _ = supplement_run(lambda ref, _: cited(ref, 'ticketing', 'handoff'))
        rw = writing_of(result)
        self.assertEqual((rw['supplement']['status'], rw['supplement']['reason']), ('discarded', 'cumulative_input_cap'))
        self.assertEqual((rw['supplement']['windows_sent'], rw['supplement']['calls']), (0, 0))
        self.assertEqual(supplement_calls(calls), [])
        self.assertIsNone(rw['stop_reason'])

        e, result, calls, _ = supplement_run(lambda ref, _: INVALID_JSON if ref == 'S1' else '{"sections":{}}')
        rw = writing_of(result)
        self.assertEqual((rw['supplement']['windows_sent'], rw['supplement']['calls']), (1, 2))

    # P1-3
    def test_discarded_round_never_reaches_saves_hashes_or_seal(self):
        texts = ['用药记录。', '收费记录。', '检查记录。']

        def first(ref):
            return '{"sections":{}}' if ref == 'S1' else None

        def supplement(ref, calls):
            if ref == 'S1':
                return cited(ref, 'ticketing', text='只在补问里出现的票务。')
            return cited(ref, 'ticketing') if ref == 'S2' else INVALID_JSON

        e, result, calls, saves = supplement_run(supplement, first=first, texts=texts)
        rw = writing_of(result)
        self.assertEqual((rw['supplement']['status'], rw['supplement']['reason']),
            ('discarded', writing.DRAFT_SHAPE_ERROR))
        self.assertEqual(rw['supplement']['windows_sent'], 3)
        self.assertEqual(len(supplement_calls(calls)), 4)
        self.assertTrue(saves)
        self.assertTrue(all(len(s.get('draft_windows') or []) <= 3 for s in saves))
        self.assertTrue(all(w.get('supplement_sections') is None for s in saves for w in s.get('draft_windows') or []))
        self.assertEqual(len(rw['draft_windows']), 3)
        self.assertNotIn('S1', rw['source_claims'])
        self.assertTrue(_writing_window_coverage(rw, rw['reading'], compact=True))
        self.assertTrue(writing.writing_checkpoint_valid(rw, run_id='run'))

    def test_adopted_windows_are_hashed_after_filtering_and_sealed(self):
        answer = writing.encoded(dict(sections=dict(ticketing=['票务。[S1]', '无出处。'], handoff=['交接。[S1]'])))
        e, result, _, _ = supplement_run(lambda ref, _: answer if ref == 'S1' else cited(ref, 'handoff'))
        rw = writing_of(result)
        for window in rw['draft_windows']:
            self.assertEqual(window['drafts_hash'], writing._support_hash(window['drafts']))
        self.assertEqual([w['index'] for w in rw['draft_windows']], [1, 2, 3, 4])
        self.assertTrue(_writing_window_coverage(rw, rw['reading'], compact=True))
        self.assertTrue(writing.writing_checkpoint_valid(rw, run_id='run'))
        self.assertTrue(rw['completed'], rw['sections'])

    def test_cancel_during_supplement_keeps_staged_windows_out(self):
        e, result, calls, _ = supplement_run(lambda ref, _: ToolLoopBudgetExceeded('cancelled'))
        rw = writing_of(result)
        self.assertEqual(rw['stop_reason'], 'cancelled')
        self.assertEqual(len(rw['draft_windows']), 2)
        self.assertNotIn('supplement', rw)


class MidsectionTests(unittest.TestCase):
    def test_writes_missing_sections_in_author_order(self):
        cases = [
            ('用药', ['context', 'handoff'], ['ticketing']),
            ('收费', ['ticketing', 'handoff'], ['context']),
            ('检验', ['ticketing'], ['context', 'handoff']),
        ]
        for kind, present, targets in cases:
            with self.subTest(kind=kind):
                texts = [kind + '记录一。', kind + '记录二。']
                _, result, calls, _ = supplement_run(
                    lambda ref, _: cited(ref, *targets, text=texts[int(ref[1:]) - 1]),
                    first=lambda ref: cited(ref, *present, text=texts[int(ref[1:]) - 1]), texts=texts)
                rw = writing_of(result)
                sent = supplement_calls(calls)
                self.assertEqual(len(sent), 2)
                self.assertEqual(rw['supplement']['targets'], targets)
                self.assertEqual(compose_keys(calls), list(TITLES))
                self.assertEqual(compose_keys(calls[:calls.index(sent[0])]), list(TITLES)[:list(TITLES).index(targets[0])])
                for index, call in enumerate(c for c in calls if 'drafts' in json.loads(c[1]['content'])):
                    prior = json.loads(call[1]['content']).get('prior_sections', [])
                    self.assertEqual([row['title'] for row in prior], list(TITLES.values())[:index])
                self.assertTrue(rw['completed'], rw['sections'])

    def test_midsection_empty_or_out_of_window_keeps_original_composition(self):
        first = lambda ref: cited(ref, 'context', 'handoff')
        _, baseline, base_calls, _ = supplement_run(first=first, baseline=True)
        for answer in ('{"sections":{}}', cited('S999', 'ticketing')):
            with self.subTest(answer=answer):
                _, result, calls, _ = supplement_run(lambda ref, _: answer, first=first)
                rw = writing_of(result)
                self.assertEqual(rw['supplement']['status'], 'no_candidates')
                self.assertEqual(len(supplement_calls(calls)), 2)
                self.assertEqual([c for c in calls if c not in supplement_calls(calls)], base_calls)
                self.assertEqual(without_supplement(rw), without_supplement(writing_of(baseline)))

    def test_withholds_supplement_retry_and_preserves_ordinary_retry(self):
        def compose(key, body):
            count[key] = count.get(key, 0) + 1
            if key in ('context', 'ticketing') and count[key] == 1:
                return '没有标题的正文。'

        count = {}
        e, result, calls, _ = supplement_run(lambda ref, _: cited(ref, 'context'),
            first=lambda ref: cited(ref, 'ticketing', 'handoff'), compose=compose,
            configure=lambda e: setattr(e, 'max_steps', 2))
        rw = writing_of(result)
        self.assertEqual(compose_keys(calls), ['context', 'ticketing', 'ticketing', 'handoff'])
        self.assertEqual(rw['supplement']['composition_stop'], 'max_steps')
        self.assertEqual(rw['section_plans']['context'], dict(expected=1, error='max_steps'))
        self.assertEqual(len(rw['generation_parts'][0]['request_hashes']), 1)
        self.assertTrue(section(rw, 'ticketing')['completed'])
        self.assertFalse(section(rw, 'context')['completed'])
        self.assertTrue(section(rw, 'handoff')['completed'])
        self.assertIsNone(rw['stop_reason'])
        self.assertTrue(writing.writing_checkpoint_valid(rw, run_id='run'))
        self.assertTrue(_writing_window_coverage(rw, rw['reading'], compact=True))
        for part in rw['generation_parts']:
            if part['status'] == 'generated':
                fragment = rw['prose'][part['output_start']:part['output_end']]
                self.assertEqual(part['output_hash'], writing._support_hash(fragment))
            else:
                self.assertNotIn('output_start', part)
        self.assertEqual(rw['prose_hash'], sha256(rw['prose'].encode()).hexdigest())
        self.assertFalse(rw['completed'])
        readback = derive(result['output_object'], status=result['status'], trace=result['trace'],
            reason=result.get('error'), version=e.version, run_id='run')
        self.assertEqual(readback['state'], 'incomplete')

    def test_corrected_supplement_request_is_measured_with_its_format_instructions(self):
        def configure(e):
            nonlocal engine
            engine = e
            engine.budget.use_host_direct_close_input_reserve()

        def compose(key, body):
            if key == 'context':
                schemas, kwargs = engine.generation_tools(), engine.call_kwargs()
                first = engine.generation_messages(key, batch=engine.pending_batch)
                retry = engine.section_reask(first, key)
                budget = engine.budget
                first_charge = budget.request_charge(budget.payload(first, schemas, kwargs))
                retry_charge = budget.request_charge(budget.payload(retry, schemas, kwargs))
                self.assertGreater(retry_charge, first_charge)
                ordinary_charge = engine.later_composition_charge(['ticketing', 'handoff'], keep_slices=True)
                budget.max_total_input = budget.total_input + ordinary_charge + first_charge
                return '没有标题的正文。'

        engine = None
        _, result, calls, _ = supplement_run(lambda ref, _: cited(ref, 'context'),
            first=lambda ref: cited(ref, 'ticketing', 'handoff'),
            compose=compose, configure=configure, charge=True)
        report = writing_of(result)
        self.assertEqual(compose_keys(calls), list(TITLES))
        self.assertEqual(report['supplement']['composition_stop'], 'cumulative_input_cap')
        self.assertEqual([s['completed'] for s in report['sections']], [False, True, True])
        self.assertIsNone(report['stop_reason'])

    def test_later_supplement_yields_after_earlier_supplement_retries(self):
        count = 0

        def compose(key, body):
            nonlocal count
            if key == 'context':
                count += 1
                if count == 1:
                    return '没有标题的正文。'

        _, result, calls, _ = supplement_run(lambda ref, _: cited(ref, 'context', 'ticketing'),
            first=lambda ref: cited(ref, 'handoff'), compose=compose,
            configure=lambda e: setattr(e, 'max_steps', 2))
        rw = writing_of(result)
        self.assertEqual(compose_keys(calls), ['context', 'context', 'handoff'])
        self.assertEqual(rw['supplement']['composition_stop'], 'max_steps')
        self.assertTrue(section(rw, 'context')['completed'])
        self.assertFalse(section(rw, 'ticketing')['completed'])
        self.assertTrue(section(rw, 'handoff')['completed'])
        self.assertIsNone(rw['stop_reason'])

    def test_recalculates_when_long_supplement_prose_repacks_an_ordinary_section(self):
        excerpts = ['检验记录一。', '检验记录二。']
        texts = [excerpt * 70 for excerpt in excerpts]
        trial_counts = []
        original = writing.RecordWriting.later_composition_charge

        def count_batches(e, keys, **options):
            charge = original(e, keys, **options)
            if 'batch_counts' in options:
                trial_counts.append(options['batch_counts']['handoff'])
            return charge

        def configure(e):
            e.max_steps = 2
            e.budget.max_input = 3500

        def compose(key, body):
            if key == 'context':
                return '## 活动背景\n' + '检验记录一。[S1]\n' * 340

        with patch.object(writing.RecordWriting, 'later_composition_charge', count_batches):
            _, result, calls, _ = supplement_run(
                lambda ref, _: cited(ref, 'context', 'ticketing', text='检验记录一。'),
                first=lambda ref: cited(ref, 'handoff', text=excerpts[int(ref[1:]) - 1]),
                compose=compose, texts=texts, configure=configure)
        rw = writing_of(result)
        self.assertEqual(trial_counts, [1, 1, 2])
        self.assertEqual(compose_keys(calls), ['context', 'handoff', 'handoff'])
        self.assertEqual(rw['supplement']['composition_stop'], 'max_steps')
        self.assertEqual(rw['section_plans']['handoff']['expected'], 2)
        self.assertTrue(section(rw, 'handoff')['completed'])
        self.assertFalse(section(rw, 'ticketing')['completed'])
        self.assertIsNone(rw['stop_reason'])

    def test_later_undrafted_date_listing_still_composes_from_its_originals(self):
        e = slice_engine(slices={'handoff': [decl(LT)]}, windowed=True)

        def draft(ref, system):
            key = 'ticketing' if writing.DRAFT_SUPPLEMENT in system else 'context'
            return cited(ref, key)

        result, calls = run_date_slice(e, draft)
        report = writing_of(result)
        self.assertEqual(report['supplement']['targets'], ['ticketing'])
        self.assertEqual(compose_keys(calls), list(TITLES))
        listed = json.loads(calls[-1][1]['content'])
        self.assertEqual(listed['drafts'], [])
        self.assertTrue(listed['date_slices'][0]['refs'])
        self.assertEqual(report['date_slices'][0]['delivered'], 'complete')
        self.assertTrue(report['completed'])

    def test_later_undrafted_name_list_still_composes_from_its_hits(self):
        from app.services.name_list import parse

        def configure(e):
            e.name_list_field = dict(FIELD, list_section=TITLES['handoff'])
            e.name_list_entries = parse(LIST)
            full = e.batches[0]
            e.find_name_list(full)
            e.draft_batches = [e.subset(full, [ref]) for ref in full['mapping']]

        _, result, calls, _ = supplement_run(lambda ref, _: cited(ref, 'ticketing'),
            texts=ROWS[:2], configure=configure)
        report = writing_of(result)
        self.assertEqual(report['supplement']['targets'], ['ticketing'])
        self.assertEqual(compose_keys(calls), list(TITLES))
        listed = json.loads(calls[-1][1]['content'])
        self.assertEqual(listed['drafts'], [])
        self.assertTrue(listed['name_list']['hits'])
        self.assertEqual(set(report['name_list']['delivered']), {row['id'] for row in listed['name_list']['hits']})
        self.assertTrue(report['completed'])

    def test_unsupported_midsection_does_not_borrow_other_sections_completion(self):
        def compose(key, body):
            if key == 'ticketing':
                return '## 票务安排\n票务另有安排。[S999]'

        e, result, _, _ = supplement_run(lambda ref, _: cited(ref, 'ticketing'),
            first=lambda ref: cited(ref, 'context', 'handoff'), compose=compose)
        report = writing_of(result)
        self.assertTrue(writing.writing_checkpoint_valid(report, run_id='run'))
        self.assertEqual([s['completed'] for s in report['sections']], [True, False, True])
        self.assertFalse(report['completed'])
        readback = derive(result['output_object'], status=result['status'], trace=result['trace'],
            reason=result.get('error'), version=e.version, run_id='run')
        self.assertEqual(readback['state'], 'incomplete')

    def test_empty_initial_drafts_and_semantic_review_do_not_trigger_midsection(self):
        def answer(*args):
            self.fail('unexpected supplement')

        for first, semantic in [(lambda ref: '{"sections":{}}', False),
                                (lambda ref: cited(ref, 'context', 'handoff'), True)]:
            with self.subTest(semantic=semantic):
                e, _, calls, _ = supplement_run(answer, first=first, semantic=semantic, run=False)
                self.assertEqual(supplement_calls(calls), [])
                self.assertIsNone(getattr(e, 'supplement', None))

    def test_cancel_during_midsection_supplement_keeps_staged_windows_out(self):
        _, result, calls, _ = supplement_run(
            lambda ref, _: cited(ref, 'ticketing') if ref == 'S1' else ToolLoopBudgetExceeded('cancelled'),
            first=lambda ref: cited(ref, 'context', 'handoff'))
        rw = writing_of(result)
        self.assertEqual(rw['stop_reason'], 'cancelled')
        self.assertEqual(compose_keys(calls), ['context'])
        self.assertEqual(len(rw['draft_windows']), 2)
        self.assertNotIn('supplement', rw)


if __name__ == '__main__':
    unittest.main()
