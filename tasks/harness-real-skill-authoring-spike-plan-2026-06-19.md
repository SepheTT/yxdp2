# Harness Real Skill Authoring Spike Plan

Date: 2026-06-19
Branch target: `main`

## 0. Decision After Review

Do one small real-skill authoring spike before building any more authoring
infrastructure, but do **not** repeat the platform-KB path as a new bundle.

Claude's review is accepted on the main point: a new `drug-label-kb-qa-v1`
bundle would be the third pass over the same easy path:

- Stage 1 already proved the existing platform-KB demo can import, publish,
  bind KB, run, mint Evidence Tokens, and finalize token evidence.
- The authoring trial already produced a `drug-label-kb-qa` draft from docs.
- Re-authoring another KB-QA bundle would mostly confirm what we already know.

So this plan has two tracks:

1. **Optional closure track:** if we only want to prove the trial draft can run,
   reuse the existing trial bundle, mark it as a spike, and do not create a
   third near-duplicate template.
2. **Default discovery track:** test a new authoring surface that is still
   small but less de-risked: uploaded runtime files.

The default track is the useful next step.

## 1. Target Skill

Working name:

`medication-table-file-check-spike-v1`

User-facing purpose:

Given a synthetic uploaded medication table, check whether each row has the
minimum fields needed for later medication review:

- drug name
- dose/strength
- frequency
- route
- start date or duration if present

The skill should return a structured `/output/result.json` that lists:

- normalized rows;
- missing required fields by row;
- file-level warnings, such as unsupported columns or unreadable rows;
- `insufficient_info` when the table does not provide enough information.

This is a runtime-file authoring spike, not a clinical reasoning skill. It does
not decide whether the regimen is clinically appropriate.

## 2. Why This Target

This target is deliberately different from Stage 1:

- It exercises uploaded runtime files and `/input` staging.
- It forces the author to decide how to describe file inputs instead of using
  `search_skill_kb`.
- It tests whether `RUNTIME_FILES.md` and `SKILL_PKG_REFERENCE.md` are enough
  for a strong model to author a file-based skill.
- It may expose the `launch_contract` gap already documented in
  `SKILL_PKG_REFERENCE.md`.

It is still small:

- use synthetic/no-PHI CSV first;
- Excel is optional only if existing local runtime support is obvious;
- no KB binding;
- no Evidence Token requirement;
- no ECL changes;
- no weak-model claim.

## 3. Allowed Starting Material

Authoring should primarily use repo-native authoring docs:

- `docs/skill-authoring/README.md`
- `docs/skill-authoring/CAPABILITIES.md`
- `docs/skill-authoring/DATA_SOURCES.md`
- `docs/skill-authoring/SKILL_PKG_REFERENCE.md`
- `docs/skill-authoring/RUNTIME_FILES.md`
- `docs/skill-authoring/validator/validate_skill_package.py`
- existing templates only as examples, not as blind copy targets

Exception rule:

If implementation requires reading backend source to answer an authoring
question, record:

- the exact question;
- the source file read;
- what the docs failed to explain.

This is not a clean-room proof. It is a "build one real thing and record doc
gaps" spike.

## 4. Non-Goals

Do not do these in this spike:

- Do not build Generator Pack.
- Do not build Validator v1.
- Do not productize required-check coverage.
- Do not add Chart-QC authoring support.
- Do not add true PHI/case-context support.
- Do not claim weak-model readiness.
- Do not retire or modify ECL.
- Do not add a generalized lifecycle runner.
- Do not implement a broad Data Source Pattern Pack.
- Do not make uploaded files into Evidence Tokens.

## 5. Bundle Location And Naming

Because this is a spike, avoid making it look like a production skill.

Default bundle path:

`storage/skill-templates/medication-table-file-check-spike-v1/`

If the spike succeeds and becomes product-worthy, rename or promote it in a
separate commit. Until then, keep `spike` in the name.

Do not create another `drug-label-kb-qa-v1` template unless the existing trial
draft is proven unusable and that reason is written down.

## 6. Execution Plan

### S0. Preflight

- Confirm local `main` contains the current authoring docs.
- Confirm local dev stack is available or start it through
  `scripts/dev/start-local-stack.sh`.
- Confirm no PHI inputs are used.
- Create one synthetic CSV fixture with 3-5 medication rows.

No global evidence-token flag is required for the default runtime-file spike.

### S1. Author The Bundle

Create a small package with:

- `skill.pkg.json`
- `SKILL.md`
- `references/output_contract.md`
- optionally `scripts/` only if plain sandbox commands are not enough

Expected package shape:

- `pack_format: deep_agent_bundle`
- `suggested_runtime_mode: deep_agent`
- `suggested_execution_protocol: tool_runtime_v1`
- no `search_skill_kb` unless the skill truly needs KB, which this spike does
  not
- explicit instructions to read uploaded files from `/input`
- final `/output/result.json`

Use `SKILL_PKG_REFERENCE.md` to avoid treating `launch_contract` as a reliable
runtime upload knob. If upload UX depends on `launch_contract`, record that as
a platform/doc gap instead of patching broadly.

### S2. Static Checks

Run:

```bash
PYTHONPATH=backend python docs/skill-authoring/validator/validate_skill_package.py \
  storage/skill-templates/medication-table-file-check-spike-v1
```

If the validator is too platform-KB-specific or misses file-authoring mistakes,
record that as a possible future validator gap. Do not expand the validator in
this spike unless the bundle cannot be evaluated manually.

### S3. Import / Materialize / Publish

Use existing local package import/materialize/publish paths. Do not invent a
new runner.

Hard gates:

- materialized version has `runtime_mode=deep_agent`;
- materialized version has `execution_protocol=tool_runtime_v1`;
- publish reaches `runtime_status=ready`.

Do not require `tool_runtime_tools_json` for this spike if no host tools are
declared. This is a sandbox/runtime-file skill, not a platform-KB skill.

### S4. Runtime File Run

Run one local skill execution with the synthetic CSV attached through the
existing programmatic `input_files` path. Do not require the product UI to show
an upload button for this spike.

Expected file behavior:

- the file is visible under `/input`;
- the skill reads only `/input` and writes only `/work` or `/output`;
- result output references rows/cells or row numbers from the uploaded file;
- no PHI appears in trace/artifacts.

Attribution rule:

- If `input_files` cannot stage the CSV into `/input`, that is a runtime-file
  execution gap.
- If the run works programmatically but the product UI does not expose upload
  because `launch_contract` is inferred as chat/general, that is a UI/authoring
  declaration gap, not proof that the runtime cannot process files.
- If table upload is supported by a specialized runtime adapter elsewhere, do
  not report this spike as "platform cannot do table files." This spike only
  evaluates the general `deep_agent + tool_runtime_v1` authoring path.

### S5. Result Shape

Expected `/output/result.json` should include:

- `schema_version`;
- `input_file_summary`;
- `normalized_rows`;
- `row_issues`;
- `overall_status`, with `insufficient_info` when required fields are missing;
- evidence-like row references may point to input rows, but this spike does not
  create platform Evidence Tokens for file facts.

Do not evaluate medical correctness. This smoke proves only file authoring,
runtime-file visibility, and output structure.

### S6. Optional KB Trial Closure

Only if needed after the runtime-file spike:

- take the existing
  `storage/skill-templates/authoring-trial-drug-label-kb-qa-v1/` draft;
- rename or mark it as a spike if it is kept;
- run it through the Stage 1 platform-KB lifecycle;
- do not create a third near-duplicate KB-QA template.

This optional track answers only: "can the trial draft run?" It should not be
used to claim broad authoring maturity.

### S7. Closeout

Write a short counts-only closeout under `tasks/`:

- bundle path;
- static validator result;
- materialize/publish status;
- runtime-file run status;
- run id/artifact path if a run occurs;
- whether `/input` file visibility worked;
- whether any upload problem was runtime staging, UI/launch-contract exposure,
  or simply outside the general deep-agent path;
- source reads needed because docs were insufficient;
- decision: keep as checked-in spike template, revise docs, fix a narrow code
  gap, or discard.

## 7. Success Criteria

This spike succeeds if:

- a small file-based skill can be authored mostly from current docs;
- one local run processes a synthetic uploaded CSV through `/input`;
- gaps are specific and small enough to patch in docs or a narrow code seam;
- no broad generator, validator, data-source framework, or ECL work is needed.

## 8. Failure Criteria

This spike fails usefully if:

- the author cannot discover how runtime files are provided to a skill;
- `launch_contract` or run entrypoints make file upload authoring impossible
  without backend archaeology;
- the bundle passes static checks but cannot be run with an uploaded file;
- output structure relies on undocumented file evidence conventions;
- solving it would require a broad new platform abstraction.

Failure should produce a narrow follow-up: a doc patch, a tiny runtime seam, or
a decision to postpone runtime-file authoring. It should not trigger a
generator or broad Data Source Pattern Pack by default.

## 9. Review Questions For Claude

Ask for an adversarial review before implementation:

1. Is runtime-file authoring the right next target, or is it too much compared
   with simply running the existing KB trial draft?
2. Is this still a harness/authoring spike rather than a data-source framework?
3. Are the upload/file assumptions realistic in the current codebase?
4. Does the plan avoid turning a spike bundle into a product skill?
5. Is the distinction clear enough between file row references and platform
   Evidence Tokens?
6. Are the success criteria honest, or do they overclaim authoring maturity?
