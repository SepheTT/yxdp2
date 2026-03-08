# Skill Studio 对话中绑定知识库文件

## Context

用户通过 LLM 对话创建 skill 后，需要手动去 KB 页面绑定知识库文件。希望在对话中直接完成绑定，减少操作步骤。

## 方案

在 `skill_studio.py` 中新增 2 个工具：`list_kb_files` 和 `bind_kb_files`，复用已有的 `kb_service` 函数，无需改动其他模块。

---

## 改动清单

### 1. `backend/app/api/v1/skill_studio.py`（唯一生产代码改动）

**A. STUDIO_TOOLS 新增 2 个工具定义：**

| 工具 | 参数 | 用途 |
|------|------|------|
| `list_kb_files` | 无（skill_id 从 context 获取） | 列出可绑定的 KB 文件，标记已绑定状态 |
| `bind_kb_files` | `doc_ids: string[]`（必填） | 批量绑定选中的文件到已创建的 skill |

**B. TOOL_TIMEOUTS 新增：**
- `list_kb_files: 10`
- `bind_kb_files: 10`

**C. 新增 `_execute_list_kb_files`：**
- 检查 `context["created_skill_id"]`，无则报错
- 调用 `kb_service.get_selectable_kb(conn, skill_id)`
- 精简返回字段（doc_id, doc_title, doc_type, already_bound），节省 token
- 空列表时返回提示信息

**D. 新增 `_execute_bind_kb_files`：**
- 检查 `created_skill_id` 和 `doc_ids` 非空
- 循环调用 `kb_service.bind_existing_doc()`，逐个记录状态
- `already_bound` ValueError 优雅处理（不报错，标记状态）
- 单次 `conn.commit()` 保证原子性
- 返回 summary 帮助 LLM 生成自然语言回复

**E. 注册到 STUDIO_TOOL_EXECUTORS**

**F. 更新 `_STUDIO_SYSTEM_PROMPT`：**
- 阶段 3 末尾：创建成功后主动询问"要绑定知识库文件吗？"
- 新增阶段 3.5（绑定知识库）：
  - 调用 list_kb_files 展示列表（用编号方便选择）
  - 用户选择后调用 bind_kb_files 批量绑定
  - 无可用文件时告知可稍后上传
  - 用户不需要时跳过

### 2. `backend/tests/unit/test_skill_studio_api.py`（新增测试）

| 测试 | 覆盖 |
|------|------|
| test_list_kb_tool_exists | 工具定义存在 |
| test_bind_kb_tool_exists | 工具定义存在，doc_ids 必填 |
| test_list_kb_no_skill_error | 未创建 skill 时返回错误 |
| test_list_kb_empty | 无可用文件时返回提示 |
| test_list_kb_with_docs | 正常返回精简字段 |
| test_bind_kb_no_skill_error | 未创建 skill 时返回错误 |
| test_bind_kb_empty_ids | 空数组报错 |
| test_bind_kb_success | 批量绑定成功 |
| test_bind_kb_already_bound | 重复绑定优雅处理 |
| test_bind_kb_doc_not_found | 文档不存在返回 error 状态 |

## 不需要改动

- **前端**：Studio UI 通过 `StudioToolInvocationPart` 通用机制渲染工具调用和结果，无需改动
- **schema**：请求/响应 schema 不变
- **feature flag**：Studio 工具直接调用 service 函数，不经过 KB API 路由
- **kb_service.py**：纯复用，不改动

## 复用的现有函数

- `kb_service.get_selectable_kb(conn, skill_id)` → 返回带 `already_bound` 的文档列表（`backend/app/services/kb_service.py`）
- `kb_service.bind_existing_doc(conn, skill_id, doc_id, ...)` → 单个绑定，含 UniqueViolation 处理（`backend/app/services/kb_service.py`）

## 验证

1. `PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest discover -s backend/tests -p 'test_skill_studio*.py' -v`
2. 启动后端，在 Skill Studio 对话中创建技能后，验证 LLM 主动提示绑定 → 调用 list_kb_files → 用户选择 → 调用 bind_kb_files → 绑定成功
