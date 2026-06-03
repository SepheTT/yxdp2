# 病历质控0519 具体缺失项与人话输出修复计划 v4

日期：2026-06-03
状态：Draft v4
范围：`chart_qc_0519` / `病历质控0519` 的具体缺失项、人话输出、需复核/抽取缺口口径
基线：`origin/main@411335f1 fix: remediate chart qc 0519 document recognition [skip ci]`

## 0. 一句话结论

v4 保留 v3 的收窄方向，但补上两件关键事：

1. **计数/分组口径必须先拍板**：只改措辞是不够的。当前 0519 公开策略会把 `insufficient` / `insufficient_info` 全部转成 `issue`，doctor report 计数也把抽取缺口和需复核计入 issue。要么本轮明确“不改计数，只改措辞”，要么就把“真实问题 / 需复核 / 抽取缺口”从汇总上拆开。
2. **`3.1.1` 不再作为开放诊断**：静态代码已经能确认它会进入 existing formal_qc 路径。真正要修的是三件套：
   - 修 `_split_formal_qc_item_list` 对 `field/check_field` 的解析。
   - 收紧 `_formal_qc_item_is_present` 的子串匹配。
   - 给 field item 增加逐文书适用性裁剪。

本轮仍不新建平行四态契约，继续复用 `missing_required_inputs` / `extraction_gap:` 这条既有主通路，只补 `uncertain:` 需复核层和必要的计数口径决策。

## 1. 计数/分组口径决策

### 1.1 当前基线行为

`backend/app/services/chart_qc_0519_result_policy.py` 在 `411335f1` 中：

- `_convert_0519_outcome(...)`
  - 将 `insufficient` / `insufficient_info` 转为 `status="issue"`。
- `_convert_0519_rule_result(...)`
  - 将 `insufficient` / `insufficient_info` 转为 `status="issue"`、`result="0"`、`result_label="不通过"`。
- `_convert_0519_finding(...)`
  - 将 `finding_type=insufficient/insufficient_info` 转为 `finding_type="issue"`。
- `_convert_0519_doctor_report(...)`
  - 将 report item 的 `insufficient` 转为 `issue`。
  - 重新计算 `counts` 时把这些项计入 `issue_count`，并把 `insufficient` 清零。

这意味着：即使文案改成“需复核”或“抽取缺口”，汇总数字仍会显示为很多 `issue`。

### 1.2 这是产品口径，不是纯技术 bug

`chart_qc_0519_insufficient_as_issue_v1` 是之前有意选择的保守策略：未能证明通过的质控项，不静默放过。

但用户现在明确反馈：系统没看全、OCR 没抽到、无法确认，不应该和病历真实缺陷混在一起。这个反馈影响产品口径。

### 1.3 本轮必须二选一

**方案 A：只修措辞，不改计数。**

- scope 小。
- 继续把需复核/抽取缺口计入 issue。
- 必须在非目标中明确声明：本轮不调整汇总计数和 status 枚举。
- 风险：用户仍会看到很多 issue，只是每条话术更清楚。

**方案 B：拆分真实问题、需复核、抽取缺口。**

- 修改 public detail / doctor report / external result 的统计口径。
- 保守策略仍可保留，但展示上不把系统缺口伪装成病历缺陷。
- 建议新增或派生展示字段：
  - `issue_count`
  - `review_needed_count`
  - `extraction_gap_count`
  - `converted_from_insufficient_count`
- 对单项可继续保留 `original_status` 和 `conversion_policy`，但展示层用 `public_category` 区分：
  - `issue`
  - `review_needed`
  - `extraction_gap`

建议：按当前用户反馈，优先选择方案 B。若担心外部 API 兼容，可以先只在 UI/doctor report 层拆分，外部旧字段保持兼容并新增派生字段。

## 2. 已核验基线事实

### 2.1 result_policy 主通路已存在

现有 `_issue_rationale_for_outcome` 已有三层雏形：

1. `extraction_gap:<checkpoint>:<reason>` -> 抽取缺口文案。
2. 普通 `missing_required_inputs` label -> 缺失内容。
3. 空结构化项 -> 坏 fallback：“未找到可支持……通过的依据”。

本轮主修：

- 增加 `uncertain:<checkpoint>:<reason>` -> 需复核文案。
- 替换最后 fallback。
- 根据 §1 拍板，决定是否拆分计数/分组。

### 2.2 deterministic 路径已存在

`backend/app/services/chart_qc_0519_deterministic.py` 已覆盖：

- `1.10.2` 会诊时限。
- `2.6.1` 死亡病例讨论时限。
- `3.2.2` 病程相似度。
- `3.3.1` 首页字段。

它已用 `extraction_gap:<checkpoint>:<reason>` 格式输出抽取缺口。本计划不重做这些。

### 2.3 3.1.1 的 formal_qc 装配已确认

不需要再把“是否进入 explicit formal_qc 路径”作为开放问题。

静态路径：

- `_checkpoint_from_formal_rule(...)` 会根据 formal rule 的 `execution` 自动装配：
  - `deterministic_formal_qc.enabled = True`
  - `engine = document_field_hints_v1`
  - `unresolved_action = insufficient_info`
- `unresolved_action=insufficient_info` 在 `_FORMAL_QC_DIRECT_INSUFFICIENT_ACTIONS` 内。
- `3.1.1` 的 field 文本不命中 `_FORMAL_QC_LLM_REQUIRED_PATTERNS`，不会被强制 LLM。

因此 `3.1.1` 确实会走 `_formal_qc_missing_items(...)`。问题不是编译装配缺 key。

### 2.4 3.1.1 的具体缺陷

当前 `3.1.1` 文书清单在 `field/check_field` 文本中。已有代码问题：

1. `_split_formal_qc_item_list(...)` 解析不干净。
   - 不按中文冒号 `：` 切掉前缀。
   - 不剥掉“完整”“等齐全”等修饰词。
   - 会把 `诊疗记录完整：住院病案首页`、`医嘱单等齐全` 这类垃圾 token 当 item。
2. `_formal_qc_item_is_present(...)` 子串匹配太宽。
   - 当前逻辑是 `compact_item == label or compact_item in label or label in compact_item`。
   - 这会让 `病案首页` 命中 `诊疗记录完整：住院病案首页` 这样的垃圾 token，从而误判为 present。
3. field/check_field 路径没有逐文书适用性裁剪。
   - `check_rule` clause 里已有 `_formal_qc_clause_triggered(...)`。
   - 但 `3.1.1` 的长文书清单来自 `field/check_field`，不经过 clause trigger。

Phase B 必须按这个三件套修，不再泛泛写“诊断 3.1.1 为什么没输出”。

### 2.5 签字类根因仍是 forced LLM 路由

`_FORMAL_QC_LLM_REQUIRED_PATTERNS` 包含 `签字` / `签名`。

签字/授权/同意类 checkpoint 会被 `_formal_qc_requires_llm_semantic_judgment(...)` 强制路由到 LLM。LLM 若返回无结构化缺失，result_policy 就落最后 fallback。

本轮处理重点：

- 先对账 `65b48163` 为什么把签字/签名放进 forced LLM。
- 无可靠签名块 OCR 时输出 `uncertain:`，不输出假“缺少签字”。

## 3. 非目标

- 不新建替代 `missing_required_inputs` 的平行四态主契约。
- 不重做 `411335f1` 已有 deterministic 计算器。
- 不全量拆解所有 0519 规则。
- 不承诺本轮可靠识别全部手写签名。
- 不用 `_condition_obligation_*` 做 `3.1.1` 逐文书适用性判断。
- 如果选择 §1 方案 A，则不调整汇总计数和 status 枚举；但必须在最终说明中明确该限制。

## 4. Phase 0：路径诊断包

目标：仍保留 Phase 0，但不再用它确认已静态确认的 `3.1.1` formal_qc 装配；它用于确定 top offender 和计数影响。

### 4.1 必须导出

从最新真实运行导出所有非 pass / 或 public wording 异常 checkpoint：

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
  - 是否应展示为 review_needed / extraction_gap

### 4.2 top offender 分类

- `result_policy_fallback_only`
- `formal_qc_field_parse_bug`
- `formal_qc_present_match_bug`
- `formal_qc_field_applicability_gap`
- `forced_llm_semantic_empty_missing`
- `evidence_selector_gap`
- `ocr_or_section_gap`
- `counting_misclassification`

验收：

- 生成 `tasks/chart-qc-0519-specific-missing-items-audit-YYYY-MM-DD.{json,md}`。
- 明确本轮选择 §1 方案 A 还是 B。

## 5. Phase A：result_policy 话术与计数

### 5.1 所有方案都要做

1. 保留现有：
   - `extraction_gap:` -> 抽取缺口。
   - 普通 label -> 缺失内容。
2. 新增：
   - `uncertain:<checkpoint>:<reason>` -> 需复核。
3. 修改 `_missing_labels`：
   - 已经过滤 `extraction_gap:`，不重复做。
   - 新增过滤/分流 `uncertain:`。
   - 保留已有 `_SECTION_MISSING_RE`、`_SECTION_ROLE_LABELS`、`formal_rule:` 约定。
4. 修改最后 fallback：
   - 不再输出“未找到可支持……通过的依据”。
   - 改为“需复核：该质控项未产出可验证的具体缺失项，请检查证据选择、OCR/字段抽取或规则配置。”

### 5.2 如果选择方案 B

新增公开分类：

- `public_category="issue"`：真实缺失/不符合。
- `public_category="review_needed"`：`uncertain:` 或无结构化项 fallback。
- `public_category="extraction_gap"`：`extraction_gap:`。

调整 doctor report counts：

- `issue` 只统计真实 issue。
- `review_needed` 统计需复核。
- `extraction_gap` 统计抽取缺口。
- 保留 `converted_from_insufficient` 或 `original_insufficient` 供追踪。

外部 API：

- 旧字段不删除。
- 新增派生分类字段。
- 如果 legacy 调用方依赖 `status=issue`，可短期保留 status，但展示层/新字段拆分。

验收：

- 禁用句式消失。
- 若选 B，汇总不再把抽取缺口/需复核计为真实 issue。

## 6. Phase B：3.1.1 formal_qc 三件套

目标：让 `3.1.1` 通过 existing formal_qc 路径输出干净、适用的文书缺失清单。

### 6.1 修 field/check_field 解析

任务：

1. `_split_formal_qc_item_list(...)` 支持中文冒号、英文冒号：
   - `诊疗记录完整：住院病案首页、入院记录...` -> 去掉前缀。
2. 去掉尾部修饰：
   - `等齐全`
   - `齐全`
   - `完整`
   - `规范`
3. 保留真实文书名：
   - `住院病案首页` -> `病案首页` 或保留原名但能映射。
   - `特殊检查（特殊治疗）同意书` 不应被括号清理破坏成不完整语义。
4. 对 3.1.1 建单元测试，输入原始 field 文本，断言输出干净 item 列表。

验收：

- 不再出现 `诊疗记录完整：住院病案首页`、`医嘱单等齐全` 这种垃圾 item。

### 6.2 收紧 present 匹配

任务：

1. `_formal_qc_item_is_present(...)` 不再允许无条件 `label in compact_item`。
2. 仅允许：
   - 完全相等。
   - 经别名归一化后相等。
   - item 是规范文书名且 label 是同义 display label。
3. 对少数确需包含匹配的情况建立白名单，而不是全局子串。
4. 加反例测试：
   - `病案首页` 不能让垃圾 token `诊疗记录完整：住院病案首页` 自动变成 present。
   - `医嘱单` 不能让 `医嘱单等齐全` 被当成干净 item。

验收：

- 宽松子串不再掩盖 field 解析错误。

### 6.3 增加 field item 适用性裁剪

任务：

1. 新增 `_formal_qc_field_item_triggered(item, context_text, present_labels)`。
2. 复用 `_formal_qc_clause_triggered` 的 context/present_labels 思想，不复用 `_condition_obligation_*`。
3. 逐文书适用性：
   - 手术记录、手术同意书、术前讨论、术后病程、手术安全核查、手术清点：仅有手术/操作证据时触发。
   - 麻醉记录、麻醉同意书、麻醉术前/术后访视：仅有麻醉证据时触发。
   - 输血治疗知情同意书：仅有输血证据时触发。
   - 病危/病重通知书：仅有病危/病重证据时触发。
   - 出院记录：死亡病例单独处理，不机械报普通出院记录缺失。
   - 病案首页、入院记录、病程记录、医嘱单、体温单：基础住院文书，默认触发；如果 OCR/section cache 不完整，进入 `extraction_gap:`。
4. 不适用文书不进入缺失列表。
5. 无法判断适用性时进入 `uncertain:`。

验收：

- `3.1.1` 输出适用文书的具体缺失。
- 非适用文书不报缺失。
- 输出中可附“已找到”文本：病案首页、入院记录、病程记录等，提高用户信任度。该“已找到”可先放在 rationale 文本，不必新增主契约。

## 7. Phase C：签字/授权/知情同意类

目标：处理 forced LLM 空 issue -> fallback。

任务：

1. 对账 `65b48163`：
   - 为什么 `签字` / `签名` 被放进 `_FORMAL_QC_LLM_REQUIRED_PATTERNS`。
   - 哪些签字类 checkpoint 确实需要 LLM。
   - 哪些只是文书存在性。
2. 文书存在性走 formal_qc/section inventory。
3. 签名块 OCR 不可靠时输出：
   - `uncertain:<checkpoint>:无法自动确认患方/医师签名`
4. 文书存在且签名块明确为空时，才输出普通缺失 label：
   - `患方签字`
   - `医师签字`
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

验收：

- LLM 不凭空制造“缺少 XXX”。
- 校验不扩成全量新平台。

## 10. 测试计划

### 10.1 result_policy

- `extraction_gap:` 展示为抽取缺口。
- 普通 label 展示为缺失内容。
- `uncertain:` 展示为需复核。
- 空结构化项不再输出禁用句式。
- 若选 B：
  - extraction gap 不计入真实 issue_count。
  - review_needed 不计入真实 issue_count。
  - legacy 字段兼容。

### 10.2 3.1.1 formal_qc

- 原始 field 文本解析为干净文书清单。
- 垃圾 token 不再出现。
- present 匹配反例。
- 非手术病例不报手术/麻醉文书缺失。
- 手术病例缺对应文书时才报缺。
- 死亡病例不机械报普通出院记录缺失。
- rationale 包含“已找到”和“缺少”两类文书清单。

### 10.3 签字类

- forced LLM 空 issue 不落 fallback。
- 签名块无法确认时输出 `uncertain:`。
- 明确空签名块才输出 missing label。

### 10.4 集成

真实病例复跑，导出：

- before/after public wording
- `missing_required_inputs`
- result_policy 层级
- public_category
- doctor report counts
- selected sections
- execution path

## 11. 推荐执行顺序

1. 从 `origin/main@411335f1` 或更新版本新建实现分支。
2. 先拍板 §1：只修措辞，还是拆分计数。
3. 做 Phase 0 诊断包，重点记录计数影响。
4. 改 result_policy fallback + `uncertain:`；若选 B，同步改 public_category / counts。
5. 修 `3.1.1` 三件套：field 解析、present 匹配、field 适用性。
6. 处理签字类 forced LLM 路由。
7. 只对 top offender 修证据选择。
8. 只对仍必须 LLM 产缺失项的 top offender 加 quote 校验。
9. 真实病例复跑，确认禁用句式消失、计数口径符合拍板、没有新假缺失。

## 12. 本轮完成标准

1. 不再出现“未找到可支持……通过的依据”。
2. 继续复用 `missing_required_inputs` / `extraction_gap:` 主通路。
3. 新增 `uncertain:` 需复核层。
4. 计数/分组口径有明确产品决策，并按决策实现或声明非目标。
5. `3.1.1` 能输出干净、适用的具体缺失文书清单。
6. `3.1.1` 不报非适用文书缺失。
7. 签字类无法确认时输出需复核，不输出假签字缺失。
8. 所有路由变更完成 `65b48163` 对账。

