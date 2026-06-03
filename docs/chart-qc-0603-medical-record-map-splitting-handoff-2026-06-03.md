# 病历质控0603：文书切分与病历地图问题交接说明

日期：2026-06-03

当前分支：`main`

参考 run：`47e16c78-1e79-425e-a979-870746611dd4`

对应 case：`0212ccca-a279-4216-abe2-4f3b1b163a7b`

本文目的：把 0603 当前“切文书、做病历地图、再做质控”的思路、代码路径、现状问题、已观察到的错切样例、我遇到的难点和不建议走的路，整理给其他模型/工程师一起评审。本文不是最终方案，也不是要直接照单实现。

## 一句话结论

0603 的质控 runner 现在比 0519 更诚实：无证据 issue 会降为 `review_needed`，不再硬造“不符合”。但这也暴露了上游问题：**文书地图还不够干净，根因主要在文书切分阶段仍然以“关键词出现位置”作为文书边界，尚未稳定区分“真正标题”和“正文里提到某个文书名”。**

这次 run 中，地图只切出 16 个文书块，inventory 只有 7 类 present、4 类 uncertain、19 类 absent。大量 `review_needed` 不是 LLM 单纯不会判断，而是它看到的文书盒子已经错了：病案首页吞了后面的入院/出院内容，首次病程被标成日常病程，上级医师查房被截断，授权委托书混在会诊/知情同意书里。

## 当前目标

0603 想达成的是：

1. 用 Excel 中 `CODE + 检查规则` 作为质控规则来源；`NAME` 只展示，不参与判断。
2. 运行时尽量 LLM-first，不再复用 0519 的 formal_qc、field_hints、completion_policy、insufficient-as-issue 那套复杂路径。
3. 对外状态分成 `pass / issue / na / review_needed`。
4. `issue` 必须有可落地证据；无证据或文书地图不稳时，宁可 `review_needed`。
5. 不做复杂版本控制。用户看到的结果对应当前数据库里的当前病历地图。
6. 文书切分/地图尽量先做好，LLM 只基于地图和可见原文判断规则，不靠关键词直接造结论。

## 当前运行链路

0603 在 graph 中走独立瘦链路：

```text
parse_pdf
  -> build_document_sections
  -> populate_chart_assets / build_extension_facts / derive_skill_views
  -> ensure_current_medical_record_map
  -> run_chart_qc_0603
  -> finalize
```

关键点：

- 0603 在 `derive_skill_views` 后分叉，绕开旧的 `run_reasoning_units / bind_evidence / aggregate_findings / generate_report`。
- 0603 的主结果写入 `analysis_result_json.chart_qc_0603_result`。
- 前端详情读取 0603 自己的 result payload，不依赖 legacy findings。
- `rebuild_medical_record_map=true` 时会重建当前病例地图；否则如果当前地图存在就复用。

主要代码位置：

- 文书切分共享服务：`backend/app/services/document_section_service.py`
- 0603 病历地图服务：`backend/app/services/chart_qc_0603_medical_record_map_service.py`
- 0603 runner：`backend/app/graph/nodes/chart_qc_0603.py`
- 0603 section schema：`backend/app/chart_platform/method_packages/chart_qc_0603_v1/source/section_schema.json`
- 0603 prompt：`backend/app/llm/prompts/tasks/chart_qc_0603_review.md`

## 当前文书切分逻辑

### 1. section_schema 提供关键词

0603 section schema 里定义了每类文书的 `keywords`。例如：

```json
{
  "section_type": "入院记录",
  "keywords": ["入院记录", "住院记录", "入院病历"]
}
```

当前关键配置：

- `dedupe_window_chars = 50`
- `short_section_merge_threshold_chars = 200`
- `日常病程记录` 关键词包含裸的 `病程记录`
- `首次病程记录` 关键词为 `首次病程记录 / 首次病程`

### 2. scan_all_section_titles 逐关键词全局扫描

当前切分器会对每个 keyword 做 `re.finditer(text)`，只要正文里出现关键词，就会记录成候选 title。

代码位置：`backend/app/services/document_section_service.py`

核心逻辑：

```python
for section_def in section_schema.get("sections") or []:
    for pattern_text in section_def.get("keywords") or []:
        pattern = re.compile(pattern_text)
        for match in pattern.finditer(text):
            matches.append({
                "section_type": section_def["section_type"],
                "matched_keyword": pattern_text,
                "char_pos": match.start(),
                ...
            })
```

风险：这一步不天然知道“这是标题”还是“正文中提到这个词”。

### 3. 按 char_pos 排序，近距离 dedupe

候选标题按 `char_pos` 排序。如果两个候选距离小于 `dedupe_window_chars`，后一个会被丢掉。

风险：

- 更早出现的泛词可能抢走边界。
- `病程记录` 可能抢在 `首次病程记录` 前面。
- 正文里的 `第1次入院记录` 可能早于真正的 `# 第6次 入院记录` 标题。

### 4. strict title line guard 只对少数 role 生效

代码里已有 `_is_strict_title_line_match`，会尝试过滤正文 mention，只允许像标题的短行建 section。

但它当前只对这些 role 生效：

```python
_STRICT_TITLE_LINE_ROLES = {"diagnostic_report", "invasive_procedure_note"}
```

也就是说，`入院记录 / 出院记录 / 首次病程记录 / 日常病程记录 / 会诊记录 / 知情同意书` 等 0603 核心文书并没有走严格标题行保护。

### 5. split_document_sections 按候选标题切文本

每个 title 到下一个 title 之间的文本作为一个 section。

然后小于 `short_section_merge_threshold_chars` 的 section 会合并到前一个 section。

风险：

- 如果边界候选本身错了，后面所有 section 都会连锁错。
- 短文书可能被吞到前一段。
- 重复页眉 `病程记录` 可能把一个连续文书切断。

## 当前病历地图逻辑

地图不是重新 OCR，也不是重新切分。它拿 `case_document_sections` 中的切分结果，转换成更面向质控的“文书地图”：

```text
section_files -> documents[] + document_inventory[] + possible_case_features
```

代码位置：`backend/app/services/chart_qc_0603_medical_record_map_service.py`

主要逻辑：

1. 一个切分 section 变成一个地图 doc。
2. 如果 section_type 命中某类文书，则 inventory 该文书 `present/high`。
3. 如果没切出某文书，但全文出现该文书的 aliases/锚词，则 inventory 该文书 `uncertain/low`。
4. 核心必需文书（病案首页、入院记录、出院记录）如果没识别，也没有锚词或解析告警，则可判 `absent/high`。
5. 疑似锚词只用于把“缺失”降级为 `uncertain`，不用于判定 `present`。

这套地图逻辑的原则是偏保守的：地图不稳时，不轻易报缺失 issue。

## 当前 runner 逻辑

0603 runner 一条规则一次 LLM 调用：

```python
MAX_RULES_PER_LLM_CALL = 1
MAX_CONTEXT_DOCS = 12
MAX_DOC_PREVIEW_CHARS = 6000
```

runner 会传：

- `rules`: `code / name / check_rule / group`
- `medical_record_map`: inventory + selected documents metadata
- `documents`: 相关文书文本 preview
- `policy`: 例如 issue 必须有可落地证据、地图不稳只阻断缺失/issue、不阻断正向 pass

重要守护：

- LLM 返回 `issue` 但没有 problem_items 或证据 quote 不能落地，会降级为 `review_needed`。
- LLM 声称“漏诊/缺少某诊断”，但诊断来源里已经出现该 target，会降级为 `review_needed`。
- 默认符合的空规则仍然直接 `pass`。

## 本次 run 的现象

run：`47e16c78-1e79-425e-a979-870746611dd4`

结果：

```text
pass: 38
issue: 2
na: 10
review_needed: 18
```

地图：

```text
documents: 16
inventory_present: 7
inventory_absent: 19
inventory_uncertain: 4
classifier_backend_used: regex
total_pages: 20
total_chars: 27907
```

不稳定 inventory 例子：

- `首次病程记录`: `uncertain`
- `出院记录`: `uncertain`
- `体温单`: `uncertain`
- `检查检验报告`: `uncertain`

这说明地图已经识别到“全文疑似有这些内容”，但没有稳定切成对应文书。

## 具体错切样例

以下片段来自当前缓存 section，不是推测。

### 1. 病案首页吞了出院医嘱和下一份入院记录标题

`section_0`：

```text
section_type: 病案首页
pages: [1, 2, 3, 4, 5]
char_count: 7170
```

其中包含：

```text
出院医嘱：注意休息与饮食，注意预防感冒，不适随诊。
...
<div align="center">
# 第6次
入院记录
</div>
```

问题：

- `出院医嘱` 本应属于出院相关内容，至少不应该被首页吞进去后让出院记录变成 `uncertain`。
- `# 第6次 入院记录` 是强标题，但没有成为 section 边界。

影响：

- `1.2.3` 这种“有复诊、复查、随诊医嘱即符合”的规则，虽然原文存在“不适随诊”，但地图没有独立出院记录，LLM 容易 `review_needed`。
- `3.3.2` 这种首页诊断与出院记录一致性检查，也会因为缺少独立出院记录而 `review_needed`。

### 2. 入院记录从正文 mention 开始切，而不是从真正标题开始

`section_1`：

```text
section_type: 入院记录
pages: [5, 6, 7, 8]
char_count: 2075
instance_name: 现病史：第1次入院记录（2023.11.23--...
```

其中后面又出现：

```text
<div align="center">
# 第6次
入院记录
</div>
```

问题：

- `现病史：第1次入院记录...` 是历史病程描述，不是当前文书标题。
- 真正标题在后面，但正文 mention 先被当成边界。

影响：

- 入院记录结构变脏，可能导致 1.1.x 字段完整性判断不稳定。

### 3. 首次病程记录被切成日常病程记录

`section_2`：

```text
section_type: 日常病程记录
pages: [8, 9]
char_count: 1221
```

正文开头包含：

```text
病程记录
2024-02-23 11:15
病历号：574118
首次病程记录
...
## 病例特点：
...
```

问题：

- 真实内容是首次病程记录，但 section_type 是日常病程记录。
- 直接原因看起来是 `病程记录` 这种泛词抢了边界或页眉优先。

影响：

- `1.3.3` “首次病程记录中有鉴别诊断”容易找不到正确文书。
- 首程相关规则会依赖错误 section_type。

### 4. 上级医师查房记录被截断

`section_5`：

```text
section_type: 上级医师查房记录
pages: [9, 10]
char_count: 245
```

内容从：

```text
副主任医师查房记录
李江副主任医师今日查房：患者未诉恶心、呕吐...
```

但后续分析和计划内容跑到后面的 `日常病程记录` section 里。

影响：

- `2.2.3` 会认为上级医师查房记录不完整、缺计划或嘱托。
- 实际可能是切分断了，不是病历没有。

### 5. 授权委托书混在会诊记录里

`section_11`：

```text
section_type: 会诊记录
pages: [14, 15, 16, 17]
char_count: 2458
```

其中包含：

```text
<div align="center">
# 授权委托书
</div>
...
```

后续又有一个短的 `知情同意书` section。

问题：

- 授权委托书没有稳定切成自己的文书。
- 相关签字/授权规则会看到混杂上下文。

影响：

- `3.1.4 / 3.4.1 / 3.4.2` 这类授权、签字、同意书规则容易 `review_needed`。

## 我认为的根因

### 根因 1：关键词扫描仍然是边界发现的主机制

当前算法是“看到关键词就建候选标题”。这对标准、标题清楚的 PDF 有效，但对 OCR 后的病历文本很脆。

病历正文中经常会出现：

- `第1次入院记录`
- `既往入院记录`
- `病程记录如下`
- `会诊意见`
- `出院医嘱`
- `授权委托书`

这些可能是历史描述、字段名、表格项，不一定是新文书标题。

### 根因 2：强标题信号没有覆盖 0603 核心文书

实际 OCR 文本里有很多强标题形态：

```text
<div align="center">
# 第6次
入院记录
</div>
```

```text
## 李江副主任医师查房记录
```

```text
# 授权委托书
```

但现有 strict title guard 只对少数高风险 role 生效，不覆盖入院、出院、病程、会诊、同意书等核心文书。

### 根因 3：泛标题/页眉与真实标题混在一起

很多页都有重复页眉：

```text
病程记录
姓名：
病历号：
```

这类页眉不一定表示新病程单元，更可能是同一文书续页。但当前算法可能把它当成新 section。

### 根因 4：首次病程 vs 日常病程存在子串和优先级问题

`日常病程记录` 的关键词包含 `病程记录`，而 `首次病程记录` 包含 `病程记录`。如果没有“更具体标题优先”的机制，泛词会抢走真正类型。

### 根因 5：有些“文书”在 OCR 文本中不是独立标题

例如出院记录可能没有清晰的 `出院记录` 标题，但有：

```text
出院医嘱：...
家属签字：...
```

这类内容到底该不该派生成“出院记录”，需要非常谨慎。直接按 `出院医嘱` 字段切文书很危险，因为病案首页、病程记录里也可能合法包含出院医嘱字段。

### 根因 6：地图层没有足够的分类置信度

地图目前只有粗粒度：

- `present/high`
- `uncertain/low`
- `absent/high|medium`

但切分器没有给每个 title 输出：

- 是否是页首/行首标题
- 是否是正文 mention
- 是否来自 HTML/Markdown heading
- 是否与上一 section 可能连续
- 是否是短文书/截断文书
- 是否存在同页冲突标题

所以地图只能用一些粗糙锚词降级，不能真正解释“为什么这份文书不稳”。

## 当前已经做过的补救

### 1. 0603 独立运行时

已经避免复用 0519 的旧 reasoning 后段，减少 NAME/检查字段/field_hints 的污染。

### 2. map uncertain 优先

如果文书没稳定切出，但全文有锚词，地图标 `uncertain`，不是直接 `absent/high`。

### 3. issue 必须证据落地

LLM 想报 issue，必须有可在全文中落地的 quote 或高可信 inventory absent。否则降为 `review_needed`。

### 4. LLM context 可见性已放大

当前 `MAX_DOC_PREVIEW_CHARS = 6000`，并且增加了 targeted snippets。snippet 只用于召回，不直接判定。

### 5. 加了少量地图层纠偏

如果某 section 被切成日常病程，但前几行像 `首次病程记录`，地图会纠正成首次病程。

但这次真实文本是：

```text
病程记录
2024-02-23 11:15
病历号：574118
首次病程记录
```

当前纠偏仍可能没覆盖，因为前面有一个泛页眉。

## 现在遇到的难点

### 难点 1：不能简单“关键词更全”

如果继续给 section_schema 加更多关键词，召回会更高，但误切也会更多。

例子：

- 加 `出院医嘱` 可帮助找到出院相关内容，但也可能把病案首页/病程记录里的字段切成“出院记录”。
- 加 `鉴别诊断` 可帮助找到首次病程内容，但它是字段，不是文书标题。

所以关键词只能做召回，不能直接当边界。

### 难点 2：不能简单“按字段名切开”

我认为这条危险：

```text
病案首页很长，里面出现 出院诊断/出院医嘱，就从那里切出出院记录
```

问题是病案首页本身合法包含出院诊断，病程记录里也可能写出院医嘱。按字段名切会制造新的假文书。

更安全的原则应该是：

```text
只有检出强标题时才做边界；字段名只能作为“疑似相关内容”的召回，不做文书边界。
```

### 难点 3：共享切分器改动会影响 0519/0516

`document_section_service.py` 是共享服务，0519、0516、0603 都会用。直接改全局逻辑或 bump 全局算法版本，会导致其他 skill 的 section cache 失效并重切，回归面很大。

更稳的方向：

- 优先只改 0603 的 `section_schema.json`。
- 如果必须改共享切分器，用 schema flag 或角色白名单 gate 到 0603。
- 不要随便 bump 全局 `_SECTION_SPLITTER_ALGORITHM_VERSION`。

### 难点 4：现有 LLM classifier 可用但未启用

代码里已有 `document_section_llm_classifier.py` 和 `_scan_titles_with_classifier` 路径，可以让 LLM 判断候选是否是真标题。

但这次 run 显示：

```text
classifier_backend_used = regex
```

也就是说当前仍在用 regex/关键词切分。

可讨论的问题：

- 是否给 0603 单独启用现有 LLM classifier？
- LLM classifier 是只复核候选标题，还是也做“标题 vs 字段”的判别？
- 启用后延迟和成本是否可接受？
- 是否会比 regex 稳定，还是引入模型波动？

### 难点 5：文书边界不稳时，pass 与 issue 的处理应非对称

当前原则是：

```text
地图不稳时，不得据此判“缺失/不符合”。
但如果有可落地原文 quote 支撑正向符合，pass 可以成立。
```

这条很重要。

例如 `1.2.3`：

```text
出院医嘱：注意休息与饮食，注意预防感冒，不适随诊。
```

即使出院记录这个盒子没切干净，只要 quote 能落地，`pass` 仍然可以成立。反过来，如果要报“缺出院记录/缺出院医嘱”，地图不稳就必须降级 `review_needed`。

### 难点 6：到底哪些问题该靠切分修，哪些该靠 runner 修

我当前判断：

- 首页吞并、首次/日常错标、授权委托书混入会诊：主要是切分/地图问题。
- `1.3.1` 漏诊类判断：不完全是切分问题，还要 runner 检查所有诊断来源，不应只看某一个文书。
- 抗菌药物/医嘱类规则：可能是 runner 的 desired documents 选择不够，没把医嘱单喂给 LLM。
- 签字类规则：可能还需要 OCR/版面/手写识别能力，不一定能从文本稳定自动判断。

## 我现在倾向的修复方向

这是当前思路，不是最终决定。

### Phase 0：冻结真实诊断包

先把这次 run 的真实材料导出来：

- scan titles
- section_files
- scan_summary
- current medical_record_map
- 18 个 review_needed 的输入 context
- 每条规则实际喂给 LLM 的 documents/preview/snippets

目的：先确认每个问题是真正“切错、漏切、merge、OCR 噪声、context 没喂到”，不要凭感觉改。

### Phase 1：优先改 0603 schema，不改共享切分器

可能的 schema 层修复：

1. 降低或关闭 0603 的 `short_section_merge_threshold_chars`，观察短文书吞并是否改善。
2. 去掉或收紧 `日常病程记录` 的裸 `病程记录` 关键词，减少它抢首次病程。
3. 为强标题加更具体 pattern，例如 `第\\d+次\\s*入院记录`、`^#+\\s*首次病程记录`，但要确认 normalize 阶段是否接受正则。
4. 增加更具体的文书标题词，而不是字段词。

### Phase 2：0603 专用 title 强信号

如果 schema 不够，考虑给 0603 加专用的 title candidate 评分或 gate：

候选标题分层：

- strong：Markdown/HTML/居中标题、短行、页首、`# 第N次 入院记录`
- medium：行首短标题
- weak：正文关键词命中
- field-only：字段名，比如 `出院医嘱 / 鉴别诊断 / 诊疗计划`

边界原则：

- strong/medium 可以建 section。
- weak 只能在没有更强候选时考虑。
- field-only 只能召回内容，不建 section。

这个最好 schema-gated，只对 0603 生效。

### Phase 3：地图层做有限纠偏

地图层可以做一些不改变源切分的“派生/标注”：

- 如果一个 section 内部出现强标题，可派生一个 sub-doc reference，但不能随便按字段切。
- 如果一个 section 开头是泛页眉 `病程记录`，但后面很近出现 `首次病程记录` 强标题，可纠正类型。
- 如果某文书被截断，给 classification 标 `uncertain`，不要高可信 issue。

注意：地图层如果重新跑标题检测，本质是在重写切分器。最好复用共享函数，不要另起一套隐形规则。

### Phase 4：只在必要时启用现有 LLM classifier

如果 regex/schema 仍不够，可以考虑让 0603 使用已有的 LLM title classifier：

- LLM 只判断“候选是不是标题/边界”，不做质控结论。
- 必须保留 regex 召回和失败回退。
- 需要评估延迟、成本、模型切换稳定性。

## 我不建议的方向

### 1. 不建议按 CODE 写关键词 pass

例如：

```text
1.2.3 只要看到“不适随诊”就 pass
1.3.3 只要看到“鉴别诊断”就 pass
```

这会回到 0519 的关键词判断老路。关键词可以帮召回证据，但不能直接给结论。

### 2. 不建议按字段名切文书

例如按 `出院医嘱` 切出出院记录，风险很大。

### 3. 不建议直接全局修改共享 splitter

除非有明确 gate 和 0519/0516 回归测试，否则会扩大影响面。

### 4. 不建议一开始重建完整 retrieval 子系统

现在问题首先是文书边界和 LLM 可见性，不是知识库检索问题。先用最小定向 snippet/preview 解决，不要一下子做复杂 retrieval。

## 希望其他模型重点评审的问题

1. 当前“关键词扫描 -> char_pos 排序 -> dedupe -> split”的切分方式，最小怎么改才能更准确地区分标题和正文 mention？
2. 0603 是否应该启用现有 LLM section classifier？如果启用，应该在哪一层启用，prompt 应如何约束？
3. 对 `病案首页吞入院记录/出院医嘱`，最稳的修复是 schema pattern、strict title gate、还是地图层派生 sub-doc？
4. 对 `首次病程记录` 被标成 `日常病程记录`，应该去掉裸 `病程记录` 关键词，还是引入标题优先级？
5. 对 `出院记录` 没独立标题但存在 `出院医嘱` 内容的情况，应如何处理，才能既让 1.2.3 正确 pass，又不伪造“出院记录 present”？
6. 对 `上级医师查房记录` 被截断，应该如何判断续页/续段？是否要把后续 `病程记录` 页眉视为 continuation？
7. 对授权委托书/知情同意书/签字类文书，是否应先做到文书边界，再讨论签字 OCR？还是直接标 review_needed？
8. 如果只允许改 0603，不影响 0519/0516，最小实现路径是什么？

## 当前我自己的判断

我确实遇到的困难是：病历 PDF 的 OCR 文本不只是“标题 + 正文”的干净结构，它混合了：

- HTML/Markdown 标题
- 表格字段
- 页眉页脚
- 历史病程里提到的旧文书名
- 同一页多个文书
- 文书续页
- 手写/签字/OCR 空白

单纯靠关键词切分不够；但如果把 LLM 或字段规则放得太开，又容易造假文书或造假结论。0603 当前选择了“诚实保守”：地图不稳就 review_needed。这是对的，但用户体验上 review_needed 太多，所以现在必须把文书地图做得更稳定。

我倾向的最小路线：

1. 先导出真实切分诊断包，逐项确认错因。
2. 优先只调 0603 schema：收窄泛词、降低短 merge、增加强标题 pattern。
3. 对 0603 加强标题 gate：真正标题才能建边界，字段名只能召回。
4. 地图层只做有限纠偏，不按字段硬切。
5. 必要时启用现有 LLM classifier 做标题复核，不新建一套 LLM 地图系统。
6. runner 保持：有 landed quote 可以 pass；无证据 issue 必须 review_needed。

## 附：本次 run 的关键数据

```text
run_id: 47e16c78-1e79-425e-a979-870746611dd4
case_id: 0212ccca-a279-4216-abe2-4f3b1b163a7b
status: success
final_outcome: issue
result_schema_version: chart_qc_0603_v1
counts: pass 38 / issue 2 / na 10 / review_needed 18
map counts: documents 16 / inventory_present 7 / inventory_absent 19 / inventory_uncertain 4
section_schema_hash: a787546f605e3446
classifier_backend_used: regex
```

明显错切点：

```text
section_0 病案首页 pages [1,2,3,4,5] chars 7170
  contains: 出院医嘱：注意休息与饮食，注意预防感冒，不适随诊。
  contains: # 第6次 / 入院记录

section_1 入院记录 pages [5,6,7,8] chars 2075
  starts from: 现病史：第1次入院记录...
  contains later: # 第6次 / 入院记录

section_2 日常病程记录 pages [8,9] chars 1221
  contains: 首次病程记录

section_5 上级医师查房记录 pages [9,10] chars 245
  appears cut off; continuation likely in following 日常病程记录

section_11 会诊记录 pages [14,15,16,17] chars 2458
  contains: # 授权委托书
```

