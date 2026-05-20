# 病历质控0519 下一阶段改造计划：checkpoint evidence selector

Date: 2026-05-20
Repo: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2`
Branch: `codex/chart-qc-0519-selectors-gates`
Status: revised after Claude review; Phase 0.5 measurement required before implementation

## 1. 总体判断

0519 的下一阶段不应继续新增“病历内容抽取器”，也不应把药学方向的
`pharmacy_core` 扩展成通用病历事实层。当前应该补的是一个更窄的运行时能力：
在 `run_reasoning_units` 执行语义类质控前，根据规则/检查点声明，从已有
`document_sections_bundle` 和 `chunks` 中挑出少量高相关病历片段，作为 LLM
判断的输入。

这个能力暂称为 `checkpoint evidence selector`。它只做 prompt 输入侧的证据片段
选择，不产生新的 patient facts，不直接判定 pass/fail/na，不改变质控结果语义，
不改变 external API 输出字段。

开 coding 前必须先完成 Phase 0.5 baseline measurement。否则无法判断 selector
压缩 prompt 是否真的能降低端到端耗时。

## 2. 当前事实

- 0519 规则包来自《重点病案质量评价系统-质控规则表.xlsx》。
- 0519 当前包包含 23 个 reasoning units、68 个 checkpoints。
- 当前包实际有三条 lane：
  - `content_qc`：34 条，内涵质控，需要结合病历语义判断，走 LLM。
  - `core_system_qc`：21 条，核心医疗制度质控，例如三级查房、查对、会诊、
    手术操作、输血、值班交接班、死亡/抢救/讨论类文书；同样走 LLM。
  - `formal_qc`：13 条，形式质控，优先走 `document_field_hints_v1`。
- 当前分支已有提交 `92053d14 feat: optimize chart qc 0519 selectors and gates [skip ci]`：
  - 缩窄了一批 0519 `section_selectors`。
  - 为 9 个需要特定文书的规则组加了 required-role gate。
  - 让 0519 形式质控 unresolved 时直接输出 `insufficient_info`，跳过 LLM。
- 当前 `run_reasoning_units` 已有三层输入：
  - `unit_fact_pack`：稳定事实。
  - `fact_data`：按 `fact_selectors` 选出的患者信息。
  - `section_texts`：按 unit-level `section_selectors` 选出的病历原文。
- `run_reasoning_units.py` 产生内部 `state["unit_outcomes"]`。
- external facade 的 `rule_results` 不是 `run_reasoning_units` 直接产生的字段；
  它由 `backend/app/external/adapters.py::_project_external_rule_results()` 从
  `trace.unit_outcomes` 投影出来。
- 当前平台已经存在这些能力，不能重复造：
  - `extract_patient_facts`：患者事实抽取。
  - `pharmacy_core`：药学 L1 事实投影。
  - `build_document_sections` / `document_sections_bundle`：病历文书结构拆解。
  - `document_field_hints`：形式质控字段提示。
  - `_v2_direct_evidence_candidates()`：finding 输出侧的 case/KB evidence anchor。
  - `run_reasoning_units`：规则组推理和 checkpoint outcome。

## 3. 要解决的问题

0519 目前慢的主要原因之一是语义类质控规则多、LLM 调用多、每次输入仍偏大。

已经做过的 selectors/gates 解决的是“哪些文书要进入某个 unit”。但对一个 unit
里的多个 checkpoint 来说，LLM 仍可能看到较长的文书原文。尤其像“病历书写”、
“三级查房制度”、“查对制度”这类组，相关原文可能分散在多段进程记录、医嘱、
护理记录或操作记录中。

下一步需要把粒度从 unit 级再收窄到 checkpoint 级：

1. 每个 checkpoint 声明自己最关心的文书角色、关键词、时间/场景线索。
2. 运行时从已有文书结构和 chunks 中选出少量证据片段。
3. prompt 优先给 LLM 精选证据片段，而不是默认给大段原文。
4. 如果没选到证据，保守 fallback 到 unit-level `section_texts`，不能因为检索不到
   snippet 就误判通过、不适用或直接 `insufficient_info`。

`content_qc` 和 `core_system_qc` 在 V0 中使用同一套 selector 策略：两者都只是在
进入 LLM 前收窄 case context。`formal_qc` 继续优先使用 deterministic formal QC，
不作为本阶段 selector 的主要收益来源。

## 4. 非目标

本阶段不做这些事：

- 不新增患者事实抽取节点。
- 不修改 `extract_patient_facts` 的事实体系。
- 不把 0519 质控规则需要的文书证据塞进 `pharmacy_core`。
- 不改变 `trace.unit_outcomes` 的 schema。
- 不改 external facade 的 `rule_results` 投影代码。
- 不改 PDF 解析/OCR 策略。
- 不改 `max_parallel` 或全局并发默认值。
- 不迁移 `病历质控new` / `病历质控new2`。
- 不一次性建设完整 rule compiler。

## 5. 设计边界

推荐运行链路仍然是：

```text
parse_pdf
  -> chunk_and_index
  -> extract_patient_facts
  -> build_document_sections
  -> populate_chart_assets
  -> build_extension_facts / derive_skill_views
  -> run_reasoning_units
```

`checkpoint evidence selector` 放在 `run_reasoning_units` 内部或其旁边的 helper
module 中执行。它读取已有状态：

- `document_sections_bundle`
- `chunks`
- `patient_facts`
- `clinical_decision_facts`
- 当前 `unit`
- 当前 batch 的 `checkpoints`

它只返回 prompt 用的 case snippets 和轻量 trace metadata，不写回 `patient_facts`，
不生成新的临床事实层。

## 6. 建议实现形态

### 6.1 skill/package 声明

opt-in 字段放在 compiled runtime bundle 的：

```text
compiled/runtime_bundle.json -> reasoning_schema.evidence_selection_policy
source/reasoning_schema.json -> evidence_selection_policy
```

字段缺失或 `enabled=false` 时默认关闭，未 opt-in 的 skill 行为保持不变。

0519 package generator 给 reasoning schema 增加显式 opt-in 配置，例如：

```json
{
  "evidence_selection_policy": {
    "enabled": true,
    "mode": "checkpoint_snippets_v1",
    "max_snippets_per_checkpoint": 3,
    "max_chars_per_checkpoint": 900,
    "max_chars_per_batch": 4500,
    "fallback": "unit_sections_when_empty",
    "trace_max_bytes_per_batch": 4096
  }
}
```

每个 checkpoint 可以声明：

```json
{
  "id": "2.3.1",
  "evidence_selectors": [
    {
      "section_roles": ["handoff_note", "daily_progress_note"],
      "keywords": ["交接班", "值班", "危急值", "病情变化"],
      "max_snippets": 3
    }
  ]
}
```

初版可以由 `scripts/build_chart_qc_0519_package.py` 按规则组模板自动生成，不要求
人工逐条写 68 份 selector。

keyword 责任边界：

- V0 由 generator 给出保底模板，工程负责实现和合并。
- V0 seed 来源必须写明：先从 `rule_name`、`trigger_condition`、`rule_group_name`、
  `applicable_when` 中抽取字面关键词，再叠加少量按规则组维护的同义词模板。
- 临床/产品方负责确认关键词是否符合质控口径，例如“晨交班/晚交班/危急情况”
  等同义变体。
- 生产漏判或误命中时，关键词变更回到 generator 模板，不能只在数据库或 prompt
  中做一次性补丁。

### 6.2 运行时选择算法

V0 算法应保持简单、可解释、可测试：

1. 读取当前 batch 的 checkpoints。
2. 对每个 checkpoint 收集 selector：
   - checkpoint 级 `evidence_selectors` 优先。
   - 没有 checkpoint selector 时，继承 unit 的 `section_selectors`。
3. 先按 `section_roles` 过滤 `section_files`。
4. 再按关键词在 section text 或 chunks 中找窗口。
5. 每条 snippet 保留来源：
   - checkpoint id
   - section id
   - semantic role
   - page hint / chunk id（如果存在）
   - matched keywords
6. 对每个 checkpoint 和整个 batch 做字符上限裁剪。
7. trace metadata 每 batch 上限 4KB，超出截断并记录 `truncated=true`。
8. 输出一个稳定文本块，注入 prompt：

```text
## 精选病历证据（优先用于本批次检查点）
[2.3.1] section_role=handoff_note page=12 keywords=交接班
......最短必要原文片段......
```

与 `_v2_direct_evidence_candidates()` 的关系：

- 新 selector 是上游 prompt context，目的是减少 LLM 阅读范围。
- `_v2_direct_evidence_candidates()` 是下游 finding evidence anchor，目的是把 LLM
  已返回的问题证据绑定到 case/KB evidence candidates。
- V0 显式分离两者 schema：selector 输出 `prompt_snippets`，不写
  `finding["_evidence_candidates"]`。
- 两者可以共享字段命名习惯，例如 `source_kind`、`source_id`、`paragraph_id`、
  `text`，但不能让 prompt snippet 伪装成最终证据。
- selector 只扫 case sections/chunks，不扫 KB；KB 引用继续走现有
  `_v2_direct_evidence_candidates()` / evidence binding 路径。

### 6.3 prompt 组装

当前 `_assemble_prompt()` 已经按：

```text
稳定事实 -> 患者基本信息 -> 病历原文
```

拼 prompt。改造后建议变成：

```text
稳定事实 -> 患者基本信息 -> 精选病历证据 -> fallback 病历原文
```

fallback 语义必须明确：

```python
if selected_snippets:
    prompt_case_context = selected_snippets
else:
    prompt_case_context = unit_level_section_texts  # NOT insufficient_info
```

也就是说：

- 如果 selector 命中足够片段：只给精选证据。
- 如果 selector 没命中：保守 fallback 到当前 unit-level `section_texts`。
- 如果 required role gate 已经判定必需文书缺失：沿用现有 insufficient outcome，
  不进入 LLM。

prompt/cache 影响：

- 当前代码检索未发现 Anthropic `cache_control` / provider prompt cache 接入。
- 但 `_call_llm()` 会记录 `template_hash` 和 `rendered_prompt_hash`。
- 如果把 `evidence_selectors` 放入 checkpoint 对象，`template_hash` 可能变化；
  `rendered_prompt_hash` 必然随 case snippet 变化。
- baseline 对照不要依赖 hash 连续性。若部署环境额外启用 provider prompt cache，
  切换期需接受短期 cache miss 或提前预热。

### 6.4 安全规则

selector 不能直接判定 pass/fail/na。

selector 只能减少 LLM 阅读范围，不能改变结论规则：

- 有明确证据才能 `fail` 或 `pass`。
- 证据不足时仍然 `insufficient_info`。
- 找不到 snippet 不等于规则通过。
- 找不到 snippet 不等于该检查点不适用。
- 找不到 snippet 不直接 short-circuit 成 `insufficient_info`。
- required 文书缺失时，继续走已有 gate 的 insufficient outcome。

## 7. Phase 0.5 baseline measurement

这是开 coding 前的硬门槛。

Phase 0.5 measurement 必须在本分支对齐最新 `origin/main` 之后执行；rebase/merge
前的数字不能作为 Phase 2 对照 baseline，因为 `origin/main` 已包含
`pharmacy_core` 投影和 NER guard 相关变更，可能改变 `extract_patient_facts`
耗时。

baseline doc 不得提交真实 case_id、患者姓名、身份证号、真实文件名或本地文件路径。
提交内容只使用 `sample_small`、`sample_medium`、`sample_large` 等抽象 id；脱敏映射
保存在本地非 git 路径。

已知外部测试反馈可作为临时背景，但不能替代本地/同环境 baseline：

- 总耗时约 956s。
- `parse_pdf` 约 142s。
- `extract_patient_facts` 约 192s。
- `run_reasoning_units` 约 541s。
- `retrieve_evidence` 约 80s。
- 全流程 LLM 约 49 次调用，总 prompt 约 230k tokens，总 completion 约 72k tokens。
- `run_reasoning_units` 单独约 29 次 LLM 调用，累计 LLM elapsed 约 1056s，
  并发 2 压缩后墙钟约 541s。

Phase 0.5 必须产出：

```text
tasks/chart-qc-0519-selector-baseline-YYYY-MM-DD.md
```

至少记录 3 份 PDF、同一模型、同一环境下的结果。3 份 PDF 按 section 数量分桶：

- small：文书 section 数较少。
- medium：文书 section 数中等。
- large：文书 section 数较多，优先覆盖 40 页以上或 section 很多的病历。

每份 PDF 都至少记录：

- end-to-end wall time。
- parse/extract/reasoning/retrieve 四段耗时。
- `run_reasoning_units` LLM call count。
- `run_reasoning_units` total prompt_chars、p50/p95 prompt_chars。
- `run_reasoning_units` total response_chars、p50/p95 response_chars。
- `run_reasoning_units` total latency_ms、p50/p95 latency_ms。
- LLM-side wall/latency 与非 LLM 时间占比。
- prompt token 与 completion token 的占比；如果无法拿到精确分项耗时，至少用
  prompt/completion token 比例估算 prompt 压缩的理论收益上限。
- `unit_outcomes` 数量和 checkpoint 覆盖率。
- external `rule_results` 数量和 rule id 覆盖率。
- `insufficient_info` 比例。
- 逐规则 result baseline：每个 rule id 的 `pass/fail/insufficient_info/na/skipped/error`
  结果，Phase 2 必须逐规则 diff，不只看聚合比例。
- issue/pass finding 的 evidence 绑定情况。
- seed 词表 dry-run 命中率：用 `rule_name`、`trigger_condition` 和规则组 seed
  词表在样本 PDF 上试跑，不调用 LLM，记录每个 rule 的 snippet 命中情况。
- selector dry-run 后的理论 prompt_chars 下降率：按选中 snippets 替换
  unit-level `section_texts` 估算，不调用 LLM。

seed 词表进入 Phase 1 的建议门槛：

- 每个样本 PDF 的语义类规则整体命中率 >= 50%，或低于 50% 时说明哪些规则组需要
  先补同义词模板。
- large 桶 seed 命中率必须 >= 50%；任一桶 < 40% 时必须先说明补词方案。
- `core_system_qc` 慢单元必须单独列出命中率，不能被 `content_qc` 聚合掩盖。

建议验收阈值：

安全/完整性阈值是硬门槛，必须全部满足：

- LLM call count 不增加。
- `unit_outcomes` 覆盖率 >= baseline 覆盖率；baseline 不是 68/68 时记录差距和原因。
- external `rule_results` 覆盖率 >= baseline 覆盖率；baseline 不是 68/68 时记录差距和原因。
- 非 `insufficient_info` finding 仍满足证据约束。
- 逐规则 result diff 必须可解释；任何 rule result 反转都要逐条说明原因，
  由临床/产品判断是否可接受。
- 如果临床/产品资源暂不可用，rule result 反转不得静默放行；baseline doc 和后续
  release notes 必须显式标注 `unreviewed clinical impact: <count> rules`，并在
  decision ledger 或相邻 tasks 文档中留下临床复核 follow-up。

性能阈值不是固定 OR，也不是盲目 AND；Phase 0.5 先校准，再在 baseline doc 顶端
写明本批次采用的 gate：

- 默认目标：opt-in 后 `run_reasoning_units` total prompt_chars 下降 >= 30%，且
  LLM-side wall/latency 下降 >= 10%。
- `end-to-end p95 下降 >= 15%` 只有在 Phase 0.5 估算显示理论上可达时才作为硬阈值。
- 如果 completion 时间占 LLM-side > 60%，或非 LLM 时间占比过高，则把 e2e 阈值校准为
  8-10%，或改用 LLM-side wall/latency 作为主要性能阈值。

如果 baseline 显示瓶颈主要是调用数、输出 token、模型延迟或 PDF/extract，而不是
prompt 输入大小，本计划应暂停进入 Phase 1，转向 batching/concurrency/parse/extract
方向，而不是继续做 selector。

e2e 改善理论上限使用以下简化公式估算：

```text
e2e_reduction_upper_bound
  ~= prompt_chars_reduction_ratio
     * (prompt_tokens / (prompt_tokens + completion_tokens))
     * (run_reasoning_units_wall / end_to_end_wall)
```

Phase 0.5 abort 触发条件：

- prompt-tokens 对 LLM call 时间的估算贡献 < 25%。
- 或在 LLM call count 不变的前提下，e2e 改善理论上限 < 10%。
- 或 large 桶 seed 词表命中率 < 50%，且没有明确补词方案。
- 或任一桶 seed 词表命中率 < 40%，且没有明确补词方案。

触发 abort 时，由 plan owner 在 baseline doc 顶端标注 `abort: true` 和简短原因；
后续方向记录到临床数据/Chart QC 的 decision ledger 或相邻 tasks 文档中。abort
记录至少包含：

```yaml
abort_reason: <which threshold>
baseline_numbers_snapshot: <baseline doc path or section>
alternative_directions: [batching | concurrency | parse_speedup | extract_speedup | seed_expansion | other]
follow_up_owner: <handle or role>
```

## 8. 文件范围

建议下一阶段只改这些文件：

- 新增 `backend/app/graph/nodes/checkpoint_evidence_selector.py`
  - 纯函数 helper。
  - 不访问数据库。
  - 不调用 LLM。
  - 不修改 state。
- 修改 `backend/app/graph/nodes/run_reasoning_units.py`
  - 在 `_select_sections()` 后、`_assemble_prompt()` 前调用 selector。
  - 将精选证据传给 prompt。
  - 在 LLM audit event 或 trace 中只记录 snippet 统计和受限 metadata。
- 修改 `scripts/build_chart_qc_0519_package.py`
  - 生成 0519 的 `evidence_selection_policy`。
  - 为 `content_qc` / `core_system_qc` 重点规则组生成 checkpoint/group selector
    metadata。
- 更新生成包：
  - `backend/app/chart_platform/method_packages/chart_qc_0519_v1/**`
- 测试：
  - `backend/tests/unit/test_checkpoint_evidence_selector.py`
  - `backend/tests/unit/test_chart_qc_0519_package.py`
  - 必要时补 `backend/tests/unit/test_run_reasoning_required_roles.py`

## 9. 与 origin/main 药学事实投影的关系

当前本地核验时间：2026-05-20，已执行 `git fetch origin main --prune`。

当前分支状态：

```text
codex/chart-qc-0519-selectors-gates...origin/main [ahead 1, behind 6]
```

`origin/main` 当前包含药学 L1 `pharmacy_core` 投影提交：

```text
b7eacd35 Merge pull request #332 from SepheTT/codex/pharmacy-l1-v0
68af6bd9 feat(extract): project pharmacy core l1 facts [skip ci]
```

本计划要求：

- Phase 0.5 measurement 前先与最新 `origin/main` 对齐，避免在旧版
  `extract_patient_facts.py` 上生成不可对照的 baseline。
- 不修改 `pharmacy_core` 形状。
- 不把 0519 质控规则需要的文书证据塞进药学投影。
- `checkpoint evidence selector` 只引用已有事实和文书结构，是 chart_qc runtime 能力，
  不是药学事实能力。

## 10. 分阶段执行

### Phase 0: plan review and correction

只评审并修正本计划，不改运行代码。

已纳入的 review 修正点：

- lane 从 2 条修正为 3 条：`content_qc` / `core_system_qc` / `formal_qc`。
- 明确 `rule_results` 是 external adapter 从 `trace.unit_outcomes` 投影。
- 明确 selector 与 `_v2_direct_evidence_candidates()` 分离。
- 增加 Phase 0.5 baseline measurement 硬门槛。
- 明确 fallback 不等于 short-circuit insufficient。
- 明确 opt-in 字段位置和 trace metadata 上限。

### Phase 0.5: baseline measurement

先产出 baseline doc，再决定是否进入实现。

### Phase 1: selector helper

实现纯函数 selector 和单元测试。

验收：

- 同样输入得到稳定输出。
- snippet 有 source metadata。
- 超长原文被裁剪。
- trace metadata 有 4KB 上限和 truncated 标志。
- 没命中时返回空 selector result，不自行产生结论。
- 不修改 `patient_facts`、`clinical_decision_facts`、`state`。

### Phase 2: 接入 run_reasoning_units

仅在 `reasoning_schema.evidence_selection_policy.enabled=true` 时启用。

验收：

- 未 opt-in 的 skill prompt 不变。
- 0519 opt-in 后达到 Phase 0.5 定义的 prompt_chars / wall time 阈值。
- required-role gate 行为不变。
- `unit_outcomes` 覆盖 68/68。
- external `rule_results` 覆盖 68/68。

### Phase 3: 0519 package metadata

在 generator 中按组生成 selectors。

优先覆盖慢单元，包含 `content_qc` 和 `core_system_qc`：

- 病历书写。
- 三级查房制度。
- 查对制度。
- 会诊制度。
- 手术/操作相关制度。
- 输血相关制度。
- 值班和交接班制度。
- 死亡/抢救/讨论类文书。

验收：

- 68 个 checkpoint 编号不变。
- 一级/二级规则映射不丢失。
- 3 条 lane 数量不变：`content_qc=34`、`core_system_qc=21`、`formal_qc=13`。
- package tests 通过。

### Phase 4: 本地验证

不跑 CI，除非用户另行要求。

建议命令：

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_checkpoint_evidence_selector -v
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_chart_qc_0519_package -v
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_run_reasoning_required_roles -v
git diff --check -- backend/app/graph/nodes/checkpoint_evidence_selector.py backend/app/graph/nodes/run_reasoning_units.py scripts/build_chart_qc_0519_package.py backend/tests/unit/test_checkpoint_evidence_selector.py backend/tests/unit/test_chart_qc_0519_package.py backend/tests/unit/test_run_reasoning_required_roles.py backend/app/chart_platform/method_packages/chart_qc_0519_v1
```

如需用真实 PDF 复测，继续使用现有 chart_qc flow validation 脚本，并用脱敏
`--upload-filename`。

## 11. 风险和缓解

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| selector 过窄漏掉证据 | LLM 误判 insufficient 或漏判 | V0 保留 `unit_sections_when_empty` fallback；慢规则组先保守配置 |
| snippet 无来源 | 调用方无法解释 | 每条 snippet 保留 section/chunk/source metadata，但不伪装成最终 evidence |
| 与 `_v2_direct_evidence_candidates()` 混淆 | 出现第二套不兼容 evidence | 上游 prompt snippets 与下游 finding evidence candidates 明确分离 |
| 与药学事实投影混淆 | 又出现多套事实抽取 | selector 不写 facts，只读文书和 chunks |
| 影响其他 skill | 回归风险 | schema opt-in；默认关闭 |
| 规则编号丢失 | 调用方无法展示 | package tests 断言 68 个 checkpoint 与 rule metadata 完整 |
| prompt 变短但效果变差 | 医疗安全风险 | 真实 PDF 回放比较 `rule_results` 完整性、insufficient 占比、证据引用 |
| 只压字节不压调用数 | end-to-end 加速有限 | Phase 0.5 先量化；若调用数/输出 token 是主瓶颈则暂停 selector |
| trace metadata 膨胀 | trace 体积和 UI 解析成本增加 | 每 batch 4KB 上限，超出截断并记录 flag |

## 12. Claude re-review prompt

```text
请只 review 这份修订后的计划，不要改代码。

目标文件：
tasks/chart-qc-0519-checkpoint-evidence-selector-plan-2026-05-20.md

背景：
当前分支 codex/chart-qc-0519-selectors-gates 已提交 92053d14，对病历质控0519做了 selectors/gates/形式质控直出优化。上一轮 review 指出 plan 有 lane 数量、rule_results、已有 evidence 机制、baseline measurement 等问题。本文档已按当前本地代码核验修订。

请重点复核：
1. 3 lane 描述是否与 0519 package 当前事实一致：content_qc=34、core_system_qc=21、formal_qc=13。
2. selector 与 _v2_direct_evidence_candidates 的边界是否足够清楚。
3. Phase 0.5 baseline measurement 是否足够作为开 coding 前门槛。
4. fallback 语义是否不会被误实现成 selector empty -> insufficient_info。
5. opt-in path `reasoning_schema.evidence_selection_policy` 是否合适。
6. 是否仍有会导致重复抽取、rule_results 缺漏、或医疗安全回归的 P0/P1。

请按 P0/P1/P2 输出问题，最后给出是否建议进入 Phase 0.5 measurement。
```
