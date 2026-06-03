# 病历质控0519 具体缺失项与人话输出修复计划

日期：2026-06-03
状态：Draft v1
范围：`chart_qc_0519` / `病历质控0519` 的质控判断链、缺失项结构化输出、前端/API 展示文案

## 0. 一句话结论

不能只把“病历中未找到可支持某规则通过的依据”改写成人话。

正确路径是：每个不符合或需复核的质控项必须先产出可追溯的结构化判断结果：

- `found_items`：系统实际找到了什么。
- `missing_items`：系统有足够证据确认缺少什么。
- `uncertain_items`：系统没有足够证据判断什么。
- `extraction_gaps`：OCR、文书切分、字段抽取或证据选择导致系统没看全什么。

只有 `missing_items` 里有具体项目时，才允许对外说“缺少 XXX”。如果只是系统没抽到、没选到、没看全，就必须说“系统未能自动抽取/确认 XXX”，不能伪装成“病历缺少 XXX”。

## 1. 当前问题

### 1.1 输出文案不是人话

当前 0519 公开结果会出现类似：

> 不符合：病历中未找到可支持“家属签字时有授权同意书和知情同意书，签署或填写规范”通过的依据

或者：

> 不符合：病历中未找到可支持“诊疗记录完整：住院病案首页、入院记录、病程记录、出院记录、术前讨论记录、手术同意书、麻醉同意书、麻醉术前访视记录、手术安全核查记录、手术清点记录、麻醉记录、手术记录、麻醉术后访视记录、术后病程记录、输血治疗知情同意书、特殊检查（特殊治疗）同意书、病危（重）通知书、体温单、医嘱单等齐全”通过的依据

这类输出对质控人员没有直接价值。它只是把规则原文搬出来，并没有回答“到底缺什么”。

### 1.2 更严重的问题：判断链未必支撑具体缺失结论

如果系统没有真实检查“授权委托书是否存在”“知情同意书是否存在”“患方签字是否存在”，就不能把泛泛的“未证明通过”改写成“缺少授权委托书”。

否则只是把原来的废话换成更像真的假结论，风险更高。

### 1.3 结果数量也会误导用户

当前运行里大量 `insufficient` / `extraction_gap` 被放进问题明细后，用户会感觉“报了一堆 issue”。但其中很多不是病历真实缺陷，而是系统没有抽到、没看全或证据选择不正确。

后续必须在内部和展示层分清：

- 真实病历缺陷：`issue`
- 系统抽取/识别/证据覆盖缺口：`extraction_gap`
- LLM 或规则无法确认：`uncertain`
- 规则符合：`pass`
- 不适用或条件默认符合：`pass` 或 `na_as_pass`，按既有 0519 策略处理

## 2. 代码落点

当前已确认的主要落点：

- `backend/app/services/chart_qc_0519_result_policy.py`
  - 公开结果归一化与 fallback 文案。
  - 当前存在“未找到可支持规则原文通过的依据”式 fallback。
- `backend/app/graph/nodes/run_reasoning_units.py`
  - checkpoint outcome 生成。
  - `missing_required_inputs`、形式质控缺失项、LLM 结果解析与确定性结果接入。
- `backend/app/graph/nodes/checkpoint_evidence_selector.py`
  - 每个 checkpoint 实际喂给 LLM 的文书片段。
  - 很多“无法判断”来自证据没选对或窗口太窄。
- `scripts/build_chart_qc_0519_package.py`
  - 0519 规则编译、section role 映射、默认 PASS、selector 生成。
  - 规则应以 `检查规则` / `check_rule` 为执行依据，`NAME` 仅用于展示。
- `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/output_contract.json`
  - 0519 输出契约需要补充结构化缺失项。
- `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/reasoning_schema.json`
  - checkpoint 的 evidence selectors、section roles、LLM/确定性执行策略。

## 3. 非目标

- 不只是替换文案。
- 不把所有 `insufficient` 粗暴改成 `issue`。
- 不把系统抽取缺口写成病历缺陷。
- 不用 `NAME` 字段做实际质控判断。
- 不要求本轮一次性把所有签名、时间、表格字段 OCR 都做到完美。
- 不重写整个规则编译器。

## 4. 目标输出形态

### 4.1 缺文书类

目标：

```text
不符合：缺少必需文书。
缺少：
- 体温单
- 出院记录
- 麻醉记录

已找到：
- 病案首页
- 入院记录
- 首次病程记录
- 医嘱单

依据：系统识别到的病历文书清单。
```

不允许：

```text
病历中未找到可支持“诊疗记录完整：住院病案首页、入院记录……”通过的依据
```

### 4.2 签字/知情同意类

目标：

```text
不符合：缺少患方签字。
已找到：深静脉置管知情同意书。
缺少：患方签字。
无法确认：是否有授权委托书，因为系统未识别到授权委托书文书或签名块。
```

只有真的检测到同意书存在但签名块为空，才能说“缺少签字”。如果压根没抽到签名块，就应进入 `uncertain_items` 或 `extraction_gaps`。

### 4.3 时间限制类

目标：

```text
符合：急会诊到达时间符合要求。
- 2024-09-10 16:56 申请，2024-09-10 17:00 到达，用时 4 分钟。
- 2024-09-17 14:47 申请，2024-09-17 14:50 到达，用时 3 分钟。
```

字段缺失时：

```text
需复核：系统未能同时抽到会诊申请时间和到达时间。
缺口：第 2 次急会诊缺少到达时间字段。
```

不允许：

```text
无法证明会诊时限符合要求，因此不符合。
```

### 4.4 OCR / 抽取缺口类

目标：

```text
需复核：系统未能从病案首页 OCR 文本中抽到入院时间、出院时间、实际住院天数。
这表示自动抽取失败，不等于病案首页一定缺少这些字段。
```

不允许：

```text
不符合：病案首页缺少入院时间、出院时间、实际住院天数。
```

除非系统已经确认首页原文/图片中对应字段确实为空。

## 5. 实施计划

### Phase 0：当前结果诊断包

目标：先把“哪些是真 issue，哪些是系统缺口，哪些是文案问题”固定下来。

任务：

1. 基于最新本地 UI 运行导出：
   - checkpoint id
   - status
   - source
   - confidence
   - selected section ids
   - raw rationale
   - public rationale
   - `missing_required_inputs`
2. 对所有非 pass 项做人工分类：
   - `real_issue_candidate`
   - `evidence_selector_gap`
   - `ocr_or_field_extraction_gap`
   - `llm_uncertain`
   - `public_wording_bug`
3. 列出 top offenders：
   - 出现“未找到可支持规则原文通过的依据”的 checkpoint。
   - `missing_required_inputs` 为空但被公开成 issue 的 checkpoint。
   - 有 section inventory 能判断却仍交给 LLM 猜的 checkpoint。

验收：

- 生成 `tasks/chart-qc-0519-specific-missing-items-audit-YYYY-MM-DD.{json,md}`。
- 每个当前 issue/insufficient 都能说明原因类别。

### Phase A：输出契约升级

目标：先定义可靠结构，不直接改展示词。

任务：

1. 为 0519 checkpoint outcome 增加结构化字段：
   - `found_items: list`
   - `missing_items: list`
   - `uncertain_items: list`
   - `extraction_gaps: list`
   - `evidence_basis: list`
   - `judgment_basis_type: deterministic|llm_structured|fallback`
2. 定义每个 item 的最小字段：
   - `label`
   - `item_type`
   - `status`
   - `evidence_section_id`
   - `evidence_quote`
   - `reason`
3. 兼容旧字段：
   - 旧的 `missing_required_inputs` 保留，但只作为技术诊断或 backward compatibility。
   - 新展示优先读 `missing_items` / `uncertain_items` / `extraction_gaps`。
4. 约束：
   - `missing_items` 只能来自确定性检查或 LLM 结构化输出的明确缺失结论。
   - fallback 不得凭规则原文生成 `missing_items`。

验收：

- 公开结果不再依赖纯文本 rationale 猜缺失项。
- 无结构化缺失项时，不允许输出“缺少 XXX”。

### Phase B：规则要求拆解

目标：把 `检查规则` 拆成可检查的具体要求，而不是拿整句规则当判断对象。

任务：

1. 在编译阶段按 `CODE` 和 `检查规则` 建立 requirement spec。
2. `检查规则` 为空的 checkpoint 继续默认 PASS。
3. `NAME` 仅用于标题和展示，不进入执行规则。
4. 对 requirement 做分型：
   - `document_presence`：文书是否存在。
   - `field_presence`：字段是否存在。
   - `signature_presence`：签名是否存在。
   - `consent_presence`：知情同意书是否存在。
   - `time_limit`：时限是否满足。
   - `sequence_order`：顺序是否满足。
   - `content_presence`：记录内容是否包含必要段落。
   - `similarity`：相似度/复制粘贴。
   - `semantic_consistency`：前后一致性等需语义判断项。
5. 对无法稳定自动拆解的规则，先建立人工小表或 checkpoint-specific spec，不让机械分词生成假缺失项。

验收：

- `3.1.1` 这类规则能拆成“必需文书清单”。
- 家属签字/知情同意类规则能拆成“授权委托书、知情同意书、患方签字、医师签字、签署时间”等子项。
- 不再把整条规则原文当成一个 `missing_item`。

### Phase C：确定性缺失项引擎

目标：能确定的先用代码算，不能确定的不要装确定。

#### C1：文书完整性引擎

适用：

- `3.1.1`
- 其他“文书齐全/资料完整”类 checkpoint。

输入：

- `case_document_sections`
- section role / display name
- requirement spec 的必需文书清单

输出：

- `found_items`: 已识别文书
- `missing_items`: 明确未识别到的必需文书
- `extraction_gaps`: OCR 页失败、section cache 不完整等系统缺口

验收：

- `3.1.1` 不再让 LLM 从两段文本猜整份病历是否完整。
- 输出直接列出缺少的文书名称。

#### C2：首页字段引擎

适用：

- `3.3.1`
- 其他病案首页字段完整性。

输入：

- 病案首页 section text
- `parsed_pages[0]`
- 可选 OCR trace

输出：

- 找到字段：入院时间、出院时间、住院天数等。
- 未找到但 OCR 覆盖完整：可作为 `missing_items`。
- OCR 或页面文本不完整：作为 `extraction_gaps`。

验收：

- OCR 没抽到时输出“系统未抽到”，不说“病案首页缺少”。
- 不从入院记录、死亡记录等其他文书 cross-fill 成首页 PASS。

#### C3：签字和知情同意引擎

适用：

- 家属签字、授权委托、知情同意书、手术/操作同意书、输血同意书等。

输入：

- consent_form / surgery_consent / procedure_consent sections
- 签名块模式
- 日期/时间模式
- 手术/操作名称匹配

输出：

- `found_items`: 找到的同意书、签名、日期。
- `missing_items`: 文书存在但明确没有签名/日期/授权书。
- `uncertain_items`: 签名块 OCR 不清、无法区分签名人身份。
- `extraction_gaps`: 没有选到相关同意书或 OCR 失败。

验收：

- 不能再出现“未找到可支持家属签字规范通过的依据”。
- 要么明确说“缺少患方签字/医师签字/授权委托书”，要么说“系统未能确认签字块”。

#### C4：时限与顺序引擎

适用：

- 急会诊时限
- 死亡病例讨论时限
- 入院后 24/48 小时完成记录
- 术前/术后签署顺序

输入：

- 结构化时间抽取结果
- 成对文书/事件配对

输出：

- 具体时间差。
- 通过/不通过原因。
- 字段缺失时的 `extraction_gaps`。

验收：

- 不再用“未证明时限符合”直接判问题。
- 每个时限 issue 都有具体时间点和差值。

#### C5：相似度与病程频率引擎

适用：

- `3.2.1` 病程记录间隔。
- `3.2.2` 复制粘贴/相似度。

输入：

- 病程记录日期时间
- 病程记录正文
- 病危/病重状态时间段

输出：

- 最大间隔天数。
- 最大相似度及对应两条病程。
- 模板/页眉归一化后的相似度。

验收：

- 不再把“没有证明通过”当成“病程记录间隔超过 3 天”或“存在复制粘贴”。
- 相似度 issue 必须带两条记录、相似度数值、阈值。

### Phase D：证据选择修复

目标：让 LLM 和确定性引擎都能看到该看的材料。

任务：

1. `3.1.1`：
   - 使用整份 section inventory。
   - 不只选首页和入院记录。
2. `2.2.3`：
   - 同时提供入院时间、首次病程记录、首次上级医师查房记录。
3. `1.4.x` / `1.5.x`：
   - 同时提供操作/手术记录、医嘱、知情同意书、麻醉相关文书。
4. `1.2.x`：
   - 区分普通出院病例和死亡病例。
   - 死亡病例不应机械套普通出院记录要求。
5. 对存在性/段落类 checkpoint：
   - 不使用泛关键词短窗口判断完整性。
   - 优先取完整相关 section 或 section inventory。

验收：

- 每个 `insufficient` 都能说明是规则本身不可判，还是证据没覆盖。
- 对已确认文书存在的病例，不再因为 selector 太窄报“无法判断”。

### Phase E：LLM 结构化判断

目标：剩余必须由 LLM 做语义判断的项目，也要输出结构化结果。

任务：

1. 修改 0519 LLM prompt：
   - 禁止使用“未找到可支持规则原文通过的依据”。
   - 要求按子项输出 `found_items`、`missing_items`、`uncertain_items`。
   - 每个 `missing_item` 必须说明依据类型：明确未见、文书存在但字段空、签名块为空、时间顺序不符等。
2. 修改解析器：
   - 如果 LLM 只给泛泛结论，不给具体缺失项，则降级为 `uncertain` 或 `extraction_gap`，不生成 issue。
3. 给 LLM 提供 requirement spec：
   - 不让 LLM 自己从长句规则里猜检查点。

验收：

- LLM 结果中没有具体缺失项时，不会被公开包装成“缺少某某”。
- LLM issue 至少包含一个 `missing_item` 或一个明确 `violated_condition`。

### Phase F：公开展示与 API 输出

目标：用户看到的是可执行的质控语言。

任务：

1. 修改 `chart_qc_0519_result_policy.py`：
   - 删除或隔离“未找到可支持规则原文通过的依据”fallback。
   - 优先展示 `missing_items`。
   - 其次展示 `uncertain_items` / `extraction_gaps`。
2. 区分标题与结论：
   - 标题可以用 `NAME`。
   - 结论必须来自 `检查规则` 拆解后的具体项。
3. API 保持兼容：
   - 旧字段保留。
   - 新增结构化字段。
   - 不破坏外部调用方。
4. 前端展示：
   - `issue`：显示“缺少/不符合什么”。
   - `extraction_gap`：显示“系统未能自动确认什么”。
   - `uncertain`：显示“需人工复核什么”。

验收：

- 用户不再看到“未找到可支持规则原文通过的依据”。
- 报告里真实 issue、抽取缺口、人工复核项分组展示。
- 汇总数字不再把 22 个 `insufficient` 伪装成 22 个病历缺陷。

### Phase G：测试与回归

目标：证明不是只改文案。

测试清单：

1. 单元测试：
   - requirement spec 拆解。
   - 文书完整性缺失项比对。
   - 首页字段 extraction gap。
   - 签字/知情同意结构化缺失项。
   - 时限/顺序计算。
   - 相似度/病程间隔。
   - result policy 不再输出禁用句式。
2. 集成测试：
   - 运行真实病例。
   - 导出每个非 pass checkpoint 的 `found_items/missing_items/uncertain_items/extraction_gaps/source`。
3. 回归断言：
   - `1.1.1` / `1.1.2` 不因入院记录续页漏看报缺。
   - `1.3.3` 能看到鉴别诊断。
   - `1.10.2` 有具体分钟差。
   - `2.6.1` 有具体死亡讨论时间差。
   - `3.1.1` 输出具体缺失文书清单。
   - `3.3.1` OCR 未抽到时输出 extraction gap，不输出首页缺字段。
   - `3.2.2` 只有相似度 >=95% 才 issue。
4. 文案禁用测试：
   - 任意 0519 公开结果不得包含：
     - `未找到可支持`
     - `通过的依据`
     - 规则原文长句作为缺失项

## 6. 优先级

### P0：必须先做

1. 禁止 fallback 生成假具体缺失。
2. 增加结构化字段契约。
3. `3.1.1` 文书完整性改为 section inventory 确定性判断。
4. `3.3.1` extraction gap 展示修正。
5. 当前运行非 pass 项诊断包。

### P1：合并前应做

1. 签字/知情同意类 requirement spec。
2. `2.2.3`、`1.4.x`、`1.5.x` 证据选择修复。
3. LLM 结构化输出与解析器。
4. 禁用句式测试。

### P2：后续增强

1. 更强的签名块 OCR/版面识别。
2. 手术/操作名称和同意书自动配对。
3. 前后不一致类规则的结构化事实图谱。
4. OCR 失败页的局部 VLM 兜底。

## 7. 验收标准

本计划完成后，0519 的非 pass 输出必须满足：

1. 真实 issue 必须回答“缺什么/哪里不符合”。
2. 抽取缺口必须回答“系统没抽到什么”，且不得说成病历缺失。
3. 每个缺失项必须有来源：
   - section inventory
   - 字段抽取器
   - 时间计算器
   - 相似度计算器
   - LLM 结构化判断
4. 没有来源的缺失项不得对外展示。
5. `NAME` 不能作为执行规则，只能展示；执行规则来自 `检查规则`。
6. 检查规则为空的 checkpoint 默认 PASS 逻辑保持不变。

## 8. 先做顺序建议

建议实际实现顺序：

1. 生成当前运行诊断包。
2. 加结构化输出契约和 result policy 守护。
3. 先修 `3.1.1`，因为它最典型：应该明确列缺文书，而不是 LLM 猜。
4. 修 `3.3.1` extraction gap 展示，避免把 OCR 失败说成首页缺字段。
5. 修签字/知情同意类 requirement spec 和输出。
6. 修证据选择。
7. 再处理 LLM 结构化输出。
8. 跑真实病例和禁用句式回归。

