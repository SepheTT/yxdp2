---
agent: Claude Code
timestamp: 2026-02-25T23:50:00+08:00
---

# Cowork Bridge

## Session Summary

本次会话对药学点评系统 (yxdp2) 执行了一次全面的 code review 并修复了所有已确认的问题。工作分为三个阶段：

**阶段一：实施修复计划。** 根据 Codex + Claude 交叉 code review 报告确认的 13 个问题（F-04、F-14 不成立），按 PR-1 到 PR-5 的优先级依次实施修复。涵盖枚举统一 (P0)、状态机 warnings vs errors (P0)、retry 异步化 + Docker URL + SSE 线程安全 (P1)、N+1 查询消除 (P2)、KB 异步上传 + API 错误码分类 (P2)。

**阶段二：Code Review 二轮。** 对阶段一的修改启动了 3 个并行 reviewer agent（简洁性/DRY、功能正确性、项目规范），发现 3 个 Critical + 7 个 Important + 2 个 Low 问题。去重验证后（排除 2 个误报），修复了全部 C1-C3 和 I1-I6、L1-L2。

**阶段三：文档归档。** 将所有经验教训写入 `tasks/lessons.md`，将完成状态和 P3 待办项写入 `tasks/todo.md`，最终 squash 为单个 commit `5ad694b` 推送到 main。

## Key Changes

### 后端 — Graph 层
- `backend/app/graph/state.py` — 新增 `warnings: list[dict]` 字段
- `backend/app/graph/routers.py` — `is_insufficient_only` 同时识别 `"insufficient"` 和 `"insufficient_info"`
- `backend/app/graph/nodes/finalize_run.py` — errors 非空即 failed；errors/warnings 分别持久化到 error_text/warning_text
- `backend/app/graph/nodes/bind_evidence.py` — 可恢复降级写 warnings；删除 dead code errors 变量
- `backend/app/graph/nodes/run_skill_reasoning.py` — LLM fallback 失败写 warnings 而非 errors
- `backend/app/graph/progress.py` — MemoryProgressBackend 线程安全：(queue, loop) 元组 + call_soon_threadsafe；finally remove 加 ValueError 保护

### 后端 — Service 层
- `backend/app/services/review_service.py` — retry 改用 create_review_with_progress；evidence 批量查询用 ANY(%s)；counts 去除 legacy 双写；初始化 warnings=[]
- `backend/app/services/skill_service.py` — 单个 CTE + 双 ROW_NUMBER 窗口函数替代两次 DB 往返
- `backend/app/services/kb_service.py` — create_kb_document_async 延迟 parse 到 worker；create_task 加 done_callback；binding 失败加 logger.warning

### 后端 — API 层 + Schema
- `backend/app/api/v1/skills.py` — 提取 _raise_for_value_error helper 统一 ValueError → 404/422 映射
- `backend/app/core/database_pg.py` — 新增 warning_text 列 + 幂等 ALTER TABLE 迁移；导入 text

### 前端
- `frontend/src/lib/api.ts` — DoctorReport.counts 类型收紧为 canonical keys；DoctorReportItem.finding_type 扩展
- `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx` — 提取 isIssueFinding helper；counts 直接读 canonical；findingVerdictText 匹配新旧枚举

### 基础设施
- `docker-compose.yml` — NEXT_PUBLIC_API_BASE_URL 改为 http://localhost:8000/api/v1

### 测试
- `backend/tests/unit/test_phase1_workflow.py` — 更新 final_outcome 断言匹配修复后的正确行为

### 文档
- `tasks/lessons.md` — [NEW] 经验教训 + P3 备忘
- `tasks/todo.md` — 追加 code review 修复完成记录 + P3 待办

## Decisions Made

1. **不引入 fatal flag**：原计划用 `fatal: True` 区分致命/非致命错误，review 发现没有节点设置该 flag 导致死代码。最终回归简单方案：errors 非空 → failed，可恢复降级写 warnings。
2. **不做 legacy 双写**：后端 `_CANONICAL_TYPE` 已完成归一化，legacy counts 双写值永远等于 canonical 值，删除双写，前端直接读 canonical。
3. **Docker URL 用 localhost**：`NEXT_PUBLIC_*` 在 build 时 bake 进客户端 JS，必须用浏览器可达地址。生产环境应替换为实际域名。
4. **统一错误码策略**：service 层 `raise ValueError("xxx not found")` → API 层 helper 按消息内容映射 404/422，避免每个端点散落不同状态码。
5. **单个 CTE 替代两次查询**：skill 版本查询用双 `ROW_NUMBER` 窗口函数在一次 SQL 中获取 latest + published。

## Pending Tasks

- [ ] F-11 (P3): 时间字段从 `String` 迁移到 `TIMESTAMPTZ` — 分阶段双写迁移
- [ ] F-13 (P3): `review_service.py` 拆分为 `review_service` + `report_service` + `review_helpers`（当前 1100+ 行）
- [ ] F-15 (P3): 新接口遵循 REST 风格，旧接口保持兼容
- [ ] KB worker 端实现 parse → chunk → index 全流程（配合 create_kb_document_async 的 deferred parse）
- [ ] 生产部署时 docker-compose.yml 的 NEXT_PUBLIC_API_BASE_URL 需替换为实际域名

## Blockers & Notes

- **KB async 依赖 ARQ worker**: `create_kb_document_async` 现在插入 `parse_status=pending`，依赖 worker 的 `index_kb_document` job 完成 parse+index。如果 worker 未运行，会 fallback 到同步处理。
- **12 个测试全部通过**，前端 TypeScript 编译通过。
- **retry_review 的 conn 参数语义变化**: conn 只用于读取原始 run 数据，实际写入在 create_review_with_progress 内部的新连接中完成。

## Context

- **分支**: main（最新 commit: `5ad694b`）
- **远程**: https://github.com/SepheTT/yxdp2.git（已推送）
- **环境**: Python 3.9 + psycopg (PostgreSQL) + FastAPI + Next.js 14.2
- **LLM 模式**: 测试使用 `LLM_MOCK_MODE=true`
- **经验教训**: `tasks/lessons.md`
- **完整 TODO**: `tasks/todo.md`
