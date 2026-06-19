# Harness Runtime-File Follow-Up Plan

Date: 2026-06-19
Branch target: `main`

## 0. Purpose

This plan covers the three narrow follow-ups exposed by the runtime-file
authoring spike:

1. document the runtime-file lifecycle so authors do not need to read backend
   source to run a file-based skill;
2. stop showing the generic "missing KB binding" publish warning for file-only
   `deep_agent + tool_runtime_v1` skills;
3. use the authoring docs on one real business skill, not another toy spike.

The goal is not to build a broad authoring platform. The goal is to close the
specific gaps proven by the Stage 1 and runtime-file spike evidence.

Already closed before this follow-up:

- The runtime-file spike found that
  `from __future__ import annotations` was rejected as
  `disallowed_import:__future__`.
- That is already fixed on `main` by allowing `__future__` in
  `backend/app/services/compatibility_scanner.py` and locking it with
  `test_future_annotations_import_compatible`.
- Do not re-open this as an authoring-doc warning. It is a scanner fix, not an
  author rule.

## 1. Non-Goals

Do not do these in this package:

- Do not build Generator Pack.
- Do not build Validator v1.
- Do not productize required-check coverage.
- Do not change ECL behavior.
- Do not add PHI / case-context support.
- Do not implement file Evidence Tokens.
- Do not implement UI upload affordance or `launch_contract` authoring.
- Do not build a generalized lifecycle runner.
- Do not add a Data Source Pattern Pack.
- Do not claim weak-model readiness.

## 2. Current Code Facts

Runtime-file docs gap:

- `docs/skill-authoring/RUNTIME_FILES.md` documents `/input`, `/work`,
  `/output`, and tool boundaries.
- It does not document the concrete authoring lifecycle:
  local package import -> materialize -> publish -> upload synthetic file ->
  run with programmatic `input_files` -> inspect trace/artifact.
- The runtime-file spike therefore needed backend source reads for:
  `backend/app/api/v1/skills.py`,
  `backend/app/services/local_skill_package_service.py`,
  `backend/app/api/v1/files.py`,
  `backend/app/services/upload_service.py`,
  `backend/app/services/skill_run_router_service.py`, and
  `backend/app/services/general_task_service.py`.

Publish warning gap:

- `backend/app/services/skill_service.py` currently checks
  `skill_kb_bindings` during `publish_version`.
- If there are no reference KB bindings, it always appends:
  `该 Skill 尚未绑定任何知识库文档，推理时将缺少指南证据支持`.
- The runtime-file spike is a general file-only skill:
  `execution_profile=general_flexible`, `runtime_mode=deep_agent`,
  `execution_protocol=tool_runtime_v1`, and `tool_runtime_tools_json=null`.
- For that class of skill, the warning is misleading. It is not a runtime
  blocker and not a missing capability.

Real business skill gap:

- The platform now has two observed authoring paths:
  platform KB with Evidence Tokens and runtime-file CSV via `/input`.
- Both are still small examples.
- The next meaningful validation is one real business skill chosen by the user,
  not another generic demo.

## 3. Step A — Runtime-File Lifecycle Mini-Walkthrough

### A1. Documentation

Patch `docs/skill-authoring/RUNTIME_FILES.md` with a new section:

`Programmatic input_files smoke`

It should show the authoring lifecycle at the concrete endpoint/service level:

1. create or reuse a `deep_agent_bundle + tool_runtime_v1` bundle;
2. run `validate_skill_package.py`;
3. import the local package through:
   - API: `POST /api/v1/skills/packages/import-local`
   - service: `import_local_skill_package`
4. materialize the package through:
   - API: `POST /api/v1/skills/packages/{package_id}/materialize`
   - service: `materialize_local_skill_package`
5. publish through the existing skill publish path and confirm
   `runtime_status=ready`;
6. create/upload one synthetic file record through:
   - API: `POST /api/v1/files`
   - service: `save_uploaded_files`
7. run through the programmatic `input_files` path:
   - API: `POST /api/v1/skill-runs`
   - service path: `skill_run_router_service` -> `run_skill_sync`
   - direct local smoke helper path, when used in tests/spikes:
     `run_skill_sync(..., runtime_file_ids=[...])`
8. inspect trace for `/input` staging:
   - `list_files(path="/input")`;
   - `execute_command` or `read_file` consuming `/input/<file>`;
   - `/output/result.json` artifact.

The section must explicitly say:

- runtime-file smoke is not product UI upload validation;
- if programmatic `input_files` works but UI lacks an upload button, that is a
  UI/`launch_contract` declaration gap;
- uploaded file rows are not platform Evidence Tokens;
- use synthetic/no-PHI files for authoring smoke.

### A2. Link From README

Patch `docs/skill-authoring/README.md` so the uploaded runtime file entry points
to the lifecycle smoke section, not only the runtime contract.

### A3. Tests

Patch `backend/tests/unit/test_skill_authoring_docs.py` with static doc checks:

- `RUNTIME_FILES.md` contains `Programmatic input_files smoke`;
- it mentions `input_files`, `/input`, `runtime_status=ready`,
  `list_files(path="/input")`, and `launch_contract`;
- README points runtime-file authors to `RUNTIME_FILES.md`.
- the concrete lifecycle symbols written into `RUNTIME_FILES.md` are guarded by
  the existing symbol-anchor helper (`_anchor_symbol_resolves`), not just by
  content-presence checks. At minimum, resolve:
  - `import_local_skill_package` in
    `backend/app/services/local_skill_package_service.py`;
  - `materialize_local_skill_package` in
    `backend/app/services/local_skill_package_service.py`;
  - `save_uploaded_files` in `backend/app/services/upload_service.py`;
  - `run_skill_sync` in `backend/app/services/general_task_service.py`;
  - the API route functions `import_local_package`,
    `materialize_skill_package_item`, and `upload_files`.

No backend runtime code should be needed for Step A.

## 4. Step B — Publish Warning Narrowing

### B0. Priority

This is lower priority than Step A. The runtime-file spike succeeded despite
the warning, so Step B may be dropped from the batch if review decides the
cosmetic fix is not worth touching `publish_version` right now.

If kept, implement it narrowly and test that publish readiness semantics are
unchanged.

### B1. Behavior

Patch `backend/app/services/skill_service.py` so the generic no-KB publish
warning is not emitted for file-only general deep-agent skills.

Conservative initial rule:

Suppress the warning only when all are true:

- `execution_profile == "general_flexible"`;
- `runtime_mode == "deep_agent"`;
- no normalized `tool_runtime_tools_json` declares `search_skill_kb`.

Keep the warning for:

- non-general clinical skills;
- any skill that declares `search_skill_kb`;
- existing paths where the skill likely expects reference KB evidence.

This deliberately avoids a broad product-policy rewrite. It only fixes the
misleading warning exposed by the runtime-file spike.

### B2. Implementation Notes

Use the existing `tool_runtime_tools_json` value loaded in `publish_version`.
The normalized host-tool helper lives at:

`backend/app/services/tool_runtime/tool_authority.py`

Relevant function:

`load_tool_runtime_tools`

The helper should be used defensively. If parsing fails or the value is
unknown, prefer keeping the warning rather than accidentally hiding it.

### B3. Tests

Patch `backend/tests/unit/test_skill_editor_backend.py` or a focused unit test:

1. general flexible + deep_agent + no `tool_runtime_tools_json` + zero KB
   bindings -> no missing-KB warning;
2. general flexible + deep_agent + `search_skill_kb` declared + zero KB
   bindings -> missing-KB warning remains;
3. non-general skill + zero KB bindings -> existing behavior remains.
4. publish readiness behavior remains unchanged; the patch only changes whether
   the warning text is appended.

Do not change publish readiness semantics.

## 5. Step C — One Real Business Skill

### C0. Required Decision

This step needs a business target from the user before implementation.

Do not invent a fake target. If the target is not chosen, stop after Step A and
Step B.

Good target shape:

- uses real business workflow, but synthetic/no-PHI development inputs first;
- fits one existing authoring path:
  - platform KB + Evidence Tokens, or
  - runtime files via `/input`, or
  - bundle-local deterministic assets;
- can be validated with one local smoke;
- does not require UI upload productization, PHI, case-context, or ECL changes.

### C1. Candidate Criteria

Prefer a target that answers one operational question, for example:

- uploaded department medication table completeness check;
- uploaded drug list normalization and missing-field report;
- local formulary/rule table consistency check;
- platform-KB label Q&A for a specific internal document family.

Avoid targets that require:

- real PHI;
- arbitrary DB/view access;
- multi-document Chart-QC;
- hard clinical correctness claims;
- weak-model readiness proof as part of the first smoke.

### C2. Execution Pattern

Once the target is chosen:

1. author the skill using the docs, not by reading backend first;
2. run static validator;
3. import/materialize/publish;
4. run one local smoke with synthetic/no-PHI input;
5. write a closeout:
   - source reads required;
   - runtime result;
   - whether docs were enough;
   - whether the skill should be kept, revised, or discarded.

This can be done in the same implementation batch as Step A and Step B only if
the business target is chosen before development starts.

## 6. Suggested One-Batch Execution After Review

If Claude review finds no P0/P1:

1. implement Step A docs + doc tests;
2. optionally implement Step B warning narrowing + unit tests only if the
   review agrees it is worth touching the publish path;
3. ask for or consume the already-chosen business target;
4. implement Step C only if the target is concrete enough;
5. run focused tests:
   - `backend.tests.unit.test_skill_authoring_docs`;
   - `backend.tests.unit.test_skill_editor_backend` relevant publish tests;
   - static validator on any new business skill bundle;
6. if a real skill is built, run one local smoke and write a closeout.

If Step C lacks a concrete target, do not block Step A/B. Commit Step A/B, then
start a separate target-selection turn.

## 7. Review Questions For Claude

1. Is the plan still aligned with the harness authoring goal, or is it drifting
   into a broader framework?
2. Is Step A enough to close the documented lifecycle gap without creating a
   runner?
3. Is Step B's warning suppression rule too broad or too narrow?
4. Are the proposed tests enough to prevent warning regressions?
5. Does Step C correctly require a real user-selected target before coding?
6. Should the first real business skill use platform KB or runtime files, given
   the current observed paths?
