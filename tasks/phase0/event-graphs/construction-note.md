# WP-3 Event Graph 构建说明

## 1. 目的

本说明解释 `case-a-event-graph.json` 与 `case-b-event-graph.json` 的手工构建规则。

它的职责不是重复 bundle，而是回答 4 个问题：

1. 哪些 event 直接来自病历事实，哪些是 WP-3 合成的派生 event
2. `required_episodes` 在两份病例里分别如何落成 episode
3. 当病例时间线存在冲突或不完整时，采用什么收敛规则
4. 为什么这些 event graph 足以支撑后续 `signal_defs` 的时序查询

---

## 2. 总体规则

### 2.1 事件类型分两层

- 基础事件类型：
  - `diagnosis`
  - `medication_start`
  - `medication_stop`
  - `medication_change`
  - `lab_result`
  - `procedure`
  - `discharge`

- 派生事件类型：
  - 直接来自 bundle 顶层的 `required_event_types`
  - 本轮样板实际使用了：
    - `possible_gi_bleeding`
    - `antithrombotic_stop_after_bleed`
    - `antithrombotic_deescalation_after_bleed`
    - `ppi_started_after_bleed`
    - `ppi_iv_after_bleed`
    - `ppi_infusion_after_bleed`
    - `severe_large_vessel_stenosis`
    - `large_vessel_occlusion`

规则：

- 如果某个事件能直接从医嘱、病程、检验单抄出来，优先落成基础事件
- 如果某个事件是供 signal 直接消费的“临床语义事件”，按 `required_event_types` 落成派生事件

### 2.2 timestamp_confidence 使用规则

- `exact`
  - 医嘱开始/停止时间
  - 带具体签字时间的病程记录
  - 精确到分钟的出院时间

- `day`
  - 只精确到日期的检验结果
  - 病程内容与医嘱时间不完全对齐、但可确定发生在同一天的事件
  - 文本来源互相矛盾时，为避免伪精确采用 `day`

本轮没有使用 `week` 或 `relative`。

### 2.3 Episode 命名规则

- 与 bundle `required_episodes` 对应的 episode，`episode_id` 必须保持完全一致
- 为了让 `duration_days_of_episode('dual_antiplatelet_regimen')` 这类 computation 可以直接命中，本轮不额外加后缀

### 2.4 DAPT 日数约定

- 本轮 `dual_antiplatelet_duration_days` 统一采用：
  - `calendar_day_span_with_exclusive_stop_day`
- 含义：
  - `start_event` 所在日期记为第 1 天
  - 若 `end_event` 是 `medication_stop` / `planned_stop`，该日期视为首个不再暴露日，不计入持续天数
- 因此：
  - Case A 的 `2026-01-25 -> 2026-02-15 planned_stop` 记为 `21` 天
  - Case B 的 `2024-11-21 -> 2024-12-01 stop` 记为 `10` 天

---

## 3. Case A 构建规则

## 3.1 关键选择

- `dual_antiplatelet_regimen`
  - 不是只算住院 5 天
  - 明确延续到出院医嘱中“氯吡格雷继续服用 16 天后停药”的计划终点
  - 因为 `STROKE-DAPT-01` 需要验证的是完整疗程时间窗，而不是纯住院天数

- `high_intensity_statin_regimen`
  - 由 `瑞舒伐他汀 10mg` 直接成立

- `statin_plus_ezetimibe_regimen`
  - 在 `依折麦布 10mg` 加入后成立

- `severe_large_vessel_stenosis`
  - 以 `2026-01-28 16:40` DSA 的 `80% 狭窄` 为确证事件
  - 不用 1 月 26 日 MRA 做严重狭窄确证，因为 MRA 只提示狭窄，不给百分比
  - 同时把术后首次病程中“建议控制危险因素，继续药物治疗，动态随访……保持血容量充足，避免血压过低”补入 citation，供 `STROKE-LVO-01` 的 hybrid signal 稳定取证

## 3.2 为什么这样足够

Case A 的 event graph 主要服务 4 个判断：

- `dual_antiplatelet_duration_days`
- `severe_large_vessel_stenosis_present`
- `high_intensity_lipid_lowering_present`
- `statin_plus_ezetimibe_regimen`

它们都可以直接从当前 event / episode 组合读出，不需要再回原文做时序判断。

---

## 4. Case B 构建规则

## 4.1 关键选择

- `dual_antiplatelet_regimen`
  - Case B 存在两个 DAPT 窗口：
    - `2024-11-18 16:33` 到 `2024-11-18 22:59` 的短暂起始窗口
    - `2024-11-21 10:28` 到 `2024-12-01 19:20` 的较长窗口
  - 本轮 canonical episode 选择第二个窗口
  - 原因：它是最长连续窗口，且真正进入了后续 GI bleed 风险路径
  - 第一段短窗不删除，仍保留为基础 event，但不作为 `dual_antiplatelet_duration_days` 的主 episode

- `intensive_antithrombotic_window`
  - 从 `替罗非班` 开始时起算
  - 覆盖 `替罗非班暴露 -> 停替罗非班 -> 再启 DAPT 且病程仍强调高缺血/出血风险` 的整段窗口
  - 该窗口在 `possible_gi_bleeding` 首次触发时结束

- `post_gi_bleed_management_window`
  - 从 `possible_gi_bleeding` 开始，而不是从某个停药医嘱开始
  - 因为 bundle 已明确要求“首个 possible_gi_bleeding 事件”为起点

- `large_vessel_occlusion`
  - 作为 Case B 的核心派生事件保留
  - `severe_large_vessel_stenosis` 不再强行补造，因为现有文本更稳定地支持“闭塞”而不是“>=70% 狭窄”

- `ppi_cover_present_during_intensive_antithrombotic_window`
  - 依赖住院早期 `兰索拉唑静滴` 与窗口重叠
  - 不仅依赖 GI bleed 后的艾司奥美拉唑

## 4.2 造影日期冲突的处理

Case B 存在一个已知冲突：

- 出院记录写 `2024.11.18` 行全脑血管造影术
- 相关介入医嘱集中在 `2024-11-19 09:18`

本轮处理方式：

- `procedure` 事件保留在 `2024-11-18`
- `timestamp_confidence = day`
- `source_llm_confidence = medium`

这样做的理由：

- 不伪造一个看似精确但其实无法唯一确认的时间
- 同时保留“入院早期已完成造影并支撑后续 tirofiban 决策”的临床语义

## 4.3 GI bleed 与医嘱时间不完全对齐的处理

Case B 中：

- 停药/PPI 医嘱时间是 `2024-12-01 19:20 ~ 19:30`
- 病程记录签字时间是 `2024-12-01 20:48`

本轮处理方式：

- `possible_gi_bleeding` 设为 `day` 级事件，锚在 `2024-12-01`
- 停药和 PPI 事件保留 exact 时间
- `antithrombotic_*_after_bleed` 和 `ppi_*_after_bleed` 保持在 `20:48` 的病程语义时间点

这样做的理由：

- 既保留了订单级精确时间
- 又避免把“病程晚于医嘱签字”误读成“临床上先处理后出血”
- 允许后续 signal 把这些事件视为同一次 bleed incident 的组成部分

---

## 5. required_event_types 到 event_graph 的映射

本轮 bundle 里的 `required_event_types` 和样板落点如下：

| required_event_type | Case A | Case B | 说明 |
| --- | --- | --- | --- |
| `possible_gi_bleeding` | 否 | 是 | 由病程 + 潜血阳性共同支持 |
| `antithrombotic_stop_after_bleed` | 否 | 是 | 由停阿司匹林/氯吡格雷病程归纳 |
| `antithrombotic_deescalation_after_bleed` | 否 | 是 | 从 DAPT 降到无抗栓 |
| `ppi_iv_after_bleed` | 否 | 是 | 由艾司奥美拉唑注射用制剂支撑 |
| `ppi_infusion_after_bleed` | 否 | 是 | 由“泵入”语义支撑 |
| `ppi_started_after_bleed` | 否 | 是 | 由 GI bleed 后首次显式艾司奥美拉唑支撑 |
| `severe_large_vessel_stenosis` | 是 | 否 | Case A 用 DSA 80% 狭窄支撑 |
| `large_vessel_occlusion` | 否 | 是 | Case B 用左侧 ICA/椎动脉闭塞支撑 |

---

## 6. WP-3 对后续 WP-4 / WP-6 的直接价值

这两份 event graph 样板已经足以支撑：

- `dual_antiplatelet_duration_days`
- `gp2b3a_exposed`
- `intensive_antithrombotic_window_present`
- `ppi_cover_present_during_intensive_antithrombotic_window`
- `antithrombotic_deescalated_after_bleed`
- `ppi_escalated_after_bleed`
- `high_intensity_lipid_lowering_present`
- `severe_large_vessel_stenosis_present`

也就是说，后续虚拟运行记录在 L2/L3a 层不需要再即兴发明时间线规则，只需要按这里定义的 event / episode 结构读取即可。
