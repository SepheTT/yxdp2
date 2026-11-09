# I2 修复前根因记录

目标：7 项稳定回归恢复通过，指定桥接、汇合一、轻量问卷、I1 路由和 v2 定向回归通过；真实模型调用 0，不写业务库。

1. gate：已复现 `AttributeError: ... b2_gate ... admit_replacement`。I1 将 gate 策略迁到 `tests/support/b2_gate.py` 时只搬了策略和时钟的一部分，漏掉 narrative PG 测试使用的 `admit_replacement` 与紧接着使用的 `start_clock`。已只读核对旧脚本的两个函数：技术预览、重新冻结、保留旧页账和原输入、挂原祖先费用池；迁回 test support，不保留旧脚本/私有数据依赖。
2. 路由：已复现假连接的 `AttributeError: object has no attribute execute`。测试只 stub 旧实现先读的候选列表；I1 为支持完整显式配置不依赖种子模型，必须先读路由，测试遗漏该查询的 stub。保留实现的“只补缺失、不覆写”；修夹具使路由确实缺失且候选为空，再断言明确失败和零写入；真实 PG 验证缺失且无种子时失败、管理员配置不变。
3. 旧问卷：5 项（含两项完整合成案例）均复现完成时的 409。`complete_question_form` 生成旧检查点后调用 `question_project`，后者无条件调用 `project_bridge`；其 `confirmation_current` 对任意非空检查点算 `effective_checkpoint_hash`，进入 `core_answers` 的十题规则。旧 v1/v2 检查点没有十题 `core_rules`，误报 `bridge_checkpoint_invalid`。投影应按 `light.is_light(state)`（恰为 `authoring_questions/v3`）分支，旧问卷不进入桥接；v3 原校验不变。

修复前实跑：`reproduce.log`，7 项，166.522 秒，5 failures + 2 errors；退出码 1。完成原始复现后再修改桥接生产分支。

Now：以上三处根因和必要定向验证。Later：Claude 的后端全量测试。Not needed：真实模型、服务操作、业务库修复、模型策略变更、技能内容或运行架构调整。
