# #765 逐药 Studio 试跑子运行与父级收尾

状态：**READY**（2026-10-08）。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-fantrial`  
分支：`fix/per-object-trial-children`  
基线与当前 HEAD：`1855cd9d2bf44416e9c75814dacb36385ccf2d40`（origin/main）。

## 目标和完成条件

仅修复逐药草稿试跑子运行的入口语义，以及父失败/取消后的已登记子运行和 pending 项收尾。草稿精确版本能合成执行；正式运行仍拒绝未发布或未 ready 版本；平台离线验收全部通过且无跳过；仓库根全量零失败/错误；两个专用测试库删除。无真实模型调用、服务重启、业务库写入、commit/push、模型配置变更；未读取或打印 `.env`。

## 只读取证和真实根因

业务库连接后的第一条 SQL 是 `SET default_transaction_read_only=on`，随后提交使下一个事务只读；查询没有经应用配置加载。

- 父运行 `1e8100db-7915-4d09-961c-f0b7ce949cbd`：`studio_eval`，精确版本 `3fb15a5f-9f71-476d-99f1-bbf9e3b195c2`，failed，`tool runtime failed: RUNTIME_NOT_READY`。created_at 至 ended_at 为约 6.096 秒。
- 版本 `3fb15a5f-…` 和旧草稿 `12386343-7409-4987-8f2a-68ae6bec43d2` 均 `deep_agent`、`runtime_status=NULL`、`is_published=0`。
- 三个子运行 `61d1b7e3-5e36-4d4f-b7eb-05a584fde6d5`、`10fa6446-186d-4104-b6d3-8e3cdf172949`、`46110be8-bd5a-4484-a981-c6c5bb98d335` 均 queued、started_at/ended_at 空，已有先前写入的取消意图。账本三项 running、五项 pending。再次只读核实三个子运行的 `llm_call_audit` 计数均为 0。
- 子运行已经复制父的精确版本、输入、快照和 `studio_eval`。`load_child` 已校验父子绑定、快照、内容指纹和当前病历 ACL；真正失败点是后续 `run_skill_sync` 无条件执行正式 deep_agent ready 检查，在 queued→running 领取之前抛出 `RUNTIME_NOT_READY`。调度器读取 future 异常，父随后失败，queued 子任务没有终态写入者。
- preview 取消接口原先对非 running 父运行提前返回；现有级联仅写意图，无法终止未领取的逐药子任务或关闭 pending 项。

## 最小修复

1. 仅宿主冻结的逐药子运行、且持久化 purpose 为 `studio_eval` 时继承精确版本试跑的 ready 例外；复用 `batch_trial` 的当前管理员/非 archived 校验，同时保留模板权限、病历 ACL、版本内容指纹和快照校验。普通调用传入 `studio_eval` 不能获得例外。正式逐药子运行仍要求发布版本和 ready。
2. 复用 `request_cancel_cascade`，增加仅针对 `record_per_object/v1` 账本的收尾：queued 原子写 cancelled/ended_at；running 仅写取消意图，由真实执行者写终态；pending 与已停止子任务对应项写 failed 加停止原因。保留 success 项及其封存结果，不增加数据库状态或迁移。
3. stream、同步和后台 worker 的父终态边界均调用收尾；晚停下的子执行者补齐父账本。preview 即使父已 failed/success/cancelled 也执行残留清理，保留原父终态和错误。
4. 登记子任务时锁定并检查父状态/取消意图。账本补发取消意图覆盖第一次后代查询后才登记的子任务；账本终态写入加锁并核对 attempt/child identity，重复清理不覆盖新尝试。

现有表格 `batch_trial` 试跑的是草稿包装流程，其病历子能力仍经过 published/ready 门禁。本修复复用其权限校验，不改变表格、正式入口、发布资格或模型策略。

## 合成回归

新增六项，并登记到平台离线 manifest 的两类逐药测试中（不重复执行）：

- `test_draft_trial_children_execute_without_ready_status`：NULL ready 草稿经 preview 父→三个真实宿主子运行→合成工具循环→共同封存，purpose/精确版本一致。
- `test_formal_draft_still_rejected_before_execution`：使用真实 runtime policy，正式未发布版本被拒，零模型请求。
- `test_formal_published_not_ready_still_rejected`：正式已发布但未 ready 版本被拒，零模型请求。
- `test_trial_child_rechecks_current_admin_permission`：冻结后撤销当前管理员权限，子执行被拒，零模型请求。
- `test_parent_failure_closes_queued_children_and_pending_items`：五项、并发三个；stream/sync/worker 三种入口的 preclaim 失败后，三个 queued 子任务终止、两个 pending 项收尾。
- `test_terminal_preview_cancel_cleans_residue_and_preserves_live_writer`：终态父再次取消、第一次后代查询遗漏子任务、queued/pending 收尾、running 保留终态写入者、成功结果保留、执行者晚停与重复取消。

修复前：NULL ready 草稿真实合成链路失败为 `RUNTIME_NOT_READY`；preclaim 失败后 queued 子任务未终止；模拟后代查询遗漏后 running 子任务没有取消意图。修复后上述针对性回归通过。中途为确认遗漏竞态停止了一轮未完成的广泛测试，并删除重建两测试库；该轮不计为通过证据。

## 最终验证

平台离线验收：最终代码执行 **746 项，失败 0，错误 0，跳过 0，退出码 0**（129.268 秒）；逐药组 33 项全部通过。日志：`/tmp/fantrial-acceptance-final.log`。

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/fantrial_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh
```

仓库根全量：**13,479 项，失败 0，错误 0，跳过 114，退出码 0**（655.353 秒，`OK (skipped=114)`）。跳过项没有计为通过；全量达到本任务的零失败/错误要求。日志：`/tmp/fantrial-full-final.log`。

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/fantrial_full_test \
PYTHONPATH="$PWD/backend" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -v
```

验收结束后通过本地 `postgres` 维护库执行两条 `DROP DATABASE ... WITH (FORCE)`；随后查询 `pg_database`，`fantrial_acc_test`、`fantrial_full_test` 返回空列表，均已删除。

最终 `git diff --check` 通过；HEAD/分支保持基线不变，index 无暂存改动。变更仅为五个 runtime/API 文件、逐药测试、离线 manifest 和本报告。

## 边界

业务库中的历史孤儿仅取证，未修复或改写。运行中的模型调用仍按现有协作取消规则等待执行者确认停止；不会伪造其 ended_at。未修改用户原有 `.codex-out/`；未暂存、提交、推送或重启服务。Now 为上述修复；Later/Not needed：表格试跑扩权、数据库新增状态、通用调度协议、模型策略变更均不纳入。
