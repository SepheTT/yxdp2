六条失败分别是：删除确认缺少 jsdom 桩、批注测试缺少宿主投影输入、生命周期测试仍检查旧文案和旧布局、范围按钮改名、修复入口搬到文档详情反馈页、API 错误已改为中文提示。
本轮只修改这六个测试，补齐独立运行接线，并保留删除确认、版本保护、反馈修复和来源错误分类等原有验证意图。
未发现这六条对应的产品真问题；六个文件单跑、test-affected 和 tsc 均通过。

## 范围与基线

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-festale`；分支：`fix/stale-frontend-tests`。
- HEAD 与本地 `origin/main` 均为 `2f153de73e332aa508803062ec47e2f40a3fc5b5`；开始时工作区干净，未 fetch、切分支、commit 或暂存。
- 完成条件：六条先按历史定性，再保持原意修复；六文件独立运行成功；仓库根选测成功；前端无新增类型错误；查明全量/选测清单差异。
- 修改范围：六个指定测试及本报告。没有删除测试，没有修改产品代码、package.json、测试工具、隔离清单或 node_modules 软链接；没有连接两台测试机或部署。
- 先在当前精确提交复现了六个文件全部退出 1，结果及原始输出保存在 `/tmp/stale-frontend-tests-20261112/baseline-results.json` 和同目录 `baseline-*.log`。与原 `/tmp/resultview-main-repro/results.json` 一致。
- 本报告结论基于 git log / blame / show、当前源码和本机离线测试；不声称完成了浏览器、部署或真实业务内容验收。

## 逐条定性与修复

以下单跑命令均在本工作区 `frontend/` 内执行；完整结果见 `/tmp/stale-frontend-tests-20261112/single-results.json`。

### 1. PlatformAuthoringPanel.dom.test.tsx

- **定性：测试环境缺口，不是产品回归，也不是后来新增确认框导致的过时。**
- **依据提交：`56f8b1410`（2026-04-05，平台化病历质控真源、发布门控与编辑器运行链路）。** 同一提交加入结构化数组编辑、该 DOM 测试和 `handleRemove` 中的 `window.confirm`；当前产品 `PlatformAuthoringPanel.tsx:738` 的 blame 仍指向它。产品意图是删除前确认；测试从加入时就缺了 jsdom 不实现的确认接口。
- **改法：** 在原添加/删除用例内用 `node:test` 的 `mock.method` 桩掉 confirm，先返回 false，验证弹窗文案、调用次数、JSON 和列表条目都未删除；再返回 true，保留原删除后 JSON 为零条目的断言；finally 恢复原接口。其余 JSON 编辑、继承/null/object 三值测试不变。
- **单跑：** `node --import tsx src/components/skill-editor/PlatformAuthoringPanel.dom.test.tsx`；退出 0，**3 passed, 0 failed**。日志：`PlatformAuthoringPanel.dom.test.log`。

### 2. AnnotationList.dom.test.tsx

- **定性：选测新增的独立入口没有提供既有测试所需输入；不是组件失败，也不是全量从不跑。**
- **依据提交：`30e2bcbde`（2026-10-10，annotations keep references to column originals and use user-facing terms）。** 它同时加入本 DOM 文件和 `backend/tests/unit/test_authoring_annotation_user_facing.py`；后者先调用真实 `project_annotations`，再通过 `ANNOTATION_TEST_PROJECTION` 给 DOM 测试提供公开合成样例的宿主投影。产品意图是正文建议用中文、引文原样保留、只允许引用合法栏位原文，隐藏文件 ID/hash 等上下文。没有该环境变量直接 JSON.parse，自然在测试开始前失败。
- **入口变化依据：`daf1aa9e8`（2026-11-10，测试提速）。** 新选测器为未登记前端文件合成 `node --import tsx <file>`，没有识别这个包装器的额外输入。
- **改法：** 环境变量不存在时，独立入口调用原 `UserFacingAnnotationDOMTests`；该包装器生成真实投影后再次运行此文件。变量存在时仍执行原两条 DOM 测试，不用手写投影替代宿主逻辑，不吞异常、不跳过。Python 解释器沿用测试脚本的本地 venv / Git common-dir 回退规则，支持当前 worktree；没有安装依赖或修改后端。
- **原意保留：** 两条 DOM 用例和原包装器的“确实执行 2 条、失败/跳过不得充作成功”校验均保留；独立入口与后端入口复用同一条链。
- **单跑：** `node --import tsx src/components/skill-studio/authoring-v3/AnnotationList.dom.test.tsx`；退出 0，原 Python 包装器 1 项通过，内部 **2 条 DOM 用例通过**。日志：`AnnotationList.dom.test.log`。本轮选测还再次正常运行了整个后端模块。
- **全量反证：** 今晚 `6311b59db` 全量 summary 的事件 `unit.test_authoring_annotation_user_facing.UserFacingAnnotationDOMTests.test_annotation_list_dom` 为 passed，不能把它归为长期从未执行。

### 3. document-distillation-lifecycle.test.ts

- **定性：多处有意改版后，测试仍绑定旧文案和旧源码位置。**
- **依据提交：**
  - `48c5519bc`（2026-07-17，streamline document distillation review workflow）：把“启用此版本”改成“设为当前版本”，把“Chat 验收”改成“测试问答”，把技能知识库/混合或关键词检索等技术表述改为“发布到问答”“已用于智能问答”。目的是简化审核与发布界面；生命周期转换和发布 API 仍在。
  - `3321b2ab3`（2026-08-02，distinguish document evidence validation failures）：把单文档/多文档模式判断从页面内联三元式抽到 `documentInteractionModeForContextType`；直接在页面搜两个模式字串已经不代表功能是否存在。
  - `d4b1bd04d`（2026-11-06，对话页输入区重设计 A 批）：删除旧顶部横幅（含检索措辞提醒），把固定资料范围、历史版本禁发和新开当前版本放入 composer；资料选择从旧 `document-set-picker-trigger` 改到“只在几份资料里问答”菜单。旧提示文案退场有明确布局重设计依据，不是要恢复旧横幅。
- **先核对的新位置与现有覆盖：** `ChatView.tsx` 使用 `composerCanSend(session, readOnly)`，拒发时显示 `composer-blocked`，范围标签保留固定版本；`composer-state.ts` 读取宿主 `composer_policy.can_send`。`ChatComposerPolicy.dom.test.tsx` 已覆盖旧版本初次发送/首轮重放被阻止、服务器 409 更新策略后禁止重试、打开最新版本与固定范围显示；`test_chat_composer_policy.py` 校验版本失效的宿主策略。模式映射也已有 `document-grounded-chat.test.ts` 覆盖。
- **改法：** 保留单一主操作和单一测试问答操作数量断言，更新当前发布文案及状态；将旧横幅断言迁到 composer 的固定版本范围和禁发接线，并直接调用现有函数验证“旧版 false / 当前版 true / 只读 false”；直接验证两种文档模式映射；验证新菜单及回调。原文件筛选、反馈深链、管理员限制、草稿恢复和 1–5 份文档范围等断言继续保留。
- **单跑：** `node --import tsx src/lib/document-distillation-lifecycle.test.ts`；退出 0，`document-distillation lifecycle UI tests: ok`。日志：`document-distillation-lifecycle.test.log`。
- **额外迁移验证：** 单跑现有 `ChatComposerPolicy.dom.test.tsx` 退出 0，**9 cases passed, 0 failed**，日志 `ChatComposerPolicy.dom.test.log`；不是仅根据文件名假定新位置有覆盖。

### 4. document-distillation-scope.test.ts

- **定性：纯文案过时。**
- **依据提交：`48c5519bc`（2026-07-17）。** 同一界面简化提交将 `confirm_scope` 的 label 从“确认蒸馏范围”改成“确认提炼范围”，kind 仍为 `confirm-scope`。
- **改法：** 仅更新这一处 label 期望；保留 kind、范围确认是下一主操作，以及覆盖阻断不得掉入内容审核的断言。
- **单跑：** `node --import tsx src/lib/document-distillation-scope.test.ts`；退出 0，**2 passed, 0 failed，0 skipped**。日志：`document-distillation-scope.test.log`。

### 5. document-repair-workspace.test.ts

- **定性：入口位置过时，修复能力仍在。**
- **依据提交：`8d217b85e`（2026-07-15，add document-first distillation workspace）。** 它从旧总页删除直接嵌入的 `DocumentRepairWorkspace`，新建 `documents/[documentId]/page.tsx` 和 `DocumentFeedbackWorkspace`，将修复放入单文档的反馈页。当前调用链仍是：文档详情 feedback tab → DocumentFeedbackWorkspace → 选中反馈的 DocumentRepairWorkspace。
- **先核对覆盖：** 现有 `DocumentDistillationProductUx.dom.test.tsx` 验证了 repair case 的业务状态名称，但未覆盖这一完整页面接线；因此没有仅因“另一条 DOM 测试存在”就删除旧入口断言。
- **改法：** 将 page 源码读入路径改为文档详情页，并新增中间反馈组件源码读入；验证 feedback tab 渲染、案例深链、选中案例的 runId/currentUserId/caseId 传到修复组件，且页面与中间组件均不恢复旧手工后端流程。保留原组件的单主操作、完整证据、不准创建人自批、激活与结案分离、中文业务状态等断言。
- **单跑：** `node --import tsx src/lib/document-repair-workspace.test.ts`；退出 0，**6 passed**。日志：`document-repair-workspace.test.log`。

### 6. knowledge-source-preview.test.ts

- **定性：API 层错误展示策略变更后，测试仍期望直接展示原始英文。**
- **依据提交：`af177def1d`（2026-10-14，Walkthrough fixes, answer-first record QA layout, unify scheduled task naming）。** `api.ts:47–65` 引入 `userFacingApiMessage`，ApiRequestError 的 message 经中文化处理，原始 message 保留于 detail。500 + boom 现在展示“操作未完成，请稍后重试。”是有意产品行为；知识来源 helper 自身未改变。
- **改法：** 非 404 仍断言 unavailable=false，期望准确中文提示，同时增加 status=500、detail=boom 的断言，保证错误分类和诊断内容均未丢失。404 固定不可用提示和非 Error 的加载失败回退断言不变。
- **单跑：** `node --import tsx src/lib/knowledge-source-preview.test.ts`；退出 0，**27 passed, 0 failed**。日志：`knowledge-source-preview.test.log`。

六条均已根据提交和当前路径定性，暂无“需要 Claude 判断”的产品行为项；没有靠删用例或空断言放行。

## 为什么全量通过而选测失败

### 实际清单来源

1. `scripts/dev/test-full.sh` 只选择当前 checkout 的 venv（不存在时回退 common-dir 主仓 venv），转交 `scripts/dev/suite_runner.py full`。
2. `suite_runner.py` 的 full 分支调用 `affected_tests.frontend_commands()`，枚举 `frontend/package.json` 的全部 `test:*` 脚本，排除 `test:e2e*`；递归展开 `npm run` 和 `&&`，按完整 argv 去重。**它不扫描所有 .test/.spec 文件来补齐全量清单。**
3. 当前 package.json 有 **34 个符合条件的脚本，展开去重得到 204 条命令**，覆盖 **198 个不同离线测试文件**。命令数与文件数不同，因为有检查脚本、一次命令多个文件，以及同一文件使用不同 argv 的情况。
4. full 另外执行前端 tsc 和 agent-runtime dist 检查；因此今晚的 selection 是 **204 条前端命令**，summary 的 frontend 数组是 **206 项、0 失败**。读取到的 revision 为 `6311b59dba4c93788584a22b087f5cf037b8783b`，successful=true，backend_only=false。证据：`~/.yxdp2/logs/nightly-tests/20261112-185403-predeploy/tests/{selection,summary}.json`（上级目录是 receipt，并非 summary 所在目录）。
5. 全量还枚举全部后端 `test_*.py`。其中有一批 Python 包装器会启动前端测试，所以“未列入前端 204 条命令”不等于“全量从不跑”。
6. `scripts/dev/test_policy.json` 只配置共享变更触发全量的路径/文件名和固定后端冒烟模块，不是前端文件白名单，也没有隐藏或隔离本轮六条。隔离清单未改。

### 选测为什么会多出命令

- `test-affected.sh` 转交同一 runner 的 affected 分支；`changed_files` 将 merge-base 到 HEAD 的差异、工作区已跟踪差异和未跟踪文件纳入选择。
- `build_plan` 扫描 frontend/src、frontend/scripts、frontend/tests，沿 import、require 和测试读取源码的字面路径构建反向传递依赖；文件匹配 .test/.spec 且不是 e2e 就可以被选中。
- 对受影响但没有 package 脚本覆盖的文件，`affected_tests.py` 合成 `direct:<path>`，命令为 `node --import tsx <path>`。full 没有这个补齐分支；清单不对称来自同一提交 `daf1aa9e8`。
- 原 `/tmp/resultview-test-affected/selection.json` 确实选择 **303 条命令，其中 102 条 direct**。六条均为 direct；日志保存的依赖链经 CheckItemsReport → api.ts → 对应类型/工作台/helper/测试传播，所以另一项前端改动能选中这些文件。共享路径规则只检查“直接改了哪些文件”，不会因为依赖链经过 api.ts 就自动转全量。
- 本轮六条中，**五条既无 package 注册，也无后端执行包装；AnnotationList 有后端包装，失败是独立启动少输入。** 因而用户最初推测对五条成立，对 AnnotationList 不成立。

### 缺口数量与完整清单

核对方法：扫描与选择器相同的目录、后缀和 e2e 排除规则；取 package 展开后的测试文件集合差集；再检查后端测试的路径/文件名字面引用并逐项核对实际 subprocess 包装器。共有 **321 个离线前端测试文件，198 个已登记，123 个未登记**；未登记中 **38 个由后端包装器实际执行，85 个没有找到全量执行入口**。原始盘点数据保存在 `/tmp/stale-frontend-tests-20261112/{unregistered,backend-refs}.json`。

85 个中，原 303 条选择已经实际选中了 **69 个**（含本轮五条，**其余 64 个**）；另外 **16 个**原选择没有命中，但同样没有全量执行入口，今后可被 direct 选择。这是入口盘点，不表示这些额外文件现在失败；本轮没有运行大规模补测或修测试工具。以下路径均相对于 `frontend/`。

**原选测命中、全量无入口：69 个**

```text
src/app/(admin)/admin-settings/RerankerSettingsPanel.test.tsx
src/components/branding/BrandIdentity.test.tsx
src/components/chat/ChatComposerPolicy.dom.test.tsx
src/components/chat/ChatInputArea.test.tsx
src/components/chat/ChatSessionSidebarNav.test.tsx
src/components/chat/ChatSkillList.test.ts
src/components/chat/ChatSkillRunCard.dom.test.tsx
src/components/chat/ChatView.formal-skill-launch.dom.test.tsx
src/components/chat/ChatView.recommendations.dom.test.tsx
src/components/chat/ChatView.request-error.dom.test.tsx
src/components/chat/ChatView.turnPresentation.test.tsx
src/components/chat/MarkdownRanges.dom.test.tsx
src/components/chat/PartialPublication.test.tsx
src/components/chat/PatientRecordAnswer.test.tsx
src/components/chat/PatientRecordChat.live.dom.test.tsx
src/components/chat/PatientRecordMessage.test.tsx
src/components/chat/PiChatExperience.dom.test.tsx
src/components/chat/SkillMaterialChecklist.dom.test.tsx
src/components/chat/SkillRecommendationCards.dom.test.tsx
src/components/chat/SourceQaProgress.dom.test.tsx
src/components/chat/SourceQaSources.dom.test.tsx
src/components/chat/VerificationLayout.dom.test.tsx
src/components/chat/skill-launch-pending.dom.test.tsx
src/components/chat/source-qa-first-turn.test.ts
src/components/chat/task-first-contract.test.ts
src/components/chat/unified-kb-entry-p1.e2e.dom.test.tsx
src/components/chat/unified-kb-entry.test.ts
src/components/layout/page-scroll-layout.test.ts
src/components/layout/standard-chat-mobile-sidebar.dom.test.tsx
src/components/library/FileTable.documentKnowledge.dom.test.tsx
src/components/library/FileTable.filters.dom.test.tsx
src/components/library/FolderTree.dom.test.tsx
src/components/library/text-supplement/TextSupplementEditor.dom.test.tsx
src/components/result-view/SourcePanel.dom.test.tsx
src/components/scheduled-tasks/filter-summary.test.ts
src/components/skill-editor/PlatformAuthoringPanel.dom.test.tsx
src/components/skill-editor/PlatformAuthoringPanel.test.ts
src/components/skill-editor/TestRunner.supplements.dom.test.tsx
src/components/skill-editor/runContractUiConfig.test.ts
src/components/skill-editor/useSkillEditorState.run-contract.test.ts
src/components/skill-run/BatchCheckSummary.dom.test.tsx
src/components/skill-run/BatchReportCard.dom.test.tsx
src/components/skill-run/EvidenceFloorPanel.dom.test.tsx
src/components/skill-run/RunControls.dom.test.tsx
src/components/skill-run/SkillRunMaterialForm.dom.test.tsx
src/components/skill-run/SupplementaryFilesControl.dom.test.tsx
src/components/skill-run/TableReviewErrors.dom.test.tsx
src/components/skill-run/UnifiedSkillRunPage.entry.dom.test.tsx
src/components/skill-run/ruleCollectionFilters.test.ts
src/components/skill-run/skill-run-launch.chat-origin.test.ts
src/components/skill-run/skill-run-launch.test.ts
src/components/skill-studio/RuntimeCapabilityCatalogSection.dom.test.tsx
src/components/skill-studio/authoring-v3/UiWalkthroughAnalysis.dom.test.tsx
src/components/ui-walkthrough.dom.test.tsx
src/lib/assistantTurnArtifactAutoOpen.test.ts
src/lib/assistantTurnView.parent-status.test.ts
src/lib/branding-admin-state.test.ts
src/lib/branding.test.ts
src/lib/document-distillation-lifecycle.test.ts
src/lib/document-distillation-scope.test.ts
src/lib/document-distillation-workbench.test.ts
src/lib/document-repair-workspace.test.ts
src/lib/external-readiness-counts.test.ts
src/lib/knowledge-source-preview.test.ts
src/lib/library-qa-eligibility.test.ts
src/lib/patient-record-qa-stream.test.ts
src/lib/result-reader-labels.test.ts
src/lib/skill-card-copy.test.ts
src/lib/skill-run-display.test.ts
```

**其他全量无入口、原选测未命中：16 个**

```text
src/components/chat/PiChatExecutionRail.discovery.dom.test.tsx
src/components/chat/PiChatExecutionRail.revision.dom.test.tsx
src/components/chat/PublicationNotice.copy.test.tsx
src/components/chat/kb-answer-routing.test.ts
src/components/knowledge-sources/AnswerSources.test.tsx
src/components/library/text-supplement/RadixLayers.dom.test.tsx
src/components/library/text-supplement/positions.test.ts
src/components/patient-records/InlineImageText.test.tsx
src/components/skill-run/GeneralInputFields.dom.test.tsx
src/lib/evidence-recognition.test.ts
src/lib/evidence-search-draft.test.ts
src/lib/knowledge-grounding.test.ts
src/lib/missing-required-inputs.test.ts
src/lib/page-scroll.test.ts
src/lib/pi-chat-activity.test.ts
src/lib/plain-latex.test.ts
```

## 总验收与交付边界

- **六文件逐个独立运行：6/6 退出 0。** 原失败均先复现，再运行当前测试；原意保留情况见上文。
- **仓库根选测：**
  `scripts/dev/test-affected.sh origin/main --report-dir /tmp/stale-frontend-tests-20261112/affected`
  退出 0，successful=true，耗时 **71.061 秒**；选择 4 个后端模块（AnnotationList 后端 owner + 三个固定冒烟）、6 条前端命令；**后端 91 passed，0 failure/error，隔离项 0；前端六条全通过，另加 tsc 退出 0；测试清理无错误。** 报告目录显式放 /tmp，避免往本任务不可写的默认 home 日志目录写入。
  selection/summary：`/tmp/stale-frontend-tests-20261112/affected/{selection,summary}.json`。
- **前端类型检查：** 修复前 `npx tsc --noEmit -p . --incremental false` 退出 0；修复后按要求 `npx tsc --noEmit -p .` 退出 0，零诊断；本轮 affected 在最终测试逻辑上另跑禁用增量的 tsc，同样退出 0。日志 `/tmp/stale-frontend-tsc-{baseline,after}.log` 均为空；**无新增错误，基线也无错误。**
- **迁移位置验证：** 现有 ChatComposerPolicy DOM 的 9 个场景单跑通过；修复反馈链当前源码已核对，并纳入本轮保留的静态回归测试。
- 当前 affected 验证的是本 worktree 的六条测试改动，**不是重跑原 ResultView 改动的 303 条命令，也不是部署前全量验收**。没有把二者混报。
- **Now 已完成：** 六条恢复为有效测试；能力不增加不减少，仅修复测试覆盖与独立入口。**Later：** 全量与选测发现范围差异交 Claude 另案决定，本轮不改工具。**Not needed：** 产品修补、隔离、删除测试、安装依赖、远程操作和部署。
- 回退：未提交 diff 保留在本工作区；六个测试的独立补丁副本为 `/tmp/stale-frontend-tests-20261112/tests.patch`，可审核后在相同基线上反向应用；本轮没有需要回退的产品或数据变更。
- 未发起外部大模型/API 调用或执行会话委派；当前会话 token/额度工具未提供精确统计。

FIX_READY

