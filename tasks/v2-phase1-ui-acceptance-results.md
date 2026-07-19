# v2 Phase 1 UI 真实界面验收结果

日期：2026-07-19
性质：真实界面验收与复核收口（验收阶段只读；复核阶段仅修复页面标题语义、补契约测试并更新本结果文档）

---

## 1. Git、运行服务和 Feature Flag 锚点

### 1.1 仓库

| 项 | 值 |
|---|---|
| 工作目录 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-artifact-file-validation` |
| 分支 | `main` |
| HEAD | `06c2e57cdb26e41c2681bfcd0de456b939081275` |
| 最新提交 | `feat: complete phase 1 product profile and shell` |
| `origin/main` | 与 HEAD 一致（`rev-list --left-right --count` = `0  0`） |
| 验收开始时工作区 | 仅 `backend/.venv` 未跟踪（既有本地环境，未删除、未修改、未加入 Git） |
| 本结果文档 | 验收完成后新增，随二次复核收口一并提交 |

真实界面验收及其探针未修改生产代码、配置、既有方案文档或业务数据；验收完成后新增了本结果文档。二次复核随后发现并修复一个页面标题语义缺口，详见第 4、5 节。

### 1.2 端口归属（验收前置判定）

`scripts/dev/doctor-local-stack.sh`（只读）显示 3000/8000/8090 被占用。逐进程核对 cwd：

| 端口 | 进程 | cwd |
|---|---|---|
| 3000 | node (frontend) | `…/yxdp2-artifact-file-validation/frontend` |
| 8000 | python (backend) | `…/yxdp2-artifact-file-validation` |
| 8090 | python (ocr-adapter) | `…/yxdp2-artifact-file-validation/ocr-adapter` |

结论：**应用进程全部属于本工作树**，可安全用标准脚本重启。主目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2` 只持有共享原生基建（postgres/redis/qdrant）的 pid 文件，全程未触碰、未切分支、未清理。Colima guard 校验通过（`~/.colima -> /Volumes/KIOXIA1T/colima`）。

### 1.3 Feature Flag 注入方式（关键约束）

本工作树的 `.env` 与 `backend/.env` 是**指向主目录的符号链接**：

```
.env         -> /Users/ryan/Documents/dev/vscodeprjs/yxdp2/.env
backend/.env -> /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.env
```

因此**不得写入这两个文件**（会改动被禁止操作的主目录）。改用进程级环境注入，依据：

- `scripts/dev/spawn-daemon.py:51` `os.execvpe(..., os.environ.copy())` — 子进程继承父环境；
- `scripts/dev/lib-local-stack.sh:432` `common_env` 中 `source .env` 不含该键，不会覆盖；
- `backend/app/core/config.py:276-279` `if name in os.environ: continue` — 进程环境优先于 `.env`。

验收命令：`export FEATURE_PRODUCT_SHELL_V1=true && scripts/dev/start-local-stack.sh`。**未修改任何文件**。

### 1.4 验收期 Flag 实测（`GET /api/v1/features`）

| Flag | 值 | 要求 |
|---|---|---|
| `product_shell_v1` | **True** | 本次唯一允许开启 ✓ |
| `agent_catalog_v1` | False | 保持关闭 ✓ |
| `agent_workspace_v1` | False | 保持关闭 ✓ |
| `execution_view_v1` | False | 保持关闭 ✓ |
| `work_context_v1` | False | 保持关闭 ✓ |

验收结束后已恢复到该状态（`product_shell_v1=True`，其余四项 False）。因未落盘任何配置，任何一次普通重启都会回到仓库默认的全 false。

---

## 2. 页面、角色、宽度验收矩阵

验收方式：Playwright + Chromium 真实渲染（脚本仅存放于会话 scratchpad，未进入仓库）。角色通过 `AUTH_DEBUG_MODE=true` 的 `X-User-Id` 调试路径模拟（与仓库既有 `tests/e2e/global-setup.ts` 同一机制），**未创建、未修改任何用户或业务数据**。

角色：`admin` / `member(standard)` / `member(chat_first)` / `viewer`
宽度：360、768、1280，以及 200% 缩放（等效 640 CSS px 视口）
共采集 **68 组页面观测** + 4 组专项探针。

### 2.1 全局健康度

| 检查 | 结果 |
|---|---|
| 致命错误 / 错误边界 / 未捕获 pageerror | **0 / 68** |
| 文档级横向溢出（双向滚动） | **0 / 68**（`scrollWidth - clientWidth` 全为 0） |
| 顶部区域元素重叠或裁剪 | **0 / 12**（4 宽度 × 3 页面） |

### 2.2 普通入口矩阵

| 角色 | 360 底部导航 | 768 | 1280 侧栏入口 | 200% 缩放 |
|---|---|---|---|---|
| member(standard) | 渲染，h=64，四项：首页/智能体/任务/知识 ✓ | 隐藏（`md:hidden`，盒高 0）✓ | `/`、`/my-skills`、`/skill-runs`、`/library` ✓ | 渲染，h=64 ✓ |
| viewer | 渲染，h=64，**三项**：首页/任务/知识 ✓ | 隐藏 ✓ | `/`、`/skill-runs`、`/library` ✓ | 渲染 ✓ |
| admin | **不渲染** ✓（管理员走专业工作台） | 不渲染 ✓ | 四入口 + `/platform-config` 管理中心 ✓ | 不渲染 ✓ |
| member(chat_first) | **不渲染** ✓ | 不渲染 ✓ | 无产品侧栏链接 ✓ | 不渲染 ✓ |

Viewer 少一项「智能体」与注册表 `agents.my_skills` 的 `audience=[member, admin]` 一致——**Viewer 未因 UI 改造获得成员能力**。

### 2.3 底部导航遮挡专项（滚动到真实底部后复测）

初测有 24 处"疑似遮挡"，经定性为两类假阳性：768/1280 处导航已被 `md:hidden` 隐藏（盒模型塌缩至 `top=0`），360/200% 处命中的是**尚未滚动到的折叠下方元素**。

改用严谨方法（定位真实滚动容器 → 滚到底 → 再测交互元素与导航顶边关系）：

| 视口 | `/` | `/skill-runs` | `/library` | `/my-skills` |
|---|---|---|---|---|
| 360 | 到底 ✓ 遮挡 0 | 到底 ✓ 遮挡 0 | 到底 ✓ 遮挡 0 | 到底 ✓ 遮挡 0 |
| 200% 缩放 | 到底 ✓ 遮挡 0 | 到底 ✓ 遮挡 0 | 到底 ✓ 遮挡 0 | 到底 ✓ 遮挡 0 |

**8/8 组合滚动到底后无任何交互元素被固定底栏遮挡。**

### 2.4 `/library` 三档分栏（对照冻结视觉规范 §5.3）

| 视口 | 实测 `grid-template-columns` | 目录 | 列表 | 详情 | 规范要求 | 判定 |
|---|---|---|---|---|---|---|
| 1280 | `320px 392px 280px` | ✓ | ✓ | ✓ 常驻列 | 三栏 320/弹性/280 | ✓ |
| 768 / 900 | `280px 230px` / `280px 362px` | ✓ | ✓ | 转 Sheet | 两栏 + 详情 Sheet | ✓ |
| 360 | `318px` 单列 | Sheet | ✓ | Sheet | 单栏 + 左右 Sheet | ✓ |
| 200% 缩放 | `598px` 单列 | Sheet | ✓ | Sheet | 同 <768 档 | ✓ |

详情 Sheet 功能路径实测：900px 触发后宽 **392px**（视口 44%），Esc 可关闭；360px 触发后宽 **360px**（满宽），Esc 可关闭。实现分支 `!isDesktop → Sheet / isDesktop → 常驻列`（`library/page.tsx:400-427`）与规范一致。

### 2.5 管理员页面

| 页面 | 结果 |
|---|---|
| `/platform-config` | h1「管理中心」；**五个领域卡片**（人员与组织／能力与智能体／知识与规则／平台配置／运行与运维）；域内条目以列表行渲染，无第二层卡片墙；横向溢出 0 |
| `/skills/agent-exposure` | 正常加载，真实列出 Skill 及诊断结论；横向溢出 0；无 pageerror |
| Skill Studio（prompt 型） | 见第 3 节 |

### 2.6 权限与隔离专项

| 场景 | 实测 | 判定 |
|---|---|---|
| chat_first 访问 `/skill-runs` | 跳转 `/chat/6e0e6cf0-…`，无产品底栏、无产品侧栏，保留独立 Chat Shell | ✓ 未被产品壳层干扰 |
| viewer 访问 `/my-skills` | 跳转 `/` | ✓ |
| member 访问 `/skills/agent-exposure` | 跳转 `/`，页面无任何诊断内容泄漏 | ✓ |

---

## 3. 能力保全检查结果

### 3.1 管理中心覆盖（零丢失，机器核对）

以注册表 `showInManagementDirectory=true` 为分母，与 `/platform-config` 实际渲染链接求差集：

```
registry showInManagementDirectory : 30
rendered on /platform-config       : 30
MISSING from page (registry-only)  : []
EXTRA on page (not in mgmt set)    : []
```

30 个入口全部可达，含：`/skills`、`/skill-studio`、`/skill-studio/prompt`、`/skill-studio/flow`、`/skill-studio/chart`、`/skill-packages`、`/skill-assets`、`/skill-platform/capabilities`、`/skills/type-registry`、`/skills/capability-catalog`、`/skills/nl-author`、`/skills/agent-exposure`、`/releases`、`/sandbox`、`/sandbox-settings`、`/admin-market`、`/kb`、`/document-distillation`、`/rule-assets`、`/users`、`/departments`、`/external-apis`、`/external-tenants`、`/nanobot-config`、`/audits`、`/admin-settings`、`/platform-config/{branding,api-readiness,offline-delivery,runtime-diagnostics}`。

**五域管理中心不是隐藏旧功能，而是把全部已注册管理能力按域重组后完整暴露。**

### 3.2 Skill Studio 能力保全（prompt 型技能实测）

`/skill-studio/prompt/{skillId}` 实测 Tab：

```
提示词 | 产品展示 | 平台草稿 | 输入字段 | 模型配置 | External API | 资源 | 规则
```

原有能力**一个未删**，「产品展示」为新增 Tab。点击进入后实测：

| 检查 | 结果 |
|---|---|
| 激活 Tab | 产品展示 ✓ |
| Product Profile 表单（业务名称/简介/适用场景/标签/产品分类） | 存在 ✓ |
| 启用/曝光控制 | 存在 ✓ |
| Exposure Diagnostics 面板 | 存在 ✓ |
| 未配置时的排除原因说明 | 存在 ✓ |

`/skills/{skillId}/edit` 为另一套（临床/图表型）编辑器，Tab 为 检查点／规则依据／发布与开放／技能设置 + 任务／数据／检查点／证据／完成，同样完整保留。多能力编排（Workflow）、临床方法工作台经管理中心可达（`/skill-studio/flow`、`/skill-studio/chart`）。

**未创建第二套 Agent Editor / Agent Draft / Agent Publish**：产品展示只是既有 SkillEditorPage 的一个 Tab。

---

## 4. 发现的问题及证据

### P0 — 无

### P1 — 已修复

| # | 问题 | 证据 | 收口 |
|---|---|---|---|
| P1-1 | `/skills/agent-exposure` 页面标题由 `CardTitle` 渲染为 `div`，真实 DOM 无 `h1`，不符合冻结视觉规范“恰好一个可见页面标题”的契约 | 验收观测 `h1: []`；`v2-ui-visual-application-component-spec.md:72` | 已改为 `<h1 className="text-page-title">`，并在既有页面契约测试中增加“恰好一个 `h1`”断言 |

当前无未解决 P1。

### P2（记录，不实施）

| # | 问题 | 证据 | 说明 |
|---|---|---|---|
| P2-1 | 首页顶部面包屑显示「工作台」，而新壳层导航项为「首页」，同一页面两种叫法 | `/tmp/phase1-shots/member-w360-_.png`（顶栏「工作台」／底栏「首页」） | 纯文案一致性，不造成 Agent/Skill 实体误解，不影响可达性 |
| P2-2 | `/platform-config` 两列域网格不均衡：「人员与组织」2 条，「能力与智能体」12 条，左列大片留白 | `/tmp/phase1-shots/admin-w1280-_platform-config.png` | 纯审美/编排偏好 |
| P2-3 | 冻结视觉规范同时规定 Sheet/Dialog 的 Tailwind 类名与 448/512/576px 像素值；本仓库 `globals.css:213` 为 `html{font-size:14px}`，因此 `max-w-md` 实测为 392px | 实测 392px；`28rem × 14px = 392` | 类名契约与物理像素契约存在歧义；暂不改代码，后续明确以语义 Token 还是物理像素为准 |

上一轮已明确暂缓的 P2（曝光诊断全量求值后再分页）本次未复现为阻断项，维持暂缓。

---

## 5. 实际修复及文件清单

二次复核只完成 Phase 1 的最小收口：

| 文件 | 改动 |
|---|---|
| `frontend/src/app/(admin)/skills/agent-exposure/page.tsx` | 将页面标题从渲染为 `div` 的 `CardTitle` 改为唯一的语义化 `h1` |
| `frontend/src/app/(admin)/skills/agent-exposure/page.test.tsx` | 在既有 Phase 1 页面契约测试中锁定“恰好一个 `h1`”及标题文案 |
| `tasks/v2-phase1-ui-acceptance-results.md` | 如实记录新增报告、P1 收口和 Sheet 宽度契约歧义 |

`backend/.venv` 仍为既有未跟踪本地环境，未删除、未修改、未加入提交。未进入 Phase 2，未改变业务能力、权限、数据或运行时。

---

## 6. 自动化测试与构建结果

| 命令 | 结果 |
|---|---|
| `npm run test:phase1-ui` | **PASS** — 路由门禁 `68 physical = 68 tracked = 68 registered`；registry 68 routes；feature flag 24 audited flags；sidebar 14 passed／0 failed；skill-run-status 7 passed／0 failed；三个面板/页面契约测试通过 |
| `npx tsc --noEmit --pretty false` | **PASS** — exit 0，输出 0 行 |
| `npm run build` | **PASS** — 生产构建完成 |
| 后端 Phase 1 专项（`PYTHONPATH=backend`）：`test_agent_product_profile_service`、`test_agent_product_profile_permissions`、`test_agent_exposure_service`、`test_agent_exposure_resolver_parity`、`test_agent_permission_matrix`、`test_agent_admin_api` | **PASS** — `Ran 25 tests, OK` |
| 后端运行/策略回归（`PYTHONPATH=backend`）：`test_skill_run_router_service_db`、`test_skill_runs_api`、`test_scheduled_tasks`、`test_product_capability_policy_mapping`、`test_feature_flag_contract`、`test_access_profile_api` | **PASS** — `Ran 96 tests, OK` |

### 6.1 不变量复核（真实数据库，只读）

| 不变量 | 实测 |
|---|---|
| 物理页面 = Git 跟踪页面 = Capability Registry | 68 = 68 = 68 ✓ |
| 历史 Skill Product Profile 未被写入 | 421 个 Skill，`agent_product_profile_json IS NOT NULL` = **0** ✓ |
| 活跃 Published Skill | 268 ✓ |
| 真实可曝光对象数 | **0 / 268**（逐个调用生产 `evaluate_agent_exposure` 求值）✓ |
| 普通 `/agents` 页面 | 0 ✓ |
| 后端 `/agents` 路由 | 0 ✓ |
| 五个未来 Flag | 全部 false（`product_shell_v1` 为本次验收唯一开启项）✓ |

### 6.2 Feature Flag 关闭回退实测

以不注入环境变量的方式重启（`product_shell_v1=False` 实测确认），浏览器复验：

| 角色/视口 | 结果 |
|---|---|
| member @1280 | 旧三组导航完整恢复：**工作台／实验室／职责与治理**，13 个链接含 `/chat`、`/search`、`/writing`、`/scheduled-tasks`、`/market`、`/skill-studio/ai-create`、`/kb-submissions`、`/rule-assets` ✓ |
| viewer @1280 | 旧「工作台」组恢复 ✓ |
| 全部角色 @360 | 产品底部导航 **不渲染** ✓ |

**新壳层可安全开启与关闭，关闭后旧导航与旧路由立即完整返回，无路由删除。**

### 6.3 二次复核收口验证

| 检查 | 结果 |
|---|---|
| `npm run test:phase1-ui` | **PASS** — 含新增的曝光诊断页面标题契约；既有 68 路由、Feature Flag、侧栏、状态和 Agent 产品层契约全部通过 |
| `npx tsc --noEmit --pretty false` | **PASS** — exit 0，输出 0 行 |
| 真实浏览器定向探针 `/skills/agent-exposure` | **PASS** — URL 正确，`h1` 恰好 1 个且文本为「智能体曝光诊断」，无页面错误 |

---

## 7. 延期的 P2 项

1. P2-1 首页面包屑「工作台」与导航「首页」文案统一。
2. P2-2 管理中心五域网格留白均衡（编排优化）。
3. P2-3 明确 Sheet/Dialog 以 Tailwind 语义 Token 还是物理像素为准；冻结前不改代码。
4. （承上轮）曝光诊断列表全量求值后再分页——真实库 421 个 Skill、Admin-only 只读、约 0.6 秒，维持暂缓。

以上均不阻断 Phase 1。

---

## 8. 最终硬结论

`PASS — PHASE 1 UI ACCEPTED`

依据：四个普通入口与五域管理中心在真实浏览器中按角色正确渲染；30 个已注册管理能力零丢失；Skill Studio 原有 Prompt／原始配置／编排／资源／测试／发布能力完整保留且「产品展示」仅为新增 Tab；`/library` 三档分栏与 Sheet 行为符合冻结规范；360／768／1280／200% 四档零横向溢出、零遮挡、零错误；Feature Flag 可安全开关且关闭后旧导航完整回退；历史 Skill Product Profile 仍为 0、可曝光对象仍为 0、普通 `/agents` 页面与 API 仍不存在；Runtime 与运行回归未受影响。

未发现 P0；二次复核发现的 1 项 P1 已完成最小修复并纳入契约测试；3 项本轮 P2 与 1 项承上轮 P2 已记录延期，当前无未解决 P0/P1。
