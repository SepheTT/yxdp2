# PPI-Single External JSON API Adapter Plan

Status: Draft V0.3 - round-2 P1 blockers closed, ready for implementation review
Date: 2026-05-21
Repository: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2`
Working branch: `codex/ppi-single-json-review`

## 0. Review Scope

This plan covers the platform/API work needed to expose the new `PPI-Single点评` skill through an external asynchronous JSON protocol.

Boundary:

- Internal skill runtime: accepts inline prescription JSON, converts it to the existing PPI table-batch fact shape, runs the PPI prescription review engine, and produces internal `analysis_result_json` with `findings` plus `table_batch_report_v2`.
- External API adapter: accepts a caller-facing request, creates/queries an async task, maps platform statuses, and projects the internal result into `record_findings_v1`.

This is a code/platform change in the External Skill Facade layer, not a skill-only metadata change.

## 1. Current Code Facts

Current PPI-Single branch facts:

- `backend/app/chart_platform/demo_skills/ppi_single_json_v1.json` defines `PPI-Single点评`.
- Its internal `review_runs.runtime_adapter` is `clinical_prescription_json`.
- The graph path parses JSON through `parse_prescription_json`, then reuses the existing PPI prescription-review path.
- The internal output remains `table_batch_report_v2`; no caller-facing `records[].findings[]` projection exists yet.
- The frontend unified runner can submit inline JSON through existing `/api/v1/skill-runs`.

Current external facade facts:

- Public facade routes live under `backend/app/api/v1/external.py`.
- External run creation/query uses `/api/v1/external/skill-runs` and `/api/v1/external/skill-runs/{external_run_id}`.
- Adapter allowlist lives in `backend/app/services/external_skill_facade_admin_service.py`.
- Runtime adapters live in `backend/app/external/adapters.py`.
- Existing facade adapter kinds include `case_review_pdf`, `clinical_table_batch`, `general_json_skill`, and `general_file_skill`.
- `ClinicalTableBatchAdapter.sync_status` currently projects successful internal runs as `result.table_batch_report`.
- `backend/app/external/projection.py` currently carries schema metadata only; it does not perform runtime result projection.

Therefore the PPI-Single clinical logic is available internally, but the requested external protocol is not implemented.

## 2. Closed Decisions From Round-1 Review

These are no longer open questions for Batch A.

### 2.1 External Adapter Name

Use a distinct external facade adapter kind:

```text
external_skill_runs.adapter_kind = clinical_prescription_review
review_runs.runtime_adapter = clinical_prescription_json
```

Rationale:

- `clinical_prescription_json` is already the internal LangGraph/runtime adapter string.
- Reusing it as an external `adapter_kind` would make logs, allowlists, tests, and readiness profiles ambiguous.
- The external adapter maps explicitly to the internal skill runtime by reading the pinned skill/version metadata and by passing the existing inline JSON runtime options.

### 2.2 Public API Envelope

V0 uses the existing External Skill Facade API shape:

```http
POST /api/v1/external/skill-runs
GET  /api/v1/external/skill-runs/{external_run_id}
```

The public response keeps `external_run_id` at the facade layer. The projected result also includes `task_id = external_run_id` for partner-facing docs.

Do not add a `code/message/data` wrapper in the default implementation. If the partner contract absolutely requires that wrapper later, implement it as a thin router wrapper over the same facade service; it must not contain separate business logic or a separate execution path.

### 2.3 Input Shape

External API V0 requires canonical `records[]`.

```json
{
  "job_id": "平台任务ID",
  "user_id": "用户ID",
  "profile_codes": ["comprehensive"],
  "records": []
}
```

The internal parser may continue to accept `record` for UI/backward compatibility, but the external facade request validator should reject missing `records` and should not document `record` as an external API shape.

### 2.4 Stale/Expired Mapping

Caller-facing status must include `expired`.

Current external worker janitor marks stale facade runs as DB `status='failed'` with error code `EXTERNAL_WORKER_LOST`. The PPI-Single projection must map:

```text
external_skill_runs.status = failed
error.code = EXTERNAL_WORKER_LOST
=> caller status = expired
=> error_code = TASK_EXPIRED
=> retryable = false
```

`TASK_EXPIRED` is a new caller-facing projection code. Current code emits `EXTERNAL_WORKER_LOST`; it does not yet emit `TASK_EXPIRED` directly.

Do not let stale/running tasks remain visible as `processing` forever.

### 2.5 Blocked Evidence Findings

External findings must include `finding_status`.

Allowed values:

```text
issue
blocked
insufficient_info
```

Evidence-guardrail blocked findings must not be projected as ordinary issues. They should appear with:

```json
{
  "finding_status": "blocked",
  "error_code": "EVIDENCE_BLOCKED",
  "error_message": "该问题缺少必要证据锚点，已按证据约束阻断。",
  "evidence": []
}
```

This preserves the repository invariant: non-`insufficient_info` findings without evidence are blocked and never presented as black-box clinical conclusions.

### 2.6 External Record Identity

External API V0 requires every `records[]` item to have a non-empty unique `record_id` within the task.

Rationale:

- The internal JSON parser groups one report unit by `record_id -> prescription_no -> patient.id -> record_{n}`.
- If two caller records share the same patient ID and both omit `record_id` and `prescription_no`, they can merge into one internal report unit.
- The external API promises one output record per submitted record, so V0 must fail fast instead of allowing `records_in: N` to become `records_out: M`.

Validation rule:

```text
records[].record_id is required
records[].record_id must be unique within the submitted task
```

`prescription_no` remains recommended/nullable for human reconciliation, but it is not the primary output identity.

### 2.7 Internal Review-Run Submission Helper

Add a new review-service helper instead of overloading the existing PDF/file helper:

```text
submit_external_prescription_json_review(
    conn,
    *,
    tenant_id,
    facade_user_id,
    external_run_id,
    exposure_id,
    selected_skill_ids,
    skill_version_id,
    kb_doc_ids,
    prescription_json,
    mode,
    idempotency_key,
    request_options,
) -> dict[str, str]
```

Reason:

- Existing `submit_external_review(...)` is explicitly a case-PDF/file path and requires `artifact_file_id`.
- PPI-Single needs the same `review_runs` insertion/enqueue safety, but with no artifact and with inline JSON in `runtime_options.skill_run_context.inline_input.prescription_json`.
- A separate helper keeps the trust boundary testable without making the PDF helper accept nullable file arguments.

The helper accepts `selected_skill_ids: list[str]` to match the existing review-run creation conventions. The external exposure should still pin a single PPI-Single skill version in V0; the helper validates that the effective list contains exactly one skill before inserting the run.

The new helper should mirror the selected-skill snapshot, KB binding, approval/dept, `external_run_id`, enqueue, and terminal-event behavior of `submit_external_review`, but must build a no-file `CreateReviewRequest` compatible with `runtime_adapter=clinical_prescription_json`.

## 3. Product Goal

Expose `PPI-Single点评` to an external caller that submits one JSON task containing one or more prescription records and later polls for structured per-record findings.

The caller should see:

- stable async task identifier;
- `job_id` and record identifiers for reconciliation;
- task-level status/progress/error;
- `records[]` with each prescription's review status and findings;
- finding-level clinical explanation, actual vs expected values, recommendations, and evidence/provenance.

The caller should not need to know:

- internal `review_run_id`;
- internal `case_id`;
- internal file IDs;
- storage paths;
- LangGraph node names;
- `table_batch_report_v2` layout;
- internal skill-run wrapper fields.

## 4. Non-Goals

Do not implement these in this PR:

- webhook callback delivery;
- streaming/SSE external API;
- synchronous blocking review endpoint;
- tenant self-service exposure UI redesign;
- new clinical rules for PPI;
- changes to PPI KB distilled assets;
- broad changes to `table_batch_report_v2`;
- PPI-only execution routes that bypass the External Skill Facade.

## 5. Why Not Reuse `general_json_skill`

`general_json_skill` already supports JSON-in, no-file, async external runs, but it lands in `general_runs`.

PPI-Single must run the clinical review workflow in `review_runs` because it depends on:

- LangGraph review workflow routing;
- selected skill snapshot behavior for clinical runs;
- evidence guardrails and report finalization for clinical findings;
- `table_batch_report_v2` generation;
- existing review-run status/cancel/retry mechanics.

Therefore this plan adds a review-run adapter for structured prescription JSON instead of reusing `general_json_skill`.

## 6. External Protocol

### 6.1 Submit Task

Use:

```http
POST /api/v1/external/skill-runs
Authorization: Bearer <external_api_key>
Idempotency-Key: <required idempotency key>
Content-Type: application/json
```

Request:

```json
{
  "external_skill_id": "ppi_single.v1",
  "input": {
    "job_id": "平台任务ID",
    "user_id": "用户ID",
    "profile_codes": ["comprehensive"],
    "records": [
      {
        "record_id": "处方记录ID",
        "row_index": 1,
        "prescription_no": "53416",
        "patient": {
          "id": "c0983814",
          "name": "患者姓名",
          "gender": "女",
          "age": 27
        },
        "department": "消化内科门诊",
        "doctor_name": "医生姓名",
        "diagnosis": ["食管炎"],
        "visit_type": "门诊",
        "drugs": [
          {
            "drug_id": "药品记录ID",
            "drug_name": "奥美拉唑肠溶胶囊",
            "spec": "20mg",
            "dose": 20,
            "dose_unit": "mg",
            "frequency": "qd",
            "freq_per_day": 1,
            "route": "口服",
            "days": 14,
            "quantity": "14",
            "diluent": null,
            "infusion_minutes": null,
            "reconstitution_elapsed_hours": null,
            "raw_drug": {}
          }
        ],
        "raw_record": {}
      }
    ]
  },
  "options": {
    "mode": "production"
  }
}
```

Validation:

- `input.records` is required and must be a non-empty array.
- `records[].record_id` is required, must be non-empty, and must be unique within this task.
- `records[].drugs` is required and must be a non-empty array.
- `records[].drugs[].drug_name` is required.
- Uploaded files are forbidden.
- `prescription_no` is recommended and nullable; it is for human reconciliation, not the primary record key.
- `diagnosis`, `route`, `dose`, `dose_unit`, `frequency`, and `days` are strongly recommended for review quality.

Submit response stays facade-native:

```json
{
  "external_run_id": "uuid",
  "external_skill_id": "ppi_single.v1",
  "status": "accepted",
  "idempotent_replay": false,
  "created_at": "2026-05-21T10:00:00+08:00"
}
```

### 6.2 Query Task

Use:

```http
GET /api/v1/external/skill-runs/{external_run_id}
```

V0 does not add server-side `record_id` or `prescription_no` filtering. The caller filters `result.records[]` client-side.

Successful response shape:

```json
{
  "external_run_id": "uuid",
  "external_skill_id": "ppi_single.v1",
  "status": "succeeded",
  "result": {
    "result_schema_version": "record_findings_v1",
    "task_id": "uuid",
    "job_id": "平台任务ID",
    "user_id": "用户ID",
    "status": "completed",
    "progress": 100,
    "record_count": 1,
    "completed_count": 1,
    "failed_count": 0,
    "finding_count": 1,
    "records": [
      {
        "record_id": "处方记录ID",
        "row_index": 1,
        "prescription_no": "53416",
        "patient_id": "c0983814",
        "status": "completed",
        "findings": [
          {
            "finding_id": "finding-001",
            "finding_status": "issue",
            "dimension": "用法用量",
            "rule_id": "ppi_dose_route_frequency_required_v1",
            "severity": "medium",
            "title": "PPI 用法用量需复核",
            "summary": "奥美拉唑用于食管炎时，剂量、频次或疗程需结合说明书和诊断复核。",
            "trigger_reason": "命中 regimen：成人口服食管炎；期望剂量/频次/疗程与实际处方存在差异。",
            "actual": {
              "drug_name": "奥美拉唑肠溶胶囊",
              "spec": "20mg",
              "dose": "20mg",
              "frequency": "qd",
              "route": "口服",
              "duration": "14天"
            },
            "expected": {
              "dose": "20mg",
              "frequency": "qd",
              "route": "口服",
              "duration": "14-28天"
            },
            "recommendation": "请药师结合诊断、疗程和患者情况复核用法用量。",
            "evidence": [
              {
                "source_type": "kb",
                "doc_id": "ppi_label_doc",
                "doc_title": "PPI 药品说明书",
                "section": "用法用量",
                "quote_text": "证据原文片段",
                "quote_hash": "sha256:xxxx or null",
                "structured_asset_ref": {
                  "asset_type": "dose_regimen",
                  "asset_id": "omeprazole_oral_esophagitis_adult"
                }
              }
            ],
            "error_code": null,
            "error_message": null
          }
        ],
        "error_code": null,
        "error_message": null,
        "retryable": false
      }
    ],
    "error_code": null,
    "error_message": null,
    "retryable": false,
    "updated_at": "2026-05-21T10:03:00+08:00"
  },
  "error": null,
  "created_at": "2026-05-21T10:00:00+08:00",
  "started_at": "2026-05-21T10:01:00+08:00",
  "completed_at": "2026-05-21T10:03:00+08:00"
}
```

## 7. Status Mapping

Facade-native outer status remains the current facade status. The `result.status` field is caller-oriented.

| Facade DB status | Internal review status or error | `result.status` / caller status | Notes |
| --- | --- | --- | --- |
| `accepted` | none | `accepted` | queued in facade, not claimed |
| `running` | `enqueueing`/`queued`/`running` | `processing` | worker or review graph in progress |
| `succeeded` | `success` | `completed` | result is final |
| `failed` | `failed`/`blocked` | `failed` | include error fields |
| `failed` | `EXTERNAL_WORKER_LOST` | `expired` | current stale janitor code; projected externally as `TASK_EXPIRED` |
| `failed` | adapter submit failed before internal `review_run` exists | `failed` | validation/submission error; include adapter error |
| `cancelled` | `cancelled` | `cancelled` | optional if exposed |

Progress V0:

- `accepted`: 0
- `processing`: 50 unless real progress events are safely available
- `completed`: 100
- `failed`/`expired`/`cancelled`: 100

## 8. Projection Rules

Build `record_findings_v1` from two internal sources:

- `analysis_result_json.findings`: authoritative raw finding payloads, severity, evidence status, evidence chunks, recommendation, expected/actual details.
- `analysis_result_json.table_batch_report`: patient/record grouping and human-readable report views.

Do not rely on `table_batch_report.human_facing_views.rule_hit_detail_table` alone; it is a flattened UI/business table and cannot carry all finding-level payload fields by itself.

Projection join keys:

- primary: `finding.patient_id` to `table_batch_report.patients[].patient_id`; in PPI-Single this is the JSON parser `record_key`, not necessarily the real patient ID;
- secondary: `finding.finding_id` to prescription `triggered_rule_finding_ids` where present;
- fallback: record order only when one record exists and IDs are absent.

Projection must preserve:

- `record_id`, `row_index`, `prescription_no`;
- patient external ID;
- finding ID and finding status;
- rule ID and dimension;
- severity from raw finding;
- trigger explanation;
- actual vs expected values from `payload.expected_vs_actual`;
- clinical recommendation from `payload.recommendation` or top-level `recommendation`;
- KB evidence snippets;
- `structured_asset_ref`;
- `quote_hash` when present.

Projection must also account for parser-skipped records. If submitted `records[]` has N items and the internal report contains fewer report units, the projection must add placeholder output records for missing `record_id`s:

```json
{
  "record_id": "missing-record-id",
  "status": "failed",
  "findings": [],
  "error_code": "RECORD_SKIPPED_BY_PARSER",
  "error_message": "该处方记录未形成可点评药品行，请检查 drugs 与 drug_name。",
  "retryable": false
}
```

This prevents callers from seeing silent `records_in: N` to `records_out: M` loss.

Projection must strip:

- internal `review_run_id`;
- internal `case_id`;
- internal file IDs;
- storage paths/keys;
- raw graph state;
- internal DB object IDs that are not public evidence provenance.

## 9. Field Fact Appendix

These current-code facts must be rechecked before implementation if line numbers drift.

- JSON parser groups one submitted prescription record as one report unit by using `record_id`/`prescription_no`/patient ID as `patient_id`, while preserving patient ID in `patient_external_id`: `backend/app/skills_runtime/prescription_review_engine/json_parser.py:82-89`, `backend/app/skills_runtime/prescription_review_engine/json_parser.py:132-160`.
- JSON parser keeps row-level `record_id`, `prescription_no`, and `drug_id`: `backend/app/skills_runtime/prescription_review_engine/json_parser.py:246-256`.
- JSON parser emits JSON provenance with `json_path`: `backend/app/skills_runtime/prescription_review_engine/json_parser.py:171-196`.
- PPI engine emits raw finding severity, recommendation, payload `condition_results`, `expected_vs_actual`, `matched_assets`, and `clinical_action`: `backend/app/skills_runtime/prescription_review_engine/engine.py:372-418`.
- PPI engine collects multi-condition `violations` under `expected_vs_actual`: `backend/app/skills_runtime/prescription_review_engine/engine.py:1034-1087`.
- `bind_evidence` preserves `structured_asset_ref` and conditionally preserves `quote_hash`; ordinary KB chunks may not have `quote_hash`: `backend/app/tools/bind_evidence.py:324-339`.
- Prescription facts initialize `triggered_rule_finding_ids`, and the PPI engine writes finding IDs back to matched prescription facts: `backend/app/skills_runtime/prescription_review_engine/facts.py:510-526`, `backend/app/skills_runtime/prescription_review_engine/engine.py:426-431`.
- `generate_table_batch_report._rule_hit` normalizes payload fields into report rule hits, including `expected_vs_actual`, `matched_assets`, `kb_chunk_evidences`, and `recommendation`: `backend/app/graph/nodes/generate_table_batch_report.py:292-318`.
- `table_batch_report` stores patients under `patients`, not `patient_reports`: `backend/app/graph/nodes/generate_table_batch_report.py:924-948`.
- `finalize_run` persists both raw `findings` and `table_batch_report` in `analysis_result_json`: `backend/app/graph/nodes/finalize_run.py:199-220`.
- `parse_prescription_json` reads inline JSON from `runtime_options.skill_run_context.inline_input.<key>`: `backend/app/graph/nodes/parse_prescription_json.py:30-49`.
- Existing `submit_external_review(...)` is a PDF/file helper requiring `artifact_file_id`: `backend/app/services/review_service.py:2571-2585`, `backend/app/services/review_service.py:2601-2609`.
- Existing `ClinicalTableBatchAdapter.sync_status` assembles runtime result JSON inside `backend/app/external/adapters.py`, while `backend/app/external/projection.py` only describes output schema metadata.

## 10. Adapter Design

### 10.1 Add A Review-Run Adapter Base

Avoid stacking inheritance through PDF/table-specific adapters.

Introduce or extract a small review-run base, for example:

```text
ReviewRunSkillAdapterBase
```

The base should own shared review-run sync/cancel behavior, while each concrete adapter owns input validation/submission/projection.

V0 constraint: do not refactor `CaseReviewPdfAdapter` or `ClinicalTableBatchAdapter` unless the new base can be extracted mechanically with narrow tests. Batch A should not become a broad cross-adapter refactor.

### 10.2 Add `ClinicalPrescriptionReviewAdapter`

Add a new external facade adapter:

```text
class ClinicalPrescriptionReviewAdapter(ReviewRunSkillAdapterBase):
    adapter_kind = "clinical_prescription_review"
```

Responsibilities:

- reject uploaded artifacts;
- validate `input.records[]`;
- call `submit_external_prescription_json_review(...)` to create the internal review run using the pinned PPI-Single skill/version and internal `runtime_adapter=clinical_prescription_json`;
- pass the external input into internal `runtime_options.skill_run_context.inline_input.prescription_json`;
- set `external_run_id` on the internal `review_runs` row;
- sync internal review status;
- project success result to `record_findings_v1`.

### 10.3 File Policy

Update `_validate_file_policy` in `backend/app/services/external_skill_facade_service.py` with an explicit branch:

```text
if adapter_kind == "clinical_prescription_review" and files:
    raise REQUEST_VALIDATION_FAILED
```

Do not rely on `max_files=0`; the current generic `if max_files and len(files) > max_files` pattern treats `0` as falsy.

### 10.4 Adapter Allowlist

Update `EXTERNAL_FACADE_ADAPTER_KINDS` in `backend/app/services/external_skill_facade_admin_service.py` to include:

```text
clinical_prescription_review
```

### 10.5 Output Schema Metadata

Update `backend/app/external/projection.py` only for schema metadata:

```text
result_shape = record_findings
result_schema_version = record_findings_v1
default_projection = record_findings
```

The actual report-to-record-findings conversion belongs in the new adapter sync/projection helper, not in `projection.py`.

## 11. External Exposure Setup

Create the exposure as a DB row through the admin exposure API or existing seed/admin flow. This is not a static JSON file loaded by runtime.

The `input_schema` fields below are public metadata for discovery/docs and admin validation. The runtime rejection of missing/duplicate `record_id` is still the responsibility of `ClinicalPrescriptionReviewAdapter`; the existing facade framework does not automatically enforce record-level constraints from `input_schema_json`.

Example exposure payload:

```json
{
  "external_skill_id": "ppi_single.v1",
  "display_name": "PPI-Single点评",
  "adapter_kind": "clinical_prescription_review",
  "input_schema": {
    "schema_version": "prescription_records_json_v1",
    "required": ["records"],
    "records_min_items": 1,
    "record_id_required": true,
    "record_id_unique_per_task": true
  },
  "output_schema": {
    "result_shape": "record_findings",
    "result_schema_version": "record_findings_v1"
  },
  "file_policy": {
    "max_files": 0,
    "allowed_content_types": []
  }
}
```

Do not expose selected KB docs, rule scope, or internal runtime knobs to the caller in V0.

## 12. Implementation Batches

### Batch A - Adapter Stub And Projection Helper

Goal: prove the new external adapter connects to internal `review_runs` before investing in full projection.

Files likely touched:

- `backend/app/services/external_skill_facade_admin_service.py`
- `backend/app/services/external_skill_facade_service.py`
- `backend/app/external/adapters.py`
- new helper, for example `backend/app/external/record_findings_projection.py`
- tests under `backend/tests/unit/`

Deliverables:

- register `clinical_prescription_review`;
- explicit no-file validation;
- `records[]` request validation;
- `submit_external_prescription_json_review(...)` helper added in `backend/app/services/review_service.py`;
- create internal review run with `runtime_adapter=clinical_prescription_json`;
- projection helper skeleton with tests for raw fixture reports.

### Batch B - Full `record_findings_v1` Projection

Goal: deterministic conversion from `analysis_result_json.findings + table_batch_report` to caller protocol.

Deliverables:

- `project_prescription_review_to_record_findings(analysis_result, request_input, run_row)`;
- joins raw findings to records;
- preserves evidence provenance;
- strips internal IDs;
- maps blocked findings with `finding_status=blocked`;
- emits failed placeholder output records for parser-skipped submitted `record_id`s.

### Batch C - Status, Cancel, Expiry, And Facade Readiness

Goal: external admin/readiness can classify PPI-Single as expose-ready and lifecycle states are contract-safe.

Files likely touched:

- `backend/app/services/external_skill_exposure_readiness_service.py`
- `backend/app/services/external_interface_profile_service.py`
- `backend/app/services/external_skill_exposure_admin_service.py`
- `backend/app/external/worker.py` only if status sync needs a small adapter-specific hook
- tests under `backend/tests/unit/`

Deliverables:

- readiness profile for `clinical_prescription_review`;
- output schema metadata shows `record_findings_v1`;
- `validate-request` accepts sample PPI-Single payload;
- `EXTERNAL_WORKER_LOST` maps to caller `expired`;
- cancel path remains safe.

### Batch D - Optional Thin Wrapper Only

Default: do not implement Batch D.

Only if the integration partner refuses the facade-native envelope, add a thin route wrapper such as:

```http
POST /api/v1/ppi-single/review-tasks
GET  /api/v1/ppi-single/review-tasks/{task_id}
```

Rules:

- wrapper calls the same external facade service;
- wrapper contains no separate business logic;
- wrapper does not bypass idempotency, auth, tenant, exposure, validation, or projection;
- wrapper should be small enough that deleting it leaves the facade-native API fully functional.

## 13. Test Plan

Required tests:

1. `clinical_prescription_review` is accepted by adapter validation and exposure validation.
2. `clinical_prescription_review` and internal `clinical_prescription_json` are asserted as distinct strings.
3. facade create rejects uploaded files for this adapter.
4. facade create rejects missing `records`.
5. facade create rejects top-level `record` for external API V0.
6. facade create rejects empty `records[]`.
7. facade create rejects missing `records[].record_id`.
8. facade create rejects duplicate `records[].record_id`, including two records with the same patient ID but no distinct record ID.
9. facade create accepts `records[]` length 1.
10. facade create accepts multiple records with unique `record_id`s.
11. Idempotency-Key replay returns the first response.
12. Idempotency-Key replay with changed body sets mismatch header/warning.
13. same `job_id` with different Idempotency-Key creates distinct tasks unless product later adds job-level idempotency.
14. adapter creates an internal `review_run` with `runtime_adapter=clinical_prescription_json`.
15. successful internal result projects to `result_schema_version=record_findings_v1`.
16. projection preserves `record_id`, nullable `prescription_no`, `row_index`, and patient external ID.
17. projection preserves `doc_id`, `doc_title`, and `structured_asset_ref`.
18. projection supports evidence with no `quote_hash` by omitting it or returning `null`.
19. no-finding prescription returns `findings: []`.
20. parser-skipped submitted record returns a failed placeholder record with `RECORD_SKIPPED_BY_PARSER`.
21. blocked evidence finding returns `finding_status=blocked`, not ordinary `issue`.
22. failed internal run maps to caller `failed` with `error_code`, `error_message`, and `retryable`.
23. external worker stale timeout with `EXTERNAL_WORKER_LOST` maps to caller `expired` and `TASK_EXPIRED`.
24. cancelled internal run maps to caller `cancelled` if cancellation is exposed.
25. output projection strips internal run IDs, case IDs, file paths, storage keys, and raw graph internals.
26. projected `result.task_id` equals the facade `external_run_id`.
27. projected `len(result.records)` equals submitted `len(input.records)`, including failed placeholders.

Targeted integration/smoke:

- create sandbox exposure `ppi_single.v1`;
- submit sample JSON with two records;
- run/sync external worker;
- query result;
- assert `result.status=completed`, `record_count=2`, and `records[].findings` exists;
- assert raw `table_batch_report` is not returned in `record_findings_v1`.

## 14. Rollout Plan

1. Land internal PPI-Single runtime branch after review.
2. Add external adapter/projection behind normal external facade exposure configuration.
3. Create a sandbox exposure `ppi_single.v1` for the calling party.
4. Run a sample payload from the caller and compare:
   - submitted `job_id`;
   - returned `external_run_id` and projected `task_id`;
   - per-record `record_id`;
   - per-record finding count;
   - evidence provenance.
5. Only after sandbox signoff, enable production exposure.

Rollback:

- Disable the `external_skill_exposures` row for `ppi_single.v1`.
- Keep the internal PPI-Single skill available in UI; external disable should not affect internal runs.

## 15. Remaining Questions For Review

These are no longer P1 blockers, but reviewers should still challenge them:

1. Should blocked findings also be summarized in a task-level `warnings[]` array, in addition to `finding_status=blocked`?
2. Should job-level idempotency be added later, or is HTTP Idempotency-Key enough?
3. Should server-side `record_id`/`prescription_no` filtering be added in V1?

## 16. New External Error Codes

This adapter/projection introduces these caller-facing error codes:

| Code | Scope | Meaning | Retryable |
| --- | --- | --- | --- |
| `INVALID_JSON_SCHEMA` | task | input is not an object with non-empty `records[]` | false |
| `DUPLICATE_RECORD_ID` | task | more than one submitted record has the same `record_id` | false |
| `MISSING_RECORD_ID` | task | a submitted record lacks `record_id` | false |
| `RECORD_SKIPPED_BY_PARSER` | record | parser skipped a submitted record, for example empty `drugs[]` or no usable drug rows | false |
| `EVIDENCE_BLOCKED` | finding | evidence guardrail blocked a finding from being presented as a normal issue | false |
| `TASK_EXPIRED` | task | facade worker stale timeout, currently projected from internal `EXTERNAL_WORKER_LOST` | false |

## 17. Recommended Review Prompt

```text
请对 tasks/ppi-single-external-json-api-adapter-plan-2026-05-21.md 做第三轮严苛上线级 review。

重点看：
1. v0.3 是否已经关闭上一轮 P1：record_id 唯一性/合并风险、inline JSON review-run 创建入口未指定；
2. clinical_prescription_review 作为 external adapter_kind，clinical_prescription_json 作为 internal runtime_adapter，边界是否清楚；
3. 外部 API V0 强制 records[].record_id 非空唯一是否足以保证 records_in=N 到 records_out=N；
4. 新增 submit_external_prescription_json_review helper 是否比改造 submit_external_review 更安全；
5. records[].findings[] 投影从 analysis_result_json.findings + table_batch_report 双源构建是否可靠；
6. finding_status=blocked 的外部表达是否符合 evidence guardrail；
7. skipped parser record 补 failed placeholder 的方案是否足够；
8. quote_hash nullable、TASK_EXPIRED 为 projection code、triggered_rule_finding_ids 写入点等事实是否准确；
9. 是否还有内部 ID、storage key、raw graph state 泄露风险；
10. 测试计划是否覆盖幂等、取消、过期、文件拒绝、records[] strict validation、provenance 保留。

请按 P0/P1/P2/P3 findings 输出，先列 blocker，再列可选改进。不要只评价文档表述，要结合当前代码结构判断实现风险。
```
