# 27B 用药点评可行性试跑

本脚本不创建/发布 skill，不修改生产代码、模型路由或数据库；只生成仓库外的输入、四次原始输出、调用元数据和文字核对报告。临床正确性由药师审核。

在当前 worktree 根目录，用已有后端虚拟环境运行：

```bash
PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python tasks/patient-record-platform/evaluation/skill-trial/run_trial.py --mode prepare
PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python tasks/patient-record-platform/evaluation/skill-trial/run_trial.py --mode run
PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python tasks/patient-record-platform/evaluation/skill-trial/run_trial.py --mode review
```

默认禁止加载 `.env`，凭据必须由执行环境注入，脚本不打印或保存凭据。只有用户明确允许“平台配置加载器内部读取既有配置”时，才可增加 `--allow-platform-config`；禁止手工查看配置/密钥。`prepare` 默认使用项目文档中的本机主库连接，运行时验证数据库名和只读模式；服务内部连接同样强制 `default_transaction_read_only=on`。不调用 init_db、路由配置函数或生产审计写入，LLMClient 审计仅由试跑子类保存到仓库外。

默认产出：`~/.yxdp2/prp-phase3-gold/skill-trial/`。新试验需用 `--output` 指定新的仓库外目录；已有输入不覆盖，已有调用不重复。`--projection` 可指定冻结投影；默认优先最新 service 输出。投影必须和本机当前 published generation/version/parse 完全一致，否则终止。`--timeout` 默认240秒，无重试。

输入来自指定草案第3、4、6、7节。使用现有 patient-record compose 精确注册表路由，要求模型名严格为 qwen3.8-27b；不调用会补写路由的 patient_record resolve_model。直接复用 LLMClient 的远程JSON调用与思考参数传输，以避免定向函数输出路径强制关闭思考。温度0.2、top_p=0.9；max_tokens由现有task预算函数决定，并记录实际请求。思考关闭2次、开启2次，四次消息相同。

最多3个固定知识库检索问题，使用现有混合检索服务与已发布/可检索文档，绝不入库病历。每个交付片段最多500字符；完整返回另存仓库外。分类事实和投影来源是本次文字校验边界，不冒充正式 read_original receipt。原始 generation/projection 也留快照以供审阅。

`json_valid`使用未经修复的content严格json.loads；客户端宽容解析不算严格通过。核对facts的source_ref、摘录子串、raw_fields与条目来源归属，再按每个issue引用的有效事实匹配药名和数值+单位。未核实提及按问题内独特字符串计数，区分“只有依据命中”“输入其他位置命中”“输入无命中”；计算结果和指南阈值可能被计入，不等于编造。药名词尾补检可能误报。未出现在issues中的药名仅列为未提及，不能声称临床漏检。无临床判分、无模型裁判。
