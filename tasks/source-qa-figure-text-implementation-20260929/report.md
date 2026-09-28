# 图中文字可检索、可引用：实现报告

## 结论

已完成第 7 节 Now 范围，供代码评审。新投影可生成独立图节点文字来源，新 Source QA 请求可读取、引用并在提交前重读；未审核的连线、自动路径和 Mermaid 不进入该文字来源。

依据：[只读诊断报告第 7 节](../source-qa-figure-indexing-check-20260929/report.md)。该报告按原文件逐字附入 PR，其提到的线上原始快照仍在原诊断目录，不随本 PR 上传。

基线：`bffb2b579c09d02be9f90065acf2dd11df969ba0`（PR #576）。独立工作区和分支 `codex/source-qa-figure-text-20260929`。

## 问题、改动与边界

原问题是整图人工审核门同时排除了已经识别的节点文字。现将文字资格和图结构资格分开：

- `figure_node_text` 来源引用复用 `figure_node` chunk 类型，公开来源类型为 `figure_text`。节点文字保持原字符、换行、列表和条件；图题为空时不凭数组次序伪造“图1”。
- 文字绑定文档、parse、IR/file hash、figure/node ID、页码、图/节点 bbox、crop、asset hash、识别收据 hash、节点 text hash、窗口范围及 projection。每次读取重新从精确 IR 重建，而非只信任 chunk 自述。
- 缺失绑定、识别失败、unsupported、明确拒绝、已知文字损坏、身份/hash/range 篡改均不得准入。数据库后续明确拒绝也会在读取或最终重读时阻断；无人工审核记录不阻断文字。
- `ocr_accepted` 仅表示来源绑定通过。来源快照与读者提示明确 **“程序识别、未人工核对”**，`text_layer_verified=false`，不伪造人工确认。
- `graph_qa_eligible()` 原语义未改。原有已接受整图节点/边仍走原路径；新增文字来源不输出边、路径、整张 Mermaid，model view 有独立分支。
- 节点超出单片上限时使用原有有界 tokenizer。Reader 在原额度内按同一节点的精确窗口身份读取连续片；每片标明不是完整节点。超出字节或数量额度不截断文字来冒充完整单元。S 编号仍只授权各自已交付原文，不授权跨节点连线。
- 最终候选 12 条、生成 system prompt、核验轮次、模型配置、其他 agent 工具类型白名单均未修改。

## 新旧隔离与生效

1. 新投影 `chunk_policy.figure_text_policy=source-qa-figure-text/v1` 纳入投影身份；canonical ingest 的身份计算与构建使用同一常量。旧策略构建与验证不追加该字段，不重算旧 hash。
2. 新请求冻结同名策略字段并纳入 frozen hash。仅这些请求传递文字来源能力；旧请求不接受该类型，不能仅补字段而保留旧 hash。
3. 保留旧投影/旧请求的数据，不改其快照。活跃请求遇到版本替换或权限撤销，仍由现有精确版本/ACL 重读拒绝。
4. 本次没有生效到线上。后续需另行审核、授权合并与部署；只对本指南重建投影即可，无需重新解析。重建涉及 **embedding 调用和线上数据库/索引写入，必须另行取得用户授权**，并核对 parse、IR/file hash 不变及三处索引身份/hash 一致，再按现有原子切换协议激活。
5. 其余 15 份资料未处理；没有全库评测。

## 文件清单

| 文件（backend/app/services/） | 用途 |
| --- | --- |
| document_structure_contract.py | 独立文字资格、边界绑定和确定性窗口重建 |
| document_retrieval_projection_service.py | 策略身份、文字投影、验证/证据重建，保留旧 graph 路径 |
| canonical_ingest_service.py | 新构建显式选择策略，防止复用旧空图投影 |
| document_retrieval_gateway.py | 新类型识别、精确 IR/节点/窗口校验、拒绝状态、禁止降级伪装正文 |
| document_source_reading_service.py | 文字身份/状态校验、受限连续窗口读取、精确页读取和最终重读 |
| source_qa_contract.py | 新冻结策略/hash 校验及准确的识别提示 |
| source_qa_service.py | 新请求启用类型、S 编号准入、提交前重读，旧请求隔离 |
| document_source_limited_explanation_service.py | 独立文字 model view，不要求 table_context_binding，不携带图结构 |
| document_evidence_status_service.py | 图文字识别快照及精确校验 |

测试：新增 `backend/tests/fixtures/source_qa_figure_text.json`、`backend/tests/unit/test_source_qa_figure_text.py`、`backend/tests/integration/test_source_qa_figure_text_pg.py`；更新 `test_source_qa_structure.py` 的合成旧请求夹具，去除新版本专用字段。

## 已执行测试

使用既有虚拟环境，先导入 `backend.tests` 安装测试隔离：不加载 `.env`；仅连接本机 `pharmacy_review_test`；网络守卫拒绝非回环目标，禁用在线 Qdrant/模型配置。新增 PostgreSQL 测试使用连接级临时表，结束 rollback。模型调用均由已有测试替身处理，未发出任何模型/embedding 请求。

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend:.:scripts   /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python   tasks/source-qa-figure-text-implementation-20260929/run_regressions.py
```

| 范围 | 实际执行 | 通过 | 失败/错误 | 跳过 |
| --- | ---: | ---: | ---: | ---: |
| 新增图文字单元 + PostgreSQL 闭环 | 23 | 23 | 0 | 0 |
| 全部 Source QA（含上述测试，非额外相加） | 138 | 137 | 0 | 1 |
| Source QA + 文档读取/投影等相关回归，49 个模块 | 593 | 589 | 3 | 1 |

三个非通过项均已用 `git archive bffb2b579` 的原始代码独立复现：

- `test_direct_retrieval_tables_have_only_exact_nonquery_owners`：已有 `read_bound_parent_siblings` 和 `discover_canonical_documents_literal` SQL owner 未列入既有静态白名单。
- `test_server_accept_host_hash_and_tool_consume`、`test_actual_accept_and_host_share_lifecycle_both_conditions`：既有 agent host 冻结夹具报 `agent_host_frozen_target_invalid`。
- 唯一跳过：`test_historical_real_frozen_prompt_is_byte_identical`，私有历史证据未纳入仓库。新增测试另行验证新/旧策略生成提示词相同及旧冻结 hash 不被改写。

因此 **不能称“全部回归通过”**。本次改动新增失败为 0；未借本任务修改上述其他模块或放宽测试门。

### 验收证据

- 修复前 3 个复现测试：1 failure、2 errors（缺投影入口、文字资格函数、新冻结策略），见 `before.log`。
- 固定本指南第 7 页说明框的脱敏 IR；旧策略无该图 chunk；新策略按“缺血性脑卒中史”真实 PostgreSQL FTS 命中，并完整保留严重 ASCVD 事件、≥2 个高危因素、糖尿病、高血压。原题也可在此固定测试库中词法命中。
- PostgreSQL Query/Open → Gateway hydration → Reader → Source QA service → S 编号 → model_sources → 引用展示 → 最终重读闭环通过；fixture repository IO 为替身，SQL/FTS/ACL 和交付逻辑为真实实现。
- file/IR/asset/text hash、parse/projection/figure/node/page/bbox、识别收据、窗口及各 receipt 字段篡改均有负例；后续拒绝、版本变化、权限撤销和行文字变化均阻断最终重读。
- 保留原图“视觉顺序边不代表真实跳转”的歧义说明，注入测试路径哨兵；新投影和 model view 均不含边/路径。已接受整图旧路径、表格、表题导航、真实专业名称检查回归保持原行为。
- 预算不足不交付截断引文；多窗口节点精确读取并显式标记各片不代表整节点；其他 agent 工具仍拒绝 figure_text。

完整实际结果：`regressions.json`、`regressions.log`。独立基线复现：`baseline-boundary.log`、`baseline-runtime.log`。`figure-text-tests.log` 为新增测试早期 22 项检查，最终新增 23 项以完整回归日志为准。

## 未完成与风险

- 未合并、未部署、未重建线上投影，线上目前不会自动出现新图文字。
- 测试证明固定 IR 到引用链的正确性；没有对线上 795 条候选做新的排序回放，没有调用生成模型，不能据此宣称线上原题完整答案已经通过验收。
- 既有程序识别可能有转录错误；本次依照用户决定允许未人工核对文字作为证据，并如实标注，未添加语义核验。
- 上述 3 个基线失败和 1 个私有证据跳过保留给评审；不是本 PR 的发布通过声明。

**本次零模型调用（含 embedding）、零线上数据改动、零全局模型配置改动。仅修改授权代码、离线夹具、测试及报告；测试库临时数据在连接结束时回滚。未启用思考模式，未使用禁用工具或 provider。**

判定：READY FOR REVIEW（本次目标及新增测试通过；3 个已独立复现的基线失败已披露。仅供评审，不代表可合并或部署）。
