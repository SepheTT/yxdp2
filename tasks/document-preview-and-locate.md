# 文档预览与证据定位功能

> 本文档已被 `tasks/document-preview-and-evidence-locate-unified-spec.md` 取代。后续如与统一 spec 冲突，以统一 spec 为准；本文仅保留作早期需求草案记录。

## Context
审查结果页面的证据引用目前只显示截取的文本片段，无法跳转到原文档定位到具体段落。用户需要点击证据摘要即可打开原文档并定位到对应位置。

## 需求
- KB 文档（指南 PDF）：点击证据引用 → 在线预览 PDF → 定位到引用所在页码/段落
- 病历文档（case PDF）：同理
- 需要前端 PDF 预览组件（如 react-pdf）
- evidence 需携带 doc_id（当前只有 doc_title，需反查）

## 已有基础设施
- KB 文档下载 API：`GET /api/v1/kb/{doc_id}/download`（返回原始 PDF）
- files 表有 stored_path、original_name
- evidence 有 page_no、paragraph_id 可用于定位
- KB 文档通过 source_file_id 关联到 files 表

## 待开发
- 前端 PDF 在线预览组件
- evidence 中增加 doc_id 字段（retrieve_evidence 和 bind_evidence 需要传递）
- 预览页面的页码定位跳转
- 段落级高亮定位（可选，需要精确的字符偏移）

## 优先级
高 — 用户明确要求必须有此功能
