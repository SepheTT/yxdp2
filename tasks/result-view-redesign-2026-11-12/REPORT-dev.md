已把 packet 单份结果改成“概览和构成条＋说明行＋左侧合并列表＋右侧逐条详情”，并给批量抽屉加上上一份／下一份。
没有改变设计确定的计数、分组、结论、理由或出处口径；创建页额外去掉两处重复复核提示，落实设计要求的“只出现一次”。
本机代码与指定回归已通过；受影响测试的 6 条前端失败均在同一 main 提交复现，真实数据浏览器验收和截图由 Claude 完成，对象重复与理由内部编号留在另一条排查线。

## 范围与基线

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-resultview`。
- 分支：`feat/check-result-view-redesign`。
- 开始时 HEAD 与 `origin/main` 均为 `2f153de73e332aa508803062ec47e2f40a3fc5b5`；开始时无 tracked 修改，只有用户提供的本任务文档目录未跟踪。
- 按 `design.md`（含第 11 节）、`plan.md` 和原型结构实施。没有修改这三份输入文件。
- 只修改计划列出的前端文件，新增计划规定的模型、测试、四块组件和本报告。没有修改后端、agent-runtime、依赖或软链接；没有启动服务、开浏览器、连接两台测试机、部署、stage、commit、push、merge。

## 文件变更

| 文件（相对 frontend/src/） | 变化 |
| --- | --- |
| `components/skill-run/packet-result-model.ts`（新增） | 计数、对象日期、分组、合并、排序、筛选、提示码文案；保留每条原始 item 引用 |
| `components/skill-run/packet-result-model.test.ts`（新增） | 14 条纯函数测试 |
| `components/skill-run/packet-result-presentation.ts` | 只改平台标签：未见问题、需人工核对、不涉及 |
| `components/skill-run/CheckItemsReport.tsx` | 只补 coverage_snapshot.objects 类型；packet 入口条件与非 packet 主体不变 |
| `components/skill-run/PacketCheckItemsReport.tsx` | 重做布局、选择与筛选状态、仅组件内焦点生效的方向键；删除旧卡片、四格计数、按钮筛选组、黄条和弹窗 |
| `components/skill-run/packet-result/Overview.tsx`（新增） | 待处理／未完成／无需处理／进行中概览、构成条与图例 |
| `components/skill-run/packet-result/NotesLine.tsx`（新增） | 常显说明行、未读警示、折叠的判断标准／背景表／整理提醒／关于结果 |
| `components/skill-run/packet-result/PendingList.tsx`（新增） | 名称分组、日期范围、合并行、其余项计数、筛选清除 |
| `components/skill-run/packet-result/ItemDetail.tsx`（新增） | 每条记录切换、该项原文／理由／建议／依据；未完成原因与未采用原回答；上下条导航 |
| `components/skill-run/ReportSources.tsx` | 抽出 originalSourceLinks，原组件保持原有链接、折叠与文案行为 |
| `components/skill-run/PacketCheckItemsReport.dom.test.tsx` | 旧事实迁移到新结构，并补充交互与通用性验收，共 31 条 |
| `components/result-view/BatchResultTable.tsx` | 抽屉标题与结论标签、页内导航、筛选总数下的位置、图标新页链接；刷新按 item_index 保留当前项；头部与内容滚动区分开 |
| `components/result-view/BatchResultTable.dom.test.tsx` | 保留原 3 条，新增 6 条头部、刷新、边界、筛选分页测试，共 9 条 |
| `components/skill-studio/authoring-v3/BridgeWorkspace.tsx` | 下载用词统一；仅 packet 结果页去掉外层两处重复复核提示 |
| `components/skill-studio/authoring-v3/BridgeWorkspace.dom.test.tsx` | 改写部分完成与下载文案断言，并检查复核提示只有一次 |

## 按任务验证

| 任务 | 先失败的证据 | 实现后结果 |
| --- | --- | --- |
| 1 纯函数 | 新测试因模型模块不存在失败 | `node --import tsx --test src/components/skill-run/packet-result-model.test.ts`：14/14 PASS；该步 tsc 0 错误 |
| 2 报告界面 | 新结构 DOM 测试初跑：28 条中 26 条失败 | 任务完成时 28/28 PASS；补充逐条出处、连续方向键、三类对象及无作者词标题验收后 31/31 PASS；原样 `ReportSources.dom.test.tsx` PASS；任务完成时 test:b2-bridge 97/97 PASS |
| 3 抽屉头部 | 原 3 条通过，新 5 条失败 | 任务完成时 8/8 PASS；补充分页口径后 9/9 PASS；`UserTableReviewSummary.dom.test.tsx` 原样 PASS（四组脚本断言） |
| 4 下载文本 | 单独运行下载测试，因缺少“有 1 项按通用标准判断（未设定本院标准）”失败 | test:b2-bridge 97/97 PASS；最终连同补充验收 100/100 PASS |
| 5 整体验证 | 不适用 | 见下表及 test-affected 逐项说明 |

命令均在 `frontend/` 下运行（test-affected 在仓库根）。没有把 DOM/离线测试当作浏览器或真实检查验收。

## main 基线与最终对比

| 命令 | main 基线 | 最终 |
| --- | --- | --- |
| `npx tsc --noEmit -p .` | PASS，0 个错误 | PASS，0 个错误；新增 0 |
| `npm run test:b2-bridge` | PASS，87/87 | PASS，100/100 |
| `npm run test:run-ui-batch3` | PASS，46/46 | PASS，52/52 |
| `npm run test:retire2a` | PASS（38 条 node:test 与后续脚本断言均通过） | PASS，原有断言均通过 |
| `npm run test:patient-records` | PASS，整条命令 exit 0 | PASS，整条命令 exit 0；含原样 ReportSources 测试 |
| `npm run test:table-review` | 未要求单独采集基线 | PASS，整条命令 exit 0；含 9/9 BatchResultTable 测试与原表格报告测试 |
| `git diff --check` | — | PASS |

日志：`/tmp/resultview-baseline-*.log`、`/tmp/resultview-task1-*.log`、`/tmp/resultview-task2-*.log`、`/tmp/resultview-task3-*.log`、`/tmp/resultview-task4-*.log`、`/tmp/resultview-final-*.log`。基线 tsc、任务 1 tsc、任务 2 tsc、最终 tsc 日志均无错误输出。

## 旧断言逐条迁移（没有删除事实）

| 原测试事实 | 新结构中的对应断言 |
| --- | --- |
| 部分完成不能被外层 success 覆盖；正常只计数 | “另有 3 项未完成，不算正常”；列表只有 5 个待处理项；逐条点开三种未完成原因；正常记录不在列表 |
| 全部未完成不能变正常或作者人工词 | 琥珀色“本次检查没有完成”；不出现绿色结论；单条说明“不计为正常” |
| 隐藏正常项的通用判断提醒仍保留，未完成与范围项不冒充通用判断 | 说明行有方面；展开后计数为 1；正常项说明保留；未完成详情没有通用标准行 |
| 整理提醒跨对象、方面去重，正常项也保留 | “有整理提醒”；展开后丢弃 2 条；原提醒文字和“不代表原文没有相关记载”保留 |
| run 级去重数优先 | preparation_coverage.narrative.counts.rejected=3 时显示 3 条 |
| 已采用的人工结论已完成，出处提示不改变类别 | 选中人工行后有作者词标题与出处提示，没有未完成原因块 |
| raw 作者词匹配优先；多词映射不能随机选 | 详情保留“作者对应词：…；本次未选明具体用词”，标题用平台词 |
| 拒绝采用的回答不能当已完成问题 | 归入未完成；展示“回答引用的出处未找到，未采用”；原回答在折叠内，依据仍可见 |
| 零项与全部范围排除不同 | 原两组标题、解释保留，均不出现全正常空状态 |
| 空筛选不能声称全正常 | 筛选后刷新导致该类消失，显示空筛选；可清除恢复未完成列表 |
| 显式零列不能伪造病程整理失败 | 选中原整理失败项后显示“必需材料没有读全”，不显示病程整理失败 |
| 出处类别、原文、位置不丢 | 右栏分当前记录、其他记录、依据资料、作者规则、计算说明；保留原文与页码，其他依据只有其他记录可打开原文 |
| 模型排除与 host 排除都不计正常／未完成 | 两种来源均保留范围排除说明与不涉及计数 |
| 未逐字核对的引文不高亮 | 原文区没有 mark；保留原引文与未核对说明；带 ref 的两种警示挂在该卡下 |
| 背景参考／没用上两张表 | 更多说明内两表、名称、实际参考数与没用上数均保留 |
| all-retained 与未读分开 | 全保留时常显回退说明；有未读时常显琥珀色未读提示，说明面板仍关闭 |
| 大量未完成项不丢对象、方面、原因；与已采用问题分开 | 原“按原因聚合卡片”结构退场；43 个列表入口都保留，点第 40／41 条可分别看容量／时间原因；另两条问题与人工仍存在 |
| 非 packet 的旧 UnfinishedCheckItems 分组、未采用原回答 | 原测试保持不变并通过 |

创建页另有两处断言调整：部分完成的长句改为新概览短句＋“需要处理 2 项”；下载断言换新通用标准用词，并新增整行五类计数断言。恢复精确版本、没有自动重跑、未完成原因、整理提醒与分母等原意保持。

## 下载文本前后差异

| 内容 | 之前 | 现在 |
| --- | --- | --- |
| 平台正常词 | 正常 | 未见问题 |
| 平台人工词 | 需人工 | 需人工核对 |
| 范围排除词 | 按范围无需检查 | 不涉及 |
| 通用标准总说明 | 有 n 项使用通用判断（未定院内口径） | 有 n 项按通用标准判断（未设定本院标准） |
| 逐条通用标准行 | 此项按通用判断（未定院内口径） | 按通用标准判断（未设定本院标准） |

下载分母、已完成／未完成数、未完成原因、整理提醒、原文出处和“不代表原文没有相关记载”保持；正常和不涉及仍不下载逐条详情。作者结论词仍由 packetAuthorWord 决定。没有修改 Excel／表格导出或后端。

## 计数、追溯与通用性

- 合成 16 项样本：有问题 4＋待人工 4＋未见问题 4＋不涉及 4＝16，需要处理 8、无需处理 8。4 条同名记录按方面合成 2 行，逐条切换覆盖全部 8 条待处理 item 的独立理由和独立原文。
- model.total 取五段之和；not_checked 按 `completion.uncompleted_pairs ?? 实际数`，其余类别沿用 packetCategory。正常与不涉及没有列表或详情入口。
- 差异样本（刻意构造的测试）：items 实际 2 项（问题 1、未完成 1），expected_pairs=2、uncompleted_pairs=3，因此五段之和和展示总数为 4，与 expected_pairs 相差 +2；按设计以五段之和为准。其余一致样本总数与 expected_pairs 相同。
- 没有读取本机 113 份真实结果；真实数据是否存在计数差异由 Claude 浏览器验收核对。本报告不声称已跑真实数据。
- 日期只读 coverage_snapshot.objects 的成员来源日期，取最早；不从 basis.source_date 猜日期。同日按钮加序号；无日期用记录序号。
- 没有改写 item.reason、recommendation 或 quote；仅用 MarkedText 处理已有出处标记，未核对引文不加 mark。作者词存在歧义时保留对应词；合并行内作者词不同则用共同平台类别，逐条详情仍保留各自作者词。
- 通用性自查：用药项目、收费项目、检验项目三组合成名称和方面走同一套计数、合并、选择与详情测试，全部通过；生产新增文案没有“药品／药师／用药／医嘱”，没有按对象名、方面名做业务分支。业务词只来自测试输入数据；未完成文案复用指定现有函数。
- 本次没有运行模型或真实检查，自动结论率不适用，业务推理结果没有改变；模型/API 实验调用为 0。会话 token 精确用量不可从当前工具读取。

## 与设计、计划的关系及退场

- 界面结构按原型的概览／说明／分栏／逐条详情实施；原型示例的业务词和“没查完”没有带入。文案以设计第 6 节为准。
- 纯函数放在计划指定的独立 packet-result-model.ts；packet-result-presentation.ts 只改标签。该点采用更具体的计划文件安排，功能符合设计第 5 节。
- 计划中的技术选择：左栏自然高度；右栏 sticky，最大高度 `calc(100dvh - 8rem)`，内容超出时内部滚动；左右列使用可收缩网格、长文本 anywhere 换行；不引入手机布局。是否在三个真实入口都无横向溢出、sticky 实际效果如何，仍需浏览器核对。
- 创建页父组件原来另写两次“结果需人工复核”。为落实设计的单次提示，除计划所列下载部分外，在同一个允许修改的 BridgeWorkspace.tsx 中仅对 packet 结果页去掉两处重复提示；非 packet 页面保持原样。新增断言先失败（3 次），修正后为 1 次。
- 批量刷新后若当前项不在本页，保留最后一次读到的内容，位置显示“当前记录不在本页”，上下份均禁用；不猜它在其他页的位置。
- 旧代码搜索结果存于 `/tmp/resultview-retirement-scan.log`：只剩 Packet DOM 测试中两条“旧节点／旧词不存在”的否定断言，以及 UnfinishedCheckItems.tsx 的 b2-result-item（非 packet 旧报告仍使用，按设计保留）。packet 生产组件已无旧四格、筛选组、卡片、通用黄条、出处弹窗或旧通用标准用词。表格类 CheckItemsReport 主体与导出没有重做。

## test-affected

命令：`scripts/dev/test-affected.sh origin/main --report-dir /tmp/resultview-test-affected --timeout 1200`。
选择为受影响＋固定冒烟，后端 74 个模块、前端 303 条命令，另加类型检查；没有改门禁或扩大成新 benchmark。
最终 exit 1，整体 FAIL，耗时 494.108 秒。后端非隔离 838/838 PASS；隔离项 1 PASS、1 个已登记失败。前端 303 条命令＋1 条类型检查中，298 条 PASS、6 条 FAIL。类型检查通过。

6 条前端失败均在临时目录中提取的 main 精确提交 `2f153de73e332aa508803062ec47e2f40a3fc5b5` 上，以相同测试命令、相同依赖和相同离线环境重新执行，全部复现相同失败。没有切换分支或改动当前工作区来做对照，也没有把它们登记为新的隔离项。

| 失败测试（frontend/src/ 下） | 本次选测与 main 对照的相同失败 | 本次相关性 |
| --- | --- | --- |
| `components/skill-editor/PlatformAuthoringPanel.dom.test.tsx` | jsdom 没有实现 window.confirm，删除未执行，空 code 仍留在 JSON 中，删除断言失败 | 非本次引入；测试与生产 owner 均未修改 |
| `components/skill-studio/authoring-v3/AnnotationList.dom.test.tsx` | 第 16 行 JSON.parse 得到 undefined，报 SyntaxError | 非本次引入；同提交独立进程复现 |
| `lib/document-distillation-lifecycle.test.ts` | 第 13 行预期的“进入审核／启用此版本／恢复该版本”源码文案不齐 | 非本次引入；文档提炼界面未修改 |
| `lib/document-distillation-scope.test.ts` | 实际“确认提炼范围”，断言仍预期“确认蒸馏范围” | 非本次引入；同提交文案断言复现 |
| `lib/document-repair-workspace.test.ts` | 旧测试要求页面源码包含 DocumentRepairWorkspace，当前页面不包含 | 非本次引入；对应页面和测试未修改 |
| `lib/knowledge-source-preview.test.ts` | 非 404 错误实际显示“操作未完成，请稍后重试。”，断言仍预期原始错误 boom | 非本次引入；同提交行为复现 |

后端隔离失败为 `unit.test_run_completion_persistence.WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary`：既有 `batch_report_service.py:85` 写边界未走统一投影；已在仓库 test_quarantine.json 登记，runner 单独执行并匹配原失败。另一条被选中的隔离测试通过。本次没有改后端或隔离清单，也没有绕过门禁。

证据：`/tmp/resultview-test-affected/summary.json`、`selection.json`、`frontend-256.log`、`frontend-278.log`、`frontend-288.log`、`frontend-289.log`、`frontend-291.log`、`frontend-293.log`；总日志 `/tmp/resultview-test-affected.log`。main 独立副本为 `/tmp/resultview-main-baseline/frontend`，六条对照执行结果与原始日志在 `/tmp/resultview-main-repro/results.json` 及同目录日志。

选测执行期间的最后两项局部补充（创建页重复复核提示、人工类别无作者词时的理由标题），已在完成后对最终代码重跑 test:b2-bridge（100/100）与 tsc（0 错误）；没有用旧输出替代最后变更的验证。整体选测 FAIL 不被描述为通过；后续 safe_merge 的门禁处置由 Claude 按项目规则决定，本执行会话没有合并授权或操作。

## 尚未做与回退

- Now：Claude 依设计 §8.3，用真实批量、单份页、创建页、未完成、全部无需处理样本完成浏览器走查，检查布局、出处、方向键、筛选和截图；本报告不替代它。
- Later：跨页自动切换、逐条确认／驳回／完结、非 packet 表格主体改版、依据资料的可定位链接。
- Not needed：新依赖、后端契约、模型／部署配置变更。本次不处理对象重复或理由内部编号。
- 尚未提交或部署，回退只需由 Claude 复核后撤回上表列出的本次前端 diff，并移除本次新增组件、模型及测试；保留用户输入文档和后续用户修改。未执行任何回退或清理操作。

DEV_READY：本次展示改动、指定回归与类型检查已完成；选测整体 FAIL 的 6 条前端失败已在 main 独立复现，门禁未修改，浏览器验收与后续审核由 Claude 完成。

## 第二轮：记录编号显示替换

本轮只解决理由中出现 rs_ 内部记录编号的问题：在显示和文本下载时替换为“名称（MM-DD）”；历史保存结果通过同一前端展示路径生效，保存的原文不改。工作区仍为 `yxdp2-wt-resultview`，分支 `feat/check-result-view-redesign`，HEAD 仍为 `2f153de73e332aa508803062ec47e2f40a3fc5b5`。

### 做了什么

- `packet-result-model.ts` 新增纯函数 `objectHandleLabels`、`replaceObjectHandles`。名称优先取 items 中该对象的非空 object_name，再取 coverage_snapshot.objects[].name；两处均无名称时沿用“未命名记录”。日期只复用 objectDates，无日期只显示名称；正常项和仅存在于快照的对象也纳入标签映射。
- 完整编号优先精确匹配；至少 6 位十六进制的前缀只有唯一匹配时才替换，同时去掉紧接的 `...` 或 `…`。未知和歧义编号连同原截断符号保留；E0029 等材料编号及其余文字保持原样。
- 原有 tabLabel 的同日序号按每个合并行重算。现在抽出对象级标签生成，按对象首次出现顺序、同名和日期编号；同一对象跨检查方面或类别只编号一次，文本和按钮共用这个序号。按钮仍为 `05-21`、`05-21（2）`，对应文本为“名称（05-21）”“名称（05-21（2））”；无日期按钮仍按原规则显示“记录 n”。
- `packet-result/ItemDetail.tsx` 的理由、建议及“原回答（未采用）”先替换文字再交给 MarkedText。MarkedText、出处卡片、引用核对与保存数据均未修改；测试验证输入报告不被改写，原文引文中的 rs_ 编号仍保留。
- 新增 8 条纯函数测试、2 条详情 DOM 测试、1 条下载 DOM 测试，覆盖完整编号、两类截断符号、6 位下限、歧义、未知、无日期、名称回退、同名同日与跨方面/类别序号、材料编号、多编号及原文不变。
- 对比开工快照，本轮只改上述三个生产前端文件及对应三个测试文件，再追加本报告。Claude 已完成的五处修正及其原测试断言保留；tsconfig.json 和 node_modules 软链接未改。

### 下载文本检查

`BridgeWorkspace.tsx` 的“下载本次结果”确实直接输出已完成问题项／人工项的 item.reason 和 item.recommendation，本轮已用同一标签映射和替换函数处理这两段文字，与页面一致。未完成项原先只下载平台的未完成原因、不输出未采用原回答，本轮保持该行为；原文出处、quote、计数、整理提醒与保存结果保持原样。

### 测试结果

以下命令均在 `frontend/` 执行；初次新增测试先复现 10 条失败，接入后指定验证全部通过，没有改测试门禁或沿用上一轮运行结果。

| 命令 | 本轮最终结果 | 日志 |
| --- | --- | --- |
| `node --import tsx --test src/components/skill-run/packet-result-model.test.ts src/components/skill-run/PacketCheckItemsReport.dom.test.tsx` | PASS，55/55（纯函数 22、DOM 33），0 跳过 | `/tmp/resultview-round2-model-dom.log` |
| `npx tsc --noEmit -p .` | PASS，exit 0，0 个错误 | `/tmp/resultview-round2-tsc.log` |
| `npm run test:b2-bridge` | PASS，103/103，0 跳过 | `/tmp/resultview-round2-b2-bridge.log` |
| `npm run test:run-ui-batch3` | PASS，52/52，0 跳过 | `/tmp/resultview-round2-run-ui-batch3.log` |
| `git diff --check`（仓库根） | PASS | 本轮执行输出 exit 0 |

只做本机离线验证，没有改后端、查改数据库、启动 next dev、部署或 commit；浏览器验收仍由 Claude 完成。没有运行真实业务检查，自动结论率不适用，模型/API 调用为 0；会话 token 精确用量当前不可读取。E0029 材料编号留待以后，本轮没有扩大范围。

回退边界：仅撤回本节列出的第二轮增量，保留第一轮和 Claude 的修改。开工文件快照在 `/tmp/resultview-round2-before/`，第二轮前端增量 diff 在 `/tmp/resultview-round2.patch`；回退前须先核对后续修改，不得整文件覆盖用户的新改动。

DEV_READY：记录编号的详情与下载显示替换已完成，指定两文件测试、类型检查、test:b2-bridge 与 test:run-ui-batch3 全部通过；保存原文和出处不变，未部署、未 commit。
