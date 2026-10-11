"""Read only sample inventory; exact originals remain private until cleanup."""
from preflight import *
from copy import deepcopy
import re
PRIVATE=ROOT/'.private-local-rules'
def sha(v):return hashlib.sha256((v if isinstance(v,bytes) else json.dumps(v,sort_keys=True,ensure_ascii=False,default=str).encode())).hexdigest()
def main():
    from app.core.database import get_conn,loads_json
    prior=Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppipacket/tasks/platform-capability/ppi-per-check-packet-trial.evidence/selection.json')
    previous=json.loads(prior.read_text())['selected'];allowed={x['prescription_no'] for x in previous}
    hist=json.loads((Path.home()/'.yxdp2/ppi-general/round11/continuation/comparison-data.json').read_text())['rows']
    history=[x for x in hist if x['dataset']=='old60' and x['index'] in allowed]
    gold=json.loads((Path.home()/'.yxdp2/ppi-gold/claude-provisional-v6.json').read_text())['items']
    codes={'合理':'no_concern','不合理':'issue','需人工':'manual_required'}
    samples=[]
    with get_conn() as c:
        c.execute('SET TRANSACTION READ ONLY')
        for h in sorted(history,key=lambda x:x['index']):
            frozen=c.execute('SELECT frozen_input_json,result_json FROM workflow_v2_iteration_items WHERE parent_run_id=%s',(h['parent_run_id'],)).fetchall()
            fi=next(loads_json(x['frozen_input_json'],{}) for x in frozen if loads_json(x['result_json'],{}).get('child_run',{}).get('run_id')==h['run_id'])
            text='\n'.join(x.get('original_text') or '；'.join(f'{k}：{v}' for k,v in x['fields'].items()) for x in fi['rows'])
            features=dict(bid=bool(re.search(r'\bbid\b|每日两次|每日2次',text,re.I)),iv=bool(re.search('静脉|注射|ivgtt|ivdrip',text,re.I)),clopidogrel=bool(re.search('氯吡格雷',text)),
                omeprazole=bool(re.search('奥美拉唑|埃索美拉唑',text)),duration_gt3=any(int(m[1])>3 for m in re.finditer(r'(\d+)\s*(?:天|日)',text)),
                explicit_no_indication=bool(re.search('无.*适应证|无.*指征|无.*诊断',text)))
            g=next(x for x in gold if int(x['序号'])==h['index'])
            samples.append(dict(prescription_no=h['index'],expected_code=codes[g['判定']],baseline_run_id=h['run_id'],parent_run_id=h['parent_run_id'],
                frozen_object=fi,original=text,original_sha256=sha(text.encode()),features=features))
        version=c.execute('SELECT sv.*,s.execution_profile,s.skill_scope,s.capability_type,s.applicable_review_type FROM skill_versions sv JOIN skills s ON s.skill_id=sv.skill_id WHERE skill_version_id=%s',(BASE,)).fetchone()
        if not version['is_published']:raise RuntimeError('base_not_published')
    PRIVATE.mkdir(mode=0o700,exist_ok=False)
    with open(PRIVATE/'prepared.json','w',opener=lambda p,f:os.open(p,f,0o600)) as f:json.dump(dict(version=version,samples=samples),f,ensure_ascii=False,default=str)
    summary=dict(previous_selection_sha256=sha(prior.read_bytes()),base_version_sha256=sha(version),sample_inventory=[{k:s[k] for k in ('prescription_no','expected_code','original_sha256','features')} for s in samples])
    (HERE/'sample-inventory.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    print(json.dumps(summary,ensure_ascii=False))
if __name__=='__main__':
    try:main()
    except Exception as e:print(json.dumps(dict(error_type=type(e).__name__,error_hash=sha(str(e)))));sys.exit(1)
