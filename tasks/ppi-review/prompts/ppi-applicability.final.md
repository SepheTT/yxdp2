已完成四项系统修复，临床边界判断保留。

- 定向 168 项通过；全量 11,866 项，相对 main 无新增失败。共同保留 90 failures、272 errors。
- 真实回放：合理 2、不合理 10、需人工 45、技术失败 3，分布未变。
- 诊断共识词法交付由 0/1 提升至 1/1，上限仍为 12。
- 保守输出估算约 5122 tokens，距 8192 余量约 3070；未调用真实模型验证。

未改 `.env`、未写真实 DB、未提交；患者内容留在仓库外。

[详细报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppiapp/tasks/ppi-review/prompts/ppi-applicability.report.md)