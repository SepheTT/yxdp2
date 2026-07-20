# Capability Center + Agent/Skill Target-State Execution Results

Date: 2026-07-20

Worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-artifact-file-validation`

Branch: `codex/chat-sidebar-entry`

Start anchor: `ab066f62d735c6e737dbe27c39d19a4fa75eb87b`

Status: **COMPLETE**

## 1. Delivered product behavior

- `/my-skills` is the single unified capability-list owner. It projects Agent and ordinary Skill presentations from the canonical Skill substrate, deduplicates by `skill_id`, and keeps `presentation`, `relation`, `q`, `category`, and `page` in the URL.
- `GET /api/v1/capability-library` performs server-side candidate authorization, search, category filtering, pagination, facets, projection, and batch runtime resolution. Ordinary payloads omit Prompt, DSL, tool authority, Agent Policy, internal paths, and full runtime diagnostics.
- Runtime authorization priority is `admin/owner > user_install > system_distribution > shared_distribution > install_required`. Active installs are personal to the current install owner. Existing shared visibility is directly runnable by Member/Admin and browse-only for Viewer.
- Agent Product Profile only controls presentation. A missing/disabled/invalid profile leaves the Skill available as an ordinary Skill and cannot change its authorization.
- Agent and Skill cards use the same launch helper and existing `/skills/[skillId]/chat|run|case|workspace` routes. No Agent-specific request body, runtime, run, session, or artifact path was added.
- `/agents` redirects to `/my-skills?presentation=agent`; `/agents/[skillId]` remains the enriched Agent detail; `/writing` is a compatibility redirect to the Skill-filtered capability center.
- Standard Sidebar now exposes Home, an expandable Capability group, Chat, Tasks, and Knowledge. Admin gets an expandable Management Center with five governance domains. Mobile navigation uses the same unified capability owner.
- Home, global search, management copy, profile navigation, and Registry use the target Capability/Agent/Skill language. There is no active standalone AI Writing entry.
- Existing edit, share, archive, restore, delete, and uninstall controls and confirmations remain available according to the server projection.

## 2. Local commits

| Boundary | Commit | Scope |
|---|---|---|
| Commit 1 | `5bfdf987` | Canonical product contract |
| Commit 2 | `69426a57` | Capability Library API and authorization |
| Commit 3 | `611da665` | Unified capability center and redirects |
| Commit 4 | `711f1805` | Sidebar, mobile navigation, Registry, query active state |
| Commit 5 | `6a470d81` | Home, search, management language, writing-entry removal |
| Commit 6 | `PENDING_LOCAL_COMMIT` | Full regression, Playwright, screenshots, and this Results record |

No push, PR, or merge was performed.

## 3. Authorization evidence

| Subject/relation | Verified result | Evidence |
|---|---|---|
| Admin/owner | Can browse and launch owned capability without install; owner lifecycle entries remain available | Backend runtime-policy suite; capability-center unit tests; Playwright owner lifecycle scenario |
| Current-user active install | Current install owner can list/detail/launch using the user pin; uninstall removes the entitlement | Backend permission/runtime tests and Playwright uninstall scenario |
| Other user's or inactive install | Does not enter the candidate set and does not grant detail/launch | `test_inactive_or_other_user_install_does_not_match_entitlement_query` |
| System distribution | Member/Admin can launch without a personal install and the system pin remains fail-closed | `test_system_distribution_*` runtime-policy cases |
| Shared distribution | Existing `visibility_scope=shared` resolves to `shared_distribution` for Member/Admin without install | `test_shared_skill_without_install_uses_shared_distribution`; Playwright shared launch scenario |
| Viewer | Can browse system/shared cards but never receives launch, install, create, or personal-install authorization | Backend capability-library and Agent tests; Playwright Viewer scenario |
| Department Head | Duty flag does not add a candidate/distribution entitlement | `test_department_and_clinical_duties_do_not_expand_candidate_sql`; `test_department_head_read_does_not_become_agent_distribution` |
| Clinical Reviewer | Duty flag does not add capability read/run authorization | `test_clinical_reviewer_field_adds_no_read_grant`; Phase 0 clinical-reviewer tests |
| Chat-first | Non-chat target redirects into the dedicated Chat shell and no AI Writing entry appears | Playwright Chat-first scenario |

Version selection retained explicit version, user pin, system pin, published-version checks, runtime readiness, bundle readiness, and existing fail-closed behavior. Candidate set, facets, list projection, Agent detail exposure, and launch all consume the same runtime policy rather than reproducing version selection in the frontend or Agent catalog.

## 4. Runtime and Artifact evidence

- Playwright verified an Agent card launches `/skills/agent-skill/run` and an ordinary Skill card launches `/skills/shared-skill/chat`. Agent detail exposed the same Skill run target and `/skill-runs` history.
- Production build retained all existing runtime routes: `/skills/[skillId]/chat`, `/run`, `/case`, and `/workspace`, plus `/skill-runs/[runId]`.
- Real browser opened successful existing run `ea090996-71d1-4916-9fdd-52f5b27a1a43`: `result.json`, 193.5 KB, 17 recorded events including artifact collection.
- Real browser opened session `ad73a5e7-6766-4ef7-a6a1-8937641065ad`, opened artifact `art_48da01a002444752`, and rendered its Markdown preview in the existing right-side Artifact panel.
- Real browser opened downloadable-rich-artifact session `bc365108-8b2a-4d4b-a9fe-e0151a14267f`. The existing card exposed `保存到资料库` and `下载原始文件`; the download action produced no browser error or failure notification.
- Direct read-only download verification for run `1b88d380-7850-4162-b5f9-d49bfe3c724d`, file `药品明细.csv`: HTTP 200, 2,834 bytes, `text/csv; charset=utf-8`.
- Save-to-library persistence was not invoked against live data. Existing/new mapping behavior passed `test_library_saved_artifact_service`; the real browser verified that the entry remains exposed.
- Backend Run/Artifact suite passed 130 tests. Frontend Artifact suite passed 203 tests and `UnifiedSkillRunPage.result-surface.test.ts` passed.
- No production Run request DTO, existing Artifact source, storage mapping, or historical URL was changed.

## 5. Test commands and results

### Backend capability and authorization gate

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_capability_library_service \
  backend.tests.unit.test_capability_library_api \
  backend.tests.unit.test_capability_library_permission_matrix \
  backend.tests.unit.test_agent_catalog_service \
  backend.tests.unit.test_agent_exposure_service \
  backend.tests.unit.test_agent_exposure_resolver_parity \
  backend.tests.unit.test_agent_permission_matrix \
  backend.tests.unit.test_skill_runtime_policy -v
```

Result: **54 passed, 0 failed**.

### Backend Run and Artifact regression

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_skill_run_service \
  backend.tests.unit.test_skill_runs_api \
  backend.tests.unit.test_chat_artifact \
  backend.tests.unit.test_unified_chat_artifacts \
  backend.tests.unit.test_library_saved_artifact_service \
  backend.tests.unit.test_artifact_file_validation \
  backend.tests.unit.test_skill_runtime_artifacts -v
```

Result: **130 passed, 0 failed**.

### Frontend contract gates

Executed with working directory `frontend/`:

```bash
npm run test:route-ledger
npm run test:phase0-capabilities
npm run test:phase1-ui
npm run test:capability-center
npm run test:artifacts
npx tsx src/components/skill-run/UnifiedSkillRunPage.result-surface.test.ts
npx tsc --noEmit
```

Results:

- Route Ledger: **70 physical = 70 tracked = 70 registered**.
- Phase 0: product Registry **70 routes**, feature policy **24 flags**, Sidebar and chat pagination passed, Clinical Reviewer suites **8 passed**.
- Phase 1: Registry/flags/Sidebar passed, skill-run status **7 passed**, Agent Profile, Agent Exposure, and Admin exposure page contracts passed.
- Capability Center: Registry/flags, projection, redirects, home links, target copy, page contract, Sidebar, query-active navigation, five launch-helper cases, and Agent presenter all passed.
- Artifact frontend regression: **203 passed, 0 failed**.
- Unified Skill Run result surface: passed.
- TypeScript: passed with no diagnostics.

### Production build

Executed with working directory `frontend/`:

```bash
npm run build
```

Result: compiled, lint/type validation passed, **53/53 static pages generated**. Existing Skill Chat/Run/Case/Workspace, Task, Agent detail, Capability Center, and compatibility redirect routes are present in the route manifest.

### Playwright

Executed with working directory `frontend/`:

```bash
npm run test:e2e:capability-center
```

Result: **16 passed, 0 failed**, one worker. Covered:

- Agent/Skill deduplication and shared Skill launch routes;
- owner create/edit/share/archive/delete entry points;
- Agent=0 fallback;
- URL-backed presentation/relation/search/category state;
- Agent Detail, ReturnTo, history, and Admin diagnostic deep links;
- `/agents` query mapping and `/writing` redirect;
- Viewer, Member, Admin, and Chat-first behavior;
- personal uninstall entitlement removal and shared distribution launch;
- Agent Catalog flag disabled while Skills remain discoverable/runnable;
- governance menu;
- 360/640/768/1280px no-horizontal-overflow checks;
- keyboard traversal through search, presentation, and relation controls to the primary action.

### Native local stack

```bash
scripts/dev/doctor-local-stack.sh
scripts/dev/status-local-stack.sh
```

Result: exit 0. Native PostgreSQL, Redis, Qdrant, OCR, backend, all workers/scheduler, and frontend were running. Backend health was `ok`, OCR was `ready`, frontend was `ok`, and DB sentinel `chart_qc_0603` was present. Colima guard resolved to `/Volumes/KIOXIA1T/colima`; no restart, reset, prune, or rebuild occurred. Doctor's Docker-daemon notice is non-blocking for the canonical native stack and reported no sandbox containers.

## 6. Browser acceptance

The browser was connected to the live frontend on port 3000 and live backend on port 8000 in this exact worktree. Browser console error log after acceptance: **0 errors**.

| Page | Actual observation |
|---|---|
| `/` | Capability-first home links visible; no AI Writing product entry |
| `/my-skills` | Live Admin account: all 267, Agent 0, Skill 267, created 2, installed 0, system 181, shared 2; 24 launchable cards on page 1 |
| `/my-skills?presentation=agent` | Correct Agent-filter empty state; existing Skills are not described as absent from the system |
| `/my-skills?presentation=skill` | Ordinary Skills remain visible and launchable |
| `/market` | Existing capability marketplace and install actions remain visible |
| `/agents?q=PPI&category=medication_review&filter=system&page=2` | Redirected to `/my-skills?presentation=agent&q=PPI&category=medication_review&relation=system&page=2` |
| `/agents/[skillId]` | Live DB had zero enabled valid Agent Profiles, so no eligible live ID existed; the enriched detail/ReturnTo/run/history/diagnostic path was exercised by Playwright fixture without creating a profile |
| `/skill-runs` | Loaded 1,058 historical entries; an existing successful Run detail and its Artifact event were opened |
| `/platform-config` | Personnel & Permissions, Capability Governance & Publishing, Knowledge & Rules, Platform & Integration, Operations & Audit all visible |
| `/writing` | Redirected to `/my-skills?presentation=skill&q=写作`; no legacy writer UI |
| `/search?q=PPI` | Returned five capability results labeled as Skills, all targeting existing Skill run routes |

Responsive screenshots:

- `tasks/capability-center-screenshots/my-skills-360.png` — 360×800
- `tasks/capability-center-screenshots/my-skills-640.png` — 640×800
- `tasks/capability-center-screenshots/my-skills-768.png` — 768×900
- `tasks/capability-center-screenshots/my-skills-1280.png` — 1280×900

## 7. Scope and data safety

- No `agents`, `agent_versions`, `agent_runs`, `agent_artifacts`, generic `capabilities`, generic `runs`, or generic `artifacts` table was added.
- No migration, schema rewrite, history backfill, Product Profile generation, or profile enablement was performed.
- No Agent Workspace, Agent Runtime, `launch_source=agent`, multi-agent, memory, organization, or department-sharing model was added.
- Marketplace, Skill Studio, workflow editor, and runtime pages were not rewritten.
- `.qdrant-initialized` and `backend/.venv` remain untracked and are absent from every commit/diff. No unrelated worktree content is included.
- The only existing-test correction aligns `test_chat_artifact` with production's already-established support for extra Artifact attributes; no Artifact production behavior was changed in this boundary.

## 8. Remaining issues

**None.** All required gates completed with no final test, build, browser, authorization, runtime, artifact, responsive, route-ledger, or scope failure.
