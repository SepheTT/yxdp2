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

## PR5 交付说明

### 完成条件与范围

- Now：画面 9 单份结果、画面 10 病历批量结果及汇总、画面 11 精确版本评分规则只读展示。正式结论、数字、命中次数全部读取 PR3 的 `output_object.decision`；人工改判来自独立 `result_edits` 的有效 `author_result`，不重跑执行器、不让模型重新判断。
- 基于 `61420beaa`，分支 `feat/decision-rules-results`。不改 `skill-studio/authoring-v3/`、创建/发布流程、全局测试入口、模型路由或规则执行语义；不提交 `node_modules` 链接，不 commit。
- 已核对的缺口：原结果壳不消费决策块；补充说明原被塞进首节且丢失出处；批量页没有规则统计/问题筛选/显式核对进度；Word 原由模型生成整份文件。分别在展示投影、独立核对元数据、Word 宿主组装处关闭这些缺口。

### 界面对照与退场清单

| 画面 | 已交付 |
| --- | --- |
| 9 使用者运行结果 | 对象与本次评价、宿主结论卡、具体条件理由、待人工时的已确认部分与待核项；缺资料采用默认值的实际原因/标准依据；评分项及满分/上限、文档名与页码可打开现有原文侧栏；质控只展开问题与待人工项，正常项折叠计数及时间明细可抽查；时间起点/终点/相隔/标准要求；“怎么算的”和“补充评价说明（不参与评分）”默认收起；人工改判优先，系统原值与依据保留。 |
| 10 病历批量 | 总份数/已完成/待人工/未完成分列；每个等级含零份卡片；点击结论份数、问题涉及份数和下拉菜单筛选；问题中文名为主，次数与尚未核清份数分开；解释一份病历可涉及多个问题；病历明细的待处理事项、未核对/已核对；只重跑现有失败/未运行项，保留业务待人工和已完成结果；按当前筛选导出；筛选条件随本页刷新保留；Word 固定统计表与单独说明段。 |
| 11 能力详情评分规则 | 仅声明规则的版本显示“评分规则”标签；复用顶部版本选择器与 PR2 精确版本 GET；材料查找内容（含事件子字段）、评分/扣分与每类上限、等级/建议与单项否决、待人工规则，按标准章节分块；搜索和章节筛选；历史版本显示当前使用版本的发布日期，继续编辑沿用既有入口。 |

- 退场：规则结果不再以旧检查器/模型正文或作者首节充当正式结论；规则 Word 不再把正式统计表交给模型/沙箱生成。普通无规则能力继续使用其原有结果、批量和报告路径。
- `author_result_service._decision_shape` 只从宿主填结论/计算字段；补充文字按原 Markdown 标题保留分节，无标题时作为“补充评价说明”。新增 `supplementary_sections` 保存标题、原文、出处；匹配作者原有章节时复用其 key。出处从签封决策目录及本次已有知识出处映射，原引用文字保留，不为未知引用伪造来源。
- 规则转大白话的纯函数和只读组件集中在 `frontend/src/components/decision-rules/`，PR4 可复用 `presentation.ts`、`types.ts`、`DecisionRulesView.tsx`。支持区间开闭及反向比较、是否条件、选项中文名、首个满足条件、单项否决、缺资料默认值、上限与逐步计算说明；这些函数不执行规则或改变结果。

### 接口与持久化选择

- 复用 `GET /skills/{sid}/versions/{vid}/decision`，不新增规则读取接口。
- 现有 `GET /skill-runs/{rid}/result-view/items` 增加可选 `problem`，继续支持 `display / offset / limit`；规则响应包含同源 `decision_projection`，逐份增加 `decision / effective_conclusion / reviewed / reviewed_at / reviewed_by / review_hash`。已完成含业务待人工，未完成独立；有效人工改判进入结论卡、筛选、导出和 Word 统计，系统决策不改写。
- 现有 `GET /skill-runs/{rid}/result-view/export` 增加 `display / problem`，导出当前筛选且不受分页限制。规则 Excel 包含对象、结论、各计算分数、各质控问题的已确认次数和未核清说明、待人工原因、核对状态、系统原结论、出处。只筛选未完成/零行时仍用原精确版本定义保留列。旧病历导出入口同样消费该投影。
- 新增 `POST /skill-runs/{rid}/batch-check/items/{index}/review?stage=opened|complete&result_hash=...`。只允许批次执行者或管理员，沿用父运行与病历访问权限检查；未打开不可核对，查看者不能写入。`result_hash` 必须匹配用户实际读取的结果；当前结果变化返回 409。
- **不加表、不迁移 DB**：复用子运行 `general_runs.options_json._decision_review`，记录结果指纹、打开人/时间、完成人/时间。指纹绑定原始输出、author_result 与 result_edits 修订；重跑、结果变化或改判使旧核对状态失效。GET 不会把“已读”自动写成“已核对”。`run_view` 和规则批量行提供 `review_hash` 供上述操作校验。
- Word：`batch_report_service` 读取同一 `batch_check_service.summary().decision_projection`；宿主用 python-docx 插入总览、结论份数、问题涉及份数/发生次数/尚未核清份数表。模型仅收到统计并返回说明文字，无工具、无修改表格或生成文档的权限。普通报告仍走原链路。改判后的既有 Word 沿用“重新生成”入口更新。

### 改动文件

- 前端新增：`components/decision-rules/{types.ts,presentation.ts,DecisionRulesView.tsx,DecisionResultView.tsx,DecisionBatchResults.tsx,DecisionResults.dom.test.tsx}`。
- 前端接入：`components/skill-run/{RunResultRenderer.tsx,BatchCheckSummary.tsx,batch-check-types.ts}`、`components/result-view/AuthorResult.tsx`、`components/skills/{SkillDetailPage.tsx,SkillDetailPage.dom.test.tsx}`、`lib/api.ts`。
- 后端新增：`services/{decision_result_presentation,decision_review_service}.py`、`tests/unit/test_decision_results.py`。
- 后端接入：`api/v1/skill_runs.py`、`services/{author_result_service,skill_result_view_service,decision_runtime_service,batch_check_service,batch_check_export_service,batch_report_service}.py`。

### 验证结果

- 前端五个指定套件全部通过（均无跳过）：`test:result-visibility` 165、`test:run-ui-batch3` 32、`test:record-skill-path` 208、`test:ability-details` 36、`test:patient-records` 95，合计 536 次用例执行（套件间有重复）。
- 新增 `node --import tsx --test src/components/decision-rules/DecisionResults.dom.test.tsx`：10 项通过；涵盖确定/待人工/未完成结论、资料不足、人工改判、原文侧栏、时间与正常项折叠、规则搜索/章节、大白话区间开闭/首个满足/单项否决/默认值、批量筛选/导出/显式核对/保存失败、规则 Word 导出。详情页新增精确版本/历史发布日期与普通能力无规则标签测试，包含在上述套件内。
- `npx tsc --noEmit --incremental false` 通过（等价于要求的 noEmit 检查，避免生成增量文件）；`git diff --check` 通过。
- 后端分别在独立进程运行以下模块，合计 **142 项通过**：`test_decision_rules` 66、`test_decision_runtime` 17、`test_skill_result_view_pg` 6、`test_batch_report_service` 17、`test_batch_report_contract` 3、`test_batch_check_export` 12、`test_batch_check_summary_pg` 13、`test_decision_results` 8。
- 命令均使用用户指定工作区的 `PYTHONPATH`、`PYTHONPYCACHEPREFIX=/tmp/pycache-r5` 与主工作区现有虚拟环境；测试使用合成材料、fake model 和隔离 *_test 数据库/临时 schema。首次把多个 PG 模块放在同一进程时遇到既有 schema 初始化锁超时，后续缺表；改为逐模块独立进程后全部通过，未改全局测试基建。未读取 `.env`/密钥文件，未调用真实模型。

### 边界

- Now 完成：以上三处页面与结果投影、核对存储、筛选导出、Word 宿主统计。全部失败且版本规则快照可读取时也保留零份等级与完整导出列。
- Later：真实材料浏览器视觉验收、实际模型说明文字质量验证；本 PR 没有据此声称通过真实运行或浏览器验收。
- Not needed：新运行时、规则重算、模型/部署策略变更、新 DB 表、跨环境发布或新增基础设施。
- 规则未声明可展示的满分/上限时明确显示“标准未设满分”，不从本次得分反推；精确快照损坏/缺失时仍列出未完成病历并提示规则不可读取，无法核实列定义的导出明确拒绝，不回退到最新版本。旧运行已有的补充说明未追溯改写；没有保存的出处不会被补造。

## PR4a 交付说明

### 范围与复用

- 基于 `05d371a86`，分支 `feat/decision-rules-authoring-ui`。实现设计稿第 2 版画面 **1、2、3、4、5、8**；保留既有四步创建、ShapeConfirm、试跑与发布行为。不是具体 skill 的创建或接线，不新增业务 skill、runtime、数据库迁移、后台服务或全局模型策略。
- 已将指定 scratchpad 的第 2 版复制覆盖设计稿，逐字比对一致；原跟踪文件已经是同一内容，因此该 HTML 没有产生 Git 差异。
- 助手统一复用 `authoring_assist_service._call` 的精确创建助手路由、source audit 和两次格式重试。规则 schema、机械校验、试算分别复用 PR1 `Decision / validate / execute`，实际规则写入和确认复用 PR2 CAS 与确认接口。没有扩展 checker 或正式运行接线。

### 新增与调整接口

前缀 `/api/v1/general-authoring/forms/{form_draft_id}/decision`；当前作者权限，所有请求必须带 `expected_revision`。缺草稿/非本人 404，旧 revision 409；不会将旧建议套入新内容。

| 方法与后缀 | 输入 / 输出与写入边界 |
| --- | --- |
| `POST /identify` | `{expected_revision}` → `{status, revision, has_fixed_rules, reason, source_file_ids, sources, assist}`；只保存识别记录，不改表单 revision。模型给出的文件 id 限于平台实际提供的来源。 |
| `POST /draft` | `{expected_revision, source: attachment/library/text, file_ids?, text?}` → `{status: done, draft}` / `{status: running}` / `{status: failed, message}`。保存进度、一次整理完整规则及问题，成功后调用 PR2 保存并返回新 revision。 |
| `POST /proposal` | `{expected_revision, target_id, instruction, question_id?}` → `{status, revision, target_id, instruction, decision, before, after, validation, affected_examples, assist}`；只保存建议，主机比较前后结构，拒绝目标之外的任何修改。`affected_examples=null` 表示目前不能可靠取得数量，绝不冒充 0。 |
| `POST /questions/{question_id}/answer` | `{expected_revision, answer}` → `{status: applied, draft}` 或上述修改建议。主机生成的“缺资料待人工判断”、时间含义确认可确定性应用；其他选项/自由文字均先生成对照，确认后才通过 PR2 PUT 写入。 |
| `POST /calculate` | `{expected_revision, decision, facts}` → 执行器结果加 `{explanation, scores}`。只读，无模型、无表单/试跑/确认写入；资料不足与正式结论分开。理由来自执行器实际采用的条件，并说明实际使用的缺资料处理办法。 |

- `PUT /decision` 保持 PR2 请求/响应契约；在原保存 owner 外加机械问题重整与已改内容标记。已消失的机械错误问题随原因一起撤下；仍存在的错误重新呈现，不能靠把问题标记为 answered 解除阻断。
- 原 `PUT /questions/{id}` 仍用于“先跳过”；`skipped` 保留为未回答。原 `/confirm`、精确版本 `/decision/publish-gate` 保持 PR2 服务端判定。
- 标准文本使用现有 `get_file_or_raise` ACL + `document_parsed_content_service` 当前解析正文；包括已核清结构的表格单元格文字，不重新触发 OCR。文本总量上限 **24000 字**，超限明确要求缩小范围，不静默截断。不读取客户端路径、脚本或配置文件作为标准。无可读正文/表格结构未核清时保留作者输入并给中文错误。

### 提示词与校验

- 位置：`backend/app/llm/prompts/decision_authoring/{identify,draft,change}.md`；输出 envelope 在 `backend/app/schemas/decision_authoring.py`，服务 owner 为 `decision_authoring_service.py`。
- 识别区分固定评分/定级/分类与开放性归纳判断，不把普通检查工作都改成评分工作。起草不得自行编写医院标准；所有展示节点的 `basis.quote` 必须能逐字定位到作者指定的标准正文，否则进入现有格式重试，仍不满足则保留输入、返回大白话错误。
- 问题 2–3 个选项、不预选，关联实际节点/路径，作者原话经过核对；模型不能预先把问题标为 answered。主机补充 validator 阻断问题、未说明的缺资料处理及时间含义确认。机械重叠/空档不会让可解析草稿丢失。
- 修改只允许目标节点及其内部结构，输出再次经过 PR1 schema 与 validator；前后对照由主机按实际规则生成，不采用模型自报的差异。完整语义、临床正确性仍须作者核对，PR1 hints 原样保留为提示。

### 界面状态机与画面对照

1. **画面 1 / 第②步**：已保存 → 识别（非固定标准不显示规则界面）→ 作者选择已上传文档 / 资料库 / 本院文字 / 暂存草稿 → 整理中 → 已保存规则或可重试失败。识别为固定标准但尚无标准时保留草稿，不通过生成入口绕过规则整理。
2. **画面 2 / 第③步**：有规则时步骤名为“确认规则和结果样子”，默认评分规则标签；结果样子保留整个既有编辑器。章节折叠、概要、待确认计数、搜索、全部/待确认/改过的筛选；长条件表有固定表头，概要不展开上百条文字，搜索会检查全部条件。已改内容标记与草稿一起保存。
3. **画面 3**：“去确认”清空筛选并展开对应卡片、滚动定位。显示作者原话、无预选选项、自由说明、先跳过。确定性回答立即保存；自由回答先展示原来/改后，确认后才更新节点和问题状态。未答与跳过均不能确认。
4. **画面 4**：原处显示标准原文和有类型的分数/条件/建议/缺资料控件；复杂条件只显示大白话，使用一句话改，不要求公式。助手建议可取消、确认；未保存的控件修改须先保存，避免一句话改覆盖本页手工修改。revision 冲突保留作者那句话，并提供读取最新内容后重新整理的操作。
5. **画面 5**：默认收起，明确标注示例数据；按输入生成选择、数字、时间、重复事件控件，每项有不清楚/确认没有/看不清/矛盾等状态；试算只调用只读接口。没有实际材料试跑数据时不会假称使用了上次材料，也不会记成正式试跑。
6. **画面 8**：保留发布名称、使用范围与版本说明，在现有窗口加载并显示 PR2 gate：未完成项展开并附直达操作、已完成项折叠计数、非阻断提示单列。确认发布前重新读取 gate；读取失败、未满足门禁不能发布。普通无规则创建界面和发布流程有原套件回归覆盖。

### 已知限制 / Now、Later、Not needed

- **Now**：上述画面和助手/CAS/问题处理/只读试算/发布检查。起草进度与结果保存在既有 `assist_json.decision_draft`，请求在服务器同步执行，离页后可回来读取已完成结果；进行中页面每 2 秒读取草稿。进程被中断不保证自动续跑，10 分钟后可显式重试，不引入独立任务基础设施。
- **Later / PR4b（依赖 PR3）**：画面 6、7 的实际材料结论核对、原文反馈、对照例子按新规则计算、影响数量、使用上次已核对的材料。当前 gate 缺少 PR3 的 host 证明时仍如实阻断，未伪造通过。
- **Later / PR5**：画面 9–11 的正式结果、批量统计与能力详情规则展示。
- **限制**：“提醒管理员”提供真实版本的管理员核对入口与转交说明，**不自动发送通知**；当前未发现可复用的创建发布提醒接口。标准中的图片/复杂图示没有新增识别能力，须提供可读取的标准正文。机械问题可自动撤下；作者提出的语义问题仍须明确回答。
- **Not needed**：新规则服务、任务队列/表、全局测试入口改造、全局模型政策变更、真实模型评测、正式运行/批量/Artifact 改造。没有读取环境或密钥文件，没有 commit，没有跟踪或提交 `frontend/node_modules` 软链接。

### 验证

- 后端 **153 项通过**：新增 `test_decision_authoring` 12 项（精确助手 fake 往返、格式重试、引文检查、validator 错误转问题、回答/局部建议、跨连接修改与 CAS、HTTP 权限与请求限制、试算只读、真实采用条件/缺资料说明、正文与表格读取）；并跑 PR1、PR2、现有创建助手/store、表单 service/PG 相关模块。
- `npm run test:authoring-forms` **253 项通过**，包括新增的 FormPage 规则标签与原结果编辑器集成回归。
- 新增 `DecisionRules.dom.test.tsx` **13 项通过**；新增 `decision-authoring-api.test.ts` **2 项通过**；现有 `ShapeConfirm.dom.test.tsx` **2 项通过**。覆盖无规则、来源选择、问题/跳过/自由说明、筛选、局部控件与一句话对照、revision 冲突与保留原话、120 条条件搜索、多类型试算、确认禁用、发布阻断/提示与发布前再检查。
- `npx tsc --noEmit`、`git diff --check` 通过。全部模型调用为 fake，后端数据库使用已有隔离测试基建；未运行真实模型或真实材料、未做浏览器视觉验收，不能据此宣称真实端到端已通过。

复跑：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache-r4 \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-rules4/backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_decision_authoring \
  backend.tests.unit.test_decision_rules \
  backend.tests.unit.test_decision_rules_lifecycle \
  backend.tests.unit.test_decision_rules_lifecycle_pg \
  backend.tests.unit.test_authoring_assist_service \
  backend.tests.unit.test_authoring_assist_store_pg \
  backend.tests.unit.test_authoring_form_service \
  backend.tests.unit.test_authoring_form_pg -v

cd frontend
npm run test:authoring-forms
npx tsx src/components/skill-studio/authoring-v3/DecisionRules.dom.test.tsx
npx tsx src/lib/decision-authoring-api.test.ts
npx tsx src/components/skill-studio/authoring-v3/ShapeConfirm.dom.test.tsx
npx tsc --noEmit
```

## 分块起草交付说明

### 目标、边界与接线

- 关闭的因果链：整份规则输出超过预算/单次长调用超时 → 改为小大纲、按条目分部分、宿主拼装；HTTP 不再等待模型输出。复用 PR1 schema/validator、PR2 `save_decision` 的 revision CAS、创建助手精确路由和逐次审计。没有新增业务 skill、runtime、数据库表、队列或服务，没有改全局模型策略/测试入口。
- 已读 `AGENTS.md` Required 标准、当前开发指南、`SKILL_CREATION_PROTOCOL.md` 与能力事实源索引。此次是用户明确授权的通用创建助手实现，不创建、迁移或接线具体 skill，具体 skill 库存/临床硬判定义 N/A；所需资料资产从指定本地文件读取并经现行 ACL/解析内容 owner 核实。实现范围就是本次用户列明的分块和后台方案。
- 退场：HTTP 内同步整稿起草已被替换。`DraftOutput` 仍登记并做请求构造回归，但产品起草入口不再调用它。identify 仍走原单次结构化调用（失败沿用一次格式重试）；change 改为只输出目标节点 `ChangeOutput.node`，宿主把节点合回全份规则，不再要求模型复制整份规则。客户端 proposal 响应仍是原来的完整可确认对照。

### 分块、拼装与证据

- 大纲 `OutlineOutput`：原章节/维度名、互不包含且不占用 `global_` 的前缀、满分、逐条名称、原文起止行及短引文；全局使用者输入、总分配置、结论表、转人工条件和全局问题。大纲调用只传一次带行号正文，不重复附整份正文。
- 表格单元格内换行规范为空格，保持每个物理表行一个源行。大纲每条的范围必须在所选快照内且引文能逐字定位；不会按字符硬截断标准。部分的源文由这些定位切片组成。
- 每次最多 **3 个条目或合计 1800 字原文**，先达到者触发再拆。保留原维度归属，分配独立子部分前缀。若单个条目的源文范围仍超过 1800 字，明确拒绝并要求大纲进一步列为独立检查项，不静默丢字或截断分档。
- 部分 `PartOutput`：逐条名称、inputs/calculations/checks、该部分 subtotal、问题。宿主检查条目清单、至少逐条有输入或检查、全部 id 前缀/唯一性、引用仅限本部分或大纲声明的全局输入、逐节点原文引文、问题指向实际节点。只传概览与本部分源文，不带其他部分源文/结果，不重复附本部分源文。
- 宿主合并所有成功部分，按原章节汇总小计并保留章节上限，生成总分 sum 的 terms 引用章节小计；结论、全局输入和转人工来自大纲。扣分规则由小计负权重加到原始分，不能由平台猜业务阈值。跑 PR1 validator，复用其错误转问题、缺资料/时间问题合并。机械错误仍可作为未确认草稿保存。
- 单次输出：大纲 **4000** token、每部分 **6000**、局部修改 **6000**；沿用精确 `general_capability_authoring_v1` 路由。传输超时上限 **180 秒**、该路径不叠加 provider transport retry；仍保留创建助手一次格式重试，每次真实请求均审计，避免原来的多层重试耗时。
- 不扩展 PR1 执行语义。原 validator 上限仍是输入含子字段 64、条件行 256；大标准超过上限会形成待确认问题，不假称可发布。指南中的比值公式不在现有有限算子能力内，提示词要求明确提问并保留人工输入，不得伪造离散评分替代公式。标准总字数上限仍为 24000。

### 后台机制与恢复

- 复用 `general_task_service._EXECUTOR`（现有创建/试跑调用的通用任务线程池模式），提交 `_background_draft`，后台另取 `get_conn()` 连接。相比新增 arq 任务，它无需增加 worker 部署/任务注册和 Redis 依赖，最贴近现有创建助手服务；不另建线程池。
- `assist.decision_draft` 保存标准快照、大纲、部分计划和逐部分结果，以及 `stage=outline/parts`、`done/total`、当前部分序号/名称、失败部分列表、request_id、revision、updated_at。请求持表单行锁领取任务，活跃任务防重；各阶段写入刷新进度时间，避免拿总耗时600秒误判长任务。
- 重试须同一 revision、来源和作者标准输入；复用冻结原文与大纲，跳过已完成部分。显式新起草可替换旧任务；每个检查点同时核对 request_id 与 revision，旧结果不能覆盖新编辑。
- 最终 `done` 进度和 PR2 规则 CAS 保存放在同一数据库事务。前端复用每2秒 GET 草稿轮询，显示“正在整理第 i/n 部分：××”，完成后进入③评分规则；失败列明部分与中文原因，提供“重试失败的部分”。离页/刷新可读回进度；进程中断不会自动重启付费调用，进度10分钟未刷新后可显式补跑，已完成部分保留。

### 改动文件

- 后端：`schemas/decision_authoring.py`、`services/decision_authoring_service.py`、新增 `services/decision_authoring_chunks.py`、`llm/client.py`、`llm/prompts/decision_authoring/{outline,part,change}.md`。
- 前端：`components/skill-studio/authoring-v3/DecisionSource.tsx`、`lib/api.ts`。
- 测试：新增 `tests/unit/test_decision_authoring_chunks.py`；调整 `tests/unit/test_decision_authoring.py`、`DecisionRules.dom.test.tsx`、`decision-authoring-api.test.ts`。此计划文件追加说明。不提交代码或 node_modules 链接，不读取两个 .env 文件。

### 自动验证

- 后端 **172 个不同用例通过**：`test_decision_authoring_chunks` 9、`test_decision_authoring` 12、`test_decision_rules` 66、`test_decision_rules_lifecycle` 7、`test_decision_rules_lifecycle_pg` 7、`test_authoring_assist_service` 20、`test_authoring_assist_store_pg` 4、`test_authoring_form_service` 14、`test_authoring_form_pg` 23、`test_llm_client_determinism` 10。相关 PG 模块逐进程串行，使用已有隔离测试基建，未改全局测试入口。
- 分块新增用例覆盖：大纲→多部分→拼装→validator→合并问题；只补跑失败部分；越界id/引用/引文拒绝；源范围和切分阈值；正文隔离；防重/旧revision冲突；真实线程池立即返回、后台独立连接并完成保存；局部改动不发送其他部分；真实 LLMClient 构造请求与输出预算/超时/无传输重试。
- 不依赖模型返回的请求构造检查覆盖五种输出模型；schema 字符数（ensure_ascii=False）：IdentifyOutput **397**、DraftOutput **16980**、ChangeOutput **15337**、OutlineOutput **12964**、PartOutput **14539**，全部 <30000，保留 `$defs` 不内联递归展开。
- `npm run test:authoring-forms` **270 项通过，0跳过**（新增后台恢复轮询、完成转③、失败部分与冻结来源重试）；`npx tsc --noEmit --incremental false` 与 `git diff --check` 通过。

### 指定资料的真实模型验收

- 脚本：`/private/tmp/claude-501/-Users-ryan-Documents-dev-vscodeprjs-yxdp2/aeffeee6-8a75-49e7-80cb-709792960e12/scratchpad/accept_decision_chunks.py`；报告同目录 `decision-chunks-acceptance.json`。使用本 worktree `PYTHONPATH=backend` 和主仓 venv；脚本逐调用记录秒数、model、source_id，并从 `llm_call_audit` 提取 token/耗时/状态字段。默认强制跳过 `.env`。
- 已读指定草稿 owner=`default`、revision=0、state=editing；指定指南原文可由现行 owner 读取，**16778 字、343 行**。首次后台路径尝试记录了 failed 状态，未写入任何规则或提升草稿 revision。
- **环境阻塞，未完成真实模型验收**：当前进程未设置 `SETTINGS_ENCRYPTION_KEY`，精确创建助手路由解密时报 `route_unavailable / EncryptionKeyMissing`。按用户“禁止读取 .env”要求没有加载或查看链接配置文件，没有改路由、换模型或使用禁用模型。
- 最新前置核对耗时 **0.749 秒**；实际模型调用 **0次**，输入/输出 token 不适用（未发出请求）；最终输入数/规则行数/validator/问题数均 **未取得**。这不是模型起草失败，也不算真实验收通过。已通过异步问题请求用户决定是否仅允许正常配置加载器供该验收使用，未收到授权前不读取。
- Now：分块和后台实现/自动验证完成。Later：取得凭据加载授权后，用同一脚本对该草稿完成 qwen3.8-27b 验收并追加逐次 token/规模/validator/问题数。Not needed：改变全局路由、扩大执行器规模上限、新任务基础设施或大型评测。

## 2026-10-29 续修：选项身份、分段自检与作者问题负担

### 完成条件与现场根因

本次目标：同分选项保持独立依据链；技术错误在宿主回炉或标为可重试失败；作者只处理业务口径；以指定 assembled.json 和数据库冻结的 11 部分做离线回放。用户 A–F 已明确授权，不创建或接线具体业务 skill，不改变全局测试入口、模型路由或部署，不读取/打印 `.env`，不调用被禁模型，不提交。

只读读取草稿 `e5d4b1e5-d186-42ea-ac4f-a3f587d4cf27` 的 `assist_json`、`form_json`，并在只读事务中冻结到临时文件；没有修改真实草稿或进度。指定 assembled.json 与按库中结果重新拼装的规范 JSON 哈希相同；原始文件及规范 JSON 的 SHA256 已记在回放 fixture 中。

原始拼装为 **52 输入 / 40 计算 / 15 检查**。旧 validator 实测 **45** 错误：类型 29、状态引用 11、重复选项值 3、单位 1、引用 1；`finish_questions` 的 **114** 问包含原模型 23 问、逐输入缺资料 46 问、技术错误转问题 45 问。根因是将选项分值作为事实身份、分段仅检查形状/归属而未做实际规则校验，以及未区分全局缺资料口径、业务问题与技术错误。大纲本身也存在未声明的安全输入和对计算总分使用 `state_is`，因此全局规则也必须自检。

### 实现与退场

- **选项身份**：choice 事实、条件、工具 schema、试算控件、已接受事实/试跑快照和展示均以 option.id 为准；option.value 只保留分值或含义，允许同值。全部选项 value 为数值时，用顶层 `input_id.value` 取选中项分值；裸 `input_id` 仍是选项身份，不能求和，boolean 也不能求和。原有 select 按选项 id 映射仍可用。这个数值入口关闭原样例 29 个直接加 choice 的类型错误，并避免为每项重复展开映射表。事件子字段沿用已有 select，不增加嵌套取值协议。
- **旧数据边界**：旧事实/默认值/规则常数的 value 能唯一映射时读时转换；同值多选项不猜，运行时明确提示不能唯一识别，例子返回需要重新试跑。例子按旧快照的选项定义识别旧事实，再按新规则取分；改分值可重算，改标签/选项身份/提取含义仍须重跑。执行器版本升为 `decision-executor/1.1.0`；本功能未上线，不做库迁移。旧 1.0 包须重新生成版本，不能绕过文件哈希/精确执行器声明继续运行。
- **自检回炉**：大纲用总分数值域作覆盖检查桩，另检真实总分计算节点的状态引用；部分只加入大纲全局输入作桩，并使用实际 PR1 validator 检查本部分。出处、id 归属及类型/引用/单位/选项/范围错误一起收敛为最多 **6 条中文**，沿精确创建助手路由重写本次输出，最多 **2 次重试（总计3次）**。仍有技术错误就保存可重试失败部分，不拼装成作者问题；已保存部分在补跑前也重新验出处和局部规则。明确关联业务问题的分界重叠/空档可作为未确认草稿保留，不能借问题绕过类型等错误。
- **提示词**：独立维度拆输入（贮藏温度、是否避光分别核对）；“均明确1分、一项明确0.5分”等用选择题给分；分值相同不用问是否笔误；选择题的状态不能代替具体档位；`state_is` 只判断原始资料；按原文展开嵌套证据等级，不向作者询问平台怎样编排。
- **全局缺资料口径**：大纲可返回带作者逐字原话的 `missing_policy`，宿主核对原话；本例明确最低档口径可直接识别。数值评分 choice / 直接填写的数值评分统一采用最低档，`basis.author_text` 留原话，状态仅 absent/incomplete；默认轨迹和结果标注“证据不足”。用途、类别、原始时间/费用/测量值不会伪造为最低分。已有单项明确依据作为例外保留。作者没写只生成一个全局问题，选项为“按最低档计分并标证据不足 / 待人工判断”；确定性回答直接统一应用，再整理时复用已答口径。问句或否定口径不当成授权。
- **问题分组**：仅业务确认进入计数；旧 `validator_*` 退场，技术错误仍由实际 validator 阻断确认/发布，前端另列“需要调整的地方”，用普通用语直达对应规则。相同 topic、相同选项的问题合并，保留所有 related_rule_ids；一次回答生成覆盖全部关联规则的可审阅修改建议，未确认不落规则。一个共用问题只展示一次，其余位置给跳转。单处先显示最多 **20 问**，超出按章节/其余问题折叠；保留全部未决问题，不靠截断或默认回答过门禁。
- **容量判定修正**：validator 对 Pydantic 对象计规模时排除可选空字段，与保存的 JSON 表示一致；否则本例应用缺资料默认后会被空字段虚增误报超限。原 64 输入、256 条件行、4096 节点的上限没有提高。

### 离线回放：明确区分原输出与模拟回炉

回放资产：`backend/tests/fixtures/decision_authoring/qwen38_full_replay.json`。包含只读取得的原始大纲/11部分/原文定位、原始 assembled 的哈希，以及**人工核对的假模型重写响应**。后者只证明宿主重试与拼装机制，**不是 qwen3.8-27b 修复后重新生成的结果，也没有代替作者确认业务口径**。没有把人工修正规则当生产自动修复器，没有写回真实库。

| 比较 | 原真实输出（旧实现实测） | 离线模拟回炉后 |
|---|---:|---:|
| 输入 / 计算 / 检查 | 52 / 40 / 15 | 54 / 41 / 15 |
| validator 错误合计 | 45 | 2 |
| 技术错误 | 45 | 0 |
| 待作者确认的问题 | 114 | 17 |

原始输出按新契约不会被静默放行：大纲和 **9/11 部分**在当前宿主入口触发回炉（包括原来遗漏的逐节点依据）。新契约下直接重放旧 value 条件仍会报告不支持/歧义；不能只删掉重复值检查就宣称原稿已修好。回放的第二响应使用独立核对的显式 id、数值取分、独立避光输入和完整评分档位，所有部分通过宿主检查。保留的两处 validator 错误均为确需作者决定的原文空档：**未中选集中带量采购时怎样计分、需要遮光/避光时怎样计分**，已关联业务问题，确认/发布仍阻断。保留的问题还包括70分归属、替代药方向、费用比较周期、公式需人工填写、同类证据是否叠加等；没有虚构缺失分值。

### 验证结果

- 相关后端 **225 项通过**（单元、运行时、结果、生命周期、隔离 PG 创建/CAS、LLM 请求构造及原表单回归）。其中新增修复模块 8 项；分块新增两项覆盖真实隔离库中的第一次求和类型错误→第二次改对，以及3次仍错→可重试失败且不生成作者问题；原作者模块新增全局统一回答、共用问题多目标建议测试。覆盖同分选项 validator/执行器/schema/试算/事实快照/例子重算、唯一旧值兼容与歧义拒绝、作者原话默认与人工/矛盾状态、去重和不截断，以及完整11部分离线回放。
- `npm run test:authoring-forms` **274 项通过，0 跳过**；新增同分选项控件提交 id、技术调整与业务确认分离、25问折叠、不预答、共用问题只展示一次和跳转。
- `npm run test:result-visibility` **177 项通过，0 跳过**；新增同分条件的实际选项名称展示和 `.value` 分数的出处依赖验证。
- `npx tsc --noEmit --incremental false`、`git diff --check` 通过。测试入口未改，未启动/重启/部署真实服务，未做本轮真实模型或浏览器视觉验收。

复跑相关后端：

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/private/tmp/decision-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
 backend.tests.unit.test_decision_rules backend.tests.unit.test_decision_runtime \
 backend.tests.unit.test_decision_results backend.tests.unit.test_decision_rules_lifecycle \
 backend.tests.unit.test_decision_rules_lifecycle_pg backend.tests.unit.test_decision_authoring \
 backend.tests.unit.test_decision_authoring_chunks backend.tests.unit.test_decision_authoring_normalization \
 backend.tests.unit.test_decision_authoring_repair backend.tests.unit.test_authoring_assist_service \
 backend.tests.unit.test_authoring_assist_store_pg backend.tests.unit.test_authoring_form_service \
 backend.tests.unit.test_authoring_form_pg backend.tests.unit.test_llm_client_determinism -q
```

**Now**：A–F 的实现及上述离线/自动测试已完成，保持未提交。**Later**：按新提示词再次实际跑 qwen3.8-27b，检验它能否在预算内稳定修正，而非引用假模型回放当作真模型效果；作者确认剩余业务口径。**Not needed**：迁移未上线包、全局测试入口修改、提高规则容量上限、新服务/队列、全局模型政策或额外大型评测。

## PR4b 交付说明

### 完成条件与范围

- 基于 `origin/main 913f4e2c0`，分支 `feat/decision-rules-trial-ui`。Now：画面 5 的上次实际材料带入、画面 6 的逐项试跑核对、画面 7 的对照例子，以及大白话展示函数去重。没有创建业务 skill；复用 PR1 执行器、PR3 签封结果/事实快照、现有试跑轮次与例子存储。没有新运行时、数据库迁移、后台服务、模型路由或全局测试入口改动。
- 完成条件：作者能核对当前精确版本的实际材料，记录逐项反馈并定位规则，保存宿主接受的事实与作者结论；规则变化后用旧事实确定性计算，所有结论/分数差异须确认，输入定义不兼容须重新试跑；当前试跑确认与例子一致共同满足既有发布门禁。普通无规则能力沿用原有整份对错、诊断、例子与发布路径。
- 观察到的接线缺口：原第四步只有整份对错；PR3 已有无模型重算但没有作者界面/API；例子门禁只比较等级；创建界面与结果界面各有一份条件文字函数；运行的 `inputs_json` 是材料快照而非前端试跑请求格式。分别在第四步、薄 API、共享一致性判定、共享 presenter 和原请求恢复处关闭这些缺口。

### 界面与退场清单

| 画面 | 交付 |
| --- | --- |
| 5 试算 | 默认收起并保留示例数据标注；有兼容的成功试跑才显示“使用上次试跑的数据（对象名）”。带入宿主接受的状态和值，明示没有重新读材料；输入定义不兼容时不带入。手工改值后切换为手工填写标注，规则变化清除旧试算结果。 |
| 6 试跑核对 | 主体复用 `DecisionResultView`；规则技能撤下原整份“对/不对”与重复正文。正式结论采用宿主值；待人工时列已确认分数、待核原因；减分型规则额外提供已确认扣分/暂得分小计，未知继续阻断正式等级。时间卡列具体起止名称和含义、时刻、相隔、标准。每个检查项/评分项只有“查看原文 / 有问题”；正常检查项折叠计数，原文沿用既有出处侧栏。 |
| 6 反馈与确认 | “有问题”打开真实弹窗，四项不预选：原文取错了 / 判断标准不对 / 漏了内容 / 其他；“正确的应该是”可不填。先保存反馈；标准问题再跳③，清除搜索筛选，展开并定位对应规则。其他反馈留在本次试跑，可展开查看。失败保留选择和原话。底部独立提供“保存为对照例子”与“核对完成”；保存例子默认当前结论，可改等级/建议及关键分数。 |
| 7 对照例子 | 放在既有④内，进入页面、revision/规则哈希变化和例子保存后自动确定性计算，不调用模型。明示使用旧材料内容，没有重新读材料；默认只展开结论或分数变化，包含“等级没变，分数变了”；给出原先认定→现在、变更原因和规则定位/确认改用按钮。结果没变折叠计数；输入定义变化或无有效快照显示需重跑数量，沿用原试跑启动、版本生成和轮次记录。 |

- `decision-rules/presentation.ts` 保留两边所有被使用的展示/查找/替换函数；条件、选项、布尔值、范围文字统一。相邻同一分数范围显示“60 分及以上、不足 70 分，且没有替代药”。删除 `authoring-v3/decision-presenter.ts`，原展示单测迁入共享 `presentation.test.ts`。
- 暂得分是宿主生成的展示小计：只累计已确认的非负扣分/次数，处理规则已有上限；不把未核清次数当总次数，不回填正式 `calculations` 或正式等级。无法解释为此类减分的小计时保留原有已确认部分和待核原因，不猜一个分数。

### 接口、版本与持久化

前缀：`POST /api/v1/general-authoring/forms/{form_draft_id}/decision`。全部带 `expected_revision` 与 `version_id`；按当前作者锁定草稿并核对最新已生成版本，旧 revision/版本 409。试跑读取沿用本人/管理员及病历访问检查，修改与例子绑定草稿自己的试跑。

| 后缀 | 行为 |
| --- | --- |
| `/trial-data` | 返回最近一次兼容的成功、宿主签封试跑的对象名、接受事实与状态；没有则 `trial=null`。只读。 |
| `/trials/{run_id}/review` | `action=feedback` 写入逐项 `annotations`（规则 id、选择、说明、时间），撤销该次核对；即使来源核验降级，也允许反馈。“核对完成”用 `action=complete`，必须通过当前规则哈希、精确版本指纹、实际材料、来源核验与 PR3 签封证明检查；写 `verdict=right / rules_hash / stale=false / reviewed_at / reviewed_revision`。 |
| `/trials/{run_id}/example` | 只从保存的运行读取材料输入和宿主事实快照，客户端不能提交/替换事实；接受作者结论与可选有限数值关键分数。复用 `authoring_examples_service.save_example`，同材料替换原例子。 |
| `/examples/recompute` | 重新验证源运行签封、事实快照与访问权限，调用 PR3 `recompute_example`。返回差异、原先认定的数值、原因、相关规则及兼容性；比较响应不下发原始事实快照。 |
| `/examples/{example_id}/accept` | 另带 `expected_rules_hash`；服务器再次计算，不能接受客户端自报的结果。更新作者认定的结论/分数与接受规则哈希，保留原始事实快照和来源运行。不能重新计算的例子拒绝直接确认。 |

- 无新表：逐项反馈与作者核对写在 `authoring_form_drafts.assist_json.trial_rounds`；普通轮次保存保留这些服务器字段。例子的接受事实、认定数值及可恢复的原试跑请求保存在现有 `expected_json`，来源运行不改写。
- 重跑恢复优先使用运行保存的 `general_input`；文字/文件试跑从原轮次恢复请求并与运行的正文、文件快照核对。重开草稿时可查本人旧草稿轮次；不将整个材料快照误当请求输入。
- 发布门禁与界面复用同一重算/快照核验函数。结论相同但分数变化、新增/删除计算项仍阻断；作者确认改用后按新认定结果检查。当前精确版本实际材料试跑仍须独立“核对完成”，病历类管理员门禁沿用既有机制。

### 改动文件

- 前端新增：`components/skill-studio/authoring-v3/{DecisionTrialReview.tsx,DecisionExamples.tsx,DecisionTrial.dom.test.tsx}`、`components/decision-rules/presentation.test.ts`。
- 前端接入：`components/skill-studio/authoring-v3/{DecisionRules.tsx,FormPage.tsx,TrialCompare.tsx,TrialRounds.tsx}`、`components/decision-rules/{presentation.ts,types.ts,DecisionResultView.tsx,DecisionResults.dom.test.tsx}`、`lib/{api.ts,decision-authoring-api.test.ts}`、`package.json`；删除重复 `authoring-v3/decision-presenter.ts`。
- 后端新增：`services/decision_trial_authoring_service.py`、`tests/unit/test_decision_trial_authoring.py`。
- 后端接入：`api/v1/general_authoring.py`、`schemas/decision_authoring.py`、`services/{authoring_assist_store,authoring_examples_service,authoring_trial_diagnose_service,decision_rules_lifecycle,decision_runtime_service,decision_result_presentation}.py`。
- 本计划文件追加本交付说明。

### 验证与边界

- `npm run test:authoring-forms`：**278 项通过**；`npm run test:result-visibility`：**178 项通过**；均无跳过。包括新增第四步 DOM 9 项、共享 presenter 单测 3 项、增加的 API 版本参数用例；原普通能力整份对错、对照例子、试跑发布回归继续通过。两套间的 FormPage 有重复，不作为去重用例总数。
- `npx tsc --noEmit --incremental false`、`git diff --check` 通过。新 DOM 测试加入 `test:authoring-forms`，共享 presenter 测试加入 `test:result-visibility`；`package.json` 用 Node 读写 JSON 并保留 2 空格缩进。
- 后端 **147 项通过**，模块：`test_decision_trial_authoring` 10、`test_decision_rules` 66、`test_decision_runtime` 17、`test_decision_rules_lifecycle` 7、`test_decision_rules_lifecycle_pg` 7、`test_decision_authoring` 12、`test_authoring_examples_pg` 2、`test_authoring_assist_store_pg` 4、`test_authoring_form_service` 14、`test_decision_results` 8。新增真实隔离 PG/HTTP 测试覆盖核对证明、反馈与确认分开、来源核验降级仍可反馈、宿主快照保存、分数/等级差异、输入定义变化、确认改用、门禁放行/阻断、revision/版本/作者校验、访问撤销/快照篡改、新增计算项以及扣分小计保留正式未知。
- 后端使用指定主工作区虚拟环境与本 worktree `PYTHONPATH`、`PYTHONPYCACHEPREFIX=/tmp/pycache-r4b`，通过已有 `TEST_PG_DSN` 指向独立 `rules4b_test`；PG 模块逐进程串行，沿用隔离测试基建，无全局入口修改。全部材料为合成，模型为 fake/不调用模型。没有读取 `.env` 或密钥文件，没有改变模型/供应商路由。
- Later：真实材料和浏览器视觉验收、实际模型提取质量验收。本次 DOM/隔离 PG 通过不等于真实材料端到端验收。
- 已知数据限制：旧例子若源运行/事实快照已失效则不能直接确认；原请求也不可恢复时明确要求在上方重新选择材料试跑并保存，不静默跳过。输入含义变化需要真正重新读材料；重新试跑后仍须作者保存新的认定结果。原 PR3 不支持的表格批量规则路径没有在本 PR 扩展。
- Not needed：新基础设施、模型评测、业务规则变更、check_runner 扩展、生产数据修复、部署。未 commit/push/merge；`frontend/node_modules` 链接未跟踪。

## 2026-10-29 按比例计分交付说明

### 目标与根因

- 分支 `feat/decision-ratio`，基于 `origin/main 4eadc5b27`，保持未提交。完成条件：费用比等连续比例能由宿主确定性计算，创建助手可起草，作者可试算，结果能追到原始操作数和出处，零分母或资料不足明确转人工。
- 已核对 PR1 与紧凑起草格式：原运算只有 select / sum / elapsed / count，`part.md` 还明确要求除法公式转人工填写。缺口在通用算术表达能力；本次新增 ratio，不创建/接线具体业务 skill，不扩展 checker、其他运行轨或基础设施。

### 契约与接入

- `op=ratio`：`numerator` / `denominator` 是 `{ref}` 或 `{literal}`；`scale` 数值常数默认1；`min` / `max`、`round`、`unit` 可选。先以 Decimal 算分子÷分母×scale，再依次应用 min/max，最后按 round 四舍五入（ROUND_HALF_UP）。round 是非负整数，省略则不舍入；沿用固定80位 Decimal 上下文，后续计算和条件读取内部 Decimal，不从展示浮点数回读。
- validator 检查两端为单个数值、引用存在及范围、依赖无环、上下限有序；常数分母为0直接阻断。两个引用必须同单位（含均无单位），不自动换算；常数按另一端单位理解。同单位相除后默认无单位，或按 unit 明示“分”“%”等结果单位；scale 不做隐式百分比换算。
- 运行时零分母返回未知，明确“分母为 0”；未知/非数值操作数保留具体输入原因并说明分子/分母资料不足。trace 保存分子、分母、scale、截取前值、min/max、截取后值、round、最终值与原因。舍入发生在截取后，因而边界也会舍入，例如最高1.25、保留1位，最终为1.3。
- 新运算沿用 decision/v1；执行器版本升至 `decision-executor/1.2.0`，既有精确版本检查不放宽，旧包需按现有生命周期重新生成，无库迁移。
- 紧凑格式的 numerator/denominator：字符串展开为 ref，数值展开为 literal；完整对象保留。仅创建助手 envelope 允许紧凑形状，保存/API 的 decision/v1 仍严格。outline / part / change / draft 均给出“最低治疗费用÷评价药品治疗费用×3，最高3分”最小例；删除 part 中已失效的“不支持除法”提示。费用等原始量继续不套最低分默认值。
- 后端修改对照与只读试算补比例说明；前端共享 presentation 和规则卡概要展示“A ÷ B × 3，最高 3 分”。试算复用当前接口与原始数值输入；结果页“怎么算的”显示宿主保存的实际操作数、截取前后、最终值及未知原因，两个原始输入继续复用出处定位，不在前端重新计算。

### 改动文件

- 后端：`schemas/decision.py`、`schemas/decision_authoring_normalization.py`、`services/decision_rules/{common,validator,executor}.py`、`services/decision_authoring_service.py`、`llm/prompts/decision_authoring/{outline,part,change,draft}.md`。
- 前端：`lib/api.ts`、`components/decision-rules/{types.ts,presentation.ts,DecisionResultView.tsx}`。
- 测试：`backend/tests/unit/{test_decision_rules,test_decision_authoring_normalization,test_decision_authoring}.py`；`backend/tests/fixtures/decision_rules/{economy_ratio.json,README.md}`；`frontend/src/components/decision-rules/{presentation.test.ts,DecisionResults.dom.test.tsx}`；`frontend/src/components/skill-studio/authoring-v3/DecisionRules.dom.test.tsx`。
- 本计划文件追加说明；全局测试入口和 package.json 均未修改。

### 验证

- 后端 **177 项通过**：`test_decision_rules`、`test_decision_runtime`、`test_decision_results`、`test_decision_rules_lifecycle`、`test_decision_rules_lifecycle_pg`、`test_decision_authoring`、`test_decision_authoring_chunks`、`test_decision_authoring_normalization`、`test_decision_authoring_repair`、`test_decision_trial_authoring`。新增12项覆盖人工经济性答案（100/200×3=1.5、满分及封顶3）、零分母、未知/非数值传播、截取、四舍五入、Decimal 精度/上下文隔离/后续条件、默认值、类型/单位/引用/循环、紧凑展开和真实隔离库只读试算调用。
- 前端 `npm run test:authoring-forms` **285 项通过，0跳过**；`npm run test:result-visibility` **182 项通过，0跳过**。新增4项覆盖共享大白话、两个原始费用试算提交、宿主得分与公式展示、结果代入/截取/双出处与零分母原因；试算 DOM 使用 fake API，不能代替后端计算验证。
- `npx tsc --noEmit --incremental false`、`git diff --check` 通过。后端使用主工作区虚拟环境、本 worktree 的 `PYTHONPATH`、`/private/tmp/ratio-pycache` 与独立 `decision_ratio_test` 数据库，沿用既有测试隔离；只用合成材料和 fake 模型，无真实模型调用。
- **Now**：上述通用运算与自动测试完成。**Later**：用真实标准重起草及浏览器/真实材料端到端验收；本次未宣称真实模型效果或临床标准验证。**Not needed**：任意公式、脚本执行、单位自动换算、新服务、大型评测、生产数据改写或部署。未读取/打印 `.env`，未改变全局模型路由，未使用 MiniMax-M2.7，未 commit/push/merge。


## 走查修复（第③步）

### 目标、证据与范围

- 基于 `origin/main` 的 `8f29c8c8a`，工作分支 `fix/decision-authoring-ux`。只修复普通药师走查列出的11项创建体验问题；不创建或接线具体业务 skill，不改模型路由、全局测试入口、数据库结构或现有真实草稿。
- 以只读事务核对本地草稿 `e5d4b1e5-d186-42ea-ac4f-a3f587d4cf27` 的 `form_json.decision/questions`：52个输入、36个计算，确有节点无章节分组、分块小计名称外露和整段作者描述回退。其经济性问题来自 ratio 上线前的已保存草稿；本次不改写历史问题和规则。
- 因果链：拼装未继承大纲章节且保留传输小计 → 类型回退分组和分块痕迹；概要不读算式、选项只按id查找、行名重复拼接 → 规则难读；所有业务回答进入改写、全文对照、失配引文回退 → 无效等待与大段重复。

### 逐项实现与退场

1. 宿主以大纲 `section.name` 覆盖每部分 inputs/calculations/checks 的 group；章节内按“要核对的内容 → 怎么给分 → 小计”展示。
2. 章节小计直接相加各条目 terms；保留权重、固定初始量与章节上限，删除最终规则中的分块小计，不生成带“（i/n）”的部分名称。条目/选项/章节/总分id保留；问题的分块小计锚点映射到章节小计。分块上下限仅在现行范围推导能证明冗余时去掉；有效限制要求模型放到对应实际得分计算，不能静默丢失。固定初始量作为 literal 项合入，避免宿主浮点相加改变分值。
3. 求和/比例概要复用共享 `calculationText`；明确操作数、系数、上下限，直接选项取分相加可显示已知最高分。
4. 创建页结论表（含编辑状态）右列显示结论label/“建议”；展示优先按id、其次按唯一value查选项中文。起草规范化复用 `canonical_choices`，覆盖大纲、部分与局部修改已知输入；同分或同value的歧义不猜选项。
5. 行名与条件或选项原文等价时只显示一次；“X为否”改用选项原文或“不是X”。后端对照的条件行同样去重。
6. 已提供的“维持原样”等明确确认、经现规则核实一致的“统一使用60/70分界”，直接保存问题答案，不调用模型。其他回答仍生成可确认改法；规范化后的模型结果完全相同时直接结题，不保存假对照。局部改写保留原章节group。前端等待期间显示“助手正在整理改法…”。
7. 对照按条件行组织并做序列差异，只展示改动/新增/删除，突出变化片段；未变内容折叠为“其他N行未变”。引文变化也进入对照，避免来源改动被误当无变化。
8. 问题引文只展示在作者描述中能定位的一句；定位不到或仅有过长整段时不显示。“quote”允许为空，不再回退整段作者描述。前端对已保存旧问题同样核对，真实草稿不改写。
9. 原处编辑左侧同时展示“标准原文”和“你的原话”，汇集节点及其行/子字段依据并去重；多条件说明只在编辑区块顶部出现一次。
10. 原文核对提示改为：“请对照原文核对每条规则；平台只能检查规则本身有没有重叠或遗漏。”
11. outline/part 强调比例优先使用ratio，修正条件示例里的选项value引用；用提示词内实际ratio示例验证100÷200×3=1.5，不再要求作者先算比值。

### 改动文件

- 后端：`schemas/{authoring_form,decision_authoring_normalization,decision_choice}.py`；`services/{decision_authoring_chunks,decision_authoring_service}.py`；`services/decision_rules/validator.py`；`llm/prompts/decision_authoring/{outline,part}.md`。
- 前端：`components/decision-rules/presentation.ts`；`components/skill-studio/authoring-v3/DecisionRules.tsx`。
- 回归：`backend/tests/unit/test_decision_authoring{,_chunks,_normalization,_repair}.py`；`frontend/src/components/decision-rules/presentation.test.ts`；`frontend/src/components/skill-studio/authoring-v3/DecisionRules.dom.test.tsx`；本计划追加说明。

### 验证与边界

- 后端运行 `test_decision_authoring*`、`test_decision_results`、`test_decision_runtime`，并覆盖 `test_decision_rules`、`test_decision_rules_lifecycle{,_pg}`、`test_decision_trial_authoring`。使用本worktree源码、主工作区venv、独立 `decision_authoring_ux_test` 数据库与既有测试隔离；fake模型，无真实模型请求。新增回归覆盖章节/小计/权重/例子重算、选项身份、无变化回答、引文缺省、提示词ratio与大白话提示。
- 前端运行 `npm run test:authoring-forms`、`npm run test:result-visibility`、`npx tsc --noEmit --incremental false`。DOM使用fake API，后端另行验证真实计算与隔离库保存；不把DOM或冻结回放称为真实浏览器/真实模型验收。
- Now：本次11项修复和上述回归。Later：按新代码重新起草并以普通作者做浏览器验收；原有草稿的分组/分块节点/过时经济性问题不会被本次代码自动迁移。Not needed：全局模型策略、新服务、大型评测、运行时协议扩展、真实数据改写、部署。
- 未读取/打印 `.env`，未使用禁用模型，未commit/push/merge。

最终自动验证：后端上述10个模块共 **188项通过**；`test:authoring-forms` **290项通过、0跳过**；`test:result-visibility` **186项通过、0跳过**；`npx tsc --noEmit --incremental false` 与 `git diff --check` 通过。真实草稿decision/questions前后两次只读比对一致。尚未做本分支的真实浏览器或真实模型重新起草验收。

## 走查修复（第二批）

### 目标、根因与范围

- 分支 `fix/decision-authoring-ux2`，基于 `origin/main cd629b648`；开始时工作区无改动。完成条件：第②步可重新选标准并确认替换、可一键采用助手找到的标准且文件窗口预选；第③步无空内容框；章节满分可追溯地进入小计和总分；大纲失败可读、可重试、技术详情默认收起。
- 已读 `AGENTS.md` 决策标准、当前开发指南、本计划（含“走查修复（第③步）”）与 `rule-table-design-2026-10-29.html`。本次修复通用创建助手，不创建或接线具体业务 skill；具体 skill 库存与临床硬判定义 N/A。继续复用既有识别、资料 ACL、后台起草/进度、规则校验及 revision CAS，不新增执行轨或服务。
- 因果链：已保存规则分支隐藏来源区 → 无法重整；识别文件 id 没有接入来源确认和窗口初始选择，窗口每次打开还会清空选择 → 作者重复找文件；无条件渲染 CardContent → 空白框；大纲未强调章节满分、宿主未补标题中的明确满分 → 小计 max 空缺；大纲失败提示笼统、前端未声明诊断字段 → 无法区分可重试问题与技术原因。

### 逐项改法

1. **重新整理评分规则**：识别卡片保留“去确认评分规则”，增加“重新整理评分规则”，展开原来源选择。选择完再次起草时用现有确认对话框明确说明：“会替换当前评分规则，已回答的问题和已存的对照例子需要重新核对”。取消不发起起草；确认后启动全新后台起草，重新读取所选标准正文，沿用进度轮询。成功前保留原规则；新规则不沿用旧问题答案（包括原先已回答的统一缺资料口径），并沿用原确认/试跑/对照例子门禁。
2. **助手找到的标准**：按当前 revision 的 `source_file_ids / sources` 显示“助手找到：《××》”，可点“用这份”直接起草，或“换一份”打开原窗口。选择“从资料库选择”同样预选识别结果。`EnhancedFilePicker` 新增可选 `initialFileIds`，打开时读取预选文件，跨分页仍保留已选状态；作者可以取消勾选、更换文件。预选读取期间禁用确认，文件失效/无法读取时提示，其他调用方不传该参数时行为不变。
3. **去掉空框**：规则卡仅在有条件行、问题、提示、关联问题或编辑内容时渲染 CardContent；纯概要卡同时去掉无意义的底部分隔线。已有问题和原处编辑继续显示。
4. **章节与总分满分**：大纲提示和字段说明明确要求提取 `section.max_score`，无明确依据才为 null；新增可选章节 basis 并支持紧凑字符串规范化。缺失时只从已核对的章节名、章节引文或条目引文中找同名“名称(数字)”/“名称（数字）”；只有唯一分值才补，保留对应原文到章节 basis，再带入小计 basis/max。不同满分有冲突、只有其他条目的数字、原文无法定位时不猜；已给 max 不覆盖。各章满分均已知且 Decimal 求和为100、total 未设 max 时补100。执行器和 decision/v1 契约不变。
5. **失败与重试**：大纲失败显示大白话原因（建议分档重叠、漏写情况、原文不对应、超时或其他未整理完整），按钮用“重试”。继续调用既有 `retry_failed=true`，复用冻结标准，仅重做失败的大纲，成功后正常进入分部分整理；已有部分失败仍只补失败部分。`outline_detail` / `failed_parts.detail` 在“技术详情”折叠中展示，默认收起；大纲重试成功后清除旧 outline_detail。

### 改动文件

- 后端：`backend/app/schemas/{decision_authoring,decision_authoring_normalization}.py`；`backend/app/services/{decision_authoring_chunks,decision_authoring_service}.py`；`backend/app/llm/prompts/decision_authoring/outline.md`。
- 前端：`frontend/src/components/skill-studio/authoring-v3/{DecisionSource,DecisionRules}.tsx`；`frontend/src/components/skill-editor/EnhancedFilePicker.tsx`；`frontend/src/lib/api.ts`。
- 回归：`backend/tests/unit/test_decision_authoring_chunks.py`（新增5项）；`frontend/src/components/skill-studio/authoring-v3/DecisionRules.dom.test.tsx`（新增8项，并检查部分失败详情）；本计划文件。
- 退场：已保存规则后无重新整理入口、丢失识别结果的重复找文件、空 CardContent 均在原组件内替换；不保留第二套流程。

### 验证与边界

- `npm run test:authoring-forms`：**298项通过，0失败、0跳过**。新增覆盖重新选择/取消/确认替换、一键采用标准、两个资料库入口跨分页预选、取消预选并换用新文件、不可读文件阻断确认、空框与编辑、失败原因与默认折叠；原部分失败用例增加技术详情检查。
- `npm run test:result-visibility`：**186项通过，0失败、0跳过**。上述套件间有重复 FormPage 用例，不将二者相加冒充去重总数。
- `python -m unittest discover -s backend/tests -p 'test_decision*.py' -v`：**194项通过，无跳过**，覆盖10个 decision 模块。新增5项验证真实隔离PG内的大纲3次失败与冻结快照重试、重新起草不沿用旧答案、模型输出边界内补满分/紧凑章节basis、章节上限/总分100/宿主实际算分、歧义和非同名数字拒绝/已有上限不覆盖。
- 后端使用主工作区venv、本worktree源码、`PYTHONPYCACHEPREFIX=/private/tmp/ux2-pycache`、独立 `decision_authoring_ux2_test` 数据库和既有测试隔离；模型为fake、材料为合成或既有冻结回放，无真实模型调用。既有bootstrap设置测试模式，未读取或打印 `.env`。
- 单独运行 `EnhancedFilePicker.folder-list.dom.test.tsx` 通过，覆盖247/33文件的分页、搜索、目录计数、三类来源和旧请求响应处理。`npx tsc --noEmit --incremental false`、`git diff --check` 通过。未修改 package.json 或全局测试入口。
- **Now**：本次5项修复与上述自动验证完成。**Later**：普通药师浏览器复验、真实标准重新起草；DOM、fake模型和冻结回放不等于真实浏览器/真实模型验收。现存草稿不会被自动改写，需使用“重新整理评分规则”生成新版。**Not needed**：新服务、数据库结构、全局模型策略、大型评测、其他运行轨/治理扩展、真实数据迁移、部署。
- 未使用 MiniMax-M2.7，未commit/push/merge。

## 按条件取分 + 走查修复（第三批）

### 目标、因果链与范围

- 分支 `feat/decision-select-ref`，基线 `origin/main 9dac784cc`；开始时工作区干净，不 commit。完成条件：按类别/途径取对应分支分值，未知正确传播，重复计分被阻断；六项走查问题有服务端或页面回归，指定测试全部通过。
- 已读 AGENTS.md 决策标准、当前开发指南、本计划、设计稿 `rule-table-design-2026-10-29.html` 与 skill 创建协议。本次扩展现有通用规则平台，不创建或接线具体业务 skill；具体 skill/资产库存、临床硬判定义为 N/A。复用 decision/v1、依赖图、执行 trace、草稿 revision CAS、原资料 ACL 和现有结果页，不新增执行轨或服务。
- 表达缺口：select 行值只能是数字，无法按类别选择另一项计算结果，导致零分占位和两分支同时求和。走查根因：取消只改本地 state；结题后重取草稿且旧建议 state 未清；筛选把关联规则也算待确认，章节重复按关联计数；资料库选择只保存 id 而来源区未补名称；起草进度覆盖上次成功时间，保存提示与失败提示独立显示。

### 逐项改法

1. **按条件取分**：`SelectRow.value` 接受数字或 `{ref: ...}`。执行器按既有 DAG 支持前向引用，仅采用命中分支的数值；未选分支未知不污染本次得分，选中分支或选择条件未知则传播未知。`selected` trace 保存 `row_id / selected_ref / result / reasons`，回答“取了哪项的分”。
2. **校验**：沿用引用存在、全局数值类型/选择题 `.value`、单位、无环检查；补齐引用型 select 的有限输出集合和保守范围推导。某 select 与其引用的分支得分同时作为同一个 sum 的非零项时，以 `duplicate_score` 阻断并提示“可能重复计分”；不扩展为任意间接算式分析。
3. **紧凑起草**：只把已经声明的节点 id 或选择题 `.value` 字符串展开为 ref；未知字符串和数字字符串不猜测转换。部分起草与局部修改使用宿主已知节点进行规范化，保存的 decision/v1 仍严格要求 ref 对象。outline/part/change 均补充化药/生物制品取体内过程、中成药取三结合、静脉/非静脉取对应组分的示例；明确小计只加取分节点。
4. **展示**：作者规则行、原处编辑、共享规则描述和结果页使用中文名称，例如“使用途径为静脉时，取 药剂学与使用方法(静脉)得分”。引用行不再进入数字输入框；“怎么算的”读取保存的命中 trace，显示本次选中的分支和取到的分值/未知原因。引用型 select 无法直接确定满分时显示“标准未设满分”，避免对引用对象求 Math.max 得到 NaN。
5. **取消建议**：增加原草稿下的 `decision/proposal/cancel`，在行锁内核对 expected_revision 后删除 assist.decision_proposal，不改变规则或问题 revision。前端成功后采用返回的草稿；冲突时保留建议并提示读取最新内容。保存/直接结题时，旧建议与规则 CAS 在同一事务中清除。
6. **回答后直接结题**：applied 分支清除本地 proposal/editing/instruction，FormPage 直接采用接口返回的完整新草稿，更新 form/revision/questions/assist 以及生成状态，不再靠重新 GET 和重新挂载组件刷新。顶部剩余数立即变化。
7. **筛选**：“只看待确认”仅显示问题主规则所在的章节和卡片；没有主问题的相关章节不混入。超过20处的分组目录同样只列有主问题的章节。
8. **统一计数**：顶部按唯一问题计数，章节只统计归属于主规则的问题；关联章节显示“相关问题见××”且不计数，原卡片仍可跳转到主问题。
9. **标准文件名**：优先显示选择结果、父页面名称或识别结果中的名称；恢复页面只剩 file_ids 时通过原 getLibraryFile 补读名称，保留失效请求清理，不再显示“已选择标准文件”占位。
10. **保存与重整失败**：起草进度保留最近成功整理的 saved_at，失败/重试不覆盖它。存在已保存规则且最近一次失败时，合并说明“当前使用的是 [时间] 整理好的规则；最近一次重新整理没有完成”，随后显示可读原因与“重试”，隐藏冲突的“评分规则已保存”提示。历史记录缺少成功时间时如实显示“此前”，不伪造时间。
11. **执行器声明**：新执行 trace 版本为 `decision-executor/1.3.0`。原包门禁精确比较执行器版本，直接升级会使既有1.2规则包无法读取，因此仅补充1.2常数型 select 包的读取兼容；引用型 select 仍须新版声明。未知版本、哈希、规范化字节与原机械校验继续拦截，试跑证明仍核对当前执行器版本。

### 改动文件

- 后端：`backend/app/schemas/{decision,decision_authoring_normalization}.py`；`backend/app/services/decision_rules/{common,executor,validator}.py`；`backend/app/services/{decision_authoring_service,decision_rules_lifecycle}.py`；`backend/app/api/v1/general_authoring.py`；`backend/app/llm/prompts/decision_authoring/{outline,part,change}.md`。
- 前端：`frontend/src/components/decision-rules/{types.ts,presentation.ts,DecisionResultView.tsx}`；`frontend/src/components/skill-studio/authoring-v3/{DecisionRules,DecisionSource,FormPage}.tsx`、`use-authoring-form.ts`；`frontend/src/lib/api.ts`。
- 回归：`backend/tests/unit/test_decision_{rules,authoring,authoring_chunks,authoring_normalization,rules_lifecycle}.py`；`backend/tests/fixtures/decision_rules/{select_branch_score.json,README.md}`；`frontend/src/components/decision-rules/{presentation.test.ts,DecisionResults.dom.test.tsx}`；`frontend/src/components/skill-studio/authoring-v3/{DecisionRules,FormPage}.dom.test.tsx`；`frontend/src/lib/decision-authoring-api.test.ts`；本计划追加。

### 验证与边界

- `python -m unittest discover -s backend/tests -p 'test_decision*.py' -v`：**213项通过，无失败或跳过**。覆盖取计算/数值输入/选择题分值、前向依赖、两种选择模式、选中及未选中分支未知、类型/引用/环/重复计分、规范化、真实隔离PG的取消和409/404、直接结题清建议、HTTP接线、成功时间保留及失败重试、1.2包兼容与新版声明约束。
- `npm run test:authoring-forms`：**307项通过，0失败、0跳过**；`npm run test:result-visibility`：**189项通过，0失败、0跳过**。两套含重复用例，不合计冒充去重总数。新增覆盖取消并重新进入、取消冲突、旧建议下直接结题、FormPage采用返回草稿而不重GET、筛选/主章节计数/相关章节提示、恢复文件名、失败与保存时间、引用取分行和“怎么算的”。
- `npx tsc --noEmit --incremental false`、`git diff --check` 通过；package.json 和全局测试入口均未修改。
- 后端使用主工作区venv、本worktree源码、独立 `decision_selref_test` 数据库、现有测试网络/Redis/文件隔离和 `/private/tmp/select-ref-pycache`。模型使用fake，取分分值为合成回归材料，不能视为真实指南临床标准或真实模型起草效果；DOM不代替真实浏览器验收。
- **Now**：本次通用取分与六项走查修复和自动回归。**Later**：用真实指南重新起草、普通作者浏览器复验；历史草稿中的零分占位/重复求和不会被自动改写，需重新整理并确认。**Not needed**：任意公式/脚本、跨运行取分、新服务、全局模型/部署策略、大型评测、真实业务数据迁移、发布部署。
- 未读取或打印 `.env`，未使用禁用模型，未修改全局测试入口，未commit/push/merge。
- 最终复跑记录：并行验证时，未改动的 `TrialTransport.dom.test.tsx` 有一次在固定30ms等待后未获得 `error` 状态而失败；单独重跑完整 `test:authoring-forms` 后307项全部通过。保留此观察，未据此改动无关测试或全局测试入口。

## 第四批 + 逐章核对（2026-10-29，feat/decision-review-ux4）

### 目标、根因与范围

- 用户新增最高优先原则：创建过程保持简单；机械错误由平台静默拦截并回炉，翻译是否忠于原文由作者逐章核对，只询问真正有歧义的业务口径。不新增创建步骤。
- 本批在 `origin/main 173b8b901` 的独立 worktree 实施。复用现有 decision/v1、创建助手分段重试、草稿 revision CAS、form_json、评分规则界面及确认门禁；不创建或接线具体业务 skill，具体 skill/临床硬判/资产库存为 N/A。
- 已观察根因：原确认只绑定整张规则哈希，没有逐章核对记录；负扣分被配正 max，章节满分与最多扣分在拼装层混用；共享事实允许局部重复；时间输入无条件生成含义问题；缺资料正则未涵盖“交人工判断”；界面直接展示技术 hints；否定“有…”标签时机械拼字。
- 完成条件：逐章核对可保存/刷新恢复，任意保存入口的规则变化清除相关核对，未逐章核对不能通过后端 confirm；第四批七项修复有对应回归，指定前后端测试和 tsc 通过。

### 逐项改法

1. **A 逐章核对**：所有当前章节标题旁增加“我已对照原文核对这一章”；没有显式人工条件时仍显示“哪些情况需要人工判断”及默认资料不清转人工说明。页首仅增加指定说明：“助手整理的规则可能有漏译或理解偏差，请逐章对照原文核对后勾选。”全部章节核对且原有规则/问题/结果样子门禁满足才可下一步。
2. **A 保存与失效**：草稿 `decision_chapter_reviews` 保存章节名→内容 sha256；服务端返回 `decision_chapters`（章节名、当前哈希、是否核对）。哈希包含本章完整内容及其传递依赖，共享事实改变会同时清除使用它的章节核对。直接改、一句话改/问题回答的实际规则写入、重新整理和完整表单 PUT 都通过同一保存边界过滤旧核对。改回原内容也不能复活已清除的核对。直接编辑未保存时前端即取消该章的勾选显示；取消编辑保留原保存状态。
3. **A 后端门禁**：新增 owner + revision CAS 的 `PUT decision/chapter-review`，请求携带章节哈希及勾选值；旧 revision/章节内容哈希返回409，confirm未全部核对返回422。完整表单 PUT 和新建不能伪造核对；取消勾选撤销整体确认，复制/重新打开形成新草稿时不继承另一份草稿的核对。
4. **B1 扣分封顶**：validator 对 init=0、无 min、有正 max，且每个加权项都可证明≤0的 sum 报 `deduction_cap` 阻断，提示“最多扣N分应写成最低-N分”；覆盖 select、数值档位和负权重次数。沿用本部分的自动重试，把错误回传模型，不能变成作者问题。大纲新增 `max_deduction=N`，章节拼装生成 min=-N，与正向 `max_score` 分开，避免宿主再次写反方向。
5. **B2 正负号**：outline/part/change 提示词统一“扣分一律写负数，小计直接相加”，补负select与min=-15例子；不强改既有正数扣分配负权重的合法规则。
6. **B3 共享事实**：大纲可声明 global_ 共享材料事实及使用者输入，单项否决事实也可直接供全局结论引用；部分只引用共享输入时不会因条目覆盖计数被要求重复声明。拼装后对同名、同类型、同含义且约束/默认策略一致的输入去重；无 meaning 时还要求 instruction 一致。优先保留大纲原 id，否则保留按标准/部分顺序首次出现的 id，不随机生成或改名；重写计算/条件/状态/事件及问题锚点引用，literal和引文不改。不同时间含义、精度、source等不合并。
7. **B4 减少问题**：datetime 的 meaning 或 label 已在作者原话/所选标准中逐字出现时，不再生成通用“从哪个时刻算起”问题；真正未说明的时间仍保留问题。“看不清、找不到或前后矛盾…交人工判断/待人工”识别为 manual，不再问统一缺资料口径；疑问句和明确否定不算授权。补回归避免把“资料不足”中的“不”误判成否定人工判断。
8. **B5 技术提示**：作者页不渲染 coverage_unproved 等 hints，保留页首统一核对说明；validator/API内仍保留技术提示供诊断，不修改校验结论。
9. **B6 单项否决**：三个起草/修改提示词明确直接进结论优先行，不另造0分扣分节点。
10. **B7 否定文案**：共享 presentation 将“有…”标签的否定显示为“不存在‘…’的情况”，不再拼成“没有有手术…”或删掉标签内有意义的“有”；eq/ne/not一致。

### 改动文件

- 后端契约/API：`backend/app/schemas/authoring_form.py`、`backend/app/schemas/decision_authoring.py`、`backend/app/api/v1/general_authoring.py`。
- 后端实现：`backend/app/services/authoring_form_service.py`、`backend/app/services/decision_rules_lifecycle.py`、`backend/app/services/decision_rules/validator.py`、`backend/app/services/decision_authoring_chunks.py`、`backend/app/services/decision_authoring_policy.py`、`backend/app/services/decision_authoring_service.py`。
- 提示词：`backend/app/llm/prompts/decision_authoring/{outline,part,change}.md`。
- 前端：`frontend/src/components/skill-studio/authoring-v3/DecisionRules.tsx`、`frontend/src/components/decision-rules/presentation.ts`、`frontend/src/lib/api.ts`。
- 回归：新增 `backend/tests/unit/test_decision_batch4.py`；调整 `backend/tests/unit/test_decision_{authoring,rules_lifecycle,rules_lifecycle_pg}.py` 的确认前提/动态revision；扩充 `frontend/src/components/skill-studio/authoring-v3/DecisionRules.dom.test.tsx`、`frontend/src/components/decision-rules/presentation.test.ts`、`frontend/src/lib/decision-authoring-api.test.ts`；本计划追加。用户原有未跟踪 `batch4_findings.md` 未修改。

### 验证与边界

- 后端：`YXDP2_TEST_MODE=1 TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/decision_ux4_test PYTHONPYCACHEPREFIX=/private/tmp/ux4-pycache PYTHONPATH="$PWD/backend" /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_decision*.py' -v`。使用本 worktree 源码、独立测试数据库、现有测试隔离/私有Redis及文件空间；不读取 `.env`。
- 前端：`npm run test:authoring-forms`、`npm run test:result-visibility`、`npx tsc --noEmit --incremental false`；`git diff --check`。
- Now：本批平台修复和自动回归。Later：普通作者在真实浏览器中复验，并用27b重新起草真实标准核对；历史错误草稿不会被自动改写。Not needed：新服务、全局模型或部署策略、任意代码表达式、大型评测、业务数据迁移、commit/push/merge/部署。
- 测试使用fake模型、隔离PG和DOM，不能作为真实27b起草或真实业务浏览器验收。未读取/打印 `.env`，未修改全局测试入口，未使用禁用模型。

- 本批最终结果：后端 `test_decision*.py` **223项通过，0失败/0跳过**；`test:authoring-forms` **311项通过，0失败/0跳过**；`test:result-visibility` **190项通过，0失败/0跳过**（两套前端含重复用例，不合并为去重总数）；tsc和`git diff --check`通过。新增实测覆盖包括勾选/取消、刷新读回、直接修改即时取消勾选、后端未核对拒绝、接口CAS/哈希拒绝、公共PUT防伪、改回旧规则不复活、共享依赖失效、一句话改/回答问题/重新整理、扣分封顶自动回炉、共享输入引用及保守合并、明确时间/缺资料口径减问、技术hint隐藏与否定文案。

## 走查修复第五批（2026-10-29）
- 回答问题：模型修改请求带上问题与原文；结论行/选择行按所属整表修改（可拆行）；可顺带删除同一情况的占位转人工规则（remove_manual，宿主只认作用域内现有 id）。
- 回答后规则没变不再静默结题：给出“助手认为现有规则已经符合你的回答，请核对”，作者点“对，就是这样”才结题。
- 起草校验：转人工/结论行用“有资料”判断是否值或选择题时退回模型重写为“等于 是”。
- 章节各项满分合计超过本章满分时提示核对；含“是否”的是否题条件显示为“××：是/否”。
- 真实 qwen3.8-27b 重放草稿 d5829349 的 60～70 分问题：拆为有/无替代药四行，占位转人工规则删除。
