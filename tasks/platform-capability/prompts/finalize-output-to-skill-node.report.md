# finalize output → workflow skill node

状态：READY（代码及离线验证；不代表已部署或真实模型验证）。

## 目标与范围

目标：预算收尾与普通答复使用相同的已核验子运行结果契约，workflow v2 的 skill 节点能取得 text、object 和来源回执；收尾失败继续明确失败。验证要求：mock 收尾经过真实同步持久化、skill 节点、表格结论提取；普通/default/deep_agent 收尾具有相同 evidence_floor 语义。

工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-finalizeout`。
分支：`fix/finalize-output-to-skill-node`；开始时 HEAD 与 `origin/main` 均为 `af5d0970a504184219e8ba2255487e605cfb1f39`。
既有未跟踪 `.codex-out/` 保留。没有修改 skill 资产、规则、接线、模型策略或部署。

## 现场证据纠正

只读连接本机 `pharmacy_review`，先执行 `SET default_transaction_read_only=on`。核对 `general_runs` 与 `workflow_v2_iteration_items.result_json`：四项的 `result.child_output` **逐字符等于**子运行 `output`，答复没有丢失。

| 序号 | 子运行 | 字符数 | 实际总体结论行（按顺序） | 原文已完整传到表格 |
| --- | --- | ---: | --- | --- |
| 23 | b7cddc05-f4e1-4887-a9a8-3d8939d41bfb | 3489 | 不合理 / 需人工 | 是 |
| 27 | 2d9884f5-b108-48c8-9046-0460d294b197 | 3957 | 不合理 / 需人工 | 是 |
| 45 | 474e24ed-6f5a-471c-acc2-b83793b4c891 | 3558 | 不合理 / 需人工 | 是 |
| 46 | 8b806cfe-ac25-47de-b2be-51d53ee1a276 | 3665 | 需人工 / 不合理 | 是 |

四项均 `success`，均有 `tool_loop_input_cap_reached`，`output_object_json` 均为 SQL NULL，trace 均没有 evidence_floor 审计。23/27/45 的首行“不合理”不能代表答复只有一条总体结论；46 的首行实际是“需人工”。

实际因果链：收尾答复夹带草稿/修正版本 → 出现两条互相冲突的总体结论 → `extract_child_result` 将总体结论判为不明确 → 该原因进入所有 finding。27/46 还存在独立的 `citation_rejected`。NULL object 不是这四项总体结论不明确的原因；表格 skill 节点读的是 `capture_child` 查询到的 `output AS output_text`。

## 确认的结果契约缺口与修复

另一个确实存在的缺口：`run_skill_sync` 已把结果 object/trace 持久化，却在成功返回字典中遗漏 `output_object` 与 `trace`。workflow v2 `exec_skill` 直接消费该字典，读取 `child.get('output_object')` 得到空值；普通 wrapper 也失去子运行原始 evidence_floor 依据与已返回来源审计。这是普通答复和收尾答复共同的同步返回缺口。

- `general_task_service.py`：成功返回时保留已核验结果的 `output_object` 与 `trace`。不生成新 object，不更改持久化门控；原有 `output`、`knowledge_grounding`、artifacts、warnings 保留。
- `tool_loop_budget.py`：共享收尾提示要求沿用任务输出格式、只输出最终版本、总体结论唯一且与最终逐项判断一致。作用于 default 和 deep_agent 的同一 finalize 调用。
- 没有改表格解析规则；冲突结论仍需人工，不按第一条/最后一条猜测。历史结果不回填、不重跑。

证据核验复用当前路径：default 的普通/收尾答复均经 `_finalize_default_result` → `apply_evidence_floor` → 来源与可见引用审计；deep_agent 的普通/收尾答复均经 `apply_evidence_floor`，继续保留来源审计和既有 completion gate。`ToolLoopBudget.finalize` 的异常、空答复、工具调用、截断输出仍返回明确 failed；同步执行与 workflow 节点沿用失败处理。

## 已执行验证

先运行回归，确认同步返回缺少 object（`KeyError: output_object`）；收尾提示新约束尚不存在时，mock 断言导致明确收尾失败。修复后：

- 定向最终版本：**81 tests，OK**。三个模块：`test_evidence_floors`、`test_user_table_call_skill`、`test_skill_tool_loop_budget`；日志 `/tmp/finalize-output-focused-final.log`。
- 新增 PG 集成：mock 工具返回大结果，真实触发 `input_cap` 收尾 → 真实 `run_skill_sync` 写库 → workflow v2 skill 节点 object 与库一致 → 两个表格对象都读到单一“不合理”结论、有核验依据且无缺失结论原因。验证 sealed 来源回执和审计保留。
- default/deep_agent 比较普通与收尾答复的 output/object/evidence_floor；缺少必须的资料原文仍需人工。deep_agent 收尾跑既有七种证据矩阵，覆盖真实来源、对象字段、无依据、伪造标题、伪造引文及强制资料原文要求；原有明确失败测试也通过。
- 根目录全量：**12,973 tests，OK (skipped=114)**，耗时 576.193 秒，退出 0；12,859 项非跳过测试，失败/错误为 0。独立新库 `finalize_output_full_20261008_test`。日志 `/tmp/finalize-output-full.log`；隔离证据 `/tmp/finalize-output-full-isolation/`。连接日志只有此测试库，非本机网络尝试为 0。生产修改在全量开始前完成；测试补全后的三个定向模块再次运行，最终 81 项通过。
- `git diff --check` 通过。

全量命令（仓库根执行；本 worktree 无 `.venv`，使用主 checkout 的解释器，绝对 PYTHONPATH 指向本 worktree）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/finalize_output_full_20261008_test \
TEST_ISOLATION_REPORT_DIR=/tmp/finalize-output-full-isolation \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-finalizeout/backend \
PYTHONPYCACHEPREFIX=/tmp/finalize-output-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py'
```

## 只读离线脚本

```bash
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/validation/finalize_output_to_skill_node_readonly.py
```

已运行，退出 0，`all_four_outputs_delivered=true`；结果 `/tmp/finalize-output-readonly.json`。连接默认只读，事务为 repeatable-read/read-only，不导入 app、不加载 `.env`、不调用模型、不输出病历/答复正文。脚本验证持久化输出传达与冲突结论，**不声称核验临床正确性或回执签名**。

## 限制

现在：修复同步结果契约、明确收尾输出要求，完成离线回归。
Later：若要证明真实模型遵守唯一最终版本，需要单独授权真实运行；本次没有这项验证。
Not needed：放宽冲突结论解析、猜测业务结论、历史库回写、服务重启、模型/基础设施改动。

没有调用真实模型、读取或打印工作区 `.env`、使用或配置被禁模型、重启服务、commit/push。
