# Lessons Learned

## 2026-02-25: Code Review 修复 (PR-1 ~ PR-5 + Review Round)

### 枚举漂移 (F-02, F-03)

**问题**: 后端 LLM prompt 输出 canonical 枚举 (`issue`, `needs_plan`, `ok`, `insufficient`)，但前端类型和过滤逻辑仍使用 legacy 值 (`unreasonable`, `to_verify`, `reasonable`, `insufficient_info`)。`is_insufficient_only` 只检查 `"insufficient_info"`，漏掉了 `"insufficient"`。

**规则**:
- 枚举值变更时，**一次性**搜索全仓库所有引用点，包括 TypeScript 类型、过滤条件、条件渲染、mock 响应。
- 前端过滤相同枚举值的表达式 **必须提取为 helper/常量**，不要内联重复（如 `isIssueFinding`）。
- 后端做归一化映射（`_CANONICAL_TYPE`）后，**不要再双写 legacy key**——双写创造虚假兼容层，值永远相同，fallback 永远不触发。

### 状态机 errors vs warnings (F-01)

**问题**: 所有节点的可恢复降级都写入 `errors`，导致 `finalize_run` 中 `status = "failed"`，即使报告已成功生成。引入 `fatal` flag 后无任何节点设置 `fatal: True`，导致 `status = "failed"` 变成死代码。

**规则**:
- 引入新的 flag/字段时，**必须同时在所有相关写入点设置该 flag**，否则判断逻辑变成死代码。
- 可恢复降级（证据缺失降级为 insufficient、LLM 失败 fallback 到 legacy）写 `warnings`，不写 `errors`。
- `errors` 保留给真正的致命错误（会阻断报告产出的）。
- `error_text` 和 `warning_text` 各存各的，**不要交叉合并**——审计时语义清晰。

### 线程安全 (F-05)

**问题**: `MemoryProgressBackend.push_event` 从后台线程调用 `asyncio.Queue.put_nowait()`，但 `asyncio.Queue` 不是线程安全的。

**规则**:
- 跨线程操作 `asyncio` 对象时，**必须用 `loop.call_soon_threadsafe()`**。
- `subscribe()` 中缓存 `asyncio.get_running_loop()` 并与 queue 一起存储为元组。
- `finally` 清理中 `list.remove()` 要加 `try/except ValueError` 保护，防止并发清理导致异常。

### Fire-and-forget 异步任务 (F-05, I5)

**问题**: `loop.create_task(_enqueue())` 不等待完成，如果 ARQ 入队失败，异常被静默吞掉（`Task exception was never retrieved`），文档永远卡在 `index_status=queued`。

**规则**:
- `create_task` 的 fire-and-forget 用法 **必须加 `add_done_callback`** 记录异常。
- 更好的做法是用 `await` 或 FastAPI `BackgroundTasks`。

### Docker 环境变量 (F-07, I3)

**问题**: `NEXT_PUBLIC_API_BASE_URL: http://backend:8000` 使用 Docker 内部主机名，但 `NEXT_PUBLIC_*` 变量在 build 时被 bake 进客户端 JS bundle，浏览器无法解析 `backend`。

**规则**:
- `NEXT_PUBLIC_*` 变量的值必须是 **浏览器可达的地址**（`localhost` 或公网域名），不是容器内部主机名。
- Next.js SSR 的 server-side fetch 可以用内部地址，但 `NEXT_PUBLIC_*` 走的是客户端。

### N+1 查询 (F-09, F-10, L1)

**问题**: `get_review_detail` 对每个 finding 单独查 evidence；`list_skills` 对每个 skill 查两次 version。

**规则**:
- 批量查询用 `ANY(%s)` 传 list（psycopg 原生支持），不要用 `IN ({placeholders})` 字符串拼接——风格不一致且多余。
- 需要同时取"最新版本"和"最新已发布版本"时，用单个 CTE + 双 `ROW_NUMBER` 窗口函数，不要拆成两次查询。

### API 错误码 (F-12, I6)

**问题**: 不同端点对同一个 `ValueError` 分别映射到 400、404、422，语义不一致。

**规则**:
- 提取统一的 `_raise_for_value_error` helper，根据错误消息内容区分：`"not found"` → 404，其他 → 422。
- 未知异常 → 500 + `logger.exception()`，**不要把内部错误信息暴露给客户端**。

### retry 同步阻塞 (F-06)

**问题**: `retry_review` 调用同步的 `create_review`，整个工作流在请求线程中跑完才返回。

**规则**:
- retry 应该和首次创建走同一条路径（`create_review_with_progress`），立即返回 run_id，后台线程执行。

### Schema 迁移 (PR-2)

**问题**: 新增 `warning_text` 列后，`metadata.create_all()` 不会给已有表加列，导致 `UndefinedColumn` 错误。

**规则**:
- 在 `init_pg_tables()` 中加 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` 幂等迁移。
- 新列一定要在测试前跑迁移。

### 测试断言 (PR-2)

**问题**: 修复 `is_insufficient_only` 后，mock 模式下所有 findings 都是 `insufficient_info`，`final_outcome` 正确地从 `"normal"` 变为 `"insufficient_info"`，但旧测试断言 `== "normal"`。

**规则**:
- Bug 修复改变了正确行为时，**更新测试断言去匹配正确行为**，不要为了让测试通过而保留错误逻辑。
- 用 `assertIn` 覆盖多种合法值时要加注释说明原因。

---

## P3 待改进项（暂不动，记录备忘）

### 时间字段为 String (F-11)

**问题**: `review_runs`、`findings` 等表的 `created_at`、`started_at`、`ended_at` 全部用 `String` 类型存储 ISO 时间字符串，而非 `TIMESTAMPTZ`。导致无法用数据库原生时间函数做范围查询、排序依赖字符串字典序、时区处理全靠应用层。

**规则**:
- 新表一律用 `TIMESTAMPTZ`，不要用 String 存时间。
- 存量表分阶段迁移：先加 `_ts` 后缀新列（`TIMESTAMPTZ`），双写过渡，再删旧列。
- 迁移 SQL: `ALTER TABLE review_runs ADD COLUMN created_ts TIMESTAMPTZ; UPDATE review_runs SET created_ts = created_at::timestamptz;`
- 当前不阻塞功能，但会影响后续的时间范围过滤和统计性能。

### review_service.py 过大 (F-13)

**问题**: `review_service.py` 超过 1100 行，职责混杂：创建 review、构建 workflow state、医生报告生成、导出、列表查询、详情查询全在一个文件。

**规则**:
- 超过 500 行的 service 文件应考虑拆分。建议拆法：
  - `review_service.py` — 创建/重试/列表/详情（CRUD 核心）
  - `report_service.py` — `_build_doctor_report`、`_build_conclusion_text`、`_build_citation_summary`、导出逻辑
  - `review_helpers.py` — `_extract_medication_name`、`_finding_sort_key`、`_parse_reasoning_sections` 等纯函数
- 拆分时保持导入路径兼容，API 层不需要改。
- 当前不影响正确性，但增加 review 和维护成本。

### REST 风格不一致 (F-15)

**问题**: 部分接口不符合 REST 惯例：
- `POST /skills/{id}/compile` — 应为动作而非资源，但用了 POST + 名词
- `POST /skills/{id}/publish` — 同上
- `GET /skills` 返回 `ok(list)` 而非直接返回数组
- 所有响应都包裹在 `{"success": true, "data": ...}` 信封中，与标准 REST 不同

**规则**:
- 新接口遵循 REST：资源用名词复数 + HTTP 动词，动作用 `POST /resources/{id}/actions/{action}`。
- 旧接口保持兼容，不做破坏性变更。
- 信封格式 `{"success", "data", "error"}` 已是项目约定，保持一致即可，不必迁移到裸响应。
