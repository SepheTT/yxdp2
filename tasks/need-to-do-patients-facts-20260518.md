# 病历结构事实抽取 4 层架构完整性 + 持久化评估 — 2026-05-18

## 背景

case 场景下 review workflow 抽取病历结构事实分 4 层，每层独立节点、各管一段语义。完整 pipeline：

```
parse_pdf → chunk_and_index
  ↓
[L1] extract_patient_facts        (LLM Map-Reduce)
  ↓
[L2] extract_clinical_facts_v1    (规则派生, 写 case_structured_facts)
  ↓
load_skill_version → build_document_sections → populate_chart_assets
  ↓
[L3] build_extension_facts        (section-aware 派生)
  ↓
[L4] derive_skill_views           (skill 视角派生)
  ↓
run_reasoning_units / run_skill_reasoning → ...
```

关键代码位置：
- L1：`backend/app/graph/nodes/extract_patient_facts.py:803` + `_merge_segment_facts:587`
- L2：`backend/app/graph/nodes/extract_clinical_facts_v1.py:288` + `_build_clinical_typing:155` + `_build_missing_critical_info:229`
- L3：`backend/app/graph/nodes/build_extension_facts.py` + 注册表 `backend/app/chart_platform/presets/facts/registry.json`
- L4：`backend/app/graph/nodes/derive_skill_views.py` + `ALLOWED_DRAFT_VIEWS`
- 持久化：`backend/app/services/case_structured_facts_service.py` + `database_pg.py:830 (case_structured_facts)`、`database_pg.py:648 (review_runs.derived_views_json)`

## 完整性问题

### 整体定性

不是"通用的临床结构事实抽取"，而是**从脑卒中场景反推的样板**。Layer 2 / Layer 3 / Layer 4 几乎所有内置规则都是脑卒中科 chart_qc 当初跑通时留下的最小集，没规模化设计。

### Layer 1 `patient_facts` — 中等完整度

**已覆盖字段（13 项）**：
```
diagnoses, medications, medication_changes, adverse_events,
lab_results, vitals, procedures, course_events,
allergies, comorbidities, chief_complaint,
discharge_medications, followup_plan
```

**关键缺口**：
- **patient_demographics**：年龄、性别、体重、BSA → 直接影响给药剂量计算（化疗、抗生素 mg/kg、肾功能调整剂量都用得到）
- **patient_history**：吸烟饮酒、家族史、过往手术史、生育史
- **physical_exam**：入院体格检查未结构化
- **imaging_results 单独列**：当前 procedures 只记录"做了什么操作"，影像诊断结论混在自由文本里，无法单独取
- **入院前/入院中/出院用药不区分**：medications 是混合大池子，只有 discharge_medications 单列；缺 "admission_meds vs current_meds vs prior_history_meds" 的语义层
- **时间维度弱**：
  - lab_results / vitals 不强制 time 字段
  - course_events 是 `{time, event}` 自由文本，无法做"时间窗内某项指标的变化"分析
  - 没有"事件序列重排"步骤（merge 阶段只 dedup 不排序）

### Layer 2 `clinical_decision_facts` — 严重特化、覆盖极窄

读 `extract_clinical_facts_v1.py:155-226` 就能看出：**几乎是脑卒中专用代码**。

| 类别 | 实际覆盖 | 缺口 |
|---|---|---|
| `primary_problem_tags` | 7 类：hemorrhagic_stroke / ischemic_stroke / TIA / atrial_fibrillation / hypertension / diabetes / CAD / renal_impairment | 肿瘤、内分泌、风湿免疫、肾内、呼吸、产科、儿科、急诊、血液、感染（具体类型）等全空白 |
| `therapy_context` | 5 类：抗血栓 / 调脂 / 胃保护 / 降压 / 抗感染 | 化疗、免疫治疗、激素、抗病毒、内分泌治疗、镇痛、营养支持、ICU 镇静镇痛、产科用药全缺 |
| `acute_flags` | 6 类全是卒中关注点：GI 出血 / 感染 / 神经恶化 / 低钾 / 低磷 / 低 LDL | 其它科急性事件（低血糖、电解质紊乱细分、感染性休克、产后出血等）无 |
| `missing_critical_info` | 只查 4 项：肾功能 / NIHSS / 吞咽 / 过敏史 | NIHSS 和吞咽是**脑卒中专用**；缺肝功能、凝血、心功能、血气、营养评估、疼痛评分等 |

**后果**：除了脑卒中 chart_qc skill，其它科 skill 拿到的 `clinical_typing` 几乎全空 → 规则引擎里所有依赖 `required_case_views = clinical_typing` 的规则在非卒中科基本走不通。

### Layer 3 `extension_facts` — 极窄、4 个 extension

注册表 `registry.json` 全文只有 4 个 extension：
1. `document_structure_facts_v1` — 通用文书覆盖统计
2. `medication_context_facts_v1` — 用药文书聚合
3. `gastro_facts_v1` — 消化（PPI、内镜）
4. `neurology_facts_v1` — 神经（NIHSS、卒中关键词）

**问题**：
- 临床领域只覆盖**消化 + 神经**两科
- 心血管、肿瘤、内分泌、呼吸、肾内、感染、风湿、血液、产科、儿科、麻醉、ICU 全部缺失
- 抽取模式仅 2 种（`derive_from_sections` / `aggregate_section_text`），都不调 LLM，本质是"按 section 拼字符串 + 关键词过滤"，结构化深度低
- 没有"添加新 extension 的开发流程"文档/规范，等于事实上停止扩展

### Layer 4 `derived_views` — 开箱视图稀少

`ALLOWED_DRAFT_VIEWS` 硬编码只允许 3 个：
- `medication_timeline_draft`
- `risk_event_draft`
- `clinical_phase_draft`

**问题**：
- 数量太少，不够任何复杂 skill 用
- 默认 off（需要 skill 在 `skill_config_bundle[*].derived_views.enabled=true` 才生成）
- 集合是封闭的（白名单硬编码），skill 无法自定义新视图

## 持久化策略问题

### 各层持久化全景

| 层 | 持久化 | 表/字段 | 跨 run 共享 | ready 保护 |
|---|---|---|---|---|
| L1 `patient_facts` | ✅ | `case_structured_facts.patient_facts_json` | ✅ 同 case 主键 | ✅（ready 不被 partial 覆盖） |
| L2 `clinical_decision_facts` | ✅ | `case_structured_facts.clinical_facts_json` | ✅ 同 case 主键 | ✅ |
| L3 `extension_facts` | ❌ | 仅 GraphState 内存 | ❌ 每次重跑重算 | ❌ |
| L4 `derived_views` | ⚠️ | `review_runs.derived_views_json` | ❌ 按 run | ❌ |

### 问题

**L1 + L2 做对了**：跨 run 共享 + 保护已 ready 状态 → 同 case 多次重跑共用一份事实，节省 LLM 成本。这是最贵的一步（按段并发调 LLM）也是最值得共享的。

**L3 是设计漏洞**：
- `pipeline_runner.py:359` 注册为 `_state_only`，每次 run 都重新跑一次 section 聚合
- 重跑成本浪费（虽然 V1 无 LLM 调用，但 section 聚合本身仍有 CPU 成本）
- 可观测性差：无法在 UI 上看到"上次抽取出什么 extension_facts"
- skill 调试困难：换 skill 重跑时 extension_facts 不可比较

**L4 没利用 case 不变性**：
- `review_runs.derived_views_json` 按 run 走，重跑（同 case）要重新派生
- 但 derived_views 是从 L1+L2+L3 派生的，**case 不变 → 输入不变 → 派生视图应不变**（除非 skill 配置变了）
- 没用上"输入 hash 一致就复用"的能力

## 优化方案

按 ROI 由高到低排：

### A. L2 去脑卒中化 — 最高 ROI

**收益**：极高（决定其它专科 skill 是否能用 clinical_typing）
**成本**：中-高

- 把 `_build_clinical_typing` 重构为 **配置驱动 + 注册表模式**：
  - 把当前硬编码的 7 类 problem_tags、5 类 therapy_context、6 类 acute_flags 抽到注册表（类似 L3 的 `registry.json`）
  - 每个 skill 可声明 "我需要哪些 typing 维度"
  - 注册表按"专科 → typing 规则集"分组：cardiology / oncology / endocrinology / respiratory 等
- `missing_critical_info` 同样配置化（NIHSS / 吞咽改成"卒中专科 missing 规则"，独立于通用 missing）
- 临床专家协作填规则集（参考 [feedback_acceptance_two_layer]：产品标 + 临床合理性两层验收）

### B. L1 补字段 + 二次结构化 — 高 ROI

**收益**：高（直接影响所有后续 layer 的输入质量）
**成本**：中

1. 加 **patient_demographics** 字段（年龄、性别、体重、BSA）
   - prompt 加段 + merge 阶段加 dedup
   - 单独的 `_demographics_extractor`，可能要从首页/入院记录定位
2. 加 **用药阶段语义**：把 medications 拆为 `admission_meds` / `inpatient_meds` / `discharge_meds` / `prior_history_meds`
   - 需要利用 document_sections_bundle 的 section_type 反推
3. 加 **imaging_results** 单列（从 procedures 拆出）
4. 二次结构化阶段：lab_results / vitals 按时间排序 + 缺失 time 字段时尝试从上下文回推
5. 加 **patient_history** 字段（吸烟饮酒、家族史、过往手术史）

可分两个 PR：先补字段（prompt + merge），再做二次结构化（合并阶段加 time 排序 / section_type 反推）。

### C. L3 持久化补强 — 中 ROI、低成本

**收益**：中（解决可观测性 + 避免重跑浪费）
**成本**：低

- 加表 `case_extension_facts(case_id, case_version, extension_facts_json, extensions_hash, source_run_id, status, ...)`
- 类似 L1+L2 的 ready 保护语义
- 节点 wrapper 跑完 `build_extension_facts` 后 upsert
- UI 也能展示"上次抽到的 extension_facts"

或者扩 `case_structured_facts` 加一列 `extension_facts_json` —— 但 schema 改动更大，建议新表。

### D. L4 跨 run 共享 + 开放视图集 — 中 ROI

**收益**：中（重跑成本下降 + 让 skill 能自定义视图）
**成本**：中

1. 跨 run 共享：
   - 加 `case_derived_views(case_id, case_version, skill_config_hash, derived_views_json, ...)`
   - skill 配置不变 + case 不变 → 直接复用
2. 开放视图集：
   - 把 `ALLOWED_DRAFT_VIEWS` 改成"白名单 + skill 自定义注册"
   - 让 skill 在 authoring 阶段声明自己的 view 名称 + 派生逻辑

### E. L3 扩展专科 extension 库 — 中-低 ROI、需临床方协作

**收益**：中（让多专科 skill 都能用 extension_facts）
**成本**：高（需临床专家协作填规则）

- 按专科补：cardiology_facts_v1 / oncology_facts_v1 / endocrine_facts_v1 / respiratory_facts_v1 / renal_facts_v1 / infection_facts_v1 / obstetrics_facts_v1
- 写 "如何添加新 extension" 的 SOP 文档
- 长尾工作，不必一次做完，按业务上线优先级补

## 建议执行顺序

1. **第一阶段（本季度）**
   - A：L2 去脑卒中化（注册表化）—— 是其它专科 skill 落地的硬阻塞
   - B：L1 补字段（demographics / 用药阶段 / imaging_results）—— 影响所有下游
2. **第二阶段**
   - C：L3 持久化（新表 `case_extension_facts`）—— 低成本快速做
   - D：L4 跨 run 共享 —— 重跑成本治理
3. **第三阶段（持续）**
   - E：扩展专科 extension 库 —— 跟业务上线节奏走

## 风险与注意事项

- **A 要小心兼容**：现有脑卒中 chart_qc 的 ready 数据怎么和新结构共存？需要 schema 迁移 + dual-read 一段时间
- **B 改 prompt 影响 LLM 输出质量**：要在金标集上 A/B（参考 [feedback_acceptance_two_layer]：临床合理性层留临床方）
- **C 不持久化的 L3 改持久化后**：要补 GC（同 case 多版本怎么清，类似 [need-to-do-kb-files-20260518.md] 的 C 项）
- **D 复用逻辑要看 skill_config 变化**：skill DSL 改了就不能复用旧的 derived_views

## 一句话总结

**4 层架构骨架合理，但内置规则集是"脑卒中样板"未规模化，持久化策略 L3 完全缺失、L4 没复用**。要让其它专科 skill 真正能用，**L2 去脑卒中化（A）**是必须先做的硬阻塞改造；其它三项按 ROI 排队。

## 关联

- 相关 task：[[need-to-do-kb-files-20260518]] —— KB / case chunks 落盘架构
- 涉及组件：extract_patient_facts、extract_clinical_facts_v1、build_extension_facts、derive_skill_views、case_structured_facts_service
- 配套 schema：case_structured_facts、review_runs.derived_views_json、chart_platform/presets/facts/registry.json
- 关键约束：[[feedback_acceptance_two_layer]]（金标集分两层验收，临床类项目）、[[feedback_no_handcrafted_samples]]（验收必须基于真实业务数据）
