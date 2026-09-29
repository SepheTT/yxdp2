你是资深后端工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。工作区中有未提交的改动，请保留。不要启停服务。

# 真实运行结果（fix4 之后）

- **Q10**：审核结果为 `support=partial`、`answer_support=direct`，5 个段落依次为 supported、supported、supported、unsupported、supported。唯一的 unsupported 段落是 segment-4，原因是把"氢化泼尼松静点"归到了"麻醉中用药"，而原文只出现在备注栏。审核给出的 issue 具体、合理。但按 fix3 的规则"存在 unsupported 段落就不发布"，整题未发布，其余 4 个正确段落也一起丢失。
- **Q18**：`semantic_review` 失败，`invalid_reason=candidate_hash_mismatch`。模型抄回的 64 位哈希错了一位。

# Claude 更正的规则（与用户选择 B 时的说法一致，取代 fix2/fix3 中"unsupported/conflict 一律不发布"的写法）

判定依据按优先级从高到低：

1. 旧规则（HEAD 版的 `review_allows_publication`）允许发布的结果：原样发布，结果为 `verified`。这一条不变。
2. 整体 `support_assessment` 为 `unsupported` 或 `conflict`，或 `applicability_boundary=overreaches_source_scope`，或审核无效：不发布（`withheld`）。这一条不变。
3. 其余情况，即整体为 `partial`，或逐段结果中存在非 supported 的段落：**发布，结果为 `published_with_notice`**，并按段落处理：
   - `supported` 段落：正常发布。
   - `unsupported` 或 `unknown` 段落：**保留在正文中**，在段落旁就近标注"未经核实：<审核给出的 reason>"。
   - `conflict` 段落：**从正文中移除**，放入问题列表，写明"与原文矛盾，未显示：<reason>"。
   - 如果移除之后正文中已经没有 supported 段落，按 `withheld` 处理。
4. 修订流程不变：先修订一次，修订后按上面的规则判定。

**适用范围**：主系统 chat 的增强资料问答和病历问答，与 B 的决定一致。请检查主系统 chat 的结果卡片与病历答案卡片，两处都要支持就近标注，以及 conflict 段落的移除与列出。

# 哈希回传（只改病历侧，主线不动）

在病历增强审核中，`candidate_hash` 和 `evidence_hash` 改为**由服务端在同一次调用里直接绑定**：服务端知道本次送审的是哪一份 candidate 和 evidence。模型返回的这两个字段忽略；如果模型根本没有返回这两个字段，也不算错误。之后仍然调用主线的 `_validated_review`，传入服务端绑定的值。

请在代码注释和报告中说明理由：一次同步调用里只有一份候选，由模型回显哈希不会增加任何安全性。主线的 `document_source_quote` 工具协议不做改动。

# 测试（先写）

- Q10 形态：5 段中 1 段 unsupported → `published_with_notice`，该段保留并带就近标注，其余段落正常发布。
- conflict 段落被移除并进入问题列表；全部段落都是 conflict → `withheld`。
- 整体为 `unsupported`、`conflict` 或越界 → `withheld`。
- 旧规则允许发布的情况 → `verified`，发布结构与 HEAD 完全一致。
- 病历审核在模型回显哈希错误或缺失时仍能通过，服务端绑定的是正确值。
- 主系统 chat 的相关模块：按 fix3 的 `affected-modules` 清单全部重跑，结果与 fix4 一致（fix2/fix3 中与新规则冲突的测试如需修改，只能改本任务新增或修改过的测试；**HEAD 中原有的测试不改**，有冲突就列出来）。
- 前端就近标注和 conflict 列表的测试，以及 typecheck。
- 运行 `offline_tests.py` 和病历相关模块。

# 纪律

不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取金标目录。证据放在 `tasks/patient-record-platform/evidence/p2-partial-publish/fix5/`。

# 最终回复

用中文说明：
- 规则实现（附"文件:行号"）；
- 主系统与病历两侧的展示；
- 哈希绑定；
- 与 HEAD 测试的冲突（如有）；
- 测试统计。
