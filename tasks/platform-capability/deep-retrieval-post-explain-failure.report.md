# 深度检索 explain 后交付失败修复

状态：PARTIAL。根因与最小修复已完成；离线全套验证结果在下方。真实 8014 验证被工作区启动配置缺失阻断，未调用真实模型，不能声称四题端到端交付通过。

## 目标、边界与现场

工作区 `yxdp2-wt-deepfail`，分支 `fix/deep-retrieval-post-explain-failure`，HEAD `f3e9b73c6b06083223620bce28fb25f434c2cae0`。已读 AGENTS.md 的 Decision and Execution Standard、两份优先开发/架构文档。原有未跟踪 `.codex-out/` 保留；无 commit/push、SSH、现有服务重启或主仓源码修改。

目标：合法 explain 冻结候选后，让既有隔离 Review 真正进入出站契约校验与网关，不因本地内部载体长度提前失败；保留原证据门、预算、模型选择及后续 finalization/CompletionReceipt。离线完成条件是原始失败边界可复现、修复后能派发完整既有 Review、真实出站超限仍拒绝；真实完成条件是指定四题在本工作区独立实例各运行一次并核对终态。后者未满足。

证据直接读取 PostgreSQL `agent_runtime.agent_operation_index`、`agent_entries`、`agent_events`，以及 Python `agent_host_runs`、`llm_call_audit`、`assistant_finalization_receipts`；另按 request.run_id 匹配现场 capture。使用运行索引中的 runtime session ID，而不是 Chat session ID。未用推测补齐事件。

## 完整因果链

1. query/find/read 得到原文；模型调用 `document_source_quote(action=explain)`。Python 工具成功返回 `status=candidate_frozen_for_review`、`allowed_actions` 和完整 `reviewer_context`。此状态是候选冻结，不是复核通过，也不是最终交付。
2. Node/Pi 进入下一 assistant 步。`agent-runtime/src/runtime/agent-runtime.ts` 的事件观察器将 assistant `message_start/message_end` 映射为 `model.started/model.completed`。这两个事件表示框架步骤边界，不证明供应商被调用。
3. 修复前 `agent-runtime/src/providers/yxdp-python-gateway.ts:buildRequest` 将完整历史工具结果转换为网关请求，立即执行 `model-gateway-request.schema.json` 校验。工具结果的单条 text 超过 **262,144 字符**，因此在 `options.beforeRequest` 之前抛错。
4. `beforeRequest` 本应进入 `agent-runtime.ts:qfoModelBoundary`，依次运行现有历史/受控动作投影、`isolateControlledReviewRequest`，然后登记 Host model round、调用 Python `/model/stream`。现场没有走到这里。
5. 第三步的预期用途是 **v22 隔离 JSON 证据 Review**。现场 `reviewer_context.tool_contract_version=default-agent-controlled-excerpt-tool/v22`，带 `json_review`；离线重放同一对象会形成单条 user 消息、完整冻结候选/证据/原 Review response schema、空 tools。它不是父完成判断，不是实际得到否决的 Review，也不是本地“答案正确”决定。
6. 本地异常被 Pi 记为失败 assistant 消息并提交。Pi 的失败分类为 `assistant_error`（只有特定上下文溢出码有另一条特殊分支）。底层错误实际是 `agent_runtime_model_request_invalid`，主要命中 `.../content/0/text must NOT have more than 262144 characters`。
7. AJV oneOf 生成的其它“role/required/additional properties”错误是候选分支诊断，不能据此认定现场工具协议有这些全部错误。完整错误文本长 1,463–1,486 字符，超过 Node lookup 的短机器码白名单长度/格式；因此 Chat 记录保留笼统 `assistant_error`。
8. `manual-drive-adapter.ts` 只在成功 assistant stop 或 completed terminal 路径调用 Host finalizer；本地失败进入 failed terminal，随后 `run.failed`。五个运行均无 `assistant_finalization_receipts`，也无 qualifying CompletionReceipt。因此候选未被发布，Chat 最终答案为 null。

Q06 的原始 durable 事件 seq 13–19 是 tool.started → tool.completed(succeeded=true) → message.committed → model.started → model.completed → message.committed → run.failed。最后一条已提交 assistant 消息保存上述超限错误。Q07、Q05、Q08、Q10 同一因果链，见 `deep-retrieval-post-explain-failure.evidence/Q*-runtime.json`。

| 题目 | 现场动作链 | Python audit / capture 数 | explain 载体字符 | 既有 Review 投影字符 | 投影请求 UTF-8 字节 |
|---|---|---:|---:|---:|---:|
| Q05 | query → find ×6 → explain | 8 / 8 | 307,425 | 83,484 | 103,228 |
| Q06 | query → explain | 2 / 2 | 320,130 | 84,386 | 104,102 |
| Q07 | query → explain | 2 / 2 | 307,014 | 81,555 | 100,091 |
| Q08 | query → find → explain | 3 / 3 | 327,195 | 85,585 | 106,086 |
| Q10 | query → find → read → find → read → explain | 6 / 6 | 409,798 | 103,471 | 131,206 |

补查完整 12 题原始基线（只读、没有新增模型调用）：五个 assistant_error 均对应超限冻结载体；另一条实际进入冻结 Review 的成功 Q11 载体为 178,665 字符。其余六题没有 `candidate_frozen_for_review` 消息，不能将其成功终态当作同一路径的证据。详见 `baseline-thresholds.json`。

Q05 的持久化动作实际是六次 find，修正题面“五次”的现场概述；修复不处理重复检索策略。Q06/Q07 一次 query 也会失败，是因为冻结工具结果包含完整原文、候选、Review 原文模型视图及 JSON Review source view 等内部载体内容，单条结果就越过字符限制；与多轮历史累积无必然关系。

这里没有合法质量门“判否”的事实。Q06 冻结候选写 TG18，Q07 写二/三代头孢加硝基咪唑等方案，Q10 分剂型列禁忌；这些均是待复核候选。Q05 的缺证表述是否越过全文否定边界，仍需实际 Review 判断。不能以 explain 工具 succeeded 取代独立证据复核。

## 修复与不变的门

生产改动仅移除 `buildRequest` 对**未投影内部载体**的提前契约校验。既有 `beforeRequest` 运行后，原 `stream` 中的出站契约校验仍紧邻 HTTP post；未配置投影的普通请求也在此校验。未改投影算法、字段、正文、工作集、schema 上限、输出上限、模型路由或任何医学证据规则。

本任务不裁剪、拆分、折叠或重新组织上下文，也不把 explain 内容直接升级为最终答案。使用已有 Review 投影，`projectJsonReviewSource` 原有逐单位文本拼接一致性与模型视图 hash 验证继续执行。

相关数值和位置：

- `backend/app/contracts/agent-runtime/v1/model-gateway-request.schema.json`：单 text/user string 上限 262,144 字符，systemPrompt 131,072 字符；本任务均不改。
- `agent-runtime/src/providers/yxdp-python-gateway.ts` synthetic model：contextWindow 131,072，maxTokens 16,384；不是此次本地字符校验的触发项，不等同供应商实际上下文余量证明。
- `agent_controlled_excerpt_contract_service.py`：doctor-test 单次序列化输入上限 192,000 字节；普通 bounded 单次/累计输入值 96,000 字节。真实执行仍按 Host 选中策略判定，本回放不伪造 Host 预算通过。
- `agent-runtime/src/runtime/json-review.ts`：Review JSON 输出 65,536 UTF-8 字节上限，原样保留。

Now：修正契约校验所作用的对象，覆盖失败路径并同步 dist。Later：真实四题交付验收。Not needed：上下文改造、扩大预算、绕过 Review、修改模型、变更数据库参数或 UI。

## 验证

### 失败复现与回放

- 修改生产文件前新增回归：原代码 3 项中 1 项失败、2 项通过、0 跳过；失败点是 projection 调用次数仍为 0，见 `regression-before.log`。
- 修复后 gateway-provider 全文件 35/35，通过，0 跳过，见 `regression-after.log`。
- 4 个新增 Node 断言覆盖：内部大载体可先投影；无投影实际超限仍拒绝；投影后实际超限仍拒绝；完整既有 Review 投影与 fixture 相同且 unsupported 复核决策原样保留，不转成最终成功答案。
- 五个现场冻结结果各回放一次：改前 raw transport validation 全部失败，修复后原有投影全部通过；通过真实 gateway provider 的 mocked fetch 边界各 1 次，出站 context/options 与既有投影一致。Mock 返回 HTTP 503，仍得到 Review transport failure，未伪造批准、finalization 或供应商成功。见 `replay.mjs`、`replay-results.json`。
- 以上全部离线，真实供应商调用数 **0 / 80**。

### 全套离线结果

平台验收通过：执行 2,117，失败 0，错误 0，跳过 0（627.742 秒）。

test-all 通过，脚本 exit 0（1,301.214 秒）：后端 unittest 报告 Ran 14,443，OK，skipped=114；即 14,329 项实际执行通过，114 项按测试自身条件跳过。HMAC proxy pytest 3/3 通过。平台验收和本次新增回归没有跳过；不将 test-all 的 114 项跳过冒称实跑。详见 `test-all.log`。114 项跳过理由汇总于 `test-all-skip-reasons.json`，包括 opt-in 集成测试、私有历史夹具缺失、退役路径和 sandbox 主机进程元数据不可用等；没有设置扩大这些测试范围的开关。

首次完整 Node 全套：275 项，274 通过、1 失败、0 跳过；唯一失败为既有 Phase 6 capacity gate 的 PostgreSQL 53200 `out of shared memory`。没有调整数据库参数或运行服务；在两套 Python 验证结束后用全新测试库串行重跑 Node：**275/275 通过，0 失败，0 跳过**（68.224 秒）。见 `node-retry.log`；不删除首轮失败记录。

连接门记录：Node/平台启动前分别 47/49；test-all 首次 61，等完整一分钟后 55 才启动。测试库 `deepfail_20261009_4627_test` 已删除，见 `offline-summary.json`。重跑前连接数为 46；其测试库 `deepfail_20261009_32410_test` 也已删除，见 `node-retry-summary.json`。所有套件串行，未更改现有服务或 PostgreSQL 参数。

构建使用 Node 22.19.0 与锁定的 Pi 0.84.1-yxdp.5 依赖；TS 编译已同步 dist，`tsc --noEmit` exit 0，`git diff --check` 通过。工作区依赖临时以 symlink 复用主仓已有依赖，不安装或改写主仓源码，验证后移除本任务建立的三个 symlink。

最初准备阶段的虚拟环境路径及非 URI 连接格式错误和当轮测试库删除记录另保留在 `setup-first-*`，不算通过证据。

平台 manifest 仅在末尾追加 `tests.unit.test_deep_retrieval_post_explain_failure`，由该模块调用编译后的 4 个 Node 回归；未删除、排序或修改原验收模块。

### 指定真实比较与阻断

| 题目 | baseline 秒数 | baseline 终态 / 答案 | 修复后真实结果 |
|---|---:|---|---|
| Q05 | 121.062256 | assistant_error / null | 未运行 |
| Q06 | 28.838029 | assistant_error / null | 未运行 |
| Q07 | 26.985845 | assistant_error / null | 未运行 |
| Q10 | 77.765218 | assistant_error / null | 未运行 |

本工作区 `.env`、`backend/.env` 均不存在；未读取任何这类文件，也未读取 secrets。`scripts/dev/run-with-local-env.sh /bin/true` 即在 line 14 因工作区 `.env` 不存在退出。进程里 STUDIO_USER/STUDIO_PASS 存在，但必要的 Node/Python service auth、grant 派生/模型解密配置没有现成工作区环境入口；不复制或读取主仓环境文件、不自行补造路由与凭据。

按用户“无法在不动现有服务的前提下起完整测试实例则停在离线验证”的规则，未启动后端 8014 或测试 Node 实例（没有实际占用测试端口），没有改动 8000/8091/3000，未登录或创建新真实会话。计划的隔离端口是后端 8014、Node 8094；这两个端口不冒称已验证。真实缺项不能用离线成功替代。

## 交付文件

- `agent-runtime/src/providers/yxdp-python-gateway.ts` 与对应 dist JS/map。
- `agent-runtime/src/test/gateway-provider.test.ts` 与对应 dist JS/map。
- `backend/tests/unit/test_deep_retrieval_post_explain_failure.py`。
- `scripts/acceptance/offline_manifest.json` 末尾追加。
- 本报告及 `deep-retrieval-post-explain-failure.evidence/` 现场诊断、回放、日志、测试库删除记录。

未提交或发布。整体 PARTIAL：修复可审查，但缺少指定真实端到端验收，不能宣称 READY。
