# 数据库查询 MCP 工具方案

> 状态：待评审
> 日期：2026-04-01
> 范围：新增 db_query MCP 工具，支持 Skill 查询院内数据库视图

---

## 1. 目标

让任何 Skill（包括 workflow 步骤）都能通过 MCP 工具查询预配置的外部数据库视图，实现院内数据对接。

**本轮只做通用查询工具**，不做归集方案（等进医院拿到真实视图后再做）。

---

## 2. 约束

- 只允许 SELECT，只允许白名单内的视图
- 连接信息在后端配置，Skill 不能直接写 DSN
- 每次查询有 limit 上限，防止拉全表
- 审计日志记录每次查询
- 支持 Oracle / SQL Server / MySQL / PostgreSQL 四种常见院内数据库
- 不改现有 MCP 注册机制，复用 `app/mcp_tools/` 目录结构

---

## 3. 配置结构

### 环境变量 / 配置文件

在 `backend/.env` 或独立配置文件 `backend/config/external_databases.json` 中定义：

```json
{
  "connections": {
    "hospital_his": {
      "driver": "oracle",
      "dsn": "oracle+oracledb://readonly:password@10.0.1.100:1521/?service_name=HISPROD",
      "allowed_views": ["v_patient_info", "v_diagnosis", "v_prescription", "v_orders"],
      "max_rows": 500,
      "timeout_seconds": 10,
      "read_only": true,
      "label": "HIS 系统"
    },
    "hospital_lis": {
      "driver": "postgresql",
      "dsn": "postgresql://readonly:password@10.0.1.102:5432/lis",
      "allowed_views": ["v_lab_report", "v_lab_detail"],
      "max_rows": 1000,
      "timeout_seconds": 10,
      "read_only": true,
      "label": "检验系统"
    }
  }
}
```

配置路径通过环境变量指定：`EXTERNAL_DB_CONFIG=/app/config/external_databases.json`

无配置文件时工具不注册，不影响现有功能。

---

## 4. MCP 工具定义

### db_query

```
名称：db_query
描述：查询预配置的外部数据库视图，返回结构化数据

参数：
  connection_id: string  — 必填，数据库连接标识（如 "hospital_his"）
  view_name: string      — 必填，视图名称（必须在白名单内）
  filters: object        — 可选，过滤条件 {"patient_id": "001", "date_from": "2026-01-01"}
  columns: string[]      — 可选，返回指定列（默认 SELECT *）
  order_by: string       — 可选，排序字段（如 "created_at DESC"）
  limit: integer         — 可选，返回行数（默认 100，上限由连接配置决定）

返回：
  {
    "connection_id": "hospital_his",
    "view_name": "v_prescription",
    "row_count": 15,
    "columns": ["patient_id", "drug_name", "dosage", "frequency"],
    "rows": [ ... ],
    "truncated": false
  }
```

### db_list_sources

```
名称：db_list_sources
描述：列出当前可用的数据库连接和视图，供 LLM 了解有哪些数据源

参数：无

返回：
  {
    "connections": [
      {
        "connection_id": "hospital_his",
        "label": "HIS 系统",
        "views": ["v_patient_info", "v_diagnosis", "v_prescription", "v_orders"]
      },
      ...
    ]
  }
```

`db_list_sources` 让 LLM 知道能查什么，避免瞎猜。

---

## 5. 实现

### 新建文件

#### `backend/app/core/external_db.py`

连接池管理：

```python
- load_external_db_config()       — 读取配置文件
- get_external_connection(id)     — 从连接池获取连接
- validate_view_access(id, view)  — 白名单校验
- build_select_query(view, filters, columns, order_by, limit)  — 构建安全的 SELECT 语句
- close_all_pools()               — 应用关闭时清理
```

关键实现细节：
- 用 SQLAlchemy `create_engine` 创建连接池，`pool_size=2, max_overflow=3`（外部库连接数要小）
- `build_select_query` 只允许 `SELECT FROM <view> WHERE <filters> ORDER BY <order_by> LIMIT <limit>`
- filters 的值用参数化查询（`%s` 占位符），防止 SQL 注入
- view_name 和 columns 做白名单校验（不允许子查询、JOIN、分号等）
- 所有连接设置 `statement_timeout`（PostgreSQL）或等价超时

#### `backend/app/mcp_tools/db_query_tool.py`

MCP 工具实现：

```python
- db_query(connection_id, view_name, filters, columns, order_by, limit)
  → 校验参数 → 获取连接 → 执行查询 → 格式化返回

- db_list_sources()
  → 读取配置 → 返回连接和视图列表
```

#### `backend/app/mcp_tools/__init__.py`

在工具注册表中加入 `db_query` 和 `db_list_sources`，条件注册（有配置文件时才注册）。

### 修改文件

#### `backend/app/main.py`

应用启动时加载外部数据库配置（如果存在）：

```python
if os.getenv("EXTERNAL_DB_CONFIG"):
    from app.core.external_db import init_external_db_pools
    init_external_db_pools()
```

#### `backend/app/services/audit_service.py`（可选）

记录每次 db_query 调用到审计表：

```python
log_external_db_query(
    user_id, skill_id, run_id,
    connection_id, view_name, filters,
    row_count, duration_ms
)
```

---

## 6. 数据库驱动依赖

按需安装，不全部强制依赖：

| 数据库 | Python 包 | 安装方式 |
|--------|----------|---------|
| Oracle | `oracledb` | `pip install oracledb` |
| SQL Server | `pymssql` | `pip install pymssql` |
| MySQL | `pymysql` | `pip install pymysql` |
| PostgreSQL | `psycopg` | 已有 |

在 `pyproject.toml` 中作为 optional dependencies：

```toml
[project.optional-dependencies]
oracle = ["oracledb>=2.0"]
mssql = ["pymssql>=2.2"]
mysql = ["pymysql>=1.1"]
```

部署时按医院实际数据库安装对应驱动。

---

## 7. 安全设计

| 风险 | 对策 |
|------|------|
| SQL 注入 | 参数化查询，view_name/columns 白名单校验，禁止特殊字符 |
| 拉全表 | 强制 LIMIT，max_rows 在连接配置里限制 |
| 慢查询阻塞 | statement_timeout / query_timeout |
| 连接泄漏 | 连接池 + with 语句 + 超时回收 |
| 越权访问 | 数据库用户本身只有 SELECT 权限 + 视图白名单双重限制 |
| 凭据泄露 | DSN 在后端配置，不暴露给 Skill / 前端 / MCP 响应 |

---

## 8. Skill 使用示例

### 通用查询 Skill prompt

在 Skill Studio 创建一个 system scope 的"数据库查询" Skill：

```markdown
你是数据库查询助手。用户会告诉你要查什么数据。

**第一步**：先调用 db_list_sources 了解当前有哪些数据源和视图。
**第二步**：根据用户意图选择合适的连接和视图，调用 db_query 查询。
**第三步**：把查询结果整理成用户容易理解的格式返回。

注意：
- 不要猜测视图名称，先调用 db_list_sources 确认
- 查询时合理设置 filters 缩小范围
- 如果结果被截断（truncated=true），提示用户可以加过滤条件缩小范围
```

### Workflow 中使用

```
Step 1: 数据库查询 Skill
  输入模板: 查询 hospital_his 的 v_prescription，过滤 patient_id = {{prev_output}}

Step 2: 处方审核 Skill
  输入模板: 基于以下处方数据进行用药合理性审核：{{steps.skill_1.output}}
```

---

## 9. 测试

### 单元测试

- `test_external_db.py`
  - `build_select_query` 生成正确 SQL
  - 白名单校验拒绝非法 view_name
  - filters 参数化（无 SQL 注入）
  - limit 不超过 max_rows
  - 无配置文件时 `load_external_db_config` 返回空

### 集成测试（需要测试数据库）

- 配置一个本地 PostgreSQL 连接（复用现有 pharmacy_review_pg）
- 创建测试视图
- 验证 db_query 和 db_list_sources 端到端调用

### 手动验证

- Skill 中调用 db_list_sources 返回连接列表
- Skill 中调用 db_query 返回正确数据
- 查询非白名单视图被拒绝
- 超过 max_rows 被截断
- 无配置文件时工具不出现在 MCP 工具列表

---

## 10. 实施顺序

```
PR1: external_db.py + 配置加载 + 单元测试
PR2: db_query_tool.py + db_list_sources + MCP 注册
PR3: 审计日志 + 集成测试
```

PR1 和 PR2 可以合成一个 PR（总量不大）。

---

## 11. 不做的事

| 内容 | 原因 |
|------|------|
| 患者数据归集方案 | 等进医院拿到真实视图再配置 |
| 写入操作 | 只做 SELECT，不做 INSERT/UPDATE/DELETE |
| 前端配置界面 | 配置文件手动管理，部署时由运维配 |
| 多租户隔离 | 当前单院部署，不需要 |
| 实时数据订阅 | 超出范围，后续可做 CDC |
