# MinerU 漏表检测与人工结构修复 MVP 开发计划

日期：2026-08-18
状态：开发完成；Claude Opus 代码 closure-only 复核 `APPROVE`
目标分支：`codex/document-table-structure-repair`

## 1. 唯一目标与完成条件

### 1.1 唯一目标

当 MinerU 把实际表格误标成普通文本或 `code` 时，系统不得继续把该区域静默当作已正确解析的正文；管理员应能在“查看解析内容”中核对原 PDF，并把这个已定位的疑似区域修复为可检索、可审计、可回滚的新表格结构版本。

### 1.2 可测完成条件

使用已上传的《质子泵抑制剂优化应用专家共识》复现：

1. 当前第 4 页的 MinerU `code` 区域被标记为“疑似漏识别表格”，而不是无提示正文。
2. 管理员可从该区域进入修复表单，看到原 PDF 区域截图、原解析文本和版本身份。
3. 管理员提交表题、表头、矩形数据行及表下注释后，后台生成新的不可变 `parse_run`、结构注释和检索投影；旧解析、MinerU 原始载荷和旧投影均不被覆盖。
4. 新版本激活后：
   - 表 4 出现在解析表格列表中；
   - 原错误正文块不再作为正文进入新投影；
   - 查询“机械通气超过 48 h”能命中新表格来源；
   - 活动 `parse_run_id` 与活动 `projection_id` 属于同一新版本；
   - 可以使用现有精确版本回滚机制回到旧活动版本。
5. 并发或陈旧页面提交必须返回 `409`，不能覆盖较新的活动版本。

## 2. 已验证的因果链

### 2.1 复现证据

- 源 PDF 第 4 页视觉上是两列表格“表 4 应激性溃疡的危险因素及预防用药建议”。
- MinerU 原始载荷把整个表体输出为 `mineru_p4_i22`，`type=code`，未输出对应的 `table` 项。
- `document_mineru_ir_service._mineru_block_kind()` 对非已知类型默认返回 `text_segment`，所以该区域进入 `blocks`，没有进入 `tables/table_cells`。
- 活动解析版本的 `document_tables` 存在表 1、2、3、5、6、7、8、9，缺少表 4。
- 该错误块因 `source_pdf_bbox_text_mismatch` 被当前投影排除，因此检索库中不存在“机械通气超过”的活动 chunk。
- PyMuPDF `find_tables()` 对该无边框/合并单元格表返回 0，现有原生表格回退无法恢复它。
- 只读探针已确认第 4 页 PyMuPDF 文本层包含表题、两列表头、17 条危险因素、两条分组建议和表下注释；因此本 PDF 可以使用原生词边界做人工输入来源校验。MVP 对没有可验证文本层的 PDF 明确返回不支持，不引入 OCR 兜底。

### 2.2 根因

直接原因是 MinerU 类型误判；系统根因是 Document IR 把上游类型当成唯一结构事实，缺少“疑似表格但未形成 table”的独立风险标记，也没有面向活动 Document IR 的人工结构修复入口。

### 2.3 为什么不是文本清洗问题

删除英文、重排换行或修改 chunk 文本都无法恢复行列关系、表头、分组建议和表下注释，也无法让 `document_tables/document_table_cells` 与活动检索投影一致。因此必须修复结构版本，不能只修字符串。

## 3. 范围冻结

### 3.1 Now：本次必须完成

1. **只做风险检测，不做启发式自动转表**
   - 读取当前活动 IR 及该 run 已保存的 `raw_ocr_payload.json`，即时生成只读 `suspected_table` 候选；不改旧 IR、不 bump 全库 parse identity、不要求重跑 MinerU。
   - PDF 中的 MinerU `type=code` 单独构成候选触发项；宽区域、多列/多行/编号形态和来源边界状态只作为附加 `reason_codes`。其它非 `table` 类型至少命中两个视觉/文本形态信号才提示。
   - 每条候选保存稳定 `candidate_hash`，并绑定同一 source item 派生的全部 block identities。
   - 误报只增加人工核对项，绝不自动改变结构或检索内容。

2. **只允许从候选正文块发起人工修复**
   - 不提供任意页面框选、不提供全 PDF 编辑器。
   - 修复表单固定展示候选块的原 PDF 裁剪图、MinerU 文本、页码和版本信息。

3. **矩形语义表格编辑器**
   - 输入字段：表题、表头、数据行、表下注释。
   - 数据使用可粘贴 TSV 的轻量编辑方式；后端接受规范化二维字符串数组。
   - MVP 不提供拖拽合并单元格。TSV 中显式控制符 `^` 表示“继承上方同列的原始单元格”；后端把连续继承折叠为 origin cell 的 `rowspan`，由现有 matrix contract 生成 `CELL_MERGED_INHERITED` slots。禁止把跨行建议复制成多个 `source_value`。
   - UI 预览把继承格显示为“合并继承”，并保证两条分组建议分别关联 12 条高危因素和 5 条普通危险因素，不改变原临床条件语义。
   - 限制：最多 20 列、200 行、单元格 4,000 字符、总载荷 256 KiB。

4. **来源约束**
   - 每个唯一的非空表题、表头、origin 单元格和注释必须在候选页原 PDF words 中命中连续、起止落在原生词边界的 span；复用现有 NFKC/对齐归一化口径，但不得使用全页无边界 substring。
   - 每个唯一来源片段保存 `page_no + native_word_span + source_page_text_hash + normalized_fragment_hash` receipt。`^` 继承格引用 origin receipt，不生成伪来源。
   - 不匹配内容返回 `422 source_text_not_verified`；页面没有可验证文本层返回 `422 source_text_layer_unavailable`，均不能进入新版本。
   - 修复记录绑定源文件 SHA、基础活动 `parse_run_id`、Document IR hash、raw artifact hash、source item identity、该 item 全部派生 block hashes 与 candidate hash。

5. **新结构版本，不覆盖原始结果**
   - 新增 `document_structure_repairs` 审计表。
   - 新增 canonical ingest 操作 `structure_repair`，请求绑定 `structure_repair_id` 与基础活动版本。
   - worker 从已验证的基础 generation 复制 source packet、raw MinerU payload 及其 hash，删除该 source item 派生的全部 blocks（包括 fragment/source remainder/unmapped sibling），加入人工表格/table cells，重算表格契约、IR hash、coverage ledger、结构注释和检索投影。
   - 复用现有 lease、stage receipt、三方索引校验、活动 parse/projection 原子切换和回滚链路。
   - `structure_repair` 不调用外部 OCR，因此不受 `cutover_allowed()` 的 OCR 授权门限制；但仅在 unified ingest mode 为 `active` 时允许创建，其他模式 API 直接返回明确的 `409 structure_repair_activation_disabled`，不创建悬空请求。

6. **最小 UI 状态**
   - 候选正文显示“疑似漏识别表格”徽标和“核对并修复”。
   - 修复提交后显示处理中；状态从权威 `document_ingest_requests` 与活动指针派生，成功后清除 raw/structure 两个 tab 的 cursor 并刷新解析内容。
   - 失败保留旧活动版本并显示明确错误；陈旧版本提示刷新后重做。

### 3.2 Later：本次不开发

1. 针对候选区域调用 VLM/MinerU 二次识别并自动生成修复草稿。
2. 跨页表格、任意方向合并单元格、拖拽框选、行列拖动及 Excel 式编辑。MVP 仅支持 `^` 表示的纵向继承/rowspan。
3. 对全部历史文档批量扫描、批量重解析或自动激活。
4. 双人复核工作流。当前单组织 MVP 由文档所有者中的管理员显式确认，并完整审计。

### 3.3 Not needed：明确不做

1. 修改或覆盖 MinerU `raw_ocr_payload.json`。
2. 在读取时叠加会改变内容的临时 override，或建立第二套 Document IR/向量库。读时候选只是风险提示，不改变 IR/检索事实。
3. 为表 4 写文件名、页码、表号白名单或临床词语特判。
4. 为修复功能改变全局 OCR/模型策略。
5. 把人工录入内容直接写进现有活动 chunk。

## 4. 数据与状态设计

### 4.1 `document_structure_repairs`

最小字段：

| 字段 | 作用 |
|---|---|
| `repair_id` | 随机不可变 ID |
| `source_document_id` / `source_file_id` / `source_file_sha256` | 来源身份 |
| `base_parse_run_id` / `base_document_ir_hash` | 乐观锁与审计 |
| `raw_artifact_hash` / `source_item_id` / `source_blocks_json` / `candidate_hash` | 被替代 source item 及其全部派生块的精确身份 |
| `repair_kind` | MVP 固定为 `table` |
| `repair_payload_json` / `source_span_receipts_json` / `repair_hash` | 规范化表格、逐片段来源收据及内容 hash |
| `created_by/created_at` | 不可变提交审计 |

修复表不维护第二套可变 status，也不反向持有 request FK。权威 `document_ingest_requests.structure_repair_id` 单向引用修复记录；GET 状态由 repair id 联接请求行，并通过 `origin_ingest_request_id`/活动 pair 推导结果 parse/projection。这样避免循环外键，fenced、恢复和 partial 也不会造成 repair 永久卡在自建的 `running`。约束：同一 `source_document_id + base_parse_run_id + source_item_id + repair_hash` 幂等；一个文档仍只允许一个非终态 ingest 请求。

### 4.2 候选元数据

候选由当前活动 IR 与其 hash-verified raw MinerU payload 在读取时确定，不写回 Document IR：

```json
{
  "structure_candidate": {
    "candidate_kind": "table",
    "status": "review_required",
    "source_item_id": "mineru_p4_i22",
    "derived_block_ids": ["dblock_..."],
    "reason_codes": ["mineru_code_in_document", "wide_multiline_region", "source_boundary_unresolved"],
    "candidate_hash": "sha256:...",
    "detector_version": "suspected_table/v1"
  }
}
```

`candidate_hash` 包含源 SHA、活动 IR hash、raw artifact hash、source item type/id/内容 hash、页码、bbox、该 item 全部派生 block hashes 与 detector version，防止页面刷新前后误绑定。候选数与 limitation 由读模型计算，不进入 IR metrics/hash。

### 4.3 修复后的表格来源

新 table/cell 记录包含：

- `parser = manual_structure_repair`
- `repair_id`、`repair_hash`
- `source_item_id`、`source_block_ids = [该 item 的全部派生 block_id]`
- 页码、bbox、来源 PDF 页文本 hash与逐片段 span receipts
- `structure_status = structured`
- 由现有 `apply_table_matrix_contract()` 计算 `matrix_status/slot_map_hash`

被替换 block 不进入新 IR；旧 IR 仍完整保留。

## 5. 后端实现路径

### 5.1 候选检测

在 `document_mineru_ir_service.py` 增加纯函数检测器，输入为活动 Document IR 和该 run 的 hash-verified raw MinerU payload。`document_ir_repository_service.load_document_ir()` 显式返回已校验的 raw payload/raw hash，避免调用者绕过 artifact 校验。检测器按 raw `source_item_id` 聚合同一 item 的全部 IR emissions；不调用 LLM，不依赖表号。

候选只在 source item 仍映射到至少一个正文 block、且没有任何 table 的 `source_item_ids/source_item_id` 已消费该 item 时成立。修复后的新 IR 虽保留同一 raw payload，但人工 table 已消费该 source item，因此不会再次报同一个候选。

`document_parsed_content_service.py` 返回候选字段及 `suspected_table_candidate_count`，把 `suspected_missing_table` 加入 limitations；结构读模型存在候选时使用 `partial_with_limits`，不得显示“结构已确认”。

### 5.2 修复校验与 IR 重建

新增 `document_structure_repair_service.py`，职责限定为：

1. 创建前校验文档所有权、unified active 前置、活动版本、raw/candidate/source-item identity 和 payload 大小/矩形/`^` 继承结构。
2. 从源 PDF 当前页读取 words，以 boundary-aware 连续 span 验证所有唯一非空 origin 内容并生成 receipts。
3. 规范化 payload、计算 repair hash、写审计记录并创建 `structure_repair` ingest request。
4. worker 阶段加载基础 IR 和 raw artifact，复核文件/版本/hash/candidate，删除 source item 的全部派生块并检查无残留 alignment key，构造带 rowspan 的新 table/cells，重算：
   - `table_rows`
   - table matrix contract 与 asset hash
   - Document IR metrics 与 IR hash
   - coverage ledger
   - structural packet/structure map
5. 把基础 generation 的 raw payload 原样持久化到新 generation，保持 `raw_artifact_hash`；调用现有 v3 projection/verification/activation 后半段。repair 状态由 request/pair 读取，不复制终态机。

为避免复制 builder hash 逻辑，从 `document_distillation_ir_service.py` 提取一个对现有 IR collections 重算派生字段与 `ir_hash` 的纯函数，原解析构建和人工修复共同调用。

### 5.3 canonical ingest 接线

- `document_ingest_contract.py` 增加 `OPERATION_STRUCTURE_REPAIR`。
- `document_ingest_requests` 增加 nullable `structure_repair_id`；数据库迁移必须 DROP+ADD 既有 operation CHECK，并增加 `operation_kind <> 'structure_repair' OR structure_repair_id IS NOT NULL` 约束，不能只做 `IF NOT EXISTS`。
- `create_ingest_request()` 锁住文档行并记录期望旧活动 parse/projection；repair 记录和 request 在同一事务提交，提交后复用 `kb_service.py` 的 canonical 入队与失败补偿。
- `_resolve_parse_run()` 对该 operation 不调用 MinerU；它创建新的 parse run，基于已验证基础 artifact 构造修复 IR 并持久化。
- 新 run 记录 `structure_repair_id` 和 `base_parse_fact_identity_hash`；它自己的 `parse_fact_identity_hash = hash(base_parse_fact_identity_hash + repair_hash + repair_contract_version)`，不能污染普通解析事实复用池。`ensure` 先检查当前活动 repair run 的 base identity 与当前文件/策略 identity 一致，满足时保持活动 repair pair，不回退到未修复 run；显式 `reparse` 仍产生新的普通版本并使旧人工修复失效，UI 提示需重新核对。
- 后续继续使用 `_run_v3_projection_flow()`，不复制索引/激活协议。
- 如果活动指针、源 SHA、基础 artifact 或候选 hash 变化，请求以明确 stale failure code 终结，旧活动版本保持可用。
- `structure_repair` 仍受 `unified_ingest_mode=active` 限制，但在 `_run_v3_projection_flow()` 中豁免只针对 OCR transmission 的 `cutover_allowed()` 门；其他 verification/activation 门不变。

### 5.4 API

新增：

- `GET /api/v1/library/files/{file_id}/parsed-content/candidates/{source_item_id}/asset`
  - 只允许当前活动版本中的 `suspected_table` 候选。
  - 服务端 fail-closed 解析当前候选详情和 raw item bbox；抽出通用 `render_pdf_bbox_crop(source_path,page_no,bbox,bbox_space)`，figure 与候选共用安全换算，客户端不能传 bbox/path。返回 PNG，`private, no-store`。
- `POST /api/v1/library/files/{file_id}/parsed-content/structure-repairs`
  - admin + 文档 owner；提交 expected identity 和表格 payload。
  - 返回 `202`：`repair_id/request_id/status`。
- `GET /api/v1/library/files/{file_id}/parsed-content/structure-repairs/{repair_id}`
  - 返回状态和结果版本，用于短轮询。

不增加修改/删除接口；已提交修复为审计记录。

## 6. 前端交互

入口保留在现有 `DocumentParsedContentDrawer`，避免新增页面：

1. 原文 tab 中候选正文卡片显示黄色徽标、原因摘要和“核对并修复”。
2. 点击后打开二级 Sheet：
   - 左/上：原 PDF 区域图；
   - 右/下：原 MinerU 文本；
   - 表题、TSV 表格、表下注释三个输入区；
   - 实时解析 TSV，显示行列数、`^` 继承关系和只读预览；
   - 提交按钮文案“生成新的解析版本”。
3. 提交前确认提示明确：不会修改原 PDF/MinerU 原始结果；成功后活动解析和检索会切到新版本，旧版本可回滚。
4. 处理中禁用重复提交；成功关闭二级 Sheet，取消旧 in-flight 请求、清空两个 tab 的 cursor 并重载；旧 cursor 的 `409 parsed_content_version_changed` 显示“版本已更新，正在重载”。失败/partial 显示权威 request failure code 的友好说明。

移动端使用纵向布局，不实现复杂 spreadsheet 交互。

## 7. 并发、失败与安全语义

1. API 创建和 worker 构建都复核 `expected_parse_run_id + document_ir_hash + raw_artifact_hash + source_item_id + all_block_hashes + candidate_hash`。
2. canonical request 的 expected old parse/projection 与 lease fence 保证激活竞态失败关闭。
3. 新投影三方校验完成前，旧 parse/projection 保持活动和可检索。
4. 任何构建、embedding、Qdrant 或激活失败只终结权威 request，不删除旧版本；失败的新 run、staged rows/points 和 `latest_parse_run_id` 作为可审计残留保留。
5. 原 PDF 裁剪接口只能解析当前活动候选的服务端 bbox，客户端不能提交存储路径或任意 bbox。
6. 人工表格不因“管理员提交”绕过来源验证；不匹配源页文本的内容拒绝写入。
7. 新 run 的 coverage ledger 按新 parse identity 重建，旧 run 的人工 coverage 决策不会自动迁移；这是与显式 reparse 相同的已知代价，不在本次做决策迁移。

## 8. 文件级变更范围（预计）

后端：

- `backend/app/core/database_pg.py`
- `backend/app/services/document_ingest_contract.py`
- `backend/app/services/document_ingest_request_service.py`
- `backend/app/services/kb_service.py`
- `backend/app/services/canonical_ingest_service.py`
- `backend/app/services/document_mineru_ir_service.py`
- `backend/app/services/document_distillation_ir_service.py`
- `backend/app/services/document_parsed_content_service.py`
- 新增 `backend/app/services/document_structure_repair_service.py`
- `backend/app/api/v1/library.py`
- `backend/app/kb_worker.py`（仅复用现有 canonical job，不增加 repair 状态机）

前端：

- `frontend/src/lib/api.ts`
- `frontend/src/components/library/DocumentParsedContentDrawer.tsx`
- 视复杂度可新增一个同目录轻量修复表单组件；不引入第三方表格库。

测试：

- 候选检测纯函数测试
- IR 修复与 hash/矩阵契约测试
- API 权限、来源验证、幂等、陈旧版本测试
- canonical 激活/失败保旧版本集成测试
- drawer 候选入口、TSV 校验、成功刷新测试

## 9. 验证与验收证据

### 9.1 自动化

1. 后端定向 unit tests：候选检测、payload 校验、IR 重建、来源约束、并发身份。
2. canonical ingest integration tests：
   - 新 run 与新 projection 同时激活；
   - 旧 projection superseded 但可回滚；
   - stale/失败不改变活动指针；
   - 修复块从 blocks 消失且新表进入 tables/cells/chunks。
   - 修复激活后再次 `ensure` 不得回退到未修复 run；显式 `reparse` 后旧修复不自动重放。
   - 新 generation 的 raw payload/hash 与基础 generation 一致，候选检测仍可覆盖同文档其它页。
   - `unified_ingest_mode != active` 时 API 在创建 request 前拒绝；structure repair 在 active mode 下不受 OCR cutover 门误阻断。
3. 前端 Jest/RTL：候选 badge、打开表单、TSV 解析、错误和成功刷新。
4. `npm run build` 与相关后端测试集。

### 9.2 真实 PDF

在本地开发栈上对当前上传文档执行一次真实修复，不把 PDF 或业务内容写入提交的 fixture：

- 修复前记录活动 pair、表数、候选 hash 与缺失检索词。
- 通过 UI 创建表 4；两条预防建议用 `^` 纵向继承形成 12 行和 5 行 rowspan，浏览器预览不得显示为 17 条独立来源建议。
- 修复后查询 API/DB/PG/Qdrant，证明新 pair 一致、表数增加、错误 block 被替换、检索词命中 table/cell 来源。
- 浏览器截图核对候选入口、来源图、预览表格和成功后的表格详情。
- 在只读记录目标 identities 后，通过开发 REPL 直接调用现有 `rollback_active_projection_pair()` 执行一次精确 pair 回滚，再以相同 exact-pair 路径切回修复版本；不为本次新增用户级回滚 UI/API。
- 逐 hash 核对旧 IR、旧 projection 与旧/new generation 的 raw MinerU payload 均原样存在。

## 10. 开发顺序与停止条件

1. Claude Opus 对本计划做一次完整只读评审，结论必须为 `READY` 才开始生产代码。
2. 若有 P0/P1，仅修改对应计划项并做 closure-only 复核；不因 P2 扩大本次范围。
3. 创建 feature 分支，先做候选检测与读模型，再做修复服务/canonical 接线，最后做 UI。
4. 完成定向测试和真实 PDF 验证。
5. Claude Opus 对当前 diff 做一次完整只读代码评审；修复 P0/P1 后仅做 named-finding closure review，直到 `APPROVE`。
6. 没有阻断性 P0/P1 且本计划五项完成条件全部有证据后停止。本轮不提交、不推送、不合并、不部署，除非用户另行授权。
