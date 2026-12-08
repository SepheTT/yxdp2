"""L1-L4 offline contracts: shared tool executors, fake model dispatch only."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from unittest.mock import patch, Mock, MagicMock
from types import SimpleNamespace
import httpx
from fastapi import HTTPException
from app.services.material_blocks.registry import BLOCKS
from app.services.material_blocks.contracts import validate_plan
from app.services.material_blocks.assembly import Preparation, DeliverySet
from app.services.material_blocks.run_budget import RunBudget, BudgetExceeded, ACTIVE, budget_scope
from app.services.material_blocks.runtime import run_record_agent
from app.services import patient_record_result_contract as gate
from app.services.patient_record_output_budget import size, paginate
from app.services.tool_runtime.registry import ToolDispatchResult, RuntimeToolSet
from tests.unit import test_patient_record_result_contract as contract
from tests.unit import test_patient_record_tool_catalog as base
from tests.unit.test_patient_record_medication_tool import fixture as medications
from app.services import patient_record_medication_tool as med, patient_record_tools as old
from app.services.tool_runtime import patient_record_tool_catalog as catalog

INPUT = {'fields':[{'key':'encounter','type':'encounter','required':True}, {'key':'focus_scope','type':'string'}]}


def declaration(block, params=None, key=None, **kw):
    return dict(key=key or block.split('.')[-1],block=block,version=1,params=params or {},**kw)


def plan(blocks=None, **kw):
    return dict(schema_version='material_plan_v1',blocks=blocks or [declaration('record.medications')],**kw)


class DeclarationTests(unittest.TestCase):
    def test_positive_dependency_input_and_smaller_limits(self):
        value=plan([declaration('record.medications'),declaration('knowledge.topic_search',
            {'queries':['用药'], 'drug_names_ref':{'material_ref':'medications.drug_names'},
             'focus_ref':{'input_ref':'focus_scope'}})],limits={'max_prompt_tokens':10000})
        saved=validate_plan(value,INPUT)
        self.assertEqual(saved['limits']['max_prompt_tokens'],10000)
        self.assertEqual(saved['ledger_mode'],'medication_entries')
        self.assertEqual(validate_plan(plan([declaration('record.basics')]),INPUT)['ledger_mode'],'not_applicable')

    def test_unknown_input_budget_cycles_profiles_and_identity_fail_closed(self):
        values=[plan([declaration('invented')]),plan([declaration('record.basics',{'user_id':'admin'})]),
            plan([declaration('record.basics',max_chars=6001)]),plan(limits={'max_prompt_tokens':2000001}),
            plan([declaration('record.basics',{'names':{'input_ref':'focus_scope'}})]),
            plan([declaration('record.key_labs',{'profile':'imagined'})]),
            plan([declaration('knowledge.topic_search',{'queries':['x'],'drug_names_ref':{'material_ref':'later.drug_names'}}),
                declaration('record.medications',key='later')]),plan(ledger_mode='not_applicable')]
        for value in values:
            with self.subTest(value=value),self.assertRaises(ValueError):validate_plan(value,INPUT)
        with self.assertRaises(ValueError):validate_plan(plan(),{'fields':[{'key':'x','type':'string'}]})
        with self.assertRaises(ValueError):validate_plan(plan(),INPUT,runtime_mode='workflow')

    @patch('app.services.runtime_capability_catalog_service.get_settings')
    def test_catalog_generated_and_save_validation_uses_same_definition(self, settings):
        from dataclasses import replace
        from app.core.config import get_settings
        settings.return_value = replace(get_settings(), feature_general_engine=True,
                                        deep_agent_tool_runtime_enabled=True)
        from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog, normalize_runtime_declarations
        from app.services.skill_config_service import normalize_skill_config
        value=build_runtime_capability_catalog(role='admin')
        self.assertEqual({b['id'] for b in value['material_blocks']},set(BLOCKS))
        for item in value['material_blocks']:
            self.assertEqual(item['max_chars'],BLOCKS[item['id']].max_chars)
            for field in ('description','when_to_use','when_not_to_use','example','evidence_boundary','acceptance'):self.assertTrue(item[field])
            # Admin/dev trial now exposes every implemented material block;
            # acceptance is a separate state, not an availability ban.
            self.assertTrue(callable(BLOCKS[item['id']].executor));self.assertTrue(item['available'])
            self.assertIn(item['catalog_status'], ('trial', 'accepted'))
        config=normalize_skill_config('general',{'material_plan':plan()})
        result=normalize_runtime_declarations(input_schema=INPUT,output_schema={},runtime_mode='deep_agent',
            execution_protocol='tool_runtime_v1',tools=[],evidence_required=True,material_plan=config['material_plan'])
        self.assertIn('patient_record_read_original',result['enabled_tools'])
        self.assertIn('patient_record_medication_list',result['enabled_tools'])


class AssemblyTests(base.CatalogTests):
    def setUp(self):
        super().setUp()
        self.delivery=DeliverySet(self.ctx);self.budget=RunBudget()
        self.preparation=Preparation(lambda name,args:catalog.execute_general_tool(None,'run',name,args),self.budget,self.delivery)
        text='年龄40岁；性别女；体重60kg；过敏未记录；疑似诊断；计划手术；肌酐3.7mg/dL。'
        self.stack.enter_context(patch.object(old.access,'page_content',return_value={
            'page':{'status':'success','quality_grade':'needs_review'},'units':[{'page_no':1,'unit_id':uid,'full_text':text} for uid in ('unit','1:blocks:0')]}))
        self.stack.enter_context(patch.object(med,'load_list',return_value=medications()))
        def facts(conn,version,run,category,**kw):
            names={'basic_info':['年龄','性别','体重'],'diagnosis':['疑似诊断'],'procedure':['计划手术'],'lab_result':['肌酐','钾']}
            items=[dict(occurrence_id=category+str(i),quality='needs_review',fields={'name':name,
                'value':'40','result':'3.7','unit':'mg/dL','assertion':'疑似/计划','reference_range':'0-1'},
                sources=[dict(version_id='v',parse_run_id='p',unit_id='unit',page_no=1,excerpt=text)]) for i,name in enumerate(names[category])]
            return {'items':items,'total':len(items)}
        self.stack.enter_context(patch.object(old.facts,'list_facts',side_effect=facts))

    def test_seven_blocks_full_json_budgets_gaps_and_original_linkage(self):
        for name,block in BLOCKS.items():
            if block.kind=='computation':continue  # annotates other blocks; tested on its own
            if name=='knowledge.topic_search':
                prep=Preparation(lambda *a:{'ok':True,'results':[{'content':'指南','source_ref':'kb','page_no':1,'title':'指南'}]},RunBudget(),self.delivery)
                params={'queries':['药物']}
            else:
                prep=self.preparation
                params={'pages':[1]} if name.endswith('original_pages') else {'terms':['肌酐']} if name.endswith('key_labs') else {}
            material=block.executor(prep,block,params,block.max_chars)
            if name != 'record.medications': self.assertLessEqual(size(material),block.max_chars)
            self.assertIn('gaps',material)
            self.assertEqual(material['coverage']['expected_count'],material['coverage']['delivered_count']+material['coverage']['pending_count'])
            self.assertTrue(material['items'])
            if name=='record.basics':self.assertIn('过敏',str(material['gaps']))
            if name=='record.key_labs':
                # Listed terms set priority, they do not exclude other results.
                self.assertEqual([i['fields']['name'] for i in material['items']],['肌酐','钾'])
            if name.startswith('record.'):
                self.assertTrue(material['source_refs']);self.assertFalse(self.delivery.ranges)
                for item in material['items']:
                    if 'record_refs' in item:self.assertTrue(item['record_refs']);self.assertTrue(material['originals'])

    def test_fragment_reassembly_bounded_reads_and_dedup(self):
        item={'fact_id':'f','fields':{'name':'x','value':'💊'*20000}}
        def dispatch(name,args):return paginate(name,[item],{},args.get('cursor',0),50)
        prep=Preparation(dispatch,RunBudget(),self.delivery)
        self.assertEqual(list(prep.rows('patient_record_list_records',{}))[0][0],item)
        with self.assertRaises(BudgetExceeded):list(Preparation(dispatch,RunBudget({'max_prefetch_responses':1}),self.delivery).rows('patient_record_list_records',{}))
        first=self.preparation.original({'page_no':1,'unit_id':'unit'});before=self.budget.responses
        self.assertEqual(self.preparation.original({'page_no':1,'unit_id':'unit'}),first);self.assertEqual(self.budget.responses,before)

    def test_expected_medications_never_shrinks_to_visible_budget(self):
        block=BLOCKS['record.medications']
        material=block.executor(self.preparation,block,{},1000)
        self.assertEqual(len(self.delivery.expected),2)
        self.assertEqual({i['entry_id'] for i in material['items']},set(self.delivery.expected))
        self.assertTrue(material['originals'])
        self.assertTrue(all(i.get('record_refs') for i in material['items']))

    def test_record_centre_ids_with_colons_become_gate_safe_fact_ids(self):
        import re
        listed=old.facts.list_facts.side_effect
        def facts(*a,**kw):
            result=listed(*a,**kw)
            for i,item in enumerate(result['items']):item['occurrence_id']=f'{i}:{i+5}'
            return result
        with patch.object(old.facts,'list_facts',side_effect=facts):
            block=BLOCKS['record.diagnoses'];material=block.executor(self.preparation,block,{},block.max_chars)
        ids=[item['fact_id'] for item in material['items']]
        self.assertTrue(ids);self.assertEqual(len(ids),len(set(ids)))
        # The report gate only accepts [\w-] fact ids, and the model copies them verbatim.
        self.assertTrue(all(re.fullmatch(r'[\w-]+',i) for i in ids),ids)

    def test_labs_put_listed_terms_then_abnormal_then_the_rest(self):
        text='脑脊液白细胞计数 12；D-二聚体 2.1↑；肌酐 30。'
        def facts(conn,version,run,category,**kw):
            rows=[('脑脊液白细胞计数',''),('D-二聚体','↑'),('肌酐',''),('颜色','')] if category=='lab_result' else []
            items=[dict(occurrence_id=f'{i}:1',quality='needs_review',fields={'name':name,'result':'x','abnormal_flag':flag,'reference_range':'-'},
                sources=[dict(version_id='v',parse_run_id='p',unit_id='unit',page_no=1,excerpt=text)]) for i,(name,flag) in enumerate(rows)]
            return {'items':items,'total':len(items)}
        with patch.object(old.facts,'list_facts',side_effect=facts):
            block=BLOCKS['record.key_labs'];material=block.executor(self.preparation,block,{'terms':['肌酐']},block.max_chars)
        # Not a whitelist: unlisted results still come, after listed and abnormal ones.
        self.assertEqual([i['fields']['name'] for i in material['items']],['肌酐','D-二聚体','脑脊液白细胞计数','颜色'])
        self.assertEqual(material['coverage']['expected_count'],4)

    def test_repeated_values_cannot_crowd_out_other_basics(self):
        text='年龄7岁；体重29kg；药物过敏：无。'+'其他记录'*60
        def facts(conn,version,run,category,**kw):
            # Age is copied onto every document; weight and allergy appear once.
            names=['年龄']*6+['体重','药物过敏'] if category=='basic_info' else []
            items=[dict(occurrence_id=f'{i}:0',quality='needs_review',fields={'name':name,'value':'x'},
                sources=[dict(version_id='v',parse_run_id='p',unit_id='unit',page_no=i+1,excerpt=text)]) for i,name in enumerate(names)]
            return {'items':items,'total':len(items)}
        with patch.object(old.facts,'list_facts',side_effect=facts):
            block=BLOCKS['record.basics'];material=block.executor(self.preparation,block,{},block.max_chars)
        delivered=[item['fields']['name'] for item in material['items']]
        self.assertLess(len(delivered),8)
        self.assertEqual(delivered[:3],['年龄','体重','药物过敏'])
        self.assertEqual(material['coverage']['expected_count'],8)

    def test_long_unit_original_is_centred_on_the_item_label(self):
        long_text='护理评估表 '+'无关记录'*400+' 体重 29 kg 体位 仰卧位 '+'其他记录'*400
        self.stack.enter_context(patch.object(old.access,'page_content',return_value={
            'page':{'status':'success','quality_grade':'needs_review'},'units':[{'page_no':1,'unit_id':'unit','full_text':long_text}]}))
        def facts(conn,version,run,category,**kw):
            items=[dict(occurrence_id='0:1',quality='needs_review',fields={'name':'体重','value':'29 kg'},
                sources=[dict(version_id='v',parse_run_id='p',unit_id='unit',page_no=1)])] if category=='basic_info' else []
            return {'items':items,'total':len(items)}
        with patch.object(old.facts,'list_facts',side_effect=facts):
            block=BLOCKS['record.basics'];material=block.executor(self.preparation,block,{'names':['体重']},block.max_chars)
        self.assertEqual([i['fields']['name'] for i in material['items']],['体重'])
        original=material['originals'][0]['text']
        # A short window around the label, keeping the value, instead of the whole page unit.
        self.assertLess(len(original),400);self.assertIn('体重 29 kg',original)

    def test_permission_error_is_not_material_gap(self):
        prep=Preparation(lambda *a:(_ for _ in ()).throw(HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')),RunBudget(),self.delivery)
        with self.assertRaises(HTTPException):BLOCKS['record.basics'].executor(prep,BLOCKS['record.basics'],{},4000)

    def test_long_original_windows_are_centred_on_labels_after_every_selection_path(self):
        block=BLOCKS['record.basics']
        for label in ('体重','体 重'):
            text='护理评估表 '+'无关记录'*160+' '+label+' 29 kg '+'其他记录'*160
            self.assertGreater(len(text),1200)
            for path,base in (('offsets',0),('offsets',137),('excerpt',137),('whole',137)):
                with self.subTest(label=label,path=path,base=base):
                    source=dict(source_ref='record',start=base,end=base+len(text),citation_eligible=True)
                    location={'page_no':1,'unit_id':'unit'}
                    if path=='offsets':location.update(start=base,end=base+len(text))
                    if path=='excerpt':location['excerpt']=text[100:-100]
                    row=dict(fact_id='weight',fields={'name':'体重','value':'29 kg'},sources=[location])
                    prep=Preparation(None,RunBudget(),self.delivery)
                    with patch.object(prep,'rows',return_value=iter([(row,{})])),patch.object(prep,'original',
                        return_value=([dict(text=text,source=source)],None)):
                        material=block.executor(prep,block,{'names':['体重']},block.max_chars)
                    self.assertEqual([i['fields']['name'] for i in material['items']],['体重'])
                    original=material['originals'][0];at=text.index(label)
                    self.assertLessEqual(len(original['text']),300)
                    lo,hi=at-80,at+len(label)+160
                    self.assertEqual(original['text'],text[lo:hi])
                    self.assertIn(label+' 29 kg',original['text'])
                    self.assertEqual((original['source']['start'],original['source']['end']),(base+lo,base+hi))
                    self.assertEqual(material['items'][0]['record_refs'][0]['subrange'],dict(start=base+lo,end=base+hi))
                    self.assertEqual(prep.diagnostics[0]['outcome'],'added')

    def test_long_labelless_original_is_dropped_when_another_source_has_the_label(self):
        block=BLOCKS['record.basics'];base=137
        for label in ('体重','体 \n重'):
            text=('前'*1100+' '+label+' 29 kg ').ljust(2400,'后')
            labelled=dict(text=text,source=dict(source_ref='labelled',start=base,end=base+len(text),citation_eligible=True))
            labelless=dict(text='无'*994,source=dict(source_ref='labelless',start=base,end=base+994,citation_eligible=True))
            for reverse in (False,True):
                with self.subTest(label=label,reverse=reverse):
                    originals=[labelled,labelless]
                    if reverse:originals.reverse()
                    row=dict(fact_id='weight',fields={'name':'体重','value':'29 kg'},sources=[
                        dict(page_no=i+1,unit_id=original['source']['source_ref']) for i,original in enumerate(originals)])
                    prep=Preparation(None,RunBudget(),self.delivery)
                    with patch.object(prep,'rows',return_value=iter([(row,{})])),patch.object(prep,'original',
                        side_effect=[([original],None) for original in originals]):
                        material=block.executor(prep,block,{'names':['体重']},2200)
                    self.assertEqual([i['fields']['name'] for i in material['items']],['体重'])
                    self.assertEqual(len(material['originals']),1)
                    original=material['originals'][0]
                    self.assertLessEqual(len(original['text']),300)
                    self.assertIn(label+' 29 kg',original['text'])
                    self.assertEqual(material['items'][0]['record_refs'],[dict(source_ref='labelled',
                        subrange={k:original['source'][k] for k in ('start','end')})])
                    self.assertEqual(material['source_refs'],['labelled'])
                    self.assertIn(dict(code='original_label_absent',item_id='basics_weight',count=1),material['gaps'])
                    self.assertEqual(prep.diagnostics[0]['outcome'],'added')
                    self.assertEqual(len(labelled['text']),2400)
                    self.assertEqual(len(labelless['text']),994)

    def test_short_windows_and_long_windows_without_labels_are_unchanged(self):
        block=BLOCKS['record.basics'];base=137
        for text in ('前文'*40+'体重 29 kg'+'后文'*40,'体重'+' ' * 298,'无关记录'*310):
            with self.subTest(length=len(text)):
                source=dict(source_ref='record',start=base,end=base+len(text),citation_eligible=True)
                row=dict(fact_id='weight',fields={'name':'体重','value':'29 kg'},sources=[dict(
                    page_no=1,unit_id='unit',start=base,end=base+len(text))])
                prep=Preparation(None,RunBudget(),self.delivery)
                with patch.object(prep,'rows',return_value=iter([(row,{})])),patch.object(prep,'original',
                    return_value=([dict(text=text,source=source)],None)):
                    material=block.executor(prep,block,{'names':['体重']},block.max_chars)
                self.assertEqual(material['originals'],[dict(text=text,source=source)])


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.context,self.source,self.registry,self.draft=contract.fixture()
        self.draft['facts']=[{'fact_id':'f1','dimension':'medication','record_refs':[{'source_ref':'record'}]}]
        self.draft['issues']=[];self.draft['ledger']=[dict(entry_id='m1',verdict='no_concern',reason='已检查剂量、频次')];self.calls=[]
        patches=[patch.object(gate.contexts,'start_run_context',return_value=(self.context,{},{})),
            patch.object(gate.contexts,'receipt_context',return_value=(self.context,{},{})),
            patch.object(gate.evidence,'lookup',side_effect=lambda *a:self.source if a[-1]=='record' else None)]
        for p in patches:p.start();self.addCleanup(p.stop)
        names=['patient_record_medication_list','patient_record_read_original','patient_record_qa','search_skill_kb']
        self.tools=RuntimeToolSet(schemas=[catalog.deep_agent_schema(catalog.CATALOG[n]) if n in catalog.CATALOG else
            {'type':'function','function':{'name':n,'parameters':{'type':'object'}}} for n in names],
            executors={n:(lambda args,n=n:ToolDispatchResult(self.dispatch(n,args))) for n in names})
        self.meta={'skill_config_json':{'material_plan':plan()},'input_schema_json':INPUT,'runtime_mode':'deep_agent','execution_protocol':'tool_runtime_v1'}

    def dispatch(self,name,args):
        self.calls.append(name)
        if name=='patient_record_medication_list':return dict(ok=True,**self.context,total=1,status='complete',items=[dict(entry_id='m1',name='阿司匹林',
            source_role='order',classification='drug',occurrences=[{'sources':[{'page_no':1,'unit_id':'unit'}]}])])
        if name=='patient_record_read_original':return dict(ok=True,items=[dict(text=self.source['excerpt'],source=self.source,quality='needs_review')])
        return {'ok':True,'results':[],'facts':[]}

    def run_agent(self,model,**kw):
        return run_record_agent(conn=None,run_id='run',context=self.context,version_meta=self.meta,prompt=gate.report_prompt(self.context),
            user_input='检查病历',tool_set=self.tools,registry=self.registry,call_model=model,llm_kwargs={'model':'qwen3.8-27b'},source_context={},**kw)

    def response(self,draft=None,requests=None):
        draft=copy.deepcopy(self.draft if draft is None else draft)
        return {'content':json.dumps(draft if requests is None else {'draft_report':draft,'supplement_requests':requests},ensure_ascii=False)}

    def test_quota_stops_material_runtime_after_first_model_call(self):
        from app.llm.provider_quota import ProviderQuotaExhausted
        model=Mock(side_effect=ProviderQuotaExhausted('Arrearage',400))
        with self.assertRaises(ProviderQuotaExhausted): self.run_agent(model)
        self.assertEqual(model.call_count,1)

    def test_prefetch_citable_and_ledger_checked(self):
        result,steps=self.run_agent(lambda *a,**kw:self.response())
        self.assertEqual(result['status'],'success');self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'],'verified')
        self.assertEqual(result['output_object']['ledger'][0]['entry_id'],'m1');self.assertEqual(result['output_object']['analysis_completion'],'completed')
        self.assertEqual(steps[-1]['attempts'],1);self.assertNotIn('阿司匹林',str(steps))

    def test_foreign_fact_is_dropped_but_invalid_ranges_and_gate_still_fail(self):
        draft=copy.deepcopy(self.draft);draft['facts'][0]['record_refs']=[{'source_ref':'foreign'}]
        result,_=self.run_agent(lambda *a,**kw:self.response(draft))
        self.assertEqual(result['status'],'success');self.assertEqual(result['output_object']['facts'],[])
        draft['facts'][0]['record_refs']=[{'source_ref':'record','subrange':{'start':0,'end':9999}}]
        self.assertEqual(self.run_agent(lambda *a,**kw:self.response(draft))[0]['status'],'failed')
        delivery=DeliverySet(self.context)
        self.assertEqual(gate.validate_report(None,'run',self.draft,self.registry,model_delivery=delivery)['status'],'failed')
        delivery.receive('original',{'source_ref':'record','start':0,'end':3})
        self.assertEqual(gate.validate_report(None,'run',self.draft,self.registry,model_delivery=delivery)['status'],'failed')

    def test_operational_kb_failures_are_told_to_the_model_and_others_still_fail(self):
        seen=[]
        def model(messages,schemas,**kw):
            seen.append(json.dumps(messages,ensure_ascii=False))
            return {'content':json.dumps({'kb_queries':['剂量']})} if len(seen)==1 else self.response()
        self.tools.executors['search_skill_kb']=lambda args:ToolDispatchResult(
            {'ok':False,'error':'知识库检索超时，请稍后重新提问。','error_code':'retrieval_deadline_exceeded'})
        result,steps=self.run_agent(model)
        self.assertEqual(result['status'],'success');self.assertIn('retrieval_deadline_exceeded',seen[-1])
        self.assertEqual([s['failed'] for s in steps if s['step']=='material_kb_plan'],[['retrieval_deadline_exceeded']])
        # Authorization/identity refusals carry no operational code and stay fatal.
        seen.clear()
        self.tools.executors['search_skill_kb']=lambda args:ToolDispatchResult(
            {'ok':False,'error':'检索失败: persisted_run_actor_mismatch'})
        with self.assertRaisesRegex(ValueError,'MATERIAL_SUPPLEMENT_REJECTED:search_skill_kb:检索失败: persisted_run_actor_mismatch'):
            self.run_agent(model)

    def test_prefetch_kb_timeout_becomes_a_gap(self):
        block=BLOCKS['knowledge.topic_search']
        prep=Preparation(lambda *a:{'ok':False,'error':'超时','error_code':'retrieval_deadline_exceeded'},RunBudget(),DeliverySet(self.context))
        material=block.executor(prep,block,{'queries':['剂量']},block.max_chars)
        self.assertIn('basis_retrieval_failed',[g['code'] for g in material['gaps']]);self.assertFalse(material['items'])
        prep=Preparation(lambda *a:{'ok':False,'error':'检索失败: published_skill_version_required'},RunBudget(),DeliverySet(self.context))
        with self.assertRaisesRegex(ValueError,'MATERIAL_DISPATCH_REJECTED:search_skill_kb:'):
            block.executor(prep,block,{'queries':['剂量']},block.max_chars)

    def test_kb_excerpt_with_pdf_line_breaks_still_matches_what_the_model_saw(self):
        raw='围手术期预防\n用药  应在\n术前0.5～1小时给药。'+'后续段落\n'*200
        ref=self.registry.mint(document_id='kb',document_name='指南',chunk_id='pdf',page_no=3,excerpt=raw,
            runtime_owner='tool_runtime',usage='citation',origin_run_id='run',channel='search_skill_kb')
        draft=copy.deepcopy(self.draft);draft['issues']=[dict(problem='{fact:f1}',trigger='{fact:f1}',reasoning='{basis:'+ref.source_ref+'}',
            recommendation='请审核',fact_ids=['f1'],basis_refs=[{'source_ref':ref.source_ref}])]
        for content,status in ((raw[:500],'success'),('完全不同的内容','failed')):
            delivery=DeliverySet(self.context);delivery.receive('read',self.source)
            delivery.receive('search_skill_kb',{'results':[{'source_ref':ref.source_ref,'content':content}]})
            result=gate.validate_report(None,'run',draft,self.registry,model_delivery=delivery)
            self.assertEqual(result['status'],status)
        shown=gate.validate_report(None,'run',draft,self.registry,model_delivery=self._delivered(ref,raw[:500]))
        excerpt=shown['output_object']['issues'][0]['basis_refs'][0]['excerpt']
        self.assertTrue(excerpt.startswith('围手术期预防 用药 应在 术前'));self.assertNotIn('\n',excerpt)

    def _delivered(self,ref,content):
        delivery=DeliverySet(self.context);delivery.receive('read',self.source)
        delivery.receive('search_skill_kb',{'results':[{'source_ref':ref.source_ref,'content':content}]})
        return delivery

    def test_kb_visible_excerpt_only_and_undelivered_rejected(self):
        ref=self.registry.mint(document_id='kb',document_name='指南',chunk_id='long',page_no=1,excerpt='应核对用药'+'未交付尾文'*300,
            runtime_owner='tool_runtime',usage='citation',origin_run_id='run',channel='search_skill_kb')
        delivery=DeliverySet(self.context);delivery.receive('read',self.source)
        delivery.receive('search_skill_kb',{'results':[{'source_ref':ref.source_ref,'content':'应核对用药'}]})
        draft=copy.deepcopy(self.draft);draft['issues']=[dict(problem='{fact:f1}',trigger='{fact:f1}',reasoning='{basis:'+ref.source_ref+'}',
            recommendation='请审核',fact_ids=['f1'],basis_refs=[{'source_ref':ref.source_ref}])]
        result=gate.validate_report(None,'run',draft,self.registry,model_delivery=delivery)
        self.assertEqual(result['status'],'success');self.assertEqual(result['output_object']['issues'][0]['basis_refs'][0]['excerpt'],'应核对用药')
        delivery.kb_content={};self.assertEqual(gate.validate_report(None,'run',draft,self.registry,model_delivery=delivery)['status'],'failed')

    def test_planned_check_offers_no_tools_and_ignores_supplement_requests(self):
        # The 78d2/ca152 shape (a model that keeps asking for more) now ends in one report.
        request={'tool':'patient_record_read_original','args':{'page_no':1}};seen=[]
        def model(messages,schemas,**kw):seen.append((schemas,messages[-1]['content']));return self.response(requests=[request,request])
        result,steps=self.run_agent(model)
        self.assertEqual([s[0] for s in seen],[[]]);self.assertIn('第一步',seen[0][1])
        self.assertEqual(result['status'],'success');self.assertEqual(result['output_object']['ledger'][0]['verdict'],'no_concern')
        self.assertFalse([s for s in steps if s['step']=='material_supplement']);self.assertNotIn('max_steps',result['output'])

    def test_report_round_shrinks_declared_materials_to_fit_looked_up_guidelines(self):
        base=self.dispatch
        def dispatch(name,args):
            if name=='patient_record_medication_list':
                payload=base(name,args);entry=payload['items'][0]
                payload['items']=[{**entry,'entry_id':f'm{i}','name':f'药品{i}号'+'说明'*40} for i in range(1,41)]
                payload['total']=40;return payload
            # At most 500 chars per hit; all 40 drug rows must survive re-fitting.
            if name=='search_skill_kb':return {'ok':True,'results':[{'source_ref':'kb1','content':'指南'*250}]*3}
            return base(name,args)
        self.dispatch=dispatch
        # Leave room for the additive notes contract as well as the guidelines;
        # the production cap/selection policy is unchanged.
        self.meta['skill_config_json']['material_plan']=plan(limits={'max_prompt_tokens':17000})
        rounds=[]
        def model(messages,schemas,**kw):
            materials=json.loads(next(m['content'] for m in messages if 'prepared_materials' in m['content']))
            rounds.append(len(materials['prepared_materials'][0]['items']))
            return {'content':json.dumps({'kb_queries':['剂量']})} if len(rounds)==1 else self.response(dict(encounter_ref=self.draft['encounter_ref'], facts=[], issues=[], ledger=[dict(entry_id=f'm{i}', verdict='no_concern', reason='已查适用项') for i in range(1,41)], gaps=[]))
        result,steps=self.run_agent(model)
        # Both calls retain every medication; evidence and other blocks may shrink.
        self.assertEqual(len(rounds),2);self.assertEqual(rounds,[40,40])
        self.assertEqual(result['status'],'success');self.assertNotEqual(steps[-1]['reason'],'input_cap')
        self.assertEqual([s['queries'] for s in steps if s['step']=='material_kb_plan'],[['剂量']])

    def test_report_call_sees_the_same_materials_and_slim_guidelines(self):
        base=self.dispatch
        def dispatch(name,args):
            if name=='patient_record_medication_list':
                payload=base(name,args);entry=payload['items'][0]
                payload['items']=[{**entry,'entry_id':f'm{i}','name':f'药品{i}号'+'说明'*40} for i in range(1,41)]
                payload['total']=40;return payload
            if name=='search_skill_kb':
                hit={'source_ref':'kb1','doc_title':'指南','page_no':9,'content':'应在术前0.5～1小时给药。'*20,
                     'retrieval_scores':{'lexical':0.1,'semantic':0.2},'source_chunk_id':'c'*40,'version_id':'v'*36,'score':0.9}
                return {'ok':True,'results':[hit]*3,'retrieval_trace':{'x':'y'*1500}}
            return base(name,args)
        self.dispatch=dispatch
        self.meta['skill_config_json']['material_plan']=plan(limits={'max_prompt_tokens':20000})
        rounds=[];packets=[]
        def model(messages,schemas,**kw):
            materials=json.loads(next(m['content'] for m in messages if 'prepared_materials' in m['content']))
            rounds.append(len(materials['prepared_materials'][0]['items']))
            packets.extend(json.loads(m['content'])['looked_up_guidelines'] for m in messages if 'looked_up_guidelines' in m['content'])
            return {'content':json.dumps({'kb_queries':['给药时机','疗程','溶媒']})} if len(rounds)==1 else self.response(dict(encounter_ref=self.draft['encounter_ref'], facts=[], issues=[], ledger=[dict(entry_id=f'm{i}', verdict='no_concern', reason='已查适用项') for i in range(1,41)], gaps=[]))
        result,steps=self.run_agent(model)
        # Room was kept for the guidelines: both calls see the same declared items.
        self.assertEqual(len(rounds),2);self.assertEqual(rounds,[40,40])
        hit=packets[0][0]['payload']['results'][0]
        self.assertEqual(set(hit),{'source_ref','doc_title','page_no','content'})
        self.assertNotIn('retrieval_trace',packets[0][0]['payload'])
        delivered=[s['round_blocks'] for s in steps if s['step']=='material_model_delivery']
        self.assertEqual(delivered[0],delivered[1])

    def test_topics_again_after_the_lookup_get_a_plain_instruction(self):
        seen=[];topics={'content':json.dumps({'kb_queries':['剂量']})}
        responses=[topics,topics,self.response()]
        def model(messages,schemas,**kw):seen.append(messages[-1]['content']);return responses.pop(0)
        result,steps=self.run_agent(model)
        self.assertEqual(result['status'],'success');self.assertEqual(len(seen),3)
        self.assertIn('指南已经查好',seen[2]);self.assertEqual(steps[-1]['kb_queries'],1)
        self.assertEqual([s['status'] for s in steps if s['step']=='material_draft_check'],['failed','success'])

    def test_report_phase_replaces_topics_instruction_and_keeps_kb_receipt_citable(self):
        basis=self.registry.receipts[0].source_ref
        hit=dict(source_ref=basis,doc_title='指南',page_no=2,content='应核对用药')
        self.tools.executors['search_skill_kb']=lambda args:ToolDispatchResult({'ok':True,'results':[hit]})
        draft=copy.deepcopy(self.draft)
        draft['issues']=[dict(problem='请核对 {fact:f1}',trigger='{fact:f1}',
            reasoning='参考 {basis:'+basis+'}',recommendation='请药师审核',
            fact_ids=['f1'],basis_refs=[dict(source_ref=basis)])]
        draft['ledger'][0]['verdict']='issue:I1'
        seen=[]
        def model(messages,schemas,**kw):
            seen.append(copy.deepcopy(messages))
            self.assertEqual(schemas,[])
            # Reproduce obeying the stale higher-priority topics instruction.
            if '先按系统要求列出需要查的指南主题' in messages[0]['content']:
                return self.response({'kb_queries':['剂量']})
            return self.response(draft)
        result,steps=self.run_agent(model)
        self.assertEqual(len(seen),2)
        self.assertEqual([m['role'] for m in seen[1]],['system','user','user','user','user'])
        self.assertNotIn('先按系统要求列出需要查的指南主题',seen[1][0]['content'])
        self.assertIn('现在是报告步骤',seen[1][0]['content'])
        self.assertEqual(seen[0][2],seen[1][2])
        self.assertEqual(json.loads(seen[1][-2]['content'])['looked_up_guidelines'][0]['payload']['results'],[hit])
        self.assertIn('第二步',seen[1][-1]['content'])
        self.assertEqual(result['status'],'success')
        issue=result['output_object']['issues'][0]
        self.assertEqual(issue['basis_status'],'source_verified')
        self.assertEqual(issue['basis_refs'][0]['source_ref'],basis)
        self.assertEqual(steps[-1]['outer_attempts'],2)

    def test_repeated_topics_after_lookup_stop_before_budget_exhaustion(self):
        seen=[]
        def model(messages,schemas,**kw):
            seen.append(copy.deepcopy(messages))
            return self.response({'kb_queries':['剂量']})
        result,steps=self.run_agent(model)
        self.assertEqual(len(seen),3)  # topics, report, one report correction
        self.assertEqual(steps[-1]['reason'],'topics_after_lookup')
        self.assertEqual(steps[-1]['kb_queries'],1)
        self.assertEqual(self.calls.count('search_skill_kb'),1)
        self.assertEqual(result['status'],'success')
        report=result['output_object']
        self.assertEqual(report['analysis_completion'],'not_completed')
        self.assertEqual(report['issues'],[])
        self.assertTrue(all(r['verdict']=='not_checked' for r in report['ledger']))
        self.assertTrue(any(g.get('budget_reason')=='topics_after_lookup' and
            '报告阶段重复返回检索主题' in g.get('detail','') for g in report['gaps']))
        self.assertTrue(all('先按系统要求列出需要查的指南主题' not in m[0]['content'] for m in seen[1:]))

    def test_report_format_repair_keeps_report_phase_in_system_prompt(self):
        responses=[self.response({'kb_queries':[]}),{'content':'{"facts":['},self.response()]
        seen=[]
        def model(messages,schemas,**kw):
            seen.append(copy.deepcopy(messages))
            return responses.pop(0)
        result,steps=self.run_agent(model)
        self.assertEqual(result['status'],'success')
        self.assertEqual(len(seen),3)
        for messages in seen[1:]:
            self.assertIn('现在是报告步骤',messages[0]['content'])
            self.assertNotIn('先按系统要求列出需要查的指南主题',messages[0]['content'])
        self.assertIn('重新输出完整的最终宿主报告',seen[2][-1]['content'])

    def test_template_report_phase_removes_template_topics_instruction(self):
        from app.services.material_blocks.templates import TEMPLATES, JUDGEMENT
        self.meta['skill_config_json']['template']=TEMPLATES[0].reference()
        seen=[]
        def model(messages,schemas,**kw):
            seen.append(copy.deepcopy(messages))
            if '先列出最多三个要查的指南主题' in messages[0]['content']:
                return self.response({'kb_queries':['剂量']})
            return self.response()
        result,steps=self.run_agent(model)
        self.assertEqual(len(seen),2)
        self.assertIn('先列出最多三个要查的指南主题',seen[0][0]['content'])
        self.assertNotIn('先列出最多三个要查的指南主题',seen[1][0]['content'])
        self.assertIn('现在是报告步骤',seen[1][0]['content'])
        for instruction in JUDGEMENT:
            if '先列出最多三个要查的指南主题' not in instruction:
                self.assertIn(instruction,seen[1][0]['content'])
        self.assertEqual(result['status'],'success')
        self.assertEqual(steps[-1]['outer_attempts'],2)

    def test_planned_calls_send_schema_and_computed_durations_are_matched(self):
        from dataclasses import replace
        from app.core.config import get_settings
        patcher=patch('app.core.config.get_settings',return_value=replace(get_settings(),patient_record_report_json_schema=True))
        patcher.start(); self.addCleanup(patcher.stop)
        base=self.dispatch
        def dispatch(name,args):
            payload=base(name,args)
            if name=='patient_record_medication_list':
                payload['items'][0].update(dose='1.5',unit='g',frequency='bid',start_time='2026-02-26 09:00',stop_time='2026-02-28 08:28')
            return payload
        text = self.source['excerpt'] + ' 1.5 g bid 2026-02-26 09:00 2026-02-28 08:28'
        self.source.update(excerpt=text, end=len(text), content_hash=gate.evidence.digest(text))
        self.dispatch=dispatch
        self.meta['skill_config_json']['material_plan']=plan([declaration('record.medications'),declaration('compute.medication_math',key='math')])
        draft=copy.deepcopy(self.draft);draft['issues']=[dict(problem='疗程可能偏长',trigger='{fact:f1}',
            reasoning='本条医嘱用了 47.5 小时',recommendation='请审核',fact_ids=['f1'],basis_refs=[])]
        formats=[]
        def model(messages,schemas,**kw):
            formats.append(kw.get('response_format'))
            if len(formats)==1:
                return {'content':json.dumps({'kb_queries':[]})}
            return {'content':json.dumps(draft,ensure_ascii=False)}
        result,_=self.run_agent(model)
        # json_object stays off; json_schema only constrains the shared shape.
        self.assertEqual([fmt['type'] for fmt in formats],['json_schema','json_schema'])
        self.assertEqual(formats[1]['json_schema']['schema'],gate.report_json_schema())
        issue=result['output_object']['issues'][0]
        self.assertEqual(issue['prose_check'],'matched')
        self.assertEqual([m['matched_against'] for m in issue['prose_mentions']],['computed'])

    def test_computation_block_order_catalog_and_notes_stay_with_declared_blocks(self):
        with self.assertRaisesRegex(ValueError,'block_order:compute.medication_math'):
            validate_plan(plan([declaration('compute.medication_math',key='math'),declaration('record.medications')]),INPUT)
        from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog
        entry=next(b for b in build_runtime_capability_catalog(role='admin')['material_blocks'] if b['id']=='compute.medication_math')
        self.assertEqual((entry['category'],entry['requires_before']),('computation',['record.medications']))
        prompts={}
        for name,blocks in (('qc',[declaration('record.original_pages',{'pages':[1]})]),
                            ('meds',[declaration('record.medications'),declaration('compute.medication_math',key='math')])):
            self.meta['skill_config_json']['material_plan']=plan(blocks)
            draft=copy.deepcopy(self.draft)
            if name=='qc':draft['ledger']=[]
            self.run_agent(lambda messages,schemas,**kw:(prompts.__setitem__(name,messages[0]['content']),{'content':json.dumps(draft,ensure_ascii=False)})[1])
        # A record check without medications gets no dose or per-kg wording.
        self.assertNotIn('体重',prompts['qc']);self.assertNotIn('computed',prompts['qc'])
        self.assertIn('先在基本信息里找年龄、体重',prompts['meds']);self.assertIn('照抄用药清单里的computed',prompts['meds'])

    def test_model_names_topics_then_writes_the_report_without_tools(self):
        queries=[];seen=[]
        self.tools.executors['search_skill_kb']=lambda args:(queries.append(args['query']),ToolDispatchResult({'ok':True,'results':[]}))[1]
        def model(messages,schemas,**kw):
            seen.append((schemas,messages[-1]['content']))
            return {'content':json.dumps({'kb_queries':['头孢 剂量','头孢 剂量','溶媒','疗程','多余']})} if len(seen)==1 else self.response()
        result,steps=self.run_agent(model)
        self.assertEqual([s[0] for s in seen],[[],[]]);self.assertIn('第一步',seen[0][1]);self.assertIn('第二步',seen[1][1])
        # Deduplicated and capped at the remaining KB budget (3 in total).
        self.assertEqual(queries,['头孢 剂量','溶媒','疗程'])
        self.assertEqual(result['status'],'success');self.assertEqual(steps[-1]['kb_queries'],3);self.assertEqual(steps[-1]['outer_attempts'],2)

    def test_input_cumulative_time_caps_end_in_a_bounded_report(self):
        for mode in ('input','cumulative','time'):
            with self.subTest(mode=mode):
                self.meta['skill_config_json']['material_plan']=plan();times=[0.0];count=[0]
                if mode=='input':self.meta['skill_config_json']['material_plan']['limits']={'max_prompt_tokens':1}
                if mode=='cumulative':self.meta['skill_config_json']['material_plan']['limits']={'max_total_prompt_tokens':1000}
                def model(*a,**kw):
                    count[0]+=1
                    if mode=='time':times[0]=901.0
                    return {'content':json.dumps({'kb_queries':['剂量']})} if count[0]==1 else self.response()
                result,steps=self.run_agent(model,clock=lambda:times[0])
                self.assertEqual(result['status'],'success');self.assertTrue(result['output_object']['gaps'])
                self.assertEqual(result['output_object']['analysis_completion'],'not_completed')
                self.assertEqual(steps[-1]['reason'],{'input':'input_cap','cumulative':'cumulative_input_cap','time':'time_cap'}[mode])
                self.assertLessEqual(count[0],2)

    def test_report_inside_one_markdown_fence_is_accepted(self):
        from app.services.material_blocks.runtime import strip_code_fence
        fenced={'content':'```json\n'+self.response()['content']+'\n```\n'}
        result,steps=self.run_agent(lambda *a,**kw:fenced)
        self.assertEqual(result['status'],'success');self.assertEqual(steps[-1]['outer_attempts'],1)
        # Only a fence around the whole answer is removed; prose around JSON is not guessed at.
        self.assertEqual(strip_code_fence('说明\n```json\n{}\n```'),'说明\n```json\n{}\n```')
        self.assertEqual(strip_code_fence('```\n{"a":1}\n```'),'{"a":1}')

    def issue_draft(self):
        draft=copy.deepcopy(self.draft)
        draft['issues']=[dict(issue_id=f'I{i}',problem=f'保留问题{i} {{fact:f1}}',trigger='{fact:f1}',
            reasoning='核对原文',recommendation='请药师审核',fact_ids=['f1'],basis_refs=[]) for i in range(1,4)]
        draft['ledger']=[dict(entry_id=f'm{i}',verdict=f'issue:I{i}',reason='已检查') for i in range(1,4)]
        def medications(args):
            payload=self.dispatch('patient_record_medication_list',args)
            payload['items']=[{**payload['items'][0],'entry_id':f'm{i}'} for i in range(1,4)]
            payload['total']=3
            return ToolDispatchResult(payload)
        self.tools.executors['patient_record_medication_list']=medications
        return draft

    def test_salvage_keeps_unknown_field_gap_and_audit(self):
        # Salvage hands unknown top-level keys to the gate, which drops, flags and audits them once.
        draft=self.issue_draft();draft['issues'][1].update(fact_ids=['missing'],problem='删除内容 {fact:missing}',trigger='{fact:missing}')
        draft.update(manual_required=True,not_checked=['某项'])
        result,steps=self.run_agent(lambda *a,**kw:self.response(draft))
        self.assertEqual(result['status'],'success')
        self.assertTrue(any(s['step']=='material_salvage' for s in steps))
        self.assertEqual(result['audit']['dropped_report_fields_with_content'],['manual_required','not_checked'])
        self.assertTrue(any('未识别的内容' in g.get('detail','') for g in result['output_object']['gaps']))
        self.assertNotIn('manual_required',result['output'])

    def test_unverified_issue_is_dropped_after_repairs_and_ledger_is_remapped(self):
        draft=self.issue_draft();draft['issues'][1].update(fact_ids=['missing'],problem='删除内容 {fact:missing}',trigger='{fact:missing}')
        seen=[]
        def model(messages,schemas,**kw):seen.append(messages[-1]['content']);return self.response(draft)
        result,steps=self.run_agent(model);report=result['output_object']
        self.assertEqual(result['status'],'success')
        self.assertEqual(len(seen),5);self.assertTrue(all('只引用材料中真实存在的' in s for s in seen[1:]))
        self.assertEqual([i['issue_id'] for i in report['issues']],['I1','I2'])
        self.assertTrue(report['issues'][1]['problem'].startswith('保留问题3'))
        self.assertEqual([r['verdict'] for r in report['ledger']],['issue:I1','not_checked','issue:I2'])
        self.assertEqual(report['ledger'][1]['reason'],'相关问题因引用无法核实已删除')
        self.assertEqual(report['removed_issue_count'],1);self.assertEqual(result['audit']['removed_issue_count'],1)
        self.assertEqual(report['analysis_completion'],'partial')
        disclosure='已删除 1 条无法核实引用的问题；原因：引用的病历事实未通过核对'
        self.assertIn(disclosure,result['output']);self.assertLess(result['output'].index(disclosure),result['output'].index('已核实原文事实'))
        self.assertNotIn('issue_fact_not_verified',result['output'])
        self.assertNotIn('删除内容',json.dumps(result,ensure_ascii=False))
        salvage=[s for s in steps if s['step']=='material_salvage']
        self.assertEqual(salvage,[dict(step='material_salvage',removed_issue_count=1,removed_fact_count=0,reason_codes=['issue_fact_not_verified'])])

    def test_malformed_gaps_allow_issue_salvage_after_repeated_drafts(self):
        draft=self.issue_draft()
        draft['issues'][1].update(fact_ids=['missing'],problem='删除内容 {fact:missing}',trigger='{fact:missing}')
        draft['gaps']=['basis_not_found',42,{'code':'unknown','fact_ids':['f1','missing'],'detail':'模型说明'}]
        result,steps=self.run_agent(lambda *a,**kw:self.response(draft))
        self.assertEqual(result['status'],'success')
        self.assertEqual(result['output_object']['removed_issue_count'],1)
        self.assertEqual(len(result['output_object']['issues']),2)
        self.assertEqual(result['audit']['gaps_normalised'],3)
        self.assertEqual(result['output_object']['gaps'][:2],[
            {'code':'basis_not_found','fact_ids':[]}, {'code':'coverage_incomplete','fact_ids':['f1']}])
        checks=[s for s in steps if s['step']=='material_draft_check']
        self.assertEqual(len(checks),5)
        self.assertTrue(all(r['path']!='report' for s in checks for r in s['rejections']))
        self.assertTrue(any(s['step']=='material_salvage' for s in steps))

    def test_evidence_draft_survives_topics_and_shape_failure_until_limits_exhausted(self):
        draft=self.issue_draft();draft['issues'][1].update(fact_ids=['missing'],problem='删除内容 {fact:missing}',trigger='{fact:missing}')
        shape=copy.deepcopy(draft);shape['extra']='invalid'
        ledger_shape=self.issue_draft();ledger_shape['ledger'][0]['extra']='invalid'
        for terminal in (self.response(shape),{'content':'{"facts":['},self.response(ledger_shape)):
            with self.subTest(terminal=terminal):
                self.meta['skill_config_json']['material_plan']['limits']={'max_outer_model_attempts':3}
                responses=[self.response(draft),self.response({'kb_queries':['儿童剂量']}),terminal]
                result,steps=self.run_agent(lambda *a,**kw:responses.pop(0))
                self.assertEqual(result['status'],'success');report=result['output_object']
                self.assertEqual([i['issue_id'] for i in report['issues']],['I1','I2'])
                self.assertTrue(report['issues'][1]['problem'].startswith('保留问题3'))
                self.assertEqual([r['verdict'] for r in report['ledger']],['issue:I1','not_checked','issue:I2'])
                self.assertNotIn('删除内容',result['output'])
                self.assertIn('已删除 1 条无法核实引用的问题；原因：引用的病历事实未通过核对',result['output'])
                checks=[s for s in steps if s['step']=='material_draft_check']
                self.assertEqual(len(checks),3)
                self.assertEqual(checks[1]['rejections'],[dict(path='report',reason='topics_after_lookup')])
                self.assertEqual(next(s for s in steps if s['step']=='material_salvage')['reason_codes'],['issue_fact_not_verified'])
                self.assertEqual(steps[-1]['attempts'],3);self.assertEqual(steps[-1]['reason'],'outer_attempt_cap')

    def test_unsalvageable_latest_evidence_failure_survives_topics_and_shape_failure(self):
        first=self.issue_draft();first['issues'][1]['fact_ids']=['missing']
        latest=copy.deepcopy(first);latest['facts'][0]['record_refs']=[dict(source_ref='record',subrange=dict(start=0,end=9999))]
        self.meta['skill_config_json']['material_plan']['limits']={'max_outer_model_attempts':4}
        responses=[self.response(first),self.response(latest),self.response({'kb_queries':[]}),self.response({'extra':'invalid'})]
        result,steps=self.run_agent(lambda *a,**kw:responses.pop(0))
        self.assertEqual(result['status'],'failed')
        checks=[s for s in steps if s['step']=='material_draft_check']
        self.assertEqual(result['audit']['rejections'],checks[1]['rejections'])
        self.assertFalse(any(s['step']=='material_salvage' for s in steps))

    def test_latest_identity_or_mixed_evidence_and_ledger_shape_error_cannot_be_salvaged(self):
        draft=self.issue_draft();draft['issues'][1]['fact_ids']=['missing']
        identity=copy.deepcopy(draft);identity['encounter_ref']['version_id']='foreign'
        ledger=copy.deepcopy(draft);ledger['ledger'][0]['extra']='invalid'
        for terminal in (identity,ledger):
            with self.subTest(terminal=terminal):
                responses=[self.response(draft),self.response(terminal),self.response(terminal)]
                self.meta['skill_config_json']['material_plan']['limits']={'max_outer_model_attempts':3}
                result,steps=self.run_agent(lambda *a,**kw:responses.pop(0))
                self.assertEqual(result['status'],'failed')
                self.assertFalse(any(s['step']=='material_salvage' for s in steps))

    def test_salvage_uses_latest_raw_draft_and_must_pass_revalidation(self):
        first=self.issue_draft();first['issues'][1]['fact_ids']=['missing']
        latest=self.issue_draft();latest['issues'][2]['fact_ids']=['missing']
        self.meta['skill_config_json']['material_plan']['limits']={'max_outer_model_attempts':2}
        responses=[self.response(first),self.response({'report':latest})]
        result,_=self.run_agent(lambda *a,**kw:responses.pop(0))
        self.assertEqual(result['status'],'success')
        self.assertEqual([r['verdict'] for r in result['output_object']['ledger']],['issue:I1','issue:I2','not_checked'])
        self.assertTrue(result['output_object']['issues'][1]['problem'].startswith('保留问题2'))
        validate=gate.validate_report;checks=[]
        def recheck(*args,**kwargs):
            checks.append(args[2])
            # Simulate the unchanged gate rejecting the reduced report (a mistyped
            # contract field; unknown top-level keys are now dropped, not fatal).
            if len(args[2]['issues'])==2:
                args=(*args[:2],{**args[2],'facts':'shape error'},*args[3:])
            return validate(*args,**kwargs)
        with patch.object(gate,'validate_report',side_effect=recheck):
            result,steps=self.run_agent(lambda *a,**kw:self.response(first))
        self.assertEqual(len(checks),3);self.assertEqual(result['status'],'failed')
        self.assertTrue(any(s['step']=='material_salvage' for s in steps))
        self.assertNotIn('removed_issue_count',result['output_object'])

    def test_forged_fact_and_all_dependent_issues_are_removed(self):
        for ref in ('foreign','not_shown'):
            with self.subTest(ref=ref):
                draft=self.issue_draft()
                draft['facts'].append(dict(fact_id='forged',dimension='medication',record_refs=[dict(source_ref=ref)]))
                draft['issues'][1].update(fact_ids=['forged'],problem='删除伪造内容 {fact:forged}',trigger='{fact:forged}')
                draft['gaps']=[dict(code='record_evidence_missing',fact_ids=['forged'])]
                lookup=lambda *a:self.source if a[-1]=='record' else {**self.source,'source_ref':'not_shown'} if a[-1]=='not_shown' else None
                with patch.object(gate.evidence,'lookup',side_effect=lookup):
                    result,steps=self.run_agent(lambda *a,**kw:self.response(draft))
                self.assertEqual(result['status'],'success');report=result['output_object']
                self.assertEqual([f['fact_id'] for f in report['facts']],['f1'])
                self.assertEqual([i['issue_id'] for i in report['issues']],['I1','I2'])
                self.assertEqual([r['verdict'] for r in report['ledger']],['issue:I1','not_checked','issue:I2'])
                self.assertEqual(report['removed_issue_count'],1)
                self.assertEqual(next(s for s in steps if s['step']=='material_salvage')['removed_fact_count'],1)
                self.assertNotIn('删除伪造内容',json.dumps(result,ensure_ascii=False))
                disclosure=next(g['detail'] for g in report['gaps'] if g.get('detail','').startswith('已删除 '))
                self.assertIn('病历原文引用不在交给模型的材料里',disclosure)
                for code in next(s for s in steps if s['step']=='material_salvage')['reason_codes']:
                    self.assertNotIn(code,disclosure)

    def test_salvage_disclosure_uses_plain_fallback_for_unmapped_reasons(self):
        draft=self.issue_draft();draft['issues'][1]['fact_ids']=['missing']
        with patch.dict('app.services.material_blocks.runtime.EVIDENCE_HINTS',{},clear=True):
            result,steps=self.run_agent(lambda *a,**kw:self.response(draft))
        self.assertEqual(result['status'],'success')
        disclosure=next(g['detail'] for g in result['output_object']['gaps'] if g.get('detail','').startswith('已删除 '))
        self.assertEqual(disclosure,'已删除 1 条无法核实引用的问题；原因：引用无法核实')
        self.assertEqual(next(s for s in steps if s['step']=='material_salvage')['reason_codes'],
            ['issue_fact_not_verified','issue_invalid_placeholder_or_text'])

    def test_bad_issue_text_or_basis_is_dropped_but_identity_failure_is_not(self):
        basis=self.registry.receipts[0].source_ref
        changes=[(dict(problem='{fact:unknown}'),'引用写法不对'),(dict(problem=None),'引用写法不对'),
            (dict(basis_refs=[{}]),'引用写法不对'),
            (dict(basis_refs=[dict(source_ref='unknown')]),'依据编号不在本次检索结果里'),
            (dict(basis_refs=[dict(source_ref=basis)]),'依据内容没有交给模型')]
        for change,reason in changes:
            with self.subTest(change=change):
                draft=self.issue_draft();draft['issues'][1].update(change)
                result,steps=self.run_agent(lambda *a,**kw:self.response(draft))
                self.assertEqual(result['status'],'success');self.assertEqual(result['output_object']['removed_issue_count'],1)
                self.assertIn('已删除 1 条无法核实引用的问题；原因：'+reason,result['output'])
                for code in next(s for s in steps if s['step']=='material_salvage')['reason_codes']:
                    self.assertNotIn(code,result['output'])
        draft=self.issue_draft()
        with patch.object(gate.evidence,'lookup',return_value={**self.source,'version_id':'foreign'}):
            result,steps=self.run_agent(lambda *a,**kw:self.response(draft))
        self.assertEqual(result['status'],'failed');self.assertFalse(any(s['step']=='material_salvage' for s in steps))

    def test_format_failure_is_repaired_and_all_forged_issues_are_disclosed(self):
        invalid=copy.deepcopy(self.draft);invalid['facts'][0]['record_refs']=[{'source_ref':'foreign'}]
        invalid['issues']=[dict(problem='删除内容 {fact:f1}',trigger='{fact:f1}',reasoning='核对原文',
            recommendation='请药师审核',fact_ids=['f1'],basis_refs=[])]
        invalid['ledger'][0]['verdict']='issue:I1'
        # All issues can be removed if the reduced zero-issue report passes the gate.
        result,steps=self.run_agent(lambda *a,**kw:self.response(invalid))
        self.assertEqual(result['status'],'success');self.assertEqual(result['output_object']['issues'],[])
        self.assertEqual(result['output_object']['facts'],[]);self.assertEqual(result['output_object']['removed_issue_count'],1)
        self.assertEqual(result['output_object']['analysis_completion'],'not_completed')
        self.assertIn('已删除 1 条无法核实引用的问题',result['output']);self.assertNotIn('删除内容',result['output'])
        checks=[s['status'] for s in steps if s['step']=='material_draft_check']
        self.assertGreaterEqual(len(checks),3);self.assertTrue(all(c=='failed' for c in checks))
        responses=[{'content':'invalid JSON'},self.response()];seen=[]
        def model(messages,schemas,**kw):seen.append(messages[-1]['content']);return responses.pop(0)
        result,_=self.run_agent(model)
        self.assertEqual(result['status'],'success');self.assertEqual(result['output_object']['ledger'][0]['verdict'],'no_concern')
        # The repair request says the lookup is done, so the model does not answer with topics again.
        self.assertIn('不要输出kb_queries',seen[1]);self.assertIn('重新输出完整的最终宿主报告',seen[1])

    def test_legacy_forgery_still_fails(self):
        self.meta['skill_config_json']={}
        invalid=copy.deepcopy(self.draft);invalid['facts'][0]['record_refs']=[{'source_ref':'foreign'}]
        result,steps=self.run_agent(lambda *a,**kw:self.response(invalid))
        self.assertEqual(result['status'],'failed');self.assertFalse(any(s['step']=='material_salvage' for s in steps))

    def test_evidence_error_is_explained_and_a_corrected_draft_passes(self):
        invalid=copy.deepcopy(self.draft);invalid['facts'][0]['record_refs']=[{'source_ref':'foreign'}]
        seen=[];responses=[self.response(invalid),self.response()]
        def model(messages,schemas,**kw):seen.append(messages[-1]['content']);return responses.pop(0)
        result,steps=self.run_agent(model)
        self.assertEqual(result['status'],'success');self.assertEqual(len(seen),2)
        self.assertIn('只引用材料中真实存在的',seen[1]);self.assertIn('facts[0]',seen[1])
        self.assertIn('报告步骤',seen[1]);self.assertIn('指南已经查好',seen[1]);self.assertIn('不要输出kb_queries',seen[1])
        self.assertEqual([s['status'] for s in steps if s['step']=='material_draft_check'],['failed','success'])
        self.assertFalse(any(s['step']=='material_salvage' for s in steps))
        self.assertNotIn('removed_issue_count',result['output_object']);self.assertNotIn('removed_issue_count',result['audit'])

    def test_zero_judgement_verified_facts_all_not_checked(self):
        result,_=self.run_agent(lambda *a,**kw:{'content':'invalid JSON'});report=result['output_object']
        self.assertEqual(result['status'],'success');self.assertEqual(report['analysis_completion'],'not_completed')
        self.assertEqual(report['facts'][0]['record_evidence_status'],'verified');self.assertTrue(all(r['verdict']=='not_checked' for r in report['ledger']))

    def test_transport_refusal_does_not_activate_prepared_sources(self):
        def model(*a,**kw):ACTIVE.get().stop('input_cap')
        result,steps=self.run_agent(model)
        self.assertEqual(result['status'],'success');self.assertFalse(result['output_object']['facts'])
        self.assertEqual(result['output_object']['analysis_completion'],'not_completed')
        self.assertEqual(steps[-1]['attempts'],0)
        self.assertTrue(all(row['verdict']=='not_checked' for row in result['output_object']['ledger']))

    def test_no_medications_na_and_cancellation_permission_not_success(self):
        self.meta['skill_config_json']['material_plan']=plan([declaration('record.original_pages',{'pages':[1]})])
        draft=copy.deepcopy(self.draft);draft['ledger']=[]
        result,_=self.run_agent(lambda *a,**kw:self.response(draft));self.assertEqual(result['status'],'success')
        self.assertEqual(result['output_object']['ledger_status'],'not_applicable');self.assertNotIn('未取用药清单',result['output'])
        self.assertEqual(self.run_agent(lambda *a,**kw:self.response(),cancelled=lambda:True)[0]['status'],'cancelled')
        self.tools.executors['patient_record_read_original']=lambda args:(_ for _ in ()).throw(HTTPException(403,'forbidden'))
        with self.assertRaises(HTTPException):self.run_agent(lambda *a,**kw:self.response())


class BudgetTests(unittest.TestCase):
    def test_batches_qa_and_kb_share_limits(self):
        for names in (['search_skill_kb']*3,['patient_record_qa']*2):
            with self.assertRaises(BudgetExceeded):RunBudget().supplement(names)
        budget=RunBudget();budget.kb();budget.kb();budget.supplement(['search_skill_kb'])
        with self.assertRaises(BudgetExceeded):budget.supplement(['search_skill_kb'])
        budget=RunBudget();budget.supplement(['patient_record_qa'])
        with self.assertRaises(BudgetExceeded):budget.supplement(['patient_record_qa'])

    def test_retry_nested_attempts_and_missing_usage(self):
        budget=RunBudget()
        for _ in range(5):budget.reserve({'messages':['x']},outer=True)
        with self.assertRaises(BudgetExceeded):budget.reserve({},outer=True)
        for _ in range(6):budget.reserve({'messages':['qa']},outer=False)
        with self.assertRaises(BudgetExceeded):budget.reserve({},outer=False)
        self.assertEqual(budget.attempts,11);self.assertGreater(budget.total_tokens,0)
        reserved=RunBudget();n=reserved.reserve({});reserved.reconcile(n,{})
        self.assertEqual(reserved.total_tokens,n)
        with budget_scope(reserved):self.assertIs(ACTIVE.get(),reserved)
        self.assertIsNone(ACTIVE.get())

    def test_first_input_trims_declared_blocks_before_attached_files(self):
        from app.services.material_blocks.runtime import select_materials
        def packet(block_id, n, gaps=()):
            return dict(block_id=block_id, items=[dict(entry_id=f'm{i}', name='药品', source_role='order', classification='drug', text='药'*400) if block_id == 'record.medications' else dict(text='药'*400) for i in range(n)], originals=[],
                coverage=dict(expected_count=n, delivered_count=n, pending_count=0), gaps=list(gaps),
                delivery=dict(material_id=block_id, payload_hash='0'*64, chars=0), source_refs=[])
        outside = dict(code='supplement_medications_outside_ledger')
        materials = [packet('record.medications', 4), packet('knowledge.topic_search', 4),
                     packet('supplementation.patient_data', 4, [outside])]
        meds, basis, attached = select_materials(materials, 'p', 'u', [], RunBudget(dict(max_prompt_tokens=4000)))
        # Declaration order is keep priority; the attached file shrinks last.
        self.assertLess(len(basis['items']), 4)
        self.assertEqual(len(attached['items']), 4)
        self.assertNotIn('drug_names', basis)
        meds, basis, attached = select_materials(materials, 'p', 'u', [], RunBudget(dict(max_prompt_tokens=1300)))
        self.assertEqual((len(meds['items']), len(basis['items'])), (4, 0))
        self.assertLess(len(attached['items']), 4)
        self.assertIn(outside, attached['gaps'])
        self.assertEqual(attached['gaps'][-1]['code'], 'first_input_budget')


class TransportBudgetTests(unittest.TestCase):
    def test_outer_http_retries_count_and_refuse_before_post(self):
        from dataclasses import replace
        from app.core.config import get_settings
        from app.llm.registry_runtime import ChatCompletionTarget
        from app.services import patient_record_models as models, general_task_service as tasks
        settings=replace(get_settings(),llm_enabled=True,llm_mock_mode=False,llm_retry_attempts=8)
        target=ChatCompletionTarget(settings=settings,task_name=models.SKILL_RUN_TASK,
            source_context={'source_kind':'general_run','source_id':'run','run_id':'run'},
            model_name='qwen3.8-27b',api_base='http://fixture/v1',api_key='test-only',registry_mode='true',
            qwen36_thinking_mode='disabled',qwen36_thinking_source='patient_record_required',
            resolved=SimpleNamespace(capability='chat',provider_id='fixture',provider_name='fixture',
                api_base_fingerprint='fixture',model_id='fixture',model_alias='qwen3.8-27b',config_version=1))
        client=MagicMock();client.__enter__.return_value=client
        client.post.side_effect=httpx.ReadTimeout('fixture')
        budget=RunBudget({'max_outer_model_attempts':2})
        with patch.object(tasks,'get_settings',return_value=settings),patch.object(models,'skill_run_target',return_value=target),\
             patch.object(tasks.httpx,'Client',return_value=client),patch('app.llm.registry_runtime.record_chat_completion_attempt'),\
             patch.object(tasks.time,'sleep'),budget_scope(budget):
            with self.assertRaises(BudgetExceeded):tasks._call_llm_with_tools([{'role':'user','content':'fixture'}],[],patient_record_run_id='run',max_tokens=16384)
        self.assertEqual(client.post.call_count,2);self.assertEqual(budget.outer_attempts,2)
        self.assertGreater(budget.total_tokens,0)
        self.assertEqual(client.post.call_args.kwargs['timeout'].read,360)
        self.assertEqual(client.post.call_args.kwargs['json']['max_tokens'],16384)
        # A later request still obeys the remaining run budget, with no retry added.
        short = RunBudget(clock=lambda:880, started=0)
        client.post.reset_mock()
        with patch.object(tasks,'get_settings',return_value=settings),patch.object(models,'skill_run_target',return_value=target), \
             patch.object(tasks.httpx,'Client',return_value=client),patch('app.llm.registry_runtime.record_chat_completion_attempt'), \
             patch.object(tasks.time,'sleep'),budget_scope(short):
            with self.assertRaises(BudgetExceeded):
                tasks._call_llm_with_tools([{'role':'user','content':'fixture'}],[],patient_record_run_id='run',max_tokens=16384)
        self.assertEqual(client.post.call_args.kwargs['timeout'].read,20)

    def test_nested_structured_http_retry_budget_and_usage(self):
        from app.llm.client import LLMClient
        from app.services.document_dual_layer_rag_service import DocumentRagAnswerabilityResult
        from app.services.llm_registry_service import ResolvedProvider
        resolved=ResolvedProvider(provider_id='p',provider_name='fixture',api_base='http://fixture',api_key='test-only',
            api_base_fingerprint='fixture',model_id='m',model_alias='qwen',model_name='qwen3.8-27b',
            capability='chat',task_name='document_rag_answerability',config_version=1)
        client=object.__new__(LLMClient)
        client.settings=SimpleNamespace(model_registry_enabled='true',llm_max_tokens=2000,llm_reasoning_split=False,
            llm_retry_attempts=8,llm_retry_backoff_seconds=0,llm_timeout_seconds=30,llm_enable_thinking=False,
            default_model_version='fixture')
        response=Mock(status_code=200)
        response.json.return_value={'choices':[{'finish_reason':'stop','message':{'content':json.dumps({
            'resolved_claims':[],'unresolved_claims':[]})}}],'usage':{'prompt_tokens':321}}
        client._http=Mock();client._http.post.side_effect=[httpx.ReadTimeout('fixture'),response]
        budget=RunBudget({'max_qa_model_attempts':2})
        def invoke():return client.call_structured(task_name='document_rag_answerability',context={'question':'q'},
            output_model=DocumentRagAnswerabilityResult,model_override='qwen3.8-27b',deterministic=True,
            exact_resolved=resolved,thinking_mode_override='disabled',source_context_override={'source_kind':'patient_record','source_id':'v'})
        with patch('app.llm.client.load_prompt',return_value='fixture'),patch.object(client,'_record_attempt_audit'),\
             patch('app.llm.client.time.sleep'),budget_scope(budget):
            invoke()
            with self.assertRaises(BudgetExceeded):invoke()
        self.assertEqual(client._http.post.call_count,2);self.assertEqual(budget.qa_attempts,2)
        self.assertGreater(budget.total_tokens,321);self.assertEqual(budget.outer_attempts,0)
