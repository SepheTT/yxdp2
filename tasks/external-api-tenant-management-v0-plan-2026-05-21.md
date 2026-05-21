# External API Tenant Management V0 Plan

Date: 2026-05-21
Revision: v0.2, after review feedback
Owner: TBD
Review target: keep this simple; do not turn it into a full tenant platform.

## 1. Problem

External API tenant setup is currently split across database rows, helper scripts, and the "开放 API" dialog.

The recent `hospital-b` issue exposed the gap:

- `hospital-a` worked because it already had an `external_tenants` row and an active `external_facade:hospital-a` user.
- `hospital-b` failed because the tenant and facade user did not exist.
- The skill-level Open API dialog could detect blockers, but it was not the right place to create or manage tenants.

We need a small admin surface to create tenants, check whether they are ready, see what APIs they can call, and inspect call activity by tenant.

## 2. Current Code Facts

Existing tables are enough for V0. No new database tables are planned.

- `external_tenants`: tenant identity and status.
- `users`: synthetic facade user, derived as `external_facade:{tenant_id}`.
- `external_api_keys`: tenant-level API keys.
- `external_skill_exposures`: APIs exposed to a tenant.
- `external_skill_runs`: API call records.

Relevant existing code:

- Sidebar admin group already has `平台管理` and `外部 API`: `frontend/src/components/layout/sidebar-data.ts`.
- Existing exposure APIs:
  - `GET /api/v1/admin/external/exposures`
  - `POST /api/v1/admin/external/exposures`
  - `PATCH /api/v1/admin/external/exposures/{exposure_id}`
  - `POST /api/v1/admin/external/exposures/{exposure_id}/rotate-key`
- Existing run APIs:
  - `GET /api/v1/admin/external/skill-runs`
  - `GET /api/v1/admin/external/skill-runs/{external_run_id}`
- Existing readiness APIs already know how to evaluate a skill for a tenant:
  - `GET /api/v1/admin/external/skills/{skill_id}/exposure-readiness`
  - `GET /api/v1/admin/external/skills/exposure-readiness-list`
- Existing helper `ensure_facade_user(...)` creates/updates the synthetic tenant facade user.

## 3. Goals

V0 should answer four operational questions:

1. What tenants exist?
2. Is a tenant ready to use external APIs?
3. What APIs has this tenant opened?
4. What calls has this tenant made, and did they succeed or fail?

V0 should also provide the minimum actions:

- Create a tenant.
- Enable/disable a tenant.
- Ensure or enable the tenant facade user.
- Generate or rotate a tenant API key.
- Jump into the existing External API exposure flow with the tenant prefilled.

## 4. Non-goals

Do not include these in V0:

- No multi-level tenant hierarchy.
- No tenant billing, quota, or rate-limit UI.
- No complex RBAC matrix.
- No per-key skill permission matrix.
- No tenant-specific KB ACL redesign.
- No separate exposure creation system duplicated inside Tenant Management.
- No charts unless the existing table data is insufficient.

## 5. Navigation

Add a new admin menu item under the existing `平台管理` group.

Target structure:

```text
管理
  平台管理
    平台配置
    用户管理
    部门管理
    技能管理
    外部 API
    租户管理
```

New route:

```text
/external-tenants
```

Menu label:

```text
租户管理
```

Rationale:

- Tenant is the actor that owns API keys, exposures, and runs.
- `外部 API` remains the global exposure/readiness/admin view.
- `租户管理` becomes the tenant-centered operational view.

## 6. Backend V0

Add a focused service:

```text
backend/app/services/external_tenant_admin_service.py
```

Add endpoints under the existing admin router prefix:

```text
GET    /api/v1/admin/external/tenants
POST   /api/v1/admin/external/tenants
GET    /api/v1/admin/external/tenants/{tenant_id}
PATCH  /api/v1/admin/external/tenants/{tenant_id}
POST   /api/v1/admin/external/tenants/{tenant_id}/ensure-facade-user
POST   /api/v1/admin/external/tenants/{tenant_id}/rotate-key
```

### 6.1 List Tenants

`GET /admin/external/tenants`

Return a compact row per tenant:

```json
{
  "tenants": [
    {
      "tenant_id": "hospital-b",
      "tenant_name": "Hospital B",
      "status": "active",
      "facade_user_id": "external_facade:hospital-b",
      "facade_user_active": true,
      "active_key_prefix": "esk_xxxxx",
      "active_key_count": 1,
      "active_exposure_count": 1,
      "run_count_30d": 12,
      "last_run_at": "2026-05-21T15:30:00+08:00",
      "last_error_code": null,
      "updated_at": "2026-05-21T15:20:00+08:00"
    }
  ]
}
```

Keep filters minimal:

- `status`
- `search`

Do not add pagination in V0 unless a test fixture already proves the page is too slow. A `limit=100` default is enough.

Aggregation definitions:

- `run_count_30d`: count of `external_skill_runs` for this tenant in the last 30 days.
- `last_run_at`: most recent run `created_at`, regardless of status.
- `last_error_code`: `error_json.code` from the most recent `status='failed'` run, not the most recent successful run.

Keep the list query bounded. Do not scan all historical runs for every tenant in V0.

### 6.2 Create Tenant

`POST /admin/external/tenants`

Request:

```json
{
  "tenant_id": "hospital-b",
  "tenant_name": "Hospital B",
  "department": "external",
  "status": "active",
  "ensure_facade_user": true,
  "generate_api_key": true
}
```

Behavior:

- Validate `tenant_id` with a conservative slug rule: lowercase letters, numbers, `_`, `-`; max 64 chars.
- Create only. If `tenant_id` already exists, return `409 EXTERNAL_TENANT_ALREADY_EXISTS`.
- Do not use POST as an upsert. Changing `tenant_name` or `status` must go through `PATCH /tenants/{tenant_id}`.
- If `ensure_facade_user=true`, call existing `ensure_facade_user(..., is_active=true)`.
- If `generate_api_key=true`, create a tenant API key only if no active key exists.
- Serialize key creation for the tenant with row locking or an advisory lock so concurrent create requests do not create multiple active keys.
- Return plaintext API key only when a new key is created.

Response:

```json
{
  "tenant": {
    "tenant_id": "hospital-b",
    "tenant_name": "Hospital B",
    "status": "active",
    "facade_user_id": "external_facade:hospital-b",
    "facade_user_active": true,
    "active_key_prefix": "esk_xxxxx"
  },
  "api_key": {
    "key_prefix": "esk_xxxxx",
    "plaintext_key": "esk_xxxxx_full_key_only_when_new_or_null",
    "reused_existing": false
  }
}
```

If an active key already exists, return `plaintext_key: null` and `reused_existing: true`.

Do not silently create tenants from the skill Open API dialog. The dialog should link here when a tenant is missing.

### 6.3 Tenant Detail

`GET /admin/external/tenants/{tenant_id}`

Return:

- tenant summary
- facade user summary
- active/revoked key prefixes
- exposures for the tenant
- recent runs for the tenant, default 20

Reuse existing query logic where possible:

- `list_admin_exposures(conn, tenant_id=...)`
- `list_external_skill_runs(conn, tenant_id=..., limit=20)`

### 6.4 Patch Tenant

`PATCH /admin/external/tenants/{tenant_id}`

Allow only:

- `tenant_name`
- `status`: `active` or `disabled`

Do not change `tenant_id`.

If status becomes `disabled`, do not delete keys, exposures, or runs. Runtime auth already checks active tenant status through tenant/key joins; if any gap is found, fix that as part of implementation.

Add a regression test that a disabled tenant cannot authenticate new external API requests.

### 6.5 Ensure Facade User

`POST /admin/external/tenants/{tenant_id}/ensure-facade-user`

Use this as the repair button for cases like `hospital-b`.

Behavior:

- Require active tenant row.
- Call `ensure_facade_user(conn, tenant_id=..., department="external", is_active=true)`.
- Return updated tenant summary.

### 6.6 Rotate Key

`POST /admin/external/tenants/{tenant_id}/rotate-key`

Behavior:

- Revoke current active keys for the tenant.
- Create one new active key.
- Return plaintext key once.

This should be tenant-level, not exposure-level. Current exposure rotation is usable but semantically confusing because keys are tenant-level.

Rotate semantics:

- Runs that were already accepted before rotation may continue to completion.
- New requests authenticate at request time and must use the new key after rotation.
- Old active keys must be revoked in the same transaction that creates the new key.

## 7. Frontend V0

Add:

```text
frontend/src/app/(admin)/external-tenants/page.tsx
```

Add API client functions in:

```text
frontend/src/lib/api.ts
```

Add sidebar item in:

```text
frontend/src/components/layout/sidebar-data.ts
```

### 7.1 Page Layout

Keep it as one page, not a complex route tree.

Suggested layout:

- Header: `租户管理`
- Toolbar: search, status filter, `新建租户`
- Main table: tenant rows
- Right-side detail drawer or below-table detail panel when a row is selected

If detail drawer is more work, use query param:

```text
/external-tenants?tenant_id=hospital-b
```

and render detail below the table.

### 7.2 Tenant List Columns

Minimum columns:

- 租户 ID
- 名称
- 状态
- facade 用户
- active key prefix
- 已开放 API 数
- 调用数
- 最近调用
- 最近错误
- 操作

### 7.3 Tenant Detail Sections

Keep sections compact:

1. 基础信息
2. API Key
3. 已开放 API
4. 最近调用

Actions:

- 启用/禁用
- 修复 facade 用户
- 轮换 API key
- 去开放 API

### 7.4 Open API Link

Do not duplicate the exposure creation form in Tenant Management V0.

The tenant detail page should link to existing External API page:

```text
/external-apis?tenant_id=hospital-b
```

Current `/external-apis` already honors `tenant_id`; implementation only needs to verify the jump preserves and applies the tenant filter.

The skill-level Open API dialog should also improve its blocker action:

- When blocker is `FACADE_USER_NOT_FOUND`, show link:
  - `去租户管理创建/修复`
  - target `/external-tenants?tenant_id=<current>`

## 8. Security and Safety

V0 must preserve these rules:

- Admin-only endpoints.
- Plaintext API key is returned only on create/rotate.
- Never show key hash.
- Do not auto-create tenant from a public or skill-facing request.
- Do not weaken clinical KB allowlist checks.
- Do not bypass existing readiness and exposure creation validation.
- Do not create exposures without explicit admin action.

## 9. Testing

Backend unit tests:

- create tenant creates `external_tenants` row.
- duplicate POST with the same `tenant_id` returns `409 EXTERNAL_TENANT_ALREADY_EXISTS`.
- create tenant with `ensure_facade_user=true` creates active `external_facade:{tenant_id}` user.
- create tenant with `generate_api_key=true` returns plaintext key once and stores only hash/prefix.
- concurrent create requests with `generate_api_key=true` do not produce two active keys for one tenant.
- list tenants includes active key prefix, facade user state, exposure count, run count.
- patch tenant disables tenant without deleting exposures/runs.
- disabled tenant cannot authenticate a new external API request.
- ensure facade user repairs missing/inactive facade user.
- rotate key revokes old active key and returns one new plaintext key.
- rotate key returns plaintext only in the rotate response and never in list/detail responses.
- disabled tenant cannot create new exposure.

Frontend tests:

- sidebar includes `租户管理` for admin.
- sidebar hides `租户管理` for member.
- tenant page renders list and empty state.
- create tenant form sends `ensure_facade_user=true`.
- tenant detail shows exposures and recent runs.
- link to `/external-apis?tenant_id=<tenant>` pre-fills the tenant filter on the External API page.
- missing-facade blocker in Open API dialog links to `/external-tenants?tenant_id=...`.

Manual smoke:

1. Create `hospital-c`.
2. Confirm list row shows active tenant, active facade user, and active key prefix.
3. Open `/external-apis?tenant_id=hospital-c`.
4. Expose PPI-Single with KB allowlist.
5. Call `/external/skill-runs` with the generated key.
6. Confirm the run appears under `hospital-c` detail.

## 10. Implementation Batches

Keep this to two small batches.

### Batch A: Tenant Admin Backend

Files:

- `backend/app/services/external_tenant_admin_service.py`
- `backend/app/api/v1/external_admin.py`
- `backend/tests/unit/test_external_tenant_admin_service.py`

Deliver:

- list/create/get/patch tenant
- ensure facade user
- rotate key
- backend tests

### Batch B: Tenant Management UI

Files:

- `frontend/src/app/(admin)/external-tenants/page.tsx`
- `frontend/src/lib/api.ts`
- `frontend/src/components/layout/sidebar-data.ts`
- `frontend/src/components/layout/sidebar-data.test.ts`
- targeted frontend tests

Deliver:

- sidebar entry under `平台管理`
- tenant list
- create tenant dialog
- detail panel
- key rotate action
- link to `/external-apis?tenant_id=...`
- Open API dialog missing-tenant link

## 11. Reviewer Questions

Please review only for V0 scope and operational correctness.

Key questions:

1. Does the plan avoid duplicating existing exposure creation logic?
2. Are tenant creation and facade user repair sufficient to solve the `hospital-b` class of failures?
3. Is tenant-level key rotation correct given `external_api_keys` are tenant-scoped?
4. Are there any paths where a disabled tenant could still call APIs?
5. Are there any paths where plaintext API keys could be shown more than once?
6. Is `/external-tenants` under `平台管理` the right information architecture?

Do not request features outside V0 unless they are necessary for safety or correctness.
