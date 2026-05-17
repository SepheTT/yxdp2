# Skill Platform NL Authoring Usage Audit（available-window，2026-05-12）

> Phase 0a output for `tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md` v15.  
> Scope: audit the currently available NL authoring telemetry window before deciding whether `/skills/nl-author` should be demoted, retained, or deprecated.  
> Verdict: **do not deprecate NL authoring yet.** The available telemetry is small but shows real published skills that ProductRegistry only partly covers.

## 1. Data Window

This is **not** a 90-day audit. The available telemetry window in the local database is:

| Table | Rows | Min created_at | Max created_at |
|---|---:|---|---|
| `nl_authoring_events` | 4 | `2026-05-04T12:20:37.086179+00:00` | `2026-05-05T02:27:43.376770+00:00` |
| `nl_authoring_alerts` | 0 | — | — |
| `nl_authoring_mapping_gaps` | 0 | — | — |

TTL / cleanup check:

- No NL-specific delete, partition, or retention cleanup was found for these three tables.
- Because the table contents contain only a short observed window, Phase 0a conclusions must be framed as `available-window` conclusions.

## 2. Event Summary

| Metric | Count |
|---|---:|
| Total events | 4 |
| Unique `skill_version_id` | 3 |
| Unique `skill_id` | 3 |
| Preview events | 3 |
| Dryrun events | 1 |
| Successful preview events | 3 |
| Failed/queued dryrun events | 1 |
| Alerts | 0 |
| Mapping gaps | 0 |

The single dryrun row has `failure_kind="queued"` and payload status `queued`; it should not be interpreted as a clinical/runtime failure.

## 3. Observed Skills

| skill_version_id | intent | source_type | runtime_adapter | authoring_source | published | ProductRegistry equivalence |
|---|---|---|---|---|---:|---|
| `66960414-c7d8-4e84-bb28-3b82afcf6a6a` | 通用病历质控 v2 | `guideline_doc` | `clinical_case` | `nl_clinical_method_authoring_v1` | yes | likely equivalent to `chart_qc_case_review`, but this row predates some ProductRegistry creator work and should be smoke-tested before migration |
| `c990cff9-a088-464e-b23e-fa55e26517a6` | 脑卒中用药点评 v2 | `guideline_doc` | `clinical_case` | `nl_clinical_method_authoring_v1` | yes | partial: maps to medication-analysis family, but no dedicated ProductRegistry product for `stroke_medication_review` |
| `ccae379b-8bd4-456e-aa10-1c16316870c9` | 住院药历生成 v2（流程图正式版） | `hospital_protocol` | `clinical_case` | `nl_clinical_method_authoring_v1` | yes | no exact ProductRegistry card; closest generic lane is medication-analysis/custom clinical method, but `custom_clinical_method` is currently planned/not available |

## 4. ProductRegistry Equivalence

Current ProductRegistry available/pilot products:

| product_id | review_type | runtime_adapter | status | available |
|---|---|---|---|---:|
| `chart_qc_case_review` | `chart_qc_case_review` | `clinical_case` | supported | yes |
| `medication_analysis_case_review` | `medication_analysis_case_review` | `clinical_case` | supported | yes |
| `clinical_table_batch_review` | `ppi_medication_review` | `clinical_table_batch` | pilot | yes |
| `insurance_appeal` | `insurance_appeal` | `clinical_case` | pilot | yes |

Available-window equivalence classification:

| Class | Count | Rows |
|---|---:|---|
| Exact / likely equivalent | 1 | 通用病历质控 v2 → `chart_qc_case_review` |
| Partial family equivalent | 1 | 脑卒中用药点评 v2 → medication-analysis family, but no stroke-specific product card |
| No exact equivalent | 1 | 住院药历生成 v2 → flowchart/protocol-driven clinical method, currently not covered by available ProductRegistry products |

## 5. Decision

Recommendation for PR43 / entry convergence:

1. **Keep NL authoring reachable as an advanced clinical-method entry.**
2. Demote it from the main doctor-facing first choice only after ProductRegistry has an equivalent path for observed advanced workflows.
3. Do not deprecate `/skills/nl-author` based on the current data.
4. ProductRegistry may become the primary clinical entry, but NL authoring still needs a controlled advanced path for:
   - domain-variant medication-review skills such as stroke medication review
   - hospital-protocol / flowchart-driven methods
   - methods where `custom_clinical_method` is not yet governed enough to be available

## 6. Follow-Up Before PR43

PR43 must not decide pure deprecation until one of these is true:

- a broader production telemetry export confirms near-zero NL usage outside ProductRegistry-equivalent products, or
- ProductRegistry adds/governs equivalent products for the advanced workflows above, or
- pilot owners explicitly accept losing those advanced workflows.

Minimum PR43 acceptance criteria:

- If NL authoring is demoted, existing NL-created skills remain visible and editable through their resolved SkillSurface.
- If a ProductRegistry card replaces an NL workflow, the replacement must support equivalent `review_type`, `runtime_adapter`, `source_type`, and launch behavior.
- Alerting/restriction services stay in place until a separate decision removes or migrates them.

## 7. Verification Commands

Representative local checks used for this audit:

```bash
cd backend
.venv/bin/python - <<'PY'
from app.core.database import get_conn
for table in ('nl_authoring_events', 'nl_authoring_alerts', 'nl_authoring_mapping_gaps'):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(f"select count(*) as c, min(created_at), max(created_at) from {table}")
            print(table, cur.fetchone())
PY
```

```bash
rg -n "nl_authoring|restriction|alert" backend/app/services/skill_normalizer backend/app/core/database_pg.py
```

