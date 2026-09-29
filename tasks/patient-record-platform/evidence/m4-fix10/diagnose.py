"""Summarize exported receipts and matching page/dimension missed entries, no DB."""
import collections, json
from pathlib import Path
OUT=Path(__file__).parent;ROOT=OUT.parents[3]
def decode(x):return json.loads(x) if isinstance(x,str) else x
lines=['# Fix10 诊断（修改生产代码前）','', '基线：476a5ceba。只读导出、原始调用录制及现有暂定评分；未连接数据库、未调用模型。', '',
'## 因果链与完成条件','',
'36 个 status=failed 工作项中 34 个已有合格事实。publish 遍历所有 result.facts，并未按工作项 failed 过滤。s4 第12页的工作项25/26/27全部 complete，后两项分别有25/26条事实。因此失败工作项涉及页上的 missed 是关联上界，不等于失败造成的条数；第12页49条检验漏项不能归因于工作项失败。',
'现有 advance 已逐候选校验，但没有在校验拒绝后缩小重试；_extract_adaptive 的补充调用异常可冒泡到整个维度，截断二分的一侧异常也会丢弃另一侧产出。修复应保持已验证事实单调保留，缩小失败区域重试仍走 validate_fact 与发布重验，禁止改宽逐字证据门禁。',
'完成条件：脱敏失败用例先红后绿；s1/s4/s5录制重放已接受事实多重集合不减少；新事实通过现有校验和发布重验；未录制缩小调用显式 unreplayed。真实召回95%/准确98%需要真实重跑，本次不承诺离线达到。',
'Now：失败隔离、有界缩小重试、诊断及离线回归。Later：真实重跑、未输出事实的召回与跨行命名问题。Not needed：模型/提示词/评分器/UI/数据库调整。','',
'## 统计口径','',
'工作项数量按导出 error_code（首个非 no_fact 原因，并不一定是失败单元原因）。页关联为该类失败工作项涉及页的 missed 去重集合；页×维度关联仅取该组工作项中同原因码的 outcome.dimension_gaps，非分组项取同原因候选错误维度或全部维度上界。各类可以重叠，不可相加，也不是已证明可恢复的事实数。评分尚未判定。','']
summary={}
for sample,gid in [('s4','30cf6d7780e84386ab95463b31fffd4b'),('s5','ea88608a56454beebbc0e236977e3b91')]:
 rows=json.loads((Path.home()/'.yxdp2/prp-fact-failures'/f'{sample}-work-items.json').read_text());failed=[r for r in rows if r['status']=='failed']
 missed=[x for x in json.loads((OUT.parent/'m4-electronic'/sample/'disagreements'/f'{sample}.json').read_text()) if x['type']=='missed']
 invalid=json.loads(Path(f'/tmp/prp-fix10-before-{sample}.invalid.json').read_text())
 records=[json.loads(x) for x in (Path.home()/'.yxdp2/storage-prp-dev/patient_record_facts'/gid/'calls.jsonl').read_text().splitlines()]
 bycode={};lines+=['## '+sample,'','|首原因|工作项|关联页 missed|关联页×维度 missed|','|---|---:|---:|---:|']
 for code in sorted({r['error_code'] for r in failed}):
  group=[r for r in failed if r['error_code']==code];pages=set();pairs=set()
  for r in group:
   w=decode(r['input_json']);res=decode(r['result_json']);pages.update(a['page_no'] for a in w['atoms'])
   for o in res['outcomes']:
    for gap in o.get('dimension_gaps',[]):
     if gap['reason_code']==code:pairs.update((o['page_no'],dim) for dim in gap['dimensions'])
   if w['kind']!='text':
    pairs.update((x['page'],x['dimension']) for x in invalid if x['work_index']==r['work_index'] and x['error']==code)
    if not any(p in pages for p,d in pairs):pairs.update((p,d) for p in pages for d in ['basic_info','diagnosis','medication_order','lab_result','exam_report','vital_sign','procedure','billing'])
  bycode[code]={'work_items':len(group),'page_missed':sum(x['page'] in pages for x in missed),'page_dimension_missed':sum((x['page'],x['dimension']) in pairs for x in missed)}
  v=bycode[code];lines.append(f"|{code}|{len(group)}|{v['page_missed']}|{v['page_dimension_missed']}|")
 summary[sample]=bycode
 for r in failed:
  wi=r['work_index'];w=decode(r['input_json']);res=decode(r['result_json']);rr=[x for x in records if x['work_index']==wi];bad=[x for x in invalid if x['work_index']==wi]
  pages=sorted({a['page_no'] for a in w['atoms']});c=collections.Counter((x['error'],x['dimension']) for x in bad)
  lines+=['',f'### {sample} / work {wi}',f"- 输入：{w['kind']}；页 {pages}；{len(w['atoms'])} 原子单元，{len({a['unit_id'] for a in w['atoms']})} 来源单元；文本 {sum(len(a['text']) for a in w['atoms'])} 字符。attempts={r['attempts']}。",f"- 导出结果：{len(res['facts'])} 条保留事实；单元状态 {dict(collections.Counter(o['status'] for o in res['outcomes']))}。原因分布 {dict(collections.Counter(o.get('reason_code') for o in res['outcomes'] if o.get('reason_code')))}。",f"- 可用录制：{len(rr)} 次；模型输出候选维度 {dict(collections.Counter(f['dimension'] for x in rr for f in x.get('result',{}).get('facts',[])))}；no_fact/needs_review/failed 引用数 { {k:sum(len(x.get('result',{}).get(k,[])) for x in rr) for k in ['no_fact','needs_review','failed']} }。录制无输入上下文，重放严格匹配请求和提示词hash；不能匹配的调用不推定成功。",f'- 逐候选门禁重现：{dict(c)}。']
  details=collections.Counter('空字符串字段' if x['detail']=='empty' else '缺少必需 name' if 'Field required' in x['detail'] else '字段或跨度无法在所引原文定位' for x in bad)
  if any(x['detail']=='empty' for x in bad):lines.append('- 本项含可选空字段导致的拒绝：属于表示层过严；脱敏用例验证仅删除已知可选空键即可保留其余逐字内容。缺必填名称和非空无出处仍拒绝。')
  lines.append(f'- 拒绝依据：{dict(details)}；覆盖冲突表示同一ref同时被当作事实来源与no_fact/failed，覆盖缺失表示未给对应单元回执。')
  lines.append('- 判定：字段缺失/非逐字出处的拒绝正确；覆盖冲突按当前完整来源约定拒绝正确，不能删除必要来源来通过。局部错误不应扩大为整批损失，可以通过缩小输入重新输出正确候选挽回，但尚无真实重跑证明。MODEL_DECLARED_UNREADABLE 保留待核对/失败；不强制生成事实。')
  lines.append(f"- 页关联漏项（非因果计数）：{dict(collections.Counter(x['dimension'] for x in missed if x['page'] in pages))}。")
lines+=['','## 根因分层','',
'1. COVERAGE_MISSING / COVERAGE_INVALID：遗漏回执或自相矛盾，原拒绝合理；missing已有一次定向补问，保持该次数约束，保护补问失败时的已验证事实。conflict及字段拒绝新增10单元窗口的单轮恢复。',
'2. FACT_SCHEMA_INVALID：录制可见空可选字段、缺必需名称、费用无数量金额。补充追踪确认：已知可选字段空字符串属于表示层过严，应在候选预处理时作为未提供而移除；必需名称缺失、未知字段和无数量金额仍正确拒绝。原schema和出处校验函数不变。',
'3. FIELD_NOT_IN_EXCERPT：跨行名称/日期没有additional_sources、模型改写字段、横向表和护理表的证据绑定不满足规则。原拒绝正确；保留合格候选，仅重问失败区域。不做弱化校验。',
'4. MODEL_DECLARED_UNREADABLE：没有证据可确认可读，维持失败/待核对，不把缺失当no_fact。',
'5. 不是所有漏项都触发失败：s4第12页已有51条事实仍漏检验；单纯修复失败隔离不能解决模型未输出、错误no_fact、跨行切分等所有召回问题。',
'','## 定位补充','', 's4失败页关联missed去重为221/387，s5为110/192；与背景s4数字一致。34/36失败工作项非空，证明不能把这些关联数称为可恢复数。s5 work104的体温候选含原文无℃单位，拒绝正确；work83/84横向表为确定性来源门禁拒绝，重复同一路径没有意义，保留失败而不盲重试。', '可选空字段的精确复现来自s4 work8第6页：exam_report有逐字name/time/findings，conclusion为空。修复仅移除该已知可选空键；正文和非空字段仍逐字校验。其它name缺失例不因该修复通过。', '', '## 验证约束','',
'测试默认 test_env.bootstrap 会连接/创建测试数据库并初始化表，与本任务禁止连接数据库冲突。使用独立测试启动器跳过该bootstrap，设置测试模式阻止.env，安装socket审计阻断所有连接；病历模块按原discover范围执行，依赖数据库/绑定端口的测试如实报告受阻，不伪装通过。']
(OUT/'DIAGNOSIS.md').write_text('\n'.join(lines)+'\n');(OUT/'diagnosis-counts.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
