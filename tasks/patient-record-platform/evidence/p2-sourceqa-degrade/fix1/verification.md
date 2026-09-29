# Source QA 切段与 issue 修复验证

- 主线限制：`backend/app/services/document_source_limited_explanation_service.py:57` 为最多 6 段；`:58` 为每段最多 4 引用；`:70` 为每段最多 1,200 字。
- 测试先行：新增的 6 项测试首次运行时有 12 个子用例断言失败、2 个环境依赖错误；随后隔离来源转换并使用现有 Python 3.11 虚拟环境及 fix3 离线守卫。
- 修复后专项：33/33 通过，详见 `focused.json`、`focused.log`。新增测试为 7/7，覆盖 9 份真实正文、密集单行引用、超长单句、可合并与不可合并段数、supported/重复 issue。
- 离线复现：9/9 份正文无损拼回；修改后段数 2–6，每段引用 1–4，字数 13–774。逐题数据及不超过 60 字的摘录见 `replay.md`、`before.json`、`after.json`。
- 冻结回归：114 模块加 `offline_tests.py` 共 1,408 项，1,327 通过、62 跳过、35 错误、1 失败；失败、错误、跳过的用例身份与 degrade 基线完全一致。详见 `summary.json`、`baseline-comparison.json`、`results.json`。
- 全程使用离线守卫，阻断网络、数据库连接、子进程及 `.env`/金标读取；未启停服务、调用真实模型、切换分支或提交。
