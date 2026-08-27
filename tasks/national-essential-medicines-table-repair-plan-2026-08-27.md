# 《国家基本药物目录（2026年版）》表格解析与检索修复计划

## 0. 状态、目标与执行门

- 状态：R1 独立评审为 `CHANGES REQUIRED`；修订版经两次上下文无关 closure review 均为 `APPROVE`，现已实现并完成真实文件验收。
- 当前唯一目标：修复文件 `ce1e3ed8-2c02-4051-873a-54491035aef8` 的多页 OCR 表格错挂，使 provider 已声明为 table 的页面产生逐页、非空、可验证的矩阵，并按正确页码进入 canonical Document IR 与检索投影。
- 完成条件：
  1. 当前 81 个空表壳全部清零，包括 17 个“同页同时有非空表和空表壳”的混合页。
  2. 每个表格 item 的单元格均通过同页原 PDF 文本层验证；顶层 `tables[]` 与 `pages[].items` 完全同构，无跨页行、重复或孤儿 item。
  3. 第 7 页四列表格、第 8 页四列表格和第 76 页起五列表格均以矩阵展示并按正确页码进入检索。
  4. 上述结构与页归属 gate 在 canonical activation 之前执行；失败的新 run 不得替换当前活动 parse/projection。
- 执行门：本计划只有获得独立 closure review 的 `APPROVE` 才允许修改生产代码。审查继续 `CHANGES REQUIRED` 时，先修订计划，不进入开发。

## 1. 当前证据与根因

### 1.1 当前活动版本

- 源 PDF：`/Users/ryan/.yxdp2/storage/uploads/ce1e3ed8-2c02-4051-873a-54491035aef8.pdf`，100 页，具有可读取文本层。
- `source_document_id`：`7140029a-c72c-43f3-b9cc-4964e4a62899`。
- 活动 parse run：`prun_9b72bd64b4f0ef56da17750d9e50769c`。
- 活动 retrieval projection：`drp_38204658471f337799187808a5bd3a87`。
- raw sidecar：114 个 table item，33 个非空、81 个空壳，分布在 93 个 table 页；81 个页面含空壳，其中 17 页同时含非空表。
- Document IR：114 个表格，33 个有矩阵、81 个零维；数据库把零维持久化为 `NULL`。114 个均为 `needs_human_review / untrusted`，2994 个 cells 中 header 为 0。
- 检索：PG 与 Qdrant 当前均为 869 个活动记录；“阿莫西林克拉维酸钾”被错误投影到第 7 页，原 PDF 实际在第 8 页。

### 1.2 根因 A：真实 provider response 的跨页表格聚合

1. `vlm_ocr_parser.py` 将页面按最多 24 页/8MB送入 OCR adapter；实际临时 PDF 超过 8MB时还会递归拆成更小的真实 provider call。
2. provider 将跨页表格聚合到某个 donor 页，并为续页返回一个或多个空 table item；混合页证明异常必须按 item，而不是按页面是否“至少有一个非空表”判断。
3. `_remap_structured_content()` 只校验 `page_idx` 类型/范围，没有核验 item 矩阵、page/top-level parity 或同页原文归属，错误 sidecar 仍可被标记为 pagination trusted。
4. 当前 native-text recovery 只保住文字，不制造 cells；续页正文随后成为 `unmapped_source_text` 并按证据安全规则排除检索。

### 1.3 根因 B：`td` 表头缺少 parser provenance，但不是本次检索阻断项

- OCR 把标准表头输出为 `<td>`，现有契约只直接信任 `<th>` 或带编号 caption 的完整首行，因此矩阵保持 `needs_human_review / untrusted`。
- R1 评审已证明“跨页重复首行且第二行不同”仍不能证明 header 语义。错误提升会污染 `header_path_json` 和检索字段语义。
- 当前非空 untrusted 表格行已经能够进入检索；真正导致本文件大量“不进入检索”的是空表壳与页归属失败。因此本次不新增 header 推断、不把 `td` 升级为 `matrix_safe`。四列/五列表头只作为矩阵维度与页面内容验收，不作为可信 header 声明。

## 2. 范围

### Now

1. 在最内层真实 provider response 上按 item 检测空表壳或 page/top-level table contract 不一致。
2. 一个真实 provider response 只要异常，就对其中所有 provider-declared table 页各执行一次单页 OCR；整组成功才原子替换。
3. 为单页结果建立确定的 page/item identity 命名空间，同步替换 `texts[]`、`pages[].items`、顶层 `tables[]`。
4. 在 parse orchestrator 中增加 activation 前 gate：无空矩阵、page/top-level parity 相等、所有非短单元格可在同页 native PDF text 中找到。
5. 增加 parser、orchestrator、IR、serialization、projection builder 测试。
6. 只通过 canonical reprocess API 重处理目标文件，并做 raw/IR/API/PG/Qdrant/检索闭环验收。

### Later

- 对没有文本层的扫描 PDF 设计 bbox/图像级 page-local alignment receipt。
- 为纯 `td` 表头引入可审计 provenance 或人工确认流程；在此之前保持 `needs_human_review / untrusted`。
- 长期运营指标与告警。本次只要求结构化日志、parse metadata 和 ingest failure detail 可追踪。

### Not needed

- 不重新上传文件。
- 不修改全局 OCR 模型、provider、默认批大小、数据库 schema、前端或知识库模型路由。
- 不新增服务/队列，不用 LLM 猜表头/单元格，不手工修改 PostgreSQL/Qdrant/active pointer/ingest lock。
- 不提交、推送、合并、发布或同步 `origin/main`；这些仍需单独授权。

## 3. 实施方案

### 3.1 开发前单页探针

不写数据库，使用当前本地 OCR adapter 分别单页解析：

- 第 7 页：四列，序号 1–6，不含序号 7 以后行。
- 第 8 页：四列，序号 7–11，非空矩阵。
- 第 76、77 页：五列“序号 / 功能 / 药品名称 / 剂型、规格 / 备注”，各页非空矩阵且不串页。
- 第 97、98 页：末批次表格，验证后段版式和 provider call。

同时用 NFKC + whitespace/`|` + 中英文冒号等价归一化验证。每个长度不少于 2 的非空 cell 必须满足：精确包含于同页 native PDF text key，或用标准库 `SequenceMatcher(autojunk=False)` 计算的 deterministic partial-window similarity 不低于 `0.90`。partial-window 固定为遍历 page key 中所有长度等于 cell key 的连续窗口并取原始 `ratio()` 最大值；cell 比 page key 更长时只与完整 page key 比较；比较前不四舍五入。六页探针中，第 8 页的中英文冒号差异归一化后为 `1.00`；第 98 页单字 OCR 差异为原始 `10/11 = 0.9090909`。阈值固定为 `0.90`，不得按页码/药名降低。若未来探针低于该阈值，停止并修订方案。

探针只保存页码、列数、行数、cell-alignment 通过/失败计数、耗时，不保存正文或密钥。

### 3.2 最内层 provider-call 异常检测

修改 `backend/app/parsing/vlm_ocr_parser.py`：

1. 检测位置必须在 `_ocr_batch()` 完成一次真实 `/layout_parsing` response 后、递归 `_merge_batch_structured_content()` 之前；不能在已经丢失 provider-call provenance 的外层合并结果上寻找 donor。
2. item-level suspect 定义：任一 `type=table` item 没有可解析 HTML/Markdown cells，或 `pages[].items` 与顶层 `tables[]` 的 `(local_page_idx,item_id)` 集合不完全相等。
3. 同页存在其他非空表不抵消该空 item；混合页仍是 suspect。
4. 一个真实 response 只要存在 suspect，就把该 response 中所有 provider-declared table 页作为 repair group。当前 sidecar 静态估算为 93 个 table 页可能需要单页重试；`93` 是本文件的 unique repair-page 上限，不是 HTTP attempt 数。实现记录实际各 provider-call group、unique repair pages 和 HTTP attempt 上限。
5. repair group 中每个物理页只调用一次 `_ocr_batch(doc,[global_page_idx], allow_structured_repair=False)`，显式禁止递归修复风暴。
6. 单页结果必须满足：local page 只能为 0、page/top-level table parity 相等、每个 table item 有 cells。任一页失败则整组失败，原 response 标记 `pagination_trusted=false`，reason=`single_page_table_repair_failed`；不得部分替换。

### 3.3 三种表示的原子替换与 identity

对成功 repair group：

1. 用单页结果替换受影响页的完整 page record（包括非表 items）、对应 `texts[]` 和全部顶层 tables；未受影响页保持原 response。
2. 单页 local item identity 统一重写为 `single-page:{target_local_page_idx}:{original_item_id}`；同一映射同时应用于 page items 与顶层 tables。identity 至少包含真实 provider-call 内 target local page，不能只用可重复的 `mineru_p1_i*`。
3. single-page `page_idx=0` 重写为真实 provider-call 内 target local page；外层现有 remap 再映射为原 PDF global page。
4. 替换完成后再次要求 page/top-level table identity 集合完全相等、page item 的 page_idx 与容器一致、页码无重复/越界，并按 `(page_idx,order_index,item_id)` 稳定排序。
5. metadata 记录 `structured_repair_contract=single_page_table_repair/v1`、provider-call 页数、suspect item 数、retry page numbers/count、成功/失败原因；日志不记录正文、API key 或 header。
6. 当前 `_post_layout_parsing_with_retries()` 每次逻辑 OCR 调用最多 4 个 HTTP attempts；repair path 不主动调用旋转重试。对本文件，repair HTTP attempts 理论上限为 `93 * 4 = 372`，另加原始 provider calls 自身的 attempts。若 outer empty-text rotation 被触发，单独记录 `rotation_page_count`、`rotation_logical_call_count` 和 `rotation_http_attempt_limit`，其中每页最多 3 个旋转逻辑调用、每逻辑调用最多 4 个 HTTP attempts，即 `rotation_http_attempt_limit = rotation_page_count * 3 * 4`；不得混入 repair-page count。实现以文档物理页数作为 repair-page 硬上限，超过即 fail closed。

### 3.4 Activation 前 page-local contract gate

修改 `backend/app/services/document_parse_orchestrator_service.py`，在 native-text recovery 和 IR/投影写入之前执行：

1. 对 `mineru_table_first` 要求 page/top-level table identity 集合完全相等；现有“page item 是 top-level 子集”的单向检查改为 equality。
2. 每个 provider-declared table item 必须有可解析 cells；任何空矩阵抛出稳定 code `structured_table_matrix_empty`。
3. 对具有 native text 的页面，使用现有 `coverage_text_key()` 加中英文冒号等价映射；2026-08-27 首次真实 fail-closed run 另证明 MinerU 会把原文 `△ / α / μ / B₁₂ / FeSO₄·7H₂O` 序列化为 `\triangle / \alpha / \mu / _{} / \cdot`，因此比较前仅确定性还原这组已证明的渲染等价写法，未知 LaTeX 命令不得擦除。每个长度不少于 2 的非空 cell key 必须精确包含于同页 native page key，或 deterministic partial-window similarity `>=0.90`。任一失败抛出 `structured_table_page_alignment_failed`。partial-window 算法与阈值由单元测试锁定，禁止引入依赖或按文档动态降级。
4. 长度 1 的序号、符号不能单独证明 page alignment，也不作为失败依据；页面必须至少有一个长度不少于 2 的已验证 cell，否则 fail closed。
5. gate 成功后才允许进入 `_build_ir_bundle`、PG/Qdrant staging 和 `activate_projection_pair()`。因此 post-activation 验收只是验证同一不变量已落盘，不是第一次发现语义错误。
6. `pymupdf_empty_table_text_recovery` 不能在 gate 前把空矩阵伪装成成功；新 parse 中存在空表必须失败。历史 artifact 的只读序列化兼容仍可保留。

为持久化失败证据，`DocumentParseOrchestratorError` 增加 backward-compatible `code/detail`；`canonical_ingest_service._parse_source()` 将稳定 code 写入 ingest `failure_code`。`failure_detail` 冻结为无正文 JSON：`{"reason":str,"page_numbers":list[int],"suspect_item_count":int,"retry_page_count":int,"original_call_count":int,"repair_http_attempt_limit":int,"rotation_page_count":int,"rotation_logical_call_count":int,"rotation_http_attempt_limit":int}`。必须用 `json.dumps()` 持久化并在贯通测试中用 `json.loads()` 验证，不能写 Python dict repr。

### 3.5 表头与投影边界

- 本次不修改 `document_mineru_ir_service.py` 的 header promotion 规则。
- 四列与五列表格允许保持 `structure_status=needs_human_review`、`matrix_status=untrusted`；要求实际 row/column matrix 存在并逐页可检索。
- projection 回归必须证明：untrusted 不是 exclusion reason；table rows 仍获得正确 `page_no/source_ref/evidence_text`，且不存在重复 chunk identity。

## 4. Git/脏工作区执行基线

- 冻结执行 HEAD：`544d310ffa3e0e5d98127da16261573cc9ef0573`；开发完成时 `origin/main...HEAD` 为落后 27、领先 2。本任务未 pull/rebase/merge，避免把基线同步扩大为另一任务。
- 本线程先前为“空表壳保住文字、不制造 cells”已修改以下 5 个文件，属于本任务可重构范围；实施前整体 diff SHA-256 为 `21f1eade5c9d42b4bd005a0a069aa13a2f810584b2cb93a9299e515f28b1d491`：
  - `backend/app/services/document_parse_orchestrator_service.py`
  - `backend/app/services/document_structure_serialization_service.py`
  - `backend/tests/unit/test_document_parse_orchestrator_service.py`
  - `backend/tests/unit/test_document_distillation_ir_service.py`
  - `backend/tests/unit/test_document_structure_serialization_service.py`
- `llm_registry_service.py`、模型切换测试、experiments/snapshots/其他 tasks 和所有其他 dirty/untracked 文件不属于本任务，不编辑、不暂存、不清理。
- 若实施期间上述 task-owned 文件出现外部变化，重新读取并停止合并假设；不覆盖并发改动。

## 5. 任务顺序

1. 运行第 3.1 节六页单页探针；失败即停。
2. 从当前 raw sidecar 生成无正文 fixture，覆盖 81 空 items、17 混合页的拓扑类别和 provider-call boundary。
3. 先补 parser 失败测试，再实现最内层检测、整组单页重试、identity 重写和原子替换。
4. 先补 orchestrator gate 失败测试，再实现 empty/parity/page-local validation 与稳定 failure code/detail。
5. 补 IR/serialization 历史兼容测试和 projection builder 测试。
6. 运行 targeted + 相关回归；不通过则不执行真实 reprocess。
7. 通过 canonical API 只重处理目标 file id；轮询直到 `activated` 或明确失败。
8. 执行第 7 节全部验收。达成后停止。

## 6. 测试计划

### 6.1 Parser 单元测试：`test_pdf_router.py`

- 正常多页 response：零额外调用。
- 纯空续页、混合页、多空 items、多非空 tables、连续混合页：按 item 触发，整组 table 页各重试一次。
- 实际 >8MB 递归拆分：检测只作用于最内层 provider response；相邻外层页不互认 donor。
- 单页 local ID 重复：namespace 后不冲突；page/top-level parity 相等。
- 单页 page_idx 非 0、空矩阵、缺 top-level table、部分页失败：整组失败、零部分替换、pagination untrusted。
- 受影响页完整替换非表 items/text；无关页字节级保持。
- 禁止递归修复风暴，retry page count 不超过 group 内唯一 table 页数。

### 6.2 Orchestrator 单元测试

- page/top-level table equality，含顶层孤儿和 page-only table 两个方向。
- `NULL/空字符串/无 cells` 均触发 `structured_table_matrix_empty`。
- 跨页 donor cell 不在 assigned native page，触发 `structured_table_page_alignment_failed`。
- NFKC、空白、`|`、中英文冒号和连字兼容；精确包含优先，partial-window similarity `0.90` 通过、`0.8999` 失败；长度 1 cell 既不证明也不阻断。
- gate 失败发生在 native-text recovery/IR persist 前；error code/detail 可进入 ingest request。
- 单页修复成功后不触发 native-text recovery。

### 6.3 IR/serialization/projection

- 历史空表 artifact 仍可只读展示为 `needs_human_review`，但新 table-first parse 不允许产生它。
- 四列与五列表格均保留完整 row/column matrix；不误宣称 header 或 `matrix_safe`。
- `test_document_rag_vnext_builders.py` 增加断言：untrusted row chunks 被返回、4/5 列行的 `page_no/source_ref/evidence_text` 正确、chunk IDs 无重复、空表/未对齐内容 fail closed。

### 6.4 回归命令

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend \
  backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_pdf_router \
  backend.tests.unit.test_document_parse_orchestrator_service \
  backend.tests.unit.test_document_distillation_ir_service \
  backend.tests.unit.test_document_structure_serialization_service \
  backend.tests.unit.test_document_rag_vnext_builders -v
```

当前前四模块 baseline 为 159/159 通过。新增测试后必须全绿；相关既有失败必须用同一 HEAD baseline 对照，不能冒充本次回归或通过。

## 7. 真实文件验收

正式入口：

```text
POST /api/v1/library/files/ce1e3ed8-2c02-4051-873a-54491035aef8/reprocess
{"target_parse_strategy":"mineru_table_first"}
```

### 7.1 Activation 与版本

1. request `success`、`last_completed_stage=activated`；文件 parse/index success、`is_searchable=true`。
2. new parse/projection 是 exact pair；PG/Qdrant active hits 全部属于 new run/projection，不混旧 run。
3. ingest stage receipts 显示 parser gate 已通过；若 gate 失败，旧 active parse/projection/searchability 保持不变。

### 7.2 Raw sidecar、IR、API、数据库逐层验收

1. raw sidecar：每个 table item cells 非空；`pages[].items` 与顶层 `tables[]` identity 集合相等；不存在旧 donor 与 single-page replacement 并存。
2. Document IR/API：所有 provider-declared table 均 `row_count>=1,column_count>=1`；第 7/8/76/77/97/98 页矩阵存在。
3. PostgreSQL 必须使用：

```sql
COALESCE(row_count,0)=0 OR COALESCE(column_count,0)=0
```

结果为 0；不能使用会漏掉 `NULL` 的 `row_count=0`。
4. 因本缺陷产生的 `unmapped_source_text / structured_source_text_unmapped / no_retrievable_table_content` 为 0。

### 7.3 全量逐页 page-local 验收

- 对新 run 的每个 table item/cell 重新执行与 activation 前相同的 exact-or-`0.90` page-local 校验，失败数为 0，并报告最低 similarity。
- 每个 table row identity 唯一；相同 row 不得出现在两个不同 page_no；page item/table/chunk 页码一致。
- 第 7 页只能覆盖序号 1–6；第 8 页覆盖 7–11；第 76 页起按原 PDF 五列矩阵展示。抽样不能替代该全量校验。

### 7.4 检索 E2E

- “苯唑西林”命中第 7 页。
- “阿莫西林克拉维酸钾”命中第 8 页，不再命中第 7 页的错误 table row。
- 第 76/77 页各选一条五列表格行，末 10 页再选一条，均命中正确页。
- parsed-content API 对上述页面返回 table matrix；不以 native-text recovery 正文代替目录行。

## 8. 失败恢复

- 探针或测试失败：不调用真实 reprocess。
- parser/orchestrator pre-activation gate 失败：canonical request 以稳定 failure code 终止，旧 active pair 保持；不需要 post-activation rollback。
- reprocess 在 staging/activation 技术阶段失败：沿用 canonical 版本隔离和 request fence，核对旧 active pair 未变；不手工改库解锁。
- post-activation 验收只重放同一 gate/identity/row-page 不变量。若出现理论上不应存在的不一致，视为新 P0：停止，不直接调用内部 rollback 或写 active pointer；报告 exact old/new pair，由用户另行授权正式恢复动作。

## 9. 预计修改文件

- `backend/app/parsing/vlm_ocr_parser.py`
- `backend/app/services/document_parse_orchestrator_service.py`
- `backend/app/services/canonical_ingest_service.py`（仅 error code/detail 透传）
- `backend/app/services/document_structure_serialization_service.py`（仅保留历史 artifact 兼容，必要时收窄）
- 对应 parser/orchestrator/IR/serialization/projection/canonical ingest 测试。
- 本计划文件。

不修改 `document_mineru_ir_service.py` 的 header 规则，不修改前端、schema、全局配置或模型注册。

## 10. 执行结果（2026-08-27）

- 第一次 fail-closed 请求 `dir_6afc1627d9ee5bc659b8944678989915` 在 `parser_completed` 前拦截 15 页 LaTeX 渲染等价误判；旧活动 parse/projection 保持不变。诊断后仅增加 `△ / α / μ / 上下标 / 化学式中点` 的确定性等价还原，未降低 `0.90` 阈值。
- 第二次请求 `dir_7e057d01ac0d73a7ba559044edee0738` 成功 `activated`：parse `prun_ad2a6d376300b7a2d02d5fa0fa53c134`，projection `drp_d6fc38953c26f9bc09b7cf2603679f10`。
- parser/orchestrator/IR/serialization/projection/canonical ingest 相关回归 `211/211` 通过，`git diff --check` 通过。
- raw：100 页、114 tables、0 空矩阵、page/top-level identity 相等、9 repair groups、93 单页重试；全量 2582 个长度不少于 2 的 cell 同页校验失败 0，最低 similarity `0.9090909090909091`。
- IR/PG：114 tables、878 rows、3340 cells、0 零维表、0 重复 row identity、0 row/page 冲突、0 `unmapped_source_text`；新 PG/Qdrant projection 均为 950 chunks。
- parsed-content API：第 7/8 页分别为 `8x4 / 7x4`，第 76/77/97/98 页分别为 `8x5 / 7x5 / 11x5 / 6x5`，均返回非空 cells。
- 真实 8 秒 retrieval gateway：`苯唑西林→7`、`阿莫西林克拉维酸钾→8`、`九味羌活丸→76`、`银翘解毒丸→77`、`血府逐瘀丸→98`，全部 `retrieval_status=complete` 且无 deadline exceeded。

## 10. R1 评审问题闭合映射

- P0-1：改为 item-level；覆盖混合页；raw/IR/API/PG 使用 `COALESCE` 多层验收。
- P0-2：新增 parse orchestrator activation 前 page-local gate，post-activation 不再承担首次语义判定。
- P1-1：删除重复 `td` 表头自动提升，保持 untrusted。
- P1-2：改为所有 table cells/rows 逐页全量校验。
- P1-3：纳入第 76 页起五列表格；枚举统一为正式值 `matrix_safe/untrusted`，本次不宣称 safe。
- P1-4：冻结 single-page identity namespace、page/text/top-level 原子整组替换和 parity。
- P1-5：检测移入最内层真实 provider response，覆盖递归 batch split。
- P1-6：冻结 HEAD、ahead/behind、task-owned diff hash 和禁止触碰文件。
- P1-7：加入 projection builder 测试与断言。
- P2-1：探针扩展到 7/8/76/77/97/98 页。
- P2-2：稳定 failure code + 固定无正文 JSON failure detail + parser-to-ingest 贯通测试。
- P2-3：93 仅为 unique repair-page 上限；冻结每逻辑调用最多 4 HTTP attempts、372 repair-attempt 理论上限、旋转重试独立计数和物理页硬上限。

## 11. 停止条件

- 第 7 节全部验收通过后停止，不继续泛化无文本层或表头语义。
- 若连续三次实现/验证动作未减少空表壳、跨页错挂或检索排除中的任一目标指标，停止并重新检查单页 OCR 前提。
