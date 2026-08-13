# 镜像安全复验：Docker CLI 29.7.2

生成时间：2026-08-13T03:28:00Z

## 已验证

- 镜像：`yxdp2-grounded-review:security-fix-29.7.2`
- 平台：`linux/arm64`
- digest：`sha256:2b354d483f6840404b82951f1ed66796971d926afdca5d3e7f75a2ff8829d19b`
- 镜像大小：约 `3.52 GB`
- 容器内 Docker CLI：`29.7.2`
- 容器内 `cryptography`：`50.0.0`
- `--network none` 导入 AnyDoc、LangExtract、cryptography：通过
- 脱敏病例 AnyDoc worker 解析：通过

## 同口径 Trivy 结果

Trivy `0.66.0`，仅启用 `vuln` scanner，直接扫描本地镜像：

| 镜像 | Critical | High | Medium | Low | Unknown |
|---|---:|---:|---:|---:|---:|
| security-fix（旧） | 7 | 33 | 74 | 68 | 29 |
| security-fix-29.7.2（新） | 7 | 26 | 79 | 98 | 29 |

High 从 `33` 降到 `26`，但 Critical 没有下降。新扫描中 3 个 Critical、7 个 High 有可用修复版本；其余仍由扫描数据库报告为无修复版本，不能把结果表述为“无漏洞”。

## Gate

镜像构建、离线导入和运行时 smoke 已通过；High/Critical 仍阻塞激活。需要在激活前移除这些问题，或由有权限的负责人留下明确的书面风险接受记录。当前默认仍为 `legacy/current`。
