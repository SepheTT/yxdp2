# Workflow 创建页滚动与能力库编辑入口修复

## 目标与完成条件

本任务只处理两个用户界面故障：

1. `/skill-studio/ai-create?kind=workflow` 与 `?kind=skill` 的内容能够上下滚动，窄屏下底部操作也可到达。
2. `/my-skills?kind=workflow` 为有编辑权限的创建者/管理员提供对应版本的编辑入口；固定流程提供只读查看入口及不能编辑的原因。

代码完成条件：前端 TypeScript 检查与相关测试通过；本分支全量后端测试 0 failures / 0 errors；专用数据库与 pycache 清理。实际浏览器滚动和截图按用户要求交给 Claude，本报告不将静态/DOM 检查冒充浏览器验收。

工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-wfui`。
分支：`fix/workflow-ui-scroll-edit`。
HEAD / 本分支与 origin/main 的共同祖先：`38a2d8eb10f4a9ce554108aa73d86ca3e7c2522a`。
检查时 origin/main 已向前推进 2 个提交至 `b46ec27fb`；未合并、变基、提交或修改主 checkout。本报告的测试结论针对本 worktree 当前代码。

## 故障一：创建页不能上下滚动

### 因果链与依据

- `frontend/src/components/ui/sidebar.tsx`：外层 SidebarProvider 使用 `h-svh overflow-hidden`，SidebarInset 是 `min-h-0 ... overflow-y-auto` 的固定视口内容区。
- `frontend/src/components/layout/main.tsx:14`：`Main fixed` 使用 `flex min-h-0 grow flex-col overflow-hidden`，会收缩到视口内并裁掉溢出内容。
- `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx:310`：整个创建入口被放在上述 `Main fixed` 内。
- `CapabilityAuthoringShell` / `SkillBriefEditor` 新需求卡按文档流排布，包含对象选择、来源选择、至少 20rem 的 textarea、可展开范例、底部按钮。它不是按固定高度拆分的聊天面板，没有自己的页面滚动容器。
- `kind=workflow` 仅影响 `CapabilityAuthoringShell` 初始化的 `multiple_steps` 选项；`kind=skill` 复用同一外层布局，因此两种模式存在同样的裁切原因。问题不是 workflow 独有的状态或权限错误。

### 修复

创建页的 `Main fixed` 增加 `overflow-y-auto`，保留 `min-h-0` 和既有固定布局。纵向溢出由这个主区域滚动；旧临床编辑布局不需要重构，也不需要给每张需求卡各加一个滚动条。

该类不限定屏幕宽度，桌面和手机使用同一滚动策略。需求核对与草稿阶段仍在同一个滚动主区域中。

## 故障二：Workflow 没有编辑入口

### 因果链与依据

- `backend/app/services/capability_library_service.py` 原 `derive_editor_contract` 在检查类型前就要求 `editable_version` 存在，否则返回 `no_editable_draft` 和空 `editor_url`。
- `_latest_unpublished_version_map` 只取晚于当前发布版本的未发布版本。这一选择保证不会把旧草稿误当成当前修改，但意味着已发布且没有新草稿的 workflow 无编辑地址。
- 原列表仅为当前创建者加载未发布版本；`can_manage` 又允许管理员管理，因此管理员管理权限与入口数据不一致。
- `CapabilityLibraryPage` 的“编辑”菜单和“继续编辑”都依赖 `editor_url`；限制原因只在不可运行、没有继续编辑动作时显示。一个仍可运行的 workflow 即使有 `blocked_reason`，卡片也不会解释为何不能编辑。
- `scripts/import_ppi_review_workflow.py` 产生的是精确版本的 V2 flow URL。现有 `GeneralWorkflowV2EditorPage` / `workflow-v2-renderers.ts` 对不能完整表示的节点及 `list<encounter>` 输入使用 `WorkflowV2FixedView`；当前 PPI 真实定义包含 `table_prepare` 和嵌套的 `table_review_result`，这些是可执行但没有普通编辑表单的固定节点。不能因为名称包含 PPI 就随意开启或禁止编辑。
- `backend/app/services/skill_access_policy.py:52` 的写权限规则已经允许创建者和管理员编辑，未按 workflow 排除。无需放宽写 API 权限。

### 修复

1. Workflow 的入口版本优先选当前可管理的未发布草稿；没有草稿则使用当前发布版本。`editor_url` 保留精确 `version_id`，V2 地址保留 `format=general_workflow_v2`。普通 Skill 的无草稿行为不扩展。
2. 管理员可以加载列表中可见 workflow 的未发布草稿，包括仅通过历史 `runtime_mode=workflow` 识别的流程。非 workflow 的他人草稿不会投影到卡片；成员仍仅加载自己的草稿。管理员可见候选范围未扩大为所有他人草稿。
3. 后端投影现有编辑表单覆盖范围：在 registry 固定表节点扩展之前导出 `FORM_EDITABLE_NODE_TYPES`。检查包含嵌套 body，不复制一份 PPI 名称名单。与前端 `WORKFLOW_V2_NODE_TYPES` 的一致性有回归测试。
4. 固定流程返回 `editor_url=null`、精确版本的 `view_url` 和 `fixed_workflow_read_only`。共享/系统 V2 流程的非创建者可查看并看到权限原因；仅有安装关系的私有流程不提供 versions API 无法读取的查看地址。
5. 卡片新增“查看”和限制说明。说明独立于“运行”按钮显示，所以仍可运行的固定流程、管理员专用类型也能解释限制。窄屏卡片动作可以换行。
6. V2 编辑页复用现有只读查看器，支持 `view=readonly`，并独立检查当前用户是否为创建者/管理员。只读页面没有修改/发布控件。URL 参数不是写权限的来源，后端 ACL 仍是最终判断。
7. 已发布普通 V2 workflow 能进入对应编辑器；版本本身保持不可原地修改，沿用已有“用对话修改”产生新未发布草稿的路径。本任务没有调用生成模型，也未新建真实版本。

## 文件变更

| 文件 | 作用 |
| --- | --- |
| `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx` | 创建页主区域允许纵向滚动 |
| `backend/app/services/capability_library_service.py` | Workflow 精确编辑/查看入口、管理员草稿、固定流程与权限原因投影 |
| `backend/app/services/general_workflow_v2_registry.py` | 标记已有普通编辑表单覆盖的节点，不改变执行器或校验器 |
| `frontend/src/lib/api.ts` | 可选 `authoring.view_url` 类型 |
| `frontend/src/components/capabilities/CapabilityLibraryPage.tsx` | 查看入口、可见原因与窄屏动作换行 |
| `frontend/src/components/skill-editor/workflow-mode/v2/GeneralWorkflowV2EditorPage.tsx` | 只读入口与前端写权限展示一致 |
| `frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2FixedView.tsx` | 可显示具体只读原因 |
| `backend/tests/unit/test_capability_library_service.py` | 发布版本、管理员、固定/嵌套节点、真实 PPI 定义、私有安装与表单覆盖一致性回归 |
| `frontend/src/components/capabilities/CapabilityLibraryPage.actions.dom.test.tsx` | 卡片查看链接与限制原因，包含仍可运行情况 |
| `frontend/src/components/layout/page-scroll-layout.test.ts` | 创建页滚动容器声明回归；不证明真实滚动几何 |
| `frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2LibraryEntry.dom.test.tsx` | 7 种编辑器入口场景、只读控件及打开时零写入 |
| `frontend/package.json` | 将新入口 DOM 测试纳入既有 `test:workflow` |

## 规则必要性

本任务没有新增运行安全门禁、发布门禁、模型次数、字数或输出格式上限；新增的判断用于投影既有权限和编辑器可表达范围。

| 保留/投影的规则 | 防止的真实风险与例子 | 更简单的已有手段是否覆盖 | 不符合时的处理 |
| --- | --- | --- | --- |
| 创建者/管理员才可编辑 | 非创建者修改共享工作流、触发保存/发布；仅隐藏卡片按钮不阻止直接进入 URL | 已有写 API ACL 覆盖实际授权。本次仅让卡片与编辑页展示一致，不增设后台授权机制 | 提供有读取权限的只读查看与说明；写 API 拒绝越权，不作废运行结果 |
| 固定/未支持表单节点不进入普通编辑 | PPI 的 `table_prepare` / `table_review_result` 被普通编辑 normalizer 丢弃，或 `list<encounter>` 结构被不兼容表单改坏 | 已有 V2 renderer 检查和 `WorkflowV2FixedView` 覆盖。后端这里只投影该边界，让卡片不误称“编辑” | 查看原始存储图，显示原因；不删除节点、不作废流程、不禁止已有运行 |
| 未发布版本应晚于当前发布版本 | 把发布前遗留草稿作为“继续编辑”，让用户回到错误版本 | 现有 SQL 时间选择已覆盖，无需改查询规则或建新状态机 | 没有新草稿的 workflow 从当前发布版本进入编辑器；生命周期仍不伪装成有新草稿 |
| 精确 skill/version URL | 编辑菜单进入错误历史版本，混合 V1/V2 历史分派到错误编辑器 | 已有 editor format dispatcher 与版本读取 API 覆盖；复用它们 | 使用原有格式/权限错误说明，不凭 UI 自造版本或原地改发布版本 |
| 后端表单类型与前端 inspector 一致性测试 | 固定表节点被卡片误称可编辑，或新增前端表单未同步入口投影 | 前端已有 renderer coverage 测试，但无法单独验证后端新入口选择；一个小型对应测试补足这部分 | 仅回归测试失败，提示开发者同步；不是用户结果门禁 |

未改动的需求卡仍存在 32,000 字符限制。本次两个故障不依赖该限制，也未证明其必要性；不将其当成合理的通用规则背书。按用户“格式上限应为软限制”的要求，建议后续单独审查需求卡与后端 brief API 的长度限制，能由宿主截断并注明的格式问题应降级提示，不应作废整项。此项不扩展到本次运行/需求卡协议改造。

## 验证

- TypeScript：`cd frontend && npx --no-install tsc --noEmit --incremental false`，通过，退出码 0。
- Workflow 前端测试：`npm run test:workflow`，通过，退出码 0；已包含新增入口 DOM 测试和既有 skill-platform 测试。
- 能力库契约与卡片 DOM：`CapabilityLibraryPage.test.tsx`、`CapabilityLibraryPage.actions.dom.test.tsx`，通过。
- 页面滚动声明：`page-scroll-layout.test.ts`，通过；这是代码布局契约检查，不能证明浏览器滚动。
- 需求卡交互：`SkillBrief.dom.test.tsx`，通过。
- 编辑器入口 DOM：7 种场景通过；实际页面分支和只读提示参与测试，编辑子组件/图引擎使用占位 mock；打开入口没有 autosave/publish 写入。
- 能力库相关后端：`tests.unit.test_capability_library_service`、`tests.unit.test_capability_library_api`、`tests.unit.test_capability_library_permission_matrix`，36 tests，0 failures / 0 errors。
- 全量后端：同一最终代码两次完整运行均通过。默认输出：12,329 tests，0 failures / 0 errors，114 skip 条目，413.953s；详细 `-v` 输出：12,329 tests，0 failures / 0 errors，114 skip 条目，410.188s，退出码 0。第二次完整运行使用重新创建的同一专用库，逐项记录了 skip 原因。
- `git diff --check`：通过。

### 全量 skip 原因

详细日志中的 114 条 skip 已逐项归类；本任务没有新增 skip。下面按原因合并，患者夹具标识不写入报告，日志中的缺失药物投影夹具文件标识也已脱敏。

| 数量 | 原因 |
| --- | --- |
| 61 | 既有额外数据库/临时表/隔离审计测试未开启对应 opt-in，或未提供其独立 DSN；包括 Library PR1、model-switch、liveness、KB repair 等。不是本任务专用 PG 不可用 |
| 12 | 已退役 Python Default Agent / 旧直接 Skill 操作契约；当前替代路径有其他测试 |
| 31 | 仓库外 `~/.yxdp2` 下的历史原始录制包缺失 |
| 2 | 私有真实药物投影夹具缺失 |
| 2 | 本沙箱无法读取 OS `ps lstart`，不能证明真实跨进程 receipt 绑定 |
| 1 | 私有历史证据未包含在源码仓库 |
| 1 | 外部真实模型 capture 原始包缺失；本任务不调用真实模型补齐 |
| 1 | 可选冻结 L7 快照未提供 |
| 1 | 可选 Node projection 未编译/指定 |
| 1 | 真实 sandbox image smoke 未开启对应 opt-in / Docker 镜像资源 |
| 1 | 本地真实数据 sanity 夹具缺失 |
| **114** | **合计** |

完整原因与对应测试名在 `backend-full-verbose.log`，原因汇总另存 `backend-skip-summary.md`。默认全量没有逐项 skip 信息，所以额外使用详细全量确认；不靠推测将 skip 算成通过。

较宽的 `npm run test:capability-center` 在未改动的 `frontend/src/lib/product-capabilities.test.ts:40` 失败：当前管理页面列表多了 `/vocabulary`，测试预期名单未包含它。前置 route-ledger 检查通过。本任务直接运行并通过了被该失败提前截断的相关能力库测试；没有声称整个 capability-center 聚合脚本通过，也没有为本任务改动无关目录名单。

最初本 worktree 没有 `frontend/node_modules`，前端命令不能解析依赖。按用户要求创建了指向主 checkout 既有 node_modules 的软链，没有 npm install，也未修改主 checkout 依赖。npm cache 指向本 worktree `.codex-out/npm-cache`。

全量后端仅以本 worktree `backend/` 为 cwd，解释器使用用户指定的既有 venv；专用库为 `workflow_ui_scroll_edit_20261006_test`，pycache 位于本 worktree `.codex-out/pycache`。测试 harness 在导入应用前设置 test mode/mock mode，禁读生产 env、阻止非本地网络并隔离生产 DB/Redis/Qdrant。中途版本的试跑及中断不作为最终全量通过证据；最终运行使用已定稿代码和重新创建的专用库。

证据日志在 `.codex-out/workflow-ui-scroll-edit/`：`tsc.log`、`frontend-workflow.log`、`frontend-capability.log`（包含上述无关失败）、`frontend-entry.log`、`frontend-focused.log`、`backend-targeted.log`、`backend-full.log`、`backend-full-verbose.log`。skip 来源检查另存 `backend-skip-audit.log`、`backend-runtime-skip-audit.log`、`backend-recording-skip-audit.log`；这些不是全量运行的替代。

## Claude 本机浏览器验收与截图

前提：确认浏览器所连接的前端和能力库 API 包含本分支改动。现有 `127.0.0.1:3000` 是真实运行中的主 checkout；未替换它的源码、启动或重启它。测试旧服务不能证明本分支修复。由 Claude 依照用户允许的本机运行方式验证该分支，并保存无患者信息的截图。

| 页面/操作 | 期望效果与应截图的部位 |
| --- | --- |
| `/skill-studio/ai-create?kind=workflow`，桌面约 1440×900 | 展开“仔细写是什么样子”，滚轮/触控板从顶部滚到“整理需求，先核对”，再滚回页头。截图顶部及底部按钮；不是仅在 textarea 内滚动 |
| `/skill-studio/ai-create?kind=skill`，同一视口 | 与 workflow 相同；两者都能完整到达底部，kind 只改变多步骤初始选择 |
| 上述两页，约 390×844 与 320px 窄屏 | 触摸/设备模拟拖动可上下滚动，需求内容、范例与底部按钮可到达，导航不吞掉滚动；长文本 textarea 不应成为唯一可滚动区域 |
| 使用纯测试说明点击“整理需求，先核对” | 长需求核对列表与底部确认按钮可滚动到达。不要点击会调用真实模型的“确认并生成”；草稿阶段若已有可安全展示的测试会话，检查其底部可达 |
| `/my-skills?kind=workflow`，本人普通 V2 草稿 | 有“继续编辑”，打开 `/skill-studio/flow/<id>?format=general_workflow_v2&version_id=<draft>`；URL 与卡片/API 版本相符 |
| 同页，本人已发布、无新草稿普通 V2 | 管理菜单有“编辑”，进入精确发布版本；显示不能原地修改和“用对话修改”路径。仅核对入口，不调用模型、不改真实发布版本 |
| 同页，管理员查看其他创建者的可见 workflow | 若有新草稿，可继续编辑该草稿；否则进入当前发布版本。普通成员不得获得他人草稿入口 |
| 同页，固定 PPI workflow | 卡片显示“查看”及“当前编辑器无法完整修改其步骤，只能查看”的说明，即使仍有“运行”；打开后是固定图，无修改/发布控件，固定节点和嵌套 body 保留 |
| 同页，共享/系统 V2，非创建者或 viewer | 有权限原因；查看页没有修改/发布控件。手改 URL 移除 `view=readonly` 也不能出现可编辑界面 |
| 同页，窄屏 | “运行”“查看”或“继续编辑”及原因不被裁切；可换行 |

截图仅证明所见布局；要同时记录页面版本/服务源码来源与真实滚动动作。不能用截图、静态断言或 mock DOM 测试宣称实际创建/保存/发布成功。

## 风险、Now / Later / Not needed

**Now：** 两个界面故障的最小修复、对应入口/权限/固定流程回归、tsc、全量后端、资源清理及 Claude 验收清单。

**Later：** Claude 完成本机实际滚动/窄屏截图；无关 `/vocabulary` 测试预期修正；单独审查需求卡 32,000 字符硬限制。若未来要直接编辑固定 PPI，应先提供能够完整表示其节点的表单，而非绕过现有只读保护。私有安装流程的 versions API 浏览权限也属于独立权限设计，本次不扩张。

**Not needed：** 新增滚动基础设施、重写创建流程、增加新编辑器、调用模型/大规模 benchmark、修改证据/发布门禁、放宽写权限、修改或重新导入真实 PPI、生产数据迁移、启动/重启主 checkout、提交/推送/合并。

剩余验证边界：本次没有现场浏览器截图或 live API 个别真实 workflow 的取证，根因依据是本分支代码、权限 owner 与合成/真实结构定义测试。用户报告的本机故障不是本次自行复现记录。固定节点覆盖与前端表单集合需保持一致，回归测试已覆盖该维护风险。

清理已完成：`DROP DATABASE workflow_ui_scroll_edit_20261006_test` 成功，查询 `pg_database` 确认剩余数量为 0；`.codex-out/pycache` 与本任务 `.codex-out/npm-cache` 均已删除。清理证据在 `.codex-out/workflow-ui-scroll-edit/cleanup.log`。原有 `.codex-out/codex.log` 与 `.codex-out/prompt.md` 保留。

READY
