# Default Agent D3 Pilot Results

Date: 2026-06-26
Branch: `codex/skill-studio-home-ia-simplify`
Commit: `4591d4dc feat: add default agent preflight routing`
Pilot user: `d3-pilot-user`

## Flags

Case 0:

```env
FEATURE_DEFAULT_AGENT_CHAT=true
FEATURE_DEFAULT_AGENT_PREFLIGHT=false
```

Cases 1-10:

```env
FEATURE_DEFAULT_AGENT_CHAT=true
FEATURE_DEFAULT_AGENT_PREFLIGHT=true
```

After the pilot, `FEATURE_DEFAULT_AGENT_PREFLIGHT=true` was removed from `backend/.env`, and the local stack was restarted. A final running-run scan returned `[]`.

## Decision

Continue pilot. D3 routing passed.

No D3 rollback is recommended. The pilot found one non-D3 execution note: Case 4 correctly routed to Default Agent and matched `operational_request`, but the Default Agent run later failed because the external LLM `/chat/completions` request returned HTTP 400. That is a runtime/provider issue, not a preflight routing failure.

Follow-up pilot note: after this checklist, a smaller pilot found one false negative: `写个 Python 程序算 BMI` routed to `direct_chat`. Commit `cb800fb9 fix: route code generation requests to default agent` added code/program generation wording to the `file_or_artifact` rule and verified the prompt now routes to `agent_run`.

## Summary Table

| Case | Session | Expected | Actual | Result |
| --- | --- | --- | --- | --- |
| 0 flag-off control | `484f361f-4852-4c71-b26e-6e9df4b1af2a` | `agent_run` | `default_agent` stream + `agent_chat` run `76b8b4a6-d6d0-4515-b321-497b32fbb2d0` | Passed; run cancelled |
| 1 simple greeting | `67275b58-e908-4e27-a84e-32790e60f0d8` | `direct_chat` | No `default_agent`; no `agent_chat` run; first response in 2.06s | Passed |
| 2 simple definition | `8517cb35-b57d-4463-b322-97c6a72f75d9` | `direct_chat` | No `default_agent`; no `agent_chat` run; ordinary Chat called `search_knowledge_base`; 9.80s | Passed |
| 3 multi-step planning | `9aa4abe9-fbd3-4473-aecd-bb0d6f992e23` | `agent_run` | `agent_chat` run `a42c99d5-7ead-4490-983d-3fed90fdc878` | Passed; run cancelled after route evidence |
| 4 operational request | `db02ec2a-a2c0-43f1-9f26-ab9100a4b693` | `agent_run` | `agent_chat` run `74b59fba-376e-4377-bc5e-68dc46dfcbea`; log matched `operational_request` | Route passed; execution failed later with LLM HTTP 400 |
| 5 file generation | `8dbe797f-4863-4b35-8c6b-501d63505d6b` | `agent_run` | `agent_chat` run `78ad4599-21fd-478c-986a-5d5cfe00dbfa` | Passed; run cancelled after route evidence |
| 6 uploaded/ref file | `5c156aec-d49b-4e86-b369-796f2198b364` | `agent_run` | Uploaded `cd71df89-edef-4191-b2b1-3110ccafa373`; `agent_chat` run `2b8dfac7-9dd6-41f9-8559-1f6d8a01e3f9` succeeded | Passed |
| 7 pinned skill | `e5abc2d0-5a21-4b90-a64a-20d309bc46c8` | pinned | `run_skill` pinned stream; run `27d73317-02d1-4158-9fdf-93b9d09fce5c` with `run_purpose='pinned_skill_chat'`; no `agent_chat` run | Passed |
| 8 default skill session | `dee5e419-f989-4038-8fa6-a437fca045c7` | `agent_run` | `agent_chat` run `ec21c678-b3d3-4e07-bdc1-7c4f95df4cdd` | Passed; run cancelled |
| 9 continuation | `e3808dfe-12e2-4f3c-a15e-667695d8cb41` | `agent_run` | `agent_chat` run `88112abb-b490-4fef-a983-17caeb62f53b` succeeded | Passed |
| 10 stop/cancel | `42f2fdbc-5f8e-485e-ac32-c6415e7d3549` | `cancelled` | `agent_chat` run `383a0da1-71ee-4905-a0e9-5131876de8dd` ended `cancelled` with `cancel_requested=true` | Passed |

## Route Evidence

Direct cases:

- Case 1 streamed ordinary text and produced no hidden Default Agent run.
- Case 2 produced no hidden Default Agent run. It did call ordinary Chat `search_knowledge_base`, which is expected and confirms the D3 distinction: `direct_chat` means no hidden Default Agent runtime, not "no ordinary Chat tools".

Agent cases:

- Case 0 with preflight off created a Default Agent tool call and `run_purpose='agent_chat'`.
- Case 3 created a Default Agent tool call and `run_purpose='agent_chat'`.
- Case 4 created a Default Agent tool call and `run_purpose='agent_chat'`.
- Case 5 created a Default Agent tool call and `run_purpose='agent_chat'`.
- Case 6 created a Default Agent tool call and `run_purpose='agent_chat'` with uploaded file id `cd71df89-edef-4191-b2b1-3110ccafa373`.
- Case 8 preserved default-skill-session behavior by routing into Default Agent.
- Case 9 routed continuation/context wording into Default Agent.

Pinned case:

- Case 7 used the pinned skill path. The stream used `toolName='run_skill'`, and the DB run had `run_purpose='pinned_skill_chat'` with no hidden Default Agent run.

Cancel case:

- Case 10 used `/chat/runs/{run_id}/cancel` after `run_progress` appeared.
- Final DB row: `status='cancelled'`, `cancel_requested=true`.
- No pilot run remained stuck in `running` after cleanup.

## Preflight Log Evidence

Representative log snippets were observed in `storage/dev-processes/backend.err.log` before the final restore restart. The restore restart rotated/truncated the live log file, so these snippets are recorded here for durability:

- Case 1: `route=direct_chat`, `rule=simple_message`, `message_len=2`.
- Case 2: `route=direct_chat`, `rule=simple_message`, `message_len=8`.
- Case 3: `route=agent_run`, `keyword: 拆解`, `rule=planning_or_tasks`.
- Case 4: `route=agent_run`, `keyword: 弄一个`, `rule=operational_request`.
- Case 5: `route=agent_run`, `keyword: 生成`, `rule=file_or_artifact`.
- Case 8: `route=agent_run`, `reason=session has a default Skill`, `rule=default_skill`.
- Case 9: `route=agent_run`, `keyword: 计划`, `rule=planning_or_tasks`.
- Case 10: `route=agent_run`, `keyword: 生成`, `rule=file_or_artifact`.

## Notes

### Case 4 Runtime Failure

Case 4 routed correctly and verified the `operational_request` rule. It then failed during execution:

```text
tool runtime failed: Client error '400 Bad Request' for url 'https://aiapi.chocwell.com/v1/chat/completions'
```

The run had already executed Default Agent runtime events, including `list_skills` and `read_file`, before the provider error. This should be tracked as a runtime/provider note, not a D3 routing blocker.

### Artifact Actions

Case 5 was intentionally cancelled after route evidence to keep the pilot bounded. It did not produce artifacts in this run:

```json
{"artifacts": [], "uploads": []}
```

Artifact preview/download/save/open actions were already covered by the D2 artifact surfacing work and were not re-tested as a full generation flow in this D3 routing pilot.

### Backend Logs

The local stack restart after restoring `.env` reset the live backend log file. DB rows and stream observations remain durable; matched-rule log snippets are preserved above.

## Boundary Check

- No hidden Default Agent run for simple direct cases.
- No hidden Default Agent capture of pinned skill.
- No stuck running pilot runs after cleanup.
- No registry/tool authority changes were made.
- No medical strict/evidence/launch_contract/yibao/PPI/Chart-QC code paths were changed.
- No local `.env` flag edit was left behind.

## Next Recommended Action

Keep `FEATURE_DEFAULT_AGENT_PREFLIGHT` behind flag and continue pilot. Do not start lazy sandbox or web tools yet. Watch pilot logs for:

- false negatives: work-like requests routed to `direct_chat`;
- false positives: too many simple asks routed to `agent_run`;
- repeated external LLM HTTP 400 failures in Default Agent runs.
