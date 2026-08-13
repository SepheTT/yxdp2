# 结构解析与证据抽取安全/离线 Gate 收据

生成时间：2026-08-12T14:28:02Z

结论：开发镜像构建、依赖一致性和 Linux 无网 smoke 均通过；正式激活仍被阻断，两个默认开关保持 `legacy/current`。

## 已通过

- 新增依赖环境：56 个 distribution，`pip-audit` 已知漏洞为 0；AnyDoc 0.1.8 为 MIT，LangExtract 1.6.0 为 Apache-2.0。
- Rust 锁文件：192 个依赖，漏洞 0；有 1 个 `ttf-parser 0.25.1` 未维护提示（RUSTSEC-2026-0192）。
- Linux/arm64 backend 镜像构建成功，镜像 ID 为 `sha256:3fb208ec2979a9db96376fa7d2a9a486677ff38d4179bdad53e2c70114c1526e`，大小 3,523,165,542 bytes。
- `--network none`：DOCX 表格解析成功；默认开关仍为旧路径；当前事实抽取可运行；候选抽取在 registry 关闭时 fail closed。

## 激活阻断

- 最终 backend 镜像 Trivy 仍有 44 High + 8 Critical：系统包 30、既有 Python 环境 7、镜像中的 Docker CLI 15。新引入的两个直接包未命中，但计划规定可达路径 High/Critical 必须修复、移除或经用户书面接受。
- XLS/XLSX 百分比显示语义未保留，因此继续走 legacy。DOC/DOCX/CSV 的候选结构解析胜出，但本次不做激活。
- 抽取对照仅为合成契约测试，缺少临床金标、审核人收据和真实 registry/audit 收据。
- 加密/深层嵌套/原生崩溃隔离样本及正式医院离线交付包尚未完成。

详细原始报告见同目录 `pip-audit`、CycloneDX、Trivy 和自动对照 JSON。此收据不授权激活、发布正式 Chat Workflow 或批量重建历史文档。
