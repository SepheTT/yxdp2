# 候选标准答案文件格式

每一页一个文件：`tasks/patient-record-platform/evaluation/gold-candidates/<样例>/p<三位页号>.json`，例如 `s3/p025.json`。

```json
{
  "sample": "s3",
  "page": 25,
  "page_summary": "一句话描述这一页是什么（例如：检验报告粘贴单，贴有 3 张化验单）",
  "facts": [
    {
      "dimension": "lab_result",
      "fields": {"name": "血红蛋白", "result": "102", "unit": "g/L", "reference_range": "115-150", "abnormal_flag": "↓", "report_time": "2024-01-03 08:12"},
      "location": "左上第 1 张化验单，第 5 行",
      "certainty": "clear"
    }
  ],
  "illegible": [
    {"description": "右下角手写签名旁的一个数值", "reason": "字迹潦草，无法辨认"}
  ],
  "notes": "可选，写这一页需要说明的情况"
}
```

**维度和字段**：与系统相同，共八个维度，只使用以下字段；原文没有的字段就不写。

- `basic_info`：name（项目标签）、value、date
- `diagnosis`：name、code、category（入院、出院、门诊、术前、术后、其他之一，按所在栏目判断）、assertion（仅限原文明确写出的"疑似""考虑""排除"等）
- `medication_order`：name、order_type（长期、临时、出院带药、其他之一）、start_time、stop_time、dose、unit、route、frequency、combination
- `lab_result`：name、result、unit、reference_range、abnormal_flag（仅限原文中的 ↑、↓、H、L 等标记）、report_time、sampling_time、report_id
- `exam_report`：name、findings、conclusion、time、report_id
- `vital_sign`：name、value、unit、time（包括出入量）
- `procedure`：name、date、details（仅限已经实施的手术或操作）
- `billing`：name、code、quantity、unit、unit_price、amount、date

**写法规则**（与 `m4-content-acceptance-protocol.md` 第 4 节的粒度一致）：

- 字段值**逐字照抄原页**：保留原样的数字、小数点、单位、符号和日期写法，不换算、不补全、不纠正错别字。
- `certainty` 取值为 `clear`（看得清）或 `uncertain`（能认出但不完全确定，例如手写）。完全认不出的内容**不写进 facts**，写进 `illegible`。
- **不列入的内容**：签名，打印时间，页码，水印，表头，空白占位（"-"、"/"），诊疗计划和建议（例如"完善检查""拟明日手术"），评估量表的小项和总分，文书本身的记录时间（例如"首次病程记录 2026-02-24 14:30"中的时间）。
- **医嘱单每一行都要列出**：非药物医嘱（护理常规、饮食、监护、吸氧、检查等）也要列出，写进 medication_order。
- **意识状态**：护理记录中的意识状态（如嗜睡、清醒）写进 vital_sign，name 为"意识"，value 照抄原文。
- **剂量和单位**：原文中数值和单位写在一起的（例如"25mg"），拆成 dose="25"、unit="mg"。
- **只写原文**：时间照原文抄写，原文只有时刻的，不要补上日期。
- **第二批补充（2026-09-27）**：
  - 图表上只以曲线点表示、原页没有印出数字的数值（体温单曲线、麻醉监护曲线），**不列**。
  - 表单勾选项（手术安全核查表、评估表的勾选框）**不列**。核查表中写明的手术名称、麻醉方式，按 procedure 等维度照常列出。
  - “主要症状”“入院情况”“现病史”等整段叙述**不作为 basic_info**。其中提到的诊断、用药、检验、检查、手术分别列出，每个检验项目单独一条。
  - 病案首页上的编码项（例如“入院病情 1”）照抄原值，列为 basic_info。
  - 身份信息去重按“名称 + 值”判断。名称不同的（例如“入院科别”和“出院科别”），即使值相同，也各列一条。
- **页眉、页脚**：同一样例中重复出现的页眉页脚（例如每页都印有的姓名、病案号、科室），**只在该样例第一次出现的那一页列出**。各份文书（化验单、医嘱单、护理记录等）表头里重复出现的身份信息（姓名、性别、年龄、病案号、住院号、床号、科室、病房、住院日期）也按同样方式处理：同一个值只列一次。
- **重复内容**：同一页上确实重复出现的条目，每次出现各列一条。
- **完整性**：要**穷尽列出**，不要挑选，不要汇总。
