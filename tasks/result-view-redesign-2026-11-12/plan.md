# 单份检查结果页改版 · 开发计划

> 执行方：gpt-6.1-sol xhigh 执行会话（R23）。逐个任务做，每个任务的测试过了再做下一个。工作区里不能 commit，由主会话 Claude 审核后用 safe_merge 提交。

**目标**：按设计文档重做 packet 检查结果的展示（概览＋构成条、说明行、左侧分组列表、右侧单条详情），并给批量抽屉加上一份／下一份。

**做法**：先写一个不依赖界面的纯函数，把报告整理成“计数＋分组＋合并行”；界面只负责渲染这个结果。出处链接逻辑从 `ReportSources` 里抽成共用函数。不改后端。

**技术栈**：Next.js 14 / React 18 / TypeScript；测试用 `node --import tsx --test`，配 jsdom 与 @testing-library（沿用现有 `*.dom.test.tsx` 写法）。

**设计文档**：`tasks/result-view-redesign-2026-11-12/design.md`（本计划据此写，两份一起读；有冲突以设计文档为准，并在报告里写明）。原型：同目录 `prototype.html`，只参考结构，文字是示意。

## 全局约束

- 界面文案不出现技术词、内部字段名、业务词（不写“药品”“药师”“用药”），只用“记录”“名称”“方面”等中性词；业务词只能来自数据（对象名、方面名、作者结论词）。
- 正常（no_concern）与不涉及（not_applicable）只计数，不逐条列出；未完成必须写明，且不算正常。
- 结论用词：`packetAuthorWord` 唯一确定作者词时用作者词，否则用平台词；平台词改为 `{no_concern:'未见问题', issue:'有问题', manual_required:'需人工核对', not_checked:'未完成', not_applicable:'不涉及'}`。
- 记录日期只从 `coverage_snapshot.objects[].members[].sources[].source_date` 取（同一对象取最早），不用 basis 的 `source_date`。
- 只做桌面宽度；不出现横向滚动。
- 颜色沿用现 `packetReportStyles`：文字 #0F1C2E、次要 #5A6B82、边框 #D3E0EE、浅底 #F4F8FE、主色 #1B5FE0、有问题 #B91C1C、待人工／未完成 #B45309；构成条段色：有问题 #DC2626、待人工 #F59E0B、未完成为灰色斜纹、未见问题 #8CC8A3、不涉及 #CBD5E1。
- 键盘 ↑↓ 只在焦点位于报告组件内时生效。
- 不打印密钥；不连两台测试机。

## 重点检查项（设计里没写，但最容易出问题）

1. `object_name` 为空：分组名显示“未命名记录”，不能崩，也不能把多个空名称对象拆成很多组。→ 任务 1 测试 `groups unnamed objects under one fallback name`
2. 结果在运行中刷新（`inProgress`、轮询换了新 report 对象）：选中行按行键保持，不能每次刷新都跳回第一行。→ 任务 2 测试 `keeps the selected row across a report refresh`
3. 超长无空格文本（理由、引文）：右栏自动换行，不撑出横向滚动。→ 任务 2 样式加 `overflow-wrap:anywhere`，浏览器走查时检查
4. 作者词有多个对应（`packetAuthorWord` 返回 `corresponding` 非空）：详情里保留现有小字“作者对应词：…；本次未选明具体用词”。→ 任务 2 测试 `shows corresponding author words when the label is ambiguous`
5. 批量抽屉打开时列表刷新（关闭后 `load()`、轮询）：按 `item_index` 找回当前行；找不到时保持打开内容、上一份／下一份置灰。→ 任务 3 测试 `keeps the open row after the table reloads`

---

### 任务 1：结果整理纯函数

**文件**
- 新建：`frontend/src/components/skill-run/packet-result-model.ts`
- 修改：`frontend/src/components/skill-run/packet-result-presentation.ts`（只改 `packetLabels` 的值）
- 修改：`frontend/src/components/skill-run/CheckItemsReport.tsx`（`CheckItemsReportValue.coverage_snapshot` 补 `objects?: {object_id:string; name?:string; members?:{sources?:{source_date?:string|null}[]}[]}[]`）
- 测试：`frontend/src/components/skill-run/packet-result-model.test.ts`

**接口**
- 使用：`packetCategory`、`packetAuthorWord`、`usesGeneralPolicy`（现有）
- 产出（后续任务依赖，名称和类型不得改）：

      export type PendingCategory = 'issue' | 'manual_required' | 'not_checked';
      export type PacketRecord = { item: CheckItem; date: string | null; tabLabel: string };
      export type PacketRow = { key: string; checkId: string; checkLabel: string; category: PendingCategory; word: string; corresponding: string[]; records: PacketRecord[] };
      export type PacketGroup = { key: string; name: string; objectCount: number; dateRange: string | null; rows: PacketRow[]; restCount: number };
      export type PacketResultModel = {
        counts: Record<PacketCategory, number>;   // not_checked 用 completion.uncompleted_pairs ?? 实数
        total: number; pending: number;           // pending = issue + manual_required
        objectCount: number; checkCount: number;  // 同现在：coverage_snapshot.object_ids/check_ids，取不到从 items 去重
        groups: PacketGroup[];
      };
      export function buildPacketResultModel(report: CheckItemsReportValue): PacketResultModel;
      export function objectDates(report: CheckItemsReportValue): Map<string, string>;   // object_id → 最早的 YYYY-MM-DD
      export function evidenceWarningText(code: string): string | null;                  // null = 不显示
      export function filterRows(model: PacketResultModel, category: PendingCategory | null): PacketGroup[];

规则（设计文档 §4.4、§4.5、§6）：
- 分组键 `object_name`（空则“未命名记录”）；合并键 `object_name + check_id + 类别`；`row.key = groupKey + '|' + checkId + '|' + category`。
- 组排序：含有问题 → 含待人工 → 含未完成；同级按对象在 items 中首次出现的顺序。组内行：有问题 → 待人工 → 未完成；同类按 `coverage_snapshot.check_ids` 顺序（缺失时按 items 顺序）。
- `restCount` = 组内 no_concern + not_applicable 项数。
- `dateRange`：组内记录日期去重排序后，1 个写 `MM-DD`，多个写 `MM-DD 至 MM-DD`，没有写 null。
- `tabLabel`：有日期用 `MM-DD`，同一合并行内同日期第 2 次起加 `（2）`、`（3）`；没有日期用 `记录 1…N`。
- `evidenceWarningText`：按设计文档 §6 的表格逐字实现；`basis_extra_fields_ignored`、`packet_duplicate_json_key_ignored` 返回 null；未知 code 返回“有些内容需要结合原文核对。”

- [ ] **步骤 1：写失败的测试**（用最小手工构造的 report，不读库）

      test('merges same-name same-check same-category items into one row')        // 4 个同名对象 × 适应证 issue → 1 行，records.length===4
      test('splits same check with different categories into separate rows')
      test('orders groups issue-first and rows by category then check order')
      test('restCount counts only no_concern and not_applicable')
      test('dates come from coverage_snapshot.objects and ignore basis source_date')
      test('tab labels add a sequence number for repeated dates')                  // ['05-21','05-21（2）']
      test('dateRange is single, range, or null')
      test('groups unnamed objects under one fallback name')
      test('counts sum to total and not_checked uses uncompleted_pairs')
      test('evidenceWarningText hides parse-tolerance codes and falls back for unknown codes')
      test('filterRows keeps only the chosen category and drops empty groups')
      test('packetLabels uses the new platform words')                            // not_applicable==='不涉及'

- [ ] **步骤 2：运行，确认失败**
  `cd frontend && node --import tsx --test src/components/skill-run/packet-result-model.test.ts` → 因模块不存在而失败
- [ ] **步骤 3：实现** `packet-result-model.ts`，并改 `packetLabels`、补类型
- [ ] **步骤 4：运行，确认通过**（同上命令，全部 pass）；再跑 `npx tsc --noEmit -p .`，应无新增错误

### 任务 2：报告界面重做

**文件**
- 重写：`frontend/src/components/skill-run/PacketCheckItemsReport.tsx`（保留导出名 `PacketCheckItemsReport` 和 props `{report, inProgress}`）
- 新建：`frontend/src/components/skill-run/packet-result/Overview.tsx`、`NotesLine.tsx`、`PendingList.tsx`、`ItemDetail.tsx`（拆法可微调，但每个文件只管一块）
- 修改：`frontend/src/components/skill-run/ReportSources.tsx`：把链接生成抽成 `export function originalSourceLinks(source: OriginalSource, encounterRef: {encounter_id:string; version_id:string}): {url: string; label: string}[]`；`ReportSources` 改为调用它，外观和行为不变
- 测试：改写 `frontend/src/components/skill-run/PacketCheckItemsReport.dom.test.tsx`；`ReportSources.dom.test.tsx` 必须原样通过

**接口**
- 使用：任务 1 的全部产出；`unfinishedExplanation`、`packetNotices`、`usesGeneralPolicy`、`citationLocationLabel`、`MarkedText`、`originalSourceLinks`
- 产出：无新的对外接口

界面按设计文档 §4.2–§4.7 和 §6 实现。要点：
- 概览四种状态（有待处理／只有未完成／全部无需处理／试跑中）；构成条与图例可点三类，点击切换 `filterRows`；不可点的两类有悬停提示“只计数量”。
- 说明行：通用标准、参考资料（含“没看完、相关判断未完成”的琥珀色常显句）、整理提醒、“结果需人工复核”；“更多说明”面板沿用现有背景记录两张表和整理提醒文案。
- 左栏：组头（名称、R 条记录、日期范围），行（色点、方面名、记录数或日期、作者词标签），组末“其余 m 项无需处理”，筛选时顶部“只看：X ×”。
- 右栏：小字名称（加日期）→ 方面名＋标签 → 合并行切换 → 本条引用的记录原文（缺失时琥珀色提示）→ 为什么… → 建议（空则不显示）→ 依据原文（role 映射与说明文字沿用现弹窗；只有“其他记录”给“打开原文”，用 `originalSourceLinks`；未核对引文不高亮并注明；带 ref 的出处提示挂在对应卡下）→ 判断标准小字 → 上一条／下一条。
- 未完成行：灰底说明块（`unfinishedExplanation` 的标题、原因、下一步；“这不是需人工的判断结论，也不计为正常”；可展开“原回答（未采用）”）。
- 布局：左栏约 400px 自然高度；右栏 `position:sticky; top:0`，`max-height` 为可视高度，超出时内部滚动。
- 删除（R19）：四格计数、筛选按钮组、旧卡片、每条通用判断黄条、“部分说明还需结合原文核对”折叠、“查看原文出处”弹窗、通用判断与整理提醒两个折叠框，以及对应的旧样式。

- [ ] **步骤 1：改写 DOM 测试**。现有测试里的每个事实都要保留对应断言（计数、通用判断提醒、整理提醒与去重计数、未完成原因与原回答、引文未核对、背景记录参考／没用上／没看完、零项、全部按范围排除）。新增：

      test('headline counts pending as issue plus manual and shows the composition')      // “需要处理 8 项”；条上“需要处理 8”“无需处理 8”
      test('unfinished-only report is amber and never shows the all-clear headline')
      test('all-clear report shows the empty state with counts and no list')       // “这份记录没有需要处理的项目”“未见问题 1 · 不涉及 3”
      test('clicking a bar segment filters the list and the chip clears it')
      test('merged row shows record count and switches records in the detail')
      test('detail shows the item\'s own object quote or the missing-quote warning')
      test('empty recommendation renders no suggestion block')
      test('only other-record sources get an open-original link')
      test('arrow keys move selection only when focus is inside the report')
      test('keeps the selected row across a report refresh')
      test('shows corresponding author words when the label is ambiguous')
      test('no internal words appear')   // 渲染文本不含：rs_、object_id、check_id、按范围无需检查、未定院内口径

- [ ] **步骤 2：运行，确认失败**
  `cd frontend && node --import tsx --test src/components/skill-run/PacketCheckItemsReport.dom.test.tsx`
- [ ] **步骤 3：实现**上述文件
- [ ] **步骤 4：运行，确认通过**：上面这条命令；`node --import tsx src/components/skill-run/ReportSources.dom.test.tsx`；`npm run test:b2-bridge`（BridgeWorkspace 的断言在任务 4 改，这一步只允许那几条下载文本断言失败，并在报告里列出）

### 任务 3：批量抽屉头部

**文件**
- 修改：`frontend/src/components/result-view/BatchResultTable.tsx`（`Sheet` 部分）
- 测试：`frontend/src/components/result-view/BatchResultTable.dom.test.tsx`

**接口**
- 使用：现有 `data.rows`、`offset`、`data.filtered`、`row.item_index`、`row.child_run_id`、`row.display`
- 产出：无

按设计文档 §4.1：标题＋结论标签；`‹ 上一份`、`第 i / N 份`（i = offset + 本页序号 + 1，N = data.filtered）、`下一份 ›`；在本页边界置灰；`在新页面打开` 图标链接 `/skill-runs/{child_run_id}`（没有 child_run_id 时不显示）；删除 `SheetDescription` 结论重复和“打开结果页”文字链接。打开中的行按 `item_index` 跟踪，列表刷新后重新定位。对所有批量抽屉生效（含 `UserTableReviewSummary` 用到的表格批量）。

- [ ] **步骤 1：写失败的测试**

      test('drawer header shows position and moves to the next and previous row')
      test('prev is disabled on the first row and next on the last row of the page')
      test('open-in-new-page links to the child run')
      test('keeps the open row after the table reloads')
      test('drawer no longer repeats the verdict under the title')

- [ ] **步骤 2：运行，确认失败**：`cd frontend && node --import tsx --test src/components/result-view/BatchResultTable.dom.test.tsx`
- [ ] **步骤 3：实现**
- [ ] **步骤 4：运行，确认通过**：上面命令；`node --import tsx src/components/skill-run/UserTableReviewSummary.dom.test.tsx`（用 `tsx` 或 `node --import tsx`，与 package.json 里 test:table-review 的写法一致）

### 任务 4：创建页下载文本用词统一

**文件**
- 修改：`frontend/src/components/skill-studio/authoring-v3/BridgeWorkspace.tsx:203-213`（`download` 里拼文本的部分）
- 测试：`frontend/src/components/skill-studio/authoring-v3/BridgeWorkspace.dom.test.tsx`

改动：标签随 `packetLabels` 新值；把写死的“使用通用判断（未定院内口径）”“通用判断（未定院内口径）”换成“按通用标准判断（未设定本院标准）”。其余下载内容（分母、未完成原因、整理提醒、“不代表原文没有相关记载”）不变。

- [ ] **步骤 1：改测试断言**（`result download retains denominator…` 那条里的 `'有 1 项使用通用判断（未定院内口径）'` 改为新说法），确认失败
- [ ] **步骤 2：实现**
- [ ] **步骤 3：运行，确认通过**：`cd frontend && npm run test:b2-bridge`

### 任务 5：整体验证与报告

- [ ] `cd frontend && npx tsc --noEmit -p .`，无新增错误（先在 main 基线跑一次记下已有错误数，对比）
- [ ] `npm run test:b2-bridge`、`npm run test:run-ui-batch3`、`npm run test:retire2a`、`npm run test:patient-records`，全部通过；`npm run test:table-review` 中与 BatchResultTable 相关的通过
- [ ] 仓库根 `scripts/dev/test-affected.sh origin/main`，记录结果；失败项逐条说明是否与本次相关
- [ ] 搜索确认旧东西已删：`grep -rn "b2-counts\|b2-filters\|b2-result-item\|b2-general\|查看原文出处\|未定院内口径" frontend/src` 只剩表格类 `CheckItemsReport`／`UnfinishedCheckItems` 仍在用的部分，逐条解释
- [ ] 写报告 `tasks/result-view-redesign-2026-11-12/REPORT-dev.md`：改了哪些文件（diff 摘要）、每个任务的测试结果行、tsc 前后对比、test-affected 结果、下载文本前后差异、与设计文档不一致之处及理由、没做的（Later）
- [ ] 报告最后一行 verdict：`DEV_READY` 或 `NOT_READY`（写明原因）

浏览器走查由主会话 Claude 做（执行会话开不了浏览器），清单见设计文档 §8.3。
