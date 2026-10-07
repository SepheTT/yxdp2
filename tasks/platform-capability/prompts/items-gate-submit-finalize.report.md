# 逐项读交门与仅提交收尾

状态：READY（实现与离线验收完成；未 commit/push/部署）。

## 目标与边界

目标：逐项合同 `check_items/v1` 与表格累计复用读交门；预算触发后，在宿主补缺和封存前提供最多两轮仅提交机会，保存模型已读且能判断的结果。完成条件：合成回归、已登记的平台离线验收全部通过；仓库根全量测试零失败/错误；删除两座本次测试库。

工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-itemsgate`；分支 `fix/items-gate-submit-finalize`；基线/未提交 HEAD：`2dbf56c566d904757d570fc05dab7ae3860f6c9d`。

修改仅限现有累计器的门、预算收尾、对应回归和离线验收登记。不改逐段整理设计、服务部署、模型策略、合同分母或证据资格机制。保留已有 `.codex-out/`，未 commit/push。

## 原始证据与因果链

通过 psycopg 直连业务库，连接后首先执行 `SET default_transaction_read_only=on`，验证 `SHOW default_transaction_read_only` 为 `on`；仅 SELECT 运行记录和调用审计，未提取患者正文。

| 运行 | 时长 | 模型审计调用/完成 token | 模型提交 | 宿主补缺 | 停止原因 |
| --- | --- | --- | --- | --- | --- |
| s1 `26184db5-4429-4d82-a364-6daa0086f7f7` | 21,115 ms | 2 / 130 | 0 | 84 | input_cap |
| s4 `92484c95-cc7b-47e6-9654-3ffbd2f05c69` | 34,693 ms | 4 / 318 | 0 | 32 | input_cap |

原始样本 skill：`2b37e769-dfcf-42e3-8e2c-32dddb510e1c`；测试版本：`12386343-7409-4987-8f2a-68ae6bec43d2`（`bound_document_items_v1`，4个检查项）。

两次 completion 均为 `not_completed`。上述为本次只读核验，未重跑真实运行。

代码根因：

1. `TableRowAccumulator.before_read` 对 `item_contract` 直接返回，逐项结果不受表格的两读一交门约束；绑定预算生命周期也仅覆盖普通表格。一个模型响应里的读取工具虽按宿主顺序执行，逐项路径一直没有共享的读交拦截。
2. 原 `ToolLoopBudget.finalize` 关闭所有工具，只接受文本答复；逐项合同要求通过 `append_table_rows` 累计保存，故收尾无法提交。随后宿主按冻结分母补缺并封存，最终形成零模型提交。

## 实现

- 逐项累计器复用现有两读一交门，覆盖 `patient_record_*` 与 KB 读取。每个工具返回后更新状态，下一个同轮调用也必须经过门。
- 有新保存项才重新开放读取；拒绝项、重复批和重复项不能开门。逐项空批须显式提供 `no_entries_reason`；它只记录尚无可提交项并解锁读取，不生成结果、不改变冻结分母。
- 使用现有 `bind_delivery` 组合实际请求观察与历史压缩，保留病历交付观察器。收尾时将已经实际发送的未提交长原文也压缩为定位/哈希回执；宿主完整原文和实际发送范围不变。
- 表格和逐项预算停止均最多再请求两轮，schema 只含 `append_table_rows`。返回其他工具调用时给出禁止读取回执，绝不执行。提交调用仍走既有工具/累计器验证器。先保存有效结果，再进入原有补缺、结果审核、封存与导出。
- 收尾遵守单次输入、总输入、尝试次数和剩余时间的硬限制，不突破已用完的预算。无法入场或模型失败时保留已保存批和停止原因；来源身份失效仍向原错误处理路径抛出。
- 单轮读取最多执行前四个请求；通常两次成功读取后先由读交门拦截。剩余调用有成对的工具拒绝回执，并提示分批。
- 保留普通表格旧最终 JSON 的完整行恢复兼容；对应 mock 用“是否开放读取 schema”判断是否处于读取阶段，原始断言不减弱。

## 合成验证覆盖

新增 `backend/tests/unit/test_items_gate_submit_finalize.py`，登记在 `scripts/acceptance/offline_manifest.json` 的“病历逐项合同与唯一依据出口”组：

- 逐项一次并行八个读取：实际执行前两个，第三、四个被读交门拒绝，第五至八个被批上限拒绝；真实宿主路径在 input_cap/轮数收尾中成功保存一项并封存。
- 表格同一宿主路径在工具步数耗尽后仅提交，真实验证器确认合法原文依据，伪造剂量行仍需人工。
- 表格输入溢出时压缩已经交付但未提交的原文，最多两轮保存；第二轮可修正被拒信封或补交。
- 逐项已交付长原文压缩后合法引用仍可保存，伪造原文不能通过；宿主原文完整保留。
- 禁止收尾读取、拒绝/重放不解锁、显式无项说明不填补分母、未交付原文不能伪装成已交付回执、来源身份失效不被吞掉。
- 预留时间、总输入和调用次数耗尽时不调用模型。

所有模型返回均为合成 mock；未调用真实模型、未配置任何禁用模型、未重启服务、未读或打印 `.env`。

## 验收记录

最终代码验证：

| 验证 | 执行 | 失败 | 错误 | 跳过 | 时间 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 平台离线验收（含新增14项） | 626 | 0 | 0 | 0 | 89.459 s |
| 仓库根全量 unittest discover | 13,380 | 0 | 0 | 114 | 623.638 s |
| git diff --check | 通过 | — | — | — | — |

平台命令（工作树根）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/itemsgate_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh
```

仓库根全量命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/itemsgate_full_test \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

日志：`/tmp/itemsgate-acceptance.log`、`/tmp/itemsgate-full.log`。全量114项跳过来自既有显式 opt-in、历史/真实夹具缺失、退役合同及环境条件用例；不能视为对应集成测试通过。新增14项和平台验收全部实际执行。

测试进程正常退出后，通过维护库 `postgres` 精确执行 `DROP DATABASE itemsgate_acc_test` 与 `DROP DATABASE itemsgate_full_test`，均成功；随后查询 `pg_database`，两库剩余记录为 `[]`。未终止业务连接、未操作业务库数据。

初次平台运行暴露四个旧 mock 对工具 schema 的阶段判断/截断恢复兼容问题；保留截断完整行恢复，更新 mock 阶段判断和本地已读原文保留后，相关定向测试及最终平台/全量全部通过。

## Now / Later / Not needed

- Now：共享门、最多两轮仅提交收尾、四次读取批上限、离线验收和全量测试。
- Later：真实模型验证实际提交率改善；本次明确禁止，故没有真实模型成功率或临床准确率结论。
- Not needed：扩大输入/调用预算、另造逐项门、累计器大重构、改变整理文档逐段调用方案、重启或部署。
