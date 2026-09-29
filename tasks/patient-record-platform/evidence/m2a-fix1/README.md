# M2-A fix1 验证报告

## 修改和规则前后对比

仅修改页面质量服务及专项测试，规则版本升至 1.1。新增 `affects_grade`，定级只读取已触发且参与定级的信号，`quality_reasons` 也只列定级原因。原始信号值、转录文本和原始响应保留。

| 信号 | 原规则 | 新规则 |
|---|---|---|
| 电子页 numeric_conflict | 低可信度 | 不定级；原数字差异保留，表格 structure_issues 记录“表格结构与原文数值尚未对齐” |
| OCR 页 numeric_conflict | 不检测 | 仅两个来源中唯一同名、同单位字段的值冲突才降级；按数值比较，5 和 5.0 等价；不比较整页数字集合 |
| ocr_coordinate_frame_unverified | 所有 OCR 页需核对 | 文档 location_metadata 说明；原页信号仅保留记录；横向/旋转页另记 page_location_unverified，不降低文字等级 |
| 缺 bbox、缺块结构、表格缺 HTML/检测失败 | 需核对或低可信度 | 作为定位或结构记录，不定级 |
| untranscribed_image | 任意图片需核对 | 单块面积至少 8%、中心在页高 10%–90%，且有正文文字线索；或面积至少 35% 且 OCR 非空白文字少于 100，才参与定级 |
| 手写线索 | 护理、签名或手写词均触发 | 原线索保留；单独“护士签名”表头及手写引号内内容的印刷填写说明不单独定级；护理正文线索仍提示 |
| native_layout | 信息级 | 明确 affects_grade=false，仍不定级 |
| 水印、正文过少、OCR 失败、映射异常 | 降级或失败 | 保留；水印针对选用的 OCR 正文；大图文字过少仍保护混合页覆盖度 |
| OCR 乱码、异常重复 | 无独立信号 | 至少 3 个替代或异常控制字符为低可信度；重复占比至少 80% 且并非仅水印时需核对 |

五档等级、原文选择、页号映射、OCR 分批和失败处理不变。电子页补 OCR 的失败仍按既有失败契约处理。

## 验证边界

原 PDF 和既有 ParseResult 回放；没有真实 OCR 请求。回放脚本阻断全部数据库和网络连接，保留输入哈希、逐页信号、结构问题和子 PDF 渲染比对。既有真实 OCR 的 s2.json 仅只读核对：17 页均为需核对，均触发坐标限制，另有一页手写词线索。

样例 1 第 35、49 页经 OCR 后为较可靠，第 34 页疑似空白；所有电子正文和混合页均较可靠。表格对齐问题仍在结构质量中。图片含文字、护理表单疑似手写仍是启发式，不代表已逐页目视验收；打印护理正文表单仍可能误报，保留这一限制供 Claude 对照原页。

Now：本次分级修正和离线验证。Later：Claude 对照原页核实。Not needed：真实 OCR、前端、持久化及模型或部署变更。未 commit、push 或切换分支。

## 复现

在本工作目录设置用户指定的 `TEST_PG_DSN`、`PYTHONPYCACHEPREFIX` 和 `PYTHONPATH`，使用 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`：

```sh
# 专项（137 项，包括本模块 23 项）
python -m unittest tests.unit.test_patient_record_pages tests.unit.test_patient_record_identity tests.unit.test_patient_record_identity_fixb tests.unit.test_vlm_ocr_parser_batch_config tests.unit.test_pdf_router -v
# 全量
python -m unittest discover -s backend/tests -p 'test_*.py' -v
# 离线回放和全量失败身份比对
python tasks/patient-record-platform/evidence/m2a-fix1/replay_samples.py
python tasks/patient-record-platform/evidence/m2a-fix1/compare_baseline.py
```

## 回放等级统计

| 样例 | 页数 | 较可靠 | 需核对 | 低可信度 | 识别失败 | 疑似空白 |
|---|---:|---:|---:|---:|---:|---:|
| 1 | 49 | 48 | 0 | 0 | 0 | 1 |
| 2 | 17 | 17 | 0 | 0 | 0 | 0 |
| 3 | 119 | 55 | 58 | 6 | 0 | 0 |

## 非较可靠逐页清单

| 样例 | 页号 | 等级 | 原因 |
|---|---:|---|---|
| 1 | 34 | 疑似空白 | 没有文字、图片或矢量内容，疑似空白 |
| 3 | 9 | 低可信度 | OCR 只识别到重复水印，不能视为正文；正文图片面积大但识别文字很少 |
| 3 | 21 | 低可信度 | OCR 只识别到重复水印，不能视为正文；正文图片面积大但识别文字很少 |
| 3 | 22 | 低可信度 | 正文图片面积大但识别文字很少 |
| 3 | 23 | 低可信度 | 较大正文图片疑似含未转录文字；正文图片面积大但识别文字很少 |
| 3 | 24 | 低可信度 | 较大正文图片疑似含未转录文字；OCR 只识别到重复水印，不能视为正文；正文图片面积大但识别文字很少 |
| 3 | 33 | 低可信度 | OCR 只识别到重复水印，不能视为正文；正文图片面积大但识别文字很少 |
| 3 | 57 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 58 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 59 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 60 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 61 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 62 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 63 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 64 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 65 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 66 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 67 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 68 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 69 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 70 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 71 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 72 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 73 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 74 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 75 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 76 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 77 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 78 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 79 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 80 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 81 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 82 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 83 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 84 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 85 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 86 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 87 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 88 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 89 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 90 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 91 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 92 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 93 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 94 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 95 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 96 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 97 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 98 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 99 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 100 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 101 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 102 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 103 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 104 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 105 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 106 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 107 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 108 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 109 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 110 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 111 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 112 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 113 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |
| 3 | 114 | 需核对 | 扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单） |

## 最终测试结果

- 修改断言后、改实现前：16 项，2 条失败，见 tests-before.txt。
- 最终专项：137 项全部通过（页面质量模块 23 项），18.035 秒；含三份样例全页分级、记录信号、表格结构、定位、小图/正文图、乱码重复、同字段双源冲突和等价数字断言。
- 最终全量：Ran 10382 tests in 203.200s；FAILED (failures=91, errors=219, skipped=63)。
- 原始基线 306 条失败身份；本次 310 条。新增 5 条，全部与既有 M2-A 记录的 5 条沙箱 ps 失败一致；未解释新增失败 0。
- 基线中的 test_medication_order_safety_readiness_scripts 偶发失败本次未出现。
- 首轮全量同为 10,382 项、91 failures、219 errors、63 skipped（193.280 秒），随后补数值格式等价处理及断言，再完成上述最终全量。
- 数据库隔离日志仅 pharmacy_review_prp_test；网络隔离日志记录的是被阻断尝试，不是真实 OCR 请求。回放脚本阻断全部 DB/网络连接。
- 最终回放 166/166 个 OCR 子 PDF 页与原页 36 DPI 渲染逐像素一致；不代表 OCR 文本准确性或视觉人工验收。
- 原适配器文件哈希与 M2-A 交付一致。本次只改 patient_record_pages.py、对应测试和 m2a-fix1 证据。

### 基线差集（逐项保留）

- FAIL: test_a_live_self_written_receipt_verifies (unit.test_document_distillation_process_identity.ReceiptVerificationTests.test_a_live_self_written_receipt_verifies)
- FAIL: test_pid_reuse_is_caught_by_the_recorded_start_time (unit.test_document_distillation_process_identity.ReceiptVerificationTests.test_pid_reuse_is_caught_by_the_recorded_start_time)
- FAIL: test_receipt_written_before_the_process_started_is_rejected (unit.test_document_distillation_process_identity.ReceiptVerificationTests.test_receipt_written_before_the_process_started_is_rejected)
- FAIL: test_receipt_written_by_a_fresh_subprocess_binds_to_that_process (unit.test_document_distillation_process_identity.LiveSubprocessBindingTests.test_receipt_written_by_a_fresh_subprocess_binds_to_that_process)
- FAIL: test_two_worktrees_resolve_disjoint_worker_settings_and_live_receipts (integration.test_document_distillation_runtime_queue_e2e.DocumentDistillationRuntimeQueueE2ETests.test_two_worktrees_resolve_disjoint_worker_settings_and_live_receipts)

**READY**：完成本次离线分级修正与基线回归要求。
