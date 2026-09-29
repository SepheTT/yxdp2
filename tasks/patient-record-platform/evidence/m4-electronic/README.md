# M4 电子病历样例暂定内容评分

2026-09-27 离线评分。s5 使用 `system-facts-r18e/s5.json`，s4 使用 `system-facts-r18e/s4.json`，s1 使用 `system-facts-r18/s1.json`。s4 候选答案评分时覆盖 80/80 页；s5 为 43/43 页。s1 既有判定修订已写入候选答案，本次沿用。

| 样例 | 分组 | 页数 | 召回率 | 字段准确率 | 不一致条目（整份样例） |
|---|---|---:|---:|---:|---:|
| s5 | 电子版完整页 | 11 | 103/147（70.07%） | 188/201（93.53%） | 427 |
| s5 | 扫描或混合页 | 28 | 212/310（68.39%） | 512/555（92.25%） |  |
| s5 | 转录不全页 | 4 | 46/96（47.92%） | 107/124（86.29%） |  |
| s1 | 电子版完整页 | 18 | 160/184（86.96%） | 460/465（98.92%） | 260 |
| s1 | 扫描或混合页 | 30 | 328/345（95.07%） | 1093/1111（98.38%） |  |
| s1 | 转录不全页 | 1 | N/A（0/0） | N/A（0/0） |  |
| s4 | 电子版完整页 | 30 | 288/520（55.38%） | 899/916（98.14%） | 1279 |
| s4 | 扫描或混合页 | 46 | 461/581（79.35%） | 1426/1509（94.50%） |  |
| s4 | 转录不全页 | 4 | 29/64（45.31%） | 69/71（97.18%） |  |

每份样例的 `report-m4.md` 给出八维分项；`metrics.json` 保留各维度分子、分母及页号；`disagreements/<sample>.json` 是逐条不一致清单；`agreement-sample/<sample>.json` 是一致条目的固定种子抽样。页面分类和转录覆盖详情在 `transcript-coverage.json`。

页面类型取 `content_units.csv` 中每条单元的 `source_json.method`（必要时回退到 `recognition_method` 或 `quality_json.recognition_method`）：全是 `text_layer` 才算电子版，出现 `ocr` 即归扫描或混合。转录不全优先单列。s1 第 34 页没有转录单元、候选事实为 0，保守归入转录不全组，指标分母不受影响。

电子版完整页才适用 95% 召回和 98% 字段准确验收线。s5、s4 尚无逐条判定；s1 这轮 r18 的不一致仍待复核。三个样例的电子版完整页召回均未达到 95%，且出处跳转和用户抽查未在此脚本中验证，因此不能宣布内容验收通过。

s4 候选答案如有后续修改，从仓库根目录一键补评：

```bash
python3 tasks/patient-record-platform/evaluation/transcript_coverage.py --samples s4 --output-file tasks/patient-record-platform/evidence/m4-electronic/s4/transcript-coverage.json && python3 tasks/patient-record-platform/evaluation/score_m4.py --samples s4 --system-dir system-facts-r18e --coverage-file tasks/patient-record-platform/evidence/m4-electronic/s4/transcript-coverage.json --output-dir tasks/patient-record-platform/evidence/m4-electronic/s4
```
