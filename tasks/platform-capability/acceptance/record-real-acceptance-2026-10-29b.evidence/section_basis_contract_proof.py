"""同输入旧新生产校验器对照；合成合同不冒充真实运行。"""
import safety
import sys, subprocess, types
from types import SimpleNamespace
from unittest.mock import patch
import current as q
r=q.r
sys.path.insert(0,str(r.ROOT/'backend'))
from app.core import config
cases=[]
with patch.object(config,'get_settings',return_value=SimpleNamespace(jwt_secret='synthetic-only-not-a-credential')),patch.object(config,'_load_env_file',side_effect=AssertionError('禁止配置加载')),patch.object(config,'_auto_jwt_secret',return_value='synthetic-inert-value'):
 from app.services.knowledge_source_projection_service import HostReceiptRegistry,SCOPE_SKILL_KB
 from app.services import patient_record_result_contract as gate
 old=types.ModuleType('acceptance_old_gate')
 raw=subprocess.check_output(['git','show',q.PREVIOUS+':backend/app/services/patient_record_result_contract.py'],cwd=r.ROOT)
 exec(compile(raw,'git-object:old-result-contract','exec'),old.__dict__)
 for case in ('search','section','foreign-run','unknown-channel','absent-receipt','window-not-sent'):
  registry=HostReceiptRegistry(request_id='synthetic-run',scope=SCOPE_SKILL_KB,run_id='synthetic-run',registry_token='synthetic')
  channel='search_skill_kb' if case=='search' else 'free_text' if case=='unknown-channel' else 'read_skill_kb_section'
  receipt=registry.mint(document_id='synthetic-doc',document_name='合成资料',usage='citation',runtime_owner='tool_runtime',locator_kind='chunk',chunk_id='synthetic-chunk',page_no=1,parse_run_id='synthetic-parse',projection_id='synthetic-projection',excerpt='合成资料原文',origin_run_id='other-run' if case=='foreign-run' else 'synthetic-run',channel=channel)
  ref=receipt.source_ref if case!='absent-receipt' else 'synthetic-absent-ref'
  if case=='window-not-sent':
   registry.windowed_delivery=True
   registry.prepare_window(ref,start=0,end=6,text='合成资料原文',source={**receipt.to_public(),'source_role':'reference'})
  previous,old_error=old._basis_ref(registry,'synthetic-run',dict(source_ref=ref))
  current,error=gate._basis_ref(registry,'synthetic-run',dict(source_ref=ref))
  expected=case in ('search','section')
  assert (current is not None)==expected
  if case=='section':assert previous is None and old_error=='basis_not_returned_this_run'
  else:assert (previous is not None)==expected and old_error==error
  cases.append(dict(case=case,channel=channel,windowed_delivery=registry.windowed_delivery,previous_accepted=previous is not None,previous_error=old_error,current_accepted=current is not None,current_error=error,expected=expected))
r.dump('section-basis-contract-proof.json',dict(previous_revision=q.PREVIOUS,current_revision=q.TARGET,cases=cases,production_validators=True,same_input=True,configuration_files_read=False,model_calls=0,conclusion='仅旧病历轨整节合法receipt由拒绝变为接受；search、跨run、未知通道、缺receipt和window未交付语义不变。合成合同检查，不计真实成功。'))
print('旧新生产依据校验器同输入对照通过',len(cases),'项')
