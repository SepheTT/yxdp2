# Phase 0 病例与样板方向冻结

## 1. 目的

本文件是 `WP-1` 的正式冻结结果。

它要锁定 4 件事：

1. Phase 0 唯一样板病种
2. 宿主 Skill 的输出对象类型
3. 用于虚拟运行记录的病例 A / 病例 B
4. WP-2 手工 `clinical_method_bundle` 的方法来源文档

本文件冻结后，`WP-2` 到 `WP-6` 不应再随意更换病种或输出类型。

---

## 2. 样板方向冻结

### 2.1 Phase 0 唯一样板病种

- `review_type`: `stroke_medication_review`
- `domain_engine`: `clinical`
- `runtime_adapter`: `clinical_case`

### 2.2 宿主 Skill 输出对象冻结

Phase 0 样板宿主 Skill 的 `output_object_types` 锁定为：

```json
["finding"]
```

含义：

- Phase 0 只验证 finding 型输出
- `analysis_frames`
- `plan_generators`
- `education_templates`

在本轮样板中可留空，不作为 gate review 的验证目标

如 Phase 0 执行过程中发现必须新增 `analysis_section` 或 `plan_item`，必须重新回到 `WP-1` 做冻结更新，而不能在 `WP-2` 以后隐式扩 scope。

---

## 3. 方法来源文档冻结

WP-2 手工 bundle 样板的主要方法来源锁定为以下 2 份文档：

1. [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/脑卒中用药点评_skill0222.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/脑卒中用药点评_skill0222.md)
2. [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/bigbrainv1.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/bigbrainv1.md)

补充参考来源：

1. [/Users/ryan/Documents/dev/medDocs/脑卒中药学点评skill/脑卒中用药点评_skill0222.md](/Users/ryan/Documents/dev/medDocs/脑卒中药学点评skill/脑卒中用药点评_skill0222.md)
2. [/Users/ryan/Documents/dev/medDocs/脑卒中药学点评skill/脑卒中_用药点评_skill.md](/Users/ryan/Documents/dev/medDocs/脑卒中药学点评skill/脑卒中_用药点评_skill.md)

冻结原则：

- `docs/` 下的仓库内版本作为 Phase 0 的主要书面依据
- `medDocs/` 下的材料仅作为对照与回查，不在 Phase 0 中单独形成另一套方法定义

---

## 4. 病例 A / 病例 B 冻结

## 4.1 病例 A：相对典型路径

- 文件：[/Users/ryan/Documents/dev/medDocs/脑卒中药学点评skill/脑卒中0488476_何金泉.docx](/Users/ryan/Documents/dev/medDocs/脑卒中药学点评skill/脑卒中0488476_何金泉.docx)
- 患者：何*泉
- 住院号：`0488476`
- 入院时间：`2026-01-25 21:00`
- 出院时间：`2026-01-30`

入选理由：

- `2026-01-25` 入院诊断为 `短暂性脑缺血发作`
- `2026-01-26` 查房记录明确写到 `阿司匹林 + 波立维双重抗血小板`、`他汀 + 依折麦布强化降脂`
- `2026-01-27` MRA 提示左侧颈内动脉狭窄，`2026-01-28` DSA 明确 `左侧颈内动脉 C4 段约 80% 狭窄`
- 住院期间未见明显出血并发症
- 适合承担“较规范路径”的验证任务：
  - DAPT 存在
  - 调脂强化存在
  - 血管病变风险存在
  - 无 GI bleed 干扰

Phase 0 中，病例 A 主要用于验证：

- DAPT 疗程计划记录
- 调脂强度判断
- 非出血路径下的 finding 结构

## 4.2 病例 B：复杂路径

- 文件：[/Users/ryan/Documents/dev/medDocs/脑卒中药学点评skill/脑卒中0447210_韩吉华.docx](/Users/ryan/Documents/dev/medDocs/脑卒中药学点评skill/脑卒中0447210_韩吉华.docx)
- 患者：韩*华
- 住院号：`0447210`
- 入院时间：`2024-11-18`
- 出院时间：`2024-12-02`

入选理由：

- `2024-11-18` 入院记录提示 `颈内动脉狭窄脑梗死（急性期）`、`左侧颈内动脉闭塞`
- `2024-11-19` 查房记录写明：脑血供差、左侧颈内动脉及左侧椎动脉闭塞，给予 `替罗非班加强抗血小板聚集治疗`
- `2024-11-21` 病程记录写明：`停用替罗非班，嘱加用波立维抗血小板聚集治疗`
- 用药时间线明确显示：`阿司匹林` 于 `2024-11-18 16:33` 开始，至 `2024-12-01 19:20` 停用；该时间锚点应直接进入 WP-3 的 event graph 样板
- `2024-12-01 20:48` 病程记录写明：`胃管内出现咖啡渣样物质`、`考虑消化道出血`、`胃液潜血阳性`，并停用 `阿司匹林、氯吡格雷、银杏叶提取物`
- 同条病程记录写明：给予 `艾司奥美拉唑泵入`
- `2024-12-02 08:00` 病程记录写明：`家属拒绝艾司奥美拉唑泵入治疗等，要求出院`

Phase 0 中，病例 B 主要用于验证：

- GPIIb/IIIa 使用指征与记录充分性
- 强化抗栓与出血风险的表达
- GI bleed 后的停药 / PPI 升级
- GI bleed 后再启动计划缺失
- 复杂路径下的 finding 结构

---

## 5. 病例与样板覆盖矩阵

| 能力点 | 病例 A | 病例 B | Phase 0 目标 |
| --- | --- | --- | --- |
| DAPT 存在 | 是 | 是 | 验证 DAPT 相关 signal / check |
| GPIIb/IIIa 暴露 | 否 | 是 | 验证替罗非班相关 signal / check |
| GI bleed 路径 | 否 | 是 | 验证 bleed signal / restart plan |
| 调脂强化 | 是 | 部分可见 | 验证 lipid-lowering check |
| 出血后 PPI 升级 | 否 | 是 | 验证 stop-treat-assess-restart 模板 |
| 出院随访 / restart 明确度不足 | 低 | 高 | 验证 insufficient / issue 边界 |

### 5.1 当前 bundle 第一版的激活 check 预期

在当前 `bundle-sample.json` 第一版下，预期激活关系如下：

- 病例 A：
  - `STROKE-TYPE-01`
  - `STROKE-DAPT-01`
  - `STROKE-LVO-01`
  - `STROKE-LIPID-01`

- 病例 B：
  - `STROKE-TYPE-01`
  - `STROKE-DAPT-01`
  - `STROKE-LVO-01`
  - `STROKE-GP-01`
  - `STROKE-GP-02`
  - `STROKE-BLEED-01`
  - `STROKE-BLEED-02`
  - `STROKE-LIPID-01`

说明：

- 病例 A 不再只是“辅助样本”，而是明确承担 DAPT、LVO/血流管理、调脂、分型清晰度验证
- 病例 B 仍然是复杂路径主样本，负责强化抗栓、GI bleed、PPI 升级、restart plan 缺失等验证

### 5.2 当前 bundle 第一版的 gating 行为预期

在修正后的 `facts_contract` 下，病例 B 预期满足以下条件分支：

- 替罗非班相关分支：
  - `require_all`
    - `medication_timeline[]` 具备 `day` 级粒度
  - `require_any`
    - `document_profile.course_events[]` 命中 `加强抗血小板` / `脑血供差`
    - 或 `document_profile.procedure_lines[]` 命中 `造影`

- GI bleed 相关分支：
  - `require_all`
    - `adverse_events[]` 至少 1 条
    - `medication_timeline[]` 具备 `day` 级粒度
  - `require_any`
    - `medications[]` 中存在 `PPI`
    - 或 `document_profile.course_events[]` 命中 `艾司奥美拉唑` / `泵入` / `拒绝`
    - 或 `followup_plan` 非空

这段预期的作用不是提前代替 runtime 判定，而是确保第二执行人在 WP-3 / WP-6 中能用同一套 facts gating 逻辑复现样板行为。

---

## 6. Phase 0 样板边界

本轮不验证：

- `clinical_event` runtime
- 医嘱实时审核
- `analysis_section`
- `plan_item`
- `education_item`
- 多病种复用

本轮只验证：

- `clinical_case` 下的 finding 型 Skill
- 一套脑卒中用药点评方法，是否能被 bundle schema、event graph、facts gating 和虚拟运行记录稳定表达

---

## 7. 直接后续动作

基于本冻结结果：

1. `WP-2` 只围绕脑卒中 finding 型 bundle 写样板
2. `WP-3` event graph 只需要覆盖这 2 份病例的真实时序复杂度
3. `WP-5` golden seed 优先从这 2 份病例起步，再扩到第 3-5 份病例
