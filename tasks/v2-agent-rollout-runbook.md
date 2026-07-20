# v2 Agent Rollout and Rollback Runbook

Status: **Phase 0 operational contract complete; Phase 2 activation controls incomplete**
Authority: server configuration; all new flags default `false`

> 2026-07-20 target-state supersession: `/my-skills` is the unified Agent/Skill capability owner. `feature_agent_catalog_v1` protects Agent Detail/API only; it no longer switches the Sidebar owner and must never hide ordinary Skills. Active install and shared distribution authorization follow the unified Runtime Resolver contract in `tasks/capability-center-agent-skill-target-state-execution-plan-2026-07-20.md`.

## 1. Flag contract

| Server setting / environment key | Earliest phase | Controls | Frontend failure behavior | Backend disabled behavior |
|---|---|---|---|---|
| `feature_product_shell_v1` / `FEATURE_PRODUCT_SHELL_V1` | UI Phase 1 | four-entry ordinary navigation and five-domain management directory | `fallback_legacy` to the current Sidebar/navigation; routes remain unchanged | effective flag is false; no authorization effect |
| `feature_agent_catalog_v1` / `FEATURE_AGENT_CATALOG_V1` | migration/UI Phase 2 | Agent Detail/API | `disabled`; unified `/my-skills` and ordinary Skills remain available | Agent Detail/API return 404 `agent_catalog_disabled`; capability library remains available |
| `feature_agent_workspace_v1` / `FEATURE_AGENT_WORKSPACE_V1` | Phase 3/4 | Agent-origin Chat/Case/Workflow work shell and launch | `disabled`; safe value is false and the future CTA must use the resolved existing Skill route | 404 `agent_workspace_disabled` |
| `feature_execution_view_v1` / `FEATURE_EXECUTION_VIEW_V1` | Phase 5 | normalized Execution/Artifact read adapters | keep Phase 1 existing `/skill-runs` DTO/pages | no new adapter fields/endpoints |
| `feature_work_context_v1` / `FEATURE_WORK_CONTEXT_V1` | Phase 6 | PHI-safe WorkContext sections | keep Phase 1 homepage with existing real data and links | 404 `work_context_disabled` |

`fallback_legacy` always means the new capability is treated as off and the old route remains available. It does not reuse an old authorization decision. Server role/object authorization remains independent.

Phase 1 Product Profile and Admin Diagnostics are Admin/owner management capabilities and do not open ordinary Agent routes. They may be deployed to test/staging first without enabling any of the four ordinary-user flags.

Current implementation boundary (2026-07-19): `feature_agent_catalog_v1` is a process-wide server setting. `/api/v1/features` currently returns that global value and does not calculate an actor-specific cohort. Server-side user allowlists, named-pilot cohort resolution, Agent rollout metrics/alerts and Agent-origin Run snapshots are activation prerequisites below, not implemented capabilities. Therefore Phase 2 Catalog/Detail code may merge with the flag off, but a named production pilot cannot be activated safely through the current mechanism.

## 2. Rollout sequence

Target sequence for each flag:

1. local/unit/integration tests with flag off and on;
2. test environment, Admin diagnostics only;
3. production code deployed with flag off;
4. explicit server-side user allowlist;
5. named pilot users;
6. broader cohort only after the phase's acceptance gates;
7. global enable only after separately approved evidence.

Steps 1–3 are supported by the current Catalog implementation. Steps 4–7 require a separately implemented server-side cohort mechanism. Client-supplied query parameters, cookies or local storage must never join a cohort, and no frontend-only whitelist may be introduced. Until actor-effective flags exist, `/api/v1/features` must be treated as process-global rather than as proof of pilot membership.

Catalog rollout does not start without a real business Agent. When demand exists, start with only the selected Skill IDs and never interpret “Published” as “Agent”. Each later batch is manually reviewed and limited to 5–10.

## 3. Preflight checklist

- Phase 0 artifacts 000A–000E reviewed and gate marked PASS.
- Visual Application & Component Specification reviewed before new shell visuals.
- at least one real-demand Agent has a human-authored Product Profile; no generated copy.
- every Skill in the rollout cohort resolves runnable for the actual pilot Member.
- list/detail/launch version parity tests pass.
- Agent tamper test rejects non-empty `skill_ids`.
- hidden substrate and all non-pilot Skills excluded.
- existing `/my-skills`, Skill Chat, Expert Run/Case/Workspace, Prompt, raw config, Workflow, test and publish routes pass regression.
- dashboards/alerts and on-call rollback owner are named for the release.

## 4. Metrics and alerts

The metrics below are required before production pilot activation; they are not emitted by the current Phase 2 Catalog/Detail slice. Required dimensions exclude PHI and include environment, flag/cohort, stable reason, runner scope and Skill ID only where operationally approved.

```text
agent_catalog_request_count/error_count/latency
agent_exposure_excluded_by_reason
agent_launch_attempt/success/failure_by_reason
agent_catalog_empty_rate
agent_card_to_detail_rate
agent_detail_to_launch_rate
first_launch_success_rate
time_to_first_successful_launch
launch_failure_rate_by_reason
version_resolution_mismatch_count
agent_multi_skill_rejection_count
work_context_section_error/latency
permission_denial_count
permission_denial_rate
artifact_open_or_download_rate
evidence_complete_rate (applicable Runtime only)
```

Immediate rollback triggers:

- any confirmed unauthorized Agent exposure or launch;
- displayed version differs from launched resolver version;
- any Agent-origin Run contains a companion Skill;
- a hidden substrate appears in list/search/detail;
- a new entry makes a legacy route or existing Expert capability unavailable.

Threshold rollback triggers (15-minute window unless stated):

- Agent API 5xx > 1%;
- `/agents` p95 > 800 ms;
- `/work-context` p95 > 1500 ms;
- with at least 20 valid launch samples, first-launch success < 95% over 30 minutes;
- catalog empty rate > 0 for the approved pilot cohort.

## 5. Rollback procedure

1. Set the affected server flag to false and restart the affected backend process; settings are process-cached and there is currently no runtime reload endpoint. Do not wait for a frontend release.
2. Verify the process-wide `/api/v1/features` response returns false. After actor-effective cohorts are implemented, also verify the affected pilot actor returns false.
3. Verify new backend endpoint fails closed and frontend routes to the legacy owner.
4. Verify `/my-skills`, `/skills/{id}/chat`, Expert run/case/workspace and `/skill-runs` still work.
5. Preserve existing Run/Profile data and logs for diagnosis. Do not drop `agent_product_profile_json`; once Agent-origin snapshots exist in a later phase, do not delete them during rollback.
6. Record time, actor, trigger metric, affected cohort and last known good release.
7. Re-enable only after the root cause has a regression test and a fresh approval.

Flag-specific fallback:

| Flag | Fallback |
|---|---|
| Agent Detail/API | `/my-skills?presentation=agent`; Market remains its existing separate route |
| Workspace | existing Skill Chat or Expert run/case route selected by current Launch Contract |
| Execution view | existing Skill Run list/detail DTO and pages |
| WorkContext | Phase 1 homepage; no client-side multi-API imitation |

## 6. Data rollback

- Profile migration is additive and nullable; operational rollback leaves the column and authored values intact.
- Disabling a profile is reversible and does not unpublish the Skill.
- No rollout step deletes Skill, Version, install, Listing, Run, evidence or artifact data.
- Schema column removal is not an incident response. It requires separate backup, proof that no authored data exists, and explicit approval.

## 7. Flag retirement

A flag may be removed only after global operation for at least two release cycles, no P0/P1 incident, acceptance metrics remain satisfied, and removal of the legacy fallback has its own approved migration. Flag retirement cannot silently delete old routes.

## 8. Current gate

Runbook contract: **PASS**. Catalog/Detail implementation is authorized behind the default-off flag. Rollout remains **NOT AUTHORIZED**: the canonical PPI Skill now has one real execution-success/semantic-`insufficient_info` sample, but result/evidence semantics, product and clinical sign-off, actor-effective cohort control, required metrics/alerts and explicit Profile enablement are still open.
