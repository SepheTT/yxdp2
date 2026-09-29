你是资深全栈工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。工作区里有 Source QA 试验和 fix1 的改动，尚未提交，请保留。**Claude 正在用开发环境跑第二轮试验，不要启停服务。**

# 背景（用户 2026-09-28 确认）

Source QA 试验第一轮 30 题的结果远差于现有的六步流程。Claude 对照原文找到了两个主要根因，都出在索引切片方式上，而不在资料问答本身：

1. **只读到标题，没读到内容。** 当前 `patient_record_sourceqa_index.page_units`（`backend/app/services/patient_record_sourceqa_index.py:53`）把每个物理单元单独切成一片。"长期医嘱单"、"姓名"、"科"、"第 1 页"这类只有几个字的片段也各占一个候选名额，重排后排在前面，真正的数据表反而没有被读取。实例：Q19 只答出"读到长期医嘱单标题"；Q06 第一轮只读到"血氧饱和度监测记录单"标题。
2. **文书身份丢失，导致张冠李戴。** 每个片段的 `doc_title` 都是"病历第 1 版"，片段里没有文书名。实例：Q03 把第 29 页**临时医嘱单**的表格（含执行时间列）当成了长期医嘱，理由是模型把第 28 页"长期医嘱单"的标题引用 [S2] 套到了第 29 页的表格 [S1] 上。每条引用都能逐字核对通过，但答案是错的。真正的长期医嘱在第 28 页，共 13 条。

阶段 1 已经有第二层"文书切分"：每份病历都知道哪一页到哪一页属于哪种文书、叫什么名字。见 `backend/app/services/patient_record_structure.py` 和 `patient_record_structure_storage.py`，以及 `patient_record_structures` 表。试验索引没有用上这一层。

# 目标

改成**按文书切片**，沿用资料问答"检索子片段、阅读父级"的原有结构，把"父级"换成"文书"。

# 第一步：先核实，写进 `evidence/p2-sourceqa-trial/fix2/DESIGN.md`，附"文件:行号"

- 第二层文书切分的数据结构：文书 ID、文书类型、标题、页码范围，是否能精确到单元，跨页文书如何表示。
- 资料问答在哪些地方使用 `doc_title` / `document_title`：
  - 重排文本 `_rerank_text`（`document_dual_layer_rag_service.py` 约第 921 行，已经把 `doc_title` 拼进重排文本）；
  - 送给模型的 `document_title`；
  - **名称与引用一致性检查**（`source_qa_service.name_citation_outcome`）。
- 请确认：文书名正确之后，Q03 中"长期医嘱单[S1]"而 S1 实为临时医嘱单这种情况，名称检查能否拦截，或者能否触发一次改正。如果不能，说明原因。

# 第二步：实现

1. **片段 = 同一份文书、同一页内的连续单元合并。**
   - 目标长度约 600 到 1500 字。超长表格按行拆分，但每个子片段都要带表头。
   - 不再让标题、页眉、页码这类碎片单独成为片段。
   - 片段的 `doc_title` 写成具体文书，例如"临时医嘱单（第 29 页）"或"长期医嘱单（第 28 页，本文书第 1/2 页）"。
   - 检索文本 `search_text` 由"文书名 + 表头 + 正文"组成。
   - 原文 `evidence_text` / `text` 只放**物理原文**。引用的逐字核对只针对物理原文，文书名和表头不能被当作可引用的原文。
   - 每个片段要保留组成它的物理单元 ID 与字符区间，保证"看原页"定位和扫描提示不变。
2. **阅读按文书展开。**
   - 命中某个片段后，优先读取同一文书中相邻的片段，**不跨文书**。
   - 读取预算沿用资料问答原值：24KB、3 次读取。读不全要照实记入缺口。
3. **索引使用新的 projection**（例如 `pr-sourceqa-v2`），ready 登记指向新 projection。旧 projection 不删除，但不能再被检索到。隔离规则全部保持不变。
4. **没有第二层文书切分的页，或切分失败的页**，退回"按页合并"，`doc_title` 写"未识别文书（第 N 页）"，并记录下来。
5. **评分脚本** `evaluation/phase2/prescore.py` 的 `answer_facts`：fix1 在发布时允许表格行、列表行继承引导句的引用，评分脚本要按同样的规则把这些继承行计入答案条目。否则发布出来的表格行在评分时会被漏掉。

# 不变

- 资料问答的提示词、生成循环、一次补查、名称检查、预算和总时限 180 秒都不改。
- 模型固定 qwen3.8-27b，关闭思考。
- fix1 的发布门禁不放宽。
- 知识库检索完全不受影响。
- 第三层事实整理不改。

# 测试（先写）

- 标题碎片不再单独成为片段；每个片段都带正确的文书名。
- 用 s1 真实固定页做测试：第 28 页属于长期医嘱单，第 29 页属于临时医嘱单（可用 `backend/tests/fixtures/patient_record_facts/eval_pages/` 下已有的固定页，或者新增最小固定数据，**不连接开发库**）。
- 超长表格拆分后，每个子片段都带表头；引用核对只针对物理原文。
- 阅读展开不跨文书。
- 没有文书切分的页可以正常回退。
- 隔离测试全部保持通过，包括旧 projection 不可检索。
- 名称检查：模型把临时医嘱单的片段称作长期医嘱时，要有拦截或改正的测试。如果现有机制做不到，写明原因，**不要为此新增门禁**，交给 Claude 决定。
- 评分脚本的继承行测试。
- 运行命令：`"$PRP_PY" tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py backend.tests.unit.test_patient_record_sourceqa_isolation backend.tests.unit.test_patient_record_sourceqa_trial`，外加改动涉及的其他测试。其中 PRP_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python，PYTHONPATH 指向本 worktree 的 backend。

# 纪律

- 不调用真实模型，不连接 `pharmacy_review_prp_dev`，不启停服务，不读 `.env`，不 commit，不切换分支，不读取 `~/.yxdp2/prp-phase2-gold/`。
- MiniMax 永久禁用。
- 证据放在 `tasks/patient-record-platform/evidence/p2-sourceqa-trial/fix2/`。
- 在 `RUN.md` 中补充重建索引的命令，由 Claude 执行。

# 最终回复

用中文说明：

1. 文书切分数据如何接入，附"文件:行号"；
2. 切片规则与阅读展开规则；
3. 名称检查对 Q03 这类错误的实际效果；
4. 测试统计；
5. Claude 需要执行的重建索引与复跑步骤。
