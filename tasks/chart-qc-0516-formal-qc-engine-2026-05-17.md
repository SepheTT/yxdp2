# Chart-QC 0516 Formal-QC Engine

## Scope

This PR turns the explicit `deterministic_formal_qc` marker in the Chart-QC 0516 package into a runtime decision path, then extracts the marked formal-QC checkpoints into package-level `formal_rules`.

The implementation is platform-level but opt-in:

- Chart-QC 0516 benefits because its package marks formal-QC checkpoints with `deterministic_formal_qc.enabled=true` and `engine=document_field_hints_v1`.
- Chart-QC 0514 and other skills do not change unless their checkpoints add the same explicit marker.
- Unmarked checkpoints still fall back to the existing LLM reasoning path.

## Runtime Behavior

The formal-QC engine consumes document field hints and only compiles evidence-backed form defects into deterministic outcomes.

The package now stores the full formal rules in:

- `source/formal_rules.json`
- `compiled/formal_rules.json`

The 67 formal checkpoints in `source/reasoning_schema.json`, `compiled/runtime_bundle.json`, and `compiled/authoring_bundle.json` are lightweight stubs with `formal_rule_id`. Runtime expands a stub back to the full rule only when deterministic execution cannot resolve it and LLM fallback is needed.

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
- This PR does not mutate local DB skill versions. It changes runtime interpretation of explicit markers and updates the package source so the next materialization publishes the thinner formal-rules shape.

## Validation

Targeted tests cover:

- explicit formal marker plus `empty_value` field hint compiles to deterministic issue without LLM;
- unmarked checkpoints still call the LLM;
- low-confidence generic `value_present` does not become an unsafe deterministic pass;
- lightweight `formal_rule_id` stubs expand from `formal_rules` for unresolved LLM fallback;
- legacy `shandong_checklist` deterministic-hint behavior remains available.
