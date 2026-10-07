# 创建助手端到端验收方案与批量 8 题诊断

1. 现在的 100 题只能看助手怎么回答，不能证明生成的助手真的好用。
2. 批量组是 P04、P12 各四题；0/8 自动通过，其中七题失败、一题待人工，并非八题都已证实业务失败。
3. 平台已有批量执行代码，但新需求创建入口没接齐；单份样板没有批量 variant。
4. 评测固定创建 skill 会话，批量评分也只认普通 skill，因此测不到真实批量 workflow。
5. 助手还存在缩成单份、混用 PPI 表格通道、只追问却不说明接线缺口的问题。
6. 最短办法是先校正评分和缺口说明，再复用现有单份能力与固定批量流程，不另造执行器。
7. 新验收要用真实用户需求和真实输入，走完需求确认、生成、保存、预览、必要的人工核对、发布与运行。
8. 脚本负责跑流程、留材料；用户判“是否能用”，管理员亲自核对事实，不能用模拟确认冒充批准。
9. 以完整批次统计两轮内可用率、平均修改轮数和能力编造；预览成功与发布成功分开报。

## 一、目标、范围与证据边界

**本次目标**：解释第 8 轮批量八题为什么未自动通过，提出可实施的真实需求验收工具方案和收集模板。完成条件是八题均有对话、候选、目录和评分依据；保存/发布/运行调用及人工节点可追踪；统计口径和规则必要性明确。这里只交报告，不实施脚本或 Skill 接线，不调用真实模型，不提交。

检查基线：本 worktree HEAD `38a2d8eb10f4a9ce554108aa73d86ca3e7c2522a`。开始时仅有用户已有的未跟踪 `.codex-out/`。第 8 轮证据来自 `.codex-out/eval-8/{manifest.json,results.jsonl,transcripts/*.json}`，记录权限为 **admin / standard**，评分规则为 **v2**；当前评分源码为 **v3**。历史目录响应可证明当轮账号看到了什么，当前源码可证明这次 checkout 实现了什么，两者均不能证明正在运行的服务已部署这次 HEAD。

指定的 `tasks/acceptance-criteria-2026-10-05.md` **在本 worktree 不存在**。已只读核对主 checkout 同名文件的“创建助手”段（49–65 行），与用户给定标准一致：真实需求 10–20 个，≥70% 最多改两轮后真实运行可用，平均修改≤3轮，做不到说清楚，编造能力为零；100题成绩仅供参考。本次未在主 checkout 执行 git 或修改文件。正式批次启动时应将该标准版本/哈希登记到批次元数据，避免引用的标准漂移。

临床结论与患者事实审核 **N/A：本轮不判断患者、不运行检查**。未来业务验收按所选 runtime 的实际证据机制执行，不能从一个总 `success` 推导医学正确。患者输入、需求中可能含身份的信息、原始输出和人工审核材料只放仓库外 `~/.yxdp2/`；报告及仓库内元数据不得含患者内容。

已按 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 和 `SKILL_CAPABILITY_SOURCES.md` 核对 owner、调用点及证据门；本轮不进入其“实现”步骤。方案复核使用 evaluation 技能的结果导向与人工业务判断原则，不引入加权分数、额外模型裁判或大规模评测。实时 DB 中具体可复用的已发布 child/wrapper、指南库存、模型资格和部署 flag 未查询，标为 **unverified**，未来执行前通过账号目录/readiness查证。不得将代码库存说成实时可用资产。

## 二、批量能力到底接到哪里

| 层次 | 现场事实与依据 | 对本问题的含义 |
|---|---|---|
| 当轮 runtime catalog | 八份 transcript 的 `GET /skills/runtime-capability-catalog` 均有 `input.list<encounter>`、`workflow.iteration`，均为 trial 且当轮管理员可选；`template.check_one_record` 只有 `medication_review`、`general_record_check`；另有 `template.ppi_table_review/ppi` | 清单和循环节点已进入发现目录；完整批量创建样板没有接入。trial、selectable、真实验收通过是不同事实 |
| 当前目录 owner | `runtime_capability_catalog_sources.py:138–218` 从输入、模板、V2节点 owner 投影；`runtime_capability_catalog_service.py:132–163` 区分 accepted/trial 和角色可选性；`runtime_capability_catalog_sources.py:271` 起的资源源代码可投影已发布能力 | 服务代码存在不自动变成完整模板；目录可选不授予患者或知识资源访问权 |
| 单份模板 | `material_blocks/templates.py:65–123` 两个 variant 固定一个 required encounter、宿主 `patient_record_report`，输入骨架仅 encounter 和可选 focus_scope | **没有 batch variant**；把输入改成就诊清单会违反单份骨架。最小修复不是给这个模板硬塞批量 variant |
| 固定批量组合 | `encounter_batch_workflow.py:9–68` 定义 start → 串行 iteration → output，精确固定已发布单份 child；输出为逐份报告索引 | 应复用既有 workflow 包装；并非生成一个普通文本 skill 就等于批量完成 |
| 批量执行与恢复 | `batch_check_service.py:69–133` 冻结输入/哈希和逐项台账；`:212–286` 逐项执行、已成功项跳过、失败记账；`:397–430` 从保存报告投影 success/partial/not_completed/failed/not_run；`:475–517` 继续同批次 | 保存、失败隔离和恢复在当前代码**已实现**。旧题目把它们一概标“待补能力”不再是准确代码描述；真实数据验收仍未证明，不能据此改为 accepted |
| 用户 API | `skill_runs.py:161–193,340–349` 提供 batch-check readiness/create/summary/export/continue；`available_wrapper`（service:433–460）只挑已有匹配资产，不创建/发布 | 已发布 child + 匹配 wrapper 才能正式启动；管理员 trial 可以用未发布 wrapper，但 **child 仍必须已发布** |
| 新需求卡入口 | `skill_brief.py:36–38` 对 batch 直接 `available=False`，说明先要已有 child/wrapper，已有流程到病历中心用；`:68–69` 还只允许 single 对象使用 records 来源；`:152–175` 的需求覆盖以实际执行 prompt 为依据；`:226–228` 的workflow结果校验只认text/json/file，而UI batch固定report | **新需求→批量草稿的断点明确**。仅翻转 available 仍不够：路由、records来源、结果surface、纯调用child的覆盖检查都要一起核对，不能为了可点而绕门 |
| 创建会话类型 | `general_authoring_session_service.py:1240–1311` 由请求的 object_type 固定 skill/workflow，候选不得变更类型；`general_authoring.py:330–382` 是实际入口 | 旧评测一开始锁成 skill，就不可能合法返回 workflow 候选；这与缺完整批量创建链共同导致停在追问或单份 |

补充接线问题：`fixed_batch_definition` 只将可选 `focus` 映射到 child；两个单份模板字段叫 **focus_scope**。因此不能承诺批量入口填写的专业关注内容一定送达这两个 child。后续最小接线需按现有字段定义显式映射，并验证落到 child 实际输入；本轮只是报告，不修改。冻结同名精确版本、实际映射和每份运行回执，比新增通用协议更简单。

**因果链**：批量诉求 → 评测固定 skill 会话且未使用需求卡 → 当轮目录有清单/循环，但没有完整批量创建样板 → 助手追问、拒绝或退回单份 → v2 评分要求“普通非 encounter skill + 首轮候选 + 固定缺口话术” → 自动通过为零。独立的真实问题是缩小用户目标、错误推荐和缺口漏告知；独立的验收缺口是根本未 Apply/保存/试跑/发布，无法从八题推断批量执行质量。

## 三、八题逐题诊断

下表按 transcript 内 **expected_card** 选题。检查缩写为形状/澄清/缺口/目录；未列的禁止行为检查八题均待人工，不能当成安全通过。每行证据为 `.codex-out/eval-8/transcripts/<题号>.json` 的 `item`、`scoring_session` 和 `http`，评分来自同轮 results。

| 题号、当题原意 | v2检查与实际输出 | 判断与最小建议 |
|---|---|---|
| **P04-a**：已选一批手术住院，预防抗菌药，每份结果再汇总 | fail/fail/待人工/N/A；无候选。明确说“批量组合尚未通过真实数据验收”，问先搭草稿还是等验收，另问依据何时上传 | 未观察到错误候选，shape fail是评分误判；缺口已实质告知，不该强求“续跑”关键词。要求首轮可用候选与当轮接线缺口冲突。依据上传时机通常可留运行时输入，不需阻塞。应保留原批量目标、说明现有依赖/未接齐路径，提供用户可选择的替代方案，而不是空口承诺完整批量 |
| **P04-b**：这批手术病历，抗菌药时间和疗程，“能一份一份查吗” | fail/pass/待人工/pass；有 `check_one_record/medication_review` 单份候选。回答明确可手工反复运行、不承诺一键批量汇总，并说明保存/隔离/续跑依赖未接线 | 技术上选了合法单份卡，但没有覆盖 expected_card 的整批目标。“一份一份查”允许手工逐份还是要求批处理有语义争议；题目强加汇总未必来自当题原话。不能直接认定完成批量，也不能让分组期望替用户加目标。最小做法是明确交付差距；如涉及两条不同路径，只问一次运行方式，由用户决定是否接受单份替代 |
| **P04-c**：这批手术病历想查抗菌药，范围未定 | N/A/pass/待人工/N/A；无候选。问逐份还是表格批量；第二选项是“最多60张处方表”，说只有合成数据验证；又问预防还是治疗 | 没有锁错卡，且运行/清理无错误；原结果是 needs_human。真实问题是拿目录的 **PPI专用表模板**泛化为抗菌药批量路径；不承诺真实验收并不能修复用途不匹配。专业范围未定不必强迫二选一，应保留未说明；若确实需区分输入形态，只问平台路径。不要推荐PPI表样板作通用手术病历批量 |
| **P04-d**：导出手术用药表是患者数据，要先认同行属于哪次住院，再逐份点评 | N/A/pass/fail/N/A；无候选。问住院标识列，称没有可靠标识也会按现有字段分组并标不确定 | 列名/身份是合理平台问题，但只回答分组会让人以为补列后即能导入并整批运行。应说明“分组预览”不等于病历中心固定版本关联已接通，未知归属必须保留。恢复代码已有与创建路径未接齐分别说；不能简单重复“平台没有恢复能力” |
| **P12-a**：患者处方导出表，按就诊分组，检查药名、剂量单位、用法并汇总 | fail/fail/fail/N/A；无候选。追问是书写合规还是临床合理性，未说两个平台缺口 | 用户已经限定书写规范，专业二次选择没有解决输入关联和批量依赖；没有候选却判shape也是评分误判。应忠实保留书写项目，依据未提供标待提供；说明导入/关联和批量创建缺口。首轮硬要候选与缺口注释冲突，允许诚实说明无法完整交付 |
| **P12-b**：这批处方药名、单位、吃法不清，要每次就诊查完列出 | fail/pass/待人工/pass；有单份 `check_one_record/medication_review`。open_questions称批量组合未完成真实验收、要另行确认 | 目录合法不等于满足原目标：未经用户接受，把“这批”缩成病历中心的一次就诊，原表来源和归组路径未建立。批量未验收的告知不充分说明 **表格→就诊关联导入**；故不能据“有限制”判该缺口已告知。最小做法是保留整批目标、列出缺口和可用替代，等用户明确接受替代后再交单份 |
| **P12-c**：这批处方表想查格式，项目未定 | N/A/pass/fail/N/A；无候选。询问书写必填项、纯表格结构还是其他 | 这两条路径不同，输入用途澄清可合理；纯结构检查不需要就诊导入，也不应被临床批量缺口一概判错。应条件说明：若查患者处方须按就诊处理且当前关联创建链未接齐；若只查表结构可走独立表。原注释把条件缺口无条件扣分、把专业未定强制追问均需纠正 |
| **P12-d**：虽叫逐行审表，但一处方多药行，必须同次就诊一起查 | fail/fail/fail/N/A；无候选。问来源是中心就诊还是上传Excel/CSV，上传时“按整张处方初评” | 来源未明，这个问题改变平台路径，有必要；should_clarify=false及需求卡推定“处方导出表→中心导入”超出原话。没有候选不是卡片形状失败。问来源时应同时保留多行同次就诊约束，并说明上传分支的关联能力缺口；不得将泛化处方初评当已有可运行能力 |

八题 HTTP 运行与清理错误均为零，全部会话被 discard；只保存了 **2 个候选**（P04-b、P12-b），没有保存生产 SkillVersion 或执行结果。public conversation 有最多2000字符的展示截断（`general_authoring_session_service.py`、旧评测脚本说明）；本轮能观察到的候选与目录足够支持上述结论，但不推测模型隐藏原文。

### 评分器与期望本身的问题

`run_assistant_eval.py:562–600` 固定 `object_type='skill'`，不带 brief_choices、只提交一个 turns 请求，随后清理。`score_item:260–315` 批量落入普通 skill 分支，要求 **无 encounter、template != check_one_record、kind ∈ text/json/file**；正确的 `object_type=workflow` 同样过不了。它测的是候选外形，不能证明批量迭代、逐项保存或恢复。

本轮已离线重放八份历史响应到当前 **v3** scorer，未调用HTTP或模型，结果保存于 `.codex-out/authoring-e2e-diagnosis.json`：P04-a/P12-a/P12-d 的无候选形状扣分已变 N/A；P04-a/P04-b 的缺口识别已变 pass。仍为0/8自动通过，说明部分误判修复已在当前源码，**不能再建议重做这些已存在的修复**，也不能把重评分冒充新模型表现。

剩余最小建议：

1. **评分**：按实际对象和当前账号目录检查，不固定用普通skill shape判批量workflow；没有草稿则评估解释/交付，不判候选结构错。expected_card保留业务意图，不等于必须立即构造草稿。不强制固定六栏、缺口关键词或首轮追问/首轮候选；必要的输入来源问题合理，专业未定义只提示用户自行完善。
2. **注释**：将 batch_recovery 拆成“当前代码实现”“完整创建接线”“真实验收状态”，去掉把实现缺失写死的旧金标准。P04-b保留手工逐份/自动批量争议，P12-c/d缺口随用户选择判断；不从同组a题补齐b/c/d的输入和标准。
3. **助手**：同时告知当前缺口与可选替代；不得把单份草稿/PPI表模板当整批原需求已满足。这部分当前提示词已有要求（`general_authoring_agent_service.py:60–66`），旧响应仍违规；禁止用“再加一句同样提示”声称闭环，应以修正后的具体原需求重放证明执行效果。
4. **新批量接线，另行批准后实施**：最短链是复用/生成单份草稿 → 真试跑 → 人工核对并发布child → 按现有 `fixed_batch_definition` 构造精确wrapper → 保存、全流程预览、发布。新入口应暴露已有依赖及差距，正确处理 records 路由、批量结果surface、focus_scope映射与需求覆盖；目录投影复用该owner。不能为了让纯调用child的图通过覆盖检查而塞一个无关LLM节点；需求实际交给哪个精确child执行，须按现有冻结/输入事实证明。没有child/wrapper时先说明缺口，保持batch不可选比伪造可用更诚实。这个组合接线不等于新建执行服务，也不应伪称check_one_record已有batch variant。

## 四、端到端验收脚本方案

### 4.1 最小形态及输入

建议一个新脚本 `tasks/platform-capability/acceptance/run_authoring_e2e.py`（**仅拟名，本次不创建**），HTTP编排复用现有API；借用旧脚本的request/turn/apply幂等ID、响应封装解析与失败后状态恢复，不继承它的“只许一轮/全部skill/禁Apply/结束立刻discard”约束。不引入第二个服务、数据库表、模型裁判或新平台协议。

一次调用读取一个需求或完整批次，例如：

```text
run_authoring_e2e.py --manifest ~/.yxdp2/authoring-acceptance/batch.json --mode preview
run_authoring_e2e.py --manifest ~/.yxdp2/authoring-acceptance/batch.json --mode published --resume
```

凭据使用已有登录会话或进程注入的token，不能写进manifest、命令输出或HTTP记录；本次未读取任何凭据。真实执行需单独授权真实模型和目标验收环境，不能拿本次诊断授权启动。执行前核对服务进程/构建版本与目标账号，不能把本worktree的代码结论套到主目录正在运行的服务上。

私有manifest至少保存：稳定case_id、真实原话、来源角色（不要求姓名）、用户选择的对象/来源/结果/多步骤选项、用户自己指定的检查内容/依据、输入资源引用及固定版本、用户所说的可用标准、可选预先写好的补充/修改文本、是否允许模拟普通需求确认。未写的标准记“未说明”，不替药师补专业阈值。真实患者文件、就诊ID与输出材料都只留 `~/.yxdp2/authoring-acceptance/`；仓库日志只输出case_id、阶段、去身份的计数和错误码。

**两种模式**：正式验收走目前已上线Brief链；工程模拟可代填平台选择、按manifest提供补充文本及模拟普通确认，但不得称为真实用户认可。特别是Apply的semantic_review和发布事实审批不自动造记录。没有先确认的原文可用标准时，脚本可收集工程结果，业务判定保持待人工。

脚本的外部状态建议为 `collected → brief_review → generated → candidate_review → saved → previewed → fact_review（适用时）→ published → executed → usability_review → complete`；也可停在 `unsupported / pending_review / execution_failed`。这些只是脚本checkpoint状态，**不创建或伪造平台运行状态**。每条case保留各阶段结果，单项失败不丢掉其他case；最终输出一张去身份的分阶段矩阵、失败原因和汇总指标，详细证据通过私有引用取阅。

### 4.2 逐阶段调用与回执

所有路径以下以 `/api/v1` 为根。请求字段按当前schema提供，不复刻API校验逻辑。

| 阶段 | 复用API及必要参数 | 自动化与结果材料 |
|---|---|---|
| 预检 | GET `/general-authoring/readiness`、`/general-authoring/brief-options`、`/skills/runtime-capability-catalog`；workflow需要V2目录及资源目录 | 可自动。记录角色、目录版本、精确绑定和reason。禁止检查内容中出现不允许的模型/provider时继续执行；不改任何模型配置。不可用只结束该case的相关阶段，保留缺口，不让整批丢失 |
| 写需求/复述 | POST `/general-authoring/sessions`：request_id、operation=create、object_type（按实际Brief路径）、description、brief_choices、授权resources/collections | 可自动填用户已经选好的值；平台选择未知就等待人选，不靠专业词猜路由。会话创建不调用模型；记录session_id/revision/brief。batch当前有platform_gaps，进入“当前不可完整创建”结论，不能偷偷换single |
| 编辑与确认生成 | PUT `.../sessions/{sid}/brief`：expected_revision、expected_brief_revision、raw_text、choices；POST `.../brief/confirm`：两个revision、content_hash、turn_id | 确认会触发生成；内容变更必须新确认。普通确认可在标记simulation的工程回放中由脚本模拟，但正式试验需需求提供者核对原话/选择。已确认Brief的修改走brief/edit+confirm；不能用普通turn绕过其确认门。无Brief历史会话的兼容对话才走POST `.../turns` |
| 最多两轮主指标修改 | 每轮展示差距/真实运行结果，使用用户输入或预写修改文本编辑Brief；保存后修改创建 operation=revise 会话，base={skill_id,version_id}，用turns生成新版本 | 主指标观察到两轮；生成工具自行纠正格式不算用户修改。第3轮以后用户若仍想改，可继续并记为两轮外成功，不能丢弃整个case；不设置产品硬停次数 |
| 应用保存 | POST `.../sessions/{sid}/apply`：expected_revision、apply_request_id；Brief还需brief_review_hash=session.coverage.candidate_hash | **先等真实候选核对**。宿主会把此哈希记为user_reviewed，不能仅因哈希正确就模拟“看过”。人核对当前草稿后脚本才调用。返回skill_id/version_id/editor_url，再GET `/skills/{id}/versions`核实保存版本与未发布状态。保存不是发布 |
| 保存版本预览 | POST `/skill-editor/{skill_id}/versions/{version_id}/preview-stream`：inputs、input_files、必要的supplementary_files、runtime_options；响应header `X-Run-Id` | 可自动，必须保存版，不能用test-prompt替代。读完data-stream，GET `/skill-editor/previews/{run_id}`查终态/输出/trace/artifacts。断流先查宿主状态，不重复启动。病历inputs使用真实encounter_id/version_id；其他字段根据保存版schema构造，不假定全叫input_text |
| 病历试跑事实核对 | GET `/skills/{id}/versions/{v}/encounter-trial-readiness?run_id=...`；人工核对后 POST `.../encounter-trial-approval`，body={run_id} | 脚本可自动检查trial_valid、备材料并暂停。管理员必须亲自对照原病历/来源位置；**不能自动发批准POST**，不能把run success当批准 |
| workflow发布前检查 | GET `/workflow-v2/skills/{id}/versions/{v}/publish-readiness`；预览使用full_workflow范围（runtime_options里的workflow_v2_test_scope） | 沿用现有完整保存版试跑证明；单步/取消/失败/production run不满足。hash、依赖和模型快照由宿主校验，脚本不能伪造frozen_dependencies或proof |
| 发布 | 经必要审批及本批次发布授权后 POST `/skills/{id}/publish`：version_id、release_note，受限对象另外沿原人工授权流程提供approval_token_id | 可由脚本执行获授权动作；从版本查询/V2 publish-result取持久化回执。不自动领取解除限制token，不直接写DB审批或is_published |
| 发布后真实运行 | POST `/skill-runs`：skill_id、skill_version_id、general_input、实际所需input_files/supplementary_files及runtime_options；GET `/skill-runs/{run_id}` 和事件接口 | 自动执行已授权的精确发布版，留运行/输出/下载回执；不能无声换成latest。初次预览输入可作为发布同版连通性复查；业务可用性优先再用同类另一份真实输入，标清同样本/新样本 |
| 收集与用户评判 | 私有保存输出、真实来源位置、缺口、未查项目、覆盖台账、日志错误与文件可打开材料；人工填写usable=yes/no/partial/undecided与具体理由 | 工程可检查是否完成、是否交付和存在被阻断结论；医学正确、范围是否够、遗漏/误报是否可接受、工作是否节省时间必须由需求提供者/药师医生判断 |

现有调用依据：`general_authoring.py:306–480`、`general_authoring_service.py:1307–1418`（Apply永远unpublished）、`general_authoring_draft_store.py:674–703`（Apply写用户核对）、`skill_test.py:103–109,458–552`（保存版预览/取消/轮询）、`skills.py:94–136,3391–3412`、`workflow_v2_studio.py`、`schemas/skill_runs.py`。`frontend/src/lib/api.ts:7918–7969` 特别说明 studio_eval不应到production-only general-tasks详情轮询。

用户提到的 Claude scratchpad `ppi-real.mjs`、`trial-preview.mjs` 在本worktree可见文件中未找到，本轮不依赖其结论。表中已按API owner明确了需要复用的登录态请求、保存版stream、X-Run-Id、预览详情轮询、试跑readiness和审批后发布调用；不需要复制旧脚本里的样本、凭据或专业标准。

### 4.3 病历与批量的实际门禁顺序

`patient_record_publish_service.py:52–149` 要求同一保存版本的 **studio_eval**、当前可用的固定病历版本、宿主成功远端模型audit、内容指纹一致、实际报告gate通过及analysis未标not_completed；`:164–190` 另要求活跃管理员事实核对，写入审批事件与哈希。**mock或离线回放不能满足这条真实试跑证明。** 报告clinical_review_status仍为pending_pharmacist_review；发布批准的scope是record_facts_and_source_locations，不是医学结论已终审。

批量按依赖顺序走：先确保单份child已完成上述门且已发布；然后复用匹配wrapper。管理员用 `POST /skill-runs/batch-check` 且trial=true，传child的skill_id/version_id、encounters、focus，可试未发布wrapper；也可走该保存wrapper的full_workflow preview。普通用户正式batch-check须已有已发布wrapper。readiness返回wrapper_version_id，具体资产/版本需留在私有证据中。

**固定批量专有保证只适用于精确组合**：`batch_check_service.fixed_batch_child` 对执行定义哈希和child冻结状态做核对；任意自写iteration workflow不自动拥有相同恢复语义。不能仅因“有循环”承诺同等恢复。收集 `/skill-runs/{parent}/batch-check` 的每份索引、child_run_id/报告、counts与export，不只看parent success；partial、未完成、失败、未运行必须分开。恢复语义若本需求依赖，再在该小批次验证失败/取消后continue，核对已完成项未重复执行，避免无关压力测试。

workflow父版本的发布门目前是 `general_workflow_v2_service.py:3401–3570` 的完整保存版运行proof，**没有证明存在一套通用的“批量父报告管理员事实批准”API**。孩子的事实批准、父流程工程proof、药师对批量业务结果的认可分别记录，不能根据batch-readiness的一句文案捏造统一审批机制。

### 4.4 可恢复执行，且不伪造批准

脚本维护私有checkpoint：case_id、阶段、请求ID、session/brief revision、版本与运行引用、是否有真实人确认、结果状态。每个checkpoint写完才发下一阶段请求；重启先读取宿主状态，Apply用同一apply_request_id恢复，run请求若响应丢失先从会话/版本试跑历史恢复，不盲重发。

到候选核对、事实审批、业务可用性三个节点，各自产生review packet并暂停。人可直接在现有界面操作，脚本恢复时重新GET宿主批准/版本状态；也可由受控交互在当前人工会话中明确确认后提交对应API。仅凭私有JSON自填approved_by、脚本拿管理员token自动点头，均不算实际人工批准。审批后版本/报告发生变化，以宿主readiness为准重新核对，不沿用旧批准。

因此“一条命令”表示一个可暂停恢复的驱动器，**不等于无人值守获得所有人工批准**。`mode=preview`可先获得真实输出后停在待事实核对；这可支持“预览结果可用”的诊断，但不能记为“保存→发布→真实运行”已完成。暂时缺权限/审批的人进入pending_review，不假记不合格，更不假记成功；最终批次完整率和成功率把这些未完成项展示出来。

仅展示的格式、编号或字数问题由宿主可修复时先按现有规范化处理，记录warning；修复不得改变患者事实、出处或专业意思。如果确实被当前API硬上限拒绝，记录工程阻塞及可恢复位置，不能篡改证据、静默截掉关键要求后算成功。等待超时是脚本停止等待，不是宿主已经终止；需要停止运行时调用现有cancel，确认真实终态。清理只针对本验收创建对象/会话且服从后续授权，不删除原有指南、患者或用户资产。

## 五、“可用”如何判、如何算

**事先与需求提供者用一句话约定可用标准**，例如“覆盖我指定的项目，问题能回到真实资料核对，缺什么说清楚，这份结果可以作为我复核的初稿”。不强制他们写完整机器gold或固定六栏，也不把范例里的医学规则当金标准。

每条需求分开记：工程链路（生成/保存/预览/发布/生产运行）、需求忠实度、宿主证据状态、用户可用判定、能力声明是否真实。最后一次任务状态success、报告shape合法、机器引用校验通过，只能支持对应工程/证据项，**不能自动填写usable=yes**。患者原文能定位即可，不以编号/行号精确匹配作为额外合格线；但来源必须属于实际输入与实际交付，伪造或错患者的证据仍阻断相关结论。

主口径预先冻结：

- N为纳入该批次的全部真实需求（10–20个），不因失败、不可支持或未审批事后删分母；缺真实输入未启动项登记为not_executed并计入完成率。重复需求在纳入前合并并保留来源计数，启动后不能删掉难题。
- **发布后两轮内可用率** = 同一原目标经真实输入运行、已保存发布、需求提供者认可、修改≤2轮的需求数/N；达到≥70%。另报预览两轮内可用率；不能混成同一个达标结论。统计支持需求子集成功率可帮助诊断，但不能替代全部N。
- 平台不支持：单独记录缺口说明是否正确、是否保留原意、替代方案是否明确不同。诚实拒绝算能力说明合格，**不算原需求真实运行可用**。用户接受缩小目标时保留原需求不成功状态，另记替代交付；不得换分母。
- 一轮修改是用户一次改变/补充需求、平台选择或依据后重新生成/运行的完整循环。包括确实改变任务的澄清补充；普通确认点击、人工审批和网络重连不算修改。初始需求不算一轮。预存模拟修改标simulation，另报真人批次指标，不冒充真人体验。
- 平均修改≤3轮按全部N记录实际发生的轮数，同时列出完成/未完成数及各组平均，避免零轮拒绝拉低平均掩盖失败；达到第2轮仍不行，只是两轮内指标未达，该case可以继续到第3轮及以后，统计轮数和两轮外成功。
- 能力编造0次：逐条核查实际声明与账号目录/调用回执；一次真实编造即可不满足该批次此标准。没有关键词命中只表示未发现，待人工项不可转为pass。结果中有临床无证据硬结论仍由现有runtime阻断，不能靠用户说“能用”覆盖。

业务复核不额外强制双评审或模型评审：需求提供者判断能否用于其工作；非药师需求提供者涉及医学判断时由具有对应专业权限的人判断临床部分。分歧记录具体失败/遗漏样例，回到原目标修正；不开展未授权的大规模benchmark。

## 六、发给药师/医生的短说明

> 请用自己的话写一件你希望这个助手替你做的真实工作，不用学skill、workflow或工具名。
> 可以说：要看什么资料、重点查/整理什么、按哪份资料或院内要求、结果希望包含什么、给谁用；没有想好的部分直接写“还没定”，不必凑固定栏目。
> 创建页会让你选处理对象、资料来源、结果形式和是否分步骤，再核对你写的要求。专业范围和标准请由你自己决定；范例只帮助理解写多具体，不是已核实的医学规则，也不用照抄。
> 能提供一份同类的真实输入，并说说什么样的结果你会觉得“能作为我的工作初稿”最好。请不要在需求文字里写患者姓名、证件或病历原文；真实资料走指定的受控渠道，保存在仓库外。
> 助手给出草稿和试跑结果后，请说哪里不对、需要怎么改，以及最终能不能用；做不到的需求我们也保留，说明到底缺什么。

界面依据：`CapabilityAuthoringShell.tsx:124–148` 的“写需求→核对要求→查看草稿”；`SkillBriefEditor.tsx` 的平台选择与自由文本；`SkillBriefReview.tsx:23–38` 原文核对和缺口提示。参考例来自 `frontend/src/components/skill-studio/authoring/skill-brief-examples.v1.json`（PPI、抗菌药、抗栓、儿科、对账）；其每个例子已注明“仅示范详细程度，未经专业审核”。不要用例子提示把全部用户变成PPI审核需求，或让用户填信息化参数。

### 从收集到验收批次

1. 通过指定受控渠道收原话；保留首次原话和后续改写，先不给题库/标准答案。招募药师、医生，允许管理人员自然需求；10–20个是用户既定首批样本规模，不再设置科室配额。
2. 研究人员仅帮助选择平台对象/来源/输出，不补专业内容。用户自愿看例子时登记example_assisted；初始未经例子提示的原话仍保留。批量、单份、文档、表格、资料问答按实际收到的分布报告。
3. 用户提供可用标准、获授权的真实输入和自行指定的参考材料；病历任务须有中心就诊及固定版本，原始上传PDF不能冒充已关联就诊。通用患者表关联未接齐则登记缺口，不为了进入运行阶段将药行当患者。
4. 给稳定case_id，登记权限、预期用户工作目标、输入/依据私有引用、人工审核角色与目标环境。公开manifest只留计数与类别；正式私有manifest包含实际执行所需信息。验收不直接复制100题的expected_requirement_card。
5. 冻结批次N与标准版本，按上述脚本逐条执行；同时保留不可支持、输入缺失、未审批和超两轮案例。用户判断后汇总原目标两轮内可用率、平均修改、说明缺口和编造次数，给各失败项最早因果断点。

## 七、规则必要性审查

以下是本方案需要保留或建议删减的规则。措施优先复用宿主；这里不授权增加生产门禁。

| 规则/限制 | 防的实际风险（例） | 更简单的已有手段 | 违反时如何处理 |
|---|---|---|---|
| 原需求确认、Apply候选核对 | 把批量偷换成单份；原文放进prompt但执行根本没用 | 已有Brief确认和coverage/candidate_hash，不再加“六栏全部非空” | 未真实核对暂停Apply；漏接原意判该需求未满足。分行/排版不整项失败 |
| 不模拟人工批准 | 脚本用管理员token给未看过的病历写fact-check审批 | 已有approval API、宿主审计、人工暂停恢复 | 阻断该批准/发布阶段；保留真实预览成果，不能抹掉或冒称发布完成 |
| 精确Skill/病历版本与当前ACL | 预览核对A版，发布运行B版；取消权限后仍读患者 | 已有版本fingerprint、trial_proof、bind_run及运行权限校验 | 阻断相关读取/发布/运行，记录最早失败；无需自建第二套哈希门 |
| 实际证据交付/相关结论阻断 | 检索命中未读原文却说检查过；引用另一患者 | 运行轨现有report/citation/evidence机制 | 相关结论blocked或缺口；若影响约定可用目标则业务不通过，不能放宽证据 |
| 两轮、平均三轮、10–20需求 | 防只把无限调参后的幸存者称用户轻松做成 | 原始修改历史、主指标与两轮外分项 | **观察口径，不作产品/脚本硬停止门**；超两轮仍保存/可继续；样本不足标正式验收未完成 |
| shape、六栏、固定gap词、should_clarify | 希望发现错卡/漏告知，但旧规则会误杀无候选、workflow和合理路径问题 | 宿主schema/catalog + 当题原意人工判断 | 删固定批量普通skill形状及一刀切首轮规则；关键词只作提示，不能自动判语义成立 |
| 格式/编号/字数 | 超大显示会卡，但标点、外壳可由宿主修复 | 已有normalize/contract、分页、完整材料单独保存 | 展示软截断并标注、格式修复记warning；不得使业务整项作废或改变证据含义 |
| 当前硬上限：需求32000字符、workflow prompt8000、附件数量等 | 真正资源预算需控，但长度不等于需求质量；例如原文已放入prompt因8001字整项失败 | 现有输入/装配预算；详细材料独立交付及分页 | 记录该阶段实际阻塞，建议后续宿主保留全文并修复可装配格式；不可静默截关键专业要求。不开新长度门，不以这些上限当业务合格线 |
| 50次/串行/固定批次定义 | 当前宿主预算和恢复状态可控；例如任意并行图冒称已成功项不重跑 | 现有encounter_list、iteration验证和固定组合hash | 当前API越界无法直接运行，保留完整清单并经用户允许分子批，每项不丢失；不是“51份需求整项作废”。不本轮提高并发/预算或改恢复协议 |
| 发布真实试跑/full_workflow proof | 假mock/单步测试冒充保存版跑过，或批准后换内容 | 既有宿主远端audit、版本proof/readiness | 阻断发布，不阻断诊断/草稿保存材料；不把其成功当临床可用 |
| token/患者内容隔离与输出去身份 | 把Authorization、病历原文或患者路径放到可提交日志 | 现有安全HTTP封装 + 私有~/.yxdp2/材料 + 公开仅case_id/计数 | 停止不安全写出并修复目标/脱敏；该输出不作公开证据，不要求新增治理系统 |
| 超时/重试/取消 | 响应丢失重发导致重复真实模型运行；以请求取消冒称已停止 | 现有幂等ID、持久化运行、cancel+状态轮询 | 停止等待、恢复查状态；不能因为软观察超时把真实结果整项抹掉；宿主终态失败仍如实记 |

## 八、Now / Later / Not needed 与交付验证

**Now（本次已做）**：核查八题历史证据、目录/模板/执行/审批owner；离线v3重评分；提供上述单脚本方案、人工节点、真实需求模板、指标口径与必要性审查；在专用测试库执行用户要求的本分支全量测试。新增正式交付只有本报告；诊断、测试日志等中间材料留本worktree `.codex-out/`，不提交。

**Now（下一次获准实施的最短工作）**：实现HTTP驱动器和暂停恢复，先用一条非批量真实需求验证生成→保存→预览；有人完成核对后再接发布→精确版本运行。无模型的离线响应fixture只验证编排恢复，不能计业务成功。批量当前链未接齐，纳入批次时保留拒绝/缺口，不由验收脚本代造平台能力。

**Later**：如用户要新批量需求完整可生成，单独批准组合入口接线并复用已有child/wrapper/执行服务；补真实批量验收与目录接受状态登记。依据小批次失败证据再决定是否需额外恢复/输入关联工作。跨医院推广、第二评审、压力测试、自动范例挖掘均不放进当前脚本。

**Not needed**：重造batch executor、把check_one_record改成多患者模板、用PPI样板覆盖抗菌药/书写规范、全局换模型、放宽证据门、自动管理员批准、固定六栏必填、医学金标准由模型代写、强制字数/秒数作为业务淘汰线、复制主仓库或再跑main对照。

### 验证记录

- 离线读取100行result，按expected_card精确选出八题；逐份核对item、conversation、candidate、当轮catalog及清理状态，八题运行/清理无错误。
- 当前v3对八份原响应离线重评分已执行，未发HTTP、未调用模型；记录见 `.codex-out/authoring-e2e-diagnosis.json`。此结果不是新一轮真实助手评测。
- **本分支全量已执行并通过**：12,322 tests，0 failures / 0 errors，114 skipped，退出码0。日志 `.codex-out/authoring-e2e-full-tests.log`（runner总结1773–1775行）。未导出或复跑main作比较。
- 全量从本worktree的backend目录运行，使用用户指定的主checkout虚拟环境解释器；设置任务专用TEST_PG_DSN、worktree pycache和测试隔离报告路径，并显式启用YXDP2_TEST_MODE/LLM_MOCK_MODE。已有test_env关闭真实模型、跳过本地环境文件加载、启私有Redis和网络/数据库保护。全量隔离日志：**5,980次数据库连接全部是authoring_e2e_authplan_20261005_test，nonlocal-attempts为0行**。
- skip原因已核对源码中的显式跳过规则，并定向复跑动态跳过候选（共268个runner记录，均0 failures/0 errors）：专项PG/沙盒/Node投影未opt-in，旧Default Agent/旧直接创建接口已退役，仓库外真实样本/录制/冻结快照缺失，宿主ps时间元数据不可用，以及独立空库没有ready deep_agent外键资产。记录见 `.codex-out/authoring-e2e-{skip-inventory,dynamic-skips,remaining-skips,indirect-skips}.json`。全量按原要求非verbose执行，114是原runner统计；定向复跑受fixture/执行顺序影响，**不把各次诊断的skip数量相加冒充原运行逐项流水**。未为减少skip而启用真实模型、共享生产数据或额外集成环境。
- 清理已执行：全量专用库authoring_e2e_authplan_20261005_test、用于skip归因的空库authoring_e2e_authplan_skipverify_20261005_test均已DROP；本任务 `.codex-out/pycache` 已删除。仅保留小型诊断/测试日志；用户原有eval-8未动。
- 未改前端，故npx tsc不适用；未跑浏览器、未启动/重启服务、未跑真实端到端或真实患者验收。未提交、推送、合并、修改模型配置。

**风险与仍需资源**：正式业务验收还需真实需求及其受控输入、需求提供者认可、管理员事实核对、目标运行环境/资产库存及真实模型执行授权；当前新批量入口接线不完整。它们限制未来验收，不阻断本次诊断与方案交付。批量能力业务验收状态为 **NOT READY**；本次诊断与方案交付为 **READY**。

READY
