# 通用 skill 工具循环预算修复

状态：READY。2026-10-07。

## 目标与边界

修复 `runtime_mode=default` 的原生工具循环，以及 `deep_agent/tool_runtime_v1` 的同类问题：输入、轮数或耗时预算耗尽时停止继续执行工具，发一次无工具收尾请求；收尾输入受同一上限约束，失败明确落为 `failed`，输出非空，引用仍由本次运行的宿主回执验证。

完成条件：mock 覆盖上述出口与引用底线，现有工具循环回归通过，在仓库根目录用新建的独立 `*_test` 库跑完整后端测试。没有业务专用判断，没有改 skill 内容、检索策略、模型路由或数据库结构。

分支 `fix/skill-tool-loop-budget`；开始时 `HEAD = origin/main = 440fae12ae8a60cf92a7ebe6825176b986e028bd`。开始时只有用户已有的未跟踪 `.codex-out/`，保持不动。

## 根因与修复

用户提供的真实证据：50 次执行中 14 次 execution/400；示例 run `8a2bed9b-f92b-420e-bf75-4690cff240c0` 的 prompt_tokens 为 `63732 → 66097 → 68462 → 70827 → 73192`，4 次 success/output 空并带 `tool_loop_max_rounds_reached`；32 次正常结果质量良好。此证据来自用户提供的 Claude 只读诊断，本次未重查生产库、未调用真实模型。

当前源码独立确认：原生循环只做旧工具结果 2000 字符的前缀截断，没有完整请求输入或总耗时准入；轮数出口虽传空工具列表，但缺乏明确收尾指令、预算检查和非空检查。前缀截断还可能删掉尾部出处/回执。deep-agent 在工具步数或轮数耗尽时直接抛错，没有收尾。

- `tool_loop_budget.py` 复用 `material_blocks.run_budget.estimate_tokens`（已有中文/JSON 样本校准的估算器）。每轮计算本次消息、工具定义及生成参数；模型解析和请求选项应用后，HTTP 发送前再次检查完整实际 payload，每次重试也检查。预算通过 ContextVar 按运行隔离，仅接入本次修复的原生循环。
- 默认单次估算输入上限 **60000 tokens**，由 `SKILL_TOOL_LOOP_MAX_INPUT_TOKENS` 配置。核查当前 `llm_model_registry` 定义、`ResolvedProvider`、`ChatCompletionTarget` 和通用 LLM 配置，没有现成的模型上下文长度字段；没有猜测模型规格，也没有扩展注册表或写模型配置。沿用当前模型解析、禁用模型检查和调用审计。
- 默认总预算 **900 秒**，`SKILL_TOOL_LOOP_MAX_SECONDS`；收尾预留 **120 秒**，`SKILL_TOOL_LOOP_FINALIZE_RESERVE_SECONDS`。普通请求 timeout 扣除预留，接近预留边界的请求超时转入收尾。宿主无法抢占正在执行的同步工具；若某个工具已经耗尽整个预算，返回明确收尾失败，不再发送超时请求。
- 输入将超限、30 轮原生循环耗尽、deep-agent 原有步数/轮数耗尽、进入时间预留区：禁止新增工具执行。一个 batch 中若前面的结果耗尽预算，后续调用补宿主停止回执，保持 assistant/tool 配对，不继续执行工具。
- 收尾额外明确要求：立即基于本次已返回资料答复，资料不足/未完成处标“需人工”，只用本次真实出处和原文。工具列表为空，不自动重试；模型仍返回工具调用、空白输出或 `finish_reason=length` 时，收尾失败。
- 必要时按旧到新压缩工具结果，逐级缩减未引用长文本，保留合法 JSON、工具配对、每个结果的出处标识和回执；历史 assistant 已引用的 source/chunk/ref/evidence-token 对象及已使用的原文段落保留原样。压缩为确定性删减，不生成新摘要或新证据。受保护内容/原始任务本身仍超限时，不发请求，返回 `failed` 和 `tool_loop_finalize_failed:input_cap`。
- 收尾输出继续走原有 `project_marker_citations`；deep-agent 继续走原有引用审计、Evidence Token、required coverage 和 CompletionReceipt 等现有后置验证。未知/跨运行伪引用不能通过宿主回执投影。没有降低引用或证据门槛。
- 失败输出明确且非空，不回显提供商错误正文。原生同步入口和后台 worker 已通过 `_runtime_result_terminal_status` 消费 `failed`，无需修改持久化逻辑。预算原因、压缩前后估算值、压缩次数及失败类别进入现有运行 trace。

## 改动文件

1. `backend/app/core/config.py`：三个运行预算配置项。
2. `backend/app/services/tool_loop_budget.py`：共享准入、通用压缩与单次收尾。
3. `backend/app/services/general_task_service.py`：原生循环和 HTTP 边界接入，非空失败保护。
4. `backend/app/services/deep_agent_tool_runtime_service.py`：原生工具循环预算/收尾，原有后置校验保留。
5. `backend/tests/unit/test_skill_tool_loop_budget.py`：22 个 mock 测试。
6. `backend/tests/unit/test_deep_agent_runtime.py`：把一项旧“耗尽即抛异常”的断言更新为“无工具收尾失败、任务快照保留”。模型在收尾阶段仍请求工具时仍判失败，未删除安全断言。
7. 本报告。

## 已执行验证

- 修复前相关回归：**345 tests，OK**，日志 `/private/tmp/toolloop-baseline.log`。
- 最终相关回归：**367 tests，OK**，日志 `/private/tmp/toolloop-focused-final.log`。含新增 22 项，覆盖输入/工具 schema 超限、轮数和步数、时间预留、batch 中止、压缩最新版/较早结果、回执和原文保留、保护内容无法压缩、收尾错误/空白/截断/额外工具调用、伪引用拒绝、完整 HTTP payload 发送前检查、收尾禁止重试、普通请求 timeout 预留。
- `git diff --check` 通过。
- 最终全量后端测试：**12887 tests，OK (skipped=114)**，耗时 **560.336 秒**，进程退出码 **0**；即 12773 项执行通过、114 项跳过，0 failures / 0 errors。日志 `/private/tmp/toolloop-full-final.log`，库 `skill_toolloop_final_20261007_test`。
- 之前一轮全量也通过：12879 tests，OK (skipped=114)，562.658 秒，退出码 0，日志 `/private/tmp/toolloop-full.log`。因随后补入时间边界修复及 8 项 mock 用例，该轮不作为最终版本全量结果。
- 最终全量包括 PostgreSQL 集成测试；已有 opt-in 真实 sandbox/外部服务等测试按仓库条件跳过，未把跳过项称为已验证。

最终全量命令（从本 worktree 仓库根运行；复用主 checkout 的 Python 环境，但 import 指向本 worktree）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/skill_toolloop_final_20261007_test \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-toolloop/backend \
PYTHONPYCACHEPREFIX=/private/tmp/toolloop-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -v \
  > /private/tmp/toolloop-full-final.log 2>&1
```

测试 bootstrap 跳过仓库 `.env`，设置 mock 模型、临时 storage/private Redis，限制网络为 loopback，拒绝生产 PostgreSQL 库及应用 Redis/Qdrant 端口；新测试所有模型 transport 和 sandbox 都为 mock。未读/打印 `.env`，未调用真实模型，未重启应用服务，未 commit/push，未配置禁用模型或供应商。

## 留待真实验证

未重复执行 50 张真实处方；mock 与离线回归证明控制流、请求准入、失败状态和引用约束，不证明收尾后的真实答案质量、实际 token 使用或耗时改善。真实输入质量复核需之后单独授权。当前 token 上限仍是估算值，沿用现有估算器的校准误差；原始指令与已引用证据无法放入上限时明确失败。
