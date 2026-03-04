# 诊断：Chat 界面 Skills 选择框无法执行技能

**日期**: 2026-03-05
**状态**: 待修复
**优先级**: 中

## 问题描述
在 `/chat/[sessionId]` 页面，用户从 skills 选择框中选中技能（如 `pdf-text-extractor`），模型始终回复"无法使用该技能"。

## 根本原因

Skills 选择框只是 UI 外壳，skill 执行链路从未实现。

### 数据流断点

```
前端选择 skill → 拼成纯文本放入输入框 → 作为普通聊天内容发送 → LLM 只有 2 个工具，无法执行任何 skill
```

| 断点 | 文件 | 说明 |
|------|------|------|
| 前端只做文本拼接 | `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx:340-344` | 选中 skill 后仅拼字符串 `setInput(prompt)`，不传 skill 元数据 |
| Schema 无 skill 字段 | `backend/app/schemas/chat.py:19-23` | `SendMessageRequest` 只有 content, client_message_id, file_ids |
| LLM 无执行工具 | `backend/app/llm/chat_tools.py:17-63` | 只有 `search_knowledge_base` + `list_review_skills`，没有 execute_skill |
| System Prompt 未引导 | `backend/app/api/v1/chat.py:52-63` | 只提到搜索知识库和列出技能，不知道怎么执行技能 |

## 修复方向

### 方案 A：添加 skill 执行工具（完整方案）
1. 前端：选中 skill 后将 `skill_id`/`skill_code` 作为元数据随消息发送
2. Schema：`SendMessageRequest` 添加 `skill_id` 可选字段
3. 工具：`CHAT_TOOLS` 添加 `execute_review_skill` 工具 + executor
4. System Prompt：告知 LLM 如何使用技能执行工具

### 方案 B：注入 skill 上下文到 system prompt（轻量方案）
- 选中 skill 后，后端将 skill 的规则/提示词注入到 system prompt
- LLM 直接基于 skill 内容进行审查分析，无需新增工具
