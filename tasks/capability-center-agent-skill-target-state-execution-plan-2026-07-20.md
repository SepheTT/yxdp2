# 能力中心、Agent/Skill 与 Sidebar 目标态一口气执行计划

- **状态：** READY FOR ONE-PASS EXECUTION（待批准执行；生产代码尚未修改）
- **计划日期：** 2026-07-20
- **实施工作树：** `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-artifact-file-validation`
- **实施分支/锚点：** `codex/chat-sidebar-entry@ab066f62`
- **架构基线：** `main@4930a4dd`（Phase 2 Agent Catalog）+ `46588cda` + `02703248` + `ab066f62`
- **执行方式：** 一个目标态、一个连续实施工作流；允许按依赖拆成多个提交，但不得只交付 Sidebar、空 Agent 目录或长期过渡态
- **视觉前置：** 无 Figma 依赖；复用当前 Design Tokens、`components/ui` 和现有页面模板

---

## 0. 计划权威与执行规则

### 0.1 本计划解决的唯一问题

当前产品把 `/agents` 提升为普通用户唯一能力入口，但真实数据和运行资产仍以 Skill 为中心：当前本地库有大量可见、可安装、可共享、可运行并能产出 Artifact 的 Skills，而 Agent Catalog 只接收显式启用 Product Profile 且通过额外门禁的子集。结果是底层能力没有消失，用户入口却把它们隐藏了。

本计划把产品目标冻结为：

> Skill 是唯一执行资产；Agent 是 Skill 的可选产品化展示形态；Agent 与普通 Skill 都是用户一等可见、可启动的能力；“我的能力”恢复为能力总入口，能力广场负责获得能力，管理中心只负责治理；两种展示形态继续复用同一 Skill Runtime、Run/Session 和 Artifact 链路。

### 0.2 一口气执行的含义

- 本文不存在 `TBD`、产品二选一或实施中再确认的产品决策。
- 执行者必须按 §13 的依赖顺序连续完成文档契约、后端只读投影、前端能力中心、Sidebar、搜索/首页/管理中心、兼容处理和全部验收。
- 可以设置内部测试门禁和多个提交，但不得把任何一个内部阶段当作可长期上线的完成态。
- 不得在只完成 Sidebar 或只完成 `/my-skills` 样式后停止。
- 不得以“Agent 数量为 0”为理由自动补 Profile、批量启用 Agent 或伪造产品文案。
- 只有真实技术阻塞、权限越界风险或现有代码事实与本文硬约束直接冲突时才允许停止；普通实现困难不是停止条件。

### 0.3 与现有文档的关系

下列底层 Canonical 决策继续有效：

- `agent_key = skill_id`；
- 不新增 `agents`、`agent_versions`、`agent_skills`；
- Agent 完全复用 Skill 生命周期；
- Product Profile 只拥有人工编写的业务展示文案；
- `resolve_runtime_policy` 仍是版本和运行关系的唯一解析路径；
- 不新增通用 Run/Artifact 主表；
- 现有 Skill Chat/Run/Case/Workspace 和 Artifact 语义不得降级；
- 后端权限始终是安全边界，前端 Registry 不能替代鉴权。

本计划批准后，实施第一个提交必须同步修订下列已过时的产品表面结论，使 Canonical 文档与本文一致：

1. `docs/architecture/architecture-decisions.md`
   - D-05：AgentExposureContract 继续决定“产品级 Agent 详情与可启动状态”，但不得决定底层 Skill 是否从统一能力中心消失；
   - D-06：冻结“我的能力”的真实授权来源为 owner、当前用户 active install、system distribution 和 shared distribution；active install 只给安装者本人授权，`shared` 继续表示对所有已认证用户共享，不扩展 Department Agent；
   - D-07：`resolve_runtime_policy` 继续是唯一版本解析路径，并新增 `shared_distribution` 关系；关系优先级为 `admin/owner > user_install > system_distribution > shared_distribution > install_required`；
   - D-11：`feature_agent_catalog_v1` 不再切换 Sidebar 的能力总入口；
   - D-13：Agent 试点门禁继续约束 Agent 激活，不再约束普通 Skill 的用户可见与可运行。
2. `docs/architecture/ui-ux-capability-preservation-plan.md`
   - 取代 §0、§3.1、§4.1、§7.2、§10、§13 Phase 2、§15 `/my-skills`/`/agents`/`/writing` 路由归属和 §17 中“普通用户只称智能体”的结论；
   - 删除“AI 写作保留为固定快捷工具”的结论；
   - 将五入口中的“智能体”改为可展开的“能力”。
3. `docs/architecture/frontend-refactor-plan.md`
   - 将普通用户“只看智能体”的目标改为“看能力；能力具有 Agent/Skill 两种展示形态”；
   - `/my-skills` 成为统一能力中心，`/agents` 成为兼容/筛选入口。
4. `tasks/v2-phase2-ppi-agent-catalog-implementation-plan.md` 与 `tasks/v2-agent-rollout-runbook.md`
   - 保留 Catalog/Detail、Profile、Exposure 和回滚工程资产；
   - 明确 Phase 2 列表页被统一能力中心吸收，Agent 激活门禁只影响 Agent 产品形态，不影响普通 Skill。

除上述 D-05、D-06、D-07、D-11、D-13 的明确修订外，D-01—D-04、D-08—D-10、D-12 继续有效。本文不覆盖项目最高优先级开发指南和 Evidence-constrained Runtime 约束。

---

## 1. 当前代码事实与根因

### 1.1 已确认事实

- 3000 端口当前由本计划工作树的 `frontend` 提供。
- `/my-skills` 当前调用 `listSkills({ include_run_summary: true })` 和 `listMyInstalls()`，再在浏览器中派生“我创建的、已安装、系统、共享”四类。
- `/agents` 只从 `skills.agent_product_profile_json` 非空且 `agent_enabled=true` 的 Skill 中选候选，再逐项调用 Agent Exposure。
- Agent 目录项的 `agent_key` 就是 `skill_id`。
- Agent 详情页和 `/my-skills` 都调用 `getSkillPrimaryRunHref()`，最终进入同一 `/skills/{skillId}/chat|run|case`。
- Artifact 由 Run/Session 产生并保存；Agent 没有独立 Artifact 存储。
- 当前 Sidebar 通过 `agent_catalog_v1` 在 `/agents` 和 `/my-skills` 之间二选一；Flag 开启后会把已有 Skills 从主导航降级成隐藏入口。
- 当前 `NavCollapsible` 已支持二级菜单，但 active state 只依据 pathname，不能正确区分同一路由的 query view。
- 当前 Runtime Policy 只有 `admin`、`owner`、`user_install`、`system_distribution` 等可运行关系；非 owner、未安装的 `shared` Skill 最终得到 `install_required`，与“共享给我的能力可直接使用”的目标定义冲突。
- 当前 Skill visibility 允许 Member 读取 `shared/system`，但 active install 不是 read visibility 的授权来源；因此用户安装了可安装能力后，仍可能无法通过普通 Skill 列表读到它。
- Product Capability Registry、Route Ledger、后端权限映射、Feature Flag 失败策略、Agent Product Profile、Exposure Diagnostics、Agent Detail、移动导航和 E2E 基础已经存在，应复用而不是回滚。

### 1.2 根因

根因不是缺一个 Sidebar 菜单，而是把两个不同层级的概念放成了竞争关系：

```text
Skill = 执行资产、版本、运行契约、安装/共享/创建对象
Agent = Skill 的可选产品展示资料和更严格的曝光状态
```

当前产品却表达成：

```text
Agent = 用户唯一能力
Skill = 被隐藏的旧技术对象
```

因此本次改造必须同时修复数据投影、页面主归属、路由兼容和导航，不接受只补菜单的表面修复。

---

## 2. 冻结的产品定义

### 2.1 “能力”

“能力”是普通用户的总称，底层 canonical object 始终是 Skill。一个能力只对应一个 `skill_id`，在统一列表中按 `skill_id` 去重。

### 2.2 “智能体”

智能体是满足以下展示条件的 Skill：

1. `agent_product_profile_json` 存在；
2. `agent_enabled=true`；
3. Product Profile 通过既有 validator；
4. 当前用户通过 owner、本人 active install、system 或 shared 分发授权能看到该 Skill。

Agent 展示使用人工编写的 Product Profile；输入、输出、文件类型、Entry Shell 和运行状态继续来自解析后的 Skill Version/Launch Contract。

Agent 的 `can_launch` 仍由统一 Exposure/Runtime Policy 决定；本计划只为既有 Resolver 补齐 active install 读取授权与 `shared_distribution` 关系，不在 Agent 层复制授权逻辑。Agent 暂不可运行时可在有权能力列表中显示明确不可用状态，但不得伪装成可启动，也不得因此让同一 Skill 从“我的能力”中无声消失。

### 2.3 “技能（Skill）”

普通 Skill 是未启用有效 Agent Product Profile 的能力。它仍然可以：

- 由用户创建；
- 从能力广场安装；
- 被其他用户共享；
- 由系统分发；
- 直接运行；
- 产生报告、文件和其他 Artifacts。

普通 Skill 的展示名称、说明、标签、输入和输出只能来自现有可信字段和 Launch Contract；缺失时显示“暂无说明”，不得由 LLM、字符串拼接或 Agent Profile 模板自动编造。

“我的能力”中的直接使用规则冻结为：

- owner 自己创建且处于 active Published、非 archived、非 drift 的 Skill 可直接使用；Draft、未发布、已归档和 drift/replaced 对象只在 Studio/治理页面管理，不伪装成普通用户可用能力；
- 当前用户的 active install 是只授予安装者本人的显式 entitlement，并继续尊重安装版本 pin；它可以让安装者读取和运行对应的 active Published Skill，不能把权限扩散给其他用户；
- `system` Skill 按既有 system distribution 直接使用；
- `shared` Skill 对 Member/Admin 按新的 `shared_distribution` 关系直接使用，不再要求先安装；Viewer 仍然只能浏览，不能启动；
- 安装、共享、系统分发只是同一 Skill 的授权关系，不复制 Skill，不创建独立 Agent，也不产生第二套版本或 Artifact。

### 2.4 两种展示形态的关系

- `presentation=agent` 与 `presentation=skill` 在同一列表中互斥，避免重复卡片；
- Agent 的底层仍是 Skill，不建立第二份资产；
- 同一能力在不同关系筛选中可以重叠，例如既“已安装”又“全院可用”；
- “全部”列表按 `skill_id` 只显示一次；
- Product Profile 被禁用或失效后，该能力回到普通 Skill 展示，不影响 Skill 本身的创建、安装、权限、运行和历史 Artifact。
- Agent 与 Skill 使用同一组授权关系：owner、当前用户 active install、system distribution、shared distribution；Agent Profile 不能扩大或缩小底层授权。

### 2.5 “能力广场”

`/market` 继续是发现、安装和获取能力的 canonical owner。它不是 Agent 专属市场，不重命名为“智能体商店”。Listing/安装/激活语义保持现有边界。

### 2.6 “管理中心”

管理中心只放治理和配置：人员权限、Skill 创作发布、Product Profile、Exposure Diagnostics、知识规则、平台集成、运行审计。普通用户浏览和运行 Agent/Skill 不进入管理中心。

---

## 3. 最终信息架构

### 3.1 标准桌面 Sidebar

```text
导航
├─ 首页
├─ 能力
│  ├─ 我的能力（Member/Admin）/ 可用能力（Viewer）
│  ├─ 智能体
│  ├─ 技能
│  ├─ 能力广场（Member/Admin；skill_market=true）
│  └─ 创建能力（Member/Admin；skill_studio=true）
├─ 对话（chat=true）
├─ 任务
└─ 知识

管理（Admin only）
└─ 管理中心
   ├─ 管理首页
   ├─ 人员与权限
   ├─ 能力治理与发布
   ├─ 知识与规则
   ├─ 平台与集成
   └─ 运维与审计
```

固定规则：

- “能力”和“管理中心”使用现有可折叠二级菜单；桌面收起态使用现有 Dropdown。
- Member 的“创建能力”进入 `/skill-studio/ai-create?returnTo=/my-skills`；Admin 进入 `/skill-studio`。
- 管理域快捷入口分别指向现有 canonical owner：`/platform-config`、`/users`、`/skills`、`/kb`、`/admin-settings`、`/audits`；完整功能仍在管理中心目录内，不把几十个管理页重新铺回 Sidebar。
- `chat_first` 保持现有 Chat Shell，不渲染标准导航。
- Sidebar 不再读取 `agent_catalog_v1` 来决定能力总入口。

### 3.2 移动端

```text
首页 | 能力 | 任务 | 知识
```

- “能力”固定进入 `/my-skills`；Agent/Skill/关系筛选在页内完成。
- “新建对话”继续由 Header 明确动作承担。
- Admin 从个人菜单进入管理中心，不把管理二级菜单塞进底部导航。

### 3.3 首页

首页继续保持一个欢迎/主行动区、紧凑常用入口和最近任务，不创建新的卡片墙，也不在本计划中伪造 WorkContext/Artifact 聚合。

目标动作固定为：

```text
直接说需求 | 选择能力 | 查看任务
```

常用入口至少包含：

- 我的能力；
- 能力广场（按 Flag/权限）；
- 创建能力（按 Flag/权限）；
- 任务；
- 知识；
- Admin 的管理中心。

首页不得再把“选择智能体”写成唯一能力路径。

---

## 4. 最终路由归属与兼容策略

| 路由 | 目标归属 | 最终处理 |
|---|---|---|
| `/my-skills` | 统一能力中心 | canonical；默认 `presentation=all&relation=all` |
| `/my-skills?presentation=agent` | 智能体筛选视图 | Sidebar 二级入口；只显示有效启用 Agent Profile 的能力 |
| `/my-skills?presentation=skill` | 普通 Skill 筛选视图 | Sidebar 二级入口；显示未启用有效 Agent Profile 的能力 |
| `/my-skills?relation=created|installed|system|shared` | 关系筛选视图 | 页内筛选；关系非互斥，结果按 `skill_id` 去重；`shared` 对 Member/Admin 是可直接运行的共享分发，不是待安装市场项 |
| `/agents` | 旧 Agent 列表兼容入口 | 服务端重定向到 `/my-skills?presentation=agent`；不再维护第二套列表状态 |
| `/agents/[skillId]` | Agent 丰富详情 | 保留；仅对通过现有 Agent Detail/Exposure 契约的能力开放 |
| `/market` | 能力广场 | 保留现有 Listing/安装流程 |
| `/skill-studio/ai-create` | Member 创建能力 | 保留；普通产品文案统一为“创建能力”，不声称创建独立 Agent |
| `/skill-studio` | Admin/维护者专业创作中心 | 保留 Skill/Workflow/Prompt/发布能力 |
| `/skills/[skillId]/chat|run|case|workspace` | 能力运行 | 全部保留；Agent/Skill 主操作继续复用 |
| `/skill-runs` 与详情 | 任务/结果/Artifact 回看 | 保留现有真实 DTO、状态和详情 URL |
| `/writing` | 已移除的专用 AI 写作入口 | 页面改为兼容重定向 `/my-skills?presentation=skill&q=写作`；Registry 不再导航/搜索展示 |
| `/platform-config` | 管理中心首页 | 页面标题和 Registry label 统一为“管理中心” |

兼容规则：

- 不删除 `/agents/[skillId]`、Skill 运行路由、历史 Run URL 或 Artifact URL。
- `/agents` 重定向保留原 query 中可映射的 `q/category/filter`；无法映射的参数丢弃并记录在测试中，不制造新语义。
- `/agents` Redirect 不依赖 `agent_catalog_v1`；该 Flag 继续保护 Agent Detail/API，不再控制用户是否能看见普通 Skills。
- `/writing` 不再是功能入口；兼容 Redirect 只保护旧书签，不恢复专用 AI 写作产品。

---

## 5. 统一能力库只读契约

### 5.1 为什么需要后端只读投影

目标态不能继续由浏览器分别加载所有 Skills、所有 installs 和独立 Agent Catalog 后自行拼接。该做法在当前数百个 Skill 下缺少服务端分页，关系口径与 Agent Exposure 也可能分叉。

新增的是只读聚合契约，不是新领域实体、表或生命周期：

```text
GET /api/v1/capability-library
```

禁止新增 `capabilities`、`agents` 或通用 Artifact 表。

### 5.2 Query

```text
presentation = all | agent | skill        默认 all
relation     = all | created | installed | system | shared   默认 all
q            = string | null
category     = string | null
page         = integer >= 1               默认 1
page_size    = 1..48                      默认 24
```

未知枚举返回 422；不得静默回退 `all`。

### 5.3 Response

```json
{
  "items": [
    {
      "skill_id": "...",
      "presentation": "agent | skill",
      "display": {
        "name": "...",
        "description": "... | null",
        "category": "... | null",
        "tags": []
      },
      "relations": {
        "created_by_me": true,
        "installed": false,
        "system": false,
        "shared": true
      },
      "install": {
        "install_id": "... | null",
        "installed_at": "... | null"
      },
      "availability": {
        "can_browse": true,
        "can_launch": true,
        "reason": "... | null"
      },
      "lifecycle": {
        "status": "published",
        "can_edit": true,
        "can_share": true,
        "can_archive": true,
        "can_delete": true,
        "can_uninstall": false
      },
      "launch_contract": {},
      "entry_shell_policy": "... | null",
      "preferred_entry_shell": "... | null",
      "output_object_types": [],
      "agent_detail_available": true
    }
  ],
  "facets": {
    "all": 0,
    "agent": 0,
    "skill": 0,
    "created": 0,
    "installed": 0,
    "system": 0,
    "shared": 0
  },
  "page": 1,
  "page_size": 24,
  "total": 0
}
```

### 5.4 服务端计算规则

- 从现有 `skills`、`skill_versions`、`skill_installs`、Listing 摘要和 Runtime Policy 读取；不写数据。
- Member 候选集是 owner、当前用户 active install、system、shared 四类授权来源的并集；Viewer 候选集仍只有可浏览的 `system/shared`；Admin 管理全集不由本接口替代。
- 当前用户 active install 是该用户读取对应 Skill 的显式 entitlement；查询必须把 install owner 约束在当前 `user_id`，不得把一个用户的 install 变成他人的 read visibility，也不得跳过 active Published、archived、drift 或 hidden-substrate 门禁。
- `shared` 对 Member/Admin 解析为 `shared_distribution` 并可直接运行；Viewer 对同一项仍为 browse-only。未共享、未 system、非 owner 且无当前用户 active install 的对象仍为 `install_required`，只出现在能力广场，不进入“我的能力”。
- 普通可用能力只包含 active Published、非 archived、非 drift/replaced、非隐藏 substrate；Draft/未发布对象由 owner 在 Studio/治理页管理，不进入本接口默认列表。
- 关系是非互斥布尔值；`all` 结果按 `skill_id` 去重。
- Facet 在同一用户权限边界和同一搜索/分类条件下计算，计数为唯一 Skill 数量。
- Agent 展示文案来自有效启用 Product Profile；Skill 展示回退依次为现有 Skill 名称、已发布 clinical intent/明确 Listing 说明、现有标签和 Launch Contract；不得生成文案。
- `can_launch` 只能使用扩展后的现有 Runtime Resolver/Run Summary；解析优先级固定为 `admin/owner > user_install > system_distribution > shared_distribution > install_required`，Viewer 永远为 false。
- Agent 的可用原因复用稳定 Exposure reason；Skill 使用现有 run block reason 的稳定产品映射。
- Agent Profile 有效但 Runtime 暂不可用时仍可在有权能力中心显示不可用状态；`agent_detail_available` 只有在现有 Agent Detail 契约允许时为 true。
- 列表、关系、版本、安装和运行摘要必须批量查询；禁止对每个返回卡片执行独立数据库往返。若复用当前 `evaluate_agent_exposure()` 会形成 N+1，先提取 batch projection，再接入该接口。
- 响应不得向普通用户泄漏 Skill Code、Prompt、DSL、Runtime Adapter、Tool Authority、Agent Policy、内部路径或完整排除诊断。

### 5.5 权限

| 用户 | 列表 | 启动 | 安装 | 创建 | 管理动作 |
|---|---|---|---|---|---|
| Viewer | 仅有权浏览的 Agent/Skill | 否 | 否 | 否 | 否 |
| Member | owner、本人 active install、system、shared 的 active Published Agent/Skill | owner/install/system/shared distribution 按 Runtime Policy 直接启动 | 按 Marketplace 权限 | 按 Studio Flag/现有权限 | 仅 owner/install 允许动作 |
| Department Head | 同 Member | 同 Member；职责不扩大 Agent/Skill 权限 | 同 Member | 同 Member | 仅现有职责/owner 动作 |
| Clinical Reviewer | 继承底层账号角色 | 不增加额外启动权 | 不增加 | 不增加 | 仅现有临床职责面 |
| Admin | 能力中心显示全部符合普通可用门禁的对象；治理页保留完整管理全集 | 按非权限 Eligibility；shared 直接启动 | 现有 Admin 行为 | 是 | 是 |
| Chat-first | 不使用标准能力中心 | 仅现有 Chat 路径 | 否 | 否 | 否 |

---

## 6. 能力中心页面规格

### 6.1 页面结构

```text
我的能力 / 可用能力
├─ 摘要：全部、智能体、技能、我创建的、已安装
├─ 展示类型：全部 | 智能体 | 技能
├─ 关系筛选：全部 | 我创建的 | 已安装 | 全院可用 | 已共享
├─ 搜索与分类
└─ 能力卡片列表 + 服务端分页
```

- `presentation`、`relation`、`q`、`category`、`page` 全部写入 URL；刷新、分享链接和返回页面保持状态。
- “展示类型”和“关系”是两个独立维度，不再把来源 Tabs 当成唯一结构。
- 切换筛选重置 `page=1`；清空筛选回到 `/my-skills`。
- 页面 loading、empty、filtered_empty、error、permission_denied 互斥。
- Agent 为 0 时，Agent 筛选显示真实空状态和“查看全部能力/创建能力”；默认“全部”与“技能”仍显示现有 Skills。
- 返回列表时保留 query、页码和滚动位置；编辑/运行 ReturnTo 使用完整当前 URL。

### 6.2 统一卡片

所有卡片固定包含：

- `智能体` 或 `技能` 类型徽标；
- 展示名称与说明；
- 关系徽标（我创建的、已安装、全院可用、已共享，可多选）；
- 使用方式、需要的输入、主要产出；
- 可用状态；
- 主操作“开始使用”或真实不可用说明；
- 与身份匹配的次操作：查看 Agent 详情、编辑、分享、归档、删除、卸载。

差异只存在于展示资料：

- Agent 使用 Product Profile 的名称、简介、场景、分类、标签；
- Skill 使用现有 Skill/Version/Listing 的可信说明；
- 两者主操作都调用 `getSkillPrimaryRunHref(skill_id, ...)`；
- 不新增 Agent Workspace，不向请求添加 `launch_source=agent`，不改变伴随 Skill/Expert 行为。

### 6.3 创建能力

普通用户统一使用“创建能力”文案：

```text
创建 Skill 草稿
→ 编辑/测试/发布
→ 可直接作为 Skill 使用
→ 可选配置并启用 Agent Product Profile
→ 以 Agent 展示
```

配置 Product Profile 不是 Skill 可运行、分享或产出 Artifact 的前置条件。

---

## 7. 运行、任务与 Artifact 硬约束

本计划不得修改以下主链：

```text
Agent 卡片 ─┐
            ├─ skill_id + Launch Contract
Skill 卡片 ─┘
              → /skills/{skillId}/chat|run|case
              → 现有 Run / Chat Session
              → 现有 Artifact 持久化、预览、下载、保存到资料库
```

实施约束：

- 不新增 `agent_runs` 或 Agent Artifact；
- 不迁移 `general_runs`、`review_runs`、`session_artifacts`；
- 不实现当前 deferred 的 Agent Single-Skill Workspace；
- 不给 Agent 启动强制 `skill_ids=[]`，因为本计划没有引入 `launch_source=agent`；
- 不改变 `/skills/{id}/run|case|workspace` 的 Expert/伴随 Skill 行为；
- 统一能力页只决定展示与入口，不成为授权或版本选择来源；
- 现有 Skill Run、Chat Artifact、下载和保存到资料库测试必须原样通过；
- 至少选择一个现有可运行 Skill 验证：从“技能”筛选启动、完成/打开历史 Run、查看已有 Artifact；
- 至少使用一个测试 Agent fixture 验证：从“智能体”筛选进入相同 Skill 启动路由，运行目标 `skill_id` 与版本解析不改变。

---

## 8. Sidebar、查询视图和激活态

### 8.1 数据结构

复用现有 `NavCollapsible`，新增/调整：

- `CAPABILITY_CENTER_ITEM`：能力二级菜单；
- `MANAGEMENT_CENTER_ITEM`：Admin 管理二级菜单；
- 子项允许完整 href（含 query）；
- 不把 query view 注册成重复 App Router 页面，不破坏 Route Ledger 一路由一条目约束。

### 8.2 激活规则

`nav-group.tsx` 必须同时读取 pathname 和 search params：

- `/my-skills` 且无 `presentation`：高亮“我的能力/可用能力”；
- `presentation=agent`：只高亮“智能体”；
- `presentation=skill`：只高亮“技能”；
- `/market`：高亮“能力广场”；
- `/skill-studio*`：高亮“创建能力”或 Admin“能力治理与发布”，不能同时高亮普通使用入口和管理入口；
- `/agents/[skillId]`：展开“能力”并高亮“智能体”；
- `/skills/{id}/chat|run|case|workspace`：展开“能力”，但不伪造某个 query 子项激活；Breadcrumb/ReturnTo 表达来源；
- `/platform-config` 与管理子域：展开“管理中心”，只高亮对应管理域。

新增纯函数测试覆盖 query 顺序、未知 query、编码和嵌套路由；不得用 substring 误匹配。

### 8.3 Registry

- `agents.my_skills`：改为能力总入口，`showInPrimaryNav=true`，关键词包含能力/智能体/技能；
- `agents.catalog`：保留 `/agents` 路由账本条目，标记为 compatibility，不再作为 Primary Nav；
- `agents.detail`：保留 contextual；
- `agents.market`：仍受 `skill_market` 控制；
- `agents.writing`：保留 route ledger 的 compatibility 条目或新增明确兼容字段，但 `showInPrimaryNav=false`、`showInGlobalSearch=false`，不再声明 `entrySurface=sidebar`；
- `platform.directory`：label 改为“管理中心”，不再叫“平台配置”；
- 后端 `product_capability_policy_catalog.py` 增加统一能力库 API 对应策略 ID；前端 Registry 仍不替代后端鉴权。

---

## 9. 相关页面的目标调整

### 9.1 `/agents`

- 删除第二套列表加载、分页、筛选和空状态实现；
- 改为服务端兼容重定向到统一能力中心 Agent view；
- 保留 Agent Detail 页面、Presenter、API 和 Exposure Diagnostics；
- Agent Catalog E2E 改为验证 Redirect、Agent view、Detail 和启动 parity，而不是验证两个独立列表。

### 9.2 全局搜索与 `/search`

- 能力搜索改用统一能力库 Query，不再直接使用技术型 `listSkills()` 结果作为普通用户唯一文案；
- 搜索结果分组统一为“能力”，每项显示 `智能体/技能` 徽标；
- 点击结果继续使用同一 Skill 启动路由；Agent 详情是次入口，不强制多一步；
- 快捷入口包含“我的能力”“智能体”“技能”“能力广场（有权限时）”；
- 移除 AI 写作页面入口和关键词结果；
- 继续如实声明对话搜索最近 50 条范围，不扩大本文范围。

### 9.3 首页

- “浏览能力”改为“选择能力”；
- Member/Admin 首页显式提供“我的能力、能力广场、创建能力”；
- Viewer 提供“可用能力”；
- Admin 的管理快捷入口最终指向管理中心或其五域，不在首页重复完整管理目录；
- 不新增跨 Runtime Artifact 聚合，不改变最近任务 API。

### 9.4 管理中心

- 页面域名“能力与智能体”改为“能力治理与发布”；
- 描述明确为 Skill 创作、测试、发布、Product Profile、Exposure、市场和运行治理；
- 普通能力使用入口不得出现在管理域中；
- 管理中心仍由 Registry 生成完整目录；Sidebar 只提供五个域的快捷入口；
- `/platform-config` 路由不改，但所有用户文案统一为“管理中心”。

### 9.5 AI 写作

- 移除 Sidebar、首页、全局搜索和 Agent 目录中的独立 AI 写作产品入口；
- `/writing` 改为兼容 Redirect，不再维护独立产品形态；
- 通用内容创作能力继续由普通 Skills 承担；
- 不删除底层通用运行时、已有 Skill 或历史 Artifact。

---

## 10. 文件级实施清单

### 10.1 文档契约提交

修改：

- `docs/architecture/architecture-decisions.md`
- `docs/architecture/ui-ux-capability-preservation-plan.md`
- `docs/architecture/frontend-refactor-plan.md`
- `tasks/v2-phase2-ppi-agent-catalog-implementation-plan.md`
- `tasks/v2-agent-rollout-runbook.md`

要求：

- 只更新本计划明确取代的产品表面决策；
- 除 §0.3 已冻结的 D-06 分发授权和 D-07 Resolver 关系扩展外，不改变 D-01—D-04、D-08—D-10、D-12 的底层边界；
- 明确本计划文件为本轮实施和验收 Source of Truth；
- 不把本计划扩写成独立 Agent、Workspace、统一 Artifact 或多租户工程。

### 10.2 后端统一能力库

新增建议文件：

- `backend/app/schemas/capability_library.py`
- `backend/app/services/capability_library_service.py`
- `backend/app/api/v1/capability_library.py`
- `backend/tests/unit/test_capability_library_service.py`
- `backend/tests/unit/test_capability_library_api.py`
- `backend/tests/unit/test_capability_library_permission_matrix.py`

修改：

- `backend/app/main.py`
- `backend/app/security/product_capability_policy_catalog.py`
- `backend/app/services/skill_runtime_policy.py`：新增 `shared_distribution`，保持唯一版本选择、pin、readiness 和失败语义；
- `backend/app/services/agent_exposure_service.py`：识别当前用户 active install 的个人读取授权和 `shared_distribution` 直接启动语义，确保 Agent list/detail/launch 与 Skill 一致；
- 使用 Skill Detail/Run 的现有 access helper 时同步接入“当前用户 active install”授权；不得只放开列表而让详情或启动继续 403；
- 必要时从 `agent_exposure_service.py`、`skill_service.py`、`skill_run_service.py` 提取可复用 batch helper；不得复制 Resolver 或权限逻辑。

硬要求：

- 无数据库迁移；
- 无新表；
- 只读 GET；
- 服务端过滤、分页、Facet、去重；
- install entitlement 只能授权 install owner，`shared_distribution` 只能适用于既有 `visibility_scope=shared`；
- 无每卡片数据库 N+1；
- 错误码稳定；
- 普通响应不泄漏技术字段。

### 10.3 前端能力中心

新增建议文件：

- `frontend/src/components/capabilities/CapabilityLibraryPage.tsx`
- `frontend/src/components/capabilities/CapabilityCard.tsx`
- `frontend/src/lib/capability-library-presenter.ts`
- 对应 `.test.ts/.test.tsx`

修改：

- `frontend/src/app/my-skills/page.tsx`：变为薄 Route Wrapper，保留当前生命周期确认对话框能力并下沉复用；
- `frontend/src/lib/api.ts`：新增 CapabilityLibrary 类型和 API；
- `frontend/src/lib/skill-launch.ts`：只补测试，不改变启动语义；
- `frontend/src/app/agents/page.tsx`：改兼容 Redirect；
- `frontend/src/app/agents/[skillId]/page.tsx`：更新 ReturnTo/Breadcrumb 到能力中心 Agent view；
- `frontend/src/lib/agent-catalog-presenter.ts`：保留 Agent Detail 需要的展示 helper；能复用的卡片 helper 移入统一 presenter，禁止复制；
- `frontend/src/app/(reviewer)/writing/page.tsx`：改兼容 Redirect。

保留并迁移：

- 分享、归档、恢复、删除、卸载；
- 生命周期影响预览；
- `can_run`/block reason；
- `getSkillPrimaryRunHref()`；
- Agent 输入/产出/使用方式 Presenter；
- 当前 Design Tokens 和卡片组件。

### 10.4 Sidebar、移动端与 Registry

修改：

- `frontend/src/components/layout/sidebar-data.ts`
- `frontend/src/components/layout/sidebar-data.test.ts`
- `frontend/src/components/layout/nav-group.tsx`
- `frontend/src/components/layout/types.ts`（仅在 query-aware item contract 必需时）
- `frontend/src/components/layout/app-sidebar.tsx`
- `frontend/src/components/layout/sidebar-layout.tsx`
- `frontend/src/components/layout/mobile-primary-nav.tsx`
- `frontend/src/lib/product-capability-registry.json`
- `frontend/src/lib/product-capabilities.ts`
- `frontend/src/lib/product-capabilities.test.ts`
- `frontend/src/lib/feature-flag-policies.ts` 与测试（只调整 Agent Catalog 不再切换主入口的语义）

硬要求：

- Product Shell 开启时能力二级菜单必须完整；
- Agent Catalog Flag 开/关均不隐藏普通 Skills；
- Market/Studio/Chat 继续受服务器 Flag 控制；
- Viewer/Member/Admin/Chat-first 快照测试覆盖完整；
- query view 只能有一个 active 子项；
- collapsed Sidebar Dropdown 与移动端可用。

### 10.5 首页、搜索与管理中心

修改：

- `frontend/src/app/page.tsx`
- `frontend/src/components/search/useUnifiedSearch.ts`
- `frontend/src/components/search/GlobalSearchCommand.tsx`
- `frontend/src/app/(reviewer)/search/page.tsx`
- `frontend/src/app/(admin)/platform-config/page.tsx`
- 相关 presenter/unit tests。

要求：

- 首页和搜索使用“能力/智能体/技能”的目标文案；
- 管理中心使用治理文案；
- AI 写作不再出现在任何主动入口；
- 不新增伪数据聚合或未实现搜索范围。

### 10.6 CI 与浏览器验收

修改/新增：

- `frontend/package.json`：新增 `test:capability-center` 聚合脚本；
- `.github/workflows/ui-phase2-agent-catalog.yml`：重命名或扩展为能力中心门禁，不能保留只覆盖空 Agent 目录的孤儿流程；
- `frontend/tests/e2e/capability-center.spec.ts`；
- 如需独立配置，复用当前 Phase 2 Playwright 配置，不另建第二套端口/认证机制；
- `tasks/capability-center-agent-skill-target-state-execution-results-2026-07-20.md`：实施完成后写真实命令、通过数、截图、Flag、角色和运行/Artifact 证据。

---

## 11. 测试矩阵

### 11.1 后端服务/API

- `presentation=all|agent|skill` 正确且互斥；
- `relation=created|installed|system|shared` 允许真实重叠，`all` 去重；
- 搜索、分类、分页和 Facet 使用同一权限边界；
- 无 Agent Profile 时 Skills 仍可见；
- disabled/invalid Profile 不被伪装成 Agent；
- enabled valid Profile 显示为 Agent；
- Agent Runtime unavailable 显示不可用，不伪造启动；
- Viewer browse-only；Member/Admin 按 Resolver 启动；
- Department Head/Clinical Reviewer 不扩大能力权限；
- 当前用户 active install 同时授权该用户 list/detail/launch，其他用户不能借用该 install；inactive/uninstalled install 不授权；
- `shared` 对 Member/Admin 解析为 `shared_distribution` 并直接启动，对 Viewer 仍为 browse-only；
- 非 owner、非当前用户 active install、非 system/shared 的能力仍为 `install_required`，不进入“我的能力”；
- archived/drift/replaced/hidden substrate 不进入普通库；
- 普通 payload 不含内部字段；
- list/detail/launch 对同一 Agent fixture 解析同一 `skill_id` 和版本；
- 查询计数或批量 helper 测试证明列表没有按卡片 N+1。

### 11.2 前端单元/契约

- Agent/Skill 展示 copy 来源和 fallback；
- 缺 description 显示真实空文案，不生成；
- Agent/Skill 使用同一 launch helper；
- lifecycle actions 仅在正确关系/权限显示；
- query parse/serialize、Back/Forward、清空筛选和页码重置；
- Sidebar query active state；
- Agent Catalog Flag 开/关均存在“我的能力/技能”；
- Market/Studio/Chat Flag；
- Viewer/Member/Admin/Chat-first；
- Registry 路由集合、compatibility 条目、管理域和全局搜索；
- `/agents` 与 `/writing` Redirect 目标；
- AI 写作主动入口搜索结果为 0。

### 11.3 浏览器 E2E

固定场景：

1. Member 打开 `/my-skills`，看到 Agent 与 Skill 两类 fixture，全部列表无重复；
2. Agent 数量为 0 时默认 Skills 不消失；
3. `presentation=agent`、`presentation=skill`、五种 relation、搜索、分类、分页和返回状态；
4. Skill “开始使用”进入正确 Chat/Run/Case；
5. Agent “开始使用”进入同一底层 Skill 路由；
6. `/agents` Redirect 保留可映射参数；
7. `/agents/[id]` Detail、ReturnTo、任务历史和 Admin diagnostics 深链；
8. Viewer 无安装/创建/启动假按钮；
9. Member 创建能力、安装、卸载、分享和生命周期动作；安装后可读/可启动，卸载后失去该项 install entitlement；
10. Member 对 shared fixture 无需安装即可启动；Viewer 对同一 fixture 只能浏览；
11. Admin Sidebar 管理五域、管理中心完整目录；
12. `agent_catalog_v1=false` 时普通 Skills 仍能从 Sidebar 找到和启动；
13. `/writing` 不再展示专用产品并正确 Redirect；
14. 360/640/768/1280px 无横向溢出，Sidebar 折叠 Dropdown 和移动底栏可用；
15. 键盘可打开能力/管理菜单、切换筛选、触发主操作，焦点可见且返回合理。

### 11.4 Runtime/Artifact 回归

- 现有 Skill Chat、Run、Case、Workspace 路由测试全部通过；
- `UnifiedSkillRunPage` 现有 Artifact result surface 测试通过；
- pinned Skill Chat 的 session artifact/download/save-to-library 测试通过；
- 选取一个已有 Artifact 的 Run，验证任务详情仍可打开/下载；
- 不出现新的 Agent Run/Artifact 表或持久化字段；
- Agent/Skill 入口调整不改变后端 Run 请求体和 resolved version。

---

## 12. 验证命令

执行者先依据实际修改文件收窄单测，再运行以下完整门禁；任何失败必须修复，不得通过删除测试或缩小路由注册表规避。

### 12.1 后端

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_capability_library_service \
  backend.tests.unit.test_capability_library_api \
  backend.tests.unit.test_capability_library_permission_matrix \
  backend.tests.unit.test_agent_catalog_service \
  backend.tests.unit.test_agent_exposure_service \
  backend.tests.unit.test_agent_exposure_resolver_parity \
  backend.tests.unit.test_agent_permission_matrix \
  backend.tests.unit.test_skill_runtime_policy \
  -v
```

若实际测试模块名不同，实施时按真实文件名更新本计划和 Results，不得保留不可执行命令。

### 12.2 前端

```bash
npm --prefix frontend run test:route-ledger
npm --prefix frontend run test:phase0-capabilities
npm --prefix frontend run test:phase1-ui
npm --prefix frontend run test:capability-center
npm --prefix frontend run build
npm --prefix frontend run test:e2e:phase2-agent-catalog
```

Phase 2 E2E 脚本可在实施中重命名为 `test:e2e:capability-center`；最终 Results 只能记录真实存在且运行成功的脚本名。

### 12.3 本地真实页面

```bash
scripts/dev/doctor-local-stack.sh
scripts/dev/status-local-stack.sh
```

浏览器逐页验证：

```text
/
/my-skills
/my-skills?presentation=agent
/my-skills?presentation=skill
/market
/agents
/agents/<eligible-skill-id>
/skill-runs
/platform-config
/writing
```

不得只用 HTTP 200 代替页面、权限、运行和 Artifact 验收。

---

## 13. 连续实施顺序与内部提交边界

以下是依赖顺序，不是可选择的 Roadmap。一次执行必须完成全部步骤。

### Commit 1：冻结新 Canonical 产品契约

- 修改 §0.3 所列文档；
- 消除“普通用户只看智能体”“`/agents` 是唯一能力入口”“AI 写作保留”三项冲突；
- 不修改生产代码。

**内部 Gate：** 文档中的术语、路由、Flag 和非目标与本文完全一致。

### Commit 2：建立统一能力库并校正既有授权关系

- Schema、Service、API、权限映射和 unit/API tests；
- 批量查询、Facet、分页、去重、展示分类和权限；
- 在唯一 Resolver/Access Policy 中补齐 current-user active install entitlement 与 `shared_distribution`，同时覆盖 list/detail/launch；
- 除上述授权语义修正外，不改现有 Skill/Agent endpoint、DTO、版本选择和运行请求体。

**内部 Gate：** 后端新旧 Agent/Skill/权限测试通过；无 DB migration；无 N+1。

### Commit 3：完成统一能力中心

- 重构 `/my-skills`；
- 统一卡片、筛选、URL 状态、生命周期动作；
- `/agents` Redirect；Agent Detail ReturnTo；`/writing` Redirect；
- 单元测试。

**内部 Gate：** Agent=0 时 Skills 可见；两类能力都能启动；生命周期动作不丢。

### Commit 4：完成 Sidebar 与管理二级菜单

- 能力/管理中心 collapsible；
- query-aware active state；
- 移动端；Registry/Flag/role tests；
- `agent_catalog_v1` 不再切换能力总入口。

**内部 Gate：** Viewer/Member/Admin/Chat-first 与 Flag 矩阵全通过，无孤儿页面。

### Commit 5：完成首页、搜索、管理中心和文案收口

- 首页能力主链；
- 统一搜索结果；
- 管理中心治理文案；
- AI 写作主动入口清零。

**内部 Gate：** 全局搜索和首页不存在“Agent 是唯一能力”或独立 AI 写作入口。

### Commit 6：完整回归、浏览器验收和 Results

- 后端/前端/Build/E2E；
- 真实 3000 页面；
- Skill Run 与 Artifact 回归；
- 生成 Results 文档，记录真实证据和任何未通过项。

**完成 Gate：** §14 全部满足；否则整个计划状态保持未完成。

---

## 14. 最终验收清单

### 14.1 产品与导航

- [ ] Sidebar 有可展开“能力”，包含我的/可用能力、智能体、技能、能力广场、创建能力（按权限/Flag）。
- [ ] Admin 有可展开“管理中心”及五个治理域；普通用户不见管理入口。
- [ ] Agent Catalog Flag 开关不再决定普通 Skills 是否可发现。
- [ ] `/my-skills` 是唯一能力列表 owner；`/agents` 不再维护第二套列表。
- [ ] AI 写作无主动入口，`/writing` 仅作兼容 Redirect。
- [ ] 首页、搜索、Breadcrumb、ReturnTo 和移动端与目标 IA 一致。

### 14.2 能力完整性

- [ ] 我创建、已安装、系统分发、共享给我的 Skills 全部能进入“我的能力”定义。
- [ ] 本人 active install 能授权本人 list/detail/launch，不能授权他人；卸载后该授权消失。
- [ ] `shared` Skill 对 Member/Admin 无需安装即可直接启动，对 Viewer 仍只可浏览。
- [ ] Agent/Skill 在“全部”列表按 `skill_id` 去重。
- [ ] Agent/Skill 展示筛选互斥；关系筛选允许真实重叠。
- [ ] Agent=0 时默认页和技能页仍显示现有能力，不产生“系统没有能力”的假象。
- [ ] 未配置 Agent Product Profile 不是 Skill 使用前置条件。
- [ ] 没有批量生成/启用 Product Profile。

### 14.3 运行与 Artifact

- [ ] Agent 与 Skill 主操作都使用同一 Skill Launch Contract 和 Runtime Resolver。
- [ ] Agent/Skill 进入正确 Chat/Run/Case，不创建第二套 Runtime。
- [ ] Expert/伴随 Skill/Workflow 行为不变。
- [ ] 现有 Run、任务、Artifact 预览、下载和保存到资料库无回归。
- [ ] 无新 Agent/Capability/Artifact 表，无历史数据回填。

### 14.4 权限与安全

- [ ] Viewer/Member/Admin/Department Head/Clinical Reviewer/Chat-first 行为符合 §5.5。
- [ ] 前端隐藏入口不替代后端鉴权。
- [ ] install entitlement 只授予当前 install owner；职责身份不扩大 Agent/Skill 权限。
- [ ] `shared_distribution` 只用于既有 `visibility_scope=shared`，未授权对象仍返回 `install_required` 或 `permission_denied`。
- [ ] 普通列表不暴露技术字段或内部诊断。
- [ ] 直接访问无权详情/管理路由得到真实拒绝或安全跳转。

### 14.5 质量

- [ ] Route Ledger physical/tracked/registry 三集合一致。
- [ ] 后端目标测试、前端 Phase 0/1/能力中心测试、Build 和 E2E 全通过。
- [ ] 360/640/768/1280px 代表页面通过。
- [ ] 键盘、焦点、状态非纯颜色、正文/次要文字对比度通过检查。
- [ ] Results 文档包含命令、通过数、页面截图、角色矩阵、Flag 状态和 Artifact 回归证据。
- [ ] `git diff` 不包含 `.qdrant-initialized`、`backend/.venv` 或其他无关工作树漂移。

---

## 15. 回滚与数据安全

- 本计划无数据库迁移和数据重写；回滚不删除 Skill、Profile、Version、Install、Listing、Run 或 Artifact。
- `feature_product_shell_v1=false` 可回到旧 Sidebar 作为紧急入口回滚；回滚不改变后端权限。
- `feature_agent_catalog_v1=false` 只关闭 Agent Detail/API；统一能力中心和普通 Skills 仍可用。
- 新统一能力库 API 为只读 additive endpoint；发生故障时回滚应用版本，不删除任何数据。
- `/agents`、`/writing` 兼容 Redirect 可随应用版本回滚。
- 任何越权、Skills 从能力中心消失、启动目标改变、Artifact 不可访问、Route Ledger 不一致，均为立即回滚条件。

---

## 16. 明确非目标

本次一次性执行不包含：

- 独立 Agent 实体、版本、生命周期或审批流；
- Multi-Agent、自主规划、记忆或多 Skill Agent 编排；
- `launch_source=agent`、Agent Workspace 或强制单 Skill 请求改造；
- Runtime、Run、Artifact 物理统一或新聚合主表；
- WorkContext/首页跨 Runtime 聚合；
- Marketplace/安装/发布生命周期重写；
- Skill Studio、Workflow Editor、Case/Chat/Run 页面重写；
- 自动生成 Agent Product Profile 或批量把历史 Skill 包装成 Agent；
- 新 Organization/Workspace/Department Agent；
- 面向指定用户/用户组的新共享实体或审批流；本轮只校正既有 `visibility_scope=shared` 和 active install 的运行授权语义；
- Figma、视觉重做或新 Design System；
- 恢复独立 AI 写作产品。

---

## 17. 完成定义

只有同时满足以下三条，计划才允许标记 `COMPLETE`：

1. 用户可从 Sidebar 和统一能力中心看见并启动有权 Agent 与普通 Skills，能力广场和创建入口按权限可达；
2. Agent/Skill 仍走同一真实运行和 Artifact 链路，旧 Expert/Workflow/历史路由无回归；
3. §14 全部勾选，完整命令和浏览器/Artifact 证据写入 Results 文档。

完成不是“代码已写”“页面能打开”或“Sidebar 看起来更丰富”。完成必须是：

```text
获得能力 → 在我的能力中看见 → 理解 Agent/Skill 形态 → 启动 → 在任务中回看 → 打开 Artifact
```

这条闭环在 Viewer、Member 和 Admin 的权限边界内均真实成立。
