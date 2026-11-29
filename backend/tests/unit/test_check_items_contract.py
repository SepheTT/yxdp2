"""Synthetic explicit item contracts, real host windows, no clinical/model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services.check_items_contract import MARKER, SCHEMA, COLUMNS, declaration, freeze, ItemIdentityError, validate_saved, authorize_source as real_authorize_source
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.common_result_exit_service import submit_result, verify_submission, adopt_child_result
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.tool_runtime.document_delivery import DocumentDelivery
from app.services.tool_loop_budget import ToolLoopBudget


def version(k=2):
    return dict(skill_version_id='sv', skill_config=dict(record_reading_contract=MARKER),
        output_schema=dict(result_contract=dict(kind='patient_record_report',schema_version=SCHEMA,
            object_collection='medication_entries',checks=[dict(check_id=f'c{i}',label=f'合成检查{i}',instruction='按对象原文与规范检查',
                assessed_basis_roles=['object_original','reference_original'],scope_basis_roles=['object_original']) for i in range(k)])))


class CheckItemsTests(unittest.TestCase):
    def test_render_describes_literal_citation_check_only(self):
        from app.services.check_items_contract import render
        report = dict(completion=dict(status='complete', addressed_pairs=1, expected_pairs=1,
            resolved_pairs=1, host_missing_pairs=0), coverage_snapshot={}, items=[dict(
            object_name='合成对象', check_label='合成检查', conclusion_code='issue', conclusion='问题提示',
            reason='合成理由', recommendation='核对', evidence_floor_verdict='已核对依据', basis=[])])
        with patch('app.services.runtime_limits.completion_summary', return_value='完成 1/1 项'):
            text = render(report)
        self.assertIn('引文核对：引文已核对', text)
        self.assertIn('仅表示引文与原文一致，不代表数值计算和推理已核对。', text)
        self.assertNotIn('已核实', text)
        self.assertNotIn('已核对依据', text)

    def setUp(self):
        self.version=version();self.frozen_version=deepcopy(self.version);self.context=dict(general_run_id='run',encounter_id='e',version_id='v',parse_run_id='p',user_id='actor')
        self.registry=HostReceiptRegistry(request_id='run',run_id='run',scope=SCOPE_SKILL_KB);self.registry.windowed_delivery=True
        self.budget=ToolLoopBudget(SimpleNamespace());self.delivery=DocumentDelivery(self.registry,self.budget,[])
        self.delivery.expected={f'o{i}':dict(name='同名药',source_role='order',sources=[dict(unit_id=f'u{i}',page_no=i+1)]) for i in range(3)}
        self.delivery.expected_complete=True
        self.reader=SimpleNamespace(registry=self.registry,delivery=self.delivery,context=self.context,conn=None)
        self.revalidate=self.enterContext(patch('app.services.patient_record_run_context.revalidate'))
        self.authorize=self.enterContext(patch('app.services.check_items_contract.authorize_source',return_value=None))
        self.unknown=self.enterContext(patch('app.services.patient_record_result_contract._record_ref',return_value=(None,'PATIENT_RECORD_SOURCE_INVALID')))
        self.acc=self.make()
        self.object_ref=self.window('object', '合成对象原文：医嘱剂量1.5g，时间14:13。',source_kind='record')
        self.guide_ref=self.window('reference','合成规范：预防时间24小时。')

    def make(self):
        a=TableRowAccumulator(run_id='run',registry=self.registry,item_contract=declaration(self.version))
        a.bind_items(self.reader,'sv');return a

    def window(self,role,text,start=0,sent=True,source_kind='kb'):
        ref=f'{role}-{len(self.registry.delivery_windows)}'
        source=dict(source_ref=ref,source_role=role,source_kind=source_kind,general_run_id='run',origin_run_id='run',
            encounter_id='e',version_id='v',parse_run_id='p',unit_id='u0',page_no=1,document_id='d',document_name='合成文档',
            runtime_owner='tool_runtime',original_page_url='/synthetic',quality='needs_review')
        self.registry.prepare_window(ref,start=start,end=start+len(text),text=text,source=source)
        self.registry.return_window(ref)
        if sent:self.registry.send_window(ref,start,text)
        return ref

    def claim(self,ref):
        return dict(source_ref=ref,quote=self.registry.delivery_windows[ref]['text'])

    def row(self,o='o0',c='c0',code='issue',basis=None,**fields):
        from app.services.check_items_contract import LABELS
        reason=fields.pop('reason','检查对象与规范')
        if reason: reason='【'+LABELS[code]+'】'+reason
        return dict(cells=dict(object_id=o,check_id=c,conclusion_code=code,conclusion='合成检查结论',reason=reason,recommendation='请药师审核',**fields),
            basis=[self.claim(self.object_ref),self.claim(self.guide_ref)] if basis is None else basis)

    def append(self,rows,**args):
        return self.acc.append(dict(start_row=len(self.acc.item_rows),columns=COLUMNS,rows=rows,**args))

    def finish(self,reason=None):
        return submit_result(dict(status='success',output='{"complete":true}'),version=self.frozen_version,
            original_input={'synthetic':'input'},run_id='run',item_accumulator=self.acc,item_stop_reason=reason)

    def test_T01_multibatch_unordered_pairs_freeze_and_no_final_report(self):
        self.append([self.row('o2','c1'),self.row('o0','c1')]);self.append([self.row('o1','c0'),self.row('o2','c0')]);self.append([self.row('o0','c0'),self.row('o1','c1')])
        r=self.finish();report=r['output_object'];validate_saved(report)
        self.assertEqual([(i['object_id'],i['check_id']) for i in report['items']],[(o,c) for o in ['o0','o1','o2'] for c in ['c0','c1']])
        self.assertEqual(report['completion']['status'],'complete');self.assertTrue(verify_submission(r,run_id='run',version_id='sv',original_input={'synthetic':'input'},check_input=True))

    def test_search_exclusion_reaches_item_floor_without_licensing_affirmative_use(self):
        payload = dict(ok=True, status='complete', **{k:self.context[k] for k in
            ('general_run_id','encounter_id','version_id','parse_run_id')}, items=[], total=0, has_more=False,
            search_scope=dict(kind='whole_record'))
        self.delivery.returned('patient_record_search', payload, dict(keywords=['阿司匹林']))
        self.delivery.input_sent([dict(role='tool', content=json.dumps(payload))])
        self.append([self.row(reason='病历未见阿司匹林。'),
                     self.row('o1', reason='患者使用阿司匹林，未见出血。')])
        self.assertEqual(self.acc.item_rows['o0','c0']['conclusion_code'], 'issue')
        self.assertIn('literal_claim_unverified', self.acc.item_rows['o1','c0']['gap_reasons'])

    def test_T02_same_names_new_generation_and_declaration_do_not_change_denominator(self):
        self.delivery.expected['new']=dict(name='新药');self.version['output_schema']['result_contract']['checks'].append(dict(check_id='new'))
        r=self.finish()['output_object'];self.assertEqual(len(r['items']),6);self.assertEqual(len({i['object_id'] for i in r['items']}),3)
        self.revalidate.side_effect=ItemIdentityError('content_changed')
        with self.assertRaises(ItemIdentityError):self.finish()

    def test_T03_unknown_duplicate_replay_conflict_preserves_first_and_degrades(self):
        first=self.row();self.append([first]);self.assertEqual(self.append([first])['saved_rows'],1)
        changed=deepcopy(first);changed['cells']['reason']='冲突原因'
        receipt=self.append([changed,self.row('invented')]);self.assertEqual([r['code'] for r in receipt['rejected_rows']],['duplicate_pair','unknown_object_or_check'])
        item=self.finish()['output_object']['items'][0];self.assertEqual(item['reason'],'【问题提示】检查对象与规范');self.assertEqual(item['conclusion_code'],'manual_required')
        self.assertIn('result_conflict',item['gap_reasons'])

    def test_T04_bad_row_only_rejects_row_envelope_is_atomic(self):
        bad=self.row();bad['cells']['host_status']='approved'
        receipt=self.append([bad,self.row('o1')]);self.assertEqual(receipt['saved_rows'],1);self.assertEqual(receipt['rejected_rows'][0]['code'],'invalid_item_submission')
        for args in (dict(start_row=99,columns=COLUMNS,rows=[self.row()]),dict(start_row=1,columns=['x'],rows=[self.row()]),'{broken'):
            self.assertFalse(self.acc.append(args)['ok']);self.assertEqual(len(self.acc.item_rows),1)
        r=self.finish()['output_object'];self.assertIn('invalid_item_submission',r['items'][0]['gap_reasons']);self.assertEqual(len(r['completion']['missing_items']),5)

    def test_T05_invalid_declarations_and_capacity_fail_before_model(self):
        for mutation in ('empty','duplicate','roles','collection','marker'):
            v=version()
            if mutation=='empty':v['output_schema']['result_contract']['checks']=[]
            if mutation=='duplicate':v['output_schema']['result_contract']['checks'][1]=deepcopy(v['output_schema']['result_contract']['checks'][0])
            if mutation=='roles':v['output_schema']['result_contract']['checks'][0]['assessed_basis_roles']=['reference_original']
            if mutation=='collection':v['output_schema']['result_contract']['object_collection']='arbitrary'
            if mutation=='marker':v['skill_config']['record_reading_contract']='unknown'
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):declaration(v)
        with self.assertRaisesRegex(ValueError,'incomplete'):freeze(declaration(self.version),{},complete=False,generation={},context=self.context,version_id='sv')
        with self.assertRaisesRegex(ValueError,'capacity'):freeze(declaration(self.version),{str(i):{} for i in range(5001)},complete=True,generation={},context=self.context,version_id='sv')
        self.delivery.expected={};zero=self.make();r=zero.finish('{"complete":true}')[0];self.assertEqual(r['completion']['status'],'complete');self.assertEqual(r['completion']['notice'],'无对象')

    def test_T06_no_judgement_keywords_does_not_exempt_floor(self):
        self.append([self.row(code='no_concern',basis=[])]);i=self.finish()['output_object']['items'][0]
        self.assertEqual(i['conclusion_code'],'manual_required');self.assertIn('object_original_basis_missing',i['gap_reasons'])

    def test_T07_roles_cannot_be_declared_or_borrowed_scope_separate(self):
        self.append([self.row(basis=[self.claim(self.object_ref)]),self.row('o1',code='not_applicable',basis=[self.claim(self.object_ref)])])
        a,b=self.finish()['output_object']['items'][:1],self.finish()['output_object']['items'][2]
        self.assertEqual(a[0]['basis_status']['reference_original'],'not_found');self.assertEqual(b['conclusion_code'],'not_applicable')
        claim=self.claim(self.object_ref);claim['role']='reference_original';self.append([self.row('o2',basis=[claim])]);self.assertEqual(len(self.acc.item_rows[('o2','c0')]['basis']),0)

    def test_T08_bad_object_quote_keeps_guide_and_issue(self):
        bad=self.claim(self.object_ref);bad['quote']='不存在的剂量15g'
        self.append([self.row(basis=[self.claim(self.object_ref),bad,self.claim(self.guide_ref)]),self.row('o1')]);r=self.finish()['output_object']
        self.assertEqual(r['items'][0]['conclusion_code'],'manual_required');self.assertEqual(r['items'][0]['proposed_conclusion_code'],'issue')
        self.assertEqual(r['items'][0]['basis_status'],dict(object_original='partial',reference_original='verified'))
        self.assertEqual(r['items'][0]['rejected_citations'][0]['claim'],bad)
        self.assertEqual(r['items'][2]['conclusion_code'],'issue')

    def test_T09_returned_unsent_gap_tail_and_navigation_are_not_basis(self):
        ref=self.window('object','甲乙丙丁戊己',sent=False,source_kind='record')
        self.registry.send_window(ref,0,'甲乙');self.registry.send_window(ref,4,'戊己')
        unsent=self.window('object','只返回没有送',sent=False,source_kind='record')
        self.append([self.row(basis=[dict(source_ref=ref,quote='甲乙丙丁戊己'),self.claim(unsent),dict(source_ref='navigation',quote='导航')])])
        i=self.finish()['output_object']['items'][0];self.assertEqual(i['basis'],[])
        self.assertEqual(len(i['rejected_citations']),3)
        late=self.window('object','后段原文',start=900,source_kind='record');self.append([self.row('o1',code='out_of_scope',basis=[self.claim(late)])])
        self.assertEqual(self.acc.item_rows['o1','c0']['basis'][0]['start'],900)

    def test_T10_quantities_dates_units_page_unicode_and_preserved_original(self):
        for quote in ('剂量15g','剂量1.5mg','时间14:14','2026-03-09'):
            self.acc=self.make();self.append([self.row(basis=[dict(source_ref=self.object_ref,quote=quote),self.claim(self.guide_ref)])]);self.assertEqual(len(self.acc.item_rows['o0','c0']['basis']),1)
        self.acc=self.make();claim=self.claim(self.object_ref);claim['page_no']=9;self.append([self.row(basis=[claim])]);self.assertEqual(self.acc.item_rows['o0','c0']['rejected_citations'][0]['code'],'source_page_mismatch')
        self.acc=self.make();row=self.row();row['cells']['reason']='合成对象剂量15g';self.append([row]);self.assertIn('literal_claim_unverified',self.acc.item_rows['o0','c0']['gap_reasons'])
        ref=self.window('object','𠀀合成原文😀',start=25,source_kind='record');self.acc=self.make();self.append([self.row(code='not_applicable',basis=[self.claim(ref)])]);b=self.acc.item_rows['o0','c0']['basis'][0];self.assertEqual((b['quote'],b['end']-b['start']),('𠀀合成原文😀',6))

    def test_T11_invented_local_real_foreign_fatal_and_no_later_rows(self):
        self.append([self.row(basis=[dict(source_ref='fake',quote='虚构')])]);self.assertEqual(len(self.acc.item_rows),1)
        self.unknown.return_value=(None,'frozen_identity_mismatch')
        with self.assertRaises(ItemIdentityError):self.append([self.row('o1',basis=[dict(source_ref='foreign',quote='真实外来')]),self.row('o2')])
        self.assertNotIn(('o2','c0'),self.acc.item_rows)

    def test_T12_host_status_fields_refused_snapshot_and_revocation_fatal(self):
        row=self.row();row['cells']['clinical_review_status']='approved';self.append([row]);self.assertFalse(self.acc.item_rows)
        self.acc.item_snapshot['object_ids'].append('tamper')
        with self.assertRaises(ItemIdentityError):self.finish()
        self.acc=self.make();self.append([self.row()]);self.authorize.side_effect=ItemIdentityError('revoked')
        with self.assertRaises(ItemIdentityError):self.finish()

    def test_T13_scope_missing_reason_or_source_not_resolved(self):
        for reason,basis in (('',[self.claim(self.object_ref)]),('范围外',[])):
            self.acc=self.make();r=self.row(code='out_of_scope',basis=basis);r['cells']['reason']=reason;self.append([r]);self.assertEqual(self.acc.item_rows['o0','c0']['conclusion_code'],'manual_required')

    def test_T14_synthetic_21_scope_and_8_mixed_all_unchecked_not_complete(self):
        for count in (21,8):
            self.delivery.expected={f'o{i}':dict(name=f'合成条目{i}',sources=[]) for i in range(count)};self.acc=self.make()
            self.append([self.row(f'o{i}',f'c{c}',code='not_applicable',basis=[self.claim(self.object_ref)]) for i in range(count) for c in range(2)])
            r=self.finish()['output_object'];self.assertEqual(r['completion']['resolved_pairs'],count*2);self.assertEqual(r['completion']['status'],'complete')
            self.acc=self.make();r=self.finish()['output_object'];self.assertEqual(r['completion']['status'],'not_completed');self.assertEqual(r['completion']['addressed_pairs'],count*2)
            if count==8:
                self.acc=self.make()
                rows=[self.row(f'o{i}',f'c{c}',code='issue' if i==0 else 'no_concern') for i in range(count) for c in range(2)]
                rows[2]=self.row('o1','c0',basis=[self.claim(self.object_ref)])
                rows[3]=self.row('o1','c1',basis=[self.claim(self.guide_ref)])
                self.append(rows);r=self.finish()['output_object']
                self.assertEqual(r['completion']['resolved_pairs'],14)
                self.assertEqual(r['completion']['counts']['issue'],2)
                self.assertEqual(r['completion']['counts']['manual_required'],2)
                self.assertEqual(r['completion']['status'],'partial')

    def test_T15_stop_cancel_truncated_preserves_saved_and_no_quote_recheck(self):
        self.append([self.row()])
        for reason in ('max_rounds','output_truncated','cancelled'):
            r=self.finish(reason)['output_object'];self.assertEqual(r['completion']['model_submitted_pairs'],1);self.assertEqual(r['completion']['host_missing_pairs'],5);self.assertEqual(r['completion']['stop_reason'],reason)
        r=submit_result(dict(status='cancelled',output=''),version=self.version,run_id='run',item_accumulator=self.acc,item_stop_reason='cancelled')
        self.assertEqual(r['status'],'cancelled')
        with patch('app.services.check_items_contract.literal_gaps',side_effect=AssertionError('rechecked')),patch('app.services.table_finding_evidence._quote_supported',side_effect=AssertionError('rechecked')):
            self.finish()

    def test_T16_fake_floor_missing_seal_and_tamper_refused_adopt_no_match(self):
        with self.assertRaisesRegex(ValueError,'host_submission'):submit_result(dict(output='fake',trace={'evidence_floor':{}}),version=self.version,run_id='run')
        self.append([self.row()]);r=self.finish()
        with patch('app.services.common_result_exit_service.apply_evidence_floor',side_effect=AssertionError('rechecked')):
            self.assertEqual(submit_result(r,version=self.version,original_input={'synthetic':'input'},run_id='run'),r)
            self.assertEqual(adopt_child_result(r,run_id='run',version_id='sv'),r)
        for change in ('missing','run','version','input','output','floor'):
            bad=deepcopy(r)
            if change=='missing':bad['trace'].pop('result_submission')
            if change=='output':bad['output_object']['items'][0]['reason']='改写'
            if change=='floor':bad['trace']['evidence_floor']['findings']=[]
            args=dict(run_id='wrong' if change=='run' else 'run',version_id='wrong' if change=='version' else 'sv',original_input='wrong' if change=='input' else {'synthetic':'input'},check_input=True)
            self.assertFalse(verify_submission(bad,**args))
            with self.assertRaises(ValueError):adopt_child_result(bad,**args)

    def test_parent_explicit_roles_add_gap_without_changing_signed_child(self):
        from app.services.common_result_exit_service import adopted_floor
        self.append([self.row(code='not_applicable',basis=[self.claim(self.object_ref)])]);r=self.finish()
        parent=deepcopy(self.version)
        parent['output_schema']['result_contract']['checks'][0]['scope_basis_roles']=['object_original','reference_original']
        with patch('app.services.check_items_contract.literal_gaps',side_effect=AssertionError('rechecked')):
            adopted=adopt_child_result(r,run_id='run',version_id='sv',parent_version=parent,
                original_input={'synthetic':'input'},check_input=True)
        self.assertEqual(adopted['output_object'],r['output_object'])
        self.assertEqual(adopted['trace'],r['trace'])
        self.assertEqual(adopted['wrapper_evidence_floor']['findings'][0]['missing_roles'],['reference_original'])
        self.assertTrue(adopted_floor(adopted)['needs_manual'])
        self.assertTrue(verify_submission(adopted,run_id='run',version_id='sv'))

    def test_table_capture_cannot_bypass_new_schema_without_floor_or_seal(self):
        from app.services.user_table_review import capture_child
        from app.services.general_workflow_v2_executors import NodeFailure
        self.append([self.row()]);r=self.finish()
        ctx=SimpleNamespace(parent_run_id='parent',user_table_child={},evidence_version=None)
        row=dict(status='success',parent_run_id='parent',skill_id='skill',skill_version_id='sv',
            output_text=r['output'],output_object_json=json.dumps(r['output_object']),inputs_json=json.dumps({'synthetic':'input'}),trace_json='{}')
        with patch('app.services.user_table_review.fetch_one',return_value=row):
            with self.assertRaises(NodeFailure):capture_child(ctx,None,child_run_id='run',frozen=dict(skill_id='skill',skill_version_id='sv'))

    def test_T17_batch_projection_xlsx_match_pairs_manual_issue_and_scope_counts(self):
        from app.services.batch_check_service import project_item
        from app.services.table_review_export_service import workbook_bytes
        from openpyxl import load_workbook
        self.append([self.row(),self.row('o1',code='not_applicable',basis=[self.claim(self.object_ref)])]);r=self.finish()
        child=dict(status='success',run_id='run',skill_version_id='sv',inputs_json=json.dumps({'synthetic':'input'}),output=r['output'],trace_json=json.dumps({'agent_trace':r['trace']}))
        item=dict(item_index=0,encounter_id='e',version_id='v',child_run_id='run',status='success')
        projected=project_item(item,child,r['output_object']);self.assertEqual(projected['issue_count'],1);self.assertEqual(len(projected['check_items']),6);self.assertEqual(projected['completion'],r['output_object']['completion'])
        book=load_workbook(BytesIO(workbook_bytes(r['output_object'])));self.assertEqual(book['逐项明细'].max_row,7);self.assertEqual(book['检查状态']['D2'].value,6)
        bad=deepcopy(child);bad['inputs_json']='{}';self.assertEqual(project_item(item,bad,r['output_object'])['status'],'failed')
        child['trace_json']='{}';self.assertEqual(project_item(item,child,r['output_object'])['status'],'failed')

    def test_T18_save_declaration_and_new_routing_old_compatibility(self):
        from app.services.material_blocks.templates import normalize_material_config
        from app.services.patient_record_result_contract import normalize_result_contract
        from app.services.tool_runtime.bound_record_reader import enabled
        from app.services.material_blocks.skill_input import enabled as loop
        schema=dict(fields=[dict(name='record',type='encounter')]);out=deepcopy(self.version['output_schema'])
        self.assertFalse(normalize_result_contract(schema,out));self.assertEqual(out, self.version['output_schema'])
        self.assertEqual(normalize_material_config(self.version['skill_config'],schema,new_version=True)['record_reading_contract'],MARKER)
        self.assertTrue(enabled(self.version));self.assertTrue(loop(self.version));self.assertIsNone(declaration({}))
        bad=version();bad['skill_config']['record_reading_contract']='bound_document_v1'
        with self.assertRaisesRegex(ValueError,'mismatched'):declaration(bad)

    def test_T19_old_report_placeholders_path_is_not_upgraded(self):
        from app.services.patient_record_result_contract import normalize_result_contract
        schema=dict(fields=[dict(name='record',type='encounter')]);out={}
        self.assertTrue(normalize_result_contract(schema,out));self.assertNotIn('schema_version',out['result_contract'])
        old=dict(status='success',output='旧正文',trace={'evidence_floor':dict(schema_version='evidence_floor/v1',findings=[],needs_manual=False)})
        self.assertEqual(adopt_child_result(old,run_id='historic')['output'],'旧正文')


    def test_negation_cannot_be_deleted_from_quote_and_multispans_kept(self):
        text='未使用合成药物，必须核对本次医嘱完整原文。'
        ref=self.window('object',text,source_kind='record')
        self.append([self.row(basis=[dict(source_ref=ref,quote=text.replace('未','',1)),self.claim(self.guide_ref)])])
        self.assertEqual(self.acc.item_rows['o0','c0']['conclusion_code'],'manual_required')
        self.acc=self.make();self.registry.delivery_windows[ref]['source']['physical_spans']=[dict(page_no=1,unit_id='a'),dict(page_no=2,unit_id='b')]
        self.append([self.row(code='not_applicable',basis=[self.claim(ref)])])
        self.assertEqual(len(self.acc.item_rows['o0','c0']['basis'][0]['physical_spans']),2)

    def test_nonclinical_explicit_qualification_can_use_only_object(self):
        from app.services.evidence_floor_service import qualify_item
        draft=self.row()['cells'];check=dict(assessed_basis_roles=['object_original'],scope_basis_roles=['object_original'])
        item,floor=qualify_item(draft,check,[dict(role='object_original',quote='原文')])
        self.assertEqual(item['conclusion_code'],'issue');self.assertEqual(floor['verdict'],'已核对依据')

    def test_genuine_window_role_run_and_hash_tampering_fatal(self):
        for mutation in ('run','role','hash'):
            a=self.make();w=self.registry.delivery_windows[self.object_ref];before=deepcopy(w)
            if mutation=='run':w['source']['general_run_id']='foreign'
            if mutation=='role':w['source']['source_role']='invented'
            if mutation=='hash':w['text']='x'*len(w['text'])
            with self.subTest(mutation=mutation),self.assertRaises(ItemIdentityError):a.append(dict(start_row=0,columns=COLUMNS,rows=[self.row()]))
            self.registry.delivery_windows[self.object_ref]=before

    def test_reference_owner_rechecks_exact_frozen_scope_not_text(self):
        authorize_source=real_authorize_source
        from app.services.document_version_scope_service import CanonicalDocumentScope
        exact=CanonicalDocumentScope('d','p','proj')
        receipt=SimpleNamespace(origin_run_id='run',registry_id=self.registry.registry_id,document_id='d',exact_evidence_scope=exact)
        scope=SimpleNamespace(canonical_scopes=[exact],approved_derived_scopes=[],seed_scopes=[])
        with patch.object(self.registry,'get',return_value=receipt),patch('app.services.document_retrieval_gateway.resolve_retrieval_scope',return_value=scope):
            source=self.registry.delivery_windows[self.guide_ref]['source']
            authorize_source(source,self.guide_ref,registry=self.registry,run_id='run',context=self.context,conn=None,delivery=self.delivery)
            scope.canonical_scopes=[CanonicalDocumentScope('d','p','replacement')]
            self.assertEqual(authorize_source(source,self.guide_ref,registry=self.registry,run_id='run',context=self.context,conn=None,delivery=self.delivery),
                'check_items_reference_access_or_content_changed')

    def test_new_trial_proof_partial_allowed_all_unchecked_and_forged_refused(self):
        from app.services import patient_record_publish_service as pub
        self.append([self.row()]);result=self.finish()
        v=deepcopy(self.version);v.update(skill_id='skill',input_schema=dict(fields=[dict(type='encounter')]))
        def prove(r):
            run=dict(run_id='run',skill_id='skill',skill_version_id='sv',status='success',run_purpose='studio_eval',
                skill_version_snapshot_json=json.dumps(dict(skill_id='skill',skill_version_id='sv',encounter_trial_content_hash='fp')),
                inputs_json=json.dumps({'synthetic':'input'}),output=r['output'],output_object_json=json.dumps(r['output_object']),trace_json=json.dumps({'agent_trace':r['trace']}))
            def fetch(c,sql,args):
                if 'FROM skill_versions' in sql:return v
                if 'FROM general_runs' in sql:return run
                if 'FROM llm_call_audit' in sql:return {'audit_call_id':'synthetic-proof-only'}
                self.fail(sql)
            with patch.object(pub,'fetch_one',side_effect=fetch),patch.object(pub,'version_fingerprint',return_value='fp'),patch('app.services.patient_record_run_context.start_run_context',return_value=(self.context,{},{})):
                return pub.trial_proof(None,'skill','sv','run')
        self.assertEqual(prove(result)[1]['skill_version_id'],'sv')
        bad=deepcopy(result);bad['trace'].pop('result_submission')
        with self.assertRaisesRegex(ValueError,'gate'):prove(bad)
        self.acc=self.make()
        with self.assertRaisesRegex(ValueError,'not_completed'):prove(self.finish())

    def test_new_artifact_rechecks_bound_and_supplement_acl(self):
        from app.services import run_artifact_service as art
        row = dict(run_id='run', user_id='actor', run_purpose='production_review')
        with patch('app.services.workspace_material_binding.saved_row', return_value=row) as trusted, \
                patch('app.services.table_review_service.read_access', return_value=(False, None)), \
                patch('app.services.batch_check_service.batch_parent_access', return_value=(False, None)), \
                patch('app.services.patient_record_run_access.bound_run_read_access', return_value=(True, 'access_denied')):
            with self.assertRaisesRegex(ValueError, 'ACCESS_DENIED'):
                art.ensure_run_read_access(None, run_id='run', user_id='actor', role='admin')
            trusted.assert_called_once_with(None, 'run')


    def test_fatal_failed_submission_persists_audit_without_valid_report(self):
        r=submit_result(dict(status='failed',output='',trace=dict(check_items_audit={'accepted_items':[]})),
            version=self.version,run_id='run',original_input={'synthetic':'input'})
        self.assertEqual(r['status'],'failed');self.assertFalse(r['patient_record_report_active']);self.assertNotIn('output_object',r)
        self.assertTrue(verify_submission(r,run_id='run',version_id='sv'))

    def test_xlsx_original_long_quote_is_split_losslessly(self):
        from app.services.table_review_export_service import workbook_bytes
        from openpyxl import load_workbook
        text='合成原文'*10000
        ref=self.window('object',text,source_kind='record');self.append([self.row(code='not_applicable',basis=[self.claim(ref)])])
        r=self.finish()['output_object'];book=load_workbook(BytesIO(workbook_bytes(r)))
        self.assertEqual(''.join(row[4].value for row in list(book['原文依据'].rows)[1:]),text)


class CheckItemsRuntimePG(unittest.TestCase):
    from tests.unit.test_bound_document_delivery import BoundDeliveryPG as _base
    setUpClass=classmethod(_base.setUpClass.__func__)
    tearDownClass=classmethod(_base.tearDownClass.__func__)
    connection=_base.connection;client=_base.client;upload=_base.upload;encounter=_base.encounter;readable=_base.readable
    setUp=_base.setUp;raw=_base.raw;launch=_base.launch;install_original=_base.install_original

    def run_items(self, final='complete', *, basis_correction=False):
        from tempfile import TemporaryDirectory
        from app.services import deep_agent_tool_runtime_service as runtime,general_task_service as tasks
        from app.services.patient_record_run_context import start_run_context
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from app.services.tool_runtime.registry import ToolDispatchResult
        self.enterContext(patch('app.services.skill_run_router_service._ensure_general_engine_enabled'))
        self.version['skill_config_json']=json.dumps({'record_reading_contract':MARKER})
        self.version['output_schema_json']=json.dumps(version(1)['output_schema'])
        with self.connection() as conn, TemporaryDirectory() as tmp:
            self.install_original(conn)
            run=self.launch(conn,False)
            conn.execute("UPDATE general_runs SET status='running',started_at=NOW() WHERE run_id=%s",(run,))
            context,_,_=start_run_context(conn,run)
            original_inputs=json.loads(conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(run,)).fetchone()['inputs_json'])
            real_build=runtime._build_tool_runtime_tool_set
            def build(**kwargs):
                tools=real_build(**kwargs)
                tools.executors['patient_record_medication_list']=lambda args:ToolDispatchResult(dict(ok=True,
                    **{k:context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
                    items=[dict(entry_id='o0',name='合成对象',source_role='order',sources=[])],total=1,next_cursor=None,status='complete'))
                return tools
            calls=[]
            def model(messages,tools,**kwargs):
                calls.append(deepcopy(messages))
                results=[json.loads(m['content']) for m in messages if m.get('role')=='tool']
                schemas={s['function']['name'] for s in tools or []}
                if not results:
                    self.assertIn('append_table_rows',schemas)
                    self.assertEqual(sum('病历报告宿主契约' in (m.get('content') or '') for m in messages),0)
                    name,args='read_skill_kb_section',dict(source_kind='record',page_no=1)
                elif len(results)==1:
                    src=results[0]['items'][0]
                    name,args='append_table_rows',dict(start_row=0,columns=COLUMNS,rows=[dict(cells=dict(object_id='o0',check_id='c0',
                        conclusion_code='not_applicable',conclusion='本检查不适用',reason='【不适用】合成对象不在本检查范围',recommendation=''),
                        basis=[dict(source_ref=src['source']['source_ref'],quote=src['text'])])])
                    if basis_correction: args['rows'][0]['basis']=[]
                else:
                    receipt=results[-1]
                    # Ack once: the existing ending branch must open submit-only closing.
                    if basis_correction and len(calls)>3 and receipt.get('correction_rows'):
                        self.assertEqual(schemas, {'append_table_rows'})
                        src=results[0]['items'][0]
                        name,args='append_table_rows',dict(start_row=receipt['next_start_row'],columns=COLUMNS,rows=[dict(
                            cells=dict(object_id='o0',check_id='c0',conclusion_code='not_applicable',conclusion='本检查不适用',
                                reason='【不适用】合成对象不在本检查范围',recommendation=''),
                            basis=[dict(source_ref=src['source']['source_ref'],quote=src['text'])])])
                        return dict(tool_calls=[dict(id='correct',type='function',function=dict(name=name,arguments=json.dumps(args)))])
                    if final=='exception':raise RuntimeError('synthetic interruption')
                    if final=='cancelled':conn.execute("UPDATE general_runs SET cancel_requested_at=NOW() WHERE run_id=%s",(run,))
                    if final=='identity':conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s",(context['version_id'],))
                    return dict(content='{"complete":true}' if final=='complete' else '{"complete":',finish_reason='stop' if final=='complete' else 'length')
                return dict(content='',tool_calls=[dict(id=f'call{len(results)}',type='function',function=dict(name=name,arguments=json.dumps(args,ensure_ascii=False)))])
            with patch.object(runtime,'_build_tool_runtime_tool_set',side_effect=build),patch.object(tasks,'_call_llm_with_tools',side_effect=model):
                result=runtime.run_tool_runtime_agent(run_id=run,system_prompt='合成检查',user_input='合成',evidence_input=original_inputs,bound_files=[],
                    agent_policy={'max_steps':20},version_meta=self.version,host_conn=conn,run_tool_context=RunToolContext.from_run(run_id=run,user_id=self.owner,encounter_context=context))
            self.assertEqual(result['status'],'cancelled' if final=='cancelled' else 'success',result.get('error'))
            report=result['output_object'];self.assertEqual(report['schema_version'],SCHEMA);self.assertEqual(report['completion']['model_submitted_pairs'],1)
            self.assertEqual(report['items'][0]['conclusion_code'],'not_applicable');self.assertTrue(result['patient_record_report_active'])
            if basis_correction:
                self.assertEqual(report['completion']['correction_counts']['object_original_basis_missing'],dict(offered=1,attempts=1,successes=1))
                self.assertTrue(any(s.get('tool')=='check_item_correction' and s.get('success') for s in result['trace']['steps']))
            self.assertTrue(verify_submission(result,run_id=run,version_id=self.version['skill_version_id'],original_input=original_inputs,check_input=True))
            if final=='cancelled':
                self.assertEqual(report['completion']['stop_reason'],'cancelled')
            else:
                self.assertEqual(len(result['artifacts']),1)
                conn.execute('UPDATE general_runs SET status=%s,output=%s,output_object_json=%s,trace_json=%s WHERE run_id=%s',
                    ('success',result['output'],json.dumps(report),json.dumps({'agent_trace':result['trace']}),run))
                from app.services.skill_run_router_service import get_skill_run_detail,SkillRunRouteError
                detail=get_skill_run_detail(conn,run_id=run,user_id=self.owner,role='member',department=None,is_department_head=False)
                self.assertEqual(detail['analysis_result']['patient_record_report_view']['items'],report['items'])
                conn.execute('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',('{}',run))
                with self.assertRaises(SkillRunRouteError):get_skill_run_detail(conn,run_id=run,user_id=self.owner,role='member',department=None,is_department_head=False)
                conn.execute('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',(json.dumps(original_inputs),run))
                changed=deepcopy(report);changed['items'][0]['reason']='篡改'
                conn.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s',(json.dumps(changed),run))
                with self.assertRaises(SkillRunRouteError):get_skill_run_detail(conn,run_id=run,user_id=self.owner,role='member',department=None,is_department_head=False)
            return result

    def test_real_loop_reads_appends_without_whole_report_and_exports(self):
        report=self.run_items()['output_object'];self.assertEqual(report['completion']['status'],'complete');self.assertIsNone(report['completion']['stop_reason'])

    def test_basis_correction_reuses_existing_record_ending_branch(self):
        self.run_items(basis_correction=True)

    def test_real_loop_truncation_and_interruption_keep_complete_item(self):
        for final in ('truncated','exception'):
            self.setUp()
            with self.subTest(final=final):
                report=self.run_items(final)['output_object'];self.assertEqual(report['completion']['status'],'complete');self.assertIsNotNone(report['completion']['stop_reason'])

    def test_real_identity_failure_stops_and_keeps_only_protected_audit(self):
        from app.services.general_agent_runtime_service import DeepAgentError
        with self.assertRaises(DeepAgentError) as raised:self.run_items('identity')
        error=raised.exception
        self.assertEqual(error.error_stage,'source_identity')
        self.assertEqual(error.partial_trace['source_identity_failure']['code'],'PATIENT_RECORD_VERSION_VOIDED')
        self.assertEqual(len(error.partial_trace['check_items_audit']['accepted_items']),1)

    def test_real_cancellation_preserves_items_and_cancelled_status(self):
        self.assertEqual(self.run_items('cancelled')['status'],'cancelled')
