# Skill Studio：独立技能创建与编辑中心（修订版）

## Context

当前 Skill 编辑器只能通过 `/skills/{skillId}/edit` 访问（需要已有 skill_id）。创建 Skill 在 `/skills` 管理页面用表单完成，创建后需手动点“编辑”进入编辑器，流程割裂。

目标是提供统一 **Skill Studio** 入口，覆盖两类一期能力：

1. **Prompt 编辑器新建**：从零创建 Skill，并直接进入编辑态
2. **AI 对话创建**：LLM 引导收集需求并自动创建 Skill
3. **流程编辑器**：二期（一期仅占位页）

本方案按已确认偏好落地：
- 访问范围：**Admin + Reviewer**
- AI 创建会话：**无状态**（前端每次提交完整历史，后端不持久化）

---

## 目标与非目标

### 目标

- 提供 `/skill-studio` 统一入口，串联“创建 -> 编辑 -> 发布”核心路径
- 一期落地 Prompt 新建页 + AI 对话创建页
- 与现有 SkillEditor、Skill API、Feature Flags 兼容，不破坏存量 `/skills` 流程
- 补齐文档与实现契约，避免 422/类型错配/流程断层

### 非目标（一阶段不做）

- React Flow 工作流编辑器能力（仅占位页）
- AI 创建对话持久化与审计回放
- 自动“安装到 Chat 可调用”的自动化链路（仅给清晰提示）

---

## 现状约束（必须对齐）

1. `CreateSkillRequest` 仍要求：
   - `skill_name`
   - `skill_code`
   - `skill_category`
   - `applicable_review_type`
   - `execution_profile`（默认 medical）
2. `create_skill_version` 接口契约：
   - `input_schema` 是 **dict**，不是数组
   - 推荐包裹结构：`{ source: "prompt_editor", fields: [...] }`
3. 现有前端 `FeatureFlags` 仅有 `chat/mcp`，需扩展 `skill_studio`
4. 现有 `useChat` 在本项目中通过 `experimental_prepareRequestBody` 自定义请求体，AI 创建页必须明确沿用该模式
5. `general_flexible` 发布流程已支持跳过 sandbox，但“创建后可被 Chat/General runtime 执行”仍依赖安装/激活语义，需在 UX 明示

---

## 改动范围（修订）

### 后端

#### 修改文件

- `backend/app/core/config.py`
  - 新增 `feature_skill_studio: bool`
  - 环境变量：`FEATURE_SKILL_STUDIO`（默认 false）
- `backend/app/api/v1/features.py`
  - 返回值新增 `skill_studio`
- `backend/app/main.py`
  - 条件注册 `skill_studio_router`（受 `feature_skill_studio` 控制）

#### 新增文件

- `backend/app/api/v1/skill_studio.py`
  - `POST /api/v1/skill-studio/ai-create/messages`（Data Stream）
- `backend/app/schemas/skill_studio.py`
  - `StudioMessage`
  - `StudioAICreateRequest`

### 前端

#### 新增文件

- `frontend/src/app/(admin)/skill-studio/layout.tsx`
  - 前端门禁，`skill_studio=false` 时 404
- `frontend/src/app/(admin)/skill-studio/page.tsx`
  - Studio 落地页（模式卡片 + Skill 列表）
- `frontend/src/app/(admin)/skill-studio/prompt/new/page.tsx`
  - Prompt 新建页（从零创建）
- `frontend/src/app/(admin)/skill-studio/prompt/[skillId]/page.tsx`
  - 包装现有 `SkillEditorPage`
- `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`
  - AI 对话创建页
- `frontend/src/app/(admin)/skill-studio/flow/page.tsx`
  - 流程编辑器占位页

#### 修改文件

- `frontend/src/components/Sidebar.tsx`
  - Admin/Reviewer 两组都按 feature flag 注入 `Skill Studio` 入口
- `frontend/src/lib/api.ts`
  - `FeatureFlags` 增加 `skill_studio`
  - `CreateSkillPayload` 增加 `execution_profile`
  - 新增 Studio AI 创建 API 类型与调用方法
- （可选增强）`frontend/src/app/(admin)/skills/page.tsx`
  - 加“进入 Skill Studio”按钮，作为迁移引导（不替换旧页）

---

## 路由与入口规划

### 路由结构（一期）

- `/skill-studio`：落地页
- `/skill-studio/prompt/new`：Prompt 新建
- `/skill-studio/prompt/[skillId]`：继续编辑
- `/skill-studio/ai-create`：AI 对话创建
- `/skill-studio/flow`：占位页

### 导航策略

- Sidebar：
  - 审方组：显示 `Skill Studio`
  - 管理组：显示 `Skill Studio`
  - 条件：`getFeatureFlags().skill_studio === true`
- `/skills` 页面保留：避免大迁移风险

---

## 用户交互规划（页面级）

### 1) Skill Studio 落地页 `/skill-studio`

#### 结构

- 顶部：标题 + 一句话说明
- 中部：三张模式卡
  - Prompt 编辑器（主推荐）
  - AI 对话创建
  - 流程编辑器（即将推出）
- 下部：我的 Skills 列表
  - 列：`skill_name` / `execution_profile` / `status` / `updated_at` / 操作
  - 操作：`继续编辑`

#### 交互

- 进入 Prompt 卡 -> `/skill-studio/prompt/new`
- 进入 AI 卡 -> `/skill-studio/ai-create`
- 点击列表编辑 -> `/skill-studio/prompt/[skillId]`

### 2) Prompt 新建页 `/skill-studio/prompt/new`

#### 表单区（顶部）

必填字段：
- `skill_name`
- `execution_profile`（默认 `general_flexible`）
- `skill_category`（默认 `general`）
- `applicable_review_type`（默认 `general_task`）

关键约束：必须传 `skill_category` + `applicable_review_type`，否则后端 422。

#### 编辑区（主体）

复用现有组件：
- `PromptEditor`
- `SchemaEditor`
- `ModelConfigPanel`
- `FormPreview`
- `TestRunner`
- `medical_strict` 时显示规则/KB 扩展 tab（沿用现有逻辑）

#### 保存流程（确定版）

1. `createSkill(...)`
   - 前端可传建议 `skill_code`（可选），但后端创建时不信任该值，按统一策略生成并去重
2. `createSkillVersion(skill_id, editorDraftToPayload(draft))`
3. `router.replace(/skill-studio/prompt/${skill_id})`

### 3) AI 对话创建页 `/skill-studio/ai-create`

#### 会话模式

- 无状态：前端维护历史消息，后端不落库
- 每次请求发送完整历史（归一化后）

#### 请求体契约（固定）

`POST /api/v1/skill-studio/ai-create/messages`

```json
{
  "messages": [
    { "role": "user", "content": "..." },
    { "role": "assistant", "content": "..." }
  ]
}
```

前端使用 `useChat` + `experimental_prepareRequestBody` 显式构造上面结构。

#### 成功反馈

当检测到 `create_skill_from_chat` 工具结果成功时：
- 展示结果卡：`skill_name` / `skill_id`
- 展示 CTA：`进入编辑器`
- 展示提示：若需在 Chat 中直接调用，可能还需安装/激活

### 4) 流程编辑器占位页 `/skill-studio/flow`

- 展示“即将推出”
- 给回跳按钮到 `/skill-studio`

---

## 后端 AI 创建端点设计（skill_studio.py）

### 路由

```python
router = APIRouter(prefix="/skill-studio", tags=["skill-studio"])
```

### 请求模型

```python
class StudioMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str

class StudioAICreateRequest(BaseModel):
    messages: list[StudioMessage]
```

### 系统提示词职责

- 先澄清需求，再收集：
  - `skill_name`
  - `用途/clinical_intent`
  - `input_fields`
  - `prompt_template`
  - `model_config`（可选）
- 信息足够后再调用 `create_skill_from_chat`

### 工具定义（关键字段）

- `skill_name`（必填）
- `prompt_template`（必填）
- `clinical_intent`（可选）
- `execution_profile`（一期仅 `general_flexible`）
- `input_fields`（array）
- `model_config`（object）
- `skill_category`（可选，默认 general）
- `applicable_review_type`（可选，默认 general_task）

### 工具执行器：强制契约映射（决策完成）

0. `skill_code` 生成策略（后端强约束）：

- 不依赖 LLM 生成的 `skill_code`
- 若请求中的 `skill_code` 为空、非法或不符合命名规范，直接忽略并重生成
- 生成规则：`slugify(skill_name)` + 短后缀（如 `uuid4().hex[:6]`）
- 唯一冲突时重试（例如最多 5 次），每次刷新后缀

1. 创建 skill：

```python
# generated_skill_code comes from backend generator, not LLM raw output
create_skill_payload = {
  "skill_name": skill_name,
  "skill_code": generated_skill_code,
  "skill_category": skill_category or "general",
  "applicable_review_type": applicable_review_type or "general_task",
  "execution_profile": "general_flexible",
}
```

2. 创建 version：

```python
create_version_payload = {
  "clinical_intent": clinical_intent,
  "logic_notes": prompt_template,
  "input_schema": {
    "source": "prompt_editor",
    "fields": input_fields or []
  },
  "output_schema": {
    "source": "prompt_editor",
    "model_config": model_config or {}
  },
  "rule_templates": [],
  "risk_mapping_rules": []
}
```

3. 返回：

```json
{
  "ok": true,
  "skill_id": "...",
  "version_id": "...",
  "skill_name": "...",
  "editor_url": "/skill-studio/prompt/{skill_id}",
  "activation_hint": "如需在 Chat 中直接调用，请确认已安装/激活该技能"
}
```

### 流协议

- 与 `chat.py` 一致：Data Stream (`0:/2:/9:/a:/b:/c:/d:`)
- 错误通过合法 data part 返回，不吞异常

### 并发与超时

- 使用模块级有界线程池
- 工具执行：`run_in_executor(pool, ...) + asyncio.wait_for(...)`
- 保留超时错误回传

---

## 操作流程（系统内部）

1. 前端进入 AI 创建页
2. 用户多轮输入
3. 前端汇总全量历史并请求后端
4. 后端 LLM 生成 + 可选工具调用
5. 工具调用创建 skill/version 并返回结构化结果
6. 前端渲染创建成功卡片并给编辑入口
7. 用户进入 Prompt 编辑页继续完善并发布

---

## 关键接口/类型变更清单

### 后端

- `Settings.feature_skill_studio: bool`
- `GET /api/v1/features`：
  - from `{ chat, mcp }`
  - to `{ chat, mcp, skill_studio }`
- 新增 `POST /api/v1/skill-studio/ai-create/messages`

### 前端

- `type FeatureFlags` 新增 `skill_studio: boolean`
- `type CreateSkillPayload` 新增 `execution_profile`
- 新增 `createSkillStudioMessage(...)` API 调用及请求/响应类型

---

## 验证与测试

### 手工验收

1. `FEATURE_SKILL_STUDIO=true` 后：
   - Sidebar 两组出现 Skill Studio
   - `/skill-studio` 可访问
2. Prompt 新建：
   - 填写后创建成功并跳转详情页
3. AI 创建：
   - 多轮对话触发工具
   - 返回创建成功卡并可跳转编辑器
4. `FEATURE_SKILL_STUDIO=false`：
   - Sidebar 不显示入口
   - `/skill-studio` 404

### 自动化测试

#### 后端

- `features` 返回 `skill_studio`
- `skill_studio` 路由开关测试
- `create_skill_from_chat` 映射测试：
  - `create_skill` 必填字段齐全
  - `input_schema/output_schema` 包裹结构正确
  - 非法/空 `skill_code` 时后端自动生成合法 code
  - `skill_code` 冲突时后端重试并成功创建
- 超时/异常流协议测试（finish reason + error part）

#### 前端

- Feature flag 门禁测试
- Prompt 新建 payload 测试（包含四个业务关键字段）
- AI 创建工具结果渲染与跳转测试
- `npx tsc --noEmit` 通过

---

## 实施顺序（建议）

1. Feature flag 与后端路由骨架
2. Studio 落地页与 Sidebar 入口
3. Prompt 新建页（先打通创建链路）
4. AI 创建端点 + 页面
5. 联调与回归测试
6. 文档补充与上线开关策略

---

## 风险与规避

1. **422 风险（创建字段缺失）**
   - 规避：前端表单强制补齐 `skill_category/applicable_review_type`
2. **Schema 契约漂移**
   - 规避：统一 adapter，禁止直接把数组塞到 `input_schema`
3. **AI 流解析不一致**
   - 规避：复用现有 Data Stream 格式与解析工具
4. **LLM 生成 `skill_code` 不可用或冲突**
   - 规避：后端统一生成与校验 `skill_code`，并做唯一冲突重试
5. **创建后不可直接调用的认知落差**
   - 规避：成功卡显式展示 activation hint

---

## 二期预留（不在本次交付）

- React Flow 节点编排（LLM、条件、KB 检索、代码执行）
- AI 创建会话持久化与审计
- 一键“创建并安装到可调用环境”自动化链路
