# 深度检索父级继续补证据修复

状态：**PARTIAL**。根因已复现并修复，离线与完整回归通过；真实复测因请求捕获目录权限失败，未进入模型及父级继续分支，不能宣称真实验收完成。

## 目标与边界

合法且正确绑定的父级 `completion_review → continue(kind=evidence)` 决策，不应因宿主拒绝继续而变成整轮工具异常。真正独立、未完成的资料任务应继续；已关闭的同一资料目标应明确收尾，保留已复核的部分结果与未完成状态。

本次采用用户允许的第二条交付路径：**现有设计禁止重开时如实中文收尾**。不把 Q10/Q11 的部分资料结果当作完整答题成功，不新增重开任务或预算的机制。

工作区 `yxdp2-wt-drcontinue`，分支 `fix/deep-retrieval-completion-continue`，基线 `cfcdbc4224c56a971fb3d91baa6625cd31ad9235`；开始时与本地 `origin/main` 一致，包含 #844–#848。没有 fetch、commit、push 或修改主仓；初始 `.codex-out/` 保留。

## 根因证据

只读查询历史数据库，所有连接显式 `SET TRANSACTION READ ONLY`。证据来自原工具回执及 `agent_runtime.agent_entries`，不是从模型解释推断。

| 题目 | 原父级决策与工具结果 | 已关闭 request_scope | 要求继续的片段范围 |
|---|---|---|---|
| Q10 | `agent_chat_94f46fc3be8d5b57b1461b815086c6e0`，seq 238/249；invocation `01a121f1-687c-72a3-8fa4-a904beed082e` | `[0,46]` | `[29,45]`；required_result_refs=`["evidence_result_1"]` |
| Q11 | `agent_chat_9149fd4b17df5eb2af8cfefdd9d4a91b`，seq 342/353；run `agent_run_c556dd4693704bc4af3b69f94ea8a4f659f7848a15939db1` | `[0,72]` | `[21,71]`；required_result_refs=`[]` |

两个已关闭范围都覆盖整道原问题。`completed_results` 是局部任务关闭记录，**不是语义上已完整回答的证明**。父级希望补充的片段仍处于该范围。

离线测试使用历史精确模型参数、原问题与 request_scope，构造签名边界和 v2 已派发模型回执；不调用模型、不重放或修改历史运行。修复前两个子案例均抛出：

```text
_execute_composable_completion_review
  → agent_composable_parent_boundary_service.execute
  → _evidence_request_span
  → AgentControlledExcerptToolError:
      agent_composable_parent_boundary_closed_goal_replay
```

异常发生在依赖检查、证据单元投影及下一轮 Query 之前。`required_result_refs` 为空或非空均不是根因。

执行器 `execute_agent_runtime_tool_job_sync` 的通用异常分支只保留 `type(exc).__name__`，于是回执只见 `AgentControlledExcerptToolError`。Node 在已有父级边界后读到失败工具回执，再抛 `agent_parent_boundary_tool_failure`。这解释了为何日志看不到原始拒绝原因。

**此前潜伏，非 #846 引入。** 父级边界代码首次出现在 `c32d59540`（2026-09-18）。`0fb29c667^` 与 `0fb29c667` 中整个父级边界文件逐字节一致，见 `history.json`。#846 使生成器输入缩小后，这两题首次到达原来不可达的父级边界。

设计依据：Node 父级提示明确将 evidence continue 限于 genuinely different requested source task；Python `_evidence_request_span` 禁止与已关闭目标重叠；既有独立任务与 closed-goal 测试也验证这一限制。因此不能把重开同一任务伪装为新任务、清空已用预算或绕过复核。

## 最小改动

仅修改生产文件 `backend/app/services/agent_composable_parent_boundary_service.py`：

- 分离原请求片段定位和已关闭范围判断；原授权函数仍拒绝重叠范围。
- 对正确绑定但宿主不允许的 evidence continue，用现有宿主拒绝结构记录 `decision=uncertain`、`reported_decision=continue`、`host_limit_reason=closed_goal_replay`，无工具、无新预算，进入已有 terminal/finalizer。
- 中文收尾明确本轮不能重新补证据、已保留复核结果、未完成部分仍未核实，并提示下一轮明确剩余查证问题。
- 没有 catch 后伪造成功，也没有检索、候选或证据发布捷径。拒绝原因保存在带 hash 的宿主决策中，可诊断。

新增冻结参数 fixture 和离线测试；更新 `test_composable_review_fix_scope.py` 中一项旧异常断言，改为验证正常终止、宿主拒绝原因、后续动作拒绝和原范围授权仍抛错，保留不重开预算的安全含义。离线 manifest 只在末尾追加一组。Node 生产源码、模型、证据门、独立复核语义、#842 预算推导及 drquery2 复核容量预留函数均未修改。

## 验证

| 最终检查 | 实际结果 | 耗时 |
|---|---|---|
| 相关 Python | 129 项，0 失败、0 错误、0 跳过 | 0.952s |
| agent-runtime Node 全套 | 285 项，0 失败、0 跳过 | 40.405s |
| 平台验收 | 2276 项，0 失败、0 错误、0 跳过 | 555.765s |
| test-all | 14555 项，0 失败、0 错误，114 项默认跳过 | 944.026s |
| test-all HMAC proxy pytest | 3 项通过 | 0.12s |

`test-all` 最终退出码 0。114 项跳过属于默认未启用的 DB 集成、已退役路径、缺少私有历史 fixture、OS 进程元数据及外部 projector 检查，逐条原始理由在 `all-skips.json`。新增复现、相关 Python、Node 和平台验收均零跳过；没有把默认跳过计为已验证。

首轮精确复现：2 项测试，Q10/Q11 子案例各抛原异常；独立请求案例通过。新增测试覆盖 required_result_refs 非空与空、正确绑定的独立任务进入下一轮、绑定错误拒绝、终止状态持久化及后续动作拒绝。保留修复前 `before.log`，最终测试验证原异常被明确的宿主拒绝收尾取代。

失败轮也完整保留：平台首轮 14 个错误全因缺前端 tsx；Node 首轮缺本工作区 venv，第二轮因 Python 在隔离器之前导入默认 DB 配置而被测试连接保护拒绝。接入主仓现有依赖的只读链接、从最早导入起指定专用测试库后，完整重跑通过；没有安装依赖、修改主仓或改 Node 逻辑。test-all 首轮仅 1 项失败，为上述旧 closed-goal 异常断言；更新为等价安全边界验证，相关 129 项及完整 test-all 重跑通过。

测试全程串行，使用同一 test-all 文件锁；每次启动先检查 `pg_stat_activity`，达到 45 时每 60 秒再检查。记录见 `test-gate.jsonl`。使用专用库 `drcontinue_20261010_test`，测试结束删除；只读查询确认不存在，见 `database-cleanup.json`。manifest 仅末尾追加本次组。

Node 构建发现 HEAD 中既有 dist 超时常量落后于源码；本次构建产生的该无关 diff 已还原，最终没有 Node 源码或 dist 变更，说明见 `baseline-build-note.json`。

## 真实复测：未完成

严格只提交 Q10、Q11 各一次。题集来自原 `frozen-cases.json`，全新 session、空知识范围、`source_qa_mode=enhanced`。模型配置仅由主仓 `scripts/dev/run-with-local-env.sh` 加载；未打印登录凭据或配置值。

临时后端 8012、Node 8112 执行本工作区代码。后端禁用启动 bootstrap/修复及全局 reconciler；临时工具 worker 使用私有 Redis 6412、无 cron，确保异步工具由本工作区执行。临时进程间鉴权使用内存生成的临时值，模型配置没有更改。前三次准备失败均发生在提交问题之前，无模型调用（临时鉴权长度、登录返回字段和 Node 鉴权别名已调整）。

| 题目 | turn 耗时 / SSE 总耗时 | 模型调用数 | 父级 continue | 实际结果 |
|---|---|---|---|---|
| Q10 | 1.17342s / 1.22633s | 0 | 未到达 | `agent_runtime_gateway_terminal_missing` |
| Q11 | 0.57613s / 0.61221s | 0 | 未到达 | `agent_runtime_gateway_terminal_missing` |

Q10 run：`agent_run_e38f8175536a90dff8df1d908867aaa23982039e86b727ec`；session：`13af4cf5-8f0c-474d-be45-423ac1932f11`。

Q11 run：`agent_run_6971f7794b64243a49be4760d323b89624fa43fe4453468e`；session：`948bd273-56db-4dab-a45e-7fe99e63170c`。

两题都无工具调用、父级决策、finalization 或合格 CompletionReceipt，不能声称补证据/中文收尾真实成功。调用数按精确 run_id/source_id 关联（包含本 session 调用），不是时间窗口拼接。

**本次真实验收阻断原因**：模型网关在首个供应商调用前执行 `_write_evaluation_capture`，尝试将请求捕获写到 loader 的历史发布目录：

```text
agent_model_gateway_service.stream_model
  → _write_evaluation_capture
  → temporary.write_text
  → PermissionError [Errno 1] Operation not permitted
/Users/ryan/Documents/Codex/releases/yxdp2-host-replay-freeze-20260923/daily-model-capture/<id>.json.tmp
```

该路径位于当前可写范围之外，因此首个模型调用尚未发生就终止。这是临时验证入口的观察输出配置问题，不能用于判定业务修复成功或失败。最初覆盖的变量不是网关读取的变量；已修正验证脚本，仅在临时子进程设置 `AGENT_MODEL_EVALUATION_CAPTURE_DIR` 指向本工作区证据目录。修正后只做语法验证，**没有再提交问题**。用户限定的各一次提交已用完；若要完成真实验收，需要新增授权再各跑一次。

所有本次临时 PID 已退出，6412/8012/8112 无监听。8000/3000 的前后监听快照逐字一致，未重启主服务。没有修改主仓、commit、push、SSH、模型策略或手机界面。

## 交付与证据

`deep-retrieval-completion-continue.evidence/`：

- `Q10-boundary.json`、`Q11-boundary.json`、`runtime-sequences.json`：历史回执与原生事件摘录。
- `history.json`、`before.log`：潜伏版本证据与原始异常。
- `python.log`、`platform*.log`、`node*.log`、`all.log`、`*-exit.json`：实际测试结果；失败轮保留。
- `all-skips.json`、`test-gate.jsonl`、`database-cleanup.json`：默认跳过、连接数等待和测试库删除。
- `live.py`、`temp_backend.py`、`temp_worker.py`、`live-freeze.json`：临时验证入口与版本冻结；`Q*-live.json`：每题运行、调用、回执和答案；`temporary-backend.log`：实际权限异常。
- `temporary-cleanup.json`、`primary-listeners-*.txt`、`final-checks.json`：临时进程退出、主服务不变与最终检查。
- `source-hashes.json`、`verification-summary.json`、`privacy-check.json`：交付源码 hash、结果汇总与敏感值扫描。

当前完成的是同一已关闭目标的如实中文收尾及其离线安全回归；独立任务继续路径仍有效。真实复测与完整答题质量未验收。除此之外，不扩展预算、复核、模型或检索范围。
