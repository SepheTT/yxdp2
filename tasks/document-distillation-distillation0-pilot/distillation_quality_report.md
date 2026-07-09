# distillation-0 Quality Report

schema_version: document_distillation_quality_report/v1
status: go_qualified

## Inputs

- source_count: 3
- source_doc_types: drug_label, guideline, policy
- input_mode: clean_text_excerpt
- excerpt_representativeness: adequate
- model_or_agent_used: codex_build_agent
- prompt_version: distillation0_prompt_v1
- raw_output_captured: true

## Counts

- parsed_item_count: 9
- accepted_count: 7
- revise_count: 1
- reject_count: 1
- unsupported_claim_count: 1
- missing_source_ref_count: 0
- validator_candidate_count: 0
- structured_rag_candidate_count: 0
- checklist_candidate_count: 0
- gap_required_facts_count: 7

## Rates And Gates

- accepted_rate: 0.778
- unsupported_claim_rate: 0.111
- missing_source_ref_rate_for_accepted_non_archival: 0.000
- wrong_evidence_accepted_count: 0
- support_only_hard_finding_violation_count: 0
- document_types_with_repeatable_structure: 3
- thresholds_declared_before_measurement: true
- go_qualified: true

## Failure Modes

- One policy claim was overgeneralized from permissive language and rejected.
- One contrast-procedure item needs tighter condition decomposition before persistence.
