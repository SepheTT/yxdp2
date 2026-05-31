---
name: 医保申诉
description: 基于违规通知和病历原文生成医保申诉依据材料，所有非证据不足结论必须引用原文证据。
execution_profile: general_flexible
category: 医保合规
runtime_mode: deep_agent
execution_protocol: tool_runtime_v1
---

# 医保申诉

本 skill 采用“脚本辅助 + 模型判断”的运行方式。模型必须先使用 `/skill/scripts/` 中的脚本完成输入识别、违规通知拆解、病历索引和候选证据召回，再基于实际原文证据形成可人工复核的申诉依据。

核心约束：

- 禁止跳过脚本直接撰写申诉材料。
- 非 `insufficient_info` 的争议点必须至少有一条原文证据。
- `excerpt` 必须来自病历、违规通知或政策文件原文，不得改写成总结句。
- 当真实证据不足只能输出 `insufficient_info` 时，可以额外写 `simulated_argument`，用于医生训练/启发；该字段必须明确为模拟，只能使用“若能补充材料则可主张/可按方向核实”的假设式表述，不得写成已核实事实，不得作为真实证据或正式申诉依据。
- 对 `same_incision_discount`（同切口/同台手术折价）争议点，收费事实以 `/work/reconciliation.json` 的 `same_incision_discount` check 为权威；若 `discount_status=already_discounted`，必须表述为“已按折价收费，初审认定与收费事实不符”，不得改写成“手术内涵拆分收费/不应单独计收”。
- 对“儿童禁用药品/药品年龄禁忌”等药品禁忌争议点，不能仅凭患者年龄和医嘱存在就认定医保初审成立；必须绑定药品说明书、医保药品目录或本地规则库中的禁用依据。若未命中该依据，申诉点输出 `insufficient_info`，并说明需补充药品说明书/医保规则材料。
- 校验脚本未通过时，不得生成最终报告。
- `audit_result.json` 必须写入 `/output/audit_result.json`；不要写到 `/work/audit_result.json`。
- 可以通过 `execute_command` 运行 `python3 /skill/scripts/validate_result.py` 自检，并根据错误迭代 `/output/audit_result.json` 直到校验通过。
- 不得手工写入 `/work/validation.json`、`/output/yibao_appeal_result.json`、`/output/医保自查报告.md`、`/output/医保综合审核报告.md` 或 `/output/医保申诉报告.md`。
- 不要自行运行 `assemble_self_audit_report.py` 或 `assemble_comprehensive_report.py`；最终校验与报告生成由运行时在收尾阶段确定性执行。
- 如果 `validate_result.py` 自检失败，必须修正 `/output/audit_result.json` 后再自检，不得改写、补写或伪造 validation/final artifact。

建议流程：

1. 如通知来自用户消息，运行时会逐字写入 `/work/notice_from_user.txt`；不要重复改写。
2. 执行 `python3 /skill/scripts/scan_inputs.py`。
3. 执行 `python3 /skill/scripts/parse_notice.py`。
4. 执行 `python3 /skill/scripts/index_case_text.py`。
5. 执行 `python3 /skill/scripts/search_evidence.py`。
6. 读取 `/work/evidence_candidates.json`，由模型形成 `/output/appeal_basis.json`。
7. 执行 `python3 /skill/scripts/validate_appeal_basis.py`。
8. 校验通过后停止；最终 artifact 由运行时收尾生成。

## 流程分流（先判断输入）

- **上传了 `ENC-*.sqlite` 就诊数据包** → 走「结构化自查流程」（下方）。
- **没有 sqlite、只有病历 PDF/文本 + 违规通知** → 走 legacy「文本申诉流程」（`scan_inputs.py` → `parse_notice.py` → `index_case_text.py` → `search_evidence.py` → 模型 → `validate_appeal_basis.py` → `assemble_report.py`），该链路保持可用，待 Phase 2 文本源迁移后整合。

## 结构化自查流程（推荐，需上传 ENC-*.sqlite 就诊数据包）

1. `python3 /skill/scripts/resolve_context.py`
2. `python3 /skill/scripts/match_rules.py`
3. `python3 /skill/scripts/evaluate_deterministic.py`
4. `python3 /skill/scripts/collect_evidence.py`
5. 模型读取 `/work/*.json` 形成 `/output/audit_result.json`（禁止写到 `/work/audit_result.json`）
6. `python3 /skill/scripts/validate_result.py` 自检并根据错误迭代 `/output/audit_result.json`
7. 校验通过后停止；运行时会自动执行最终校验并生成 `/output/医保自查报告.md` 与 `/output/yibao_appeal_result.json`

约束：仅结构化源支持确定性实判；临床类（过度检查/虚记/限适应症等）只预警、需人工复核；
非 `insufficient_info`/`compliant` 结论必须 ≥1 条原文证据，excerpt 须来自其声明 evidence_id 的原文。

> legacy 文本申诉流程（`scan_inputs`→`parse_notice`→…）保留可用，待 Phase 2 文本源迁移后整合。

## 综合审核流程（有 ENC-*.sqlite + 违规通知文字时）

当上传了 `ENC-*.sqlite` **且**提供了违规通知文字（运行时把 input_text 逐字写入 `/work/notice_from_user.txt`）：

1. `python3 /skill/scripts/resolve_context.py`（mode=comprehensive）
2. `python3 /skill/scripts/notice_points.py`
3. `python3 /skill/scripts/match_rules.py`
4. `python3 /skill/scripts/evaluate_deterministic.py`
5. `python3 /skill/scripts/reconcile.py`
6. `python3 /skill/scripts/collect_evidence.py`
7. 模型读取 `/work/*.json` 形成 `/output/audit_result.json`（禁止写到 `/work/audit_result.json`；findings 自查 + appeal_items 申诉 + reconciliation 仅引用 point_id/check_id + 叙述；若某申诉点只能判定 `insufficient_info`，可补充 `simulated_argument` 作为训练参考）
8. `python3 /skill/scripts/validate_result.py` 自检并根据错误迭代 `/output/audit_result.json`
9. 校验通过后停止；运行时会自动执行最终校验并生成 `/output/医保综合审核报告.md` 与 `/output/yibao_appeal_result.json`

约束：对账确定性字段只来自 `/work/reconciliation.json`，模型不得改写；非 insufficient_info 申诉点必须 ≥1 患者原文证据，excerpt 绑定其 evidence_id。`same_incision_discount` 以收费明细中的 `quantity/amount` 对账结论为准，模型不得把“已折价”改写成“应纠正单独计费”。`simulated_argument` 只能在真实证据不足时作为“模拟申诉理由，仅供医生训练/参考”，必须是假设式核实方向，不得放入 evidence。

## 文本源回落（无 ENC-*.sqlite，仅已解析病历文本 .txt/.md + 通知）

当没有 sqlite、只有上游已解析的病历文本时（mode=appeal_text，能力降级）：

1. `python3 /skill/scripts/resolve_context.py`（mode=appeal_text，source=text）
2. `python3 /skill/scripts/text_source.py`
3. `python3 /skill/scripts/notice_points.py`（match_status=text_only）
4. `python3 /skill/scripts/reconcile.py`（文本源 → 空，无编码级对账）
5. `python3 /skill/scripts/collect_evidence.py`（关键词在文本里取证）
6. 模型形成 `/output/audit_result.json`（禁止写到 `/work/audit_result.json`；仅 appeal_items；无 findings/reconciliation；真实证据不足时可补充 `simulated_argument`）
7. `python3 /skill/scripts/validate_result.py` 自检并根据错误迭代 `/output/audit_result.json`
8. 校验通过后停止；运行时会自动执行最终校验并生成报告与 `/output/yibao_appeal_result.json`

约束：文本源下无确定性自查与编码级对账；申诉证据来自病历文本关键词检索；原始 PDF 需上游先解析为文本。

`simulated_argument` 建议格式：

```json
{
  "label": "模拟申诉理由，仅供医生训练/参考，不代表已核实事实",
  "template_type": "trace_code_upload",
  "text": "可按以下方向核实：若……能够证明……，可主张……并申请予以复核。",
  "materials": ["模拟平台查询截图", "模拟上传流水截图"]
}
```
