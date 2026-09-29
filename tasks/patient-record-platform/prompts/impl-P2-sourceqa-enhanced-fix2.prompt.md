你是资深后端工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。工作区里有增强试验和 fix1 的未提交改动，请保留。不要启停服务。

# 真实运行结果（fix1 之后，Q10）

- answerability 成功，耗时 26.9 秒；generation 完成，耗时 21.6 秒。
- 语义核验失败，报错 `ValueError:source_qa_input_capacity_exceeded`，正文没有发布，状态为 failed。
- runner 报错 `Invalid per-step model audit`：generation 这一步的 status 为 None。

# 要求

1. **核验输入对齐主线的增强核验。**
   - 先核实主线增强模式送给审核模型的 evidence 是哪些单元（例如只送答案实际引用的单元，还是整个 workset），附"文件:行号"（参考 `document_source_limited_explanation_service` 以及资料问答增强模式构建审核输入的位置）。
   - 病历这边照做。如果主线只送被引用的单元，那么 `Enhanced.assess` 的 evidence 也只包含答案 `source_ids` 引用到的单元。
   - 如果按主线口径仍然超过 `max_input_bytes`，照主线的处理方式办（例如报告容量不足、不发布）。不要私自截断原文，也不要调高上限；如果主线有既定做法，就照做，并写明依据。
2. **generation 步骤的审计。**
   - 每一步（answerability、generation、semantic_review、revision、semantic_recheck）都要有完整的 `status`（completed / failed）、`model`、`thinking`、`thinking_source` 和耗时。
   - 请核实 generation 步骤的 status 为什么是 None，并修复。
   - runner（`run-dev6.mjs`）中 `EXPECT_ENHANCED` 的校验要与实际字段一致。
3. **测试（先写）**
   - 审核输入只包含主线口径的单元；
   - 容量超限时的行为与主线一致；
   - 五个步骤的审计字段完整；
   - runner 的校验逻辑。
   - 运行命令同 fix1：`offline_tests.py` 加改动涉及的测试。

# 纪律

- 不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取金标目录。
- MiniMax 永久禁用。
- 证据放到 `evidence/p2-sourceqa-enhanced/fix2/`。

# 最终回复

用中文说明：
- 主线审核输入的口径（附"文件:行号"）；
- 改动点；
- 测试统计。
