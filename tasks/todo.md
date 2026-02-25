# 架构风险点与演进计划

> 基于 2026-02-23 架构评估，按优先级排序。
> **2026-02-24 更新**：全部 10 项改进已实施完成。

---

## P0：并发模型（生产阻塞项）

### 1. PG 连接池化
- **现状**：~~每次请求/后台线程都 `psycopg.connect()` 新建连接，无池化~~ **已完成**
- [x] 替换 `psycopg.connect()` 为 `psycopg_pool.ConnectionPool`
- [x] 配置池大小（min=2, max=10，通过 `PG_POOL_MIN_SIZE/PG_POOL_MAX_SIZE` 环境变量）
- [x] 后台线程也从池中获取连接（`get_conn()` context manager）
- [x] `deps.py` 的 `get_db()` 改用池
- [x] `main.py` startup/shutdown 生命周期管理池

### 2. Worker 统一 + 进度 Redis 化
- **现状**：~~线程模式 + 内存进度存储~~ **已完成**
- [x] 进度存储抽象为 `ProgressBackend` 接口
- [x] 实现 `RedisProgressBackend`（pub/sub + hash 存储，TTL 600s）
- [x] 实现 `MemoryProgressBackend`（保留原有逻辑，Redis 不可用时 fallback）
- [x] `review_service.py` 线程模式改用 `get_conn()` 从池获取
- [x] 嵌套清理线程改为 `threading.Timer`
- [x] `worker.py` 添加 progress callback 支持

### 3. LLM Client urllib → httpx
- **现状**：~~LLM HTTP 调用使用 `urllib.request`，无连接复用~~ **已完成**
- [x] `_remote_response()` 从 `urllib.request` 改为 `httpx.Client`
- [x] 连接池复用（max_connections=8, max_keepalive=4）
- [x] 重试逻辑覆盖 timeout/5xx/ConnectError

---

## P1：检索质量与可靠性

### 4. KB 自动绑定增强
- **现状**：~~KB 绑定纯手动，遗漏绑定导致审查时 KB 检索为空~~ **已完成**
- [x] `publish_version()` 添加 KB 绑定检查，无绑定返回 warning
- [x] 新增 `recommend_kb_docs_for_skill()` 基于 FTS 关键词匹配推荐
- [x] 新增 `GET /skills/{skill_id}/kb-recommendations` API

### 5. 规则推理子分组拆分
- **现状**：~~所有规则一次性交给 LLM~~ **已完成**
- [x] 新增 `_split_large_groups()` 函数，`MAX_RULES_PER_LLM_CALL=8`
- [x] 大组自动拆分为子组并行调用
- [x] 保留原有 `ThreadPoolExecutor` 并行逻辑

### 6. 错误重试增强
- **现状**：~~节点异常无重试~~ **已完成**
- [x] Qdrant `_qdrant_request` 增加 3 次重试 + 指数退避
- [x] 4xx（非 429）不重试，5xx/429 重试
- [x] `retrieve_evidence` 单 finding 检索失败不终止批次

---

## P2：部署架构（规模化需求）

### 7. Dockerfile + docker-compose 完善
- **现状**：~~仅有基础设施容器~~ **已完成**
- [x] `backend/Dockerfile` — Python 3.11-slim, uvicorn 启动
- [x] `backend/Dockerfile.worker` — arq worker 启动
- [x] `frontend/Dockerfile` — Node 20 三阶段构建
- [x] `.dockerignore` — 排除无关文件
- [x] `docker-compose.yml` 新增 backend/worker/frontend 三个服务 + storage_data 卷

### 8. 文件存储抽象
- **现状**：~~上传文件直接写本地磁盘~~ **已完成**
- [x] 新增 `StorageBackend` ABC + `LocalStorageBackend` 实现
- [x] `files.py` 上传走 `get_storage().save()`
- [x] `skill_service.py` 导入源文件写入走 storage 接口

---

## P3：前端与体验

### 9. TanStack Query 引入
- **现状**：~~无全局状态管理，页面间数据不共享~~ **已完成**
- [x] 安装 `@tanstack/react-query ^5`
- [x] 创建 `query-client.ts`（staleTime=30s）
- [x] 创建 `QueryProvider` 组件，包裹在 `client-layout.tsx`
- [x] 创建 hooks：`useReviewList`, `useReviewDetail`, `useCreateReview`
- [x] 创建 hooks：`useSkillList`, `useSkillDetail`
- [x] 创建 hooks：`useKbDocuments`

### 10. 批量点评
- **现状**：~~一次只能审查一个病例~~ **已完成**
- [x] 新增 `BatchReviewRequest/Response` schema
- [x] 新增 `POST /reviews/batch` API（限制单批 ≤20）
- [x] 新增 `create_batch_reviews()` 服务函数
- [x] 前端 `api.ts` 新增 `createBatchReviews()`
- [x] 前端 `use-reviews.ts` 新增 `useBatchReview()` hook
- [x] 新增 `/reviews/batch` 批量上传页面

---

## 架构评分快照（2026-02-24 更新）

| 维度 | 评分 | 备注 |
|------|------|------|
| 业务完整度 | ★★★★★ | 批量审查已实现 |
| 架构清晰度 | ★★★★☆ | — |
| 可扩展性 | ★★★★☆ | 连接池 + Worker + 存储抽象 |
| 可靠性 | ★★★★☆ | 重试 + Redis 进度 + 错误隔离 |
| 可维护性 | ★★★★☆ | — |

**核心优势**：方法蒸馏 + 证据约束 + 审计追踪，设计扎实。
**后续可选**：S3 存储后端、LangGraph checkpoint 断点恢复、前端页面逐步迁移到 TanStack Query hooks。

---

## 2026-02-25: Code Review 修复

> 基于 Codex + Claude 交叉 code review，共确认 13 个问题（2 个不成立），已修复 P0-P2 共 12 项。

### PR-1 (P0)：枚举统一 + final_outcome + 前后端契约 — **已完成**

- [x] `routers.py`: `is_insufficient_only` 同时识别 `"insufficient"` 和 `"insufficient_info"`（F-02）
- [x] `review_service.py`: `_build_doctor_report` counts 使用 canonical keys（F-03）
- [x] `api.ts`: `DoctorReport.counts` 类型收紧为 canonical keys only
- [x] `page.tsx`: 提取 `isIssueFinding` helper 消除 3 处重复过滤（F-03 + I3）
- [x] `page.tsx`: `findingVerdictText` 同时匹配新旧枚举值

### PR-2 (P0)：状态机 warnings vs errors — **已完成**

- [x] `state.py`: 新增 `warnings: list[dict]` 字段（F-01）
- [x] `finalize_run.py`: `errors` 非空 → `status="failed"`；`errors` 只写 `error_text`，`warnings` 只写 `warning_text`（F-01 + C1 + C3）
- [x] `bind_evidence.py`: 可恢复降级写 `warnings`；删除 dead code `errors` 变量（C2）
- [x] `run_skill_reasoning.py`: LLM fallback 写 `warnings` 而非 `errors`
- [x] `database_pg.py`: 新增 `warning_text` 列 + 幂等 `ALTER TABLE` 迁移
- [x] `review_service.py`: `_build_workflow_state` 初始化 `warnings=[]`
- [x] `test_phase1_workflow.py`: 更新测试断言匹配正确行为

### PR-3 (P1)：retry 异步化 + Docker URL + 线程安全 — **已完成**

- [x] `review_service.py`: `retry_review` 改用 `create_review_with_progress`（F-06）
- [x] `docker-compose.yml`: `NEXT_PUBLIC_API_BASE_URL` 改为 `http://localhost:8000/api/v1`（F-07 + I3）
- [x] `progress.py`: `MemoryProgressBackend` subscribers 存 `(queue, loop)` 元组，用 `call_soon_threadsafe` 推送（F-05）
- [x] `progress.py`: `finally` 中 `remove` 加 `try/except ValueError` 保护（L2）

### PR-4 (P2)：N+1 查询消除 — **已完成**

- [x] `review_service.py`: evidence 批量查询用 `ANY(%s)` 替代 `IN (...)` 拼接（F-09 + I1）
- [x] `skill_service.py`: 单个 CTE + 双 `ROW_NUMBER` 窗口函数，一次查询获取 latest + published 版本（F-10 + L1）

### PR-5 (P2)：KB 异步 + 错误分类 — **已完成**

- [x] `kb_service.py`: `create_kb_document_async` 延迟 parse 到 worker，插入 `parse_status=pending`（F-08）
- [x] `kb_service.py`: `create_task` 加 `add_done_callback` 记录 ARQ 入队异常（I5）
- [x] `kb_service.py`: binding 失败加 `logger.warning`（F-12）
- [x] `skills.py`: 提取 `_raise_for_value_error` helper 统一错误码映射（F-12 + I6）

### P3 待改进（暂不动）

- [ ] F-11: 时间字段从 `String` 迁移到 `TIMESTAMPTZ`
- [ ] F-13: `review_service.py` 拆分为 `review_service` + `report_service` + `review_helpers`
- [ ] F-15: 新接口遵循 REST 风格，旧接口保持兼容
