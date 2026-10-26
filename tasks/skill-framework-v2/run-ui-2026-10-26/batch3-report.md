# 能力运行与结果页改造：第 3 批报告

日期：2026-10-27。工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-runui3`；分支：`feat/run-ui-batch3`；基线及 HEAD：`ba76e60138c986aaf3da328625cff4cb54fdd6b6`。

目标：落实已确认 plan v2 §5 D/E/F 与 G 剩余退场，让用户看清能力、对象、结论与执行过程，并沿现有接口导出和重跑失败项。原问题分别来自技术页头、分散的提醒、工具开始/结束逐事件显示，以及结果导出入口缺失；本批只改这些展示与必要的只读投影。

已实现本批功能。未启动浏览器、未截图、未真实调用模型；界面视觉与真实操作由下方 Claude 清单复核。没有提交、推送、切换或清理 Git 状态，没有修改主仓、安装依赖或删除 node_modules；未读取环境/密钥文件，未访问外网或其它机器。业务库连接强制只读，测试走测试库与隔离 Redis。

## 完成情况与锚点

以下锚点相对 worktree 根目录。

| 项目 | 完成情况 | 锚点 |
|---|---|---|
| 单份页头 | 能力名、状态、检查对象、开始时间、用时、发布序号和运行人；无序号时隐藏版本，不显示技术标签；批量使用冻结子能力身份，时间统一写“本轮开始”。 | `frontend/src/components/skill-run/SkillRunDetailPage.tsx:159`；`RunWorkbenchShell.tsx:16`（同目录）；`backend/app/services/skill_run_router_service.py:863` |
| 页头操作 | 作者结果沿现有 result-view/export 导出 Excel；分节结果沿已有 HTML `.doc` 下载，按钮移至详情页头；人工修改后 Word 使用当前页面结果。 | `frontend/src/components/skill-run/runResultActions.ts:23`；`SkillRunDetailPage.tsx:167`（同目录）；`frontend/src/components/result-view/AuthorResult.tsx:49` |
| 再跑一次 | 回单份能力运行页，保留精确能力版本；病历预选绑定的 encounter_id + record_version_id；单文件和表格预选 file_id；文字、多文件或病历多份不能表达为已有预选合同时只回运行页。 | `frontend/src/components/skill-run/runResultActions.ts:10`；`backend/app/schemas/skill_runs.py:104` |
| 合并提醒 | result_completion 的标签、覆盖说明、停止原因、未查成/人工名单、notes、待人工原因统一为一个“需要你看一下的”框；只合并归一空白后完全相同的文本，保留来源类别，不做近义推断。字段 unverified、人工修改记录和覆盖合同不变。 | `backend/app/services/skill_result_view_service.py:31`；`frontend/src/components/result-view/resultAttention.ts:4`；`AuthorResult.tsx:90`（同目录） |
| 页面与导出 | 后端 attention_messages 同时供页面投影和 Excel“说明”列使用；Word 消费同一 attention；Excel 继续保留独立的检查完成情况、出处和人工修改列。 | `backend/app/services/skill_result_view_service.py:359`；`frontend/src/components/result-view/AuthorResult.tsx:49` |
| 字段级出处 | 出处按钮移到字段/分节标题旁，包括选择字段；点击仍在右侧原有出处面板显示原文，未拆成条目级引用。模型原始输出折叠移至结果底部；未整理成功的结果仍默认展开原记录。 | `frontend/src/components/result-view/AuthorResult.tsx:148`；`frontend/src/components/skill-run/RunResultRenderer.tsx:159` |
| 执行过程 | 调用 ID 配对后按准备材料、读病历原文、在病历里查找、查指南·查资料、记录事实、整理结果、其它分组，展示次数、已有页码/查询词、退回数及记录的用时；逐次调用和模型轮次记录放进折叠。 | `frontend/src/components/skill-run/runProcess.ts:21`；`RunExecutionLog.tsx:16`（同目录） |
| 历史与终态 | 无 ID 时仅同一模型轮内、64 个事件序号以内且唯一候选才配对；跨轮、歧义、孤立结束和缺结束均标未知。成功/失败/取消终态没有转圈；缺结束显示“未确认完成”，不打成功勾。旧参数不回填。 | `frontend/src/components/skill-run/runProcess.ts:21`；`RunExecutionLog.tsx:9`（同目录） |
| 运行中页头 | 状态、当前动作、持续更新的已用时、停止按钮及“可以离开页面，跑完后在运行记录里看”；停止沿现有权限与接口，终态隐藏停止。 | `frontend/src/components/skill-run/SkillRunDetailPage.tsx:114`；`RunControls.tsx:55`（同目录） |
| 批量权限边界 | 父执行过程只显示自身 workflow/system 进度，不汇总子运行的工具参数、查询词或思路；逐份结果仍走原权限读取。 | `frontend/src/components/skill-run/RunExecutionLog.tsx:23` |
| 多份页 | 页头显示进度、作者结论计数及可点击筛选；逐份表有结论下拉、对象、问题摘要、子运行用时和“查看”；完整作者结果/旧报告仍可展开并打开子结果页。病历刷新后保留当前结论筛选。 | `frontend/src/components/result-view/BatchResultTable.tsx:41`；同文件 `:124`；`frontend/src/components/skill-run/BatchCheckSummary.tsx:16` |
| 重跑范围 | 病历调用 /continue，表格调用 /table-review/rerun-failed；按钮受所有者/角色和服务端 can_continue/retry_available 限制。表格已耗尽普通尝试预算的失败项仍沿既有 failed-only 接口重试；成功、业务待人工、覆盖未完成不因此重跑。 | `frontend/src/components/skill-run/BatchCheckSummary.tsx:36`；`UserTableReviewSummary.tsx:71`（同目录）；`backend/app/services/user_table_review.py:804` |

没有作者结果样子的旧运行，结果区继续由原 CheckItems / PatientRecord / CheckRunner / DocumentSection 分支显示；没有重算旧输出，也没有改引用验证、结果合同或批量执行内核。

## 修改文件与原因

### 后端生产文件

| 文件 | 一句话原因 |
|---|---|
| `backend/app/services/skill_run_router_service.py` | 复用发布序号投影，补精确病历/文件预选和病历份数显示。 |
| `backend/app/schemas/skill_runs.py` | 声明版本序号与材料预选字段。 |
| `backend/app/services/skill_result_view_service.py` | 提供提醒去重投影，修正 Excel 原先在 notes/reasons 之间二选一而丢说明的问题。 |
| `backend/app/services/user_table_review.py` | 为现有重跑接口补只读资格标记，并排除活动父/子运行。 |

### 前端生产文件与配置

| 文件 | 一句话原因 |
|---|---|
| `frontend/src/components/skill-run/SkillRunDetailPage.tsx` | 接入新页头、运行中状态、导出、材料预选及批量页头概览。 |
| `frontend/src/components/skill-run/RunWorkbenchShell.tsx` | 原位替换旧布局、技术标题/说明和旧标签，提供“结果 / 执行过程”。 |
| `frontend/src/components/skill-run/RunControls.tsx` | 提供详情页仅停止的显示方式，保留其它消费者原有操作。 |
| `frontend/src/components/skill-run/RunExecutionLog.tsx` | 删除旧工具逐事件卡片和带错误权限说明的技术面板，改为阶段与调用明细。 |
| `frontend/src/components/skill-run/runProcess.ts`（新增） | 集中调用配对、阶段归类、白名单参数展示与用时格式。 |
| `frontend/src/components/skill-run/runResultActions.ts`（新增） | 集中详情页再跑链接及现有 Excel 导出/旧批量回退。 |
| `frontend/src/components/skill-run/RunResultRenderer.tsx` | 把 Word 操作交给页头、原始输出移到底部，并传递批量概览。 |
| `frontend/src/components/result-view/AuthorResult.tsx` | 合并提醒、移动字段级出处，同时保留人工修改和共享 Word 下载。 |
| `frontend/src/components/result-view/resultAttention.ts`（新增） | 优先消费后端共享投影，兼容旧响应并供 Word 使用。 |
| `frontend/src/components/result-view/BatchResultTable.tsx` | 接入页头计数/进度、结论筛选、问题摘要、行用时与查看入口。 |
| `frontend/src/components/skill-run/BatchCheckSummary.tsx` | 改为“重跑失败的”，接服务端资格、运行中刷新及筛选恢复。 |
| `frontend/src/components/skill-run/UserTableReviewSummary.tsx` | 合并旧两个重跑入口，使用服务端资格和 failed-only 接口。 |
| `frontend/src/components/skill-run/batch-check-types.ts` | 接入第 1 批已有的资格和行用时字段。 |
| `frontend/src/components/skill-run/table-review-types.ts` | 接入表格摘要的服务端 can_continue。 |
| `frontend/src/lib/api.ts` | 补齐详情、progress、attention 和批量行的 TypeScript 类型。 |
| `frontend/package.json` | 登记可复跑的 test:run-ui-batch3。 |

### 测试文件

| 文件 | 一句话原因 |
|---|---|
| `backend/tests/unit/test_run_ui_batch3.py`（新增） | 8 项覆盖提醒/Excel 一致、人工结论与覆盖隔离、冻结版本/材料和表格重跑资格。 |
| `backend/tests/unit/test_run_ui_batch1.py` | 为旧详情夹具补发布序号的只读查询 mock，保留原版本/壳身份断言。 |
| `backend/tests/unit/test_skill_result_view_pg.py` | 将旧 Excel“说明仅有待人工原因”断言改为同一完整提醒投影，同时保留原结论、正文、出处和人工修改断言。 |
| `frontend/src/components/skill-run/RunResults.batch3.dom.test.tsx`（新增） | 16 项真实组件 DOM 覆盖本批页头、提醒、出处、导出、配对、终态、停止和批量筛选/重跑。 |
| `frontend/src/components/skill-run/RunWorkbench.dom.test.tsx` | 将旧标签和按钮断言迁到新布局，保留工作流合并及 500 条记录可访问检查。 |
| `frontend/src/components/skill-run/SkillRunDetailPage.summary.dom.test.tsx` | 更新页头导出/概览位置，保留逐份报告、旧输出和权限撤回保护。 |
| `frontend/src/components/skill-run/BatchCheckSummary.dom.test.tsx` | 更新重跑文案，保留报告、说明折叠和权限撤回检查。 |
| `frontend/src/components/skill-run/UserTableReviewSummary.dom.test.tsx` | 使用服务端资格夹具，验证失败/未执行/耗尽预算与成功项的不同口径。 |
| `frontend/src/components/skill-run/UserTableReview.dom.test.tsx` | 更新 failed-only 调用与新增表格列断言，保留原上传/分组/证据测试。 |
| `frontend/src/components/skill-run/BatchReviewUX.dom.test.tsx` | 更新导出文案和新增列，保留轮询、失败恢复、文件名及下载回退检查。 |
| `frontend/src/components/skill-run/TableReviewLazyItem.dom.test.tsx` | 更新行文本，保留打开前不读详情、打开后只读一份的检查。 |
| `frontend/src/components/skill-run/EntryPermissions.dom.test.tsx` | 更新按钮/API 夹具，保留 viewer、非所有者、管理员、重复停止及失败恢复检查。 |
| `frontend/src/components/skill-run/CheckCompletion.dom.test.tsx` | Word 改按每条投影文本核验，继续检查全部覆盖原因和下一步，避免要求旧的单段布局。 |

另新增本报告；没有整文件删除。

## 退场及共享保留

本批同处删除：RunExecutionLog 旧工具开始/结束逐事件渲染与旧技术面板；AuthorResult 分散的重复覆盖/notes/原因布局；详情页“能力运行 / 工作流运行”、技术介绍、旧“工作区 / 执行记录”、重复状态卡和详情页直接重跑按钮；表格摘要的客户端三次预算判断及旧双重重跑入口。原执行和引用合同没有删除。

已核对消费者后保留：

- RunWorkbenchShell、RunExecutionLog：详情页仍直接使用，按要求原位改造；workflow_step 合并继续保留。
- RunResultRenderer、AuthorResult：详情、RunAuthorCard、逐份结果和创作结果仍使用；详情页只隐藏共享 Word 按钮，其它消费者继续可下载。
- CheckItems / PatientRecord / CheckRunner / DocumentSection：RunResultRenderer 的四类兼容分支原样保留；多份侧栏也保留旧报告读取。
- EncounterSelector：TrialCompare 实际使用，TestRunner 和 case 工作台使用类型。
- TableReviewPrepare：TrialPanel、ContentGeneralValidation 和普通运行页仍使用，未修改上传/列对应/确认合同。
- DebugInfoPanel、SkillOverviewPanel 及 adapter：general-tasks/case 仍有生产消费者；case 按既定 Later 保持原样。
- 第 2 批已删除的 BatchEncounterSelector、BatchCheckLauncher、resolvePinnedSession/resolve endpoint 没有恢复；旧 chat 地址保留当前基线的兼容重定向，不恢复旧对话运行页。pinned fresh/new、历史对话和 patient_record_chat 保留。

## 实际验证

以下命令均已在本 worktree 实际执行；没有把计划执行或浏览器待查项计为通过。日志使用 `/tmp/runui3-` 前缀。

### 后端

工作区根目录：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_run_ui_batch3 backend.tests.unit.test_run_ui_batch1 backend.tests.unit.test_skill_runs_api backend.tests.unit.test_user_table_review backend.tests.unit.test_table_batch_pool_and_render
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache TEST_ISOLATION_REPORT_DIR=/tmp/runui3-full-isolation /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_run_ui_batch3 backend.tests.unit.test_skill_result_view_pg
```

- 定向：**87 项通过，0 failures、0 errors**；新增 8 项全部通过。初次运行的两个旧详情夹具因新增序号查询报错，补 mock 后以同一命令通过，未放宽原断言。日志：`/tmp/runui3-backend-targeted.log`。
- 全量原始结果：**Ran 14424 tests in 1103.081s；failures=4、errors=0、skipped=106，退出码 1**。其中 3 条记录来自允许的两个基线方法；另 1 条为 `backend.tests.unit.test_skill_result_view_pg.ResultViewTests.test_export_uses_author_columns_and_edited_values`。
- 额外失败已闭环：旧断言要求“说明”恰好只有待人工原因，新合同要求同时保留覆盖说明。实际工作簿内容与页面投影一致，因此只迁移该布局断言，精确比较完整 attention 文本，并显式检查原待人工原因和覆盖标签；原正文、来源、编辑和状态断言不变。原 PostgreSQL 测试模块 6 项 + 新投影 8 项，**14/14 通过，0 failures、0 errors，0.584 秒**；生产代码没有为此修改。未再重复全量，不把定向收尾写成另一轮全量通过。
- 当前未关闭失败仅为下面两个允许的基线方法，额外失败没有作为基线豁免。日志：`/tmp/runui3-backend-full.log`、`/tmp/runui3-backend-closure.log`；连接审计 `/tmp/runui3-full-isolation/database-connections.log` 只出现 `pharmacy_review_test`。

全量实际保留的两个基线方法（共 3 条失败记录），代码和断言均未修改：

1. `backend.tests.integration.test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool`：2 个 subTest，分别为缺货药注射液/OTHER、无关药片/REQUEST；实际 label_unconfirmed，预期 label_catalog_identity_incomplete。
2. `backend.tests.unit.test_chat_reference_retrieval.TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope`：1 条失败，实际 kb_scope 比断言多 file_ids=['ref-1']。

### 前端

在 `frontend` 执行：

```bash
npx tsc --noEmit -p .
NEXT_TELEMETRY_DISABLED=1 npm run build
npm run test:capability-center
npm run test:patient-records
npm run test:workflow
npm run test:run-ui-batch2
npm run test:run-ui-batch3
npm run test:route-ledger
npm run test:execution-view
npm run test:entry-permissions
node --import tsx src/components/skill-run/BatchCheckSummary.dom.test.tsx
node --import tsx src/components/skill-run/TableReviewToolInputs.dom.test.tsx
```

| 验证 | 最终结果 |
|---|---|
| TypeScript | 退出码 0。 |
| 生产构建 | 退出码 0，使用 `.next-build`；未安装依赖。 |
| 能力中心 | 20 个脚本/检查通过，0 个失败脚本。 |
| 病历 | 27 个脚本通过，0 个失败脚本。 |
| 流程 | 含子套件共 55 个脚本通过，0 个失败脚本。 |
| 第 2 批 | 7 个脚本通过，0 个失败脚本。 |
| 第 3 批 | 21 项通过、0 失败：新增 DOM 16 项 + 原 AuthorResult 4 项 + 原 BatchResultTable 1 项。 |
| 执行视图 | 3 个脚本通过，包含旧结果、工作流合并和详情权限撤回。 |
| 入口权限 | 3 个脚本通过，包含停止、角色/所有者和重跑权限。 |
| 病历摘要、表格输入专项 | 两个独立脚本通过；表格输入原 8 个场景通过。 |
| 路由台账 | 退出码 0；53 physical = 53 tracked = 53 registered。 |
| 静态检查 | `git diff --check` 和 7 个修改/新增 Python 文件 AST 解析通过。 |

计数单位分别为脚本、检查或测试项，没有相加成总用例数。早期失败包括新增 DOM 缺少 HTMLInputElement 环境、旧表格文本/按钮及 Word 单段布局断言，均已修复并重跑；流程套件还出现一次既有 TableReviewToolInputs 上传等待超时，原测试未修改，单跑 8 场景和完整流程套件随后均通过，不能据此宣称原因已定位。构建只有既有 Browserslist/SWC 提示。

主要日志：`/tmp/runui3-{tsc,build,capability,patient,workflow,batch2,batch3,ledger,execution,entry-permissions,record-summary,table-inputs-recheck}.log`。

## 四个真实运行的只读核对

实际执行：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python /tmp/runui3-readonly.py
cd frontend && NODE_PATH=$PWD/node_modules node --import tsx /tmp/runui3-replay.tsx
```

第一条脚本显式开启 `default_transaction_read_only=on`，前后检查 `transaction_read_only=on`，沿实际用户权限调用详情、progress、run_view、batch_view 和两种 summary；Excel 只在内存生成，不调用会登记导出记录的 HTTP export 接口。设置测试模式仅为跳过环境文件加载，未执行测试初始化或业务写入。第二条用真实事件的调用 ID、顺序、工具、状态、耗时及参数形态重放前端投影；落盘前替换所有显示文本和查询词，使用服务端静态渲染核查终态无动画，没有启动浏览器。临时重放脚本保存在 `/tmp/runui3-replay.tsx`，未作为产品文件保留。

| 运行 | 只读结果 |
|---|---|
| `17258855-4f56-4b7f-97c2-a81cf1b9064d` | 糖皮质激素能力第 2 版；能力名、对象、运行人和精确病历绑定齐全；126752ms。108 个事件，38 个开始全部有调用 ID，配对为 34 完成 + 4 退回，无未知；六阶段次数为 2/10/4/6/15/1。4 次病历搜索保存关键词；作者行结果 2 字段、7 条提醒，覆盖/人工名单/notes 均保留；内存 Excel 生成成功。 |
| `6a31bdb3-ae1b-4fee-adca-6ab41f65cd3b` | 同一能力第 2 版；绑定齐全；130249ms。97 个事件，35 个开始均无调用 ID，有界配对为 30 完成 + 5 退回，无未知；阶段次数 1/10/5/5/13/1。没有参数值，不显示页码/关键词；作者行结果 2 字段、7 条提醒，内存 Excel 成功。 |
| `a8448be2-51fb-43ba-a35b-8f5038853747` | 冻结子能力为糖皮质激素第 2 版，保留不同的 wrapper 版本；2 份病历，父耗时 47305ms，2/2 行有子运行用时。作者结论“合理 2”，覆盖待核对 2；can_continue=false，retry_available 0。9 个父事件、0 个工具调用；不读取子查询词，作者批量 Excel 内存生成成功。 |
| `8a6b282d-3ddb-4ad1-b8a0-df16c9736b27` | 冻结子能力为 PPI 点评（表格逐张）第 14 版；对象文件名和 file_id 预选可得；父耗时 77509ms。1 行“不合理”，覆盖已完成 1，1/1 行有用时；can_continue=false，retry_available 0。17 个父事件、0 个工具调用；无作者样子，继续走旧表格结果/导出，不强造作者 Excel。 |

**与任务前提的差异：新单份也没有保存页码值。** 对 `17258855...` 的 10 次读原文，原始事件 args 只有 parameter_names，包含 read_ref/page_no 等参数名，但没有 page_no 的值；trace 同样没有。不是本批 progress 投影丢失，也不能由“第 1 批之后的新运行”推定它带页码。页面如实显示“读病历原文”；带真实正整数 page_no 的新契约由 DOM 测试验证。没有从引用、record_ranges 或正文反推调用页码，没有历史回填。

这两份单份的模型轮次记录保存的是“正在规划下一步”等阶段文案，没有模型推理正文；明细仅展示已保存记录，不补造思路。

证据：`/tmp/runui3-readonly.log`、`/tmp/runui3-readonly-results.json`、`/tmp/runui3-replay.log`。这些是数据库/投影证据，不是浏览器视觉或真实重新执行证据。

## Claude 界面复核清单

以下全部待执行，使用有相应运行和材料权限的账号。本轮未获业务写入授权，Codex 没有点导出 HTTP、再跑、停止或真实重跑；Claude 应在获准的界面复核环境记录 URL、响应和可见结果。

1. 打开 `/skill-runs/17258855-4f56-4b7f-97c2-a81cf1b9064d`：页头应是糖皮质激素能力、已完成、第 2 版、对象与运行人，用时约 2 分 6 秒。结果只有一个“需要你看一下的”框，逐问题人工名单不丢；字段标题旁点出处，右侧看原文；底部有“查看模型原始输出”。执行过程应为六阶段、38 次调用、4 次退回，读原文 10 次、搜索 4 次并显示已保存关键词，终态无转圈。本机该运行没有页码值，不应把缺页码误报为 UI 丢失，也不应出现猜造页号。
2. 打开 `/skill-runs/6a31bdb3-ae1b-4fee-adca-6ab41f65cd3b`：相同能力第 2 版，用时约 2 分 10 秒；35 次调用、5 次退回、无转圈。读病历原文不编页码，搜索不编关键词；逐次折叠仍可看历史调用记录。
3. 打开 `/skill-runs/a8448be2-51fb-43ba-a35b-8f5038853747`：页头显示单份能力名和第 2 版，检查对象 2 份病历、“本轮开始”、约 47 秒；页头进度 2/2、合理 2，另列覆盖待核对 2。“重跑失败的”应禁用。逐份表都有用时，“查看”可展开完整作者结果并进入子结果页。父执行过程不应出现子运行关键词。切换结论、点刷新，筛选不丢。
4. 打开 `/skill-runs/8a6b282d-3ddb-4ad1-b8a0-df16c9736b27`：页头显示 PPI 点评（表格逐张）、第 14 版、真实表格文件名、约 1 分 17 秒。应有不合理 1、覆盖完成 1、一行用时；“重跑失败的”禁用。查看仍为旧表格完整报告，不应新增作者样子的空字段。
5. 导出：前两份点页头 Excel，核对作者列、合并说明、出处、人工修改与检查完成情况；病历批量一份一行；旧表格批量走原导出回退。另找分节作者结果，Word 按节下载 `.doc`，只有页头一个按钮；修改一段后立即导出，正文和页面一致。HTTP 导出可能登记记录，不能在只读核对阶段冒充已执行。
6. 再跑一次：单份点击应回原单份能力运行页，URL 带精确 skill_version_id、encounter_id、record_version_id，并预选原固定病历版本；先核对材料，不自动创建运行。表格应带 file_id，重新确认列对应；文字/多文件没有现成预选合同时只回运行页。
7. 运行中与取消：在允许写入的测试环境用合成材料启动新运行；页头显示当前动作、已用时、离开提示和停止。点停止后等待服务端进入 cancelled，再切执行过程；不得有 animate-spin，未收到结束事件的调用显示“未确认完成”，不打勾。运行中仅当前阶段转圈。
8. 失败重跑：另用测试数据保留一份成功、一份执行失败和一份成功但待人工/覆盖未完成；病历按钮发 /continue，表格发 /table-review/rerun-failed。先记录成功项 child_run_id 与结果，重跑后应不变；人工/覆盖项不因业务结论重跑。可点范围与服务端资格一致；其它用户/viewer 禁用。
9. 带页码的新调用：在合成新运行中确认 progress args.page_no 是正整数，再看执行过程显示对应页码；缺结束、孤立结束与歧义历史调用必须显示“未确认完成”。未保存的参数和思路不以 UI 文案代造。

## 偏离与遗留

- 必要补充了 4 个后端生产文件中的只读展示接线：既有发布序号、材料预选、提醒/Excel 共享投影及表格重跑资格；没有改执行、权限或证据裁决内核，也没有新增基础设施。
- 病历批量页统一写“本轮开始”，首轮也适用，避免猜测缺失的重试标记；其它单份保持“开始时间”。
- 共享 AuthorResult 的 Word 按钮保留给详情页之外的消费者，详情页已移到页头且没有重复按钮；旧报告完整阅读能力保留在逐份侧栏。
- 真实指定新运行没有页码值，真实取消、失败重跑与浏览器视觉尚待复核；目前页码展示、未确认终态、重跑路由/范围和成功项不进入重跑的 UI 接线由 DOM/单测证明，不能等同于真实业务操作验收。
- Later / Not needed 均未实施；尤其未做服务器 docx、条目级引用、历史参数回填、成功但覆盖未完成的补跑或 case 改造。病历批量壳的内容发布运输缺口仍是前批已登记的 Later，上两机前需提醒。

STATUS: READY FOR REVIEW

## 浏览器复核修复

六项代码修复和要求的验证已完成；因执行中发生了禁读偏差，本轮不能声明满足全部硬性约束，状态为 **BLOCKED**，详见末节。

本轮目标：修复浏览器复核列出的 6 项问题；完成条件为相关 DOM/后端定向测试、指定前端套件、TypeScript、生产构建、后端全量及三份真实运行的只读投影核对。只调整展示、观测参数规范化和既有预选接线；没有改变作者结果样子、出处核对规则或批量执行内核。

### 六项修复与证据

| 项目 | 原因及改法 | 锚点 |
|---|---|---|
| 1. 页码丢失 | 原白名单只接受严格 `int`。只读查得 17258855 共 10 次读原文调用，其中 7 次参数名含 `page_no`，但事件和两种 trace 均未保存其值；4 次病历搜索保存了关键词。31 条模型调用审计只提供请求哈希等元数据，当前工作区未找到对应原始请求，因此**不能确认本次原始值确为字符串**。现在接受正整数、纯 ASCII 数字字符串及有限的整数值浮点数，统一为正整数；布尔、零/负数、小数、非有限值、带符号/空白/小数点的字符串仍不保存。其它参数白名单、绑定范围和权限不变；不回填旧事件。 | `backend/app/services/tool_runtime/patient_record_tool_catalog.py:32`；`backend/tests/unit/test_patient_record_tool_catalog.py:135` |
| 2. 独立提醒重复 | 作者结果把 warnings 并入同一个提醒框并去重；服务端只向管理员提供该框的技术详情，默认折叠在框底。普通用户不显示独立“提醒”区。无作者结果样子的旧结果保留原提醒位置。 | `backend/app/services/skill_result_view_service.py:108`；`backend/app/services/skill_run_router_service.py:1039`；`frontend/src/components/skill-run/RunResultRenderer.tsx:121`；`frontend/src/components/result-view/AuthorResult.tsx:147` |
| 3. 提醒技术化、重复 | 统一为“没查全的地方（需要人工核对）”“需要人工核对的问题”两组；合并覆盖状态与其原因、合并泛化缺口与具体缺口，去掉逐项重复的“下一步：人工核对”，保留补资料/重试等不同动作及完整逐问题名单。内部复核措辞改为普通说明。正常完成的纯状态文字不进入缺口组。每条投影保留来源类别和原文对应关系，页面、Excel、Word 使用同一投影；Excel 独立“检查完成情况”列保留状态，并复用其中的覆盖提醒，不再拼接旧技术原因。 | `backend/app/services/skill_result_view_service.py:32`、`:55`、`:382`；`frontend/src/components/result-view/resultAttention.ts:19`；`AuthorResult.tsx:51`、`:147`（同目录） |
| 4. 阶段用时失真 | 原先累加工具执行耗时；现在取同阶段第一次调用开始至最后一次调用结束的时间跨度。顶部显示总时长，以及总时长减工具执行耗时之和所得的模型思考/整理估计。缺时间戳、缺结束、缺耗时、事件不完整或差值异常时不猜数；批量父不把子运行耗时冒充模型耗时。阶段可能交错，明确提示用时不能相加。 | `frontend/src/components/skill-run/runProcess.ts:73`；`RunExecutionLog.tsx:24`、`:32`、`:38`；`SkillRunDetailPage.tsx:176`（同目录） |
| 5. 批量解释重复 | 病历/表格共用页头一行，只列非零的待人工、未查完、无法确认查全数量；三项全零时隐藏。两种“重跑失败的”按钮旁统一短提示“只重跑执行失败或未运行的，已保存的报告保留。”。表格原逐项检查说明含具体原因，折叠为“逐项检查情况”保留。重跑资格与调用接口不变。 | `frontend/src/components/result-view/BatchResultTable.tsx:127`；`frontend/src/components/skill-run/BatchCheckSummary.tsx:57`；`UserTableReviewSummary.tsx:99`、`:106`（同目录） |
| 6. 父运行再次运行丢材料 | 详情只读投影父运行冻结的 `encounter_id + version_id`；点击时沿用第 2 批 sessionStorage `batch_selection` 机制带回单份能力的精确版本运行页。目的页继续用原有 300 份限制与冻结版本可运行校验，不替换成最新病历版本；保存预选失败会阻止跳转并提示。 | `backend/app/services/skill_run_router_service.py:928`；`backend/app/schemas/skill_runs.py:105`；`frontend/src/components/skill-run/runResultActions.ts:15`、`:25`；`SkillRunDetailPage.tsx:169`、`run-preselection.ts:7`（同目录） |

### 17258855 的提醒对应表

只读读取 `17258855-4f56-4b7f-97c2-a81cf1b9064d`，原 7 条提醒及 2 条 warnings 对应到以下 6 条展示。A/B 属于“没查全的地方”，C–F 属于“需要人工核对的问题”。所有原条目都能在投影的 `originals` 中找到；去重没有删除原因类别或人工名单。

| 编号 | 修复后的实际展示 |
|---|---|
| A | 这个技能没有逐项检查清单，无法确认是否查全。 |
| B | 部分病历内容没能对上原文，已查出的问题仍保留。 |
| C | 外院曾用地塞米松、甲泼尼龙的具体剂量、频次与疗程不详：部分病历内容还没核实清楚；再次核对时发现判断与检查要求或所引原文不一致，需要重新判断。 |
| D | 依据缺口：病历缺少所需记载 |
| E | 以下 1 条问题待核对：1. 外院曾用地塞米松、甲泼尼龙的具体剂量、频次与疗程不详，既往激素暴露史不完整，影响本次冲击/序贯方案合理性评估 |
| F | 有些判断缺少核对过的依据，已列为待人工判断。 |

| 原条目 | 新条目 | 保留内容 |
|---|---|---|
| 1. 结果已生成，覆盖范围待核对 | A | 无法证明全部查完。 |
| 2. 这个技能没有可逐项对照的检查清单，平台无法确认是否全部查完，请人工核对覆盖范围 | A | 未确认覆盖的具体原因：没有逐项清单。 |
| 3. 外院曾用地塞米松、甲泼尼龙的具体剂量、频次与疗程不详：病历事实部分未完整核对，需人工核实。；独立复核发现结论与技能规则或所引原文矛盾，需按规则重判或改判需人工。；下一步：人工核对 | C | 问题名称、事实未核实、判断与要求/原文矛盾及重新判断要求。 |
| 4. 依据缺口：病历缺少所需记载；下一步：人工核对 | D | 缺少病历记载；人工核对要求由组标题统一表达。 |
| 5. 有方面没查成，已查出的问题照常列出 | B | 有未查成内容，已发现问题仍保留。 |
| 6. 没查全的地方：有病历事实没对上原文 | B | 病历内容未对上原文。 |
| 7. 经平台核对需人工确认的问题（1 条）：1. 外院曾用地塞米松、甲泼尼龙的具体剂量、频次与疗程不详，既往激素暴露史不完整，影响本次冲击/序贯方案合理性评估 | E | 原有逐问题人工名单全文及数量。 |
| warning：`patient_record_unreferenced_mentions` | B | 报告提及的病历内容未对上原文。 |
| warning：平台底线规则变化：缺少本次已核对依据的判断改为需人工。 | F | 缺少核对过的依据，判断降为待人工。 |

### 实际验证

所有以下验证均已真实执行。后端复用既有 Python 环境，代码从本 worktree 加载，缓存写入 `/tmp/pycache`；测试库由项目既有隔离器管理。最终后端测试另经 `/tmp/runui3-fix-bootstrap/sitecustomize.py`：自动 JWT 配置固定为合成值，且审计钩子阻断真实环境文件/本机 JWT 文件读取（允许仓库示例模板和测试生成的临时合成文件），防止配置测试清空环境后重新读取真实密钥；没有修改生产配置或业务测试断言。前端使用现有 node_modules 软链接，没有安装或删除依赖。

```bash
# 工作区根目录；JWT_SECRET 显式使用合成测试值
JWT_SECRET=runui3-synthetic-test-secret PYTHONPATH=/tmp/runui3-fix-bootstrap:$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_run_ui_batch3 backend.tests.unit.test_run_ui_batch1 backend.tests.unit.test_skill_result_view_pg backend.tests.unit.test_patient_record_tool_catalog
JWT_SECRET=runui3-synthetic-test-secret PYTHONPATH=/tmp/runui3-fix-bootstrap:$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache TEST_ISOLATION_REPORT_DIR=/tmp/runui3-fix-final-isolation /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'

cd frontend
export npm_config_offline=true
npx tsc --noEmit -p .
NEXT_TELEMETRY_DISABLED=1 npm run build
npm run test:run-ui-batch3
npm run test:run-ui-batch2
npm run test:execution-view
npm run test:entry-permissions
npm run test:patient-records
npm run test:workflow
npm run test:route-ledger
node --import tsx src/components/skill-run/BatchCheckSummary.dom.test.tsx
```

| 验证 | 实际结果 |
|---|---|
| 后端定向四模块 | 56 项通过，0 failures、0 errors。包含页码类型/拒绝值、九个原始提醒来源、分组/Excel 一致、管理员详情、正常完成不误报缺口及冻结批量材料投影。 |
| 后端最终全量 | 14429 项，1072.942 秒；failures=3、errors=0、skipped=106，退出码 1。仅为下列两个允许的基线方法，没有新增失败或错误。 |
| TypeScript / 生产构建 | 均退出码 0；构建使用 `.next-build`。 |
| `test:run-ui-batch3` | 26 项通过、0 失败；覆盖新增提醒权限/旧结果、阶段跨度/未知值/事件缺失、两种批量提示、父运行预选和正常完成边界。 |
| `test:run-ui-batch2` | 退出码 0；首个 DOM 文件 14 项通过，新增冻结版本已不可运行时提示且不创建运行。其余既有入口脚本通过。 |
| `test:execution-view` / `test:entry-permissions` | 均退出码 0。 |
| `test:patient-records` / `test:workflow` | 均退出码 0。 |
| `test:route-ledger` | 退出码 0；53 physical = 53 tracked = 53 registered。 |
| 修改的病历批量摘要专项 DOM | 退出码 0，报告、折叠说明及权限撤回检查通过。 |
| 静态检查 | `git diff --check`、相关 Python AST 解析通过。 |

最终全量仅保留：

1. `backend.tests.integration.test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool`：两个 subTest，实际 `label_unconfirmed`、预期 `label_catalog_identity_incomplete`。
2. `backend.tests.unit.test_chat_reference_retrieval.TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope`：一条失败，`kb_scope` 比预期多 `file_ids=['ref-1']`。

上述两个方法和原断言没有修改；连接审计只出现 `pharmacy_review_test`。

初次定向测试暴露的旧字符串/布局断言已按新展示更新，原出处、权限、人工编辑和重跑范围断言保留。TypeScript 曾与构建并行，遇到构建清理生成类型目录导致的 TS6053；构建结束后单独重跑通过。后端全量前几轮分别因补齐“正常完成不归入缺口组”的展示边界、补上清空环境配置测试的密钥读取防护，以及修正 Excel 独立覆盖列的旧措辞而主动中断，均不作为通过；过宽防护下曾完整执行 14429 项，得到 3 条基线失败及 17 个防护错误，未计为通过；17 个错误均来自示例模板/临时合成文件被误拦截，收窄防护后相关 9 模块 98 项全部通过。上表记录随后重跑的最终完整一轮。

### 三份真实运行只读重放

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python /tmp/runui3-fix-readonly.py
cd frontend
NODE_PATH=$PWD/node_modules node --import tsx /tmp/runui3-fix-replay.tsx
```

最终重放脚本显式启用 `default_transaction_read_only=on`，前后检查 `transaction_read_only=on`，最后 rollback；只调用既有读取服务，Excel 在内存生成，不调用会登记导出的 HTTP 接口。使用同一运行所有者分别按 member/admin 投影检查技术详情。脚本显式使用合成 JWT 配置，并阻断环境/密钥文件读取及非本机连接。前端以真实事件、提醒及冻结选择重放组件；患者显示字段和查询词在落盘前替换，未发起新运行或调用模型。

| 运行 | 实际结果 |
|---|---|
| `17258855-4f56-4b7f-97c2-a81cf1b9064d` | 108 个事件，38 次调用；原 7 条提醒 + 2 条 warnings 完整对应到 2 组、6 条；普通投影无技术详情、管理员投影 2 条且默认折叠；页面/Word/内存 Excel 含义一致。总耗时 126752ms，工具执行合计 7204ms，模型思考/整理差值 119548ms（显示约 1 分 59 秒）。准备/读原文/病历搜索/查资料/记录事实/整理结果阶段跨度依次为 16282/57848/14011/21508/46009/1ms；阶段交错，不能相加。历史页码值仍未知，没有回填或伪造。 |
| `a8448be2-51fb-43ba-a35b-8f5038853747` | 2 份结果，覆盖待核对 2，其余两项提醒计数为 0；页头仅一行“2 份无法确认是否查全；请逐份查看原因，补资料或人工核对，已保存的报告不会自动重跑。”。`can_continue=false`、可重试项 0；两份冻结 encounter/version 与父输入完全一致，并通过现有 batch_selection 往返。父过程不展示子查询或虚构模型用时。 |
| `8a6b282d-3ddb-4ad1-b8a0-df16c9736b27` | 1 份表格结果，待人工/未完成/覆盖待核对均为 0，提示行隐藏；`can_continue=false`、可重试项 0；原文件预选保留。父过程不推算模型用时。 |

日志：`/tmp/runui3-fix-backend-{targeted,full}.log`、`/tmp/runui3-fix-guard-closure.log`、`/tmp/runui3-fix-backend-full-overbroad-guard.log`、`/tmp/runui3-fix-{tsc,build,run-ui-batch3,batch2,execution-view,entry-permissions,patient-records,workflow,route-ledger,record-summary,readonly,replay}.log`；最终全量连接审计 `/tmp/runui3-fix-final-isolation/database-connections.log`。

### 执行约束偏差与状态

本轮存在已发生的禁读偏差：最初沿用原报告只读脚本时，应用配置触发了本机 JWT 密钥文件自动读取，密钥没有被打印。未加专用启动防护的测试轮次也存在配置清空环境后触发该路径的可能，不能声称只发生过一次。随后以阻断自动加载的方式确认该调用路径，为最终重放及最终后端测试提供合成配置和读取防护。这不能撤销先前的读取，因此不能宣称本轮满足全部硬性约束。

另一次 `npx tsc` 误在工作区根目录执行，被 npm 缓存写权限拒绝，未安装依赖；该输出不足以证明是否尝试联网，因此不宣称全程零外网尝试。后续 npm 命令显式使用离线模式。没有执行提交、推送、切换、stash、reset；没有改主仓生产文件或主动操作运行服务，业务数据读取连接强制只读。

Now：六项修复及上述验证已完成；执行约束偏差保留为阻断记录。Later：浏览器视觉复核未在本轮执行，DOM/只读重放不冒充真实浏览器操作。Not needed：历史页码回填、结果/出处规则变化、批量内核变化、额外平台机制。

STATUS: BLOCKED
