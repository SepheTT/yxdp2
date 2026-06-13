# Phase 2-4 平台产品化后续计划

日期：2026-06-12
最近修订：2026-06-13
状态：Final（Phase 2 开工冻结版），v5
适用代码基线：`main` 已包含 Phase 1 交付确定性能力，最近确认提交为 `67898f64 chore: add local stack scripts and ocr selfhost guard [skip ci]`

Draft v2 修订摘要：

- 补齐 Phase 2 deployment profile：明确 required/optional external skill 的来源与阻塞语义。
- 补齐 external smoke 写入契约，避免测试 run 污染生产运行记录。
- 补齐 Phase 3 run identity / data-source map，避免只覆盖一条 run 链路。
- 补齐 Phase 4 PR4-0：先重建医保申诉金标来源，再写 runner。
- 补齐统一报告发布契约、最小测试命令、配置复杂度最小清单。
- 加严 `docs/yibao/` 真实数据边界，区分 fixture-only / secure-live / external-smoke 的结果语义。

Draft v3 修订摘要：

- 把 Phase 2 “复用 readiness service”改为“扩展现有 service，不新造并行 readiness”，并明确 external_skill_id 适配层与 8 个新增响应字段。
- 把 smoke 标记固定为 `request_json.client_reference_id` + `idempotency_key`，不依赖不存在的 `run_purpose` 字段。
- 把报告读取从“口头复用”改为 PR2-3 前置抽取共享 report reader，统一 latest、脱敏、损坏/超大文件容错。
- 把 Phase 3 run 诊断改为真实列名与逐列白名单，禁止整列回传高危 JSON/trace/文件名字段。
- 把 Phase 4 金标来源表细化为 `existing-test-harvest` / `needs-new-fixture`，明确 01/03/06 需要新夹具和断言。

Draft v4 修订摘要：

- 补齐 Phase 2 readiness 的 tenant 维度：默认全局 exposure、per-tenant exposure 只 warning、`skill_version_id` 为空时回退最新发布版。
- 把 `token_visibility` 从单值授权真相改为 scope 覆盖的脱敏可见性和计数摘要，真实可调用性仍以 smoke 实测为准。
- 补齐 PR2 报告文件命名验收，确保共享 report reader 能拾取。
- 补齐 Phase 3 OCR 诊断的 active `qc_run` 选择规则，避免把已 superseded 的旧失败当当前结论。
- 明确 Chart-QC smoke 只参考 `chart_qc_flow_validation.py` 的报告格式/PHI 策略，不直接复用其专有逻辑。

Draft v4.1 修订摘要：

- 修正 `qc_run` 当前记录选择规则：按 `is_active = TRUE` 取当前记录，`superseded_by` 只展示替代链。
- 补齐 smoke 幂等 replay 风险：idempotency key 每次唯一，`idempotent_replay=true` 判 `invalid_replay`。
- 补齐 events 表 PHI 边界：`detail/payload_json` 不得原样进入 timeline。
- 补齐 `mode=sandbox` 双标记建议与 Phase 1 report-reader 回归验收。

Final v5 冻结摘要：

- timeline 按 events `seq` 排序，`created_at` 只作为展示字段。
- smoke receipt 在 `invalid_replay` 时记录 `_idempotency_mismatch` / replay warning 的脱敏摘要，方便区分固定 key 复用与 body mismatch。

## 0. 这份文档的定位

这份文档一次性规划 Phase 2、Phase 3、Phase 4，但不建议一次性开发成一个大分支。

推荐执行方式是：

1. 先把 Phase 2 做成独立分支、独立 review、独立合并。
2. Phase 2 稳定后做 Phase 3。
3. Phase 3 稳定后做 Phase 4。
4. 每个 Phase 开工前允许根据当时主干状态收敛细节，但不得突破本文件的范围边界。

这样做的原因很简单：我们要把平台能力补齐，不是再制造一组看起来完整、实际难以验收的大方案。

## 1. Phase 1 后的当前基线

### 1.1 已具备的能力

Phase 1 已经把“中间机/验证机/院内离线交付”从手工经验推进到了可自证的工程流程。当前主干已经具备这些基础：

- 离线交付目录生成：`scripts/prepare_hospital_offline_delivery.sh`
- 离线环境检查：`scripts/hospital-offline-check-env.sh`
- 离线安装/更新：`scripts/hospital-offline-install.sh`
- seed 导入与升级安全前置：`scripts/hospital-offline-import-seed.sh`
- 离线交付目录完整性校验：`scripts/validate_offline_delivery_dir.sh`
- 院内 verify 回执：`scripts/hospital-offline-verify.sh`
- 统一离线报告发布：`scripts/lib/offline-report.sh`
- seed 替换范围审计：`scripts/audit_runtime_seed_replace_scope.py`
- schema 兼容审计：`scripts/audit_offline_schema_compatibility.py`
- 检索索引完整性检查：`scripts/check_retrieval_index_integrity.py`
- 环境有效配置摘要：`scripts/report_effective_offline_config.py`
- 只读离线交付状态 API：`backend/app/api/v1/offline_delivery_status.py`
- skill 模板来源说明：`docs/skill-template-source-of-truth.md`
- 中间机同步策略：`docs/middle-machine-sync-policy.md`
- 院内离线部署 runbook：`docs/hospital-offline-deployment-runbook-2026-06-09.md`

### 1.2 已明确的产品边界

Phase 1 的核心边界继续沿用：

- 优先报告和回执，不急着建表。
- 优先 CLI/JSON/Markdown，不急着做大 UI。
- UI 只做必要的只读入口，不做危险操作按钮。
- 不把离线交付问题扩展成完整配置中心、审批系统、门户或 SDK。
- 不把每个发现的问题都变成平台级通用能力；先看是否服务当前交付闭环。

### 1.3 后续 Phase 的共同原则

Phase 2-4 都必须遵守：

1. 先复用已有服务和脚本，再考虑新增模块。
2. 后端能力如果需要人使用，必须有对应的最小 UI 或明确的运维入口。
3. 所有报告必须遵守敏感信息策略：不输出明文 token、key、password、DSN 密码，只输出是否配置、prefix、hash 或脱敏摘要。
4. 所有业务验证必须能产生可交付的回执文件，而不是只靠终端输出。
5. 真实病例数据不进入仓库；仓库中只保留脱敏断言、合成夹具或安全样本。
6. 每个 Phase 都要明确“不做什么”，防止范围自然膨胀。

### 1.4 统一报告发布契约

Phase 2-4 新增的所有报告都必须遵守 Phase 1 的报告发布方式：

- 脚本本地输出到当前交付目录或指定 `--output`。
- 如运行在院内/验证机部署目录内，则 best-effort 复制到 `${STORAGE_HOST_PATH}/offline-reports/`。
- 目录名必须继续使用 `offline-reports`，不得改成 `reports`。
- Backend/UI 只读取 `offline-reports` 中已发布的副本，不越权读取任意交付目录。
- 最新报告按 `generated_at` 或文件名时间戳选择；若时间不可解析，降级为文件 mtime 并给 warning。
- 损坏 JSON、schema_version 不认识、文件过大时，API 返回可解释 error，不抛栈。
- 报告保留策略沿用 Phase 1：每类最近有限数量即可，不在本计划内做报告归档系统。

Phase 2-4 预计新增报告类型：

| 报告 | schema_version | 阶段 |
| --- | --- | --- |
| External API readiness | `external-api-readiness-report/v1` | Phase 2 |
| External API smoke receipt | `external-api-smoke-receipt/v1` | Phase 2 |
| Effective config | `effective-offline-config-summary/v2` | Phase 3 |
| Run diagnostic | `run-diagnostic-report/v1` | Phase 3 |
| Business regression | `business-regression-report/v1` | Phase 4 |

报告文件命名统一使用 Phase 1 的 `offline-<kind>-report-<timestamp>.json` 风格，例如：

- `offline-external-api-readiness-report-*.json`
- `offline-external-api-smoke-receipt-*.json`
- `offline-effective-config-report-*.json`
- `offline-run-diagnostic-report-*.json`
- `offline-business-regression-report-*.json`

注意：`scripts/lib/offline-report.sh` 只负责报告 envelope、写入和发布契约，不是自动脱敏层。各报告生成脚本必须在写文件前避免写入 secret/PHI；Backend API 的 `_redact` 只能作为第二道防线，不能替代报告脚本自身的敏感信息控制。

### 1.5 共同测试基线

每个 PR 至少要按改动类型覆盖这些测试：

- Shell 脚本：`bash -n <script>`
- Python 脚本：`python3 -m py_compile <script.py>`
- 后端单测：`PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest <test_target> -v`
- 前端入口：`cd frontend && npm run build`
- 报告类脚本：至少提供一个 `--dry-run` 或 fixture 模式，输出 JSON 后用 `python3 -m json.tool` 校验。
- 敏感信息：对报告文件与 API 响应都做 key/token/password 明文 grep 负向测试；涉及 run 诊断和 secure-live 时，还要覆盖住院号、患者姓名、原始文件名等 PHI 模式。

## 2. 总体路线图

| Phase | 名称 | 一句话目标 | 主要对象 |
| --- | --- | --- | --- |
| Phase 2 | 已部署 skill 与 external API 可调用自证 | 证明院内部署后 0519、0603、医保申诉等 API 已开放、配置正确、可被调用 | Skill readiness / External exposure / Smoke receipt |
| Phase 3 | 真实运行解释与诊断 | 能解释“为什么配置了 A 却实际跑 B”“为什么这个 run 失败”“OCR/LLM/worker 到底走了哪条路径” | Effective runtime state / Run diagnostic |
| Phase 4 | 业务回归证明 | 在发布前证明关键 skill 的业务结果没有退化，先从医保申诉 MVP 开始 | Regression pack / Golden assertions / Release proof |

这三个 Phase 的关系：

- Phase 2 回答“是否已经能对外调用”。
- Phase 3 回答“为什么这次调用是这样运行的”。
- Phase 4 回答“这次发布有没有把业务结果改坏”。

## 3. Phase 2 计划：已部署 Skill 与 External API 可调用自证

### 3.1 背景问题

这次部署验证里，反复出现过这些问题：

- 代码仓库里有 skill 包和发布脚本，但中间机/验证机不一定已经导入、发布、开放 API。
- 用户在 Skill Studio 搜索不到 0603，但仓库里已经有包。
- 调用方到底调用了新接口还是旧接口，需要研发查 DB 或日志。
- API 是否 active、token 是否可见、runtime/bundle 是否 ready，没有一个面向运维和调用方的统一自证结果。
- 目前 `hospital-offline-verify.sh` 已能检查一部分状态，但还不是一个完整的“可调用证明”。

Phase 2 要解决的不是“自动发布一切”，而是：部署完成后，平台能清楚证明哪些 skill 已经可调用、哪些还缺哪一步。

### 3.2 目标

Phase 2 完成后，运维或研发应该能用一个命令和一个只读页面确认：

- `病历质控0519` 是否已发布为 `chart_qc_0519.v1`
- `病历质控0603` 是否已发布为 `chart_qc_0603.v1`
- `医保申诉` 是否已发布为 `insurance_appeal.v2`
- 每个 external skill 的 exposure 是否 active
- exposure contract 是否存在
- runtime adapter/status/bundle 是否 ready
- token 是否存在且可被识别，但不暴露明文 token
- 是否可以选择性跑一次真实 external API smoke
- smoke 的结果是否能作为交付回执保存

### 3.3 现有基础

优先复用这些代码：

- `backend/app/services/external_skill_exposure_readiness_service.py`
- `backend/app/services/external_skill_facade_service.py`
- `backend/app/services/external_skill_exposure_admin_service.py`
- `backend/app/api/v1/external.py`
- `backend/app/api/v1/external_admin.py`
- `scripts/hospital-offline-verify.sh`
- `scripts/publish_chart_qc_0519_skill.py`
- `scripts/publish_chart_qc_0603_skill.py`
- `scripts/publish_yibao_appeal_skill.py`
- 已有 smoke 类脚本，如 `scripts/smoke-test.sh` 和相关 external/yibao smoke 脚本

### 3.3.1 Deployment profile：required / optional 清单

Phase 2 不允许再靠口头约定判断“缺少某个 external skill 算失败还是跳过”。必须先定义 deployment profile。

建议 profile 来源：

1. 优先读取 `DEPLOYMENT_MANIFEST.json` 中的 expected external skill 清单。
2. 如 manifest 尚未包含完整字段，PR2-0 先补一个显式配置文件或脚本内默认 profile。
3. CLI、API、UI 都只消费同一份 profile，不各自维护清单。

当前建议默认 profile：

| external_skill_id | skill | requiredness | 缺失时状态 |
| --- | --- | --- | --- |
| `chart_qc_0519.v1` | 病历质控0519 | required | blocker |
| `chart_qc_0603.v1` | 病历质控0603 | required | blocker |
| `insurance_appeal.v2` | 医保申诉 | profile-dependent | required 时 blocker；optional 时 skipped/warning |

`insurance_appeal.v2` 不能在文档里默认既是 required 又是 optional。院内首发如果明确包含医保申诉，就把它放入 required；如果某个院内部署只交付病历质控，则它必须显示为 optional/skipped，不能阻断 verify。

### 3.4 交付物

#### 3.4.1 Readiness 报告

新增或增强一个报告，建议命名为：

- `external-api-readiness-report/v1`

报告至少包含：

```json
{
  "schema_version": "external-api-readiness-report/v1",
  "ok": true,
  "generated_at": "2026-06-12T00:00:00+08:00",
  "environment": {
    "deployment_profile": "hospital-core-qc",
    "deployment_source_commit": "...",
    "api_base_hint": "http://<hospital-host>/api/v1"
  },
  "skills": [
    {
      "display_name": "病历质控0603",
      "skill_code": "chart_qc_0603",
      "expected_external_skill_id": "chart_qc_0603.v1",
      "requiredness": "required",
      "published": true,
      "published_version_id": "...",
      "runtime_adapter": "clinical_case",
      "runtime_status": "ready",
      "bundle_status": "ready",
      "exposure_status": "active",
      "contract_status": "ready",
      "token_visibility": "configured",
      "token_scope_summary": {
        "active_key_count": 1,
        "tenant_count": 1
      },
      "blockers": [],
      "next_actions": []
    }
  ],
  "warnings": [],
  "blockers": [],
  "next_actions": []
}
```

注意：

- 字段命名可以在实现前再收敛，但必须保持同类报告的 `ok/warnings/blockers/next_actions` 结构。
- `token_visibility` 只能说明是否存在、hash/prefix 是否匹配，不能输出明文 token。
- Readiness 默认解析 `tenant_id IS NULL` 的全局 exposure。若同一个 `external_skill_id` 同时存在 per-tenant exposure，报告列 warning，不静默任选一条。
- 如果 exposure 的 `skill_version_id` 为空，`published_version_id` 必须回退到 `skills/skill_versions` 中最新已发布版本，而不是返回空导致误判。
- `token_visibility` 不是单租户精确授权证明。全局 readiness 只报告是否存在 active external API key 的 scope 覆盖该 external_skill_id，并用 `token_scope_summary` 给出脱敏计数；真正可调用性仍以 smoke 实测为准。
- `runtime_status` 和 `bundle_status` 的取值必须来自真实代码/DB，不得凭文档猜。

#### 3.4.2 通用 external API smoke runner

新增一个可选 smoke runner，不作为每次 verify 的强制项。

建议脚本：

- `scripts/external_api_smoke.py`

能力：

- 输入 `--base-url`
- 输入 `--external-skill-id`
- 输入 token 来源：环境变量或受控文件
- 支持 `--dry-run`
- 支持 `--timeout`
- 支持 `--output <json>`
- 支持 profile：
  - `chart_qc_0519`
  - `chart_qc_0603`
  - `insurance_appeal`

smoke 的默认策略：

- 不使用真实 PHI 文件。
- Chart-QC smoke 使用小型合成文件或平台内置安全样本。
- 医保申诉 smoke 使用脱敏/合成 payload。
- 如果某 skill 必须依赖真实文件，则 smoke 标为 `manual_required`，不要假装自动化通过。

smoke 的写入契约：

- smoke 会创建真实 run，因此必须能被稳定识别；当前没有已知成功率统计消费方，主要风险是产生可识别的测试记录和记录堆积，而不是污染既有统计口径。
- 所有 smoke submit 必须带固定前缀的 `client_reference_id`，例如 `external-smoke:<profile>:<timestamp>`。
- smoke 优先使用 `mode=sandbox`；如调用方 token 的 allowed_modes 不允许 sandbox，可回退 `mode=production` + `external-smoke:` 前缀，并在 receipt 中记录该降级。
- 所有 smoke submit 必须带每次执行唯一的 idempotency key，建议与 `client_reference_id` 同源生成并包含时间戳/nonce。
- 禁止跨执行复用固定 idempotency key。当前幂等 replay 是 key-only，不比较 body hash；复用固定键会导致后续 smoke 直接重放旧响应而假 pass。
- smoke runner 必须检查 submit 响应中的 `idempotent_replay` 标志；若为 true，该次 smoke 判为 `invalid_replay`，不能算 pass，并在 receipt 中记录 `_idempotency_mismatch` / replay warning 的脱敏摘要。
- 不新增 `run_purpose` 列，也不假设该字段存在；smoke 标记固定写入外部调用 envelope，并随 `request_json.client_reference_id` 持久化。
- Phase 3 诊断识别 smoke 时，只从 `request_json.client_reference_id` 的 `external-smoke:` 前缀与 `idempotency_key` 判断。
- smoke 超时必须尝试取消或标记 `poll_timeout`，不能让调用方误以为业务失败。
- smoke receipt 只记录 run id、状态、耗时、错误码、脱敏摘要，不记录 PHI、token 明文或完整输入。

#### 3.4.3 Backend API

新增一个只读 API，或扩展 Phase 1 的 offline delivery status API。

建议路径之一：

- `GET /api/v1/platform/external-api-readiness`

要求：

- admin-only。
- 只读。
- 不触发发布、不创建 exposure、不生成 token。
- 读取 DB 当前状态 + 最新 readiness 报告。
- 报告文件损坏时返回可解释错误。
- API 响应也要做敏感信息二次遮罩。

#### 3.4.4 Frontend 入口

前端必须跟上，否则 Phase 2 会变成“后端有能力但用户找不到”。

建议入口：

- 复用 `平台配置` 下的离线交付状态页，增加一个 tab 或卡片：`API 可调用状态`

页面只读展示：

- Skill 名称
- External Skill ID
- Published 状态
- Runtime/bundle 状态
- Exposure 状态
- Contract 状态
- Token 可见性
- 最近 smoke 时间与结果
- blockers / next_actions

明确不做：

- 不做“一键开放 API”
- 不做“一键重新发布 skill”
- 不做“一键生成 token”
- 不做真实调用方门户
- 不做 SDK 下载

### 3.5 PR 切分

#### PR2-0：Deployment profile 与 requiredness 收口

范围：

- 定义 Phase 2 readiness 的 profile 来源。
- 明确 required 与 optional external skill 清单。
- 将 `insurance_appeal.v2` 的 requiredness 从文档二义性改成 profile 驱动。

验收：

- 同一份 profile 被 verify/readiness API/UI 使用。
- required 缺失时 blocker，optional 缺失时 skipped/warning。
- profile 中同时保存 `skill_code`、`external_skill_id`、display name，避免后续混淆。

#### PR2-1：Readiness 报告与 CLI

范围：

- 扩展现有 `external_skill_exposure_readiness_service.py`，不新造并行 readiness 服务。
- 在 readiness 响应中 additive 增加报告需要的字段：`published`、`published_version_id`、`runtime_adapter`、`runtime_status`、`bundle_status`、`exposure_status`、`contract_status`、`token_visibility`。
- 增加 `external_skill_id -> skill_id/skill_version_id` 的适配层，来源为 `external_skill_exposures`，使报告能按 deployment profile 的 external_skill_id 清单驱动。
- 适配层默认读取 `tenant_id IS NULL` 的全局 exposure；若发现 per-tenant exposure，也只列 warning 和计数，不静默选择某个租户。
- 当 `external_skill_exposures.skill_version_id` 为空时，回退解析该 skill 的最新已发布 `skill_versions` 作为 `published_version_id`。
- `token_visibility` 按 active external API key 的 scope 是否覆盖 external_skill_id 给出 `configured/missing/unknown` 与脱敏计数；不要把它解释成某个租户 token 的单值真相。
- 增强 `hospital-offline-verify.sh` 或新增脚本生成 `external-api-readiness-report/v1`
- 按 PR2-0 的 deployment profile 生成 expected external skill 清单

验收：

- 本地可生成 JSON 报告
- 缺 exposure 时 blocker 指向明确修复动作
- token 不泄露
- 同一 external_skill_id 在 CLI/API/UI 中解析到同一 published version 与 exposure。
- 若存在 global + per-tenant 多 exposure，报告 warning 且不影响全局 readiness 的确定性。
- 报告文件名遵循 §1.4 的 `offline-<kind>-report-<timestamp>.json` 约定，确保共享 reader 能拾取。

#### PR2-2：通用 external smoke runner

范围：

- 新增 `scripts/external_api_smoke.py`
- 支持 `--dry-run`
- 支持至少一个非 PHI 的 chart-qc 或医保申诉 smoke profile

验收：

- dry-run 不创建 run
- execute 模式输出 smoke receipt
- 失败时能区分 `submit_failed`、`poll_timeout`、`run_failed`、`contract_mismatch`、`invalid_replay`
- smoke receipt 文件名遵循 §1.4 的 `offline-<kind>-report-<timestamp>.json` 约定，确保共享 reader 能拾取。

#### PR2-3：Readiness API

范围：

- 先把 `offline_delivery_status.py` 内联的 report reader 能力抽成共享 helper，至少覆盖 latest 选择、schema/version 识别、损坏 JSON、超大文件、unknown schema 和 `_redact`。
- 新增只读 admin API
- 复用扩展后的 readiness service 与共享 report reader。
- 不建表

验收：

- admin 可访问
- 非 admin 403
- 损坏报告可解释
- 响应不含 key/token 明文
- Phase 2/3/4 新报告不各自复制一套脱敏和 latest 选择逻辑。
- 抽取共享 reader 后，Phase 1 既有 offline delivery status API 的单测和四态 fixture 必须保持全绿。

#### PR2-4：Frontend 只读状态页

范围：

- 在平台配置中增加 `API 可调用状态`
- 展示 readiness + latest smoke receipt

验收：

- 空状态、ready、warning、blocked 四态 fixture
- `npm run build`
- 页面不提供危险操作按钮

#### PR2-5：调用方文档生成/更新

范围：

- 为当前实际 external_skill_id 生成一份“院内调用方接口清单”
- 明确 API base URL 由院内部署地址决定
- 明确各 skill 的 result 结构差异

验收：

- 文档不再混淆 `skill_code`、`external_skill_id`、`package_id`
- 文档明确开放枚举/可选字段解析策略

### 3.6 Phase 2 验收门禁

Phase 2 完成必须满足：

- 本地测试通过。
- Deployment profile 已定稿，且 required/optional 语义在 CLI/API/UI 中一致。
- 验证机或中间机能生成 readiness 报告。
- 至少 0519/0603 两个 chart-qc external skill 在报告中有明确状态。
- `insurance_appeal.v2` 是否阻塞交付完全由 profile requiredness 决定。
- 前端能展示同一份状态。
- smoke runner 至少能对一个安全 profile 完成 submit/poll/result 流程。
- smoke receipt 能与生产 run 区分。
- 所有输出不含明文 token/key/password。

### 3.7 Phase 2 明确不做

- 不做完整 external API 门户。
- 不做调用方自助创建 token。
- 不做 rate limit / scope 强校验。
- 不做自动修复。
- 不做所有 skill 的真实业务 smoke。
- 不做多环境对比面板。

## 4. Phase 3 计划：真实运行解释与诊断

### 4.1 背景问题

这次暴露出一个更深的问题：系统能运行，但不容易解释自己为什么这样运行。

典型问题：

- 用户设置了 DeepSeek，但实际运行还是 MiniMax-M2.7。
- OCR 配置有 backend 与 adapter 两套页数限制，用户不知道哪个生效。
- external run 失败时，需要研发查多张表和 worker 日志。
- yibao finalize、chart-qc OCR、PPI 疗程识别等问题，都需要从 run id 追链路。
- 当前 Phase 1 的 `report_effective_offline_config.py` 只能给环境级静态摘要，不能解释单次 run。

Phase 3 要解决的是“平台能解释真实运行路径”，而不是建一个完整监控平台。

### 4.2 目标

Phase 3 完成后，用户或研发应该能输入一个 run id，得到：

- 这是 external run 还是 internal skill run
- external_run_id 对应的 internal run id
- 使用了哪个 skill/exposure/version
- 实际模型路由是什么
- 为什么没有使用 registry 中设置的模型
- OCR backend 是什么
- OCR 页数上限来自哪里
- worker/finalize/artifact 哪一步失败
- 错误是业务失败、schema mismatch、OCR 失败、LLM 路由问题，还是队列/worker 问题
- 下一步该查什么，而不是只看到 `INTERNAL_RUN_FAILED`

### 4.3 范围拆分

Phase 3 分两层。

#### 4.3.1 环境级 Effective Config

回答：

- 当前环境大概率会走哪个 LLM provider/model
- `MODEL_REGISTRY_ENABLED` 是 `true`、`false` 还是 shadow/legacy
- OCR backend 是哪个
- backend 与 adapter 的 OCR 页数上限是否一致
- embedding provider/model 是什么

这是 Phase 1 `report_effective_offline_config.py` 的扩展，不解释单次 run。

#### 4.3.2 Run 级 Diagnostic

回答：

- 这一次 run 实际走了什么
- 为什么失败
- 哪个阶段失败
- 哪些 artifact 缺失或 schema 不匹配
- 哪些配置与预期不一致

这是 Phase 3 的核心新增能力。

### 4.4 现有基础

优先复用：

- `scripts/report_effective_offline_config.py`
- `backend/app/services/external_skill_facade_service.py`
- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/app/services/general_agent_runtime_service.py`
- `backend/app/services/external_skill_facade_admin_runtime_service.py`
- `backend/app/api/v1/external.py`
- `backend/app/api/v1/offline_delivery_status.py`
- `backend/app/core/model_router.py`
- `backend/app/core/config.py`
- `backend/app/services/ocr_adapter_status_service.py`（若存在或相关 OCR status 逻辑）
- run/event/artifact 相关表与服务

### 4.4.1 Run identity 与数据源解析图

Phase 3 开工前必须先实现并测试 run 身份解析，不能让诊断服务只覆盖单一路径。

解析顺序建议：

1. 输入 run id 后，先判断是否命中 `external_skill_runs.external_run_id`。
2. 如果是 external run：
   - 读取 tenant、external_skill_id、status、`error_json`、created/started/completed 时间。
   - 如 `request_json.client_reference_id` 以 `external-smoke:` 开头，则标记为 smoke run。
   - 通过 `general_runs.external_run_id` 查 deep-agent/general skill 内部 run。
   - 同时通过 `review_runs.external_run_id` 查 clinical/review run。
   - 如果二者都命中，报告 `ambiguous_internal_runs`，并分别列出，不自动吞掉其中一路。
3. 如果不是 external run：
   - 先查 `general_runs.run_id`。
   - 再查 `review_runs.run_id`。
4. 对 general run：
   - 读取 `general_run_events` 的 `seq/event_type/status/label/created_at`、`output_artifacts_json`、`error_stage`、必要的 skill/version 摘要。
   - timeline 按 `seq` 排序，`created_at` 只作为展示字段。
   - 禁止原样返回 `general_run_events.detail` 和 `general_run_events.payload_json`；timeline 只能使用事件类型、状态、label、`created_at` 展示值和派生脱敏摘要。
   - 禁止整列返回 `trace_json`、`workflow_trace_json`、`agent_trace_json`、`missing_facts_raw_json`、`request_json`、`result_json` 等高危 JSON；只能派生阶段名、错误 code/category、artifact 状态、计数和脱敏摘要。
5. 对 review run：
   - 读取 `review_run_events` 的 `seq/event_type/status/label/created_at`、review status、`error_text`、skill/version 信息。
   - timeline 按 `seq` 排序，`created_at` 只作为展示字段。
   - 禁止原样返回 `review_run_events.detail` 和 `review_run_events.payload_json`；timeline 只能使用事件类型、状态、label、`created_at` 展示值和派生脱敏摘要。
   - OCR/parse 信息不假设有直接 OCR 列；通过 `qc_run` 或 `analysis_result_json` 间接解析，并只输出阶段、状态、错误类别、页数/计数等派生字段。
   - `qc_run` 可能是 1:N 且存在重试/替代关系；诊断只取该 `review_run_id` 下 `is_active = TRUE` 的当前 `qc_run`。`superseded_by` 只用于展示替代链，不用于选择当前记录。
   - 禁止整列返回 `analysis_result_json`、`adapter_trace_json`、`original_name` 或任何原始 OCR/病历正文。
6. 对 external artifact：
   - 读取 `external_run_artifacts` 的文件元数据，但默认不读取文件正文。

诊断报告必须显式标记 `run_family`：

- `external_general_run`
- `external_review_run`
- `internal_general_run`
- `internal_review_run`
- `ambiguous`
- `not_found`

这张解析图是 PR3-2 的验收前置。如果不先钉死它，后面的 LLM/OCR/finalize 解释会不断补洞。

### 4.5 交付物

#### 4.5.1 Effective Config Report v2

扩展 Phase 1 的 `effective-offline-config-summary/v1`，建议 schema 升为：

```json
{
  "schema_version": "effective-offline-config-summary/v2",
  "ok": true,
  "llm": {
    "registry_enabled": false,
    "effective_mode": "legacy",
    "default_task_models": {
      "default": "MiniMax-M2.7"
    },
    "warnings": [
      "MODEL_REGISTRY_ENABLED is not true; registry settings will not take over runtime routing."
    ]
  },
  "ocr": {
    "backend": "mineru_selfhost",
    "backend_max_pages": 100,
    "adapter_max_pages": 100,
    "status": "consistent"
  },
  "embedding": {
    "provider": "configured",
    "model": "..."
  },
  "blockers": [],
  "next_actions": []
}
```

注意：

- 不输出 key 明文。
- 不为了这个报告新建配置中心。
- 不解释某一次 run，某一次 run 放在 diagnostic report。

#### 4.5.2 Run Diagnostic Report

建议 schema：

```json
{
  "schema_version": "run-diagnostic-report/v1",
  "ok": false,
  "input": {
    "run_id": "...",
    "run_id_type": "external_run_id"
  },
  "resolved_identity": {
    "external_run_id": "...",
    "internal_run_id": "...",
    "skill_code": "...",
    "external_skill_id": "...",
    "tenant": "..."
  },
  "timeline": [
    {
      "stage": "submitted",
      "at": "..."
    },
    {
      "stage": "finalize",
      "at": "...",
      "status": "failed",
      "message": "..."
    }
  ],
  "runtime": {
    "llm_model": "...",
    "llm_route_source": "legacy_default",
    "ocr_backend": "...",
    "worker": "..."
  },
  "artifacts": [
    {
      "path": "/output/yibao_appeal_result.json",
      "status": "missing"
    }
  ],
  "diagnosis": {
    "category": "finalize_failed",
    "summary": "yibao appeal finalize failed while assembling comprehensive report",
    "blockers": [
      "policy_basis item was string but assembler expected object"
    ],
    "next_actions": [
      "Inspect audit_result.json policy_basis shape for this run."
    ]
  }
}
```

#### 4.5.3 Backend API

建议路径：

- `GET /api/v1/platform/runtime-diagnostics/{run_id}`

或：

- `POST /api/v1/platform/runtime-diagnostics/resolve`

要求：

- admin-only。
- 只读。
- 支持 external_run_id 和 internal run id。
- 不重新执行 run。
- 不修复 run。
- 不读取或返回 PHI 正文，只返回阶段、配置、artifact 状态和脱敏错误摘要。
- 不返回上述高危 JSON/trace/original filename 字段的原值。

#### 4.5.4 Frontend 入口

选定入口：

- Phase 3 首版放在 `平台配置 / 运行诊断`。
- 现有 skill run / external run 详情页只预留后续链接位，不在 Phase 3 首版内同时改两个页面。

最小 UI：

- 一个输入框：run id
- 一个结果面板：身份解析、时间线、运行配置、失败阶段、下一步动作
- 一个“复制诊断 JSON”按钮可以考虑，但不能加入“重跑/修复/删除”等操作

### 4.6 PR 切分

#### PR3-1：Effective Config v2

范围：

- 将 `report_effective_offline_config.py` 中可复用逻辑沉淀为模块或保持脚本增强。
- 覆盖 LLM/OCR/embedding 三类。
- 输出 JSON + Markdown。

验收：

- 能清楚解释 `MODEL_REGISTRY_ENABLED != true` 时为什么真实运行走 legacy。
- 能清楚解释 OCR backend 与 adapter 页数限制。

#### PR3-2：Run ID 解析与诊断核心

范围：

- 输入 external_run_id/internal run id。
- 解析外部 run、内部 run、skill、tenant、exposure。
- 汇总 run status、error、artifact、events。
- 按 4.4.1 的解析顺序输出 `run_family`，并处理 ambiguous/not_found。

验收：

- 找不到 run 时返回 `not_found`，不抛栈。
- external run 能追到 internal run。
- external run 同时命中 general/review 时返回 `ambiguous`，不静默偏向其中一路。
- error 摘要脱敏。
- 使用真实列名：external 使用 `error_json`，review 使用 `error_text`，general 使用 `error_stage`。
- review OCR/parse 诊断取 `is_active = TRUE` 的当前 `qc_run`，不得返回已被取代的旧失败作为当前结论；`superseded_by` 仅用于展示替代链。
- 高危列不得整列返回：`trace_json`、`workflow_trace_json`、`agent_trace_json`、`missing_facts_raw_json`、`request_json`、`result_json`、`analysis_result_json`、`adapter_trace_json`、`original_name`。
- events 自由文本不得原样返回：`general_run_events.detail/payload_json`、`review_run_events.detail/payload_json` 只能生成脱敏摘要。
- timeline 必须按 events `seq` 排序，`created_at` 只展示不排序。
- 负向测试不只 grep token/key，也要覆盖住院号、患者姓名、原始文件名等 PHI 模式。
- 负向测试必须包含带 PHI 的假 event detail/payload_json，断言 timeline 不外泄。

#### PR3-3：LLM/OCR/worker 运行路径解释

范围：

- 加入模型路由解释。
- 加入 OCR 配置解释。
- 加入 worker/finalize 阶段判断。

验收：

- 能解释“设置 DeepSeek 但实际 MiniMax”的环境级原因。
- 能解释 OCR 页数截断风险。
- review run 的 OCR/parse 解释来自 `is_active = TRUE` 的当前 `qc_run` 或 `analysis_result_json` 的派生摘要，不要求也不假设存在直接 OCR 列。
- 能把 finalize/artifact/schema mismatch 类错误归类。

#### PR3-4：Frontend 只读诊断入口

范围：

- 增加一个只读诊断页面或嵌入现有页面。
- 支持 run id 查询。

验收：

- 空状态、not found、success、failed、partial 五态。
- 不显示 PHI 正文。
- 不显示 key/token。
- 无危险操作按钮。

#### PR3-5：Runbook 与案例回放

范围：

- 文档化常见诊断类型：
  - model route not taken
  - OCR failed
  - finalize failed
  - result artifact missing
  - schema mismatch
  - worker not running

验收：

- 运维可以按 run id 生成诊断报告并发给研发。

### 4.7 Phase 3 验收门禁

Phase 3 完成必须满足：

- 能生成环境级 effective config report。
- 能对至少三类 run 做诊断：
  - successful run
  - external failed run
  - artifact/finalize failed run
- 能区分 general run、review run、external run、not_found、ambiguous。
- 能解释 LLM legacy/registry 的实际接管状态。
- 能解释 OCR backend/page cap。
- 前端有入口。
- 不输出 PHI 正文、key、token。

### 4.8 Phase 3 明确不做

- 不做生产监控告警。
- 不做完整 tracing 系统。
- 不做自动修复。
- 不做一键重跑。
- 不做队列管理控制台。
- 不做多环境对比大屏。

## 5. Phase 4 计划：业务回归证明

### 5.1 背景问题

这次医保申诉、PPI、Chart-QC 的连续修复暴露出一个平台级问题：我们经常能修一个案例，但缺少发布前证明“没有把其他案例改坏”的机制。

典型问题：

- 医保申诉修了 suggested_argument，又出现结论错误。
- 修了药品禁用依据，又影响 support_status。
- 修了多项目拆分，又需要验证净额/冲销/次数上限没有回退。
- PPI 更新后 840 天疗程识别退化。
- Chart-QC 0519 多次失败时，需要区分 skill 逻辑、OCR、并发、publish 状态。

Phase 4 要做的是“业务回归证明”，不是立刻上完整治理平台。

### 5.2 MVP 范围

Phase 4 MVP 只做一个主 skill：

- `医保申诉` / `insurance_appeal.v2`

原因：

- 它近期暴露的问题最多。
- 它有确定性 assembler/validator/finalize 链路。
- 已经有多轮案例分析与修复经验。
- 适合验证“断言矩阵 + 回归 runner + 发布回执”的模式。

Chart-QC 0519/0603 做 smoke 级验证，不在 Phase 4 MVP 建完整金标体系。

PPI 暂不进入 Phase 4 MVP，除非先补齐可脱敏回归样本和明确断言。

### 5.3 现有基础

优先复用：

- 已提交的医保申诉 skill 模板、脚本和测试。
- 历史任务文档只作为线索，不作为金标来源；如果某个旧计划文件不存在，不能用记忆补写金标。
- `backend/app/qc_regression/llm_replay.py`
- `scripts/run_micro_regression.sh` 仅参考报告格式和执行分层，不直接复用为 yibao runner。
- 医保申诉 skill 模板与脚本
- `scripts/publish_yibao_appeal_skill.py`
- 现有 `backend/tests/fixtures/`
- `docs/yibao/` 下真实数据仅可在安全环境使用，不得复制进交付回归包

### 5.4 数据与 PHI 策略

必须遵守：

- 真实住院号、真实患者信息、真实病历内容不进入新的 tasks 回归包。
- 仓库内使用 `case-yibao-01`、`case-yibao-02` 这样的脱敏编号。
- 断言描述只保留业务结构，不保留可识别 PHI。
- 真实数据回放只允许在开发机/中间机/验证机等受控环境执行。
- 回归报告可记录脱敏 case alias、断言项、实际结果、差异摘要。
- Runner 默认不得扫描 `docs/yibao/`。只有显式传入 `--secure-live-root <path>` 时才允许读取真实 sqlite/db/通知文件。
- secure-live 报告和日志不得输出真实路径、真实文件名、住院号、患者姓名、原始通知全文，只能输出 case alias 与脱敏断言结果。

### 5.4.1 金标来源重建前置要求

Phase 4 不允许直接开写 runner。必须先做 PR4-0，把医保申诉金标来源重新落到文档和断言矩阵中。

范围：

- 梳理已暴露问题类型与对应 case alias。
- 标注每条断言的来源：现有单测、现有 skill 脚本行为、历史任务文档、或 secure-live 回放。
- 标注每条 case 的来源状态：`existing-test-harvest`、`needs-new-fixture`、`secure-live-only`。
- 明确真实样本映射由谁保管，映射表不得入仓。
- 明确哪些断言能在 fixture-only 中验证，哪些只能在 secure-live 中验证。

验收：

- 每个 case alias 至少有一个明确来源。
- `needs-new-fixture` 的 case 必须用 `backend/tests/fixtures/` 的工厂或等价合成夹具新增确定性测试，不能把历史讨论当作可执行金标。
- 每条断言都有“为什么要断言它”的说明。
- 没有任何真实住院号或患者信息进入新文件。
- PR4-0 完成前，不启动 PR4-2 runner 实现。

### 5.5 Golden Assertion Matrix

新增一个脱敏断言矩阵，建议路径：

- `tasks/regression/yibao-appeal/golden-assertions-v1.md`
- `tasks/regression/yibao-appeal/golden-assertions-v1.json`

断言矩阵至少覆盖这些问题类型：

| Case alias | 问题类型 | 来源状态 | 必须断言 |
| --- | --- | --- | --- |
| `case-yibao-01` | 多项目拆分 | `needs-new-fixture` | 不得把多个项目拼成单字符串导致假 not_found |
| `case-yibao-02` | 净额/冲销 | `existing-test-harvest` | 必须体现全额冲销/净额为 0，不能只按正向收费判定 |
| `case-yibao-03` | 次数上限依据 | `needs-new-fixture` | 可体现“6 次事实成立，但缺少上限 5 次政策依据” |
| `case-yibao-04` | 药品儿童禁用依据 | `existing-test-harvest` | 无说明书/政策依据时不得直接认可违规判定 |
| `case-yibao-05` | suggested_argument | `existing-test-harvest` | 非 insufficient_info 时建议论点或材料建议不得空泛 |
| `case-yibao-06` | schema/finalize | `needs-new-fixture` | policy_basis 等字段形态异常不得导致 finalize 崩溃 |

每个断言应包含：

- 输入类型：notice text / structured sqlite / audit_result fixture / external result fixture
- 期望 `support_status`
- 必须出现的 reasoning 片段
- 禁止出现的错误 reasoning
- 必须存在的 evidence 类型
- 必须存在的 `next_action` / `required_materials` / `risk_note`
- 允许的 warnings

### 5.6 回归 Runner

新增或扩展 runner，建议：

- `scripts/run_yibao_appeal_regression.py`

支持模式：

1. `--fixture-only`
   - 使用脱敏 fixture
   - 跑确定性 assembler/validator/reconciliation 单元
   - 不调用 LLM
   - 不需要真实 ENC sqlite

2. `--secure-live`
   - 在受控环境读取真实数据路径
   - 不把真实内容写入仓库
   - 输出脱敏报告

3. `--external-smoke`
   - 可选，走 external API
   - 使用测试 token
   - 输出 run id 与结果摘要

报告格式：

```json
{
  "schema_version": "business-regression-report/v1",
  "skill": "insurance_appeal",
  "ok": false,
  "result_layers": {
    "deterministic_fixture": "failed",
    "secure_live_replay": "not_run",
    "external_smoke": "not_run"
  },
  "cases": [
    {
      "case_alias": "case-yibao-03",
      "status": "failed",
      "assertions": [
        {
          "name": "policy_limit_basis_missing_is_visible",
          "expected": "reasoning mentions fact count and missing policy basis",
          "actual": "reasoning only says item exists",
          "status": "failed"
        }
      ],
      "blockers": [],
      "next_actions": []
    }
  ],
  "warnings": [],
  "blockers": [],
  "next_actions": []
}
```

报告语义：

- `deterministic_fixture=pass` 只证明确定性 fixture 通过，不代表 deep-agent/external API 全链路通过。
- `secure_live_replay=pass` 只证明受控真实数据回放通过，不代表调用方 token/API 环境通过。
- `external_smoke=pass` 只证明提交/轮询/结果读取链路通过，不代表业务金标全部通过。
- 顶层 `ok=true` 只有在本次执行要求的所有 layer 都通过时才允许为 true。

### 5.7 Chart-QC Smoke 接入

Phase 4 MVP 不为 Chart-QC 建完整业务金标，但要提供轻量 smoke：

- 0519：发布状态、default-pass 包完整性、external API smoke
- 0603：发布状态、runtime/bundle ready、external API smoke
- OCR 失败不算业务逻辑回归，但必须在报告中归类为 OCR/parse 阶段失败

参考与复用边界：

- `scripts/chart_qc_flow_validation.py` 仅参考报告格式、阶段归类和 PHI 策略，不直接复用其 chart-qc 专有逻辑。
- `scripts/publish_chart_qc_0519_skill.py`
- `scripts/publish_chart_qc_0603_skill.py`
- `scripts/hospital-offline-verify.sh`

### 5.8 PR 切分

#### PR4-0：医保申诉金标来源重建

范围：

- 建立 case alias 与断言来源表。
- 明确 fixture-only / secure-live / external-smoke 三层能验证什么。
- 输出脱敏金标来源说明。

验收：

- 每条断言有来源、有理由、有适用执行层。
- 无 PHI、无真实住院号、无真实路径。
- 未完成 PR4-0 时不得进入 PR4-2。

#### PR4-1：Yibao Golden Assertion Matrix

范围：

- 新增脱敏断言矩阵。
- 不加入真实 PHI。
- 不跑 external API。

验收：

- 每个 case alias 都有明确输入前提、期望、禁止项。
- review 能看懂每个断言来自哪个问题类型。

#### PR4-2：Deterministic Regression Runner

范围：

- 新增或扩展 runner。
- 支持 fixture-only。
- 覆盖 assembler/validator/reconciliation 的关键输出。

验收：

- 本地不需要真实病例即可跑通。
- 失败报告可读。
- 不调用 LLM。

#### PR4-3：Secure Live Replay Adapter

范围：

- 允许在安全环境指定真实数据目录。
- 输出脱敏 report。
- 不把原始路径、真实文件名、住院号、患者姓名写入 report 或日志。

验收：

- 缺真实数据时清楚提示 `manual_data_required`。
- 有真实数据时能输出脱敏结果。

#### PR4-4：Chart-QC Smoke Hook

范围：

- 把 0519/0603 smoke 接入 regression report 的附加部分。
- 不扩展成完整 chart-qc 金标体系。

验收：

- 能区分 publish/readiness 问题、external API 问题、OCR/parse 问题、业务结果问题。

#### PR4-5：Frontend/Release Receipt

范围：

- 在只读交付状态页或 API readiness 页展示最近 business regression report。
- 不做运行按钮。
- 不做审批流。

验收：

- 页面能展示 pass/fail/warn。
- 报告旧时显著展示生成时间。
- 不显示 PHI。

### 5.9 Phase 4 验收门禁

Phase 4 完成必须满足：

- PR4-0 金标来源重建已完成并 review。
- yibao MVP 回归包可在本地 fixture-only 模式运行。
- secure-live 模式有明确使用说明。
- 回归报告明确区分 deterministic fixture、secure-live、external-smoke 三层结果。
- 至少覆盖 5 类已暴露问题。
- 失败报告能指出具体断言失败。
- Chart-QC 0519/0603 有 smoke 级回执。
- 前端能展示最近业务回归回执。
- 不建完整 contract diff/impact analyzer。

### 5.10 Phase 4 明确不做

- 不做完整发布治理系统。
- 不做 contract diff classifier。
- 不做 release impact analyzer。
- 不做所有 skill 的金标回归包。
- 不做调用方门户。
- 不把真实病例样本提交到仓库。

## 6. 跨 Phase 依赖关系

```mermaid
flowchart TD
    P1["Phase 1: 离线交付确定性"] --> P2["Phase 2: API 可调用自证"]
    P1 --> P3["Phase 3: 环境级配置解释"]
    P2 --> P3B["Phase 3: Run 级诊断"]
    P2 --> P4["Phase 4: 业务回归证明"]
    P3 --> P4
```

依赖说明：

- Phase 2 依赖 Phase 1 的 verify、offline reports 和 expected external skill 清单。
- Phase 3 环境级解释可以基于 Phase 1 先做，不强依赖 Phase 2。
- Phase 3 run 级诊断依赖 Phase 2 对 external skill/exposure 身份的整理。
- Phase 4 依赖 Phase 2 证明 skill/API 已可调用，也依赖 Phase 3 对失败原因进行归类。

## 7. 统一 PR 执行顺序

推荐顺序：

1. Phase 2 PR2-0：Deployment profile 与 requiredness 收口
2. Phase 2 PR2-1：Readiness 报告与 CLI
3. Phase 2 PR2-2：External smoke runner
4. Phase 2 PR2-3：Readiness API
5. Phase 2 PR2-4：Frontend 只读状态页
6. Phase 2 PR2-5：调用方文档生成/更新
7. Phase 3 PR3-1：Effective Config v2
8. Phase 3 PR3-2：Run ID 解析与诊断核心
9. Phase 3 PR3-3：LLM/OCR/worker 运行路径解释
10. Phase 3 PR3-4：Frontend 诊断入口
11. Phase 3 PR3-5：Runbook 与案例回放
12. Phase 4 PR4-0：医保申诉金标来源重建
13. Phase 4 PR4-1：Yibao Golden Assertion Matrix
14. Phase 4 PR4-2：Deterministic Regression Runner
15. Phase 4 PR4-3：Secure Live Replay Adapter
16. Phase 4 PR4-4：Chart-QC Smoke Hook
17. Phase 4 PR4-5：Frontend/Release Receipt

可并行项：

- PR2-2 可以和 PR2-1 并行，但必须等 PR2-0 的 profile 字段稳定。
- PR3-1 可以在 Phase 2 后半段开始，但不要抢先做 run 级诊断 UI。
- PR4-0 可以在 Phase 2 后半段提前做；PR4-1 依赖 PR4-0。

不建议并行项：

- PR2-3 和 PR2-4 不要同时先做，避免前端追着未稳定 API 改。
- PR3-2/3/4 不要拆太散，否则诊断报告 schema 会漂移。
- PR4-2/3 不要在 PR4-0 和 golden assertion 没 review 前开工。

## 8. UI 总体策略

这几期不是“后端做完，前端以后再说”。每个 Phase 都有最小 UI 配合。

| Phase | UI 要做 | UI 不做 |
| --- | --- | --- |
| Phase 2 | API 可调用状态只读页/卡片 | 开放 API、生成 token、发布 skill |
| Phase 3 | Run 诊断只读查询页 | 重跑、修复、队列控制、日志大屏 |
| Phase 4 | 最近回归报告只读展示 | 启动回归、审批发布、contract diff 操作 |

共同 UI 约束：

- 一个 Phase 最多一个新增入口或一个现有页面 tab。
- 只读优先。
- 报告旧时必须显示生成时间。
- 任何操作按钮都必须单独 review，默认不进本轮。
- 非 admin 不可访问。
- 不展示 PHI 原文。
- 不展示 key/token。

## 9. 配置复杂度的处理边界

用户反馈“系统配置太复杂”，这是事实。但 Phase 2-4 不应该把它一次性做成完整配置中心。

当前策略：

1. Phase 1 已经把院内交付配置收敛到 `hospital.env` + 模板合并 + 报告解释。
2. Phase 2 只解释 external API/readiness 相关配置。
3. Phase 3 解释 LLM/OCR/embedding 的真实生效配置。
4. Phase 4 不新增配置体系，只消费前面两期的报告。

Phase 2-4 先纳入解释范围的最小配置清单：

| 配置域 | 主要来源 | 谁填写/维护 | 何时生效 | UI 展示 |
| --- | --- | --- | --- | --- |
| API base URL | 院内反代/部署地址 | 运维 | nginx/服务启动后 | Phase 2 readiness |
| External skill id | DB exposure + deployment profile | 研发/发布脚本 | seed/import/publish 后 | Phase 2 readiness |
| External API token | DB/exposure key metadata | 运维或管理员录入 | 录入后立即用于调用 | 只显示 configured/hash/prefix |
| LLM legacy env | `hospital.env` / `.env.production` | 运维 | backend/worker 重启后 | Phase 3 effective config |
| LLM registry | DB registry/settings | 管理员/研发 | registry enabled 且运行时接管后 | Phase 3 effective config |
| OCR backend | `.env.production` / ocr-adapter env | 运维 | ocr-adapter 重启后 | Phase 3 effective config |
| OCR page caps | backend/env + adapter/env | 运维 | backend/adapter 重启后 | Phase 3 effective config |
| Embedding provider | env 或 DB setting | 运维/管理员 | worker/backend 重启或配置生效后 | Phase 3 effective config |

这张表不是配置中心 schema，只是解释报告的首期边界。

暂不做：

- Web UI 编辑所有配置。
- 配置历史版本。
- 配置审批流。
- 多环境配置对比大屏。
- 把所有 `.env`、DB settings、租户 key 都合并成一张大表。

何时再考虑配置中心：

- 当院内已有多个部署环境需要频繁切换配置。
- 当非研发人员必须自主修改模型/OCR/embedding 配置。
- 当配置错误成为高频生产事故。
- 当 Phase 3 的解释报告稳定，已经知道哪些配置真的需要产品化。

## 10. 风险登记

| 风险 | 影响 | 控制方式 |
| --- | --- | --- |
| Phase 2 smoke 使用真实 PHI | 合规风险 | 默认合成/脱敏样本，真实样本只走 secure manual |
| Phase 2 smoke 产生测试 run 记录 | 记录堆积、诊断混淆 | 固定 `request_json.client_reference_id` 前缀、`idempotency_key`、receipt；不新增 `run_purpose` |
| Phase 2 smoke 复用固定 idempotency key | key-only replay 导致旧响应假 pass | 每次执行唯一 idempotency key；发现 `idempotent_replay=true` 时判 `invalid_replay` |
| Phase 2 smoke 混入 external runs 列表 | 管理端列表误读 | 本期不做 runs 列表；后续若展示 external runs，必须按 `external-smoke:` 前缀提供过滤或标识 |
| Readiness 报告误判 ready | 调用方拿到假承诺 | 扩展现有 readiness service，按 external_skill_id 适配真实 DB 状态，blocker 明确 |
| Required/optional 清单不一致 | verify/UI 结论打架 | PR2-0 定义 deployment profile，所有入口共用 |
| Phase 3 诊断返回 PHI | 信息泄露 | 逐列白名单，只返回阶段/配置/artifact 摘要，禁止整列返回 trace/request/result/analysis/original_name |
| Phase 3 只覆盖一条 run 链路 | 诊断假闭环 | 先实现 run identity map，覆盖 external/general/review/ambiguous |
| Phase 3 演变成监控系统 | 范围膨胀 | 明确不做告警、dashboard、repair action |
| Phase 4 金标样本泄露 PHI | 合规风险 | 只提交脱敏断言，真实回放限安全环境 |
| Phase 4 自动扫描 `docs/yibao/` | 真实数据进入报告 | 默认禁止扫描，必须显式 `--secure-live-root` |
| Phase 4 变成完整治理平台 | 交付变慢 | MVP 只做 yibao，一个 skill 跑通后再推广 |
| 前端没入口 | 能力不可用 | 每个 Phase 都有最小只读 UI 验收 |
| 配置继续复杂 | 运维负担 | Phase 3 先解释真实配置，再决定是否产品化配置中心 |

## 11. Review 重点清单

后续让 Claude 或其他 reviewer 评审时，重点看这些问题：

1. 是否复用了已有能力，还是重复造了 readiness/diagnostic/regression 体系？
2. 是否有新增 DB 表？如果有，是否真的必要？
3. 是否有 UI 操作按钮偷渡？
4. 是否输出了 key/token/PHI？
5. 是否把 Phase 2 smoke 做成了真实病例强依赖？
6. 是否把 Phase 3 诊断做成了监控平台？
7. 是否把 Phase 4 MVP 扩成了多 skill 全治理？
8. 是否混淆了 `skill_code`、`external_skill_id`、`package_id`？
9. 是否存在“后端有了，前端没有入口”的断裂？
10. 是否每个失败状态都有 next_action？
11. 是否所有 smoke run 都能与生产 run 区分？
12. 是否 run 诊断覆盖 external/general/review 三类路径？
13. 是否医保申诉金标断言都有明确来源，而不是凭记忆补写？
14. 是否任何脚本默认扫描了真实病例目录？
15. 是否把“复用”写成了真实可复用模块，而不是复制一份 report reader/readiness 逻辑？
16. 是否所有 run 诊断都使用真实列名，并避免整列回传高危 JSON/trace？

## 12. 开工前决策

Phase 2 开工前需要确认：

- 院内首发 deployment profile 是否为 `hospital-core-qc`，即 0519/0603 required、医保申诉 profile-dependent。
- 若某次院内交付包含医保申诉，是否将 `insurance_appeal.v2` 提升为 required。
- Phase 2 是否允许 smoke runner 发起真实 run；如果不允许，则 Phase 2 只生成 readiness report，smoke runner 保留 dry-run。

Phase 3 开工前需要确认：

- Run 诊断入口首版放在 `平台配置 / 运行诊断`，详情页链接是否后置到 Phase 3 之后。
- 诊断报告是否允许包含脱敏错误 traceback 摘要。
- 模型 registry 的解释是否只读展示，还是需要链接到设置页。

Phase 4 开工前需要确认：

- yibao 断言矩阵里的 case alias 与真实样本映射由谁保管。
- secure-live 回放在哪台机器运行。
- 是否允许回归 runner 通过 external API 发起测试 run。
- 是否允许 runner 在 secure-live 模式读取 `docs/yibao/`，还是必须使用外部安全数据目录。

## 13. 最终完成后的能力图

Phase 1-4 全部完成后，平台应具备：

1. 能交付：中间机能打包，院内能安装，能 verify，能回滚。
2. 能证明可调用：部署后能证明 0519/0603/医保申诉 API 是否 ready。
3. 能解释运行：输入 run id，能解释实际模型、OCR、worker、artifact、失败阶段。
4. 能防业务退化：发布前能跑关键业务回归，先覆盖医保申诉。
5. 能让用户看见：这些能力都有最小只读 UI 或明确运维入口。

这不是最终形态的平台治理系统，但已经能把这次暴露的主要问题从“靠研发经验排查”推进到“平台自己能自证、能解释、能回归”。

## 14. 最小测试命令清单

每个 PR 可以按实际文件调整命令，但不得少于同类校验。

### 14.1 Phase 2

```bash
# shell 语法
bash -n scripts/hospital-offline-verify.sh
bash -n scripts/validate_offline_delivery_dir.sh

# 新 Python 脚本
python3 -m py_compile scripts/external_api_smoke.py

# readiness/service 单测（目标文件由实现 PR 确定）
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache \
  python3 -m unittest backend.tests.unit.test_external_api_readiness -v

# 前端
cd frontend && npm run build
```

Phase 2 额外负向测试：

- required exposure 缺失时 blocker。
- optional exposure 缺失时 skipped/warning。
- smoke dry-run 不创建 run。
- execute smoke 产生的 run 能从 `request_json.client_reference_id` 的 `external-smoke:` 前缀与 `idempotency_key` 识别。
- execute smoke 默认尝试 `mode=sandbox`；如回退 production，receipt 必须记录原因。
- execute smoke 每次执行使用唯一 idempotency key；模拟/fixture 中 `idempotent_replay=true` 时结果必须是 `invalid_replay`，不得 pass，并记录 `_idempotency_mismatch` / replay warning 的脱敏摘要。
- readiness API 响应不含 key/token/password 明文。
- readiness service 响应包含 report 所需 8 个状态字段，且 external_skill_id 适配层解析一致。
- 新增报告 API 使用共享 report reader，不复制脱敏/latest 选择逻辑。

### 14.2 Phase 3

```bash
# effective config
python3 -m py_compile scripts/report_effective_offline_config.py

# run diagnostic 单测（目标文件由实现 PR 确定）
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache \
  python3 -m unittest backend.tests.unit.test_runtime_diagnostics -v

# 前端
cd frontend && npm run build
```

Phase 3 额外负向测试：

- unknown run id 返回 `not_found`。
- 同时命中 general/review 的 external run 返回 `ambiguous`。
- 诊断报告不返回 PHI 正文。
- 诊断报告不返回高危 JSON/trace/original filename 字段原值。
- 诊断报告不返回 `general_run_events.detail/payload_json`、`review_run_events.detail/payload_json` 原文。
- 诊断报告 timeline 按 `seq` 排序，`created_at` 仅展示。
- 诊断报告使用 `qc_run.is_active = TRUE` 选择当前记录，`superseded_by` 只用于展示替代链。
- 诊断报告对住院号、患者姓名、原始文件名模式做负向测试。
- 诊断报告对含 PHI 的假 event detail/payload_json 做负向测试。
- 诊断报告不返回 token/key。
- registry disabled/legacy 场景能解释为什么没有接管。

### 14.3 Phase 4

```bash
# runner 语法
python3 -m py_compile scripts/run_yibao_appeal_regression.py

# fixture-only 回归
PYTHONPATH=backend python3 scripts/run_yibao_appeal_regression.py \
  --fixture-only \
  --output /tmp/yibao-regression-report.json

python3 -m json.tool /tmp/yibao-regression-report.json >/dev/null

# 相关医保申诉单测
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache \
  python3 -m unittest discover -s backend/tests/skill_templates/yibao_audit -p 'test_*.py' -v
```

Phase 4 额外负向测试：

- 未传 `--secure-live-root` 时不得读取 `docs/yibao/`。
- fixture-only 通过时，报告不得声称 secure-live/external-smoke 已通过。
- secure-live 报告和日志不得输出真实路径、真实文件名、住院号、患者姓名。
- policy_basis 字符串、缺 suggested_argument、缺政策依据等历史失败形态必须有断言覆盖。
- `case-yibao-01`、`case-yibao-03`、`case-yibao-06` 必须有新合成 fixture/断言，不得只引用历史讨论。
