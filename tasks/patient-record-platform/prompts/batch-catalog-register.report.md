已修复，未提交。

- 三个键已归入“输入类型”，补齐大白话四段说明；policy 经脚本重新生成并通过 `--check`，验收索引仅新增 `pending`。
- `list<encounter>` 限 admin/dev 试用。`encounter` 也保留 `trial`：计划 §8 明确不翻转状态，当前 `check_one_record` 索引仍待验收。
- 新增三项回归，定向 **34/34 通过**。固定组合带已发布子能力时，admin/dev 的试跑及正式用途声明均通过目录门禁；正式运行仍需父包装发布和成功试跑证明。
- 最终全量：**11,441 项，90 failures、273 errors、65 skipped**。与 `origin/main` 全量对照，**新增失败 0**。[详细清单与证据](/tmp/planc-suite-comparison.md)

未读改项目 `.env`，未调用真实模型。