# 二进制继承 BIN-PR2 实施报告

状态：**READY**。日期：2026-10-09。仅实施已批准计划的 BIN-PR2。

## 目标与根因

目标：专业 AI revise 的新版本完整继承精确基线目录；未显式变更的文件原 bytes 保留。正式 session/candidate/apply 生成独立未发布 version/package，完整源漂移阻断，提交失败清理，已提交响应丢失恢复同一版本。完成条件以离线 helper、隔离 PG/Redis 正式 apply 和两套全量脚本为准，不宣称真实模型、发布、沙箱或迁移闭环。

修复前在同一脱敏 fixture 上走正式 create_session → submit_candidate → apply_session：新包缺少 `images/d.png`，另外观察到 README 的 CRLF 被文本读取转换为 LF。根因是会话仅投影最多 32 个小 UTF-8 文本，再将候选文本当完整目录重建。原始失败日志：`/tmp/bin-pr2-repro.log`。

## 实施范围与接线

- `project_baseline_snapshot` 在既有精确版本/owner/profile 校验后冻结全目录；已发布且存在快照时核对精确 bundle manifest，损坏不回退；无快照的旧版本/草稿复用该 version 的 bundle 解析 owner，不查 latest、不生成快照。
- 宿主冻结状态独立保存在 Redis session，含来源身份、完整文件 digest 和 inode；只读公共摘要增量返回 path/size/hash/editable/source。模型只看到只读 path/editable 摘要，不接收宿主目录、inode、二进制 bytes 或写授权。
- PUT、agent put/delete 与 apply 共用路径/只读保护。省略基线文件按保留处理；模型删除任意基线文件要求用户直接确认，仍可撤销自身新增的未落版文本。禁止覆盖只读文件/控制文件、伪造宿主状态、二进制后缀文本、碰撞及改成 default 导致丢目录。没有冻结事实的旧专业修订会话要求重新建立。
- 第 1 期 PR2 的实际代码仍有 create/stage 两处重复打包。将它们合并为 `_deep_agent_package_uploads`，保留原入口签名；表单继续调用现有 `serialize_form_skill_md`，不改原文规则。专业入口使用安全 YAML frontmatter；有宿主基线时调用 BIN-PR1 compose，无基线文本调用兼容。
- 新包全量落盘回读后持久化 `authoring_meta.bundle_assets.result_files/result_digest`；落盘结束至提交前再核源。沿用既有 version/preflight/证据边界。BIN 会话 apply 增加 PG 事务锁，现有 Redis CAS/lease 继续管理会话。
- 幂等恢复只对冻结二进制 revise 先查 durable apply，再做未提交候选/源校验；其他 runtime 原校验顺序保留。未提交新包只清理本次 package；提交结果不确定时先核持久版本，保留已提交/无法判定的包，避免删掉 durable 版本文件。
- `import_local_skill_package` 的必要窄改动：原 importer 在复制失败时尚未将 package_id 返回给 authoring，会留下部分目录；在其唯一持久化调用处为本次新分配的 id 加异常清理。隔离复制失败用例证明原因及效果；未新增存储或另一个 importer。

不实施 BIN-PR3 的表单附件落包/显式操作 API/UI，亦不实施 BIN-PR4 的发布完整性门、详情、实际沙箱及内容导出接线。知识绑定和 runtime 工具资格不变；没有模型/预算/证据门配置变更、真实模型调用、业务库存写入、服务重启、SSH 或 commit/push。

## 验证证据

最终定向回归：145 项通过（其中新增 BIN-PR2 22 项：7 个 unit、15 个隔离 PG 用例），无失败、错误或跳过。日志 `/tmp/bin-pr2-final-focused.log`。fixture 证据另跑 1 项通过，`/tmp/bin-pr2-fixture-evidence.json`、`/tmp/bin-pr2-fixture.log`；其文件内容是签名小样，只证明原 bytes 承载，不证明 Office/PDF 内容可用性。

| 覆盖面 | 实际执行与判据 |
| --- | --- |
| 精确原始复现 | 一段正文改动后四个二进制和全部未改文件 bytes 相同；新 version/package 不同、未发布，旧目录不变 |
| 完整集合 | 超投影单文件、大文本、GB18030、BOM/CRLF、33+ 文本、省略候选；只含二进制辅助文件与仅 SKILL.md 均无占位脚本 |
| 版本身份 | V1≠latest V2；code_block_v1/tool_runtime_v1；已发布精确快照选择、损坏拒绝回退（测试源选择，不是 publish gate 验收） |
| 写边界 | candidate PUT、最终 apply、agent put/delete；readonly/control/binary/path collision/runtime change/host-state forgery；CAS 陈旧 revision 与 apply lease |
| 源漂移 | 精确基线缺失保留 base_version_conflict；二进制改 bytes、增/少文件、同 bytes 换 inode、权限消失、symlink、落盘后源变动；均不新增 version |
| 失败/恢复 | 复制、回读、事务提交失败；事务成功但响应丢失；PG commit 后 Redis 响应失败、源后续漂移；重放同精确 version，仅一份新包 |
| 既有回归 | general_authoring session/service、BIN-PR1 helpers、local importer 与 version-owned bundle；前述 145 项日志 |

错误码闭合前的平台验收通过：1996 项、零失败/错误/跳过；其后强化失败语义断言，权限/symlink 错误被旧 baseline catch 吞成 authoring_failed 的 2 个负例已复现（`/tmp/bin-pr2-drift-reason-repro.log`），窄修为传递 asset 原因码，并为精确基线冲突保留 base_version_conflict。错误码修复后的最终平台验收通过：1996 项，失败 0、错误 0、跳过 0，296.834s，退出码 0，日志 `/tmp/bin-pr2-acceptance-verified.log`；最终 test-all 退出码 0：后端执行 14316 项，失败 0、错误 0、默认跳过 114 项（804.410s）；HMAC proxy 3 项通过（0.11s）。日志 `/tmp/bin-pr2-test-all-verified.log`。跳过项是脚本原有 opt-in/真实沙箱或真实数据/已退役路径，不修改测试来消除跳过；新增 BIN-PR2 全部执行，平台验收仍为零跳过。第一轮平台验收：执行 1994、失败 1、错误 0、跳过 0，失败为缺少 agent-runtime 的 ajv 依赖；按授权软链主仓依赖后重跑。最终运行脚本：`scripts/acceptance/run_platform_acceptance.sh`（零跳过要求）和 `scripts/test-all.sh`，严格串行；每次启动前在 postgres 维护库读取 pg_stat_activity，≥60 每分钟等待，不将 too many clients 当代码失败。

隔离 DSN：`postgresql://postgres:postgres@127.0.0.1:5432/bin_pr2_20261009_test`。测试 bootstrap 先于 app imports，屏蔽真实 provider/非 loopback 网络，独立 storage/Redis/PG schema；只写 *_test。预检连接数依次为 25（原始复现）、32（首轮平台验收）、33（最终平台验收）、26（首轮 test-all）、26（错误码修复后平台验收）、27（最终 test-all）；清理完成：测试库活动连接为 0 后 DROP DATABASE 成功，pg_database 回查为 0；backend/.venv、frontend/node_modules、agent-runtime/node_modules 三个本轮软链已校验原目标并删除。最终两套访问日志中的 DB 名集合均只含 bin_pr2_20261009_test。

真实 AI、真实 preflight、发布流程、UI 用户操作、实际 `/skill`、内容导出/离线安装：未执行，本 PR 不以 mock preflight ready 声称这些通过。PG 测试对 route qualification/runtime readiness/preflight 使用显式 stub，正式候选验证、package importer、事务及文件回读使用真实 owner。

### 单次原始 fixture 精确身份与文件事实

隔离库 baseline version `8f7a451c-a745-40df-956b-09fbd2cd8181` / package `af10ef9a-d42a-45d3-9f3b-56c82aeb12da`；result version `5fd7e09d-cbde-4caa-b992-2013d375d18f` / package `8c59f65d-fb73-468c-9271-0d7d6dc0c192`，`is_published=0`。目录不同；测试库及临时 storage 用后删除，这些 ID 仅供日志/fixture 对照，不是正式库存资产。

| 路径 | before → after bytes | result SHA-256 | 未改 bytes 判据 |
| --- | --- | --- | --- |
| `README.md` | 7 → 7 | `5ba50b79629d98b8571eb0682e9590abcfb7f442f3bd3207dcad53117ccd4223` | 相同 |
| `SKILL.md` | 145 → 289 | `c33d676af390b2557f448b769933f436020089aced0f36bae9a4200ae8715acb` | 正文修订，宿主重建 |
| `images/d.png` | 15 → 15 | `bd54b02fae14b6b9ed73887ded339b8ef846fbcba0d4e5f9d95470ac23ade242` | 相同 |
| `references/c.pdf` | 16 → 16 | `7dfd2b80df499f12a5740d2f0ac27c27549ca76b03158339618d4f7d2b22d233` | 相同 |
| `references/gb.txt` | 4 → 4 | `9485702c85d23d7480e5b7d215e75d3a4cb0196265a5959c718288255553eb23` | 相同 |
| `references/large.txt` | 262145 → 262145 | `9408817bc040328d1c403ff97e94cea3dfd3a361b2fb7ecc7af75ff3a5157139` | 相同 |
| `templates/a.xlsx` | 8 → 8 | `6c49c0969538c17faafb76f1c5a5498972c93742141ba4ad5afe13d5e27aa5be` | 相同 |
| `templates/b.docx` | 8 → 8 | `8293e7f791dd6b5c34c45d6b887f0b892db8d3fe7368e81d12e819492a1a1a05` | 相同 |

result_digest：`e5e2e13578cffc668b83c2f917ea28effd4a4f06a6bf83b25f80cdae650367be`；prepared_asset_digest：`683c8701145bb67d857649be693065f482a80b7210c55f9f84d37c6fcaec6ce3`。逐文件 size/hash 与实际回读逐项相等；不是整个发布 snapshot 的 content_digest。

## 工作区、兼容性与文件清单

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-binfiles`；分支 `feat/authoring-binary-inheritance-pr2`；实现 HEAD `59f796acd18c25da53af20bd2f987a8a38e2b6cf`。初始 `.codex-out/` 保留，未暂存。开发期间 origin/main 推进至 `8b898cb6c1206995fd4f06fe2c3a29f33e28be39`，包含第 1 期 PR4 #825；实读增量没有改本次 package/session/schema owner，表单 serializer 仍复用同一签名。没有合并/rebase 这个后到增量；本报告的全量结果对应上述本地 HEAD 加本次工作树，不能冒充 PR4 新增测试已在此执行。

`offline_manifest.json` 只在末尾追加 BIN-PR2 新组。没有改 authoring_form_*、general_authoring.py API、前端、模型/预算/证据 owner。主仓依赖软链仅用于测试，完成后删除；主仓依赖本体不改。

下表是报告之外的交付文件（SHA-256 对应最终已测内容）：

| 文件 | SHA-256 |
| --- | --- |
| `backend/app/schemas/general_authoring.py` | `c918ccd42638c65b17f6bd33815e0d5c672585d56d82a59f62c6a6c01cc81619` |
| `backend/app/services/authoring_bundle_asset_service.py` | `02fd333de1822096f7346980b7c71135ed7617e8f96a4a0c69bd530d8eb5bef4` |
| `backend/app/services/general_authoring_agent_service.py` | `c8bc236e735aadb5768b5f5af0dbec0f6b3d096b37580561f033cf4883eaa1b6` |
| `backend/app/services/general_authoring_draft_store.py` | `f0ea3bee0cf038ad1fea346d63bfa66ab13bbee101b98c4d9bd7e8a4beeba4f3` |
| `backend/app/services/general_authoring_service.py` | `af988ce40de5962356fac967b279cf43aa2cfa17ce59360cad5a6579103fb897` |
| `backend/app/services/general_authoring_session_service.py` | `0048d462fa5897107718fb2d73b867df3edd0c19de764c52b79faaf91461744f` |
| `backend/app/services/local_skill_package_service.py` | `9596360a3c4c6b55c8b2e28fbead2029f75338595611e61d72bc3618989a2e5f` |
| `backend/tests/unit/test_general_authoring_session.py` | `67c96b9a9943c508425d1320310e02576d2f0ca13eb6147d50f37eaeee617854` |
| `scripts/acceptance/offline_manifest.json` | `b65e2950d05320671412b86c30765263c04a63ac85e6dce11b1907fc995b3cdd` |
| `backend/tests/unit/test_authoring_binary_inheritance.py` | `e31309d9180b5951df9e967f33604d8fdbc25bea9488f6a5c58f54a53aca04c1` |
| `backend/tests/unit/test_authoring_binary_inheritance_pg.py` | `8ac0d354dc7d9774d600db4c1befd2e80d4f1131aa09c4c561754f6dfcbd7738` |

## Now / Later / Not needed

Now：精确基线完整继承、宿主 state、文本写边界、正式 apply 与失败/幂等恢复，完成后停止。

Later：仅按原计划 BIN-PR3/PR4 推进上传/显式文件操作、发布/详情/挂载/内容导出；不在本 PR 偷接。

Not needed：新存储/队列/服务、DDL、历史回填、真实模型、沙箱恢复和大规模评测。回退若恢复旧文本重建链，必须阻断含不可投影文件的 AI revise；不得以撤摘要字段恢复丢文件路径。已提交的新完整包不删除。
