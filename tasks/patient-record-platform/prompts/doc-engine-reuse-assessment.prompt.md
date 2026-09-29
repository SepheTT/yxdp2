你是资深后端架构评审。本次任务是**只读评估**：禁止修改任何文件，禁止运行会写数据库、写文件或改动 git 状态的命令。可以运行只读命令（grep、sed、cat、wc、git log、只读的 python -c 等）。

# 背景（先读这两份，这是唯一的需求来源）

1. `tasks/patient-record-platform/README.md`
2. `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md`（A–L 节，重点看 B、C、D、J、K）

一句话：病历（上传 PDF / 导入 Excel / HIS）要进入一个独立的"病历中心"，采用三层存储（原件 / 如实转录 / 按维度整理）。已决定：**知识库文档和病历共用一套文档引擎**（解析、结构、索引、检索、带出处作答）。病历在此基础上多三样：（1）"就诊"外壳，包括身份、权限、版本；（2）第 3 层按维度整理；（3）问答时增加的步骤：展开清单、全量扫描、追线索、逐条核对。

仓库中 `tasks/` 下的其他计划文档可能已经过时，**不能作为证据**。唯一事实来源是当前代码（main 分支工作区）。

# 评估对象

现有的文档与问答体系，主要包括：
- `backend/app/services/document_*.py`
- `backend/app/services/source_qa*.py`、`source_read*.py`
- `backend/app/services/canonical_ingest_service.py`
- `backend/app/services/kb_service.py`、`knowledge_*`
- `backend/app/retrieval/`
- `backend/app/parsing/`、`ocr-adapter/`（只看与解析结果结构相关的部分）
- 相关数据表：`backend/app/core/database_pg.py` 中的 `document_parse_runs`、`document_blocks`、`document_tables`、`document_table_cells`、`document_structure_*`、`document_retrieval_projections`、`kb_documents`、`kb_chunks`、`retrieval_chunks` 等

# 要回答的问题（逐条作答，不得跳过）

Q1 功能分组：把上述代码按功能分组，例如：摄入 / 解析、解析结果存储（IR）、文档结构 / 章节、表格、检索投影 / 索引、检索、问答作答、引用 / 证据校验、知识蒸馏、chat 接线、前端服务接口。每组给出：用途、主要文件、行数（`wc -l`）、涉及的数据表。

Q2 归属耦合：解析结果（parse run 及其 blocks / tables / cells）目前归属于什么对象（`kb_documents`？文件？chat 会话？）？如果要让它也能归属于"病历中的一份文件"，有哪些外键、字段或代码假设会阻碍？逐条列出位置。

Q3 解析能力是否满足病历需求（对照决策 B 节）：
- 有没有页数上限或截断？在哪里生效？
- 能否按页选择识别策略？
- MinerU 返回的表格单元格结构和 bbox，是否进入了下游存储（`document_tables` / `document_table_cells`），还是在某一层被拍平成了纯文本？请沿着代码路径追踪：`ocr-adapter` → `backend/app/parsing` → `canonical_ingest` / IR 存储
- 是否有逐页的识别方式或可信度字段？
- 能否从原件渲染出页面图片以供查看？

Q4 文书切分：文档引擎里有没有可以用来"把一个大 PDF 切成一份份文书（先定起止，再判类型）"的结构识别能力，例如 `document_structure_*`、section 相关服务？它与 `services/document_section_service.py`（病历专用的正则切分器）是什么关系？

Q5 检索范围：检索能否限定到任意一组文档（例如"这次就诊的所有文件"）？PG 全文检索和 Qdrant 的过滤条件分别是怎么做的？给出参数和代码位置。

Q6 问答作答：`source_qa`、`document_grounded_chat`、`document_dual_layer_rag` 等作答链路，其"检索 → 读原文 → 带引用作答 → 校验"的环节，能否作为病历问答的底座？哪些环节是知识库专用的？是否已经有类似"全量扫描""逐条核对"的环节？

Q7 引用与证据：现有的引用格式和校验器有哪些？能否支持统一的定位格式：文件 / 版本 / 页 / 块 / bbox？

Q8 使用方：每个功能分组被谁调用？包括 chat（含 `api/v1/chat.py`、pi 默认助手的工具 `agent_default_*`）、skill 运行时（`general_task_service`、`deep_agent_tool_runtime_service`、`tool_runtime/`）、workflow（`general_workflow_v2_*`）、对外接口（`external/`）、前端 API。**特别要列出不容易看出来的隐藏使用方。**

Q9 知识库专用部分：哪些是知识库或知识蒸馏专用、病历用不到的？

Q10 结论：对每个功能分组给出一个判定——**直接复用 / 改造后复用 / 知识库专用（保留但病历不用）/ 建议淘汰**——附理由和大致改动量（小 / 中 / 大）。最后列出：
- 3–5 个最大风险
- 你**没有核实清楚**的事项

# 证据纪律（必须遵守）

- 每一条事实性结论都要附代码位置 `路径:行号`。没有位置的结论视为无效。
- 没查完或查不到的，写"**未核实**"并说明原因，不许猜测。
- 区分"代码里写着"和"推断"，推断必须标注"推断"。
- 不要写实施计划，也不要设计新架构；只做现状评估和复用判定。

# 输出

用中文输出一份 Markdown 报告，按 Q1–Q10 的顺序组织，总长度控制在 600 行以内。报告就是你的最终回复内容。
