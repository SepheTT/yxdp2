# Phase 0 虚拟运行记录模板：Case B / Run 2

用途：

- 供第二执行人独立完成 Case B 的手工运行
- 第二执行人不得是 bundle 作者本人
- 建议在完成本文件前不要阅读 `case-b-run-1-codex.md`

请按以下结构填写：

1. 运行元数据
- `executor_id`
- `execution_role`
- `date`
- `是否在运行前阅读了 run-1`

2. 病例摘要
- 你认为的关键背景
- 你认为的复杂点

3. L1 `patient_facts`
- 手写最小结构化 facts

4. L2 `event_graph`
- 引用 event graph 文件
- 说明你认为最关键的 event / episode

5. L3a deterministic signals
- 每个 signal 的结果
- 计算依据

6. L3b hybrid signals
- 每次 3 次模拟判读
- 每次依据
- 投票结果
- confidence bucket

7. L4 claim candidates
- 每个 check 的 candidate
- 关键依赖的 facts / signals

8. L5 verified outputs
- 裁决后的最终结果
- case evidence
- kb evidence proxy

9. 与 golden 对照
- 一致项
- 不一致项
- 对不一致的解释

10. 备注
- 任何你觉得 bundle / event_graph / gating 写得不够清楚的地方
