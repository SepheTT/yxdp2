已完成，`RULESET` 升至 `patient_record_facts/12`，未提交代码。

1. **队列与配置**

   OCR、文书整理保留原队列和 `max_jobs=1`。事实整理移至 `arq:patient_record_facts`，由 `PatientRecordFactsWorkerSettings` 消费。

   | 配置项 | 默认值 | 含义 |
   |---|---:|---|
   | `PATIENT_RECORD_FACT_MAX_JOBS` | 3 | 每个事实 worker 并行任务数 |
   | `PATIENT_RECORD_FACT_CONCURRENCY` | 8 | 每份病历的并行请求上限 |
   | `PATIENT_RECORD_FACT_RUN_SECONDS` | 840 | 单次运行软时限，单位秒 |

2. **流水线与租约**

   完成一项就保存并补发下一项，不等待最慢项。逐项写回保留租约，最终收尾才释放；提交前再次检查租约，过期则回滚。超时后未提交项保持待处理，下次继续。不同病历独立持有租约。

3. **模型契约与摘录**

   ```json
   {
     "facts": [{
       "ref": "u1",
       "dimension": "diagnosis",
       "fields": {"name": "肺炎", "code": "J18"},
       "additional_sources": [{"ref": "u2"}]
     }],
     "no_fact": [],
     "needs_review": [],
     "failed": []
   }
   ```

   保留可选 `uncertain`、`combination_unclear`。程序按原有空白规范化匹配，选择覆盖来源字段的最短连续原文片段。核心字段不合格拒绝整条，次要字段不合格删除并标待核对；发布重新校验保持执行。

4. **输出估算**

   预计减少约 **20%**：21 万降至 **16.8 万 token**。另提示省略可选 null、默认 false，收益未计入。相同处理路径仍按约 **274 次调用**预算，未进行真实模型测速。

5. **测试**

   最终指定病历模块测试：**237 项全部通过**。包含 11 项新增提速测试；脚本语法和 diff 检查通过。未跑后端全量测试。

6. **部署**

   两份开发脚本和 README 已更新，compose 未修改。部署需新增事实 worker，协调处理旧队列遗留任务。默认单 worker 最多约 **24 路请求**，应按院内容量调节。未操作开发服务、连接开发库或发送真实模型请求。

完整证据见 [m4-speed/README.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m4-speed/README.md)。

**READY：实现与离线验证完成；院内吞吐仍待实测。**