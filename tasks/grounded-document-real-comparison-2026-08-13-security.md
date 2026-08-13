# 脱敏真实文档对照验收报告

生成时间：2026-08-12T18:43:04.576273+00:00

范围：仓库内 Phase-0 脱敏病例 DOCX + 医疗质量通知 DOCX；只保存哈希、结构路径和统计，不保存原文。

结论：真实文档对照已执行；本报告不授权激活，当前默认仍为 `legacy/current`。

## 病例对照

| 病例 | 选取单元 | 当前引擎 verified | 候选引擎 verified | 当前目标召回 | 候选目标召回 | 候选审计收据 |
|---|---:|---:|---:|---:|---:|---:|
| case-a | 5 | 6 | 8 | 0.400 | 0.800 | 5 |
| case-b | 9 | 0 | 15 | 0.000 | 0.889 | 9 |

## 指南探针

current 对 `guideline` scope 必须实际 fail closed；候选路径只验证接线、来源校验和审计收据，不以无金标准结果宣称质量提升。

- 候选状态：`completed`
- 候选 verified：`0`
- 候选审计收据：`3`
- current 状态：`failed`，错误码：`grounded_extraction_engine_scope_unsupported`

## 解释边界

- 目标召回只针对本次选取且在原文中出现的金标准目标，不等于整份病历召回率。
- Phase-0 gold 是 provisional seed，不是临床专家最终签字版。
- 候选调用通过现有 registry 的 `document_distillation_extract` 路由，未修改数据库路由。
- 两个开关未改变；激活前仍需正式临床金标、完整文档覆盖、真实运行审计和安全/离线 Gate。
