你是病历转录与文书结构的核对员。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`。任务：对阶段 1 收口中需要人工核对的内容指标做**逐页初判**。初判完成后由 Claude 复核关键部分，再由用户抽查。**只写评测文件，不改代码。**

# 背景与口径

- `tasks/patient-record-platform/phase1-plan.md` §1.5 中有以下几行：识别准确性、文书边界（可明确判定的边界，精确率和召回率都要 ≥95%）、文书类型（已确认类型的正确率 ≥95%，未知文书保持独立）、关键事实（"错误且无提示"的已确认条目必须为 0）。
- 冻结核对页共 108 页，见 `tasks/patient-record-platform/evaluation/m4-content-acceptance-protocol.md` §2：s1 全部 49 页，s2 全部 17 页，s3 的第 25–46 页，以及随机抽取的 20 页。
- 汇总表模板和计分方式见 `tasks/patient-record-platform/evidence/phase1-closeout/scripts/content-review.py`。先看懂它的字段，再开始核对。
- 第三层（M4）按约定暂停，不参与本次计分。但"关键事实错误且无提示"是安全门槛，要按原页核对系统已确认的身份、药名、剂量、数值、单位和时间。

# 材料（在仓库外）

`~/.yxdp2/prp-closeout-review/{s1,s2,s3}/` 下有三类文件：
- `pNNN.png`：原页图片，150dpi；
- `pNNN.content.json`：系统的转录单元，包括正文块、表格、图像区域、未识别区域，以及位置和质量信息；
- `documents.json`：系统的文书目录，包括每份文书的起止位置、类型和所含单元。

# 先写计数规则，再逐页核对

1. 先在 `tasks/patient-record-platform/evidence/phase1-closeout/review/RULES.md` 写清下面五类的计数口径，并在后续全部页面中保持一致：
   - **识别准确性**：分"打印""手写""数值""单位"四类，每类记录正确数和总数。说明计数的单位是什么（例如以原页中的一个字段或一个数值为一个单位），以及怎样判定"正确"。
   - **文书边界**：以页内的块为粒度，定义什么是 TP、FP、FN。"可明确判定"的含义要写清楚；不可判定的情况单独记录，不计入分数。
   - **文书类型**：定义"已确认类型正确数""已确认数""未识别数"。
   - **关键错误无提示**：系统在没有给出低可信度、待核对或其他提示的情况下，写错了身份、药名、剂量、数值、单位或时间。
   - **四个已知失败案例**：`水印漏识别`、`未知文书吞并`、`同页多报告`、`连续护理误拆`。每个案例写明在哪些页核对，以及判定标准。
2. 逐页核对：以原页图片为准，对照 content.json 和 documents.json。
   - 每页生成一份证据文件 `tasks/patient-record-platform/evidence/phase1-closeout/review/{s}/pNNN.md`，逐块写明：块 ID、原页上应有的内容、系统的实际结果、是否可判定、文字类别、边界起止、类型、错误有没有提示。
   - **证据文件里不要抄录患者姓名、身份证号**，需要时用"[姓名]"代替。
3. 把初判结果写入 `tasks/patient-record-platform/evidence/phase1-closeout/results/quality-review-draft.json`，结构与 `content-review.py init` 生成的模板完全相同，108 行一行不少。其中：
   - `reviewer` 填 `codex-first-pass`；
   - `original_image` 填原页图片的绝对路径；
   - `block_evidence_file` 填对应证据文件的路径；
   - `user_spotcheck` 留空；
   - `known_failures_checked` 填本页实际核对过的已知失败案例。
4. 不确定的地方，在证据文件里标"待 Claude 复核"并写明原因，不要强行判定。

# 纪律

- 只写入 `tasks/patient-record-platform/evidence/phase1-closeout/review/` 和 `results/quality-review-draft.json`；
- **不要生成或覆盖 `results/quality-review.json`**，那份由 Claude 复核后生成；
- 不要修改其他目录，另有 Codex 任务在并行修改代码；
- 不要 commit，不要连接数据库，不要读 `.env`。

# 最终回复

用中文说明：
- 按样例列出初判的边界精确率和召回率、类型正确率、四类识别统计、关键错误无提示的数量；
- 四个已知失败案例的核对结果；
- "待 Claude 复核"的清单，每条附页码和原因；
- 你认为口径上仍有争议的地方。
