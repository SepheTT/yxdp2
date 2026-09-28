"""Exclude unreviewed figure text from consumers without the Source QA contract."""
import re


def exclude_figure_text_sql(column: str) -> str:
    """PostgreSQL 16 predicate for both TEXT and JSONB source_ref columns.

    Old projections can have empty or non-JSON refs. Keep that existing prose
    readable, and inspect the exact unit_kind rather than matching text content.
    Column names are internal SQL identifiers, never user input.
    """
    if not re.fullmatch(r"(?:[a-z_]+\.)?source_ref_json", column):
        raise ValueError("invalid_source_ref_column")
    return (
        f"(CASE WHEN pg_input_is_valid(COALESCE({column}::text, ''), 'jsonb') "
        f"THEN {column}::jsonb ->> 'unit_kind' ELSE NULL END) "
        "IS DISTINCT FROM 'figure_node_text'"
    )
