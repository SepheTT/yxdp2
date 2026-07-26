# 管理中心分类货架 UI 与入口归属实施计划

- 日期：2026-07-26
- 状态：IMPLEMENTED AND REVIEWED；隔离 worktree 已开发、自测并经 Codex 浏览器复核，待用户验收与单独 Git 授权
- 计划锚点：`main` / `origin/main` / `HEAD` 均为 `b9f720fc142e26cce7a03250bc2b0cc7c614e1c3`
- 目标页面：`http://127.0.0.1:3000/platform-config`
- 用户确认的视觉稿：`/Users/ryan/.codex/generated_images/019f9563-76f0-76a3-bfde-58123326f0bd/call_FcrNSs5sAgSemlk0o4UNhsYR.png`
- 本计划只授权计划评审；开发、提交、推送、合并、发布分别遵循用户后续授权

## 1. 冻结目标

把 `/platform-config` 从“五张高度失衡的路由卡片”改成用户确认的“分类文字货架”：

1. 页面只展示四个大类：`人员与权限`、`平台与集成`、`运维与审计`、`业务治理`。
2. 每类下面的子功能横向固定列数排列，放不下自动换到下一行。
3. 每个入口只保留小型统一图标、标题和简短说明；不使用独立卡片、不显示小箭头、不使用大图。
4. `业务治理`只保留两个跨工作区入口：`能力治理`和`知识治理`。
5. 从管理中心移出的能力、知识专业入口，必须在对应工作区有稳定、可见、权限正确的入口；不能退化成只能依赖全局搜索或手输 URL。
6. 进入专业治理页时，左侧高亮对应的`能力`或`知识`；只有组织、平台、运维类页面高亮`管理中心`。

完成条件：管理员能从管理中心理解四个管理域，并能经`能力`、`知识`工作区到达现有专业功能；现有路由与权限不变；桌面和窄屏布局符合已确认视觉稿。

## 2. 问题根因与最短路径

当前页面直接把 registry 中所有 `showInManagementDirectory=true` 的条目按五个技术域渲染，`能力治理与发布`远多于其他域，导致页面既像路由清单，又形成明显高度失衡。

最短路径不是删除功能，也不是再造一套导航系统，而是：

- 管理中心只承担组织、平台、运维管理目录；
- 能力和知识的专业操作回到各自现有工作区；
- 继续复用现有 registry、现有路由、现有权限和现有 DropdownMenu；
- 只新增必要的页面级入口和导航激活规则。

## 3. 明确非目标

本次不做：

- 不新增或修改后端端点、数据库、migration、scheduler、权限模型或 Feature Flag；
- 不删除、重命名或重定向任何现有路由；
- 不新增二级 Sidebar、首页、管理仪表盘、统计卡、状态数字或全局 store；
- 不重构 product capability registry schema；
- 不把所有能力/知识入口复制到管理中心；
- 不修改能力创建、发布、沙箱、知识库等业务流程；
- 不处理与本页面无直接关系的全站文案、旧首页快捷入口或 legacy shell；
- 不改用户当前 dirty worktree 中与本任务无关的文件；
- 不提交、推送、合并或重启当前 `3000` 端口服务。

## 4. 冻结后的信息架构

### 4.1 管理中心四组内容

顺序、名称与入口固定如下：

| 分组 | 子功能入口 |
|---|---|
| 人员与权限 | 用户管理 `/users`；部门管理 `/departments` |
| 平台与集成 | 品牌与登录页 `/platform-config/branding`；系统设置 `/admin-settings`；外部 API `/external-apis`；API 调用方 `/external-tenants`；IM 助手 `/nanobot-config` |
| 运维与审计 | 运行审计 `/audits`；运行诊断 `/platform-config/runtime-diagnostics`；API 可调用状态 `/platform-config/api-readiness`；离线交付状态 `/platform-config/offline-delivery`；运行时镜像 `/sandbox-settings` |
| 业务治理 | 能力治理 `/my-skills`；知识治理 `/library` |

前三组继续从 registry 读取，避免复制现有标签、说明和路由。`业务治理`是管理中心的两个固定跨工作区跳转，不伪装成 registry 中的具体管理功能。

### 4.2 能力工作区的专业入口

管理员在现有`能力`页 `/my-skills` 的页头看到一个`能力管理工具`下拉入口。使用该名称是为了避免与 `/skill-studio` 现有、指向 `/skills/capability-catalog` 的`能力治理`按钮同名异义。下拉菜单只列出当前需要稳定入口、且不适合继续放在管理中心的现有功能：

| 名称 | 路由 | 条件 |
|---|---|---|
| 能力管理 | `/skills` | admin |
| 市场管理 | `/admin-market` | admin |
| 能力资产 | `/skill-assets` | admin |
| 能力包 | `/skill-packages` | admin |
| 发布中心 | `/releases` | admin |
| 沙箱测试 | `/sandbox` | admin |
| 曝光诊断 | `/skills/agent-exposure` | admin |
| 类型治理 | `/skills/type-registry` | admin |
| 能力目录 | `/skills/capability-catalog` | admin |
| 临床方法创建 | `/skills/nl-author` | admin |
| 能力矩阵 | `/skill-platform/capabilities` | admin 且 `product_registry_v1=true` |

约束：

- 继续保留现有`能力广场`和`创建能力`按钮，不改变它们的 Flag 与角色行为；
- member/viewer 不显示`能力管理工具`；
- `运行时镜像`不放进该菜单，它属于管理中心的运维类；
- `创作中心`继续由现有`创建能力`按钮进入，不在下拉菜单重复；
- `/skill-studio/prompt` 当前没有稳定主动入口，因此在现有 `/skill-studio` 的管理员“流程与维护”操作区补一个`手工新建 Prompt`链接；不删除该路由，也不把它塞回管理中心；
- `/skills/agent-exposure`、`/skills/type-registry`、`/skills/capability-catalog`、`/skills/nl-author` 的 registry 本身不受 `skill_studio` 或 `agent_catalog_v1` 约束，因此必须由不受这两个 Flag 控制的`能力管理工具`稳定承接；创作中心已有的同路由上下文快捷入口继续保留；
- 多能力流程和临床方法工作台本身带 `skill_studio` Flag，继续使用已有的创作中心入口，不在能力管理工具重复。

为避免 10 个常驻项加 1 个条件项成为无序长清单，下拉只使用现有 `DropdownMenuLabel` / `DropdownMenuSeparator` 做两段，不新增页面：

- `管理与交付`：能力管理、市场管理、能力资产、能力包、发布中心、沙箱测试；
- `诊断与高级治理`：曝光诊断、类型治理、能力目录、临床方法创建，以及 Flag 开启时的能力矩阵。

### 4.3 知识工作区的专业入口

在现有`知识`页 `/library` 页头增加`知识治理`下拉入口，并按 registry audience 过滤：

| 名称 | 路由 | 可见角色 |
|---|---|---|
| 资料提交与审批 | `/kb-submissions` | member、admin |
| 规则工作台 | `/rule-assets` | member、admin |
| 知识库管理 | `/kb` | admin |

约束：

- 现有管理员`文档知识`按钮继续直达 `/document-distillation`，不在下拉菜单中重复；
- viewer 不显示`知识治理`；
- 不改变上传、存储完整性、重复文件管理等现有按钮；
- 管理中心的`知识治理`入口统一进入 `/library`，再由当前角色看到允许访问的专业功能。

### 4.4 左侧激活态

Product Sidebar 的六个一级菜单及可见性保持不变，只修正路径归属：

- `能力`高亮：`/my-skills`、`/agents`、`/market`、`/skill-studio`、`/skills`、`/admin-market`、`/skill-assets`、`/skill-packages`、`/releases`、`/sandbox`、`/skill-platform`及其子路径。
- `知识`高亮：`/library`、`/kb`、`/rule-assets`、`/kb-submissions`、`/document-distillation`及其子路径。
- `管理中心`高亮：`/platform-config`、`/users`、`/departments`、`/admin-settings`、`/external-apis`、`/external-tenants`、`/nanobot-config`、`/audits`、`/sandbox-settings`及相应 `/platform-config/*` 运维子路径。
- 同一路径不能同时命中`能力`/`知识`与`管理中心`。
- 现有 Skill runtime 路径仍高亮`能力`。

## 5. 视觉与交互合同

即使视觉稿文件以后不可用，实施也必须满足以下文本合同：

1. Header 标题为`管理中心`，副标题为`组织、平台与运行管理`。
2. 四个分组位于一个连续内容面，不为每个分组建立独立 Card。
3. 每组使用醒目的组标题和横向分隔线。
4. 子功能使用响应式网格：
   - `< sm`：1 列；
   - `sm`：2 列；
   - `lg`：3 列；
   - `xl`：5 列。
5. 每项是整块可点击 Link，内部为小型统一线性图标、标题和一段简短说明。
6. 不显示 `→`、Chevron 或其他“进入”小箭头。
7. 不使用入口级边框、阴影、图片缩略图或大面积彩色底。
8. 前三组的 label/description 以 registry 为唯一真源，不为贴合视觉稿而复制或硬编码另一套文案；说明区域可自然换到第二行，不制造横向滚动。浏览器验收比较结构、层级、顺序、列数、卡片与箭头，不逐字比对 registry 说明。
9. 保留现有设计 token 和组件，不新增页面专用 CSS 文件或第三方依赖。
10. `业务治理`两项文案单独冻结为：
    - `能力治理`：`创建、发布、测试与资产`
    - `知识治理`：`知识库、规则与文档`

## 6. Registry 归属修正

不改 schema，只校正字段值：

1. `showInManagementDirectory=true`最终只属于：
   - `people.users`
   - `people.departments`
   - 五个 `platform.*` 具体入口
   - 四个现有 `operations.*` 入口
   - `agent_admin.sandbox_settings`
2. `agent_admin.sandbox_settings`改为 `managementGroup: "operations"`，继续使用 `entrySurface: "management_directory"`。
3. 其余 `agent_admin.*` 和 `knowledge_admin.*` 具体功能，以及 `knowledge.rule_assets`，都不再由管理中心渲染。
4. 被移出的入口同步把 `entrySurface`改成其真实主要入口：
   - 页头治理菜单拥有的入口：`header`；
   - 创作中心或具体对象页拥有的入口：`contextual`；
   - `agent_admin.studio`以能力页现有创建按钮为主要入口，记为`header`。
5. `agent_admin.exposure`、`agent_admin.type_registry`、`agent_admin.capability_catalog`、`agent_admin.nl_author` 由不受 `skill_studio` / `agent_catalog_v1` 控制的能力页头菜单稳定承接，统一记为 `entrySurface: "header"`；不新增或修改它们的 Feature Flag，也不依赖带 Flag 的 parent 链证明可达。
6. `knowledge_admin.distillation`由 `/library` 现有页头按钮拥有，直接记为 `entrySurface: "header"`，不虚构 parent。
7. `knowledge.submissions`虽然原本就不显示在管理中心，但本次真实入口迁到 `/library` 页头菜单，因此把过时的 `entrySurface: "sidebar"`改为`header`。
8. 保留 `showInGlobalSearch`、audience、Feature Flag、backendPolicyRef 和现有路由。
9. 不因本次视觉改造删除 registry 条目或裸路由。

本次涉及的最终 owner 元数据冻结如下，实施不得临场猜测：

| ID | `entrySurface` | `parentId` / 分组 |
|---|---|---|
| `agent_admin.skills` | `header` | 无新增 parent |
| `agent_admin.exposure` | `header` | 保留现有 parent，不依赖 parent 的 Flag |
| `agent_admin.studio` | `header` | 无新增 parent |
| `agent_admin.prompt` | `contextual` | 保留 `agent_admin.studio` |
| `agent_admin.flow` | `contextual` | 保留 `agent_admin.studio` |
| `agent_admin.chart` | `contextual` | 保留 `agent_admin.studio` |
| `agent_admin.packages` | `header` | 无新增 parent |
| `agent_admin.assets` | `header` | 无新增 parent |
| `agent_admin.capability_matrix` | `header` | 无新增 parent |
| `agent_admin.type_registry` | `header` | 不新增 parent |
| `agent_admin.capability_catalog` | `header` | 不新增 parent |
| `agent_admin.nl_author` | `header` | 不新增 parent |
| `agent_admin.market` | `header` | 无新增 parent |
| `agent_admin.releases` | `header` | 无新增 parent |
| `agent_admin.sandbox` | `header` | 无新增 parent |
| `agent_admin.sandbox_settings` | `management_directory` | `managementGroup: "operations"` |
| `knowledge.rule_assets` | `header` | 保留现有 group |
| `knowledge.submissions` | `header` | 保留现有 group |
| `knowledge_admin.kb` | `header` | 保留现有 group |
| `knowledge_admin.distillation` | `header` | 保留现有 group |

上述取值仍须与真实生产可点元素一一对应；如果开发时发现 owner 不存在，必须停止并回到计划评审，不能用全局搜索替代。

## 7. 文件级改动

### 7.1 必须修改

| 文件 | 最小改动 |
|---|---|
| `frontend/src/app/(admin)/platform-config/page.tsx` | 五卡布局改为四组文字货架；前三组使用 registry；业务治理使用两个固定跳转；移除该页不再需要的 Feature Flag 请求和 Card 依赖 |
| `frontend/src/lib/product-capability-registry.json` | 修正管理中心可见性、运行时镜像分组与被移出入口的 `entrySurface` |
| `frontend/src/components/capabilities/CapabilityLibraryPage.tsx` | 在实际生产页头增加 admin-only `能力管理工具`菜单；复用该页已有 flags，补取 `product_registry_v1` |
| `frontend/src/app/(admin)/library/page.tsx` | 增加 member/admin 知识治理菜单，按现有角色过滤；保留文档知识按钮 |
| `frontend/src/app/(admin)/skill-studio/page.tsx` | 在已有管理员操作区增加 `/skill-studio/prompt` 的稳定链接 |
| `frontend/src/components/layout/types.ts` | 增加 `knowledge_group` 激活类型 |
| `frontend/src/components/layout/sidebar-data.ts` | 给 Product 知识项指定 `knowledge_group` |
| `frontend/src/components/layout/nav-group.tsx` | 修正能力、知识、管理中心三组路径匹配 |
| `frontend/package.json` | 把本次新增 focused DOM tests 接入 `test:capability-center`，避免测试文件无人执行 |

### 7.2 测试文件

优先扩展现有测试；只有缺少可渲染生产边界时才新增同目录 focused DOM test：

| 文件 | 覆盖 |
|---|---|
| `frontend/src/lib/product-capabilities.test.ts` | 管理中心只剩 people/platform/operations；保留 `/rule-assets` 权限断言；Flag、route registry 与 reachable-entry 合同不倒退 |
| `frontend/src/components/layout/nav-group.test.ts` | 三个一级菜单对上述专业路由的互斥高亮 |
| `frontend/src/components/layout/sidebar-data.test.ts` | 生产 Product 知识项实际接线 `activeMatch: "knowledge_group"` |
| `frontend/src/lib/capability-target-copy.test.ts` | 把旧的五域源码合同更新为四组标签；不再要求已移出的“能力治理与发布”“知识与规则” |
| 新增 `frontend/src/components/capabilities/CapabilityLibraryPage.actions.dom.test.tsx` | JSDOM 挂载真实生产 header action 组件：admin 菜单存在、member/viewer 不存在；矩阵受 Flag 控制；现有创建按钮行为不变 |
| 新增 `frontend/src/app/(admin)/library/LibraryGovernanceActions.dom.test.tsx` | JSDOM 挂载真实生产 action：viewer 无菜单；member 两项；admin 三项；现有文档知识入口仍在 |
| 新增 `frontend/src/app/(admin)/platform-config/ManagementCenterSections.dom.test.tsx` | JSDOM 挂载真实生产 sections：四组名称与顺序、入口顺序、业务治理目标、响应式五列合同、无箭头、无入口 Card |
| 新增 `frontend/src/app/(admin)/skill-studio/SkillStudioAdminActions.dom.test.tsx` | JSDOM 挂载真实生产 action：管理员可见`手工新建 Prompt`且 href 正确 |

测试边界要求：

- 可以在生产文件内提取并导出小型 presentational/action 组件作为测试缝，但组件必须由真实页面直接渲染；新 DOM tests 使用 JSDOM 和仓库已有的 `require.cache` stub 范式挂载该生产组件；
- 不新增通用导航框架或全局配置层；
- 不能只用源码正则或 helper-only assertion 代替生产 DOM；
- 原有 `CapabilityLibraryPage.test.tsx` 只允许承担最小 owner 接线断言，不能承担角色/Flag/DOM 行为；不得手工复制一套测试专用导航数据；
- DOM 查询治理菜单时使用明确 `aria-label` 或容器范围，不用可能命中 `/skill-studio` 同名按钮的裸文本搜索。

## 8. 实施顺序

1. 计划经 Claude Code 只读复核并得到明确 `READY` 后，重新检查 `origin/main` 和目标文件；若相关文件已变化，先更新计划，不盲套旧行号。
2. 从最新且已核对的 `origin/main` 创建隔离 worktree 与 `codex/platform-config-management-shelf` 分支。不得在当前 dirty `main` 开发。
3. 先修改 registry 与 focused tests，冻结最终归属；确认没有路由被意外删除。
4. 实现能力、知识、Prompt 的替代入口及互斥激活态。
5. 最后替换 `/platform-config` 视觉布局。
6. 运行自动验证。
7. 在隔离 worktree 使用独立端口 `3001` 做浏览器验收，不停止或重启当前 `3000` 服务。
8. Codex 独立检查 diff、生产调用链、测试和浏览器；若发现阻断问题，只把明确 finding 交回 Claude 修复，再复核。
9. 达到完成条件后停止；保留未提交分支/worktree，等待用户单独授权提交或发布。

## 9. 自动验证

在 `frontend/` 下运行：

```bash
npx tsc --noEmit
npm run test:route-ledger
npm run test:phase0-capabilities
npm run test:capability-center
npm run build
```

另外直接运行本次新增或扩展的 focused tests，保证它们不是只被某个过时聚合脚本间接遗漏。

测试必须证明：

- registry 没有丢路由、重复路由或不可达条目；
- `/rule-assets` 的 member 权限断言仍保留；
- `product_registry_v1=false` 时能力矩阵不出现，true 时出现；
- 各角色只看到允许的能力/知识治理项；
- 被移出管理中心的入口在其真实 owner 页面有可点元素；
- 三个 Sidebar 一级菜单的路径匹配互斥；
- 平台页 DOM 不含入口箭头和入口级 Card。
- 本次新增的四个 DOM tests 已由 `test:capability-center` 实际执行，而不是只在磁盘存在。

## 10. 浏览器验收

启动前先检查根环境是否覆盖 `CORS_ALLOW_ORIGIN_REGEX`；若覆盖，确认它允许 `http://127.0.0.1:3001`。只读检查失败时先报告，不临时修改后端配置。

在隔离 worktree 启动：

```bash
cd frontend
npm run dev -- --port 3001
```

浏览器实际验证：

1. Admin，桌面 `1440 × 1024`
   - `/platform-config` 与确认稿结构一致；
   - 四组顺序正确；
   - 平台与集成、运维与审计两组的 5 个入口在 `xl` 下同排不换行；`xl:grid-cols-5` 与自动换行能力由 `ManagementCenterSections.dom.test.tsx` 的类名合同保证，不在浏览器中构造不存在的第六个入口；
   - 无入口卡片、无小箭头；
   - 14 个入口均可点击到正确页面；
   - 进入能力治理/知识治理后左侧分别高亮`能力`/`知识`。
2. Admin，窄屏 `390 × 844`
   - 单列排列，无横向滚动、遮挡或不可点区域。
3. Admin，`/my-skills`
   - `能力管理工具`菜单及 10 个常驻项可见；
   - 按 Flag 验证能力矩阵；
   - 在不依赖 `skill_studio` 与 `agent_catalog_v1` 的条件下可点击曝光诊断、类型治理、能力目录、临床方法创建；
   - 创建能力入口行为不变。
4. Member、Viewer，`/my-skills`
   - 不出现 admin `能力管理工具`菜单。
5. Member、Admin、Viewer，`/library`
   - 分别看到 2、3、0 个知识治理项；
   - Admin 的文档知识入口仍存在。
6. Admin，`/skill-studio`
   - 可点击`手工新建 Prompt`到 `/skill-studio/prompt`。

浏览器验收记录截图只写到 task evidence 目录；不覆盖现有用户截图。

## 11. 回滚与风险

### 回滚

纯前端、无数据迁移。若验收失败，只回退隔离分支中本任务改动；不会影响当前 `main`、数据库或运行中的 `3000` 服务。

### 主要风险与控制

| 风险 | 当前控制 |
|---|---|
| 移出管理中心后专业路由失去入口 | 先落 owner 页面入口和 DOM test，再改管理目录；四个无 Flag 高级入口由不受 Flag 控制的能力页头承接，Prompt 由同 Flag 的创作中心承接 |
| Feature Flag 关闭仍暴露能力矩阵 | 复用真实 flags 并做 false/true focused test |
| member 的规则/提交入口被 admin-only 菜单吞掉 | 知识菜单按 registry audience 明确测试三种角色 |
| 多个 Sidebar 项同时高亮 | 三组互斥路径 focused test |
| 只改 helper、真实页面没有接线 | 测试真实生产 action/section 组件及 owner 接线 |
| 当前 dirty main 被覆盖 | 只在新 worktree 开发，不清理或回退用户文件 |

## 12. Now / Later / Not needed

### Now

- 四组分类文字货架；
- 能力/知识 owner 页面稳定入口；
- Prompt 裸创建页与四个无 Flag 高级治理功能的稳定入口；
- registry 归属与 Sidebar 激活态；
- focused tests、build、独立端口浏览器验收。

### Later

- 若真实使用反馈显示下拉菜单仍过长，再讨论二级治理页或工作流分组；
- 统一全站存量文案；
- 全局搜索快捷键和入口统计。

### Not needed

- 新后端、新表、新权限、新导航框架；
- 删除旧路由；
- 状态仪表盘、数字卡、推荐排序；
- 管理中心二级 Sidebar；
- 为未来扩展预建 schema 或抽象层。

## 13. Claude Code 评审与开发门禁

### 计划评审

Claude Code 必须只读检查当前 Git、真实代码、registry、角色/Flag 及测试入口，逐项验证：

1. 四组 IA 是否保留所有当前必要功能；
2. 每个从管理中心移出的路由是否确有稳定 owner 入口；
3. 角色与 Feature Flag 是否有遗漏；
4. 激活态路径是否与实际路由一致且互斥；
5. 文件与测试范围是否足够且没有过度设计；
6. `3001` 验收方式是否可行；
7. 是否存在更短但同样闭环的路径。

只有结论为 `READY` 且没有 OPEN 的 P0/P1/P2，才进入开发。

### 开发与复核

- Claude Code 只在隔离 worktree 实施，不提交、不推送、不合并；
- Claude 完成后必须给出改动文件、测试命令、结果与未验证项；
- Codex 不采信总结，独立读取 diff、生产 owner、registry、测试输出并做浏览器验收；
- 若不通过，Codex只给出可复现的 Now finding，Claude最小修复，Codex再复核；
- 最终达到 `READY FOR USER ACCEPTANCE` 后停止，不自动进入 Git 发布阶段。
