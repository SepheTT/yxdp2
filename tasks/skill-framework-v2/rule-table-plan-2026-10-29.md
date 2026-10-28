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
