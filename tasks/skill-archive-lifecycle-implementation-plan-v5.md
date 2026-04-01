# Skill 下线 / 删除生命周期实施计划 v5

> 状态：**已吸收最终评审意见，可作为开发稿**
> 创建时间：2026-03-28
> 修订时间：2026-03-28

---

## 0. 方案目标

把 Skill 生命周期收敛成一套可上线、可追溯、可回滚的工程实现，解决以下问题：

- 管理员或部门管理员可以下线权限范围内的 skill
- 已安装用户在 skill 下线后有明确、稳定、可解释的表现
- 已使用用户的历史对话、运行记录、eval 和版本信息不丢失
- 所有执行入口对 archived skill 的阻断语义一致
- 删除不再允许直接破坏带安装或带历史的 skill

本方案采用以下冻结策略：

- `archived` 是唯一可逆下线状态
- `DELETE` 仅允许删除“无依赖的干净 skill”
- skill 下线后，已安装用户仍可看到 skill，但不能运行
- skill 下线后，历史使用记录全部保留

---

## 1. 当前状态摘要

### 1.1 已存在的现状

- `skills.status` 已有 `draft / published / archived` 建模
- 前端 admin skill 列表已存在 archived 筛选与文案
- 部分查询路径已经用 `status='published'` 作为执行门禁
- `scheduled_task_service` 当前的 `config_error_reason` 是服务层计算值，不是 `scheduled_tasks` 表列
- `skill_market_listings` 的应用层 schema 与 service 已经识别 `archived`，不是从零新增值
- `users` 主表定义里没有 `is_department_head`，但启动期迁移会补 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`
- `delete_skill()` 仍是硬删除，会直接删除 installs、general_runs、market listings、versions、skills

### 1.2 当前问题

- archived 不是单一真相源，不同入口处理不一致
- skill 下线与 pinned session 生命周期被混在一起
- “部门管理员可管理本部门 skill”没有冻结到 skill 归属模型
- `is_department_head` 和 `users.department` 的运行时状态尚未被本方案显式验证
- 已安装用户当前大概率会在列表中直接消失，而不是看到“已下线”
- 删除没有前置保护，无法满足“已安装用户/已使用用户怎么办”

### 1.3 本期不做

- 自动定时下线
- 用户级细粒度可见性控制
- archived 状态下的管理员强制运行
- 强制删除带历史或带安装的 skill
- 新增 `deleted` 生命周期状态

---

## 2. 冻结决策

### 2.1 生命周期状态机

```text
draft -> published <-> archived
draft/archived --delete(clean only)--> physical delete
```

### 2.2 archive 语义

- `archived` 是唯一可逆下线方式
- archived 后普通用户不可浏览、不可执行、不可新建定时任务
- archived skill 对管理员、部门管理员可见，可恢复
- archive 不删除版本、运行记录、eval、KB 绑定、安装记录、历史消息

### 2.3 restore 语义

- restore 将 `skills.status` 从 `archived` 改回 `published`
- restore 不自动恢复 scheduled tasks
- restore 不自动重新上架 market listing
- restore 后已安装用户无需重新安装即可继续使用

### 2.4 delete 语义

- delete 仅允许删除“干净 skill”
- skill 必须处于 `draft` 或 `archived`
- `published` skill 必须先 archive 才能 delete
- 只要存在安装记录或历史使用记录，delete 一律返回 `409 SKILL_DELETE_BLOCKED`

### 2.5 已安装用户默认策略

- skill 下线后，安装关系保留
- “我的技能”继续展示该 skill
- 展示“已下线”标签
- 禁用运行入口
- 保留卸载入口

### 2.6 已使用用户默认策略

- 历史 chat 消息保留
- 历史 general_runs 保留
- eval、sandbox run、版本历史、KB 绑定保留
- pinned session 若已存在，则进入只读态；若不存在，则不再新建

---

## 3. 需求与验收

### 3.1 业务需求

| 场景 | 期望行为 |
|------|----------|
| 平台管理员下线任意 skill | 成功，普通用户不可再运行 |
| 部门管理员下线本部门 skill | 成功，跨部门 skill 拒绝 |
| 已安装用户查看我的技能 | skill 仍可见，显示已下线，不可运行 |
| 已使用用户查看历史会话/运行 | 历史内容仍可见，不丢失 |
| 下线带定时任务 skill | 任务自动暂停 |
| 恢复 skill | 安装用户可直接继续使用，任务不自动恢复 |
| 删除带历史/带安装 skill | 被拒绝，返回阻断原因 |

### 3.2 验收标准

以下条件全部满足才允许上线：

- archived skill 在 chat、pinned run、public run、general task、scheduler 中都不可执行
- 已安装用户不会“无提示消失”，而是明确看到“已下线”
- delete 无法删除任何带 install/run/pinned session/scheduled task 的 skill
- restore 后已安装用户无需重新安装即可恢复使用
- 后台可追溯 archived 的时间、操作者和原因

---

## 4. 数据模型变更

### 4.1 `skills` 表

新增列：

| 列名 | 类型 | 用途 |
|------|------|------|
| `department_id` | VARCHAR | skill 归属部门，供部门管理员权限判定 |
| `archived_at` | TIMESTAMPTZ | 下线时间 |
| `archived_by` | VARCHAR | 下线操作者 |
| `archived_reason` | TEXT | 下线原因 |

说明：

- `status='archived'` 表示 skill 已下线
- restore 时清空 `archived_at/by/reason`
- 不新增 `deleted` 状态

迁移 SQL：

```sql
ALTER TABLE skills ADD COLUMN IF NOT EXISTS department_id VARCHAR;
ALTER TABLE skills ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ;
ALTER TABLE skills ADD COLUMN IF NOT EXISTS archived_by VARCHAR;
ALTER TABLE skills ADD COLUMN IF NOT EXISTS archived_reason TEXT;
CREATE INDEX IF NOT EXISTS idx_skills_department_status
  ON skills(department_id, status);
```

### 4.2 backfill 规则

- 当前 owner 语义冻结为 `skills.updated_by`
- `skills.department_id` 的值域冻结为与 `users.department` 相同，并与 `departments.department_id` 对齐
- 优先按 `updated_by` 对应用户当前 `department` 回填 `skills.department_id`
- owner 无部门或无法确定时，回填为 `NULL`
- `department_id IS NULL` 视为全局/system skill，仅平台管理员可管理

### 4.3 关联对象语义冻结

- `skill_versions.is_published`：不因 archive 自动改写
- `skill_installs`：不因 archive 自动删除，也不自动改成 archived
- `skill_market_listings.status`：archive skill 时，`published -> archived`
- `scheduled_tasks`：archive skill 时自动暂停，保留任务记录
- `chat_sessions`：不批量归档，仅在 UI/执行层进入只读阻断
- `general_runs` / `skill_eval_*` / `sandbox_runs`：全部保留

---

## 5. 权限模型

### 5.1 角色规则

- 平台管理员：可 archive / restore / delete 任意 skill
- 部门管理员：仅可 archive / restore / delete 本部门 skill
- 普通成员 / viewer：无 lifecycle 管理权限

### 5.2 判定逻辑

统一封装 `can_manage_skill_lifecycle(current_user, skill)`：

1. `current_user.role == 'admin'` -> 允许
2. `current_user.is_department_head == true`
   且 `current_user.department == skill.department_id`
   且 `skill.department_id IS NOT NULL` -> 允许
3. 其他 -> 拒绝

实现前置核验：

- Step 1 必须先验证运行数据库中 `users.is_department_head` 是否存在
- Step 1 必须抽样验证 `users.department` 的值域是否与 `departments.department_id` 一致
- 若 `is_department_head` 列虽存在但无有效数据，则在开放部门管理员按钮前补管理员赋值入口

### 5.3 归属规则

- 新建或导入 skill 时，默认将创建者当前部门写入 `skills.department_id`
- 历史 skill 未归属部门时，不允许部门管理员管理

---

## 6. API 设计

### 6.1 新增 `GET /api/v1/skills/{skill_id}/lifecycle-impact`

用途：

- 下线确认弹窗
- 删除前置校验
- 详情页影响范围展示

返回结构：

```json
{
  "skill_id": "xxx",
  "status": "published",
  "active_install_count": 3,
  "archived_install_count": 1,
  "historical_run_count": 18,
  "pinned_session_count": 2,
  "scheduled_task_count": 1,
  "listing_count": 1,
  "can_archive": true,
  "can_restore": false,
  "can_delete": false,
  "delete_block_reasons": ["active_install_exists", "historical_run_exists"]
}
```

### 6.2 新增 `PATCH /api/v1/skills/{skill_id}/archive`

请求体：

```json
{ "reason": "管理员手动下线" }
```

行为：

1. 权限校验
2. skill 必须存在
3. skill 当前状态必须为 `published`
4. 更新 `skills.status='archived'`
5. 写入 `archived_at/by/reason`
6. 归档 market listing
7. 暂停关联 scheduled tasks
8. 返回最新 skill + impact summary

返回结构：

```json
{
  "skill": { "...": "..." },
  "impact": {
    "active_install_count": 3,
    "historical_run_count": 18,
    "pinned_session_count": 2,
    "scheduled_tasks_paused": 1,
    "market_listings_archived": 1
  }
}
```

### 6.3 新增 `PATCH /api/v1/skills/{skill_id}/restore`

行为：

1. 权限校验
2. skill 当前状态必须为 `archived`
3. 更新 `skills.status='published'`
4. 清空 `archived_at/by/reason`
5. 不自动恢复 scheduled tasks
6. 不自动恢复 market listing

### 6.4 保留并收紧 `DELETE /api/v1/skills/{skill_id}`

前置条件：

- status 必须为 `draft` 或 `archived`
- 无 install
- 无 general run / eval run / sandbox run
- 无 pinned session
- 无 scheduled task

服务层防御：

- `guarded delete` 负责前置校验并返回 409
- `delete_skill()` 本身再做一次防御性检查：若 `scheduled_tasks WHERE skill_id = ?` 仍有记录，则直接抛错，不执行物理删除

失败时返回：

```json
{
  "error": "SKILL_DELETE_BLOCKED",
  "delete_block_reasons": [
    "active_install_exists",
    "historical_run_exists"
  ],
  "impact": {
    "active_install_count": 3,
    "historical_run_count": 18
  }
}
```

### 6.5 读接口补充字段

以下接口补 lifecycle 字段：

- `GET /api/v1/skills`
- `GET /api/v1/skills/{skill_id}`
- admin skill 列表/详情数据模型
- my-skills install 列表模型

新增字段：

- `department_id`
- `archived_at`
- `archived_by`
- `archived_reason`
- `can_archive`
- `can_restore`
- `can_delete`
- `skill_status`
- `runnable`

---

## 7. 单一生命周期门禁

### 7.1 目标

不再允许各入口散落写 `status='published'` 或把 archived 混同为 not_published。  
所有运行入口统一走同一个 lifecycle gate。

### 7.2 新增统一服务

新增服务函数：

```python
get_skill_lifecycle_state(conn, skill_id, *, user_id, current_user) -> dict
compute_skill_lifecycle_impact(conn, skill_id) -> dict
can_delete_skill(conn, skill_id) -> dict
```

输出统一包含：

- `status`
- `can_run`
- `lifecycle_block_reason`
- `block_message`
- `can_archive`
- `can_restore`
- `can_delete`

额外冻结：

- 非 admin 的 `list_skills()` 默认排除 `status='archived'`
- my-skills 不走 `list_skills()` 兜底过滤，而是走 install 视图单独保留 archived install

关键实现细节：

```python
# scheduled_task_service._check_task_config()
if not skill:
    return "skill_missing"
if skill["status"] == "archived":
    return "skill_archived"
if skill["status"] != "published":
    return "skill_missing"
```

### 7.3 统一 block reason

新增固定值：

- `archived`

用户文案统一：

- `该技能已下线，请联系管理员`

禁止继续使用：

- `not_published` 表示 archived
- `未找到技能` 掩盖 archived

关键实现细节：

```python
# skill_run_service.resolve_public_run_target()
if skill["status"] == "archived":
    result["block_reason"] = "archived"
    result["block_message"] = "该技能已下线，请联系管理员"
    return result
if skill["status"] != "published":
    result["block_reason"] = "not_published"
    result["block_message"] = "该技能尚未发布"
    return result
```

---

## 8. 各入口行为矩阵

### 8.1 Chat `run_skill`

- archived skill 不执行
- 若用户指定 skill_name 命中 archived skill，返回 `archived` block reason
- 自动匹配路径也必须排除 archived skill

关键实现细节：

```python
# chat_tools.execute_run_skill()
# 显式 skill_name 路径需要两段式判断，不能只查 published
published = query_skill(status="published", ...)
if published:
    row = published
else:
    archived = query_skill(status="archived", ...)
    if archived:
        return {"error": "该技能已下线，请联系管理员", "block_reason": "archived"}
    return {"error": f"未找到匹配的技能（关键词: {skill_name or '自动'}）"}
```

说明：

- `execute_list_skills()` 继续只列出 published skills，不需要返回 archived
- 只有 `execute_run_skill()` 在用户显式指定 skill_name 但命中 archived skill 时，需要返回专属 archived 文案，而不是“未找到”

### 8.2 Pinned skill session

- 不批量归档 chat session
- `resolvePinnedSession(skillId)` 语义改为：
  - archived 且存在 active/idle pinned session -> 返回已有 session
  - archived 且不存在 pinned session -> 返回 `409 SKILL_ARCHIVED_NO_SESSION`
- 页面进入 archived skill 时保持历史可读，但不再创建新空会话

后端 API 冻结逻辑：

```python
# api_resolve_pinned_session()
target = resolve_public_run_target(...)
if target["skill"] is None:
    raise 404
if target.get("block_reason") == "archived":
    existing = find_active_or_idle_pinned_session(...)
    if existing:
        return existing
    raise HTTPException(409, "SKILL_ARCHIVED_NO_SESSION")
session = resolve_pinned_session(...)
return session
```

### 8.3 Public run / skill run page

- archived skill 页面可打开详情，但不可运行
- 普通用户显示“技能已下线”
- 管理侧可看到 archived 元信息与恢复入口
- 实现路径冻结到两个页面：
  - `frontend/src/app/skill-run/[skillId]/page.tsx`
  - `frontend/src/app/skills/[skillId]/run/page.tsx`
- 两个页面先调用 `getSkillRunConfig(skillId)`，若 `block_reason='archived'`，进入只读模式
- `ChatView` 新增 `readOnly` / `readOnlyNotice`，只复用消息区和 artifact 区，不渲染 `ChatInputArea`
- `readOnly` 优先级高于 `submitBlockedReason`
  - `readOnly=true` 时不渲染输入区
  - `submitBlockedReason` 仅用于“保留输入区但禁提交”的场景，不用于 archived skill

### 8.4 General task / 手动执行

- selectable skill 列表排除 archived
- 已绑定 archived skill 的旧任务显示计算型 `config_error_reason='skill_archived'`
- 手动 trigger archived skill task 被拒绝

### 8.5 Scheduled worker

- task 执行前检查 skill 生命周期
- 若 skill 已 archived：
  - 不发起 run
  - 任务保持暂停态
  - `_check_task_config()` 返回 `skill_archived`

### 8.6 Market / My Skills

- 市场列表默认排除 archived listing
- my-skills 保留 archived install，显示“已下线”，不可运行，可卸载
- restored skill 仅对“已有安装用户”自动恢复可运行
- 新用户若要重新安装，仍需 listing 也恢复为 `published`

---

## 9. 关联资源联动规则

### 9.1 install

- archive skill 时，不自动改 install.status
- install 关系继续保留，用于 restore 后直接恢复使用
- my-skills 查询不能再用 `s.status='published'` 硬过滤掉 archived skill
- `market_service.list_installs()` 的 SQL 明确改为：
  - 去掉 `AND s.status = 'published'`
  - 改由返回字段显式携带 `skill_status = s.status`
  - `runnable` 由服务层按 lifecycle gate 计算，不由 SQL 直接推断

### 9.2 market listing

- skill archive 时，将关联 listing 的 `status` 从 `published` 改为 `archived`
- 不改为 `draft`
- restore skill 时不自动恢复 listing，由管理员手动决定是否重新上架
- `market_service.install_skill()` 继续要求 `listing.status == 'published'` 且 `skill.status == 'published'`
- 因此 restore skill 后：
  - 已安装用户无需重装即可继续使用
  - 新用户若要安装，必须等管理员恢复 listing

### 9.3 scheduled task

- archive skill 时，批量暂停关联任务：
  - `is_active=false`
  - `next_run_at=NULL`
- restore skill 时不自动恢复任务
- 不新增 `scheduled_tasks.config_error_reason` 列
- `config_error_reason` 继续由 `scheduled_task_service` 动态计算，新增枚举值 `skill_archived`
- reviewer 列表页和详情页同步补 `skill_archived` 文案

### 9.4 pinned session

- 不批量归档 `chat_sessions`
- skill 生命周期与 chat session 生命周期分离
- 由执行层和 UI 层决定只读阻断

---

## 10. 后端实施步骤

### Step 1: Schema 迁移

文件：

- `backend/app/core/database_pg.py`

工作：

- 为 `skills` 新增 `department_id / archived_at / archived_by / archived_reason`
- 增加索引
- 校验运行数据库中 `users.is_department_head` 是否存在
- 抽样校验 `users.department` 与 `departments.department_id` 的值域是否一致
- 迁移后立即执行 `skills.department_id` backfill，不放到上线末尾

### Step 2: 生命周期服务收敛

文件：

- `backend/app/services/skill_service.py`
- 新增 `backend/app/services/skill_lifecycle_service.py`

工作：

- 实现 impact 统计
- 实现 archive / restore / can_delete
- 实现统一权限判断
- 收敛 delete 前置校验
- 在 `delete_skill()` 增加 defensive check：存在 scheduled_tasks 时直接失败

### Step 3: API 落地

文件：

- `backend/app/api/v1/skills.py`

工作：

- 新增 lifecycle-impact / archive / restore
- 收紧 delete
- list/detail 增加 lifecycle 字段

### Step 4: 统一执行门禁

文件：

- `backend/app/llm/chat_tools.py`
- `backend/app/services/skill_run_service.py`
- `backend/app/services/general_task_service.py`
- `backend/app/services/scheduled_task_service.py`
- `backend/app/scheduled_worker.py`

工作：

- 所有执行链统一识别 archived
- 统一返回 `lifecycle_block_reason='archived'`
- selectable skills 排除 archived
- `_check_task_config()` 新增 `skill_archived`
- `resolve_public_run_target()` 明确区分 `archived` 与 `not_published`
- `execute_run_skill()` 在显式 skill_name 路径下增加 archived 二次匹配，避免把 archived 吞成“未找到”
- `api_resolve_pinned_session()` 增加 archived gate，禁止为 archived skill 新建空 session
- 非 admin 的 `list_skills()` 默认排除 archived

### Step 5: install / market 查询修正

文件：

- `backend/app/services/market_service.py`
- reviewer/my-skills 对应 API 返回模型

工作：

- my-skills 保留 archived skill
- 输出 `skill_status` 与 `runnable`
- `list_installs()` 去掉 `s.status='published'` 硬过滤
- 市场列表默认排除 archived

---

## 11. 前端实施步骤

### Step 1: Admin Skills

文件：

- `frontend/src/app/(admin)/skills/page.tsx`
- skill detail 对应页面
- `frontend/src/lib/api.ts`

工作：

- 增加 archive / restore / delete API 调用
- skill 列表显示 lifecycle 按钮和状态
- 详情页显示 archived 横幅、影响统计、操作者、原因

### Step 2: 下线 / 删除确认弹窗

工作：

- archive 弹窗展示 impact summary
- delete 弹窗展示阻断原因
- delete 不可用时禁用 CTA

### Step 3: Reviewer / My Skills / Scheduled Tasks

文件：

- `frontend/src/app/my-skills/page.tsx`
- `frontend/src/app/(reviewer)/scheduled-tasks/page.tsx`
- `frontend/src/app/(reviewer)/scheduled-tasks/[taskId]/page.tsx`
- `frontend/src/app/skill-run/[skillId]/page.tsx`
- `frontend/src/app/skills/[skillId]/run/page.tsx`
- `frontend/src/components/chat/ChatView.tsx`

工作：

- my-skills 展示 archived skill，禁用运行，保留卸载
- scheduled task 将计算型 `skill_archived` 显示为“技能已下线”
- 两个 skill run 页面基于 `getSkillRunConfig().block_reason` 进入只读模式
- `ChatView` 在只读模式下隐藏 `ChatInputArea`，保留消息区、artifact 区和运行历史入口
- archived skill 不使用 `submitBlockedReason`，统一走 `readOnly` 模式

---

## 12. 测试矩阵

### 12.1 单元测试

覆盖：

- 平台管理员可管理全部 skill
- 部门管理员仅可管理本部门 skill
- 无部门 skill 不允许部门管理员管理
- `users.is_department_head` 缺失或无有效数据时，部门管理员能力默认关闭
- archive / restore 幂等
- delete clean skill 成功
- delete 非 clean skill 返回 `SKILL_DELETE_BLOCKED`
- delete 时若仍存在 scheduled_tasks，`delete_skill()` 防御性失败
- `_check_task_config()` 对 missing / archived / runtime_not_ready 分别返回正确枚举
- `resolve_public_run_target()` 对 draft 返回 `not_published`，对 archived 返回 `archived`
- chat / public run / pinned run / general task / scheduler 对 archived 统一阻断
- my-skills 能看到 archived install
- scheduled task 出现 `skill_archived`
- archived skill + 已有 pinned session -> API 返回已有 session
- archived skill + 无 pinned session -> `resolvePinnedSession` 返回 409

### 12.2 集成测试

覆盖：

- archive 一个已安装 skill 后，普通用户在 my-skills 仍可见但不可运行
- archive 一个带 pinned session 的 skill 后，历史消息可读但不可继续对话
- archive 一个无 pinned session 的 skill 后，访问 run 页不创建新 session
- archive 一个带 scheduled task 的 skill 后，任务自动暂停
- restore 后已安装用户无需重装即可恢复运行
- delete 带历史 run skill 被 409 拒绝

### 12.3 手工验收

步骤：

1. 创建 skill，发布，安装，运行一次
2. 创建 pinned session
3. 创建 scheduled task
4. archive skill
5. 验证：
   - chat 不可运行
   - my-skills 仍可见，显示已下线
   - pinned session 只读
   - scheduled task 已暂停
   - admin 详情页可见 archived 元信息
6. restore skill
7. 验证：
   - my-skills 可恢复运行
   - scheduled task 仍为暂停
8. 尝试 delete 该 archived skill
9. 验证：
   - 因存在 install / run / scheduled task，被 409 阻断
10. 新建一个干净 skill（无 install、无 run、无 pinned session、无 scheduled task）
11. 将其 archive 后执行 delete
12. 验证：
   - delete 成功

---

## 13. 上线与回滚

### 13.1 上线顺序

1. 先发 DB migration
2. 立即执行并校验 `skills.department_id` backfill
3. 发后端统一 lifecycle gate
4. 发 admin 页面
5. 发 my-skills / scheduled task / pinned UI

### 13.2 发布期校验

- 抽样检查 `users.is_department_head` 是否存在且有有效数据
- 抽样检查 `users.department` 与 `departments.department_id` 是否同域
- 抽样检查历史 skill 的 `department_id` 回填结果
- 抽样检查 archived skill 是否仍被 my-skills 返回
- 抽样检查 delete 是否已被前置阻断

### 13.3 回滚策略

- 若前端异常：可先回滚前端，后端字段兼容
- 若后端 gate 异常：临时回滚代码，但不回滚新增列
- 已 archive 的 skill 数据不回滚清理，只允许通过 restore 业务恢复

---

## 14. 已知风险

### R1. 部门管理员所需运行时数据可能不完整

风险：

- `users.is_department_head` 可能尚未迁移到运行库，或全部为 false
- `users.department` 与 `departments.department_id` 可能值域不一致
- 历史 skill 可能缺少稳定 owner 或 owner 已变更部门

影响：

- 部门管理员功能可能全部失效，或权限匹配失败
- 部分 skill 会被回填为 `department_id=NULL`，只能由平台管理员管理

缓解：

- backfill 后输出清单
- 对 `department_id=NULL` 的 skill 允许后续人工修正
- 发布前先做运行时抽样核验，不通过则不开放部门管理员入口

### R2. pinned session 只读态需要前后端同时改

风险：

- 仅改后端 gate 而不改前端 UI，用户可能看到空白错误

缓解：

- pinned session 只读态必须和统一 block reason 一起交付

### R3. my-skills 查询改动可能影响现有“已安装”统计

风险：

- 现有页面默认把 `s.status='published'` 作为安装列表过滤条件

缓解：

- 新增 `skill_status` 字段，前端显式区分“安装状态”和“skill 生命周期状态”

### R4. 旧 scheduled task 的异常状态展示需要与现有 `config_error_reason` 对齐

风险：

- 新增 `skill_archived` 后，旧页面可能没有对应文案
- 若实现者误以为要加表列，容易平白扩大 schema 改动范围

缓解：

- 后端和 reviewer 详情页/列表页同一批次交付

### R5. delete 前置校验范围扩大会暴露历史脏数据

风险：

- 某些旧 skill 可能存在孤儿 install、孤儿 pinned session、孤儿 listing

缓解：

- delete 阻断优先保证安全
- 脏数据后续通过专项修复，不在 delete 时自动清洗

---

## 15. 待确认点

以下问题不阻断本方案进入开发，但需要在开发前或联调前冻结：

### Q1. `department_id` 回填来源是否接受按 owner 当前 department 处理

当前默认：

- 用 owner 当前 department 回填
- 无法判断则置 `NULL`

若产品认为历史归属必须精确溯源，需要补人工校验步骤。

### Q2. archived skill 是否允许管理员在详情页点击“测试运行”

本方案默认：

- 不允许
- 管理员若需验证，先 restore 再运行

### Q3. archived skill 在普通用户侧是否允许查看详情页

本方案默认：

- 不从列表暴露 archived
- 已安装用户在 my-skills 可看到该 skill 卡片
- 是否允许继续打开详情页可由前端在 Phase 2 明确

### Q4. `skill_market_listings.status='archived'` 是否需要在市场后台单独区分来源

本方案默认：

- 不新增额外状态；应用层沿用现有 archived listing 语义
- 由 skill 详情页和 listing 状态共同表达“因 skill 生命周期下线”

若后续运营需要区分“手工下架”与“skill 被归档”，可新增 listing 级原因字段。

---

## 16. 推荐实施顺序

按以下顺序开发，最小化返工：

1. 先做 `skills` schema + 权限模型 + impact 统计
2. 再做 archive / restore / guarded delete API
3. 再统一所有执行门禁
4. 再修正 my-skills / market / scheduled task 查询
5. 最后补 admin UI、pinned session 只读态和手工验收

该顺序保证“后端契约先冻结，前端只消费稳定语义”，避免多入口反复返工。
