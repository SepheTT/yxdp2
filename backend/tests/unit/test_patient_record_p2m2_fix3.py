"""QA-only regressions: literal sanitized fix2 recording excerpts, no external I/O."""
from tests.support.patient_record_real_fixture import resolve_real_fixture, LazyRealJSON
import copy
import json
from pathlib import Path
import unittest
from app.services.patient_record_qa_service import QAService, LIMITS, input_bound
from app.services.patient_record_qa_evidence import digest

FIX=LazyRealJSON('patient_record_qa/fix3.json')
def engine():
 return QAService(dict(qa_run_id='r',user_id='u',version_id='v',parse_run_id='p',encounter_id='e'),None,None,None,None)
def source(obj,text,unit='8:blocks:22',ref='s',**kw):
 s={**obj.context,'source_ref':ref,'unit_id':unit,'representation':'full_text','page_no':8,'start':0,'end':len(text),'excerpt':text,'returned':True,'returned_to':'u','citation_eligible':True,'content_hash':digest(text),**kw};obj.sources[ref]=s;return s
def fact(s,text=None,excerpt=None,**kw):
 return dict(text=text or s['excerpt'],citations=[dict(source_ref=s['source_ref'],excerpt=excerpt or s['excerpt'])],candidate_ids=[],corrected=False,uncertainty='',**kw)

class Safety(unittest.TestCase):
 def test_real_qualifiers_never_upgraded(self):
  for item in FIX:
   if not any(w in item['text'] for w in ['暂不考虑','不排除','可排除','暂排除','拟行']):continue
   obj=engine();s=source(obj,item['text']);f=fact(s)
   self.assertTrue(obj.gate(f))
   for word in ['暂不考虑','不排除','可排除','暂排除','拟行']:
    if word in f['text']:
     changed={**f,'text':f['text'].replace(word,'确诊')};self.assertIsNone(obj.gate(changed))
 def test_scope_keeps_qualified_diagnoses_not_pathology_or_admission_date(self):
  from app.services.patient_record_qa_service import question_scope
  q='2月25日术前，医生对颈部包块提出了哪些诊断可能？哪些仍不能确定？'
  for text in ['考虑为感染性肉芽肿性炎，不排除猫抓病','淋巴结炎暂不考虑该病','淋巴瘤目前不能排除','特殊感染所致淋巴结炎不排除']:
   self.assertNotEqual(question_scope(q,text),'irrelevant')
  for text in ['入院日期：2026-02-24','所见：培养无细菌生长；项目：脓液培养及鉴定','项目：免疫组化；所见：CD3(T细胞+)']:
   self.assertEqual(question_scope(q,text),'irrelevant')
 def test_scope_does_not_apply_diagnosis_filter_to_lab_question(self):
  from app.services.patient_record_qa_service import question_scope
  self.assertNotEqual(question_scope('入院记录明确写出了哪些检验结果？','脓液培养及鉴定：培养无细菌生长'),'irrelevant')
 def test_missing_time_does_not_delete_qualified_candidate(self):
  from app.services.patient_record_qa_service import retain_for_reading
  f={'dimension':'diagnosis','fields':{'name':'淋巴瘤','assertion':'不能排除'}}
  self.assertTrue(retain_for_reading('2月25日术前诊断可能',f,'irrelevant'))
 def test_row_start_is_not_compared_to_surgery_start(self):
  from app.services.patient_record_qa_service import question_scope
  self.assertNotEqual(question_scope('手术当天开始的长期医嘱','开始时间：2026-02-26 08:35；停止时间：2026-02-26 11:15；医嘱类别：长期'),'irrelevant')
 def test_same_location_semantic_duplicates_merge_receipts(self):
  obj=engine();text=next(i['text'] for i in FIX if '拟行手术名称' in i['text']);s=source(obj,text)
  s2=source(obj,text,ref='s2');a=fact(s);b=fact(s2,'原记录：'+text)
  result=obj.merge_duplicate_groups([a,b],[['0','1']])
  self.assertEqual(len(result),1);self.assertEqual(len(result[0]['citations']),2)
 def test_distinct_units_or_nonoverlapping_rows_never_merge(self):
  for different_unit in [True,False]:
   obj=engine();s=source(obj,'猫抓病不排除。猫抓病不排除。');s2=source(obj,s['excerpt'],unit='other' if different_unit else s['unit_id'],ref='s2')
   a=fact(s,'猫抓病不排除','猫抓病不排除。');a['citations'][0].update(start=0,end=7)
   b=fact(s2,'猫抓病不排除','猫抓病不排除。');b['citations'][0].update(start=7,end=14)
   self.assertEqual(len(obj.merge_duplicate_groups([a,b],[['0','1']])),2)
 def test_shared_heading_cannot_merge_different_rows(self):
  obj=engine();s=source(obj,'医嘱A\n医嘱B');a=fact(s,'医嘱A','医嘱A');b=fact(s,'医嘱B','医嘱B');h=source(obj,'长期医嘱单',unit='heading',ref='h')
  for f in [a,b]:f['citations'].append({'source_ref':'h','excerpt':h['excerpt']})
  self.assertEqual(len(obj.merge_duplicate_groups([a,b],[['0','1']])),2)
 def test_verification_uses_literal_window_not_whole_large_table(self):
  obj=engine();obj.question='手术什么时候开始和结束？'
  text=('其他记载\n'*1300)+'11 16:46 手术开始\n12 17:30 手术结束\n'+('其他记载\n'*1300)
  s=source(obj,text,representation='table_text');f=fact(s,'16:46 手术开始','11 16:46 手术开始');f.update(id='f1',sources=obj.gate(f))
  body=obj.verify_payload([f]);self.assertLessEqual(input_bound('verify',body),LIMITS['verify'][1])
  for original in body['originals'].values():self.assertEqual(text[original['start']:original['end']],original['excerpt'])
  self.assertIn('16:46',str(body));self.assertIn('17:30',str(body))
 def test_unreturned_wrong_excerpt_and_absence_still_rejected(self):
  obj=engine();s=source(obj,'不排除猫抓病。')
  self.assertIsNone(obj.gate(fact(s,'已确诊猫抓病。')))
  self.assertIsNone(obj.gate(fact(s,excerpt='不排除 猫抓病。')))
  self.assertIsNone(obj.gate(fact(s,'输入未找到猫抓病')))
  s['returned']=False;self.assertIsNone(obj.gate(fact(s)))

class Scheduling(unittest.IsolatedAsyncioTestCase):
 async def test_round_robin_documents_before_second_fragment(self):
  obj=engine();obj.question='入院初步诊断与出院诊断及鉴别诊断';obj.categories=['diagnosis']
  obj.context['directory']={'items':[{'document_id':d,'document_type':t,'unit_ids':[u],'start_unit_id':u,'start_page':i+1} for i,(d,t,u) in enumerate([('a','入院记录','a'),('b','出院记录','b'),('c','首次病程记录','c')])]}
  pieces=[]
  for d in ['a']*10+['b','c']:
   s=source(obj,'诊断：颅内出血恢复期。',unit=d,ref=str(len(pieces)),record_document_id=d)
   pieces.append({'source_ref':s['source_ref'],'start':0,'end':s['end'],'text':s['excerpt']})
  ordered=obj.coverage_order(pieces)
  self.assertEqual({obj.sources[p['source_ref']]['record_document_id'] for p in ordered[:3]},{'a','b','c'})
 async def test_oversized_extraction_is_split_losslessly(self):
  obj=engine();obj.question='诊断';s=source(obj,'不排除猫抓病。'*3000)
  parts=obj.split_originals([{'source_ref':'s','start':0,'end':s['end'],'text':s['excerpt']}], 'extract',lambda p:{'question':obj.question,'originals':p})
  covered=set()
  for p in parts:
   self.assertEqual(s['excerpt'][p['start']:p['end']],p['text']);covered.update(range(p['start'],p['end']))
   self.assertLessEqual(input_bound('extract',{'question':obj.question,'originals':[p],'source_kind':'patient_record','source_id':'v'}),LIMITS['extract'][1])
  self.assertEqual(len(covered),len(s['excerpt']))
 async def test_organization_explicit_irrelevant_removed_unknown_decisions_preserved(self):
  obj=engine();obj.question='列出诊断';s=source(obj,'颅内出血恢复期');s2=source(obj,'出院诊断：尿布疹',ref='s2',unit='other');drafts=[fact(s),fact(s2)]
  async def call(*args):return {'ordered_ids':['0'],'selections':[{'id':'0','decision':'irrelevant'}],'duplicate_groups':[],'clues':[]}
  obj.call=call;actual,_=await obj.organize(obj.question,drafts,[])
  self.assertEqual([f['text'] for f in actual],[drafts[1]['text']])
 async def test_directory_neighbor_reads_include_disease_before_exclusion(self):
  obj=engine();obj.question='鉴别诊断';obj.categories=['diagnosis'];calls=[]
  obj.context['directory']={'items':[{'document_id':'d','document_type':'首次病程记录','unit_ids':['8:blocks:31','8:blocks:32','8:blocks:33','8:blocks:34'],'start_unit_id':'8:blocks:31','start_page':8}]}
  s=source(obj,'与之不符，可排除。 ',unit='8:blocks:34',record_document_id='d')
  async def tool(name,**kw):
   calls.append(kw);u=kw['unit_id'];t='四、鉴别诊断：' if u.endswith('31') else '原文'
   src=source(obj,t,unit=u,ref=u);return {'items':[{'source':src,'text':t}]}
  obj.tool=tool
  await obj.read_document_neighbors([{'source':s,'text':s['excerpt']}])
  self.assertTrue(any(c.get('unit_id')=='8:blocks:32' for c in calls))

class SplitVerification(unittest.IsolatedAsyncioTestCase):
 async def test_large_fact_splits_receipts_instead_of_dropping(self):
  obj=engine();obj.question='原文记载';s=source(obj,'手术记录内容。'*5000)
  f=fact(s);f.update(id='large',sources=obj.gate(f))
  # A concise claim with a deliberately overbroad receipt exercises splitting.
  f['text']='手术记录内容。'
  batches=[b async for b in obj.verification_batches([f])]
  self.assertGreater(sum(map(len,batches)),1)
  self.assertFalse(any(g['reason']=='单项超出输入预算' for g in obj.gaps))
  for b in batches:self.assertLessEqual(input_bound('verify',obj.verify_payload(b)),LIMITS['verify'][1])
  self.assertTrue(all(x['parent_id']=='large' for b in batches for x in b))
 async def test_one_failed_or_missing_piece_blocks_whole_fact(self):
  obj=engine();checks={k:True for k in ['subject','time','value','unit','assertion','record_kind']}
  yes={'status':'supported','checks':checks};no={'status':'unsupported','checks':checks}
  self.assertFalse(obj.all_parts_supported([yes,no],2))
  self.assertFalse(obj.all_parts_supported([yes],2))
  self.assertTrue(obj.all_parts_supported([yes,yes],2))
 async def test_different_locations_repeated_fact_is_annotated_not_merged(self):
  obj=engine();a=fact(source(obj,'不排除猫抓病。'));b=fact(source(obj,'不排除猫抓病。',unit='other',ref='b'))
  self.assertEqual(len(obj.merge_duplicate_groups([a,b],[['0','1']])),2)
  obj.facts=[{**a,'id':'f1','sources':obj.gate(a),'notice':''},{**b,'id':'f2','sources':obj.gate(b),'notice':''}]
  obj.annotate_repeats()
  self.assertEqual(obj.facts[0]['also_seen'],['f2']);self.assertIn('另见',obj.facts[1]['notice'])

class GlobalBudgets(unittest.IsolatedAsyncioTestCase):
 async def test_global_input_output_and_call_ceiling_prevent_dispatch(self):
  from unittest.mock import patch
  from app.services.patient_record_qa_service import BudgetStop
  for field,value,count in [('input_reserved',191000,1),('output_reserved',65000,1),('input_reserved',0,17)]:
   obj=engine();called=[]
   async def noop(*a):return False
   async def model(*a,**kw):called.append(1)
   obj.cancelled=noop;obj.progress=noop;obj.model=model
   obj.calls=[{'input_reserved':0,'output_reserved':0,field:value} for _ in range(count)]
   with patch('app.services.patient_record_qa_service.input_bound',return_value=3000):
    with self.assertRaises(BudgetStop):await obj.call('verify',{})
   self.assertFalse(called)
 async def test_followup_reserves_four_verifications(self):
  from unittest.mock import patch
  from app.services.patient_record_qa_service import BudgetStop
  obj=engine()
  async def noop(*a):return False
  obj.cancelled=noop;obj.progress=noop;obj.calls=[{'input_reserved':95000,'output_reserved':1000}]
  with patch('app.services.patient_record_qa_service.input_bound',return_value=6000):
   with self.assertRaisesRegex(BudgetStop,'保留核验'):await obj.call('followup',{})

class RecordedTargets(unittest.IsolatedAsyncioTestCase):
 async def test_both_0835_orders_are_scheduled_before_deeper_other_document(self):
  obj=engine();obj.question='手术当天开始的长期医嘱都有哪些？'
  obj.context['directory']={'items':[{'document_id':'old','unit_ids':['old'],'document_type':'手术记录'}, {'document_id':'orders','unit_ids':['28:tables:0'],'document_type':'医嘱单（长期）'}]}
  old=source(obj,'已行手术。',unit='old',ref='old');drafts=[]
  for i in range(110):
   f=fact(old);f.update(id=f'old{i}',sources=obj.gate(f));drafts.append(f)
  targets=[x for x in FIX if x['question_id']=='Q03' and '08:35' in x['text']]
  for i,item in enumerate(targets):
   s=source(obj,item['text'],unit=item['unit_id'],ref=f'row{i}');f=fact(s);f.update(id=f'row{i}',sources=obj.gate(f));drafts.append(f)
  batches=[b async for b in obj.verification_batches(drafts)]
  self.assertEqual(len(targets),2)
  self.assertTrue({'row0','row1'}<={f['id'] for b in batches[:4] for f in b})
 async def test_p14_discharge_diagnosis_includes_continued_diaper_rash_line(self):
  obj=engine();obj.question='入院和出院诊断';citations=[]
  for i,item in enumerate(x for x in FIX if x['question_id']=='Q18' and x['page_no']==14):
   s=source(obj,item['text'],unit=item['unit_id'],ref=f's{i}');citations.append({'source_ref':s['source_ref'],'excerpt':s['excerpt']})
  f={'id':'discharge','text':''.join(c['excerpt'] for c in citations),'citations':citations,'candidate_ids':[]}
  f['sources']=obj.gate(f);self.assertTrue(f['sources'])
  batches=[b async for b in obj.verification_batches([f])];payload=obj.verify_payload(batches[0])
  self.assertIn('6.尿布疹',str(payload));self.assertEqual(len(payload['originals']),2)
 async def test_real_surgery_start_end_and_plan_are_not_collapsed(self):
  obj=engine();obj.question='拟行方案、实际手术起止时间';drafts=[]
  for i,item in enumerate(x for x in FIX if x['question_id']=='Q14'):
   s=source(obj,item['text'],unit=item['unit_id'],ref=f's{i}');drafts.append(fact(s))
  self.assertTrue(any('拟行' in f['text'] for f in drafts))
  self.assertTrue(any('16:46' in f['text'] for f in drafts))
  self.assertTrue(any('17:30' in f['text'] for f in drafts))
  # No equivalence was asserted. Similar operation terminology is not deduplication.
  self.assertEqual(len(obj.unique_drafts(drafts)),len(drafts))
