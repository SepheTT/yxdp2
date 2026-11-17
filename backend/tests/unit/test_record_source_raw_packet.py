"""Raw child targets retain exact parent background without sibling authority."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import packet_v2_input as inputs, packet_v2_required_sources as required
from app.services import packet_material_selection as backgrounds
from app.services import patient_record_snapshots as owner
from app.services.check_items_contract import freeze, digest
from tests.support import packet_v2 as sample
from tests.unit.test_record_source_raw_entries import enumerate_text, material, selection


class RawPacket(unittest.TestCase):
    def test_parent_required_with_no_background_and_after_all_excluded(self):
        from app.services.record_source_raw_entries import parent_rows
        enumeration = enumerate_text('1. 项甲\n2. 项乙')
        objects = [dict(object_id=k, **v) for k,v in enumeration['objects'].items()]
        snapshot = dict(objects=objects)
        parents = parent_rows(snapshot, enumeration['all_rows'])
        parent = enumeration['all_rows'][0]['row_id']
        plain = required.select(snapshot, {}, parent_rows=parents)
        for obj in objects:
            reasons = plain['by_object'][obj['object_id']]['reasons']
            self.assertEqual(reasons[parent], ['raw_parent_context'])
            self.assertEqual(reasons[obj['members'][0]['row_id']], ['object_original'])
            self.assertEqual(len(reasons), 2)
        sets = dict(bg=dict(spec=dict(name_field=None), members=enumeration['all_rows']))
        spec = dict(calculations=[], scope_annotation=None)
        protected = backgrounds.hard_dependencies(snapshot, sets, spec, parent_rows=parents)
        for obj in objects:
            self.assertIn('raw_parent_context', protected[obj['object_id']][parent])
        result = dict(preparation_kind=backgrounds.KIND, result_policy=backgrounds.RESULT_POLICY,
            candidates=[dict(row_id=parent)], kept_row_ids=[], excluded_row_ids=[parent], protected_by_object=protected)
        result['result_hash'] = digest(result)
        picked = required.select(snapshot, sets, selection=result, parent_rows=parents)
        self.assertEqual(plain['by_object'], picked['by_object'])

    def test_frozen_child_member_keeps_parent_relation_and_original_fragment_identity(self):
        enumeration = enumerate_text('1. 项甲\n2. 项乙')
        version = sample.version(1)
        contract = version['output_schema']['result_contract']
        contract['source_rows'] = dict(selections=[selection()])
        context = dict(general_run_id='run', encounter_id='encounter', version_id='version')
        frozen = freeze(contract, enumeration['objects'], complete=True, generation=dict(kind='source_only'),
            context=context, version_id='skill-version')
        for obj in frozen['objects']:
            row = obj['members'][0]
            self.assertEqual(row['parent_row_id'], enumeration['all_rows'][0]['row_id'])
            self.assertIn('raw_identity', row)
            self.assertEqual(obj['object_id'], row['row_id'])
            self.assertEqual(len(obj['members']), 1)

    def test_packet_prepare_reads_union_but_prepares_sets_from_parent_only(self):
        enumeration = enumerate_text('1. 项甲\n2. 项乙')
        version = sample.version(1)
        f = sample.frozen(version)
        f['fact_preparation'].update(source_sets=[], scope_annotation=None)
        f['checks'][0]['references'] = []
        s = sample.snapshot(list(enumeration['target_rows']), version)
        s['source_enumeration'] = {k:v for k,v in enumeration.items() if k not in ('objects','all_rows','target_rows')}
        record = SimpleNamespace(source_enumeration=enumeration, conn=None)
        host = SimpleNamespace(item_input=record)
        seen = []
        def read(_, rows, authority, **kwargs):
            seen.extend(r['row_id'] for r in rows)
            return [dict(kind='source_row',text='合成',source={},object_ids=[r['row_id']],check_ids=[]) for r in rows], []
        with patch.object(inputs, 'read_source_rows', side_effect=read), \
                patch('app.services.per_check_packet_record_context.RecordContext'), \
                patch('app.services.per_check_packet_retrieval.prepare_v2_references', return_value=([],[])):
            result = inputs.prepare(host, f, s, lambda:None)
        self.assertEqual(set(seen), {r['row_id'] for r in enumeration['all_rows']+enumeration['target_rows']})
        self.assertTrue(all(len(v['row_ids'])==2 for v in result['required_sources']['by_object'].values()))

    def test_no_opt_in_source_enumeration_shape_is_unchanged(self):
        snap, directory = material('普通原始明细', raw=dict(name='项甲'))
        old = dict(selections=[dict(data_types=['SYNTHETIC'], name_field='name', source_locator=sample.LOC)])
        result = owner.enumerate_source_rows(snap, directory, old)
        self.assertNotIn('target_rows', result)
        self.assertNotIn('raw_projection_coverage', result)
        self.assertEqual(next(iter(result['objects'])), result['all_rows'][0]['row_id'])

    def test_wire_roles_do_not_grant_parent_or_sibling_object_original(self):
        from app.services.record_source_raw_entries import parent_rows
        from app.services.packet_v2_codec import host_role
        for text in ('1. 项甲\n2. 项乙', '唯一项甲'):
            enumeration = enumerate_text(text)
            rows = enumeration['target_rows']
            f = sample.frozen(sample.version(1), modern=True, projected=True)
            s = sample.snapshot(rows, sample.version(1))
            parents = parent_rows(s, enumeration['all_rows'])
            needed = required.select(s, {}, parent_rows=parents)
            materials = []
            original, _ = material(text)
            units = {u['unit_id']:u for u in original['units']}
            for row in enumeration['all_rows']+rows:
                for loc in row['sources']:
                    body = units[loc['unit_id']]['full_text'][loc['char_start']:loc['char_end']]
                    materials.append(dict(kind='source_row', text=body, object_ids=[row['row_id']], check_ids=[],
                        source=dict(source_ref='physical-'+loc['unit_id'],unit_id=loc['unit_id'], page_no=None,
                            start=loc['char_start'],end=loc['char_end'],citation_eligible=True)))
            preparation = dict(materials=inputs.deduplicate_materials(materials), required_sources=needed,
                scope={},host_pairs={},coverage=dict(preparation_complete=True,gaps=[]))
            request = inputs.request(f, s, preparation, [[r['row_id'],'c1'] for r in rows])
            mapping = request['manifest']['host_map']
            for row in rows:
                for entry in mapping.values():
                    role = host_role(entry, row['row_id'])
                    self.assertEqual(role=='object_original', row['row_id'] in entry['object_ids'])
                    if enumeration['all_rows'][0]['row_id'] in entry['object_ids'] and len(rows)>1:
                        self.assertEqual(role, 'background')


if __name__ == '__main__':
    unittest.main()
