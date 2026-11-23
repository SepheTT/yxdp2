"""Content-free trial progress from durable packet ledgers, never elapsed time."""
from app.core.database import fetch_all, loads_json

LABELS = dict(background_select='正在挑选参考记录', source_read='读取来源', narrative='整理原文要点', classification='整理类别依据', judgement='逐项判断',
              followup='补问缺失项', summarizing='汇总结果')
TERMINAL = {'success', 'failed', 'cancelled'}


def mark_stage(conn, run_id, stage):
    """Called only when the executor actually enters a host preparation step."""
    from app.services.general_run_event_service import append_general_run_event
    append_general_run_event(conn, run_id, event_type='packet_stage', status='running',
                             label=LABELS[stage], payload=dict(stage=stage))
    conn.commit()


def project(row, *, events=(), narrative=(), packets=(), selection=(), classification=()):
    """A read projection, not execution/adoption authority or a percent estimate."""
    snapshot = loads_json(row.get('skill_version_snapshot_json'), {})
    if (snapshot.get('packet_execution') or {}).get('mode') != 'per_check_packet/v2':
        return None
    options = loads_json(row.get('options_json'), {})
    report = loads_json(row.get('output_object_json'), {}) or {}
    final = report.get('execution_mode') == 'per_check_packet/v2'
    terminal = row.get('status') in TERMINAL
    cached = options.get('_packet_v2_preparation') is not None
    last_stage = next((e.get('payload', {}).get('stage') for e in reversed(events)
                       if e.get('payload', {}).get('stage') in LABELS), None)
    # logical_calls is committed BEFORE each HTTP call; 2 means the one allowed
    # missing-item followup was entered, not that a second answer was received.
    rounds = [(p, (loads_json(p.get('attempts_json'), []) or [{}])[-1]) for p in packets]
    sent = [(p, a) for p, a in rounds if (a.get('logical_calls') or 0) > 0]
    followups = [(p, a) for p, a in rounds if (a.get('logical_calls') or 0) >= 2]
    def has_response(attempt, round_index):
        return any(response.get('round') == round_index for response in attempt.get('packet_responses') or [])

    waiting_followup = any(p['status'] == 'running' and not has_response(a, 1) for p, a in followups)
    judgement_received = sum(has_response(a, 0) for _, a in rounds)
    if terminal and row.get('status') != 'success':
        current, label = 'stopped', '本次执行已停止'
    elif final:
        current, label = 'finished', '结果已保存'
    elif terminal:
        current, label = 'stopped', '本次执行已结束'
    elif last_stage == 'summarizing':
        current, label = 'summarizing', LABELS['summarizing']
    elif waiting_followup:
        current, label = 'followup', LABELS['followup']
    elif packets:
        current, label = 'judgement', LABELS['judgement']
    elif cached:
        current, label = 'judgement', '准备逐项判断'
    elif last_stage == 'background_select':
        current, label = 'background_select', LABELS['background_select']
    elif classification or last_stage == 'classification':
        current, label = 'classification', LABELS['classification']
    elif narrative or last_stage == 'narrative':
        current, label = 'narrative', LABELS['narrative']
    elif last_stage == 'source_read':
        current, label = 'source_read', LABELS['source_read']
    else:
        current, label = 'waiting', '等待执行记录'

    def counts(items):
        return dict(total=len(items), completed=sum(p['status'] == 'success' for p in items),
                    failed=sum(p['status'] == 'failed' for p in items),
                    running=sum(p['status'] == 'running' for p in items),
                    pending=sum(p['status'] == 'pending' for p in items))

    stages = []
    reached_source = bool(cached or packets or narrative or last_stage)
    needs_narrative = bool(((options.get('_packet_execution') or {}).get('fact_preparation') or {}).get('columns'))
    # Do not reconstruct a missing historical declaration from today's skill.
    if '_packet_execution' not in options:
        needs_narrative = None
    for code in LABELS:
        if code == 'classification' and not ((options.get('_packet_execution') or {}).get('fact_preparation') or {}).get('classifications'):
            continue
        if code == 'background_select':
            declaration = options.get('_packet_execution',{}).get('background_selection') or {}
            if declaration.get('mode') != 'author_relevant' or not declaration.get('candidate_source_set_refs'):
                continue
        state = 'pending'
        if code == 'background_select':
            if cached or packets or last_stage in ('source_read','narrative','classification','summarizing'):
                state = 'completed'
            elif selection or last_stage == code:
                state = 'running'
        elif code == 'source_read':
            if cached or packets or narrative or classification or last_stage in ('narrative', 'classification', 'summarizing'):
                state = 'completed'
            elif reached_source:
                state = 'running'
        elif code == 'narrative':
            if needs_narrative is False:
                state = 'not_required'
            elif cached or packets or classification or last_stage == 'classification':
                state = 'completed'
            elif narrative or last_stage == 'narrative':
                state = 'running'
        elif code == 'classification':
            if cached or packets:
                state = 'completed'
            elif classification or last_stage == 'classification':
                state = 'running'
        elif code == 'judgement':
            if packets and judgement_received == len(packets):
                state = 'completed'
            elif sent:
                state = 'running'
        elif code == 'followup':
            if followups:
                state = 'completed' if all(has_response(a, 1) for _, a in followups) else 'running'
            elif last_stage == 'summarizing' and packets:
                state = 'not_required'
        elif code == 'summarizing':
            if final and last_stage == code and row.get('status') == 'success':
                state = 'completed'
            elif last_stage == code:
                state = 'running'
        if terminal and state == 'running':
            state = 'stopped'
        item = dict(code=code, label=LABELS[code], state=state)
        if code == 'narrative':
            item['segments'] = counts(narrative) if narrative else None
        if code == 'classification':
            item['segments'] = counts(classification) if classification else None
        if code == 'judgement':
            item['pages'] = counts(packets) if packets else None
            item['response_pages'] = judgement_received
        if code == 'followup':
            item['requested_pages'] = len(followups)
            item['response_pages'] = sum(has_response(a, 1) for _, a in followups)
        stages.append(item)
    return dict(schema_version='packet-progress/v1', stage=current, label=label,
                run_status=row.get('status'), stages=stages,
                result_saved=final,
                completion={k: report['completion'][k] for k in ('status', 'expected_pairs', 'resolved_pairs',
                            'model_pairs', 'host_pairs', 'uncompleted_pairs', 'clinical_manual_pairs')
                            if k in report.get('completion', {})} if final else None,
                basis='persisted_execution_ledger',
                notice='阶段结束表示该步骤已返回；检查完成程度以最终报告为准。')


def read_progress(conn, row):
    """Caller must first pass the existing preview owner and bound-source ACL."""
    snapshot = loads_json(row.get('skill_version_snapshot_json'), {})
    if (snapshot.get('packet_execution') or {}).get('mode') != 'per_check_packet/v2':
        return None
    # JSON projections keep raw messages/responses out of this polling read.
    events = fetch_all(conn, '''SELECT payload_json FROM general_run_events
        WHERE run_id=%s AND event_type='packet_stage' ORDER BY seq''', (row['run_id'],))
    items = fetch_all(conn, '''SELECT profile,status,
        CASE WHEN profile='narrative_prepare/v1'
          THEN frozen_input_json::jsonb->'segment'->>'preparation_kind' END AS preparation_kind,
        CASE WHEN profile='per_check_packet/v2' THEN jsonb_build_array(jsonb_build_object(
            'logical_calls',attempts_json::jsonb->-1->'logical_calls','packet_responses',
            (SELECT jsonb_agg(jsonb_build_object('round',r->'round'))
             FROM jsonb_array_elements(COALESCE(attempts_json::jsonb->-1->'packet_responses','[]'::jsonb)) r))) END AS attempts_json
        FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND
          ((profile='per_check_packet/v2' AND iteration_node_id='check_packets') OR
           (profile='narrative_prepare/v1' AND iteration_node_id LIKE 'prepare:%%'))''', (row['run_id'],))
    return project(row, events=[dict(payload=loads_json(e['payload_json'], {})) for e in events],
                   narrative=[p for p in items if p['profile'] == 'narrative_prepare/v1' and p.get('preparation_kind') not in ('background_select/v1','classification_prepare/v1')],
                   selection=[p for p in items if p.get('preparation_kind') == 'background_select/v1'],
                   classification=[p for p in items if p.get('preparation_kind') == 'classification_prepare/v1'],
                   packets=[p for p in items if p['profile'] == 'per_check_packet/v2'])
