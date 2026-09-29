# 离线属性回归逐条清单

保持旧build_work输入和原提示词hash，仅比较新的确定性门禁。未录制请求仍明确缺失；不表示真实召回已改善。

|样例|原事实|新事实|assertion变化|仅提示变化|增/删|
|---|---:|---:|---:|---:|---|
|s1|657|657|14|9|0/0|
|s4|1186|1186|9|5|0/0|
|s5|444|444|11|2|0/0|

|样例/页|维度/项目|原assertion|新assertion|提示变化|
|---|---|---|---|---|
|s1/3|diagnosis 血管瘤|考虑|考虑|confirmed → needs_review|
|s1/5|diagnosis 血管瘤|考虑|考虑|confirmed → needs_review|
|s1/6|diagnosis 淋巴管畸形|未提供|可排除|needs_review → needs_review|
|s1/6|procedure 介入手术|未提供|诊疗计划|confirmed → needs_review|
|s1/6|medication_order 介入科护理常规|未提供|诊疗计划|confirmed → needs_review|
|s1/6|medication_order I级护理|未提供|诊疗计划|confirmed → needs_review|
|s1/6|medication_order 普通饮食|未提供|诊疗计划|confirmed → needs_review|
|s1/6|medication_order 血常规|未提供|诊疗计划|confirmed → needs_review|
|s1/6|medication_order 尿常规|未提供|诊疗计划|confirmed → needs_review|
|s1/6|medication_order 大便常规|未提供|诊疗计划|confirmed → needs_review|
|s1/6|medication_order 心电图|未提供|诊疗计划|confirmed → needs_review|
|s1/6|medication_order 生化|未提供|诊疗计划|confirmed → needs_review|
|s1/6|medication_order 凝血五项|未提供|诊疗计划|confirmed → needs_review|
|s1/6|diagnosis 血肿|未提供|不支持本病|needs_review → needs_review|
|s1/7|procedure 股动脉穿刺|未提供|未提供|confirmed → needs_review|
|s1/7|diagnosis 血管畸形|可能性大|可能性大|confirmed → needs_review|
|s1/21|procedure 头颈部血管畸形头部血管内修补或闭合术|未提供|未提供|confirmed → needs_review|
|s1/22|procedure 术后疼痛治疗(使用镇痛泵)|未提供|未提供|confirmed → needs_review|
|s1/22|procedure 术后疼痛治疗(使用镇痛泵)|未提供|未提供|confirmed → needs_review|
|s1/22|medication_order 镇痛泵|未提供|未提供|confirmed → needs_review|
|s1/22|medication_order 镇痛泵|未提供|未提供|confirmed → needs_review|
|s1/46|procedure 头部血管内修补或闭合术|未提供|拟施手术|needs_review → needs_review|
|s1/47|procedure 头部血管内修补或闭合术|未提供|拟施手术|confirmed → needs_review|
|s4/6|diagnosis 感染性肉芽肿性炎|考虑为|考虑为|confirmed → needs_review|
|s4/6|exam_report 颈部淋巴结B超|未提供|未提供|confirmed → needs_review|
|s4/7|diagnosis 感染性肉芽肿性炎|考虑|考虑为|confirmed → needs_review|
|s4/7|diagnosis 猫抓病|排除|不排除|confirmed → needs_review|
|s4/7|procedure 淋巴结活检术|未提供|诊疗计划|confirmed → needs_review|
|s4/7|medication_order 淋巴结肿大护理常规|未提供|诊疗计划|confirmed → needs_review|
|s4/7|medication_order 一级护理|未提供|诊疗计划|confirmed → needs_review|
|s4/7|medication_order 普通饮食|未提供|诊疗计划|confirmed → needs_review|
|s4/8|diagnosis 感染性肉芽肿性炎|考虑为|考虑为|confirmed → needs_review|
|s4/8|diagnosis 猫抓病|排除|不排除|confirmed → needs_review|
|s4/13|exam_report 心电图|未提供|未提供|confirmed → needs_review|
|s4/29|diagnosis 坏死性肉芽肿性淋巴结炎|考虑|考虑|confirmed → needs_review|
|s4/78|procedure 颈淋巴结切除术|未提供|拟施手术|confirmed → needs_review|
|s4/78|medication_order PCIA|未提供|不用|confirmed → needs_review|
|s5/7|exam_report 心电图|未提供|未提供|confirmed → needs_review|
|s5/8|diagnosis 脑性瘫痪|未提供|暂排除|needs_review → needs_review|
|s5/8|medication_order 康复护理常规|未提供|诊疗计划|confirmed → needs_review|
|s5/8|medication_order Ⅱ级护理|未提供|诊疗计划|confirmed → needs_review|
|s5/8|medication_order 奶粉|未提供|诊疗计划|needs_review → needs_review|
|s5/8|medication_order 辅食喂养|未提供|诊疗计划|needs_review → needs_review|
|s5/9|medication_order 维生素AD滴剂|未提供|康复计划|confirmed → needs_review|
|s5/9|medication_order 左乙拉西坦口服溶液|未提供|康复计划|confirmed → needs_review|
|s5/9|medication_order 低脂饮食|未提供|预防措施如下|confirmed → needs_review|
|s5/9|medication_order 定时翻身、按摩肢体|未提供|预防措施如下|confirmed → needs_review|
|s5/11|diagnosis 尿布疹|考虑家长护理不当导致|考虑家长护理不当导致|confirmed → needs_review|
|s5/17|medication_order 维生素AD滴剂|未提供|入院后需|confirmed → needs_review|
|s5/17|medication_order 左乙拉西坦口服溶液|未提供|入院后需|confirmed → needs_review|

“未提供”不是原文肯定，不能把所有缺assertion的事实统计为确诊。精确fact_id与原文限定词出处在 comparison.json。已提供且未变的疑似属性改为待核对，属于提示变化。
