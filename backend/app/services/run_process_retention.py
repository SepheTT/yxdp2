"""Opt-in process expiry. Never delete runs, results, evidence, or seals."""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone

from app.core.database import fetch_all, fetch_one, execute, dumps_json, loads_json, utc_now_iso
from app.services.system_settings_service import _read_setting, _write_setting
from app.services import workflow_v2_iteration_store as store, packet_storage
from app.services.general_run_persistence import execute_run_write, project_completion

SETTING = 'run_process_retention'
NOTICE = '过程明细已按保留期清理，结论和引用仍可查看'
REPLAY_REASON = '过程明细已按保留期清理，无法补跑失败项或按原输入继续，请整次重跑。'
TERMINAL = ('success', 'succeeded', 'done', 'failed', 'error', 'cancelled', 'blocked', 'partial_failed', 'stopped')
# Explicit process fields only. Unknown fields, evidence and coverage survive.
TRACE_PROCESS = ('steps', 'messages', 'llm_messages', 'raw_messages')
REFERENCES = (
    ('batch_reports', 'parent_run_id'), ('patient_record_report_drafts', 'run_id'),
    ('record_narrative_preparations', 'owner_run_id'),
    ('skill_versions', 'last_dryrun_run_id'), ('library_saved_artifacts', 'run_id'),
    ('session_artifacts', 'source_run_id'), ('chat_skill_run_links', 'run_id'),
    ('result_edits', 'run_id'), ('scheduled_tasks', 'current_run_id'), ('scheduled_tasks', 'last_run_id'),
)


def settings(conn):
    value = _read_setting(conn, SETTING) or {}
    return dict(enabled=value.get('enabled') is True, days=value.get('days', 90),
        exclude_run_ids=value.get('exclude_run_ids', []))


def save_settings(conn, *, enabled, days, exclude_run_ids, updated_by):
    if not isinstance(enabled, bool) or isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 36500:
        raise ValueError('保留天数须为 1 至 36500 的整数。')
    if not isinstance(exclude_run_ids, list) or any(not isinstance(v, str) or not v.strip() or len(v) > 200 for v in exclude_run_ids):
        raise ValueError('排除清单须为运行编号列表。')
    value = dict(enabled=enabled, days=days, exclude_run_ids=sorted(set(exclude_run_ids)))
    _write_setting(conn, SETTING, value, updated_by=updated_by)
    conn.commit()
    return value


def require_process_input(row):
    if row.get('process_cleared_at'):
        raise ValueError(REPLAY_REASON)


def lock_reference_run(conn, run_id, *, needs_process=True):
    """Non-FK reference writers serialize with expiry before publishing a pin."""
    row = fetch_one(conn, 'SELECT process_cleared_at FROM general_runs WHERE run_id=%s FOR SHARE', (run_id,))
    if row and needs_process:
        require_process_input(row)
    return row


def compact_trace(value):
    if not isinstance(value, dict):
        return value
    clean = {k: v for k, v in value.items() if k not in TRACE_PROCESS}
    # These host receipts are permanent completion/capacity evidence, not
    # replay history. Existing readers consume their values and list order.
    receipts = [s for s in value.get('steps') or [] if isinstance(s, dict) and (
        s.get('step') in ('record_loop_budget', 'findings_complete_submit', 'tool_loop_stop')
        or s.get('tool') in ('tool_loop_finalize', 'table_output_truncated')
        or any(k in s for k in ('limit_hits', 'retrieval_meta', 'routing_trace'))
        or (s.get('error_code') or s.get('code')) in (
            'workflow_node_timeout', 'workflow_run_budget_exceeded', 'workflow_execution_limit_exceeded'))]
    if receipts:
        clean['steps'] = receipts
    for key in ('agent_trace', 'workflow_trace'):
        if key in clean:
            clean[key] = compact_trace(clean[key])
    if isinstance(clean.get('nodes'), list):
        clean['nodes'] = [{k: v for k, v in node.items() if k != 'resume_outputs'} if isinstance(node, dict) else node
            for node in clean['nodes']]
    return clean


def compact_item_input(value, profile):
    if profile == 'per_check_packet/v2':
        return {'process_cleared': True}
    # Preserve table labels, original rows/cell provenance and gaps. Other
    # profiles have different evidence contracts; unknown payloads stay intact.
    return {k: v for k, v in value.items() if k not in ('request', 'preparation', 'windows', 'frozen', '_packet_shared')}


def compact_attempt_relations(history):
    kept = []
    for attempt in history:
        entry = {k: attempt[k] for k in ('attempt', 'child_run_id', 'previous_child_run_id') if attempt.get(k) is not None}
        previous = attempt.get('previous_result') or {}
        if (previous.get('child_run') or {}).get('run_id'):
            entry['previous_result'] = {'child_run': {'run_id': previous['child_run']['run_id']}}
        if any(k in entry for k in ('child_run_id', 'previous_child_run_id', 'previous_result')):
            kept.append(entry)
    return kept


def related_runs(conn, run_id):
    # Historical retry children keep general_runs.parent_run_id. The ledger's
    # current child edge also handles old entries that lack that parent link.
    return [r['run_id'] for r in fetch_all(conn, '''WITH RECURSIVE edges(a,b) AS (
        SELECT parent_run_id,run_id FROM general_runs WHERE parent_run_id IS NOT NULL
        UNION SELECT parent_run_id,child_run_id FROM workflow_v2_iteration_items WHERE child_run_id IS NOT NULL
        UNION SELECT i.parent_run_id,j.id FROM workflow_v2_iteration_items i
        CROSS JOIN LATERAL (
            SELECT i.result_json::jsonb#>>'{child_run,run_id}' AS id
            UNION SELECT i.result_json::jsonb#>>'{result,child_run_id}'
            UNION SELECT h->>'child_run_id' FROM jsonb_array_elements(i.attempts_json::jsonb) h
            UNION SELECT h->>'previous_child_run_id' FROM jsonb_array_elements(i.attempts_json::jsonb) h
            UNION SELECT h#>>'{previous_result,child_run,run_id}' FROM jsonb_array_elements(i.attempts_json::jsonb) h
        ) j WHERE i.profile NOT IN ('per_check_packet/v1','per_check_packet/v2','narrative_prepare/v1') AND j.id IS NOT NULL
    ), family(run_id) AS (
        SELECT %s::text UNION SELECT CASE WHEN e.a=f.run_id THEN e.b ELSE e.a END
        FROM family f JOIN edges e ON e.a=f.run_id OR e.b=f.run_id
    ) SELECT run_id FROM family ORDER BY run_id''', (run_id,))]


def protected(conn, ids, exclusions):
    if set(ids) & set(exclusions):
        return True
    for table, column in REFERENCES:
        if fetch_one(conn, f'SELECT 1 AS found FROM {table} WHERE {column}=ANY(%s) LIMIT 1', (ids,)):
            return True
    if fetch_one(conn, """SELECT 1 AS found FROM authoring_examples WHERE source_run_id=ANY(%s)
        AND NOT (input_json ? 'workspace_review') LIMIT 1""", (ids,)):
        return True
    # Old JSON-only children are protected conservatively. Never expand and
    # delete arbitrary JSON subtrees: the ledger is retained, not migrated here.
    if fetch_one(conn, '''SELECT 1 AS found FROM workflow_v2_iteration_items
        WHERE parent_run_id=ANY(%s) AND status IN ('pending','running') LIMIT 1''', (ids,)):
        return True
    return False


def _clear_run(conn, row):
    from app.services.check_items_contract import digest
    from app.services.common_result_exit_service import verify_submission
    rid = row['run_id']
    options = loads_json(row.get('options_json'), {})
    options.pop('_packet_v2_preparation', None)
    compacted = dict(options_json=dumps_json(options), **{
        c: dumps_json(compact_trace(loads_json(row.get(c), None))) if row.get(c) else None
        for c in ('trace_json', 'agent_trace_json', 'workflow_trace_json')})
    before, after = project_completion(row), project_completion({**row, **compacted})
    if before != after or any((p[2].get('runtime_limits_error') or {}).get('code') ==
            'completion_projection_failed' for p in (before, after)):
        raise ValueError('process_expiry_changes_completion')
    items = fetch_all(conn, 'SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s FOR UPDATE', (rid,))
    shared = packet_storage.expand_shared(row, conn=conn)
    expanded = []
    for item in items:
        full = packet_storage.hydrate_row(conn, item, shared)
        result = loads_json(full.get('result_json'), None)
        if item['profile'] == 'per_check_packet/v2':
            # First answers available only in checkpoints must not disappear.
            if not row.get('output_object_json') and (result or loads_json(item['attempts_json'], [])):
                raise ValueError('packet_result_not_materialized')
            if result and result.get('submission'):
                from app.services.per_check_packet_service import packet_seal_input
                resource = loads_json(full['frozen_input_json'], {})
                if (not verify_submission(result['submission'], run_id=rid, version_id=row['skill_version_id'],
                        original_input=packet_seal_input(full, resource), check_input=True)
                        or result['submission']['output_object']['delivery_hash'] != digest(result.get('delivery'))):
                    raise ValueError('packet_result_seal_invalid')
        expanded.append((full, result))
    # All permanent results are expanded and their original seals verified BEFORE
    # any referenced process target is removed; no resealing or result mutation.
    permanent = packet_storage.evidence_payload(shared['windows'],
        physical_windows=shared.get('physical_windows')) if shared else None
    for item, result in expanded:
        frozen = compact_item_input(loads_json(item['frozen_input_json'], {}), item['profile'])
        relations = compact_attempt_relations(loads_json(item['attempts_json'], []))
        if item['profile'] == 'per_check_packet/v2':
            # Legacy rows have no run-level owner yet. Adopt their original
            # windows once, without rewriting their result or original seal.
            if permanent is None:
                permanent = packet_storage.evidence_payload(loads_json(item['frozen_input_json'], {})['windows'])
            result = packet_storage.pack_permanent_result(result, permanent['windows'])
        execute(conn, '''UPDATE workflow_v2_iteration_items SET frozen_input_json=%s,attempts_json=%s,result_json=%s
            WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s''',
            (dumps_json(frozen) if item['frozen_input_json'] is not None else None,
             dumps_json(relations), dumps_json(result) if result is not None else None, rid, item['iteration_node_id'], item['item_index']))
    execute_run_write(conn, '''UPDATE general_runs SET packet_shared_json=%s,options_json=%s,
        trace_json=%s,agent_trace_json=%s,workflow_trace_json=%s,process_cleared_at=%s WHERE run_id=%s''',
        (dumps_json(permanent) if permanent else None, compacted['options_json'],
         *[compacted[c] for c in ('trace_json', 'agent_trace_json', 'workflow_trace_json')], utc_now_iso(), rid))
    persisted = fetch_one(conn, '''SELECT completion_state,limit_codes,completion_summary_json
        FROM general_runs WHERE run_id=%s''', (rid,))
    if not persisted or (persisted['completion_state'], persisted['limit_codes'],
            loads_json(persisted['completion_summary_json'], None)) != before:
        raise ValueError('process_expiry_changes_persisted_completion')
    # Full QA context includes directory in SNAPSHOT_KEYS; citation revalidation
    # needs byte-for-byte equivalent content. Retain context and returned sources.
    for qa in fetch_all(conn, 'SELECT qa_run_id,state_json FROM patient_record_qa_runs WHERE general_run_id=%s FOR UPDATE', (rid,)):
        state = loads_json(qa['state_json'], {})
        for key in ('recent', 'source_qa_context'):
            state.pop(key, None)
        execute(conn, 'UPDATE patient_record_qa_runs SET state_json=%s WHERE qa_run_id=%s', (dumps_json(state), qa['qa_run_id']))


def _clear_chat_qa_batch(conn, cutoff, batch_size, exclusions):
    # Chat QA has no general_runs row. Its context is still citation authority;
    # only these two terminal-state replay fields are disposable. The original
    # result and returned-source receipts remain untouched.
    rows = fetch_all(conn, '''SELECT qa_run_id,state_json FROM patient_record_qa_runs
        WHERE general_run_id IS NULL AND created_at<%s
        AND state_json::jsonb->>'status'=ANY(%s)
        AND NOT (state_json::jsonb ? 'process_cleared_at')
        AND NOT (qa_run_id=ANY(%s)) ORDER BY created_at,qa_run_id LIMIT %s FOR UPDATE SKIP LOCKED''',
        (cutoff, ['complete','partial_minor','partial','insufficient','failed','cancelled'], list(exclusions), batch_size))
    for row in rows:
        state = loads_json(row['state_json'], {})
        for key in ('recent', 'source_qa_context'):
            state.pop(key, None)
        state['process_cleared_at'] = utc_now_iso()
        execute(conn, 'UPDATE patient_record_qa_runs SET state_json=%s WHERE qa_run_id=%s', (dumps_json(state), row['qa_run_id']))
    return len(rows)


def purge_process_data(conn, *, batch_size=10, max_batches=20, exclude_run_ids=(), now=None):
    """Bounded daily work; off means no writes. Each run commits independently.

    Uses the executor advisory lock and short row locks, never a table lock.
    A malformed/unverifiable result skips the whole run, without partial cleanup.
    """
    totals = dict(cleared=0, qa_cleared=0, skipped=0, examined=0, enabled=False, errors={})
    config = settings(conn)
    if not config['enabled']:
        return totals
    totals['enabled'] = True
    clock = now or datetime.now(timezone.utc)
    position = _read_setting(conn, SETTING + '_cursor') or {}
    cursor = (position.get('age', ''), position.get('run_id', ''))
    for _ in range(max_batches):
        config = settings(conn)  # Hot disable/duration change, including during a sweep.
        if not config['enabled']:
            break
        cutoff = (clock - timedelta(days=config['days'])).isoformat()
        candidates = fetch_all(conn, '''SELECT run_id,COALESCE(ended_at,created_at) AS age FROM general_runs
            WHERE process_cleared_at IS NULL AND status=ANY(%s) AND COALESCE(ended_at,created_at)<%s
            AND (COALESCE(ended_at,created_at),run_id)>(%s,%s)
            ORDER BY COALESCE(ended_at,created_at),run_id LIMIT %s''', (list(TERMINAL), cutoff, *cursor, batch_size))
        conn.commit()
        if not candidates:
            _write_setting(conn, SETTING + '_cursor', {}, updated_by='retention')
            conn.commit()
            break
        for candidate in candidates:
            cursor = (candidate['age'], candidate['run_id'])
            totals['examined'] += 1
            try:
                execute(conn, "SET LOCAL statement_timeout='5s'")
                ids = related_runs(conn, candidate['run_id'])
                with ExitStack() as locks:
                    if not all(locks.enter_context(store.executor_lock(conn, rid)) for rid in ids):
                        conn.rollback(); totals['skipped'] += 1; continue
                    execute(conn, "SET LOCAL lock_timeout='250ms'")
                    execute(conn, "SET LOCAL statement_timeout='5s'")
                    family = fetch_all(conn, 'SELECT * FROM general_runs WHERE run_id=ANY(%s) ORDER BY run_id FOR UPDATE SKIP LOCKED', (ids,))
                    config = settings(conn)
                    live_cutoff = (clock - timedelta(days=config['days'])).isoformat()
                    target = next((r for r in family if r['run_id'] == candidate['run_id']), None)
                    if (not config['enabled'] or len(family) != len(ids) or not target or target.get('process_cleared_at')
                            or any(r['status'] not in TERMINAL for r in family)
                            or (target.get('ended_at') or target['created_at']) >= live_cutoff
                            or protected(conn, ids, [*exclude_run_ids, *config['exclude_run_ids']])):
                        conn.rollback(); totals['skipped'] += 1; continue
                    _clear_run(conn, target)
                    conn.commit()
                    totals['cleared'] += 1
            except Exception as exc:
                conn.rollback()
                totals['skipped'] += 1
                name = type(exc).__name__  # Never log provider/source content.
                totals['errors'][name] = totals['errors'].get(name, 0) + 1
        # Protected old rows must not starve later eligible rows on every day.
        # The cursor belongs to the cleaner, never to protected run metadata.
        _write_setting(conn, SETTING + '_cursor', dict(age=cursor[0], run_id=cursor[1]), updated_by='retention')
        conn.commit()
    for _ in range(max_batches):
        config = settings(conn)
        if not config['enabled']:
            break
        cutoff = (clock - timedelta(days=config['days'])).isoformat()
        execute(conn, "SET LOCAL lock_timeout='250ms'")
        execute(conn, "SET LOCAL statement_timeout='5s'")
        count = _clear_chat_qa_batch(conn, cutoff, batch_size, [*exclude_run_ids, *config['exclude_run_ids']])
        conn.commit()
        totals['qa_cleared'] += count
        if count < batch_size:
            break
    return totals
