# 病历质控0519 OCR 与文书识别修复计划

日期：2026-06-02
状态：Draft v4.1；已修正 D0 输入依赖标注，未进入实现
范围：`chart_qc_0519` / `病历质控0519` 在真实扫描病历中的 OCR、文书识别、证据选择与硬规则执行可靠性修复

## 0. 一句话结论

本计划不再按原 v1 的 6 个完整 Phase 铺开。当前最小正确路径是：

1. 固化真实病例诊断包和回归 manifest。
2. 修正文书分类：重点解决入院记录续页被正文“穿刺”关键词截断。
3. 修正少量已确认的规则绑定编译映射：尤其 `2.6.1`。
4. 增加截窗策略分型：存在性/段落类 checkpoint 取完整相关 section，不走泛关键词 3×520 窗口。
5. 先从 `parsed_pages[0]` 抽病案首页字段，验证是否足够，再决定是否需要局部 OCR/VLM。
6. 对硬规则是否回到 Python 确定性计算，先补收窄结构化时间抽取，再与 `65b48163` 的 LLM 路由决策对账。
7. 最后补 extraction gap 三态和 cache 版本串 bump。

## 1. 背景

在本地页面 `/skills/64318bb8-a7e6-4caf-ac65-92c92d441952/case` 对原始病历 PDF
`<local_real_case_pdf>` 的运行结果中，发现多项明确错判。

本次核对确认：

- 运行使用的 PDF 与用户提供原始 PDF 的 SHA256 一致。
- 最新运行使用 `0519-package-rules-20260602091456`。
- 规则表中检查规则为空的默认 PASS 项已经生效，例如 `1.6.1`。
- 主要假阳性来自 OCR/章节文本丢失、文书续页切错、证据片段选择错误，以及需要计算的规则没有可靠结构化输入。

代表性错判：

- `1.1.1` / `1.1.2`：入院记录续页含既往史、个人史、家族史、体格检查，但被切成 `有创诊疗操作记录`，后续漏看。
- `1.3.3`：首次病程记录原文有“鉴别诊断：病理诊断明确，无需鉴别”，但证据片段没截到该段。
- `1.10.2`：急会诊申请时间与到达时间均符合 10 分钟内要求，但没有做成对时间计算。
- `2.2.3`：上级医师查房记录有分析和诊疗计划，但需要定位“首次病程后第一次上级医师查房”。
- `2.6.1`：死亡病例讨论同日完成，但规则 `check_field` 写成“病程记录”，语义上应取死亡记录和死亡病例讨论记录。
- `3.3.1`：原始首页第一页有入院时间、出院时间、实际住院天数，但病案首页 section text 丢了首页上方字段。
- `3.2.2`：规则要求相似度 >=95% 才报复制粘贴；当前没有相似度计算结果，不能把“未证明通过”当成复制粘贴缺陷。

## 2. 评审修正后的代码事实

### 2.1 文书分类确有正文关键词误触发风险

`backend/app/services/document_section_service.py::scan_all_section_titles(...)` 对 section schema 的 keyword 使用 `finditer` 扫全文。该流程不天然区分“标题行”和“正文引用”。

`有创诊疗操作记录` 的 section preset 包含“胸腔穿刺”等关键词。入院记录现病史中出现这些词时，可能在正文中段生成假标题，把入院记录截断。

已有 LLM classifier 有“正文引用不算标题”的保护，但评审流默认 `classifier="regex"`，没有启用该路径。

### 2.2 已有的续页修复只覆盖病程类

当前 `document_section_service.py` 已有：

- `_SECTION_SPLITTER_ALGORITHM_VERSION = "section_splitter_v2_progress_page_continuation"`
- `_filter_page_continuation_titles(...)`
- `_CONTINUABLE_PROGRESS_ROLES`

这些来自同日 commit `987ccbf4`，但它主要处理“病程记录”续页和相关 progress roles，不覆盖本案关键的“入院记录续页被穿刺正文截断”。

因此本计划不新建一套通用续页系统，优先补“正文中段关键词不应成为标题”和“入院记录续页不被有创操作关键词截断”。

### 2.3 0519 公开 insufficient 转 issue 已存在

同日 commit `987ccbf4` 已新增 `backend/app/services/chart_qc_0519_result_policy.py`，将 0519 的公开 `insufficient` / `insufficient_info` 转为 `issue`。

本计划不重复实现这件事。新增工作仅是内部三态分层：

- 真实病历缺陷：`issue`
- 规则符合：`pass`
- 系统抽取/文书覆盖不足：`extraction_gap`

公开输出可以继续不展示 `insufficient_info`，但不能把 extraction gap 写成病历事实缺陷。

### 2.4 cache 机制已存在，但需精确描述

`case_document_sections` 主键是 `(case_id, section_schema_hash)`，`case_version` 不是主键，而是缓存读取时参与匹配/覆盖。

`compute_section_schema_hash(...)` 已将 `_SECTION_SPLITTER_ALGORITHM_VERSION`、`section_schema`、`facts_contract` 纳入 hash。

因此本计划不新建 cache key 机制。修改文书识别算法时，应 bump `_SECTION_SPLITTER_ALGORITHM_VERSION`。另需注意：当前 `classifier` 参数未进入 hash，同一 case 在 regex/llm classifier 间切换可能复用缓存。

### 2.5 Phase 4 必须对账 `65b48163`

同日 commit `65b48163 fix: route formal qc semantic checks to llm` 主动把相似度、时限、病程间隔等形式质控语义检查路由到 LLM，并移除了部分早前确定性直出分支。

因此，原 v1 计划中“时间差、间隔、相似度必须计算”的 Phase 4 不是空白补齐，而是在方向上部分反转 `65b48163`。执行前必须先回答：

- 当时为什么改成 LLM。
- 是否因为上一版关键词硬编码误报太多。
- 哪些规则应保留 LLM 语义判断。
- 哪些规则应在字段抽干净后回到 Python 计算。

本计划的倾向是：不是回到关键词硬编码，也不是继续让 LLM 猜表格；而是先抽结构化字段，再用 Python 做确定性计算。

### 2.6 checkpoint 截窗策略是独立根因

`checkpoint_evidence_selector.py` 当前对 content/core checkpoint 使用关键词窗口：

- 每个 checkpoint 最多 3 个 snippets。
- 每个窗口默认约 520 字符。
- 只要命中关键词，就不会 fallback 到完整 section。

这会造成“命中了错误位置，因此不回退”的问题。

已确认例子：

- `1.3.3` 绑定的文书是对的：`initial_progress_note` / `daily_progress_note`。但 selector 关键词是“诊断、病程、首次病程记录、检查、检查规则”等泛词，没有“鉴别诊断”。它先命中初步诊断/诊断依据，3 个窗口被吃掉，漏掉后面的“鉴别诊断：病理诊断明确，无需鉴别”。
- `2.6.1` 的 unit 层 selectors 已包含 `death_note` + `death_discussion_note`，但 checkpoint 层 `inspection_scope` / `evidence_selectors` 仍因 `check_field="病程记录"` 只选 `daily_progress_note`。即使修正绑定，如果仍走 3×520 截窗，也可能漏掉死亡讨论结论和时间。
- `1.1.1` / `1.1.2` 在入院记录续页修好后，也不应只凭泛关键词短窗口判断完整性，至少要对完整入院记录做覆盖。

因此本计划新增 B'：不是恢复 v1 的统一 override 引擎，而是给存在性/段落类 checkpoint 一个小范围证据模式：取完整相关 section，或禁用短窗口。

## 3. 目标

1. 先解决“系统有没有看到正确文书和字段”，再讨论质控判断。
2. 对本次真实病例的明确错判建立可复现回归。
3. 只修当前已确认的根因，不盲目扩大到全量文书识别平台重构。
4. 对字段、时间、相似度类规则，形成“结构化抽取 -> Python 计算 -> 可解释输出”的方向；时间类规则先补抽取器，再完成 `65b48163` 对账。
5. 输出上区分病历缺陷和系统抽取缺口。

## 4. 非目标

- 不重新设计整个 Chart-QC 规则编译器。
- 不改 0519 Excel 规则语义。
- 不新增大规模 section metadata 子系统作为本次关键路径。
- 不无条件推广“无新标题页面继承上一文书类型”。
- 不默认引入首页局部 OCR/VLM 兜底；先验证 `parsed_pages` 是否足够。
- 不把 Phase 3 设计成统一证据源 override 引擎。
- 不让存在性/段落类 checkpoint 继续依赖泛关键词短窗口。
- 不把 `b2f423c7` 处方点评 PPI duration commit 计入病历质控时限决策背景。

## 5. 最小正确路径

### Phase 0：真实病例诊断包与回归 manifest

目标：先固定问题，不靠手工截图和口头记忆推进。

任务：

1. 为 run `a41790ff-5da4-4bbb-99ed-49adbe799001` 生成诊断包：
   - 原始 PDF SHA256。
   - 运行版本 label。
   - `section_files` 摘要。
   - 每个错判 checkpoint 的 selected section ids。
   - 当前结果 status/source/raw/rationale。
   - 关键原文证据摘录。
2. 建立 regression manifest：
   - `1.1.1` / `1.1.2`：不应因入院记录续页漏取而报缺既往史/体格检查。
   - `1.3.3`：应识别“鉴别诊断：病理诊断明确，无需鉴别”。
   - `1.10.2`：两次急会诊均应计算为小于 10 分钟。
   - `2.2.3`：应取到首次病程后首次上级医师查房记录。
   - `2.6.1`：应取到死亡记录和死亡病例讨论记录。
   - `3.3.1`：应抽到首页入院时间、出院时间、实际住院天数。
   - `3.2.2`：未算出相似度 >=95% 前不得报复制粘贴。
3. 记录当前 `case_document_sections` 缓存行：
   - 主键 `(case_id, section_schema_hash)`。
   - `case_version`。
   - `section_status`。
   - `source_run_id`。

验收：

- 有一份可复现 JSON/MD 诊断包。
- 后续每个修复都能用同一病例复跑。

### A：收窄版文书分类修复

目标：解决本案核心 bug：入院记录正文中“穿刺”触发有创操作假标题。

任务：

1. 增强正则标题识别的“标题行”约束：
   - 对“有创诊疗操作记录”这类 section，正文中段单独出现“胸腔穿刺/穿刺”等词不得成为标题。
   - 复用或扩展 `_is_page_start_title_line` 一类页首/行首约束；当前扁平 OCR 文本没有可靠“居中”信息，不把居中作为实现条件。
2. 保留已有病程续页逻辑，不把“无新标题继承上一文书类型”推广到全部文书。
3. 对入院记录增加针对性保护：
   - 入院记录内的现病史/既往史/个人史/家族史/体格检查/辅助检查连续段，不应被有创操作关键词截断。
4. bump `_SECTION_SPLITTER_ALGORITHM_VERSION`，避免复用旧 section cache。

验收：

- 本病例入院记录续页不再被识别为 `有创诊疗操作记录`。
- `1.1.1` / `1.1.2` 能看到既往史、个人史、家族史、体格检查。
- 不引入全局无条件续页继承。

### B：小范围规则绑定编译修正

目标：只修已确认的绑定 bug，不新增统一 override 机制。

任务：

1. 修 `2.6.1`：
   - 当前规则 `check_field="病程记录"` 与语义不一致。
   - 应绑定已有 section roles：`death_note` + `death_discussion_note`。
   - 稳定落点不是手改生成物 `rules_0519.json`，而是修改 `scripts/build_chart_qc_0519_package.py` 的编译映射或增加 `2.6` 组级特例，然后重编译 package。
   - Excel 原始“检查字段=病程记录”不改；该特例是对 0519 规则组语义的编译期修正。
2. 修 `2.2.3` 的子选择：
   - 不是泛泛找病程记录。
   - 应定位“首次病程记录之后第一次上级医师查房记录”。
3. 不为 1.1、1.10、3.2、3.3 另建强制映射引擎：
   - `1.1` 根因是分类错。
   - `1.10` 根因是成对时间计算。
   - `3.2.2` 根因是缺相似度计算。
   - `3.3.1` 根因是首页字段抽取。

验收：

- `2.6.1` 的取证包含死亡记录和死亡病例讨论记录。
- `2.2.3` 的取证包含首次病程后第一次上级医师查房记录。
- 明确记录 `2.6.1` 是编译映射特例，不是手改生成物。

注意：

- B 只解决“选哪些文书角色”的问题，不解决“选中文书后只截 3 个短窗口”的问题。
- `2.6.1` 必须配合 B'，否则仍可能拿不到死亡讨论结论和时间。

### B'：截窗策略分型

目标：让存在性/段落类 checkpoint 取完整相关 section，不再被泛关键词窗口截偏。

任务：

1. 为 checkpoint evidence selector 增加小范围证据模式，例如：
   - `full_relevant_sections`
   - 或 `disable_checkpoint_snippets`
   - 或在编译出的 `evidence_selectors` 中标记 `type="full_section"`。
2. 首批只覆盖存在性/段落类 checkpoint：
   - `1.1.1`：入院记录完整性。
   - `1.1.2`：入院记录体格检查完整性。
   - `1.3.3`：首次病程记录中有鉴别诊断。
   - `2.6.1`：有死亡病例讨论结论记录，并需时间。
3. 对这些 checkpoint：
   - 按 section roles 取完整相关 section。
   - 若 section 过长，可按文书实例截断，但不能只按泛关键词窗口截断。
   - 输出 trace 标明使用了完整 section 模式。
4. 清理机械分词造成的低质量关键词：
   - `检查规则`、`检查字段`、`规则` 等 schema/列名不应进入临床 evidence keywords。
   - 这不是本轮主修项，但 B' 的测试应暴露这类关键词污染。
5. 不新增全局 override 引擎。
   - 这是 selector 模式分型，不是 checkpoint 到文书的另一套大映射系统。

验收：

- `1.3.3` 的 LLM 输入或确定性检查能看到“鉴别诊断：病理诊断明确，无需鉴别”。
- `2.6.1` 在 B 修正角色后，输入能同时看到死亡记录与死亡病例讨论记录全文或足够完整的实例内容。
- `1.1.1` / `1.1.2` 在入院记录续页修正后，不因短窗口漏项。
- selector trace 能区分 `keyword_window` 与 `full_relevant_sections`。

### C：病案首页字段抽取，先不用 VLM

目标：先验证 `parsed_pages[0]` 能否解决 3.3.1，避免一上来新增 OCR/VLM 成本。

任务：

1. 从 `parsed_pages[0]` 或首页对应 page text 抽：
   - `admission_time`
   - `discharge_time`
   - `actual_stay_days`
   - `primary_diagnosis`
2. 若 `section_files` 的病案首页 text 缺字段，但 page text 有字段，以 page text 字段为准。
3. 字段输出带证据：
   - page number。
   - quote。
   - extraction_source：`section_text` / `page_text`。
4. 只有在确认 page text 也没有这些字段时，才单独评估局部 OCR/VLM 兜底，不并入第一轮实现。

验收：

- 本病例 `3.3.1` 抽到：
  - 入院时间 `2024-09-05 16:21`
  - 出院时间 `2024-09-18 06:30`
  - 实际住院 `13` 天
  - 主要诊断 `肺恶性肿瘤`
- 不再输出“首页缺入院时间、出院时间、住院天数”。

### D：硬规则时间抽取、决策门与最小实现

目标：不盲目推翻 `65b48163`，先补足结构化时间抽取，再对账选择哪些规则回到 Python 计算。

前置决策：

1. 复盘 `efb4514c` 到 `65b48163` 的变化：
   - 哪些确定性分支被删或绕开。
   - 当时误报的根因是关键词硬编码、字段抽取不干净，还是计算逻辑本身不成立。
2. 按规则类型分流：
   - 有结构化字段且可算：Python 计算。
   - 需要语义评价：LLM，但必须喂对文书。
   - 字段抽取不足：`extraction_gap`，不输出病历缺陷。
3. 明确 D 的 owner：
   - D 不是“有文本就减法”。
   - D 必须先产出结构化时间字段；抽取缺失时进入 `extraction_gap` 或暂留 LLM，不把缺字段写成病历缺陷。

D0 收窄结构化时间抽取：

1. `1.10.2` 会诊时间抽取器：
   - 输入：来自 `section_files` 的完整 `consultation_note` 文书实例；依赖 A 的文书分类/切分正确，不依赖 B'。
   - 抽取每次会诊的 `consultation_type`、`request_time`、`arrival_time`、`record_time`。
   - 支持同一会诊被拆成申请段和意见段的情况，按相邻 section、页码、会诊科室、申请/到达时间邻近性进行配对。
   - 每个字段必须带 evidence：section id、page、quote、extraction_source。
   - 急会诊缺 `request_time` 或 `arrival_time` 时，不直接 issue，进入 `extraction_gap`。
   - 普通会诊缺 `request_time` 或 `record_time` 时，不直接 issue，进入 `extraction_gap`。
2. `2.6.1` 死亡/讨论时间抽取器：
   - 输入：来自 `section_files` 的 `death_note` 和 `death_discussion_note` 文书实例；依赖 A 的文书分类/切分正确，并配合 B 的 `2.6.1` 角色识别特例，不依赖 B'。
   - 从死亡记录抽 `death_time`。
   - 从死亡病例讨论记录抽 `discussion_time`。
   - 每个字段必须带 evidence：section id、page、quote、extraction_source。
   - 任一核心时间缺失时进入 `extraction_gap`，不输出“未完成讨论”。
3. 计算部分可复用现有 `timeline_delta` 思路：
   - 结构化时间字段抽到后，再做 parse、delta、阈值判断。
   - parse 失败视为 extraction gap，不视为病历缺陷，除非原文明确字段为空或占位。

第一批可计算规则建议：

| checkpoint | 计算输入 | 输出 |
|---|---|---|
| `1.10.2` | D0 抽出的会诊类型、申请时间、到达时间、记录时间 | 每次会诊分钟差，全部符合才 pass；字段缺失则 extraction_gap |
| `2.6.1` | D0 抽出的死亡时间、死亡病例讨论时间 | 时间差 <= 7 天；字段缺失则 extraction_gap |
| `3.2.2` | 全部病程记录正文 | 相似度 >=95% 才 issue |

暂缓：

- `3.2.1` 病程间隔：需先抽病危/病重/稳定状态，否则只做“三天间隔”会误报。
- `2.2.3` 诊疗计划/嘱托：时间定位可计算，内容充分性可保留 LLM 语义判断。
- `3.3.1` 字段存在：属于 C 的首页字段抽取产出，不在 D 表中重复列为硬规则计算。

验收：

- 对每条回到 Python 的规则，输出具体计算值，而不是“未找到支持通过依据”。
- `1.10.2` / `2.6.1` 在计算前必须能展示抽取到的时间字段和证据。
- 时间字段抽不到时输出 `extraction_gap` 诊断，不输出病历缺陷。
- 明确记录哪些 checkpoint 仍走 LLM，以及为什么。

### E：extraction_gap 与缓存收尾

目标：把系统漏看和病历缺陷分开，同时保证新逻辑真的生效。

任务：

1. 增加内部状态或 metadata：
   - `extraction_gap_reason`
   - `expected_sources`
   - `actual_sources`
   - `field_extraction_source`
2. 公开结果策略：
   - 真实缺陷继续 `issue`。
   - extraction gap 不写成“病历缺少 X”。
   - 兼容现有 UI/API 的 `status` 枚举，新增诊断字段放 metadata。
3. bump `_SECTION_SPLITTER_ALGORITHM_VERSION`。
4. 提供指定 case 的 section cache 清理方式，或确保新 hash 自动避开旧缓存。
5. 重建并发布 0519 package 到目标 DB。

验收：

- 同一 PDF 复跑后不复用旧坏 section cache。
- UI/API 能解释“病历缺陷”和“抽取缺口”的区别。

## 6. 测试计划

### 6.1 单元测试

新增或调整：

- 正文中段“胸腔穿刺”不触发 `有创诊疗操作记录` 标题。
- 入院记录续页不被有创操作关键词截断。
- `2.6.1` 绑定 `death_note` + `death_discussion_note`。
- `2.2.3` 定位首次病程后首次上级医师查房。
- 存在性/段落类 checkpoint 使用完整相关 section，不被 3×520 关键词窗口截偏。
- `1.3.3` 输入包含“鉴别诊断”段。
- `1.10.2` 会诊时间抽取器能抽多实例申请/到达/记录时间，并能处理申请段与意见段拆分。
- `2.6.1` 死亡/讨论时间抽取器能抽死亡时间和讨论时间。
- 首页字段从 `parsed_pages[0]` 抽取。
- 会诊时限成对时间计算。
- 死亡病例讨论时限计算。
- 病程记录相似度计算。
- extraction gap 不被公开文案写成病历事实缺陷。

### 6.2 真实病例回归

至少包含本次 PDF：

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/chart_qc_flow_validation.py \
  --execute \
  --case-input-file <local_real_case_pdf> \
  --upload-filename chart-qc-0519-ocr-regression.pdf
```

需记录：

- run id。
- package version label。
- section splitter version。
- `1.1.1` / `1.1.2` / `1.3.3` / `1.10.2` / `2.2.3` / `2.6.1` / `3.3.1` / `3.2.2` 的结果与证据。

### 6.3 交叉烟测

因为 section scanner 是共享能力，至少验证：

- `chart_qc_0519` 真实 PDF。
- 一个其他 chart_qc 技能。
- 一个非 chart_qc 病例技能。

## 7. 风险与回滚

风险：

- Phase A 修改共享 scanner，是本计划爆炸半径最高的改动；标题行约束过紧可能漏掉真实无格式标题。
- 入院记录保护规则过宽，可能抑制真实有创操作记录标题。
- B' 若完整 section 过长，可能增加 prompt 成本；需要按文书实例和 checkpoint 类型限界，而不是全病历放开。
- D0 时间抽取器若正则过宽，可能把非对应会诊时间错误配对；必须保留证据和配对 trace。
- 首页 page text 抽取仍拿不到字段，届时才需要评估局部 OCR/VLM。
- Python 计算若在字段不干净时启用，会重演 `65b48163` 前的误报。
- extraction gap metadata 可能需要 UI/API 适配。

回滚：

- section splitter 版本串可回退。
- 新字段抽取器按 0519 skill/version 启用。
- 硬规则计算逐 checkpoint 启用，必要时单点回退 LLM。
- 若发布后异常，回滚 active skill version 到上一版。

## 8. 推荐执行顺序

1. Phase 0：诊断包 + regression manifest。
2. A：正文关键词标题抑制 + 入院记录续页保护。
3. B：修 `2.6.1` 绑定和 `2.2.3` 子选择。
4. B'：存在性/段落类 checkpoint 改完整相关 section 证据模式。
5. C：从 `parsed_pages[0]` 抽首页字段。
6. D：先补 `1.10.2` / `2.6.1` 收窄时间抽取，再对账 `65b48163` 并逐项启用 Python 计算。
7. E：extraction gap metadata、cache 版本串、发布。

## 9. 完成标准

本计划完成时，至少满足：

- 本次真实 PDF 的前置材料侧错判全部消除；计算类 checkpoint 按 D 决策门结论执行，不能把抽取缺口写成病历缺陷。
- `1.1.1` / `1.1.2` 不再因入院记录续页误分类报缺体格检查。
- `1.3.3` 通过 B' 能看到“鉴别诊断：病理诊断明确，无需鉴别”。
- `2.6.1` 基于死亡记录和死亡病例讨论记录判断。
- `3.3.1` 能从首页 page text 或 section text 抽到入院时间、出院时间、实际住院天数。
- `1.10.2` 若启用计算，必须输出每次会诊的分钟差。
- `3.2.2` 只有实际相似度 >=95% 时才报复制粘贴。
- 对系统抽取失败的项，结果不再写成“病历缺少某内容”。
- 发布流程包含 package rebuild、DB publish、cache invalidation 或 section splitter version bump。
