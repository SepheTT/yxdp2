你是资深后端工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`，工作区中有未提交的改动，请保留，不要启停服务。

# 真实运行结果（degrade 改动之后，24 题 × 2）

48 次全部发布，没有 `withheld`，但其中 13 次是 `unverified_with_notice`。Q05、Q07、Q10、Q24 这 4 道题两次都是 `unverified_with_notice`，Q20 r2 也是。这些运行的回执里都是：

    review_failures: ValueError:patient_record_review_reference_capacity_unavailable（重试也一样）

而且根本没有发起核验调用。原因是候选切段违反了每段最多 4 个引用（或字数上限）的约束，降级为"整篇一段"之后引用只会更多，所以必然超限。**这个降级路径本身是走不通的。**

另外 3 次核验失败的原因是 issues 校验不通过：`issue_targets_supported_segment`（Q08 r1、Q14 r2）和 `issue_segment_duplicate`（Q13 r2）。

完整答案正文已保存在 `tasks/patient-record-platform/evidence/p2-sourceqa-degrade/results/QNN-rK.json` 的 `result.result.answer_body` 中（发布的就是完整答案）。可以直接用它离线复现切段。

# 要求

1. **切段必须保证每段都能送审。** 修改 `_candidate_from_answer_body` 的降级顺序：
   - 先按小节、段落、行、句切分，每段引用数 ≤ `MAX_EVIDENCE_REFS_PER_SEGMENT`，字数 ≤ `MAX_SEGMENT_CHARS`；
   - 仍然超限的块，**按引用出现的位置切开**，使每块最多包含 4 个引用；每块的 `evidence_unit_refs` 只取块内实际出现的引用，没有引用的块沿用最近一个引导句的引用；
   - 仍然超长的块，按字数硬切，切在句号、分号、逗号或换行处，找不到时直接按字数切；
   - **取消"整篇一段"这条降级路径**，除非整篇本来就满足约束。
   - 段数如果超过主线的上限（请核实 `MAX_SEGMENTS` 之类的常量，附"文件:行号"），把相邻的小段合并，合并时不超过引用和字数上限。如果合并后仍然超过段数上限，那么只有这一种情况允许走 `unverified_with_notice`，并记录具体原因。
2. **issues 校验失败不应导致整次核验作废。** 模型给出的 issue 如果指向一个 supported 段落（`issue_targets_supported_segment`），或者重复（`issue_segment_duplicate`），处理方式如下：
   - 丢弃这条不合规的 issue，并记入诊断；
   - 其余核验结论照常使用；
   - 只有核验主体（`_validated_review`）无效时，才走重试和 `unverified_with_notice`。
   - 注意：丢弃 issue 不能改变任何段落的 verdict。
3. **离线复现**：用 Q05 r1/r2、Q07、Q10、Q24、Q20 r2 的 `answer_body`，对比修改前后的结果，列出每题的段数、各段引用数和字数，确认修改后都满足约束。报告里只写统计数字，以及每条不超过 60 字的摘录。
4. **测试（先写）**：
   - 上述真实形态；
   - 引用密集的单行；
   - 超长单句；
   - 段数超过上限；
   - issue 指向 supported 段落以及 issue 重复的情况：丢弃 issue 后核验仍有效。
   - 回归：114 个模块加 `offline_tests.py`，结果与 degrade 报告一致。

# 纪律

不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取金标目录。证据放在 `tasks/patient-record-platform/evidence/p2-sourceqa-degrade/fix1/`。

# 最终回复

用中文说明：切段降级顺序、issue 的处理方式、复现结果、测试统计。
