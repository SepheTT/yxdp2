你是资深后端工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。工作区里有未提交的改动，请保留。不要启停服务。

# 真实运行失败（fix3 之后，qwen3.8-27b）

- Q10：核验失败，报错 `semantic_review: ValueError: limited_explanation_review_invalid`，正文未发布。
- Q18：修订后重新核验失败，报错同样是 `limited_explanation_review_invalid`。首次核验结果为 support=partial，三个段落的 verdict 分别为 supported、supported、unknown。

同样两题在 partial-publish 改动之前（候选答案还是整段 1 个 segment 时）的状态是：
- Q10 核验通过；
- Q18 报 partial 并被拒绝，但没有报 invalid。

也就是说，**分段之后出现了新的无效情况**。

两题的运行状态已导出到仓库外（只读，不得复制进仓库）：

- `/Users/ryan/.yxdp2/prp-sourceqa-replays/Q10-smoke5-state.json`
- `/Users/ryan/.yxdp2/prp-sourceqa-replays/Q18-smoke5-state.json`

文件内容包括：`question`、`attempts`（含生成的原始答案）、`sources`、`enhanced`。**注意：这里面没有核验模型的原始输出。**

# 要求

1. **诊断手段**
   - 核验步骤（semantic_review / semantic_recheck）在 `_validated_review` 或 issues 校验失败时，要在该 step 中保存：
     - `raw_excerpt`：核验模型原始 JSON 的前 3000 字；
     - `invalid_reason`：具体没通过的是哪一条校验。
   - 为了给出具体原因，可以给 `document_source_limited_explanation_service` 中每个 `raise ValueError("limited_explanation_review_invalid")` 加上内部原因码，例如用异常属性或子类携带原因。但**对外的错误码必须保持不变**，不能影响主线测试。
2. **静态复现**
   - 用两份 state 中最终生成的答案，按 `patient_record_sourceqa_enhanced.assess` 当前的分段逻辑（第 170–190 行）生成 candidate。
   - 对照 `_validated_segment_reviews` 及其他各条校验，找出分段后可能必然失败或容易失败的条件，并在报告中写明，附"文件:行号"。可能的方向包括：没有引用的段落（`evidence_unit_refs` 为空）、段落数与模型返回的条数不一致、`evidence_refs` 超出该段的引用范围等。
3. **修复**：对齐主线的分段约定。
   - 主线 limited explanation 构建 candidate segments 时，没有引用的文字（标题、总结句）是怎么处理的？请先核实并附"文件:行号"，然后在病历这边照做。
   - 不得放宽 `_validated_review` 本身，也不得修改主线行为。
4. **测试（先写）**
   - 用两份真实答案的分段结果做断言：分段结果满足主线校验的前置条件。
   - 覆盖以下情形的行为：没有引用的段落、多段落、模型少返回或多返回段落。
   - 诊断字段写入 step。
   - 主线相关模块（沿用 fix3 的 affected-modules 清单）全部重跑，结果与 fix3 报告一致。
   - 运行 `offline_tests.py` 和病历相关模块。

# 纪律

- 不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取金标目录。
- 证据放在 `tasks/patient-record-platform/evidence/p2-partial-publish/fix4/`（注意是 `tasks/` 下的这个路径；fix3 把证据误放到了仓库根目录的 `evidence/`，请顺手把它移回 `tasks/patient-record-platform/evidence/p2-partial-publish/fix3/`）。

# 最终回复

用中文说明：
- 静态复现的结论；
- 主线的分段约定；
- 修复内容；
- 诊断字段；
- 测试统计。
