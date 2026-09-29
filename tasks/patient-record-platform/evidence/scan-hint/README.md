# 扫描识别提示：阶段 1 收口证据

## 判断依据

`document_content_units.source_json.method` 保存解析单元的 `ocr` / `text_layer` 来源；阅读、搜索和事实出处均在读取时投影，不改写原始事实或质量评级。电子页内的 OCR 单元直接标注。对于已有 OCR 文字层的扫描 PDF，`text_layer` 只说明 PyMuPDF 从 PDF 抽取到了文字，不能证明它是可靠的电子原文。仅在页面 `recognition_method=text_layer+ocr` 且已有 `native_layout.image_coverage >= 0.95` 时，回退为 `scan_origin=true`。它保留 `recognition` 为空，不误称本次解析器对该单元做了 OCR。其他纯文字层单元不标注。

`scan_origin` 进入页面单元、搜索命中、事实出处及四个工具的相关结果和已持久化的出处对象。显示文字为“扫描识别，关键内容请看原件”。四个工具中的概况只提供页级汇总和提示，无逐项出处。

## 60 条逐项核对

运行 `python3 tasks/patient-record-platform/evidence/scan-hint/audit_critical_errors.py`，逐项读取 `critical-errors.json` 指定的样本、页码、主块/表编号及冻结转录快照，不读取开发数据库。逐条判断见 [critical-error-audit.json](critical-error-audit.json)。

|来源|数量|新增提示|
|---|---:|---:|
|单元明确为 OCR（s2 2 条、s3 8 条）|10|10|
|扫描 PDF 的预置文字层；整页图像覆盖至少 95%（s3）|50|50|
|合计|60|60|

这表示 60 个已定位的主转录块/表在展示时都有提示；它不表示识别内容被修正，也不表示每个错误都已进入分类事实。

## 手写

MinerU 单元类别未提供可靠的手写类别。现有 `suspected_handwriting` 是页级启发式质量信号，可由护理表单文字触发，并非手写字形证明。仅在信号触发时显示“本页疑似手写，关键内容请看原件”，在出处中传递 `page_handwriting_signal=true`；不把某个事实断定为手写。60 条中 5 条所在页有此页级信号，其余 55 条由扫描提示覆盖。s2 两条签字日期仍由 OCR 扫描提示覆盖。

## 验证

- 前端先写失败测试；最终 `npm run test:patient-records`：55/55 通过。
- `npm run test:phase0-capabilities`：8/8 TAP 项通过，脚本退出码 0。
- `npx tsc --noEmit -p tsconfig.json`：通过。
- chat 相关的 8 个文件以 `node --import tsx` 执行，通过；两个原始 `npm run` 脚本中的 `tsx` 可执行文件因沙箱拒绝创建本地 pipe 而未运行测试。
- 后端改动测试已写；`python3 -m unittest ...test_patient_record_scan_hint` 在隔离 Redis 绑定 `127.0.0.1:0` 时收到 `PermissionError: Operation not permitted`，未进入测试。结束前尝试 `python3 -m unittest discover -s backend/tests/unit -p 'test_patient_record*.py'`，33 个模块均在同一导入前置条件处失败，未执行断言。`py_compile` 对所有改动的 Python 文件通过。病历模块后端回归需由 Claude 在允许绑定端口、使用隔离测试库的环境运行。
