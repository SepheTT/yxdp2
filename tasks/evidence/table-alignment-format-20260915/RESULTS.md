# 表格对齐格式误判修复

状态：本地修复完成，验证通过；未提交、推送、部署或激活线上解析结果。

## 目标和因果链

修复会话 `476ec4b9-d496-45f6-b1f9-b1069d66ac40` 所用 PPI 文档中，OCR 显示格式导致表格对齐误判、整页有效证据被排除的问题。完成条件是：原始 PDF 与已保存 OCR 重放时，不再误排除页面；三个问题需要的表格和段落进入有效 Projection v3 片段；保留数字、单位、脚注及错页校验。

原始 OCR 已含所需内容，但对齐键未解码完整的字面量 `\text{...}` 及 `^*`。例如 `20 \text{ mg}^{\text{a}}` 被当作含命令名的字符串，与 PDF 的 `20 mga` 不一致。三处单元格误判触发整页隔离，同时排除了同页正文。此次修改仅在对齐比较中处理这两种已验证的显示形式，原始 OCR 和证据正文不被改写。

线上旧解析排除了第 2、4、6 页。当前主干已修复第 6 页涉及的 `\geqslant`，但旧解析不会自动重算；本次以当前主干重放时，第 2、4 页仍被误排除。本修复消除余下误判，旧文档仍需经正式单文件重新解析生成新版本。

## 变更与验证

- 基线：`68f960c0d305ae6402b532b335b049de06eff499`。
- 分支：`codex/fix-table-alignment-format`，位于独立 worktree，主工作区未改动。
- 生产变更：`document_parse_orchestrator_service.py` 中 2 条格式处理语句及注释。
- 定向单元测试：45 项通过，包括格式等价、数字/单位/脚注保留、未知或损坏语法保留、错页仍隔离，以及既有页面安全测试。
- 真实 PDF / 已保存 OCR 离线重放：校验 171 个表格单元，阈值保持 0.90；被排除页从 `[2, 4]` 变为 `[]`。
- 离线 Projection v3 通过结构校验；片段从 112 增为 170。表 3-1 的六种药物行、第 4 页注射剂段落、第 6 页溃疡疗程段落均进入可读片段。
- 原始 OCR 校验和保持一致；没有模型/OCR调用、数据库写入、向量写入或生产激活。

这是保存 OCR 经解析校验、Document IR、结构标注及 Projection v3 的离线重放，跳过可选视觉增强。它不代表新 OCR、生产索引激活或聊天端到端实测已完成；170 是离线片段数。

单元测试命令（项目 Python 环境）：

```sh
PYTHONPATH=backend PYTHONDONTWRITEBYTECODE=1 python -m unittest \
  backend.tests.unit.test_document_parse_orchestrator_service \
  backend.tests.unit.test_document_table_page_safety_service -v
```

离线复现命令（从仓库根运行，提供原始 PDF 与已保存 OCR）：

```sh
PYTHONPATH=backend PYTHONDONTWRITEBYTECODE=1 python \
  tasks/evidence/table-alignment-format-20260915/replay.py \
  --pdf /path/to/source.pdf --raw-ocr /path/to/raw_ocr_payload.json \
  --output-dir /path/to/scratch-output
```

## 来源

- 文档：`47ca2b2f-e916-46ea-842e-dbdceb5456a0`。
- 文件：`5a4c4518-c663-4c23-af1b-c03bdc6d7b08`。
- 旧解析：`prun_57be94a140cf2cbd1b9bfe8e91915f59`。
- 旧投影：`drp_8f169eaf98362b50ad70635fe63afeda`，95 个片段，排除第 2、4、6 页。
- PDF SHA-256：`fab9244578f6537ba9a63847dcd6bf7b5f9e3798af6e697ae11ba9f5a08702d5`。
- OCR 文件 SHA-256：`eebcb5d441a73615ef5620e8f77dd820c5d0ca0e7dc9456a4ad2b966866915c0`。
- 机器可读结果：[replay-result.json](replay-result.json)。不将 PDF、完整 OCR 或完整离线投影复制进代码库。

## 后续边界

- **Now：** 本地修复、定向测试和原文离线重放已完成。
- **Later（线上生效必需）：** 发布修复后，调用现有 `POST /api/v1/library/files/5a4c4518-c663-4c23-af1b-c03bdc6d7b08/reprocess`，请求体 `{}`，保留解析策略并创建新解析版本。等待正式索引激活，检查页面收录，再实测原三问。旧会话回复和旧解析记录保留。
- **Not needed：** 降低对齐阈值、白名单放行页面、直接改旧排除回执、切换全局模型、批量重解析其他文档或改变页面隔离策略。
