# 能力运行与结果页改造：实施方案 v2

日期：2026-10-26　状态：v2（已按 Codex 只读核实修改，待用户确认），未开工
- v1 → Codex 核实报告：`codex-verify-v1.md`（HEAD 9d27c62f6，NEEDS PLAN CHANGES，无 P0，9 条 P1）。Claude 已亲自核对关键锚点并补跑 Codex 沙箱里跑不了的 SQL（结果见 §1.2）。
- 设计图（用户 10-26 已确认）：https://claude.ai/artifact/WqFoSFLAoVd6V9DshqFfpa ；源文件 `mockup/*.dc.html`
- 基线：main 9d27c62f6

## 0. 一句话

一个能力一张卡、一个“运行”；跑一份还是很多份是运行时的选择，平台自动套的批量壳不让用户看见。运行页只剩“选材料 → 开始运行”，点完跳结果页；结果页写清是哪个能力、什么状态、用了多久，能导出 Excel；执行过程用大白话写清做了什么，跑完不再转圈。

## 1. 现状（已核对）

### 1.1 根因

| # | 用户看到的 | 根因 | 锚点 |
|---|---|---|---|
| 1 | “创建能力”多余 | 与“进入创作中心”功能重叠（/skill-studio/create 与 /skill-studio） | CapabilityLibraryPage.tsx:427-428 |
| 2/5 | 技能和“·批量”是两张卡；批量改不了 | 批量壳按普通流程上架；病历壳入口 `list<encounter>` 判为只读 | capability_library_service.py:268-347 |
| 2/5 | 病历批量要额外步骤 | 病历技能发布后**已自动生成壳草稿**，但壳发布要求管理员试跑（skill_service.py:3209-3215、general_workflow_v2_service.py:3656-3723）；表格壳已有“跟随单份自动发布”例外（同文件 :3614-3653），病历没有 | authoring_record_batch_service.py:5-53；skills.py:3384-3389 |
| 2 | 技能运行跳对话 | 无病历输入、非 case 的技能默认 chat；前端 helper 也会按 launch_contract 回退 chat | skill_service.py:793-807；skill-launch.ts:15-38 |
| 3 | 运行页技术化；离开就找不到 | 配置原样上屏；普通提交只写页面状态、内嵌结果，不跳转 | UnifiedSkillRunPage.tsx:1862,1868,1927,2115,1206,1692-1749 |
| 4a | 结果页不知是哪个能力 | 标题写死；接口缺能力名/运行人/对象名；批量父 skill_id 是壳 | SkillRunDetailPage.tsx:90-103；batch_check_service.py:683-685 |
| 4b | 结果格式乱 | 覆盖说明 / notes / 待人工在 AuthorResult 多处重复；出处是字段级 | AuthorResult.tsx:132-173 |
| 4c | 不能导出 | 作者样子的 Excel 接口已有，单次页没按钮 | skill_runs.py:273-295 |
| 4d | 跑完还转圈 | 工具开始/结束分两行不配对；图标不看运行总状态 | RunExecutionLog.tsx:20-50 |
| 4e | 不知道调了什么 | 病历工具 display 返回 `title/summary`，消费方读 `display_title/display_summary`（键名错位）；病历工具参数只存参数名；/progress 不投影 tool/args；开始/结束无共享调用 ID | patient_record_tool_catalog.py:25-35；skill_run_router_service.py:1107-1180；deep_agent_tool_runtime_service.py:5647-5657,5938-5973 |

### 1.2 本机数据（Claude 10-26 实查）

- 已发布病历技能 3 个（围手术期 43a8eb7b、病历 PPI ae9587b5、糖皮质激素 382b0190），**都已有已发布的批量壳** → 本机不需要补建。两台测试机部署前用同一 SQL 查一次（codex-verify-v1.md §A4）。
- 走对话入口的已发布技能 8 个（不含 Default Agent 本身）：5 个表格点评技能（都有 table_batch_entry）+ 出院用药教育助手、验证-逐段 单段摘录、验证-逐段2 指南推荐意见整理表（单段文字输入）。没有一个是按多轮对话设计的；本机技能专属对话会话数为 0。改走运行页后失去的只有“跑完在同一对话里追问”。

## 2. 用户已定

- 10-26：单份和批量合成一个能力；对话页不再作为技能的运行入口（对话里自动选用技能照常）；界面先出设计图（已确认）。
- 10-26：“我的能力”保留“全部 / 技能 / 流程”标签，只隐藏平台自动生成的批量壳；作者自建流程照常显示、可编辑。
- 10-26：选很多份时运行页只显示汇总。
- 导出：逐份/逐行 → Excel；分节成文 → Word（沿用已有 .doc 下载）。

## 3. 用户 10-26 已按建议确认（两条）

1. **病历批量壳改为跟随单份自动发布。** 10-20 定的是“自动备草稿、管理员试跑再发布”。要做到“一个能力跑 1 份或多份”，壳必须在单份发布后就能用。建议照表格的先例做一个窄例外：只有图与平台固定模板完全一致、子技能是刚发布的那个精确版本、没有外部写入时才自动发布；其它情况仍要管理员试跑。理由：壳里没有业务判断，业务内容的把关在单份技能发布时已做过。
2. **对话技能失去“跑完接着追问”。** 见 §1.2，影响面很小；如以后需要，Later 做“结果页上就这个结果提问”。

## 4. 范围

### Now
A 批量壳隐身 + 病历壳跟随发布　B 统一运行入口　C 新运行页 + 选病历弹窗 + 跳结果页　D 结果页　E 执行过程　F 多份结果页　G 退场

### Later
- 内容发布导入的病历技能，其病历批量壳不能随内容运输（需扩展内容发布的源资产收集、传输合同、依赖重绑与部署证明）——用户 10-26 要求上两机前提醒
- 结果页“就这个结果提问”（替代对话追问，若有人要）
- 运行页“已跑过的跳过”开关
- 病例工作台（/skills/{id}/case）同类改造；服务器生成 docx
- 测试机若有已发布病历技能缺壳：用补建脚本（本机不需要，先不写）

### Not needed
- 改批量执行内核、补查“成功但覆盖未完成”的结果
- 改结果样子或出处核对规则、出处拆到条目级（数据里没有条目级对应，硬拆会造假出处）
- 回填旧运行的查询词；JSON 索引；全局改 launch_contract；窄屏适配

## 5. 设计

### A. 批量壳隐身 + 病历壳跟随发布

- 新增唯一判断函数 `platform_batch_wrapper_child(conn, version) -> (child_skill_id, child_version_id) | None`：
  - 病历壳：复用 `fixed_batch_child`（batch_check_service.py:32-50，已校验冻结依赖与模板 hash）。
  - 表格壳：必须同时满足 子技能版本的 `table_batch_entry` 反向登记指向它 + `qualified_definition` + judge 节点子技能身份一致。**只“图里调用了某个 reviewer”不算**——作者自建、恰好调用同一技能的流程必须照常显示。
- 能力列表在计数/筛选/分页之前过滤掉壳；不删运行资格解析用的条目。技能卡带“处理什么”（病历 / 表格 / 文档 / 文字）。草稿壳不动。
- 病历壳跟随发布（待 §3-1 确认）：在 `authoring_record_batch_service` 生成草稿后，新增 `record_batch_follow_publish_source`（仿 general_workflow_v2_service.py:3614-3653），由正式发布服务重新校验后发布；`skill_service.py:3214` 的管理员限制对这个精确例外放行，其余不变。保留“单份先提交、壳另事务、失败可重试”（skills.py:3384-3421）；壳失败不撤销单份发布，发布结果里给提示。
- 内容发布（content_release）导入的病历技能：普通钩子主动跳过（authoring_record_batch_service.py:19-21）。本批做法：与表格一致，壳作为源资产随内容发布一起带过去（content_deployment_service.py:2310-2318 是表格的接线）；实施时先核实 general_skill_release_codec 能否运输 record_batch_entry，不能就补这一处。

### B. 统一运行入口

- 后端 `resolve_preferred_entry_shell`：除 case 外返回运行页；前端 `skill-launch.ts` 去掉 chat / general_run / launch_contract.mode=chat 回退。
- `default_agent_capability_service.py:55-64,82,147-154`：手工入口（product_entry / dedicated target）改为精确版本的运行页地址，保留 skill_version_id 和交接的 file_id；对话里 inline 自动选用不变。
- 表格技能（有 table_batch_entry）运行页显示“上传表格”，提交给表格壳（沿用 TableReviewPrepare 的上传、列对应、分组键、文件 hash 确认）。
- 文字类技能运行页第 1 步是文本框/上传文件（字段来自 input_schema）。Default Agent Chat 不进列表的运行入口。
- 删除：`app/skills/[skillId]/chat/page.tsx`、前端 `resolvePinnedSession`（api.ts:7179）、后端 `POST /chat/pinned-sessions/resolve`（chat.py:2472-2522）及其专属测试。**保留** pinned fresh/new 接口、`_stream_pinned_skill`、历史对话读取、patient_record_chat（被对话交接和病历问答使用）。
- 入口改动点（codex-verify-v1.md §B1 全表）：我的能力、技能详情、统一搜索、智能体详情、运行页内拼接的 chat 按钮、对话能力交接。

### C. 新运行页 + 选择病历弹窗

- UnifiedSkillRunPage 的技能/流程布局换成：页头 → 第 1 步（病历 / 表格 / 文字 / 文件 / 自建流程开始字段）→ 第 2 步开始运行。去掉运行页上的 overview、准备卡、DebugInfoPanel 调用、病历技能的通用输入框；页内嵌结果分支（:1692-1749）删除。
- 病历：选 1 份 → 单份技能；选多份 → 用 `available_wrapper` 找到的壳（用户无感）。运行页显示汇总（份数、就诊时间范围、医院、前 5 份、已跑过几份）。
- 病历中心多选入口（BatchRecordLaunch 的 sessionStorage batch_selection）和病历详情的 `?encounter_id=&record_version_id=` 迁到新页面的预选。
- 弹窗筛选落在 `GET /patient-records/encounters`（patient_records.py:313-344，保留 status/uploaded_by/scope/合并病历/active 判定）：
  - `q`（已有）、`location`（医院或来源，用合并后的确认值，:131-167）、`encounter_time_from/to`、`ready_only`（复用 default_run_ready 投影，:144-162）。
  - `skill_id + ran=yes|no` 与每行“这个能力最近一次”：复用 `/encounters/{id}/runs?latest=true`（:385-450）的口径——encounter_run_bindings 关联、合并病历、当前用户可见、只算正式运行、含批量子运行、不含试跑；批量取最近项，不逐行请求。失败/取消也算跑过，状态和结论分开返回。
  - `ids_only`：与列表同一套筛选、范围、readiness，返回 encounter_id+version_id 最多 300，并返回总匹配数 / 可选数 / 已返回数。
  - 索引：先用现有索引（database_pg.py:3402-3404,4114-4121）写查询，看执行计划再决定是否加。
- 点运行 → `router.push('/skill-runs/{run_id}')`。

### D. 结果页（单份）

- 接口补：能力显示名、实际版本号、运行人显示名、检查对象显示名（病历名+住院号 / 文件名）。批量父从冻结的 check_record/judge 子技能解析能力名和版本，同时保留壳身份。重试后 started_at 会变：页头写“本轮开始”。
- 页头按设计图④；按钮：导出 Excel（有作者样子）/ 导出 Word（分节成文，已有）/ 用这份材料再跑一次。标签页“结果 / 执行过程”。
- AuthorResult：result_completion、notes、待人工原因合成一个“需要你看一下的”框，**只做展示去重**：每类原因保留、逐问题人工名单保留、字段 unverified 和人工修改记录保留；导出用同一投影，页面和 Excel 含义一致。出处保持字段级，挪到字段标题旁。原始输出链接已有，调位置。
- 无作者样子的旧结果：只换页头。

### E. 执行过程

按层修，顺序不能反：
1. 修键名错位：病历工具 display 返回 `display_title/display_summary`（patient_record_tool_catalog.py:34-35），中文名用已有的 :134-145。
2. 开始/结束事件写入同一个调用 ID（deep_agent_tool_runtime_service.py:5647-5657,5938-5973）。
3. 病历工具参数白名单：`page_no`（正整数）、`keywords`（字符串列表，限项数和总长）；其它仍只存参数名，不存 source_ref、continuation、问题正文。只对绑定病历的单份运行生效——其可见范围已与病历权限一致（object_access_policy.py:97-112）。批量父不汇总子运行的查询词；要看就点进单份，按单份权限。
4. /progress 投影补 tool、安全参数、调用 ID、耗时。
5. 前端：同一调用合成一行；按阶段分组（准备材料 / 读原文 / 病历里查找 / 查指南 / 记录事实 / 整理结果），显示次数、页码/查询词、退回次数、用时；运行终态（成功/失败/取消）后不再转圈，没收到结束事件的调用显示“未确认完成”，不打勾。院内表格病历没有页码时写“读病历原文”，不编页码。旧运行无参数值，按无参数显示。

### F. 多份结果页

- 页头同 D；进度、按作者结论计数与筛选（复用 skill_result_view_service.py:262-274），逐份表补用时（:152-168 与 batch summary 的子运行查询补 started_at/ended_at/duration_ms）。
- 按钮改名“重跑失败的”：病历用 `/continue`，表格用 `/table-review/rerun-failed`；可点范围以服务端 retry_available/can_continue 为准。“待人工判断”“覆盖未完成”不是失败，不在重跑范围，页面单独计数说明。

### G. 退场（同批删除；共享的保留并写明原因）

| 删 | 保留（原因） |
|---|---|
| 运行页内嵌结果分支及其状态/轮询 | RunResultRenderer（详情页、试跑在用） |
| 运行页的 overview / 准备卡 / DebugInfoPanel 调用；SkillOverviewPanel（仅运行页用，删前再查 adapter 引用） | DebugInfoPanel 文件（general-tasks 页在用） |
| BatchEncounterSelector、BatchCheckLauncher（新弹窗+统一运行替代后） | EncounterSelector（创作试跑 TrialCompare/TestRunner 在用） |
| /skills/[id]/chat 页、resolvePinnedSession、/chat/pinned-sessions/resolve | pinned fresh/new、历史对话、patient_record_chat |
| “创建能力”按钮 | — |
| RunExecutionLog 的逐事件渲染 | RunWorkbenchShell/RunExecutionLog 组件本身（详情页原位改） |
| AuthorResult 的重复提示布局 | 所有旧结果兼容分支 |

测试按 codex-verify-v1.md §B1、§G 改断言，不整文件删保护性测试。

## 6. 分批（每批一个 PR，Codex 实现、Claude 审+实测）

1. **后端**：A（壳识别、列表过滤、病历壳跟随发布、内容发布接线核实）、B 的后端入口与 dedicated target、C 的列表筛选与 ids_only、D 的详情字段与批量父能力解析、E 的 1–4、F 的子运行用时。约 12–18 个生产文件。
2. **运行页**：C 前端、B 前端（helper、各入口）、chat 页退场、病历中心多选/详情预选迁移。约 9–15 个。
3. **结果页**：D/E/F 前端 + 其余退场。约 9–14 个。

合并前跑全量测试（共用代码 + 前端）。

## 7. 完成条件（本机真实数据，浏览器以普通用户身份走一遍）

1. 我的能力：自动批量壳全部不显示；“绑定资料分段整理”显示且能编辑；一个创建按钮；作者自建、调用同一技能的表格流程仍显示（造一个测试草稿验证后删除）。
2. 普通成员发布一个病历技能新版本 → 壳自动跟随发布并能多份运行；改过模板的壳仍被拒；壳失败时单份发布不回退。
3. 糖皮质激素：选 1 份 → 单份结果页头信息齐全；选 3 份 → 多份结果页能点进每份；离开再回来在运行记录里能找到。病历中心多选进入、病历详情进入都能预选。
4. PPI 点评（表格逐张）：运行页上传 5 行 → 多份结果页；导出 Excel 一行一张、列 = 作者的项。
5. 出院用药教育助手在运行页跑完；能力卡、技能详情、搜索、智能体详情都不再进对话；对话里自动选用一条真实交接正常。
6. 执行过程（新运行）：跑完无转圈；写出读了第几页、查了什么词、查了指南什么；取消的运行没有转圈也没有假勾。
7. 弹窗：五个筛选各自生效；全部选上最多 300 且计数与列表一致；运行页只显示汇总。
8. 多份结果：一批里人为制造 1 份技术失败，“重跑失败的”后成功项 child_run_id 与结果不变。
9. 全量单测通过（已知基线失败另列）；前端 build 通过。

## 8. 部署与库变化

本机通过后另行上两机。写入：病历技能发布时会更新单份版本的 authoring_meta_json（登记壳）、新建壳的 skill/skill_version 行并切换其发布状态；不改旧运行数据。部署前在两机跑 §1.2 的缺壳 SQL，有缺口再定是否写补建脚本。
