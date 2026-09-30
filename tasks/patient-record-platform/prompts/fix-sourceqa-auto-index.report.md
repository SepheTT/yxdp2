已完成修复，未提交、推送、重启或部署。完整文件清单、取舍和复测命令见[实施报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/sourceqa-auto-index-report.md)。

主要改动：

- `database_pg.py`：纳入启动建表；新增 `status/attempts/error_code/updated_at/lease_token/lease_until`，补列先查 catalog，已有对象跳过 DDL。旧成功索引默认 `complete`。
- 新增 `patient_record_sourceqa_jobs.py`，修改 worker 和文书终态接线：自动调度、每 10 秒补漏、检查 projection、跳过有效索引、租约去重。普通错误最多尝试 3 次，授权/禁用错误直接失败。
- 任务使用现有 **`arq:patient_record_facts` 队列**，不占 OCR/文书整理单并发队列。身份使用**当前启用的上传者账号**，继续执行原 ACL 和作废检查。
- `patient_record_sourceqa_index/service.py`、`vector_qdrant.py`：手动与自动共用 builder；保留授权错误类别；索引缺失、建立中、失败、过期均返回中文提示。
- `patient_record_processing.py`、`api.ts`、`RecordProgress.tsx`：增加“问答索引”进度及轮询停止条件。
- 补充自动索引、启动迁移和前端测试。原有用户改动保留。

验证结果：

- 标准 `python -m unittest tests.unit.<模块> -v`：测试引导启动隔离 Redis 时，被沙箱禁止绑定端口，未执行用例。
- 辅助离线加载测试：**68 项中 67 通过，1 项真实 PG 连接被沙箱拒绝**；新增自动索引测试 **23/23 通过**。
- `node --import tsx --test src/components/patient-records/RecordProgress.dom.test.tsx`：**4/4 通过**。
- `git diff --check`：通过。

**可进入 Claude 审核；发布验收 NOT READY**：真实 PG 建表/补列及 Redis 去重、租约恢复仍需沙箱外验证。既有 151 片段病历未处理。