"""Offline replay of Phase 0 public document and synthetic record evidence.

The minimized fixture preserves result sections, quote checkpoints, document
cells, the actual document send intervals, and the frozen PPI audit. It does
not contain the archived requests, user records, or gateway metadata.
"""
import hashlib
import json
import unittest
from copy import deepcopy
from pathlib import Path

from app.services import authoring_review_compare as compare
from app.services import authoring_review_facts as facts
from app.services import authoring_review_loop as loop
from app.services import authoring_workspace_writing as writing
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.tool_runtime.document_delivery import DocumentDelivery
from app.services.tool_runtime.ordinary_file_submission import full_coverage
from app.services.workspace_workflow_result import chain_unit_id, _chain_entries

FROZEN = json.loads((Path(__file__).parents[1] / 'fixtures' / 'authoring_review_phase0.json').read_text())
ORIGINALS = FROZEN['originals']
CHECKPOINTS = {hashlib.sha256(text.encode()).hexdigest(): text for text in ORIGINALS}


def document(tag):
    preview = FROZEN[tag]
    items = facts.items('document-file', preview, [])
    sent = facts.document_delivery(preview['trace'],
        complete=full_coverage(preview['output_object']['coverage']))
    return {key: dict(item, delivery=sent) for key, item in items.items()}


def prose(tag):
    preview = FROZEN[tag]
    units = writing.project_preview(tag, preview)
    projected = facts.items('record-writing', preview, units,
        read_excerpt=lambda ref: CHECKPOINTS.get(ref['excerpt_sha256']))
    for key, item in projected.items():
        section = key.removeprefix('part:')
        recorded = [batch for batch in preview['requests'] if batch['section'] == section]
        entries = {ref['ref']: dict(ref=ref['ref'], ranges=ref['ranges'], locator=ref['locator'],
                                    _originals=[CHECKPOINTS[ref['sha256']]])
                   for batch in recorded for ref in batch['material'] if ref['ranges']}
        item['delivery'] = facts.delivery_fact('writing', entries.values())
        for paragraph in item['paragraphs']:
            paragraph['delivery'] = item['delivery']
    return projected


def chain(tag):
    preview = FROZEN[tag]
    units = []
    for step in preview['output_object']['steps']:
        units.append(dict(unit_id=chain_unit_id(step['key']), source_ids=[],
                          text='\n'.join(text for text, _ in _chain_entries(step))))
    return facts.items('fixed-workflow', preview, units)


def results(before, repeats, expected, complete=True, base_run_id=None):
    return {row['key']: row for row in compare.compare(
        compare.with_expectations(before, expected, run_id=base_run_id),
        [compare.with_expectations(run, expected) for run in repeats], expected, complete=complete)['rows']}


class ReviewPhase0(unittest.TestCase):
    def test_document_dosage_form_fixed_and_storage_kept(self):
        before, first, second = (document(f'B-doc-{tag}') for tag in ('old1', 'new1', 'new2'))
        form = [key for key in before if key.endswith(':form')]
        storage = [key for key in before if key.endswith(':storage')]
        expected = {key: dict(contains=['未标注'], target=True, coverage_reviewed=True) for key in form}
        reviews = results(before, [first, second], expected)
        self.assertEqual(len(form), 2)
        for key in form:
            self.assertEqual(reviews[key]['verdict'], 'fixed', reviews[key])
            self.assertTrue(all(run['delivery']['complete'] for run in reviews[key]['runs']))
        for key in storage:
            self.assertEqual(reviews[key]['verdict'], 'kept')

    def test_document_dosage_form_full_coverage_does_not_prove_an_unsent_page(self):
        before, first, second = (document(f'B-doc-{tag}') for tag in ('old1', 'new1', 'new2'))
        form = [key for key in before if key.endswith(':form')]
        expected = {key: dict(contains=['未标注'], target=True, coverage_reviewed=True,
                              source_location={'page': 999}) for key in form}
        reviews = results(before, [first, second], expected)
        self.assertEqual([reviews[key]['verdict'] for key in form], ['insufficient', 'insufficient'])

    def assert_scope_citations(self, tag, *, has_uses, expected_quotes):
        scope = prose(tag)['part:material']
        for use, title, original, expected_quote in zip(
                ('出院用药', '院内临时医嘱'), ('出院记录', '临时医嘱'),
                (ORIGINALS[2], ORIGINALS[7]), expected_quotes):
            with self.subTest(tag=tag, use=use):
                uses = [claim for claim in scope['claims'] if use in claim['text']]
                self.assertEqual(bool(uses), has_uses)
                if has_uses:
                    claim, = uses
                else:
                    # Look up the surviving page-identity statement for audit only.
                    claim, = [claim for claim in scope['claims'] if claim['text'].startswith(f'- {title}：')]
                self.assertEqual([basis['quote'] for basis in claim['basis']], [expected_quote])
                self.assertTrue(any(original in entry['_originals'] for entry in scope['delivery']['entries']))
                self.assertIs(compare._source_check(dict(scope, basis=claim['basis']), [original], {}),
                              expected_quote == original)

    def test_r2_replays_registered_feedback_without_new_answer_selectors(self):
        old, new1, new2 = ('B-write-old1', 'B-write-new1', 'B-write-new2')
        self.assertIsNone(FROZEN['r2_mark']['unit_id'])
        r2 = dict(scope='part:discharge', target=True, label=FROZEN['r2_mark']['text'])
        verdicts = results(prose(old), [prose(new1), prose(new2)], {'r2-mark': r2})
        self.assertEqual(verdicts['r2-mark']['verdict'], 'insufficient')
        self.assertTrue(verdicts['r2-mark']['manual'])
        self.assert_scope_citations(old, has_uses=True, expected_quotes=[ORIGINALS[2], ORIGINALS[7]])
        for tag in (new1, new2):
            self.assert_scope_citations(tag, has_uses=True, expected_quotes=[ORIGINALS[0], ORIGINALS[5]])
        # The archived receipts carry no fragment classification for the page titles.
        pending = {row['key']: row for row in loop.pending_changes(verdicts.values())}
        scope = pending['part:material']
        self.assertEqual(scope['verdict'], 'changed')
        self.assertFalse(scope.get('manual'))
        for side, references in zip((scope['before'], *scope['runs']),
                                    ({'S3', 'S8'}, {'S1', 'S6'}, {'S1', 'S6'})):
            actual = {citation.get('material_ref'): citation['quote'] for citation in side['basis']}
            self.assertEqual({ref: actual[ref] for ref in references},
                             {ref: ORIGINALS[int(ref[1:]) - 1] for ref in references})

    def test_r3_replays_two_direct_baselines_and_missing_discharge(self):
        direct_bases = ('B-write-new1', 'B-write-new2')
        repeats = ('B-r3-new1', 'B-r3-new2')
        for tag in direct_bases:
            self.assert_scope_citations(tag, has_uses=True, expected_quotes=[ORIGINALS[0], ORIGINALS[5]])
        for tag in repeats:
            self.assert_scope_citations(tag, has_uses=False, expected_quotes=[ORIGINALS[0], ORIGINALS[5]])
        selected = FROZEN['r3_mark']['unit_id']
        self.assertEqual(selected, 'material:0')
        self.assertEqual(FROZEN[repeats[1]]['status'], 'success')
        self.assertFalse(loop.complete(writing, FROZEN[repeats[1]]))
        for tag in direct_bases:
            with self.subTest(base=tag):
                before = prose(tag)
                _, anchor = next(facts.selected_items(before, selected))
                expected = {'r3-mark': dict(scope='part:material', target=True, run_id=tag,
                            label=FROZEN['r3_mark']['text'],
                            paragraph=dict(unit_id=selected, text_hash=compare.digest(anchor['value']), unique=True))}
                verdicts = results(before, [prose(run) for run in repeats], expected, complete=False, base_run_id=tag)
                self.assertEqual(verdicts['r3-mark']['verdict'], 'insufficient')
                self.assertTrue(verdicts['r3-mark']['manual'])
                pending = {row['key']: row for row in loop.pending_changes(verdicts.values())}
                scope = pending['part:material']
                self.assertEqual(scope['verdict'], 'changed')
                for use in ('出院用药', '院内临时医嘱'):
                    original, = [claim['body'].strip() for claim in before['part:material']['claims']
                                 if use in claim['text']]
                    self.assertIn(original, scope['lost_sentences'])
                discharge = verdicts['part:discharge']
                self.assertEqual(discharge['verdict'], 'undelivered')
                self.assertEqual(discharge['missing_runs'], [2])
                self.assertIn('证据不足', discharge['reason'])

    def test_workflow_second_step_delivered_but_dose_not_fixed(self):
        before, first, second = (chain(f'B-chain-seeded-{tag}') for tag in ('old1', 'new1', 'new2'))
        key = 'part:step_2:deliverable'
        reviews = results(before, [first, second], {key: dict(target=True,
            contains=['预防心肌梗死复发：建议每日剂量为3片'], excludes=['均建议每日服用1片'])})
        row = reviews[key]
        self.assertTrue(all(run['delivered'] for run in row['runs']))
        self.assertEqual(row['verdict'], 'unfixed')
        self.assertTrue(row['manual'])

    def test_ppi_requires_specific_object_coverage_and_does_not_equate_fewer_citations_with_regression(self):
        raw = FROZEN['ppi']

        def table(run_id):
            recorded = raw['runs'][run_id]
            units = [dict(unit_id=f"{item['object_id']}:{item['check_id']}", text=item['conclusion'],
                          reader_parts=dict(name='对象', label=item['check_id'], status=item['conclusion_code']))
                     for item in recorded['items']]
            report = {'table_ref': recorded['table_ref'], 'items': recorded['items']}
            run = facts.items('table-checking', {'output_object': report}, units)
            delivery = facts.document_delivery({'steps': [dict(step='document_delivery_snapshot',
                                                  windows=recorded.get('windows', []))]})
            return {key: dict(item, delivery=delivery) for key, item in run.items()}

        hard_ids = ('7afd1400', '1f0c600d')
        old, new = (table(run_id) for run_id in hard_ids)
        self.assertEqual(set(old), set(new))
        key, = old
        self.assertEqual([raw['runs'][run_id]['table_ref']['row_indices'] for run_id in hard_ids],
                         [[11, 12, 13], [11, 12, 13]])
        self.assertEqual([len(raw['runs'][run_id]['items'][0]['basis']) for run_id in hard_ids], [6, 5])
        self.assertEqual(results(old, [new], {})[key]['verdict'], 'changed')
        originals = raw['registered_originals']
        self.assertEqual([sum(any(text in original for original in entry['_originals'])
                              for entry in new[key]['delivery']['entries'])
                          for text in originals], [1, 1, 1])
        self.assertEqual([[any(text in basis['quote'] for basis in item[key]['basis']) for text in originals]
                          for item in (old, new)], [[True, True, True], [True, False, True]])
        lost = results(old, [new], {key: dict(allowed_sources=originals)})[key]
        self.assertEqual(lost['verdict'], 'regression')
        self.assertTrue(lost['manual'])

        old, new = (table(run_id) for run_id in ('3b9362e8', '2886ae83'))
        self.assertEqual(set(old), set(new))
        same, = [key for key, item in old.items() if item['check_id'] == 'check_4']
        self.assertEqual([len(item[same]['basis']) for item in (old, new)], [3, 1])
        actual = results(old, [new], {})
        self.assertEqual(actual[same]['verdict'], 'changed')
        self.assertFalse(actual[same].get('manual'))
        self.assertIn(same, [row['key'] for row in loop.pending_changes(actual.values())])
        manual, = [value for key, value in actual.items() if old[key]['check_id'] == 'check_5']
        self.assertEqual(manual['verdict'], 'regression')
        self.assertTrue(manual['manual'])

    def test_live_receipt_uses_saved_agent_trace_and_only_lists_actual_sends(self):
        trace = {'trace_json': {'agent_trace': FROZEN['B-doc-old1']['trace']},
                 'agent_trace_json': None, 'process_cleared_at': None}
        result = facts.document_delivery(facts._run_trace(trace))
        self.assertTrue(result['entries'])
        self.assertTrue(all(entry['ranges'] for entry in result['entries']))
        self.assertFalse(facts.document_delivery(facts._run_trace(dict(trace, process_cleared_at='cleared')))['entries'])
        returned = {'steps': [dict(step='document_delivery_snapshot', windows=[
            dict(source_ref='B1-not-sent', actually_sent=False, sent_ranges=[[0, 2]])])]}
        self.assertFalse(facts.document_delivery(returned)['entries'])
        saved = {'steps': [
            dict(step='document_delivery_actual_send', windows=[dict(source_ref='B1-sent', start=0, end=2)]),
            dict(step='document_delivery_snapshot', windows=[
                dict(source_ref='B1-sent', actually_sent=True, sent_ranges=[[0, 2]], start=0, text='原文')]),
        ]}
        window, = facts.document_delivery(saved)['entries']
        self.assertEqual(window['ranges'], [[0, 2]])
        self.assertEqual(window['_originals'], ['原文'])

    def test_one_shot_uses_actual_phase_and_check_scope(self):
        run_id = 'B1-table-receipt'
        registry = HostReceiptRegistry(request_id=run_id, scope=SCOPE_SKILL_KB, run_id=run_id)
        delivery = DocumentDelivery(registry, None, [])
        for ref, source in (
            ('row', {'object_id': 'B1-group'}), ('own', {}), ('other', {}), ('repair', {}), ('not-sent', {}),
        ):
            registry.prepare_window(ref, start=0, end=2, text='原文', source=dict(source, general_run_id=run_id))
            registry.return_window(ref)

        def message(entries):
            return {'role': 'user', 'content': json.dumps({'results': entries}, ensure_ascii=False)}

        def entry(ref, checks=()):
            return dict(source_ref=ref, text='原文', check_ids=list(checks))

        first = message([entry('row'), entry('own', ['A']), entry('other', ['B'])])
        delivery.input_sent([first])
        repair = message([entry('repair', ['A'])])
        not_sent = message([entry('not-sent', ['A'])])
        calls = {'first': {'delivery': deepcopy(registry.export_delivery_windows()), 'material': {'prepared': {
            'parts': [('rows', first), ('reference_data', not_sent)]}}}}
        delivery.input_sent([repair])
        calls['repair'] = {'delivery': registry.export_delivery_windows(), 'material': {'prepared': {
            'parts': [('rows', first), ('kb', repair)]}}, 'pairs': [['B1-group', 'A', []]]}
        row = {'run_id': run_id}
        trace = {'steps': delivery.steps}
        a = facts._one_shot_delivery(calls, row, {'object_id': 'B1-group', 'check_id': 'A'}, trace)
        b = facts._one_shot_delivery(calls, row, {'object_id': 'B1-group', 'check_id': 'B'}, trace)
        self.assertEqual([(e['ref'], e['phase'], e['shared']) for e in a['entries']], [
            ('row', 'first', True), ('own', 'first', False), ('repair', 'repair', False)])
        self.assertEqual([(e['ref'], e['phase']) for e in b['entries']], [('row', 'first'), ('other', 'first')])

    def test_single_or_incomplete_repeat_cannot_certify_a_fix(self):
        before = dict(value='旧值', delivered=True)
        after = dict(value='新值', delivered=True, evidence_ok=True, basis=[{'quote': '给定原文'}])
        expected = dict(contains=['新值'], allowed_sources=['给定原文'], target=True)
        self.assertEqual(compare.compare_item(before, [after], expected=expected)['verdict'], 'insufficient')
        self.assertEqual(compare.compare_item(before, [after, after], expected=expected, complete=False)['verdict'],
                         'insufficient')
