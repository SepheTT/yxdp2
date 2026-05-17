# Skill Platform 入口、资源、发布与运行统一计划 v15（2026-05-12）

> 状态：Phase -1 可以启动；本版吸收 v14 review 的剩余 P2 实施提示。  
> v15 目标：把 §7 checklist 绑定到现有 `.github/pull_request_template.md`、把 Open Gov row 8 从“决策”改为“实现脚本”、强化 V4-P0-2 close checklist，并消费 ledger Entry 14。  
> 关键事实：`tasks/skill-platform-capability-matrix-as-of-2026-05-08.md`、本计划、review ledger 当前均为 untracked；Phase -1 结束前必须进入 git，不允许只靠本地散落文件作为审计锚点。

---

## 0. Executive Decision

Foundation V0 仍暂停。允许启动 **Phase -1**。

Phase -1 第一小时事项是 §1.1 输出 1 和输出 4 的子集，不是独立阶段：

1. ledger v11：Entry 14 实填、Entry 15 planned、owner/deadline、lint v0 bootstrap 规格落地。
2. capability-matrix baseline freeze：先以 content sha256 识别当前 untracked baseline，再在 Phase -1 内把 baseline as-is 提交入库。
3. PR42a scope：把 `production_skill_runs_view` 的 API 和 service 消费链路补齐，包括 `general_tasks.py`。
4. UI/UX quick win 表格：ProductRegistry 状态到 display label、按钮状态、医生侧原因文案、pilot signoff 当前仅信息性字段的事实说明，以及不回退 PPI pilot 入口的例外规则。

Dependency graph:

```text
Phase -1
  -> Phase 0a / 0b / 0c
  -> PR42a
       ├─ PR42b' delta audit
       ├─ PR45a resources API V0
       └─ PR46a typed publish gate errors
            └─ PR48a hash/overlay ADR
```

Exception:

```text
PR48a may run before PR46a only if it is pure ADR/read-only script and does not touch
publish_gate.py, does not reference typed dryrun/hash error classes, and does not include
pseudocode or enum tables that name future typed gate errors. Pure prose discussion is allowed.
```

---

## 1. Phase -1 Hard Gate

## 1.1 Six Required Outputs

| # | Output | Must include | Blocks |
|---:|---|---|---|
| 1 | Review ledger v11 + lint v0 | schema, update rule, Entry 14 actual, Entry 15 planned, owners/deadlines, no dead anchors, tracked ledger file, `tasks/contracts/scripts/skill_platform_plan_ledger_lint.py` | all plan PRs |
| 2 | Implementation-Order status verification | 9 Step status, double-write status, field impact matrix, `rule_asset` terminology verification | Foundation V0 |
| 3 | NL retention sanity check | available data window, row counts, TTL/cleanup check | Phase 0a |
| 4 | Capability-matrix baseline freeze | content sha256, git-tracked baseline commit, frozen header, no-content-edit policy | PR42b' |
| 5 | Old PPI creator plan supersession + Phase 0c UX tables | v0/v1/v2 status marker, v3 relationship, ProductRegistry display label table, button state matrix | Foundation V0 / Phase 0c |
| 6 | Expanded cross-plan/code-anchor account | docs + API/service consumers + script paths, including `general_tasks.py` | PR42a |

Definition of Done:

- review ledger file is tracked in git
- capability matrix baseline file is tracked in git
- Implementation-Order status doc is tracked in git
- ledger lint v0 is executable
- a deliberate `plan diff && no ledger diff` local check fails
- a deliberate unconsumed Planned Next Review fixture fails
- a deliberate new-entry-only ledger update passes
- a deliberate bootstrap fixture, where no baseline ledger exists yet, treats all working-tree entries as new for check 2 and skips check 3 with a `BOOTSTRAP` info log
- a deliberate fake `fact_check_anchors` file path fails
- V4-P0-2 is either closed in the same PR that marks old PPI creator plans superseded, or explicitly carried with an owner before PR42a starts. If closed, update ledger Entry 4 `V4-P0-2` from `status: open` to `status: closed` and fill `closed_by` with the PR/commit or plan anchor. The PR description must list both diffs: old PPI creator plan supersession markers and ledger Entry 4 status/closed_by change.
- if the same PR also implements Phase 0c UI changes, `test:capability-matrix` must run and pass; otherwise the CapabilityMatrix frontend regression test may wait for the Phase 0c PR

## 1.2 Ledger Update Rule

The ledger is the source of truth for this rule. The plan repeats it here for readability.

Any PR that modifies these plan sections must update the ledger in the same PR:

- §0 Executive Decision
- §1 Phase -1 Hard Gate
- §2 Cross-Plan / Code-Anchor Account
- §3 Concept Map
- §4 UI/UX Interaction Rules
- §5 Phase 0
- §6 Foundation V0
- §7 Rollback / PR Template Requirements
- §8 Not To Do
- §9 Next Review Prompt, only when the prompt structure or review scope changes; typo-only/template wording updates are exempt

Phase -1 must create:

`tasks/contracts/scripts/skill_platform_plan_ledger_lint.py`

Base comparison:

- Prefer `origin/main:<ledger>` as the baseline ledger.
- If unavailable in local-only work, fallback to `HEAD~1:<ledger>`.
- Bootstrap case: if neither `origin/main:<ledger>` nor `HEAD~1:<ledger>` resolves to a readable file, the ledger is being committed for the first time. In this case check 2 treats all working-tree entries as new and passes when at least one entry has non-`TBD` verdict and non-empty findings; check 3 is skipped with a `BOOTSTRAP` info log.

v0 checks:

1. If git diff touches this plan file and does not touch the review ledger file, fail unless the HEAD commit message contains `[plan-typo-only]`.
2. Parse review entries from baseline and working tree. Pass if either:
   - an existing entry changed `verdict:` away from `TBD` and has non-empty `findings`, or
   - a new review entry was added with non-`TBD` verdict and non-empty `findings`.
   Otherwise fail unless the HEAD commit message contains `[plan-typo-only]`.
3. If the baseline ledger's last entry was `Planned Next Review`, the working tree ledger must contain the same sequence consumed with non-`TBD` verdict and non-empty findings. The working tree may also add a new `Planned Next Review` entry after it.
4. Parse `fact_check_anchors` and fail when a plain file path does not exist. Dynamic strings with braces, command snippets, and non-path prose are skipped with a warning. More than 3 skipped dynamic/prose anchors fails.

Implementation notes:

- A ledger diff without a plan diff is allowed; the ledger may be updated as a standalone governance artifact.
- A plain file path is a string without shell metacharacters such as `{`, `}`, `|`, `$(`, or `&&`, and either starts with a known repo directory or contains `/`.
- Command snippets such as `git ...`, `rg ...`, shell pipelines, and prose anchors are not treated as paths. They warn, and more than 3 warnings fail.

Execution mode:

- Phase -1: Python script + manual invocation is sufficient.
- PR42a: CI integration and richer endpoint/capability lint.
- `[plan-typo-only]` source: HEAD commit message before squash.

Optional local hook:

```bash
ln -sf ../../tasks/contracts/scripts/skill_platform_plan_ledger_lint.py .git/hooks/pre-commit
```

## 1.3 Implementation-Order Status Verification

Create:

`tasks/skill-platform-implementation-order-status-2026-05-12.md`

Required table:

| Step | Status | Evidence anchor | Double-write active? | Blocks which PR |
|---|---|---|---|---|
| Step 0' | done/in-progress/not-started | path/line or commit | yes/no | PR42a/45a/46a/48a |
| Step 0.5 | done/in-progress/not-started | path/line or commit | yes/no | PR42a/45a/46a/48a |
| Step 1 | ... | ... | ... | ... |
| Step 2 | ... | ... | ... | ... |
| Step 2.5 | ... | ... | ... | ... |
| Step 2.7 | ... | ... | ... | ... |
| Step 3 | ... | ... | ... | ... |
| Step 4 | ... | ... | ... | ... |
| Step 5 | ... | ... | ... | ... |

Hard gate:

```text
If Step 0' or Step 0.5 is still in a schema-affecting double-write phase,
Foundation V0 is paused. Only Phase -1 / Phase 0 audit work may continue.
```

The verification must also check `ClinicalRuleAsset.md` terminology:

- `rule_asset`
- `rule_asset_source`
- source mapping

Until that is stable, PR45a must not expose `rule_asset_source` as a resource kind.

## 1.4 Capability-Matrix Baseline Freeze

Current fact:

```text
git ls-files -- tasks/skill-platform-capability-matrix-as-of-2026-05-08.md
=> empty

shasum -a 256 tasks/skill-platform-capability-matrix-as-of-2026-05-08.md
=> d5d228fccdab045134685ac7f8a9ef56830d8e297b2d1730d09cc9ee7d8b5228
```

Phase -1 must:

1. Add a frozen header to the file:

```text
STATUS: frozen-as-authored-baseline
content_sha256: d5d228fccdab045134685ac7f8a9ef56830d8e297b2d1730d09cc9ee7d8b5228
frozen_at_date: 2026-05-12
frozen_policy: no content edits; corrections via PR42b' delta doc only
```

2. Commit the baseline file as-is:

```text
git add tasks/skill-platform-capability-matrix-as-of-2026-05-08.md
git commit -m "docs: freeze skill platform capability matrix baseline [skip ci]"
```

3. After commit, record:

```text
tracked_commit: <actual commit sha>
```

Policy:

- frozen = no content edits
- corrections go into PR42b' delta doc
- if the file is moved later, the tracked commit remains the audit anchor
- ledger Code Anchors must include this baseline file

## 1.5 NL Retention Sanity Check

Before Phase 0a:

- count `nl_authoring_events` rows in available windows
- count `nl_authoring_alerts` rows in available windows
- search for TTL/cleanup/partition logic
- if 90 days are unavailable, rename audit to “available-window NL audit”

Phase 0a budget is 1 day, not 0.5 day.

Phase -1 total budget is 1.5-1.75 days after adding the frontend test-runner decision and the bootstrap check 2 fixture.

| Work item | Budget |
|---|---:|
| ledger lint v0 Python + fixture checks | 0.45 day |
| Implementation-Order status verification | 0.25 day |
| UI/UX table polish + missing-capability human reasons + CapabilityMatrix test-runner decision | 0.35 day |
| Cross-plan / Code-Anchor account | 0.25 day |
| NL retention sanity check | 0.1 day |
| baseline freeze header + git commit | 0.05 day |
| integration self-check | 0.15 day |

The CapabilityMatrix frontend regression test in §5 is required for the Phase 0c PR. It may be scaffolded during Phase -1, but Phase -1 is not complete-blocked on implementing that UI test unless Phase 0c is started in the same PR.

If Phase 0c UI changes are included in the same PR as Phase -1 outputs, `test:capability-matrix` becomes mandatory in that PR. If Phase -1 remains documentation/governance-only, the test can be implemented in the later Phase 0c PR.

---

## 2. Cross-Plan / Code-Anchor Account

Every related artifact must be classified as `reference / supersede / parallel / out-of-scope`.

| Artifact | Relationship | Required action |
|---|---|---|
| `tasks/skill-platform-capability-ppi-creator-ui-plan-v0-2026-05-08.md` | supersede | mark or archive |
| `tasks/skill-platform-capability-ppi-creator-ui-plan-v1-2026-05-08.md` | supersede | mark or archive |
| `tasks/skill-platform-capability-ppi-creator-ui-plan-v2-2026-05-08.md` | supersede | mark or archive |
| `tasks/skill-platform-capability-ppi-creator-ui-plan-v3-2026-05-08.md` | partial predecessor / reference | clarify whether unified-entry supersedes only entry/resource/readiness parts |
| `tasks/skill-platform-capability-matrix-as-of-2026-05-08.md` | frozen baseline | freeze by content sha256 and git commit |
| `tasks/contracts/Implementation-Order.md` | hard prerequisite | status verification doc |
| `tasks/contracts/ClinicalRuleAsset.md` | contract dependency | verify rule_asset terminology |
| `tasks/contracts/ClinicalTableBatchWorkflow.md` | contract dependency | status verification |
| `tasks/contracts/EvidenceItem-v2-table_cell.md` | contract dependency | status verification |
| `tasks/contracts/LaunchContract-v2.md` | contract dependency | status verification |
| `tasks/contracts/ProductRegistryAndCreator.md` | contract dependency | status verification |
| `tasks/contracts/SelectedSkillSnapshot-v1.md` | contract dependency | status verification |
| `tasks/contracts/TableBatchReportSchema.md` | contract dependency | status verification |
| `tasks/contracts/_TermsLock-v1.md` | governance reference | verify locked fields intersecting PR45a/46a |
| `tasks/ppi-table-batch-five-dimension-productization-plan-2026-05-10.md` | parallel productization stream | align report/resources/shell timeline |
| `tasks/clinical-method-package-and-ppi-table-batch-roadmap-2026-05-10.md` | reference | classify overlap during Phase -1 |
| `tasks/skill-platform-pr29-pr31-handoff-2026-05-10.md` | reference | ensure staging/scope guidance not contradicted |
| `tasks/skill-platform-capability-poc-phase-a0-2026-05-08.md` | reference, distinct from v15 Phase 0 | explicitly disambiguate |
| `backend/scripts/create_bingli_zhikong_0508.py` | out-of-scope unless NL audit includes script-created skills | decide in Phase 0a |

PR1 tracking boundary:

- PR1 intentionally tracks the Phase -1 governance outputs, not the full contract/POC baseline corpus.
- Files marked `contract dependency` / `governance reference` above, plus `tasks/skill-platform-capability-poc-phase-a0-2026-05-08.md` and `tasks/poc-reports/`, must be tracked by a follow-up baseline PR before PR42a starts if they are still untracked at PR1 merge time.
- PR1's description must name that follow-up tracking PR commitment, with owner `plan-author-of-record` and target date 2026-05-14.
- PR42a must not start while these referenced contract/POC artifacts remain ghost references outside git.

## 2.1 Code Anchors for Run/View Consumers

`production_skill_runs_view` consumers must be tracked as service-level and API-level ledger entries.

Required consumers:

- `backend/app/services/skill_run_router_service.py`
- `backend/app/services/session_artifact_service.py`
- `backend/app/services/audit_service.py`
- `backend/app/services/skill_lifecycle_service.py`
- `backend/app/services/general_task_service.py`
- `backend/app/services/scheduled_task_service.py`
- `backend/app/services/run_artifact_service.py`
- `backend/app/services/skill_normalizer/ops_scan.py`
- `backend/app/api/v1/chat.py`
- `backend/app/api/v1/general_tasks.py` because it exposes `general_task_service.py` outputs that consume `production_skill_runs_view`

PR42a ledger schema must support one of:

```yaml
view_dependencies:
  production_skill_runs_view:
    consumers:
      - backend/app/services/skill_run_router_service.py
      - backend/app/api/v1/chat.py
```

or per-capability:

```yaml
consumers:
  - kind: db_view
    name: production_skill_runs_view
    files:
      - backend/app/services/audit_service.py
indirect_view_dependencies:
  - api_file: backend/app/api/v1/general_tasks.py
    service_file: backend/app/services/general_task_service.py
    view: production_skill_runs_view
```

Not-to-do:

```text
Do not modify production_skill_runs_view or its downstream service/API queries before PR42a records its consumers.
```

---

## 3. Concept Map

Status values:

- `stable`: current code fact and intended to remain the owner
- `existing`: current code fact, but not yet the target abstraction
- `planned`: target abstraction not implemented yet
- `tentative`: named for planning only; final owner/boundary must be decided by a later PR

| Concept | Owner | Source | Solves | Does not solve | Status |
|---|---|---|---|---|---|
| ProductRegistry | backend product catalog | `product_registry_v1.py` | product state/create entry/missing product capabilities | skill instance resources | stable |
| CapabilityMatrix | admin product matrix UI | `/skill-platform/capabilities` | product overview | per-skill readiness | existing |
| Capability Ledger | repo governance | yaml + lint | endpoint/frontend/flag accountability | runtime truth | planned |
| SkillSurface | skill instance routing view | skill/version/product/launch_contract | edit/run/report shell | product readiness | planned |
| SkillResources | skill instance durable resources | per-kind fan-out | KB/package/rule/data resources | run/dryrun artifacts | planned |
| SkillRunArtifacts | run/dryrun artifact view | candidate sources only; PR47a may add/remove/rename any source. Current candidates, non-prescriptive: `review_runs`, `method_dryrun_runs`, `session_artifacts`, `artifact_versions`, `external_run_artifacts`, and files resolved by `run_artifact_service.py` under `settings.storage_root / "artifacts" / run_id` | authoring dryrun/formal run outputs | durable skill resources | tentative; PR47a owns final boundary |
| ReadinessChecklist | publish gate explanation | typed publish errors + map | publish blockers/fix path | replacing publish_gate | planned |

Rules:

- dryrun is artifact/readiness, not resource
- ProductRegistry status wins for product card state
- SkillSurface wins for editor/run shell
- SkillResources action state wins for specific resource actions, constrained by SkillSurface
- publish_gate wins over ReadinessChecklist
- user-visible publish errors must flow through ReadinessChecklist mapping when mapping exists
- if mapping is missing, UI displays stable error code plus “请联系管理员处理此发布阻塞”
- `deprecated` / `sunset` are reserved names at both concept (§3) and label (§4.1) level, not used in V0

---

## 4. UI/UX Interaction Rules

Current code facts:

- `CapabilityMatrixClient` already shows product-level status, availability, missing capabilities, input type, dependency type, and an “打开” button when `item.available`.
- ProductRegistry payload exposes `support_status`, `pilot_signoff_required`, `canonical_creation_url`, `missing_capabilities`, `available`, and `coming_soon`.
- `product_registry.py` defines the `ProductEntry` dataclass and `payload()` derivation; `product_registry_v1.py` registers the current product instances.
- `available` is derived in `payload()`: `support_status in {"supported", "pilot"} and not missing_capabilities`. It is not an independent ProductRegistry source field.
- `missing_capabilities` in payload is the static tuple from `product_registry_v1.py` plus runtime injection such as `feature_flag_disabled:{flag_name}` when an enabled feature flag is off. UI must consume payload-derived values, not static dataclass fields.
- Current `coming_soon` is derived as `support_status in {"planned", "missing"} or non-empty missing_capabilities`. It is not an independent lifecycle state and must not be used alone as the display label source.
- `/skill-platform/drafts` checks only `product_payload["available"]`; it does not enforce `pilot_signoff_required`. That field is currently informational for creation, not a backend gate.
- ProductRegistry `pilot_signoff_required` is a product-governance admission signal. It is different from chart-skill `clinical_signoff`, which is method-level clinical signoff shown in the chart-skill workbench.
- The current “打开” button points to `canonical_creation_url`; in this matrix it is effectively a creation-entry action, not “open an existing skill”.
- `/skill-platform/drafts` rejects unavailable products with `product_not_available`, so the matrix should disable creation before the user hits a 400/422 style failure.

UX diagnosis:

- Existing matrix is adequate as an admin matrix.
- It is not adequate as a doctor workflow page because “缺口” is raw capability text, not a root-cause/fix-path explanation.
- It has no progressive disclosure: all technical axes are shown in one table row.
- It does not distinguish planned product, pilot product with missing ops/config, supported product with dependency gaps, and available product that requires signoff.

Phase 0c UI scope:

Option chosen: **data + lightweight frontend copy**.

Allowed:

- ProductRegistry status/data correction
- backend or frontend mapping from `missing_capabilities` to doctor-facing reason text
- optional `not_ready_human_reason` / `display_reason` field if it is derived from existing ProductRegistry state
- small frontend copy mapping in existing `CapabilityMatrixClient`
- button label text changes such as “打开” -> “创建” or “进入创建”
- row-level badge
- hover/focus tooltip
- small inline muted text under the product name, max 30 Chinese characters, single line, muted foreground color, no link
- tooltip / hover copy; no character cap, but must stay factual and non-imperative
- badge copy that distinguishes product-governance pilot admission from chart-skill method-level clinical signoff

Not allowed:

- new route
- new SkillSurface dependency
- new creation flow
- new wizard
- button route/onClick changes beyond existing `canonical_creation_url`
- top banner
- modal
- large popover or wizard-like imperative content
- generic `签核` copy in CapabilityMatrix when it means ProductRegistry pilot admission

## 4.1 ProductRegistry State to Display Label

Phase 0c must use this table. Do not infer labels ad hoc in frontend code.

The `available` and `current coming_soon bool` columns are informational verification columns. `available` is derived from `support_status` and payload `missing_capabilities`; `coming_soon` is current backend behavior only. UI label derivation must use the payload fields as received and must not re-read static ProductEntry fields.

| support_status | available | missing_capabilities | pilot_signoff_required | current coming_soon bool | display label | Doctor-facing copy |
|---|---:|---|---:|---:|---|---|
| supported | true | [] | false | false | `available` | 可用 |
| supported | true | [] | true | false | `needs_signoff` | 需 Pilot 签核后使用 |
| supported | false | non-empty | * | true | `not_ready` | 未就绪，展示 `not_ready_human_reason` |
| pilot | true | [] | false | false | `pilot_available` | Pilot 可用 |
| pilot | true | [] | true | false | `pilot_available` + secondary `needs_signoff` badge | Pilot 可用，需 Pilot 签核 |
| pilot | false | non-empty | * | true | `pilot_gap` | Pilot 缺口，展示缺口原因 |
| planned | false (derived) | any | * | true | `planned` | 规划中 |
| missing | false (derived) | any | * | true | `not_ready` | 未就绪，展示 `not_ready_human_reason` 或 fallback 文案 |

`coming_soon` decision:

- Phase 0c does **not** introduce a standalone `coming_soon` lifecycle field.
- The current backend `coming_soon` bool is too broad to drive display labels.
- If product wants “即将开放” later, add an explicit field such as `availability_label="coming_soon"` or `eta_label`, in a separate PR.
- Until then, `planned` is the display label for planned products.

Doctor-facing reason text:

- `missing_capabilities` stays engineering-facing and machine-readable.
- UI must show a friendly mapped reason such as “缺少发布前验证入口” rather than raw `runtime_not_productized`.
- If no mapping exists, fallback to “依赖能力未就绪，请联系管理员”，not the raw enum.
- Phase 0c must produce `tasks/skill-platform-missing-capability-human-reasons-2026-05-13.yml` or an equivalent in-code map before changing UI labels.

Initial known mappings:

| missing_capability | Doctor-facing reason |
|---|---|
| `runtime_not_productized` | 运行链路尚未产品化 |
| `creator_template_missing` | 创建模板尚未配置 |
| `feature_flag_disabled:*` | 当前环境未开启该能力 |

Future states:

- `deprecated` / `sunset` are not in Phase 0c. Reserve labels, but do not implement them.

## 4.2 Button / Action State Matrix

Phase 0c must define button behavior before any UI copy patch lands.

| display label | Matrix primary action currently labeled “打开” | Backend creation behavior | Required tooltip / inline copy |
|---|---|---|---|
| `available` | enabled, label should become “创建” or “进入创建” | allowed | none |
| `needs_signoff` | enabled with row-level `需 Pilot 签核` badge and hover/focus tooltip while backend payload `available=true`; if backend later returns `available=false`, this row no longer applies and falls to `not_ready` | currently allowed; full enforcement deferred | “需 Pilot 签核：当前无签核入口，创建后请联系科室管理员或在院内流程中补签/审核” |
| `pilot_available` | enabled with row-level `Pilot` badge | allowed | “Pilot 功能，发布前仍需验证” |
| `pilot_available` + `needs_signoff` | enabled with row-level `Pilot` + `需 Pilot 签核` badges and hover/focus tooltip while backend payload `available=true`; if backend later returns `available=false`, this row no longer applies and falls to `pilot_gap` | currently allowed; full enforcement deferred | “Pilot 功能，需 Pilot 签核：当前无签核入口，创建后请联系科室管理员或在院内流程中补签/审核” |
| `pilot_gap` | disabled | rejected by `product_not_available` | “Pilot 缺口：{friendly missing reason}” |
| `not_ready` | disabled | rejected by `product_not_available` | “未就绪：{friendly missing reason}” |
| `planned` | disabled | rejected by `product_not_available` | “规划中，尚未开放” |

This matrix is intentionally stricter than the backend. The backend still remains authoritative, but the UI must prevent obvious product_not_available requests.

Pilot signoff posture:

- Phase 0c may add frontend guardrails and copy only.
- Phase 0c must not change `/skill-platform/drafts` backend validation.
- Phase 0c must not disable matrix entries solely because `pilot_signoff_required=true` while backend creation is still allowed.
- Backend enforcement for `pilot_signoff_required` requires a separate PR with a typed error such as `signoff_required` and a defined signoff route.
- Until that PR exists, copy should say “请联系科室管理员或在院内流程中补签/审核”, not just “联系管理员”.
- Use `需 Pilot 签核` or `需治理签核` for ProductRegistry `pilot_signoff_required`. Do not use the generic `需签核` label in CapabilityMatrix, because chart-skill already uses `clinical_signoff` / “签核：” for method-level clinical signoff.

---

## 5. Phase 0

## Phase 0a：NL usage audit（1 day）

Precondition: retention sanity check complete.

Method:

- script output for available window
- sample size for manual equivalence:
  - `min(50, max(30, ceil(0.1 * N)))` if N >= 30
  - all rows if N < 30
- confidence target:
  - enough for keep/demote/deprecate recommendation with roughly ±15% binary classification tolerance
  - not enough for percentage-point precision
- equivalence fields:
  - method_type
  - review_type
  - runtime_adapter
  - authoring_source
  - launch_contract.runner_scope

Output:

- available window
- created count
- published count
- alert/restriction count
- ProductRegistry equivalence estimate
- recommendation for `/skills/nl-author`

## Phase 0b：Concept map artifact（0.5 day）

Promote §3 to standalone artifact. No UI implementation.

## Phase 0c：ProductRegistry card quick win（0.5-1 day）

Before changing status, produce criteria:

| Criterion | Meaning |
|---|---|
| `has_creation_url` | Product has concrete create path |
| `create_draft_smoke` | draft creation succeeds |
| `has_runtime_adapter` | runtime adapter registered/routed |
| `has_canonical_package_or_template` | package/template exists when required |
| `has_dryrun_path` | dryrun path exists if claimed |
| `has_publish_path` | publish/readiness path exists |

Rules:

- Do not downgrade `chart_qc_case_review` or `medication_analysis_case_review` without targeted smoke evidence.
- `clinical_table_batch_review` remains available unless smoke fails.
- `clinical_table_batch_review` and other backend-allowed pilot products must not be disabled solely because no pilot signoff route exists yet; use the §4.2 row-level badges/tooltips instead.
- `custom_clinical_method` remains planned until governance policy exists; do not promote it in Phase 0c.
- UI copy can be adjusted only in existing `CapabilityMatrixClient`.
- Phase 0c must follow §4.1 and §4.2 exactly.

Tests to run in-band:

- `backend/tests/unit/test_product_registry_v1.py`
- `backend/tests/unit/test_product_registry_real_demand_validation.py`
- `backend/tests/unit/test_skill_platform_table_batch_backend_smoke.py`
- `backend/tests/unit/test_skill_platform_table_batch_run_smoke.py`
- frontend regression test for CapabilityMatrix pilot signoff behavior:
  - target path: `frontend/src/app/(admin)/skill-platform/capabilities/__tests__/CapabilityMatrixClient.test.tsx` or the nearest existing frontend test harness
  - runner: reuse the existing frontend `tsx + jsdom + @testing-library/react` pattern, as used by `frontend/src/components/skill-editor/PlatformAuthoringPanel.dom.test.tsx`
  - `PlatformAuthoringPanel.dom.test.tsx` is a harness precedent only, not a Phase -1 or Phase 0c pass/fail gate. CapabilityMatrix must have its own self-contained script; existing component-specific DOM tests may fail for unrelated jsdom/component reasons.
  - script: add a concrete npm script such as `"test:capability-matrix": "tsx 'src/app/(admin)/skill-platform/capabilities/__tests__/CapabilityMatrixClient.test.tsx'"`
  - `next/link` handling: stub `next/link` as a plain `<a href={...}>` before rendering `CapabilityMatrixClient`. Rendering real `next/link` under plain `tsx + jsdom` is known to fail with `self is not defined`; importing it is not a sufficient check.
  - fixture: `{ support_status: "pilot", available: true, pilot_signoff_required: true, missing_capabilities: [] }`
  - assertions: creation action remains enabled, `需 Pilot 签核` badge or tooltip is visible, and the action is not disabled solely because no signoff route exists
- do not introduce Jest/Vitest in Phase 0c unless a separate frontend tooling PR is approved; the default path is `tsx + jsdom`
- frontend typecheck for any `CapabilityMatrixClient` change

---

## 6. Foundation V0

```text
PR42a
  ├─ PR42b' delta audit
  ├─ PR45a resources API V0
  └─ PR46a typed publish gate errors
        └─ PR48a hash/overlay ADR
```

## PR42a：Capability Ledger framework

In-scope API files:

```text
backend/app/api/v1/skills.py
backend/app/api/v1/skill_run.py
backend/app/api/v1/skill_runs.py
backend/app/api/v1/skill_studio.py
backend/app/api/v1/chart_studio.py
backend/app/api/v1/skill_eval.py
backend/app/api/v1/skill_test.py
backend/app/api/v1/skill_platform.py
backend/app/api/v1/skill_normalizer.py
backend/app/api/v1/reviews.py
backend/app/api/v1/review_artifacts.py
backend/app/api/v1/general_tasks.py
backend/app/api/v1/kb.py  # only /skills/{id}/kb-* endpoints
```

Service-level view consumers:

- all files in §2.1

Explicit excludes:

- `writing.py`: writing domain.
- `sandbox.py`: sandbox infra unless publish readiness consumes it.
- `chat.py`: API route out-of-scope for endpoint ledger V0, but its `production_skill_runs_view` consumer entries are in-scope.
- `kb.py` endpoints outside `/skills/{skill_id}/kb-*`: admin KB document management paths, not Skill Platform V0 user paths. They should be covered by a KB subsystem ledger later if needed.

Extractor:

- use AST/libcst where possible
- raw grep is insufficient for long-term lint
- extractor must support per-file path-prefix filters; `kb.py` uses the `/skills/{skill_id}/kb-*` endpoint subset
- add `extraction: manual` for endpoints or dynamic registrations that AST extraction cannot resolve
- manual entries must list endpoint path + service anchor in the PR description and require reviewer signoff
- v0 may start simple only if scoped files are explicitly listed and missing extraction cases are documented

## PR42b'：delta audit

Baseline: committed frozen capability matrix.

Delta:

- ProductRegistry status after PR32-41
- flags added/changed since baseline
- `production_skill_runs_view` consumers
- `method_compile_hash` uses
- PPI table-batch package/workbench/report changes

## PR45a：SkillResources API V0

Resources:

- `kb_document`
- `package_file`
- `rule_asset` only if ClinicalRuleAsset status verification says stable; otherwise defer

Do not introduce `rule_asset_source` unless contract verification says that is the correct term.

## PR46a：typed publish gate errors

Requirements:

- user-visible publish failures become `PublishGateError(code, params)`
- HTTP response remains backward compatible
- gate map consumes typed code
- legacy string parsing is migration backstop only

## PR48a：hash/overlay ADR

Precondition:

- PR46a complete if PR48a touches `publish_gate.py` or names typed dryrun/hash errors
- otherwise PR48a must remain pure ADR/read-only script

Decisions:

- no `method_compile_hash` production recalculation in V0
- future active overlay creates new skill_version
- include source provenance
- 2nd approver required later

---

## 7. Rollback / PR Template Requirements

The physical PR template is `.github/pull_request_template.md`. Phase -1 must either update that file with the fields below or require the PR author to copy this table into the PR description for any PR covered by the §1.2 update rule. Long term, prefer updating the physical template so GitHub surfaces the checklist automatically.

Every PR must answer:

| Question | Required |
|---|---|
| Can this be hidden by frontend only? | yes/no |
| Feature flag? | yes/no |
| Writes DB? | yes/no |
| Changes publish gate? | yes/no |
| Affects existing approved dryrun? | yes/no |
| Affects report/provenance? | yes/no |
| Affects `production_skill_runs_view` consumers? | yes/no |
| Ledger updated? | yes/no + ledger anchor |
| Same-PR Phase 0c UI? | yes/no; if yes, attach `test:capability-matrix` output |
| 24h rollback steps | concrete |

---

## 8. Not To Do

1. Do not start PR42a before Phase -1 is complete.
2. Do not merge Phase -1 output while ledger anchors are dead.
3. Do not change ProductRegistry status before qualification criteria.
4. Do not touch `publish_gate.py` in PR48a before PR46a unless PR48a is pure ADR/script.
5. Do not put authoring dryrun into SkillResources.
6. Do not redo the full capability matrix.
7. Do not change `method_compile_hash` production calculation in V0.
8. Do not change `production_skill_runs_view` schema in V0.
9. Do not delete/disable `nl_authoring_alerts` in V0.
10. Do not expose internal feature flag names as user-facing API messages.
11. Do not merge a PR that changes this plan without updating the review ledger, except `[plan-typo-only]` commits per §1.2.
12. Do not merge Phase -1 output unless the review ledger, capability baseline, and Implementation-Order status doc are tracked in git.
13. Do not modify plan §1.2 or ledger §Update Rule without verifying the other side matches.
14. Do not modify `/skill-platform/drafts` pilot signoff backend validation in Phase 0c.
15. Do not disable matrix entries for products whose backend creation is currently allowed solely because `pilot_signoff_required=true` and no signoff route exists.
16. Do not use generic `需签核` in CapabilityMatrix for ProductRegistry pilot admission; use `需 Pilot 签核` or another product-governance-specific label.
17. Do not ship Phase 0c without a frontend regression test that keeps backend-allowed pilot + `pilot_signoff_required` products clickable.
18. Do not introduce Jest/Vitest in Phase 0c unless approved as a separate frontend tooling PR; use the existing `tsx + jsdom` test pattern by default.

---

## 9. Next Review Prompt

```text
请对 tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md v15
和 tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md v11
做严苛 review。

重点：
1. v14 review 的 P2 是否都被合理吸收：§7 是否绑定到现有 `.github/pull_request_template.md`、Open Gov row 8 是否改为剩余实现动作、V4-P0-2 手动关闭是否足够机械。
2. CapabilityMatrix frontend regression test 是否仍复用当前代码库真实可跑的 `tsx + jsdom` 模式，而不是虚构 Jest/Vitest？
3. lint bootstrap 是否同时定义 check 2 和 check 3 的行为？
4. ledger Entry 14 是否真实消费 v14 review，并新增 Entry 15 Planned Next？
5. Phase 0c 的 frontend regression test script 是否具体、可运行、不会无意引入新测试框架？
6. ProductRegistry `available` 派生公式、runtime `missing_capabilities` 注入机制、`pilot_signoff_required` 当前仅 informational 的事实是否仍与代码一致？
7. UI/UX 是否真正减少医生端“能不能点、缺什么、怎么修”的困惑，且不回退 PPI pilot 创建入口？
8. Phase -1 预算和 critical path 是否真实？

输出：
- 总体判断
- P0/P1/P2
- Phase -1 是否可以开工
- UI/UX 交互是否合理
- 还需要补哪些代码事实核查
```
