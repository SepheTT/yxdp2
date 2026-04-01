# Skill 下线/归档生命周期 Plan

## 背景

当前 skill 只有 `draft` 和 `published` 两种状态，缺少"下线"能力。管理员无法在不删除数据的前提下让一个 skill 停止对用户可见和可执行。唯一选项是硬删除（`DELETE /api/v1/skills/{skill_id}`），会丢失所有版本历史、eval 数据和 KB 绑定。

## 目标

为 skill 增加 `archived` 状态，实现**可逆的软下线**：
- 下线后普通用户不可见、不可执行
- Admin 在管理后台仍可查看和恢复
- 历史数据（对话记录、运行结果）不受影响
- 关联资源（pinned session、定时任务）优雅处理

## 状态机

```
draft ──publish──▶ published ──archive──▶ archived
                   published ◀──restore──  archived
```

## 影响面分析

| 入口 | 当前行为 | archived 后预期 |
|------|----------|----------------|
| Chat `list_review_skills` | 查 `status=published` | 天然排除 archived，无需改动 |
| Chat `run_skill` | 按 skill_name 查找 published skill | 查不到 archived skill，返回"技能已下线" |
| Skill 管理列表（admin） | 查全部 skill | 显示 archived skill，标记"已下线"标签 |
| Skill 详情页 | 正常展示 | archived 时显示"已下线"横幅，禁用执行按钮 |
| Pinned skill session | 进入即可执行 | 检测 skill 已下线，显示提示而非报错 |
| 已安装列表（skill_installs） | 显示已安装 skill | 标记"已下线"或隐藏 |
| 定时任务（scheduled_tasks） | 按 cron 触发执行 | 下线时自动暂停关联任务 |
| 历史对话/运行结果 | 展示 tool_call 结果 | 不受影响，结果是快照 |
| Skill 市场（market listings） | 展示上架 skill | 下线时自动取消上架 |

## 实现步骤

### Phase 1: 后端 — archived 状态支持

#### 1.1 新增 archive/restore API

```
PATCH /api/v1/skills/{skill_id}/archive    → status = 'archived'
PATCH /api/v1/skills/{skill_id}/restore    → status = 'published'
```

- 权限：`require_role("admin")`
- archive 时返回影响统计：`{ pinned_sessions_closed: N, scheduled_tasks_paused: N, installs_count: N }`

#### 1.2 archive 联动清理

在 `skill_service.py` 中新增 `archive_skill(conn, skill_id)` 函数：

1. `UPDATE skills SET status = 'archived'`
2. 关闭所有 pinned sessions：
   ```sql
   UPDATE chat_sessions SET status = 'archived'
   WHERE pinned_skill_id = %s AND session_type = 'pinned_skill'
   ```
3. 暂停关联定时任务：
   ```sql
   UPDATE scheduled_tasks SET enabled = false
   WHERE skill_id = %s AND enabled = true
   ```
4. 取消市场上架：
   ```sql
   UPDATE skill_market_listings SET status = 'draft'
   WHERE skill_id = %s AND status = 'published'
   ```

#### 1.3 restore 联动

`restore_skill(conn, skill_id)` 函数：

1. `UPDATE skills SET status = 'published'`
2. 不自动恢复 pinned sessions / scheduled_tasks（用户手动重新钉/启用）
3. 不自动重新上架市场（admin 手动决定）

#### 1.4 run_skill 优雅降级

在 `execute_run_skill`（`chat_tools.py`）中，skill 查找失败时区分原因：
- skill 不存在 → "未找到该技能"
- skill 状态为 archived → "该技能已下线，请联系管理员"

### Phase 2: 前端 — admin 管理入口

#### 2.1 Skill 列表页

- 增加状态筛选器：全部 / 已发布 / 草稿 / 已下线
- Archived skill 行显示灰色 + "已下线"标签
- 行操作按钮：已发布 → 显示"下线"；已下线 → 显示"恢复上线"

#### 2.2 下线确认弹窗

点击"下线"按钮后弹出确认框，展示影响：
```
确认下线【pptx-generator2】？

影响范围：
• 3 个用户已安装此技能
• 1 个钉住的快捷对话将被关闭
• 0 个定时任务将被暂停

下线后用户将无法使用此技能，但历史记录不受影响。
可随时恢复上线。
```

#### 2.3 Skill 详情页

- Archived 状态时顶部显示黄色横幅："此技能已下线，普通用户不可见"
- 执行/测试按钮禁用（或保留给 admin 测试用）
- 显示"恢复上线"按钮

#### 2.4 Pinned skill 入口

已下线 skill 的 pinned session 进入时：
- 显示提示卡片："该技能已下线" + 联系管理员
- 不显示输入框
- 保留历史消息可查看

### Phase 3: 前端 — 用户侧感知（可选，后续迭代）

- 已安装列表中 archived skill 显示"已下线"灰色标签
- Chat 中 LLM 回复"该技能已下线"时，前端可渲染为特殊提示卡片而非纯文本

## 不做的事

- 不做定时自动下线（如到期下线）
- 不做按用户/角色粒度的 skill 可见性控制（属于多租户范畴）
- 不修改硬删除逻辑（保持现有 `DELETE` API 不变，作为终极操作）

## 工作量估算

| 阶段 | 范围 | 改动文件 |
|------|------|----------|
| Phase 1 | 后端 API + 联动逻辑 | `skill_service.py`, `skills.py`, `chat_tools.py` |
| Phase 2 | 前端 admin 管理页 | skill 列表页, skill 详情页, 确认弹窗组件 |
| Phase 3 | 前端用户侧 | pinned skill 页, 已安装列表 |

Phase 1 + Phase 2 为最小可行方案。
