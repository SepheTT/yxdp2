你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`）。M2-A（`backend/app/services/patient_record_pages.py`）已经实现，但 Claude 审核发现**质量分级过度报警**，需要修正。

# 问题（证据见 `tasks/patient-record-platform/evidence/m2a/sample-page-statistics.json` 与 `tasks/patient-record-platform/evidence/m2a-real/s2.json`）

用回放夹具跑出的结果：样例 1（电子版）49 页中有 20 页为"低可信度"；样例 2（打印后扫描，OCR 质量很好）17 页全部为"需核对"；样例 3 印刷页也全部为"需核对"。用真实云端 OCR 跑样例 2，同样 17 页全部为"需核对"。

提示过多，医生会学会忽略，真正有问题的页反而会被淹没。根因是把**系统层面**和**表格结构层面**的问题，算成了"这一页的内容不可信"：

1. `numeric_conflict` 让全部 20 页电子混合页变成低可信度。但电子页的数值以文字层为准（这是设计约定），与 OCR 结果不一致只能说明 OCR 或切分有差异，不代表文字层转录有问题。
2. `ocr_coordinate_frame_unverified` 在每一个经过 OCR 的页面上都会触发。它的起因是适配器不回报旋转信息，这是系统局限，不是某一页的问题。
3. `untranscribed_image` 把条形码、签名、印章这类小图也当成了风险。
4. 还需要确认 `native_layout` 是否只是一条信息记录，没有影响等级。

# 修正原则

**页面质量等级只回答一个问题："我们展示给医生的这一页文字，能不能信？"**

- 只有**影响转录内容可信度或覆盖度**的信号才参与定级：只识别到水印、图片面积大但识别出的文字很少、疑似手写、OCR 失败、页号映射异常、OCR 页面上的乱码 / 异常重复。
- `numeric_conflict` 在电子页上**不参与**页面定级，改记到表格的结构质量上，例如"表格结构与原文数值尚未对齐"，只影响表格视图。只有在 OCR 页上，而且同一个值有两种来源互相冲突时，才可以参与定级。
- `ocr_coordinate_frame_unverified` 改为文档级或系统级的元数据（定位能力说明），不参与页面定级。只有当页面确实是横向或旋转页，而且坐标映射无法确认时，才作为该页的定位问题记录，同样不降低文字可信度。
- `untranscribed_image` 只有在"较大的图片区域位于正文区域、且很可能包含文字内容"时才参与定级；条形码、签名、印章、Logo 这类小图只作为信息记录。
- 等级结构不变：较可靠 / 需核对 / 低可信度 / 识别失败 / 疑似空白。信号原值要保留，但必须能区分"参与定级的"和"仅供记录的"（例如给每个信号加 `affects_grade` 字段）。
- **不要为了让数字好看而删掉真实风险**：手写页、只有水印的页、识别文字过少的页，必须仍然被标出。

# 期望结果（用回放夹具）

- 样例 1：电子正文页和电子混合页绝大多数为"较可靠"；第 34、35、49 页按实际情况为疑似空白或需 OCR 后的结果。表格对齐问题体现在表格的结构质量上。
- 样例 2：打印扫描页在没有其他风险信号时为"较可靠"。
- 样例 3：手写护理记录页为"需核对"或"低可信度"；只有水印的页为疑似空白或低可信度；打印页为"较可靠"。
- 在报告中逐一列出各样例"非较可靠"的页号及其原因，方便 Claude 对照原页核实。

# 测试

- 修改或新增断言，覆盖以上期望，以及"仅供记录的信号不影响定级"。
- 专项测试全部通过；跑全量测试，与 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt` 比对，不允许新增失败（已知情况：沙箱 `ps` 相关的 5 条失败；`test_medication_order_safety_readiness_scripts` 偶发失败）。
- 运行环境：

      cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
      export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
      export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
      export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
      /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <模块> -v

# 纪律

不要 commit、push 或切换分支；不发送真实 OCR 请求；不连接应用库；证据放到 `tasks/patient-record-platform/evidence/m2a-fix1/`。

# 最终回复

用中文写明：修改点；定级规则的前后对比；三份样例（回放）新的等级统计，以及每个非"较可靠"页的页号和原因；测试统计与全量比对结果。
