READY。已交付：

- [限额审计](tasks/platform-capability/limits/limits-audit.md)：318 条审计记录，含分类、超限行为、Git 来源、近期触发次数及逐项建议。
- [探测脚本](scripts/dev/probe_model_limits.py)：默认仅输出数字计划；Claude 加 `--execute` 后通过现有 registry 路由测量。

确认：PPI 有 6 次输出截断、5 个处方项出现 reason 超长诊断；L7 有 24 个运行触发累计输入预算。证据不支持统一调大上限。

数据库只读；未运行模型、未改生产代码或 `.env`、未提交。脚本离线检查通过。

