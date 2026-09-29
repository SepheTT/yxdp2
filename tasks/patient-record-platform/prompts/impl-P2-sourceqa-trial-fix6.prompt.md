你是资深后端工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。工作区里有 Source QA 试验及 fix1–fix5 的改动，均未提交，请保留。不要启停服务。

# Claude 的决定（针对 fix5 报告中的待定问题）

1. **允许末尾引用向上覆盖。**
   - 适用条件：在一个段落块中（沿用 fix5 的块边界：Markdown 标题，或连续两个空行），块内有若干行没有自带引用，而**块内唯一的有效引用出现在这些行之后**。
   - 此时，这些行继承该引用。
   - 如果块内在这些行的上方已经有引用，仍然优先使用上方的引用（fix5 规则不变）。
   - 如果块内有多个引用，向上覆盖只延伸到上一个带引用的行为止。
   - 每一行仍然独立核对：原文逐字、数值、单位、按对象的限定语、"未找到"规则。
   - 不属于任何带引用块的内容，仍然拒绝。
2. **表格单元格中的引用。**
   - fix5 报告称，Q15、Q16、Q22 中引用写在表格单元格里（例如行末单元格为 `[S2]`，或引用写在某一格内容之后），导致出现结构性缺口。
   - 处理规则：一行表格数据只要在任一单元格中出现有效引用，这一整行就使用该引用来核对。表头行和分隔行的规则保持 fix1 不变。
   - 请先用回放数据核实 fix5 报告所说的缺口具体是什么情况，再动手修改。

# 数据

原始记录在仓库外：`/Users/ryan/.yxdp2/prp-sourceqa-replays/`，文件为 `QNN-r1.json` 和 `QNN-r2.json`，共 48 份。
- 只能读取，不得复制进仓库。
- 证据里只写统计和短摘录，每条不超过 60 字。

# 要求

- 先写测试，然后修改代码：
  - 向上覆盖的正例和反例：有错误药名、数值、诊断或限定语丢失的行，必须拒绝；
  - 单元格内引用的正例和反例；
  - 同时保持 fix1–fix5 的全部测试通过。
- 用 `republish.py` 重新发布全部 48 份记录，输出到 `/Users/ryan/.yxdp2/prp-sourceqa-replays/fix6-republished/`。
- 在报告中给出：
  - 48 份记录在 fix5 与 fix6 之间的对比：正文行数、各类缺口计数；
  - Q18、Q15、Q16、Q22 的变化；
  - 仍然被拒绝的大段内容，逐条说明原因，并判断是"真拦截"还是"误伤"。
- 测试命令：`"$PRP_PY" tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py backend.tests.unit.test_patient_record_sourceqa_isolation backend.tests.unit.test_patient_record_sourceqa_trial`，再加上本次改动涉及的其他测试。
  - `PRP_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`
  - `PYTHONPATH` 设为本 worktree 的 `backend`。
- `evaluation/phase2/prescore.py` 的 `answer_facts` 要同步本次的继承规则。

# 纪律

- 不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取 `~/.yxdp2/prp-phase2-gold/`。
- MiniMax 永久禁用。
- 证据放在 `tasks/patient-record-platform/evidence/p2-sourceqa-trial/fix6/`，不得包含病历的长段原文。

# 最终回复

用中文说明：
- 规则；
- 48 份记录的对比；
- 仍然被拒绝的内容及原因；
- 测试统计。
