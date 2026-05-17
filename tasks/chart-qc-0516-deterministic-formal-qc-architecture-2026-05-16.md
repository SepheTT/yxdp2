# Chart-QC 0516 Deterministic Formal-QC Architecture

## Decision

PR2 uses the existing `run_reasoning_units` deterministic-hint short-circuit as the deterministic execution point.

The rejected alternatives are:

- A new graph node before LLM reasoning: too much workflow surface for PR2 and would require new merge semantics.
- A prescription-review-style engine adapted for Chart-QC: useful later, but not needed for the current field-hint-backed formal subset.

## Execution Contract

`病历质控0516` marks formal checkpoints with `deterministic_formal_qc.enabled = true`.

At runtime, `run_reasoning_units` may resolve a marked checkpoint without an LLM call only when all of the following hold:

- the reasoning schema deterministic-hint policy is enabled;
- the checkpoint has `deterministic_formal_qc.enabled = true` or matches the legacy `source = shandong_checklist` compatibility path;
- the selected document sections provide a matching `field_hints[*].item_id`;
- the hint confidence meets the configured fail/pass threshold;
- the hint carries evidence text that can be bound to the finding.

If any condition is missing, the checkpoint stays in the LLM batch. This is intentionally fail-closed: deterministic execution is an optimization over explicit structured hints, not a clinical inference engine.

## Merge Semantics

Deterministic checkpoint results are normalized to the same checkpoint outcome shape as LLM results. Findings emitted from deterministic hints use the existing platform finding builder, including the same evidence binding path and guardrail expectations.

Resolved checkpoints are removed from the LLM batch; unresolved checkpoints keep the existing LLM behavior. A single unit can therefore produce a mixed result set:

- deterministic findings/outcomes for high-confidence formal hints;
- LLM findings/outcomes for semantic or unresolved checkpoints.

The final aggregation path remains unchanged.

## Scope

PR2 marks the `shandong_checklist` formal subset in the package. It does not:

- introduce max_parallel 3 or 4;
- replace semantic medical judgment units;
- create a new external API exposure;
- modify `病历质控0514`;
- claim full deterministic coverage for every chart-QC rule.

## Acceptance

- `source/reasoning_schema.json`, `compiled/runtime_bundle.json`, and `compiled/authoring_bundle.json` carry identical formal-QC marker coverage.
- `max_parallel` remains 2.
- Runtime tests prove that an explicitly marked non-legacy checkpoint can short-circuit the LLM only when a matching high-confidence field hint exists.
- Package tests prove that the formal subset is present and still validates as a portable package.
