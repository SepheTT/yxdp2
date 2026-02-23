# Finding 结构化改造 Implementation Plan（打补丁版）

> 对齐《FindingSpec_RuleNormalization_通用方案.md》；在不改 DB 列的前提下，先用结构化 `trigger_conditions_json` 完成：**稳定字段补齐、写库前拦截、渲染层聚合**。  
> 本版本已合入补丁点：**facts_id、target_medications 不走纯文本解析、evidence_spans 两级策略、high-risk 无证据直接降级、med_group 兜底、aggregator_version**。

---

## finding_type 映射

当前 LLM 输出 → 方案目标：

| LLM 输出 / 现在 DB 值 | FindingSpec 目标 | 含义 |
|---|---|---|
| `potentially_inappropriate` / `unreasonable` | **`issue`** | 不合理，需行动 |
| `compliant_incomplete` / `to_verify` | **`needs_plan`** | 需补全计划 |
| `compliant` / `reasonable` | **`ok`** | 合规 |
| `insufficient_info` | **`insufficient`** | 信息不足 |

> [!IMPORTANT]
> `normalize_finding_type` 的映射需同步更新。

---

## Proposed Changes

### Phase 1: Rule Normalization

#### [MODIFY] load_skill_version.py

在 rules 从 DB 读出后，调用 `normalize_rules(rules)`：
- 使用方案里的 `GROUP_DEFAULTS`（7 组关键词匹配）+ `RULE_OVERRIDES`
- 匹配逻辑：`strategy_group + " " + checkpoint` 拼接后做关键词搜索
- 注入 6 个新字段：`dedupe_scope`, `dedupe_template`, `requires_medication`, `required_facts`, `target_med_group`, `title_template`

**补丁：med_group 兜底**
- 对 `dedupe_scope=drug_group`，如果没匹配到 `target_med_group`，在 normalization 阶段填 `unknown_group` 并打日志（统计 unknown_group 占比）。

---

### Phase 2: 构造端结构化（run_skill_reasoning.py）

#### [MODIFY] run_skill_reasoning.py

LLM 返回 judgment 后，构造结构化 `trigger_conditions_json`（JSON string，不再拍扁为字符串数组）：

**必须包含（P0）**
- `facts_id` ← 从 pipeline state / extractor 结果传入（必须保留，用于审计回放）
- `rule_id`, `rule_type` ← rule config
- `title` ← `rule.title_template.format(...)`（代码生成）
- `dedupe_key` ← `rule.dedupe_template.format(...)`（代码生成；med_group 兜底为 `unknown_group`）
- `target_medications` ← **优先使用结构字段/代码绑定，不走纯文本解析**
- `target_medication_text` ← 用于展示（中文）
- `evidence_spans` ← **两级策略（machine 优先，LLM 兜底）**

#### 2.1 target_medications 绑定优先级（稳定性关键）
1) 若 judgment 已包含结构化 `target_medications`（canonical list）→ 直接用  
2) 否则按 rule 绑定（推荐）：
   - `dedupe_scope=drug_group`：从 `meds_timeline` 里提取属于 `target_med_group` 的药
   - `dedupe_scope=drug`：从 `meds_timeline` 命中该 rule 的目标药（如已在 rule 配置里声明）
3) 最后才 fallback：解析 `target_medication_text`（只做兜底，解析失败不生成 issue/needs_plan/ok）

> 注：`canonicalize_meds(text)` 可以保留，但应作为 fallback，而不是主路径。

#### 2.2 evidence_spans 两级策略（可审计）
- Level A（machine evidence，优先）：从 facts / 原文可定位内容生成（哪怕粗糙也行）
  - meds：从医嘱/用药表抽到含药名的原文行
  - 出血：从病程/检验抽到“咖啡渣样/潜血阳性/黑便/Hb下降”等原文片段
- Level B（LLM evidence，兜底）：仅当 Level A 找不到时，使用 `judgment.trigger_evidence`
  - `source` 标为 `"llm_claim"`，渲染时可提示“需复核”

推荐 evidence_span 结构：
- `{ "source": "note|order|lab|imaging|llm_claim", "quote": "...", "time": "...?" }`

---

### Phase 3: Validator（写库前拦截，finding_postprocess.py）

#### [MODIFY] finding_postprocess.py

在 `postprocess_findings` 末尾增加结构化校验（对齐 FindingSpec §6），并输出统计日志（pass/drop/degrade + top reasons）。

对每条 finding（finding_type ∈ {issue, needs_plan, ok}）：

**DROP 条件（硬拦截）**
- `rule.requires_medication == True` 且 `target_medications == []`
- `title` 为空 或 == `"该检查点"`
- `dedupe_key` 为空

**降级为 insufficient 条件（硬门槛）**
- `evidence_spans == []`  → **无条件降级 insufficient**（即使有 facts_id）
- `reasoning` 为模板句（复用现有 `_is_template_reasoning`）

**PASS**
- 其余正常入库（raw findings）

> 可选：每个 run 最多 1 次 batch 修复（仅补 evidence_spans；不修药名/结论）。默认先不做修复，直接降级/丢弃更稳。

---

### Phase 4: 渲染层 dedupe 聚合（review_service.py）

#### [MODIFY] review_service.py

在 `_build_doctor_report` 中，按 `dedupe_key` 聚合展示（对齐 FindingSpec §7）：
- 同 dedupe_key 只展示 1 条
- risk_level 取最高
- evidence_spans 合并去重（≤3 条）
- recommendation 合并为 ≤3 条 bullet
- 输出目标：8–12 条（医生可读）

**补丁：aggregator_version**
- 增加常量 `AGGREGATOR_VERSION = "v1"`（后续策略变更递增）
- 报告元信息写入 aggregator_version，保证历史回放可解释/可对比

**可选：summary 存储（性能/回放一致性）**
- DB 仍保存 raw findings 全量
- 可追加 `findings_summary`（或物化视图）：保存聚合结果 + aggregator_version（用于快速展示）

---

## 文件改动汇总

| 文件 | Phase | 改动 |
|---|---|---|
| load_skill_version.py | 1 | normalize_rules + GROUP_DEFAULTS + RULE_OVERRIDES + unknown_group 兜底 |
| run_skill_reasoning.py | 2 | 结构化 trigger JSON（含 facts_id）+ target_medications 稳定绑定 + evidence_spans 两级策略 |
| finding_postprocess.py | 3 | validator：drop/降级硬门槛（无 evidence 必降级）+ 统计日志 |
| review_service.py | 4 | dedupe_key 聚合渲染 + aggregator_version |

---

## Verification Plan（验收标准）

1) 语法检查所有改动文件  
2) 跑一次 review，从 PG 验证：
   - `trigger_conditions_json` 是结构化 JSON
   - 必含：`facts_id` / `rule_id` / `dedupe_key` / `title` / `target_medications` / `evidence_spans`
   - 无 `"该检查点"` 出现（如出现应被 drop）
   - validator 日志：`dropped=X, degraded=Y, passed=Z` + top reasons
3) 前端报告：聚合后 ≤ 15 条（目标 8–12 条），每条都有：
   - 明确点评对象（药/药组）
   - 至少 1 条 evidence_span（优先 machine evidence）
   - 结论类型与可执行建议

