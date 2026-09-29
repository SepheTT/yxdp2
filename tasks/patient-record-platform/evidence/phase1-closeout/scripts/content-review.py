#!/usr/bin/env python3
# 用法：python3 content-review.py init|score
# init生成冻结108页人工核对表；Claude对照原页逐块填写results/quality-review.json后运行score。
# 预期每页均签名、打印/手写/数值/单位分别计数，边界P/R和类型>=95%，无无提示关键错误。
# 不调用模型、不恢复暂停的M4评分；空白/缺页/未签名必须失败，不能自动推定内容正确。
import json,pathlib,sys,hashlib
p=pathlib.Path(__file__).resolve().parent.parent/'results';p.mkdir(exist_ok=True)
file=p/'quality-review.json'
scope={'s1':list(range(1,50)),'s2':list(range(1,18)),'s3':sorted(set(range(25,47))|{1,10,14,16,18,24,53,55,60,62,63,67,69,74,82,85,86,91,108,110})}
if sys.argv[1]=='init':
 if file.exists():raise SystemExit('已存在核对表，拒绝覆盖')
 rows=[]
 for sample,pages in scope.items():
  for page in pages:rows.append({'sample':sample,'page':page,'reviewer':'','original_image':'','block_evidence_file':'','user_spotcheck':'','unreadable':[], 'recognition':{k:{'correct':None,'total':None} for k in ['打印','手写','数值','单位']},'boundary':{'tp':None,'fp':None,'fn':None},'type':{'correct':None,'confirmed':None,'unknown':None},'critical_wrong_without_warning':None,'known_failures_checked':[]})
 file.write_text(json.dumps(rows,ensure_ascii=False,indent=2));print('已生成108页待填表，尚未验收');sys.exit()
rows=json.loads(file.read_text());expected={(s,n) for s,ns in scope.items() for n in ns}
assert len(rows)==len(expected) and {(r['sample'],r['page']) for r in rows}==expected,'冻结清单被改动'
metrics={};blocking=[]
for s in scope:
 rs=[r for r in rows if r['sample']==s];totals={k:[0,0] for k in ['打印','手写','数值','单位']};tp=fp=fn=correct=confirmed=unknown=0
 for r in rs:
  assert r['reviewer'] and r['original_image'] and r['block_evidence_file'],'缺逐页原图复核签名/证据'
  assert pathlib.Path(r['original_image']).is_file() and pathlib.Path(r['block_evidence_file']).is_file(),'核对附件不存在'
  for k,v in r['recognition'].items():
   assert isinstance(v['total'],int) and isinstance(v['correct'],int) and 0<=v['correct']<=v['total']
   totals[k][0]+=v['correct'];totals[k][1]+=v['total']
  for obj in [r['boundary'],r['type']]:assert all(isinstance(v,int) and v>=0 for v in obj.values())
  tp+=r['boundary']['tp'];fp+=r['boundary']['fp'];fn+=r['boundary']['fn'];correct+=r['type']['correct'];confirmed+=r['type']['confirmed'];unknown+=r['type']['unknown']
  assert isinstance(r['critical_wrong_without_warning'],int)
  if r['critical_wrong_without_warning']:blocking.append([s,r['page'],'关键错误无提示'])
  if not r['user_spotcheck']:blocking.append([s,r['page'],'用户抽查记录待补（允许引用全局抽查记录）'])
 precision=tp/(tp+fp) if tp+fp else None;recall=tp/(tp+fn) if tp+fn else None;accuracy=correct/confirmed if confirmed else None
 metrics[s]={'recognition':totals,'boundary_precision':precision,'boundary_recall':recall,'type_accuracy':accuracy,'unknown':unknown,'unknown_ratio':unknown/(confirmed+unknown) if confirmed+unknown else None}
 if any(v is None or v<.95 for v in [precision,recall,accuracy]):blocking.append([s,'边界或类型不达标'])
# 附件必须列真实块ID、预期/实际边界与类型；同页多份/吞并/连续护理/水印四项必须显式复核。
required={'水印漏识别','未知文书吞并','同页多报告','连续护理误拆'}
checked={v for r in rows for v in r['known_failures_checked']}
if not required<=checked:blocking.append(['已知失败案例未全核对',sorted(required-checked)])
result={'metrics':metrics,'blocking':blocking,'review_sha256':hashlib.sha256(file.read_bytes()).hexdigest(),'M4':'按约定暂停，不计通过'}
(p/'quality-score.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));print(json.dumps(result,ensure_ascii=False));sys.exit(bool(blocking))
