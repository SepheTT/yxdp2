"""B2a offline contracts and adversarial evidence checks (synthetic only)."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import json
import unittest
from unittest.mock import patch

from tests.support.packet_v2 import version, row, frozen, snapshot, preparation, answer, LOC
from app.services import packet_fact_preparation as facts
from app.services import packet_v2_input as inputs, packet_v2_codec as codec, packet_layered_evidence as layered
from app.services.check_items_contract import build_check_items_report, validate_saved, authorize_saved_sources
from app.services.per_check_packet_contract import validate_packet_declaration
from app.services.per_check_packet_input import staged_registry
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.tool_runtime.document_delivery import DocumentDelivery
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB


class FactsTests(unittest.TestCase):
    def test_packet_material_membership_does_not_rescan_required_rows(self):
        from app.services import packet_v2_required_sources as required

        class TrackedRows(dict):
            traversals = 0

            def __iter__(self):
                self.traversals += 1
                return super().__iter__()

        rows = [row(1), row(2)]
        options = frozen(modern=True)
        prepared = preparation(rows)
        original_scope = required.page_scope(prepared['required_sources'], ['o1'])
        original = inputs.request(options, snapshot(rows), prepared, [('o1', 'c1')])
        tracked = TrackedRows(original_scope['rows'])
        with patch.object(required, 'page_scope', return_value=dict(original_scope, rows=tracked)):
            projected = inputs.request(options, snapshot(rows), prepared, [('o1', 'c1')])
        self.assertEqual(projected, original)
        # One traversal is needed by the final delivery proof. A traversal
        # for each original would multiply work by the entire page scope.
        self.assertLessEqual(tracked.traversals, 1)

    def test_only_explicit_v2_and_frozen_copy(self):
        v = version()
        f = frozen(v)
        v['skill_config']['packet_runtime']['temperature'] = .8
        self.assertEqual(f['runtime_config']['temperature'], .3)
        self.assertIsNotNone(validate_packet_declaration(v))
        v = version(); v['skill_config']['packet_execution']['group_by'] = 'check'
        with self.assertRaises(ValueError): validate_packet_declaration(v)
        v = version(); v['skill_config']['packet_execution'].update(mode='per_check_packet/v1',packet_spec_version=1)
        with self.assertRaises(ValueError): validate_packet_declaration(v)

    def shape(self, rows, complete=True):
        spec = frozen()['fact_preparation']
        sets = facts.prepare_sets(rows, spec, complete=complete)
        obj = dict(object_id=rows[0]['row_id'],members=[rows[0]])
        return facts.event_shape(sets['peers'],obj,spec['scope_annotation'],spec['value_sets'])

    def test_exact_names_unknown_retained_and_alias(self):
        v = frozen()['fact_preparation']
        rows = [row(1,'甲别名'),row(2,'前缀甲'),row(3,None)]
        result = facts.prepare_sets(rows,v,complete=True)['peers']
        self.assertEqual([m['row_id'] for m in result['members']],['o1','o3'])
        self.assertEqual(result['members'][0]['fields']['name'],'甲')
        self.assertEqual(result['excluded'][0]['row_id'],'o2')
        self.assertEqual(self.shape([row(1),row(2,None)])['shape'],'undetermined')
        v['value_sets']['kinds']['known_values']=['x','y','z']
        rows=[row(1),row(2,kind='z'),row(3,kind='unrecognized')]
        result=facts.prepare_sets(rows,v,complete=True)['peers']
        self.assertEqual([m['row_id'] for m in result['members']],['o1','o3'])
        self.assertEqual(result['members'][1]['selected'],'unknown')

    def test_unique_needs_complete_but_positive_witnesses_do_not(self):
        self.assertEqual(self.shape([row(1)])['shape'],'verified_single_member')
        self.assertEqual(self.shape([row(1)],False)['shape'],'undetermined')
        self.assertEqual(self.shape([row(1),row(2,day='2026-01-02'),row(3,None)],False)['shape'],'verified_multiple_dates')
        self.assertEqual(self.shape([row(1),row(2),row(3,None)],False)['shape'],'verified_same_date_repeat_members')
        self.assertEqual(self.shape([row(1),row(2,kind='y')])['shape'],'undetermined')

    def test_conflicting_member_cannot_be_its_own_second_witness(self):
        a=row(1); b=deepcopy(a); b['raw_fields']['date']='2026-01-02'
        self.assertEqual(self.shape([a,b])['shape'],'undetermined')
        self.assertEqual(self.shape([a,a])['distinct_original_rows'],1)

    def test_finite_calculations_parameters_and_replay(self):
        spec=frozen()['fact_preparation'];spec['parameters']['factor']=dict(value=2,confirmed=True,source_locator=LOC)
        spec['calculations']=[dict(id='scaled',operation='multiply',source_set_ref='peers',
            operands=[dict(kind='verified_field',field='amount',unit='u',time_role='source_value'),
                dict(kind='confirmed_parameter',parameter_ref='factor')],check_ids=['c1'],unit='u',time_role='source_value',source_locator=LOC)]
        spec=facts.FactPreparation.model_validate(spec).model_dump()
        r=row(3);sets=facts.prepare_sets([r],spec,complete=True)
        result=facts.calculate(spec,sets,dict(object_id='o3',members=[r]),version_ref={'id':'synthetic'})['scaled']
        self.assertEqual(result['result'],6)
        self.assertEqual(facts.replay_calculation(result),6)
        result['result']=7
        with self.assertRaises(ValueError):facts.replay_calculation(result)
        spec['calculations'][0]['operation']='script'
        with self.assertRaises(ValueError):facts.FactPreparation.model_validate(spec)
        spec['source_sets'][0]['if']={'anything':'no'}
        with self.assertRaises(ValueError):facts.FactPreparation.model_validate(spec)

    def test_page_pair_limit_whole_objects_and_preflight(self):
        rows=[row(i) for i in range(1,9)];s=snapshot(rows);p=preparation(rows)
        plan=inputs.pages(frozen(),s,p,input_cap=180000)
        self.assertEqual(plan['blocked_pairs'],[])
        pages=plan['pages']
        self.assertEqual([len(page['target_pairs']) for page in pages],[9,9,6])
        self.assertEqual(sum(len(page['target_pairs']) for page in pages),24)
        for page in pages:
            body=json.loads(page['request']['messages'][1]['content'])
            self.assertTrue(body['background_do_not_answer'])
            self.assertEqual(len(body['targets'])*3,len(page['target_pairs']))
            self.assertEqual(inputs.validate_manifest(page['request']['manifest']),page['request']['messages'])
        blocked=inputs.pages(frozen(),s,p,input_cap=100)
        self.assertEqual(blocked['pages'],[])
        self.assertEqual(len(blocked['blocked_pairs']),24)
        v=version(12);rows=[row(1)]
        blocked=inputs.pages(frozen(v),snapshot(rows,v),preparation(rows),input_cap=180000)
        self.assertEqual(len(blocked['blocked_pairs']),12)

    def test_invalid_json_and_truncation_never_guess_partial_rows(self):
        for content,finish in [('{"items":[{"object_id":"o1"}', 'stop'),(json.dumps({'items':[answer()]}),'length'),
            ('{"items":[],"items":[]}', 'stop')]:
            result=codec.parse(dict(content=content,finish_reason=finish),[['o1','c1']])
            self.assertTrue(result['error']);self.assertEqual(result['rows'],[])
            self.assertEqual(result['missing'],[['o1','c1']] if finish=='length' else [])
        result=codec.parse(dict(content=json.dumps({'items':[answer(),answer(),answer('o2')]})),[['o1','c1']])
        self.assertEqual(result['missing'],[['o1','c1']]);self.assertEqual(result['rows'],[]);self.assertEqual(len(result['extras']),1)

    def test_tokenizer_is_bundle_bound_hashed_and_used_for_final_messages(self):
        import tempfile,hashlib
        from pathlib import Path
        from tokenizers import Tokenizer,models,pre_tokenizers
        encoder=Tokenizer(models.WordLevel({'[UNK]':0,'合成':1},unk_token='[UNK]'))
        encoder.pre_tokenizer=pre_tokenizers.Whitespace()
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'tokenizer.json';encoder.save(str(path))
            v=version();v['bundle_root_path']=folder
            v['skill_config']['packet_runtime']['tokenizer']=dict(bundle_path=path.name,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            f=frozen(v);messages=[dict(role='user',content='合成 '*100)]
            self.assertEqual(inputs.input_upper(messages,f['tokenizer_artifact']),2216)
            path.write_text('{}')
            with self.assertRaisesRegex(ValueError,'tokenizer_hash'):inputs.input_upper(messages,f['tokenizer_artifact'])
            with self.assertRaisesRegex(ValueError,'tokenizer_hash'):frozen(v)

    def test_all_hits_reads_multiple_complete_documents_and_keeps_counterevidence(self):
        from app.services.per_check_packet_record_context import RecordContext
        docs=[dict(document_id=f'd{i}',document_type='synthetic',unit_ids=[f'u{i}']) for i in range(2)]
        calls=[]
        def dispatch(tool,args):
            did=args['record_document_id'];i=int(did[-1]);calls.append(did)
            text='合成锚点；相反描述也保留。'+'字'*49000
            return SimpleNamespace(payload=dict(ok=True,complete=True,items=[dict(text=text,source=dict(
                source_ref=f'r{i}',unit_id=f'u{i}',record_document_id=did,start=0,end=len(text),citation_eligible=True))]))
        host=SimpleNamespace(source_rows=True,context={},dispatch=dispatch,returned=lambda *a:None)
        selector=dict(field_key='background',scope='context',record_source=dict(mode='all_hits',document_types=['synthetic'],keywords=['合成锚点']))
        with patch('app.services.tool_runtime.bound_record_reader.BoundRecordReader.sections',return_value=docs):
            context=RecordContext(host);result=context.prepare(selector,lambda:None);context.prepare(selector,lambda:None)
        self.assertEqual(calls,['d0','d1']);self.assertIsNone(result['gap']);self.assertEqual(len(result['originals']),2)
        self.assertTrue(all('相反描述也保留' in r['text'] and len(r['text'])>48000 for r in result['originals']))

    def test_all_finite_operations_and_unknown_inputs_are_replayable(self):
        samples=[('count',[[1,2]],None,2),('distinct',[[1,1,2]],None,2),('min',[[3,1]],None,1),
            ('max',[[3,1]],None,3),('date_difference',['2026-01-01','2026-01-03'],None,2),
            ('divide',[6,2],None,3),('unit_conversion',[3,2],None,6),('table_lookup',['x',{'x':4}],None,4),
            ('compare',[2,3],'lt',True)]
        for operation,values,comparison,expected in samples:
            self.assertEqual(facts.fixed_operation(operation,values,comparison),expected)

    def test_calculation_window_and_unknown_field_are_not_silently_ignored(self):
        spec=frozen()['fact_preparation']
        spec['parameters']['window']=dict(value={'field':'date','start':'2026-01-01','end':'2026-01-01'},
            confirmed=True,time_role='source_date',source_locator=LOC)
        spec['calculations']=[dict(id='count',operation='count',source_set_ref='peers',operands=[],check_ids=['c1'],
            time_role='source_date',window_ref='window',source_locator=LOC)]
        spec=facts.FactPreparation.model_validate(spec).model_dump();rows=[row(1),row(2,day='2026-01-03')]
        result=facts.calculate(spec,facts.prepare_sets(rows,spec,complete=True),dict(object_id='o1',members=[rows[0]]),version_ref={})['count']
        self.assertEqual(result['result'],1);self.assertEqual(facts.replay_calculation(result),1)
        rows[1]['raw_fields']['date']=None
        result=facts.calculate(spec,facts.prepare_sets(rows,spec,complete=True),dict(object_id='o1',members=[rows[0]]),version_ref={})['count']
        self.assertEqual(result['status'],'unknown');self.assertIsNone(result['result'])

    def test_reference_union_deduplicates_same_physical_span_only(self):
        a=dict(kind='reference',text='合成规范原文',object_ids=[],check_ids=['c1'],source=dict(
            source_ref='one',receipt_seal='one',document_id='d',parse_run_id='p',projection_id='v',chunk_id='u',start=0,end=6))
        b=deepcopy(a);b['check_ids']=['c2'];b['source'].update(source_ref='two',receipt_seal='two')
        c=deepcopy(b);c['source'].update(start=10,end=16)
        result=inputs.deduplicate_materials([a,b,c])
        self.assertEqual(len(result),2);self.assertEqual(result[0]['check_ids'],['c1','c2'])

    def test_preparation_records_missing_original_as_pair_execution_gap(self):
        r=row(1,verified=False);r['sources']=[]
        s=snapshot([r]);registry=HostReceiptRegistry(request_id='synthetic-run',scope=SCOPE_SKILL_KB,run_id='synthetic-run')
        record_input=SimpleNamespace(source_enumeration=dict(all_rows=[r],complete=True),registry=registry,conn=None)
        host=SimpleNamespace(item_input=record_input)
        prepared=inputs.prepare(host,frozen(),s,lambda:None)
        self.assertEqual(len(prepared['pair_input_gaps']),3)
        self.assertFalse(prepared['coverage']['originals']['complete'])
        self.assertEqual(prepared['coverage']['originals']['missing_source_rows'],['o1'])

    def test_v2_reference_preparation_reads_continuation_through_the_tail(self):
        from app.services import per_check_packet_retrieval as retrieval
        from app.services.tool_runtime.registry import ToolDispatchResult
        from tests.unit import test_per_check_packet_retrieval as fixture
        case=fixture.PacketReferences();self.addCleanup(case.doCleanups)
        host,resource=case.setup_packet(references=[dict(doc_id='d',section_path=['维护周期'])])
        case.enterContext(patch('app.services.patient_record_run_context.load_user',return_value=SimpleNamespace(role='admin',user_id='owner')))
        host.item_input.registry=host.registry
        host.item_input.version=dict(skill_id='s')
        seen=[]
        def reader(conn,*,receipt_minter,**kwargs):
            def execute(args):
                seen.append(deepcopy(args));tail=bool(args.get('continuation'))
                text='完整脚注与反证' if tail else '合成规范正文'
                ref=receipt_minter(dict(doc_id='d',doc_title='设备维护管理手册',chunk_id='tail' if tail else 'main',page_no=1,
                    parse_run_id='parse',projection_id='projection',text=text,delivered_start=0,delivered_end=len(text)))
                return ToolDispatchResult(dict(ok=True,complete=tail,continuation=None if tail else 'tail-cursor',
                    results=[dict(content=text,source_ref=ref)]))
            return SimpleNamespace(build_executor=lambda *_:execute)
        case.read.side_effect=reader
        materials,gaps=retrieval.prepare_v2_references(None,host,case.frozen,resource['check'],lambda:None)
        self.assertEqual(len(seen),2);self.assertEqual(seen[1]['continuation'],'tail-cursor')
        self.assertEqual([m['text'] for m in materials],['合成规范正文','完整脚注与反证']);self.assertEqual(gaps,[])


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        rows=[row(1),row(2)];self.s=snapshot(rows);self.p=preparation(rows)
        self.req=inputs.request(frozen(),self.s,self.p,[['o1','c1'],['o1','c2']])
        registry=HostReceiptRegistry(request_id='synthetic-run',scope=SCOPE_SKILL_KB,run_id='synthetic-run')
        for material in self.p['materials']:
            source=material.get('source')
            if source:
                registry.prepare_window(source['source_ref'],start=source['start'],end=source['end'],text=material['text'],source=source)
                registry.return_window(source['source_ref'])
        self.acc=TableRowAccumulator(registry=registry,run_id='synthetic-run',item_contract=version()['output_schema']['result_contract'])
        self.acc.item_snapshot=self.s
        self.acc.item_input=SimpleNamespace(conn=None,context={},registry=registry,delivery=DocumentDelivery(registry,None,[]),
            packet_request=self.req,packet_requests={self.req['request_id']:self.req},packet_sent_requests=set())
        self.acc.item_revalidate=lambda:None
        layered.mark_sent(self.acc,self.req,self.req['messages'])
        self.enterContext(patch('app.services.check_items_contract.authorize_source',return_value=None))

    def submit(self, value):
        result=self.acc._append_items(codec.submission(value,start_row=len(self.acc.item_rows)))
        self.assertTrue(result['ok'])
        return self.acc.item_rows[value['object_id'],value['check_id']]

    def test_unknown_host_only_number_and_wrong_object_hard(self):
        self.p['materials'].append(dict(kind='rule',text='宿主未送材料',object_ids=[],check_ids=[]))
        for value in ('E9999','E0004'):
            item=self.submit(answer(cid='c1' if value=='E9999' else 'c2',basis=[dict(ref=value,role='object_original',quote='原文')]))
            self.assertEqual(item['adoption_status'],'rejected');self.assertEqual(item['conclusion_code'],'not_checked')
        self.acc.item_rows={};self.acc.item_findings={}
        item=self.submit(answer(basis=[dict(ref='E0002',role='object_original',quote='合成原行2')]))
        self.assertIn('object_or_evidence_role_mismatch',item['hard_failures'])

    def test_delivered_background_accepted_and_literal_gap_only_warns(self):
        item=self.submit(answer(basis=[dict(ref='e-2',role='background',quote='字面不吻合')]))
        self.assertEqual(item['conclusion_code'],'no_concern');self.assertEqual(item['adoption_status'],'adopted')
        self.assertIn('literal_quote_unverified',[w['code'] for w in item['evidence_warnings']])
        before=deepcopy(item);authorize_saved_sources(self.acc)
        self.assertEqual(self.acc.item_rows['o1','c1'],before)
        report,_=build_check_items_report(self.s,self.acc.item_rows,self.acc.item_findings)
        validate_saved(report)
        self.assertEqual(report['items'][0]['policy_notice'],'此项按通用判断（未定院内口径）')
        self.assertEqual(report['items'][0]['evidence_warnings'],item['evidence_warnings'])
        report['items'][0]['policy_notice']=''
        with self.assertRaises(ValueError):validate_saved(report)

    def test_text_report_general_notice_follows_adopted_citation_roles(self):
        # The saved policy fields stay byte-identical (validate_saved recomputes them);
        # only the rendered text decides from the persisted, role-derived basis_mode.
        self.submit(answer(label='问题',basis=[dict(ref='e-2',role='background',quote='合成背景')]))
        report,_=build_check_items_report(self.s,self.acc.item_rows,self.acc.item_findings)
        validate_saved(report)
        self.assertEqual(report['items'][0]['basis_mode'],'model_general')
        notice=report['items'][0]['policy_notice'];self.assertTrue(notice)
        for name in ('合成用药甲','合成收费项乙','合成检验丙'):
            for mode,shown in (('model_general',True),('mixed',False),('authored_rule',False),('bound_reference',False),(None,True)):
                saved=deepcopy(report);saved['items'][0]['object_name']=name
                if mode is None:saved['items'][0].pop('basis_mode')
                else:saved['items'][0]['basis_mode']=mode
                text=layered.render(saved)
                self.assertIn(f'{name} · ',text)
                self.assertEqual(notice in text.split('\n'),shown,(name,mode))
                self.assertEqual('涉及未定院内口径的检查方面' in text,shown,(name,mode))
        saved=deepcopy(report);saved['items'][0]['policy_notice']=''
        self.assertNotIn('涉及未定院内口径的检查方面',layered.render(saved))

    def test_bad_label_scope_and_exact_alias_raw_preserved(self):
        item=self.submit(answer(label='问题',basis=[dict(ref='E0001',role='object_original',quote='合成原行1')]))
        self.assertEqual(item['normalized_label'],'issue');self.assertEqual(item['raw_answer']['label'],'问题')
        item=self.submit(answer(cid='c2',label='正常',scope='excluded'))
        self.assertEqual(item['adoption_status'],'rejected')

    def test_pair_shape_permissions_are_checked_on_host(self):
        self.acc.item_snapshot['packet_v2']['answer_contract']['allowed_combinations_by_shape']={
            'undetermined':{'c2':{'applicable':['issue','manual_required']}}}
        self.acc.item_snapshot['snapshot_hash']=facts.digest({k:v for k,v in self.acc.item_snapshot.items() if k!='snapshot_hash'})
        item=self.submit(answer(cid='c2',label='正常'))
        self.assertEqual(item['adoption_status'],'rejected')
        self.assertIn('invalid_label_scope_combination',item['hard_failures'])

    def test_unread_required_material_is_execution_incomplete_not_a_literal_downgrade(self):
        self.acc.item_input.pair_input_gaps=[dict(object_id='o1',check_id='c1',gaps=[dict(code='packet_source_read_failed')])]
        item=self.submit(answer())
        self.assertEqual(item['normalized_label'],'no_concern')
        self.assertEqual(item['raw_answer']['label'],'正常')
        self.assertEqual(item['adoption_status'],'not_adopted');self.assertEqual(item['execution_status'],'uncompleted')
        self.assertEqual(item['execution_errors'],['material_preparation_incomplete'])
        self.assertIsNone(item['clinical_result']);self.assertEqual(item['hard_failures'],[])
        report,_=build_check_items_report(self.s,self.acc.item_rows,self.acc.item_findings)
        self.assertEqual(report['completion']['model_pairs'],0);validate_saved(report)

    def test_empty_clinical_manual_is_completed_and_distinct_from_missing(self):
        item=self.submit(answer(label='待人工',reason=''))
        self.assertEqual(item['execution_status'],'completed');self.assertEqual(item['clinical_result'],'manual_required')
        report,_=build_check_items_report(self.s,self.acc.item_rows,self.acc.item_findings)
        self.assertEqual(report['completion']['clinical_manual_pairs'],1)
        self.assertEqual(report['completion']['uncompleted_pairs'],5)
        validate_saved(report)

    def test_range_requires_every_sent_member_and_known_rule_is_not_number(self):
        self.assertEqual(codec.refs('e1~E0003',self.req['manifest']['host_map']),['E0001','E0002','E0003'])
        self.assertIsNone(codec.refs('E1-E4',self.req['manifest']['host_map']))
        item=self.submit(answer(basis=[dict(ref='rule_one',role='reference_original',quote='')]))
        self.assertEqual(item['adoption_status'],'adopted')
        self.assertIn('known_rule_name_removed_from_original_role',[w['code'] for w in item['evidence_warnings']])
        item=self.submit(answer(cid='c2',basis=[dict(ref='rule_two',role='object_original',quote='')]))
        self.assertEqual(item['adoption_status'],'rejected')

    def test_all_host_excluded_is_not_normal(self):
        v=version();v['skill_config']['material_plan']['fact_preparation']['scope_annotation']['excluded_check_ids_by_shape']['verified_single_member']=['c1','c2','c3']
        p=frozen(v)['fact_preparation'];r=row(1);sets=facts.prepare_sets([r],p,complete=True)
        proof=facts.event_shape(sets['peers'],dict(object_id='o1',members=[r]),p['scope_annotation'],p['value_sets'])
        proof['excluded_check_ids']=['c1','c2','c3'];proof['proof_hash']=facts.digest({k:v for k,v in proof.items() if k!='proof_hash'})
        s=snapshot([r],v);items={};floor={}
        for c in s['check_ids']:items['o1',c],floor['o1',c]=layered.host_item(s,('o1',c),proof)
        report,_=build_check_items_report(s,items,floor)
        self.assertEqual(report['overall_verdict'],'不适用');self.assertEqual(report['completion']['model_pairs'],0)
        self.assertFalse(any(i['policy_notice'] for i in report['items']))
        validate_saved(report)
