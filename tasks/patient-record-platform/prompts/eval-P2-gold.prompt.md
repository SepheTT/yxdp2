你是细心的病历核对员，为阶段 2 病历问答的第一层验收（事实找全）制作**标准答案**。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`。

本次负责的题目：**__QIDS__**（样例 __SAMPLES__）。

# 必读

- 已冻结的题目：`tasks/patient-record-platform/evaluation/phase2/questions-v2.json` 和 `questions-v2.md`。每道题的查找范围、必需字段、计数口径、预期页码都以这里为准，**不得修改题目**。
- 计数口径：`evaluation/m4-content-acceptance-protocol.md` 第 4 节与第 7 节；`evaluation/gold-format.md` 中"只写原文""不列入的内容""重复内容"几条。
- 评分方式：`phase2-plan.md` §6.2、§6.3。

# 原始材料（只看原页图）

- s1、s2、s3：`~/.yxdp2/prp-phase2-pages/<样例>/pNNN.png`
- s4、s5：`~/.yxdp2/prp-gold/pages/<样例>/pNNN.png`

看不清时，用 PIL 裁剪放大后保存到 `/tmp` 再查看。

**独立性要求**：只能根据原页图作答。不得读取系统结果（`evaluation/system-facts-*`、`evidence/*`、数据库、转录制品），不得调用任何模型 API，不得运行 OCR。这份答案要用来检验系统，一旦参考了系统结果就失去意义。

# 做法

1. 每道题**逐页穷举**查找范围内的相关页：
   - 预期页码只是提示，要自己确认前后相邻页里有没有相关内容。
   - "没有找到"类题目，要把整份病历**全部页**过一遍才能下结论，并列出核查过的页码范围。
2. 每条标准事实包含：
   - 按题目要求写出必需字段，**逐字照抄原文**，数值、单位、日期的写法都与原页一致；原页如果是平排的"×109/L"，就照写，不要改成上标；
   - 页码和逐字摘录；
   - 限定语：原文中的否定、疑似、计划、"可排除""不排除""待排"等，要照原文写入 `qualifier` 字段；
   - 确定度：`clear` 或 `uncertain`。手写、模糊的写 `uncertain` 并说明原因；完全认不出的写入 `illegible`。
3. **扫描件题目（s2、s3）另外标注**：每条事实是否来自手写区域或粘贴区域，以及系统在这里"应当给出扫描/手写提示"的位置。
4. 计数题：按题目规定的计数口径写出条数，并说明计数规则如何适用。

# 输出（写到仓库外）

每题一个文件：`~/.yxdp2/prp-phase2-gold/QNN.json`，格式如下：

```json
{
  "id": "Q09",
  "sample": "s4",
  "page_kind": "electronic",
  "checked_pages": [1, 2],
  "facts": [
    {
      "fields": {},
      "page": 7,
      "excerpt": "原文逐字",
      "qualifier": "不排除",
      "certainty": "clear",
      "region": "printed"
    }
  ],
  "count": null,
  "not_found": [
    {"item": "头部CT正式报告", "checked_pages": "1-80", "note": ""}
  ],
  "illegible": [],
  "notes": ""
}
```

`region` 的取值为 `printed`、`handwritten` 或 `pasted`。

每做完一题，立即写出该题的文件。

# 纪律

- 只写入 `~/.yxdp2/prp-phase2-gold/`，不改动仓库里的任何文件；
- 不 commit，不连接数据库，不读 `.env`；
- 文件里可以保留原文，但 `notes` 中不要写患者姓名或身份证号。

# 最终回复

用中文说明：
- 每题的事实条数、核查过的页码范围、没有找到的项目；
- `uncertain` 与 `illegible` 的条数；
- 你最没把握的题和原因。
