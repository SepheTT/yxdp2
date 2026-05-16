from __future__ import annotations

INTERNAL_RESULT_PROJECTION_DENYLIST = frozenset(
    {
        "general_run_id",
        "review_run_id",
        "run_id",
        "case_id",
        "file_id",
        "storage_key",
        "stored_path",
        "internal_error",
    }
)
