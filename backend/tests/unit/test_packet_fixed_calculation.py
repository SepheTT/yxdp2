from copy import deepcopy
import json
from types import SimpleNamespace
import unittest

from app.services import packet_fixed_calculation as fixed, packet_v2_input as inputs
from app.services.check_items_contract import ItemIdentityError, digest, freeze
from app.services.packet_required_storage import PAIR_SCHEMA, pack_required_sources, restore_required_sources
from app.services.packet_v2_contract import bound_content
from app.services.packet_v2_required_sources import page_scope, select_pairs, validate_delivery
from tests.support.packet_v2 import frozen, version
from tests.unit.test_fixed_calculation import (
    condition, expand, item, plan, rule, segment, select, slot, source_slot, summary,
)


def material_row(rid, text, *, data_type='MEDICATION', original=None):
    detail_id = 'detail-' + rid
    loc = dict(detail_id=detail_id, detail_start=0, detail_end=len(text),
               record_document_id='synthetic-document')
    source = dict(unit_id='unit-' + rid, page_no=None, char_start=0, char_end=len(text), locator=loc)
    row = dict(row_id='rs_' + rid, detail_id=detail_id, data_type=data_type,
               sources=[source], raw_fields={}, verified=True, source_order=0)
    detail = dict(id=detail_id, data_type=data_type, data_content=text,
                  decode_status='decoded_object', data_source='LONGTERM_ORDER', data_json=original or {})
    unit = dict(unit_id=source['unit_id'], full_text=text)
    return row, detail, unit


class PacketFixedCalculationTests(unittest.TestCase):
    def setUp(self):
        self.contract = version()['output_schema']['result_contract']
        self.frozen = frozen(modern=True, projected=True, reason_first=True)
        self.frozen['source_rows']['selections'][0]['data_types'] = ['MEDICATION']
        slots = [source_slot('rows', name=slot('drug_name'), route=slot('route'), kind=slot('data_source'),
                             start=slot('order_start_date', 'date', role='start'),
                             end=slot('order_end_date', 'date', role='end'),
                             dose=slot('dose_number', 'decimal'), unit=slot('dose_unit', 'unit'),
                             freq=slot('frequency', 'coefficient')),
                 source_slot('case', discharge=slot('discharge_date', 'date', role='fallback'))]
        selection = select(rule('route_a', condition('name', 'contains', '合成品种'),
                                condition('route', 'eq', 'A'), category='A'),
                           rule('route_b', condition('name', 'contains', '合成品种'),
                                condition('route', 'eq', 'B'), category='B'))
        expansion = expand('selected', additional_inputs=['case'],
                           missing_end=dict(field='discharge', source_ref='case'))
        spec = plan(selection, expansion, segment(),
                    summary(item('daily', 'segments', 'sum_daily', value_field='dose', unit='mg',
                                 coefficient_field='freq', coefficients={'QD':'1'}), groups=['category']), sources=slots)
        for delivery in spec['deliveries']:
            delivery['check_ids'] = ['c2' if delivery['projection'] == 'summary' else 'c1']
        self.frozen['fact_preparation'].update(calculation_plan=spec, scope_annotation=None, source_sets=[
            dict(id='rows', data_types=['MEDICATION']), dict(id='case', data_types=['CASE_INFO'])])
        record = {'drug_name':'合成品种附加规格', 'route':'A', 'order_start_date':'2024-02-28',
                  'dose':'0.5 mg', 'frequency':'QD'}
        self.records = [
            material_row('a', self.original(record), original=record),
            material_row('b', self.original(record | {'route':'B', 'dose':'0.5', 'order_end_date':'2024-02-29'}),
                         original=record | {'route':'B', 'dose':'0.5', 'order_end_date':'2024-02-29'}),
            material_row('dep', '{"unrelated":"不应进入请求","discharge_date":"2024-03-01"}',
                         data_type='CASE_INFO', original={'discharge_date':'2024-03-01'}),
        ]
        rows, details, units = map(list, zip(*self.records))
        self.rows = rows
        self.enumeration = dict(all_rows=rows, complete=True, identity={
            'kind':'source_only', 'version_id':'synthetic-record', 'parse_run_id':'synthetic-parse',
            'snapshot_sha256':'snapshot', 'manifest_sha256':'manifest'})
        self.native = dict(payload=SimpleNamespace(data=details), units=units)
        self.calculated = fixed.prepare(self.enumeration, self.native, self.frozen, lambda: None)

    def original(self, values):
        from app.services.patient_record_his_mapping import LABELS
        return '\n'.join(f'{LABELS[key][0]}：{value}' for key, value in values.items())

    def test_adapter_retains_exact_fallback_slice_and_local_unit_gap(self):
        receipt = self.calculated['receipt']
        self.assertEqual(len(self.calculated['objects']), 2)
        a, b = self.calculated['objects']
        self.assertTrue(a.startswith('seg_') and b.startswith('seg_'))
        self.assertEqual([r['row_id'] for r in self.calculated['objects'][a]['members']], ['rs_a'])
        first = [o for o in receipt['outputs'][a].values() if o['step_id'] == 'segments'][0]
        self.assertEqual(first['value']['dates'], ['2024-02-28', '2024-02-29', '2024-03-01'])
        source_row = next(row for row in self.calculated['source_rows'] if row['row_id'] == 'rs_dep')
        location, = source_row['sources']
        self.assertEqual(self.records[-1][2]['full_text'][location['char_start']:location['char_end']], '2024-03-01')
        self.assertEqual(receipt['gaps'], [dict(object_id=b, check_id='c2',
                         codes=['unit_missing_or_mismatched', 'number_missing_or_invalid'])])
        self.assertNotIn('rs_dep', self.calculated['by_pair'].get((a, 'c3'), {}))
        fixed.verify_receipt(receipt, fixed.prepare(self.enumeration, self.native, self.frozen, lambda: None)['receipt'])
        tampered = deepcopy(receipt)
        tampered['run_id'] = 'other-run'
        with self.assertRaises(ItemIdentityError):
            fixed.verify_receipt(receipt, tampered)

    def test_adapter_does_not_turn_an_unlocated_endpoint_into_a_missing_one(self):
        detail = self.native['payload'].data[0]
        detail['data_json'] = detail['data_json'] | {'order_end_date': '2024-02-29'}
        result = fixed.prepare(self.enumeration, self.native, self.frozen, lambda: None)
        object_id, obj = next((oid, obj) for oid, obj in result['objects'].items()
                              if obj['members'][0]['row_id'] == 'rs_a')
        self.assertIn('end_date_invalid', obj['issues'])
        views = result['receipt']['outputs'][object_id].values()
        self.assertTrue(all(w['row_id'] != 'rs_dep' for view in views for w in view['evidence']))

    def test_row_summary_binds_by_contributors_without_requiring_segment_group(self):
        spec = self.frozen['fact_preparation']['calculation_plan']
        spec['steps'][-1] = summary(item('total', 'selected', value_field='dose', unit='mg'))
        self.enumeration['all_rows'] = [self.rows[0], self.rows[-1]]
        self.calculated = fixed.prepare(self.enumeration, self.native, self.frozen, lambda: None)
        oid, = self.calculated['objects']
        total, = [view for view in self.calculated['receipt']['outputs'][oid].values()
                  if view['step_id'] == 'summed']
        self.assertEqual(total['value']['group'], {})
        self.assertEqual(total['value']['items']['total']['value'], '0.5')
        self.assertEqual(self.calculated['receipt']['gaps'], [])
        snapshot, prepared = self.as_packet()
        request = inputs.request(self.frozen, snapshot, prepared, [(oid, 'c2')])
        self.assertTrue(any(m['kind'] == 'fixed_calculation'
                            for m in request['manifest']['host_map'].values()))

    def test_row_summary_spanning_distinct_segments_is_not_delivered_to_either(self):
        spec = self.frozen['fact_preparation']['calculation_plan']
        spec['steps'][-1] = summary(item('total', 'selected', value_field='dose', unit='mg'))
        original = self.records[1][1]['data_json'] | {'dose': '0.5 mg'}
        second = material_row('b', self.original(original), original=original)
        self.enumeration['all_rows'][1], self.native['payload'].data[1], self.native['units'][1] = second
        calculated = fixed.prepare(self.enumeration, self.native, self.frozen, lambda: None)
        self.assertEqual([gap['codes'] for gap in calculated['receipt']['gaps']],
                         [['calculation_output_unavailable']] * 2)

    def test_summary_from_a_different_segmentation_is_rejected_before_saving(self):
        prep = self.frozen['fact_preparation']
        spec = prep['calculation_plan']
        spec['steps'].insert(-1, segment(group_by=['route']) | {'id': 'other_segments'})
        spec['steps'][-1] = summary(item('total', 'other_segments', 'count_dates'))
        with self.assertRaisesRegex(ValueError, 'packet_fixed_calculation_summary_scope_invalid'):
            fixed.validate_declaration(prep['calculation_plan'], prep, self.frozen['source_rows'], ['c1', 'c2', 'c3'])

    def as_packet(self):
        snapshot = freeze(self.contract, self.calculated['objects'], complete=True, generation=self.enumeration['identity'],
            context=dict(general_run_id=self.frozen['run_id'], encounter_id='synthetic-encounter',
                         version_id='synthetic-record'), version_id=self.frozen['skill_version_id'])
        receipt = self.calculated['receipt']
        snapshot.update(fixed_calculation={key: receipt[key] for key in (
            'plan_hash', 'receipt_hash', 'source_identity', 'object_mapping_hash')}, packet_v2=bound_content(self.frozen))
        snapshot['snapshot_hash'] = digest({k:v for k,v in snapshot.items() if k != 'snapshot_hash'})
        required = select_pairs(snapshot, self.calculated['source_rows'], self.calculated['by_pair'])
        full_text = {unit['unit_id']:unit['full_text'] for _, _, unit in self.records}
        materials = []
        for row in self.calculated['source_rows']:
            rid = row['row_id']
            objects = [obj['object_id'] for obj in snapshot['objects']
                       if rid in {member['row_id'] for member in obj['members']}]
            for loc in row['sources']:
                start, end = loc['char_start'], loc['char_end']
                materials.append(dict(kind='source_row', text=full_text[loc['unit_id']][start:end],
                    source=dict(source_ref='ref-' + rid, unit_id=loc['unit_id'], locator=loc['locator'],
                                start=start, end=end, citation_eligible=True),
                    object_ids=objects, check_ids=[], row_id=rid,
                    source_row_identity={k:row[k] for k in ('detail_id', 'data_type')}))
        materials.extend(fixed.materials_for(receipt))
        return snapshot, dict(materials=materials, scope={}, host_pairs={}, required_sources=required,
                              coverage={}, fixed_calculation_receipt=receipt)

    def test_request_pair_delivery_and_tamper(self):
        for encoding in ('layout', 'none'):
            with self.subTest(encoding=encoding):
                before = deepcopy(self.frozen)
                if encoding == 'none':
                    self.frozen.pop('background_encoding')
                snapshot, prepared = self.as_packet()
                a, b = snapshot['object_ids']
                request = inputs.request(self.frozen, snapshot, prepared, [(a, 'c1'), (b, 'c3')])
                manifest = request['manifest']
                self.assertEqual(inputs.validate_manifest(manifest), request['messages'])
                self.assertNotIn('rs_', json.dumps(request['messages'], ensure_ascii=False))
                self.assertNotIn('不应进入请求', json.dumps(request['messages'], ensure_ascii=False))
                calc_materials = [m for m in manifest['host_map'].values() if m['kind'] == 'fixed_calculation']
                self.assertTrue(calc_materials)
                for material in calc_materials:
                    fixed.validate_bound_material(material, manifest['host_map'], manifest['target_pairs'],
                        manifest['fixed_calculation_receipt_hash'], prepared['fixed_calculation_receipt'])
                bad = deepcopy(manifest['host_map'])
                original = next(m for m in bad.values() if m.get('row_id') == 'rs_dep')
                original['source_pairs'] = [[b, 'c3']]
                with self.assertRaises(ItemIdentityError):
                    validate_delivery(manifest['required_sources'], bad, pairs=manifest['target_pairs'])
                proof = deepcopy(calc_materials[-1])
                proof['fixed_witnesses'][0]['evidence_refs'] = []
                with self.assertRaises(ItemIdentityError):
                    fixed.validate_bound_material(proof, manifest['host_map'], manifest['target_pairs'],
                                                  manifest['fixed_calculation_receipt_hash'])
                bad = deepcopy(manifest['host_map'])
                dependency = next(m for m in bad.values() if m.get('row_id') == 'rs_dep')
                dependency['text'] = '2024-03-02'
                with self.assertRaisesRegex(ItemIdentityError, 'witness_literal_mismatch'):
                    fixed.validate_bound_material(calc_materials[-1], bad, manifest['target_pairs'],
                                                  manifest['fixed_calculation_receipt_hash'])
                small_scope = page_scope(prepared['required_sources'], [(a, 'c3')])
                self.assertEqual(set(small_scope['rows']), {'rs_a'})
                self.frozen = before

    def test_pair_index_packing_and_ordinal_corruption(self):
        rows = [material_row(f'{idx:03}', '合成原文')[0] for idx in range(256)]
        snapshot = dict(objects=[dict(object_id='seg_a:b', members=rows), dict(object_id='seg_a', members=rows[1:])],
                        check_ids=['c', 'b:c'])
        expected = select_pairs(snapshot, rows, {})
        packed = pack_required_sources(expected)
        self.assertEqual(packed['schema_version'], PAIR_SCHEMA)
        restored = restore_required_sources(json.loads(json.dumps(packed)))
        self.assertEqual(restored, expected)
        broken = deepcopy(packed)
        broken['base_sequences'][0][0] = -1
        with self.assertRaises(ItemIdentityError):
            restore_required_sources(broken)
        broken = deepcopy(packed)
        broken['checks_by_object']['seg_a'].append('b:c')
        with self.assertRaises(ItemIdentityError):
            restore_required_sources(broken)

    def test_shared_pair_materials_use_separate_ordinals(self):
        from unittest.mock import patch
        from app.core.database import dumps_json
        from app.services import packet_storage
        from app.services.packet_shared_storage import PAIR_FORMAT
        from app.services.packet_v2_required_sources import PAIR_VERSION
        from tests.unit.test_packet_shared_storage import fixture

        run, declaration, preparation, windows, physical = fixture()
        old = preparation['required_sources']
        binding = old['by_object']['obj']
        preparation['required_sources'] = dict(schema_version=PAIR_VERSION, by_pair={
            'seg_first': {'c1':binding, 'c2':binding}, 'seg_second': {'c1':binding}}, rows=old['rows'])
        for material in preparation['materials']:
            if material['kind'] == 'source_row':
                material['row_id'] = material['object_ids'][0]
                material['object_ids'] = ['seg_first', 'seg_second']
        preparation['materials'].append(dict(kind='fixed_calculation', text='', object_ids=['seg_first'],
                                              check_ids=['c1'], output_id='synthetic', receipt_hash='frozen'))
        with patch('app.services.packet_source_storage.pack_windows', return_value=physical), \
                patch('app.services.packet_source_storage.restore_windows', return_value=windows):
            packed = packet_storage.shared_payload(declaration, preparation, windows, conn=object())
            self.assertEqual(packed['projection'], PAIR_FORMAT)
            materials = packed['preparation']['materials']
            self.assertEqual(len(materials['templates']), 1)
            self.assertEqual(materials['rows'][10][-2:], [10, 0])
            self.assertEqual(materials['rows'][-1]['kind'], 'fixed_calculation')
            stored = dict(run_id=run, options_json=dumps_json({'_packet_execution':declaration}),
                          packet_shared_json=dumps_json(packed))
            restored = packet_storage.expand_shared(stored, conn=object())
            self.assertEqual(dumps_json(restored['preparation']), dumps_json(preparation))


if __name__ == '__main__':
    unittest.main()
