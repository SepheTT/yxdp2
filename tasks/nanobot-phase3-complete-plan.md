# Phase 3 补完计划：IM_REPORT_STRICT_MODE + Agent 轮询增强

## Context

Phase 3 主体（HMAC Proxy + 管理端配置 CRUD + 前端页面）已合入 main。但 canonical 文档 Phase 3 还包含两项未实现：
1. `IM_REPORT_STRICT_MODE` — 控制 MCP `get_review_report` 返回内容的详细程度
2. Agent 轮询指引 — nanobot agent prompt 中只有一句话，缺乏具体轮询逻辑

SSE→IM 主动推送经调研确认 nanobot 没有外部 push API（GitHub Roadmap 有提议但尚未实现），采用方案 A（轮询模式）：nanobot agent 在 MCP 工具调用层面轮询 `get_review_status`，完成后取报告返回用户。

**分支**：`feat/nanobot-phase3-complete` 从 `main` 创建。

---

## 设计

### 1. IM_REPORT_STRICT_MODE

**目的**：防止完整医疗报告（含患者信息、findings、证据引用）泄露到 IM 聊天记录中。

**行为**：
- **严格模式** (`true`，默认)：MCP `get_review_report` 返回最小必要状态摘要，不含 run_id/case_name/overall_summary/findings/证据/报告链接
- **宽松模式** (`false`)：返回完整报告（当前行为不变）

**严格模式返回格式**（精简版）：
```json
{
  "status": "success",
  "final_outcome": "normal",
  "overall_risk_level": "low",
  "finding_count": 3,
  "errors": [],
  "warnings": [],
  "strict_mode": true,
  "strict_mode_hint": "完整报告请在受控 Web 端查看（需登录/鉴权）"
}
```

**实现位置**：在 `backend/app/mcp/tools.py` 的 `get_review_report` 工具函数中，拿到完整 detail 后根据配置裁剪。不修改 `review_service.py`，裁剪逻辑仅在 MCP 层。

**设计决策**：
- 裁剪在 MCP 工具层而非 service 层，因为只有 IM 渠道需要限制，Web 前端仍需完整数据
- **不返回 `report_url` / `run_id` / `case_name`**：当前 `GET /api/v1/reviews/{run_id}` 无鉴权，任何可分享标识都可能形成旁路
- **不返回 `overall_summary`**：该字段由 LLM 从病例上下文推理生成，可能包含可识别患者信息（如药品+诊断组合），不能假设安全（P1 修复）
- `finding_count` 保留（仅数字，不含敏感内容），让用户知道有多少发现点
- `errors` 和 `warnings` 保留，但必须做安全裁剪（条数上限、长度上限、去除原始堆栈和原文片段）
- 风险枚举仅使用系统实际值 `high/medium/low`，不包含 `critical`（P2 修复）
- **Phase 完成门槛（阻塞项）**：在 `/api/v1/reviews/{run_id}` 与 `/api/v1/reviews/{run_id}/export` 完成鉴权前，不得宣称 strict mode 的 P0 泄露路径已完全关闭

### 2. Agent Prompt 增强

增强 `infra/nanobot/config/agents/main.md`，为 nanobot LLM 提供具体的轮询策略：

- 创建审评后立即告知用户"审评已提交，正在处理中"
- 每 10-15 秒轮询一次 `get_review_status`
- 轮询期间给用户中间反馈（"仍在处理中，已耗时 X 秒"）
- 最多轮询 40 次（约 10 分钟），超时则告知用户稍后手动查看
- 到达终态（`success`/`failed`/`blocked`）后都调用一次 `get_review_report` 获取终态摘要
- 严格模式下引导用户在受控 Web 端查看完整报告（不在 IM 中提供直链）

---

## 文件清单

### 修改文件（2 + 1 阻塞项）

| 文件 | 修改内容 |
|------|---------|
| `backend/app/mcp/tools.py` | `get_review_report` 增加 strict mode 裁剪逻辑，新增 `_strict_mode_summary` 辅助函数 |
| `infra/nanobot/config/agents/main.md` | 增强轮询策略 + strict mode 指引 |
| `backend/app/api/v1/reviews.py` | （阻塞项）为详情与导出接口增加鉴权，关闭 run_id 旁路 |

### 新建文件（1 个）

| 文件 | 职责 |
|------|------|
| `backend/tests/unit/test_mcp_strict_mode.py` | strict mode 裁剪逻辑单测 |

---

## 实现步骤

### Step 1: `backend/app/core/config.py`

无需新增字段。`im_report_strict_mode` 已在 Phase 3 主体中添加。

不再需要 `frontend_base_url`，因为严格模式不返回 `report_url`（前端报告页无鉴权，返回链接会旁路数据保护）。

### Step 2: `backend/app/mcp/tools.py` — `get_review_report` 裁剪

当前代码（第 254-266 行）：

```python
@mcp.tool(name="get_review_report", description="Get the full report of a completed review")
@mcp_tool_wrapper("get_review_report")
def get_review_report(conn, identity: McpIdentity, run_id: str) -> dict:
    from app.services.review_service import get_review_detail

    acl_error = check_review_access(conn, run_id=run_id, identity=identity)
    if acl_error:
        raise McpToolError("forbidden", acl_error)

    detail = get_review_detail(conn, run_id)
    if detail is None:
        raise McpToolError("error", "NOT_FOUND", f"Review run {run_id} not found")
    return detail
```

修改为：

```python
@mcp.tool(name="get_review_report", description="Get the full report of a completed review")
@mcp_tool_wrapper("get_review_report")
def get_review_report(conn, identity: McpIdentity, run_id: str) -> dict:
    from app.services.review_service import get_review_detail
    from app.core.config import get_settings

    acl_error = check_review_access(conn, run_id=run_id, identity=identity)
    if acl_error:
        raise McpToolError("forbidden", acl_error)

    detail = get_review_detail(conn, run_id)
    if detail is None:
        raise McpToolError("error", "NOT_FOUND", f"Review run {run_id} not found")

    settings = get_settings()
    if settings.im_report_strict_mode:
        return _strict_mode_summary(detail)
    return detail
```

新增辅助函数（tools.py 模块级别）：

```python
def _strict_mode_summary(detail: dict) -> dict:
    """Strip sensitive findings/evidence/summary for IM channel safety."""
    return {
        "status": detail["status"],
        "final_outcome": detail.get("final_outcome"),
        "overall_risk_level": detail.get("overall_risk_level"),
        "finding_count": len(detail.get("findings", [])),
        "errors": _sanitize_messages(detail.get("errors", [])),
        "warnings": _sanitize_messages(detail.get("warnings", [])),
        "strict_mode": True,
        "strict_mode_hint": "完整报告请在受控 Web 端查看（需登录/鉴权）",
    }
```

注意：不返回 `overall_summary`（可能含患者信息）和 `report_url`（前端报告页无鉴权）。

新增辅助函数：

```python
def _sanitize_messages(values: object, max_items: int = 3, max_len: int = 120) -> list[str]:
    """Best-effort sanitize for IM channel.

    Accepts list/tuple/set/str/None/other object:
    - sequence -> iterate items
    - str -> wrap as single item
    - None -> empty
    - others -> wrap as single item
    """
    out: list[str] = []
    if values is None:
        src = []
    elif isinstance(values, (list, tuple, set)):
        src = list(values)
    elif isinstance(values, str):
        src = [values]
    else:
        src = [values]
    for item in src[:max_items]:
        text = " ".join(str(item).split())
        if len(text) > max_len:
            text = text[:max_len] + "..."
        out.append(text)
    return out
```

### Step 2.5（阻塞项）: `backend/app/api/v1/reviews.py` 鉴权加固

为以下接口增加鉴权（`X-Admin-Token` 或后续统一登录态）：
- `GET /api/v1/reviews/{run_id}`
- `GET /api/v1/reviews/{run_id}/export`

未完成此步前，Phase 3 仅可标记为“IM 通道脱敏已完成”，不可标记为“P0 全关闭”。

### Step 3: `infra/nanobot/config/agents/main.md`

替换现有规则部分为：

```markdown
---
name: 药学点评 IM 助手
model: ${LLM_MODEL_NAME}
mcpServers:
  - yxdp2
temperature: 0.1
---

你是药学点评系统的 IM 助手。你可以通过 MCP 工具帮助用户完成以下任务：

## 能力

1. **知识库搜索**：查询药品信息、用药指南、临床指南（search_kb）
2. **创建审评**：上传处方/病历文件后发起药学点评（create_review）
3. **查询审评状态**：查看审评进度（get_review_status）
4. **获取审评报告**：获取完成的审评详细报告（get_review_report）
5. **查看审评列表**：查看历史审评记录（list_reviews）
6. **通用任务**：翻译、总结、分析等通用处理（run_general_task）

## 规则

### 审评轮询流程
1. 调用 `create_review` 后，立即告知用户"审评已提交，正在处理中，请稍候..."
2. 每隔约 15 秒调用一次 `get_review_status` 查询状态
3. 轮询期间每 2-3 次给用户一次反馈："仍在处理中..."
4. 当 `status` 为 `success`、`failed` 或 `blocked` 时停止轮询
5. 到达终态后调用 `get_review_report` 获取终态摘要
6. 如果报告包含 `strict_mode: true`，告知用户：审评已完成，共发现 N 个问题点，风险等级为 X；完整报告请在受控 Web 端查看（需登录/鉴权）
7. 如果报告包含完整 findings（无 `strict_mode` 字段），用简洁中文总结关键发现（药品名、风险等级、建议）
8. 最多轮询 40 次（约 10 分钟），超时后告知用户稍后使用 `get_review_status` 手动查看

### 报告展示
- `failed` 或 `blocked` 状态：告知用户审评未成功完成，根据报告中的 `errors` 和 `warnings` 字段说明原因
- `overall_risk_level` 为 `high` 时，醒目提示用户关注
- 风险等级枚举：`high`（高）、`medium`（中）、`low`（低）

### 其他规则
- 涉及患者信息时提醒用户注意隐私保护
- 不确定时引导用户使用知识库搜索获取准确信息
- 用户问非医疗问题时可以正常回答，不必强制使用 MCP 工具
```

### Step 4: `backend/tests/unit/test_mcp_strict_mode.py`

测试用例（4 项）：

1. **strict mode 开启返回精简字段** — mock `get_settings()` 返回 `im_report_strict_mode=True`，验证返回 dict 不含 `run_id`、`case_name`、`findings`、`evidence`、`doctor_report`、`overall_summary`、`report_url`，但含 `strict_mode`、`finding_count`、`errors`、`warnings`
2. **strict mode 关闭返回完整 detail** — mock `im_report_strict_mode=False`，验证返回的 detail 包含 `findings` 和 `overall_summary` 字段
3. **errors/warnings 在 strict mode 中保留且被裁剪** — 验证最大条数、最大长度和类型标准化（list / str / None）
4. **空 findings 处理** — detail 无 findings 或 findings=[] 时 `finding_count=0`

---

## 验证方式

```bash
# 1. 单测
cd backend
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest tests.unit.test_mcp_strict_mode -v

# 2. 全量回归
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest discover -s tests -p 'test_*.py' -v

# 3. 手动验证 strict mode（需启动服务）
# 默认 IM_REPORT_STRICT_MODE=true
curl -X POST http://localhost:9000/ \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_review_report","arguments":{"run_id":"some-run-id"}}}'
# 期望：返回精简摘要（无 run_id/case_name/findings/report_url/overall_summary）

# 设置 IM_REPORT_STRICT_MODE=false 重启后
# 期望：返回完整 detail（含 findings + evidence）
```

---

## Review 修复记录

### R1（4 项）

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 1 | P0 | strict mode 返回 `report_url` 且暴露 `run_id`，前端 `GET /reviews/{run_id}` 无鉴权，存在旁路 | 移除 `report_url`/`run_id`/`case_name`，并增加 reviews 接口鉴权为阻塞项 |
| 2 | P1 | `overall_summary` 由 LLM 从病例推理生成，可能含可识别患者信息，不能假设安全 | strict mode 不再返回 `overall_summary` |
| 3 | P1 | strict 返回无 `errors`/`warnings`，但 prompt 要求 failed 时说明原因；`get_review_status` 也不含错误详情 | strict mode 返回中保留 `errors` 和 `warnings`，并做安全裁剪 |
| 4 | P2 | prompt 中 `critical` 风险等级不存在，系统实际枚举为 `high/medium/low` | 移除 `critical`，prompt 仅引用 `high/medium/low` |
