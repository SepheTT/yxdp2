# 二进制继承 BIN-PR1 实施报告

状态：**READY（仅 BIN-PR1 helper 与其验证，不代表正式 apply 或后续全链已接通）**。日期：2026-10-09。

## 范围与基线

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-binfiles`。
- 分支：`feat/authoring-binary-inheritance-pr1`。
- 开始时 HEAD 与本地 origin/main 均为 `29dbc151065acbb574df546f96f5da8d3406505d`，已含 #814 和内容发布 PR1–2；没有 fetch、切分支或 Git 写操作。
- 长测试期间共享 origin/main 被外部推进，收尾只读观察到 #815/#816。当前分支 HEAD 未变；已核新 main 未改动本 helper 复用的 serializer、package、checksum、snapshot、scanner owner，但验收 manifest 增加了并行 PR 的末尾组。结果针对本分支 HEAD，不冒充同步新 main 后的全量验收；后续同步时必须保留对方组并将本 PR1 组放到末尾。本轮未擅自 rebase 或纳入其 UI/分析接线。
- 已读 AGENTS.md Decision and Execution Standard、最高优先级指南、架构规范、Skill 创建协议与能力来源索引。实施授权来自本轮用户对已批准计划 PR1 的明确指令，无需重复确认。
- 唯一完成条件：完整目录冻结与文本差量合并 helper 保留未改文件原 bytes，安全/漂移/配额/控制文件负例拒绝，PR1 测试及指定两套脚本通过。正式 session/apply/publish 接线不在本 PR。

原始因果链仍在现有代码中：`general_authoring_session_service._read_bundle_files` 只投影小文本，`general_authoring_service._stage_deep_agent_package` 只将正文和文本候选转为上传条目，因此不能用候选集合定义完整包。PR1 新建无产品调用的宿主合并 owner；本轮不改变现有产品行为。

## 交付

| 文件 | 改动 |
| --- | --- |
| `backend/app/services/authoring_bundle_asset_service.py` | service-only dataclass 合同，以及 enumerate/freeze/validate_operations/compose/readback |
| `backend/tests/unit/test_authoring_bundle_assets.py` | 22 项定向测试，临时目录与合成 bytes fixture |
| `scripts/acceptance/offline_manifest.json` | 仅在末尾追加 PR1 组，原组和顺序不变 |
| 本报告 | 范围、接口、测试与清理证据 |

helper 具有以下边界：

- 精确 `skill_id/version_id/source_kind`、稳定完整清单 digest、逐文件 raw SHA-256/size、私有 root/inode 身份；公共 summary 不含物理路径/inode。snapshot 来源必须提供现有 `bundle_files` 的 `path/size/sha256` 并与实际目录完全匹配，不以整个快照 content_digest 代替文件核对。
- 文本仅开放已知文本后缀、strict UTF-8、无 NUL/二进制特征的小文件；稳定顺序下同时限制 32 份、每份 262144 bytes、总 1048576 bytes。未投影、候选省略和未变内容全部保留原 bytes，包括 BOM/CRLF、GB18030、大文本及第 33 份以后文件。
- 完整包沿用 256 文件、单文件 10 MiB、总 50 MiB。枚举/stat/实际读取/最终合并分别检查，不截断、不自动重命名。拒绝路径逃逸、隐藏/cache/secret、大小写/NFC 等价与文件/目录前缀冲突、软链接和特殊文件。
- 四角色上传落点复用 #814 的 `authoring_form_assembler.safe_asset_path`。`file_id` 是 provenance；调用方必须先完成真实文件 ACL/active 检查，helper 不把一个 ID 当成授权，也不访问文件库或 DB。
- 宿主 add/replace/delete 操作核 ID、actor、revision、精确 target_ref 和旧 hash；delete 必须 confirmed。模型文本不能覆盖控制文件/只读资产/用户删除目标，也不能创建二进制或未知格式文件。没有新增模型 schema/tool/API。
- `SKILL.md` 接收调用方 serializer 的 bytes。测试复用现有 `serialize_form_skill_md`；现场该 serializer 实际由 create/stage 的 `form_source` 分支调用，非表单路径仍有旧实现，本 PR 没有另造或重写它。
- `skill.pkg.json` 保留原 bytes，并校验 runtime/合同声明与调用方事实一致；缺少合同事实、未知 schema、临床/workflow/compiled/signed 形态明确拒绝。checksum 仅接受现有 `portable-package-checksums/v1` 的已知结构，复用其 canonical 校验/重算 owner；旧 checksum 错误先阻断，没有则不新增，无变化则保留原 checksum bytes。逐文件 raw hash 与 checksum canonical hash 分开。
- 合并前后复核所有基线/上传 bytes、集合与 inode，读回核对完整结果集合。`result_digest` 只覆盖最终文件事实，`prepared_asset_digest` 另绑定基线与操作语义；actor/请求 ID 保留在操作审计，不混入内容 hash。

## 验证

在实现前运行新测试模块，因 helper 尚不存在而得到 ImportError（1 error）；这是新增接口的失败记录，不冒充正式 apply 丢文件的 PG 复现。

定向 22 项测试已全部通过，零失败、零错误、零跳过。正文/guide 改一段文字的测试将合并结果转为现有 `LocalPackageUpload` 并经 `_collect_uploaded_files` 后写入独立临时目录：xlsx/docx/pdf/png 每个路径的 size、SHA-256、bytes 不变，旧目录不变，副本非同一 inode；覆盖 `tool_runtime_v1` 与 `code_block_v1`。这是模拟 AI 文本候选变化的 deterministic helper contract test，没有调用 AI 或正式 session/apply。

其余覆盖：无辅助文本、BOM/CRLF、GB18030、NUL、未知/伪装二进制、大文本、35 份文本、中文 UTF-8 配额、完整包精确边界及 +1、stat 大小误报、源修改/增减/缺失/权限/inode/读取后漂移、四角色落点、同名与等价名冲突、操作旧 hash/revision/确认、控制文件保护、checksum 新增/删除/不变/旧错/签名、manifest 冲突和不支持格式、snapshot 清单不完整、回读漏/多/改文件、摘要及 digest 语义。

| 检查 | 结果 |
| --- | --- |
| PR1 定向单测 | 22 passed；0 failed/errors/skipped |
| `scripts/acceptance/run_platform_acceptance.sh` | 最终 source 修正后 1809 passed；0 failed/errors/skipped；exit 0；491.780s |
| `scripts/test-all.sh` | 两轮 exit 0；最近一轮 backend 执行 14132，0 failed/errors，114 既有跳过；1635.271s；HMAC proxy 3 passed |
| `git diff --check` | 通过 |

第一轮平台验收：1803 项、1 failure、0 error、0 skipped；唯一失败是 Node contract test 缺少 `agent-runtime/node_modules/ajv`。复用主仓依赖软链后该 Node 定向测试 3/3 通过；没有修改该测试、安装依赖或启动服务。最终脚本结果以表格为准。

收尾发现 `source/` 目录名被过度判为 compiled 格式。新增 `source/not-projected.bin` 先复现 1 error，再仅从不支持目录判断中移除 `source`，保留 compiled/workflow/未知 manifest 阻断；22 项定向测试重新全过。此差异没有生产调用方，也不影响其余 backend/proxy 代码。完整 test-all 的模块载入先于这一最后修正，最终 helper 以其全部 22 项测试及再次完整平台验收复核，不能把上述 test-all 描述为单次冻结最终 SHA 的执行镜像。

最终代码日志：`/tmp/authoring-binary-pr1-unit.log`、`/tmp/authoring-binary-pr1-source-acceptance.log`；完整脚本日志：`/tmp/authoring-binary-pr1-all-final.log`，首轮通过记录为 `/tmp/authoring-binary-pr1-all.log`。最终隔离连接日志分别为 `/tmp/authoring-binary-pr1-source-isolation/database-connections.log` 和 `/tmp/authoring-binary-pr1-all-final-isolation/database-connections.log`。

## 隔离、清理及未覆盖范围

使用显式 DSN（均含 `postgres:postgres@127.0.0.1:5432`）：`authoring_binary_pr1_20261009_test`、`authoring_binary_pr1_all_20261009_test`、`authoring_binary_pr1_final_20261009_test`、`authoring_binary_pr1_ready_20261009_test`、`authoring_binary_pr1_source_20261009_test`。helper 自身不需要 DB；完整测试脚本沿用既有 bootstrap 的独立 PG、临时 storage 和随机端口 Redis 隔离。没有写 `pharmacy_review`，没有重启主服务、真实模型调用、SSH、commit/push，未改模型/预算/证据门。

5 个测试库均已删除，并用 `pg_database` 核对全部不存在；本轮创建的 backend `.venv`、frontend/agent-runtime `node_modules` 三处软链均已删除，原依赖目录保留。清理时仅允许零活跃连接的精确测试库，没有 FORCE/终止连接。证据：`/tmp/authoring-binary-pr1-cleanup.log`。最终两套脚本的连接日志各只含指定测试库，外网尝试日志均为 0 bytes。初始 untracked `.codex-out/` 与输入计划保持不动；HEAD/index 未改变。

Now 已限于 PR1 helper 与回归；Later 为计划 PR2–4 的正式 apply、文件 ACL/表单接线、发布/详情/沙箱/导出闭环。PG apply、浏览器、真实 AI、publish、实际 `/skill`、内容导出端到端均未执行，也不属于本 PR1 的 READY 含义。无生产入口，回退只需撤本轮 helper/测试/manifest 增量，无数据迁移或运行态恢复。

## 冻结文件 hash

| 文件 | SHA-256 |
| --- | --- |
| helper | `1f5700c637e5bbd16986f1349a99d74c92f09cf9515137ca0d7d6dee4940f7f5` |
| 测试 | `e586e98539a856723e3d47bab8ab8234a52929ad0d807f83c428004155ecf5e8` |
| manifest | `e279127f274c446373d2e3177342e6bcd0941d8e43332d3bdf815b13b51b40b9` |
