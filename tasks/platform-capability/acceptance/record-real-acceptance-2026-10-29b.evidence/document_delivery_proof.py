"""交付登记专项：真实冻结运行和未命中adapter的隔离差分分列。"""
import safety
import hashlib,json,subprocess,sys,types
from copy import deepcopy
from unittest.mock import patch
from types import SimpleNamespace
import current as q
r=q.r
sys.path.insert(0,str(r.ROOT/'backend'))
from app.core import config
cases=[]
with patch.object(config,'get_settings',return_value=SimpleNamespace()), patch.object(config,'_load_env_file',side_effect=AssertionError('禁止配置文件加载')),patch.object(config,'_auto_jwt_secret',return_value='synthetic-inert-value'):
 from app.services.tool_runtime.document_delivery import DocumentDelivery
 from app.services.knowledge_source_projection_service import HostReceiptRegistry
 from app.services.table_submission_codec import source_refs
 raw=subprocess.check_output(['git','show',q.PREVIOUS+':backend/app/services/tool_runtime/document_delivery.py'],cwd=r.ROOT)
 old=types.ModuleType('acceptance_old_delivery');exec(compile(raw,'git-object:document_delivery.py','exec'),old.__dict__)
 for kind in ('dict-source','string-source','no-source','truncated-prefix','changed-tail','wrong-text','return-only'):
  results=[]
  for cls in (old.DocumentDelivery,DocumentDelivery):
   registry=HostReceiptRegistry(request_id='synthetic-run',run_id='synthetic-run',registry_token='synthetic')
   registry.windowed_delivery=True
   text='合成原文ABCDEFGHIJ';ref='synthetic-reference'
   source=dict(source_ref=ref,start=0,end=len(text),origin_run_id='synthetic-run',source_role='reference')
   registry.prepare_window(ref,start=0,end=len(text),text=text,source=source)
   item=dict(source_ref=ref,content=text)
   if kind=='dict-source':item['source']=source
   elif kind!='no-source':item['source']='合成展示来源'
   payload=dict(ok=True,results=[item]);delivery=cls(registry,None,[])
   delivery.returned('synthetic_reference_read',payload)
   assert not registry.delivery_windows[ref]['actually_sent']
   transport=source_refs(payload,registry,compact=True)
   if kind=='truncated-prefix':transport['results'][0]['content']=text[:6]
   if kind=='changed-tail':transport['results'][0]['content']=text[:6]+'[truncated]'
   if kind=='wrong-text':transport['results'][0]['content']='错'+text[1:]
   if kind!='return-only':
    messages=[dict(role='tool',content=json.dumps(transport,ensure_ascii=False))]
    delivery.input_sent(messages);first=deepcopy(registry.delivery_windows[ref]);delivery.input_sent(messages)
    assert first==registry.delivery_windows[ref]
   w=registry.delivery_windows[ref]
   results.append(dict(returned=w['returned'],actually_sent=w['actually_sent'],sent_ranges=w['sent_ranges']))
  a,b=results
  subset=all(any(lo<=x and y<=hi for lo,hi in b['sent_ranges']) for x,y in a['sent_ranges'])
  assert subset and a==b
  expected=6 if kind in ('truncated-prefix','changed-tail') else 0 if kind in ('wrong-text','return-only') else len(text)
  assert b['sent_ranges']==([[0,expected]] if expected else [])
  cases.append(dict(case=kind,previous=a,current=b,old_windows_subset_current=subset,expected_current_range=True))
proof=[]
items=q.read(r.OUT/'inventory.json')
with r.db() as c:
 for it in items:
  row=c.execute('SELECT status,inputs_json,skill_version_snapshot_json,agent_trace_json,parent_run_id FROM general_runs WHERE run_id=%s',(it['run_id'],)).fetchone()
  if row['status'] in ('running','queued'):continue
  steps=r.obj(row['agent_trace_json']).get('steps',[])
  snap=r.obj(row['skill_version_snapshot_json']);contract=(snap.get('_material_plan_snapshot') or {}).get('record_reading_contract')
  bind=c.execute('SELECT version_id FROM encounter_run_bindings WHERE run_id=%s',(it['run_id'],)).fetchone()
  if not bind:continue
  assert contract in ('skill_loop_v1',None)
  assert not any(s.get('step') in ('bound_document_prefetch','document_delivery_snapshot','check_items_snapshot') for s in steps)
  oldid=it.get('source_run_id')
  if not oldid:
   parent=next(x for x in items if x['run_id']==row['parent_run_id'])
   oldids=c.execute('SELECT g.run_id FROM general_runs g JOIN encounter_run_bindings b USING(run_id) WHERE g.parent_run_id=%s AND b.version_id=%s',(parent['source_run_id'],bind['version_id'])).fetchall();assert len(oldids)==1;oldid=oldids[0]['run_id']
  prev=c.execute('SELECT agent_trace_json FROM general_runs WHERE run_id=%s',(oldid,)).fetchone()
  def intervals(ss,first_only=False):
   out=[]
   for s in ss:
    if s.get('step') not in ('material_model_delivery','material_supplement_delivery'):continue
    if first_only and s.get('step')!='material_model_delivery':continue
    for rr in s.get('record_ranges',[]):
     srcrow=c.execute('SELECT payload_json FROM patient_record_returned_sources WHERE source_ref=%s',(rr['source_ref'],)).fetchone();assert srcrow
     src=r.obj(srcrow['payload_json']);base=src.get('start',0)
     text=src.get('excerpt','')[rr['start']-base:rr['end']-base]
     assert len(text)==rr['end']-rr['start'] and text
     out.append(dict(page_no=src.get('page_no'),start=rr['start'],end=rr['end'],text_sha256=hashlib.sha256(text.encode()).hexdigest()))
    if first_only:break
   return sorted({q.digest(x):x for x in out}.values(),key=q.digest)
  a=intervals(r.obj(prev['agent_trace_json']).get('steps',[]),True);b=intervals(steps,True)
  assert a==b,'首包实际交付范围退化或变化，需分析'
  all_ranges=intervals(steps)
  proof.append(dict(run_id=it['run_id'],source_run_id=oldid,record_reading_contract=contract,adapter='RecordSkillInput' if contract else 'run_record_agent',
    document_delivery_actual_send_events=sum(s.get('step')=='document_delivery_actual_send' for s in steps),
    actually_sent_snapshot_applicable=False,reason='冻结资产未选择bound_document；不能把material_*交付审计冒称document_delivery/v1快照。',
    initial_packet_previous_windows=len(a),initial_packet_current_windows=len(b),initial_packet_equal=True,initial_packet_previous_sha256=q.digest(a),initial_packet_current_sha256=q.digest(b),
    all_actual_ranges_valid=True,current_unique_actual_ranges=len(all_ranges),current_actual_ranges_sha256=q.digest(all_ranges)))
result=dict(previous_revision=q.PREVIOUS,current_revision=q.TARGET,synthetic_differential_cases=cases,all_previous_windows_preserved=all(x['old_windows_subset_current'] for x in cases),
    real_runs=proof,real_initial_packet_unchanged=all(x['initial_packet_equal'] for x in proof),new_adapter_real_coverage=False,
    method='真实运行首包交付source范围/源文hash对上轮逐项比较；所有当前真实交付范围回到PG来源验证；所有最终引用另由checks.py核对。DocumentDelivery采用真实HostReceiptRegistry与生产旧/新adapter、紧凑source_ref投影做7组合成同输入差分，returned不授予引用，精确前缀/错误文本/重复发送分开；合成检查不计8项成功。',
    limitations=['模型后续选择读取的页/次数不同，不能用跨运行总窗口数推断交付回归。','冻结资产不走bound_document/check_items；decision/check_items分支未获当前真实病历运行覆盖，不创建或改资产强行命中。'])
r.dump('document-delivery-proof.json',result)
print('交付专项：真实首包一致',len(proof),'；旧新隔离差分',len(cases),'组，旧窗口无减少；新adapter真实覆盖=False')
