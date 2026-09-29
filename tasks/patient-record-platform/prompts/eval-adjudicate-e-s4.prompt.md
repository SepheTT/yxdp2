你是严谨的病历核对员，负责 M4 内容验收的**初判**。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`。

本次负责的样例：**s4**。你的初判之后会由 Claude 对照原页复核关键部分，再由用户抽查。请**独立、严格地对照原页图片**判断，不要默认相信候选答案或系统结果中的任何一方。

# 必读

1. `tasks/patient-record-platform/evaluation/m4-content-acceptance-protocol.md`：第 4 节（粒度、计入与不计入，含两批补充）、第 5 节、第 7 节
2. `tasks/patient-record-platform/evaluation/gold-format.md`

# 输入

- 待判条目：`tasks/patient-record-platform/evidence/m4-electronic-v2/s4/disagreements/s4.json`（不一致条目）以及 `tasks/patient-record-platform/evidence/m4-electronic-v2/s4/agreement-sample/s4.json`（一致抽样条目，需要复核两边是否犯了同样的错误）。每条包含：id、type（missed、extra、field_mismatch 或 agreement）、页号、维度、候选答案条目 gold、系统条目 system、不同的字段。
- 原页图片：`~/.yxdp2/prp-gold/pages/s4/pNNN.png`（2 倍分辨率）。看不清时，用 PIL 把局部裁剪、放大后保存到 `/tmp`，再打开查看。

# 判定规则

每一条都要**打开对应页面的图片**，找到相应位置后再下结论，结论只能是以下五种之一：

- `gold_correct`：候选答案正确。
  - missed：原页确有此事实，系统漏抽；
  - extra：原页没有此事实，或者按协议不应计入，系统多抽；
  - field_mismatch：候选答案的字段值正确，系统的值错误。
- `system_correct`：系统正确，候选答案有误。例如候选答案抄错了值；该列的没列（extra 条目）；或者列了原页没有、或按协议不应计入的内容（missed 条目）。**必须**在 `corrected` 中给出修正后的候选答案条目：`{"fields": {...}}`，写原页原值。如果属于"候选答案不该列"，就判为 `not_countable`，不要写 corrected。
- `both_wrong`：两边都不对。在 `corrected` 中给出正确条目。
- `not_countable`：该内容按协议第 4 节不计入（例如勾选项、曲线估读值、整段叙述、签名、表头等），无论哪一方列出了它。
- `undecidable`：原页确实无法辨认。在 note 中写明原因。

其他要求：

- **字段值的对错一律以原页原文为准**：逐字比较，数字、小数点、单位、日期写法都必须一致。系统和候选答案的写法差异（例如"床  号"与"床号"、数值与单位分开写或合并写）如果协议规定视为相同，就不算错。
- 对于 agreement 条目，只有在确认两边犯了同样的错误时才判 `both_wrong`，否则判 `gold_correct`，表示一致且正确。
- `key_fact` 标记：身份信息、药名、剂量、检验数值、单位、各类时间属于关键事实，标为 `true`。
- `confidence`：`high`、`medium` 或 `low`。手写、模糊的地方如实填写 low。

# 输出

写入 `tasks/patient-record-platform/evaluation/adjudication-draft/s4.json`，格式如下：

```json
{
  "<id>": {
    "verdict": "gold_correct",
    "corrected": {"fields": {}},
    "note": "简短理由，写明在原页上看到了什么",
    "key_fact": true,
    "confidence": "high",
    "type": "missed",
    "page": 25
  }
}
```

条目较多，请按页分批处理：每处理完一页的全部条目，就把结果合并写回文件，避免中途丢失。每一个 id 都必须有结论，不能遗漏。

# 纪律

- 只写 `adjudication-draft/s4.json`，不改其他任何文件；不 commit；不连接数据库或服务；不读取 `.env`。

# 最终回复

用中文写明：

- 各种结论的数量，并按类型与维度分类统计；
- 候选答案有误的条目数，以及主要错误模式；
- 系统有误的主要模式；
- `confidence` 为 low 的条目数。

# 本轮补充（2026-09-27，电子版样例）

- 本样例是电子版病历，验收口径见决策记录 L 节最后一条。条目较多，务必按页分批写回，不能遗漏任何 id。
- 候选答案本身抄错的情况（判为 `system_correct` 或 `both_wrong`）要特别留意：它们会用来修正候选答案，修正结果长期有效，与系统版本无关。
- 系统之后会修复并重跑。因此"系统漏抽或抽错"的结论只作为当前记录，下一轮评分时会重新比较。
