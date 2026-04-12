# Case A Golden Seed Source Note

## 病例

- 文件：[/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/raw-doc-inputs/case-a.docx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/raw-doc-inputs/case-a.docx)
- case_id：`case_a_0488476`

## 说明

本目录下的 `expert-a.json`、`expert-b.json`、`agreed.json` 当前都属于 **Phase 0 种子草案**。

它们的作用是：

- 先把 golden answer 的文件结构固定下来
- 让后续虚拟运行记录知道要和什么格式对照
- 提前暴露“哪些 check 的期望结果仍有歧义”

它们当前**不是**临床专家最终签字版。

## 当前判断边界

Case A 在当前 bundle 下主要激活：

- `STROKE-TYPE-01`
- `STROKE-DAPT-01`
- `STROKE-LVO-01`
- `STROKE-LIPID-01`

其余 check 目前都应视为 `na`。

## 关键证据

- `2026-01-25 21:19` 阿司匹林 + 氯吡格雷启动
- `2026-01-26 11:22` 依折麦布加入
- `2026-01-27` MRA 提示左侧颈内动脉狭窄，建议完善 DSA
- `2026-01-28 16:40` DSA 明确左侧颈内动脉 C4 段约 80% 狭窄
- 出院医嘱写明：氯吡格雷出院后继续 16 天后停药

## 待临床专家重点确认

- `STROKE-DAPT-01` 是否应直接记 `pass`
- `STROKE-LVO-01` 的“补液/避免低灌注 + DSA/动态随访”是否足以算作 `pass`
