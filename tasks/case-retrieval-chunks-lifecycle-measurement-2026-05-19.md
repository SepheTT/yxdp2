# Case Retrieval Chunks Lifecycle Measurement - 2026-05-19

This is a read-only measurement report. No rows or Qdrant points were deleted.

## Scope

Measured `retrieval_chunks` rows where `source_scope = 'case'`.

Purpose:
- Decide whether case retrieval chunk GC should move from Deferred to active design.
- Identify retention risks before any destructive cleanup.
- Avoid treating a theoretical growth issue as an immediate rewrite.

## Current Counts

`retrieval_chunks` by source scope:

| source_scope | rows | runs | cases | files | text chars | first seen | last seen |
|---|---:|---:|---:|---:|---:|---|---|
| case | 9,991 | 377 | 338 | 117 | 1,566,739 | 2026-03-27 | 2026-05-17 |
| kb | 7,237 | 0 | 0 | 103 | 4,729,285 | 2026-03-25 | 2026-05-11 |

PostgreSQL table size for `retrieval_chunks`:
- total: 75 MB
- heap: 20 MB

Qdrant count by payload `source_scope`:
- case: 10,422 points
- kb: 7,927 points

Observation: Qdrant currently has 431 more `case` points than PostgreSQL `retrieval_chunks` case rows. That is a stale-vector signal, but it is not by itself evidence that destructive GC should start immediately.

## Age Distribution

| age bucket | rows | runs | cases | text chars |
|---|---:|---:|---:|---:|
| < 7 days | 2,089 | 17 | 15 | 429,382 |
| 7-30 days | 1,505 | 248 | 248 | 261,869 |
| 30-60 days | 6,397 | 112 | 75 | 875,488 |

No rows are older than 60 days in the current local dataset.

## Retention Risk Signals

Reference gaps:

| signal | rows |
|---|---:|
| rows with `run_id` not found in `review_runs` | 248 |
| rows with `case_id` not found in `review_cases` | 176 |
| rows missing `case_id` | 72 |
| rows missing `case_version` | 74 |
| rows missing `file_id` | 6,182 |

Run statuses:

| review run status | runs | rows |
|---|---:|---:|
| success | 220 | 9,204 |
| failed | 22 | 283 |
| missing review run | 125 | 248 |
| blocked | 2 | 248 |
| partial_failed | 8 | 8 |

Code dependency notes:
- `retrieve_evidence` indexes case chunks during evidence retrieval through `index_case_chunks`.
- `index_case_chunks` uses `case_id`, `case_version`, and `run_id`, but rows are still searchable by run/case filters depending on caller.
- `case_processing_inspector_service._count_case_chunks` counts by `run_id`, so deleting by only `case_id + case_version` can confuse inspector summaries.

## Decision

Do not implement destructive case chunk GC now.

Why:
- Current local volume is small: 9,991 case rows and a 75 MB total `retrieval_chunks` table.
- The dataset has historical/orphan-like rows, so a naive policy such as "delete failed runs" or "delete old case versions" would be unsafe.
- Qdrant has more case points than PostgreSQL, so PG-only cleanup would leave stale vectors unless Qdrant deletion is designed and verified.
- The current code does not model evidence/audit retention as a first-class reference graph.

## Recommended Next Step

Keep the item Deferred, but add a non-destructive monitoring follow-up:
- Periodically measure `source_scope='case'` row count, Qdrant point count, and missing reference counts.
- Reconsider GC only if case rows or Qdrant points grow materially, or if stale vectors affect retrieval quality/performance.

Activation threshold suggestion:
- `retrieval_chunks` case rows exceed 100k, or
- Qdrant `case` points exceed PostgreSQL case rows by more than 10%, or
- case retrieval latency/quality regression is observed, or
- a production retention policy requires case-data deletion.

Do not do before activation:
- Do not delete by simple age.
- Do not delete by `case_version` alone.
- Do not delete PostgreSQL rows without deleting corresponding Qdrant points.
- Do not delete rows needed by inspector/report/evidence audit flows.
