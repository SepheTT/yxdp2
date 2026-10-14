# 流程表单 AI 辅助分析

状态：**PARTIAL**。流程分析实现、TypeScript、154 项前端和 184 项相关后端回归通过；平台全套执行 3071 项、零跳过，但有 3 个未通过的既有测试，不能宣称平台验收通过。

## 冻结目标与原因

目标：流程创建表单与能力表单共用“AI 辅助分析”，对说明栏及每张步骤卡片的自由文字给出可忽略批注，定位到对应原文，不自动修改文字或接线。

完成条件：流程模式可初始化与逐目标分析；六个可见说明栏和步骤卡片的“做什么/交出什么”有批注展示；原文、卡片身份、引文与 UTF-16 定位一致；越栏/越卡片/接线主批注丢弃；不改变现有保存、核对、生成、试跑、发布和新建能力返回流程链路；TypeScript、前端、后端相关回归及平台离线验收通过，零跳过。

现场因果链：底层批注 schema 已支持 `mode=workflow`、`step_id`、一卡片多字段与安全投影；保存表单适配器强制按能力表单解析并拒绝流程，HTTP 目标 DTO 只允许七栏；前端 hook 也拒绝流程，FormPage 隐去面板及批注。只取消 UI 条件无法接通请求，也不能定位卡片。

工作区：`yxdp2-wt-wfanalysis`；分支：`feat/workflow-form-ai-analysis`；HEAD 与本机 origin/main：`160940d8934c300dae5cb1bae6bcc354d6c770da`。起始仅有用户未跟踪的 `.codex-out/`，保留。已读 AGENTS.md Decision and Execution Standard、开发入口文档及 skill 创建协议。本任务扩展创建表单的分析功能，不创建、改造或接线业务 skill，协议中的 skill 接线确认步骤不适用。

## 复用与扩展判断

| 内容 | 判断与现场依据 |
| --- | --- |
| 分析服务、状态与安全投影 | 复用 `authoring_annotation_service.py`。`AnalysisSnapshot` 已接受流程；`AnalysisTarget` 已要求一栏/一卡片一个目标；`_inputs` 已拒绝拆分同一卡片。沿用 Redis 临时状态、保存 revision、所有权、幂等、取消、手动重试、超时和迟到输出拒绝。没有新分析服务/API 路径或数据库表。 |
| 保存表单解析与目标集合 | 扩展 `authoring_form_analysis_service.py`，通过现有 `parse_form` 解析流程。六个说明栏各一个目标；步骤卡片以 `step:<稳定 step_id>` 为目标，包含 `description` 与 `handoff_text` 两个原文字段。被卡片替代的隐藏 `steps` 旧文本不送模型。 |
| mode 与 HTTP 请求合同 | 请求 mode 必须匹配已保存表单，错误明确拒绝，不静默切换。扩展 `authoring_form.py` 目标 DTO：七栏或合法卡片 ID；selected targets 上限 26 对应六栏加平台现有最多 20 卡片。不存在的目标继续由现有分析服务拒绝。 |
| processing 合同 | 能力的 material/table/encounter 合同继续原样使用。流程没有同一个 processing 选择；扩展 `InputContractFact` 的 workflow 枚举，从 `WorkflowFormInput.cards.start_fields` 提供已保存的名称/类型/必需性事实，不把它伪装成某种能力输入合同。 |
| 所选能力、处理方式和输入接线 | 从已保存 cards 投影为只读上下文，含卡片顺序、精确版本选择、输入/整合/交付/最终结果接线。它们不能成为批注主位置或关联原文，不允许模型改写。分析不声称已核验所选能力的实时调用合同、权限或发布资格；这些仍由现有流程核对/生成 owner 校验。 |
| 资料与样例 | 复用文件所有权/可用性检查和字节 hash；流程未建立能力模式的确认表头/映射，因此样例结构不假造、不推断缺列或行值缺失。附件作为只读上下文。 |
| 引文与模型权限 | 复用越目标丢弃、关联引文校验、重复/缺失引文安全定位、模型 must_fix 降为 suggestion。扩展可见关联原文白名单：六栏与卡片两个文字字段；JSON 接线、名称和附件对象不作为引文。流程特有建议不建立新的平台硬规则。 |
| 前端 | 复用 AnalysisPanel、AnnotatedField、AnnotationList 与分析 hook。仅扩展动态目标、卡片身份和字段 DOM ID；忽略仅影响本轮展示，没有保存原文或接线的副作用。 |

流程名称维持与能力名称一致：作为理解用途的只读上下文，不新增名称批注编辑控件。卡片“怎么处理”是 each/all 选择项，并非自由文本；纳入只读上下文，不设模型改写入口。

## 流程特有建议

在既有 `authoring_annotations_v1.md` 提示词中追加 workflow 分支：核对步骤间交接是否说清、最终结果是否对应用途、是否只有能力名称而缺具体动作、版本/处理方式/接线看起来是否缺少或不一致。每条意见仍必须引用本目标已有文字；未填写的另一栏或卡片不能伪造空引文。只读上下文只能支持“请核对”的建议，不冒充平台验证结果或生成资格。

## 改动与交互

- 后端：保存表单适配器、两个请求 DTO、输入事实枚举、可见原文投影白名单及原提示词。分析 begin/get/analyze/cancel 继续使用已有接口；流程分析不调用 prepare/compile/generate，不写 PG 业务状态。
- 前端：FormPage 在两种模式都传入 analysis 并展示同一个面板。hook 按动态目标推进、跳过空目标；面板统计六栏加卡片进度。卡片文字使用现有高亮/列表，DOM ID 保留稳定 step_id 和字段；同词跨卡片也不会按首次匹配定位。
- 忽略/恢复、取消、手动重试、编辑失效与中文失败文案复用能力模式。卡片文字、顺序、版本或接线变化使整份快照失效；空字段不会冒称已经被 AI 审阅。
- 回归发现保存 CRLF 原文与原生 textarea LF 坐标不同：定位时仅将原文 UTF-16 坐标转换到文本框坐标，并先验证文本框内容对应归一化原文；保存值、引文和高亮仍保留原始字节。不改原文。
- **未修改 `form-content.ts`、`SectionFields.tsx` 或例子代码。** 没有新增模型路由、预算、生成门或服务。
- manifest 原分组和值保持不变，仅末尾追加 `workflow-form-ai-analysis`，包含新增后端合同回归。流程 DOM 新用例进入原文件，沿用既有前端脚本与平台 runner。

## 测试与证据

| 检查 | 最终结果 |
| --- | --- |
| `npx tsc --noEmit --incremental false` | 通过，退出 0；`/tmp/wfanalysis-tsc.log` |
| `npm run test:authoring-forms` | **154 项通过，失败 0、跳过 0**：表单 API 6，分析 API 8，通用填写页 83，流程填写页 51，高亮安全 6；`/tmp/wfanalysis-frontend-final.log` |
| 后端相关回归 | **184 项通过，失败 0、错误 0、跳过 0**；`/tmp/wfanalysis_focused_final_20261014_test.log` |
| 平台离线验收 | **执行 3071 项，失败 3、错误 0、跳过 0**，1075.407 秒，退出 1；`/tmp/wfanalysis_platform_20261014_test.log`。新增流程分析 12 项在全套中通过。未取得全套通过结果。 |
| manifest / 源码核对 | 原 manifest 分组和值均一致，新组在末尾；18 个实现/测试/manifest 文件 hash：`/tmp/wfanalysis-source-hashes.json`；最终复查漂移 0；`git diff --check` 通过。 |

新增测试：后端 12 项、流程 DOM 11 项、分析 API 1 项。后端验证真实隔离 PG/私有 Redis 状态及 mock exact-provider 输出，不使用真实模型。184 项相关回归包含新增流程分析、原能力分析 PG、分析状态机、引文/权限投影、越栏丢弃、用户可见批注 DOM 和流程保存/生成/返回链路。

关键覆盖：流程 mode 与 revision、六栏+稳定卡片身份、最多 20 卡片、双字段一卡片、UTF-16/emoji/CRLF、跨卡片引文、越栏/越卡片/接线主位置丢弃、非法关联引文失败、只读 JSON 引文丢弃、required_information 越卡片失败、空/半空卡片、保存/重排/版本/接线变化 stale、所有权、取消迟到输出、建议不改变 prepare/generate。DOM 验证对应栏/卡片展示、同词跨卡片正确选择、忽略/恢复无原文写入、关联导航、单卡片重试、编辑/重排失效、取消和空字段；既有创建能力返回流程、精确版本恢复和发布回归继续执行。

首轮测试中的修正：后端新测试误写了既有 reason_code 前缀，改为实际 `analysis_envelope_quote_mismatch`；CRLF 定位暴露的文本框坐标差异已按上述根因修复；能力模式原“七栏分析已完成”文案保留。首轮未通过不计为最终通过证据。

## 隔离与交付限制

所有后端运行先由 `tests.support.test_env` 建立测试隔离，模型为 mock，使用本任务专属 *_test 库、私有测试 Redis 与临时 storage。没有访问应用 Redis/Qdrant、写主仓或主仓 .git、重启 3000/8000、SSH、commit/push。frontend/node_modules 使用工作区开始时已有依赖软链，保留；后端直接执行既有虚拟环境 Python，缓存写 /tmp。为平台 Node 合同测试在当前工作区临时链接了已有 agent-runtime/node_modules，结束时已移除。没有安装依赖或修改主仓。

真实模型调用：**0 次**。本报告证明离线合同、DOM 交互和既有生命周期回归；没有声称真实模型质量、真实浏览器视觉或服务已上线验证通过。

Now：流程说明栏/卡片批注与本轮离线验收。
Later：如需确认真实模型建议质量，可按用户上限在隔离实例验证；不属于本轮已执行证据。
Not needed：平行分析服务、新持久化表、自动改文/自动接线、新平台硬规则、改运行/发布政策。

## 平台未通过项与停止依据

1. `RecognitionPolicyContractTests.test_node_consumer_contract_for_table_paragraph_and_heading`：工作区缺少 agent-runtime/node_modules，Node 无法加载 `ajv`。临时链接现有依赖后，原 Node 合同检查 **3 项通过、失败 0、跳过 0**；日志 `/tmp/wfanalysis-node-dependency-fixed.log`。没有改这个测试或 Node 生产文件。
2. `OcrTableRepairConcurrencyTests.test_timeout_during_repairs_joins_children_and_removes_pdfs`：在总超时 2.5 秒、模拟请求延迟 0.7 秒条件下，没有出现测试要求的 `table_repair` 调用记录，断言失败。首轮全套、独立复现、停止并行验收后的串行独立复现均失败。**不能仅归因于并行负载，根因尚未完全确认**；对应测试与 `backend/app/parsing/vlm_ocr_parser.py` 均与 HEAD 字节一致。串行日志 `/tmp/wfanalysis_ocr_serial_diagnosis_20261014_test.log`（1 项、失败 1、错误 0、跳过 0）。本任务没有修改 OCR 或调整时间预算/断言。
3. `LibraryBatchDocTypeDomTests.test_actual_library_and_picker_components` 的 EnhancedFilePicker.folder-list 子测试：全套中读取预期 DOM 元素失败。与第二轮的 `BatchLedgerPG.test_child_timeout_requests_cancel_without_false_terminal_and_dispatches_next`（150ms 预算）一同独立复现后，**2 项 Python 回归通过**；日志 `/tmp/wfanalysis_failure_diagnosis_20261014_test.log`。通过只能证明该次独立运行，不替代整套通过，也不能据此宣称已经完全定位其波动原因。

补齐 Node 依赖后启动了新测试库的完整重跑，曾与第一轮收尾并行；它出现上述 150ms 批量等待用例失败，随后已取消，退出 130。`/tmp/wfanalysis_platform_final_20261014_test.log` 是未完成的失败重跑，**不是最终通过证据**。OCR 串行复现仍失败后停止扩大验收循环。跨入 OCR/批量等待/文件选择器的修复会超过本任务；本轮不修改这些区域、不放宽断言、不移除 manifest 用例。

因此未满足的完成条件只有“平台全套验收通过”；实施与专项离线回归已经完成。下一步需单独诊断平台未通过用例，再取得全套通过结果，才能把本报告提升为 READY。

## 最终清理与冻结

七个本任务专属测试库已删除；删除前活跃连接为 0，删除后剩余库数为 0。临时 agent-runtime/node_modules 链接已移除，原 frontend/node_modules 链接保留；清理记录 `/tmp/wfanalysis-cleanup.log`。七份测试隔离记录的 nonlocal-attempts 均为 0。没有终止其他库连接或运行服务。

18 个实现/测试/manifest 文件 hash 复查漂移 0。HEAD 与本机 origin/main 仍为起始 SHA；index 无本轮写入。工作区只包含本轮 18 个改动文件、此报告及原 `.codex-out/`；未提交、推送、合并或发布。`form-content.ts` 与 `SectionFields.tsx` 均与 HEAD 字节一致。
