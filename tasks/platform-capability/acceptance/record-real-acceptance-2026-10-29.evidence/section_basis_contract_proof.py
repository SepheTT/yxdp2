"""纯合成对照：同一宿主登记条件，仅切换工具通道，调用生产依据校验器。"""
import safety
import sys
from types import SimpleNamespace
from unittest.mock import patch
import current as q
r=q.r
sys.path.insert(0,str(r.ROOT/'backend'))
from app.core import config
cases=[]
with patch.object(config,'get_settings',return_value=SimpleNamespace(jwt_secret="synthetic-only-not-a-credential")),patch.object(config,'_load_env_file',side_effect=AssertionError('禁止配置加载')),patch.object(config,'_auto_jwt_secret',return_value='synthetic-inert-value'):
 from app.services.knowledge_source_projection_service import HostReceiptRegistry,SCOPE_SKILL_KB
 from app.services.patient_record_result_contract import _basis_ref,_REFERENCE_CHANNELS
 for channel in ('search_skill_kb','read_skill_kb_section'):
  registry=HostReceiptRegistry(request_id='synthetic-run',scope=SCOPE_SKILL_KB,run_id='synthetic-run',registry_token='synthetic')
  receipt=registry.mint(document_id='synthetic-doc',document_name='合成资料',usage='citation',runtime_owner='tool_runtime',locator_kind='chunk',chunk_id='synthetic-chunk',page_no=1,parse_run_id='synthetic-parse',projection_id='synthetic-projection',excerpt='合成资料原文',origin_run_id='synthetic-run',channel=channel)
  basis,error=_basis_ref(registry,'synthetic-run',dict(source_ref=receipt.source_ref))
  cases.append(dict(channel=channel,windowed_delivery=registry.windowed_delivery,receipt_present=registry.get(receipt.source_ref) is not None,same_run=receipt.origin_run_id==registry.run_id,same_registry=receipt.registry_id==registry.registry_id,runtime_owner=receipt.runtime_owner,basis_accepted=basis is not None,error_code=error,channel_allowed=channel in _REFERENCE_CHANNELS))
assert cases[0]['basis_accepted'] and not cases[1]['basis_accepted'] and cases[1]['error_code']=='basis_not_returned_this_run'
r.dump('section-basis-contract-proof.json',dict(cases=cases,production_validator=True,only_channel_changed=True,configuration_files_read=False,model_calls=0,conclusion='新增整节读取返回的非windowed宿主receipt被生产_basis_ref通道白名单拒绝；对照search通道在相同条件通过。与两轮真实已交付依据拒绝互证。',owner_refs=['backend/app/services/deep_agent_tool_runtime_service.py:2505','backend/app/services/deep_agent_tool_runtime_service.py:2659','backend/app/services/patient_record_result_contract.py:287','backend/app/services/patient_record_result_contract.py:309']))
print(cases)
