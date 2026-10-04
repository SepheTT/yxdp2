# Skill Runs Routing Diagnostic

Date: 2026-05-12
Status: PR47a diagnostic baseline
Scope: run/report routing, `production_skill_runs_view` consumers, and the V0 `SkillRunArtifacts` source boundary.

## Verdict

`/skill-runs/*` is the canonical read/report route family for both case runs and general skill runs. The older `/reviews/*` and `/general-tasks/*` route families remain compatibility surfaces and must not be treated as separate report truth sources in PR47b.

PR47a does not change schemas, DB views, or user-facing routes. It freezes the current routing facts so PR47b can build a unified viewer without accidentally merging `/skill-runs` and `/reviews` storage models.

## Route Map

| route family | router file | mount | purpose | V0 status |
|---|---|---|---|---|
| `/skill-runs` | `backend/app/api/v1/skill_runs.py` | `backend/app/main.py` | unified run list/detail/events/case-processing/report actions | canonical read/report route |
| `/skills/{skill_id}/run-*` | `backend/app/api/v1/skill_run.py` | `backend/app/main.py` | skill-specific run config and stream creation | canonical run creation/config route |
| `/reviews` | `backend/app/api/v1/reviews.py` | `backend/app/main.py` | legacy case-review route family | compatibility only |
| `/general-tasks` | `backend/app/api/v1/general_tasks.py` | `backend/app/main.py` | legacy general-run route family | compatibility only; emits successor header |
| `/review-artifacts` | `backend/app/api/v1/review_artifacts.py` | `backend/app/main.py` | case-review document artifact CRUD/export | artifact subresource, not run router |
| `/artifacts` | `backend/app/api/v1/artifacts.py` | `backend/app/main.py` when chat artifact router mounts | unified chat/job artifact content/version API | artifact subresource, not run router |

`backend/app/api/v1/skill_runs.py` currently exposes:

| method | path | note |
|---|---|---|
| POST | `/skill-runs` | create unified skill run |
| GET | `/skill-runs/maintenance-status` | maintenance status |
| GET | `/skill-runs` | list unified production runs |
| GET | `/skill-runs/{run_id}` | unified detail; branches on `runner_scope` |
| GET | `/skill-runs/{run_id}/events` | unified events |
| POST | `/skill-runs/{run_id}/cancel` | cancel |
| POST | `/skill-runs/{run_id}/continue` | continue recoverable run |
| GET | `/skill-runs/{run_id}/table-review/summary` | owner-only frozen prescription ledger summary (PPI S3/S4, 2026-10-04) |
| GET | `/skill-runs/{run_id}/case-processing/summary` | case-processing inspector |
| GET | `/skill-runs/{run_id}/case-processing/pages` | case-processing inspector |
| GET | `/skill-runs/{run_id}/case-processing/document-sections` | case-processing inspector |
| GET | `/skill-runs/{run_id}/case-processing/structured-facts` | case-processing inspector |
| GET | `/skill-runs/{run_id}/case-processing/evidence` | case-processing inspector |
| GET | `/skill-runs/{run_id}/findings/{finding_id}/evidence-anchor` | case finding anchor |
| GET | `/skill-runs/{run_id}/case-detail` | case detail |
| GET | `/skill-runs/{run_id}/case-skill-runs` | case skill run list |
| GET | `/skill-runs/{run_id}/evidence-links/{evidence_id}/kb-chunk-preview` | KB evidence preview |
| GET | `/skill-runs/{run_id}/document-sources/{source_kind}/{source_id}/meta` | document source metadata |
| GET | `/skill-runs/{run_id}/document-sources/{source_kind}/{source_id}/download` | document source download |
| GET | `/skill-runs/{run_id}/export` | report export |
| POST | `/skill-runs/{run_id}/approve` | approve |
| POST | `/skill-runs/{run_id}/retry` | retry run |
| POST | `/skill-runs/{run_id}/case-skill-runs/{case_skill_run_id}/retry` | retry child case skill run |
| PATCH | `/skill-runs/{run_id}/visibility` | visibility update |

## 404 / Compatibility Matrix

| run kind | `/skill-runs/{run_id}` | `/reviews/{run_id}` | `/general-tasks/{run_id}` | PR47b implication |
|---|---|---|---|---|
| case review run | supported via `production_skill_runs_view.runner_scope='case'` | supported legacy route | expected not found | viewer should prefer `/skill-runs/{run_id}` |
| general skill run | supported via `production_skill_runs_view.runner_scope='general'` | expected not found | supported legacy route | viewer should prefer `/skill-runs/{run_id}` |
| authoring dryrun | intentionally absent from `production_skill_runs_view` | not a production report | not a production report | handled through readiness/dryrun-specific API, not report viewer |
| external facade run | hidden from normal production feed by service filters | not a default report route | not a default report route | external admin/facade surfaces own that lifecycle |

PR47b should not route by guessing which legacy route returns 200. It should ask `/skill-runs/{run_id}` first and branch from the returned `runner_scope`.

## `production_skill_runs_view` Consumer Roster

The view is a shared contract. Do not modify its schema or downstream queries in V0.

| direct consumer | count | role |
|---|---:|---|
| `backend/app/api/v1/chat.py` | 4 | chat history, previous run carry-over, run artifacts |
| `backend/app/services/audit_service.py` | 2 | general task audit listing/count |
| `backend/app/services/general_task_service.py` | 1 | legacy general task detail |
| `backend/app/services/run_artifact_service.py` | 1 | artifact path access plus bundle dependency resolution |
| `backend/app/services/scheduled_task_service.py` | 1 | scheduled run listing |
| `backend/app/services/session_artifact_service.py` | 1 | session artifact content refs from run output/path |
| `backend/app/services/skill_lifecycle_service.py` | 1 | archive/delete impact analysis |
| `backend/app/services/skill_normalizer/ops_scan.py` | 1 | ops scan statistics |
| `backend/app/services/skill_run_router_service.py` | 4 | unified list/detail/events/case/general branching |

Indirect API exposure:

- `backend/app/api/v1/general_tasks.py` exposes `general_task_service.py` output and is therefore in the user-visible impact chain even though it does not query the view directly.
- `backend/app/api/v1/chat.py` queries the view directly and remains a direct consumer.

## SkillRunArtifacts V0 Boundary

`SkillRunArtifacts` owns run and dryrun outputs. It is intentionally separate from `SkillResources`, which owns durable resources bound to a skill.

Final V0 source boundary:

| source | in V0? | owner route/service | reason |
|---|---|---|---|
| `production_skill_runs_view` | yes | `skill_run_router_service.py` | canonical production run metadata for case and general scopes |
| `review_runs` | yes, through view/detail services | `review_service.py`, `skill_run_router_service.py` | case-review report metadata and selected skill snapshot |
| `general_runs.output_artifacts_json` | yes | `general_task_service.py`, `skill_run_router_service.py`, chat | general-run output and downloadable artifacts |
| `review_artifact` + `artifact_block_evidence` | yes | `review_artifacts.py`, `skill_runtime.artifacts`, `skill_runtime.load_findings` | first-class case-review document artifacts |
| `session_artifacts` + `artifact_versions` | yes | `artifacts.py`, `session_artifact_service.py`, chat bridge | chat/job artifact index and editable versions |
| file storage under `settings.storage_root / "artifacts" / run_id` | yes | `run_artifact_service.py`, `session_artifact_service.py` | persisted file artifacts for general/chat runs |
| `method_dryrun_runs` | readiness/dryrun only | `publish_gate.py`, dryrun services | authoring validation record, not production report storage |
| `external_run_artifacts` | no for PR47b default viewer | external facade services | external facade ingress artifacts have a separate lifecycle |
| `library_saved_artifacts` | no | library services | user-saved projection, not source-of-truth report data |

## PR47b Contract

PR47b may add a unified report viewer, but it must follow these constraints:

1. Resolve report shell from `/skill-runs/{run_id}` rather than probing legacy routes.
2. Preserve `/reviews/*` and `/general-tasks/*` as compatibility routes.
3. Do not merge `review_runs` and `general_runs` tables.
4. Do not change `production_skill_runs_view` schema.
5. Do not include authoring dryruns in the production report list.
6. Treat `external_run_artifacts` as out-of-scope unless building an external facade report surface.
7. Keep case-processing inspector endpoints scoped to case runs; general runs should show general output/artifacts instead.

## Regression

`backend/tests/unit/test_skill_runs_routing_diagnostic.py` freezes:

- distinct `/skills`, `/skill-runs`, and `/reviews` router prefixes;
- the `/skill-runs` endpoint roster;
- the 9 direct `production_skill_runs_view` consumers;
- the indirect `/general-tasks` API exposure chain;
- the explicit SkillRunArtifacts source boundary.

Run:

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_skill_runs_routing_diagnostic -v
```
