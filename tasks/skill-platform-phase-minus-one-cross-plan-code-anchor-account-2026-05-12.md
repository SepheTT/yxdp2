# Skill Platform Phase -1 Cross-Plan / Code-Anchor Account（2026-05-12）

> Phase -1 output for unified-entry/resource/readiness plan v15.  
> Purpose: make the surrounding plan/doc/code constellation explicit before PR42a starts.

## Artifact Account

| Artifact | Relationship | Phase -1 decision |
|---|---|---|
| `tasks/skill-platform-capability-ppi-creator-ui-plan-v0-2026-05-08.md` | superseded | marked with STATUS header in PR1 |
| `tasks/skill-platform-capability-ppi-creator-ui-plan-v1-2026-05-08.md` | superseded | marked with STATUS header in PR1 |
| `tasks/skill-platform-capability-ppi-creator-ui-plan-v2-2026-05-08.md` | superseded | marked with STATUS header in PR1 |
| `tasks/skill-platform-capability-ppi-creator-ui-plan-v3-2026-05-08.md` | partial predecessor / reference | remains a reference for PPI creator/productization history; unified-entry v15 supersedes its entry/resource/readiness governance direction |
| `tasks/skill-platform-capability-matrix-as-of-2026-05-08.md` | frozen baseline | frozen by content sha256 and tracked in PR1 |
| `tasks/contracts/Implementation-Order.md` | hard prerequisite | verified by `tasks/skill-platform-implementation-order-status-2026-05-12.md` |
| `tasks/contracts/ClinicalRuleAsset.md` | contract dependency | `rule_asset` terminology verified; do not introduce `rule_asset_source` resource kind |
| `tasks/contracts/ClinicalTableBatchWorkflow.md` | contract dependency | referenced by Implementation-Order status verification |
| `tasks/contracts/EvidenceItem-v2-table_cell.md` | contract dependency | table-cell remains evidence/artifact, not durable skill resource |
| `tasks/contracts/LaunchContract-v2.md` | contract dependency | locked fields must stay `needs_kb_docs` / `needs_rule_assets` |
| `tasks/contracts/ProductRegistryAndCreator.md` | contract dependency | ProductRegistry/ProductEntry fields are inputs to Phase 0c |
| `tasks/contracts/SelectedSkillSnapshot-v1.md` | contract dependency | snapshot immutability constrains later run/report work |
| `tasks/contracts/TableBatchReportSchema.md` | contract dependency | PR47 owns final shell; not a PR45a resource API prerequisite |
| `tasks/contracts/_TermsLock-v1.md` | governance reference | checked for PR45a/46a/48a field intersections |
| `tasks/ppi-table-batch-five-dimension-productization-plan-2026-05-10.md` | parallel productization stream | may change PPI engine/report content; avoid overlapping UI/resource API changes in same PR |
| `tasks/clinical-method-package-and-ppi-table-batch-roadmap-2026-05-10.md` | reference | historical roadmap for package-backed method work |
| `tasks/skill-platform-pr29-pr31-handoff-2026-05-10.md` | reference | keep staging/scope guidance visible to reviewers |
| `tasks/skill-platform-capability-poc-phase-a0-2026-05-08.md` | reference, distinct from v15 Phase 0 | Phase A0 PoC is historical evidence; v15 Phase 0a/0b/0c are governance/audit/quick-win phases |
| `backend/scripts/create_bingli_zhikong_0508.py` | out-of-scope for PR1 | Phase 0a may decide whether script-created skills should be included in NL audit comparison |

## Tracking Boundary

PR1 intentionally tracks only the Phase -1 governance outputs and does not expand into a full contract/POC baseline import.

The contract dependencies and Phase A0 references in the artifact account are local source artifacts today. If they remain untracked when PR1 is prepared, the PR description must explicitly commit to a follow-up baseline PR before PR42a starts. That follow-up must track:

- `tasks/contracts/ClinicalRuleAsset.md`
- `tasks/contracts/ClinicalTableBatchWorkflow.md`
- `tasks/contracts/EvidenceItem-v2-table_cell.md`
- `tasks/contracts/LaunchContract-v2.md`
- `tasks/contracts/ProductRegistryAndCreator.md`
- `tasks/contracts/SelectedSkillSnapshot-v1.md`
- `tasks/contracts/TableBatchReportSchema.md`
- `tasks/contracts/_TermsLock-v1.md`
- `tasks/skill-platform-capability-poc-phase-a0-2026-05-08.md`
- `tasks/poc-reports/`

Until that follow-up lands, PR42a must treat these as referenced-but-not-yet-baselined artifacts and must not rely on them as git-tracked audit anchors.

## production_skill_runs_view Consumer Account

These consumers were carried into PR42a scope planning. PR1 does not modify them.

| Consumer | Role |
|---|---|
| `backend/app/services/skill_run_router_service.py` | skill-run routing/listing consumer |
| `backend/app/services/session_artifact_service.py` | session/artifact lookup consumer |
| `backend/app/services/audit_service.py` | audit query consumer |
| `backend/app/services/skill_lifecycle_service.py` | lifecycle consumer |
| `backend/app/services/general_task_service.py` | general task consumer |
| `backend/app/services/scheduled_task_service.py` | scheduled task consumer |
| `backend/app/services/run_artifact_service.py` | artifact resolution consumer/context |
| `backend/app/services/skill_normalizer/ops_scan.py` | operational scan consumer |
| `backend/app/api/v1/chat.py` | API-level consumer |
| `backend/app/api/v1/general_tasks.py` | API exposure path for `general_task_service.py` outputs |

PR42a must record these as service/API ledger entries before any production view schema or query semantics change.

## PR42a In-Scope API Files

| File | Scope note |
|---|---|
| `backend/app/api/v1/skills.py` | Skill API |
| `backend/app/api/v1/skill_run.py` | singular skill-run API |
| `backend/app/api/v1/skill_runs.py` | plural skill-runs API |
| `backend/app/api/v1/skill_studio.py` | Skill Studio API |
| `backend/app/api/v1/chart_studio.py` | Chart Studio API |
| `backend/app/api/v1/skill_eval.py` | skill evaluation API |
| `backend/app/api/v1/skill_test.py` | skill test API |
| `backend/app/api/v1/skill_platform.py` | ProductRegistry / draft creation API |
| `backend/app/api/v1/skill_normalizer.py` | skill normalizer API |
| `backend/app/api/v1/reviews.py` | reviews API |
| `backend/app/api/v1/review_artifacts.py` | review artifacts API |
| `backend/app/api/v1/general_tasks.py` | included because service layer consumes production skill-run view |
| `backend/app/api/v1/kb.py` | only `/skills/{skill_id}/kb-*` endpoints |

Explicit V0 excludes:

- `writing.py`: writing domain.
- `sandbox.py`: sandbox infra unless publish readiness starts consuming it.
- `chat.py`: endpoint ledger out of V0 scope, but production view consumer must be documented.
- non-skill `/kb/*` endpoints in `kb.py`: admin KB management path, later KB subsystem ledger.

## Phase -1 Outcome

The cross-plan/code-anchor account is now explicit enough for PR42a to build a first capability ledger without rediscovering the plan constellation. Remaining open work belongs to PR42a implementation, not another pure-plan iteration.
