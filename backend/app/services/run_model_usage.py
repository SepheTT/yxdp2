"""Model usage a saved run and its child runs recorded, shown beside trial and formal results."""
from app.core.database import fetch_one


def run_model_usage(conn, run_id: str, *, fetch=fetch_one) -> dict[str, int] | None:
    """Model tokens this run and its child runs recorded in the call audit.

    Authoring help (diagnosis, drafting) is audited under other sources and is
    not part of the run.
    """
    row = fetch(
        conn,
        """
        WITH RECURSIVE tree(run_id) AS (
            SELECT %s::text
            UNION SELECT g.run_id FROM general_runs g JOIN tree ON g.parent_run_id = tree.run_id
        )
        SELECT count(*) AS calls,
               coalesce(sum(prompt_tokens), 0) + coalesce(sum(completion_tokens), 0) AS tokens
        FROM llm_call_audit
        WHERE (run_id IN (SELECT run_id FROM tree)
               AND (source_kind = 'general_run'
                    OR (source_kind = 'unknown' AND source_id = run_id AND task_name = 'generate_report')))
           OR (source_kind = 'general_run' AND run_id IS NULL AND source_id IN (SELECT run_id FROM tree))
        """,
        (run_id,),
    )
    if not row or not row.get('calls'):
        return None
    return {'calls': int(row['calls']), 'tokens': int(row['tokens'])}
