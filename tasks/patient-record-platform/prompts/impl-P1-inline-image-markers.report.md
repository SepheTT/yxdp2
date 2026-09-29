已实现并完成离线验证。**现有版本尚未补算、索引尚未重建**；未启停服务、连接数据库、调用真实模型或提交代码，未编辑指定的并行任务文件。

**1. 最终判定结果**

仅处理电子页的小图片；明确签名标签优先，同一行左右正文紧邻才判为句中手写，其余保守归 `other`，仍保留标记。

| 样本 | signature | handwriting_inline | other | 合计 |
|---|---:|---:|---:|---:|
| s4 | 203 | 2 | 45 | 250 |
| s5 | 141 | 0 | 15 | 156 |

全部句中手写实例，左右最多各12字：

| 页码 | 左侧 | 右侧 |
|---|---|---|
| s4 第27页 | `3.我` | `(同意/拒绝)在治疗中医` |
| s4 第27页 | `我对以上情况表示理解，我` | `接受术后疼痛治疗(使用镇` |

最终收紧了正文角色词的判断，因此部分签名候选留在 `other`。s5 无句中手写实例。

**2. 元数据与展示**

元数据存入 `document_content_units.content_json.inline_images`，原转写不变：[patient_record_processing.py:225](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_processing.py:225)。

QA 阅读/索引插标记，`evidence_text` 保留原文：[patient_record_sourceqa_chunks.py:110](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_sourceqa_chunks.py:110)。引用收据使用原文，标记无法通过原文字面校验。

转写界面使用区别样式，并显示指定页提示：[RecordTranscript.tsx:77](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/patient-records/RecordTranscript.tsx:77)、[patient_record_scan_hint.py:20](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_scan_hint.py:20)。

**3. M4 不变证明**

默认输入投影排除新增展示元数据。s4/s5 共123页输入等值检查通过；历史录制严格命中 **196 / 366 / 218** 次请求，缺失请求、未重放单元均为0，事实与逐工作项结果完全一致。[重放证据](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p1-inline-image-markers/replay-results.json)

**4. 补算与重建**

无需重新 OCR 或事实整理。补算后重建 Source QA **v3**：

```sh
"$PRP_PY" scripts/patient_record_inline_images_backfill.py \
  --dsn "$PRP_DSN" --version-id "$VERSION_ID" --original "$PDF" --apply

"$PRP_PY" scripts/patient_record_sourceqa_index.py \
  --user-id "$PRP_OWNER_ID" --version-id "$VERSION_ID"
```

s1/s4/s5 完整参数、预览步骤和执行边界已写入 [RUN.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p1-inline-image-markers/RUN.md)，明确由 Claude 执行。索引重建会使用既有 embedding 接口。

**5. 测试统计**

综合离线测试 **100通过、16跳过、0失败**；跳过项为15项数据库集成测试、1项子进程测试。最终受影响回归42项全通过；前端7项 DOM 测试、6条标记断言及 TypeScript 检查通过。

详细规则、文件行号和日志见 [REPORT.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p1-inline-image-markers/REPORT.md)。