"""Synthetic-only preparation, capacity, dependency and output-contract gates."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest

from tests.support.packet_v2 import frozen, snapshot, row, preparation, version, LOC
from tests.unit import test_packet_v2 as evidence_fixture
from app.services import packet_narrative_preparation as n, packet_v2_input as inputs, packet_layered_evidence as layered
from app.services.packet_v2_contract import extract_profile, extraction_snapshot
from app.services.check_items_contract import digest, validate_saved
from app.services.packet_v2_codec import parse, submission
from types import SimpleNamespace
from unittest.mock import patch


def source(text, *, uid='u1', start=0, columns=None, checks=None, date='2026-01-01', version='v1'):
    return dict(kind='narrative',text=text,source=dict(unit_id=uid,version_id=version,parse_run_id='p1',
        encounter_id='e1',record_document_id='d1',representation='full_text',source_date=date,
        source_ref='current-'+uid+str(start),start=start,end=start+len(text)),column_ids=columns or ['a'],check_ids=checks or ['c1'],object_ids=[])


def column(cid='a', checks=None):
    return dict(id=cid,purpose='合成检查材料',preserve=['限定、否定、时间、更正'],check_ids=checks or ['c1'],
        selector=dict(field_key=cid,scope='context',record_source=dict(mode='entire_input')),reading_scope='entire_input',required=True,source_locator=LOC)


def response(seg, facts=None, **extra):
    return dict(content=json.dumps(dict(schema_version=n.SCHEMA,segment_id=seg['segment_id'],facts=[] if facts is None else facts),ensure_ascii=False),finish_reason='stop',**extra)


def proposal(quote, *, ref='U0001', columns=None, state='present', relation=None):
    return dict(unit_ref=ref,column_ids=columns or ['a'],quote=quote,assertion_state=state,event_time_text=None,relation=relation)


class NarrativeTests(unittest.TestCase):
    def test_recovery_is_unique_contiguous_and_only_whitespace_escape_normalization(self):
        unit=dict(text='甲 \\n乙\t丙。甲乙丁。',start=20,end=20+len('甲 \\n乙\t丙。甲乙丁。'))
        recovered,error=n.recover('甲乙丙',unit)
        self.assertIsNone(error);self.assertEqual(recovered['text'],'甲 \\n乙\t丙')
        self.assertEqual(recovered['text'],unit['text'][recovered['start']-20:recovered['end']-20])
        for quote,code in [('甲','ambiguous'),('甲乙己','not_found'),('甲乙…丙','not_found'),('','empty')]:
            self.assertEqual(n.recover(quote,unit)[1],code)
        self.assertEqual(n.recover('甲乙丙',unit,start=27)[1],'not_found')

    def test_physical_dedup_preserves_bindings_states_dates_and_overlap(self):
        f=frozen(modern=True)
        plan=n.plan(f,[source('未发现甲。'),source('未发现甲。',columns=['b'],checks=['c2'])],[column(),column('b',['c2'])])
        self.assertEqual(len(plan['source_units']),1)
        seg=plan['segments'][0]
        facts=[proposal('未发现甲。',state='explicit_absent'),proposal('未发现甲。',columns=['b']),proposal('发现甲。',columns=['b'])]
        result=n.process(seg,response(seg,facts))
        self.assertEqual(result['counts'],dict(proposed=3,accepted_before_dedup=3,rejected=0,duplicates=1,physical_spans=2))
        self.assertEqual(result['facts'][0]['column_ids'],['a','b'])
        self.assertEqual({a['assertion_state'] for a in result['facts'][0]['annotations']},{'present','explicit_absent'})
        other=deepcopy(result['facts'][0]);other['source_identity']['unit_id']='another'
        other['annotations'][0]['recorded_time']='2026-01-02'
        different_version=deepcopy(other);different_version['source_identity']['version_id']='v2'
        separate=n.deduplicate([*result['facts'],other,different_version])
        self.assertEqual(len(separate),4)
        self.assertEqual(separate[-1]['annotations'][0]['recorded_time'],'2026-01-02')
        parts=[source('合成甲。'),source('成甲。乙。',start=1)]
        self.assertEqual(n.coalesce(parts)[0]['text'],'合成甲。乙。')
        with self.assertRaisesRegex(ValueError,'overlap_changed'):n.coalesce([source('甲乙'),source('丙',start=1)])

    def test_final_serialized_materials_and_final_message_capacity_both_bind(self):
        f=frozen(modern=True);f['runtime_config']['narrative_preparation']['material_serialized_char_cap']=180
        f['extract_profile']=extract_profile(f)
        text='甲乙丙。'*60
        plan=n.plan(f,[source(text)],[column()])
        self.assertGreater(len(plan['segments']),1);self.assertEqual(plan['blocked_ranges'],[])
        spans=[u for s in plan['segments'] for u in s['units']]
        self.assertEqual(''.join(u['text'] for u in spans),text)
        for seg in plan['segments']:
            req=seg['request'];self.assertLessEqual(req['material_serialized_chars'],180)
            self.assertEqual(req['material_serialized_chars'],len(n.compact(json.loads(req['messages'][1]['content'])['materials'])))
            self.assertLessEqual(req['capacity_receipt']['input_upper_tokens'],f['extract_profile']['capacity_contract']['input_budget'])
        huge=n.plan(f,[source('甲'*500)],[column()])
        self.assertFalse(huge['segments']);self.assertEqual(huge['blocked_ranges'][0]['end'],500)
        final=n.finalize(huge,[]);self.assertIsNone(final['columns'][0]['observation_state'])

    def test_parse_failures_and_rejected_only_column_never_mean_unmentioned(self):
        plan=n.plan(frozen(modern=True),[source('合成甲。')],[column()]);seg=plan['segments'][0]
        variants=[(dict(content='[]',finish_reason='stop'),'narrative_response_shape_invalid'),
            (dict(content='{',finish_reason='stop'),'narrative_invalid_json'),
            (dict(content=n.compact(dict(schema_version=n.SCHEMA,segment_id=seg['segment_id'])),finish_reason='stop'),'narrative_response_shape_invalid'),
            (dict(content=n.compact(dict(schema_version=n.SCHEMA,segment_id=seg['segment_id'],facts={})),finish_reason='stop'),'narrative_response_shape_invalid'),
            (dict(content='{"facts":[],"facts":[]}',finish_reason='stop'),'narrative_invalid_json'),
            (dict(response(seg),finish_reason='length'),'narrative_output_truncated')]
        for raw,code in variants:
            processed=n.process(seg,raw)
            self.assertEqual(processed['code'],code)
            self.assertEqual(processed['validation_gap_columns'],['a'])
            final=n.finalize(plan,[processed])
            self.assertFalse(final['complete']);self.assertIsNone(final['columns'][0]['observation_state'])
        empty=n.finalize(plan,[n.process(seg,response(seg))])
        self.assertTrue(empty['complete']);self.assertEqual(empty['columns'][0]['observation_state'],'unmentioned')
        for value in ([proposal('不存在')],[dict(quote='甲')]):
            final=n.finalize(plan,[n.process(seg,response(seg,value))])
            self.assertTrue(final['complete']);self.assertEqual(final['columns'][0]['observation_state'],'undetermined')
            self.assertTrue(final['columns'][0]['quality_warnings'])

    def projected(self,plan,result):
        s=snapshot([row(1),row(2)]);p=preparation([row(1),row(2)])
        p['pair_input_gaps']=[]
        final=n.finalize(plan,[result])
        p['coverage']['columns']=[]
        bound=n.inject(p,final,s,lambda f:dict(source_ref='synthetic',start=f['start'],end=f['end']))
        pages=inputs.pages(frozen(modern=True),s,bound,input_cap=180000)
        blocked={(b['object_id'],b['check_id']) for b in pages['blocked_pairs']}
        executed={tuple(p) for page in pages['pages'] for p in page['target_pairs']}
        self.assertEqual(len(blocked)+len(executed),6)
        return final,pages,blocked,executed

    def test_unattributable_rejection_warns_all_applicable_columns_and_keeps_pairs(self):
        for broken in (dict(proposal('乙。'),column_ids=['typo_b']),
                {k:v for k,v in proposal('乙。').items() if k!='column_ids'},
                dict(proposal('乙。'),column_ids=['a','typo_b'])):
            with self.subTest(broken=broken):
                plan=n.plan(frozen(modern=True),[source('甲。乙。',columns=['a','b'],checks=['c1','c2'])],[column(),column('b',['c2'])])
                seg=plan['segments'][0];result=n.process(seg,response(seg,[proposal('甲。'),broken]))
                self.assertEqual(result['counts']['accepted_before_dedup'],1)
                self.assertEqual(result['validation_gap_columns'],[])
                final,pages,blocked,executed=self.projected(plan,result)
                self.assertTrue(final['complete'])
                self.assertTrue(all(c['quality_warnings'] and not c['gap'] for c in final['columns']))
                self.assertEqual(final['columns'][1]['observation_state'],'undetermined')
                self.assertEqual(blocked,set());self.assertEqual(len(executed),6)

    def test_three_node_relation_failure_closes_material_and_gap_dependencies(self):
        cols=[column(),column('b',['c2']),column('c',['c3'])]
        plan=n.plan(frozen(modern=True),[source('甲。乙。丙。',columns=['a','b','c'],checks=['c1','c2','c3'])],cols)
        seg=plan['segments'][0]
        values=[proposal('甲。',relation=dict(kind='conflicts',target_indexes=[1])),
            proposal('乙。',columns=['b'],relation=dict(kind='corrects',target_indexes=[2])),proposal('不存在。',columns=['c'])]
        result=n.process(seg,response(seg,values))
        self.assertEqual(result['validation_gap_columns'],[])
        self.assertTrue(all(f['check_ids']==['c1','c2','c3'] for f in result['facts']))
        final,pages,blocked,executed=self.projected(plan,result)
        self.assertEqual(blocked,set());self.assertEqual(len(executed),6)
        self.assertTrue(all(c['quality_warnings'] for c in final['columns']))
        values[2]['quote']='丙。'
        result=n.process(seg,response(seg,values))
        final,pages,blocked,executed=self.projected(plan,result)
        self.assertEqual(blocked,set());self.assertEqual(len(executed),6)
        for page in pages['pages']:
            materials=json.loads(page['request']['messages'][1]['content'])['materials']
            for material in materials:
                for annotation in material.get('annotations',[]):
                    if annotation['relation']:
                        self.assertTrue(annotation['relation']['target_refs'])

    def test_physical_dedup_cannot_leak_a_broken_relation_into_an_independent_check(self):
        cols=[column(),column('b',['c2']),column('c',['c3'])]
        plan=n.plan(frozen(modern=True),[source('共享原句。乙。',columns=['a','b','c'],checks=['c1','c2','c3'])],cols)
        seg=plan['segments'][0]
        values=[proposal('共享原句。',relation=dict(kind='corrects',target_indexes=[1])),
            proposal('不存在。',columns=['b']),proposal('共享原句。',columns=['c'])]
        result=n.process(seg,response(seg,values))
        final,pages,blocked,executed=self.projected(plan,result)
        self.assertEqual(blocked,set());self.assertEqual(len(executed),6)
        self.assertEqual(len(final['facts']),1)
        prepared=dict(preparation([row(1),row(2)]),pair_input_gaps=[])
        prepared['coverage']['columns']=[]
        bound=n.inject(prepared,final,snapshot([row(1),row(2)]),
            lambda f:dict(source_ref='synthetic',start=f['start'],end=f['end']))
        request=inputs.request(frozen(modern=True),snapshot([row(1),row(2)]),bound,[['o1','c3']])
        materials=json.loads(request['messages'][1]['content'])['materials']
        annotations=[a for m in materials for a in m.get('annotations',[])]
        self.assertTrue(annotations)
        self.assertTrue(all(a['relation'] is None and not a.get('relation_gap') for a in annotations))
        self.assertFalse(final['columns'][2]['quality_warnings'])

    def test_isolated_rejection_and_broken_relation_preserve_valid_facts_with_notices(self):
        plan=n.plan(frozen(modern=True),[source('合成甲。否定乙。')],[column()]);seg=plan['segments'][0]
        values=[proposal('合成甲。'),proposal('不在原文')]
        valid=n.process(seg,response(seg,values))
        self.assertEqual(valid['validation_gap_columns'],[]);self.assertEqual(valid['counts']['rejected'],1)
        values[0]['relation']=dict(kind='corrects',target_indexes=[1])
        broken=n.process(seg,response(seg,values))
        self.assertEqual(broken['validation_gap_columns'],[])
        self.assertTrue(broken['facts'][0]['annotations'][0]['relation_gap'])
        malformed=proposal('否定乙。',relation=dict(kind='corrects',target_indexes=[0]))
        malformed['column_ids']=None
        broken=n.process(seg,response(seg,[proposal('合成甲。'),malformed]))
        self.assertEqual(broken['validation_gap_columns'],[])
        self.assertEqual(broken['counts']['rejected'],1)
        values[0]['relation']=None;values[0]['event_time_text']='2025-12-30'
        timed=n.process(seg,response(seg,values))['facts'][0]['annotations'][0]
        self.assertEqual(timed['recorded_time'],'2026-01-01');self.assertFalse(timed['event_time_verified'])

    def test_stage_thinking_is_independent_and_frozen_in_content_identity(self):
        f=frozen(modern=True);judge=deepcopy(f['capacity_contract'])
        plan=n.plan(f,[source('合成甲。')],[column()])
        f['runtime_config']['narrative_preparation']['thinking']='disabled';f['extract_profile']=extract_profile(f)
        off=n.plan(f,[source('合成甲。')],[column()])
        self.assertEqual(f['capacity_contract'],judge)
        self.assertEqual(extraction_snapshot(f)['capacity_contract']['generation_params']['thinking'],'disabled')
        self.assertNotEqual(off['plan_hash'],plan['plan_hash'])
        self.assertNotEqual(n.preparation_key(f,off,isolation_domain='d',record_ref='r'),n.preparation_key(f,plan,isolation_domain='d',record_ref='r'))
        budget_only=deepcopy(f);budget_only['runtime_config'].update(total_token_limit=3000000,concurrency=4)
        budget_only['extract_profile']=extract_profile(budget_only)
        unchanged=n.plan(budget_only,[source('合成甲。')],[column()])
        self.assertEqual(unchanged['plan_hash'],off['plan_hash'])

    def test_empty_incomplete_directory_and_atomic_table_cannot_claim_absence(self):
        f=frozen(modern=True)
        empty=n.plan(f,[],[column()],reading_coverage=[dict(column_id='a',gap='packet_context_directory_incomplete')])
        result=n.finalize(empty,[])
        self.assertFalse(result['complete']);self.assertIsNone(result['columns'][0]['observation_state'])
        f['runtime_config']['narrative_preparation']['material_serialized_char_cap']=160;f['extract_profile']=extract_profile(f)
        table=source('表头\n合成字段：甲。\n'*80);table['source']['table_rows']=[dict(row_no=1)]
        blocked=n.plan(f,[table],[column()])
        self.assertEqual(blocked['segments'],[]);self.assertEqual(blocked['range_coverage']['capacity_blocked_chars'],len(table['text']))

    def test_explicit_relation_projects_both_sides_across_check_bindings(self):
        f=frozen(modern=True)
        plan=n.plan(f,[source('早先未见甲。后来更正为甲。',columns=['a','b'],checks=['c1','c2'])],[column(),column('b',['c2'])])
        seg=plan['segments'][0]
        values=[proposal('早先未见甲。',state='explicit_absent'),proposal('后来更正为甲。',columns=['b'],relation=dict(kind='corrects',target_indexes=[0]))]
        result=n.process(seg,response(seg,values))
        self.assertTrue(all(fact['check_ids']==['c1','c2'] for fact in result['facts']))
        final=n.finalize(plan,[result])
        self.assertEqual(final['counts']['proposed'],final['counts']['accepted_before_dedup']+final['counts']['rejected'])
        self.assertEqual(final['counts']['accepted_before_dedup'],final['counts']['physical_spans']+final['counts']['duplicates'])
        self.assertEqual(final['range_coverage']['acquired_chars'],final['range_coverage']['completed_chars'])
        for col in final['columns']:
            counts=col['counts'];self.assertEqual(counts['proposed'],counts['accepted_before_dedup']+counts.get('rejected',0))
        p=preparation([row(1)])
        p['materials'].extend(dict(kind='narrative',text=fact['text'],source=dict(source_ref='synthetic',start=fact['start'],end=fact['end']),
            object_ids=[],check_ids=fact['check_ids'],annotations=fact['annotations']) for fact in final['facts'])
        req=inputs.request(f,snapshot([row(1)]),p,[['o1','c1']])
        public=json.loads(req['messages'][1]['content'])['materials']
        related=[a['relation']['target_refs'] for m in public for a in m.get('annotations',[]) if a['relation']]
        self.assertEqual(len(related),1);self.assertEqual(len(related[0]),1)

    def test_neutral_content_roundtrip_changes_binding_without_mutating_old_version(self):
        from app.services.packet_fact_preparation import FactPreparation
        from tests.support.packet_v2 import version
        for text in ('设备维护记录的异常与更正','合同履行记录的时间与限制'):
            value=version();old=deepcopy(value)
            value['skill_config']['material_plan']['fact_preparation']['columns']=[dict(column(),purpose=text)]
            declared=FactPreparation.model_validate(value['skill_config']['material_plan']['fact_preparation']).model_dump()
            self.assertEqual(FactPreparation.model_validate(json.loads(json.dumps(declared))).model_dump(),declared)
            first=n.plan(frozen(value,modern=True),[source('合成原文。')],declared['columns'])
            other=deepcopy(declared['columns']);other[0]['check_ids']=['c2']
            second=n.plan(frozen(value,modern=True),[source('合成原文。')],other)
            self.assertNotEqual(first['segments'][0]['request']['messages'],second['segments'][0]['request']['messages'])
            self.assertEqual(old['skill_config']['material_plan']['fact_preparation']['columns'],[])

    def test_explicit_document_scope_has_no_keyword_filter_and_changes_preparation_identity(self):
        from app.services.per_check_packet_record_context import RecordContext
        from app.services.per_check_packet_contract import RecordSource
        v=version();col=column()
        col.update(reading_scope='document_types',selector=dict(field_key='declared_documents',scope='context',
            record_source=dict(mode='all_hits',document_types=['type_a'])))
        v['skill_config']['material_plan']['fact_preparation']['columns']=[col]
        f=frozen(v,modern=True)
        self.assertEqual(f['fact_preparation']['columns'][0]['selector'],col['selector'])
        with self.assertRaises(ValueError):RecordSource.model_validate(col['selector']['record_source'])
        documents=[dict(document_id='doc-a',document_type='type_a',unit_ids=['u1']),
            dict(document_id='doc-b',document_type='type_b',unit_ids=['u2'])]
        context=RecordContext(SimpleNamespace(context=dict(directory=dict(document_structure=dict(status='complete')))))
        material=source('无关键词也须完整保留。')
        with patch('app.services.tool_runtime.bound_record_reader.BoundRecordReader.sections',return_value=documents),\
                patch.object(context,'document',return_value=([dict(text=material['text'],source=material['source'])],None)) as read:
            result=context.prepare(col['selector'],lambda:None,full_scope=True)
        self.assertIsNone(result['gap']);self.assertTrue(result['coverage']['complete'])
        self.assertEqual(read.call_count,1);self.assertEqual(read.call_args.args[0]['document_id'],'doc-a')
        self.assertEqual(result['originals'][0]['text'],material['text'])
        first=n.plan(f,[material],[col])
        changed=deepcopy(col);changed['selector']['record_source']['document_types']=['type_b']
        second=n.plan(f,[material],[changed])
        self.assertNotEqual(first['plan_hash'],second['plan_hash'])
        self.assertNotEqual(n.preparation_key(f,first,isolation_domain='synthetic',record_ref='synthetic'),
            n.preparation_key(f,second,isolation_domain='synthetic',record_ref='synthetic'))

    def test_cached_span_rebind_checks_acl_live_bytes_and_new_source_identity(self):
        from app.services import packet_narrative_runtime as runtime
        from fastapi import HTTPException
        original=source('合成原文。');unit=n.coalesce([original])[0]
        fact=dict(source_identity=unit['source_identity'],text=unit['text'],start=0,end=len(unit['text']))
        host=SimpleNamespace(context={},conn=None)
        with patch('app.services.patient_record_run_context.revalidate',side_effect=HTTPException(403,'revoked')) as auth:
            with self.assertRaises(HTTPException):runtime.bind_source(host,fact,[original])
            auth.assert_called_once()
        fresh=deepcopy(original);fresh['source']['source_ref']='THIS-RUN'
        with patch('app.services.patient_record_run_context.revalidate'):
            self.assertEqual(runtime.bind_source(host,fact,[fresh])['source_ref'],'THIS-RUN')
            changed=deepcopy(fact);changed['text']='合成改文。'
            with self.assertRaisesRegex(ValueError,'changed_or_revoked'):runtime.bind_source(host,changed,[fresh])
            fresh['source']['version_id']='new-version'
            with self.assertRaisesRegex(ValueError,'changed_or_revoked'):runtime.bind_source(host,fact,[fresh])
        with patch('app.services.patient_record_run_context.revalidate') as auth:
            binder=runtime.source_binder(host,[original])
            for _ in range(20):binder(fact)
            auth.assert_called_once()

    def test_local_dependencies_and_capacity_keep_denominator(self):
        rows=[row(1),row(2)];s=snapshot(rows);f=frozen();p=preparation(rows)
        p['pair_input_gaps']=[dict(object_id='o1',check_id='c1',gaps=[dict(code='failed')])]
        plan=inputs.pages(f,s,p,input_cap=180000)
        self.assertEqual(len(plan['blocked_pairs']),1);self.assertEqual(sum(len(x['target_pairs']) for x in plan['pages']),5)
        p['materials'].append(dict(kind='calculation',text='合成'*10000,object_ids=['o1'],check_ids=['c2']))
        plan=inputs.pages(f,s,p,input_cap=15000)
        self.assertEqual({b['object_id'] for b in plan['blocked_pairs']},{'o1'})
        self.assertEqual({o for page in plan['pages'] for o,c in page['target_pairs']},{'o2'})
        report,_=layered.report(s,{}, {},{(b['object_id'],b['check_id']):b['code'] for b in plan['blocked_pairs']})
        c=report['completion'];self.assertEqual(c['expected_pairs'],c['model_pairs']+c['host_pairs']+c['uncompleted_pairs'])
        validate_saved(report)


class HostSegmentTests(unittest.TestCase):
    def plan(self, **kwargs):
        return n.plan(frozen(modern=True,projected=True,host_segment=True),
            [source('合成甲。合成乙。')],[column()],**kwargs)

    def test_new_freeze_binds_contract_without_backfilling_historical_identity(self):
        from app.services.packet_v2_contract import bound_content
        from app.services.per_check_packet_contract import validate_packet_snapshot
        new=frozen(modern=True,projected=True,host_segment=True)
        old=frozen(modern=True,projected=True)
        self.assertEqual(bound_content(new)['narrative_request_contract'],n.REQUEST_CONTRACT)
        self.assertNotIn('narrative_request_contract',bound_content(old))
        self.assertNotEqual(digest(bound_content(new)),digest(bound_content(old)))
        self.assertNotEqual(new['snapshot_hash'],old['snapshot_hash'])
        for f in (old,new):validate_packet_snapshot(f,run_id=f['run_id'],version_id=f['skill_version_id'])
        request=self.plan()['segments'][0]['request']
        self.assertEqual(request['narrative_request_contract'],n.REQUEST_CONTRACT)
        self.assertNotIn('segment_id',json.loads(request['messages'][1]['content']))
        self.assertNotIn(request['segment_id'],n.compact(request['messages']))
        self.assertNotIn('"segment_id":',request['messages'][0]['content'])

    def test_missing_wrong_or_matching_returned_identity_uses_request_binding(self):
        plan=self.plan();seg=plan['segments'][0]
        for identity in ('missing',seg['segment_id'],seg['segment_id'][:-1],None,{'foreign':'identity'}):
            with self.subTest(identity=identity):
                body=dict(schema_version=n.SCHEMA,facts=[proposal('合成甲。')])
                if identity!='missing':body['segment_id']=identity
                result=n.process(seg,dict(content=n.compact(body),finish_reason='stop'))
                self.assertEqual(result['status'],'completed')
                self.assertEqual(result['counts']['accepted_before_dedup'],1)
                self.assertEqual(result['segment_id'],seg['request']['segment_id'])
                self.assertEqual(result['facts'][0]['annotations'][0]['segment_id'],seg['request']['segment_id'])
                mismatch=identity not in ('missing',seg['segment_id'])
                self.assertEqual(bool(result.get('identity_warnings')),mismatch)
                final=n.finalize(plan,[result]);self.assertTrue(final['complete'])
                self.assertEqual(bool(final['segments'][0].get('identity_warnings')),mismatch)

    def test_bad_shape_still_rejected(self):
        seg=self.plan()['segments'][0]
        for body in ([],dict(schema_version=n.SCHEMA),dict(schema_version=n.SCHEMA,facts={}),
                dict(schema_version='other',facts=[]),dict(schema_version=n.SCHEMA,facts=[],source_id='foreign')):
            self.assertEqual(n.process(seg,dict(content=n.compact(body),finish_reason='stop'))['code'],
                'narrative_response_shape_invalid')

    def test_unknown_contract_and_host_identity_drift_fail_closed(self):
        f=frozen(modern=True,host_segment=True)
        f['narrative_request_contract']='host-segment/unknown'
        with self.assertRaisesRegex(ValueError,'narrative_request_contract_invalid'):
            n.plan(f,[source('合成甲。')],[column()])
        seg=self.plan()['segments'][0]
        changed=deepcopy(seg);changed['request']['narrative_request_contract']='host-segment/unknown'
        with self.assertRaisesRegex(ValueError,'narrative_request_contract_invalid'):
            n.process(changed,response(seg))
        changed=deepcopy(seg);changed['segment_id']='other-host-segment'
        with self.assertRaisesRegex(ValueError,'narrative_request_segment_identity_invalid'):
            n.process(changed,response(seg))

    def test_quotes_remain_unique_contiguous_in_the_delivered_unit_and_segment(self):
        f=frozen(modern=True,host_segment=True)
        f['runtime_config']['narrative_preparation']['material_serialized_char_cap']=140
        f['extract_profile']=extract_profile(f)
        plan=n.plan(f,[source('甲'*60+'。'+'乙'*60+'。')],[column()])
        self.assertEqual(len(plan['segments']),2)
        seg=plan['segments'][0]
        bad=[proposal('乙'*60+'。'),proposal('甲。乙'),proposal('甲'),proposal('甲',ref='U0002')]
        result=n.process(seg,response(seg,[proposal('甲'*60+'。'),*bad]))
        self.assertEqual(result['counts']['accepted_before_dedup'],1)
        self.assertEqual([r['code'] for r in result['rejected']],['not_found','not_found','ambiguous','unit_unknown_or_unsent'])
        self.assertTrue(all(fact['end']<=seg['units'][0]['end'] for fact in result['facts']))

    def test_legacy_request_plan_result_and_cache_key_remain_byte_identical(self):
        f=frozen(modern=True,projected=True)
        p=n.plan(f,[source('合成甲。合成乙。')],[column()]);s=p['segments'][0]
        values=dict(system=n.SYSTEM,request=s['request'],messages=s['request']['messages'],plan=p,
            processed=n.process(s,response(s,[proposal('合成甲。')])),
            key=n.preparation_key(f,p,isolation_domain='synthetic',record_ref='synthetic'))
        expected=dict(system='15307a60c98d269049fcae9a6e16f403b7b25ad025a129c79113a4804e95739a',
            request='38cb1927f14b2334c17bf32a030bccc2426aa8258f192b1ebe60b866085471a0',
            messages='f867c4bf6bf47d6f994ed946be0325f06f3a4295d42f10393b84fa2a1a0ec039',
            plan='affe46bda65c9534c71cff8d9f9e953353e2b80f15b6a23d1ec9fdc49784ed25',
            processed='269dc4091d0b393f25a47375a38b09d12c60462fecd2e2e28c9bb569f3b8baae',
            key='baab4a76cd789b53250382a183ca491eeb8aea852abb8a64742bd9782671af7c')
        self.assertEqual({k:digest(v) for k,v in values.items()},expected)
        for identity in ('missing',s['segment_id'][:-1]):
            body=json.loads(response(s)['content'])
            if identity=='missing':body.pop('segment_id')
            else:body['segment_id']=identity
            self.assertEqual(n.process(s,dict(content=n.compact(body),finish_reason='stop'))['code'],
                'narrative_response_shape_invalid')
        new=self.plan()
        self.assertNotEqual(new['plan_hash'],p['plan_hash'])
        self.assertNotEqual(n.preparation_key(f,new,isolation_domain='synthetic',record_ref='synthetic'),values['key'])


class OutputContractTests(unittest.TestCase):
    setUp=evidence_fixture.EvidenceTests.setUp
    submit=evidence_fixture.EvidenceTests.submit

    def modern(self, *, single=False):
        f=frozen(modern=True)
        if single:
            f['answer_contract']['allowed_combinations']['c1']={'applicable':['issue','no_concern','manual_required']}
        self.s['packet_v2']['output_contract']='packet-answer/v2'
        self.s['packet_v2']['answer_contract']=deepcopy(f['answer_contract'])
        self.s['snapshot_hash']=digest({k:v for k,v in self.s.items() if k!='snapshot_hash'})
        self.acc.item_snapshot=deepcopy(self.s)
        self.req=inputs.request(f,self.s,self.p,[['o1','c1']])
        self.acc.item_input.packet_request=self.req
        self.acc.item_input.packet_requests={self.req['request_id']:self.req}
        layered.mark_sent(self.acc,self.req,self.req['messages'])
        return f

    def raw(self, **changes):
        value=dict(object_id='o1',check_id='c1',label='issue',scenario='合成场景',reason='合成说明',recommendation='',basis=[])
        value.update(changes);return value

    def test_host_single_scope_removes_closed_field_and_prose_is_never_inferred(self):
        self.modern(single=True)
        body=json.loads(self.req['messages'][1]['content']);check=body['targets'][0]['checks'][0]
        self.assertEqual(check['scope_owner'],'host');self.assertTrue(all('scope_code' not in x for x in check['allowed_options']))
        item=self.submit(self.raw());self.assertEqual(item['adoption_status'],'adopted');self.assertEqual(item['resolved_scope_code'],'applicable')
        self.acc.item_rows={};self.acc.item_findings={}
        item=self.submit(self.raw(scope='合成场景'))
        self.assertEqual(item['adoption_status'],'rejected')
        self.assertEqual(item['raw_answer']['scope'],'合成场景')

    def test_pure_menu_repair_preserves_rejected_first_and_never_overwrites_adopted(self):
        f=self.modern();first=self.raw(scope_code='合成场景')
        self.submit(first)
        parsed=parse(dict(content=n.compact(dict(items=[first]))),[['o1','c1']])
        repairs=layered.repair_targets(self.acc,parsed,self.req)
        self.assertEqual(len(repairs),1);self.assertEqual(repairs[0]['kind'],'format_menu')
        follow=inputs.request(f,self.s,self.p,[['o1','c1']],round_index=1,repairs=repairs)
        self.acc.item_input.packet_request=follow;self.acc.item_input.packet_requests[follow['request_id']]=follow
        layered.mark_sent(self.acc,follow,follow['messages'])
        item=self.submit(self.raw(scope_code='applicable'))
        self.assertEqual(item['adoption_status'],'adopted');self.assertEqual(item['prior_answers'][0]['raw_answer'],first)
        self.assertEqual(layered.append(self.acc,submission(self.raw(scope_code='excluded',label='not_applicable'),start_row=1))['accepted_pairs'],[])

    def test_menu_plus_evidence_fault_and_duplicate_evidence_fault_are_not_repaired(self):
        self.modern()
        bad=self.raw(scope_code='bad',basis=[dict(ref='E9999',role='object_original',quote='')])
        for candidates in ([bad],[bad,bad]):
            parsed=parse(dict(content=n.compact(dict(items=candidates))),[['o1','c1']])
            self.assertEqual(layered.repair_targets(self.acc,parsed,self.req),[])
