# 模型供应商额度不足：停止派发、暂停与恢复

本次只解决一个问题：明确的供应商欠费、额度不足或账号停用响应，不再被普通请求错误、单项失败或可重试错误吞掉；相关批次停止派发，保留已完成结果，用户处理账号后可以继续。

验收条件：额度响应只发送一次 HTTP 请求；同 provider 熔断期间新调用不发送 HTTP；病历事实、PPI 表格、L7、通用/V2 批次停止继续执行，待处理项不批量写成失败；恢复保持已有结果；普通 400、限流 429、5xx 保持各自原有策略；审计不保存供应商错误响应正文；完整回归相对 origin/main 新增失败为 0；前端类型检查通过。

## 工作区与授权边界

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-quota`。
- 分支：`fix/provider-quota-stop`。
- HEAD 与归档基线：`dafd34344ec53abc00dda8b474a1de2b40c57aba`，开始时等于 `origin/main`。本轮外部操作随后推进了共享 origin/main 引用，交付复核时为 `c97663e4e8296fde0aff245f6ee5bef3cade18b7`；本任务没有 fetch/pull/rebase，基线始终使用开始时冻结的干净归档，不能把跨提交差异当成本任务回归。
- 没有提交、暂存、推送、合并、启动/重启生产服务、查询生产数据库或发起真实模型请求。
- 未读取 `.env` 或密钥；测试启用 `YXDP2_TEST_MODE=1` 和仓库的测试网络隔离。模型响应全部来自 mock transport/测试替身。
- 主工作区仅使用其 Python 虚拟环境、前端依赖软链及错误日志错误码字段；没有在主目录执行 git pull 或修改文件。
- 起始时已有的 `.codex-out/` 保留。测试使用本任务独立数据库；基线归档、测试日志、pycache 和合成测试材料位于 `/tmp`。没有读取或复制患者文书，报告没有患者内容。

## 事实、证据等级与不能断言的部分

证据分为：A＝本轮直接读到的代码或执行的离线/独立数据库验证；B＝供应商公开的一手文档；C＝兼容性推断或防御性覆盖，未经此网关实际响应验证。用户提供的历史数据库核验单列，不冒充本轮重新查询。

| 证据 | 结论 | 等级与限制 |
| --- | --- | --- |
| 用户提供的 Claude 只读 `llm_call_audit` 核验 | 两次欠费时段，病历事实整理五类 task 合计 7855 次 HTTP 400，其余时段为 0；PPI 与 L7 也有失败 | 用户已核验的外部事实。本轮没有再次查询生产 DB，不能从历史 `400 Bad Request` 文本还原具体 error.code |
| [百炼错误码](https://help.aliyun.com/en/model-studio/error-code) | `400-Arrearage` 表示 API Key 所属账号欠费；充值后的余额更新可能存在延迟 | B。证明后端语义，不能证明当前兼容网关保持相同状态码及 envelope |
| 同一百炼错误码文档 | `Throttling.RateQuota` / `Throttling.AllocationQuota` 属于限流类别 | B。不能按单词 quota 或任意 429 判断欠费 |
| [百炼解析 API 错误码](https://docs.bailian.console.aliyun.com/zh/model-studio/parse/errors) | `403-AccountOverdue` 表示欠费停服 | B 对该解析 API；用于 chat 兼容网关时仅 C |
| [OpenAI API 错误码](https://developers.openai.com/api/docs/guides/error-codes) | 计费/额度不足可以使用 `insufficient_quota` type；与普通速率限制同为 429 时仍须按错误码区分 | B 对 OpenAI；该网关映射为同样字段时为 C |
| 代码与现有夹具 | registry、结构化 client、同步 tools 和流式 chat 有不同真实 HTTP 出口；上层会折叠异常 | A。现有夹具没有提供本次欠费的真实响应 |
| 错误日志字段扫描 | worktree 下没有 `.err.log`；主工作区 16 个 `.err.log` 未匹配到白名单欠费 code/type 字段 | A。只聚合错误码字段，不输出日志原文；没有匹配不能证明没有欠费 |

`Arrearage` 是本任务最强的供应商文档信号。`AccountOverdue`、`insufficient_quota`、`account_deactivated`、`AccountDisabled`、`billing_hard_limit_reached`、`InsufficientBalance` 也纳入显式账号/计费错误白名单；其在此网关上的映射属于 C，不能宣称已在生产观察到。允许大小写和 `_`/`.`/`-` 的规范化，不按模糊的 balance、quota、停用等词猜测。

读取 `error.code`、`error.type`，同时支持原生顶层 code/type。没有明确 code/type 时，仅接受少量完整、精确匹配的公开错误短语，例如百炼的 `Access denied, please make sure your account is in good standing.`。普通参数错误、限流、非 JSON/HTML 错误页仍保留原分类。服务端如果隐藏/重写了所有这些字段，单凭 HTTP 400 仍无法安全判断欠费。

## 根因与改动

因果链：HTTP 响应正文未进入可传播的安全分类 → 上层只能看见普通 HTTPStatusError → 病历 facts 把它变成 `FACT_STEP_FAILED`、V2 把它变成 `workflow_llm_failed` 等可重试/单项错误 → coordinator 继续下一条或重新租约派发 → 同一账号不可用期间重复请求大量发生。

### 统一错误分类与审计

新增 `backend/app/llm/provider_quota.py`，共享 `ProviderQuotaExhausted`、`provider_quota_exhausted`、安全审计字段和额度熔断。所有 chat/completions 真实出口接入同一规则：

| 出口 | 涵盖路径 |
| --- | --- |
| `llm/registry_runtime.py` | `post_chat_completion*`、target 与 receipt 路径 |
| `llm/client.py` | `_remote_response`：普通/精确结构化、多模态结构化；`chat_tools_exact` |
| `services/general_task_service.py` | `_call_llm_with_tools`，包括 L7 的工具/报告模型请求 |
| `llm/chat_stream.py` | target/exact/普通流式 chat；HTTP 拒绝及 SSE error envelope |

额度类直接抛出专用异常，越过 HTTP 5xx 重试、通用 mock fallback 和 V2 节点重试。`AuditWriteFailed.original_error` 或其他包装异常中的额度异常也可识别，不因包装丢掉暂停语义。流式 receipt 消费者同样收到专用异常，不能将额度错误当成一次正常结束的流。非额度 SSE error 的供应商 message 也仅在内存用于分类，不进入错误审计；保留上下文超限语义。

审计示例：

```text
error_kind = provider_quota_exhausted
error_text = provider_quota_exhausted; provider_code=Arrearage; http_status=400
```

熔断快速拒绝使用 `provider_code=circuit_open`、空 HTTP status，表明没有发送 HTTP。普通 HTTP 错误只写安全的 `provider_http_error; http_status=...`；调用方已生成的无正文 `response_format_rejected` 兼容码保持原样。移除了 registry 错误审计原来拼接响应正文片段的行为；上下文溢出等运行时判断仍可在内存读取原 response，不依赖审计正文。请求哈希、原有配置身份和 token/耗时审计继续沿用。

另核对了 embedding、remote reranker、模型列表发现和内部 Node/测量 HTTP 客户端。它们不是上述 chat/completions 生成出口；本任务不改变检索 fallback 或模型发现协议，不以额度修复为由扩大到检索正确性。新增生成调用必须经过上述共享额度边界。

### 批量停止与已有恢复能力

没有增加全局 `paused` 数据库状态。使用现有终止态加独立暂停原因，避免修改全局 run 生命周期、状态 CHECK 和所有消费方；展示为“已暂停”。这意味着数据库中父 run/generation 的 `status` 仍为 `failed`，应结合 `error_stage/error_code=provider_quota_exhausted` 解释为可恢复的账号暂停，不等同于内容/证据失败。

| 执行器 | 额度错误后的行为 | 恢复方式与限制 |
| --- | --- | --- |
| 病历事实 work items | 专用异常从 `facts.advance` 传播；工作线程设置停止信号，coordinator 不再 launch；generation 停止自动派发；未完成项保持 pending；已持久化项和旧 published 指针保留 | 原来没有独立事实继续入口。新增有写权限及版本绑定检查的 `POST /api/v1/patient-records/versions/{version_id}/facts/resume`，仅将该 parse run 的额度暂停 generation 重置 pending/attempts，继续同一代任务；不重建已完成项 |
| workflow V2/PPI table items | 专用异常不变成 NodeFailure；当前项回 pending，额度失败退还一项重试预算；停止后续处方；成功项不修改 | 复用 `continue_table`。记录额度暂停时间，继续时扣除账号暂停等待时间，防止充值数小时后仅因墙钟预算无法继续；实际运行耗时与单项预算仍受约束 |
| 通用 V2 图/iteration | 不进入节点重试，不把额度错误投影成逐项失败；顶层保存已有部分 workflow trace 并停止 | 复用已有 retry / Studio resume；是否复用某节点仍由原有快照、安全与版本校验规则决定 |
| 就诊通用批次 coordinator | 子 run 的持久化 error_stage 保持额度身份；当前项标 pending，后续项不启动，前项报告保留 | 复用现有 batch continue 和 `retry_child`，失败子运行克隆原冻结绑定，成功项跳过；不放宽权限/版本/证据检查 |
| L7 material runtime | 第一次额度异常直接退出，不能进入下一轮模型尝试或生成兜底临床结论；保留原有错误收尾机制 | 复用现有 run retry；重新准备材料及执行该 run，并不宣称新增了 L7 的任意中间步骤 checkpoint/resume |
| 通用 sync / worker / streamed run | 持久化额度 error_stage 和中文 error；事件标“已暂停”；不会把额度错误降为工具错误并继续下一轮 | 复用原有重试入口。未新增统一 checkpoint 平台 |

前端 `RecordProgress`、`RecordFacts`、运行详情、统一运行页及结果渲染复用现有提示区，显示“模型账号额度不足，已暂停，充值后可继续”。病历进度页增加“充值后继续整理”按钮；run 状态标签用暂停原因投影为“已暂停”。已有发布事实仍可阅读。

### 低成本跨 worker 熔断

复用现有 Redis，不新增服务、迁移或模型路由策略。以 provider_id 为隔离身份；legacy 路径以 API base 的哈希隔离。Redis key 不含请求、响应、患者、密钥或 URL 正文。

1. 识别到额度响应立即设 open marker 和 60 秒 gate。后续调用在发 HTTP 之前被拒绝。
2. 60 秒后仅一次调用通过 Redis 原子 SET NX 获得探测令牌，其余 worker 继续快速拒绝。60 秒是限制并发失控、并给充值账务传播留出时间的兜底，不是账号恢复判定，也不是自动重启所有批次。
3. 探测占用单独租约，至少 600 秒，或配置最大模型超时加 30 秒（取较大者）。这是为了防止长响应尚未结束就又放行并发探测，并在 worker 崩溃后最终释放。额度响应会立即重新设置 60 秒冷却。
4. 成功探测只用自己的令牌关闭熔断，不能由额度发生前的迟到成功响应清除新熔断。open marker 最长保留一天，避免永久遗留；用户仍须通过现有继续/重试入口恢复原批次。
5. Redis 使用连接池、0.2 秒 connect/socket timeout，关闭客户端内建退避重试。Redis 不可用时降级为进程内锁保护的同样熔断；跨进程共享能力在该故障期间降低，但批次持久化暂停仍阻止再次自动派发。

已经发送的并发 HTTP 无法回收。修复承诺停止后续派发和新 HTTP；不宣称首个响应前的所有并发都能取消。恢复探测可能产生一条真实新请求，本轮测试没有执行生产探测。

## 验证

最终完整回归已经完成，按 test id 对照开始时冻结的干净 origin/main 归档，新增失败为 **0**。全量基线本身存在失败，不能将本次结果描述为全库测试全部通过。

- 专项验证：84 tests，全部通过。包括 14 个额度模块测试、40 个 registry 测试、18 个流式模型测试，以及 5 个执行器暂停恢复测试（3 个独立 PG、2 个离线 runtime）、7 个本轮发现的回归验证。
- HTTP MockTransport：百炼欠费 400、额度类 429、停用/欠费 401/403、普通 400、限流 429、5xx；欠费一次 HTTP，熔断下一调用零 HTTP；普通 400/429 不误判，5xx 在测试配置允许两次重试时保留三次尝试。
- 探测验证：单 provider 与其他 provider 隔离；12 个并发竞争仅一探测；失败探测/崩溃租约释放；迟到成功不清除新熔断；流式成功恢复；审计仅分类码。
- 跨 worker 验证：在随机 loopback 端口、db=15 的临时测试 Redis 上执行真实 Lua，两份独立本地缓存共用熔断/探测令牌；临时 Redis 随该测试清理，未使用运行中的 6379。
- PG 验证：事实暂停无失败 work item、同 generation 恢复；PPI 前项结果保留/后项 pending/退还 attempt/扣除充值等待；L7 首次异常退出；V2 不按节点重试；通用批次保留前项、暂停后两项并能恢复。
- 已有“响应正文进入审计”的两个测试保留 test id，断言改为安全分类字段。这是本任务要求的行为变化，不是忽略失败。
- 干净基线全量：`git archive origin/main` 导出到 `/tmp/provider-quota-main`；在导出的 `backend/` 内运行。11960 tests，91 failures、295 errors、66 skipped，499.771 秒。
- 本分支最终全量：11979 tests，90 failures、294 errors、66 skipped，404.002 秒。相对冻结基线新增 19 项测试，移除 0 项，新增失败 **0**。两项基线失败本轮未重现，不将其归功于额度修复。第一轮完整比较发现的 7 个新增回归已修复；最终全量使用全新独立库。早期调试/被中断运行不作为交付证明。
- 完整逐 test id 对比、失败列表及 29 个实现/测试文件 SHA256 见 [provider-quota-stop.tests.json](provider-quota-stop.tests.json)。全量、专项及 tsc 后复核，29 个文件与验证前冻结哈希完全一致；`git diff --check` 通过，暂存区为空，HEAD 未改变。
- 前端：`npx tsc --noEmit` 已通过；最终源码复核后的类型检查也以 exit 0 完成。只软链主目录 `frontend/node_modules`，没有安装依赖；没有执行浏览器验证或声称做过浏览器验证。

执行命令（所有正式后端验证均在相应 backend 工作目录执行）：

```bash
# 干净 origin/main 导出目录的 backend/
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/provider_quota_stop_main_test \
YXDP2_TEST_MODE=1 PYTHONPYCACHEPREFIX=/tmp/pycache-provider-quota-main \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s tests -p 'test_*.py' -v

# 本 worktree 的 backend/
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/provider_quota_stop_frozen_test \
YXDP2_TEST_MODE=1 PYTHONPYCACHEPREFIX=/tmp/pycache-provider-quota \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s tests -p 'test_*.py' -v

# 本 worktree 的 frontend/
npx tsc --noEmit
```

首次专项命令曾误从仓库根目录执行，立即因找不到 tests 模块而未执行任何测试；该结果已丢弃，后续验证均从本 worktree/backend 执行。未从主目录运行本任务测试。

## 风险、Now / Later / Not needed

**Now（已实现）**：安全分类与专用异常、所有生成 HTTP 出口接入、批次停止与结果保留、已有恢复链路接线、事实继续入口、跨 worker 熔断与单探测、中文暂停展示、相称离线/PG/Redis 验证。

**Later（需另行决定）**：根据将来真实网关的安全错误码字段扩充明确白名单；如产品需要，将所有生命周期数据库状态统一新增 paused；独立 embedding/reranker 的额度治理；Redis 故障期间更强的持久化 provider 熔断；L7 任意中间步骤恢复。这些没有用于推迟当前已验证生成调用链的修复。

**Not needed**：新服务/消息队列、切换全局模型或 provider、修改禁用模型配置、变更 skill/证据验收、重新处理已成功项、扩大医疗推理与检索策略、真实欠费探测、大型模型评测、发布/部署操作。

仍有两项明确限制：历史 7855 次 400 不足以逐条证明其 error.code；Redis 不可用时无法保证跨进程共享熔断。两者都不会被本报告描述成已经排除。完整回归新增失败为 0、专项验证及最终 tsc 均已满足，当前修改具备交付条件；未发布到正在运行的主工作区。

READY
