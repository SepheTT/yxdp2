import ast,json,subprocess,hashlib
from pathlib import Path
p=Path(__file__).parent
original_launcher=(p/'launch_live.py').read_text()
# Reuse only local payload construction, never the earlier launch/sentinel section.
ns={'__file__':str(p/'launch_live.py')}
exec(original_launcher.split("script='INPUT='")[0],ns)
data=ns['data'];data['preflight_only']=False
rows=[json.loads(line) for line in (p/'remaining-results.jsonl').read_text().splitlines()]
data['saved']={str(r['number']):r for r in rows if r['type']=='retrieval_saved' and r['number'] in (16,17,20)}
script='INPUT='+repr(data)+'\n'+(p/'live_measure.py').read_text().split('for label,query in')[0]+(p/'read_unattempted.py').read_text()
compile(script,'unattempted','exec')
with (p/'unattempted-started.json').open('x') as f:json.dump({'sha256':hashlib.sha256(script.encode()).hexdigest(),'arms':[[16,'old'],[17,'new'],[20,'old']],'model_call_limit':0},f)
with (p/'unattempted-results.jsonl').open('w') as out,(p/'unattempted-results.stderr').open('w') as err:
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','-i','/Users/ryan/Downloads/id_rsa','-p','22322','root@123.182.124.194','docker','exec','-i','medai-os-prod-backend-1','python','-B','-'],input=script,text=True,stdout=out,stderr=err)
print('exit',r.returncode)
