# v2 Phase 2 PPI Agent Catalog Implementation Plan

Status: **MERGED ON MAIN BEHIND FLAG; PILOT ACTIVATION BLOCKED**
Merge anchor: `main@4930a4dd7d5109358d7d24d6770447a207f7be0a`
Branch baseline: `main@da33cb48b9fce1a3d11348e33d7cd34f79acb235`
Real-demand pilot: PPI prescription-table batch review

> 2026-07-20 target-state supersession: Catalog/Detail、Profile、Exposure 与回滚资产继续保留；独立 `/agents` 列表已被统一 `/my-skills` 能力中心吸收。Agent 激活门禁只决定 Agent 展示形态和 Detail/API，不得隐藏或阻断同一底层 Skill 作为普通能力被授权用户使用。实施与验收以 `tasks/capability-center-agent-skill-target-state-execution-plan-2026-07-20.md` 为准。

## 1. Frozen product slice

The first Agent product is the existing canonical Skill below. No new Agent or Skill entity is created.

| Field | Frozen value |
|---|---|
| Skill ID | `567b9478-8b4c-493d-80ed-5158c38cfa38` |
| Skill code | `platform-ppi-table-batch-v1` |
| Product name | PPI 表格批量点评 |
| Runtime | `clinical_table_batch` |
| Input | exactly one `.xlsx`, `.xls` or `.csv`, at most 50 MB |
| Existing result surface | `table_batch_report` |
| Existing launch route | resolved existing Skill case/run page |
| Product Profile | human-approved disabled draft in `tasks/v2-ppi-agent-product-profile.json` |

Business boundary: a pharmacist uploads a prescription table and receives a batch PPI review for pharmacist verification. This is not case-PDF review, Chat Agent, Workflow or multi-Agent orchestration.

## 2. Phase 2 delivery split

### 2A — pilot evidence and activation gate

- Keep the approved Product Profile disabled.
- Completed: inspected a local hospital-shaped workbook without copying the sensitive source into the repository.
- Completed: ran the exact canonical Skill/Published Version; execution succeeded with an honest `insufficient_info` business result (83 candidate findings: 23 dual-evidence, 60 table-only).
- Remaining: correct and accept the result/evidence semantics in a separate clinical-report change; this Catalog branch must not patch that runtime.
- Complete product validation and designated pharmacist clinical sign-off.
- Only then change `agent_enabled` to `true` through the existing Product Profile editor.

### 2B — Catalog/Detail API

- `GET /api/v1/agents`
- `GET /api/v1/agents/{skill_id}`
- Both fail closed with `404 agent_catalog_disabled` while `FEATURE_AGENT_CATALOG_V1=false`.
- Candidate narrowing requires an explicitly enabled Product Profile; final inclusion always reuses `evaluate_agent_exposure` and `resolve_runtime_policy`.
- List/detail return business profile, resolved Launch Contract, relation filters and launch/browse state. Ordinary payloads do not expose Skill code, Runtime Adapter, Prompt or DSL.
- Viewer may browse an otherwise valid system Agent but cannot launch; Member/Admin keep the existing launch permission boundary.

### 2C — Unified Capability Center / Detail UI

- `/my-skills`: unified Agent/Skill search, category, presentation/relation filters, distinct global/filtered empty states, exclusive error/loading/content states and pagination.
- The “已共享” filter is deferred until shared discovery/install semantics are frozen and testable; the payload may still describe an item's real distribution relation.
- `/agents/[skillId]`: use cases, input contract, output/export, evidence requirements, availability and existing task-history link.
- Member/Admin receive “开始使用”; Viewer receives a truthful browse-only state.
- Admin additionally receives links to the existing Skill editor and Exposure Diagnostics.
- Product-shell navigation always owns capability discovery at `/my-skills`; `agent_catalog_v1` no longer switches or removes that entry. `/agents` redirects to the Agent-filtered unified view; detail remains flag protected.

### 2D — controlled activation

- Deploy code with the catalog flag off.
- Enable the approved PPI profile only after 2A passes.
- Current implementation has only a process-wide server flag. Do not claim or perform a named-user pilot until an actor-effective server cohort mechanism exists.
- Broader rollout still follows `tasks/v2-agent-rollout-runbook.md`.

## 3. Explicit non-goals

- no Agent Workspace and no `launch_source=agent` run path in this slice;
- no Workflow, multi-Agent, companion-Skill or expert-mode redesign;
- no new PPI Skill and no modification/migration of legacy `PPI专项处方点评0508`;
- no new Marketplace/install mechanism; the existing `/market` remains the application-market owner;
- no hospital drug-master integration or claim of exhaustive DDI coverage;
- no security, audit, organization or multi-tenant expansion;
- no broad KB rebinding unless the representative pilot proves a concrete missing-evidence failure.

## 4. Acceptance gate

- backend flag-off, list/detail, filter, viewer browse-only and non-disclosure tests pass;
- frontend production build and route-ledger parity pass;
- `main` legacy `/my-skills`, Expert Skill routes and Phase 1 navigation regressions pass;
- with the flag on and an eligible fixture, catalog/detail/launch all resolve the same Skill and Launch Contract;
- with the real profile disabled, production data remains absent from the ordinary catalog;
- no pilot activation until clinical result semantics, sign-offs, actor-effective cohort control and required rollout telemetry exist.

## 5. Stop point

Code delivery stops after Catalog/Detail and safe navigation fallback. Agent Workspace, Agent-origin run snapshots and the Case single-Skill simplified shell require a separately confirmed next slice after the catalog is stable.

## 6. Implementation evidence

Verified on 2026-07-19:

- 30 targeted Agent Profile/Exposure/Catalog/Admin/API/Flag unit tests passed, including direct SQL candidate-gate assertions, Viewer browse-only preservation and fail-closed rejection of the unfrozen shared filter;
- 40 canonical PPI table-batch package, rule, real-workflow, pilot acceptance, report and topology tests passed;
- Phase 1 UI regression passed, including `70 physical = 70 tracked = 70 registered` routes;
- frontend production build passed with `/agents` and `/agents/[skillId]`;
- 11 real-browser tests passed from a dedicated clean frontend server: Admin catalog/detail/existing run route and “我的能力” path, Viewer browse-only, client-Flag and backend-404 `/my-skills` fallback (list and deep detail), mutually exclusive error/empty states, filtered empty copy, and catalog/detail overflow checks at 360/640/768/1280 px;
- the Phase 2 frontend/backend/browser suite is wired into `.github/workflows/ui-phase2-agent-catalog.yml` rather than remaining an orphan local test;
- live disabled Product Profile save/readback passed for the canonical Skill;
- live database state after save: one authored Product Profile, zero enabled Agent profiles;
- live `GET /api/v1/agents` returned `404 agent_catalog_disabled` under the default-off server configuration.

Therefore Catalog/Detail code acceptance is **PASS**, while pilot activation remains **BLOCKED BY DESIGN**.
