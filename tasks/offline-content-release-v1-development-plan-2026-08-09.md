# yxdp2 离线内容发布与院内部署 V1 开发计划（修订 v3）

> 状态：**V1 已实现并完成隔离功能验收；未提交、未推送**
> 计划基线：`main` / `66c1c3e58182209582072f8a0cbf0e6c3df0e7c5`
> 日期：2026-08-09
> 本次修订：关闭 closure review 新发现的恢复 ownership 与回滚后 base-chain 死锁，并补齐 KB identity 和 Workflow V2 proof 前提。

## 1. 冻结目标、用户流程与完成条件

### 1.1 唯一目标

把测试平台上**人工明确批准的正式 Skill、Workflow 和真实运行依赖**打成一个可校验、完整自包含的内容发布包，通过移动介质带入无外网院内 yxdp2；院内完成上传、检查、安装与索引、真实验证和正式启用。以后仍使用同一完整快照协议扩充或替换正式内容，不复制测试数据库，也不破坏院内业务数据和自建内容。

### 1.2 测试平台实际操作

1. 首次发布直接选择顶层正式资产；后续发布先导入医院最新 target-state receipt（正常启用后的 `activated`，或恢复后的 `restored`）。
2. 查看系统自动补齐的依赖闭包和 unsupported/blocker。
3. 确认 exact Version、目标构建、资产明细和移除项。
4. 执行预检查，下载：
   - `yxdp2-content-release-<release>.zip`
   - `yxdp2-content-release-<release>.zip.sha256`

### 1.3 院内实际操作

页面保持已经确认的五步：

1. 上传发布包。
2. 自动检查；增量部署同时确认维护窗口和可恢复备份。
3. 安装到暂存区并重新建立索引。
4. 配置本地连接并完成目标端测试。
5. 正式启用，等待 post-activation smoke，下载 activated receipt。

首次基线只支持**新安装或已完成内容清空的目标环境**。如果已有院内业务数据但旧内容可废弃，先由现有医院运维流程完成完整备份和内容基线初始化；V1 内容 importer 不通过表级 truncate 猜测哪些旧数据可删除。

如果启用后进入 degraded，页面只生成恢复交接文件和操作指引；实际 `restore.sh` 始终由院内宿主机运维执行。恢复完成、服务重启后，管理员在同一内容发布页面上传恢复证据，完成目标状态对账并下载 `restored receipt`，再带回测试平台。

### 1.4 V1 完成条件

V1 只有同时满足以下条件才算完成：

1. 每一版 ZIP 都携带该版完整 desired-state payload；不依赖旧 ZIP、Git、外网、人工 SQL 或手工复制 manifest。
2. 所有 required 文件和资产通过 hash、平台兼容、依赖闭包及安全检查。
3. Baseline clean-room 部署在完全断网、exact build 的 fresh 目标上通过。
4. Increment 部署必须基于目标最新已验证的 target-state receipt；正常链使用 activated receipt，恢复后只允许通过受审计 restored receipt 把 base 重新锚定到真实恢复状态；源端和目标端都拒绝 stale、分叉或乱序 base。
5. required KB 在目标端重新构建并通过状态门禁和确定性 retrieval probe。
6. Workflow 在目标端重新映射、重新 freeze；V2 必须产生本地 full `studio_eval` proof，并继续走正常 publish gate。
7. 增量移除只作用于可证明由内容发布管理、且不存在保留引用的对象；医院自建对象与共享依赖不会被误停用。
8. 激活、post-activation smoke、receipt 和 `restore_required` 拥有明确持久状态；实际恢复由宿主机运维拥有，恢复后的服务通过上传证据、live-state 对账和 smoke 生成 restored receipt，不虚构跨数据库恢复仍可持续写入的服务端状态。
9. 用户、病例、review/general runs、凭证、站点配置和 managed connection 在增量前后保持不变。
10. Baseline、Increment、Negative/Crash、Restore 四组断网演练全部通过并形成机器可读证据；Restore 必须证明恢复后的 re-anchor 可以继续发布下一版。

## 2. 已确认边界

- 所有历史测试内容和医院旧内容均不作为兼容对象。
- V1 内容包只允许部署到 manifest 声明的 exact yxdp2 build/schema capability；不做跨版本转换。
- 应用离线交付与内容发布分责：应用不匹配时先升级应用，再部署内容。
- V1 使用维护窗口，不承诺 PostgreSQL、文件系统、Redis/Qdrant 的全局原子事务。
- V1 不搬运 chunks、FTS rows、embeddings 或 Qdrant vectors；知识在目标端重建。
- 不打包用户、病例、运行记录、secret、API key、连接 URL 或医院站点配置。
- 不以“平台存在某 family”为理由全部实现；V1 支持范围由 Phase -1 的首个真实发布清单和支持矩阵冻结。

## 3. 当前 main 的已核实事实与待验证前提

| 事实 | 现场 owner | 计划影响 |
|---|---|---|
| 当前导出已要求 exact `skill_id + skill_version_id`，并带 Skill 绑定 KB、data table、checksums | `skill_asset_export_service.py:143-190,300-378,402-556` | 复用低层序列化/hash 能力 |
| portable exporter 当前只接受 `clinical_method_bundle` | `portable_method_package_contract.py:789-806` | 其他 family 必须先进入支持矩阵，未知 family fail closed |
| 当前 API 使用服务器 manifest path，不支持浏览器上传 ZIP | `api/v1/skill_assets.py:43-46,119-164` | 需要新增流式上传/下载协议 |
| 当前 staged import 会提前禁用旧 Skill 级 binding/table | `skill_asset_import_service.py:475-502,1320-1345` | 新 content-deployment 路径必须隔离，不能改变 legacy importer 语义 |
| 当前 activation 对 KB 未 ready 只给 warning，且 commit 后才 enqueue | `skill_asset_import_service.py:988-995,1347-1379` | 新路径改为先索引、probe，再允许 activation |
| 当前直接 import activation 禁止 Workflow V2 | `skill_asset_import_service.py:947-956` | 保留；内容包不能冒充目标测试证据 |
| V2 validator 支持 dependency resolver 注入，publish 会重新 freeze 并检查真实 proof | `general_workflow_v2_service.py:1372-1410`、`skill_service.py:3325-3354` | 仅证明存在扩展点，不证明 staged proof 方案成立；Phase -1 必须 PoC |
| 医院离线交付已有应用 manifest、校验、backup/restore、install/import/verify receipts | `scripts/prepare_hospital_offline_delivery.sh`、`scripts/validate_offline_delivery_dir.sh`、`scripts/hospital-offline-import-seed.sh` | 内容包接入现有交付与恢复体系，不复制外层部署系统 |
| 当前 `restore.sh` 会停止 compose 并重建数据库，backend 容器也未挂载宿主机 backups 目录 | `scripts/restore.sh:239,386`、`docker-compose.prod.yml:254,269-272` | restore 不能由将被停止/替换的服务端任务拥有；V1 改为宿主机执行、文件交接和重启后对账 |

当前资产数量、状态及 family 分布会漂移，不能直接成为实现输入。Phase -1 必须生成带时间、环境、查询口径和 exact Version 的只读 inventory artifact。

## 4. Phase -1：先验证关键前提，再冻结 V1

Phase -1 是只读取证和隔离 PoC，不修改生产数据。它是后续编码的硬前置，不得与 Phase 0–7 混在一起。

### 4.1 输出物

1. `content-release-v1-pilot-inventory.json`
   - 首个真实 release 的顶层 Skill/Workflow exact Version。
   - 自动闭包的 KB、Rule、Table、external requirement。
   - runtime/pack/workflow family 分布。
2. `content-release-v1-support-matrix.md`
   - `family × serializer × importer × runtime resolver × evidence validator × audit provenance × positive/negative test`。
   - 任一格未证明即标为 unsupported，导出 fail closed。
3. `content-release-v1-v2-poc.md`
   - staged child 只在指定 deployment 的 `studio_eval` 可执行。
   - production 仍拒绝未 active child。
   - 导入后的 child/parent owner 必须显式映射到获准执行目标端测试和发布的操作者；禁止依赖空 owner、源端用户 ID 或静默 `default` owner。
   - test freeze 与 publish freeze 解析到同一 exact child identity/hash 和同一 `resolved_model_snapshot`；记录实际模型路由 identity，而不是只比较 definition。
   - child 激活后 proof 仍能通过正常 publish gate。
   - `publish_version` 能否安全参加调用方事务。
4. `content-release-v1-persistence-poc.md`
   - 验证 header + normalized item/lineage 表能否闭合并发、ownership、引用和恢复不变量，并证明 restored receipt/re-anchor 无需额外通用状态平台。
5. `content-release-v1-acceptance-profile.json`
   - pilot 包大小、最大解包空间、备份大小、索引耗时、维护窗口、RPO/RTO、worker 并发、超时和告警阈值。
6. `content-release-v1-threat-model.md`
   - 移动介质 chain-of-custody。
   - 可执行/解释性 bundle 风险。
   - 若医院要求密码学发布者身份，数字签名自动进入 Now；否则记录人工双端 SHA 核对的接受人和边界。
7. Skill Creation Protocol 要求的实时能力/库存/接线结果和 unsupported gap。

### 4.2 Phase -1 退出条件

- 用户确认首个真实 release 和支持矩阵。
- Workflow V2 PoC 全部通过；否则 V2 移出 V1 或重新申请设计范围。
- 备份/恢复在验证环境实演成功；证明 host-owned handoff、恢复证据上传、live-state 对账、restored receipt 和源端 re-anchor 全链，并给出数值化维护窗口与 RTO。
- 两张最小持久化表的必要性与字段得到确认。
- threat model 被明确接受；不能默认 SHA 等于发布者身份认证。

## 5. 发布包与增量基线协议

### 5.1 每个 release 都是完整 payload

```text
yxdp2-content-release-2026.08.09.1.zip
yxdp2-content-release-2026.08.09.1.zip.sha256
```

每个 ZIP 必须包含 manifest 中全部 required/optional item 的 payload。目标端可以根据 item hash 跳过重复 materialization，但源端不能省略 unchanged 文件。不存在基包缓存、delta 链或“先装旧包再装新包”的要求。

### 5.2 目录合同

```text
release-manifest.json
checksums.json
requirements/
  target-platform.json
  external-connections.json
assets/
  skills/<asset_key>/<version>/...
  workflows/<asset_key>/<version>/definition.json
  knowledge/uploaded/<asset_key>/source/<original_file>
  knowledge/uploaded/<asset_key>/metadata.json
  knowledge/distilled/<asset_key>/portable-knowledge.md
  knowledge/distilled/<asset_key>/provenance.json
  rules/<asset_key>/<version>/collection.json
  rules/<asset_key>/<version>/rules.json
  data-tables/<asset_key>/data.csv
  data-tables/<asset_key>/metadata.json
```

包内没有安装脚本。目标 yxdp2 负责校验、解包、materialize、测试和发布。

### 5.3 根 manifest

- `schema_version = yxdp2_content_release/v1`
- `release_id/name/version`
- `created_at/by`
- `source_git_commit/source_build_id`
- `required_target_build_id/required_schema_fingerprint/required_features`
- `target_environment_key`
- `based_on_release_id/based_on_desired_state_hash`（首次为 null）
- `items[]`：`asset_type/key/version/required/content_hash/payload_path/dependencies/consumers`
- `external_requirements[]`：逻辑 operation、contract hash、effect；无 ID、URL、账号和 secret
- `desired_state_hash`

archive SHA 位于 ZIP 外部，避免循环 hash；ZIP 内 checksums 覆盖除自身外的所有文件，并由 root manifest 固定文件集合。

### 5.4 target-state receipt 回传链

正常启用链：

1. 目标激活事务写入 header 上唯一 current 指针（`current_release_id/current_desired_state_hash`）和不可变 activation snapshot。
2. post-activation smoke 完成后生成 `receipt_kind=activated` 的 receipt；文件只是数据库事实的可再生投影。
3. 操作者用移动介质把 receipt 带回测试平台。

恢复后的受审计 re-anchor 链：

1. restore 前，目标从 degraded deployment 生成不可变 handoff，至少固定 `target_environment_key/from_receipt_id/from_release_id/from_desired_state_hash/to_backup_id` 和文件 hash；服务端状态止于 `restore_required`。
2. 宿主机运维在平台进程之外校验 backup 并执行 `restore.sh`；脚本输出 machine-readable restore result。backend 不假设可直接读取未挂载的宿主机 backups 目录。
3. 服务重启后，管理员显式上传 handoff、backup receipt/manifest 和 restore result。目标端对账恢复后数据库里的唯一 current release/hash、target environment、managed refs 和证据 hash，再执行原版本 smoke。
4. 全部通过后，目标生成 `receipt_kind=restored` 的 receipt，携带 `from_receipt_id`、恢复后的 `release_id/desired_state_hash`、backup/handoff/restore-result hash 和验证结果。
5. 源端只在 `from_receipt_id` 等于该医院当前最新已接受 receipt，且恢复后的 release/hash 属于同一医院历史已验证 export/activation 时，记录不可变审计事件并把下一 release base 重置为恢复后的真实 hash。它不是任意 rebaseline。

统一规则：

1. 源端“导入院内回执”接口接受 `activated` 或 `restored`，并验证 target environment key、receipt chain 和源端历史 export；uploaded/staged/degraded receipt 一律拒绝。
2. 下一 release 只能基于该医院最新已验证 target-state receipt 创建。
3. 目标 preflight 要求 `based_on_desired_state_hash == current_desired_state_hash`；不匹配时报 `deployment_base_mismatch`，禁止继续。
4. restored receipt 被接受后，先前较新的 activated receipt 不得再次把 base 前移；任何 `from_receipt_id` 不匹配均按 stale/fork 拒绝。

V1 不支持分叉、跳过 base、跨医院复用 receipt 或在已有目标上强制 rebaseline。除上述经过恢复证据和前后 receipt 约束的 re-anchor 外，需要重建基线时只能走新的 fresh baseline 流程。

## 6. 资产身份、ownership 与共享引用

### 6.1 稳定 asset key

| 类型 | V1 key | 更新/重命名语义 |
|---|---|---|
| Skill/Workflow | `skill:<skill_code>` | display name 可变；`skill_code` 变化视为 remove + add |
| uploaded KB | 首次正式发布固定的 `kb:<doc_id>` | reparse/version update 沿用 key；替换为新文档时必须显式选择“替换该 key” |
| distilled KB | `distilled:<document_id>` | current version/hash 更新，key 不变 |
| Rule Collection | `rule_collection:<collection_id>` | collection version/hash 更新，key 不变 |
| data table | `data_table:<skill_code>:<table_id>` | schema/content 更新，key 不变 |

所有 key 使用 NFC Unicode、大小写敏感、UTF-8 canonical JSON。manifest schema 固定规范化算法；不得由标题自动猜 key。

### 6.2 最小持久化模型

继续使用 `skill_asset_exports` 和 `skill_asset_imports` 作为 release/deployment header，但不把全部逐项状态压入一个 JSON。`skill_asset_imports` 增加 `target_environment_key/base_desired_state_hash/desired_state_hash/is_current/row_version`；同一 target 只允许一个 `is_current=true` 的 activated header，fresh baseline 则要求不存在 current header。

新增两张窄表：

1. `content_deployment_items`
   - `import_id, asset_type, asset_key, content_hash, required`
   - `status, target_refs_json, error_code/detail`
   - `job_generation, job_id, lease_until, attempt_count`
   - `proof_refs_json, row_version, created_at, updated_at`
   - unique `(import_id, asset_type, asset_key)`
2. `content_managed_assets`
   - `target_environment_key, asset_type, asset_key`
   - `current_content_hash, target_refs_json`
   - `managed_release_id/hash, last_import_id`
   - `lifecycle_state, row_version, created_at, updated_at`
   - unique `(target_environment_key, asset_type, asset_key)`

header `result_json` 只保存 summary 和可再生 receipt snapshot，不承担逐项并发约束。若 Phase -1 证明更少字段即可满足不变量，可以删字段；不得以“不新增表”为目标牺牲 ownership 和恢复正确性。

### 6.3 collision 与共享引用规则

- fresh baseline：目标不得存在同 key 的 unmanaged 对象；冲突 fail closed。
- increment：只复用 `content_managed_assets` 已登记且 hash/target refs 未漂移的对象。
- desired-state DAG 明确每个依赖的 consumers；仍被本次 desired-state 引用的共享依赖不能移除。
- 移除前必须扫描当前 live inbound references，包括 Skill binding、Workflow definition、Rule source 和 table binding。
- 存在 unmanaged inbound reference 时返回 `managed_asset_in_use_by_unmanaged_consumer`，不自动停用。
- 移除只 archive/disable，不物理删除；安全 GC 属于 Later。
- 院内直接修改 managed object 会产生 drift；下次 preflight 阻塞，管理员不能静默覆盖。

KB 文档为了完成目标端 probe 可能已经 searchable，但在 Step 3 仍不绑定/分发到 production Skill。维护窗口从 Step 3 开始前即阻断生产请求；Phase -1 还必须验证默认全库检索不会绕过 staged scope。若当前检索模型无法可靠隔离，维护窗口不得缩短，且页面不能声称安装期间线上内容仍可安全使用。

## 7. 资产闭包与运行安全

### 7.1 V1 family 范围

V1 只实现 Phase -1 pilot inventory 实际需要且支持矩阵全部通过的 family。其他当前平台 family 显示为 `unsupported_asset_family`，不做半迁移。

每个被支持 family 必须明确：

- canonical serializer/importer。
- bundle/file allowlist 与脚本政策。
- target runtime resolver。
- evidence validator 和失败语义。
- audit/provenance 字段。
- 正向 smoke 和证据缺失负测。

### 7.2 依赖闭包

- Workflow → exact child Skill、KB document/collection、external operation。
- Skill → KB binding、required Rule Collection、enabled data table、bundle snapshot。
- Rule → published Rule 和实际 source。
- distilled knowledge → current published version、确定性 portable projection 和 provenance。

自动包含的 required 依赖不可取消；optional 必须由 manifest 显式声明，不能把 required 失败降为 warning。

### 7.3 系统形成的知识

- uploaded KB 携带原始 source file，目标重新解析/索引。
- distilled KB 仅接受 lifecycle 为 current/published、projection searchable 的版本。
- 源端确定性生成 `portable-knowledge.md + provenance.json`，目标把它作为新来源重新索引。
- 不复制 retrieval chunks，不迁移 draft/in-review/stale Knowledge Item。
- 若医院需要继续蒸馏编辑，完整 authoring project migration 属于 Later。

### 7.4 KB 门禁

`index_status=success && is_searchable=true` 只是必要条件，还必须：

- parse/index job 带 deployment/item/generation anchor。
- 旧 generation 晚到时不得覆盖新结果。
- required parser/OCR/embedding/reranker/model 在 Step 2 做离线 readiness 检查。
- 每个 required KB 运行 manifest 固定的 deterministic retrieval probe，验证预期文档/证据 anchor 可命中。
- 任一 required probe 失败则停在 Step 3。

### 7.5 外部连接

内容包只声明 operation requirement，不携带连接实例或 secret。目标映射必须校验：

- connection/operation 类型与 contract hash。
- effect（read/write）与最小权限。
- readiness/handshake。
- write operation 的 test mode 和现有 write coverage gate。
- config revision；映射变化使已有 validation proof 失效并退回 Step 4。

## 8. Workflow V2 迁移边界

Workflow V2 不是禁止迁移；禁止的是直接使用源端 proof 激活。Phase -1 PoC 通过后，正式路径才进入 V1：

1. 导出 editable definition 和业务 asset key，不信任源 frozen UUID。
2. 目标导入 child、KB、Rule、Table，生成 source key → target UUID mapping。
3. deployment-scoped resolver 仅对本 deployment 的 staged assets 重新 freeze。
4. 导入时显式建立 target owner mapping；TestRunner 由该获准 owner 运行 saved target Version 的 full `studio_eval`，host 写入 proof，并记录实际 `resolved_model_snapshot`。
5. staged child 的非 active 运行权限必须同时满足：`studio_eval + exact deployment + exact staged version`；production 和普通调用仍拒绝。
6. activation 事务按 child → parent 顺序切换依赖，再调用正常 `publish_version`；正常 resolver 重算出的 child identity/hash、owner scope 和 `resolved_model_snapshot` 必须与 Step 4 proof 一致。
7. direct package activation 的 V2 拒绝逻辑继续保留。

若上述任一条件在 PoC 中不成立，V2 不得带着“以后再补”进入 V1。

## 9. 服务端状态机、任务 ownership 与崩溃恢复

### 9.1 五步 UI 与持久状态

| UI 步骤 | 状态 | 唯一主动作 |
|---|---|---|
| 1 上传 | `uploaded` | 上传发布包 |
| 2 自动检查 | `preflight_queued/running/failed/passed` | 开始检查 / 修复后重试 |
| 3 安装与建索引 | `install_queued/installing/indexing/install_failed/staged` | 安装到暂存区 / 重试 |
| 4 院内验证 | `validation_required/validating/validation_failed/ready_to_activate` | 配置连接或开始测试 |
| 5 正式启用 | `activating/activated_pending_smoke/activated/activated_degraded` | 正式启用；degraded 时只允许恢复或查看证据 |

`restore_required` 作为 Step 5 的错误处理状态，不增加第六个顶部步骤。`restoring/restored/restore_failed` 不作为 backend deployment 状态：实际 restore 会停止服务并替换数据库，这些事实由宿主机 restore result 和重启后的恢复对账证明。

### 9.2 转换合同

| 动作 | 合法起点 | 原子持久化结果 | 异常/重试 |
|---|---|---|---|
| upload | none | header + archive SHA + `uploaded` | 同 idempotency key 返回原 deployment |
| preflight | uploaded/preflight_failed | generation+1、job id、queued | fatal 不可重试；remediation 后生成新 generation |
| install | preflight_passed/install_failed | item rows locked、job lease、install_queued | late job 发现 generation 不同即丢弃 |
| reconcile index | installing/indexing | 更新对应 item anchor/status | worker lease 超时可由同 generation 接管 |
| validate | staged/validation_failed | proof job/run refs | dependency drift 清除旧 proof |
| activate | ready_to_activate | DB live pointers + activation snapshot + pending_smoke | action idempotent；提交后不得再次 activate |
| post smoke | activated_pending_smoke | activated 或 activated_degraded | crash 后 worker 从 snapshot 继续 |
| prepare restore handoff | activated_degraded/restore_required | `restore_required` + immutable handoff + verified backup id | 只生成交接文件；不创建 ARQ restore job，不执行宿主机命令 |

详细 schema 必须在 Phase 0 形成一份可执行 transition table，覆盖：合法状态、前置条件、job owner/lease、超时、取消、generation、可重试错误、回退状态、终态和每个 crash window。

restore 完成后不尝试续写已回滚掉的 failed deployment。服务重启后，以恢复数据库中的唯一 current header 为事实源；环境级 recovery reconciliation 接收上传证据、验证 live state、运行 smoke 并生成 restored receipt。恢复失败留在宿主机操作证据中，不能由已停止的 backend 伪造 `restore_failed` 状态。

### 9.3 异步 owner

- 内容编排任务复用现有 ARQ 基础设施，不新增 daemon。
- orchestration job 由现有通用 worker 承担；KB ingest 继续由现有 `kb-worker` 承担。
- Phase -1 必须验证具体 queue/function owner 和重启语义，未经验证不能写入确定实现。
- `GET /content-deployments/{id}` 只读，不推进状态。
- worker 每次写入前校验 `job_generation + lease + row_version`；旧任务晚到不能覆盖新状态。

依赖漂移允许服务端退回正确前序状态：KB anchor 漂移退回 Step 3；connection/proof 漂移退回 Step 4。不能机械坚持“只重试当前页面步骤”。

## 10. 激活、smoke、receipt 与恢复

### 10.1 激活前

- 进入维护窗口并阻断新的业务写入。
- 验证 backup receipt、组件清单、hash、freshness 和目标环境。
- 所有 required functional smoke 在 staged/test path 先完成。
- 再检查 package/base hash、managed lineage、KB anchors、connection revisions、proof hashes。

### 10.2 durable commit point

一个 PostgreSQL 事务内：

1. 锁定 deployment、managed asset 和受影响 Skill。
2. 写入完整 `activation_snapshot`：切换前后 target refs、enabled/published 状态、proof 和 backup id。
3. 只停用上次 managed state 中且无保留引用的对象。
4. 启用本次 resources，按拓扑调用正常 publish gate。
5. 在同一 target 的 import header 上切换唯一 current 指针，写入 `current_release_id/current_desired_state_hash` 和 `activated_pending_smoke`。
6. commit。

文件和索引必须在 commit 前准备完毕；DB 事务不宣称覆盖文件/Qdrant。

### 10.3 commit 后

- worker 从持久 activation snapshot 执行 post-activation smoke。
- 成功：状态 `activated`，生成 activated receipt。
- 失败：状态 `activated_degraded`；页面不得显示“未部署”，也不得重试 activate，只能修复后重跑 smoke，或进入 `restore_required` 并下载恢复 handoff。
- 进程在 commit 与 receipt 文件生成之间崩溃：数据库 snapshot 是事实源，receipt 可幂等重建。

### 10.4 backup/restore 合同

Phase -1 必须以当前医院交付 `backup.sh/restore.sh` 为现场事实，冻结：

- 备份组件：PostgreSQL、storage、Redis、Qdrant 及各自 manifest/hash。
- 一致性机制：维护窗口写入围栏/停止应用层后取备份。
- backup id、目标环境、开始/完成时间、freshness、大小、校验状态。
- RPO/RTO 和可用磁盘阈值，写入 acceptance profile。
- 谁可在宿主机触发 restore、需要的二次确认、handoff/backup/restore-result 文件合同和恢复后验证。

backend 不拥有实际 restore，也不通过未证明的文件路径读取宿主机 backup。V1 固定采用显式上传 handoff、backup receipt/manifest 和 restore result；宿主机脚本负责验证实际备份 payload，重启后的 backend 负责验证恢复后的 live current pointer、managed refs 和业务 smoke。若当前脚本没有 machine-readable restore result，Phase 6 只为现有 host 脚本补该证据输出，不引入恢复服务。

V1 发布门禁必须包含一次真实演练：activation 后制造故障 → 下载 handoff → 宿主机 `restore.sh` → 上传恢复证据 → DB/files/Qdrant 校验 → 原 Skill/Workflow/KB/业务数据 smoke → 生成 restored receipt → 源端 re-anchor → 下一完整 release 通过 base preflight。没有演练证据不得交付医院。

## 11. API 合同

沿用 `/api/v1/skill-assets` router，但新增 content 路径并保留 legacy import/export 行为。

### 11.1 源端

- `POST /content-receipts/import`
- `POST /content-releases`
- `GET /content-releases/{id}`
- `POST /content-releases/{id}/preflight`
- `POST /content-releases/{id}/export`
- `GET /content-releases/{id}/download`
- `GET /content-releases/{id}/checksum`

### 11.2 目标端

- `POST /content-deployments/upload`
- `GET /content-deployments/{id}`
- `POST /content-deployments/{id}/preflight`
- `POST /content-deployments/{id}/install`
- `POST /content-deployments/{id}/connection-mappings`
- `POST /content-deployments/{id}/validations/{asset_key}`
- `POST /content-deployments/{id}/activate`
- `POST /content-deployments/{id}/smoke/retry`
- `POST /content-deployments/{id}/restore-handoff`
- `GET /content-deployments/{id}/receipt`
- `POST /content-environments/{target_environment_key}/restore-evidence`
- `GET /content-environments/{target_environment_key}/state-receipt`

### 11.3 Phase 0 必须冻结的 OpenAPI 级字段

- request/response schema、状态前置条件和 allowed actions。
- `Idempotency-Key` 作用域、保存期限和重复返回。
- error 分类：`fatal / retryable / remediation_required / restore_required`。
- HTTP status、stable error code、当前状态、blockers、目标步骤。
- async job id/generation、轮询间隔和下载保留期。
- multipart 流式上限、解压上限、文件数、压缩率、磁盘水位。
- admin 权限、审计字段和无 PHI 日志要求。

## 12. 页面结构

保留已确认的稳定结构：

- 顶部五步 stepper，来自服务端真实状态。
- 96–112px 紧凑发布包信息条；“查看资产明细”与包介绍/数字同区。
- 64/36 两列：左侧阶段证据，右侧结论、blocker 和唯一主操作。
- 没有底部悬浮启用按钮，也没有第二套竖向流程。
- 状态退回时 stepper 同步回到真实步骤；已完成步骤可回看，未来步骤禁用。

按钮语义固定：

1. Step 1：上传发布包。
2. Step 2：开始检查；通过后显示“安装到暂存区”。
3. Step 3：自动执行，失败时只显示“重试安装/索引”。
4. Step 4：配置连接或开始测试；全部 required 通过后显示“正式启用”。
5. Step 5：查看 smoke、回执；degraded 时只显示“下载恢复指引/交接文件”，不提供服务端“执行恢复”，也不再显示启用按钮。

视觉验收必须量化：首屏可见唯一主操作；长列表只在左栏内部滚动；长错误可换行且不挤压右栏；刷新保持状态；禁用原因可键盘聚焦和读取。分辨率至少覆盖 1440×900、1280×800。

宿主机恢复并重启后，页面在同一内容发布区域显示环境级“恢复对账”面板：上传三类证据、查看 live-state/smoke 结论、下载 restored receipt。它是 Step 5 的异常收口，不改变顶部五步骨架。

## 13. 实施阶段

### Phase -1：库存、PoC、威胁和容量

按第 4 节完成全部输出并再次请求用户确认。未通过不得进入生产实现。

### Phase 0：合同、schema 与状态机

- 新建 `content_release_contract.py`：canonical manifest/hash、ZIP 安全、error codes。
- 增加两张最小表和约束。
- 冻结 OpenAPI、transition table、job/lease/generation、identity/ownership 规则。
- tests：canonical golden fixtures、zip-slip/symlink/zip-bomb/tamper、状态非法转换、并发/CAS/crash windows。

### Phase 1：源端清单、闭包与完整导出

- 复用 current Skill Asset low-level serializer。
- 只实现 support matrix 通过的 family dispatcher。
- 实现 uploaded/distilled KB、Rule、Table、external requirement closure。
- 每个 release 生成完整 payload ZIP；导出 secret/病例/personal asset fail closed。

### Phase 2：receipt 链、上传与 preflight

- 源端导入并验证 activated/restored receipt；restored 只有在 `from_receipt_id` 命中当前链头且恢复目标属于同医院历史 export 时才允许 re-anchor。
- 目标流式上传、安全解包、archive/file hash、build/schema/features/base/backup/capacity 检查。
- preflight 失败不得创建业务资产。

### Phase 3：staged materialization 与 KB 重建

- 新路径不调用 legacy `_disable_previous_imported_resources`。
- materialize local UUID 和 item lineage；resources 保持 staged/disabled。
- enqueue anchored KB jobs；worker reconciliation、generation 防旧结果覆盖、deterministic probes。

### Phase 4：目标验证与激活恢复

- local ID 重写、Workflow freeze、external mapping。
- V2 只按 PoC 已证明路径接线。
- activation snapshot、topological publish、pending-smoke、degraded/restore-required、host handoff、重启后 recovery reconciliation 和 receipt 重建。

### Phase 5：页面实现

- 重构现有 `skill-assets` 页面和 API client，不新增重复导航中心。
- 源端增加 receipt 导入、清单/闭包、完整包下载。
- 目标端实现五步固定骨架和截至 `restore_required` 的 server-owned 状态；真实 restore 保持 host-owned。

### Phase 6：医院离线交付接线

- `prepare_hospital_offline_delivery.sh --content-release <zip>` 可选嵌入首包。
- `DEPLOYMENT_MANIFEST.json` 记录内容包 filename/SHA/build requirement。
- `validate_offline_delivery_dir.sh` 校验内容 payload。
- 应用安装不自动激活内容；后续内容包可单独运输。
- backup receipt 与内容 preflight 对接；restore 脚本补 machine-readable result（若 Phase -1 证明当前缺失），并与 handoff/恢复证据上传合同对接。

### Phase 7：断网验收

执行第 14 节全部矩阵并产出证据包；任一 required family/gate/restore 失败即 NOT READY。

## 14. 测试、非功能指标与验收

### 14.1 Baseline

- clean main 生成完整包。
- fresh、断网、exact build 目标仅通过页面完成五步。
- 所有 selected top-level Skill/Workflow、KB probe、Rule、Table smoke 通过。
- receipt 与 source manifest 逐项一致。

### 14.2 Increment

- 先把上次 activated receipt 导回源端。
- 更新一个实际需要的 Skill/Workflow/KB/Rule/Table，保留 unchanged payload 完整打包。
- 目标 hash-skip unchanged materialization，但重新核验内容。
- 删除项只停用 managed、无保留引用的对象。
- 用户、病例、runs、配置、connections 前后对比不变。

### 14.3 Negative 与 crash

- archive/file tamper、未知文件、zip-slip、symlink、zip-bomb。
- build/schema/base mismatch、activated/restored receipt 分叉/乱序、`from_receipt_id` 不匹配、伪造恢复目标。
- unmanaged key collision、managed drift、共享/院内引用阻止移除。
- KB job 失败、超时、旧 generation 晚到、probe 不命中。
- external mapping 缺失/revision 漂移/write test 不足。
- V2 proof 缺失/hash 漂移。
- worker 在每个持久化边界崩溃、重复投递、重复点击动作。
- commit 后 smoke 前崩溃、receipt 文件生成前崩溃。

### 14.4 Restore

- 依次部署并回传 N-1、N 的 activated receipt，源端链头为 N；activation N 后制造真实故障。
- 从 N 生成 restore handoff，宿主机校验并执行现有完整 restore 到 N-1；backend/DB 停止期间不要求服务端状态推进。
- 服务重启后上传 handoff、backup receipt/manifest、restore result；对账 live current=N-1 并运行旧版本 smoke。
- 在 acceptance profile 的 RTO 内恢复。
- DB、storage、Redis/Qdrant、旧 Skill/Workflow/KB、用户/病例/配置全部验证通过。
- 目标生成 `from_receipt_id=<N activated receipt id>, current_release=N-1` 的 restored receipt；源端接受后把 base re-anchor 到 N-1。
- 源端创建下一完整 release（版本号可为 N+1、base 为恢复后的 N-1 hash），目标 preflight/部署通过；再次导入旧 N activated receipt 或错误 `from_receipt_id` 必须拒绝。

### 14.5 证据安全

每个 supported family 必须有迁移前后等价测试：实际 runtime 调用同一 evidence validator；缺证据输入必须按该 runtime 的真实失败语义 blocked/rejected，不能只验证包导入成功。

### 14.6 性能与可观测性

数值阈值来自 Phase -1 `acceptance-profile.json`，没有 profile 不得发布。至少包括：

- archive/expanded bytes、文件数、磁盘安全水位。
- upload/preflight/install/index/validation/activation/restore P95 与硬超时。
- 维护窗口预算、RPO/RTO。
- worker queue wait、lease expiry、retry 次数。

日志/指标使用 `deployment_id + asset_key + job_id + generation` 关联；不得记录文档正文、病例内容、secret 或完整连接地址。告警覆盖 stuck state、磁盘不足、lease 频繁过期、KB failure、activated_degraded 和 restore failure。

## 15. Now / Later / Not needed

### Now

- Phase -1 真实 pilot/support matrix/PoC/acceptance profile/threat model。
- 完整 payload release、checksums、exact build/schema gate。
- activated/restored receipt 回传、恢复后受审计 re-anchor 和 base-chain 拒绝。
- 两张最小 item/lineage 表、共享引用和 collision 规则。
- pilot 所需 family 的 serializer/importer/evidence safety。
- uploaded/distilled KB 重建与 deterministic probe。
- Workflow target refreeze/retest；V2 仅在 PoC 通过后进入。
- server-owned 状态机截至 restore-required、crash recovery、pending-smoke/degraded、host-owned restore handoff/reconciliation。
- 五步 UI、医院交付接线和四组断网演练。

### Later

- 非 pilot family adapter。
- 跨应用构建的 package migration。
- 无维护窗口的 Version-owned resources 和零停机切换。
- 数字签名/PKI（若 Phase -1 threat model 要求，则移入 Now）。
- 包加密、DLP、内容寻址仓库、二进制 delta、多医院渠道、灰度。
- authoring project、Knowledge Item/Evidence Capsule/Document IR 的继续编辑迁移。
- 安全 GC；V1 只 archive/disable。

### Not needed

- 测试数据库复制、PostgreSQL dump 作为内容协议。
- runtime seed 作为长期内容包。
- chunks/vectors/缓存迁移。
- 用户、病例、运行历史、secret、站点配置打包。
- Git 同步、人工 SQL、链式补丁、marketplace/listing。

## 16. 当前实现结论与授权边界

1. 用户已确认 Phase -1、计划和 closure review，并授权完成 V1 实现；本轮没有 commit、push、merge 或生产发布授权。
2. V1 只实现 pilot 的四类资产：临床 Skill、Workflow V2、上传知识库、蒸馏知识库；没有新增 daemon、第三张通用状态表、签名系统、跨版本转换或非 pilot adapter。
3. fresh baseline、基于 activated receipt 的完整增量、worker lease 接管、真实 PostgreSQL 恢复、restored receipt 和恢复后 re-anchor 均已在隔离环境通过。
4. 应用+内容外层交付目录校验通过，但演练使用空的 runtime seed 占位文件，因此它证明内容接线和双层 manifest 绑定，不代表已经生成可交医院的正式运行时种子。
5. `design-qa.md` 记录实现页在 1440×900、1280×800 的浏览器证据；由于已批准效果图未保存为当前工作区可打开的源视觉文件，严格逐图比较保持 blocked，不把实现截图单独冒充像素级还原证明。
6. Later 项保持不变；提交、发布以及正式院内交付包生成是后续独立授权阶段。
