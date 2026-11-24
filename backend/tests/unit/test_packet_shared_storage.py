"""Large shared packet projections round trip through their storage owner."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from fastapi import HTTPException

from app.core.database import dumps_json
from app.services import packet_storage
from app.services.packet_source_storage import MATERIAL_REF
from app.services.per_check_packet_contract import SOURCE_ENUMERATION_SUMMARY


def fixture(count=360):
    run = 'synthetic-run'
    frozen = {'coverage_projection': SOURCE_ENUMERATION_SUMMARY}
    materials, members, windows, physical = [], [], [], []
    rows, reasons = {}, {}
    for index in range(count):
        row_id = 'rs_' + f'{index:032x}'
        detail = f'synthetic-row-{index}'
        unit = f'detail:{detail}:0'
        locator = dict(kind='snapshot_detail', detail_id=detail, unit_id=unit, end=12,
                       version_id='synthetic-version', record_document_id='synthetic-document')
        source_ref = str(UUID(int=index + 1))
        source = dict(source_ref=source_ref, source_kind='record', representation='full_text', page_no=None,
                      unit_id=unit, locator=locator, source_date='synthetic-date', start=0, end=12)
        text = '合成资料测试合成资料测试'
        window = dict(source=source, text=text, start=0, end=12, source_ref=source_ref)
        windows.append(window)
        physical.append(dict(his_receipt=[source_ref, 0, 0, {'source_kind':'record'}, True, True, False, []]))
        materials.append(dict(kind='source_row', text=text, source=source,
                              object_ids=[row_id], check_ids=[]))
        rows[row_id] = [dict(page_no=None, unit_id=unit, char_start=0, char_end=12,
                             locator=locator, detail_id=detail, source_date='synthetic-date', citation_eligible=False)]
        members.append(dict(row_id=row_id, selected='included', verified=True, unknown_fields=[],
                            missing_identity_fields=[]))
        reasons[row_id] = ['source_set:fixture']
    # A missing identity must survive without a receipt. An inline mixed
    # window and differently ordered PDF location must also survive.
    unknown_id = 'unread-mixed-id'
    rows[unknown_id] = [dict(unit_id='pdf-fixture', page_no=7, char_start=1, char_end=3)]
    reasons[unknown_id] = ['source_set:fixture']
    members.append(dict(row_id=unknown_id, selected='unknown', verified=False, unknown_fields=['field'],
                        missing_identity_fields=['identity']))
    windows.append(dict(source_ref='inline-window', source={'source_kind':'kb'}, text='inline'))
    physical.append(windows[-1])
    materials.append(dict(kind='reference', text='inline', source={'source_kind':'kb'}, object_ids=[], check_ids=[]))
    row_ids = list(rows)
    coverage = dict(source_sets={'fixture': {'members':members, 'enumeration_complete':False}},
                    originals=dict(expected_source_rows=row_ids, read_source_rows=row_ids[:-1],
                                   missing_source_rows=[unknown_id], complete=False))
    required = dict(schema_version='required-source-rows/v1', rows=rows,
                    by_object={'obj':dict(row_ids=row_ids, reasons=reasons,
                        read_source_rows=row_ids[:-1], missing_source_rows=[unknown_id], complete=False)})
    preparation = dict(materials=materials, coverage=coverage, required_sources=required)
    return (run, frozen, preparation, {'run_id':run, 'windows':windows},
            {'records':physical, 'qas':['synthetic-qa'], 'layouts':[{}], 'wire_hash':'synthetic-window-hash'})


class SharedPreparationStorageTests(TestCase):
    def test_proof_literal_reuse_does_not_reuse_self_paths_or_skip_a_ref_hash(self):
        from app.services import packet_storage as codec

        def reference(root, path, value):
            return {codec.REF: dict(root=root, path=path, hash=codec.wire_hash(value))}

        resource = {'windows': {'k': ['literal']}}
        cached, shared = {}, {}
        attempts = [{'page': reference('resource', ['windows', 'k'], ['literal']),
                     'raw': 'attempt', 'self': reference('self', [0, 'raw'], 'attempt')}]
        result = {'raw': 'result', 'self': reference('self', ['raw'], 'result'),
                  'page': reference('resource', ['windows', 'k'], ['literal']),
                  'adopted': reference('attempts', [0, 'page'], ['literal'])}

        def hydrate(value):
            roots = {'resource': resource}
            decoded = codec.unpack(attempts, roots, read_only=True, row_literals=cached, shared_literals=shared)
            return codec.unpack(value, {**roots, 'attempts': decoded}, read_only=True,
                row_literals=cached, shared_literals=shared, decoded_roots=('attempts',))

        self.assertEqual(hydrate(result), {'raw': 'result', 'self': 'result',
                                           'page': ['literal'], 'adopted': ['literal']})
        result['page'][codec.REF]['hash'] = 'synthetic-drift'
        with self.assertRaisesRegex(ValueError, '^packet_storage_reference_drift$'):
            hydrate(result)
        result['page'] = reference('self', ['page'], None)
        with self.assertRaisesRegex(ValueError, '^packet_storage_reference_cycle$'):
            hydrate(result)

    def test_shared_wire_restores_locations_and_unknown_rows_from_ordinals(self):
        run, frozen, preparation, windows, physical = fixture()
        conn = object()
        with patch('app.services.packet_source_storage.pack_windows', return_value=physical), \
                patch('app.services.packet_source_storage.restore_windows', return_value=windows) as restore:
            value = packet_storage.shared_payload(frozen, preparation, windows, conn=conn)
            raw = dumps_json(value)
            self.assertFalse('detail:synthetic-row-142:0' in raw)
            self.assertFalse(str(UUID(int=143)) in raw)
            self.assertNotIn(dumps_json(preparation['coverage']['source_sets']['fixture']['members'][142]), raw)
            restored = packet_storage.expand_shared(
                {'run_id':run, 'options_json':dumps_json({'_packet_execution':frozen}), 'packet_shared_json':raw},
                conn=conn)
            self.assertEqual(dumps_json(restored['windows']), dumps_json(windows))
            self.assertEqual(dumps_json(restored['preparation']), dumps_json(preparation))
            self.assertEqual(dumps_json(restore.call_args.args[2]), dumps_json(physical))
            expired = packet_storage.evidence_payload(restored['windows'], physical_windows=restored['physical_windows'])
            self.assertEqual(packet_storage.expand_shared(
                {'run_id':run, 'packet_shared_json':dumps_json(expired)}, conn=conn)['windows'], windows)
            damaged = deepcopy(value)
            damaged['preparation']['scope'] = {'altered': True}
            with self.assertRaisesRegex(ValueError, 'packet_shared_projection_drift'):
                packet_storage.expand_shared({'run_id':run, 'options_json':dumps_json({'_packet_execution':frozen}),
                    'packet_shared_json':dumps_json(damaged)}, conn=conn)
            restore.side_effect = HTTPException(403, 'forbidden')
            with self.assertRaises(HTTPException):
                packet_storage.expand_shared({'run_id':run, 'options_json':dumps_json({'_packet_execution':frozen}),
                    'packet_shared_json':raw}, conn=conn)

    def test_equal_original_row_sequences_share_one_ordered_projection(self):
        run, frozen, preparation, windows, physical = fixture()
        originals = preparation['coverage']['originals']
        originals.update(read_source_rows=list(originals['expected_source_rows']), missing_source_rows=[])
        with patch('app.services.packet_source_storage.pack_windows', return_value=physical), \
                patch('app.services.packet_source_storage.restore_windows', return_value=windows):
            value = packet_storage.shared_payload(frozen, preparation, windows, conn=object())
            stored = value['preparation']['coverage']['originals']
            self.assertIsInstance(stored['expected_source_rows'], list)
            self.assertEqual(stored['read_source_rows'], {'same_as_expected':True})
            expanded = packet_storage.expand_shared({'run_id':run, 'packet_shared_json':dumps_json(value),
                'options_json':dumps_json({'_packet_execution':frozen})}, conn=object())
            self.assertEqual(dumps_json(expanded['preparation']), dumps_json(preparation))
