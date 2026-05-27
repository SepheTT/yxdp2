# PPI DDI/Compatibility/Admin-Constraint 抽取规范

## 任务
从指定的 KB chunk JSON 文件抽取可结构化的临床事实，输出 candidate JSON。
后续由主流程合并、归一化、纳入 ddi_catalog / administration_constraints 等结构化字典。

## 输入
每个 `chunks_<alias>.json` 是一个 JSON 数组，元素结构：
```json
{"chunk_order": int, "page_no": int|null, "paragraph_id": str|null, "chunk_text": str}
```
`doc_id`、`doc_title` 在 `scan_manifest.json` 里（按 alias 查）。

`scan_manifest.json` 已经按相关性排过候选 chunk；通用 keyword 命中但内容不相关的（如"妊娠/儿童禁用本品过敏者"非 DDI 语境）应在 `rejected_chunks` 中记录原因。

## 抽取边界
仅抽取以下三类内容；其他内容（适应证、剂量范围、特殊人群推荐）不在本次范围。

### A. DDI (drug-drug interaction)
PPI 与另一药物的合并使用约束。包含：
- 禁止合用 / 避免合用 / 慎用 / 调整剂量 / 间隔给药 / 监测
- CYP2C19 / CYP3A4 / P-gp / 肝药酶介导
- 通过胃酸 pH 改变影响其他药物吸收的（酮康唑/伊曲康唑/HIV 蛋白酶抑制剂等）
- 抗血小板/抗凝/NSAIDs 消化道损伤防治相关 PPI 联合使用建议

### B. Compatibility (注射配伍/物理化学不相容)
- "禁止用其他溶剂或其他药物溶解和稀释"
- 不可与某具体药物同一容器混合
- 与含 Ca/Mg 等离子的溶液不相容
- 静脉通路混合冲突

### C. Admin constraint (给药约束)
- 注射制剂的溶媒要求（哪些 OK，哪些禁用）
- 复溶后使用时限（小时）
- 静脉滴注时间下限/上限（分钟）
- 静脉用药最长疗程
- 现用现配 / 输注完毕弃用 / 避光等操作要求

## 输出 JSON 文件路径
`tasks/ppi-ddi-distillation/extracted_<agent_id>.json`

## 输出 Schema
```json
{
  "agent_id": "A|B|C|D|E",
  "assigned_aliases": ["..."],
  "extracted_candidates": [
    {
      "candidate_kind": "ddi" | "compatibility" | "admin_constraint",
      "candidate_status": "executable" | "requires_pharmacist_review",
      "anchor_drug": "奥美拉唑 / 艾司奥美拉唑 / 泮托拉唑 / 兰索拉唑 / 雷贝拉唑 / 艾普拉唑 / 伏诺拉生 / null (when class-level)",
      "anchor_class": "PPI",
      "target_drug": "clopidogrel / warfarin / ... or null when class-level",
      "target_class": "antiplatelet / anticoagulant / azole_antifungal / antiretroviral / antimetabolite / ssri / nsaid / macrolide / antifungal_triazole / antiepileptic / benzodiazepine / cardiac_glycoside / tricyclic_antidepressant / immunosuppressant / calcineurin_inhibitor / mtor_inhibitor / antitubercular / xanthine / null",
      "aliases": ["中文/英文常用同义词数组"],
      "interaction_type": "contraindicated | avoid_combination | use_with_caution | monitoring_required | dose_adjustment | separate_administration | diluent_incompatible | do_not_mix | reconstitution_time_limit | infusion_time_limit | route_specific",
      "severity_hint": "low | medium | high | critical | undetermined",
      "mechanism": "≤120 字中文摘要",
      "management": "≤120 字中文处理建议",
      "monitoring": "≤80 字中文监测要点",
      "route_scope": ["oral|iv|iv_drip|im|sc"],
      "formulation_scope": ["tablet|enteric_coated|capsule|powder_for_injection|injection|oral_disintegrating|granules"],
      "population_scope": ["adult|pediatric|elderly|pregnant|lactating|hepatic_impairment|renal_impairment|cyp2c19_pm|cyp2c19_em"],
      "source_ref": {
        "doc_id": "...",
        "doc_title": "...",
        "chunk_order": <int>,
        "page_no": <int|null>,
        "paragraph_id": "<from chunk>",
        "section": "<near-by heading or paragraph topic, ≤40 字>",
        "quote_text": "<逐字复制 chunk_text 中一段，包含明确陈述；≤500 字>",
        "source_chunk_id": "<doc_id>::kb::<chunk_order>",
        "source_type": "drug_label_ddi_distillation | drug_label_compatibility_distillation | drug_label_admin_constraint_distillation | guideline_ddi_distillation | guideline_compatibility_distillation | guideline_admin_constraint_distillation"
      },
      "extraction_notes": "≤120 字：本条为什么是 executable / 为什么要 pharmacist review"
    }
  ],
  "doc_coverage": [
    {
      "alias": "...",
      "doc_id": "...",
      "doc_title": "...",
      "total_chunks": <int>,
      "candidate_chunks": <int from scan_manifest>,
      "extracted_assets": <int>,
      "rejected_chunks": [
        {"chunk_order": <int>, "reason": "no actionable content/keyword false-positive/requires expert"}
      ]
    }
  ]
}
```

## 抽取硬约束
1. **逐字复制** — quote_text 必须是 chunk_text 的连续子串；可以掐头去尾但不可拼接、改写。
2. **不臆造** — 如果 chunk 内没有明确临床结论（severity/mechanism/management），但有相互作用提示，标 `candidate_status: requires_pharmacist_review` 并把可观察到的事实写入 mechanism。
3. **同 chunk 可能多 candidate** — 如同一段同时讲多药相互作用，分别输出多条 candidate，但 source_ref 共享。
4. **rejected_chunks** — 命中关键词但实际是过敏禁忌/妊娠期慎用本品/无关上下文的，明确写理由。
5. **跨文档同药** — 不同 doc 命中同一药物的，分别作为独立 candidate；后续主流程会合并 source_refs。
6. **section** 要尽量贴文档结构（如"药物相互作用"、"药代动力学"、"配伍/用法用量"、"指南推荐"等），便于人工核验。
7. **不输出推测的 source_type** — 只能用上面列出的 6 种。
8. **不需要计算 quote_hash**，主流程会算 sha256。

## 已知不在范围
- 适应证文本、剂量范围、批准文号、批量包装规格
- 妊娠/哺乳/儿童期的"本品过敏者禁用"等非交互内容
- 通用药代描述（除非明确涉及 CYP2C19/CYP3A4/P-gp 的具体 substrate/inhibitor 关系）
