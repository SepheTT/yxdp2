"""Normal expiry/cancel semantics for exact test-owned jobs; never claim/dispatch."""
import os
from pathlib import Path
import sys
import json
from dataclasses import replace
from contextlib import ExitStack
from unittest.mock import patch
import re
sys.path.insert(0, str(Path.cwd() / 'backend'))
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from app.core.config import get_settings
from app.services.agent_runtime_async_tool_service import request_async_tool_cancel

OUT = Path(__file__).resolve().parent
settings = get_settings()
results = []
runs = [json.loads((OUT / ('deep-' + case + '-result.json')).read_text())['run_id'] for case in ('L05', 'L06', 'L07')]
with psycopg.connect(settings.pg_dsn, row_factory=dict_row) as conn:
    schemas = [r['nspname'] for r in conn.execute("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'agent_runtime_rti_20261013_%'").fetchall()]
    for schema in schemas:
        if not re.fullmatch(r'agent_runtime_rti_20261013_[ab]_[a-f0-9]{8}', schema): continue
        if not conn.execute('SELECT to_regclass(%s) AS relation', (schema + '.agent_operation_index',)).fetchone()['relation']: continue
        own = conn.execute(sql.SQL('SELECT run_id FROM {}.agent_operation_index WHERE run_id=ANY(%s)').format(sql.Identifier(schema)), (runs,)).fetchall()
        if not own: continue
        ids = [r['run_id'] for r in own]
        pending = conn.execute('''SELECT invocation.invocation_id,invocation.deadline_at
            FROM domain_tool_jobs job JOIN domain_tool_invocations invocation USING(invocation_id)
            WHERE invocation.run_id=ANY(%s) AND job.state IN ('accepted','running')
              AND invocation.deadline_at < now()''', (ids,)).fetchall()
        scoped = replace(settings, agent_runtime_pg_schema=schema)
        with ExitStack() as stack:
            for module in ('agent_runtime_job_ownership_service', 'agent_tool_causal_order_service'):
                stack.enter_context(patch('app.services.' + module + '.get_settings', return_value=scoped))
            for row in pending:
                result = request_async_tool_cancel(conn, invocation_id=str(row['invocation_id']))
                results.append({'expiry_settled': result.get('status') == 'terminal', 'cancel_requested': result.get('cancel_requested')})
        conn.commit()
        states = conn.execute('''SELECT job.state,count(*) AS count FROM domain_tool_jobs job
            JOIN domain_tool_invocations invocation USING(invocation_id)
            WHERE invocation.run_id=ANY(%s) GROUP BY job.state ORDER BY job.state''', (ids,)).fetchall()
        remaining = sum(r['count'] for r in states if r['state'] not in ('terminal','suspended_manual'))
        if remaining == 0:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
            conn.commit()
        results.append({'retained_instance_domain_states': states, 'remaining_nonterminal': remaining, 'schema_dropped': remaining == 0})
(OUT / 'expired-own-job-cleanup.json').write_text(json.dumps(results, indent=2) + '\n')
print('exact owned expiry/cancel cleanup:', results)
