# 2026-10-14 界面走查修复任务：阻塞交接

verdict：**BLOCKED**。本轮没有完成修复，没有修改生产代码。

目标是用户列出的 10 项桌面界面缺陷全部满足“当前界面复现 → 根因证据 → 最小修复 → 自动化回归 → 本机界面复核截图”。当前仅第 3 项取得了可靠的界面复现截图；不能把下面的代码观察当作全部问题已经复现、根因已经查清或修复已经验收。

## 当前状态与阻塞证据

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-uiwalk`；分支 `fix/ui-walkthrough-1014`。
- 当前 HEAD 与本地 `origin/main` 都是 `9064b3013196bc769b1c30e8dbf3db7a19c8b87c`。已读取根 AGENTS.md 的 Decision and Execution Standard、两个优先架构文档。
- 起始已有未跟踪目录 `.codex-out/`，未修改。
- 终端 Playwright 启动 Chrome 失败：Chrome 退出信号 `SIGABRT`，进程处理出现 `EPERM`。没有改动系统权限来绕过沙箱。
- 浏览器连接工具没有可用的 DOM 浏览器提供者；尝试现有浏览器和内置浏览器均不可用。
- 原生 Chrome 窗口可以操作。已通过窗口访问不存在的对话并截图，看到 `Failed to get session`。原生窗口有时只能返回 HTML 容器，稍后可以返回部分页面控件；不能据此声称所有浏览器操作都不可用。
- 用 STUDIO_USER / STUDIO_PASS 在内存中向本机 8000 登录成功；没有打印或保存变量内容或登录凭据。
- STUDIO 身份访问给定旧会话的会话、绑定、消息接口均返回 404。会话接口错误码为 `PATIENT_RECORD_CHAT_NOT_FOUND`；病历对话路由已注册。不能据此认定该会话已删除，也不能以此排除同类新会话复现。
- 浏览器目前自动使用的本机调试身份与 STUDIO 登录身份不同，已比较身份但没有输出身份值。原生浏览器工具没有接收到 STUDIO 登录变量，也没有允许读取这些变量的进程接口，无法直接、安全地把指定变量填入该窗口。
- 已异步请求提供可用的本机浏览器连接。目前未收到回复。继续所需条件：可从已具备 STUDIO 登录状态的本机浏览器完成走查，或提供允许 Playwright 启动且能继承现有登录环境变量的执行环境。不需要提供口令文本。
- 安装了本工作区前端依赖。3300 启动成功，连接现有后端；未停止或重启 3000/8000。3300 已关闭，并核实无监听。Next 自动添加的 `.next-dev-3300/types/**/*.ts` 已恢复，生产文件无 Git 差异。

## 逐条诊断与交接

下表的文件是诊断落点，**不是已改动文件**。每一项仍须先完成指定账号的当前界面复现，再决定修改。截图目录为 `tasks/platform-capability/ui-walkthrough-fixes-2026-10-14/`。

| 项 | 当前根因证据或待证假设 | 诊断文件 | 自动化状态 | 界面截图与未解决点 |
|---|---|---|---|---|
| 1 病历问题、回答不实时出现 | `send()` 在流完成后才刷新消息，发送中没有把问题加入列表；`refresh()` 找到 running 消息才设置进度，没有在完整历史不含 running 时显式清空进度。已有独立轮询，故尚不能认定这两处就是最终答案卡住的完整原因，必须捕获流终止、轮询结果和渲染顺序。 | `frontend/src/components/chat/PatientRecordChat.tsx`；`frontend/src/lib/patient-record-chat.ts`；`backend/app/api/v1/chat.py`；`backend/app/services/patient_record_qa_store.py` | 现有快照对话 DOM 3 个场景通过，未覆盖本问题的实时完成与竞态。 | 未取得所要求的新会话复现/复核截图。普通对话、其他绑定资料对话尚未复核。未修复。 |
| 2 时间、重复缺口、刷新提示、标题 | Answer 直接渲染 `uploaded_at` 和 `read_at`；后端按每条 retrieval trace 追加相同 gap，前端也未去重。prerun refresh 将非所有者和所有异常都折成无原因的 failed，实际失败分支尚未取得；来源存在不等于当前账号拥有重读授权或重读成功。绑定时标题固定为“病历 · 第 N 版”。 | `frontend/src/components/chat/PatientRecordAnswer.tsx`；`frontend/src/lib/patient-record-refresh.ts`；`backend/app/services/patient_record_sourceqa_service.py`；`backend/app/services/patient_record_prerun_refresh.py`；`backend/app/services/patient_record_chat.py` | 同上，仅现有基线；没有新增时间、去重、失败原因、无姓名标题回归。 | 第 3 项截图侧栏可以看到固定标题；其余未复现截图。全站时间排查尚未完成。未修复。 |
| 3 不存在/无权访问对话与英文错误 | 已复现英文错误。`getChatSession()` 将所有非 2xx 状态压成同一个英文 Error，丢失 403/404 区别；页面仅显示该字符串。后端已有 403/404 分支。api.ts 还直接抛出 clear messages、update session、delete session、clear sessions 的英文失败信息。 | `frontend/src/lib/api.ts`（8982、9078、9091、9103、9121 行附近）；`frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`；`backend/app/api/v1/chat.py` | 未新增 403/404 DOM/API 回归。TypeScript 基线通过。 | `03-before.png`：3000，不存在对话的英文错误。没有修复后截图；无权访问分支尚未界面复现。未修复。 |
| 4 发布中心空版本请求和技术文字 | `loadVersions(skillId)` 未防空；三处 Select 回调都会调用它。尚未捕获哪处初始 Select 事件产生空值和两次 404，不能把缺少防空检查等同完整根因。页面可见文字直接包含 Release Center、Version ID、rollback、Default Agent、Skill、published 等。 | `frontend/src/app/(admin)/releases/page.tsx`；`frontend/src/lib/api.ts` 的 `listSkillVersions()` | 未新增首次加载请求时机 DOM 回归。 | 无可靠复现/复核截图。未修复。 |
| 5 运行列表和详情 | 菜单无条件渲染“查看详情”，额外操作才按条件渲染；详情多处 Header 使用固定 `DEFAULT_BREADCRUMBS`；RunControls 只显示禁止原因，没有原对话入口。原对话标识应从现有运行详情/控制契约取得，不能猜测或从原因文字反推。 | `frontend/src/components/skill-run/SkillRunsBoardPage.tsx`；`frontend/src/components/skill-run/SkillRunDetailPage.tsx`；`frontend/src/components/skill-run/RunControls.tsx`；`backend/app/services/skill_run_control_service.py` | 现有 RunControls DOM 8 项通过，未覆盖新增原对话入口和来源面包屑。 | 无复现/复核截图。未修复。 |
| 6 资料库批量删除/移动/禁用态 | BatchFileActions 固定删除标题和删除按钮、无条件通用规则、根目录文案；没有检测目标与当前目录相同；禁用删除仍使用 destructive 样式。引用预检仅提供可见能力名称，未提供可点击所需 skill_id。后端查询所有 skill_versions 的随附文件，因此更换当前依据不一定解除旧版引用，需核实版本生命周期后再写实际建议。 | `frontend/src/components/library/BatchFileActions.tsx`；`frontend/src/lib/api.ts` 的 FileDeleteBlocker；`backend/app/services/library_file_service.py` 的引用预检和 FileDeleteReferenced | 现有批量移动/删除 DOM 12 个场景通过，仍包含“确认删除 0 个文件”的旧行为断言，不能视为新需求通过。 | 无复现/复核截图。未移动或删除真实文件。未修复。 |
| 7 搜索结果标题 | `ChatSessionListContent` 已切换显示 filteredSessions，但标题固定为“最近任务”。结果数的口径须与搜索实际返回/总数一致。 | `frontend/src/components/chat/ChatSessionSidebarNav.tsx` | 现有侧边栏测试脚本通过，尚未新增搜索标题/计数回归。 | 无复现/复核截图。未修复。 |
| 8 用药写法词库 | 页面把 h1 作为 Header children，而 Header 将 children 放在右侧操作区；没有 breadcrumbs。导入没有模板按钮；已有导出接口导出词库全部写法，空模板不能直接冒用整库导出，需选择保留既有表头/可选含义的最小方式。 | `frontend/src/app/(admin)/vocabulary/page.tsx`；`frontend/src/app/(admin)/vocabulary/VocabularyImportExport.tsx`；`frontend/src/components/layout/header.tsx`；`backend/app/services/vocabulary_io.py` | 未新增页面标题/面包屑和模板导入兼容回归。 | 无复现/复核截图。未修复。 |
| 9 流程分析建议、重复原文、编号 | AnnotationList 只排除 present/not_applicable，所以 unknown 也显示为“建议”并带忽略按钮；每条 annotation 独立渲染 quote，没有按原文分组。SectionFields 的 stepsSlot 分支绕开含编号的 CardHeader，因此步骤栏目丢失 04。需要以当前真实分析结果判断哪些未知项不可操作，保留可操作的 missing/ambiguous 建议。 | `frontend/src/components/skill-studio/authoring-v3/AnnotationList.tsx`；`frontend/src/components/skill-studio/authoring-v3/SectionFields.tsx` | 未新增 unknown 条目、同原文多建议、栏目编号 DOM 回归。 | 无复现/复核截图。没有调用分析模型或修改能力资产。未修复。 |
| 10 定时执行“技能”文案 | 页面多处直接写“技能”，包括筛选、表头、配置异常与下线提示。 | `frontend/src/app/(reviewer)/scheduled-tasks/page.tsx` | 未新增能力术语 DOM 回归。 | 无复现/复核截图。未修复；三种定时命名没有改动。 |

## 实际执行的检查

均为**未修复代码的基线检查**，不构成这 10 项的验收。

在 frontend 中执行：

```sh
npx --no-install tsc --noEmit --incremental false
./node_modules/.bin/tsx src/components/chat/PatientRecordSnapshotChat.dom.test.tsx
./node_modules/.bin/tsx src/components/skill-run/RunControls.dom.test.tsx
./node_modules/.bin/tsx src/components/library/FileTable.batchMoveDelete.dom.test.tsx
./node_modules/.bin/tsx src/components/chat/ChatSessionSidebarNav.test.tsx
```

- TypeScript：退出码 0。
- 病历快照对话：脚本报告 3 个场景通过，覆盖历史原文、院内数据更新阻止发送、刷新失败回退；没有覆盖实时流终止。
- RunControls：8 tests / 8 pass / 0 fail。
- 资料库批量操作：脚本报告 12 个场景通过；出现已有 AlertDialogOverlay ref 警告，未导致失败。
- 侧边栏：脚本报告通过，未报告可引用的总测试数，故不编造计数。
- 后端单测：未执行；尚未实施后端改动，也未获得需要验证的真实失败分支。
- 无失败负载测试需要复跑。
- `git diff --check` 通过；生产文件无 diff。

没有读取或打印 .env / .env.* / secrets/，没有输出 DSN、口令或 token；没有 Git 写操作、远程 ssh/scp、模型调用、执行链或读取预算改动。截图没有复制到工作区之外。没有新增患者姓名、证件号或含真实身份的测试夹具。

## 接续边界

现在需要解决指定账号的浏览器操作条件，继续原有 10 项目标。以上静态观察用于缩小复现范围，不授权直接跳过界面复现；尤其不能仅增加进度清空就宣布第 1 项根因闭环，也不能把刷新异常统一换一句文案就宣布第 2 项修复。

Later：回答版式、能力示例内容、定时命名统一仍由用户决定。

Not needed：模型路由、检查执行链、读取预算、手机适配、无关重构、提交和发布。


## 第二轮：接口复现与 DOM 修复（本轮最终结论）

verdict：**READY（代码与自动化验收完成，交给 Claude 做本机界面复核）**。

本节覆盖上轮的 BLOCKED、浏览器连接要求、截图要求，以及 Later 中的回答版式和定时命名待决定项。本轮完成第一部分 10 项和第二部分 2 项。没有启动浏览器，没有请求浏览器连接，没有启动 3300，没有停止或重启 3000/8000，没有 Git 写操作。HEAD 仍为 `9064b3013196bc769b1c30e8dbf3db7a19c8b87c`，分支仍为 `fix/ui-walkthrough-1014`。起始 `.codex-out/` 和既有截图未改动。

完成条件：发送立即显示问题；任一已授权终态响应可显示答案并结束进度；迟到事件不能重新打开运行态；其余已列缺陷有 DOM 或后端单测覆盖。界面截图由用户本轮指令取消，界面复核由 Claude 负责。

### 1. 病历问答的真实接口序列与根因

使用不带令牌请求，对应本机浏览器的 default 身份。旧会话 `d58d3298-a041-4028-8f37-65761a41992a` 的会话、绑定、历史接口均为 200，assistant 为 `partial`，有答案。没有用 STUDIO 身份查询 default 的会话。

完整采集见 [api-sequence.json](ui-walkthrough-fixes-2026-10-14/api-sequence.json)：161 条记录，仅保存事件类型、相对时间、运行/消息标识、进度标签、状态与是否有答案；没有保存临床正文、患者姓名或证件号。完整 session_id 见采集文件；下面仅列时序，不用病人信息识别。

| 前端依赖的请求或信号 | 观察结果 |
|---|---|
| 创建病历会话 → 绑定旧会话相同的就诊/版本 | 成功；绑定 revision=1 |
| 发送前 prerun-refresh | failed；版本 API 确认 default 不是原导入者（refresh-cause.json 同时确认 owner 字段存在且有值） |
| POST messages 的数据流 | 200，先返回 patient_record_progress，经过“读取本版病历”“生成回答中”“校验来源与准备发布” |
| GET patient-record/runs/{run_id}，每轮约 1.5 秒后再发下一轮 | 先 running；67.083 秒返回 partial，result 中已有 answer_body |
| 终态后 GET patient-record/messages | user、assistant 两条；assistant partial |
| 流上的 patient_record_result | 75.985 秒，partial，有 answer_body；比终态轮询迟约 8.9 秒 |
| 流上的 d: finish | 75.992 秒，finishReason=stop |
| EOF | 76.003 秒 |
| 最后一次历史读取 | 76.131 秒，user、assistant 两条，assistant partial |

根因不是回答未入库：`qa.accept()` 接受请求时成对写入用户消息与 assistant 占位，终态通过 UPDATE 写入答案，created_at 相近是正常行为。前端在 send 完成后才刷新历史，因此发送中看不到用户消息。流和轮询都直接写 progress，缺少终态优先规则；终态轮询后仍可能收到旧的 running 事件。流结束后的 refresh 仅在发现 running 时设置进度，历史已完成时没有清空。原 setInterval 还会在慢请求期间继续产生重叠轮询，延长竞态窗口。流处理等 EOF 才返回，未把 patient_record_result 当作可立即使用的终态。

修复：立即加入本地用户消息；按发送前消息 ID 与新历史对齐，重复提问也不会把旧问题当作新问题；刷新序号挡住旧响应。已授权流结果或终态轮询均可完成 send，直接展示其 result，停止进度并中止剩余传输；终态运行不再接受迟到 progress。轮询改为上一请求完成后再安排下一请求。刷新历史显式收敛进度，并保留已收敛的答案，不用 draft 或进度文本冒充结果。

`read_count` 在这次流中没有提供，原界面通过 `|| 0` 显示为“已读 0 段”。这不能证明模型没有读原文。本轮没有改读取预算、检查执行链或模型路由。

证据：`PatientRecordChat.live.dom.test.tsx` 回放两种终态先后关系，并覆盖终态已到但历史读取仍挂起、流尚无 EOF、迟到 running。原 HEAD 的组件在“你：合成问题”断言处失败，见 [baseline-live.log](ui-walkthrough-fixes-2026-10-14/baseline-live.log)；修复后通过。普通对话使用独立的 useChat/append 和 onFinish 机制，未共用这一缺陷组件；普通对话的即时消息、终态投影及资料问答来源测试均通过。

采集说明：第一次采集器未处理 running 状态的 result=null，已修正采集器后重新完整采集。本轮共新建 3 个走查会话（1 个空会话、2 次病历问答），没有删除它们，也没有重放同一个提问作为新的模型运行。

### 2. 逐项根因、改动与验收

文件均位于本工作区。完整改动清单见 [changed-files.json](ui-walkthrough-fixes-2026-10-14/changed-files.json)，下面列每项核心文件。

| 项 | 根因与最终行为 | 核心改动文件 | 自动化证据 | 未解决点 / 截图 |
|---|---|---|---|---|
| 1 病历问答不显示 | 发送不乐观显示、流/轮询竞态、refresh 不清进度；已按终态收敛并直接显示答案 | `frontend/src/components/chat/PatientRecordChat.tsx`、`frontend/src/lib/patient-record-chat.ts` | live DOM 两种真实终态顺序；PatientRecordChat、SnapshotChat、普通 Chat/Pi、SourceQaProgress、SourceQaSources | 自动化无遗留；Claude 界面复核待执行。截图取消 |
| 2 时间 / 重复缺口 / 刷新原因 / 会话标题 | 时间直接输出 ISO；按 trace 重复显示同一句；管理员查阅权不等于代原导入者重读权；固定标题不能区分病历。现显示本地分钟时间、按可见内容去重、返回 owner_required/source_unavailable 的安全原因、标题含就诊日期和就诊标识短码。既有默认标题通过列表投影补充，不改自定义标题、不批量改历史数据 | `PatientRecordAnswer.tsx`、`frontend/src/lib/local-time.ts`、`patient-record-refresh.ts`、`backend/app/services/patient_record_prerun_refresh.py`、`patient_record_chat.py`、`chat_service.py` | VerificationLayout、SnapshotChat；新后端 5 项中的标题/原因用例；原 prerun refresh 10 项 | 日期不含患者姓名；后台未载入本轮改动，见复核前提。截图取消 |
| 3 无效对话 / 英文错误 | getChatSession 丢掉 HTTP 区别，页面原样显示英文；其他四个对话写操作也直接抛英文。现保留状态/错误码/原始 detail，展示中文；403 说明无权，404 说明不存在或已删除，给任务入口。公共 API 错误显示统一中文，下载和功能设置的英文兜底也替换 | `frontend/src/lib/api.ts`、`frontend/src/components/chat/ChatLoadError.tsx`、`frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` | ui-walkthrough DOM：403/404、两入口、四个操作错误；实际不存在会话返回 404，见 api-negative-checks | 403/404 UI 由 DOM 模拟，未切换真实账号访问他人会话。截图取消 |
| 4 发布中心 | 三个受控 Select 注册/更新时可给空值，回调直接请求版本，缺少防空。现空值不改变选择、不请求版本；中文发布、版本、草稿、自动选用与校验提示 | `frontend/src/app/(admin)/releases/page.tsx` | ui-walkthrough DOM：空注册事件仅产生有效能力请求；原 HEAD 发出 3 次空 ID，见 baseline-releases.log；实际空路径接口为 404 | 不改变发布/回滚功能。截图取消 |
| 5 运行记录 | 更多菜单无条件显示；详情固定“我的能力”；禁止重跑却没有原上下文入口。现没有附加操作时隐藏菜单；按规范化 returnTo 显示面包屑；控制接口从运行 options_json 取原对话，并查当前账号可访问后返回链接 | `SkillRunsBoardPage.tsx`、`SkillRunDetailPage.tsx`、`RunControls.tsx`、`backend/app/services/skill_run_control_service.py`、`api.ts` | RunControls 9/9；Board 多角色与成功通用运行；Detail 既有 12 场景加 4 个来源面包屑；后端原对话 ACL 用例及 FrozenRerun 6 项 | 不从错误文本猜对话 ID，不放宽会话权限。截图取消 |
| 6 批量资料操作 | 删除标题/按钮/规则固定，预检缺可见能力 ID；后端所有版本引用会继续拦截，改当前绑定未必解除旧引用；移动不判同目录；禁用删除沿用红色。现全不可删只显示“所选文件不能删除”与“知道了”；仅显示所选实际原因，可见能力名称可点；旧版本引用明确需保留/管理员核查；同目录禁止确认、混合选择跳过已在目标的文件；禁用删除为普通禁用样式 | `BatchFileActions.tsx`、`FileDetailPanel.tsx`、`backend/app/services/library_file_service.py`、`api.ts` | 批量 DOM 13 场景，含可点击能力、零可删、同目录和禁用态；单文件删除 DOM；隔离 PG 引用/权限用例 | 未移动或删除真实资料；隐藏能力不返回名称/ID。截图取消 |
| 7 搜索标题 | 标题固定“最近任务”；现搜索时为“搜索结果（N）”，N 与当前实际结果条数一致 | `ChatSessionSidebarNav.tsx` | Sidebar DOM：搜索结果（1）与现有标题/消息搜索 | 仍遵守既有最多显示 50 条的范围。截图取消 |
| 8 用药写法词库 | 标题错误地放在 Header 的右操作区且无面包屑；导入缺模板。现正文标题+面包屑；复用导出写表头与可选含义的路径，template=true 生成空 Excel；说明用编号匹配频次/途径 | vocabulary `page.tsx`、`VocabularyImportExport.tsx`、`api.ts`、`backend/app/api/v1/vocabulary.py`、`backend/app/services/vocabulary_io.py` | ui-walkthrough DOM：标题、面包屑、下载请求；后端空表头与可选含义；VocabularyImportExport PG 9 项 | 模板参数需载入新后端；旧接口忽略未知参数时不会生成空模板。截图取消 |
| 9 流程分析 | unknown 被当建议，易产生无动作可做的建议；每条重复 quote；stepsSlot 绕过栏目编号。现 unknown 仅底部说明，不能显示“没发现问题”；missing/ambiguous 建议保留；同一位置的原文只展示一次；处理步骤补 04 | `AnnotationList.tsx`、`SectionFields.tsx` | UiWalkthroughAnalysis DOM；FormPage 87/87；WorkflowFormPage 52/52 | 不改分析模型、技能资产或示例内容。截图取消 |
| 10 定时页“技能” | 面向使用者直接写旧术语；全部改为“能力” | `frontend/src/app/(reviewer)/scheduled-tasks/page.tsx` | ui-walkthrough DOM：能力筛选、没有“技能” | 截图取消 |

全站原始时间排查另改：资料详情上传时间、资料身份核对日志、病历运行时间、病历版本选择项、发布中心、管理中心的就绪/离线交付/运行诊断与网关启动时间。原本已有格式化的病历版本面板/病历选择器保留。原始 ISO 仍保留在数据合同和 HTML dateTime 属性中。共享 localTime 用例及发布页 DOM 验证 `2026-10-08T17:26...+00:00` → `2026-10-09 01:26`。

### 3. 用户已拍板的回答版式与定时命名

**回答正文优先**：病历回答上方只有简短可信状态、版本与读取时间。正文和可点击引用在核验详情之前，来源仍在正文后。未完成范围、模型/调用信息、修订记录、整体与逐段审核意见进入默认折叠的“核验详情”。段末“未核实”标签默认折叠，点击展开或悬停可查原因，workset 等内部词与整体审核状态枚举转中文。无答案的失败仍直接显示失败原因，不把失败藏在详情里。没有修改 publication_outcome、哪些段被判未核实、原始审核数据、引用数据或后端回答合同。

相同的 PublicationNotice / SegmentPublicationNotice 展示用于普通资料问答的固定资料解释及组合资料结果。真实 DocumentGroundedAnswerCard / reviewedComposableAnswerBody DOM 验证正文在详情前、详情默认折叠可展开、段落理由保留、冲突段既有过滤不变、复制内容和来源契约不变。原先重复状态框合并为短状态。

核心文件：`PatientRecordAnswer.tsx`、`PublicationNotice.tsx`、`DocumentGroundedAnswer.tsx`。证据：VerificationLayout DOM、ControlledExcerptLiteralDisplay DOM、DocumentGroundedAnswer 35/35、PatientRecordAnswer 的 Markdown/历史/手写/5 种审核状态回归。

**统一“定时任务”**：共享产品入口注册表的导航/首页入口/搜索名称、定时页标题与面包屑、运行记录链接、按钮/空状态/提示统一命名。本页为“新建定时任务”，与新建对话区分；配置对话框使用“创建定时任务”。路由、接口与数据字段不变。核心文件：`product-capability-registry.json`、scheduled-tasks `page.tsx`、`TaskDialog.tsx`、`SkillRunsBoardPage.tsx`；相关文字测试已同步。

### 4. 实际执行的测试与证据

- 前端 **27 个测试脚本最终全部通过**，其中 DOM 与既有回归都包含；每个命令、退出码、耗时与日志路径见 [frontend-tests.json](ui-walkthrough-fixes-2026-10-14/frontend-tests.json)。不把脚本数冒充断言或用例数。
- 明确有计数的子套件：FormPage 87/87、WorkflowFormPage 52/52、DocumentGroundedAnswer 35/35、RunControls 9/9；批量资料 13 个场景；病历实时 2 种终态顺序。详情脚本输出既有 12 场景，新增 4 个 returnTo 断言另列，不改称“16 个独立场景”。
- TypeScript：`frontend/node_modules/.bin/tsc --noEmit --incremental false`，退出码 0；见 [typecheck.log](ui-walkthrough-fixes-2026-10-14/typecheck.log)（空文件表示无诊断）。
- 入口注册校验：`npm run test:route-ledger`，退出码 0，77 个物理页面 = 77 个追踪页面 = 77 个注册路由，见 [route-ledger.log](ui-walkthrough-fixes-2026-10-14/route-ledger.log)。
- 后端：`PYTHONPATH=backend YXDP2_TEST_MODE=1 PYTHONPYCACHEPREFIX=/tmp/uiwalk-pycache <主检出已有 Python> -m unittest tests.unit.test_ui_walkthrough_fixes tests.unit.test_his_prerun_refresh tests.unit.test_skill_run_controls tests.unit.test_vocabulary_import_export tests.unit.test_library_batch_move_delete_pg -v`，**48/48，通过**，见 [backend-tests.log](ui-walkthrough-fixes-2026-10-14/backend-tests.log)。测试引导强制隔离测试数据库、临时存储、私有 Redis、mock 模型并跳过配置文件读取。没有用应用数据库做测试数据修改。
- `git diff --check`：通过；没有 commit/push/merge/rebase/reset/checkout，没有更新 index。
- 初始失败是新增测试夹具字段/DOM 全局不足、旧版式断言、共享组件缺 React 导入，以及一条命令缺 tsx loader；修正对应原因后重跑相关脚本。最终没有未解决失败，也没有需要负载敏感单独复跑的失败。
- 本轮截图：**取消，无新增截图**。上轮已有的截图只保留，不作为本轮修复后证据。测试日志和匿名化事件采集替代截图。

可重跑测试脚本列表在 frontend-tests.json；运行这些命令须在 frontend 目录。新增单测只使用合成内容，不包含真实患者信息。未改手机布局。

### 5. 尚需 Claude 完成的范围与执行边界

Now 已完成：上述 10 项代码修复、两项已拍板展示修复、接口真实时序采集、对应 DOM/后端回归。

Later：Claude 按下面清单用浏览器复核，并自行提交。本轮的 READY 表示代码和自动化可交接，不声称已经完成浏览器验证、提交、部署或发布。

本机 8000/3000 仍运行主检出。本轮新增的刷新 reason、可见引用 skill_id、原对话 chat_session_id、模板参数尚未载入 8000。Claude 需要先按自己的提交/本机运行安排让后端载入本轮代码，才能做这些界面项的完整复核；仅另起 3300 连旧 8000 不能证明这些新字段/参数有效。3000 不需要停；3300 在本轮没有启动，结束时无监听。问答主时序修复和版式已通过离线 DOM 真实序列回放，后端新展示合同已通过单测与隔离 PG 验证。

Not needed：更改检查执行链、预算、模型路由、创建能力示例、基础设施、手机适配、远程操作或 Git 提交。

约束说明：未读取 `.env`、`.env.*` 或 secrets/，未输出真实口令、token 或运行连接串。首次完整读取优先文档和测试辅助模块时，终端带出了仓库文档/测试代码中的示例连接串，这是本轮输出约束的疏漏；后续读取已限缩。没有访问 MiniMax 端点或调用被禁模型。

### Claude 界面复核清单（桌面宽度）

前提：复核本工作区前端，可另起 3300 连接本机 8000；后端新增展示合同应先载入本轮代码。用完关闭自己启动的 3300，不停 3000。截图本轮不要求。病例选择与展示仍只留在本机，不将姓名/证件号写入报告或测试。

| 项 | 入口路径 | 操作步骤 | 期望看到什么 |
|---|---|---|---|
| 1 实时病历问答 | `/patient-records` → 已确认身份的院内病案 → 就这份病历提问 | 新开对话，发送原抗菌药问题；等待完成，不刷新；完成后再发一问；另试普通对话与绑定资料问答 | 点击发送马上出现自己的问题；完成马上出现答案；取消按钮和旧进度消失；可继续问；无需刷新 |
| 2 细节 | 同一病历问答与左侧列表 | 看短状态，展开核验详情；查看刷新提示；对另一病历新建会话；看资料详情和版本选择中的时间 | 时间为本地年月日时分；同一句未完成原因不重复；刷新提示说明原导入账号权限或来源暂不可读；标题含就诊日期/标识短码，不用姓名 |
| 3 错误页 | `/chat/00000000-0000-4000-8000-000000000000`；受限会话 | 打开不存在对话；普通成员尝试无权会话；点两个恢复入口 | 不存在/已删除与无权为不同中文说明；入口都能回任务界面或新建任务界面；不露 Failed to / Not Found |
| 4 发布中心 | `/releases` | 打开后观察网络与通知，再切换能力 | 初始不请求 `/skills//versions`，没有两条 Not Found；版本、草稿、校验、自动选用、回滚均为中文；切换和既有发布操作正常 |
| 5 运行记录 | `/skill-runs` → 通用成功运行；对话来源运行 | 查看更多操作；进入详情；检查禁止重跑的对话来源运行；从我的能力、任务、定时任务再进入 | 无额外操作时不显示更多菜单；可点“打开原对话”；面包屑跟实际来源走 |
| 6 批量资料 | `/library` | 全选无法删除的文件点删除；选引用文件看能力链接；移动到当前目录与我的文件夹；取消选择 | 全不可删只有“知道了”；仅相关理由，引用能力可打开，旧版本引用不承诺换当前依据就能删；同目录确认禁用并有原因；禁用删除不醒目红色 |
| 7 搜索 | 侧边栏任务搜索 | 输入一个有结果词，再清空 | 搜索结果（N）随结果显示；清空恢复最近任务 |
| 8 词库 | `/vocabulary` | 看标题/面包屑；导入词库 → 下载导入模板；打开文件并填写一行合成写法做预检 | 主标题与面包屑齐全；模板主表只有表头、可选含义页可复制编号；预检能识别同一表头；不导出整库充当空模板 |
| 9 流程分析 | 创建能力 → 流程模式 → AI 辅助分析 | 用已知会产生 unknown 的结构分析；同原文多建议；检查栏目 | unknown 只作底部限制说明，无忽略建议按钮，也不声称分析干净；同段原文只出现一次，多建议挂下面；01、02、03、04、05 连续 |
| 10 能力术语 | `/scheduled-tasks` | 查看筛选、表头、异常与下线提示 | 面向使用者的“技能”均变为“能力” |
| 第二部分 1 回答第一屏 | 病历问答；普通绑定资料的增强问答 | 看回答第一屏，点核验详情与段末未核实 | 正文和引用先见；顶部只有简短可信状态/版本/读取时间；详情默认收起可展开；段末小标记可查理由，来源在正文后 |
| 第二部分 2 定时命名 | 导航、首页常用入口、全局搜索、`/skill-runs`、`/scheduled-tasks` | 逐个进入；看标题、面包屑、创建按钮与空状态 | 统一“定时任务”；本页为“新建定时任务”，对话的新建任务保持原义 |
