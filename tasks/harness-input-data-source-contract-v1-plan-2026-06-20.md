# Harness Runtime-File Launch Contract v1 Plan

Date: 2026-06-20

Status: implemented plan, revised after code-fact challenge

## 0. Revised Decision

Next platform work should be **Runtime-File Launch Contract Enforcement v1**.

Do **not** create a new `input_contract.runtime_files` schema.

The platform already has `launch_contract` v2 fields that describe file launch requirements:

- `requires_upload`
- `accepts_file_types`
- `max_files_per_run`
- `max_file_size_mb`
- `needs_kb_docs`

The real gap is smaller and sharper:

> `launch_contract` can describe upload requirements, but ordinary general/file skills are not consistently forced to satisfy those requirements before the LLM/tool-runtime loop.

So the next slice is not a new data-source framework. It is:

1. reuse and document `launch_contract` as the single source of truth for runtime-file launch requirements;
2. make authoring/materialization preserve an explicit file-oriented `launch_contract` for ordinary file skills;
3. extend the existing launch-input validator so declared file requirements fail before LLM execution.

## 1. First-Principles Frame

The platform should make skill execution boring:

- A strong model writes a skill.
- The skill declares what the user must provide at launch.
- The platform publishes one canonical run contract.
- UI/API can ask for the right inputs.
- Runtime rejects missing or incompatible inputs before wasting an LLM call.
- A weaker model follows instructions; it does not infer platform plumbing.

From this frame, the primitive is not "a new data source schema". The primitive is:

> one launch contract, honored at authoring, publish, UI/API, and runtime.

## 2. Code Facts Verified Before This Revision

This plan revision is based on current source inspection, not only prior memory:

- `backend/app/services/launch_contract_service.py` already defines and normalizes v2 upload fields.
- `infer_launch_contract()` prioritizes explicit `version.launch_contract_json`, then `skill.default_launch_contract_json`, then inference.
- `_should_honor_explicit_contract()` intentionally honors general-scope explicit contracts when they declare `runner_scope=general`, `accepts_file_types`, `requires_upload`, or `input_mode`.
- `backend/app/services/launch_input_validator.py` already contains `validate_launch_input_files()`.
- That validator currently states in its docstring that it intentionally gates only `clinical_table_batch`.
- `local_skill_package_service.py` writes `compiled/launch_contract.json` in the portable-method payload path only. Ordinary local deep-agent bundle materialization needs a narrow bridge from `skill.pkg.json.launch_contract`.
- `docs/skill-authoring/SKILL_PKG_REFERENCE.md` said `launch_contract` was publish-inferred / not reliable for local package authoring. This v1 corrects that for runtime-file skills by making `skill.pkg.json.launch_contract` a supported author path.

## 3. What Is Actually Missing

Not missing:

- A place to store launch requirements: `launch_contract_json` exists.
- Field names for file requirements: `requires_upload`, `accepts_file_types`, `max_files_per_run`, `max_file_size_mb` exist.
- A validation function: `validate_launch_input_files()` exists.
- Programmatic runtime files: `input_files` / `runtime_file_ids` already work.

Missing or incomplete:

- A documented, supported authoring path for ordinary file-based deep-agent bundles to declare upload requirements.
- A guarantee that the declared contract survives materialize/publish for those bundles.
- Runtime preflight for ordinary general/file skills. Today the validator is focused on `clinical_table_batch`.
- Documentation that tells authors to use `launch_contract`, not a new `input_contract`.

## 4. Scope: v1 Runtime Files Only

### In Scope

V1 should support uploaded runtime files through `launch_contract`.

Example target contract shape:

```json
{
  "contract_schema_version": "v2",
  "mode": "job",
  "runner_scope": "general",
  "result_surface": "artifact_preview",
  "requires_upload": true,
  "accepts_file_types": ["xlsx", "csv"],
  "max_files_per_run": 1,
  "max_file_size_mb": 50,
  "needs_kb_docs": false,
  "needs_case_pdf": false
}
```

Authoring location:

- Use `skill.pkg.json.launch_contract`.
- `materialize_local_skill_package` bridges it into `_create_general_version`.
- `_create_general_version` normalizes it and persists `version.launch_contract_json`.
- Do not invent `input_contract.runtime_files`.

### Out of Scope

- DB view / host SQL tools.
- Real PHI authorization or approval workflows.
- Case context snapshots or case facts as evidence.
- Platform KB binding changes.
- Evidence Tokens for uploaded file rows.
- Generic Data Source Framework.
- Generator Pack or full authoring wizard.
- Required-check productization.
- General weak-model evaluation platform.
- ECL retirement.
- Broad frontend redesign.

## 5. Relationship To The Five Deferred Buckets

### 5.1 UI Upload / Launch Contract Productization

This is the only deferred bucket that should move now, but only in backend/API-first form.

Do the smallest useful version:

- canonical `launch_contract` contains upload requirement;
- API exposes it;
- runtime enforces it.

Only add frontend upload affordance if it is a small consumer of existing API data. Otherwise mark UI as v1.1.

### 5.2 Required-Check Productization

Do not do now.

Required-check answers "did the skill perform required work?" That is downstream of a run that can reliably receive inputs. Runtime-file launch enforcement comes first.

### 5.3 Weak-Model Execution Evaluation

Do not build a general evaluator now.

We have one successful PPI weak-model smoke and one file-format extension smoke. That is useful evidence, not enough to justify an evaluation platform.

### 5.4 PHI / Real Case Context / Case Facts Evidence

Do not do now.

Runtime-file launch requirements can be enforced without solving patient-context provenance or case-fact evidence semantics.

### 5.5 ECL Retirement Matrix

Do not do now.

Launch contracts prevent missing inputs. They do not prove evidence supports conclusions. ECL retirement still needs broader harness-native coverage evidence.

## 6. Proposed Implementation Slices

### Slice A — Code-Fact Audit

Before editing, document the actual current seams:

- `infer_launch_contract()` priority and `_should_honor_explicit_contract()`.
- Ordinary local deep-agent bundles do not consume `compiled/launch_contract.json`; that path is portable-method behavior. Use the `skill.pkg.json.launch_contract` bridge.
- How `skill.pkg.json` / `compiled/launch_contract.json` / `default_launch_contract_json` are treated in local import, materialize, and publish.
- Where `/api/v1/skill-runs` and `run_skill_sync` call or bypass `validate_launch_input_files()`.
- How uploaded file extension/name/size are available to the validator.
- Which API/frontend surfaces already return `launch_contract`.

Output: ordinary bundles do not currently consume `compiled/launch_contract.json`; use the `skill.pkg.json.launch_contract` bridge.

### Slice B — Make Authoring Path Explicit

Goal: an ordinary runtime-file skill can declare upload requirements using `launch_contract`, and the declaration persists to `version.launch_contract_json`.

Implementation:

- Read `skill.pkg.json.launch_contract` during ordinary local package materialization.
- Pass it through `overrides["launch_contract"]`.
- Normalize it in `_create_general_version`.
- Store it as `skill_versions.launch_contract_json`, so `infer_launch_contract()` priority 1 honors it.

Forbidden implementation shape:

- New parallel `input_contract.runtime_files` source of truth.

Acceptance:

- A local deep-agent bundle can declare `requires_upload=true`, accepted types, max files, and max file size.
- After materialize/publish, `infer_launch_contract()` returns the explicit upload contract.
- Malformed contract fails closed or falls back with a clear validator/publish error, not silent misbehavior.
- Old no-contract skills continue to infer their previous contracts.

### Slice C — Extend Existing Runtime Preflight

Extend `validate_launch_input_files()` instead of creating a separate preflight system.

Behavior:

- If the effective launch contract requires upload and no file is provided, fail before LLM call.
- If file count exceeds `max_files_per_run`, fail before LLM call.
- If extension is not in `accepts_file_types`, fail before LLM call.
- If file size exceeds `max_file_size_mb`, fail before LLM call if current metadata makes that reliable.
- Existing no-contract skills should not be newly gated.
- Programmatic `input_files` that satisfy the contract should continue to work.

Acceptance:

- Validation happens before agent/tool-runtime execution.
- Error messages are actionable.
- `clinical_table_batch` behavior is preserved.

### Slice D — Documentation Corrections

Update authoring docs to match reality:

- `SKILL_PKG_REFERENCE.md` should stop saying launch behavior is simply not author-controllable if this v1 creates a supported author path.
- `RUNTIME_FILES.md` should point authors to the launch-contract declaration and explain that `/input` is runtime staging, not the product declaration.
- Validator docs/examples should show `launch_contract` rather than a new `input_contract`.

### Slice E — Focused Tests

Add focused tests only:

- materialize/publish preserves explicit runtime-file launch contract;
- validator or publish path rejects malformed launch contract;
- run without required file fails before LLM/tool execution;
- run with wrong extension fails before LLM/tool execution;
- run with valid `.xlsx` or `.csv` passes preflight;
- existing no-contract general skill behavior remains unchanged;
- current `clinical_table_batch` validator tests still pass.

Do not create a generic lifecycle runner.

## 7. Product Semantics

User-facing meaning:

> This skill requires an uploaded file. Accepted types: `.xlsx`, `.csv`.

Avoid exposing implementation language such as `/input`, `tool_runtime_v1`, or "sandbox staging" in normal UI text.

Technical docs may explain:

- runtime files are staged under `/input`;
- the author declaration lives in `launch_contract`;
- the skill may inspect `/input` with `list_files`;
- deterministic scripts are preferred over hand-written artifacts for structured file parsing.

## 8. Success Criteria

This package is successful if:

- there is one source of truth for runtime-file launch requirements: `launch_contract`;
- ordinary file skills can declare required uploads without backend archaeology;
- publish/materialize preserves the declaration;
- API can expose the requirement;
- missing/wrong files fail before the LLM call;
- existing no-contract and table-batch skills do not regress;
- no PHI/case/evidence-token scope leaks into the implementation.

This package is not expected to prove:

- clinical correctness;
- weak-model quality across skill families;
- complete data-source unification;
- ECL retirement readiness.

## 9. Risks / Review Targets

Ask Claude to review these aggressively:

1. Does the plan now correctly reuse `launch_contract`, or is there still any parallel source of truth?
2. Is the proposed authoring path real for ordinary local deep-agent bundles, not only portable-method packages?
3. Does extending `validate_launch_input_files()` cover both `/api/v1/skill-runs` and service-level `run_skill_sync` paths, or only one?
4. Does preflight truly run before LLM/tool execution?
5. Does it preserve existing programmatic `input_files` behavior?
6. Does it accidentally gate legacy/no-contract skills?
7. Does it preserve `clinical_table_batch` behavior?
8. Are file extension and size checks based on reliable metadata?
9. Is frontend/UI safely deferred unless the surface is tiny?
10. Does documentation accurately distinguish product declaration (`launch_contract`) from runtime staging (`/input`)?

## 10. Recommended Review Prompt

Use this with Claude:

```text
请对 tasks/harness-input-data-source-contract-v1-plan-2026-06-20.md 做对抗性 review，不要盲从。

重点从第一性原理和真实代码事实判断：
1. 计划是否已经正确从“新造 input_contract”收回到“复用 launch_contract”？
2. launch_contract 的作者声明路径对 ordinary local deep-agent bundle 是否真实存在，还是只对 portable method package 有效？
3. 如果 ordinary bundle 还没有声明入口，最小桥接点应该在哪里，避免第二套事实源？
4. validate_launch_input_files 扩展是否是正确切口？会不会只覆盖 review/skill-runs 的一条路径，漏掉 run_skill_sync 或后台路径？
5. preflight 是否一定发生在 LLM/tool-runtime 前？
6. 旧 no-contract general skills、programmatic input_files、clinical_table_batch 是否不回归？
7. SKILL_PKG_REFERENCE.md / RUNTIME_FILES.md 应该怎么改，避免继续误导作者？
8. 是否应该现在做 frontend upload button，还是 backend/API-only 足够？
9. 哪些内容必须继续 defer：required-check、弱模型评测、PHI/case facts evidence、ECL 退场？

请用 P0/P1/P2 findings 输出，必须给代码事实或明确要求 Codex 开工前核的文件/函数，不要只给抽象意见。
```

## 11. Decision Gate

Do not implement until review answers:

1. Is this now a `launch_contract` enforcement slice rather than a new schema?
2. Is the ordinary-bundle authoring path real, or do we need a tiny bridge?
3. Is v1 small enough: launch-contract declaration + validator enforcement + docs/tests, with UI deferred unless trivial?

If any answer is no, run a code-fact spike before coding.
