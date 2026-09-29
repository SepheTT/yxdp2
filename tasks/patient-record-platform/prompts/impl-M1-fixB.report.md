**B1–B3 已修复，相关测试 47 条全部通过；整树全量门禁仍为 NOT READY。**

改动文件：

- `backend/app/services/patient_record_identity.py`
- `backend/tests/unit/test_patient_record_identity_fixb.py`（新增）
- `backend/tests/unit/test_patient_record_identity.py`
- `backend/tests/unit/test_patient_record_api.py`

B3 保留 Claude 已有的 SQL 类型转换修复；全后端未发现其他未定型的 `%s IS NULL`。

位置配对使用 PyMuPDF 字符坐标重建视觉行，优先取标签右侧最近值，再在正下方限定范围寻找，防止跨列借号。保留原始文字流、旋转矩阵和解析器坐标；纯文本不跨行，逐字校验及模型回退拒绝约束保留。医院仅接受独立短标题。

真实样例 1 实际识别：

- 病案号：`1217263`
- 住院次数：`2`
- 医院：`济南市儿童医院`、`山东大学附属儿童医院`
- 入院日期：`2026年02月24日`
- 无 `A`、`凡可由医院`

全量运行 **10,359 条：92 failures、220 errors、63 skipped**。相对基线新增 7 个失败项：已知 `ps` 沙箱问题 5 个，以及并行前端注册表引用 `patient_record_owner_acl` 缺少后端审计定义导致的 2 个。只读对照已确认归因，未擅自修改并行任务文件。

未核实：浏览器复验、真实 OCR/模型服务、运行中 worker 端到端流程；未更新历史候选。未 commit、push、切换分支或连接应用库。

完整记录：[修复证据与全量比对](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m1-fixB/README.md)。