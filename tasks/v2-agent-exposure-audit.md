# v2 Agent Exposure Audit

Status: **read-only live-data audit complete; real-data exposure intentionally zero**
Snapshot date: 2026-07-19
Machine-readable detail: [`v2-agent-exposure-audit.json`](./v2-agent-exposure-audit.json)
Reproduction: `PYTHONPATH=backend backend/.venv/bin/python scripts/audit_v2_agent_exposure.py --representative-user-id <member_user_id> --output tasks/v2-agent-exposure-audit.json`

## 1. Scope and method

The script opens PostgreSQL in a read-only transaction and inspects every active Published Skill (`status=published` and blank `archived_at`). It reads Published Versions, active installs/pins, Marketplace Listings, bundle/runtime readiness, inferred/explicit Launch Contract, normalized Output Object Types, hidden Default Agent substrate and the existing `resolve_runtime_policy` result for one ordinary Member.

The representative user ID exists only to evaluate user-dependent resolver behavior. The JSON contains no patient data, run input, document name or content.

## 2. Hard result

| Metric | Count |
|---|---:|
| Active Published Skills | 268 |
| Skills with `agent_product_profile_json` available | 0 |
| Eligible Agent now | 0 |
| Skills readable by representative ordinary Member | 184 |
| Ordinary Member resolver `can_run=true` | 125 |
| Skills with Published Marketplace Listing | 24 |

Zero eligibility is correct. The production schema has no Product Profile column, and Phase 0 forbids auto-generating or backfilling product copy.

## 3. Exclusion reasons

Counts are non-exclusive; one Skill can have several defects.

| Stable reason | Count | Required action |
|---|---:|---|
| `agent_profile_missing` | 268 | Expected baseline; Phase 1 adds the nullable field without backfill and does not modify historical Skills |
| `install_required` | 87 | Keep out of the user's Agent catalog; Marketplace installation or approved system distribution must precede exposure |
| `permission_denied` | 84 | Keep out for this Member; visibility and runtime authorization remain independent backend checks |
| `launch_contract_unavailable` | 54 | Inferred/resolved shell currently asks for a general run but the Runtime resolver returns `not_general_flexible`; repair the authored contract/scope instead of bypassing the resolver |
| `multiple_published_versions` | 5 | Repair the one-Published-Version invariant transactionally and re-check pins |
| `runtime_not_ready` | 2 | Repair Deep Agent runtime; do not hide the reason in Admin Diagnostics |
| `invalid_visibility_scope` | 1 | Replace legacy `org` with an explicitly approved `system/shared/user` value; do not create Department Agent semantics |
| `stale_version_pin` | 1 | Remove or repoint the pin to a Published Version of the same Skill |
| `hidden_platform_substrate` | 1 | Keep hidden permanently |

`profile_missing` in the older execution-plan checklist is treated as an audit-label alias. The canonical external reason is D-05's `agent_profile_missing`.

## 4. Concrete anomalies

Multiple Published Versions:

- `58024899-e7a4-45b2-8969-d026620658cc` — 数管通知
- `62592d2c-4835-46ff-9ab6-2ee25276f5be` — 网安法规问答
- `71a193d9-ffc1-43aa-a7e2-0d6181a14af6` — pptx-generator2
- `ef908677-b8ed-4039-b9d4-e885d7c59047` — 病历质控（样板）
- `f5f3bcc8-9570-4ffa-80de-f3647d02cce4` — BMI计算

Illegal visibility:

- `0213e73e-5fe4-4e48-b7df-e74a3846d37a` — 住院药历生成 v2（流程图正式版）, current value `org`.

Stale pin:

- `a7f7744b-5129-43ff-9d76-d363a891b529` — 医保申诉. One active install is pinned to a version that is no longer Published.

Runtime not ready:

- `376e458b-9146-4db2-917f-2b8a8560372f` — t-ecl-a975bf74
- `ad405c99-4727-4908-99f2-4fe712cc8d6c` — t-ecl-210ff567

The hidden substrate is the sole Published Version whose `runtime_adapter=default_chat_agent`; it must never enter user-visible Skill or Agent lists.

## 5. Historical compatibility samples

The audit found rows representing the three Runtime shapes. They are not product candidates and require no Phase 1 mutation:

| Kind | Historical Skill | Resolver for ordinary Member | Read-only conclusion |
|---|---|---|---|
| Chat | `bf1badb5-706f-4d74-b419-8dac408c7f3c` 通讯录查询（样板） | runnable, unique version | proves Chat-shaped resolver/contract fields; remains Profile `NULL` |
| Case | `0b87c2d0-8688-428b-9754-72faddb2ae45` PPI专项处方点评0508 | runnable, unique version | proves Case snapshot/outcome shape; remains Profile `NULL` |
| Workflow | `7f9aef1d-8dfb-49c8-89e0-2b0c74b9ca32` workflowtest | `install_required` | proves Workflow trace shape only; explicitly non-product |

Detailed run evidence and the pilot decision are in [`v2-agent-pilot-skills.md`](./v2-agent-pilot-skills.md).

## 6. Gate verdict

Epic 000B audit: **PASS** — every active Published Skill is present in the JSON, aggregate counts are asserted against details, and the database was not modified.
Real-data exposure count: **ZERO AS DESIGNED** — this does not block Phase 1 Product Profile/Admin Diagnostics. Ordinary Agent Catalog/Workspace remains deferred until a real business requirement selects a Skill.
