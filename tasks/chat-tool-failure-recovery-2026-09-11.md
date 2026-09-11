# 普通 Chat 工具超时与检索截止时间修复 — 2026-09-11

## 结果与范围

**READY（本次定点修复与原问题交付）；不等于全系统稳定性或医学领域验收。**

原失败会话 3645fc2c-6c92-45e8-8c67-14da1b3057b6 保留。本轮在新会话复用原始用户问题，未改检索返回、未强制动作、未重试刷分：

- 新会话：http://127.0.0.1:3000/chat/3c08815a-7d5e-4e0c-ac61-34d27d4f9d6f
- 原问题 96.749 秒，12 次模型调用，9 个实际动作，正式发布一份资料解释。
- 同会话普通追问“换个话题，12×13是多少？”5.061 秒，2 次模型调用，正式回答 156。
- DB、finalizer、artifact、网络 SSE、history 的同消息/同发布对象检查均通过。重新打开实际页面可见两轮回答、来源与反馈/导出入口。
- 仅证明本次已有知识库文件中的十个条目得到核对。没有证明上传文件是现行官方国家目录，没有判断患者适用性或完成领域 D 复核。

本轮没有提交、推送、合并、CI、其他环境部署、数据库迁移、模型切换或开关修改。只更新必要本机后端、Agent Runtime 和 review worker；前端、数据库和历史失败保留并继续运行。

## 版本、工作树与运行身份

| 对象 | 本轮核对结果 |
| --- | --- |
| origin | https://github.com/SepheTT/yxdp2.git |
| 远端 main（结束前 git ls-remote 实查） | 3d44959475a072f2f94db0829511b75e62741de0 |
| 本地 main | yxdp2-main-local-20260911，3d44959475a072f2f94db0829511b75e62741de0 |
| 当前运行工作树 HEAD | yxdp2-medical-kb-main-integration-20260909，de9b7b37d656c3030980acd79520edf2f073e718 |
| 本轮开发工作树 | yxdp2-chat-tool-failure-recovery-20260911，codex/chat-tool-failure-recovery-20260911，HEAD 3d44959475a072f2f94db0829511b75e62741de0 |
| 实际运行代码 | 运行工作树 HEAD 加本次未提交源码；Node dist 已按锁定 Node 22.19.0/npm 10.9.3 重建 |
| 3000 | PID 34097，原 frontend，启动于 00:48:36，本轮未重启 |
| 8000 | reloader PID 30863 / child 30872，08:12:50 启动；health ok |
| 8091 | PID 31031，08:13:16 启动，实际命令 node dist/server.js；ready true |

结束前 canonical status 另报 `producer_worker_code_commit_mismatch`：资料提炼 worker PID 33994 的启动回执为 e1662b0d822cd10f8f0253aeef6f3e31b3eb8ae7，后端新回执为 de9b7b37；二者 cwd/queue 一致、各自回执有效，队列 0、worker health key 存在。worker 自 00:48:35 运行，两个启动时 worktree 都是 dirty，因此仅凭 SHA 不能还原该旧 worker 每个实际加载模块。**不能把全栈状态说成全绿**；这不影响本轮已验证 Chat 消息，但资料提炼工作流未在本轮重新联调。保留该既有进程，没有为消除版本告警扩展重启范围。review worker PID 31054 及其他 worker 正在运行，数据库/Redis/Qdrant 和 3000/8000/8090/8091 均可达。

de9b7b37 与 3d449594 在本轮开始前源码树一致，后者为后续空提交。**当前本机实际修复不在远端 main**，不能把目录 HEAD 当成本轮已提交版本。源码与实际编译资产 SHA-256 已在 live/freeze.json 冻结；最终文件清单另见 current-source-manifest.json。

原主工作区和 B1/B1.1 未改动。现有未跟踪历史 evidence、model captures 和 .review-build 未清理、未混入源码变更。

## 原失败：已证实的因果链

原始记录：仓库外 before.json，保留原输入和正式报错。

- session：3645fc2c-6c92-45e8-8c67-14da1b3057b6
- runtime：agent_chat_906b51306634598a92ee3193f0ed4b2d
- run：agent_run_269a74ddd2603cadfd3d27e86a20bc352bfb20710c9a4f13
- attempt：01a08db1-9957-7073-a44f-7f1aa9eb55f2
- 用户 message：26f21965-a8a6-5b17-a063-a49c498bb62f
- 失败 message：78e2580a-6265-5351-bd3c-0870a5fb54a7

Asia/Shanghai 时间链：

1. 07:40:21.539 开始。前两次 Tavily 调用返回 401/web_search_auth_failed；这是独立外部认证问题。
2. 第二模型轮输出非法多 QFO 动作，同轮动作在执行前被 Host 拒绝。
3. 第三模型轮 Query，invocation 01a08db1-ebf5-7073-a44f-7f40b454852d。07:40:42.897 创建，服务端 deadline 为 07:41:12.887。
4. Node 于 07:41:13.056 抛 agent_tool_poll_deadline_exceeded，此时 Python 尚未落工具回执。
5. 下一轮准备读取工具历史，LEFT JOIN 得到无回执行，_prior_results 将 pending 当成 agent_controlled_tool_history_invalid。07:41:13.794 父任务终止；共 3 次模型调用，没有 Review/finalizer。
6. Python 实际 dispatch 耗时 45.287 秒，07:41:28.662 才落 agent_tool_deadline_expired_after_dispatch。迟到结果没有被发布。

因此不是本轮旧前端、数据库未启动或模型返回 HTTP 错误导致的终止。**原记录没有 Query 子阶段计时，不能断言那 45 秒全部花在 reranker。** 本轮补充实际子阶段观测后确认：现有可选重排只在进入前检查 deadline，原生推理未受剩余时间约束；同配置预热诊断中其耗时 13.836 秒。

另一个静态/F/只读检索确认的问题：重排未就绪时上层把 retrieval_status 改为 degraded，但权威检索回执仍为 complete，造成 query_receipt_status_invalid。不是来源身份本身损坏。

## 最小修复与责任模块

1. **可选重排截止时间**：backend/app/retrieval/reranker.py 与 document_dual_layer_rag_service.py。
   - 使用既有绝对 deadline 的剩余时间，不提高 8 秒检索预算或 30 秒工具期限。
   - 单槽本地执行；超时/繁忙不排队，保留原检索候选而不采用迟到重排结果。
   - 候选副本隔离，迟到推理不修改调用方对象。
   - 检索真实性与可选排序状态分开：retrieval_status 与权威回执一致；ranking_degraded、skipped_reason 如实记录。
   - 仍需逐单元权限、版本、membership 和全文验证；不把候选非空当发布许可。

2. **超时回执的原生结算**：agent_default_tool_executor_service.py、agent_runtime_async_tool_service.py、Node yxdp-python-tool-gateway.ts。
   - Node 轮询到期走既有 cancel/receipt 接口，先取得 Python 的权威失败回执。
   - 仅过期、safe-read、当前 run/attempt 的任务可以提前结算；写工具的未知副作用不套用。
   - 同一 invocation 的迟到 worker 遵守既有 receipt-first 提交规则，不能覆盖失败回执、采用迟到证据或重复提交。
   - Node lookup 核对 invocation 身份。

3. **局部失败不冒充证据损坏/无答案**：agent_controlled_excerpt_tool_service.py、agent_tool_causal_order_service.py。
   - pending 显式保留 pending，不采用为已读证据。
   - 只有 Host 生成、身份/合同/hash 一致、无 evidence/artifact/effect 的失败回执，才能恢复成 unpublished 的局部失败状态。
   - QFO 局部失败关闭本轮资料任务，不把普通父 Chat 或其他 Skill 能力永久关闭。
   - 损坏 hash、跨 run/attempt、伪造成功等仍拒绝。工具失败不是模型主动 Stop，也不意味着资料不存在。

4. Query 增加 embedding/retrieval/validation/reranking 子阶段计时，写入已有回执 _host_execution，不创建新审计系统。

使用 tool-design 的错误协议区分原则，区分执行失败、pending、合法无答案和身份损坏；未增加药名特例、医学分类器、特殊 Skill 放行或自动重试。

### 保留的工程限制

Python 线程不能强杀原生推理。超时推理会在本地单槽内继续到自身返回；该期间后续可选排序报告 busy，不继续排队。证明的是等待和采用受 deadline 约束，不是底层推理进程被强制终止。未改调用者没有 deadline 的历史路径。

## 本轮检查及复现

开发目录：
/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chat-tool-failure-recovery-20260911

Python F/局部合同：121 项通过，原始日志 python-checks-final.log。

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_bounded_optional_rerank \
  backend.tests.unit.test_composable_tool_execution_failure \
  backend.tests.unit.test_agent_composable_completion_loop \
  backend.tests.unit.test_agent_controlled_excerpt_native_service \
  backend.tests.unit.test_document_grounded_dual_layer_rag -q
```

Node：TypeScript 编译通过，52 项通过，原始日志 node-checks-final.log。

```bash
cd agent-runtime
./node_modules/.bin/tsc -p tsconfig.json --outDir .verification-build
node --test .verification-build/test/tool-deadline-reconciliation.test.js \
  .verification-build/test/review-truncation-gateway.test.js \
  .verification-build/test/manual-drive-adapter.test.js \
  .verification-build/test/terminal-input-budget.test.js \
  .verification-build/test/isolated-review-context.test.js
```

隔离 PostgreSQL：4 项通过，pg-checks.log 与 run_pg_checks.py。数据库为专用 yxdp2_tool_failure_2297c764112a，不是运行服务数据库：

- 正常 accept/claim 后 dispatcher 持续阻塞；服务端 deadline 到期结算；迟到 worker 不能更换回执。
- 原有 safe-read 迟到结果丢弃。
- stale snapshot 不能回滚新 round。
- running write 的取消不伪造未发生副作用，lease/deadline 合同不变。

这些是本地受控 DB 边界验证，不是供应商网络故障实测。git diff --check 通过；实际运行 dist 由既有 start_agent_runtime 使用锁定工具链构建。

### 诊断对照与失败记录

相同配置、原查询、同知识库、预热本地 reranker 的只读对照：

| 指标 | 修复前 | 修复后 |
| --- | --- | --- |
| 完整检索+校验 | 16.191 秒 | 8.161 秒 |
| reranker | 13.836 秒 | 等待 6.076 秒后 deadline_exhausted |
| 原文身份校验 | 通过 | 通过 |

这是检索诊断，不是冻结的整题 A/B，也不是全程提速证明。旧失败约 52 秒没有答案，新成功约 97 秒正式交付，不能把二者算作同质量时延下降。

- profile_query.json 保留冷启动 query_receipt_status_invalid。
- profile_query_warm_after.json 曾只加载根 .env，遗漏 backend/.env，导致 placeholder embedding/lexical degraded；**该 1.235 秒记录无效，不参与对照**。
- profile_query_warm_after_config_matched.json 修正诊断启动环境后才用于对照，未改运行配置。
- 新测试编写阶段出现过：无实际改变的 tamper fixture、引用不存在的 fixture 字段、TypeScript union 类型错误；均定位后修正，未删除产品边界断言。
- 旧冷 reranker 断言曾固化“改变 retrieval_status 但不改变 receipt”；本轮改为检查 complete 检索回执与 ranking_degraded 的独立事实。

## 原问题真实运行与正式回答

Registry 36，default_agent_turn_v1 → deepseek-v4-flash，model_id llmm_fd28938daa834fe4953913234105722e，https://aiapi.chocwell.com/v1，qualified=true。未更换端点或备用模型。

run：agent_run_f5d5fee3ffd641a1bb4904ce08e01fc7edb86780450ab6d0
message：0da933a0-cca2-586c-83bf-7a44a03bb3a9

真实动作：
query → find → read → read → explain → review → revise → review → completion_review。

第一次审核未通过，模型修订后第二次审核通过。没有把第一次失败删除或追认为成功。Query 实际 dispatch 11.096 秒，queue 332ms，deadline overrun 0；其中 reranker 达到剩余期限后未采用迟到输出。

正式发布对象的十个条目全部指向同文件“国家基本药物目录（2026年版） - 副本_加水印.pdf”第 46 页的权威表格行：

| 条目 | 文件原文编号 | 文件原文剂型/规格 |
| --- | --- | --- |
| 维生素 B12 | 276 | 注射液:1ml:0.25mg、1ml:0.5mg |
| 叶酸 | 277 | 片剂:0.4mg、5mg |
| 腺苷钴胺 | 278 | 片剂:0.25mg胶囊:0.5mg |
| 甲钴胺 | 279 | 片剂、胶囊:0.5mg注射液:1ml:0.5mg |
| 人促红素 | 280 | 注射液:2000IU、3000IU、10000IU |
| 罗沙司他 | 281 | 胶囊:20mg、50mg |
| 阿司匹林 | *(77) | 肠溶片:25mg、50mg、0.1g、0.3g |
| 氯吡格雷 | 282 | 片剂:25mg、75mg |
| 吲哚布芬 | 283 | 片剂:0.1g、0.2g |
| 替格瑞洛 | 284 | 片剂:60mg、90mg |

这里只转录本次发布对象内表格值，不是医学给药建议。第 11 个来源是“(二)抗血小板药”独立行。正式答案明确限定：本次证据未确认该行与阿司匹林的章节归属关系。没有从标题或相邻位置自动补出关系。

页面重载实际看见五段解释、11 个带文件名/第 46 页/表格行上下文的来源、复制、导出已发布版本、医生反馈入口。本轮没有点击提交反馈或导出新文件，不能把按钮存在说成导出端点重新验收。

同一会话第二轮 run：agent_run_a485ad45576d87f6017c005292c284520f563581bde9ca6d
message：35d9d2a7-ad5d-56c7-a76c-e92cca025a87
实际回答 12 × 13 = 156；仅 completion_review，无资料 publication，证明普通追问未被锁死在 QFO。

两轮 checks 均为 true：
db_hash_equals_finalizer、db_artifact_equals_finalizer、only_committed_body_in_sse、history_same_message_and_body、history_same_publications、qualified_completion。

## 证据位置与后续

本轮集中证据：
/Users/ryan/Downloads/yxdp2-chat-tool-failure-20260911.E9Gi0M

- before.json / before-source.tar.gz：原失败与改前必要源码。
- profile_query*.json：对照与无效诊断均保留。
- python-checks-final.log / node-checks-final.log / pg-checks.log。
- live/freeze.json：真实调用前源码/构建 hash 和模型路由冻结。
- live/*request.json / *network-sse.txt / *records.json / *history.json / *comparison.json：两轮同对象证据。
- live/page-history-dom.txt：实际页面会话区域 DOM 摘录；排除无关侧栏。
- live/model-captures：已有 Host 捕获点记录，不冒充供应商原始 HTTP 字节。未打包 .env、密钥或数据库转储。
- current-source-manifest.json：本次必要源码/测试/编译资产清单及 SHA-256。

**Now 已完成**：已证实的本次 Query 截止时间与异步失败结算缺陷修复、局部验证、原题交付、页面与同会话普通追问、本机运行更新。

**Later**：Tavily 401 的凭据问题（未改密钥）；资料提炼 worker 与新后端的启动版本告警；上传目录官方性/现行性核验；进一步时延和稳定性样本。当前一题成功不足以保证所有问题稳定，原生推理超时后的资源占用限制仍如上。

**Not needed**：重跑旧题集、优化特定 Skill、重建检索/Agent、药名词典、放宽审核、推送/合并或扩大部署。

服务保持运行。需要停用时由用户执行（本轮未执行停用）：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-medical-kb-main-integration-20260909
scripts/dev/stop-local-stack.sh
```

## 2026-09-11 08:46 增补：父轮次仍执行时，主卡片误报失败

本增补不改写上述历史批次。用户会话 `5dfede2a-1e8d-462e-9130-6316e21eb43e` 的十药原请求已经自行完成，并非本轮重试：run `agent_run_83fd3c4cbe6ba59c0f21f5f0c5846d3f0f314207433b7a80`；最终 message `c1697a77-f491-5f79-ae7f-969c5f868fbf`；08:28:17 开始，08:30:35 完成，约 138 秒。本轮只修前一轮只读诊断确认的前端父状态误判，不改后端、模型或检索。

### 因果与修改

实际事件 77 为 `tool_call_failed / error / agent_tool_failed`，随后 79 为 `llm_wait / running`，82 为 `tool_call_started / running`，83 为 `tool_call_finished / done`。中间 Read 参数多传 `evidence_gap` 被 schema 拒绝，模型随后纠正参数并继续。后端整轮投影仍为 running，右侧执行栏使用该投影；主回答卡片的 `deriveStatus` 却扫描历史工具 error 并优先返回 failed。这是两种不同层级状态被混用，不是这轮最终失败，也不是已修复的 Query 截止时间再次失效。

- `frontend/src/lib/assistantTurnView.ts`：普通 Default Agent 主卡片复用严格解析、run 身份匹配的 `pi_chat_activity/v1.run_status`；中间工具诊断保留，但不再覆盖父轮次。compact 失败/取消终态先到、activity 尚未刷新时仍采用明确父终态；真正失败、取消和 degraded 不被 streaming 标记隐藏。
- `frontend/src/lib/assistantTurnView.parent-status.test.ts`：新增 13 项固定事件回放。事件值来自上述会话；父状态快照是构造 fixture，不冒充新网络运行记录。
- `frontend/src/components/chat/ChatView.pi-runtime.dom.test.tsx`：在实际 `MessageBubble` 组件中回放 live/history、failed/cancelled/success 转换；主卡片和执行栏一致，正式正文只出现一次。
- `frontend/src/lib/assistantTurnView.test.ts`：仅给既有 compact 成功 fixture 补齐与其结果一致的 `runId`。该缺字段在 HEAD 已存在；未改原断言以获得通过。

不改普通 Skill/旧无 activity 消息的既有判断，不增加药名/错误码特例，不放宽正文发布规则。

### 执行证据与边界

日志目录：`/Users/ryan/Downloads/yxdp2-parent-turn-status-20260911.IXuwpW`。

| 检查 | 实际结果 |
| --- | --- |
| 新 13 项在修复前运行 | 7 通过、6 失败；before-tests.log 保留 |
| 修复后固定父状态回放 | 13/13；after-tests.log |
| 原回答展示测试 | 39/39；existing-view-tests.log |
| 进度合并 / activity 合同 | 20/20、6/6；run-progress-tests.log、pi-activity-tests.log |
| 回答卡片组件 | 7/7；card-tests.log |
| 实际 ChatView DOM 套件（含新增组合） | 通过；dom-tests.log |
| TypeScript | 最终通过；typecheck-final.log |
| git diff --check | 通过 |

首次 typecheck 暴露本次直接访问未声明 status 字段及既有 fixture 缺 runId，完整错误在 typecheck.log。分别改用现有 record 解析方式、补齐 fixture 身份后通过；没有扩大产品 schema 或删除断言。

2026-09-11 08:43–08:46 在原 Chrome 会话页面重载只读检查：两轮主状态均 success；十药轮执行栏显示“已完成 · 9 个实际动作 / 2 分 18 秒”，四段正式解释和 12 个文件名/第 46 页/表格行上下文来源均在；两条回答的复制、导出与医生反馈入口保留。浏览器本轮捕获 error/warn 为空。未发送新问题、未提交反馈、未导出新文件；不把按钮存在算作端点重验。中间失败期间的显示用本地 DOM 回放验证，不宣称新跑了真实模型故障注入。

### 运行身份与保留事项

当前分支 `codex/medical-kb-main-integration-20260909`，HEAD `de9b7b37d656c3030980acd79520edf2f073e718` 加已有未提交后端/Node 修复及本增补。未提交、未合并、未推送；本轮未查询远端，不能把 HEAD 说成远端最新。

3000 PID 34097 的 cwd 为本工作树 frontend，Next dev 已自动编译本次改动；8000 PID 30863/30872、8091 PID 31031 保持原进程，均未重启。8000 `/health` 为 ok，8091 `/healthz` 为 ok、`/readyz` 为 true。最初误查 Node `/health` 得到 401，随后按源码的公开健康端点核对，未修改认证。

本轮最终 SHA-256：

```text
f6285b8ce8f0c7b4d98d217fcc256fd9d5d5a5b06639c871051540ffa09b49b2  frontend/src/lib/assistantTurnView.ts
5108264e136b5cc6d2a214a6799486406e9bf66e25ac6182ce3c20b8ab316f5e  frontend/src/lib/assistantTurnView.test.ts
9d5707249c600051139b9762a63acb847812f1bda080bdb50186e96224da3ee1  frontend/src/lib/assistantTurnView.parent-status.test.ts
8a6def6d38f0fbd58444d48c3583398015f1619ad0beb4e8cff60b42da180167  frontend/src/components/chat/ChatView.pi-runtime.dom.test.tsx
054694aa3750a9b29ce5c51d30aef5030747c6354f19ae355f912ff57a35b510  frontend/.next-dev/static/chunks/app/(reviewer)/chat/[sessionId]/page.js
```

3000 实际 HTTP 返回上述 page.js 的 SHA-256 与磁盘编译资产相同（054694aa…）。这是运行资产验证，不只是目录 HEAD 推断。

复现命令（在本工作树 frontend 运行，无模型调用）：

```bash
./node_modules/.bin/tsx src/lib/assistantTurnView.parent-status.test.ts
./node_modules/.bin/tsx src/lib/assistantTurnView.test.ts
./node_modules/.bin/tsx src/lib/run-progress.test.ts
./node_modules/.bin/tsx src/lib/pi-chat-activity.test.ts
./node_modules/.bin/tsx src/components/chat/AssistantTurnCard.test.tsx
./node_modules/.bin/tsx src/components/chat/ChatView.pi-runtime.dom.test.tsx
./node_modules/.bin/tsc --noEmit --incremental false
```

**Now 已完成**：父状态显示修复、固定/组件回归及当前页面/服务验证，外部模型调用 0。**Later**：该原请求 12 次模型调用、2 次审核及约 138 秒的整体耗时仍是独立可用性问题；本次没有缩短耗时或保证模型不再提交非法参数。**Not needed**：重跑历史模型批次、改变 QFO/Skill/发布合同、重启后端、推送或合并。服务继续运行，停用命令仍见上文。
