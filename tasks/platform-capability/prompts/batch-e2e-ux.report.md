# 创建助手批量流程 E2E 四项修复报告

日期：2026-10-06。Worktree：`yxdp2-wt-batchux`；分支：`fix/batch-e2e-ux`。
基线 HEAD 与 `origin/main` 均为 `86f8c4b1fe8cd19b4fc17d2997bd99ee4ae58d1d`。

## 目标与完成条件

只修复本次明确提出的四个缺陷。完成条件：固定批量视图管理员可以按现有门发布；该 wrapper 不误报缺 KB；完整零问题且全部不适用的台账单独计数，并与真正未检查、Excel、页面一致；可选核对备注保存到批准记录和审计并回显。相关测试、tsc 和独立库全量后端测试通过，测试库最终删除；提供 Claude 浏览器截图复验步骤。

Now：以上四项及比例适当的验证。Later：Claude 按下述步骤截图复验。Not needed：真实模型重跑、修改真实 Skill/版本/Run、改变临床规则或试跑批准门、增加运行协议、数据库迁移、提交/推送/发布代码。

## 本轮实际证据与修复

| 缺陷 | 根因 | 修复 |
| --- | --- | --- |
| 固定 wrapper 无发布入口 | `GeneralWorkflowV2EditorPage` 在固定视图分支提前返回；`publish()` 也直接拒绝 `fixedView`。只读图被等同于整个生命周期只读。 | 固定图继续只读，批量 wrapper 展示版本发布状态；管理员未发布版本展示服务端 readiness 检查项、刷新和发布按钮，复用发布确认弹窗和原 publish API。读取失败或未满足门时禁用发布并说明原因。固定批量发布服务与 readiness 也拒绝非管理员，API 返回 403。 |
| wrapper 缺 KB 误报 | `_should_warn_missing_kb_bindings` 把 workflow 一律当作需要自己的推理依据。 | 函数增加数据库上下文，复用 `fixed_batch_child`：冻结子版本必须存在、已发布冻结、不可外写，执行定义哈希必须与现有固定批量模板精确一致，才免除该提示。其他 workflow、调用 `search_skill_kb` 的子能力仍按原口径警告。 |
| 全部不适用被计为未完成 | 历史报告的 `analysis_completion` 只把治疗判断计作判断，21 条 `not_applicable`、0 问题仍被标为 `not_completed`；批量投影直接映射该字段。 | 汇总增加 `status=not_applicable` 和独立份数；按已保存的完整台账/交付事实识别，不靠“0 问题”猜测。页面和 Excel 共用该投影，并解释状态口径。保留原报告的 `analysis_completion`、材料缺口、问题与证据状态，适用于历史报告，无需重跑或回写真实库。 |
| 核对批准缺少备注 | 请求只接受 `run_id`，批准与审计没有备注，前端没有输入或回显。 | 增加可选 `note`，最多 2000 字符，去除首尾空白，空值保存为 null；在 `authoring_meta.encounter_trial_approval` 和对应 `nl_authoring_events.payload_json` 保存相同内容。前端按钮处提供可选输入，批准后显示备注。历史无备注记录和只传 `run_id` 的请求继续兼容；原试跑证明、角色、内容/报告哈希及审计校验不变。 |

固定 wrapper 的运行链接同时改为冻结子能力的精确版本：
`/skills/<child>/run?skill_version_id=<pin>&batch=1`。到达页面后直接展开现有批量检查入口。未发布 wrapper 的试跑仍使用原有“管理员流程试跑”选项，不新增运行路径。

### 汇总口径

“无相关用药/不适用（检查已完成）”要求：非空且 entry ID 不重复的台账全部 `not_applicable`，`ledger_status=complete`，无问题、无缺失台账；用药范围已确定，待交付数为 0，预期数=交付数=台账数。其他材料块的缺口继续保留，不把已完成的用药范围筛查改说成未检查。

`not_applicable` 是与 `success`、`partial`、`not_completed`、`failed`、`not_run` 互斥的汇总分类，不再累计到 `not_completed`。各分类份数之和等于提交份数。逐药“不适用条目数”与“不适用病历份数”分开。空台账、`ledger_status=not_applicable`（该能力未采用用药台账）、有问题、范围未确定、有未交付/未检查/缺失条目，都不能据此升级为“不适用已完成”。

执行成功仅说明报告已保存。部分完成、未完成检查的报告仍按原继续规则处理，不因此重跑；临床结论仍待药师审核。

### 真实对象只读复核

使用 PostgreSQL `default_transaction_read_only=on`，未读 `.env`，未写真实业务库。

- 单份能力：`2b37e769-dfcf-42e3-8e2c-32dddb510e1c` / `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516`。
- 批量 wrapper：`a24a56ef-2498-4951-bf1b-404a53a15af1` / `7e815907-b3d7-43c7-ab62-8a41955c5fa0`。本轮查询时已经发布；修复后的 KB 提示判定为 false。

| 已保存批次 | 修复后汇总 | 1217263（第 2 份） | 1223249（第 3 份） |
| --- | --- | --- | --- |
| 试跑 `71f417c5-58da-4ebb-bc25-728bba05dde3` | 不适用 1、部分完成 1、未完成 1；问题 5、未检查条目 16 | 21 条全部不适用，0 问题，交付 21/21；由旧 `not_completed` 投影为“不适用已完成” | 16 条 `not_checked`，交付 0/16；仍为未完成 |
| 正式 `073086d7-d0f8-4f8f-a29f-e9f9a67f4fdd` | 不适用 0、部分完成 2、未完成 1；问题 7、未检查条目 16 | 21 条不适用，但另有 2 条问题，保存状态为 partial；保留部分完成 | 16 条 `not_checked`，交付 0/16；仍为未完成 |

因此“1217263=0 问题”只适用于上述试跑，不能套用到正式运行。对这两个真实批次还在内存生成并读取 Excel，逐份状态与投影一致；未导出含病历内容的文件。
证据：`.codex-out/validation/live-projection.json`。

## 自动验证

- 相关后端：85 项，0 失败、0 错误。包括批准备注持久化/审计/超长拒绝、权限、现有 publish proof、完整不适用的正例、材料未交付等反例、计数与 Excel 一致性。
- 前端：11 个相关测试文件最终全部通过；其中核对面板 7 项 DOM 合同、固定视图入口 11 个场景、发布/试跑表面 20 项合同；新增批量汇总 DOM 正反例，验证了精确子版本跳转后批量入口展开。
- `tsc --noEmit`：通过，编译缓存写在 `.codex-out/validation`。
- 全量后端：12,536 项，0 失败、0 错误，114 跳过（实际通过 12,422），497.444 秒。独立库 `batchux_0d7e9d7e91a9_test` 已 drop，维护连接再次确认不存在。连接日志只有该独立库，非本地网络尝试日志为 0 字节。
- `git diff --check`：通过。

前端涉及的直接测试命令（从 `frontend` 运行）：

```bash
node --import tsx src/components/skill-editor/EncounterTrialApprovalPanel.dom.test.tsx
node --import tsx src/components/skill-editor/workflow-mode/v2/WorkflowV2LibraryEntry.dom.test.tsx
node --import tsx src/components/skill-editor/workflow-mode/v2/workflow-v2-publish.test.ts
node --import tsx src/components/skill-editor/workflow-mode/v2/workflow-v2-copy.test.ts
node --import tsx src/components/skill-editor/workflow-mode/v2/workflow-v2-definition.test.ts
node --import tsx src/components/skill-editor/workflow-mode/v2/workflow-v2-test-surface.test.ts
node --import tsx src/components/skill-run/BatchCheckSummary.dom.test.tsx
node --import tsx src/components/skill-run/PatientRecordRun.dom.test.tsx
node --import tsx src/components/skill-run/UnifiedSkillRunPage.workflowV2.dom.test.tsx
node --import tsx src/lib/skill-launch.test.ts
node --import tsx src/components/capabilities/CapabilityLibraryPage.actions.dom.test.tsx
node node_modules/typescript/bin/tsc --noEmit --incremental --tsBuildInfoFile ../.codex-out/validation/tsconfig.tsbuildinfo
```

后端使用主 checkout 已安装的 Python 依赖，应用与测试代码从当前 worktree 导入；前端复用已安装依赖的 symlink，没有导出仓库副本。临时目录设置到 `.codex-out/tmp`。测试 bootstrap 使用 mock 路由、独立 Redis、网络/数据库隔离；`YXDP2_TEST_MODE=1` 禁止加载真实 `.env`。独立随机命名的 `batchux_*_test` 数据库由本轮创建；外层 `finally` drop 并再次查询确认不存在。只为这些显式临时测试设置 `ALLOW_UNSAFE_REPO_STORAGE=true`，满足所有临时文件在 `.codex-out` 的约束。

可重复命令（仓库根目录）：

```bash
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python .codex-out/run-backend-validation.py targeted
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python .codex-out/run-backend-validation.py full
```

外层实际执行 `python -m unittest discover -s backend/tests -p 'test_*.py' -v`；完整命令和隔离变量在上述脚本。日志与数据库删除证明分别为 `.codex-out/validation/{targeted,full}/tests.log`、`result.json`；前端最终矩阵为 `.codex-out/validation/frontend-final-results.json`，首次失败及修正后复查日志保留。首次前端失败是源码合同仍匹配旧的按钮 disabled 表达式；已更新为包含 readiness loading，重跑通过。核对面板测试中的旧平台能力 fixture 也同步为当前目录结构。

## Claude 浏览器截图复验步骤（待 Claude 执行）

本轮未启动/切换运行栈，未执行 Claude 浏览器复验，没有声称已取得截图。先确认浏览器对应的前后端实际服务当前修复代码；所有截图/下载放 `.codex-out/screenshots/`，页面内容需要脱敏。

本机真实库只读。下面的发布、批准写操作只能在专用验收环境/专用验收对象进行，不取消真实对象发布、不补写真实审批记录、不触发模型重跑。真实 wrapper 当前已发布，不能用它冒充“未发布可发布”的正例；没有合格验收对象的步骤应明确记录“未验”。

1. **已发布固定视图 + 批量入口（真实对象，可只读验证）**
   - 管理员打开 `/skill-studio/flow/a24a56ef-2498-4951-bf1b-404a53a15af1?version_id=7e815907-b3d7-43c7-ab62-8a41955c5fa0&view=readonly`。
   - 截图 `01-fixed-published.png`：图仍只读；显示“发布状态：已发布”；不出现重复发布按钮；有“前往批量检查”。
   - 点击该链接，检查 URL 固定为 `/skills/2b37e769-dfcf-42e3-8e2c-32dddb510e1c/run?skill_version_id=fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516&batch=1`。
   - 截图 `02-batch-entry.png`：批量病历选择与批量关注范围已展开。不要点击开始批量检查。

2. **未发布正反例（专用验收对象）**
   - 打开尚无同版本完整成功 `studio_eval` 证明的固定 wrapper，截图 `03-publish-blocked.png`：未发布、完整流程测试还未通过、发布禁用。
   - 打开已满足原有发布证明的未发布 wrapper，截图 `04-publish-ready.png`：配置/完整测试已通过，发布可用。打开确认弹窗，确认刷新检查期间按钮禁用；发布后刷新应显示已发布。
   - 如果准备证明需要新真实模型运行，停止这一复验项并记未验，不调用生成模型。
   - 发布该精确 wrapper 后，检查 publish 响应 warnings 不含“尚未绑定任何知识库文档”，截图 `05-wrapper-publish-result.png`（响应只截状态和 warnings）。普通需要 KB 的能力仍提示缺少绑定，后端反例测试已覆盖。
   - 用可读取同一固定 wrapper 的普通成员/非管理员打开页面，截图 `06-member-no-publish.png`：无发布按钮，并有仅限管理员提示；在验收环境直接调用该 wrapper publish 应为 403，发布状态不变。

3. **历史试跑、正式运行与 Excel（真实对象，可只读验证）**
   - 打开 `/skill-runs/71f417c5-58da-4ebb-bc25-728bba05dde3`。截图 `07-trial-summary.png`：3 份中不适用 1、部分完成 1、未完成 1；第 2 份 1217263 显示“不适用（检查已完成）”、0 问题/0 未检查；第 3 份 1223249 保持未完成/16 未检查。
   - 打开 `/skill-runs/073086d7-d0f8-4f8f-a29f-e9f9a67f4fdd`。截图 `08-formal-summary.png`：部分完成 2、未完成 1；1217263 保留 2 条问题，不变成不适用；1223249 仍未完成。
   - 两页下载 Excel 到 `.codex-out/screenshots/`，截图 `09-xlsx-trial.png`、`10-xlsx-formal.png`：逐份状态、总体份数和 16 个未检查条目与页面一致；总体计数中有完整状态口径。下载文件包含业务内容，不提交仓库。

4. **备注输入、批准与刷新回显（专用验收对象）**
   - 在单份 encounter 能力的已保存版本试跑面板，使用已存在、有效且尚未核对的试跑证明；不要运行新的真实模型试跑。
   - 管理员输入“代核：已逐项核对事实与原文出处；补充说明已记录”，截图 `11-approval-note-input.png`。
   - 点击确认核对，查看请求包含原 run_id 和 note；刷新页面，截图 `12-approval-note-receipt.png`：已核对者/时间/范围与备注同时显示。
   - 验收环境检查版本批准记录和对应审计事件的 note 一致；超出 2000 字符的 API 请求返回 422。普通成员无备注输入和批准按钮；旧批准无备注仍正常显示。

交付为当前 worktree 的未提交修复；代码就绪与 Claude 后续浏览器截图是不同证据，不互相代替。新汇总状态需要本次前后端配套使用。所有四项已完成代码、相关自动测试及真实数据只读投影验证；本轮没有提交、推送、合并或部署。

READY
