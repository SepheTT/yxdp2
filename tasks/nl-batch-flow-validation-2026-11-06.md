# 自然语言固定批量流程：实施与验证记录

日期：2026-11-06。工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-nlflow`；分支：`feat/nl-batch-flow`。

## 已实现

- 现有 describe-first 识别批量目标并保存 `batch_plan`；复用 workflow 表单、prepare、session、Apply 与发布 owner。
- 三张工作卡确认对象、精确已发布子技能版本、父流程汇总要求；新建单份技能通过原 return context 返回同一任务，不暗中发布依赖。
- 默认包装与命名流程调用同一固定图 owner；继续使用现有表格／病历执行器与 batch_report_service。
- 父流程汇总要求、子版本编号与表格逐行／分组口径写入运行快照。逐行流程不会自动套用分组建议；宿主在读取材料及调用模型前阻止口径不一致。正式运行页也读取同一口径。
- 新流程发布证明校验精确父版本整批试跑、当前报告成功、对象台账与明细数量、逻辑明细哈希、报告要求及作者核对。改要求、改明细、继续批次、重做报告或改对象口径不能复用旧证明。
- D1：有效 member 仅可自助试跑、继续、发布自己的个人只读固定病历批量；子技能已发布、事实验收有效、逐份病历 ACL、原共享权限与新单份管理员验收保留。
- 报告附带宿主统计及阅读／引用限制。退出“原话另开空表单”和 sessionStorage 搬运；复杂流程的高级编辑与已有技能直接批量入口按原用途保留。

## 提交与 PR

- `9d547f7a0` — 父流程汇总冻结、D1 与报告证明。
- `652d41bb5` — 自然语言创建任务、固定包装与三卡视图、试跑／发布界面。
- Draft PR：<https://github.com/SepheTT/yxdp2/pull/1305>，目标 main，未合并。
- `52b12c3f3` — 报告门禁限定固定批量、表格对象口径贯通试跑与正式运行、旧核对失效显示、D1/API 与普通 member 病历流程测试。沙箱曾拒绝写入 Git index.lock，后续正常 git 提交成功；历史补丁保留作检查点，已不代表未提交工作。

## 已执行的验证

解释器：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`；`PYTHONPATH=<worktree>/backend`；已确认 `app.__file__` 指向 worktree。

- 第一阶段后端相关测试：129 项通过。
- 既有 workflow 表单、病历批量与需求描述相关测试：47 项通过。
- 最终相关后端复跑：106 项通过，包含真实 PG 的表格／普通 member 病历流程创建、精确子版本、生成幂等、不同父流程独立汇总、D1 拒绝边界、失效证明、表格输入口径与原执行器回归。
- 3 个因 worktree 缺少 Node 依赖而失败的测试模块，使用主仓既有 agent-runtime/node_modules 后复跑：21 项通过；没有安装新依赖。
- 最终发布证明／报告服务回归：96 项通过。
- 前端 `npx tsc --noEmit` 通过。
- `npm run test:authoring-forms`：318 项通过；BatchReportCard 3 项 DOM 测试通过；表格运行 DOM 测试（含固定逐行、必须分组、预览确认与失效）通过。
- `git diff --check` 通过。

全量命令在仓库根实际执行，未伪称全绿：`python -m unittest discover -s backend/tests -p 'test_*.py'`。

首跑 **15,373 项，8 failures、102 errors、106 skipped，耗时 1080 秒**。本次变化及环境相关失败已经修正／单独复跑；剩余基线问题：

1. **98 个 errors** 同属内容发布导出器拒绝 `skills.lifecycle_history`（`general_skill_unknown_field`）。未修改的主仓在同一安全测试环境、同一代表性用例上复现，输出精确字段 `skill.lifecycle_history`；没有扩展本任务去改内容发布协议。
2. **2 个 failures** 同属说明书目录缺失身份原因的预期差异：实际 `label_unconfirmed`，测试期望 `label_catalog_identity_incomplete`。同一用例的两个 subtest 在主仓复现。

因此，不能把这次全量测试描述为全部通过。

## 两条真实端到端：尚未通过

| 场景 | 实际状态 | run_id / 截图 |
| --- | --- | --- |
| ≤10 行真实处方表，从大白话到发布、正式运行、按科室汇总、打开 Word/Excel | 未执行 | 无 |
| ≤3 份真实病历，普通 member 作者从大白话到发布、正式运行与汇总 | 未执行 | 无 |

worktree 后端以正确 PYTHONPATH 试启动于临时端口 8100，在启动前安全预检退出；代码定位为 `settings_encryption_key_invalid`。没有读取或打印任何 `.env` 或 secrets，没有更换主仓正在运行的 8000/3000，没有绕过安全预检或使用 mock 冒充真实验收。已请求通过现有安全方式为 worktree 后端与报告 worker 注入配置，尚未获得就绪通知。真实模型调用数 **0**。

尚未验证：真实模型对两条原话的计划提取、单份新建分支的真实发布回接、试跑与正式运行的真实结果／数字／文件可读性及普通用户浏览器全过程。离线测试不能替代这些事实。

证据：`/Users/ryan/.yxdp2/qa/explore-20261106/feature-flow/evidence/`。该目录保存真实测试日志、主仓对照、未提交补丁；没有编造截图或 run_id。

**Verdict：PARTIAL。**
