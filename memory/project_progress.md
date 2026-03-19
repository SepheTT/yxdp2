---
name: project_progress
description: 开发进度总览，包含已完成PR、当前分支状态、待开发任务
type: project
---

# 项目开发进度（2026-03-18 更新）

## 已合并 PR

| PR | 分支 | 内容 |
|----|------|------|
| #13 | feat/eval-skill-tool | eval_skill 工具：Skill Studio 内真实运行时测试 |
| #14 | feat/skill-resource-tree | 技能编辑器统一资源树面板 |
| #15 | feat/nsjail-sandbox | nsjail 沙盒后端（Docker fallback，Phase 1 代码迁移） |
| #16 | feat/artifact-interactive-ui | 交互式 Artifact UI（iframe 沙盒渲染） |

## 当前状态

- **main 分支**：包含所有已合并 PR
- **FEATURE_CHAT_ARTIFACTS**：默认 true（可设 false 紧急止损）
- **前端 Docker 构建问题**：node:20-alpine + tsx devDep 导致 SWC 不兼容，需用本地 dev server 或修 Dockerfile
- **nsjail**：Phase 1 代码已合并，Phase 0 PoC 需要 Linux 环境验证

## 关键计划文档

| 文件 | 状态 |
|------|------|
| tasks/eval-skill-studio-tool-plan.md | v14 终版 |
| tasks/skill-resource-tree-plan.md | v8 终版 |
| tasks/nsjail-sandbox-migration-plan.md | v12（Phase 0 PoC 待执行） |
| tasks/artifact-interactive-ui-plan.md | v17 终版 |

## Artifact UI 关键实现细节

- 后端：chat_artifact_service.py（提取/还原/摘要）
- 安全：sandbox="allow-scripts" + CSP default-src 'none' + 导航阻止
- 提取规则：open==1 && close==1，fenced code block 位置检测
- Placeholder：唯一 hash `[__artifact__{md5}:{type}:{title}]`
- LLM 历史：4k 截断摘要（防上下文膨胀 + prompt injection）
- Flag off 行为：UI 显示纯文本（restore_artifact_as_plaintext），LLM 用摘要
- 前端：只对 hasBackendArtifact 或 isLiveLatestAssistant 的消息解析
- 流式：isStreaming 时不解析，显示 `<pre>` 纯文本
