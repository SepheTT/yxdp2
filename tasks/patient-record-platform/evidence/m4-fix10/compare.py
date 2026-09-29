"""Compare exact accepted multiset plus frozen baseline scoring; no model or DB."""
import collections, hashlib, json, subprocess, types
from pathlib import Path
OUT=Path(__file__).parent;ROOT=OUT.parents[3];EVAL=ROOT/'tasks/patient-record-platform/evaluation'
source=subprocess.check_output(['git','show','476a5ceba:tasks/patient-record-platform/evaluation/score_m4.py'],text=True)
scorer=types.ModuleType('frozen_scorer');exec(compile(source,'frozen_score_m4.py','exec'),scorer.__dict__)
scorer.PAGES.update(s4=set(range(1,81)),s5=set(range(1,44)))
coverage=json.loads((OUT.parent/'m4-electronic/transcript-coverage.json').read_text())
report={};lines=['# Fix10 离线重放对比','',
'基线代码476a5ceba；s1使用replay-r17快照与录制，s4/s5使用导出持久化工作项和题述批次录制。调用匹配严格复用Replay的请求hash、提示词hash、顺序耗尽及完整性校验，没有按work_index伪造响应。',
'新增缩小请求未被历史录制覆盖会增加unreplayed；它表示未知恢复结果，不等于旧事实退步。比较先检查完整已接受事实（含出处）的多重集合，再用前后unreplayed页×维度并集排除缺口做同范围候选评分。',
'评分固定使用基线score_m4算法，仅在内存增加s4/s5页范围；不修改并行评分脚本、不采用其尚在修改的规则。无新增人工判定。完整电子页按现有m4-electronic覆盖文件选取，指标不是线上验收。','',
'|样例|原事实→新事实|丢失|新增|匹配录制 前→后|缺失请求 前→后|unreplayed单元 前→后|','|---|---:|---:|---:|---:|---:|---:|']
for sample in ['s1','s4','s5']:
 results={label:json.loads(Path(f'/tmp/prp-fix10-{label}-{sample}.json').read_text()) for label in ['before','after']}
 def key(f):return json.dumps([f['fact_id'],f['fields'],f['normalized'],f['sources']],ensure_ascii=False,sort_keys=True)
 counts={label:collections.Counter(map(key,r['facts'])) for label,r in results.items()}
 lost=sum((counts['before']-counts['after']).values());added=sum((counts['after']-counts['before']).values())
 assert not lost,(sample,lost)
 b,a=results['before'],results['after'];bs,ass=b['stats'],a['stats']
 excluded={(u['page_no'],d) for r in results.values() for u in r['stats']['unreplayed_units'] for d in u['dimensions']}
 gold,covered,_=scorer.load_gold(EVAL,sample);metrics={};electronic={int(p) for p,v in coverage[sample].items() if v['complete'] and v['page_type']=='electronic'}
 for label,r in results.items():
  folder=Path('/tmp')/f'prp-fix10-scoring-{label}';folder.mkdir(exist_ok=True);(folder/f'{sample}.json').write_text(json.dumps(r['facts'],ensure_ascii=False));scorer.SYSTEM_DIR=str(folder)
  system=scorer.load_system(EVAL,sample,covered)
  metrics[label]={}
  for group,predicate in [('all_diagnostic',lambda x:True),('comparable',lambda x:(x['page'],x['dimension']) not in excluded),('electronic_comparable',lambda x:x['page'] in electronic and (x['page'],x['dimension']) not in excluded)]:
   metrics[label][group]=scorer.metric([x for x in gold if predicate(x)],[x for x in system if predicate(x)])
 newkeys=counts['after']-counts['before']
 additions=[{'fact_id':f['fact_id'],'page_no':f['page_no'],'dimension':f['dimension'],'field_names':sorted(f['fields']),'publication_revalidated':True} for f in a['facts'] if key(f) in newkeys]
 report[sample]={'before_facts':len(b['facts']),'after_facts':len(a['facts']),'lost':lost,'added':added,'added_facts':additions,'before_stats':{k:bs[k] for k in ['matched_calls','missing_request_count','unreplayed_unit_count']},'after_stats':{k:ass[k] for k in ['matched_calls','missing_request_count','unreplayed_unit_count']},'excluded_page_dimensions':sorted(excluded),'metrics':metrics}
 lines.append(f"|{sample}|{len(b['facts'])} → {len(a['facts'])}|{lost}|{added}|{bs['matched_calls']} → {ass['matched_calls']}|{bs['missing_request_count']} → {ass['missing_request_count']}|{bs['unreplayed_unit_count']} → {ass['unreplayed_unit_count']}|")
lines+=['','## 候选事实评分（分子/分母）','','|样例/范围|召回 前→后|字段准确 前→后|','|---|---|---|']
for sample,r in report.items():
 for group in r['metrics']['before']:
  b=r['metrics']['before'][group];a=r['metrics']['after'][group]
  lines.append(f"|{sample}/{group}|{b['recall_n']}/{b['recall_d']} → {a['recall_n']}/{a['recall_d']}|{b['field_n']}/{b['field_d']} → {a['field_n']}/{a['field_d']}|")
lines+=['','新增事实全部由未修改的validate_fact校验，并在replay发布边界经revalidate_stored_fact再次校验。有效事实及出处多重集合丢失为0；新增数不等于评分新增命中数。',
'','复现：先运行 replay_check.py --label before --revision 476a5ceba，再运行 --label after，最后运行 compare.py。原始输入需本机只读导出；含原文的重放中间结果仅写/tmp/prp-fix10-*，证据目录保留汇总、来源hash和新增事实ID/字段名，不复制患者原文。']
report['scorer']={'revision':'476a5ceba','sha256':hashlib.sha256(source.encode()).hexdigest(),'in_memory_page_extension':['s4:1-80','s5:1-43']}
(OUT/'comparison.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n');(OUT/'REPLAY.md').write_text('\n'.join(lines)+'\n')
