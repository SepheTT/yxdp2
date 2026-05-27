# PPI 条件性合理使用 / 负向边界 / SUP 风险阈值 — Coverage Matrix

Branch: `feat/ppi-ddi-compatibility-distillation`
Anchor doc: `0c2dcfaf-9aa3-4ae3-b41e-6496aa33a599` 《质子泵抑制剂临床应用指导原则（2020年版）》（PPI 2020 指导原则）+ 现有 7 个 PPI 指南 + 11 个 PPI 说明书。

## 1. 现状盘点（只读扫描结论）

### 1.1 关键字典文件（runtime fallback）

| 字典 | 现状 | 是否 runtime 消费 | 缺陷 |
| --- | --- | --- | --- |
| `indication_concepts.json` | 14 个 concept；其中 `stress_ulcer_prophylaxis` 和 `nsaid_gastroprotection` 的 keywords 含**风险因素词**（如 `机械通气`、`糖皮质激素`、`抗凝`、`抗血小板`） | `facts.indication_tags(diagnoses, raw_name)` 单关键词命中即加 tag | **bug**：单词"糖皮质激素"/"抗凝"出现即加 `nsaid_gastroprotection`；单词"机械通气"出现即加 `stress_ulcer_prophylaxis` |
| `sup_risk_factors.json` | 9 个 entry，已经标了 `risk_weight: major / minor_contextual / contextual` | `facts._structured_patient_tags` 调用 `_keyword_hit`，**任意 keyword 命中 → 直接加 stress_ulcer_prophylaxis** | **bug**：完全忽略 `risk_weight`。单独"地塞米松"/"NSAID"就把 SUP 适应证打满；与指南"潜在危险因素需符合两项"完全不符 |
| `gastroprotection_risk_model.json` | risk_factors（年龄≥65/溃疡史/Hp/严重合并症）+ medication_triggers（antithrombotic/NSAID/steroid → trigger_group） | `facts._structured_patient_tags` 中 antithrombotic / NSAID 组合判定 | 不影响 SUP 路径；当前实现可保留 |
| `dose_regimens.json` | 多药品 × 多适应证 × 多人群剂量；用于 `dose_route_frequency_required_v1` 规则 | runtime 消费 | 不在本次范围 |
| `administration_constraints.json` | 6 个 IV PPI 子型；前序 PR 已完整 | runtime 消费 | 不在本次范围 |
| `ddi_catalog.json` | 36 条 + anchor_ppis；前序 PR 已修 P1-1..P1-4 | runtime 消费 | 不在本次范围 |
| `hp_eradication_regimens.json` / `dose_table.json` / `drug_classes.json` / `drug_master.json` / `special_population_*` | 不直接参与 indication gating | — | 不在本次范围 |

### 1.2 关键 runtime 触发路径

`backend/app/skills_runtime/prescription_review_engine/facts.py`：

```python
# build_table_patient_facts → 每 row 计算 indication_tags（concept 关键词命中）
tags = indication_tags(diagnoses, raw_name, ...)
patient_tags.update(tags)

# patient-level 再加结构化 tag
patient_tags = patient_tags ∪ _structured_patient_tags(rows, prescriptions, meta, ...)
```

`_structured_patient_tags`（line 381-383）：
```python
for entry in _dictionary_entries(clinical_dictionaries, "sup_risk_factors"):
    if _keyword_hit(text, entry.get("keywords")):
        tags.add("stress_ulcer_prophylaxis")   # ❌ 无视 risk_weight
```

`engine.py::_condition_match` 中 `missing_indication_tag` op（line 1213）：
```python
return selected if selected and not (patient.get("indication_tags") or []) else []
```
→ 只要 `patient.indication_tags` 非空就放过 PPI 适应证检查。

复盘缺陷链：
- 一条"地塞米松"或"NSAID"诊断单词命中 → SUP indication tag 加上 → `ppi_indication_required_v1` 静默放过 → 用户看不到任何提示。
- "糖皮质激素"也直接命中 `nsaid_gastroprotection` concept keyword → 同样放过。
- 化疗+地塞米松+PPI 处方在没有胃黏膜损伤/出血/SRMD 高危证据时，被错误标为"已支持"。

## 2. KB 中的关键 evidence（PPI 2020 指导原则）

| 段落 | source_chunk_id | 内容要点 |
| --- | --- | --- |
| 4.4 + 4.5 SUP（chunk 9, sem_p8_9, p8） | `0c2dcfaf-9aa3-4ae3-b41e-6496aa33a599::kb::9` | **"③ 针对单纯具备一项潜在危险因素的患者，预防用药不推荐静脉用质子泵抑制剂"** — single minor 不推荐静脉 PPI 预防 |
| 4.6 肿瘤化疗后的上消化道疾病（chunk 9, sem_p8_9） | 同上 | "化疗药及糖皮质激素亦可引起患者黏膜损伤、消化不良、应激性溃疡的发生" + "4.6.1 治疗原则 ① 不建议常规化疗前的预防性使用质子泵抑制剂。② 治疗由化疗药、化疗预处理使用糖皮质激素等药物使用导致的胃黏膜损伤及出血。③ 改善化疗患者化疗后出现的因胃酸增…症状。④ 改善化疗后患者因呕吐导致的贲门撕裂、反流性食管炎等。⑤ 质子泵抑制剂可用于预防有应激性溃疡高危因素的肿瘤患者出现黏膜损伤、应激性溃疡和出血等。" |
| 表 4-4 SRMD 风险表（chunk 10, sem_p9_10, p9） | `0c2dcfaf-9aa3-4ae3-b41e-6496aa33a599::kb::10` | **严重危险因素（一项即可预防）**：机械通气>48h、凝血机制障碍/抗凝抗血小板药、溃疡或出血史、严重颅脑/脊髓外伤、严重烧伤>30%、严重创伤多发伤、复杂手术>3h、急性肾衰、慢性肝病/急肝衰、ARDS、休克/低血压、脓毒症、心脑血管意外、严重心理应激。**潜在危险因素（两项即可预防）**：ICU>1周、隐血>3d、大剂量糖皮质激素(>250mg HC 等量/d)、合并 NSAIDs |
| 4.6.2 + ⑤ 化疗 + SRMD 高危 | chunk 9/10 | "肿瘤患者如果存在 SRMD 危险因素，可在化疗过程中应用抑酸药预防 SRMD 的发生" |

## 3. PPI 场景全景 × 当前覆盖

### 3.1 正向适应证（明确）

| 场景 | 现有 concept tag | 现状 | 是否需要改 |
| --- | --- | --- | --- |
| GERD / 反流性食管炎 / 食管炎 | `GERD`, `reflux_esophagitis`, `erosive_esophagitis`, `symptomatic_gerd` | ✓ keyword 命中即加 tag | 不动 |
| 消化性溃疡（胃 / 十二指肠 / 吻合口） | `peptic_ulcer`, `gastric_ulcer`, `duodenal_ulcer`, `anastomotic_ulcer` | ✓ | 不动 |
| 卓-艾综合征 | `pathologic_hypersecretion` | ✓ | 不动 |
| Hp 根除 | `hp_eradication` | ✓ | 不动 |
| 上消化道出血 | `upper_gi_bleeding` | ✓ | 不动 |
| 应激性溃疡（直接诊断） | `stress_ulcer_prophylaxis` | ⚠ keywords 含"机械通气/ICU/急性肾衰"等风险因素 | **清掉非疾病词**，让结构化 SUP 逻辑负责 |
| 维持治疗 | `maintenance_reflux` | ✓ | 不动 |

### 3.2 条件性合理使用（需要组合）

| 场景 | 触发条件（指南要求） | 当前实现 | 需要修 |
| --- | --- | --- | --- |
| **抗血小板/抗凝胃保护** | 双联抗血小板，或单抗血小板/抗凝 + (NSAID / 糖皮质激素 / GI 风险) | ✓ `_structured_patient_tags` 按 class 组合判定 → `antithrombotic_gastroprotection` | 保留 |
| **NSAID 胃保护** | NSAID + (GI 风险 / 抗血小板/抗凝 / 糖皮质激素) | ✓ `_structured_patient_tags` 已组合 → `nsaid_gastroprotection` | 但 `indication_concepts.nsaid_gastroprotection.keywords` 含 "糖皮质激素/抗凝/抗血小板" 单词；需移除 |
| **肿瘤化疗 + 胃黏膜损伤/出血** | 化疗 ∧ (胃黏膜损伤 ∨ 上消化道出血 ∨ 反流性食管炎 ∨ 胃灼热 ∨ 应激性溃疡) | ❌ 未实现 | **新增**：`conditional_indications.chemo_gi_injury` |
| **肿瘤 + SRMD 高危** | 肿瘤化疗 ∧ SRMD 高危因素满足（major≥1 或 minor/contextual≥2） | ⚠ 经 SUP 路径，但当前 SUP 触发逻辑无视权重 | 修复 SUP 权重判断后自动覆盖 |
| **化疗后胃灼热/反流** | 化疗后 ∧ (胃灼热/胃酸增高/反流性食管炎/贲门撕裂) | ❌ 未实现 | **新增**：同 chemo_gi_injury |

### 3.3 SUP / SRMD 风险阈值

| 触发组合 | 当前实现 | 需要修 |
| --- | --- | --- |
| 单条 major（机械通气>48h、凝血障碍、溃疡/出血史、严重颅脑外伤、严重烧伤、严重创伤、复杂手术>3h、急性肾衰、慢性肝病、ARDS、休克、脓毒症、心脑血管意外） | ⚠ 命中即加 SUP，但不区分严重程度 | 重写：major≥1 → SUP，记录命中 factor + source_refs |
| ≥2 项 minor/contextual（ICU>1周、隐血>3d、大剂量糖皮质激素>250mg HC eq、NSAIDs） | ❌ 当前任意 1 项就 SUP（错误放行） | 重写：minor+contextual 计数 ≥ 2 才 SUP |
| 单条 minor/contextual | ⚠ 当前也 SUP（错误放行） | 不应再加 SUP；可记录 `requires_pharmacist_review` 提示 |
| 静脉 PPI for 单 minor | 指南明确不推荐 | 暂未机器化执行（无 IV/PO 区分的处方语义） — 记录 negative_boundary |

### 3.4 负向边界（必须执行)

| 边界 | 指南原文 | 当前是否阻拦 | 需要 |
| --- | --- | --- | --- |
| 常规化疗前预防性 PPI 不推荐 | "4.6.1 ① 不建议常规化疗前的预防性使用质子泵抑制剂" | ❌ 没有任何 negative 信号 | **新增** `negative_boundaries.chemo_routine_prophylaxis` |
| 单条潜在危险因素不推荐静脉 PPI 预防 | "③ 针对单纯具备一项潜在危险因素的患者，预防用药不推荐静脉用质子泵抑制剂" | ❌ | **新增** `negative_boundaries.single_minor_factor_iv_ppi` |
| 没有指南支持适应证的 PPI | 通用 | ✓ `ppi_indication_required_v1` 在 indication_tags 为空时 fire | 修 indication-tag 误加之后即正确 |

### 3.5 注射剂相关 + DDI 相关

前序 PR 已覆盖（administration_constraints v1、ddi_catalog v1 with anchor_ppis）。本次工作不动这两块。

## 4. 风险点

- 过度放行：当前 SUP 单关键词命中即放行，"地塞米松/NSAID/抗凝"任一即让 PPI 适应证检查静默。
- 误报：暂无 — `ppi_indication_required_v1` 本身在 indication_tags 空时才 fire；问题是 tag 太容易加上。
- 证据不足：旧 stress_ulcer_prophylaxis concept 关键词含"机械通气"等风险词，但没有 source_refs 关联。

## 5. 设计交付（Phase 2 资产 schema 决定）

### 5.1 `conditional_indications.json`（新建）

```json
{
  "schema_version": "clinical-conditional-indications/v1",
  "coverage_status": "kb_distilled_v0",
  "entries": [
    {
      "condition_id": "chemo_induced_gi_injury_or_symptoms",
      "display_name": "肿瘤化疗 + 胃黏膜损伤/出血/上消化道症状",
      "tag": "chemo_induced_gi_support",
      "logic": "all",
      "required_signals": [
        {"signal_type": "diagnosis_keyword_any",
         "keywords": ["化疗", "化疗后", "化学治疗", "放化疗", "肿瘤化疗"]},
        {"signal_type": "gi_pathology_any",
         "keywords": ["胃黏膜损伤", "胃黏膜损害", "急性胃黏膜损害", "上消化道出血",
                       "消化道出血", "胃灼热", "烧心", "胃酸增高", "反流性食管炎",
                       "贲门撕裂", "应激性溃疡", "溃疡", "黑便", "呕血"]}
      ],
      "source_refs": [
        {
          "doc_id": "0c2dcfaf-9aa3-4ae3-b41e-6496aa33a599",
          "doc_title": "PPI相关指南-知识库上传/质子泵抑制剂临床应用指导原则(2020年版).pdf",
          "page_no": 8,
          "paragraph_id": "sem_p8_9",
          "section": "4.6 肿瘤化疗后的上消化道疾病",
          "source_chunk_id": "0c2dcfaf-9aa3-4ae3-b41e-6496aa33a599::kb::9",
          "source_type": "guideline_conditional_indication_distillation",
          "quote_text": "4.6.1 治疗原则 ② 治疗由化疗药、化疗预处理使用糖皮质激素等药物使用导致的胃黏膜损伤及出血。③ 改善化疗患者化疗后出现的因胃酸增高引起的胃灼热等症状。④ 改善化疗后患者因呕吐导致的贲门撕裂、反流性食管炎等。⑤ 质子泵抑制剂可用于预防有应激性溃疡高危因素的肿瘤患者出现黏膜损伤、应激性溃疡和出血等。"
        }
      ]
    }
  ]
}
```

### 5.2 `negative_boundaries.json`（新建）

```json
{
  "schema_version": "clinical-negative-boundaries/v1",
  "coverage_status": "kb_distilled_v0",
  "entries": [
    {
      "boundary_id": "chemo_routine_prophylaxis_not_recommended",
      "display_name": "常规化疗前预防性 PPI 不推荐",
      "trigger_logic": {
        "all_of": [
          {"signal_type": "diagnosis_keyword_any",
           "keywords": ["化疗", "化疗后", "化学治疗", "肿瘤化疗", "放化疗"]}
        ],
        "none_of": [
          {"signal_type": "indication_tag_any",
           "tags": ["chemo_induced_gi_support", "stress_ulcer_prophylaxis",
                     "upper_gi_bleeding", "gi_bleeding_or_ulcer_history"]}
        ]
      },
      "guidance_note": "不建议常规化疗前的预防性使用 PPI；本场景缺乏胃黏膜损伤/出血、SRMD 高危等支持依据。",
      "source_refs": [{ /* PPI 2020 4.6.1 ① 同上段 */ }]
    },
    {
      "boundary_id": "single_minor_factor_iv_ppi_not_recommended",
      "display_name": "单条潜在 SRMD 风险因素不推荐静脉 PPI 预防",
      "trigger_logic": {
        "all_of": [
          {"signal_type": "sup_risk_weight_count",
           "weight": "minor_contextual",
           "max_count": 1},
          {"signal_type": "sup_risk_weight_count",
           "weight": "major",
           "max_count": 0}
        ]
      },
      "source_refs": [{ /* PPI 2020 4.5 ③ */ }]
    }
  ]
}
```

### 5.3 `indication_concepts.json` 清理

- `stress_ulcer_prophylaxis.keywords`：删除 `机械通气/凝血机制障碍/icu/picu/严重创伤/严重烧伤/严重颅脑/颅脑损伤/颈脊髓外伤/重大手术/复杂手术/急性肾功能衰竭/肾脏替代治疗`；保留 `应激性溃疡/预防应激/应激性溃疡预防/应激性黏膜病变/应激性黏膜损伤/srmd/sup`。
- `nsaid_gastroprotection.keywords`：删除 `抗血小板/双联抗血小板/抗栓/抗凝/糖皮质激素/消化道出血风险`（这些应该走 `_structured_patient_tags` 的组合逻辑）；保留 `nsaid/nsaids/非甾体/非甾体类抗炎药/消化道损伤/阿司匹林`（阿司匹林算 NSAID）。
- `gi_bleeding_or_ulcer_history.keywords` 增加 `贫血伴黑便`、`隐血阳性`、`粪便潜血`，源自 PPI 2020 表 4-4 风险表。

### 5.4 `sup_risk_factors.json` 不动 schema

权重已存在，只需 facts.py 真正消费。

### 5.5 facts.py 重构

- 新增 `CLINICAL_DICTIONARY_FILES["conditional_indications"]` / `negative_boundaries`。
- `_structured_patient_tags` 改为返回 `(tags: set, decisions: list[dict])`，decisions 每条形如：
  ```
  {
    "tag": "stress_ulcer_prophylaxis",
    "source": "sup_risk_factors",
    "factors": [{"factor_id": "...", "risk_weight": "major", "matched_keyword": "..."}],
    "source_refs": [{...}],
    "kind": "positive" | "conditional" | "negative_blocked"
  }
  ```
- SUP 触发：`major_count >= 1 or minor_contextual_count + contextual_count >= 2`。单 minor/contextual：不加 SUP，但 decisions 中记录"single_minor_not_eligible"。
- Conditional：遍历 `conditional_indications.entries`，每条 logic 全满足则加 tag + decision。
- Negative boundary 评估：遍历 `negative_boundaries.entries`，trigger_logic 满足则 decisions 加 `kind: "negative_blocked"` 条目。不影响 tag，但 finding-time 可消费。
- `build_table_patient_facts` 把 decisions 写到 `patient["indication_decisions"]`。
- Engine `_finding` 把 decisions 添加到 `payload.indication_decisions` 便于审计与未来外部 projection。

### 5.6 输出/provenance 边界

- 内部 `patient.indication_decisions[]` 已经携带证据。
- 外部 record_findings projection schema **不破坏**——目前合理场景"不返回 finding"，由 `_conclusion_text` 在触发 `ppi_indication_required_v1` 时补充"未识别到指南支持适应证"提示即可。
- 若后续需要 `passed_checks` / `suppressed_findings` 外部字段，作为协议升级单独 PR 推进；本次先保证内部可审计。

## 6. 测试矩阵（Phase 6 蓝图）

| 用例 | 期望 |
| --- | --- |
| 单条 major (机械通气>48h) + PPI | SUP tag fired，`ppi_indication_required_v1` 不触发 |
| 单条 minor (地塞米松) + PPI | **SUP tag NOT fired**，`ppi_indication_required_v1` 触发 |
| 两条 minor (地塞米松 + NSAID) + PPI | SUP tag fired |
| 两条 minor (抗凝 + 糖皮质激素) + PPI | SUP tag fired |
| 化疗 + 地塞米松 + PPI（无胃黏膜损伤） | indication_tag 空，`ppi_indication_required_v1` 触发；payload 含 negative_boundary `chemo_routine_prophylaxis_not_recommended` |
| 化疗 + 胃黏膜损伤 + PPI | `chemo_induced_gi_support` tag fired，不触发；payload.indication_decisions 含 conditional+source_refs |
| 化疗 + SRMD 高危(2 项 minor) + PPI | SUP tag fired |
| 肺炎 + 地塞米松 + PPI | indication_tag 空，触发 PPI-IND-001 |
| 既有 GERD/PUD/Hp/出血等 | 旧 concept-keyword 路径不回归 |
| 抗血小板 + NSAID + PPI (老患者) | `antithrombotic_gastroprotection` + `nsaid_gastroprotection` 路径不回归 |
| PPI-Single projection 中 evidence 透传 | `structured_asset_ref` + `quote_hash` 透传 |
| DDI / administration_constraints 用例 | 旧 PR 不回归 |

接下来开始 Phase 3 实施。
