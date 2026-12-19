# 报告格式恢复开发报告

分支 `fix/report-format-repair`，基线 `origin/main` `6eb02f1d3`。落实 DIAG2 候选 1，覆盖 REVIEW2 的 P1 和 P2。

## 改动

- 无工具报告仅在拒绝项全属格式错误、且没有可先补读的原文时，发一次 `json_object` 请求替换原重问。混合拒绝和有可读缺项继续原流程。
- 重问复用宿主的有台账或无台账报告结构。要求只交一个 JSON 对象，逐字保留已送达出处、原文和字符范围，证据不足填 `gaps`。
- 修复答复按正常候选处理，核实实际送达范围、剔除伪造出处、标注字面不符、重新判断完成度，按原规则运行复核。空壳报告仍显示未完成。
- 同坏稿保留 #1617 停止原因。变稿仍非法、格式参数被拒、截断或预算耗尽时走宿主降级，保留已核内容。格式请求只有一次传输尝试。失败后保留原有的条目复核，复核矛盾就地标注，零次重交报告或模型收尾。
- 生产改动限于 `backend/app/services/deep_agent_tool_runtime_service.py`。测试更新 `test_record_report_repair_state.py` 和 `test_s3_record_budget_report.py`。

## 定向验证

- 实施前 2 项定向用例复现失败。旧重问仍带工具，换一份坏稿还会继续请求。另有 1 项修复中复现失败，证明降级后的条目复核也可能触发额外重交。
- 实施后 235 项定向测试通过。覆盖可补读与不可补读、两类模板、混合拒绝、同坏稿与不同坏稿、已核同伴、伪造出处、字面不符、空壳 JSON、正常复核、合法直交、预算和取消。
- 通过假 HTTP 走实际请求构造。格式参数 400、长度截断、HTTP 500 各只尝试一次格式修复，均降级且无额外收尾。
- 结果文件 `/private/tmp/yxdp2-reportrepair/` 下的 `baseline.log`、`review-baseline.log`、`target.log`。

## 三类冻结回放

| 类型 | 冻结样本与坏稿 | 模拟请求 | 格式修复 | 额外收尾 | 通过出处校验的事实 | 最终待送达／拒绝 | 运行结果 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| 用药 | `67d30a3b`，模拟 Markdown | 10 | 1 | 0 | 4 | 0／0 | 完成 |
| 医保收费 | `04a85f66`，轨迹原稿 | 2 | 1 | 0 | 3 | 0／0 | 完成 |
| 检查检验 | `2f2cc226`，模拟 Markdown | 17 | 1 | 0 | 2 | 0／0 | 完成 |

医保收费直接取只读轨迹中的坏稿，SHA-256 前缀为 `b89c91ffd5b3673f`。回放首包送达 572 处原文，第二次模拟答复以同类冻结成功样本的事实组装，并按本次真正送达的材料重建引用。三类都由宿主校验结束。回放证明请求与校验路径，模拟答复的事实数不用于估算真跑自动结论率。

回放脚本和三个结果文件在 `/private/tmp/yxdp2-reportrepair/`，文件名分别为 `frozen.py`、`frozen-67d30a3b.log`、`frozen-04a85f66.log`、`frozen-2f2cc226.log`。

## 受影响测试

`test-affected.sh origin/main --workers 1` 使用主仓 venv 及既有串行包装，活动和隔离测试依次执行。

- 门禁通过，耗时 2,803.56 秒。选中 1,228 个后端模块。活动组 17,410 项通过、119 项跳过、零失败或错误。选测未选中独立前端命令。
- 隔离组 4 项全部执行，2 项通过。`DecisionRuntimeTests.test_table_batch_rules_are_explicitly_rejected_before_material_reads` 报错，`WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary` 失败。两项均匹配既有隔离清单，门禁未发现变型失败。
- 结果文件 `/private/tmp/yxdp2-reportrepair/affected-final/summary.json`，入口日志 `/private/tmp/yxdp2-reportrepair/affected-final.log`。

## 风险与交接

- 真实模型支持情况和三次真跑稳定性待主会话验证。本会话真实模型调用为 0，未重启服务。
- `git add` 在 worktree 的 `index.lock` 被沙箱拒绝。改动留在工作区，主会话代提交。未 push、未合并。若撤回本批，恢复上述三个跟踪文件即可。

REPORTREPAIR_READY
