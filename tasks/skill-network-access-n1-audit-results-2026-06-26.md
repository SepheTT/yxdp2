# Skill Network Access N1 Audit Results - 2026-06-26

## Scope

N1 only formalizes the existing per-version `agent_policy_json.network_enabled` switch:

- missing `network_enabled` now means network off at runtime
- explicit `network_enabled: true` enables sandbox network
- no web_search/web_fetch tools are added in this batch
- no registry realm, medical/evidence/yibao/PPI/Chart-QC, launch_contract, Team Agent, or sandbox lifecycle changes

## Local DB Audit

Before selective backfill:

- deep_agent versions: 77
- missing `network_enabled`: 44
- published deep_agent versions missing `network_enabled`: 30
- explicit `network_enabled=true`: 1
- explicit `network_enabled=false`: 32

After selective backfill:

- deep_agent versions: 77
- missing `network_enabled`: 40
- published deep_agent versions missing `network_enabled`: 26
- explicit `network_enabled=true`: 5
- explicit `network_enabled=false`: 32

## Backfilled Versions

Only four published versions were marked as explicitly network-enabled:

| Skill | Skill version | Reason |
| --- | --- | --- |
| `translate-polisher` | `781c6c73-d77e-4830-9297-c770e6fdce7a` | Bundle instructions use `curl -L https://r.jina.ai/http://<url>` for URL input. |
| `minimax-docx` | `bfb287fd-c5b4-46b6-b995-500299fde9bf` | Setup script downloads .NET with `wget`/`curl`. |
| `minimax-pdf` | `67afb453-97c6-49c5-8e4e-483e2acaa4d6` | Same MiniMax document generation family as `minimax-docx`; bundle is on `/data/storage` and unavailable locally for grep. |
| `minimax-xlsx` | `8228fc97-3cbb-4fec-89da-46d84fdd3fae` | Same MiniMax document generation family as `minimax-docx`; bundle is on `/data/storage` and unavailable locally for grep. |

No bulk enablement was done.

## Verification

- `tool_runtime_v1` missing policy key passes `network_disabled=True` to sandbox.
- `tool_runtime_v1` explicit `network_enabled: true` passes `network_disabled=False` to sandbox.
- legacy deep-agent runtime missing policy key passes `network_disabled=True` to sandbox.
- legacy deep-agent runtime explicit `network_enabled: true` passes `network_disabled=False` to sandbox.
- Non-admin Skill version writes cannot set `network_enabled: true`.
- Non-admin prompt-test requests cannot temporarily override `network_enabled: true`.
- Frontend Skill overview still treats missing policy values as unknown for legacy data display.
- Skill editor now labels the switch as `允许访问互联网` and keeps the first pilot admin-only.
- Regression smoke for one previously published missing-key Skill:
  - Skill: `architecture-diagram`
  - Skill version: `c46cd539-0fdb-426f-a16b-0eb19a23510b`
  - Mode: `LLM_MOCK_MODE=true`
  - Run: `6bc747e5-08b6-4330-8b9e-186342874619`
  - Result: `success`

## Tests

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_deep_agent_runtime.TestAgentNetworkPolicyPermissions \
  backend.tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner \
  backend.tests.unit.test_deep_agent_runtime.TestAgentLoopContextPreservation -v
```

Result: 50 passed.

```bash
cd frontend && npm run test:skill-builder
```

Result: 34 passed.

```bash
git diff --check
```

Result: clean.

```bash
cd frontend && npx tsc --noEmit --pretty false
```

Result: failed only on existing `src/lib/run-skill-artifacts.test.ts` `text` property errors, unrelated to this batch.
