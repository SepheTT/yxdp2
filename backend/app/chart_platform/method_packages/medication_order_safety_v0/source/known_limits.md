# Known Limits

- Internal pilot screening only.
- Does not claim full medication-review coverage or full PPI five-dimensional review.
- Empty `source_refs` cannot support non-`insufficient_info` findings.
- `pilot_evidence_seed` entries are prompt/evidence boundaries only, not executable clinical rules.
- Deterministic dose/rule engine is deferred.
- `source/parser_preset.json` is included for portable package compliance; this clinical-case runtime does not consume it in v0.
