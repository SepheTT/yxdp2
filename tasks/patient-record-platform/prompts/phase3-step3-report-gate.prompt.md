你是资深后端工程师。继续 worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1`（分支 `feat/phase3-step1-run-context`，第 1、2 步已提交：69fb98ad2、e3edd8545），实现阶段 3 第一刀**第 3 步：报告校验与结构化保存**。用户已确认方案（第 4 条决定：报告以结构化 JSON 为准，由系统渲染），授权本步。

# 先读

- `tasks/patient-record-platform/phase3-slice1-plan.md`
- `tasks/patient-record-platform/phase3-slice1-wiring-plan.md`：「接线设计 · 3. 报告与引用校验」、现场表"structured output 当前边界""文本 KB 引用""Evidence Tokens"三行、切片表 S3 行
- 第 1、2 步交付记录（`phase3-step1-run-context-report.md`、`phase3-step2-encounter-input-report.md`）
- `CLAUDE.md` 的 Evidence enforcement 约定：各运行方式的证据机制不同，不要借用其他运行方式的门禁来宣称安全

# 本步范围（只对绑定了病历的运行生效，其他 skill 完全不变）

1. 新建 `backend/app/services/patient_record_result_contract.py`：
   - **报告 JSON 契约**：顶层字段 `encounter_ref`、`facts[]`、`issues[]`、`gaps[]`。
   - **facts 条目**：`fact_id`、`dimension`（medication/diagnosis/lab 等）、`raw_fields`、`assertion`、`record_refs[]`。`record_ref` 是本次运行宿主签发的 source_ref，加上字面 excerpt 或合法 subrange。
   - **issues 条目**：问题点、触发条件、推理链路、`fact_ids[]`、`basis_refs[]`、建议动作。issues 只能通过 fact_ids 引用事实，自由正文里不允许再引入新事实。
   - **系统写入的三种状态**（模型不能自己设置）：
     - `record_evidence_status`：病历引用的校验结果；
     - `basis_status`：取值为 source_verified、unverified 或 not_found；
     - `clinical_review_status`：固定为 `pending_pharmacist_review`。
2. **病历引用校验**：复用 `patient_record_qa_evidence.valid_subset` 等原语，在第 1 步 general_run 使用方的上下文中逐条校验：
   - source_ref 属于本 general_run 关联的 QA run，且确实已经交付给模型（returned）；
   - citation_eligible 为真；
   - 版本、parse、hash 是冻结的那一份；
   - excerpt 或 subrange 与原文字面一致。

   分类信息和搜索结果只是候选，**不能直接引用**。校验失败的事实标 blocked，不进入"已核实"正文，失败原因记入审计。
3. **知识库依据校验**：从本次运行的 `skill_kb` registry 解析 basis_ref，只有本次运行实际返回过的来源才能标 `source_verified`。**不要**把 patient_record 加进 `KNOWLEDGE_GROUNDING_SCOPES`，也不要把病历来源塞进 KB token。
4. **挂接点**：
   - 在 deep_agent finalize 时，于通用文本引用投影**之前**校验病历报告 JSON，只走有病历绑定的那条分支。
   - 两条外层保存路径（流式和排队）都使用同一份校验后的结果，写入既有的 `output_object_json`、trace、warnings。
   - `output` 由校验后的对象生成可读报告，未校验的原始草稿不能先流出给用户。
   - `skill_run_router_service.py` 的 detail 投影和 `trace_view_service.py` 要能展示三种状态和实际引用。
   - 不新建表。
5. JSON 损坏、格式不符、没有 facts 却写了事实时，按失败或 partial 处理，不允许冒充成功报告。

# 测试（离线，不调用真实模型）

- 新增契约测试（混合病历回执和 KB 回执），扩展流式保存、排队保存和结果查询的测试。至少覆盖：
  - invalid、foreign、ref-not-delivered、hash 或 excerpt 不符；
  - 引用了分类或搜索候选；
  - KB 来源不可核实，或没有绑定 KB；
  - JSON 损坏；
  - 没有 facts 却写了事实；
  - 保存后重新打开结果一致；
  - 非病历 skill 不受影响。
- 必须设置 `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test` 再跑数据库测试（全量 discover 时不设置这个变量，病历 PG 测试会直接在 setUpClass 报错，等于没跑）。
- 从 `backend/` 运行 `-p 'test_patient_record*.py'`、`-p 'test_skill_run*.py'`、`-p 'test_deep_agent*.py'`、`-p 'test_*citation*.py'`，先确认导入的是本 worktree 的 `app`。

# 纪律

- 不读不打印 `.env` 和密钥；不调用真实模型；不写本机主库；不重启服务。
- 不提交、不推送。
- 不碰其他 worktree（`yxdp2-wt-p3-m1` 正在并行做用药清单工具）。
- 改动最小，匹配周边风格。

# 最终回复（中文）

依次写明：契约字段定义、校验规则及失败语义、挂接点（文件:行）、"非病历 skill 不受影响"如何确认、测试命令与结果、未做事项。
