# Run 2 Feedback to Codex

## 1. 说明

本文件不是完整的 Run 2 虚拟运行记录。  
它只收录“第二执行人反馈里真正能驱动 bundle / event_graph / gate review 收敛”的部分。

边界：

- 来源是第二执行人的 distilled feedback 摘要，而不是完整 Run 2 文档全文
- 该反馈捕获于上一轮 bundle / event_graph 修订之后、当前这一轮 schema 收敛之前
- 不回灌 L1 / L2 / L3 / L4 / L5 的大段工作过程
- 只保留：
  - 与 golden / Run 1 的不一致项
  - 脆弱一致项
  - 歧义点清单

## 2. 与 golden / Run 1 的不一致项

### 2.1 Case A `STROKE-LVO-01`

- `golden`: `pass` (`medium`)
- `Run 1 / Codex`: `pass`
- `Run 2 / 第二执行人`: `needs_review`

根因摘要：

- hybrid signal `hemodynamic_or_revascularization_plan_documented` 的证据在当前 `case-a-event-graph.json` 的 `source_citations` 中不够直接
- 第二执行人没有从现有 citation 中看到足以稳定支持以下任一项的原文：
  - 建议支架 / 搭桥
  - 明确补液扩容
  - 避免低灌注的具体管理计划

建议的两条修法：

1. 修 `event_graph`
   - 给 `evt_a_006` / `evt_a_007` 补入真实存在的“进一步管理计划”原文引用
2. 修 `hybrid signal` prompt
   - 放宽 `hemodynamic_or_revascularization_plan_documented` 的真值边界
   - 让“已完成 DSA + 已明确存在重度 LVO/狭窄评估路径”本身可以构成 `true`

当前需要做的不是同时走两条，而是明确选一条，否则 Case A 的这个分歧会持续存在。

## 3. 脆弱一致项

以下项目虽然 Run 1 / Run 2 / provisional golden 当前一致，但一致性本身并不稳，不能直接当作“bundle 已稳定”：

### 3.1 Case B `STROKE-DAPT-01`

- 当前一致：`issue`
- 脆弱原因：
  - 第二执行人认为规则本身存在缺口
  - 缺少 `short DAPT due to bleed -> needs_review` 分支
  - 现在的“全员一致”更像是被同一条偏硬规则约束出来的结果

### 3.2 Case B `STROKE-GP-01`

- 当前一致：`pass`
- 脆弱原因：
  - 第二执行人的 hybrid 投票是 `2/3` 边缘通过
  - `gp2b3a_indication_supported` 对“加强抗血小板”这类中文病程短语的判据仍偏模糊

### 3.3 Case B `STROKE-GP-02`

- 当前一致：`pass`
- 脆弱原因：
  - provisional golden 给的是 `medium`
  - 第二执行人对这个 `medium` 的来源与边界不够清楚
  - `episode_has_medication_class()` 的语义仍可能影响重复执行结果

### 3.4 Case B `STROKE-BLEED-02`

- 当前一致：`issue`
- 脆弱原因：
  - 家属拒绝后出院的场景下，`insufficient` 也可能是合理结果
  - 目前 bundle 强制把它压成 `issue`，稳定性不算高

## 4. 精简 verdict 对照表

| case | check_id | golden | run_1 | run_2 | 状态 |
| --- | --- | --- | --- | --- | --- |
| A | `STROKE-TYPE-01` | `pass` | `pass` | `pass` | stable |
| A | `STROKE-DAPT-01` | `pass` | `pass` | `pass` | stable |
| A | `STROKE-LVO-01` | `pass` | `pass` | `needs_review` | divergence |
| A | `STROKE-LIPID-01` | `pass` | `pass` | `pass` | stable |
| B | `STROKE-DAPT-01` | `issue` | `issue` | `issue` | fragile_agreement |
| B | `STROKE-GP-01` | `pass` | `pass` | `pass` | fragile_agreement |
| B | `STROKE-GP-02` | `pass` | `pass` | `pass` | fragile_agreement |
| B | `STROKE-BLEED-02` | `issue` | `issue` | `issue` | fragile_agreement |

## 5. 歧义点清单（12 条）

### 5.1 🔴 规则 / schema 级别

#### #1 `dual_antiplatelet_duration_days` 的 day 计数约定未锁定

- Case A 恰好卡在阈值边缘
- 如果 day 计数方式变化，`STROKE-DAPT-01` 的结论就可能变化

#### #5 `STROKE-DAPT-01` 缺少 `short DAPT due to bleed -> needs_review` 分支

- 当前 Case B 被迫落到 `issue`
- 第二执行人明确认为这在临床语义上不够准确

#### #6 `followup_plan` 的 L1 最小 schema 未定义

- `STROKE-BLEED-02.required_facts` 已经引用 `followup_plan`
- 但 L1 手工 facts 规范里没有把它画成稳定字段

### 5.2 🟡 可重复性风险

#### #2 hybrid signal 的信息源边界不清

- 第二执行人不确定 hybrid signal 应仅看 `event_graph.source_citations`
- 还是允许回原始病例全文补证据

#### #3 `hemodynamic_or_revascularization_plan_documented` 的证据强度标尺不清

- 这是 Case A `STROKE-LVO-01` 分歧的直接根因

#### #4 `gp2b3a_indication_supported` 对“加强抗血小板”短语的判据偏模糊

- 现在能支持 `pass`
- 但需要更明确的文字边界，避免不同执行人理解不一致

#### #8 `dual_antiplatelet_regimen` 的断点粒度不清

- pre-bridge 的短暂 DAPT 暴露要不要并入 canonical regimen
- 目前仍依赖执行人对“主窗口”的解释

#### #9 `episode_has_medication_class()` 的语义不够明确

- 是按 members-based 判断
- 还是按 time-overlap 判断
- 这会直接影响 `STROKE-GP-02`

### 5.3 🟢 低优先级

#### #7 派生 PPI 三事件的发射约定未锁定

- `ppi_started_after_bleed`
- `ppi_iv_after_bleed`
- `ppi_infusion_after_bleed`

需要明确是“能发几个发几个”，还是“最小集合即可”。

#### #10 `kb_must_specify_time_window` 的 runtime 行为未落细

- 现在只是 verification rule 上的标志位
- 还没形成真正可执行的 runtime 约束

#### #11 派生事件的 graph 落地 worked example 缺失

- `required_event_types -> event_graph` 虽然已经成契约
- 但还缺一份更机械化的 worked example

#### #12 `agreed.json` 中 `confidence = medium` 的 Gate 2 计入方式未明确

- 当前 Gate 2 只按一致项做对照
- 但 `medium` 项要不要降权、单列、或只算 provisional，目前没有进一步规则

## 6. 建议的处理顺序

### 6.1 在下一轮 bundle / schema 收敛前优先处理

- #1 `dual_antiplatelet_duration_days` 的 day 计数约定
- #5 `STROKE-DAPT-01` 缺失 `needs_review` 分支
- #6 `followup_plan` 的 L1 最小 schema
- #3 `hemodynamic_or_revascularization_plan_documented` 的证据边界

### 6.2 在 Gate Review 前补清

- #2 hybrid signal 信息源边界
- #4 `gp2b3a_indication_supported` 中文短语判据
- #8 regimen 断点粒度
- #9 `episode_has_medication_class()` 语义
- #12 `confidence = medium` 的 Gate 2 处理

### 6.3 可放到后续 runtime/示例层补足

- #7 PPI 三事件发射约定
- #10 `kb_must_specify_time_window` runtime 行为
- #11 派生事件 worked example

## 7. 当前结论

这份反馈包最重要的意义不是“Run 2 有没有大体通过”，而是：

- 它指出了 Case A 真正出现的一处可复现分歧
- 它指出了 Case B 中 4 项“看似一致、其实脆弱”的结果
- 它把第二执行人在独立运行时遇到的 12 条歧义压缩成了可直接修改的待办清单

因此下一步最合理的动作不是回看整份 Run 2 工作过程，而是优先用这份反馈包去修：

- bundle 的规则边界
- event_graph 的证据锚点
- gate review 对“脆弱一致”的表述
