已实现“扫描识别”提示，未提交或切换分支。

**判断依据**：内容单元的来源保存在 `source_json.method`，读取时由 [patient_record_scan_hint.py:33](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_scan_hint.py:33) 判断。OCR 单元标记 `recognition: "ocr"` 和 `scan_origin: true`；普通电子文字层不标记。逐条核对发现，60 条中的 **50 条**位于几乎全页为图像的扫描 PDF，但其预置劣质文字层被记作 `text_layer`。这类单元按已有的图像覆盖信号（≥95%）回退标记 `scan_origin: true`，不误称本次解析做了 OCR。

**显示位置**：原件对照和转录视图、表格对照、分类事实的每条出处、页内搜索结果，以及四个病历工具的相关结果卡均已接入提示。工具出处中的标记也随出处对象持久化，供 M2 问答使用。入口分别见 [阅读投影:157](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_reading.py:157)、[事实读取:765](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/api/v1/patient_records.py:765)、[搜索:131](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_access.py:131)、[工具出处:69](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_tools.py:69) 和 [结果卡:13](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/chat/PatientRecordResultCard.tsx:13)。质量评级、分类整理和文书切分逻辑未改。

**手写**：现有 OCR 单元没有可靠的手写类别；只有可能误报的页级 `suspected_handwriting` 信号。因此触发时单独显示“本页疑似手写”，不把具体事实断定为手写。60 条中 5 条所在页触发该信号；其余仍由扫描提示覆盖。

**60 条核对结果：60/60 将由所在主块或表获得提示**，其中 10 条来自明确的 OCR 单元，50 条来自扫描 PDF 的预置文字层。逐项依据见 [核对结果](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/scan-hint/critical-error-audit.json)；这不代表识别错误已被修正，也不代表每条都已成为分类事实。

前端病历测试 **55/55**、能力回归 **8/8** 通过；TypeScript 检查通过，chat 相关 8 个测试文件通过。后端已写 9 项针对性测试，Python 编译检查通过；测试环境在隔离 Redis 绑定端口时收到 `PermissionError`，病历模块回归的 33 个模块均未进入断言。需由 Claude 在可绑定端口的隔离测试环境复跑，记录见 [验证报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/scan-hint/README.md)。