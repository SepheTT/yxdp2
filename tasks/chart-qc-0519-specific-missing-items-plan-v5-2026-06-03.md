# 病历质控0519 具体缺失项与人话输出修复计划 v5

日期：2026-06-03
状态：Final v5，已按用户决策选择方案 A（只修措辞，不改计数）
范围：`chart_qc_0519` / `病历质控0519` 的具体缺失项、人话输出、需复核/抽取缺口口径
基线：`origin/main@411335f1 fix: remediate chart qc 0519 document recognition [skip ci]`

## 0. 一句话结论

v5 保留 v4 的核心判断，但补上共享函数风险和实施顺序：

1. **计数/分组口径已选择方案 A**：本轮只修措辞，不拆分汇总计数和 status 枚举；继续沿用 0519 既有 `insufficient_as_issue` 公开口径。
2. **`3.1.1` 的首要修复是 field 解析**：先把 `诊疗记录完整：住院病案首页`、`医嘱单等齐全` 这类脏 token 清掉。
3. **present 匹配收紧是高风险防御，不默认和解析修复一起上**：先做解析并用真实病例验证；只有仍需要时，再最小范围收紧 `_formal_qc_item_is_present`。
4. **共享 helper 改动必须带爆炸半径防护**：`_split_formal_qc_item_list` 和 `_formal_qc_item_is_present` 服务多个 formal_qc checkpoint，不能只按 `3.1.1` 测。
5. **三件套不是已证实充分条件**：Phase 0 仍要导出 `present_labels`、field items、missing candidates，确认分类/切分轴没有继续污染 `3.1.1`。

本轮仍不新建平行四态契约，继续复用 `missing_required_inputs` / `extraction_gap:` 主通路，只补 `uncertain:` 需复核层和必要展示文案；汇总计数不在本轮范围内调整。

## 1. 计数/分组口径决策

用户已明确选择**方案 A：只修措辞，不改计数**。方案 B 作为后续可选产品改造保留在本节，便于以后重新评估，但不进入本轮实现范围。

### 1.1 当前行为

`chart_qc_0519_result_policy.py` 当前会把 `insufficient` / `insufficient_info` 对外转为 `issue`：

- `_convert_0519_outcome`：`status="issue"`。
- `_convert_0519_rule_result`：`status="issue"`、`result="0"`、`result_label="不通过"`。
- `_convert_0519_finding`：`finding_type="issue"`。
- `_convert_0519_doctor_report`：将这些项计入 `issue_count`，并把 `insufficient` 清零。

所以即使单条文案改成“需复核”或“抽取缺口”，汇总仍可能显示一堆 issue。

### 1.2 已拍板的本轮范围

**方案 A：只修措辞，不改计数。已选择。**

- 最小范围。
- 继续沿用 `chart_qc_0519_insufficient_as_issue_v1` 的保守策略。
- 最终说明必须明确：本轮不调整汇总计数和 status 枚举。
- 风险：用户仍会看到很多 issue，只是每条解释更清楚。

**方案 B：拆分真实问题、需复核、抽取缺口。后续可选，不进入本轮。**

- 新增展示分类，例如：
  - `public_category="issue"`
  - `public_category="review_needed"`
  - `public_category="extraction_gap"`
- doctor report / UI 汇总拆成：
  - `issue_count`
  - `review_needed_count`
  - `extraction_gap_count`
  - `converted_from_insufficient_count`
- 外部 API 保留旧字段，新增派生字段，避免破坏既有调用方。
- 实际范围更大：不只改 result policy，还要检查 doctor report、前端渲染、外部 API 消费方。

本轮按方案 A 执行。若后续要解决“看起来很多 issue”的汇总观感，再单独启动方案 B，避免把状态枚举、doctor report、前端和外部 API 一起卷入本轮。

## 2. 已核验基线

### 2.1 result_policy 主通路已存在

现有 `_issue_rationale_for_outcome` 已有三层雏形：

1. `extraction_gap:<checkpoint>:<reason>` -> 抽取缺口。
2. 普通 `missing_required_inputs` label -> 缺失内容。
3. 空结构化项 -> 坏 fallback：“未找到可支持……通过的依据”。

本轮主修：

- 新增 `uncertain:<checkpoint>:<reason>` -> 需复核。
- 替换最后 fallback。
- 按 §1 决策决定是否拆分计数/分组。

### 2.2 deterministic 路径已存在

`chart_qc_0519_deterministic.py` 已覆盖：

- `1.10.2` 会诊时限。
- `2.6.1` 死亡病例讨论时限。
- `3.2.2` 病程相似度。
- `3.3.1` 首页字段。

这些不重做，只补必要展示或已知边角。

### 2.3 `3.1.1` 确实进入 formal_qc 路径

静态路径已确认：

- `_checkpoint_from_formal_rule` 会自动装配 `deterministic_formal_qc.enabled = True`。
- `unresolved_action=insufficient_info` 在 `_FORMAL_QC_DIRECT_INSUFFICIENT_ACTIONS` 中。
- `3.1.1` field 文本不命中 `_FORMAL_QC_LLM_REQUIRED_PATTERNS`，不会被强制 LLM。

所以 `3.1.1` 的主要问题不在编译装配缺 key，而在 existing formal_qc 路径没有产出干净缺失项。

### 2.4 `3.1.1` 的待确认根因

已静态发现两个高概率问题：

1. `_split_formal_qc_item_list` 解析不干净。
   - 不按 `：` / `:` 去掉前缀。
   - 不剥 `等齐全`、`齐全`、`完整` 等修饰。
   - 可能产出 `诊疗记录完整：住院病案首页`、`医嘱单等齐全` 这类脏 item。
2. `_formal_qc_item_is_present` 有宽松子串风险。
   - 当前允许 `label in compact_item`。
   - 这可能让 present label `病案首页` 把脏 item `诊疗记录完整：住院病案首页` 误判为已存在。

但这两点不是充分条件。Phase 0 仍必须确认：

- `_formal_qc_present_section_labels` 产出的 present labels 是否可信。
- 文书分类/切分是否仍有错。
- 真实运行中 parsed field items、present labels、missing candidates 分别是什么。

如果 present labels 本身来自错误文书分类，解析修复仍可能误报，那属于分类/证据轴，不是 field 解析轴。

### 2.5 签字类根因

`_FORMAL_QC_LLM_REQUIRED_PATTERNS` 包含 `签字` / `签名`。签字/授权/同意类 checkpoint 会被强制路由到 LLM。

本轮处理原则：

- 先对账 `65b48163` 为什么把签字/签名放进 forced LLM。
- 无可靠签名块 OCR 时输出 `uncertain:`。
- 只有文书存在且签名块明确为空，才输出“缺少患方签字/医师签字”。

## 3. 非目标

- 不新建替代 `missing_required_inputs` 的平行四态主契约。
- 不重做 `411335f1` 已有 deterministic 计算器。
- 不全量拆解所有 0519 规则。
- 不承诺本轮可靠识别全部手写签名。
- 不用 `_condition_obligation_*` 做 `3.1.1` 逐文书适用性判断。
- 本轮已选择方案 A，不调整汇总计数和 status 枚举。

## 4. Phase 0：路径诊断包

目标：确认 top offender 的真实代码路径和计数影响，特别是 `3.1.1` 的解析/匹配/分类三个轴。

### 4.1 导出字段

对所有非 pass 或 public wording 异常 checkpoint 导出：

- checkpoint id
- unit id
- status / original_status
- source / confidence
- raw rationale
- public rationale
- `missing_required_inputs`
- selected section ids
- result_policy 层级：
  - extraction_gap
  - missing
  - uncertain
  - fallback
- public count 分类：
  - 当前是否被计入 issue
  - 若后续启动方案 B，可复用该诊断结果判断应归为 issue / review_needed / extraction_gap 哪类

### 4.2 `3.1.1` 额外导出

必须导出：

- raw `field/check_field`
- `_split_formal_qc_item_list` 当前输出
- 清理后的候选输出
- `_formal_qc_present_section_labels` 输出
- `_formal_qc_item_is_present` 对每个 item 的判定
- missing candidates
- section inventory / section_type / semantic_role 摘要
- OCR 失败页或 section cache 异常

### 4.3 top offender 分类

- `result_policy_fallback_only`
- `formal_qc_field_parse_bug`
- `formal_qc_present_match_bug`
- `formal_qc_field_applicability_gap`
- `classification_or_section_gap`
- `forced_llm_semantic_empty_missing`
- `evidence_selector_gap`
- `ocr_or_field_gap`
- `counting_misclassification`

验收：

- 生成 `tasks/chart-qc-0519-specific-missing-items-audit-YYYY-MM-DD.{json,md}`。
- 记录本轮已选择方案 A，并把计数拆分列为后续可选范围。
- 明确 `3.1.1` 先修解析是否已足够，是否需要收紧 present 匹配。

## 5. Phase A：result_policy 话术与计数

### 5.1 所有方案都做

1. 保留现有：
   - `extraction_gap:` -> 抽取缺口。
   - 普通 label -> 缺失内容。
2. 新增：
   - `uncertain:<checkpoint>:<reason>` -> 需复核。
3. `_missing_labels`：
   - 已经过滤 `extraction_gap:`，不重复改。
   - 新增过滤/分流 `uncertain:`。
   - 保留 `_SECTION_MISSING_RE`、`_SECTION_ROLE_LABELS`、`formal_rule:` 等现有标记约定。
4. 最后 fallback：
   - 不再输出“未找到可支持……通过的依据”。
   - 改为：“需复核：该质控项未产出可验证的具体缺失项，请检查证据选择、OCR/字段抽取或规则配置。”

### 5.2 后续方案 B（不进入本轮）

新增或派生：

- `public_category="issue"`
- `public_category="review_needed"`
- `public_category="extraction_gap"`

doctor report / UI 汇总：

- `issue_count` 只统计真实 issue。
- `review_needed_count` 统计需复核。
- `extraction_gap_count` 统计抽取缺口。

兼容：

- 旧字段不删除。
- external result 新增字段，legacy status 可短期保留。
- 前端需要检查是否已有分组展示位置；没有则需补 UI 展示，不应只改后端 counts。

## 6. Phase B：`3.1.1` formal_qc 修复

### 6.1 优先修 field/check_field 解析

这是第一优先级，先独立验证。

任务：

1. 支持按 `：` / `:` 去掉前缀：
   - `诊疗记录完整：住院病案首页、入院记录...` -> 从 `住院病案首页` 开始。
2. 清理尾部修饰：
   - `等齐全`
   - `齐全`
   - `完整`
   - `规范`
3. 括号处理要谨慎：
   - 现有全局剥括号会影响所有 formal_qc clause。
   - `特殊检查（特殊治疗）同意书`、`病危（重）通知书` 不能被清理坏。
   - 优先在 `3.1.1` field 解析路径做小范围处理；若改共享 `_split_formal_qc_item_list`，必须走 §6.4 回归门。
4. 别名归一化复用 `_FORMAL_QC_ROLE_DISPLAY_LABELS` 和 present_labels 现有机制，不另起一套。

验收：

- 原始 `3.1.1` field 文本能解析出干净文书清单。
- 不出现 `诊疗记录完整：住院病案首页`、`医嘱单等齐全`。
- 真实病例复跑看 `3.1.1` 是否已经产出合理 missing/gap/uncertain。

### 6.2 视情况收紧 present 匹配

这一步不是无条件必做。

触发条件：

- Phase 0 或 6.1 后仍证明 `_formal_qc_item_is_present` 的宽松匹配导致误判。

原则：

- 优先去掉或限制 `label in compact_item`。
- 保留合理方向的匹配，例如干净 item `病案首页` 命中 present label `住院病案首页`，但最好通过别名表完成，而不是全局子串。
- 如果需要包含匹配，使用白名单或规范化别名。

风险：

- `_formal_qc_item_is_present` 服务所有 formal_qc checkpoint。
- 收紧后，其他 checkpoint 可能从 present 翻成 missing，制造新 issue。

验收：

- 必须通过 §6.4 跨 checkpoint 回归。

### 6.3 field item 适用性裁剪

在 field 解析干净后再做。

任务：

1. 新增或局部实现 `_formal_qc_field_item_triggered(item, context_text, present_labels)`。
2. 复用 `_formal_qc_clause_triggered` 的 context/present_labels 思想，不复用 `_condition_obligation_*`。
3. 逐文书适用性：
   - 手术记录、手术同意书、术前讨论、术后病程、手术安全核查、手术清点：仅有手术/操作证据时触发。
   - 麻醉记录、麻醉同意书、麻醉术前/术后访视：仅有麻醉证据时触发。
   - 输血治疗知情同意书：仅有输血证据时触发。
   - 病危/病重通知书：仅有病危/病重证据时触发。
   - 出院记录：死亡病例单独处理。
   - 病案首页、入院记录、病程记录、医嘱单、体温单：基础住院文书，默认触发；若 OCR/section cache 不完整，进入 `extraction_gap:`。
4. 不适用文书不进入缺失列表。
5. 无法判断适用性时进入 `uncertain:`。

验收：

- `3.1.1` 输出适用文书的具体缺失。
- 非适用文书不报缺失。
- rationale 可包含“已找到：...”和“缺少：...”，但不新增主契约。

### 6.4 共享函数爆炸半径防护

如果修改 `_split_formal_qc_item_list` 或 `_formal_qc_item_is_present` 共享 helper，必须加跨 checkpoint 回归。

原因：

- `_split_formal_qc_item_list` 同时服务 field 路径和 check_rule clause 路径。
- `_formal_qc_item_is_present` 服务所有 formal_qc 存在性判断。

防护方式二选一：

**优先方案：独立窄路径。**

- 为 `3.1.1` / field 文书清单增加局部解析和匹配包装。
- 尽量不改变共享 helper 行为。

**备选方案：改共享 helper，但加回归门。**

- 导出修改前后所有 formal_qc checkpoint 的 parsed items / present / missing diff。
- diff 中任何新增 missing 都要人工确认。
- 至少覆盖：
  - `3.1.1`
  - 签字/授权类
  - 文书存在性类
  - 条件义务类
  - 首页字段类

验收：

- 不因共享 helper 改动凭空增加新的假 issue。

## 7. Phase C：签字/授权/知情同意类

目标：处理 forced LLM 空 issue -> fallback。

任务：

1. 对账 `65b48163`：
   - 为什么 `签字` / `签名` 被放进 `_FORMAL_QC_LLM_REQUIRED_PATTERNS`。
   - 哪些签字类 checkpoint 确实需要 LLM。
   - 哪些只是文书存在性。
2. 文书存在性走 formal_qc / section inventory。
3. 签名块 OCR 不可靠时输出：
   - `uncertain:<checkpoint>:无法自动确认患方/医师签名`
4. 文书存在且签名块明确为空时，才输出普通缺失 label。
5. 授权委托书仅在非患者本人签署条件触发时检查；触发条件无法确认时输出 `uncertain:`。

验收：

- 签字类不再落 fallback。
- 不能确认签名时展示“需复核”，不是“缺少签字”。

## 8. Phase D：top offender 证据选择增量

仅处理 Phase 0 证明的问题：

- `2.2.3`：入院时间、首次病程记录、首次上级医师查房记录。
- `1.4.x` / `1.5.x`：操作/手术记录、医嘱、同意书、麻醉相关文书。
- `1.2.x`：普通出院 vs 死亡病例。

验收：

- 证据不足时写 `extraction_gap:` 或 `uncertain:`。
- 不因证据窗口太窄生成空 issue。

## 9. Phase E：LLM 小范围校验

仅当 Phase 0 证明某 top offender 必须由 LLM 输出具体缺失项时启用。

规则：

- LLM 输出普通 missing label 必须带证据。
- quote 能命中 selected section 原文，才保留为 missing。
- quote 不存在、只引用规则原文、或没有 evidence_section_id，降级 `uncertain:`。
- LLM 只说“未找到支持通过依据”，丢弃并进入 fallback 守护。

## 10. 测试计划

### 10.1 result_policy

- `extraction_gap:` 展示为抽取缺口。
- 普通 label 展示为缺失内容。
- `uncertain:` 展示为需复核。
- 空结构化项不再输出禁用句式。
- 若选方案 B：
  - extraction gap 不计入真实 issue_count。
  - review_needed 不计入真实 issue_count。
  - 前端和 doctor report 显示分类一致。
  - external result 兼容旧字段。

### 10.2 `3.1.1`

- 原始 field 文本解析为干净文书清单。
- 垃圾 token 不再出现。
- `present_labels` 导出可读。
- 非手术病例不报手术/麻醉文书缺失。
- 手术病例缺对应文书时才报缺。
- 死亡病例不机械报普通出院记录缺失。
- rationale 包含“已找到”和“缺少”两类文书清单。

### 10.3 共享 helper 回归

如动共享 helper：

- 修改前后所有 formal_qc checkpoint 的 missing diff。
- 新增 missing 必须逐条确认。
- 条件义务类 checkpoint 不得因解析/匹配收紧新增假缺失。

### 10.4 签字类

- forced LLM 空 issue 不落 fallback。
- 签名块无法确认时输出 `uncertain:`。
- 明确空签名块才输出 missing label。

### 10.5 集成

真实病例复跑，导出：

- before/after public wording
- `missing_required_inputs`
- result_policy 层级
- public_category
- doctor report counts
- selected sections
- execution path
- `3.1.1` parsed items / present labels / missing candidates

## 11. 推荐执行顺序

1. 从 `origin/main@411335f1` 或更新版本新建实现分支。
2. 按已拍板的方案 A 执行：只修措辞，不改计数和 status 枚举。
3. 做 Phase 0 诊断包，重点记录计数影响和 `3.1.1` 三轴数据。
4. 改 result_policy fallback + `uncertain:`；不处理 public_category / counts / UI 汇总拆分。
5. 先修 `3.1.1` field 解析。
6. 复跑真实病例，判断是否还需要收紧 present 匹配。
7. 补 field item 适用性裁剪。
8. 如改共享 helper，跑跨 checkpoint 回归。
9. 处理签字类 forced LLM 路由。
10. 只对 top offender 修证据选择和 LLM 小范围校验。
11. 真实病例复跑，确认禁用句式消失、计数口径符合拍板、没有新假缺失。

## 12. 完成标准

1. 不再出现“未找到可支持……通过的依据”。
2. 继续复用 `missing_required_inputs` / `extraction_gap:` 主通路。
3. 新增 `uncertain:` 需复核层。
4. 计数/分组口径有明确产品决策，并按决策实现或声明非目标。
5. `3.1.1` 能输出干净、适用的具体缺失文书清单。
6. `3.1.1` 不报非适用文书缺失。
7. 若动共享 helper，必须证明没有跨 checkpoint 新假缺失。
8. 签字类无法确认时输出需复核，不输出假签字缺失。
9. 所有路由变更完成 `65b48163` 对账。
