# 结构解析与证据抽取自动验收报告

生成时间：2026-08-12T19:06:23Z

结论：代码级合成样本与硬校验契约可执行；两个新增能力均保持默认关闭，当前报告不授权激活。

## 文档结构解析对照

| 格式 | 旧路径 | 候选路径 | 结构块/表格/单元格 | 峰值内存 | 决策 |
|---|---:|---:|---:|---:|---|
| .csv | 43 字符 | 43 字符 | 17/1/8 | 37978112 | candidate |
| .doc | 65 字符 | 70 字符 | 20/1/7 | 38273024 | candidate |
| .docx | 65 字符 | 70 字符 | 20/1/7 | 43466752 | candidate |
| .xls | 0 字符 | 46 字符 | 19/1/9 | 38191104 | legacy |
| .xlsx | 62 字符 | 46 字符 | 19/1/9 | 38535168 | legacy |

激活判定：`keep_legacy`。原因：XLS/XLSX 显示语义和最终交付镜像 High/Critical Gate 尚未关闭。

## 证据抽取对照

| 路径 | Precision | Recall | F1 | 已校验事实 |
|---|---:|---:|---:|---:|
| current | 0.600 | 0.500 | 0.545 | 5 |
| candidate | 1.000 | 1.000 | 1.000 | 6 |

不存在于原文的候选最终状态：`review_required`。激活判定：`keep_current`。

这里的候选结果由静态合成模型产生，只证明接线和原文硬校验，不冒充临床金标质量结论。

## 安全输入夹具

- 深层嵌套：`anydoc_resource_limit`，fail closed。
- 加密错误协议映射：`anydoc_encrypted`，fail closed；原生加密 OOXML 仍需交付安全作业提供正式夹具。
- Worker 崩溃样响应：`anydoc_worker_invalid_response`，fail closed；本次为受控空响应模拟，没有诱发真实 native crash。

## 当前 Gate

- 默认：旧解析路径 + 当前事实抽取路径。
- 未执行：正式激活、历史文档批量重建、正式 Chat Workflow 发布。
- 已完成：本机 Linux/arm64 镜像无网导入与 DOCX parse smoke、镜像扫描、受控恶意输入夹具、离线交付目录静态自检契约。
- 后续激活前仍需：临床审核金标、真实模型审计收据、正式医院 release/seed 交付包在目标 Linux 主机上的验收，以及最终镜像 High/Critical 处置。
