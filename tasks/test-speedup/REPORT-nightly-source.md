# 夜跑与部署前全量：锁定远端 main 提交

代码和本机副本已更新，定向回归及固定冒烟 **113 项全部通过**。真实主仓 dry-run 被沙箱禁止写入 `.git/FETCH_HEAD` 拦住，尚未达到要求的 `status=dry_run`；需要 Claude 在沙箱外复验，不能宣称已完整验收或部署门禁通过。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-nightlyfix`；分支：`fix/nightly-source`；基线/当前 HEAD：`662e0ce7e8a996cd4b33f5ca167f1d2e1a7f1884`。本任务未提交、未暂存。

## 根因与改法

旧脚本从主仓当前 HEAD 取 SHA，并以分支名、tracked/untracked 状态决定是否开跑；建好快照后还每两秒检查主仓变化。这把主仓的无关活动误当成快照污染，导致夜跑跳过、部署前门禁失败。开始检查时，真实主仓有 4 项 tracked 改动、616 项 untracked；本任务未清理这些文件。

现在只在开跑前执行一次 `git fetch origin +refs/heads/main:refs/remotes/origin/main`，解析 `refs/remotes/origin/main^{commit}` 并锁定 SHA。显式抓 main，避免远端 main 删除或 fetch 配置变化时误用陈旧 tracking ref。fetch 失败即失败，不使用旧缓存放行。

- 夜跑不再检查主仓分支、工作区或未跟踪文件，也不因运行中主仓 HEAD/文件变化中止或作废结果。
- 部署前只接受 **fetch 后 origin/main 的 40 位完整 SHA**，不接受祖先、分支名、缩写或其他分支提交。选择相等而非允许祖先，规则更小，且避免误将旧 main 提交当作本次部署目标。
- 通过 Git 对象核对该 SHA 中确实有 `scripts/dev/test-full.sh`；实际仍是 `clone --shared`、detached checkout 固定 SHA，再执行快照内的全量入口。主仓入口被本地修改或删除不影响它。
- `.venv` 和两处 `node_modules` 仍复用原有软链；收据新增 `dependencies`，记录解析后的目录路径及 `mtime_ns`。工作区已有三条依赖软链，无需新建。
- 保留互斥锁、非零退出阻断及 summary 核对：revision 相等、`backend_only=false`、`successful=true`。部署前 dry-run 始终返回 1，不能放行部署。

仓库改动仅为 `scripts/dev/test_nightly.py`、`backend/tests/unit/test_test_speedup.py` 和本报告。外置两份运维说明同步了上述规则：`~/.yxdp2/ops/README.md`、`~/.yxdp2/ops/test-gate-deployment.md`。未改产品代码、选测策略、全量运行器或部署脚本。

## 测试与边界

| 验证 | 实际结果 |
|---|---|
| `scripts/dev/test-affected.sh --dry-run --report-dir ~/.yxdp2/logs/tests/nightly-source-selection-20261111` | 成功生成计划；现有策略把 `scripts/dev/test_` 视为共享核心，要求回退至 1,283 个后端模块及 203 条前端命令。**未执行这份全量计划**。 |
| 现有 `suite_runner.run_backend`，单 worker、300 秒超时，定向模块加策略中的固定冒烟 | **113 passed、0 failed/error/skip、missing/extra 均为空，10.586 秒；cleanup_errors=[]**。 |
| `git diff --check` | 通过。 |

“选测入口执行测试”与“不跑全量”在当前策略下不能同时满足。遵守本次明确的不全量限制：只对选测入口 dry-run，再调用已有隔离运行器跑 `unit.test_test_speedup`（33 项）及 `unit.test_check_items_contract`（36）、`unit.test_forbidden_models`（36）、`unit.test_test_env_bootstrap`（8）。未改清单或绕过其规则宣称选测通过。

夜跑相关的 11 项回归使用临时合成 Git 仓库、真实本地 fetch/clone/checkout，以及只写 summary 的微型测试入口，不运行项目全量。覆盖脏 main/feature、陈旧 tracking ref 刷新、源入口删除仍用提交内入口、运行中主仓 HEAD/文件变化、正确完整 SHA 接受、缺失/缩写/非 main/祖先 SHA 拒绝、predeploy dry-run 拒绝、fetch 失败、远端 main 删除、远端提交缺少入口、非法 summary 和测试进程失败。

收据：

- 选测计划：`~/.yxdp2/logs/tests/nightly-source-selection-20261111/selection.json`。
- 最终定向结果：`~/.yxdp2/logs/tests/nightly-source-targeted-final-20261111/summary.json`，逐项事件及 worker 原始日志在同目录。
- 本次自建库：`yxdp2_suite_1111080307_d5da6427_1_test`，运行器回收成功。业务库未访问；测试使用 mock，不调用外部模型。
- 首轮定向收据保留于 `nightly-source-targeted-20261111`：5 项失败来自新合成仓库未提交 backend/frontend/agent-runtime 父目录，建依赖软链时找不到父目录。补齐夹具后按同一计划重跑，得到上述最终 113 项通过；未改产品代码处理夹具问题。

## 本机安装、备份与真实主仓 dry-run

2026-11-11 08:04:05 已复用 `scripts/dev/install-test-nightly.sh` 从开头到 `plutil -lint` 的安装段：保留其原脚本路径计算 TASK_ROOT，执行原有备份、复制、生成 plist、权限设置和校验。**没有执行其末尾任何 launchctl 命令**，因为用户明确把载入交给 Claude，且本轮不得重启服务。安装器源码未改。安装后的两个文件已逐字节核对与本工作区一致；plist 校验通过。本轮未判定 LaunchAgent 当前加载状态。

安装证据：`~/.yxdp2/logs/nightly-source-fix-20261111/installation.json`、`install.log`。

备份路径：

- `/Users/ryan/.yxdp2/bin/test-nightly.sh.bak-20261111-080405`
- `/Users/ryan/.yxdp2/bin/test_nightly.py.bak-20261111-080405`
- `/Users/ryan/Library/LaunchAgents/com.yxdp2.test-nightly.plist.bak-20261111-080405`
- `/Users/ryan/.yxdp2/ops/README.md.bak-nightly-source-20261111-080405`
- `/Users/ryan/.yxdp2/ops/test-gate-deployment.md.bak-nightly-source-20261111-080405`

回退本机文件时，将对应备份 `cp -p` 回原路径即可；本轮未加载服务，无需为了回退文件执行服务操作。仓库改动留给 Claude 审核和提交。

重装后实际执行：`bash ~/.yxdp2/bin/test-nightly.sh --dry-run`，使用默认真实主仓 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2`。退出 1，收据 `status=failed`、`reason=CalledProcessError`，不是 skipped，也**不是 dry_run 成功**。原始 fetch 错误：

    error: cannot open '.git/FETCH_HEAD': Operation not permitted

收据与日志：`~/.yxdp2/logs/nightly-tests/20261111-080420-nightly/{receipt.json,fetch.log}`。安装前从本工作区入口复现了相同沙箱拒绝，证据在 `~/.yxdp2/logs/nightly-source-check-20261111/20261111-080231-nightly/`。没有重试绕过权限，没有回退使用旧 SHA。

## 剩余动作

Now：Claude 在沙箱外执行 `bash ~/.yxdp2/bin/test-nightly.sh --dry-run`，核对 `status=dry_run`、`reason=origin_main_ready_no_tests_executed`、revision 为该次 fetch 后的 origin/main，并检查三处依赖目录元数据。此项通过后才可将本修复记为 NIGHTLY_FIX_READY；LaunchAgent 载入仍由 Claude 处理。

Later / Not needed：本次无需扩展部署 SHA 祖先兼容、变更选测策略、跑全量或改产品逻辑。真实部署前全量仍由原门禁负责，不可用本次定向测试或 dry-run 替代。未碰两机、未重启服务、未调用外部模型；会话精确 token 用量未由工具提供。

NEEDS_DECISION
