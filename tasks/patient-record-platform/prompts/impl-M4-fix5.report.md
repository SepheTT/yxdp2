已按系统 r13 的问题完成 A–E 修复，`RULESET` 升为 `patient_record_facts/14`。代码、提示词和测试见 [事实处理代码](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_facts.py)、[回归测试](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/tests/unit/test_patient_record_facts_fix5.py)及[证据记录](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m4-fix5/README.md)。

- **A 数值与单位**：根因是检验路径只补单位、不拆结果，生命体征缺少拆分。现按确定性格式拆出原文子串，单位冲突或格式不明时保留原样，并更新数值标准化；同时修正 `g/L` 中 `L` 被误判为异常标记的问题。真实页面的语义路径和表格规则路径测试通过。
- **B 标签标点**：根因是标签原样进入名称和身份去重键。现去除标签首尾冒号、空白，并按处理后的名称合并身份信息；原有来源校验保持不变。真实“性别：男”页面回归通过。
- **C 合并检验**：根因是提示词未明确叙述中的逐项目粒度，门禁也未识别合并结果。两份提示词现要求一个项目一条事实；门禁以 `LAB_ITEMS_MERGED` 拒绝含多个“项目名＋数值”组合的结果。s2 第 9 页回归通过。
- **D LaTeX**：108 页夹具中，5 页的 OCR 块含公式命令；其中 **3 页、3 个块**属于选中转录来源。块文本与 OCR 原始 `content.text` 相同，解析版本为 `mineru_structured_content/v1`，说明标记在事实抽取前已进入转录。建议后续在 OCR 转录／呈现层建立保留原文的可追溯显示映射；事实层目前不做宽泛等价放行，避免绕过逐字来源门禁。本次未改转录层。
- **E 新粒度规则**：两份提示词已加入曲线估读、勾选项、整段叙述和病案首页编码规则。门禁对可确定的整段基本信息及勾选值记录 `no_fact / NOT_COUNTED_BY_RULE`；首页编码原值保留。相关回归通过。

**测试统计：**新增回归先复现失败，修复后 5 项通过；按指定命令运行全部病历模块测试，**261 项通过**。未运行后端全量测试、真实模型请求或重新评分。r13 报告仍是修复前基线，不能据此宣布 M4 内容验收通过。