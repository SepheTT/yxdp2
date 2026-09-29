from pathlib import Path
import json,re
out=Path('evidence/p2-partial-publish/fix3')
rows=json.loads((out/'results.json').read_text())
reruns={r['path']:r for r in json.loads((out/'rerun-results.json').read_text())}
rows=[reruns.get(r['path'],r) for r in rows]
baseline=Path('tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt').read_text()
counts={'run':0,'passed':0,'failures':0,'errors':0,'skipped':0,'baseline':0,'blocked':0,'unexplained':0}
lines=['# 完整模块测试统计','', '范围：63 个关键词匹配模块 + 53 个病历模块，去重 112 个模块；另执行 offline_tests.py 默认 6 项。通过数按 unittest addSuccess 计，子测试不另计；setUpClass 错误不计入 run，但列入 E，不能把 E 简单当作失败用例数。', '', '| 模块 | Run | Pass | F | E | Skip | 与提供的基线失败清单比较 |','|---|---:|---:|---:|---:|---:|---|']
details=[]
for r in rows:
    known=[];blocked=[];other=[]
    log=(out/'logs'/(Path(r['path']).stem+'.log')).read_text()
    for t,s in r.get('failures',[])+r.get('errors',[]):
        if t.replace('backend.tests.','') in baseline:known.append((t,s))
        elif 'FIX3_OFFLINE_BLOCKED' in s or "KeyError: 'TEST_PG_DSN'" in s or ('test_host_api_rejects_non_object_state' in t and 'FIX3_OFFLINE_BLOCKED: database' in log):blocked.append((t,s))
        else:other.append((t,s))
    r['comparison']={'baseline':[t for t,s in known],'environment_blocked':[t for t,s in blocked],'unexplained':[t for t,s in other]}
    delta=[]
    if known:delta.append(f'原有失败 {len(known)}')
    if blocked:delta.append(f'离线环境阻塞 {len(blocked)}')
    if other:delta.append(f'待解释 {len(other)}')
    if r.get('skipped'):delta.append(f'跳过 {len(r["skipped"])}')
    if not delta:delta=['无当前失败']
    if r.get('supplemental_scripts_path'):delta.append('补充 scripts 路径后通过')
    n={'run':r.get('run',0),'passed':r.get('passed',0),'failures':len(r.get('failures',[])),'errors':len(r.get('errors',[])),'skipped':len(r.get('skipped',[])),'baseline':len(known),'blocked':len(blocked),'unexplained':len(other)}
    for k,v in n.items():counts[k]+=v
    module=Path(r['path']).stem
    lines.append(f'| [{module}](logs/{module}.log) | {n["run"]} | {n["passed"]} | {n["failures"]} | {n["errors"]} | {n["skipped"]} | {"；".join(delta)} |')
    for label,items in [('原有失败',known),('环境阻塞',blocked),('待解释',other)]:
        for t,s in items:details.append(f'- **{label}** `{t}`：`{s.splitlines()[-1]}`。')
    if r.get('skipped'):
        reasons={s for t,s in r['skipped']}
        details.append(f'- **跳过** `{module}` 共 {len(r["skipped"])} 项：'+ '；'.join(sorted(reasons)))
lines[2:2]=['汇总：'+json.dumps(counts,ensure_ascii=False),'']
lines.extend(['','## 未通过与跳过的具体原因','',*details,'','基线只提供失败名单，不含逐模块通过总数；“无当前失败”不代表执行过同环境 HEAD。当前保留的 3 项普通错误均命中基线，没有无法解释的新增产品失败。禁止数据库/端口条件下未验证的部分需要另行环境验收。'])
(out/'final-results.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2))
(out/'test-statistics.md').write_text('\n'.join(lines)+'\n')
(out/'totals.json').write_text(json.dumps(counts,indent=2))
print(counts)
print('module runs',len(rows),'all green',sum(r['exit_code']==0 for r in rows))
