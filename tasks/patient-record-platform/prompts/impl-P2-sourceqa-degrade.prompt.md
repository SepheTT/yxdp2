你是资深全栈工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`，HEAD 为 `e2890ae58`（已提交）。不要启停服务。

# 背景（用户 2026-09-29 确认，见决策记录 C 节"失败时降级，不整题失败"）

病历问答使用的是增强 Source QA 链路（`backend/app/services/patient_record_sourceqa_enhanced.py`、`patient_record_sourceqa_service.py`）。最终一轮 24 题 × 2 共 48 次运行，有 9 次整题没有发布，原因全部是 27B 的输出格式没有通过某个严格步骤，而不是答错：

- **能否作答判断（answerability）输出不合格**，共 4 次（Q03 r2、Q19 ×2、Q22 r1）。都是长清单题：`resolved_claims` 条目过多，两次 `structured_output_invalid`，于是整题失败。
- **切段失败**：Q08 两次都报 `limited_explanation_candidate_invalid`（单行超长，或单行引用超过 4 个）。
- **核验结果被拒或无效**：Q09 r1、Q13 两次（例如 `issue_targets_supported_segment`）。
- 另有 Q11 r2：答案采用"加粗小标题 + 列表"的写法，列表没有并入带引用的引导段落，被当作 `untrusted_draft_remarks` 删掉，19 项内容全部丢失。

结果证据：`tasks/patient-record-platform/evidence/p2-sourceqa-final/results/`。

# 用户决定：失败时降级（只改病历问答，主系统 chat 不动）

1. **能否作答判断只作参考**：这一步失败（包括格式无效、超时）时，记录 `answerability: skipped（原因）`，继续生成和核验，不再让整题失败。请核实 answerability 的结果在后续被用于哪些地方（例如 `disposition`、澄清问题），说明跳过之后这些地方用什么默认值，默认值必须保守。
2. **切段不删内容**：
   - 没有引用的行，包括小标题、列表、表格、说明句，**并入同一小节内最近一个带引用的段落**。优先并入前一个段落；如果前面没有，就并入后一个。小节以 Markdown 标题或连续两个空行为界。
   - 单行引用超过上限，或单段超长时，**按句子或行切分**，每一块继承原段落的引用；实在切不开，就把**整篇答案作为一个段落**送去核验，不再报 `candidate_invalid`。
   - 整篇作为一段时，如果主线校验的引用数量上限仍然不满足，按第 3 条"核验无法进行"处理，即标注后发布。
   - 发布的正文必须是**完整答案**，不得静默删减内容。
3. **核验不可用时标注后发布**：核验调用失败、输出无效、issues 校验失败时，先**重试一次**。仍然失败的，发布完整答案，并设置：
   - `publication_outcome = unverified_with_notice`（新增状态）；
   - 在答案卡片顶部醒目提示："本答案未经独立核验，请对照原文与原页"；
   - 保留引用与"看原页"；
   - 手写就近提示照常显示；
   - 回执中记录失败原因。
4. **仍然不发布的情况**：核验**有效**并且明确判定整体 `unsupported`、`conflict`、越界，或者全部段落都是 `conflict`。这一点与现行规则相同。
5. **修订流程不变**：修订失败时，发布修订前的版本并标注；如果修订前的版本已有核验结论，按该结论的规则处理。

# 要求

- **先写测试**，至少覆盖：
  - answerability 失败时跳过；
  - Q11 形态（加粗小标题 + 列表）的无引用内容并入，内容不丢；
  - Q08 形态（单行引用多于 4 个，或单段超长）按切分或整篇降级处理；
  - 核验无效时重试一次后标注发布；
  - 核验有效且判定 unsupported、conflict 时仍不发布；
  - 前端展示 `unverified_with_notice` 的醒目提示，历史记录能回显。
- 离线回放：用仓库外的 `/Users/ryan/.yxdp2/prp-sourceqa-replays/` 中已有的数据，以及 `evidence/p2-sourceqa-final/results` 里已保存的正文，对切段逻辑做回放。列出 Q08、Q11 切段前后的段数与字数（每条摘录不超过 60 字）。
- 回归：沿用 fix5 的 114 个模块加 `offline_tests.py`，结果与 `evidence/p2-sourceqa-enhanced/fix4` 保持一致；主系统相关模块不得出现新增失败。
- 前端测试与 typecheck 通过。

# 纪律

- 不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取金标目录。
- MiniMax 永久禁用。
- 证据放在 `tasks/patient-record-platform/evidence/p2-sourceqa-degrade/`。

# 最终回复

用中文说明：
- 三条降级规则的实现（附"文件:行号"）；
- answerability 跳过后使用的默认值；
- Q08、Q11 的回放结果；
- 测试统计。
