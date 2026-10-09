# AI 批注 PR5：能力模式原文高亮与批注列表

状态：**READY（仅 PR5 实施与离线交付；不是浏览器/真实模型验收或上线结论）**。

## 冻结目标与范围

在第 1 期共用填写页的能力模式消费 PR4 分析 API，让用户逐栏核对意见并自行修改原文。完成条件：七栏顺序分析、进度/取消/手动重试、原文高亮和列表双向定位、底部定位回退、建议可忽略、编辑/依赖变化失效、当前平台必改阻止生成；现有前端脚本、tsc、平台验收零跳过、test-all 通过。

起始与验证基线：`feat/authoring-v3-ai-annotations-pr5`，HEAD 和本机 origin/main 均为 `5a4a6992a7c23dd84c7859614cb2af681b31bfbc`。开始仅有用户的未跟踪 `.codex-out/`，原样保留。已读 AGENTS.md Decision and Execution Standard、两份最高优先级架构文档、技能创建协议及获批 PR5 计划。此任务复用已批准的 authoring owner 与 PR4 API，不创建或修改业务 skill，不重新申请接线审批。

原始因果链：已保存 PG revision 的 PR4 分析结果已有可靠定位和服务端确定性生成复查，但填写页没有消费它们。最小解决方案是扩展原 FormPage/SectionFields 和 UI 组件，保留已有保存、文件/依据选择、目录、检查项核对和生成。没有后端生产改动、新 API/DDL、模型或预算变更。

## 实现

- `use-authoring-analysis.ts`：初始化已保存 revision，按 purpose/input/checks/steps/output/basis/notes 顺序请求，每栏独立 attempt；空栏采用服务器已完成状态，不发模型请求。失败保留已完成意见并允许只重试失败栏，不自动重试模型。取消立即停止前端后续调用并通知服务端，初始化期间取消、编辑期间迟到输出、新轮分析覆盖竞争均由请求序号和原文快照隔离。
- 同一 form 任意文字、名称、处理选择、文件角色/依据或保存 revision 改变，都标记整组旧批注待重新分析、撤下高亮并停止继续调用。GET 在闲置时每 10 秒及页面重新获得焦点时核对依赖 freshness/过期；不自动恢复模型调用。404/410 明确告知分析已过期，原文仍保留。切到流程或载入另一份 form 不展示前一份批注。
- `AnnotatedField.tsx`：保留原生 Textarea 的光标、输入法、滚动和 resize。在同栏目增加有高度上限的原文批注视图，点击高亮看意见；编辑仍用原文本框。独立视图避免 textarea 覆盖镜像错位，不改变原文，不提供替换。UTF-16 坐标与当前切片逐字核对；错误/重复/缺失引文不取首次命中。重叠分段保留所有批注 ID，连续点击重叠区可逐条定位。
- `AnnotationList.tsx`：栏目底部显示原话、问题、建议及关联栏目入口。点击定位选择编辑框中的对应原文并滚动到高亮；没有可靠位置、原文过期或建议已忽略时回退该批注。必须修改仅显示宿主平台来源且有规则证据的结果；模型伪造 kind 仍展示为建议。忽略/恢复仅改变本轮展示，不保存、更改或替换原文。
- PR4 的数据依赖比较和 unavailable/unprojected checks 也显式展示；未知表头/数据结构只提示核对，不变成平台必改。没有这些未核对项目、普通批注和平台问题的已完成模型目标才显示“AI 没发现明显问题，请你再核对一遍”。空栏、失败、取消和未完成目标不冒充已分析无意见。
- `AnalysisPanel.tsx`：复用 Card/Button 和既有布局；AI 入口/重试/取消使用次级按钮，原生成操作仍是页面主操作。进度逐栏呈现，旧结果标记待重新分析，所有平台固定问题可见。未解决的当前平台必改禁用生成按钮，后端仍按 PR4 重查当前平台事实；服务端拒绝生成显示中文提示并保留原文。AI 未使用、失败或取消不新增生成门。
- 流程模式不渲染分析入口/批注 slot。共用 SectionFields 的原文和其它功能继续复用。没有另造页面、保存逻辑、目录或文件选择器。

窄屏处理使用现有响应式单列/侧栏布局，新增内容均有 min-w-0、文字换行、长串 anywhere 和高亮区内部纵向滚动。这里只能证明代码约束；1440/390 实际无横向溢出、真实滚动/焦点和视觉一致性由 Claude 浏览器验收，未声称已验证。

## 测试

- 改动前 `npm run test:authoring-forms`：86 项通过（API 6、分析 API 7、填写页 40、流程页 33）。
- 最终同脚本：122 项通过，零失败、零跳过（6 + 7 + 70 + 33 + 6）。新增填写页批注用例 30 项，高亮纯函数 6 项。新增高亮测试已加入既有 `test:authoring-forms`，原脚本内容保留。
- 填写页覆盖：七栏顺序/保存 revision；未保存禁用；流程不开放；空栏跳过及必填平台提示；emoji/换行 UTF-16 双向滚动/选择；输入法组合事件、textarea 滚动；重叠点击、重复/缺失/字段级定位回退、错误坐标；建议忽略/恢复无原文写入；模型伪必改降建议；平台必改不可忽略且禁止生成；传输与服务器目标部分失败及新 attempt 单栏重试；初始化/在途取消和迟到拒绝；本地编辑/保存/处理选择/依据变化失效；取消后新分析隔离；GET 过期/服务端依赖 stale；服务端拒绝生成；未知数据比较与未核对平台项目不冒充无意见。
- 高亮纯函数覆盖：emoji/CRLF/空格完整保留、重叠/相同区间所有 ID、重复引文、缺引文/空引文/负数/小数/越界坐标、编辑后定位失败、3,000 字长行。
- `tsc --noEmit --incremental false`：通过。
- `backend/tests/unit/test_authoring_form_frontend.py` 写死计数同步为 tests/pass 70；新增 `test_authoring_annotations_frontend.py` 离线调用高亮安全用例。manifest 原分组保留，只在末尾追加新组。
- 平台验收：首轮 2080 项、错误 0、跳过 0、失败 1。原因是脚本开始后增加最后 2 个展示边界用例，Python 已加载期望 tests/pass 68，而 DOM 实际 tests/pass 70 且零失败；不是前端交互失败。已冻结最终代码和计数，用新的测试库完整重跑，最终完整重跑 2080 项，失败 0、错误 0、跳过 0，354.677 秒，退出 0。日志 `/tmp/authai-pr5-acceptance-final.log`。
- `scripts/test-all.sh`：后端 14406 项，失败 0、错误 0、既有跳过 114，831.041 秒；HMAC proxy 3 项通过；完整脚本退出 0。新增 36 项前端用例及平台验收均零跳过。114 项现有条件跳过不作为本轮已验证证据。独立 `authai_pr5_full_20261009_test`；启动前 pg_stat_activity=31。

日志：`/tmp/authai-pr5-baseline.log`、`/tmp/authai-pr5-tests.log`、`/tmp/authai-pr5-tsc.log`、`/tmp/authai-pr5-acceptance.log`；实现/测试 13 文件冻结 hash：`/tmp/authai-pr5-implementation-hashes.json`。

## 隔离、限制与交付阶段

平台验收显式使用独立 `authai_pr5_acceptance_20261009_test`；启动前 pg_stat_activity=37（低于 60）。所有 PG/网络访问走 test_env 隔离，模型为替身，私有测试 Redis/临时 storage，不连接应用 Redis/Qdrant。临时软链仅主仓现有 backend/.venv、frontend/node_modules、agent-runtime/node_modules；已全部删除，三处路径检查均不存在。本轮三个测试库已删除，pg_database 查询剩余数 0，未终止其他库/服务的连接。

未写 pharmacy_review、重启服务、调用真实模型、SSH、commit/push、修改模型/预算/证据门。没有部署或发布。浏览器截图、1440/390、真实模型 A 长稿质量/时延验收按用户分工由 Claude 负责；离线通过不能证明真实模型质量或入口已满足上线门槛。

Now：仅 PR5 能力模式 UI/API 消费和离线回归。
Later：Claude 浏览器/真实模型验收，以及 PR6 流程分析；本轮未实施。
Not needed：textarea 覆盖镜像、新表/服务/后台 job、自动改文、共享模型或证据政策变更。


## 最终交付证据

| 项目 | 证据 |
| --- | --- |
| 前端 122 项 / tsc | `/tmp/authai-pr5-tests.log`、`/tmp/authai-pr5-tsc.log` |
| 平台最终验收 2080 项、零跳过 | `/tmp/authai-pr5-acceptance-final.log` |
| test-all / HMAC proxy | `/tmp/authai-pr5-test-all.log` |
| 隔离记录 | `/tmp/authai-pr5-acceptance-isolation/`、`/tmp/authai-pr5-acceptance-final-isolation/`、`/tmp/authai-pr5-full-isolation/` |
| 冻结实现/测试 13 文件 hash | `/tmp/authai-pr5-implementation-hashes.json`；最终复查漂移 0 |

三轮隔离记录各只包含其对应独立测试库，nonlocal-attempts.log 均为 0。最终 git diff --check 通过，index 空，HEAD 保持起始 SHA；工作区仅本轮 13 个实现/测试文件、报告及原有 `.codex-out/`。未 commit/push/merge/release。

## 外部 main 推进

结束时只读发现本机 origin/main 被其他任务更新为 `101b2a0239cce4036b241c57d016a4090ff06bc2`（#833 检索词项评分、#834 输入原文依据）。本轮没有 fetch/rebase/merge。已检查 HEAD..origin/main：本轮填写页、SectionFields、api.ts 和 form analysis/compile owner 无增量；远端新增了独立回归和 manifest 分组。后续整合须保留远端分组并把 PR5 新组追加在末尾。所有通过结果属于起始 `5a4a6992a7c23dd84c7859614cb2af681b31bfbc` 加本轮 PR5 增量，没有声称已验证推进后的 main。
