已实现，保留原有未提交改动；未连接开发库、调用真实模型、启停服务或提交。

1. **文书接入**：读取第二层目录的 `document_id / document_type / unit_ids / start_page / end_page`，并绑定到 v2 projection。见 [patient_record_sourceqa_index.py:48](backend/app/services/patient_record_sourceqa_index.py:48)。完整核实记录在 [DESIGN.md](tasks/patient-record-platform/evidence/p2-sourceqa-trial/fix2/DESIGN.md)。

2. **切片与阅读**：同文书、同页连续单元合并，目标约 1000 字、一般不超过 1500 字；长表按物理行拆分，附不可引用的表头上下文，保存物理单元字符区间。阅读仅在同文书内展开，沿用 24,000 字节／3 次预算，未读部分记录缺口。见 [切片规则:15](backend/app/services/patient_record_sourceqa_chunks.py:15)、[阅读规则:55](backend/app/services/patient_record_sourceqa_reading.py:55)。

3. **Q03 名称检查**：现有机制**不能拦截中文“长期／临时医嘱单”错配，也不会触发纠正**。已用测试确认并记录原因，未新增门禁。

4. **测试**：指定测试 **38/38**；新增及名称保真回归 **17/17**。扩展边界检查 **5/6**，失败涉及两个与 HEAD 完全一致的既有 KB 函数白名单，未改动。详见 [RESULTS.md](tasks/patient-record-platform/evidence/p2-sourceqa-trial/fix2/RESULTS.md)。

5. **Claude 后续**：当前第二轮结束后，按 [RUN.md](tasks/patient-record-platform/evidence/p2-sourceqa-trial/fix2/RUN.md) 重建五份 v2 索引，检查回退页与 ready 指针，再以新会话复跑并另存结果。前轮结果也需按修正后的继承行评分口径重评。