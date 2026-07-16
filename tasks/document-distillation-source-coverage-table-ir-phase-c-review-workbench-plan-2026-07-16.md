# 文档蒸馏 Source Coverage / Table IR Phase C：审核工作台最短闭环

日期：2026-07-16
状态：已完成
父计划：`tasks/document-distillation-source-coverage-table-ir-plan-2026-07-15.md`
Phase B 计划：`tasks/document-distillation-source-coverage-table-ir-phase-b-publish-retrieval-plan-2026-07-16.md`
实现基线：`origin/main@53c699e8`（PR #391 已合并）

## 0. 结论

可以开始 Phase C。

Phase A 已建立 Source Coverage / Table IR 地基，Phase B 已完成覆盖门禁、原子发布、Table-aware KB 和 exact current 检索。Phase C 只补齐管理员实际审核所需的完整工作台：

1. 集中查看、筛选和批量处理 source coverage；
2. 以结构化表格为主视图，并复用现有文件预览对照原 PDF 页；
3. 从候选知识项精确跳转到其引用的表格和单元格；
4. 对进入已接受知识项的表格做一次表级结构确认；
5. 复用现有发布 dry-run 展示最终阻断和回归信息；
6. 解析失败时复用“上传为当前文档的新版本”，不新增重跑 API。

Phase C 可以作为一个目标模式任务一次开发、一次 review、一次合并。真实 MinerU 调用和临床文档验收仍是后续 T11，不并入本阶段。

## 1. 用户完成后的实际流程

管理员进入：

```text
/document-distillation/documents/{document_id}
```

完整流程为：

1. 页面明确区分当前已发布版本与当前正在审核的 run；存在多个 run 时可切换；
2. 在“覆盖审核”页看到总单元数、已完成数、阻断数和表格数；
3. 按“待处理/全部”和“正文/表格”筛选 coverage units；
4. 对普通单元批量确认“已提取 / 无可提炼知识 / 有理由排除”；
5. 点击 table/row/cell 单元，查看结构化表格；
6. 打开原 PDF 对应页，核对合并单元格、表头路径和内容；
7. 表格结构正确则做一次表级确认；结构不一致则立即转为发布阻断；
8. 对该表仍未终态的 caption/footnote/row/cell 一次选择并明确处理为“无可提炼知识”或“有理由排除”；
9. fast parser 产生的假表格可标记 `not_a_table`，父表和全部子单元一起终态化，避免永久阻断；
10. 从内容审核中的表格候选直接跳回对应表格，并高亮引用单元格；
11. coverage 完整、内容审核完成后，继续使用现有 publish dry-run 和发布动作。

页面不能把“新 run 正在审核”表现为“已经替代 current version”。

## 2. 已核实基线

### 2.1 已有后端能力

- `GET /document-distillation/runs/{run_id}/coverage`
  - 已返回 DB source coverage；
  - 已返回 table summaries；
  - 传 `table_id` 时已返回结构化 table preview。
- `PUT /document-distillation/runs/{run_id}/coverage`
  - 已支持批量写；
  - 已使用 live `coverage_state_hash` 乐观锁。
- `apply_coverage_updates()`
  - 内部已支持 `spot_check_decision`；
  - candidate item IDs 已由系统生成。
- `GET /document-distillation/runs/{run_id}/review-items`
- `GET /document-distillation/runs/{run_id}/review-items/{item_id}/evidence`
- 发布 dry-run 已返回 coverage blockers、投影预览和跨版本回归信息。
- intake 已支持传入已有 `document_id`，可以创建同一文档的新 run。
- 后端解析器已支持 `mineru_table_first`，但当前前端 intake 尚未提供该选项。
- 文件资料库已有 PDF 预览、页码跳转和 `getLibraryFile()`，无需新增 MinerU 图片资产链。

### 2.2 已有前端能力

- 文档页已有概览、内容审核、问题反馈、版本与使用四个 tab；
- 概览页已有最小 coverage blocker 处理入口；
- 内容审核页已有发布前 coverage 检查和发布 dry-run；
- 当前缺口是集中 coverage 审核、完整表格查看、原 PDF 页对照和表格证据跳转。

## 3. 范围

### 3.1 本阶段包含

- 新增“覆盖审核”tab；
- 新增 `DocumentCoverageReview`；
- 新增 `DocumentTableViewer`；
- 复用现有 coverage GET 和单表 table preview；
- 扩展现有 coverage PUT，允许表级结构确认与结构错误阻断；
- 发布门要求被已接受知识项引用的表格已经完成表级结构确认；
- workspace run 增加 `source_file_id/parse_strategy`；
- 复用现有 Library PDF preview 对照表格所在页；
- review item summary 只增加 `has_table_source`；
- 内容审核增加来源类型标识和精确跳转；
- 文档页增加简单 run 选择器；
- intake 增加 `mineru_table_first`，并允许从当前文档页预选“作为此文档的新版本”；
- 后端、前端和真实 DOM 回归测试；
- Phase C closeout。

### 3.2 明确不做

- 不新增数据库表或字段；
- 不重做 Phase A 的解析、IR、coverage 生成；
- 不重做 Phase B 的发布、投影、检索主链；发布侧只增加 table confirmed 条件；
- 不新增 coverage-units、tables、spot-check、publish-readiness 等平行 API 族；
- 不新增 table image endpoint，不传输或持久化 MinerU ZIP 内裁切图；
- 不新增 same-source rerun API；
- 不做 row/cell 级持久化 spot-check；
- 不要求用户逐个勾选表格子单元；只复用现有批量 coverage PUT 一次终态化选定表格的未完成子单元；
- 不做后端 table row pagination 或虚拟表格引擎；
- 不提供表格内容编辑器；
- 不渲染 MinerU HTML，不建设 HTML sanitizer；
- 不建设通用审计、告警、指标或历史快照平台；
- 不调用真实外部 MinerU；
- 不声称完成 T11 或临床效果验收。

## 4. 最小设计

### 4.1 直接复用 coverage GET

保留：

```text
GET /document-distillation/runs/{run_id}/coverage
```

现有响应已经包含：

- 全量 `source_coverage.units`；
- table summaries；
- `table_id` query 对应的一张完整结构化表格；
- table/row/cell 的 exact IDs。

前端扩展 `DocumentSourceCoverageUnit.source_ref` 类型，补齐已有的：

- `row_id`
- `row_index`
- `cell_ids`

表格单元状态由前端使用 `table_id/row_id/cell_ids` 从全量 ledger 映射，不向 table preview 重复复制 coverage 状态。

单表全部 cells 继续一次返回：

- `<=200` 行时直接完整渲染；
- `>200` 行时先显示 caption、页码、行列数和“显示完整表格”按钮；
- 用户明确点击后一次完整渲染，不做截断表格，避免 rowspan 跨边界错位；
- 不新增后端分页。

### 4.2 原文对照复用现有 PDF 预览

`DocumentWorkspaceRun` 增加：

- `source_file_id`
- `parse_strategy`

表格查看器按 table `page_no` 调用：

- `getLibraryFile(source_file_id)`
- `LibraryFilePreviewDialog`
- `PdfPageViewer`

给 `LibraryFilePreviewDialog` 增加可选 `initialPage`，打开时直接显示表格对应页。页码初始化 effect 必须依赖：

```text
[open, file?.file_id, initialPage]
```

并在 `!open` 时直接返回。effect 函数体必须执行：

```text
setPageNumber(initialPage ?? 1)
setPageInput(String(initialPage ?? 1))
setNumPages(null)
```

`initialPage` 通过本地 `pageNumber` state 传给 `PdfPageViewer`，不增加另一条直通状态。禁止只改依赖数组或沿用 `setPageNumber(1)`，否则首次打开非第 1 页和同一 PDF 先后打开不同页都会显示错误。

当前 `PdfPageViewer` 使用 iframe `#page=`，`numPages` 为 null，越界页码交由浏览器处理；本阶段不为此新增 PDF 页数探测或 clamp。

不使用 `document_ir.image_sources`，不新增 table image endpoint，也不改 ocr-adapter 的二进制资产合同。MinerU 裁切图留到真实使用证明 PDF 页对照不足之后再讨论。

### 4.3 复用 coverage PUT 做表级结构确认

保留：

```text
PUT /document-distillation/runs/{run_id}/coverage
```

`SourceCoverageUpdate` 将现有字段改为按需提交，但必须保持严格 Literal：

```python
coverage_status: Optional[
    Literal["extracted", "no_eligible_knowledge", "excluded_with_reason"]
] = None
spot_check_decision: Optional[
    Literal["confirmed", "structure_mismatch"]
] = None
```

`candidate_item_ids_json` 不进入 request model，`extra="forbid"` 保持不变。

实现要求：

- 使用 `model_dump(exclude_unset=True)`，未提交字段不得被默认值覆盖；
- 每条 update 至少包含 `coverage_status` 或 `spot_check_decision`，空更新直接拒绝；
- `needs_human_review/parse_failed` 只能由服务端根据 `structure_mismatch` 或解析结果写入；
- candidate item IDs 继续只读，API 不接受客户端修改；
- `spot_check_decision` 只允许写在 `unit_type=table`，不建设 row/cell 级 spot-check；
- `confirmed` 只允许 `document_tables.structure_status=="structured"`；placeholder/needs_human_review/parse_failed 均不能直接确认，其中 fast needs_human_review 真表格应重跑 `mineru_table_first`，假阳性才走 `not_a_table`；
- `confirmed` 记录 reviewer/timestamp，但不改变该表原有 coverage status；
- structured table parent 不开放客户端直接写终态 coverage status，始终由子单元派生；客户端只提交 confirmed、structure_mismatch 或子单元终态；
- `force_derive_table_unit_ids` 必须根据 update 应用后的持久化 ledger 现值计算：所有 `spot_check_decision=="confirmed"` 的 table 都是候选，不能只看本批是否提交 spot；
- 本批显式提交了 table `coverage_status/reason`，或本批是 `structure_mismatch` 的 table 进入 `preserve_table_unit_ids`，并从 force derive 中排除；
- `_derive_table_parent_states()` 中 preserve 优先于 force derive；force derive 只越过 `reviewed_by/reviewed_at` 跳过逻辑。这样跨 PUT 的 confirmed table 在后续子单元终态化时仍会重新派生，又不会覆盖显式人工状态；
- `structure_mismatch` 必须在同一次写入中将对应 table unit 改成：

```text
coverage_status = "needs_human_review"
reason = "table_structure_mismatch"
```

- mismatch 必须被 Phase B 发布门识别为 blocker；
- table-level confirmed 只确认结构，不自动把未审核子单元声明为“无知识”；
- table viewer 提供“选择本表全部未终态单元”，前端从已加载 ledger 找出同 `table_id` 的 caption/footnote/row/cell：
  - 已经 `extracted` 的 cited 子单元保持不动；
  - 其余由用户明确选择 `no_eligible_knowledge` 或 `excluded_with_reason`；
  - 选择 `excluded_with_reason` 时必须先填写一个非空 reason，并将该 reason 放入每条 child update；
  - 与 table confirmed 一起通过现有批量 coverage PUT、同一个 `expected_coverage_state_hash` 提交；
  - 不新增 API 或服务端隐式内容判断。
- 已接受知识项的 `source_refs` 中出现 `table_id` 时，该 table unit 必须 `spot_check_decision="confirmed"` 才允许发布；
- 没有被已接受知识项引用、且已人工终态为 `no_eligible_knowledge/excluded_with_reason` 的表格不要求额外 confirmed；
- `referenced_table_ids` 固定取自 `source_coverage.units` 中 `coverage_status=="extracted"` 且 `source_ref.table_id` 非空的单元；在 `extracted_ids ⊆ mapped_ids` 验证通过后，这些表即对应本次已批准知识覆盖；
- table confirmed 发布门必须放在 `build_approved_source_grounding_candidates()` 和 `extracted_ids ⊆ mapped_ids` 验证之后，与 approved mapping 校验同段执行；复用本次发布已加载的 `source_coverage.units`，不得塞入早期 DB coverage gate；
- 门必须位于 dry-run/apply 共用的发布函数中；referenced table 缺少对应 table unit 或其 `spot_check_decision!="confirmed"` 时 fail-closed；
- `referenced_table_ids` 为空时不要求 confirmed，纯段落文档和不走该 V2 发布路径的 legacy version 不受影响；
- PUT handler 必须按 `parse_run_id + table_id` 查询 `document_parse_runs.parse_strategy` 与 `document_tables.structure_status`，不得只看 coverage ledger；
- 当 parse strategy 为 fast，且 structure status 是 `placeholder` 或 `needs_human_review` 时，人工确认假表格允许写：

```text
coverage_status = "excluded_with_reason"
reason = "not_a_table"
```

- `not_a_table` 级联必须由服务端在校验 parse strategy/structure status 后展开，不能依赖前端枚举子单元；
- 服务端在同一乐观锁事务内，把父 table 及该 `table_id` 的 caption/footnote/row/cell 全部写成 `excluded_with_reason/not_a_table`，不能只改父表；
- `structured` 和 `parse_failed` 一律拒绝 `not_a_table`；真正解析失败不能通过其他人工动作伪装成成功；
- stale `expected_coverage_state_hash` 继续返回 409。

不新增单独 spot-check endpoint。

### 4.4 Review item 只补结构定位

扩展现有 review item summary，增加：

- `has_table_source: bool`

列表接口不返回 quote、完整 cell text 或原始 HTML。

`has_table_source` 只按 item `source_refs` 是否存在非空 `table_id` 计算，不依赖不稳定的 `source_type` 字符串。

用户从内容审核点击“查看表格”后进入：

```text
?tab=coverage&table={table_id}&item={item_id}
```

`DocumentCoverageReview` 再调用现有 evidence endpoint，从 `source_refs.table_id/cell_ids` 得到 exact 高亮集合。不得通过候选文字搜索表格。

### 4.5 前端只新增两个主体组件

#### `DocumentCoverageReview.tsx`

- 展示 terminal/total、blocker count、table count；
- 只提供“待处理/全部”和“正文/表格”两个筛选；
- 默认 blockers 在前，其余按页码排列；
- 支持多选和批量调用现有 coverage PUT；
- `parse_failed` 不允许人工标记为通过；
- placeholder/假表格可快捷选择 `not_a_table`；
- 可一键选择当前表全部未终态 caption/footnote/row/cell，再由用户明确选择统一终态；
- 点击表格相关 unit 打开 table viewer；
- 409 后提示数据已变化、重新加载 ledger 并清空选择。

#### `DocumentTableViewer.tsx`

- 使用 `cells[]` 生成 React table；
- 支持 `rowspan/colspan/header_path`；
- 显示 coverage 状态颜色和图例；
- 高亮候选 item 引用的 exact cells；
- 提供“查看原文第 N 页”，复用现有 PDF preview；
- 只支持表级“结构正确 / 结构错误”；
- `<=200` 行完整渲染；`>200` 行先折叠，用户点击后完整渲染，不截断 rowspan。

### 4.6 对现有页面做小改动

文档页：

- 增加“覆盖审核”tab；
- 读取 `run`、`table`、`item` query 参数；
- 默认选择最新 run；
- 多个 run 时提供简单 Select；
- `run` 必须存在于 `detail.runs`，非法值回落最新 run；
- 切换 run 时清除旧 `table/item` 参数；
- 同时显示当前已发布版本与当前审核 run，未发布 run 不得表现为已替代 current。
- current version 的 version/run identity 只读取 `detail.current_version.version_id/run_id`；禁止使用 detail 接口未填充的 `detail.document.current_version_id/current_run_id`。
- 现有 page 向 `DocumentContentReview.currentVersionId` 传入的 `detail.document.current_version_id` 必须改为 `detail.current_version?.version_id`，让发布乐观并发校验真正生效。

内容审核：

- 使用 `has_table_source` 增加 paragraph/table 来源 badge；
- 表格候选显示“查看表格”；
- 继续复用现有发布区和 publish dry-run，不增加 readiness 面板或重复摘要。

概览：

- 保留当前最小 blocker 操作；
- 完整处理引导至“覆盖审核”；
- 解析策略和表格数量放在覆盖审核页，不新增概览技术指标。

### 4.7 解析恢复复用 intake

不新增 rerun API。

扩展现有 `DocumentDistillationIntakeDialog`：

- parse strategy 增加 `mineru_table_first`；
- 从当前文档页打开时预选当前 `document_id`；
- 默认选择 `mineru_table_first`；
- 仍要求用户重新选择源文件；
- 非 fast 解析继续要求明确 OCR 传输授权；
- 成功后创建新 run，旧 run 和 current version 保持不变。

“同源文件一键重跑”只有在 T11 证明重复上传明显妨碍真实操作时再单独讨论。

## 5. 实施任务

### C1｜后端最小接线

- workspace run 返回 `source_file_id/parse_strategy`；
- review item summary 增加 `has_table_source`；
- coverage PUT 只开放表级 `confirmed/structure_mismatch`；
- force derive 按 ledger 中持久化 confirmed 计算，跨多次 PUT 生效；本批显式 table 状态仍优先 preserve；
- 复用批量 coverage PUT 一次终态化选定表格的剩余子单元；
- 服务端展开 fast placeholder/needs_human_review 假表格的父子级联 `not_a_table`，structured/parse_failed 拒绝；
- table confirmed 发布门放在 approved mapping 校验之后；
- 更新既有 Phase B publish fixtures，为被引用表补 confirmed table unit；禁止为了保留旧 fixture 而弱化 fail-closed 门；
- 保持 coverage GET/table preview 和旧 coverage PUT 行为兼容；
- 不新增 endpoint、schema 或图片资产处理。

### C2｜结构化表格查看器

- 实现 `DocumentTableViewer`；
- 完成合并单元格、表头、状态和 exact cell 高亮；
- 复用 Library PDF preview 跳到来源页；
- 完成 table-level confirmed / structure mismatch；
- 支持选择本表全部未终态子单元；
- 大表只做“显示完整表格”，不截断渲染。

### C3｜集中 Coverage 审核

- 实现 `DocumentCoverageReview`；
- 接入两个简单筛选、排序、多选和批量更新；
- 接入 table viewer；
- 处理 optimistic-lock 409；
- 接入 URL run/table/item 定位；
- 接入 `not_a_table`。

### C4｜现有页面接线

- 文档页增加 coverage tab；
- 文档页增加简单 run 选择器并区分 current version / review run；
- 内容审核增加来源 badge 和表格跳转；
- run 参数校验、切换时清理 table/item，并只用 `detail.current_version` 表示 current；
- `LibraryFilePreviewDialog` 支持可重复生效的 `initialPage`；
- intake 增加 `mineru_table_first` 和当前文档预选；
- 概览与发布区只复用现有能力，不新增面板。

### C5｜测试与 Closeout

- 后端单元/API 测试；
- 前端 helper 与真实 DOM 测试；
- TypeScript 和 production build；
- 生成：

```text
tasks/document-distillation-source-coverage-table-ir-phase-c-closeout-2026-07-16.md
```

closeout 只记录代码、fixture、测试和数量结果，不记录真实文献正文或图片。

## 6. 测试门

### 6.1 后端

至少覆盖：

- workspace run 返回正确 `source_file_id/parse_strategy`；
- review item `has_table_source` 只按 exact `source_refs.table_id` 计算；
- confirmed 只允许 table unit；
- 只有 structured table 可 confirmed，placeholder/needs_human_review/parse_failed 拒绝；
- confirmed 不改变 table coverage status；
- confirmed 单独 PUT、子单元在后续独立 PUT 终态化时，父表仍能按持久化 confirmed force derive 为终态；
- 本批显式 table coverage status 或 structure mismatch 不会被 force derive 覆盖；
- structure mismatch 原子生成 table blocker；
- 结构化表把剩余子单元批量终态化并 confirmed 后 `coverage_complete=true`；
- 发布门在 approved mapping 后执行：被已接受知识项引用的表格未 confirmed 时失败，confirmed 后通过；
- 被引用 table unit 缺失时 fail-closed；
- 纯段落文档和 legacy 路径不被 table confirmed 门误伤；
- fast placeholder `not_a_table` 父子级联后可完成 coverage；
- fast needs_human_review 且带 row/cell 的假表格，父子级联后不残留 blocker；
- structured/parse_failed 表拒绝 `not_a_table`；
- candidate item IDs 不能由 API 修改；
- 客户端不能直接提交 `needs_human_review/parse_failed`；
- stale hash 409，fresh hash 写入成功且 hash 改变；
- 旧 coverage GET/PUT 行为不回归。

table confirmed 是预期语义变更。必须同步更新现有 `test_document_distillation_phase_b_publish.py` 等 fixture：

- 为被已接受项引用的表补一个 `spot_check_decision="confirmed"` 的 table unit；
- fixture 更新后 Phase B 测试应全绿；
- 禁止通过“找不到 table unit 就放行”等方式弱化新门。

建议新增聚合套件：

```text
backend/tests/unit/test_document_distillation_phase_c_review_workbench.py
```

同时回跑 Phase A/Phase B 的 coverage、publish 和 API 测试。

### 6.2 前端

新增一个真实 DOM 主流程：

```text
frontend/src/components/document-distillation/DocumentDistillationPhaseC.dom.test.tsx
```

至少覆盖：

1. 进入 coverage tab 并切换 review run；
2. 筛选 blocker；
3. 批量处理普通 coverage units；
4. 假表格标记 `not_a_table`；
5. 打开表格并渲染 rowspan/colspan；
6. 从 item 跳转并高亮 exact cells；
7. 首次打开表格即落到非第 1 页的 `initialPage`，page input 同步；
8. 同一 PDF 先打开第 3 页表格、关闭后再打开第 5 页表格，第二次仍跳到第 5 页且 page input 重置；
9. 选择本表全部未终态子单元并批量终态化；
10. table-level confirmed；
11. structure mismatch 显示发布阻断；
12. 超过 200 行时先折叠，点击后完整渲染且 rowspan 不被截断；
13. 非法 run 回落最新，切 run 清除 table/item；
14. 409 后刷新并清空选择；
15. current version 只来自 `detail.current_version`，与 review run 文案不混淆。

最后执行：

```bash
cd frontend
npx tsc --noEmit --pretty false
npm run build
```

## 7. Hard Stops

出现以下任一情况不得视为 Phase C 完成：

1. 新建与现有 coverage/table/readiness 重复的 API 族；
2. 浏览器渲染 raw MinerU HTML；
3. 为 MinerU 裁切图新增二进制资产传输、图片 endpoint 或持久化系统；
4. 建设 row/cell 级持久化 spot-check；
5. table `confirmed` 被记录但发布门完全不消费；
6. placeholder/needs_human_review/parse_failed table 可被直接 confirmed；
7. force derive 只在提交 confirmed 的同一批 PUT 生效，导致后续独立子单元 PUT 后父 table 永久 pending；
8. 表级操作后 caption/footnote/row/cell 仍残留 pending/needs_human_review；
9. `structure_mismatch` 只做提示、不形成发布 blocker；
10. 假表格 `not_a_table` 只改父表不级联子单元，或 structured/parse_failed 能被人工伪装放行；
11. API 允许客户端改 `candidate_item_ids_json`，或直接提交 `needs_human_review/parse_failed`；
12. 用标题、caption 或文字相似度定位 table/cell；
13. 截断表格导致 rowspan/colspan 错位；
14. 新增后端表格分页、虚拟表格引擎或复杂筛选系统；
15. 非法 run 可加载其他文档数据，切 run 后仍保留旧 table/item；
16. new run 覆盖旧 run，或未发布就表现为替代 current version；
17. 使用 detail 接口未提供的 `document.current_version_id/current_run_id` 判断 current；
18. 为保留旧 Phase B fixture 而在 table unit 缺失时放行 confirmed 门；
19. initialPage effect 仍固定写 page 1，或未同步重置 page input；
20. 为本阶段新增 schema、审计平台、指标平台或通用表格编辑器；
21. 把合成 fixture 验证表述成真实 MinerU/T11 已通过。

## 8. 最小完成定义

Phase C 完成必须同时满足：

- 管理员可在独立 coverage tab 查看和批量处理全部 coverage units；
- 页面能明确选择当前审核 run，并与 current version 区分；
- 表格可按结构查看，并能打开原 PDF 对应页；
- 被已接受知识项引用的 structured table 必须完成 table-level confirmed；未证明结构的表不能直接确认；
- 表格剩余非终态子单元可在一次明确批量操作中收口；无论 confirmed 与子单元更新同批还是分批提交，父表都能正确派生终态；
- 结构错误会阻断 Phase B 发布；
- fast 假表格可通过父子级联 `not_a_table` 解除阻断，structured/parse failure 不可伪装放行；
- 内容候选能 exact 跳转并高亮引用 cells；
- 大表不做截断渲染；用户明确选择后显示完整表格；
- 同一 PDF 多次打开不同表格时，每次都跳到正确来源页；
- 解析恢复复用当前 intake 创建新 run；
- Phase A/Phase B fixtures 按新 confirmed 语义更新后，关键回归、Phase C 后端测试、DOM 测试、tsc、build 全绿；
- 未新增 schema、重复 API、MinerU 图片资产链或后端分页；
- closeout 已落盘。

## 9. Phase C 之后

下一步只剩 T11 真实验收：

1. 重建并启动最新 OCR adapter 和全栈；
2. 使用 `mineru_table_first` 真实解析目标 PDF；
3. 检查正文覆盖、表 1-7 结构、原 PDF 页对照和 coverage 工作流；
4. 完成人工审核与发布；
5. 用 Default Agent 和文档会话验证孕期用药等目标问题可检索、可引用；
6. 固化结构-only 验收报告与 SHA256。

T11 的真实结果不得提前由 Phase C 的合成 fixture 代替。
