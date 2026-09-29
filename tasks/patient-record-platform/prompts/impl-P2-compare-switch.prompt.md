你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支 `feat/patient-record-center-phase1`。任务：给病历问答加一个**只在测试中使用的对照模型开关**。

# 背景（用户 2026-09-28 确认，见决策记录 C 节"问答质量对照测试"）

为了区分"流程问题"和"27B 能力不够"，需要用 deepseek-v4-flash 跑同一批保留题作对照。**病历任务的正式路由保持不变，仍固定为 qwen3.8-27b。**MiniMax 系列永久禁用。

现有路由在 `backend/app/services/patient_record_models.py` 中：
- `ensure_patient_record_task_routes` 负责写入 `llm_task_routing`；
- `resolve_model` 与 `validate_meta` 强制要求模型为 `qwen3.8-27b`。

请同时核实问答模型调用的实际入口，例如 `patient_record_qa_model.py`。

# 要求

1. 环境变量 `PATIENT_RECORD_QA_COMPARISON_MODEL`：
   - 只接受 **`deepseek-v4-flash`** 这一个值，其他值一律报错，并且不回退；
   - 只影响 6 个 `patient_record_qa_*_v1` 任务；
   - 身份识别、文书切分、第三层事实整理等**其他病历任务不受影响**，继续强制使用 qwen3.8-27b。
2. **不写入、不修改 `llm_task_routing`。**对照模型在运行时从 `llm_model_registry` 按名称精确解析，要求模型和供应商都处于 enabled 状态，并且仍然通过 `assert_model_allowed` / `assert_api_base_allowed`。
3. `validate_meta` 在对照模式下只接受 deepseek-v4-flash；非对照模式下行为不变。
4. **可追溯**：问答运行的 `context_json` / `state_json` 和结果中，要记录本次使用的模型名，以及 `comparison: true/false`。
   - 界面的答案卡片上，要明确显示"对照测试模型：deepseek-v4-flash"。
   - 录制文件的元信息也要记录这一点。
5. 思考模式：
   - deepseek 走现有的请求方式，不要为它新增思考参数；
   - **不要修改 `request_options.py`**。
6. 测试（先写）：
   - 未设置变量时，一切照旧；
   - 设为 deepseek-v4-flash 时，只有 QA 任务切换；
   - 设为其他值（包括任何 MiniMax 名称、qwen3.6、空字符串之外的任意值）时报错；
   - 非 QA 任务不受影响；
   - 运行记录中写明了模型；
   - 数据库中的 `llm_task_routing` 没有发生任何变化。

只跑改动涉及的测试，结束前跑一遍病历模块。执行环境不能绑定端口时写明，由 Claude 来跑。

# 纪律

- 不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支；
- 不修改第三层事实整理代码，也不修改 `request_options.py`；
- 证据放到 `tasks/patient-record-platform/evidence/p2-compare-switch/`。

# 最终回复

用中文说明：
- 开关生效的位置（附"文件:行号"）；
- 安全约束如何保证；
- 测试统计。
