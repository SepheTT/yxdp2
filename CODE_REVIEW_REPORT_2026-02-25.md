# 项目全面 Code Review 报告（2026-02-25）

## 1. 审查范围与方法

本次审查覆盖后端（FastAPI + LangGraph + PostgreSQL + Redis/ARQ + Qdrant）与前端（Next.js + React Query + AntD）的核心业务链路，重点关注：

1. 业务逻辑合理性与边界情况  
2. 数据流转正确性  
3. 错误处理完善性  
4. 模块职责划分  
5. RESTful API 设计一致性  
6. 潜在性能瓶颈  

审查方式：静态代码审查 + 关键路径串读 + 局部一致性校验（前后端契约、状态枚举、流程事件语义）。

---

## 2. 业务与数据流理解（简版）

主流程：

1. 前端上传文件并创建点评任务。  
2. 后端创建 `review_case/review_run`，启动 LangGraph 工作流。  
3. 工作流执行：`ingest_case -> parse_pdf -> chunk_and_index -> extract_patient_facts -> load_skill_version -> run_skill_reasoning -> retrieve_evidence -> bind_evidence -> assess_findings -> postprocess_findings -> aggregate_findings -> generate_report -> finalize`。  
4. 写入 `findings/evidence_links/audit_runs/review_runs`。  
5. 前端通过 SSE 追踪进度，并在详情页展示点评结果、医生版报告与导出内容。  

整体架构方向正确，但存在“枚举迁移不一致、状态语义混淆、契约漂移、同步阻塞和 N+1”问题，会直接影响结果正确性与稳定性。

---

## 3. 总体结论

结论：当前代码可运行主流程，但存在高优先级一致性问题，建议先处理 `P0/P1`，再进行性能和架构治理。

优先级摘要：

1. `P0` 结果正确性风险：`final_outcome`、任务状态、医生报告前后端契约。  
2. `P1` 可用性风险：SSE 竞态、重跑同步阻塞、部署 API 基址配置。  
3. `P2` 性能与数据模型风险：N+1 查询、时间字段字符串化、异步接口名实不符。  
4. `P3` 代码健康度风险：职责耦合、演进残留代码、REST 风格不一致。  

---

## 4. 详细发现与修改建议

| ID | 优先级 | 主题 | 问题与影响 | 证据（文件:行） | 修改建议 |
|---|---|---|---|---|---|
| F-01 | P0 | 任务状态判定 | 只要 `errors` 非空就将 run 标记为 `failed`，把“可继续的告警/降级”误判为失败，影响业务统计与前端展示。 | `backend/app/graph/nodes/finalize_run.py:13` `backend/app/graph/nodes/bind_evidence.py:54` `backend/app/graph/nodes/run_skill_reasoning.py:148` | 区分 `warnings` 与 `errors`。仅致命错误置 `failed`；可恢复异常写入 `warnings`。建议在 `GraphState` 中新增 `warnings` 字段。 |
| F-02 | P0 | final_outcome 逻辑 | finding 后处理已将不足统一为 `insufficient`，但最终判定仍只识别 `insufficient_info`，会把“全不足”误判为 `normal`。 | `backend/app/graph/nodes/finding_postprocess.py:66` `backend/app/graph/routers.py:14` `backend/app/graph/routers.py:20` | 在 `is_insufficient_only` 同时识别 `insufficient` 和 `insufficient_info`。并统一枚举迁移策略。 |
| F-03 | P0 | 医生报告前后端契约漂移 | 后端 doctor_report 输出 `issue/needs_plan/ok/insufficient`，前端按 `unreasonable/to_verify/reasonable/insufficient_info` 展示，导致统计和列表错误。 | `backend/app/services/review_service.py:360` `backend/app/services/review_service.py:429` `frontend/src/lib/api.ts:97` `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx:394` `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx:400` | 前后端统一到 canonical 枚举。前端 `DoctorReport` 类型和筛选逻辑改为读取 `issue/needs_plan/ok/insufficient`。 |
| F-04 | P1 | SSE 进度竞态 | 订阅时若暂未写入 progress，就直接回 `complete/unknown`，前端会提前认为任务结束并跳页。 | `backend/app/api/v1/reviews.py:46` `backend/app/api/v1/reviews.py:53` `frontend/src/lib/api.ts:673` `frontend/src/app/(reviewer)/reviews/new/page.tsx:357` | `progress is None` 时先查询 `review_runs.status`。`queued/running` 返回 keepalive 并等待，不应立即 complete。 |
| F-05 | P1 | 内存进度后端线程安全 | 后台线程直接向 `asyncio.Queue` 推送事件，跨线程写 queue 存在不安全隐患。 | `backend/app/services/review_service.py:773` `backend/app/graph/progress.py:205` `backend/app/graph/progress.py:233` | 使用线程安全桥接（`loop.call_soon_threadsafe`）或统一切 Redis backend。 |
| F-06 | P1 | 重跑接口阻塞 | `retry_review` 走同步 `create_review` 全流程，耗时任务会阻塞请求并可能超时。且 `reason` 未使用。 | `backend/app/api/v1/reviews.py:130` `backend/app/services/review_service.py:888` `backend/app/services/review_service.py:693` | 重跑改走 `create_review_with_progress` 或 ARQ。将 `reason` 入库到审计字段。 |
| F-07 | P1 | 容器部署 API 基址 | 前端容器配置 `NEXT_PUBLIC_API_BASE_URL=http://backend:8000`，但后端实际挂载 `/api/v1`，可能全量 404。 | `docker-compose.yml:79` `frontend/src/lib/api.ts:326` `backend/app/main.py:68` `backend/app/core/config.py:110` | docker compose 改为 `http://backend:8000/api/v1`。 |
| F-08 | P2 | KB “异步”上传名不副实 | `create_kb_document_async` 入队前已同步 `parse_document`，大文件请求仍阻塞；worker 端还会再 parse 一次。 | `backend/app/services/kb_service.py:222` `backend/app/services/kb_service.py:113` `backend/app/worker.py:70` | 上传接口只做入库 + 入队；解析下沉 worker，避免重复解析。 |
| F-09 | P2 | N+1 查询（详情） | `get_review_detail` 对每个 finding 单独查 evidence，数据量稍大后延迟明显。 | `backend/app/services/review_service.py:1017` `backend/app/services/review_service.py:1018` | 一次性批量查 `evidence_links WHERE finding_id IN (...)`，内存分组映射。 |
| F-10 | P2 | N+1 查询（技能列表） | `list_skills` 对每个 skill 查询 latest/published 版本，列表页会放大数据库压力。 | `backend/app/services/skill_service.py:264` `backend/app/services/skill_service.py:270` | 用单 SQL（窗口函数或 group 聚合）一次拿到 latest/published。 |
| F-11 | P2 | 时间字段建模 | 多表时间字段为 `String`，但业务在做范围筛选与排序，长期存在类型/索引风险。 | `backend/app/core/database_pg.py:46` `backend/app/core/database_pg.py:161` `backend/app/services/review_service.py:961` | 迁移为 `TIMESTAMPTZ`。保留兼容读取，分阶段迁移与回填索引。 |
| F-12 | P2 | 吞错与错误分类粗糙 | 部分接口把所有异常映射为 400；`bind_docs_to_skill` 捕获所有异常后 `continue`，会掩盖数据问题。 | `backend/app/api/v1/skills.py:48` `backend/app/api/v1/skills.py:94` `backend/app/services/kb_service.py:540` | 明确异常分类：参数错 400、不存在 404、冲突 409、内部错 500。日志保留原始异常上下文。 |
| F-13 | P3 | 模块职责耦合 | `review_service.py` 体积过大（创建、重跑、查询、导出、医生报告聚合全在一处），可维护性差。 | `backend/app/services/review_service.py` | 拆分 `review_command_service`、`review_query_service`、`doctor_report_service`。 |
| F-14 | P3 | 演进残留代码 | `strategy_review.py` 引用了不存在的函数/接口（不可独立运行），虽未接入主流程但存在维护风险。 | `backend/app/graph/nodes/strategy_review.py:15` `backend/app/graph/nodes/strategy_review.py:18` `backend/app/llm/integration.py:17` | 未启用功能建议删除或补齐依赖并加测试；避免“僵尸模块”。 |
| F-15 | P3 | REST 风格一致性 | 多个动作型 endpoint 偏 RPC 风格（compile/validate/publish/rollback/reparse/reindex），资源语义不统一。 | `backend/app/api/v1/skills.py:126` `backend/app/api/v1/kb.py:64` | 保持现有兼容前提下，新增资源化路径和状态字段，逐步迁移。 |

---

## 5. 可执行改造清单（建议给 Claude Code 按 PR 执行）

### PR-1（P0）统一枚举与结果判定

1. 统一 finding canonical：`issue/needs_plan/ok/insufficient`。  
2. 修复 `compute_final_outcome` 对 `insufficient` 的识别。  
3. 审计统计 `insufficient_judgement_count` 同步改为 canonical。  
4. 前端类型与展示逻辑切换到 canonical。  

验收标准：

1. “全部不足”任务 `final_outcome=insufficient_info`。  
2. 医生报告统计与列表与后端一致。  

### PR-2（P0/P1）状态机与错误语义

1. `GraphState` 增加 `warnings`，致命错误才记 `errors`。  
2. `finalize_run` 改为 `blocked > failed > success`，其中 `failed` 仅看致命错误。  
3. `bind_evidence`、`run_skill_reasoning` 等可恢复场景写 `warnings`。  

验收标准：

1. 有降级但仍产出报告的任务状态为 `success`。  
2. 致命故障仍为 `failed`。  

### PR-3（P1）SSE 稳定性与重跑异步化

1. `/reviews/{run_id}/progress` 在 `progress is None` 时回查 DB 状态。  
2. `retry_review` 走异步流程（thread/ARQ），保留立即返回。  
3. `RetryReviewRequest.reason` 落审计字段。  

验收标准：

1. 新建任务后立即订阅不会秒结束。  
2. 重跑接口响应时间稳定在短时返回。  

### PR-4（P2）性能治理

1. 修复 `get_review_detail` evidence N+1。  
2. 修复 `list_skills` 版本查询 N+1。  
3. 为高频查询补充必要索引。  

验收标准：

1. 100 条 findings 的详情接口显著降时。  
2. skills 列表数据库查询次数显著降低。  

### PR-5（P2）KB 异步链路清理

1. 上传时仅写 `kb_documents(index_status=queued)`。  
2. parse/index 全部放 worker。  
3. 避免重复 parse。  

验收标准：

1. 大文档上传接口响应不被 parse 阻塞。  
2. worker 单次处理仅 parse 一次。  

### PR-6（P2/P3）数据模型与 API 治理

1. 时间字段迁移为 `TIMESTAMPTZ`（分阶段兼容迁移）。  
2. 错误码与 HTTP 状态规范化。  
3. 清理或补齐 `strategy_review` 残留。  

验收标准：

1. 时间过滤/排序在数据库端类型正确。  
2. 错误状态码语义一致。  

---

## 6. 回归测试建议（最小集）

1. 枚举兼容测试：legacy finding -> canonical finding。  
2. `final_outcome` 判定测试：全不足、有问题、被阻断三种场景。  
3. 医生报告契约测试：后端 counts/items 与前端渲染字段一致。  
4. SSE 时序测试：创建后立即订阅、运行中订阅、结束后订阅。  
5. 重跑接口测试：大任务返回时间与状态正确性。  
6. 查询性能测试：review detail 和 skills list 的 SQL 次数回归。  

---

## 7. 当前验证限制

本地单测未能完整执行，环境缺失依赖：

1. `httpx`  
2. `psycopg`  

参考错误输出涉及：

1. `backend/tests/unit/test_llm_client_url.py`  
2. `backend/tests/unit/test_llm_integration.py`  
3. `backend/tests/unit/test_phase1_workflow.py`  

---

## 8. 最终建议

建议先做 `PR-1 ~ PR-3`，这是“结果正确性 + 可用性”闭环；确认线上行为稳定后，再推进 `PR-4 ~ PR-6` 的性能与治理工作。

