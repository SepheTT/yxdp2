# Finding Spec（通用）+ Rule Normalization 方案（可扩展到任意病种）
> 目标：用**稳定、可校验、可聚合**的 Finding 数据模型，解决“该检查点/空药名/模板句/重复刷屏”等问题。  
> 适用：所有病种；卒中只是首个落地包。

---

## 1. 总体架构
### 1.1 Pipeline（推荐）
1) Extract Facts → `facts_id` + `checked_facts` + `missing_facts[]`  
2) Run Rules（LLM judgment）→ 输出结构化 judgment（不拍扁）  
3) Build Finding（代码补齐稳定字段）→ `dedupe_key/title/target_med_text/...`  
4) Validate（写库前硬拦截）→ accept / downgrade / drop  
5) Persist Raw Findings（审计）  
6) Render（按 dedupe_key 聚合展示）+ 可选 persist summary（性能/回放一致性）

---

## 2. Finding 目标字段（即使 DB 不加列，也要在 trigger JSON 内具备）
> 当前 DB 只有 10 列：推荐把新增字段放入结构化 `trigger_conditions_json`（JSON string），并在渲染层解析使用。

### 2.1 必备字段（P0）
- `rule_id`: string
- `finding_type`: enum  
  - `issue` / `needs_plan` / `ok` / `insufficient`
- `risk_level`: enum `low|medium|high`
- `title`: string（禁止“该检查点”）
- `target_medications`: string[]（canonical）
- `target_medication_text`: string（中文展示）
- `dedupe_key`: string（稳定 key，用于聚合/索引）
- `facts_id`: string
- `evidence_spans`: array（至少1条；引用病历原文/事实字段）
- `reasoning`: string（必须引用 evidence 或 facts）
- `recommendation`: string（必须可执行）

### 2.2 结构化 trigger（推荐存入 trigger_conditions_json）
```json
{
  "rule_id": "skill_rule_22",
  "rule_type": "medication_review",
  "title": "阿司匹林+氯吡格雷+银杏叶提取物（GI出血风险叠加）",
  "target_medications": ["aspirin","clopidogrel","ginkgo_leaf_extract"],
  "target_medication_text": "阿司匹林+氯吡格雷+银杏叶提取物",
  "dedupe_key": "skill_rule_22::antiplatelet_dapt",
  "facts_id": "facts_...",
  "evidence_spans": [
    {"source":"note","quote":"胃管咖啡渣样物质"},
    {"source":"lab","quote":"胃液潜血阳性"}
  ]
}
```

---

## 3. Rule 扩展字段（在 compiled_dsl_json.rules[] 上注入）
你当前每条 rule 只有 8 字段：
- id/type/check/checkpoint/condition/action/severity/strategy_group

建议扩成“8+6”（可通过 normalization 注入，不必人工逐条改）：

### 3.1 新增字段（P0）
- `dedupe_scope`: `"global" | "drug_group" | "drug" | "event"`
- `dedupe_template`: string  
  - `"{rule_id}"`  
  - `"{rule_id}::{med_group}"`  
  - `"{rule_id}::{med_canonical}"`  
  - `"{rule_id}::{event_type}"`
- `required_facts`: string[]
- `target_med_group`: string（dedupe_scope=drug_group 时必填）

### 3.2 推荐新增字段（强烈）
- `requires_medication`: boolean（true → 必须定位到目标药/药组，否则 drop）
- `title_template`: string（用代码生成 title，避免 LLM 自由造）

---

## 4. Rule Normalization（按 strategy_group 批量注入默认值）
### 4.1 GROUP_DEFAULTS（按关键词匹配）
```python
GROUP_DEFAULTS = [
  {
    "match": ["输入要求","基本信息","0."],
    "defaults": {
      "dedupe_scope": "global",
      "dedupe_template": "{rule_id}",
      "requires_medication": False,
      "required_facts": [],
      "title_template": "{checkpoint}"
    }
  },
  {
    "match": ["抗栓","抗血小板","抗凝","DAPT"],
    "defaults": {
      "dedupe_scope": "drug_group",
      "target_med_group": "antithrombotic",
      "dedupe_template": "{rule_id}::{med_group}",
      "requires_medication": True,
      "required_facts": ["meds_timeline"],
      "title_template": "{target_med_text}（{checkpoint}）"
    }
  },
  {
    "match": ["调脂","他汀","LDL","PCSK9"],
    "defaults": {
      "dedupe_scope": "drug_group",
      "target_med_group": "lipid_lowering",
      "dedupe_template": "{rule_id}::{med_group}",
      "requires_medication": True,
      "required_facts": ["meds_timeline","ldl"],
      "title_template": "{target_med_text}（{checkpoint}）"
    }
  },
  {
    "match": ["胃","消化道","PPI","抑酸"],
    "defaults": {
      "dedupe_scope": "drug_group",
      "target_med_group": "gi_protection",
      "dedupe_template": "{rule_id}::{med_group}",
      "requires_medication": False,
      "required_facts": ["gi_bleeding_event","meds_timeline"],
      "title_template": "{checkpoint}"
    }
  },
  {
    "match": ["感染","肺炎","抗菌","抗生素"],
    "defaults": {
      "dedupe_scope": "drug_group",
      "target_med_group": "antiinfective",
      "dedupe_template": "{rule_id}::{med_group}",
      "requires_medication": True,
      "required_facts": ["infection_event","meds_timeline","egfr"],
      "title_template": "{target_med_text}（{checkpoint}）"
    }
  },
  {
    "match": ["电解质","低钾","QT","心律失常"],
    "defaults": {
      "dedupe_scope": "global",
      "dedupe_template": "{rule_id}",
      "requires_medication": False,
      "required_facts": ["electrolytes","ecg_result"],
      "title_template": "{checkpoint}"
    }
  },
  {
    "match": ["活血","银杏","神经保护","依达拉奉","丁苯酞"],
    "defaults": {
      "dedupe_scope": "drug",
      "dedupe_template": "{rule_id}::{med_canonical}",
      "requires_medication": True,
      "required_facts": ["meds_timeline"],
      "title_template": "{target_med_text}（{checkpoint}）"
    }
  }
]
```

### 4.2 RULE_OVERRIDES（关键规则精调）
```python
RULE_OVERRIDES = {
  "skill_rule_22": {
    "dedupe_scope": "drug_group",
    "target_med_group": "antiplatelet_dapt",
    "dedupe_template": "{rule_id}::{med_group}",
    "requires_medication": True,
    "required_facts": ["meds_timeline","gi_bleeding_event"]
  }
}
```

### 4.3 normalization 伪代码
```python
def normalize_rules(rules):
  for r in rules:
    sg = (r.get("strategy_group","") + " " + r.get("checkpoint",""))
    applied = False
    for g in GROUP_DEFAULTS:
      if any(k in sg for k in g["match"]):
        r = {**g["defaults"], **r}  # rule字段优先
        applied = True
        break
    if not applied:
      r.setdefault("dedupe_scope","global")
      r.setdefault("dedupe_template","{rule_id}")
      r.setdefault("requires_medication",False)
      r.setdefault("required_facts",[])
      r.setdefault("title_template","{checkpoint}")

    if r["id"] in RULE_OVERRIDES:
      r.update(RULE_OVERRIDES[r["id"]])

    r.setdefault("target_med_group", None)
  return rules
```

---

## 5. 稳定字段生成（代码生成，不依赖 LLM）
### 5.1 dedupe_key
```python
dedupe_key = rule["dedupe_template"].format(
  rule_id=rule["id"],
  med_canonical=med_canonical or "unknown",
  med_group=rule.get("target_med_group") or "unknown_group",
  event_type=event_type or "unknown_event"
)
```

### 5.2 title（禁止“该检查点”）
```python
title = rule["title_template"].format(
  checkpoint=rule.get("checkpoint",""),
  target_med_text=target_med_text or "",
  event_type=event_type or ""
).strip()

if (not title) or (title == "该检查点"):
  title = (target_med_text or rule.get("checkpoint") or rule["id"])
```

---

## 6. Validator（写库前硬拦截）
### 6.1 必过条件
- 若 finding_type ∈ {issue, needs_plan, ok}：
  - `dedupe_key` 非空
  - `title` 非空且 != “该检查点”
  - 若 `rule.requires_medication == True`：
    - `target_medications` 必须非空，否则 **drop**
  - `evidence_spans.length >= 1`（或能引用 facts_id + event_type 进行定位）

### 6.2 失败策略（推荐）
- 大多数失败：直接 `insufficient` 或 drop（避免写入脏数据）
- 可选：每个 run 最多 1 次 batch 修复（只补 evidence_spans；不修药名/结论）

---

## 7. 聚合展示（review_service 按 dedupe_key）
### 7.1 合并规则
- 同 dedupe_key 只展示 1 条
- risk_level 取最高
- evidence_spans 合并去重（最多保留3条）
- recommendation 合并成最多3条 bullet
- 输出目标：8–12 条（医生可读）

### 7.2 审计与性能（可选）
- DB 保留 raw findings 全量
- 另写 `findings_summary`（带 aggregator_version）用于快速展示与可重放

---

## 8. missing_facts（固定枚举）
在 extract_patient_facts 阶段产出：
- `checked_facts`: dict（key=枚举，value=有/无/值）
- `missing_facts`: list[str]（只输出枚举 key，不输出自由文本）

insufficient finding 引用：
- `missing_facts: ["nihss_score","ecg_result"]`

---

**结束。**
