# AI Create 页面改造：对话 + 编辑器合一（v5）

## Context

用户在 AI Create 页面通过 LLM 对话创建 skill 后，生成的 prompt 对普通用户来说难以修改（特别是包含代码的情况）。当前流程需要点击「进入编辑器」跳转到另一个页面。用户希望将对话界面与编辑界面合并：左侧对话，右侧实时显示 prompt 编辑 + 测试预览，减少页面切换，让非技术用户也能直观地修改和测试。

**约束**：保留现有 `/skill-studio/prompt/[id]` 编辑器页面不变，只改造 `/skill-studio/ai-create`。

---

## 方案概览

```
┌─ AI Create Page ──────────────────────────────────────────────────┐
│                                                                    │
│  [Chat 45%]                    │  [Editor Panel 55%]               │
│                                │                                    │
│  LLM 对话                      │  创建前: 空占位 / Artifact         │
│  (现有 useChat 逻辑)            │  创建后: InlineSkillEditor         │
│                                │  [Prompt][Fields][Model][Runtime][Test]│
│                                │                                    │
│  ┌──────────────────────┐      │    ┌──────────────────────────┐   │
│  │ 用户消息              │      │    │ PromptEditor (CodeMirror) │   │
│  │ AI 回复 + 工具卡片     │      │    │ + variable highlighting  │   │
│  │ ...                  │      │    └──────────────────────────┘   │
│  └──────────────────────┘      │                                    │
│                                │                                    │
│  [输入框]                       │                                    │
└────────────────────────────────┴────────────────────────────────────┘
```

---

## 改动清单

### 1. 新建 `InlineSkillEditor.tsx`

**文件**: `frontend/src/components/skill-editor/InlineSkillEditor.tsx`

轻量级编辑器面板，复用现有子组件，不引入新依赖。

**Props:**
```typescript
type InlineSkillEditorProps = {
  skillId: string;
  refreshTrigger: number;  // 每次新 tool result 到达时 +1
};
```

**内部结构:**
- 使用 `useSkillEditorState()` 管理 draft 状态（复用 `useSkillEditorState.ts`）
- `loadData()` 调用 `getSkillDetail()` + `listSkillVersions()` 获取最新数据
- 紧凑 header: 技能名称（只读显示，不可编辑）+ 保存按钮（保存即发布，见下方说明）
- **无版本选择器**：始终显示最新版本。AI Create 的协作场景下，用户不需要在历史版本之间切换——版本回溯由独立编辑器 `/skill-studio/prompt/[id]` 承担。这同时消除了"AI 更新时用户正在查看旧版本被强行跳回"的问题。
- **5 个 Tab**（与完整编辑器对齐，支持 deep_agent）:
  - **Prompt**: clinical_intent 文本框 + `PromptEditor`
  - **Fields**: `SchemaEditor`
  - **Model**: `ModelConfigPanel`
  - **Runtime**: runtime_mode 选择器 + agent_policy JSON 编辑 + runtime 状态/revalidate 按钮 + `FileBindingsPanel`（条件渲染，仅 `general_flexible` profile 显示）
  - **Test**: `FormPreview` + `TestRunner`（传入完整 runtime props：`skillId`, `skillVersionId`, `runtimeMode`, `agentPolicyText`, `runtimeStatus`, `runtimeErrorText`）

#### 保存语义：保存 = 保存 + 发布（原子化）

AI Create 场景下，InlineSkillEditor 的「保存」同时执行创建版本 + 发布。

**原因**：后端 `update_skill_prompt`（`skill_studio.py` L810）读取 `ORDER BY created_at DESC LIMIT 1`（最新版本，含未发布草稿），然后 L854 直接 `publish_version()`。如果右侧只保存不发布（创建草稿），AI 下次 `update_skill_prompt` 会读取该草稿并自动发布，导致用户的未发布草稿被意外发布。

**原子性保证**：前端 `createSkillVersion()` 和 `publishSkillVersion()` 是两个独立 HTTP 请求（`POST /skills/{id}/versions` + `POST /skills/{id}/publish`）。如果第二步失败（网络中断、页面关闭等），最新版本会停留在 `is_published=0`，从而被 `update_skill_prompt` 以草稿身份读取并意外发布。

**解决方案**：新增一个后端 endpoint 将创建+发布合为单次请求。

**后端改动** — `backend/app/api/v1/skills.py` 新增：

router 已有 `prefix="/skills"`（L36），所以路由写 `/{skill_id}/versions/save-and-publish`：

```python
@router.post("/{skill_id}/versions/save-and-publish")
def save_and_publish_version(
    skill_id: str,
    payload: CreateSkillVersionRequest,  # 复用现有 schema
    conn=Depends(get_db),
):
    """Atomic create + publish for InlineSkillEditor."""
    try:
        version_id = create_skill_version(conn, skill_id, payload.model_dump())
        warnings = publish_version(conn, skill_id, version_id, release_note="编辑器保存")
    except ValueError as exc:
        _raise_for_value_error(exc)  # 404/422 映射，与现有 endpoint 一致
    return ok({"version_id": version_id, "warnings": warnings})
```

关键点：
- 路由 `/{skill_id}/...` 不带 `/skills` 前缀（router 已有）
- `ok()` 包装响应，匹配 `{ success, data, error }` envelope（`schemas/common.py` L6）
- `_raise_for_value_error()` 复用现有错误映射（L41-46），与 `create_skill_version_item`（L156）和 `publish_skill_version`（L182）一致
- `conn` 通过 `Depends(get_db)` 注入，FastAPI 的 `get_db` 会在请求结束时自动 commit/rollback，保证原子性
- 复用 `CreateSkillVersionRequest` schema，无需定义新 payload

**前端改动** — `frontend/src/lib/api.ts` 新增：
```typescript
export async function saveAndPublishVersion(
  skillId: string, payload: CreateSkillVersionPayload
): Promise<{ version_id: string; warnings?: string[] }> {
  return requestJson(`/skills/${skillId}/versions/save-and-publish`, {
    method: "POST", body: JSON.stringify(payload),
  });
}
```

`requestJson` 会自动 unwrap `data` 字段（`api.ts` L449），所以返回类型直接是 `{ version_id, warnings }`。

InlineSkillEditor 的保存按钮调用 `saveAndPublishVersion()` 而非分两步。

这与独立编辑器 `/skill-studio/prompt/[id]` 的分离式保存/发布不同，但在 AI Create 这个协作式场景下是正确语义。

#### 刷新时的未保存草稿冲突处理

`refreshTrigger` 变化时不直接调 `loadData()` 覆盖，而是:

1. 先用 `isDirty` 标记判断当前 draft 是否有未保存修改
   - `isDirty` = 对比当前 draft 与上次 `LOAD_FROM_VERSION` 加载的快照
   - 比较 `EditorDraft` 全部可编辑字段：`prompt_template`, `clinical_intent`, `input_schema`, `model_config`, `runtime_mode`, `agent_policy_text`
   - 每次 `LOAD_FROM_VERSION` 成功后，将 draft 序列化为 JSON 字符串存入 `lastLoadedSnapshotRef.current`
   - `isDirty` = `JSON.stringify(currentDraftSubset) !== lastLoadedSnapshotRef.current`
2. 如果 `isDirty === false`：静默 `loadData()`，无感刷新
3. 如果 `isDirty === true`：显示顶部黄色提示条：
   ```
   ⚠ AI 已更新此技能，是否加载最新版本？（当前未保存的修改将丢失）
   [加载最新] [保留当前]
   ```
   - "加载最新" → `loadData()` + 更新 snapshot
   - "保留当前" → 设置 `pendingRefreshRef.current = false`，忽略本次触发

**字段快照提取函数:**
```typescript
function draftSnapshot(d: EditorDraft): string {
  return JSON.stringify({
    prompt_template: d.prompt_template,
    clinical_intent: d.clinical_intent ?? "",
    input_schema: d.input_schema,
    model_config: d.model_config,
    runtime_mode: d.runtime_mode ?? "default",
    agent_policy_text: d.agent_policy_text ?? "",
  });
}
```

#### Chat 和 Editor 的字段 schema 能力差异

**已知限制**：AI 侧工具（`create_skill_from_chat` / `update_skill_prompt`）的 `_normalize_input_fields()`（`skill_studio.py` L486）只保留 `key`, `label`, `type`, `required`, `options`，支持的 type 范围为 `text/textarea/select`。而右侧编辑器的 `SchemaEditor` 支持 `number/date/switch` 以及 `placeholder/description/group/span/defaultValue` 等元数据（`types.ts` L1-12）。

**处理方式**：这是现有后端工具的能力边界，本次前端改造不改动后端。具体行为：
- 用户在右侧编辑器添加 `number`/`date`/`switch` 类型字段 → 正常保存（editor → `createSkillVersion` 走完整 payload，不经过 `_normalize_input_fields`）
- AI 调 `update_skill_prompt` 时如果不传 `input_fields` 参数 → 保留现有 schema 不变（L827 只在 `args.get("input_fields")` 存在时才覆盖）
- AI 调 `update_skill_prompt` 且传了 `input_fields` → 会用 normalize 后的简化 schema 覆盖，用户在右侧添加的高级字段元数据会丢失
- 这与当前独立编辑器 + chat 更新的行为一致，不是本次引入的新问题

**复用的现有组件（全部原样使用，零改动）:**

| 组件 | 文件 | 作用 |
|------|------|------|
| `PromptEditor` | `frontend/src/components/skill-editor/PromptEditor.tsx` | CodeMirror + `{{variable}}` 高亮 + 自动补全 |
| `SchemaEditor` | `frontend/src/components/skill-editor/SchemaEditor.tsx` | 字段增删改（支持 6 种类型 + 元数据） |
| `ModelConfigPanel` | `frontend/src/components/skill-editor/ModelConfigPanel.tsx` | 模型参数配置 |
| `FormPreview` | `frontend/src/components/skill-editor/FormPreview.tsx` | 根据 schema 渲染表单收集测试值 |
| `TestRunner` | `frontend/src/components/skill-editor/TestRunner.tsx` | 调用 test-prompt 端点，流式输出（传入 runtimeMode/agentPolicyText/runtimeStatus） |
| `FileBindingsPanel` | `frontend/src/components/skill-editor/FileBindingsPanel.tsx` | KB 文件绑定（Runtime tab 内嵌入口） |
| `useSkillEditorState` | `frontend/src/components/skill-editor/useSkillEditorState.ts` | reducer + `versionToEditorDraft()` + `editorDraftToPayload()` |

**参考实现**: `SkillEditorPage.tsx` 中的 `loadData()`, `handleSave()`, `handlePublish()`, `handleRevalidate()` 逻辑可直接复制简化。

### 2. 改造 `ai-create/page.tsx`

**文件**: `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`

**A. 新增状态:**
```typescript
const [skillId, setSkillId] = useState<string | null>(null);
const [editorRefreshTrigger, setEditorRefreshTrigger] = useState(0);
```

**B. 持久化 skillId + creation_token（页面刷新不丢失）:**

`skillId` 持久化到 URL search param `?skill=xxx`，`creation_token` 持久化到 `sessionStorage`：

```typescript
// 初始化时恢复
useEffect(() => {
  const params = new URLSearchParams(window.location.search);
  const savedSkillId = params.get("skill");
  if (savedSkillId) setSkillId(savedSkillId);
  const savedToken = sessionStorage.getItem(`studio_token_${savedSkillId}`);
  if (savedToken) setCreationToken(savedToken);
}, []);

// 设置时同步
function updateSkillSession(id: string, token: string) {
  setSkillId(id);
  setCreationToken(token);
  const url = new URL(window.location.href);
  url.searchParams.set("skill", id);
  window.history.replaceState({}, "", url.toString());
  sessionStorage.setItem(`studio_token_${id}`, token);
}
```

- `skillId` in URL → 刷新后编辑器可恢复
- `creation_token` in sessionStorage → 刷新后 chat 可对同一 skill 发起新的更新请求（`update_skill_prompt`）
- sessionStorage 随 tab 关闭自动清除，不会长期泄露 token
- token 本身有 1 小时 TTL（后端 `skill_studio.py` L399），过期后后端 `_verify_creation_token` 返回 None，`_execute_update_skill_prompt` L794 走"请先创建技能"错误路径。前端不需要专门处理过期——该错误会通过正常 tool result error 显示在 chat 中（与当前行为一致）

**刷新后的能力边界**：
- ✅ 编辑器恢复（通过 URL skillId 重新加载 skill 数据）
- ✅ chat 可对同一 skill 发起 `update_skill_prompt`（通过 sessionStorage token 恢复 `created_skill_id`）
- ❌ 对话历史不恢复（`useChat` 的 `messages` 是内存状态，刷新后为空）
- ❌ LLM 无法自动获知当前 skill 的内容（后端没有"读取 skill 内容"的 tool，`_build_llm_messages` 只重建 chat 历史）
- 因此刷新后用户需要在 chat 中重新描述修改意图并提供足够上下文（如"把 prompt 中的 X 改成 Y"），而不是直接说"继续优化"。这与当前 AI Create 页面的刷新行为一致——本次改造不引入对话持久化

**C. Tool result 扫描 + 去重机制:**

现有 `creationToken` 提取之所以安全，是因为它按 token 值幂等更新。`editorRefreshTrigger` 需要额外的去重保护，否则 `useEffect` 在每次 `messages` 变化时重新扫描历史，会对同一 tool result 重复触发。

```typescript
// 已处理过的 toolCallId 集合，防止重复触发 refreshTrigger
const processedToolCallIdsRef = useRef<Set<string>>(new Set());

useEffect(() => {
  for (let i = messages.length - 1; i >= 0; i--) {
    const msg = messages[i];
    if (!msg.parts) continue;
    for (let j = msg.parts.length - 1; j >= 0; j--) {
      const part = msg.parts[j];
      if (part.type !== "tool-invocation" || !("toolInvocation" in part)) continue;
      const inv = part.toolInvocation;
      if (inv.state !== "result") continue;

      // 跳过已处理的 toolCallId
      if (processedToolCallIdsRef.current.has(inv.toolCallId)) continue;

      if (inv.toolName === "create_skill_from_chat") {
        const result = parseResult(inv.result);
        if (result?.ok && result?.skill_id && result?.creation_token) {
          processedToolCallIdsRef.current.add(inv.toolCallId);
          updateSkillSession(result.skill_id, result.creation_token);
          setEditorRefreshTrigger(t => t + 1);
          return;  // 只处理最新的 create
        }
      }

      if (inv.toolName === "update_skill_prompt") {
        const result = parseResult(inv.result);
        if (result?.ok) {
          processedToolCallIdsRef.current.add(inv.toolCallId);
          setEditorRefreshTrigger(t => t + 1);
          // 不 return，继续向前扫描找 create（获取 token）
        }
      }
    }
  }
}, [messages]);
```

**关键点**：`processedToolCallIdsRef` 是 `useRef<Set>`，不参与 React 渲染。每个 `toolCallId` 全局唯一（后端生成），用它做去重键是安全的。

**D. 布局变更:**
```
创建前:  [Chat w/ Artifact]  （保留现有 artifact panel 行为不变）
创建后:  [Chat 45%] | [InlineSkillEditor 55%]
```

**E. Artifact 面板共存方案:**

创建后，chat 侧工具卡片（preview_skill、tool args/result 展开）仍需要查看 JSON/代码的能力。处理方式：

- 保留页面级 `useArtifactPanel()` hook 不变，`onOpenArtifact` 回调不变
- 创建后右侧面板为 `InlineSkillEditor`，artifact **以 Dialog 弹窗形式打开**（复用现有窄屏模式，`page.tsx` L277-283 的 `<Dialog>` 包裹 `<ArtifactPanel>`）
- 即：当 `skillId` 存在时，`artifactOpen && isLargeScreen` 的侧边 panel 分支不渲染，统一走 Dialog 路径

```typescript
// 创建前: 大屏用侧边 panel（现有行为）
{!skillId && artifactOpen && isLargeScreen && artifactData && (
  <div className="w-[45%] border-l border-zinc-100 overflow-hidden">
    <ArtifactPanel data={artifactData} onClose={closeArtifact} />
  </div>
)}

// 创建后: 大屏也用 Dialog（不与 editor 抢空间）
// 以及: 创建前的小屏也用 Dialog（现有行为）
{artifactOpen && (skillId || !isLargeScreen) && artifactData && (
  <Dialog open onOpenChange={(open) => { if (!open) closeArtifact(); }}>
    <DialogContent className="max-w-[95vw] h-[90vh] p-0">
      <ArtifactPanel data={artifactData} onClose={closeArtifact} />
    </DialogContent>
  </Dialog>
)}
```

**F. ToolResultCard 调整:**
- `create_skill_from_chat` 成功卡片：将 `router.push()` 跳转按钮改为:
  - 文字提示"右侧编辑器已就绪"
  - 可选链接"新标签页打开完整编辑器"（`window.open(..., '_blank')`）

---

## 数据流

```
Chat (左)                          Editor (右)
  │                                    │
  │ create_skill_from_chat             │
  │ ─ processedToolCallIds 去重 ─────> │ loadData(skillId)
  │   skill_id → URL ?skill=xxx       │ → getSkillDetail + listSkillVersions
  │   creation_token → sessionStorage  │ → dispatch(LOAD_FROM_VERSION)
  │                                    │ → 更新 lastLoadedSnapshot
  │                                    │
  │ update_skill_prompt                │
  │ ─ processedToolCallIds 去重 ─────> │ refreshTrigger++
  │                                    │ → isDirty? 提示用户 : 静默 loadData()
  │                                    │
  │                                    │ 用户手动编辑 → 点击保存
  │                                    │ → saveAndPublishVersion() (原子)
  │                                    │ → loadData(newVersionId)
  │                                    │ → 更新 lastLoadedSnapshot
  │                                    │
  │ 页面刷新                           │
  │ ← URL ?skill=xxx                  │ → loadData(skillId) 恢复编辑器
  │ ← sessionStorage token            │ → chat 可对同一 skill 发起更新
  │ ← messages 不恢复                  │ → 用户需重新描述修改意图
```

**双向同步策略:**
- Chat → Editor: 自动（processedToolCallIds 去重 + refreshTrigger + isDirty 保护）
- Editor → Chat: 不自动同步。用户可在 chat 中描述修改需求，LLM 调 `update_skill_prompt` 触发 editor 刷新

---

## 边界情况

| 场景 | 处理 |
|------|------|
| 页面刷新 | skillId 从 URL 恢复 → 编辑器重新加载；token 从 sessionStorage 恢复 → chat 可发起更新；对话历史不恢复 → 用户需重新描述修改意图 |
| creation_token 过期（1h） | 后端 `_verify_creation_token` 返回 None → `update_skill_prompt` 返回"请先创建技能"错误 → 正常显示在 chat tool result 中。编辑器不受影响，仍可独立保存/测试 |
| Tab 关闭 | sessionStorage 自动清除，token 不泄露 |
| LLM 创建第二个 skill | updateSkillSession 更新为新值，editor 切换到新 skill |
| 同一 tool result 重复扫描 | processedToolCallIdsRef 去重，同一 toolCallId 只触发一次 refreshTrigger |
| 右侧有未保存修改 + AI 更新 | 黄色提示条："AI 已更新，加载最新 / 保留当前"，不静默覆盖。isDirty 比较 EditorDraft 全部可编辑字段 |
| 右侧保存 → AI 更新的发布语义 | InlineSkillEditor 保存即发布（`saveAndPublishVersion` 原子 endpoint），单次 DB commit 保证不会留下未发布草稿 |
| AI 更新 input_fields 覆盖高级字段元数据 | 已知限制（与现有行为一致）：AI 的 `_normalize_input_fields` 只保留基础字段。AI 不传 `input_fields` 时保留现有 schema 不变 |
| 版本切换 | InlineSkillEditor 无版本选择器，始终显示最新版本。版本回溯由独立编辑器承担 |
| deep_agent skill | Runtime tab 显示模式选择 + agent_policy + revalidate + FileBindingsPanel；Test tab 传入完整 runtime props |
| 窄屏 (<1024px) | MVP 阶段不处理，保持现有行为 |
| 创建后查看 chat 工具卡片代码 | artifact 以 Dialog 弹窗打开，不与 editor 面板冲突 |

---

## 文件清单（共 4 个文件）

| 文件 | 操作 | 说明 |
|------|------|------|
| `frontend/src/components/skill-editor/InlineSkillEditor.tsx` | **新建** | 轻量编辑器面板，含 dirty 检测 + 冲突提示 + 原子保存发布 + 无版本选择器 |
| `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx` | **修改** | 集成编辑器面板，skillId/token 持久化，tool result 去重，artifact 弹窗化 |
| `backend/app/api/v1/skills.py` | **修改** | 新增 `POST /skills/{id}/versions/save-and-publish` 原子 endpoint |
| `frontend/src/lib/api.ts` | **修改** | 新增 `saveAndPublishVersion()` 函数 |

**零改动文件**: PromptEditor, SchemaEditor, ModelConfigPanel, FormPreview, TestRunner, FileBindingsPanel, useSkillEditorState, EditorHeader, SkillEditorPage

---

## 验证

1. 启动前端 `cd frontend && npm run dev`
2. 访问 `/skill-studio/ai-create`
3. **创建前**: 页面为全宽 chat，artifact 侧边面板正常工作
4. **对话创建技能** → 右侧编辑器面板自动出现，显示生成的 prompt，URL 变为 `?skill=xxx`
5. 在右侧 Prompt tab 手动编辑 → 保存 → 版本号更新（已发布状态）
6. 在左侧对话中说"优化一下 prompt" → LLM 调 `update_skill_prompt` → 右侧自动刷新显示最新内容
7. **去重测试**: 继续在左侧发送消息 → editor 不会因历史 tool result 重复 reload
8. **冲突测试**: 右侧修改 prompt + clinical_intent + runtime_mode（不保存），左侧让 AI 更新 → 出现黄色提示条，不静默覆盖
9. 切换到 Test tab → 填入测试数据 → 运行测试 → 流式输出正常
10. **deep_agent 测试**: 创建 deep_agent 类型技能 → Runtime tab 出现 → agent_policy 可编辑 → revalidate 按钮可用 → 文件绑定可用
11. **Artifact 弹窗测试**: 创建后点击 chat 中的工具卡片代码 → Dialog 弹窗打开 artifact，不与编辑器面板冲突
12. **刷新页面** → URL `?skill=xxx` 保留 → 编辑器重新加载 → chat 历史为空（预期行为）→ 输入"把 prompt 中的 X 改成 Y" → AI 调 `update_skill_prompt` 成功
13. **Token 过期**: 等 1h 或手动清除 sessionStorage → chat 中更新 → tool result 显示"请先创建技能"→ 编辑器仍可正常保存
14. **原子保存测试**: 右侧编辑 → 保存 → 只发一个请求到 `/skills/{id}/versions/save-and-publish` → 返回 `{ success: true, data: { version_id, warnings } }` → 版本已发布
15. **错误映射测试**: 对不存在的 skill_id 调用 save-and-publish → 返回 404（不是 500）
14. 现有 `/skill-studio/prompt/[id]` 页面访问正常，不受影响
15. `npm run build` 编译通过
