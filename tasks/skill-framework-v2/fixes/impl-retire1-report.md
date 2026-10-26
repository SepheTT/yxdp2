# 第一批退场实现报告

日期：2026-10-16
工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-retire1`
分支：`chore/retire-legacy-batch1`
基线及当前 HEAD：`7ffa454279b8a1367dd36d75dc63dd93b61ba2d4`

## 完成条件与范围

目标：按用户本次决定，删除清单中的零引用代码、纯跳转旧页和指定旧测试/评测页面；现行共用能力保留，入口不能留下断链，旧评测不再有数据读写或启动建表路径。

复核链路：入口/组件 → 前端导入及 API 调用 → 后端路由 → 服务及表操作 → 专属测试。引用检查以当前代码为准；路由本身、它自己的测试、已授权一同下线的页面与导航不算必须保留的现行调用方。共用调用方单列在下方，不硬删。

本批只有当前工作区的文件改动。没有 add/commit/push/branch 等 Git 写操作，没有数据库查询、数据删除、服务启停或模型调用。未读取环境文件、secrets、现有 storage 或 Downloads；没有修改用户已有的未跟踪清单。没有改模型与端点配置。检查器、病历链路、工作流 v2、发布中心、内容发布、专业模式和 PPI 专用实现不在本次修改内。

## 删除项与引用复核

使用 `rg -n/-l`（grep 等价检查），限定 `frontend/src`、`frontend/package.json`、`backend/app`、`backend/tests`、必要的 `scripts`，排除环境文件和禁止目录；只查目标符号、导入路径、路由和表名，没有做全盘源码输出。

| 项目 | 删除前的复核概要 | 处理 |
|---|---|---|
| SkillStudioAdminActions | 自身及专属 DOM 测试，无页面导入；其测试还断言工作室首页不渲染它 | 组件、测试、测试登记一起删 |
| 旧 ChartSkillWorkbench | 精确旧名称无外部生产导入；现行带 id 页导入 ChartSkillWorkbenchV2 | 只删旧版，V2 保留 |
| Intent / ClinicalLogic / FactsContract / ReportDesign 面板 | 生产引用全部来自旧 ChartSkillWorkbench | 随旧工作台删 |
| ReasoningPolicyPanel | 无外部导入 | 删除 |
| SkillRunPanel / SkillRunBar / StructuredInputBar | 无外部生产导入；CaseSkillRunPanel 是另一独立组件 | 删除，后者不动 |
| SkillWorkspacePage | 仅 task-first-contract 源码断言，路由早已直接跳转 | 删除，并移除该陈旧断言 |
| PinnedSkillInputPanel | 只有专属 DOM 测试 | 组件与测试一起删 |
| FileBindingsPanel / DocumentSourceChunkDrawer | 无外部生产导入 | 删除 |
| DefaultAgentResultCard | 只有专属测试 | 组件、测试、test:artifacts 登记一起删 |
| ui/multi-select；use-reviews / use-skills / use-kb | 导入路径无生产调用方 | 删除 |
| skill_studio.py.bak | 无模块导入，是已纳入版本管理的旧备份 | 删除 |
| writing.py；写作草稿 API | 后端只有 main 注册；前端三个草稿函数无调用。streamWritingCompose 也无调用且指向同一个已删路由 | 路由、注册、全部旧写作客户端函数及专属类型删除 |
| agent_workspace_v1 / work_context_v1 | config、features、前端类型/默认值/失败策略是声明与转发，未找到现行功能消费 | 删除这些声明，更新部署开关测试的字段清单 |
| reviews 四个 410 端点 | 无现行前端调用；仅旧兼容测试覆盖。POST 根路径、POST /batch、POST /{run_id}/retry、GET /{run_id}/progress 都恒返回 410 | 删除四端点及只供它们使用的请求类型导入；改测无路由，验证 405/404 |
| /reviews 四页、/writing、/agents 根页、/skill-run/[skillId]、/skills/[skillId]/workspace | 逐页核对，都是 redirect 包装页 | 删除八页及对应 compatibility 注册项 |
| /sandbox；/skill-packages 两页 | 页面的导航引用也在本次明确下线范围内 | 删除三页和所有生产前端直达链接，保留共用 API，见下表 |
| GET /skills/packages；list_skill_packages；前端 listSkillPackages | 前端只用于已删的包列表页；后端列表 helper 只供这个端点与专属单测使用 | 一起删除，移除 helper 专属测试 |
| /skill-studio/eval 三页、EditorHeader 评测按钮 | 评测客户端函数仅被这三页调用；跳转 builder 仅被旧评测页、按钮及测试使用 | 页面、按钮、API/类型、专属跳转 builder 及断言一起删 |
| skill_eval 路由与服务（含 improve_skill） | 除 main 注册/退出清理、专属评测路由和测试外，没有其他生产代码导入服务；没有其他功能调用 improve_skill | 路由、服务、执行器清理注册及两份专属后端测试一起删；移除 ECL 集成测试中唯一的旧评测 clone 用例 |
| 评测表残留路径 | skill_service.delete_skill 原有 5 条删除；cleanup_test_skills 原有 2 条计数查询；database_pg 原有 5 表声明和 1 条启动 ALTER | 全部移除；没有执行脚本/DDL，也没有 DROP TABLE |

末次扫描：上述前端零引用符号、旧写作函数和两个开关在生产代码与测试登记中均为 0 命中；5 个旧评测表名在 `backend/app` 与 `scripts` 中为 0 命中。一般试跑的 `eval_skill` 属于现行工作室，保留。`bootstrap.py` 与 `general_task_service.py` 中仍有提及旧文件名的历史注释，不是导入或表访问路径。

## 入口修改

- `/skill-studio/flow` 现在跳转 `/skill-studio/create?mode=workflow`。
- `/skill-studio/prompt` 现在跳转 `/skill-studio/create`。
- 能力库工具菜单移除包页面、沙箱测试、类型治理、能力目录、临床方法创建。该组件本来就没有直接指向 `/skill-studio/chart` 的入口；未增加入口。
- 旧侧栏移除旧 prompt/flow/chart 新建页、包页面、沙箱测试及三项旧治理入口；首页移除沙箱测试。
- 能力管理、仓库导入、市场管理、编辑器包来源卡片中的包页面链接一起清理。包来源信息保留为文字，避免断链。
- 路由注册表删除 14 个已不存在的页面条目；保留的智能体详情页改挂能力库作为父项。
- 路由登记检查忽略工作区中已经删除的 index 旧页，因本次禁止 git add。仍检查真实页面、存活的受管页面和注册表一致：63 = 63 = 63。

## 保留项及原因

| 保留项 | 现场依据 / 原因 |
|---|---|
| `/agents/[skillId]` 及其 API | 实际包含加载、详情展示和运行入口，不是纯跳转；它调用 getAgentCatalogDetail。用户要求删除的 `/agents` 根跳转页已删 |
| `/skill-studio/flow/[skillId]`、`prompt/[skillId]`、`chart/[skillId]` | 用户明确要求留到数据清理之后；仍有现行旧技能编辑派发 |
| chart、nl-author、type-registry、capability-catalog 页面代码 | 本次只隐藏指定入口，未授权删除这些页面或其后端 |
| sandbox 路由、上传和服务 | createSandboxRun / uploadSandboxFiles 仍被 skill-assets 内容发布、SandboxGatePanel、ChartSkillWorkbenchV2 调用。删除旧测试页不等于删除现行发布验证 |
| 包详情 / 文件列表 / 文件读取 / materialize / 导入接口与服务 | getSkillPackage 被 SkillEditorPage、InlineSkillEditor 使用；listSkillPackageFiles / readSkillPackageFile 被 ChartSkillWorkbenchV2、SkillResourcesOverviewPanel 使用；materializeSkillPackage 被现行工作室 import 页使用 |
| reviews 其他端点 | 本次只删四个恒 410 入口；详情、证据预览、导出、审批等未扩大删除 |
| 数据库中的旧评测表和历史数据 | 本批没有操作数据库。只停止代码访问/自动建表，交给 Claude 按单独授权清理数据。没有新增删表迁移 |
| 当前试跑与其他评测机制 | skill_studio 的 eval_skill、TrialPanel/TrialCompare 等不是被删除的旧 skill_eval 服务，照常保留 |

## 验证结果

### 后端

使用离线 wrapper 执行真实 unittest 用例：跳过仓库测试引导器的自动建库/启动 Redis步骤，显式开启测试/mock 标志，禁止网络与数据库连接；审计钩子禁止打开环境文件、secrets、storage、Downloads。main 加载时关闭 FEATURE_SKILL_STUDIO，避免要求生产凭据；工作室函数用例照常直接测，新增测试检查旧模块已经不存在。没有执行 FastAPI startup/lifespan。

最终 **81 项：75 通过，6 项原有 skip，0 失败、0 错误**。

执行范围：

- test_reviews_api_compat（含四个旧端点未注册检查）
- test_reviews_auth
- test_review_evidence_preview_api
- test_skill_studio_api
- test_feature_flag_contract
- test_feature_flag_deployment_wiring 的 test_backend_defaults_match_release_status
- test_skill_delete_api
- test_skill_package_service
- test_skill_package_read_path
- 新增 test_retire_legacy_routes（main 路由、已删模块、开关、启动 metadata 四项检查）

6 个原有 skip 均来自 test_skill_studio_api，原因是更早已退场的直接创建/编辑工具契约；不是本批新增 skip。

受影响 Python 文件另经 AST 语法解析。新增路由测试实测旧写作/评测/包列表入口缺席，共用 sandbox/包详情入口存在；评测表也不再进入启动 metadata。

### 前端

- `npm run test:table-review`：原命令尝试执行，被沙箱禁止 tsx 创建 IPC 管道（listen EPERM）。随后将命令中的 tsx 换成 `node --import tsx`，逐一执行完全相同的 9 个测试文件：全部通过，未改生产逻辑或测试断言来绕过沙箱。
- 能力库/路由登记/侧栏/受影响 DOM、现行详情/运行展示、工作室导航和 task-first 共 **33 个测试文件全部通过**（包含以上 9 个）。能力库动作 DOM 测试的旧入口断言按此次下线决定更新，另断言这 6 类旧链接都不出现。
- `node node_modules/typescript/bin/tsc --noEmit`：最终通过，退出码 0。
- `npm run build`：通过，退出码 0，51/51 静态页面生成完成。构建预加载钩子禁用 Next 环境文件加载，文件保护钩子拒绝打开环境文件；未读取本机凭据。只有既有 Browserslist 数据过期与 SWC 提示。
- 路由登记：`node --import tsx scripts/check-product-capability-registry.ts` 通过，63 个真实页面 = 63 个存活受管页面 = 63 个登记路由。
- `git diff --check` 通过。

33 文件清单：

- `src/components/skill-run/TableReviewItemSplit.dom.test.tsx`
- `src/components/skill-run/TableReviewToolInputs.dom.test.tsx`
- `src/components/skill-editor/workflow-mode/v2/table-review-call-skill.dom.test.tsx`
- `src/components/skill-run/UserTableReview.dom.test.tsx`
- `src/components/skill-run/BatchReviewUX.dom.test.tsx`
- `src/components/skill-run/UserTableReviewSummary.dom.test.tsx`
- `src/components/skill-run/CheckRunnerReport.dom.test.tsx`
- `src/components/skill-run/CheckRunnerSummary.dom.test.tsx`
- `src/components/skill-run/CheckRunnerIssuesOnly.dom.test.tsx`
- `src/components/skills/SkillDetailPage.dom.test.tsx`
- `scripts/check-product-capability-registry.ts`
- `src/lib/product-capabilities.test.ts`
- `src/lib/feature-flag-policies.test.ts`
- `src/lib/capability-library-presenter.test.ts`
- `src/lib/capability-route-compat.test.ts`
- `src/lib/home-capability-links.test.ts`
- `src/lib/capability-target-copy.test.ts`
- `src/components/capabilities/CapabilityLibraryPage.test.tsx`
- `src/components/capabilities/CapabilityLibraryPage.actions.dom.test.tsx`
- `src/app/(admin)/platform-config/ManagementCenterSections.dom.test.tsx`
- `src/app/(admin)/library/LibraryGovernanceActions.dom.test.tsx`
- `src/components/layout/sidebar-data.test.ts`
- `src/components/layout/nav-group.test.ts`
- `src/lib/skill-launch.test.ts`
- `src/lib/agent-catalog-presenter.test.ts`
- `src/components/skill-run/runExecutionTimeline.test.ts`
- `src/components/skill-run/RunWorkbench.dom.test.tsx`
- `src/components/skill-run/SkillRunDetailPage.summary.dom.test.tsx`
- `src/components/capabilities/CapabilityLibraryPage.delete.dom.test.tsx`
- `src/lib/skill-studio-navigation.test.ts`
- `src/lib/skill-studio-ai-create-visibility.test.ts`
- `src/components/chat/task-first-contract.test.ts`
- `src/components/layout/sidebar-flag-wiring.test.tsx`

### 未运行项和边界

- 未运行任何数据库集成测试，包括 test_ecl_column_plumbing 的剩余用例；本次删除的旧 eval clone 用例已移除，没有假称该模块跑过。
- 未运行完整后端测试引导/全套测试：引导器会建库并初始化表，不符合本次禁止数据库访问的限制。以上 81 项是离线执行结果，不代表数据库验收。
- 未运行 feature_flag_deployment_wiring 中读取环境样例/生产模板或完整部署配置的 3 项测试，以遵守禁止读取环境文件及敏感源码行的限制。
- 原版 npm/tsx 管道的沙箱执行失败如上；同一组测试通过 node loader 执行成功。没有浏览器人工验收、服务启动、外部调用方盘点或部署验收。

## 后续边界

- Now：本批代码退场、引用闭合及离线验证已完成。
- Later：Claude 清理旧评测历史数据；若现有数据库仍有 skill_eval_cases / skill_eval_iterations 指向 skills 的外键及关联记录，须先清理子记录再删其所属技能，否则既有外键仍可能拒绝删除。本次没有查库确认这些记录是否存在。旧编辑页在数据清理后再退场。
- Not needed：本批不需要新增服务、通用兼容层、模型调整或删表迁移。

## 行数统计与逐文件删除清单

按当前工作区对 HEAD 的 `git diff --numstat`（不含报告和用户原有清单）：82 个已有文件变更，新增 45 行、删除 11294 行；新增路由回归测试 32 行。代码/测试合计新增 77 行、删除 11294 行，净减少 11217 行。

其中整文件删除 42 个，共 9529 行；其余删除来自客户端函数、路由、建表声明、开关、入口及专属断言。

| 完整删除文件 | 原行数 |
|---|---:|
| `frontend/src/app/(admin)/skill-studio/SkillStudioAdminActions.tsx` | 52 |
| `frontend/src/app/(admin)/skill-studio/SkillStudioAdminActions.dom.test.tsx` | 97 |
| `frontend/src/components/chart-skill/ChartSkillWorkbench.tsx` | 377 |
| `frontend/src/components/chart-skill/IntentPanel.tsx` | 51 |
| `frontend/src/components/chart-skill/ClinicalLogicPanel.tsx` | 37 |
| `frontend/src/components/chart-skill/FactsContractPanel.tsx` | 385 |
| `frontend/src/components/chart-skill/ReportDesignPanel.tsx` | 299 |
| `frontend/src/components/chart-skill/ReasoningPolicyPanel.tsx` | 36 |
| `frontend/src/components/skill-run/SkillRunPanel.tsx` | 175 |
| `frontend/src/components/skill-run/SkillRunBar.tsx` | 101 |
| `frontend/src/components/skill-run/StructuredInputBar.tsx` | 43 |
| `frontend/src/components/skill-run/SkillWorkspacePage.tsx` | 224 |
| `frontend/src/components/skill-run/PinnedSkillInputPanel.tsx` | 94 |
| `frontend/src/components/skill-run/PinnedSkillInputPanel.dom.test.tsx` | 22 |
| `frontend/src/components/skill-editor/FileBindingsPanel.tsx` | 220 |
| `frontend/src/components/document-distillation/DocumentSourceChunkDrawer.tsx` | 223 |
| `frontend/src/components/chat/DefaultAgentResultCard.tsx` | 227 |
| `frontend/src/components/chat/DefaultAgentResultCard.test.tsx` | 165 |
| `frontend/src/components/ui/multi-select.tsx` | 186 |
| `frontend/src/hooks/use-reviews.ts` | 21 |
| `frontend/src/hooks/use-skills.ts` | 27 |
| `frontend/src/hooks/use-kb.ts` | 9 |
| `backend/app/api/v1/skill_studio.py.bak` | 1021 |
| `backend/app/api/v1/writing.py` | 184 |
| `backend/app/api/v1/skill_eval.py` | 253 |
| `backend/app/services/skill_eval_service.py` | 1187 |
| `backend/tests/unit/test_skill_eval_service.py` | 882 |
| `backend/tests/unit/test_skill_eval_api_payload.py` | 27 |
| `frontend/src/app/agents/page.tsx` | 11 |
| `frontend/src/app/skill-run/[skillId]/page.tsx` | 11 |
| `frontend/src/app/skills/[skillId]/workspace/page.tsx` | 10 |
| `frontend/src/app/(reviewer)/writing/page.tsx` | 7 |
| `frontend/src/app/(reviewer)/reviews/page.tsx` | 5 |
| `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx` | 9 |
| `frontend/src/app/(reviewer)/reviews/batch/page.tsx` | 5 |
| `frontend/src/app/(reviewer)/reviews/new/page.tsx` | 5 |
| `frontend/src/app/(admin)/skill-studio/eval/[skillId]/page.tsx` | 650 |
| `frontend/src/app/(admin)/skill-studio/eval/[skillId]/benchmark/page.tsx` | 468 |
| `frontend/src/app/(admin)/skill-studio/eval/[skillId]/iterations/[iterationId]/page.tsx` | 611 |
| `frontend/src/app/(admin)/skill-packages/page.tsx` | 327 |
| `frontend/src/app/(admin)/skill-packages/[packageId]/page.tsx` | 448 |
| `frontend/src/app/(admin)/sandbox/page.tsx` | 337 |

## 本次离线执行命令

后端 wrapper 为 `/tmp/retire1_backend_tests.py`，日志 `/tmp/retire1-backend-final.log`；该 wrapper 只用于这次受限验证，未接入产品或修改仓库测试基础设施。前端逐文件执行日志汇总 `/tmp/retire1-frontend.log`，动作 DOM 复跑 `/tmp/retire1-fe-actions.log`；最终类型检查、路由登记、构建分别在 `/tmp/retire1-tsc-final.log`、`/tmp/retire1-ledger-final.log`、`/tmp/retire1-build.log`。这些是本次临时证据，报告已记录结果，不依赖临时文件长期存在。

后端精确模块与隔离方法在上文列出；前端测试统一执行 `cd frontend && node --import tsx <上述测试文件>`。构建使用 `/tmp/retire1-next-noenv.cjs` 预加载保护钩子；没有为了验证修改环境文件。

READY
