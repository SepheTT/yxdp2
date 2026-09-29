# 合并分析（未提交）

结论：冲突已解决；离线复核未发现尚未修复的合并引入错误。**NOT READY（尚不能宣称两侧全量能力无退化）**：3 项既有测试错误已在病历 HEAD 独立复现，数据库/端口测试未执行，病历模型输入变化需要 Claude 确认。没有 commit、push、切换分支或启停服务。

## 目标与边界

- 基线：`de0909995`；病历 HEAD：`3148aa6a146d5d76e834f0109e83330c9cd67cd7`；MERGE_HEAD/main：`2e98557c272a26f9e40435079af13d0b8903ffdc`。
- 完成条件：保留双方授权与证据边界，解决语法/语义冲突，执行要求中的离线测试，明确不能证明的部分。对七个指定自动合并文件分别读取了 base→HEAD、base→main 完整 diff，并核对合并后的调用链。
- 未读取 `.env` 或 `~/.yxdp2/prp-phase2-gold/`；未连接数据库、调用真实模型；未使用禁用模型/provider。
- 保留原有 `MERGE-TASK.md`。仅两个冲突文件执行了定向 `git add` 以标记解决；其他本次修改未暂存。原合并带入的暂存文件保持原状。

## 冲突解决

| 位置 | 解决与理由 |
|---|---|
| `document_retrieval_gateway.search` | 先检查 `authorization_context.kind == "patient_record"`，原参数分流至 `patient_record_sourceqa_index.search`；之后完整保留 main 的 `retrieval_trace` 初始化、时限、并行召回及 hydration 逻辑。病历 adapter 自行校验会话/版本、require_index、精确 scope 和 hydrate；早返回不会绕过授权。放在通用逻辑之后会把病历覆盖时限截为 KB 的默认 3.5s/最大 8s，并混入不适用于独立 reader 的 trace，改变病历 HEAD 行为。 |
| `source_qa_service.retrieve` | 保留 main 的外层 `retrieve(..., supplement=False)` 和内层 `_retrieve`，病历分流放在外层最前面。病历拿到原 budget 对象、原 deadline、previously_read 和 progress，返回原 trace。KB 后续代码保持 main 原样：初次读取预留 1 action/4096 bytes，finally 回写实际消耗；补查使用原剩余预算。放进 `_retrieve` 会让病历也被阶段预算削减，未经授权改变已有阅读覆盖。 |
| 生成输入 | 使用 main 的 `generation_messages`，新增可选 keyword-only `answerability=None`；非 None 时在压缩前放入 payload。保留真实序列化 `input_bytes`、容量检查和发送前 checkpoint。默认 None 不改变 KB payload。 |
| lookup | 保留 `retrieval_started` 和增强模式 `trace["elapsed_seconds"]`，调用同时传 `supplement=True`。补查完成仍经过 main 的 `admit_supplement`。 |

补充修复：`admit_supplement` 同样接收并传递 `answerability`，所有容量探测使用与下次生成相同的 payload。否则预检漏算该字段，会错误接纳 source，再在正式生成时超限。

## 七个自动合并文件的三方复核

| 文件 | base→病历 | base→main | 合并结论 |
|---|---|---|---|
| `backend/app/api/v1/chat.py` | patient_record session、绑定/读写/取消与独立 SSE 入口、混合输入拒绝 | `_get_kb_parsed_text` 排除 figure_text | 改动位于不同路径。病历先进入独立入口，KB 附件全文仍受 active-version 与 figure exclusion 双重过滤；未发现互相覆盖。 |
| `backend/app/retrieval/pg_fts.py` | 新增 patient_record、精确三元组与 searchable 过滤、允许该 scope 构造 like_patterns | normalized/materialized SQL、上界裁剪、标题上下文、deadline exception | **发现并修复占位符错误，详见下节。** 三种 query 分支都复用相同 where_sql；优化后的回表由 chunk_id 主键连接，不扩大 scoped 候选集。KB/source SQL 与 main 32 组查询构造（不同 query/facet/title 组合）忽略排版空白后完全一致，参数完全一致；没有执行真实 SQL。 |
| `backend/app/services/document_dual_layer_rag_service.py` | 独立 patient_record scope，拒绝混合普通/蒸馏 KB 与 document_source；授权 kind 必须匹配 | 标题 context、figure flag、v3 排名及 trace | 病历早分支保留；main 新 flag 只转发到 KB 分支。发现共享 freeze 会升级病历 ranking，已在病历 freeze 固定 v2，避免改变降级候选选择。main 新 trace 键在病历 bundle 无值时为 None，不伪造耗时。 |
| `backend/app/services/document_source_limited_explanation_service.py` | B 方案：校验后的 review 分类，整体/就近提示，冲突段隐藏，审阅引用绑定与回放验证 | figure_text 专属模型视图、text_only/精确 hydration 检查、识别规则覆盖普通段落 | 可共存。figure_text 在投影层单独分支，不走 table binding；review 分类读取已验证的 review verdict，不按 source_type 分类，不会将图中文字当作已确认图结构。B 方案仍要求至少一段 supported，整体 conflict/unsupported 等仍否决。新增交叉测试覆盖图文字视图、partial 分类及相邻提示；真实完整 figure 发布流程仍须 DB 验证。 |
| `backend/app/services/general_task_service.py` | 文件解析/skill 文件读入口统一排除私有 source_channel | read_uploaded 的 active chunk 查询排除 figure_text | 两个限制在不同层同时保留，无条件被替换；病历文件不能借通用文件入口进入 KB，图文字仍不进入未经授权的全文读取。 |
| `frontend/src/components/chat/DocumentGroundedAnswer.tsx` | B 方案 banner、每段标注、冲突段隐藏 | v2 识别提示、v1 表格结构折叠条件 | 渲染位置互不覆盖。B 方案不再显示全量“经模型核对”的正向徽标；识别提示独立保留。相关渲染及 PartialPublication 测试通过。 |
| `frontend/src/lib/document-grounded-chat.ts` | publication_outcome/issues、partial/verdict 校验、可见 segment ID 对齐 | excerpt v10/v11、limited-explanation v12/v13 与 template v7 类型 | 联合类型和 B 方案验证分支均在，未收窄到旧 schema，也未绕过 issue/引用校验。类型检查及解析测试通过。 |

### pg_fts 的真实交叉错误与修复

因果链：病历分支使 patient_record 产生非空 like_patterns → 进入 main 新优化 SQL → `content_like_enabled` 对病历仍为 False（这是病历 HEAD 的原行为）→ SQL 的 content_floor 固定带 2 个 `%s`，参数列表却不加这 2 个参数 → 实际执行可能报参数错误，被宽泛异常分支转为空召回。

修复：把 content_floor 表达式按 `content_like_enabled` 构造。KB/document_source 保留原 GREATEST/substring floor；病历使用 `0::real`，不新增 substring 召回、不改变病历 HEAD 的 FTS/标题分值。没有简单把病历加入 content_like_enabled，以免顺手改变相关性。

安全边界：patient_record 必须恰好一个非空 `(doc_id, run_id, projection_id)`，拒绝 doc_ids/doc_run_pairs/legacy/lifecycle/run/case 等混用。SQL 始终包含 `source_scope = patient_record`、三个相等条件及 `is_searchable = TRUE`；KB 恒有 `source_scope = kb`。FTS、纯 tsquery、空 query 分支都检查到这些条件。Qdrant 独立 scope 过滤及病历 hydrate 的 scope/hash 校验保留。没有发现病历进入知识库或绕过三元组的路径；数据库实际过滤行为仍待外部测试。

### #579 嵌套时限与病历覆盖

- main `_deadline_connection` 合并嵌套代理时取最小绝对 deadline，继承取消状态，且不修改外层 budget。KB 完整保留此行为。
- 病历 `reading.retrieve` 先用 `_controlled_retrieval_kwargs` 获得 embedding 与初始时限；覆盖值随后取 `min(turn_deadline, now + override)`，传入双层检索/病历 gateway。由于病历 gateway 先分流，没有进入 KB 的最大 8s 截断。
- 病历实际读取使用新的原生 `get_conn()`，未进入 main `_retrieve` 的 guarded connection，因此此路径没有新的嵌套代理与覆盖值互相抵消。
- 覆盖值**不延长先前 embedding 的预算**；也不会给原病历的授权、FTS、hydrate 每个 SQL 自动加 statement_timeout。这是病历 HEAD 的限制，本次不悄悄加强或宣称已有 SQL 硬中断。
- Claude 决策：是否将 KB 的初始 reserve/阶段预算、嵌套 SQL deadline 和 v3 降级排名推广至病历。当前保留 HEAD 阅读预算和 v2 排名。新 freeze 同时删除仅允许 v3 的 caption_navigation 标记，并在最后重算 hash；旧冻结对象没有重写。

## #580 对病历模型输入的逐项影响

`compact_payload` 只改模型投影，未修改保存的 source、审计或 revalidate 权威对象；**它不是正文截断算法**。

| 字段/行为 | 合并后实际变化 |
|---|---|
| `text`、S 引用、标题、page_no、locator | 完整保留；重复文本不去重、不切片。手写/签名/图片占位标记在 text 中保持原样。 |
| `table_header_context` | 完整保留 `{text, citable: False}`，表头文字不截断。 |
| `system_annotations` | 保留 model_sources 原有的 `{citable: False, notice}`。原始 marker 列表/offset 本来就不直接进入该生成投影；本次没有进一步删除这些已有模型说明。 |
| `reading_status`、table/section/reading-group 的语义字段 | 保留状态、上下文、成员位置与引用；递归移除其中的内部身份/版本字段。病历目前没有通用 reading-group 时不产生该变化。 |
| `document_id`、`document_version` | 从生成模型投影删除。递归规则还删除任意 `_id/_ids/_hash/_sha256` 后缀、schema_version/contract_version/review_receipts；`unit_ref`、citation、locator 保留。 |
| `evidence_recognition` | method、scan_origin、human_review、issue_codes 等语义值保留；scope 与内部字段删除，非空 empty_cell_ids 转为数量，加入或保留 notice。病历现行 `{method, scan_origin}` 将多出默认 notice。 |
| `recognition_policy` | main 的通用 model view 现在对携带 recognition 的普通段落也附规则，包含病历。压缩后逐 source 规则移除，若 system 没有完全相同规则则顶层保留一次。与 HEAD 的 system/payload **不字节相同**。 |
| reading_scope | 同样递归删除内部身份字段，病历 delivered_chunk_ids/omitted_chunk_ids 不再逐项给生成模型；complete、unread_pages、fallback_pages 和文字说明仍在。完整列表仍在审计 trace。 |
| answerability | 新可选参数原样保留，不受 source 压缩影响；容量测量包含它。 |
| 补查输入 | main 新策略按整条 source 的最长前缀接纳，不截断单条证据。仍超限时可只从模型投影省略最后补查 reading_scope/feedback，审计保留省略原因与原反馈；再超限则抛 `source_qa_input_capacity_exceeded`。 |
| 增强 review/recheck/revision | 原增强流程仍调用未压缩 `model_sources`，没有被本次改为 #580 投影；其身份信息可能多于生成阶段。现有增强容量检查仍在。 |

容量结论：UTF-8 长度按最终 messages 序列化计算，发送前拒绝超限；新增回归证明表头/标记和 answerability 不丢失、补查不会因漏算 answerability 放入过量 sources。**不能保证任意病历永远不触发超限**：大表、answerability、识别说明可能使首轮超限，main 没有首轮整条 source 退让；增强 review/revision 的旧视图也可能比生成输入大。未使用真实病历/模型验证容量分布，不扩大上限、不截断医学证据。这是交给 Claude 的输入兼容性决定，不作为已消除风险。

另外，新 freeze 继承 main 的 answer-fidelity v2、识别提示及 citation-range 归一化；病历具体任务的模型行为不能用离线构造测试代替真实验证。未给历史 frozen 对象迁移这些标记。

## 潜在退化与处置

### 知识库侧

- 已修复/保持：无病历误路由；main 的阶段预算、retrieval_trace、supplement 标记、压缩与容量策略保留；32 组 SQL/参数对照一致。
- B 方案会按病历分支已有意图影响共享 limited explanation 的发布策略，这是保留双方功能的合并结果；不是 main 原先“所有段都 supported”的原样行为。整体 veto、引用验证与未核实标注保留。
- 未决：PG 真正执行、嵌套 statement_timeout、figure consumer/发布与既有资料问答真实运行尚未验证；不能宣称全量无退化。

### 病历侧

- 已修复：patient SQL 少参数；answerability 丢失及容量预检漏算；retrieve 被误套 KB 初始 reserve 的风险；共享 freeze 无意升级排名至 v3。
- 已同步测试：`test_patient_record_sourceqa_trial` 的 system 预期增加 main 新 recognition 参数；两路输入一致性、引用与调用次数断言保留。
- Claude 决定：是否接受上述 #580/识别提示/引用格式对新病历轮次的模型可见变化；是否另行采用阶段 reserve/v3/SQL 时限。当前没有推广这些检索策略。
- 既有问题（非合并新增，未修）：下列三项在未合并的 `3148aa6a1` 导出副本上同样失败，均为旧 mock 对 `SELECT frozen_target_json FROM agent_host_runs ... FOR UPDATE` 返回 binding，触发 `agent_host_frozen_target_invalid`：
  - `test_selected_copy_title.BuilderAndFrozenTests.test_real_host_freeze_uses_resolved_scope_not_file_display_names`
  - `test_source_continuation_freeze.ContinuationFreezeTests.test_server_accept_host_hash_and_tool_consume`
  - `test_source_read_lifecycle.ConsumptionTests.test_actual_accept_and_host_share_lifecycle_both_conditions`
  独立 HEAD 基线分别运行 24 + 9 项，复现 2 + 1 个相同错误。没有借此修改 Host 产品逻辑或放宽校验。

## 测试方式与统计

使用指定 Python venv 和 `python -m unittest backend.tests... -v`；`PYTHONPYCACHEPREFIX=/tmp/pycache-mergecheck`。为满足禁止读 env/联网/启服务，PYTHONPATH 在 backend 前加 `/tmp/mergecheck-guard` 的 sitecustomize，设置 YXDP2_TEST_MODE、LLM_MOCK_MODE、跳过默认服务 bootstrap，并拦截 socket/进程/私密文件和 psycopg/pool 连接。guard 没有加载模型或更改生产配置。

部分独立测试导入 `scripts` 内的同级模块，首次出现 ModuleNotFoundError；在 PYTHONPATH 追加本 worktree/scripts 后通过，生产文件未因此修改。数据库类/方法按守卫跳过；Host API 一个测试会吞掉连接错误后返回 503 而非预期 422，已明确按 DB 依赖跳过该方法，不把 503 算成产品回归或通过。

- 要求清单去重后 **142 个后端模块**（main 修改的 27 个测试模块全部覆盖；病历命名模块 57 个；fix3 清单 63 个，三组有交集）。主清单最终 `Ran 1777`：**1637 通过、137 方法跳过、3 错误**；另有 **17 个 setUpClass 跳过事件**，这些类中的方法不计入 Ran。
- 新增合并回归模块 **7/7 通过**。合计 **143 个模块，Ran 1784：1644 通过、137 方法跳过、3 既有错误**，另计上述 17 个类级跳过。
- 专用 `offline_tests.py` 显式执行病历 trial + isolation：**28/28 通过**，属于重复验证，不再加进上述去重统计。
- main SQL/参数对照：**32/32 通过**，是 SQL 构造对照，不是 PostgreSQL 查询等价实跑。
- 前端相关 **29 个测试文件全部退出码 0**（含 main 两个改动测试、病历 UI、资料问答与 PartialPublication）；测试文件使用不同统计格式，未伪造统一断言总数。`tsc --noEmit --incremental false` 通过。使用主 checkout 现有依赖，未安装包；临时 node_modules 链接已移除。
- `git diff --check` 通过；`git ls-files -u` 为空；HEAD/MERGE_HEAD 未改变。
- 原始日志、清单、守卫和重跑记录：`/tmp/mergecheck-results/`、`/tmp/mergecheck-guard/sitecustomize.py`；三方 diff：`/tmp/merge-patient.diff`、`/tmp/merge-main.diff`；独立 HEAD 基线：`/tmp/mergecheck-head-baseline/`。这些是本机临时证据，报告不依赖它们来说明失败结论。

### 后端逐模块最终结果

“跳过”包含方法与类级事件；类级跳过不计入 Ran。各组标签 M=main、P=病历、F=fix3。日志中的首次环境/导入错误已保留，下面使用修正离线 runner 后的最终结果。

| 模块 | 组 | Ran | 通过 | 跳过事件（类级） | 错误 |
|---|---|---:|---:|---:|---:|
| `integration.test_agent_runtime_phase6_pg` | F | 56 | 0 | 56（0） | 0 |
| `integration.test_figure_text_consumer_boundaries` | M | 24 | 1 | 23（0） | 0 |
| `integration.test_source_qa_figure_text_pg` | M | 8 | 0 | 8（0） | 0 |
| `unit.test_agent_capability_composable_finalization` | F | 6 | 6 | 0（0） | 0 |
| `unit.test_agent_composable_completion_loop` | F | 20 | 20 | 0（0） | 0 |
| `unit.test_agent_composable_qfo_integration` | F | 27 | 27 | 0（0） | 0 |
| `unit.test_agent_controlled_excerpt_native_service` | F | 40 | 40 | 0（0） | 0 |
| `unit.test_agent_default_policy` | F | 9 | 9 | 0（0） | 0 |
| `unit.test_agent_input_measurement` | F | 11 | 10 | 1（0） | 0 |
| `unit.test_agent_model_gateway` | F | 11 | 11 | 0（0） | 0 |
| `unit.test_agent_runtime_chat_activity_service` | F | 14 | 14 | 0（0） | 0 |
| `unit.test_agent_runtime_phase6_host_policy` | F | 7 | 6 | 1（0） | 0 |
| `unit.test_canonical_ingest_v3` | M | 27 | 27 | 0（0） | 0 |
| `unit.test_chat_answer_support_boundary` | F | 12 | 12 | 0（0） | 0 |
| `unit.test_chat_delivery_fix` | F | 8 | 8 | 0（0） | 0 |
| `unit.test_chat_evidence_display_service` | F | 15 | 15 | 0（0） | 0 |
| `unit.test_chat_model_reference` | F | 7 | 7 | 0（0） | 0 |
| `unit.test_chat_model_reference_pg` | F | 4 | 0 | 4（0） | 0 |
| `unit.test_chat_rank_fusion` | F | 5 | 5 | 0（0） | 0 |
| `unit.test_chat_release_candidate` | F | 6 | 6 | 0（0） | 0 |
| `unit.test_chat_review_conversation_input` | F | 8 | 8 | 0（0） | 0 |
| `unit.test_chat_review_delta_recovery` | F | 7 | 7 | 0（0） | 0 |
| `unit.test_chat_review_recovery` | F | 10 | 10 | 0（0） | 0 |
| `unit.test_chat_review_revision_binding` | F | 4 | 4 | 0（0） | 0 |
| `unit.test_composable_candidate_capacity` | F | 4 | 4 | 0（0） | 0 |
| `unit.test_composable_candidate_reference_protocol` | F | 8 | 8 | 0（0） | 0 |
| `unit.test_composable_delivery_boundary` | F | 39 | 39 | 0（0） | 0 |
| `unit.test_composable_parent_boundary` | F | 17 | 17 | 0（0） | 0 |
| `unit.test_composable_review_citation_recovery` | F | 18 | 18 | 0（0） | 0 |
| `unit.test_composable_review_fix_scope` | F | 13 | 13 | 0（0） | 0 |
| `unit.test_composable_terminal_delivery` | F | 10 | 10 | 0（0） | 0 |
| `unit.test_composable_tool_execution_failure` | F | 9 | 9 | 0（0） | 0 |
| `unit.test_controlled_table_routing` | F | 7 | 7 | 0（0） | 0 |
| `unit.test_default_agent_e_real_scoring` | F | 19 | 19 | 0（0） | 0 |
| `unit.test_document_composable_chat` | F | 9 | 9 | 0（0） | 0 |
| `unit.test_document_composable_closeout` | F | 5 | 5 | 0（0） | 0 |
| `unit.test_document_evidence_presentation` | F | 10 | 10 | 0（0） | 0 |
| `unit.test_document_evidence_recognition` | F | 16 | 16 | 0（0） | 0 |
| `unit.test_document_find_navigation` | F | 13 | 13 | 0（0） | 0 |
| `unit.test_document_keyword_discovery` | F | 14 | 11 | 3（0） | 0 |
| `unit.test_document_parse_orchestrator_service` | M | 47 | 47 | 0（0） | 0 |
| `unit.test_document_partial_ingest` | M | 11 | 11 | 0（0） | 0 |
| `unit.test_document_reading_groups` | F | 21 | 21 | 0（0） | 0 |
| `unit.test_document_retrieval_gateway` | MF | 87 | 86 | 1（0） | 0 |
| `unit.test_document_source_anchored_reading` | F | 17 | 17 | 0（0） | 0 |
| `unit.test_document_source_json_review` | F | 16 | 16 | 0（0） | 0 |
| `unit.test_document_source_limited_explanation_service` | F | 25 | 25 | 0（0） | 0 |
| `unit.test_document_source_relation_guard` | F | 4 | 4 | 0（0） | 0 |
| `unit.test_document_source_retrieval_service` | M | 33 | 19 | 14（0） | 0 |
| `unit.test_document_table_result` | F | 6 | 6 | 0（0） | 0 |
| `unit.test_evidence_model_view` | F | 12 | 12 | 0（0） | 0 |
| `unit.test_host_bound_review_decisions` | F | 11 | 11 | 0（0） | 0 |
| `unit.test_host_owned_notice` | F | 6 | 6 | 0（0） | 0 |
| `unit.test_library_document_chat_service` | F | 17 | 17 | 0（0） | 0 |
| `unit.test_limited_explanation_review_pair_contract` | F | 2 | 2 | 0（0） | 0 |
| `unit.test_mineru_content_admission` | M | 12 | 12 | 0（0） | 0 |
| `unit.test_partial_publication` | F | 13 | 13 | 0（0） | 0 |
| `unit.test_partial_publication_fix1` | F | 3 | 3 | 0（0） | 0 |
| `unit.test_patient_record_api` | P | 0 | 0 | 1（1） | 0 |
| `unit.test_patient_record_audit` | P | 0 | 0 | 1（1） | 0 |
| `unit.test_patient_record_coverage` | P | 8 | 8 | 0（0） | 0 |
| `unit.test_patient_record_document_ownership` | P | 9 | 0 | 9（0） | 0 |
| `unit.test_patient_record_facts` | P | 31 | 31 | 0（0） | 0 |
| `unit.test_patient_record_facts_fix1` | P | 10 | 10 | 0（0） | 0 |
| `unit.test_patient_record_facts_fix10` | P | 11 | 11 | 0（0） | 0 |
| `unit.test_patient_record_facts_fix11` | P | 24 | 24 | 0（0） | 0 |
| `unit.test_patient_record_facts_fix12` | P | 13 | 13 | 0（0） | 0 |
| `unit.test_patient_record_facts_fix13` | P | 5 | 5 | 0（0） | 0 |
| `unit.test_patient_record_facts_fix2` | P | 13 | 13 | 0（0） | 0 |
| `unit.test_patient_record_facts_fix3` | P | 8 | 8 | 0（0） | 0 |
| `unit.test_patient_record_facts_fix4` | P | 16 | 16 | 0（0） | 0 |
| `unit.test_patient_record_facts_fix5` | P | 5 | 5 | 0（0） | 0 |
| `unit.test_patient_record_facts_fix6` | P | 6 | 6 | 0（0） | 0 |
| `unit.test_patient_record_facts_fix7` | P | 15 | 15 | 0（0） | 0 |
| `unit.test_patient_record_facts_fix8` | P | 12 | 12 | 1（1） | 0 |
| `unit.test_patient_record_facts_fix9` | P | 11 | 11 | 0（0） | 0 |
| `unit.test_patient_record_facts_replay` | P | 6 | 6 | 0（0） | 0 |
| `unit.test_patient_record_facts_speed` | P | 6 | 6 | 1（1） | 0 |
| `unit.test_patient_record_facts_storage` | P | 0 | 0 | 6（6） | 0 |
| `unit.test_patient_record_identity` | P | 8 | 8 | 2（2） | 0 |
| `unit.test_patient_record_identity_fixb` | P | 9 | 9 | 0（0） | 0 |
| `unit.test_patient_record_inline_images` | P | 11 | 11 | 0（0） | 0 |
| `unit.test_patient_record_m5a` | P | 0 | 0 | 1（1） | 0 |
| `unit.test_patient_record_models` | P | 7 | 7 | 0（0） | 0 |
| `unit.test_patient_record_p2m1` | P | 29 | 29 | 0（0） | 0 |
| `unit.test_patient_record_p2m1_pg` | P | 0 | 0 | 1（1） | 0 |
| `unit.test_patient_record_p2m2` | P | 29 | 29 | 0（0） | 0 |
| `unit.test_patient_record_p2m2_fix1` | P | 16 | 16 | 0（0） | 0 |
| `unit.test_patient_record_p2m2_fix2` | P | 18 | 18 | 0（0） | 0 |
| `unit.test_patient_record_p2m2_fix3` | P | 22 | 22 | 0（0） | 0 |
| `unit.test_patient_record_p2m2_fix4` | P | 10 | 10 | 0（0） | 0 |
| `unit.test_patient_record_p2m2_pg` | P | 0 | 0 | 1（1） | 0 |
| `unit.test_patient_record_pages` | P | 23 | 22 | 1（0） | 0 |
| `unit.test_patient_record_processing` | P | 0 | 0 | 1（1） | 0 |
| `unit.test_patient_record_qa_comparison` | P | 11 | 11 | 0（0） | 0 |
| `unit.test_patient_record_reading` | P | 12 | 12 | 0（0） | 0 |
| `unit.test_patient_record_scan_hint` | P | 9 | 9 | 0（0） | 0 |
| `unit.test_patient_record_search_table` | P | 4 | 4 | 0（0） | 0 |
| `unit.test_patient_record_sourceqa_answerability_policy` | P | 4 | 4 | 0（0） | 0 |
| `unit.test_patient_record_sourceqa_degrade` | P | 11 | 11 | 0（0） | 0 |
| `unit.test_patient_record_sourceqa_degrade_fix1` | P | 7 | 7 | 0（0） | 0 |
| `unit.test_patient_record_sourceqa_enhanced` | P | 6 | 6 | 0（0） | 0 |
| `unit.test_patient_record_sourceqa_enhanced_fix1` | P | 6 | 6 | 0（0） | 0 |
| `unit.test_patient_record_sourceqa_enhanced_fix2` | PF | 3 | 3 | 0（0） | 0 |
| `unit.test_patient_record_sourceqa_enhanced_fix3` | PF | 3 | 3 | 0（0） | 0 |
| `unit.test_patient_record_sourceqa_enhanced_fix4` | P | 5 | 5 | 0（0） | 0 |
| `unit.test_patient_record_sourceqa_enhanced_fix5` | P | 11 | 11 | 0（0） | 0 |
| `unit.test_patient_record_sourceqa_enhanced_runtime` | PF | 12 | 12 | 0（0） | 0 |
| `unit.test_patient_record_sourceqa_fix2` | P | 11 | 11 | 0（0） | 0 |
| `unit.test_patient_record_sourceqa_isolation` | P | 6 | 6 | 0（0） | 0 |
| `unit.test_patient_record_sourceqa_trial` | PF | 22 | 22 | 0（0） | 0 |
| `unit.test_patient_record_structure` | P | 10 | 10 | 0（0） | 0 |
| `unit.test_patient_record_structure_fix1` | P | 12 | 12 | 0（0） | 0 |
| `unit.test_patient_record_structure_fix2` | P | 4 | 4 | 0（0） | 0 |
| `unit.test_patient_record_structure_storage` | P | 0 | 0 | 1（1） | 0 |
| `unit.test_retrieval_gates` | M | 38 | 38 | 0（0） | 0 |
| `unit.test_review_segment_span_schema` | F | 5 | 5 | 0（0） | 0 |
| `unit.test_revision_failure_display` | F | 8 | 8 | 0（0） | 0 |
| `unit.test_selected_copy_title` | F | 20 | 19 | 0（0） | 1 |
| `unit.test_source_continuation_freeze` | F | 4 | 3 | 0（0） | 1 |
| `unit.test_source_qa_admission_relevance` | M | 5 | 5 | 0（0） | 0 |
| `unit.test_source_qa_caption_navigation` | M | 11 | 11 | 0（0） | 0 |
| `unit.test_source_qa_citation_ranges` | M | 6 | 6 | 0（0） | 0 |
| `unit.test_source_qa_common_reserves` | M | 8 | 8 | 0（0） | 0 |
| `unit.test_source_qa_contract` | F | 18 | 18 | 0（0） | 0 |
| `unit.test_source_qa_evidence_boundary` | M | 10 | 9 | 1（0） | 0 |
| `unit.test_source_qa_figure_text` | M | 16 | 16 | 0（0） | 0 |
| `unit.test_source_qa_figure_text_real_ir` | M | 2 | 2 | 0（0） | 0 |
| `unit.test_source_qa_following_context` | M | 6 | 6 | 0（0） | 0 |
| `unit.test_source_qa_lexical_deadline` | M | 20 | 7 | 13（0） | 0 |
| `unit.test_source_qa_model_view` | M | 4 | 4 | 0（0） | 0 |
| `unit.test_source_qa_parallel_retrieval` | M | 18 | 17 | 1（0） | 0 |
| `unit.test_source_qa_parent_siblings` | M | 10 | 10 | 0（0） | 0 |
| `unit.test_source_qa_retrieval` | M | 8 | 8 | 0（0） | 0 |
| `unit.test_source_qa_selection_budget` | M | 8 | 8 | 0（0） | 0 |
| `unit.test_source_qa_structure` | M | 5 | 5 | 0（0） | 0 |
| `unit.test_source_qa_supplement_input_capacity` | M | 8 | 8 | 0（0） | 0 |
| `unit.test_source_qa_title_context` | M | 4 | 4 | 0（0） | 0 |
| `unit.test_source_read_lifecycle` | F | 9 | 8 | 0（0） | 1 |
| `unit.test_source_recognition_admission` | M | 5 | 5 | 0（0） | 0 |
| `unit.test_ten_drug_frozen_review_ab` | F | 5 | 4 | 1（0） | 0 |
| `unit.test_unified_chat_artifacts` | F | 56 | 56 | 0（0） | 0 |
| `unit.test_source_qa_patient_merge` | 新增 | 7 | 7 | 0 | 0 |

### 跳过项原因

- `integration.test_agent_runtime_phase6_pg`：56 项 'PostgreSQL is required'。
- `integration.test_figure_text_consumer_boundaries`：23 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `integration.test_source_qa_figure_text_pg`：8 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_agent_input_measurement`：1 项 'mergecheck offline: database/network/port prohibited'。
- `unit.test_agent_runtime_phase6_host_policy`：1 项 'mergecheck: endpoint validates finalizer after DB access; PostgreSQL required'。
- `unit.test_chat_model_reference_pg`：4 项 'opt-in temp-table PostgreSQL tests'。
- `unit.test_document_keyword_discovery`：3 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_document_retrieval_gateway`：1 项 'local PostgreSQL unavailable: mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_document_source_retrieval_service`：14 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_patient_record_api`：1 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_patient_record_audit`：1 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_patient_record_document_ownership`：9 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_patient_record_facts_fix8`：1 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_patient_record_facts_speed`：1 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_patient_record_facts_storage`：6 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_patient_record_identity`：2 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_patient_record_m5a`：1 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_patient_record_p2m1_pg`：1 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_patient_record_p2m2_pg`：1 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_patient_record_pages`：1 项 'mergecheck offline: subprocess prohibited'。
- `unit.test_patient_record_processing`：1 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_patient_record_structure_storage`：1 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_source_qa_evidence_boundary`：1 项 'private historical evidence remains outside source repository'。
- `unit.test_source_qa_lexical_deadline`：13 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_source_qa_parallel_retrieval`：1 项 'mergecheck offline: PostgreSQL required; connection prohibited'。
- `unit.test_ten_drug_frozen_review_ab`：1 项 'compile Node projection and set NODE_REVIEW_PROJECTOR'。

数据库相关跳过覆盖 patient API/存储/绑定、figure_text PG/consumer、词法真实执行与嵌套 deadline 等；这批项目需要 Claude 在获授权的测试数据库与端口环境重跑。私有历史证据和 opt-in golden/live 测试继续跳过，不能用真实模型或私有目录补齐本次离线证据。

### 前端文件清单（全部通过）

- `frontend/src/components/chat/DocumentGroundedAnswer.test.tsx`
- `frontend/src/components/chat/PatientRecordAnswer.dom.test.tsx`
- `frontend/src/components/chat/PatientRecordAnswer.test.tsx`
- `frontend/src/components/chat/PatientRecordChat.test.tsx`
- `frontend/src/components/chat/PatientRecordMessage.test.tsx`
- `frontend/src/components/chat/PatientRecordPicker.dom.test.tsx`
- `frontend/src/components/chat/SourceQaProgress.dom.test.tsx`
- `frontend/src/components/chat/SourceQaSources.dom.test.tsx`
- `frontend/src/components/chat/source-qa-first-turn.test.ts`
- `frontend/src/components/patient-records/InlineImageText.test.tsx`
- `frontend/src/components/patient-records/PatientRecordDetailPage.dom.test.tsx`
- `frontend/src/components/patient-records/PatientRecordM5BPage.dom.test.tsx`
- `frontend/src/components/patient-records/PatientRecordUploadPage.dom.test.tsx`
- `frontend/src/components/patient-records/RecordFacts.dom.test.tsx`
- `frontend/src/components/patient-records/RecordMergeDialog.dom.test.tsx`
- `frontend/src/components/patient-records/RecordProgress.dom.test.tsx`
- `frontend/src/components/patient-records/RecordReader.dom.test.tsx`
- `frontend/src/components/patient-records/RecordStatusBanner.dom.test.tsx`
- `frontend/src/components/patient-records/RecordTableViewer.dom.test.tsx`
- `frontend/src/components/patient-records/RecordTranscript.dom.test.tsx`
- `frontend/src/components/patient-records/RecordVersionPanel.dom.test.tsx`
- `frontend/src/components/patient-records/RecordWorkspace.dom.test.tsx`
- `frontend/src/lib/document-availability.test.ts`
- `frontend/src/lib/document-grounded-chat.test.ts`
- `frontend/src/lib/evidence-recognition.test.ts`
- `frontend/src/lib/patient-record-qa-stream.test.ts`
- `frontend/src/lib/patient-record-reading.test.ts`
- `frontend/src/lib/patient-records.test.ts`
- `frontend/src/components/chat/PartialPublication.test.tsx`

## Now / Later / Not needed

- **Now：已完成**冲突解决、SQL 参数修复、病历 v2/原读取预算保持、answerability 全输入计量、七文件语义复核和离线清单。报告与额外修复文件尚未提交。
- **Later：Claude 决定并验证**数据库/端口项目、三个既有 mock 失败、病历新模型输入策略是否接受；若希望采用病历 v3/阶段预算，须按病历覆盖与延迟验证后单独改动。
- **Not needed：本次不做**模型/基础设施/部署调整、真实模型评测、全局检索重构、启停服务、提交或推送。

最终判定：**NOT READY（全量无退化尚未获证）；冲突解决与本次离线合并检查已完成。**

## 2026-09-29 后续改动：增强模型投影与真实夹具查找

目标：增强核验、重核验和修订与生成使用同一 #580 模型视图；真实病历夹具由 Claude 移出仓库后，离线测试按缺失条件明确跳过。未更改原合并判定中的数据库、真实模型和服务边界。

- `source_qa_service.compact_model_payload` 统一调用原有 `compact_payload`；生成与增强阶段共用它。增强核验先为每条完整服务端 source 标注 `candidate_cited` 或 `read_context`，再压缩发给模型，`evidence_hash` 对发送的 evidence 计算；`_validated_review(..., workset_refs=set(sources))`、`_review_sources` 与修订后的 `parse_answer(..., sources)` 仍使用原完整 sources。修订模型输入同样压缩。引用、标题、页码、原文、表头、手写标记均由原投影保留。
- Q11 同规模 12 条大 source 构造回归先红后绿：核验与重核验的 source 视图逐项等于生成视图，修订相同；核验/修订完整消息均不大于带相应阅读记录和可回答性结果的生成消息，未投影核验输入超过 96 KB 上限。该比较是构造输入字节数，不是实际 token 分布或远端质量测量。
- `tests.support.patient_record_real_fixture.resolve_real_fixture` 逐路径先查仓库 `backend/tests/fixtures`，再查 `PRP_REAL_FIXTURES_DIR`（默认 `~/.yxdp2/prp-repo-archive/fixtures`）；两处缺失时调用 `unittest.TestCase.skipTest`，理由含“真实病历夹具不在仓库内”。测试专用 `PRP_REPO_FIXTURES_DIR` 可临时屏蔽仓库路径；未移动任何文件。模块级 JSON 改为延迟读取，使缺失发生在测试执行时；M4 replay 中被生产流程吞异常的两个回调测试先显式查找，保证真正跳过。
- 直接受影响测试模块：`test_patient_record_facts_fix2/fix10/fix12/fix13/replay`、`test_patient_record_p2m2_fix1/fix2/fix3`、`test_patient_record_sourceqa_fix2`，以及经共享 `eval_pages` loader 的 `test_patient_record_facts_fix4/fix5/fix6/fix7/fix8/fix9`。间接导入已复核：`test_patient_record_facts_fix1/storage/speed`。历史 M4 重放、窗口审计、覆盖率校准和 scan-hint 工具的读取点也改为同一解析函数；写出夹具的历史脚本未改。

本次离线验证（统一使用 `/tmp/mergecheck-guard`，不连 DB/网络、不读 `.env` 或私有 gold）：

| 运行 | 统计 |
|---|---|
| 增强模式及上轮主要 Source QA/检索/limited explanation 模块 | Ran 276，260 通过、16 跳过、0 失败 |
| 最终投影聚焦回归（修订测试更新后） | Ran 19，19 通过 |
| `p2-sourceqa-trial/offline_tests.py` | Ran 28，28 通过 |
| 15 个直接受影响模块，仓库夹具存在 | Ran 180，179 通过、1 跳过 |
| 同 15 模块，`PRP_REPO_FIXTURES_DIR` 与 `PRP_REAL_FIXTURES_DIR` 均指向不存在目录 | Ran 180，88 通过、92 跳过、0 失败；无缺文件错误 |
| 3 个间接导入模块，各在仓库存在/两处缺失条件运行 | 每组 Ran 16，9 通过、7 原有 DB 跳过 |
| 仓库路径禁用、外部路径指向现有夹具目录（验证回退） | Ran 20，20 通过 |

上述运行有重复模块，统计不相加。未调用真实模型、未连接数据库、未启停服务、未提交、未推送或切换分支；既有三个 Host mock 失败与数据库相关跳过仍按前文记录，未纳入此次修复。
