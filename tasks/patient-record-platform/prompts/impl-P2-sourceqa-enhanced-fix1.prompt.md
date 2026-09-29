你是资深后端工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。
工作区里有 Source QA 增强试验的未提交改动，请保留。不要启停服务。

# 真实运行失败

Claude 用 qwen3.8-27b 真实运行 Q10 时，链路在 answerability 这一步失败，最终结果为 `generation_error`。两次调用都报：

    JSONDecodeError: Expecting value: line 1 column 1 (char 0)

两次调用都是 stop_reason=stop，其中一次 completion_tokens=507，说明模型返回了内容，只是这些内容不是可以直接解析的 JSON。

# 根因（Claude 已核对代码）

`backend/app/services/patient_record_sourceqa_enhanced.py` 自行实现了一套调用方式，偏离了主线：

- `Enhanced.call`（第 26–65 行）：用流式调用拼出原始文本，再直接 `json.loads(raw)`。没有设置结构化输出约束，也没有做容错提取。
- `before_generate`（第 67–82 行）：answerability 手工拼接 system prompt（读取 `.md` 文件），`call_fn` 走上面的 `self.call`。

主线的 legacy answerability 做法见 `document_dual_layer_rag_service.py`：
- 第 1128–1157 行：`get_llm_client().call_structured(task_name=ANSWERABILITY_TASK, context=..., output_model=DocumentRagAnswerabilityResult, model_override=resolve_task_model(ANSWERABILITY_TASK), deterministic=True, response_json_schema=<schema>)`，重试时 `response_json_schema=None`；
- 第 2087–2096 行：`call_fn` 与 `retry_call_fn` 分开传入。

主线使用任务提示词模板、JSON Schema 约束，并由 `call_structured` 负责容错解析。

# 要求

1. **answerability 严格复用主线的调用方式。**
   - 使用同一个 `call_structured`，参数与主线相同，只把 `model_override` 换成病历专用解析得到的 qwen3.8-27b，要求精确匹配、无回退。
   - `call_fn` 与 `retry_call_fn` 与主线一致：第一次带 schema，重试时不带。
   - 请核实 `call_structured` 的 thinking 由什么决定（例如按 task 读取 `system_settings`、环境变量或 provider_default）。开发库的 `system_settings` 里**没有** `llm_qwen36_thinking_mode` 这一行，主系统里这一行的值为 disabled。必须保证病历这条链路上 thinking **确定为 disabled**：
     - 如果 `call_structured` 支持显式传入 thinking 覆盖，就传入；
     - 如果不支持，报告出来，并提出最小改动方案，但**不能修改全局设置**，也不能影响知识库任务。
   - 每次调用前，照旧检查取消、绑定和授权；审计字段照旧记录。
2. **核验（semantic_review、semantic_recheck）与修订（revision）的输出解析。**
   - 不要再使用裸的 `json.loads`，改用主线资料问答或 JSON review 已有的容错解析，例如 `document_source_json_review_service.json_review_body` 与 `source_qa_contract.parse_answer` 所用的方式。请写明依据的"文件:行号"。
   - 能用结构化 schema 约束的，就按主线同类调用的方式加上约束。
3. **诊断信息。**
   - 解析失败时，在 step 中保存模型原始输出的前 2000 字，字段名为 `raw_excerpt`。
   - 这些内容只进入病历运行的 `state_json`，不写入日志，也不写入仓库。
4. **测试（先写）。**
   - 覆盖以下模型输出情形：
     - 带 ```json 代码围栏；
     - 带 `<think>…</think>` 前缀；
     - JSON 前后有说明文字；
     - 纯 JSON；
     - 完全非 JSON（应当失败并保存 `raw_excerpt`）。
   - answerability 调用的参数与主线一致：task、output_model、schema、重试时不带 schema、`model_override` 固定为 qwen、thinking 为 disabled。
   - 知识库路由不受影响；隔离测试通过。
   - 运行命令：`"$PRP_PY" tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py backend.tests.unit.test_patient_record_sourceqa_isolation backend.tests.unit.test_patient_record_sourceqa_trial`，外加本次改动涉及的其他测试。
     - `PRP_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`
     - `PYTHONPATH` 设为本 worktree 的 `backend`。

# 纪律

- 不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取 `~/.yxdp2/prp-phase2-gold/`。
- MiniMax 永久禁用。
- 证据放在 `tasks/patient-record-platform/evidence/p2-sourceqa-enhanced/fix1/`。

# 最终回复

用中文说明：
- 根因核实结果；
- thinking 的决定路径，以及如何保证它为 disabled；
- 改动点（附"文件:行号"）；
- 测试统计。
