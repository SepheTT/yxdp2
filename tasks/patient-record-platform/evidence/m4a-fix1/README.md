# M4-A fact extraction fix 1

- Scope: compact short-reference extraction, per-task output caps, truncation bisection, invalid table mapping semantic fallback. No live model calls in this evidence pack.
- Work manifest: unchanged. A split occurs only during `advance`; the original atom IDs and final per-atom receipts remain the publication coverage contract.
- Extract cap: 8000 output tokens. For the maximum 80-atom window, budget approximately 80 compact fact entries × 90 output tokens = 7200, plus about 800 tokens for status lists and JSON structure. Sparse/no-fact windows are much smaller. A window that still exceeds this cap bisects adaptively.
- Table-map cap: 3000 output tokens. A wide map of roughly 20 series × 100 tokens = 2000, plus 1000 for column declarations and JSON structure. The observed eight-column, two-series diagnosis map is far smaller.
- Detection: `finish_reason=length` takes precedence. If finish reason is absent, completion tokens at the task cap or unparseable structured arguments imply `MODEL_OUTPUT_TRUNCATED`. A reported `stop` with malformed JSON is a regular step failure.
- Invalid mapping: nonadjacent combined columns, out-of-range indices, unassigned columns and schema-invalid maps cache an invalid sentinel by signature. Each nonempty data row is extracted semantically; accepted facts are `needs_review` with `TABLE_MAPPING_INVALID` recorded. A truncated mapping is not cached and its rows enter adaptive semantic extraction.
- `test-first` shows the requested regressions before implementation. `patient-record-final.txt` and `backend-full.txt` are the final offline runs. `baseline-comparison.json` compares named failures against the supplied pre-M1 baseline.
