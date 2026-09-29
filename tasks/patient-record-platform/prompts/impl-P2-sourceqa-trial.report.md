已完成**先设计、先写隔离测试，再实现**。试验默认关闭，未调用真实模型、连接数据库、启停服务或提交代码。

设计及逐条文件行号见 [DESIGN.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-sourceqa-trial/DESIGN.md)。

| 设计问题 | 实现方案 |
|---|---|
| 检索范围 | 新增 `patient_record` scope，精确绑定 document/run/projection；写入现有隔离 Qdrant collection。作废实时拒绝，合并不扩大范围，新上传不切换旧会话。 |
| 权限 | 专用授权上下文，复用病历用户、会话、版本权限，不借用 KB 成员权限。 |
| 阅读 | 复用准入、预算、编号和模型证据视图；适配同版页、父级邻接及原文读取。表格作为文本表，不冒充已验证结构表。 |
| 作答与安全 | 共用 Source QA 提示词、生成循环及引用检查；增加限定语与对象保留、缺失不作事实、原文逐字重验、扫描提示。 |
| 模型 | 固定 `qwen3.8-27b`、thinking off，无回退，不修改全局路由。本试验选择 `source_qa/v2`，不执行 enhanced 的 answerability 等步骤。 |
| 入口与展示 | `PATIENT_RECORD_QA_ENGINE=source_qa`；接受请求时冻结引擎，正文和逐条引用落库、展示并可打开原页。 |
| 范围 | 保留六步流程；未接 pi、未部署、未修改第三层事实整理。 |

实现还包括索引 CLI、真实隔离探针、`run-dev6.mjs` 全题运行适配，以及正文＋引用评分支持。

**验证：Python 233 项通过、2 项跳过；前端展示测试、TypeScript 检查通过。**真实数据库、Qdrant、浏览器交互及效果测试尚未执行，详见 [RESULTS.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-sourceqa-trial/RESULTS.md)。

Claude 按 [RUN.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-sourceqa-trial/RUN.md)：

1. 为 s1、s4、s5、s2、s3 固定版本建立索引。
2. 配置病历检索端点授权、打开试验开关，运行 30题×2。
3. 补跑真实隔离和浏览器验证，再评分比较。**旧基线需使用相同正文口径重新评分**，避免整段引用中的未回答事实虚增命中。

预计**叙述概括、诊断比较、跨段关联**更可能改善，因为直接阅读原文，减少六步中间提取的信息损失；**完整清单、密集表格、长时序和扫描数值题**可能更差，受读取预算、文本表结构和 OCR 误差限制。限定语检查也较保守，可能拒绝合法改写，需单独统计。

**READY：隔离试验实现；NOT READY：真实效果及发布结论。**

