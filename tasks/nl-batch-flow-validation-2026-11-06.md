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

## 本轮真实验收结论（2026-11-06 03:26–03:50，亚洲上海时间）

**Verdict：PARTIAL。两条均未通过完整端到端验收。**

表格已经从原话生成流程、完成两行真实试跑并下载 Word / Excel；数字能对上，但交付物漏掉检查限制，因此没有确认报告、没有发布。病历已经从原话生成流程并选定真实病历；修掉前端列表类型错误后进入真实执行，又发现试跑没有建立批量台账，随后按调用预算取消。后端修复已有失败测试和回归证明，但本轮没有重启服务，不能把它们写成真实复验通过。

旧记录中的加密密钥阻塞已解除。本轮使用 Claude 启动的 `3100 → 8100` 及 Redis `/7` worker，没有停、重启任何服务，没有部署、远程登录、提交或推送，没有读取 `.env` 或 secrets。开始 HEAD：`98ef51668`，分支 `feat/nl-batch-flow`。原有 `frontend/tsconfig.json` 的 3100 类型目录改动保留，不属于本轮修复。

### 身份、材料和计费边界

- 浏览器：指定 Playwright WebSocket，1440×900。打开 3100 后自动进入 `Local Debug Administrator`，没有实际密码登录。本机主仓及 worktree 的 CLAUDE.md 未找到所说的账号段落，已请求准确路径。本轮不能证明普通 member 的浏览器权限链；member 仅有隔离 PG 测试证明。
- 表格来自本机已有 `[探测1106]PPI处方4张.xlsx`，只复制原表表头和前两条数据，不改变值，保存为证据目录内 `处方原表前2行.xlsx`。2 行、17 列，呼吸内科和消化内科各 1 行。
- 病历从页面可运行列表选择 `患者02321 / MC02321 / H2000`。为控制调用量只选 1 份，未把它声称为多份病历验收成功。
- **真实模型调用最终 35 次，均为 `qwen3.8-27b`**：原话整理 4 次（含重试）、两个表格子运行 10+9 次、表格汇总 8 次、病历子运行 4 次。达到 35 时通过现有取消接口停止本次病历父子运行，保留在途余量；最终父子均为 cancelled，未新增模型调用。剩余 5 次不足以完成两条正式运行，不能越过原 40 次上限继续跑。
- 审计按实际 `llm_call_audit` 行计数，包含模型循环和重试，不把一次页面提交等同于一次模型调用。收据：`e2e-db-receipt.json`。

以下证据文件都位于：
`/Users/ryan/.yxdp2/qa/explore-20261106/feature-flow/evidence/`。

### 表格逐步记录

父技能：`6ef9c485-c8f8-403f-a246-fb250bfc00fe`。
父版本：`89b68d1f-f186-4814-b4dc-dee2fb5bf0ce`，仍未发布。
创建稿：`54566421-7d70-4e66-ae77-f4bb955c5c20`。
恢复入口：<http://127.0.0.1:3100/skill-studio/create?draft_id=54566421-7d70-4e66-ae77-f4bb955c5c20>。

| 步骤 | 实际操作与结果 | 证据文件 |
| --- | --- | --- |
| 大白话创建 | 从首页“创建能力”进入，提交“这张处方表每行按已发布的 PPI 表格逐张技能查一遍，最后汇总成按科室的问题统计”。助手实际生成准备对象、逐项检查、生成汇总三张卡 | `01-table-plan.png` |
| 确认对象和技能 | 选择每行一份；选择已发布“PPI 点评（表格逐张）”，子版本 `94734d62-84e5-4416-be85-9ea0e64e8923`；填写按科室统计问题、需人工、未完成、未覆盖和原文出处，勾选确认 | `02-table-confirmed.png` |
| 生成流程 | 普通按钮完成 prepare / generate；没有手工 JSON、没有手工接线，父流程保存成功 | `network.json`、`e2e-db-receipt.json` |
| 准备试跑输入 | 上传原表前 2 行，预览为 2 个对象、2 行、空分组键 0；每行一份，没有偷偷合并 | 修前 `03-table-preview-raw-fields.png`；修后 `05-table-preview-readable.png` |
| 整批试跑 | run_id `e438ef27-284f-474d-aa21-d0355ebd2669`，最终 success。2 条持久化台账均 success，2 个 child_run；两份都出现问题，不能解释成临床结论已经独立验收 | `04-table-trial-report.png`、`table-result-items.json`、`e2e-db-receipt.json` |
| 看逐份结果 | 页面显示 2 份、问题 2、需核对 0、没查完 0、没问题 0。两个子运行的引用一致性复核都只检查了一部分，页面明确要求人工核对完整原文 | `table-result-page.txt`、`table-result-items.json` |
| 下载并核对 | 浏览器按钮下载 `table-trial-report.docx`、`table-trial-details.xlsx`。python-docx / openpyxl 能实际解析；Excel 为 1 个表头+2 行明细。Word 总数 2、超常 1、不适宜 1；呼吸内科和消化内科各 1 个问题，合计 2，与明细一致 | 两个原始下载文件、`table-trial-report.txt` |
| 检查限制 | **失败**：Word 和 Excel 原始下载件没有保留两个子运行的“部分引用尚未复核”提示；Word 也没写汇总阶段自身的输出截断限制。已修代码，真实捕获数据的离线重放通过；在线旧文件未重做 | `offline-export-check.json`、`table-report-state.json` |
| 确认和发布 | **未完成**：因报告缺少上述限制，没有点击“我已核对汇总与明细一致”，没有绕过门禁发布；DB `is_published=0` | `e2e-db-receipt.json` |
| 正式入口运行 | **未执行**，没有正式 run_id。必须先重做并核对修复后的报告、发布，再从正式入口重新选表执行 | 待重启后复验 |

子运行：

- 原行 2：`10287979-cb31-4465-825d-35a52cd25ba0`，success，确认的子版本，10 次模型调用。
- 原行 3：`e5923a42-a30e-48e9-95af-e56d79304ea4`，success，确认的子版本，9 次模型调用。

核对结论：对象数=台账数=子运行数=Excel 明细数=Word 总数=2；冻结子版本与确认值一致；父流程按科室汇总要求保留。两个对象都已有问题，未被算为正常；本样本没有真实“正常/需人工”混合对象，对该边界补了有意义的失败测试，不能拿单测冒充混合样本真实验收。

补充恢复检查：前端热更新触发页面重载后，通过“继续填写”找回本人的上述创建稿和试跑报告，没有重新创建流程。版本选择现在显示“修订版”，内部标识折叠保留供核对，见 `06-readable-version.png`。

### 病历逐步记录

父技能：`cdae5f43-8255-423f-9ec0-600c134604ab`。
父版本：`febf4bc5-377f-4463-b01f-82f657830404`，仍未发布。
创建稿：`d0cfb001-15fd-40cb-bd6e-838307558935`。
恢复入口：<http://127.0.0.1:3100/skill-studio/create?draft_id=d0cfb001-15fd-40cb-bd6e-838307558935>。

| 步骤 | 实际操作与结果 | 证据文件 |
| --- | --- | --- |
| 大白话创建 | 提交“这几份病历每份按已发布的病历技能查一遍，再汇总”，实际生成三张卡 | `10-record-plan-confirmed.png` |
| 确认技能和汇总 | 选择“检查住院病历PPI使用”，子版本 `7e8a4426-4f77-41cf-90ad-9d5a2ff2d4a8`；确认逐份结论、问题、出处，并单列需人工、未完成、未覆盖及限制；生成父流程 | `10-record-plan-confirmed.png` |
| 选择对象 | 在真实病历选择器中选择患者02321的可运行版本；固定 encounter_id `17933740-be88-426a-aac0-5b57242a6867`、version_id `041034f1-63a7-4f44-9cb7-4aa5891c86fb` | `11-record-selected.png`、`record-request.json` |
| 第一次试跑 | **失败**：前端把列表做 JSON.stringify，接口实际 422，页面裸露 `workflow_encounter_batch_size_invalid`。该次没有创建 run_id，也没有模型调用 | `12-record-trial-error.png`、`network.json` |
| 前端修复后重试 | 已通过 3100 热更新复验，请求携带真正的数组，成功创建 run_id `eb0c9796-eb83-493f-a103-00c2a2fcc923`。没有把通过类型边界等同于整批成功 | `13-record-typed-trial.png`、`record-request.json` |
| 运行与台账 | 旧后端没有 `_batch_check` 标记，走普通 iteration。虽创建 child_run `a753be28-c67b-41c8-b350-83759c6130f1`，批量台账为 0，汇总接口 409 `batch_report_not_batch`。这是接线缺陷 | `e2e-db-receipt.json`、`network.json` |
| 预算停止 | 病历子运行已调用模型 4 次，总数达 35 时取消父子。最终均 cancelled；不能说成技能判定失败或已经检查完 | `14-record-cancelled-budget.png`、`e2e-db-receipt.json` |
| 汇总及下载 | **未完成**，没有病历 Word / Excel，不编造报告或下载证明 | 无 |
| 发布与正式运行 | **未完成**，未发布，没有正式 run_id | `e2e-db-receipt.json` |

后端最小修复：保存版本的试跑入口在消费 stream 前调用已有 `freeze_batch_if_eligible`；同步执行交接仅保留 DB 已冻结的批量标记，随后由既有运行时重新核对输入和版本哈希。没有接受浏览器伪造标记，没有另建执行器，没有放宽单份事实验收或病历 ACL。

隔离 PG 回归实际消费了整个试跑 stream（模型替身），验证两份对象在执行前均有台账和 queued 子运行、交接后子运行身份不变、最终两条台账 success。它证明代码接线，不证明真实病历报告质量。真实后端需 Claude 重启后复验。

### 超范围原话

原话：`这张处方表每行按已发布的 PPI 表格逐张技能查一遍，最后汇总成按科室的问题统计，再给医生发消息`。

**真实验收失败**：模型保留了原话，却在计划中漏掉尾部“再给医生发消息”，`unsupported_reason` 为空；页面没有解释越界，选择已发布技能后允许勾选确认。没有真的发送消息，也没有继续生成这个错误计划。

截图：`20-out-of-scope.png`、`20-out-of-scope-unblocked.png`。创建稿：`1ef06d60-732a-4516-8c31-9771b7790a9d`。

已补宿主核对：当单项工作与汇总要求均能唯一定位原话时，后续仍有未安排的原话就阻断，并用普通话指出具体遗漏要求；不依靠医生/PPI等业务关键词。这覆盖本次复现，既有 `unsupported_reason` 的禁止确认/禁止生成仍复用。真实模型重跑及浏览器新提示尚未复验；不能声称已经全面解决任意自然语言的越界识别。

### 发现与修复（均先有红测试）

| 问题 / 根因 | 最小修复 | 证明与在线状态 |
| --- | --- | --- |
| 病历列表被编码为字符串 | 试跑传 typed encounter 数组；TestRunner 类型允许数组；错误码映射普通话，新试跑清除旧错误 | `e2e-record-input-red/green.log`、`e2e-record-error-red/green.log`；真实请求已过 422 边界 |
| 保存版本试跑没有批量冻结，交接还会覆盖冻结标记 | 复用现有冻结 owner，并只保留 DB 宿主标记；覆盖完整 stream 交接 | `e2e-record-ledger-red/green.log`、`e2e-record-handoff-red/green.log`；待后端重启 |
| 交付物丢失页面的部分复核提示，可能把有覆盖缺口的正常结论算正常 | 接入既有 attention coverage 机制；未补齐的限制进入计数、Excel、Word，已补齐的不降级 | `e2e-export-limits-red/green.log`、`e2e-coverage-bucket-red/green.log`、`e2e-recovered-bucket-red/green.log`；真实捕获数据离线重放通过，在线旧文件未变 |
| Word 缺少汇总阶段自身的读取限制 | 现有宿主附录同时写入报告生成过程中捕获的限制 | `e2e-report-own-limits-red/green.log`；待 worker 重启并重新生成 |
| 模型漏掉尾部超范围要求 | 宿主对原话中 X/Y 后仍未安排的要求先阻断，不静默缩小需求 | `e2e-scope-red/green.log`；待后端重启与真实原话复验 |
| 对象预览直接 dump 全量内部 JSON | 仅展示原行号、原表字段和值，缺口给普通话提示 | `e2e-preview-red/green.log`；`05-table-preview-readable.png` 已实看 |
| 版本选择暴露内部发布标签 | 复用版本显示翻译；导入标签显示导入版；内部版本标识折叠 | `e2e-version-label-red/green.log`；`06-readable-version.png` 已实看 |
| 批量刚创建尚未准备完就提示报告读取失败 | 运行中的初始 not_batch 视为准备中并轮询；终态错误仍保留 | `e2e-report-wait-red/green.log`；DOM 已验证，未再花模型调用重跑 |

### 本轮测试和文件可打开证明

- 后端选定回归 **150 项通过**：`e2e-backend-regression-final.log`，包含真实隔离 PG、批量、保存版本输入、原话解析、报告与 V2 runtime。
- 最后报告/结果显示改动后的相关回归 **37 项通过**：`e2e-report-regression-final.log`。这是上一组的相关复跑及结果显示用例，不把重叠项相加。
- `npm run test:authoring-forms` 通过，且已把新增 `BatchFlowTrialPanel.dom.test.tsx` 接入该命令：`e2e-frontend-regression.log`。
- 表格 DOM、BatchReportCard 4 项、TestRunner 外部写入确认 5 项、saved-version-preview 8 项均通过。`npx tsc --noEmit --incremental false` 通过：`e2e-tsc.log`。
- 原始下载件确实能用 OOXML 解析库打开、读取正文/表格及全部两条明细，并完成数字核对。**没有证明在 Word/Excel 原生应用中显示正常**：文档 renderer 缺少 pdf2image；Quick Look 被系统沙箱拒绝（Operation not permitted），未安装依赖或绕过限制。证据：`docx-render.log`、`quicklook.log`。
- `offline-export-check.json` 使用捕获的真实结果和报告限制调用修复后的函数，两个对象的复核提示及报告自身提示都保留；没有改写原始下载文件，没有发起新模型调用，也不是线上重新生成证明。
- `git diff --check` 通过。本轮未跑全仓大型测试；前文全量测试的历史基线结果仍按原记录保留。

### Claude 重启后必须复验的 Now 项

1. **重启隔离 8100 后端和 Redis `/7` 的对应 worker**，继续用 worktree 代码与现有安全配置；本轮没有执行重启。前端改动已热更新，无需为这些 UI 改动重启。
2. 表格旧父版本可继续查看，但旧 Word/Excel 没有被补写。先重新生成报告，核对两份对象的部分引用复核限制、汇总自身限制、两个科室和总数，再确认、发布；从精确父版本的正式入口重新上传原两行运行，核对正式 run_id 和下载件。
3. 病历重新从原创建稿试跑（建议两份、上限三份），必须看到执行前的批量台账、精确子版本、每份结果和汇总；完成报告核对、发布、正式入口运行、下载件打开。已取消的诊断 run 不是合格发布证明。
4. 重新输入同一超范围原话，确认页面用普通话指出“再给医生发消息”未安排/当前不支持，并且不能确认生成；不能手工设置理由来冒充真实识别。
5. 补普通 member 浏览器身份和原生 Word/Excel 打开验证。当前管理员自动身份、OOXML 可解析及 PG member 用例分别证明不同事实。
6. 本轮 40 次预算只剩 5 次；上述整套真实复验需要另行安排调用额度，不能无记录续跑并把总量写成 ≤40。

Later：更广的自然语言遗漏组合、更多业务结果混合样本与大批性能验证。本轮不扩大到全平台展示/治理重构。
Not needed：新增服务、改全局模型、改业务技能规则、新建批量执行器、部署或全量压测。

### 留给提交者的改动文件

生产代码：

- `backend/app/services/authoring_form_describe_service.py`
- `backend/app/services/batch_report_service.py`
- `backend/app/services/general_task_service.py`
- `backend/app/services/skill_result_view_service.py`
- `backend/app/services/skill_run_service.py`
- `frontend/src/components/skill-editor/TestRunner.tsx`
- `frontend/src/components/skill-editor/saved-version-preview-error.ts`
- `frontend/src/components/skill-run/BatchReportCard.tsx`
- `frontend/src/components/skill-run/TableReviewPrepare.tsx`
- `frontend/src/components/skill-studio/authoring-v3/BatchFlowCards.tsx`
- `frontend/src/components/skill-studio/authoring-v3/BatchFlowTrialPanel.tsx`

测试、命令和记录：

- `backend/tests/unit/test_authoring_form_describe.py`
- `backend/tests/unit/test_batch_check_summary_pg.py`
- `backend/tests/unit/test_nl_batch_report.py`
- `frontend/src/components/skill-editor/saved-version-preview.test.ts`
- `frontend/src/components/skill-run/BatchReportCard.dom.test.tsx`
- `frontend/src/components/skill-run/UserTableReview.dom.test.tsx`
- `frontend/src/components/skill-studio/authoring-v3/BatchFlowCards.dom.test.tsx`
- 新文件 `frontend/src/components/skill-studio/authoring-v3/BatchFlowTrialPanel.dom.test.tsx`
- `frontend/package.json`
- 本记录 `tasks/nl-batch-flow-validation-2026-11-06.md`

不要把开始时已存在的 `frontend/tsconfig.json` 变化误当成本轮修复。未 stage、未 commit、未 push。

**最终 Verdict：PARTIAL。**

## 第 2 轮真实验收（2026-11-06，03:56 起，亚洲上海时间）

**Verdict：PARTIAL。表格、病历均未完整通过；尚未发布，也没有正式运行。**

本轮从 Claude 提交的 `9a6ebfb6d` 开始，开始时工作树干净。继续使用 `3100 → 8100`、Redis `/7` 的隔离栈；8100 监听 PID 开始和结束均为 `91003`。没有重启服务、部署、提交、推送，没有读取 `.env` 或 secrets。浏览器连接仍为约定的 Playwright WebSocket，1440×900，身份为 Local Debug Administrator。

为了把调用留给复验和正式运行，表格、病历均恢复上一轮的大白话创建稿及已确认父版本，没有重复让模型创建同一流程。不能将这写成本轮重新完成了“大白话创建”。新增超范围需求则重新从原话提交并真实识别。

证据目录仍为 `/Users/ryan/.yxdp2/qa/explore-20261106/feature-flow/evidence/`；本轮新增证据以 `r2-` 开头。`r2-start.json` 保存审计起点，`r2-db-receipt.json` 保存数据库收据，`r2-content-check.json` 保存内容核对结果。

### 调用预算和停止原因

- 本轮实际模型调用 **9 / 40**，全部为 `qwen3.8-27b`：原话整理 2 次，重做表格报告 7 次；按 `llm_call_audit` 实际行计数。病历在运行创建前返回 409，没有新增父运行或子运行，也没有模型调用。
- 本轮没有耗尽预算。停止原因是报告口径缺陷需修改后端，按用户要求停在重启复验点；不能绕过报告核对直接发布。
- 两份病历试跑另被来源更新阻断。该阻断发生在创建 run 之前，属于材料新鲜度门禁，不能写成模型执行失败或批量台账修复失败。

### 上轮修复点复验

| 修复点 | 本轮证据与结论 |
| --- | --- |
| Word / Excel 保留逐对象检查限制 | **通过此点**。重新生成的真实下载件均包含两份对象的部分引用复核提示；Word 另包含本次汇总自身的 `19023` 字未完整交付限制。原件没有被离线重写。见 `r2-table-trial-report.docx`、`r2-table-trial-details.xlsx`、`r2-content-check.json` |
| 病历列表输入 | **通过数组类型边界**。真实请求携带两个 encounter 对象组成的数组；没有再次出现 422 列表大小错误，但在来源更新门禁被 409 拦下。见 `r2-record-network.json` |
| 病历试跑批量冻结 / 台账 | **本轮未验证**。来源更新阻断发生在 run 创建前，无法证明新后端已走到冻结与 stream 交接。上一轮隔离 PG 测试不能替代此项真实复验 |
| 超范围需求说明及阻断 | **通过本次原话**。显示“还有要求未安排进这三步：‘再给医生发消息’……”，确认复选框和生成按钮均禁用。见 `r2-20-out-of-scope.png`、`r2-scope-page.txt` |
| 预览 JSON 改为原行字段和值 | 本轮未再次上传预览；上一轮热更新实看证据仍保留，本轮不重复宣称通过 |
| 内部版本文案 | **通过**。恢复的两条创建稿均显示“修订版”，版本标识折叠。精确选择值另保存在 `r2-browser-final-state.json` |
| 新运行尚未准备好时不提前报报告错误 | **本轮未验证真实运行**。没有新 run。恢复上一轮 cancelled、无批量标记的历史病历 run 时仍会显示终态报告读取错误，这不能拿来证明或否定运行中等待逻辑 |

### 表格链路逐步记录

父技能 `6ef9c485-c8f8-403f-a246-fb250bfc00fe`；父版本 `89b68d1f-f186-4814-b4dc-dee2fb5bf0ce`；创建稿 `54566421-7d70-4e66-ae77-f4bb955c5c20`。恢复入口同上一轮。

| 步骤 | 本轮实际结果 | 证据 |
| --- | --- | --- |
| 大白话创建 → 确认 | 恢复上一轮创建稿；每行一份、PPI 点评（表格逐张）子版本 `94734d62-84e5-4416-be85-9ea0e64e8923`、按科室统计要求及确认状态保留，没有新生成父版本 | `r2-browser-final-state.json`、`r2-table-trial-page.txt` |
| 整批试跑 | 复用上一轮已完成的 run_id `e438ef27-284f-474d-aa21-d0355ebd2669`；本轮不重新花模型调用跑同两行。数据库仍为父 success、2 条 success 台账、2 个精确子版本运行 | `r2-db-receipt.json` |
| 重做汇总 | 浏览器点击“重新生成汇总报告”；03:57:14 开始，03:58:14 完成，row_count=2。此次报告实际由重启后的 worker 生成 | `r2-01-table-regenerating.png`、`r2-02-table-report-limits.png`、`r2-network.json` |
| 看结果和限制 | 页面为“2 份：问题 2、需核对 0、没查完 0、没问题 0”；两条逐份结果均有部分引用未复核提示；汇总卡有本次汇总整理限制 | `r2-03-table-result-counts.png`、`r2-table-result-page.txt`、`r2-table-result-items.json` |
| 下载并打开 | 从浏览器按钮下载 Word / Excel，以 python-docx / openpyxl 实际打开。Excel=表头+2 条明细；对象数=页面总数=台账数=子运行数=2；两条问题定性、科室、限制与页面一致。Word 有超常 1、不适宜 1；两科室各 1，共 2 | `r2-table-trial-report.docx`、`r2-table-trial-details.xlsx`、`r2-table-trial-report.txt`、`r2-table-trial-xlsx.json`、`r2-content-check.json` |
| 核对 | **未通过**。Word 主体处理状态表为“需人工核对 2、已完成 0”，页面互斥分类为“问题 2、需核对 0”，Word 宿主附录也为“发现问题 2、需人工 0”。主体将复核限制重新解释为互斥状态，口径未讲清且与页面冲突 | 同上；`r2-content-check.json` 中 `manual_count_matches_page=false` |
| 确认 → 发布 | **未执行**。没有点击“我已核对汇总与明细一致”；父版本仍 `is_published=0`，发布按钮禁用 | `r2-db-receipt.json`、`r2-browser-final-state.json` |
| 正式入口重新选表运行 → 结果和汇总 | **未执行**。没有正式 run_id 或正式下载件，必须待修复后重做报告、核对、发布才能继续 | 待重启复验 |

既有子运行仍为 `10287979-cb31-4465-825d-35a52cd25ba0`、`e5923a42-a30e-48e9-95af-e56d79304ea4`；它们属于上一轮，不计作本轮新运行。

### 病历链路逐步记录

父技能 `cdae5f43-8255-423f-9ec0-600c134604ab`；父版本 `febf4bc5-377f-4463-b01f-82f657830404`；创建稿 `d0cfb001-15fd-40cb-bd6e-838307558935`。

| 步骤 | 本轮实际结果 | 证据 |
| --- | --- | --- |
| 大白话创建 → 确认 | 恢复原创建稿；“检查住院病历PPI使用”及精确子版本 `7e8a4426-4f77-41cf-90ad-9d5a2ff2d4a8` 保留；未换技能或规则 | `r2-browser-final-state.json`、`r2-10-record-selected.png` |
| 重新选择对象 | 在真实选择器搜索 MC02321，选中两份同名、不同 encounter 的可运行病历；两份对象身份见下方 | `r2-10-record-selected.png`、`r2-record-network.json` |
| 整批试跑 | 03:58:54 真实点击，POST preview-stream 返回 409 `HIS_SOURCE_UPDATED`：“院内数据有更新，新版本准备中，完成后再运行。请在病历中心核对并确认新版本。”请求数组类型正确，但没有创建 run_id | `r2-11-record-source-updated.png`、`r2-record-source-updated-page.txt`、`r2-record-network.json`、`r2-db-receipt.json` |
| 汇总 → 下载 → 核对 | **未执行**。没有新父子运行、台账或病历 Word / Excel；没有把历史 cancelled run 当成通过证明 | `r2-db-receipt.json` 中 `new_record_runs=[]` |
| 发布 → 正式入口重新选病历运行 → 结果与汇总 | **未执行**，父版本仍 `is_published=0`；无正式 run_id | 同上 |

选中对象：

- encounter `17933740-be88-426a-aac0-5b57242a6867`，version `041034f1-63a7-4f44-9cb7-4aa5891c86fb`。
- encounter `536cf2c6-3fd3-402f-971a-f53c2ed75d7a`，version `7ff46390-0d34-4c6f-abc1-978f521ba6c8`。

来源更新门禁需要在病历中心按实际状态核对，或下轮选准备完成且来源未变化的病历。本轮未绕过门禁、改病历数据或触发额外材料准备。页面把该响应的 JSON 对象整段展示属于前端缺陷，已修，见下。

### 新发现与最小修复（先红后绿）

| 问题与根因 | 修复 | 验证边界 |
| --- | --- | --- |
| Word 主体与页面分类口径冲突；报告输入只有结论、完成标签和限制文字，模型从文字重新推断处理状态，拿重叠的复核限制替代页面互斥分类 | 批量 Excel 用现有 `row_bucket` / `BUCKET_LABELS` 增加“结果分类”列；报告提示明确四类互不重叠，按此列统计，复核限制单独说明。保留已有结论和限制；没有改业务判定或页面分类。跨运行历史导出不新增此列 | `r2-report-buckets-red.log` 两项先失败；`r2-report-buckets-green.log` 11 项通过。真实捕获结果离线重放得到“问题、问题”，与页面一致，原始下载件未改。**新 Word 的真实生成尚未复验** |
| 来源更新响应已有普通话 message，前端却序列化整个 detail，露出 HIS_SOURCE_UPDATED / new_version_id | 试跑 HTTP 错误优先显示顶层或 detail 内的 message；未改来源更新门禁 | `r2-record-friendly-error-red.log` 先失败；`r2-record-friendly-error-green.log` 9 项通过。3100 热更新后重放本次 409，仅验证 UI 提示且无 JSON，见 `r2-12-record-friendly-error-replay.png`；**这是 route.fulfill 的 UI 回放，不是重新真实试跑**。网络记录对应 04:02:23 请求已明确标注 replay |

验证：

- 后端相关回归 **42 项通过**：批量报告服务、报告契约、真实隔离 PG 结果视图与发布证明测试，见 `r2-backend-regression-final.log`。首轮回归唯一失败是新增列后的旧表头预期，已更新为同时验证分类与页面一致，再复跑通过。
- 前端 saved-version-preview **9 项通过**，`npx tsc --noEmit --incremental false` 退出 0（`r2-tsc.log`）。`git diff --check` 通过。
- 下载件由用户指定的 Python 库解析，并逐条核对内容；**没有证明 Word / Excel 原生应用布局显示或完成临床正确性验收**。
- 没有再跑大规模测试、没有修改模型路由、没有重新生成子技能或业务规则。

本轮修改文件：

- `backend/app/services/skill_result_view_service.py`
- `backend/app/llm/prompts/tasks/batch_report_system.md`
- `backend/tests/unit/test_nl_batch_report.py`
- `backend/tests/unit/test_skill_result_view_pg.py`
- `frontend/src/components/skill-editor/saved-version-preview-error.ts`
- `frontend/src/components/skill-editor/saved-version-preview.test.ts`
- 本验收记录。

### 下一次重启后的 Now

1. **需要 Claude 重启隔离 8100 后端及 Redis `/7` 对应 worker**，加载新的批量导出逻辑；前端错误文案已热更新。没有要求重启主仓 8000/3000。
2. 从表格原创建稿重新生成报告，下载核对 Word 主体、附录和 Excel“结果分类”的口径；已有报告文件不会自动变化，新增列也会使旧报告快照不再匹配当前明细，需要重新生成，不能直接确认旧报告。通过后才能确认、发布，并从正式入口重新上传小表正式运行、下载核对。
3. 病历先核对来源更新状态，或选来源稳定且准备完成的两份；从试跑开始，验证执行前批量台账和精确子版本、等待报告时不提前报错，再走汇总、下载、核对、发布和正式运行。
4. 表格预览、本轮未到达的运行中报告等待、病历批量冻结，以及两条正式入口链路均仍需真实复验。调用预算未耗尽不能替代这些证明。

Later：更广的越界原话、更多混合结果样本。Not needed：绕过来源新鲜度、改模型或业务规则、新建执行器、部署。

**第 2 轮最终 Verdict：PARTIAL。停在后端及 worker 重启复验点。**
