你是评测工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`。任务：把新增的两份电子版样例 s4、s5 纳入 M4 内容评分，并先给 s5 评分。**只改评测工具和评测文件，不改产品代码。**

# 背景

- 用户于 2026-09-27 确认：院内主要数据源是电子病历系统直接导出的 PDF。**电子版页面按 95%/98% 严格验收**，扫描件降为辅助支持。见决策记录 L 节最后一条、`phase2-plan.md` §6.0。
- 新样例（均为测试数据）：
  - s4：1238805，80 页，系统版本 `9f89575d-…`；
  - s5：1212419，43 页，系统版本 `9542cb05-…`。
- 系统结果已导出到 `tasks/patient-record-platform/evaluation/system-facts-r18e/{s4,s5}.json`（格式与 r18 相同）。
- 候选标准答案：
  - `evaluation/gold-candidates/s5/` 已完成，共 43 页；
  - `evaluation/gold-candidates/s4/` 正在另一个任务里生成，**可能还没有完成**。
- 转录单元已导出到 `backend/tests/fixtures/patient_record_facts/eval_pages/{s4,s5}/content_units.csv`。

# 要做的事

1. **协议修订**：在 `evaluation/m4-content-acceptance-protocol.md` 的修订记录（§7）追加一条，写明以下几点：
   - 新增 s4、s5，全部页面纳入核对清单；
   - 验收口径调整为：电子版页面严格验收，扫描页单独报告；
   - 计数规则不变。
2. **评分工具**：
   - `score_m4.py`：
     - 在 `PAGES` 中加入 s4（1–80）和 s5（1–43）；
     - 增加 `--samples` 参数，只评指定的样例；
     - 增加 `--output-dir` 参数，把报告和中间文件写到指定目录。**绝不能覆盖 `evaluation/report-m4.md` 和已有的 adjudication 文件。**
     - 原有 s1–s3 的默认行为保持不变。
   - `transcript_coverage.py`：支持指定样例，也支持把结果输出到指定文件，不覆盖现有的 `transcript-coverage.json`。
   - **按页区分电子版和扫描页**：用 content_units 中该页的识别方式（`source_json`/`quality_json` 里的识别方法，或页面记录的 `recognition_method`）来判断，纯文字层算电子版，含 OCR 的算扫描或混合。如果现有导出里没有这个信息，写明你采用的判断依据。
   - 报告要分组给出：①电子版且转录完整的页（验收线适用）；②扫描或混合页（单独报告）；③转录不全的页。
3. **给 s5 评分**：输出到 `tasks/patient-record-platform/evidence/m4-electronic/`，包括报告、各维度的分子和分母，以及不一致条目清单（供后续判定）。
4. 如果 s4 的候选答案已经完整（80 页），就一起评；如果不完整，不要评 s4，在报告里写明，并给出 s4 完成后的一键补评命令。
5. 同时把 s1（`system-facts-r18/s1.json`，已有判定）按新的分组口径重新出一份报告，放到同一目录，方便三份电子版合并查看。s1 已有的判定结果照常应用。

# 纪律

- 不要修改 `backend/app`、`frontend/`；
- 不要修改 `evaluation/gold-candidates/`（另有任务在写）；
- 不要 commit；不要连接数据库；不要读 `.env`；
- 另有 Codex 任务在修改产品代码和 `evidence/phase1-closeout/`，不要动这些地方。

# 最终回复

用中文说明：
- s5 的结果（以及 s1、s4，如果已评），按"电子版完整页 / 扫描或混合页 / 转录不全页"分组，给出召回率和字段准确率，以及各维度的分项；
- 不一致条目的数量；
- s4 的补评命令。
