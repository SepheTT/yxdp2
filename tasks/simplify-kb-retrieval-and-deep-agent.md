# Plan: 简化 KB 检索 + 小灵通22 转 Deep Agent

## Context

General skill 执行时，default 模式新增了 `_retrieve_kb_context` 做 KB 检索注入。但为了处理结构化 CSV 数据（外键关联），函数变得过于复杂（全量注入、缺失文档补充等）。

经讨论确认：
- **Default 模式 + KB**：适合大文档 RAG（指南、规范），hybrid search 足够
- **Deep Agent 模式**：适合结构化数据（CSV 多表关联），agent 可写代码做 join
- 小灵通22 的 CSV 多表查询需求应该用 deep agent，不应该靠 RAG 硬塞

---

## Task 1: 简化 `_retrieve_kb_context` ✅

**文件**: `backend/app/services/general_task_service.py`

### 改动

- [x] 删除 `_KB_CONTEXT_MAX_CHARS = 40_000` 常量
- [x] 删除缺失文档补充逻辑（`missing_doc_ids`、`补充_rows`、raw SQL query against `retrieval_chunks`）
- [x] 保留核心流程：`list_bound_doc_ids_for_skills` → `search_kb_hybrid(top_k=20)` → 格式化输出
- [x] 每个 chunk 截断 800 字符，最多 30 个 section
- [x] 保持 best-effort（never raises）
- [x] 语法检查通过

---

## Task 2: 小灵通22 转 Deep Agent ✅

**skill_id**: `5179985f-d21e-46e5-9bb1-1b7a60ef8d85`

### 完成项

- [x] 通过 API 创建新版本并发布（version_id: `5478a0f4-d601-481f-ba1f-7bf290a5443d`）
  - runtime_mode: `deep_agent`
  - agent_policy: `{ sandbox_image: "skill-runtime:latest", allow_code_execution: true, max_steps: 12 }`
- [x] Preflight 通过，runtime_status = `ready`
- [x] System prompt 改写为 deep agent 指令（读取 /input CSV、pandas join）
- [x] 现有文件绑定自动生效，无需改动

### 测试结果

| 测试用例 | 结果 |
|---|---|
| "谁在新兴楼213室" | ✅ 正确返回：基建处、联系人刘红岩、电话18560080355 |
| "医务处人员信息" | ✅ 正确返回 6 位联系人完整信息（吕怡静、张永媛、汪彤、董辉、赵丽霞、陈甜甜） |
