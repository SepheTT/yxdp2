你是资深全栈工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支 `feat/patient-record-center-phase1`，最新提交 `ce0964d0a`。

任务：做一个**试验**——让病历问答复用 chat 中已有的"资料问答"（Source QA，`source_qa` / `enhanced` 模式）的检索、阅读和引用链路，用来和现有的六步病历问答比较效果。**先出设计，再实现。**

# 背景（用户 2026-09-28 确认，见决策记录 C 节"试验：复用资料问答链路做病历问答"）

- 资料问答与病历问答使用同一个模型（qwen3.8-27b），但资料问答效果明显更好。
- 现有六步病历问答的 27B 基线（30 题各跑 2 次，自动预评分，取较差一次）：电子版开发题 68%，**保留题 19%**。证据：`tasks/patient-record-platform/evidence/p2m2/real/prescore-27b.txt`。
- 决策 J 规定"病历就是文档"：病历与知识库共用同一套文档引擎，内容单元的格式相同。

# 第一步：先读懂现有资料问答，写设计（写入 `evidence/p2-sourceqa-trial/DESIGN.md`）

必读：
- `backend/app/services/source_qa_service.py`：`accept_context`、`retrieve`、`prepare_tables`、`model_sources`、`finish`、`run_source_qa_job`；
- `source_qa_retrieval_policy.py`、`source_qa_contract.py`；
- `document_dual_layer_rag_service.retrieve_dual_layer_candidates`；
- `document_retrieval_gateway`，包括 `AuthorizationContext`；
- `document_source_reading_service`；
- `agent_controlled_excerpt_tool_service`；
- 引用核对相关的服务；
- chat 中资料问答的入口，以及前端的展示方式。

设计要回答以下问题，每条都要附"文件:行号"：

1. **检索范围怎样限定到"一次就诊的一个版本"**。现在的检索范围是 `ordinary_kb_doc_ids`。病历内容目前**没有**写入检索索引，包括 `retrieval_chunks` 和 Qdrant，这是阶段 1"病历不接向量检索"的安排。请设计：
   - 病历版本的内容怎样写入检索索引。向量写入开发环境独立的集合（`QDRANT_COLLECTION` 已隔离）。
   - 怎样**保证隔离**：病历内容绝不出现在知识库检索、资料问答的知识库范围或全局检索中；只有绑定了这个就诊版本的病历会话才能检索到它。
   - 作废、合并、新版本上传之后怎样处理。
2. **权限**：增加病历专用的授权上下文，复用病历的读取权限规则（`patient_record_access.py`），不借用知识库的成员权限。
3. **阅读服务**：按页、父级和相邻内容读取，以及表格读取。说明哪些可以直接用于病历的内容单元，哪些需要适配。
4. **作答与引用**：直接沿用资料问答的作答提示词和引用核对。另外必须保留以下安全底线，说明加在哪一层：
   - 否定、疑似、计划不丢失（可复用 `patient_record_fact_assertions.py` 的确定性检查）；
   - "未找到"不作为答案事实；
   - 出处必须逐字对应；
   - 来自扫描识别的内容要带提示（`patient_record_scan_hint.py`）。
5. **模型**：病历使用资料问答时，其中每个模型步骤（`default_agent_turn_v1`、`document_rag_answerability`、`document_model_general_answer` 等，以实际调用为准）都必须**固定使用 qwen3.8-27b**。
   - 开发环境目前的路由是：`document_rag_answerability → deepseek-v4-flash`，`default_agent_turn_v1` 未配置。
   - 不能修改全局路由，也不能影响知识库资料问答；采用病历专用的精确路由或运行时指定的方式。
   - MiniMax 永久禁用。
6. **入口**：病历会话中增加一个试验开关，例如环境变量 `PATIENT_RECORD_QA_ENGINE=source_qa`，默认仍走现有的六步流程。试验结果要能落库、能在界面上展示；结果格式里要带上答案正文和逐条引用（页码、原文）。
7. **不在本次范围**：
   - 不删除现有六步流程；
   - 不接 pi；
   - 不部署；
   - 不修改第三层事实整理。

# 第二步：按设计实现试验版本

- 实现检索索引写入：提供命令行或服务函数，把指定的病历版本写入隔离的检索范围。
- 实现授权、阅读、作答、引用与安全底线，以及试验开关。
- **隔离测试必须先写**：
  - 知识库检索、资料问答的知识库模式、全局检索，都查不到病历内容；
  - 其他用户，以及其他就诊或其他版本的会话，查不到该病历内容；
  - 作废后不可检索。
- 其他测试：
  - 安全底线：否定、"未找到"、出处；
  - 模型固定为 qwen3.8-27b，且不影响知识库任务的路由；
  - 默认开关关闭时，行为不变。
- 如果执行环境不允许绑定端口、连接数据库，就写明哪些测试需要 Claude 来跑。
- 写好 `evidence/p2-sourceqa-trial/RUN.md`，列明 Claude 需要执行的步骤：
  1. 为 s1、s4、s5 的固定版本建立索引，同时也为 s2、s3 建立索引；
  2. 打开开关，用 `tasks/patient-record-platform/evidence/p2m2/real/run-dev6.mjs` 的方式跑 30 题 × 2 次，脚本如需适配请一并修改；
  3. 按固定格式输出结果，供 `evaluation/phase2/prescore.py` 评分，评分脚本需要支持"答案正文 + 引用"的格式，请一并适配。

# 纪律

- 不调用真实模型，不启停服务，不连接 `pharmacy_review_prp_dev`，不读 `.env`，不 commit，不切换分支；
- **不读取 `~/.yxdp2/prp-phase2-gold/`**；
- 不修改知识库资料问答的现有行为：主系统的知识库问答必须完全不受影响，这一点要有回归测试；
- 证据放到 `tasks/patient-record-platform/evidence/p2-sourceqa-trial/`。

# 最终回复

用中文说明：
1. 设计要点，并回答上面 7 个问题；
2. 实现改动点；
3. 隔离与安全如何保证；
4. 测试统计；
5. 需要 Claude 执行的步骤；
6. 你预计这条链路在哪类题目上会比现有做法好、在哪类题目上会差，以及理由。
