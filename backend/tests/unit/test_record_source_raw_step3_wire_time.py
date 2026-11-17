"""The real object and narrative request builders deliver declared record time."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import packet_v2_input as inputs
from app.services import packet_narrative_preparation as narrative
from app.services import packet_v2_required_sources as required
from app.services.check_items_contract import ItemIdentityError
from app.services.packet_v2_background import dumps, encode, publics
from tests.support import packet_v2 as sample
from tests.unit.test_packet_source_fields import refresh
from tests.unit.test_packet_narrative import column, source
from tests.unit.test_record_source_raw_entries import enumerate_text, selection
from tests.unit.test_record_source_raw_step3_time import POLICY
from tests.unit.test_record_source_raw_time import reader_host, read_row


TIME = '2026-01-02 10:30'


def receipt(value=TIME, gap=None):
    return dict(value=value, role='recorded_time_raw', sources=[] if value is None else [
        dict(unit_id='synthetic-unit', page_no=None, char_start=0, char_end=16)], gap=gap)


class DeclaredRecordTimeWire(unittest.TestCase):
    def test_declared_projection_through_real_reader_reaches_object_request(self):
        from app.services.record_source_raw_entries import parent_rows
        text = TIME + ' 合成记录\n明确栏目：条目甲'
        spec = selection(typed_body=False, headings=['明确栏目'])
        spec['raw_projection']['selectors'][0]['recorded_time'] = deepcopy(POLICY)
        enumeration = enumerate_text(text, spec=spec)
        rows = enumeration['target_rows']; parent = enumeration['all_rows'][0]
        location = parent['sources'][0]
        saved = source(text, uid=location['unit_id'], date='WRONG_VISIT_DATE')
        saved['source']['record_document_id'] = location['locator']['record_document_id']
        ref = saved['source']['source_ref']
        windows = {ref: dict(source=deepcopy(saved['source']))}
        host = SimpleNamespace(registry=SimpleNamespace(delivery_windows=windows),
            dispatch=lambda *a: SimpleNamespace(payload=dict(items=[deepcopy(saved)], complete=True)),
            returned=lambda *a: None)
        before = deepcopy(windows)
        materials, gaps = inputs.read_source_rows(host, [parent, *rows], lambda: None)
        self.assertEqual(gaps, [])
        frozen = sample.frozen(sample.version(1)); snapshot = sample.snapshot(rows, sample.version(1))
        preparation = dict(materials=materials, scope={}, host_pairs={},
            coverage=dict(preparation_complete=True, gaps=[]),
            required_sources=required.select(snapshot, {}, parent_rows=parent_rows(snapshot, [parent])))
        oid = rows[0]['row_id']
        request = inputs.request(frozen, snapshot, preparation, [[oid, 'c1']])
        public = json.loads(request['messages'][1]['content'])['target_materials'][0]
        self.assertEqual(public['text'], '条目甲')
        self.assertNotIn(TIME, public['text'])
        self.assertEqual(public['recorded_time']['value'], TIME)
        self.assertEqual(public['recorded_time']['role'], 'recorded_time_raw')
        self.assertEqual(public['recorded_time']['sources'][0]['char_start'], 0)
        self.assertEqual(public['recorded_time']['sources'][0]['char_end'], len(TIME))
        self.assertNotIn('locator', dumps(public['recorded_time']))
        self.assertEqual(inputs.validate_manifest(request['manifest']), request['messages'])
        self.assertEqual(windows, before)

    def test_real_request_includes_time_on_target_and_background_materials(self):
        for domain in ('MEDICATION', 'CHARGE', 'LABORATORY'):
            rows = [sample.row(1), sample.row(2)]
            for row in rows:
                row['data_type'] = domain
            frozen = sample.frozen(sample.version(1))
            snapshot = sample.snapshot(rows, sample.version(1))
            preparation = sample.preparation(rows)
            for material in preparation['materials'][:2]:
                material['recorded_time'] = receipt()
            request = inputs.request(frozen, snapshot, preparation, [['o1', 'c1']])
            body = json.loads(request['messages'][1]['content'])
            self.assertEqual(body['target_materials'][0]['recorded_time'], receipt())
            self.assertEqual(body['background_do_not_answer'][0]['recorded_time'], receipt())
            self.assertEqual(inputs.validate_manifest(request['manifest']), request['messages'])

    def test_old_null_slot_without_new_declaration_adds_no_public_time_bytes(self):
        rows = [sample.row(1)]
        frozen = sample.frozen(sample.version(1)); snapshot = sample.snapshot(rows, sample.version(1))
        preparation = sample.preparation(rows)
        baseline = inputs.request(frozen, snapshot, preparation, [['o1', 'c1']])
        preparation['materials'][0]['source'].update(recorded_time_raw=None, source_date=None)
        current = inputs.request(frozen, snapshot, preparation, [['o1', 'c1']])
        self.assertEqual(current['messages'], baseline['messages'])
        self.assertNotIn('recorded_time', json.loads(current['messages'][1]['content'])['target_materials'][0])

    def test_reader_uses_explicit_new_receipt_and_preserves_original_registry(self):
        host, _ = reader_host(); before = deepcopy(host.registry.delivery_windows)
        row = read_row('child', recorded_time=TIME)
        row['recorded_time'] = receipt()
        materials, gaps = inputs.read_source_rows(host, [row], lambda: None)
        self.assertFalse(gaps)
        self.assertTrue(all(material.get('recorded_time') == receipt() for material in materials))
        self.assertEqual(host.registry.delivery_windows, before)

    def test_time_tampering_under_refreshed_transport_hashes_is_rejected_for_all_codecs(self):
        for projected, encoded, templates in ((False, False, False), (False, True, False),
                (False, True, True), (True, False, False), (True, True, True)):
            with self.subTest(projected=projected, encoded=encoded, templates=templates):
                rows = [sample.row(1), sample.row(2)]
                frozen = sample.frozen(sample.version(1), modern=encoded or projected, projected=projected)
                snapshot = sample.snapshot(rows, sample.version(1)); preparation = sample.preparation(rows)
                for material in preparation['materials'][:2]:
                    material['recorded_time'] = receipt()
                request = inputs.request(frozen, snapshot, preparation, [['o1', 'c1']])
                manifest = deepcopy(request['manifest']); body = json.loads(request['messages'][1]['content'])
                self.assertIn('recorded_time', body['target_materials'][0])
                if encoded:
                    body['background_do_not_answer'] = encode(body['background_do_not_answer'], templates=templates)
                    manifest['background_encoding'] = body['background_do_not_answer']['schema_version']
                    manifest['schema_version'] = 'sent_manifest/v3' if projected else 'sent_manifest/v2'
                    refresh(manifest, body)
                inputs.validate_manifest(json.loads(dumps(manifest)))
                for mutation in ('change', 'delete', 'add_unknown'):
                    changed = deepcopy(manifest)
                    changed_body = json.loads(json.loads(changed['serialized_messages'])[1]['content'])
                    target = changed_body['target_materials'][0]
                    if mutation == 'change': target['recorded_time']['value'] = '2026-01-03 11:40'
                    elif mutation == 'delete': target.pop('recorded_time')
                    else: target['recorded_time']['gap'] = 'forged_gap'
                    refresh(changed, changed_body)
                    with self.assertRaises(ItemIdentityError):
                        inputs.validate_manifest(changed)

    def test_real_prepare_to_narrative_request_uses_exact_single_parent_time_and_keeps_registry(self):
        for multi in (False, True):
            with self.subTest(multi=multi):
                text = TIME + ' 合成记录\n明确栏目：条目甲'
                if multi: text += '\n2026-01-03 11:40 第二记录\n明确栏目：条目乙'
                spec = selection(typed_body=False, headings=['明确栏目'])
                spec['raw_projection']['selectors'][0]['recorded_time'] = deepcopy(POLICY)
                enumeration = enumerate_text(text, spec=spec)
                frozen = sample.frozen(sample.version(1))
                frozen['fact_preparation'].update(source_sets=[], scope_annotation=None, columns=[column()])
                frozen['checks'][0]['references'] = []
                snapshot = sample.snapshot(enumeration['target_rows'], sample.version(1))
                snapshot['source_enumeration'] = {k: v for k, v in enumeration.items()
                    if k not in ('objects', 'all_rows', 'target_rows')}
                parent = enumeration['all_rows'][0]; location = parent['sources'][0]
                saved = source(text, uid=location['unit_id'], date='WRONG_VISIT_DATE')
                saved['source']['record_document_id'] = location['locator']['record_document_id']
                ref = saved['source']['source_ref']
                record = SimpleNamespace(source_enumeration=enumeration, conn=None,
                    registry=SimpleNamespace(delivery_windows={ref: dict(source=deepcopy(saved['source']))}))
                before = deepcopy(record.registry.delivery_windows)
                original = dict(originals=[deepcopy(saved)], gap=None, coverage={})
                with patch.object(inputs, 'read_source_rows', return_value=([], [])), \
                        patch('app.services.per_check_packet_record_context.RecordContext',
                            return_value=SimpleNamespace(prepare=lambda *a, **k: deepcopy(original))), \
                        patch('app.services.per_check_packet_retrieval.prepare_v2_references', return_value=([], [])):
                    prepared = inputs.prepare(SimpleNamespace(item_input=record), frozen, snapshot, lambda: None)
                plan = narrative.plan(frozen, prepared['narrative_sources'], [column()])
                self.assertTrue(plan['segments'])
                body = json.loads(plan['segments'][0]['request']['messages'][1]['content'])
                self.assertEqual(body['materials'][0]['recorded_time'], None if multi else TIME)
                self.assertEqual(record.registry.delivery_windows, before)


if __name__ == '__main__':
    unittest.main()
