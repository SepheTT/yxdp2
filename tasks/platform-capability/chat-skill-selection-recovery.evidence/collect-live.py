import json
from pathlib import Path
from datetime import datetime
import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings

OUT = Path(__file__).resolve().parent
with psycopg.connect(get_settings().pg_dsn, row_factory=dict_row, options='-c default_transaction_read_only=on') as conn:
    for index, schema in [(1, 'agent_runtime_skillselect_20261011d'), (2, 'agent_runtime_skillselect_20261011e')]:
        sid = json.loads((OUT / f'live-{index}-submitted.json').read_text())['session_id']
        turn = conn.execute("SELECT state,runtime_run_id,error_code,created_at,updated_at,dispatch_context_json->>'answer_mode' AS answer_mode FROM chat_agent_turns WHERE chat_session_id=%s ORDER BY created_at DESC LIMIT 1", (sid,)).fetchone()
        run = turn['runtime_run_id']
        host = conn.execute('SELECT state,current_round,runtime_session_id,created_at,updated_at,terminal_at FROM agent_host_runs WHERE runtime_run_id=%s', (run,)).fetchone()
        tools = conn.execute('SELECT i.tool_name,i.args_json,r.status,r.result_json FROM domain_tool_invocations i LEFT JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=%s ORDER BY i.created_at', (run,)).fetchall()
        messages = conn.execute("SELECT content,artifact_json FROM chat_messages WHERE session_id=%s AND role='assistant' AND message_type='text' ORDER BY seq", (sid,)).fetchall()
        receipts = conn.execute('SELECT completion_kind,qualified,failure_codes FROM completion_receipts WHERE run_id=%s ORDER BY created_at', (run,)).fetchall()
        entries = conn.execute('SELECT payload FROM ' + schema + ".agent_entries WHERE session_id=%s AND entry_type='message' ORDER BY seq", (host['runtime_session_id'],)).fetchall()
        audits = conn.execute('SELECT task_name,model_name,status_code,error_kind,elapsed_ms FROM llm_call_audit WHERE run_id=%s ORDER BY created_at', (run,)).fetchall()
        additional = conn.execute("SELECT count(*) AS count FROM llm_call_audit WHERE source_kind='chat_session' AND source_id=%s AND (run_id IS NULL OR run_id<>%s)", (sid, run)).fetchone()['count']
        sequence = []; errors = []
        for row in entries:
            msg = row['payload'].get('message') or row['payload']
            if msg.get('role') == 'assistant':
                sequence.extend({'name': v.get('name'), 'arguments': v.get('arguments')} for v in msg.get('content') or [] if v.get('type') == 'toolCall')
            if msg.get('role') == 'toolResult' and msg.get('isError'):
                errors.append({'tool': msg.get('toolName'), 'content': msg.get('content')})
        candidates = []
        for row in tools:
            result = row.get('result_json') or {}
            if isinstance(result.get('selection'), dict): candidates.extend(result['selection'].get('candidates') or [])
        answer = messages[-1]['content'] if messages else ''
        def dt(value):
            return value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        duration = (dt(host['terminal_at'] or host['updated_at']) - dt(host['created_at'])).total_seconds()
        result = {
            'case': index, 'session_id': sid, 'run_id': run, 'schema': schema,
            'state': turn['state'], 'error_code': turn['error_code'], 'answer_mode': turn['answer_mode'],
            'seconds': duration, 'timing_basis': 'persisted agent_host_runs.created_at to terminal_at; not client wall time',
            'host': host, 'tool_sequence': sequence, 'local_validation_errors': errors,
            'domain_tools': [{'name': r['tool_name'], 'status': r['status'], 'content_source_type': type((r.get('args_json') or {}).get('content_source')).__name__} for r in tools],
            'selection_candidates': [{'skill_id': c.get('skill_id'), 'skill_version_id': c.get('skill_version_id'), 'action': c.get('action'), 'content_source': c.get('content_source'), 'original_request_chars': len((c.get('handoff_context') or {}).get('original_request') or '')} for c in candidates],
            'selection_prompt': bool(candidates) or '\u8bf7\u9009\u62e9' in answer,
            'capability_run': any(r['tool_name'] == 'run_skill' for r in tools),
            'source_quote_called': any(r['tool_name'] == 'document_source_quote' for r in tools),
            'empty_source_reply': '\u672a\u53d6\u5f97\u5408\u683c\u539f\u6587\u7247\u6bb5' in answer,
            'answer': answer, 'completion_receipts': receipts, 'model_calls': len(audits), 'model_audit': audits,
            'session_additional_model_calls': additional,
        }
        (OUT / f'live-{index}.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        print(json.dumps({k: result[k] for k in ['case', 'state', 'error_code', 'seconds', 'selection_prompt', 'capability_run', 'source_quote_called', 'empty_source_reply', 'model_calls']}, ensure_ascii=False))
        print('tool_sequence', [s['name'] for s in sequence])
