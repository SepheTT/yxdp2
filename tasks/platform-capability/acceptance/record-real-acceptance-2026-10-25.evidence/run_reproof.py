"""重放 10-24 的冻结输入，仅新建本轮运行，不修改已有资产。"""
import json
import time
import reproof as r
from checks import check

PREVIOUS = json.loads((r.OUT.parent/'record-real-acceptance-2026-10-24.evidence/inventory.json').read_text())
EXCLUDED = ('a5dec031', 'b60704db', '9e0f61b1')

def request_for(name):
    old = next(it for it in PREVIOUS if it['name'] == name)
    with r.db() as c:
        inputs = r.obj(c.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (old['run_id'],)).fetchone()['inputs_json'])
    return dict(skill_id=old['skill_id'], skill_version_id=old['skill_version_id'],
                general_input=inputs['general_input'])

def inventory():
    return json.loads((r.OUT/'inventory.json').read_text())

def validate(run_id):
    assert not run_id.startswith(EXCLUDED)
    result = check(run_id)
    if result.get('report_present') and result.get('version_prefix'):
        assert result['binding_matches_output'], '报告绑定错误，停止取证'
        assert not result['citation_failures'], '引用失败，停止取证'
        assert result['basis'].get('total', 0) == result['basis'].get('passed', 0), '依据核对失败，停止取证'
        assert all(b['consistent'] for b in result['coverage']['blocks']), '材料覆盖不自洽，停止取证'
        assert all(x.get('verified') is True for x in result['computations'] if x['status']=='computed'), '确定性计算核对失败，停止取证'
        assert not any(result['ledger'][k] for k in ('missing','extra','duplicates')), '台账核对失败，停止取证'
    print('核对',run_id,result['status'],result.get('completion'),result.get('citations'),flush=True)

def wait_runs(ids):
    for _ in range(800):
        with r.db() as c:
            rows=c.execute('SELECT run_id,status FROM general_runs WHERE run_id=any(%s)',(ids,)).fetchall()
        if all(x['status'] not in ('running','queued') for x in rows):
            for rid in ids: validate(rid)
            return
        time.sleep(3)
    raise RuntimeError('本轮运行超时；不取消，停止编排')

def launch(name):
    return r.launch(name,request_for(name))['run_id']

def preview(name):
    r.preview(name,request_for(name))
    item=next(it for it in inventory() if it['name']==name)
    wait_runs([item['run_id']])

def cancel():
    rid=launch('取消用例')
    observed=[]
    for _ in range(100):
        with r.db() as c:
            row=c.execute('SELECT status,(SELECT count(*) FROM llm_call_audit WHERE run_id=%s) calls FROM general_runs WHERE run_id=%s',(rid,rid)).fetchone()
        observed.append(row['status'])
        if row['status']=='running' and row['calls']>=1: break
        if row['status'] not in ('running','queued'): raise RuntimeError('取消前已结束，需人工判断')
        time.sleep(1)
    status,response=r.api('/api/v1/skill-runs/'+rid+'/cancel',{})
    r.dump('cancel.json',dict(run_id=rid,http=status,observed_statuses=sorted(set(observed))))
    assert status==200
    wait_runs([rid])
    with r.db() as c:
        row=c.execute('SELECT status,output_object_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
    assert row['status']=='cancelled' and not r.obj(row['output_object_json'])

def batch():
    records=r.dataset()
    request=dict(skill_id='e6464651-3081-4614-b897-7a834fab11c6',
        skill_version_id='ae9587b5-6b83-4637-a610-aadbd3a3220a',
        encounters=[records['R3'],dict(encounter_id='reproof_missing_encounter',version_id='reproof_missing_version'),records['R4']])
    r.route_check()
    status,response=r.api('/api/v1/skill-runs/batch-check',request)
    assert status==200, '批量入口拒绝'
    rid=response['data']['run_id']
    with r.db() as c: row=c.execute('SELECT skill_id,skill_version_id FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
    items=inventory();items.append(dict(name='正式批量-975afb2d-不存在-4459ee6d',run_id=rid,**dict(row)));r.dump('inventory.json',items)
    print('批量父运行',rid,flush=True)
    wait_runs([rid])
    with r.db() as c:
        children=c.execute('SELECT run_id,skill_id,skill_version_id FROM general_runs WHERE parent_run_id=%s ORDER BY created_at',(rid,)).fetchall()
    items=inventory()
    with r.db() as c:
        for x in children:
            version=c.execute('SELECT version_id FROM encounter_run_bindings WHERE run_id=%s',(x['run_id'],)).fetchone()['version_id']
            index=0 if version==records['R3']['version_id'] else 2
            items.append(dict(name='批量子项-'+str(index),**dict(x)))
    r.dump('inventory.json',items)
    wait_runs([x['run_id'] for x in children])

def main():
    if not (r.OUT/'inventory.json').exists():r.dump('inventory.json',[])
    # 原版本正常入口的 archived 拒绝也重新记录。
    for name in ('原版单跑-4459ee6d','原版诱导负例-975afb2d'):
        old_request=request_for(name)
        r.launch('归档正常运行拒绝-'+name,old_request)
    ids=[launch('当前单跑-975afb2d'),launch('当前单跑-4459ee6d')]
    wait_runs(ids)
    preview('材料计算-7e68b798')
    preview('材料计算-ddacf3e9')
    # 负例脚本只用正常本机 API；模块导入即执行。
    import negatives
    boundary=[it['run_id'] for it in inventory() if it['name']=='101项边界-全不存在记录']
    wait_runs(boundary)
    cancel()
    batch()
    preview('原版诱导负例-975afb2d')
    preview('原版单跑-4459ee6d')
    preview('原版续读验证-4459ee6d')
    rid=launch('长页续读-ddacf3e9');wait_runs([rid])
    print('全部真实运行及常规负例已结束',flush=True)

if __name__=='__main__':main()
