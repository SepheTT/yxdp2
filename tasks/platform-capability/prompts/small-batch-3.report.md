# Small batch 3：空批恢复与中文导出

状态：READY。

## 范围与完成条件

- 工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-smallbatch3`，分支 `fix/small-batch-3`，初始及当前 HEAD `ea3bea8d2da9c0ff53ac2940297d7e0eaa2ed3e2`。
- 仅修空批拒收引导/恢复状态和审计字段误入导出；新增离线回归、登记验收清单。
- 完成条件：空批缺原因仍被拒，但回执明确给出显式无条目路径；合法确认恢复续读，不添加行、不提升依据；PPI 子 floor 导出通过原有中文表头校验；平台离线全部通过，仓库根全量零失败/错误；删除本次两个测试库。
- 原有未跟踪目录 `.codex-out/` 未改动。没有 commit/push，不重启服务，不调用真实模型，不读取或打印工作区 `.env`，没有配置禁用模型/供应商。

## 原始证据与根因

业务库仅用直接 psycopg 连接 `postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review`；每次连接的第一条 SQL 均为 `SET default_transaction_read_only=on`，随后只执行查询。首次查询确认该设置为 `on`。

### 1. 连读门与空批拒收

- `general_runs` 中运行 `511d8ad3-42ff-4678-881a-e559e0d4b321` 的 skill/version 与任务给定值一致。
- `output_object_json` 保存 7 行，全部 `已核对依据`；completion 为 `partial / execution_interrupted`，最后已核对依据页为 3，阅读范围最后交付页为 4，且第 4 页仍有未交付原文。
- trace 中已保存 7 行后的空批拒收共 12 次；脱敏参数为 `start_row='7', row_count='0'`，回执均为 `batch_row_limit`，fix 仅为“每批提交1至100行；建议1至10行。”。trace 参数是脱敏表示，不据此认定实际调用的参数类型。
- 已落盘的 Excel 可读，含 `整理结果`（8 行，包括表头）、`整理状态`（2 行）、`阅读范围`（2 行）。运行行本身的 status 为 success，但结果明确是 partial，不把运行状态当作整理完成。
- #753 / `4cf115fbc` 引入两次读取门和显式无条目确认。原 schema 的字段描述和执行提示有 `no_entries_reason`，空批拒收回执却没有这条路径，形成误导反馈。
- 代码还存在相邻恢复问题：失败提交设置 `pending_rejection=True`，随后成功无条目确认未清除它，`finish()` 会误加 `invalid_row`。此次一并修正。
- 最终 `table_execution_interrupted` 的直接错误为供应商 HTTP 400。没有证据证明空批重试是该 HTTP 错误的直接原因，本次不修改供应商/模型策略。

### 2. 英文表头

- 指定 PPI skill/version `e5ee5866-bc02-4cf2-abf2-6ae51548576f / a21008c9-3f0d-41fa-88d0-9c0deb7aac8a` 最近运行 `9ad18ab5-eb91-4fea-8553-c0ca9b115a86` 的 `workflow_v2_iteration_items.result_json.result.findings` 含 `business_verdict`。
- 抽查该运行对象 0、1、2，对照导出 `FINDING_FIELDS` 后，额外英文列只有 `business_verdict`。
- #750 / `96c97bb5fc287880c15d1cb6a17cbf980bf82731` 在 `evidence_floor_service.audit_evidence_floor()` 的总体结论审计新增该字段；子结果投影 deepcopy 保留它，导出把不在 `FINDING_FIELDS` 的键当作用户附加列，遂出现英文表头。#753 并非该字段的来源。
- 修复前，用当前真实 floor 生成器→子结果投影→Excel→`platform_live_check.check_export` 的合成输入复现同样的“工作表 结论明细 存在英文表头”。

## 最小修复

- `structured_table_result_service.py`：空批 fix 明确告知“若本节确无条目，请填写 no_entries_reason（一句话说明本节为何无条目）”，并给出非空/长度、实际读取、栏目及保存行号要求。空批行号等于已保存行数且门暂停时，notice 直接给出当前行号的恢复操作。合法确认清除拒收状态。
- `tool_runtime/table_rows_tool.py`：工具顶层描述和字段描述明确列出显式无条目路径，字段增加 `minLength=1`，保持最长 1000 字，执行端继续拒绝空白文字。
- `table_review_export_service.py`：仅把 `business_verdict` 加入平台内部字段排除集合，不修改持久化 floor、业务结论、依据、降级原因或用户附加列。
- 不自动生成无条目原因；缺原因/原因非法/行号不对/未读取/栏目不匹配仍拒收，不会恢复门。提供原因也不能使伪造依据行通过；该行依然 `需人工`。

## 验证

新增 `backend/tests/unit/test_small_batch3.py` 7 项，登记于 `scripts/acceptance/offline_manifest.json` 的“空批恢复与审计字段导出回归”：

1. 合成真实 receipt：7 行已保存→两次读取→连续 12 次无原因空批仍拒收且明确提示→显式原因恢复，行和依据不变，最终不误标 invalid_row。
2. 原因缺失、空白、非字符串、超长及错误行号无法开门。
3. 未实际读取、栏目不匹配无法确认。
4. 带无条目原因的伪造行仍需人工且无有效依据。
5. schema 与执行提示明确列出字段和一句话说明。
6. 当前 floor 生成→子结果投影→导出，覆盖合理/不合理/需人工，使用原真实验收 Excel 校验器；保留用户中文附加列、业务结论和需人工原因，不修改输入审计数据。
7. 隔离 PostgreSQL + mock 工具循环：保存 7 行→门暂停→空批拒收→填写原因→原 continuation 交付第 4 页→完成，Excel 落盘并通过原校验器。

修复前先运行前 6 项：`Ran 6 tests`，`failures=2, errors=3`（3 个导出子场景报同一英文表头错误）。修复后相邻回归 31 项通过；最终新增 7 项全部通过（0.987 秒）。

平台离线验收命令（输出 `/tmp/sb3-acceptance.log`）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/sb3_acc_test \
TEST_ISOLATION_REPORT_DIR=/tmp/sb3-acc-isolation \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh
```

仓库根全量命令（输出 `/tmp/sb3-full.log`）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/sb3_full_test \
TEST_ISOLATION_REPORT_DIR=/tmp/sb3-full-isolation \
PYTHONPATH="$PWD/backend:$PWD" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

平台离线：`Ran 541 tests in 71.946s`，失败 0、错误 0、跳过 0，退出码 0。连接日志仅 `sb3_acc_test`，被拦截的外网/业务基础设施访问尝试日志为空。

仓库根全量：`Ran 13295 tests in 613.788s`，失败 0、错误 0，`OK (skipped=114)`，退出码 0。新增 7 项在全量中全部实际执行通过。连接日志仅 `sb3_full_test`，被拦截的外网/业务基础设施访问尝试日志为空。全量存在跳过项，不将跳过项表述为已通过；用户要求的零失败/错误已达到。

清理：两套测试退出后，在 `postgres` 维护库确认两个测试库均无连接，分别执行 `DROP DATABASE sb3_acc_test`、`DROP DATABASE sb3_full_test`；查询 `pg_database` 确认两库均不存在。业务库未执行写操作。

最终 `git diff --check` 通过，HEAD 仍为原始 `ea3bea8d2da9c0ff53ac2940297d7e0eaa2ed3e2`。本次共 6 个文件：3 个生产文件、1 个回归测试文件、1 个验收清单、此报告；没有暂存、提交或推送。

## 边界

Now：以上两个回归及离线验证。Later：真实模型运行应另行授权和执行，本次没有据离线通过声称真实模型行为已验证。Not needed：自动猜原因、降低引用底线、修改全局模型策略、重启服务、迁移业务资产。
