# PPI content v7：只读核查与待确认接线方案

## 当前交付状态

**尚未实现 v7，尚未完成 v7 重放或分支全量测试。** 本报告区分现场事实与实施方案，不将计划或旧测试成绩作为本任务验收。

工作位置 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppijson`，分支 `fix/ppi-json-recovery`，现场 HEAD `623f0eaa3`（已提交的 JSON 恢复修复）。开始时只有 `.codex-out-json/`、`.codex-out/` 未跟踪目录；本轮没有改动这些既有资料。

阻塞来自用户提供的 AGENTS.md Skill Authoring 条款及 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 第 4、5 步：**“最后必须明确询问用户是否确认;未确认前不得进入实现”**、**“仅在用户确认后修改生产文件”**。已提交接线方案并通过异步问题请求确认；当前未收到确认。需求本身、三项新口径与默认六并发均清楚，不需要重新决定临床口径。

## 固定目标与完成条件

目标：已有 PPI 表格 workflow V2 新增 v7，落实 2026-10-05 用户新口径和 PPI 点评边界；多处方默认六并发、同处方检索并发，保留逐项账本、取消、恢复、预算、审计、顺序与幂等。

输入沿用当前已确认映射的处方表、冻结知识文档、run 11 保存响应；输出沿用逐处方结果与原导出 surface。硬判限宿主可确定事实和当前机构口径；未覆盖临床判断继续由模型初评、药师审核。所有不合理判断保留本处方实际交付证据要求。机构口径、Gold、页码导航均不能冒充证据。

完成条件：合成临床回归与真实 PG 账本并发测试通过；run 11 六十响应的可重放宿主路径完成、报告标签一致数及指定六张结论；本 worktree backend 全量零失败/零错误、明确 skip 原因；新版本与导入步骤完整；删除本任务测试库及 pycache；不提交、不改生产运行。

## 已核实的因果链

### 口径与点评范围

`ppi_review_content.py:clinical_policy_facts` 当前把带 uncertainty_markers 的诊断放入 excluded_diagnoses，并触发 uncertain_diagnosis_excluded；后续急慢性、胃炎、预防风险均基于 eligible/certain_diagnoses。因此只改提示不能落实“不确定按确诊”，必须修改 v7 宿主事实入口及下游消费。

`content.v6.json` 同时保留排除不确定诊断的 institution_policy rule、indication instruction 与 evidence_instruction。`ppi_review_workflow.py:fixed_definition` 将临床规则送入模型；`clinical_item` 将宿主 facts 送入模型。v7 必须同时消除新版本宿主和提示中的排除规则，保留原始诊断及口径来源，防止只更新一侧。

当前 facts 未显式划分“症状性诊断 / 疾病诊断”，未分类症状仍可能进入模型的 other_possible_indications。需要 v7 facts 明确区分，明确写出的功能性消化不良诊断不能由症状推定。新增症状排除不能盖过其他疾病或真实预防指征。

当前 drug_choice instruction 为“核具体药名、剂型和适应证”，未清楚禁止评价非 PPI 方案完整性。v7 静态 prompt 及所有维度说明须声明只评 PPI；drug_choice 仅 PPI 品种选择。不能通过删去其他药品行实现范围收敛，因为相互作用、重复用药、胃黏膜保护仍需要它们。

### 串行与线程安全

1. `ppi_review_workflow.py:fixed_definition` 冻结 max_concurrency=1；精确 hash 识别当前仅支持 v1–v6。
2. `general_workflow_v2_runtime.py:_make_iteration_runner` 遇到 table_definition 时专门调用 `table_review_service.execute_items`，忽略普通 iteration 的并发路径，并报告 max_concurrency=1。
3. `table_review_service.execute_items` 单个 for 循环依次派发；每项直接修改同一个 ctx.table_item、table_cost、table_deliveries、table_guideline_refs、table_guideline_passages 和 item_deadline。
4. `_make_llm_invoke(..., table_ctx=ctx)` 闭包捕获当前 ctx；只把 for 换线程池会使费用、响应、审计 item identity 和证据交付串项。
5. `exec_knowledge_retrieval` 在一个数据库连接上构造 search closure，并串行执行 queries。该 closure 不能直接共享给查询线程。
6. `HostReceiptRegistry.mint` 的身份检查、source_ref 分配和写入未构成一个线程安全的原子操作。检索并发必须解决登记竞争，不能依赖 Python 字典或 GIL 保证复合操作安全。
7. V2 已有 journal queue 与锁，worker 仅追加节点/事件，Coordinator 负责持久化；取消探针已有独立短连接。这些应复用。
8. 普通 V2 validator 的 MAX_ITERATION_CONCURRENCY=4；不能仅把 PPI definition 写成六就宣称可导入。PPI 精确识别和验证例外必须一起接通，普通 workflow 限制维持原语义。

账本已有 parent advisory lock、item attempt/status CAS、结果与终态同事务、原/格式重问响应隔离、迟到费用 attempt 条件更新。并发仍必须复用这些 owner，不新增账本服务或表。

## 实时库存与主轨选择

已阅读规范、能力来源索引、相关 owner 及实际执行调用点；运行库使用只读查询。

| 库存 | 现场事实 | 方案 |
| --- | --- | --- |
| PPI workflow | 运行库存在 `ppi_review_workflow_v1l` / `ppi-gastritis-20261005-v6`；本分支 fixed_definition、table prepare/result 与账本接通 | 扩展为 v7，不切换 runtime |
| 旧 PPI package/template | 仓库存在 `ppi_table_batch_v1` package 与 `ppi-prescription-table-review-v1` template；产品 registry 另有临床表格轨 | 不迁移、不重新接线旧轨 |
| workflow adapter | schemas/skills.py 声明 workflow；当前 V2 runtime/executors 有实际实现 | 复用 |
| 规则资产 | 运行库 rule_assets 有 102 条 published；数量不证明某条已接入本 PPI 轨 | 本任务不改规则资产或其发布状态 |
| 知识绑定 | run 11 sources 冻结文档/parse；现有检索走 readable scope 与实际 delivery | 复用原 sources，未重新检索或补入新证据 |
| evidence owner | table_review_result_contract + ppi_io_control：校验本 run、registry、item、文档范围、交付文本与 quote | 不放宽 |
| 发布/导入 | 原 import_ppi_review_workflow.py 创建 private/unpublished draft；发布与实跑分离 | 扩展版本选项，当前不执行导入 |

未调用产品创建/发布 API；没有把代码存在当作新版本已在生产可用。没有查询模型凭据、.env 或路由配置。

## 接线方案（待确认；未实施）

1. 新增 immutable `content.v7.json`，institution_policy 记录用户 2026-10-05 任务为来源及推翻不确定排除的变更。v7 停用 uncertain_diagnosis_excluded；旧内容保留作为历史重放输入，旧结果不回写。
2. v7 诊断事实分为疾病、症状、否定陈述，并单独记录按确诊处理的不确定修饰。先识别“不能排除/不除外”等不确定陈述，避免去掉修饰后把它误识别成明确否定。保留原始字段，规范化只用于口径判断。症状名单使用明确规则，不用“症状关键词包含”将疾病误归类；未知诊断留临床判断，不靠未知词直接判无指征。
3. 治疗无指征的宿主结论必须排除其他疾病和适用预防条件，且绑定实际交付清单；证据缺口只使对应维度需人工。不把孤立症状提升为功能性消化不良。
4. v7 prompt 明确点评范围；保留全部药品事实用于 PPI 安全关系。范围外方案完整性不成为 PPI 不合理理由；不使用随意删理由的文本启发式冒充医学重新判断。
5. v7 definition 默认 max_concurrency=6，提供显式配置并纳入 execution hash；版本识别只容许该配置变化，不容许 prompt、节点、证据范围或错误策略任意变化。普通 workflow 保持原四并发门；PPI 配置按已有批次容量处理，报告资源约束的必要性。
6. 每项独立 ctx、模型闭包、费用、交付集合及 deadline；共享 parent frozen metadata、run stop signal 和 journal。不得复制计数标量后悄悄改变 MAX_NODE_EXECUTIONS 语义。Coordinator 持有父锁，滚动派发而非预排六十个不可取消任务；失败项独立保存，普通单项失败不停止兄弟项。取消、配额、冻结漂移、预算或持久化失败停止新派发，已进入网络的调用保留实际结束/未知状态，不能伪装成已中止。
7. 每组 search 使用自己的连接与 tool closure；同处方 registry 的 mint 必须串行原子登记或在协调线程安全合并，保持 source_ref 和真实 evidence identity 对应。查询返回按原组顺序整理，单组检索失败保留其他组与原 canonical fallback。查询并发使用有界 worker，既不新增查询总数硬门，也不把未交付候选当证据。
8. 对现有格式硬门逐项复核，特别是 execute_items 的 judgement 长度 >60000 整项失败条件；能软截断/宿主修复的展示问题不能作整项失败。不能因用户希望提速就缩短现有临床/模型预算或放松证据。

资源影响：默认至多六张处方同时进入模型服务；格式重问仍为同项顺序重问，调用/费用累计。检索嵌入、rerank 及模型服务的实际容量未实测，不能承诺六倍加速。每个检索 worker 使用独立短连接；处方持久化、取消探针与父协调连接另计，不能将“六处方”说成“仅六 DB 连接”。查询 worker 数将在方案确认后结合既有连接工厂与检索 owner 定稿并通过测试证明有界，不新建连接池/服务。

## run 11 只读基线

run `cfe6ccf0-4c97-465c-88d0-096e9354ecf4`，六十项账本，五十九项最终 result_json；剩余第 41 项 status=failed、attempt=1，私有 attempt 有完整 model_response。**保存响应 60/60 present、60/60 complete，缺响应/标记截断为零。** 没有复制患者内容进仓库或报告。

从保存的最终结果读取，原结果分布：合理 28、不合理 25、需人工 6、技术失败 1。与 `~/.yxdp2/ppi-gold/claude-provisional-v4.json` 的旧结果标签一致 **47/60**。这不是 v7 宿主重放，也不证明 Gold 已纳入用户新口径。

| 序号 | 原整方 | 原 indication | 原 duration | provisional-v4 整方 | v7 |
| ---: | --- | --- | --- | --- | --- |
| 6 | 不合理 | 合理 | 不合理 | 合理 | 未重放 |
| 28 | 不合理 | 不合理 | 需人工 | 不合理 | 未重放 |
| 31 | 合理 | 合理 | 合理 | 合理 | 未重放 |
| 36 | 不合理 | 不合理 | 需人工 | 不合理 | 未重放 |
| 37 | 不合理 | 合理 | 不合理 | 合理 | 未重放 |
| 45 | 不合理 | 需人工 | 不合理 | 合理 | 未重放 |

六张原 drug_choice 都为合理。表中结论仅用于辨别变更影响，不公开诊断、药物组合、姓名、处方号或原响应。第 6 张原整方不合理并不能掩盖 indication 错误；整方标签一致数与维度正确性必须分开。

现有 replay_ppi_io_control.py 在 result_json 缺失时直接跳过响应，不能覆盖第 41 项；v7 验证须读取 attempt 中的完整响应、使用已完成 JSON 恢复路径，且原最终结果缺失时不能虚构旧 result。当前脚本只接受到 v6，也须扩展 v7。历史未引用 receipt 用冻结 doc/parse 内唯一文本匹配恢复身份；不得重新检索后把新证据算作旧交付。Gold 仅末端比较，不进宿主判定。

## 规则必要性（设计审查，未新增生产门禁）

| 规则/边界 | 防范真实风险 | 更简单的已有手段 | 违反行为与结论 |
| --- | --- | --- | --- |
| 症状/疾病区分 | 用户指出第 6 张将症状提升为功能性消化不良 | 仅提示曾未阻止错误；宿主事实区分必要 | 对应适应证按实际事实判，缺证据需人工；不让整项作废 |
| 按确诊处理不确定诊断 | 旧 host 先排除，模型无法改变事实入口 | 新口径在事实入口统一落实 | v7 不再触发旧排除门；非未知/否定一律沿新口径 |
| 点评范围 | 非 PPI 根除方案完整性污染 PPI 判断 | prompt/维度声明；保留共药事实 | 范围外问题不应产生 PPI 不合理；不用字数或正则作为新临床门 |
| 独立 ctx/连接 | 并发串费用、响应、证据及 transaction | 现有 conn_factory 与 journal 可复用 | 资源/存储失败停止新派发，保留已完成账本 |
| registry 原子登记 | 并发 mint 重号或错绑证据 | 复用原 registry owner，加必要同步 | 不放松 quote、delivery 或身份校验 |
| parent lock / attempt CAS | 双执行者、迟到结果覆写新 attempt | 已有机制足够 | 保持原控制失败语义，不另加重复绑定协议 |
| 三次 item attempt / 原预算 | 恢复无限重跑、未知 HTTP 尚活动时重复计费 | 已有 inflight/ledger owner | 本任务保留并验证原语义，不为加速另收紧 |
| 现有格式与长度门 | 过长材料或输出导致资源占用；也可能无助判断 | JSON 修复、已有带标注软截断优先 | 长度门需删除/软化评估；结构或证据真的不可用才按对应维度/技术原因处理 |
| 实际交付证据 | 候选、导航、其他处方证据冒充本项引用 | 已有 contract 覆盖 | 不合理缺证据需人工，证据规则不放宽 |

## 待执行验证与导入

需要的测试不是时间小于任意阈值，而是用 barrier/event 证明六项实际重叠、结果乱序完成但按输入顺序投影、每项私有响应/费用/引用独立。PG 回归覆盖失败隔离、取消前/中、停止新增派发、配额退款、保存失败停止、恢复只补未成功项、双执行者与迟到 attempt。查询并发测试须证实各线程连接独立、同 chunk 幂等登记、取消/配额不误吞、单查询失败隔离。

审批后全量将严格在本 worktree backend 下运行，使用本任务独占库 `ppi_v7_20261006_test`（先查存在性，不复用其他任务库）；缓存与日志只放本 worktree `.codex-out/`。当前没有创建测试库，没有生成 pycache，没有运行或声称通过任何本任务测试；也没有前端修改。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppijson/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_v7_20261006_test \
PYTHONPYCACHEPREFIX=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppijson/.codex-out/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py'
```

计划版本 `content_version=v7`，version_label `ppi-v7-20261005`，新草稿 skill_code `ppi_review_20261005_v7`。导入脚本需先新增 v7 与并发参数支持；当前脚本不能导入 v7。部署加载新宿主之后，使用原管理员入口及 run 11 冻结八文档 ID 创建新的 private/unpublished draft，核版本、六并发配置、来源及执行 hash，经过原编译/预览 proof/发布入口。**没有可宣称已验收的 v7 文件、hash 或可执行导入命令；不能把上述计划当作现成版本。** 当前任务不授权生产导入、发布、真实模型重跑或重启主目录运行。

## Now / Later / Not needed

Now：确认上述接线方案；按范围实现 v7 口径及并发；六十项离线重放；聚焦与全量零失败；完善本报告和真实导入命令；清理本任务测试资源。

Later：获得单独部署/导入/发布授权后实跑，测模型服务并发下实际总时长、限流及连接负载；核定新口径下临床 Gold。当前离线验证不证明线上性能。

Not needed：改模型/部署政策、新服务或通用协议、迁移到旧 PPI runtime、重建知识库、宽松证据、用 Gold 调宿主、主目录 pull/改文件、main 全量对比副本、大 benchmark、提交/推送/合并。

缺少的决策仅为 Skill 创建协议要求的接线方案确认；未缺 run 11 保存响应或 provisional-v4 标签。未读/打印 .env 或密钥，未调用真实模型，未写生产数据库，未更改其他目录、运行状态或 MiniMax 配置。

BLOCKED

---

## 2026-10-06 已确认方案的实施结果

本节替代前文“尚未实施 / BLOCKED”的当前状态；前文保留为只读方案历史。用户于 2026-10-06 明确确认全部接线方案并授权实施，Skill 创建协议第 4 步的确认条件已满足，没有再次请求确认。目标、主轨、证据边界及完成条件沿用原方案。

### 实际改动与原因

| Owner / 资产 | 实际改动及原因 |
| --- | --- |
| `backend/app/data/ppi_review/content.v7.json` | 新增 v7；记录用户 2026-10-05 新口径及 2026-10-06 确认来源，删除 v7 的 uncertain_diagnosis_excluded 规则；增加按确诊处理、症状与疾病区分和只评 PPI 的规则。全部十三维度说明明确 PPI 边界，drug_choice 仅品种选择。历史 v1–v6 JSON 未修改。 |
| `ppi_review_content.py` | v7 保留原诊断与不确定修饰记录，先去不确定修饰、再识别明确否定；疾病 / 症状分别进入 disease_diagnoses / symptom_diagnoses。症状按冻结词表精确识别，不用关键词包含来把未知疾病判成症状。未知疾病保留临床判断。无症状不误当否定疾病。急慢性、胃炎和预防风险消费同一份 v7 疾病事实。 |
| `ppi_io_control.py`、`table_review_result_contract.py` | 接通 v7 原有宿主判定、事实绑定、交付证据校验与 JSON 恢复路径。症状无治疗指征的负向草案仍须排除其他疾病及适用预防条件，并有该项真实交付清单；缺原文仅对应维度需人工。功能性消化不良必须是明确诊断，宿主不从症状推定。 |
| `ppi_review_workflow.py` | v7 默认六并发；`max_concurrency` 显式可配置并纳入 execution hash。精确识别允许合法并发参数，提示、节点、错误策略等修改仍不获 PPI 特例。v7 提示声明 PPI 范围和 drug_choice 边界，保留全部共药事实。检索沿用 v6 查询组及导航，使用 v7 疾病事实。 |
| `general_workflow_v2_service.py` | 仅精确识别的受控 PPI 组合使用既有批次容量上限；普通 workflow 的 MAX_ITERATION_CONCURRENCY 仍为 4。没有放开一般 workflow 六并发。 |
| `table_review_service.py` | v7 使用有界滚动派发，每项独立 ctx、费用、交付、引用、passages、deadline。协调线程持有原 advisory lock，使用原 attempt/status CAS 和结果事务；成功项恢复时不重跑，失败项独立保存。取消、配额、预算、冻结漂移或存储失败停止新派发，已进入调用者等待实际结束并保存费用/响应。取消不伪装为 HTTP 已中止。删除 judgement >60000 整项失败门。 |
| `general_workflow_v2_runtime.py` | 按项创建 LLM invoke 闭包，绑定正确的 item_key/index/attempt；共享原 run 计数 owner、锁、停止信号和 journal，不复制计数标量。PPI 批次协调器留在主协调线程并持续 drain 原 journal，避免被普通节点 future 的取消/超时路径抛在后台。 |
| `general_workflow_v2_executors.py` | v7 同处方最多四个查询 worker；每组各自借短连接、各自构造 search closure。完成顺序可乱序，交付按原查询组顺序整理。普通组失败保留其他组及 canonical fallback；取消、预算、存储停止和配额不被误吞。查询配额异常在等待同组线程结束期间仍保留配额原因。 |
| `knowledge_source_projection_service.py` | 在 HostReceiptRegistry 原 owner 加 RLock，原子执行 identity 检查、source_ref 分配和写入；恢复身份与快照枚举也使用同一锁。没有新增证据身份服务或宽松绑定。 |
| 两个导入/重放脚本 | 导入支持 v7 与并发参数，默认新 v7 草稿标签；重放支持 v7 及没有最终 result_json 但有完整 attempt 响应的项，不补造旧结果、receipt 或交付文本。 |
| `test_ppi_v7.py`、`test_ppi_v7_pg.py` | 合成临床回归、查询线程/连接/顺序测试，以及真实专用 PG 上的六并发、费用/响应/交付隔离、取消、配额、存储失败、恢复、双执行者、迟到 CAS 和共享执行预算验证。 |

### 并发资源与语义

默认最多六张处方同时执行；每项最多四组检索同时执行，因此该层最多有 24 个同时申请连接的检索 worker；实际借用数受原进程池限制。父运行和账本协调连接、取消探针及费用/响应短连接另计，不能声称“总共仅六个 DB 连接”。模型阶段最多六张处方同时进入服务；格式重问仍是同项顺序重问，不额外占一个处方槽，费用继续累计。六并发可以通过导入参数降低；配置合法范围由原 60 项批次容量界定，默认仍是 6。

每项 480 秒与批次 `count * 480 + 600` 秒预算、原模型 timeout/max_tokens、原 attempt 上限保留；没有用缩短临床预算制造提速。查询失败不扣减判断范围，未交付候选不变成依据。心跳只用于保持原批次活性，不是新的临床时限。没有新增连接池、服务、表、模型路由或部署政策。

已查现有连接工厂：`database.py:get_conn` 从原池逐次借独占连接，`general_task_service.py:_build_skill_runtime_tools` 的 search closure 捕获该连接。源码默认 `PG_POOL_MAX_SIZE=10`、借用等待 `PG_TIMEOUT_SECONDS=5`；未读取实际环境配置，因此不把这两个默认值称为运行现场值。池紧张可能产生查询组不可用，其他组和 canonical fallback 保留，缺依据维度仍需人工；可以降低新草稿的并发参数，但本任务不改全局池或预算。进一步核对 `_build_skill_runtime_tools → build_search_skill_kb_payload_executor → search_documents`：本 PPI 轨没有传 dual_layer_scope，实际进入 canonical gateway 和 hybrid/既有 LinearRAG provider 分支，未接入双层 RAG 的 rerank 阶段。`rerank_before_deadline` 的单槽 busy 行为属于另轨，不能拿它解释本 PPI 的资源或安全性。嵌入传输由原 owner 按请求调用 httpx；每线程 DB 连接及 search closure 已隔离，实际外部服务容量与检索质量仍需后续实跑验证。

这些离线测试证明执行重叠和状态隔离，不证明生产模型承受六并发后的总时长、吞吐或限流。需要后续获部署/实跑授权才能测量；不能承诺六倍加速。

### run 11 离线宿主重放

只读读取原库、在内存使用保存响应和冻结文档/parse；没有重新检索或调用模型。Gold 仅在末端比较，不进入宿主规则。原始患者内容没有写入新仓库文件或本报告；重放文件仅含序号、判定、固定原因码及聚合统计。

- 完整保存响应：60/60；JSON / 宿主路径技术失败：0；无法解析或跳过：0。
- 已有最终结果：59/60；按 v6 回放与旧结果在判定、assessability、gap_reasons 层面一致：59/59。
- 原整方分布：合理 28、不合理 25、需人工 6、技术失败 1。
- v7 可重放宿主结果：合理 29、不合理 26、需人工 5、技术失败 0。
- 与 `~/.yxdp2/ppi-gold/claude-provisional-v4.json` 的整方标签一致：原 47/60，v7 46/60。
- 已保存交付的 receipt identity：180 个已有引用身份、583 个冻结范围唯一文本匹配，未解决身份 0。不是补入新的交付依据。

| 表内序号 | 原整方 | v7 整方 | Gold | indication 原→v7 | duration 原→v7 | drug_choice v7 |
| ---: | --- | --- | --- | --- | --- | --- |
| 6 | 不合理 | 不合理 | 合理 | 合理→合理 | 不合理→不合理 | 合理 |
| 28 | 不合理 | 不合理 | 不合理 | 不合理→不合理 | 需人工→不合理 | 合理 |
| 31 | 合理 | 合理 | 合理 | 合理→合理 | 合理→合理 | 合理 |
| 36 | 不合理 | 不合理 | 不合理 | 不合理→不合理 | 需人工→需人工 | 合理 |
| 37 | 不合理 | 不合理 | 合理 | 合理→合理 | 不合理→不合理 | 合理 |
| 45 | 不合理 | 不合理 | 合理 | 需人工→合理 | 不合理→不合理 | 合理 |

第 6 项 label 不变不能证明原“从症状推定疾病”的理由正确。v7 事实已区分症状与按确诊处理的疾病，适应证理由由 v7 宿主规则重建；合成“只有症状、无其他疾病或预防条件”回归明确判不合理，缺本项证据时需人工。第 37 项同样不能用原合理 label 作为旧理由正确的证明。第 28 项供药判断由新的急慢性事实重算；第 31 项正向事实处理但 label 不变；第 36 项疗程仍有模型实质判断缺口；第 45 项适应证由宿主重建而整方仍有其他维度不合理。

此表保留模型负责维度的原响应判断，不能将“离线宿主重放”称为模型按 v7 重新作过临床判断。第 28、36 项等非宿主硬判仍可能带有旧提示影响，须通过后续新模型初评与药师审核确认；没有为追求 Gold 一致而改写模型结论。旧 provisional-v4 Gold 尚未重新标注用户 2026-10-05 新口径，46/60 不是新口径的临床准确率。

**更正历史编号：** 缺最终结果的是 `item_index=41`（零基账本索引），对应表内序号 **42**，不是表内序号 41。该项 attempt 响应经既有 JSON 恢复可重放，得到整方合理；没有完整最终交付快照，所以以空交付集合运行，不依据其他处方或 trace 候选补造证据，不虚构旧临床 result。合理判断可基于处方事实，这一结果仍不是原运行已经临床通过的证明。

完整、仅含安全元数据的结果在 `.codex-out/v7/run11-v7-replay.json`；复现命令：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppijson
YXDP2_TEST_MODE=1 PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/replay_ppi_io_control.py \
  --run-id cfe6ccf0-4c97-465c-88d0-096e9354ecf4 \
  --gold /Users/ryan/.yxdp2/ppi-gold/claude-provisional-v4.json \
  --before-version v6 --after-version v7 \
  --output .codex-out/v7/run11-v7-replay.json
```

### 必要性复核：保留与删除的规则

| 规则 | 真实风险 / 为什么现在需要 | 更简单的已有手段 | 违反时行为 |
| --- | --- | --- | --- |
| 不确定诊断按确诊、症状/疾病区分 | 旧事实先排除诊断；原模型从症状推定疾病。只改提示无法改变宿主入口 | 复用冻结 institution_policy 和宿主事实 owner | 只调整口径/对应维度，不让整项作废；未覆盖疾病留临床判断 |
| 只评 PPI | 共药方案完整性可能污染 PPI 品种选择 | prompt 与维度说明足够；保留共药供安全判断 | 不新增理由正则裁判或删临床结论的门 |
| 六项并发 / 四个查询 worker / 批次容量 | 原串行每项约 28 秒；无界派发会放大模型与 DB 占用，取消后仍排队调用 | 原批次容量、线程池与滚动派发足够 | 非法配置在导入/编译前拒绝；不因查询数量或正常处方长度拒绝整项 |
| 每项 ctx / LLM 闭包 / 连接隔离 | 并发下响应、费用、引用错绑及共享事务竞争 | 原 ctx、conn_factory、CAS、journal 和取消探针可复用 | 保存/运行控制失败停止新派发；普通项失败独立，不覆写兄弟结果 |
| Registry 原子 mint | 复合 identity 检查与编号写入可重号、错绑 | 在原 owner 加必要锁 | 不放宽 source identity、quote 或实际交付校验 |
| 原预算、attempt、锁、CAS、证据校验 | 重复执行、迟到写回、未知调用费用和未经交付的负向判断 | 原机制已覆盖，无新账本或通用协议 | 原控制失败语义；证据不足对应维度需人工，保留原响应审计 |
| judgement >60000 | 是格式/长度问题，旧实现整项失败并不能增加临床正确性 | 既有宿主 JSON/事实格式与 provider 的实际容量处理已覆盖 | **删除此整项失败条件**，不新增更小输入上限 |
| 原单组 top_k=12 / 交付 60000 字符软预算 | 防止把过多候选整体塞入模型而挤掉相关条款 | 沿用候选筛选和整段软截断；确定性条款复用原 canonical fallback，不新增查询总数硬门 | 不让整项失败；只认实际交付的段落，缺依据维度需人工 |
| 原 MAX_NODE_EXECUTIONS=500 | 防止执行图异常反复执行；六并发不能通过复制标量逃过总计数 | 编译估算与原共享锁/计数 owner | 运行控制失败停止新派发；正常 60 项四节点加父节点低于原上限 |
| 展示 / 交付软截断与 JSON 恢复 | 重复理由撑大展示、损坏 JSON 造成技术失败 | 复用上次已完成的修复、清理、标记和私有原响应 | 超长仅标注；交付校验只认实际文本，无法恢复结构才保留技术错误 |

### 验证与清理

最终定向闭合：**47 tests，18.750s，OK，0 failures / 0 errors**，包括全部十九个新增 v7 测试，以及导入与结果诊断回归。此前跨版本聚焦 115 项通过；新增 live-provider 取消、查询配额停止信号和原子保存失败的三项 PG 回归也通过。

最终分支全量严格在本 worktree `backend/` 下运行：**12,358 tests，413.732s，OK (skipped=114)，0 failures / 0 errors**。日志 `.codex-out/v7/full-suite-final.log`，安全 skip 元数据 `.codex-out/v7/final-test-metadata.json`。首轮全量发现共享计数对简化 state 的兼容问题及导入默认版本断言滞后；计数读取已兼容原简化 state，原导入测试已验证 v7、六并发及 private/unpublished/validated 语义，随后进行了上述最终定向与全量复核，没有降低断言或新增 skip。

| 明确 skip 原因 | 数量 |
| --- | ---: |
| 专项 PG opt-in 开关、temp-table 或专用 fixture 条件未启用（包括 RUN_PG_INTEGRATION_TESTS、RUN_DB_TESTS、LIBRARY_PR1_INTEGRATION 等） | 61 |
| 仓库外真实/历史样本、外部模型 capture 或可选冻结快照缺失 | 37 |
| 已退役 Python Default Agent 或直接 Skill 工具契约，现轨另有测试 | 12 |
| 沙箱无法读取 OS ps lstart，无法证明跨进程绑定 | 2 |
| 真 Docker sandbox smoke 未启用 | 1 |
| 未提供编译后的 NODE_REVIEW_PROJECTOR | 1 |

本任务的真实 PG 账本和全部并发回归实际运行，没有用上述 opt-in skip 掩盖新功能。测试 bootstrap 使用隔离 Redis、mock 模型和既有非本地网络阻断。完整执行命令：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppijson/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_v7_20261006_test \
TEST_ISOLATION_REPORT_DIR=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppijson/.codex-out/v7/isolation-final \
PYTHONPYCACHEPREFIX=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppijson/.codex-out/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v
```

`git diff --check` 通过。没有前端改动，因此未运行 tsc；没有声称做过浏览器或生产模型验证。专用库 `ppi_v7_20261006_test` 已成功 DROP，后续查询不存在；`.codex-out/pycache` 已删除。HEAD 仍为 `623f0eaa3`，index 为空；既有 `.codex-out-json/`、`.codex-out-v7plan/` 和其他用户资料保留。

### 新版本与导入步骤

新文件 `backend/app/data/ppi_review/content.v7.json`，`content_version=v7`、`checklist_version=ppi-checklist/v7`；默认新草稿 `skill_code=ppi_review_20261005_v7`、`version_label=ppi-v7-20261005`。

v7 content SHA-256：`8a799084a5aa569ffe270bc9c32f122be2f240d96855d982bcfc473275c46234`。原八文档、六并发的 execution_definition_hash：`196f5efb3c22fb57b72f6772c84e8f86bee18dddf6c2b40baf24197d55bdc9e6`（未冻结依赖的构造定义；导入编译后仍需核依赖 manifest）。生成元数据 `.codex-out/v7/assets-metadata.json`，静态 judge prompt 3382 字符；长度没有作为临床验收门。

以下是**后续部署后创建 private/unpublished draft 的命令，当前没有执行**。先把本任务宿主改动部署到目标环境，再用真实管理员 ID 和原 run 11 冻结八文档范围执行；不能只导入 JSON 而仍使用旧宿主。导入后核 content/执行 hash、知识绑定、默认六并发，使用原编译、完整预览 proof 与发布入口；发布及真实模型验证属于后续授权阶段。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppijson
PYTHONPATH=backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/import_ppi_review_workflow.py \
  --admin-user-id '<真实管理员ID>' \
  --skill-code ppi_review_20261005_v7 \
  --content-version v7 --max-concurrency 6 \
  --doc-id 2a8fed7b-3954-46a1-8d75-e16c9021a746 \
  --doc-id 344036e0-e763-440b-bd7f-abd652bb2b11 \
  --doc-id 4925d0cf-b06c-4091-a35a-c1273ee2f9b1 \
  --doc-id 62311f88-6ac6-42b1-b94a-987ac533a2af \
  --doc-id 87045b86-2ba0-4017-bb1a-c193ccc14532 \
  --doc-id b3b9e47d-d713-479c-8ad5-545ccd80c28a \
  --doc-id d11fb7ad-f11f-446b-a295-f939817dfc5d \
  --doc-id f5a8ecf4-5ff6-4f28-907c-d8800794e185
```

若服务容量要求更低并发，显式改 `--max-concurrency` 创建对应草稿，核新的 execution hash；不要对冻结运行偷偷改参数。旧版导入仍可显式选择原 content_version，旧版只能使用 1 并发。

### Now / Later / Not needed 与最终边界

Now：已完成 v7 内容、宿主事实入口、PPI 范围、六处方与单方查询并发、线程隔离、原账本控制复用、离线宿主重放、聚焦和分支全量验证、导入命令及清理。

Later：独立部署 / 导入 / 发布授权后测真实模型六并发下耗时、限流与连接负载；用新提示重新初评非宿主硬判并由药师复核；按新口径更新临床 Gold。这些没有冒充本次离线验收。

Not needed：新服务、连接池、表或平台协议；改全局模型/部署政策；改普通 workflow 四并发；放松证据；用 Gold 调宿主；前端改动；main 对比副本；生产数据库写入、重启或导入；提交、推送、合并。

本任务未调用真实模型，未读取/打印 .env 或密钥，未修改 MiniMax 相关配置、主目录或其他 worktree；HEAD 和 index 未变。实施完成条件已达到。

READY
