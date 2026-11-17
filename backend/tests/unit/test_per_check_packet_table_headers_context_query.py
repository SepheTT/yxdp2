"""Synthetic headers, successful context query inputs, unchanged citation gate."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
from pathlib import Path
import importlib.util
import json,unittest
from unittest.mock import patch
from app.services import per_object_scope_service as scope
from app.services.per_check_packet_input import PacketInput,staged_registry
from app.services.per_check_packet_retrieval import build_packet_query,MAX_QUERY_CHARS
from app.services.tool_runtime.registry import ToolDispatchResult
from app.services.tool_loop_budget import ToolLoopBudget
from app.services.knowledge_source_projection_service import HostReceiptRegistry,SCOPE_SKILL_KB
from app.services.check_items_contract import resolve_item_basis
from app.services.tool_runtime.document_delivery import DocumentDelivery
from tests.unit import test_per_check_packet_record_context as context_fixtures

class HeadersContextQuery(unittest.TestCase):
 def table(self,header=True):
  text='Column A Column B\nSynthetic value'
  registry=HostReceiptRegistry(request_id='r',scope=SCOPE_SKILL_KB,run_id='r');registry.windowed_delivery=True
  src=dict(source_ref='ref',start=0,end=len(text),source_role='object',source_kind='record',general_run_id='r',page_no=1,unit_id='u')
  registry.prepare_window('ref',start=0,end=len(text),text=text,source=src);registry.return_window('ref')
  item=dict(text=text,source=src,table_rows=[dict(row_no=1,start=text.index('Synthetic'),end=len(text))],table_header='Column A Column B' if header else '')
  host=SimpleNamespace(conn=None,cancelled=lambda:False,loop_budget=ToolLoopBudget(SimpleNamespace()),run_id='r',registry=registry,delivery=SimpleNamespace(expected={'o':dict(sources=[dict(page_no=1,unit_id='u',row_no=1)])}),dispatch=lambda *a:ToolDispatchResult(dict(items=[item])),returned=lambda *a:None)
  snap=dict(object_collection='medication_entries',object_ids=['o'],objects=[dict(object_id='o',sources=host.delivery.expected['o']['sources'])])
  return host,snap,item
 def test_header_window_and_missing_header_gap_do_not_guess_first_row(self):
  for header in [True,False]:
   host,snap,_=self.table(header)
   data=PacketInput(SimpleNamespace(item_input=host,item_snapshot=snap,run_id='r')).read(snap['objects'][0],dict(input_scope=dict(complete_object=True)),lambda:None)
   self.assertEqual([r['text'] for r in data['originals']],['Synthetic value','Column A Column B'] if header else ['Synthetic value'])
   self.assertEqual(data['gaps'],[] if header else ['packet_table_header_unavailable'])
   self.assertTrue(all(not w['actually_sent'] for w in data['windows']['windows']))
 def test_header_is_subject_to_original_actual_send_gate(self):
  host,snap,_=self.table()
  rows,gaps=scope.original_rows(host,snap,lambda:None)
  self.assertFalse(gaps)
  registry=staged_registry('r',list(host.registry.delivery_windows.values()));delivery=DocumentDelivery(registry,None,[])
  basis=[dict(source_ref='ref',quote='Column A Column B')]
  with patch('app.services.check_items_contract.authorize_source',return_value=None):
   accepted,rejected=resolve_item_basis(basis,registry=registry,run_id='r',context={},conn=None,delivery=delivery)
   self.assertFalse(accepted);self.assertTrue(rejected)
   delivery.input_sent([dict(role='user',content=json.dumps(dict(originals=rows[0]['rows'])))])
   accepted,rejected=resolve_item_basis(basis,registry=registry,run_id='r',context={},conn=None,delivery=delivery)
   self.assertTrue(accepted);self.assertFalse(rejected)
 def test_bound_reader_serves_explicit_header_only_inside_the_read_window(self):
  from app.services.tool_runtime.bound_record_reader import BoundRecordReader
  from app.services import patient_record_tools as originals
  raw=dict(html='<table><tr><th>Column A</th><th>Column B</th></tr><tr><td>Synthetic</td><td>value</td></tr></table>')
  unit=dict(unit_id='u',unit_type='table',table_ref=dict(raw_structure=raw))
  self.assertEqual(originals.table_header(unit,'Column A Column B\nSynthetic value','table_text'),'Column A Column B')
  reader=BoundRecordReader(None,SimpleNamespace(run_id='r',user_id='actor',encounter_context={}))
  context=dict(general_run_id='r',encounter_id='e',version_id='v',parse_run_id='p',document_id='d',directory=dict(document_structure=dict(status='complete'),items=[]))
  source=dict(source_ref='ref',start=0,end=32)
  with patch.object(reader,'authorize',return_value=(context,{},{})),patch.object(reader,'selection',return_value=[(1,'u')]),patch.object(reader,'page',return_value=dict(units=[unit],page=dict(quality_grade='good'))),patch('app.services.patient_record_run_context.new_qa_context',return_value=({'qa_run_id':'q','general_run_id':'r','user_id':'actor'},None,None)),patch('app.services.patient_record_run_context.revalidate'),patch('app.services.patient_record_qa_evidence.register',return_value=source),patch('app.services.patient_record_qa_evidence.mark_returned'):
   full=reader.read(dict(representation='table_text',max_chars=100))
   self.assertEqual(full['items'][0]['table_header'],'Column A Column B')
   part=reader.read(dict(representation='table_text',max_chars=5))
   self.assertEqual(part['items'][0]['table_header'],'')
  unit['table_ref']['raw_structure']['html']=raw['html'].replace('<th>','<td>').replace('</th>','</td>')
  self.assertEqual(originals.table_header(unit,'Column A Column B\nSynthetic value','table_text'),'')
 def test_query_context_is_successful_declared_original_only_and_fixed_order(self):
  sel=context_fixtures.selector()
  check=dict(source_quote='Ⅰ\nCheck',input_scope=dict(fields=[sel]))
  fields=[dict(selector=sel,values=[dict(originals=[' Value Ａ\n'],value='derived')]),dict(selector=dict(sel,field_key='other'),values=['foreign'])]
  built=build_packet_query(check,fields,[],{},object_scope=dict(text=' Scope '),object_name=' Object Ｂ ')
  self.assertEqual(built['query'],'I Check Scope Value A Object B')
  self.assertEqual(built['gaps'],[])
  self.assertNotIn('derived',built['query']);self.assertNotIn('foreign',built['query'])
 def test_prepare_once_before_query_then_stage_from_cache_without_duplicate_fields(self):
  helper=context_fixtures.RecordContextTests();owner,budget=helper.owner();resource=helper.resource()
  context_fields=owner.query_fields(resource,lambda:None)
  built=build_packet_query(resource['check'],context_fields,[],{},object_name='Synthetic object')
  self.assertIn(helper.text,built['query'])
  self.assertEqual(len(helper.calls),1)
  owner.append(resource,budget,{},lambda:None)
  self.assertEqual(len(helper.calls),1)
  self.assertEqual(resource['input']['record_context'][0]['logical_preparations'],1)
  self.assertNotIn('context_preparations',resource['input'])
  self.assertFalse(resource['input']['fields'])
  next_resource=helper.resource();owner.query_fields(next_resource,lambda:None);owner.append(next_resource,budget,{},lambda:None)
  self.assertEqual(next_resource['input']['record_context'][0]['logical_preparations'],0)
  self.assertTrue(all(not w['actually_sent'] for w in next_resource['input']['windows']['windows']))
 def test_unavailable_or_unreliable_context_never_enters_query(self):
  for docs,text in [([], 'Target: value'),(None,'unrelated')]:
   helper=context_fixtures.RecordContextTests();owner,budget=helper.owner(docs,text)
   r=helper.resource();self.assertEqual(owner.query_fields(r,lambda:None),[])
   owner.append(r,budget,{},lambda:None)
   self.assertTrue(r['input']['record_context'][0]['gap'])
  helper=context_fixtures.RecordContextTests();owner,_=helper.owner()
  dispatch=owner.host.dispatch
  def bad(*a):
   p=dispatch(*a);p.payload['items'][0]['source']['citation_eligible']=False;return p
  owner.host.dispatch=bad
  self.assertEqual(owner.query_fields(helper.resource(),lambda:None),[])
 def test_query_cap_includes_context_and_object_after_normalization(self):
  sel=context_fixtures.selector();check=dict(source_quote='x',input_scope=dict(fields=[sel]))
  fields=[dict(selector=sel,values=[dict(originals=['ｙ'*(MAX_QUERY_CHARS-2)])])]
  self.assertEqual(len(build_packet_query(check,fields,[])['query']),MAX_QUERY_CHARS)
  with self.assertRaisesRegex(ValueError,'packet_query_input_cap'):build_packet_query(check,fields,[],object_name='z')
 def test_test_draft_changes_exactly_authorized_declarations(self):
  path=Path(__file__).resolve().parents[3]/'tasks/platform-capability/per-check-packet-table-headers-context-query.evidence/draft_context.py'
  spec=importlib.util.spec_from_file_location('packet_draft_supplement',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
  from app.services.per_check_packet_contract import FieldSelector
  sel=context_fixtures.selector();sel['field_key']='incision_category'
  saved=dict(version_label='base',output_schema=dict(result_contract=dict(checks=[dict(check_id=k,input_scope=dict(complete_object=True,fields=[deepcopy(sel)] if k=='selection' else [])) for k in ['selection','duration','first_dose_timing','pediatric_dose']])))
  before=deepcopy(saved)
  for kinds in [[],['给药记录']]:
   payload=module.supplemented_payload(saved,kinds)
   checks={c['check_id']:c for c in payload['output_schema']['result_contract']['checks']}
   self.assertEqual(checks['duration']['input_scope']['fields'],[sel])
   timing=checks['first_dose_timing']['input_scope']['fields']
   self.assertEqual(bool(timing),bool(kinds))
   for c in checks.values():
    for s in c['input_scope']['fields']:FieldSelector.model_validate(s)
   self.assertIn('测试资料 Claude 代确认',payload['version_label'])
  self.assertEqual(saved,before)
