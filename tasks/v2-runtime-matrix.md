# v2 Runtime Matrix

Status: **Phase 0 contract complete**
Live-data snapshot: 2026-07-19
Rule: source Runtime remains authoritative; this document does not create a universal Run or Artifact table.

## 1. Canonical execution mapping

The adapter layer may normalize execution state for display, but must retain `raw_status`.

| Raw status | Canonical execution status | Meaning |
|---|---|---|
| `enqueueing`, `accepted`, `queued` | `queued` | accepted but not executing |
| `running` | `running` | execution in progress |
| `success`, `succeeded` | `succeeded` | execution completed successfully |
| `partial_failed` | `partial_failed` | terminal mixed result; never collapse to success or failed |
| `failed` | `failed` | terminal system/runtime failure |
| `blocked` | `blocked` | terminal policy/evidence/input block |
| `cancelled` | `cancelled` | terminal cancellation |

Review business outcome is independent: `normal`, `issue`, `review_needed`, `blocked`, `insufficient_info`. In particular, `status=success + final_outcome=insufficient_info` is a successful execution with insufficient clinical information, not a failed Run.

## 2. Case review (`source_kind=review`)

| Required field | Frozen source/behavior |
|---|---|
| `physical_table_or_view` | `review_runs`; list projection `skill_runs_view` / `production_skill_runs_view`; evidence `findings` + `evidence_links`; artifacts `review_artifact` |
| `create_service` | `skill_run_router_service.create_skill_run` → `review_service.create_review_queued` |
| `read_service` | `skill_run_router_service.list_skill_runs`, `get_skill_run_detail`, `review_service.get_review_detail` |
| `permission_function` | `review_access_policy.build_review_read_where` and `check_review_read_access` |
| `raw_statuses` | schema permits `enqueueing/queued/running/success/failed/cancelled/blocked/partial_failed`; live rows contain `success/partial_failed/failed/blocked/cancelled` |
| `canonical_mapping` | use §1; retain `partial_failed` |
| `outcome_mapping` | `review_runs.final_outcome` is returned separately and may be `normal/issue/review_needed/blocked/insufficient_info` |
| `skill/version source` | Skill: `primary_skill_id`, with legacy first `skill_ids_json` item only as an identified fallback. Exact version: matching primary item in `selected_skills_json`. **Never use current Published Version.** `skill_runs_view.skill_version_id` is physically `NULL` for every case row and is not evidence of no version. |
| `method/evidence source` | selected Skill snapshot and `audit_runs.skill_version_bundle_json`; findings/evidence from `findings`, `evidence_links`, runtime-specific QC tables and stored trace |
| `artifact source` | `review_artifact` + `artifact_block_evidence`; report export remains the existing case detail/export path |
| `agent snapshot target` | primary item inside `review_runs.selected_skills_json`, per the Product Profile contract |
| `legacy missing semantics` | absent selected snapshot/version/method/evidence/artifact → corresponding field `null`, `availability=unavailable`, stable `legacy_*_unavailable`; no current-version backfill |
| `detail URL` | `/skill-runs/{run_id}`; legacy `/reviews/{run_id}` remains compatibility only |
| `fixture/test path` | `backend/tests/unit/test_skill_run_router_service_db.py`, `backend/tests/unit/test_skill_runs_api.py`, `backend/tests/integration/test_production_skill_runs_view.py`, `frontend/src/components/skill-run/skillRunStatus.test.ts` |

Live availability: 1,461 review rows; 921 have `primary_skill_id`; 540 have `selected_skills_json`; 776 have trace; 479 Runs have normalized `findings`; 249 have `evidence_links`; 97 have `review_artifact`. These are availability facts, not permission to infer missing history.

## 3. General / Workflow (`source_kind=general`)

| Required field | Frozen source/behavior |
|---|---|
| `physical_table_or_view` | `general_runs`; list projection `skill_runs_view` / `production_skill_runs_view`; progress `general_run_events`; saved artifacts `library_saved_artifacts` |
| `create_service` | `skill_run_router_service.create_skill_run` → `general_task_service.create_general_task`; legacy synchronous path stays in `general_task_service` |
| `read_service` | `skill_run_router_service.get_skill_run_detail` → `general_task_service.get_general_task`; events/progress via `general_run_event_service` and router adapters |
| `permission_function` | `object_access_policy.build_object_read_where` / `check_object_read_access` with `general_runs.user_id` as owner |
| `raw_statuses` | schema permits the same Skill Run statuses; live rows contain `success/failed/cancelled` |
| `canonical_mapping` | use §1 |
| `outcome_mapping` | no universal business outcome; `output_object_json` is runtime result, not an outcome enum |
| `skill/version source` | `general_runs.skill_id` and `skill_version_id`; immutable details in `skill_snapshot_json` and, when present, `skill_version_snapshot_json` |
| `method/evidence source` | runtime-specific `skill_version_snapshot_json`, `trace_json`, `agent_trace_json`, `workflow_trace_json`, structured output and evidence contracts. Do not claim a universal evidence model. |
| `artifact source` | `output_artifacts_json`, output-file fields, `library_saved_artifacts`; availability is explicit per field |
| `agent snapshot target` | merge immutable Agent launch fields into `general_runs.skill_snapshot_json`; do not overwrite the version snapshot |
| `legacy missing semantics` | a missing version snapshot, trace or artifact returns null + availability/reason. The non-null `skill_version_id` may identify the historical row, but current mutable Skill text must not fill missing snapshot fields. |
| `detail URL` | `/skill-runs/{run_id}` |
| `fixture/test path` | `backend/tests/unit/test_skill_run_router_service_db.py`, `backend/tests/unit/test_skill_runs_routing_diagnostic.py`, `backend/tests/unit/test_general_task_service_terminal_race.py`, `frontend/src/components/skill-run/SkillRunDetailPage.tsx` |

Live availability: 810 rows, all with Skill/version IDs and `skill_snapshot_json`; 407 have version snapshot; 478 trace; 754 agent trace; 3 workflow trace; 687 non-empty `output_artifacts_json`; 763 Runs have persisted events. `output_file_id` is currently absent in all live rows.

## 4. Chat session (`source_kind=chat`)

| Required field | Frozen source/behavior |
|---|---|
| `physical_table_or_view` | `chat_sessions` + `chat_messages`; individual Skill tool executions are separate `general_runs`, linked by stored tool result `run_id` and/or `general_runs.options_json.chat_session_id` |
| `create_service` | `chat_service.create_session` / `create_pinned_session`; turns are orchestrated by `api/v1/chat.py` |
| `read_service` | `chat_service.get_session`, `get_session_messages`; session progress/artifacts are assembled in `api/v1/chat.py` and chat artifact services |
| `permission_function` | `_require_session_owner` for ordinary access; admin-only read uses `_require_session_read_access`. Exact linked general Run still uses general Run ACL. |
| `raw_statuses` | session lifecycle `active/idle/archived`; not an execution status. Live rows contain `active/idle`. Linked general Runs use §3 statuses. |
| `canonical_mapping` | no forced execution mapping for the session. Return `session_status`; each linked Run gets its own canonical execution status. |
| `outcome_mapping` | none at session level |
| `skill/version source` | `pinned_skill_id` / `default_skill_id` describe session selection, not an immutable version. Exact version is only from each linked `general_runs.skill_version_id` and snapshot. |
| `method/evidence source` | per linked general Run and message/tool-result payload; document-grounded answers retain their own citation contract |
| `artifact source` | message blocks/tool results plus chat artifact service lookup by linked Run; no universal session artifact row |
| `agent snapshot target` | linked general Run owns the Agent snapshot. Session may display the profile, but must not be treated as the historical run snapshot. |
| `legacy missing semantics` | session without linked Run has no truthful version/method/evidence status: null + `legacy_version_unavailable` etc. Do not use current pinned Skill version. |
| `detail URL` | `/chat/{session_id}` |
| `fixture/test path` | `frontend/src/components/chat/chat-session-list.test.ts`, `frontend/src/components/chat/ChatView.tsx`, existing chat API ownership tests; Phase 1 must add a linked-run legacy fixture |

Live availability: 337 sessions; 22 pinned Skill; 12 default Skill; 9 document context; 39 metrics. This proves that a Chat session cannot be projected as if every row were a versioned Skill Run.

## 5. External facade (`source_kind=external`)

| Required field | Frozen source/behavior |
|---|---|
| `physical_table_or_view` | `external_skill_runs`, `external_skill_exposures`, `external_run_artifacts`; execution may bridge to internal review/general Runs through `internal_run_ref_json` |
| `create_service` | `external_skill_facade_service.create_external_run`; worker/adapters in `app.external` submit or execute internal work |
| `read_service` | `external_skill_facade_service.get_external_run` / admin facade read service |
| `permission_function` | external API key authentication binds `tenant_id`; `_load_run` enforces the same tenant. Admin UI uses Admin role. External tenant is not Organization. |
| `raw_statuses` | `accepted/running/succeeded/failed/cancelled`; live terminal rows contain `succeeded/failed/cancelled` |
| `canonical_mapping` | `accepted→queued`, `running→running`, `succeeded→succeeded`, terminal failures/cancel direct |
| `outcome_mapping` | no universal outcome; projected `result_json` and `error_json` are adapter contracts. Linked case outcome remains on the internal review Run. |
| `skill/version source` | routing source is the exposure referenced by immutable `exposure_id`; exact historical execution version must come from linked internal Run snapshot. Current exposure `skill_version_id` must not fill missing history. |
| `method/evidence source` | projected result plus linked internal Run's runtime-specific method/evidence contract |
| `artifact source` | `external_run_artifacts` stores facade files; output artifacts remain in result contract or linked internal Run and must be labeled honestly |
| `agent snapshot target` | no Phase 1 external Agent launch. A future Agent-origin external request stores snapshot on the linked internal Run and retains the external reference. |
| `legacy missing semantics` | missing internal ref or internal snapshot → null + `legacy_*_unavailable`; external result remains usable on its own terms |
| `detail URL` | public API `/api/v1/external/skill-runs/{external_run_id}`. There is currently no stable dynamic frontend detail route; Admin uses `/external-apis` inline views. A universal Execution link must return null until a real page exists. |
| `fixture/test path` | `backend/tests/unit/test_external_skill_facade_pr1.py` … `pr5.py`, `backend/tests/fixtures/external_facade/`, `frontend/src/lib/external-facade.test.ts` |

Live availability: 13 rows; 10 internal refs; 8 results; 3 errors; 0 adapter traces; 10 Runs have 12 facade artifact rows. The missing dynamic frontend detail URL is an explicit Epic 007 dependency, not a Phase 1 Product Profile blocker.

## 6. Scheduled execution (`source_kind=scheduled`)

| Required field | Frozen source/behavior |
|---|---|
| `physical_table_or_view` | schedule definition `scheduled_tasks`; each actual execution is a `general_runs` row with `scheduled_task_id` |
| `create_service` | `scheduled_task_service.create_scheduled_task`; trigger/worker in `scheduled_worker.py` creates the general Run |
| `read_service` | `scheduled_task_service.get_scheduled_task_detail` plus linked `skill_run_router_service.get_skill_run_detail` |
| `permission_function` | scheduled-task `_require_owner`; linked general Run also uses general object ACL |
| `raw_statuses` | definition state `is_active`, trigger response `accepted/skipped`, cached `last_run_status`; actual Run uses §3 statuses |
| `canonical_mapping` | do not map task active/paused to execution. Map only each linked general Run via §1. |
| `outcome_mapping` | none at schedule level; linked general runtime contract applies |
| `skill/version source` | `scheduled_tasks.skill_id` is current configuration. Historical version comes only from linked `general_runs.skill_version_id` and snapshots. |
| `method/evidence source` | linked general Run |
| `artifact source` | linked general Run |
| `agent snapshot target` | no Phase 1 Agent scheduling. If later allowed, linked general Run owns the snapshot. |
| `legacy missing semantics` | schedule with no Run has no version/outcome/artifact. Return null + availability, never current-version history. |
| `detail URL` | definition `/scheduled-tasks/{task_id}`; execution `/skill-runs/{run_id}` |
| `fixture/test path` | `backend/tests/unit/test_scheduled_tasks.py`, `frontend/src/app/(reviewer)/scheduled-tasks/[taskId]/page.tsx` |

There are currently zero live scheduled-task rows. Code and fixtures define the contract, but a real scheduled pilot sample is required before Epic 007/WorkContext production rollout.

## 7. Availability response shape

Every optional historical projection uses:

```json
{
  "value": null,
  "availability": "unavailable",
  "reason": "legacy_version_unavailable"
}
```

Allowed stable legacy reasons are `legacy_version_unavailable`, `legacy_method_unavailable`, `legacy_evidence_unavailable`, `legacy_artifact_unavailable`, and `legacy_detail_url_unavailable`. `available=false` never implies the Run failed.

## 8. Gate verdict

Epic 000C: **PASS FOR PHASE 1**. All required source kinds have physical sources, create/read services, ACLs, statuses, honest outcome rules, snapshot targets, detail-link semantics and fixtures. The external dynamic detail page and live scheduled sample remain explicit dependencies of later Execution/WorkContext epics; they do not justify inventing data in Phase 1.
