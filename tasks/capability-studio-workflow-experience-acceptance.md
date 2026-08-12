# 能力中心、创作中心与 Workflow 运行体验验收

日期：2026-08-12
分支：`codex/capability-studio-workflow-experience`
基线：`0caf08c4149b989ea19b0c7c2173760db37a75aa`
范围：开发计划 PR1–PR6；不包含提交、推送、合并或发布。

## 结论

计划定义的账户能力投影、成员创作/导入、Workflow 独立运行、业务安全执行记录和统一运行工作台已形成闭环。前端构建、目标单元/DOM 测试、真实浏览器流程、真实本地 Workflow 运行和数据库核对均通过。Claude 经五轮发现—修复—复审后最终 `APPROVE`，当前开发结论为 **READY**。

## 产品行为

- `/my-skills` 以 `全部 / Skill / Workflow` 为顶级类型，支持归属、生命周期、分类、搜索、分页与真实动作；本人草稿可见但不可运行。
- Workflow 卡片的主运行入口固定进入 `/skills/{skillId}/run`，不再被旧 `general_run -> chat` 元数据带离统一运行工作台。
- `/skill-studio` 首屏只有 `新建 Skill / 新建 Workflow / 导入能力` 三个同级入口，下方仅显示本人最近六条工作；无推荐 Workflow、临床结构化 Method 或重复管理列表。
- member 可进入 Studio、创建 Workflow、导入个人草稿并继续编辑本人对象；viewer 不可创建、导入、编辑或运行。
- Workflow 运行完成后只显示工作台，运行前的大表单不与结果堆叠；“再次运行”可回到输入态。
- 结果按文本、结构化数据、表格、证据、产物、警告和专用报告组合渲染；执行记录为可滚动的连续文字流。
- 普通运行者只读取 `/progress` 业务投影；作者或管理员在同时拥有 run ACL 时才可按需读取折叠的原始技术事件。

## 自动化验证

| 验证 | 结果 | 说明 |
| --- | --- | --- |
| `npx tsc --noEmit` | 通过 | 包含重写后的 capability-center E2E 规格类型检查 |
| `npm run build` | 通过 | Next.js 55 个页面构建完成，包含 `/skill-studio/import` |
| `npm run test:workflow` | 通过 | Workflow Studio、V1/V2 编辑与运行、authoring 等聚合测试 |
| `npm run test:capability-center` | 通过 | 72 physical = 72 tracked = 72 registered；未修改真实 Git index，使用临时 index 纳入新路由 |
| `RunWorkbench.dom.test.tsx` | 通过 | 工作台结果/日志切换、模块渲染、技术详情与再次运行 |
| `runExecutionTimeline.test.ts` | 通过 | 业务安全投影与文字时间线 |
| capability/authoring 后端组 | 326 tests OK | 能力投影、权限矩阵、会话、Skill/Workflow apply |
| Workflow V2 后端组 | 300 tests OK | flag、schema、runtime、grounding、Studio 投影与运行表面 |
| skill-run 后端组 | 43 tests OK | 统一路由、progress、run ACL、raw technical gate |
| import/package 后端组 | 68 tests OK | local/remote package、SSRF/redirect、GitHub 回归 |
| 最终 Claude closure 相关组 | 94 tests OK | remote/GitHub import 55 + skill-run 39；Codex 同范围复跑 94 项通过 |
| `git diff --check` | 通过 | 无空白错误 |

说明：测试日志中的模拟 provider failure、invalid workflow、event store unavailable 是对应失败语义用例的预期输入，测试组最终均为 `OK`。

## 真实浏览器验收

本地预览：`http://127.0.0.1:3100`，API：`http://127.0.0.1:18000/api/v1`。运行时启用 `skill_studio`、`general_engine`、`general_workflow_v2` 与 `execution_view_v1`；LLM 使用 mock，输入不含敏感信息。

- 1440×900 与 1280×800 均验证 `/my-skills`、`/skill-studio`、导入页、Workflow 输入页、结果页、执行记录页，无横向溢出。
- Workflow 类型页可见 7 个可运行卡片；逐一核对主动作 href，全部符合 `/skills/{skillId}/run`。
- Workflow V2 输入字段来自开始节点；真实运行后结果来自持久化 run，9 条原始事件合并为 6 段业务文字。
- 结果态不再显示“运行前准备”；结果/执行记录切换、技术详情折叠与“再次运行”有效。
- 页面 console error/warning 检查为 0。

截图与组合对比位于：

- `tasks/capability-studio-workflow-experience-acceptance/my-skills-1440x900.png`
- `tasks/capability-studio-workflow-experience-acceptance/skill-studio-1440x900.png`
- `tasks/capability-studio-workflow-experience-acceptance/workflow-result-1440x900.png`
- `tasks/capability-studio-workflow-experience-acceptance/workflow-execution-log-1440x900.png`
- `tasks/capability-studio-workflow-experience-acceptance/capability-pages-comparison.png`
- `tasks/capability-studio-workflow-experience-acceptance/workflow-result-comparison.png`
- `tasks/capability-studio-workflow-experience-acceptance/workflow-log-comparison.png`

完整视觉结论见项目根目录 `design-qa.md`。

## 真实运行与数据库证据

### 账户能力投影

- 当前 Workflow 类型投影共 11 项，其中 7 项可运行；逐一核对主动作均进入 `/skills/{skillId}/run`。
- 旧选择器会把 30 个历史版本误判为草稿；新选择器保留 9 个真实的发布后草稿，并排除 21 个因发布而降级的历史版本。
- 本人草稿继续可见但不可运行；共享/安装权限与 viewer/member/admin 边界未改变。

### Workflow V2（作者/管理员视角）

- run ID：`54a66c63-23a4-4f9c-a8ab-e7da956c607a`
- skill：`decc0a70-1b02-418d-8a51-ef6849a20306`
- version：`46174749-a8d7-445b-8f00-0abca4625290`
- 数据库事实：`status=success`、`runtime_mode=workflow`、`duration_ms=15`、事件序列 `1..9`。
- `/progress?after_seq=0`：`event_count=9`、`next_after_seq=9`、`technical_access=true`；节点标题为“正在执行开始 / 生成回答 / 输出结果”等业务文案。

### 已共享 Workflow（普通 member 视角）

- run ID：`9df6d068-d5b0-45c6-9b8a-434bfacb8c61`
- skill：`7f9aef1d-8dfb-49c8-89e0-2b0c74b9ca32`
- version：`a9bceabf-df14-43c8-8ed9-aa329a9a7e88`
- user：`07334afc-c677-42d4-8c4b-517e2e766451`（member）
- 数据库事实：`status=success`、`runtime_mode=workflow`、`duration_ms=39`、事件序列 `1..4`。
- 普通详情返回 `events=[]`；`/progress` 返回 4 条业务事件且 `technical_access=false`。
- 同一用户直接请求 `/events` 返回 `403 technical run events require ability author or admin`。

## 回退与边界

- `execution_view_v1=false` 时保留旧运行页；`general_workflow_v2=false/unknown` 时 V2 创建与运行 fail closed。
- 本任务未新增 Workflow 主表、未重画 Workflow 编辑器、未改变发布门禁、未增加图形化执行拓扑。
- 本任务未提交、推送、合并或部署。

## Claude 闭环

- Round 1：发现历史草稿误判、本地 Workflow V2 导入格式、admin/personal 导入边界、执行分组、测试接线和死分支等问题；Codex 全部修复。
- Round 2：前述问题关闭；发现 admin 显式 tag pin 被当作 branch，以及增量游标并发风险；Codex 修复。
- Round 3：xhigh 调用在完成自有基线测试后 63 分钟无报告输出，作为异常调用终止，未把它计作评审结论。
- Round 4：窄范围只读复审发现 3 个 P2：摘要服务遗留误导游标、review DB 分支缺回归测试、个人 tag URL 不能解析；Codex 全部修复。
- Round 5：Claude 独立复核生产路径，remote/GitHub import 55 项与 skill-run 39 项通过；无剩余 P0/P1/P2，最终 verdict：**APPROVE**。

最终开发结论：**READY**。未提交、推送、合并或部署；这些仍需单独授权。
