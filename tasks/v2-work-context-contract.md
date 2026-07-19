# v2 WorkContext Contract

Status: **Phase 0 contract complete; implementation belongs to migration Phase 6**
Endpoint: `GET /api/v1/work-context`
Invariant: WorkContext is a read projection, not a Workspace entity and not a permission union.

## 1. Response envelope

```json
{
  "schema_version": "work_context_v1",
  "generated_at": "<UTC timestamp>",
  "department_filter": null,
  "sections": {
    "agents": {
      "status": "ok",
      "items": [],
      "summary": null,
      "limit": 6,
      "has_more": false,
      "next_url": "/agents",
      "cursor": null,
      "error_code": null
    }
  }
}
```

Section status is `ok | error | disabled`. Empty is `status=ok` with empty items/zero summary. A failed or disabled section never removes successful sibling sections.

## 2. Section matrix

| Section | Limit | Original source service | Original authorization | Returned data |
|---|---:|---|---|---|
| `agents` | 6 | future `agent_exposure_service` list projection | Skill read visibility + `resolve_runtime_policy` + role launch boundary | Product Profile summary and safe next route only |
| `recent_runs` | 10 | `skill_run_router_service.list_skill_runs` / Runtime adapters | review/general ACL remains per row | PHI-safe display title, execution status, separate outcome, time, truthful detail URL |
| `recent_artifacts` | 5 | Phase 5 ArtifactReference adapters over review/general sources | source Run/artifact ACL remains per row | safe artifact type/title, availability and source Run link; no original filename |
| `scheduled_tasks` | 5 | `scheduled_task_service.list_scheduled_tasks` | task owner; Admin behavior must be explicitly implemented, not assumed | task name, active state, next/last time and safe link |
| `knowledge` | counts/status only | `library_file_service` and knowledge governance services | original file/knowledge visibility and responsibility checks | aggregate counts/status, never file names or content snippets |

Every section calls its source in bulk with the current actor. The aggregator cannot widen scopes, union permissions or issue per-item N+1 calls.

## 3. Capacity and failure isolation

- Hard limits are enforced server-side before serialization.
- `has_more` is calculated by `limit + 1` or a source count, not by loading every row.
- `next_url` points to the canonical owner page. Cursor is used only if the source supports it.
- Total endpoint p95 target: ≤1500 ms. Each section has an independent timeout budget ≤800 ms and records section latency.
- Sections may execute concurrently with bounded concurrency. One timeout returns `status=error`, `error_code=section_timeout` for that section only.
- Source feature off returns `status=disabled`, `error_code=feature_disabled`.
- No retries inside the request for a timed-out section; retries risk multiplying load.

## 4. PHI-safe fields

The endpoint must not return, even to Admin summaries:

- patient name;
- inpatient/visit/medical-record number;
- identity card or phone number;
- raw case or source filename;
- source text, quote or diagnosis detail;
- free-form run input, model prompt, tool arguments or error stack;
- artifact filename if it can contain patient identity.

Run titles use a stored, explicitly sanitized `display_title`. If unavailable, use `Agent display_name + date/time`; for non-Agent legacy runs use a generic capability label + date/time. Never fall back to `review_cases.case_name`, `patient_id_masked`, `input_text` or original filename.

Errors expose stable codes and short safe copy only. Detailed diagnostics stay in authorized Admin pages/logs.

## 5. Department filter

Optional `department_id` is accepted only for Admin:

- non-Admin request with the parameter returns 403 `department_filter_forbidden`;
- the aggregator passes it explicitly to every section query;
- it never changes `current_user`, owner matching or backend ACL;
- each use records actor user ID, department ID, timestamp, request ID and per-section support/result;
- a section that cannot honor the filter returns `status=error`, `error_code=department_filter_unsupported`; it must not silently return unfiltered data;
- Agent distribution remains system/shared/user. Filtering WorkContext by department cannot create Department Agents.

Current-source implications to resolve before Phase 6:

- `list_skill_runs` needs an explicit Admin-only department filter path;
- Agent section has no department distribution and should report unsupported unless it is deliberately showing non-Agent aggregate metadata;
- scheduled tasks currently have no department field and must report unsupported;
- knowledge/artifact adapters must prove end-to-end filter propagation.

## 6. Per-section availability contract

Optional fields follow Runtime Matrix availability:

```json
{
  "evidence": {
    "value": null,
    "availability": "unavailable",
    "reason": "legacy_evidence_unavailable"
  }
}
```

`insufficient_info`, `blocked`, `partial_failed`, `failed` and `cancelled` retain distinct labels. Missing evidence metadata is not execution failure.

## 7. Security and performance tests

- each role/owner/department combination uses the same source ACL as the canonical page;
- a forbidden row never appears through another section;
- one section exception/timeout leaves siblings intact;
- limit and `has_more` are exact at 0, limit and limit+1 rows;
- forbidden PHI keys and representative values fail response-schema tests;
- Admin filter reaches every supported SQL/service call and writes one audit record;
- unsupported filter is explicit;
- bounded query count proves no N+1;
- p95 measured with all sections enabled and non-empty.

## 8. Gate verdict

Epic 000E WorkContext contract: **PASS**. Phase 1 must not implement or imitate this endpoint; it remains blocked until Execution/Artifact adapters exist in Phase 5.
