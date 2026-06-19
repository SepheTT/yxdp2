# PPI Prescription Table Review v3 Guideline Rule Plan

Date: 2026-06-20

## Purpose

Upgrade `ppi-prescription-table-review-v1` from structural table screening to a
limited guideline-rule screening skill: structural checks, a small number of
source-backed hard rules, and heuristic `needs_review` flags constrained by the
fields available in the uploaded table.

This is no longer a harness/platform test. It is the first real business-skill
iteration toward PPI prescription review, but it is not a full guideline
adjudication system.

## Inputs

### Pharmacist Review Dimensions

The review framework has five mandatory pharmacist dimensions, but this table
does not support complete assessment for all of them. v3 must report
per-dimension assessability and must not claim that it performed a complete
five-dimension clinical review.

1. Indication assessment
2. Drug choice
3. Duplicate therapy
4. Dosage and administration
5. Drug-drug interaction

### Guideline Source Files

All files are local, de-identified working materials supplied by the user.
Quick extraction check passed for all seven PDFs.

| Source ID | File | Pages | Extracted Text Chars |
| --- | --- | ---: | ---: |
| `ppi_child_consensus_2019` | `儿童质子泵抑制剂合理使用专家共识(2019年版)_王刚.pdf` | 5 | 14438 |
| `antiplatelet_gi_injury_2012` | `抗血小板药物消化道损伤的预防和治疗中国专家共识(2012更新版).pdf` | 7 | 31784 |
| `oral_antithrombotic_gi_injury` | `口服抗栓药物相关消化道损伤防治专家共识.pdf` | 8 | 18719 |
| `laryngopharyngeal_reflux_consensus` | `咽喉反流性疾病诊断与治疗专家共识.pdf` | 24 | 104397 |
| `ppi_clinical_guideline_2020` | `质子泵抑制剂临床应用指导原则(2020年版).pdf` | 9 | 16706 |
| `ppi_prescription_review_rules` | `质子泵抑制剂审方规则专家共识.pdf` | 14 | 45161 |
| `ppi_optimized_use_consensus` | `质子泵抑制剂优化应用专家共识.pdf` | 19 | 117645 |

## Current Data Constraints

The uploaded prescription table has prescription date, prescription number,
gender, age text, department, diagnosis, drug name, specification, quantity,
package, dose, frequency, route, and amount.

It does not include:

- renal function
- liver function
- pregnancy/lactation status
- weight
- treatment duration
- lab values
- chief complaint or procedure context
- medication timing details beyond frequency/route

Rules depending on missing fields must output `insufficient_info` or
`needs_review`, not a hard inappropriate conclusion.

Each prescription output must include a `dimension_assessability` object. Every
dimension must be marked as one of:

- `assessable`: the table contains enough data for configured rules in this
  dimension.
- `partial`: the table supports only limited screening rules in this dimension.
- `not_assessable_from_table`: required clinical data is absent.

The output and closeout must say which dimensions are only partial or not
assessable from the uploaded table. They must not use wording such as
"completed five-dimension review" or "fully guideline-reviewed prescription."

## Target Output Posture

Allowed statuses:

- `screen_clear`: no configured rule raised a concern.
- `needs_review`: a heuristic or missing-data condition needs pharmacist review.
- `suspected_inappropriate`: a source-backed hard rule appears to be violated,
  but pharmacist confirmation is still required.
- `insufficient_info`: required table data is missing for the rule.

Do not output final clinical `reasonable` / `unreasonable` conclusions.

Every rule-triggered finding must include:

- `dimension`
- `rule_id`
- `status`
- `reason`
- `evidence_refs`
- `row_reference`
- `pharmacist_confirmation_required=true`

The top-level output must retain and update the v1 safety fields:

- `clinical_disclaimer`
- `status_legend`
- `dimension_assessability_legend`

`suspected_inappropriate` must be defined as a source-backed rule flag requiring
pharmacist confirmation. It must not be reported as a final inappropriate
prescription count.

## Proposed Bundle Changes

Add:

- `references/evidence_sources.json`
- `references/rules.json`
- optional `references/rule_authoring_notes.md`

Update:

- `scripts/parse_ppi_prescriptions.py`
- `references/output_contract.md`
- `SKILL.md`
- closeout after smoke

Do not commit the original PDFs unless the user explicitly requests it. Commit
derived, compact rule/evidence metadata only.

## Rule Model

`references/evidence_sources.json` should map source IDs to guideline metadata:

```json
{
  "source_id": "ppi_clinical_guideline_2020",
  "title": "质子泵抑制剂临床应用指导原则(2020年版)",
  "file_name": "质子泵抑制剂临床应用指导原则(2020年版).pdf",
  "pages_used": [1, 2, 3],
  "evidence_summary": "Short paraphrased rule-support summary."
}
```

`references/rules.json` should keep executable rule logic compact and explicit:

```json
{
  "rule_id": "ppi_duplicate_therapy",
  "dimension": "duplicate_therapy",
  "status_on_match": "suspected_inappropriate",
  "match": {
    "type": "duplicate_drug_class",
    "drug_classes": ["ppi", "pcab"],
    "minimum_count": 2
  },
  "reason_template": "Prescription contains multiple acid-suppression agents.",
  "evidence_refs": [
    {"source_id": "ppi_prescription_review_rules", "pages": [1, 2]}
  ]
}
```

## Minimal v3 Rule Scope

Start with a small, source-backed rule set. Do not attempt a full PPI expert
system in this iteration.

1. PPI/P-CAB duplicate therapy
2. No obvious PPI indication from diagnosis and co-medication context
3. Antiplatelet/antithrombotic GI-risk context needing PPI prevention review
4. Omeprazole plus clopidogrel interaction concern, if source support is direct
5. Missing dose/frequency/route
6. Route mismatch review, if drug-route/source support is direct
7. Pediatric age group needs pediatric-specific rule review
8. Diagnosis suggests laryngopharyngeal reflux/GERD context, mapped to relevant
   indication source rather than a generic GI keyword only

Any rule without direct support from the supplied sources must be left out or
marked as `needs_review`, not `suspected_inappropriate`.

## Implementation Plan

### Step 1: Evidence Extraction

Extract source-backed rule candidates from the seven PDFs.

Deliverable:

- working extraction notes under `tasks/` or a temporary local file
- no code changes
- no long copyrighted excerpts in committed files; use compact summaries and
  source/page references

Stop if a PDF section is unreadable or citation pages cannot be located.

### Step 2: Rule Table Draft

Create draft `references/evidence_sources.json` and `references/rules.json`.

Requirements:

- every executable rule has at least one evidence ref
- each evidence ref has source ID and page
- each rule states whether it can produce `suspected_inappropriate` or only
  `needs_review`
- missing-data behavior is explicit

### Step 3: Adversarial Review Before Code

Have the draft rule table reviewed before changing parser behavior.

Review questions:

- Does any rule overclaim beyond the source?
- Does any rule require data not present in the table?
- Are `suspected_inappropriate` and `needs_review` separated correctly?
- Are all five pharmacist dimensions represented honestly?
- Does every `suspected_inappropriate` rule quote or paraphrase the cited
  source/page accurately?
- Does every dimension have an honest assessability label?

This review must inspect the cited source pages, not just the JSON fields.
`evidence_summary` must be traceable to the source text. Any rule that cannot
be verified against its cited page must be downgraded to `needs_review` or
removed.

For simulated/local smoke, engineer-authored `suspected_inappropriate` rules may
be exercised to test the rule engine. Before any real prescription use,
pharmacist validation of every `suspected_inappropriate` rule is required.

### Step 4: Parser/Reviewer Implementation

Update the deterministic parser to load `rules.json` and produce rule findings.

Implementation constraints:

- keep deterministic script execution
- do not call an LLM inside the parser
- do not use platform KB tools in this bundle
- preserve no patient ID / doctor ID output
- preserve runtime-file row references

### Step 5: Runtime Smoke On 60 Prescriptions

Run the updated skill on:

`/Users/ryan/Downloads/2026第一季度PPI处方点评表-上传.xlsx`

Required evidence:

- validator `ok=true`
- runtime `status=success`
- `runtime_status=ready`
- artifact contains guideline-backed rule findings
- artifact contains `clinical_disclaimer`, `status_legend`, and
  `dimension_assessability`
- artifact contains no patient ID / doctor ID
- parser rerun matches runtime artifact byte-for-byte
- counts-only summary by dimension/status/rule

### Step 6: Closeout

Write a counts-only closeout:

- source files used
- rule count
- evidence source count
- prescriptions reviewed
- findings by dimension/rule/status
- per-dimension assessability summary
- known limits caused by missing table fields
- no final clinical-appropriateness claim

## Non-Goals

- Do not build a full DDI engine.
- Do not build a full indication ontology.
- Do not connect platform KB or Evidence Tokens in this iteration.
- Do not use ECL/verifier.
- Do not run real PHI.
- Do not produce final clinical reasonable/unreasonable decisions.
- Do not implement UI changes.
- Do not generalize to all prescription review skills.

## Acceptance Criteria

The v3 simulated/local smoke iteration is acceptable only if:

- every `suspected_inappropriate` result is backed by a specific rule and source
  reference;
- no rule silently uses unavailable patient data;
- every prescription reports dimension-level assessability;
- outputs remain PHI-clean for patient ID and doctor ID;
- status wording cannot be confused with final pharmacist judgment;
- the 60-row simulated table runs end to end through `tool_runtime_v1`.

Before any real prescription use:

- every `suspected_inappropriate` rule must be validated by a pharmacist against
  its cited source and intended trigger condition;
- unvalidated hard rules must be disabled, removed, or downgraded to
  `needs_review`.

## Decision

Proceed with Step 1 and Step 2 first. Do not implement the parser changes until
the draft rule/evidence table is reviewed.
