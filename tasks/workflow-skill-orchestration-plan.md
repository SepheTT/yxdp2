# 工作流 Skill 编排方案（画布拖拽 + Skill 串联）

> 状态：修订中（v4，基于 Codex 三轮评审修订）
> 日期：2026-03-30
> 关联：tasks/Skilldev.md（原始设计文档）

---

## 1. 目标

在 Skill Studio 中新增"工作流编排"创建方式，用户通过 React Flow 画布拖拽已有 Skill 节点 + 少量内置控制节点，编排出确定性的多步执行流程。编排结果保存为一个 `runtime_mode = 'workflow'` 的 Skill，复用现有的技能管理、运行、权限基础设施。

### 核心价值

- 当前 Chat 的多 Skill 编排依赖 LLM 自主决策，不可控、不可重复
- 工作流 Skill 提供确定性的执行顺序：每次都按用户定义的流程走，结果可预期
- 用户不需要写代码，拖拽即可创建复杂流程

### 使用场景

| 场景 | 创建者 | 子 Skill 来源 | visibility_scope | 谁能运行 |
|------|--------|-------------|-----------------|---------|
| 管理员制作系统级工作流 | admin | 仅系统级 Skill（`visibility_scope='system'`） | `system` | 所有用户 |
| 用户制作个人工作流 | member | 自己有权使用的 Skill（自建 + 已安装 + 系统级） | `user` | 仅创建者 |

### 非目标

1. 本次不做 Skill 内部原子节点拆分（LLM/RAG/代码等原子能力应做成普通 Skill 再当节点用）
2. 不做并行分支执行（V1 只支持线性链 + 单层 if/else）
3. 不做循环节点（for/while）
4. 不做画布内实时执行可视化（V1 复用 skill-run 页面 + progress event）
5. 不做独立的"工作流"实体，一切都是 Skill
6. **V1 不上技能市场**——不支持工作流 Skill 的市场上架和跨用户安装
7. 不做节点间精确字段映射（**V1 只支持 text-only 子 Skill**：输入输出均为纯文本）

---

## 2. 关键设计决策

### 2.1 版本冻结

**工作流发布时，冻结所有子 Skill 到具体 `skill_version_id`。**

- 编辑态：节点引用 `skill_id`，默认跟随最新发布版本
- 发布时：系统自动解析每个子 Skill 当前的 published version，写入 `frozen_versions`
- 运行时：严格使用冻结的 version_id 加载执行
- 升级：画布中显示"Skill X 有新版本可用"提示，用户手动确认升级后重新发布

### 2.2 不上市场

V1 工作流 Skill 不进入技能市场：
- 市场上架时拦截 `runtime_mode='workflow'`
- admin 创建的系统级工作流，所有用户通过"我的技能"或 Chat 直接使用，无需安装
- 后续如需上市场，再补 dependency manifest + 递归安装

### 2.3 子 Skill 可用性约束

| 工作流类型 | 节点面板可选范围 | 约束原因 |
|-----------|----------------|---------|
| 系统级（admin 创建） | 仅 `visibility_scope='system'` 的 Skill | 确保所有用户都能访问子 Skill |
| 个人级（用户创建） | 自建 + 已安装 + 系统级 | 运行身份是创建者自己 |

### 2.4 运行时授权校验

**每次执行前，逐个检查冻结的子 Skill 对当前 runner 是否仍可访问：**

- 子 Skill 被删除/下架 → fail-fast，提示"工作流中的 XX 技能不可用，请编辑工作流"
- 用户卸载了某个已安装的子 Skill → fail-fast，提示"XX 技能已卸载，请重新安装或编辑工作流"
- 子 Skill visibility 变更导致当前用户无权 → fail-fast

**不允许绕过授权跑冻结版本**——冻结只锁定"用哪个版本"，不越过权限边界。

### 2.5 失败策略

V1 采用 **fail-fast + 条件节点可接住失败**：

- 子 Skill 执行抛异常 → 记录 StepResult(status='failed', error=...)
- 如果该节点后面接了条件节点，条件节点可通过 `is_success` 检查走分支
- 如果后面不是条件节点 → 整个 workflow fail-fast
- 不做 retry / continue / timeout 策略

### 2.6 图语法约束（V1）

- 恰好 1 个 start 节点，1+ 个 end 节点
- start/skill 节点：最多 1 入 1 出
- 条件节点：1 入 2 出（yes/no）
- **end 节点允许多入**（多个分支可以各自连到同一个 end 或各自连到独立 end）
- **skill 节点不允许多入**（输入来源必须唯一）
- 无环路
- 所有节点从 start 可达

### 2.7 系统级 Skill/Workflow 免安装运行

当前 `skill_run_service.py` 对非 owner 有 install gate 检查，`chat_tools.py` / `general_task_service.py` 的技能发现、精确名匹配、auto-match 也依赖 `skill_installs`。对 `visibility_scope='system'` 的 Skill（包括 workflow）统一采用 **"system published 即可运行，不依赖 install 记录"** 的合同：

```python
# skill_run_service.py / chat_tools.py / general_task_service.py 中的改动
if skill["visibility_scope"] == "system":
    pass  # 系统级 Skill 免安装，所有认证用户可运行 / 可发现 / 可匹配
else:
    check_install_or_ownership(...)  # 非系统级仍需安装/拥有
```

具体行为：

- `POST /skills/{id}/run-stream` / `skill-run` 页面：system Skill 可直接运行，无需安装
- Chat `list_skills` / runnable 标记：system Skill 即使没有 install 记录，也应出现在可运行列表里
- Chat `run_skill` 精确名匹配：system Skill 可被直接命中
- Chat auto-match（`_resolve_general_skill`）：system Skill 进入候选集，不再要求 install 记录
- 版本解析：如果不存在用户 install / system install 记录，则 system Skill 直接取 latest published version

**这个改动不仅对 workflow 有效，对所有 system Skill 都生效**。这是合理的行为修正，system Skill 本来就应该所有人可用。

不采用"发布时自动创建 system install 记录"方案，因为会污染 `skill_installs` 表。

### 2.8 子节点 Eligibility（V1 硬规则）

V1 可作为工作流子节点的 Skill 必须满足：

| 规则 | 说明 |
|------|------|
| `runtime_mode != 'workflow'` | **禁止工作流嵌套工作流** |
| 有 published version | 子 Skill 必须可执行 |
| `status != 'archived'` | 不能引用已下架的 Skill |

`available-for-workflow` API 和发布校验中都强制执行这些规则。

不额外限制"带结构化 input_schema 的 Skill"——V1 的 input 是整段文本传入 `input_text`，子 Skill 的 `input_schema` 只用于 skill-run 页面表单渲染，不影响通过文本被调用。

### 2.9 父子 Run 展示策略

- **Session history / RunHistoryDrawer**：只显示父 workflow run；点开后展开每步 trace
- **全局 audit 页面**：默认过滤 `parent_run_id IS NOT NULL`，只显示顶层 run；可选开关"显示子 run"
- **子 run 不单独出现在任何列表中**，只作为父 run 的 detail 可见
- **统计/计数一律以顶层 run 为准**：run count、lifecycle 统计等默认排除 `parent_run_id IS NOT NULL` 的子 run
- **删除工作流 run 时级联删除子 run**

### 2.10 `parent_run_id` 传递方式

`run_skill_sync` 新增显式参数 `parent_run_id: str | None = None`，不走 `options_override`：

```python
def run_skill_sync(
    conn, *,
    skill_id: str,
    version: dict,
    input_text: str,
    ...
    parent_run_id: str | None = None,  # 新增，显式参数
) -> dict:
```

子 run 创建时写入 `general_runs.parent_run_id`。

### 2.11 `workflow_trace_json` 写入责任

**由 `run_skill_sync` 的成功/失败收尾阶段写入父 run 记录**，与 `agent_trace_json`、`output_artifacts_json`、`warnings_json` 在同一个 UPDATE 语句中落库：

```python
# general_task_service.py run_skill_sync 成功收尾
execute(conn, """
    UPDATE general_runs SET
        status = 'success',
        output = %s,
        output_artifacts_json = %s,
        warnings_json = %s,
        workflow_trace_json = %s,    -- 新增
        ...
    WHERE run_id = %s
""", (..., json.dumps(workflow_trace), ..., run_id))
```

`_execute_workflow` 返回值中包含 `workflow_trace`，由 `run_skill_sync` 负责持久化。

---

## 3. 产品设计

### 3.1 创建入口

Skill Studio 主页启用"流程编辑器"卡片：

```
创建 Skill 的三种方式：
  1. Prompt 编辑器（手写提示词）      ← 已有
  2. AI 对话创建（AI 帮你写）         ← 已有
  3. 流程编辑器（画布拖拽）            ← 本次启用
```

路由：`/skill-studio/flow`（已有占位页面）

### 3.2 画布界面

```
┌─────────────────────────────────────────────────────────────────────┐
│ 顶部栏：[工作流名称输入框]  [保存草稿] [测试运行] [发布]              │
├───────────┬─────────────────────────────────────────────────────────┤
│           │                                                         │
│ 节点面板   │                  React Flow 画布                        │
│           │                                                         │
│ ┌───────┐ │     [开始] ──→ [病历质控 v2] ──→ [条件判断]             │
│ │▶ 开始  │ │                                    ↓是    ↓否          │
│ │■ 结束  │ │                              [生成报告]  [标记问题]     │
│ │⑂ 条件  │ │                                    ↓        ↓         │
│ │──────  │ │                                 [结束]   [结束]        │
│ │可用技能 │ │                                                       │
│ │ 病历质控│ │   ⚠ "Skill X 有新版本 v3 可用"                        │
│ │ PPT生成│ │                                                       │
│ │ ...    │ │                                                       │
│ └───────┘ │                                                         │
│           │                                                         │
├───────────┴─────────────────────────────────────────────────────────┤
│ 选中节点属性面板：[选择技能▼] [版本: v2 ⚠有更新] [输入映射: 上一步]   │
└─────────────────────────────────────────────────────────────────────┘
```

### 3.3 节点类型

| 节点 | 类型 | 数量限制 | 入边 | 出边 |
|------|------|---------|------|------|
| **开始** | 内置 | 恰好 1 个 | 0 | 1 |
| **结束** | 内置 | 1+ 个 | 1+（允许多入） | 0 |
| **条件判断** | 内置 | 不限 | 1 | 2（yes/no） |
| **Skill 节点** | 动态 | 不限 | 1 | 1 |

### 3.4 运行体验

工作流 Skill 发布后：

- 出现在技能管理 / 我的技能列表，标记为"工作流"标签
- 在 skill-run 页面运行：用户输入 → 后台按定义顺序逐步执行 → 每步发送 progress event → 返回最终结果
- 在 Chat 中可被 LLM 当工具调用
- **不出现在技能市场**

---

## 4. 技术设计

### 4.1 数据模型

#### workflow_definition_json

存储在 `skill_versions.compiled_dsl_json`，通过 `format: "workflow_v1"` 区分：

```json
{
  "format": "workflow_v1",
  "nodes": [
    {
      "id": "start_1",
      "type": "start",
      "position": { "x": 100, "y": 200 },
      "data": {}
    },
    {
      "id": "skill_1",
      "type": "skill",
      "position": { "x": 400, "y": 200 },
      "data": {
        "skill_id": "71a193d9-...",
        "skill_name": "病历质控",
        "input_mode": "prev_output",
        "input_template": null
      }
    },
    {
      "id": "condition_1",
      "type": "condition",
      "position": { "x": 700, "y": 200 },
      "data": {
        "condition_type": "contains",
        "condition_value": "合格"
      }
    },
    {
      "id": "skill_2",
      "type": "skill",
      "position": { "x": 1000, "y": 100 },
      "data": {
        "skill_id": "abc123...",
        "skill_name": "生成报告",
        "input_mode": "prev_output",
        "input_template": null
      }
    },
    {
      "id": "end_yes",
      "type": "end",
      "position": { "x": 1300, "y": 100 },
      "data": {}
    },
    {
      "id": "end_no",
      "type": "end",
      "position": { "x": 1300, "y": 300 },
      "data": {}
    }
  ],
  "edges": [
    { "id": "e1", "source": "start_1", "target": "skill_1" },
    { "id": "e2", "source": "skill_1", "target": "condition_1" },
    { "id": "e3", "source": "condition_1", "target": "skill_2", "sourceHandle": "yes" },
    { "id": "e4", "source": "condition_1", "target": "end_no", "sourceHandle": "no" },
    { "id": "e5", "source": "skill_2", "target": "end_yes" }
  ],
  "frozen_versions": null
}
```

**编辑态**：`frozen_versions = null`

**发布态**：`frozen_versions` 自动填充：

```json
{
  "frozen_versions": {
    "skill_1": {
      "skill_id": "71a193d9-...",
      "skill_version_id": "v2-id-xxx",
      "version_label": "v2",
      "frozen_at": "2026-03-30T10:00:00Z"
    },
    "skill_2": {
      "skill_id": "abc123...",
      "skill_version_id": "v1-id-yyy",
      "version_label": "v1",
      "frozen_at": "2026-03-30T10:00:00Z"
    }
  }
}
```

#### StepResult 结构

子 Skill 执行结果的标准化结构，不依赖文本解析判断状态：

```python
class StepResult:
    node_id: str
    skill_id: str | None        # skill 节点有值，start/end/condition 为 None
    status: str                 # "success" | "failed" | "skipped"
    output: str                 # 输出文本
    error: str | None           # 失败时的错误信息
    child_run_id: str | None    # 子 Skill 在 general_runs 中的 run_id
    artifacts: list[dict]       # 产出文件
    duration_ms: int            # 从 general_runs 回查或计时器测量
```

**`duration_ms` 来源**：不依赖 `run_skill_sync()` 返回值（当前不返回此字段），而是在 `_execute_workflow` 中对每个子 Skill 调用前后计时。

#### 数据库改动

`general_runs` 表新增两列：

| 列 | 类型 | 说明 |
|----|------|------|
| `parent_run_id` | String, nullable | 子 run 指向父 workflow run |
| `workflow_trace_json` | Text, nullable | 仅父 run 使用，存储 StepResult 列表 |

### 4.2 后端 API 合同

**不新建 workflow 专用路由，复用现有 Skill API。** 以下是具体改动：

#### 4.2.1 Schema 改动

`backend/app/schemas/skills.py`：

```python
# 扩展 RuntimeMode
RuntimeMode = Literal["default", "deep_agent", "workflow"]

# CreateSkillRequest 不变（创建时还没有 workflow 定义）

# CreateSkillVersionRequest 扩展
class CreateSkillVersionRequest(BaseModel):
    # ... 现有字段保持不变 ...
    runtime_mode: RuntimeMode = "default"
    # 新增（仅 workflow 使用）：
    workflow_definition: Optional[dict] = None  # 画布定义 JSON
```

#### 4.2.2 现有路由行为变化

| 路由 | 当前行为 | workflow 场景下的变化 |
|------|---------|-------------------|
| `POST /skills` | 创建 Skill | 无变化 |
| `POST /skills/{id}/versions` | 创建版本 | `runtime_mode='workflow'` 时，`workflow_definition` 写入 `compiled_dsl_json` |
| `POST /skills/{id}/versions/save-and-publish` | 保存并发布 | workflow 版本：先校验 → 冻结版本 → 发布 |
| `POST /skills/{id}/publish` | 发布版本 | workflow 版本：触发 workflow 专用校验 + 版本冻结 |
| `POST /skills/{id}/validate` | 校验版本 | workflow 版本：走 workflow 专用校验器（DAG/节点/权限） |
| `GET /skills/{id}` | 获取 Skill | 返回中 `runtime_mode` 可能为 `'workflow'` |
| `GET /skills/{id}/run-config` | 运行配置 | `runtime_mode='workflow'` 传到前端 |
| `POST /skills/{id}/run-stream` | 运行 | 走 `run_skill_sync` → `_execute_workflow` 分支 |

#### 4.2.3 新增路由

| 路由 | 方法 | 说明 |
|------|------|------|
| `GET /skills/available-for-workflow` | GET | 返回可拖入画布的 Skill 列表 |

Query 参数：`scope=system|user`

返回字段：

```json
{
  "skills": [
    {
      "skill_id": "...",
      "skill_name": "病历质控",
      "skill_code": "...",
      "visibility_scope": "system",
      "runtime_mode": "default",
      "latest_published_version_id": "v2-id",
      "latest_version_label": "v2",
      "clinical_intent": "..."
    }
  ]
}
```

过滤规则（硬编码）：
- 排除 `runtime_mode = 'workflow'`（禁止子工作流）
- 排除 `status = 'archived'`
- 排除无 published version 的 Skill
- 当 `scope=system` 时只返回 `visibility_scope='system'`
- 当 `scope=user` 时返回当前用户可用的（自建 + 已安装 + 系统级）

#### 4.2.4 Session Runs API 合同变更

`GET /chat/sessions/{session_id}/runs`（现有 API）：

**查询改动**：默认加 `WHERE parent_run_id IS NULL`，只返回顶层 run。

**SessionRun 返回结构新增字段**：

```json
{
  "run_id": "...",
  "status": "success",
  "duration_ms": 20400,
  "runtime_mode": "workflow",           // 新增
  "workflow_trace_summary": [           // 新增，仅 workflow run
    {
      "node_id": "skill_1",
      "skill_name": "病历质控",
      "status": "success",
      "duration_ms": 12300
    },
    {
      "node_id": "skill_2",
      "skill_name": "生成报告",
      "status": "success",
      "duration_ms": 8100
    }
  ],
  // ... 现有字段保持不变
}
```

**说明**：
- `workflow_trace_summary` 是精简版（只含 node_id/skill_name/status/duration_ms），用于列表级展示
- 完整 trace 不放进 session runs 列表接口，点击展开时按需调用 `GET /general-tasks/{run_id}` 读取
- 前端 `SessionRun` 类型（`api.ts` L3163）需新增 `runtime_mode` 和 `workflow_trace_summary` 字段

#### 4.2.5 General Task Detail API 合同变更

`GET /general-tasks/{run_id}`（现有 API）作为 **完整 workflow run detail** 的读取入口，不新增 workflow 专用 detail 路由。

workflow 场景下返回结构新增字段：

```json
{
  "run_id": "...",
  "runtime_mode": "workflow",
  "workflow_trace": [
    {
      "node_id": "skill_1",
      "skill_id": "71a193d9-...",
      "status": "success",
      "output": "发现 3 处问题",
      "error": null,
      "child_run_id": "child-run-1",
      "artifacts": [],
      "duration_ms": 12300
    }
  ]
}
```

说明：

- `trace` 字段继续保留给 deep_agent / agent_trace_json
- `workflow_trace` 专供 workflow run，由 `workflow_trace_json` 解析得到
- RunHistoryDrawer 列表态使用 `workflow_trace_summary`；用户展开某个 workflow run 时，再调用 `getGeneralTask(run_id)` 获取完整 `workflow_trace`
- 前端 `GeneralTaskDetail` 类型需扩展 `runtime_mode: "default" | "deep_agent" | "workflow"` 和 `workflow_trace?: StepResult[] | null`

#### 4.2.6 市场拦截

`skill_market_listings` 创建时，如果 Skill 的 `runtime_mode='workflow'`，拒绝上架：

```python
if skill_runtime_mode == "workflow":
    raise ValueError("WORKFLOW_SKILL_CANNOT_BE_LISTED")
```

### 4.3 前端类型改动清单

| 文件 | 改动 |
|------|------|
| `api.ts` L19: `RuntimeMode` | 新增 `"workflow"` |
| `api.ts` L271: `SkillRunConfig.runtime_mode` | 新增 `"workflow"` |
| `api.ts` L1547: 版本创建 payload | 新增 `workflow_definition` 可选字段 |
| `api.ts` L1619: run options | 新增 `"workflow"` |
| `api.ts` L1742, L1771: 版本类型 | 新增 `"workflow"` |
| `api.ts` L1765: `GeneralTaskDetail` | 新增 workflow runtime_mode + `workflow_trace` |
| `api.ts`: 新增函数 | `getAvailableSkillsForWorkflow(scope)` |
| `useSkillEditorState.ts` | runtime_mode 类型扩展 |

### 4.4 后端执行引擎

#### `_execute_workflow` 核心逻辑

```python
def _execute_workflow(
    conn, *,
    workflow_def: dict,
    input_text: str,
    user_id: str,
    is_admin: bool,
    parent_run_id: str,
    progress_callback=None,
) -> dict:
    nodes = {n["id"]: n for n in workflow_def["nodes"]}
    edges = workflow_def["edges"]
    frozen = workflow_def.get("frozen_versions") or {}

    # 1. 运行前授权校验：逐个检查冻结的子 Skill 可访问性
    for node_id, version_info in frozen.items():
        check_child_skill_access(conn, version_info, user_id, is_admin)

    # 2. 构建邻接表，从 start 开始遍历
    adjacency = build_adjacency(edges)
    current = find_start_node(nodes)
    step_results: dict[str, StepResult] = {}
    step_results["start"] = StepResult(node_id="start", status="success", output=input_text, ...)

    step = 0
    total = count_skill_nodes(nodes)

    while current:
        node = nodes[current]

        if node["type"] == "start":
            current = get_next(adjacency, current)
            continue

        if node["type"] == "end":
            break

        if node["type"] == "skill":
            step += 1
            emit_progress(progress_callback, f"步骤 {step}/{total}: {node['data']['skill_name']}")

            version_info = frozen[node["id"]]
            sub_version = load_version_by_id(conn, version_info["skill_version_id"])
            skill_input = resolve_input(node, step_results)

            t0 = time.monotonic()
            try:
                sub_result = run_skill_sync(
                    conn,
                    skill_id=version_info["skill_id"],
                    version=sub_version,
                    input_text=skill_input,
                    user_id=user_id,
                    is_admin=is_admin,
                    parent_run_id=parent_run_id,
                )
                step_results[node["id"]] = StepResult(
                    status="success",
                    output=sub_result.get("output", ""),
                    child_run_id=sub_result.get("run_id"),
                    artifacts=sub_result.get("artifacts", []),
                    duration_ms=int((time.monotonic() - t0) * 1000),
                    ...
                )
            except Exception as e:
                step_results[node["id"]] = StepResult(
                    status="failed", error=str(e),
                    duration_ms=int((time.monotonic() - t0) * 1000),
                    ...
                )
                next_id = get_next(adjacency, current)
                if next_id and nodes[next_id]["type"] == "condition":
                    current = next_id
                    continue
                break  # fail-fast

            current = get_next(adjacency, current)

        elif node["type"] == "condition":
            prev_step = get_prev_step_result(node, step_results, edges)
            branch = evaluate_condition(node["data"], prev_step)
            current = get_condition_branch(adjacency, current, branch)

    last_step = get_last_executed_step(step_results)
    return {
        "output": last_step.output,
        "status": "success" if last_step.status == "success" else "failed",
        "artifacts": collect_all_artifacts(step_results),
        "warnings": [],
        "workflow_trace": [asdict(sr) for sr in step_results.values()],
    }
```

#### 条件评估（基于 StepResult）

```python
def evaluate_condition(condition_data: dict, prev_step: StepResult) -> str:
    ctype = condition_data["condition_type"]
    cvalue = condition_data.get("condition_value", "")

    if ctype == "is_success":
        return "yes" if prev_step.status == "success" else "no"
    if ctype == "contains":
        return "yes" if cvalue in prev_step.output else "no"
    if ctype == "not_contains":
        return "yes" if cvalue not in prev_step.output else "no"
    return "no"
```

### 4.5 工作流校验

#### 保存时（宽松）

- JSON 结构合法
- 节点 id 不重复

#### 发布时（严格）

| 校验项 | 说明 |
|--------|------|
| 恰好 1 个 start 节点 | 入口唯一 |
| 至少 1 个 end 节点 | 必须有出口 |
| skill 节点引用的 skill_id 存在且有 published version | 子 Skill 可执行 |
| 子 Skill 的 `runtime_mode != 'workflow'` | **禁止子工作流嵌套** |
| 子 Skill 的 `status != 'archived'` | 不能引用已下架 Skill |
| admin 系统级工作流只能引用系统级 Skill | visibility 约束 |
| 无环路 | 拓扑排序 |
| 所有节点从 start 可达 | 无孤岛 |
| 条件节点有 yes 和 no 两个出边 | 分支完整 |
| skill 节点最多 1 入 1 出 | V1 线性约束 |
| end 节点无出边 | 终点约束 |

校验通过后自动执行版本冻结，写入 `frozen_versions`。

### 4.6 `runtime_mode` 全链路兼容改动

| 位置 | 文件 | 改动 |
|------|------|------|
| Schema | `schemas/skills.py` L19 | `RuntimeMode` 新增 `"workflow"` |
| 创建版本 | `skill_service.py` create_skill_version | workflow 版本：`workflow_definition` → `compiled_dsl_json` |
| 校验版本 | `skill_service.py` validate_version | 检测 `format: "workflow_v1"` 走 workflow 校验器 |
| 发布版本 | `skill_service.py` publish_version | workflow 版本：先校验 → 冻结 → 发布 |
| 运行入口 | `general_task_service.py` run_skill_sync | 新增 `elif runtime_mode == "workflow"` 分支；新增 `parent_run_id` 显式参数；成功/失败收尾写 `workflow_trace_json` |
| Chat auto-match | `general_task_service.py` `_resolve_general_skill` | system published Skill 进入候选集，不依赖 `skill_installs` |
| Install gate | `skill_run_service.py` L95 | `visibility_scope='system'` 时绕过 install 检查 |
| Chat 列表/匹配 | `chat_tools.py` | `execute_list_skills` / `execute_run_skill` 对 system published Skill 不再要求 install 记录 |
| 运行配置 | `skill_run_service.py` resolve_public_run | 新增 workflow 支持 |
| Run detail API | `general_tasks.py` + `general_task_service.py` | `GET /general-tasks/{run_id}` 返回 workflow `runtime_mode` + `workflow_trace` |
| 市场上架 | `market_service.py` | 拒绝 `runtime_mode='workflow'` 上架 |
| Session runs API | `chat.py` session runs 查询 | 默认加 `parent_run_id IS NULL`；返回新增 `runtime_mode` + `workflow_trace_summary` |
| 前端类型 | `api.ts` 多处 | runtime_mode 新增 `"workflow"`；SessionRun 新增字段 |
| 前端编辑器 | `useSkillEditorState.ts` | runtime_mode 类型扩展 |
| 审计页面 | audit 查询 | 默认过滤 `parent_run_id IS NOT NULL` |
| lifecycle 统计 | `skill_lifecycle_service.py` | `historical_run_count` / delete impact 排除 `parent_run_id IS NOT NULL` 的子 run |
| 统计/计数 | 所有 run 列表/统计 | 默认以 `parent_run_id IS NULL` 为准 |
| RunHistoryDrawer | `RunHistoryDrawer.tsx` | 父 run 展开显示 workflow_trace_summary；点击可看完整 trace |

---

## 5. 改动清单

### 5.1 数据库

| 改动 | 说明 |
|------|------|
| `general_runs` 新增 `parent_run_id` 列 | String, nullable，子 run 关联到父 run |
| `general_runs` 新增 `workflow_trace_json` 列 | Text, nullable，仅父 run 存 StepResult 列表 |

### 5.2 后端

| 文件 | 改动 |
|------|------|
| `schemas/skills.py` | RuntimeMode 新增 `"workflow"`；CreateSkillVersionRequest 新增 `workflow_definition` |
| `general_task_service.py` | run_skill_sync 新增 workflow 分支 + `parent_run_id` 显式参数 + 收尾写 `workflow_trace_json`；`_execute_workflow` 函数；`_resolve_general_skill` 纳入 system published Skill；`get_general_task` 返回 `workflow_trace` |
| `workflow_service.py`（新文件） | 工作流校验（保存/发布）、版本冻结、运行时授权校验、子节点 eligibility 检查、可用 Skill 查询 |
| `skill_service.py` | create_skill_version 支持 workflow_definition；validate/publish 对接 workflow 校验+冻结 |
| `skill_run_service.py` | resolve_public_run 支持 workflow；system scope 绕过 install gate |
| `chat_tools.py` | system scope Skill discovery / runnable / exact-name run 不再依赖 install 记录 |
| `general_tasks.py`（API 路由） | 复用 `GET /general-tasks/{run_id}` 作为 workflow run detail 读取入口 |
| `chat.py` | session runs 查询加 `parent_run_id IS NULL`；返回新增 runtime_mode + workflow_trace_summary |
| `market_service.py` | 上架拦截 workflow |
| `skills.py`（API 路由） | 新增 `GET /skills/available-for-workflow` |
| `database_pg.py` | general_runs 新增 parent_run_id、workflow_trace_json |
| `audit_service.py` | 列表查询默认过滤子 run；统计排除子 run |
| `skill_lifecycle_service.py` | `historical_run_count` / delete impact 只统计顶层 run |

### 5.3 前端

| 文件 | 改动 |
|------|------|
| `api.ts` | RuntimeMode/SkillRunConfig/GeneralTaskDetail 新增 workflow；SessionRun 新增 runtime_mode + workflow_trace_summary；新增 workflow API 函数；版本 payload 新增 workflow_definition |
| `skill-studio/flow/page.tsx` | 重写，接入 WorkflowEditor |
| `components/workflow-editor/*`（新目录） | 画布、节点、面板组件 |
| `skill-studio/page.tsx` | 启用流程编辑器卡片 |
| `useSkillEditorState.ts` | runtime_mode 类型扩展 |
| `RunHistoryDrawer.tsx` | 父 workflow run 展开显示 workflow_trace_summary；点击时调用 `getGeneralTask(run_id)` 查看完整 trace |
| `package.json` | 新增 `@xyflow/react` |

---

## 6. workflow_trace 展示方案

**入口**：RunHistoryDrawer 中的父 workflow run 详情

数据来源分两层：

- 列表层：`GET /chat/sessions/{session_id}/runs` 返回 `workflow_trace_summary`
- 详情层：用户展开某个 workflow run 时，调用 `GET /general-tasks/{run_id}`，读取 `workflow_trace`

当 run 的 `runtime_mode='workflow'` 且 `workflow_trace_json` 不为空时，在 run 详情中展示步骤列表：

```
工作流执行详情
  ✅ 步骤 1: 病历质控 (12.3s)
     输入: 患者张三，男，65岁...
     输出: 发现 3 处问题：1. 诊断缺失...
  ✅ 步骤 2: 生成报告 (8.1s)
     输入: 基于以下质控结果...
     输出: [最终报告内容]
     📎 report.docx (15.2KB)
```

不需要新页面，在现有 RunHistoryDrawer 的 RunItem 组件内增加一个可折叠的 trace 区域。session runs 列表接口不返回完整 trace，避免列表接口膨胀。

---

## 7. 实施顺序

### Spike 0：执行模型验证（先做，不出 PR）

内容：
1. 在 general_task_service.py 写最简 `_execute_workflow` 原型
2. 硬编码 2 节点工作流（Skill A → Skill B）
3. 验证：父子 run 创建、progress 回调、失败中断、StepResult 记录
4. 验证：skill_run_service / chat_tools 的 workflow 兼容面
5. 验证：audit 页面过滤子 run
6. 验证：system Skill 在 Chat 列表 / 精确名匹配 / auto-match 中无需 install 记录即可被发现

目的：在铺画布之前确认执行模型跑通。

### PR 1：后端执行引擎 + runtime_mode 全链路兼容

内容：
1. Schema 改动（RuntimeMode + CreateSkillVersionRequest + workflow_definition）
2. `general_runs` 新增 parent_run_id、workflow_trace_json
3. `workflow_service.py`（校验含子节点 eligibility、冻结、运行时授权检查、可用 Skill 查询）
4. `_execute_workflow`（StepResult、fail-fast、条件分支、父子 run、duration_ms 计时）
5. `run_skill_sync` 新增 workflow 分支 + `parent_run_id` 显式参数 + 收尾写 `workflow_trace_json`
6. `skill_service.py` 版本创建/校验/发布对接 workflow 校验+冻结
7. `skill_run_service.py` 支持 workflow + system scope 绕过 install gate
8. `chat_tools.py` + `_resolve_general_skill` 支持 system published Skill discovery / exact-name run / auto-match 无需 install
9. `general_tasks.py` / `get_general_task` 返回 workflow `runtime_mode` + `workflow_trace`
10. `chat.py` session runs 查询默认过滤子 run + 返回 runtime_mode + workflow_trace_summary
11. 市场上架拦截 workflow
12. audit 查询/统计过滤子 run + `skill_lifecycle_service.py` 顶层 run 统计
13. 单元测试：校验（含 eligibility）、冻结、执行、授权失败、fail-fast、install gate 绕过、lifecycle 顶层计数

验证：
- 通过 API 创建 workflow Skill → 发布（冻结）→ 运行 → 父子 run 正确
- 子 Skill 失败：无条件节点则 fail-fast；有条件节点走分支
- 子 Skill 被卸载后运行报错
- 系统级 Skill/workflow 无需安装即可运行
- system Skill 在 Chat 列表 / run_skill 自动匹配中可见且可执行
- session runs 列表不显示子 run
- `GET /general-tasks/{run_id}` 能返回完整 workflow_trace
- child run 不计入 lifecycle historical_run_count
- 禁止 workflow 嵌套 workflow

### PR 2：前端 React Flow 画布

内容：
1. 安装 `@xyflow/react`
2. WorkflowEditor + 4 种节点组件 + NodePalette + PropertyPanel
3. useWorkflowStore + useWorkflowValidation
4. 对接后端 API（保存/加载/校验/发布）
5. 节点面板按 scope 过滤
6. 启用 Skill Studio 流程编辑器入口
7. 前端类型全链路改动

验证：
- 拖拽创建工作流、连线、配置节点
- 保存并发布后在 skill-run 运行正常
- admin 系统级工作流只能拖入系统级 Skill
- 版本更新提示正常

### PR 3：进度反馈 + Trace 展示 + 版本管理

内容：
1. progress event（"步骤 1/3: XX 执行中"）
2. RunHistoryDrawer 展示 workflow_trace（步骤列表 + 输入/输出/耗时/状态）
3. 画布中子 Skill 版本更新提示 + 手动升级操作
4. 运行时子 Skill 不可用的用户提示

验证：
- 执行过程中 progress 实时更新
- run 详情里能看到每步 trace
- 子 Skill 新版本提示正常

---

## 8. 边界处理

| 场景 | 处理方式 |
|------|---------|
| 子 Skill 被删除/下架 | 运行前授权检查 fail-fast；画布中标红警告 |
| 子 Skill 版本更新 | 不自动升级；画布提示 → 手动确认 → 重新发布 |
| 用户卸载已安装的子 Skill | 运行前检查 fail-fast；提示"请重新安装或编辑工作流" |
| V1 只支持 text-only | artifact 在最终结果汇总，不参与中间传递；子 Skill 的结构化输出作为 JSON 字符串传递 |

---

## 9. 后续扩展（本次不做）

| 功能 | 优先级 | 说明 |
|------|--------|------|
| 市场上架 + 依赖安装 | 高 | dependency manifest + 递归安装 |
| 并行分支 | 中 | 多个 Skill 同时执行 |
| Merge 汇合节点 | 中 | 两个分支合并到一个 Skill 节点（需定义输入合并语义） |
| 循环节点 | 低 | for/while |
| 变量系统 | 中 | 节点间精确字段映射 |
| 运行时画布可视化 | 中 | 执行时高亮当前节点 |
| AI 辅助编排 | 低 | 描述需求自动生成工作流 |
| 子工作流 | 低 | 工作流嵌套工作流 |
| retry / continue 策略 | 低 | 失败后自动重试或跳过 |

---

## 10. 测试矩阵

| 场景 | 覆盖范围 |
|------|---------|
| ChatView 中调用 workflow Skill | 通过 run_skill 工具 → run_skill_sync → workflow 分支；system workflow 无 install 也可命中 |
| Chat 技能列表 / auto-match | system published Skill 在 list_skills、精确名匹配、auto-match 中可见 |
| /skill-run/[skillId] 运行 | SkillRunConfig.runtime_mode='workflow' → ChatView → 正常执行 |
| RunHistoryDrawer | 父 run 显示；子 run 隐藏在 trace 中；展开可看每步 |
| General Task Detail | `GET /general-tasks/{run_id}` 返回 workflow_trace；deep_agent 仍返回原有 trace |
| Audit 页面 | 默认不显示子 run；开关可显示 |
| Skill archive/delete | 工作流 Skill 的 archive/delete 不影响子 Skill |
| 子 Skill archive/delete | 工作流运行前检查 → fail-fast |
| Lifecycle impact/delete | historical_run_count 不计 child run；delete block reason 与顶层 run 口径一致 |
| 版本发布 | 触发 workflow 校验 + 冻结 |
| 市场上架 | 拒绝 workflow Skill |
