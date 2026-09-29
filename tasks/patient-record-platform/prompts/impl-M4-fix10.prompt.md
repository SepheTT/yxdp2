你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支 `feat/patient-record-center-phase1`，最新提交 `476a5ceba`。任务：**查清并修复第三层分类整理中"工作项失败导致整页漏掉"的问题。**这是电子版样例找全率不达标的最大原因。

# 背景与证据

- 用户已确认：电子版病历是一期的验收基准，电子版页面按 95%/98% 验收（见决策记录 L 节最后一条）。
- 两份新的电子版样例已经真实运行过，模型为 qwen3.8-27b：
  - s4：1238805，80 页，本批次 `30cf6d7780e84386ab95463b31fffd4b`。152 个工作项中有 **25 个失败**。
  - s5：1212419，43 页，本批次 `ea88608a56454beebbc0e236977e3b91`。110 个工作项中有 **11 个失败**。
- 失败原因码包括 `COVERAGE_MISSING`、`COVERAGE_INVALID`、`FACT_SCHEMA_INVALID`、`FIELD_NOT_IN_EXCERPT`、`MODEL_DECLARED_UNREADABLE`。
- 评分结果见 `tasks/patient-record-platform/evidence/m4-electronic/`（尚未判定，仅作参考）。s4 漏掉的 387 条中，**221 条落在失败工作项涉及的页上**。例如第 12 页漏了 49 条检验，第 6 页漏了 33 条，基本是整页没有产出。
- 工作项的输入、输出、状态和原因码已导出（只读副本），位置：`~/.yxdp2/prp-fact-failures/{s4,s5}-work-items.json`，字段为 work_index、status、attempts、error_code、input_json、result_json。
- 模型调用录制：`~/.yxdp2/storage-prp-dev/patient_record_facts/<批次>/calls.jsonl`，离线重放工具见 `backend/app/services/patient_record_facts_replay.py` 和 `evaluation/regress_m4.py`。注意：开发环境在处理期间重启过，录制可能不完整；缺失的调用按工具的现有规则记为 `unreplayed`，不要伪造。

# 要求

1. **先诊断，写报告**：`tasks/patient-record-platform/evidence/m4-fix10/DIAGNOSIS.md`。逐个失败工作项说明：
   - 输入是什么，包括类型（表格/叙述）、页、单元数、规模；
   - 模型返回了什么；
   - 哪一道门禁拒绝了它，以及为什么；
   - 这次拒绝是**正确的**（模型确实给错了），还是**过严或误判**（门禁问题），还是**本可以通过拆小或重试挽回**。

   按原因归类，统计每一类的数量和它影响的事实条数（用评分的 missed 条目对照页和维度）。
2. **按根因修复，不打补丁**，常见方向包括：
   - 失败后按单元或行拆小重试，现有的截断二分可以复用；
   - 只丢弃不合格的那几条事实，其余照常保留，而不是整项作废；
   - 修正对电子版表格的覆盖判定。

   做法要能回答"为什么"。**不能**通过放宽"出处必须逐字来自原文"这类证据门禁来换取数字。模型确实读不清的，就保持"待核对"或失败，并如实记录。
3. **修复前先写测试**，用真实失败项的输入（脱敏后）作为测试用例。
4. **回归**：用录制做离线重放，在 s1、s4、s5 上对比修复前后。已经通过的事实不能退步；新增的事实都必须通过原有门禁。重放报告写进证据目录。
5. **不要调用真实模型，不要启停服务。**真实重跑由 Claude 在修复合入后执行。

只跑改动涉及的测试；结束前跑一遍病历模块（命令同之前）。执行环境不能绑定端口时，在报告里写明，Claude 会自己跑。

# 纪律

- 不要 commit、push 或切换分支；不要连接数据库；不要读 `.env`；**MiniMax-M2.7 永久禁用**。
- 另有 Codex 任务在并行修改 `evaluation/` 下的评分脚本和 `frontend/`、`patient_record_tools.py`（扫描提示），**不要修改这些文件**。
- 如果确实需要修改 `patient_record_tools.py`，在报告里说明，不要直接改。
- 证据放到 `tasks/patient-record-platform/evidence/m4-fix10/`。

# 最终回复

用中文说明：
- 失败原因的分类统计，以及每类影响的事实条数；
- 每一类的根因和修改点；
- 离线重放中 s1、s4、s5 修复前后的对比；
- 测试统计；
- 仍然会失败的情况及原因。
