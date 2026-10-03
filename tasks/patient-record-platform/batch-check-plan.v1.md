# 第二刀：批量检查一批病历——代码核实与接线计划 v1

核查日期：2026-10-04。工作树：`yxdp2-wt-planC`，分支 `docs/batch-check-plan`，HEAD `3f40d2d534e86c4499005ac5c5fa703a38dc9c33`。本轮只读代码、文档和 Git；没有读取 `.env`、查询数据库、调用模型、运行测试或修改生产文件。下文的“新增”“应当”“验收”均为待确认的实现方案，不能当作已实现能力。

## 1. 目标、完成条件与范围

**一个目标**：选定一批本人有权限的“就诊 + 固定病历版本”，用同一个固定 skill 版本逐份检查；每份报告立即保存，单份失败不阻塞其余，最后生成可复看的汇总和 Excel；中断后继续时不重跑成功项。

完成条件沿用骨架：样本 1/4/5 的报告能逐份复看、事实和出处达到单份检查的门槛；汇总与报告一致；失败隔离与中断恢复通过；父运行模型调用为零；逐份成本与同版本单跑相当。临床正确性仍待药师审核，不能把事实验收写成“点评准确”。依据：骨架 `tasks/patient-record-platform/batch-check-plan.md:19-48`；决策文档 `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md:130-135`。

已观察到的阻断链：V2 输入没有就诊类型 → 子 skill 映射把对象字符串化 → 同步入口没有建立就诊绑定 → 单份 runtime 无法进入绑定病历路径；即便补通，迭代遇错即停、没有正式逐项恢复、600 秒预算也容不下 50 份串行检查。代码证据见第 2 节。因此不能仅加一个前端按钮。

| 范围 | 本计划处理方式 |
|---|---|
| Now | 固定 V2 批量组合、类型与子绑定、逐项保存/失败隔离/正式继续、确定性汇总、Excel、两个业务入口；初始最多 50 份、串行 |
| Later | Excel/CSV 导入病历中心、workflow 起点上传导入、HIS 回写、并行 2–3 份、提高批量上限；完整 Studio 自由组合编辑体验 |
| Not needed | 新检查算法、父运行重复备材料、新模型循环、新后台服务、复活 `clinical_table_batch`、全平台通用恢复协议、大规模 benchmark |

这与决策 G 的分析单位/迭代要求、N-2 的“批量即 workflow 套用 skill”、E 的暂留 deep_agent 路径一致；不借第二刀迁 pi。依据：决策文档 `:118-160`、`:261-268`。材料共用和父子边界沿用 `tasks/platform-capability/line1-material-blocks-design.md:358-366`。按 `AGENTS.md:19-28`，每一切片只补当前完成条件所需缺口。

## 2. V2 今天能做什么、缺什么

以下路径均相对仓库根目录；每条为本次所读的代码事实。

| 能力 | 当前事实与证据 | 对本场景的结论 |
|---|---|---|
| 对列表逐项执行 | 有 `iteration`，输入 `list<*>`，配置 body、`max_concurrency`；`general_workflow_v2_registry.py:655-701`（位于 `backend/app/services/`）。执行要求 Python list；`general_workflow_v2_executors.py:1787-1808` | 有通用列表迭代，**还没有可直接运行的就诊批量输入** |
| body 与并发 | 单层、不允许嵌套；body 静态执行估算按最大 50 项计；`backend/app/services/general_workflow_v2_service.py:2031-2084`。单项 body 顺序运行，项间可并行，含外部写时强制串行；`backend/app/services/general_workflow_v2_runtime.py:1024-1083` | 可选串行；本期固定 1，不建设并发调度平台 |
| 调用 skill | 有 `skill` 节点，配置只有 `skill_id` 与 `input_mapping`；`backend/app/services/general_workflow_v2_registry.py:535-566`。解析时取最新已发布版本并记录精确版本，拒绝 workflow 子 skill、非 general 和未 ready 的 deep_agent；`backend/app/services/general_workflow_v2_service.py:999-1067` | 能调用已发布普通 skill；**节点目前不能显式选择某个版本**。运行使用 manifest 的精确 ID，不能把它描述成版本选择器 |
| 子版本冻结 | 发布父版本复用 frozen manifest，草稿测试重新解析依赖；`backend/app/services/general_workflow_v2_service.py:2884-2944`。执行以 frozen ID 读取当前可访问子版本，允许该版本已被新版本替代；`backend/app/services/general_workflow_v2_executors.py:1531-1535,1561-1569,1602-1605`；`backend/app/services/general_workflow_service.py:98-124` | 已有精确 ID 冻结；仍需显式版本 pin 和执行内容指纹校验。现有 frozen 子读取加载的是实时行，不是完整不可变执行包 |
| `encounter` / `list<encounter>` | BASE_TYPES 没有 encounter；START_FIELD_TYPES 只有 text/number/boolean/enum/file/list<file>；`backend/app/services/general_workflow_v2_registry.py:30-84`。子输入类型映射也没有 encounter；`backend/app/services/general_workflow_v2_service.py:1880-1915` | **两种 V2 类型均缺**。不能拿 object 或 JSON 字符串冒充资源类型 |
| 保留病历对象 | 子映射中的 dict/list 被 `json.dumps` 后交给 `_build_input_text`；调用 `run_skill_sync` 没有结构化 general_input；`backend/app/services/general_workflow_v2_executors.py:1572-1617`。同步入口签名没有 encounter/general_input 参数；`backend/app/services/general_task_service.py:1377-1398` | **缺资源传递和绑定**。已有单份 HTTP/异步入口可复用，不能直接宣称 V2 子调用已接上 |
| 逐项立即保存 | 同步子运行写自己的 general_runs，成功终态提交；`backend/app/services/general_task_service.py:1724-1778,2098-2132`。父运行终态节点 trace checkpoint 会提交，但写失败只记录 warning；`backend/app/services/general_workflow_v2_runtime.py:343-387` | 已有**子报告独立保存和节点 trace**，并非完全不保存；缺可靠的“批次第几项 → 子 run → 状态/冻结输入”的业务账本，不能用 trace checkpoint 代替 |
| 失败隔离 | 串行项出现 failure 就 break；存在失败时整个 iteration 抛错、不返回部分成功；`backend/app/services/general_workflow_v2_runtime.py:1063-1108`。图也采用遇错停下；`同文件:849-852` | **缺**。不是配置一下重试就能变成失败后继续 |
| 正式继续运行 | test_scope 只对 studio_eval 生效，production 总是全图；`backend/app/services/general_workflow_v2_service.py:2689-2717`。resume planner 只接受 studio_eval、同版本和同 hash；`backend/app/services/general_workflow_v2_studio_projection.py:599-630`。只读取无 iteration_index 的节点；`同文件:650-686`。resume 输出只捕获 Studio 顶层成功节点；`backend/app/services/general_workflow_v2_runtime.py:799-800,1295-1297` | 有 **Studio 顶层步骤恢复**；没有正式批量逐项恢复。不能扩开 studio_eval 开关冒充生产恢复 |
| 50 项限制 | 硬上限为 50；`backend/app/services/general_workflow_v2_registry.py:101-109`；执行时超过就拒绝；`backend/app/services/general_workflow_v2_executors.py:1791-1797`。还存在 500 节点执行估算；`backend/app/services/general_workflow_v2_service.py:2084` | 本期保留 50。将来提高需同时检查估算、时间、保存/UI，不能只改常数 |
| 时间预算 | 整次运行 600 秒，skill 槽标称 300 秒，iteration 槽也只有整次预算；`backend/app/services/general_workflow_v2_registry.py:109`；`backend/app/services/general_workflow_v2_runtime.py:72-85,326-329,1009-1011,1264` | **50 份串行的实际阻断**。骨架的每份 1–2 分钟是待测估计；按这个估计一批需 50–100 分钟，超过 10 分钟 |
| 超时后的真实性 | 顶层 future 超时后会 abandon，不保证工作线程已退出；`backend/app/services/general_workflow_v2_runtime.py:975-989`。iteration body 的顺序分支直接调用 `_run_node_slot`，没有每个 skill 独立的 future deadline；`同文件:916-925` | 300 秒配置不能当作串行 body 子运行已被强制停止的证明。继续前必须核对实际子终态，避免重跑仍在执行的子项 |
| 父运行零模型调用 | 只有图中的原生 llm 节点触发父模型选择；无 llm 返回 used=false；`backend/app/services/general_workflow_v2_service.py:3066-3103` | 固定组合只做 iteration/skill/确定性输出，可以做到父调用零；必须用 audit 验收 |

### 2.1 单份启动、冻结与保存的真实 seam

- 单份输入先 `parse_input`：严格 `EncounterInput`、声明匹配、禁止用上传病历替代、按真实 user 查权限和可读版本；资源与文本分开。依据：`backend/app/services/patient_record_skill_input.py:26-74`；形状为 `{encounter_id, version_id}`，禁止额外键，`backend/app/schemas/skill_runs.py:8-12`。
- 异步入口把 general_input 保存进 inputs_json，在同一事务插入 general_run 并 `bind_run`，提交后才派任务；`backend/app/services/general_task_service.py:834-854,974-1026,1038-1059`。stream 入口也先 parse、保存原始资源、同事务绑定；`backend/app/services/skill_run_service.py:594-602,750-803`。
- `bind_run` 冻结用户、就诊/版本、document/file/hash、parse_run、revision、page_manifest、结构目录和 generation；`backend/app/services/patient_record_run_context.py:45-60`。执行开始会重新检查当前权限、active、同就诊族和冻结内容，变化就拒绝，**不会换成最新上传**；`同文件:31-42,63-85`。
- version snapshot 包含材料计划和 encounter 执行内容指纹，但刻意不是完整内部执行配置副本；`backend/app/services/general_task_service.py:398-431`。执行从 binding 开始，再从 inputs/snapshot 取材料输入和冻结计划；缺 required encounter binding 就拒绝；`同文件:4966-4988`。新批量调用必须保持此路径。
- 材料 runtime 每次调用新建 RunBudget、DeliverySet，prepare 后只激活实际交付内容，并通过宿主报告 gate；`backend/app/services/material_blocks/runtime.py:160-194,265-274,333-342,428-436`。不改这份检查逻辑。
- 单份 canonical report 写 `general_runs.output_object_json`；同步保存见 `backend/app/services/general_task_service.py:2098-2132`，stream 保存见 `backend/app/services/skill_run_service.py:1203-1248`。病历“分析结果”由 binding join general_runs 查询，已有子报告链接；`backend/app/api/v1/patient_records.py:345-379`；`frontend/src/components/patient-records/RecordRunSection.tsx:75-82`。

## 3. 两条方案比较与推荐

### A. 固定 workflow V2 组合，由 skill 运行页发起

组合为：`start_input(list<encounter>, focus_scope) → iteration(max_concurrency=1, body=skill) → output`。汇总由宿主从逐项账本计算，**不增加 llm 汇总节点，也不在父图预取材料**。父输出是报告索引/计数，不是可传给另一就诊的医学证据。

用户仍看到“批量检查”，不必画 workflow。正式入口使用已保存、验证过的批量 workflow 包装版本；包装版本的 manifest 绑定当前选择的精确单份 skill 版本。需要先建立/验证这份包装资产；本轮未查询部署库，不能宣称库存中已有可用包装版本。复用现有保存/编译和发布 proof，不新增自动发布机制：`backend/app/services/general_workflow_v2_service.py:2461-2493,3417-3482`。单份 skill 换版本时需验证对应包装，不能在已发布父版本里悄悄改 child。初版限定骨架中的 check_one_record 类输入合同，不做任意 skill 的自动包装工厂。

**拟改文件范围**（测试在第 8 节；新文件名为建议名）：

| 文件 | 改动目的 |
|---|---|
| `backend/app/services/general_workflow_v2_registry.py` | encounter/list 类型、skill 精确版本 pin、批量 iteration 的明确失败策略；保留老图默认遇错停 |
| `backend/app/services/general_workflow_v2_service.py` | 类型/输入/子 schema 校验、精确依赖解析/指纹；固定组合资格校验和批量包装编译/发布检查 |
| `backend/app/services/patient_record_skill_input.py` | 在严格识别 V2 输入合同后分流 encounter/list；普通单份仍只允许一个 encounter，不让任意嵌套资源绕过授权 |
| `backend/app/services/general_workflow_v2_executors.py` | 对象不字符串化；调用共享子启动 seam；批量返回轻量 child_run_id/计数索引，不 remint 病历引用 |
| `backend/app/services/general_workflow_v2_runtime.py` | 逐项账本、处理完一项即提交、失败继续、按账本继续；批量专用有界时间和子项终态协调 |
| 新 `backend/app/services/general_workflow_v2_iteration_store.py`、`backend/app/core/database_pg.py` | 一张逐项记录表及既有建表/升级路径；不保存原始病历/整份报告副本 |
| 新 `backend/app/services/batch_check_service.py` | 薄业务入口：找到匹配包装版本、验资格、创建/继续 V2 父运行、投影汇总；**不拥有第二套循环/调度器** |
| `backend/app/services/general_task_service.py`、`skill_run_service.py`，可新增局部 `encounter_skill_run_launch.py` | 从两条单份入口提取相同的 parse/冻结/绑定/创建 seam，供 V2 子调用使用；已创建子 run 执行时保留冻结输入，不走清空结果的重置路径 |
| `backend/app/schemas/skill_runs.py`、`backend/app/api/v1/skill_runs.py`、`backend/app/services/skill_run_router_service.py` | 批量 create/read/continue/export 合同和父详情投影；通用资源 parser 不误拦 V2 list 输入 |
| `backend/app/services/patient_record_run_access.py`、`object_access_policy.py` | 批量父结果读取重新检查各项病历权限；避免未绑定父 run 落入普通共享 ACL |
| 新 `backend/app/services/batch_check_export_service.py` | 由同一汇总投影生成 Excel |
| 前端 | 见第 6 节；Studio 只做必要类型/合同显示，完整自由编辑器 Later |

**风险与保证**：

1. 改动 V2 面比 B 大，但直接落实 G/N-2。新失败策略与恢复只用于经宿主识别的固定批量组合；旧图仍按原合同执行。不得让客户端随便提交“我是批量”绕过预算/发布。
2. 每个有效子 run 在批次创建时就由共享 seam 绑定自己的病历快照；父 run 不建立单例 encounter binding，不缓存任何 A 例 delivery/registry 到 B。无权限项只保存安全错误，不执行检查。详见第 4 节。
3. child 精确 ID、内容 hash、关注范围与病历 context 随批次冻结；继续不能解析成最新版本。既有内容 hash 可复用 `patient_record_publish_service.version_fingerprint`，包含专业内容、配置和 bundle 字节，排除发布状态；`backend/app/services/patient_record_publish_service.py:17-49`。
4. 当前 child KB grounding 会要求父 skill 也绑定同一文档再 remint；`backend/app/services/general_workflow_runtime.py:191-253`。对批量**报告索引路径**不套这条父知识汇总：医学引用留在子报告，父仅核对 child 身份/结果，返回 `refs=空`。旧普通 skill 节点的 remint 行为保留，不能为此扩展全局证据规则。
5. 包装发布证明、输入 parser 和父输出保存都是必需接线，不能只修改 executor。V2 包装如何发布需在实施前查真实库存、按第 9 节确认；不把未验收样板升级成 accepted。

### B. skill 运行页上的独立批量运行服务

批量 service 自己保存批次和逐项记录、串行调单份 skill，再聚合；不通过 V2 iteration。

**拟改文件**：新 `batch_check_service.py`（这里还拥有循环/恢复），新 `batch_check_store.py`、`batch_check_export_service.py`；`database_pg.py`；共享 `encounter_skill_run_launch.py` 与 `general_task_service.py`/`skill_run_service.py`；`schemas/skill_runs.py`、`api/v1/skill_runs.py`、`skill_run_router_service.py`；`patient_record_run_access.py`/`object_access_policy.py`；第 6 节业务 UI。无需修改 V2 类型、依赖解析、iteration runtime、Studio 编辑器或创建 workflow 包装资产。

**同样必须做**：逐子绑定、skill 内容指纹/病历版本冻结、每项立即保存、单执行者/幂等、ACL、真实终态恢复。它也不能直接调用当前 `run_skill_sync` 并把 encounter 放进 options；当前函数没有结构化资源参数，且重用 run_id 会清空结果和 trace；`backend/app/services/general_task_service.py:1377-1398,1616-1651`。

**保证方式**：与 A 共用第 4 节的子启动 seam；批次 ledger 保存原始冻结身份；每次新失败重试创建新的子 attempt；父不生成医学 refs；只从已保存子报告投影汇总。不能因为跳过 V2，就跳过 ACL 或冻结。

**风险**：单场景交付接线较少，但新增第二个批量循环和恢复 owner；未来 V2 批量仍需要再实现一次。直接与 N-2 已拍板方向不一致，选择 B 需要用户明确改变这一取舍。数据库中已有 general_runs 的 parent_run_id 可链接子项，但无法仅靠它表示业务项与重试历史；`backend/app/core/database_pg.py:3241-3294`。

### 推荐

**选 A：skill 页的业务按钮 + 固定 V2 组合，V2 是唯一批量执行 owner。** B 是单场景接线更少的路径；A 的理由是已确认的 N-2 和 G 都要求补 workflow 迭代，这些缺口正是本轮验收要求，不是未来平台化愿望。A 不同时交付自由画图或新材料节点。若产品改为“只要最快交付单页批量功能”，应明确重决策后选 B，不能表面称 workflow、实际另写循环。

## 4. 父子权限、冻结、引用隔离与逐项持久化

以下是两方案都必须满足、推荐 A 的具体接线合同。

### 4.1 身份与权限

- 创建 actor 来自登录用户，客户端仅给 skill/version、`[{encounter_id, version_id}]`、关注范围。不得接受 user_id、is_admin、context、source_refs 或“已授权”标记作为授权。现有病历权限按实时 users + uploader/admin，**不是科室共享**；`backend/app/services/patient_record_run_context.py:17-42`；`backend/app/services/patient_record_access.py:16-44`。
- 全局请求错误（空批次、超过 50、重复就诊、skill 无资格/无权限）在派发前拒绝。就诊项错误（无权限/不可读/版本作废/内容变化）逐项标失败并给安全原因，其余继续；无权项不返回患者名称或原文。固定资源形状校验复用 `EncounterInput`；不把“无权患者信息”写进汇总缓存。
- 批次按发起人私有；read/continue/export 先查父 owner/admin，再逐项检查当前病历 ACL。建议含任何已失权病历时拒绝整份含病历详情的父汇总/Excel；仍可给发起人不含患者信息的批次状态。子报告继续走现有 binding ACL，不能从父 run 绕过去。已有 bound_run 读取先查病历/附件权限，不回退到普通 run ACL；`backend/app/services/patient_record_run_access.py:8-45`。普通未绑定父 run 的列表目前可走一般对象 ACL，且顶层列表隐藏子 run；`backend/app/services/skill_run_router_service.py:986-1001`，这是批量父路径必须增加的局部分支。

### 4.2 冻结时机

1. 创建批次时冻结单份 skill 精确版本、执行内容 hash、包装 workflow 版本/definition/dependency hash、关注范围与有序就诊清单。资格校验采用现有公共运行 policy；正式版本必须当时可运行。后续新发布版本不能改变本批输入。
2. 每个有效项创建 queued 子 general_run，并在同一事务 `bind_run`；所有有效项在批次被允许执行前完成冻结。只记两个 ID、等排到该项才绑定，会让等待期间的 parse/generation 漂移混进同一批；不可用。
3. 子开始/继续时重新读真实 actor、验证已存 binding 和冻结指纹；权限撤销、作废、重解析变化导致该项失败，不能自动换版本。现有 revalidation 已冻结目录/generation；`backend/app/services/patient_record_run_context.py:63-85`。失败后重试也不能为同一业务项换病历；需要新上传版本时建新批次。
4. 共享 seam 只创建与冻结，不提前执行检查，也不提前准备材料。执行既有 queued 子时保留 inputs_json/material snapshot/context；当前 `run_skill_sync` 重用 ID 会重建快照并清空结果，因此需单独的内部“执行已冻结子 run”路径；`backend/app/services/general_task_service.py:1586-1593,1616-1651`。成功子绝不传进该重置路径。
5. 失败重试使用新 child_run_id，保存 attempt 关联；绑定快照来自宿主原账本/原子 binding，经实时校验后复制，不接收客户端 context。内容 hash 不同就拒绝。旧报告和错误历史保留。

### 4.3 一份报告一套引用

- 每份子运行拥有自己的 run_id、QA context、KB registry、DeliverySet 与预算，不复用父或前一子的对象。当前 run 材料预算/交付对象在每次 `run_record_agent` 初始化；`backend/app/services/material_blocks/runtime.py:160-182`。
- 病历 ref 查找限定 general_run_id 和 QA 消费者，核对 encounter/version/parse/document；`backend/app/services/patient_record_run_context.py:115-121`；`backend/app/services/patient_record_result_contract.py:86-118`。KB ref 必须来自该 run 的 registry/origin/channel；`同文件:125-134`。批量无需发明新引用 token。
- 父只保存每项报告 ID、状态和计数，不把病历引用 remint 为父 refs，也不把父 RuntimeValue.refs 注入下一项。现有 iteration 有 element_refs 及父 resolver；`backend/app/services/general_workflow_v2_executors.py:1800-1808`、`backend/app/services/general_workflow_v2_runtime.py:1039-1047,1110-1117`。新 encounter 输入只携资源 ID，批量报告索引输出不携医学 refs；用 A ref 填 B 报告必须被现有 gate 拒绝。

### 4.4 最小账本与中断恢复

**建议新增一张 V2 逐项表**，不是新通用任务平台：唯一业务项 `(parent_run_id, iteration_node_id, item_index)`；保存 encounter/version、当前 child_run_id、冻结快照/hash 的宿主关联、item 状态、attempt 历史、error_code/safe_reason、时间。批次级信息放父 `inputs_json`/version snapshot；完整报告只保留子 `general_runs.output_object_json`。现有表有这些输入/输出/parent 字段，但 encounter binding 一 run 一记录，不能让一个父绑定 50 例；`backend/app/core/database_pg.py:3241-3286,3974-3981`。

执行顺序：领取本批执行权 → 查已有子终态 → 运行一个 pending 项 → 子结果已提交 → ledger 项状态提交 → 再取下一项。DB 保存失败属于批次控制故障，停止派下一项；不能只 warning 后继续。子成功但 ledger 未提交就崩溃时，恢复通过持久化 child_run_id 读取子成功结果补账，**不重跑模型**。

父 batch 状态与子检查结果分开：底层父 run `success` 只表示本批调度/保存/汇总正常结束；汇总必须显式 `all_succeeded` 或 `completed_with_failures`，并显示成功/失败/未执行计数。父控制故障是 failed，用户停止是 cancelled；部分检查报告单独显示 analysis_completion、证据和台账状态。现有 general terminal mapper 只有 success/failed/cancelled，不直接加 partial 到所有 run 生命周期；`backend/app/services/general_task_service.py:221-234`。

“继续”由后端原账本发起：锁住父批次，阻止双击/并发继续；跳过成功子（含合法保存的 partial 报告），处理未执行/可重试失败项。不能凭客户端 success 数组跳项。running 子先核对真实终态；活着的继续等待，已成功补账；确认已终止的失败才创建新 attempt。取消转发可复用当前 child watchdog；`backend/app/services/general_workflow_v2_executors.py:1420-1468`。超时 abandon 不是子已停止；不能一边旧子仍跑、一边新 attempt 重跑同例。

**时间预算也必须在本期处理**：仅对宿主确认的固定串行批量组合，父与 iteration 的有限等待预算按冻结项数计算，例如 `N × 300 秒 + 600 秒控制余量`，最大 50；单份材料预算不变，普通 V2 仍 600 秒。300 秒是调度参考上限，实施时必须补顺序 body 的子超时/取消确认，不能只改配置。若子取消不能确认，批次标中断、等待核对后继续，不虚报该项已经停止。相关现状证据：第 2 节超时行。批量计时用宿主规则，不能接受用户自报无限 budget。

长批还要防现有 janitor 按 started_at 超 2h 就失败：`backend/app/services/general_task_service.py:491-526`。复用现有 heartbeat 字段/写入 helper（`backend/app/core/database_pg.py:3283`；`backend/app/services/general_run_lifecycle_service.py:374-412`），只在批量父路径判“仍活跃 + 有限批量截止时间”，保留其他任务策略。不是全局延长过期策略，不新增队列/服务。硬进程中断后由用户点继续恢复；自动无人值守重启恢复 Later。

## 5. 汇总与 Excel：后端确定性投影，复用什么

### 5.1 落点与列定义

汇总放在 `batch_check_service` 的只读投影，数据来自 ledger + 子 run 的 **已保存 canonical report**。父详情显示同一投影，Excel 用同一投影；不读临时模型文本，不重新做医学判断。V2 当前父 object 不保证落库：通用保存仅 ECL 或 host-validated encounter 报告写 output_object_json；`backend/app/services/general_task_service.py:1948,2098-2114`。实施应为批量增加明确的保存/详情分支，不能伪装成 patient_record_report_active。即使父摘要快照未写成，仍能由账本重建。

| 列 | 确定性来源/规则 |
|---|---|
| 就诊、病历版本 | 冻结项 encounter/version；可读时从病历展示服务取名称。失败/失权项不泄露患者详情 |
| 子报告链接 | child_run_id → `/skill-runs/{child_run_id}`；现有病历报告也是这条链接，`frontend/src/components/patient-records/RecordRunSection.tsx:75-82` |
| 问题数 | canonical `issues` 中 record_evidence_status 非 blocked 的数量，表示“问题提示数”，不能标“违规数”；blocked 单列，不当作 0 个问题 |
| 各类问题 | **当前没有 issue 分类字段**，见下一段；本期建议展示每个问题的 problem 文本及顺序编号，不由模型/关键词另行分类 |
| 未检查数 | 用药模式按 ledger 的 `verdict=not_checked`，兼顾历史 `ledger_missing_entries` 按 entry_id 去重；通用无用药台账模式填“不适用”，不填 0 |
| 完成程度 | analysis_completion、ledger_status、material_coverage.expected_complete；expected_complete=false 时显示“范围未全确定”，不能让有限计数冒充完整覆盖 |
| 状态 | item 执行状态 + safe failure 原因；report 的 record_evidence_status/basis_status/clinical_review_status 分开显示 |

以上报告合同证据：`backend/app/services/patient_record_result_contract.py:11-30,521-525,570-587`；预算/覆盖注解会补未检查项，可能 success 但 analysis_completion 为 partial/not_completed；`backend/app/services/material_blocks/runtime.py:124-155`。**因此成功 run 不等于检查全部完成；“继续”默认不会因 partial 自动重跑已成功项。**

各类问题的缺口：issues 现有字段是 problem/trigger/reasoning/recommendation、fact_ids、basis_refs，fact 的 dimension 属于事实维度；`backend/app/services/patient_record_result_contract.py:12-30`。不能把关联事实的 medication/diagnosis 当问题类别，也不能借用旧 PPI_RULE_GROUPS。若用户必须要“剂量/疗程/重复用药等分类计数”，需要明确词表、来源和多类别计数口径，并改变单份报告合同；这会触及骨架“不加新检查逻辑”，本期建议不做。第 7 节把这一选择留给用户。

总体计数：提交项数 = 成功项 + 失败项 + 未完成项；另列含问题提示的就诊数、问题提示总数、未检查条目数、partial/not_completed 报告数。不把失败项的缺失 report 数字当 0。未检查总数仅对有台账项相加，同时明确不适用份数/范围未定份数；没有已知分母就不出“检查覆盖率”。

### 5.2 导出库存结论

- 当前 `/skill-runs/{id}/export` 走 case/review 导出，要求 review_runs 成功且非 pending approval；`backend/app/api/v1/skill_runs.py:734-756`；`backend/app/services/skill_run_router_service.py:1679-1705`。不能直接用于本批 general 子报告/父汇总。
- `report_service.export_report` 服务的是 review detail、Markdown 和旧表格 PDF；没有 XLSX 分支；`backend/app/services/report_service.py:26-96`。`report_export_service` 引入 PPI 分组并使用固定 PPI 字段；`backend/app/services/report_export_service.py:5-15,123-177`。**不复用这个旧业务报告**。
- 现有前端 artifact 导出只覆盖 Word/打印等文本转换、Blob 下载；`frontend/src/lib/artifact-export.ts:129-167`。现有 openpyxl 使用位于 Excel 读取/导入/附件解析，如 `backend/app/services/data_table_service.py:186-195`、`backend/app/services/material_blocks/supplements.py:66-67`；不是批量报告导出 API。本次检查的服务/API 导出入口未找到通用 encounter 批量 XLSX writer，不能宣称已经有。
- **新增一个小型确定性 XLSX writer**，复用 openpyxl、现有 API 鉴权/响应和前端 downloadBlob；建议两张 sheet：“逐份汇总”“总体计数”。必要时把问题文本换行放同格；不做第三套临床明细报表。报告链接写相对路径/受控站点链接，无公开签名。文本按文本单元格写，公式字符不能成为可执行公式。
- export 每次重查父和病历 ACL，响应 `private, no-store`，仅当前授权结果；病历接口已有此缓存合同，`backend/app/api/v1/patient_records.py:35-42`。导出运行中的已保存项时明确标“尚未完成”并列出 pending，不能丢行。

## 6. 前端入口与文件范围

| 落点 | 当前证据 | 本期拟改 |
|---|---|---|
| `/skills/[skillId]/run` | route 传精确 version 和固定 encounter；`frontend/src/app/skills/[skillId]/run/page.tsx:12-20` | 保留单份入口，增加“批量检查”业务模式；固定单例链接仍默认单份 |
| `UnifiedSkillRunPage.tsx` | 单份 encounter 控件/提交；`:547,1055,2031-2093`；V2 现有输入渲染 `:1931-2012` | 对符合 check_one_record 输入合同且有可用包装的版本显示批量按钮，选择清单/关注范围后提交；未就绪给明确原因 |
| 新 `BatchEncounterSelector.tsx`，可共用 `EncounterSelector.tsx` 的数据层 | 当前 Selector 是单选，要求显式固定版本，分页加载；`frontend/src/components/skill-run/EncounterSelector.tsx:9-18,31-55,72-89` | 跨页多选，显示每项固定版本，默认建议可读版本但允许核对；同就诊重复/不可读禁选；服务端仍独立校验 |
| `/patient-records` 列表 | 当前状态/上传者列表与客户端文字筛选，没有批量选择；`frontend/src/app/(reviewer)/patient-records/page.tsx:49-62,124-170,174-186` | 就诊行勾选、选择已发布能力后进入同一批量准备表单；未确认归属的 version 行不可选；前端转交只传资源 ID，不传授权 |
| `/skill-runs/[runId]` | route 使用 SkillRunDetailPage；`:1-8`。详情/运行页共用 RunResultRenderer；`frontend/src/components/skill-run/SkillRunDetailPage.tsx:914`、`UnifiedSkillRunPage.tsx:1722` | 新 `BatchCheckSummary.tsx` 接父结果：逐份状态/失败原因/子报告链接、继续/Excel、总体计数；只按 host result kind 识别 |
| `frontend/src/lib/api.ts` | 当前 encounters 参数仅 status/uploader/limit/offset；`:3090-3093` | 新批量 create/read/continue/export 类型/函数；状态轮询复用现有逻辑 `:7319-7345` |
| V2 运行表单与必要 Studio 显示 | `workflow-v2-run-form.ts:16-41` 只接受六种旧输入类型 | 补 encounter/list 识别及固定组合类型显示；必要时修改 `WorkflowV2Fields.tsx`、`WorkflowV2Inspector.tsx`、`WorkflowV2IterationDialog.tsx`。不在本期交付任意 material 节点编辑器或创作业务卡片 |

病历详情的 `RecordRunSection.tsx` 已从 binding 查询到子报告，通常无需另加批量列表；实施后验证其直接可见。全局 run 列表已有隐藏子项条件（第 4.1 节），父详情列 child 链接即可，不为本期改全局信息架构。

## 7. 用户待拍板：代码使哪些选择便宜或昂贵

以下为建议，不代用户确认。已有 G/N/E 的决定不重开。

| 骨架问题 | 建议 | 便宜/昂贵与依据 |
|---|---|---|
| 1. 入口放哪里；是否同时 Studio | skill 运行页按钮 + 病历中心多选，后端 A；Studio 自由绘图 Later | 两个入口可共用选择器与父详情；现有 route/控件见第 6 节。现在同时做自由 Studio 需类型、输入映射、迭代编辑、恢复 UI 与发布验收，明显更贵；固定包装本身仍须现有验证/发布 proof |
| 2. 怎么选；科室/入院日期 | 先按现有可访问列表、姓名/号码搜索勾选；日期需确认可信字段；科室 Later | 当前 API 无科室/日期筛选，schema 没有稳定科室列；`backend/app/api/v1/patient_records.py:282-304`；`backend/app/core/database_pg.py:537-550`。入院日期有身份确认字段入口，`backend/app/api/v1/patient_records.py:597-618`，但列表只有 encounter_time，不能把 created_at 当入院日期。日期筛选需确定确认值与合并族规则；科室从事实抽取/多值定义到索引都更贵 |
| 3. 一批最多几份 | 50，不调大 | 与硬上限一致；50-item 与 500-node 上限见第 2 节。关键成本是父时间预算/持续保存，并非 list 长度。以后提高须另验 |
| 4. 同时几份 | 串行 1 | 配置本身便宜，已有 1–4；`backend/app/services/general_workflow_v2_registry.py:663-668`。可靠终态/失败/继续必须先做；并行会增加资源争用和中断时多项协调，不为缩短墙钟时间先放大验证 |
| 5. skill 必须发布吗；管理员草稿 | 正式只已发布；草稿批量试跑 Later，先用现有单份 Studio | V2 resolver 只选已发布子；`backend/app/services/general_workflow_v2_service.py:1010-1043`。管理员身份也不自动放行 draft 子；给 A 增加 draft 批量会改依赖解析/运行 purpose/证明边界。B 相对容易接 draft，但也须新批量 ACL/冻结，不是免费的 admin 开关 |
| 6. 汇总列和 Excel | 第 5 节基础列 + Excel；“各类问题”先改为问题提示明细，不做分类计数 | 问题数/未检查数可确定性投影，Excel writer 工作较小；分类需单份报告合同，当前没有类别。用户若坚持类别，先定义词表/来源并确认增加报告合同改动，再修本计划，不静默扩大实现 |

继续的默认语义建议一并在确认时说明：已成功（包括 partial/not_completed 的已保存合法报告）不重跑；继续处理未执行与失败项。要“补查 partial”属于新的运行请求，留 Later；否则会违反骨架的成功项不重跑。

## 8. 可独立验证的实现切片与测试计划

只写计划，本轮没有执行下列测试。建议按 A 顺序实施，每片先验自己的合同，再进入下一片；最终真实三样本是最后门槛。

| 切片 | 文件范围（相对仓库；新文件按第 3 节建议） | 独立验收 / 不做的后果 |
|---|---|---|
| S1 类型、精确版本与固定组合 | V2 registry/service、schemas/skill_runs；patient_record_skill_input 的 V2 资源分流；包装定义/受控资产，既有编译发布 seam | encounter/list 不被字符串化或当任意 object；pin 错误拒绝；正式只允许合格已发布包装/子版本；旧图 hash/合同回归。不做则组合不可编译/无法忠实选择版本 |
| S2 共用子启动与冻结 | general_task_service、skill_run_service、新 encounter_skill_run_launch；复用 run_context/access/publish fingerprint，不改报告算法 | PG 证明独立 general_run/binding 同事务、原始输入/计划保留；移植到 V2 的同份输入与单跑一致；无权限不调用 runtime；冻结内容变化拒绝。不做会漏 binding 或串输入 |
| S3 逐项账本、保存和失败继续 | database_pg、新 iteration_store、V2 runtime/executors、薄 batch_check_service | 3 项第 2 项失败，第 3 项仍运行；子一完成即可在新连接读报告/ledger；故障不吞；所有 50 行有状态。不做则中间成功不可可靠续用 |
| S4 正式继续、取消和长批预算 | V2 runtime、iteration_store、batch_check_service、general_task_service 的局部派发/过期、既有 lifecycle helper；API continue/cancel | 子成功/ledger 未写崩溃能补账；不重跑成功；双继续只一执行者；真实 running 不被重置；仅合格批量突破 600 秒，普通图不变；活跃长批不被 2h janitor 误杀。不做则骨架中断/50份验收失败 |
| S5 汇总/读取 ACL/Excel | batch_check_service、新 export service、schemas/API/router、patient_record_run_access/object_access_policy 的批量局部分支 | 无模型的同一投影；success/partial/failed/N/A 不混淆；ACL 撤销后详情与导出阻断；XLSX 行数/数字/链接/公式字符验证。不做则汇总可能漏项、误报零或泄露 |
| S6 业务 UI 与原复现验收 | 第 6 节文件、RunResultRenderer/新 BatchCheckSummary、新选择器；必要的 V2 类型展示；专项验收记录 | 两入口相同冻结清单；跨页选择/50上限/刷新复看/继续/子链接/Excel；真实 1/4/5 对照单份；只在事实与成本门槛通过后报告可用 |

### 8.1 离线合同测试（无 PG、模型、OCR或生产网络）

新增建议测试：`backend/tests/unit/test_batch_check_contract.py`、`test_general_workflow_v2_encounter_batch.py`、`test_batch_check_export.py`；补现有 `test_general_workflow_v2_registry.py`、`test_general_workflow_v2_runtime.py`、`test_general_workflow_v2_service.py`、`test_general_workflow_v2_test_scope.py`、`test_skill_run_encounter_contract.py` 的定向回归。前端新选择器/汇总 DOM tests，加现有 `UnifiedSkillRunPage.workflowV2.dom.test.tsx`、`PatientRecordRun.dom.test.tsx`。

预注册必须覆盖：

1. list<encounter> 只接受严格资源对象；缺 ID/伪 actor/未知 key/空批/重复就诊/51 项拒绝；50 项接受；相同就诊合并别名不制造重复检查。原有数值/file/list<file> 等输入仍正常。
2. 精确 child pin 冻结；新发布后旧批继续同版本；改内容/材料计划/bundle 导致 hash 不符拒绝；未发布、外部写、workflow 子 skill 拒绝；旧非批量失败策略不变。
3. 每子不同 context/delivery/registry/budget；A 病历 ref、A KB ref、A supplement ref 注入 B 都失败；父不预取、不调用模型、report 索引 refs 为空。
4. 第 2 项失败后第 3 项仍执行；已成功立即交给 store；任意 store commit 失败停止派发；整体分母包含 failed/pending。新父输出分支不破坏普通 general/ECL/encounter 保存。
5. 恢复故障点：子创建前、binding 事务中、模型调用中、子成功后 ledger 前、ledger 后父 summary 前。child 成功后恢复模型调用计数不增加；双继续、取消竞争、迟到结果不覆盖别的 attempt。
6. 注入时钟与假 child，模拟超过 600 秒及 50 项长批，无需真的等待；普通图仍拒绝超时；串行 body 的超时不能把未停止 child 宣称 terminal；2h 活跃/失活清理分支。
7. 汇总来自 canonical JSON：partial/not_completed、无台账 N/A、expected_complete=false、失败无报告、blocked issues、missing ledger 去重；Excel 和页面同数，不解析问题文字制造类别；恶意公式字符保持文本。

复用当前 runtime 的假 child/timeout 测试 seam，不调用真实服务；`backend/tests/unit/test_general_workflow_v2_runtime.py:1106-1113,1146-1166`。这是未来要运行的回归，不是本轮通过记录。

### 8.2 PG 合同测试：单独 `*_test` 库

新 `backend/tests/unit/test_batch_check_pg.py`：只能使用 loopback 的 `TEST_PG_DSN`、数据库名以 `_test` 结尾，连接前 fail closed；沿用 `backend/tests/support/test_env.py:38-49,119-135`。在测试库创建随机 schema，导入合成病历/skill/包装/回执；测试事务和新连接可见性；结束只清理该测试 schema。现有 fixture 提供这一模式；`backend/tests/unit/test_patient_record_api.py:36-65`。**不在主库跑 fixtures、建表、作废/转移权限或清理。**

测试重点：

- 创建父/逐项/子 binding 的事务原子性和唯一约束；每项 commit 后第二连接能读，进程模拟崩溃重开连接仍存在。
- 无权限/作废/解析锚点变化只影响该项；其他项完成；skill 更版不换 pin；演员降权、停用后拒绝执行/查看。旧历史报告作废标记与原有读取合同保持一致。
- 真实 PG 数据验证 A ref 不能被 B 消费；parent/child/item/attempt 对应关系完整，补账不重复 child；并发 continue 两连接只领取一次。
- 子 canonical report、parent summary、Excel、病历 attached runs 的链接/计数一致；不通过普通 parent ACL 泄露病例。
- 回归现有 S2/S3/材料保存合同：`test_patient_record_p2m1_pg.py`、`test_skill_run_patient_record_result.py`、`test_patient_record_material_blocks_pg.py`、`test_patient_record_attached_runs.py` 的相关用例。已有材料保存 PG 验证两条入口冻结计划与复看；`backend/tests/unit/test_patient_record_material_blocks_pg.py:59-92`。

### 8.3 真实验收：样本 1/4/5，小范围对照

**需后续获得实施/真实运行授权后才做；本轮禁止模型调用。** 不复用当前骨架的一句话当运行证据。确认 sample→encounter/version/hash/parse 锚点、单份 skill version/hash、包装 version/hash和当前权限，冻结脱敏清单。库存与 L7 资格仍需现场只读核对；本轮未验证。

每样本先取同冻结版本可比单跑记录；若没有对应版本基线，再各跑一次单份；随后同一批跑 1/4/5。对照采用门槛相同，不要求模型字面一致：事实真存在、页/原文定位正确、无跨病例引用、已交付条目台账覆盖/未检查标注相同标准、basis 来源可查、临床仍待药师审核。发现医学结论差异列出供药师判断，不声称临床准确率。

再做两组定向复现：

- **失败隔离**：在测试库或明确授权的临时验收复制版本中让第 2 项无权限/作废；第 1/3 项各有已保存合法报告，第 2 项安全错误可见，总体计数为 3。不为验收作废真实主病历。真实样本运行中的拒绝可用选错不匹配版本等不写病历的输入负例补充，但不代替 PG 权限变更测试。
- **继续**：第一项提交后暂停/中断批量执行（优先测试进程，不重启全本地服务），再继续；第一项 child ID、报告 hash、model audit 数不变；其余项完成。另验证“子成功、ledger未写”的故障点和仍 running 子等待规则。

成本核对：从每子 host trace `material_run_budget`、模型审计与 duration 取调用数、输入/输出 token、耗时；材料 trace 最后记录预算，`backend/app/services/material_blocks/runtime.py:433-436`。父独立审计调用数必须 **0**，父没有 material_prefetch。预先建议：子材料调用/预算上限与同版单跑相同；批量总调用数等于各子调用数之和；差异逐份说明，不因某份失败自动加重试；token 或耗时比单跑高 20% 以上先诊断，20% 为建议验收阈值，待确认。只做本三例和定向故障，不扩成大 benchmark。

## 9. 骨架与代码不符之处

| 骨架说法/隐含前提 | 本次代码核实后的修正 |
|---|---|
| “迭代要补立即保存”容易理解成现在完全不保存 | 子 general_runs 已独立保存，父已有节点 checkpoint；缺业务项账本与可靠恢复。见第 2 节保存行，不能重写报告存储 |
| “调用选定 skill 版本”像已有节点接口 | 节点只配置 skill_id，resolver 取最新发布版本再冻结；需要显式 pin。见 `backend/app/services/general_workflow_v2_registry.py:539-542`、`general_workflow_v2_service.py:1010-1024` |
| “一组就诊 → iteration → skill”像直接可用 | 两种 V2 encounter 类型缺，child 输入字符串化且同步 seam 不绑定。线 1 §7 原文也已说明尚需实施；设计文档 `:362-366`，代码见第 2 节 |
| 有每项失败状态，可能以为已隔离 | 当前 failure 导致 break/整迭代失败，不交部分输出；`backend/app/services/general_workflow_v2_runtime.py:1063-1108` |
| “正式也能继续”可能沿用现有继续功能 | 已有的是 studio_eval 顶层步骤 resume，排除 iteration 子项；`backend/app/services/general_workflow_v2_studio_projection.py:609-622,650-686`。正式逐项恢复须新增，不能信任客户端 seed |
| “50 份串行，单份约 1–2 分钟”只需选并发数 | 当前父/iteration 总预算 600 秒；另有 2h janitor。即使不调大 50，时间/活跃过期处理也必需；证据见第 2、4 节 |
| “各类问题”有现成汇总数字 | issue 无类别，事实 dimension 不能顶替；`backend/app/services/patient_record_result_contract.py:12-30`。先明细；分类另确认单份合同 |
| 可以按科室/入院日期直接选病历 | 当前 API 无两种筛选、encounters 无科室列，created_at 不是入院日期；第 7 节证据。不要把用户部门字段当患者科室 |
| Excel 可直接复用现有报告导出 | 现有 export 是 review/旧 PPI Markdown/PDF；没有本场景 XLSX 路径；第 5.2 节。新小 writer，复用库和下载基础能力 |
| 管理员能在 V2 批量试跑未发布版本 | 当前 V2 resolver 也要求 published child；`backend/app/services/general_workflow_v2_service.py:1010-1043`。建议草稿批量 Later，单份 Studio 保留 |
| “L7 已验证”意味着当前模板可正式提供 | 当前 `CHECK_ONE_RECORD_STATUS='trial'`，catalog 标 acceptance pending，普通创建选择被 gate；`backend/app/services/material_blocks/templates.py:6-9,51-59,94-100`。本基线 docs 的 L5/L6 报告仍说未做 L7（`tasks/platform-capability/prompts/line1-impl-L5.report.md:1,38`；`line1-impl-L6.report.md:37-39`）。代码已有两步指引 `templates.py:11-16`，但本轮未读运行库，**L7 已完成状态 unverified**；实施前查真实证据，既不否定用户外部验证，也不自动改 accepted |

**计划状态：READY（代码核实与接线计划），不是批量功能 READY。** 实现待用户确认本计划和第 7 节取舍；本轮没有进入任何代码/数据库/模型执行。若需建立包装 workflow 资产，实施前按 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md:20-27,64-75` 查实时能力与库存、确认接线，不根据这份静态计划猜资产已存在。
