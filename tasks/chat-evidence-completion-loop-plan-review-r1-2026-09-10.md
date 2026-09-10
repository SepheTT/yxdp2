# 上下文隔离计划评审 R1

Reviewer：独立子进程 `/root/independent_plan_review`，`fork_turns=none`。基线 `7f9d4cf764d7aa72f790a0fc24423e04858252f0`。未修改代码、数据库、运行状态或分支，未执行测试或外部模型调用。下列为其结论归档；完整往返保留在本任务工具记录。

## 1. 总体判断

可行但需修改；**NOT READY**。目标、全候选替换、来源校验和发布边界成立，但失败后禁止重置预算、动作链预算和 v15 版本接线尚未形成可直接实施的合同。

## 2. P0

无。

## 3. P1

1. 失败出口仍允许重开局部任务。`execute_controlled_excerpt_tool` 无条件公开 Query，`_prior_results` 清掉最后 local_completion 前的状态；实际第16动作结束后第17 Query 已发生。要求冻结失败后父 run 的 QFO 关闭事实；最小方案为本 turn 不再 QFO、仍保留普通 Chat/Skill、下一用户 turn 正常。
2. 预算缺完整动作成本及局部模型起点。Find 仅给导航，Find→Read→Revise→Review 需四步，Read→Revise→Review 需三步；Host 外发只查父48，上述恢复代码把父round误当局部16。要求明确工具/读取/局部模型/父模型公式、起点、无工具/重试/重放、外发前校验及父 finalizer 空间，不能零剩余仍给 Stop。
3. v15 缺具体版本传递和旧 run 恢复。普通 profile 无组合合同版本、Node 首轮硬编码v14、Host先冻结tool specs后生成合同、组合 executor总选全局schema、review execution只认v14。可复用共同首轮 Query，后续依Host回执版本；须明确无回执、旧v14恢复、冻结executor及审核的版本来源，不能用会话配置代替run冻结合同。

## 4. P2

无必须纳入本批的新项。完整工作集/基线/审核诊断已有要求，集中 `_budgeted_result` 公共投影覆盖 Find、Read 和非法参数恢复即可，不另建状态系统。

## 5. 缺失内容

失败后持久状态与Query规则；动作链成本/局部起点/外发门禁；v15与v14启动、工具安装、审核和恢复接线表。其他合同不重写。

## 6. 三个返工风险

失败后重新获得局部额度；动作合法但无法完成审核及父发布；新全局schema破坏旧v14恢复。

## 7. 修订顺序

先冻结失败关闭规则，再补预算表/持久公式，再补版本接线，限定复审三项。工程闭环与十药真实任务分别验收。无需扩建检索、审核器、预算或Skill范围。
