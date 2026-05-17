# Chart-QC Segment Diagnostic Hardening Validation

Date: 2026-05-16

## Scope

This is a `max_parallel=2` hardening validation. It does not enable or test `max_parallel=3/4`.

Goal: remove the remaining unrecovered `extract_segment_facts` JSON diagnostic that was still present in the current full-flow validation pack.

## Code Change Under Validation

The runtime change is intentionally narrow:

1. Chart-QC segment extraction uses smaller segments: `2500` chars instead of the default `3500`.
2. Segment JSON retry uses a shorter repair prompt with an explicit field template instead of appending repair text to the full original prompt.
3. Direct segment LLM prompts use compacted segment text, stripping noisy markup before sending the segment to the model.

Default non-chart-QC segment size remains `3500`.

## Validation Case

- Case id: `04a613e9-31ad-4531-b481-e248883ed75b`
- Skill id: `6be6d766-3256-4128-9749-39808aaddf08`
- Skill version id: `7ff2b03e-430f-4977-b6a4-20e56aafb7ae`
- Effective `reasoning_schema.max_parallel`: `2`
- Model: `MiniMax-M2.7`

## Attempt 1

- Run id: `78b1edb9-aa32-4b9b-a578-289834f6e0ca`
- Status: `success`
- Duration: `632215 ms`
- Segment diagnostics: `1`

Interpretation: smaller Chart-QC segments plus the shorter retry prompt were not sufficient on their own. The run still had one empty-response segment diagnostic. This attempt is kept here to avoid overstating the fix.

## Attempt 2

This attempt ran after restarting the worker with the compacted segment prompt change loaded.

- Run id: `5ac30231-3cc0-40ba-9775-208b780ad2c4`
- Status: `success`
- Final outcome: `normal`
- Duration: `559915 ms` (~9m20s)
- Persisted events: `208`
- Max event gap: `155.919s`
- P95 event gap: `14.038s`
- `runtime_diagnostics`: `0`
- Segment diagnostics: `0`
- Trace `llm_events`: `51`
- Trace warnings: `3`
- `analysis_result.degraded`: `false`
- `manual_review_recommended`: `false`
- `analysis_result.findings`: `17`
- `analysis_result.report.findings`: `53`

API detail check:

- `GET /api/v1/skill-runs/5ac30231-3cc0-40ba-9775-208b780ad2c4`
- `success=true`
- `status=success`
- `analysis_result` present
- events present

LLM audit breakdown:

| task | calls | avg elapsed | max elapsed | error rows |
| --- | ---: | ---: | ---: | ---: |
| `extract_segment_facts` | 10 | 28270 ms | 62115 ms | 0 |
| `run_reasoning_units` | 41 | 17356 ms | 55965 ms | 0 |

Semantic retry row:

| task | segment | retry_attempt | retry_reason | retry_index | status_code | provider error |
| --- | --- | --- | --- | ---: | ---: | --- |
| `extract_segment_facts` | `7` | `1` | `json_parse_failure` | 0 | 200 | none |

Interpretation: one semantic retry still triggered, but it recovered and did not leave a runtime diagnostic.

## Verdict

Status: `pass`.

The same full-flow case completed with zero runtime diagnostics and zero segment diagnostics after:

- smaller Chart-QC segment size,
- shorter JSON repair retry prompt,
- compacted segment prompt text.

Decision:

- Keep `max_parallel=2`.
- Do not enable `max_parallel=3`.
- Do not enable `max_parallel=4`.

Recommended follow-up:

1. Run one more full-flow validation on a different real Chart-QC case before claiming this generalizes.
2. Keep watching semantic retry rate in `llm_call_audit`; a recovered retry is acceptable, but repeated unrecovered segment retries should reopen this path.
