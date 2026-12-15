from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from app.core.config import get_settings
from app.services import per_object_scope_service as service
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.tool_runtime.document_delivery import DocumentDelivery
from app.services.tool_loop_budget import ToolLoopBudget
from app.services.material_blocks.run_budget import CAL3_ESTIMATE, LEGACY_ESTIMATE, estimate_tokens
from app.services.record_per_object_fanout import aggregate
from app.services.check_items_contract import digest, MARKER


def fixture(n=21):
    registry=HostReceiptRegistry(request_id='r',scope=SCOPE_SKILL_KB,run_id='r');registry.windowed_delivery=True
    delivery=DocumentDelivery(registry,None,[])
    checks=[dict(check_id='c'+str(i),label='字段'+str(i),instruction='核对原文',assessed_basis_roles=['object_original','reference_original'],scope_basis_roles=['object_original']) for i in range(4)]
    objects=[];group=[];raw=[]
    for i in range(n):
        oid='o'+str(i);ref='ref'+str(i);text=f'家具类别，编号{i}。'
        source=dict(source_ref=ref,source_role='object',source_kind='record',general_run_id='r',page_no=1,unit_id='u'+str(i),start=0,end=len(text))
        registry.prepare_window(ref,start=0,end=len(text),text=text,source=source);registry.return_window(ref)
        objects.append(dict(object_id=oid,name='对象'+str(i),source_role='order',sources=[dict(page_no=1,unit_id='u'+str(i),char_start=0,char_end=len(text))]))
        group.append(dict(object_id=oid,rows=[dict(text=text,source=dict(source_ref=ref,start=0,end=len(text)))]))
        raw.append(dict(object_id=oid,decision='out_of_scope',scope_quote='家具排除',basis=[dict(source_ref=ref,quote=text)],reason='此对象属于家具类别'))
    snap=dict(schema_version='check_items_snapshot/v1',record_reading_contract=MARKER,object_collection='medication_entries',run_id='r',skill_version_id='v',encounter_ref=dict(encounter_id='e',version_id='ev'),object_generation={},expected_complete=True,object_ids=[o['object_id'] for o in objects],check_ids=[c['check_id'] for c in checks],objects=objects,checks=checks)
    from app.services.check_items_contract import freeze
    template=freeze(dict(object_collection='medication_entries',checks=checks),
        {o['object_id']:{k:v for k,v in o.items() if k!='object_id'} for o in objects},
        complete=True,generation={},context=dict(general_run_id='r',encounter_id='e',version_id='ev'),version_id='v')
    ri=SimpleNamespace(registry=registry,delivery=delivery,run_id='r',context={},conn=None)
    return ri,template,group,raw,dict(text='只纳入设备；家具排除')


class ScopeValidation(unittest.TestCase):
    def validate(self,n=21,mutate=None,sent=True):
        ri,snapshot,group,raw,scope=fixture(n)
        if mutate:mutate(raw,group,snapshot)
        if sent:ri.delivery.input_sent(service.messages(scope,group))
        with patch('app.services.check_items_contract.authorize_source',return_value=None):
            result=service.validate_decisions(raw,group,scope,ri,snapshot)
        return result,snapshot,ri

    def test_single_batch_full_exclusion_84_and_32_no_model_submissions(self):
        for n in (21,8):
            result,snapshot,_=self.validate(n)
            self.assertTrue(all(d['decision']=='out_of_scope' for d in result.values()))
            report=aggregate(snapshot,{}, {}, scope_decisions=result)['output_object']
            self.assertEqual(report['completion']['expected_pairs'],n*4)
            self.assertEqual(report['completion']['host_scope_pairs'],n*4)
            self.assertEqual(report['completion']['model_submitted_pairs'],0)
            self.assertEqual(report['completion']['assessed_pairs'],0)
            self.assertEqual(report['overall_verdict'],'本技能无范围内对象')
            self.assertEqual(report['object_execution']['called_objects'],0)

    def test_one_must_continue_among_many_excluded(self):
        result,_,_=self.validate(mutate=lambda r,g,s:r[10].update(decision='in_scope'))
        self.assertEqual(result['o10']['decision'],'in_scope')
        self.assertEqual(sum(d['decision']=='out_of_scope' for d in result.values()),20)

    def test_duplicate_missing_unknown_cross_object_and_invalid_quote(self):
        def mutate(r,g,s):
            r.append(deepcopy(r[0]));r.pop(1);r[1]['basis']=deepcopy(r[4]['basis'])
            r[2]['scope_quote']='伪造条款';r[3]['basis'][0]['quote']='伪造原文'
            r.append(dict(r[5],object_id='foreign'))
        result,_,_=self.validate(mutate=mutate)
        self.assertTrue(all(result['o'+str(i)]['decision']=='uncertain' for i in range(5)))
        self.assertEqual(result['o5']['decision'],'out_of_scope')

    def test_prepared_not_sent_never_excludes(self):
        result,_,_=self.validate(sent=False)
        self.assertTrue(all(d['decision']=='uncertain' for d in result.values()))

    def test_in_scope_with_invalid_original_quote_is_uncertain_and_continues(self):
        def invalid(r,g,s):
            r[0].update(decision='in_scope',scope_quote='不存在的用户条款')
        result,_,_=self.validate(mutate=invalid)
        self.assertEqual(result['o0']['decision'],'uncertain')

    def test_one_check_requiring_reference_continues_entire_object(self):
        result,_,_=self.validate(mutate=lambda r,g,s:s['checks'][2].update(scope_basis_roles=['object_original','reference_original']))
        self.assertTrue(all(d['decision']=='uncertain' for d in result.values()))

    def test_request_is_bounded_ordered_whole_objects_and_no_checks_history(self):
        ri,s,g,r,scope=fixture(21)
        b=ToolLoopBudget(SimpleNamespace());b.max_input=3000;b.max_output=16384
        groups,gaps=service.batches(scope,g,budget=b,kwargs={})
        self.assertFalse(gaps)
        self.assertEqual([o['object_id'] for batch in groups for o in batch],s['object_ids'])
        for batch in groups:
            payload=b.payload(service.messages(scope,batch),[service.TOOL],{})
            self.assertLessEqual(service.estimate_tokens(payload),3000)
            self.assertNotIn('checks',json.dumps(payload));self.assertNotIn('history',json.dumps(payload))
        b.max_input=1
        self.assertEqual(len(service.batches(scope,g,budget=b,kwargs={})[1]),21)

    def test_schema_only_format_repair_trigger(self):
        response=dict(tool_calls=[dict(function=dict(name='submit_object_scope',arguments='{"decisions":[]}'))])
        self.assertEqual(service.parse(response),[])
        with self.assertRaises(ValueError):service.parse(dict(tool_calls=[]))

    def test_scope_batches_follow_frozen_input_policy(self):
        _, _, objects, _, scope = fixture(2)
        cap = 8000
        for text, fitting_policy, splitting_policy in (
                ('0' * 4100, LEGACY_ESTIMATE, CAL3_ESTIMATE),
                ('a' * 7800, CAL3_ESTIMATE, LEGACY_ESTIMATE)):
            for obj in objects:
                row = obj['rows'][0]
                row.update(text=text, source={**row['source'], 'end': len(text)})
            for policy, count in ((fitting_policy, 1), (splitting_policy, 2)):
                with self.subTest(policy=policy, expected_batches=count):
                    budget = ToolLoopBudget(get_settings())
                    budget.estimate_policy = policy
                    budget.frozen_limits = dict(model_name='qwen3.6-35b-a3b')
                    budget.max_input = cap
                    full = budget.payload(service.messages(scope, objects, 'scope_submission_shape'),
                                          [service.TOOL], {})
                    self.assertEqual(estimate_tokens(full, policy) <= cap, count == 1)
                    groups, gaps = service.batches(scope, objects, budget=budget, kwargs={})
                    self.assertFalse(gaps)
                    self.assertEqual(len(groups), count)
                    self.assertEqual([obj for group in groups for obj in group], objects)
                    for group in groups:
                        budget.admit(budget.payload(service.messages(scope, group, 'scope_submission_shape'),
                                                    [service.TOOL], {}))


    def test_original_rows_unreliable_offsets_ocr_and_truncation_continue(self):
        from app.services.tool_runtime.registry import ToolDispatchResult
        for bad in ('missing_offsets','ocr','truncated','wrong_row','structure_defect','low_quality','whole_page'):
            src=dict(page_no=1,unit_id='u',char_start=0,char_end=4)
            item=dict(text='真实原文',source=dict(source_ref='ref',start=0,end=4,citation_eligible=True),table_rows=[])
            if bad=='missing_offsets':src.pop('char_start')
            if bad=='ocr':item['source']['recognition']='ocr'
            if bad=='truncated':item['source']['end']=2;item['text']='真实'
            if bad=='wrong_row':src['row_no']=2;item['table_rows']=[dict(row_no=1,start=0,end=4)]
            if bad=='structure_defect':item['structure_defect']='incomplete'
            if bad=='low_quality':item['source']['quality']=dict(page_grade='较差')
            if bad=='whole_page':src['unit_id']='1:page_text:0'
            ri=SimpleNamespace(conn=None,cancelled=lambda:False,loop_budget=ToolLoopBudget(SimpleNamespace()),
                delivery=SimpleNamespace(expected={'o':dict(sources=[src])}),
                dispatch=lambda *a:ToolDispatchResult(dict(items=[item])),returned=lambda *a:None)
            rows,gaps=service.original_rows(ri,dict(object_ids=['o']),lambda:None)
            self.assertEqual(rows,[],bad);self.assertEqual(gaps['o']['decision'],'uncertain',bad)

    def test_only_actual_table_header_and_reliable_subspans_are_sent(self):
        from app.services.tool_runtime.registry import ToolDispatchResult
        text='表前说明\n品名 类别\n对象 原文'
        start=text.index('对象')
        item=dict(text=text,source=dict(source_ref='ref',start=0,end=len(text),quality=dict(page_grade='较可靠')),
            table_rows=[dict(row_no=1,start=start,end=len(text))],table_header='',
            usage_restrictions=['仅定位到页：坐标缺失、越界、无法换算或页号映射异常'])
        ri=SimpleNamespace(conn=None,cancelled=lambda:False,loop_budget=ToolLoopBudget(SimpleNamespace()),
            delivery=SimpleNamespace(expected={'o':dict(sources=[dict(page_no=1,unit_id='u',row_no=1)])}),
            dispatch=lambda *a:ToolDispatchResult(dict(items=[item])),returned=lambda *a:None)
        rows,gaps=service.original_rows(ri,dict(object_ids=['o']),lambda:None)
        self.assertFalse(gaps);self.assertEqual([r['text'] for r in rows[0]['rows']],['对象 原文'])
        item.update(text='品名 类别\n对象 原文',table_header='品名 类别')
        item['source']['end']=len(item['text']);item['table_rows'][0]['start']=len('品名 类别\n');item['table_rows'][0]['end']=len(item['text'])
        rows,gaps=service.original_rows(ri,dict(object_ids=['o']),lambda:None)
        self.assertEqual([r['text'] for r in rows[0]['rows']],['对象 原文','品名 类别'])
        # A missing PDF rectangle does not make an exact text subspan unreliable.
        ri.delivery.expected['o']['sources']=[dict(page_no=1,unit_id='1:page_text:0',char_start=3,char_end=5)]
        item.update(text='前缀 对象 后缀',table_rows=[],table_header='');item['source']['end']=len(item['text'])
        rows,gaps=service.original_rows(ri,dict(object_ids=['o']),lambda:None)
        self.assertFalse(gaps);self.assertEqual(rows[0]['rows'][0]['text'],'对象')

    def test_batch_swapped_ref_and_header_only_never_excludes(self):
        def swap(r,g,s):
            g[0]['rows'][0]['header']=True
            r[1]['basis'][0]['source_ref']='ref20'
        result,_,_=self.validate(mutate=swap)
        self.assertEqual(result['o0']['decision'],'uncertain')
        self.assertEqual(result['o1']['decision'],'uncertain')

    def test_batch_common_seal_binds_input_attempt_decisions_and_delivery(self):
        ri,snapshot,group,raw,scope=fixture(1)
        ri.delivery.input_sent(service.messages(scope,group))
        with patch('app.services.check_items_contract.authorize_source',return_value=None):
            qualified=service.validate_decisions(raw,group,scope,ri,snapshot)
        resource=dict(scope=dict(skill_version_id='v'),coverage_hash=snapshot['snapshot_hash'],objects=group)
        item=dict(parent_run_id='r',item_key='scope-0',attempt=1,frozen_input_json=json.dumps(resource))
        saved=service.seal_batch(item,resource,raw,qualified,ri.registry.export_delivery_windows(),None)
        item['result_json']=json.dumps(saved)
        self.assertEqual(service.saved_batch(item),saved)
        for mutation in ('decision','delivery','group','attempt'):
            changed=deepcopy(item);body=json.loads(changed['result_json'])
            if mutation=='decision':body['submission']['output_object']['decisions'][0]['decision']='in_scope'
            if mutation=='delivery':body['delivery']['windows'][0]['text']='篡改'
            if mutation=='group':
                f=json.loads(changed['frozen_input_json']);f['objects'][0]['rows'][0]['text']='篡改';changed['frozen_input_json']=json.dumps(f)
            if mutation=='attempt':changed['attempt']=2
            changed['result_json']=json.dumps(body)
            with self.assertRaisesRegex(ValueError,'object_scope_batch_seal_invalid'):
                service.saved_batch(changed)

    def test_recovery_only_downgrades_never_upgrades_to_exclusion(self):
        ri,snapshot,group,raw,scope=fixture(3)
        raw[2]['decision']='in_scope'
        ri.delivery.input_sent(service.messages(scope,group))
        with patch('app.services.check_items_contract.authorize_source',return_value=None):
            qualified=service.validate_decisions(raw,group,scope,ri,snapshot)
            qualified['o0']=service.uncertain('o0','original_gate_failed')
            saved=dict(submission=dict(output_object=dict(decisions=raw,qualified_decisions=qualified)))
            restored=service.restore_decisions(saved,group,scope,ri,snapshot)
            self.assertEqual(restored['o0']['decision'],'uncertain')
            self.assertEqual(restored['o1']['decision'],'out_of_scope')
            for window in ri.registry.delivery_windows.values():
                window['actually_sent']=False
                window['sent_ranges']=[]
            restored=service.restore_decisions(saved,group,scope,ri,snapshot)
            self.assertTrue(all(d['decision']=='uncertain' for d in restored.values()))
