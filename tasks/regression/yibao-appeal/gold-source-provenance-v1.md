# Yibao Appeal Gold Source Provenance v1

Status: PR4-0 source reconstruction, documentation only.

Scope: insurance appeal regression gold sources for `insurance_appeal.v2`. This file defines where each golden assertion comes from, what is already covered by deterministic tests, and what must remain a controlled live replay or future synthetic fixture task.

PHI boundary:
- Case aliases are `case-yibao-01` through `case-yibao-07` only.
- The product owner keeps the alias-to-real-sample mapping outside the repository.
- This file contains no real person identifiers, no real sample file names, no real sample paths, no source document body, and no alias mapping.
- `secure-live-only` means the assertion can be checked only in a controlled environment; this file records what to validate, not how to locate the real sample.

Execution layers:
- `fixture-only`: PR4-2 may run a deterministic fixture without live data or external calls.
- `secure-live`: a controlled replay may validate the same product assertion against the product-owner mapping; reports must remain de-identified.
- `external-smoke`: later smoke may prove facade callability only. It is not the source of business truth for these assertions.

## Script Contracts Read

The source table below is grounded in these deterministic contracts:

- `backend/app/data/skill_templates/yibao_appeal/scripts/reconcile.py`
  - Materializes count checks, absence proof, same-type overlap, same-incision discount, charge summaries, and rule applicability checks.
  - Preserves `policy_basis_status` for count checks and distinguishes `basis_found` from `basis_missing`.
  - Uses per-item matching for `involved_items`; a combined display name must not become the only lookup criterion.
  - Routes drug-rule applicability through the generic `drug_rule` evidence path and requires the notice violation type to match an applicable rule before basis is considered bound.
- `backend/app/data/skill_templates/yibao_appeal/scripts/patient_db.py`
  - Computes signed charge summaries with positive amount, negative amount, net amount, and `reversal_status`.
- `backend/app/data/skill_templates/yibao_appeal/scripts/validate_result.py`
  - Rejects non-evidence-backed support states and requires drug-age/pediatric claims to bind policy or label evidence.
- `backend/app/data/skill_templates/yibao_appeal/scripts/assemble_external_result.py`
  - Normalizes `support_status`, `policy_basis`, `next_action`, `required_materials`, `risk_note`, and `suggested_argument`.
  - Treats count support as strong only when a local policy-limit basis is found.
  - Softens fully reversed charge summaries into a non-final but useful appeal signal.
- `backend/app/data/skill_templates/yibao_appeal/scripts/assemble_comprehensive_report.py`
  - Refuses invalid validation, writes the external artifact, and must tolerate non-dict `policy_basis` shapes.
- `backend/app/data/skill_templates/yibao_appeal/scripts/assemble_self_audit_report.py`
  - Refuses invalid validation and renders evidence-bound self-audit findings.

## Case Source Table

| case_alias | exposed issue type | source_status | applicable execution layer | concrete source | why assert it |
| --- | --- | --- | --- | --- | --- |
| case-yibao-01 | Multi-item dispute must stay split; a combined display string must not create a false `not_found` proof. | needs-new-fixture | fixture-only, secure-live | Partial parser coverage exists in `backend/tests/skill_templates/yibao_audit/test_notice_points.py::test_same_type_repeated_items_are_kept_as_involved_items`. The full golden fixture still needs to connect parser output, reconciliation lookup, and final support status. | A prior regression risk is that multiple disputed items can be joined into one display string and looked up as one nonexistent item, producing a fake absence proof. The golden assertion must pin per-item lookup and forbid support derived only from the joined string. |
| case-yibao-02 | Fully reversed or offset charge lines must be interpreted by net amount, not by positive charge existence alone. | existing-test-harvest | fixture-only, secure-live | `backend/tests/skill_templates/yibao_audit/test_patient_db.py::test_fee_amount_summary_includes_negative_reversals`; `backend/tests/skill_templates/yibao_audit/test_reconcile.py::test_same_type_overlap_materializes_charge_summary`; `backend/tests/skill_templates/yibao_audit/test_reconcile.py::test_child_surcharge_alias_materializes_charge_summary`; `backend/tests/skill_templates/yibao_audit/test_external_result_artifact.py::test_fully_reversed_charge_summary_softens_risk_for_appeal`. | A positive fee row alone can falsely imply payment. The regression guard must require signed amount summary, `reversal_status=fully_reversed`, and net amount zero to appear in reasoning when the final settlement cancels the charge. |
| case-yibao-03 | Count fact may be true while upper-limit policy basis is missing; the result must not overclaim policy violation. | existing-test-harvest | fixture-only, secure-live | `backend/tests/skill_templates/yibao_audit/test_reconcile.py::test_count_check_preserves_missing_policy_basis`; `backend/tests/skill_templates/yibao_audit/test_reconcile.py::test_count_policy_basis_ignores_non_frequency_candidate_rule`; `backend/tests/skill_templates/yibao_audit/test_external_result_artifact.py::test_count_without_policy_basis_does_not_promote_to_strong_support`; `backend/tests/skill_templates/yibao_audit/test_external_result_artifact.py::test_charge_summary_discrepancy_does_not_hide_count_support_check`. | The system must separate a recomputed count fact from the policy rule that makes the count actionable. This prevents a true count from being promoted to strong support when the local rule basis is absent. |
| case-yibao-04 | Pediatric or child-contraindication claim must bind label or policy evidence before it can become a supportable appeal conclusion. | existing-test-harvest | fixture-only, secure-live | `backend/tests/skill_templates/yibao_audit/test_reconcile.py::test_drug_child_forbidden_without_rule_needs_materials_not_discrepancy`; `backend/tests/skill_templates/yibao_audit/test_validate_result.py::test_drug_age_strong_support_requires_policy_or_label_basis`; `backend/tests/skill_templates/yibao_audit/test_phase2_validate.py::test_drug_child_risk_requires_policy_or_label_evidence`; `backend/tests/skill_templates/yibao_audit/test_external_result_artifact.py::test_missing_drug_policy_rule_does_not_promote_to_support`. | This prevents a notice phrase alone from becoming a confirmed pediatric contraindication. The product assertion only checks evidence gating; whether the clinical/policy claim is actually valid remains pending clinical signoff. |
| case-yibao-05 | Non-`insufficient_info` appeal items need a concrete `suggested_argument`; simulated training text must stay separate from formal argument. | existing-test-harvest | fixture-only, secure-live, external-smoke | `backend/tests/skill_templates/yibao_audit/test_external_result_artifact.py::test_partial_support_backfills_missing_suggested_argument`; `backend/tests/skill_templates/yibao_audit/test_external_result_artifact.py::test_simulated_argument_is_isolated_from_suggested_argument`; `backend/tests/skill_templates/yibao_audit/test_external_result_artifact.py::test_risk_for_appeal_uses_derived_next_action_and_reconciliation_evidence`; `backend/tests/skill_templates/yibao_audit/test_comprehensive_report.py::test_insufficient_info_without_evidence_adds_simulated_training_argument`; `backend/tests/unit/test_external_insurance_appeal_smoke_prE.py` covers facade packaging only, not business truth. | A regression here either leaves physicians with an empty/vague formal argument or incorrectly turns training-only text into a real appeal argument. The assertion pins separation of formal argument, simulated argument, next action, and required materials. |
| case-yibao-06 | Odd `policy_basis` or model-field shapes must not crash report finalization or external artifact creation. | existing-test-harvest | fixture-only, secure-live | `backend/tests/skill_templates/yibao_audit/test_comprehensive_report.py::test_string_policy_basis_does_not_crash_report`; `backend/tests/skill_templates/yibao_audit/test_external_result_artifact.py::test_external_result_normalizes_model_field_drift`; `backend/tests/skill_templates/yibao_audit/test_external_result_artifact.py::test_empty_business_result_refuses_success_artifact`. | The finalization path is the external contract. It must tolerate known field drift safely, normalize shape where possible, and refuse empty business output instead of silently landing a malformed result. |
| case-yibao-07 | Drug indication restriction must bind an applicable `drug_rule`/indication basis before it can become a supportable conclusion; missing basis stays `insufficient_info` with material requests. | existing-test-harvest | fixture-only, secure-live | `backend/tests/skill_templates/yibao_audit/test_notice_points.py::test_drug_indication_notice_is_parsed_and_mapped`; `backend/tests/skill_templates/yibao_audit/test_external_result_artifact.py::test_missing_drug_policy_rule_does_not_promote_to_support`; `backend/tests/skill_templates/yibao_audit/test_reconcile.py::test_drug_child_forbidden_with_rule_materializes_rule_evidence`; `backend/tests/skill_templates/yibao_audit/test_reconcile.py::test_drug_child_forbidden_without_rule_needs_materials_not_discrepancy`. | Real review surfaced drug-indication disputes as a missing regression category. The existing code already parses indication notices and uses the generic drug-rule evidence path; this assertion pins the product boundary that notice wording or diagnosis text alone must not become support without policy basis. Clinical validity of the indication remains pending signoff. |

## Source Status Notes

- `existing-test-harvest` means PR4-2 may harvest the named deterministic tests or equivalent fixtures without inventing expected behavior.
- `needs-new-fixture` means this PR records the required deterministic input shape, but no fixture code is created here.
- `secure-live-only` is not used as the only source for these seven product-layer assertions. Secure-live remains an optional replay layer for product-owner-controlled samples and the main route for clinical signoff.

## Fixture Work Reserved For PR4-2

- `case-yibao-01` needs a synthetic fixture where:
  - the notice-like input carries at least two involved items;
  - deterministic parsing keeps them as separate `involved_items`;
  - reconciliation proves lookup uses per-item criteria rather than a joined display string;
  - the result is not promoted by a false joined-string absence proof.
- `case-yibao-07` needs a synthetic fixture where:
  - the notice-like input carries a drug indication restriction;
  - deterministic parsing maps it to `alleged_violation_type=药品限适应症`, `policy_limit`, and the drug item;
  - reconciliation proves missing applicable drug-rule basis remains `needs_review`/`basis_missing`;
  - external result assembly keeps the case `insufficient_info` and requests indication policy or label materials instead of promoting support.

No PR4-2 runner, fixture code, backend code, frontend code, script code, LLM call, or external API call is part of this PR.
