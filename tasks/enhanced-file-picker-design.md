# 增强型文件附加选择器 — 设计方案 v10（终版）

> 状态：待评审
> 创建：2026-03-14，更新：2026-03-15
> 场景：AI 创建页面（skill-studio/ai-create）文件附加弹窗升级
> 经过九轮 Codex 评审修订，本文档为自包含终版，不依赖任何前序版本。

---

## 1. Context

AI 创建页面的文件附加弹窗（FileBindingPicker）功能过于简陋：只有平铺文件列表 + 搜索，无法区分来源、无法直接上传、无法看到索引状态。用户需要类似资料库的完整体验。

## 2. 核心设计决策

### 2.1 角色分类职责

前端只传 `file_ids[]`。角色由 AI 对话中 `confirm_requirements({ file_roles })` 完成（支持 `reference`/`data_source`/`sample`）。前端选择器不参与角色指定。

### 2.2 附件数量上限（前后端对齐）

**硬限制 8 个文件**。

**前端**：`excludeFileIds.size + 本次新选 ≥ 8` → checkbox + 上传按钮禁用。标题栏和底栏显示总占用 `(t/8)`。

**后端**：请求入口硬拒绝 >N。

```python
# backend/app/api/v1/skill_studio.py — 请求处理入口

if settings.studio_file_limit:  # 独立 flag，默认关
    max_files = settings.studio_max_files  # 默认 8
    if len(req.file_ids) > max_files:
        raise HTTPException(
            status_code=400,
            detail=f"最多支持 {max_files} 个文件，当前 {len(req.file_ids)} 个",
        )
```

**两个阶段**：
- **flag 关（过渡态）**：后端不校验上限，旧前端 >8 文件仍按旧行为运行（system prompt 注入前 8 个，tool_context 保留全部）。这是已知的旧行为不一致，本次不修。
- **flag 开（目标态）**：前端硬限 8 + 后端硬拒绝 >8 = 全链路 ≤8 保证。旧标签页若发 >8 → 400，前端会显示后端返回的错误文本（JSON 格式，非友好化文案，可接受的过渡体验）。

### 2.3 后端门禁：附件变更硬失效

**门禁 1**（原有不变）：`_has_confirmed_requirements` — 必须先 confirm。
**门禁 2**（新增，flag 控制）：`_validate_confirmed_vs_current` — confirmed file_roles 必须匹配当前 file_ids。

```python
def _validate_confirmed_vs_current(messages: list[dict], context: dict) -> str | None:
    """Validate confirmed file_roles match current file_ids.
    Returns error message if mismatch, None if OK.
    """
    confirmed = _extract_confirmed_requirements(messages)
    if not confirmed:
        return None  # 门禁 1 负责拦截 "未 confirm"

    current_ids = set((context or {}).get("file_ids", []))
    confirmed_ids = {f["file_id"] for f in confirmed.get("file_roles", [])}

    if current_ids != confirmed_ids:
        parts = []
        if current_ids - confirmed_ids:
            parts.append(f"新增文件未分类: {list(current_ids - confirmed_ids)}")
        if confirmed_ids - current_ids:
            parts.append(f"已确认文件已被移除: {list(confirmed_ids - current_ids)}")
        if not current_ids and confirmed_ids:
            parts.append("所有附件已移除，请以空 file_roles 重新确认")
        return f"附件已变更，请重新调用 confirm_requirements。{'；'.join(parts)}"
    return None
```

**门禁调用**（替换 L1417-1429）：
```python
if tc["name"] in ("preview_skill", "create_skill_from_chat"):
    if not _has_confirmed_requirements(llm_messages):           # 门禁 1（原有）
        yield error("必须先调用 confirm_requirements"); continue
    if settings.studio_file_role_gate:                          # 门禁 2（独立 flag）
        stale = _validate_confirmed_vs_current(llm_messages, tool_context)
        if stale:
            yield error(stale); continue
```

**语义表**：

| current_ids | confirmed_ids | 门禁 1 | 门禁 2 | 结果 |
|-------------|---------------|--------|--------|------|
| 空 | — (无 confirm) | 拦截 | — | 请先 confirm |
| 空 | 空 | 通过 | 匹配 → 通过 | OK |
| 空 | 非空 | 通过 | **不匹配 → 拦截** | 附件已变更 |
| 非空 | — (无 confirm) | 拦截 | — | 请先 confirm |
| 非空 | = current | 通过 | 匹配 → 通过 | OK |
| 非空 | ≠ current | 通过 | **不匹配 → 拦截** | 附件已变更 |

### 2.4 Feature flags + 发布策略

新增两个独立配置，分别控制两个不同约束：

| Flag | 默认 | 控制内容 | 回滚影响 |
|------|------|---------|---------|
| `STUDIO_FILE_LIMIT=false` | 关 | 超限 400 拒绝 | 关闭后旧前端 >8 恢复旧行为 |
| `STUDIO_FILE_ROLE_GATE=false` | 关 | 门禁 2（附件变更硬失效） | 关闭后附件变更不拦截 |

**硬依赖**：`STUDIO_FILE_ROLE_GATE` 依赖 `STUDIO_FILE_LIMIT`。后端启动时校验：
```python
if settings.studio_file_role_gate and not settings.studio_file_limit:
    raise RuntimeError(
        "STUDIO_FILE_ROLE_GATE requires STUDIO_FILE_LIMIT=true"
    )
```

**注意**：flag 变更需要修改 `.env` 配置并重启后端服务才能生效（`get_settings()` 启动时缓存）。

**发布顺序**：前后端同步发布，两个 flag 均默认关。
1. 上线后旧标签页/旧资源不受影响
2. 确认新前端全量覆盖后，先开 `STUDIO_FILE_LIMIT` → 修改配置 + 重启后端
3. 再开 `STUDIO_FILE_ROLE_GATE` → 修改配置 + 重启后端
4. 回滚时可独立关闭（关 ROLE_GATE 不影响 FILE_LIMIT；关 FILE_LIMIT 会自动要求关 ROLE_GATE），每次变更均需重启

### 2.5 流式期间锁定附件

当 `status === "submitted" || status === "streaming"` 时：
- 选择器打开按钮 → disabled
- 已附加文件移除按钮 → disabled

### 2.6 附件变化后的上下文提示

**状态基准**：`lastConfirmedFileIds`（从 tool result 中提取），不是上次附件快照。

```typescript
const [lastConfirmedFileIds, setLastConfirmedFileIds] = useState<Set<string> | null>(null);
const [pendingNote, setPendingNote] = useState<string | null>(null);
const prevFilesRef = useRef<Map<string, LibraryFile>>(new Map());

// ── 监听 confirm_requirements complete → 更新快照 ──
// 规则：从 messages 尾部向前、每条 message 的 parts 也从尾部向前扫描，
// 取最近一次 confirm_requirements(status=complete) 的 result 作为快照。
// 与现有 tool result 扫描模式保持一致（page.tsx L247-255）。
useEffect(() => {
  for (let i = messages.length - 1; i >= 0; i--) {
    const msg = messages[i];
    if (msg.role !== "assistant" || !Array.isArray(msg.parts)) continue;
    for (let j = msg.parts.length - 1; j >= 0; j--) {
      const part = msg.parts[j];
      if (part.type !== "tool-invocation") continue;
      if (part.toolInvocation.toolName !== "confirm_requirements") continue;
      if (part.toolInvocation.state !== "result") continue;
      try {
        const result = typeof part.toolInvocation.result === "string"
          ? JSON.parse(part.toolInvocation.result) : part.toolInvocation.result;
        if (result?.status === "complete" && result?.confirmed_args?.file_roles) {
          const ids = new Set(result.confirmed_args.file_roles.map(
            (f: { file_id: string }) => f.file_id
          ));
          setLastConfirmedFileIds(ids);
          setPendingNote(null);
          return;
        }
      } catch { /* ignore parse errors */ }
    }
  }
  // 未找到任何 complete confirm → 保持 null
}, [messages]);

// ── 附件变化 → 对比 lastConfirmedFileIds 生成 note ──
useEffect(() => {
  const currentIds = new Set(attachedFiles.map(f => f.file_id));
  attachedFiles.forEach(f => prevFilesRef.current.set(f.file_id, f));

  // 分支 A：从未 confirm 过
  if (lastConfirmedFileIds === null) {
    if (currentIds.size === 0) {
      setPendingNote(null);  // 清空 → 清 banner
      return;
    }
    const hasReply = messages.some(m => m.role === "assistant");
    if (hasReply) {
      const fileList = attachedFiles.map(f => `${f.original_name} (${f.file_id})`).join(", ");
      setPendingNote(`[附件已添加] 当前附件: ${fileList}。请确认文件角色。`);
    }
    return;
  }

  // 分支 B：已有确认记录 → 对比
  if (setsEqual(currentIds, lastConfirmedFileIds)) {
    setPendingNote(null);  // 回到已确认集合 → 清 banner
    return;
  }

  // 不一致 → 生成"重新确认"note（精确列出 added + removed）
  const addedIds = [...currentIds].filter(id => !lastConfirmedFileIds.has(id));
  const removedIds = [...lastConfirmedFileIds].filter(id => !currentIds.has(id));
  const addedNames = attachedFiles
    .filter(f => addedIds.includes(f.file_id))
    .map(f => `${f.original_name} (${f.file_id})`);
  const removedNames = removedIds.map(id => {
    const prev = prevFilesRef.current.get(id);
    return prev ? `${prev.original_name} (${id})` : id;
  });
  const parts: string[] = [];
  if (addedNames.length) parts.push(`新增: ${addedNames.join(", ")}`);
  if (removedNames.length) parts.push(`移除: ${removedNames.join(", ")}`);
  const currentList = attachedFiles.map(f => `${f.original_name} (${f.file_id})`).join(", ") || "无";
  setPendingNote(
    `[附件已更新] ${parts.join("；")}。当前附件: ${currentList}。请重新确认文件角色。`
  );
}, [attachedFiles, lastConfirmedFileIds]);
```

**关键特性**：
- 基准是 `lastConfirmedFileIds`，不是上次附件快照
- 附件回到已确认集合 → 自动清 banner
- **删光附件规则**：
  - 未 confirm + 删光 → 清 banner（无需提示，没有需要失效的确认）
  - 已 confirm + 删光 → 生成"重新确认" note（旧确认有 file_roles，需要失效）
- AI 重新 confirm 成功 → 更新快照 + 清 banner
- 首次 confirm 前文案 = "请确认"，已 confirm 后 = "请重新确认"
- 多次增删 → `setPendingNote` 覆盖（防抖）

### 2.7 提交机制

**冻结为 `submitWithNote()` + `append()`**，不依赖 useChat 默认 input 提交。

```typescript
const submitWithNote = useCallback(async (userText: string) => {
  let content = userText.trim();
  const noteToSend = pendingNote;
  if (noteToSend) {
    content = content ? `${noteToSend}\n\n${content}` : noteToSend;
  }
  if (!content) return;
  setStreamError(null);
  setInput("");
  try {
    await append({ role: "user", content });
    // 成功后才清 pendingNote，失败时保留以便重试
    if (noteToSend) setPendingNote(null);
  } catch {
    // append 失败 → pendingNote 保留，banner 继续显示
    // streamError 由 useChat onError 回调设置
  }
}, [pendingNote, append]);

const handleFormSubmit = (e: React.FormEvent) => {
  e.preventDefault();
  submitWithNote(input);
};

const canSubmit =
  (input.trim().length > 0 || !!pendingNote) &&
  status !== "submitted" && status !== "streaming";

const handleKeyDown = (e: KeyboardEvent) => {
  if (e.key === "Enter" && !e.shiftKey && canSubmit) {
    e.preventDefault();
    submitWithNote(input);
  }
};
```

- `append()` 直接插入消息，绕过 useChat 默认 input 路径
- 有 pendingNote 无用户输入 → 仍可发送（`canSubmit` 允许）
- Enter/按钮统一走 `submitWithNote()`

**输入框上方 pending banner**：
```tsx
{pendingNote && (
  <div className="px-3 py-1.5 bg-amber-50 border border-amber-200 rounded text-xs text-amber-700">
    附件已变更，下次发送时将通知 AI {lastConfirmedFileIds ? "重新" : ""}确认文件角色
  </div>
)}
```

### 2.8 绑定结果 + publish 顺序

`create_skill_from_chat` 中把 `publish_version` 移到文件绑定完成之后调用。

**返回结构**：
```json
{
    "ok": true,
    "skill_id": "sk-xxx",
    "warnings": [],
    "binding_results": [
        {"file_id": "f1", "role": "reference", "status": "ok"},
        {"file_id": "f2", "role": "reference", "status": "failed", "reason": "文件未索引"}
    ]
}
```

- data_source 导入失败 → 整体 `ok=false`（不走部分成功）
- reference/sample 绑定失败 → `binding_results.status=failed` + 整体 `ok=true`

**前端判断**：
- `binding_results` 全 ok 或无该字段 → 绿色成功
- 有 failed → 琥珀色 + 补救指引（"请在索引完成后到编辑器中重新绑定"）

---

## 3. UI 布局

```
┌──────────────────────────────────────────────────────────────────┐
│ 选择资料文件                                       (5/8)  [×]    │
├───────────┬──────────────────────────────────────────────────────┤
│           │  [🔍 搜索文件名...]            [📤 上传新文件]        │
│ 文件来源   │──────────────────────────────────────────────────────│
│           │                                                      │
│ ▸ 全部文件 │  ☐ 临床指南v3.pdf     系统  ✅已索引                 │
│ ▾ 系统文件 │  ☑ 药品目录.xlsx      系统  ✅已索引                 │
│   ├ 指南   │  ☐ 输出模板.xlsx     个人  ✅已索引                 │
│   └ 模板   │  ☐ 新上传.pdf        个人  ⏳处理中                 │
│ ▾ 个人文件 │  ☑ 已选文件A.pdf     系统  ✅已索引                 │
│   └ 我的   │                                                      │
│           │  共 23 个文件，第 1/2 页      [◀ 上一页] [下一页 ▶]  │
├───────────┴──────────────────────────────────────────────────────┤
│ 已选 2 (总 5/8): 📄 A.pdf [×]  📄 目录.xlsx [×]   [确认附加]   │
└──────────────────────────────────────────────────────────────────┘
```

- **Dialog**：max-w-4xl，max-h-[80vh]
- **左栏**（180px 固定）：只读目录导航 FolderNav
- **右栏**（flex-1）：文件列表 + 工具栏（搜索 + 上传按钮）
- **底栏**（固定）：已选汇总 `已选 n (总 t/8)` + 确认按钮

---

## 4. 交互流程

### 4.1 文件浏览
- 左栏 FolderNav：三个虚拟根（全部/系统/个人），下挂实际文件夹
  - 从 `listLibraryFolders()` 加载，按 scope 分组构建树
  - 点击切换 scope + folder_id → 右栏刷新
  - **只读**：无创建/删除/重命名操作
- 右栏：`listLibraryFiles({ scope, folder_id, q, lifecycle_status: 'active' })`
- 文件行：checkbox + 文件名 + scope badge + 索引状态 badge

### 4.2 文件选择
- checkbox toggle，多选
- `excludeFileIds.size + 本次已选 ≥ 8` → 未选中 checkbox 禁用
- excludeFileIds 对应行：disabled + "已附加" badge
- **跨页/跨目录保持选中**：`Map<file_id, LibraryFile>` 独立于分页

### 4.3 搜索行为
- 统一规则：**切换目录** 和 **上传完成** 均清空搜索词 + 重置到第 1 页

### 4.4 索引状态

| 条件 | 显示 | 可选 |
|------|------|------|
| `is_searchable=true` | 🟢 已索引 | ✅ |
| `index_status='pending'\|'running'` | 🟡 处理中（行内提示："文件正在处理"） | ✅ |
| `index_status='failed'` | 🔴 索引失败（行内提示："索引失败，建议重新处理"） | ✅ |

不做前端硬阻断。后端 `binding_results` 会报告绑定失败。

### 4.5 本地上传
- [📤 上传新文件] 按钮：满额时 disabled
- **原样复用 UploadDialog**（保留 doc_type 选择、文件夹上传、批量结果面板等全部交互）
- 上传目标策略：
  - 选中具体文件夹 → 继承 scope + folder_id
  - 选中 scope 虚拟节点 → 继承 scope，folder_id=null
  - "全部文件" / 未选中 → scope="user"，folder_id=null
- 上传完成后：
  - 重置到第 1 页 + 清空搜索词
  - 刷新左侧目录树（refreshKey++，新子目录会出现在树中）
  - 不自动选中新文件
  - 文件夹上传的文件在新建子目录中可见（需在树中点击该目录）

### 4.6 Dialog 生命周期

| 事件 | 行为 |
|------|------|
| 打开 | 全新状态：空选中集、第 1 页、无搜索、根目录 |
| 取消/关闭 | 丢弃本次选择，不回调 |
| 确认 | 回调 `onConfirm(selectedFiles)` 并关闭 |
| 再次打开 | 全新状态（不保留上次未确认的选择） |

### 4.7 底部汇总
- `已选 n (总 t/8):` + 文件名 chips（可移除）+ 确认按钮
- 无选中 → 确认按钮 disabled

---

## 5. 数据结构

```typescript
type EnhancedFilePickerProps = {
  open: boolean;
  onClose: () => void;
  onConfirm: (files: LibraryFile[]) => void;
  /** 已附加文件 ID（disabled + 计入上限） */
  excludeFileIds?: Set<string>;
  /** 最大总文件数（含 exclude），默认 8 */
  maxFiles?: number;
};

// 内部状态
// selectedFiles: Map<string, LibraryFile>  — 跨页持久
// currentScope: string | null
// currentFolderId: string | null
// searchText: string
// page: number
```

---

## 6. 需要修改/新建的文件

### 新建
| 文件 | 说明 | 行数 |
|------|------|------|
| `frontend/src/components/skill-editor/EnhancedFilePicker.tsx` | 主选择器 | ~280 |
| `frontend/src/components/skill-editor/FolderNav.tsx` | 只读目录导航 | ~100 |

### 修改
| 文件 | 变更 |
|------|------|
| `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx` | 替换 FileBindingPicker → EnhancedFilePicker；流式锁定；lastConfirmedFileIds + pendingNote；submitWithNote helper；binding_results 琥珀态 |
| `backend/app/api/v1/skill_studio.py` | file_ids 超限 400 拒绝（flag 控制）；`_validate_confirmed_vs_current` + 门禁 2（flag 控制）；`publish_version` 移到绑定后；返回 `binding_results` |
| `backend/app/core/config.py` | `studio_file_limit: bool = False`，`studio_file_role_gate: bool = False`，`studio_max_files: int = 8` |

### 不修改
- `UploadDialog.tsx` — 原样复用
- `FolderTree.tsx` — 不复用，新建 FolderNav
- `api.ts` — 现有 API 满足需求

### 已知限制
- `listLibraryFolders` 缺 `owner_user_id='default'` 共享逻辑 — 部分文件在左侧树无对应文件夹，可通过"全部文件"+ 搜索找到
- 前端无自动化测试栈（不在本次范围，手工回归兜底）

---

## 7. 实现分期

### Phase 1：完整选择器 + 后端增强
- [ ] 后端：file_ids 超限 400 拒绝 + 门禁 2 + publish 移位 + binding_results
- [ ] FolderNav + EnhancedFilePicker
- [ ] 集成到 ai-create：流式锁定 + lastConfirmedFileIds + pendingNote + submitWithNote + 琥珀态
- [ ] 后端自动化测试
- [ ] 前端埋点（pending note 触发次数）

### Phase 2：体验优化
- [ ] 处理中文件状态轮询
- [ ] 文件名 hover 全称
- [ ] 键盘导航

---

## 8. 验证计划

### 8.1 后端自动化（`backend/tests/unit/test_skill_studio_api.py`）

| 测试 | 预期 |
|------|------|
| `test_file_limit_rejected` | `STUDIO_FILE_LIMIT` 开 + 9 个 → 400 |
| `test_file_limit_at_boundary` | `STUDIO_FILE_LIMIT` 开 + 8 个 → 通过 |
| `test_file_limit_skipped_when_flag_off` | `STUDIO_FILE_LIMIT` 关 + 9 个 → 通过（旧行为） |
| `test_validate_match` | current == confirmed → None |
| `test_validate_added` | 多出 → 错误 |
| `test_validate_removed` | 少了 → 错误 |
| `test_validate_all_removed` | 空 vs 非空 → 错误 |
| `test_validate_both_empty` | 空 vs 空 → None |
| `test_gate1_blocks_first` | 未 confirm → 门禁 1 |
| `test_gate2_blocks_stale` | confirm 过期 → 门禁 2 |
| `test_gate2_off_by_flag` | flag 关 + 过期 → 通过 |
| `test_binding_results_ok` | 全 ok |
| `test_binding_results_partial` | reference 失败 → failed + reason |
| `test_publish_after_binding` | warnings 不含"无 KB 绑定" |
| `test_flag_dependency_rejects_invalid` | `ROLE_GATE=true + FILE_LIMIT=false` → 启动失败 |
| `test_flag_dependency_allows_valid` | `ROLE_GATE=true + FILE_LIMIT=true` → 启动正常 |

### 8.2 手工回归（前端）

**执行要求**：
- **Owner**：实现开发者 | **复核人**：项目负责人
- **时机**：Phase 1 完成后 + 每次涉及 picker/附件/门禁 PR
- **通过门槛**：全 PASS 才合并，FAIL 附 issue link
- **记录**：PR description 贴填写后的表格

| # | 场景 | 预期 |
|---|------|------|
| 1 | 浏览全部/系统/个人 + 切换文件夹 | 过滤正确，搜索清空 |
| 2 | 选 3 → 翻页 → 选 2 → 回来 | 5 个保持选中 |
| 3 | 外部 5 + 选 3 → (8/8) → 更多 disabled | 上限 |
| 4 | 满额 → 上传按钮 disabled | 不可绕过 |
| 5 | 取消 dialog → 再打开 | 全新状态 |
| 6 | 上传 → 第 1 页 + 清搜索 + 树刷新 | 可找到新文件 |
| 7 | 流式中 → 选择器/移除 disabled | 锁定 |
| 8 | 已有 AI 回复 + 未 confirm + 添加附件 → banner | "请确认" |
| 9 | 已 confirm + 增删附件 → banner | "请重新确认" |
| 10 | 增删后恢复到已确认集合 → banner 消失 | 自动清 |
| 11 | AI 重新 confirm 成功 → banner 消失 | 快照更新 |
| 12 | 有 pending note + 无输入 → 可发送 | submitWithNote |
| 13 | 有 pending note + 有输入 → 合并发送 | 一条消息 |
| 14 | 连续增删 3 次 → 1 条 note | 覆盖不累加 |
| 15 | AI 确认后 → 增删 → preview → 门禁 2 拦截 | 硬失效 |
| 16 | 删光附件 → create → 门禁 2 拦截 | 空集拦截 |
| 17 | pending 文件 → reference → 创建 | 琥珀态 |
| 18 | 全绑定成功 → 创建 | 绿色 |
| 19 | 未 confirm + 添加附件 + 删光 → banner 消失 | 清理 |
| 20 | 上次发送失败 → 再次发送 → 旧错误提示先清空 | setStreamError |
| 21 | 有 pending note → 发送失败（如网络断开）→ banner/note 仍保留 | note 不丢失 |

### 8.3 端到端
1. 选 2 文件 → AI 确认 → 创建 → binding_role 正确
2. CSV + PDF → data_source + reference → 建表 + KB 绑定
3. 确认后增删 → note → AI 重确认 → 创建成功
4. pending 文件 → reference 绑定失败 → 琥珀态
5. 确认后删光附件 → create 被拒
6. 发送 9 个 file_ids（flag 开）→ 后端 400

### 8.4 回滚矩阵

| 故障类型 | 操作 | 影响范围 |
|----------|------|---------|
| 门禁 2 误拦 | 配置 `STUDIO_FILE_ROLE_GATE=false` + 重启后端 | 仅门禁 2 跳过，超限不受影响 |
| 超限 400 命中旧标签页 | 配置 `STUDIO_FILE_LIMIT=false`（需同时关 `STUDIO_FILE_ROLE_GATE`）+ 重启后端 | 超限 + 门禁 2 均跳过 |
| 前端 picker/banner/note bug | revert 前端 PR | 回到旧 FileBindingPicker |
| binding_results 格式异常 | 回滚后端 PR | 字段新增，旧前端忽略 |
| publish_version 移位引发异常 | 回滚后端 publish 移位 | — |

### 8.5 上线观测

| 指标 | 采集 | 阈值 |
|------|------|------|
| 门禁 2 拒绝次数/会话 | 后端 WARNING 日志 | >20% 排查 |
| binding_results.failed 比例 | 后端日志 | >10% 排查 |
| file_ids 超限 400 次数 | 后端日志（仅 `STUDIO_FILE_LIMIT` 开启后） | 持续 >0 → 排查旧标签页，必要时关 flag |
| pending note 触发次数/会话 | **前端埋点（必做）** | 观察期无硬阈值 |
| 重确认后首次 create 成功率 | 后端日志 | <80% 排查 |
