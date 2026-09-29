# 病历 Source QA 试验设计（先于实现，2026-09-28）

基线：`ce0964d0a`，分支 `feat/patient-record-center-phase1`。目标是同一批固定版本、30 题各两次比较，不在本次决定替换六步链路。完成条件：默认关闭、可显式索引五个版本、病历独立授权、共用 Source QA 检索排序与生成/引用逻辑、正文和逐条原文可持久化展示，离线隔离/安全/KB 回归通过，交付真实运行步骤。真实效果与 PG/Qdrant 集成验收留给 Claude，本文不把离线测试当作真实验收。

## 已观察到的因果链与复用边界

六步问答通过 `patient_record_qa_store.py:221` 创建 `QAService`，已有权限、取消和短事务持久化值得保留。当前资料问答在 `chat.py:4619` 分成 source_qa 和 enhanced 两条入口；本次明确选 **source_qa/v2**，不是把 enhanced 全部移植。`source_qa_service.py:215` 检索并读取，`:371` 签发 S 编号，`:390` 构造模型证据，`:580` 执行最多三次生成/补查/格式纠正，`:515` 终态重新校验来源。它实际只调用 `default_agent_turn_v1`（`:620`）；不调用 `document_rag_answerability`、`document_model_general_answer`。因此不修改这两个全局路由。

Now：独立范围/权限适配、复用原循环、安全发布、试验记录。Later：真实效果比较后决定叙述与结构化清单分流。Not needed：第三层事实重整、pi、替换旧流程、部署、全局模型路由修改。

## 1. 一次就诊一个版本的索引与隔离

- 不把病历注册为 KB 文档，不使用 `ordinary_kb_doc_ids`。新增 `patient_record_doc_ids` 输入、`AuthorizationContext(kind='patient_record')` 和 `source_scope='patient_record'`；共用 PG `retrieval_chunks` 和已配置的开发 Qdrant collection。现有 FTS 与向量入口都先按 `source_scope` 过滤（`pg_fts.py:456`、`vector_qdrant.py:709`）；KB、case、document_source 不与这个新值相交。无范围的 patient_record 请求也必须拒绝，不能变成全局查询。
- 索引从 `patient_record_access.page_content` 的 hash 核验页面读取第二层物理单元（`patient_record_access.py:64`），不读第三层 facts。索引身份包含 document、parse run、version、版本 revision 与页面 manifest 的投影摘要；chunk ID 同时含该投影和 unit ID。新建小型索引登记表，只有 PG 和 Qdrant 都写完才标 ready。失败/过期向量不能通过当前登记及原文 hydration，重复索引同一内容幂等。
- FTS/Qdrant 必须同时具备唯一 document/run/projection，召回结果再次按当前授权身份、原文 hash 校验；候选文本不直接当证据。复用 `pg_qdrant_stack._merge_hybrid_hits`（`:37`）和 `document_dual_layer_rag_service.retrieve_dual_layer_candidates`（`:796`）的重排、降级与 `source_qa_retrieval_policy` 的对象准入。
- 作废：每次检索、阅读、付费调用前及终态重新走 active 版本授权，立即拒绝；不依赖跨存储删除成功。合并：沿用 `patient_record_chat.binding` 的合并族校验（`:25`），不扩大到全族内容。新版本上传不切换旧会话，旧 active 版本继续绑定原版本；新会话显式绑定新版本并单独索引。重解析/页面改变/版本 revision 改变使旧投影失效，须重建。过期物理索引可后续清理，本次不新增后台清理服务。

## 2. 权限

患者授权分支在通用 gateway 调 KB ACL 前分流；从数据库重读 active user（含 access_profile），再调用病历 `start_context`/`binding`。`patient_record_access.py:17` 限制角色/profile，`:22` 按上传者或管理员读取版本；会话仍必须本人拥有（`patient_record_chat.py:13`），并绑定完全相同的 encounter/version/revision/run。禁止借用 KB membership、admin_diagnostic 或无会话全局范围。

## 3. 阅读

`document_source_reading_service.py:49` 的 ReadingBudget、Source QA 的对象准入、签发编号、模型证据视图可以复用；其 canonical scope（`:113`）、projection chunks、table row identity 与目前病历 `document_content_units` 不同，不能直接调用 canonical Open。

适配层按 page_content 的物理单元读取，保持一个 S 对应一个完整原文单元；支持指定页、同页相邻单元，以及第二层文书结构内的父级范围（可用时），全部受同样 24KB/3 次读取预算约束。表格读取完整的原有 table_text，禁止伪造 canonical table_row：当前病历表结构含 OCR 尚未对齐情况（`patient_record_reading.py:119`），作为文本表回答，明确不支持资料问答的精确列筛选 `kind=table`；自然语言表格作答及补查保留。扫描与文字层不拼成伪原文。

## 4. 作答与引用安全

抽取现有 Source QA worker 的执行体为共用函数，KB worker仍用原持久化函数，病历用现有 QA run/store；原 prompt（`source_qa_contract.py:215`）、parse_answer（`:99`）、名称核对（`:160`）、S 编号与最多一次补查直接共用。

病历终态增加确定性发布门：引用只能从已读 S 映射产生；再读取同版原文，hash 和逐字内容必须一致。否定/疑似/计划沿用 `patient_record_fact_assertions.py:10` 的 marker 词典，按引用语句检查限定语丢失，失败阻止发布而不悄悄修正文案。此规则偏保守、不是独立语义审核；不声称保证所有自由改写都正确。检索缺失只进入 gaps，不作为事实句；引用中的直接引号摘录必须逐字出现。正文事实与原文引用分别展示，出处不由模型生成。扫描/手写提示来自 `patient_record_scan_hint.py:6` 的原文 provenance。

## 5. 固定模型

共用执行体允许调用方传入 target resolver。病历 resolver仅查询唯一 enabled 的 `qwen3.8-27b` registry/provider，并构造审计目标、关闭 thinking、exact_route，缺失/多义/禁用即失败；不写任何 task routing，不读 comparison 开关。任务审计名为病历专用 `patient_record_source_qa_v1`，执行原 `default_agent_turn_v1` 的 Source QA prompt。调用前复用病历 transmission policy。embedding/reranker是原检索组件，不是生成模型任务，但仍须通过病历传输策略；并记录降级。MiniMax 模型/endpoint仍由现有 forbidden_models 和 target 的最后一道 gate 校验（`registry_runtime.py:198`）。

## 6. 入口、持久化、展示与评分

`PATIENT_RECORD_QA_ENGINE` 缺省/`six_step` 继续现状，`source_qa` 接试验，未知值报错。accept 时冻结 engine 与 qwen 模型，恢复/重试不因环境变化换链路。仍写 `patient_record_qa_runs` 和已有 chat 消息（`patient_record_qa_store.py:31`, `:133`），保留权限、幂等、取消、到期不重跑。

结果新增 `engine, answer_body, citations`（S 编号、page_no、excerpt、unit/version、source_ref、扫描提示）与 traces；UI在现有 `PatientRecordAnswer.tsx:3` 展示正文、逐条原文和看原页。source_ref写入既有 returned_sources，打开原页继续鉴权。评分仅对每条正文关联其自身引用，不能把整包检索证据当回答、不能把不同 S 的文字拼成命中；旧 facts 格式保留。run-dev6 加 all 与 EXPECT_ENGINE 防止跑错链路；索引/真实调用仅交给 Claude。

## 7. 范围与验证

不删除六步，不接 pi，不部署，不改第三层事实。先写隔离测试源码并运行失败记录，再实现。离线使用 `YXDP2_TEST_MODE=1` 禁止配置读取 .env，mock DB/向量/embedding/模型；禁止真实数据库、真实模型、服务操作、金标读取。测试覆盖 scope、同用户跨版本/跨就诊、其他用户、作废、索引失败、引用篡改、限定语、扫描、固定模型、默认旧入口与原 Source QA 回归。真实 PG/Qdrant 和 30×2 的结果单独列为待执行，不能宣称效果改善已证实。

## 实现后的细化与边界

上文既有链路行号以 ce0964d0a 为基准；新增实现定位见下表。

| 责任 | 当前文件:行号 |
|---|---|
| 实时授权/版本隔离 | `backend/app/services/patient_record_sourceqa_index.py:25` |
| 显式索引与 ready 登记 | `backend/app/services/patient_record_sourceqa_index.py:116` |
| 同版阅读适配 | `backend/app/services/patient_record_sourceqa_reading.py:41` |
| 逐字重验 | `backend/app/services/patient_record_sourceqa_reading.py:33` |
| 共用生成循环 | `backend/app/services/source_qa_service.py:607` |
| 固定 qwen 目标 | `backend/app/services/patient_record_sourceqa_service.py:23` |
| 发布安全检查 | `backend/app/services/patient_record_sourceqa_service.py:52` |
| 结果和引用落库 | `backend/app/services/patient_record_sourceqa_service.py:97` |
| 入口冻结开关 | `backend/app/services/patient_record_qa_store.py:49` |
| 试验正文/出处展示 | `frontend/src/components/chat/PatientRecordAnswer.tsx:33` |
| 评分格式适配 | `tasks/patient-record-platform/evaluation/phase2/prescore.py:17` |

- 父级展开限制为同文书命中前后各两单元，加同页邻接；不整份预加载、不截断单元，预算不足留 trace 和发布缺口。表格只读物理表文字，不引入阅读视图的 OCR 补充结构来源。
- `PATIENT_RECORD_SOURCEQA_RETRIEVAL_ENDPOINTS` 默认空，精确授权实际 embedding/Qdrant/remote-rerank base URL；原有单一作答模型授权不能覆盖这些不同端点。新索引拒绝 embedding placeholder，KB 索引保持原逻辑。
- 阅读重验不加版本行锁，终态加锁，避免跨连接进度检查与版本锁互相等待；原六步默认锁行为不变。
- 限定语 gate 要求限定短句连同对象保留，防止“无胸痛、有发热”变成“胸痛、无发热”。规则会损失合法改写，真实试验需单报拒绝率。未通过的草稿句不进入正文，也不以患者事实形式塞入 gaps。
- `prescore --answer-text-only` 提供两引擎相同正文口径；旧调用保留旧 facts+excerpts 口径。新格式不能拿整份引用给未回答事实加分，历史 68%/19% 需同口径重算后比较。
- Source QA prompt、transport 完整性/编号/名称核对共用；canonical 原文重验 `document_source_reading_service.py:1909` 和 `:1976` 依赖 projection，病历则按同版物理内容重读。原 UI `frontend/src/components/chat/SourceQaSources.tsx:41` 按需获取原文，病历沿用已有鉴权历史/原页接口，不接 generic chat runtime。
- 实际验证和真实运行边界见 `RESULTS.md` 与 `RUN.md`。真实效果尚未验证。
