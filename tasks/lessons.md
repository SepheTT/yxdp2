# Lessons Learned

## 2026-02-25: Code Review 修复 (PR-1 ~ PR-5 + Review Round)

### 枚举漂移 (F-02, F-03)

**问题**: 后端 LLM prompt 输出 canonical 枚举 (`issue`, `needs_plan`, `ok`, `insufficient`)，但前端类型和过滤逻辑仍使用 legacy 值 (`unreasonable`, `to_verify`, `reasonable`, `insufficient_info`)。`is_insufficient_only` 只检查 `"insufficient_info"`，漏掉了 `"insufficient"`。

**规则**:
- 枚举值变更时，**一次性**搜索全仓库所有引用点，包括 TypeScript 类型、过滤条件、条件渲染、mock 响应。
- 前端过滤相同枚举值的表达式 **必须提取为 helper/常量**，不要内联重复（如 `isIssueFinding`）。
- 后端做归一化映射（`_CANONICAL_TYPE`）后，**不要再双写 legacy key**——双写创造虚假兼容层，值永远相同，fallback 永远不触发。

### 状态机 errors vs warnings (F-01)

**问题**: 所有节点的可恢复降级都写入 `errors`，导致 `finalize_run` 中 `status = "failed"`，即使报告已成功生成。引入 `fatal` flag 后无任何节点设置 `fatal: True`，导致 `status = "failed"` 变成死代码。

**规则**:
- 引入新的 flag/字段时，**必须同时在所有相关写入点设置该 flag**，否则判断逻辑变成死代码。
- 可恢复降级（证据缺失降级为 insufficient、LLM 失败 fallback 到 legacy）写 `warnings`，不写 `errors`。
- `errors` 保留给真正的致命错误（会阻断报告产出的）。
- `error_text` 和 `warning_text` 各存各的，**不要交叉合并**——审计时语义清晰。

### 线程安全 (F-05)

**问题**: `MemoryProgressBackend.push_event` 从后台线程调用 `asyncio.Queue.put_nowait()`，但 `asyncio.Queue` 不是线程安全的。

**规则**:
- 跨线程操作 `asyncio` 对象时，**必须用 `loop.call_soon_threadsafe()`**。
- `subscribe()` 中缓存 `asyncio.get_running_loop()` 并与 queue 一起存储为元组。
- `finally` 清理中 `list.remove()` 要加 `try/except ValueError` 保护，防止并发清理导致异常。

### Fire-and-forget 异步任务 (F-05, I5)

**问题**: `loop.create_task(_enqueue())` 不等待完成，如果 ARQ 入队失败，异常被静默吞掉（`Task exception was never retrieved`），文档永远卡在 `index_status=queued`。

**规则**:
- `create_task` 的 fire-and-forget 用法 **必须加 `add_done_callback`** 记录异常。
- 更好的做法是用 `await` 或 FastAPI `BackgroundTasks`。

### Docker 环境变量 (F-07, I3)

**问题**: `NEXT_PUBLIC_API_BASE_URL: http://backend:8000` 使用 Docker 内部主机名，但 `NEXT_PUBLIC_*` 变量在 build 时被 bake 进客户端 JS bundle，浏览器无法解析 `backend`。

**规则**:
- `NEXT_PUBLIC_*` 变量的值必须是 **浏览器可达的地址**（`localhost` 或公网域名），不是容器内部主机名。
- Next.js SSR 的 server-side fetch 可以用内部地址，但 `NEXT_PUBLIC_*` 走的是客户端。

### N+1 查询 (F-09, F-10, L1)

**问题**: `get_review_detail` 对每个 finding 单独查 evidence；`list_skills` 对每个 skill 查两次 version。

**规则**:
- 批量查询用 `ANY(%s)` 传 list（psycopg 原生支持），不要用 `IN ({placeholders})` 字符串拼接——风格不一致且多余。
- 需要同时取"最新版本"和"最新已发布版本"时，用单个 CTE + 双 `ROW_NUMBER` 窗口函数，不要拆成两次查询。

### API 错误码 (F-12, I6)

**问题**: 不同端点对同一个 `ValueError` 分别映射到 400、404、422，语义不一致。

**规则**:
- 提取统一的 `_raise_for_value_error` helper，根据错误消息内容区分：`"not found"` → 404，其他 → 422。
- 未知异常 → 500 + `logger.exception()`，**不要把内部错误信息暴露给客户端**。

### retry 同步阻塞 (F-06)

**问题**: `retry_review` 调用同步的 `create_review`，整个工作流在请求线程中跑完才返回。

**规则**:
- retry 应该和首次创建走同一条路径（`create_review_with_progress`），立即返回 run_id，后台线程执行。

### Schema 迁移 (PR-2)

**问题**: 新增 `warning_text` 列后，`metadata.create_all()` 不会给已有表加列，导致 `UndefinedColumn` 错误。

**规则**:
- 在 `init_pg_tables()` 中加 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` 幂等迁移。
- 新列一定要在测试前跑迁移。

### 测试断言 (PR-2)

**问题**: 修复 `is_insufficient_only` 后，mock 模式下所有 findings 都是 `insufficient_info`，`final_outcome` 正确地从 `"normal"` 变为 `"insufficient_info"`，但旧测试断言 `== "normal"`。

**规则**:
- Bug 修复改变了正确行为时，**更新测试断言去匹配正确行为**，不要为了让测试通过而保留错误逻辑。
- 用 `assertIn` 覆盖多种合法值时要加注释说明原因。

---

## P3 待改进项（暂不动，记录备忘）

### 时间字段为 String (F-11)

**问题**: `review_runs`、`findings` 等表的 `created_at`、`started_at`、`ended_at` 全部用 `String` 类型存储 ISO 时间字符串，而非 `TIMESTAMPTZ`。导致无法用数据库原生时间函数做范围查询、排序依赖字符串字典序、时区处理全靠应用层。

**规则**:
- 新表一律用 `TIMESTAMPTZ`，不要用 String 存时间。
- 存量表分阶段迁移：先加 `_ts` 后缀新列（`TIMESTAMPTZ`），双写过渡，再删旧列。
- 迁移 SQL: `ALTER TABLE review_runs ADD COLUMN created_ts TIMESTAMPTZ; UPDATE review_runs SET created_ts = created_at::timestamptz;`
- 当前不阻塞功能，但会影响后续的时间范围过滤和统计性能。

### review_service.py 过大 (F-13)

**问题**: `review_service.py` 超过 1100 行，职责混杂：创建 review、构建 workflow state、医生报告生成、导出、列表查询、详情查询全在一个文件。

**规则**:
- 超过 500 行的 service 文件应考虑拆分。建议拆法：
  - `review_service.py` — 创建/重试/列表/详情（CRUD 核心）
  - `report_service.py` — `_build_doctor_report`、`_build_conclusion_text`、`_build_citation_summary`、导出逻辑
  - `review_helpers.py` — `_extract_medication_name`、`_finding_sort_key`、`_parse_reasoning_sections` 等纯函数
- 拆分时保持导入路径兼容，API 层不需要改。
- 当前不影响正确性，但增加 review 和维护成本。

### REST 风格不一致 (F-15)

**问题**: 部分接口不符合 REST 惯例：
- `POST /skills/{id}/compile` — 应为动作而非资源，但用了 POST + 名词
- `POST /skills/{id}/publish` — 同上
- `GET /skills` 返回 `ok(list)` 而非直接返回数组
- 所有响应都包裹在 `{"success": true, "data": ...}` 信封中，与标准 REST 不同

**规则**:
- 新接口遵循 REST：资源用名词复数 + HTTP 动词，动作用 `POST /resources/{id}/actions/{action}`。
- 旧接口保持兼容，不做破坏性变更。
- 信封格式 `{"success", "data", "error"}` 已是项目约定，保持一致即可，不必迁移到裸响应。

### 幂等 UPDATE 要贯穿全链（L-01, from chat-run-liveness review）

**问题**: 实施 chat-run-liveness 时，在 `mark_run_terminal` 里加了 `WHERE status = 'running'` 保证"第一个写入者赢"，但 service 层（`general_task_service.run_skill_sync` / `_run_task`）5 处终态 UPDATE **没有**这个 guard。结果：chat.py 写了 cancelled，worker 线程慢半拍写进来 `SET status = 'success'` 把 cancelled 覆盖了。审计态、UI 残响徽章、刷新行为全部失效。

**规则**:
- 一个 run 的 status 如果有**多条并发写入路径**（chat.py 取消 + service 层正常完成 + heartbeat 等），所有路径都必须带 `WHERE status = 'running'`（或等价 guard）。单点幂等不够。
- 写终态的 UPDATE 视为 transition 动作而不是 set-value 动作。
- 代码 review 时看到一个幂等 helper，立刻问"其它路径写同一列时也是幂等的吗？"

### Transport 断开 ≠ 用户取消（L-02, from chat-run-liveness review）

**问题**: FastAPI `request.is_disconnected()` 会因为 tab 关闭、页面跳转、proxy drop、网络抖动而触发。把这些当"用户 Stop"来标 `cancelled` 会污染审计和 UI。

**规则**:
- 用户意图（explicit intent）和 transport 事件（implicit event）必须用**不同的信号**区分。前者走独立 endpoint（/cancel）；后者只处理本地资源释放，不写业务态。
- "连接断了"的正确响应通常是 release server resources，不写状态，让 worker 自然结束 + heartbeat 兜底。
- 设计时自问：这个事件真的是"用户说停"，还是"网络断了"？两者处理方式必须不同。

### Endpoint scope 要从 request path 推出，不能只靠 user_id（L-03, from chat-run-liveness review）

**问题**: `/chat/runs/{run_id}/cancel` 只检查 `run.user_id == user_id`，导致任何 owned general_run（sandbox、scheduled task）都能从这个 endpoint 被取消。而同一 run_id 在 `/skill-runs/{run_id}/cancel` 已经明确拒绝 general run。两个 endpoint 策略不一致 → 绕过路径。

**规则**:
- Endpoint scope 必须主动 enforce，不能靠"用户不知道路径就不会调"。
- URL prefix 暗示 scope（`/chat/...` 只处理 chat 发起的），就必须在 handler 里显式 filter（如 `options_json.chat_session_id is not None`）。
- 同一资源在多个 endpoint 暴露时，策略必须统一或互斥——不能一个拒绝一个放行。

### Rehydrate 态要覆盖所有终态来源（L-04, from chat-run-liveness review）

**问题**: 前端 ToolInvocationCard 用 `inv.state === "result"` 或 `chatStopped && wasRunningRef` 判 isComplete，但忽略了 `runProgress.status`。页面刷新后 `wasRunningRef` 重置为 false，没有 tool_result 持久化的 cancelled/failed run 就永远转圈。

**规则**:
- 组件判"完成"时，列出所有可能的终态来源：live SSE event、持久化 message、独立 progress 表。任何一个说完成就算完成。
- 特别注意 hydrate 路径：从 DB 读回的数据不会走 live event 流，所以依赖 runtime ref 的判定必须补 DB state 分支。
- "这个判定在首次加载后还成立吗？"是自测 checklist 的固定一项。

---

## 2026-05-23: AI Create 调研与 propose_plan gate（PR #335 / #336）

### "AI 行为偏差"假设要先用数据验证（L-05）

**问题**: 用户报告 ai-create 页 "AI 没沟通就生成 skill" + "右侧预览没有数据项与上传 Excel 关联"。我从代码静态分析推断：前端 EnhancedFilePicker 默认 `role=reference` + 用户消息前缀"[用户已标注文件角色]" → AI 跳过沟通 → 4 个 Excel 被切片进 KB（reference 路径）。整段 root-cause 分析写得很自洽，差点据此动代码。
SQL 一查全反了：`skill_kb_bindings` = 0 行，`skill_data_tables` = 4 行（4 个 sdt_xxx 表 + 692 行数据），prompt_template 写得很专业（包含 query_data_table 强约束、四表 JOIN 关系、查询策略、空结果处理）。AI 实际表现远好于我的悲观推测。

**规则**:
- 涉及"LLM 在某种诱因下应该会做错事"的根因假设时，**先用真实数据库状态/真实输出验证**，再写"问题是 X"的报告。LLM 不像静态代码，它的实际行为可能比你的悲观推测好得多——也可能更糟，但都需要数据。
- 用户报告"AI 出错了"+ 一个症状，不等于 AI 真的全错。先确认症状的范围：是 AI 决策错（数据可证伪），还是用户感知错（UI 没暴露 AI 的正确决策）。
- 链路里"前端 → LLM → 后端持久化"任何一段都可能是症状根因，不要锚在最容易解释的那一段。

### "用户看不到 X" 要分清是 UI 没渲染还是 X 不存在（L-06）

**问题**: 用户说"右侧预览没有任何数据项与上传的 Excel 文件关联"，我一开始默认是后端绑定逻辑出错。实际后端 4 个 `sdt_xxx` 数据表都建好了，UI 显示"尚未绑定任何资料文件"的原因是 InlineSkillEditor 在「运行时」tab 用的是 `FileBindingsPanel`，这个组件**只查 `skill_kb_bindings` 表，完全不查 `skill_data_tables` 表**。同代码库已存在的 `SkillResourcePanel` 能同时展示三类资源，但只在完整版编辑器里用，没嵌进 inline 编辑器。

**规则**:
- 用户报告"看不到 X"时，先把 "X 不存在" 和 "X 存在但 UI 不渲染" 分开验证：直接查数据库或 API 看 X 是否真存在；如果存在，沿着负责渲染该区域的组件链找视野盲区（哪个组件查了哪些数据源、漏了哪些）。
- "FileBindingsPanel"、"ResourceList"这种名字看起来全包的组件往往只覆盖一个数据源（KB 绑定 vs data_source 表 vs script vs bundle），改的时候要看它的 API 调用清单而不是名字。
- 同一资源（"绑定的文件"）后端拆成多张表存（kb 切片、PG 表、sample 绑定）时，前端必须有一个聚合视图——否则用户被前端的"分片视野"误导。

### 前端在用户消息里注入"系统决策"前缀 = 给 LLM 的强暗示（L-07）

**问题**: ai-create/page.tsx 在第一条用户消息前自动注入 `[用户已标注文件角色]\n- file.xlsx → 参考依据 ...` 前缀（角色取自 EnhancedFilePicker 的默认值 + 用户在 picker 里改的选择）。LLM 收到后把它当作"用户主动陈述的角色决定"对待，触发 system prompt 中"用户已经做过 1.2 步骤、可走快速创建"的分支。前端的"省一步 UX hint" 变成了 LLM 行为绕过的开关。

**规则**:
- 前端为了"避免重复询问"在 user message 里注入元信息（"[用户已选]"、"[用户已确认]"、"[用户已标注]"）时，LLM 会把它当成用户的明确陈述对待，跳过 system prompt 里相应的追问步骤。这种"前端便利层"必须和 system prompt 的强约束语义对齐——要么前端不注入，要么 system prompt 明确告知"该前缀只是 picker 默认值，仍需逐项确认"。
- 用 default 值（如"默认 role=reference"）+ 隐藏注入做 UX，远比让用户在 picker 里显式选择更危险：默认值在 UI 上看起来"灰色未决定"，但发给 LLM 的字符串是"已决定"。
- 解决"AI 跳过沟通"类问题不要只调 system prompt（它是软约束），优先用工具调用顺序的硬 gate（如 propose_plan + 用户 ack 才能 confirm_requirements）。后端 gate 才是真的强制。

## 2026-06-06: 重复 "再次review 同一文件" 时必须重读（skill-asset-frontend-flow-plan review）

### 用户反复对同一路径下达相同指令 = 文件大概率被改过，必须重新 Read（L-08）

**问题**: 用户连续 4 次发"`tasks/xxx.md`，再次review，不要盲从"。我只在第 1 次 Read 了文件，后 3 轮全部基于首次读取的内容做评审——而用户其实在每轮之间按我的意见改了文档（顶部已有"评审/二轮/三轮/四轮修订"段）。结果我反复提已被采纳的旧意见、并过早宣布"设计收敛"，全是空谈。直到用户点破"这个 plan 改过了，重新读取"。

**规则**:
- 同一文件路径 + 重复的"再次 review / 再看一下 / 重新检查"指令，**默认文件已被修改**。动笔评审前**无条件重新 Read**，不要复用上一轮的记忆内容。Edit/Write 有 freshness 保护，但 Read 没有——是否重读全靠自觉。
- "不盲从"在 review 场景有三层，缺一不可：① 不盲从被评审对象；② 不盲从自己上一轮的结论（要回代码复验，我这次就发现第三轮"前端无权限门"的判断是错的——漏看了 `auth-context.tsx` 的 `AuthGuard`）；③ 不盲从计划"吸收意见后"新写进去的断言（要逐条回代码验，它可能引用了不存在的 API/错误码/CI 文件）。
- 反复收到同一指令而无新信息时，正确反应不是"再凑一轮发现"或继续追问，而是**先怀疑自己的输入是否过时**（文件、context），再决定下一步。我那轮还用 AskUserQuestion 追问方向，其实根因是我没重读文件。
- grep 缺角验证有假阴性风险：第三轮我只查了 `(admin)/layout.tsx` 和 `middleware.ts` 就断言"无权限门"，漏了根 layout 挂载的 `AuthGuard`。否定性结论（"没有 X"）要比肯定性结论搜得更宽。

## 2026-06-06: 配置梳理文档 — 别把 subagent 报告直接写进交付物（L-09）

### subagent 的"清单/默认值/服务表"是线索不是事实，写进文档前必须回权威源逐条核验（L-09）

**问题**: 用户要我把配置分析写成 `docs/configuration-guide.md`。我基于三个并行 Explore subagent 的报告直接成文,用户随即要求"重新读代码核对"。亲自读 `config.py` / `docker-compose.yml` / `next.config.js` 后发现 4 处失真:① 把 `SANDBOX_BACKEND` 写成"docker-compose 全功能档切 nsjail"——实际 nsjail 只在 `profiles:[nsjail-dev]` 可选档,默认栈用 docker;② 漏了 2 条启动硬校验(SANDBOX_BACKEND / FILE_RESOLVER_MODE 的 RuntimeError);③ 服务表漏 `backend-nsjail`/`nsjail-verify`(profile 门控),且 `worker` 的 8001 是内部 metrics 非发布端口;④ 前端 `NEXT_DIST_DIR` 默认写成 `.next-build`,实际 next.config.js 兜底是 `.next`(`.next-build` 来自 package.json 脚本)。

**规则**:
- subagent 报告里的"默认值、行号、服务清单、profile/端口"属于**易错且会被读者当事实引用**的内容。写进任何交付文档前,必须亲自 Read 权威源逐条比对:开关默认值→`config.py` 的 `os.getenv(...)` 行;服务/端口/profile→`docker-compose.yml`;前端 env→`next.config.js`+`src/lib/api.ts`+组件源。
- 特别警惕"代码默认 vs 部署值"的混淆:`config.py` 默认保守(多 false),`docker-compose.yml` 才是全功能档,二者**不同且都要分别核对**。subagent 容易把某服务/某 profile 里的值当成"全局默认"(本次 SANDBOX_BACKEND 就是这么错的)。
- profile 门控的 compose 服务(`profiles: [...]`)默认 `up` 不启动,列服务表时必须区分"默认起"与"profile 才起",否则误导部署。
- 文档里写行号要在核对当下回读确认(本次 4 处行号经复核仍准:config.py 652/692/697 等),并保留"如与代码不一致以 config.py 为准 + 核对日期"的免责行。

## 2026-07-11: 对抗性评审循环只朝"更严密"收敛,不朝"更小"收敛(三层法案 14 轮膨胀教训)

**事件**:skill authoring 三层法案经 14 轮 Codex 对抗评审,从"钉入口+intake 协议"膨胀到 718 行、六个新子系统(schema/digest/receipt/projector/sandbox runner/CI gate)。每轮 finding 几乎全真、我逐条实证后"全采纳"也没错,但方案单调膨胀,后期"修一轮引入一处新错"(双 marker、附录 C 降级均为修评审意见时自伤)。最终 Codex 跳出循环重写 260 行最小闭环方案,复核判 Go——旧方案第一环(L2=静态事实镜像)就不该存在:镜像才需要 freshness/防伪/验证/隔离,改成"去哪查的路牌"后四个问题域整体消失。

**规则**:
- 方案的每轮修订若是在守护"方案自身的机制"(镜像的新鲜度、证明的防伪、验证器的安全),而不是在服务原始需求,就是膨胀信号——停下来重问"这一层该不该存在",越早问学费越便宜。
- 逐条实证评审 finding 是必要的,但验证树木不能代替质疑森林;每 3-4 轮评审后强制做一次"第一性原理回看":原始验收锚是什么?当前方案最短路径是什么?
- 静态快照/手抄目录必烂(5 月 capability ledger lint 实跑失败为证)。平台已有活事实源(代码/registry/API)时,文档只做"路牌+查询顺序",永不做"事实镜像"。
- 行为纪律问题(模型该怎么做)用行为契约+干净会话演练验收解决,不要建数据完整性工程。
- 6·22 checkpoint 的"无真实失败不建新框架"是压舱石:每个新机制必须先回答"它解决哪个已发生/可复现的失败",答不出就进"触发条件表"等失败发生。

## 2026-09-26: 需求讨论阶段不要钻进单个特例（病历平台讨论）

**事件**:和用户讨论"患者病历怎么进系统、怎么被 skill/workflow/chat 使用"的整体结构时,我拿样例探测结果追问"医嘱单里组合输液的括号 ┓┛ 丢失重不重要",用户回复"这个问题太特例了"。

**规则**:
- 讨论阶段的问题只问会改变**结构性决策**的(身份标识、按页选解析策略、切分方法、能力边界),样例里看到的单个字段/符号问题记进探测报告,不拿来占用讨论。
- 判断标准:这个答案会不会改变模块划分或数据模型?不会,就不问。

## 2026-09-27 凭过时 README 下结论：chat 实际已走 pi
- 错误：我根据 `agent-runtime/README.md` 中"hidden experimental vertical slice"的说法，告诉用户"线上 chat 实际跑的仍是 Python"。实际上 `backend/app/api/v1/chat.py` 的 `api_send_message` 已拒绝 `legacy_ordinary`（`legacy_default_agent_removed`），普通消息走的是 `pi_ordinary`。这个错误是 Codex 起草阶段 2 计划时读代码核实出来的。
- 规则：凡是会影响接线位置、运行引擎的判断，必须读实际入口代码（路由分流函数）。README 或说明文档只能当线索，不能当事实。

## 2026-09-27 测试临时目录堆满磁盘，导致开发环境停机
- 事件：`backend/tests/support/test_env.py` 为每个测试进程用 `mkdtemp` 建立的临时目录从不清理。我和 Codex 反复运行全量测试和分模块测试，累积了 5374 个目录，约 18GB。磁盘写满后，Redis 写入 AOF 失败（MISCONF），开发环境的三个 worker 全部崩溃；由用户先发现空间问题。
- 修复：测试进程退出时自动删除自己的临时目录（`7a27248f8`）。
- 规则：
  1. 跑全量测试或长时间真实运行之前，先执行 `df -h /`，可用空间低于 15GB 时先清理；
  2. 引入会生成文件的测试工具或导出脚本时，同时写好清理逻辑；
  3. worker 日志中断或进度停滞时，先检查进程是否还在，以及日志末尾的报错，不要默认是租约在等待。

## 2026-09-27 两次把"同时出现"当成因果，写进了修复任务
- 事件 1：s4 的漏项与失败工作项落在同一批页上，我据此断定"工作项失败清空整页"是主因。fix10 的诊断显示，36 个失败项中有 34 个保留了部分事实，p12 的工作项全部完成，这个结论不成立。
- 事件 2：看到系统结果为 `×109/L`、候选答案为 `×10⁹/L`，我断定"文字层把上标拍平了"，并写进了 fix11。对照原件发现，原 PDF 本身就是平排的 `109`，字号与正文相同。系统是对的，候选答案错了（判定员也是这样判的）。fix11 在改代码之前被我停掉并重写。
- 规则：写进修复任务的"根因"，必须先用原件（页图或 span 的字号和位置）或逐条数据核实一次。只看到两个现象同时出现，不能断定因果。与 [[feedback_no_causality_from_correlated_facts]] 是同一类错误，这一天重犯了两次。

## 2026-09-28 新建病历问答时没有评估复用现成的资料问答
- 事件：阶段 2 从零写了一套病历问答（六步流程）。修了四轮后，开发题达到 68%，保留题只有 19%。用户指出资料问答"挺准"。核实后发现，两者用的是同一个模型（qwen3.8-27b），差距出在流程上：资料问答的检索和阅读链路是用大量真实问题打磨出来的。
- 根因：写计划时，我把资料问答当作"只能查知识库"的东西，没有把"能否复用它"当作第一个问题来回答。之后又只对着 6 道开发题反复修，把开发题上的提升误当成了能力提升。
- 规则：
  1. 新建任何能力之前，先盘点平台上现有的、做同类事情的实现，写明"复用 / 改造 / 不复用"以及理由，并交给用户确认；
  2. 修复效果必须在保留集上验证。只在开发集上变好，不算改进。

## 2026-09-28 未核实就断言“CPU 重排”
- 错误：把本地重排 14 秒归因为“本机 CPU”，并据此说全量测试会“抢占 CPU 影响重排”。用户指出 Mac mini 有 GPU；实测 FlagReranker 已在 `mps:0` 上运行（fp16 关闭）。
- 规则：任何关于硬件/设备/运行位置的判断，先用一行命令查实际设备（如 `next(model.parameters()).device`）再写进结论或决策理由。

## 2026-09-28 又一次没看原页就下结论（Q10"勾选框读反"）
- 错误：Q10 把"拒绝镇痛泵"答成"接受"，我对用户说成"勾选框语义读反"，并据此让用户选了"勾选框结构化"方案。打开原页才发现是嵌入的手写签名图片（"拒绝"两字是图片），文字层里根本没有这个词。
- 规则：凡是向用户解释"模型为什么答错"，必须先渲染原页、查文字层与图片，确认错误发生在哪一层（原文缺失 / 检索 / 阅读 / 模型理解），再下结论和给方案。与 2026-09-27 "两次错误根因"是同一类问题，重复犯了。
