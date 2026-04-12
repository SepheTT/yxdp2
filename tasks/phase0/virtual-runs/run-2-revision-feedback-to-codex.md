# Run 2 Revision Feedback to Codex

## 1. 说明

本文件是第二执行人对 **Run 2 复跑（Codex 根据上轮 distilled feedback 完成一轮 bundle / event_graph 修订之后）**的收敛反馈。

边界：

- 捕获自第二执行人基于当前最新文件独立完成的 Run 2 复跑
- 不包含完整 L1 / L2 / L3 / L4 / L5 工作过程
- 只保留：
  - 上一轮 4 个核心收敛诉求的达成情况
  - 当前 verdict 对照表
  - 剩余的脆弱一致项
  - 剩余的歧义点清单
  - 推荐的下一步动作

## 2. 上一轮 4 个核心收敛诉求的达成情况

### 2.1 Case A `STROKE-LVO-01` 分歧

- `status`: `resolved`
- 收敛路径：
  - `case-a-event-graph.json` 在 `evt_a_006` / `evt_a_007` 补入术后病程 citation
  - `hemodynamic_or_revascularization_plan_documented` prompt 补入“已完成 DSA + 继续药物治疗 / 动态随访 / 多饮水 / 保持血容量 / 避免低血压”条件
- 第二执行人复跑结果：`pass`

### 2.2 Case B `STROKE-DAPT-01` 规则合理化

- `status`: `resolved`
- 收敛路径：
  - `duration < 14 AND gi_bleed_confirmed == true -> needs_review`
- 第二执行人复跑结果：`needs_review`
- `agreed.json` 已同步为 `needs_review`

### 2.3 `dual_antiplatelet_duration_days` 日数约定

- `status`: `resolved`
- 当前已在三处锁定：
  - bundle signal 的 `day_count_convention`
  - event graph `state_summary.duration_days`
  - `construction-note.md`

### 2.4 `followup_plan` 最小 schema

- `status`: `usable_but_distributed`
- 当前可用
- 但定义仍主要位于 gating spec，而非 bundle 自身

## 3. 当前 verdict 对照表

| case | check_id | golden | golden_conf | run_2_revision | status |
| --- | --- | --- | --- | --- | --- |
| A | `STROKE-TYPE-01` | `pass` | `high` | `pass` | `stable` |
| A | `STROKE-DAPT-01` | `pass` | `medium` | `pass` | `stable` |
| A | `STROKE-LVO-01` | `pass` | `medium` | `pass` | `resolved` |
| A | `STROKE-LIPID-01` | `pass` | `high` | `pass` | `stable` |
| B | `STROKE-TYPE-01` | `pass` | `high` | `pass` | `stable` |
| B | `STROKE-DAPT-01` | `needs_review` | `medium` | `needs_review` | `resolved` |
| B | `STROKE-LVO-01` | `pass` | `medium` | `pass` | `stable` |
| B | `STROKE-GP-01` | `pass` | `medium` | `pass` | `fragile_agreement` |
| B | `STROKE-GP-02` | `pass` | `medium` | `pass` | `stable` |
| B | `STROKE-BLEED-01` | `pass` | `high` | `pass` | `stable` |
| B | `STROKE-BLEED-02` | `issue` | `medium` | `issue` | `fragile_agreement` |
| B | `STROKE-LIPID-01` | `pass` | `high` | `pass` | `stable` |

结论：

- 当前 `16/16` 与 provisional golden 一致
- 没有新的 blocking divergence

## 4. 剩余脆弱一致项

### 4.1 Case B `STROKE-GP-01`

- 当前仍是 `2/3 true`
- 风险点：
  - 仍依赖对“加强抗血小板”与替罗非班是否直接关联的解释
- 建议：
  - 在 prompt 中补 worked example

### 4.2 Case B `STROKE-BLEED-02`

- 当前一致为 `issue`
- 但“家属拒绝治疗 + 未形成 restart 计划就出院”的场景，仍可能被另一位执行人解释为 `needs_review` 或 `insufficient`
- 这是当前唯一仍需设计决策的 finding 边界项

## 5. 剩余歧义点清单

### 5.1 Gate Review 前建议收敛

- `#A` “脑血供差” vs “脑血供较差” 术语不一致
- `#B` `STROKE-GP-01` prompt worked example
- `#C` `STROKE-BLEED-02` 的家属拒绝治疗场景如何定性
- `#D` `followup_plan` 最小 schema 是否要在 bundle 层显式引用
- `#G` Gate 2 对 `confidence = medium` 的计入规则

### 5.2 可后移

- `#E` `STROKE-DAPT-01` 对“早停 + 完整 restart 计划”是否应回到 `pass`
- `#F` hybrid signal 是否允许回查原始 docx
- `#H` `kb_must_specify_time_window` 的 runtime 行为
- `#I` PPI 三派生事件的发射约定

## 6. 推荐的下一步动作

### 6.1 现在就可直接吸收

- 修正“脑血供差”术语
- 在 `STROKE-GP-01` prompt 中加入 worked example
- 明确 Gate 2 中 `medium` 项的记账规则
- 在 bundle 顶层显式引用 `facts_contract_gating_spec`

### 6.2 需要设计拍板

- `STROKE-BLEED-02` 在“家属拒绝治疗 + restart plan 缺失”场景下应继续保持 `issue`，还是调整为 `needs_review` / `insufficient`

## 7. 当前结论

- Phase 0 Gate Review 可以启动
- 当前没有新的 blocking issue
- 但在最终 Gate Review 关闭前，仍建议至少处理：
  - `STROKE-GP-01` worked example
  - `STROKE-BLEED-02` 边界决策
  - Gate 2 对 `medium` 项的记账规则
