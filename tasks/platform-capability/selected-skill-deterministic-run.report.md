# 用户明确指定能力时的宿主确定性执行

**READY。** 指定/默认能力的宿主执行、原文绑定与回归已完成；A、B、PPI 实际运行成功，最终平台验收 2,867 项通过、零跳过。没有提交，由 Claude 按交付清单提交。

## 目标与因果链

工作区 `yxdp2-wt-selectrun`，分支 `fix/selected-skill-deterministic-run`，基线 `41c348644124ff70a5e3097f7bd510db5931faa6`。完成条件：requested / 会话默认能力由宿主执行，能力输入保留冻结原文；普通聊天与贴内容提问不变；A、B 与合成 PPI 回归实际运行成功；相关单测、Node 构建/测试、零跳过的平台验收通过。没有 Git 写操作。

#896 修复了模式优先级、版本冻结和提示可见性，仍把是否执行交给模型。普通 Pi 会话的 `_default_agent_chat_prepare_body` 仅构造初始消息；选择续跑的 `accept_turn` 恢复 `execution_request`、原始内容上下文及 `selected_content_source`，这些事实本身不会 dispatch 能力。旧 Python Default Agent 的 `deep_agent_tool_runtime_service` 则已有首轮模型前的 `_dispatch_synthetic_decision_tool("run_skill", …)`。固定能力会话的 `_handle_pinned_skill_turn` 直接调用 `run_skill_sync`。因此不能把历史 Pi 续跑的成功频率当作宿主确定性保证。

本次还现场发现，两个命名验证能力当前均投影为 `dedicated / pinned_skill_chat`，没有满足 Child 的 v3 completion contract。这解释了为什么“冻结目标然后一律强制 Child”仍不足够：原 run_skill 正确返回专用入口选择，而不创建 Child。未发布或修改技能，也未放宽 Child Completion Contract。

## 实现与复用

- 将已有宿主选择 dispatch 的参数构造收敛到 `CapabilityDecisionState.selected_execution_args`，requested 与 default 都使用冻结目标；保留确认过的 content_source，普通指定请求使用 request。旧 Python 路径也调用该 owner。
- Pi 首轮通过现有 Host start 返回宿主决定的 run_skill 调用，再走原 Harness 持久化工具批次、Tool/Domain Gateway、实际 claim/dispatch、ToolReceipt 与 CompletionReceipt。没有伪造模型审计或模型收据，也没有消耗虚假的模型轮次。round=0 只准入与宿主冻结调用逐项相等的 run_skill；其余工具、不同能力及改写原文仍被拒绝。实际 invocation 是重放边界，拒绝的 envelope 不会形成无限重发。
- Node 使用 Host 冻结的所选能力超时，持久化该值供恢复使用。首轮隔离验证暴露了 Node 通用超时 1,800,000ms 与目标冻结超时 1,020,000ms 不一致，导致原截止门正确拒绝；现在同步实际调用超时，没有扩大截止门或更改策略身份算法。
- `dedicated / pinned_skill_chat` 复用原固定能力执行器，在当前聊天中执行本轮目标，不改变会话默认能力、不创建或归档其他任务。权限与发布版本仍经原 policy 冻结及 public-run owner 再验证；本轮输入调用原 `resolve_content_source(kind=request)`，不掺入历史会话文字。原固定会话未传 execution_request 的行为保持不变。
- 专用动作投影由现有 fresh dedicated 路径提取并共用，不能用 can_launch 替代 can_delegate。病例任务入口和不可用入口明确拒绝当前普通聊天执行；缺少必填文件按原 launch validator 在 Node 或模型请求前明确拒绝，不改走资料问答。
- 专用执行复用原消息接收与 first-turn replay。原文或请求身份不一致返回 409，同一请求重放不会因会话默认能力变化而重新执行。
- 移除 #896 的“平台已冻结本次能力选择…”提示前缀。初始内容恢复为原 execution_request / 用户原文；未指定能力的内容逐字不变。

本次只改平台调度与回归，不创建、改造、接线或发布具体 Skill。已读 Skill 创建协议；具体资产库存/发布确认步骤不适用。既有专用执行与 Child 执行各自的证据、产物、完成规则保留，专用执行没有冒充 Pi CompletionReceipt。

## 真实验证

使用本工作区隔离后端 8037、Node 8137、私有 Redis 6437，独立 runtime schema，lifespan off；模型配置仅通过主仓 `scripts/dev/run-with-local-env.sh` 加载。模型 HTTP 发送前的同步/异步共用计数器上限 60，跨临时进程保留计数。日志过滤连接信息、认证、内部绑定与签名；不保存或打印真实患者材料。

临时执行者直接立即调用本工作区 `execute_agent_runtime_tool_job_sync`，保留真实 claim/dispatch/receipt，避免主仓 8000 reconciler 抢领共享 public 域任务。本次不修改生产领取策略。

最终 A、B 使用真实已发布能力“走查：说明书禁忌要点摘录”，没有测试能力替代：

| 用例 | 实际运行 | 结果与输入 |
|---|---|---|
| A：新会话，source_qa + requested | `4d33608c-3eec-463a-8ca6-9e37555c8f71` | success；能力与冻结发布版本一致；能力输入逐字等于本轮合成说明书请求 |
| B：已有会话先聊一句，enhanced + requested | `630c0f3d-7c00-430f-a20b-9263d5876e99` | success；能力与冻结发布版本一致；输入逐字相等，未混入前一轮“你好” |
| PPI：贴合成病历 + 点评 PPI → 选“PPI处方点评（通用逐项版）” | `07f38aa5-e633-4863-a608-b1bc9074a568` | success；现有 dedicated 续跑，原文完整、冻结请求与专用 original_user_request 均等于合成病例，父 Agent 关联保留 |

PPI 首轮确实产生能力候选；按现场 action 走原 fresh pinned API，而非假造 inline 候选。现有固定能力输入会加包装，所以第一份采集器的“全文等于原文”断言误报 False；原始 `attempt-3/live-results.json` 保留这个结果。只读 `ppi-regression-proof.json` 按既有固定入口的正确回归条件核验：完整原文、原始请求、版本、父任务关联与成功状态；未再调用模型来修饰这一结果。inline 选择续跑的来源冻结、重放与权限通过现有及新增单测验证，未将本次 dedicated 实测冒充 inline 实测。

首轮仅截止拒绝，无外部模型发送；第二轮确认 Child 门返回 dedicated CTA，保留失败证据；第三轮 A/B/PPI 实际运行；最终对收尾后的代码再复测 A/B。最终 A/B 输出还只读核对了非空及三项合成禁忌关键词，见 `selected-output-check.json`。总计外部模型及嵌入发送 **41/60**，计数包括失败/尝试及嵌入，严格不超过模型请求上限。实际模型为 qwen3.8-27b，嵌入为 bge-m3，没有 MiniMax。

证据：`live-results.json`（最终 A/B）、`attempt-3/live-results.json`（完整 A/B/PPI）、`ppi-regression-proof.json`、`live-http-budget.json`、`live-cleanup.json`。

## 离线验收

| 验证 | 最终实际结果 |
|---|---|
| 新增与直接相关回归 | 32 项通过；覆盖 requested/default、source_qa/enhanced、新/已有会话、缺少文件、权限/版本拒绝、原文与重放 |
| 引用改动模块的全部单测 | 116 个模块，发现 2,173 项；2,167 项执行通过，零失败/错误；6 项既有退役 Python Chat 固定跳过 |
| Node TypeScript / dist | tsc exit 0，dist 同步 |
| Node 全集 | 311/311，失败/错误/跳过 0 |
| 平台最终验收 | **2,867/2,867，失败 0、错误 0、跳过 0；694.712 秒** |
| manifest | 原 124 组顺序与成员不变，仅末尾追加新回归组 |
| Git / 本地服务 | diff --check 通过；主仓 8000/3000 HTTP 200；临时端口无监听、验证域任务非 terminal 数 0 |

引用清单先按生产 Python 模块名检索，再以 AST import 和 Node 文件引用补齐；最终按完整 116 个模块在新的独立测试库重跑，清单及最终日志为 `related-modules.json`、`related-summary.json`、`related.log`。6 项 retired Python Chat 固定跳过不代表执行通过，也不在平台验收中。

最终平台记录见 `platform.log` 与 `platform-exit.json`。一次完整初跑 2,866 项出现 1 个测试入口格式失败：四个 Node 传输回归实际全部通过，但 Python 验收检查要求 spec 的“✔”输出，临时 wrapper 默认输出 TAP。修正验证入口为 spec 后，单模块先通过，再在新测试库重跑全部平台验收；未改生产或该测试的判定。`platform-tap-reporter-failure.log` 保留原失败。

收尾负向回归还证明，新增前置冻结原先绕过了原 ValueError → HTTP 422 映射；补回该映射后，权限/版本拒绝在执行前维持原返回码。修复前日志为 `targeted-permission-error-before-fix.log`。输入门及错误映射尚未完成时的两个中断验收不作为通过证据；最终验收包含所有最终改动。

测试全部使用独立测试库与私有 Redis。相关全集中的旧 ECL DB 测试要求 skills 表已有基础行；用原 create_skill 在隔离测试库建立合成 draft fixture，不改生产或测试逻辑。缺少前端依赖与 Node Python 解释器的初跑失败通过本工作区临时依赖链接修正；Node 跨语言 fixture 的配置缓存通过显式隔离测试库修正。失败与中断只作为诊断，不采用为通过证据。

manifest 仅在既有 124 组末尾追加 `selected_skill_deterministic_run`；`manifest-check.json` 验证原组顺序与成员逐项不变。Node dist 已由本工作区 tsc 同步。`git diff --check` 通过。

## 边界与交接

Now：宿主确定性选择执行、原文绑定、输入缺口与重放回归、A/B/PPI 实测与交付报告。Later：共享 public 域任务的跨实例领取归属；本任务不改全局 reconciler。Not needed：增加模型提示、模型重试、扩大真实评测、补写或发布技能契约、调整模型与部署策略。

仅修改本工作区文件。没有 Git 写操作、commit/push、主仓修改、服务重启、SSH 或技能发布；提交由 Claude 完成。临时实例已经退出，3 处任务创建的依赖链接与 11 个任务测试库已清理；真实验证的审计 schema 与记录保留供核验。隔离真实验证启动门观测为 24、24、23、30，最终平台验收启动门为 23，均小于 45；脚本保留达到阈值时每分钟重查一次的门。最终文件清单与哈希见同目录 evidence 的交付清单。
