# ECL Retirement Matrix

This is a decision checkpoint, not a retirement plan.

Current conclusion: ECL cannot be removed globally.

Evidence Token and required-check coverage reduce specific risks, but they do
not replace every ECL responsibility. ECL can only be retired per risk class
after a harness-native replacement exists and is demonstrated on the relevant
skill family.

## Machine-Readable Matrix

<!-- ecl-retirement-matrix-json -->
```json
{
  "schema_version": "ecl_retirement_matrix_v1",
  "global_decision": "keep_ecl_available",
  "rows": [
    {
      "risk_id": "forged_quote_or_ref",
      "risk": "Agent handwrites or alters quote/ref/source fields in final evidence.",
      "harness_native_coverage": "covered_for_tokenized_search_skill_kb_path",
      "current_mechanism": "Evidence Token finalizer expands platform-minted tokens and rejects token plus handwritten source fields.",
      "remaining_gap": "Non-token evidence sources and non-result.json evidence keys are not covered by this contract.",
      "decision": "retire_ecl_quote_ref_checks_only_for_tokenized_result_json_path"
    },
    {
      "risk_id": "unknown_or_invalid_token",
      "risk": "Agent cites a token that was not minted in this run.",
      "harness_native_coverage": "covered_for_tokenized_search_skill_kb_path",
      "current_mechanism": "Evidence Token contract fails closed for unknown tokens.",
      "remaining_gap": "Only applies when the evidence-token contract is active.",
      "decision": "no_ecl_needed_for_this_structural_case"
    },
    {
      "risk_id": "required_work_not_done",
      "risk": "Agent skips mandatory operational work, such as PPI normalization or DDI query.",
      "harness_native_coverage": "partial_observe_only",
      "current_mechanism": "required_checks_v1 records missing command invocation coverage.",
      "remaining_gap": "Coverage is observe-only and does not block, mutate findings, or prove clinical correctness.",
      "decision": "keep_as_observation_not_ecl_replacement"
    },
    {
      "risk_id": "finding_without_evidence",
      "risk": "A non-insufficient finding has no evidence at all.",
      "harness_native_coverage": "not_covered",
      "current_mechanism": "ECL G1 downgrades or blocks depending on status and whether bad source-backed evidence was attempted.",
      "remaining_gap": "Evidence Token does not require every status-bearing finding to include evidence.",
      "decision": "keep_ecl_or_add_output_contract_validator_before_retirement"
    },
    {
      "risk_id": "evidence_semantically_not_supporting_conclusion",
      "risk": "The quote is real, but it does not actually support the finding.",
      "harness_native_coverage": "not_covered",
      "current_mechanism": "ECL verifier re-reads source-backed evidence and can strip/degrade related-only evidence.",
      "remaining_gap": "Evidence Token proves source provenance, not semantic support.",
      "decision": "keep_ecl_verifier_or_build_non_ecl_semantic_replacement"
    },
    {
      "risk_id": "negative_or_absence_inference",
      "risk": "Findings such as no interaction or no indication depend on missing/negative evidence.",
      "harness_native_coverage": "not_covered",
      "current_mechanism": "ECL currently exposes over-blocking pressure; no harness-native negative provenance exists.",
      "remaining_gap": "Need structured negative search/provenance strategy before removal.",
      "decision": "keep_ecl_or_handle_in_future_negative_provenance_pack"
    },
    {
      "risk_id": "case_facts_as_evidence",
      "risk": "Agent wants to cite case facts or uploaded patient context as evidence.",
      "harness_native_coverage": "not_covered",
      "current_mechanism": "Case context is readable only as context, not as platform-authored evidence.",
      "remaining_gap": "Need Case Evidence Token or equivalent before treating case facts as evidence.",
      "decision": "keep_out_of_evidence_contract_for_now"
    },
    {
      "risk_id": "chart_qc_checklist_coverage",
      "risk": "Chart-QC needs checklist/map coverage rather than PPI command coverage.",
      "harness_native_coverage": "separate_family",
      "current_mechanism": "Chart-QC clinical_method_bundle has section_schema/facts_contract/report_template path.",
      "remaining_gap": "Do not reuse PPI required_checks_v1 as generic Chart-QC checklist standard.",
      "decision": "evaluate_in_chart_qc_family_not_ecl_retirement"
    }
  ]
}
```

## Readable Decision

Retire only the parts that are structurally replaced:

- On a `search_skill_kb + Evidence Token` path, ECL's quote/ref forgery checks
  are redundant for the tokenized `/output/result.json` evidence items.
- Required-check coverage can explain missing operational work, but it is
  observe-only and must not be treated as a blocker or semantic judge.
- ECL or an equivalent verifier remains necessary for semantic support,
  finding-without-evidence, negative/absence inference, and non-token evidence
  sources.

## Minimum Gates Before Any Real Retirement

1. The target skill family uses tokenized evidence for every final source-backed
   evidence item.
2. Legacy handwritten evidence is either rejected by output-contract validation
   or absent from the family.
3. Required work coverage is family-appropriate and has been evaluated on
   synthetic fixtures.
4. Semantic support risk has a replacement, or product explicitly accepts the
   remaining risk.
5. A closeout report names which ECL gates are retired and which remain.

Until those are true, ECL stays available and opt-in rather than removed.
