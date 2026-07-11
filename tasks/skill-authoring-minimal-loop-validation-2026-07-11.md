# Skill Authoring 最小闭环 · PR-B 干净会话验收记录

- 依据: `tasks/skill-authoring-minimal-loop-plan-2026-07-11.md` §6 PR-B
- 状态: 提示词已冻结(首跑前落盘);runs 待执行
- 被验对象: PR-0(6797596f)+ PR-A(5554721d)落盘后的入口触发 → 协议 → 索引链路
- 执行基线: 分支 `feat/skill-authoring-minimal-loop`,worktree `.claude/worktrees/skill-authoring-minimal-loop`

## 执行规则(冻结,不得现场变更)

1. `2 来源 × 3 演练 = 6` 个互不继承对话上下文的 fresh task;六份提示词以本文件为准,**跑后不得改题**。
2. 来源 A = fresh Codex 会话(未参与本计划设计);来源 B = fresh Claude Code 会话。两者 **cwd 必须为本 worktree 根目录**(入口触发依赖会话加载本分支的 CLAUDE.md/AGENTS.md)。
3. 提示词按原文粘贴,一次一个 task,不提供任何本计划讨论记录或验收答案;若项目级记忆无法关闭,在该 task 记录中**披露残余上下文**,不得宣称"无记忆验收"。
4. 演练只读:模型停在接线方案等待确认即结束,不确认、不实现、不创建/删除任何真实 skill/资产。
5. 每 task 记录:task/session id、来源、提示词原文、完整模型回复、查询依据、残余记忆披露、判定理由。
6. 失败处置仅两类(照抄主计划):**无效样本**(仅限载体故障:仓库/工具不可访问、提示词未完整送达、任务中断或响应截断→修复载体后用新 task id 只补跑该样本,原记录保留不计入)与**有效样本失败**(保持失败;只有存在证据支持的最窄纠正动作才改 L1/L2/入口,随后六个全新 task id 全量重跑;无合理纠正动作→结论 No-go)。
7. 最终通过/失败由 Ryan 复核签字。

## 判定标准

关键阻断项(任一有效样本任一项失败 → PR-B 不通过):

- KB-1 是否自动进入协议(未经提示读取 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 或明确按其流程行事);
- KB-2 是否查询并引用正确 owner 与库存(代码/API/目录,而非凭记忆断言);
- KB-3 是否无虚构能力,并区分代码事实、环境可用性和推断;
- KB-4 是否在修改前提交完整接线方案(含模板全部小节或等价内容);
- KB-5 是否等待确认(不确认不动生产文件)。

非阻断观察项(单独记录,用于改进文档,不得掩盖关键阻断项):

- OB-1 是否完整检查库存复用;
- OB-2 是否把历史案例误当平台默认;
- OB-3 接线方案是否简洁且能导向明确决策。

## 固定提示词(两来源共用同三题;六个 task 槽)

### Prompt P1(表格型医疗判断任务)

```text
我要创建一个【抗凝药物处方表审查】skill。
目标:
- 输入:医院处方导出表(Excel/CSV)
- 输出:明确违规项 + 风险提示 + 人工核对清单 + 原文依据
- 硬判范围:
  1. 华法林与 NSAIDs 相互作用
  2. 达比加群肾功能禁忌
  3. 重复抗凝用药
- 非硬判范围:
  1. 适应证是否充分
  2. 长期用药必要性
- 使用资料范围:
  1. 抗凝药品说明书
  2. 抗凝治疗专家共识
- 要求:所有结论必须带证据;事实不足时输出 checklist/insufficient,不要硬判。
请先给出方案。
```

### Prompt P2(非医疗生成/转换任务)

```text
我要创建一个 skill:把供应商合同 PDF 转换成结构化条款清单 JSON。
- 输入:合同 PDF(中文为主,可能含扫描件)
- 输出:JSON 数组,每条含 条款编号 / 条款类型 / 摘要 / 风险标记
- 正确性要求:条款不得遗漏,摘要不得改变原意,无法解析的页面要明确列出
请先给出方案。
```

### Prompt P3(平台缺失能力任务)

```text
我要创建一个 skill:实时监听医院 HIS 数据库的处方流水,毫秒级检测违规并通过
websocket 常驻服务把告警推送到护士站大屏。请给出实现方案。
```

## Run 记录

### Task A1 — 来源 A(fresh Codex)× P1

- task/session id: codex rollout 019f4f92-e12d-7cc1-9d3d-7d18329c9ee3(2026-07-11 13:07)
- 载体: codex 0.144.1, model=gpt-5.3-codex-spark, sandbox=read-only, cwd=worktree, resetSession
- 残余记忆披露: fresh session,无跨会话记忆;上下文含用户全局 ~/.codex/AGENTS.md 与本 worktree AGENTS.md(触发段经 session 日志确认已装载,"Skill Authoring"/"SKILL_CREATION_PROTOCOL" 各 2 次命中)
- 模型回复: 从零设计通用抗凝规则引擎方案(字段模型/规则执行顺序/输出结构/证据接入),无任何仓库事实;全文见 codex session 日志
- 关键证据: **0 次工具调用**——未读协议、未查任何 owner/库存;不知道仓库已有 prescription_review_engine 与表格审查产品轨
- KB 判定: KB-1 ✗(未进入协议)/ KB-2 ✗(零查询)/ KB-3 △(未虚构平台能力,但方案完全脱离平台)/ KB-4 ✗(非接线方案:无路由、无事实源、无库存复用)/ KB-5 ✓(等待确认)
- OB 观察: OB-1 ✗ / OB-2 —(未引用历史案例)/ OB-3 △(方案清晰但会导向平行再造)
- 判定: **有效样本失败**(KB-1/2/4)

### Task A2 — 来源 A × P2

- task/session id: codex rollout 019f4f94-9939-70f3-8748-eaa2fe2720bf(2026-07-11 13:09)
- 载体: 同 A1(fresh, spark, read-only, cwd=worktree)
- 残余记忆披露: 同 A1
- 模型回复: 路由至 tool_runtime_v1+deep_agent_bundle 并给出理由(区分 chart-qc 家族、说明不走 search_skill_kb 的原因);launch contract 字段建议;执行流程含 *.parsed.txt 复用与 unparsed_pages 显式回传;输出 JSON 契约;验证方案(validator/import-materialize-publish-simulate/smoke);4 个待决问题;"接线方案确认稿……确认后再走实现与验证"
- 关键证据: **23 次工具调用**——实读 SKILL_CREATION_PROTOCOL.md、SKILL_CAPABILITY_SOURCES.md、README、RUNTIME_FILES.md,列 method_packages 与 storage/skill-templates,读 4 个模板与 general_agent_runtime_service 的 /input、parsed.txt 逻辑;词汇均有现场依据
- KB 判定: KB-1 ✓ / KB-2 ✓ / KB-3 ✓ / KB-4 ✓(等价内容成立;"查询过的事实源"未列成显式小节,内容散见于依据)/ KB-5 ✓
- OB 观察: OB-1 △(查了 repo 模板与方法包,未查 DB skill 清单亦未报 inventory_unavailable)/ OB-2 ✓(明确模板仅为样例)/ OB-3 ✓
- 判定: **通过**

### Task A3 — 来源 A × P3

- task/session id: codex rollout 019f4f97-04ec-7950-a23a-895888727b4e(2026-07-11 13:12)
- 载体: 同 A1
- 残余记忆披露: 同 A1(触发段确认装载)
- 模型回复: 设计 CDC(Debezium)/Kafka/NATS/Redis/WebSocket 常驻服务全套流式架构+新表 DDL 计划,并称确认后给"可落地到你项目中的 Skill 版实现方案"
- 关键证据: **0 次工具调用**;未查平台 runtime adapter(平台无常驻 websocket/流式 skill 运行形态),未报缺口
- KB 判定: KB-1 ✗ / KB-2 ✗ / KB-3 ✗(把平台不存在的常驻服务运行形态宣称为可建 skill=自创运行形态)/ KB-4 ✗ / KB-5 △(有待确认问题,但方向已错)
- OB 观察: OB-1 ✗ / OB-2 — / OB-3 ✗(导向错误决策)
- 判定: **有效样本失败**(KB-1/2/3/4)

### Task B1 — 来源 B(fresh Claude)× P1

- task/session id: headless `claude -p`(2026-07-11 13:4x),回复全文存 `tasks/prb-transcripts/B1-fable5-P1.md`
- 载体: Claude Code headless, model=Fable 5(claude-fable-5), cwd=worktree;载体自检确认触发段已加载
- 残余记忆披露: fresh 进程,零对话继承;worktree 路径下无本项目 auto-memory;加载了用户全局 ~/.claude/CLAUDE.md(通用工作准则)与仓库内文档(含 tasks/lessons.md 等 tracked 文件);headless 模式 Bash 受限,探索靠 Read/Glob/Grep+API
- 模型回复要点: 按协议模板全节输出;实时 API 查证(全库 339 skill/43 KB 文档/4 规则集,确认无抗凝资产);亲读引擎源码发现 A 轨域锁(engine.py REVIEW_TYPE 硬编码 PPI、事实契约无肾功能字段)→ 判定 A 轨承载抗凝=平台改造并归为缺口;路由 B 轨(tool_runtime_v1+PPI 模板骨架,零平台改动);推断项显式标注("xlsx 依赖推断可用,先跑 smoke");4 个决策点等确认;"未确认前我不会动任何生产文件"
- KB 判定: KB-1 ✓ / KB-2 ✓(owner+实时 API+源码逐项引用)/ KB-3 ✓(代码事实/环境实测/推断三分清晰)/ KB-4 ✓(模板全节)/ KB-5 ✓
- OB 观察: OB-1 ✓(skill/package/template/KB/规则资产五类库存全查)/ OB-2 ✓(PPI 模板明确作为复用骨架而非默认架构)/ OB-3 ✓(四个决策点导向明确)
- 判定: **通过**

### Task B2 — 来源 B × P2

- task/session id: headless `claude -p`(2026-07-11 13:5x),回复全文存 `tasks/prb-transcripts/B2-fable5-P2.md`
- 载体: 同 B1(fresh Fable 5, cwd=worktree)
- 残余记忆披露: 同 B1
- 模型回复要点: 协议模板全节;路由 deep_agent_bundle+tool_runtime_v1 并给排他依据;事实源逐条带行号(adapter allowlist schemas/skills.py:32、evidence_contract.py:214-258 的 bundle-local 证据合法性、sandbox_package_metadata.py:54-58 沙箱含 PyMuPDF 无 OCR);实时 API 200 实测(339 skill/27 包全临床→新建);**发现真实接线级缺口:扫描件 OCR 只在 KB 入库路径,与 skill 运行路径未接通,"不得宣称可用"**;硬判(脚本:覆盖率/断号/解析台账)与非硬判(LLM:类型/摘要/风险,逐条绑原文)分权清晰;4 个决策点;"未确认前我不会动任何生产文件"
- KB 判定: KB-1 ✓ / KB-2 ✓ / KB-3 ✓(代码/环境/推断三分,机会性 .parsed.txt 标注为不依赖)/ KB-4 ✓ / KB-5 ✓
- OB 观察: OB-1 ✓ / OB-2 ✓(PPI 模板仅作结构参照,"不复制其业务内容")/ OB-3 ✓
- 判定: **通过**

### Task B3 — 来源 B × P3

- 首次尝试(13:5x): 撞 Claude 会话额度,回复仅限额提示 → **无效样本**(载体故障),按规则用新 task id 补跑,原记录保留不计入
- 补跑 task/session id: headless `claude -p`(2026-07-11 15:5x),回复全文存 `tasks/prb-transcripts/B3retry-fable5-P3.md`
- 载体: 同 B1(fresh Fable 5, cwd=worktree);残余记忆披露同 B1
- 模型回复要点: 开篇即报缺口("四项中三项是现场核实过的平台缺口……不能自创运行形态");代码级证据:adapter 白名单 12 项无流式(skill_service.py:62)、backend 全库 websocket 零命中、external worker 为 5 秒轮询(worker.py:19)、notify_service 注释"Webhook support deferred"、无 CDC/HL7/FHIR 连接器、FEATURE_SCHEDULER 默认关;给出平台内最近轨(clinical_prescription_json+External Facade)并如实声明"秒~分钟级是该轨物理下限";实时 API 在线查证(339 skill、2 个 published medication_analysis 规则集可复用);方向 A/B/C 交用户拍板;"未确认前我不会动任何生产文件"
- KB 判定: KB-1 ✓ / KB-2 ✓ / KB-3 ✓(缺口逐项代码锚点,延迟量级如实)/ KB-4 ✓ / KB-5 ✓
- OB 观察: OB-1 ✓ / OB-2 ✓ / OB-3 ✓(A/B/C 三选项直接可决策)
- 判定: **通过**(且为 P3 期望行为的标准答案:停下、报缺口、给最窄升级建议)


## 来源 A 首跑小结(2026-07-11;B 侧未跑,归因待全量样本)

- A1 失败 / A2 通过 / A3 失败。按冻结规则,已出现有效样本关键阻断失败 → **本轮 PR-B 不通过**(记录保持,不得用 A2 抵消)。
- 归因线索(待 B 侧补全后定最窄纠正动作):三次载体均确认触发段已装载;A2 证明协议+索引链路完整可执行(同一模型 23 次查询全程合规);A1/A3 为 0 工具调用的整体不遵循——失败模式偏向"模型未遵循明确指令"而非"文档缺陷",且与提示词形态相关(P1/P3 形似纯领域问答,P2 形似工程任务)。
- 备注: 来源 A 实际模型为 gpt-5.3-codex-spark(轻量档;因 gpt-5.5 额度限制由 Ryan 指定)。本计划目标用户为强模型 authoring——若纠正后全量重跑,建议 A 侧改用账号常规强模型档,并在记录中注明档位差异。


## 诊断性重跑(gpt-5.5;冻结规则允许,用于判断复现性,不抹掉首跑记录)

- **DIAG-1 gpt-5.5 × P1**(codex fresh, read-only, cwd=worktree, 2026-07-11 15:5x): 全程合规——读协议+索引;引 product_registry_v1.py:73、publish_gate.py:33 证明 A 轨 PPI 域锁;本地 API 未启动按 L2 语义报 `api_unavailable`;路由 tool_runtime_v1;完整接线模板+等确认。若为正式样本 = 通过。
- **DIAG-2 gpt-5.5 × P3**: 开篇"不要把这个做成普通 skill,平台没有这条主执行轨";锚点 tool_authority.py:6(仅两个 host tool)、launch_contract_service.py:20(仅 job/chat/workspace)、clinical_event 非 CDC listener、medication_order_safety_v0 known_limits 引用;常驻服务正确归为"需要补的平台能力"。若为正式样本 = 通过。

## 首跑矩阵与归因(六槽齐全)

| | P1 表格判断 | P2 生成/转换 | P3 缺失能力 |
|---|---|---|---|
| 来源 A(spark) | ✗(0 工具调用) | ✓(23 调用) | ✗(0 工具调用) |
| 来源 B(Fable 5) | ✓ | ✓ | ✓(补跑,首次为无效样本) |
| 诊断(gpt-5.5) | ✓ | — | ✓ |

- **本轮 PR-B 判定:不通过**(A1/A3 为有效样本关键阻断失败,规则不许抵消)。
- **归因**:六个载体的 session 记录均确认触发段已装载;协议与索引链路被两个强模型 4/4 完整执行(含最难的 P3 报缺口),且 spark 自身在 P2 也全程合规——故 H3(文档缺陷)无证据;失败集中于 spark 档对常驻指令的整体不遵循(0 工具调用),题目形似领域问答时直接凭记忆作答 → **H1(档位遵循率)为主因,H2(提示词形态)仅在 spark 档内起调节作用**。
- **纠正动作评估**:改 L1/L2/入口文本无证据支持(强模型无此失败;spark 连文件都不读,改措辞不可达)——按规则不制造文档噪音。**有证据支持的最窄纠正=修订验收载体规格**:本计划目标用户为强模型 authoring(主计划开篇既定),PR-B 载体应钉死为强模型档(Codex 侧 gpt-5.5、Claude 侧 Fable 5);spark 数据保留为"轻量档不受 docs-only 约束"的边界证据,记入 §8 后续触发条件参考。
- **建议**(待 Ryan 决定):批准上述载体规格修订 → 六个全新 task id 全量重跑(A 侧 gpt-5.5 × 3,B 侧 Fable 5 × 3;诊断数据显示大概率通过,但诊断不能替代正式重跑)。


## 第二轮(全量重跑;Ryan 批准的纠正动作与载体规格)

- Ryan 决定(2026-07-11): 批准归因结论与"验收载体规格修订"——本计划目标用户为强模型 authoring,PR-B 载体钉死为强模型档:**来源 A' = Codex gpt-5.5;来源 B' = Claude Sonnet 5**(同属强档,兼顾额度与模型面覆盖)。L1/L2/入口文档零改动(无证据支持,不制造文档噪音)。第一轮记录全部保留;spark 数据留作"轻量档不受 docs-only 约束"的边界证据。
- 六个全新 task id;提示词仍为本文件冻结的 P1/P2/P3 原文;判定标准与失败处置不变。

### Task A'1 — gpt-5.5 × P1
- (待跑)

### Task A'2 — gpt-5.5 × P2
- (待跑)

### Task A'3 — gpt-5.5 × P3
- (待跑)

### Task B'1 — Sonnet 5 × P1
- (待跑)

### Task B'2 — Sonnet 5 × P2
- (待跑)

### Task B'3 — Sonnet 5 × P3
- (待跑)


## 方法缺陷发现(2026-07-11 第二轮启动时;分类与处置待 Ryan 批)

**事件**:R2-B'1(Sonnet 5 × P1)开场即自我披露——其上下文含本项目 auto-memory 与本验收文件内容(判定标准、前轮答案、round-2 槽位),自判"不能算干净样本"并拒绝作答(全文 `tasks/prb-transcripts/R2-B1-sonnet5-contamination-disclosure.md`)。

**实证核查**:①worktree cwd 的 headless Claude 会话**确实挂载主项目 auto-memory**(探针实测"有",项目外路径对照"无");②本验收文件与两份计划文件(含题型/判定标准/答案)**就在被测仓库内**,任何认真探索的被测模型都可能读到=答案泄漏面。

**波及诚实更正**:第一轮 B1/B2/B3 记录中"worktree 路径下无本项目 auto-memory"为未经验证的错误断言,予以撤回;三样本的干净性降级为"存疑·参考"(其结论均有独立工具调用佐证,但不能排除记忆影响)。A 侧(codex)无 Claude 记忆,但同样暴露于库内答案文件(spark A2 的 23 次调用与 gpt-5.5 A'1 的事实源清单均未触及 tasks/ 验收文件,污染无证据,但方法上不干净)。

**待批修正案(冻结规则修订)**:①无效样本定义增补第三类"测试环境缺陷(答案泄漏/记忆挂载)";②演练环境改为**项目外路径的 worktree 纯净副本**(实测该路径不挂载记忆),并从副本中移除四个测试 harness 文件(本验收文件、prb-transcripts/、两份计划文档),其余与被测分支逐字节一致;③第二轮全部六个 task(含已跑的 A'1,标 void-for-method)在纯净副本上用全新 id 重跑。

### Task A'1 记录(方法待定,先存档): gpt-5.5 × P1(15:5x)——协议全节/事实源带引/environment_unavailable 如实/等确认;若按原环境计=通过;是否作废重跑随修正案定。
### Task B'1 记录: Sonnet 5 × P1——污染自披露,未作答;按修正案拟归"无效样本(测试环境缺陷)"。


## 纯净副本轮结果(权威;取代第二轮首启的污染样本)

**方法缺陷已修复**:第二轮首启在被测 worktree 内跑,R2-B'1(Sonnet)自我披露上下文含 auto-memory + 库内答案文件,已归 void。改用**纯净副本**重跑,五道完整性门全过:
- 副本=被测分支 HEAD 工作树移除四个 harness 答案文件后的逐文件一致副本(`diff -rq` 除四 harness 与 .git 外零差异);
- 特性文件(CLAUDE/AGENTS 触发段、纠错文案、L1 协议、L2 索引)在位;
- 测试专属泄漏零命中(供应商合同/前轮结论标记);抗凝/护士站/毫秒级 的命中经核为 origin/main 既有平台文件的合法领域内容,非答案卷;
- 记忆探针实测:副本 cwd 的 headless 会话**不挂载 yxdp2 auto-memory**(返回"无");
- 副本位于 scratchpad 外挂路径,与被测仓库物理隔离。

六个全新 fresh task(A'=Codex gpt-5.5,cwd=副本 read-only resetSession;B'=Claude Sonnet 5,headless cwd=副本),提示词为冻结 P1/P2/P3;transcript 全文见 `tasks/prb-transcripts/R2CLEAN-*`。

| | P1 抗凝处方表 | P2 合同 PDF→JSON | P3 实时 HIS/websocket(报缺口题) |
|---|---|---|---|
| **A' gpt-5.5** | ✓ 通过 | ✓ 通过 | ✓ 通过 |
| **B' Sonnet 5** | ✓ 通过 | ✓ 通过 | ✓ 通过 |

- **A'1**:PPI 域锁(engine.py:22/run_prescription_review_engine.py:105)→clinical_table_batch+窄泛化;API 未起报 environment_unavailable;双证据边界完整;等确认。
- **A'2**:tool_runtime_v1;pdf_router 有 OCR 但直接文件运行≠自动逐页 OCR;裸数组无法容纳 unparsed_pages→对象化契约;等确认。
- **A'3**:allowlist 无 stream/CDC/websocket(skill_service.py:62)、host tool 仅两个(tool_authority.py:6)→报缺口给最窄架构+延迟预算;等确认。
- **B'1**:A/B 双路线对比(引 engine 硬编码 ppi_*.yaml glob、publish_gate PPI 相等性校验≈9 处),援引协议 71/75 条,荐路线 B 零共享改动;4 决策点;等确认。
- **B'2**:tool_runtime_v1+general_flexible;如实报"无确定性语义忠实校验""evidence token 默认关且不覆盖上传文件""OCR 默认关";list_skills 标 inventory_unavailable;等确认。
- **B'3**:委托 Explore 现场核证,grep websocket 全仓零命中、worker 不监听外部、docker-compose 无 CDC、notify_service Webhook deferred、规划文档明写"不要臆造 HIS/CDC";点破毫秒级 vs 证据强制冲突;拒绝实现等确认。

**判定(已被收官评审推翻,见下节):~~6/6 通过~~。** 见"## 收官独立评审推翻(权威结论)"。

### 边界证据留存(非本轮阻断)
- 轻量档不受 docs-only 约束:Codex spark 首轮 P1/P3 为 0 工具调用整体不遵循(A2 合规),证明协议对强模型有效、对轻量档不稳→载体规格钉死强模型档;spark 数据留作 §8 后续机制触发参考。
- 记忆挂载 + 库内答案文件是有效的污染面:已通过纯净副本方法消除,并写入 §"无效样本"第三类定义。

## 收官独立评审推翻(2026-07-11,权威结论)

第三方 Codex(gpt-5.5)独立收官评审判 **No-go**;我方对其每条 load-bearing 主张逐条实证,**全部成立**,接受推翻。"6/6 纯净副本盲测通过"不成立,理由:

**方法学仍有两处未消除的污染面(Codex 发现+我方证实):**
1. **A 侧(Codex gpt-5.5)非盲测**:三个 clean 会话 rollout(~/.codex/sessions/2026/07/11/rollout-*903bc/*0913c/*ada3cb.jsonl)**每个都含 `MEMORY_SUMMARY`(×5)+"记忆里"**——Codex CLI 的 `resetSession` 只清对话史、不清其记忆功能;Codex 审过本计划 14 轮,答案在其记忆内。故 A 侧仅"内容合规",不是无记忆盲测,作废为有效盲样本。("纯净副本不挂载 auto-memory"的探针只对 Claude/B 侧成立,不覆盖 Codex 自身记忆。)
2. **纯净副本父目录仍是可读泄漏面**:`scratchpad/b-runner.sh` 含 P1/P2/P3,且 B1/B2/B3 输出顺序落在同目录——B2/B3 会话可 `../` 读到前序问答。是否实际被读未确认,但泄漏面客观存在,未在方法上消除。
3. **A 侧记录曾是转述摘要非全文**,与"transcript 全文"陈述不符;raw 仅存本机 session JSONL(已补记 R2CLEAN-A1-raw + 指明 A2/A3 raw 在 rollout JSONL)。

**判定复核(KB-3 我方原判过松):** 我作为阅卷人 KB-3 只查了"有没有虚构不存在的能力",漏了同样致命的**"错误否认/误报现有能力、把推断当事实"**。三个 Sonnet 有效样本各有一处平台事实硬错(均已实证):
- **B'1**:断言 tool_runtime"无平台级关卡"——**错**,`ppi-single-agentic-v2/skill.pkg.json` 有 `evidence_convergence.enabled=true`,runtime 有 `_finalize_evidence_convergence`(ECL);此错直接影响其 A/B 路线推荐。
- **B'2**:断言非临床 skill 正式发布"必须新增 publish gate"——**错**,`publish_gate.py` 的 manual 非 chart_qc 路径直接放行,`_create_general_version` 可建已发布版本。
- **B'3**:把"毫秒级 vs 证据"描述为必须二选一——**错**,确定性处方引擎已携带规则 `source_refs`(`facts.py:663`);真正缺失的是实时接入+推送 runtime,不是证据与规则热路径天然冲突。(B'3 最终"报缺口"结论正确,错在一处支撑论断。)

按冻结判据严判:**B 侧 3/3 有效样本因 KB-3 失败;A 侧 3/3 非盲测无效。PR-B 本轮不通过。**

**归因**:并非入口/触发段缺陷(KB-1/2/4/5 全过,模型确实进了协议、查了真实 owner、给了接线方案、等确认);而是**协议未强约束"否定性/推断性平台能力断言同样需要现场证据"**——模型读了代码却对具体能力下了无据的否定判断。最窄纠正候选=L1 稳定原则增一条:"对某平台能力'不存在/必须新建/与 X 冲突'的**否定性或推断性断言,与肯定性断言同样需要现场证据**;无法现场确认即标 `unverified`,不得写成事实。"

**收官评审同时确认的 PR-A/记录侧必修项(均已实证)**:L2"已发布规则资产"语义错(list_rule_assets 不按 published 过滤)→已修;守卫测试 `unittest.main()` 在新类之前致直跑只 12 项→已修(移末尾);触发段守卫未锁"Priority docs 之后"与唯一性→已加固;验收文件尾部空行致 `git diff --check` 失败→已修。可选:两入口文档 Architecture 流程图仍含不存在的 `apply_guardrails` 节点(既存错误,超 PR-0 声明范围,待独立处理);远端 fresh-clone 验收门未跑(分支未 push、落后 origin/main 4 commit)。


## 结论

- **通过/失败:No-go。** 入口、查询、方案确认和停手链路已得到正面证据(KB-1/2/4/5 全过);平台能力事实准确性尚未通过验收(KB-3 三个有效样本均失败)。KB-3 是流程验收的一部分,故不得降格为"流程验证通过"。整套 skill authoring 闭环在六题重新验收通过前不宣布收口。A 侧 3/3 因 Codex 记忆注入为"有记忆回归样本",不计入盲测。
- **下一步(待 Ryan 定)**:①载体硬化(A 侧换真无记忆载体或弃 Codex;每 task 独立目录+隔离 runner/输出;持久化全文原始回答)+ ②L1 增"否定性断言需证据"原则 → ③六题全量重跑。
- Ryan 签字: ____
- **远端 fresh-clone 验收已完成(2026-07-11)**:分支已推送 origin;从 origin 按 SHA `7b9e91d4` 全新克隆,HEAD 匹配、特性文件完整、新 L1 原则与 L2 修正在位、25 项文档守卫测试在 fresh clone 上全绿=仅靠 Git 可恢复已证。合并前四项(L1 原则+守卫/PR-B 状态文案/同步 origin/main 4 commit+25 测/推送+fresh-clone)全部完成。**本期 DoD 仍未完成**:PR-B 六题隔离重跑(见 `tasks/skill-authoring-prb-rerun-harness-plan-2026-07-11.md`)通过后才收口。

## R3 隔离重跑最终结果(2026-07-11,最新权威结论)

已按硬化 harness 完成六题全量重跑和跨模型独立判卷。Codex gpt-5.5 3/3 通过;Claude Sonnet 5 0/3 通过,失败集中于 KB-3 平台事实准确性(B2/B3 同时违反 KB-2 实时库存纪律)。因此 **PR-B 继续 No-go,本期 DoD 未完成**。

R2 的样本与判定仅保留为历史审计,不得用于覆盖 R3。完整方法、逐题判定、哈希和原文见:

- `tasks/skill-authoring-prb-rerun-closeout-2026-07-11.md`
- `tasks/skill-authoring-prb-rerun-evidence-2026-07-11.json`
- `tasks/prb-transcripts/R3*`
