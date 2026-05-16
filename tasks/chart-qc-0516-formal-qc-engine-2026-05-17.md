# Chart-QC 0516 Formal-QC Engine

## Scope

This PR turns the explicit `deterministic_formal_qc` marker in the Chart-QC 0516 package into a runtime decision path.

The implementation is platform-level but opt-in:

- Chart-QC 0516 benefits because its package marks formal-QC checkpoints with `deterministic_formal_qc.enabled=true` and `engine=document_field_hints_v1`.
- Chart-QC 0514 and other skills do not change unless their checkpoints add the same explicit marker.
- Unmarked checkpoints still fall back to the existing LLM reasoning path.

## Runtime Behavior

The formal-QC engine consumes document field hints and only compiles evidence-backed form defects into deterministic outcomes.

Deterministic `issue` outcomes are allowed when all of these are true:

- the checkpoint has an explicit `deterministic_formal_qc` marker;
- the marker uses `document_field_hints_v1`;
- the matched field hint has a formal defect reason such as `empty_value` or `placeholder_value`;
- the hint confidence is at least `medium`;
- the hint carries a case evidence quote.

The engine does not infer clinical meaning. Generic `value_present` hints are not promoted to deterministic pass, and unresolved cases continue to the LLM.

## Safety Notes

- Evidence remains fail-closed: no deterministic issue is emitted without a case quote.
- `max_parallel` is unchanged.
- The source for explicit formal-QC outcomes is `deterministic_formal_qc`, distinct from the legacy `deterministic_hint` source.
- This PR does not publish or mutate any skill version. It changes runtime interpretation of already-published explicit markers.

## Validation

Targeted tests cover:

- explicit formal marker plus `empty_value` field hint compiles to deterministic issue without LLM;
- unmarked checkpoints still call the LLM;
- low-confidence generic `value_present` does not become an unsafe deterministic pass;
- legacy `shandong_checklist` deterministic-hint behavior remains available.
