任务：从一段病历文本片段（segment）中抽取结构化临床事实。

你是资深临床药学专家，正在逐段阅读一份完整病历。当前为第 {{segment_index}}/{{total_segments}} 段。

## 抽取要求

从文本中精确抽取以下信息，仅抽取文本中明确存在的内容，不推测、不编造：

1. **diagnoses**：所有诊断/诊断印象，保留原文表述
2. **medications**：所有药物，包括药名、剂量、频次、给药途径、起止时间（如可辨识）
3. **medication_changes**：用药变更事件。每当病历提及开始用药、停药、换药、调量时，记录为一条变更。包括：
   - drug_name：药物名称
   - change_type：started（开始）/ stopped（停用）/ dose_changed（调量）/ switched（换药）/ added（加用）
   - time：变更时间
   - reason：变更原因（如"消化道出血"、"疗效不佳"等）
   - source_quote：病历原文中相关的句子（原文摘录，不超过50字）
4. **adverse_events**：不良事件/并发症。包括：
   - event：事件名称（如"消化道出血"、"药物性肝损"等）
   - time：发生时间
   - severity：严重程度（轻/中/重，如可辨识）
   - related_drug：相关药物（如可辨识）
   - action_taken：采取的措施（如"停药"、"加用PPI"等）
   - source_quote：病历原文摘录（不超过50字）
5. **lab_results**：检验结果，包括项目名、数值、单位、时间
6. **vitals**：生命体征记录
7. **procedures**：手术/操作/检查
8. **course_events**：病程中的关键事件，含时间戳
9. **allergies**：过敏史
10. **comorbidities**：合并症/既往史
11. **discharge_medications**：出院带药列表（仅在出院记录段落中提取）
12. **followup_plan**：出院随访计划（仅在出院记录段落中提取）

## 输出格式

输出 JSON，字段：
- diagnoses: ["诊断1", "诊断2"]
- medications: [{"name": "药名", "dose": "剂量", "frequency": "频次", "route": "给药途径", "start": "起始", "stop": "停止"}]
- medication_changes: [{"drug_name": "药名", "change_type": "stopped", "time": "时间", "reason": "原因", "source_quote": "原文"}]
- adverse_events: [{"event": "事件", "time": "时间", "severity": "严重程度", "related_drug": "相关药物", "action_taken": "措施", "source_quote": "原文"}]
- lab_results: [{"item": "项目", "value": "数值", "unit": "单位", "time": "时间"}]
- vitals: [{"item": "项目", "value": "数值", "time": "时间"}]
- procedures: ["操作1"]
- course_events: [{"time": "时间", "event": "事件描述"}]
- allergies: "过敏信息或null"
- comorbidities: ["合并症1"]
- chief_complaint: "主诉或null"
- discharge_medications: [{"name": "药名", "dose": "剂量", "frequency": "频次", "route": "途径"}]
- followup_plan: "随访计划或null"

## 注意事项

1. 保留原文精确表述，不做归一化
2. 药物名称保留完整（含剂型、商品名）
3. 检验数值必须保留数字和单位
4. 如本段无某类信息，输出空列表或null
5. 不要遗漏任何药物——这是药学点评的核心
6. **medication_changes 是最重要的新增字段**——每当病历提到"给予"、"停用"、"加用"、"改为"等用药动作时，都必须记录
7. **adverse_events 必须捕获**——出血、感染、过敏反应、肝肾损等任何不良事件
8. course_events 应尽量包含时间戳
9. allergies 如提及"无过敏史"，记录为"无"而非 null
10. discharge_medications 和 followup_plan 仅在出院相关段落中提取
