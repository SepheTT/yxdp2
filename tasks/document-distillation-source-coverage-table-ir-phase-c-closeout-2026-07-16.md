# Document Distillation Table IR / Source Coverage Phase C Closeout

日期：2026-07-16

## 结论

Phase C 审核工作台代码已完成。实现沿用现有 coverage、table preview、intake、PDF preview 和 Phase B publish 主链，没有新增数据库 schema、平行 API、图片资产链或后端表格分页。

真实 MinerU 调用、目标临床 PDF 验收和 Default Agent 检索验收属于 T11，本 closeout 不声称完成。

## 已完成

- 文档工作台新增独立“源覆盖”tab、review run 选择和 URL `run/table/item` 定位。
- coverage 页面提供待处理/全部、正文/表格筛选，以及 terminal、blocker、table 统计。
- 普通 coverage unit 可批量提交 `no_eligible_knowledge` 或带原因排除。
- structured table 可确认结构或标记结构不一致；confirmed 可跨后续独立 PUT 继续触发表父单元派生。
- fast placeholder/needs_human_review 假表格可通过 `not_a_table` 服务端父子级联收口；structured/parse_failed 拒绝该动作。
- 表格 viewer 使用结构化 cells 渲染 rowspan/colspan/header path；大表先折叠，用户确认后完整渲染。
- 内容审核通过 evidence endpoint 的 exact `table_id/row_id/cell_ids` 跳转并高亮表格来源。
- PDF 预览支持可重复生效的 `initialPage`，同一文件重新打开不同页时同步重置 page number 和 page input。
- 现有 intake 支持 `mineru_table_first`，文档页重跑默认绑定当前 document，并继续要求重新选择文件和 OCR 授权。
- 被已接受知识引用的表格必须 confirmed 才能发布；缺少 table unit 时 fail-closed。前端发布按钮使用同一口径。
- Phase B 表格发布 fixture 已补 confirmed table unit，没有放宽发布门。

## 主要文件

后端：

- `backend/app/api/v1/document_distillation.py`
- `backend/app/services/document_source_coverage_service.py`
- `backend/app/services/document_distillation_publish_service.py`
- `backend/app/services/document_distillation_workspace_service.py`
- `backend/app/services/document_distillation_pipeline.py`
- `backend/tests/unit/test_document_distillation_phase_c_review_workbench.py`
- `backend/tests/unit/test_document_distillation_phase_b_publish.py`

前端：

- `frontend/src/components/document-distillation/DocumentCoverageReview.tsx`
- `frontend/src/components/document-distillation/DocumentTableViewer.tsx`
- `frontend/src/components/document-distillation/DocumentContentReview.tsx`
- `frontend/src/components/document-distillation/DocumentDistillationIntakeDialog.tsx`
- `frontend/src/components/library/LibraryFilePreviewDialog.tsx`
- `frontend/src/app/(admin)/document-distillation/documents/[documentId]/page.tsx`
- `frontend/src/components/document-distillation/DocumentDistillationPhaseC.dom.test.tsx`
- `frontend/src/components/library/LibraryFilePreviewDialog.initialPage.dom.test.tsx`

## 验证结果

后端定向回归：

```text
121 tests passed
```

覆盖：

- Phase A IR / source coverage；
- parse orchestrator；
- Phase B publish / projection；
- Phase C review workbench；
- document distillation API；
- document distillation pipeline。

前端：

```text
DocumentDistillationCoverageFlow DOM test: passed
DocumentDistillationPhaseC DOM test: passed
LibraryFilePreviewDialog initialPage DOM test: passed
TypeScript noEmit: passed
Next.js production build: passed
```

DOM 流程覆盖普通 coverage 批量写、409 刷新清参、structured table confirmed、跨 PUT 子单元收口、假表 `not_a_table`、exact cell 高亮、大表完整展开、未确认引用表发布阻断，以及同一文件 page 3 -> page 5 的预览重置。

运行态 sanity：

- Phase C backend/frontend 在独立 `8100/3100` 端口健康启动；
- 文档页、coverage tab、review run 和 rerun 入口可见；
- 使用结构化合成响应检查 desktop/mobile 布局，未发现控件重叠或表格截断。

## 未包含

- 不包含真实 MinerU 外部调用。
- 不包含目标 PDF 表 1-7 的人工临床验收。
- 不包含真实发布后 Default Agent / 文档会话检索验收。
- 不包含 MinerU 图片裁切资产或表格图片 endpoint。

上述事项按主计划进入 T11。
