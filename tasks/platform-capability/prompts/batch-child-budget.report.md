# 批量检查子运行预算与单项超时隔离

日期：2026-10-06。工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-batchtime`；分支：`fix/batch-child-budget`；基线及本地 `origin/main`：`551013f3634c9b34285909732d5ab1723ab4ab05`（含 #686）。未提交、推送、部署、重启服务或调用真实生成模型；未读取仓库 `.env`，未导出仓库副本。临时文件与测试证据均在 `.codex-out/`。

## 目标与根因

完成条件：冻结子版本的运行预算决定批量等待预算；单份超过预算只留下该份明确未完成状态，其他份正常汇总；父流程保存部分完成结果；取消不伪造子运行终态，continue 保留成功项且不重复启动仍活着的执行者；批量回归、全量后端独立库测试零失败，结束删除测试库。

Claude 提供的真实现象（本任务未再次调用模型或查询生产运行）：父 run `de8ade77-ece9-43c6-b2df-c21b8a7f0e2f` 包含 1238805 / 1217263 / 1223249；前两份约 66s / 74s 成功，大病历子 run `a02de556-4373-4b6c-9371-34cbce2038aa` 仍运行时被父层 300s 限制打断，父 failed，汇总该份 not_run。

当前基线代码独立核查确认：

1. `batch_check_service.py` 的等待及父预算都依赖固定 `CHILD_SECONDS=300`。
2. 并发循环在任何子运行达到 300s 时抛 `workflow_batch_child_still_running`，进入父级异常清理并给所有在途子运行请求取消，故一份问题扩大为整批失败。
3. #686 的 material 分批仍共享同一就诊运行预算；`material_blocks/run_budget.py` 的默认 `max_run_seconds=900`、`stop_supplement_seconds=720`。父层等待短于子运行获准使用的预算，成为新的阻塞。

## 修复与预算公式

预算来自冻结的 `check_record` 子版本：查询固定 skill/version，校验其 `content_hash`，调用原 `normalize_material_config` 展开 template、默认 limits 与显式 limits，读取 `material_plan.limits.max_run_seconds`。这与版本详情 `material_runtime_limits` 的来源相同；不读取当前最新版本，不使用用户输入的时间参数。声明无效直接拒绝，不静默退回较短预算。无 material plan 的子能力继续采用原 300s 默认运行预算。

定义：`N` 为冻结份数（1–50），`C=min(N, ENCOUNTER_BATCH_CONCURRENCY)`（默认配置 4），`R` 为该冻结子版本的运行预算，`G=5s` 为现有取消宽限，`H=600s` 为原控制预算。

```text
单份完整等待窗口 W = R + G
父批量预算 B = ceil(N / C) × W + H
```

使用完整调度波次向上取整：最后不足 C 份也需要一个完整子预算。控制时间覆盖父准备、持久化、轮询和汇总；父准备消耗仍通过 `remaining_parent_budget` 从同一个父起点扣除。停止补充的 720s 是子 runtime 内部政策，不代表子检查应在 720s 终止，故不拿它替代 900s。

- 当前三份 material、默认并发：`W=905s`，`C=3`，`B=1505s`。
- 同三份串行：`B=3×905+600=3315s`。
- 五份、并发 4：`B=2×905+600=2410s`。
- 显式子运行 450s：`W=455s`；非 material：`W=305s`。

`child_wait_seconds / concurrency / budget_seconds` 随父 `_batch_check` 元数据冻结；执行、continue 和 janitor 使用同一公式。运行中更改并发配置不缩短旧批次预算。旧批次在重新进入运行时，先核对原哈希、输入、包装版本、台账及旧预算公式，再更新这三个宿主时间字段；原子 run、病历绑定、报告与尝试历史全部保留。无需重编译或发布 Skill。

## 超时、汇总与 continue 语义

- 每份到 R 时仅对该子 run 提交原取消请求，等待 G；成功保存的报告正常接纳，其他份继续执行。
- 超时项的迭代台账为 `pending`，带 `workflow_batch_child_still_running` 和安全原因 **“子检查超时/仍在运行，可稍后继续核对”**。这是父层的未完成记录，绝不把子 `general_runs.status` 强写为 failed/cancelled；只有子生命周期能确认自己的终态。
- 即使子执行者响应取消并已保存 cancelled，该次超时仍按 `not_completed` 投影，不混为普通检查失败。没有成功报告的问题数保持未知，不造出“0 问题”。
- 父 `general_runs.status=success` 表示控制流程已完成并保存汇总；业务结果 `output_object.batch_status=partially_completed` 表示存在超时未完成项。沿用现有生命周期状态集合，不新增数据库状态。三份中一份超时时，汇总 `success=2 / not_completed=1 / failed=0 / not_run=0 / total=3`，`unfinished=true`；其他两份的原报告与计数保留。
- 成功报告可能本身为 partial；报告内容完成度继续采用原投影，不能把父控制成功说成所有临床检查完成。
- 已取消但未退出的工作线程不继续占住后续病历的唯一工作槽。正常准入仍受冻结 C 控制；未退出执行者保留原 run、连接与锁，线程池容量最多为冻结 N（现有限制 50）。因此极端不响应取消时，物理在途线程可暂时超过 C，代价是允许余下病历继续；没有新增服务或运行轨，也不能声称取消请求已经停止厂商调用。
- continue 保留 `success` 项，核对已晚到的成功报告并复用；失败/取消的旧子执行者确认锁已释放后，沿用原冻结快照克隆新的尝试。仍 running 的旧子运行只观察、请求取消，不重新提交；即使数据库已有失败终态但执行锁尚未释放，也只标该项未完成，不阻断余下项。
- 用户取消、全局配额暂停及数据库控制写失败仍保留原处理；本任务仅隔离子检查等待超时，没有取消原 runtime 自身的 900s 运行政策或增加生成预算。

## 文件

| 文件 | 改动 |
|---|---|
| `backend/app/services/batch_check_service.py` | 冻结预算与并发、旧时间元数据升级、janitor 对齐、单项取消/超时隔离、继续时活执行者锁隔离、未完成投影 |
| `backend/app/services/workflow_v2_iteration_store.py` | 超时项安全原因 |
| `backend/app/services/general_workflow_v2_runtime.py` | 保存 `partially_completed` 业务结果 |
| `backend/tests/unit/test_batch_child_budget.py` | 新增预算、超时隔离、父结果/计数、continue、取消、旧批次升级与 janitor 测试 |
| `backend/tests/unit/test_batch_check_s3s4_pg.py` | 原“超时终止整批”断言改为单项隔离；保留不伪造终态断言 |
| `backend/tests/unit/test_batch_check_s3s4_contract.py` | 默认运行预算加宽限后的数值断言 |

## 离线验证

新增测试先在基线执行：5 项错误，证明缺少预算推导接口和冻结字段；证据 `.codex-out/batch-child-budget/red.log`。

最终批量相关回归 **98 项，0 failures、0 errors、0 skipped，33.425s**。包括原启动、发布版本固定、冻结/绑定原子性、并发、取消、配额、汇总、导出、创建助手接线及新增 11 项测试。证据 `.codex-out/batch-child-budget/batch-regression-final.log`。

新增断言包括：默认/显式/template 的实际预算；完整调度波次；模拟 450s 后成功且 300s 不触发取消；新预算 janitor；并发配置变化不缩短冻结预算；旧批次升级不重建子项；终态但仍持锁的执行者隔离；超时响应取消仍是未完成；迟到成功复用；通过真实父 `_run_task` 和 continue 验证部分完成保存、2+1 汇总、立即 continue 不复制活子运行、确认取消后仅重跑一份。

**最终冻结稿全量后端：12,573 项，0 failures、0 errors、114 skipped（实际执行 12,459 项），unittest 541.686s；含进程初始化与退出的 runner 560.772s，退出码 0。**

六个生产/测试文件的 SHA-256 在全量执行前后完全一致。数据库隔离连接日志仅包含 `batch_child_budget_full_test`；网络隔离日志 0 条。全量结束已 drop 两个本任务创建的独立库，`pg_database` 复核剩余数 0。执行文件 `.codex-out/batch-child-budget/full-suite.py`，日志 `full-backend.log`，隔离日志 `full-isolation/`，冻结前后哈希及 drop 确认 `verification.json`。测试进程使用原 `tests.support.test_env` 跳过仓库 `.env`、mock 模型、隔离 Redis、限制网络及数据库目的地；`TMPDIR`、缓存、fixture 和报告全部定位 `.codex-out`。独立库为 `batch_child_budget_full_test`，批量回归库为 `batch_child_budget_test`；runner 在全量结束后删除两库并查询剩余数。

## Claude 真实复验步骤（尚未执行）

1. 确认 backend 与执行 worker 实际加载本 worktree 修复代码：记录进程 cwd、基线 SHA、三个生产文件 hash。按已有启动/发布授权处理进程切换；本任务没有重启服务。保留当前批准的非禁用模型、专业检查策略、KB 和 900s 子 runtime 政策。
2. 从旧父 `de8ade77-ece9-43c6-b2df-c21b8a7f0e2f` 的冻结台账取 **同三份** encounter_id/version_id、子 skill/version、focus 和包装版本；分别核对 1238805 / 1217263 / 1223249。不要用展示编号当 encounter_id，不重新选最新病历版本，不把其他历史试跑样本替代这三份。
3. 通过 `GET /api/v1/skill-runs/batch-check/readiness?skill_id=...&skill_version_id=...&trial=false` 核对正式包装就绪；使用 `POST /api/v1/skill-runs/batch-check`，请求 `{skill_id, skill_version_id, encounters:[{encounter_id,version_id},...], focus, trial:false}` 创建第一次正式批量。第二次使用完全相同的三份冻结输入，创建独立的新父 run。不要为复验擅自发布包装流程；发布条件不满足时明确报告，管理员试跑须单独标记 trial，不能冒充正式证据。
4. 两轮均记录父 ID、六个子 ID、skill/version/hash、开始/结束、耗时、cancel_requested_at、error_stage、冻结 W/C/B。默认配置三份应为 `W=905 / C=3 / B=1505`。通过 `GET /api/v1/skill-runs/{parent}/batch-check` 和保存的子报告/trace 检查；1223249 超过 300s 时不应因父等待层触发全批取消或父 failed。未超 300s 的实跑只证明正常完成，不能单凭它证明 300s 负例；负例已有注入时钟测试。
5. 对每份核对最终报告、台账和 #686 分批的实际材料交付；仍未查的条目必须有具体原因。不得把父 success、0 问题或已保存格式当专业检查完整成功；药师独立评审结论与病历/指南证据。
6. 如真实子运行仍越过自身预算，检查只有该项收到超时取消及 `not_completed` 原因，其他两份报告仍可读/导出；父控制终态应 success、保存的 batch_status 应 partially_completed，汇总计数分区相加等于三份、该项问题数未知。不要修改真实配置把 900s 缩短来制造验收结果。
7. 对真实未完成批次调用 `POST /api/v1/skill-runs/{parent}/continue`：活执行者不能增加新子 ID/attempt；确认失败/取消且锁已释放后仅未完成项出现新 attempt，另外两份的子 ID、报告内容保持不变。若两轮全部完成，continue 应不再启动子检查；不要人为取消已完成项制造重跑证据。旧失败父可额外复核 continue，但要区别于两轮新正式批量统计。
8. 记录两轮汇总计数、是否超过 300s、未完成原因、continue 的旧/新 ID 及药师结论，附真实模型 usage。若是子自身预算、配额、源材料缺口或专业判断失败，应按实际层报告，不能重新归因于已修的父 300s 限制。

## Now / Later / Not needed

Now：冻结预算、单份超时隔离、取消与 continue 语义、父部分完成结果、批量及全量离线验证。

Later：Claude 同三份病历两轮真实复验与药师核查；独立授权的发布/部署。

Not needed：提高原子 runtime 900s、修改补充窗口、修改 Skill、变更全局模型政策、新基础设施、UI 改版、扩大模型基准测试。

## 冻结生产补丁 SHA-256

| 文件 | SHA-256 |
|---|---|
| `backend/app/services/batch_check_service.py` | `ed94947c14efbf992043e009169eab6f6ad566707bca3884dd366b79b96a63dc` |
| `backend/app/services/general_workflow_v2_runtime.py` | `8933ad2a046a0d7f8d560272ca36a224e8b82d31dea5faa3e39ba288e0ceae8f` |
| `backend/app/services/workflow_v2_iteration_store.py` | `6dd3fbf39ddc02fff1c7a246271b93ab0b053c9e4bdd7969059c631f000c0b43` |

状态：实现及离线验证 READY；Claude 两轮真实模型与药师复验尚未执行，未部署。
