"""Render only the public whitelist into the requested Chinese report."""
import json,re
from pathlib import Path
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[2]
def read(name):return json.loads((HERE/name).read_text())
platform=read('platform-exit.json');focused=read('focused-exit.json');inventory=read('inventory.json');probe=read('query-probe.json');draft=read('test-draft.json');real=read('real-summary.json');cleanup=read('real-cleanup.json');manifest=read('manifest-check.json')
platform_log=(HERE/'platform.log').read_text()
counts=re.findall(r'平台离线验收：通过；执行 ([0-9]+)，失败 ([0-9]+)，错误 ([0-9]+)，跳过 ([0-9]+)',platform_log)
if platform['exit_code'] or not counts or counts[-1][1:]!=('0','0','0'):raise RuntimeError('platform_zero_skip_required')
platform_count=int(counts[-1][0])
labels={'table_header_or_time_semantics_missing':'表头或时刻语义缺失','actual_administration_time_missing':'实际给药信息需核实','procedure_recommendation_table_missing':'手术品种推荐表缺失','incision_category_missing':'切口相关信息需核实','reference_incomplete_hint':'规范覆盖不足','missing_or_ambiguous_information':'事实缺失或歧义','caution_or_confirmation':'需核实','other':'其他','submission_shape_error':'提交结构错误'}
lines=['# 逐项小包：表头交付、上下文检索与测试草稿（s4）','',
'状态：PARTIAL。通用交付机制、声明及回归已完成；本病历表头和实际给药时刻仍有可靠来源缺口，附录召回未改善。真实判定以以下持久化结果为准。','',
'固定目标：宿主交付可靠表头或显式缺口；检索追加本项已成功准备的上下文原文值和对象名；只补指定未发布测试草稿声明。完成度分别由实际窗口/缺口、查询内容与上限、草稿逐字段比对、零跳过平台验收及一次隔离 s4 证明，不以运行 success 代替临床正确。','',
'基线 HEAD / origin/main 均为 `0be398dd27aef07aca680c8c9f4da9adde21820a`，分支 `fix/packet-table-headers-context-query`。已读 AGENTS 决策标准、两份优先文档、主仓计划 §15、PR4a / issue-gate 报告及创建协议/能力来源索引。接线沿用本次用户已明确授权；未另设技能、runtime、规则政策或发布流程。','',
'## 现场因果链与接线','',
'- `BoundRecordReader.read` 已调用 `patient_record_tools.table_header` 解析可靠 HTML `<th>` 表头，但原返回 item 未携带 `table_header`，`per_object_scope_service.original_rows` 因而取不到。现只返回完整读窗内的原表头，按同一 source_ref 与准确偏移交付表头/对象行。表头、行分别通过既有 actually_sent / sent_ranges 与逐字依据门；表头不能替代对象自身依据。与 KB 表格上下文一致地携带可追溯原结构，不把病历物理原文改造成 KB 的复合引用协议。','- 原生 rows 无明确表头角色时不凭首行、词义、日期位置或医嘱模板猜列名；`PacketInput.read` 对实际表格行标记 `packet_table_header_unavailable`。不修改解析资产，也不重新解析病历。','- 原查询只使用 focus_fields，PR4a context 在资料检索后才准备。现先通过既有 RecordContext.prepare 成功准备本项声明字段，只将成功的原文窗口值作为临时纯文本查询数据；资料读取后再按原容量 staged 交付缓存原文。准备与实际发送分开，查询使用不授予引用权限，不把上下文正文重复放入模型 fields。','- 查询顺序为 source_quote（空时 label）→ object_scope → 既有 focus_fields → 本项已成功准备的 context fields → 对象名称。保留 NFKC、空白规范化、16000 字符上限、top_k=3、最多 3 次读取、一次资料搜索和原纠正次数；失败/歧义上下文不进查询，无模型补检。','- 主轨仍为 Python `tool_runtime_v1` / `per_check_packet/v1` / medication_entries，原 `resolve_item_basis`、`object_basis_present`、`qualify_item` 与结论门不改。硬判/非硬判范围及指南/本院依据要求沿用原声明与 §15。规则接线在本包 N/A。','',
'现场库存：指定基草稿存在且未发布，4 个检查项；病历目录 complete。'+f"技能 {inventory['skill_count']}、package {inventory['package_count']}、绑定 KB {inventory['kb_binding_count']}、规则集合 {inventory['rule_collection_count']}。复用既有资产，不创建 package/template/知识文档/规则。第 59、61 页存在原生 rows 与 HTML 表格资产，但可靠表头计数为 0；执行/护理/给药/输液文书名称变体计数为 {inventory['execution_variant_count']}。",'',
'## 同一指南离线检索对比','',
'直接调用既有 document_retrieval_gateway；固定指南 ID `3c5ba92b-8d35-4fab-a53c-bfec1e42d687`、相同 ACL/文档范围、candidate_budget=12、context_token_budget=0、allow_linearrag=false。复用旧运行已成功准备的 selection 原文窗口，不做新的推理模型调用。命中定义：同一候选位于第 73/74 页且同时含“切口”和“头孢唑林”；不将其他原则条文计为推荐表。','',
'| 对象 | 查询 | 字符 | 前 3 页 | 前 6 页 | 前 3 / 前 6 / 12 候选推荐表命中 |','|---:|---|---:|---|---|---|']
for r in probe['rows']:
 lines.append(f"| {r['object_no']} | {'改前' if r['mode']=='before' else '改后'} | {r['query_chars']} | {','.join(map(str,r['top3_pages']))} | {','.join(map(str,r['top6_pages']))} | {r['top3_appendix_hits']} / {r['top6_appendix_hits']} / {r['candidate_appendix_hits']} |")
lines+=['','四个改后查询都加入两项成功准备的上下文及对象名，但推荐表命中仍为 0。追加上下文输入不能保证召回；本次没有证明第 73–74 页进入实际读取，不以查询包含手术信息冒充选药判断改善。未调排序、放大额度、加补检或专病词规则。','',
'## 未发布测试草稿','',f"新草稿 `{draft['version_id']}`，基于 `48a93a9a-a6d1-49ad-8640-da8209224c5c`，标签含“测试资料 Claude 代确认”，未发布。duration 增加与 selection 相同的 incision_category / 手术记录原文来源；字段在宿主本父运行共享准备。",'',
'first_dose_timing：本病历完整目录无可用执行/护理/给药/输液文书，未伪造实际给药时刻声明或来源。现有开立时间不能替代实际给药，既有 incision_start / anesthesia_start 保留。若另有未归档文书，属于新的资料输入，不在本次数据中。','',
f"四个 duration 包的切口类别均实际送达第 11 页、各 6 个原文窗口，context gap 为 0；复用 selection 已准备的字段，新增逻辑准备为 0。全运行 7 个唯一 context 字段各准备一次。\n\nAPI 新草稿内容与提交 DTO 比对、恢复允许改动后与基草稿逐字段比对均通过：other_content_unchanged={draft['other_content_unchanged']}；原 bundle 保留={draft['bundle_preserved']}，不会随私有正文删除。其余检查项、范围、角色门、指令与预算不变。",'',
'## 回归及执行隔离','',
f"聚焦：165 项通过，失败/错误/跳过 0；unittest 42.730 秒，runner {focused['seconds']:.3f} 秒。新增 8 项合成回归覆盖表头送达/窄读窗不泄漏/缺表头不猜、实际发送引用门、声明限定与顺序、准备缓存与不重复发送字段、失败上下文不进入查询、包含新增数据的规范化与上限、测试草稿声明。既有 PG 封存/恢复与引用隔离回归一起执行。首次开发检查的 8 项中有 1 项 fixture 缺 encounter_context，已修正后随聚焦和平台通过；不称作生产修复前失败证据。",'',
f"平台全量：runner exit={platform['exit_code']}，{platform['seconds']:.3f} 秒；{platform_count} 项通过，失败/错误/跳过均为 0。manifest 原 {manifest['old_groups']} 组及顺序/内容保留，只在末尾追加第 {manifest['new_groups']} 组；前缀字节保持。全局 /tmp/yxdp2-test-all.lock 覆盖每套测试库创建到删除及真实实例执行；启动前 pg_stat_activity 达到 45 时每分钟复查，低于 45 才进入。测试库用后删除，同一时刻只跑一套。",'',
'## 唯一真实 s4','',f"运行 `{read('real-identity.json')['run_id']}`；隔离 8017、先确认 Redis DB 9 为空、随机 packheaders_eval_* agent_runtime schema；8000/3000 未重启。新草稿只提交一次，未重跑。模型配置只由主仓 scripts/dev/run-with-local-env.sh 加载；禁止模型使用 false；模型集合与 issue-gate 相同={real['models_match_issue_gate']}。结果 status={real['status']}，validate_saved / 父提交 seal 核验通过。",'',
f"完整分母 {real['expected_pairs']} 对；模型提交 {real['model_submitted_pairs']} 对，宿主范围外 {real['host_scope_pairs']} 对。issue={real['conclusion_codes'].get('issue',0)}，no_concern={real['conclusion_codes'].get('no_concern',0)}，manual_required={real['conclusion_codes'].get('manual_required',0)}。本次范围内对象为 1/2/6/7，与 issue-gate 一致；两次都是 16 包。成本比较只报告观察值，本次调用、token 与耗时均增加，未证明判定改善。",'',
'| 对象 | 检查项 | 模型每轮 → 最终 | 已接受依据角色 / 页码 | 模型理由指向 |','|---:|---|---|---|---|']
for p in real['packets']:
 codes=' / '.join(s['conclusion_code'] for s in p['raw_submissions']) or '无有效提交'
 basis='；'.join(f"{role} {','.join(str(n) for n in sorted({b['page_no'] for b in p['basis'] if b['role']==role and b['page_no'] is not None}))}" for role in sorted({b['role'] for b in p['basis']})) or '无'
 reasons='、'.join(dict.fromkeys(labels.get(s['primary_reason_category'],'其他') for s in p['raw_submissions'])) or '无有效提交'
 lines.append(f"| {p['object_no']} | {p['check_id']} | {codes} → {p['final']} | {basis} | {reasons} |")
lines+=['','理由类别由原始理由作白名单归类，仅标记主要原因，不抄原文，也不将分类器视为临床正确性校验。逐包原始码、最终码、角色/页码、缺口、拒绝码与准备次数见 real-summary.json。','']
if not real['issue_support']:lines+=['逐个最终 issue 的依据页、条款类别与实质支持核验：N/A，本次没有最终 issue。送达原文或引用接受本身不证明条款适用。','']
else:
 lines+=['| 对象 | 检查项 | 依据页/角色 | 条款类别 | 是否确实支持 |','|---:|---|---|---|---|']
 for i in real['issue_support']:lines.append(f"| {i['object_no']} | {i['check_id']} | {'；'.join(str(b['page_no']) for b in i['basis'])} | 待实质核验 | 未证实，不能当已支持 |")
 lines+=['']
headers=real['table_headers'];matches=[h['query_hash_matches_delivered_context'] for h in headers if h['query_hash_matches_delivered_context'] is not None]
lines+=[f"表头缺口 {sum(h['header_gap'] for h in headers)} 包，实际发送表头窗口 {sum(h['sent_header_windows'] for h in headers)}；可重建的上下文查询哈希一致 {sum(matches)} / {len(matches)}。没有可靠表头的 native rows 继续阻断硬判；本次模型先提交的全是人工，没有 issue/no_concern 被宿主降级。",'',
'| 指标 | issue-gate | 本次 |','|---|---:|---:|',f"| HTTP 尝试 / 逻辑调用 | 26 / 26 | {real['http_attempts']} / {real['logical_calls']} |",f"| 输入 token（含缓存） | 145540 | {real['prompt_tokens']} |",f"| 缓存输入 token | 38656 | {real['cached_prompt_tokens']} |",f"| 输出 token | 15845 | {real['completion_tokens']} |",f"| 输入 / 输出 usage 未知数 | 0 / 0 | {real['unknown_usage_attempts']} / {real['completion_usage_unknown']} |",f"| 数据库运行秒 | 115.241 | {real['persistent_seconds']:.3f} |",f"| 墙钟秒 | 未完整记录 | {real['wall_seconds']:.3f} |",'',
'## 清理与边界','',
f"隔离进程已停止={cleanup['process_stopped']}；随机 schema 已删除={cleanup['runtime_schema_removed']}；Redis DB 9 剩余键 {cleanup['remaining_keys']}。本工作区 .private-run/ 正文、SSE、工作簿、私有后端日志已删除；保留应用原本要求的受控运行台账和未发布草稿。交付仅结构/代码/计数/哈希/页码/理由类别，无病历正文、姓名或患者编号。终态见 final-state.json、delivery-source-hashes.json。",'',
'Now：通用表头送达/缺口、成功上下文查询、指定测试草稿、回归、唯一 s4 与清理。Later：如另行授权，修复解析资产的明确表头来源、补入实际执行文书、定位指南推荐表的召回原因。Not needed：专病平台代码、加模型补检、换模型、扩大额度、新基础设施/规则政策、发布、Git 写操作。','',
'不改主仓源码，不 SSH、不 commit/push；由 Claude 审核并提交本工作区 task 文件。既有 .codex-out/ 未改动。根因缺口与附录召回仍未闭合，因此本包不宣称临床判定已有改善。','']
(ROOT/'tasks/platform-capability/per-check-packet-table-headers-context-query.report.md').write_text('\n'.join(lines))
print('report_saved')
