# 能力运行与结果页改造：第 2 批报告

日期：2026-10-26。工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-runui2`。分支：`feat/run-ui-batch2`。基线及 HEAD：`937523fb9e1b894107068ce25ef14ad4d71684d2`。

已实现本批的我的能力、普通运行页、病历选择弹窗、预选迁移、入口统一与旧技能对话页退场。浏览器和真实模型运行未执行，由下方 Claude 清单复核。结果详情、AuthorResult、执行过程和多份结果页留在第 3 批。

完整读取了 plan v2、batch1-report、codex-verify-v1 的入口/退场清单及 Main、Run、Picker 三份设计源文件，并读取 Skill 创建协议；沿已确认方案接线，没有创建或改写业务技能。未读取环境或密钥文件，未安装依赖，未写业务库，未访问中间机/验证机，未调用供应商，未提交、推送或切换分支。测试使用仓库隔离引导、测试 PostgreSQL 与私有 Redis；未修改主仓文件。

## 完成情况与锚点

锚点均相对本 worktree 根目录。

| 项目 | 完成情况 | 锚点 |
|---|---|---|
| 我的能力 | 标签为“全部 / 技能 / 流程”；页头保留“能力管理工具”和“去创作中心创建”；卡片正面只有“详情”“运行”，编辑/分享/归档/删除等进入菜单。显示处理对象及已发布版本标签。 | `frontend/src/components/capabilities/CapabilityLibraryPage.tsx:216,249,397,412` |
| 处理什么 | 使用第 1 批的 processing_targets；新增服务端 processing_target 参数，在统计和分页之前筛选，避免只筛当前页。 | `backend/app/api/v1/capability_library.py:43`；`backend/app/services/capability_library_service.py:711` |
| 运行布局 | 普通技能与作者流程统一为能力页头 → 第 1 步选择/填写材料 → 第 2 步开始运行；显示说明、发布版本和“看说明”。普通页已删除 overview、准备卡、诊断、对话按钮及内嵌结果/轮询。 | `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:33,47,179` |
| 单份/多份病历 | 同一选择区；显示份数、日期范围、医院/来源、前 5 个名字、跑过数量；最多 300。1 份调用单份接口，多份调用现有 createBatchCheck，由后端选择壳。 | `UnifiedSkillRunPage.tsx:154,160`；`RecordPicker.tsx:138`（以上位于 `frontend/src/components/skill-run/`） |
| 病历弹窗 | 搜索、医院/来源、就诊日期、只看能运行、跑过没有均走扩展后的 encounters API；显示最近运行时间和结论；整理中的病历禁选。支持跨页保留、本页全选和 ids_only 全选。 | `frontend/src/components/skill-run/RecordPicker.tsx:19,56,91` |
| 全选计数 | 展示接口 total/selectable_count/returned_count；超过 300 明示截断，已选项合并去重，取消不提交临时选择。全选摘要通过分页列表的批量最近运行投影补齐，没有逐行调用运行历史接口。 | `frontend/src/components/skill-run/RecordPicker.tsx:91` |
| 表格运行 | 有登记壳的单份技能直接显示 TableReviewPrepare；保留上传、列对应、分组、预览、material_hash 和确认失效机制，第 2 步提交表格壳。对话 file_id 可带入。 | `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:107`；`TableReviewPrepare.tsx:43,124` |
| 表格精确版本 | 运行配置按登记的壳技能查找已发布版本，复用第 1 批唯一分类器，确认冻结的单份身份完全匹配，再检查运行权限；支持旧登记缺少壳版本号，找不到合格壳时明确阻止运行。 | `backend/app/services/skill_run_service.py:334,458` |
| 文字/文件/流程 | 按 input_schema 或流程开始字段渲染；流程文件逐字段绑定；保留精确版本、对话附件，以及单份病历补充资料和院内数据刷新门禁。 | `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:109,189` |
| 提交跳转 | 单份、病历多份、表格、文字和作者流程成功后统一 push 到 `/skill-runs/{run_id}`；运行维护的 503 仍进入维护页。 | `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:170` |
| 病历预选 | 接收详情页 encounter_id/record_version_id 和中心 batch_selection；校验上限、结构和固定版本 readiness；补齐摘要，不消费存储，刷新页面仍可恢复。 | `frontend/src/components/skill-run/run-preselection.ts:7,18`；`UnifiedSkillRunPage.tsx:80` |
| 入口统一 | 第 1 批 helper 已完成 chat/general_run 回退迁移，本批验证其消费者并补上对话旧 URL 归一、缺失精确版本和附件参数保留。 | `frontend/src/lib/skill-launch.ts:15`；`frontend/src/components/chat/capabilitySelection.ts:248` |
| 管理员试跑迁移 | 固定病历批量草稿仍可能需要发布证明；试跑入口迁到现有流程查看/发布区，复用新弹窗和原 trial=true 接口，并确认服务端选中的草稿版本。 | `frontend/src/components/skill-editor/workflow-mode/v2/GeneralWorkflowV2EditorPage.tsx:658`；同目录 `RecordBatchTrialPanel.tsx:13` |
| Later 提醒 | 已加入用户指定的“病历批量壳不能随内容运输，上两机前提醒”原文。 | `tasks/skill-framework-v2/run-ui-2026-10-26/plan.md:52` |

以下现有入口已经通过统一 helper，无需重复改写：`SkillDetailPage.tsx:212`、`useUnifiedSearch.ts:51`、`app/agents/[skillId]/page.tsx:156`。原详情/中心的参数生产者也继续复用：`app/skills/[skillId]/run/page.tsx:17`、`BatchRecordLaunch.tsx:26`；本批迁移它们的消费端。

## 文件清单及原因

### 生产文件与配置

| 文件 | 原因 |
|---|---|
| `frontend/src/components/capabilities/CapabilityLibraryPage.tsx` | 按 Main 设计调整标签、筛选、卡片与菜单。 |
| `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx` | 用两步运行表单替换普通技能/流程的旧配置和内嵌结果布局。 |
| `frontend/src/components/skill-run/CaseSkillRunPage.tsx`（新增，提取） | 保留范围外 case 工作台的原布局、准备投影、可选范围与诊断。 |
| `frontend/src/components/skill-run/RecordPicker.tsx`（新增） | 实现病历弹窗、全选、临时选择和紧凑摘要。 |
| `frontend/src/components/skill-run/run-preselection.ts`（新增） | 集中读取和校验详情/中心的预选，补齐固定版本与摘要。 |
| `frontend/src/components/skill-run/TableReviewPrepare.tsx` | 增加 preparationOnly，使确认后的材料交给第 2 步提交，且换文件/版本时清除旧确认。 |
| `frontend/src/components/chat/capabilitySelection.ts` | 对话手工交接保留版本、附件及表格入口，并归一旧技能 chat 地址。 |
| `frontend/src/components/skill-editor/workflow-mode/v2/GeneralWorkflowV2EditorPage.tsx` | 在现有草稿查看/发布区接入管理员病历批量试跑。 |
| `frontend/src/components/skill-editor/workflow-mode/v2/RecordBatchTrialPanel.tsx`（新增） | 承接被删除 launcher 的管理员 trial 用途。 |
| `frontend/src/lib/api.ts` | 补齐本批 DTO、encounters 筛选/全选客户端，并删除 resolvePinnedSession。 |
| `frontend/src/lib/product-capability-registry.json` | 随物理页面删除旧技能 chat 路由登记。 |
| `frontend/package.json` | 增加可重复执行的 test:run-ui-batch2 命令。 |
| `backend/app/api/v1/capability_library.py` | 接收“处理什么”筛选参数。 |
| `backend/app/services/capability_library_service.py` | 在计数前按处理对象筛选，并返回运行版本标签。 |
| `backend/app/services/skill_run_service.py` | 返回页头说明、发布状态及经过资格/权限检查的精确表格壳。 |
| `backend/app/api/v1/chat.py` | 仅删除 pinned-sessions/resolve 路由及独占导入。 |
| `backend/app/schemas/chat.py` | 删除无人消费的 ResolvePinnedSessionRequest。 |
| `scripts/build_runtime_capability_catalog_policy.py` | 在现有 REMOVED_CODE_KEYS 中登记 agents.skill_chat 退场，保留冻结目录及策略产物。 |
| `tasks/skill-framework-v2/run-ui-2026-10-26/plan.md` | 补充指定的内容发布运输 Later 提醒。 |
| `tasks/skill-framework-v2/run-ui-2026-10-26/batch2-report.md`（新增） | 保存本批证据、命令、边界和界面复核清单。 |

### 测试文件

| 文件 | 原因 |
|---|---|
| `backend/tests/unit/test_run_ui_batch2.py`（新增） | 覆盖计数前筛选、配置投影、精确表格壳/权限、路由退场和新 DOM 测试。 |
| `backend/tests/unit/test_chat.py` | 只删除已退场 resolve endpoint 的独占测试类，保留其余对话保护测试。 |
| `frontend/src/components/skill-run/RunEntry.batch2.dom.test.tsx`（新增） | 8 组真实组件 DOM 测试覆盖本批输入、选择、交接、跳转和管理员试跑。 |
| `frontend/src/components/skill-run/PatientRecordRun.dom.test.tsx` | 将病历入口/预选/补充资料/刷新断言迁到新页，保留全部报告与引用保护断言。 |
| `frontend/src/components/skill-run/UnifiedSkillRunPage.workflowV2.dom.test.tsx` | 更新两步布局和按钮断言，继续验证流程自己的字段、必填项与精确版本提交。 |
| `frontend/src/components/skill-run/UnifiedSkillRunPage.result-surface.test.ts` | 将旧内嵌结果映射断言替换为跳转及旧表面退场检查。 |
| `frontend/src/components/skill-run/TableReviewToolInputs.dom.test.tsx` | 更新正式运行按钮和 DOM 环境，保留创作试跑、列默认值、覆盖、旧数据和附件交接检查。 |
| `frontend/src/components/patient-records/RecordReadiness.dom.test.tsx` | 用新运行页验证预选不可运行版本不能提交，保留病历中心 readiness 保护。 |
| `frontend/src/components/capabilities/CapabilityLibraryPage.actions.dom.test.tsx` | 验证新创建入口、菜单编辑、处理对象与类型标签，保留角色/开关/受管能力限制。 |
| `frontend/src/components/capabilities/CapabilityLibraryPage.test.tsx` | 更新创作入口文案合同。 |
| `frontend/src/components/chat/ChatView.capabilitySelection.test.ts` | 更新旧手工地址的运行页断言，保留 fresh 交接、权限与附件/版本保护。 |
| `frontend/src/components/chat/ChatView.first-send.dom.test.tsx` | 改从历史对话页直接进入，保留既有 pinned 首发、重试及 fresh/new 测试。 |
| `frontend/src/components/chat/agentActivity.test.ts` | 将普通能力交接夹具更新为 run_page 合同。 |

## 删除项与共享保留项

删除了 3 个生产文件，删除前已查消费者：

- `frontend/src/app/skills/[skillId]/chat/page.tsx`：旧手工入口适配页退场；物理路由和登记同时删除，旧地址预期返回 404。
- `frontend/src/components/skill-run/BatchEncounterSelector.tsx`：由新弹窗替代；其最后一个生产消费者是旧 launcher。
- `frontend/src/components/skill-run/BatchCheckLauncher.tsx`：正式单份/多份合并到新运行页，管理员用途迁到创作区，中心预选已迁移。

同时删除前端 resolvePinnedSession、后端 POST `/chat/pinned-sessions/resolve`、请求 schema 和它唯一的专属测试；普通运行页的内嵌结果、activeRunId 状态及 progress 轮询不再存在。

| 保留项 | 现场消费者与原因 |
|---|---|
| `EncounterSelector` | `authoring-v3/TrialCompare.tsx:212` 实际使用，`TestRunner.tsx:36` 使用类型；创作试跑仍需要单份固定版本选择。 |
| `TableReviewPrepare` | `authoring-v3/TrialPanel.tsx:124`、`ContentGeneralValidation.tsx:80` 仍使用；默认行为保留。 |
| `DebugInfoPanel` | `general-tasks/page.tsx:399` 和范围外 case 工作台仍使用。 |
| `SkillOverviewPanel` 与 `skillOverview.ts` | 提取后的 `CaseSkillRunPage.tsx:1639` 仍是生产消费者；按“case 保持原样”保留，普通新运行页没有调用。 |
| 结果渲染器、RunWorkbenchShell、RunExecutionLog、AuthorResult 与两种批量 Summary | 详情页和试跑仍使用，属于第 3 批的展示改造边界。 |
| pinned fresh/new、历史对话和 pinned 执行 | fresh/new 路由保留；当前源码的执行函数名为 `_handle_pinned_skill_turn`，对应方案所说的 pinned 技能流式执行用途，未删除。 |
| `chat_service.resolve_pinned_session`、`patient_record_chat` | new 接口及病历问答/对话交接仍有消费者，未随旧页面删除。 |

## 实际验证

### 后端

首轮在 worktree 根执行：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
```

结果：`Ran 14409 tests in 1051.004s; FAILED (failures=4, skipped=106)`，退出码 1。除两个允许的基线方法产生的 3 条失败外，新增失败为：

`backend.tests.unit.test_runtime_capability_catalog.PolicyTests.test_all_registered_keys_are_covered_and_new_keys_fail`。

根因是物理路由和前端登记已退场，冻结历史目录与当前代码做差时，REMOVED_CODE_KEYS 缺少 `frontend_navigation/agents.skill_chat`。已补现有显式退场清单；没有修改冻结快照、策略产物或删除保护断言。

随后执行：

```bash
python3 scripts/build_runtime_capability_catalog_policy.py --check
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_run_ui_batch2 backend.tests.unit.test_runtime_capability_catalog backend.tests.unit.test_chat backend.tests.unit.test_skill_run_service.TestRunConfigV2 backend.tests.unit.test_capability_library_service backend.tests.unit.test_run_ui_batch1 -v
```

结果：目录产物校验 `verified`；定向 **149 项通过，0 failures、0 errors，8.164 秒**。包含本批 5 项、现有 chat 保护、配置投影、列表与第 1 批回归，DOM 子进程也真实执行。日志：`/tmp/runui2-backend-targeted.log`。

第二轮执行同一全量命令：`Ran 14414 tests in 1071.057s; FAILED (failures=4, skipped=106)`，errors=0，退出码 1。日志：`/tmp/runui2-backend-full-final.log`。目录退场用例已通过；除基线的 3 条记录外，新增失败为：

`backend.tests.unit.test_authoring_form_trial_frontend.AuthoringTrialFrontendTests.test_trial_panel_reload_restores_confirmed_mapping_dom`。

这是本批真实回归：给新运行页清空旧确认的初始化回调也作用到了共享创作试跑，使恢复的列对应被作废。已将初始化清空限定为 `if (preparationOnly)`，保留原保护断言和创作默认行为。

修复后执行收尾复验：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_run_ui_batch2 backend.tests.unit.test_runtime_capability_catalog backend.tests.unit.test_chat backend.tests.unit.test_skill_run_service.TestRunConfigV2 backend.tests.unit.test_capability_library_service backend.tests.unit.test_run_ui_batch1 backend.tests.unit.test_authoring_form_trial_frontend -v
```

**151 项通过，0 failures、0 errors，11.899 秒**；原失败的试跑 DOM 16 项全部通过，saved-version transport 6 项也通过，本批 DOM 和 case 范围保护同时通过。日志：`/tmp/runui2-backend-closure.log`。本批新增失败均已修复并以原用例闭环；两次全量之后采用定向收尾，没有声称第三次全量已通过。

允许保留的两个基线方法：

1. `backend.tests.integration.test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool`：两个 subTest；产品分别为 `缺货药注射液 / OTHER`、`无关药片 / REQUEST`，原预期 `label_catalog_identity_incomplete`，实际 `label_unconfirmed`。
2. `backend.tests.unit.test_chat_reference_retrieval.TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope`：原断言未包含实际额外的 `file_ids=['ref-1']`。

上述基线断言未修改；没有将本批新增失败豁免为基线。当前未关闭的已知失败仅为这两个基线方法。

### 前端

在 `frontend` 实际执行以下命令，均有完整日志：

```bash
npx tsc --noEmit -p .
NEXT_TELEMETRY_DISABLED=1 npm run build
npm run test:run-ui-batch2
npm run test:capability-center
npm run test:patient-records
npm run test:workflow
node --import tsx src/components/chat/agentActivity.test.ts
node --import tsx src/components/skill-editor/workflow-mode/v2/WorkflowV2LibraryEntry.dom.test.tsx
node --import tsx src/components/capabilities/CapabilityLibraryPage.actions.dom.test.tsx
npm run test:route-ledger
```

| 验证 | 最终结果 |
|---|---|
| TypeScript | 退出码 0，无类型错误。 |
| 生产构建 | 退出码 0，产物为 `.next-build`；未安装依赖。 |
| 本批专项 | 7 个测试脚本通过；其中新增 DOM 8 组、流程 DOM 7 项、入口 helper 6 项均 0 失败，病历/交接/首发保护脚本也通过。 |
| 能力中心 | 20 个测试脚本/检查通过，包含技能详情 DOM 34 项、菜单、权限、删除保护和现有结果页回归；0 个失败脚本。 |
| 病历 | 27 个脚本通过，包含迁移后的预选/刷新及 readiness 3 项；0 个失败脚本。 |
| 流程 | 含子命令共 55 个脚本通过，覆盖表格、创作试跑、内容验证与作者结果；0 个失败脚本。 |
| 交接活动 | agentActivity 29 项通过。 |
| 固定流程查看/发布 | 11 个场景通过；新管理员试跑另由新增 DOM 第 8 组验证。 |
| 路由登记 | `52 physical = 52 tracked = 52 registered routes`。 |
| 静态检查 | `git diff --check` 与修改的 Python 文件 AST 解析通过。 |

各套件采用不同计数方式，上表的“脚本数”“用例数”“场景数”没有相加成虚假的总用例数。命令确实运行了现有结果测试，但没有改第 3 批生产文件。

早期回归曾因旧路由登记、两处测试环境缺少 `self`、旧按钮名断言失败，均已修复后重跑通过；没有将它们列为基线豁免。构建仅有现有 Browserslist 数据过期及 SWC 配置提示，未安装或更新依赖。

前端日志：`/tmp/runui2-tsc-final.log`、`/tmp/runui2-build-final.log`、`/tmp/runui2-batch2-suite.log`、`/tmp/runui2-capability-suite.log`、`/tmp/runui2-patient-suite-final.log`、`/tmp/runui2-workflow-suite.log`、`/tmp/runui2-agentactivity.log`、`/tmp/runui2-author-entry.log`、`/tmp/runui2-cards-final.log`、`/tmp/runui2-ledger-final.log`。

## Claude 界面复核清单

本节是待执行清单，不是已通过的浏览器证据。请在允许业务运行的本机环境，以普通成员为主，管理员仅用于最后的草稿试跑；记录实际 URL、返回 run_id 和可见结果。

1. **我的能力**：打开 `/my-skills`，依次点“全部 / 技能 / 流程”；应看到中文标签、技能/流程类型及处理对象。自动批量壳不单独上架，“绑定资料分段整理”仍显示为流程。页头没有“创建能力”，有“去创作中心创建”；卡片正面只有“详情”“运行”。点 `···`，应在有权限时看到编辑/分享/归档/删除；点击编辑进入原精确编辑地址。切换“处理什么”，翻页后筛选及总数仍一致。
2. **糖皮质激素，1 份**：点该能力“运行”；应看到名称、说明、发布版本、“看说明”和两步表单，没有技术准备区、诊断区或病历通用输入框。选 1 份可运行病历并确定；显示 1 份摘要。点“开始运行”，应跳 `/skill-runs/{run_id}`，创建的是单份运行；运行页没有内嵌结果。
3. **糖皮质激素，3 份**：返回运行页选 3 份；应显示份数、就诊时间范围、医院、名字及跑过数量，按钮为“开始运行（3 份）”。提交后进入同一路径形式的批量父运行详情，现有结果页能逐份打开；在“运行记录”能找回。仅核验接线，不把第 3 批尚未改造的结果布局判为本批已完成。
4. **弹窗五类筛选**：分别输入姓名/病案号、选择医院/来源、选最近 7 天/30 天及自定义起止日期、切换“只看能运行的”、切换“跑过没有”。每次应显示对应服务端结果；修改筛选回到第一页。已跑记录显示“这个能力最近一次：时间 · 结论”，未跑显示“没跑过”；关闭 readiness 筛选后，整理中的病历应可见但禁选并说明原因。
5. **弹窗翻页/全选/取消**：选中本页几份，翻页再返回，应保持勾选；点“全选本页”只改本页。点“把筛选出来的 N 份全部选上”，核对总匹配、可运行、接口返回和新增数量；超过 300 时最多 300 且明确提示。确定后运行页最多列 5 个名字与“等 N 份”。再次打开修改后点取消，主页面选择不变；弹窗/页面“清空”均有效。
6. **病历详情预选**：从病历详情选定某一版本，点运行能力；URL 应带 encounter_id、record_version_id 和技能版本。新页自动显示该份摘要及固定版本提示；提交仍使用所带版本。对仍在整理的版本，应明确阻止提交；院内数据刷新产生新版本时，应提示先准备/确认，不创建旧版本运行。
7. **病历中心预选**：在病历中心勾选 3 份，选糖皮质激素能力并进入运行；新页应直接显示这 3 份，而非打开旧批量卡。刷新页面，预选仍能恢复；清空后可在新弹窗重新选择。
8. **PPI 点评（表格逐张）**：从单份能力卡运行，上传含 5 行的合成 Excel/CSV；应直接进入表格上传/列对应/分组/预览，不要求先打开隐藏壳。核对前 5 行或分组样例并勾选确认，第 2 步才可运行；改列或分组后确认失效。运行后进入 `/skill-runs/{run_id}`，表格壳执行且冻结到所选单份版本。另从对话带 file_id 进入，原附件应被带入。
9. **出院用药教育助手，文字**：进入其运行页，按实际 schema 填写文字并开始；应通过单份运行接口创建并跳结果页，不进入技能对话页。必填项为空时显示对应提示。对声明文件输入的技能/流程，验证上传及逐字段交付；对话带入的文件应可保留或移除。
10. **四类入口**：分别在技能详情点“运行已发布能力”、统一搜索选择普通技能、智能体详情点“开始使用”、普通对话点击 dedicated 能力交接；普通技能均进入 `/skills/{id}/run`，精确 skill_version_id 不丢。附件交接保留 file_id，表格附件保留 table_batch_entry；inline 自动选用仍留在当前对话执行。
11. **旧地址与历史**：直接访问 `/skills/{id}/chat` 应显示 404，不能再发送 `/chat/pinned-sessions/resolve` 请求；已有 `/chat/{session_id}` 的 pinned 历史仍可读取。Default Agent 的普通 `/chat` 和 case 工作台原入口继续可用。
12. **管理员草稿试跑**：以管理员打开现有固定病历批量草稿的流程查看/发布区，点“管理员试跑病历批量流程”，选可运行病历并“开始试跑”；应通过 trial=true 创建、跳运行详情。试跑不计正式运行；返回刷新发布条件仍由原门禁判断。非管理员和普通运行页都不出现该试跑控件。

## 偏离、边界与遗留

- **必要的窄后端补充**：第 1 批返回了 processing_targets，却没有能力列表的处理对象筛选参数；运行配置也缺少页头说明、发布状态和有效表格壳地址。本批补了这些只读投影/筛选。表格壳复用已有唯一分类器与运行权限解析，未扩展执行内核或另建协议。
- **case 保持原布局**：为替换普通布局而提取旧 case 分支，保留了其 overview/准备区/诊断及对应 adapter；这是共享保留条件，不把本批扩成 case 工作台改造。
- **管理员入口迁移**：固定批量草稿仍有发布证明门禁，因此迁移原 trial 用途是删除旧 launcher 的必要前置动作；正式运行页没有管理员试跑开关。
- **版本显示**：数字或 v+数字标签显示“第 N 版”，其它标签沿用现有 versionLabelDisplay；没有根据字符串或最新版本猜造发布序号。
- **多份材料边界**：沿用现有病历批量接口的 encounters/focus 合同。单份的补充病人资料不会静默复用于多位病人；遇到不能由该合同表达的其它已填输入，会明确阻止并要求选择一份或清理材料。
- **未实测项**：没有浏览器截图、真实模型运行或大数据量弹窗性能证据。DOM 的 350 份合成数据证明选择/上限/计数行为，不替代真实数据和视觉复核。
- **Later**：内容发布导入的病历技能，其病历批量壳不能随内容运输；需扩展源资产收集、传输合同、依赖重绑和部署证明。**用户要求上两机前提醒，此项尚未实现。**
- **第 3 批**：结果页头、AuthorResult、执行过程、多份结果页与导出展示仍待后续批次；本批没有改这些生产文件。

STATUS: READY FOR REVIEW

## 浏览器复核修复

完成日期：2026-10-27。范围仅为本次 5 项；没有进入第 3 批结果页。下列锚点相对当前工作区根目录。

1. **版本号显示技术名**
   - 原因：卡片、运行页及病历能力下拉直接显示 `version_label`；且 `is_published` 是当前发布指针，发布新版时旧版会被清零，不能单独用它统计历史。
   - 改法：后端按同一技能中有发布记录的版本创建时间正序编号，同时间用版本 ID 保持稳定；当前发布标记、保留的发布说明或发布快照用于识别已发布过的版本，未发布草稿不参与。能力列表、运行配置和病历能力列表统一返回序号，前端显示“第 N 版”，不解析技术标签。详情/管理原始标签保留。
   - 锚点：`backend/app/services/published_version_display.py:5`、`capability_library_service.py:681`、`skill_run_service.py:468`（后两者同目录）；`backend/app/api/v1/skills.py:561`；`frontend/src/components/capabilities/CapabilityLibraryPage.tsx:219`、`frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:178`、`frontend/src/components/patient-records/BatchRecordLaunch.tsx:34`、同目录 `RecordRunSection.tsx:40`。
   - 实测：隔离 PostgreSQL 测试覆盖草稿排除、历史发布、跨技能独立编号和回滚稳定；投影测试覆盖三个后端出口及响应 schema；卡片、运行页和两个病历下拉 DOM 均验证“第 3 版”且无技术标签，通过。

2. **说明铺满页头及 Markdown 符号外露**
   - 原因：直接渲染整段说明，没有纯文字预览和高度限制。
   - 改法：卡片和运行页共用纯文字转换；页头默认最多三行，实际溢出才显示“展开”，展开后可“收起”，尺寸变化重新测量；卡片保留原两行截断。不修改作者数据。
   - 锚点：`frontend/src/lib/description-plain-text.ts:2`、`frontend/src/components/skill-run/RunDescription.tsx:7`、`UnifiedSkillRunPage.tsx:183`（同目录）；`frontend/src/components/capabilities/CapabilityLibraryPage.tsx:243`。
   - 实测：DOM 验证标题/加粗标记消失、三行截断、展开/收起、短说明没有展开按钮；卡片纯文字断言通过。DOM 中模拟了布局尺寸，本次没有新增浏览器截图。

3. **就诊时间格式混排**
   - 原因：弹窗直接显示原值，已选摘要使用另一段格式化逻辑。
   - 改法：弹窗和摘要共用日期转换；可识别且有效的日期统一为 `YYYY-MM-DD`，消除尾随空格；无法识别或无效日期保留原文。
   - 锚点：`frontend/src/lib/encounter-date.ts:2`、`frontend/src/components/skill-run/RecordPicker.tsx:138`、`:152`。
   - 实测：DOM 覆盖横杠、中文日期、斜杠、尾随空格和摘要范围 `2026-01-20 至 2026-05-17`；同时验证未知日期、无效日期和闰日，通过。

4. **误点遮罩丢弃选择**
   - 原因：遮罩默认触发关闭，关闭前没有比较本次临时选择与已确认选择。
   - 改法：遮罩点击不关闭；取消、右上角关闭及 Esc 共用关闭检查，有未确认的变化时显示“放弃这次选择？”。“继续选择”保留勾选，“放弃选择”才退出；确定直接提交，勾选恢复原状后关闭无需确认。
   - 锚点：`frontend/src/components/skill-run/RecordPicker.tsx:115`、`:121`、`:143`、`:146`。
   - 实测：真实 Dialog DOM 覆盖遮罩 pointerdown、取消、右上角关闭、Esc、继续选择、确认放弃及恢复原选择后关闭，通过；既有跨页选择及 300 份全选测试继续通过。

5. **旧 chat 地址 404**
   - 原因：第 2 批删除物理路由，历史书签失去入口。
   - 改法：该物理路由仅执行前端重定向到 `/skills/{id}/run`，保留精确版本、附件、重复参数和空参数；不恢复旧页面及 resolve 接口。登记为兼容重定向，移出 runtime catalog 的代码退场清单，并更新路由台账。
   - 锚点：`frontend/src/app/skills/[skillId]/chat/page.tsx:4`、`frontend/src/lib/product-capability-registry.json:295`、`scripts/build_runtime_capability_catalog_policy.py:25`、`tasks/frontend-ui-visual-refresh-results/route-ledger.md:121`。
   - 实测：DOM 验证重定向目标、特殊字符及全部查询参数保留且没有 API 调用；本机 3100 合成旧地址的流式响应包含对应 `NEXT_REDIRECT;replace;…;307;` 指令。路由门禁为 **53 physical = 53 tracked = 53 registered**，runtime catalog 测试及离线产物校验通过；resolve 退场保护测试通过。

测试锚点：新增 5 组 DOM 位于 `frontend/src/components/skill-run/RunEntry.batch2.dom.test.tsx:152`，该文件共 13 组通过；卡片断言位于 `CapabilityLibraryPage.actions.dom.test.tsx`；后端新增序号及投影测试位于 `backend/tests/unit/test_run_ui_batch2.py:74`。同步更新既有流程、病历入口的版本文案断言，以及列表测试的只读查询 mock，没有放宽保护断言。

实际执行结果：

| 检查 | 结果 |
|---|---|
| `cd frontend && npx tsc --noEmit -p .` | 退出码 0。 |
| `cd frontend && NEXT_TELEMETRY_DISABLED=1 npm run build` | 退出码 0，构建包含重定向路由；未安装依赖。 |
| `npm run test:run-ui-batch2` | 退出码 0。 |
| `npm run test:capability-center` | 退出码 0。 |
| `npm run test:patient-records` | 退出码 0。 |
| `npm run test:route-ledger` | 退出码 0，53 条路由一致。 |
| `python3 scripts/build_runtime_capability_catalog_policy.py --check` | `catalog policy: verified`。 |
| 指定后端定向 5 个模块 | 110 项通过，0 failures、0 errors，6.465 秒。 |
| 后端全量 | 14,416 项，1092.469 秒；退出码 1，3 failures、106 skipped、0 errors；仅下述两个允许基线方法，无新增失败。 |
| `git diff --check` | 通过。 |

后端实际命令（工作区根目录）：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_run_ui_batch2 backend.tests.unit.test_run_ui_batch1 backend.tests.unit.test_runtime_capability_catalog backend.tests.unit.test_capability_library_service backend.tests.unit.test_skill_run_service -v
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache TEST_ISOLATION_REPORT_DIR=/tmp/runui2-browser-full-isolation /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
```

仅保留用户允许的两个基线方法，原断言未修改：

1. `test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool`：两个失败 subTest，实际 `label_unconfirmed`，预期 `label_catalog_identity_incomplete`。
2. `test_chat_reference_retrieval.TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope`：实际额外包含 `file_ids=['ref-1']`。

日志均在 `/tmp/runui2-browser-` 前缀下：`tsc.log`、`build.log`、`batch2.log`、`capability.log`、`patient.log`、`ledger.log`、`backend-targeted.log`、`backend-full.log`、`redirect-http.log`。测试隔离连接记录：`/tmp/runui2-browser-full-isolation/database-connections.log`。

未读取本地环境/密钥文件，未写业务库；未提交、推送、切换或清理 Git 状态，未改主仓，未安装依赖或删除 node_modules，未访问外网/中间机/验证机，未调用真实模型。保留原工作区未提交改动；没有新增待实现项。

STATUS: READY FOR REVIEW
