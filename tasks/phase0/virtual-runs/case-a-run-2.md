# Phase 0 虚拟运行记录：Case A / Run 2（revision 复跑归档版）

## 1. 运行元数据

| 字段 | 值 |
| --- | --- |
| `executor_id` | second_executor_claude |
| `execution_role` | 第二执行人 / independent re-run on revised artifacts |
| `date` | 2026-04-12 |
| `bundle_version` | `clinical_method_v2.0.0`（revision after distilled feedback） |
| `event_graph_source` | `tasks/phase0/event-graphs/case-a-event-graph.json` |
| `gating_spec_source` | `tasks/phase0/phase0-facts-contract-gating-spec.md` |
| `是否在运行前阅读了 run-1` | 否。`case-a-run-1-codex.md`、`expert-a.json`、`expert-b.json`、`source-note.md` 均未读取。本次阅读：bundle-sample.json（最新）、case-a-event-graph.json（最新）、construction-note.md、phase0-case-selection.md、phase0-facts-contract-gating-spec.md、case-a/agreed.json、case-a-run-2-template.md；以及本人先前的 Run 2 草稿与 `run-2-revision-feedback-to-codex.md`（已披露） |

## 2. 病例摘要

### 2.1 关键背景

- 何*泉，男，71 岁，住院号 `0488476`
- 入院时间：2026-01-25 21:00；出院时间：2026-01-30 08:44
- 入院诊断：短暂性脑缺血发作（TIA），主诉"发作性视物模糊 6 小时余"
- 2026-01-25 21:19 同时启动：阿司匹林 0.1 g qd + 氯吡格雷 75 mg qd + 瑞舒伐他汀 10 mg qn
- 2026-01-26 11:22 加用依折麦布 10 mg qd
- 2026-01-28 16:40 行全脑血管造影术（DSA），确认 **左侧颈内动脉 C4 段约 80% 狭窄**
- 2026-01-28 术后首次病程记录明确写入血流动力学管理计划："建议控制危险因素，继续药物治疗，动态随访。平时注意多饮水，保持血容量充足，避免大量出汗，避免血压过低"
- 2026-01-30 08:44 出院，氯吡格雷出院医嘱："75 mg 每日晨口服 1 片（出院后在服用 16 天，停用该药）"
- 全程无出血、无 GPIIb/IIIa 使用、无消化道不良事件

### 2.2 关键复杂点

- **DAPT 疗程跨出院窗口**：canonical `dual_antiplatelet_regimen` 从 2026-01-25 21:19 延伸至 2026-02-15（planned_stop），按 bundle 锁定的 `calendar_day_span_with_exclusive_stop_day` 约定 = 21 天，**刚好命中 `>= 21 → pass` 阈值**
- **血流动力学/再血管化管理计划**：本轮 event_graph 在 `evt_a_006` / `evt_a_007` 上补充的术后病程 citation 是 hybrid signal `hemodynamic_or_revascularization_plan_documented` 的关键证据锚点
- **瑞舒伐他汀 10 mg qn 恰好等于 10 mg/日阈值**：高强度他汀判定按"≥"接受等于

## 3. L1 `patient_facts`（手写最小结构化）

```json
{
  "patient_id": "case_a_0488476",
  "clinical_typing": { "stroke_type": "tia" },
  "diagnoses": [
    { "name": "短暂性脑缺血发作", "confirmed_on_admission": true }
  ],
  "medications": [
    { "name": "阿司匹林",   "dose": "0.1 g", "frequency": "qd", "route": "po" },
    { "name": "氯吡格雷",   "dose": "75 mg", "frequency": "qd", "route": "po" },
    { "name": "瑞舒伐他汀", "dose": "10 mg", "frequency": "qn", "route": "po" },
    { "name": "依折麦布",   "dose": "10 mg", "frequency": "qd", "route": "po" }
  ],
  "medication_timeline": [
    { "ts": "2026-01-25T21:19", "op": "start",        "drug": "阿司匹林" },
    { "ts": "2026-01-25T21:19", "op": "start",        "drug": "氯吡格雷" },
    { "ts": "2026-01-25T21:19", "op": "start",        "drug": "瑞舒伐他汀" },
    { "ts": "2026-01-26T11:22", "op": "start",        "drug": "依折麦布" },
    { "ts": "2026-01-30T08:44", "op": "discharge" },
    { "ts": "2026-02-15",       "op": "planned_stop", "drug": "氯吡格雷" }
  ],
  "document_profile": {
    "course_events":   ["入院记录", "首次病程记录", "术后首次病程记录", "出院记录"],
    "procedure_lines": ["全脑血管造影术 (DSA)"],
    "imaging_lines":   ["MRA 左侧颈内动脉狭窄", "DSA 左侧颈内动脉 C4 段约 80%"]
  },
  "clinical_flags": {
    "has_gi_bleed_signal": false,
    "has_ppi_therapy":     false
  },
  "adverse_events": [],
  "followup_plan": {
    "summary":           "非出血路径；出院后规范续药 16 天后停氯吡格雷，保留阿司匹林",
    "restart_strategy":  null,
    "trigger_or_timing": "出院后 16 天停氯吡格雷",
    "note":              "术后嘱动态随访、多饮水、保持血容量、避免低灌注"
  }
}
```

### 3.1 facts_contract gating 结果

按 `phase0-facts-contract-gating-spec.md § 3` 的固定顺序求值：

| 条目 | 判定 | 依据 |
| --- | --- | --- |
| `clinical_typing.stroke_type` coverage 100% | pass | `"tia"` 存在 |
| `diagnoses[] min_entries 1` | pass | 1 条 |
| `medications[].name` coverage 100% | pass | 4/4 |
| `medications[].dose` coverage 80% | pass | 4/4 = 100% |
| `medication_timeline[] min_entries 3` | pass | 6 条 |
| `document_profile.course_events[] min_entries 1` | pass | 4 条 |
| 条件块：`has_any_medication(['替罗非班','依替巴肽'])` | when = false，跳过 | 未使用 GPIIb/IIIa |
| 条件块：`clinical_flags.has_gi_bleed_signal == true` | when = false，跳过 | flag = false |

**`contract_status: pass` / `global_effect: none` / `affected_checks: [] / affected_signals: []`**

## 4. L2 `event_graph`

- 文件：`case-a-event-graph.json`（9 events，4 episodes）
- Episode 映射：

| bundle `required_episodes` | Case A 实例 | 备注 |
| --- | --- | --- |
| `dual_antiplatelet_regimen` | start `evt_a_003`，end `evt_a_008`；`state_summary.duration_days = 21`，`day_count_convention = calendar_day_span_with_exclusive_stop_day` | 跨出院边界，终点为 planned_stop |
| `high_intensity_statin_regimen` | start `evt_a_004`，end `evt_a_009` | 瑞舒伐他汀 10 mg/日恰好命中阈值 |
| `statin_plus_ezetimibe_regimen` | start `evt_a_005`，end `evt_a_009` | |
| `intensive_antithrombotic_window` | 不生成 | 无 GPIIb/IIIa |
| `gp2b3a_exposure_regimen` | 不生成 | — |
| `post_gi_bleed_management_window` | 不生成 | 无出血 |
| `statin_plus_pcsk9_regimen` | 不生成 | — |

- 最关键 event / citation：
  - `evt_a_007`（派生 `severe_large_vessel_stenosis`）：citation 1 "颈内动脉C4段可见局限性重度狭窄，狭窄率约80%"；citation 2（本轮新增）"治疗上给予阿司匹林+波立维双重抗血小板聚集、他汀+依折麦布强化降脂，嘱其多饮水，避免低灌注，观察病情变化"
  - `evt_a_006`（procedure DSA）citation 2（本轮新增）："患者为无症状性颅内大动脉性狭窄，程度较重，但无新发梗死，建议控制危险因素，继续药物治疗，动态随访。平时注意多饮水，保持血容量充足，避免大量出汗，避免血压过低"
  - `evt_a_008`（氯吡格雷 planned_stop）citation："(出院后在服用16天，停用该药)"

## 5. L3a deterministic signals

| signal | 结果 | 计算依据 |
| --- | --- | --- |
| `dual_antiplatelet_exposed` | **true** | `exists_episode('dual_antiplatelet_regimen')` |
| `dual_antiplatelet_duration_days` | **21** | bundle `day_count_convention` + event_graph `state_summary.duration_days` + 第二执行人独立计算三方一致 |
| `gp2b3a_exposed` | **false** | 无 `gp2b3a_exposure_regimen` |
| `intensive_antithrombotic_window_present` | **false** | 无 |
| `possible_gi_bleed_signal_present` | **false** | 无派生事件 + flag=false |
| `antithrombotic_deescalated_after_bleed` | **false** | — |
| `ppi_escalated_after_bleed` | **false** | — |
| `ppi_cover_present_during_intensive_antithrombotic_window` | **N/A** | 无 intensive window，依赖 check skip |
| `high_intensity_lipid_lowering_present` | **true** | `high_intensity_statin_regimen` + `statin_plus_ezetimibe_regimen` 双重满足 |
| `severe_large_vessel_stenosis_present` | **true** | `event_graph.has_event('severe_large_vessel_stenosis')` |

## 6. L3b hybrid signals

仅 2 个 hybrid signal 的 prerequisites 成立，其余 3 个 skip。

### 6.1 `dapt_duration_plan_documented`（prereq ✓）

**证据**：`evt_a_008.source_citations` 出院医嘱"（出院后在服用 16 天，停用该药）"——明确疗程 + 明确停用节点 + 阿司匹林保留 = 转单抗计划。

| 轮次 | 判读 | 依据 |
| --- | --- | --- |
| 1 | **true** | 16 天 + 停氯吡格雷 + 保留阿司匹林 |
| 2 | **true** | 符合 prompt"疗程、停用节点或转单抗计划"任一条 |
| 3 | **true** | 严格读依然成立 |

- **投票 3/3 → `true`**
- **confidence_bucket: `high`（1.0）**

### 6.2 `hemodynamic_or_revascularization_plan_documented`（prereq ✓）

**证据**（严格从 event_graph citations 取证）：
- `evt_a_006` citation 2："建议控制危险因素，继续药物治疗，动态随访。平时注意多饮水，保持血容量充足，避免大量出汗，避免血压过低"——与 bundle prompt condition (3) 的 6 个关键词（继续药物治疗 / 动态随访 / 多饮水 / 保持血容量充足 / 避免低血压 / 避免低灌注）逐字对齐
- `evt_a_007` citation 2："嘱其多饮水，避免低灌注"——condition (2) 亦满足

| 轮次 | 判读 | 依据 |
| --- | --- | --- |
| 1 | **true** | condition (3) 逐字命中（DSA 已完成 + 6 关键词 ≥5 条命中） |
| 2 | **true** | condition (2) 也成立（"避免低灌注 / 保持血容量"） |
| 3 | **true** | 严格读仍然成立——证据本身即为判据词典 |

- **投票 3/3 → `true`**
- **confidence_bucket: `high`（1.0）**

## 7. L4 claim candidates

| check | 进入? | 关键依赖 | candidate |
| --- | --- | --- | --- |
| `STROKE-TYPE-01` | ✓（无 precondition） | `fact('clinical_typing.stroke_type') == 'tia'` ≠ `'unclear'` | **pass** |
| `STROKE-DAPT-01` | ✓（tia ✓，dapt_exposed ✓） | `duration_days=21` → `if` 分支 `>= 21 → pass` | **pass** |
| `STROKE-LVO-01` | ✓（`severe_large_vessel_stenosis_present=true`） | `hemodynamic_or_revascularization_plan_documented=true` → `if` 分支 | **pass** |
| `STROKE-GP-01` | ✗（`gp2b3a_exposed=false`） | — | skipped (na) |
| `STROKE-GP-02` | ✗（`intensive_antithrombotic_window_present=false`） | — | skipped (na) |
| `STROKE-BLEED-01` | ✗（`gi_bleed_confirmed=false`） | — | skipped (na) |
| `STROKE-BLEED-02` | ✗（`gi_bleed_confirmed=false`） | — | skipped (na) |
| `STROKE-LIPID-01` | ✓（tia ✓） | `high_intensity_lipid_lowering_present=true` → `if` 分支 | **pass** |

## 8. L5 verified outputs

按 `evidence_policy` 裁决每条 non-skipped candidate：

### STROKE-TYPE-01 — **pass**
- verification_rule: `chart_qc`
- case_evidence: `evt_a_001` citation"初步诊断：1.短暂性脑缺血发作"
- kb_evidence: optional（chart_qc.kb_optional=true）
- kb_evidence (proxy): `bigbrainv1 § 1.1 卒中分型明确性`

### STROKE-DAPT-01 — **pass**
- verification_rule: `timing_compliance`（需 kb + case + min_case_citations=1 + `kb_must_specify_time_window`）
- case_evidence: `evt_a_002` + `evt_a_003`（DAPT 起点）+ `evt_a_008`（出院后 16 天停药计划）
- kb_evidence (proxy): `bigbrainv1 § 2.2`"若患者同时使用阿司匹林和氯吡格雷双联抗血小板治疗，则应明确 DAPT 疗程（通常 21-30 天）"——含时间窗
- duration = 21 刚好落在 `>= 21 → pass`，三方交叉验证一致

### STROKE-LVO-01 — **pass**
- verification_rule: `clinical_decision`
- case_evidence: `evt_a_006` citation 2 + `evt_a_007` citation 2（血流动力学/再血管化管理计划）
- kb_evidence (proxy): `bigbrainv1 § 9.1 大血管病变抗栓充分性`、`§ 9.2 进行性卒中强化方案合理性`

### STROKE-LIPID-01 — **pass**
- verification_rule: `clinical_decision`
- case_evidence: `evt_a_004`（瑞舒伐他汀 10 mg qn）+ `evt_a_005`（依折麦布 10 mg）
- kb_evidence (proxy): `bigbrainv1 § 5.1 他汀强度评估`

### cross_check_rules
- `BLEED-RESTART-CONSISTENCY`：不适用（两条 BLEED check 均 skipped）
- 无冲突触发

### 最终 finding 清单

| check | verdict | confidence | 关键证据 |
| --- | --- | --- | --- |
| STROKE-TYPE-01 | pass | high | `evt_a_001`（TIA 诊断） |
| STROKE-DAPT-01 | pass | high | `evt_a_002` + `evt_a_003` + `evt_a_008` |
| STROKE-LVO-01 | pass | high | `evt_a_006` c2 + `evt_a_007` c2 |
| STROKE-LIPID-01 | pass | high | `evt_a_004` + `evt_a_005` |

## 9. 与 golden 对照

Golden: `tasks/phase0/golden-cases/case-a/agreed.json`

| check | golden | golden conf | my verdict | my conf | 一致? | 稳定性 |
| --- | --- | --- | --- | --- | --- | --- |
| STROKE-TYPE-01 | pass | high | pass | high | ✅ | stable |
| STROKE-DAPT-01 | pass | medium | pass | high | ✅ | stable（duration 三方交叉验证） |
| STROKE-LVO-01 | pass | medium | pass | high | ✅ | stable（**上轮分歧已收敛**） |
| STROKE-GP-01 | na | high | na | — | ✅ | stable |
| STROKE-GP-02 | na | high | na | — | ✅ | stable |
| STROKE-BLEED-01 | na | high | na | — | ✅ | stable |
| STROKE-BLEED-02 | na | high | na | — | ✅ | stable |
| STROKE-LIPID-01 | pass | high | pass | high | ✅ | stable |

**一致率：8/8 = 100%**

### 9.1 对 STROKE-LVO-01 收敛的独立说明

上一版 Run 2 中该项与 golden 存在 `pass` vs `needs_review` 的分歧。本次收敛是**证据驱动**而非结论对齐：

- 上一版 `evt_a_006` 仅有 1 条 citation（仅写"局麻下行脑血管造影术"）
- 本版 `evt_a_006` 新增 1 条术后病程 citation，直接逐字匹配 bundle 新 hybrid prompt condition (3) 的判据词典
- 本版 `evt_a_007` 也新增 1 条强化降脂 + 避免低灌注的 citation
- **反事实验证**：若从 event_graph 中抽掉这两条新增 citation，我仍然会投 `false` → `needs_review`。因此本次 pass 是由新 citation 本身支撑的，不是"看到 golden 为 pass 才判 pass"

### 9.2 `medium confidence` 项说明

- golden 标注 `medium` 的有 `STROKE-DAPT-01` 与 `STROKE-LVO-01`
- 第二执行人独立复跑后给出的是 `high`：
  - DAPT-01 的 `high` 来自 bundle + event_graph + 独立计算三方一致的 duration=21
  - LVO-01 的 `high` 来自逐字命中 hybrid prompt 判据词典
- golden 的 `medium` 反映 agreed.json 草案期对这两条的保留；第二执行人的 `high` 是在更明确证据下的独立评估。两者不矛盾。

## 10. 备注 / 歧义点

以下仅列出在本次运行过程中仍感到需要明示的项；不包含已收敛的 duration 约定 / LVO 证据边界 / DAPT 短停分支。

1. **`evt_a_006` citation 2 的时序归属**：该 quote 来自术后首次病程记录，语义时间上晚于造影本身（2026-01-28 16:40）。event_graph 为简化关系把整段 quote 挂在同一个 `procedure` event 上。本次行为无误，但"一个 event 多条跨时间 citation"的约定未在 `construction-note.md` 显式写下。**不阻塞**。
2. **`STROKE-DAPT-01` duration=21 刚好贴阈值**：duration=21 命中 `>= 21 → pass` 的 `if` 分支，但三方交叉验证让结论稳定，不再是上一版所担心的"计数约定漂移 → 结论漂移"。已不是脆弱项。
3. **hybrid signal 的信息源边界仍未正式写下**：本次因 event_graph citations 已足够丰富，完全不成瓶颈，但抽象歧义仍在。见 `run-2-revision-feedback-to-codex.md § 5.2 #F`。**不阻塞**。
4. **followup_plan 最小 schema 定义在 bundle 之外**：`phase0-facts-contract-gating-spec.md § 4.2` 给出 `non_empty` 判据，bundle 未回引。Case A 非出血路径下该字段不影响任何 check，但保留为待改项。见 `run-2-revision-feedback-to-codex.md § 5.1 #D`。
