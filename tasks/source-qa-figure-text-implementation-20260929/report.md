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
4. 本次没有生效到线上。后续需另行审核、授权合并与部署；部署后所有新上传、重新索引都会采用新投影策略；已有文档须重建投影后才生效，无需仅为本功能重新解析。首批人工重建可另行授权只操作本指南，这不是代码的生效范围限制。重建涉及 **embedding 调用和线上数据库/索引写入，必须另行取得用户授权**，并核对 parse、IR/file hash 不变及三处索引身份/hash 一致，再按现有原子切换协议激活。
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


## 评审收尾（PR #577，closure-only）

### 结论与完成条件

P1/P2 已关闭。仅隔离无图文字证据契约的消费入口、修正生效范围、保留既有安全降级规则并消除整图接受后的重复节点。绑定规则、失败即拒、旧冻结请求 hash、读取→S 编号→最终重读、图连线人工审核门均未改。

**Now：** 下列消费边界、P2 和对应离线测试。**Later：** 另行授权上线及投影重建。**Not needed：** 改模型、提示词、候选 12 条名额、追加核验轮次、扩大其他工具图读取权限、修 CI 环境或旧聊天页面测试。

核查方法：对当前 `backend/app/**/*.py` 做直接 SQL/低层函数 AST 扫描，另查动态表名、Qdrant 请求和所有 Gateway 调用方，逐项读取实现。完整 owner 清单见 `closure-consumer-inventory.json`；低层调用搜索见 `closure-low-level-search.txt`。以下“会/不会”指 **部署并重建后，修复前代码能否取得新类型**；“处理后”是本次结果。行号为本次最终代码，函数名作为稳定定位。

### 消费路径核实表

#### 直接原文或来源准入路径

| 代码位置 | 修复前结论及依据 | 处理后 |
| --- | --- | --- |
| `backend/app/api/v1/chat.py:845`（`_get_kb_parsed_text`） | 会：附件全文拼接 | 不会：SQL 排除 |
| `backend/app/api/v1/kb.py:222`（`get_kb_document_chunks`） | 会：管理端 chunk 预览 | 不会：count 与分页 SQL 同时排除 |
| `backend/app/services/general_agent_runtime_service.py:612`（`_export_parsed_text_for_pdfs`） | 会：导出的解析全文 | 不会：SQL 排除 |
| `backend/app/services/general_task_service.py:3668`（`_exec_read_uploaded`） | 会：read_uploaded 全文/范围读取 | 不会：count 与范围 SQL 同时排除 |
| `backend/app/services/general_workflow_v2_executors.py:457`（`_extract_one_document`） | 会：工作流提取正文 | 不会：SQL 排除 |
| `backend/app/services/general_workflow_runtime.py:180`（`_remint_child_grounding`） | 会：子任务引用重签发 | 不会：精确 chunk SQL 排除 |
| `backend/app/services/general_run_knowledge_source_service.py:363`（`_require_live_locator`） | 会：可证明图 chunk/page 存在但不检查图文字来源 | 不会：chunk/page 准入 SQL 排除 |
| `backend/app/services/document_parsed_content_service.py:299`（`_generic_items`） | 会：通用解析预览 fallback 把 chunk 当 text | 不会：SQL 排除 |
| `backend/app/services/review_evidence_preview_service.py:427`（`resolve_review_kb_evidence_chunk`） | 会：按指定 chunk 返回原文 | 不会：SQL 排除；历史已接受整图类型不受影响 |
| `backend/app/services/skill_normalizer/source_binder.py:28`（`_load_reference_excerpt`） | 会：技能参考文件采样摘录 | 不会：SQL 排除 |
| `backend/app/services/document_grounded_chat_service.py:3256`（`_canonical_source_chunk`） | 会：canonical 引用精确读 | 不会：SQL 排除 |
| `backend/app/services/document_source_retrieval_service.py:264`（`read_current_source_chunks`） | 会：canonical 分支原文索引页；旧 document_source 分支不会 | 不会：canonical count/page 共用排除；旧命名空间不改 |
| `backend/app/services/document_distillation_publish_service.py:248`（`_targeted_source_ref_valid`） | 会：canonical paragraph 索引存在性 fallback 可接受新类型 | 不会：canonical 索引 fallback 排除；IR block/table 校验不变 |
| `backend/app/retrieval/linearrag/trigraph_builder.py:19`（`build_trigraph_for_document`） | 会：canonical chunks 转为实体/边 | 不会：生成图谱前 SQL 排除；null-parse 旧派生文档不含新类型 |
| `backend/app/retrieval/linearrag/passage_retrieval.py:16`（`retrieve_passages`） | 会：只读取 text，丢失 source_ref | 不会：SQL 排除，覆盖已有图谱 contain-edge 指向新类型的情况 |
| `backend/app/services/document_retrieval_gateway.py:613`（`_explicit_clause_anchor_hits`） | 会：条款锚点 SQL 未选择 source_ref，可把图文字降为正文 | 不会：SQL 排除；不为该旁路新增图能力 |

上述每个位置均有独立命名测试（16 个 SQL owner），检查过滤谓词确实进入查询，再用真实 PostgreSQL 对该位置使用的 TEXT/JSONB 谓词测试新类型拒绝、普通正文/表格/旧整图保留及旧空/非 JSON ref 兼容。四个实际读取入口另有 SQL 级回放；这些边界测试不冒称运行了每个完整工作流。

#### 检索适配器、共享 Gateway 与实际调用方

| 代码位置 | 核查结论和处理 |
| --- | --- |
| `backend/app/retrieval/pg_fts.py:377`（`search_retrieval_chunks_fts`） | 会：KB 词法检索保留 source_ref；由 Gateway 决定是否交付，新 Source QA 仍需此适配器读取。 |
| `backend/app/retrieval/vector_qdrant.py:667`（`search_semantic_remote`） | 会：source_scope=kb 可取新节点，payload 保留 source_ref；全部生产 KB 排序调用经 pg_qdrant_stack → Gateway。case scope 不会。 |
| `backend/app/retrieval/pg_qdrant_stack.py:155`（`_grouped_lexical_candidates`） | 会：canonical 三元组只限制版本，不限制节点类型；进入 Gateway 默认排除。 |
| `backend/app/retrieval/pg_qdrant_stack.py:248`（`_grouped_semantic_candidates`） | 会：同上；不修改索引存储或向量生成。 |
| `backend/app/retrieval/pg_qdrant_stack.py:461`（`search_kb_hybrid`） | 会：负责组合适配器；生产 KB 调用边界为 Gateway。 |
| `backend/app/retrieval/pg_qdrant_stack.py:883`（`search_kb_linearrag_with_meta`） | 会：hybrid fallback 可含节点；经 Gateway 排除，graph passage 路径单独 SQL 排除。enrich 不补 source_ref，故不能只依靠 Gateway。 |
| `backend/app/services/document_retrieval_gateway.py:2616`（`search`） | 修复前会交付；现在默认 allow_figure_text=False，正常/超时回退两条候选校验路径都排除；仅显式能力传递可继续已有精确 hydration。 |
| `backend/app/services/document_dual_layer_rag_service.py:800`（`retrieve_dual_layer_candidates`） | 修复前会；现在默认关闭，只有新 Source QA 的冻结策略传递 true，普通聊天/工具调用不传即排除。 |
| `backend/app/services/source_qa_service.py:248`（`_retrieve`） | 会，且允许：仅 frozen.figure_text_policy 精确匹配 v1 才 opt-in；原读取与识别标注契约不变。旧请求不发送此能力。 |
| `backend/app/graph/nodes/retrieve_evidence.py:953`（`_retrieve_for_finding`） | 直接 pg_qdrant_stack 调用只查 case，不会取得 KB 图文字；其 KB 检索实际调用 Gateway（约 1133 行），修复前会，现在默认排除。 |
| `backend/app/graph/nodes/pre_retrieve_kb.py:85`（`pre_retrieve_kb`） | 修复前 KB Gateway 可能返回；现在默认排除。 |
| `backend/app/services/library_document_chat_service.py:81`（`_active_chunk_counts`） | 会计数新 chunk，但不选择/返回原文；只建可用性摘要及资料问答上下文，不是直接证据消费者。真实回答服从 Source QA 冻结策略/普通聊天 Gateway 边界，无需过滤计数。 |
| `backend/app/services/document_grounded_chat_service.py:3196`（`_document_source_record`） | 不会：只查 source_scope=document_source；该旧构建器不启用 figure-text 策略。其 canonical 精确路径已在上表排除。 |
| `backend/app/retrieval/pg_qdrant_stack.py:367`（`search_case_hybrid`） | 不会：词法/向量都固定 case scope。 |
| `backend/app/retrieval/pg_qdrant_stack.py:399`（`search_document_source_hybrid`） | 不会：固定 document_source scope；该投影构建器不输出新类型。 |
| `backend/app/retrieval/vector_qdrant.py:933`（`search_document_source_semantic_remote`） | 不会：独立 collection、document_source scope 和 run 校验。 |
| `backend/app/retrieval/vector_qdrant.py:1080`（`search_distilled_semantic_remote`） | 不会：仅 current distilled version 生成的 projected_kb_doc_id，使用独立派生 collection；不是 canonical 图文字投影。 |

其他生产 Gateway 调用方均不授予该能力，因此修复后不会向调用方交付新类型：`llm/chat_tools.py:302`、`services/tool_runtime/search_skill_kb_tool.py:575`、`services/document_targeted_derivation_service.py:301`、`services/kb_service.py:1623`（兼容入口，当前无生产 caller）与 `:1890`、`services/kb_fast_answer_service.py:893`、`services/content_deployment_service.py:1565`。其经 dual-layer 的普通聊天/agent 也服从同一默认关闭；没有为这些入口新增图能力。

#### 精确 Reader、计数/索引维护及非证据用途

| 代码位置 | 会/不会与依据 |
| --- | --- |
| `backend/app/services/document_retrieval_gateway.py:3064`（`fetch_evidence`） | 会：仅当前精确 Reader 的内部入口；已有结构 hydration、文字身份检查。Reader 的其他 agent 类型白名单拒绝 figure_text，仅新 Source QA 白名单准入并标注。Open/Find/Browse 均经此入口。 |
| `backend/app/services/document_retrieval_gateway.py:1360`（`browse_canonical_children`） | 会取得 ID 再调用 fetch_evidence；交付由上述 Reader 准入，不开放其他工具。 |
| `backend/app/services/document_retrieval_gateway.py:1256`（`discover_canonical_documents_literal`） | 会扫描匹配，但仅返回 doc_id/数量，没有文字证据；后续仍需读取准入。 |
| `backend/app/services/document_retrieval_gateway.py:1963`（`_expand_parent_contexts`） | 不会：图文字以 annotation=None 生成，没有 semantic_parent_id；增加测试确认不能借正文 parent context 旁路。 |
| `backend/app/services/document_source_reading_service.py:975`（`read_bound_parent_siblings`） | 不会：只按同一父单元枚举 ID；图文字无 parent，且后续沿用精确 Reader。 |
| `backend/app/services/document_retrieval_gateway.py:3269`（`traverse_structure`） | 函数本身按顺序范围可能读到，但当前没有生产调用方（只有定义和测试）；本次不新增能力或改该未接线接口。 |
| `backend/app/services/document_table_page_safety_service.py:458`（`read_degraded_safe_text`） | 不会：只读 degraded 安全投影；其 IR 过滤和验证规则拒绝所有图（见 P2a）。 |
| `backend/app/services/skill_normalizer/dryrun_service.py:174`（`_policy_kb_scope_sql`） | 会匹配已有 evidence 的 chunk 身份，但只 EXISTS 判定文档是否政策类，不输出/新铸造证据；实际 review KB 检索已默认排除。 |
| `backend/app/services/document_distillation_skill_projection_service.py:82`（`_existing_projection_hash`） | 不会：只读 parse_run_id IS NULL 的已接受派生投影。 |
| `backend/app/services/document_distillation_lifecycle_service.py:56`（`_projection_summary`） | 不会读 canonical 图文字：派生投影/null parse 的计数和健康检查。 |
| `backend/app/services/document_distillation_lifecycle_service.py:527`（`_source_parse_context`） | 不会：仅旧 document_source scope 计数。 |
| `backend/app/services/canonical_ingest_service.py:1140`（`_verify_three_way_v3`） | 会读取新 chunk 的身份/hash，必须保留以验证 kb_chunks/FTS/Qdrant 一致；不是证据消费。其 stage/activate/rollback/_run_v3_projection_flow 仅写入、计数或核对。 |
| `backend/app/services/kb_service.py:1412`（`rebuild_remote_index`） | 会统计新 chunk 并触发 canonical ensure 重建，属于索引维护，不向模型交付原文。_fetch_no_chunk_repair_candidates/check_kb_readiness 同属计数；_replace_kb_chunk_rows 为写入。 |
| `backend/app/kb_worker.py:78`（`_execute_sync`） | canonical 委派 ingest；直接 legacy 读取要求 parse_run_id IS NULL，不会读新类型。索引 payload 同步不做证据解释。 |
| `backend/app/services/document_source_retrieval_service.py:441`（`retry_document_source_index`） | canonical 委派 ingest，旧命名空间索引重建/计数；不直接向回答交付原文。 |
| `backend/app/services/storage_cleanup_service.py:127`（`_target_chunk_count`） | 会统计相关行，清理流程仅计数/删除，没有模型证据消费。 |
| `backend/app/services/library_file_service.py:911`（`soft_delete_file`） | 不是读取证据：仅删除/生命周期维护。 |
| `backend/app/services/case_processing_inspector_service.py:541`（`_count_case_chunks`） | 不会：case scope 计数。 |
| `backend/app/services/bootstrap.py:1476`（`_ensure_seed_reference_kb`） | 不会：seed 检查/写入；_ensure_seed_ppi_reference_kb 同理。 |
| `backend/app/tools/search_chunks.py:8`（`search_chunks`） | 不会：接收本病例的内存 chunks，hybrid_search/search_semantic 不访问 canonical KB 投影。extract_patient_facts 同理。 |

`core/database_pg.py` 是 schema/迁移定义；`main.py` 只检查 retrieval stack；Qdrant 的 count/scroll/delete/upsert 是索引健康和写入维护。它们不会把新 chunk 当证据交付，不应过滤造成三处索引不一致。完整函数清单含这些维护 owner，未将“扫描到表名”等同于“进入模型来源”。

### 各项修改与原因

- **P1：** 添加无状态 SQL 谓词工具 `document_figure_text_access.py`，精确排除顶层 `unit_kind=figure_node_text`，兼容 PostgreSQL 16 的 TEXT/JSONB 及旧空/非 JSON ref。不是新进程/服务；没有全局开关、数据库迁移或模型配置改动。上表直接入口各加同一排除规则。
- **P1：** Gateway/dual-layer 默认不接纳图文字，仅新 Source QA 冻结策略传递 opt-in；包含正常和 deadline 降级返回。条款锚点、LinearRAG passage 会丢弃 source_ref，因此在它们的 SQL 入口直接排除，避免被当成正文。没有调整最终 12 条候选额度。
- **P2a：保留限制。** `document_table_page_safety_service.py:336` 的既有过滤器在 `:387` 无条件清空 figures/nodes/edges；projection 验证器的 `table_page_safety` 分支只准入 block/table（约 `:2120` 起），其他来源判 excluded membership。限制承接的是已存在的整份降级投影边界；此次解除会扩张另一个安全契约。已在图投影条件处添加原因注释，测试分别排除第 2 页/第 7 页，确认即使图所在页未被排除，降级投影仍不含图且验证通过。
- **P2b：** `graph_qa_eligible=True` 时跳过新增图文字路径，只生成原有已审核 graph node/edge。加强测试断言新旧策略已接受图节点数量一致、source_ref/evidence/search/hash 一致、没有任何 figure_node_text；未接受图仍沿用原来的独立文字绑定路径。

生产改动文件即上表 16 个 SQL owner 所在文件，加 `document_figure_text_access.py`、`document_dual_layer_rag_service.py`、`source_qa_service.py`、`document_retrieval_projection_service.py`（Gateway 已在 SQL owner 中）。测试改动为 `test_source_qa_figure_text.py`、`test_source_qa_figure_text_pg.py`，新增 `test_figure_text_consumer_boundaries.py`；另附运行脚本、结果与本报告。

### 生效范围说明（更正原描述）

`canonical_ingest_service._resolve_v3_derived_layers` 的 `chunk_policy` 和构建参数都固定启用该策略（`:674`、`:720`），`kb_service.py:1219`、`:2051` 等 canonical ensure 路径共用它。因此：

1. **合并部署后，所有新上传和重新索引文档都会采用图文字投影策略**，在存在符合绑定资格的未接受图节点且不处于 table-page 安全降级时生成图文字 chunk；整图已接受则保留旧 graph 路径。
2. **只有带新冻结策略的资料问答请求会使用这些图文字来源。** 其他正文/模型/导出/预览消费者排除它们，旧请求行为与 hash 不变。
3. **已有文档需重建投影后才生效**，仅升级代码不会自动为现有投影补 chunk。重建不要求因本功能重新解析；首批运维可另行授权仅重建本指南，但代码没有“只对本指南”的文档白名单。
4. 本次未重建任何线上投影。上线、embedding、线上数据库/索引写入仍需用户另行授权；不处理其余 15 份资料，不做全库评测。

### 实际验证结果

先导入 `backend.tests`，禁用 `.env`，仅连接本机 `pharmacy_review_test`，保留网络守卫；新 PG 测试仅临时表并回滚。命令与模块清单在两个 `run_closure_*regressions.py`；日志/JSON 如下。

| 范围 | 执行 | 通过 | failure | error | 跳过 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 图文字 + 本次消费边界（`closure-new-tests.log`） | 48 | 48 | 0 | 0 | 0 |
| 全部 Source QA（包含于下行） | 139 | 138 | 0 | 0 | 1 |
| 原 49 模块 + 新边界模块，共 50 模块（`closure-regressions.json/.log`） | 618 | 614 | 1 | 2 | 1 |
| 额外 15 个消费路径回归模块（`closure-consumers.json/.log`） | 404 | 403 | 1 | 0 | 0 |

- **原 49 模块的 3 项基线失败完全一致，没有新增失败**：SQL owner 白名单那一项，以及两个 `agent_host_frozen_target_invalid`；仍只有私有历史证据缺失那一项跳过。未改失败测试/白名单，也未跳过失败。
- 扩展消费路径回归发现另一个**已存在于 main 的失败**：`test_multi_document_context_has_an_independent_handler_and_no_feedback_gate` 仍断言历史页面代码包含 `if _document_context(session) else None`。已用 `git archive bffb2b579 backend` 的独立快照原样复现（`closure-baseline-consumer.log`）；本次没有改该 handler 或断言。此项单独披露，不冒称额外回归全绿，不在 closure-only 范围修旧页面测试。
- 50+15 个互不重叠模块合计：**1022 执行、1017 通过、4 个既有失败/错误、1 跳过；本次引入失败为 0。** 48 项定向检查是上述测试的子集，不能再相加。
- 实际 PG 回放覆盖默认 Gateway 拒绝/新 Source QA opt-in 精确 hydration、原文索引 count/page、普通聊天精确引用读取、技能摘录、条款锚点旁路；新增节点无 parent context 旁路。原 Query/Open → Reader → S 编号 → 最终重读保持通过。
- `git diff --check` 通过。CI 缺 psycopg/磁盘不足不在本次修改范围，没有修改 CI。

### 限制与交付

离线测试不证明线上完整回答质量；没有对线上投影排序做回放。扩展回归的历史页面断言失败及原 3 个基线失败仍保留。当前结论是指定 P1/P2 的收尾判定，不是自动合并、部署或 CI 全绿声明。

**本次零真实模型调用（含 embedding）、零线上数据改动；未启用思考模式，未使用禁用工具或 provider。仅追加本 PR 的代码/测试/报告，不合并、不部署。**

判定：P1/P2 全部关闭 → READY TO MERGE（限定本次 closure-only；既有测试/CI 环境问题已如实披露，合并和部署仍需另行授权）。
