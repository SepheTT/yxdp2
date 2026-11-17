"""Synthetic raw opt-in time delivery; reader receipts keep their original date."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import packet_narrative_preparation as narrative
from app.services import packet_v2_input as inputs
from app.services import patient_record_snapshots as owner
from tests.support import packet_v2 as sample
from tests.unit.test_packet_narrative import column, proposal, response, source
from tests.unit.test_record_source_raw_entries import enumerate_text, material


VISIT_DATE = 'synthetic-visit-date'
EXPLICIT_TIME = 'synthetic-explicit-record-time'
TEXT = '甲乙丙丁'


def reader_host():
    """Two genuine continuation deliveries, deliberately carrying visit_date."""
    windows, calls = {}, []
    for index, (lo, hi) in enumerate(((0, 2), (2, 4))):
        ref = f'synthetic-ref-{index}'
        windows[ref] = dict(source=dict(source_ref=ref, source_kind='record',
            unit_id='synthetic-unit', version_id='synthetic-version', parse_run_id='synthetic-parse',
            encounter_id='synthetic-encounter', record_document_id='synthetic-document',
            representation='full_text', start=lo, end=hi, source_date=VISIT_DATE,
            citation_eligible=True))

    def dispatch(name, args):
        calls.append((name, deepcopy(args)))
        index = 1 if args.get('continuation') else 0
        saved = windows[f'synthetic-ref-{index}']['source']
        payload = dict(items=[dict(text=TEXT[saved['start']:saved['end']], source=deepcopy(saved))],
            complete=index == 1)
        if index == 0:
            payload['continuation'] = 'synthetic-next'
        return SimpleNamespace(payload=payload)

    return SimpleNamespace(dispatch=dispatch, returned=lambda *args: None,
        registry=SimpleNamespace(delivery_windows=windows)), calls


def read_row(row_id, *, recorded_time=...):
    value = dict(row_id=row_id, sources=[dict(unit_id='synthetic-unit', page_no=None,
        char_start=0, char_end=len(TEXT))])
    if recorded_time is not ...:
        value['recorded_time_raw'] = recorded_time
    return value


class RawRecordedTime(unittest.TestCase):
    def test_raw_parent_child_and_fragments_have_explicit_null_without_visit_date_fallback(self):
        enumeration = enumerate_text('1. 项甲\n2. 项乙')
        for row in enumeration['all_rows'] + enumeration['target_rows']:
            self.assertIn('recorded_time_raw', row)
            self.assertIsNone(row['recorded_time_raw'])
            for fragment in row['sources']:
                self.assertIn('recorded_time_raw', fragment)
                self.assertIsNone(fragment['recorded_time_raw'])
                self.assertIsNone(fragment['source_date'])
        self.assertEqual(enumeration['all_rows'][0]['raw_fields']['visit_date'], '2026-01-02')
        self.assertTrue(all(row['raw_fields']['recorded_time_raw'] is None
            for row in enumeration['target_rows']))

    def test_raw_reader_parent_child_dedup_and_continuations_keep_null_on_material_copy(self):
        host, calls = reader_host()
        original_receipts = deepcopy(host.registry.delivery_windows)
        rows = [read_row('parent', recorded_time=None), read_row('child', recorded_time=None)]
        materials, gaps = inputs.read_source_rows(host, rows, lambda: None)
        self.assertEqual(gaps, [])
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(materials), 4)
        for item in materials:
            self.assertIn('recorded_time_raw', item['source'])
            self.assertIsNone(item['source']['recorded_time_raw'])
            self.assertIsNone(item['source']['source_date'])
        unique = inputs.deduplicate_materials(materials)
        self.assertEqual(len(unique), 2)
        self.assertTrue(all(set(item['object_ids']) == {'parent', 'child'} for item in unique))
        self.assertTrue(all('recorded_time_raw' in item['source'] and
            item['source']['recorded_time_raw'] is None for item in unique))
        self.assertEqual(host.registry.delivery_windows, original_receipts)

    def test_explicit_non_null_slot_is_delivered_instead_of_reader_visit_date(self):
        host, _ = reader_host()
        receipts = deepcopy(host.registry.delivery_windows)
        materials, gaps = inputs.read_source_rows(host,
            [read_row('parent', recorded_time=EXPLICIT_TIME)], lambda: None)
        self.assertEqual(gaps, [])
        self.assertTrue(all(item['source'].get('recorded_time_raw') == EXPLICIT_TIME
            and item['source']['source_date'] == EXPLICIT_TIME for item in materials))
        self.assertEqual(host.registry.delivery_windows, receipts)

    def test_legacy_reader_without_raw_slot_retains_exact_material_bytes(self):
        host, _ = reader_host()
        receipts = deepcopy(host.registry.delivery_windows)
        materials, gaps = inputs.read_source_rows(host, [read_row('legacy')], lambda: None)
        expected = [dict(kind='source_row', text=TEXT[lo:hi],
            source=deepcopy(receipts[f'synthetic-ref-{index}']['source']),
            object_ids=['legacy'], check_ids=[])
            for index, (lo, hi) in enumerate(((0, 2), (2, 4)))]
        self.assertEqual(gaps, [])
        self.assertEqual(json.dumps(materials, ensure_ascii=False, sort_keys=True),
            json.dumps(expected, ensure_ascii=False, sort_keys=True))
        self.assertEqual(host.registry.delivery_windows, receipts)
        snap, directory = material(TEXT, raw=dict(name='甲'))
        legacy = owner.enumerate_source_rows(snap, directory, dict(selections=[dict(
            data_types=['SYNTHETIC'], name_field='name', source_locator=sample.LOC)]))
        self.assertNotIn('recorded_time_raw', legacy['all_rows'][0])
        self.assertNotIn('recorded_time_raw', legacy['all_rows'][0]['sources'][0])
        self.assertEqual(legacy['all_rows'][0]['sources'][0]['source_date'], '2026-01-02')

    def test_raw_narrative_prepare_dedup_and_final_annotation_use_null_without_changing_registry(self):
        enumeration = enumerate_text(TEXT)
        version = sample.version(1)
        frozen = sample.frozen(version)
        columns = [column(), column('b')]
        frozen['fact_preparation'].update(source_sets=[], scope_annotation=None, columns=columns)
        snapshot = sample.snapshot(enumeration['target_rows'], version)
        snapshot['source_enumeration'] = {k: v for k, v in enumeration.items()
            if k not in ('objects', 'all_rows', 'target_rows')}
        saved = source(TEXT, uid=enumeration['all_rows'][0]['sources'][0]['unit_id'], date=VISIT_DATE)
        ref = saved['source']['source_ref']
        record = SimpleNamespace(source_enumeration=enumeration, conn=None,
            registry=SimpleNamespace(delivery_windows={ref: dict(source=deepcopy(saved['source']))}))
        receipts = deepcopy(record.registry.delivery_windows)
        originals = dict(originals=[dict(text=TEXT, source=deepcopy(saved['source']))], gap=None, coverage={})
        context = SimpleNamespace(prepare=lambda *args, **kwargs: deepcopy(originals))
        with patch.object(inputs, 'read_source_rows', return_value=([], [])), \
                patch('app.services.per_check_packet_record_context.RecordContext', return_value=context), \
                patch('app.services.per_check_packet_retrieval.prepare_v2_references', return_value=([], [])):
            prepared = inputs.prepare(SimpleNamespace(item_input=record), frozen, snapshot, lambda: None)
        self.assertEqual(len(prepared['narrative_sources']), 1)
        raw_material = prepared['narrative_sources'][0]
        self.assertEqual(raw_material['column_ids'], ['a', 'b'])
        self.assertIn('recorded_time_raw', raw_material['source'])
        self.assertIsNone(raw_material['source']['recorded_time_raw'])
        self.assertIsNone(raw_material['source']['source_date'])
        plan = narrative.plan(frozen, prepared['narrative_sources'], columns)
        segment = plan['segments'][0]
        self.assertIsNone(json.loads(segment['request']['messages'][1]['content'])['materials'][0]['recorded_time'])
        processed = narrative.process(segment, response(segment, [proposal(TEXT)]))
        final = narrative.finalize(plan, [processed])
        self.assertEqual(len(final['facts']), 1)
        self.assertIsNone(final['facts'][0]['annotations'][0]['recorded_time'])
        self.assertEqual(record.registry.delivery_windows, receipts)

    def test_explicit_null_survives_continuation_and_duplicate_merge_in_any_order(self):
        first = source('甲乙', date=VISIT_DATE)
        second = source('丙丁', start=2, date=VISIT_DATE)
        whole = source(TEXT, date=VISIT_DATE)
        for parts, index in (([first, second], 0), ([first, second], 1), ([whole, whole], 0),
                ([whole, whole], 1)):
            with self.subTest(lengths=[len(item['text']) for item in parts], explicit_index=index):
                values = deepcopy(parts)
                values[index]['source']['recorded_time_raw'] = None
                units = narrative.coalesce(values)
                self.assertEqual(len(units), 1)
                self.assertEqual(units[0]['text'], TEXT)
                self.assertIsNone(units[0]['recorded_time'])
        explicit = source(TEXT, date=VISIT_DATE)
        explicit['source']['recorded_time_raw'] = EXPLICIT_TIME
        self.assertEqual(narrative.coalesce([explicit])[0]['recorded_time'], EXPLICIT_TIME)

    def test_legacy_narrative_without_raw_slot_keeps_visit_date_and_input_bytes(self):
        sources = [source('甲乙', date=VISIT_DATE), source('丙丁', start=2, date=VISIT_DATE)]
        before = json.dumps(sources, ensure_ascii=False, sort_keys=True)
        plan = narrative.plan(sample.frozen(sample.version(1)), sources, [column()])
        self.assertEqual(plan['source_units'][0]['recorded_time'], VISIT_DATE)
        self.assertEqual(json.loads(plan['segments'][0]['request']['messages'][1]['content'])
            ['materials'][0]['recorded_time'], VISIT_DATE)
        self.assertEqual(json.dumps(sources, ensure_ascii=False, sort_keys=True), before)


if __name__ == '__main__':
    unittest.main()
