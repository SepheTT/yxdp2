# M1 B1/B2/B3 后端修复证据

目标：真实样例 1 电子页经运行时 `_read_page` 正确提出病案号、住院次数和医院标题；拒绝跨行/句中误识别；无 status 的版本列表不再 500。仅修改后端及本目录。未 commit、push、切换分支或修改前端。

## 文件与算法

- `backend/app/services/patient_record_identity.py:93`：继续强制 `value in snippet in page.text`；字段格式、医院整行检查同样约束模型输出。坐标始终来自 parser blocks，模型坐标不采用。模型 mock/远端/schema fallback 拒绝逻辑保持。
- `backend/app/services/patient_record_identity.py:120`：号码至少四个数字，仅字母数字与 `._/-` 分隔符；身份证严格 15 或 18 位；住院次数支持阿拉伯/中文数字。纯文本逐行运行正则，只允许横向空白，不跨行。非法 token 不截短成候选。
- `backend/app/services/patient_record_identity.py:151`：视觉行内取标签右边紧邻的字段值；无值时，在标签横向范围（左扩一字高）、标签底部以下 1.5 字高内寻找最近合法 token。跨列空白不计入标签宽度，不跨邻列借号；只走 parser 坐标路径，OCR 纯文本不做跨行兜底。
- `_visual_text_blocks` / `_read_page`：PyMuPDF `rawdict` 的 spans/字符坐标；垂直重叠达到较小字符高度的 50% 归为同一视觉行，行内按 x 排序，间隙大于 0.45 字高时插入布局空格。原始逆序文字流保留在 `raw_text`；`text` 是解析器重建的页面文字，而非模型改写。原文逐字校验针对该页面文字，不放松 substring 校验。记录原坐标、旋转后的 visual_bbox、rotation/derotation/PDF transformation matrices；配对使用 PyMuPDF 去旋转后的阅读坐标系。
- 医院只接受整行 2–35 个汉字前缀加“医院”的短标题，不从句子中截取片段。规则和模型候选都应用此约束。
- `backend/app/api/v1/patient_records.py:295`：保留 Claude 已有的 `%s::text IS NULL` 修复，本轮未重写该文件。
- `backend/tests/unit/test_patient_record_api.py:110`：无 status 返回 active + voided，显式 active 只返回 active。`reproduce_b3.py` 在测试进程中临时恢复旧 SQL，已证明此回归测试能捕获 500，未修改生产文件。
- 新增 `backend/tests/unit/test_patient_record_identity_fixb.py`：真实 PDF runtime（非 OCR）、字段格式、医院整行/模型约束、同排最近值、下方、多列/空列边界、旋转矩阵、拒绝模型坐标。
- `backend/tests/unit/test_patient_record_identity.py`：保留三份 OCR 文本样例和扫描件 OCR 路径测试；仅将模拟 OCR 的三位编号 `777` 改成满足新格式约束的 `7777`。

## 样例 1

`sample1-result.json` 记录真实文件 SHA-256、两页解析来源和候选坐标。走实际 `collect_candidates` → `_read_page`，两页均为 pymupdf；OCR 被设置为调用即失败，模型被测试替身显式拒绝，无外部模型调用。

第 1 页识别：病案号 `1217263`；住院次数 `2`；医院 `济南市儿童医院`、`山东大学附属儿童医院`；入院日期 `2026年02月24日`。无 `A`、`凡可由医院`。保留两种医院标题供用户确认，不自动合并身份。所有返回候选具有 parser 坐标，并通过逐字原文校验。两页的 `MODEL_NOT_AUTHORIZED` 警告来自测试主动禁用模型，不代表已验证实际模型服务。

## 测试命令

```bash
export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
export PYTHONPATH=$PWD/backend
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest tests.unit.test_patient_record_identity_fixb tests.unit.test_patient_record_identity tests.unit.test_patient_record_api tests.unit.test_patient_record_document_ownership -v
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py' -v
```

- 先写测试：`before.txt` 6 条、4 条失败；B3 由于已有临时修复，通过。边界问题的失败记录见 `boundaries-before.txt`、`column-before.txt`；旧 SQL 500 见 `b3-old-query.txt`。
- 最终相关测试：`focused.txt` **47 条全部通过**。
- SQL 排查：`rg -n -i -U '%s\s+is\s+(not\s+)?null' backend`，未发现其他未定型占位符（`sql-null-audit.txt`）。

## 未核实与范围

未进行浏览器复验、真实 OCR/远端模型调用、运行中的异步 worker 端到端验收；没有重跑或覆盖数据库中此前已生成的候选。真实样例 2/3 的整份 PDF 不在本轮电子页验收范围，原有三份首页 OCR 夹具仍通过。医院规则保守，带括号/其他附加文字的标题可能不产生规则候选，交给后续实际样例再判断，不扩大本轮范围。

## 并行工作导致的全量检查差异

当前前端 `frontend/src/lib/product-capability-registry.json` 新增 3 个 `patient_records.*` 条目，引用 `patient_record_owner_acl`，但 `backend/app/security/product_capability_policy_catalog.py` 的审计目录尚未定义该引用。导致 `test_product_capability_policy_mapping` 的两项检查新增失败：

- `test_frontend_audience_never_widens_backend_minimum_role`：`KeyError: patient_record_owner_acl`。
- `test_registry_policy_refs_are_known_audit_refs`：3 个引用未知。

`check_registry_failure_origin.py` 仅以 `git show HEAD:...` 读取已提交注册表，在测试进程内替换测试输入，未改文件：当前注册表 4 条中 1 failure + 1 error；HEAD 注册表 4 条全部通过（`registry-control.txt/json`）。这是并行注册表接线缺口，与 B1/B2/B3 改动无因果关联；不能据此宣称整个工作区满足“无新增失败”。本轮保持 B1/B2/B3 范围，不替并行任务改注册表或补其他治理目录。

Now：B1/B2/B3 实现和回归验证。待并行任务收口：能力注册表审计引用，之后才可满足整树无新增失败。Not needed：完整解析流水线、全局模型策略变更、前端修改。

## 最终全量结果与结论

- 最终代码全量：**10,359 tests / 185.531s；failures=92，errors=220，skipped=63**（`backend-full.txt`）。末次全量与相关测试后的后端文件 SHA-256 完全一致（`backend-sha256.json`）。
- 按准确失败 test ID 比对指定基线：基线 305 个、当前 311 个；新增 7 个 = 已知 `ps` 沙箱 5 个 + 上述并行前端注册表引用缺失 2 个。基线中的 readiness 偶发失败本轮未出现（少 1 个）。子测试会造成 summary 数量与去重 ID 数量不同。
- `baseline-comparison.json` 未豁免或隐藏这 2 条注册表失败，`unexpected_added_failures` 明确保留它们。
- 测试隔离连接日志唯一数据库名为 `pharmacy_review_prp_test`，没有连接应用库或 `pharmacy_review_prp_dev`。`git diff --check -- backend` 通过。
- **B1/B2/B3：READY。整个工作区“相对基线无新增失败”门禁：NOT READY**，需并行任务修复注册表审计引用后复核。
