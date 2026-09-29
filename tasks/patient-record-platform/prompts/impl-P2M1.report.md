M1 代码已落地，未提交。**验收状态：NOT READY**——仍缺真实 PostgreSQL 和浏览器验证。[完整交付报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2m1/REPORT.md)

1. **共用层下沉**

授权、解析绑定、页产物哈希校验、搜索遍历集中到 `patient_record_access.py`。旧 API 保留参数、默认阅读视图、搜索每页 20 条及错误行为；原有页读取和搜索共 **16 项回归通过**。

2. **工具与出处字段**

| 工具 | 主要输出 |
|---|---|
| `patient_record_overview` | 就诊、版本、页数、八维计数、目录、分类状态、失败／未完成／低可信度页 |
| `patient_record_list_records` | 原值事实、全部 `sources`、质量、`total/next_cursor`；内部全量遍历 |
| `patient_record_search` | 关键词、位置、snippet、出处、`total/next_cursor/unsearched_pages` |
| `patient_record_read_original` | 原文、表头、相邻单元、质量、出处、`continuation` |

出处必含 `source_ref、qa_run_id、tool_call_id、encounter_id、version_id、parse_run_id、upload_document_id、page_no、unit_id、representation、start/end、excerpt、quality、original_page_url`，以及接收人、内容哈希和返回登记状态；分类来源另带批次、occurrence、atom 等追溯字段。

搜索／分类出处不能直接引用；原文成功返回后才获得引用资格。表格行覆盖函数已实现，**未接入问答流程**。

3. **绑定与分流位置**

- [绑定校验：patient_record_chat.py:37](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_chat.py:37)
- [绑定接口：chat.py:5206](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/api/v1/chat.py:5206)
- [病历消息分流：chat.py:4300](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/api/v1/chat.py:4300)，早于 `4324` 的 pi 检查。
- 前端已接选择器、固定版本显示、四种记录卡、原页和“用新版新建对话”。

4. **测试统计**

- 后端隔离回归：**62/62 通过**，其中新增 M1 **25 项**。
- PostgreSQL 集成测试：新增 **3 项，未执行**。
- 指定病历模块命令：已尝试；Redis fixture 绑定本机端口被拒，产生 **4 个导入错误，未执行业务用例**。
- 前端病历：**16 个文件通过**；能力边界测试、11 个现有 chat 测试文件、TypeScript 检查通过。

5. **剩余风险**

真实数据库迁移／事务、三份样例遍历及浏览器原页定位仍待验证。搜索每个分页请求会重扫固定版本，长病历性能尚未实测。原文采用 **8000 UTF-8 字节的保守 token 上界**，并非模型 tokenizer 精确计数。

未调用模型、连接开发库、启停服务或修改 `agent-runtime/`；保留其他任务改动。