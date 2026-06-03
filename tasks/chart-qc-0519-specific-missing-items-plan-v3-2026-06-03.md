# 病历质控0519 具体缺失项与人话输出修复计划 v3

日期：2026-06-03
状态：Draft v3
范围：`chart_qc_0519` / `病历质控0519` 的具体缺失项判断、人话输出、抽取缺口分层
基线：`origin/main@411335f1 fix: remediate chart qc 0519 document recognition [skip ci]`

## 0. 一句话结论

v3 不再把“四态结构化契约”作为一套新并行系统来建。

`411335f1` 里已经有一条能跑通的人话输出主通路：

- `missing_required_inputs` 中的 `extraction_gap:<checkpoint>:<reason>` 会被 `chart_qc_0519_result_policy.py` 展示成“自动质控抽取缺口”，并明确说明“不应解读为病历原文一定缺少”。
- `missing_required_inputs` 中的普通 label 会被展示成“缺失内容”。
- 只有两者都为空时，才会落到坏 fallback：“未找到可支持……通过的依据”。

因此本轮最小正确路径不是新建 found/missing/uncertain/extraction_gap 四态契约，而是：

1. 先用 Phase 0 查清每个 top offender 当前到底走哪条已有代码路径。
2. 修已有路径，让它产出 `missing_required_inputs` 中的具体 label 或 `extraction_gap:` 标记。
3. 只补一个缺失层：`uncertain:` / 需复核，避免无法确认时被误当缺失。
4. found_items 作为可选正向证据展示，不作为本轮 result policy 主契约。
5. 禁止最后的“未找到可支持规则原文通过的依据”fallback 继续对外出现。

## 1. 已核验基线事实

### 1.1 result_policy 已有三层雏形

`backend/app/services/chart_qc_0519_result_policy.py` 的 `_issue_rationale_for_outcome` 在 `411335f1` 中已经按顺序处理：

1. `_extraction_gap_reasons(outcome)`
   - 来源：`missing_required_inputs` 中的 `extraction_gap:<checkpoint>:<reason>`。
   - 输出：“系统未能抽取该质控项所需字段……不应解读为病历原文一定缺少上述内容。”
2. `_missing_labels(outcome)`
   - 来源：`missing_required_inputs` 中的普通 label。
   - 输出：“缺失内容：...”。
3. fallback
   - 两者都为空时才输出：“病历中未找到可支持……通过的依据”。

所以本轮不需要另起一套四态结果总线。真正缺的是：

- 让 top offender 不再空着 `missing_required_inputs`。
- 增加 `uncertain:` 标记并让 result policy 展示“需复核”。
- 把最后 fallback 改为安全的“需复核：缺少结构化判断依据”，不再引用整条规则原文。

### 1.2 deterministic 路径已按约定吐 extraction_gap

`backend/app/services/chart_qc_0519_deterministic.py` 中 `_extraction_gap(...)` 已经输出：

```text
extraction_gap:<checkpoint_id>:<reason>
```

当前确定性覆盖范围：

- `1.10.2` 会诊时限。
- `2.6.1` 死亡病例讨论时限。
- `3.2.2` 病程相似度。
- `3.3.1` 首页字段。

本计划不重做这些，只在需要时补展示和少量已知边角。

### 1.3 形式质控已有文书存在性判断

`backend/app/graph/nodes/run_reasoning_units.py` 中已有：

- `_formal_qc_missing_items(...)`
- `_formal_qc_present_section_labels(...)`
- `_formal_qc_clause_triggered(...)`
- `_FORMAL_QC_ROLE_DISPLAY_LABELS`

这些已经能从 section inventory / section labels 推断一部分文书是否存在。

因此 `3.1.1` 不应新建一个平行“文书完整性引擎”，而应先查清当前为什么这条已有 formal_qc 路径没有产出具体 `missing_required_inputs`。

### 1.4 真正该复用的适用性逻辑

v2 写错了复用目标。

不应复用 `_condition_obligation_*` / `na_as_pass` 作为 `3.1.1` 文书义务判断基础。这个机制是 LLM 结果后的 checkpoint 级 NA->PASS 翻转，依赖 LLM 自然语言里的“局部麻醉/未见特殊药物”等关键词，不适合做逐文书适用性判断。

本轮应复用和扩展：

- `_formal_qc_clause_triggered(...)`
- formal_qc 的 context / present_labels 路径

需要补的是：当前适用性门主要作用在 `check_rule` clause，`3.1.1` 的长文书清单在 `field/check_field` 路径，可能没有经过逐项适用性裁剪。

### 1.5 签字类坏输出的真实触发点

`_FORMAL_QC_LLM_REQUIRED_PATTERNS` 包含：

- `签字`
- `签名`

因此签字/授权/同意类 checkpoint 会被 `_formal_qc_requires_llm_semantic_judgment(...)` 强制路由到 LLM。LLM 若返回无结构化缺失的 issue，result_policy 就会落到最后 fallback。

所以签字类第一修复点不是“病例适用性门”，而是：

- 明确签字类是否继续强制 LLM。
- 如果继续 LLM，必须要求 LLM 产出可用的 `missing_required_inputs` / `extraction_gap:` / `uncertain:`。
- 如果不继续 LLM，必须有确定性签名块能力，否则只能落 `uncertain:`。

### 1.6 65b48163 对账不能丢

`65b48163 fix: route formal qc semantic checks to llm` 主动把相似度、时限、前后一致、签字等语义检查扩大路由到 LLM。

任何从 LLM 抢回 Python / formal_qc 的 checkpoint，都必须先回答：

- 当时为什么被放进 `_FORMAL_QC_LLM_REQUIRED_PATTERNS`。
- 是否因为旧确定性逻辑误报。
- 本次是否有更可靠的结构化输入。

本轮目标是消灭坏输出，不是盲目撤销 `65b48163`。

## 2. 当前问题重述

当前坏输出主要不是“不知道怎么说人话”，而是 top offender 没有把具体 label 写入已有总线：

- 能确定缺失的，应写普通 label 到 `missing_required_inputs`。
- 是系统没抽到的，应写 `extraction_gap:<checkpoint>:<reason>`。
- 是无法确认的，应写新增 `uncertain:<checkpoint>:<reason>`。
- 三者都没有时，不允许 fallback 到“未找到可支持规则原文通过的依据”。

## 3. 非目标

- 不新建一套替代 `missing_required_inputs` 的四态主契约。
- 不重做 `411335f1` 已有的 deterministic 计算器。
- 不重写整个 0519 规则编译器。
- 不全量拆解所有 0519 规则。
- 不承诺本轮可靠识别全部手写签名。
- 不用 `_condition_obligation_*` 作为 `3.1.1` 文书适用性判断基础。

## 4. Phase 0：路径诊断先行

目标：每个 top offender 先标出当前确切代码路径，再决定改已有函数还是新增小逻辑。

### 4.1 诊断对象

从最新真实运行中选取：

- 所有公开结果包含禁用句式的 checkpoint。
- 所有 `status=issue/insufficient` 且 `missing_required_inputs=[]` 的 checkpoint。
- 典型坏输出：
  - 签字/授权/知情同意类。
  - `3.1.1` 文书完整性。
  - `2.2.3` 首次上级医师查房。
  - `1.4.x` / `1.5.x` 操作/手术类。
  - 仍被 UI 展示成真实问题的 extraction gap。

### 4.2 每项必须导出

每个 checkpoint 输出：

- checkpoint id
- unit id
- status / source / confidence
- raw result
- public result
- `missing_required_inputs`
- selected section ids
- execution engine
- 是否命中 `_formal_qc_requires_llm_semantic_judgment`
- 是否命中 deterministic resolver
- 是否进入 `_resolve_unresolved_formal_qc_results`
- `_formal_qc_missing_items` 的候选 items / present_labels / missing_items
- 是否被 result_policy 落到 extraction_gap / missing / fallback

### 4.3 路径分类

至少分为：

- `deterministic_path`
- `formal_qc_missing_path`
- `formal_qc_field_path_without_applicability`
- `forced_llm_semantic_path`
- `evidence_selector_gap`
- `result_policy_fallback_only`
- `ocr_or_section_gap`

验收：

- 生成 `tasks/chart-qc-0519-specific-missing-items-audit-YYYY-MM-DD.{json,md}`。
- 后续 Phase 只能处理 Phase 0 确认的 top offender，不预设新建大机制。

## 5. Phase A：修 result_policy 的最后 fallback

目标：不等后续全修完，先让最坏的话术消失，同时不制造假缺失。

任务：

1. 保留现有两层：
   - `extraction_gap:` -> 自动质控抽取缺口。
   - 普通 label -> 缺失内容。
2. 新增第三层：
   - `uncertain:<checkpoint>:<reason>` -> 需人工复核。
3. 修改 `_missing_labels`：
   - 忽略 `extraction_gap:`。
   - 忽略或分流 `uncertain:`，不能把它当缺失 label。
4. 修改 `_issue_rationale_for_outcome` 最后 fallback：
   - 不再输出“未找到可支持……通过的依据”。
   - 输出：“需复核：该质控项未产出可验证的具体缺失项，请检查证据选择、OCR/字段抽取或规则配置。”

验收：

- public detail / external result 不再出现：
  - `未找到可支持`
  - `通过的依据`
  - 完整规则原文作为缺失项
- 没有具体缺失依据的结果不会被包装成“缺少 XXX”。

## 6. Phase B：修 3.1.1 的既有 formal_qc 路径

目标：不新建文书完整性引擎，先修 `_formal_qc_missing_items` 对 `3.1.1` 的 field/check_field 路径。

### 6.1 先回答 Phase 0 的两个问题

对 `3.1.1` 必须先确认：

1. 它在当前 package 中是否真正进入 explicit formal_qc 路径。
   - `_explicit_formal_qc_engine` 要求 `deterministic_formal_qc.enabled is True`。
   - 如果 package 里没有这个 key，就先修编译装配，而不是修运行时算法。
2. `_formal_qc_missing_items` 为什么返回空或不返回具体文书。
   - 是 `field_items` 没解析出来。
   - 是 `_formal_qc_item_is_present` 宽松子串匹配把所有项都判成 present。
   - 是 selected section / section_files 不完整。
   - 是 forced LLM 绕过了 formal_qc missing 路径。

### 6.2 扩展 field item 适用性

如果确认问题在 field/check_field 文书列表：

1. 增加 `_formal_qc_field_item_triggered(item, context_text, present_labels)`。
2. 复用 `_formal_qc_clause_triggered` 的上下文判断思想，不复用 `_condition_obligation_*`。
3. 对逐文书做适用性裁剪：
   - 手术记录、手术同意书、术前讨论、术后病程、手术安全核查、手术清点：仅手术/操作证据触发。
   - 麻醉记录、麻醉同意书、麻醉术前/术后访视：仅麻醉证据触发；全麻专属项按麻醉方式触发。
   - 输血治疗知情同意书：仅输血证据触发。
   - 病危/病重通知书：仅病危/病重证据触发。
   - 出院记录：死亡病例需单独判断适用性，不机械报缺。
   - 病案首页、入院记录、病程记录、医嘱单、体温单：基础住院文书，默认触发；若 OCR/section cache 不完整则 gap。
4. 被判不适用的文书不进入 `missing_required_inputs`。
5. 无法判断适用性的文书进入 `uncertain:` 或 `extraction_gap:`，不进入普通 missing label。

验收：

- `3.1.1` 能输出具体缺失文书。
- 非适用文书不报缺失。
- 每个缺失文书能说明适用性触发原因。

## 7. Phase C：签字/授权/知情同意类路由修复

目标：先解决“签字类被强制 LLM 后空结果落 fallback”的问题。

### 7.1 对账 65b48163

先查明每个签字类 checkpoint 为什么被 `_FORMAL_QC_LLM_REQUIRED_PATTERNS` 覆盖：

- 是因为确实需要判断签名规范/身份/时间。
- 还是只是文书/字段存在性，本可走 formal_qc。

### 7.2 分流策略

1. 文书存在性：
   - 走 formal_qc / section inventory。
   - 能确认缺文书就输出普通 missing label。
2. 签名块 OCR 不可靠：
   - 输出 `uncertain:<checkpoint>:无法自动确认患方/医师签名`。
   - 不输出“缺少签字”。
3. 文书存在且签名块明确为空：
   - 才输出普通 missing label：`患方签字` / `医师签字`。
4. 授权委托书：
   - 只有触发“非患者本人签署”或上下文明确家属/代理签署时，才检查授权委托书。
   - 触发条件无法确认时输出 `uncertain:`。

验收：

- 签字类不再落到最后 fallback。
- 无法 OCR 确认签名时展示“需复核”，不是“缺少签字”。

## 8. Phase D：仅对 top offender 做证据选择增量

目标：继续复用 `411335f1` 的 full relevant sections 和隔离分批，只修 Phase 0 证明的证据缺口。

候选：

- `2.2.3`：需要入院时间、首次病程记录、首次上级医师查房记录。
- `1.4.x` / `1.5.x`：需要操作/手术记录、医嘱、同意书、麻醉相关文书。
- `1.2.x`：死亡病例与普通出院场景分流。

验收：

- LLM 或 formal_qc 不再因为只看到少数 section 而输出空 issue。
- 证据仍不足时写 `extraction_gap:` 或 `uncertain:`。

## 9. Phase E：LLM 缺失项只做小范围校验

目标：不做全量“7 来源 + quote 命中”大系统，只给仍必须由 LLM 产缺失项的 top offender 加校验。

触发条件：

- Phase 0 证明该 checkpoint 必须留在 forced LLM semantic path。
- 且该 checkpoint 需要 LLM 输出具体 `missing_required_inputs`。

规则：

1. LLM 输出的普通 missing label 必须带证据。
2. 能在 selected section 原文中命中的 quote，才保留为 missing。
3. quote 不存在、只引用规则原文、或没有 evidence_section_id：
   - 降级 `uncertain:`。
4. LLM 只说“未找到支持通过依据”：
   - 丢弃，进入 fallback 守护。

验收：

- LLM 不会凭空制造“缺少 XXX”。
- 校验范围只覆盖 top offender，不铺成新平台。

## 10. Phase F：保留 65b48163 对账门

目标：避免盲目把语义检查从 LLM 抢回 Python 后重演旧误报。

每个要改变路由的 checkpoint 必须记录：

- 当前为什么走 LLM。
- 要改成 formal_qc / deterministic 的结构化输入是什么。
- 新路径比 LLM 更可靠的原因。
- 旧误报如何通过测试防住。

特别关注：

- `签字`
- `签名`
- `一致`
- `相似度`
- `复制粘贴`
- 时限类

验收：

- 路由变更都有说明和测试。
- 不因为“想说人话”而扩大确定性误报。

## 11. 测试计划

### 11.1 单元测试

- result_policy：
  - `extraction_gap:` 展示为抽取缺口。
  - 普通 label 展示为缺失内容。
  - `uncertain:` 展示为需复核。
  - 空结构化项不再输出禁用句式。
- `3.1.1` formal_qc：
  - 非手术病例不报手术/麻醉文书缺失。
  - 手术病例缺对应同意书时才报缺。
  - 死亡病例不机械报普通出院记录缺失。
  - present label 宽松匹配不会把 unrelated 文书误判为已存在。
- 签字类：
  - forced LLM 空 issue 不落 fallback。
  - 签名块无法确认时输出 `uncertain:`。
  - 明确空签名块才输出 missing label。
- LLM 小范围校验：
  - quote 不存在降级 `uncertain:`。

### 11.2 集成测试

使用真实病例复跑，导出 top offender 对照：

- before public wording
- after public wording
- `missing_required_inputs`
- result_policy 层级：gap / missing / uncertain / fallback
- selected sections
- execution path

### 11.3 禁用句式回归

所有 0519 public detail / external result 不得包含：

- `未找到可支持`
- `通过的依据`
- 完整规则原文作为缺失项

## 12. 推荐执行顺序

1. 从 `origin/main@411335f1` 或更新提交新建实现分支。
2. 做 Phase 0 路径诊断包。
3. 先改 result_policy fallback + `uncertain:` 层。
4. 按诊断结果修 `3.1.1` 的 existing formal_qc 路径。
5. 对签字类做 `_FORMAL_QC_LLM_REQUIRED_PATTERNS` 路由对账和分流。
6. 只对 top offender 修证据选择。
7. 只对仍必须 LLM 产缺失项的 top offender 加 quote 校验。
8. 真实病例复跑，确认禁用句式消失且没有新假缺失。

## 13. 本轮完成标准

1. 不再出现“未找到可支持……通过的依据”。
2. 仍复用 `missing_required_inputs` / `extraction_gap:` 主通路。
3. 新增 `uncertain:` 需复核层，不把无法确认写成缺失。
4. `3.1.1` 通过 existing formal_qc 路径输出适用文书的具体缺失，不报非适用文书。
5. 签字类无法确认时输出需复核，不输出假签字缺失。
6. 所有路由变更完成 `65b48163` 对账。
7. 没有为本轮目标新建一套平行四态契约。

