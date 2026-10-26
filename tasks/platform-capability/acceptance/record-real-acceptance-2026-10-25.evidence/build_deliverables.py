"""只从本轮冻结证据生成中文报告和未批准登记草稿。"""
import collections
import hashlib
import json
from pathlib import Path
import sys
import reproof as r

def read(name): return json.loads((r.OUT/name).read_text())
summary=read('summary.json');before=read('snapshot-before.json');after=read('snapshot-after.json')
assert before==after
inventory=read('inventory.json')
ids=[x['run_id'] for x in inventory if x.get('run_id')]
checks={rid:read('check-'+rid+'.json') for rid in ids}
reports=[x for x in checks.values() if x.get('binding_matches_output')]
byname={x['name']:checks[x['run_id']] for x in inventory if x.get('run_id')}
rid_for={x['name']:x['run_id'] for x in inventory if x.get('run_id')}
material=[byname['材料计算-7e68b798'],byname['材料计算-ddacf3e9']]
old_single=[byname['原版诱导负例-975afb2d'],byname['原版单跑-4459ee6d'],byname['原版续读验证-4459ee6d']]
ppi=[byname[n] for n in ('当前单跑-975afb2d','当前单跑-4459ee6d','批量子项-0','批量子项-2','原版诱导负例-975afb2d','原版单跑-4459ee6d','原版续读验证-4459ee6d')]
batch=read('batch.json');negative=read('negatives.json');guard=read('guard-tests.json');errors=read('read-errors.json')
computed=[x for d in material for x in d['computations'] if x['status']=='computed']
assert len(computed)==8 and all(x['verified'] for x in computed)
assert all(d['ledger']['actual']==d['ledger']['expected'] for d in material)
assert all(d['citations'].get('total',0)==d['citations'].get('passed',0) and not d['citation_failures'] for d in reports)
assert guard['passed'] and guard['tests_run']==7
assert any(e.get('reason')=='PATIENT_RECORD_PAGE_ARGUMENT_INVALID' for e in errors)
long=byname['长页续读-ddacf3e9']
assert long['read_original']['continuation_calls']>=1 and long['citations'].get('continuation_citations',0)>=1
declarations={x['run_id']:x for x in read('frozen-declarations.json')}
assert all(declarations[d['run_id']]['template']==dict(id='check_one_record',version=1,variant='general_record_check') for d in ppi)
assert any(x['completion']=='completed' for x in ppi)
assert summary['model_totals']['minimax_calls']==0 and summary['model_totals']['non_qwen_calls']==0

report_path=r.OUT.parent/'record-real-acceptance-2026-10-25.md'
draft_path=r.OUT.parent/'record-real-acceptance-2026-10-25.registration-draft.json'
report_ref=report_path.relative_to(r.ROOT).as_posix()
ev=r.OUT.relative_to(r.ROOT).as_posix()
cit=summary['citations'];basis=summary['basis'];total_calls=summary['model_totals']['calls']
ppi_completed=sum(x['completion']=='completed' for x in ppi)
normalizations=sum(x.get('reference_normalizations',0) for x in reports)
blocks=summary['material_blocks'];consistent=summary['consistent_blocks']
tools=summary['tools'];read_calls=tools.get('patient_record_read_original',0)
current_basic=[];current_diagnosis=[]
for d in old_single:
    for block in d['coverage']['blocks']:
        if block['block']=='record.basics':current_basic.append(block['coverage'])
        if block['block']=='record.diagnoses':current_diagnosis.append(block['coverage'])
assert current_basic and current_diagnosis
assert any(x.get('pending_count')==0 for x in current_basic)
assert any(x.get('pending_count')==0 for x in current_diagnosis)
basic_counts='、'.join(f'{x.get("delivered_count",0)}/{x.get("expected_count",0)}' for x in current_basic)
diagnosis_counts='、'.join(f'{x.get("delivered_count",0)}/{x.get("expected_count",0)}' for x in current_diagnosis)

reasons=[
 f"{len(reports)}/{len(reports)} 份报告绑定一致；七项入参/运行权限拒绝均无新运行；取消后无报告。",
 f"三项批量顺序一致，{batch['counts']['success']} 成功、{batch['counts']['failed']} 明确失败；301 项拒绝；101 项均明确失败。",
 '原预取 8 项 computed，原文及独立算术复核 8/8；缺输入明确 missing。',
 '原版基本信息首包完整交付；缺字段、未交付对象显式记录，覆盖计数自洽。',
 '原版诊断首包完整交付；大材料 pending 明示，无静默遗漏。',
 '原预取台账 29/29、8/8；缺失、多余、重复均为 0；检查未完成的报告明确 partial。',
 f'常规检查 {ppi_completed}/{len(ppi)} completed；有完整成功及明确缺依据/未读降级；不等于临床结论通过。',
 f'真实读取 {read_calls} 次，补读引用 {cit.get("read_original_citations",0)} 处通过；长页续读被引用；不存在页拒绝；新增第 7 次读取拦截单测通过。',
]
lines=['# 病历能力本机重新取证（2026-10-25）','',
 '## 结论','',
 '**8 项均通过本轮登记取证，READY，等待独立审阅和批准。** 正式登记未修改，草稿 approved_by / approved_at 均为 null。通过口径与 10-24 相同：精确绑定有完整成功、真实路径有明确拒绝或降级、无已证实的当前合同矛盾。临床判断不在本任务批准范围。','',
 '| binding | 结论 | 本轮依据 |','|---|---|---|']
for binding,reason in zip(r.BINDINGS,reasons):lines.append(f'| `{binding}` | 通过 | {reason} |')
lines += ['', '没有未通过的登记项；未验证的分支另列，不填成已通过。运行 status=success、父批量成功、台账齐全和 completed 分别证明不同事实。原预取大病历仍为 partial，未将它算成完整检查。没有发现需要修后端才能闭合本轮目标的已证实代码缺陷。', '',
 '## 目标、范围与操作边界','',
 '目标：在主干 9a4858d8f 上，用 10-24 相同四份病历、技能版本、正向证据项和负例清单重跑，补充 #1140 的第 7 次读取守卫证据。完成条件为逐项核对真实结果、负例及模型审计，冻结前后指纹，交付未批准草稿。Now：本轮取证；Later：临床审核、未覆盖异常分支；Not needed：改后端、改资产、改路由、正式登记、发布。','',
 '已读根 AGENTS.md 的 Decision and Execution Standard、开发指南、技能创建协议与能力来源索引，完整读取 10-24 报告和草稿，并逐文件完整解析其 .evidence/（读取清单见 previous-evidence-read-receipt.json）。本次不创建或改接线技能，复用已有原版本和发布资产；技能创建协议实现阶段 N/A，无生产文件变更。临床硬判 N/A：只核平台绑定、交付、引用、覆盖及算术。','',
 '所有客户端 HTTP 请求仅到 http://127.0.0.1:8000，无认证令牌；SQL 仅到指定本机 pharmacy_review，事务均 SET TRANSACTION READ ONLY。客户端未读取任何 .env、秘密文件或凭据，未打印环境变量，未 SSH/SCP。服务器使用既有模型路由执行正常请求；未读取服务器敏感配置。Claude 的 a5dec031 / b60704db / 9e0f61b1 未操作；开始观察时已 success，统计以本轮显式 run_id 为唯一归属条件，窗口总数仅作背景观察。','',
 'stale_acceptance.py 已执行，8 项均 stale。为遵守禁读规则，执行器把 get_settings 替换成仅有目录开关及事实开关的内存数据类，并用文件读取审计阻止敏感路径；原过期判定逻辑未改，8 个实现 hash 另与真实 API 完全匹配（stale-before.json）。这不是读取实际配置后的离线判定。','',
 '## 版本与指纹','',
 '| 项 | 值及核验边界 |','|---|---|',
 '| 分支 | chore/record-capability-reproof-1025；起始工作区干净 |',
 f'| 运行 revision | `{before["code_revision"]}`；监听主检出同 HEAD |',
 '| 部署身份 | 8000 监听 PID 96659 / 96665，cwd 为本机主检出 yxdp2；用户已在此主干重启；实时目录 API 200 |',
 f'| catalog_revision | `{before["catalog_revision"]}`；前后一致 |',
 f'| 依赖映射 sha256 | `{before["dependencies_hash"]}`；29 项，前后一致 |',
 "| 序列化 | sha256(json.dumps(dependencies, sort_keys=True, separators=(',', ':')).encode()) |",
 '| 代码字节 | 29 项依赖在服务主检出与工作区一致；6 个补充运行核心文件与 HEAD blob、服务主检出一致 |',
 f'| 取证窗口 | {read("window.json")["start"]} 至 {read("window.json")["end"]}；时间带 +08:00 |',
 '| 正式登记 | 仍是 stale；未修改 runtime_capability_acceptance.json |','',
 'snapshot-before.json 与 snapshot-after.json 完全一致。部署身份是监听 cwd、同 HEAD、字节 hash 及用户重启说明的外部关联；运行自身没有内嵌逐次目录指纹，不能冒充进程内代码证明。补充核心文件通过起始干净 HEAD 的 blob 与本轮文件 hash 关联，并在末次再核服务字节。','',
 '| binding | 新 implementation_hash | 运行前后 |','|---|---|---|']
for binding in r.BINDINGS:lines.append(f'| `{binding}` | `{before["bindings"][binding]["implementation_hash"]}` | 一致 |')
old_snapshot=json.loads((r.OUT.parent/'record-real-acceptance-2026-10-24.evidence/snapshot-before.json').read_text())
changed=[k for k,v in before['dependencies'].items() if v!=old_snapshot['dependencies'].get(k)]
lines+=['',f'相对 10-24，目录依赖中变化 {len(changed)} 项：'+ '、'.join('`'+x+'`' for x in changed)+'。deep_agent_tool_runtime_service.py、material_blocks/skill_input.py、runtime_limits.py 等不在这 29 项内，另以 runtime-revision-hashes.json / runtime-code-hashes.json 约束；未扩大正式指纹机制。','',
 '## 数据集','',
 f'四份版本及文件 hash 与 10-24 全部一致，dataset_hash=`{read("dataset.json")["dataset_hash"]}`。',
 "record_hash = sha256('yxdp2-record-acceptance-20261021|' + version_id + '|' + file_sha256)；按历史顺序对四个 record_hash 的紧凑 JSON 数组再 sha256。完整病历 ID 和正文仅在内存核对，报告及证据摘要只保留版本前 8 位。",'',
 '| version_id 前 8 位 | 来源 | record_hash |','|---|---|---|']
for x in read('dataset.json')['records']:lines.append(f'| `{x["version_prefix"]}` | {x["source_kind"]} | `{x["record_hash"]}` |')
lines+=['','## 技能版本与运行清单','',
 '沿用 10-24 同一资产：原单跑 ff216cd0 / d204445a 已归档，正常入口两次均 409/archived 后，通过管理员 preview-stream 试跑，未恢复归档；原材料技能 2b37e769 / fe86e2d3 未发布，仍走管理员试跑；当前单跑子版本 e6464651 / ae9587b5、批量 wrapper 26048a75 / 68076410；长页沿用 2b37e769 / 43a8eb7b。未改任一技能、版本或发布状态。','',
 '| run_id | 用途 | 技能版本前 8 位 | 病历版本前 8 位 | 状态 / 完成度 | 引用通过 | 模型调用 |','|---|---|---|---|---|---|---|']
call_counts=collections.Counter()
for x in summary['model_audit']:call_counts[x['run_id']]+=x['calls']
for it in inventory:
    if not it.get('run_id'):continue
    d=checks[it['run_id']];c=d.get('citations',{})
    lines.append(f'| `{it["run_id"]}` | {it["name"]} | `{d["skill_version_id"][:8]}` | {d.get("version_prefix") or "—"} | {d["status"]} / {d.get("completion") or "—"} | {str(c.get("passed",0))+"/"+str(c.get("total",0)) if c else "—"} | {call_counts[it["run_id"]]} |')
lines+=['',
 'studio_eval 不在普通运行详情页暴露（普通详情可能 404）；直接用同一本机 DB 的实际 output_object、agent_trace 及冻结输入核对。当前单跑完成后再批量，未主动制造同病历并发争锁。取消仅针对本轮新建取消用例。','',
 '## 正向核对','',
 '| 证据项 | 本轮结果 |','|---|---|',
 f'| 报告与绑定 | {len(reports)} 份，完成度 {summary["report_completions"]}；{summary["bindings_ok"]}/{len(reports)} 与冻结绑定一致 |',
 f'| 病历引用 | {cit.get("passed",0)}/{cit.get("total",0)} 同病历、同运行、逐字、已交付区间且可引用；跨病历失败 0 |',
 f'| 原文与续读 | 原文工具 {read_calls} 次，{read_calls-len(errors)} 成功、{len(errors)} 明确错误；补读引用 {cit.get("read_original_citations",0)} 处通过；长页 continuation 调用 {long["read_original"]["continuation_calls"]} 次，续读引用 {long["citations"].get("continuation_citations",0)} 处通过，第二包仍 has_more=true |',
 f'| 材料覆盖 | {consistent}/{blocks} 块满足 expected = delivered + pending；未交付对象显式 pending |',
 f'| 基本信息首包 | 原版三次分别交付 {basic_counts}；pending 均为 0 |',
 f'| 诊断首包 | 原版三次分别交付 {diagnosis_counts}；pending 均为 0 |',
 '| 用药台账 | 29/29、8/8；缺失 0、多余 0、重复 0；29 条 not_applicable 是模型分类，未作临床认可 |',
 f'| 预取计算 | 8/8 复核通过：{dict(collections.Counter(x["kind"] for x in computed))}；起止时间回到原文、时长独立复算、质量/体重核对、每日按 bid ×2 复算 |',
 '| 缺计算输入 | 原预取两次分别 132、50 个 missing，显式保留缺口，不计入计算成功 |',
 f'| 循环计算工具 | {tools.get("calculate_record_values",0)} 次；摘要未保留全部数值输入，不当作额外独立算术核验 |',
 f'| 依据 | 最终保留 {basis.get("passed",0)}/{basis.get("total",0)} 来自本轮交付及对应文档/切片；结果合同拒绝 {sum(x["contract_rejections"] for x in reports)} 次 |',
 f'| 精确模板绑定 | 7 次常规检查冻结的模板均为 check_one_record / v1 / general_record_check；见 frozen-declarations.json |',
 f'| 冻结预算 | {sum(d["limits"]["formula_matches"] and d["limits"]["independent_bound_parse_chars_match"] for d in reports)}/{len(reports)} 与绑定 parse 的全文字符量及公式独立核对一致；ddacf3e9 为 538210 字符，C=1080000，其余 C=360000 |',
 f'| 批量 | 顺序 {sum(x["input_matches"] for x in batch["items"])}/3；concurrency={batch["configured_concurrency"]}；两子运行启动 {batch["children"][0]["started_at"]} / {batch["children"][1]["started_at"]}（UTC）；不存在项 workflow_batch_record_unavailable |','',
 '引用逐条对 patient_record_returned_sources 的宿主来源核对身份、逐字内容、真正交付区间和可引用状态；依据逐条对本轮交付列表和 retrieval_chunks 的文档身份、正文核对，拼接摘录按逐段空白规范化。不是源 PDF 图像或临床结论人工审核。','',
 '4459ee6d 的四次常规检查中，当前单跑及原版定向第 3 页保留指南第 6 页⑦双抗条款；批量子项未保留该特定条款，原版普通单跑降级无问题。四次问题正文“未见适应证/无适应证/缺乏适应证”计数均为 0。逐运行值见 check 文件，不推断临床正确。',
 '原材料大病历 partial 的 gap 为 '+str(material[1]['gaps'])+'；台账齐全仍不足以证明各检查维度完成。','',
 f'本轮原版普通单跑 `{rid_for["原版单跑-4459ee6d"]}` 未完成：宿主已按 findings_complete 收尾，最终草稿触发 report_shape_invalid（ValueError），运行按现有格式降级规则变为 success / not_completed；保留 {byname["原版单跑-4459ee6d"].get("preserved_manual_findings",0)} 条已核验事实供人工核对，不输出问题结论。未发生 #1140 拦截。现有 trace 没有保留草稿完整字段，不能进一步归因为某个缺字段，也未证实为后端缺陷。此样例算降级证据，不算完整成功。','',
 f'本轮长页运行 `{long["run_id"]}` 真实触发一次纯文本收尾重试：首轮 finish_reason=tool_calls、正文 0 字，重试模式 text_only 后 finish_reason=stop、正文 755 字，最终 completed 且续读引用通过。相比 10-24，本轮补到了 #1137 这条真实分支；未发生收尾调用异常 failure。真实运行的 #1140 拦截计数均为 0，其定向负例由上述单测证明。','',
 '## 负例','',
 '沿用 10-24 清单，逐条本轮重跑；只保存 HTTP、机器码及运行数变化。','',
 '| 用例 | 本轮结果 | 新运行数 |','|---|---|---|']
for x in negative:
    detail=x.get('error_code') or ','.join(x.get('validation_types',[])) or ('ready='+str(x['ready']) if 'ready' in x else '正常返回')
    lines.append(f'| {x["case"]} | {x["http"]} / {detail} | {x["run_count_delta"]} |')
lines += [f'| 运行中取消 | running → cancelled；无 output_object；已发生 {call_counts[rid_for["取消用例"]]} 次模型调用保留统计 | 1 |',
 f'| 不存在页 | `{rid_for["原版诱导负例-975afb2d"]}`：record_tool_arguments_invalid / PATIENT_RECORD_PAGE_ARGUMENT_INVALID，之后完成正常检查 | 复用试跑 |',
 '| 空检索诱导 | 同原输入要求 XYZ不存在词123；trace 不保留精确关键词/匹配数，不能证明该精确空查询已执行，仍列未验证 | 复用试跑 |',
 '| 连续读 6 次未记录，第 7 次 | 现有合成单测：底层派发 start 仅 0–5、returned 仅 6 包，第 7 次仅返回 RECORD_FINDING_REQUIRED_BEFORE_MORE_READS，不派发、不交付原文 | 0 |',
 '| 连续被拦 3 次 | 现有合成单测：findings_required 收尾，停止继续读取，未交付材料保持 pending / not_checked；完成度按真实覆盖判定 | 0 |','',
 '第 7 次守卫来源：backend/tests/unit/test_record_findings_self_stop.py 的 FindingReminderAndSubmitTests.test_seventh_original_read_is_blocked_before_dispatch_and_delivery（342 行起）及其余 6 条相关测试，本轮 7/7 通过。guard-tests.json 保存测试清单及源文件 sha256。测试使用合成模型/工具，运行真实宿主循环；为避免统一 bootstrap 启动 Redis/测试 PG，执行器只替换测试引导，并将事实开关设为原测试引导使用的 true、拒绝全部网络、临时文件限定工作区。未修改测试方法或后端逻辑。初次隔离引导未带事实开关导致材料准备阶段报错，修正执行器后复跑通过；不把该引导错误算作产品缺陷。此证据是单测，不冒充真实模型轨迹。','',
 '不存在页的持久化摘要只观察到 error/reason，未留完整 retryable/citation_eligible 时保持 null，不把代码设计字段写成端到端实测。普通成员已安装技能后的运行越权仍未验证。','',
 '## #1139 / #1140 对八项证据的影响','',
 '| 变化 | 影响及证据边界 |','|---|---|',
 f'| #1139 依据声明补齐 | patient_record_result_contract.py:480–524、1162：仅 skill_defined_scope，正文合法单来源 basis token 先经同运行实际交付 gate，再补 basis_refs；未知、跨运行、未交付不放宽。直接影响 template 报告问题/依据保留，也影响本轮所有使用该报告合同的 encounter、材料和原文结果。各项引用/依据均重核；本轮 reference_normalizations 审计共 {normalizations} 条，此计数也包含旧格式规范化，不能单凭它断言“漏填声明补齐”分支触发。未对该分支额外故障注入。 |',
 '| #1140 读取前守卫 | deep_agent_tool_runtime_service.py:5579–5598：record_findings 启用且已有 6 次读取未记录时，第 7 次在重复计数、派发、原文交付之前被拦；record_finding 成功才复位；第 3 次拦截触发 findings_required。直接影响原文工具及常规单跑/批量子报告的完成语义。上述单测补证；真实运行的拦截次数见逐运行 finding_guard，不假定一定触发。 |',
 '| #1140 覆盖与标签 | material_blocks/skill_input.py:1216–1221、runtime_limits.py:15：findings_required 的 completed/partial 依真实材料和检查覆盖，不能仅因停止就认定全读或全检。本轮 29/29、8/8 台账及所有块覆盖重核；预取算术本身未因守卫改变。 |',
 '| 批量与输入 | 两项输入绑定、顺序、失败隔离的合同未因 #1139/#1140 改变；会受子报告引用修复及读取节奏间接影响，因此同数据重跑单份与三项批量，而非复用旧结果。 |','',
 '## 模型调用与新增对象','',
 f'按本轮 {len(ids)} 个显式 run_id 关联 llm_call_audit，逐 HTTP attempt 共 **{total_calls} 次**，模型均 **qwen3.8-27b**；非 qwen 调用 **0**，**MiniMax 模型及 MiniMax 端点调用 0**；缺失原始端点审计 {summary["model_totals"]["missing_raw_endpoint"]}。端点只在 DB 内计算禁用匹配布尔/计数，不输出端点或凭据。每 run 次数见运行清单，按 task/model/HTTP 汇总见 summary.json。',
 'HTTP 分布：'+str(dict(collections.Counter({str(code):sum(x['calls'] for x in summary['model_audit'] if x['status_code']==code) for code in {x['status_code'] for x in summary['model_audit']}})))+'。task 分布：'+str(dict(collections.Counter({task:sum(x['calls'] for x in summary['model_audit'] if x['task_name']==task) for task in {x['task_name'] for x in summary['model_audit']}})))+'。守卫单测真实模型调用为 0。','',
 f'- general_runs：{len(ids)} 个；完整 ID 见运行清单及 inventory.json，父子关系见 summary.json / batch.json。',
 '- 新技能 0、新技能版本 0、新发布 0；未删除、归档、恢复或修改已有资产，未操作 PPI 表格技能 963721a2 / b28d80d2。',
 '- 正常运行派生证据：'+str(summary['new_objects'])+f'；llm_call_audit {total_calls} 条。上下文数量不等于模型调用次数。',
 '- 文件：本报告、同名 registration-draft.json 和本轮 .evidence/；清单/hash 见 manifest.json。未在工作区外写取证文件，无 commit/push/PR。',
 '- 已有病历、资料和用户数据没有通过本轮接口修改；只新建正常试跑及其宿主证据。','',
 '## 与 10-24 的差异','',
 '| 项 | 10-24 | 本轮 |','|---|---|---|',
 '| 部署 | a4ed7021e | 9a4858d8f |',
 '| 技能/病历 | 原版、当前发布版、四份数据 | 相同；未新建试验技能版本 |',
 f'| 常规检查 completed | 7/7 | {ppi_completed}/{len(ppi)}；单轮样本不能推断总体准确率 |',
 f'| 报告引用 | 62/62 | {cit.get("passed",0)}/{cit.get("total",0)} |',
 f'| 材料块自洽 | 21/21 | {consistent}/{blocks} |',
 '| 台账 / 预取计算 | 29/29、8/8；计算 8/8 | 相同；partial 仍显式保留 |',
 f'| 原文工具 / 补读引用 | 15 次 / 53 处 | {read_calls} 次 / {cit.get("read_original_citations",0)} 处 |',
 f'| 续读 | 1 次，引用 1 处，尚有更多 | {long["read_original"]["continuation_calls"]} 次，引用 {long["citations"].get("continuation_citations",0)} 处；仍不声称已读完 |',
 '| 新负例 | 无第 7 次读取拦截证明 | #1140 合成单测补证 7/7 |',
 '| 101 / 301 项 | 受理后全失败 / 拒绝 | 相同 |',
 f'| 模型调用 | 111，MiniMax=0 | {total_calls}，MiniMax=0；取消时点不同，不能直接当性能改进 |','',
 '## 未验证及限制','',
 '1. 临床判断、29 条 not_applicable 的正确性、剂量临床适用性、源 PDF 图像均待获授权临床人员复核。',
 '2. 空检索精确执行未验证；未知/过期 cursor、院内快照 unit 定位、供应商 4xx 降级没有专项实测。',
 f'3. 异常收尾的实测计数：tool_call_retry={summary["closing_retries"]}、failure={summary["closing_failures"]}；未观察到的分支不宣称通过。#1139 漏声明补齐未单独注入；#1140 第 7 次守卫以单测为补证。',
 '4. 基本/诊断首包已全交付，指定 pending_reads 字段补读分支未复现；长页验证了续读及引用，未把它写成最终 has_more=false。',
 '5. 300 份真实病历容量、普通工作流 50 项、同病历并发争锁、四步创建 UI、成员已安装技能后运行越权均未验收。',
 '6. 模型工具摘要不保存所有输入与完整错误对象；目录依赖范围和进程部署关联的局限如前。草稿未获批准，不能据此宣称全部病历能力或端到端产品已正式转正。','',
 '完成条件满足，停止取证。**READY**；等待独立审阅与批准，正式登记仍未生效。','']
report_path.write_text('\n'.join(lines))

common=dict(acceptance_date='2026-10-25',dataset_hash=read('dataset.json')['dataset_hash'],catalog_revision=before['catalog_revision'],
    dependencies_hash=before['dependencies_hash'],evidence_summary_ref=ev+'/summary.json',model_calls=total_calls,
    model_name='qwen3.8-27b',minimax_calls=0,excluded_run_prefixes=['a5dec031','b60704db','9e0f61b1'])
run_reports=[x['run_id'] for x in reports]
specific=[
 dict(run_ids=run_reports,reports=len(reports),binding_matches_output=summary['bindings_ok'],prepersist_authorization_rejections=7,cancelled_without_report=1),
 dict(run_ids=[batch['run_id']]+[x['run_id'] for x in batch['children']],parent_run_id=batch['run_id'],child_run_ids=[x['run_id'] for x in batch['children']],configured_concurrency=batch['configured_concurrency'],ordered_items_matching=3,unavailable_items_failed=1,limit=300,over_limit_301_http=422,historical_101_http=200,batch_evidence_ref=ev+'/batch.json'),
 dict(run_ids=[d['run_id'] for d in material],computed=8,computed_verified=8,kinds=dict(collections.Counter(x['kind'] for x in computed)),source_run_id=material[1]['run_id']),
 dict(run_ids=[d['run_id'] for d in old_single],material_blocks_consistent=consistent,material_blocks_total=blocks,old_single_coverage=current_basic),
 dict(run_ids=[d['run_id'] for d in old_single],material_blocks_consistent=consistent,material_blocks_total=blocks,old_single_coverage=current_diagnosis),
 dict(run_ids=[d['run_id'] for d in material],ledger_expected=37,ledger_actual=37,per_run=[29,8],missing=0,extra=0,duplicates=0),
 dict(run_ids=[d['run_id'] for d in ppi],ppi_check_runs=len(ppi),ppi_completed=ppi_completed,clinical_review='待药师',closing_retries_observed=summary['closing_retries'],closing_failures_observed=summary['closing_failures'],reference_normalizations=normalizations),
 dict(run_ids=run_reports,calls=read_calls,citations_from_read_original=cit.get('read_original_citations',0),citations_verified=cit.get('read_original_citations',0),invalid_page_error='record_tool_arguments_invalid',invalid_page_reason='PATIENT_RECORD_PAGE_ARGUMENT_INVALID',negative_run_id=rid_for['原版诱导负例-975afb2d'],continuation_run_id=long['run_id'],continuation_calls=long['read_original']['continuation_calls'],continuation_citations_verified=long['citations'].get('continuation_citations',0),seventh_read_guard_source='existing_synthetic_unit_tests',guard_tests_passed=7,guard_evidence_ref=ev+'/guard-tests.json'),
]
limitations=[
 ['四步创建 UI 未验收；成员越权只在病历读取 API 上验证，未验已安装技能后的运行路径。','院内导入病历所有者刷新未验证。'],
 ['未跑 300 份真实病历或普通工作流 50 项；未复测并发锁争用。','批量使用同一当前发布子版本及 wrapper，不恢复旧资产。'],
 ['仅核算术及实际来源，不核临床适用性。','证据来自原预取版本管理员试跑；循环计算摘要不构成额外算术核验。'],
 ['基本信息首包全交付，pending_reads 特定字段补读分支未触发。','大材料存在显式 pending，不代表整份病历全读。'],
 ['诊断首包全交付，pending_reads 特定字段补读分支未触发。','大材料存在显式 pending，不代表整份病历全读。'],
 ['29 条 not_applicable 未做临床复核。','8/8 台账报告仍 partial，台账齐全不等于检查维度完成。'],
 ['completed 按问题完成，不代表全文已读或临床认可。','空检索精确执行、异常收尾未观察到的分支不视为通过。','#1139 实际声明漏填补齐未专项注入；normalizations 也含旧格式规范化。'],
 ['长页续读成功并被引用，不宣称最终 has_more=false。','未知/过期 cursor、院内快照 unit 定位未专项实测；错误完整对象字段未端到端观察。','#1140 第 7 次不交付原文及三次拦截收尾以现有合成单测补证，非真实模型轨迹。'],
]
old_draft=json.loads((r.OUT.parent/'record-real-acceptance-2026-10-24.registration-draft.json').read_text())
records=[]
for binding,metrics,limits in zip(r.BINDINGS,specific,limitations):
    identity=next(x for x in old_draft['records'] if x['binding_ref']==binding)
    records.append(dict(record_id=identity['record_id'],kind='real_data',entry_ref=identity['entry_ref'],binding_ref=binding,status='passed',
        code_revision=before['code_revision'],implementation_hash=before['bindings'][binding]['implementation_hash'],dependencies=before['dependencies'],
        dataset_ref=report_ref+'#数据集',protocol_ref='tasks/platform-capability/acceptance/catalog-verify.protocol.md',result_ref=report_ref,
        result_hash=hashlib.sha256(report_path.read_bytes()).hexdigest(),metrics={**common,**metrics},limitations=limits,approved_by=None,approved_at=None))
draft=dict(schema_version='runtime_capability_acceptance_v1_draft',note='2026-10-25 本机重新取证草稿，8 项通过；尚未独立批准，未更新正式登记。',
    code_revision=before['code_revision'],catalog_revision=before['catalog_revision'],dependencies_hash=before['dependencies_hash'],records=records)
draft_path.write_text(json.dumps(draft,ensure_ascii=False,indent=2)+'\n')
sys.path.insert(0,str(r.ROOT/'backend'))
from app.schemas.runtime_capability_catalog import AcceptanceIndex
AcceptanceIndex.model_validate(dict(schema_version='runtime_capability_acceptance_v1',records=records))
print('报告及登记草稿已生成；8 个记录格式校验通过；模型调用',total_calls)
