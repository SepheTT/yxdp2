# v2 Agent Single-Skill Launch Contract

Status: **Phase 0 contract complete; implementation belongs to later Agent Workspace epics**
Invariant: `agent_key = skill_id` and an Agent launch contains exactly one primary Skill.

## 1. Request discriminator

The existing Skill Run request gains controlled fields without replacing the Expert path:

```text
launch_source = agent | skill | chat | scheduled | external
agent_key = optional skill_id
```

For `launch_source=agent`:

```json
{
  "launch_source": "agent",
  "agent_key": "<skill_id>",
  "skill_id": "<same skill_id>",
  "skill_ids": [],
  "case_id": "<optional by resolved Launch Contract>",
  "input_files": [],
  "general_input": {},
  "input_text": null,
  "runtime_options": {"stream": false, "safe_mode": false, "options": {}}
}
```

`skill_ids` is the legacy companion list and must be an empty array. The primary `skill_id` remains required. The client cannot submit a version ID.

## 2. Backend validation order

Before creating a review/general Run, the server must:

1. require the Agent Workspace server flag and permitted rollout cohort;
2. require Member role for launch;
3. require non-empty `agent_key` and `agent_key == skill_id`;
4. reject any non-empty `skill_ids` before case request construction;
5. load and validate Product Profile; require `agent_enabled=true`;
6. apply existing Skill read visibility;
7. reject hidden substrate and illegal visibility;
8. call `resolve_runtime_policy` for the actor, deriving `require_general` from the resolved/inferred Launch Contract rather than a client claim;
9. validate Launch Contract, Entry Shell, Output Object Types and input files;
10. create the Run using only the resolver's `version_id`;
11. write the immutable Agent/Profile/version/relationship snapshot to the Runtime's existing container.

List, detail and launch call the same exposure service. Launch repeats the resolver inside the create transaction/request boundary so a stale catalog response cannot authorize execution.

## 3. Stable rejection contract

| HTTP | Stable code | Trigger |
|---:|---|---|
| 404 | `agent_workspace_disabled` | server flag/cohort not enabled; fail closed |
| 404 | `skill_not_found` | key does not resolve |
| 403 | `permission_denied` | Viewer or backend visibility denies |
| 409 | D-05 exposure reason | Skill/Profile/version/runtime state changed after list/detail |
| 422 | `agent_key_required` | Agent source omits key |
| 422 | `agent_key_mismatch` | `agent_key != skill_id` |
| 422 | `agent_multi_skill_not_allowed` | `skill_ids` contains any item |
| 422 | existing Launch Input code | file/input violates resolved contract |

Response detail uses the existing structured error convention:

```json
{"error": "agent_multi_skill_not_allowed", "message": "智能体模式只允许运行当前一个能力"}
```

The metric `agent_multi_skill_rejection_count` increments on the dedicated rejection code.

## 4. Expert compatibility boundary

- Existing `/skills/{skillId}/run`, `/skills/{skillId}/case` and `/skills/{skillId}/workspace` remain `launch_source=skill` (or omitted legacy default) and preserve current companion selection behavior.
- `UnifiedSkillRunPage` only forces the empty list when `mode=agent`; it must not remove `selectedCompanionSkillIds` from Expert mode.
- A Workflow Agent is still one Skill. Its internal deterministic graph may call multiple capabilities because that orchestration is the Published Workflow Skill itself.
- Agent page must not request companion options, merely hide them visually.

## 5. Runtime routing and version parity

- Entry Shell comes from the resolved Launch Contract, not Product Profile.
- Case path calls the resolver with `require_general=false`; general/chat/workflow paths use the contract's runner scope.
- The resolver result is the only actual version. A version shown by Agent detail is advisory and launch must return a version-changed signal if it differs before creating the Run.
- Case `skill_runs_view.skill_version_id=NULL` does not change launch parity; the created `selected_skills_json` snapshot holds the exact version.

## 6. Snapshot

Each Agent-origin Run persists:

```text
launch_source=agent
agent_key=skill_id
agent_profile_snapshot=<validated authored profile>
agent_profile_sha256=<canonical JSON hash>
resolved_skill_version_id=<resolver result>
runtime_policy_relationship=<owner|admin|user_install|system_distribution>
```

No historical Agent snapshot is synthesized later.

## 7. Required tamper tests

- Agent + one companion → 422 `agent_multi_skill_not_allowed`, no Run row.
- Agent key mismatch → 422, no resolver/run.
- Client attempts stale/foreign version → field rejected/ignored by strict request model and resolver version wins.
- Profile disabled after catalog read → 409 stable exposure reason, no Run.
- archived/unpublished/runtime-not-ready after catalog read → same stable reason as diagnostics.
- Department Head same-department Skill without distribution/install → denied.
- Expert mode with valid companions still creates the same current multi-Skill case payload.
- A future real Workflow Agent launches as one primary Skill with `skill_ids=[]`; no Workflow product is created solely for this test.

## 8. Gate verdict

Epic 000D launch contract: **PASS**. No production route is changed in Phase 0; the contract is sufficiently precise to implement the later Workspace guard without shrinking Expert capability.
