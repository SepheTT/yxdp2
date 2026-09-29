"""293-row fix11 audit. Sample coordinates below are evidence, never runtime rules.
Run offline.py before first. Raw patient text stays in /tmp; checked-in ledger is redacted.
"""
import collections, json, re
from pathlib import Path
OUT=Path(__file__).parent; B=OUT.parents[1]
def read(p): return json.loads(Path(p).read_text())
def norm(v):return re.sub(r'\s+','',str(v or ''))
def sig(d):return (d['page'],d['dimension'],tuple(sorted((k,norm(v)) for k,v in d['gold']['fields'].items())))
LABELS={
 'matrix':'清点矩阵多列合成一个值', 'shared':'并列检验合成一个名称',
 'absent_lab':'模型未输出所需单项检验', 'absent_basic':'模型未输出所需基本字段',
 'fragment':'检验表字段分散且未组成有效候选', 'mismatch':'已有输出但字段不匹配或不完整',
 'gate':'证据或覆盖门禁拒绝', 'counter':'日计数行被横表规则跳过',
 'exclude':'旧判定剔除', 'policy':'计数范围规则排除'}
rows=[]
for sample in ['s4','s5']:
 x=read(f'/tmp/prp-fix12-before-{sample}.json'); ds=read(B/f'evidence/m4-fix11/real-score/disagreements/{sample}.json')
 pages=read(B/'evidence/m4-fix11/real-score/metrics.json')[sample]['电子版完整页（验收线适用）']['pages']
 adj=read(B/f'evaluation/adjudication-draft/{sample}.json');old=read(B/f'evidence/m4-electronic-v2/{sample}/disagreements/{sample}.json')
 ad={sig(d):(d['id'],adj[d['id']]) for d in old if d.get('gold') and d['id'] in adj}
 calls_path=Path.home()/f'.yxdp2/storage-prp-dev/patient_record_facts/{dict(s4="d1010d2a650f463981f34e72e80d3ecb",s5="75ca7e2f417347ab91dda42c2cb9166a")[sample]}/calls.jsonl'
 recorded=[json.loads(line) for line in calls_path.read_text().splitlines()]
 for d in ds:
  if d['type']!='missed' or d['page'] not in pages or not(d['dimension']=='basic_info' or sample=='s4' and d['dimension']=='lab_result'):continue
  g=d['gold']['fields'];p=d['page'];name=g['name'];base=re.split('[（(]',norm(name))[0];v=norm(g.get('value',g.get('result')));judge=ad.get(sig(d));chosen=[];note=''
  overrides={('s4',1,'地址'):['1:blocks:32','1:blocks:33'],('s4',4,'淋巴细胞计数(LY)'):['4:blocks:27','4:blocks:28'],('s5',1,'第几次住院'):['1:blocks:7'],('s5',13,'康复科医生办公室电话'):['13:blocks:9','13:blocks:10'],('s4',47,'抗核糖体P蛋白抗体'):['47:blocks:68','47:blocks:92'],('s4',63,'追溯条码'):['63:blocks:0','63:blocks:1'],('s4',63,'包类型'):['63:blocks:3','63:blocks:5'],('s4',79,'住院号'):['79:blocks:7','79:blocks:8'],('s4',79,'其他特殊情况及处理'):['79:blocks:17','79:blocks:18']}
  forced=overrides.get((sample,p,name))
  if p==2 and name in ['手术及操作编码','手术类型','是否日间手术']:forced=['2:tables:0']
  if sample=='s4' and p==38:forced=['38:blocks:13','38:blocks:'+('16' if '6%' in v else '17')]
  if sample=='s4' and p==12 and not g.get('report_time') and d['dimension']=='lab_result':forced=['12:blocks:41']
  for w in x['work']:
   for a in w['atoms']:
    if a['page_no']!=p:continue
    units={a['unit_id'],*(b['unit_id'] for b in a.get('joined_sources',[]))}
    if forced:score=10 if units.intersection(forced) and (p!=2 or a['row_no']==4) else 0
    else:score=(4 if norm(name) in norm(a['text']) else 3 if base and base in norm(a['text']) else 0)+(1 if v and v in norm(a['text']) else 0)
    if score>=3:chosen.append((score,w,a))
  if chosen:chosen=[(w,a) for score,w,a in chosen if score==max(t[0] for t in chosen)]
  assert chosen or judge and judge[1]['verdict'] in ['system_correct','not_countable'],(sample,p,name)
  cause='absent_basic' if d['dimension']=='basic_info' else 'absent_lab'
  if judge and judge[1]['verdict'] in ['system_correct','not_countable']:cause='exclude'
  elif sample=='s4' and p==62 and '（' in name:cause='matrix'
  elif sample=='s4' and p in [4,6,12] and g.get('result')=='正常' and g.get('report_time') in ['2026年01月07日','2026年01月12日']:cause='shared'
  elif any(w['kind']=='horizontal' for w,a in chosen):cause='counter'
  elif sample=='s4' and d['dimension']=='lab_result' and p in [30,31,33,37,38,39,40,41,47]:cause='fragment'
  elif sample=='s4' and p==29 and d['dimension']=='lab_result':cause='gate' if name in ['CD163','CD8'] else 'mismatch'
  elif sample=='s4' and p==78 and name in ['钾','钠','氯','CO2']:cause='gate'
  elif sample=='s4' and p==78 and name.startswith('乙肝'):cause='mismatch'
  elif sample=='s4' and (p==4 and name=='淋巴细胞计数(LY)' or p in [31,35,36] and name=='检测系统' or p==1 and name=='特级护理'):cause='mismatch'
  elif sample=='s5' and p==1 and name=='第几次住院':cause='mismatch'
  elif sample=='s5' and p==34:cause='policy'
  if cause=='fragment':note='原页/CSV有字段；工作项保留文本碎片。模型输出未把名称、结果及其关联组成可发布的同一候选，不等于单元未送达。'
  if sample=='s4' and p==47 and name=='抗核糖体P蛋白抗体':note+=' CSV写作“抗核醣体P蛋白抗体”，不能按候选的“糖”静默改字；旧判定仍为gold_correct。'
  if cause=='matrix':note='同一行四个非空时点合成一个basic_info.value；原有事实只覆盖一个计数位置。'
  if cause=='shared':note='observations实际返回逗号/顿号连接的name及共同结果，非未送达。'
  if cause=='absent_lab':note='终点事实为未输出单项；不推断模型内部动机。整段exam_report存在不证明维度竞争导致漏抽。'
  if cause=='gate':note='FIELD_NOT_IN_EXCERPT（跨物理行结果）' if p==29 else 'COVERAGE_INVALID：同一ref同时返回facts与needs_review；原门禁正确拒绝。'
  if cause=='counter':note='horizontal投影只处理已定义观察行，日计数行未投影；此路径无模型调用。'
  if sample=='s5' and p==37:note='横表日期轴不完整，走table；该行extract回no_fact，不能计入前两页的规则跳过。'
  if cause=='policy':note='模型已输出；not_counted以评估量表文档范围排除非IDENTITY_NAMES基本信息，非证据缺失。'
  if sample=='s4' and p==49:note='主请求admin格式异常；覆盖本页的缩小请求回no_fact。另一个缩小请求的同号输出对应后页，不归给本页。'
  # Add the original same-baseline result/ref/unit fragments; do not infer any
  # clinical relationship outside this physical row.
  if cause=='fragment':
   boxes=[a['coordinates'].get('bbox') for w,a in chosen]
   nearby=set()
   for u in x['snapshot']['units']:
    b=u['coordinates'].get('bbox')
    if u['page_no']==p and b and any(z and min(b[3],z[3])-max(b[1],z[1])>=.5*min(b[3]-b[1],z[3]-z[1]) for z in boxes):nearby.add(u['unit_id'])
   for w in x['work']:
    for a in w['atoms']:
     if a['unit_id'] in nearby and not any(b['atom_id']==a['atom_id'] for _,b in chosen):chosen.append((w,a))
  entries=[]
  for w,a in chosen:
   details=[]
   for c in x['calls']:
    if c['work_index']!=w['work_index']:continue
    refs=[u['ref'] for u in c['context'].get('units',[]) if norm(u['text'])==norm(a['text'])]
    if not refs:continue
    # Multiple equal strings may belong to other pages in a retry. A full batch
    # is exact; ambiguous retry strings are exposed as alternatives, not proof.
    outcomes={k:[r for r in c.get('result',{}).get(k,[]) if r in refs] for k in ['no_fact','failed','needs_review']}
    candidates=[f for f in c.get('result',{}).get('facts',[]) if f['ref'] in refs]
    summaries=[]
    for f in candidates:
     fields=f['fields'];summaries.append({'ref':f['ref'],'dimension':f['dimension'],'field_keys':sorted(fields),'name':fields.get('name'),**({'result':fields.get('result')} if f['dimension']=='lab_result' else {})})
    lines=[i+1 for i,r in enumerate(recorded) if r.get('request_hash')==c['request_hash'] and r.get('prompt_hash')==c['prompt_hash']]
    details.append({'task':c['task'],'request_hash':c['request_hash'],'prompt_hash':c['prompt_hash'],'record_lines':lines,'matching_text_refs':refs,'returned':summaries,'statuses':outcomes,'error':c.get('error')})
   rejects=[{'error':r['error'],'cause':r['cause'],'dimension':r['candidate']['dimension'],'name':r['candidate']['fields'].get('name')} for r in x['invalid'] if r['candidate']['atom_id']==a['atom_id']]
   published=[{'fact_id':f['fact_id'],'dimension':f['dimension'],'fields':f['fields'] if f['dimension']=='lab_result' else {'name':f['fields'].get('name')},'quality':f['quality']} for f in x['facts'] if f['atom_id']==a['atom_id']]
   entries.append({'work_index':w['work_index'],'kind':w['kind'],'unit_id':a['unit_id'],'row_no':a['row_no'],'atom_id':a['atom_id'],'bbox':a['coordinates'].get('bbox'),'joined_units':[b['unit_id'] for b in a.get('joined_sources',[])],'model_calls':details,'gate_rejections':rejects,'published':published})
  rows.append({'sample':sample,'id':d['id'],'page':p,'dimension':d['dimension'],'name':name,'gold_location':d['gold'].get('location'),'old_id':judge[0] if judge else None,'verdict':judge[1]['verdict'] if judge else '未判定','cause':cause,'note':note,'image':f'~/.yxdp2/prp-gold/pages/{sample}/p{p:03}.png','transcription':f'backend/tests/fixtures/patient_record_facts/eval_pages/{sample}/content_units.csv','entries':entries})
assert len(rows)==293
counts={c:sum(r['cause']==c for r in rows) for c in LABELS}
(OUT/'missed-ledger.json').write_text(json.dumps({'counts':counts,'labels':LABELS,'rows':rows},ensure_ascii=False,indent=2)+'\n')
md=['# fix11 逐条诊断索引','','原文位置以页图和 CSV unit_id 为准；行号为零基。完整请求哈希、calls.jsonl 行号、模型返回字段与拒绝记录见 missed-ledger.json。文本相同的缩小请求可能包含后页，不能单凭同文归因。','','|样例/页|评分id|字段|旧判定|原因|工作项/单元/行|','|---|---|---|---|---|---|']
for r in rows:
 md.append('|'+ '|'.join([r['sample']+'/p'+str(r['page']),r['id'],r['name'],r['verdict'],LABELS[r['cause']],'; '.join(str(e['work_index'])+'/'+e['unit_id']+('/r'+str(e['row_no']) if e['row_no'] is not None else '') for e in r['entries'])])+'|')
(OUT/'MISSED.md').write_text('\n'.join(md)+'\n')
print(counts)
print(collections.Counter(r['verdict'] for r in rows))
