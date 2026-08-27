# Default Agent 知识库候选召回覆盖开发计划

## 1. 冻结目标与停止条件

只在当前 `main` 的 `document_retrieval_gateway/v3` 与
`document_retrieval_receipt/v1` 合同内，修复 Default Agent 普通知识库检索在候选池
收敛过早时丢失正确直接证据的问题。

完成条件是：本计划冻结的五个失败用例，其目标直接证据先进入 Gateway 的 18 条候选
回执，再经 10 条 reranker 输出进入默认 `top_k=5` 的模型可见结果；引用仍只能由最终
五条模型可见直接证据签发。做到后停止，不扩展为答案覆盖平台或 Search Unit v4/v2。

分支从 `origin/main@3e7fd40e84b2306c34f698fc2dfc7c405d395389` 创建。不得携带
已关闭 PR #522 的 v4/v2 persistence、membership hydration、group rerank、Search Unit
私有文本或新 receipt schema。

## 2. 当前 main 的 v3/v1 基线

不可变基线清单位于
`tasks/assets/default-agent-kb-recall-v3-baseline-2026-08-28.json`，记录了：

- 精确 commit、15 个独立测试问题与被排除的 1 个澄清 follow-up；
- query 比较严格复用运行时 `.strip()`：只移除首尾空白，内部字符和空白保持原样；
- 当前用户的 `all_readable_formal_kb` 范围、8 个普通文档与 authorization scope hash；
- 五个失败问题的精确 query、18 个候选 ID、目标 doc/run/projection/chunk/page/hash；
- v3 Gateway 与 v1 receipt；
- 隔离进程中 embedding 为 placeholder、receipt 为 degraded 的限制。

该基线已直接从当前 `origin/main` 代码和当前 PostgreSQL/Qdrant 只读重放，五个目标都在
Gateway 18 条回执形成前丢失。历史会话只作为问题来源，不作为因果或合同证明。若开发
前目标身份、scope hash 或 current projection 已漂移，立即停止并重建清单，不用旧 ID
硬凑通过。

已复现的失败是：

1. RSI/RFS 第 6 页阈值片段缺失；
2. 国家基本药物目录第 14 页奥司他韦规格片段缺失；
3. PPI/氯吡格雷第 11 页最终建议缺失；
4. PPI 批量规则 seed 第 1 页缺失；
5. 双来源问题只有儿童流感指南，缺少国家基本药物目录。

隔离重放未证明生产语义向量与 reranker 正常；因此发布验收必须通过已预加载 reranker
的真实 Default Agent 再跑同一链路。它已经足以证明当前 P0：候选在 reranker 前被
v3 Gateway 的 18 条回执排除。

## 3. 根因与目标数据流

### 3.1 当前错误顺序

当前 Default Agent 默认 `top_k=5` 的实际链路是：

```
精确可读范围
→ hybrid provider 内部构造最多约 90 条 lexical/semantic merge pool
→ provider candidate_postprocessor 提前收敛为 18 条
→ Gateway 忽略/拒绝 unsupported Search Unit
→ Gateway 精确 scope 验证
→ Gateway 再排序并签发 v1 的 18 条 candidate receipt
→ reranker 取 10 条
→ 工具模型可见 5 条
→ host source receipt / evidence token
```

查询 analyzer 还按原出现顺序截取前 24 个词，长中文问题会让 RSI/RFS、药名、数值、
剂型、规格、相互作用等后部硬约束出局。provider 又在精确版本、安全与 authoritative
title 绑定前截断，重复文档/表格行可以占满 18 条。

### 3.2 修改后的硬顺序

```
精确 ACL/current-version/lifecycle scope
→ provider 返回既有内部上限内的 expanded direct-child pool（默认 90）
→ partition unsupported semantic_search_unit（合法对象忽略，citation-like/malformed 拒绝）
→ exact ACL + doc/run/projection 或 lifecycle + searchable + direct-evidence 验证
→ authoritative title 按 doc_id 绑定
→ exact anchor / named-source reserve / structural completeness / soft diversity / score fill
→ 收敛为 18 条
→ exact structure/parent hydration
→ document_retrieval_receipt/v1
→ reranker 10 条
→ 默认模型可见 5 条
→ 仅为这 5 条签发 host receipt 与 evidence token
```

provider recall budget 与 Gateway final candidate budget 必须是两个内部参数：前者默认 90，
后者仍为 18。实现不得把 90 暴露为新公开合同，不得把 18、10、5 偷换成同一个 top-k。

## 4. 范围

### Now

1. 查询侧 24 词选择：保持 `cjk_lexical_analyzer/v1` 的索引写入不变，仅改变 query
   selection。优先级依次为用户原文中的数字/单位/版本、英文缩写、已识别药名与通用
   请求维度、跨整句采样的 CJK bigram，最后才用单字补足；确定性去重且不得推断新实体。
2. hybrid provider 增加默认关闭的内部“延后候选收敛”选项，使 Gateway 可以接收当前
   provider 已经计算过的最多 90 条 merge pool。现有其他调用者默认行为不变，不增加
   PostgreSQL/Qdrant 的读取上限。
3. Default Agent dual-layer 调用显式传入 `provider_recall_budget=90`、
   `candidate_budget=18`；其他 Gateway 调用者不自动扩大。
4. 只在 Gateway 完成精确验证后执行候选选择。优先级固定为：
   - exact clause anchor；
   - 用户明确点名且可读的 normalized-title group，每个不同标题组至少保留一条直接证据；
   - 已命中表格行所需的结构完整性；
   - 对有 query signal 的其他文档做软性多样性；
   - 按原混合分数与 child ID 确定性回填。
5. 标题规范化只处理 allowlist 后缀：文件扩展名、空白/分隔符、`副本`、`加水印`、
   `copy` 与末尾 `(数字)`/`（数字）`。匹配使用精确 scope 后由 `doc_id` 绑定的
   `kb_documents.doc_title`；normalized title 从不作为身份、ACL 或版本条件。
6. 同 normalized title 多个 doc_id 时，命名来源 reserve 先取原分数最高、再按 doc_id
   稳定决胜的一条；其余副本只能经分数回填进入，不能凭名称重复占满 reserve。
7. 冻结用例的 18 kg 表格行已经在单个 canonical evidence child 中序列化了表题、列头、
   治疗/预防值和表注。结构完整性阶段必须保留该 child 与原 `structural_ref`，本次不新建
   sibling membership、不拉取表外上下文；合成测试覆盖“已完整则不额外扩张”。
8. 修改 Default Agent 提示，明确“本轮未检索到”不能证明资产不存在。由于 prompt 无法
   提供确定性治理，该项只作为模型行为回归指标，不作为本变更的硬安全保证。

### Later

1. 基于 authoritative inventory/retrieval status 的确定性“未上传/未索引”措辞治理。
2. 答案维度覆盖验证和有证据触发的第二次定向检索。
3. 对 embedding/fusion/reranker 的独立质量评估。
4. 如出现真实结构缺口，再设计同 table identity 的 sibling evidence 选择。

### Not needed

1. v4/v2 Semantic Search Unit persistence、membership、group rerank 或新 schema。
2. 数据库迁移、索引重建、重新上传、Qdrant payload 变更。
3. 替换 embedding、reranker、聊天模型或调整全局模型策略。
4. 修改 evidence token、citation audit、公开 Gateway/receipt 合同。
5. 仅调大全局 final top-k 来掩盖候选选择错误。

## 5. 安全不变量

现行 v3/v1 的 `retrieval_chunks` 没有普通 direct child 的通用 `is_citable` 列，不得为
满足计划文字而发明列或迁移。普通候选的可引用资格由以下事实共同决定：

- direct evidence tier，不是 `semantic_search_unit`；
- 非空 child ID 与 evidence text；
- 精确 `doc_id + active parse_run_id + active projection_id`，或精确 seed lifecycle tuple；
- resolved ACL/current version/searchable scope；
- 通过结构 hydration 后仍可核验。

Search Unit 保持当前兼容合同：`is_citable=false`、无 `source_ref`、无 evidence text、
身份完整的对象被忽略；`is_citable=true`、携带引用内容或身份不完整的对象 fail closed。
候选选择只能移动已验证直接证据，不能制造、复制、改写 evidence 或扩大 scope。

以下身份边界必须有测试：

- stale index title 与 authoritative title 不同；
- 同标题不同 doc_id；
- 同 normalized title 不同 current projection/version；
- ACL 外同名文档；
- 合法 non-citable Search Unit 被忽略；citation-like/malformed Search Unit 被拒绝；
- 同页多个结构行仍以 chunk ID + exact scope + structural identity 区分。

## 6. 实施阶段

### A. 先写失败测试

1. 校验 manifest 的 commit、contract、scope 与 target hash；漂移则停止。
2. query term 测试证明当前 24 词截断丢失 RSI/RFS、eGFR、2026、规格和后半维度。
3. provider/Gateway 测试证明当前 90→18 在验证前截断目标。
4. title collision、Search Unit fail-closed、ACL/current projection 和 receipt identity 测试。

### B. 最小实现

1. 在 query-only helper 中实现确定性优先词选择，不改 builder/analyzer version。
2. 在 hybrid provider 增加默认关闭的 defer-selection 参数，复用现有 5 倍内部 pool，
   不把上限从 90 提到 360。
3. 在 Gateway 增加可选 `provider_recall_budget`，仅 Default Agent dual-layer 传 90；
   final `candidate_budget` 仍为 18。
4. 在 `_partition_unsupported_search_unit_hits` 与 `_validated_candidates` 之后实现选择，
   authoritative title 只能来自 resolved scope。
5. 只做一处 prompt 资产调整，并用资产加载测试证明运行时真正加载。

### C. 链路验证

1. 断言 provider pool ≤90、Gateway receipt=18、reranker input/output=18→10、工具 payload=5。
2. 断言目标 rank、candidate ID、candidate scope hash 与 order；同 title 不合并 doc_id 身份。
   PPI 同标题副本中只有 manifest 标记的 scope 内 doc_id 可命中，scope 外副本必须不出现。
3. 使用 `build_search_skill_kb_payload_executor` 的 Default Agent 路径，验证 receipt minter
   只接收最终模型可见 5 条，discarded candidates 不产生 source ref/evidence token。
4. 五个冻结失败查询必须满足 manifest 中的 target；18 kg 行必须同时保留治疗、预防、
   表头与表注；eGFR 不足问题继续明确证据不足。
5. 对其余 10 个问题做回归，候选/引用安全是硬条件，模型措辞是行为指标。

## 7. 测试矩阵与性能边界

### 单元/集成

- query priority：短问句、长中文、ASCII 缩写、数值单位、版本、重复词、纯标点；
- provider defer-selection：默认调用完全不变，Default Agent 返回最多 90；
- selection：anchor、两个点名来源、标题后缀、同名副本、软多样性、分数回填、确定性；
- safety：ACL、current triple/lifecycle、Search Unit ignore/reject、结构身份；
- end-to-end executor：90→18→10→5、v3/v1、receipt/source ref/token 只覆盖最终五条；
- degraded：embedding timeout/error 时 lexical 仍安全，且不把 degraded 伪报 complete；
- prompt asset：运行时加载修改后的 miss/inventory 边界。

### 真实运行

- 从 current main 先做只读候选重放，再从候选 commit 做相同重放；
- 已预加载 reranker 的真实 Default Agent 运行五个失败查询；
- 完成后运行全部 15 个独立问题；该 E2E 会创建 chat/run/invocation/receipt 记录，属于
  有限、可审计的状态写入，不声称“无数据写入”；
- 记录 candidate IDs、scope hashes、reranker ranks、最终 5 条 source refs、receipt version；
  trace 只记录 ID/hash/count/status/elapsed，不保存额外原始 query 或 evidence text。

### 性能

- provider 内部 pool 上限仍为 90；Gateway final=18，reranker=10，model-visible=5；
- 不增加 embedding 调用数，不改变 Qdrant/PG 单侧现有 candidate limit；
- 五个真实查询各自遵守现有 Default Agent deadline，上线前比较基线与候选 commit 的
  total retrieval elapsed；P95 样本不足时不伪称 P95，只报告五次逐项耗时；
- 超时保持既有 degraded/fail-closed 语义。

## 8. 独立评审门禁

计划首审与最终代码审查都使用 `fork_context=false` 的零上下文代理，但必须是不同代理。
计划审查依据：

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.agents/skills/review-development-plan/SKILL.md`
  SHA-256 `9e02b01f8b8eb3e9dbd49cf1728e6ebd5f4ec3d2b23df04d0ef47489394a9706`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.agents/skills/review-development-plan/references/review-rubric.md`
  SHA-256 `a769e666c658c3900c95a35f49ebfa567d046ef1f9d85b75a211141497a8c060`

计划 closure review 只关闭首审命名的 P0/P1，结论必须为 `APPROVE` 才开发。实现代理只读
本计划和 manifest，不接收当前对话结论。

代码审查代理自行读取 `origin/main...HEAD`、当前实现、测试输出、真实重放、DB receipt
与 Git 状态，不接受计划或实现者自述。首次做完整审查；修复后只做 named-finding
closure review。所有 P0/P1 关闭并 `APPROVE` 后才允许提交、推送、合并和部署。

## 9. Git、发布与回滚

当前 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-dev-main-3000` 已确认 dirty，且运行着
3000/8000/8091/worker 进程。不得清理、覆盖、快进或把它作为新版本部署 checkout。

发布步骤：

1. 审查前记录 `origin/main...HEAD` diff hash、候选 tree hash 和测试证据；只 stage 本任务
   文件。任务分支允许本计划与 manifest 作为 task-scoped untracked artifacts，代码
   baseline 仍必须相对 origin/main 无其他改动。
2. 评审通过后 conventional commit、push、创建 PR；核对远端 PR diff/tree 与已审对象
   一致后合并到 main，再 fetch 并记录 merge commit。
3. 在切换前查询 active `agent_host_runs`、review/KB/文档任务与队列；有运行任务则停止
   发布，不强杀任务。记录现有 3000/8000/8090/8091 与各 worker 的 PID/CWD。
4. 为合并后的 main 创建新的、干净的 detached deployment worktree；另保留一个固定在
   last-known-good `3e7fd40e...` 的干净回滚 worktree。任何一个 dirty 都 hard stop。
5. 使用旧部署 checkout 的 canonical stop script 仅停止应用进程，不动 PostgreSQL、Redis、
   Qdrant 或 Colima；随后用新 deployment worktree 的 canonical start/status 脚本启动。
6. 验证 3000 页面、8000 API、8090 OCR、8091 agent runtime、所有 worker CWD 都属于新
   deployment worktree，并运行五个真实问题、v3/v1 receipt 与 15 问回归。

回滚不自动创建 revert commit。若新部署失败：停止新 checkout 的应用进程，用固定的
last-known-good 干净 worktree 重启旧 commit，验证端口/CWD/health 后报告；数据库和
Qdrant 无 schema/index 变化，无需数据回滚。禁止触碰 dirty 的旧 checkout 内容。

## 10. 最终交付判定

只有同时满足以下条件才报告完成：

1. 五个 target 在 18→10→5 三阶段均有证据，15 问无阻断退化；
2. v3/v1、ACL/current scope、Search Unit 与 citation 边界保持；
3. 独立代码审查 `APPROVE` 且无 P0/P1；
4. PR 已合并到 main；
5. 本机 3000 与相关服务由已合并 main 的干净新 worktree 提供，PID/CWD/health/真实回执
   全部验证；
6. dirty 用户 worktree 未被修改、清理或覆盖。
