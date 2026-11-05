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

## 第 3 轮真实验收（2026-11-06 04:09 起，亚洲上海时间）

**Verdict：PARTIAL。两条都没有完整通过。表格已核对、发布并从正式入口重新上传预览，但未启动正式运行；病历试跑因调用预算取消，未发布。**

**本轮实际调用 48 次，超过用户规定的 40 次上限。属于验收执行的预算控制失误，不能写成合规。** 审计看到 29 次时两份病历仍在执行；下一次检查已到 39 次，取消不够早。在途子运行和取消后的自动报告继续计费，最终 48 次。没有在超额后再点击任何开始运行或重新生成按钮。具体计数见 `r3-db-receipt.json` 的原始审计行及 `r3-content-check.json`。对此不以“单次提交”或“取消已受理”代替模型实际调用数。

### 环境与证据边界

- 开始 HEAD `5fd6d9064`，工作树干净。使用既定 `3100 → 8100`、Redis `/7`；8100 监听 PID `22368`。未停、重启服务，未部署、远程登录、提交、推送，未读取 `.env` 或 secrets，未改模型或业务技能。
- 指定 Playwright WebSocket，桌面 1440×900，身份 Local Debug Administrator。使用 Playwright 技能，按用户指定的已有 Playwright 包直接连接。两条均恢复原创建稿及确认版本，没有把恢复写成本轮重新从原话创建。
- 本轮证据目录：`/Users/ryan/.yxdp2/qa/explore-20261106/feature-flow/evidence/`，新增文件前缀 `r3-`。`r3-verify.py` 只读本机 PG 和原始下载件，不导入应用配置；以 python-docx / openpyxl 实际解析。`r3-content-check.json` 保存逐项核对及文件 SHA256。
- 浏览器下载等待曾中断，重连后只重新打开页面和下载，没有再调用模型。网络文件仅是会话片段，不能据此宣称全程没有 4xx/5xx。最终数据库收据一度因 `too many clients already` 读取失败，未杀连接或改数据库配置；04:21:17 重试成功。

### 上轮修复点复验

| 修复点 | 第 3 轮结论与证据 |
| --- | --- |
| Word 主体、附录及 Excel 分类统一 | **通过本次表格报告**。三处均“问题 2、需核对 0、没查完 0、没问题 0”；正文将“其中仍需复核”明确写为可与问题重叠。Excel 新“结果分类”两行均为“问题”。见 `r3-table-trial-report.docx`、`r3-table-trial-details.xlsx`、`r3-content-check.json` |
| 逐对象和汇总自身检查限制保留 | **通过本次表格报告**。两份对象的部分引用未复核提示仍在 Word / Excel；Word 附录保留本次汇总自身尚有 7293 字未交付限制，页面也显示同一限制 |
| 病历列表传数组 | **通过真实请求**。两份 encounter/version 对象组成数组，preview-stream 成功创建父子运行；没有重现 422。见 `r3-record-network.jsonl` |
| 病历批量冻结与台账 | **通过建立与版本绑定部分**。新父运行、2 条台账和 2 个确认子版本运行已真实建立；运行期间观察到两条 running 台账。没有把取消后的结果写成整批成功。见 `r3-db-receipt.json` |
| 报告等待时不提前报错 | **通过本次新运行等待阶段**。新病历运行显示“逐项检查：进行中 / 批量跑完后自动生成”，没有先报“读取汇总报告状态失败”。历史 cancelled 诊断 run 的终态错误不用于此项判定 |
| 表格预览普通字段和值 | **通过正式入口重新上传预览**。2 个对象 / 2 行，逐行；展开原行 2，显示处方号、科室、药名、剂量等字段和值，没有原始 JSON。见 `r3-07-table-production-preview-expanded.png` |
| 内部版本文案 | **通过原创建稿恢复**。子技能显示“修订版”，标识折叠；正式入口显示已发布第 1 版。后台另核对精确版本，不依靠显示名称推断 |
| 越界普通话及禁止生成 | **通过已识别稿恢复**。恢复第 2 轮真实识别稿，普通话说明仍在，生成按钮禁用。本轮没有重新花模型调用识别同一句，不能声称重新做了原话识别。见 `r3-20-scope-restored.png` |

### 表格：核对、发布及正式入口

创建稿 `54566421-7d70-4e66-ae77-f4bb955c5c20`；父技能 `6ef9c485-c8f8-403f-a246-fb250bfc00fe`；父版本 `89b68d1f-f186-4814-b4dc-dee2fb5bf0ce`；确认子版本 `94734d62-84e5-4416-be85-9ea0e64e8923`。

| 步骤 | 本轮实际操作和结果 | 证据 |
| --- | --- | --- |
| 原话创建 → 确认 | 恢复上一轮原创建稿；每行一份、PPI 点评（表格逐张）、按科室统计问题/需人工/未完成/未覆盖及出处的要求保持 | `r3-table-trial-page.txt` |
| 整批试跑 | 复用已完成 run_id `e438ef27-284f-474d-aa21-d0355ebd2669`，本轮没有重复跑两行。台账 2 条 success，2 个原子运行仍是确认子版本 | `r3-db-receipt.json` |
| 从原稿重做报告 | 浏览器点击“重新生成汇总报告”，04:09:53–04:11:06 完成，9 次模型调用。不是离线改写旧文件 | `r3-01-table-regenerating.png`、`r3-02-table-report.png` |
| 看结果和汇总 | 页面 2 份，问题 2、其余 0；两个引用复核限制及汇总限制均显示 | `r3-03-table-trial-results.png`、`r3-table-result-page.txt`、`r3-table-result-items.json` |
| 下载、打开、核对 | Word / Excel 原件均由浏览器按钮下载，python-docx / openpyxl 打开。对象总数=台账数=子运行数=Excel 明细数=2；主体、附录、Excel 分类与页面一致；超常处方/不适宜处方各 1；呼吸内科/消化内科各 1；原表所有字段值逐条一致 | `r3-table-trial-report.docx`、`r3-table-trial-details.xlsx`、对应 `.txt` / `.json`、`r3-content-check.json` |
| 确认 → 发布 | 内容核对通过后点击“我已核对汇总与明细一致”，再点击“发布此流程”。页面显示已发布；数据库父版本 `is_published=1`，运行快照的确认身份匹配本次报告 | `r3-05-table-published.png`、`r3-db-receipt.json` |
| 正式入口重新选对象 | 从发布成功页点击“正式运行：重新选择表格或病历”，进入精确父版本；重新上传 `处方原表前2行.xlsx`，重新预览并确认。显示 2 对象 / 2 行 / 空分组键 0；固定逐行；“开始运行”已可用 | `r3-06-table-production-preview.png`、`r3-07-table-production-preview-expanded.png`、`r3-table-production-preview-page.txt` |
| 正式执行 → 结果、汇总、下载 | **未执行**。调用已超上限，未点击“开始运行”，没有正式 run_id，没有正式下载件 | `r3-db-receipt.json` 的 `new_parent_runs` 只有病历试跑 |

正式恢复入口：<http://127.0.0.1:3100/skills/6ef9c485-c8f8-403f-a246-fb250bfc00fe/run?version_id=89b68d1f-f186-4814-b4dc-dee2fb5bf0ce>。

### 病历：先只读选稳定来源，再真实试跑

父创建稿 `d0cfb001-15fd-40cb-bd6e-838307558935`；父技能 `cdae5f43-8255-423f-9ec0-600c134604ab`；父版本 `febf4bc5-377f-4463-b01f-82f657830404`；确认子版本 `7e8a4426-4f77-41cf-90ad-9d5a2ff2d4a8`。

稳定性不是只看“可运行”：在本机库只读事务中检查默认可读版本 active、解析 success、事实 generation published；读取当前 HIS 原始 info/data，按正式导入 owner 同一规范化方法算 SHA256，与版本 raw_sha256 比较；再确认当前版本是该用户及来源的最新版本，且目录类型为 v3。筛选结果见 `r3-stable-record-candidates.json`。没有调用导入、准备接口或修改来源；正式试跑仍经过原新鲜度门禁。

| 对象 | encounter_id / version_id | 只读核对 |
| --- | --- | --- |
| MC00889 / 患者00889 | `b5a0f180-2123-482e-868f-e8a3b37df920` / `caab4bbf-6b37-4025-ae42-4f6a95996b9d` | 79 条来源明细；解析 success，事实 published，最新 v3；当前来源与快照哈希均 `b4564c17825529d36cc3df0d215d2dc6b8fdd01596d44a624a8effa0dcc84540` |
| MC00269 / 患者00269 | `7d892281-28fa-4df0-8977-43dbc9b7e40c` / `fd8281e3-2b6f-4811-a8ba-e84db20a89f6` | 132 条来源明细；解析 success，事实 published，最新 v3；当前来源与快照哈希均 `5e4708dfa7164f42e4e39d20f53f330af15c826dad1e5008cc3d38319c411044` |

没有选同名旧 v2 版本，也没有再选上轮发生来源更新的 MC02321。

| 步骤 | 本轮实际操作和结果 | 证据 |
| --- | --- | --- |
| 原话创建 → 确认 | 恢复原创建稿、原子技能及汇总要求，没有改业务规则 | 原稿恢复入口、`r3-10-record-selected.png` |
| 重新选两份 | 在真实选择器搜索病案号，选择各自最新 v3；界面列出患者00889、患者00269两份 | `r3-10-record-selected.png`、`r3-record-network.jsonl` |
| 整批试跑 | 04:12:01 启动父 run_id `d5675f98-f966-4f1a-bef3-a6c35de67b79`。新鲜度门禁未阻断；建立 2 条台账和 2 个精确子版本运行 | `r3-11-record-trial-start.png`、`r3-db-receipt.json` |
| 等待汇总 | 运行中显示正常等待说明，没有提前报告读取失败 | 实际浏览器观察及运行中 GET 记录；不拿最终取消截图代替运行中截图 |
| 预算取消 | 04:13:25 对父及两个子运行请求取消。父最终 cancelled；MC00889 子运行 `c3a5f7f7-f38f-467a-a931-acb416cd2950` 最终 cancelled（18 次）；MC00269 子运行 `1f6a0771-002e-4aa8-bd14-a388bedd2234` 已于取消前 success（16 次） | `r3-record-network.jsonl`、`r3-db-receipt.json` |
| 看结果 | 最终页面 2 份：问题 0、需核对 1、没查完 1、没问题 0。MC00269 原结论“未见问题”伴整理不完整，正确列为需核对；MC00889 正确列为未完成，但摘要裸露 `user_stop` | `r3-12-record-cancelled-results.png`、`r3-record-result-page.txt`、`r3-record-result-items.json` |
| 自动汇总与下载 | 父取消后仍自动开始报告，04:13:30–04:14:28，额外 5 次调用。下载 Word / Excel 并实际打开。两份明细、互斥分类和限制都保留，但 **核对未通过**，具体如下 | `r3-record-cancelled-report.docx`、`r3-record-cancelled-details.xlsx`、对应 `.txt` / `.json`、`r3-content-check.json` |
| 核对 → 发布 → 正式运行 | **未完成**。未确认取消诊断报告，父版本 `is_published=0`；没有正式 run_id 或正式下载件 | `r3-db-receipt.json` |

病历下载核对的两处失败：

1. Word / Excel 中 MC00889 仍为“运行中”，最终页面已为“未完成”。原因有明确时间链：父 04:13:30 终止并触发报告；子运行到 04:13:47 才终止。报告输入在子运行结束前冻结，未等待所有对象结束。分类仍是“没查完”，没有误算正常，但明细状态与最终页面不一致。
2. Word 使用“生成日期：2025-01-01（示例占位，以实际运行时间为准）”，不是实际报告时间；现有报告输入没有提供权威生成时间。

附加数据库观察：取消后第 0 条原始台账仍为 running，而对应 child 已 cancelled；结果视图按 child 最终状态显示未完成。本轮没有改执行器的取消收尾，不能宣称台账终态一致已通过。后续需单独复核这一取消收尾；本次取消 run 不能作合格发布证明。

### 越界需求普通话说明

恢复第 2 轮真实识别稿 `82448fc4-8290-40e7-acca-695691c16193`，页面显示：

> 还有要求未安排进这三步：“再给医生发消息”。当前流程只能逐项检查再汇总，不能直接按这份需求生成。目前支持一套只读技能逐份或逐行处理，再汇总。请修改原需求后重新创建。

生成按钮仍禁用，没有发消息，没有手工填入 unsupported_reason。本轮只证明保存后的说明和阻断继续有效，不声称重新调用模型识别通过。

### 本轮修复：先失败，再修改

本轮仅修改结果展示和报告服务，不新增 skill、接线或业务规则，沿用已确认的通用运行轨。已读 Skill 创建协议及能力来源索引；平台库存和输入输出通过真实创建稿、已发布子版本、试跑 API、报告及正式入口现场核对。用户已明确授权验收中修复，未新增确认流程。

| 已复现问题 | 最小修复 | 实际验证与尚未证明 |
| --- | --- | --- |
| `user_stop` 直接作为取消对象摘要和导出原因 | 在现有统一结果视图的普通话转换中映射为“你已停止这份检查，尚未完成”；保留原始诊断值 | 新测试先复现 `没查完：user_stop`，后验证页面投影、Excel 原因和没查完分类。**需 8100 重启后真实复验** |
| 父已取消、子仍运行时，报告冻结临时状态并额外计费 | 在现有报告 worker 读取结果后、调用模型前拒绝仍在运行的对象；提示“还有检查正在结束，请稍后重新生成汇总报告”。不增加自动付费重试，结束后可手动重做 | 隔离 PG 测试先复现错误生成 done，修后证明不调用报告模型、不交付文件，子结束后手动重做可成功。**需 worker 重启后真实复验** |
| Word 编造示例日期 | 给现有报告模型输入明确提供实际 UTC 时间，要求注明时区、不得填示例日期 | 失败测试证明原输入没有日期，修后验证真实时间进入模型输入。**仅证明输入约束，新的真实 Word 是否遵循尚未复验，不能说日期问题已在线关闭** |

验证日志：`r3-red.log` 三项失败在修改前真实出现；`r3-regression.log` **45 项通过**，含报告 PG、报告契约、结果视图 PG 及新增用例。所有回归使用隔离测试环境和模型替身，没有真实模型调用。`git diff --check` 通过。未跑与本改动无关的大规模测试。

本轮代码文件：

- `backend/app/services/batch_report_service.py`
- `backend/app/services/skill_result_view_service.py`
- `backend/tests/unit/test_batch_report_service.py`
- `backend/tests/unit/test_nl_batch_report.py`
- 本验收记录。

### 调用收据及下一步

| 调用归属 | 次数 |
| --- | ---: |
| 表格旧试跑重新生成报告 | 9 |
| MC00889 病历子运行（取消） | 18 |
| MC00269 病历子运行（success，但整理不完整） | 16 |
| 病历取消后的自动报告 | 5 |
| **合计** | **48 / 上限 40，超额 8** |

48 次全部为 `qwen3.8-27b`。没有新增原话整理调用、表格子运行或正式运行。最终收据没有仍在执行的本轮父子运行或报告。

Now：

1. **需要 Claude 重启隔离 8100 后端和 Redis `/7` worker**，加载本轮结果视图与报告服务修改；本轮没有执行重启。
2. 重启后先用读取既有取消 run 复验普通话，不消耗模型；报告“子尚未结束时不调用模型”已有 PG 证明，仍需比例适当的真实复验。旧病历下载件已经冻结，不能当成修复后的文件。
3. 表格已发布，可从上方精确正式入口重新上传小表、正式执行、看结果/汇总并下载核对。没有必要重建父流程或重复表格试跑。
4. 病历需要从两份稳定来源的新试跑重新走完；取消诊断 run 不合格。通过后核对、发布，再从正式入口重新选病历执行、下载核对。运行前仍须检查来源新鲜度，不绕过门禁。
5. 本轮调用额度已超支，不继续执行。下一轮必须在启动多对象前按真实循环调用留出取消在途及自动报告余量，独立监控调用增长；不能靠人工页面操作间隙抽查守住硬上限。

Later：更广的越界原话和混合样本、取消后的原始台账终态收尾复核。Not needed：修改业务规则、改模型路由、新建服务或执行器、绕过来源门禁、部署。

**第 3 轮最终 Verdict：PARTIAL。两条未完整通过，停在后端及 worker 重启复验点；本轮 48 次调用违反 40 次上限。**

## 第 4 轮真实验收（2026-11-06 04:30–04:45，亚洲上海时间）

**Verdict：PARTIAL。表格正式执行与下载内容核对通过；病历完成两份新试跑、汇总核对与发布，尚未正式执行。取消台账修复待重启复验。**

本轮从干净 worktree、HEAD `a2db83c79` 开始。使用指定的 Playwright WebSocket、1440×900 浏览器、`3100 → 8100` 和 Redis `/7` worker。没有读取 `.env` 或 secrets，没有停／重启服务、部署、提交或推送。保留既有流程及已确认子版本，不创建新技能、不改业务规则或模型路由。运行和发布均通过真实页面门禁；数据库仅以只读事务核对，未手工修写线上台账。

本轮目标是复验既有固定批量主轨的执行、覆盖、报告、发布和正式入口。业务判断沿用已确认的两个已发布子技能；新增业务规则、临床判断质量基准及更换资产均为 N/A，本轮未评估或修改这些内容。运行前已重读 Skill 创建协议和能力来源索引，现场核对创建稿、已发布版本、现有试跑／正式入口及报告 owner；没有新增接线方案。

以下证据文件均在：
`/Users/ryan/.yxdp2/qa/explore-20261106/feature-flow/evidence/`。

### 普通话取消说明：通过，不耗模型

读取既有取消 run `d5675f98-f966-4f1a-bef3-a6c35de67b79`：MC00889 显示“未完成／没查完：你已停止这份检查，尚未完成”，不再直接显示 `user_stop`。页面分类保持问题 0、需核对 1、没查完 1、没问题 0。没有重新生成旧报告；旧下载件仍是第 3 轮冻结文件，不能冒充本轮修复后的产物。

证据：`r4-01-cancelled-readable.png`、`r4-cancelled-page.txt`；此阶段 `llm_call_audit` 增量为 0。

### 表格：正式入口 → 正式执行 → 汇总 → 下载内容核对通过

沿用已发布父技能 `6ef9c485-c8f8-403f-a246-fb250bfc00fe`、父版本 `89b68d1f-f186-4814-b4dc-dee2fb5bf0ce`；确认子版本仍为 `94734d62-84e5-4416-be85-9ea0e64e8923`。

为给病历留预算，本轮只从既有 `处方原表前2行.xlsx` 复制表头及第一个数据行，保留全部 17 列原值，得到 `处方原表前1行.xlsx`（1 行，符合 ≤3 行）。没有重新试跑或重新发布表格父流程。

| 步骤 | 实际结果 | 证据 |
| --- | --- | --- |
| 正式入口重新上传 | 在精确父版本正式运行页重新上传上述 1 行文件；逐行、不合并；预览 1 对象／1 行／空分组键 0；展开核对原行 2 后勾选确认 | `r4-02-table-production-preview.png` |
| 正式执行 | 04:32:11 启动父 run `cdd83fc8-fb22-4fb7-b8c4-27857ad36846`，最终 success；子 run `65885780-dbde-4193-baee-da80c19d201b` success，精确子版本一致，7 次调用 | `r4-03-table-production-running.png`、`r4-db-receipt.json` |
| 结果与自动汇总 | 页面 1 份：问题 1，其余三类 0；逐项引用尚未全部复核的提示保留。自动报告 done，6 次调用 | `r4-04-table-production-result.png`、`r4-table-result-page.txt`、`r4-table-result-items.json` |
| 下载并打开 | 浏览器按钮下载原始 Word 和全部明细 Excel；python-docx／openpyxl 实际打开，Excel 为表头 + 1 行 | `r4-table-production-report.docx`、`r4-table-production-details.xlsx` |
| 内容核对 | 对象数=台账数=实际关联子运行数=Excel 明细数=Word 总数=1；Word 互斥分类及呼吸内科分组均为问题 1，其余 0；Excel 结论与页面一致；原表全部 17 列值一致；子运行限制及报告自身尚有 569 字未完成的限制均保留 | `r4-content-check.json`、`r4-table-production-report.txt`、`r4-table-production-xlsx.json` |
| 日期 | Word 实际为 `2026-11-05T20:33:31.826256+00:00（UTC）`，与报告开始时间对应，不再是示例日期 | 同上、`r4-db-receipt.json` |

表格台账的 `child_run_id` 列为空，关联子运行保存在 `result_json.child_run.run_id`。本轮收据按这个真实 owner 关联核对，没有把病历台账的存储方式套给表格。

Word 另按“检查完成情况”标注了需人工 1 个，与“问题”等互斥分类是两种计数；它没有把该对象从“问题”改成“需核对”，也没有算为正常。此处正文／宿主附录对“需人工”用语仍可能引起歧义，后续可统一为页面分类名称；本轮不扩展改报告口径。

### 病历：两份新试跑 → 汇总核对 → 发布完成，正式运行未启动

父创建稿 `d0cfb001-15fd-40cb-bd6e-838307558935`；父技能 `cdae5f43-8255-423f-9ec0-600c134604ab`；父版本 `febf4bc5-377f-4463-b01f-82f657830404`；确认子版本 `7e8a4426-4f77-41cf-90ad-9d5a2ff2d4a8`。恢复原稿，没有重新生成父版本或改汇总要求。

运行前在只读、可重复读事务中按正式导入 owner 的序列化方式，重新计算当前 HIS info/data 哈希；同时核对 active、默认可读、解析 success、事实 published、最新来源版本和 v3 目录。

| 对象 | encounter_id / version_id | 本轮新鲜度 |
| --- | --- | --- |
| MC00889 | `b5a0f180-2123-482e-868f-e8a3b37df920` / `caab4bbf-6b37-4025-ae42-4f6a95996b9d` | 79 条明细；来源与快照均 `b4564c17825529d36cc3df0d215d2dc6b8fdd01596d44a624a8effa0dcc84540`；其余状态均满足 |
| MC00269 | `7d892281-28fa-4df0-8977-43dbc9b7e40c` / `fd8281e3-2b6f-4811-a8ba-e84db20a89f6` | 132 条明细；来源与快照均 `5e4708dfa7164f42e4e39d20f53f330af15c826dad1e5008cc3d38319c411044`；其余状态均满足 |

04:32 试跑前、04:41 正式入口准备时两次核对均一致，见 `r4-freshness-trial.json`、`r4-freshness-before-production-prep.json`。实际试跑仍走原来源门禁；没有改快照、事实或门禁来放行。

| 步骤 | 实际结果 | 证据 |
| --- | --- | --- |
| 新试跑重新选两份 | 在真实病历选择器搜索病案号，选择上述两份 v3；请求确为对应 encounter/version 数组 | `r4-10-record-selected.png`、`r4-record-network.jsonl` |
| 整批试跑 | 04:34:37 新父 run `169b6759-20e3-43c7-9c65-c1d809ff203c`；2 条台账、2 个精确子版本，父子均 success，没有借用上轮取消 run | `r4-11-record-trial-running.png`、`r4-db-receipt.json` |
| 两个子运行 | MC00889：`42ce1313-b5c5-4e17-83e3-7f2acb931b54`，21 次；MC00269：`b122ae64-064b-4a57-b59e-980cd918b4d2`，20 次 | `r4-db-receipt.json` |
| 结果和原文 | 页面 2 份：问题 2、其余三类 0；整理未完整、部分病历未对上原文及待人工条目仍可见。打开 MC00889 完整结果并点击出处，实际显示 HIS 药品原文 | `r4-12-record-trial-results.png`、`r4-15-record-source.png`、`r4-record-source-page.txt` |
| 自动汇总 | 两个子运行结束后生成，done，6 次调用；未冻结运行中对象。两份都有整理限制，仍保留已发现的问题，没有算成正常 | `r4-record-result-items.json`、`r4-db-receipt.json` |
| 下载、打开与内容核对 | 原始 Word／Excel 都由浏览器下载并实际打开；对象数=台账数=子运行数=Excel 行数=Word 总数=2；两份病案号、结论、互斥分类均与页面一致；全部说明与限制保留，Word 另明确需人工事项可与“问题”重叠；报告自身 1749 字未完成的限制保留 | `r4-record-trial-report.docx`、`r4-record-trial-details.xlsx`、`r4-content-check.json`、对应 `.txt`／`.json` |
| 日期 | Word 使用 `2026-11-05 20:36 UTC（UTC+00:00）`，与本次报告开始时间对应，没有示例占位 | `r4-record-trial-report.txt`、`r4-db-receipt.json` |
| 核对 → 发布 | 内容核对后点击“我已核对汇总与明细一致”及“发布此流程”；页面已发布，DB `is_published=1`，确认快照对应本轮报告 | `r4-13-record-published.png`、`r4-record-published-page.txt`、`r4-db-receipt.json` |
| 正式入口重新选两份 | 从发布成功页进入精确父版本，重新选患者00889、患者00269，页面列出 2 份，保留在“开始运行”之前 | `r4-14-record-production-ready.png`、`r4-record-production-ready-page.txt` |
| 正式运行 → 下载核对 | **未执行**。没有点击“开始运行”，没有正式病历 run_id 和正式下载件。60 次已用，剩余 60 次不足以覆盖两份约 50–60 次、汇总及在途／取消余量 | `r4-db-receipt.json`：本轮只有表格正式、病历试跑两个新父 run |

### 下载视觉检查：环境限制，不能声称已通过

两套 Word 均用打包 LibreOffice 渲染得到 PDF／PNG（表格 2 页、病历 7 页），但本机打包渲染器出现中文缺字。表格增加本机中文字体目录后复试仍缺字，未继续扩展环境修复，也没有改写原下载文件。`r4-table-render/`、`r4-table-render-cjk/`、`r4-record-render/` 留作证据。

因此本轮证明了真实下载、文件可解析、中文文本与表格内容完整、计数与限制一致，**不证明 Word 在 Word 应用中的视觉排版已验收通过**。缺字归为渲染环境待查，尚不能认定下载文件本身损坏；正式交付视觉质量仍需在有正常中文渲染的环境核对。

### 取消台账：现场失败 → 先红测试 → 最小修复，待重启

上轮取消 run 的 MC00889 子运行已于 04:13:47 cancelled，但第 0 条原始台账到本轮仍为 running；第 1 条 success 与对应子运行一致。页面按子运行投影为未完成，不能据此宣称原始台账已收尾。证据：`r4-cancelled-ledger-before.json`。

根因：`workflow_item_dispatch.dispatch_items` 在取消后仅等待 5 秒。子运行晚于这个窗口结束时，父执行器已经退出，原 `observe → finish_item` 不再执行；没有后续台账写入者。未延长取消等待、未伪造运行中对象终态、未另建服务。

修复仅在现有 `batch_check_service.py`：

- 父控制器异常退出且释放台账锁后，为已提交 Future 注册完成回调；子运行真正持久化终态后，用新连接、原台账锁及原 child/attempt 绑定调用既有 `finish_item`。
- 已取消批次再次请求取消时，核对仍为 running、但关联子运行已有真实终态的历史台账；不启动模型、不续跑、不重做报告。
- 台账现有 schema 没有 cancelled；取消子运行对应台账收为 failed，页面仍按取消语义显示未完成。其余 pending 对象及已完成兄弟对象不改。

两项新测试修改生产代码前分别失败，均明确复现 `['running', 'pending'] != ['failed', 'pending']`：

- `r4-ledger-red.log`：子运行在取消宽限结束后才退出。
- `r4-ledger-idempotent-red.log`：重复取消历史已取消父批次。

修改后两项通过：`r4-ledger-green.log`。相关回归 **69 项通过**，覆盖批量收尾、并发、继续、故障注入、报告 PG 和报告合同：`r4-regression.log`。日志中的 ledger commit failure 是既有故障注入用例，不是未解释的新失败。测试使用隔离 `*_test` 库和模型替身，无真实模型调用。`git diff --check` 通过。

**没有重启，所以没有在线复验本轮修复，也没有修写现存取消台账。** 需要 Claude 重启隔离 8100 后端和 Redis `/7` worker；随后可先对上述旧取消 run 重复取消并只读核对台账，预期不耗模型，再做一次比例适当的迟到取消收尾复验。

本轮修改文件：

- `backend/app/services/batch_check_service.py`
- `backend/tests/unit/test_batch_check_s3s4_pg.py`
- 本验收记录。

### 预算、收据及下一步

独立 Python 进程每 1 秒读取 `llm_call_audit` 增量，记录 `r4-audit-monitor.jsonl` 与 `r4-monitor-status.json`；与页面轮询独立。另设 105 次停止在途批次的保护，预留 15 次；本轮没有触发，没有取消本轮成功批次。监控在全部新父子运行与报告终态、审计稳定后结束。

| 调用归属 | 次数 |
| --- | ---: |
| 表格正式子运行 | 7 |
| 表格自动报告 | 6 |
| 病历 MC00889 新试跑 | 21 |
| 病历 MC00269 新试跑 | 20 |
| 病历试跑自动报告 | 6 |
| **合计** | **60 / 120** |

全部为 `qwen3.8-27b`；没有新原话整理调用、报告重做、正式病历调用或本轮取消后的额外报告。最终收据：`r4-db-receipt.json`；当前轮新父子均终态，两个报告均 done，两份父版本均已发布。

Now：

1. Claude 重启隔离 8100 后端和 Redis `/7` worker，加载本轮取消台账收尾修复；先无模型复验旧取消批次。
2. 病历不必重做创建、试跑和发布。下一轮从已发布精确正式入口重新选上述两份，重新检查来源新鲜度，留足约 50–60 次子运行、报告和在途余量，再正式运行、下载核对：<http://127.0.0.1:3100/skills/cdae5f43-8255-423f-9ec0-600c134604ab/run?version_id=febf4bc5-377f-4463-b01f-82f657830404>。
3. 正常中文环境补验两套 Word 的视觉排版。本轮没有把文本解析冒充视觉通过。

Later：统一 Word 附录和页面的分类用语，更多越界／混合样本。Not needed：再跑表格试跑、再建父技能、改业务规则、改模型路由、添加服务、扩大评测、绕过来源门禁、部署。

**第 4 轮最终 Verdict：PARTIAL；60 / 120 次，未超预算。**

## 第 5 轮收尾验收（2026-11-06 04:51 起，亚洲上海时间）

**两条功能链路在本地 HEAD `a934385062d36f589030faa77582cca6386fbfea` 完整执行通过；本轮 52 / 80 次。PR 交付 Verdict：PARTIAL——远端 PR 尚未包含本地四个修复提交，不能把本地验收结果直接归于远端 PR。**

沿用指定 Playwright WebSocket、1440×900、`3100 → 8100` 和 Redis `/7` worker。开始时工作区干净；本轮只更新验收记录，未改生产代码、技能、业务规则或路由，未重启、提交、推送、部署或 rebase，未读取或打印 `.env` 与 secrets。全部新增证据位于 `/Users/ryan/.yxdp2/qa/explore-20261106/feature-flow/evidence/`，以下使用相对文件名。

### 取消后迟到子运行的台账收尾：通过，0 次模型调用

复用旧父 run `d5675f98-f966-4f1a-bef3-a6c35de67b79`。操作前，第 0 条台账仍是 running，而子 run `c3a5f7f7-f38f-467a-a931-acb416cd2950` 早已 cancelled；第 1 条台账和子 run `1f6a0771-002e-4aa8-bd14-a388bedd2234` 均 success。

经隔离 8100 的原取消 API 连续两次请求，均 HTTP 200、父仍 cancelled。第 0 条原台账收为 failed，第 1 条仍 success；两条 child_id、attempt 均不变，成功兄弟项更新时间也不变。台账 schema 无 cancelled，failed 是既有存储语义，页面继续显示未完成。旧报告的全部收据字段保持不变，没有新建运行、续跑或重做报告，相关模型调用增量为 0。

证据：`r5-cancel-before.json`、`r5-cancel-api.json`、`r5-cancel-after.json`、`r5-closure-checks.json`、`r5-db-receipt.json`。网络记录最初两条 401 是验收脚本误加空 Bearer；按前端现有 debug 身份头修正后通过，不是页面鉴权缺陷。

另在当前代码重跑两项隔离 PG 测试：迟到子运行越过取消宽限后完成回调收尾、历史取消幂等收尾，**2 项通过**，见 `r5-ledger-tests.log`。测试使用模型替身和独立测试库，无真实调用。本轮没有再创建付费取消 run；在线证明为历史迟到台账收尾，新的 Future 完成回调由该隔离 PG 测试证明，两类证据不混称。

### 病历正式入口 → 运行 → 结果／汇总 → 下载：通过

沿用已发布父技能 `cdae5f43-8255-423f-9ec0-600c134604ab`、父版本 `febf4bc5-377f-4463-b01f-82f657830404`，精确子版本仍为 `7e8a4426-4f77-41cf-90ad-9d5a2ff2d4a8`；本轮不重复创建、试跑或发布。

| 步骤 | 当前现场结果 | 证据 |
| --- | --- | --- |
| 来源新鲜度 | 04:51、04:53 启动前两次只读核对。MC00889 的 `caab4bbf-6b37-4025-ae42-4f6a95996b9d`、MC00269 的 `fd8281e3-2b6f-4811-a8ba-e84db20a89f6` 均 active、默认可读、解析 success、事实 published、最新来源版本、v3 目录；79／132 条来源明细。当前 HIS 哈希与第 4 轮快照哈希分别仍为 `b4564c17…84540`、`5e4708df…11044`，未绕过门禁 | `r5-freshness-before-selection.json`、`r5-freshness-immediately-before-run.json` |
| 正式入口重新选两份 | 从精确已发布版本正式运行页，重新搜索并选择患者00889、患者00269；核对选择器响应中的 encounter/version 为上述两份，页面确认已选 2 份 | `r5-options-MC00889.json`、`r5-options-MC00269.json`、`r5-01-record-production-selected.png`、`r5-record-production-selected.txt` |
| 正式运行 | 04:54:44 点击“开始运行”，父 run `38234166-6798-42ab-9b08-f743f885227d`，`run_purpose=production_review`，父子均 success；2 条原台账均 success，无漏项，父子精确版本均一致 | `r5-02-record-production-started.png`、`r5-03-record-production-running.png`、`r5-db-receipt.json` |
| 两个子运行 | MC00889：`8a168db7-e93f-4c64-813d-79dbc371d93b`，25 次；MC00269：`17235181-7de8-47b4-b9d9-b314f2eaaa36`，19 次 | `r5-db-receipt.json` |
| 结果 | 页面 2 份：问题 1、需核对 1、没查完 0、没问题 0。MC00889 为“待人工判断”，保留整理不完整、原文未全核实和依据缺口；MC00269 为“有问题”，保留部分引用复核限制。已实际打开第一份完整结果，无人工改判 | `r5-04-record-production-results.png`、`r5-record-result-page.txt`、`r5-record-result-items.json`、`r5-05-record-manual-detail.png`、`r5-record-MC00889-detail.txt` |
| 自动汇总 | 两个子运行终态后 04:56:37 开始，04:58:36 done，8 次调用；没有重做报告。页面显示 2 个对象，同时明确汇总阶段尚有 3221 字未完成、另有 1 处需核对 | `r5-record-result-report.json`、`r5-db-receipt.json`、`r5-record-result-page.txt` |
| 浏览器下载并打开 | 点击“下载汇总 Word”和“导出全部明细 Excel”，两个下载均无 failure。原始文件由打包 python-docx／openpyxl 实际打开；Excel 为“明细”工作表，16 列、表头加 2 行，无公式 | `r5-record-production-report.docx`、`r5-record-production-details.xlsx`、对应 `.txt`／`.json` |
| 内容核对 | 对象数＝台账数＝关联子运行数＝Excel 明细数＝Word 总数＝2。Word 四分类、Excel 分类和结论均与页面逐条一致；两份 Word／Excel 共有的 12 个字段全部一致；两份病案号、子运行限制、汇总自身限制完整保留；按文字标注的 4 条问题统计与 4 条对象映射相符。Word 生成时间为本次报告实际开始时间并注明 UTC | `r5-content-check.json` |

这里的 success 只表示执行终态；本次不是临床正确性评测。需核对和未覆盖没有算作正常，报告明确保留限制，不以下载成功冒充“已查全”。

### Word 视觉补验与环境问题关闭

默认打包 LibreOffice 的字体配置未扫描到中文字体，原下载件重渲染仍缺字。将**本次渲染进程**的 `FONTCONFIG_FILE` 指向证据目录中的临时配置，显式列入 macOS 字体目录后，使用同一打包渲染器即可正常显示中文；未改系统字体、依赖包、服务或下载原件。

第 4 轮表格正式 Word 重新渲染为 3 页，**3 页全部实际查看**；本轮病历正式 Word 渲染为 16 页，**16 页全部实际查看**，中文正常，无裁切或重叠，长表格正常跨页续排。证据：`r5-fonts.conf`、`r5-table-render.log`、`r5-table-render-fontconfig.log`、`r5-table-render-fontconfig/page-1.png` 至 `page-3.png`、`r5-record-render.log`、`r5-record-render/page-1.png` 至 `page-16.png`。这关闭了第 4 轮的中文渲染环境阻塞；不声称已在原生 Microsoft Word／Excel UI 验证。

### 预算、变更与 PR 状态

独立只读进程每秒监控 `llm_call_audit`，从 04:51:34 到所有父子运行及报告终态、审计稳定后结束。另有 65 次取消保护，预留 15 次在途余量；**未触发**。最终 52 次均为 `qwen3.8-27b`：两个病历子运行 25＋19，自动报告 8；取消台账复验、下载和其余核对 0 次。证据：`r5-start.json`、`r5-audit-monitor.jsonl`、`r5-monitor-status.json`、`r5-browser-final-state.json`、`r5-db-receipt.json`。

本轮没有新增需修复的执行／台账／计数缺陷，没有生产代码修改和待重启点。两个本轮目标均已完成；不扩大临床质量评测或调整读取限额。非阻塞的后续可读性项：Word 数据来源文字仍显示沙箱路径 `/input/明细总表.xlsx`，表格 Word 正文与附录对重叠人工事项的用语可统一；不影响本次对象、分类和限制核对，留 Later。

最后执行 **`git fetch origin` 成功**。最新 `origin/main=7411de09e1437a7de5e929f2eb61ad16386e923d` 是远端 PR 及本地已验收 HEAD 的共同祖先；只读三方检查均无冲突，GitHub 亦为 `mergeable=MERGEABLE`。PR 仍是 Draft，`mergeStateStatus=BLOCKED` 不代表合并冲突。

但远端 PR head 仍为 `98ef51668cb47f8cba674f15f37f51aa3fb91271`，缺少本地已验收的四个提交：`9a6ebfb6d`、`5fd6d9064`、`a2db83c79`、`a93438506`。证据：`r5-git-receipt.json`、`r5-merge-tree-remote_pr.txt`、`r5-merge-tree-tested_local_head.txt`。未推送、rebase 或修改分支。

### 验收总结

表格链路已完成大白话创建、步骤／子版本确认、两行试跑 `e438ef27-284f-474d-aa21-d0355ebd2669`、汇总核对、发布，再从正式入口重新上传一行正式运行 `cdd83fc8-fb22-4fb7-b8c4-27857ad36846`，结果／汇总／Word／Excel 内容均通过，本轮补齐 Word 中文视觉核对。病历链路已完成同样的创建确认、两份稳定来源新试跑 `169b6759-20e3-43c7-9c65-c1d809ff203c`、汇总核对和发布，本轮运行前复查来源并从正式入口重新选择同两份，正式 run `38234166-6798-42ab-9b08-f743f885227d` 的结果、汇总和 Word／Excel 核对通过，明确保留问题 1／需核对 1及全部限制；旧取消 run `d5675f98-f966-4f1a-bef3-a6c35de67b79` 的迟到子运行台账也已零模型在线收尾。第 1–4 轮发现并修复的问题包括：①病历数组类型及批量冻结／交接丢台账；②部分复核与未覆盖在结果、Word／Excel 中丢失或计为正常；③Word 分类口径、汇总自身限制和生成日期；④越界要求被静默忽略；⑤预览、版本、来源错误与取消原因暴露内部表示，以及准备阶段提前报错；⑥取消后子运行未结束就生成报告、迟到子运行台账无人收尾。本轮复验未再改生产代码，52／80 次、无需重启。**本地两条功能链路通过；PR 远端缺四个已验收修复提交，当前交付 verdict 为 PARTIAL，待 Claude 在已有授权范围内同步后再按该精确 HEAD 进入 review。**
