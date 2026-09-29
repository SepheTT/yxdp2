你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`）。Claude 在浏览器实测 M1 时发现了身份识别的缺陷，请修复 `tasks/patient-record-platform/evidence/m1-browser/FINDINGS.md` 中的 **B1、B2、B3**。

**只改后端。** 另一个任务正在同时修改 `frontend/`，不要碰前端文件。

# 必读

- `tasks/patient-record-platform/evidence/m1-browser/FINDINGS.md`
- `backend/app/services/patient_record_identity.py`（尤其是 `_read_page`、`extract_rules`、`ground_candidates`、`collect_candidates`）
- `tasks/patient-record-platform/prompts/impl-M1.3.prompt.md`：原任务的要求，仍然有效。原文逐字校验、禁止采用模型坐标、拒绝回退结果等约束一律保留

# 要求

1. **B1**：电子版文字层的"按位置配对"。
   - 用 PyMuPDF 取得带坐标的词或文字片段（words 或 spans），以及页面的旋转和坐标变换。
   - 找到标签（病案号、住院号、门诊号、身份证号、住院次数所在的"第 N 次住院 / 入院"、入院日期等）后，在同一视觉行、标签右侧取最近的值；同一行没有时，再在正下方的小范围内寻找。
   - 值必须满足该字段的格式：病案号 / 住院号 / 门诊号至少含 4 位数字，只允许字母、数字和常见分隔符；住院次数为阿拉伯数字或中文数字；身份证号为 15 位或 18 位。
   - 配对得到的候选仍然必须能在页面文字中找到原文，并记录坐标（坐标由解析器提供，可以采纳）。
   - 纯文本规则**不得跨行**匹配。
2. **B2**：医院名只能取自独立成行的标题或抬头文字，例如整行只有医院名、或整行以"医院"结尾且较短、或位于页面上部 / 字号较大。句子中间的片段不能作为候选。
3. **B3**：`backend/app/api/v1/patient_records.py` 中 `(%s::text IS NULL OR v.status=%s)` 已由 Claude 临时修正。请补充"不传 status"的接口测试，并用 grep 排查同类的 `%s IS NULL` 写法，一并修复。

# 测试（先写测试，并且必须使用真实样例）

- **用真实的样例 1 PDF**：`docs/病历导出/山东省_济南市儿童医院_1217263_20260301.pdf`。它在仓库内，可以直接作为测试输入；也可以复制到 `backend/tests/fixtures/patient_identity/`。
  - 测试必须走**实际运行时的** `_read_page` 文字层路径（这是一个电子页，不走 OCR），断言：病案号为 `1217263`，住院次数为 `2`，医院候选中包含"济南市儿童医院"或"山东大学附属儿童医院"，并且**不包含**"A"或"凡可由医院"这类错误值。
- 保留原有基于 OCR 文本的测试（扫描件走 OCR 路径时仍然会用到）。
- 补充 B3 的回归测试。

运行环境：

    cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
    export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
    export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
    export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
    /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <模块> -v

完成后跑全量测试，并与 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt` 比对，不允许出现新增失败。已知情况：沙箱中与 `ps` 相关的 5 条失败；`test_medication_order_safety_readiness_scripts` 在全量运行中存在偶发失败。

# 纪律

不要 commit、push 或切换分支；不连接应用库或 `pharmacy_review_prp_dev`；证据放到 `tasks/patient-record-platform/evidence/m1-fixB/`。

# 最终回复

用中文写明：改动文件、位置配对的算法说明、样例 1 的实际识别结果、测试统计、全量比对结果、未核实事项。
