"""Synthetic local originals on the ordinary item loop, never packet mode."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib, json, unittest
from app.services.check_items_contract import declaration
from tests.unit import test_table_check_items as table_tests
version=table_tests.version

TEXT='测试用本院规则：同类药物不得重复使用。'
def local_version(allow=False):
    v=version();v.update(runtime_mode='deep_agent',execution_protocol='tool_runtime_v1',logic_notes=TEXT)
    v['skill_config']['local_rules']=[dict(rule_id='test_rule',label='测试本院规则',text=TEXT,check_ids=['c0'],
        source_locator=dict(path='logic_notes',start=0,end=len(TEXT),text_hash=hashlib.sha256(TEXT.encode()).hexdigest()))]
    check=v['output_schema']['result_contract']['checks'][0]
    check['no_concern_basis_roles']=['object_original','reference_original']
    if allow:check['no_concern_allows_local_rule']=True
    return v

class LocalRules(unittest.TestCase):
    def setup_loop(self,allow=False,sent=True):
        from app.services.skill_rule_basis_service import deliver_rule_windows
        t=table_tests.TableItems();t.setUp();t.version=local_version(allow)
        t.acc.item_contract=declaration(t.version)
        t.acc.item_snapshot['checks']=deepcopy(t.acc.item_contract['checks'])
        from app.services.check_items_contract import digest
        t.acc.item_snapshot['snapshot_hash']=digest({k:v for k,v in t.acc.item_snapshot.items() if k!='snapshot_hash'})
        msg=deliver_rule_windows(t.acc,t.version)
        if sent:t.budget.input_sent([msg])
        ref=next(ref for ref,w in t.registry.delivery_windows.items() if w['source']['source_kind']=='skill_rule')
        return t,ref,msg

    def test_issue_local_rule_only_normative_basis(self):
        t,ref,_=self.setup_loop();t.append([t.row(code='issue',basis=[t.claim(),t.claim(ref)])])
        i=t.finish()['output_object']['items'][0]
        self.assertEqual(i['conclusion_code'],'issue');self.assertEqual(i['basis_status']['local_rule_original'],'verified')

    def test_no_concern_strict_default_and_explicit_opt_in(self):
        for allow,expected in ((False,'manual_required'),(True,'no_concern')):
            with self.subTest(allow=allow):
                t,ref,_=self.setup_loop(allow);t.append([t.row(basis=[t.claim(),t.claim(ref)])])
                self.assertEqual(t.finish()['output_object']['items'][0]['conclusion_code'],expected)

    def test_not_sent_and_rewritten_rule_rejected(self):
        for sent,quote in ((False,TEXT),(True,TEXT.replace('不得','可以'))):
            with self.subTest(sent=sent):
                t,ref,_=self.setup_loop(sent=sent)
                t.append([t.row(code='issue',basis=[t.claim(),dict(source_ref=ref,quote=quote)])])
                i=t.finish()['output_object']['items'][0]
                self.assertEqual(i['conclusion_code'],'manual_required');self.assertIn('citation_rejected',i['gap_reasons'])

    def test_rule_cannot_replace_object_or_apply_to_other_check(self):
        t,ref,_=self.setup_loop();t.append([t.row(code='issue',basis=[t.claim(ref)]),t.row('c1','issue',basis=[t.claim(),t.claim(ref)])])
        a,b=t.finish()['output_object']['items'][:2]
        self.assertIn('object_original_basis_missing',a['gap_reasons']);self.assertIn('citation_rejected',b['gap_reasons'])

    def test_declaration_source_and_associations_rejected(self):
        from app.services.skill_rule_basis_service import validate_rule_declaration
        for change in ('text','path','ids','duplicate','bool','without_rules'):
            v=local_version(True)
            if change=='text':v['logic_notes']='模型建议，不是批准条文'
            if change=='path':v['skill_config']['local_rules'][0]['source_locator']['path']='system_prompt'
            if change=='ids':v['skill_config']['local_rules'][0]['check_ids']=['unknown']
            if change=='duplicate':v['skill_config']['local_rules']*=2
            if change=='bool':v['output_schema']['result_contract']['checks'][0]['no_concern_allows_local_rule']='true'
            if change=='without_rules':v['skill_config'].pop('local_rules')
            with self.subTest(change=change),self.assertRaises(ValueError):validate_rule_declaration(v)

    def test_old_declaration_and_qualification_identical(self):
        from app.services.evidence_floor_service import qualify_item
        v=version();old=declaration(v)
        empty=deepcopy(v);empty['skill_config']['local_rules']=[]
        self.assertEqual(json.dumps(declaration(empty),sort_keys=True),json.dumps(old,sort_keys=True))
        t=table_tests.TableItems();t.setUp();draft=t.row()['cells']
        check=old['checks'][0];basis=[dict(role='object_original',quote='合成原文')]
        a=qualify_item(draft,check,basis);b=qualify_item(draft,declaration(empty)['checks'][0],basis)
        self.assertEqual(json.dumps(a,sort_keys=True),json.dumps(b,sort_keys=True))
        self.assertNotIn('local_rule_original',a[0]['basis_status'])

    def test_untrusted_internal_policy_field_cannot_enable_rules(self):
        v=version();v['output_schema']['result_contract']['checks'][0]['_local_rule_ids']=['forged']
        self.assertNotIn('_local_rule_ids',declaration(v)['checks'][0])

    def test_rule_transport_prefix_cannot_authorize_unsent_tail(self):
        t,ref,msg=self.setup_loop(sent=False)
        payload=json.loads(msg['content']);payload['local_rule_originals'][0]['text']=TEXT[:5]
        t.budget.input_sent([dict(role='user',content=json.dumps(payload))])
        t.append([t.row(code='issue',basis=[t.claim(),t.claim(ref)])])
        self.assertIn('quote_not_actually_sent',[r['code'] for r in t.finish()['output_object']['items'][0]['rejected_citations']])

    def test_rule_has_no_pdf_page_and_fake_page_rejected(self):
        t,ref,_=self.setup_loop();claim=dict(t.claim(ref),page_no=1)
        t.append([t.row(code='issue',basis=[t.claim(),claim])])
        self.assertIn('source_page_mismatch',[r['code'] for r in t.finish()['output_object']['items'][0]['rejected_citations']])
        self.assertNotIn('page_no',t.registry.delivery_windows[ref]['source'])

    def test_frozen_rule_identity_and_restore(self):
        from app.services.check_items_contract import authorize_source, ItemIdentityError
        from app.services.skill_rule_basis_service import restore_rule_snapshot
        from app.services.knowledge_source_projection_service import HostReceiptRegistry,SCOPE_SKILL_KB
        t,ref,_=self.setup_loop();saved=t.registry.export_delivery_windows()
        registry=HostReceiptRegistry(request_id='run',scope=SCOPE_SKILL_KB,run_id='run');registry.windowed_delivery=True
        registry.restore_delivery_windows(saved);restore_rule_snapshot(registry,t.acc.item_snapshot['local_rule_snapshot'])
        source=registry.delivery_windows[ref]['source']
        self.assertIsNone(authorize_source(source,ref,registry=registry,run_id='run',context={},conn=None,delivery=None))
        source['skill_version_id']='other'
        with self.assertRaisesRegex(ItemIdentityError,'local_rule_source_identity_invalid'):
            authorize_source(source,ref,registry=registry,run_id='run',context={},conn=None,delivery=None)

    def test_rule_numeric_threshold_does_not_prove_patient_duration(self):
        from app.services.check_items_contract import literal_gaps
        original='本院规定：不得超过3天。'
        basis=[dict(role='object_original',quote='合成药A每日一次'),dict(role='local_rule_original',quote='3天',excerpt=original)]
        draft=dict(conclusion='患者已使用3天',reason='【问题提示】已使用3天',recommendation='请药师核对')
        self.assertTrue(literal_gaps(draft,basis))
        draft.update(conclusion='需核查',reason='【问题提示】本院规定：不得超过3天。')
        self.assertFalse(literal_gaps(draft,basis))
        short=[basis[0],dict(role='local_rule_original',quote='3天',excerpt='3天')]
        draft.update(conclusion='患者已使用3天',reason='【问题提示】患者已使用3天')
        self.assertTrue(literal_gaps(draft,short))
        draft.update(conclusion='需核查',reason='【问题提示】本院规则原文：3天，患者已使用3天')
        self.assertTrue(literal_gaps(draft,short))
        draft.update(reason='【问题提示】本院规则原文：3天')
        self.assertFalse(literal_gaps(draft,short))

    def test_version_and_authoring_fingerprints_change_with_text_and_flag(self):
        from app.services.patient_record_publish_service import version_fingerprint
        from app.services.general_authoring_session_service import snapshot_hash
        from app.services.skill_brief import coverage_for
        from unittest.mock import patch
        v=local_version();row=dict(v,skill_config_json=json.dumps(v['skill_config']),output_schema_json=json.dumps(v['output_schema']))
        with patch('app.services.skill_service._refresh_launch_contract_for_publish',return_value={}):
            before=version_fingerprint(row)
            changed=deepcopy(row);changed['skill_config_json']=json.dumps(dict(v['skill_config'],local_rules=[dict(v['skill_config']['local_rules'][0],text=TEXT+'更改')]))
            self.assertNotEqual(before,version_fingerprint(changed))
            changed=deepcopy(row);changed['logic_notes']=TEXT+'更改'
            self.assertNotEqual(before,version_fingerprint(changed))
            changed=deepcopy(row);out=deepcopy(v['output_schema']);out['result_contract']['checks'][0]['no_concern_allows_local_rule']=True;changed['output_schema_json']=json.dumps(out)
            self.assertNotEqual(before,version_fingerprint(changed))
        a=dict(skill_spec=dict(local_rules=v['skill_config']['local_rules'],output_schema=v['output_schema']))
        b=deepcopy(a);b['skill_spec']['local_rules'][0]['text']+='更改'
        self.assertNotEqual(snapshot_hash(a),snapshot_hash(b))

    def test_changed_rule_rejects_saved_trial_proof(self):
        from app.services import patient_record_publish_service as gate
        from unittest.mock import patch
        v=local_version();v.update(skill_id='s',skill_version_id='v',
            skill_config_json=json.dumps(v['skill_config']),output_schema_json=json.dumps(v['output_schema']))
        with patch('app.services.skill_service._refresh_launch_contract_for_publish',return_value={}):
            old_hash=gate.version_fingerprint(v)
            changed=deepcopy(v);new_text=TEXT+'仅测试修改。';changed['logic_notes']=new_text
            rule=changed['skill_config']['local_rules'][0];rule['text']=new_text
            rule['source_locator'].update(end=len(new_text),text_hash=hashlib.sha256(new_text.encode()).hexdigest())
            changed['skill_config_json']=json.dumps(changed['skill_config'])
            from app.services.skill_rule_basis_service import validate_rule_declaration
            validate_rule_declaration(changed)
            run=dict(run_purpose='studio_eval',skill_id='s',skill_version_id='v',
                skill_version_snapshot_json=json.dumps(dict(skill_id='s',skill_version_id='v',encounter_trial_content_hash=old_hash)))
            with patch.object(gate,'has_encounter_input',return_value=True),patch.object(gate,'fetch_one',side_effect=[changed,run]):
                with self.assertRaisesRegex(ValueError,'encounter_trial_version_changed'):
                    gate.trial_proof(None,'s','v','r')

    def test_report_export_roles_rule_id_version_and_empty_page(self):
        from app.services.table_review_export_service import check_items_workbook_bytes
        from io import BytesIO
        from openpyxl import load_workbook
        t,ref,_=self.setup_loop(True);t.append([t.row(code='issue',basis=[t.claim(),t.claim(ref)])])
        result=t.finish();self.assertIn('本院规则原文：test_rule · 技能版本 sv',result['output'])
        book=load_workbook(BytesIO(check_items_workbook_bytes(result['output_object'])))
        rows=list(book['原文依据'].values);rule=next(r for r in rows if r[3]=='本院规则原文')
        self.assertEqual(rule[12:14],('test_rule','sv'));self.assertIsNone(rule[5]);self.assertIsNone(rule[10])
        self.assertEqual(rows[1][3],'对象原文')
        self.assertEqual(list(book['逐项明细'].values)[0][-1],'本院规则依据')

    def test_save_and_publish_validation_share_original_owner(self):
        from app.services.runtime_capability_catalog_service import normalize_runtime_declarations
        from app.services.skill_normalizer.publish_gate import assert_child_completion_contract
        from unittest.mock import patch
        v=local_version();bad=deepcopy(v);bad['logic_notes']='其他文字'
        for x in (v,bad):
            args=dict(input_schema={},output_schema=x['output_schema'],runtime_mode=x['runtime_mode'],execution_protocol=x['execution_protocol'],
                tools=['search_skill_kb','read_skill_kb_section'],evidence_required=True,skill_config=x['skill_config'],logic_notes=x['logic_notes'])
            if x is bad:
                with self.assertRaisesRegex(ValueError,'local_rule_source_mismatch'):normalize_runtime_declarations(**args)
                with self.assertRaisesRegex(ValueError,'local_rule_source_mismatch'):assert_child_completion_contract(None,x)
            else:
                normalize_runtime_declarations(**args)
                with patch('app.services.patient_record_publish_service.assert_encounter_publish_ready'):
                    assert_child_completion_contract(None,x)


    def test_pending_packet_rules_do_not_enable_current_loop_policy(self):
        v=local_version();v['skill_config']['packet_execution']=dict(mode='per_check_packet/v1',packet_spec_version=1)
        from app.services.skill_rule_basis_service import validate_rule_declaration
        c=declaration(v)
        self.assertNotIn('local_rules',c);self.assertTrue(all('_local_rule_ids' not in x for x in c['checks']))
        self.assertEqual(validate_rule_declaration(v),[])


class LocalRulesRuntimePG(unittest.TestCase):
    setUpClass=classmethod(table_tests.pg_fixture.GenericTablePG.setUpClass.__func__)
    tearDownClass=classmethod(table_tests.pg_fixture.GenericTablePG.tearDownClass.__func__)
    connection=table_tests.pg_fixture.GenericTablePG.connection
    setUp=table_tests.pg_fixture.GenericTablePG.setUp

    def test_first_request_rule_windows_shared_accumulator_and_sealed_report(self):
        from dataclasses import replace
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from app.core.config import get_settings
        from app.services import deep_agent_tool_runtime_service as runtime
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from app.services.common_result_exit_service import verify_submission
        from app.services.check_items_contract import COLUMNS
        import uuid
        v=local_version(True);v.update(skill_id=self.sid,skill_version_id=self.sid,
            tool_runtime_tools_json=json.dumps(dict(enabled_tools=['search_skill_kb','read_skill_kb_section'])))
        rid=uuid.uuid4().hex;calls=[]
        with self.connection() as conn,TemporaryDirectory() as tmp:
            conn.execute("INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,inputs_json,created_at) VALUES(%s,%s,%s,%s,'合成输入','running','{}','test')",(rid,self.sid,self.sid,self.user));conn.commit()
            def model(messages,tools,**kwargs):
                calls.append(deepcopy(messages))
                self.assertEqual(len(calls),1)
                local=json.loads(messages[1]['content'])['local_rule_originals'][0]
                packet=next(json.loads(m['content']) for m in messages if 'table_originals' in m.get('content',''))
                original=packet['table_originals'][0];oid=packet['coverage_snapshot']['object_ids'][0]
                rows=[]
                for c in ('c0','c1','c2'):
                    rows.append(dict(cells=dict(object_id=oid,check_id=c,conclusion_code='issue' if c=='c0' else 'no_concern',conclusion='合成结论',
                        reason='【问题提示】按测试条文核对' if c=='c0' else '【未见可疑】按对象原文核对',recommendation='请药师核对'),
                        basis=[dict(source_ref=original['source']['source_ref'],quote=original['text'])]+([dict(source_ref=local['source']['source_ref'],quote=local['text'])] if c=='c0' else [])))
                return dict(tool_calls=[dict(id='append',type='function',function=dict(name='append_table_rows',arguments=json.dumps(dict(start_row=0,columns=COLUMNS,rows=rows))))])
            cfg=replace(get_settings(),storage_root=Path(tmp),sandbox_staged_dir=Path(tmp))
            with patch.object(runtime,'get_settings',return_value=cfg),patch.object(runtime,'stage_input_files',return_value=Path(tmp)),patch.object(runtime,'cleanup_staged_dir'), \
                patch('app.services.sandbox_backend_adapter.resolve_effective_backend',return_value='none'), \
                patch('app.services.sandbox_build_service.get_active_packages_for_prompt',return_value={'python':[],'npm':[]}), \
                patch('app.services.general_task_service._call_llm_with_tools',side_effect=model), \
                patch('app.services.general_agent_runtime_service._get_artifacts_dir',return_value=Path(tmp)/'artifacts'):
                result=runtime.run_tool_runtime_agent(run_id=rid,system_prompt='合成要求',user_input='合成药：10mg',evidence_input={},
                    bound_files=[],agent_policy=dict(allow_code_execution=False,max_steps=4),version_meta=v,host_conn=conn,
                    run_tool_context=RunToolContext.from_run(run_id=rid,user_id=self.user,is_admin=False))
            self.assertEqual(result['status'],'success');self.assertTrue(verify_submission(result,run_id=rid,version_id=self.sid,original_input={},check_input=True))
            report=result['output_object'];self.assertEqual(report['items'][0]['conclusion_code'],'issue')
            self.assertEqual(report['completion']['resolved_pairs'],3)
            windows=result['trace']['document_delivery_snapshot']['windows']
            rule=next(w for w in windows if w['source']['source_kind']=='skill_rule')
            self.assertTrue(rule['actually_sent']);self.assertEqual(rule['sent_ranges'],[[0,len(TEXT)]])
            self.assertNotIn('page_no',rule['source'])
