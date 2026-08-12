# Claude 首轮开发计划评审

> 评审对象：`tasks/capability-studio-workflow-experience-development-plan-2026-08-11.md`
> 评审方式：Claude Code Sonnet / high，只读 `Read`、`Glob`、`Grep`，结构化限项评审
> 日期：2026-08-11
> 结论：`CHANGES REQUIRED`

## 总结

计划的目标、验收条件、页面结构、数据契约与多数代码证据可以在当前仓库中核实，方向合理，也没有越界到生产实现。但仍有 2 个会导致实现返工或功能回归的 P1：编辑器契约遗漏现有 Chart/临床工作台分支；远程导入误把耦合 listing/auto-publish 的 GitHub 单体流程当成可直接复用的无副作用 helper。另有 3 个 P2 需要在开发前修正文义或证据。

## Findings

### P1-1 `editor-kind-chart-gap`

**问题**：`editor_kind` 契约遗漏 Chart/临床方法编辑分支。

**代码证据**：`frontend/src/lib/skill-studio-navigation.ts` 的 `getSkillStudioEditorHref` 先判断 `isWorkflowStudioSkill`，再判断 `isChartStudioSkill`，后者会进入 `/skill-studio/chart/[skillId]`；该路由在 `product-capability-registry.json` 中仍为 admin-only。计划只定义了 `conversation | workflow_v2 | package_report | none`。

**影响**：按计划统一“继续编辑”路由后，既有 Chart/临床方法 Skill 可能被误导到 conversation 或 none，违反既有 Chart-QC 无回归要求。

**必须修订**：增加 `chart_studio`，并在能力投影、应用后路由和 `skill-studio-navigation.ts` 任务中显式保留现有 Chart 判定信号与管理员权限边界。

### P1-2 `github-import-monolith`

**问题**：PR2 误判 `github_import_service.py` 已有可直接复用的 fetch/normalize/scan helper。

**代码证据**：`import_skill_from_github` 是同一函数内的三阶段流程，包含市场 listing 查重/刷新与 `auto_publish` 编排；当前没有独立、无市场副作用的远程暂存入口。

**影响**：实施时必须临时扩大范围拆服务，或错误调用完整入口并触发 listing/auto-publish 副作用。

**必须修订**：把“抽取无副作用的远程获取/解析边界”列为 PR2 的明确任务，定义输入输出、禁止的 DB 副作用和独立测试，再由个人 package stage 调用。

### P2-1 `ssrf-redirect-gap`

**问题**：计划要求逐跳重验 SSRF，但现有 URL 回退路径只检查初始 URL，然后用 `follow_redirects=True` 自动跟随。

**修订要求**：明确逐跳检查是 PR2 新增的安全能力，不是可直接复用的现有能力；为重定向到 private/loopback/link-local/reserved/multicast、域名切换和超限链路增加独立测试。

### P2-2 `stale-list-cite`

**问题**：计划称 Studio 有“重复全量列表”，当前代码实际是一个分页全量“我的能力”表格。

**修订要求**：改成“仍承载一份与 `/my-skills` 职责重复的全量列表”，不要误导为页面内部存在两份列表。

### P2-3 `studio-shared-source`

**问题**：Studio V2 test-run events 的 ACL 独立，但它与通用 `/events` 读取同一份 `general_run_events` 原始数据；“不受此变更影响”过于绝对。

**修订要求**：限定为“不受通用路由 ACL 收紧影响”；若事件内容或读取服务变化，必须同步验证 Studio 端，并在 PR4 加回归检查。

## Verdict

`CHANGES REQUIRED`
