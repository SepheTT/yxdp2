# 中间机四项平台缺陷修复

状态：**BLOCKED**。四项代码修复与全部指定离线验证已完成；首次 runtime 测试违反了禁止写正式库的限制，不能按全部约束验收为 READY。未提交。

## 目标与冻结范围

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-retestfix`，分支 `fix/middle-retest-defects`，起点及与 `origin/main` 的 merge-base 均为 `24b26b20651ae25e9eecaf9ed6f141b472fc0a11`。开始时只有用户已有未跟踪 `.codex-out/`，保留不动。

目标仅为复测报告“仍失败项：为什么失败”第 2、3、5、6 节的四项生产根因。完成条件：四项离线回归通过、新测试纳入 offline_manifest、两套指定脚本通过，以及 runtime 自身测试/构建通过。没有把离线模拟视为中间机真实业务验收。

Now：修复四项并验证原失败形态。Later：部署后重新运行中间机业务复测；既有不合格路由需另行授权处理。Not needed：放宽引用/证据/资格门、修改旧运行或技能资产、真实模型资格评测、修复旧聊天恢复及空 PPI 规则资产。

## 1. 正式表格运行范围冻结

亲自读取 `retest/diagnostics.json`：run `12069fac-09c9-457f-b020-f901fc418559` 的嵌套 scope 为 `collection_ids=[]、doc_ids=[]`，另一字段有 175 个文档；当前 router 无条件写入 Pydantic 默认空列表，review 创建再次写 ACL 集合，gateway 对两者求同并拒绝。该错误不是数据库锁或表格识别故障。

改法：router 使用 `model_dump(exclude_unset=True)` 保留选择器是否被提供；review 的创建入口共用 `_freeze_review_kb_scope`。请求选择器只在创建时消耗，目录选择器解析为文档 ID，再与可读集合求交；持久化只保留 `_accessible_kb_doc_ids` 这一份有效冻结结果，删除嵌套请求 scope。同步覆盖同步/异步/排队、外部适配器、dryrun 和 table-batch-readiness 的 review 创建入口。case 资源消费者把冻结 `[]` 当作空集合，避免再次扩展绑定资料。

| 输入 | 冻结语义 |
|---|---|
| 省略 kb_scope 或 kb_scope={} | 创建当时的可读文档集合 |
| doc_ids=[]（无非空目录选择器） | 空范围 |
| 非空 doc_ids | 指定文档与可读集合求交 |
| 非空 collection_ids 且无非空 doc_ids | 当时目录文档与可读集合求交 |

已有 gateway 的旧格式兼容和冲突拒绝保留；已持久化的矛盾旧 run 不被解释成更宽范围，也不被修改。之后撤销 ACL 仍会拒绝旧 pin，新可读文档不会自动进入已冻结范围。

回归：175 文档默认请求、实际 create_review_async 持久化、显式空集、目录解析、指定文档求交、空 ACL、当前 ACL 撤销/后增文档及旧冲突拒绝。

## 2. 指定文档核查政策两端一致

亲自读取 `retest/document-policy-root.json` 与提交消息：8 个 heading/paragraph 单元都有 evidence_recognition、没有 structural_ref；Python 生成全局政策绑定，1907 UTF-8 字节；Node 判定 policyRequired=false 后拒绝非空绑定。政策用于程序识别与人工核验状态的限制，文字识别也需要它；删掉政策会丢失真实证据限制。

改 Node：只要 authority 单元含 evidence_recognition 就需要政策，与 Python 生产者一致。保留唯一系统提示 suffix、精确字节数/hash/location、模型视图映射与 authority hash 校验；未绕过独立核查。

两端回归：Python 纯文字绑定/精确 suffix/无 recognition 的空绑定；Node 表格、段落、标题，以及缺失、重复、hash/location/size 篡改、重插单元政策、空绑定和无 recognition 的非法非空绑定。Python 回归模块还执行三个 Node 合同测试，使两端进入 offline_manifest。

**部署必须重建并更新 agent-runtime 镜像。** 复测证据中的实际 runtime 仍是 `642f09526-patient-record-20260929`；只更新 backend/frontend 无法生效。本任务没有部署或重启。

## 3. 多轮自包含回答缺 completeness

亲自读取 `retest/sourceqa-generation-evidence.json`：追问携带“2+3=5”历史；两次原始输出均为 `{"kind":"answer","body":"刚才的结果是5，乘以2等于10。","basis":"self_contained"}`，缺 completeness 导致 shape 拒绝，属于输出合同而非历史遗失。

最小改法：仅在冻结合同明确启用 self_contained 政策，且 basis=self_contained、缺少 completeness 时，宿主填入 `answered`。它表示该类别无需资料依赖，不表示医学支持或独立语义审核通过。仍拒绝未完整接收的响应、额外字段、非法已提供 completeness、自包含回答引用、未知引用及资料回答缺字段/缺依据。

回归：原始 JSON、政策/传输门、资料字段和引用要求、实际 Source QA 生成循环的历史输入与单次模拟调用发布。真实模型零调用。

## 4. 创建助手缺路由时优先选合格模型

亲自读取 `retest/route-assets.json`、`authoring-ready.json` 与实际创建响应：精确路由为 deepseek-v4-flash；最新 manual/general_authoring_v1 记录 passed=false，且旧 workflow case 名称不满足当前完整套件；创建 409 符合现有资格门。当前 seed 确实直接取默认对话模型。

改法：仅缺路由时枚举启用 provider/model 的 chat 模型，调用既有 `authoring_model_is_qualified` 完整门，要求最新记录通过、现行套件全部通过、技术配置未变，并排除禁用模型/提供商。优先选择通过者；没有通过者才退回启用默认模型。退回写入说明并记录“需先完成资格评测”；就绪接口保留 authoring_model_unqualified 并附同样的行动说明。没有生成生产资格记录，已有路由不改，禁止模型校验保留。

回归：真实测试 PostgreSQL 中旧通过+最新失败、缺套件项、停用候选、合格候选、资格后的配置变更、缺合格记录回退、现有路由不变与资格记录数量不变；另测日志/就绪提示和既有禁止模型拒绝路径。

注意：中间机已存在的不合格精确路由不会被此启动修复覆盖，这是“已存在路由不动”的要求；本任务没有修改它或发起资格评测。

## 验证记录

- 新增定向回归：23 项通过（包含 Node 合同子测试），已加入 `scripts/acceptance/offline_manifest.json`。
- `scripts/acceptance/run_platform_acceptance.sh` 最终：871 项，失败 0、错误 0、跳过 0，退出码 0。
- `scripts/test-all.sh` 最终：后端 13601 项，失败 0、错误 0、跳过 114；HMAC proxy 3/3 通过，整脚本退出码 0。跳过为历史证据或专门外部/真实环境前置条件不足，未把它们算成实际通过。
- `git diff --check`：通过。

首次平台脚本与 runtime 并行运行曾遇到共享锁内存不足（867 项，1 失败、1 错误）；停止并行全套后，最终串行平台验收 871 项通过。此前中断的 test-all 不作为通过依据。

runtime 最终使用仓库锁定的离线 Node **22.19.0** / npm **10.9.3**，在独立库、文件并发为 1 的条件下：**257/257 通过，失败 0、跳过 0**；构建、类型检查通过，新增三个 Node 政策合同测试也单独通过。早期系统 Node 25.5.0 的运行曾出现 Phase 6 capacity 的 PostgreSQL `53200 out of shared memory`；该结果保留为历史失败，不能覆盖最终锁定工具链的通过结果，也不单凭先后顺序断言精确因果。

另一个既有 Node fixture 缺少当前受控合同必需的 contract_version；只在 fixture 引用生产常量补齐，不改生产验证器。

本机数据库 max_connections=100、max_locks_per_transaction=64、max_prepared_transactions=0。尝试创建独立临时测试 PostgreSQL 实例时，initdb 被沙箱拒绝 `shmget: Operation not permitted`，未启动实例，初始化程序自动移除数据目录。未改既有数据库配置或重启任何既有服务。最终 runtime 容量门完整通过，未降规模、未跳过、未放宽。

## 限制偏离与数据核查

**首次 runtime 全量测试漏设 AGENT_RUNTIME_TEST_PG_DSN/PG_DSN，测试代码回退到 pharmacy_review 并执行临时 schema 写入。此操作违反用户明确限制，因此不能宣称全程无正式库写入，也不能交付 READY。已停止该轮，后续所有数据库测试均显式绑定独立 *_test 数据库。**

只读核查（连接强制 default_transaction_read_only=on）发现 `agent_phase6_capacity_load_a8e761c8d26945c39f04134486d869ec`、`agent_phase6_capacity_py_015c16e1dda9402a9497de819f022275` 及已有 `agent_runtime` schema。没有事前正式库快照，不能证明业务行零变化或这些临时 schema 的全部来源；未擅自删除它们、恢复旧行或追加正式库写入。原始首轮日志也保留，不以之后的隔离重跑掩盖该偏离。

未 SSH、未真实模型调用、未重启既有服务、未 commit/push；已有 `.codex-out/` 保留。测试依赖仅以 worktree 内 symlink 使用主仓 backend/.venv 和 agent-runtime/node_modules；frontend 使用要求的 FRONTEND_TEST_NODE_MODULES。本任务使用的 5 个独立测试库全部删除，维护库只用于建库/删库和只读元数据核查；未对正式库追加清理写入。清理后 metadata 查询确认这 5 个库均不存在。


## 可复核证据与重跑方式

- [新增 23 项定向回归](middle-retest-defects.evidence/target-final.log)
- [平台 871 项验收](middle-retest-defects.evidence/acceptance.log)
- [test-all 完整输出](middle-retest-defects.evidence/test-all.log)
- [锁定 Node 22.19.0 的 runtime 构建与 257 项测试](middle-retest-defects.evidence/runtime-node22.log)
- [锁定 Node 的三项政策合同](middle-retest-defects.evidence/policy-node22.log)、[类型检查](middle-retest-defects.evidence/runtime-lint-node22.log)
- [测试库清理回执](middle-retest-defects.evidence/test-database-cleanup.json)
- [生产与测试源文件 SHA-256](middle-retest-defects.evidence/source-hashes.json)
- [首次误用正式库的原始 runtime 日志](middle-retest-defects.evidence/runtime-first-unsafe.log)
- 修复前：[Python 原失败形态](middle-retest-defects.evidence/before.log)、[Node 段落/标题政策错误](middle-retest-defects.evidence/node-before.log)

两套脚本分别用新的 loopback `*_test` 库，显式设置 `TEST_PG_DSN`、`PYTHON_BIN`、`FRONTEND_TEST_NODE_MODULES`；最后一轮整套测试串行执行。runtime 必须同时设置 `AGENT_RUNTIME_TEST_PG_DSN`、`PG_DSN`、`TEST_PG_DSN` 为新的同一测试库，并设置 `LLM_MOCK_MODE=true`、`MODEL_REGISTRY_ENABLED=false`、`YXDP2_TEST_MODE=1`，使用锁定 Node/npm 构建后执行 `node --test --test-concurrency=1 dist/test/*.test.js`。已有测试存在正式库默认值，不能省略这些隔离变量。

最终 `git diff --check` 通过，源文件 hash 无漂移，HEAD 未变，index 未暂存。
