# Skill 运行页面 Plan v2

> 目标：提供一个可落地、可评审、与现有权限/版本/运行时语义一致的 Skill 运行页方案。
>
> v2 的核心调整：不再把“编辑器测试运行”“正式运行”“medical_strict 沙箱试跑”混为一个入口，而是拆分语义、收紧 V1 范围、改为后端驱动的正式运行接口。

---

## 一、背景与 v2 设计原则

### 1.1 现状问题

- `/my-skills` 目前缺少清晰的“运行”入口，用户看完 Skill 后无法直接进入执行流程。
- 现有执行入口分散且语义不同：
  - Skill 编辑器里的 `TestRunner`：面向编辑/调试，不是正式运行接口
  - `/sandbox`：面向 medical_strict 的发布前试跑和门禁
  - `/general-tasks`：面向 general_flexible 的正式运行，但入口偏深，且是异步轮询体验
- v1 草案试图复用 `skill-editor/test-prompt` 作为公共运行页执行接口，但这会带来三个问题：
  - 运行语义错误：编辑器测试接口不等于已发布版本的正式运行
  - 权限冲突：shared/system Skill 的版本内部字段不会直接暴露给非 owner
  - 版本语义冲突：general_flexible 当前正式运行依赖 install/pin version 逻辑

### 1.2 v2 设计原则

- 公共运行页只走“正式运行”语义，不复用 editor-only 测试接口。
- 版本选择、权限校验、runtime readiness、bound files 可见性，都在后端统一判断。
- 前端只拿“运行页所需的安全元数据”，不直接拿 `logic_notes`、`agent_policy_json` 等内部实现细节。
- medical_strict 不在 V1 的运行页直接执行，避免把“沙箱试跑”和“正式点评”混淆。
- V1 先做最小闭环：只覆盖 `general_flexible` 的正式运行。

---

## 二、V1 范围与非目标

### 2.1 V1 范围

- 新增独立运行页：`/skills/[skillId]/run`
- 支持 `general_flexible` Skill 的正式运行
- 支持流式结果展示
- 支持基于 `input_schema` 的动态表单
- 支持 owner 直接运行自己已发布的 Skill
- 支持用户运行自己已安装的 general Skill

### 2.2 V1 不做

- 不在该页直接执行 `medical_strict`
- 不复用 `/skill-editor/test-prompt` 作为公共运行页接口
- 不给 system/shared 未安装 Skill 提供直接运行能力
- 不做运行历史
- 不做 URL 输入预填
- 不做 `/my-skills` 内联弹层快捷运行
- 不做文件型输入字段扩展；V1 仅支持 `FormPreview` 现有字段类型

### 2.3 V1 对各类 Skill 的处理

| 类型 | V1 行为 |
|------|---------|
| 我创建的 `general_flexible` 且 `published` | 可直接进入运行页 |
| 已安装的 `general_flexible` | 可直接进入运行页 |
| system/shared 但未安装的 `general_flexible` | 不显示运行按钮 |
| 任意 `medical_strict` | 不在运行页直接执行，显示跳转说明 |
| `draft` / `archived` | 不显示运行按钮 |

---

## 三、用户体验设计

### 3.1 `/my-skills` 入口策略

#### 我创建的

- 对 `status === "published"` 且 `execution_profile === "general_flexible"` 的卡片显示“运行”
- 对 `medical_strict` 不显示“运行”，后续如有需要单独补“去点评”入口

#### 已安装

- `InstallCard` 增加“运行”按钮
- 仅对 `execution_profile === "general_flexible"` 的 active install 显示
- 跳转至 `/skills/${install.installed_skill_id}/run`

#### 系统技能 / 共享技能

- V1 不显示“运行”按钮
- 原因：当前正式运行语义依赖 install/version resolution，未安装直接运行会绕过现有规则

### 3.2 运行页状态设计

运行页根据后端返回的 `run-config` 分成三类状态：

#### A. 可运行态

适用于：
- owner/admin 访问自己已发布的 `general_flexible`
- 用户访问自己已安装的 `general_flexible`

页面布局：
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

#### B. 不可运行态

典型原因：
- 未安装
- 无已发布版本
- deep_agent runtime 未就绪
- 无运行权限

页面展示：
- Skill 基本信息
- 明确的阻断原因
- 不显示可点击的运行按钮

#### C. medical_strict 说明态

页面展示：
- 说明：该 Skill 属于 evidence-constrained medical review，不在本页直接执行
- 主 CTA：跳转到 `reviews/new`
- 管理员后续如仍需试跑，可单独进入 sandbox 页；V1 不在此页直接串接

---

## 四、后端设计

## 4.1 新增 API：`GET /skills/{skill_id}/run-config`

### 目标

为运行页提供“安全且足够”的页面初始化数据，不暴露版本内部实现字段。

### 返回字段

建议返回：

```json
{
  "skill_id": "xxx",
  "skill_name": "xxx",
  "skill_code": "xxx",
  "execution_profile": "general_flexible",
  "selected_version_id": "xxx",
  "selected_version_label": "v1.2.0",
  "clinical_intent": "xxx",
  "input_schema": {
    "source": "prompt_editor",
    "fields": []
  },
  "runtime_mode": "default",
  "runtime_status": "ready",
  "can_run": true,
  "block_reason": null,
  "block_message": null,
  "is_owner": true,
  "is_installed": false
}
```

### 版本解析规则

- owner/admin：
  - 允许直接运行自己已发布的 Skill
  - 取最新 `published` 版本
- 非 owner：
  - 必须先安装
  - 若 install 为 `pin_version=true`，使用安装版本
  - 若 install 未 pin，使用最新 `published` 版本

### 权限与阻断规则

- Skill 不存在：`404`
- Skill 可见但不可运行：返回 `200` + `can_run=false`
- `execution_profile === "medical_strict"`：
  - 返回说明态配置
  - 不返回可运行标记
- `general_flexible` 但未安装且非 owner：
  - `can_run=false`
  - `block_reason=install_required`
- deep_agent 且 `runtime_status != "ready"`：
  - `can_run=false`
  - `block_reason=runtime_not_ready`
- 无 published 版本：
  - `can_run=false`
  - `block_reason=no_published_version`

### 安全要求

- 不返回以下字段给运行页：
  - `logic_notes`
  - `agent_policy_json`
  - `compiled_dsl_json`
  - `rule_templates_json`
  - `risk_mapping_rules_json`
  - 其他 editor-only 内部实现字段

## 4.2 新增 API：`POST /skills/{skill_id}/run-stream`

### 目标

提供公共运行页使用的正式流式运行接口。

### 请求体

```json
{
  "inputs": {
    "field_a": "value",
    "field_b": "value"
  }
}
```

### 接口原则

- 不接受前端传入 `prompt_template`
- 不接受前端传入 `model_config`
- 不接受前端传入 `agent_policy`
- 不接受前端指定 `skill_version_id`
- 以上内容都由后端根据已解析出的可运行版本自动决定

### 执行逻辑

- 先复用与 `run-config` 一致的权限与版本解析逻辑
- 若为 `default`：
  - 使用发布版本中的 `logic_notes`
  - 使用版本内 `output_schema.model_config`
  - 流式执行 LLM
- 若为 `deep_agent`：
  - 使用发布版本中的 `agent_policy_json`
  - 检查 runtime readiness
  - 使用现有 `run_deep_agent` 路径执行
  - 继续沿用现有 Data Stream 格式输出文本和 artifacts

### 与现有接口的关系

- `/skill-editor/test-prompt` 保持不变，继续只用于编辑器/Studio 调试
- 共享流式执行逻辑可抽到 service/helper 中复用
- 公共运行页不再直接依赖 editor API

## 4.3 medical_strict 在 V1 的后端策略

- 不新增公共 `medical_strict run` API
- 不把 `/sandbox/runs` 直接暴露为本页的普通用户运行能力
- 如后续业务确认需要“试跑页”，另开新任务单独设计

---

## 五、前端设计

## 5.1 新建页面

新建：

- `frontend/src/app/skills/[skillId]/run/page.tsx`

说明：

- 路由参数统一使用 `[skillId]`
- 与现有 `/skills/[skillId]/edit` 命名保持一致

## 5.2 页面数据流

页面挂载后：

1. 调用 `getSkillRunConfig(skillId)`
2. 根据返回状态决定渲染：
   - 可运行态
   - 不可运行态
   - medical_strict 说明态

前端不再：

- 直接 `listSkillVersions()` 解析 published version
- 直接解析 `logic_notes`
- 直接解析 `agent_policy_json`
- 直接拼装正式运行 payload

## 5.3 表单渲染

继续复用：

- `frontend/src/components/skill-editor/FormPreview.tsx`

解析策略：

- 兼容 `{ source: "prompt_editor", fields: FieldSchema[] }`
- 兼容直接的 `FieldSchema[]`
- 若不是可识别结构，则回退为空表单

## 5.4 结果区组件

新增组件：

- `frontend/src/components/skill-run/SkillRunPanel.tsx`

职责：

- 负责调用 `/skills/{skillId}/run-stream`
- 负责消费 Data Stream
- 负责停止当前请求
- 负责输出区渲染

复用逻辑：

- 复用 `TestRunner` 中已有的：
  - stream reader
  - output buffer
  - Markdown 渲染
  - artifact 检测
  - artifact panel / inline preview

不复用的部分：

- `promptTemplate`
- `modelConfig`
- `agentPolicyText`
- editor-only 提示文案

## 5.5 `/my-skills` 改动

### `SkillCard`

- 新增条件显示“运行”按钮：
  - `showActions === true`
  - `skill.status === "published"`
  - `skill.execution_profile === "general_flexible"`

适用页签：

- 仅“我创建的”

### `InstallCard`

- 新增“运行”按钮
- 条件：
  - `install.status === "active"`
  - `install.execution_profile === "general_flexible"`

适用页签：

- “已安装”

### 系统/共享页签

- V1 不显示运行按钮

---

## 六、接口与类型变更

前端 `api.ts` 新增：

```ts
export type SkillRunConfig = {
  skill_id: string;
  skill_name: string;
  skill_code: string;
  execution_profile: "medical_strict" | "general_flexible" | string;
  selected_version_id?: string | null;
  selected_version_label?: string | null;
  clinical_intent?: string | null;
  input_schema?: Record<string, unknown>;
  runtime_mode?: "default" | "deep_agent" | string | null;
  runtime_status?: string | null;
  can_run: boolean;
  block_reason?: string | null;
  block_message?: string | null;
  is_owner?: boolean;
  is_installed?: boolean;
};

export async function getSkillRunConfig(skillId: string): Promise<SkillRunConfig> { ... }
```

可选新增：

```ts
export async function runSkillStream(
  skillId: string,
  payload: { inputs: Record<string, string> }
): Promise<Response> { ... }
```

---

## 七、实施步骤

### Phase 1：后端能力

- Step 1：抽取公共版本解析与运行权限判断逻辑
- Step 2：实现 `GET /skills/{skill_id}/run-config`
- Step 3：实现 `POST /skills/{skill_id}/run-stream`
- Step 4：补齐对应单元测试

### Phase 2：前端运行页

- Step 5：新增 `SkillRunConfig` 类型与 API helper
- Step 6：新建 `/skills/[skillId]/run/page.tsx`
- Step 7：新增 `SkillRunPanel`，复用 `TestRunner` 的流式展示能力
- Step 8：接入 `FormPreview`

### Phase 3：入口接入

- Step 9：修改 `my-skills/page.tsx`
- Step 10：为“我创建的”增加运行入口
- Step 11：为“已安装”增加运行入口
- Step 12：确认 system/shared 保持无运行入口

### Phase 4：验收与打磨

- Step 13：跑通 owner 直接运行
- Step 14：跑通 installed Skill 运行
- Step 15：验证 deep_agent runtime not ready 阻断
- Step 16：验证 medical_strict 说明态

---

## 八、测试与验收标准

### 8.1 后端单测

- owner 访问自己 published general Skill 时，`run-config.can_run=true`
- 非 owner 未安装 shared/system Skill 时，`run-config.can_run=false`
- 非 owner 已安装且 pin_version=true 时，解析安装版本
- deep_agent 且 `runtime_status != ready` 时，`run-config` 与 `run-stream` 都拒绝运行
- 非 owner 拿不到 editor-only 内部字段

### 8.2 前端页面测试

- 可运行态正常展示表单与结果区
- install_required 态正常展示阻断文案
- runtime_not_ready 态正常展示阻断文案
- medical_strict 正确展示说明与跳转按钮
- 移动端布局上下堆叠正常

### 8.3 手工 smoke

- 我创建的 published general Skill：可运行
- 已安装 general Skill：可运行
- system/shared 未安装 Skill：无运行按钮
- deep_agent ready：可运行并返回 artifacts
- deep_agent failed/not ready：不可运行
- medical_strict：不显示运行表单

### 8.4 验收标准

- 用户能在 `/my-skills` 的“我创建的”和“已安装”页签中找到清晰、可理解的运行入口
- 运行页不暴露 Skill 内部实现细节
- general Skill 的正式运行不绕过 install/published/runtime gating
- medical_strict 不被错误地包装成普通“运行”

---

## 九、风险与后续演进

### 9.1 已知风险

- owner 直接运行自己 Skill 的语义是 V1 新增能力，需要后端明确支持
- 部分 general Skill 可能未来需要文件型输入，V1 尚未覆盖
- system/shared 页签未来若要“安装后运行”，可能还需要补 install CTA 和更完整的市场引导

### 9.2 后续可选增强

- V2.1：system/shared Skill 的“安装后运行”引导
- V2.2：运行历史
- V2.3：URL 预填
- V2.4：快捷运行抽屉
- V2.5：单独的 medical_strict 试跑页

---

## 十、结论

v2 的目标不是“最快把按钮接出来”，而是先把运行语义理顺：

- 公共运行页只做正式运行
- editor 测试继续留在 editor
- medical sandbox 继续留在 medical 试跑语义

这样做的收益是：

- 权限模型清晰
- 版本模型一致
- 不会把内部 prompt/policy 暴露到公共页面
- 更容易让后续的 Claude/Codex 评审聚焦于真正的产品与实现边界
