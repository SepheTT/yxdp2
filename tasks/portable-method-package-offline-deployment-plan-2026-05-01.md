# Portable Method Package 离线部署计划

日期：2026-05-01

状态：独立路线图，非 Medical Method Creator Phase 1 MVP

关联主路线图：

- `tasks/medical-method-creator-implementation-roadmap-v0.2-2026-05-01.md`
- `tasks/medical-method-creator-roadmap-ledger.md`

## 1. 定位

Portable Method Package 解决的问题是：

```text
开发环境创建、调试、发布了一个 Method；
离线医院环境没有强模型、网络或相同知识库；
需要把 Method 可校验地迁移过去，并在目标环境重新 dry-run 后发布。
```

它不是 Phase 1 MVP 的一部分，但必须进入 roadmap ledger，避免后续遗忘。

Phase 7 的启动不是单纯按时间等待，而由 demand-pull 触发。

触发条件：

1. 已有离线部署项目需要迁移 V2 Method。
2. Phase 1 medication analysis 需要从开发环境交付到部署环境。
3. Phase 5 第二个 publishable type 启动前需要跨环境验证。
4. 管理员明确要求备份、下载或审计已发布 Method。

只要满足任一触发条件，并且 `runtime_bundle_json` 已稳定，Phase 7 可以在 Phase 1 之后提前启动，不必等到 Phase 5 完成。

## 2. 非目标

第一版不做：

- 导出患者病历原文。
- 导出 review run 输入输出。
- 导出 LLM 中间思考。
- 导出审计日志全文。
- 导入后直接发布。
- 让目标环境跳过 dry-run。
- 要求目标环境也有 Claude / Codex 级强模型。

## 3. 进入条件

Phase 7 启动前必须满足：

1. 至少一个 V2 Method 可以 publish。
2. `runtime_bundle_json` 格式稳定。
3. Method dependency manifest 格式稳定。
4. Publish gate 已经支持 method_run_assertion。
5. LLM audit / budget 至少能展示 dry-run 实际调用。
6. 至少满足一个 demand-pull 触发条件。

## 4. 包格式

推荐扩展名：

```text
.skill.zip
```

推荐目录：

```text
SKILL.md
skill.pkg.json
method/
  blueprint.json
  runtime_bundle.json
  authoring_bundle.json
  compiled_dsl.json
  report_template.json
  facts_contract.json
  reasoning_schema.json
resources/
  scripts/
  references/
dependencies/
  capabilities.json
  kb_dependencies.json
  model_requirements.json
  method_type_requirements.json
tests/
  fixtures/
  expected_assertions.json
hashes/
  manifest.sha256
  runtime_bundle.sha256
```

## 5. `skill.pkg.json` 最小字段

```yaml
package_schema_version: 1
package_type: portable_method
package_id: string
package_hash: string
exported_at: datetime
source_environment:
  app_version: string
  method_runtime_version: string
skill:
  skill_id: string
  name: string
  version_id: string
method:
  method_type: medication_analysis_case_review
  method_compile_hash: string
  runtime_adapter: clinical_case
dependencies:
  capabilities:
    - capability_id: string
      required: true
  kb:
    - kb_id: string
      title: string
      required: true
      include_source: false
  models:
    - task_name: string
      required_profile: weak_model_safe_v1
security:
  contains_patient_data: false
  contains_kb_source_files: false
  contains_scripts: false
```

## 6. 导入状态机

```text
uploaded
→ scanned
→ staged
→ dependency_checked
→ materialized_draft
→ dry_run_required
→ dry_run_passed
→ publishable
→ published
```

禁止路径：

```text
uploaded → published
staged → published
materialized_draft → published without dry-run
```

## 7. Dependency Check

导入环境必须检查：

- package hash 是否匹配。
- runtime bundle hash 是否匹配。
- method type 是否存在。
- required capability 是否存在且启用。
- facts contract 是否存在。
- report template 是否存在。
- KB dependency 是否满足。
- resource script 是否通过 compatibility scan。
- 目标环境模型是否满足 weak model profile。

结果分级：

```text
blocking:
  缺 runtime adapter
  缺 required capability
  package hash 不匹配
  script scan failed

warning:
  缺 optional KB
  weak model profile 较低但可 dry-run
  package 来自旧 app version

info:
  source environment 不同
  可选 reference 未导入
```

## 8. KB 处理策略

默认只导出 KB dependency manifest，不导出 KB 原文。

```text
required KB 缺失:
  允许 staged
  允许 materialize draft
  禁止 publish

optional KB 缺失:
  允许 dry-run
  在 readiness 中 warning

airgap 模式包含 KB 原文:
  需要管理员显式确认
  导入后必须重新索引
  仍需重新 dry-run
```

## 9. 安全策略

脚本和资源不能默认信任。

规则：

1. ZIP 解压必须防 path traversal。
2. scripts 只能进入 resource area，不自动执行。
3. materialize 前做 compatibility scan。
4. 含脚本 package 默认需要管理员确认。
5. package 不携带患者数据。
6. package 不携带运行日志。

## 10. UI 入口

Skill Studio 首页第四区：

```text
导入已有内容
  - Markdown skill
  - 本地 ZIP / 目录
  - Portable .skill.zip
```

Package Studio 页面增加：

- Package Summary
- Hash Check
- Dependency Report
- KB Dependencies
- Capability Requirements
- Security Scan
- Materialize Draft
- Required Dry-run

## 11. Phase 切分

### Package Phase 1：导出结构稳定

目标：

- V2 Method 可以导出 `.skill.zip`。
- 包内包含 runtime bundle、dependency manifest、hash。

不做：

- 不做 airgap KB 原文打包。
- 不做复杂脚本 sandbox。

### Package Phase 2：导入 staged + dependency check

目标：

- ZIP 上传后进入 staged。
- dependency report 可查看。
- blocking/warning/info 可解释。

### Package Phase 3：materialize draft + target dry-run

目标：

- staged package 可 materialize 为 draft。
- 目标环境必须重新 dry-run。
- dry-run 通过后才允许 publish。

### Package Phase 4：airgap 增强

目标：

- 可选携带 KB 原文。
- 目标环境重新索引。
- 强化脚本 sandbox 和管理员审批。

## 12. 验收用例

### 12.1 V2 用药点评 Method

```text
开发环境创建 medication_analysis Method
→ dry-run passed
→ publish
→ export .skill.zip
→ 离线环境 import
→ dependency check ok
→ materialize draft
→ target dry-run passed
→ publish
```

验收：

- method_compile_hash 可校验。
- runtime_bundle_hash 可校验。
- 导入后不是 published。
- 目标环境 dry-run assertion 重新生成。

### 12.2 缺 required KB

```text
import
→ dependency check: required KB missing
→ materialize draft allowed
→ publish blocked
```

验收：

- UI 能解释缺哪个 KB。
- 用户可以绑定目标环境 KB 后重新 dry-run。

### 12.3 含 scripts 的 hybrid package

```text
import
→ script scan
→ admin review
→ materialize
→ dry-run
```

验收：

- scan failed 时禁止 materialize 或执行。
- script 不自动运行。

## 13. 与主路线图的关系

Portable Package 是 Phase 7，但它依赖 Phase 1 形成的稳定 V2 runtime bundle。

因此：

```text
Phase 1 不实现 Portable Package。
Phase 1 必须避免设计阻碍未来 Portable Package。
Phase 7 启动时以本文件为基线。
```

最终原则：

```text
导出的是 Method 定义，不是患者数据。
导入的是 draft，不是生产发布状态。
目标环境重新 dry-run，而不是信任源环境结果。
```
