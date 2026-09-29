你是资深全栈工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-mergecheck`。这是一个临时 worktree，状态为 detached HEAD，指向病历分支 `feat/patient-record-center-phase1` 的 `3148aa6a1`。其中已执行 `git merge --no-commit --no-ff origin/main`（origin/main 为 `2e98557c2`），合并尚未完成。**不要 commit，不要 push，不要切换分支，不要启停服务。**

# 背景

病历分支自分叉点 `de0909995` 起有 53 个提交，main 已经前进了 10 个提交（#574–#580，均与资料问答或文档检索相关）。本次任务要做两件事：解决冲突，并**确认合并不会让任何一方已有的能力退化**。

git 已标出的冲突文件：
- `backend/app/services/document_retrieval_gateway.py`
- `backend/app/services/source_qa_service.py`（3 处冲突）

两边都改过、git 已自动合并、需要做语义复核的文件：
- `backend/app/api/v1/chat.py`
- `backend/app/retrieval/pg_fts.py`（main 侧 +133/-39，来自 #579 的词法评分与嵌套检索时限；病历侧新增了 `patient_record` scope）
- `backend/app/services/document_dual_layer_rag_service.py`
- `backend/app/services/document_source_limited_explanation_service.py`（main 侧：#577/#578 的图中文字视图；病历侧：B 方案"部分有依据标注后发布"、`review_publication_outcome`）
- `backend/app/services/general_task_service.py`
- `frontend/src/components/chat/DocumentGroundedAnswer.tsx`
- `frontend/src/lib/document-grounded-chat.ts`

# 要求

1. **解决冲突，两边的意图都要保留：**
   - `document_retrieval_gateway.search`：病历分支的早返回（`authorization_context.kind == "patient_record"`）和 main 新增的 `retrieval_trace` 都保留。请确认病历的早返回放在 main 新增的时限、trace 逻辑之前是否合理，并说明理由。
   - `source_qa_service.retrieve`：main 把它拆成了 `retrieve`（分阶段预算外层）和 `_retrieve`。请决定病历分支（`frozen["patient_record_context"]` → `patient_record_sourceqa_reading.retrieve`）放在哪一层，并写明理由。要求：(a) 知识库路径的行为与 main 完全一致；(b) 病历路径的行为与病历分支 HEAD 一致，除非 main 的新阶段预算对病历也更合理，这种情况要单独列出，交给 Claude 决定。
   - 生成输入：main 新增了 `generation_messages(...)`（#580，限制并压缩模型输入）。病历分支的增强模式在 payload 中加入了 `answerability`（以及 `input_bytes` 等）。请把 `answerability` 并入 `generation_messages`（例如作为可选参数），保证增强模式不会静默丢掉它。同时核实 #580 的压缩逻辑对病历 sources 是否适用：病历单元带有 `table_header_context`、`system_annotations`、手写标记等字段，要确认这些字段不会被压缩掉或截断，也不会导致超限。如果 #580 会改变病历模型实际看到的内容，逐项列出。
   - 补查（lookup）检索调用：同时保留病历侧的 `elapsed_seconds` 计时和 main 新增的 `supplement=True` 参数。
2. **自动合并文件的语义复核**：逐个文件对比三方（分叉点、main、病历分支）的改动，判断是否存在"两边各自合理、合在一起出错"的情况，重点检查：
   - `pg_fts`：病历 scope 的过滤条件（精确到 doc / run / projection 三元组）在 main 新的评分和时限代码中是否仍然生效，有没有任何路径会让病历内容进入知识库检索，或者让病历检索绕过过滤条件；
   - #579 的嵌套时限与病历侧 `PATIENT_RECORD_SOURCEQA_RETRIEVAL_DEADLINE_SECONDS` 覆盖之间的相互影响；
   - limited explanation：图中文字视图与 B 方案的发布判定 / 就近标注能否共存，`figure_text` 段落是否会被 `review_publication_outcome` 错误处理；
   - 前端 `DocumentGroundedAnswer` 与 `document-grounded-chat.ts`：B 方案的提示与 main 的改动能否共存。
3. **测试（可离线运行的部分）**：
   - main 新增或修改的测试模块（`git diff --name-only de0909995 origin/main -- backend/tests frontend/src`）全部跑一遍；
   - 病历分支的病历模块，加上 `tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py`，以及 fix3 的 `affected-modules` 清单（在 `tasks/patient-record-platform/evidence/p2-partial-publish/fix3/affected-modules.txt`）；
   - 前端相关测试和 typecheck；
   - 运行方式：`PYTHONPYCACHEPREFIX=/tmp/pycache-mergecheck PYTHONPATH=$PWD/backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.<module>`；
   - 需要数据库或端口的测试写明原因后跳过，Claude 会在沙箱外跑全量测试。
4. **产出** `MERGE-ANALYSIS.md`（放在本 worktree 根目录，不要 commit），内容包括：
   - 每处冲突的解决方式和理由；
   - 每个自动合并文件的复核结论；
   - 发现的潜在退化（知识库侧、病历侧分别列出），以及已修复 / 需 Claude 决定的事项；
   - 测试统计。

# 纪律

- 不调用真实模型，不连接数据库，不读 `.env`，不读取 `~/.yxdp2/prp-phase2-gold/`。
- MiniMax 永久禁用。
- 修复只限于让合并正确，不做额外的功能改动。

# 最终回复

用中文说明：冲突的解决方式、语义复核的结论、潜在退化，以及测试统计。
