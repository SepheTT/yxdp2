# Skill Platform PR29 → PR31 交接备忘（2026-05-10）

## 1. 当前总体状态

PR29（V2 contract）和 PR30（canonical PPI 包）**已合并到 main**，PR31（package-backed creator）**review 完成，结论可提交，未 commit/push**。

| PR | 分支 | 状态 | 备注 |
| --- | --- | --- | --- |
| PR29 | `codex/skill-platform-pr29-package-v2-contract` | **已合并 main**（commit `973aa3ec`） | portable-skill-package/v1 → /v2 schema 扩展 |
| PR30 | `codex/skill-platform-pr30-canonical-ppi-package-v2` | **已合并 main**（commit `a9aa7d65` → merge `5903ae3f`） | 退役 demo JSON，落地 23 文件 canonical PPI 包 |
| PR31 | `codex/skill-platform-pr31-package-backed-creator` | **review 通过，待 stage/commit/push** | ProductRegistry 接 canonical_package_id/path，creator 走包 |

origin/main HEAD = `5903ae3f`（PR30 merge），PR31 是 main 之上 5 文件 +350 / −9 的干净 delta。

---

## 2. PR31 review 结论

**总体：可提交**。无 P0、无 P1，仅 3 个 P2（不阻塞 land）。

### P2 清单（后续 PR 收尾）

| 编号 | 位置 | 内容 | 收尾建议 |
| --- | --- | --- | --- |
| P2-1 | `create_skill_from_plan.py:68-75` `_canonical_package_root` | 缺 `is_relative_to(_APP_ROOT)` 路径穿越校验。当前调用源仅硬编码 ProductRegistry V1，攻击面 0；未来若开放外部 ProductRegistry 才会变成漏洞 | 可 PR31 顺手做，亦可放 PR33 |
| P2-2 | `test_product_registry_v1.py:611-622` `test_canonical_product_package_unavailable_fails_closed` | 仅覆盖 `import_status="failed"`，未覆盖 `compatibility_status="warn"`/`"incompatible"` 等价类 | 加 1-2 条 parametrize |
| P2-3 | `_ensure_canonical_product_package` 命名 | 副作用是 INSERT/UPDATE，`_ensure_*` 名字误导 | 改 `_upsert_canonical_product_package_row`，命名抛光 |

### 已确认做对的设计要点（避免下次回炉）

1. 信任边界：`canonical_package_id`/`canonical_package_path` 只来自 ProductRegistry V1 硬编码（`product_registry_v1.py:72-73`），`/drafts` 路由 server-side 重放 plan
2. 完整 fail-closed：`canonical_package_missing` / `_invalid:<codes>` / `_method_version_missing` / `_id_missing` / `_unavailable`
3. 事务原子性：FastAPI `get_db`（`api/deps.py:50-57`）yield 后 commit、异常 rollback；三步写入（skill_packages upsert + create_skill + create_skill_version）整体原子
4. `compiled_dsl` payload 新分支不污染老路径：`CreateSkillVersionRequest` 不暴露 `compiled_dsl` 字段，老 caller 走 `model_dump(exclude_unset=True)` 不会触发新分支
5. confirmation_answers 应用顺序：deepcopy 包内 parser_preset → mutate sheet_name + column_mapping aliases → 同步到 runtime_bundle/authoring_bundle，**包源文件不被修改**
6. SQL 35 列 ↔ 35 占位符 ↔ 35 value，`method_version`/`method_compile_hash` 落第 33/34 位
7. `database_pg.py:321-322` 早就有这俩列，**不需要 schema migration**
8. `package_hash` 故意不引入新 DB 列，仅在 `skill_packages.manifest_json` + `authoring_bundle.package_hash`
9. 非 clinical_table_batch product 不受影响（被 `if product.runtime_adapter == _CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER` gate 守住）
10. PR1 `publish=True` 仍 rejected

---

## 3. 当前分支状态

```
branch: codex/skill-platform-pr31-package-backed-creator
HEAD:   5903ae3f (= origin/main, PR30 merge)
ahead:  0 commits
modified (5 files, uncommitted):
  M backend/app/services/skill_normalizer/create_skill_from_plan.py
  M backend/app/services/skill_normalizer/product_registry.py
  M backend/app/services/skill_normalizer/product_registry_v1.py
  M backend/app/services/skill_service.py
  M backend/tests/unit/test_product_registry_v1.py
```

---

## 4. 精确 staging 白名单（PR31）

```
backend/app/services/skill_normalizer/create_skill_from_plan.py
backend/app/services/skill_normalizer/product_registry.py
backend/app/services/skill_normalizer/product_registry_v1.py
backend/app/services/skill_service.py
backend/tests/unit/test_product_registry_v1.py
```

**严禁**用 `git add -A` / `git add .` / `git add tasks/`。**只**用 `git add <精确路径>`。

---

## 5. 不应 stage 的历史 untracked 文件

以下都是历史遗留，PR31 不能带入：

```
backend/scripts/create_bingli_zhikong_0508.py
scripts/poc/poc2_cell_provenance.py
storage/qc_runs/
cancelled
tasks/clinical-method-package-and-ppi-table-batch-roadmap-2026-05-10.md
tasks/contracts/ClinicalRuleAsset.md
tasks/contracts/ClinicalTableBatchWorkflow.md
tasks/contracts/EvidenceItem-v2-table_cell.md
tasks/contracts/LaunchContract-v2.md
tasks/contracts/ProductRegistryAndCreator.md
tasks/contracts/SelectedSkillSnapshot-v1.md
tasks/contracts/TableBatchReportSchema.md
tasks/contracts/_TermsLock-v1.md
tasks/contracts/scripts/manual_review_evidence.sh
tasks/contracts/scripts/termslock_lint.sh
tasks/poc-reports/poc-phase-a0-summary-2026-05-08.md
tasks/poc-reports/poc1-route-decision.md
tasks/poc-reports/poc2-cell-provenance.md
tasks/poc-reports/poc3-case-input-contract.md
tasks/poc-reports/poc5-privacy-audit-baseline.md
tasks/ppi-table-batch-five-dimension-productization-plan-2026-05-10.md
tasks/skill-platform-capability-matrix-as-of-2026-05-08.md
tasks/skill-platform-capability-poc-phase-a0-2026-05-08.md
tasks/skill-platform-capability-ppi-creator-ui-plan-2026-05-08.md
tasks/skill-platform-capability-ppi-creator-ui-plan-v0-2026-05-08.md
tasks/skill-platform-capability-ppi-creator-ui-plan-v1-2026-05-08.md
tasks/skill-platform-capability-ppi-creator-ui-plan-v2-2026-05-08.md
tasks/skill-platform-capability-ppi-creator-ui-plan-v3-2026-05-08.md
```

---

## 6. 下一步行动顺序

### 立即（PR31 land）

1. `git add` 仅 § 4 五个文件
2. commit message 建议：`feat: wire ProductRegistry creator to canonical PPI method package`
3. PR description 必须显式说明：
   - PR31 仅扩展 creator 路径，**不引入 schema migration**
   - `skill_versions.method_version`/`method_compile_hash` 列在 PR 之前已存在
   - `package_hash` 故意不引入新列
   - `test_phase3_launch_contract.test_create_skill_version_persists_explicit_valid_launch_contract_without_inference` 已知失败为 main pre-existing，不在 PR31 scope（git stash 验证过）
4. 推送 → 等 reviewer → merge

### PR32（Five-Dimension Runtime Activation）

PR32 范围（PR31 review 期间反复确认的边界）：

- 激活 indication / drug_selection / dose_route_frequency 三个 evaluator（目前 engine.py 仅有 duplicate_medication 和 ddi）
- DDI category 占位符通过 dictionary assets 解析（PR30 包内 rule_pack `coverage_status: "pilot_skeleton"` 标注的待办）
- 把 engine.py 硬编码 dimension 改为读 rule_pack YAML
- `prescription_group_key` 从 `序号` 列实际生效到 grouping 层（目前 facts 层仍用 `patient_id`，由 PR30 已 known_limit 标注）
- 解锁 `patient_external_id` 从 parser metadata 流入 facts 层

PR32 **不要碰**：creator 路径、portable contract、PR30 包结构、DB schema、frontend、publish_gate。

### PR33（Pilot Signoff Gate / Supported Promotion）

- `publish=True` 解锁条件：clinical_signoff.status == "approved" AND product_validation_status == "approved"
- pilot → supported 升级 gate
- 真临床数据 golden case 验收（feedback memory: 不用工程师手控样本验收）

---

## 7. 验证记录

| 检查 | 结果 |
| --- | --- |
| py_compile（PR31 5 文件） | 5/5 OK |
| TermsLock lint | 26/26 通过 |
| V0 forbidden phrase scan | clean |
| `test_product_registry_v1` | 32/32（含 PR31 新增 4 条） |
| `test_local_skill_package_service` / `test_ppi_table_batch_package_v2` / `test_skill_packages_phase1` / `test_product_registry_real_demand_validation` / `test_skill_normalizer_publish_gate` / `test_portable_method_package_contract` | 46/46 |
| `test_skill_normalizer_publish_gate` / `_alerting` / `_dryrun` | 68/68 |
| `test_phase3_launch_contract.test_create_skill_version_persists_explicit_valid_launch_contract_without_inference` | 失败 → **git stash 验证为 main pre-existing**，不阻塞 PR31 |

---

## 8. 已知风险与遗留事项

### 工程类（不阻塞 land）

- P2-1 / P2-2 / P2-3 见 § 2
- `test_phase3_launch_contract` 有 1 条 pre-existing 失败，与 PR31 无关，应在独立 hotfix PR 修复

### 临床类（PR33 之前阻塞 publish，但不阻塞 PR31 land）

- canonical PPI 包的 `signoff/clinical_signoff.json` 仍 `clinical_decision_status: "pending"` / `product_validation_status: "pending"`
- 真临床金标 golden case 仍待临床方签核（与 Phase 0 同样 open）
- DDI 仅 curated watchlist，非完整交互库
- DDI category 占位符待 PR32 dictionary assets 解析

### 转场类

- 0508 PPI 替换工具（PR21-PR28 系列）依赖 PR31 落地的 canonical replacement skill。PR31 上线后，fresh bootstrap 才能直接产出 published canonical replacement skill。在 PR31 之前，需要 operator 手动 seed
- patient_external_id 目前仅作 parser 元数据（PR30 known_limits.md 已记录），grouping 仍用 patient_id

---

## 9. 关键文件指针

- `00_READ_FIRST_FOR_CODER_CLAUDE.md` — 最高优先级开发指南
- `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` — 架构 spec
- `backend/app/services/portable_method_package_contract.py` — V1/V2 contract（PR29 落地）
- `backend/app/chart_platform/method_packages/ppi_table_batch_v1/` — canonical PPI 包（PR30 落地）
- `backend/app/services/skill_normalizer/create_skill_from_plan.py` — creator 路径（PR31 修改）
- `backend/app/services/skill_normalizer/product_registry_v1.py` — ProductRegistry V1
