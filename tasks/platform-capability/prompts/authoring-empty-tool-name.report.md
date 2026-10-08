# 流程新建空工具名：根因与修复

状态：**READY**（本机修复及验收完成；未部署中间机）。

## 冻结目标与范围

在 `fix/authoring-empty-tool-name`、基线 `0342b3a6a1be3be0ee260befafbc44f40190dd9a` 修复目录差异触发的 V2 创建失败。完成条件：本机复现相同失败；中间机规模目录下原流程新建/修改断言通过；空名/未知名调用在执行前共享一次协议纠正；执行中的编辑失败仍严格失败；定向单测及两个指定离线脚本通过；独立测试库和临时软链删除。

仅修改 V2 模型上下文和工具循环的协议预检。没有修改冻结六题、评测成功条件、目录资格/ACL、编译器、路由、模型策略或部署。未 commit/push。交付时 HEAD 仍为上述冻结基线；本地 `origin/main` 引用为 `4a6ad49a8519b030c0ba4e0dd5ac6fcf9cc43935`，已经不同于任务指定基线。没有执行 fetch、rebase、merge 或变更 Git 引用；本次结论只针对指定 0342b3a6a 增量。

## 原因：同一目录触发同一失败

中间机两条记录均核实：`llmh_b010e2012dc344679a94b4df4e04cc84`、`llmh_b51aa051424742fea7ef485becc93f31` 为 5/6，仅 `workflow_v2_build` 报 `candidate_invalid: unknown tool: `。审计表没有原始响应字段，只有请求哈希、用量与生成参数，因此另做一次只读单题复现捕获响应。

| 条件 | 能力数 | 首轮 prompt tokens | 首轮结果 |
|---|---:|---:|---|
| 中间机原生产代码与目录 | 53 | 196,431 | 8 个 function.name 均为空，整轮失败 |
| 本机重放中间机完整首轮上下文 | 53 | 196,431 | function.name 为空 |
| 本机同一上下文，仅投影重复 runtime 目录 | 53 | 25,257 | 真实函数名和结构化参数正常 |
| 本机修复后原六题、本机真实目录 | 14 | 17,364（新建题） | 6/6 |

中间机目录首个可用文本能力为 **BMI计算**，精确 pin 为 `f5f3bcc8-9570-4ffa-80de-f3647d02cce4 / a1ae023c-fca9-4da6-befd-de875bf72730`，输入键 `user_input`；本机原目录选中 **PPI-Single Agentic点评**，输入键 `prescription_json`。

因果证据：

1. 原中间机首轮请求与本机完整上下文重放的 `request_hash` 相同：`172924caa2a9b94bf4bb0b62fe0196b06c5e655dec01478196da67929f8b5ee0`。故换机器不会消除失败。
2. 上游原始响应实际包含 `function: {"name": "", "arguments": ...}`；没有名字藏在另一字段。`chat_tools_exact` 如实归一化，没有丢失名字。不能从参数猜测函数名。
3. 上游 `finish_reason=tool_calls`，completion 886 tokens，max_tokens 8000；不是输出额度截断。无法据此证明服务商内部是否曾处理/截断输入，也不作此推断。
4. V2 上下文同时传入完整 `runtime_capability_catalog`（472,261 字符）、`node_catalog`（30,655 字符）、`available_skills`（22,844 字符）。完整目录的 `entries` 单独有 395,212 字符，包含重复节点/资源契约、其他 Skill 运行工具及验收审计元数据。这些不是 V2 图编辑所需的另一个契约。
5. 只移除完整目录的重复内容，保留同一 BMI 名称/输入、全部 53 个能力的精确版本、资格状态、全部节点契约和请求，即恢复正常函数调用；首轮输入减少 **87.14%**。修复后快照复跑使用的模型端点指纹与中间机一致。

可证实的应用根因是：V2 消息未经按运行路径投影，重复注入了完整目录，目录差异把模型输入推到会产生畸形函数输出的条件。实验不能区分模型内部的长上下文退化、服务商工具解析实现或其中无关内容的具体作用；不把其中某一种内部机制冒充已证实事实。也没有证据指向 BMI 名称、某个恶意描述或自定义工具 schema。

复现命令见该目录 `commands.md`，摘要见 `summary.json`。证据均位于 `tasks/evidence/authoring-empty-tool-20261008/`：`middle-before.json`、`middle-dependency.json`、`local-inventory.json`、`local-replay-original.json`、`local-replay-projected.json`。

## 修复行为

- `_workflow_v2_context_message` 的 runtime 目录只保留版本、修订、可用范围与选择政策；完整节点、能力、文档/集合和操作仍各通过原有视图交付一次。没有 top-N、截断或隐藏能力；宿主继续持有完整目录用于原有资格校验。
- `protocol_correction=True` 时先检查整批工具名，空名/未知名的整批调用均不执行，包括其中有效的编辑/finalize；不将畸形 function envelope 发送回提供商，不推断名字。宿主给出准确工具名列表，允许一次重新发出。
- 与“无工具调用”共享同一个 `corrections_used`，没有增加重试额度。拒绝批次消耗其全部工具调用计数；轮数、时间、取消、参数预检与编译/最终提交规则均保持。
- 第二次协议错误仍失败。真实 executor/编辑异常仍整轮失败；没有把已经执行的编辑失败变成可继续编辑的成功。
- 未开启 protocol_correction 的路径保持原行为。

生产改动文件：`backend/app/services/general_authoring_session_service.py`、`backend/app/services/general_authoring_agent_service.py`。新增测试 `backend/tests/unit/test_authoring_empty_tool_name.py` 已加入 `scripts/acceptance/offline_manifest.json`。

## 验证与边界

- 修复前新增 10 项测试：4 failures、4 errors，见 `unit-before.log`；失败包括目录重复和空名被严格立即终止。
- 修复后定向测试：**183 项，0 failure/error**，含新增 10 项、现有 V2 工具/会话回归、当前资格题合法性测试，见 `unit-after.log`。
- 中间机目录快照连续两次：**新建、修改各 2/2**，见 `local-snapshot-after-02.json`、`local-snapshot-after-03.json`。完整生产工具循环、目录选择校验、编译器及原题断言均执行；新建图为 7 节点，修改保留原 3 个节点及用户未要求改动的配置。没有空工具名。
- 快照测试仅把目录读取和该 BMI 精确依赖读取替换为中间机只读快照，不导入业务行，不调用子能力，不修改业务数据库。它证明图构建与校验，不证明 BMI 子能力业务执行或中间机修复版部署。
- `local-snapshot-after-01.json` 是一次不完整的验证脚本：漏替换 `_assert_v2_refs_from_catalog` 的第二个目录读取入口，宿主正确拒绝不存在于本机业务库的 BMI。保留这次失败证据；之后只补齐验证脚本的同源目录快照，未放宽生产校验。
- 原六题本机干跑：**6/6**，`health_id=null`、`gate_phase=null`、`task_route_written=false`，见 `local-suite-after-01.json`。所有模型诊断/干跑均不带 `--record-health`，QualificationClient 不持久化 audit。
- `scripts/acceptance/run_platform_acceptance.sh`：**918 项，0 failure/error/skip**，见 `platform-acceptance.log`。
- `scripts/test-all.sh`：**退出码 0**；后端发现 13,645 项，其中执行 13,531、条件跳过 114，0 failure/error；HMAC proxy **3/3**，见 `test-all.log`。114 项是仓库已有的 opt-in、历史资料/环境缺失或退休路径条件，不是本次新增跳过；原因逐项计数见 `test-all-skip-summary.json`。新增 10 项全部执行，原六题未跳过。

离线环境显式指定独立库 `authoring_emptytool_20261008_test`、主仓 Python 虚拟环境、`FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`。临时 `agent-runtime/node_modules` 软链仅用于离线测试。数据库连接隔离日志在 `isolation-acceptance/`、`isolation-test-all/`；实际记录的数据库目标仅 `authoring_emptytool_20261008_test`。测试结束后已删除该库和软链，确认数据库与软链均不存在，见 `cleanup.json`。原有未跟踪 `.codex-out/` 工作未覆盖或清理。

SSH 仅用于只读 SQL、内存中诊断和只读模型复现；未修改中间机数据/配置、读取 .env、持久化 health/audit、重启或部署。生产 `pharmacy_review` 仅在本机/中间机读目录、配置路由及依赖；模型输出和证据只写本任务工作区。

## Now / Later / Not needed

- **Now**：上述最小修复、复现与指定离线验收。
- **Later**：经独立发布授权后，部署修复版并在中间机目录执行原六题干跑；当前任务禁止写中间机，因此不执行。
- **Not needed**：增加目录服务、改全局模型策略、缩小六题/跳过题目、猜工具名、扩大 max_tokens、增加通用重试或另开大型模型基准。
