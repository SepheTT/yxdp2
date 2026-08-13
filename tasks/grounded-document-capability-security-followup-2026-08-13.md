# 结构解析与证据抽取安全复验收据

## 结论

代码、依赖、镜像构建、无网导入、AnyDoc 资源限制和受控 worker 失败语义均已完成并通过；正式能力仍保持 `legacy/current`，未激活。

## 已完成

- `backend/pyproject.toml` 将 `cryptography` 最低版本提升到 `46.0.7`，本机虚拟环境已更新到 `50.0.0`，`pip check` 通过。
- backend/worker/nsjail Dockerfile 统一使用目标架构 Docker CLI `29.3.1`；`scripts/build.sh` 与依赖实际 Python floor 统一为 `>=3.10`。
- 新镜像 `yxdp2-grounded-review:security-fix` 构建通过，平台 `linux/arm64`，digest `sha256:f85181f53788cc57b9cfcbe40ec580b8599760da9e3a3fdfea916620e62569af`。
- 镜像 `--network none` 导入 AnyDoc/LangExtract/backend 通过；`cryptography=50.0.0`、Docker CLI `29.3.1`；脱敏病例 `case-a.docx`、`case-b.docx` 的 AnyDoc worker 解析通过，峰值 RSS 约 39 MiB。
- Trivy 0.66.0 扫描新镜像：`7 Critical + 33 High`。相对旧收据 `8 Critical + 44 High` 有下降，但仍未达到激活 Gate；这些残余主要来自 Debian/Perl/PCRE2、setuptools vendor wheel/jaraco，以及 Docker CLI Go stdlib，不能隐瞒为“无漏洞”。
- 40 项 backend 定向测试通过；新增 AnyDoc 超时、加密错误协议映射、worker 崩溃样空响应 fail-closed 测试通过。
- `grounded_document_capability_acceptance.py` 新增无 PHI 深层嵌套真实资源限制夹具、加密错误映射夹具、受控 worker 崩溃样响应夹具；三项均 fail closed。原生加密 OOXML 和真实 native crash 仍留给隔离 release security job，不在普通测试中诱发。
- 脱敏真实病例对照重跑：case-a 候选目标召回 `0.800`，case-b `0.889`；候选属性字段匹配率分别 `0.417`、`0.571`。这是 provisional seed 对照，不是临床专家金标结论。
- 前端 grounded-chat 测试 11 项通过；文档蒸馏/Library 测试通过；Next.js 55 个静态页面构建通过；本机 `/health` 返回 `{"status":"ok"}`，`/library` HTTP 200。
- 离线交付目录 validator、acceptance harness 静态模式和相关契约测试通过。

## 尚不能代替用户/医院完成的 Gate

1. 临床专家正式金标与签字；
2. 真实模型 registry/audit receipt 和生产质量确认；
3. 真实医院 release/seed 输入缺失，当前主机没有可生成正式交付包的那两份输入；
4. 最终镜像 High/Critical 漏洞必须修复、移除或由用户书面接受；
5. 正式 Linux 目标主机的离线安装、导入、verify 和业务回归。

因此当前判定是：**开发和自动化验证完成；激活未授权**。默认仍为：

```text
NON_PDF_PARSER_BACKEND=legacy
GROUNDED_EXTRACTION_ENGINE=current
```
