# BIN-PR4 实施报告

状态：**PARTIAL**。文件完整性、精确版本详情、来源 codec 与目标文件事实重建已实现；真实表单导出包的目标安装仍被既有内容一致性门阻断，不能声明整条迁移链通过。日期：2026-10-11。

## 目标、授权与基线

唯一目标：有 `bundle_assets` 的版本，其正式发布快照、精确版本 resources、运行 `/skill` 挂载和内容 ZIP 对同一份 path/size/原 bytes SHA-256 保持一致；损坏必须失败，来源身份不能成为目标端文件授权。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-binpr4`，分支 `feat/authoring-binary-inheritance-pr4`，起始 HEAD `9adf14c076e20bbd591c4005d5ed91cf1f7f1db0`。初始只有未跟踪 `.codex-out/`，保留。已读 AGENTS.md 决策标准、两份优先文档、Skill 创建协议、文件继承计划全文、BIN-PR1/2/3 报告及 content-release 系列报告。用户已确认整条线和本步范围、由 Claude 代确认技术接线，本轮据此实施，不另加审批。

现场只读能力/资产查询返回 products 11、method types 13、capabilities 23、skills 3871、packages 81、KB 27、rule collections 7；authoring readiness 可读。这里只证明当前主栈接口及库存可用，本工作树没有部署到 8000/3000。现场内容 PR3 安装入口与精确版本详情 owner 已存在。

原始因果链：apply 已保存文件清单，但 publish 的 snapshot 异常只在引用脚本时阻断，附件版本可能被 best-effort catch 当作发布成功；snapshot 重用未核实物；resources 未核新清单；codec 对新来源子对象未知，且目标不应继续携带源 file_id。这些缺口分别在原 owner 的窄调用处关闭。

## 实现

| 文件 / owner | 最小接线及理由 |
| --- | --- |
| `authoring_bundle_asset_service.py` | 校验持久 result_files/digest，复用 BIN-PR1 有界目录枚举核 path/size/hash；目标按实际导入 bytes 重建 result_files、目标 skill/version 基线、来源和 asset_ref，operations 清空，不依赖源 file_id |
| `skill_service.py` | 发布位写入前核文件；有 bundle_assets 的 snapshot 异常传播给原外层事务，保留旧发布指针；原业务资格门不变 |
| `skill_snapshot_service.py` | 新快照生成前/后核清单；重用前核 identity、业务文件、source/compiled 文件及既有 digest；损坏旧快照不删除或重建，失败只清理本次新建目录；manifest shape/digest 算法沿用原实现 |
| `skill_resources_service.py` | 沿原精确 version loader 和 ACL，草稿/快照核完整性后返回 hash、source、source_kind；仅已有正文权限可得到 source_file_id；损坏返回 blocked/空文件列表。无 version 默认路径不增加 hash 读取 |
| `api.ts`、`SkillDetailPage.tsx` | 可选字段增量；文件来源文案、折叠 SHA-256；随精确版本切换刷新。binary 无正文预览，也不把来源 file_id 变成预览链接 |
| `general_skill_release_codec.py` | bundle_assets 顶层和 baseline/operations/result_files 窄字段表；来源审计不改变内容 hash，最终文件事实必须等于 bundle_files。未知字段仍拒绝；有已验证只读资产事实的非 UTF-8 文件按原 bytes 运输，控制文件不放宽 |
| `content_deployment_service.py` | 正式导入 owner 落盘后，以目标 bytes/目标身份重建事实；去掉源操作及 file_id，form_source 留业务文字/选择/检查项、去掉源确认与身份 |
| `content_release_service.py` | 实测表单路径带有 markdown importer 自动写的精确空 general DSL marker，且未声明输出类型存 NULL；仅此 marker 和 NULL/空列表按原无规则语义规范化，实际规则及额外 DSL 字段仍拒绝 |
| 测试 / manifest | 新公共小 fixture、两个单元/隔离 PG 模块、详情 DOM 增量；manifest 原组与顺序不变，只在末尾追加 BIN-PR4 |

表单 `form_source` 的业务字段为 assembler_version、processing、choices、source_text、table_checks；源 form/generation/route/确认/file_id/digest 身份只作来源审计。没有整对象排除 authoring_meta；文件 bytes 仍进入内容投影。两协议 runtime 生产文件未修改，只验证现有调用点到 adapter 的 root/readonly 参数。

无 DDL、无新 ZIP endpoint、无 runtime/内容发布重写、无模型/预算/证据门/知识绑定策略修改、无历史回填。

## 验证及证据边界

使用 `binary_bundle_fixture.py` 生成公开小文件：SKILL.md、CRLF README.md、references/guide.md、有效小 xlsx/docx/pdf/png、300000 bytes 严格 UTF-8 大文本、GB18030 文件。没有历史患者资料。大文本使用可控随机 ASCII，避免纯重复文本触发原 ZIP 压缩比限制；未调宽 ZIP 限制。

| 验证 | 实际结果 | 证据 |
| --- | --- | --- |
| 最终定向回归 | 421 项，失败 0、错误 0、跳过 0；58.082 秒 | `/tmp/binpr4-checks/backend-targeted.log`、`.json` |
| 新增用例 | 20 项均在最终定向和平台运行中通过；含真实表单安装拒绝负例 | `test_authoring_binary_consistency.py`、`test_authoring_binary_consistency_pg.py` |
| 详情 DOM | 23 项通过、零跳过，1.59 秒；含来源/hash 精确版本切换及 binary 无来源预览 | `/tmp/binpr4-checks/detail-dom.log` |
| TypeScript | `tsc --noEmit --incremental false`，退出 0，13.4 秒 | `/tmp/binpr4-checks/tsc.json` |
| 平台验收 | 2699 项，失败 0、错误 0、跳过 0；706.138 秒 | `/tmp/binpr4-checks/platform.log`、`.json` |
| 实际 Docker `/skill` | 9 文件 size/hash 相等；写入退出 2；测试容器已删除 | `/tmp/binpr4-checks/sandbox-read.json` |
| 实现冻结 / diff | 14 个实现和测试文件 hash 一致；diff check 通过；index 为空 | `/tmp/binpr4-checks/frozen-files.json` |

定向覆盖原 `test_general_authoring_*`、version-owned/package、snapshot/resources、content release/contract/general export/install/codec、BIN-PR1/2/3、form 与 ability details 等模块。新增用例覆盖漏/多/改文件、复制后的错误清单、损坏旧快照不重建、不完整旧快照不成功、附件 snapshot 异常回滚、失败新发布保留旧指针、两个精确版本和 ACL、来源/正文权限、未知来源字段与 hash 漂移、非 UTF-8 原 bytes、两协议 adapter、正式 ZIP 逐路径 hash、无源 file_id 的目标事实/重放。

正式 publish/PG 用例复用既有合法通用 fixture，模型 readiness/route/preflight 为离线 stub；实际执行 session/candidate/apply、PG 事务、发布及 snapshot/content owner。它证明文件链和回滚，不证明真实模型资格、AI 文字修订或正式业务技能发布。新增 20 项中包含一个预期拒绝的真实表单安装负例；测试绿不等于这条安装路径成功。

实际 sandbox 使用已存在的 `skill-runtime:latest`（image ID `sha256:0d844530ba35f63333c2800e3d9355f28d2dea6477c759ee2b`），沿原 Docker adapter、网络关闭、`/skill:ro` 读取。数据库/storage 清理前保留公开发布快照的 bytes 副本，再复制到工作区专用临时目录进行 bind；下表 9 个文件均由容器实际读取/hash，等于该快照与正式 ZIP 所核事实。没有安装镜像、恢复 VM 或更改 Docker 共享配置。

初始两次用临时路径 bind，容器可启动但 `/skill` 实读 0 文件，hash 验证失败；工作区临时路径重试读取 9 文件并通过。这是本次探测路径差异，不作为 runtime 错版证据，也没有修改 runtime 路由。每次均清理自己的容器，最终 label 查询为空；临时工作区目录自动移除。该事实证明公开快照副本的实际只读消费；两协议的真实生产调用点由独立 contract 验证，不等于真实 AI/run 端到端已执行。

公开隔离 fixture 链：skill `ac37b8ce-bf16-4e71-ba4a-5018f32eabbb`，version `5ab99038-4847-4d06-ad4c-b0cb4f825ede`，package `2c206bf9-3f97-4a96-a4fa-8ee8c8526cac`，content release `a453025d-762f-4419-bfb2-af866f8ca91f`；ZIP SHA-256 `d410e6c9386ac8313e2c3cbea0c2cd4fc6e97b645c0ee10f4f516f2a0df6448b`。原 ZIP 位于测试临时 storage，测试退出后清理；公开 bytes 副本及逐文件证据保留在 `/tmp/binpr4-checks/evidence/`，可按测试重现正式 ZIP。

| 路径 | bytes | 实际 `/skill` SHA-256（与快照/ZIP 相同） |
| --- | --- | --- |
| `README.md` | 14 | `327e73dc118d07ce9be1ae0cf54630cff8fc8611bfbdf6639b46610b8b2af184` |
| `SKILL.md` | 289 | `c33d676af390b2557f448b769933f436020089aced0f36bae9a4200ae8715acb` |
| `assets/templates/a.xlsx` | 4835 | `9737ac7f4a986da84df3aa57e74a1cbc8f5673f08086be10b621b13023b73b38` |
| `assets/templates/b.docx` | 36588 | `db1bda93138ef798818f644794067d92fa5a4a03f708b07ca5c18f08dfba351a` |
| `images/d.png` | 68 | `6b1048f8a6d40bac0b2954c18fefa40c4ea7a96120fc2e54b7317c0e43c2bbec` |
| `references/c.pdf` | 808 | `09137e023ce8b12a5cfef54e08d71bc6a564e09a63a4379bec5fc4bd73adbfd4` |
| `references/gb.txt` | 4 | `9485702c85d23d7480e5b7d215e75d3a4cb0196265a5959c718288255553eb23` |
| `references/guide.md` | 23 | `2cf3e2c0a9c4a69cdd7782ff3e15af574b2e7bf82afd9f34d8d92911d41e4c63` |
| `references/large.txt` | 300000 | `db9400c661bff02f77c7d0eae6c95d39e17f4bfb0e90e2ade97910adfea3af77` |

没有执行真实模型调用、浏览器走查或本工作树的主栈运行；详情只执行 DOM 和 tsc。两协议 contract 使用 adapter subprocess 边界截断，证明实际传参，不执行模型。既有历史 benchmark 未另行启动。

## 尚未闭合：真实表单 ZIP 的目标内容合同

新增 PG 用例实际执行四角色 library file_id → prepare/generate → 未发布版本 → publish → content preflight/export ZIP；另一个独立目标 schema 中源四个 file_id 不存在，并将源文件 resolver 设为一旦调用即失败。目标正式安装仍返回 `general_skill_target_content_drift`。

递归比较 source/target 内容投影，差异精确为：

- `.version.authoring_bundle`
- `.version.output_object_types`
- `.version.output_schema.skill_meta`

目标版本文件已经按 ZIP bytes 落盘，目标清单 result_digest 等于源清单，目标 baseline 使用目标 version，metadata 不含源 file_id；但原 create/version owner 自动补出上述配置，整体内容合同不同，因此保留 fail-closed，不把落盘或 preflight 当成功安装。独立规范 payload 的原 bytes 导入和幂等重放成功，状态为 validation_required，未宣称目标资格或发布完成；它是另一条证据，不能代替真实表单包成功。

该问题属于原表单内容合同与目标创建 owner 的投影一致性，不是文件来源授权/bytes 丢失。计划 §5 限定本步只做来源字段/目标事实兼容，不重写内容 serializer 或 runtime；本轮没有把三个业务配置差异整体排除、放宽 drift gate 或修改创建规则。需内容 owner 对这三个生成字段逐项确认并做最小修复，才能重新声明这条迁移 READY。

## 隔离、冻结与清理

所有 PG 套件串行，启动前读 `pg_stat_activity`，计数 ≥45 则每分钟等一次；使用唯一 `binpr4_*_test` 数据库、临时 storage、私有 Redis及非 loopback/正式端口网络 guard。没有打开配置文件或打印凭据，也没有写正式本地库存。结束后先证连接为 0，再删除本轮精确测试库；不用 FORCE，不终止别人的连接。

最终定向与平台启动连接数均为 26，无需触发 ≥45 等待。平台子脚本验收退出 0；外层清理首次检查仍有测试库连接，按规则退出 1、未删除库。随后连接自然释放，只读复核为空后删除，未 FORCE 或终止会话。`all-database-cleanup.json` 汇总本轮隔离日志中的 16 个精确 `binpr4_*_test` 名，最终剩余 0、活动连接 0；各隔离 nonlocal-attempts 日志均为 0 bytes。该清理重试不改代码或测试结论，没有重复整套平台验收。

只删除本轮创建的 backend/.venv、frontend/node_modules、agent-runtime/node_modules 三条依赖 symlink，删除前逐一核其精确目标；主仓实际依赖目录未改。沙箱工作区临时目录为 0。14 个冻结文件 hash 再核一致，报告另计。最终 HEAD 与本地 origin/main 均仍为起始 SHA，index 为空；未 stage/commit/push、未更新远端引用，未重启服务、未发布正式技能。原 `.codex-out/` 保留。证据 `/tmp/binpr4-checks/final-cleanup.json`。

最初失败包括公共 fixture 的 `/var` 路径别名、旧 sandbox adapter 测试的 backend 缓存污染、过度重复的 ZIP 大文本、测试用户/请求编号复用；分别修测试路径/隔离顺序/fixture/唯一身份，不调生产门槛。真实表单漂移按上节记录为未闭合。没有把失败轮计为通过。

Now：交付本工作树文件实现、已执行证据和真实安装阻断。Later：内容 owner 窄修上述三个生成字段后的真实表单 ZIP 安装复验；部署到对应代码 SHA 后的浏览器/真实 AI 验收。Not needed：新增基础设施、DDL、ZIP 接口、历史补包、模型或证据门调整。
