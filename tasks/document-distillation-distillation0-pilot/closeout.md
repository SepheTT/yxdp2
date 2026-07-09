# distillation-0 Closeout

## Scope

This run used clean source text excerpts. It did not test PDF/OCR ingestion,
write DB rows, publish rules, bind skills, or patch source documents.

## Source Families

```json
{
  "drug_label": 1,
  "guideline": 1,
  "policy": 1
}
```

PPI sample count: `0`

## Distillation Status

- distillation_status: measured_pilot
- distillation_pipeline_run: true
- raw_model_outputs_captured: true
- model_or_agent_used: codex_build_agent
- clinical_approval_complete: false
- pdf_ingestion_proven: false
- runtime_integration_complete: false

## Quality Decision

- result: go_qualified
- accepted_rate: 0.778
- unsupported_claim_rate: 0.111
- wrong_evidence_accepted_count: 0
- support_only_hard_finding_violation_count: 0
- excerpt_representativeness: adequate

## Side Effects

db_writes=false
source_json_modified=false
rule_assets_written=0
rule_collections_written=0
skill_bindings_written=0

## Next Recommended Phase

Proceed to v3b-1 only if review agrees these accepted draft items are worth
staging or projecting. Run ingestion-0 before claiming raw PDF/table document
processing quality.
