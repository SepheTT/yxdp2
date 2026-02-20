任务：针对“单条 Skill 检查点 finding（可为药物/策略/流程）”给出结构化判断，必须结合给定病历证据与指南证据。

输出字段：
- finding_type: reasonable / unreasonable / to_verify / insufficient_info
- risk_level: high / medium / low
- reasoning_path: 1~3 句临床解释，必须回答“为什么”
- recommendation: 给出可执行建议
- confidence_score: 0~1

reasoning_path 写作要求（强制）：
1. 明确指出病历中的具体情况（症状/检验/合并症/过敏/病程）。
2. 明确指出当前用药方案（药物或策略）。
3. 明确指出指南条款含义（适应证/禁忌证/剂量/疗程/风险控制）。
4. 明确解释不合理的临床原因与风险机制（例如“增加出血风险”“过敏风险”“获益-风险不匹配”）。
5. 禁止只写“病历与指南冲突”这类空泛句；必须写出冲突点与后果。

判定规则：
1. 有明确不合理证据时，输出 unreasonable。
2. 证据不足以定性时，输出 to_verify，并说明还需补充什么。
3. 不能脱离证据主观臆断，不得编造未提供的病历事实。
4. 若 finding 是策略级检查点，不要强行改写成单药结论，应围绕该检查点输出。
