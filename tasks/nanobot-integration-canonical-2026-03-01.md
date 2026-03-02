# Nanobot Integration Canonical (ACTIVE)

Status: `ACTIVE`  
Last Updated: `2026-03-01`  
Scope: nanobot <-> yxdp2 integration execution baseline

## Purpose

本文件是 nanobot 集成的唯一生效规范。  
开发、联调、测试、验收一律以本文件为准。

历史评审与讨论请看：
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/nanobot-integration-plan.md`（工作稿/讨论稿）
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/nanobot-integration-codex-review-log.md`（评审历史）

## Product Positioning

**通用助手 + 平台能力**：nanobot 作为通用 IM 助手，具备自由对话、实时信息查询等通用能力；遇到 yxdp2 相关需求（医疗审评、知识库检索、通用任务）时，通过 MCP 调用平台工具。

能力分布：

| 用户意图 | 处理方式 | 经过 yxdp2？ |
|---------|---------|-------------|
| 通用问答 / 闲聊 | nanobot LLM 直答 | 否 |
| 实时信息（天气、新闻等） | nanobot 内置 `web_search` | 否 |
| 医疗知识查询 | `kb-search` skill → MCP `search_kb` | 是 |
| 病历点评 | `review-assistant` skill → MCP `create_review` | 是 |
| 查审评进度/报告 | `review-assistant` skill → MCP `get_review_status` / `get_review_report` | 是 |
| 查审评历史 | `review-assistant` skill → MCP `list_reviews` | 是 |
| 非医疗文件处理 / 通用任务 | `general-task` skill → MCP `run_general_task`（支持 `input_files` + skill 自动匹配） | 是 |

## Locked Architecture Decisions

1. 医疗审评路径必须统一走 MCP 工具，禁止 nanobot 直连 yxdp2 业务 API。
2. nanobot 仅保留 3 个通用路由 skill：`review-assistant`、`kb-search`、`general-task`。
3. yxdp2 后端负责具体业务 skill 匹配；nanobot 不感知具体医疗 skill。
4. 传输方式锁定：MCP Streamable HTTP（HTTP + SSE）。
5. 管控面锁定：方案 B（yxdp2 管理端统一控制白名单/角色/开关）。
6. Prompt 级医疗拦截是阶段性措施，不构成强安全边界。
7. 配置热更新方式锁定：容器重启方案（nanobot 不支持热重载，配置变更后由 yxdp2 后端通过 Docker API 重启 nanobot 容器）。
8. nanobot 内置工具策略：黑名单模式（禁用危险工具，保留安全工具）。

## MCP Tool Contract

固定暴露 7 个工具：
- `create_review`
- `get_review_status`
- `get_review_report`
- `list_reviews`（新增）
- `search_kb`
- `list_skills`
- `run_general_task`（增强：支持自动匹配 skill）

### `create_review`

参数必须与现有 schema 对齐：

```json
{
  "case_name": "...",
  "file_ids": ["..."],
  "review_types": ["..."],
  "runtime_options": {
    "selected_skill_ids": ["skill_uuid_1"]
  }
}
```

skill 解析规则：
1. 有 `selected_skill_ids`：走后端显式选择校验与匹配。
2. 无 `selected_skill_ids`：走后端自动匹配。
3. 无匹配返回 `NO_MATCHING_SKILL`。
4. 审计记录 `matched_skill_id` + `skill_match_method`。

### `list_reviews`（新增）

复用现有 `list_reviews()` 服务函数（`review_service.py`），自动按调用者身份过滤。

```json
{
  "status": "success",           // 可选，筛选状态
  "review_type": "...",          // 可选，筛选类型
  "page": 1,
  "page_size": 10
}
```

约束：
- MCP Server 自动注入 `owner_im_subject` 过滤条件，用户只能看到自己创建的审评
- `admin` 角色可查看全部
- 返回精简字段：`run_id`, `case_name`, `status`, `review_types`, `created_at`（不含完整报告）

### `run_general_task`（增强）

现有参数（`GeneralTaskRequest`）已支持 `input_files: list[str]`，可覆盖非医疗文件处理场景。

增强：`skill_id` 改为可选。不传时由后端根据 `input_text` 描述自动匹配 `general_flexible` skill（新增匹配逻辑，类似 review 的 `_resolve_effective_skill_for_review_type`）。

```json
{
  "skill_id": "...",              // 可选，不传则自动匹配
  "input_text": "帮我总结这个文档",
  "input_files": ["file_uuid_1"],
  "options": {}
}
```

skill 解析规则：
1. 有 `skill_id`：显式使用，找不到返回 `NO_MATCHING_SKILL`。
2. 无 `skill_id`：后端按 `input_text` 语义匹配可用的 `general_flexible` skill。若仅一个 general_flexible skill 可用则直接使用；多个则按优先级排序取第一个。
3. 无匹配：返回 `NO_MATCHING_SKILL`，nanobot 推送"未找到适用的处理规则"。
4. 审计记录 `matched_skill_id` + `skill_match_method`（`explicit` / `auto`）。

## Auth, Signature, Error Semantics (MUST)

## Request Meta

`_meta` 必须包含：
- `gateway_signature`
- `gateway_timestamp`
- `gateway_nonce`
- `im_platform`
- `im_user_id`
- `source_skill`

## Signature Canonicalization

`string_to_sign`：
1. `TOOL_NAME`
2. `IM_PLATFORM`
3. `IM_USER_ID`
4. `SOURCE_SKILL`
5. `TIMESTAMP`
6. `NONCE`
7. `SHA256(ARGUMENTS_CANONICAL_JSON)`

其中 `ARGUMENTS_CANONICAL_JSON` 使用：
`json.dumps(args, sort_keys=True, separators=(',', ':'))`

## Two-Stage Errors

1. 验签阶段（HTTP 中间件，MCP 解析前）
   - 返回：HTTP `401` + 纯 JSON（非 JSON-RPC）
   - `error_code`：`TIMESTAMP_EXPIRED` / `NONCE_REPLAYED` / `SIGNATURE_MISMATCH`

2. 授权/业务阶段（MCP SDK 层）
   - 返回：HTTP `200` + JSON-RPC error
   - `error.code`：`-32001`（授权失败）/ `-32002`（业务失败）
   - `error.data.error_code`：
     - 授权：`IDENTITY_NOT_BOUND` / `FORBIDDEN` / `OWNER_MISMATCH` / `UNKNOWN_SOURCE_SKILL` / `SKILL_TOOL_MISMATCH`
     - 业务：`NO_MATCHING_SKILL` 等

## Auth-Failure Audit (Hard Requirement)

验签失败返回 401 前必须写 `mcp_audit_log`：
- `im_platform`（提取失败填 `unknown`）
- `im_user_id`（提取失败填 `unknown`）
- `mcp_tool_name`（提取失败填 `unknown`）
- `result_status='auth_failed'`
- `error_code`
- `params_hash=SHA256(raw request body)`

容错规则：审计写入失败不得改变鉴权结果，仍返回 401，同时写应用日志。

## Identity, ACL, Tool Gate (MUST)

## Identity Mapping

必须有 `im_user_bindings`（`im_platform + im_user_id` 唯一）映射到平台身份与角色。  
未绑定用户禁止调用任意 MCP 工具。

## Object ACL

`review_runs` 新增 `owner_im_subject`（nullable）：
- 格式：`{im_platform}:{im_user_id}`
- 仅 MCP `create_review` 写入
- 历史 Web run 不回填，保留 `NULL`

读取规则：
- owner 或 admin 可读 `get_review_status` / `get_review_report`
- `owner_im_subject IS NULL` 的历史 run：仅 admin 可通过 IM 访问
- 违规则返回 `OWNER_MISMATCH` 并写审计

## Tool Gate

`tools/call` 执行前必须重新校验（不能只靠 `list_tools`）：
1. 全局白名单
2. 角色门控
3. `source_skill -> allowed_tools` 矩阵

全局启用默认模板：
- `search_kb`, `create_review`, `get_review_status`, `get_review_report`, `list_reviews`, `run_general_task`
- `list_skills` 默认关闭（管理员按需开启）

角色门控：
- `search_kb`: viewer+
- `get_review_status` / `get_review_report` / `list_reviews`: viewer+
- `create_review` / `run_general_task`: reviewer+
- `list_skills`: viewer+ 且需全局开启

来源矩阵（硬编码）：
- `review-assistant` -> `create_review`, `get_review_status`, `get_review_report`, `list_reviews`
- `kb-search` -> `search_kb`
- `general-task` -> `run_general_task`

## Database Baseline (MUST)

## `review_runs`

- `owner_im_subject VARCHAR NULL`

## `mcp_audit_log`

关键字段：
- `im_platform`, `im_user_id`, `mcp_tool_name`, `params_hash`, `result_status`, `error_code`, `run_id`
- `result_status` 强约束：
  `CheckConstraint("result_status IN ('ok', 'forbidden', 'auth_failed', 'error')")`

## Nanobot Built-in Tool Policy

黑名单模式：禁用危险工具，保留安全工具。

| 内置工具 | 状态 | 理由 |
|---------|------|------|
| `shell` | **禁用** | 任意命令执行，不可控 |
| `file_write` | **禁用** | 写容器文件系统，不可控 |
| `file_delete` | **禁用** | 删容器文件，不可控 |
| `web_search` | **开放** | 只读，查公开信息，支持通用助手场景 |
| `file_read` | **默认禁用** | 仅在确认容器内无敏感数据且通过安全审计后，按环境显式开启 |

配置方式：在 `NANOBOT.md` 中显式禁用危险工具（与之前"全部禁用仅保留 MCP"不同）。

## Red Lines (MUST NOT)

1. 禁止 nanobot 绕过 yxdp2 证据门控输出医疗结论。
2. 禁止外部 skill 进入 `medical_strict` 路径。
3. 禁止 nanobot 直接访问 yxdp2 数据库。
4. 禁止 nanobot 内置危险工具（shell / file_write / file_delete）在 IM 网关可用。
5. 禁止未绑定身份用户调用 MCP 工具。
6. 禁止 nanobot 直连 yxdp2 业务 API。

## Acceptance Checklist (20 Items, MUST PASS)

## `test_mcp_tool_gate.py` (9)

1. shell 拦截
2. 未绑定用户 -> `IDENTITY_NOT_BOUND`
3. viewer 调 `create_review` -> `FORBIDDEN`
4. reviewer 调 `create_review` -> success
5. 审计日志完整性
6. unknown source skill -> `UNKNOWN_SOURCE_SKILL`
7. 缺失 source skill -> `UNKNOWN_SOURCE_SKILL`
8. `kb-search` 调 `create_review` -> `SKILL_TOOL_MISMATCH`
9. `general-task` 调 `get_review_report` -> `SKILL_TOOL_MISMATCH`

## `test_mcp_list_reviews.py` (2)

10. `list_reviews` 普通用户只返回自己的审评（`owner_im_subject` 过滤）
11. `list_reviews` admin 返回全部审评

## `test_mcp_general_task.py` (1)

12. `run_general_task` 不传 `skill_id` + 存在可用 general_flexible skill -> 自动匹配成功

## `test_mcp_auth.py` (6)

13. canonicalization（key 顺序）
14. timestamp 过期 -> 401 + auth_failed 审计
15. nonce 重放 -> 401 + auth_failed 审计
16. 签名不匹配 -> 401 + auth_failed 审计
17. 畸形请求体 -> 401 + unknown 审计字段
18. 审计写入失败容错 -> 仍 401（不变 500）+ 应用日志

## `test_mcp_object_acl.py` (2)

19. IDOR 越权 -> `OWNER_MISMATCH`
20. admin 例外访问 -> success

## Config Reload Mechanism

nanobot 不支持配置热重载（无 reload API、无 file watcher、无 CLI reload 命令）。配置变更流程：

```
yxdp2 管理后台配置变更
    → yxdp2 后端写入 nanobot 容器挂载卷（config.json / .env / skills/）
    → yxdp2 后端调用 Docker API 重启 nanobot 容器
    → nanobot 重新加载配置，重建 IM 长连接（~2-3 秒不可用窗口）
```

约束：
- nanobot 必须跑在独立 Docker 容器中，配置目录通过 volume 挂载
- yxdp2 后端需要 Docker socket 访问权限（仅限重启指定容器）
- 本地直跑 backend（macOS + colima）必须显式设置  
  `DOCKER_HOST=unix:///Users/ryan/.colima/default/docker.sock`
- Compose 场景 backend 必须挂载只读 docker socket：  
  `- /var/run/docker.sock:/var/run/docker.sock:ro`
- 配置变更频率极低（预期数月一次），短暂不可用可接受
- Docker Compose `restart: unless-stopped` 确保容器异常退出时自动恢复

## Implementation Phases

1. Phase 1（P0）：MCP Server + 鉴权 + 身份映射 + 对象 ACL + 工具门禁 + 审计 + 单测
2. Phase 2：nanobot 部署与 IM 接入（Docker 容器化，配置卷挂载）
3. Phase 3：3 个路由 skill + SSE->IM 推送 + `IM_REPORT_STRICT_MODE` + 管理端配置（含容器重启联动）
4. Phase 4：生产加固、升级回归、回滚

## Open Items (Non-blocking)

1. `IM_REPORT_STRICT_MODE` 默认值与 UI 行为
2. 宽松模式报告过期策略
3. nanobot 升级节奏（当前建议 pin `nanobot-ai==0.1.4.post3`）

## Source of Truth

开发基线文件（唯一生效）：
`/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/nanobot-integration-canonical-2026-03-01.md`
