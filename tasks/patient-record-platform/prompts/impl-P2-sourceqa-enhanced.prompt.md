你是资深全栈工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。工作区里有 Source QA 试验和 fix1–fix6 的未提交改动（fix6 做到一半被中止）。开发环境正在运行，不要启停服务。

# 用户决定（2026-09-28，已写入决策记录 C 节"试验中途结论与决定"）

1. **发布方式与原资料问答保持一致。** 撤掉病历版的逐行发布门禁（fix1、fix3、fix4、fix5、fix6 在 `patient_record_sourceqa_service.publication()` 里加的逐行引用、继承、逐字核对、单位、空白格、按对象限定语、"未找到"等规则）。改为原资料问答的做法：只校验引用编号真实有效，并做名称检查；正文整段发布。见 `source_qa_service.finish`、`source_qa_contract.parse_answer`、`name_citation_outcome`。
2. **接入原增强模式（enhanced）的独立语义核验。** 其中每一个模型步骤都**精确固定为 qwen3.8-27b**。
3. **不分流。** 所有题目都走资料问答。

保留不变的部分：
- fix2 的按文书切片索引、同文书阅读展开；
- 重排模型预热；
- 检索时限 30 秒、总时限上限 300 秒这两个环境变量；
- 扫描页引用的提示（只做展示，不拦截）；
- 病历隔离与权限。

# 第一步：读懂增强模式，写设计（`evidence/p2-sourceqa-enhanced/DESIGN.md`，附"文件:行号"）

- 原资料问答的 enhanced 版本具体包含哪些步骤，包括能否作答判断、语义核验、核验不通过时的修订，以及修订失败时的说明（PR #572 相关）。
- 每一步调用哪个 task_name，thinking 如何设置，失败语义是什么，核验结果如何展示。
- 当前开发环境的路由：`document_rag_answerability → deepseek-v4-flash`，`default_agent_turn_v1` 未配置路由。病历这条链路必须通过病历专用的 `resolve_target` 或运行时指定，把**所有步骤**固定为 qwen3.8-27b。不修改全局路由，也不影响知识库资料问答。MiniMax 永久禁用。
- thinking 的设置沿用增强模式各步骤在主系统中的现有配置。如果没有明确配置，报告出来，由 Claude 决定，**不要自己猜**。
- 增强模式的预算和时限，与 300 秒总上限之间有没有冲突。

# 第二步：实现

- 病历问答引擎 `source_qa` 改走 enhanced。
- 移除 fix1、fix3–fix6 的逐行发布逻辑及其测试（包括 `test_patient_record_sourceqa_fix4.py`、`fix5`、`fix6`，以及 trial 测试中相关的部分），不保留死代码。
  - fix2 的切片和阅读测试保留。
  - `republish.py` 和评分脚本的继承逻辑一并清理：评分按整段正文计算，引用只用来追溯出处。
- 结果中需要包含：答案正文、逐条引用（页码、文书名、原文摘录、看原页）、语义核验结论及修订说明、扫描提示、使用的模型和各步 thinking 设置、各步耗时。落库后前端能展示。
- 前端 `PatientRecordAnswer.tsx`：展示语义核验结论（沿用 chat 资料问答增强模式的展示方式，能复用组件就复用）。

# 测试（先写）

- 所有模型步骤都固定为 qwen3.8-27b，知识库路由不受影响。
- 正文整段发布，只校验引用编号；无效编号仍按原资料问答的方式处理。
- 语义核验的通过、不通过、修订、修订失败四条路径。
- 隔离测试全部保持通过。
- 默认开关关闭时，六步流程不受影响。
- 运行命令：`"$PRP_PY" tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py backend.tests.unit.test_patient_record_sourceqa_isolation backend.tests.unit.test_patient_record_sourceqa_trial`，外加改动涉及的其他测试。其中 PRP_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python，PYTHONPATH 指向本 worktree 的 backend。前端跑病历相关测试和 typecheck。

# 纪律

- 不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取 `~/.yxdp2/prp-phase2-gold/`。
- MiniMax 永久禁用。
- 证据放到 `tasks/patient-record-platform/evidence/p2-sourceqa-enhanced/`。
- 写 `RUN.md`，列出需要 Claude 执行的步骤：重启、确认索引仍为 v2 且可用，以及 24 道电子题 × 2 次的运行命令。结果输出目录为 `evidence/p2-sourceqa-enhanced/results/`；`run-dev6.mjs` 需要支持只跑 Q01–Q24，可以加参数 `electronic`。

# 最终回复

用中文说明：
1. 增强模式的步骤与模型固定方式（附"文件:行号"）；
2. 撤掉了哪些门禁；
3. 需要 Claude 决定的事项，例如 thinking 设置；
4. 测试统计；
5. Claude 的运行步骤。
