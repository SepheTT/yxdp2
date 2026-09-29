你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支 `feat/patient-record-center-phase1`，最新提交 `28baf69ed`。

上一轮你实现了页面"可能有内容未识别"的检测（`uncovered_content`，含一次性补算命令 `app.services.patient_record_coverage_backfill`）。标定当时只用了核对清单上的页面。Claude 随后在开发库上对 s3 整份病历（119 页）做了一次**试算**（没有写入），结果发现大面积误报。

# 证据

试算中触发的页：19、55、57–114（几乎全部护理记录页）。这些页全部是由 `table_line_deficit` 这条规则触发的。例如：

    {"page_no": 67, "triggered": true, "regions": [{"visual_bbox": [167.8, 49.2, 1798.7, 2976.4], "basis": "table_line_deficit"}]}

其中第 67、74、82、85、86、91、108、110 页在独立判定里转录是完整的（参照 `tasks/patient-record-platform/evaluation/transcript-coverage.json`，complete=true），第 19 页是 CT 报告。这些都应视为误报。

Claude 的判断：护理记录单是整页打满格线的表格，很多行只有格线、没有字。`table_line_deficit` 把这些空格子行也算成了"可见行"，因此"可见行数"远超"转录行数"。**只有真正写了字的行才应该计入。**

# 要求

1. **修正行数统计**：计入"可见行"的，只能是含有文字墨迹的行，即去掉表格线后仍有足够文字笔画的行。只有格线的空行不计。请核对"转录折算行数"的算法是否合理。
2. **扩大标定集**：
   - s3 全部 119 页、s2 全部 17 页、s1 全部 49 页都要试算；原件路径和 parse run 见下方。
   - 应当触发：s3 第 55、62 页（两页已知有转录行被丢失）。
   - 应当不触发：s1 全部；s3 中 `transcript-coverage.json` 判为 complete 的页；s3 的 CT、超声、心电图报告页，例如第 16–23 页。
   - 其余页（没有标准答案的护理记录页）逐页列出结果，并说明理由。你可以打开页面图片自己判断：从原件渲染后，看是否真有**印刷或手写内容**没有被转录框覆盖。
3. **读取开发库做离线试算**：本任务**允许以只读方式**连接开发库 `postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_dev`，用补算命令的试算模式（**不加 `--apply`**）。**不准写库。**
   - s1：parse run `f988773d-1848-4b71-bbd0-265e7da952c6`，原件 `/Users/ryan/.yxdp2/storage-prp-dev/uploads/f660220a-48e6-4c4f-b3e5-794c7c12887d.pdf`
   - s2：parse run `2ccbb73f-e7b6-4cb4-bd4c-e96e51272b14`，原件 `/Users/ryan/.yxdp2/storage-prp-dev/uploads/87b49957-a15e-4c6b-8a82-f1bcd3637cab.pdf`
   - s3：parse run `30eaf24f-0d1b-43b4-ae10-f161bf0ca777`，原件 `/Users/ryan/.yxdp2/storage-prp-dev/uploads/a46a5e2f-6dff-4c29-adc9-8d6efd94b1db.pdf`
4. **判定标准**：宁可少报，不要误报。满页误报会让"需核对"失去意义。第 38 页这类缺失内容仍位于转录框内的情况，本方法本来就检测不到，继续作为已知盲区记录即可。
5. **测试**：用真实页面补充回归测试，覆盖护理记录的空行这类情况。

# 测试与纪律

- 只跑改动涉及的测试，以及全部病历模块：

      cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
      export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
      export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
      export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
      /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'

  **不要跑**后端全量测试。
- 不要 commit、push、切换分支，也不要启停服务。
- 开发库只能以只读试算方式访问；不发真实的模型或 OCR 请求；不读 `.env`。
- 不改 `patient_record_facts*.py`，不改 `evaluation/` 下的文件。
- 证据放在 `tasks/patient-record-platform/evidence/m2-coverage-hint/fix1/`。

# 最终回复

用中文写明以下内容：

1. 根因与修改内容；
2. 三份病历逐页的触发结果：先分别列出"触发"和"不触发"的页号，再单独列出你判断为误报或漏报的页，并逐页说明理由；
3. 测试统计。
