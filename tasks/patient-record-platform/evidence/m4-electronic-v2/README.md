# M4 电子病历样例 v2 暂定评分与 v1 差异

2026-09-27 离线重算。输入与 v1 相同：s1 用 `system-facts-r18/s1.json`，s4、s5 用 `system-facts-r18e`；沿用原候选答案，包括 s1 已修订的判定结果。只改评测脚本和协议 §7，未改产品、候选答案或 v1。每个样例的 `report-m4.md` 和 `metrics.json` 有八维分子、分母、百分比及页号；`disagreements/<sample>.json` 是下一步逐条判定的新版清单。

## 分组与合计

转录完整性仍按候选事实的核心原值在该页转录中的覆盖率 ≥90% 判定，不看抽取结果。**有文字层**（`text_layer` 或 `text_layer+ocr`）的完整页计入电子版；**只有 OCR** 的完整页计入扫描页；转录不全或来源未知优先单列。三个样例都没有 OCR-only 页。当前数据没有可靠的事实级来源绑定，不能把嵌图事实单独计为“电子版页中的图片内容”；此处按页分组。

| 样例 | v2 分组 | 页数 | 召回率 | 字段准确率 |
|---|---|---:|---:|---:|
| s1 | 电子版完整页 | 48 | 488/529（92.25%） | 1553/1576（98.54%） |
| s1 | 扫描页 | 0 | N/A | N/A |
| s1 | 转录不全页 | 1 | N/A（0/0） | N/A（0/0） |
| s4 | 电子版完整页 | 76 | 749/1101（68.03%） | 2311/2425（95.30%） |
| s4 | 扫描页 | 0 | N/A | N/A |
| s4 | 转录不全页 | 4 | 29/64（45.31%） | 69/71（97.18%） |
| s5 | 电子版完整页 | 39 | 315/457（68.93%） | 700/756（92.59%） |
| s5 | 扫描页 | 0 | N/A | N/A |
| s5 | 转录不全页 | 4 | 46/96（47.92%） | 107/124（86.29%） |

三个电子版完整页组的召回率仍低于 95%；s4、s5 的字段准确率低于 98%。这些是暂定工程评分，未完成逐条复核、用户抽查和出处跳转验证，不能宣布内容验收通过。

## v1 → v2 的变化

| 样例 | v1 电子版完整页 | v1 扫描或混合页 | v2 电子版完整页 | 从“扫描或混合”移入电子版 | 不一致清单 v1 → v2 |
|---|---|---|---|---|---:|
| s1 | 18 页；160/184、460/465 | 30 页；328/345、1093/1111 | 48 页；488/529、1553/1576 | 30 页；328/345、1093/1111 | 260 → 260 |
| s4 | 30 页；288/520、899/916 | 46 页；461/581、1426/1509 | 76 页；749/1101、2311/2425 | 46 页；461/581、1426/1509 | 1279 → 1283 |
| s5 | 11 页；103/147、188/201 | 28 页；212/310、512/555 | 39 页；315/457、700/756 | 28 页；212/310、512/555 | 427 → 427 |

表中的两组分数依次为“召回分子/分母、字段正确数/比较字段数”。转录不全组及其分数没有变化；v2 扫描页均为 0。s1 和 s5 的完整页数字只因分组搬移而改变，没有字段判定变化。s4 的完整页召回分子/分母与 v1 两完整页组之和相同，字段正确数从 **2325/2425 降为 2311/2425**：4 处写法统一后变为一致，另有 18 处原先被 NFKC 压平的指数记法差异显现（净减 14）。

s4 消失的 4 条清单项是第 12 页 3 条 `×10⁹/L` 对 `×10^9/L`，以及第 78 页 1 条 `mmol/l` 对 `mmol/L`。新增 8 条 `result` 不一致，另有 10 条原有不一致新增 `result` 差异，均涉及候选答案 `×10⁹/L`、系统 `×109/L`。原 v1 把上标 ⁹ 经 NFKC 压成普通 9，使两者误判相同；v2 保留指数语义，因此这些条目留待对照原页判定，不能自动视为等价。s1 的候选答案和结果沿用；其 v2 清单与 v1 完全相同。

数值比较仍按协议第 5 节的严格原值规则：`10.9` 与 `10.90` 不相同；没有需要另定的数值精度口径。本次没有作数值舍入或容差处理。

## 离线复算

从仓库根目录运行；v2 开关是显式的，原 s1–s3 默认评分路径保持原比较方式。v1 与 `evaluation/report-m4.md` 不作为输出目标。

```bash
python3 tasks/patient-record-platform/evaluation/transcript_coverage.py --samples s1 s4 s5 --electronic-v2 --output-file tasks/patient-record-platform/evidence/m4-electronic-v2/transcript-coverage.json
python3 tasks/patient-record-platform/evaluation/score_m4.py --samples s1 --system-dir system-facts-r18 --coverage-file tasks/patient-record-platform/evidence/m4-electronic-v2/transcript-coverage.json --output-dir tasks/patient-record-platform/evidence/m4-electronic-v2/s1 --electronic-v2
python3 tasks/patient-record-platform/evaluation/score_m4.py --samples s4 --system-dir system-facts-r18e --coverage-file tasks/patient-record-platform/evidence/m4-electronic-v2/transcript-coverage.json --output-dir tasks/patient-record-platform/evidence/m4-electronic-v2/s4 --electronic-v2
python3 tasks/patient-record-platform/evaluation/score_m4.py --samples s5 --system-dir system-facts-r18e --coverage-file tasks/patient-record-platform/evidence/m4-electronic-v2/transcript-coverage.json --output-dir tasks/patient-record-platform/evidence/m4-electronic-v2/s5 --electronic-v2
```
