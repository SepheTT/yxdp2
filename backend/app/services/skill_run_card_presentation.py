"""Read-only card projection of the existing authorized formal report."""
from app.services.check_result_completion import is_check_result, writing_table_gap_notice

ACTIVE = {'pending', 'queued', 'running', 'retrying', 'cancelling'}


def present_card(conn, link, detail, *, current_user):
    run_id = detail['run_id']
    href = '/skill-runs/' + run_id
    completion = detail.get('result_completion') or {}
    analysis = detail.get('analysis_result') or {}
    report = analysis.get('patient_record_report_view') or analysis.get('output_object') or {}
    from app.core.database import loads_json
    snapshot = detail.get('skill_version_snapshot') or {}
    output_schema = loads_json(snapshot.get('output_schema_json'), {}) or snapshot.get('output_schema') or {}
    from app.services.result_display import is_check_contract, check_result_summary
    writing = completion.get('record_writing') or {}
    check = not writing and (is_check_result(report) or is_check_contract(output_schema.get('result_contract') or {}))
    failed = detail['status'] == 'failed'
    failure = detail.get('error')
    card = dict(schema='chat_skill_run_card/v1', link_id=link['link_id'], run_id=run_id,
        title=detail.get('capability_name') or '技能运行', status=detail['status'],
        result_kind='check' if check else 'other', counts=None, issues_preview=[],
        progress_label={'pending': '准备中', 'queued': '排队中', 'enqueueing': '排队中', 'running': '运行中',
            'retrying': '重试中', 'cancelling': '正在停止', 'cancel_requested': '正在停止', 'success': '已完成',
            'failed': '运行失败', 'cancelled': '已停止', 'stopped': '已停止'}.get(detail['status'], detail['status']),
        report_href=href, can_export=False, can_cancel=detail['status'] in ACTIVE,
        can_continue=False,
        failure_summary=failure if failed and isinstance(failure, str) else None,
        failure_stage=detail.get('error_stage') if failed else None,
        coverage_note=None,
        # The report page's runAgainHref uses these same attributed skill IDs.
        can_rerun=failed and bool(detail.get('capability_skill_id') or detail.get('primary_skill_id') or detail.get('skill_id')))
    if detail.get('result_status_facts') is not None:
        card['result_status_facts'] = detail['result_status_facts']
    record_batch = analysis.get('batch_check_summary')
    table_batch = analysis.get('table_review_summary')
    if record_batch or table_batch:
        from app.services.skill_result_view_service import batch_rows
        rows, _ = batch_rows(conn, run_id, user_id=current_user.user_id, role=current_user.role)
        completions = [r.get('result_completion') or {} for r in rows]
        card.update(result_kind='check', counts=dict(
            issues=sum(r.get('bucket') == 'problem' for r in rows),
            manual=sum(r.get('bucket') == 'manual' for r in rows),
            unfinished=sum(r.get('bucket') == 'not_finished' for r in rows),
            unit='record' if record_batch else 'object',
            coverage_known=bool(rows) and all(c.get('coverage_known') is True for c in completions)) if detail['status'] == 'success' else None,
            progress_label=f"已处理 {sum(r.get('bucket') != 'running' for r in rows)}/{len(rows)}"
                if detail['status'] == 'success' or detail['status'] in ACTIVE else card['progress_label'],
            can_export=bool(rows), can_continue=bool((record_batch or {}).get('can_continue')))
        if record_batch and record_batch.get('preparation_status', 'ready') != 'ready':
            card.update(can_rerun=False, can_export=False)
        if table_batch and detail['status'] not in ACTIVE:
            from app.services.table_review_service import summary
            card['can_continue'] = bool(summary(conn, run_id, user_id=current_user.user_id).get('can_continue'))
        if detail['status'] == 'success':
            card['issues_preview'] = [dict(title=r.get('summary') or r.get('display') or '问题提示',
                kind='issue' if bucket == 'problem' else 'manual', report_href=href)
                for bucket in ('problem', 'manual') for r in rows if r.get('bucket') == bucket][:2]
            if any(c.get('state') == 'coverage_unknown' for c in completions):
                card['coverage_note'] = '尚无法确认是否全部查完，请查看完整报告。'
        return card
    if check and detail['status'] == 'success':
        summary = check_result_summary(report, completion=completion, result_view=detail.get('result_view'))
        card['counts'] = summary['counts']
        card['coverage_note'] = summary['coverage_note']
        card['issues_preview'] = [dict(item, report_href=href) for item in summary['findings'][:2]]
    if notice := writing_table_gap_notice(writing.get('reading') or {}):
        card['coverage_note'] = notice
        if writing.get('partial_delivery') is True and detail['status'] == 'success':
            card['progress_label'] = completion['label']
    card['can_export'] = bool(detail.get('result_view_source') == 'author')
    return card
