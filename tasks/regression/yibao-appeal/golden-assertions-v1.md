# Yibao Appeal Golden Assertions v1

Status: PR4-1 golden assertion matrix, documentation only.

Skill: `insurance_appeal.v2`

This matrix defines the de-identified assertions that PR4-2 may load. It deliberately separates product-deterministic gates from clinical signoff questions.

PHI boundary:
- Only aliases `case-yibao-01` through `case-yibao-07` are used.
- No real sample identifiers, person identifiers, true sample file names, true sample paths, source document body, or alias mapping are present.
- The product owner keeps the alias-to-real-sample mapping outside the repository.

Layer semantics:
- `layer=product`, `status=active`: deterministic product assertion. PR4-2 runner may use it as a gate.
- `layer=clinical`, `status=pending_clinical_signoff`: asks what clinical or policy owner must decide. It does not provide pass/fail and must not block land.

Execution layers:
- `fixture-only`: deterministic synthetic or harvested fixture.
- `secure-live`: controlled replay using product-owner-managed mapping. Reports remain de-identified.
- `external-smoke`: facade callability only; it does not replace product assertions.

## Product Assertions

| assertion_id | case_alias | problem_type | input_type | expected_support_status | required_reasoning | forbidden_reasoning | required_evidence | source_status | execution_layers | rationale |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| YA-P-001 | case-yibao-01 | multi_item_split | structured_sqlite | insufficient_info_or_manual_review | Reasoning must state that disputed items were evaluated separately and that no support was derived from a joined display string. | Any claim that a joined item name was not found and therefore proves the whole dispute. | Per-item lookup criteria; absence proof only if each involved item is individually checked. | needs-new-fixture | fixture-only, secure-live | Prevents a false `not_found` caused by concatenating multiple disputed items into one lookup string. |
| YA-P-002 | case-yibao-02 | net_reversal | structured_sqlite | partial_support | Reasoning must mention signed charge summary, full offset, and net amount zero. | Treating positive charge rows alone as proof of actual payment. | Charge summary with positive amount, negative amount, net amount, and `fully_reversed` status. | existing-test-harvest | fixture-only, secure-live | Protects against regressions that ignore reversal lines and overstate the actual payment. |
| YA-P-003 | case-yibao-03 | count_limit_basis_missing | structured_sqlite | insufficient_info | Reasoning must state that the count fact is present while the upper-limit policy basis is missing. | Promoting the count fact alone to `strong_support` or confirmed violation. | Count check with claimed count, actual count, policy limit count, and `policy_basis_status=basis_missing`. | existing-test-harvest | fixture-only, secure-live | Keeps factual recomputation separate from policy enforceability. |
| YA-P-004 | case-yibao-04 | pediatric_policy_basis_missing | audit_result_fixture | insufficient_info | Reasoning must state that label or policy evidence is missing and that the claim needs materials or review. | Directly confirming a pediatric contraindication from notice text alone. | Drug label, policy rule, or rule-applicability evidence is required for non-`insufficient_info` support. | existing-test-harvest | fixture-only, secure-live | Prevents a notice phrase from becoming a policy conclusion without authoritative evidence. |
| YA-P-005 | case-yibao-05 | suggested_argument_quality | external_result_fixture | strong_support_or_partial_support | Non-`insufficient_info` item must include a concrete formal argument tied to the supporting evidence or reconciliation fact. | Empty, generic, or simulated-only formal `suggested_argument` for a supported item. | Evidence ids or reconciliation evidence that justify the formal argument; simulated text must remain separate. | existing-test-harvest | fixture-only, secure-live, external-smoke | Ensures the external result is actionable and does not confuse training text with formal appeal text. |
| YA-P-006 | case-yibao-06 | schema_finalize_resilience | external_result_fixture | finalize_success_or_safe_refusal | Reasoning or result metadata must show safe normalization or safe refusal; finalization must not crash on known field-shape drift. | Unhandled exception, malformed success artifact, or empty business result marked as success. | External artifact schema version, normalized `policy_basis` shape or safe display, and explicit refusal for empty business output. | existing-test-harvest | fixture-only, secure-live | Protects the external contract from field drift and finalize-time crashes. |
| YA-P-007 | case-yibao-07 | drug_indication_policy_basis_missing | structured_sqlite | insufficient_info | Reasoning must state that drug indication policy basis is required before support and that missing applicable `drug_rule`/indication basis keeps the result `insufficient_info`. | Confirming a drug indication violation from notice text alone, or treating diagnosis text alone as reimbursement indication signoff. | Applicable `drug_rule` basis or indication policy evidence is required for non-`insufficient_info` support; diagnosis evidence is clinical signoff input, not product proof. | existing-test-harvest | fixture-only, secure-live | Adds the high-frequency drug-indication dispute shape while preserving the drug evidence gate. |

## Clinical Signoff Questions

These assertions are intentionally non-blocking. PR4-2 must not use them to decide pass/fail.

| assertion_id | case_alias | problem_type | input_type | expected_support_status | clinical question | required_materials | source_status | execution_layers | rationale |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| YA-C-001 | case-yibao-01 | multi_item_split | structured_sqlite | pending_clinical_signoff | After each item is split correctly, does the clinical/policy owner agree that the remaining item-level facts support an appeal? | Product-owner mapped sample, item-level fee proof, and applicable local policy excerpts if any. | needs-new-fixture | secure-live | Product gate proves splitting; clinical owner decides whether the split result is substantively persuasive. |
| YA-C-002 | case-yibao-02 | net_reversal | structured_sqlite | pending_clinical_signoff | Does a final net amount of zero legally neutralize the disputed deduction for this scenario? | Signed charge summary, settlement interpretation, and local appeal policy guidance. | existing-test-harvest | secure-live | Product gate proves net-zero; clinical/policy owner decides whether net-zero is sufficient for appeal. |
| YA-C-003 | case-yibao-03 | count_limit_basis_missing | structured_sqlite | pending_clinical_signoff | What authoritative policy establishes the claimed upper limit, if any, and is it applicable to this encounter? | Local policy rule, policy effective period, and item applicability explanation. | existing-test-harvest | secure-live | Product gate prevents overclaiming; clinical/policy owner supplies or rejects the missing basis. |
| YA-C-004 | case-yibao-04 | pediatric_policy_basis_missing | audit_result_fixture | pending_clinical_signoff | Which label or policy text governs the pediatric restriction, and does it apply to this patient/item context? | Drug label or policy rule, age/applicability explanation, and exception handling if any. | existing-test-harvest | secure-live | Product gate requires evidence; clinical/policy owner decides whether the evidence truly establishes the restriction. |
| YA-C-005 | case-yibao-05 | suggested_argument_quality | external_result_fixture | pending_clinical_signoff | Is the generated formal argument clinically and administratively acceptable for submission? | De-identified formal argument, supporting evidence list, and required materials checklist. | existing-test-harvest | secure-live | Product gate checks non-empty, evidence-linked structure; clinical/policy owner signs off on persuasiveness. |
| YA-C-006 | case-yibao-06 | schema_finalize_resilience | external_result_fixture | pending_clinical_signoff | If finalization normalizes an unusual field shape, does the displayed policy wording remain faithful enough for human review? | De-identified final artifact, normalized policy field display, and validation/refusal note. | existing-test-harvest | secure-live | Product gate checks robustness; clinical/policy owner confirms no material meaning was lost. |
| YA-C-007 | case-yibao-07 | drug_indication_policy_basis_missing | structured_sqlite | pending_clinical_signoff | Does the patient's actual diagnosis satisfy the drug reimbursement indication, and does any exception apply? | Product-owner mapped sample, drug indication policy basis, diagnosis evidence, and clinical applicability explanation. | existing-test-harvest | secure-live | Product gate checks evidence binding; clinical/policy owner decides whether the indication restriction is substantively met. |

## Runner Notes For PR4-2

- Load `golden-assertions-v1.json`.
- Enforce only assertions with `layer=product` and `status=active`.
- Treat `layer=clinical` as report-only metadata. It must not fail the PR4-2 runner.
- For `source_status=existing-test-harvest`, runner implementation should derive fixtures from the named test behavior or an equivalent deterministic fixture.
- For `source_status=needs-new-fixture`, runner implementation must create a synthetic deterministic fixture before enabling the assertion.
- Do not scan uncontrolled live-data folders by default.
- Do not emit true sample locations, true sample identifiers, person identifiers, or source document body in runner output.
