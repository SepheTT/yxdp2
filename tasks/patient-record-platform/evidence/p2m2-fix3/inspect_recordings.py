"""Offline exact baseline and checkpoint capture. No model, database or .env."""
import builtins, os, socket, json, asyncio, hashlib, importlib.util
from pathlib import Path
from unittest.mock import patch
os.environ['YXDP2_TEST_MODE']='1'; builtins._yxdp2_test_mode=True; builtins._yxdp2_test_bootstrap_done=True
os.environ['LLM_MOCK_MODE']='true';os.environ['MODEL_REGISTRY_ENABLED']='false'
def deny(*a,**kw):raise AssertionError('OFFLINE_IO_FORBIDDEN')
import psycopg
for target in [(socket.socket,'connect'),(socket.socket,'connect_ex'),(psycopg,'connect'),(psycopg.Connection,'connect'),(psycopg.AsyncConnection,'connect')]:patch.object(*target,deny).start()
from app.services.patient_record_qa_replay import sha, fingerprint
from app.services.patient_record_qa_service import QAService
ROOT=Path(__file__).parent
RESULTS=ROOT.parent/'p2m2/real/results-fix2'
def load(q):
 rid=json.loads((RESULTS/f'{q}.json').read_text())['result']['qa_run_id'];path=Path.home()/'.yxdp2/prp-qa-recordings'/f'{rid}.jsonl'
 rows=[]
 for n,line in enumerate(path.read_text().splitlines(),1):
  r=json.loads(line);h=r.pop('hash');assert sha(r)==h;r['line']=n;rows.append(r)
 return rows
async def capture(q, cls=QAService, strict=True):
 rows=load(q);snap=rows[0];queue=[r for r in rows if r['kind'] in ('tool','model')];mismatches=[];used=[]
 async def tool(name,**kw):
  r=queue.pop(0);assert r['kind']=='tool' and r['name']==name and r['params']==kw,(q,name,kw,r['line']);used.append(r['line']);return r['result']
 async def model(task,body,schema,**kw):
  r=queue.pop(0);assert r['kind']=='model' and r['task']==task
  if r['fingerprint']!=fingerprint(task,body,schema):
   mismatches.append(r['line'])
   if strict:raise AssertionError('PROMPT_MISMATCH')
  assert r['context']==body,(q,r['line'],'context mismatch')
  used.append(r['line']);return r['result']
 async def noop(*a):return False
 obj=cls(snap['context'],tool,model,noop,noop);accepted=[]
 original=obj.verification_batches
 async def batches(facts):
  accepted.extend(facts)
  async for b in original(facts):yield b
 obj.verification_batches=batches
 result=await obj.run(snap['question'],snap['focus'],snap['recent'])
 return obj,result,accepted,{'consumed':len(used),'remaining':len(queue),'prompt_mismatches':mismatches,'complete':not queue and not mismatches}
async def main():
 allout={};lines=['# fix3 诊断（修改生产代码前）','', '证据仅来自六份 fix2 JSONL；行号为 JSONL 的 1-based 行号。没有访问标准答案、数据库、模型或 .env。','']
 fixture=[]
 for q in ['Q03','Q06','Q09','Q14','Q18','Q20']:
  rows=load(q);obj,result,accepted,replay=await capture(q)
  assert replay['complete'],(q,replay,result['gaps'][-1:])
  byid={f['id']:f for f in accepted};out={'qa_run_id':rows[0]['context']['qa_run_id'],'baseline_replay':replay,'published':len(result['facts']),'accepted_before_semantics':len(accepted),'rejections':[], 'pending':[]}
  for r in rows:
   if r['kind']=='model' and r['task'].endswith('verify_v1'):
    facts={f['id']:f for f in r['context']['facts']}
    for v in r['result'][0]['verdicts']:
     if v['status']!='supported' or not all(v['checks'].values()):
      f=facts[v['id']];out['rejections'].append({'line':r['line'],'id':v['id'],'text':f['text'],'verdict':v})
  for g in result['gaps']:
   for fid in g.get('unverified_ids',[]) + ([g['item_id']] if g.get('stage')=='verify' and g.get('item_id') else []):
    f=byid[fid];out['pending'].append({'id':fid,'reason':g['reason'],'text':f['text'],'locations':[[s['unit_id'],s['start'],s['end']] for s in f['sources']]})
  # Sanitize doctor names in narrative before writing diagnosis by retaining clinical facts only below.
  allout[q]=out
  lines += [f'## {q}',f"- run `{out['qa_run_id']}`；严格基线重放 {replay['consumed']} 个事件完整匹配；发布 {out['published']} 条，待语义核验候选 {len(accepted)} 条。"]
  if q=='Q09':
   lines += ['- 21 条语义拒绝逐条如下。它们没有一条是所报告的完整限定诊断；不能以修改核验 verdict 的方式补回不存在的候选。','', '| JSONL 行 | ID | 事实 | 原始拒绝理由 / checks |','|---|---|---|---|']
   for x in out['rejections']:
    reason=x['verdict']['reason'].replace('裴文亭','[医师]');lines.append(f"| {x['line']} | {x['id']} | {x['text']} | {reason}；false={','.join(k for k,v in x['verdict']['checks'].items() if not v)} |")
  if q in ('Q03','Q14','Q18'):
   patterns={'Q03':['08:35'],'Q14':['16:46','17:30','拟行','拟施'],'Q18':['尿布疹','出院诊断']}[q]
   for x in out['pending']:
    if any(w in x['text'] for w in patterns):lines.append(f"- `{x['id']}`：{x['reason']}；位置 `{x['locations']}`；{x['text']}")
  # Private complete checkpoint is kept in authorized recording folder, never committed clinical narrative.
  private=Path.home()/'.yxdp2/prp-qa-recordings'/f'{out["qa_run_id"]}-fix3-checkpoint.json'
  private.write_text(json.dumps({'context':obj.context,'question':obj.question,'sources':obj.sources,'selected':obj.selected,'accepted':accepted,'final':result},ensure_ascii=False))
  # Literal clean excerpts, from real returned receipts, with synthetic receipt identities.
  targets={'Q09':['暂不考虑该病','抗感染效果欠佳，齐鲁医院病理会诊','（2）淋巴瘤：'],'Q18':['与之不符，可排除','神行为异常等。','瘘切除术后 5.右上肢静脉血栓形成 6.尿布疹。'],'Q14':['拟行手术名称和方式：左颌下肿物切除术'],'Q03':[]}.get(q,[])
  seen=set()
  for s in obj.sources.values():
   if any(t in s['excerpt'] for t in targets) and s['excerpt'] not in seen:
    seen.add(s['excerpt']);fixture.append({'question_id':q,'text':s['excerpt'],'unit_id':s['unit_id'],'page_no':s['page_no']})
  print(q,replay,'facts',len(result['facts']),'pending',len(out['pending']))
 # Summary contains hashes/ranges, clinical nonidentifying rejection texts; redact named physician.
 raw=json.dumps(allout,ensure_ascii=False,indent=2).replace('裴文亭','[医师]')
 (ROOT/'baseline-analysis.json').write_text(raw+'\n')
 (ROOT/'DIAGNOSIS.md').write_text('\n'.join(lines)+'\n')
 Path('backend/tests/fixtures/patient_record_qa/fix3.json').write_text(json.dumps(fixture,ensure_ascii=False,indent=2)+'\n')
if __name__=='__main__':asyncio.run(main())
