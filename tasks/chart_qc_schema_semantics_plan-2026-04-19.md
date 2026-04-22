# Chart QC Schema 语义化 + 报告可用性修复 Plan

**日期**：2026-04-19
**依据**：PR #142 合并后对 run `e9e8db0f-fb03-44ff-9dfc-a540da8ed28f` 的 report 质量审查；Codex × 2 轮 + Claude × 2 轮迭代后对齐。
**目的**：把 chart_qc 报告从"能跑、不捏造、有契约"（工程正确）推到"质控员能直接用"（业务可用）。

---

## 1. 问题再陈述

本轮 PR #142 后，report 工程维度 A（契约 / 防线 / auto-assemble 全通），但生产报告暴露 4 个**业务可用性阻断**：

1. **instance_name 退化**:classifier 回退 regex 时标题变成 OCR 碎片，如 `### 提供住院费用清单的，住院病案首页中可不填写"住院费用"。姓名：性别：男年龄：7岁...`。医生看不懂这是哪份文书。
2. **evidence 是 checklist 字段名**：审核员无法回核具体证据位置。
3. **全局规则被 per-instance 重复计数**：PR-02 病程频次在 8 份查房里各算 1 fail，总数 inflate。
4. **非手术同意书被强判缺"术者签名"**:checklist 条件适用性未建模，IC-22/IC-23/IC-24 对非手术同意书应 NA 而非 fail。
5. **report 分组 bug**：10 份同名 section 被挤进同一 `###` heading（`document_report_service.py:945` 按 `item["_section"]` 字符串 group）。

## 2. 本轮做什么、不做什么

**本轮做**（同批 PR）：

| 模块 | 内容 |
|------|------|
| P2-c.1 | fallback 命名质量：同名合并时加 `#N` 序号、regex 切分锚点修正 |
| P2-d | evidence 真原文：excerpt / field_blank 两型 + validator 子串校验 |
| 报告分组修正 | 同 instance_name 合并时展示层加序号，不让 10 份堆到一个 heading |
| P2-e (收窄版) | checklist schema 新增 `scope` + `applicable_subtypes` 字段；section_schema 新增 `instance_subtype_vocabulary` 共同词汇表；classifier 输出 `instance_subtype` |

**本轮不做**：

- P2-c.2（recall 漏识 anchor 定向补洞）→ 下一小轮单做
- B'（窄写入工具）→ 再后
- `applicable_when` DSL（用枚举 `applicable_subtypes` 代替，避免 second system syndrome）

---

## 3. 四个 pre-commit 决策点（已拍板）

### 决策 1:共同词汇表首版枚举

**原则**:粒度能表达当前实际 checklist 条件就够，不为未来可能的新规则提前拆细。

**section_schema 的 `instance_subtype_vocabulary`**（只给 `知情同意书` section 配）:

```json
{
  "section_type": "知情同意书",
  "instance_subtype_vocabulary": [
    "surgery_consent",          // 手术同意书（含介入、内镜等侵入性操作）
    "anesthesia_consent",       // 麻醉知情同意书
    "medication_consent",       // 药物类（超说明书、长期激素、生物制剂等）
    "examination_consent",      // 特殊检查（肾穿刺活检、CT 增强等）
    "transfusion_consent",      // 输血知情同意书
    "financial_consent",        // 医保外付费/自费项目
    "general_consent"           // 兜底：普通告知/授权委托/陪护告知
  ]
}
```

**其他 section 不需要 subtype**——病案首页、入院记录、出院记录等都是单实例或同质多实例，item scope 用 `scope` 字段区分即可。

### 决策 2：classifier 如何输出 `instance_subtype`

**双轨**，匹配 classifier 的双轨现状：

- **LLM classifier 路径**（`document_section_llm_classifier.py`）：
  - `_SYSTEM_PROMPT` 里加 `instance_subtype` 字段定义，枚举值从 section_schema 的 `instance_subtype_vocabulary` 注入（prompt 里动态展示当前 section 的枚举）
  - `_reconcile_matches` 层做 soft guard：若 LLM 返回的 subtype 不在枚举内，落到 `general_consent`（不拒绝）
- **Regex fallback 路径**（`document_section_service.py`）：
  - 新增 `_infer_instance_subtype(title_text, section_schema_section)` helper
  - 小规则表按关键词 → subtype 映射（例：匹配 `手术|术前|术中|术后` → `surgery_consent`；匹配 `麻醉` → `anesthesia_consent`；匹配 `输血` → `transfusion_consent`；匹配 `自费|医保外` → `financial_consent`;其余 → `general_consent`）
  - 规则表与 LLM prompt 里的 subtype 语义保持一致

**输出字段**：batch_*.json 的 `sections[i]` 新增 `instance_subtype: "surgery_consent" | null`；其他 section 类型（非知情同意书）字段留 null。

### 决策 3：checklist preset JSON 升级策略

**schema 扩展**（checklist item 级）：

```json
{
  "id": "PR-02",
  "group": "...",
  "field": "病程记录频次",
  "check": "...",
  "rule_ref": "规则0035",
  "scope": "case",                    // 新字段：instance | batch | case
  "applicable_subtypes": null,        // 新字段：null=所有 subtype 适用
  // result/evidence/detail 保持不变
}

{
  "id": "IC-22",
  "field": "经治医师签名（手术同意书）",
  "scope": "instance",
  "applicable_subtypes": ["surgery_consent"]   // 只有手术同意书要判
}
```

**字段语义**：
- `scope` 默认 `"instance"`（兼容不声明的老 checklist：每份 instance 都要判一次）
- `applicable_subtypes` 默认 `null`（兼容不声明的老 checklist：所有 subtype 都适用）
- `scope="case"` → 整份病历判一次，validator 后处理去重（见决策 4）
- `scope="batch"` → 整份 batch（同 section_type）判一次，不重复
- validator 对 `applicable_subtypes` 不满足的 item，判定为 `na`（LLM 可以不填，validator 补；LLM 填 fail 则保留 fail 但加 warning）

**升级范围**:8 份 chart_qc checklist JSON 全部过一遍；人工决定每条 item 的 scope 和 applicable_subtypes。预估工作量：
- 知情同意书（22 items）:IC-22/23/24（手术/麻醉类）加 applicable_subtypes；其他 instance 级不动
- 日常病程 / 上级医师查房 / 首次病程：PR-02 频次、PR-03 拷贝、PR-06 出院前病程 这几个**最有可能是 case-scope** → 挨个按 rule 含义拍
- 其他 sections 初步全保持默认 `scope=instance, applicable_subtypes=null`，先让语义引入生效

**contract version bump**:`contract_id: chart_qc_inpatient_v1` → `chart_qc_inpatient_v2`。向后兼容靠 validator 默认值（schema 字段缺省就当 instance 级、通用适用），但**新 checklist 文件带 `_schema_version: 2` 显式标识**。

### 决策 4：commit 边界

**一个 PR，5 个 commit 按层走**（沿用今天 PR #142 的模式）：

| # | Commit 主题 | 改动文件 |
|---|------------|----------|
| 1 | `feat: add instance_subtype + scope schema fields` | contract / checklist preset schema 扩展；validator 对缺省字段填默认值（无行为变化） |
| 2 | `feat: infer instance_subtype in classifier (llm + regex)` | `document_section_llm_classifier.py` prompt + `_reconcile_matches`;`document_section_service.py` 加 `_infer_instance_subtype`;batch_*.json schema 加字段 |
| 3 | `feat: enforce scope + applicable_subtypes in contract validator` | `document_report_service.py` `_validate_single_result_against_expected`:case/batch scope 跨 section_result 去重；applicable_subtypes 不匹配时判定 na + warning |
| 4 | `feat: evidence excerpt / field_blank typing + substring validation` | checklist item 的 `fails[].evidence` 新增 `evidence_type` 字段（可省略，默认 excerpt）；validator 校验 excerpt 是 section text 子串、field_blank 匹配 `<label>[：:]` |
| 5 | `feat: deduplicate report headings for same-instance-name sections + migrate chart_qc checklist to v2` | `document_report_service.py:945` 分组逻辑改成 `_section + #N`;8 份 chart_qc checklist 升级到 v2（手填 scope/applicable_subtypes） |

每个 commit 独立可跑测试。PR 总体描述参考 PR #142 风格。

---

## 4. 改动锚点清单（文件 + 行）

### 新增 / 扩展
- `backend/app/chart_platform/presets/sections/inpatient_cn_base_v1.json` — 知情同意书 section 加 `instance_subtype_vocabulary`
- `backend/app/chart_platform/presets/facts_contracts/chart_qc_inpatient_v1/*.json`(8 份) — 每条 checklist item 加 `scope` / `applicable_subtypes`;升级到 `_schema_version: 2`

### 修改
- `backend/app/services/document_section_llm_classifier.py:100-143` — `_SYSTEM_PROMPT` 加 `instance_subtype` 字段定义和枚举展示规则
- `backend/app/services/document_section_llm_classifier.py:_reconcile_matches` — 输出注入 `instance_subtype`;非法值落 `general_consent`
- `backend/app/services/document_section_service.py` — 新 `_infer_instance_subtype(title, schema_section)` helper;`scan_all_section_titles` 和 `_reconcile_matches` 都注入 subtype
- `backend/app/services/document_runtime_service.py` — `build_document_scan_bundle` 产出的 `batch_files[i].sections[j]` 带上 `instance_subtype`
- `backend/app/services/document_report_service.py:358 附近` — `_validate_single_result_against_expected`:(a) 按 item.scope 处理 case/batch 跨 section 去重;(b) 按 item.applicable_subtypes 过滤;(c) evidence 类型校验
- `backend/app/services/document_report_service.py:945` — report 分组时同名加 `#N`;heading 渲染用 `instance_name #N (section_index=X)`
- `backend/app/services/document_report_service.py:889` — `fail_count`/`issue_total` 按去重后的 unique (id, scope) 算

### 测试
- `backend/tests/unit/test_document_report_service.py` 新增：
  - scope=case 的 item 跨 section_result 去重
  - applicable_subtypes 不匹配自动判 na
  - evidence excerpt 必须是 section text 子串
  - evidence field_blank 必须匹配 `<label>[：:]`
  - 报告分组同名加 `#N`
- `backend/tests/unit/test_document_section_llm_classifier.py` 新增：
  - LLM 输出 instance_subtype 被透传到 title dict
  - 非法 subtype 落 general_consent
- `backend/tests/unit/test_document_section_service.py` 新增：
  - regex `_infer_instance_subtype` 按关键词映射正确
  - section_schema 里没有 subtype_vocabulary 的 section subtype 留 null

---

## 5. 测试策略

- 全量 unit test 绿
- **实跑验证**：用 PR #142 那份 82 页济南儿童医院病历再跑一次病历质控new,对比：
  - 报告 heading 数量：原 40 → 应当增长（同名合并拆开后）
  - fail 总数：原 238 → 应当显著下降（case/batch scope 去重后，估计降到 120-150 区间）
  - NA 比例变化：原 52% → 应当上升（非手术同意书的手术签名项变 NA）
  - Evidence 字段抽样 10 条：应当都是原文子串或带冒号标签，不是光秃秃的字段名
  - 非手术知情同意书的 IC-22/23/24：应当 NA 而非 fail

---

## 6. Rollback

每个 commit 独立可回滚。最脆弱的是 commit 5（checklist JSON 升级 + 分组逻辑），如果实跑验证发现 case/batch scope 判定错了某一类 item,改 JSON 单条即可。**不涉及 DB schema / 数据迁移**,纯文件和代码层。

---

## 7. 留给下一轮的（本 plan 不做）

- **P2-c.2** recall 漏识 anchor 定向补洞（LLM classifier 结果有 anchor 但 regex 丢了 → 补入）— 单列小轮
- **B'** 窄写入工具（平台预建 result skeleton + `apply_result_file_updates` 窄 tool）— 吃完本轮 scope 语义后再设计 tool schema
- **对象存储 S3**（生产规模决策）
- **sha256 抽样对账**（corruption 检测）

---

## 8. 开场模板（下一轮 session 接手用）

```
读 tasks/chart_qc_schema_semantics_plan-2026-04-19.md。

我会按 commit 1-5 的顺序开工。第 3、4、5 条都依赖前两条（schema 字段 + classifier 输出）
先落地,所以顺序不能乱。

先 branch: git checkout -b feat/chart-qc-schema-semantics

不需要再 review plan,直接动手。完成后跑:
- backend/tests/unit/test_document_report_service.py
- backend/tests/unit/test_document_section_llm_classifier.py
- backend/tests/unit/test_document_section_service.py
- 实跑一次病历质控 new 看那 6 个指标变化
```
