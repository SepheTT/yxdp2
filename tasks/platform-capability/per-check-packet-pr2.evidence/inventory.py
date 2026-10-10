import os,json,urllib.request,urllib.error
from pathlib import Path
base='http://127.0.0.1:8000'
output={}
try:
 payload=json.dumps(dict(username=os.environ['STUDIO_USER'],password=os.environ['STUDIO_PASS'])).encode()
 req=urllib.request.Request(base+'/api/v1/auth/login',data=payload,headers={'Content-Type':'application/json'})
 login=json.load(urllib.request.urlopen(req))
 data=login.get('data',login); credential=data.get('access_token') or data.get('token')
 for label,path in [('products','/api/v1/skill-platform/products'),('methods','/api/v1/skill-normalize/method-types'),('capabilities','/api/v1/skill-normalize/capabilities'),('skills','/api/v1/skills'),('packages','/api/v1/skills/packages'),('knowledge','/api/v1/kb/documents'),('rules','/api/v1/rule-assets/collections'),('runtime','/api/v1/skills/runtime-capability-catalog')]:
  try:
   req=urllib.request.Request(base+path,headers={'Authorization':'Bearer '+credential})
   data=json.load(urllib.request.urlopen(req)).get('data')
   output[label]={'status':'available','count':len(data) if isinstance(data,list) else None}
   if isinstance(data,dict):
    output[label]['counts']={k:len(v) for k,v in data.items() if isinstance(v,list)}
  except urllib.error.HTTPError as exc:output[label]={'status':exc.code}
 req=urllib.request.Request(base+'/api/v1/skills/2b37e769-dfcf-42e3-8e2c-32dddb510e1c/versions',headers={'Authorization':'Bearer '+credential})
 versions=json.load(urllib.request.urlopen(req))['data']
 if isinstance(versions,dict):versions=versions.get('items',versions.get('versions',[]))
 selected=next(v for v in versions if (v.get('skill_version_id') or v.get('version_id'))=='b4407a2e-1636-4a59-b1a9-a47032c681d7')
 def obj(v):return json.loads(v) if isinstance(v,str) else v or {}
 schema=obj(selected.get('output_schema_json',selected.get('output_schema')))
 cfg=obj(selected.get('skill_config_json',selected.get('skill_config')))
 checks=(schema.get('result_contract') or {}).get('checks',[])
 output['requested_draft']={'version_id':'b4407a2e-1636-4a59-b1a9-a47032c681d7','is_published':selected.get('is_published'),
  'packet_declared':'packet_execution' in cfg,'scope_declared':'object_scope' in cfg,'checks':len(checks),
  'missing_input_scope':[c['check_id'] for c in checks if not c.get('input_scope')],
  'missing_source_quote':[c['check_id'] for c in checks if not c.get('source_quote')]}
 excepted=False
except Exception as exc:output={'status':'inventory_unavailable','error_type':type(exc).__name__}
Path(__file__).with_name('inventory.json').write_text(json.dumps(output,ensure_ascii=False,indent=2))
print(json.dumps(output,ensure_ascii=False))
