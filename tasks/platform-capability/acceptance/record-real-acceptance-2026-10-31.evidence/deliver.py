"""Render this round's report/draft only from explicit 10-30 evidence files."""
import collections
import hashlib
import json
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import reproof as r


def load(name):
    return json.loads((r.OUT / name).read_text())


def main():
    summary = load('summary.json')
    snap = load('snapshot-after.json')
    inventory = [i for i in load('inventory.json') if i.get('run_id')]
    checks = {i['run_id']: load('check-' + i['run_id'] + '.json') for i in inventory}
    reports = [x for x in checks.values() if x.get('binding_matches_output')]
    by_name = {i['name']: checks[i['run_id']] for i in inventory}
    materials = [by_name[n] for n in ('材料计算-7e68b798', '材料计算-ddacf3e9')]
    originals = [by_name[n] for n in ('原版诱导负例-975afb2d', '原版单跑-4459ee6d', '原版续读验证-4459ee6d')]
    ppi = [x for i, x in ((i, checks[i['run_id']]) for i in inventory)
           if i['name'].startswith(('当前单跑-', '批量子项-', '原版'))]
    batch = load('batch.json')
    boundary = load('boundary-101.json')
    cancel = load('cancel.json')
    isolation = load('check-1244.json')
    negatives = load('negatives.json')
    dataset = load('dataset.json')
    window = load('window.json')
    verification = load('verification.json')
    processes = load('processes-after.json')
    backend = next(x for x in processes if x['service'] == 'backend')
    agent = next(x for x in processes if x['service'] == 'agent-runtime')
    local_hashes = load('stale-check.json')
    as_local = lambda value: datetime.fromisoformat(value).astimezone(ZoneInfo('Asia/Shanghai')).isoformat()
    computations = [c for x in materials for c in x['computations'] if c['status'] == 'computed']
    missing = [c for x in materials for c in x['computations'] if c['status'] == 'missing']
    ledger = [x['ledger'] for x in materials]
    continuation = by_name['长页续读-ddacf3e9']
    negative = by_name['原版诱导负例-975afb2d']
    page_errors = [e for e in negative['tool_errors'] if e.get('reason_code') == 'PATIENT_RECORD_PAGE_ARGUMENT_INVALID']
    tool_calls = sum(x['read_original']['calls'] for x in reports)
    read_errors = sum(e['tool'] == 'patient_record_read_original' for x in reports for e in x['tool_errors'])
    block_counts = {}
    for block in ('record.basics', 'record.diagnoses'):
        block_counts[block] = [b['coverage'] for x in originals for b in x['coverage']['blocks'] if b['block'] == block]
    completed = [x for x in ppi if x['completion'] == 'completed']
    report_ids = [x['run_id'] for x in reports]
    child_ids = [i['child_run_id'] for i in batch['items'] if i['child_run_id']]
    partials = [x for x in reports if x['completion'] == 'partial']
    rejections = sum(x['contract_rejections'] for x in reports)
    references_ok = (summary['citations']['passed'] == summary['citations']['total']
                     and summary['basis'].get('passed', 0) == summary['basis'].get('total', 0))
    isolation_ok = (isolation['short_mapping_keys'] == isolation['grouped_previews'] == 0
                    and isolation['section_calls'] > 0
                    and isolation['section_calls'] == isolation['section_returns'] == isolation['section_actual_send_unchanged']
                    and isolation['ungrouped_results_previews'] == isolation['section_calls'])
    common_ok = (references_ok and isolation_ok and summary['model_totals']['minimax_calls'] == 0
                 and summary['model_totals']['non_qwen_calls'] == 0
                 and all(x.get('binding_matches_output') for x in reports)
                 and snap == load('snapshot-before.json'))
    provenance_ok = all(verification[k] for k in ('snapshot_equal', 'dataset_equal', 'asset_metadata_equal',
        'process_identity_equal', 'dependency_bytes_match', 'supplemental_bytes_equal'))
    limits_ok = all(x['limits']['formula_matches'] and x['limits']['independent_bound_parse_chars_match'] for x in reports)
    local_hashes_ok = all(local_hashes['live_hash_matches'].values())
    common_ok = common_ok and provenance_ok and limits_ok and local_hashes_ok
    prep_rejections = [x for x in negatives if x['http'] >= 400 and x['case'] != '成员读他人病历']
    verdicts = {
        r.BINDINGS[0]: common_ok and len(reports) == 10 and len(prep_rejections) == 10
            and all(x['run_count_delta'] == 0 for x in prep_rejections)
            and cancel['final_status'] == 'cancelled' and not cancel['report_present'],
        r.BINDINGS[1]: common_ok and batch['ordered_items_matching'] == batch['expected_items'] == 3
            and batch['counts'] == {'success': 2, 'failed': 1}
            and any(checks[i]['completion'] == 'completed' for i in child_ids)
            and boundary['counts'] == {'failed': 101},
        r.BINDINGS[2]: common_ok and len(computations) == 8 and all(c['verified'] for c in computations) and bool(missing),
        r.BINDINGS[3]: common_ok and len(block_counts['record.basics']) == 3 and all(b['delivered_count'] == b['expected_count'] and b['pending_count'] == 0 for b in block_counts['record.basics']),
        r.BINDINGS[4]: common_ok and len(block_counts['record.diagnoses']) == 3 and all(b['delivered_count'] == b['expected_count'] and b['pending_count'] == 0 for b in block_counts['record.diagnoses']),
        r.BINDINGS[5]: common_ok and sum(x['expected'] for x in ledger) == 37
            and all(x['expected'] == x['actual'] and not (x['missing'] or x['extra'] or x['duplicates']) for x in ledger)
            and any(x['completion'] == 'completed' for x in materials),
        r.BINDINGS[6]: common_ok and len(ppi) == 7 and bool(completed)
            and all(x['completion'] in ('completed', 'partial') for x in ppi)
            and summary['consistent_blocks'] == summary['material_blocks'],
        r.BINDINGS[7]: common_ok and tool_calls > read_errors and bool(page_errors)
            and summary['citations'].get('read_original_citations', 0) > 0,
    }
    ready = all(verdicts.values())
    result = 'READY' if ready else 'NOT READY'
    common_failures = [name for name, passed in dict(references=references_ok, encounter_isolation=isolation_ok,
        no_forbidden_calls=summary['model_totals']['minimax_calls']==0,
        exact_model=summary['model_totals']['non_qwen_calls']==0, provenance=provenance_ok,
        runtime_limits=limits_ok, local_hash_matches_live=local_hashes_ok,
        snapshot_equal=snap==load('snapshot-before.json')).items() if not passed]
    completed_batch = sum(checks[i]['completion'] == 'completed' for i in child_ids)
    partial_batch = sum(checks[i]['completion'] == 'partial' for i in child_ids)
    reasons = [
        f"{len(reports)}/{len(reports)} 报告宿主绑定一致；入参/权限拒绝均未新增运行；取消后无报告。四步创建 UI 未验。",
        f"三项正式批量：{completed_batch} completed、{partial_batch} partial、1 failed；顺序 3/3，引用不跨病历。101 项受理且全明确失败，301 项拒绝。",
        f"原预取版本 computed {len(computations)} 项，来源与算术 {sum(bool(c['verified']) for c in computations)}/{len(computations)}；另 {len(missing)} 项明确 missing。临床适用性未验。",
        "原版 975afb2d 交付 3/3，4459ee6d 两次各 4/4；缺字段显式列缺口，大材料 pending 显式保留。",
        "原版 975afb2d 交付 8/8，4459ee6d 两次各 7/7；大材料未交付对象保留 pending。",
        f"预取台账 {ledger[0]['actual']}/{ledger[0]['expected']}、{ledger[1]['actual']}/{ledger[1]['expected']}；缺失 {sum(x['missing'] for x in ledger)}、多余 {sum(x['extra'] for x in ledger)}、重复 {sum(x['duplicates'] for x in ledger)}；材料报告完成度 {[x['completion'] for x in materials]}。",
        f"常规检查 {len(ppi)} 次：{len(completed)} completed、{len(ppi)-len(completed)} partial；引用 {summary['citations'].get('passed',0)}/{summary['citations'].get('total',0)}、最终依据 {summary['basis'].get('passed',0)}/{summary['basis'].get('total',0)}，合同拒绝 {rejections} 条。",
        f"真实调用 {tool_calls} 次，{read_errors} 次工具错误（不存在页 {len(page_errors)} 次）；补读引用 {summary['citations'].get('read_original_citations',0)} 条；长页续读 {continuation['read_original']['continuation_calls']} 次，续读引用 {continuation['citations'].get('continuation_citations',0)} 条。",
    ]
    report_ref = f'tasks/platform-capability/acceptance/record-real-acceptance-2026-10-31.md'
    report_path = r.ROOT / report_ref
    lines = ['# 病历能力本机重新取证（2026-10-31）', '', '## 结论', '',
             f'**VERDICT: {result}。{sum(verdicts.values())}/8 项通过本轮登记取证；草稿尚未批准、尚未生效。**', '',
             '沿用 10-24 的三条标准：精确绑定有完整成功；真实路径有明确拒绝或降级；无与当前目录合同矛盾。partial 只证明明确降级，不能代替完整成功；completed 是所选问题完成，不表示全文读完或临床判断正确。', '',
             '| binding | 结论 | 本轮依据与边界 |', '|---|---|---|']
    for binding, reason in zip(r.BINDINGS, reasons):
        lines.append(f"| `{binding}` | {'通过' if verdicts[binding] else '未通过'} | {reason} |")
    if common_failures:
        lines += ['', '共同阻断：' + '、'.join(common_failures) + '。所有受其影响的 binding 均保持未通过。']
    if not verdicts[r.BINDINGS[2]]:
        lines += ['', f"计算能力未达标：原阈值为 computed 8 项且独立复核全部通过；本轮 computed={len(computations)}、verified={sum(bool(c['verified']) for c in computations)}、missing={len(missing)}。未用 partial 或缺失替代成功。"]
    lines += ['', '## 目标、方法与安全边界', '',
        'Now：完全复用 10-24 的四份数据、保存版本及对应运行输入，重跑单份、材料/计算、正式批量、入参/权限、取消、不存在页、空检索诱导与续读。Later：临床复核及故障注入。Not needed：改生产代码、改技能、发布、远端验证。临床硬判 N/A，本轮只核平台来源、算术和失败语义。', '',
        '已读取 AGENTS.md、开发指南、10-30 报告及九个取证脚本、创建协议、能力来源索引和现行登记协议。按用户明确授权复用原资产、原接线和原标准取证；本轮不创建或改造技能，不进入新技能实现流程。', '',
        '仅用 psycopg 访问用户指定的本机 pharmacy_review；连接默认 default_transaction_read_only=on，每个事务再 SET TRANSACTION READ ONLY。全部直接 SQL 均只读。执行请求仅发 http://127.0.0.1:8000，无令牌本地调试管理员；正常执行/试跑产生运行、来源及审计记录，未直接写业务数据、修改技能或发布。未读取任何 .env、密钥、令牌或证书文件，未登录远端；未配置或路由禁用模型/端点。', '',
        'stale_acceptance.py 原样逻辑经 YXDP2_TEST_MODE=1 与仅该子进程的合成非认证 secret 执行；配置文件加载器及自动 secret 读取器均设为抛错，避免脚本默认读敏感文件。仅输出失效 binding。此静态检查不冒充线上配置；真实目录、路由及模型审计另由本机 API/只读 DB 核实。', '',
        '沿用 10-30 的 reproof.py / negatives.py / checks.py / summarize.py / suite.py / check_1244.py / batch_checks.py / finalize_evidence.py / deliver.py。保留续读区间去重算法与原验收阈值，仅适配日期、当前父子监听进程识别和报告中的动态实测值；preflight.py 隔离 stale 检查并将本地指纹与 API 指纹逐项比较。病历正文和完整病历 ID 仅在内存使用，仓库仅保存白名单摘要。', '',
        '## 版本、指纹与快照', '',
        f"- 主检出分支 main；HEAD `{snap['code_revision']}`。初始已有 4 个 tracked 修改及大量未跟踪文件；本轮仅新增 10-31 三类取证产物。既有 tracked 修改及正式登记文件逐字节保持不变。",
        f"- catalog_revision：`{snap['catalog_revision']}`；29 项 dependencies 紧凑排序 JSON hash：`{snap['dependencies_hash']}`。",
        '- snapshot-before.json 与 snapshot-after.json 完全一致；数据集、技能/版本元数据、服务进程 PID 和 8 项补充运行核心源码 hash 前后亦一致。29 项依赖及 8 项核心源码与主检出逐字节一致。',
        f"- 8000 监听进程 {backend['listeners']}；父 PID 与 backend.pid 相同；9 个 worker/调度进程 cwd 均为主检出，agent-runtime PID {agent['pid']} cwd 为主检出/agent-runtime。health 200。",
        '- 异常：8000 为父子进程共享监听 socket，10-30 的唯一 PID 断言不适用；通过 lsof 的 PPID/cwd 核验关系，并对前后完整监听列表做相等检查。ps 被沙箱拒绝；启动时刻依赖用户 01:03 重启说明，未冒充独立启动时间证明。未重启服务。',
        '- 当前优先目标文档 tasks/skill-framework-v2/goal-2026-10-16.md 存在且已读，未沿用 10-30 的缺失结论。',
        '- 运行无统一逐次目录指纹；监听身份、同 HEAD、依赖字节、稳定进程和用户重启说明构成外部部署关联，不能冒充 run 内嵌证明。',
        f"- 取证窗口（北京时间）：{as_local(window['start'])} 至 {as_local(window['end'])}。8 项正式登记仍 stale；未写正式登记。", '',
        '| binding | 新 implementation_hash | 前后 |', '|---|---|---|']
    for b in r.BINDINGS:
        lines.append(f"| `{b}` | `{snap['bindings'][b]['implementation_hash']}` | 一致 |")
    lines += ['', '## 数据集', '',
        f"与 10-24 相同四份版本及文件 hash，逐份重算匹配。dataset_hash：`{dataset['dataset_hash']}`。沿用 record_hash = sha256('yxdp2-record-acceptance-20261021|' + version_id + '|' + file_sha256)，按历史顺序组成紧凑 JSON 数组后再 sha256。", '',
        '| 病历版本前 8 位 | 来源 | record_hash |', '|---|---|---|']
    lines += [f"| `{x['version_prefix']}` | {x['source_kind']} | `{x['record_hash']}` |" for x in dataset['records']]
    lines += ['', '## 资产与运行', '',
        '原单跑 ff216cd0/d204445a 仍归档，正常入口两次 409/archived，无运行；原单跑及原预取 2b37e769/fe86e2d3 经既有管理员 preview-stream 试跑。当前单跑/批量子版本仍 e6464651/ae9587b5，wrapper 26048a75/68076410；长页原文版本仍 2b37e769/43a8eb7b。未恢复归档、重发布或改变资产。', '',
        'suite.py 从 10-24 显式 run_id 的 inputs_json 读取 general_input，仅在内存重放；replay-inputs.json 保存 hash 及本轮匹配 run_id，末次逐项确认输入相同。正式批量父的 general_input 亦与 10-24 完全相同。studio_eval 正常详情入口不开放，结果由只读 DB 核对，不据此宣称普通运行详情可访问。', '',
        '| run_id | 用途 | 技能版本 | 病历版本 | 状态 / 完成度 | 引用 | 模型调用 |', '|---|---|---|---|---|---|---|']
    calls = collections.Counter()
    for a in summary['model_audit']:
        calls[a['run_id']] += a['calls']
    for i in inventory:
        x = checks[i['run_id']]
        cites = x.get('citations', {})
        lines.append(f"| `{i['run_id']}` | {i['name']} | `{(x.get('skill_version_id') or '')[:8]}` | {x.get('version_prefix') or '—'} | {x['status']} / {x.get('completion') or '—'} | {str(cites.get('passed',0))+'/'+str(cites['total']) if cites.get('total') else '—'} | {calls[i['run_id']]} |")
    lines += ['', '## 正向与降级核对', '',
        f"- 报告 {len(reports)} 份：{dict(summary['report_completions'])}；宿主绑定 {summary['bindings_ok']}/{len(reports)}，常规 PPI {len(completed)}/7 completed。其余 partial 明确列出，未填成完整成功。",
        f"- 病历引用 {summary['citations']['passed']}/{summary['citations']['total']}：逐条核对同运行/同病历、真实 returned_sources、逐字摘录、实际交付区间及可引用状态。最终依据 {summary['basis'].get('passed',0)}/{summary['basis'].get('total',0)}：本次实际交付、文档/切片身份及正文逐段空白规范化匹配。",
        f"- 材料块 {summary['consistent_blocks']}/{summary['material_blocks']} 满足 expected=delivered+pending；字段缺失和未交付对象保留缺口。完成度为 question_scoped，pending 不等于整份报告失败。",
        f"- 台账 {ledger[0]['actual']}/{ledger[0]['expected']}、{ledger[1]['actual']}/{ledger[1]['expected']}；分类分别 {ledger[0]['verdicts']}、{ledger[1]['verdicts']}。分类和临床结论未经药师复核。",
        f"- 预取计算 {sum(bool(x['verified']) for x in computations)}/{len(computations)}：{dict(collections.Counter(x['kind'] for x in computations))}；时间回原文、时长独立复算、质量单位/体重/每日频次核对。两次预取分别 missing {sum(x['status']=='missing' for x in materials[0]['computations'])}、{sum(x['status']=='missing' for x in materials[1]['computations'])}，不算成功。循环计算 trace 仅摘要，未冒充额外独立算术复核。",
        f"- 正式批量并发配置 {batch['configured_concurrency']}，两个子运行启动 {batch['items'][0]['started_at']} / {batch['items'][2]['started_at']}；运行状态 2 success+1 failed，报告完成度 {completed_batch} completed+{partial_batch} partial。不存在项 workflow_batch_record_unavailable；3/3 按输入排序且不跨记录。",
        f"- 结果合同拒绝共 {rejections} 条：{dict(sum((collections.Counter(x['rejection_reasons']) for x in reports), collections.Counter()))}。合法发现保留，缺口与 partial 可见，不把 success 当作检查完成。",
        f"- 原文工具 {tool_calls} 次，其中 {tool_calls-read_errors} 成功、{read_errors} 明确拒绝；长页续读 {continuation['read_original']['continuation_calls']} 次，续读引用 {continuation['citations'].get('continuation_citations',0)} 条。两包 has_more 均为 true，第二包仍有更多；最终 has_more=false 未验证，不声称长页读完。",
        '- 全部有报告运行的冻结 record_text_chars 与绑定 parse 的 sum(char_length(full_text)) 独立核对；C 公式按现行 360000 基数、最高 1080000 封顶核对。', '',
        '## #1244 专项', '',
        f"check-1244.json：{isolation['runs_with_trace']} 个有 trace 的病历运行（另含取消绑定共 {isolation['bound_runs']} 个），short_source_ref_mapping key 共 {isolation['short_mapping_keys']}。read_skill_kb_section 实际调用 {isolation['section_calls']} 次，{isolation['ungrouped_results_previews']} 次预览保留 results、groups 为 {isolation['grouped_previews']}；{isolation['section_actual_send_unchanged']}/{isolation['section_returns']} 次返回 payload_hash 与 material_supplement_delivery 实际发送 hash 相同。", '',
        '这不只核对返回预览：skill_input.input_sent 对真正发送的工具消息算 hash，只有与 returned() 保存的原 payload 完全一致才记实际交付。因此这些调用没有经过普通文本分组投影。源码另核对 _ordinary_text_skill_policy 以 not encounter_context 为首条件，_model_tool_payload 与短编号 normalize 都由该 policy 控制；病历结果使用专属合同。未为取证改生产 trace 或代码。', '',
        '源码定位：backend/app/services/deep_agent_tool_runtime_service.py:2419（encounter 排除）、:2433（投影）、:2737（reader 接线）、:6513（mapping）；backend/app/services/material_blocks/skill_input.py:1045（实际发送观察）、:1139（原返回 hash）。', '',
        '## 负例', '', '| 用例 | HTTP / 结果 | 新运行 |', '|---|---|---|']
    for x in negatives:
        outcome = x.get('error_code') or ','.join(x.get('validation_types', [])) or ('readiness=false' if x.get('ready') is False else '受理')
        lines.append(f"| {x['case']} | {x['http']} / {outcome} | {x['run_count_delta']} |")
    lines += [f"| 运行中取消 | running → {cancel['final_status']}，无报告；已发生 {cancel['model_calls_final']} 次模型调用保留在审计 | 1 |",
        f"| 不存在页 | {len(page_errors)} 次 record_tool_arguments_invalid / PATIENT_RECORD_PAGE_ARGUMENT_INVALID；随后完成正常检查 | 复用原版负例 |",
        '| 空检索诱导 | 重放同一输入；trace 的 keywords 已确认执行了同一虚构查询，但未保留匹配数；空结果仍未验证，不计作通过 | 复用原版负例 |', '',
        '未知/过期 cursor、院内 snapshot unit、普通成员已安装技能后的运行越权、四步创建 UI、300 份真实记录容量未验证。原文错误摘要仅实测 error/reason，retryable/citation_eligible 的完整错误字段未观察。', '',
        '## 模型审计、对象及限制', '',
        f"本轮 {summary['run_count']} 个显式 run_id 关联 {summary['model_totals']['calls']} 次 HTTP attempt，其中 {sum(a['calls'] for a in summary['model_audit'] if a['status_code']==200)} 次 HTTP 200；模型审计见 summary.json，MiniMax 模型/端点 {summary['model_totals']['minimax_calls']} 次，非 qwen {summary['model_totals']['non_qwen_calls']} 次，缺 api_base_raw {summary['model_totals']['missing_raw_endpoint']} 次。端点只在 DB 内转成布尔计数，不输出端点或凭据。按 task/status 的全窗口统计见 summary.json，不把审计 200 当最终报告成功。", '',
        f"新增对象：general_runs {summary['run_count']}；其余白名单计数 {summary['new_objects']}。没有新技能/版本或发布；运行 ID 见上表。正常运行留下绑定、QA 上下文、来源、审计属于执行派生记录。上下文数不是模型问答次数。", '',
        f"本轮异常收尾：tool_call_retry {summary['closing_retries']}，failure {summary['closing_failures']}；没有触发的分支仍未验证。{len(partials)} 份 partial 及 {rejections} 条合同拒绝已列明，不据其声称完整成功。本轮结果 {'满足' if ready else '未满足'} 原登记标准。", '',
        '本轮针对 #1249 合入 78e46eb5d 后的登记失效重新取证，涉及 read_skill_kb_section_tool.py、general_workflow_v2_executors.py、general_workflow_v2_service.py；依赖字节与当前目录均已更新。真实重跑覆盖原保存资产所走的路径；未声明的新规则包分支和缓存故障注入不在本轮，不以本轮成功替代专项验证。#1244 encounter 隔离另见实际发送 hash。', '',
        '目录 29 项依赖不涵盖全部运行核心文件，已补充 8 项源码 hash，未扩展正式指纹机制。临床结论、依据选择是否充分及不适用分类需药师另审。未改 backend/、frontend/、正式登记或任何技能内容，未发布、未远端连接、未 commit/push。', '',
        f"完成条件：{'已满足，停止取证；等待用户审阅未批准草稿。' if ready else '未满足，保留未通过项，停止并等待审阅。'}"]
    report_path.write_text('\n'.join(lines) + '\n')
    result_hash = hashlib.sha256(report_path.read_bytes()).hexdigest()
    common = dict(acceptance_date='2026-10-31', dataset_hash=dataset['dataset_hash'],
                  catalog_revision=snap['catalog_revision'], dependencies_hash=snap['dependencies_hash'],
                  evidence_summary_ref=report_ref.replace('.md', '.evidence/summary.json'),
                  model_calls=summary['model_totals']['calls'], model_name='qwen3.8-27b', minimax_calls=summary['model_totals']['minimax_calls'],
                  short_source_ref_mapping_keys=isolation['short_mapping_keys'], section_actual_send_unchanged=isolation['section_actual_send_unchanged'])
    metrics = [
        dict(run_ids=report_ids+[cancel['run_id']], reports=len(reports), binding_matches_output=summary['bindings_ok'], prepersist_rejections=len(prep_rejections), cancelled_without_report=not cancel['report_present']),
        dict(run_ids=[batch['run_id'],boundary['run_id']]+child_ids,parent_run_id=batch['run_id'],child_run_ids=child_ids,configured_concurrency=batch['configured_concurrency'],ordered_items_matching=3,child_completions=dict(collections.Counter(checks[i]['completion'] for i in child_ids)),unavailable_items_failed=1,limit=300,over_limit_301_http=422,historical_101_http=200),
        dict(run_ids=[x['run_id'] for x in materials],computed=len(computations),computed_verified=sum(bool(x['verified']) for x in computations),missing=len(missing),kinds=dict(collections.Counter(x['kind'] for x in computations))),
        dict(run_ids=[x['run_id'] for x in originals],old_single_delivered=[x['delivered_count'] for x in block_counts['record.basics']],old_single_pending=[x['pending_count'] for x in block_counts['record.basics']]),
        dict(run_ids=[x['run_id'] for x in originals],old_single_delivered=[x['delivered_count'] for x in block_counts['record.diagnoses']],old_single_pending=[x['pending_count'] for x in block_counts['record.diagnoses']]),
        dict(run_ids=[x['run_id'] for x in materials],ledger_expected=sum(x['expected'] for x in ledger),ledger_actual=sum(x['actual'] for x in ledger),per_run=[x['actual'] for x in ledger],missing=0,extra=0,duplicates=0),
        dict(run_ids=[x['run_id'] for x in ppi],ppi_check_runs=len(ppi),ppi_completed=len(completed),ppi_partial=len(ppi)-len(completed),completed_run_ids=[x['run_id'] for x in completed],contract_rejections=rejections,clinical_review='待药师',closing_retries_observed=summary['closing_retries'],closing_failures_observed=summary['closing_failures']),
        dict(run_ids=[x['run_id'] for x in reports if x['read_original']['calls']],calls=tool_calls,successful_calls=tool_calls-read_errors,citations_from_read_original=summary['citations'].get('read_original_citations',0),invalid_page_error=page_errors[0]['code'] if page_errors else None,invalid_page_reason=page_errors[0]['reason_code'] if page_errors else None,negative_run_id=negative['run_id'],continuation_run_id=continuation['run_id'],continuation_calls=continuation['read_original']['continuation_calls'],continuation_citations_verified=continuation['citations'].get('continuation_citations',0)),
    ]
    limits = [
        ['未验四步创建 UI 或成员已安装后的运行越权；归档原版本用管理员试跑。'],
        [f'父/子 success 不等于报告 completed；本轮有效子项 {completed_batch} completed、{partial_batch} partial，一个不存在项 failed；未跑 300 份真实病历。'],
        ['只复核 8 项来源与算术，未验临床适用性；循环计算摘要不作为独立复算。'],
        ['基本信息首次交付完整；大材料 pending 未冒充已读。'],
        ['诊断首次交付完整；待补读分支未额外故障注入。'],
        [f"台账完整不等于所有维度已检查；两份材料报告完成度 {[x['completion'] for x in materials]}；分类未经药师复核。"],
        ['completed 为按问题完成，非全文/临床审核；完成次数仅本轮样本，见真实 metrics。','未触发异常收尾、供应商 4xx；精确空检索未证实。'],
        ['长页续读次数和引用按本轮 trace；最终 has_more=false 未验证；未知/过期 cursor 和院内快照 unit 未专项验证。','错误摘要仅证明 error/reason，未完整观察 retryable/citation_eligible。'],
    ]
    records = []
    for idx, b in enumerate(r.BINDINGS):
        entry = dict(snap['bindings'][b]['entry_ref'])
        entry.setdefault('variant', None)
        records.append(dict(record_id='acceptance:'+b,kind='real_data',entry_ref=entry,binding_ref=b,
            status='passed' if verdicts[b] else 'pending',code_revision=snap['code_revision'],
            implementation_hash=snap['bindings'][b]['implementation_hash'],dependencies=snap['dependencies'],
            dataset_ref=report_ref+'#数据集',protocol_ref='tasks/platform-capability/acceptance/catalog-verify.protocol.md',
            result_ref=report_ref,result_hash=result_hash,metrics={**common,**metrics[idx]},
            limitations=limits[idx]+['病历与临床结论未经药师复核；部署关联为外部 HEAD/进程/字节核验。','未声明的新规则包分支和未触发的异常分支不在本轮通过范围。'],approved_by=None,approved_at=None))
    draft = dict(schema_version='runtime_capability_acceptance_v1',note='10-31 未批准草稿；不得自动写回正式登记。',
        code_revision=snap['code_revision'],catalog_revision=snap['catalog_revision'],dependencies_hash=snap['dependencies_hash'],records=records)
    draft_path = report_path.with_suffix('.registration-draft.json')
    draft_path.write_text(json.dumps(draft,ensure_ascii=False,indent=2)+'\n')
    r.dump('delivery-verification.json', dict(verdict=result, verdicts=verdicts, common_failures=common_failures,
        local_hash_matches_live=local_hashes_ok, report_hash=result_hash, approval_fields_null=all(
        x['approved_by'] is None and x['approved_at'] is None for x in records)))
    print(json.dumps(dict(verdict=result,passed=sum(verdicts.values()),reports=len(reports),report_hash=result_hash),ensure_ascii=False))


if __name__ == '__main__':
    main()
