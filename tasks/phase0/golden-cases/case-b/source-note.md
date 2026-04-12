# Case B Golden Seed Source Note

## 病例

- 文件：[/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/raw-doc-inputs/case-b.docx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/raw-doc-inputs/case-b.docx)
- case_id：`case_b_0447210`

## 说明

本目录下的 JSON 目前属于 **Phase 0 provisional seed**，用于：

- 固定 golden 文件结构
- 固定 check_id 与 expected_result 的对应形式
- 提前暴露 bundle / event graph / golden 之间是否存在明显不一致

它们当前不是临床专家最终版本。

## 当前判断边界

Case B 在当前 bundle 下主要激活全部 8 个 check。

其中最需要临床专家复核的边界是：

- `STROKE-DAPT-01`
- `STROKE-GP-01`
- `STROKE-BLEED-02`

## 关键证据

- `2024-11-18 16:33` 阿司匹林与氯吡格雷起始
- `2024-11-18 22:59` 替罗非班开始，氯吡格雷第一段停用
- `2024-11-21 10:28` 替罗非班停用，氯吡格雷再次启动
- `2024-12-01 19:20` 阿司匹林与氯吡格雷停用
- `2024-12-01 20:48` 咖啡渣样胃内容物 + 潜血阳性 + 给予艾司奥美拉唑泵入
- `2024-12-02` 出院医嘱写明“待消化道出血稳定后，择期加用抗血小板药物”

## 待临床专家重点确认

- `STROKE-DAPT-01` 是否按当前 canonical DAPT 窗口记为 `issue`，还是因 GI bleed 中断记为 `needs_review`
- `STROKE-GP-01` 在“脑血供差 + 造影 + 加强抗血小板”这一路径下是否足够记 `pass`
- `STROKE-BLEED-02` 的出院医嘱是否仍应算“restart plan 缺失/不足”
