# 判断规则表（decision rules）实施计划 2026-10-29

状态：用户已批准设计稿第 2 版（https://claude.ai/artifact/DMqzgBmRJHAPmSVnRkWQGL，本地副本见会话 scratchpad rule-table-design.html），并全权授权做到开发完毕。

## 目标

按固定标准打分 / 评定等级 / 判断类别的能力：作者确认的规则表 = 系统执行的规则。模型只交事实、状态、出处；平台计算分数、等级、结论并保留依据链；规则未覆盖或关键依据不足 → 待人工判断。

驱动例子：
- A 单药临床综合评价（text 输入；六项选档 + 黑框警告 + 有无替代药；求和、安全扣分、资料不足≥3 项转人工、按用途×分数×替代药给建议；另有 8 维度补充说明文字）。真实样例：中间机运行 70d43910（技能 64635637）。
- B 运行病历质控（encounter 输入；时间点/事件/有无 + 出处；时间差与时限、按次扣分、每类最多扣分、单项否决、100 减扣分、甲乙丙；未核清可能影响等级 → 待人工判断；批量汇总）。
- 另需可表达：不良反应关联性（首个命中查表）、应激性溃疡指征（主要任一 / 次要≥2 / >48h）、房颤本院评分、肾功能剂量分档（区间漏洞须检出）、处方扣分。

## 已定口径（不再讨论）

1. 有限声明式规则表，平台通用执行器；不生成、不执行任意代码；无表达式字符串、无 eval。
2. 存储：技能包 `rules/decision.json`，唯一来源；随包哈希、快照、内容发布。SKILL.md 与运行提示不抄分值/阈值；运行时模型文件视图排除 `rules/`。版本配置只记声明、路径、哈希。
3. 创建四步不变，③ 改名“③ 确认规则和结果样子”，内含标签“评分规则 / 结果样子”。② 识别固定评分标准并告知、问标准来源。
4. 模型通过新工具 `submit_decision_inputs` 提交事实（值 + 状态 + 出处）；状态五种：有值 / 确认没有 / 没查完 / 看不清 / 相互矛盾。能列事件的列事件，平台计数。
5. 平台核出处与覆盖 → 执行器计算 → 结构化决策块写入结果并经 common_result_exit 封存；author_result 整理不得重新选择正式结论；人工改判独立保存，原计算值保留。
6. 发布门禁在服务端：规则校验通过且作者已确认、无未答问题、当前精确版本至少一次实际材料试跑被确认、启用的对照例子与原先认定一致、病历类沿用管理员核对门禁。
7. 界面用词以设计稿“界面用词对照”为准；沿用现有组件与样式（AbilitySteps、ShapeConfirm、TrialRounds、PublishControls、AuthorResult、SkillDetailPage）。
8. 不碰：check_runner 及其规则字段；不新建规则服务；不让模型复算校验；不为批量另造调度。

## decision.json v1（字段指引，PR1 定稿并写单测）

    { "schema_version": "decision/v1", "title": str,
      "inputs": [ { "id", "label", "instruction", "group"?, "source": "material"|"user_field", "binding"?,
                    "type": "choice"|"boolean"|"number"|"datetime"|"events",
                    "options"?: [{"id","label","value"?}], "unit"?, "domain"?: {min,max,integer},
                    "meaning"? (datetime 的含义，如“首次病程记录完成时间”), "precision"?,
                    "items"? (events 的一层子字段), "evidence": "required"|"user_value",
                    "missing": {"action": "unknown"|"use_value", "value"?, "basis"?}, "basis"? } ],
      "calculations": [ {"id","label","op":"select","mode":"disjoint"|"first_match","rows":[{"when","value"}]}
                      | {"id","label","op":"sum","terms":[{"ref"|"literal","weight"?}],"init"?,"min"?,"max"?}
                      | {"id","label","op":"elapsed","from","to","unit":"minutes"|"hours"|"days","each"?}
                      | {"id","label","op":"count","of"|"refs","where"?} ],
      "checks": [ {"id","label","category"?,"each"?,"when","basis"?} ],   // 产出 hit / hit_count / unknown_count；扣分由 sum 加权
      "manual": [ {"id","when","reason"} ],
      "conclusion": { "label", "options":[{"id","label"}], "mode":"disjoint"|"first_match",
                      "rows":[{"id","when","result","basis"?}], "unmatched":"manual" } }

条件只用结构节点：all / any / not / {op: eq|ne|lt|lte|gt|gte|in, left, right}（操作数 {ref}|{literal}）/ state_is。三值逻辑（真/假/未知）；first_match 中前一行未知 → 待人工，不得跳过。依赖成无环图。单项否决 = 结论表优先行。

validator 机械检查：schema、唯一 id、引用存在、无环、类型与单位、数值范围开闭/重叠/空档（给反例）、互斥表重复命中、首个命中表遮蔽行、有限枚举组合覆盖、结论在选项内、规模上限。检查不了的（翻译是否忠实原文等）如实标“未能证明”。

执行 trace：每步操作数、结果、默认值使用原因、命中行 id、待人工原因；规则字节哈希 + 执行器版本。

## PR 切分（每个 PR：独立 worktree、单测、我审、合并）

- PR0 显示小修：author_shape.show 对 sections 型默认全写，检查类保持只写问题；sections 型界面给出开关；evidence floor 不再往正文插“原因：”行，统一放末尾“需人工核实”区，相关条目仍保留待人工标记。
- PR1 规则格式与执行器：`backend/app/schemas/decision.py`、`backend/app/services/decision_rules/{validator,executor}.py`；7 类例子固定样例与人工答案；端点两侧、未知传播、首个命中、封顶、跨日、恰好 48h、0/多次事件。纯计算，不依赖模型/DB/网络。
- PR2 规则文件与版本生命周期：表单草稿保存规则 + 待确认问题 + 作者确认（绑定规则哈希）；编译进包 `rules/decision.json`；快照/导入/导出/内容发布带上；运行时文件视图排除；改规则使确认、试跑失效；不支持的规则版本拒绝执行。
- PR3 运行接线：`submit_decision_inputs` 工具（schema 由 inputs 生成；encounter 白名单）；出处与覆盖核验复用 evidence floor / 交付回执；执行器 → 决策块 → common_result_exit 封存；同步/异步路径；author_result 对规则技能只排版不改结论；批量逐份结论。
- PR4 创建界面与门禁：② 识别与标准来源；③ “评分规则”标签（概要、去确认、规则旁问题、原处修改 + 一句话改前后对照、搜索/筛选/章节、试算面板）；④ 试跑核对（结论卡、待人工判断、查看原文 / 有问题、对照例子按新规则重算与需重跑提示）；发布窗口并入检查；创建助手 27b 任务：起草规则+问题、一句话改（基于 revision 与规则 id 的局部变更）。
- PR5 结果、批量、详情：结果页结论卡 + 得分/满分 + 依据侧栏 + 怎么算的 + 补充说明；批量统计（等级份数、待人工判断、未完成分开；缺陷涉及病历数/次数；可筛选、只重跑失败、导出）；详情页“评分规则”标签按版本只读。

## 验收

- 单测：PR 内各自；涉及共用代码/前端跑全量（按 feedback_merge_test_scope）。
- 27b 实测（上线前）：起草规则 7 类×3；问题标准 8 份×3（机械错误平台 100% 拦截）；一句话改 6 种×3；A/B 各若干真实材料端到端；批量 100 份。
- 浏览器走查（我做）：以普通作者身份新建 A（复刻中间机技能 64635637 并跑托莱西单抗）、B（病历质控）、不良反应关联性；创建→试跑→发布→运行→批量→改规则→再发布；对照设计稿检查用词与交互。
- 中间机部署并用 70d43910 同样输入复跑对比。

## PR1 交付说明

### schema 定稿要点

- `Decision` 及所有嵌套模型均 `extra=forbid`，只接受 `decision/v1`。输入类型为 choice / boolean / number / datetime / events；events 只允许一层标量子字段。数值不接受字符串、布尔值或非有限数。选项未写 `value` 时使用选项 id，写了则使用该标量值，不使用 label。
- 所有输入、计算、check、manual、计算表行和结论表行都有 id / label，可带 group / basis.author_text / basis.quote。顶层执行对象和各表行 id 全局唯一；事件子字段、各输入选项、结论选项在各自范围唯一。结论选项 id `manual` 由系统保留。
- 条件的 JSON 形式为 `{"all":[...]}` / `{"any":[...]}` / `{"not":...}` / `{"op":"gte","left":{"ref":"total"},"right":{"literal":70}}` / `{"state_is":"economy","status":"absent"}`。all / any 不允许空列表。没有表达式字符串或代码执行能力；时间比较先用 elapsed，再比较数值。
- select 和 conclusion 声明 `disjoint` 或 `first_match`，每行显式 id / label；select 产出数值。sum 为 terms 的加权和加 init，再依次应用 min / max；类别最多扣分通过独立的 sum.max 表达。count 选择 `of` 事件列表（可带 where）或 `refs` 是否引用列表，不能两者兼用。elapsed 支持 minutes / hours / days 和可选 each。

### 引用寻址与事实接口

- 输入与单值计算：`input_id` / `calculation_id`；check 只能引用 `check_id.hit`、`check_id.hit_count`、`check_id.unknown_count`，不能裸引用 check id。
- `each: events_id` 的 check / elapsed，以及 `of: events_id` 的 count.where 中，`events_id.field_id` 引用当前事件的子字段。逐事件 elapsed 的计算 id 只能在同一事件范围引用，不能直接当作全局标量求和。禁止索引、任意深层路径和隐式命名空间。依赖按 DAG 排序，支持前向引用。
- 每项事实为 `{"status":"value","value":...,"sources":[...]}`；事件输入的 value 是事件 Fact 列表，每个事件的 value 再将子字段 id 映射到 Fact。例如：`{"copies":{"status":"value","value":[{"status":"value","value":{"duplicate":{"status":"value","value":true,"sources":[]}},"sources":[]}],"sources":[]}}`。未知的整次事件仍用相同 Fact 结构和相应 status 提交。
- 公开纯 API：`validate(decision) -> {valid, errors, hints}`，每条问题带 code / id / path / 中文 message；数值反例附 witness，重叠另有 row_ids。`execute(decision, facts)` 对阻断规则错误抛出 `ValueError(report)`；未知事实产出待人工结果。多写输入 id 会拒绝，漏交输入/子字段按 incomplete，格式错误按未知。
- 输出包含 conclusion(id / label / reasons)、calculations（标量或逐事件列表，未知为 null）、calculation_details（状态与原因）、checks、trace、rules_hash、executor_version。trace 带 node_id、行 id、零起始 event_index、操作数/结果、原始状态/出处、默认值依据与原因。

### 状态语义

- 五种事实状态：value 有值、absent 确认没有、incomplete 没查完、unreadable 看不清、conflict 相互矛盾。`state_is` 检查原始提交状态，默认值不改写它。
- `missing.use_value` 必须明确写 statuses（仅 absent / incomplete）、value、非空 basis；只在声明的状态使用。conflict / unreadable 永不套默认值。整份事件列表默认值只允许 `[]`，且必须按标准明确声明适用缺失状态。
- 三值逻辑：假且未知为假，真或未知为真，其余按未知传播。first_match 前行未知立即转人工；互斥表有未知行时不假定它不命中。结论未命中或重复命中转人工。manual 条件命中/未知均转人工，但所有计算先独立完成，保留可算出的分数。
- check.hit 为三值“至少命中一次”，hit_count 是**已确认命中次数**，unknown_count 是未核清事件数；整份事件列表未知时 unknown_count 为 null。只要 unknown_count 不为 0，引用 hit_count 进行计算就返回未知，不能把已确认次数冒充总次数。hit_count / unknown_count 原值仍在输出保留用于说明。
- 时间要求完整日期和至少小时、分钟；声明 second 时实际值必须含秒。只有日期或声明 day / hour 均不补齐时刻。带时区统一 UTC，无时区按共同墙上时间，混用返回未知，不读取机器时区；按完整时间差计算（支持微秒），不按日期截断。内部使用固定 80 位 Decimal 上下文；输出普通 JSON 数值，后续计算不读取已转成浮点的展示值。

### 静态检查边界与验收

- 常量：MAX_INPUTS=64（含事件子字段）、MAX_ROWS=256（所有表合计）、MAX_COMBINATIONS=4096、MAX_NODES=4096、MAX_DEPTH=40。超过输入/行数/结构规模为阻断；超过穷举组合数为“未能证明”提示。
- 按比较变量分割数值端点与开区间，联合声明域和 integer 限定，穷举多变量区间格与有限选项组合，检查空档、互斥重叠、首个命中遮蔽；选档的有限输出集合不被填成连续区间。能在上限内展开的独立有限加权和保留离散取值。
- 状态条件、跨变量比较、关联变量组合、超过上限的组合不声称已完整证明。算术推导范围只用于保守覆盖证明，无法证明可达的反例报“未能证明”提示，避免误拦合法离散分值。还会固定提示未能证明规则是否忠于原文、出处和提取是否真实；`valid=true` 只表示没有发现阻断错误，不能替代作者确认。
- 七类 JSON 样例（六份可执行、一份故意漏写肾功能 15～30）及六份问题规则；人工期望覆盖分数两侧/端点、恰好 48h 与 +1min、跨日、零次与多次事件、封顶、否决、缺资料与未知传播。样例是合成验收标准，不是已验证的临床标准。
- 已知限制：不做任意公式、自动单位换算、嵌套事件、任意脚本、跨运行计算；不验证临床翻译或出处真实性。PR1 不接模型、数据库、网络、运行时、创建流程、前端或 check_runner。
- PR2 必须沿用同一规范化哈希：schema 校验并补默认值、去掉 null 可选字段、对象键排序、保留数组顺序、UTF-8 紧凑 JSON 的 sha256（含展示信息与依据）；拒绝不支持版本。确认/试跑绑定此哈希，原始文件字节哈希如需要另存，不能混淆。
- PR3 必须先做来源及覆盖核验再提交事实，保留原始状态与事件索引、冻结输入及规则；不得把 missing key 自动变成 absent，也不得丢掉 unknown_count。冻结计算结果/trace/hash/执行器版本，人工改判另存；来源错误、执行未完成与待人工判断分别处理。是否将某类“未能证明”提示列为发布门禁属于后续产品策略，PR1 不扩大为全局发布策略。
- PR1 本地验证：从当前工作区根使用 `PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-rules1/backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_decision_rules -v`，66 项测试通过；已单独确认 `app.__file__` 指向本工作区。未做真实材料或浏览器验证。初期运行触发了旧测试包的隐式隔离 Redis / 测试库初始化；定位后仅为本套单独模块命令跳过该初始化（混合测试和 discovery 保持原行为），最终命令通过，并断言未导入平台 config / database / test_env。

## PR2 交付说明

### 范围与保存语义

- 后端接线，不调用模型，不新增数据库表/列、不改测试入口。复用 `authoring_form_drafts.form_json`、`generation_json`、`assist_json`、`authoring_examples` 和 `general_runs.trace_json`。
- 规则正文唯一来源是包内规范化 `rules/decision.json`。规范化/默认值/别名/sha256 完全沿用 PR1 `decision_rules.common.data / rules_hash`。导入也要求规范化字节，不接受“文件内容与声明不一致”或缺文件、无声明的规则文件。
- 表单 `author_shape` 及其确认机制保持原逻辑；规则确认是独立字段。每次规则/问题写入遵循 revision CAS；改变规则或问题会移除旧规则确认。当前 revision 的 prepared/generation 不再有效，历史 generation 作为追溯/恢复锚点保留；旧试跑标记 `stale: true`。
- 完整表单 PUT 不能伪造规则确认：服务端仅保留同规则哈希、同问题哈希的原确认。首次创建时丢弃客户端携带的规则确认。只有确认端点能生成确认。

### PR4 字段与 API 契约

在 `AuthoringFormInput`（ability 表单）中新增：

| 字段 | 类型 / 含义 |
| --- | --- |
| `decision` | `Decision \| null`，PR1 `decision/v1`；无规则时可省略 |
| `questions` | `DecisionQuestion[]`，默认 `[]`，最多 256 个；id 唯一 |
| `questions[].id` | 非空字符串，最多 128 字符 |
| `questions[].rule_id` | 可空字符串，关联规则 id，最多 128 字符 |
| `questions[].path` | 可空字符串，关联规则位置，最多 512 字符；与 rule_id 至少提供一个 |
| `questions[].question` | 非空问题文本，最多 4000 字符 |
| `questions[].quote` | 非空作者原话，最多 4000 字符 |
| `questions[].options` | 字符串数组，默认空，最多 30 项；不预选 |
| `questions[].status` | `open / answered / skipped`，默认 `open` |
| `questions[].answer` | 可空字符串，最多 4000 字符；answered 必须提供非空答案，其他状态必须为空 |
| `decision_confirmation` | 服务端生成的确认对象或空；规则/问题改变后为空 |
| `decision_confirmation.rules_hash` | PR1 规范化规则哈希，64 位小写十六进制 |
| `decision_confirmation.questions_hash` | 完整问题数组（含状态/答案）的规范化 JSON sha256 |
| `decision_confirmation.confirmed_by` | 服务端写入的当前作者 user_id |
| `decision_confirmation.confirmed_at` | 服务端写入的 UTC ISO 时间 |

无规则的旧表单不会多出上述可选 JSON 字段。表单详情/写入响应另有：

- `decision_hash: string | null`：当前规则规范化哈希。
- `decision_confirmed: boolean`：当前规则与当前问题的确认是否有效。
- `decision_validation: {valid: boolean, errors: Issue[], hints: Issue[]}`：直接沿用 PR1；Issue 包含 `code / id / path / message`，以及验证器可能附带的反例等字段。结构/schema 错误由请求校验返回 422；可解析但有机械阻断错误的规则仍可保存并返回 errors/hints。

路由前缀 `/api/v1/general-authoring`；均为当前草稿作者写入、正常 `ok(data)` 返回完整表单详情：

| 方法与路径 | 请求体 |
| --- | --- |
| `PUT /forms/{form_draft_id}/decision` | `{expected_revision: int >= 0, decision?: Decision \| null, questions?: DecisionQuestion[]}`；整体保存/清空规则与问题 |
| `PUT /forms/{form_draft_id}/decision/questions/{question_id}` | `{expected_revision, status: "answered" \| "skipped", answer?: string \| null}` |
| `POST /forms/{form_draft_id}/decision/confirm` | `{expected_revision, rules_hash}`；前端必须带刚刚核对的哈希 |

每次成功写入返回 `revision + 1`；旧 revision 返回 409；不存在/非本人草稿 404；错误规则或未回答问题确认返回 422；确认的规则哈希已改变返回 409。`skipped` 表示稍后处理，仍算未回答，不能靠跳过进入确认/发布。

版本 API（沿用版本文件查看的编辑者/管理员权限）：

- `GET /api/v1/skills/{skill_id}/versions/{version_id}/decision` → `{decision: Decision | null}`；只读取该精确版本快照；缺失、篡改、错误声明/执行器不支持则返回明确中文 422。
- `GET /api/v1/skills/{skill_id}/versions/{version_id}/decision/publish-gate` → `{ready: bool, items: [{code, passed, message}], mismatched_example_ids?: string[]}`。规则项使用中文结果，并叠加现有病历管理员核对结果。无规则时规则门禁不生效。

### 包、版本与发布门禁

- 编译后的 `output_schema.decision_rules` 只含 `{schema_version: "decision/v1", path: "rules/decision.json", sha256, executor_version: "decision-executor/1.0.0"}`；不含规则正文。包声明用于本地包导入还原相同指针。SKILL.md 不添加规则表；原作者正文按原逻辑保留。
- `authoring_meta.form_source.decision_authoring` 保存 `{questions, confirmation}`，不重复保存规则正文。内容发布 codec 接受并保留这份作者信息；离线校验器保持 stdlib-only，检查规则声明、规范化文件字节与哈希，平台导入/发布执行完整 PR1 校验。
- 快照、目录 ZIP 导出/本地导入、内容发布/部署都携带 rules 文件。修改规则后重新计算包声明与 checksums；修改已发布/历史版本须从精确快照带回规则和问题，规则确认清空；保留旧运行设置的编辑路径只更新规则指针，不能继续复制旧规则哈希。
- 统一历史读取函数：`decision_rules_lifecycle.read_version_rules(conn, skill_id=..., version_id=...)`。核对精确版本身份、快照声明、文件条目 sha256、PR1 规范化哈希及完整规则校验；不回退“最新版本”或活动包。
- Docker/nsjail 的 `/skill` 都使用一次性文件视图；排除整个 `rules/` 及软链接别名，退出清理。规则目录被识别为支持的 bundle，走工具运行协议；不支持的 schema/executor 版本在执行前用中文拒绝。
- 所有实际发布路径经既有 `assert_child_completion_contract → decision_rules_lifecycle.assert_publish_ready`：普通发布/保存后发布、内容部署发布、回滚、市场 listing、告警恢复提升共用；Markdown/本地包携规则创建版本时强制为草稿，不能走隐式自动发布。

规则版本必须同时满足（hints 不阻断）：

1. 文件/哈希/PR1 机械规则校验通过：`rules_valid`。
2. 作者确认绑定当前规则哈希与当前完整问题哈希：`rules_confirmed`。
3. 所有问题已回答（open、skipped 均未完成）：`questions_answered`。
4. 当前精确候选至少一份实际材料试跑已确认：`actual_trial_confirmed`。复用 `assist_json.trial_rounds[].runs[]` 的 `verdict: right`，服务端绑定新增 `rules_hash`，要求非 stale；复查同作者、同 skill、同 version 的成功 `studio_eval` 运行，以及下述 PR3 host 证据。
5. 全部未归档对照例子与当前候选运行所得结论一致：`examples_match`。按例子的持久化 `input_json` 对照运行 `inputs_json`，并核对同版本/同规则哈希/候选指纹和 host 证明；缺运行、缺证明、缺期望结论或结论不同均未满足。现有例子的“启用”语义为 `archived_at IS NULL`。
6. 病历继续执行已有 `assert_encounter_publish_ready` 管理员原文核对门禁，不放宽其要求。

中文提示包括“请先确认当前评分规则”“请用当前版本和实际材料试跑，再核对结果”“对照例子有变化或还没核对，请先处理”“还需要管理员核对病历内容和原文”。

### PR3 接口及当前边界

PR3 必须在 `general_runs.trace_json.decision_trial` 写入 host 冻结的计算/材料证据，不能来自模型自报或前端请求：

```json
{
  "schema_version": "decision_trial/v1",
  "rules_hash": "PR1规范化规则哈希",
  "version_hash": "decision_rules_lifecycle.version_fingerprint(version)",
  "executor_version": "decision-executor/1.0.0",
  "actual_material": true,
  "sources_verified": true,
  "completed": true,
  "conclusion": "与对照例子expected_json.conclusion同口径的正式结论文字"
}
```

`version_fingerprint` 绑定该候选的输入/输出/技能配置、工具/策略/证据声明、正文、运行协议及已冻结附件摘要；不绑定发布状态或时间。运行还须为同精确版本、成功的 `studio_eval`，有实际输入。作者确认通过既有试跑核对入口存储；不接受前端自填 `rules_hash / stale`。任何 host 数据缺失/损坏、未完成运行或文本结论均不能冒充通过。

- **Now（本 PR）**：规则草稿、确认、包/精确版本生命周期、隐藏文件、不支持版本拒绝、发布判定与 PR3 证据契约。
- **Later（PR3）**：事实提交、来源和覆盖核验、真实 host 计算及冻结、对照例子重算/事实变化后重读、把实际试跑证据接入上述契约。当前没有这些数据时发布被明确阻断；未做真实材料模型运行或浏览器验收。
- **Later（PR4/PR5）**：创建/展示界面与正式结果呈现；本 PR 不改前端。
- **Not needed**：新规则服务、数据库迁移、新调度、check_runner 改造、模型复算校验。

### 修改文件

- API / schemas：`backend/app/api/v1/{general_authoring,skills}.py`、`backend/app/schemas/{authoring_form,general_authoring,decision_declaration}.py`。
- 草稿/编译/包：`backend/app/services/{authoring_form_service,authoring_form_assembler,authoring_form_compile_service,authoring_assist_store,general_authoring_service,authoring_bundle_asset_service,local_skill_package_service}.py`。
- 版本/发布：`backend/app/services/{decision_rules_lifecycle,skill_snapshot_service,general_skill_release_codec,content_deployment_service,skill_service}.py`、`backend/app/services/skill_normalizer/publish_gate.py`。
- 执行前兼容性/文件视图：`backend/app/services/{compatibility_scanner,sandbox_backend_adapter,general_agent_runtime_service,deep_agent_tool_runtime_service,general_task_service}.py`。
- 新测试：`backend/tests/unit/test_decision_rules_lifecycle.py`、`backend/tests/unit/test_decision_rules_lifecycle_pg.py`；本计划末尾。

### 验证

最终 32 个相关测试模块，共 **786 项测试全部通过**（50.127 秒）；`git diff --check` 通过。覆盖 PR1、草稿/接口/CAS、编译/重编译/删除规则、独立 shape 机制、快照篡改/精确版本、A 遴选 fixture 全往返、导入后已发布版本重新编辑、完整内容发布/部署规则往返、发布门禁正反例、现有病历核对门禁、离线 codec、checksums 以及 Docker/nsjail 规则文件隔离。

只使用现有隔离测试基建及本机测试库，测试中的运行证据为合成 host 契约数据，不是真实模型试跑通过证明。没有访问模型、没有改全局测试入口、没有提交。最初运行现有内容发布 DOM 测试时发现本工作树未安装前端依赖，已通过该测试原有的 `FRONTEND_TEST_NODE_MODULES` 参数使用主工作区现有依赖；不安装依赖或改前端文件。

复跑（工作区根，工作区 Python 代码优先）：

```bash
FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
PYTHONPYCACHEPREFIX=/tmp/pycache-r2 \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-rules2/backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_decision_rules_lifecycle \
  backend.tests.unit.test_decision_rules_lifecycle_pg \
  backend.tests.unit.test_decision_rules \
  backend.tests.unit.test_authoring_form_service \
  backend.tests.unit.test_authoring_form_pg \
  backend.tests.unit.test_authoring_form_assembler \
  backend.tests.unit.test_authoring_form_compile_pg \
  backend.tests.unit.test_authoring_form_analysis_pg \
  backend.tests.unit.test_authoring_assist_store_pg \
  backend.tests.unit.test_authoring_form_trial_pg \
  backend.tests.unit.test_authoring_examples_pg \
  backend.tests.unit.test_general_authoring_session \
  backend.tests.unit.test_general_authoring_service \
  backend.tests.unit.test_general_task_model_route \
  backend.tests.unit.test_general_task_service_terminal_race \
  backend.tests.unit.test_deep_agent_runtime \
  backend.tests.unit.test_general_skill_release_codec \
  backend.tests.unit.test_local_skill_package_service \
  backend.tests.unit.test_skill_snapshot_service \
  backend.tests.unit.test_authoring_bundle_assets \
  backend.tests.unit.test_sandbox_adapter \
  backend.tests.unit.test_github_import \
  backend.tests.unit.test_content_release_contract \
  backend.tests.unit.test_content_release_service \
  backend.tests.unit.test_content_release_general_export \
  backend.tests.unit.test_content_release_general_pr5 \
  backend.tests.unit.test_content_deployment_service \
  backend.tests.unit.test_publish_gate_errors \
  backend.tests.unit.test_publish_preflight_columns \
  backend.tests.unit.test_publish_patient_record_trial \
  backend.tests.unit.test_skill_normalizer_publish_readiness \
  backend.tests.unit.test_external_profile_publish_prI -v
```

## PR3 交付说明

### 范围与运行口径

- 实现后端运行接线，不新增表/列，不改全局测试入口，不调用真实模型。规则仍只从 PR2 声明指向的包文件读取并核对规范化哈希、schema 和 executor 版本。
- `submit_decision_inputs` 是内部事实工具，与 author_result 的 `submit_result`（整理结果样子）不同。仅为带声明的版本注册；模型只看到 inputs 的取值要求、中文说明、单位、选项和时间含义，不获得计算表。多次提交按输入 id 整项覆盖，其余项保留：补交一项不会抹去已交事实；事件列表作为该项整体替换，避免重复事件被重复计数。
- `source=user_field` 不出现在模型工具 schema 中，宿主按 `binding`（未写时使用输入 id）从冻结 `general_runs.inputs_json.general_input` 绑定；没有 general_input 时从 inputs_json 根绑定。支持字典点路径，不猜测值、不让模型填。
- Fact 为 `{status,value,sources}`；status 为 `value/absent/incomplete/unreadable/conflict`。`sources[]` 为 `{source_ref,quote?,subrange?:{start,end}}`。事件 value 为事件 Fact 列表，每个事件 value 为子字段 Fact 字典，继承最近的事件/父项出处；事件索引为零起始。
- 来源核验采用现有 evidence floor 的宿主回执身份、病历 `_record_ref` 和实际交付区间、registry 的 sent windows；候选、准备但未发送、外运行引用、未读区间、原文不符均拒绝。文本本次正文编号 `run_input`；上传工具每次真实返回内容附 `decision_source_ref`，只覆盖该次返回文本。`evidence=user_value` 不要求出处；user_field 直接使用宿主输入。
- 无效出处/错误事实格式/错误取值 → `unreadable`，不套缺资料默认值；漏交 → `incomplete`，是否按默认值完全由 PR1 明文规则决定，绝不补成 `absent`。保留事件 `hit_count/unknown_count`。
- 统一 common_result_exit 外层涵盖旧检查器和 check_items 的提前返回，先核验现有结果，再计算/添加决策块，最后重新签封；后续终结写入只采用有效签封且规则哈希、精确版本候选指纹匹配的宿主结果。决策块属于原有 `output/output_object` 哈希范围。
- 同步与异步 general_task 两处均持久化决策对象；streamed skill run 的结构化持久化标记也覆盖。运行时裁剪后的 version_meta 另外携带宿主从完整版本计算的候选指纹，避免丢失 agent_policy 等字段导致终结处误判并丢失已交事实。
- encounter 继续使用 skill_loop_v1 的材料准备、读取与发送观察；一份病历一个决策对象，不执行逐药品决策 fanout。规则路径不要求模型再提交旧 finding/ledger 报告；正文是补充说明，正式结论由宿主计算。表格批量在 prepare 和结果采用处明确以中文拒绝。

### PR4 / PR5：结果对象字段契约

`general_runs.output_object_json` / 运行详情 `output_object.decision`（病历批量明细为 `items[].decision`）：

| 字段 | 类型与含义 |
| --- | --- |
| `schema_version` | 固定 `decision_result/v1` |
| `run_id / skill_version_id` | 绑定的宿主运行与精确技能版本 |
| `rules_hash / executor_version / version_hash` | PR1 规则规范化哈希、执行器版本、完整候选指纹 |
| `rules` | 本次已核验并冻结的完整 `decision/v1`；标签、单位、依据、规则明细和展示范围从这里读；不发送给事实提取模型 |
| `conclusion` | `{id,label,reasons:string[]}`；id=`manual` 为待人工判断；唯一正式计算结论 |
| `calculations` | `{[calculation_id]: number \| null \| array}`，未知为 null；逐事件计算为数组 |
| `calculation_details` | `{[calculation_id]:{status:"value"\|"unknown",reasons:string[]}}` |
| `checks` | PR1 原样 `{[check_id]:{hit,hit_count,unknown_count,reasons,...}}`；hit 可为 null，unknown_count 可为 null；不得把已确认次数当完整次数 |
| `trace` | PR1 完整计算步骤；含 node_id、row_id、event_index、操作数、默认值依据、结果与原因 |
| `source_catalog` | `{[source_ref]:Source[]}`，宿主核对过的实际交付片段及原有定位信息；含 excerpt/start/end，上传材料附 file_id；只冻结已交付内容，PR4/PR5 可直接定位原文 |
| `accepted_facts` | `{[input_id]:Fact}`，宿主核验后的完整事实快照，含漏交项和事件子项 |
| `input_audit` | `[{input_id,reported,accepted,degradation_reason}]`；reported 为模型提交原值或 null，accepted 为宿主接受的 Fact；事件路径如 `copies[0].duplicate`、`copies[0]`；user_field 的 accepted 来自运行输入 |
| `input_signature` | 提取定义快照，含 id/类型/含义/说明/选项/单位/来源绑定及事件子字段；不含评分表或缺资料默认分 |
| `submission_count` | 成功事实提交次数；0 表示未调用事实工具 |
| `sources_verified` | 是否没有事实缺交、格式或出处降级；不证明模型对原文理解正确 |
| `actual_material` | 是否存在本次正文、真实读取文本、病历交付区间或资料交付回执；仅创建病历 reader 不算交付 |
| `completed` | 宿主计算时运行是否成功；业务待人工与技术失败分开，最终仍须结合运行 status |
| `supplementary_output` | 模型补充说明原文（经过既有底线处理），不参与正式结论/数字 |

正文 `output` 以宿主“结论 + 最后两项可计算的求和结果 + 待人工原因”开头，后附“补充说明（不参与评分）”。全部计算值仍在 decision 中。病历外壳为 `{schema_version:"decision_record/v1",encounter_ref:{encounter_id,version_id},decision,...}`；其他结果保留原对象并附 decision。

`author_result` 对规则技能不再调用模型重选结论/总分：结论直接取宿主值；字段 key 或 label 与计算 id/label 对应时填入计算值；说明保存在 notes 或首个 section。未能匹配的字段留空，不推测其业务含义。人工改判沿用独立 `result_edits`，有效视图覆盖 `author_result`，原 `output_object.decision` 和原计算值不改写。

### 试跑证明、对照例子与门禁

- 每次封存时在 `trace.decision_trial` 写入 PR2 契约及 `fact_snapshot`；通用 trace 写库时投影至 `general_runs.trace_json.decision_trial`。事实快照也在签封 decision 中，门禁比对投影与签封原值，不接受孤立的 trace 自报。
- `fact_snapshot` 为 `{schema_version:"decision_facts/v1",inputs,input_signature,rules_hash,sources_verified,completed,conclusion,calculations}`。
- 保存对照例子时服务端从已签封的成功试跑生成 `expected_json.decision_facts`；核对客户端 input 与该运行的冻结 inputs_json 一致，不接受自带事实快照。作者的人工期望仍保留在 `expected_json.conclusion`。
- 服务函数 `decision_runtime_service.recompute_example(snapshot,new_rules,expected=None)`：兼容时返回 `{status:"recomputed",previous_conclusion,conclusion_changed,calculations_changed,result:PR1结果}`；提取定义变化或快照缺字段/事件子字段时返回 `{status:"needs_trial",message}`。只重算，不改例子期望或原运行，不调用模型。
- PR2 实际试跑门禁核对成功 studio_eval、精确版本、当前规则哈希/候选指纹/执行器版本、真实材料、来源核验、签封 decision 与 fact_snapshot。对照例子有快照时，先验证源运行身份/签封及快照一致，再用新规则重算；输入语义变化或结论不同阻断。旧例子无快照时仍须有当前版本的有效宿主试跑，不凭旧模型文字放行。病历管理员原文核对门禁不变。

### 批量投影与 PR5 接线点

现有 `batch_check_service.summary` / 批量结果读取响应增加可选 `decision_projection`：

```json
{
  "schema_version": "decision_batch/v1",
  "total": 3,
  "completed": 2,
  "manual": 1,
  "unfinished": 1,
  "conclusions": {"a": {"label": "甲级", "count": 1}},
  "checks": {"copy": {"label": "复制雷同", "category": null, "records": 2, "occurrences": 4, "unknown_records": 0}}
}
```

- `completed` 包含业务待人工；`manual` 不重复放入 conclusions；`unfinished` 包含技术失败、取消、未跑、无有效签封结果。全部失败的规则批量仍提供投影。没有规则的普通批量不新增此字段。
- `checks[].records` 统计有确认命中的病历份数，`occurrences` 累加已确认发生次数；未核清另记 `unknown_records`。不跨病历去重、不把未知计为零次。
- PR4：接事实快照/重算服务和试跑核对界面；规则版本只读 API 继续沿用 PR2。PR5：展示 decision 结论、计算明细和出处、人工改判视图；批量卡片/筛选消费 decision_projection 和 items[].decision。
- PR5 Word：`batch_report_service` 调用同一 `batch_check_service.summary`，以 `decision_projection` 的宿主数值直接填表，模型只写说明文字；本 PR 不改报告生成链路，尚未接 Word 模板。现有旧报告数字不作为规则批量的统计权威。
- Not needed：新规则服务、数据库迁移、新调度、沙箱权限扩张、表格检查器扩展、模型复算。

### PR3 验证结果

- 按引用本次共享模块的测试范围跑了 250 个现有/新增测试模块：**4103 项，4097 通过、6 项沿原条件跳过**（293.096 秒）。日志：`/tmp/r3-related-tests-fixed.log`。
- 在最终事件快照检查、病历正式 `patient_record_report` 声明和宿主待人工标记落地后，再跑 21 个直接相关模块：**325 项全部通过**（37.473 秒）。日志：`/tmp/r3-verified-final.log`。
- 新增 `backend/tests/unit/test_decision_runtime.py`：A 的真实工具循环和同步/异步写库、B 的 skill_loop 真实病历读取回执及同步/异步写库（正常/缺交/坏出处）、模型正文与宿主结论冲突、按项补交、宿主 user_field/事件列表、已发送区间与未读原文、签封篡改、对照例子保存/重算/输入变化、独立人工改判、3 份持久化批量（含技术失败/待人工/篡改）、不支持执行器拒绝、普通技能回归和表格入口拒绝。复用现有 fixture、fake model 与测试库基建。
- 更新 PR2 的 `test_decision_rules_lifecycle_pg`：试跑门禁用真实宿主计算/签封替代合成 trace 自报。既有真实发布、生命周期、普通技能、工具权限、材料回执、表格与批量回归均包含在上述执行范围。
- 测试启动遇到默认测试库旧夹具的无效时间值、临时 DSN 叠加 search_path、并发 schema 迁移锁干扰；失败轮次未计作通过。最终定向轮次通过现有 `TEST_PG_DSN` / `_ensure_test_database` 使用一次性 `_test` 数据库并串行执行，运行后删除该次测试数据库；不修改默认库旧数据，不修改全局测试入口。部分前端 DOM 回归临时复用主工作区 node_modules，结束已移除临时链接。
- `git diff --check` 通过；无 commit/push/merge/release，无真实模型调用，无生产数据变更。真实材料模型试跑和浏览器验收仍属后续上线验收，不冒充本 PR 已通过证据。
