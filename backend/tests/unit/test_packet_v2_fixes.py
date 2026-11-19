"""Review regressions: synthetic sources only; no HTTP/model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
import json
import unittest

from tests.support.packet_v2 import version, row, frozen, snapshot, preparation, LOC
from app.services import packet_fact_preparation as facts, packet_v2_input as inputs, packet_layered_evidence as layered
from app.services.per_check_packet_contract import validate_packet_declaration


class ReviewRegressions(unittest.TestCase):
    def test_large_report_coverage_keeps_exceptions_and_original_commitments(self):
        from app.services.check_items_contract import digest
        identities = [f'row-{index}' for index in range(1100)]
        members = [dict(row_id=rid, selected='yes', verified=True) for rid in identities]
        members[0].update(selected='unknown', verified=False)
        missing = [identities[-1]]
        coverage = dict(preparation_complete=False, source_sets={'declared':dict(
            members=members, enumeration_complete=True)}, originals=dict(
            expected_source_rows=identities, read_source_rows=identities[:-1],
            missing_source_rows=missing, complete=False))
        projected = layered.report_preparation_coverage(coverage)
        self.assertEqual(projected['originals']['missing_source_rows'], missing)
        self.assertEqual(projected['originals']['expected_source_rows_summary'],
            dict(count=1100, ordered_sha256=digest(identities)))
        self.assertEqual(projected['source_sets']['declared']['members_summary'],
            dict(count=1100, ordered_sha256=digest(members), unverified_or_unknown=[members[0]]))
        self.assertFalse(projected['preparation_complete'])
        s = snapshot([row(1)])
        saved, _ = layered.report(s, {}, {}, metadata={'preparation_coverage':projected})
        self.assertEqual(layered.validate_saved(saved), saved)

    def test_p1_1_unknown_association_cannot_witness_but_two_confirmed_can(self):
        spec=frozen()['fact_preparation']
        spec['source_sets'][0]['association_fields']=['group','part']
        spec['scope_annotation']['excluded_check_ids_by_shape']['verified_multiple_dates']=['c1']
        def shape(values):
            rows=[]
            for i,(group,part,day) in enumerate(values,1):
                r=row(i,day=day);r['raw_fields'].update(group=group,part=part);rows.append(r)
            sets=facts.prepare_sets(rows,spec,complete=True)
            v=version();v['skill_config']['material_plan']['fact_preparation']=spec
            self.shape_snapshot=snapshot(rows,v)
            return facts.event_shape(sets['peers'],dict(object_id='o1',members=[rows[0]]),spec['scope_annotation'],spec['value_sets'])
        for group,part in [(None,'p'),('A',None),(None,None)]:
            result=shape([('A','p','2026-01-01'),(group,part,'2026-01-02')])
            self.assertEqual(result['shape'],'undetermined');self.assertEqual(result['witness_rows'],[])
            with self.assertRaises(ValueError):layered.host_item(self.shape_snapshot,('o1','c1'),result)
        result=shape([('A','p','2026-01-01'),('A','p','2026-01-02'),(None,'p','2026-01-03')])
        self.assertEqual(result['shape'],'verified_multiple_dates');self.assertEqual(result['witness_rows'],['o1','o2'])
        self.assertTrue(result['unresolved_peer'])
        adopted,_=layered.host_item(self.shape_snapshot,('o1','c1'),result)
        self.assertEqual(adopted['origin'],'host_scope')
        self.assertEqual(shape([(None,'p','2026-01-01'),('A','p','2026-01-02')])['shape'],'undetermined')

    def test_p1_2_swapping_bindings_changes_wire_and_targets_keep_meaning(self):
        rows=[row(1)];v=version();f=frozen(v);s=snapshot(rows,v);p=preparation(rows)
        p['materials'][-1]['check_ids']=['c1']
        f['checks'][0].update(instruction='第一项要求',aspects=['第一方面'])
        a=inputs.request(f,s,p,[['o1','c1'],['o1','c2']])
        p['materials'][-1]['check_ids']=['c2']
        b=inputs.request(f,s,p,[['o1','c1'],['o1','c2']])
        self.assertNotEqual(a['messages'],b['messages'])
        body=json.loads(a['messages'][1]['content']);check=body['targets'][0]['checks'][0]
        self.assertEqual(check['label'],'检查1');self.assertEqual(check['instruction'],'第一项要求')
        self.assertEqual(check['aspects'],['第一方面'])
        self.assertEqual(body['materials'][0]['check_ids'],['c1'])

    def test_p1_3_all_v2_context_entry_points_require_all_hits(self):
        selector=dict(field_key='background',scope='context',record_source=dict(document_types=['synthetic'],keywords=['anchor']))
        for field in ('fields',):
            v=version();check=v['output_schema']['result_contract']['checks'][0]
            if field=='fields':check['input_scope'][field]=[selector]
            else:check[field]=[selector]
            with self.assertRaisesRegex(ValueError,'all_hits'):validate_packet_declaration(v)
        selector['record_source']['mode']='all_hits'
        v=version();v['output_schema']['result_contract']['checks'][0]['input_scope']['fields']=[selector]
        self.assertIsNotNone(validate_packet_declaration(v))

    def test_p1_3_material_read_failure_is_bound_to_affected_checks(self):
        selector=dict(field_key='background',scope='context',record_source=dict(mode='all_hits',document_types=['synthetic'],keywords=['anchor']))
        v=version();v['output_schema']['result_contract']['checks'][0]['input_scope']['fields']=[selector]
        f=frozen();f['checks']=deepcopy(v['output_schema']['result_contract']['checks']);s=snapshot([row(1)])
        record=SimpleNamespace(conn=None,source_enumeration=dict(all_rows=[row(1)],complete=True))
        host=SimpleNamespace(item_input=record)
        with patch.object(inputs,'read_source_rows',return_value=(preparation([row(1)])['materials'][:1],[])),patch('app.services.per_check_packet_record_context.RecordContext.prepare',return_value=dict(originals=[],gap='packet_context_document_ambiguous',coverage={})),patch('app.services.per_check_packet_retrieval.prepare_v2_references',return_value=([],[])):
            p=inputs.prepare(host,f,s,lambda:None)
        self.assertEqual([(g['object_id'],g['check_id']) for g in p['pair_input_gaps']],[('o1','c1')])

    def test_p2_1_comparison_cannot_feed_lookup_or_numeric_operations(self):
        spec=frozen()['fact_preparation']
        spec['parameters'].update(threshold=dict(value=1,confirmed=True,source_locator=LOC),table=dict(value={'True':'answer_a','False':'answer_b'},confirmed=True,source_locator=LOC))
        compare=dict(id='condition',operation='compare',comparison='gt',source_set_ref='peers',check_ids=['c1'],time_role='source_value',source_locator=LOC,operands=[dict(kind='verified_field',field='amount'),dict(kind='confirmed_parameter',parameter_ref='threshold')])
        for operation in ('table_lookup','multiply','compare'):
            second=dict(id='chain',operation=operation,source_set_ref='peers',check_ids=['c1'],time_role='source_value',source_locator=LOC,operands=[dict(kind='host_summary',calculation_ref='condition'),dict(kind='confirmed_parameter',parameter_ref='table' if operation=='table_lookup' else 'threshold')])
            if operation=='compare':second['comparison']='eq'
            spec['calculations']=[compare,second]
            with self.assertRaisesRegex(ValueError,'type|composition'):facts.FactPreparation.model_validate(spec)

    def test_p2_1_factual_numeric_chain_still_works_and_bool_is_not_number(self):
        self.assertRaises(ValueError,facts.fixed_operation,'multiply',[True,2])
        spec=frozen()['fact_preparation'];spec['parameters']['factor']=dict(value=2,confirmed=True,source_locator=LOC)
        a=dict(id='a',operation='multiply',source_set_ref='peers',check_ids=['c1'],time_role='source_value',source_locator=LOC,operands=[dict(kind='verified_field',field='amount'),dict(kind='confirmed_parameter',parameter_ref='factor')])
        b=deepcopy(a);b['id']='b';b['operands'][0]=dict(kind='host_summary',calculation_ref='a')
        spec['calculations']=[a,b];spec=facts.FactPreparation.model_validate(spec).model_dump()
        rows=[row(2)];receipts=facts.calculate(spec,facts.prepare_sets(rows,spec,complete=True),dict(object_id='o2',members=rows),version_ref={})
        self.assertEqual(receipts['b']['result'],8);self.assertEqual(facts.replay_calculation(receipts['b']),8)

    def test_p1_3_genuine_absence_is_not_technical_failure_and_column_bindings_do_not_leak(self):
        selector=dict(field_key='same_name',scope='context',record_source=dict(mode='all_hits',document_types=['synthetic'],keywords=['anchor']))
        f=frozen();f['checks'][0]['input_scope']['fields']=[selector]
        f['checks'][1]['input_scope']['fields']=[dict(deepcopy(selector),record_source=dict(mode='all_hits',document_types=['synthetic'],keywords=['other']))]
        s=snapshot([row(1)]);host=SimpleNamespace(item_input=SimpleNamespace(conn=None,source_enumeration=dict(all_rows=[row(1)],complete=True)))
        results=[dict(originals=[],gap='packet_context_original_incomplete',coverage={}),dict(originals=[],gap='packet_context_field_missing',coverage={})]
        with patch.object(inputs,'read_source_rows',return_value=(preparation([row(1)])['materials'][:1],[])),patch('app.services.per_check_packet_record_context.RecordContext.prepare',side_effect=results),patch('app.services.per_check_packet_retrieval.prepare_v2_references',return_value=([],[])):
            p=inputs.prepare(host,f,s,lambda:None)
        self.assertEqual([(g['object_id'],g['check_id']) for g in p['pair_input_gaps']],[('o1','c1')])
