"""Synthetic originals over the private run's shared-table/row-only shape.

No patient text or identifiers. Adjacent rows end/start with ASCII digits;
the same object original can occur twice under one physical source_ref.
"""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
from pathlib import Path
import json
import unittest
from unittest.mock import patch

from app.services import per_object_scope_service as scope_service
from app.services.check_items_contract import freeze
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.tool_runtime.document_delivery import DocumentDelivery


def shared_table():
    registry = HostReceiptRegistry(request_id='r', scope=SCOPE_SKILL_KB, run_id='r')
    registry.windowed_delivery = True
    delivery = DocumentDelivery(registry, None, [])
    texts = ['1 家具 10\n', '2 家具 20\n', '家具 三。\n', '家具 三。\n']
    text = '列头\n' + ''.join(texts)
    ref = 'record-original-shared'
    rows, group, raw, objects = [], [], [], {}
    offset = len('列头\n')
    for i, original in enumerate(texts):
        row = dict(row_no=i+5, start=offset, end=offset+len(original))
        rows.append(row)
        oid = 'o'+str(i)
        objects[oid] = dict(name='家具', source_role='order',
            sources=[dict(page_no=1, unit_id='table-u', row_no=row['row_no'])]*2)
        group.append(dict(object_id=oid, rows=[dict(text=original,
            source=dict(source_ref=ref, start=row['start'], end=row['end']))]))
        raw.append(dict(object_id=oid, decision='out_of_scope', scope_quote='家具排除',
            basis=[dict(source_ref=ref, quote=original.strip())], reason='此对象属于家具类别'))
        offset = row['end']
    source = dict(source_ref=ref, source_kind='record', source_role='object', general_run_id='r',
        page_no=1, unit_id='table-u', start=0, end=len(text), table_rows=rows,
        encounter_id='e', version_id='ev', parse_run_id='p', citation_eligible=True)
    registry.prepare_window(ref, start=0, end=len(text), text=text, source=source)
    registry.return_window(ref)
    checks = [dict(check_id='c', label='字段', instruction='核对原文',
        assessed_basis_roles=['object_original', 'reference_original'], scope_basis_roles=['object_original'])]
    snapshot = freeze(dict(object_collection='medication_entries', checks=checks), objects,
        complete=True, generation={}, context=dict(general_run_id='r', encounter_id='e', version_id='ev'), version_id='v')
    ri = SimpleNamespace(registry=registry, delivery=delivery, run_id='r', conn=None, context={})
    return ri, snapshot, group, raw, dict(text='只纳入设备；家具排除')


class ScopeBasisWiring(unittest.TestCase):
    def validate(self, ri, snapshot, group, raw, scope):
        # Domain ACL lookup is outside this unit fixture. All send, quote,
        # row attribution, scope policy and literal gates run unmocked.
        with patch('app.services.check_items_contract.authorize_source', return_value=None):
            return scope_service.validate_decisions(raw, group, scope, ri, snapshot)

    def test_shared_table_adjacent_numeric_rows_and_duplicate_originals(self):
        ri, snap, group, raw, scope = shared_table()
        ri.delivery.input_sent(scope_service.messages(scope, group))
        result = self.validate(ri, snap, group, raw, scope)
        self.assertEqual([d['decision'] for d in result.values()], ['out_of_scope']*4)
        for obj, d in zip(group, result.values()):
            basis = d['items'][0]['basis'][0]
            self.assertEqual(basis['start'], obj['rows'][0]['source']['start'])
            self.assertEqual(basis['end'], obj['rows'][0]['source']['end']-1)

    def test_without_row_ranges_only_duplicate_original_stays_uncertain(self):
        from app.services.check_items_contract import resolve_item_basis
        ri, snap, group, raw, scope = shared_table()
        ri.delivery.input_sent(scope_service.messages(scope, group))
        def old_resolver(*args, **kwargs):
            kwargs.pop('source_ranges', None)
            return resolve_item_basis(*args, **kwargs)
        with patch.object(scope_service, 'resolve_item_basis', side_effect=old_resolver):
            result = self.validate(ri, snap, group, raw, scope)
        # Row separators now survive citation normalization, so the two unique
        # numeric rows remain valid without source_ranges. The last duplicate
        # still resolves to the preceding object's row and must be rejected.
        self.assertEqual([d['decision'] for d in result.values()],
            ['out_of_scope', 'out_of_scope', 'out_of_scope', 'uncertain'])
        self.assertEqual(result['o3']['gap'], 'scope_object_basis_invalid')

    def test_extracted_private_shared_source_shapes(self):
        shapes = json.loads((Path(__file__).parents[1]/'fixtures/per_object_scope_basis_shape.json').read_text())
        for sample, shape in shapes.items():
            ri, snap, _, _, scope = shared_table()
            # Reuse exact field shapes and source/duplicate relationships from
            # private evidence, with entirely synthetic originals and IDs.
            ri.registry.delivery_windows.clear()
            objects, group, raw, table_rows, texts = {}, [], [], {}, {}
            for i, obj in enumerate(shape['objects']):
                oid = 'o'+str(i)
                originals, sources, claims = [], [], []
                for row in obj['rows']:
                    ref = 'physical-'+str(row['source_index'])
                    text = ('1 ' if row['ascii_start_count'] else '类别 ')+'家具 '+str(row['quote_group'])
                    text += ' 10' if row['ascii_end_count'] else '。'
                    text += '\n'
                    lo = len(texts.get(ref, '列头\n'))
                    texts[ref] = texts.get(ref, '列头\n')+text
                    rows = table_rows.setdefault(ref, [])
                    rows.append(dict(row_no=len(rows)+1, start=lo, end=lo+len(text)))
                    originals.append(dict(text=text, source=dict(source_ref=ref, start=lo, end=lo+len(text))))
                    sources.append(dict(page_no=1, unit_id=ref, row_no=rows[-1]['row_no']))
                    claims.append(dict(source_ref=ref, quote=text.strip()))
                objects[oid] = dict(name='家具', source_role='order', sources=sources*2)
                group.append(dict(object_id=oid, rows=originals))
                raw.append(dict(object_id=oid, decision=obj['proposed_code'], scope_quote='家具排除',
                    basis=claims, reason='此对象属于家具类别'))
            for ref, text in texts.items():
                source = dict(source_ref=ref, source_kind='record', source_role='object', general_run_id='r',
                    page_no=1, unit_id=ref, start=0, end=len(text), table_rows=table_rows[ref], citation_eligible=True)
                ri.registry.prepare_window(ref, start=0, end=len(text), text=text, source=source)
                ri.registry.return_window(ref)
            snap = freeze(dict(object_collection='medication_entries', checks=snap['checks']), objects,
                complete=True, generation={}, context=dict(general_run_id='r',encounter_id='e',version_id='ev'),version_id='v')
            ri.delivery.input_sent(scope_service.messages(scope, group))
            result = self.validate(ri, snap, group, raw, scope)
            self.assertEqual([d['decision'] for d in result.values()], [d['decision'] for d in raw], sample)
            self.assertEqual(len(result), 21 if sample=='s1' else 8)

    def test_read_and_return_without_transport_still_rejected(self):
        ri, snap, group, raw, scope = shared_table()
        result = self.validate(ri, snap, group, raw, scope)
        self.assertTrue(all(d.get('gap')=='scope_object_basis_invalid' for d in result.values()))

    def test_other_batch_sent_cannot_supply_this_row(self):
        ri, snap, group, raw, scope = shared_table()
        ri.delivery.input_sent(scope_service.messages(scope, group[:1]))
        result = self.validate(ri, snap, group[1:2], raw[1:2], scope)
        self.assertEqual(result['o1']['gap'], 'scope_object_basis_invalid')

    def test_cross_object_quote_and_navigation_ref_rejected(self):
        for bad in ('cross_object', 'navigation'):
            ri, snap, group, raw, scope = shared_table()
            ri.delivery.input_sent(scope_service.messages(scope, group))
            if bad == 'cross_object':
                raw[0]['basis'] = deepcopy(raw[1]['basis'])
            else:
                raw[0]['basis'][0]['source_ref'] = 'record_index_navigation'
            result = self.validate(ri, snap, group, raw, scope)
            self.assertEqual(result['o0']['gap'], 'scope_basis_invalid')

    def test_matching_quote_does_not_replace_snapshot_row_ownership(self):
        ri, snap, group, raw, scope = shared_table()
        ri.delivery.input_sent(scope_service.messages(scope, group))
        snap['objects'][0]['sources'] = deepcopy(snap['objects'][1]['sources'])
        result = self.validate(ri, snap, group, raw, scope)
        self.assertEqual(result['o0']['gap'], 'scope_object_basis_invalid')

    def test_substring_numeric_boundary_still_rejected(self):
        ri, snap, group, raw, scope = shared_table()
        ri.delivery.input_sent(scope_service.messages(scope, group))
        raw[0]['basis'][0]['quote'] = '家具 1'
        result = self.validate(ri, snap, group, raw, scope)
        self.assertEqual(result['o0']['gap'], 'scope_object_basis_invalid')

    def test_recovery_does_not_upgrade_old_uncertain_decisions(self):
        ri, snap, group, raw, scope = shared_table()
        ri.delivery.input_sent(scope_service.messages(scope, group))
        old = {d['object_id']:scope_service.uncertain(d['object_id'], 'scope_object_basis_invalid') for d in raw}
        saved = dict(submission=dict(output_object=dict(decisions=raw, qualified_decisions=old)))
        with patch('app.services.check_items_contract.authorize_source', return_value=None):
            restored = scope_service.restore_decisions(saved, group, scope, ri, snap)
        self.assertEqual(restored, old)
