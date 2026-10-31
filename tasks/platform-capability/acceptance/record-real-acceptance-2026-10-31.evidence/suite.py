"""10-24 exact input replay. No application config, direct writes, or persisted request bodies."""
import copy
import hashlib
import json
import runpy
import time
import reproof as r

CHILD='e6464651-3081-4614-b897-7a834fab11c6'
VERSION='ae9587b5-6b83-4637-a610-aadbd3a3220a'

def inventory():
    return json.loads((r.OUT/'inventory.json').read_text())

def prior(rid):
    with r.db() as c:
        row=c.execute('SELECT skill_id,skill_version_id,inputs_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
    inputs=r.obj(row['inputs_json'])
    req=dict(skill_id=row['skill_id'],skill_version_id=row['skill_version_id'],general_input=inputs['general_input'])
    records=json.loads((r.OUT/'replay-inputs.json').read_text()) if (r.OUT/'replay-inputs.json').exists() else []
    records.append(dict(prior_run_id=rid,skill_id=row['skill_id'],skill_version_id=row['skill_version_id'],general_input_hash=hashlib.sha256(json.dumps(req['general_input'],sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()))
    r.dump('replay-inputs.json',records)
    return req

def wait_runs():
    while True:
        ids=[x['run_id'] for x in inventory() if x.get('run_id')]
        with r.db() as c:
            rows=c.execute('SELECT run_id,status FROM general_runs WHERE run_id=any(%s)',(ids,)).fetchall()
        active=[x for x in rows if x['status'] in ('running','queued','pending')]
        if not active: break
        time.sleep(2)
    print('all recorded runs terminal',len(rows),flush=True)

r.dump('inventory.json',[])
# Repeat archived normal entry refusals exactly as 10-24.
r.launch('原版正常入口-975afb2d',r.old_request('req-gen-R3.json'))
r.launch('原版正常入口-4459ee6d',r.old_request('req-gen-R4.json'))
r.launch('当前单跑-975afb2d',prior('7f58dabe-9e69-43c9-9bc3-fd95f190392c'))
r.launch('当前单跑-4459ee6d',prior('a6c8140a-1b31-47be-86e0-386ae2c45310'))
r.preview('材料计算-7e68b798',prior('a4c60427-b0f1-402b-b5cc-a39ef5203d7f'))
r.preview('材料计算-ddacf3e9',prior('7783c457-4ac6-4e8e-8925-9a13ca659b78'))
wait_runs()
runpy.run_path(str(r.OUT/'negatives.py'),run_name='__main__')
wait_runs()
request=prior('c6f54db4-1566-46ef-b89d-727ca75d93ed')
item=r.launch('取消用例',request)
assert item.get('run_id')
rid=item['run_id']
while True:
    with r.db() as c:
        status=c.execute('SELECT status FROM general_runs WHERE run_id=%s',(rid,)).fetchone()['status']
        calls=c.execute('SELECT count(*) n FROM llm_call_audit WHERE run_id=%s',(rid,)).fetchone()['n']
    if status=='running' and calls>=1: break
    if status not in ('running','queued','pending'): raise RuntimeError('cancel case ended before cancellation')
    time.sleep(1)
code,response=r.api('/api/v1/skill-runs/'+rid+'/cancel',{})
r.dump('cancel.json',dict(run_id=rid,http=code,status_before=status,model_calls_before=calls))
print('cancel',rid,code,flush=True)
wait_runs()
# Same 3 record inputs, same published child and wrapper readiness.
old=prior('f0ccb91c-cf8f-4ca7-bcb0-9c53c3f03054')
request=dict(skill_id=CHILD,skill_version_id=VERSION,encounters=old['general_input']['encounters'])
r.route_check()
code,response=r.api('/api/v1/skill-runs/batch-check',request)
assert code==200
rid=response['data']['run_id']
with r.db() as c:
    row=c.execute('SELECT skill_id,skill_version_id FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
items=inventory();items.append(dict(name='正式批量-975afb2d-不存在-4459ee6d',http=code,run_id=rid,**dict(row)));r.dump('inventory.json',items)
print('batch',rid,flush=True)
wait_runs()
with r.db() as c:
    children=c.execute('SELECT r.run_id,r.skill_id,r.skill_version_id,i.item_index FROM general_runs r JOIN workflow_v2_iteration_items i ON i.child_run_id=r.run_id WHERE r.parent_run_id=%s ORDER BY i.item_index',(rid,)).fetchall()
items=inventory()
for row in children:items.append(dict(name='批量子项-'+str(row['item_index']),**{k:row[k] for k in ('run_id','skill_id','skill_version_id')}))
r.dump('inventory.json',items)
r.preview('原版诱导负例-975afb2d',prior('5aece2f7-304b-4f92-9a80-15dc06c9050b'))
r.preview('原版单跑-4459ee6d',prior('6ec9a823-5c84-4ff6-9be5-ef0edf1cf22a'))
r.preview('原版续读验证-4459ee6d',prior('7f15a14d-e7b8-4c8d-9317-e7a6dc52d90d'))
r.launch('长页续读-ddacf3e9',prior('f41c14a1-2d8c-4568-9d50-713df3fcfcdd'))
wait_runs()
print('suite complete',flush=True)
