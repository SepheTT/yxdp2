# Skill 运行页面 Plan v4

> 目标：在 `/my-skills` 中为真正“可正式运行”的 Skill 提供稳定入口，跳转到独立运行页 `/skills/[skillId]/run`，基于已发布版本动态生成输入表单，并流式展示运行结果。
>
> 本版基于 v3 修正三个关键问题：
> 1. 非 owner 必须存在有效安装后才能运行
> 2. 公共运行接口不暴露 `version_id`
> 3. 正式运行语义对齐 `general_task_service`，而不是对齐 editor 的 `test-prompt`

---

## 一、结论与设计原则

### 1.1 本版结论

- 公共运行页只支持 `general_flexible`
- owner/admin 可直接运行自己已发布的 Skill
- 非 owner 必须存在有效安装后才能运行
- public run 受 `FEATURE_GENERAL_ENGINE` 控制
- public run 不开放任意版本选择；V1 只运行“当前对该用户生效的正式版本”
- `medical_strict` 在 V1 不直接执行，只展示说明态并跳转到 `/reviews/new`

### 1.2 设计原则

1. **正式运行不是编辑器测试**
   - `run-stream` 不接收 `prompt_template`、`model_config`、`agent_policy`
   - 所有运行参数都由后端从正式版本解析

2. **安装语义必须保留**
   - 非 owner 不允许绕过 install 直接运行 shared/system Skill
   - 这里的“有效安装”沿用现有正式运行语义：`user` 自己的 install，或 `system/default` 提供的全局 install
   - 已安装 Skill 的 pinned version / latest published 逻辑必须保留
   - install 优先级显式定义为：`user > system > default`

3. **后端做版本解析与权限控制**
   - 前端只消费 run-safe 配置
   - 不暴露 `logic_notes`、`agent_policy_json`、`output_schema_json`

4. **正式运行语义对齐现有 general engine**
   - 版本选择
   - runtime readiness
   - deep_agent bound files / visible samples / bundle gating
   - file role context / sample data context
   - 审计落库（`general_runs`）
   都应与 `general_task_service` 保持一致或复用同一套 helper

5. **缩小共享重构范围**
   - 不强行把 `skill_test.py` 改造成和 public run 共用一整套执行入口
   - 只抽取真正可复用的底层 helper，避免破坏编辑器测试语义

---

## 二、V1 范围

### 2.1 做

- 新增 `/skills/[skillId]/run`
- 支持 owner 运行自己已发布的 `general_flexible`
- 支持用户运行对其“当前生效”的已安装 `general_flexible`
- 复用 `FEATURE_GENERAL_ENGINE` 作为总开关
- 后端新增：
  - `GET /skills/{skillId}/run-config`
  - `POST /skills/{skillId}/run-stream`
- 基于 `input_schema` 的动态表单
- SSE 流式输出 + Markdown 渲染 + artifact 预览
- `/my-skills` 中：
  - “我创建的”页签增加运行按钮
  - “已安装”页签增加运行按钮

### 2.2 不做

- 不支持无有效安装的 shared/system Skill 直接运行
- 不支持 `medical_strict` 在本页直接执行
- 不支持文件型输入字段
- 不支持公共版本切换/版本回退运行
- 不做运行历史
- 不做 URL 预填
- 不做内联快捷运行弹层

---

## 三、用户体验设计

## 3.1 `/my-skills` 入口策略

### 我创建的

- 对 `status === "published"` 且 `execution_profile === "general_flexible"` 且 `skill.can_run === true` 的卡片显示“运行”
- `medical_strict` 不显示“运行”
- 运行按钮与“编辑”“分享”并列

### 已安装

- `InstallCard` 增加“运行”按钮
- 条件：
  - `install.status === "active"`
  - `install.execution_profile === "general_flexible"`
- 跳转到 `/skills/${install.installed_skill_id}/run`

### 系统技能 / 共享技能

- 默认不显示“运行”按钮
- 但如果该 Skill 对当前用户存在**有效安装**，则允许显示“运行”按钮
- 原因：
  - 现有正式运行语义接受 `user` 自己的 install，也接受 `system/default` 的全局 install
  - 当前“已安装”页签只展示当前用户自己的 install，不展示 `system/default` 全局 install
  - 因此 system/shared 页签上会存在“按正式运行规则可运行，但不出现在已安装页签”的 Skill，入口不能丢失

## 3.2 运行页三态

### A. 可运行态

适用：
- owner/admin 访问自己已发布的 `general_flexible`
- 用户访问自己有效安装的 `general_flexible`

布局：
- 顶部：面包屑 `我的技能 > {skill_name} > 运行`
- 左栏：
  - Skill 信息卡片
  - 动态输入表单
  - 运行按钮
- 右栏：
  - 流式输出区
  - Markdown 渲染
  - artifact 预览
  - 错误提示

### B. 不可运行态

阻断原因包括：
- `install_required`
- `no_published_version`
- `runtime_not_ready`
- `no_bound_files`
- `not_published`

表现：
- 展示 Skill 基本信息
- 展示明确阻断原因
- 不显示可点击的运行按钮

### C. medical_strict 说明态

表现：
- 展示 Skill 基本信息
- 说明文案：该 Skill 属于循证医学点评，需要进入点评流程执行
- 主 CTA：跳转 `/reviews/new`

说明：
- 本版不出现 “跳 `/sandbox` 或 `/reviews/new`” 的双路径描述，避免 reviewer/admin 语义混淆

---

## 四、后端设计

## 4.1 新增 service：`backend/app/services/skill_run_service.py`

### 目标

为公共运行页提供“正式运行”所需的版本解析、权限判断和流式执行能力。

### 关键原则

- 该 service 应优先复用或抽取自 `general_task_service` 的正式运行规则
- 不以 `skill_test.py` 作为语义基线
- public run 必须保留正式运行的审计落库语义，不能变成“能跑但不留痕”的旁路

### 建议拆分的 helper

```python
async def resolve_public_run_target(
    conn,
    skill_id: str,
    *,
    user_id: str,
    is_admin: bool,
) -> dict:
    """
    返回运行目标上下文：
    {
      "skill": skill_row,
      "version": version_row | None,
      "is_owner": bool,
      "is_installed": bool,
      "effective_install_source": "owner" | "user" | "system" | "default" | None,
      "block_reason": str | None,
      "block_message": str | None,
      "can_run": bool,
    }
    """

async def build_public_run_context(
    conn,
    skill: dict,
    version: dict,
    *,
    user_id: str,
    is_admin: bool,
) -> dict:
    """
    返回正式运行所需上下文：
    - runtime_mode
    - file_role_context
    - sample_data_context
    - bound_files
    - has_bundle
    - runtime_status
    """

async def stream_public_skill_run(
    conn,
    skill: dict,
    version: dict,
    *,
    user_id: str,
    is_admin: bool,
    inputs: dict[str, str],
) -> AsyncGenerator[str, None]:
    """
    正式流式运行：
    - default: 基于正式版本 system prompt + file role context + sample data context 执行
    - deep_agent: 基于正式版本 policy + bound files 执行
    """
```

### 必须复用/对齐的现有规则

- 安装与版本解析：对齐 `create_general_task()`
- deep_agent readiness：对齐 `create_general_task()`
- bound files / visible samples / bundle gating：对齐 `create_general_task()`
- file role context / sample data context：对齐 `_build_file_role_context()`
- system prompt 生成：对齐 `_build_system_prompt()`
- model_config 解析：对齐正式运行使用的版本配置
- 审计记录：对齐 `general_runs` 的核心字段与状态流转

### 明确不做的事

- 不支持前端传 `version_id`
- 不支持前端传 `prompt_template`
- 不支持前端传 `agent_policy`
- 不支持前端传 `model_config`

## 4.2 版本解析与权限规则

### 版本解析

- owner/admin：
  - 取最新 `published` 版本
- 非 owner：
  - 必须先有**有效安装**
  - 有效安装来源：`user`、`system`、`default`
  - install 为 `pin_version=true` 时使用安装版本
  - 否则使用最新 `published` 版本

### 权限与阻断

| 场景 | 结果 |
|------|------|
| skill 不存在 | `404` |
| `execution_profile === "medical_strict"` | `can_run=false`, `block_reason="medical_strict"` |
| `status !== "published"` | `can_run=false`, `block_reason="not_published"` |
| 无 published 版本 | `can_run=false`, `block_reason="no_published_version"` |
| 非 owner 且无有效安装 | `can_run=false`, `block_reason="install_required"` |
| deep_agent 且 runtime 未就绪 | `can_run=false`, `block_reason="runtime_not_ready"` |
| deep_agent 且按正式运行规则无可用输入上下文 | `can_run=false`, `block_reason="no_bound_files"` |

### 关于 `no_bound_files`

V1 的 public run 必须和现有正式运行保持一致：

- 如果 `general_task_service` 当前认为某个 deep_agent Skill 因缺少 bound files / visible samples / bundle 等原因不可运行，那么 `run-config` 也必须提前给出 `no_bound_files`
- 不能出现 `run-config.can_run=true`，结果 `run-stream` 才临时报错的行为分裂

### 角色要求

- `GET /skills/{skillId}/run-config`：`require_role("member")`
- `POST /skills/{skillId}/run-stream`：`require_role("member")`
- 两个接口都应复用 `_require_general_engine()` / `FEATURE_GENERAL_ENGINE`

说明：

- 这两个接口都属于执行面，不只是浏览元数据
- 避免 viewer 能进入运行页但运行时才被拒绝
- general engine 关闭时，public run 应整体不可用，而不是形成旁路

## 4.3 `GET /skills/{skillId}/run-config`

### 目标

为运行页提供 run-safe 初始化数据。

### 返回体

```json
{
  "skill_id": "xxx",
  "skill_name": "技能名称",
  "skill_code": "skill_code",
  "skill_category": "general",
  "execution_profile": "general_flexible",
  "clinical_intent": "该技能的用途描述",
  "selected_version_id": "xxx",
  "selected_version_label": "v1.2",
  "runtime_mode": "default",
  "runtime_status": "ready",
  "input_schema": {
    "source": "prompt_editor",
    "fields": []
  },
  "can_run": true,
  "block_reason": null,
  "block_message": null,
  "is_owner": false,
  "is_installed": true,
  "effective_install_source": "system"
}
```

### 安全要求

不返回：

- `logic_notes`
- `agent_policy_json`
- `output_schema_json`
- `compiled_dsl_json`
- `rule_templates_json`
- `risk_mapping_rules_json`
- 其他 editor-only 或 proprietary 字段

### 说明

- `selected_version_id` 仅用于展示/调试，不作为公共入参暴露回写
- 运行页拿到的是“当前对该用户生效的版本”，不是“可任意选择的版本集合”
- `effective_install_source` 的取值遵循固定优先级：`owner > user > system > default`

### 审计要求

- `run-stream` 必须写入 `general_runs`
- 即使 V1 不做运行历史页面，也必须保留正式运行的审计记录
- 建议复用或抽取 `general_task_service` 中已有的 run row 初始化/收尾逻辑，而不是另起一套审计表
- 如实现成本可控，建议在响应头中附带 `X-Run-Id`，便于后续调试与历史串联

## 4.4 `POST /skills/{skillId}/run-stream`

### 请求体

```json
{
  "inputs": {
    "patient_info": "患者张某，65岁...",
    "question": "用药是否合理"
  }
}
```

### 接口原则

- 只接收 `inputs`
- 不接收 `version_id`
- 权限和版本选择规则与 `run-config` 完全一致

### 输入校验

- 后端对 `inputs` 做基于 `input_schema` 的 required 字段校验
- 缺失必填字段时返回 `422` + 具体缺失字段列表
- 前端也应做前置校验（必填字段未填时禁用运行按钮），但后端不能信任前端

### 执行流程

```text
请求到达
  → resolve_public_run_target(skill_id, user_id, is_admin)
  → can_run=false 时按正式运行语义映射状态码
  → build_public_run_context(...)
  → stream_public_skill_run(...)
  → StreamingResponse（AI SDK Data Stream）
```

### 状态码约定

- `404`
  - skill 不存在
  - `FEATURE_GENERAL_ENGINE=false`
- `400`
  - `runtime_not_ready`
  - `no_bound_files`
  - 其他与现有 `general_tasks` 一致的运行时 gate 失败
- `403`
  - 当前用户对该 Skill 无运行权限
- `422`
  - 输入校验失败
  - `medical_strict`
  - `not_published`
  - `install_required`
  - `no_published_version`

说明：

- `run-stream` 应尽量对齐现有 `general_tasks` 的错误码映射，尤其是 `runtime_not_ready` / `no_bound_files` 使用 `400`
- `run-config` 仍返回 `200` + `can_run/block_reason` 供页面渲染三态；真正的错误码契约主要约束 `run-stream`

### default 运行语义

不是“简单变量替换 prompt_template + 直接流模型”，而应对齐正式运行：

- 通过正式版本构建 system prompt
- 注入 file role context
- 将 sample data context 注入 user message
- 读取正式版本中的 model_config
- 再进入流式输出

### deep_agent 运行语义

- 读取正式版本中的 agent policy
- 解析 caller 可见的 bound files
- 保持 runtime readiness 校验
- 与正式运行一样处理 bundle / visible samples / data tables 等 gating
- 写入与正式运行一致的审计记录

## 4.5 与 `skill_test.py` 的关系

### 原则

- 不要求 `test-prompt` 完全改为调用 public run service
- 因为两者语义不同：
  - `test-prompt` 是 editor 调试接口
  - `run-stream` 是正式运行接口

### 可共享的内容

- Data Stream 格式化 helper
- 流式输出拼接 helper
- deep_agent 结果格式化 helper

### 不建议强行共享的内容

- editor 自定义 `prompt_template`
- editor 自定义 `model_config`
- editor 自定义 `agent_policy`

这样可以避免“为了共享而共享”，导致编辑器行为回归。

---

## 五、前端设计

## 5.1 新增 API 类型与 helper

新增：

```ts
export type SkillItem = {
  // 现有字段略
  can_run?: boolean;
  run_block_reason?: string | null;
  effective_install_source?: "owner" | "user" | "system" | "default" | null;
};

export type SkillRunConfig = {
  skill_id: string;
  skill_name: string;
  skill_code: string;
  skill_category: string;
  execution_profile: string;
  clinical_intent?: string | null;
  selected_version_id?: string | null;
  selected_version_label?: string | null;
  runtime_mode?: "default" | "deep_agent" | null;
  runtime_status?: string | null;
  input_schema?: { source?: string; fields?: FieldSchema[] } | FieldSchema[] | null;
  can_run: boolean;
  block_reason?: string | null;
  block_message?: string | null;
  is_owner?: boolean;
  is_installed?: boolean;
  effective_install_source?: "owner" | "user" | "system" | "default" | null;
};

export async function getSkillRunConfig(skillId: string): Promise<SkillRunConfig> {
  return requestJson<SkillRunConfig>(`/skills/${skillId}/run-config`);
}

export async function startSkillRunStream(
  skillId: string,
  inputs: Record<string, string>,
): Promise<Response> {
  return fetch(`${API_BASE}/skills/${skillId}/run-stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...userHeaders() },
    body: JSON.stringify({ inputs }),
  });
}
```

说明：

- 使用现有 `requestJson` 风格，不使用文档虚构的 `fetchJSON`
- `listSkills()` 不应默认为所有调用方都计算运行摘要
- 建议新增可选参数 `include_run_summary?: boolean`
- 只有 `/my-skills` 在 `FEATURE_GENERAL_ENGINE=true` 时使用 `listSkills({ include_run_summary: true })`
- admin skills、sandbox、chat 等其他现有调用点继续使用默认行为，避免把运行态 install 逻辑扩散到通用技能列表

## 5.2 抽取前端流式消费 hook

抽取：

- `frontend/src/hooks/useStreamOutput.ts`

复用来源：

- `TestRunner.tsx` 中现有的流消费逻辑

职责：

- 管理 `output` / `running` / `error`
- AbortController 停止运行
- 解析 `0:` / `d:` 数据流
- RAF 批量刷新

说明：

- 这一层适合和 `TestRunner` 共享
- 属于安全的“底层复用”，不会引入语义冲突

## 5.3 新建 `SkillRunPanel`

新建：

- `frontend/src/components/skill-run/SkillRunPanel.tsx`

职责：

- 接收 `skillId` + `inputs`
- 调用 `startSkillRunStream()`
- 通过 `useStreamOutput()` 消费流
- 负责输出区渲染

与 `TestRunner` 的区别：

- 不接收 `promptTemplate`
- 不接收 `modelConfig`
- 不接收 `agentPolicyText`
- 不显示 editor-only 提示文案

### 非 200 响应处理

`startSkillRunStream` 返回原始 Response。`SkillRunPanel` 必须处理非 200 情况：

- `400` — 运行时 gate 失败，例如 `runtime_not_ready` / `no_bound_files`
- `403` — 权限不足，解析 body 中的 `block_reason` 展示阻断原因
- `422` — 输入校验失败，展示缺失字段提示
- `500` — 服务端错误，展示通用错误信息

处理逻辑：在调用 `useStreamOutput.startStream()` 前先检查 `response.ok`，非 200 时读取 body 解析错误信息并设置 `error` 状态，不进入流消费。

## 5.4 新建运行页

新建：

- `frontend/src/app/skills/[skillId]/run/page.tsx`

页面流程：

1. 调用 `getSkillRunConfig(skillId)`
2. 解析 `input_schema`
3. 按三态渲染：
   - 可运行态
   - 不可运行态
   - `medical_strict` 说明态

### input_schema 解析

```ts
function parseInputFields(runConfig: SkillRunConfig): FieldSchema[] {
  const schema = runConfig.input_schema;
  if (!schema) return [];
  if (Array.isArray(schema)) return schema;
  if (Array.isArray(schema.fields)) return schema.fields;
  return [];
}
```

### fields 为空时

- 不显示表单区
- 允许运行
- 适用于没有变量输入的 Skill

## 5.5 `/my-skills` 改动

### `SkillCard`

- 对 `status === "published"` 且 `execution_profile === "general_flexible"` 且 `skill.can_run === true` 的卡片显示运行按钮
- 适用页签：
  - “我创建的”
  - system/shared 中被 `system/default` 全局安装、因此对当前用户可运行的卡片

### `InstallCard`

在 active install 且 `execution_profile === "general_flexible"` 时显示运行按钮。

### system/shared 页签

- 无有效安装时不显示运行按钮
- 若 `listSkills({ include_run_summary: true })` 返回 `can_run=true`（通常因为 `system/default` install），则显示运行按钮
- 后续如需补“安装 CTA”，另开任务

---

## 六、文件变更清单

### 新增文件

| 文件 | 说明 |
|------|------|
| `backend/app/api/v1/skill_run.py` | `run-config` + `run-stream` 路由 |
| `backend/app/services/skill_run_service.py` | public run 版本解析、权限检查、正式流式运行 |
| `backend/tests/unit/test_skill_run.py` | 后端单测 |
| `frontend/src/app/skills/[skillId]/run/page.tsx` | 运行页 |
| `frontend/src/components/skill-run/SkillRunPanel.tsx` | 运行结果面板 |
| `frontend/src/hooks/useStreamOutput.ts` | 通用流消费 hook |

### 修改文件

| 文件 | 改动 |
|------|------|
| `frontend/src/lib/api.ts` | 新增 `SkillRunConfig` 类型、run API helper，并为 `listSkills()` 增加 `include_run_summary` 可选参数 |
| `frontend/src/app/my-skills/page.tsx` | 根据 `can_run` 与 `effective_install_source` 显示运行入口 |
| `backend/app/api/v1/skills.py` | 为 `/skills` 增加 `include_run_summary` 可选 query 参数 |
| `frontend/src/components/skill-editor/TestRunner.tsx` | 抽取并接入 `useStreamOutput` |
| `backend/app/api/v1/__init__.py` 或 `backend/app/main.py` | 注册 `skill_run` router（取决于现有路由注册方式） |
| `backend/app/services/skill_service.py` | 仅在 `include_run_summary=true` 时追加 `can_run` / `run_block_reason` / `effective_install_source` 摘要字段 |

### 可选修改

| 文件 | 改动 |
|------|------|
| `backend/app/api/v1/skill_test.py` | 仅在需要时抽低层 helper，不强制改执行语义 |
| `backend/app/services/general_task_service.py` | 如需抽正式运行共享 helper，可做最小抽取 |

---

## 七、实施步骤

### Phase 1：后端闭环

- [ ] Step 1：梳理并抽取正式运行所需共享 helper
  - 目标：复用 `general_task_service` 的正式运行规则
  - 避免 public run 与 `general_tasks` 语义漂移

- [ ] Step 2：实现 `skill_run_service.py`
  - `resolve_public_run_target`
  - `build_public_run_context`
  - `stream_public_skill_run`
  - 保证 `run-stream` 写入 `general_runs`

- [ ] Step 3：实现 `GET /skills/{skillId}/run-config`
  - 复用 `FEATURE_GENERAL_ENGINE` gate

- [ ] Step 4：实现 `POST /skills/{skillId}/run-stream`
  - 错误码映射对齐 `general_tasks`

- [ ] Step 4.5：扩展 `listSkills()` 摘要字段
  - 增加 `include_run_summary` 可选参数
  - 仅在该参数为 `true` 时增加 `can_run`
  - 仅在该参数为 `true` 时增加 `run_block_reason`
  - 仅在该参数为 `true` 时增加 `effective_install_source`
  - 让 `/my-skills` 列表页能正确展示 system/default 全局安装带来的运行入口，同时不影响其他 `listSkills()` 调用点

- [ ] Step 5：补后端单测
  - owner + published general → 可运行
  - user install general → 可运行
  - system/default install general → 可运行
  - `user > system > default` install 优先级稳定
  - shared/system 无有效安装 → `install_required`
  - medical_strict → 说明态
  - deep_agent runtime not ready → `runtime_not_ready`
  - deep_agent 无运行上下文 → `no_bound_files`
  - public API 不返回内部字段
  - public API 不接受 `version_id`
  - `FEATURE_GENERAL_ENGINE=false` 时 public run 返回 404
  - `run-stream` 缺失 required 输入字段 → 422
  - `run-stream` 对 `runtime_not_ready` / `no_bound_files` 返回 400
  - `run-stream` 创建并更新 `general_runs`

### Phase 2：前端闭环

- [ ] Step 6：`api.ts` 增加类型与 helper
- [ ] Step 6.1：`/my-skills` 改为 `listSkills({ include_run_summary: true })`
- [ ] Step 7：抽取 `useStreamOutput`
- [ ] Step 8：新建 `SkillRunPanel`
- [ ] Step 9：新建 `/skills/[skillId]/run/page.tsx`
- [ ] Step 10：修改 `/my-skills`
  - “我创建的”增加运行按钮
  - “已安装”增加运行按钮
  - system/shared 中 `can_run=true` 的卡片增加运行按钮

### Phase 3：验收

- [ ] Step 11：Smoke 测试
  - 我创建的 published general → 可运行
  - 用户自己安装的 general → 可运行
  - system/default 全局安装的 system/shared general → 可运行
  - 无有效安装的 system/shared → 无运行按钮
  - `FEATURE_GENERAL_ENGINE=false` → 无 public run 入口/接口返回 404
  - deep_agent ready → 可运行并返回 artifacts
  - deep_agent not ready → 阻断
  - deep_agent no bound files → 阻断
  - medical_strict → 说明态
  - input_schema 为空 → 直接可运行
  - 移动端布局正常

---

## 八、测试重点

### 后端

- `run-config` 与 `run-stream` 对同一 Skill 的阻断结果一致
- 非 owner 不能通过任何方式运行无有效安装 Skill
- 非 owner 不能通过隐藏接口指定未发布版本
- `user > system > default` install 优先级稳定
- deep_agent gating 与 `general_task_service` 一致
- `FEATURE_GENERAL_ENGINE=false` 时 public run 不形成旁路
- `run-stream` 必须写 `general_runs`

### 前端

- `SkillCard` 与 `InstallCard` 的按钮条件正确
- system/shared 页签对 `system/default` 全局安装的 Skill 能正确显示运行按钮
- system/shared 页签对无有效安装的 Skill 不显示运行按钮
- 不可运行态正确展示 block reason
- 运行中可停止

---

## 九、验收标准

1. `/my-skills` 中只有对当前用户 `can_run=true` 的 published general Skill 显示运行按钮
2. 点击后跳到 `/skills/{id}/run`
3. `run-config` 可正确区分：
   - 可运行
   - 不可运行
   - medical_strict 说明态
4. `run-stream` 只基于正式版本执行，不暴露内部字段，并复用 `FEATURE_GENERAL_ENGINE`
5. 非 owner 无有效安装的 shared/system Skill 不能运行
6. `system/default` 全局安装的 Skill 能在 `/my-skills` 中找到运行入口
7. deep_agent 的 readiness 和输入上下文 gating 与现有正式运行一致
8. `run-stream` 写入并更新 `general_runs`
9. 前端流式展示、Markdown、artifact、停止运行正常
10. 编辑器内 TestRunner（default + deep_agent 两种模式）功能不受 `useStreamOutput` hook 抽取影响
11. `run-stream` 对缺失 required 字段返回 422，前端正确展示校验错误
12. `run-stream` 对 `runtime_not_ready` / `no_bound_files` 返回 400，并与现有 `general_tasks` 保持一致

---

## 十、后续演进

- V4.1：system/shared 页签增加“安装”CTA
- V4.2：运行历史
- V4.3：文件型输入字段
- V4.4：URL 预填
- V4.5：medical_strict 试跑页
