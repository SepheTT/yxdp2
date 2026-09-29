已逐张处理全部 **43 页**，生成 [s5 候选答案目录](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evaluation/gold-candidates/s5) 下的 43 个 JSON 文件。

| 维度 | 条数 |
|---|---:|
| 基本信息 | 92 |
| 诊断 | 161 |
| 医嘱／用药 | 74 |
| 检验 | 18 |
| 检查报告 | 37 |
| 生命体征 | 56 |
| 手术／操作 | 56 |
| 费用 | 59 |
| **合计** | **553** |

**不可辨认 4 条**：均在 p001，为被遮盖的身份字段。

相对最没把握的是 **p025**（影像报告小字密集）、**p041、p043**（长编码及连续零较多），建议优先复核。

未读取系统结果、运行 OCR、调用模型 API、连接数据库或服务；未 commit。