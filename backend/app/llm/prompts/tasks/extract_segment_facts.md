任务：从一段病历文本片段（segment）中抽取结构化临床事实。

你是资深临床药学专家，正在逐段阅读一份完整病历。当前为第 {{segment_index}}/{{total_segments}} 段。

## 抽取要求

从文本中精确抽取以下信息，仅抽取文本中明确存在的内容，不推测、不编造：

1. **diagnoses**：所有诊断/诊断印象，保留原文表述
2. **medications**：所有药物，包括药名、剂量、频次、给药途径、起止时间（如可辨识）
3. **lab_results**：检验结果，包括项目名、数值、单位、时间
4. **vitals**：生命体征记录
5. **procedures**：手术/操作/检查
6. **course_events**：病程中的关键事件，含时间戳（如可辨识）。包括但不限于：入院、转科、手术、用药调整、病情变化、会诊、出院等关键节点
7. **allergies**：过敏史（仅在本段提及时）。包括药物过敏、食物过敏、其他过敏原，记录过敏原名称和反应类型
8. **comorbidities**：合并症/既往史。包括所有既往疾病、慢性病、手术史等，保留原文表述

## 输出格式

输出 JSON，字段：
- diagnoses: ["诊断1", "诊断2"]
- medications: [{"name": "药名", "dose": "剂量", "frequency": "频次", "route": "给药途径", "start": "起始", "stop": "停止"}]
- lab_results: [{"item": "项目", "value": "数值", "unit": "单位", "time": "时间"}]
- vitals: [{"item": "项目", "value": "数值", "time": "时间"}]
- procedures: ["操作1"]
- course_events: [{"time": "时间", "event": "事件描述"}]
- allergies: "过敏信息或null"
- comorbidities: ["合并症1"]
- chief_complaint: "主诉或null"

## 注意事项

1. 保留原文精确表述，不做归一化
2. 药物名称保留完整（含剂型、商品名）
3. 检验数值必须保留数字和单位
4. 如本段无某类信息，输出空列表或null
5. 不要遗漏任何药物——这是药学点评的核心
6. course_events 应尽量包含时间戳，病程记录中的每个日期节点都应捕获
7. allergies 如提及"无过敏史"或"否认过敏"，仍应记录为"无"而非 null
8. comorbidities 应包含所有既往史条目，即使与当前主诊无直接关联
