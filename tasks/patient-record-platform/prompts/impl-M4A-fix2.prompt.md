你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`，最新提交 `1fda4938d`）。

M4 第三层事实整理的后端已经提交。Claude 用真实的 qwen3.8-27b 跑完三份样例后，发现一批内容质量问题，记录在 `tasks/patient-record-platform/evidence/m1-browser/FINDINGS.md` 末尾的 "M4 真实运行" 一节，编号 F1–F9。**先读那一节**，然后读：

- `backend/app/services/patient_record_facts.py`：构建工作项、门禁、紧凑契约、表格规则
- `backend/app/services/patient_record_facts_storage.py`
- `backend/app/services/patient_record_fact_schema.py`
- 两份任务提示词：`backend/app/llm/prompts/tasks/patient_record_fact_*.md`
- 测试：`backend/tests/unit/test_patient_record_facts*.py`，尤其是 `RealRunFindingsTests`，里面记录了已经按真实数据修过的问题，不要回退

**本任务按根因修 F1–F9**，不打补丁；门禁"值只能来自原文"的原则不能放松。

# 各项要求

## F1 文字层无线表格（最重要，需要设计）

**现象**：电子版化验单没有表格线，文字层把每个格子解析成一个独立的段落块。

**证据**：`backend/tests/fixtures/patient_record_facts/s1_lab_pages/` 中有 s1 第 24–27 页的真实数据：

- `content_units.csv`：该解析运行在这 4 页的全部单元，列与 `document_content_units` 相同，`*_json` 列是 JSON 文本；
- `p*_transcript.json`：页面制品；
- `p*_raw_response.json`：原始响应。

注意：只有第 24 页有 OCR 单元，第 25–27 页没有，所以**不能依赖 OCR 表格结构**。块的 bbox 可用，同一行的纵坐标一致。例如第 25 页：

    [61,160,97,171] F-colour | [132,160,174,170] 大便颜色 | ……

**要求**：在构建工作项时，对选用来源为文字层的页面做**确定性的位置重建**：

- 按纵向重叠把段落块归成行，行内按横坐标排序；
- 识别表头行（例如 项目 / 结果 / 单位 / 参考范围 / 提示），按表头各列的横向区间，把每个块归入对应的列；
- 识别出的区域作为一张表格进入现有的"表头映射 + 规则逐行取值"路径。

来源约定：

- 重建出的行由多个块组成，每条事实的来源要列出贡献了字段值的**每个块**（单元 ID、页号、bbox），以便原件上可以精确框选；
- 门禁照样校验：每个字段值必须逐字来自对应列的块；
- 不能被可靠归列的块，退回为普通文字单元，不能丢弃。

判定要保守：只有表头能被识别、而且多数行能对齐到列时，才当作表格；其余保持原状。

请设计一个简洁的数据表示方式（例如"行单元"携带多个来源块），并确保以下环节都能正确处理多块来源：覆盖校验、`validate_fact`、发布时的重新校验（`publish` 会用存储的来源重建候选再校验一遍，**这一点务必覆盖到**），以及接口返回的来源。

**测试**：用上述夹具证明：

- 第 25 页的便常规、第 24 页的血常规能按行生成检验事实，项目、结果、单位、参考范围各就各位；
- 数值逐字取自文字层；
- 每条事实的来源列出了对应的块；
- 非表格区域（页眉、签名等）不受影响；
- 发布时的重新校验能通过。

## F2 表头自带单位

**现象**：护理记录的表头形如 `["日期时间","意识","体温 °C","心率/脉搏 次/分",…,"","",…]`（共 19 列，其中有空表头）。模型把单位写成了 `columns.unit: ["°C"]`（字符串，不是列号），导致 TableMap 格式校验失败，整张表降级为逐行抽取、结果全部待核对。

**要求**：

- 在映射提示词中明确：表头里自带的单位写到 `constants.unit`，原样抄录表头中的单位文字；
- 在进入格式校验之前，做一个确定性的纠正：`columns` 中值为字符串、并且该字符串逐字出现在表头里的，转成 constants；
- 空表头列允许放进 `ignored_columns` 或 `semantic_columns`；
- 用上面这个真实表头写回归测试。

## F3 重复页眉

**现象**：每页页眉都印着姓名、病案号、科室、床号等，它们被逐页重复抽取。

**要求**：

- 同一份病历中，文本完全相同的页面装饰单元（M3 标出的页眉、页脚角色，见 structure 结果中的 roles），只把第一次出现的送去整理；
- 后续出现的直接登记为 no_fact，原因码 `REPEATED_PAGE_HEADER`，不调用模型；
- 覆盖清单仍然要求每个单元恰好有一个终态。

## F4 空占位值

**现象**：值为 "-"、"/"、"—"、"－"、"无"、"空"，或者只有标点的，被当成了事实。

**要求**：

- 这类值在语义路径中视为空值（`PLACEHOLDER_KEYS` 的判断要覆盖它们）；
- 在规则路径中，一行里所有被映射的值列都是空占位时，这一行登记为 no_fact；
- 注意：检验结果中的"阴性(-)"、"(-)"是有意义的结果，**不是**占位，要写测试区分。

## F5 编造的标签

**现象**：例如"手术及操作表头""手术及操作行"，原文中没有这些名称，也不是段落标题。

**要求**：

- 名称如果含有"表头""行""列""字段"这类结构词，并且不在原文附近，直接拒绝这条事实；
- 提示词中写明：不要为表头、空行或结构生成事实。

## F6 医嘱混入诊疗计划，order_type 被填入原文片段

**要求**：

- `medication_order.order_type` 改为分类字段，只接受 长期、临时、出院带药、其他（按包含关系归类），与诊断 category 的处理方式相同；不能归类的，去掉这个字段并标为待核对；
- 提示词中写明：医嘱／用药只收录药物、治疗、护理、检查等医嘱条目；"完善相关检查""密切观察病情""拟明日手术"这类计划和观察语句不是医嘱；
- 手术／操作只收录已经实施的手术或操作记录。

## F7 模型漏答

**要求**：一次抽取之后，对没有得到任何结论的单元（即 `COVERAGE_MISSING`），**只针对这些单元**补问一次模型，只补一次，并把两次的结果合并。补问之后仍然缺失的，才登记为 `COVERAGE_MISSING`。写测试。

## F8 工作项过大

**要求**：

- `TEXT_CHARS` 从 10000 降到 4000，`ROW_WINDOW` 从 80 降到 40（如果你有更好的依据可以另定，但要说明）；
- 更新调用次数估算：步骤并行数为 4，所以调用次数增加不代表耗时增加。

## F9 医嘱名称未拆出剂量等字段

**要求**：

- 对"肠胃散 2 g 外用 qd"、"酪酸梭菌活菌散剂（宝乐安） 500 mg po bid"这类单元格，用确定性规则拆出剂量、单位、途径、频次；
- 拆出的每个值都必须是原文的子串；
- `name` 取药名部分，原文名称完整保留在摘录中；
- 拆不出来的就保持原样，不猜测。

## 其他

- `RULESET` 升到 `patient_record_facts/9`。
- 同步更新两份提示词，只写对模型有用的规则，不写工程备注。

# 测试与验证

- 先写测试。开发过程中**只跑改动涉及的测试文件**，**不要跑后端全量测试**（Claude 会在沙箱外跑）。
- 结束前跑一次全部病历相关模块：

      cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
      export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
      export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
      export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
      /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'

# 纪律

- 不要 commit、push 或切换分支；不启动或停止服务。
- 不连接应用库或 `pharmacy_review_prp_dev`；不发送真实的模型或 OCR 请求。
- 不改前端；不读取 `.env`；不引入 MiniMax。
- 证据放到 `tasks/patient-record-platform/evidence/m4a-fix2/`。

# 最终回复

用中文写明：

1. F1 的重建算法和判定条件，以及数据表示方式；
2. 每一项修复的做法及对应的测试；
3. 新的调用次数估算；
4. 测试统计；
5. 你认为在真实数据上仍可能出错的地方。
