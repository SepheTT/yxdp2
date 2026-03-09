# Skill 跨端文件可用性：DinD 路径映射 + 运行时文件传递 + MCP 文件上传

## Context

Web 端创建的 skill 及其绑定文件，在 Telegram（通过 nanobot MCP）调用时无法正常工作。同时，用户在运行 skill 时上传的文件也无法到达沙箱。需要解决三层问题：

1. **DinD 路径映射**：Docker 后端容器内的路径（`/data/storage/...`）直接传给 `docker run -v`，但 Docker daemon 按宿主机路径解析 → 挂载失败
2. **运行时文件不到达沙箱**：Chat 和 MCP 中用户上传的文件从未传递给 `stage_input_files()` → 沙箱 `/input` 中看不到
3. **MCP 缺少文件上传工具**：Telegram 用户无法通过 nanobot 上传文件到后端

---

## Phase 1：DinD 路径映射

**问题**：后端在 Docker 容器中运行（`STORAGE_ROOT=/data/storage`，volume `./storage:/data/storage`）。当它通过 Docker socket 创建 skill-runtime 沙箱时，`docker run -v /data/storage/sandbox_staged/...:/input:ro` 中的源路径被 Docker daemon 在**宿主机**上解析，而宿主机没有 `/data/storage/` 目录。

**方案**：新增 `SANDBOX_HOST_STORAGE_ROOT` 环境变量做前缀替换。空值 = 不映射（原生部署无影响）。

### 改动

**A. `backend/app/core/config.py`**
- `Settings` 新增 `sandbox_host_storage_root: str`
- `get_settings()` 中：`sandbox_host_storage_root=os.getenv("SANDBOX_HOST_STORAGE_ROOT", "")`

**B. `backend/app/services/general_agent_runtime_service.py`**
- 新增 `_to_host_path(container_path: str) -> str`：
  ```python
  def _to_host_path(container_path: str) -> str:
      """Translate container-internal path to host path for Docker volume mounts.
      No-op when SANDBOX_HOST_STORAGE_ROOT is empty (native deployment).
      """
      settings = get_settings()
      host_root = settings.sandbox_host_storage_root
      if not host_root:
          return container_path
      storage_root = str(settings.storage_root)
      if container_path.startswith(storage_root):
          return host_root + container_path[len(storage_root):]
      return container_path
  ```
- `run_deep_agent()` L209：`input_dir=_to_host_path(str(input_dir))`
- `run_deep_agent()` L205：`skill_dir = _to_host_path(skill_dir) if skill_dir else None`
- 注：`collect_output_artifacts` 用 `docker cp`（不用 `-v`），**不需要映射**

**C. `docker-compose.yml`**
- backend 服务新增：`SANDBOX_HOST_STORAGE_ROOT: ${SANDBOX_HOST_STORAGE_ROOT:-}`
- 用户在 `.env` 中配置实际宿主机路径

---

## Phase 2：运行时文件传递到沙箱

**问题**：用户通过 Chat 附件或 MCP `input_files` 上传的文件从未到达沙箱 `/input`。

当前断裂点：
- Chat：`run_skill` tool 定义无 file 参数（`chat_tools.py:69-92`）；`execute_run_skill()` 调 `run_skill_sync()` 不传文件
- MCP：`run_general_task()` 有 `input_files` 参数但 sync path 完全丢弃（`tools.py:502-510`）
- 执行层：`run_skill_sync()` 无 `input_files` 参数（`general_task_service.py:295`）

**方案**：在整条链路中增加 `runtime_file_ids` 参数，最终合并到 `stage_input_files()` 的 `/input` 目录。

### 改动

**A. `backend/app/services/general_agent_runtime_service.py` — stage_input_files()**

签名改为：`stage_input_files(run_id, bound_files, *, runtime_files=None)`

`runtime_files` 格式同 `bound_files`：`list[dict]`，每个 dict 有 `file_id, stored_path, original_name`。复制逻辑与 bound_files 相同（同样处理名称冲突、路径遍历防护）。

**B. `backend/app/services/general_agent_runtime_service.py` — run_deep_agent()**

- 新增参数 `runtime_files: list[dict] | None = None`
- L189：`input_dir = stage_input_files(run_id, bound_files, runtime_files=runtime_files)`
- L215-218 的 `file_listing` 中也列出 runtime_files（标记 `[用户上传]`）

**C. `backend/app/services/general_task_service.py` — 新增 `_resolve_runtime_files()`**

```python
def _resolve_runtime_files(conn, file_ids: list[str], user_id: str) -> list[dict]:
    """Resolve runtime file IDs to file metadata with access check."""
    from app.core.config import normalize_stored_path
    placeholders = ",".join(["%s"] * len(file_ids))
    rows = fetch_all(conn, f"""
        SELECT file_id, stored_path, original_name
        FROM files
        WHERE file_id IN ({placeholders})
          AND lifecycle_status = 'active'
          AND (uploaded_by = %s OR uploaded_by = 'default'
               OR visibility_scope = 'system')
    """, tuple(file_ids) + (user_id,))
    return [{**dict(r), "stored_path": normalize_stored_path(r["stored_path"])} for r in rows]
```

**D. `backend/app/services/general_task_service.py` — run_skill_sync()**

- 新增参数 `runtime_file_ids: list[str] | None = None`
- 在 bound_files resolve 之后：
  ```python
  runtime_files = []
  if runtime_file_ids:
      runtime_files = _resolve_runtime_files(conn, runtime_file_ids, user_id)
  ```
- 传给 `_execute_deep_agent(..., runtime_files=runtime_files)`
- INSERT 中写入 `input_files_json`（字段已存在，当前只有 async path 在写）
- **NO_BOUND_FILES 判断调整**：`if not bound_files and not runtime_files and not has_bundle: raise ValueError("NO_BOUND_FILES")`

**E. `backend/app/services/general_task_service.py` — _execute_deep_agent()**

- 新增参数 `runtime_files: list[dict] | None = None`
- 传给 `run_deep_agent(..., runtime_files=runtime_files)`

**F. `backend/app/llm/chat_tools.py` — execute_run_skill()**

- L276：从 context 读取 `attachment_file_ids`
- L350：传给 `run_skill_sync(..., runtime_file_ids=attachment_file_ids)`

**G. `backend/app/api/v1/chat.py` — tool_context 传递文件 ID**

- L458 之后，将当前消息的所有附件 file_id 放入 tool_context：
  ```python
  all_file_ids = [s["file_id"] for s in all_snapshots]
  if all_file_ids:
      tool_context["attachment_file_ids"] = all_file_ids
  ```
  其中 `all_snapshots`（L389）已包含 upload + reference 的完整列表

**H. `backend/app/mcp/tools.py` — run_general_task() sync path**

- L502-510：将 `input_files` 传给 `run_skill_sync`：
  ```python
  result = run_skill_sync(
      conn, skill_id=skill_id, version=version,
      input_text=input_text,
      user_id=caller_user_id, is_admin=caller_is_admin,
      runtime_file_ids=input_files,
  )
  ```

---

## Phase 3：MCP 文件上传工具

**问题**：Telegram 用户通过 nanobot 发送文件，但 nanobot 没有办法把文件上传到后端 `files` 表。`run_general_task` 的 `input_files` 参数接受 file_id，但 nanobot 没有获取 file_id 的手段。

**方案**：新增 `upload_file` MCP 工具，接受 base64 内容，返回 file_id。

### 改动

**A. `backend/app/mcp/tools.py` — 新增 upload_file**

```python
@mcp.tool(name="upload_file", description="Upload a file to the system. Returns file_id for use with run_general_task.")
@mcp_tool_wrapper("upload_file")
def upload_file(
    conn, identity: McpIdentity,
    filename: str,
    content_base64: str,
) -> dict:
    """Decode base64 → save to uploads dir → insert files table → return file_id."""
```

- 大小限制：10MB（base64 ~13MB 字符串）
- `uploaded_by` = `identity.platform_user_id or identity.im_user_id`
- `visibility_scope = "user"`, `source_channel = "mcp"`
- 返回 `{"file_id": ..., "original_name": ..., "size_bytes": ...}`

**B. Nanobot agent prompt 更新**

`infra/nanobot/config/agents/main.md` — 添加说明：上传文件后用返回的 file_id 调 run_general_task(input_files=[...])

---

## 文件清单

| 文件 | Phase | 改动 |
|------|-------|------|
| `backend/app/core/config.py` | 1 | +2 行（sandbox_host_storage_root） |
| `backend/app/services/general_agent_runtime_service.py` | 1+2 | `_to_host_path()` + `stage_input_files` 增加 runtime_files + `run_deep_agent` 增加参数 |
| `docker-compose.yml` | 1 | backend env 增加 SANDBOX_HOST_STORAGE_ROOT |
| `backend/app/services/general_task_service.py` | 2 | `run_skill_sync` + `_execute_deep_agent` 增加 runtime_files + `_resolve_runtime_files()` |
| `backend/app/llm/chat_tools.py` | 2 | `execute_run_skill` 读取 attachment_file_ids |
| `backend/app/api/v1/chat.py` | 2 | tool_context 传递 file_ids |
| `backend/app/mcp/tools.py` | 2+3 | run_general_task 传递 input_files + 新增 upload_file |
| `infra/nanobot/config/agents/main.md` | 3 | 文件上传说明 |
| `backend/tests/unit/test_deep_agent_runtime.py` | 1+2 | _to_host_path 测试 + runtime_files staging 测试 |

---

## 验证

### Phase 1 验证
```bash
# 1. 设置环境变量（.env）
SANDBOX_HOST_STORAGE_ROOT=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/storage

# 2. 重启 Docker 后端
docker-compose up -d backend

# 3. 从 Telegram 调用一个有 KB 绑定文件的 skill（如小灵通18）
#    验证文件正确挂载到沙箱 /input
```

### Phase 2 验证
```bash
# 1. 单元测试
cd backend && source .venv/bin/activate
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest tests.unit.test_deep_agent_runtime -v

# 2. Web Chat 端到端：上传 CSV → 调用 skill → 验证 skill 能读到 /input 中的 CSV

# 3. MCP 端到端：调 run_general_task(input_files=[...]) → 验证文件到达沙箱
```

### Phase 3 验证
```bash
# 从 Telegram 发送文件 → nanobot 调 upload_file → 返回 file_id
# → nanobot 调 run_general_task(input_files=[file_id]) → skill 能读到文件
```
