# Skill Platform Unified Entry / Resource / Readiness Review Ledger v11

Date: 2026-05-12

Status: active review ledger

Schema version: `skill-platform-review-ledger/v1`

Plan: `tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md`

Default owner until reassigned: plan-author-of-record

Purpose: provide an auditable review trail for the unified-entry/resource/readiness plan. Any PR that changes major plan sections must update this ledger in-band.

---

## Entry Schema

```yaml
sequence: <N>
date: YYYY-MM-DD
source:
  kind: chat_review | doc_review | commit_review
  anchor: "chat thread date, document path, or commit"
reviewer: claude | codex | human
verdict: "short verdict"
findings:
  - id: P0-1
    severity: P0 | P1 | P2
    summary: "one-line finding"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
    status: open | closed | superseded
    closed_by:
      - "plan-v15 §Section title, ledger-v11 §Section title, or commit hash"
    relates_to:
      - "optional older finding id"
next_review_slot:
  expected_focus:
    - "what the next reviewer must check"
```

## Update Rule

The ledger is the source of truth for this rule.

Any PR that modifies these plan sections must update this ledger in the same PR:

- plan §0 Executive Decision
- plan §1 Phase -1 Hard Gate
- plan §2 Cross-Plan / Code-Anchor Account
- plan §3 Concept Map
- plan §4 UI/UX Interaction Rules
- plan §5 Phase 0
- plan §6 Foundation V0
- plan §7 Rollback / PR Template Requirements
- plan §8 Not To Do
- plan §9 Next Review Prompt, only when the prompt structure or review scope changes; typo-only/template wording updates are exempt

Phase -1 must include a minimal lint script:

`tasks/contracts/scripts/skill_platform_plan_ledger_lint.py`

v0 lint requirements:

1. Plan diff without ledger diff fails unless HEAD commit message contains `[plan-typo-only]`.
2. Ledger diff must either modify an existing review block's `verdict:` / `findings:` or add a new actual review block with non-`TBD` verdict and non-empty findings. Otherwise it fails unless HEAD commit message contains `[plan-typo-only]`.
3. Compare against `origin/main:<ledger>` or fallback `HEAD~1:<ledger>`. If neither baseline resolves, check 2 treats all working-tree entries as new and check 3 is skipped with a `BOOTSTRAP` info log because the ledger is being committed for the first time. If the baseline last entry was `Planned Next Review`, the working tree must consume that same sequence with non-`TBD` verdict and non-empty findings.
4. `fact_check_anchors` plain file paths that point to missing files fail; dynamic strings and command snippets are warnings. More than 3 skipped warning anchors fails.

Execution mode:

- Phase -1: Python script, manual / pre-commit local invocation.
- PR42a: CI integration and richer endpoint/capability lint.

## Ledger Self-Review

At every fifth review entry, or before Foundation V0 starts, review this ledger for:

- dead anchors
- open findings without owner
- stale TBD owner/deadline
- next_review_slot not consumed
- source documents missing from the account

First scheduled self-review: Entry 10 or before Foundation V0, whichever comes first. Entry 10 is now consumed; next scheduled self-review is Entry 15 or before Foundation V0, whichever comes first.

---

## Source Documents

| Artifact | Role |
|---|---|
| `tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md` | Current unified-entry/resource/readiness plan |
| `tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md` | This review ledger |
| `tasks/contracts/scripts/skill_platform_plan_ledger_lint.py` | Phase -1 ledger lint v0 script |
| `tasks/skill-platform-implementation-order-status-2026-05-12.md` | Phase -1 Implementation-Order status verification doc |
| `tasks/skill-platform-nl-authoring-retention-sanity-2026-05-12.md` | Phase -1 NL authoring telemetry retention sanity check |
| `tasks/skill-platform-phase-minus-one-cross-plan-code-anchor-account-2026-05-12.md` | Phase -1 cross-plan / code-anchor account |
| `tasks/skill-platform-missing-capability-human-reasons-2026-05-13.yml` | Phase 0c doctor-facing missing-capability reason map |
| `tasks/skill-platform-capability-matrix-as-of-2026-05-08.md` | Capability matrix baseline, must be frozen and tracked in Phase -1 |
| `tasks/skill-platform-capability-ppi-creator-ui-plan-v0-2026-05-08.md` | Historical PPI creator UI plan |
| `tasks/skill-platform-capability-ppi-creator-ui-plan-v1-2026-05-08.md` | Historical PPI creator UI plan |
| `tasks/skill-platform-capability-ppi-creator-ui-plan-v2-2026-05-08.md` | Historical PPI creator UI plan |
| `tasks/skill-platform-capability-ppi-creator-ui-plan-v3-2026-05-08.md` | PPI creator UI predecessor / reference |
| `tasks/contracts/Implementation-Order.md` | Contract implementation order for PPI table-batch |
| `tasks/ppi-table-batch-five-dimension-productization-plan-2026-05-10.md` | PPI five-dimension productization plan |

## Code Anchors

Selection rule: include a code anchor when it is referenced by at least two findings, when Phase -1 status verification depends on it, or when it is listed as a PR42a in-scope API file.

| Anchor | Why it matters |
|---|---|
| `backend/app/services/skill_normalizer/product_registry.py` | ProductEntry payload derives `available` and `coming_soon` |
| `backend/app/services/skill_normalizer/product_registry_v1.py` | ProductRegistry status and product cards |
| `frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx` | Existing product matrix UI and current “打开” action |
| `frontend/package.json` | Existing frontend test scripts use `tsx`; Phase 0c must add a concrete CapabilityMatrix script |
| `frontend/src/components/skill-editor/PlatformAuthoringPanel.dom.test.tsx` | Existing `tsx + jsdom + @testing-library/react` DOM test pattern |
| `frontend/src/components/chart-skill/DraftPipelineSidebar.tsx` | Existing chart-skill method-level `clinical_signoff` badge |
| `frontend/src/components/chart-skill/ChartRulePreviewButton.tsx` | Existing chart-skill “签核：” copy for method-level clinical signoff |
| `backend/app/api/v1/skills.py` | PR42a in-scope Skills API |
| `backend/app/api/v1/skill_run.py` | PR42a in-scope skill run API |
| `backend/app/api/v1/skill_runs.py` | PR42a in-scope skill runs API |
| `backend/app/api/v1/skill_studio.py` | PR42a in-scope Skill Studio API |
| `backend/app/api/v1/chart_studio.py` | PR42a in-scope Chart Studio API |
| `backend/app/api/v1/skill_eval.py` | PR42a in-scope skill eval API |
| `backend/app/api/v1/skill_test.py` | PR42a in-scope skill test API |
| `backend/app/api/v1/skill_platform.py` | `product_not_available` draft creation rejection |
| `backend/app/api/v1/skill_normalizer.py` | PR42a in-scope skill normalizer API |
| `backend/app/api/v1/reviews.py` | PR42a in-scope reviews API |
| `backend/app/api/v1/review_artifacts.py` | PR42a in-scope review artifacts API |
| `backend/app/api/v1/kb.py` | PR42a in-scope only for `/skills/{id}/kb-*` endpoints |
| `backend/app/services/skill_normalizer/publish_gate.py` | Publish gate error source |
| `backend/app/core/database_pg.py` | `production_skill_runs_view`, dryrun/cache tables |
| `backend/app/services/skill_run_router_service.py` | skill run routing consumer |
| `backend/app/services/audit_service.py` | audit consumer of `production_skill_runs_view` |
| `backend/app/services/skill_lifecycle_service.py` | lifecycle consumer of `production_skill_runs_view` |
| `backend/app/services/general_task_service.py` | general task service consumer of `production_skill_runs_view` |
| `backend/app/services/scheduled_task_service.py` | scheduled task consumer of `production_skill_runs_view` |
| `backend/app/services/skill_normalizer/ops_scan.py` | ops scan consumer of `production_skill_runs_view` |
| `backend/app/api/v1/general_tasks.py` | API exposure path for general task service outputs |
| `backend/app/api/v1/chat.py` | API consumer of `production_skill_runs_view` |
| `backend/app/services/run_artifact_service.py` | run artifact file resolution under `settings.storage_root / "artifacts" / run_id` |
| `backend/app/services/session_artifact_service.py` | `session_artifacts` / `artifact_versions` artifact source |
| `tasks/skill-platform-capability-matrix-as-of-2026-05-08.md` | frozen capability-matrix baseline |

---

## Review Entries

## Entry 1 — v1 Review

```yaml
sequence: 1
date: 2026-05-11
source:
  kind: chat_review
  anchor: "user-pasted review in planning thread"
reviewer: claude
verdict: "major revision required"
findings:
  - id: V1-P0-1
    severity: P0
    summary: "SkillSurface / product_id / runtime_adapter relationship unresolved"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/product_registry_v1.py"
    status: closed
    closed_by:
      - "plan-v15 §3 Concept Map"
  - id: V1-P0-2
    severity: P0
    summary: "ReadinessChecklist vs publish_gate double-source risk"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/publish_gate.py"
    status: closed
    closed_by:
      - "plan-v15 §6 Foundation V0 / PR46a"
  - id: V1-P0-3
    severity: P0
    summary: "Overlay design too vague for hash chain / dryrun invalidation / audit"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/publish_gate.py"
      - "backend/app/core/database_pg.py"
    status: closed
    closed_by:
      - "plan-v15 §6 Foundation V0 / PR48a"
next_review_slot:
  expected_focus:
    - "verify hash and surface corrections"
```

## Entry 2 — v2 Review

```yaml
sequence: 2
date: 2026-05-11
source:
  kind: chat_review
  anchor: "user-pasted v2 review in planning thread"
reviewer: claude
verdict: "direction improved but hard blockers remained"
findings:
  - id: V2-P0-1
    severity: P0
    summary: "method_compile_hash redefinition could stale existing dryrun/cache/export rows"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/publish_gate.py"
      - "backend/app/core/database_pg.py"
    status: closed
    closed_by:
      - "plan-v15 §6 Foundation V0 / PR48a"
  - id: V2-P0-2
    severity: P0
    summary: "SkillSurface as a flat enum was not dimensionally valid"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/product_registry_v1.py"
    status: closed
    closed_by:
      - "plan-v15 §3 Concept Map"
  - id: V2-P0-3
    severity: P0
    summary: "publish_gate error codes included parameterized / colon / f-string cases"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/publish_gate.py"
    status: closed
    closed_by:
      - "plan-v15 §6 Foundation V0 / PR46a"
next_review_slot:
  expected_focus:
    - "verify enforcement and product visibility"
```

## Entry 3 — v3 Review

```yaml
sequence: 3
date: 2026-05-12
source:
  kind: chat_review
  anchor: "user-pasted v3 review in planning thread"
reviewer: claude
verdict: "principles improved but enforcement still weak"
findings:
  - id: V3-P0-1
    severity: P0
    summary: "Zero-drift hash principle conflicted with canonical/effective dual-field language"
    fact_check_anchors:
      - "backend/app/core/database_pg.py"
      - "backend/app/services/skill_normalizer/publish_gate.py"
    status: closed
    closed_by:
      - "plan-v15 §6 Foundation V0 / PR48a"
  - id: V3-P0-2
    severity: P0
    summary: "Surface orthogonal fields lacked legal combination matrix"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/product_registry_v1.py"
    status: closed
    closed_by:
      - "plan-v15 §3 Concept Map"
  - id: V3-P0-3
    severity: P0
    summary: "Error-code normalization still relied too much on strings and AST lint"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/publish_gate.py"
    status: closed
    closed_by:
      - "plan-v15 §6 Foundation V0 / PR46a"
  - id: V3-P0-4
    severity: P0
    summary: "V0 had no user-visible improvement"
    fact_check_anchors:
      - "frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx"
    status: closed
    closed_by:
      - "plan-v15 §4 UI/UX Interaction Rules"
fact_corrections:
  - "`production_skill_runs_view` had more consumers than the plan originally listed."
  - "Clinical rollback was missing and is now covered by the PR template table."
next_review_slot:
  expected_focus:
    - "verify plan governance and concept ownership"
```

## Entry 4 — v4 Product/Methodology Review

```yaml
sequence: 4
date: 2026-05-12
source:
  kind: chat_review
  anchor: "user-pasted product/methodology review in planning thread"
reviewer: claude
verdict: "plan governance and abstraction ownership were the bigger issue"
findings:
  - id: V4-P0-1
    severity: P0
    summary: "Plan review provenance was not auditable"
    fact_check_anchors:
      - "tasks/"
    status: closed
    closed_by:
      - "ledger-v11 §Entry Schema"
      - "ledger-v11 §Update Rule"
  - id: V4-P0-2
    severity: P0
    summary: "Multiple PPI creator UI plans coexist without clear supersession"
    fact_check_anchors:
      - "tasks/skill-platform-capability-ppi-creator-ui-plan-v0-2026-05-08.md"
      - "tasks/skill-platform-capability-ppi-creator-ui-plan-v1-2026-05-08.md"
      - "tasks/skill-platform-capability-ppi-creator-ui-plan-v2-2026-05-08.md"
      - "tasks/skill-platform-capability-ppi-creator-ui-plan-v3-2026-05-08.md"
    status: closed
    closed_by:
      - "plan-v15 §1.1 Six Required Outputs"
      - "tasks/skill-platform-capability-ppi-creator-ui-plan-v0-2026-05-08.md STATUS header"
      - "tasks/skill-platform-capability-ppi-creator-ui-plan-v1-2026-05-08.md STATUS header"
      - "tasks/skill-platform-capability-ppi-creator-ui-plan-v2-2026-05-08.md STATUS header"
      - "tasks/skill-platform-capability-ppi-creator-ui-plan-v3-2026-05-08.md STATUS header"
  - id: V4-P0-3
    severity: P0
    summary: "PR42b duplicated the existing capability matrix"
    fact_check_anchors:
      - "tasks/skill-platform-capability-matrix-as-of-2026-05-08.md"
    status: closed
    closed_by:
      - "plan-v15 §6 Foundation V0 / PR42b'"
  - id: V4-P0-4
    severity: P0
    summary: "PR42b and PR43 formed a circular dependency around 90-day NL audit"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/alerting.py"
      - "backend/app/services/skill_normalizer/restriction.py"
    status: closed
    closed_by:
      - "plan-v15 §5 Phase 0 / Phase 0a"
  - id: V4-P0-5
    severity: P0
    summary: "Relationship to Implementation-Order and PPI productization plan was not stated"
    fact_check_anchors:
      - "tasks/contracts/Implementation-Order.md"
      - "tasks/ppi-table-batch-five-dimension-productization-plan-2026-05-10.md"
    status: closed
    closed_by:
      - "plan-v15 §2 Cross-Plan / Code-Anchor Account"
  - id: V4-P0-6
    severity: P0
    summary: "Concept overlap across ProductRegistry, CapabilityMatrix, Ledger, Surface, Resources, Readiness"
    fact_check_anchors:
      - "frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx"
    status: closed
    closed_by:
      - "plan-v15 §3 Concept Map"
next_review_slot:
  expected_focus:
    - "verify Phase -1 readiness"
```

## Entry 5 — v5 Review

```yaml
sequence: 5
date: 2026-05-12
source:
  kind: chat_review
  anchor: "user-pasted v5 + ledger strict review in planning thread"
reviewer: claude
verdict: "v5 is directionally executable but Phase -1 must be expanded"
findings:
  - id: V5-P0-1
    severity: P0
    summary: "Implementation-Order status must be a Phase -1 verification action, not a silent assumption"
    fact_check_anchors:
      - "tasks/contracts/Implementation-Order.md"
    status: closed
    closed_by:
      - "plan-v15 §1 Phase -1 Hard Gate / Implementation-Order Status Verification"
  - id: V5-P0-2
    severity: P0
    summary: "Review ledger lacked schema, update rule, anchors, next slot, and owners"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
    status: closed
    closed_by:
      - "ledger-v11 §Entry Schema"
      - "ledger-v11 §Update Rule"
  - id: V5-P0-3
    severity: P0
    summary: "PR46a and PR48a should not run in parallel if PR48a touches publish_gate"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/publish_gate.py"
    status: closed
    closed_by:
      - "plan-v15 §6 Foundation V0"
  - id: V5-P1-1
    severity: P1
    summary: "NL audit budget and data retention assumptions were unrealistic"
    fact_check_anchors:
      - "backend/app/core/database_pg.py"
      - "backend/app/services/skill_normalizer/alerting.py"
    status: closed
    closed_by:
      - "plan-v15 §1 Phase -1 Hard Gate / NL Retention Sanity Check"
      - "plan-v15 §5 Phase 0 / Phase 0a"
  - id: V5-P1-2
    severity: P1
    summary: "ProductRegistry quick win lacked qualification criteria"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/product_registry_v1.py"
    status: closed
    closed_by:
      - "plan-v15 §5 Phase 0 / Phase 0c"
  - id: V5-P1-3
    severity: P1
    summary: "Authoring dryrun was incorrectly treated as a SkillResource"
    fact_check_anchors:
      - "backend/app/services/table_batch_authoring_readiness_service.py"
    status: closed
    closed_by:
      - "plan-v15 §3 Concept Map / Dryrun is artifact, not resource"
  - id: V5-P1-4
    severity: P1
    summary: "Capability matrix baseline needed freeze mechanism"
    fact_check_anchors:
      - "tasks/skill-platform-capability-matrix-as-of-2026-05-08.md"
    status: closed
    closed_by:
      - "plan-v15 §1 Phase -1 Hard Gate / Capability-Matrix Baseline Freeze"
  - id: V5-P1-5
    severity: P1
    summary: "PR42a scope excluded key files without reasons, especially chat.py"
    fact_check_anchors:
      - "backend/app/api/v1/chat.py"
      - "backend/app/services/skill_run_router_service.py"
    status: closed
    closed_by:
      - "plan-v15 §2 Cross-Plan / Code-Anchor Account"
      - "plan-v15 §6 Foundation V0 / PR42a"
next_review_slot:
  expected_focus:
    - "Can Phase -1 start?"
    - "Are any Phase -1 outputs still underspecified?"
```

## Entry 6 — v6 + Ledger v2 Review

```yaml
sequence: 6
date: 2026-05-12
source:
  kind: chat_review
  anchor: "user-pasted v6 + ledger v2 strict review in planning thread"
reviewer: claude
verdict: "v6 aligned governance/code facts/PR order, but three P0s blocked Phase -1"
findings:
  - id: V6-P0-1
    severity: P0
    summary: "Capability-matrix baseline freeze used current HEAD for an untracked/as-authored document"
    fact_check_anchors:
      - "tasks/skill-platform-capability-matrix-as-of-2026-05-08.md"
      - "tasks/skill-platform-capability-matrix-as-of-2026-05-08.md"
    status: closed
    closed_by:
      - "plan-v15 §1 Phase -1 Hard Gate / Capability-Matrix Baseline Freeze"
  - id: V6-P0-2
    severity: P0
    summary: "PR42a scope undercounted production_skill_runs_view service consumers"
    fact_check_anchors:
      - "backend/app/services/skill_run_router_service.py"
      - "backend/app/services/audit_service.py"
      - "backend/app/services/general_task_service.py"
      - "backend/app/api/v1/chat.py"
    status: closed
    closed_by:
      - "plan-v15 §2 Cross-Plan / Code-Anchor Account"
      - "plan-v15 §6 Foundation V0 / PR42a"
  - id: V6-P0-3
    severity: P0
    summary: "Plan and ledger update rules were inconsistent and lacked minimal lint"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
    status: closed
    closed_by:
      - "ledger-v11 §Update Rule"
      - "plan-v15 §1 Phase -1 Hard Gate / Ledger Update Rule"
  - id: V6-P1-1
    severity: P1
    summary: "Closed_by anchors were dead markdown slugs"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
    status: closed
    closed_by:
      - "ledger-v11 §Review Entries"
  - id: V6-P1-2
    severity: P1
    summary: "Open Governance Actions had TBD owners/deadlines"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
    status: closed
    closed_by:
      - "ledger-v11 §Open Governance Actions"
  - id: V6-P1-3
    severity: P1
    summary: "SkillRunArtifacts source/owner/API boundary was ambiguous"
    fact_check_anchors:
      - "backend/app/api/v1/review_artifacts.py"
      - "backend/app/services/session_artifact_service.py"
    status: closed
    closed_by:
      - "plan-v15 §3 Concept Map"
  - id: V6-P1-4
    severity: P1
    summary: "rule_asset_source terminology was introduced before contract verification"
    fact_check_anchors:
      - "tasks/contracts/ClinicalRuleAsset.md"
    status: closed
    closed_by:
      - "plan-v15 §1 Phase -1 Hard Gate / Implementation-Order Status Verification"
      - "plan-v15 §6 Foundation V0 / PR45a"
  - id: V6-P1-5
    severity: P1
    summary: "Phase 0c UI copy scope contradicted no-UI claim"
    fact_check_anchors:
      - "frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx"
    status: closed
    closed_by:
      - "plan-v15 §4 UI/UX Interaction Rules"
  - id: V6-P1-6
    severity: P1
    summary: "Entry 6 was incorrectly reserved as planned instead of current review"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
    status: closed
    closed_by:
      - "ledger-v11 §Entry 6"
  - id: V6-P1-7
    severity: P1
    summary: "general_tasks.py exclusion reason contradicted production_skill_runs_view usage"
    fact_check_anchors:
      - "backend/app/services/general_task_service.py"
    status: closed
    closed_by:
      - "plan-v15 §6 Foundation V0 / PR42a"
next_review_slot:
  expected_focus:
    - "baseline freeze correctness"
    - "production_skill_runs_view service consumers"
    - "ledger update rule and lint v0"
    - "UI/UX quick win scope"
```

## Entry 7 — v7 + Ledger v3 Review

```yaml
sequence: 7
date: 2026-05-12
source:
  kind: chat_review
  anchor: "user-pasted v7 + ledger v3 strict review in planning thread"
reviewer: claude
verdict: "no P0 blockers; Phase -1 can start after five P1 execution details are folded into Phase -1 outputs"
findings:
  - id: V7-P1-1
    severity: P1
    summary: "Ledger lint v0 was too narrow and did not define path, execution mode, Planned Next consumption, or anchor checks"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
    status: closed
    closed_by:
      - "plan-v15 §1.2 Ledger Update Rule"
      - "ledger-v11 §Update Rule"
    relates_to:
      - "V6-P0-3"
  - id: V7-P1-2
    severity: P1
    summary: "UI/UX lacked ProductRegistry field to display-label mapping and could misuse coming_soon"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/product_registry.py"
      - "frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx"
    status: closed
    closed_by:
      - "plan-v15 §4.1 ProductRegistry State to Display Label"
    relates_to:
      - "V6-P1-5"
  - id: V7-P1-3
    severity: P1
    summary: "UI/UX lacked button-level action matrix for existing matrix primary action and create draft action"
    fact_check_anchors:
      - "frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx"
      - "backend/app/api/v1/skill_platform.py"
    status: closed
    closed_by:
      - "plan-v15 §4.2 Button / Action State Matrix"
  - id: V7-P1-4
    severity: P1
    summary: "Capability-matrix baseline remained untracked, making sha256-only freeze fragile"
    fact_check_anchors:
      - "tasks/skill-platform-capability-matrix-as-of-2026-05-08.md"
      - "tasks/skill-platform-capability-matrix-as-of-2026-05-08.md"
    status: closed
    closed_by:
      - "plan-v15 §1.4 Capability-Matrix Baseline Freeze"
      - "ledger-v11 §Code Anchors"
    relates_to:
      - "V5-P1-4"
      - "V6-P0-1"
  - id: V7-P1-5
    severity: P1
    summary: "PR42a still left general_tasks.py out of API scope despite service-level view dependency"
    fact_check_anchors:
      - "backend/app/api/v1/general_tasks.py"
      - "backend/app/services/general_task_service.py"
    status: closed
    closed_by:
      - "plan-v15 §2.1 Code Anchors for Run/View Consumers"
      - "plan-v15 §6 Foundation V0 / PR42a"
    relates_to:
      - "V6-P1-7"
next_review_slot:
  expected_focus:
    - "Can Phase -1 start with v8/v4?"
    - "Does ledger lint v0 have enough enforcement for Phase -1?"
    - "Are ProductRegistry labels and action states doctor-safe?"
    - "Are the required tracked files explicitly part of Phase -1 DoD?"
```

## Entry 8 — v8 + Ledger v4 Review

```yaml
sequence: 8
date: 2026-05-12
source:
  kind: chat_review
  anchor: "user-pasted v8 + ledger v4 strict review in planning thread"
reviewer: claude
verdict: "no P0 blockers; Phase -1 can start, but lint v0 must become Python and three execution details must be folded into Phase -1"
findings:
  - id: V8-P1-1
    severity: P1
    summary: "UI/UX current code facts omitted that pilot_signoff_required is informational and not enforced by /skill-platform/drafts"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/product_registry.py"
      - "backend/app/api/v1/skill_platform.py"
    status: closed
    closed_by:
      - "plan-v15 §4 UI/UX Interaction Rules"
      - "plan-v15 §8 Not To Do"
    relates_to:
      - "V7-P1-2"
      - "V7-P1-3"
  - id: V8-P1-2
    severity: P1
    summary: "Ledger lint v0 requirements exceeded practical bash script capability"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
    status: closed
    closed_by:
      - "plan-v15 §1.2 Ledger Update Rule"
      - "ledger-v11 §Update Rule"
    relates_to:
      - "V7-P1-1"
  - id: V8-P1-3
    severity: P1
    summary: "SkillRunArtifacts source list was too concrete for a tentative concept"
    fact_check_anchors:
      - "backend/app/services/run_artifact_service.py"
      - "backend/app/services/session_artifact_service.py"
      - "backend/app/core/database_pg.py"
    status: closed
    closed_by:
      - "plan-v15 §3 Concept Map"
    relates_to:
      - "V6-P1-3"
  - id: V8-P1-4
    severity: P1
    summary: "Ledger Code Anchors did not include all PR42a in-scope API files"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
    status: closed
    closed_by:
      - "ledger-v11 §Code Anchors"
next_review_slot:
  expected_focus:
    - "Can Phase -1 start with v10/v6?"
    - "Does v10 avoid disabling backend-allowed pilot products?"
    - "Is lint v0 algorithm implementable against origin/main fallback?"
    - "Are ProductRegistry derived fields described accurately?"
```

## Entry 9 — v9 + Ledger v5 Review

```yaml
sequence: 9
date: 2026-05-12
source:
  kind: chat_review
  anchor: "user-pasted v9 + ledger v5 strict review in planning thread"
reviewer: claude
verdict: "one P0 blocked Phase -1 because Phase 0c would disable backend-allowed pilot products; four P1s required execution-spec fixes"
findings:
  - id: V9-P0-1
    severity: P0
    summary: "Phase 0c button matrix would disable clinical_table_batch_review because pilot_signoff_required has no route despite backend allowing creation"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/product_registry.py"
      - "backend/app/services/skill_normalizer/product_registry_v1.py"
      - "backend/app/api/v1/skill_platform.py"
      - "frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx"
    status: closed
    closed_by:
      - "plan-v15 §4.2 Button / Action State Matrix"
      - "plan-v15 §5 Phase 0 / Phase 0c"
      - "plan-v15 §8 Not To Do"
  - id: V9-P1-1
    severity: P1
    summary: "Current code facts omitted available derivation and runtime missing_capabilities injection"
    fact_check_anchors:
      - "backend/app/services/skill_normalizer/product_registry.py"
      - "backend/app/services/skill_normalizer/product_registry_v1.py"
    status: closed
    closed_by:
      - "plan-v15 §4 UI/UX Interaction Rules"
      - "plan-v15 §4.1 ProductRegistry State to Display Label"
  - id: V9-P1-2
    severity: P1
    summary: "Lint v0 check 2/3 algorithms were underspecified for new-entry-only and baseline comparison"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
    status: closed
    closed_by:
      - "plan-v15 §1.2 Ledger Update Rule"
      - "ledger-v11 §Update Rule"
  - id: V9-P1-3
    severity: P1
    summary: "Ledger Source Documents omitted Phase -1 lint script and Implementation-Order status doc"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
    status: closed
    closed_by:
      - "ledger-v11 §Source Documents"
  - id: V9-P1-4
    severity: P1
    summary: "Phase 0c visual elements were underspecified and could turn lightweight copy into modal/banner UI"
    fact_check_anchors:
      - "frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx"
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
    status: closed
    closed_by:
      - "plan-v15 §4 UI/UX Interaction Rules"
next_review_slot:
  expected_focus:
    - "Can Phase -1 start with v10/v6?"
    - "Does Phase 0c preserve clinical_table_batch_review entry access?"
    - "Are lint v0 algorithms concrete enough to implement?"
    - "Are Source Documents and Code Anchors complete enough for Phase -1?"
```

## Entry 10 — v10 + Ledger v6 Review

```yaml
sequence: 10
date: 2026-05-12
source:
  kind: chat_review
  anchor: "user-pasted v10 + ledger v6 strict review in planning thread"
reviewer: claude
verdict: "no P0 blockers; v10 closed the pilot-product regression, but Phase -1 needed lint bootstrap, frontend non-regression enforcement, and signoff terminology clarification"
findings:
  - id: V10-P1-1
    severity: P1
    summary: "Ledger lint v0 did not handle the first commit where no baseline ledger exists"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
      - "tasks/contracts/scripts/skill_platform_plan_ledger_lint.py"
    status: closed
    closed_by:
      - "plan-v15 §1.2 Ledger Update Rule"
      - "ledger-v11 §Update Rule"
  - id: V10-P1-2
    severity: P1
    summary: "The rule forbidding backend-allowed pilot products from being disabled had no frontend test enforcement"
    fact_check_anchors:
      - "frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx"
      - "backend/app/services/skill_normalizer/product_registry_v1.py"
      - "backend/app/api/v1/skill_platform.py"
    status: closed
    closed_by:
      - "plan-v15 §5 Phase 0 / Phase 0c tests"
      - "plan-v15 §8 Not To Do"
  - id: V10-P1-3
    severity: P1
    summary: "CapabilityMatrix generic 需签核 wording could be confused with chart-skill method-level clinical_signoff"
    fact_check_anchors:
      - "frontend/src/components/chart-skill/DraftPipelineSidebar.tsx"
      - "frontend/src/components/chart-skill/ChartRulePreviewButton.tsx"
      - "frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx"
    status: closed
    closed_by:
      - "plan-v15 §4 UI/UX Interaction Rules"
      - "plan-v15 §4.2 Button / Action State Matrix"
  - id: V10-P2-4
    severity: P2
    summary: "Open Governance Actions referenced PR42c even though the v10 plan no longer had PR42c"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
    status: closed
    closed_by:
      - "ledger-v11 §Open Governance Actions"
  - id: V10-P2-8
    severity: P2
    summary: "kb.py scope needed to explain why non-skill-binding /kb/* endpoints are excluded from PR42a"
    fact_check_anchors:
      - "backend/app/api/v1/kb.py"
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
    status: closed
    closed_by:
      - "plan-v15 §6 Foundation V0 / PR42a"
next_review_slot:
  expected_focus:
    - "Can Phase -1 start with v11/v7?"
    - "Does lint v0 bootstrap handling work without weakening later ledger consumption?"
    - "Does Phase 0c mechanically protect backend-allowed pilot products from frontend disable regressions?"
    - "Is ProductRegistry pilot admission wording clearly separated from chart-skill clinical signoff?"
    - "Are remaining Source Documents and Code Anchors complete enough for Phase -1?"
```

## Entry 11 — v11 + Ledger v7 Review

```yaml
sequence: 11
date: 2026-05-12
source:
  kind: chat_review
  anchor: "user-pasted v11 + ledger v7 strict review in planning thread"
reviewer: claude
verdict: "no P0 blockers; v11 closed prior UX/governance findings, but frontend regression test runner and lint bootstrap check 2 needed clarification"
findings:
  - id: V11-P1-A
    severity: P1
    summary: "Phase 0c required a CapabilityMatrix frontend regression test without naming a runnable script or runner"
    fact_check_anchors:
      - "frontend/package.json"
      - "frontend/src/components/skill-editor/PlatformAuthoringPanel.dom.test.tsx"
      - "frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx"
    status: closed
    closed_by:
      - "plan-v15 §5 Phase 0 / Phase 0c tests"
      - "plan-v15 §8 Not To Do"
  - id: V11-P1-B
    severity: P1
    summary: "Lint bootstrap defined check 3 behavior but left check 2 behavior ambiguous when no baseline ledger exists"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
    status: closed
    closed_by:
      - "plan-v15 §1.2 Ledger Update Rule"
      - "ledger-v11 §Update Rule"
  - id: V11-P2-1
    severity: P2
    summary: "Tooltip copy length could be confused with the 30-character cap for inline muted text"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
    status: closed
    closed_by:
      - "plan-v15 §4 UI/UX Interaction Rules"
  - id: V11-P2-3
    severity: P2
    summary: "SkillRunArtifacts candidate source wording still sounded prescriptive"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
      - "backend/app/services/run_artifact_service.py"
    status: closed
    closed_by:
      - "plan-v15 §3 Concept Map"
  - id: V11-P2-4
    severity: P2
    summary: "V4-P0-2 old PPI plan supersession remained open and needed an explicit Phase -1/PR42a relationship"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
    status: closed
    closed_by:
      - "plan-v15 §1.1 Six Required Outputs"
next_review_slot:
  expected_focus:
    - "Can Phase -1 start with v12/v8?"
    - "Does the CapabilityMatrix regression test use the existing tsx/jsdom runner pattern correctly?"
    - "Does lint v0 bootstrap handle both check 2 and check 3?"
    - "Are V4-P0-2 and old PPI plan supersession still properly governed?"
```

## Entry 12 — v12 + Ledger v8 Review

```yaml
sequence: 12
date: 2026-05-12
source:
  kind: chat_review
  anchor: "user-pasted v12 + ledger v8 strict review in planning thread"
reviewer: claude
verdict: "no P0/P1 blockers; v12 closed the prior review's P1s with code-grounded runner choices, leaving four implementation-level P2s"
findings:
  - id: V12-P2-1
    severity: P2
    summary: "CapabilityMatrix tsx/jsdom test may need to stub next/link because no Next runtime is available"
    fact_check_anchors:
      - "frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx"
      - "frontend/src/components/skill-editor/PlatformAuthoringPanel.dom.test.tsx"
    status: closed
    closed_by:
      - "plan-v15 §5 Phase 0 / Phase 0c tests"
  - id: V12-P2-2
    severity: P2
    summary: "Open Governance Actions marked the CapabilityMatrix runner decision as non-critical while numbered order included it"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
    status: closed
    closed_by:
      - "ledger-v11 §Open Governance Actions"
  - id: V12-P2-3
    severity: P2
    summary: "V4-P0-2 remains open and requires implementer action when old PPI creator plans are superseded"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
    status: closed
    closed_by:
      - "plan-v15 §1.1 Six Required Outputs"
  - id: V12-P2-4
    severity: P2
    summary: "Phase -1 DoD did not explicitly say that Phase 0c code in the same PR must run test:capability-matrix"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
    status: closed
    closed_by:
      - "plan-v15 §1.1 Six Required Outputs"
      - "plan-v15 §1.5 NL Retention Sanity Check"
next_review_slot:
  expected_focus:
    - "Can Phase -1 start with v13/v9?"
    - "Is the next/link handling for CapabilityMatrix tests specific enough?"
    - "Is the critical path table now internally consistent?"
    - "Are same-PR Phase 0c test requirements enforceable?"
```

## Entry 13 — v13 + Ledger v9 Review

```yaml
sequence: 13
date: 2026-05-12
source:
  kind: chat_review
  anchor: "user-pasted v13 + ledger v9 strict review in planning thread"
reviewer: claude
verdict: "no P0/P1 blockers; v13 closed v12 P2s, leaving three narrow P2 implementation precision items"
findings:
  - id: V13-P2-1
    severity: P2
    summary: "next/link wording allowed verifying import even though real rendering fails under tsx/jsdom"
    fact_check_anchors:
      - "frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx"
      - "frontend/node_modules/next/link.js"
      - "frontend/src/components/skill-editor/PlatformAuthoringPanel.dom.test.tsx"
    status: closed
    closed_by:
      - "plan-v15 §5 Phase 0 / Phase 0c tests"
  - id: V13-P2-2
    severity: P2
    summary: "V4-P0-2 itself remains open and implementers need an explicit ledger Entry 4 update step when old PPI plans are superseded"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
    status: closed
    closed_by:
      - "plan-v15 §1.1 Six Required Outputs"
  - id: V13-P2-3
    severity: P2
    summary: "Same-PR Phase 0c UI test requirement lacked a PR-template field for attaching test:capability-matrix output"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
    status: closed
    closed_by:
      - "plan-v15 §7 Rollback / PR Template Requirements"
next_review_slot:
  expected_focus:
    - "Can Phase -1 start with v14/v10?"
    - "Is next/link stub wording now unambiguous?"
    - "Is V4-P0-2 Entry 4 close action mechanical enough?"
    - "Is same-PR Phase 0c test output now represented in the PR template?"
```

## Entry 14 — v14 + Ledger v10 Review

```yaml
sequence: 14
date: 2026-05-12
source:
  kind: chat_review
  anchor: "user-pasted v14 + ledger v10 strict review in planning thread"
reviewer: claude
verdict: "no P0/P1 blockers; Phase -1 can start immediately, with three cosmetic governance P2s"
findings:
  - id: V14-P2-1
    severity: P2
    summary: "PR template requirements existed only in the plan and did not name the physical .github/pull_request_template.md location"
    fact_check_anchors:
      - ".github/pull_request_template.md"
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
    status: closed
    closed_by:
      - "plan-v15 §7 Rollback / PR Template Requirements"
  - id: V14-P2-2
    severity: P2
    summary: "Open Governance row for CapabilityMatrix runner decision remained phrased as a decision even though v14 had already decided it"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
    status: closed
    closed_by:
      - "ledger-v11 §Open Governance Actions"
  - id: V14-P2-3
    severity: P2
    summary: "V4-P0-2 close step still relied on implementer discipline and needed explicit PR-description evidence"
    fact_check_anchors:
      - "tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md"
      - "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
    status: closed
    closed_by:
      - "plan-v15 §1.1 Six Required Outputs"
next_review_slot:
  expected_focus:
    - "Execution should begin unless a new P0/P1 appears"
    - "Next review should inspect Phase -1 outputs, not continue pure plan iteration"
```

## Entry 15 — Planned Next Review

```yaml
sequence: 15
date: TBD
source:
  kind: chat_review
  anchor: "next user-pasted review after Phase -1 output, unless a new P0/P1 appears"
reviewer: claude
verdict: TBD
findings: []
next_review_slot:
  expected_focus:
    - "Phase -1 output review: lint script, Implementation-Order status doc, baseline freeze, ledger tracking"
    - "no further pure plan review unless new P0/P1 is found"
```

---

## Open Governance Actions

| Action | Owner | Deadline | Blocking PR | Critical Path |
|---|---|---|---|---|
| Track review ledger file in git | plan-author-of-record | 2026-05-13 | Phase -1 close | yes |
| Track and run ledger lint v0 Python script | plan-author-of-record | 2026-05-13 | Phase -1 close / PR42a | yes |
| Keep old PPI creator UI supersession headers tracked; V4-P0-2 closed in Entry 4 | plan-author-of-record | 2026-05-13 | PR42a | no |
| Track Implementation-Order status verification doc | plan-author-of-record | 2026-05-13 | PR42a / PR45a / PR46a / PR48a | yes |
| Track NL retention sanity check output | plan-author-of-record | 2026-05-13 | Phase 0a | yes |
| Freeze and commit capability matrix baseline | plan-author-of-record | 2026-05-13 | PR42b' | yes |
| Track expanded cross-plan account to all listed artifacts | plan-author-of-record | 2026-05-13 | PR42a | yes |
| Track contract docs and Phase A0 POC reports in follow-up baseline PR if they are not included in PR1 | plan-author-of-record | 2026-05-14 | PR42a | yes |
| Implement `test:capability-matrix` script and test file in Phase 0c using the runner already documented in plan-v15 §5 | plan-author-of-record | before Phase 0c PR merges | Phase 0c | yes |
| Decide whether concept map becomes standalone artifact | plan-author-of-record | 2026-05-14 | Phase 0b downstream / concept-map artifact | no |

Critical path order:

1. Track review ledger file.
2. Track and run ledger lint v0 Python script.
3. Track Implementation-Order status verification doc.
4. Freeze and commit capability matrix baseline.
5. Track expanded cross-plan / code-anchor account.
6. Track contract docs and Phase A0 POC reports in a follow-up baseline PR before PR42a if PR1 does not include them.
7. Implement the CapabilityMatrix `test:capability-matrix` script/test file before Phase 0c completes, using the runner already documented in plan-v15 §5.
