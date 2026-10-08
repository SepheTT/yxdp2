"""Live local authoring with the middle inventory and a read-only dependency snapshot.

Production tool loop, selection checks, compiler and frozen fixture assertions.
Only directory discovery and the exact remote dependency lookup are snapshot-backed;
no remote business rows are imported or changed. No audit/health persistence.
"""
import json, sys, hashlib
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
from app.core.config import _load_env_file
for p in (Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.env'),Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.env')):
 _load_env_file(p)
from app.core.database import get_conn
from app.services.general_workflow_v2_service import DbDependencyResolver, DependencyUnavailable
from app.services.llm_registry_service import resolve_provider_for_model_name
from scripts.validate_general_authoring_fixtures import QualificationClient, case_workflow_v2_build, case_workflow_v2_revise
import app.llm.client as transport
base=Path('tasks/evidence/authoring-empty-tool-20261008')
catalog=json.loads((base/'middle-before.json').read_text())['catalog']
dep=json.loads((base/'middle-dependency.json').read_text())['dependency']
def resolve_skill(self, *, node_id, skill_id, skill_version_id=None):
 if skill_id!=dep['skill_id'] or skill_version_id not in (None, dep['skill_version_id']):
  raise DependencyUnavailable('workflow_skill_unavailable','not the captured exact published dependency')
 return deepcopy(dep)
with get_conn() as conn:
 conn.execute('SET TRANSACTION READ ONLY')
 resolved=resolve_provider_for_model_name(conn,model_name='qwen3.8-27b',task_name='general_capability_authoring_v1',capability='chat')
 client=QualificationClient(record_health=False)
 original=transport.guarded_post; wire=[]
 def capture(*args, **kwargs):
  response=original(*args, **kwargs); body=response.json()
  wire.append({'finish_reason':body.get('choices',[{}])[0].get('finish_reason'),'message':body.get('choices',[{}])[0].get('message'),'usage':body.get('usage'),'context':json.loads(kwargs['json']['messages'][1]['content']) if len(wire)==0 else None})
  return response
 result={'cases':[],'api_base_fingerprint':hashlib.sha256(resolved.api_base.encode()).hexdigest(),'dependency_source':'read-only middle-machine snapshot','capability_count':len(catalog['resources']['capabilities'])}
 with patch('app.services.runtime_capability_catalog_service.build_runtime_capability_catalog',side_effect=lambda *a,**kw:deepcopy(catalog)),patch('app.services.general_workflow_v2_service.build_workflow_v2_skill_catalog',side_effect=lambda *a,**kw:deepcopy(catalog['resources']['capabilities'])),patch.object(DbDependencyResolver,'resolve_skill',resolve_skill),patch.object(transport,'guarded_post',capture):
  for name,fn in [('workflow_v2_build',case_workflow_v2_build),('workflow_v2_revise',case_workflow_v2_revise)]:
   start=len(wire)
   try:
    result['cases'].append({'case':name,'passed':True,'detail':fn(conn,client,resolved),'round_start':start,'round_end':len(wire)})
   except Exception as exc:
    result['cases'].append({'case':name,'passed':False,'error':f'{type(exc).__name__}: {exc}','round_start':start,'round_end':len(wire)})
 result['wire']=wire; result['rounds']=client.rounds; result['attempts']=client.attempts
 result['passed']=all(c['passed'] for c in result['cases'])
 print(json.dumps(result,ensure_ascii=False,indent=2))
