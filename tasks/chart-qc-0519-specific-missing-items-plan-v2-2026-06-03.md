# 病历质控0519 具体缺失项与人话输出修复计划 v2

日期：2026-06-03
状态：Draft v2
范围：`chart_qc_0519` / `病历质控0519` 的具体缺失项判断、人话输出、抽取缺口分层
基线：以 `origin/main` 上已合入的 OCR 修复 commit `411335f1 fix: remediate chart qc 0519 document recognition [skip ci]` 或其后续提交为实现基线；不要在本地旧 `main@b2f423c7` 上重做 OCR 分支已经完成的内容。

## 0. 一句话结论

v1 的方向是对的，但要收窄并加两道正确性门：

1. **病例类型适用性门**：某文书只有在对应病例类型下才是必需文书。不能把非手术病例报成“缺少手术同意书/麻醉记录”。
2. **证据校验门**：LLM 说缺什么不算数，必须能被 section inventory、字段抽取结果、时间计算结果、相似度计算结果或真实 evidence quote 校验。校验不过只能进入 `uncertain_items` 或 `extraction_gaps`。

本轮目标不是把所有规则全量拆解，也不是把签字 OCR 一步做到完美；目标是先把当前真实运行里最伤人的坏输出改成可信的人话输出：

- 真缺失：说清楚缺什么。
- 真不符合：说清楚哪个条件不符合。
- 系统没看全：说清楚系统没抽到什么，不能说成病历缺失。
- 不能确认：明确列为需复核。

## 1. 与 OCR 修复分支的关系

### 1.1 已有基线

`411335f1` 已经实现或部分实现以下能力，本计划不重做：

| 能力 | `411335f1` 状态 | 本计划处理方式 |
| --- | --- | --- |
| 首页字段不 cross-fill 为 PASS | 已实现 | 复用，仅补人话展示和结构化契约 |
| `3.3.1` extraction gap | 已实现 | 复用，补公开输出语义 |
| 急会诊时限计算 | 已实现 | 复用，补结构化 `found_items` / evidence |
| 死亡病例讨论时限计算 | 已实现 | 复用，补结构化 `found_items` / evidence |
| `3.2.2` 病程相似度 | 已实现，模板归一化仍有 P2 风险 | 复用，必要时补模板页眉归一化 |
| 存在性类完整 section 证据 | 已实现 full relevant sections + 隔离分批 | 复用，不重建 selector 机制 |
| `extraction_gap` 公开转换 | 已实现 | 复用，补“不等于病历缺失”的展示 |

### 1.2 本计划净新增

真正新增范围只包括：

- 四态结构化输出契约：`found_items` / `missing_items` / `uncertain_items` / `extraction_gaps`。
- `3.1.1` 文书完整性确定性判断，但必须带病例类型适用性裁剪。
- LLM 结构化结果的证据校验门。
- 当前 top offender 的 requirement spec，不做全量规则拆解。
- 签字/知情同意类先结构化成“找到什么 / 不能确认什么”，不承诺本轮能可靠识别所有手写签名。
- 删除“未找到可支持规则原文通过的依据”式 fallback，但删除时序必须在结构化路径和守护逻辑就位之后。

## 2. 当前问题

### 2.1 文案问题

当前输出会出现：

```text
病历中未找到可支持“家属签字时有授权同意书和知情同意书，签署或填写规范”通过的依据
```

或者：

```text
病历中未找到可支持“诊疗记录完整：住院病案首页、入院记录、病程记录、出院记录、术前讨论记录、手术同意书、麻醉同意书、麻醉术前访视记录、手术安全核查记录、手术清点记录、麻醉记录、手术记录、麻醉术后访视记录、术后病程记录、输血治疗知情同意书、特殊检查（特殊治疗）同意书、病危（重）通知书、体温单、医嘱单等齐全”通过的依据
```

这不是质控语言。质控人员要知道的是：

- 缺少什么文书。
- 缺少什么签字。
- 哪个时间超过要求。
- 哪个字段系统没有抽到。
- 哪项需要人工复核。

### 2.2 判断链问题

更严重的是：当前并不是所有 checkpoint 都有能力支撑“缺少 XXX”。

如果系统没有真实检查“授权委托书是否存在”“患方签字是否存在”，就不能把“未证明通过”改成“缺少授权委托书”。这会把原来的废话变成更危险的假确定结论。

### 2.3 数量展示问题

当前大量 `insufficient` / `extraction_gap` 被放进问题明细后，会让用户觉得系统报了很多病历缺陷。后续必须分清：

- `issue`：病历真实缺陷或高度确定的不符合。
- `extraction_gap`：系统抽取、OCR、文书识别、证据选择缺口。
- `uncertain`：需人工复核。
- `pass`：符合。
- `na_as_pass` / `conditional_pass`：按 0519 既有条件策略默认通过。

## 3. 非目标

- 不在本计划里重做 `411335f1` 已经实现的 OCR/时限/相似度基础能力。
- 不把 0519 全部规则一次性拆成完整规则引擎。
- 不把所有 `insufficient` 粗暴改成 `issue`。
- 不把系统抽取缺口写成病历缺陷。
- 不用 `NAME` 做实际判断；执行依据仍是 `CODE + 检查规则/check_rule`。
- 不承诺本轮可靠识别扫描件中的全部手写签名。

## 4. P0 正确性门

### 4.1 病例类型适用性门

`3.1.1` 的检查规则列出多类文书：

- 病案首页
- 入院记录
- 病程记录
- 出院记录
- 术前讨论记录
- 手术同意书
- 麻醉同意书
- 麻醉术前访视记录
- 手术安全核查记录
- 手术清点记录
- 麻醉记录
- 手术记录
- 麻醉术后访视记录
- 术后病程记录
- 输血治疗知情同意书
- 特殊检查/特殊治疗同意书
- 病危/病重通知书
- 体温单
- 医嘱单

这些不是所有病例都无条件必需。适用性规则：

- 手术相关文书只对手术病例必需。
- 麻醉相关文书只对有对应麻醉的病例必需。
- 输血同意书只对输血病例必需。
- 病危/病重通知书只对病危/病重病例必需。
- 特殊检查/治疗同意书只对存在对应特殊检查/治疗的病例必需。
- 出院记录对死亡病例的适用性需单独处理，不能机械套普通出院场景。

实现要求：

- 复用已有 `_condition_obligation_*` / `na_as_pass` 条件义务逻辑。
- 先由病例事实判断 obligation 是否触发，再比对文书是否存在。
- 如果病例类型判断本身缺少结构化事实，输出 `uncertain_items` 或 `extraction_gaps`，不能直接报缺文书。
- 如果文书分类低置信或 OCR 页失败影响判断，输出 `extraction_gaps`，不能直接报 `missing_items`。

验收：

- 非手术病例不会被报“缺少手术同意书/麻醉记录”。
- 有手术记录但无对应同意书时，才允许报“缺少对应手术知情同意书”。
- 缺失项必须说明“为什么这个文书在本病例中是必需的”。

### 4.2 证据校验门

LLM 产出的 `missing_items` 不能直接对外展示，必须通过校验。

允许对外展示 `missing_item` 的来源：

- `document_presence`：section inventory 证明必需文书未出现，且适用性已触发。
- `field_presence`：字段抽取器确认文书存在但字段为空/缺失。
- `signature_presence`：签名块被识别，且对应签名位置为空或缺少目标角色签名。
- `time_limit`：时间抽取和计算器给出具体时间差。
- `sequence_order`：结构化时间顺序可计算。
- `similarity`：相似度计算器给出具体数值和超过阈值的记录对。
- `llm_structured_verified`：LLM 给出的 evidence_quote 能在对应 section 原文中命中，且结论不是从规则原文猜出来的。

校验失败处理：

- quote 不存在：降级 `uncertain_items`。
- evidence_section_id 不存在：降级 `extraction_gaps`。
- 只有规则原文、没有病历证据：降级 `uncertain_items`。
- LLM 只说“未找到支持通过依据”：丢弃该缺失项，进入禁用句式回归。

验收：

- 每个公开 `missing_item` 都能回指真实文书、字段、计算结果或 section inventory。
- 无来源的缺失项不得出现在报告中。

## 5. 输出契约

### 5.1 checkpoint outcome 新增字段

```json
{
  "found_items": [
    {
      "label": "病案首页",
      "item_type": "document_presence",
      "status": "found",
      "evidence_section_id": "病案首页#0",
      "evidence_quote": "病案首页",
      "reason": "section inventory 识别到病案首页"
    }
  ],
  "missing_items": [
    {
      "label": "体温单",
      "item_type": "document_presence",
      "status": "missing",
      "obligation_reason": "住院病例基础文书",
      "evidence_basis": "section_inventory_absence"
    }
  ],
  "uncertain_items": [
    {
      "label": "患方签字",
      "item_type": "signature_presence",
      "status": "uncertain",
      "reason": "OCR 文本未可靠识别签名块"
    }
  ],
  "extraction_gaps": [
    {
      "label": "病案首页入院时间",
      "item_type": "field_presence",
      "status": "extraction_gap",
      "reason": "首页 OCR 文本未抽到该字段"
    }
  ],
  "judgment_basis_type": "deterministic"
}
```

### 5.2 兼容策略

- 保留旧 `missing_required_inputs`。
- 新展示优先使用四态字段。
- 旧字段只作为技术诊断，不得直接拼成“缺少 XXX”。
- 对外 API 不删除旧字段。

## 6. 实施计划

### Phase 0：当前运行诊断包

目标：用真实运行确定本轮 scope，不做全量铺开。

任务：

1. 导出最新 0519 run 的非 pass checkpoint：
   - checkpoint id
   - status
   - source
   - confidence
   - selected section ids
   - raw rationale
   - public rationale
   - `missing_required_inputs`
   - 是否包含禁用句式
2. 分类每个非 pass 项：
   - `real_issue_candidate`
   - `applicability_gap`
   - `evidence_selector_gap`
   - `ocr_or_field_extraction_gap`
   - `llm_uncertain`
   - `public_wording_bug`
3. 生成 top offender 清单。

验收：

- 输出 `tasks/chart-qc-0519-specific-missing-items-audit-YYYY-MM-DD.{json,md}`。
- Phase B/C 只处理 top offender，不预先承诺全量 0519 规则拆解。

### Phase A：结构化契约与守护

目标：先建立四态结构与守护，不急着删除 fallback。

任务：

1. 增加四态字段契约。
2. 给 result policy 加守护：
   - 有 `missing_items`：展示“缺少/不符合 XXX”。
   - 有 `extraction_gaps`：展示“系统未能自动确认 XXX”，不展示为病历缺陷。
   - 有 `uncertain_items`：展示“需人工复核 XXX”。
   - 无结构化项但 status 是 issue：暂时展示“需复核：该质控项缺少结构化缺失依据”，并记录 telemetry。
3. 暂不硬删 fallback；先让 fallback 不再生成假具体缺失。

验收：

- 不会因为结构化项尚未覆盖而大面积生成假缺失。
- 无结构化来源的 issue 不会被包装成明确缺失。

### Phase B：top offender requirement spec

目标：只拆当前坏输出最多、伤害最大的 checkpoint。

首批范围由 Phase 0 诊断包确认，预期包括：

- `3.1.1`：文书完整性。
- `3.3.1`：首页字段完整性展示修正，复用 `411335f1` extraction gap。
- 签字/知情同意相关 top offenders。
- `2.2.3`、`1.4.x`、`1.5.x` 中证据选择导致的典型坏输出。

任务：

1. 对首批 checkpoint 建立 requirement spec。
2. 每条 requirement 标注：
   - requirement id
   - item type
   - required item label
   - applicability condition
   - evidence source
   - missing 判定条件
   - uncertain 判定条件
3. `NAME` 仅作展示。
4. `检查规则/check_rule` 为空继续默认 PASS。

验收：

- 不再把整条检查规则原文当成 `missing_item`。
- 每个首批 checkpoint 都有明确“能判什么、不能判什么”。

### Phase C：确定性缺失项增量

#### C1：`3.1.1` 文书完整性

输入：

- section inventory
- requirement spec
- 病例类型/适用性事实
- 文书分类置信或 OCR 失败 trace

输出：

- `found_items`
- `missing_items`
- `uncertain_items`
- `extraction_gaps`

关键约束：

- 先判断 obligation，再判断缺失。
- 手术/麻醉/输血/病危/特殊检查类文书不能无条件必需。
- 文书分类低置信或 OCR 页失败时，优先进入 `extraction_gaps`。

验收：

- `3.1.1` 输出具体缺失文书清单。
- 每个缺失文书都有适用性理由。
- 非适用文书不出现在缺失列表。

#### C2：首页字段

复用 `411335f1`：

- 不从其他文书 cross-fill 成首页 PASS。
- OCR/字段没抽到时输出 `extraction_gap`。

本计划增量：

- 把 `3.3.1` 对外文案改成“系统未能从首页 OCR 文本抽到 XXX”，而不是“首页缺少 XXX”。
- 将已抽到字段填入 `found_items`。

#### C3：签字/知情同意

本轮定位：

- P1 不承诺可靠识别所有手写签名。
- P1 先把坏输出改成结构化 `found_items` / `uncertain_items` / `extraction_gaps`。
- 只有在文书存在且签名块可校验为空时，才输出 `missing_items`。

验收：

- 不再说“未找到可支持家属签字规范通过的依据”。
- 多数签字项如果 OCR 无法确认，应输出“需复核签字/授权委托书”，而不是假装明确缺失。

#### C4：时限与顺序

复用 `411335f1`：

- 急会诊时限计算。
- 死亡病例讨论时限计算。

本计划增量：

- 输出 `found_items`：具体时间点和差值。
- 字段缺失时输出 `extraction_gaps`。
- 对仍由 LLM 判断的顺序类项目，走证据校验门。

#### C5：相似度与病程间隔

复用 `411335f1`：

- `3.2.2` 相似度计算。

增量：

- 如 Phase 0 发现 `3.2.1` 仍是 top offender，再补病程间隔确定性计算。
- `3.2.2` 补模板页眉归一化反例测试，避免模板雷同假阳性。

### Phase D：证据选择增量

复用 `411335f1` 的 full relevant sections 和隔离分批。

仅针对 Phase 0 top offenders 做增量：

- `3.1.1`：用 section inventory，不让 LLM 从少数 section 猜全病历。
- `2.2.3`：同时提供入院时间、首次病程记录、首次上级医师查房记录。
- `1.4.x` / `1.5.x`：同时提供操作/手术记录、医嘱、知情同意书、麻醉相关文书。
- `1.2.x`：区分普通出院和死亡病例。

验收：

- 每个仍需 LLM 的 checkpoint 都能看到该看的文书。
- 证据不足时说明是 selector/抽取缺口，而不是直接病历缺陷。

### Phase E：LLM 结构化输出与校验

任务：

1. 修改 0519 LLM prompt：
   - 禁止使用“未找到可支持规则原文通过的依据”。
   - 必须按 requirement spec 输出四态项。
   - 每个 `missing_item` 必须附 evidence source。
2. 解析器接入证据校验门：
   - quote 能命中文书原文才保留。
   - quote 不存在或仅引用规则原文，降级 `uncertain_items`。
   - 没有具体项的 LLM issue 不对外展示为明确缺失。
3. 保留原始 LLM rationale 供调试，不直接作为用户结论。

验收：

- LLM 不再凭空生成缺失项。
- LLM 结果无可验证证据时，最多进入“需复核”。

### Phase F：公开输出与禁用句式

时序：

1. 先加守护和四态展示。
2. 首批 top offender 结构化路径跑通。
3. 再删除或彻底隔离旧 fallback。

展示规则：

- `missing_items` 非空：
  - `不符合：缺少 XXX / 不符合 XXX`
- `extraction_gaps` 非空：
  - `需复核：系统未能自动确认 XXX`
  - 明确写“不等于病历原文一定缺失”
- `uncertain_items` 非空：
  - `需复核：无法自动确认 XXX`
- 无结构化项：
  - `需复核：该质控项缺少结构化判断依据`

禁用句式：

- `未找到可支持`
- `通过的依据`
- 把完整检查规则长句作为缺失项

验收：

- 用户看不到禁用句式。
- 汇总数字不再把系统缺口伪装成病历缺陷。

## 7. 测试计划

### 7.1 单元测试

- `3.1.1` 非手术病例不报手术/麻醉文书缺失。
- `3.1.1` 手术病例有手术记录但无同意书时，报对应同意书缺失。
- OCR 失败或低置信文书分类时进入 `extraction_gaps`。
- LLM quote 不存在时降级 `uncertain_items`。
- 禁用句式不会出现在 public detail / external result。
- `3.3.1` extraction gap 不被展示为首页缺字段。
- `3.2.2` 模板页眉归一化反例。

### 7.2 集成测试

- 使用真实病例复跑。
- 导出所有非 pass checkpoint 的：
  - source
  - status
  - found_items
  - missing_items
  - uncertain_items
  - extraction_gaps
  - public wording
- 对 top offenders 做人工验收。

### 7.3 回归断言

- 检查规则为空默认 PASS 保持。
- `NAME` 不参与执行判断。
- `1.10.2`、`2.6.1` 时限计算结果仍正确。
- `3.2.2` 未达到 95% 不报复制粘贴。
- `3.1.1` 能列具体缺失文书，但只列适用文书。
- 签字/同意类无法确认时输出“需复核”，不输出假缺失。

## 8. 推荐执行顺序

1. 确认实现分支从 `origin/main@411335f1` 或更新版本拉出。
2. 生成最新真实运行诊断包。
3. 加四态契约和 result policy 守护。
4. 做 P0 两道门：病例类型适用性、LLM 证据校验。
5. 做 `3.1.1` 文书完整性确定性判断。
6. 补 `3.3.1` extraction gap 人话展示。
7. 处理签字/同意类 top offenders，先落 `uncertain`，不假装识别签名。
8. 处理 `2.2.3`、`1.4.x`、`1.5.x` 的证据选择增量。
9. 删除或隔离旧 fallback，补禁用句式测试。
10. 真实病例复跑，导出四态结构和 public wording 对照。

## 9. 本轮完成标准

本轮不要求所有 0519 规则都有完美结构化判断，但要求：

1. 当前真实运行里的禁用句式全部消失。
2. 每个公开 `缺少 XXX` 都有可验证来源。
3. `3.1.1` 不再用规则原文造结论，而是列适用文书的具体缺失。
4. 非适用文书不会被报缺失。
5. OCR/抽取/证据选择问题被展示成系统缺口或需复核。
6. 签字/知情同意类没有把无法 OCR 确认的签名伪装成明确缺失。
7. 复用 `411335f1` 已有能力，不在旧 main 上重复实现。

