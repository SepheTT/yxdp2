你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`）。M4-A（第三层事实整理后端）已由上一轮实现，**尚未提交**。Claude 审核后，在工作区里做了以下改动，请保留，不要回退：

- 工作项遇到临时错误时最多重试 3 次；遇到配置错误（`CONFIG_ERRORS`）时整批失败，旧批次保持为当前批次；
- worker 的定时任务显式命名；
- 已作废的版本不回填，也不派发。

读 `git diff` 和未跟踪文件，了解当前状态。

Claude 用真实的 qwen3.8-27b 在开发库跑三份样例时，发现下面几个系统性问题。**本任务只修这些问题**，按根因修，不打补丁。

# 问题与证据（真实运行）

1. **输出被截断**。审计表里 `patient_record_fact_extract_v1` 多次出现 `completion_tokens=2000`，正好等于上限 `max_tokens=2000`（来自全局 `LLM_MAX_TOKENS`，该任务没有单独预算，见 `backend/app/llm/client.py` 的 `_task_max_tokens`）。后果有两种：
   - 结构化参数被截成空，`_loads_jsonish_object` 抛出 `JSONDecodeError`，工作项反复失败（样例 1 的第 0 项有 80 个单元，输入只有 1095 字）；
   - 部分截断时，缺少部分单元的结论，登记为 `COVERAGE_MISSING`。
2. **模型输出格式啰嗦，而且容易抄错**。每条结论、每条事实都要求模型原样回抄 64 位十六进制的 `atom_id`，以及 `unit_id`、`page_no`、`row_no`、`field_spans`、`normalized`。这些信息程序本来就知道，让模型回抄，只会浪费输出预算，并增加抄错的机会。
3. **表头映射无效时，整张表失败**。样例 2 的出院诊断表是左右并排的两组，表头为 `['出院诊断','出院诊断','疾病编码','入院病情','出院诊断','出院诊断','疾病编码','入院病情']`。模型返回了 `name:[0,4]`（把左右两个诊断拼成一个）和空列表，被判为 `TABLE_MAPPING_INVALID`；之后重试 3 次，整张表全部失败。
   - 门禁拦下这种拼接是正确的；
   - 但是正确的降级方式应该是：这张表不使用规则，逐行交给语义抽取，结果标为 `needs_review`，而不是整张表失败；
   - 同时映射契约要能表达"同一行里有多条记录"：左右并排的重复列组，应返回多个 series；
   - 多列拼接只允许**相邻**的列（例如相邻的日期列和时间列）。

# 要求

1. **显式输出预算**：给 `patient_record_fact_extract_v1` 和 `patient_record_fact_table_map_v1` 在 `_task_max_tokens` 中设置显式预算。抽取任务的预算要按紧凑格式来估算，并说明估算依据。不改全局默认值。
2. **截断检测与自适应拆分**：
   - 能识别"因为长度被截断"的情况：优先使用响应的 `finish_reason == 'length'`；若拿不到，就以"`completion_tokens` 达到上限"或"参数无法解析"作为判断依据。检测到截断时，给出明确的原因码（例如 `MODEL_OUTPUT_TRUNCATED`），不要让它变成笼统的 `FACT_STEP_FAILED`。
   - 在 `advance` 中，截断时把该工作项的单元**对半拆分**后分别抽取，再合并结果。拆到只剩单个单元仍然截断时，这个单元登记为 `failed`，原因码为 `MODEL_OUTPUT_TRUNCATED`。
   - 工作项清单保持不变，拆分只发生在处理过程中。覆盖校验仍然要求每个单元恰好有一个终态。
   - 不要为了截断去降低门禁标准。
3. **紧凑的模型契约**（抽取任务）：
   - 输入中给每个单元一个短引用（例如 `u1`、`u2`…），模型输出中只使用短引用，由程序映射回 atom、单元、页号和行号。
   - 模型不再返回 `unit_id`、`page_no`、`row_no`、`normalized` 和 `field_spans`：字段原值直接用摘录来校验（每个非空字段原值必须出现在摘录里，摘录必须是来源单元原文的子串）。确实需要来自其他单元时，才使用 `additional_sources`，并且只写短引用和该来源的摘录。
   - 结论保持**显式覆盖**，但写法要紧凑：例如 `no_fact: [refs]`、`needs_review: [refs]`、`failed: [refs]`；在 facts 中出现过的引用视为 extracted。每个引用必须恰好出现在其中一处，缺失或重复时登记为 `COVERAGE_MISSING` 或 `COVERAGE_INVALID`。**不能把"没提到"当作 no_fact。**
   - 门禁语义保持不变，包括：来源必须属于本工作项、摘录必须是子串、字段必须在摘录中、粘贴的多张报告不能混在一起、行字段只能来自本行（名称和单位可以取自表头）等。
4. **表头映射**：
   - 契约和提示词要说清楚：左右并排的重复列组，返回多个同维度的 series；多列组合只允许相邻列；因合并单元格导致的重复表头名是正常情况。
   - 映射无效时（包括非相邻列组合、列号越界、存在未声明的列等），**不再抛错使整张表失败**：记录原因码 `TABLE_MAPPING_INVALID`，这张表的行改为逐行语义抽取，事实全部标为 `needs_review`。
   - 映射结果按签名缓存，包括"无效"这一结果，避免同一种表头反复调用。
5. `RULESET` 升级为 `patient_record_facts/2`。更新两份任务提示词：去掉与新契约不符的内容，给出紧凑输出示例；提示词中不要放工程备注。
6. 更新预计调用次数估算（`evidence/m4a/call-estimates.json` 或另建 `evidence/m4a-fix1/`）。

# 测试（先写测试；不连接真实模型）

- 截断：模拟"第一次调用返回截断标志或无法解析的参数"，验证对半拆分后成功，并且覆盖完整；单个单元仍然截断时，登记为 `MODEL_OUTPUT_TRUNCATED`，其他单元不受影响；
- 紧凑契约：短引用映射正确；漏掉或重复引用会被登记；伪造引用被拒绝；字段不在摘录中被拒绝；
- 样例 2 的并排诊断表头（使用上面的真实表头，以及 `ingest_replay` 中的回放单元）：
  - 返回两个 series 时，规则逐行生成左右两条诊断，不会拼接；
  - 返回 `name:[0,4]` 这类非相邻组合时，整张表降级为逐行语义抽取并标为 needs_review，而不是整表失败；
- 显式预算：两个任务的 `max_tokens` 不再是全局默认值。

必须通过：

- 病历相关后端模块全部通过；
- 跑全量测试，与 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt` 比对，不能有新增失败（已知情况：沙箱中与 `ps` 相关的 5 条失败）。

环境：

    cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
    export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
    export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
    export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
    /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <模块> -v

# 纪律

- 不要 commit、push 或切换分支；不启动服务。
- 不连接应用库或 `pharmacy_review_prp_dev`；不发送真实的模型请求。
- 不改前端。
- 不读取 `.env` 文件。
- 不引入 MiniMax。
- 证据放到 `tasks/patient-record-platform/evidence/m4a-fix1/`。

# 最终回复

用中文写明：

1. 新的模型输入和输出契约示例；
2. 截断检测的依据与拆分规则；
3. 表头映射的降级行为；
4. 两个任务的预算数值及估算依据；
5. 三份样例新的预计调用次数；
6. 测试统计。
