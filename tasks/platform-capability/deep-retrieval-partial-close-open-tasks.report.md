# 深度检索宿主部分收尾与未关闭任务清单

状态：**PARTIAL**。修复、精确离线复现及全部指定测试已完成；一次真实 Q11 验证了“宿主证据不足收尾 + 打开任务”的正常交付与真实状态保留，但未触发 `closed_goal_replay / partial` 分支，不能宣称该分支已获真实验收。

## 目标与范围

目标：Q11 的宿主 `closed_goal_replay → parent_uncertain → terminal` 如实部分收尾，应交付已经复核的文本及未完成说明，不能仅因模型任务清单仍打开而丢弃答案。普通模型完成仍要求任务全部关闭。

开始时基线、HEAD、本地 `origin/main` 均为 `d759a2334a0d8b0974c641a2162adba392b82886`，含 #853；分支 `fix/deep-retrieval-partial-close-open-tasks`。开始时只有无关的 `.codex-out/` 未跟踪，保留。已阅读 AGENTS.md Decision and Execution Standard、两份优先文档及 #853 报告。

交付检查发现共享的 `origin/main` 引用已由外部更新到 `3b0a5e2dc`（#854：per-check packet PR1）。只读核对增量文件，没有改本次三个生产文件；manifest 是唯一交集。本工作区 HEAD 仍为冻结基线，没有自动 rebase，也不把本轮验证宣称为 #854 基线上的验证。

Now：当前 v2 资料宿主收尾的完成核对、移除旧的虚假 completed 写入、精确复现和指定验证。Later：本轮未命中的 closed_goal_replay/partial 真实分支验收；不追加模型提交。Not needed：新平台协议、任务状态类型，以及模型、证据门、复核语义、#853 拒绝逻辑、#842 预算、普通对话规则和界面修改。

## 根因与已有机制

历史只读查询显式 `SET TRANSACTION READ ONLY`，没有重放或改写 Q11。原文件 `~/.yxdp2/deep-retrieval-experiment/after-continue-fix/Q11.json` 的运行是：

`agent_run_22ffe8e91e5c3400abf96518021d110e0163840e48efa026`

运行时会话 `agent_chat_a55ea8a7b7da5814bbca9680a6722776` 的 seq 420 / 431 / 446 / 448 对应父级继续决策、宿主拒绝、最终 assistant stop 和 run-terminal。最终收据为 `default_agent_composable_evidence_v2`，`ordinary=null`、`answer_outcome=partial`；已生成引用及“未完成部分仍未核实”说明。任务寄存器却仍是单项 `in_progress`：“检索两份共识中LPRD的PPI用法与疗程原文”。CompletionReceipt 唯一失败码是 `completion_default_tasks_open`。

因果链：模型先建立清单 → 宿主禁止重开已关闭资料目标 → 终止工具使模型没有下一轮 `task_update` 机会 → finalizer 正常组成部分文本 → Python 无条件要求 completed → 完成收据不合格 → 用户消息未交付。问题在交付完成核对，不在检索、证据复核或 #853 的拒绝策略。

已有两条机制：

- Python `agent_completion_service.py` 对权威的能力选择控制收据允许打开任务，记录 `capability_selection:<receipt>`。其普通完成检查仍严格。
- Node 原 `settleSourceFailureTasks` 在 `execution_failed` / `insufficient_evidence` 时把所有打开任务写成 **completed**，并在 metadata 中记录宿主关闭与 finalization 引用；`partial` 不在该分支。因此“未取得合格片段”等资料失败会自动过任务门，但 Q11 不会。该状态写入不符合本次不得伪造完成的要求。

输入预算路径会先停止继续阅读、保留已取得完整单元及 Explain/Review 机会；局部资料/父级容量耗尽再进入宿主终止。任务门原来只看最终 outcome：失败/不足会被 Node 自动完成，部分结果仍失败；预算本身没有独立豁免。父级 `parent_uncertain`、容量预留和依赖不足的未完成说明均通过已有 finalizer 收尾。

证据：`deep-retrieval-partial-close-open-tasks.evidence/Q11-history.json`、冻结 fixture `backend/tests/fixtures/deep_retrieval_partial_tasks.json`、修复前 `before.log`。修复前 5 项测试中 Q11 有清单及两种资料不足/失败形状共 3 个失败子案例，均为同一失败码；无清单形状通过。

## 最小修复

- Python 在原任务门复用持久化 AssistantFinalizationReceipt、权威工具收据、已有宿主文本 renderer。只接受 v2 纯资料的 partial / execution_failed / insufficient_evidence，要求本 attempt 工具已终态、最后工具为已提交成功且可终止的 `document_source_quote`、已有 evidence result/unavailable 宿主终止原因、没有普通模型答案。
- partial 必须有权威工具的未完成说明；最终文本须与已经复核的出版物、失败计数及宿主说明重新渲染的文本完全一致。仅有模型 partial 标签、缺说明、非终止、失败/未提交收据、普通答案、损坏任务状态都不能借此豁免。已有消息、hash、工具集合及宿主生命周期检查全部保留。
- 豁免依据写入 CompletionReceipt `validation_refs`：`host_source_finalization:<finalizer-id>:tool_receipt:<tool-receipt-id>`。qualified 表示这段如实交付可发布，**不表示原问题全部回答完成**。
- Node 删除原自动 completed 写入及调用；打开任务保持 pending / in_progress，已完成项保持原状态。无需修改任务 schema、模型提示或新增状态协议。
- 更新 Node 原 settlement 测试为 Q11 宿主终止路径的 native Harness 测试，有/无清单均验证文本提交、assistant stop、成功交付终态，以及没有额外模型 task_update 机会。另有 PostgreSQL Node 测试检查失败/不足/partial 的任务状态不被改写。Python 使用实际 Q11 finalizer / 工具 / 清单形状调用生产完成核对，存储读取为冻结 fixture 替身。Node 的网关/finalizer 也为测试替身，证明 Harness 控制流、提交文本和任务状态，不替代真实模型验证。
- manifest 只在末尾追加本次组。Node build 暴露基线已有的无关 source/dist 工具超时差异，只恢复本次构建生成的两份无关 dist 文件至初始字节；没有改该源码或预算。见 `baseline-build-note.json`。

选择核对豁免而不“自动完成”，因为任务清单记录工作事实，不能由技术交付成功反推业务任务完成；现有带引用的收据足以审计宿主停止的依据。

## 测试

| 检查 | 已执行结果 |
|---|---|
| 修复前精确复现 | 5 项，3 个失败子案例；Q11 无清单通过 |
| 相关 Python | 136 项通过，零失败、零错误、零跳过；0.931s |
| agent-runtime Node 全套 | 287 项通过，零失败、零跳过；最终 39.390s |
| 平台验收 | 2319 项通过，零失败、零错误、零跳过；576.645s |
| test-all | 14598 项，零失败、零错误，114 项默认跳过；1053.642s |
| test-all HMAC proxy | 3 项通过；0.12s |

Node 首轮 286/287 通过，唯一失败为容量测试的 Python 选用环境缺少 jsonschema。专用 venv 的诊断入口可启动；在测试 runner 中明确指定该解释器并修正 PATH 后，全套重跑通过。失败轮与诊断日志保留，不把环境失败计作产品通过。

Node 最后一次复跑使用本次 Q11 历史收据的 continuation 原值，包括 request_quote 和非空 required_result_refs；前轮通过记录也保留。Python 有/无清单、普通模型完成、缺失披露、失败/非终止/未提交收据、损坏任务状态及 finalization hash 失败均覆盖。

测试使用专用库 `drtasks_20261010_test`，同一文件锁保证串行。每套开始查询 `pg_stat_activity`，达到 45 则每 60 秒重新检查；本轮实际启动值均低于 45，test-all 启动值 29。结束后删除该库，只读查询确认不存在。平台验收零跳过；test-all 的 114 项默认跳过逐条记录在 `all-skips.json`，包括默认未启用的集成路径、私有历史 fixture 和外部 projector 等，未计作已验证。本次新复现、相关 Python、Node 和平台验收均零跳过。test-all 最终退出码 0。

## 真实 Q11 与清理

使用端口 8014 / 8114、私有 Redis 6414，仅执行本工作区后端、Node 与工具 worker；Python 和 Node 均使用此前不存在的独立 `drtasks_live_20261010` 存储 schema，避免 8000 恢复本次 run。模型配置仅经主仓 `scripts/dev/run-with-local-env.sh` 加载，登录仅用 STUDIO_USER/STUDIO_PASS，不打印凭据。`AGENT_MODEL_EVALUATION_CAPTURE_DIR` 指向本工作区证据目录，捕获正常写入。

原实验 `run_baseline.py` 已复制改造；保留其 Q11 enhanced 提交方式，改用临时端口、提交标记，以及精确 run_id/source_id 审计收集，避免时间窗口混入其他调用。真实入口为证据目录中的 `live.py`，单独导入 collector 不启动进程或提交问题；已有提交标记阻止重跑。

首轮准备因验证入口误把白名单列表当成集合而退出，发生在登录/创建会话/提交问题之前，0 次提交、0 次模型调用；三个已启动临时进程全部清理。修正为列表追加后正常启动。该验证脚本错误没有涉及生产代码。

**实际仅提交 Q11 一次，没有第二次问题提交。**

| 实测字段 | 结果 |
|---|---|
| chat session | `5d3d55b1-3939-466f-9220-5d0203912c3d` |
| runtime run | `agent_run_1de1a5f67544088430c3b537bfc19b6ecffd3dca25790f9d` |
| 模型调用 / turn 耗时 | 18 次 / 217.715456s |
| 资料结局 | `insufficient_evidence` |
| 父级结局 | `parent_deliver`，没有 `closed_goal_replay` |
| CompletionReceipt | qualified=true，failure_codes=[]；包含 `host_source_finalization:…:tool_receipt:…` 审计依据 |
| 运行时终态 | succeeded；chat turn terminal，error_code=null |
| 任务清单 | 单项仍 `in_progress`，未写成 completed |
| 用户接口 | GET session HTTP 200；最终文本与 finalizer、数据库消息完全一致，final_text_hash 校验通过 |

该次收尾正常交付经宿主限定的“证据不足”文本，验证了原失败/不足自动完成路径已改为收据豁免，任务事实没有被改写。**没有形成 Q11 要求的完整比较答案，也没有真实经过闭合目标拒绝后的 partial 分支。** partial 分支的直接证据仍是冻结 Q11 的修复前失败及修复后 Python / native Harness 复现；不以另一种真实结局替代该分支验收。

所有四个临时进程均退出，8014 / 8114 / 6414 无监听；8000 / 3000 监听快照前后逐字一致。独立 live schema 保留作审计证据，lane 活跃 owner 数为 0。只读检查时业务 run binding 仍为 active、初始 grant 未撤销；没有为“清理”伪造绑定/授权状态，host 与 chat turn 已终态，运行时终态已持久化。测试库已删除。

没有修改主仓、重启主服务、commit、push、SSH 或手机适配。最终 diff 检查通过，manifest 前缀逐组与冻结 HEAD 一致，仅末尾新增本组。65 个 JSON/JSONL/日志的长敏感环境值扫描未命中；该扫描范围与方法见 `privacy-check.json`，不输出凭据值。

## 证据目录

`deep-retrieval-partial-close-open-tasks.evidence/`：

- `Q11-history.json`、`before.log`：原始只读事实及修复前失败。
- `python.log`、`node*.log`、`platform.log`、`all.log`、`*-exit.json`：执行结果；环境失败轮保留。
- `test-gate.jsonl`、`all-skips.json`、`database-cleanup.json`：串行门槛、默认跳过和测试库不存在证明。
- `run_baseline.py`、`live.py`、`temp_backend.py`、`temp_worker.py`、`live-freeze.json`：隔离入口及冻结信息。
- `Q11-submitted.json`、`Q11-live.json`、`live-verification.json`：一次提交、精确调用、终态、清单和用户接口读回。
- `temporary-cleanup.json`、`primary-listeners-*.txt`、`verification-summary.json`、`source-hashes.json`、`final-checks.json`、`privacy-check.json`：清理、主服务不变、最终验证和源码快照。


## 补充：运行结束后的任务展示（2026-10-10）

本次补充状态：**READY**。本节仅评价用户授权的前端展示修复；前文真实 Q11 未命中 partial 分支的限制仍保留。

用户可见回归：移除 Node 自动 completed 写入后，任务事实正确保留 pending / in_progress，但前端未按运行终态调整显示，in_progress 继续显示 Loader2 转圈。回答已经结束，清单却看起来仍在执行。

生产改动仅 `frontend/src/components/chat/agentActivity.ts` 和 `AgentActivityCard.tsx`：

- 展示层按既有归一化运行状态不是 running，或 isComplete=true 判断结束。所有非 completed 任务投影为 displayStatus=incomplete，显示中性色图标及“未完成”；原始 status 和事件 payload 保留，不写回宿主。
- completed 保持“已完成”。运行中 pending / in_progress 的文案和图标保持原样，in_progress 仍转圈。
- 结束后计数按已有总数和 completed 数形成 completed / incomplete；没有宿主 counts 时按已知任务计算。任务区计数及适用的摘要同步显示“未完成”。
- Python 豁免与 Node 移除自动 completed 写入的生产文件逐一比对补充开始时哈希，均保持原样。没有新任务存储状态或后端状态改写。

| 本次检查 | 实际执行结果 |
|---|---|
| 修复前 mapper 复现 | 原有 23 项通过；新增 6 项失败，退出码 1 |
| agentActivity.test.ts | 29 项通过，零失败、零跳过 |
| AgentActivityCard.dom.test.tsx | 6 项通过，零失败、零跳过 |
| 前端 tsc --noEmit --incremental false | 退出码 0 |
| 平台验收 | 2321 项通过，零失败、零错误、零跳过；583.421s |

测试覆盖 success / failed / cancelled 终态、运行状态仍是 running 但 isComplete=true、in_progress / pending / blocked / failed 的未完成投影、completed 保留、运行中仍转圈、counts 投影、源事件不变，以及同一组件从 running 重新渲染到 success 后停止任务转圈。DOM 测试实际渲染 AgentActivityCard 并检查任务行的 SVG、动画 class 和文案。平台 manifest 仅在原有所有组之后新增前端测试入口；该入口运行 mapper 和 DOM 测试，不改生产后端。

首次 DOM 测试入口有 React act 标志不可写和缺少 requestAnimationFrame 的初始化错误；补齐后 Node test runner 组合仍停滞，该进程已终止。随后采用仓库已有 DOM 测试的本地执行/cleanup 模式，6 项正常通过。初始化失败与空输出保留为调试记录，不计作产品复现或通过。


平台验收先等待共享 `/tmp/yxdp2-test-all.lock`，同机另一工作区 test-all 释放锁后才启动；本任务不运行 test-all。首轮启动前 pg_stat_activity=24，但测试入口使用 libpq 参数格式，应用 SQLAlchemy 初始化要求 URL 格式，加载测试之前即退出（exit=1）。改为 URL 格式后，同一串行入口完整重跑；重跑启动值也是 24，低于 45。门槛达到 45 时入口每 60 秒重新检查，本次没有触发高连接数等待分支。专用库 `drtasks_ui_20261010_test` 两轮均在退出后删除；独立只读查询再次确认不存在。失败轮日志、退出记录和清理证据保留，不计作验收通过。

本次不执行 test-all 或真实模型，不改主仓、不重启既有服务、不使用 SSH、不 commit/push、不做手机适配。未读取 .env / .env.* / secrets/，未打印环境变量值或连接凭据。

补充证据位于 `deep-retrieval-partial-close-open-tasks.evidence/ui-supplement/`：mapper-before.log、mapper.log、dom.log、tsc.log、frontend-verification.json、initial-hashes.json、source-hashes.json、manifest-before.json，以及串行平台入口 run-platform.py、platform.log、platform-exit.json、test-gate.jsonl、database-cleanup.json 和 final-checks.json。
