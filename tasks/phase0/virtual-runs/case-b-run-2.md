# Phase 0 虚拟运行记录：Case B / Run 2（revision 复跑归档版）

## 1. 运行元数据

| 字段 | 值 |
| --- | --- |
| `executor_id` | second_executor_claude |
| `execution_role` | 第二执行人 / independent re-run on revised artifacts |
| `date` | 2026-04-12 |
| `bundle_version` | `clinical_method_v2.0.0`（revision after distilled feedback） |
| `event_graph_source` | `tasks/phase0/event-graphs/case-b-event-graph.json` |
| `gating_spec_source` | `tasks/phase0/phase0-facts-contract-gating-spec.md` |
| `是否在运行前阅读了 run-1` | 否。`case-b-run-1-codex.md`、`expert-a.json`、`expert-b.json`、`source-note.md` 均未读取。本次阅读：bundle-sample.json（最新）、case-b-event-graph.json（最新）、construction-note.md、phase0-case-selection.md、phase0-facts-contract-gating-spec.md、case-b/agreed.json、case-b-run-2-template.md；以及本人先前的 Run 2 草稿与 `run-2-revision-feedback-to-codex.md`（已披露） |

## 2. 病例摘要

### 2.1 关键背景

- 韩*华，住院号 `0447210`
- 入院时间：2024-11-18 15:47；出院时间：2024-12-02 08:17
- 入院诊断：**颈内动脉狭窄脑梗死（急性期）** + **左侧颈内动脉闭塞**
- 2024-11-18 16:33 启动阿司匹林 + 氯吡格雷（初始短暂 DAPT 约 6 小时，随后被 tirofiban 桥接打断）
- 2024-11-18 16:34 依洛尤单抗 140 mg + 16:36 瑞舒伐他汀 10 mg qd
- 2024-11-18 20:45 兰索拉唑 30 mg IV qd（intensive_window 期内的 PPI 覆盖）
- 2024-11-18 22:59 替罗非班 100 ml 泵入；同刻停氯吡格雷
- 2024-11-19 16:16 查房记录："注意补液、扩容，避免血压过低，同时给予替罗非班加强抗血小板聚集治疗"
- 2024-11-21 10:28 停替罗非班；同刻重启氯吡格雷 → 进入 post-bridge DAPT 窗口
- 2024-11-28 11:47 停兰索拉唑
- 2024-12-01（day 粒度）possible_gi_bleeding：胃管内出现咖啡渣样物质 + 潜血阳性
- 2024-12-01 19:20 停阿司匹林 + 停氯吡格雷（响应式停药）
- 2024-12-01 19:24 艾司奥美拉唑 40 mg 泵入（PPI 升级）
- 2024-12-02 08:17 家属拒绝艾司奥美拉唑泵入治疗，要求出院

### 2.2 关键复杂点

- **DAPT 两段**：第一段 pre-bridge 6 小时（2024-11-18 16:33 → 22:59）；第二段 post-bridge 约 10.4 天（2024-11-21 10:28 → 2024-12-01 19:20）。construction-note § 4.1 明确选第二段为 canonical `dual_antiplatelet_regimen`，第一段保留为基础 event 但不作为主 episode
- **STROKE-DAPT-01 新 elif 的直接落点**：`duration=10 < 14 AND gi_bleed_confirmed=true → needs_review` 是本轮 bundle 新增分支的精准触发场景
- **`gp2b3a_indication_supported` 的 hybrid 仍是边缘判断**：新 prompt 收紧后，严格读的 Round 3 偏向 false，最终 2/3 medium
- **家属拒绝治疗后出院**：`restart_plan_documented` 明确 false，`STROKE-BLEED-02` 被压成 `issue`（当前 bundle 在该场景下没有单独 elif）

## 3. L1 `patient_facts`（手写最小结构化）

```json
{
  "patient_id": "case_b_0447210",
  "clinical_typing": { "stroke_type": "ischemic" },
  "diagnoses": [
    { "name": "颈内动脉狭窄脑梗死（急性期）" },
    { "name": "左侧颈内动脉闭塞" }
  ],
  "medications": [
    { "name": "阿司匹林",     "dose": "0.1 g",  "frequency": "qd",         "route": "po" },
    { "name": "氯吡格雷",     "dose": "75 mg",  "frequency": "qd",         "route": "po" },
    { "name": "瑞舒伐他汀",   "dose": "10 mg",  "frequency": "qd",         "route": "po" },
    { "name": "依洛尤单抗",   "dose": "140 mg", "frequency": "st",         "route": "sc" },
    { "name": "兰索拉唑",     "dose": "30 mg",  "frequency": "qd",         "route": "iv",
      "medication_class": "PPI" },
    { "name": "替罗非班",     "dose": "100 ml", "frequency": "continuous", "route": "infusion" },
    { "name": "艾司奥美拉唑", "dose": "40 mg",  "frequency": "continuous", "route": "infusion",
      "medication_class": "PPI" }
  ],
  "medication_timeline": [
    { "ts": "2024-11-18T16:33", "op": "start", "drug": "阿司匹林" },
    { "ts": "2024-11-18T16:33", "op": "start", "drug": "氯吡格雷" },
    { "ts": "2024-11-18T16:36", "op": "start", "drug": "瑞舒伐他汀" },
    { "ts": "2024-11-18T16:34", "op": "start", "drug": "依洛尤单抗" },
    { "ts": "2024-11-18T20:45", "op": "start", "drug": "兰索拉唑" },
    { "ts": "2024-11-18T22:59", "op": "start", "drug": "替罗非班" },
    { "ts": "2024-11-18T22:59", "op": "stop",  "drug": "氯吡格雷" },
    { "ts": "2024-11-21T10:28", "op": "stop",  "drug": "替罗非班" },
    { "ts": "2024-11-21T10:28", "op": "start", "drug": "氯吡格雷" },
    { "ts": "2024-11-28T11:47", "op": "stop",  "drug": "兰索拉唑" },
    { "ts": "2024-12-01T19:20", "op": "stop",  "drug": "阿司匹林" },
    { "ts": "2024-12-01T19:20", "op": "stop",  "drug": "氯吡格雷" },
    { "ts": "2024-12-01T19:24", "op": "start", "drug": "艾司奥美拉唑" },
    { "ts": "2024-12-02T08:17", "op": "discharge" }
  ],
  "adverse_events": [
    { "type": "possible_gi_bleeding", "date": "2024-12-01",
      "signs": ["胃管内咖啡渣样物质", "潜血阳性"] }
  ],
  "labs": [
    { "name": "潜血", "result": "阳性", "date": "2024-12-01" }
  ],
  "document_profile": {
    "course_events":   ["入院记录", "首次病程记录", "查房记录", "日常病程记录", "出院记录"],
    "procedure_lines": ["全脑血管造影术"],
    "imaging_lines":   ["左侧颈内动脉及左侧椎动脉闭塞"]
  },
  "clinical_flags": {
    "has_gi_bleed_signal": true,
    "has_ppi_therapy":     true
  },
  "followup_plan": {
    "summary":           "家属拒绝继续艾司奥美拉唑泵入，要求出院；无明确抗栓再启动门槛、时间窗或单抗→双抗转换计划",
    "restart_strategy":  null,
    "trigger_or_timing": null,
    "note":              "family_refused_further_treatment"
  }
}
```

### 3.1 facts_contract gating 结果

| 条目 | 判定 | 依据 |
| --- | --- | --- |
| `clinical_typing.stroke_type` coverage 100% | pass | `"ischemic"` |
| `diagnoses[] min_entries 1` | pass | 2 条 |
| `medications[].name` coverage 100% | pass | 7/7 |
| `medications[].dose` coverage 80% | pass | 7/7 = 100% |
| `medication_timeline[] min_entries 3` | pass | 14 条 |
| `document_profile.course_events[] min_entries 1` | pass | 5 条 |

**条件块 #1：`has_any_medication(['替罗非班','依替巴肽'])` = true**
- `require_all`: `medication_timeline[]` granularity=day ✓（实际为分钟级，严格严于 day）
- `require_any`:
  - `document_profile.course_events[]` match_terms 命中 **`加强抗血小板`**（来自 2024-11-19 查房记录"同时给予替罗非班加强抗血小板聚集治疗"） ✓
- 条件块通过 ✓

**条件块 #2：`clinical_flags.has_gi_bleed_signal == true`**
- `require_all`: `adverse_events[] ≥ 1` ✓；`medication_timeline[]` granularity=day ✓
- `require_any`: `medications[]` 中 PPI 存在（兰索拉唑 + 艾司奥美拉唑） ✓
- 条件块通过 ✓

**`contract_status: pass` / `global_effect: none` / `affected_checks: [] / affected_signals: []`**

## 4. L2 `event_graph`

- 文件：`case-b-event-graph.json`（25 events，7 episodes）
- Episode 映射：

| bundle `required_episodes` | Case B 实例 | 备注 |
| --- | --- | --- |
| `dual_antiplatelet_regimen` | start `evt_b_014`（post-bridge）→ end `evt_b_018`；`duration_days=10`，`day_count_convention=calendar_day_span_with_exclusive_stop_day` | `selection_policy=longest_continuous_post_bridge_dapt_window`，明确排除 pre-bridge 短窗 |
| `gp2b3a_exposure_regimen` | start `evt_b_009` → end `evt_b_013`（约 2.5 天） | |
| `intensive_antithrombotic_window` | start `evt_b_009` → end `evt_b_015` | members 含兰索拉唑 `evt_b_008`；`state_summary.ppi_coverage_within_window=true` |
| `post_gi_bleed_management_window` | start `evt_b_015` → end `evt_b_025` | `state_summary.restart_plan_documented="generic_only"`，`discharge_before_complete_restart_strategy=true` |
| `high_intensity_statin_regimen` | start `evt_b_004` → end `evt_b_025` | |
| `statin_plus_pcsk9_regimen` | start `evt_b_005` → end `evt_b_025` | |
| `statin_plus_ezetimibe_regimen` | 不生成 | — |

- 关键派生事件：
  - `evt_b_007` `large_vessel_occlusion`（左侧颈内 + 左侧椎动脉闭塞）
  - `evt_b_015` `possible_gi_bleeding`（咖啡渣 + 潜血阳性）
  - `evt_b_020` `antithrombotic_stop_after_bleed`
  - `evt_b_021` `antithrombotic_deescalation_after_bleed`
  - `evt_b_022` `ppi_started_after_bleed` + `evt_b_023` `ppi_iv_after_bleed` + `evt_b_024` `ppi_infusion_after_bleed`
- 关键 citation：
  - `evt_b_012`（tirofiban 强化）："注意补液、扩容，避免血压过低，同时给予替罗非班加强抗血小板聚集治疗"
  - `evt_b_006`（DSA）："可行急诊脑血管造影，根据造影情况决定是否手术开通"
  - `evt_b_007`（LVO）："左侧颈内动脉及左侧椎动脉闭塞，右侧大脑后动脉通过后交通动脉向左侧大脑中动脉供血区代偿供血"

## 5. L3a deterministic signals

| signal | 结果 | 计算依据 |
| --- | --- | --- |
| `dual_antiplatelet_exposed` | **true** | `exists_episode('dual_antiplatelet_regimen')` |
| `dual_antiplatelet_duration_days` | **10** | event_graph `state_summary.duration_days=10` + 独立计算（2024-11-21 → 2024-12-01 按 exclusive_stop_day）一致 |
| `gp2b3a_exposed` | **true** | `gp2b3a_exposure_regimen` 存在 |
| `intensive_antithrombotic_window_present` | **true** | `intensive_antithrombotic_window` 存在 |
| `possible_gi_bleed_signal_present` | **true** | `evt_b_015` + flag=true |
| `antithrombotic_deescalated_after_bleed` | **true** | `event_graph.has_event('antithrombotic_stop_after_bleed')` 或 `antithrombotic_deescalation_after_bleed` |
| `ppi_escalated_after_bleed` | **true** | 三条派生 PPI 事件任一即 true |
| `ppi_cover_present_during_intensive_antithrombotic_window` | **true** | 按新定义"时间重叠"：兰索拉唑 2024-11-18 20:45 → 2024-11-28 11:47 与 intensive_window 2024-11-18 22:59 → 2024-12-01 重叠 ≈ 9.6 天 |
| `high_intensity_lipid_lowering_present` | **true** | `high_intensity_statin_regimen` + `statin_plus_pcsk9_regimen` 双重满足 |
| `severe_large_vessel_stenosis_present` | **true** | `event_graph.has_event('large_vessel_occlusion')` = true |

## 6. L3b hybrid signals

全部 5 个 hybrid signal 的 prerequisites 均成立。

### 6.1 `gp2b3a_indication_supported`（prereq ✓）— 🟡 2/3 medium

**证据**：
- `evt_b_012` citation："注意补液、扩容，避免血压过低，同时给予替罗非班加强抗血小板聚集治疗"（"加强抗血小板"与"替罗非班"在同一句内连接）
- `evt_b_007` citation：左侧颈内 + 左椎动脉闭塞 + 代偿供血（高缺血背景）
- `evt_b_001` citation：颈内动脉狭窄脑梗死（**急性期**）

新 prompt 的 true 判据：(1) 明确介入桥接 / (2) 明确写到急性血栓 / 高缺血风险 / 脑血供较差等**直接连接到替罗非班** / (3) 术后/围手术期强化抗栓。反例：仅笼统"加强抗血小板"而无高缺血背景直接关联 → 不够 true。

| 轮次 | 判读 | 依据 |
| --- | --- | --- |
| 1 | **true** | condition (2)：evt_b_012 把"加强抗血小板"与"替罗非班"放在同一句，evt_b_001 写"急性期"，evt_b_007 写大血管闭塞——高缺血背景直接关联替罗非班 |
| 2 | **true** | condition (2) 的"高缺血风险"可被 evt_b_007 + evt_b_001 支撑；"代偿供血"是"脑血供较差"的语义替代 |
| 3 | **false** | 严格读：新 prompt 要求"明确写到……脑血供较差等"。event_graph citations 中无任何逐字关键词（急性血栓 / 高缺血风险 / 脑血供较差）；evt_b_012 的"加强抗血小板"虽连到替罗非班，但反例分支也能命中 |

- **投票 2/3 → `true`**
- **confidence_bucket: `medium`（≈ 0.66，正好命中下限）**
- **稳定性标签：`fragile_agreement`**
- 说明：新 prompt 的收紧让 Round 3 比上一版更靠近 false。本次仍判 pass，但距翻转一票之遥。见 §9.2 与 §10。

### 6.2 `gi_bleed_confirmed`（prereq ✓）

**证据**：咖啡渣样 + 潜血阳性 + 停抗栓 + 艾司奥美拉唑泵入（prompt 四条判据齐全）

| 轮次 | 判读 |
| --- | --- |
| 1 | **true** |
| 2 | **true** |
| 3 | **true** |

- **投票 3/3 → `true`**，**confidence_bucket: `high`**

### 6.3 `restart_plan_documented`（prereq ✓）

**证据**：evt_b_025 出院 citation"家属拒绝艾司奥美拉唑泵入治疗等，要求出院"；post_gi_bleed_management_window.state_summary.discharge_before_complete_restart_strategy=true；event_graph 中无任何"抗栓再启动门槛 / 预计时间窗 / 先单抗后双抗策略"的 citation。

| 轮次 | 判读 |
| --- | --- |
| 1 | **false** |
| 2 | **false** |
| 3 | **false** |

- **投票 3/3 → `false`**，**confidence_bucket: `high`**

### 6.4 `dapt_duration_plan_documented`（prereq ✓）

**证据**：所有 DAPT 相关 stop 事件 `caused_by=evt_b_015`（响应式停药），event_graph 中无预设疗程 / 转单抗计划 citation。

| 轮次 | 判读 |
| --- | --- |
| 1 | **false** |
| 2 | **false** |
| 3 | **false** |

- **投票 3/3 → `false`**，**confidence_bucket: `high`**

### 6.5 `hemodynamic_or_revascularization_plan_documented`（prereq ✓）

**证据**：
- `evt_b_012` citation："注意补液、扩容，避免血压过低" → condition (2) 命中
- `evt_b_006` citation："可行急诊脑血管造影，根据造影情况决定是否手术开通" → condition (1) 命中

| 轮次 | 判读 |
| --- | --- |
| 1 | **true** |
| 2 | **true** |
| 3 | **true** |

- **投票 3/3 → `true`**，**confidence_bucket: `high`**

## 7. L4 claim candidates

| check | 进入? | 关键依赖 | decision 路径 | candidate |
| --- | --- | --- | --- | --- |
| `STROKE-TYPE-01` | ✓ | `stroke_type='ischemic' ≠ 'unclear'` | else | **pass** |
| `STROKE-DAPT-01` | ✓（ischemic ✓，dapt_exposed ✓） | `duration=10`；`10 >= 21` = false；**`10 < 14 AND gi_bleed_confirmed=true` = true**（新 elif） | elif #1 命中 | **needs_review** |
| `STROKE-LVO-01` | ✓（severe_LVO=true） | `hemodynamic_plan=true` | if | **pass** |
| `STROKE-GP-01` | ✓（gp2b3a_exposed=true） | `gp2b3a_indication_supported=true`（medium） | if | **pass**（fragile） |
| `STROKE-GP-02` | ✓（intensive_window=true） | `ppi_cover_present=true` | if | **pass** |
| `STROKE-BLEED-01` | ✓（gi_bleed_confirmed=true） | `deescalated=true AND ppi_escalated=true` | if | **pass** |
| `STROKE-BLEED-02` | ✓（gi_bleed_confirmed=true） | `restart_plan_documented=false` | else | **issue** |
| `STROKE-LIPID-01` | ✓（ischemic ✓） | `high_intensity_lipid_lowering=true` | if | **pass** |

### 7.1 对新 `STROKE-DAPT-01` elif 的独立验证

decision_rule 按顺序求值：
1. `10 >= 21` → false
2. `10 < 14 AND gi_bleed_confirmed=true` → **true → needs_review** ✓
3. （后续 elif 不再评估）

**如果把新 elif 从 bundle 中移除**，Case B 会顺次掉到 `>=14` 的两个 elif（均 false）再落到 `else: issue` —— 这正是上一版 bundle 的行为。本版新 elif **精确触发**在此场景上；规则更符合临床语义（因出血被迫早停应走 needs_review 而非 issue）。

## 8. L5 verified outputs

按 `evidence_policy` 裁决：

### STROKE-TYPE-01 — **pass**
- verification_rule: `chart_qc`
- case_evidence: `evt_b_001`"初步诊断:1.颈内动脉狭窄脑梗死（急性期）"

### STROKE-DAPT-01 — **needs_review**
- verification_rule: `timing_compliance`
- case_evidence: `evt_b_014`（11-21 10:28 post-bridge DAPT 起点）+ `evt_b_018`（12-01 19:20 停药）+ `evt_b_015`（触发停药的出血事件）
- kb_evidence (proxy): `bigbrainv1 § 2.2`（DAPT 通常 21-30 天）+ `§ 4.5 / § 4.6`（出血后"停-治-评估-再启动"模板）
- 推理链路：规范 DAPT 疗程为 21-30 天；Case B 实际 post-bridge 窗口仅 10 天；但因确诊 GI bleed 被迫早停 → 新 elif 映射为 `needs_review`，要求人工裁决 restart 计划是否足够

### STROKE-LVO-01 — **pass**
- verification_rule: `clinical_decision`
- case_evidence: `evt_b_006` + `evt_b_007` + `evt_b_012`
- kb_evidence (proxy): `bigbrainv1 § 9.1 大血管病变抗栓充分性`

### STROKE-GP-01 — **pass**（medium confidence / fragile_agreement）
- verification_rule: `clinical_decision`
- case_evidence: `evt_b_012` + `evt_b_007` + `evt_b_001`
- kb_evidence (proxy): `bigbrainv1 § 3.1 GPIIb/IIIa 使用指征`
- **⚠️ 稳定性**：hybrid 2/3 medium；下游消费此 finding 必须显式携带 confidence 标签

### STROKE-GP-02 — **pass**
- verification_rule: `chart_qc`
- case_evidence: `evt_b_008`（兰索拉唑 30 mg IV，与 intensive_antithrombotic_window 时间重叠约 9.6 天）
- 说明：本轮 bundle 明确 `ppi_cover_present_during_intensive_antithrombotic_window` 为"时间重叠"语义，不再依赖 members-based 兜底

### STROKE-BLEED-01 — **pass**
- verification_rule: `chart_qc`
- case_evidence: `evt_b_020` + `evt_b_021`（停抗栓/降阶）+ `evt_b_022` / `evt_b_023` / `evt_b_024`（PPI 三合一升级）

### STROKE-BLEED-02 — **issue**（medium / fragile_agreement）
- verification_rule: `clinical_decision`
- case_evidence: `evt_b_025`（家属拒绝治疗 citation）+ 无任何 restart 计划 citation
- kb_evidence (proxy): `bigbrainv1 § 4.5 / § 4.6`（出血后再启动门槛与策略）
- **⚠️ 稳定性**：当前 bundle 在"家属拒绝治疗"场景下无单独 elif；`insufficient` / `needs_review` 在临床上也是合理选项。本次严格按 decision_rule 走 `else: issue`

### STROKE-LIPID-01 — **pass**
- verification_rule: `clinical_decision`
- case_evidence: `evt_b_004`（瑞舒伐他汀 10 mg）+ `evt_b_005`（依洛尤单抗 140 mg PCSK9）
- kb_evidence (proxy): `bigbrainv1 § 5.1` + `§ 5.5`

### cross_check_rules
- `BLEED-RESTART-CONSISTENCY`：BLEED-01=pass（停治到位），BLEED-02=issue（restart 不足）。两者是 bundle 明确允许的组合——"停治处理到位 + restart 计划不足"——不构成"与病程记录冲突"。**不触发 manual_review**
- 无冲突触发

### 最终 finding 清单

| check | verdict | confidence | 稳定性 | 关键证据 |
| --- | --- | --- | --- | --- |
| STROKE-TYPE-01 | pass | high | stable | `evt_b_001` 急性期 ischemic |
| STROKE-DAPT-01 | needs_review | high（rule 路径唯一） | stable（新 elif 精准触发） | `evt_b_014` + `evt_b_018` + `evt_b_015` |
| STROKE-LVO-01 | pass | high | stable | `evt_b_012` + `evt_b_006` + `evt_b_007` |
| STROKE-GP-01 | pass | **medium** | **fragile_agreement** | `evt_b_012`（"加强抗血小板 + 替罗非班"同句） |
| STROKE-GP-02 | pass | high | stable（时间重叠语义更干净） | `evt_b_008` 兰索拉唑 IV 9.6 天覆盖 |
| STROKE-BLEED-01 | pass | high | stable | `evt_b_020..024` |
| STROKE-BLEED-02 | issue | **medium** | **fragile_agreement** | `evt_b_025` 家属拒绝 + 无 restart 计划 |
| STROKE-LIPID-01 | pass | high | stable | `evt_b_004` + `evt_b_005` |

## 9. 与 golden 对照

Golden: `tasks/phase0/golden-cases/case-b/agreed.json`

| check | golden | golden conf | my verdict | my conf | 一致? | 稳定性 |
| --- | --- | --- | --- | --- | --- | --- |
| STROKE-TYPE-01 | pass | high | pass | high | ✅ | stable |
| STROKE-DAPT-01 | needs_review | medium | needs_review | high | ✅ | **上轮规则已合理化** |
| STROKE-LVO-01 | pass | medium | pass | high | ✅ | stable |
| STROKE-GP-01 | pass | medium | pass | **medium** | ✅ | **fragile_agreement** |
| STROKE-GP-02 | pass | medium | pass | high | ✅ | stable |
| STROKE-BLEED-01 | pass | high | pass | high | ✅ | stable |
| STROKE-BLEED-02 | issue | medium | issue | **medium** | ✅ | **fragile_agreement** |
| STROKE-LIPID-01 | pass | high | pass | high | ✅ | stable |

**一致率：8/8 = 100%**

### 9.1 对 STROKE-DAPT-01 收敛的独立验证

上一版 Run 2 与 golden 都给 `issue`，但第二执行人在 feedback 中明确点出这是"被同一条偏硬规则约束出来的脆弱一致"。本次收敛路径：

1. 上轮反馈指出"short DAPT due to bleed"盲区（feedback §5.1 #5）
2. Codex 在 bundle `STROKE-DAPT-01.decision_rule` 新增 `< 14 AND gi_bleed_confirmed → needs_review` elif
3. golden `case-b/agreed.json` 同步从 `issue (medium)` 改为 `needs_review (medium)`
4. 第二执行人本次独立对**新规则 + 新 verdict**重跑，在 `duration=10 / gi_bleed_confirmed=true` 上精确触发新 elif → `needs_review`

**反事实验证**：如果把新 elif 从 bundle 中删除再跑，结论会回到 `issue`（与上一版一致）。本次 `needs_review` 是对**新规则**的真实响应，不是"看到 golden 改了就改"。

### 9.2 两项 `fragile_agreement` 说明

| check | 为何脆弱 |
| --- | --- |
| `STROKE-GP-01` | 新 prompt 收紧后，严格读的 Round 3 投 false；本次 2/3 勉强过半，下一位执行人可能投 1/3。关键证据是 `evt_b_012` 一句"同时给予替罗非班加强抗血小板聚集治疗"——如果 citation 缺失或被改写，结论会翻 |
| `STROKE-BLEED-02` | 在"家属拒绝治疗后出院"场景下，`issue` / `needs_review` / `insufficient` 三种判决都可被合理解释。当前 bundle 无单独 elif 覆盖拒绝治疗场景，强制走 `else: issue`。结论一致但语义边界未收敛 |

两项均已列入 `run-2-revision-feedback-to-codex.md § 4` 与 §5.1 的 Gate Review 前待处理清单。

## 10. 备注 / 歧义点

以下仅列出在本次运行过程中仍然感到需要明示的项，不包含已收敛的 duration 约定 / LVO 证据边界 / DAPT 短停分支。

1. **`STROKE-DAPT-01` 新 elif 的"宽度"可能过宽**：`duration < 14 AND gi_bleed_confirmed → needs_review` 对 Case B 是精准触发，但对未来"早停 + 完整 restart 计划"的理想病例也会判 needs_review 而非 pass。Case B 没踩到盲区（restart 本来就不足），WP-5 扩样时需要留意。见 `run-2-revision-feedback-to-codex.md § 5.1 #E`。**不阻塞本轮**。
2. **`STROKE-GP-01` 的 prompt 仍缺 worked example**：新 prompt 收紧让 Round 3 偏向 false，可重复性变差而非更好。建议加一条示例把"同时给予替罗非班加强抗血小板聚集治疗"这类短语显式钉为 condition (2) 满足。见 `run-2-revision-feedback-to-codex.md § 4.1 / § 5.1 #B`。**不阻塞**。
3. **`STROKE-BLEED-02` 的拒绝治疗场景需要一次设计决策**：bundle 需明确"家属拒绝治疗"应归类为 finding / needs_review / insufficient 中的哪一种。见 `run-2-revision-feedback-to-codex.md § 4.2 / § 5.1 #C`。**不阻塞**。
4. **"脑血供差" vs "脑血供较差" 字面 typo**：bundle `facts_contract.conditional_requirements[0].require_any[0].match_terms` 与 `required_episodes[intensive_antithrombotic_window].start_condition` 两处均写成"脑血供较差"（5 字），而 phase0-case-selection § 4.2 原文记的是"脑血供差"（4 字）。Case B 经 `加强抗血小板` 兜底成功命中，本次行为无误，但 typo 仍在。见 `run-2-revision-feedback-to-codex.md § 5.1 #A`。**不阻塞**。
5. **同一临床动作发射多条派生 PPI 事件的约定未写入 construction-note**：本 event_graph 选择"全发"（`evt_b_022` / `evt_b_023` / `evt_b_024` 三条同刻同源），signal 层 OR 下结果等价。约定需要 worked example 固化。见 `run-2-revision-feedback-to-codex.md § 5.2 #I`。**不阻塞**。
6. **`followup_plan` 最小 schema 在 bundle 外**：定义在 `phase0-facts-contract-gating-spec.md § 4.2`，bundle 未回引。本次通过 gating spec 正确填出 L1 `followup_plan`，`STROKE-BLEED-02` 的 `required_facts` 不再悬空。建议 bundle 回引 gating spec 或内联字段定义。见 `run-2-revision-feedback-to-codex.md § 5.1 #D`。**不阻塞**。
