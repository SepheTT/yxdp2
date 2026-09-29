你是资深全栈工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支 `feat/patient-record-center-phase1`，最新提交 `476a5ceba`。任务：实现**"扫描识别"提示**，这是阶段 1 收口的必要项。

# 背景（用户 2026-09-27 确认，见决策记录 L 节最后一条）

扫描件降为辅助支持，安全底线是**"不出现错了却没有提示"**。

阶段 1 内容核对初判出 60 条"关键事实错误且无提示"，全部出现在扫描页上：
- s3 58 条：粘贴化验单被 OCR 读成乱码，页面却评为"较可靠"；
- s2 2 条：手写签字日期。

清单见 `tasks/patient-record-platform/evidence/phase1-closeout/review/CRITICAL-ERRORS.md`。电子版 s1 为 0 条。

# 要求

1. **判断依据**：以**内容单元的来源**为准，看这个块、这张表或这一行是不是 OCR 产出的，而不是只看页。
   - 电子版页中嵌入图片后经 OCR 补出的内容，也算"扫描识别"。
   - 纯文字层的内容，不加这条提示。
   - 先核实现有数据里单元级来源信息在哪里（`source_json`、`quality_json`、`recognition_method` 等）；如果不可靠，退回按页判断，并在报告中说明。
2. **显示位置**：凡是展示这类内容的地方，都要显示"扫描识别，关键内容请看原件"（措辞可以微调，但必须是大白话），包括：
   - 原件和转录对照；
   - 转录视图；
   - 分类信息里来自这类内容的事实，每条事实都要标注；
   - 页内搜索结果；
   - 阶段 2 的四个病历工具返回的出处和结果卡（`patient_record_tools.py`、`PatientRecordResultCard.tsx`）。
   
   这个标注要进入出处对象（例如 `recognition: "ocr"` 或 `scan_origin: true`），**让 M2 问答在回答时能够带上这条提示**。
3. **手写**：先核实现有 OCR 结果里有没有手写相关的信号（例如 MinerU 的类别、质量信号），**不要自造**。
   - 有，就单独标注"手写"；
   - 没有，就在报告里如实说明，扫描提示已经覆盖安全底线。
4. **不改变**：页面质量评级的计算逻辑、分类整理流程、文书切分。只增加标注和显示。
5. **测试（先写）**：
   - OCR 单元带提示、纯文字层单元不带提示；
   - 电子版页中的 OCR 块带提示；
   - 事实出处与工具结果都携带该标注；
   - 前端 DOM 测试，覆盖上面列出的各个展示位置。

# 验证

- 后端只跑改动涉及的测试，结束前跑一遍病历模块。执行环境不能绑定端口时，在报告中写明，由 Claude 来跑。
- 前端：`npm run test:patient-records`、`npm run test:phase0-capabilities`、`npx tsc --noEmit -p tsconfig.json`，以及 chat 相关的测试。

# 纪律

- 不要 commit、push 或切换分支；不要启动或停止服务；不要连接 `pharmacy_review_prp_dev`；不要读 `.env`。
- 另有 Codex 任务在并行修改分类整理代码（`patient_record_facts*.py`、`patient_record_fact_*.py`）和 `evaluation/`，**不要修改这些文件**。事实的扫描标注请在读取或展示层加（例如 `patient_record_facts_storage.py` 的读取出口，或 API 层）。如果必须修改上述文件，在报告中说明，不要自行改动。
- 证据放到 `tasks/patient-record-platform/evidence/scan-hint/`。

# 最终回复

用中文说明：
- 判断依据落在哪一层（附"文件:行号"）；
- 各展示位置的实现；
- 手写信号的核实结果；
- 测试统计；
- 这 60 条关键错误中，有多少条会因为这项改动变成"有提示"。请对照清单逐条判断，这一步可以只读现有数据完成。
