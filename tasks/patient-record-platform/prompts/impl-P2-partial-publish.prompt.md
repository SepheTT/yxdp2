你是资深全栈工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。工作区中有增强试验的未提交改动，请保留。不要启停服务。

# 用户决定（2026-09-28，选项 B）

资料问答增强模式的发布规则调整为"标注后发布"。**主系统 chat 的资料问答增强模式与病历问答同时生效**（用户选择的是 B，而不是"只改病历"的 C）。

- 现状：`backend/app/services/document_source_limited_explanation_service.py:1432` 的 `review_allows_publication` 要求 `support_assessment == complete` 且所有段落都是 supported，否则不发布正文。
- 病历试验中，48 次运行有 6 次因为审核给出 partial 而没有发布，数据见 `evidence/p2-sourceqa-enhanced/RESULTS.md`。这几次的段落审核都是 supported，只是整体评为 partial。

新规则：
1. **complete**：与现状相同，正常发布。
2. **partial**（包括整体 partial、answer_support partial、task_completeness partial 等，完整条件由你根据现有字段梳理）：**照常发布正文**，同时醒目标注"部分内容未经核实"，并列出审核指出的问题：哪一段、为什么、缺什么依据。如果审核判定某段为 unsupported 或 conflict，该段在正文中就近标注，**不得删除，也不得伪装成已核实**。
3. **unsupported / conflict / 整体无依据 / 审核输出无效 / 超出适用范围（overreaches_source_scope）**：维持现状，不发布，并给出原因。
4. **修订流程**：partial 时仍先尝试修订一次。修订后审核为 complete，就正常发布；仍为 partial，就按第 2 条标注后发布。

# 要求

- 先梳理 `review_allows_publication` 的所有调用点，逐一说明它们在新规则下的行为，写入 `evidence/p2-partial-publish/DESIGN.md`，附"文件:行号"。已知调用点：
  - `agent_controlled_excerpt_tool_service.py` 约第 4906、4931 行；
  - `document_source_limited_explanation_service.py` 约第 1498、1786 行；
  - `patient_record_sourceqa_enhanced.py`。
- 建议保留 `review_allows_publication` 的原语义（"可作为已核实内容发布"），另外新增一个判定，例如 `review_publication_outcome`，返回 `verified`、`published_with_notice` 或 `withheld`，不改变其他依赖原函数的地方的含义。如果有更好的做法，请说明理由。
- 结果和回执中记录 `publication_outcome` 以及标注内容（问题列表）。
- 前端展示：
  - chat 资料问答增强模式的答案卡片，和病历答案卡片（`PatientRecordAnswer.tsx`），都要有醒目的"部分内容未经核实"区块和问题列表；
  - 被判为 unsupported 或 conflict 的段落，要在该段旁边就近标记；
  - 刷新页面或断线重连后，历史记录要能回显上述内容。
- 审核输出无效时（例如 `limited_explanation_answer_support_invalid`），维持"不发布"，**不得**当作 partial 处理。
- 测试（先写）：
  - 三类结果各自的发布行为；
  - 修订路径；
  - 就近标注；
  - 审核无效时不发布；
  - 知识库 chat 资料问答的原有测试全部通过（行为变化只限于 partial 这一类）；
  - 病历隔离测试通过；
  - 前端测试和 typecheck 通过。
- 需要运行的测试：改动涉及的后端测试、`offline_tests.py`，以及资料问答和增强模式相关的测试模块。

# 纪律

- 不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取金标目录。
- MiniMax 永久禁用。
- 证据放在 `tasks/patient-record-platform/evidence/p2-partial-publish/`。

# 最终回复

用中文说明：
- 调用点梳理；
- 新判定规则；
- 主系统 chat 的行为变化范围；
- 前端展示；
- 测试统计；
- 需要 Claude 用真实环境验证的步骤。
