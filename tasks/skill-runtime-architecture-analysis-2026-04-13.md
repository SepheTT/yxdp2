# Skill 运行与生成架构全景分析（2026-04-13）

本文档包含当前仓库 clinical_case skill 的完整运行架构、authoring 结构、已遇到的问题和已落地的修复，目的是让外部模型/人完整理解现状后给出改造建议。

---

## 一、整体流水线（完整节点图）

一条 clinical_case skill 的 review run 会按以下顺序经过 LangGraph 节点：

```
1. ingest_case          — 校验输入
   ↓ [blocked? → finalize]
2. parse_pdf            — PDF 文本提取
   ↓
3. chunk_and_index      — 分段 + 向量化
   ↓
4. extract_patient_facts — LLM map-reduce 段落级事实抽取
   ↓
5. extract_clinical_facts_v1 — 结构化临床事实（诊断、分型、用药等）
   ↓ [blocked? → finalize]
6. load_skill_version   — 加载 skill 版本元数据，判定 reasoning_mode
   ↓ [blocked? → finalize]
7. build_document_sections — 按 section_schema 拆分病历结构
   ↓
8. build_extension_facts — 扩展事实（neurology_facts 等）
   ↓
9. derive_skill_views   — 构建药物时间线草稿等辅助视图
   ↓ [分流]
   ├─ "platform_then_rules" → 10a. run_reasoning_units → 10b. run_skill_reasoning
   └─ "rules_only"         → 10b. run_skill_reasoning
   ↓
11. retrieve_evidence   — 知识库检索
   ↓ [blocked? → finalize]
12. bind_evidence       — 把证据段绑定到 finding
   ↓
13. assess_findings     — LLM 二次评估（可选）
   ↓
14. postprocess_findings — 标签归一化 + 语义 gate + plan-gap recovery
   ↓
15. aggregate_findings  — 四桶分拣 + 去重 + 证据 gate + 跨桶冲突裁决
   ↓
16. generate_report     — 格式化结构化报告
   ↓
17. finalize            — 落库 + 审计
```

### 关键分流点：reasoning engine dispatch

位于节点 9 → 10 之间。判定逻辑：

```python
def _select_reasoning_engine(state):
    meta_bundle = state.get("skill_meta_bundle") or {}
    for rt in state.get("review_types") or []:
        mode = (meta_bundle.get(rt) or {}).get("reasoning_mode", "rule_based")
        if mode == "platform_prompt":
            return "platform_then_rules"
    return "rules_only"
```

如果任一 review_type 的 reasoning_mode 是 `platform_prompt`，就先跑 `run_reasoning_units`（platform workbench 路径），再跑 `run_skill_reasoning`（旧 DSL 规则路径）。两者安全串行——各自只处理自己能识别的 review_type。

---

## 二、reasoning_mode 的判定（load_skill_version）

在 `load_skill_version` 节点中，每个 review_type 的 reasoning_mode 按以下优先级判定：

```python
reasoning_schema = runtime_context.get("reasoning_schema")
has_reasoning_schema = (
    isinstance(reasoning_schema, dict)
    and len(reasoning_schema.get("reasoning_units") or []) > 0
)

if has_reasoning_schema:
    reasoning_mode = "platform_prompt"      # 有 reasoning_units → 走平台路径
elif actionable_rule_count > 0:
    reasoning_mode = "rule_based"           # 有编译后 DSL 规则 → 走规则路径
else:
    # 无 rules 也无 reasoning_units
    if debug_override_authorized:
        reasoning_mode = "rule_based"       # 调试覆盖
    else:
        blocked = True                       # 阻塞，不运行
```

`runtime_context` 的来源是 `resolve_clinical_runtime_context()`，它有三级 fallback：

1. **runtime_bundle_json**（最高优先）
2. **authoring_bundle_json**（次优先）
3. **legacy 单列字段**（section_schema_json / facts_contract_json / reasoning_schema_json 等）

当前 v1.1.0 的 reasoning_schema 里有 2 个 reasoning_units → reasoning_mode = `platform_prompt`。

---

## 三、run_reasoning_units 的执行细节

### 3.1 per-unit 执行流程

对每个 reasoning_unit：

1. **section 选择**：按 unit 的 `section_selectors` 从已拆分的病历 sections 中选取。支持 `by: semantic_role` 和 `by: section_type` 两种选择方式。required 未命中不直接失败，但可能导致信息不足。

2. **fact 选择**：按 unit 的 `fact_selectors` 从 patient_facts 和 clinical_facts 中按 path 取字段。支持 `required: true/false` 和 `alias` 重命名。

3. **prompt 组装**：
   ```
   [system_template] 你是临床药学点评助手...
   [clinical_intent] {来自 skill 层}
   [logic_notes] {来自 skill 层}
   [task_template] {来自 unit 层，特定于这个评审点}
   [policy_notes] {来自 unit 层，优先规则}
   [section_texts] {选出的病历原文}
   [fact_data] {选出的结构化事实}
   [checkpoints] {每个 checkpoint 的 id + check 文本 + severity}
   ```

4. **LLM 调用**：直接 httpx.post 到 LLM gateway，model 从 `resolve_task_model("run_reasoning_units")` 获取。JSON 格式返回。温度 0.0，max_tokens 4000，timeout 120s。

5. **response 解析**：期望 LLM 返回：
   ```json
   {
     "results": [
       {
         "checkpoint_id": "AT-01",
         "result": "pass|na|fail|needs_plan|insufficient_info",
         "reasoning": "临床推理文本...",
         "recommendation": "建议文本...",
         "kb_query_hints": ["用于 KB 检索的关键词"]
       }
     ]
   }
   ```

6. **finding 生成**：
   - `result = "pass"` 或 `"na"` → **不生成 finding，静默跳过**
   - `result = "fail"` → 生成 `finding_type = "issue"`
   - `result = "needs_plan"` → 生成 `finding_type = "needs_plan"`
   - 其他 → 生成 `finding_type = "insufficient_info"`

7. **completion_policy 验证**：
   - `all_checkpoints_required: true` → 缺失 checkpoint 结果会生成 insufficient finding
   - `allow_insufficient_info: true` → 允许 LLM 返回 insufficient
   - `missing_evidence_action: "downgrade_to_insufficient"` → 无 chart quote 时降级

### 3.2 checkpoint 批次处理

每个 unit 的 checkpoints 按 3 个一批拆分。例如一个 unit 有 5 个 checkpoint，会拆成 [3] + [2] 两次 LLM 调用，结果合并后再做 validation。

### 3.3 confidence scoring

平台 finding 使用固定的 baseline confidence（不走通用二次 LLM 评估器）：

| result | 高风险 severity | 非高风险 severity |
| --- | --- | --- |
| pass | 0.82 | 0.86 |
| needs_plan | 0.72 | 0.76 |
| fail (issue) | 0.66 | 0.72 |
| na / insufficient | 0.45 | 0.45 |

### 3.4 平台 finding 的特权

带 `_source_unit` 标签的 finding（来自 run_reasoning_units）在后续管道中享有特权：
- **跳过证据 gate**：aggregate_findings 的证据门槛（issue 需要 case + kb 证据、needs_plan 需要 case 证据）对平台 finding 不生效
- **跳过通用二次评估**：assess_findings 中的 LLM 二次打分不覆盖平台 finding 的 confidence

---

## 四、run_skill_reasoning（旧路径）

这是 Phase 0-4 时期的主力推理路径。它读取 compiled DSL rules（由 skill compiler 从 rule_templates 编译而来），按 target_med_group 分组，每组最多 8 条规则一次 LLM 调用。

与 run_reasoning_units 的核心区别：

| 维度 | run_reasoning_units (platform) | run_skill_reasoning (legacy) |
| --- | --- | --- |
| 输入 | reasoning_schema.reasoning_units | compiled_dsl.rules |
| section 选择 | 由 unit.section_selectors 精确指定 | 不做 section 预选，整包传 |
| fact 选择 | 由 unit.fact_selectors 精确指定 | 不做 fact 预选，整包传 |
| checkpoint | unit.checkpoints 显式列出评审点 | 规则本身就是评审点 |
| prompt 控制 | unit.task_template + policy_notes | 通用 skill_reasoning prompt 模板 |
| finding 命名 | `[unit_name] checkpoint_id: text` | `review_type::rule::序号` |
| 二次评估 | 不走（baseline confidence） | 走 assess_findings |
| 证据 gate | 跳过（平台特权） | 必须过 |

当前 v1.1.0 的 compiled_dsl 是空的（`rules: []`），所以 run_skill_reasoning 对这个 skill 不产出任何东西。所有推理都走 run_reasoning_units。

---

## 五、事实抽取层

### 5.1 extract_patient_facts

Map-reduce 架构：
1. 把病历全文按 3500 字一段切分
2. 每段并行调 LLM（最多 4 worker），提取结构化 JSON：
   - chief_complaint, allergies, diagnoses, comorbidities
   - medications（name, dose, frequency, route, start, stop）
   - labs, vital_signs, procedures, course_events
   - followup_plan, discharge_medications
3. 合并各段结果，去重、排序

LLM 调用使用 `resolve_task_model("extract_segment_facts")`。当前默认模型是 `MiniMax-M2.5`。

### 5.2 extract_clinical_facts_v1

在 patient_facts 基础上进一步结构化：
- **卒中分型**：根据诊断文本判定 ischemic / hemorrhagic / tia
- **临床标签**：primary_problem_tags, acute_flags, therapy_context
- **缺失信息**：missing_critical_info

**排除语义过滤**（Phase 5+ 修复）：

对每一行诊断文本，先检查是否包含排除标记：

```python
EXCLUSION_TEXT_PATTERN = re.compile(r"(?:可排除|已排除|排除|除外|不考虑|未见|阴性)")

def _contains_any_positive(lines, keywords):
    # 第一遍：收集含排除标记 + 含关键词的行（这些是"被排除的诊断"）
    # 第二遍：在剩余行中找含关键词但不含排除标记的行（这些是"阳性诊断"）
    # 只有第二遍找到才返回 True
```

这解决了"排除脑出血"被误提取为"脑出血诊断"的 bug。

---

## 六、finding 后处理管道

### 6.1 postprocess_findings

#### 标签归一化

把旧式 finding_type 映射到四值枚举：

```
reasonable → ok
unreasonable → issue
to_verify → insufficient
compliant → ok
potentially_inappropriate → issue
compliant_incomplete → needs_plan
insufficient_info → insufficient
```

#### 语义 gate

用正则检测标签与文本的不一致：
- `_STRONG_ISSUE_IN_NEEDS_PLAN`：needs_plan 里含"禁忌冲突""明确不推荐"等强 issue 语言 → 升级为 issue
- `_INSUFFICIENT_INDICATORS`：任何类型里含"信息不足""无法判定" → 降为 insufficient
- `_NEGATION_IN_ISSUE`：issue 里含"未见冲突""不足以判定" → 降为 needs_plan 或 insufficient

#### plan-gap recovery（Phase 5+ 修复）

当一个 finding 被标为 insufficient，但推理文本同时满足：
- 存在"闭环方向已存在 / 计划已存在 / 有恢复意向 / 择期加用"等信号
- 存在"时间窗口不具体 / 缺少具体时间 / 需进一步明确"等信号
- 有可执行的 recommendation 文本

→ 恢复为 `needs_plan`，risk_level 提升到 medium，confidence 至少 0.45。

这解决了"恢复方向已有但不够具体"被错误压成 insufficient 的问题。对卒中出血后恢复计划评价尤其关键。

### 6.2 aggregate_findings

#### 四桶分拣

| 桶 | 上限 | 说明 |
| --- | --- | --- |
| issue | 3 | 明确不合理 |
| needs_plan | 5 | 有方向但不够具体 |
| insufficient | 5 | 缺信息 |
| ok | 仅计数 | 合理 |

#### 证据 gate

对非平台 finding 执行分层证据要求：

| finding_type + risk_level | 需要什么证据 | 不足时怎么办 |
| --- | --- | --- |
| issue / high | medication + case + kb | 降为 needs_plan / medium |
| issue / medium | case + kb | 降为 needs_plan / medium |
| issue / low | case 或 kb | 降为 needs_plan / low |
| needs_plan / * | case | 降为 insufficient |

**平台 finding（带 `_source_unit` 标签）跳过所有证据 gate。**

#### 去重

同一个 `dedupe_key`（rule_id 或 unit_name::checkpoint_id）在同一桶内只保留一个，合并 evidence_spans（上限 3）和 recommendations（上限 3）。

#### 跨桶冲突裁决

同一 medication + dedupe scope 同时出现在 issue 和 needs_plan 里 → 保留 issue（较高严重性优先），合并 needs_plan 进 issue 的 `merged_from`。

---

## 七、当前 v1.1.0 的 reasoning_schema 完整结构

### clinical_intent（临床意图）
用于缺血性卒中住院病例药学点评，先判断住院期抗栓主线是否对路，再聚焦真实出血后恢复与二级预防闭环是否具体可执行，形成少而精、医生可仿写的结构化结论。

### logic_notes（核心逻辑说明）
示范版按临床思路收敛为两条主线：
- 一是住院期抗栓主线与过渡
- 二是出血后恢复与二级预防闭环

对活动性出血病例，不机械追问是否已带药，而是重点看停药、保护、责任门诊、监测和恢复时间窗口是否写清。若恢复方向已存在但不够具体，优先给 `needs_plan`，而不是 `insufficient`。

### Unit 1: stroke0413_v11_antithrombotic_course（住院期抗栓主线与过渡）

- **unit_type**: review
- **task_template**: 请按卒中住院药学点评思路，只判断住院期抗栓主线是否与卒中病因和病程阶段匹配，以及是否完成了从强化阶段到口服抗栓方案的合理过渡。不要讨论消化道出血后的恢复计划，也不要把房颤资料未写清本身当作错误。
- **policy_notes**:
  1. 缺血性卒中且无明确心源性证据时，以抗血小板为主通常合理
  2. 若存在大血管闭塞/狭窄、症状波动或造影提示脑供血差，短期强化抗栓后再过渡到口服方案，可判 pass 或 needs_plan
  3. 只有当抗栓主线明显与病因不匹配，或强化抗栓长期叠加且无临床理由时才判 issue
  4. 不要因为文书没写 CHA2DS2-VASc、HAS-BLED、CYP2C19 等就机械给 insufficient
- **section_selectors**:
  - required: orders, daily_progress_note, medication_adjustment
  - optional: stroke_assessment, diagnostic_report, imaging_report, consultation_note
- **fact_selectors**:
  - required: medications, medication_timeline, medication_changes, stroke_type
  - optional: af_present, diagnoses, procedures
- **checkpoints**:
  - AT-01: 住院期抗栓主线是否与缺血性卒中病因和阶段匹配，并完成了从强化阶段到口服抗栓方案的合理过渡（severity: 不合理）
- **completion_policy**: all_checkpoints_required=true, allow_insufficient_info=true, missing_evidence_action=downgrade_to_insufficient

### Unit 2: stroke0413_v13_rebalance_closure（出血后恢复与二级预防闭环）

- **unit_type**: review
- **task_template**: 请从临床药师交班和出院带教的角度，只围绕一条完整临床链条判断：在真实消化道出血或其他实质性出血线索出现后，是否完成了"及时停用高风险抗栓-给予抑酸/止血保护-交代恢复抗栓及二级预防的时间窗口、责任门诊和复评监测"的可执行闭环。若病历已经写明恢复方向、责任门诊和监测项目，但缺少具体时间点或恢复门槛，优先判 needs_plan。不要把这条临床链条拆成两条重复结论。
- **policy_notes**:
  1. 若病例没有真实消化道出血或其他实质性出血线索，判 na
  2. 若已及时停用高风险抗栓并给予PPI/抑酸保护，且出院计划写明"消化内科就诊、出血稳定后择期加用抗血小板/降脂/降压药物、定期监测、神经内科随诊"，但没有具体时间窗口或稳定标准，判 needs_plan
  3. 只有在已出现真实出血却仍持续高危叠加抗栓，或完全没有保护与恢复思路时才判 issue
  4. 活动性出血阶段暂未带抗栓/调脂药物本身不等于 issue
  5. 不要把"计划不够具体"夸大成严重不合理
- **section_selectors**:
  - required: daily_progress_note, medication_adjustment, orders, discharge_summary, nursing_note
  - optional: adverse_event_summary, consultation_note, lab_report
- **fact_selectors**:
  - required: adverse_events, complications, lab_results, medication_timeline, medication_changes, followup_plan, discharge_plan_summary, discharge_medications, medications
  - optional: gi_bleeding_event, stroke_type
- **checkpoints**:
  - RC-01: 若已出现消化道出血或其他实质性出血线索，是否形成了可执行的"停高风险抗栓-抑酸/止血保护-恢复抗栓及二级预防闭环"方案，并明确了责任门诊、复评监测和恢复时间窗口/门槛（severity: 不合理）
- **completion_policy**: all_checkpoints_required=true, allow_insufficient_info=true, missing_evidence_action=downgrade_to_insufficient

---

## 八、已遇到的问题与已落地的修复

### 问题 1：卒中分型被误判为脑出血

**现象**：病历中"可排除脑出血""除外出血性脑卒中"等鉴别诊断文本被误提取为阳性诊断，导致 stroke_type 被错误设为 hemorrhagic。

**根因**：extract_clinical_facts_v1 的诊断分类逻辑没有排除语义过滤。只要文本中出现"脑出血"关键词，不管前面是否有"排除""除外"等修饰，都会被当作阳性。

**修复**（commit 6a702dd）：在诊断分类前增加两遍扫描——第一遍收集"含排除标记 + 含关键词"的行（标记为排除诊断），第二遍在剩余行中找真正的阳性诊断。只有不在排除集合里的关键词命中才计为阳性。

**影响范围**：所有 clinical_case skill 的卒中分型判定。

### 问题 2：needs_plan 被平台后处理压成 insufficient

**现象**：skill reasoning 明确表达了"恢复方向已有，但时间窗/门槛不具体"，finding_type 应该是 needs_plan。但经过 postprocess_findings 后被降为 insufficient。

**根因**：平台后处理的"语义 gate"用了过于宽泛的 insufficient 指标正则，把"不够具体"误认为"信息不足"。

**修复**（commit bdf90b9）：在 postprocess_findings 末尾新增 `_recover_needs_plan_from_reasoning` 函数。当 finding 被标为 insufficient，但推理文本同时包含"闭环方向已存在"和"时间窗口不具体"两类信号时，恢复为 needs_plan。这是一个窄范围的 heuristic recovery，只在同时满足方向存在 + 具体性缺失时触发。

**影响范围**：所有 clinical_case skill 中涉及"计划存在但不够具体"判断的 finding。

### 问题 3：skill run routing 失败

**现象**：某些 clinical_case skill 在 /skills/{id}/run 点击创建运行会报 Failed to fetch。

**根因**：routing 逻辑直接读 skills 表的 runtime_adapter 字段，但某些 skill 的这个字段为空（历史数据或 backfill 未覆盖）。没有 fallback 到 skill_versions 的 runtime_adapter。

**修复**（commit b7c91b7）：新增 `_load_skill_route_meta` 函数，通过 `LATERAL JOIN` 同时取 skill 基础信息和最新版本的 runtime_adapter / runtime_mode，并用 `_normalize_runtime_adapter` 做标准化和 fallback。应用到 create_skill_run、create_skill_run_stream、get_skill_run_detail 四处。

**影响范围**：所有 skill run 的创建和详情查看。

---

## 九、当前最新 run 的诊断结论

### run_id: 020a5088-9060-4274-b76b-3e7f2d3f9567

- skill: 卒中用药点评0413 v1.1.0
- 病例: 脑卒中0447210_韩吉华
- status: success
- duration: 112 秒
- model: MiniMax-M2.5

### 输出

只有 1 条 finding：

- **finding_type**: needs_plan
- **risk_level**: medium
- **confidence**: 0.76
- **来源 unit**: stroke0413_v13_rebalance_closure（出血后恢复与二级预防闭环）
- **checkpoint**: RC-01
- **结论**: 出院计划已包含消化内科就诊、择期加用抗血小板药物、定期监测、神经内科随诊等要素，但缺少恢复抗栓的具体时间窗口或出血稳定的评估标准
- **建议**: 建议在出院小结中明确：1) 消化内科随访的具体时间（如出院后1-2周内）；2) 出血稳定的评估标准（如连续3天无黑便/呕血、血红蛋白稳定、胃液潜血转阴）；3) 恢复抗血小板的时机（如稳定后1-2周门诊评估后开始）

### Unit 1（住院期抗栓主线与过渡）怎么了？

经查证：
- Unit 1 **确实被执行了**（load_skill_version 检测到 reasoning_units > 0 → reasoning_mode = platform_prompt → run_reasoning_units 对两个 unit 都跑了 LLM）
- Unit 1 的 LLM 对 checkpoint AT-01 返回了 `result = "pass"` 或 `"na"`
- 按代码逻辑（line 740-741），pass / na **不生成 finding，静默跳过**
- 所以 Unit 1 不是被 suppress / timeout / 没运行 —— 它是跑了但 LLM 判为通过

对这份韩吉华病例来说，LLM 判定"抗栓主线合理"可能是正确的：该病例确实完成了"替罗非班强化 → 停替罗非班 → 双抗 → 出血后停药"的过渡。真正的问题点在出血后恢复计划的具体性上。

---

## 十、当前核心未解决问题

### 10.1 per-unit outcome 不可见

当前架构的一个关键缺陷：**pass 和 na 的 unit 产出完全不进入任何持久化或展示路径**。

- finding 表只存 issue / needs_plan / insufficient 三种
- trace_json 里只有 LLM 调用的 meta（task name, model），不含 per-unit 的 result / reasoning
- 前端 run detail 页只展示最终 findings，不展示"某个 unit 判了 pass"
- 调试时完全看不到 Unit 1 到底返回了什么

这导致：
- 开发者无法确认 pass 是"真的合理"还是"LLM 偷懒判了 pass"
- 临床专家无法 review 每个评审点的具体判断
- Skill 调优缺少 per-unit 级别的反馈信号

### 10.2 Skill 内容没有源码化

当前 v1.1.0 的 reasoning_schema、section_schema、facts_contract、clinical_intent、logic_notes **主要存在数据库里**，不在 git 仓库中。

这意味着：
- 版本演化不可审计（不知道 v1.0.0 → v1.1.0 改了什么）
- 其他 AI / 人无法完整复现 skill 的迭代过程
- 无法做 diff / review / rollback
- 不利于模板化和医生仿写

### 10.3 只有一份真实病例

当前数据库里的多个"脑卒中用药点评"case 实际上都指向同一份文档：脑卒中0447210_韩吉华.docx。没有第二份不同的卒中病例来验证 skill 的泛化能力。

### 10.4 authoring 对医生不够友好

当前 skill authoring 的方式是：
1. 写 reasoning_units JSON（task_template / policy_notes / section_selectors / fact_selectors / checkpoints）
2. 看 run 结果
3. 调整 JSON
4. 重新 run

这对工程师还能忍，但对临床医生/药师来说不现实。缺少：
- 从临床蓝图直接转化为 reasoning_units 的结构化工具
- 预览"这个 unit 会选到哪些 sections / facts"的可视化
- per-unit 的 dry-run 能力

### 10.5 LLM 调用不录入 trace

run_reasoning_units 的 LLM 调用（httpx.post 直接调用）不通过 `get_llm_client().call_structured()`，因此不会被记录到 `state["llm_events"]` 里。trace_json 中只能看到 extract_segment_facts 和 generate_report 的 LLM 事件，看不到推理层的 LLM 调用。

这导致调试时无法从 trace 中看到：
- 每个 unit 的 prompt 实际内容
- LLM 的原始返回
- token 用量
- 延迟分布

---

## 十一、一句话总结

平台底座（Phase 1-6 canonical metadata + package substrate + clinical bundle runtime + unified trace）是成立的。当前的核心问题不在 runtime 框架，而在：**reasoning_units 的 pass/na 结果不可观测** + **skill 内容没有源码化** + **只有一份真实病例** + **authoring 方式对非工程师不可用**。这些问题的解决不需要推翻平台架构，但需要在 per-unit observability、skill artifact serialization、authoring UX 三个方向上做针对性工作。
