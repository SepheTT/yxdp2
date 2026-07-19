# v2 Phase 1 File-Level Implementation Plan

Status: **implementation-ready; P1-1 through P1-4 authorized**
Target: migration Phase 1 + UI Phase 1 only
Stop point: Product Profile, Admin Exposure Diagnostics and non-Agent product shell. No ordinary `/agents` API/page/workspace.

## 1. Why Phase 1 is necessary

The live platform already has Skill lifecycle, version contracts, runtime resolver, Chat/Case/Workflow execution and professional editors. What it lacks is a human-authored business projection and a truthful Admin explanation of exposure. Phase 1 adds only that missing product contract and reorganizes navigation over existing pages. It does not rebuild execution.

## 2. Start gate

Phase 0 artifacts 000A–000E are complete and `product_pilot_status=deferred_until_real_business_requirement` is accepted. Historical Skill data was used only for read-only contract verification.

- P1-1 through P1-3 may start without a real product pilot.
- P1-4 visual specification passed independent closure review on 2026-07-19 and is authorized.
- Ordinary `/agents` Catalog/Workspace remains off until a later real-demand pilot passes its own gate.

## 3. Delivery slices

### P1-0 — Freeze the no-pilot boundary (complete)

1. Record `product_pilot_status=deferred_until_real_business_requirement`.
2. Keep historical Chat, Case and Workflow Skills unchanged and non-exposed.
3. Preserve their current routes as compatibility regression fixtures only.

Exit: Phase 0 total verdict PASS; no product data or runtime was modified.

### P1-1 — Product Profile persistence and validation

Files:

| File | Change |
|---|---|
| `backend/app/core/database_pg.py` | add nullable JSONB column to `skills` Table metadata and idempotent `ALTER TABLE`; no default/backfill/index |
| `backend/alembic/versions/20260719_0005_agent_product_profile.py` | additive upgrade for deploys using Alembic; downgrade deliberately no-op or guarded because authored data must not be dropped implicitly |
| `backend/app/schemas/skills.py` | Pydantic Profile model, frozen category enum, disabled draft request and enable request with optional approval token |
| `backend/app/services/agent_product_profile_service.py` | validation/normalization, stable codes, owner/admin content write, publisher enable rule, existing actor/time audit fields |
| `backend/app/api/v1/skills.py` | `GET/PATCH /skills/{skill_id}/agent-product-profile`; reuse `_require_skill_authoring_access`; structured 403/409/422 |
| `backend/app/services/skill_service.py` | include Profile in authorized Skill detail projection without copying version contracts |
| `.env.example`, `backend/.env.example` | no Agent ordinary flag enablement; document that schema alone exposes nothing |

Tests:

| New test | Proof |
|---|---|
| `backend/tests/unit/test_agent_product_profile_service.py` | schema bounds/enums, disabled partial draft, enabled completeness, no unknown fields, no content generation |
| `backend/tests/unit/test_agent_product_profile_permissions.py` | owner/admin edit; Viewer/nonowner deny; publish-restricted token is atomic |
| `backend/tests/integration/test_agent_product_profile_migration.py` | fresh DB + existing DB upgrade, all old rows remain NULL, existing Skill runs unchanged |

Exit: nullable migration is backward compatible; Profile save/enable works; all ordinary Agent flags remain off.

### P1-2 — Exposure service and Admin Diagnostics

Files:

| File | Change |
|---|---|
| `backend/app/services/agent_exposure_service.py` | one list/detail/launch-ready calculation: profile gate + legal visibility + hidden substrate + `resolve_runtime_policy` + contracts; stable raw/canonical reasons |
| `backend/app/api/v1/agent_admin.py` | Admin-only list/detail diagnostics, with explicit `subject_user_id` simulation; simulation never changes actor or authorizes launch |
| `backend/app/main.py` | register Admin router unconditionally behind backend Admin guard |
| `backend/app/services/skill_runtime_policy.py` | no alternate resolver; only add a narrow helper/export if required for parity tests |
| `scripts/audit_v2_agent_exposure.py` | call the production exposure service after it exists, eliminating duplicated audit-only eligibility logic |

API:

```text
GET /api/v1/agent-admin/exposure-diagnostics?subject_user_id=<id>&page=1&page_size=50
GET /api/v1/agent-admin/exposure-diagnostics/{skill_id}?subject_user_id=<id>
```

Diagnostics returns all reasons, primary reason, raw resolver reason, resolved version, relationship, contract availability and remediation. It never returns Prompt, tool authority or hidden internal content to ordinary users; endpoints are Admin-only.

Tests:

| New test | Proof |
|---|---|
| `backend/tests/unit/test_agent_exposure_service.py` | all stable reasons and precedence, all-reason list, hidden substrate, illegal scope, multiple versions, stale pin |
| `backend/tests/unit/test_agent_exposure_resolver_parity.py` | list/detail/launch-ready use the exact same resolver version/reason |
| `backend/tests/unit/test_agent_permission_matrix.py` | system/shared/user × roles/relationships; Department Head and Clinical Reviewer gain no Agent grant |
| `backend/tests/unit/test_agent_admin_api.py` | Admin only, subject simulation labeled and non-authorizing, pagination totals exact |

Exit: current Skills diagnose excluded because Profile is missing/disabled; fixture-backed tests prove eligible and excluded branches without changing production rows.

### P1-3 — Product Profile and Diagnostics in existing Skill Studio

Files:

| File | Change |
|---|---|
| `frontend/src/lib/api.ts` | Profile/validation/diagnostic types and API functions; no AgentSummary/catalog types yet |
| `frontend/src/components/skill-editor/AgentProductProfilePanel.tsx` | human edit form, character/item counters, disabled draft, explicit enable confirmation, reference copy clearly non-authoritative |
| `frontend/src/components/skill-editor/AgentExposureDiagnosticsPanel.tsx` | exact reason list, remediation, resolved version/relationship, refresh action |
| `frontend/src/components/skill-editor/SkillEditorPage.tsx` | add Skill-level “产品展示” tab without removing Prompt, raw fields, model, resources, runtime, rules or version tabs |
| `frontend/src/app/(admin)/skills/agent-exposure/page.tsx` | Admin diagnostics list/search/filter and subject selector; links back to existing editor |
| `frontend/src/lib/product-capability-registry.json` | register the physical diagnostics page under `agent_admin`; no primary ordinary navigation |

Tests:

| New test | Proof |
|---|---|
| `frontend/src/components/skill-editor/AgentProductProfilePanel.test.tsx` | enabled validation, no auto-fill, save/enable permission/error states |
| `frontend/src/components/skill-editor/AgentExposureDiagnosticsPanel.test.tsx` | multiple reasons visible; raw reason Admin-only; exact resolved version shown |
| `frontend/src/app/(admin)/skills/agent-exposure/page.test.tsx` | Admin guard, pagination/filter, subject labeling |
| existing Skill editor E2E | Prompt, Agent Policy, raw config, Workflow, resources, test and publish remain reachable |

Exit: Admin/owner can author Profile in the existing editor; no Agent Editor/Draft/Publish exists.

### P1-4 — Four-entry shell and five-domain management center

Hard precondition: **SATISFIED** — visual specification independently reviewed and accepted.

Files:

| File | Change |
|---|---|
| `backend/app/core/config.py` | add `feature_product_shell_v1=false` plus the four future flags default false |
| `backend/app/api/v1/features.py` | expose actor-effective new flags and include them in audited flag keys |
| `.env.example`, `backend/.env.example` | document defaults and fallback |
| `frontend/src/lib/feature-flag-policies.ts` | `feature_product_shell_v1` uses `fallback_legacy`; future flags safe-default false with canonical legacy routes |
| `frontend/src/lib/product-capability-registry.json` | make primary ordinary owners exactly Home `/`, Agent compatibility `/my-skills`, Tasks `/skill-runs`, Knowledge `/library`; management capability remains `/platform-config` |
| `frontend/src/components/layout/sidebar-data.ts` | when shell flag is on, show four ordinary entries and one Admin management-center entry; when off, return current groups unchanged |
| `frontend/src/components/layout/mobile-primary-nav.tsx` | four mobile entries for standard users; not rendered for Chat-first/Admin professional workspace contexts |
| `frontend/src/components/layout/sidebar-layout.tsx` | mount mobile nav with 64 px + safe-area bottom spacing only under the shell flag; Sheets remain above it |
| `frontend/src/components/layout/main.tsx`, `header.tsx` | central responsive spacing/heading application; no per-page arbitrary values |
| `frontend/src/lib/i18n/status-map.ts`, `frontend/src/components/skill-run/skillRunStatus.ts` | add `cancel_requested`/shared icon contract and make unknown raw statuses user-safe; Admin diagnostics may show raw separately |
| `frontend/src/app/page.tsx` | one primary action area + compact existing-data lists; no WorkContext multi-API imitation |
| `frontend/src/components/skill-run/SkillRunsBoardPage.tsx` | “运行记录 / 计划执行” product grouping using existing routes/data; no Execution adapter fields |
| `frontend/src/app/(admin)/library/page.tsx`, `library.css` | preserve the real three-pane browser at desktop, degrade to two panes + detail Sheet on tablet and single pane + Sheets on mobile |
| `frontend/src/app/(admin)/platform-config/page.tsx` | five management-domain cards only; other content rendered as lists/status rows; all existing Admin routes searchable/reachable |

Knowledge keeps `/library` as canonical owner; its existing views remain intact. Phase 1 does not create `/agents`, does not redirect `/general-tasks`, and does not request WorkContext/Execution target DTOs.

Tests:

| Test | Proof |
|---|---|
| `frontend/src/components/layout/sidebar-data.test.ts` | flag off exact legacy nav; flag on four entries; Admin has management center; Chat-first unaffected |
| `frontend/src/lib/feature-flag-policies.test.ts` | server failure falls back to legacy, never exposes new entry |
| `frontend/src/lib/product-capabilities.test.ts` + registry checker | physical/tracked/registry route sets remain equal; no orphan capability |
| new responsive DOM/E2E cases | 360/768/1280 widths, 200% zoom, mobile bottom nav and Admin directory |
| status visual mapping tests | `cancel_requested`, `ok`, icon mapping and unknown raw status behavior have one shared contract |
| library responsive cases | three panes desktop, two panes + detail Sheet tablet, one pane + full-width Sheets mobile |
| existing Main regression cases | `/skill-runs`, `/library`, `/admin-settings` remain usable at 360/768/1280 after global padding change |
| capability preservation regression | all 67 currently tracked pages still have an owner/entry and existing professional routes remain directly reachable |

Exit: shell can be enabled for a cohort and disabled server-side without deleting any route.

### P1-5 — Phase 1 closure without product activation

1. Deploy code with all ordinary Agent flags off.
2. Verify migration leaves every existing Skill Profile `NULL` and creates no Agent exposure.
3. Exercise Profile save/enable only in isolated test fixtures, not historical production rows.
4. Re-run the read-only audit and confirm the real-data eligible count remains zero.
5. Regression-run existing Chat, Case, Workflow and legacy Expert paths unchanged.

Exit: Product Profile/Admin Diagnostics and the non-Agent shell work; historical Skills and Runtime behavior are unchanged; ordinary `/agents` remains absent.

## 4. Cross-cutting non-goals

- no Agent/Organization/Workspace/Membership table;
- no Department Agent;
- no ordinary `/agents`, Agent detail or Agent Workspace;
- no companion-skill behavior change in Expert pages;
- no current-version backfill of historical Run data;
- no universal Run/Artifact table;
- no WorkContext or Execution adapter implementation;
- no redesign/removal of Prompt, raw configuration, Workflow, Agent Policy, test, publish, evidence or diagnostics capabilities.

## 5. Verification commands

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_agent_product_profile_service \
  backend.tests.unit.test_agent_exposure_service \
  backend.tests.unit.test_agent_permission_matrix \
  backend.tests.unit.test_agent_admin_api -v

PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_skill_run_router_service_db \
  backend.tests.unit.test_skill_runs_api \
  backend.tests.unit.test_scheduled_tasks -v

cd frontend && npm test -- \
  src/lib/product-capabilities.test.ts \
  src/lib/feature-flag-policies.test.ts \
  src/components/layout/sidebar-data.test.ts

cd frontend && npm run build
```

Also run the repository route-registry checker, fresh-database migration test and the focused Skill editor E2E. Do not treat a successful build alone as capability-preservation proof.

## 6. Rollback

- P1-1/2/3: disable Profile UI/diagnostics entry if necessary; leave nullable data intact; ordinary users were never exposed.
- P1-4: set `FEATURE_PRODUCT_SHELL_V1=false`; current Sidebar and all old routes return immediately.
- Never drop Profile data or delete old routes as rollback.

## 7. Final plan verdict

File-level plan: **COMPLETE**.
Phase 1 execution authorization: **P1-1 through P1-4 AUTHORIZED**. The shortest safe order is P1-1 → P1-2 → P1-3 → P1-4 → P1-5. Product pilot work is not part of Phase 1.
