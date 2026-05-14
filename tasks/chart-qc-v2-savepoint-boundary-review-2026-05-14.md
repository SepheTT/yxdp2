# Chart QC V2 Savepoint Boundary Review

Date: 2026-05-14
Scope: Investigation S5 from `tasks/chart-qc-v2-stabilization-plan-2026-05-14.md`.
Status: read-only investigation; no transaction-model rewrite in this PR.

## Verdict

V2 savepoints are currently held across external parsing and LLM calls.

The savepoint is opened once around the whole V2 pipeline, not around only the
DB-writing portions of each step. Any external work performed by registered
pipeline handlers therefore runs while the savepoint remains active.

## Current Call Stack

1. `backend/app/worker.py:471`
   calls `execute_v2_declarative(conn, skill_state, decision=..., ...)` using
   the primary worker DB connection.
2. `backend/app/skills_runtime/v2_driver.py:309`
   opens `SAVEPOINT v2_run_savepoint`.
3. `backend/app/skills_runtime/v2_driver.py:311`
   calls `run_compiled_pipeline(...)` while that savepoint is active.
4. `backend/app/skills_runtime/pipeline_runner.py:232`
   invokes each registered step handler synchronously.
5. External calls under that active savepoint include:
   - `parse_pdf` via `parse_pdf_routed(...)` at
     `backend/app/graph/nodes/parse_pdf.py:171`.
   - VLM OCR HTTP, when routed, via `httpx.Client(...).post(...)` at
     `backend/app/parsing/vlm_ocr.py:114-115`.
   - segment fact LLM calls via `post_chat_completion(...)` at
     `backend/app/graph/nodes/extract_patient_facts.py:742`.
   - reasoning-unit LLM calls via `post_chat_completion(...)` at
     `backend/app/graph/nodes/run_reasoning_units.py:1966`.

The savepoint is released only after the entire pipeline succeeds
(`backend/app/skills_runtime/v2_driver.py:362-363`) or rolled back/released on
failure paths (`backend/app/skills_runtime/v2_driver.py:319-350`).

## Transaction Boundary

The worker commits before entering the V2 runner after marking the
`case_skill_run` execution path (`backend/app/worker.py:457-460`). After that,
the V2 runner opens one savepoint and all pipeline writes plus external calls
share the same outer transaction until the runner returns.

This means:

- DB writes performed before a slow external call inside the V2 pipeline can
  hold row locks until the whole V2 skill finishes.
- Long VLM OCR or LLM calls do not themselves use the DB connection, but they
  keep the transaction/savepoint open.
- S1-S4 improved observability, cancellation, timeouts, parsing, and audit
  coverage; they did not narrow the savepoint boundary.

## Risk

This is not an immediate correctness blocker for S1-S4, but it is a real
runtime hardening issue:

- Long-running chart-QC work can keep a DB transaction open for minutes.
- If a later step fails, the single savepoint rollback discards all V2 writes
  from earlier successful steps, which is intentional today but makes partial
  progress inspection harder.
- Holding a savepoint across external calls increases sensitivity to provider
  latency, worker cancellation timing, and DB lock wait tails.

## Recommendation

Open a separate V2-runtime hardening PR. Do not fold it into stabilization S1-S4.

Recommended design direction:

- Keep the current fail-closed sibling isolation semantics.
- Move external calls outside long-lived savepoint windows where feasible.
- Use short savepoints around DB-writing substeps, or split step execution into
  `external_work -> DB_persist_under_savepoint`.
- Preserve current blocked/error semantics:
  - failed V2 step rolls back that step's DB writes;
  - blocked V2 run still preserves finalize/audit artifacts needed by the UI.
- Add regression tests for:
  - successful V2 run;
  - failed V2 step after an earlier successful DB-writing step;
  - blocked V2 run preserving finalize/audit artifacts;
  - cancellation while an external call is in flight.

## Non-Goals

- No savepoint refactor in this PR.
- No change to V2 dispatch, S1 progress events, S2 cancellation, S3 parser, or
  S4 audit behavior.
- No cross-skill transaction policy change without a dedicated design note.
