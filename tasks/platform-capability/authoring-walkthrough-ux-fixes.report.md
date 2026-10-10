# 创建流程桌面走查修复报告

状态：READY。五项修复、指定离线验证和测试环境清理已完成；Claude 本机桌面复验待执行。

## 目标与冻结范围

关闭 2026-10-10 本机 1440 宽走查中的五个界面/接线问题。完成条件：逐项 DOM/单元回归通过，能力表单生成行为保持，前端 tsc 通过，相关后端/PG 测试通过，平台离线验收零跳过，独立测试库删除。

工作区 `yxdp2-wt-uxfix`，分支 `fix/authoring-walkthrough-ux`；开始 HEAD 和本地 `origin/main` 均为 `52a0dbf18000b3a24520e4a57e76b50812b6cacb`。已读 AGENTS Decision and Execution Standard、两份优先文档、主仓走查记录及流程模式计划/PR5 报告。另读 Skill Creation Protocol 和能力来源索引：本次是用户明确授权的既有界面修复，不创建/改造业务 skill，也不新增平台接线机制；复用原卡片、版本、快照、试跑入口及 trace reader。业务/临床硬判 N/A。

## 1. 流程生成后误进提示词编辑器

**根因**：`FormPage` 的生成成功和恢复已生成版本两个分支，都调用 `workflowSavedVersionHref`，原 helper 返回 `/skills/<id>/edit?version_id=…`。`withStudioReturnTo` 附带的 `returnTo` 是精确流程卡片页，但只决定返回位置，不决定进入哪个编辑器。旧编辑入口 `LegacySkillEditEntryPage → getLegacySkillStudioEntryHref → getSkillStudioEditorHref` 只用 `skill_category=workflow` 判断流程；通用创作 `_create_skill_record` 保存的是 `skill_category=general`，因此派发到 `/skill-studio/prompt/<id>`。

**改动**：两处普通流程入口直接打开 `/skill-studio/create?mode=workflow&skill_id=…&version_id=…`。已保存卡片页在顶部、卡片之前显示主按钮“分步试跑与发布”和下一步说明，带精确版本、`screen=test` 及卡片页 `returnTo`。流程专用 `workflowSavedVersionHref` 改为直达 `/skill-studio/flow/<id>`，使“专业编辑（画布）”同样不再经过旧分类派发。未改变全局旧编辑器分类规则。

**“输入字段 0”根因及最小修复**：`versionToEditorDraft` 只认 `source=prompt_editor` 或旧数组，漏读已经由后端 `project_workflow_v2_io_schema` 保存的 `source=workflow_v2_start` 包装。现在接受此包装，保留开始字段的名称、顺序、类型、必填性；不重做专业编辑器，也不把流程字段转换成另一套业务合同。

**覆盖**：生成失败不导航、成功直达精确卡片页、恢复稿打开同一版本、试跑按钮在卡片前且携带正确 query/returnTo、专业画布直达；能力生成不调用 router 导航，仍在表单出现“试跑与发布”；流程字段与旧提示词字段的读取回归。

## 2. 切换逐个/整体处理清空合法接线

**根因**：处理方式 `onValueChange` 无条件写 `items_source=null, inputs={}, handoff=[]`。输入和子能力输出并未全部失效；同时最终结果仍引用已被移除的交付物，所以显示“原来源已不可用”。

**改动**：纯前端 `changeCardHandling` 按现有 compiler 的结构范围处理，不猜测新来源：

- 保留开始输入、未变化的上游来源及原编码/读文件方式；保留子能力精确 pin、实际交付结果及其字段路径、四项原文。
- 切到整体时清除逐项对象列表和 `iteration` 输入；切到逐个时清除不支持的整合节点/相应 `collect` 输入，多交付物仅保留原界面展示的第一个，并说明额外项被清除。
- 重新核对后续步骤的输入、对象列表、整合来源及最终字段：逐项容器的 `items/item_statuses/count` 与整体能力的已确认交付端口不同，仅清理因本次切换失效的引用；整合来源全部失效时，同时清理引用已不存在整合节点的输入。无关最终主要结果保持原样。
- 在发生切换的步骤旁列出具体被清空项，中文提示重选，能力输入优先使用合同中的中文名称。没有失效项时说明合法接线已保留。不会把单个结果自动换成整组结果。

**覆盖**：DOM 验证合法输入/交付物双向切换保留、最终失效来源真正移除且明确提示；单元覆盖编码/transform、下游各类引用、整合节点失效、无关主要结果、额外交付物、重复选择不改变状态以及不原地修改原稿。最终可执行性仍由既有平台 prepare/compiler 判断。

## 3. 已发布能力全部显示发布时间未记录

**根因**：前端 `useWorkflowCatalog → listSkillVersions` 读取 `SkillVersion.published_at`；`skill_versions` 本身不保存该字段，但发布链 `create_version_snapshot` 已在不可变发布快照 `manifest.json` 写入精确版本的 `published_at`。原 `_hydrate_version` 没有把这一记录投影到版本响应。并非前端字段名不一致，也不能拿市场上架时间代替版本发布时间。

**改动**：版本 read projection 在行已有持久 `snapshot_path` 时复用 `get_version_snapshot`，核对 manifest 的 skill/version 身份，投影已有 `published_at`。缺快照、缺时间、文件损坏或身份不符时返回 null；保留“发布时间未记录”。不修改发布事务/门控、表结构或历史数据，不把创建/更新时间冒充发布时间。保留既有快照记录的发布时间；同版再次发布时，快照按原不可变逻辑保留原时间。

**现场只读证据**：主库 2,318 个当前标记发布的版本中，66 个存在身份匹配且带时间的持久快照，2,252 个缺该记录，身份冲突 0。此数包含库存中的历史/测试版本，不等于流程下拉的可调用能力数；它证明“已有可投影记录”和“确实缺记录”两类都存在。未向主库写入或运行真实业务。

**覆盖**：两版本独立真实 manifest 文件经版本列表投影，缺记录不回退创建时间，身份错误/无时间/损坏文件稳健处理；DOM 同时覆盖有时间显示、真实缺时间的旧版空态和未发布版本排除；既有 snapshot service、版本可见性测试回归。

## 4. 未命名名称变成输入框真实值

**根因**：`emptyForm` 和 `emptyWorkflowForm` 直接把“未命名能力/未命名流程”放入 `name`，名称框作为真实字符串渲染。

**改动**：新表单以空字符串开始，使用对应 placeholder。旧已保存稿恰好为未命名标记时仅在输入框显示为空，不自动改写存量数据；第一次打字直接替换标记。目录展示仍使用原未命名兜底。表单列表投影携带原 mode 以正确兜底“未命名流程”；缺 mode 的旧能力稿保持兼容。原生成前名称检查不变。

**覆盖**：能力/流程的新稿占位、输入后保存不拼接、重开旧未命名稿不写回、目录展示名；真实隔离 PG/API 保存空 workflow 名称、跨连接读取仍为空、列表显示“未命名流程”。

## 5. 分步结果显示重复空数组，摘要说明不准确

**根因**：`outputs_summary` 会保留空文件/引用列表的 `preview=[]/count=0`，通用 output reader 逐端口返回，卡片组件又将未知端口统一标成“结果”，于是出现重复“结果 · 0 条：[]”。说明文字无条件声称有输入输出摘要；而 skill 节点持久 trace 通常没有可展示的输入字段。

**改动**：仅在卡片结果组件过滤确实为空的列表/对象/数量摘要，全部为空时只给一条“无可展示的结果摘要”。保留非空文字和实际数量。复用已有 `stepInputFields` 展示当步已记录的输入摘要；没有输入摘要时改为“输出为运行记录中的有界摘要；本步未记录可展示的输入摘要”。完整结果仍经原精确 child run 入口读取，不从当前草稿或父结果补造输入。

**覆盖**：两个空数组合并为一条空态，无“0 条：[]”；有输入记录时同时显示输入与非空输出、空对象不污染展示；无输入时说明准确；原 child 权限、精确版本、来源、partial/取消及旧历史记录回归。

## 验证记录

| 检查 | 实际结果 |
| --- | --- |
| `npm run test:authoring-forms` | 131 条通过，失败/跳过 0（两份 API 6+7、能力表单 76、流程表单 36、批注模型 6） |
| `npm run test:workflow-cards-runs` | 22 条通过，失败/跳过 0（投影 11、DOM 11） |
| 后端定向，含新增读取/前端模型和既有 snapshot/可见性/表单 PG/卡片 compiler | 104 条通过，22.960 秒 |
| 前端 `tsc --noEmit --incremental false` | 最终代码退出 0，无诊断 |
| 首轮 4 个失败用例定向复核 | 4 条通过，3.925 秒，测试库已删除 |
| 平台离线验收最终完整复跑 | 2,510 条通过；失败 0、错误 0、跳过 0；640.188 秒 |
| `git diff --check` | 最终通过 |

定向测试使用独立 `yxdp2_authoring_ux_20261010_focused_test`，已 DROP，maintenance 查询确认剩余 0。四项复核另用 `yxdp2_authoring_ux_20261010_repair_test`，已删除。平台使用独立 `yxdp2_authoring_ux_20261010_platform_test`，两轮之间已删除并重新创建，未复用首轮数据。套件串行：定向及首轮平台启动连接数 29，四项复核启动连接数 29，最终完整平台复跑启动连接数 32；均未触发 ≥45 时每分钟等待的分支。套件使用既有 test bootstrap、离线 mock、临时 schema 和测试专用 Redis；未与另一套并发。定向/复核/最终平台的 nonlocal-attempts 日志均为空。首轮平台测试库已删除并确认不存在；复跑另建新库，结束后也已删除；最终 maintenance 查询三个自有测试库均不存在。manifest 仅在现有最后一组后追加 `tests.unit.test_authoring_walkthrough_ux`，原组/顺序均保留。

开发期首轮检查发现 JSX 括号、测试 fixture 类型与 Radix 测试触发方式问题，均已修正。首轮平台实际执行 2,510 条、错误 0、跳过 0，有 4 个失败：3 个因本工作区缺 agent-runtime 的 Node 依赖（ajv / pi-agent-core），1 个因既有 DOM 包装器写死 33 条而新增后实际 36 条全部通过。临时复用主仓现有 Node 依赖，不安装、不改 runtime；包装器更新为准确的 36 条并增加失败/取消/跳过/todo 必须为 0 的检查。首轮失败日志保留于 `/tmp/authoring-ux-platform-first.log`。不跳过用例、不调整业务/性能门槛。DOM/mock/PG 分别证明界面行为、投影/接线和隔离持久化，不代表本机真实模型运行或浏览器复验已完成。

## 边界与交付

Now：上述五项最小修复及指定离线验证。Later：Claude 按原 1440 宽走查复验。Not needed：执行器、发布门、证据门、模型政策、预算、全局分类重写、历史时间回填、专业编辑器重做、手机适配。

未启动/重启本机产品服务，未用浏览器、真实模型、SSH、commit/push，未修改主仓；原 `.codex-out/` 保留。两个本次临时依赖链接（frontend/node_modules、agent-runtime/node_modules）已核对原目标后移除。未读取 `.env/.env.*` 或 secrets，未打印环境变量值。读取约束偏差：读取测试源码时曾输出占位连接串注释和假令牌参数（不是实际凭据）；已停止这类宽范围源码输出，未披露实际配置或令牌。

最终核对：19 个生产/测试/manifest 文件与复跑启动前冻结 hash 一致，无漂移；HEAD 与本地 origin/main 仍为上述基线，index 无暂存，原未跟踪 `.codex-out/` 未读未动。最终 DOM 变更全部由平台复跑中的前端包装器覆盖，未以旧检查替代最终版本验证。
