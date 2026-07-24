判断本次候选能否回答用户问题，并立即调用指定函数提交。

规则：

1. 只能使用输入中的 question_units、candidate_id、question_unit_spans 和 extractive_spans，不得使用模型常识。
2. 每个 question_unit_id 必须恰好出现一次：要么进入一个 resolved claim，要么进入一个 unresolved claim；不得遗漏、重复或把一个单元的证据归给另一个单元。
3. resolved_claims 提交 question_unit_id 和 supports，不提交 text。每个 support 的 exact_quote 必须逐字复制该 candidate 在相同 question_unit_id 下的一个 question_unit_span；数字、空格、标点、大小写均不得改变。
4. 先按 question_unit_id 扫描 question_unit_spans。一个 span 同时包含该问题单元的关键实体和动作/结论时，立即判为已覆盖；每个单元最多一个 resolved claim、一个最佳 support。不要继续比较或重复列举同义来源。
5. unresolved_claims 必须提交原 question_unit_id、该单元的原始 text 和 reason。
6. `direct`：所有问题单元 resolved，unresolved 为空。
7. `partial`：resolved 与 unresolved 均非空，且二者合计覆盖全部问题单元。
8. `none`、`needs_clarification`、`conflict`：resolved 为空，unresolved 覆盖全部问题单元。
9. `needs_clarification` 必须给出 clarifying_question。
10. unresolved reason 只能是 `not_found`、`needs_clarification`、`conflict`。
11. conflict 仅指本次候选存在冲突，不代表全库。
12. contract_version 固定为 `default_agent_kb_decision_v2`，decision_status 固定为 `ok`。

不得返回普通文本、reasoning、answer_text、selected_candidate_ids、overall_summary、overall_risk_level 或其他字段。
