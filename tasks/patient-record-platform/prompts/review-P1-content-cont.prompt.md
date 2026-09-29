你是病历转录核对员。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`。请**继续完成**上一轮尚未完成的阶段 1 内容初判。上一轮的任务说明见 `tasks/patient-record-platform/prompts/review-P1-content.prompt.md`，状态见 `tasks/patient-record-platform/evidence/phase1-closeout/review/STATUS.md`，计数口径见 `review/RULES.md`（口径不变）。

# 需要补完的内容

1. **四类识别统计**：108 页的"打印""手写""数值""单位"正确数和总数。目前 107 页还是 `null`。
2. **关键错误无提示**：94 页还没有核对。身份、药名、剂量、数值、单位、时间这几类，系统写错了而且没有给出适用提示的，逐条记录。
   - 这里的"提示"，指这个字段所在的块或所在的页，带有与这个字段相关的低可信度、需核对、手写等提示。
   - 如果整页评为"较可靠"，同时没有块级提示，就不算有提示。
   - 已知的候选（s2 p014 年份，s3 p085 剂量，s1 p022 "拒绝"漏转等）照常纳入。
3. 如果时间不够，优先顺序：**关键错误无提示（全部 108 页）> 数值和单位 > 手写 > 打印**。每完成一类，就更新 `results/quality-review-draft.json` 和 `STATUS.md`，不要最后一次性写入。

# 效率建议

- 打印文字准确率可以按页抽样计数，每页固定选取前 N 个字段，前提是在 `RULES.md` 里写明抽样方法。数值、单位、关键错误必须逐个核对，不能抽样。
- 手写只统计手写字段本身，不统计签名笔画。

# 纪律

与上一轮相同：只写 `review/` 目录和 `results/quality-review-draft.json`，不生成正式的 `quality-review.json`；不修改代码和其他目录；不 commit；不连接数据库；不读 `.env`；证据文件里不要抄录患者姓名或身份证号。

# 最终回复

用中文按样例汇总：
- 四类识别统计（正确数、总数、比例）；
- 关键错误无提示的完整清单，每条写明页码、字段、原页内容、系统结果，以及为什么认定没有提示；
- 仍待 Claude 复核的项目。
