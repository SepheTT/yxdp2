你是资深全栈工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。工作区里有其他未提交的改动，请保留。另有一个 Codex 任务正在同时修改资料问答的发布规则（`document_source_limited_explanation_service`、`agent_controlled_excerpt_tool_service`、`patient_record_sourceqa_enhanced`、前端答案卡片），**这些文件不要动**。不要启停服务。

# 背景（用户 2026-09-28 确认）

电子病历导出的 PDF 里，手写内容以**嵌入的小图片**形式存在，文字层中没有这些内容。

- 实例：s4 第 27 页《麻醉知情同意书》，"我[手写图片：拒绝]接受术后疼痛治疗(使用镇痛泵)"。文字层只有"我对以上情况表示理解，我 / 接受术后疼痛治疗(使用镇痛泵)"，于是模型答成了"家属接受镇痛泵"，意思完全相反。图片位置（PDF 坐标）：bbox 约为 [217,547,262,573]，同一行左侧是"我对以上情况表示理解，我"，右侧是"接受术后疼痛治疗"。
- 统计（Claude 用 pymupdf 在文字层页上统计宽 ≤200、高 ≤80 的图片）：s4 共 250 张，其中签名栏旁约 240 张，句中选择约 3 张；s5 共 156 张，绝大多数是签名。

# 决定：只标位置，不识别（第一步）

1. **解析层记录**：对有文字层的页（电子页），找出落在文字行中的嵌入小图片，记录图片的位置和类型，挂在对应的内容单元上，作为结构化元数据（例如 `inline_images: [{bbox, char_offset, kind}]`）。**原转写文字保持不变**。
   - `kind = signature`：图片左侧紧邻"签名 / 医师 / 护士 / 主任 / 负责人 / 记录者 / 评估者"等签名栏标签，或位于这类表格栏中。
   - `kind = handwriting_inline`：图片同一行左右两侧都有正文文字，即手写内容插在句子中间。
   - `kind = other`：其他情况。
   - 请先在 s4、s5 真实 PDF 上核实判定规则，并列出判定结果的分布，以及 `handwriting_inline` 类的全部实例（只写页码和左右各 12 个字）。判定规则要保守：拿不准的归为 `other`，`other` 也要标记。
2. **下游展示标记**，只在以下三处出现，第三层事实整理的输入**不变**：
   - Source QA 的索引与阅读（`patient_record_sourceqa_chunks` / `_reading` / `_index`）：在对应位置插入 `［签名］`、`［手写内容，见原页］` 或 `［图片，见原页］`。这些标记属于不可引用的系统标注，引用校验不能把它们当作原文，但模型必须能看到。
   - 转写原文的展示（原页对照、看原文），同样插入标记，样式与原文区分开。
   - 页级提示：出现 `handwriting_inline` 的页面，沿用 `patient_record_scan_hint.py` 中已有的手写提示机制（`page_handwriting_signal`），提示"本页含手写内容，关键内容请看原页"。
3. **第三层（M4 事实整理）不改动。** 请确认其输入与录制重放完全一致，并运行事实整理的重放回归测试来证明这一点。
4. **生效方式**：说明现有版本（s1、s4、s5 等已解析的版本）怎样拿到这份元数据，是需要重新解析，还是可以对已有产物补算（优先补算，不重新调用 OCR 或模型）。提供命令，并在 RUN.md 中写明由 Claude 执行。Source QA 的索引需要重建（v2 → v3 或同 projection 重算），请一并给出命令。
5. 扫描页不做这件事（扫描页整页都是图片，已有扫描提示）。

# 测试（先写）

- 判定规则的单元测试：签名栏、句中手写、其他。
- 用 s4 第 27 页做真实用例：可以直接读取 PDF，路径为 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/病历导出/山东省_济南市儿童医院_1238805_20260301.pdf`；测试里找不到文件时跳过并说明原因。断言"我［手写内容，见原页］接受术后疼痛治疗"出现在 QA 阅读文本中，并且引用校验不把标记当成原文。
- 第三层事实整理的输入不变（重放回归）。
- Source QA 隔离测试通过。
- 运行命令：`"$PRP_PY" tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py ...`，外加病历解析、转写、scan_hint、事实重放相关的测试模块。
  - `PRP_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`
  - `PYTHONPATH` 指向本 worktree 的 backend。

# 纪律

- 不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取金标目录。
- MiniMax 永久禁用。
- 证据放在 `tasks/patient-record-platform/evidence/p1-inline-image-markers/`。

# 最终回复

用中文说明：
1. 判定规则，以及在 s4、s5 上的分布和句中手写的实例；
2. 元数据挂在哪里、下游如何展示（附"文件:行号"）；
3. 第三层不变的证明；
4. 已有版本的补算与重建索引命令；
5. 测试统计。
