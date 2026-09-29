你是资深后端兼前端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`）。

# 问题

M4 内容验收时发现：扫描件上有些内容被 OCR **整行丢失**，而页面质量等级没有给出任何提示。例如：

- s3 第 55 页体温单：转录只到曲线区域刻度"80 / 37"为止，下方印着数字的呼吸、血压、入量、出量、大便各行全部缺失；
- s3 第 62 页护理记录：转录几乎为空；
- s3 第 38 页：粘贴的检验单部分缺失。

用户决定：这类页面的识别质量提升放到二期；**一期必须在转录层给出"本页可能有内容未识别，请查看原页"的提示**，避免用户误以为转录是完整的。

# 要求

1. **后端**：在页面解析与质量评估中（`backend/app/services/patient_record_pages.py` 及相关代码，先读懂现有的 `quality_signals` 和 `affects_grade` 机制）新增一个确定性的质量信号，例如 `uncovered_content`：
   - 把页面图像（从原件渲染）二值化后，找出"有深色字迹"的区域，与所有转录单元（选用来源）的坐标框做比对，得到"有字迹但没有被任何转录块覆盖"的区域。
   - 要排除以下内容，不能误报：页边距、页码，浅色水印（二值化阈值要避开灰色水印）、印章、手写签名这类小面积零散的墨迹，以及表格线本身（例如用连通区域的形状过滤细长线条）。
   - 如果没有被覆盖的字迹区域超过阈值（按面积或按"文字行"数量），就触发该信号。触发时**影响质量等级**：页面至少降为"需核对"。同时给出大白话原因，例如"本页可能有内容未识别，请查看原页"，并记录区域坐标，供前端框出。
   - 阈值要用真实页面标定：
     - 应该触发的页：s3 第 55、62 页，以及第 38 页（如果确有未覆盖区域）；
     - 不应该触发的页：s1 全部页（电子版），s3 转录完整的页，例如第 25–37 页中转录完整的页面、第 40–46 页。
     - 可以参考 `tasks/patient-record-platform/evaluation/transcript-coverage.json` 中各页"转录完整"的判定作为参照，但**不要把该文件用作运行时的数据来源**。
   - 页面图片可以从上传原件渲染。测试用的页面图片在 `~/.yxdp2/prp-gold/pages/{s1,s2,s3}/pNNN.png`（2 倍分辨率）；单元坐标在夹具 `backend/tests/fixtures/patient_record_facts/eval_pages/*/content_units.csv` 中。
   - 注意性能：每页的检测应在百毫秒级完成。
2. **前端**：在阅读视图中，对触发该信号的页面：
   - 显示温和的提示条；
   - 在原件上用虚线框出"可能未识别"的区域；
   - 页面列表中的质量标记也随之更新。
   - 沿用现有组件和风格，支持深色模式，文案使用大白话。
3. **已有数据**：已解析的页面在读取时即时计算，或者提供一个一次性补算的命令。选哪种都可以，但要说明理由。

# 测试

- 用上面列出的真实页面写回归测试，覆盖"应触发"和"不应触发"两类，并统计误报与漏报。
- 前端补 DOM 测试。
- 开发过程中只跑改动涉及的测试，**不要跑后端全量测试**。结束前跑：
  - 全部病历后端模块（命令同其他任务：`TEST_PG_DSN=…prp_test`、`PYTHONPATH=…/backend`，`unittest discover -s backend/tests -p 'test_patient_record*.py'`）；
  - 前端：`npm run test:patient-records`、`npm run test:phase0-capabilities`、`npx tsc --noEmit -p tsconfig.json`。

# 纪律

- 不要 commit、push 或切换分支；不要启动或停止服务；不要连接 `pharmacy_review_prp_dev`；不要发送真实模型或 OCR 请求；不要读取 `.env`。
- **不要修改** `patient_record_facts*.py` 和事实相关提示词（另有任务在改），也不要修改 `evaluation/` 下的文件。
- `frontend/tsconfig.json` 中由开发服务产生的改动不算你的改动。
- 证据放到 `tasks/patient-record-platform/evidence/m2-coverage-hint/`。

# 最终回复

用中文写明：检测算法、阈值及标定结果（逐页列出是否触发）、误报与漏报、性能、前端的改动、测试统计。
