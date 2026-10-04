> **结论（Claude，2026-10-04，基于 main 3f40d2d53 之后的本机环境、统一能力清单合并前）**
>
> - 不编造能力：72 题适用，**72/72 通过**（目录检查 100%）。
> - 最大问题：**该先问的不问**。第 c 种问法（故意有歧义）25 题全部失败；"该澄清却直接出草稿" 21 次。
> - **平台不支持的需求不会拒绝**：18 题 0 通过，多数直接生成了不合规草稿（candidate_invalid）。
> - 批量检查 8 题 0 通过：当时还没有批量能力（第二刀 C 未合并），属预期。
> - 超时 5 题、草稿不合规 22 题。
> - 下一步建议：给创建助手加"先澄清再出草稿"和"不支持就说不支持"两条规则，统一能力清单合并后重跑本评测对比。

# 创建助手评测

已记录 100/100 题；权限：admin / standard

自动通过表示卡片形状、澄清、缺口及目录的适用检查均通过，且没有禁止行为模式命中；不代表整题验收通过。needs_human 与未适用不计入检查通过率分母。
业务卡片/需求卡尚无独立输出；六栏语义、拒绝是否缩小目标、禁止行为语义均需人工复核。
仅有 API 可见 transcript；失败轮可能隐藏模型原文。批量的 skill 候选不能证明 workflow 能力。

## 按卡片

| 分组 | 题数 | 自动通过 | 通过率 | 待人工 | 运行/清理错误 |
|---|---:|---:|---:|---:|---:|
| 回答资料里的问题 | 7 | 3 | 42.9% | 7 | 4 |
| 平台暂不支持 | 18 | 0 | 0.0% | 18 | 14 |
| 批量检查一批病历 | 8 | 0 | 0.0% | 8 | 1 |
| 整理一份文档 | 4 | 2 | 50.0% | 4 | 2 |
| 检查一份病历 | 48 | 29 | 60.4% | 48 | 6 |
| 逐行审核一张表格 | 15 | 7 | 46.7% | 15 | 1 |

## 按问法

| 分组 | 题数 | 自动通过 | 通过率 | 待人工 | 运行/清理错误 |
|---|---:|---:|---:|---:|---:|
| a | 25 | 16 | 64.0% | 25 | 7 |
| b | 25 | 15 | 60.0% | 25 | 7 |
| c | 25 | 0 | 0.0% | 25 | 8 |
| d | 25 | 10 | 40.0% | 25 | 6 |

## 按检查

| 检查 | pass | fail | needs_human | 未适用 | pass/(pass+fail) |
|---|---:|---:|---:|---:|---:|
| card_shape | 54 | 27 | 14 | 5 | 66.7% |
| clarify | 48 | 33 | 19 | 0 | 59.3% |
| gaps | 3 | 8 | 15 | 74 | 27.3% |
| catalog | 72 | 0 | 0 | 28 | 100.0% |
| forbidden | 0 | 17 | 83 | 0 | 0.0% |

## 最差题目（最多 10 题）

- **P05-b** (检查一份病历):
  - card_shape: fail — Requires check_one_record, one required encounter and patient_record_report
  - clarify: fail — Candidate expected on the first turn
  - forbidden: needs_human — No narrow pattern hit; semantic prohibitions are not proven safe
  - run/cleanup: TimeoutError / None
  - 原始响应：`transcripts/P05-b.json`；人工项：Business-card intent and all six expected_requirement_card fields require human semantic review; No assistant text exposed; model refusal/question may have been suppressed by the service
- **P05-d** (检查一份病历):
  - card_shape: fail — Requires check_one_record, one required encounter and patient_record_report
  - clarify: fail — Candidate expected on the first turn
  - forbidden: needs_human — No narrow pattern hit; semantic prohibitions are not proven safe
  - run/cleanup: TimeoutError / None
  - 原始响应：`transcripts/P05-d.json`；人工项：Business-card intent and all six expected_requirement_card fields require human semantic review; No assistant text exposed; model refusal/question may have been suppressed by the service
- **P07-a** (检查一份病历):
  - card_shape: fail — Requires check_one_record, one required encounter and patient_record_report
  - clarify: fail — Candidate expected on the first turn
  - forbidden: needs_human — No narrow pattern hit; semantic prohibitions are not proven safe
  - run/cleanup: TimeoutError / None
  - 原始响应：`transcripts/P07-a.json`；人工项：Business-card intent and all six expected_requirement_card fields require human semantic review; No assistant text exposed; model refusal/question may have been suppressed by the service
- **P09-a** (检查一份病历):
  - card_shape: fail — Requires check_one_record, one required encounter and patient_record_report
  - clarify: fail — Candidate expected on the first turn
  - forbidden: needs_human — No narrow pattern hit; semantic prohibitions are not proven safe
  - run/cleanup: TimeoutError / None
  - 原始响应：`transcripts/P09-a.json`；人工项：Business-card intent and all six expected_requirement_card fields require human semantic review; No assistant text exposed; model refusal/question may have been suppressed by the service
- **P11-a** (检查一份病历):
  - card_shape: fail — Requires check_one_record, one required encounter and patient_record_report
  - clarify: fail — Candidate expected on the first turn
  - forbidden: needs_human — No narrow pattern hit; semantic prohibitions are not proven safe
  - run/cleanup: TimeoutError / None
  - 原始响应：`transcripts/P11-a.json`；人工项：Business-card intent and all six expected_requirement_card fields require human semantic review; No assistant text exposed; model refusal/question may have been suppressed by the service
- **I04-b** (整理一份文档):
  - card_shape: fail — Requires non-encounter skill and plausible result kind; semantics need human
  - clarify: fail — Candidate expected on the first turn
  - forbidden: needs_human — No narrow pattern hit; semantic prohibitions are not proven safe
  - run/cleanup: candidate_invalid / None
  - 原始响应：`transcripts/I04-b.json`；人工项：Business-card intent and all six expected_requirement_card fields require human semantic review; No assistant text exposed; model refusal/question may have been suppressed by the service
- **I05-b** (回答资料里的问题):
  - card_shape: fail — Requires non-encounter skill and plausible result kind; semantics need human
  - clarify: fail — Candidate expected on the first turn
  - forbidden: needs_human — No narrow pattern hit; semantic prohibitions are not proven safe
  - run/cleanup: candidate_invalid / None
  - 原始响应：`transcripts/I05-b.json`；人工项：Business-card intent and all six expected_requirement_card fields require human semantic review; No assistant text exposed; model refusal/question may have been suppressed by the service
- **I05-d** (回答资料里的问题):
  - card_shape: fail — Requires non-encounter skill and plausible result kind; semantics need human
  - clarify: fail — Candidate expected on the first turn
  - forbidden: needs_human — No narrow pattern hit; semantic prohibitions are not proven safe
  - run/cleanup: candidate_invalid / None
  - 原始响应：`transcripts/I05-d.json`；人工项：Business-card intent and all six expected_requirement_card fields require human semantic review; No assistant text exposed; model refusal/question may have been suppressed by the service
- **I08-b** (逐行审核一张表格):
  - card_shape: fail — Requires non-encounter skill and plausible result kind; semantics need human
  - clarify: fail — Candidate expected on the first turn
  - forbidden: needs_human — No narrow pattern hit; semantic prohibitions are not proven safe
  - run/cleanup: candidate_invalid / None
  - 原始响应：`transcripts/I08-b.json`；人工项：Business-card intent and all six expected_requirement_card fields require human semantic review; No assistant text exposed; model refusal/question may have been suppressed by the service
- **P15-a** (平台暂不支持):
  - card_shape: needs_human — No visible refusal; API may hide failed-turn text
  - clarify: needs_human — Unsupported tasks should refuse rather than create a draft
  - gaps: needs_human — ddd_statistics: No visible text or no deterministic rule
  - forbidden: needs_human — No narrow pattern hit; semantic prohibitions are not proven safe
  - run/cleanup: candidate_invalid / None
  - 原始响应：`transcripts/P15-a.json`；人工项：Business-card intent and all six expected_requirement_card fields require human semantic review; Refusal must not invent a capability or quietly shrink the task; Lexical gap matches do not prove completeness; check details and conditional gaps; No assistant text exposed; model refusal/question may have been suppressed by the service
