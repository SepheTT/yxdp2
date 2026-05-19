# Pharmacy L1 v0 Gate Measurement - 2026-05-19

This is a read-only measurement note for `tasks/pharmacy-l1-v0-implementation-gate-2026-05-19.md`.

No database rows, runtime code, prompts, schemas, validators, or contracts were changed.

## Measurement Status

| Gate item | Status | Notes |
| --- | --- | --- |
| `patient_facts_json` size distribution | Completed locally | Read-only query against local PostgreSQL. |
| Estimated p95 growth after `pharmacy_core` | Completed locally as proxy dry-run | Simulated v0 shape in memory from existing `patient_facts_json`; no database writes. |
| Existing structured-data proxy measurement | Completed locally | Aggregated from current `case_structured_facts` / `review_cases`; no raw patient text emitted. |
| True PDF field extractability | Deferred to pre-merge | Representative deidentified PDFs are not currently available; use implementation replay/projection without emitting raw patient text before merge. |

## Local Database Context

Connection source:
- `backend/.env` `PG_DSN`

Table measured:
- `case_structured_facts`

Column measured:
- `patient_facts_json`

Method:
- Python + `psycopg` read-only SQL.
- `psql` CLI was not available locally.

## JSON Size Summary

| Metric | Bytes |
| --- | ---: |
| row_count | 250 |
| min | 1,739 |
| mean | 15,822.24 |
| p50 | 4,552 |
| p75 | 6,692 |
| p90 | 60,762 |
| p95 | 91,051 |
| p99 | 102,398 |
| max | 141,475 |

## Size Buckets

| Bucket | Count |
| --- | ---: |
| > 2KB | 247 |
| > 8KB | 52 |
| > 32KB | 42 |
| > 64KB | 21 |
| > 128KB | 1 |

Structured status:
- `ready`: 250

## Interpretation

Current `patient_facts_json` size is already non-trivial:
- p50 is about 4.6KB.
- p95 is about 91KB.
- 52/250 rows are already above 8KB.
- 21/250 rows are already above 64KB.

This means JSON-size risk is real enough to keep as an implementation gate.

The size measurement does not block Pharmacy L1 v0 by itself, but it means implementation should avoid unbounded evidence duplication:
- Do not copy long quotes repeatedly into every nested item.
- Prefer compact source references where an existing page/section/chunk id is available.
- Keep `pharmacy_core` focused on v0 fields only.
- Measure again after implementation exists, before merging runtime changes.

## Projection Dry-Run Growth Estimate

Status: completed locally on 2026-05-19.

Method:
- Read 250 `ready` `case_structured_facts.patient_facts_json` rows.
- Parsed JSON in memory.
- Simulated adding `patient_facts.pharmacy_core` with the approved v0 shape.
- Did not write database rows.
- Did not emit raw patient text.

Important limitation:
- This is a proxy estimate from existing structured facts, not true PDF extractability.
- Existing medication/lab items do not have the future item-level evidence anchors, so the dry-run used two compact scenarios.

Scenarios:
- `empty_refs_all_labs`: required v0 fields, empty per-item `source_refs`.
- `compact_anchor_all_labs`: required v0 fields, one compact empty-quote source anchor per medication/lab item.

| Scenario | Added p50 | Added p95 | Added max | Projected total p50 | Projected total p95 | Projected total max |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `empty_refs_all_labs` | 1,004 | 33,439 | 104,547 | 6,159 | 118,110 | 246,022 |
| `compact_anchor_all_labs` | 1,186 | 45,542 | 151,867 | 6,288 | 129,309 | 293,342 |

Projected size buckets:

| Scenario | > 8KB | > 32KB | > 64KB | > 128KB |
| --- | ---: | ---: | ---: | ---: |
| `empty_refs_all_labs` | 62 | 43 | 36 | 5 |
| `compact_anchor_all_labs` | 68 | 43 | 36 | 11 |

Outlier explanation:
- The largest projected growth comes from a case with 54 medication items and 466 lab items.
- This confirms that `key_labs` must not become an unbounded copy of every `lab_results` row.

Interpretation:
- Median growth is small, about 1KB.
- p95 growth is material, about 33KB-46KB in the broad all-labs proxy.
- The broad all-labs proxy does not block L1 v0, but it hardens the implementation rule: `key_labs` must remain a selected medication-safety fact list, not a duplicate of all labs.
- Do not duplicate long quotes in every medication/lab item.
- Prefer compact item-level anchors and shared source references where possible.
- Re-measure after the actual implementation exists.

## Existing Structured-Data Proxy Measurement

This proxy measurement uses existing persisted structured facts. It does not re-read raw PDFs and therefore does not prove true PDF extractability.

It answers a narrower question:
- Which Pharmacy L1 v0 candidate fields already have a structured shadow in current local data?

Rows measured:
- `case_structured_facts` ready rows: 250
- `review_cases` rows: 855
- `review_runs` rows: 934

Current `patient_facts_json` schema versions:
- `patient_facts_v2`: 250

JSON parse errors:
- 0

### Current Top-Level Structured Shape

All 250 ready rows contain the current top-level `patient_facts_v2` keys, including:
- `diagnoses`
- `medications`
- `medication_timeline`
- `medication_changes`
- `adverse_events`
- `discharge_medications`
- `lab_results`
- `vitals`
- `procedures`
- `course_events`
- `missing_fields`
- `source_refs`

Important limitation:
- The keys exist on every row, but many values are empty.

### Patient Basics Proxy

| Candidate fact | Current structured key coverage | Interpretation |
| --- | ---: | --- |
| age-like key | 0/250 cases, 0.0% | Current `patient_facts_v2` does not structurally cover age. |
| sex-like key | 0/250 cases, 0.0% | Current `patient_facts_v2` does not structurally cover sex. |
| weight-like key | 0/250 cases, 0.0% | Current `patient_facts_v2` does not structurally cover weight. |

`review_cases` also does not provide age/sex/weight columns. Its `patient_context_json` currently contains keys such as `chief_complaint`, `known_allergies`, `comorbidities`, and `manual_notes`, but no stable age/sex/weight keys.

Interpretation:
- Patient basics are real L1 v0 additions, not already available facts.
- True extractability cannot be inferred from this proxy because the current extractor was not designed to capture these fields.

### Medication Proxy

Case-level coverage:

| Field | Cases | Percent |
| --- | ---: | ---: |
| any medications | 169/250 | 67.6% |
| medication name | 169/250 | 67.6% |
| medication dose | 97/250 | 38.8% |
| medication frequency | 100/250 | 40.0% |
| medication route | 97/250 | 38.8% |
| medication start | 91/250 | 36.4% |
| medication stop | 42/250 | 16.8% |
| medication source bucket | 169/250 | 67.6% |
| medication canonical name | 11/250 | 4.4% |

Item-level coverage among 2,257 medication items:

| Field | Items | Percent |
| --- | ---: | ---: |
| name | 2,257/2,257 | 100.0% |
| dose | 1,411/2,257 | 62.5% |
| frequency | 1,012/2,257 | 44.8% |
| route | 1,703/2,257 | 75.5% |
| start | 1,801/2,257 | 79.8% |
| stop | 449/2,257 | 19.9% |
| source bucket | 2,257/2,257 | 100.0% |
| canonical_name | 498/2,257 | 22.1% |

Medication items per case:
- min: 0
- p50: 2
- mean: 9.03
- max: 62

Interpretation:
- Medication Order Core has meaningful existing structured support.
- Dose/frequency/route are not complete enough to assume presence; v0 missingness remains necessary.
- `stop_time` should remain optional/unknown-heavy.
- Current `source` is an extraction source bucket, not a full evidence anchor.

### Lab Proxy

Case-level coverage:

| Field | Cases | Percent |
| --- | ---: | ---: |
| any lab_results | 69/250 | 27.6% |
| lab name/item | 69/250 | 27.6% |
| lab value | 69/250 | 27.6% |
| lab unit | 51/250 | 20.4% |
| lab time | 46/250 | 18.4% |
| renal lab candidate | 54/250 | 21.6% |

Item-level coverage among 2,766 lab items:

| Field | Items | Percent |
| --- | ---: | ---: |
| name/item | 2,766/2,766 | 100.0% |
| value | 2,658/2,766 | 96.1% |
| unit | 2,317/2,766 | 83.8% |
| time | 2,439/2,766 | 88.2% |

Lab items per case:
- min: 0
- p50: 0
- mean: 11.06
- max: 466

Renal-lab candidates:
- 235 lab items matched renal-related names such as Scr/Cr/eGFR/CrCl/creatinine/BUN-style terms.
- 54 cases had at least one renal-lab candidate.

Interpretation:
- When labs are extracted, item-level structure is fairly complete.
- Case-level lab coverage is low in current persisted data.
- Renal-function review must handle missingness explicitly.
- This proxy does not prove renal labs are absent from PDFs; it only shows current structured facts do not consistently surface them.

### Other Current Top-Level Facts

| Fact | Cases | Percent |
| --- | ---: | ---: |
| diagnoses | 129/250 | 51.6% |
| comorbidities | 122/250 | 48.8% |
| allergies | 78/250 | 31.2% |
| known_allergies | 78/250 | 31.2% |
| adverse_events | 43/250 | 17.2% |
| medication_changes | 56/250 | 22.4% |
| discharge_medications | 5/250 | 2.0% |
| medication_timeline | 169/250 | 67.6% |
| vitals | 46/250 | 18.4% |
| top-level source_refs | 247/250 | 98.8% |

Interpretation:
- Current top-level facts remain useful for non-L1 context.
- `discharge_medications` is very sparse in current structured facts, so discharge reconciliation should stay outside v0.
- `source_refs` exist at top level for most cases, but v0 still needs item-level evidence discipline for medication orders and labs.

## Proxy Measurement Conclusion

This proxy supports the current gate direction:
- Medication Order Core is justified because current data already contains medication structure, but completeness is uneven.
- Patient basics are justified because current structured facts do not cover age, sex, or weight.
- Key labs are justified as a flat shape, but case-level coverage is currently low.
- Renal-function dose adjustment should be designed to return `insufficient_info` frequently unless renal labs are present.
- Discharge reconciliation, structured indication, DDI pair facts, and risk signals should remain outside v0.

This proxy does not fully pass the true field-extractability gate because it does not inspect raw PDFs.

### True PDF / Replay Field Extractability

Status: deferred to pre-merge.

Reason:
- Representative deidentified PDFs are not currently available.
- The existing structured-data proxy is accepted for the pre-implementation gate only.

Preferred sample:
- 10-20 representative deidentified case PDFs.

Fallback if deidentified PDFs are unavailable:
- Use implementation replay/projection on existing local cases without emitting raw patient text into committed artifacts.

Fields to measure:
- age
- sex
- weight
- medication raw name
- dose
- dose unit/text
- frequency
- route
- start/stop time
- phase/status
- renal labs: Scr/Cr, eGFR, CrCl
- lab value/unit/time/source refs

Suggested pass/fail interpretation remains:
- Below 30% extractability: do not make the field a v0 launch dependency.
- 30%-50%: allow optional shape only if missingness is explicit.
- Above 50%: eligible for v0 if evidence and signoff pass.

Pre-merge requirement:
- Run this after implementation can generate `pharmacy_core`.
- Report only aggregate coverage and size data.
- Do not commit raw quotes, raw patient text, local case IDs, or PHI-bearing filenames.
