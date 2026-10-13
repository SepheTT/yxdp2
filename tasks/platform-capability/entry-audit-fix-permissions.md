# 入口权限与只读角色修复

状态：**PARTIAL / NOT READY**。指定修复已完成，专项回归与 TypeScript 通过；完整平台离线验收未通过，不能报为 READY。目标为关闭 F08、F11/B11、F11 权限部分/B12、B13；完成条件为安装读取严格限定授权发布版本、停止请求有反馈且不可重复提交、只读账号保留查看下载、拒绝页面说明原因和可用返回入口，以及专项回归、TypeScript、平台离线验收通过。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-permfix`；分支 `fix/entry-audit-permfix`；基线 `1fc08871e890d4b489c64b74118b17cf2222e8c2`。先读取 AGENTS.md 的 Decision and Execution Standard 和两份审计，对照当前源码复核后实施。复核使用源码与离线合成数据，没有宣称真实成员账号或生产运行已实测。

## F08：私有能力安装者的版本读取

**复核结论：属实。** 原 `skills.py:1003` 的详情接口认可 member 的 active install，但原 `:1121` 的版本列表仍按 owner/admin/shared/system/部门权限拒绝；详情页 `SkillDetailPage.tsx:94` 使用 Promise.all，因此任何一个请求被拒都会让整个详情加载失败。安装记录 `installed_version_id` 指向安装版本，`pin_version` 控制运行版本策略；仅有 active 状态不能证明记录指向一个仍发布且属于该能力的版本。

详情页实际需要版本 ID、标签、创建/发布时间、发布/快照状态、运行类型、入口信息和公开流程快照。普通能力还在 `:110` 请求所选版本的资源摘要，因此资源接口也必须支持相同的精确安装读取授权。

**改了什么：**

- `skill_access_policy.py:10` 查询当前用户 active install，JOIN 校验 `installed_version_id`、能力归属及 `is_published=1`；缺失、草稿、跨能力版本和非 active 安装均拒绝，不回退最新版本。
- `skills.py:990` 让详情与版本列表使用同一安装授权；`skill_service.py:1623/:1718` 增加可选的精确发布版本过滤。安装者的详情发布标签与入口来自安装版本，版本列表只返回这一条。
- 安装读取采用字段白名单，排除原始创作材料和内部配置；owner/admin 及原有独立共享/部门读取规则继续使用原有路径。
- `skill_resources_service.py:540` 允许该安装版本的资源摘要；指定其他版本直接拒绝。安装者只得到目录元信息，不得到文件正文、规则配置或导出权限。

**测试：** 新增 `backend/tests/unit/test_entry_audit_permissions.py`，覆盖安装版本可读、其他发布版本/草稿不可读、未安装/其他用户安装/viewer/非 active/失效及跨能力安装被拒、字段白名单、资源限制、所有者字段优先级与精确 SQL 过滤。授权 JOIN 条件在内存 SQL 数据库实际执行；接口和资源分支使用离线 mock；这不等价于真实用户浏览器验收。原权限矩阵测试已改用精确版本授权 mock。

## F11 / B11：停止审核反馈与等待终态

**复核结论：属实。** 原 `UserTableReviewSummary.tsx:68` 直接调用 `cancelSkillRun(...).then(refresh)`，没有 catch 或请求禁用状态。下载和重跑已有 error 区，停止动作绕开了它。

**改了什么：** 在原组件中增加停止请求处理、同步防重入以及“停止中…”禁用状态；失败进入原页面错误区，并保留可重试的按钮。成功回执只表示已请求停止，继续按原五秒周期读取摘要，看到共享状态映射中的终态才结束等待。服务端已是 `cancel_requested` 时也禁用重复停止。动作错误不会被随后成功的自动读取立即清掉。

**测试：** `EntryPermissions.dom.test.tsx` 覆盖延迟请求期间重复点击仅发一次、中文失败与恢复重试、回执后继续禁用/轮询、终态停止轮询、服务端已有取消请求。原 `BatchReviewUX.dom.test.tsx` 的刷新、读取失败、终态与卸载回归保留。

## F11 权限部分 / B12：只读角色与对象执行权

**复核结论：属实。** 原计划执行链接只看 scheduler 开关；运行列表的重跑/取消只看 owner/admin，没有排除 viewer。批次继续和通用表格停止/失败重跑都没有执行权限判定。后端 `skill_runs.py:330/:349/:846` 要求 member；表格 `authorize`、批次 `authorized_parent` 和 case cancel/retry 再要求运行所有者或 admin。部门负责人身份不替代执行权。

**改了什么：**

- `auth-context.tsx:264` 复用账号上下文，提供成员且对象所有者或管理员的现有后端规则。
- 现有批次/通用表格摘要增加服务器读取的 `owner_user_id`，不凭当前浏览者推断运行所有者；前端局部摘要类型同步增加可选字段，缺失时成员执行按钮保持禁用。
- 运行列表两处现有动作渲染均使用该规则；计划执行入口同时通过 registry 的角色、访问配置和 scheduler 判定，功能状态未知时隐藏。
- 批次继续、表格停止与失败重跑对无权账号禁用并显示中文原因；处理函数也检查权限。查看、刷新、子报告链接和下载仍可用。

**测试：** 新增 `SkillRunsBoardPage.permissions.dom.test.tsx` 覆盖 viewer、成员本人、成员他人、admin 与 scheduler 关闭/未知；`EntryPermissions.dom.test.tsx` 覆盖只读按钮、无变更请求、下载保留、所有者/admin 正向分支及重跑/继续失败提示。后端专项测试验证摘要的所有者来自服务器运行记录。已有四个直接挂载摘要/结果页的 DOM 测试补充 auth mock，沿用真实权限函数。

## B13：拒绝访问说明与搜索快捷入口

**复核结论：属实。** 原 `AuthGuard` 对角色拒绝/chat_first 离开 chat 显示 spinner 并 replace 到首页/chat，无拒绝原因；没有把功能开关传入 registry 判定。原空查询快捷入口固定列出 search/chat/library/my-skills。

**改了什么：**

- AuthGuard 使用现有 `getFeatureFlagsResult` 与 registry 判定；显示“无权访问”或“功能未开启”，并说明返回或刷新方法；只渲染通过同一判定的返回首页/任务入口，没有可用入口时提供返回登录。
- 功能读取期间明确说明正在确认状态；读取失败按现有安全默认判定，不展示受限页面内容。未登录仍沿用登录跳转。
- 保留 chat_first 病历特例的原“无权访问病历”页面与不跳转行为。
- 全局搜索空查询快捷入口使用搜索 hook 已有的 featureFlags 和同一 `canAccessProductCapability`，逐个过滤；query 参数先经过现有 registry 路径规范化。

**测试：** 新增 `entry-navigation.dom.test.tsx`，使用真实 AuthProvider/AuthGuard，覆盖 member/viewer 管理页拒绝、功能关闭/读取失败、允许页面正常挂载、受限内容不挂载、可用返回链接、chat_first 病历特例与非 chat 入口，以及 chat 关闭/chat_first 的快捷入口过滤。

## 验证记录

所有后端执行均使用 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python` 和 `PYTHONPYCACHEPREFIX=/tmp/pycache`。测试包先加载现有 test_env 守护，使用测试库/随机 schema、私有 Redis、mock 模型与临时存储；验收脚本需要的测试连接由守护环境传入，没有输出连接值。

| 检查 | 实际结果 |
| --- | --- |
| 新后端权限专项 | 9 项通过，0 失败、0 错误、0 跳过 |
| 全部引用改动模块的首轮集合 | 105 个模块，2,161 项；0 失败、7 错误、6 跳过；没有把它计作通过 |
| 补查 import 写法后的三个遗漏模块 + 表格模块复验 | 61 项通过，0 失败、0 错误、0 跳过；先正常加载 BoundDocumentInput，避免旧测试 mock 首次导入污染 |
| 新前端权限回归 | `npm run test:entry-permissions`：3 个 DOM 脚本全部通过 |
| 已有前端回归 | UserTableReview、BatchReviewUX、BatchCheckSummary、SkillRunDetailPage.summary、skillRunStatus、product-capabilities、feature-flag-policies：7 个脚本通过；结果页脚本含 12 个场景 |
| TypeScript | frontend 中运行 `npx --no-install tsc --noEmit -p /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-permfix/frontend`，退出 0，无诊断 |
| 官方平台离线验收 | 原 `scripts/acceptance/run_platform_acceptance.sh`，执行 **2,936 项，失败 5、错误 9、跳过 0**，退出 1，约 733 秒 |
| 失败定位复验 | 缺依赖的 Node 子测试补上现有依赖链接后 1 项通过；病历 API 模块 10 项单独通过；病历身份模块（含导入 fixture 测试）23 项单独通过 |
| 文件检查 | `git diff --check` 通过；manifest 原有键和值完整保留，新组只追加到末尾；排除文件无改动 |

首轮 7 个错误都是通用表格 fixture 的 `users` 表不存在；该模块在补跑集合中通过。6 个跳过均来自仓库明确退役的 `test_skill_studio_api` 旧直建/编辑/评估工具测试，没有取消 skip 或伪造执行。

补查时，旧病历试跑模块冷启动曾失败：测试先 mock RecordSkillInput，再首次导入其子类 BoundDocumentInput，导致后续 isinstance 类型错误。用 HEAD 原始函数在独立进程内覆盖本任务修改函数后，同样复现；正常预加载依赖后完整补跑通过，官方离线验收中这项也原样通过。这个实验没有回写工作区源码或 Git。

官方平台验收的 14 个失败/错误分为：1 个 Node 测试当时缺少 ajv 依赖；另 13 个来自病历 API/身份模块在整套执行时的缺表、500 响应及后续 JSON 解码错误。后者单独执行通过，完整套件中隔离 schema/初始化状态为何失效的触发者仍待定位；没有证据把它归因于本次权限修改，也没有宣称原基线的完整 2,936 项套件已重跑通过。补依赖及单模块通过不能代替官方整套通过，因此保留 PARTIAL。

脱敏验证摘要与引用模块清单位于 [evidence/validation.json](entry-audit-fix-permissions.evidence/validation.json) 和 [backend-test-modules.txt](entry-audit-fix-permissions.evidence/backend-test-modules.txt)。各轮执行有重叠，不累加成一个通过数。

## 交付边界与未修条目

用户指定问题均复核属实并实施修复，没有按“不属实”跳过条目。**未修：完整离线套件的组合运行隔离/初始化故障**；它涉及病历测试与平台测试基建，超出本次四项修复，未改源代码、测试 skip 或验收脚本来消除红灯。其触发者未完全定位，完整验收门槛仍未关闭。未修改另一分支列明的生产文件，包括 `capability_library_service.py`、`capability_library.py`、`general_authoring.py`、`authoring_form_*`、CapabilityLibraryPage、FormPage、use-authoring-form、TrialCompare、SkillDetailPage、skill-studio-navigation、skills edit page 和 `frontend/src/lib/api.ts`；api.ts 没有追加函数。

新增前端命令 `npm run test:entry-permissions`；离线 manifest 仅在末尾追加新测试组。工作区 `agent-runtime/node_modules` 增加指向主仓已有依赖目录的只读使用链接，用于验收 Node 子测试；没有往链接目标写文件。

未启动或重启本机应用，没有运行真实模型、修改技能资产、数据迁移或 Git 写操作。提交、合并仍由 Claude 执行。
