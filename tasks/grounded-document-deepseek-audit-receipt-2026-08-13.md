# DeepSeek 真实模型审计收据

生成时间：2026-08-13T02:58:18.255874+00:00

本收据只包含脱敏病例的哈希、结构统计和模型调用统计，不包含病例原文、提示词、回答正文或密钥。

## 路由与调用

- 任务路由：`grounded_structure_extract`
- 实际模型：`deepseek-v4-flash`
- registry 配置版本：`23`
- 调用总数：`16`（case-a 5、case-b 8、guideline 3）
- HTTP 200：`16`
- 失败调用：`0`
- 来源：仓库内 Phase-0 脱敏 DOCX 夹具
- 默认开关未改变：`NON_PDF_PARSER_BACKEND=legacy`、`GROUNDED_EXTRACTION_ENGINE=current`

## 结果边界

| 文档 | 选取单元 | 已处理 | 未处理 | verified | 目标召回 | 属性字段匹配率 | 覆盖完整 |
|---|---:|---:|---:|---:|---:|---:|---|
| case-a | 5 | 2 | 3 | 2 | 0.400 | 0.333 | 否 |
| case-b | 8 | 6 | 2 | 6 | 0.750 | 0.429 | 否 |

指南探针完成了 `3` 次调用并产生 `0` 个 verified 事实；它没有临床金标准，因此只证明接线和审计收据存在，不证明质量提升。

## Gate 结论

真实 DeepSeek 调用和审计链路已验证，但这不是激活授权。当前仍需临床专家正式金标与签字，并完成完整文档覆盖、正式 Linux release/seed 和最终镜像安全处置。
