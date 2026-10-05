# 批量运行详情页汇总修复

结果：根因在 `SkillRunDetailPage` 的页面选择条件，批量汇总遗漏了独立于 `execution_view_v1` 的入口。已补齐，保持全局开关关闭。仅改前端；PPI 原有入口正常，无需改其生产逻辑。

## 目标与边界

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-batchview`。
- 分支：`fix/batch-summary-view`；检查时 HEAD 与 `origin/main` 均为 `2d47c67645f7e201d977d898cf8d55e9e6fc304e`，包含 #683。
- 完成条件：真实 API 形状的批量运行详情，在开关关闭时直接挂载 `BatchCheckSummary`，显示逐份状态、计数、子报告链接、Excel 导出入口；排队中的批次也可显示。核验 PPI 同类分支，完成 tsc 与相关前端回归，提供截图复验步骤。
- 不调用真实生成模型，不读取 `.env`，不导出仓库副本，不改数据库、后端或运行服务；未 commit/push/merge。

## 根因证据

只读调用本机 `http://127.0.0.1:8000/api/v1`：

1. `GET /features` 返回 `execution_view_v1=false`。
2. 两条 `GET /skill-runs/<id>` 均返回以下详情形状。不存在缺少 `kind` 或多层包装的问题。

```json
{
  "runner_scope": "general",
  "status": "success",
  "ability_kind": "workflow",
  "capability_type": "general_prompt",
  "analysis_result": {
    "batch_check_summary": {
      "kind": "encounter_batch_summary_v1",
      "counts": {},
      "items": [],
      "unfinished": false
    }
  }
}
```

上面是结构摘录；真实 `counts/items` 非空，另外含 `run_id/wrapper_version_id`。

| 运行 | 专用汇总 GET | 与 detail 中汇总一致 | 逐份状态 | 计数 |
| --- | --- | --- | --- | --- |
| `073086d7-d0f8-4f8f-a29f-e9f9a67f4fdd` | 200 | 是 | partial、partial、not_completed | total=3，partial=2，not_completed=1，issue_count=7 |
| `71f417c5-58da-4ebb-bc25-728bba05dde3` | 200 | 是 | partial、not_applicable、not_completed | total=3，partial=1，not_applicable=1，not_completed=1，issue_count=5 |

3. 后端 `skill_run_router_service.get_skill_run_detail` 根据 `_batch_check` 调用 `batch_check_service.summary`，把结果置于 `analysis_result.batch_check_summary`。因此用户提供的 `output_object_json={reports,batch_status}` 不需要在前端再解析，当前 detail API 已提供规范投影。
4. 修改前页面条件为 `executionViewEnabled || tableReview`。开关关闭且批次不属于 PPI 时，直接返回 `GeneralSkillRunDetailView`，后者通过 `StructuredResultPreview` 显示“分析结果包含 1 个字段：batch_check_summary”。`GeneralRunWorkbenchView` 与它的 `workspace={<RunResultRenderer .../>}` 根本没有挂载。
5. `RunWorkbenchShell` 默认 tab 是工作区，且没有针对 workflow 隐藏 workspace 的条件。`ability_kind=workflow` 只影响工作台标题，不是故障原因。

因果链：真实 summary 有正确 kind → 开关关闭 → 页面条件遗漏 batch → 进入旧版详情 → 专用 renderer 分支不可达 → 只看到结构字段说明。

本机无需登录即可使用已有 debug actor `default`（`/auth/me` 返回 admin）；`X-User-Id: admin` 是无效的持久化用户 ID，会返回 401。未创建认证凭据、未修改认证设置。API 证据只保存字段名、路由元数据、计数和状态至 `.codex-out/live-api-shape-evidence.json`，未保存患者文本或标识。

## 修改

| 文件 | 修改及必要性 |
| --- | --- |
| `frontend/src/components/skill-run/SkillRunDetailPage.tsx` | 从 `analysis_result.batch_check_summary.kind` 识别批次；入口改为 `executionViewEnabled || tableReview || batchCheck`，关闭根因路径。普通运行继续遵守开关，case 运行继续走原有详情。 |
| `frontend/src/components/skill-run/BatchCheckSummary.tsx` | 增加“逐份检查结果”标题，让已存在的逐份状态列表有明确、可搜索的入口。复用已有卡片、计数、链接和导出逻辑。 |
| `frontend/src/components/skill-run/__fixtures__/batch-check-detail.json` | 来自第二条真实 API 返回，保留完整 detail/summary/inputs 结构、空值、枚举和计数；所有原始自由文本、ID、标签、时间与哈希先替换为合成值再写入文件。 |
| `frontend/src/components/skill-run/SkillRunDetailPage.summary.dom.test.tsx` | 挂载真实详情页、工作台、renderer 和汇总组件，mock 网络边界与下载落盘边界，覆盖页面选择而非仅测孤立组件。 |
| `frontend/package.json` | 将页面回归加入现有 `test:execution-view`，后续执行该命令即可发现此类入口遗漏。 |

专用组件仍通过各自的汇总 API 读取，保留实时访问检查；不会将 detail 中的旧汇总直接当作已授权内容展示。

## PPI 同查

- 后端 `_table_review` 已投影 `analysis_result.table_review_summary`；renderer 检查 `kind=ppi_table_review/v1`。
- 页面原本就含 `tableReview` 特判。修改生产代码前，PPI 的开关关闭/开启两种页面 DOM 测试均已通过，随后批量页面用例在“batch summary must mount from the page”断言失败。这独立证明 PPI 没有本次入口遗漏。
- 本机历史 PPI 专用汇总读取返回 403；代表样本 `9f1a48aa-def1-4872-b195-b4f3bacc5f58` 返回 `TABLE_REVIEW_ACCESS_DENIED`。没有绕过源文件/指南访问控制。PPI DOM 数据根据现有 `table_review_service.summary/table_review_projection` 契约构造，复用已实测的 general/workflow 详情外壳；**不是成功读取真实 PPI 汇总的证据**。
- PPI 的访问问题属于另一层，不扩大本次修复范围。

## 已执行验证

命令在本 worktree 的 `frontend` 运行。复用主 checkout 已安装的 `node_modules`（依赖目录软链接），未复制仓库或安装包。所有日志和 TypeScript 缓存放在根目录 `.codex-out`。

| 验证 | 结果 | 证据 |
| --- | --- | --- |
| 修改前页面 DOM | PPI false/true 均通过；batch false 复现失败，exit=1 | `.codex-out/summary-dom-before.log` |
| `node_modules/.bin/tsc --noEmit --tsBuildInfoFile ../.codex-out/batch-summary-view.tsbuildinfo` | exit=0，无类型错误 | `.codex-out/tsc.log` |
| `npm run test:execution-view` | exit=0；timeline、既有 workbench DOM、新页面 DOM 均通过 | `.codex-out/execution-view-tests.log` |
| `node --import tsx src/components/skill-run/BatchCheckSummary.dom.test.tsx` | exit=0；不适用/未完成计数、链接、撤销访问刷新通过 | `.codex-out/batch-component-test.log` |
| `node --import tsx src/components/skill-run/skillRunReportShell.test.ts` | exit=0；5 个既有 shell 用例通过 | `.codex-out/report-shell-test.log` |
| `node --import tsx src/components/skill-run/PatientRecordRun.dom.test.tsx` | exit=0；既有病历入口、批量入口及患者报告回归通过 | `.codex-out/patient-run-test.log` |
| `git diff --check` | exit=0 | 最终工作区检查 |

新增页面 DOM 共 **9 个场景**：PPI 开/关 2 个；batch 开/关/缺少 flag 3 个；刚创建的 queued batch 1 个；普通工作流开/关 2 个；case 原有路由 1 个。批量场景检查默认工作区、3 条逐份状态、计数、报告 href、正确 run_id 的导出调用及文件名；撤销访问后清除旧结果并禁用导出。PPI 检查计数、逐处方结果、分组区域及正确导出调用。测试禁止意外真实 fetch。

未改后端，因此没有启动独立测试库或运行后端全量测试。没有真实新运行、模型调用、浏览器截图或实际 Excel 工作簿内容验证；DOM 导出验证证明按钮调用正确的下载函数并交付 Blob。

## Claude 截图复验步骤（待执行）

1. **先确认浏览器访问的前端实际加载本 worktree 的代码**。如果 `3000` 仍服务主 checkout，刷新它不能验证本次变更；使用已服务本 worktree 的前端实例或由 Claude 选择隔离预览。无需重启后端/worker，也不要启用全局 `execution_view_v1`。
2. 本机 admin 打开 `<本 worktree 前端 origin>/skill-runs/71f417c5-58da-4ebb-bc25-728bba05dde3`，刷新并等待汇总 GET 完成。复用已有运行，**不要点“开始批量检查”或“继续检查”**，避免触发生成。
3. 默认应选中“工作区”，显示“批量检查”“逐份检查结果”、共 3 份、部分完成 1、不适用（检查已完成）1、未完成检查 1、问题提示 5、已知未检查条目 16；计数以当次 GET 为准。全文搜索“逐份”必须命中标题。主结果不再是“分析结果包含 1 个字段：batch_check_summary”。截图保存至 `.codex-out/batch-summary-view-overview.png`，涉及患者标识的截图仅留本机，分享前遮蔽。
4. 滚动逐份区域，确认 3 份均展示状态与固定版本；“未完成检查”项显示未检查 16，“不适用”项显示未检查 0。每份已有报告的“查看子报告”href 应等于当次汇总 API 的 `report_url`。截取 `.codex-out/batch-summary-view-items.png`。
5. 在新标签打开一个“查看子报告”，确认进入该 child_run_id 的详情；回到批次页点“下载 Excel”，确认浏览器下载 `批量检查.xlsx`，网络为 `GET /api/v1/skill-runs/<父 run_id>/batch-check/export`。下载文件和截图均留 `.codex-out`。本次不把按钮调用的 DOM 结果等同于此浏览器下载验收。
6. 同样访问 `073086d7-d0f8-4f8f-a29f-e9f9a67f4fdd`，应显示 3 份、部分完成 2、未完成检查 1、问题提示 7（以现场 API 为准）；截图 `.codex-out/batch-summary-view-second-run.png`。切换“执行记录”后可查看记录，再回工作区仍可读取汇总。
7. PPI：选择一个**当前文件、指南、运行均有读取权限**的既有 PPI run_id，先确认 summary GET 为 200 且 kind 为 `ppi_table_review/v1`，再打开详情。保持开关关闭，确认“PPI处方点评结果”、计数、按科室/医生分组、逐处方结果与“下载 Excel”；截图 `.codex-out/ppi-summary-view.png`。如果仍为 `TABLE_REVIEW_ACCESS_DENIED`，记录 403 与 run_id，不能把该样本标为展示验收通过，也不要修改 ACL 或重新执行模型来绕过。

Now：页面入口修复、真实形状 DOM 回归、报告已完成。Later：Claude 对实际前端 bundle 的截图及实际下载复验；PPI 可读既有样本的浏览器验收。Not needed：后端改动、重新生成报告、全局开关/模型/部署策略修改、通用 renderer 重构。

READY
