已将 s4（80 页）、s5（43 页）加入 M4 核对清单，并完成 s5、s1、s4 的离线评分。页面类型依据 `content_units.csv` 的识别方式：只含 `text_layer` 归电子版，出现 OCR 归扫描或混合；**转录不全页优先单列**。只有电子版完整页适用 95% 召回率、98% 字段准确率验收线。

| 样例 | 分组 | 页数 | 召回率 | 字段准确率 |
|---|---|---:|---:|---:|
| s5 | 电子版完整页 | 11 | 103/147（70.07%） | 188/201（93.53%） |
| s5 | 扫描或混合页 | 28 | 212/310（68.39%） | 512/555（92.25%） |
| s5 | 转录不全页 | 4 | 46/96（47.92%） | 107/124（86.29%） |
| s1 | 电子版完整页 | 18 | 160/184（86.96%） | 460/465（98.92%） |
| s1 | 扫描或混合页 | 30 | 328/345（95.07%） | 1093/1111（98.38%） |
| s1 | 转录不全页 | 1 | N/A（0/0） | N/A（0/0） |
| s4 | 电子版完整页 | 30 | 288/520（55.38%） | 899/916（98.14%） |
| s4 | 扫描或混合页 | 46 | 461/581（79.35%） | 1426/1509（94.50%） |
| s4 | 转录不全页 | 4 | 29/64（45.31%） | 69/71（97.18%） |

**八维分项**已按上述三个分组分别列出召回率、字段准确率及各自分子分母：[s5 报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m4-electronic/s5/report-m4.md)、[s1 报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m4-electronic/s1/report-m4.md)、[s4 报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m4-electronic/s4/report-m4.md)。各目录的 `metrics.json` 可供逐维读取。s1 已有判定修订照常沿用。

不一致条目分别为 **s5：427 条、s1：260 条、s4：1279 条**；逐条清单位于各报告目录的 `disagreements/`。s4 评分时及评分后均核对为 **80/80 页**。三份样例的电子版完整页召回率均未达到 95%；新不一致条目仍待判定，不能宣布内容验收通过。[汇总与输出说明](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m4-electronic/README.md)。

s4 候选答案后续若有修改，从仓库根目录运行这一键补评命令：

```bash
python3 tasks/patient-record-platform/evaluation/transcript_coverage.py --samples s4 --output-file tasks/patient-record-platform/evidence/m4-electronic/s4/transcript-coverage.json && python3 tasks/patient-record-platform/evaluation/score_m4.py --samples s4 --system-dir system-facts-r18e --coverage-file tasks/patient-record-platform/evidence/m4-electronic/s4/transcript-coverage.json --output-dir tasks/patient-record-platform/evidence/m4-electronic/s4
```

已验证脚本编译、三份评分运行、s1–s3 默认样例选择，以及对原有 `report-m4.md` 和 `transcript-coverage.json` 的覆盖保护；未修改产品代码或提交。