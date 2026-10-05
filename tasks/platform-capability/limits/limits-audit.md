# 数值限额审计（2026-10-05，只读生产侧）

结论：当前最直接的问题不是“模型只能处理4096/8192”，而是**宿主把展示长度当作协议有效性，以及把材料大小预算落实为事实/原文删减**。reason 30/60、recommendation 40/0、任意检查/引用数组个数不应使整张处方失败。证据成员、来源身份、实际交付子范围、完整性台账与防失控预算仍须保留。现有证据不足以给出一个新的、可辩护的模型token上限；本审计不建议凭感觉翻倍。

本轮目标：列清指定路径的数值约束、当前值来源、超限语义与近期触发；交付有界、只用合成数据的探测脚本。本轮完成条件是可复查的审计与脚本，不包括修复、模型测量、临床验收或发布。

## 范围、时间和证据等级

- 工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-limits`，分支 `docs/limits-audit`，审计基线 `32f9c4f35a47287cf1e993d4a7ebce48335343e2`。起始仅有用户未跟踪的 `tasks/platform-capability/limits/` 日志/提示文件；保留不改。
- 覆盖PPI固定V2定义、实际执行器/账本、处方材料、结果合同、供药天数、共享检索caps；L7 `material_blocks/*`、工具交付分页与报告合同；M4 `patient_record_facts*` 及实际调用预算/worker配置；创建助手服务/schema/投影/相关前端；V2 registry及真正编译、运行处的重复限制。没有把别的Default Agent、OCR或通用Agent全部实现算成本次主路径；与共享文件同列的非当前分支明确N/A。
- “数值限额”包括上下界、次数、时限、分页窗口、截断、预留和影响识别/排序的阈值。协议版本、数组索引取末项、哈希长度、日期regex、标准单位换算不是容量上限，不能按“remove”处理。供药天数没有任意最高天数：正值、单位兼容和容器取整是算术正确性；7/3天在PPI召回查询中，是临床证据规则，并非宿主截断。
- 数据库 `postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review`：连接使用 `options='-c default_transaction_read_only=on'` / `PGOPTIONS`，并显式 `SET default_transaction_read_only=on`；已核对 `SHOW` 为on。仅SELECT，只输出计数、状态、长度、预算、标签是否存在等汇总。没有打印患者原文、事实值、处方内容、模型答复或error_text。
- 观察窗口为北京时间2026-10-03 00:00至2026-10-05本轮快照（首次主要汇总10:54:42，后续只读补充）。这是“最近两天至今”的运行混合样本，包含验收/试跑/预览，不能称为医院生产故障率。按created_at选入；未逐条证明其执行代码恰是本工作树SHA。
- 表格来源使用 `git blame --line-porcelain HEAD -- <file>` 的真实作者、作者日期（UTC）、commit。它证明**当前值所在行**的Git归属，不证明真人决策者或执行Agent身份。合列数值的主来源是所列行；重复实施位置和变更史另列，不能把一个行作者推断成所有历史值作者。

类别：**a** 模型/接口能力范围（代码声明不等于实测）；**b** 防失控/费用/内存/调度保护；**c** 证据、事实、身份与一致性规则；**d** 格式/展示/任意size偏好。混合限制必须按分量处理：例如reason的“非空”保留为c，“≤100”软化为d；merge至少2输入的结构语义保留，但最多10的偏好可移除。

“软化”不是裁残JSON或裁掉证据：模型提示保持简短；宿主先验证完整结构和证据，再对**展示文本**生成带 `truncated/original_length` 的摘要，保留完整原值。机器ID、原文quote、剂量、否定词、来源范围、可执行bundle不能靠字符切片变成可用数据。超出真实能力/资源时应分包、保存已验证项、标未检查及可恢复游标；不把缺口包装成“合理/全部完成”。

## 最近运行的独立汇总

| 证据编号 | 分母与发现 | 可以证明 / 不能证明 |
|---|---|---|
| E1 PPI模型 | `llm_call_audit` 217次/217 logical_call；192 HTTP200，25 HTTP400。4096请求：2次中1次length；8192请求：190次中5次length。成功返回最大输入33124 token、最大完成8192。 | 输出预算确实触顶6次；不能把25 HTTP400归因于context/size。audit错误文本未给可归因信息。33124是已返回usage，不是正确输入上限。 |
| E2 L7报告调用 | `patient_record_skill_run` 351次；350 HTTP200，1次400（response_format），3次length，299 stop、45 tool_calls、4缺finish_reason。最大输入27489 token，完成8192。 | 有输出截断；requested_max_tokens元数据缺失，不能认定所有调用都设8192，不能认定tool_calls是完成报告。 |
| E3 PPI逐项账本 | 247项：177 success、30 pending、25 workflow_llm_failed、8 workflow_llm_output_invalid、6 workflow_table_result_invalid、1取消。5个唯一项保存8条 `maxLength` reason诊断；未见recommendation超长或maxItems诊断。 | reason尺寸可以使项失败。诊断不含validator_value，无法将5项拆成30字和60字各几项。pending不是失败；上述技术失败不等于临床“不合理”。 |
| E4 材料预算 | 131个general_run中113个有material_run_budget；99运行status=success、14 failed。去重后累计input cap24、KB cap8、supplement round cap6、outer cap2、input cap1、reason为空72。实际attempts1–6、outer1–5、QA0–3、输入累计24777–114716、elapsed17.863–269.595秒、prefetch51–115包。 | 所有113个快照的主要limits均为30000/120000/5/12/300，与本树一致。累计cap可在“下一次”准入前触发，所以累计未达120000也会拒下一次。未见time/QA/model-total/prefetch终止码，不等于那些阈值永远够。 |
| E5 材料删减/缺口 | 51/113运行出现first_input_budget；输出与trace中的相同对象重复存储，按唯一run去重。prefetch的pending出现于medications13、basics113、diagnoses113、procedures113、key_labs107、topic_search2。62运行保存基础标签列表，其中38交付了体重标签。 | 首轮删减已发生；pending包括过滤/源范围/不同版本行为，不能全部算成block-budget命中。未交付体重标签不证明源病历有体重，也不能证明全部由预算导致。没有原始与compacted的逐finding对照，不能量化compaction“压掉多少临床问题”。 |
| E6 报告纠错 | 113运行中17出现gap_shape_invalid、10 report_shape_invalid、10报告阶段再次返回topics；7运行有material_salvage。trace最多保留10条rejection/轮。未见not_applicable_reason_required。 | 格式问题/挽救存在；拒绝列表受截断，未见100字reason错误不等于0次。结果contract没有30字maxLength，L7的30字仅prompt。 |
| E7 M4 | 12个generation：6旧ruleset/23 superseded、6 ruleset/25 published；本树ruleset/26。1874 work item：1132 complete且无error；574 failed/FACT_STEP_FAILED、attempts=3；其余有明确schema/coverage/字段等错误。详细分组如下。五条fact路线合计16685调用；7855次400。audit不存finish_reason/请求预算；最终work中无MODEL_OUTPUT_TRUNCATED。 | 分别是generation发布、工作项状态与HTTP调用，不能混作一个成功率。旧工作项错误无法推断是本树/26触发；HTTP400与FACT_STEP_FAILED不足以说明限额根因。 |
| E8 创建助手 | 2417调用/2416 logical_call；2368 HTTP200、47 HTTP400、2 ReadTimeout；最大usage输入149299、完成2285。nl_authoring_events该窗口0行。 | 已知请求分布，未知turn数量/成功候选/哪条预算命中；不把2417调用当2417轮，也不凭149299断言模型正确理解149299 token。Redis会话/旧需求恢复没有在本次读取。 |
| E9 PPI响应保留 | 近期账本183个已保存model_response，truncated=true为0。 | 65536存储cap未见实际触发；它和模型length是两种不同截断。 |

M4精确工作项分组（status / error / attempts / 数量）：

```
complete / none / 1 / 1132
failed / FACT_STEP_FAILED / 3 / 574
failed / FACT_SCHEMA_INVALID / 1 / 46
failed / COVERAGE_INVALID / 1 / 24
failed / FIELD_NOT_IN_EXCERPT / 1 / 22
complete / FIELD_NOT_IN_EXCERPT / 1 / 22
failed / COVERAGE_MISSING / 1 / 16
failed / MODEL_DECLARED_UNREADABLE / 1 / 11
complete / FACT_SCHEMA_INVALID / 1 / 10
complete / MODEL_DECLARED_UNREADABLE / 1 / 5
complete / NOT_COUNTED_BY_RULE / 1 / 4
complete / MODEL_OUTPUT_MALFORMED / 1 / 3
complete / COVERAGE_MISSING / 1 / 2
complete / WRONG_DIMENSION / 1 / 1
complete / COVERAGE_INVALID / 1 / 1
complete / TABLE_MAPPING_INVALID / 1 / 1
```

HTTP200调用耗时（含服务端生成，非整个run）：

| 路线 | n | p50 | p95 | 最大 | 完成token p95 |
|---|---:|---:|---:|---:|---:|
| PPI | 192 | 52.204秒 | 103.045秒 | 114.283秒 | 7567.7 |
| L7病历报告 | 350 | 13.488秒 | 69.426秒 | 132.259秒 | 4327.6 |
| 创建助手 | 2368 | 7.341秒 | 34.099秒 | 95.680秒 | 1230 |

这些分布支持保留有界超时，不能支持“无限等待”，也不能从单次HTTP p95推导整个多轮run的安全时限。

## 已核对的变更史和因果链

PPI结果合同始于 `37905b3bd`（Ryan，2026-10-04）。`8203c4398`（Ryan，2026-10-05）把输出4096→8192，reason4000→60、recommendation4000→40；`1787a8a15`同日再为合理/not_applicable设reason30、recommendation0。于是：长JSON曾因4096截断→用8192和紧凑提示处理→紧凑提示又进入硬schema→即使JSON完整，reason超长仍拒整项。这不是模型能力证据，是宿主格式合同造成的新增失败面。

L7材料预算由 `0e53a440f`（Ryan，2026-10-03）引入；run_budget注释中的0.5估算系数引用五次历史实测0.41–0.44 token/字符，本轮没有重跑。它比字节估算合理，但仍是特定提示样本估算，不是上下文能力标定。当前select_materials确实会先清非用药材料，再去掉用药事实链接；完整导航仍在不代表完整证据在。历史[验收汇总](../../patient-record-platform/l7-acceptance-record-2026-10-04.md)记录了体重被重复年龄/长原文挤掉；这是历史症状，不能作为所有当前版本仍漏体重的结论。

PPI通过 `_build_skill_runtime_tools → build_search_skill_kb_payload_executor`，没有经过search工具dispatch的“3次”计数；所以有诊断时四组查询不应被误报为超过三次。L7走工具dispatch和RunBudget，两处各自有3次保护。PPI实际片段先被共享payload裁到500字符，下游600字符不能找回丢掉的后半段。

创建助手当前Skill为41调用/41轮，V2为64调用/64轮，不是旧8轮。需求输入8000→持久conversation仅前2000→模型仅最近16条，是独立的需求丢失链；增加模型输出tokens不能修复它。M4现在按4000字符/40原子分包，截断再二分，未完成单位有outcome；它不等同于L7按预算删除材料。

## 完整限额表

以下318条审计记录包含合列的同类上/下界和重复实施位置。`未设该限额独立触发计数`表示无法归因，**不是0次**。a类真实输入/输出能力上界目前未知；表中8192/30000/120000/8000等均是宿主预算，不是供应商能力宣告。每条d建议都禁止格式超限直接使整项失败；c规则保留原来的失败/降级语义。

## PPI

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/ppi_review_workflow.py:8`<br>固定PPI批次项数 | 60张 | b | 超出拒绝批次；通用iteration为50 | 保留批次上限；批次输入可分页提交，不丢单项 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-10-04 / `316f4313aa` |
| `backend/app/services/ppi_review_workflow.py:23`<br>固定指南绑定规模 | 1–20文档 | b | 导入定义失败 ppi_guidelines_required | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `316f4313aa` |
| `backend/app/services/ppi_review_workflow.py:27`<br>固定工作流不自动重试 | 1次/节点 | b | 单项节点错误停止本项，继续其他项 | 保留；重试应走已保存逐项账本 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `316f4313aa` |
| `backend/app/services/ppi_review_workflow.py:48`<br>控制单次生成成本 | 8192输出token；旧版4096 | b | length可导致JSON不完整，随后单项失败 | 保留成本防线；格式溢出改分段/单检查恢复；测量前不建议再翻倍 | E1：4096为1/2 length；8192为5/190 length；25 HTTP400不可归因 | Ryan / 2026-10-04 / `8203c43983` |
| `backend/app/services/ppi_review_workflow.py:56`<br>PPI串行调用 | 1 | b | 排队，非失败 | 保留；当前审计没有并发性能证据 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `316f4313aa` |
| `backend/app/services/ppi_review_workflow.py:115`<br>各检索主题分配候选位 | 有诊断2/3/4/3；无诊断5/4/3；总12段 | d | 每组先切片，合计最多12，尾项静默丢弃 | 软化：分页/按必要维度补取并公开未交付数，不宣称全覆盖 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-05 / `1787a8a158` |
| `backend/app/services/table_prescription_material.py:21`<br>输入表规模 | 5000行 | b | 行/列超限拒表；药品超限将本处方blocked，未截掉药品 | 保留资源保护；提供批次/同处方分段计算，必须保留全药关联；不得简单裁药 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `37905b3bd0` |
| `backend/app/services/table_prescription_material.py:22`<br>输入表宽度 | 256列 | b | 行/列超限拒表；药品超限将本处方blocked，未截掉药品 | 保留资源保护；提供批次/同处方分段计算，必须保留全药关联；不得简单裁药 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `37905b3bd0` |
| `backend/app/services/table_prescription_material.py:23`<br>同处方药品数偏好（输入表已有资源保护） | 100药/处方 | d | 行/列超限拒表；药品超限将本处方blocked，未截掉药品 | 软化：完整同处方药品分包与覆盖对账，不能裁药或因101药整处方blocked；费用/总调用保护保留 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `37905b3bd0` |
| `backend/app/services/table_review_service.py:20`<br>固定PPI批次总预算 | count×300+600秒；1–60项→900–18600秒 | b | 总预算终止批次，成功结果保留供续跑 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-10-04 / `316f4313aa` |
| `backend/app/services/table_review_service.py:239`<br>单项时间保护 | 300秒/处方 | b | workflow_table_item_budget_exceeded，仅本项失败 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-10-04 / `316f4313aa` |
| `backend/app/services/table_review_service.py:242`<br>防止超大判断输入 | 60000字符/单项judgement | d | workflow_table_input_invalid，整处方失败 | 软化：按测得token预算交付分段；保留全处方事实与完整性账本 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-10-04 / `316f4313aa` |
| `backend/app/services/table_review_service.py:395`<br>人工恢复重试上限 | 3次/处方 | b | 无剩余项可重试时409拒绝恢复 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `316f4313aa` |
| `backend/app/services/table_review_service.py:453`<br>注册路由能力健康新鲜度 | 24小时 | c | 无新鲜通过记录不允许PPI调用 | 保留；本轮不放宽资格要求 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `316f4313aa` |
| `backend/app/services/table_review_service.py:449`<br>固定审方路由资格而非token能力 | 27B | c | 路由名/能力资格不符拒绝运行 | 保留既有资格；不是模型上下文上限 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `316f4313aa` |
| `backend/app/services/general_workflow_v2_runtime.py:1581`<br>PPI真实HTTP等待/禁自动重试 | 180秒；max_attempts=1 | b | 超时单项workflow_llm_failed | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `316f4313aa` |
| `backend/app/services/workflow_v2_iteration_store.py:7`<br>失败模型响应审计存储上限 | 65536字符 | d | 仅保存前缀，original_chars和truncated显式标记；运行解析使用全响应 | 保留显式存储截断，完整响应可按需外置；不影响单项 | E9：最近已存响应无truncated=true（独立查询） | Ryan / 2026-10-04 / `d019bd651c` |
| `backend/app/services/table_review_result_contract.py:32`<br>兼容checks_json传输长度 | 120000字符 | d | 超过则result_envelope_invalid，整项失败 | 软化：去除格式硬失败，分段/保留完整对象，不裁残JSON | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `103463ed45` |
| `backend/app/services/table_review_result_contract.py:48`<br>reason格式 | 60字符 | d | schema拒绝整个处方 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | E3：5/247项 maxLength(reason)，8条诊断 | Ryan / 2026-10-04 / `8203c43983` |
| `backend/app/services/table_review_result_contract.py:49`<br>建议格式 | 40字符 | d | schema拒绝整个处方 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | E3：未见recommendation的maxLength诊断 | Ryan / 2026-10-04 / `8203c43983` |
| `backend/app/services/table_review_result_contract.py:50`<br>legacy检查药品关联规模 | 100药ID | d | schema拒绝整个处方 | 移除任意数组数目上限；保留ID成员/覆盖校验 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `103463ed45` |
| `backend/app/services/table_review_result_contract.py:53`<br>引用数组规模 | 100事实引用/检查 | d | 数组级maxItems不在局部降级豁免内，整处方失败 | 移除任意引用个数上限；逐引用验证与证据规则不变 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-05 / `1787a8a158` |
| `backend/app/services/table_review_result_contract.py:55`<br>依据数组规模 | 100依据/检查 | d | 数组级maxItems整处方失败 | 移除任意引用个数上限；逐引用验证不变 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `103463ed45` |
| `backend/app/services/table_review_result_contract.py:61`<br>检查数组格式 | 20检查（decode处142重复） | d | 整处方result_envelope_invalid | 移除任意20上限；重复check_key等正确性规则保留 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-05 / `1787a8a158` |
| `backend/app/services/table_review_result_contract.py:74`<br>合理/not_applicable理由格式 | 30字符 | d | schema整项失败；421又做[:30]静默切片 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | E3同reason，账本未保存validator_value，无法分出30/60 | Ryan / 2026-10-05 / `1787a8a158` |
| `backend/app/services/table_review_result_contract.py:75`<br>合理/not_applicable强制无建议 | 0字符 | d | 若模型带建议就整项失败 | 软化：宿主隐藏/归档该展示字段，不否定检查结果 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-05 / `1787a8a158` |
| `backend/app/services/table_review_result_contract.py:133`<br>无患者内容的协议诊断数量 | 64条 | d | 只保留64条诊断，无截断标记 | 软化：保留64展示上限＋total/truncated标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `103463ed45` |
| `backend/app/services/table_review_result_contract.py:38`<br>禁止空证据摘录 | quote最少1字符 | c | 错误quote局部降为需人工；不是放行无证据结论 | 保留；非空、实际交付、原文成员校验均不放宽 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `103463ed45` |
| `backend/app/services/table_prescription_material.py:59`<br>表头结构合同 | 1–2连续表头行；行号≥1、数据首行>最大表头行 | c | invalid_header_or_data_rows拒绝输入表 | 保留已支持结构边界；更多层表头需真实映射支持，不能静默裁层 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `37905b3bd0` |

## PPI/V2执行

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/general_workflow_v2_executors.py:64`<br>检索文本/指南JSON总长 | 12000字符 | d | 普通文本静默[:12000]；PPI在完整条目边界停止，无未交付标记 | 软化：完整证据段分页＋未交付标记，不裁原文含义 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_executors.py:65`<br>单命中摘录 | 600字符 | d | 静默前缀；PPI只绑定实际前缀为可引用 | 软化：展示截断标记＋回执子范围＋可续读 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_executors.py:66`<br>文档抽取交付 | 16000字符 | d | 截断/降级读，非全文件读取 | 软化：分页交付并标未读范围 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_executors.py:67`<br>trace文本预览 | 400字符 | d | 静默截预览，不改变完整输出 | 软化：保留预览大小并增加截断标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_executors.py:68`<br>trace投影 | 10命中 | d | 超出预览静默省略 | 软化：total和truncated标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_executors.py:69`<br>trace列表预览 | 20项 | d | 静默省略预览 | 软化：total和truncated标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_executors.py:70`<br>文档列表资源保护 | 50文件 | b | 超限文档列表不可用 | 保留防失控上限；分页并明确未处理文件 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |

## PPI供药天数

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/table_supply_days.py:87`<br>合法正值和除数 | strength/quantity/dose/daily>0；pack count>0（111重复） | c | 只将supply_days标gap(nonpositive_input)，不会整处方技术失败 | 保留；疗程检查需人工，不从缺口猜天数 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `37905b3bd0` |
| `backend/app/services/table_supply_days.py:71`<br>只解释明确二元浓度 | 2组：总量mass/volume | c | 不匹配标specification_ambiguous_or_unsupported | 保留单位/维度证据规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `37905b3bd0` |
| `backend/app/services/ppi_review_workflow.py:107`<br>指南召回查询中的处方天数规则 | 普通7日/急诊3日 | c | 这里只生成查询，不在算术函数中硬截天数 | 保留证据召回；适用性必须按实际指南判断 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `d019bd651c` |

## L7预算

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/material_blocks/run_budget.py:8`<br>补充轮数 | 2轮 | b | supplement_round_cap；保留前稿/终轮报告 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | E4：6/113运行 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:8`<br>补充总调用数 | 4次 | b | supplement_call_cap；进入只报告阶段 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:8`<br>单轮补充调用数 | 2次 | b | supplement_call_cap；进入只报告阶段 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:9`<br>QA嵌套调用数 | 1次 | b | qa_call_cap；进入只报告阶段 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:9`<br>KB总查询数 | 3次 | b | kb_query_cap；进入只报告阶段 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | E4：8/113运行 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:9`<br>单请求输入保护 | 30000估算token/请求 | b | select_materials先删材料，最小用药导航仍超限则input_cap；有前稿降级，无前稿not_completed | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | E4：input_cap 1/113；first_input_budget 51/113；不能将所有删减单独归于该参数 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:10`<br>累计输入成本 | 120000 token | b | 下一次请求被拒累计cumulative_input_cap；前稿降级 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | E4：24/113运行 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:10`<br>外层真实尝试/循环数 | 5次 | b | outer_attempt_cap；保留可校验前稿或not_completed | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | E4：2/113运行 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:11`<br>含重试/QA总尝试 | 12次 | b | model_attempt_cap，降级或无完成 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:11`<br>QA尝试 | 6次 | b | qa_model_attempt_cap，降级或无完成 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:12`<br>L7总时长 | 300秒 | b | time_cap；在call边界检查/HTTP剩余超时；可校验前稿或未完成 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | E4：未见time_cap；已存elapsed最大269.595秒 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:12`<br>给报告预留60秒 | 240秒 | b | supplement_time_cap；只报告 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:13`<br>材料准备时间 | 45秒 | b | prefetch_time_cap；中止准备，余项gap | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:13`<br>预取返回包数量 | 128次 | b | prefetch_response_cap；中止准备，余项gap | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | E4：未见终止；实际51–115包 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:13`<br>预取内存规模 | 1000000字符 | b | prefetch_storage_cap；中止准备，余项gap | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/run_budget.py:27`<br>输入估算；512固定开销 | 0.5×JSON字符+512 token | b | 高估会提前删材料/拒请求；低估由provider usage校正 | 保留计数防线；替换为测得tokenizer/按消息类型误差，不能把估算当能力 | 代码注释：5次实测0.41–0.44 token/字符；本轮未重跑，仍非能力边界 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/runtime.py:31`<br>预留查得KB/系统包 | 1200 token×剩余主题；另减512 | b | 首轮更早移除材料；没有独立命中计数 | 保留预留机制，按实测KB包token测p95；不以牺牲必需事实为默认代价 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `d627bdbf17` |
| `backend/app/services/deep_agent_tool_runtime_service.py:194`<br>绑定病历报告外层生成 | 8192最低输出预算 | b | 实际max(版本预算,8192)，length可引发格式修复/预算耗尽 | 保留成本防线；测量输出需求后决定分段或新预算 | E2：3/351调用length，completion=8192；requested_max_tokens缺失，不能断言每次均设8192 | Ryan / 2026-10-03 / `c5b27bbd26` |

## L7材料

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/material_blocks/registry.py:57`<br>用药可选扩展/原文 | 24000字符 | d | 非用药按完整项丢弃+block_budget/partial；用药compact最低规模会扩大到size+700；compute executor不按2000裁输出 | 软化：材料分页与覆盖账本；关键事实/原文不因排版预算消失 | E5：block_budget缺口需按版本/包核对；历史L7有体重被挤掉记录，见汇总 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/registry.py:65`<br>基础信息 | 6000字符 | d | 非用药按完整项丢弃+block_budget/partial；用药compact最低规模会扩大到size+700；compute executor不按2000裁输出 | 软化：材料分页与覆盖账本；关键事实/原文不因排版预算消失 | E5：block_budget缺口需按版本/包核对；历史L7有体重被挤掉记录，见汇总 | Ryan / 2026-10-03 / `c5b27bbd26` |
| `backend/app/services/material_blocks/registry.py:68`<br>诊断 | 6000字符 | d | 非用药按完整项丢弃+block_budget/partial；用药compact最低规模会扩大到size+700；compute executor不按2000裁输出 | 软化：材料分页与覆盖账本；关键事实/原文不因排版预算消失 | E5：block_budget缺口需按版本/包核对；历史L7有体重被挤掉记录，见汇总 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/registry.py:71`<br>操作手术 | 6000字符 | d | 非用药按完整项丢弃+block_budget/partial；用药compact最低规模会扩大到size+700；compute executor不按2000裁输出 | 软化：材料分页与覆盖账本；关键事实/原文不因排版预算消失 | E5：block_budget缺口需按版本/包核对；历史L7有体重被挤掉记录，见汇总 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/registry.py:74`<br>检验 | 10000字符 | d | 非用药按完整项丢弃+block_budget/partial；用药compact最低规模会扩大到size+700；compute executor不按2000裁输出 | 软化：材料分页与覆盖账本；关键事实/原文不因排版预算消失 | E5：block_budget缺口需按版本/包核对；历史L7有体重被挤掉记录，见汇总 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/registry.py:80`<br>指定原页 | 16000字符 | d | 非用药按完整项丢弃+block_budget/partial；用药compact最低规模会扩大到size+700；compute executor不按2000裁输出 | 软化：材料分页与覆盖账本；关键事实/原文不因排版预算消失 | E5：block_budget缺口需按版本/包核对；历史L7有体重被挤掉记录，见汇总 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/registry.py:87`<br>KB主题 | 6000字符 | d | 非用药按完整项丢弃+block_budget/partial；用药compact最低规模会扩大到size+700；compute executor不按2000裁输出 | 软化：材料分页与覆盖账本；关键事实/原文不因排版预算消失 | E5：block_budget缺口需按版本/包核对；历史L7有体重被挤掉记录，见汇总 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/registry.py:94`<br>算术积木 | 2000字符（仅目录声明） | d | 非用药按完整项丢弃+block_budget/partial；用药compact最低规模会扩大到size+700；compute executor不按2000裁输出 | 软化：材料分页与覆盖账本；关键事实/原文不因排版预算消失 | E5：block_budget缺口需按版本/包核对；历史L7有体重被挤掉记录，见汇总 | Ryan / 2026-10-03 / `fded687853` |
| `backend/app/services/material_blocks/registry.py:10`<br>focus/profile/unit_id等参数 | 300字符 | d | validate_plan拒绝整声明 | 软化：自然语言保留完整原值并标长文本；定位ID不能截断，使用结构校验 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/registry.py:11`<br>词表范围 | 词≥1字符；≤100字符/词；≤30词 | d | validate_plan拒绝整声明 | 软化100/30格式偏好；空词仍拒绝（c） | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/registry.py:81`<br>原文取页参数 | 最多30页；page≥1；locations≤30且page≥1 | b | 编译拒绝；不截断已交付原文 | 保留分页调度保护；页号合法性c保留；用户大列表分批而非丢页 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/registry.py:84`<br>同一位置续读资源 | 1–2原文包；默认2 | b | 最多2包，original_partial显式gap | 保留；缺少必要证据时请求续读，不能把两包当已读全页 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/registry.py:88`<br>主题声明 | 1–10查询；1–300字符/查询 | d | 编译拒绝；运行查询会[:300] | 软化长查询；数量分批并公开未检索列表 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/registry.py:90`<br>主题搜索/命中上限 | max_queries/top_k各1–3；默认max_queries=2，top_k=3 | b | 切查询/结果；数量pending；不一定给文字截断标记 | 保留总查询成本防线；候选上限软化为可续读，记录未交付数 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/assembly.py:198`<br>整项加入前信封预留 | 700字符 | d | 装不下拒加完整项，生成block_budget | 软化：按实际信封计算＋分页，不丢必需项 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/assembly.py:232`<br>原文窗口 | 前后80字符；label窄窗前80后160；长窗阈值300 | d | 仅截取有绝对offset的子范围；无标签长窗过滤生成original_label_absent | 软化：优先完整事实支撑区间；截断/窗口标记＋可续读，不改证据子范围规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/assembly.py:290`<br>KB摘录大小 | 500字符/KB命中 | d | [:500]无显式截断标记；只接收该可见子范围 | 软化：原文窗口标记和可续读，不凭丢失片段判断 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/assembly.py:413`<br>事实原文链接预留 | 1200字符 | d | 非用药停止接纳后续项 | 软化：实际token计数，未交付必需事实改分包 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `eb4cc5c649` |
| `backend/app/services/material_blocks/assembly.py:443`<br>尾部gap汇总/字段清理/删项/清refs预留 | 300/200/100字符 | d | 300汇总gaps；200删摘要和尾项；100清顶层refs；部分摘要丢弃无独立标记 | 软化：信封按实际大小，保留覆盖/原始元数据 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/assembly.py:462`<br>重复引用摘要 | 30顶层source_refs | d | 静默[:30]；每项record_refs仍保留 | 软化：只裁展示摘要并标记，不裁事实refs | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/assembly.py:412`<br>基础信息原文选择标签 | 12字符标签 | d | 截标签参与原文筛选（不只是trace），可能匹配过宽 | 移除语义标签切片；trace可另做展示截断 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `fc2506283f` |
| `backend/app/services/material_blocks/assembly.py:466`<br>信封格式assert | 最终size≤块预算 | d | 若不满足直接AssertionError，存在整运行失败兜底 | 软化：可用fragment/分页信封，不使整报告因尺寸失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/runtime.py:83`<br>跨材料输入compaction | 按max_prompt_tokens逐项裁剪，无新独立数值 | d | 先倒序清非用药块/附件，再逐药删除fact_id/dimension/record_refs，最后扩展；compact导航还在，事实/结论可能减少 | 移除按声明倒序丢必需事实策略；按任务必需性分包，保留未查台账；不放宽证据规则 | E4：51/113首轮预算gap；当前trace不足以把结论减少单独归因给compaction | Ryan / 2026-10-03 / `d627bdbf17` |
| `backend/app/services/material_blocks/runtime.py:63`<br>L7台账理由偏好 | 30字（仅prompt） | d | 没有30字schema失败；模型可能遵循压缩 | 保留软指导，宿主展示截断要标记；不能压掉患者事实 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `ec40951135` |
| `backend/app/services/material_blocks/assembly.py:210`<br>原文链接位置大小 | 2个来源位置/事实 | d | source_locations_pending gap，余位置不读；每位置最多2包是另一限额 | 软化：全部来源定位分页；必要事实出处不因固定位置数消失 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/runtime.py:463`<br>运行层长度偏好 | 查询300字符；用药顶部refs30（105） | d | 静默截语义查询与顶层摘要 | 软化语义查询/摘要，截断marker；完整查询可分批 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `251f7376a5` |

## L7声明

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/material_blocks/contracts.py:21`<br>防止重复大量材料准备 | 1–8块（当前BLOCKS=8） | b | 拒绝material_plan_invalid:blocks | 保留声明数防线；按实际积木依赖需要复核 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `fded687853` |
| `backend/app/services/material_blocks/contracts.py:24`<br>显式词表声明 | profile非空，≤30词、每词≤100字符 | d | 整plan拒绝 | 软化数目/长度偏好，空词与显式来源规则保留 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/contracts.py:60`<br>用户可缩不可扩材料预算 | 1000≤块预算≤该块目录值 | d | 整plan拒绝block_budget | 软化：最小合法信封按实际序列化大小，不用1000猜；超目录允许分页 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/contracts.py:65`<br>资源上限不由模型扩大 | 各预算0–LIMITS；不允许声明增大 | b | 整plan拒绝over_budget | 保留授权边界；0的关闭语义明确展示 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |
| `backend/app/services/material_blocks/contracts.py:17`<br>一次就诊与闭集引用 | 恰好1个required encounter；引用路径恰好2段 | c | 声明拒绝 | 保留；不放宽跨就诊/引用权限 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `0e53a440f1` |

## L7流程

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/material_blocks/runtime.py:497`<br>报告阶段重复检索主题保护 | 2次（1次修正） | b | topics_after_lookup，未完成/保留前稿 | 保留避免重复空转 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `56c9ed17f5` |
| `backend/app/services/material_blocks/report_json.py:48`<br>严格JSON有限修复工作量 | 200000字符 | b | 过大停止修复；进入格式失败/重试；不制造JSON | 保留CPU保护；解析大包分段而非无限修复 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `dcb1f0696a` |
| `backend/app/services/material_blocks/report_json.py:52`<br>有限标点修复防失控 | 32次解析；最多16字符插入（59） | b | 不能有限修复时失败/预算内重试 | 保留；不可修复不能冒充完整报告 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `dcb1f0696a` |

## L7结果

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/patient_record_result_contract.py:408`<br>1是非空解释；100是展示偏好 | 1–100字符/not_applicable reason | d | 台账not_applicable_reason_required→报告拒绝 | 软化100；非空理由、类别、成员、唯一性与证据规则c均保留 | E6：该具体原因计数见汇总；不归到30字prompt | Ryan / 2026-10-04 / `eb4cc5c649` |
| `backend/app/services/patient_record_result_contract.py:122`<br>可定位的原文证据 | page≥1；引用范围必须落于实际交付区间 | c | 事实引用拒绝；问题不能作为核实结论 | 保留；证据/身份/完整性校验不放宽 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-01 / `f1cbc9e347` |
| `backend/app/services/material_blocks/supplements.py:15`<br>附件交付大小 | 8000字符（全部附件共享）；350信封、每后文件600预留、最低700 | d | supplement_delivery_budget/has_more/next_cursor；低预算仅gap包 | 软化：逐文件分页和显式未读，必需附件不得被静默排挤 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `e468d164d2` |
| `backend/app/services/patient_record_result_contract.py:498`<br>禁止reference与patient_data混同 | 每事实1种附件角色 | c | supplement_role_mixed_fact拒绝事实 | 保留，不放宽证据角色身份 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `e468d164d2` |

## L7附件

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/material_blocks/supplements.py:79`<br>附件表扫描资源保护 | 100000行；1000列 | b | SUPPLEMENT_TABLE_TOO_LARGE，关联/准备失败 | 保留资源保护；大表分批入口，不丢行 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `e468d164d2` |
| `backend/app/services/material_blocks/supplements.py:90`<br>防多患者附件串用 | 患者身份字段最多1个不同值 | c | SUPPLEMENT_MULTI_PATIENT_TABLE拒绝 | 保留身份约束，不因格式方便放宽 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `e468d164d2` |
| `backend/app/services/material_blocks/supplements.py:116`<br>附件资源规模 | 3份supplementary_files | b | SUPPLEMENT_MAX_THREE_FILES，整附件声明拒绝 | 保留有界读取；明确分批，不静默drop附件 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `e468d164d2` |

## L7工具分页

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/patient_record_output_budget.py:9`<br>工具JSON交付与转义保护 | overview 4000字符；其它六类8000；700信封；250片段预留；片宽(limit−250)//2 | d | 分页/fragment/has_more标记；极小单项信封异常仍可抛ITEM_TOO_LARGE | 保留无损分页；软化剩余尺寸异常为续页/信封降级，不使临床整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-02 / `e2509e8cab` |
| `backend/app/services/patient_record_output_budget.py:33`<br>工具分页 | 200项/页 | b | 后续页cursor/has_more明确 | 保留分页，不是总覆盖上限 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-02 / `e2509e8cab` |

## L7计算

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/material_blocks/compute.py:33`<br>算术合法性/数值展示精度 | 体重>0；stop≥start；mg/kg两位小数、小时/天一位 | c | 不合法则不计算，原值不改；舍入只在展示 | 保留正值/时间顺序/单位换算；展示完整精度可另调 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `375e8a914d` |

## L7诊断

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/material_blocks/runtime.py:71`<br>trace/prompt错误摘要 | label≤12，labels≤20；queries≤60；rejection.reason≤120且≤10条；error≤200 | d | 摘要静默切片；rejection只给10条也影响下一轮纠错信息 | 软化：保留展示上限＋total/truncated；机器纠错拿完整结构化错误 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `fc93c124c1` |
| `backend/app/services/material_blocks/assembly.py:118`<br>错误/窗口trace | 200字符错误摘要；window.label≤12 | d | 仅diagnostics截断 | 软化：展示标记，不改变证据 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `21aae9482c` |

## M4

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/patient_record_facts.py:16`<br>事实工作项分包 | 4000字符/40原子 | b | 分多工作项，无丢弃；单continuation bundle可超过4000/40 | 保留无损分包；按失败/输出量测更好粒度 | E7：共1874 work items；未单列分包触发数 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts.py:192`<br>表头识别启发式 | 前5行；表头score≥2；父表头单元格<30字符 | d | 没命中则走text/不合并父表头，不直接全批失败 | 移除任意字长筛选；表头候选软评分，不能放松字段与原文校验 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts.py:480`<br>识别叙述而非basic_info | ≥20症状叙述；≥80且含标点 | c | 错误维度拒绝/转为needs_review等局部处理 | 保留维度正确性规则；数值阈值另做带标注验证，不能直接降低门槛 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts.py:665`<br>无法在原文证实的短标签例外 | 未确认标签≤20字符（数字/结构词也拒绝） | c | 长标签未核实则FIELD_NOT_IN_EXCERPT；短标签也needs_review | 保留不放宽未证实字段；不能当普通format maxLength去除 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts.py:672`<br>禁止跨报告拼事实 | 1个报告身份；每表1个report_group（678） | c | SOURCE_MEMBERSHIP_INVALID局部失败 | 保留来源成员/唯一身份 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts.py:843`<br>从大输出失败恢复 | 截断/格式错且atoms>1时二分递归 | b | 二分到单atom；最终单atom失败有outcome，无静默删事实 | 保留分裂；单atom输出再过大需分字段/来源可验证恢复 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts.py:1155`<br>局部被拒事实重读 | 10原子/恢复窗口；一次恢复；正常40项至多4窗 | b | 保留原成功结果，只恢复被拒单位；不足留下显式outcome | 保留有限恢复；跨窗口真实source-set允许扩窗 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts_storage.py:22`<br>错误重试次数 | 3次/工作项 | b | 达到上限留下failed；generation可发布部分覆盖 | 保留防重试风暴；先追查HTTP400而非加次数 | E7：574项FACT_STEP_FAILED且attempts=3；不能据此说都是数值限额 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts_replay.py:130`<br>离线重放与worker一致 | 3次 | b | 返回最后失败，非新模型调用 | 保留与实际尝试一致 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts_storage.py:25`<br>事实子进程硬时限/租约 | 900秒（processing:29）；lease=960秒（28） | b | 终止/kill子进程；未提交工作pending可续处理 | 保留租约与硬停止，确保已完成结果原子保留 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts_storage.py:203`<br>保护硬超时前持久化 | 60秒清理预留；软截止≤840秒且≤lease剩余−60 | b | 停止派发，迟到线程结果不提交，未完成保持pending | 保留清理余量；不能将一批未完成说成全失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/core/config.py:663`<br>worker并行generation | 默认2、范围1–64 | b | 非法配置启动拒绝；运行内排队/按截止保留pending | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/core/config.py:664`<br>generation并发HTTP | 默认4、范围1–128 | b | 非法配置启动拒绝；运行内排队/按截止保留pending | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/core/config.py:668`<br>事实软截止 | 默认840秒，范围1–840 | b | 非法配置启动拒绝；运行内排队/按截止保留pending | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts_storage.py:97`<br>worker调度扫描窗口 | 10个版本扫描；pending LIMIT100（106） | b | 暂缓后续版本，不是事实丢弃 | 保留分页调度，需观察是否饿死后续任务 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts_storage.py:292`<br>UI/API事实分页 | 50条/列表页 | b | SQL LIMIT/OFFSET并带total | 保留，不是提取条数上限 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts_storage.py:236`<br>超时响应/子进程回收 | 1秒轮询；0.1秒进程观察；join5秒+kill后5秒 | b | 超过deadline停止等待与回收 | 保留执行保护 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/llm/client.py:248`<br>通用事实抽取 | 8000输出token | b | length/usage达到预算认定截断，按work拆分恢复；不可用半JSON | 保留有界生成；测量后通过分包避免整item格式失败 | E7：audit无finish_reason/请求max元数据；已存work无最终MODEL_OUTPUT_TRUNCATED，不证明无内部截断 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/llm/client.py:249`<br>临床事实组 | 8000输出token | b | length/usage达到预算认定截断，按work拆分恢复；不可用半JSON | 保留有界生成；测量后通过分包避免整item格式失败 | E7：audit无finish_reason/请求max元数据；已存work无最终MODEL_OUTPUT_TRUNCATED，不证明无内部截断 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/llm/client.py:250`<br>观察事实组 | 8000输出token | b | length/usage达到预算认定截断，按work拆分恢复；不可用半JSON | 保留有界生成；测量后通过分包避免整item格式失败 | E7：audit无finish_reason/请求max元数据；已存work无最终MODEL_OUTPUT_TRUNCATED，不证明无内部截断 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/llm/client.py:251`<br>行政事实组 | 8000输出token | b | length/usage达到预算认定截断，按work拆分恢复；不可用半JSON | 保留有界生成；测量后通过分包避免整item格式失败 | E7：audit无finish_reason/请求max元数据；已存work无最终MODEL_OUTPUT_TRUNCATED，不证明无内部截断 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/llm/client.py:252`<br>表头字段映射 | 3000输出token | b | length/usage达到预算认定截断，按work拆分恢复；不可用半JSON | 保留有界生成；测量后通过分包避免整item格式失败 | E7：audit无finish_reason/请求max元数据；已存work无最终MODEL_OUTPUT_TRUNCATED，不证明无内部截断 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/llm/client.py:1115`<br>不接收残缺输出 | completion_tokens≥max_tokens且缺finish_reason，或finish_reason=length | c | MODEL_OUTPUT_TRUNCATED→分裂/failed outcome | 保留截断检测；不能把残缺事实发布为成功 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_fact_schema.py:114`<br>严格字段类型/原文来源 | 无maxLength/maxItems事实总量限制 | c | 类型/覆盖/原文失败有局部outcome | 保留严格事实证据契约，不新增格式上限 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts.py:575`<br>禁止多个检验项目合成一条 | ≥2个检验条目模式；项目名regex后续1–23字符 | c | LAB_ITEMS_MERGED，局部工作项失败/恢复 | 保留一条事实一项目规则；regex窗口需标注证据后再改 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/services/patient_record_facts.py:1051`<br>结构化病情编码合法域 | 首页入院病情码仅1/2/3/4/9 | c | 其余值送语义抽取，不强按枚举接收 | 保留字段语义，编码不是格式字长偏好 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `5a23c9915a` |

## 创建助手

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/general_authoring_agent_service.py:110`<br>Skill单轮构建成本 | 41工具调用/41模型轮=5+32文件+4 | b | 超限authoring_turn_budget_exceeded，整轮候选不提升 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | E8：近2417次调用非2417轮；持久事件无记录，限额次数不可知 | Ryan / 2026-09-30 / `508519405c` |
| `backend/app/services/general_authoring_agent_service.py:357`<br>V2合法首轮完整建图 | 64工具调用/64模型轮=20+40+4 | b | 整轮回滚候选，旧候选不变 | 保留从合法工作量推导的上限，测量耗时再调；不是旧8轮 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/core/config.py:923`<br>单轮墙钟 | 默认240秒、最小1秒、未设数字上界 | b | 调用剩余deadline超时，整轮取消，不写候选 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | E8：2次ReadTimeout；缺轮预算明细，无法归因240秒 | Ryan / 2026-09-30 / `508519405c` |
| `backend/app/llm/client.py:247`<br>构建工具参数预算 | 8000输出token/模型轮 | b | 不完整参数工具失败/轮预算重试，最终可整轮失败 | 保留成本防线；按构建单元分段提交参数，不以输出尺寸否定合法候选 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_draft_store.py:12`<br>草稿缓存寿命 | 86400秒 | b | 过期草稿读取失败 | 保留缓存回收；持久已应用稿不受其删除 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_draft_store.py:14`<br>创建session缓存寿命 | 86400秒 | b | session_expired | 保留；需持久会话另列后续 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_draft_store.py:13`<br>应用互斥租约 | 120秒 | c | 旧租约失效/冲突拒绝，防重复apply | 保留并发一致性，不放宽 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_draft_store.py:15`<br>缓存对话窗口 | 40条 | d | 静默仅保留末40条 | 软化：需求累积摘要＋原对话可恢复，显式省略标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_draft_store.py:16`<br>对话轮数成本 | 20轮（conversation≥40） | b | run_turn拒绝后续轮，authoring_turn_budget_exceeded | 保留防失控；以明确新轮预算/续会话处理，不静默丢需求 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_draft_store.py:17`<br>用户单条消息偏好 | 8000字符 | d | API/schema及host直接拒绝本轮 | 软化：分段需求输入，提示/宿主截断标记并保留完整需求 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_draft_store.py:83`<br>Redis调用超时 | 连接1.5秒，socket2秒 | b | draft_store_unavailable而非候选提升 | 保留infra超时，与模型能力无关 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_service.py:53`<br>生成的runtime执行限制默认 | 10步；120秒默认execution_limits | b | 运行采用该预算可能停止，非创建单轮240秒 | 保留防失控；目录展示默认与实际运行值区别 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_service.py:451`<br>环境字段格式 | 2000字符环境默认值 | d | 校验候选失败 | 软化展示偏好，秘密值禁止规则c保留 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_service.py:720`<br>bundle资源保护 | 262144字节/文件；≤32文件；≤1048576字节总包 | b | 拒绝不完整/超大bundle，保存不提升 | 保留有界读写；明确超限文件并分包，不截可执行文件 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |

## 创建助手投影

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/general_authoring_session_service.py:358`<br>diff展示 | 200条 | d | 静默diff切片，另有entry_count | 软化：显示total/truncated，完整diff可查看 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_session_service.py:514`<br>校验阻断列表 | 20条 | d | 只返回20条，模型纠错看不到尾部 | 软化：完整结构保留，分页展示并标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_session_service.py:1444`<br>模型上下文 | 最近16条对话 | d | 静默遗漏更早需求 | 移除固定轮数丢弃策略；实际token预算下保留需求摘要和遗漏标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `589ae16f25` |
| `backend/app/services/general_authoring_session_service.py:2172`<br>保存会话内容 | 2000字符/user消息及assistant | d | 接受8000但保存前2000无标记，后续无法恢复 | 移除需求保存裁剪；回复展示可截断且显式标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `589ae16f25` |
| `backend/app/services/general_authoring_session_service.py:2173`<br>保存工具步骤预览 | 32条trace | d | 静默截trace | 软化：数量和截断标记，执行账本不截断 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `589ae16f25` |
| `backend/app/services/general_authoring_session_service.py:1976`<br>初始流程名称 | 60字符 | d | 静默切片 | 软化名称展示截断，保存完整用户目标 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_authoring_session_service.py:1063`<br>现有bundle转候选 | 262144字节/文件；32个文件 | d | 超大文件continue，32文件break，静默丢文件 | 保留资源硬保护但显式缺失清单；不能返回貌似完整候选 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_session_service.py:853`<br>Skill generation投影 | 200–4096输出token（projection） | d | 超范围直接省略参数，可能回退默认 | 移除静默省略，能力目录统一；成本预算保留但由测量决定 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_session_service.py:812`<br>创建字段投影 | key≤64，label80，option.label120/value200，desc300，options50，fields32 | d | key非法丢字段；其余切片；fields≤32静默停止 | 软化展示字长；字段数按完整需求分组，ID语法规则c保留 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_session_service.py:1530`<br>校验/错误投影 | 20条error列表；单错误400/500字符；形状label摘要12个 | d | 静默截诊断 | 软化：总数与截断标记，不删机器纠错所需信息 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-03 / `8ed60ac56f` |
| `backend/app/services/general_authoring_agent_service.py:71`<br>ask/refuse回复 | 2000字符（min1） | d | schema/解析过长拒绝，若普通content则[:2000] | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `589ae16f25` |
| `backend/app/services/general_authoring_agent_service.py:538`<br>待补说明 | 8条open_questions；每条≤2000字符（min1） | d | 过长候选finalize错误 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `e442006c24` |
| `backend/app/services/general_authoring_agent_service.py:672`<br>错误工具参数回显给模型 | 32000字符 | d | 静默裁参数前缀 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-30 / `508519405c` |
| `backend/app/services/general_authoring_agent_service.py:704`<br>工具结果交给模型 | 4000字符 | d | 静默切片可能把JSON剪坏，尾部验证原因丢掉 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/services/general_authoring_agent_service.py:652`<br>工具参数错误说明 | 400字符 | d | 静默截错误 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-30 / `508519405c` |
| `backend/app/services/general_authoring_agent_service.py:945`<br>node label | 120字符 | d | 静默切片 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_authoring_session_service.py:1408`<br>不支持需求的提示 | 2个替代方案 | d | 静默少显示方案，不改变能力 | 软化：标记另有方案，按需展开 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `589ae16f25` |
| `backend/app/services/general_authoring_session_service.py:1652`<br>纠错/用户错误摘要 | 8个finding/code；blocking前5个拼message、round_blocking前8个 | d | 静默省略尾部finding，可能使修正再次失败 | 软化：完整机器错误保留，分页展示并标total | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-30 / `508519405c` |
| `backend/app/services/general_authoring_service.py:1082`<br>导入名/错误摘要展示 | 导入display_name120、description1000；错误code8个/message5个 | d | 静默截名称/说明/错误 | 软化：原值保留和显式展示marker | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-12 / `a73da86cd5` |

## 创建助手schema

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/schemas/general_authoring.py:19`<br>label非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:19`<br>label字段/数组约束 | max_length=120 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:20`<br>value非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:20`<br>value字段/数组约束 | max_length=200 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:26`<br>key字段/数组约束 | min_length=1；max_length=64 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:27`<br>label非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:27`<br>label字段/数组约束 | max_length=80 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:30`<br>description字段/数组约束 | max_length=300 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:31`<br>options字段/数组约束 | max_length=50 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:50`<br>description非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:50`<br>description字段/数组约束 | max_length=500 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:51`<br>required_keys字段/数组约束 | max_length=32 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:70`<br>fields非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:70`<br>fields字段/数组约束 | max_length=32 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:88`<br>fields字段/数组约束 | max_length=32 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-01 / `d188464167` |
| `backend/app/schemas/general_authoring.py:124`<br>file_id字段/数组约束 | min_length=1；max_length=160 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:126`<br>display_name字段/数组约束 | max_length=255 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:131`<br>index_status字段/数组约束 | max_length=80 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:138`<br>path非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:138`<br>path字段/数组约束 | max_length=240 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 移除任意路径长度偏好；保留安全路径规则，不裁路径 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:139`<br>content字段/数组约束 | max_length=262_144 | b | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留资源保护；超限分包且明示缺项，不返回残缺候选 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:153`<br>connection_id字段/数组约束 | min_length=1；max_length=160 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/schemas/general_authoring.py:154`<br>operation_id字段/数组约束 | min_length=1；max_length=160 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/schemas/general_authoring.py:163`<br>prompt_template字段/数组约束 | max_length=8000 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:166`<br>system_prompt字段/数组约束 | max_length=8000 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:168`<br>bundle_files字段/数组约束 | max_length=32 | b | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留资源保护；超限分包且明示缺项，不返回残缺候选 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:171`<br>tool_runtime_tools字段/数组约束 | max_length=32 | b | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留资源保护；超限分包且明示缺项，不返回残缺候选 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-01 / `d188464167` |
| `backend/app/schemas/general_authoring.py:276`<br>purpose非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:276`<br>purpose字段/数组约束 | max_length=300 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:278`<br>default字段/数组约束 | max_length=2000 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:303`<br>AuthoringDisplayName非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/schemas/general_authoring.py:303`<br>AuthoringDisplayName字段/数组约束 | max_length=120 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/schemas/general_authoring.py:304`<br>AuthoringDescription非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/schemas/general_authoring.py:304`<br>AuthoringDescription字段/数组约束 | max_length=1000 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/schemas/general_authoring.py:306`<br>environment_requirements字段/数组约束 | max_length=32 | b | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留资源保护；超限分包且明示缺项，不返回残缺候选 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/schemas/general_authoring.py:308`<br>resources字段/数组约束 | max_length=8 | b | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留资源保护；超限分包且明示缺项，不返回残缺候选 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/schemas/general_authoring.py:310`<br>open_questions每条非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `e442006c24` |
| `backend/app/schemas/general_authoring.py:310`<br>open_questions每条字段/数组约束 | max_length=2000 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `e442006c24` |
| `backend/app/schemas/general_authoring.py:311`<br>open_questions字段/数组约束 | max_length=8 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `e442006c24` |
| `backend/app/schemas/general_authoring.py:328`<br>assistant_text字段/数组约束 | max_length=2000 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `589ae16f25` |
| `backend/app/schemas/general_authoring.py:330`<br>display_name非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `589ae16f25` |
| `backend/app/schemas/general_authoring.py:330`<br>display_name字段/数组约束 | max_length=120 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `589ae16f25` |
| `backend/app/schemas/general_authoring.py:331`<br>description非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `589ae16f25` |
| `backend/app/schemas/general_authoring.py:331`<br>description字段/数组约束 | max_length=1000 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `589ae16f25` |
| `backend/app/schemas/general_authoring.py:352`<br>request_id字段/数组约束 | min_length=8；max_length=96 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:354`<br>description非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:354`<br>description字段/数组约束 | max_length=8000 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:355`<br>resources字段/数组约束 | max_length=8 | b | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留资源保护；超限分包且明示缺项，不返回残缺候选 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:361`<br>revision字段/数组约束 | ge=1 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:362`<br>display_name非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:362`<br>display_name字段/数组约束 | max_length=120 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:363`<br>description非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:363`<br>description字段/数组约束 | max_length=1000 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:364`<br>resources字段/数组约束 | max_length=8 | b | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留资源保护；超限分包且明示缺项，不返回残缺候选 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:371`<br>revision字段/数组约束 | ge=1 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:393`<br>request_id字段/数组约束 | min_length=1；max_length=128 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-15 / `a964c182a0` |
| `backend/app/schemas/general_authoring.py:394`<br>session_id字段/数组约束 | min_length=1；max_length=128 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-15 / `a964c182a0` |
| `backend/app/schemas/general_authoring.py:400`<br>run_id字段/数组约束 | min_length=1；max_length=128 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-15 / `a964c182a0` |
| `backend/app/schemas/general_authoring.py:401`<br>prepare_request_id字段/数组约束 | min_length=1；max_length=128 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-15 / `a964c182a0` |
| `backend/app/schemas/general_authoring.py:402`<br>message非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-15 / `a964c182a0` |
| `backend/app/schemas/general_authoring.py:402`<br>message字段/数组约束 | max_length=8000 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-15 / `a964c182a0` |
| `backend/app/schemas/general_authoring.py:403`<br>message_timestamp_ms字段/数组约束 | ge=0；le=9_007_199_254_740_991 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-15 / `a964c182a0` |
| `backend/app/schemas/general_authoring.py:414`<br>skill_id字段/数组约束 | min_length=1；max_length=160 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:415`<br>version_id字段/数组约束 | min_length=1；max_length=160 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:428`<br>collection_id字段/数组约束 | min_length=1；max_length=160 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/schemas/general_authoring.py:434`<br>request_id字段/数组约束 | min_length=8；max_length=96 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:437`<br>description字段/数组约束 | max_length=8000 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:438`<br>resources字段/数组约束 | max_length=8 | b | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留资源保护；超限分包且明示缺项，不返回残缺候选 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:439`<br>collections字段/数组约束 | max_length=8 | b | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留资源保护；超限分包且明示缺项，不返回残缺候选 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/schemas/general_authoring.py:461`<br>turn_id字段/数组约束 | min_length=8；max_length=96 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:462`<br>expected_revision字段/数组约束 | ge=0 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:463`<br>message非空/最小结构 | min_length=1 | c | 违反必填结构则拒绝该参数，不准提升残缺候选 | 保留必要非空和结构约束 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:463`<br>message字段/数组约束 | max_length=8000 | d | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:506`<br>expected_revision字段/数组约束 | ge=0 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:513`<br>expected_revision字段/数组约束 | ge=0 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:519`<br>expected_revision字段/数组约束 | ge=0 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:520`<br>apply_request_id字段/数组约束 | min_length=8；max_length=96 | c | Pydantic违反则422/候选工具失败；上层可整轮取消；不是模型能力 | 保留身份/版本CAS/时间表示合法性；不截标识符，不变更已有身份一致性规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:110`<br>Skill配置预算校验 | 200–4096 max_tokens | b | candidate invalid；与V2的8192不同 | 保留成本防线；移除200输出下限，能力上限待探测后目录统一 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:239`<br>bundle资源 | 1048576字节总bundle | b | 候选校验失败 | 保留资源保护；不静默裁可执行文件 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:250`<br>秘密内容禁入默认值 | Bearer最短12；JWT三段8/8/4；sk16、ghp/github_pat20、Slack10；AKIA/ASIA后16；AIza后30；xapp后10 | c | looks_like_secret_value拒绝候选 | 保留防秘密写入；这些是检测规则，不是输出偏好 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:275`<br>环境名称表示合同 | 环境名1–64字符，英文大写标识符 | c | 候选非法字段拒绝 | 保留可执行标识符语法，不截断或改名 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `backend/app/schemas/general_authoring.py:173`<br>外部操作列表资源边界 | external_operations≤50 | b | Pydantic candidate invalid | 保留授权/资源防线；按能力目录分批，不能丢授权操作 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/schemas/general_authoring.py:106`<br>Skill模型参数域 | temperature0–2 | a | 候选无效参数拒绝 | 保留接口参数有效域；不当成实测模型token能力 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |

## V2注册表

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/general_workflow_v2_registry.py:106`<br>顶层节点 | 20 | b | 编译拒绝，不允许启动 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:107`<br>顶层边 | 40 | b | 编译拒绝 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:108`<br>iteration body节点 | 10 | b | 编译拒绝 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:109`<br>运行项数 | 50；PPI精确profile60 | b | 超限拒绝iteration；不会仅处理前50 | 保留调度保护；提供显式分页批次 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:110`<br>iteration并行 | 4（最小1） | b | 编译拒绝非法配置；合法值排队 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:111`<br>推算与运行节点总次数 | 500 | b | 编译或运行整体停止 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:112`<br>ValueRef路径深度 | 8 | b | 编译拒绝复杂引用 | 保留防遍历失控；如有合法实际需求先测解析成本 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:113`<br>普通V2墙钟 | 600秒（PPI替换为count×300+600） | b | workflow_run_budget_exceeded停止 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:268`<br>输入字段 | start fields1–20 | d | 通常在编译拒绝定义；limits字典本身不执行，实际owner见service；不会自动软降级 | 软化字段数偏好，采用分组输入；必填结构c保留 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:317`<br>document_extract | 最多50文件 | b | 通常在编译拒绝定义；limits字典本身不执行，实际owner见service；不会自动软降级 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:366`<br>grounded_structure_extract | 1文件、80000字符、20模型调用 | b | 1文件为输入结构；80000/20是目录默认，真正执行走grounded配置/engine；超eligible/call budget节点失败 | 保留有界抽取；分包续读，未覆盖必须明示 | 未设该限额独立触发计数；不可当作0 | SepheTT / 2026-08-13 / `5a6492219c` |
| `backend/app/services/general_workflow_v2_registry.py:417`<br>LLM节点配置 | prompt1–8000字符；inputs1–30 | d | 通常在编译拒绝定义；limits字典本身不执行，实际owner见service；不会自动软降级 | 软化文本/输入数格式，按实测token admission；不可整项格式失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:431`<br>采样参数有效范围 | temperature0–2 | a | 通常在编译拒绝定义；limits字典本身不执行，实际owner见service；不会自动软降级 | 保留provider参数合法性；不是实测token能力 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:432`<br>LLM节点生成成本 | max_tokens200–8192 | b | 通常在编译拒绝定义；limits字典本身不执行，实际owner见service；不会自动软降级 | 保留输出成本保护，移除200任意下限；测输出后再定上界 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-04 / `8203c43983` |
| `backend/app/services/general_workflow_v2_registry.py:452`<br>LLM结构/输入复杂度 | 8000 prompt；30inputs；schema深4、fields50 | d | 通常在编译拒绝定义；limits字典本身不执行，实际owner见service；不会自动软降级 | 移除浅schema绕行checks_json；按实际CPU/输入token计量，复杂结构不得格式整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:417`<br>template_transform | template1–16000字符；inputs1–30 | d | 通常在编译拒绝定义；limits字典本身不执行，实际owner见service；不会自动软降级 | 软化：提示指导＋宿主展示截断并标记；保留完整原值；不使整项失败 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:510`<br>list_operator slice | offset0–499；limit1–50 | d | 通常在编译拒绝定义；limits字典本身不执行，实际owner见service；不会自动软降级 | 移除499任意偏好；显式分页，未处理项标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:546`<br>子Skill参数映射数 | skill input_mapping0–30 | d | 通常在编译拒绝定义；limits字典本身不执行，实际owner见service；不会自动软降级 | 移除任意参数数上限；保留schema类型/字段成员规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:585`<br>条件分支 | condition cases1–10 | d | 通常在编译拒绝定义；limits字典本身不执行，实际owner见service；不会自动软降级 | 移除任意分支数偏好；分支互斥/端口结构规则c保留 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:634`<br>合并输入数量 | merge inputs2–10 | d | 通常在编译拒绝定义；limits字典本身不执行，实际owner见service；不会自动软降级 | 软化10上限；至少2是merge结构语义c保留 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:546`<br>外部参数映射 | external/skill input_mapping0–30（718/546） | d | 通常在编译拒绝定义；limits字典本身不执行，实际owner见service；不会自动软降级 | 移除任意30上限；保持已授权operation/schema规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_registry.py:290`<br>输出字段数 | start/output fields≤20（290/777；output751） | d | 通常在编译拒绝定义；limits字典本身不执行，实际owner见service；不会自动软降级 | 移除任意字段数偏好，按可呈现分组；唯一key和类型c保留 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |

## V2运行

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/general_workflow_v2_runtime.py:60`<br>全局调度并发 | 4并行节点 | b | 排队不失败 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_runtime.py:68`<br>取消DB探针节流 | 1秒 | b | 取消识别最多一个间隔的延迟 | 保留防过度DB调用 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_runtime.py:73`<br>节点执行时限 | start/template/list/condition/merge/output30秒；document/retrieval120；grounded/llm180；skill300；external60；iteration总预算 | b | 节点超时；PPI隔离本项，普通V2节点失败停相关路径 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_runtime.py:104`<br>可恢复节点输出快照 | 32768字节 | d | 输出不变；标不可复用，不用残缺值恢复 | 保留明确不可复用标记；大输出外置以恢复，不裁正式产物 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_runtime.py:1160`<br>trace/ui概要 | 20个item_status预览；node label120（135） | d | 仅显示前缀，无item_status截断标记 | 软化：保留完整账本，展示total与marker | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_executors.py:1520`<br>子运行取消观察 | 1秒child取消探针；join≤2秒 | b | 节流和回收等待，不是业务输出失败 | 保留防DB轮询和回收边界 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |

## V2编译

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/general_workflow_v2_service.py:576`<br>节点重试保护 | 1–3；stop必须1 | b | 编译拒绝；运行按上限停止 | 保留；现有防失控边界，数值有效性待按实际分布复核，不盲目加大 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_service.py:529`<br>展示与机器名 | label≤120；edge_id1–128（88）；template变量名1–64（executors72） | d | label格式整定义拒绝；ID/变量不符合regex拒绝 | 软化label展示；ID语法c保持不截断 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_service.py:1615`<br>抽取schema绑定标识 | schema_ref1–200字符 | c | 编译拒绝无效绑定 | 保留真实绑定成员校验；不截ID | 未设该限额独立触发计数；不可当作0 | SepheTT / 2026-08-13 / `5a6492219c` |
| `backend/app/services/general_workflow_v2_service.py:1308`<br>结构化schema实际validator（与registry重复） | 4层；50fields（1309） | d | 编译失败；PPI用嵌套JSON字符串绕过深度 | 移除任意浅层数偏好；以有界解析CPU/总尺寸替代，证据结构规则不放宽 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_service.py:1677`<br>registry在实际编译的独立重复限制 | prompt1–8000（1677）、template1–16000（1730）、tokens200–8192（1710） | d | 编译失败；只改目录数字不会修复 | 同步上述软化/成本建议；不得只改registry漏掉validator | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_service.py:1553`<br>registry在validator重复执行字段限额 | start fields1–20；output fields1–20（2270） | d | workflow_node_invalid拒编译 | 移除任意字段数偏好；必填/唯一key/type规则c保留 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_service.py:1956`<br>实际分支/合并数校验 | condition cases1–10（1956）；merge inputs2–10（2032） | d | 编译拒绝 | 软化上界；condition至少1、merge至少2的结构规则c保留 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |
| `backend/app/services/general_workflow_v2_service.py:2550`<br>作者目录/诊断投影 | 默认20个可绑定child；not_ready前5；错误details800字符（2991） | d | 目录候选/说明静默省略尾部 | 软化：目录分页与total/marker，完整校验错误另保留 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |

## 创建/V2前端

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2Inspector.tsx:532`<br>编辑器重复硬数 | HTML output max4096；min200；默认2048；temperature0–2；slice offset499/limit50；concurrency4 | d | onChange仍原样存数字，HTML控件有效性与后端8192不一致 | 移除前端私有能力数字，从实时目录投影成本预算；显示值不能伪造能力 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-08 / `11ce5d4099` |

## 创建助手前端

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `frontend/src/components/skill-studio/authoring/AuthoringSessionPanel.tsx:236`<br>输入长度与diff展示 | message8000；diff展示12条（291） | d | 浏览器阻止继续输入；diff仅显示前12项 | 软化：需求分段；diff标记总数/可展开 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |
| `frontend/src/components/skill-studio/authoring/clinical-method-authoring-contract.ts:24`<br>临床作者合同串接 | 12000字符 | d | 静默切片可能丢后续指令 | 软化：完整合同按token组装并明示覆盖，不裁证据规则 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-06 / `415e989058` |

## PPI/L7检索

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/tool_runtime/search_skill_kb_tool.py:440`<br>共享payload检索规模 | top_k默认5，夹到1–20；visible≤12；candidate_budget≤36 | b | 候选/visible显式bounded，但total只算实际返回，未表示未交付总量 | 保留召回成本防线；可见数量软化为续读＋未交付标记 | PPI默认top_k5，4组查询；L7每主题top_k3。不是所有查询最终都取12条 | Ryan / 2026-06-17 / `0f013ae965` |
| `backend/app/services/tool_runtime/search_skill_kb_tool.py:613`<br>实际交付检索内容 | 500字符/命中（generic）；Default Agent分支800字符 | d | 静默[:500]；PPI下游600实际通常仅有这500 | 软化：完整段可分页，截断marker与已交付子范围对应；未读部分不可引用 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-06-17 / `0f013ae965` |

## L7检索

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/tool_runtime/search_skill_kb_tool.py:38`<br>防检索空转 | 3次/runtime工具；dual_layer分支1次 | b | search_limit_reached payload；L7 operational gap；PPI调用payload_executor绕过dispatch计数 | 保留成本防线；不能误称PPI四查询违反三次限额 | 最近窗口未见对应终止码；不能证明从未触发 | Ryan / 2026-07-16 / `6f52b49e3d` |

## 检索非当前分支

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/tool_runtime/search_skill_kb_tool.py:39`<br>Default Agent dual_layer分支（PPI/L7未走） | 90召回；18pool；10rerank；5visible；parent_context≤800字符 | b | 分支内切候选/parent_context；当前审方N/A | 保留边界；该分支不在本次调参范围 | N/A：不能用它解释PPI/L7失败 | Ryan / 2026-08-27 / `5a450314c2` |

## 检索诊断

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/tool_runtime/search_skill_kb_tool.py:281`<br>检索审计查询摘要 | 200字符/query audit | d | 静默截审计query，执行query不被该200裁剪 | 软化：审计保留原查询hash/总长与摘要truncated | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-07-04 / `05747bdb13` |

## PPI/L7检索gateway

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/document_retrieval_gateway.py:58`<br>gateway召回资源 | 36候选；provider≤90（59） | b | 夹到候选边界，尾部不交付 | 保留成本保护；未读候选明确且可按缺口续查 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-16 / `c9dc1f0363` |
| `backend/app/services/document_retrieval_gateway.py:60`<br>父上下文交付 | 3200 token；PPI/L7 payload传0 | b | parent_context预算截断；本路径设0不交父上下文 | 保留当前0输入路径，不把父上下文当可引用原文 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-16 / `c9dc1f0363` |
| `backend/app/services/document_retrieval_gateway.py:61`<br>检索deadline | 默认3.5秒，最大8秒（62） | b | failed/degraded receipt；PPI无候选检索失败可单项失败，L7生成缺口 | 保留deadline，按stage实测p95再审；未证明需要增大 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-19 / `1c0d63c9a4` |
| `backend/app/services/document_retrieval_gateway.py:188`<br>水合/分词剩余时间预留 | 2秒 | b | 缩短SQL预算，不增加总时长 | 保留机制；注释来自1.704秒实测，不是模型能力 | 未设该限额独立触发计数；不可当作0 | SepheTT / 2026-09-29 / `f84a3a07bf` |
| `backend/app/services/document_retrieval_gateway.py:951`<br>请求scope标识合法性 | doc_id≤256字符；禁控制字符码<32 | c | 请求scope非法拒绝 | 保留标识/ACL校验；不能截ID | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-16 / `c9dc1f0363` |
| `backend/app/services/document_retrieval_gateway.py:1295`<br>literal读关键词合法域 | keyword≤256UTF8字节；无NUL | b | literal关键词拒绝；PPIsearch未直接调用literal read | 保留扫描保护；自然语言长query不得套literal接口 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-15 / `58bc2a4366` |
| `backend/app/services/document_retrieval_gateway.py:1345`<br>检索辅助读取窗口 | literal limit1–64（1320/1345/3219）；browse1–9（1409）；graph evidence refs≤128（1606）；bundle browse预览≤64（3242） | b | 分页候选/图引用前缀；非本次PPI主召回固定数 | 保留有界扫描；图引用裁剪属于d要标记且不能破坏证据身份 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-09 / `2fc5cc3d0f` |
| `backend/app/services/document_retrieval_gateway.py:1992`<br>gateway父上下文 | 最多4父段展开 | b | 其余父上下文不展开；本路径context预算0 | 保留；父上下文非citable证据 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-16 / `c9dc1f0363` |
| `backend/app/services/document_retrieval_gateway.py:2365`<br>候选排序偏好 | 优先词权重max(17−index,1) | d | 不是硬失败；低序词降权 | 保留软排序，需命中率测量，不当能力阈值 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-27 / `5a450314c2` |

## 检索排序辅助

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/retrieval/query_priority_terms.py:16`<br>优先词列表 | 16词 | d | 切片/停止追加，排序或召回静默遗漏尾部，无整项失败 | 软化：保留原查询/全部约束，受资源预算的排序窗口明确标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-19 / `1c0d63c9a4` |
| `backend/app/retrieval/query_priority_terms.py:17`<br>词长度规范化 | 64字符/词 | d | 切片/停止追加，排序或召回静默遗漏尾部，无整项失败 | 软化：保留原查询/全部约束，受资源预算的排序窗口明确标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-19 / `1c0d63c9a4` |
| `backend/app/retrieval/query_priority_terms.py:18`<br>候选关键词扫描前缀 | 2000字符/候选 | d | 切片/停止追加，排序或召回静默遗漏尾部，无整项失败 | 软化：保留原查询/全部约束，受资源预算的排序窗口明确标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-19 / `1c0d63c9a4` |
| `backend/app/retrieval/query_priority_terms.py:19`<br>药品实体组 | 8组 | d | 切片/停止追加，排序或召回静默遗漏尾部，无整项失败 | 软化：保留原查询/全部约束，受资源预算的排序窗口明确标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-19 / `1c0d63c9a4` |
| `backend/app/retrieval/query_priority_terms.py:20`<br>残余关系词 | 8词面 | d | 切片/停止追加，排序或召回静默遗漏尾部，无整项失败 | 软化：保留原查询/全部约束，受资源预算的排序窗口明确标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-02 / `bac90a9597` |
| `backend/app/retrieval/query_priority_terms.py:194`<br>dual_layer查询补充（非PPI/L7当前分支） | 12约束 | d | 切片/停止追加，排序或召回静默遗漏尾部，无整项失败 | 软化：保留原查询/全部约束，受资源预算的排序窗口明确标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-20 / `56d10d5496` |
| `backend/app/retrieval/query_priority_terms.py:582`<br>lexical查询词 | 24词 | d | 切片/停止追加，排序或召回静默遗漏尾部，无整项失败 | 软化：保留原查询/全部约束，受资源预算的排序窗口明确标记 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-27 / `5a450314c2` |

## PPI检查阈值

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/ppi_review_content.py:78`<br>重复用药检查适用性 | PPI数>1（或同方H2RA/P-CAB） | c | 至少两同类/相关药才需重复检查；无partner宿主补not_applicable | 保留适用性规则，不把药理阈值当size偏好 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-10-05 / `1787a8a158` |

## 创建助手实验分支

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/api/v1/general_authoring.py:245`<br>实验authoring grant有效期 | 15分钟 | c | grant过期不允许调用授权能力 | 保留授权生命周期；不改标准创建助手单轮预算 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-08-15 / `a964c182a0` |

## L7嵌套QA

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/llm/client.py:236`<br>QAexpand | 2000输出token | b | 截断按QA任务失败/降级；嵌套attempt同时受6/12次预算 | 保留有界调用；长格式分包/局部恢复，证据仍需完整 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/llm/client.py:237`<br>QAselect | 4000输出token | b | 截断按QA任务失败/降级；嵌套attempt同时受6/12次预算 | 保留有界调用；长格式分包/局部恢复，证据仍需完整 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/llm/client.py:238`<br>QAextract | 4000输出token | b | 截断按QA任务失败/降级；嵌套attempt同时受6/12次预算 | 保留有界调用；长格式分包/局部恢复，证据仍需完整 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/llm/client.py:239`<br>QAcompose | 6000输出token | b | 截断按QA任务失败/降级；嵌套attempt同时受6/12次预算 | 保留有界调用；长格式分包/局部恢复，证据仍需完整 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/llm/client.py:240`<br>QAfollowup | 2000输出token | b | 截断按QA任务失败/降级；嵌套attempt同时受6/12次预算 | 保留有界调用；长格式分包/局部恢复，证据仍需完整 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |
| `backend/app/llm/client.py:241`<br>QAverify | 4000输出token | b | 截断按QA任务失败/降级；嵌套attempt同时受6/12次预算 | 保留有界调用；长格式分包/局部恢复，证据仍需完整 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-09-29 / `b33a9516b3` |

## L7/M4/创建模型传输

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/core/config.py:694`<br>共享模型传输保护 | 默认90秒HTTP；retry默认2（共3attempt）；backoff默认1.2秒（695/696） | b | 超时/临时错误重试；L7总attempt计入预算；PPI实际覆盖timeout180、attempt1 | 保留传输保护，具体生效值为运行配置，不能用默认代替最近运行真实值 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-02-20 / `9d920fa68f` |

## L7模型传输

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/services/general_task_service.py:4338`<br>外层重试等待 | connect10秒（与剩余预算取小）；backoff最少0.2、最多4秒 | b | 超时重试；时间可能消耗但不会新增结论 | 保留有限连接/退避；输出格式问题不应触发无意义重复 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-03-13 / `c335e6a2f1` |

## V2 grounded实际owner

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/core/config.py:864`<br>registry抽取caps的真正配置（864–882） | buffer4000字符；interactive20call/80000chars/180秒；batch125call/500000chars/900秒 | b | engine eligible字符超限立即拒绝；调用预算耗尽停止；V2执行interactive | 保留资源防线；分来源单元续做与覆盖账本；registry元数据不是唯一配置 | 未设该限额独立触发计数；不可当作0 | SepheTT / 2026-08-13 / `5a6492219c` |
| `backend/app/services/grounded_extraction/langextract_adapter.py:78`<br>抽取实际transport | 3000输出token；max_attempts1 | b | 单次调用错误/格式失败，grounded节点可失败 | 保留成本保护，长输出无损分来源单元恢复 | 未设该限额独立触发计数；不可当作0 | SepheTT / 2026-08-13 / `5a6492219c` |

## L7/M4/创建输出预算

| 文件:行 / 限额目的 | 数值 | 类别 | 超限行为 | 建议 | 最近触发证据 | 当前值来源（作者 / UTC日期 / commit） |
|---|---|---|---|---|---|---|
| `backend/app/llm/client.py:255`<br>共享显式预算floor | 最低200 token（已列任务显式预算均≥200，当前不额外限制） | d | 只扩大低预算；不会单独导致本item失败 | 移除任意floor偏好，由任务需求/实测定；不改已列成本保护 | 未设该限额独立触发计数；不可当作0 | Ryan / 2026-06-04 / `5bf0d6f15d` |

## 建议顺序（Now / Later / Not needed）

**Now（后续修复提案，不在本轮实施）：**

1. 先去掉PPI reason/recommendation及任意数组长度造成的整项协议失败。沿用完整对象、逐检查事实/依据验证；只对展示副本生成有标记的摘要。旧已有完整字段保留，不截证据quote和药品ID。接受临床理由更长不等于接受无证据或少覆盖。
2. 对60000 judgement、material block字符上限、跨块compaction采用可追踪分包：任务必需事实（体重、年龄、原文及相关药品）先定义必要集；在有界模型调用/费用内交付，余项明确not_checked并能续读。不要把“保存导航ID”当“交付了事实”。病例正确性不能靠放宽引用校验修复。
3. 保留5/12次、300/240秒、累计120000、预取资源保护。先按触发原因区分“下一次累计输入准入”与格式修复空转；24次累计cap比0次time_cap更需要输入重用/避免重发的针对性修复。是否允许更多调用仍是独立费用/失控决策。
4. 创建助手完整保存需求，长字段/diff/tool结果展示有marker，提供全部机器校验原因。不能用2000/16/4000静默切片替代上下文预算。合法新需求不能因reply size使原有效候选消失。

**Later：** Claude执行下面有限合成探测；再针对失败路径做有限真实材料测量，统计每类输入的实际token、估算误差、必须交付事实比例、完整JSON输出token、每项/整run耗时。需要真实业务样本/模型调用时单独授权与冻结验收，不在本轮启动大评测。

**Not needed：** 全平台把8192改32768、无限重试、统一扩大run_seconds、替换模型或provider、放宽证据/身份/完整性规则、新增后台服务/缓存平台。本轮没有足够数据支持“raise to X”中的任意新X，故逐项采用保留/软化/移除，没有凭猜测给上调数字。

接受后续修复的最小指标：PPI已解析完整对象因d格式字段超限导致的整项失败数=0；c规则反例仍拒绝/降级；材料的必需事实与原文交付/未交付均可对账；上限停止仍保留可验证的已完成项和未查账本；成本和时间不跨越批准预算。不是仅看run.status=success或模型调用HTTP200。

## 探测脚本：只测合成内容，不改路由

[scripts/dev/probe_model_limits.py](../../../scripts/dev/probe_model_limits.py) 已创建；**本轮未运行真实模型**。默认不带 `--execute` 只输出数值计划，不导入app、不连接数据库或网络。实际模式只用现有 `ppi_table_review_v1` exact task route；通过 `resolve_provider_for_exact_task_route` 读registry，并验证真实model_name恰是 `qwen3.8-27b`、非mock、registry=true。不走默认模型回退、不启动API、不init_db、不bootstrap、不ensure路由。读取路由的连接明确read-only；模型调用走现有Gateway、request_options、每attempt审计及receipt，**Claude执行时会写入正常llm_call_audit**，不修改模型配置或业务表。本轮的只读DB审计与将来的模型审计写入是不同阶段。

脚本锁定一轮测量的model/config/thinking目标，生成全新合成查找值。stdout只有无表头数值CSV；错误不打印exception、响应body、密钥、URL、模型内容或提示正文。单次只尝试1次，避免重试混入能力/延迟测量。现有Gateway在成功返回后写audit；凭据读取由既有registry处理，脚本不输出凭据。

Claude可先看计划：

```bash
python3 scripts/dev/probe_model_limits.py
```

再通过指定的环境包装器执行：

```bash
scripts/dev/run-with-local-env.sh backend/.venv/bin/python \
  scripts/dev/probe_model_limits.py --execute \
  > /private/tmp/qwen38-limits-numbers.csv
```

默认最多24次HTTP尝试、1200秒准入窗口，timeout180秒；在途请求/审计可能略超窗口；计划22次：输入2048→131072数据字符（7档）；输出32→2048连续整数行、请求32768 token（7档）；压力输出8192行、请求256→32768 token（8档）。默认只测一遍，是定位探针而非稳定能力认证。若某档成功率不稳定，另批准重复测量：`--repeats 2 --max-calls 48`；末端仍无失败时用 `--max-input-chars` / `--max-output-rows` / `--max-output-tokens` 显式扩大有限范围。32768、131072等是**探针搜索端点**，不是推荐生产预算；400/超时也不直接视作模型上下文边界。24次与1200秒只约束本脚本费用/执行，不写生产配置。

探针分三种phase：

- **1：输入正确性。** 在合成数据首、中、尾各埋一个唯一八位数，要求准确返回三个整数JSON数组；逐个验证，且finish_reason必须stop。记录实际provider prompt_tokens，不能用字符数假装token数。简单查找是上下文可用性下界，不证明同长度临床推理、证据覆盖或长文综合仍正确。
- **2：完整输出。** 要求1到N连续整数、每行一项；宿主逐行验证全序列与末项，且finish_reason=stop。根据完整性判断哪档输出仍正确，而非见到JSON/文字就算成功。
- **3：截断压力。** 固定更长序列，逐档提高requested max_tokens，记录actual completion_tokens、length、前缀连续行数与耗时。用于区分“requested cap达到”与提前自行停写。reasoning_tokens缺失用-1；completion_tokens可能包含思考，不能把它全部称为可见输出。

常规结果行16列：

```
phase,call_index,repeat_index,message_chars,prompt_tokens,requested_max_tokens,
completion_tokens,latency_ms,correct,finish_length,error_code,target_size,
valid_prefix_rows,config_version,thinking_mode,reasoning_tokens
```

以上是列定义说明，**脚本不打印这一文字表头**。phase1的target_size是数据字符，phase2/3是行数。correct必须格式/内容都正确且stop；finish_length为0/1；error_code为0成功、HTTP状态码、408超时、1其它错误；thinking_mode为0 disabled、1 enabled、2 provider_default、-1未知。tokens缺元数据=-1，不能按0分析。latency_ms为真实Gateway调用墙钟（含audit），并非首token延迟；按实际prompt/completion长度分档比较。默认一遍只有一个延迟点，重复后才比较同档中位数和分布；用实际延迟判断后续测量/生产预算，不能从请求max_tokens推出耗时。

计划模式：`0,phase,repeat_index,message_chars,requested_max_tokens,target_size`。

汇总行：

```
8,1,最大全部重复通过的数据字符档,后续最小失败字符档,
    通过最大档的最大实际prompt_token,最大completion_token,预算提前停止0或1,已调用次数
8,2,最大全部重复通过的完整行数,后续最小失败行数,
    通过最大档的最大实际prompt_token,最大completion_token,预算提前停止0或1,已调用次数
8,3,通过完整性验证的最大实际completion_token,
    length压力响应最大completion_token,length响应数,错误数,预算提前停止0或1,已调用次数
```

汇总实际打印为单行CSV。未知上界=-1；只能报告“已测下界/首失败档”，不能把没有触顶的搜索端点宣布为真实模型最大值。先失败后更长成功等非单调结果必须看逐档行，不直接用于调参。数值错误行 `9,2` 是参数错误、`9,3` 是registry/model/mode准入不满足、`9,1` 是脚本其它失败，`9,0` 为帮助入口；无堆栈正文。

本轮验证：脚本AST语法检查、默认22行计划、全行仅数值CSV、查找/输出宿主验证函数及模拟transport流程检查；未连接真实模型。生产tracked文件diff为空；只新增本审计文件和探针脚本，未改 `.env`，未commit。

**READY（审计与探针交付；实测模型能力仍待Claude执行，生产修复未实施）。**

## 实测结果（Claude 执行，2026-10-05，qwen3.8-27b，config_version 57，thinking disabled）

原始数值：`probe-2026-10-05.csv`（单遍，定位探针，不是稳定能力认证）。

- 输入（首/中/尾查找）：7119 / 14193 / 28344 / 56643 实际 prompt token 全部正确（56643 用时约 8 秒）；113242 token 答错。可靠输入下界 ≈ 56k token。
- 完整输出：2048 行 / 9133 completion token 逐行正确，112 秒；约 80 token/秒。
- 截断压力：请求 16384 时写满 16384（204 秒，length）；请求 32768 时模型约 3893 token 自行停写（非错误）。更高输出上限无收益。
- 首轮执行出现 6 次 error_code=1，根因是本脚本 `SET default_transaction_read_only=on` 为会话级，污染连接池，后续审计写入 ReadOnlySqlTransaction → AuditWriteFailed；已改为 `SET LOCAL`，重跑 0 错误。生产代码同类用法（SET LOCAL / 独立连接）已核对无此问题。

据此的取值：单请求输入保护 48000（估算口径≈41k 实际）、报告/PPI 输出 16384、单次调用超时 360 秒。
