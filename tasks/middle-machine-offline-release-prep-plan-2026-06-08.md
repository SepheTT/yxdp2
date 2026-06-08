# 中间机离线发布基准准备计划（2026-06-08）

## 目标

把中间机校准成可交付给医院封闭网络部署的“金标准环境”，并从中间机产出可复现的离线交付物：

1. 代码/镜像 release 包：程序版本固定、可离线安装/升级。
2. 业务运行数据 seed 包：数据库中必须存在的 skills、开放接口、模型路由、系统配置等。
3. 资产包：DB 记录引用的 skill bundle、runtime bundle、KB/rule/上传文件等真实文件。
4. 验收包：在中间机和离线演练环境均可执行的 smoke/post-deploy 检查结果。

## 当前判断

需要先更新中间机到远端 `main` 最新提交，但“更新中间机”只是第一步，不能直接等同于“可以给运维打包”。

当前远端 `main` 最新提交：

```text
ad51dcb8 fix: render plain text skill outputs [skip ci]
```

中间机应先被更新并验收为这个提交对应的运行状态，然后才可作为离线包源头。

## 中间机只读基线盘点（2026-06-08）

本节为只读 SSH / SQL 检查结果，未更新代码、未重启服务、未写数据库。

### 代码与镜像状态

中间机当前不是最新 `main`：

- 源码目录：`/opt/yxdp2-main.new`
- 当前 HEAD：`b2f423c7a0f4bcbc872a6f53243261b85787e1b1`
- 当前提交：`fix: keep ppi duration checks on route mismatch [skip ci]`
- 目标远端 main：`ad51dcb8 fix: render plain text skill outputs [skip ci]`

运行目录 `/opt/medai-validation` 的 `RELEASE.json` / `.deploy/current_release.json` 也指向：

- `sha_short`: `b2f423c7`
- `image_tag`: `b2f423c7`
- `deployed_at`: `2026-06-02T09:09:51Z`

当前运行容器摘要：

- backend / worker / kb-worker / external-worker：`b2f423c7`
- frontend：`6868c461`
- ocr-adapter：`b2f423c7`
- postgres / redis / qdrant：运行中
- external-worker：运行中，符合 external API 必需条件

结论：中间机必须先更新到 `ad51dcb8`，否则不能作为最新离线包源头。

### 运行配置摘要

中间机 `.env.production` 关键非密钥配置：

- `MODEL_REGISTRY_ENABLED=true`
- `LLM_MODEL_NAME=MiniMax-M2.7`（env fallback）
- `OCR_BACKEND=zhipu_cloud`
- `PDF_PARSE_ENGINE_DEFAULT=force_vlm_ocr`
- `VLM_OCR_ENABLED=true`
- `RERANKER_ENABLED=false`
- `STORAGE_HOST_PATH=/var/yxdp2/storage`

结论：

- 模型注册表已接管，不能只迁移 env；必须迁移 DB 中的 provider/model/routing。
- OCR 当前是 `zhipu_cloud`，不是生产模板默认的 `mineru_api`，离线院内部署要单独确认 OCR 接入方式。

### 核心 skill 当前发布版本

当前核心发布版本：

- `PPI-Single点评`
  - `skill_code`: `platform-ppi-single-json-v1`
  - `skill_version_id`: `c78edaca-1bd3-44bc-9d6d-930f56fd2b2e`
  - `package_id`: `canonical-ppi-table-batch-package`
  - `runtime_adapter`: `clinical_prescription_json`
  - `bundle_root_path`: `/app/app/chart_platform/method_packages/ppi_table_batch_v1`

- `医保申诉`
  - `skill_code`: `yibao_appeal`
  - `skill_version_id`: `ad3cb447-7356-4eef-bc1b-5f3b2dcec8f7`
  - `runtime_adapter`: `deep_agent`
  - `runtime_status`: `ready`
  - `bundle_status`: `ready`
  - `bundle_root_path`: `/data/storage/skill-templates/yibao_appeal`

- `病历质控0519`
  - `skill_code`: `chart_qc_0519`
  - `skill_version_id`: `dc73aaa3-a7b5-4834-86a5-7a57e5d80f25`
  - `package_id`: `canonical-chart-qc-0519-package`
  - `runtime_adapter`: `clinical_case`
  - `runtime_status`: `ready`
  - `bundle_status`: `ready`
  - `method_compile_hash`: `sha256:84a1b7708deccff8881a8218af90ba66377019e728922ad4bec3d9493b34495a`
  - `snapshot_digest`: `sha256:06aa86060bd5adb3a602cfa0141e6c702ebc8e5f0bebb39944ef2e4a070b9747`

文件存在性：

- 当前发布版本的主要 `bundle_root_path` 均存在。
- 部分旧版本 `snapshot_path` 或旧 `bundle_root_path` 不存在，离线迁移默认不应迁旧版本历史，除非明确需要历史审计。

### external API 暴露状态

当前关键暴露：

- `insurance_appeal.v2`
  - active
  - tenants: `Dev Insurance Appeal Tenant`, `Hospital A`, `his-yibao`
  - version: `ad3cb447-7356-4eef-bc1b-5f3b2dcec8f7`

- `insurance_appeal_0601.v1`
  - active
  - tenant: `Hospital A`
  - version: `ad3cb447-7356-4eef-bc1b-5f3b2dcec8f7`

- `ppi_single.v1`
  - active
  - tenant: `Hospital A`
  - version: `c78edaca-1bd3-44bc-9d6d-930f56fd2b2e`

- `ppi_single_0601.v1`
  - active
  - tenant: `Hospital A`
  - version: `c78edaca-1bd3-44bc-9d6d-930f56fd2b2e`

- `chart_qc_0519.v1`
  - active for `Hospital A Chart QC 0519`
  - active for `shengli-zhikong`
  - suspended for old `Hospital A`
  - `external_concurrency_limit=2`

活跃调用 key 前缀包括：

- `Hospital A`: active `ppi_single.v1` key
- `Hospital A Chart QC 0519`: active `chart_qc_0519.v1` key
- `his-yibao`: active `insurance_appeal.v2` key
- `shengli-zhikong`: active chart QC key

结论：

- 院内部署若要保留当前调用方 token，必须迁移 `external_api_keys.key_hash`，因为明文 key 不可恢复。
- 如果不迁移 hash，则院内需要重新生成 token 并重新交付调用方。

### 模型注册表状态

当前 DB 模型注册表：

- provider: `bootstrap`
- default model: `deepseek-v4-flash`
- fallback/备用：`MiniMax-M2.7`
- 已配置任务路由全部指向 `deepseek-v4-flash`：
  - `assess_medication_finding`
  - `compile_skill`
  - `extract_patient_facts`
  - `extract_segment_facts`
  - `generate_chart_skill_draft`
  - `generate_report`
  - `rerank_evidence`
  - `run_reasoning_units`
  - `skill_reasoning`
  - `strategy_review`

结论：

- seed 必须迁移 `llm_provider`、`llm_model_registry`、`llm_task_routing`、`llm_config_version`。
- `llm_provider` 中存在 `api_key_cipher` / `api_key_kid` 字段，若迁移密文，需要确认 `SETTINGS_ENCRYPTION_KEY` 策略；否则院内要重新录入 provider key。

### 规则资产状态

当前规则资产摘要：

- `PPI prescription review rules v1`: 7 条
- `病历质控0514完整规则资产`: 85 条
- `样板病历质控规则集`: 1 条

结论：

- 规则资产和其 source 文件应纳入 seed/资产包。
- 旧 `export_seed.py` 当前未覆盖 `rule_collections` / `rule_assets` / `rule_asset_sources`。

## 中间机更新执行记录（2026-06-08）

已执行中间机更新，使用本地生成的 git bundle，目标提交：

```text
ad51dcb8afee29bfc4f99cf37a691a0da81784ab
fix: render plain text skill outputs [skip ci]
```

执行方式：

```bash
cd /opt/yxdp2-main.new
PYTHON_BIN=python3.9 PREFETCH_RERANKER_MODEL=0 \
  ./scripts/deploy-main-fast.sh \
  --bundle /tmp/yxdp2-origin-main-ad51dcb8.bundle \
  --scope all \
  --backup \
  --migrate-db
```

### 结果

- 源码已 fast-forward 到 `ad51dcb8`。
- 数据库 migration 已执行。
- 新镜像已构建：
  - `medai-backend:ad51dcb8`
  - `medai-worker:ad51dcb8`
  - `medai-frontend:ad51dcb8`
  - `medai-ocr-adapter:ad51dcb8`
  - `medai-hmac-proxy:ad51dcb8`
  - `medai-nanobot:ad51dcb8`
  - `skill-runtime:latest`
- 应用服务已重建/重启：
  - backend
  - frontend
  - worker
  - kb-worker
  - external-worker
  - ocr-adapter
  - nginx
- 基础设施服务保持运行：
  - postgres
  - redis
  - qdrant

备份目录：

```text
/opt/medai-validation/backups/2026-06-08_121241
```

部署状态：

```text
current_release:  ad51dcb8afee
previous_release: b2f423c7a0f4
image_tag:        ad51dcb8
deployed_at:      2026-06-08T12:18:43Z
```

### post-deploy check

`deploy-main-fast.sh` 内置 `post-deploy-check` 全部通过：

- `skill-runtime` 镜像存在
- postgres / redis / qdrant healthy
- ocr-adapter healthy
- backend healthy
- frontend running
- worker running
- kb-worker running
- external-worker running
- nginx running
- OCR Adapter `/ready` OK
- `http://127.0.0.1/health` OK
- `http://127.0.0.1/api/v1/features` OK
- 管理员登录 OK
- `/api/v1/auth/me` OK
- default skills OK
- stuck accepted external runs = 0

### 追加只读验证

HTTP：

- `/health`: `{"status":"ok"}`
- `/api/v1/features`：
  - `model_registry_enabled="true"`
  - `phase0_startup_check_passed=true`
  - `phase0_runtime_check_passed=true`
  - `settings_encryption_key_present=true`
  - `key_mode="persistent_v1"`

核心 skill 发布版本仍在：

- `PPI-Single点评`
  - version: `c78edaca-1bd3-44bc-9d6d-930f56fd2b2e`
  - adapter: `clinical_prescription_json`
  - bundle exists: yes

- `医保申诉`
  - version: `ad3cb447-7356-4eef-bc1b-5f3b2dcec8f7`
  - adapter: `deep_agent`
  - runtime/bundle: `ready`
  - bundle exists: yes

- `病历质控0519`
  - version: `dc73aaa3-a7b5-4834-86a5-7a57e5d80f25`
  - adapter: `clinical_case`
  - runtime/bundle: `ready`
  - `method_compile_hash`: `sha256:84a1b7708deccff8881a8218af90ba66377019e728922ad4bec3d9493b34495a`
  - `snapshot_digest`: `sha256:06aa86060bd5adb3a602cfa0141e6c702ebc8e5f0bebb39944ef2e4a070b9747`
  - bundle exists: yes

External exposure 状态：

- `insurance_appeal.v2`: active
- `insurance_appeal_0601.v1`: active
- `ppi_single.v1`: active
- `ppi_single_0601.v1`: active
- `chart_qc_0519.v1`: active for `Hospital A Chart QC 0519` and `shengli-zhikong`; old `Hospital A` exposure remains suspended
- `chart_qc_0601.v1`: active

模型注册表：

- `MODEL_REGISTRY_ENABLED=true`
- default model: `deepseek-v4-flash`
- `MiniMax-M2.7` 保留为 enabled 非默认模型
- 10 条 task routing 均指向 `deepseek-v4-flash`

资产校验：

```text
[validate-bundles] 总计 18 个 ready 版本：18 OK / 0 缺目录 / 0 空目录 / 0 dev 路径
[validate-bundles] 全部 bundle 校验通过 ✅
```

### 当前剩余事项

中间机已经更新到最新代码并通过部署检查，但还不能直接打医院离线交付包。下一步仍需补齐或验证：

1. runtime seed 导出/导入覆盖：
   - external tenants / keys / exposures
   - model registry
   - skill packages
   - external interfaces
   - rule assets
   - system settings

2. 业务级真实 smoke：
   - 医保申诉
   - PPI-Single点评
   - 病历质控0519

3. 离线演练：
   - release 包安装
   - seed 导入
   - 资产同步
   - KB/Qdrant 重建
   - external API 端到端调用

## 更新后 seed / 资产覆盖只读审计（2026-06-08）

本节为中间机更新到 `ad51dcb8` 后的只读 SQL / 文件检查结果。未创建 external run，未旋转 key，未写数据库。

### 当前关键对象数量

当前中间机 DB 中，离线包需要关注的对象规模：

| 对象 | 数量 | 当前 `export_seed.py` 覆盖情况 |
|---|---:|---|
| `skills` | 378 | 部分覆盖 |
| `skill_versions` | 490 | 仅覆盖每个 skill 最新 published，且字段不完整 |
| `skill_packages` | 13 | 未覆盖 |
| `skill_version_external_interfaces` | 26 | 未覆盖 |
| `external_tenants` | 5 | 未覆盖 |
| `external_api_keys` | 22 | 未覆盖 |
| `external_skill_exposures` | 15 | 未覆盖 |
| `llm_provider` | 1 | 未覆盖 |
| `llm_model_registry` | 2 | 未覆盖 |
| `llm_task_routing` | 10 | 未覆盖 |
| `llm_config_version` | 1 | 未覆盖 |
| `rule_collections` | 3 | 未覆盖 |
| `rule_assets` | 93 | 未覆盖 |
| `rule_asset_sources` | 96 | 未覆盖 |
| `kb_documents` | 115 | 覆盖 |
| `files` | 641 | 仅覆盖 KB source files，不覆盖全部必要资产 |
| `system_settings` | 8 | 覆盖，但未同步其引用文件 |

External active exposure 摘要：

- `insurance_appeal.v1`: 2
- `insurance_appeal.v2`: 3
- `insurance_appeal_0601.v1`: 1
- `ppi_single.v1`: 1
- `ppi_single_0601.v1`: 1
- `ppi_table_batch.v1`: 1
- `chart_qc.v1`: 1
- `chart_qc_0516.v1`: 1
- `chart_qc_0519.v1`: 2
- `chart_qc_0601.v1`: 1

活跃 external API key 所属租户数：5。

### 模型注册表真实形态

真实表名不是 `model_registry_*`，而是：

- `llm_provider`
- `llm_model_registry`
- `llm_task_routing`
- `llm_config_version`
- `llm_config_snapshot`

当前配置：

- `llm_provider`: 1 条，provider `bootstrap`，状态 enabled。
- `llm_model_registry`: 2 条：
  - `MiniMax-M2.7`: enabled, 非默认, bootstrap。
  - `deepseek-v4-flash`: enabled, 默认。
- `llm_task_routing`: 10 条，均路由到 `deepseek-v4-flash`。
- `llm_config_version`: version 4，`registry_forced_disabled=false`。

结论：

- 院内若要保持“模型注册表接管”，seed 必须覆盖上述 `llm_*` 表。
- `llm_provider.api_key_cipher` 依赖 `SETTINGS_ENCRYPTION_KEY`。不能把明文密钥写进 seed；要么迁移密文并复用兼容加密密钥，要么院内导入后重新录入 provider key。
- `system_settings.default_llm_model` 当前仍可保留旧值作为 legacy/fallback 信息，不能以它判断真实运行路由；真实路由以 `llm_model_registry` + `llm_task_routing` 为准。

### 文件资产与 storage_key 风险

当前 `files` 表已有新版 storage 字段：

- `storage_backend`
- `storage_key`
- `storage_status`
- `storage_last_checked_at`
- `storage_missing_detected_at`

且 DB 存在写入触发器：

```text
trg_files_enforce_storage_key_write
```

该触发器要求非 `virtual` 文件写入时必须提供 `storage_key`。

现有 `scripts/import_seed.py` 插入 `files` 时只写 `stored_path`，没有写 `storage_backend/storage_key/storage_status`。因此在新库导入时存在直接失败风险：

```text
non-virtual files require storage_key
```

结论：

- `export_seed.py` 必须导出 `files.storage_backend/storage_key/storage_status/...`。
- `import_seed.py` 必须按新 storage 模型恢复文件，不能只写 `stored_path`。
- 资产包内应以 `storage_key` 作为相对路径主索引，同时保留 legacy `stored_path` 兼容字段。

### 当前文件来源分布

当前 `files` 来源概要：

- `external_facade/user/active`: 208
- `legacy/user/active`: 162
- `ppi_batch_script/user/active`: 61
- `library_upload/user/active`: 39
- `chat_artifact/user/active`: 13
- `chat_upload/user/active`: 13
- `test_fixture/user/active`: 14
- `skill_md/system/active`: 4
- `system_kb_repair/system/active`: 2
- `kb_upload/system/active`: 1
- `seed/system/active`: 1
- 另有 archived/deleted 文件若干

建议：

- 离线新装默认不迁 external run 历史文件和用户临时上传文件。
- 必迁文件应从“被 DB 运行配置引用”反推，而不是全量打包 `/var/yxdp2/storage/artifacts`。
- 必迁引用至少包括：
  - `kb_documents.source_file_id`
  - `rule_asset_sources.source_file_id` / `kb_doc_id`
  - `skill_versions.bundle_root_path`
  - `skill_versions.snapshot_path`
  - `skill_packages.bundle_root_path`
  - `system_settings` 中的 storage key，例如 `platform_branding.login_logo_storage_key`

### branding 资产

`system_settings.platform_branding` 引用了：

```text
branding/login-logo-757d053cec464d9c867f243d2b378b64.png
```

当前 seed 脚本不会把此类 `system_settings` 引用的文件打包。

策略：

- 若医院环境要保留当前登录页品牌图，seed/资产包必须包含该文件。
- 若不保留，导入脚本应清空该 storage key 或导入后由院内重新配置。

### skill package 审计链

当前核心 package 示例：

- `canonical-ppi-table-batch-package`
- `canonical-chart-qc-0519-package`
- `yibao-appeal-restored-bundle-20260513`

这些 `skill_packages` 记录包含 `manifest_json/file_manifest_json/compatibility_report_json/materialized_*` 等审计信息。当前 seed 不导出它们。

结论：

- 如果只是“跑最新发布版本”，缺 `skill_packages` 可能不立刻阻断。
- 如果医院环境还要支持包管理、重新发布、审计追踪、skill 资产回放，则必须迁移 `skill_packages`。

### 业务 smoke 脚本边界

现有 `backend/scripts/external_insurance_appeal_smoke.py` 可以检查医保申诉 external facade，但它不是纯只读：

- `--setup` 会创建/更新 tenant、facade user、system install。
- `--confirm-real-run` 会旋转/要求新明文 key，并创建真实 external run。
- dry-run 也会检查/复用 exposure，但逻辑里包含 create/reuse 管理路径。

结论：

- 当前不能把它当作“只读 smoke”直接纳入离线验收。
- 需要新增或改造一个业务 smoke，支持：
  - 只读 readiness 模式：不创建 run、不旋转 key。
  - 显式 real-run 模式：使用传入 token 创建真实 run。
  - 三个核心 skill 的统一检查：医保申诉、PPI-Single点评、病历质控0519。

### 更新后 external run 观察

以部署完成时间 `2026-06-08T12:18:43Z` 为界，查询核心 external skill：

- `insurance_appeal.v2`
- `insurance_appeal_0601.v1`
- `ppi_single.v1`
- `ppi_single_0601.v1`
- `chart_qc_0519.v1`
- `chart_qc_0601.v1`

结果：

```text
2026-06-08T12:18:43Z 之后无新增 external_skill_runs。
```

最近的核心 external 调用是 `2026-06-06` 的 `ppi_single.v1`，状态均为 succeeded。

结论：

- 中间机更新后尚无调用方真实业务 run 可复用为验收证据。
- 若要验证业务改善，必须显式发起真实 external run；这会写入 DB 并消耗模型/worker。
- 当前只读检查只能证明服务、开放配置、发布版本、bundle、模型路由处于 ready 状态，不能证明 7821/9011/11946/7313/9155 等业务样本已经在新版本上跑通。

## 脚本分工

现有脚本大致分工是清楚的：

- `scripts/deploy-main-fast.sh`
  - 用于中间机快速更新。
  - 可拉远端 main 或使用 git bundle。
  - 可执行 build/restart、migration、seed import、bundle sync、KB reindex。
  - 不生成医院离线 release 包。

- `scripts/build.sh`
  - 用于构建离线 release 包。
  - 产物形如 `releases/medai-release-<sha>.tar.gz`。
  - 包含镜像、生产 compose、deploy/health/smoke 脚本等。

- `scripts/deploy.sh`
  - 用于医院封闭网络环境 install/update/rollback/status。
  - 运维应走它，不应直接 `docker compose up -d`。

- `scripts/export_seed.py` / `scripts/import_seed.py`
  - 目前是旧口径 seed 迁移脚本。
  - 可以作为参考，但不能直接视为覆盖当前全部业务运行状态。

- `/skill-assets` API
  - 适合导出/导入 skill 级资产包。
  - 不能替代 external API、租户、模型注册表、系统运行配置的 seed。

## 关键阻断：现有 seed 脚本覆盖不完整

只读核对后，`scripts/export_seed.py` 当前主要导出：

- `skills`
- 最新 published `skill_versions` 的一部分字段
- `skill_market_listings`
- `skill_installs`
- `kb_documents`
- `files`
- `skill_kb_bindings`
- `users` 中 admin 用户
- `departments`
- `system_settings`
- KB 原文件
- `bundle_root_path` 指向的 skill bundle 目录

但当前系统最近依赖的很多关键对象没有完整覆盖或完全未覆盖：

### 必须补齐或明确迁移策略的 DB 数据

1. external facade / 调用方开放配置
   - `external_tenants`
   - `external_api_keys`
   - `external_skill_exposures`
   - `skill_version_external_interfaces`
   - 可选：是否迁移历史 `external_skill_runs`、`external_run_artifacts`。离线新装通常不迁历史 run。

2. skill package / runtime bundle 相关
   - `skill_packages`
   - `skill_versions.package_id`
   - `skill_versions.runtime_adapter`
   - `skill_versions.runtime_status`
   - `skill_versions.runtime_bundle_json`
   - `skill_versions.authoring_bundle_json`
   - `skill_versions.launch_contract_json`
   - `skill_versions.reasoning_schema_json`
   - `skill_versions.method_compile_hash`
   - `skill_versions.snapshot_digest`
   - `skill_versions.snapshot_path`

3. 模型注册表接管
   - `llm_provider`
   - `llm_model_registry`
   - `llm_task_routing`
   - `llm_config_version`
   - `system_settings` 中模型相关设置

4. 规则资产 / 结构化规则
   - `rule_collections`
   - `rule_assets`
   - `rule_asset_sources`
   - `rule_asset_candidate_rows`（如果需要带审核过程）
   - 相关 `files` 及源文件

5. Skill asset 导入导出记录
   - `skill_asset_exports`
   - `skill_asset_imports`
   - 这些记录不是运行必要项，但有助于审计和跨环境追踪。可作为可选迁移项。

6. 其他运行期配置
   - `system_settings` 虽已导出，但要核对是否含 OCR、模型、sandbox、branding、KB parse strategy 等当前生产必需项。
   - 如果 DB 中存在加密字段，必须确认医院环境的 `SETTINGS_ENCRYPTION_KEY` 策略：复用同一密钥，或不迁移密文、到院内重新录入。

### 必须补齐或明确迁移策略的文件资产

1. skill bundle / package 目录
   - `skill_packages.bundle_root_path`
   - `skill_versions.bundle_root_path`
   - `snapshot_path`
   - `runtime_bundle_json` / `authoring_bundle_json` 中引用的文件

2. KB / rule 原文件
   - `files.stored_path`
   - `kb_documents.source_file_id`
   - `rule_asset_sources.source_file_id`

3. storage 中的必要运行资产
   - `bundles/`
   - `uploads/`
   - `skill-assets/` 或 `skill_asset_repo_root` 下的导出包
   - OCR/reranker 本地模型资源，如医院环境不能联网，需要单独确认。

4. 通常不迁移
   - 历史 run 临时产物
   - worker log / pid
   - 本地 `.qdrant-initialized`
   - 外部调用历史 artifact，除非医院明确要求带历史审计数据。

## 执行顺序

### Phase 0：冻结版本与备份

1. 确认远端 `main` SHA：

```bash
git fetch origin main --prune
git rev-parse origin/main
git log -1 --oneline origin/main
```

2. 中间机更新前先备份：

```bash
./scripts/backup.sh
```

或至少做 DB-only + storage 快照，具体按中间机现有部署目录执行。

验收：

- 有可恢复的 DB 备份。
- 有 storage 快照或明确说明哪些文件资产可重新生成。
- 记录当前中间机 release SHA、镜像 tag、数据库时间点。

### Phase 1：更新中间机到远端 main

中间机应走快速部署脚本，而不是医院离线 `deploy.sh`。

典型方式：

```bash
cd /opt/yxdp2-main.new
git fetch origin main --prune
git checkout main
git reset --ff-only origin/main

PYTHON_BIN=python3.9 PREFETCH_RERANKER_MODEL=0 \
  ./scripts/deploy-main-fast.sh \
  --branch main \
  --scope all \
  --backup \
  --migrate-db
```

如果中间机不能直接访问 GitHub，则改用 git bundle：

```bash
PYTHON_BIN=python3.9 PREFETCH_RERANKER_MODEL=0 \
  ./scripts/deploy-main-fast.sh \
  --bundle /tmp/yxdp2-origin-main.bundle \
  --scope all \
  --backup \
  --migrate-db
```

验收：

- `git rev-parse HEAD` 等于目标 SHA。
- `deploy-main-fast.sh` 完成，无 post-deploy check 阻断。
- backend、frontend、worker、external-worker、kb-worker、ocr-adapter 等必需服务正常。
- `external-worker` 必须运行，否则 external API 会停在 accepted。

### Phase 2：业务验收

中间机更新后，至少验收以下业务路径：

1. 医保申诉
   - `insurance_appeal.v2` 老调用方兼容路径。
   - 如存在 `insurance_appeal_0601.v1` 或新 envelope 暴露，也要单独验。
   - 重点回放：7821、9011、11946、7313、9155。

2. PPI-Single点评
   - 重点回放含 840 天疗程的处方。
   - 确认疗程字段能被识别并影响结果。

3. 病历质控0519
   - external API 连续多次调用。
   - 关注最近失败原因是否已消失。
   - 如失败在 OCR/parse_pdf，应单独记录，不误判为 skill 发布问题。

4. 模型路由
   - 如果要“模型注册表接管”，确认：
     - `MODEL_REGISTRY_ENABLED=true` 或预期模式。
     - DB 中 provider/model/task routing 完整。
     - 实际 run trace 不再提示 legacy/env fallback。

验收产物：

- 每个 skill 至少 1 个成功 external run ID。
- 每个重点问题至少 1 条改善证据。
- 失败项必须归因到代码、配置、模型、OCR、数据或调用参数中的一类。

### Phase 3：seed 覆盖差距修复

在确认中间机业务正确后，先不要直接把旧 `export_seed.py` 的产物交给运维。

需要补齐或另写一个 `export_runtime_seed` / `import_runtime_seed`，至少覆盖：

- skills + published skill_versions 的当前完整运行字段
- skill_packages
- skill_version_external_interfaces
- external_tenants
- external_api_keys
- external_skill_exposures
- llm_provider / llm_model_registry / llm_task_routing / llm_config_version
- system_settings
- rule_collections / rule_assets / rule_asset_sources
- files / kb_documents / skill_kb_bindings
- 必要的 storage 文件 manifest

导入策略要明确：

- 新院内环境是否保留中间机 external API token？
  - 如果保留，只能迁移 `external_api_keys.key_hash`，因为明文 key 不可恢复；调用方必须继续使用原 key。
  - 如果不保留，院内环境需重新生成 token 并交付调用方。

- 模型注册表密钥是否迁移？
  - 如果迁移密文，必须复用兼容的 `SETTINGS_ENCRYPTION_KEY`。
  - 如果不迁移密文，院内环境通过 admin UI 或 seed 后置脚本重新配置 provider key。

- Qdrant 向量是否迁移？
  - 推荐不迁移 Qdrant 数据，目标环境导入 KB/rule 后重建索引。
  - 如果 KB 很大且无重建窗口，再考虑 Qdrant snapshot。

### Phase 3A：建议的脚本改造清单

建议不要继续在旧脚本上小修小补，而是保留旧 `export_seed.py` / `import_seed.py` 作为历史简版，新建一组运行时 seed 脚本，避免旧语义被误用：

- `scripts/export_runtime_seed.py`
- `scripts/import_runtime_seed.py`
- `scripts/validate_runtime_seed.py`
- 共享实现：`scripts/runtime_seed_lib.py`
- 可选：`scripts/external_business_smoke.py`

#### `export_runtime_seed.py`

职责：

1. 导出 DB manifest：
   - `skills`
   - 当前 published `skill_versions` 的完整运行字段
   - `skill_packages`
   - `skill_market_listings`
   - `skill_installs`
   - `skill_version_external_interfaces`
   - `external_tenants`
   - `external_skill_exposures`
   - `external_api_keys`（按策略导出 hash，不导出明文）
   - `llm_provider`
   - `llm_model_registry`
   - `llm_task_routing`
   - `llm_config_version`
   - `system_settings`
   - `rule_collections`
   - `rule_assets`
   - `rule_asset_sources`
   - `kb_documents`
   - `skill_kb_bindings`
   - 必要 `files`

2. 生成文件资产 manifest：
   - 以 `storage_key` 为主键记录相对路径。
   - 记录 `sha256`、size、来源表/字段。
   - 对 `stored_path` 只作为 legacy fallback。
   - 不全量打包 run artifacts。

3. 打包文件：
   - KB 原文件。
   - rule/source 引用文件。
   - skill bundle / package bundle。
   - skill snapshot。
   - `system_settings` 引用的 branding 等文件。

4. 输出 redacted 配置摘要：
   - 当前中间机关键 env 开关。
   - 不输出明文密钥。
   - 标注院内必须人工填写的变量，例如 `LLM_API_KEY`、`EMBEDDING_API_KEY`、`SETTINGS_ENCRYPTION_KEY`、OCR token。

#### `import_runtime_seed.py`

职责：

1. 先校验包完整性：
   - manifest JSON schema。
   - 所有文件存在且 hash 匹配。
   - FK 闭包完整。
   - 目标 DB schema 满足最低版本。

2. 按依赖顺序导入：
   - departments / users
   - files + physical assets
   - system_settings
   - skill_packages
   - skills
   - skill_versions
   - listings / installs
   - external interfaces
   - tenants / exposures / keys
   - model registry
   - rule assets
   - KB documents / bindings

3. 正确处理 storage：
   - 恢复 `storage_backend/storage_key/storage_status`。
   - 将物理文件放到目标 `STORAGE_ROOT/<storage_key>`。
   - 重新计算/校验 `stored_path` 为目标环境路径。
   - 避免触发 `non-virtual files require storage_key`。

4. 明确密钥策略：
   - external API key：
     - `preserve_hash`：迁移 `key_hash/key_prefix`，旧 token 可继续用。
     - `regenerate`：不迁 hash，导入后生成新 token 并输出一次性明文。
   - LLM provider key：
     - `preserve_cipher`：要求复用兼容 `SETTINGS_ENCRYPTION_KEY`。
     - `skeleton`：导入 provider/model/route，但 provider 先 disabled，院内重新录入 key 后启用。

5. 导入后写一份 report：
   - 导入了哪些表、多少行。
   - 跳过了哪些历史数据。
   - 哪些密钥需要人工配置。
   - 哪些服务需要重启。

#### `validate_runtime_seed.py`

职责：

1. 在源环境运行：
   - 确认所有 DB 引用的文件存在。
   - 确认 ready skill bundle 路径存在且非空。
   - 确认 external exposure 指向的 skill_version 存在且 ready。
   - 确认 model registry 默认模型和任务路由存在。

2. 在目标环境导入后运行：
   - `validate-bundles.sh`
   - `post-deploy-check.sh`
   - DB readiness SQL：
     - 核心 skill published/ready。
     - external exposures active。
     - model registry active。
     - KB/rule assets count 匹配。
     - storage file hash 匹配。

#### 当前实现状态

已新增第一版运行时 seed 脚本：

- `scripts/runtime_seed_lib.py`
- `scripts/export_runtime_seed.py`
- `scripts/import_runtime_seed.py`
- `scripts/validate_runtime_seed.py`

当前支持：

- DB manifest 导出/导入/校验。
- storage file / bundle file 打包与 sha256 校验。
- 新版 `files.storage_key` / `storage_backend` / `storage_status` 导入。
- KB 范围策略：
  - 默认 `--kb-scope system`：只导出 system / rule 引用 KB，避免把 personal/user 历史上传和 PHI 默认带进医院 seed。
  - 可选 `--kb-scope all`：全量迁移 KB。
- external key 策略：
  - `--external-key-mode preserve_hash`
  - `--external-key-mode metadata_only`
- LLM provider key 策略：
  - `--llm-key-mode preserve_cipher`
  - `--llm-key-mode skeleton`
- `--strict-assets`：存在缺失文件或 bundle 时阻断导出。
- `import_runtime_seed.py --dry-run --force`：目标库预检，不复制资产、不提交。

### Phase 3C：中间机脚本 smoke 结果

在中间机 backend 容器中临时运行新增脚本，未写 DB。

导出命令：

```bash
PYTHONPATH=/app python /tmp/export_runtime_seed.py \
  --output-dir /tmp \
  --package-name runtime-seed-smoke.tar.gz \
  --llm-key-mode skeleton \
  --external-key-mode preserve_hash \
  --latest-published-only \
  --kb-scope system
```

结果：

```text
package: /tmp/runtime-seed-smoke.tar.gz
size: 18M
```

包校验：

```text
ok: true
asset_count: 738
missing_assets: []
mismatched_assets: []
warnings: 46
```

表记录数：

| 表 | 导出行数 |
|---|---:|
| `departments` | 4 |
| `users` | 6 |
| `files` | 38 |
| `system_settings` | 8 |
| `skills` | 375 |
| `skill_packages` | 7 |
| `skill_versions` | 120 |
| `skill_market_listings` | 53 |
| `skill_installs` | 33 |
| `skill_version_external_interfaces` | 6 |
| `external_tenants` | 5 |
| `external_api_keys` | 22 |
| `external_skill_exposures` | 15 |
| `llm_provider` | 1 |
| `llm_model_registry` | 2 |
| `llm_task_routing` | 10 |
| `llm_config_version` | 1 |
| `rule_collections` | 3 |
| `rule_assets` | 93 |
| `kb_documents` | 40 |
| `rule_asset_sources` | 96 |
| `skill_kb_bindings` | 57 |

`--strict-assets` 验证：

```text
runtime seed export blocked by missing assets
```

这是预期行为，说明 strict 模式可以把中间机 DB 中引用但物理文件已缺失的资产作为交付阻断。

导入 dry-run：

```bash
PYTHONPATH=/app python /tmp/import_runtime_seed.py \
  --package /tmp/runtime-seed-smoke.tar.gz \
  --dry-run \
  --force
```

结果：

```text
ok: true
dry_run: true
copied_assets: 0
tables checked: 22
warnings: 46
```

结论：

- 新 runtime seed 脚本第一版能在中间机真实库上导出、校验、导入 dry-run。
- 默认 `--kb-scope system` 已排除 personal/user KB 历史上传，避免把用户临时资料和 PHI 默认带入医院 seed。
- 当前剩余阻断不是脚本语法，而是中间机 system/rule 相关 DB 记录仍引用了缺失的 KB/source 文件。
- 正式交付前应先处理这 46 个 warning；其中缺失文件报告进一步归并出 35 条 `files` 记录：
  - 1 个为 `llm_provider` skeleton 提醒：院内需要重新录入 provider key，或改用 `--llm-key-mode preserve_cipher` 并安全交接 `SETTINGS_ENCRYPTION_KEY`。
  - 45 个为缺失文件/源文件 warning，对应 35 条 `files` 记录；如果是废弃系统 KB，应清理或从 runtime seed 范围排除；如果仍要交付，应补齐 storage 物理文件。
  - 正式交付建议使用 `--strict-assets`，让缺失资产直接失败。

### Phase 3D：缺失资产归因

首次全量 KB 范围导出时，缺失文件 warning 为 86 个具体 `file_id`，拆分如下：

- 32 个 active / success / searchable。
- 54 个 deleted / success / searchable。

其中大量是 personal/user 历史上传，不适合默认进入医院离线包。改为默认 `--kb-scope system` 后：

- 个人/临时 KB 被排除。
- `files` 从 70 降到 38。
- `kb_documents` 从 72 降到 40。
- 缺失文件 warning 降到 45 个。

剩余缺失资产主要来源：

- system KB/rule trace 仍引用已删除源文件。
- 少量 active system KB 源文件缺失，例如病历质控相关规则文档。

这部分应作为中间机数据治理问题处理，不能靠导出脚本“静默假装存在”。

已生成缺失资产报告：

- Markdown: `tasks/runtime-seed-missing-assets-report-2026-06-08.md`
- JSON: `tasks/runtime-seed-missing-assets-report-2026-06-08.json`

最新报告摘要：

- 缺失 file 行：35
- lifecycle：
  - active: 3
  - deleted: 32
- KB tier：
  - system: 35
- skill 绑定：
  - bound: 32
  - unbound: 3
- rule 引用：
  - rule_ref: 2
  - no_rule_ref: 33

优先处理项：

1. `卫健委2025病历质控规范.md`
   - active / system / missing
   - 绑定 7 个病历质控相关 skill
   - 被 80 条 rule asset source 引用
   - 建议：必须补齐源文件；除非明确放弃相关病历质控规则资产，否则不能清理。

2. `病历内涵质控规则.md`
   - active / system / missing
   - 绑定 7 个病历质控相关 skill
   - 被 5 条 rule asset source 引用
   - 建议：必须补齐源文件；除非明确放弃相关病历质控规则资产，否则不能清理。

3. `A病历.pdf`
   - active / system / missing
   - 当前未绑定 skill，未被 rule 引用
   - 建议：若只是测试/样例 KB，应从 seed 范围排除或清理；若医院需要样例数据，再补齐源文件。

4. 32 个 deleted / system KB
   - 多数仍绑定 `网安法规问答`
   - 建议：如果 `网安法规问答` 不在本次医院交付范围，应把这些 deleted KB 从 runtime seed 范围排除并清理绑定；如果要交付该 skill，应恢复源文件并改回 active。

### Phase 3E：资产恢复与二次 seed smoke（2026-06-08）

已按“只修复确定缺失、且能哈希校验的运行资产”的原则，在中间机恢复两个 active / system / rule 引用源文件，未修改数据库：

| file_id | 文件 | 恢复目标 | sha256 |
|---|---|---|---|
| `d36638a9-8aea-4870-819c-ed957a8513e5` | `卫健委2025病历质控规范.md` | `/var/yxdp2/storage/uploads/d36638a9-8aea-4870-819c-ed957a8513e5.md` | `642b50ebd0a93160c92a01193b89eb7d5e95ec93ef114ae4643e0e87eabc81b5` |
| `782b9745-996f-4d70-b040-134c79b48fb9` | `病历内涵质控规则.md` | `/var/yxdp2/storage/uploads/782b9745-996f-4d70-b040-134c79b48fb9.md` | `a674f20ebe678fa82e9dd44cfff4fe5350ab6b009edade2945b162aa60829fcc` |

来源文件均来自当前中间机代码目录 `/opt/yxdp2-main.new`，且与本机候选文件哈希一致：

- `/opt/yxdp2-main.new/docs/病历导出/卫健委2025病历质控规范.md`
- `/opt/yxdp2-main.new/docs/shengli/病历内涵质控规则.md`

恢复后重新在中间机 backend 容器中导出 smoke seed：

```bash
PYTHONPATH=/app python /tmp/export_runtime_seed.py \
  --output-dir /tmp \
  --package-name runtime-seed-smoke-after-restore.tar.gz \
  --llm-key-mode skeleton \
  --external-key-mode preserve_hash \
  --latest-published-only \
  --kb-scope system
```

二次校验结果：

```text
package: /tmp/runtime-seed-smoke-after-restore.tar.gz
validate ok: true
missing_assets: 0
mismatched_assets: 0
warnings: 44
```

恢复后的缺失资产报告：

- Markdown: `tasks/runtime-seed-missing-assets-after-restore-2026-06-08.md`
- JSON: `tasks/runtime-seed-missing-assets-after-restore-2026-06-08.json`

恢复后缺失 `files` 记录收敛为 33 条：

- active: 1
- deleted: 32
- bound: 30
- unbound: 3
- rule_ref: 0

剩余 1 个 active 缺失为 `A病历.pdf`：

- 未绑定 skill。
- 未被 rule 引用。
- 当前未找到源文件。
- 不建议为离线交付伪造或用其他文件替代。

剩余 32 个 deleted / system KB 多数仍绑定 `网安法规问答`，但没有 rule 引用。正式交付前有两种处理方式：

1. 若本次医院不交付 `网安法规问答`，应从 runtime seed 范围排除 deleted KB 和未绑定样本，保留当前核心医疗业务资产。
2. 若本次医院要交付 `网安法规问答`，必须恢复这些 deleted KB 源文件，或先做数据治理后再导出。

当前结论：

- 病历质控相关的两个关键规则源文件已恢复，且哈希匹配。
- 当前 smoke seed 包自身是完整的，`validate_runtime_seed.py` 已确认包内资产无缺失。
- 正式 release seed 建议继续使用：
  - `--external-key-mode preserve_hash`
  - `--llm-key-mode skeleton`
  - `--kb-scope system-bound`
  - `--strict-assets`

### Phase 3F：正式交付口径 runtime seed strict 验证（2026-06-08）

已在 `export_runtime_seed.py` 增加医院交付口径：

- `--kb-scope system-bound`
  - 只导出非 deleted 的 system KB。
  - 且 KB 必须被当前导出的 skill 绑定，或被 rule asset 引用。
  - 用于排除 `A病历.pdf` 这类未绑定样本，以及 `网安法规问答` 的 deleted KB 残留。
- `--include-deleted-kb`
  - 默认关闭。
  - 只有明确要迁移 deleted KB 历史时才开启。
- 对历史本机绝对 repo 路径增加重定位：
  - 例如 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/...` 可在容器中映射到 `/app/...`。
- 对 bundle 资产 strict 规则做了收口：
  - ready runtime bundle 必须存在。
  - 非 ready / 历史草稿 bundle 不作为医院运行 strict 阻断。
  - `snapshot_path` 作为审计辅助，存在则打包；缺失时不阻断运行时 seed。

正式口径导出命令：

```bash
PYTHONPATH=/app python /tmp/export_runtime_seed.py \
  --output-dir /tmp \
  --package-name runtime-seed-system-bound-strict.tar.gz \
  --llm-key-mode skeleton \
  --external-key-mode preserve_hash \
  --latest-published-only \
  --kb-scope system-bound \
  --strict-assets
```

正式口径结果：

```text
package: /tmp/runtime-seed-system-bound-strict.tar.gz
size: 18M
validate ok: true
asset_count: 740
missing_assets: 0
mismatched_assets: 0
warnings: 1
```

唯一 warning：

```text
llm_provider exported in skeleton mode; provider keys must be re-entered after import
```

正式口径导出表数量：

| 表 | 行数 |
|---|---:|
| `departments` | 4 |
| `users` | 6 |
| `files` | 5 |
| `system_settings` | 8 |
| `skills` | 375 |
| `skill_packages` | 7 |
| `skill_versions` | 120 |
| `skill_market_listings` | 53 |
| `skill_installs` | 33 |
| `skill_version_external_interfaces` | 6 |
| `external_tenants` | 5 |
| `external_api_keys` | 22 |
| `external_skill_exposures` | 15 |
| `llm_provider` | 1 |
| `llm_model_registry` | 2 |
| `llm_task_routing` | 10 |
| `llm_config_version` | 1 |
| `rule_collections` | 3 |
| `rule_assets` | 93 |
| `kb_documents` | 7 |
| `rule_asset_sources` | 96 |
| `skill_kb_bindings` | 27 |

导入 dry-run 结果：

```text
ok: true
dry_run: true
copied_assets: 0
warnings: 1
```

校验证据文件：

- `tasks/runtime-seed-system-bound-validate-2026-06-08.json`
- `tasks/runtime-seed-system-bound-import-dry-run-2026-06-08.json`

结论：

- “沿用当前 external API token”的交付策略已落实为 `preserve_hash`。
- “院内重新录入模型 provider key”的交付策略已落实为 `skeleton`。
- 医院交付口径 runtime seed 已能 strict 导出、校验、导入 dry-run。
- 下一步可以生成正式 release 包，并做干净环境离线演练。

#### `external_business_smoke.py`

职责：

1. read-only readiness 模式：
   - 不创建 run。
   - 不旋转 key。
   - 只检查 exposure、版本、adapter、bundle、active key 数量、worker 健康。

2. real-run 模式：
   - 必须显式传入 token。
   - 必须显式传入样本文件。
   - 创建真实 run，等待终态，输出 run ID 和关键业务断言。

3. 支持三个核心 skill：
   - 医保申诉
   - PPI-Single点评
   - 病历质控0519

### Phase 3B：需要你确认的两个策略

1. 院内环境是否继续使用中间机已有 external API token？

推荐默认：不迁明文、不展示明文；如调用方需要无感迁移，则迁移 `key_hash/key_prefix`，让原 token 继续有效。否则导入后重新生成院内 token。

当前决定：沿用现在的 external API token，即 runtime seed 采用 `--external-key-mode preserve_hash`。该模式只迁移 `key_hash/key_prefix`，不导出明文 token；调用方继续使用原 token。

2. 院内环境是否复用中间机 `SETTINGS_ENCRYPTION_KEY`？

推荐默认：不把中间机 provider 密文当成通用资产；院内通过 `skeleton` 模式导入模型/路由，provider key 在院内环境重新录入。只有确实要“一键复刻中间机 provider 配置”时，才走 `preserve_cipher` 并安全交接同一加密密钥。

当前决定：院内重新录入模型 provider key，即 runtime seed 采用 `--llm-key-mode skeleton`。该模式保留 provider/model/route 结构，但禁用 provider 并清空密文字段，院内部署后由管理员重新录入 key。

### Phase 4：生成离线交付物

1. release 包：

```bash
PREFETCH_RERANKER_MODEL=0 ./scripts/build.sh ad51dcb8
```

如医院无公网且需要本地 reranker 模型，应额外准备 reranker 离线资产包，或构建时确认模型已经在镜像/目标路径中。

2. runtime seed 包：

使用补齐后的 seed 导出脚本生成。

3. skill asset 包：

使用 `/skill-assets` 或对应服务导出核心 skill 的 release 资产包：

- 医保申诉
- PPI-Single点评
- 病历质控0519
- 其他本次要交付医院的 skill

4. storage/资产 manifest：

生成文件清单，至少包含：

- 相对路径
- sha256
- size
- 来源 DB 表/字段
- 是否必需

### Phase 5：离线演练

在一台干净机器或隔离目录中模拟医院环境：

1. 只使用 release 包安装。
2. 配置 `.env.production`。
3. 导入 runtime seed。
4. 同步 skill/KB/rule/storage 资产。
5. 重建 KB/Qdrant 索引。
6. 跑 post-deploy check。
7. 跑 external API smoke tests。

验收：

- 不访问公网。
- 不依赖 git/pip/npm。
- 三个核心 skill external API 可成功调用。
- 模型路由符合配置。
- OCR 路径符合配置。
- `validate-bundles.sh` / `post-deploy-check.sh` 无阻断项。

### Phase 6：运维交付

交付给运维的目录应包含：

```text
release/
  medai-release-<sha>.tar.gz
seed/
  runtime-seed-<sha>-<date>.tar.gz
assets/
  skill-assets-<sha>-<date>.tar.gz
  storage-assets-<sha>-<date>.tar.gz
config/
  .env.production.template
  .env.production.example.without-secrets
docs/
  DEPLOYMENT.md
  offline-install-runbook.md
  smoke-test-cases.md
manifest/
  RELEASE.json
  seed-manifest.json
  asset-manifest.json
  verification-report.md
```

注意：真实 `.env.production` 中的密钥不应直接写入普通文档。密钥应走运维密钥交接渠道。

## 下一步建议

中间机已更新到最新 `main`，运行时 seed 脚本第一版已能导出、校验和 dry-run 导入，两个病历质控关键规则源文件也已恢复。下一步不再重复做基线盘点，应进入正式交付包收口：

1. 收紧正式 runtime seed 范围：
   - 保留 `--external-key-mode preserve_hash`，沿用当前 external API token。
   - 保留 `--llm-key-mode skeleton`，院内重新录入 provider key。
   - 增加或启用“排除 deleted KB / 未绑定样本 KB”的明确策略，避免 `A病历.pdf` 和 `网安法规问答` deleted 残留阻断正式 strict 包。

2. 生成正式 runtime seed 包并用 `validate_runtime_seed.py` 校验：
   - 包内 `missing_assets=0`。
   - 包内 `mismatched_assets=0`。
   - warning 只允许保留“院内需重新录入模型 key”这类已确认项。

3. 生成代码/镜像 release 包：
   - 使用当前 `ad51dcb8` 对应产物。
   - 明确 OCR、reranker、模型 key、`SETTINGS_ENCRYPTION_KEY` 等院内配置项不写入普通文档。

4. 做一次干净环境离线演练：
   - install/update。
   - import runtime seed。
   - post-deploy check。
   - readiness smoke。
   - 如你确认可以写入数据，再跑医保申诉、PPI-Single点评、病历质控0519 的真实 external API smoke。

5. 形成运维交付目录和验收报告。

仍需单独决策：

- `网安法规问答` 是否属于这次医院交付范围。若不属于，应从正式 seed 范围排除；若属于，必须先恢复其 deleted KB 源文件。
- `A病历.pdf` 是否只是测试样本。当前未绑定、无规则引用，建议不纳入医院交付。
