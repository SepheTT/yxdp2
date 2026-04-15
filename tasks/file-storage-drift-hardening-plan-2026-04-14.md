# 文件存储防漂移与源文件完整性治理计划（2026-04-14，Claude 二轮评审后修订版）

> 状态：Phase 0 可过，待实施
> 本版说明：已吸纳 Claude 两轮评审意见，并按产品前提收缩方案
> 前提：**当前工程环境中的知识库/资料库历史文件可丢弃，后续由用户重新上传；本次不做历史 file-backed 数据兼容/backfill**
> 前提确认：当前用户已于 2026-04-14 在本线程明确确认上述前提；本计划中的 cleanup 仅针对 `local/staging`，**不默认适用于 production**

---

## 1. 基线结论

问题根因不是“目录不够固定”，而是：

1. `files.stored_path` 当前持久化的是环境相关绝对路径
2. 多条写入链路直接把绝对路径写进数据库
3. `LocalStorageBackend` 仍允许 absolute-path pass-through
4. 读取链路大量直接 `Path(stored_path)` / `normalize_stored_path(stored_path)`
5. 数据库记录与磁盘文件缺少主动完整性治理

只要这 5 点不改，哪怕换一个更固定的目录，未来仍会再漂。

---

## 2. 本次范围与假设

### 2.1 明确假设

你已明确：

- 当前工程环境中的 KB/资料库历史文件可以不要
- 不要求把现有 broken `stored_path` 迁回可用状态
- 后续可以重新上传需要的知识库文件

因此本计划采用 **clean cutover**，而不是兼容迁移：

- 不做历史 `stored_path -> storage_key` backfill
- 不引入 `legacy` backend / `unmapped` 状态
- 不围绕旧 broken rows 设计长期兼容逻辑
- 在切换前允许对当前工程环境中的旧 KB/library file-backed 数据做一次清理

### 2.2 目标

1. 杜绝新文件再把环境绝对路径写进数据库
2. 把数据库真值切换为“逻辑存储引用”，而不是本地路径
3. 让本地开发、Docker、生产部署只通过环境配置决定存储根，不影响 DB 真值
4. 显式建模 `virtual` 记录，避免 sentinel/seed 被当成丢失文件
5. 提供完整性扫描与审计，避免再次静默出现“记录还在、源文件没了”

### 2.3 非目标

1. 本次不兼容当前工程环境中的历史 file-backed KB/library 数据
2. 本次不恢复已丢失的原始文件
3. 本次不直接接入 S3/OSS/MinIO，但接口设计必须为对象存储留口
4. 本次不重构 `kb_chunks` schema

---

## 3. 核心设计决策

### 3.1 数据库真值改为 `storage_backend + storage_key`

新增并切换到以下字段：

- `storage_backend`: `local` | `virtual` | `s3` | `oss` | `minio`
- `storage_key`: 例如 `uploads/<file_id>.pdf`
- `storage_status`: `available` | `missing` | `unknown`
- `storage_last_checked_at`
- `storage_missing_detected_at`

语义：

- `storage_backend` 表示“对象属于哪类存储”
- `storage_key` 表示“在该后端中的逻辑引用”
- `storage_status` 只表示“物理可用性状态”
- `virtual` 不再写进 `storage_status`
- 本期实际只会写入 `local` 与 `virtual`；`s3/oss/minio` 只是预留枚举值，避免未来再改 CHECK
- 若未来接入 MinIO，允许其继续复用 S3 协议实现；`minio` 枚举值只用于部署/审计标识，不强制要求独立 backend 类

### 3.2 `stored_path` 降级为过渡字段，不再是 source of truth

`stored_path` 在迁移期间只做两件事：

1. rollback shadow field
2. 尚未改造到 resolver 的极少数旧调用点临时兜底

本期不做对旧数据的 backfill；切换完成后要有明确里程碑移除双写。

### 3.3 `LocalStorageBackend` 在 Phase 1 就必须拒绝 absolute key

`backend/app/core/storage.py` 中：

- `LocalStorageBackend._resolve()` 不再允许 absolute path 作为 key
- 一旦传入 absolute key，直接抛错
- 绝对路径兼容逻辑只允许存在于 resolver 的 rollback/fallback 分支，不允许继续留在 backend 层

### 3.4 读取侧主接口不是 `Path`，而是 `stream / bytes`

为未来对象存储留口，读取侧主接口改为：

- `open_for_read(file_row) -> BinaryIO`
- `read_bytes(file_row) -> bytes`
- `require_local_path(file_row) -> Path` 仅供必须依赖本地文件路径的 parser/worker 使用

约束：

- 业务读取默认不得依赖本地 `Path`
- 只有 PDF parse、Office parse、`FileResponse` 等 local-only 场景允许用 `require_local_path`

### 3.5 虚拟记录继续留在 `files` 表，但必须显式标记

本期不拆表，采用过渡方案：

- `storage_backend='virtual'`
- `storage_key=NULL`
- `storage_status='unknown'`

这些记录：

- 默认不在资料库主列表中作为“可下载原文件”展示
- 下载/预览/完整性扫描全部跳过

当前已知 producer：

- `backend/app/api/v1/chart_studio.py:898` 的 publish sentinel
- `backend/app/services/bootstrap.py:788` 的 seed directory file row

当前已知直接 consumer：

- chart-studio sentinel 会被 `sandbox_runs.test_file_id` 引用，用于 publish auto-pass sandbox 记录
- bootstrap seed row 会被 `skill_data_tables.source_file_id` 引用，用于目录样板数据

Phase 2 开工前需额外执行一次 consumer audit：

- `rg "chart_studio_publish_sentinel|SEED_DIRECTORY_FILE_ID|sandbox_runs|skill_data_tables" backend/app -S`
- 将命中点补到实施 checklist，确认没有“把 virtual 当真实文件下载/预览”的隐藏调用方

### 3.6 现有 broken KB/library 数据不迁移，直接清理

由于当前工程环境内旧 KB/library file-backed 数据可丢弃，本计划不做 backfill。

切换前执行一次工程环境 cleanup：

- 清理旧 `kb_documents`
- 清理旧 `kb_chunks`
- 清理当前工程环境中可丢弃的旧 file-backed KB/library rows

这样可以：

- 避免 schema 约束为历史烂数据妥协
- 避免大量 missing 噪音淹没真正的 cutover 问题
- 让 `storage_key` 约束从第一天就保持强一致

---

## 4. Schema 设计

### 4.1 `files` 新增列

- `storage_backend TEXT NOT NULL DEFAULT 'local'`
- `storage_key TEXT NULL`
- `storage_status TEXT NOT NULL DEFAULT 'unknown'`
- `storage_last_checked_at TEXT NULL`
- `storage_missing_detected_at TEXT NULL`

说明：

- 时间字段沿用仓库惯例，全部使用 ISO8601 文本，不引入 `TIMESTAMP`
- 写入统一走 `utc_now_iso()`

### 4.2 约束

新增 CHECK：

```sql
CHECK (storage_backend IN ('local', 'virtual', 's3', 'oss', 'minio'))
CHECK (storage_status IN ('available', 'missing', 'unknown'))
CHECK (
  (storage_backend = 'virtual' AND storage_key IS NULL)
  OR
  (storage_backend <> 'virtual' AND storage_key IS NOT NULL)
)
```

新增唯一索引：

```sql
UNIQUE (storage_backend, storage_key)
WHERE storage_backend <> 'virtual' AND storage_key IS NOT NULL
```

### 4.3 关于 `stored_path`

本期保留列，但新增规则如下：

1. `storage_key` 才是文件真值
2. `stored_path` 只允许在 rollout window 内作为 shadow dual-write
3. rollout 结束后，新写入不再写 `stored_path`
4. dual-write 只允许发生在 `INSERT INTO files` 的原子写入路径；`UPDATE` 流程不得独立修改 `stored_path` 或 `storage_key`

双写去除条件写死为：

1. 所有 Phase 3 读取链路已迁到 resolver
2. `FILE_RESOLVER_MODE=strict` 已在当前工程环境稳定跑通
3. 非 virtual active files 中 `storage_key IS NULL` 数量为 0

满足以上条件后：

- 新写入 `stored_path = NULL`
- 后续再考虑删列

---

## 5. 写入入口硬清单

本期需要改造的 `INSERT INTO files` 清单如下。

### 5.1 真实文件写入

- `backend/app/services/upload_service.py:204`
- `backend/app/services/upload_service.py:356`
- `backend/app/services/skill_service.py:600`
- `backend/app/mcp/tools.py:691`

### 5.2 虚拟记录 producer

- `backend/app/api/v1/chart_studio.py:898`
  - 改为 `storage_backend='virtual'`
  - 不再伪装成真实文件

- `backend/app/services/bootstrap.py:788`
  - seed row 明确标 `virtual`

### 5.3 间接写入但需联动验证

这些不是新的独立 `INSERT INTO files` producer，但必须联动验证：

- `backend/app/services/upload_service.py::register_copied_file`
  - 内部走 `upload_service.py:356` 这条真实文件写入路径
  - Phase 2 需要确认它生成的是 `storage_key`，而不是绝对路径

- `backend/app/services/library_saved_artifact_service.py`
  - 本身不直接 `INSERT INTO files`
  - 它调用 `register_copied_file`，因此随上条一起验证 contract

### 5.4 本期写入规则

所有真实文件统一：

1. 先生成 `storage_key`
   - 例如 `uploads/<file_id>.<ext>`
   - `mcp/<file_id>.<ext>`
   - `skill-imports/<file_id>.md`
2. 调 `get_storage().save(storage_key, data)`
3. DB 写入：
   - `storage_backend='local'`
   - `storage_key=<relative key>`
   - `storage_status='available'`
   - rollout window 内可 shadow 写 `stored_path`

---

## 6. 读取链路硬清单

本期必须改造的读取链路按优先级分为两层。

### 6.1 第一层：对用户可见、对 ingest 核心路径有影响

- `backend/app/api/v1/library.py:329-351`
  - 上传完成后的 inline parse 与 ingest enqueue
  - 这里当前仍直接消费 `rec["stored_path"]`
  - `enqueue_library_ingest` 的签名需要从 `stored_path` 改为 `storage_key` 或仅 `doc_id`

- `backend/app/services/library_file_service.py:708-709`
  - `enqueue_library_ingest` 的第二个非测试 caller
  - Phase 3 改签名前必须先 grep 全部 caller，并统一切换到 `storage_key` 或仅 `doc_id`

- `backend/app/api/v1/library.py:470-604`
  - library 下载 / 文本预览 / 原文预览

- `backend/app/api/v1/kb.py:277-302`
  - KB document download

- `backend/app/api/v1/chat.py:674-767`
  - chat 引用文件读取 / inline 文本抽取

- `backend/app/api/v1/chat.py:1198-1221`
  - chat 文件下载

- `backend/app/services/review_evidence_preview_service.py:96-240`
  - review evidence source preview

- `backend/app/services/ingest_service.py:28-109`
  - `enqueue_library_ingest` / `_enqueue_arq_job`
  - 需要停止把绝对路径放进队列 payload

- `backend/app/worker.py:74-82`
  - 旧 `(doc_id, stored_path)` drain handler
  - strict cutover 前要么暂停新 enqueue 并等待队列清空，要么保留双 payload 兼容直到完成一个完整 ingest 周期
  - strict cutover 后要明确保留期和移除路径

- `backend/app/kb_worker.py:55-72`
  - 异步 parse/index 核心 worker

- `backend/app/services/kb_service.py:296-322`
  - `_index_document_chunks`

- `backend/app/services/kb_service.py:415-421`
  - `create_kb_document`

- `backend/app/services/kb_service.py:477-488`
  - `create_kb_document_async`

- `backend/app/services/ingest_service.py:250-267`
  - ingest path

### 6.2 第二层：平台内部与工具运行链路

- `backend/app/services/general_agent_runtime_service.py:380-447`
- `backend/app/api/v1/skill_studio.py:1189-1353`
- `backend/app/api/v1/skill_studio.py:1821`
- `backend/app/services/data_table_service.py:145-192`
- `backend/app/services/file_preview_service.py:34-46`
- `backend/app/services/rule_asset_service.py:118`
- `backend/app/services/general_task_service.py` 中所有直接消费 `stored_path` 的路径

### 6.3 原则

完成标准不是“新增 resolver 了”，而是：

- 上述清单中的调用点都不再直接依赖 `Path(stored_path)`
- `normalize_stored_path()` 不再在新增业务路径里扩散

---

## 7. Rollout 策略

### 7.1 增加临时开关

新增环境开关：

- `FILE_RESOLVER_MODE=legacy|strict`

语义：

- `legacy`
  - rollout 期间的回滚阀
  - resolver 优先使用 `storage_backend + storage_key`
  - 仅当 `storage_key` 为空或按 key 读取失败时，才 fallback 到 `stored_path`
  - 仅用于短期过渡，不用于救历史 broken 数据

- `strict`
  - 只认 `storage_backend + storage_key`
  - `virtual` 明确跳过
  - 新逻辑稳定后切到该模式

### 7.2 切换顺序

1. Phase 1 合入 schema + resolver + strict backend 契约
2. Phase 2 合入所有 writer
3. Phase 3a 合入所有 critical readers，并保持 `FILE_RESOLVER_MODE=legacy`
4. 在 `local/staging` 进入 Phase 3b：执行 cleanup，并保留 `legacy` 模式观察 `24-48h`
5. 在 `legacy` 模式下进入 Phase 3c strict readiness 检查：
   - 一次 `pre_cutover` 完整性扫描
   - `pre_cutover` 的预期 missing 应接近 0；若文档中已登记允许残留，则扫描结果偏离登记值超过 `±10%` 或出现新的非预期 missing，直接中止切换
   - 一次 critical-path smoke
   - 至少抽查 library/chat/kb/review/worker 5 条关键路径
6. 切 strict 前暂停新 enqueue，并确认 arq 队列中旧 payload 已清空；若保留 worker 双 payload 兼容，则至少覆盖一个完整 ingest 处理周期
7. 将目标环境切到 `FILE_RESOLVER_MODE=strict`
8. 再跑完整性扫描
9. 确认稳定后移除 dual-write

### 7.3 当前工程环境 cleanup

因为你已经明确旧 KB/library 文件可丢弃，本期允许在 cutover 前执行一次清理。

执行方式必须写死：

- 通过脚本执行：`scripts/cleanup_storage_legacy.py --env=<local|staging> [--apply]`
- 默认 `dry-run`
- 未显式传 `--env` 不执行
- `--env=production` 直接拒绝执行

`dry-run` 至少输出：

- 将删除的 `kb_documents` 行数，以及抽样 `N` 条文档标题/`doc_id`
- 将删除的 `kb_chunks` 行数
- 将删除的 `files` 行数，以及按 `source_channel` 聚合的计数
- 受影响 KB 文档标题抽样，便于人工快速判断是否误删

范围：

- `kb_documents`
- `kb_chunks`
- `files` 中满足以下条件的旧记录：
  - `lifecycle_status='active'`
  - `storage_key IS NULL`
  - `source_channel IN ('library_upload', 'kb_upload')`

目标：

- 让 strict keyed storage 从空白、干净状态启动

不在本次清理范围内：

- chart-studio sentinel
- bootstrap seed row
- 必须保留的内部非 KB/library 虚拟对象
- production 环境中的任何历史数据

删除顺序要求：

- cleanup 脚本必须按 `kb_chunks -> kb_documents -> files` 的顺序删除
- 不推荐依赖数据库级 `CASCADE`，避免误删超出计划范围的关联对象

---

## 8. 完整性扫描与审计

### 8.1 扫描规则

扫描对象：

- `storage_backend='local'`
- `lifecycle_status='active'`
- 跳过 `created_at` 距今 5 分钟内的记录

扫描行为：

1. 用 `storage_key` 检查文件是否存在
2. 更新 `storage_status`
3. 对 missing 写入 `storage_missing_detected_at`
4. 对所有扫描行写 `storage_last_checked_at`

### 8.2 审计表

新增：

- `storage_integrity_scan_runs`

建议字段：

- `scan_run_id TEXT PRIMARY KEY`
- `scan_mode TEXT NOT NULL`
- `started_at TEXT NOT NULL`
- `ended_at TEXT`
- `total_files INTEGER NOT NULL`
- `missing_count INTEGER NOT NULL`
- `newly_missing_count INTEGER NOT NULL`
- `notes_json TEXT`

建议约束与索引：

- `CHECK (scan_mode IN ('manual', 'scheduled', 'pre_cutover'))`
- `INDEX (started_at DESC)`

切换 gate：

- `pre_cutover` 扫描不是记录性动作，而是切换前硬门槛
- 若未事先登记允许残留，`missing_count` 预期应为 0，非 0 直接中止 strict 切换
- 若事先登记了允许残留值 `N`，则扫描结果偏离 `N` 超过 `±10%` 时必须人工复核后才能继续
- 允许残留值必须登记在 Phase 3b 结束后的一次 baseline 扫描记录中：
  - `scan_mode='pre_cutover'`
  - `notes_json.allowed_residual_missing=<N>`
  - `notes_json.phase='baseline'`
- Phase 3c 的 cutover 前扫描必须与最近一次 baseline `pre_cutover` 记录比对，不允许使用口头或 PR 描述代替登记

---

## 9. 实施阶段

### Phase 0：方案锁定

目标：把 contract 与 rollout 边界锁死。

任务：

- 接受 clean cutover，不做 backfill
- 接受 `virtual` 继续留在 `files` 表
- 接受 `storage_status` 不再承载 `virtual`
- 接受 `FILE_RESOLVER_MODE` 临时开关

完成标志：

- 本文当前轮评审无 blocking findings

### Phase 1：Schema + strict backend + resolver

目标：先把底层契约立住。

任务：

- 新增 `files` 列与 CHECK / UNIQUE 约束
- 落 resolver 接口：
  - `open_for_read`
  - `read_bytes`
  - `require_local_path`
- 收紧 `LocalStorageBackend._resolve()`，绝对 key 直接报错
- 增加 `FILE_RESOLVER_MODE`

完成标志：

- backend 层不再允许 absolute key pass-through
- resolver 可以在 `legacy|strict` 两种模式下工作

### Phase 2：写入入口全部收口

目标：杜绝新漂移继续产生。

任务：

- 改造第 5 节硬清单中的所有 writer
- 真文件改成 `storage_key` 写入
- sentinel/seed 改为 `virtual`
- 实现 `scripts/cleanup_storage_legacy.py`
  - 默认 dry-run
  - 必须显式传 `--env=<local|staging>`
  - `--env=production` 直接拒绝执行
- 对 cleanup 脚本跑至少一次 dry-run 验证
- 加 writer 回归测试

完成标志：

- 搜索不到新的“绝对路径写库”代码
- 新创建的真实 `files` 记录都带非空 `storage_key`
- cleanup 脚本已实现且 dry-run 行为可验证

### Phase 3a：critical readers 全部切到 resolver

目标：先完成 critical readers 改造，但仍停留在 `legacy` 模式。

任务：

- 改造第 6.1 节全部调用点
- 改造 `enqueue_library_ingest` 签名时，先统一 grep 所有 caller
- worker 侧支持 cutover 期间的新旧 payload 兼容，或明确采用“暂停 enqueue + 排空队列”的切换策略
- 增加 `storage_integrity_scan_runs` 与 pre-cutover 扫描逻辑

完成标志：

- library / chat / kb / review / worker 核心链路在 `legacy` 模式下全部跑通
- strict readiness 所需的扫描与队列切换能力已就绪

### Phase 3b：cleanup 与观察期

目标：在不切 strict 的前提下，先完成不可逆动作并观察。

任务：

- 在 `legacy` 模式下执行 cleanup 脚本
  - 先 dry-run
  - 再 apply
- cleanup 后保持 `legacy` 模式观察至少 `24-48h`
- 观察期内补跑关键链路 smoke，确认 cleanup 没有引入意外 missing 噪音
- 用 grep 或应用日志确认 cleanup 后没有出现“引用已删除 `file_id`”导致的 SQL/查询报错
- 如当前工程环境存在真实用户协作，也需确认没有新增 `P0/P1` 反馈

完成标志：

- cleanup 已执行完成
- `legacy` 模式下 library / chat / kb / review / worker 五条关键 smoke 均再次通过
- cleanup 后没有出现“引用已删除 `file_id`”的 SQL/查询报错
- 若当前工程环境存在真实协作用户，则观察期内没有新增 `P0/P1` 反馈

### Phase 3c：strict cutover

目标：在 readiness 检查通过后再切全局 strict。

任务：

- 跑一次 `pre_cutover` 扫描，并按第 8.2 节 gate 判定是否允许切换
- 切换前暂停新 enqueue，并等待 arq 队列中的旧 payload 清空；若采用双 payload 兼容，则兼容保留至少一个完整 ingest 周期
- 跑一次 critical-path smoke
- 将工程环境切到 `FILE_RESOLVER_MODE=strict`
- 再跑一次完整性扫描

完成标志：

- strict 模式下核心链路全部跑通
- pre_cutover / post_cutover 扫描结果符合预期

### Phase 4：第二层 readers + 扫描 + UI/API

目标：平台内部链路和治理工具补齐。

任务：

- 改造第 6.2 节调用点
- 提供完整性扫描命令或管理接口
- API 暴露：
  - `storage_backend`
  - `storage_status`
- UI 展示缺失/虚拟状态

完成标志：

- 全平台不再新增直接依赖 `stored_path` 的业务读取
- 管理员可以看到 missing 状态

### Phase 5：去除 dual-write，进入稳定态

目标：去掉过渡逻辑，避免双真值长期存在。

任务：

- 将新写入 `stored_path=NULL`
- 保留只读 fallback 观察期，且生产 `strict` 模式观察期不得少于 `30` 天
- 清理 rollout 期间的兼容代码
- 补部署文档

完成标志：

- `storage_key` 成为唯一真值
- `stored_path` 不再参与新写入
- 生产环境已在 `FILE_RESOLVER_MODE=strict` 下稳定运行至少 `30` 天

### Phase 6（可选）：删除 `stored_path`

触发条件：

- 生产环境连续 30 天运行在 `FILE_RESOLVER_MODE=strict`
- 没有发生 fallback 回滚
- 新增与更新路径都已不再读写 `stored_path`

任务：

- `ALTER TABLE files DROP COLUMN stored_path`
- 删除 `normalize_stored_path()` 及其调用
- 删除 legacy-only fallback 代码

---

## 10. 测试与验证

### 10.1 单元测试

至少覆盖：

1. `LocalStorageBackend` 拒绝 absolute key
2. `storage_backend/storage_status` CHECK 约束行为
3. `virtual` 文件跳过物理检查
4. writer 正确写入 `storage_key`
5. resolver 在 `legacy|strict` 下的行为

### 10.2 集成测试

至少覆盖：

1. 上传 -> 列表 -> 下载 -> 原文预览
2. 创建 KB 文档 -> chunk 预览 -> 原文下载
3. missing 文件时：
   - chunk 仍可用
   - 原文下载失败且错误明确
4. virtual 记录：
   - 不触发文件预览
   - 不被完整性扫描误报

### 10.3 Repo grep guard

新增检查项：

1. 新增代码不得直接 `Path(row["stored_path"])`
2. 新增业务代码不得直接调用 `normalize_stored_path()`，除 resolver / 迁移辅助点外
3. 新增 `INSERT INTO files` 必须出现在硬清单或统一 helper 中

执行位置：

- 本地 `pre-commit`
- CI check step

实现建议：

- 使用 `rg "Path\\(.*stored_path|normalize_stored_path\\(" backend/app -S`
- 对非白名单文件命中直接 fail
- 白名单路径登记在 `tools/storage_guard_allowlist.yml`
- 白名单仅允许：
  - resolver 本体
  - rollout 期间的 legacy fallback
  - 明确登记的迁移/清理脚本

### 10.4 部署验证

至少验证：

1. 本地开发使用自定义 `STORAGE_ROOT`
2. Docker/生产使用固定挂载路径，例如 `/data/medai-storage`
3. 移动仓库目录后，新上传文件仍可访问
4. 重启服务后，新上传文件仍可访问

---

## 11. 风险与应对

### 风险 1：Phase 1 合入后，Phase 2 长时间未跟上

应对：

- Phase 1 必须同步收紧 backend 契约
- 若 Phase 2 未在短期内跟进，不允许继续用旧写入路径扩写数据

### 风险 2：virtual producer 漏标

应对：

- 第 5 节硬清单作为实施 checklist
- chart-studio / bootstrap 改造必须同批落地

### 风险 3：读取清单不完整

应对：

- 第 6 节硬清单是 Phase 3/4 的验收基线
- 每个 PR 结束必须重新 grep `stored_path` 读取点

### 风险 4：dual-write 拖太久

应对：

- 第 4.3 节已写死退出条件
- Phase 5 明确要求停止新写入 `stored_path`

### 风险 5：生产迁移时把 `STORAGE_ROOT` 理解成硬编码路径

应对：

- 文档必须明确：
  - DB 只存 key
  - `STORAGE_ROOT` 只是部署环境配置
  - 本地和生产可以不同，但逻辑 key 不变

---

## 12. 结论

在“不保留当前工程环境历史 KB/library 文件”的前提下，最合理的方案不是继续给 `stored_path` 打补丁，而是：

1. 干净切换到 `storage_backend + storage_key`
2. 在 Phase 1 就收紧 backend 契约
3. 用硬清单收口所有 writer / reader
4. 用 `virtual` 明确隔离哨兵对象
5. 用完整性扫描和审计避免未来再次静默漂移

这版方案比原版更激进，但也更适合当前“旧数据可重传”的项目状态。
