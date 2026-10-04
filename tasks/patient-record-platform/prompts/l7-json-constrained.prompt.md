Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-l7json` (branch `fix/l7-json-constrained`, from main 345b65b54). Production change authorised for this fix. First verify every claim below against the code and report anything that is wrong.

## Goal

Patient-record report calls in the material-block planned path (`backend/app/services/material_blocks/runtime.py`) should stop failing on JSON syntax.

In the last L7 round, 3 of 6 runs had at least one draft rejected with `Expecting ',' delimiter`. Each rejection cost one extra 25k-token model call; the slowest run took 112 s. The raw drafts were not kept, so the exact cause is unknown. The likely cause is unescaped ASCII double quotes inside Chinese text.

## Evidence (probe, real qwen3.8-27b endpoint, 2026-10-04)

With `response_format={'type':'json_schema','json_schema':{'name':..,'strict':True,'schema':..}}`, the endpoint returns valid JSON every time (5/5):

- even when the prompt says "do not output JSON, write a poem";
- inner quotes are escaped;
- keys and nesting follow the schema;
- `enum` is NOT enforced (an out-of-enum gap code went through);
- the output is wrapped in a one-element top-level list: `[{...}]`.

Earlier, `json_object` mode was turned off (#607) because repair answers came back near-empty under it. `json_schema` is a different mode and is untested in the full flow.

## What to build

1. **Schema-constrained report calls.**
   - Report-writing calls (the report step and its format/evidence repairs) send a `json_schema` response_format built from the existing report shape (`patient_record_result_contract.report_shape` / the model-facing shape). Do not hand-write a second copy of the contract.
   - The topics call (`{"kb_queries": [...]}`) gets its own small schema.
   - Unwrap a one-element top-level list before parsing.
   - The schema only guarantees syntax. Every host check (facts, evidence, ledger, gaps normalisation, prose check, salvage) stays exactly as strict as it is now.
2. **Switchable.** The hospital's model server may not support `json_schema`. Make it a setting or model capability, following how the codebase already gates request options (look at `apply_llm_request_options` / model registry options). When the server rejects the parameter (HTTP 4xx naming `response_format`), fall back to the current unconstrained call once and record it in the trace. Default: on for qwen3.8-27b in this environment, unless you find a reason not to.
3. **Fallback repair.**
   - When parsing still fails, try a conservative local repair before spending a model call.
   - Check whether `json_repair` (or an equivalent) is already installed in `backend/.venv`. If you must add a dependency, report the impact on the offline hospital release package (wheels / requirements lists), or write a small, bounded repair yourself for the two common cases: a missing comma between elements, and unescaped quotes inside a string value.
   - A repaired draft must pass all host checks unchanged. Mark it in the trace (`json_repaired: true`) and the audit.
4. **Diagnostics without patient content.** On a parse error, record only:
   - the error type and position;
   - the character class at that position (ASCII quote / CJK / digit / other);
   - the total length.

   Never record the text itself. The existing test asserting that the trace contains no drug names must still pass.

## Not in scope

- Prompt wording changes beyond what is needed for the schema.
- KB, ledger or material selection.
- `json_object` mode.

## Tests

- Unit tests:
  - list unwrapping;
  - schema built from the shared shape;
  - fallback on a 4xx;
  - repaired drafts still go through the gate;
  - diagnostics contain no content.
- Run from `backend/` with `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_l7json_test`:
  - `-p 'test_patient_record*.py'`;
  - then the FULL suite `-p 'test_*.py'`, comparing failures against origin/main. Missing local fixtures (FileNotFoundError on evidence/*.json) are pre-existing.

No `.env`, no real model calls (I will run the real A/B myself), no commit. Write the report to `tasks/patient-record-platform/prompts/l7-json-constrained.report.md`; final reply in Chinese, short.
