# v2 Agent Permission Matrix

Status: **Phase 0 contract complete**
Core rule: Agent has only `system/shared/user` distribution. Department never grants Agent distribution.

## 1. Two independent checks

Agent exposure and launch require both checks:

1. **Read visibility**: the existing Skill visibility policy must allow the actor to read the Skill.
2. **Runtime authorization/version resolution**: `resolve_runtime_policy` must return `can_run=true` and the exact version.

The frontend Product Capability Registry may control navigation, search, breadcrumbs and route-denial copy. It is never an authorization source. Every API performs its existing backend role/object checks.

## 2. Distribution scope matrix

| Scope | Read visibility | Runtime relationship for non-admin | Agent catalog behavior |
|---|---|---|---|
| `system` | all authenticated users under current visibility policy | `system_distribution`; optional system/default install is a version pin only | eligible users may see it when all D-05 gates pass |
| `shared` | all authenticated users may read | owner or active user install; otherwise `install_required` | installed/owned items may enter “可使用”; uninstalled item belongs in Marketplace, not Agent catalog |
| `user` | owner; admin; legacy visibility exceptions do not create Agent distribution | owner or a user relationship that also passes read visibility | personal/owned Agent only; no department projection |
| any other value, including `org` | may be visible through legacy technical pages | resolver behavior is not sufficient | always excluded with `invalid_visibility_scope` |

An active install cannot bypass read visibility. A readable Skill cannot bypass the runtime resolver. List, detail, diagnostics and launch use the same two checks and the same stable reason mapping.

## 3. Role and responsibility matrix

| Actor | Browse eligible Agent | Install | Launch | Edit Product Profile | Enable Profile | Diagnostics |
|---|---:|---:|---:|---:|---:|---:|
| Viewer | yes, read-only | no | no (`permission_denied`) | no | no | no |
| Member | yes | under existing Marketplace permission | yes when visibility + resolver pass | own Skill only | only when existing publish permission passes | no |
| Department Head | same as Member | same as Member | same as Member | own Skill only | existing publish/approval rules only | no global diagnostics |
| Clinical Reviewer | same as underlying account role | no extra Agent grant | no extra Agent grant | only existing Skill ownership | no extra Agent grant | only existing clinical responsibility surfaces |
| Admin | yes | existing admin behavior | yes when all non-permission eligibility gates pass | yes | yes | yes, including excluded reasons |
| Chat-first profile | no standard catalog shell | no catalog action | only Chat shell's existing allowed path | no | no | no |

Viewer may receive a resolvable version for a `system` Skill, but the launch endpoint still requires Member and returns/represents `permission_denied`. `can_resolve` and `can_launch` must not be collapsed.

## 4. Department boundary

Current code contains legitimate Department behavior for other objects:

- `visibility_policy.visibility_where` lets a Department Head read same-department Skills on technical pages.
- `review_access_policy` and `object_access_policy` allow existing Department Run/Artifact reads.
- Department Knowledge and WorkContext Department summaries remain valid.

None of those rules changes Agent distribution:

- same-department Skill read does not satisfy owner/install/system distribution;
- Department Head status does not make a shared/user Skill runnable;
- Clinical Reviewer responsibility does not expand Agent visibility;
- an Admin Department Filter changes the queried summary scope only, never the actor identity;
- no API or UI may emit `visibility_scope=department` or interpret `department_id` as Agent scope.

## 5. Current resolver facts and stable mapping

`backend/app/services/skill_runtime_policy.py` remains the only version/relationship decision path. Agent services translate its current raw reasons without changing its behavior:

| Current resolver reason | Agent stable reason |
|---|---|
| `skill_not_found` | `skill_not_found` |
| `archived` | `skill_archived` |
| `drift_repair_required` | `skill_drift_repair_required` |
| `not_published` | `skill_not_published` |
| `install_required` | `install_required` |
| `no_published_version` with a proven invalid active pin | `stale_version_pin` |
| other `no_published_version` | `no_published_version` |
| `runtime_not_ready` | `runtime_not_ready` |
| `not_general_flexible` caused by an inconsistent resolved Launch Contract | `launch_contract_unavailable` |

An unknown new resolver reason is a contract-test failure: deployment stops until it is mapped to an existing D-05 code or a new architecture decision adds a code. The service must not invent `runtime_policy_denied` or pass through backend free text.

When the current resolver is in `off`/`shadow` enforcement it can temporarily return `legacy_system_install` with `legacy_runtime_policy_mismatch=true`. That compatibility relationship is not a valid Agent grant: Exposure returns `skill_drift_repair_required` until the install/distribution is repaired. Existing non-Agent Skill execution remains unchanged.

Profile, visibility, hidden-substrate, bundle, launch and output reasons are computed around—not instead of—the resolver. Diagnostics can return all reasons; user surfaces return the primary reason and safe copy.

## 6. Reason precedence for a single primary reason

When an API needs one primary reason, use this fail-closed order:

1. `skill_not_found`
2. `hidden_platform_substrate`
3. `skill_archived`
4. `skill_drift_repair_required`
5. `skill_not_published`
6. `invalid_visibility_scope`
7. `agent_profile_missing`
8. `agent_profile_invalid`
9. `agent_disabled`
10. `permission_denied` (read or role)
11. `multiple_published_versions`
12. `stale_version_pin`
13. `no_published_version`
14. `install_required`
15. `bundle_not_ready`
16. `runtime_not_ready`
17. `launch_contract_unavailable`
18. `output_contract_unavailable`

The full diagnostics list remains non-exclusive so data defects are not hidden behind `agent_profile_missing`.

## 7. Required tests

- system/shared/user × owner/installed/uninstalled/admin/viewer.
- Department Head same-department read does not create Agent exposure or launch permission.
- Clinical Reviewer has no extra Agent permission.
- active user install still requires read visibility.
- invalid `org` scope is excluded even if Admin resolver can run it.
- list/detail/launch return the same resolved version and stable reason.
- frontend registry denial never substitutes for backend 401/403/404/409/422 behavior.

## 8. Gate verdict

Epic 000D permission matrix: **PASS**. The contract preserves all current Department Run/Knowledge reads while explicitly preventing them from becoming Department Agent distribution.
