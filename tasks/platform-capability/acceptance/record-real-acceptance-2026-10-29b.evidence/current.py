"""566ddc8d3 修复后增量取证。只重放冻结输入，SQL全部只读，不加载应用配置。"""
import safety
import collections
import hashlib
import json
import subprocess
import sys
import time
import reproof as r
from checks import check

BASE=r.OUT.parent/'record-real-acceptance-2026-10-29.evidence'
ANCESTOR=r.OUT.parent/'record-real-acceptance-2026-10-25f.evidence'
TARGET='566ddc8d360ca0a640ca4a5f7e952fe835963045'
PREVIOUS='c666ecbc803a7d032949518d4e6c66991e1ac632'
ACTIVE=r.Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
def read(p):return json.loads(p.read_text())
def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
def source(name):return next(x for x in reversed(read(BASE/'inventory.json')) if x['name']==name)
def request(name):
    old=source(name)
    with r.db() as c:
        row=c.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(old['run_id'],)).fetchone()
    req=dict(skill_id=old['skill_id'],skill_version_id=old['skill_version_id'],general_input=r.obj(row['inputs_json'])['general_input'])
    assert not req['skill_id'].startswith(('963721a2','b28d80d2'))
    return old,req
def assets(phase):
    ids=sorted({x['skill_version_id'] for x in read(BASE/'inventory.json')})
    with r.db() as c:
        rows=c.execute('SELECT v.skill_version_id,s.status,v.is_published,v.snapshot_digest FROM skill_versions v JOIN skills s USING(skill_id) WHERE v.skill_version_id=any(%s) ORDER BY v.skill_version_id',(ids,)).fetchall()
    r.dump('assets-'+phase+'.json',rows)
def listener(phase):
    raw=subprocess.check_output(['/usr/sbin/lsof','-nP','-iTCP:8000','-sTCP:LISTEN','-Fpc'],text=True)
    pids=[int(x[1:]) for x in raw.splitlines() if x.startswith('p')]
    cwd={str(pid):[x[1:] for x in subprocess.check_output(['/usr/sbin/lsof','-a','-p',str(pid),'-d','cwd','-Fn'],text=True).splitlines() if x.startswith('n')] for pid in pids}
    assert pids and all(str(ACTIVE) in x for x in cwd.values())
    r.dump('listener-'+phase+'.json',dict(port=8000,pids=pids,cwd=cwd))
def snapshot(phase):
    snap=r.snapshot('snapshot-'+phase+'.json')
    assert snap['code_revision']==snap['service_revision']==TARGET and snap['service_dependency_bytes_match']
    paths=['backend/app/services/'+p for p in snap['dependencies']]
    paths+=['backend/app/services/'+p for p in read(ANCESTOR/'runtime-code-hashes.json')]
    paths+=['backend/app/'+p for p in ('api/v1/patient_records.py','api/v1/skills.py','api/v1/skill_runs.py','services/authoring_record_batch_service.py','services/content_release_service.py','services/content_deployment_service.py','services/patient_record_medication_vocabulary.py','services/skill_result_view_service.py','services/skill_run_router_service.py','services/platform_batch_wrapper.py','services/patient_record_run_access.py','services/library_document_chat_service.py','api/v1/chat.py')]
    paths+=subprocess.check_output(['git','diff','--name-only',PREVIOUS,TARGET,'--','backend/app'],cwd=r.ROOT,text=True).splitlines()
    hashes={}
    for path in sorted(set(paths)):
        raw=(r.ROOT/path).read_bytes();deployed=(ACTIVE/path).read_bytes()
        expected=subprocess.check_output(['git','show',TARGET+':'+path],cwd=r.ROOT)
        assert raw==deployed==expected, '部署/工作区/Git对象字节不一致'
        hashes[path]=hashlib.sha256(raw).hexdigest()
    snap['runtime_code_hashes']=hashes
    r.dump('snapshot-'+phase+'.json',snap)
    return snap
def init():
    assert not (r.OUT/'window.json').exists()
    snap=snapshot('before');r.route_check();r.dataset();assets('before');listener('before')
    assert read(r.OUT/'assets-before.json')==read(BASE/'assets-after.json')
    previous=read(BASE/'snapshot-after.json')
    changes=subprocess.check_output(['git','diff','--name-only',PREVIOUS,TARGET,'--','backend','frontend','agent-runtime'],cwd=r.ROOT,text=True).splitlines()
    r.dump('change-impact.json',dict(previous_revision=PREVIOUS,current_revision=TARGET,changed_files=changes,
        changed_dependencies=[p for p,h in snap['dependencies'].items() if previous['dependencies'].get(p)!=h],
        bindings=[dict(binding=b,old_hash=previous['bindings'][b]['implementation_hash'],current_hash=snap['bindings'][b]['implementation_hash'],changed=previous['bindings'][b]['implementation_hash']!=snap['bindings'][b]['implementation_hash']) for b in r.BINDINGS]))
    r.dump('inventory.json',[])
    with r.db() as c:r.dump('window.json',dict(start=c.execute('SELECT now() t').fetchone()['t']))
    print('前检通过：服务/工作区/Git对象字节一致；冻结资产和原四例一致；路由未禁用。',flush=True)
def validate(rid):
    result=check(rid)
    if result.get('report_present') and result.get('version_prefix'):
        assert result['binding_matches_output'] and not result['citation_failures'], '来源绑定错误，停止'
        assert result['basis'].get('total',0)==result['basis'].get('passed',0),'依据核对失败，停止'
        assert all(b['consistent'] for b in result['coverage']['blocks']),'覆盖不自洽，停止'
        assert all(x.get('verified') is True for x in result['computations'] if x['status']=='computed'),'复算失败，停止'
        assert not any(result['ledger'][k] for k in ('missing','extra','duplicates')),'台账错误，停止'
        with r.db() as c:
            row=c.execute('SELECT output_object_json,skill_version_snapshot_json,agent_trace_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            o=r.obj(row['output_object_json']);snap=r.obj(row['skill_version_snapshot_json']);steps=r.obj(row['agent_trace_json']).get('steps',[])
            limits=snap.get('_runtime_limits',{})
            chars=c.execute('SELECT sum(char_length(full_text)) chars FROM document_content_units WHERE parse_run_id=%s',(limits.get('record_text_parse_run_id'),)).fetchone()['chars']
        result['limits']['independent_bound_parse_chars_match']=chars==limits.get('record_text_chars')
        ledger=o.get('ledger',[])
        result['medication_completion']=dict(not_checked_rows=sum(x.get('verdict')=='not_checked' for x in ledger),not_checked_dimensions=sum(d.get('verdict')=='not_checked' for x in ledger for d in x.get('dimensions',{}).values()))
        result['json_parse_errors']=sum(s.get('step')=='material_json_parse_error' for s in steps)
        result['kb_omission_reasons']=dict(collections.Counter(v.get('reason','not_recorded') for s in steps if s.get('step')=='material_medication_kb_delivery' for v in s.get('omitted',[])))
        result['exact_template']=((snap.get('_material_plan_snapshot') or {}).get('template')==dict(id='check_one_record',version=1,variant='general_record_check'))
        r.dump('check-'+rid+'.json',result)
    print(json.dumps(dict(run_id=rid,status=result['status'],completion=result.get('completion'),citations=result.get('citations'),ledger=result.get('ledger'),medication_completion=result.get('medication_completion')),ensure_ascii=False),flush=True)
    return result
def wait(ids):
    for _ in range(600):
        with r.db() as c:rows=c.execute('SELECT run_id,status FROM general_runs WHERE run_id=any(%s)',(ids,)).fetchall()
        if len(rows)==len(ids) and all(x['status'] not in ('running','queued') for x in rows):return [validate(rid) for rid in ids]
        time.sleep(3)
    raise RuntimeError('运行超时，停止编排，不取消运行')
def run(name,mode):
    old,req=request(name);items=read(r.OUT/'inventory.json')
    assert sum(x['name']==name for x in items)<3
    assert not any(x['name']==name and x.get('analysis_completion')=='completed' for x in items)
    if mode=='preview':
        previous_ids={x['run_id'] for x in items}
        r.preview(name,req)
        created=[x for x in read(r.OUT/'inventory.json') if x['run_id'] not in previous_ids and x['name']==name]
        assert len(created)==1
        rid=created[0]['run_id']
    else:rid=r.launch(name,req)['run_id']
    results=wait([rid]);items=read(r.OUT/'inventory.json');it=next(x for x in items if x['run_id']==rid)
    it.update(source_run_id=old['run_id'],request_sha256=digest(req),code_revision=TARGET,attempt=sum(x['name']==name for x in items),status=results[0]['status'],analysis_completion=results[0].get('completion'))
    with r.db() as c:new=r.obj(c.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()['inputs_json'])['general_input']
    assert new==req['general_input'];it['same_general_input']=True
    r.dump('inventory.json',items)
def batch():
    records=r.dataset();old=source('正式批量-975afb2d-不存在-4459ee6d')
    attempt=1+sum(x['name']==old['name'] for x in read(r.OUT/'inventory.json'))
    assert attempt<=3,'批量输入已达3次上限'
    # 请求原单份资产，壳必须复用原冻结已发布版本，禁止现场派生新资产。
    with r.db() as c:
        previous=r.obj(c.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(old['run_id'],)).fetchone()['inputs_json'])
    req=dict(skill_id='e6464651-3081-4614-b897-7a834fab11c6',skill_version_id='ae9587b5-6b83-4637-a610-aadbd3a3220a',encounters=previous['general_input']['encounters'])
    r.route_check();http,response=r.api('/api/v1/skill-runs/batch-check',req)
    assert http==200,'批量入口拒绝'
    rid=response['data']['run_id']
    with r.db() as c:row=c.execute('SELECT skill_id,skill_version_id FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
    assert row['skill_id']==old['skill_id'] and row['skill_version_id']==old['skill_version_id'],'冻结批量资产被替换，停止'
    items=read(r.OUT/'inventory.json');items.append(dict(name='正式批量-975afb2d-不存在-4459ee6d',run_id=rid,**dict(row),code_revision=TARGET,source_run_id=old['run_id'],request_sha256=digest(req),attempt=attempt));r.dump('inventory.json',items)
    wait([rid])
    with r.db() as c:children=c.execute('SELECT run_id,skill_id,skill_version_id FROM general_runs WHERE parent_run_id=%s ORDER BY created_at',(rid,)).fetchall()
    assert len(children)==2
    items=read(r.OUT/'inventory.json')
    for child in children:
        result=validate(child['run_id']);items.append(dict(name='批量子项',**dict(child),code_revision=TARGET,status=result['status'],analysis_completion=result.get('completion'),attempt=attempt))
    r.dump('inventory.json',items)

if __name__=='__main__':
    if sys.argv[1]=='init':init()
    elif sys.argv[1]=='run':run(sys.argv[2],sys.argv[3])
    elif sys.argv[1]=='batch':batch()
    elif sys.argv[1]=='check':validate(sys.argv[2])
