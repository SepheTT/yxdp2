# 通用 Skill 平台 vNext Phase 1 模型适配评测计划（2026-04-12）

## 1. 目的

这份文档定义一条与 Phase 1 基建并行推进的 **model-fit evaluation track**。

它现在被正式视为 **Phase 1 的 Track B**，与以下 Track A 文档共同组成完整的 Phase 1 执行包：

- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-ddl-draft.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-ddl-draft.md)
- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-schema-feasibility-note.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-schema-feasibility-note.md)

它的目标不是替代 Phase 1 的 canonical model / package substrate 改造，而是回答一个更现实的问题：

> 当前 Phase 0 的好结果，究竟有多少来自 schema 设计本身，多少依赖于强模型或手工构造过程；  
> 当生产环境活动候选模型收敛为 `Qwen3.5 27B` 与 `MiniMax 2.5` 时，Clinical Method Engine V2 的哪几层仍然成立，哪几层需要降级、改造或加兜底。

这份计划服务于两个决策：

1. 这两个活动生产候选模型，谁能作为 Clinical 自动化链路的主模型
2. 哪些运行层可以直接自动化，哪些层必须改成规则化、升级到更强模型，或保留人工复核

---

## 2. 为什么现在必须做

## 2.1 Phase 0 证明了什么

Phase 0 已经证明：

- `clinical_method_bundle` 的 schema 能表达真实脑卒中用药点评逻辑
- `facts_contract`、`evidence_policy`、`sampling_config`、`decision_rule` 这些约束是可执行的
- `deterministic signal` / `hybrid signal` 的分层是成立的
- 在手工构造的 `patient_facts`、`event_graph`、`golden seed` 前提下，虚拟运行可以稳定收敛

对应产物见：

- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase0-gate-review.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase0-gate-review.md)
- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/clinical-bundle/bundle-sample.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/clinical-bundle/bundle-sample.json)
- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/construction-note.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/construction-note.md)

## 2.2 Phase 0 没有证明什么

Phase 0 **没有**证明以下事情已经能在生产环境自动成立：

1. 原始病历文本是否能被候选生产模型稳定抽成 `patient_facts`
2. 候选生产模型是否能从原始病历或 L1 facts 稳定构造 `event_graph`
3. 候选生产模型是否能稳定合成 `required_event_types`
4. 候选生产模型是否能稳定选出正确的 `episodes`
5. 边缘型 `hybrid signal` 在小模型上是否还能靠 `n=3 + majority` 收敛

也就是说，Phase 0 当前主要验证的是：

- `schema correctness`
- `contract completeness`
- `manual / strong-model assisted execution consistency`

而不是：

- `production-model readiness`

## 2.3 当前代码现实进一步强化了这个结论

当前仓库里：

- L1 facts 抽取已有正式节点：
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/graph/nodes/extract_patient_facts.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/graph/nodes/extract_patient_facts.py:677)
- 当前默认模型名仍指向 `qwen3.5-27b`：
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/core/config.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/core/config.py:273)
- 现有事实抽取实现里，真实 LLM 路径又存在直接写死 `MiniMax-M2.5` 的段抽取调用：
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/graph/nodes/extract_patient_facts.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/graph/nodes/extract_patient_facts.py:724)
- 当前 LLM integration 的 7 个任务函数都显式 `model_override="MiniMax-M2.5"`：
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/llm/integration.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/llm/integration.py:23)
- 目前没有一条正式的 Clinical `event_graph` 生产 runtime；现有最接近的是 draft views：
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/graph/nodes/derive_skill_views.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/graph/nodes/derive_skill_views.py:245)

因此，**模型适配评测必须在 Phase 1 期间尽早开展**。  
否则我们会先把 schema 和服务层做完，最后才发现目标模型在 `L2 event_graph` 上根本不够稳。

这也意味着：

- `MiniMax-M2.5` 不是一个纯理论候选，而是当前仓库里最接近“实际运行基线”的模型
- 这轮评测不是从零开始比较三个完全陌生的候选，而是要回答：
  - `MiniMax-M2.5` 是否仍然是最优基线
  - `qwen3.5-27b` 是否可以替代或承接部分层
  - 已完成过一次 `qwen3.5-35b-a3b` 的 exploratory raw-doc 对照，但该模型已退出活动评测范围，只保留历史结果

---

## 3. 评测对象

本计划当前只把以下两个模型视为**活动生产候选**：

- `Qwen3.5 27B`
  - canonical model string 目标值：`qwen3.5-27b`
- `MiniMax 2.5`
  - canonical model string 目标值：`MiniMax-M2.5`

另外保留一条**历史归档对照**：

- `qwen3.5-35b-a3b`
  - 已完成 exploratory raw-doc 对照
  - 结论：未稳定过线
  - 状态：`archived historical comparison`

活动候选在本文中的身份是：

- **production candidate**
- **待验证对象**

我们不在这份文档里预先断言“谁一定更强”。  
这份计划的职责是让 Phase 1 在进入 Clinical 自动化实现前，先把这个问题变成可量化结论。

---

## 4. 评测范围与非范围

## 4.1 本次评测范围

本次只评测以下 Clinical runtime 关键层：

- `L1 patient_facts`
- `L2a atomic event extraction`
- `L2b required_event_types synthesis`
- `L2c episode construction`
- `L3b hybrid signal judgment`
- 一个受控的 `end-to-end check-level verdict` 对照

## 4.2 本次不评测

以下内容不纳入这轮模型适配评测：

- OCR / PDF parsing 本身
- 向量检索与 rerank 质量
- Phase 1 canonical metadata / package substrate DDL 是否正确
- 前端 Skill Studio / Package Studio 的交互设计
- `L3a deterministic signals` 的代码实现正确性
- `L4 decision_rule` / `L5 verified output` 的代码逻辑本身

原因很简单：

- 这些部分要么不依赖模型
- 要么在当前阶段的主要风险不在模型 fit

补充假设：

- 本评测默认所有候选模型拿到的是**同一份已解析文本输入**
- 不允许因为 OCR / parse_pdf 版本不同而引入额外噪音
- 如需比较不同解析版本，那是另一条数据准备评测，不属于本文档

---

## 5. 核心评测假设

为了避免这次评测变成“泛泛比较模型强弱”，本计划先锁定 4 个待验证假设。

## 5.1 假设 H1：L1 可以被小模型接住

假设内容：

- 这三种候选模型中，至少有一种能把原始病历文本稳定抽成足够可用的 `patient_facts`
- 即使存在局部缺失，也能被 `facts_contract` 的三档 fallback 正确拦住

## 5.2 假设 H2：L2 才是真正风险中心

假设内容：

- 最大的模型适配风险不在 `decision_rule`，而在 `event_graph / episode` 构造
- 如果 L2 不稳，后面的 deterministic 与 hybrid 层都会被脏输入放大

## 5.3 假设 H3：L3b 可以靠 prompt 收紧与投票防御

假设内容：

- `hybrid signal` 的单次判读会抖动
- 但通过 worked examples、结构化返回、`n=3 + majority + confidence bucket` 可以把抖动压回可接受范围

## 5.4 假设 H4：Phase 1 基建可继续，不必等模型评测结束

假设内容：

- `skills / skill_versions / skill_packages / launch_contract / trace` 这些 Phase 1 基建改造主要是模型无关的
- 即使模型评测结果不理想，Phase 1 仍然值得继续推进
- 真正需要被模型评测 gate 住的是：
  - Clinical 自动化 L2 runtime
  - 生产默认模型选择
  - 是否允许小模型直接 end-to-end 跑 Clinical review

---

## 6. 评测数据集

## 6.1 Seed cases

第一轮固定使用 Phase 0 已冻结的两份病例：

- `Case A`：较规范路径
- `Case B`：复杂出血路径

对应资料：

- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase0-case-selection.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase0-case-selection.md)
- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-a-event-graph.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-a-event-graph.json)
- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-b-event-graph.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-b-event-graph.json)

## 6.2 扩展 cases

为了避免 Phase 0 两个病例对模型过拟合，评测集还应在 WP-5 扩样时补 3–5 份病例：

- 1 份卒中分型不明或证据不足的病例
- 1 份大血管狭窄但无明确出血的病例
- 1 份高强度调脂存在边界歧义的病例
- 可选再加 1–2 份出血后恢复计划较完整的病例

扩展病例不要求在本文档落定具体住院号，但要求满足：

- 能覆盖 `STROKE-TYPE-01`
- 能覆盖 `STROKE-LVO-01`
- 能覆盖 `STROKE-DAPT-01`
- 能覆盖 `STROKE-GP-01 / 02`
- 能覆盖 `STROKE-BLEED-01 / 02`
- 至少包含一份对 `followup_plan` 有完整记录的病例

## 6.3 Gold artifacts

每份病例至少要有：

- 原始解析文本
- `patient_facts` gold
- `event_graph` gold
- `required_event_types` gold
- `required_episodes` gold
- agreed check-level verdict

其中：

- `Case A / B` 的手工 `event_graph` 和 agreed verdict 已存在
- `patient_facts gold` 不能只依赖虚拟运行记录中的最小示例回填，必须在 `MFE-1` 期间补成完整、逐字段可对照的 gold
- 扩展病例的 gold artifacts 需在评测开始前补齐
- 当前 `agreed.json` 仍是 provisional；若临床专家签核后修改了任一 verdict，需要重跑 `Task F`

---

## 7. 评测任务拆解

## 7.0 L2 runtime shape 冻结

为了保证模型之间的结果可比，本计划在 `MFE-1` 先锁定 **L2 三步 orchestration**，不允许在 `MFE-3` 临时切换成“大一统整包生成”。

固定 shape 为：

1. `L2a`
   - 模型从原始文本 + `L1 patient_facts` 抽出原子事件，输出 JSON list
2. `L2b`
   - 模型基于原子事件 + `required_event_types.synthesis_rule`，**逐条**判断每个派生事件是否应生成
3. `L2c`
   - 模型基于事件集 + `required_episodes.start_condition / end_condition`，**逐个 episode** 判断 start / end / members

约束：

- 三步之间允许代码粘合
- 不允许在一条 prompt 里直接要求模型输出完整 `event_graph`
- 每一步的评分单独记录，避免 prompt 结构差异污染模型比较

## 7.1 Task A：L1 patient_facts 抽取

输入：

- 原始病历文本
- 已冻结的 `facts_contract`

输出：

- 模型生成的 `patient_facts`

对比对象：

- Phase 0 手工 facts
- `facts_contract.required_fields`

关注点：

- 药物名称、剂量、频次、途径
- 时间线字段
- 出血事件与术后计划
- `followup_plan`

## 7.2 Task B：L2a atomic events 抽取

输入：

- 原始病历文本
- 或 `patient_facts`

输出：

- 原子事件列表，例如：
  - `medication_start`
  - `medication_stop`
  - `medication_change`
  - `procedure`
  - `adverse_event`
  - `diagnosis`
  - `discharge`

对比对象：

- 手工 event_graph 中的基础事件层

执行约束：

- 只评测“原子事件抽取”本身
- 不在本步要求模型同时完成派生事件合成或 episode 组装

关注点：

- timestamp 提取
- relation 锚点
- citation 选择

## 7.3 Task C：L2b required_event_types 合成

输入：

- 原子事件
- bundle 中的 `required_event_types`

输出：

- 派生事件，例如：
  - `possible_gi_bleeding`
  - `antithrombotic_stop_after_bleed`
  - `antithrombotic_deescalation_after_bleed`
  - `ppi_iv_after_bleed`
  - `ppi_infusion_after_bleed`
  - `ppi_started_after_bleed`
  - `severe_large_vessel_stenosis`
  - `large_vessel_occlusion`

对比对象：

- Phase 0 手工 event_graph 中的派生事件层

执行约束：

- 每个 `required_event_type` 独立评估是否应生成
- 如一次动作同时满足多个派生事件的 `synthesis_rule`，要求模型逐条给出判断
- 不接受“整包生成后再人工拆分”的评测方式

关注点：

- 派生事件是否漏发
- 派生事件是否误发
- 时序方向是否正确
- 一次动作触发多个派生事件时是否完整发射

## 7.4 Task D：L2c episode 构造

输入：

- 已生成的事件
- bundle 中的 `required_episodes`

输出：

- episode 列表，例如：
  - `dual_antiplatelet_regimen`
  - `intensive_antithrombotic_window`
  - `post_gi_bleed_management_window`

对比对象：

- 手工 event_graph 中的 episode

执行约束：

- 每个 `required_episode` 独立评估
- start / end / interruption / members 分开记分
- `duration_days` 统一按 bundle 中冻结的 `day_count_convention` 对照

关注点：

- start/end 选择
- interruption 处理
- members 是否完整
- `duration_days` 是否与约定一致

## 7.5 Task E：L3b hybrid signal 判读

输入：

- 固定 citations
- 固定 signal prompt

输出：

- n=3 判读结果
- majority verdict
- confidence bucket

对比对象：

- agreed signal outcome
- 虚拟运行记录中的手工结论

关注点：

- JSON 输出稳定性
- positive / negative / edge example 的吸收情况
- medium bucket 的漂移程度
- prerequisite signal 不成立时，是否正确跳过 hybrid 判读并返回 `N/A` / `not_applicable`

## 7.6 Task F：受控 end-to-end verdict

输入：

- 模型生成的 L1 / L2 / L3b 产物
- 固定 deterministic calculator
- 固定 decision_rule executor

输出：

- check-level verdict

对比对象：

- `agreed.json`

注意：

- 这一步的职责只是验证“前几层误差会不会传到最终 finding”
- 不是让模型从头到尾自由发挥

---

## 8. 评测指标

补充说明：

- Phase 0 现有两份病例只是 `seed set`，以下门槛首先用于粗筛
- 在 WP-5 扩到 3–5 份病例后，所有指标需重新计算
- 比较不同模型时，不按平均分简单排序，而按 § 9.1 的优先级加权解释

## 8.1 L1 指标

### 必看指标

- `blocker_field_recall`
  - `facts_contract` 中会触发 `block_skill` 的字段召回率
- `required_field_coverage_accuracy`
  - 对 required fields 的 coverage 判定是否与 gold 一致
- `medication_timeline_accuracy`
  - 药物名、剂量、频次、途径、开始/停止时间的字段级准确率
- `followup_plan_presence_accuracy`
  - 对 `followup_plan.non_empty` 的判断是否与 gold 一致

### 建议门槛

- `blocker_field_recall >= 0.95`
- `required_field_coverage_accuracy >= 0.90`
- `medication_timeline_accuracy >= 0.90`
- `followup_plan_presence_accuracy >= 0.85`

说明：

- 当前 bundle 中会触发 `block_skill` 的 blocker fields 数量很少，因此 `0.95` 在现阶段实质接近“任何 blocker 字段都不能漏”

## 8.2 L2 指标

### 必看指标

- `required_event_type_recall`
- `required_event_type_precision`
- `derived_event_completeness`
- `temporal_relation_accuracy`
- `episode_boundary_accuracy`
- `episode_duration_accuracy`

### 建议门槛

- `required_event_type_recall >= 0.85`
- `required_event_type_precision >= 0.85`
- `temporal_relation_accuracy >= 0.85`
- `episode_boundary_accuracy >= 0.85`
- `episode_duration_accuracy >= 0.90`

## 8.3 L3b 指标

### 必看指标

- `hybrid_signal_agreement`
- `structured_output_success_rate`
- `fragile_bucket_ratio`
  - `medium` 或 `low` 占比
- `n3_majority_stability`
  - 同一 signal 在 n=3 里的 majority 是否稳定

### 建议门槛

- `hybrid_signal_agreement >= 0.85`
- `structured_output_success_rate >= 0.95`
- `fragile_bucket_ratio <= 0.25`

## 8.4 End-to-end 指标

### 必看指标

- `check_level_agreement`
- `high_risk_false_pass_count`
- `gating_behavior_accuracy`

### 建议门槛

- `check_level_agreement >= 0.85`
- `high_risk_false_pass_count = 0`
- `gating_behavior_accuracy >= 0.90`

---

## 9. 结果解读与决策矩阵

## 9.1 通过条件不是“平均分高”

这轮评测不能只看平均分。  
Clinical runtime 的关键要求是：

- 高风险 finding 不能假阴性地放过
- event_graph 不能大量缺 required events
- bundle gating 不能被脏 facts 绕过

因此，决策优先级是：

1. `high_risk_false_pass_count`
2. `L2 required_event_types / episodes`
3. `L1 blocker fields`
4. `L3b hybrid stability`
5. 总体一致率

## 9.2 决策矩阵

### 情形 A：某个模型 L1 / L2 / L3b 全部过线

结论：

- 该模型可作为 Clinical 自动化链路的 primary production model

### 情形 B：模型 L1 与 L3b 过线，但 L2 明显不过线

结论：

- 该模型**不能**直接负责 `event_graph / episode` 自动构造
- 但仍可用于：
  - `patient_facts`
  - `hybrid signals`
- Phase 5 的工程策略应改为：
  - L2 更原子化
  - 尽量规则拼装
  - 或对 L2 单独升级模型

### 情形 C：模型 L1 也不过线

结论：

- 该模型不适合直接担任 Clinical 主生产模型
- 最多作为低成本候选或非关键任务模型

### 情形 D：所有模型在 L2 都不过线

结论：

- 问题不在 bundle schema，而在当前 L2 自动化设想过于乐观
- Phase 5 不应直接上“模型整包生成 event_graph”
- 应切成：
  - 更小的原子事件抽取步骤
  - 更强的规则拼装
  - 必要时对边缘病例人工复核

---

## 10. 工程化建议

## 10.1 不阻塞 Phase 1 基建

下列工作继续推进，不必等待模型评测结束：

- `skills` canonical fields
- `skill_versions` canonical fields
- `skill_packages`
- `launch_contract_json`
- run-level `trace_json`
- 前端 `api.ts` canonical fields 接入

因为这些改造与具体用哪一个模型关系不大。

## 10.2 Gate 住 Clinical 自动化链路

下列工作必须看模型评测结果再做具体实现：

- `event_graph` 自动构造 runtime
- `required_event_types` 自动合成
- `required_episodes` 自动合成
- 默认 production model 选择
- 是否允许 Clinical 全自动 batch run

## 10.3 Hybrid prompt 做双版本预留

如果评测发现小模型在 `L3b` 仍有明显漂移，建议在 bundle / runtime 层预留双版本 prompt：

- `prompt_template_strong`
- `prompt_template_small`

其中小模型版本应：

- 带 worked examples
- 带反例
- 更强约束输出格式

## 10.4 L2 评测必须细拆，不测“大一统生成”

不能只测“让模型直接生成整个 event_graph JSON”。  
必须拆成：

- 原子事件抽取
- 派生事件合成
- episode 组装

否则我们只会得到一个“整包失败”的结论，却不知道到底是哪里失败。

## 10.5 保留 escalation path

如果某个模型在 `L3b` 大多数 case 上稳定，但在边缘项上 `n=3` 投票仍然很散，运行时应保留升级路径：

- agreement 高：直接接受
- agreement 低：升级到更强模型
- 或 agreement 低：打标人工复核

这条策略的价值在于：

- 大部分 case 用低成本模型
- 只有边缘项付出更高成本

---

## 11. 交付物

本计划的交付物至少包括：

1. 一份 `model scorecard`
   - 活动候选模型按 L1 / L2 / L3b / E2E 分层打分
2. 一份 `event_graph diff report`
   - 模型产出的事件图与手工 gold 的差异
3. 一份 `hybrid signal stability report`
   - n=3 投票、bucket、结构化输出失败率
4. 一份 `production recommendation memo`
   - 推荐哪个模型做主模型
   - 哪些层可以自动化
   - 哪些层必须降级或加兜底

建议统一放在：

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/model-fit-eval/`

---

## 12. 执行顺序

## 12.1 MFE-1：评测协议冻结

产物：

- 冻结评测病例
- 冻结评测所使用的已解析文本输入版本
- 冻结 gold artifacts
- 冻结 metrics 与门槛
- 确认 `Qwen3.5 27B` 与 `MiniMax 2.5` 两者都可从当前 LLM gateway 访问，并记录：
  - endpoint
  - canonical model string
  - 最大 context window（若可得）
  - 配额 / 限流约束（若可得）
  - 建议执行入口：
    - `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/scripts/phase1_model_gateway_check.py`
- 为 `Case A / B` 编写完整 `patient_facts gold`
- 冻结 `L2 runtime shape = 三步 orchestration`
- 明确扩展病例（3–5 份）的纳入计划，而不只停留在两份 seed cases

## 12.2 MFE-2：Prompt 与输出协议准备

产物：

- 小模型版 hybrid prompts
- L1 / L2 的结构化输出模板
- 评分脚本所需的对照格式

## 12.3 MFE-3：活动候选实际跑分

产物：

- 每个模型在每层的原始输出
- 评分结果
- 失败样本

## 12.4 MFE-4：决策与回写

产物：

- production recommendation memo
- 对 Phase 1 / Phase 5 的回写建议

---

## 13. 退出准则

这条模型适配评测轨在满足以下条件后视为完成：

1. 所有活动候选模型都完成了 L1 / L2 / L3b / E2E 四层评分
2. 至少有一份模型 scorecard 与一份 recommendation memo 完成评审
3. 已明确：
   - 哪个模型可作为 primary candidate
   - 哪个模型只能作为 fallback / secondary candidate
   - 哪些 Clinical 层可以自动化
   - 哪些层不能直接上线

如果三者都不能稳定通过 `L2`，这条评测也算完成；  
它的结论将不是“继续比较”，而是：

> 当前架构的自动化边界应当收缩，L2 必须改成更原子、更规则化、或更强模型兜底的实现路线。

---

## 14. 当前建议

当前最稳妥的推进方式是：

1. **继续 Phase 1 基建**
   - 不因模型不确定性而停掉 canonical model / package substrate
2. **立刻启动 model-fit evaluation**
   - 以 `Qwen3.5 27B / MiniMax 2.5` 为活动对象
3. **在 Clinical 自动化 runtime 开始前，先出 recommendation memo**

一句话收口：

> Phase 0 证明了“这套 schema 值得做”；  
> 这份文档要证明的是“当前这两个生产候选模型，到底谁能把它跑起来，以及能跑到哪一层”；
> `qwen3.5-35b-a3b` 的历史对照结果保留归档，但不再继续测试。
