# Harness Platform Capability Checkpoint

Date: 2026-06-22

Status: checkpoint / scope boundary, not a new implementation plan

Remote baseline: `origin/main@5cc8ecf7`

Drafting branch/head: `codex/harness-launch-contract-files-v1@97afed02`

Dependency commits on `main`:

- `946f2c82 feat: activate PPI runtime file launch contract`
- `fd10bc2a fix: attribute tool runtime llm calls [skip ci]`
- `5cc8ecf7 docs: refresh qwen tool runtime evidence [skip ci]`

Local equivalent commits on the drafting branch:

- `af8e5976 fix: attribute tool runtime llm calls [skip ci]`
- `97afed02 docs: refresh qwen tool runtime evidence [skip ci]`

Branch/tree caveat:

- This checkpoint is written against the remote-main evidence baseline above.
- The drafting branch is not rebased onto all of `origin/main`; in particular,
  the local tree at `97afed02` does not contain the PPI
  `skill.pkg.json.launch_contract` added by `946f2c82`.
- PPI launch-contract / product-run facts below therefore refer to the
  remote-main baseline, not to the local drafting-tree manifest.

## 1. Why This Checkpoint Exists

The harness work has reached the point where adding more platform layers by
default is more likely to create drift than value.

This checkpoint answers one question:

> What is now good enough to stop expanding, and what should only be resumed
> when a real skill exposes a concrete gap?

The rule for the next phase is:

> No new harness framework without a real skill failure that names the missing
> capability.

## 2. What Is Now Done Enough

### 2.1 Tool runtime foundation

Done enough for current real skills:

- `tool_runtime_v1` runs deep-agent skills through a controlled runtime seam.
- Host tools are server-owned, not agent-invented.
- Host tool authority is explicit and fail-closed.
- Tool-runtime model calls are now attributed to `general_runs.run_id`.

Supported but not done as a real-skill capability:

- `read_case_context` is runtime-supported but undemonstrated for real skills.
  It is synthetic-only in the current phase and is not a real PHI / bound-case /
  case-evidence capability.

Current evidence:

- `tasks/tool-runtime-model-attribution-closeout-2026-06-21.md`
- `tasks/qwen36-tool-runtime-level-a-refresh-closeout-2026-06-22.md`

Boundary:

- This is not a general agent-quality certification framework.

### 2.2 Runtime-file skill path

Operationally sufficient for current file-based harness skills:

- Runtime files can be staged into `/input`.
- `launch_contract` is the executable input contract.
- PPI has exercised file upload + parser artifact flow.
- Backend preflight is proven for declared `launch_contract` file requirements.
- Programmatic `input_files` smoke is proven.
- Product UI upload is treated as separately evidenced plumbing, not as implied
  by programmatic smoke.

Catalog caveat:

- `docs/skill-authoring/CAPABILITIES.md` still conservatively marks
  `runtime_files_tool_runtime_v1` as `runtime_supported_undemonstrated`.
- This checkpoint does not update the authoring catalog. It records a scope
  judgment based on later PPI/Yibao smoke evidence and remote-main launch
  contract work.

Boundary:

- Do not generalize more file UI rules until a real non-table file skill fails.
- `authoring_contract.data_sources` remains descriptive; `launch_contract`
  remains the executable source.
- Do not treat a programmatic `input_files` smoke as product UI upload
  validation.

### 2.3 Skill authoring reference

Done enough for strong-model-assisted authoring:

- Capability catalog and `skill.pkg.json` field-consumption reference exist.
- Runtime-file lifecycle docs exist.
- A clean authoring trial showed the remaining useful gap was narrow reference
  material, not a generator platform.

Boundary:

- Do not build a generator pack now.
- Strong LLMs can use docs + examples; weak LLM execution is a separate runtime
  question.

### 2.4 Weak-model evidence

Done enough for a minimal current claim:

- Chart-QC has per-run `qwen3.6-27b` actual-call evidence.
- PPI has per-run `qwen3.6-27b` actual-call evidence after the attribution fix.
- Yibao has per-run `qwen3.6-27b` actual-call evidence after the attribution fix.

Current evidence:

- `tasks/qwen36-minimal-weak-model-evidence-closeout-2026-06-21.md`
- `tasks/qwen36-tool-runtime-level-a-refresh-closeout-2026-06-22.md`

Boundary:

- This proves model attribution for representative paths.
- It does not prove clinical correctness or robustness across many inputs.
- Do not build a broad weak-model benchmark until a specific skill fails under
  qwen3.6 in a repeatable way.

### 2.5 Real-skill coverage so far

Observed real paths:

- PPI prescription table review: harness runtime-file skill.
- Yibao appeal: harness runtime-file deterministic/script skill.
- Chart-QC 0519: clinical method path.

Key lesson:

- Clinical/case-review skills already have an existing clinical method path.
- Harness should not rebuild case-context infrastructure for chart-style work
  until we decide that a specific chart skill truly belongs in harness.

## 3. Deferred Capabilities And Their Triggers

### 3.1 Required-check productization

Status: defer.

Why:

- Current Yibao evidence shows the deterministic scripts ran.
- The earlier empty output was fixture/rule-db alignment, not skipped mandatory
  work.

Trigger:

- At least one real skill repeatedly skips required steps despite clear
  instructions, and the skipped work is observable in trace.

Do not do now:

- Do not build a generic required-check platform from theory.

### 3.2 PHI / real case context / case facts as evidence

Status: defer.

Why:

- Current harness case-context support is synthetic-only and undemonstrated in a
  real harness skill.
- Existing chart/case-style work may belong in the clinical method path instead
  of harness.

Trigger:

- A selected harness skill genuinely needs to read real case context inside
  tool-runtime, and the same skill needs case facts to appear as first-class
  evidence.

Do not do now:

- Do not add real PHI context just because it sounds like an eventual need.
- Do not create Case Evidence Tokens until a real harness skill needs them.

### 3.3 ECL retirement matrix

Status: defer.

Why:

- Evidence tokens constrain source fabrication.
- Runtime-file docs constrain file handling.
- Weak-model evidence proves model attribution.
- None of these prove that evidence semantically supports a clinical conclusion.

Trigger:

- Multiple real skills have stable harness-native evidence/coverage mechanisms,
  and we can map each ECL duty to a replacement or an explicit retained role.

Do not do now:

- Do not retire ECL from optimism.

### 3.4 More UI upload / launch-contract productization

Status: defer unless a real UI failure appears.

Why:

- The current table-file path is enough for PPI-like skills.

Trigger:

- A real file skill cannot be launched by an intended user because the product
  UI cannot express its `launch_contract`.

Do not do now:

- Do not polish every possible upload type before the next business skill needs
  it.

### 3.5 Production-default KB QA / guideline lookup

Status: candidate path, not production default.

Why:

- `search_skill_kb` and evidence tokens are observed working, but the capability
  catalog still marks them as architecture-preferred with caveats, not as a
  production default.

Trigger:

- A concrete KB/guideline skill needs this path and passes a skill-specific
  smoke proving:
  - real KB document binding;
  - `search_skill_kb` call;
  - evidence token mint;
  - finalizer expansion;
  - no token fallback;
  - negative / missing-evidence handling.

Do not do now:

- Do not call platform-KB + evidence tokens the default route for all KB skills
  before a skill-specific smoke.

### 3.6 Broad weak-model evaluation platform

Status: defer.

Why:

- We have Level A attribution evidence for representative paths.
- We do not yet have a repeated weak-model execution failure pattern.

Trigger:

- A real business skill works under a strong model but fails under qwen3.6 in a
  repeatable, diagnosable way.

Do not do now:

- Do not build a generic eval suite without a failing skill and concrete
  failure mode.

## 4. The Next Real Decision

The next platform decision is not "which framework to build".

It is:

> What is the next real business skill, and which existing path should own it?

Default routing:

- Uploaded table/file + deterministic script/artifact output: use harness.
- Case-review / chart-QC / PDF medical-record workflow: first inspect the
  clinical method path.
- KB question-answering or guideline lookup: candidate harness path with
  platform KB and evidence tokens, but only after a skill-specific smoke proves
  the binding/search/token/finalizer chain for that business skill.

Only after selecting the skill should we decide whether any deferred capability
is actually pulled in.

## 5. Evidence Matrix

| Claim | Scope | Evidence | Code / Doc Anchor | Caveat |
| --- | --- | --- | --- | --- |
| Tool-runtime model attribution works | Current `tool_runtime_v1` runs | `tasks/tool-runtime-model-attribution-closeout-2026-06-21.md`; `tasks/qwen36-tool-runtime-level-a-refresh-closeout-2026-06-22.md` | `backend/app/services/deep_agent_tool_runtime_service.py`; `backend/tests/unit/test_deep_agent_runtime.py` | Proves model attribution, not agent quality. |
| Runtime files can be processed by harness skills | Programmatic file run path | `tasks/harness-runtime-files-contract-closeout-2026-06-19.md`; `tasks/qwen36-tool-runtime-level-a-refresh-closeout-2026-06-22.md` (`weak-smoke-v1-ppi-000917`, `weak-smoke-v1-yibao-001007`) | `docs/skill-authoring/RUNTIME_FILES.md`; `backend/app/services/launch_input_validator.py` | Programmatic smoke is not automatically product UI validation. |
| `launch_contract` is executable input contract | Declared file requirements | Runtime-file and launch-contract follow-ups | `backend/app/services/launch_input_validator.py`; `docs/skill-authoring/SKILL_PKG_REFERENCE.md` | `authoring_contract.data_sources` is descriptive only. |
| Product UI upload plumbing exists for current table-file path | Product-facing file launch path | Yibao smoke closeout records UI upload path exists; current frontend parses `launch_contract` and renders file input | `tasks/yibao-appeal-second-business-skill-smoke-closeout-2026-06-20.md`; `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx` | PPI ProductRegistry smoke is authoring/product-registry evidence, not `/skills/{id}/run` upload evidence. Do not generalize to every non-table upload type without a failing skill. |
| Authoring docs are enough to continue with strong-model-assisted skill writing | Current harness bundle shapes | Authoring trial closeout and reference docs | `docs/skill-authoring/CAPABILITIES.md`; `docs/skill-authoring/SKILL_PKG_REFERENCE.md`; `docs/skill-authoring/RUNTIME_FILES.md` | Not a generator; not proof weak LLM can author skills. |
| `search_skill_kb` + evidence tokens are available | Architecture-preferred candidate KB path | Stage 1 smoke and capability docs | `docs/skill-authoring/CAPABILITIES.md`; `backend/app/services/tool_runtime/search_skill_kb_tool.py`; `backend/app/services/tool_runtime/evidence_tokens.py` | Observed working, still not production default without skill-specific smoke. |
| `read_case_context` exists | Synthetic HOST_CONTEXT support | Capability docs | `docs/skill-authoring/CAPABILITIES.md`; `backend/app/services/deep_agent_tool_runtime_service.py` | Runtime-supported undemonstrated; synthetic-only; no real PHI/case evidence claim. |
| Required-check productization is not triggered by Yibao/Chart-QC evidence | Yibao and Chart-QC evidence | `tasks/harness-platform-completion-v6-action-closeout-2026-06-21.md` | `backend/app/services/tool_runtime/required_coverage.py` | Yibao ran required deterministic scripts; the issue was fixture/rule-db alignment, not skipped work. |
| PPI required-check coverage exists but remains observe-only | PPI command coverage shape | `docs/skill-authoring/CAPABILITIES.md`; `storage/skill-templates/ppi-single-agentic-v2/references/required_checks.json` | `backend/app/services/tool_runtime/required_coverage.py` | PPI shows command-coverage observation, not answer correctness and not a trigger for broad Required-check productization. |
| Weak-model current evidence is Level A for representative paths | Model attribution only | `tasks/qwen36-minimal-weak-model-evidence-closeout-2026-06-21.md`; `tasks/qwen36-tool-runtime-level-a-refresh-closeout-2026-06-22.md` | `llm_call_audit` rows correlated by run id | Not clinical correctness or robustness. |

## 6. Exception Standard

A deferred capability can resume only when all of these are true:

1. A named real business skill is selected.
2. The skill has a concrete failure or missing workflow step.
3. The failure cannot be fixed inside that skill bundle or existing docs.
4. The missing platform capability is narrower than the proposed solution.
5. The resulting implementation has a smoke/test proving that exact failure is
   closed.

The default reviewer question is:

> Is this a platform capability gap, or just a skill-specific implementation
> gap?

## 7. Immediate Recommendation

Stop platform expansion here.

Next useful work:

1. Choose one real business skill target.
2. Decide whether it belongs to harness or clinical method.
3. Implement only the missing pieces exposed by that skill.

If no real skill target is selected, the correct action is to stop coding
harness platform features for now.

## 8. Submission Boundary

If this checkpoint is submitted, stage only this file:

- `tasks/harness-platform-capability-checkpoint-2026-06-22.md`

Do not stage unrelated dirty files such as `CLAUDE.md`, `.codex/`, `.cowork/`,
`offline-hotfix/`, old `tasks/` drafts, `tmp/`, or local skill trial artifacts.
