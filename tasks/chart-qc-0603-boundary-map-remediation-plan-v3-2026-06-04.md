# 病历质控0603 文书边界与病历地图修复计划 v3

日期：2026-06-04

当前分支：`main`

参考 run：`47e16c78-1e79-425e-a979-870746611dd4`

参考 case：`0212ccca-a279-4216-abe2-4f3b1b163a7b`

本文定位：这是 v2 计划经 Claude 评审后的修订版。核心修订是：**Phase 1 的主修从“keep-stronger dedupe”改为“0603-gated title-form guard”，keep-stronger 只作为近邻候选去重的辅助。**

## 一句话结论

0603 当前文书地图不干净的核心问题仍然是：**文书边界发现**和**文书类型分类**被耦合在 keyword match 里。但 v2 低估了一个关键点：`dedupe_window_chars=50` 只能处理近邻冲突，不能处理远距离正文 mention。像 `现病史：第1次入院记录` 与真正的 `# 第6次 / 入院记录` 很可能相距远超 50 字，keep-stronger 根本不会让它们竞争。

因此 v3 的主线改为：

```text
候选召回
  -> title-form guard 过滤正文 mention / 字段
  -> 候选强度评分
  -> keep-stronger 近邻去重
  -> head-region 最具体类型分类
  -> 病历地图
  -> LLM 质控
```

其中 `title-form guard` 是第一优先级 primitive，Phase 1 和 Phase 2 共用它：

- Phase 1 用它判断某个 keyword 能不能成为文书边界；
- Phase 2 用它判断 head-region 里的某个类型命中是否真是标题，而不是正文里提到。

## 当前事实

本次 run：

```text
run_id: 47e16c78-1e79-425e-a979-870746611dd4
case_id: 0212ccca-a279-4216-abe2-4f3b1b163a7b
status: success
final_outcome: issue
counts: pass 38 / issue 2 / na 10 / review_needed 18
map: documents 16 / inventory_present 7 / inventory_absent 19 / inventory_uncertain 4
classifier_backend_used: regex
section_schema_hash: a787546f605e3446
```

已观察到的错切点：

```text
section_0 病案首页 [1-5] 7170c
  吞入: 出院医嘱：注意休息与饮食，注意预防感冒，不适随诊。
  吞入: # 第6次 / 入院记录

section_1 入院记录 [5-8] 2075c
  起点来自: 现病史：第1次入院记录...
  这不是当前文书标题，而是正文历史描述。

section_2 日常病程记录 [8-9] 1221c
  内含: 首次病程记录
  实际应按首次病程处理，至少不能稳定标为日常病程。

section_5 上级医师查房记录 [9-10] 245c
  被截断，后续分析/计划内容落到后面的日常病程记录。

section_11 会诊记录 [14-17] 2458c
  内含: # 授权委托书
  授权委托书未独立切出。
```

现有代码事实：

- `scan_all_section_titles()` 逐 keyword 对全文 `finditer`，正文 mention 和标题都会成为候选。
- `dedupe_window_chars=50`，当前去重是邻近候选保留先出现者。
- `_is_strict_title_line_match()` 已有类似思路，但只对 `diagnostic_report`、`invasive_procedure_note` 生效，不覆盖 0603 核心文书。
- 当前 `normalize_section_schema()` 会丢弃未知字段。如果要通过 schema flag gate 新策略，必须先保留 `boundary_strategy` 或等价字段。
- `compute_section_schema_hash()` 会吃 normalized schema；因此只要 normalizer 保留 `boundary_strategy`，策略变化即可自然进入 hash，形成 0603 新 cache。
- 现有 `document_section_llm_classifier.py` 是“LLM 从全文列文书起点”，不是“候选边界复核器”，本轮不直接启用。

## 修复原则

1. **title-form 先行**：先判断命中是否像标题，再谈边界和类型。
2. **边界和类型拆开**：边界可以由泛页眉触发，但类型要在 head-region 中按最具体 title-form 重新判断。
3. **正文 mention 不建边界**：`现病史：第1次入院记录` 这种 in-sentence mention 一律不建文书边界。
4. **字段名不建边界**：`出院医嘱 / 鉴别诊断 / 诊疗计划 / 出院诊断` 等只做证据召回，不切文书。
5. **0603 scoped**：默认不改变 0519/0516。共享函数若改，必须由 0603 schema flag 或 0603 contract 明确触发。
6. **不硬判 pass**：不能写 `1.2.3 看到不适随诊就 pass`、`1.3.3 看到无需鉴别就 pass` 这种 CODE 关键词捷径。
7. **pass / issue 非对称**：有可落地 quote 支撑正向符合，文书边界不稳也可以 pass；但文书边界不稳时，不得据此输出缺失/高置信 issue。
8. **先 fixture 后 outcome**：先验证边界和类型是否改善，再看质控结果，避免用“结果变绿”掩盖切分错误。

## 非目标

- 不重构整个共享 `document_section_service.py`。
- 不 bump 全局 `_SECTION_SPLITTER_ALGORITHM_VERSION`。
- 不用字段名切文书。
- 不新建完整 retrieval 子系统。
- 不让 LLM 自由生成整张病历地图。
- 不在第一轮解决手写签字识别、版面签名真实性识别。
- 不在第一轮做 continuation 合并，除非 Phase 0 证明它是最高优先级问题。
- 不把 0603 改动反向套到 0519/0516。

## 核心设计：title-form primitive

### 1. 为什么 title-form 是第一主线

v2 把 keep-stronger dedupe 放得太靠前，但 keep-stronger 只能处理近邻候选冲突。真实问题里，正文 mention 与真实标题可能相距很远：

```text
现病史：第1次入院记录...
...
<div align="center">
# 第6次
入院记录
</div>
```

如果只靠 50 字窗口 dedupe，两个候选都会保留。正确做法是：**先判断 `现病史：第1次入院记录` 里的 `入院记录` 是否具备标题形态。答案是否定的，所以它不应进入可建边界候选。**

### 2. title-form 的输入输出

建议新增一个 0603-gated 的内部 primitive，例如：

```python
def classify_title_form_hit(text: str, match_start: int, match_end: int, keyword: str) -> dict:
    return {
        "boundary_kind": "title" | "mention" | "field" | "uncertain",
        "strength": "strong" | "medium" | "weak" | "field_only",
        "strength_score": int,
        "line_text": str,
        "block_text": str,
        "reason": str,
    }
```

注意：函数名只是示意，不要求照搬。

### 3. title-form 判定要看“行”和“标题块”

不能只看 keyword 所在单行。真实标题可能是多行：

```text
<div align="center">
# 第6次
入院记录
</div>
```

因此 title-form primitive 至少要读取：

- keyword 所在行；
- 上一行和下一行；
- 附近是否在 `<div align="center">...</div>` 内；
- 附近是否有 Markdown `#`；
- 行是否短、是否独占、是否以标题性词尾结束；
- keyword 前面是否存在正文前缀，例如 `现病史：第1次`、`既往`、`详见`、`记录中提示`。

### 4. 建议的 title-form 规则

强标题 `strong`：

- Markdown 标题：`# 入院记录`、`## 李江副主任医师查房记录`。
- HTML/居中标题块中的短标题。
- 多行标题块：上一行是 `# 第N次`，本行是 `入院记录`。
- 独占短行，去掉 `# / ： / 空白 / HTML tag` 后长度合理，且无明显句子标点。

中等标题 `medium`：

- 行首短标题，后面很快换行。
- 页首短标题。
- 医师查房类短标题，例如 `李江副主任医师查房记录`。

弱命中 `weak`：

- 行内 keyword，但所在行较长或有正文前缀。
- 可能是正文 mention，不直接建边界。

字段 `field_only`：

- `出院医嘱`
- `出院诊断`
- `鉴别诊断`
- `诊疗计划`
- `主诉`
- `现病史`
- `既往史`
- `体格检查`

字段只召回证据，不建边界。

### 5. 需要明确拒绝的正文 mention

以下模式不得建边界：

```text
现病史：第1次入院记录...
既往入院记录...
详见入院记录...
出院医嘱详见...
首次病程记录中...
病程记录提示...
```

这类命中最多作为 evidence snippet 召回，不作为文书起点。

## 0603-gated schema 配置

建议 schema-level 放置策略：

```json
{
  "boundary_strategy": {
    "mode": "title_form_v1",
    "enable_title_form_guard": true,
    "enable_keep_stronger_dedupe": true,
    "enable_head_region_type_classification": true,
    "enable_generic_progress_continuation": false,
    "head_region_chars": 500
  }
}
```

实现注意：

- `normalize_section_schema()` 必须保留 `boundary_strategy`。
- `boundary_strategy` 必须进入 `compute_section_schema_hash()` 输入。现有 hash 吃 normalized schema，所以关键是 normalizer 不要丢它。
- 默认 schema 不带该策略时，保持旧行为。
- 0603 source 和 compiled/runtime bundle 中都应能看到该策略，否则 publish/build 可能丢配置。

## 第一轮实施范围

第一轮只做最小高收益四件事：

1. Phase 0 真实 fixture。
2. 0603-gated title-form guard + keep-stronger dedupe。
3. head-region 最具体类型分类，共用 title-form primitive。
4. prompt 写明 landed-pass 非对称规则，并保持 quote 可见性。

第一轮暂不做：

- continuation 合并；
- LLM candidate reviewer；
- 大范围地图 sub-doc 派生；
- 签字/手写识别；
- 全局 splitter 改造。

这样第一轮目标集中修：

- `section_0` 首页吞 `# 第6次 入院记录`；
- `section_1` 从 `现病史：第1次入院记录` 正文 mention 起切；
- `section_2` 首次病程被标成日常病程；
- `section_11` 授权委托书强标题被会诊记录吞掉。

`section_5 上级医师查房记录被截断` 主要依赖 continuation，可作为第二轮已知缺口。

## Phase 0：冻结真实诊断包和 ground truth

目标：先把真实错因固定下来，避免修错对象。

任务：

- 导出 run `47e16c78-1e79-425e-a979-870746611dd4` 的：
  - `scan_summary`
  - `section_files`
  - raw titles / raw candidates；如果当前没有 raw candidates，需要补只读诊断脚本或 debug 函数输出。
  - `case_medical_record_maps.map_json`
  - 18 个 `review_needed` 的规则输入 context，包括 selected docs、preview、targeted snippets。
- 手标本病例最小 ground truth：
  - 病案首页边界。
  - 当前第 6 次入院记录标题位置。
  - `现病史：第1次入院记录` 是正文 mention，不是边界。
  - 首次病程记录起点和类型。
  - 授权委托书标题位置。
  - 出院医嘱句子位置，但不强行标为出院记录边界。
  - 上级医师查房续页范围作为第二轮参考。
- 输出 fixture 文件，建议放在 `backend/tests/fixtures/chart_qc_0603/`。

验收：

- 能解释每个错切点到底是候选漏召回、正文 mention 误入、近邻 dedupe 错、类型误判、短 merge、续页误切，还是 LLM context 不可见。
- fixture 使用真实 OCR 文本片段，保留 HTML/Markdown、换行、空白和 OCR 噪声。
- 不以 `1.2.3/1.3.3 是否变 pass` 作为 Phase 0 验收；Phase 0 只确认输入事实。

## Phase 1：0603-gated title-form guard + keep-stronger dedupe

目标：正文 mention 不再建边界；强标题不再输给弱候选。

任务：

- 保留并传递 `boundary_strategy`。
- 新增 title-form primitive。
- 在 0603 新策略下，对 keyword match 先判 title-form：
  - `title` 可建边界；
  - `mention` 默认不建边界；
  - `field` 不建边界，只作为后续 snippet 召回依据；
  - `uncertain` 根据策略可保留为低强度候选，但地图应能解释不稳。
- 在 title-form 过滤后，再做 keep-stronger dedupe。
- keep-stronger 只负责近邻候选：
  - 同窗口内保留 `strength_score` 更高者；
  - 同强度优先标题形态更强者；
  - 再相同才按位置。
- 默认旧路径不变。

验收：

- `现病史：第1次入院记录` 不再作为当前入院记录边界。
- `# 第6次 / 入院记录` 能成为边界候选并胜出。
- `# 授权委托书` 能成为独立边界候选。
- `出院医嘱` 不产生出院记录边界。
- 0519/0516 不启用新策略。

测试：

- in-sentence `现病史：第1次入院记录` -> 不建边界。
- 多行 strong heading `# 第6次\n入院记录` -> 建边界。
- field-only `出院医嘱` -> 不建边界。
- strong 与 weak 近邻冲突 -> strong 胜出。
- 不带 `boundary_strategy` 的 schema 走旧行为。

## Phase 2：head-region 最具体类型分类

目标：边界触发词不再直接决定 section_type，解决首程被标日常。

任务：

- 新增 head-region 类型分类逻辑。
- 分类命中必须共用 Phase 1 的 title-form primitive，不能裸搜子串。
- 头部区域默认建议 500 字，可由 `boundary_strategy.head_region_chars` 配置。
- 类型优先级：
  - strong title > medium title > weak keyword；
  - 更具体/更长标题优先；
  - `首次病程记录` > `病程记录`；
  - `XX医师查房记录` > `病程记录`；
  - `授权委托书` / 独立同意书标题应覆盖前一个会诊/病程上下文。
- 输出 classification reason，便于地图解释。

验收：

真实片段：

```text
病程记录
2024-02-23 11:15
病历号：574118
首次病程记录
```

应分类为 `首次病程记录`，或至少标为类型不稳，不能稳定归为 `日常病程记录`。

测试：

- `病程记录` 页眉 + head 内 title-form `首次病程记录` -> 首次病程。
- `病程记录` 页眉 + head 内 title-form `副主任医师查房记录` -> 上级医师查房记录。
- 正文句子 `首次病程记录中...` -> 不触发类型改判。
- 真正普通日常病程仍为日常病程。

## Phase 3：runner prompt 与证据可见性

目标：地图不完美时，LLM 仍能基于可落地正向 quote 判 pass，但不能据不完整证据报 issue。

任务：

- Prompt 明确写入非对称规则：
  - 当原文 quote 能正向支持检查规则满足时，即使相关文书在地图中为 `uncertain` 或边界不稳，也应据实判 `pass`。
  - 文书边界不稳只影响“缺失/不符合”类结论；不能据此输出高置信 `issue`。
  - `uncertain` inventory 不能机械压过已落地的正向证据。
- 确保单锚点规则证据可见：
  - `1.2.3` 能看到 `出院医嘱...不适随诊`。
  - `1.3.3` 能看到 `鉴别诊断：病理诊断明确，无需鉴别`。
  - 若目标证据在 doc 后半段，用 targeted snippets 召回。
  - snippet 只召回，不直接判断。
- 保留 issue 证据守护：
  - 无可落地证据的 issue 降级 `review_needed`。
  - 缺失类 issue 依赖 `missing_target / claimed_absent_term`。
  - 诊断缺失要看多个诊断来源。

验收：

- `1.2.3` 的 LLM 输入能看到出院医嘱随诊证据。
- `1.3.3` 的 LLM 输入能看到鉴别诊断证据。
- 如果 LLM 判 pass，quote 必须落地。
- 如果仍 `review_needed`，原因必须是具体的证据/地图不稳，而不是笼统“出院记录 uncertain”。
- `1.3.1` 不因单个片段缺少目标诊断而输出高置信 issue。

## 第二轮候选：continuation 合并

本轮暂不把 continuation 放进第一轮，以免范围过大。但需要预留设计。

目标：修复 `section_5 上级医师查房记录` 被泛页眉 `病程记录` 截断。

候选规则：

- 当前候选是裸 `病程记录` / `病程录` 页眉；
- 前一 section 是可连续文书，例如首次病程、日常病程、上级查房；
- 页眉后紧跟患者元数据，例如姓名、病历号、床号；
- 后续 N 行内没有更具体 title-form；
- 附近出现新日期/新时间戳时应作为反信号，倾向不合并；
- 存疑时不合并，标 `uncertain`。

验收方向：

- 上级查房不再只有 245 字截断。
- 真正新的日常病程不会被吞并。

## 第二轮候选：LLM candidate reviewer

第一轮不用现有 LLM classifier。

原因：

- 现有 `document_section_llm_classifier.py` 是全文边界生成器；
- 我们需要的是候选复核器；
- 直接启用旧 classifier 会引入高波动和成本。

若第二轮需要 LLM：

- 先由结构/keyword 召回候选；
- LLM 只看候选周围短窗口；
- 输出受控枚举：

```json
{
  "candidate_id": "...",
  "boundary_kind": "title|mention|field|uncertain",
  "section_type": "...",
  "confidence": "high|medium|low",
  "reason": "..."
}
```

约束：

- LLM 不得凭空发明边界。
- LLM 失败回退结构策略。
- 结果可缓存。

## schema 与 cache 验证

必须验证：

1. `boundary_strategy` 在 source schema 中存在。
2. `normalize_section_schema()` 后仍存在。
3. `compute_section_schema_hash()` 输入包含它。
4. 改 `boundary_strategy` 会改变 0603 schema hash。
5. 0519/0516 schema hash 不变。
6. 端到端 UI 测试时勾选重建病历地图，避免复用旧 cache。
7. 如果只改代码不改 schema，必须 force rebuild；不要 bump 全局算法版本。

## 测试计划

### 单元测试

建议新增：

- `test_chart_qc_0603_title_form_boundary.py`
- `test_chart_qc_0603_head_region_type.py`
- 扩展 `test_chart_qc_0603_llm_first.py`

必须覆盖：

1. `现病史：第1次入院记录` 不建边界。
2. `# 第6次\n入院记录` 建边界。
3. `<div align="center"> # 授权委托书 </div>` 建边界。
4. `出院医嘱` 不建边界，只作为证据。
5. `病程记录` + head title-form `首次病程记录` 分类为首次病程。
6. 正文 mention `首次病程记录中...` 不触发类型改判。
7. 不带 0603 boundary strategy 的 schema 走旧路径。
8. `boundary_strategy` 改动会改变 0603 schema hash。

### fixture 验证

基于真实 OCR 片段：

```text
expected:
  - 病案首页不吞 # 第6次 入院记录
  - 当前入院记录不从 现病史：第1次入院记录 起切
  - 首次病程记录被识别为首次病程
  - 授权委托书 strong heading 至少能成为独立边界候选
  - 出院医嘱只作为字段证据，不作为出院记录边界
```

指标：

- boundary recall
- boundary precision
- type accuracy
- 被拒绝 mention 的 reason 是否可解释

### 端到端验证

用 UI 或 API 重新跑同一病例，选择重建病历地图。

预期：

- `review_needed` 数量可下降，但不是唯一目标。
- 关键地图错误减少：
  - 首页吞入院标题改善；
  - 入院记录起点改善；
  - 首次病程类型改善；
  - 授权委托书边界改善。
- `1.2.3` 和 `1.3.3` 的正向证据进入 LLM context。
- `1.3.1` 不再输出高置信假 issue。
- 0519/0516 不受影响。

## 风险与取舍

### 风险 1：title-form 规则过严导致漏召回

缓解：

- `uncertain` 可保留为低置信候选或地图提示。
- keyword 仍可做证据召回。
- fixture 验证 boundary recall。

### 风险 2：title-form 规则过松仍让正文 mention 建边界

缓解：

- 明确 in-sentence 前缀黑名单。
- 行长、标点、前缀、是否独占行共同判断。
- 单测覆盖 `现病史：第1次入院记录`。

### 风险 3：head-region 类型分类误判正文 mention

缓解：

- head-region 只认 title-form 命中，不裸搜子串。
- Phase 1 和 Phase 2 共用同一个 primitive。

### 风险 4：schema flag 未进入 hash

缓解：

- 测试断言 hash 变化。
- 端到端测试 force rebuild。

### 风险 5：第一轮不做 continuation，查房类问题仍存在

接受为已知缺口。

说明：

- 第一轮先修最确定的 4 个错切点；
- `2.2.3` 等依赖查房续页的问题可能仍 `review_needed`；
- 第二轮再处理 continuation，避免第一轮过大。

## 需要 Claude 重点评审的问题

1. `title-form primitive` 的规则是否足够保守？是否还有会误杀真标题的常见病历格式？
2. 多行标题块，例如 `# 第6次\n入院记录`，应该如何确定 char_pos？取 `#` 位置，还是取 `入院记录` 位置？
3. in-sentence mention 的黑名单/启发式是否会误杀“标题后紧接正文”的合法格式？
4. head-region 类型分类只认 title-form，是否会漏掉没有标题形态但确实应该分类的文书？
5. `boundary_strategy` 放 schema-level 并进入 hash 是否是最简单正确的 cache 隔离方式？
6. 第一轮暂不做 continuation 是否合理？还是 `section_5 上级查房截断` 必须一并修？
7. 授权委托书是否应该作为独立 section_type 加入 0603 schema，而不是混在知情同意书？
8. 如果要再砍范围，Phase 1 + Phase 2 + prompt 三件事是否足够作为第一轮？

## 推荐第一轮最终范围

我建议第一轮最终只做：

1. Phase 0 真实 fixture。
2. 0603-gated title-form guard。
3. keep-stronger 近邻 dedupe。
4. head-region 最具体类型分类，共用 title-form primitive。
5. Prompt 写明 landed-pass 非对称规则，并确保相关 quote 可见。

不做：

- continuation 合并；
- LLM candidate reviewer；
- 地图层大范围 sub-doc 派生；
- 全局 splitter 默认行为变化；
- 签字/手写识别。

这能最大概率修掉：

- 首页吞 `# 第6次 入院记录`；
- 入院记录从 `现病史：第1次入院记录` 起切；
- 首次病程被标成日常病程；
- 授权委托书强标题被吞；
- LLM 因 `uncertain` 过度保守而不给 landed-pass。

仍保留的已知缺口：

- 上级查房续页截断；
- 签字/授权中的手写或版面识别；
- 无明确出院记录标题时，出院记录 inventory 仍可能是 `uncertain`，但 `1.2.3` 可通过 landed quote 正向 pass。

