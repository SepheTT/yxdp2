"""Host-only medication iteration on the workflow_v2 ledger and dispatcher.

Children use the same exact skill, domain readers and common result exit. The
parent adopts signed decisions; it neither lends receipts nor judges medicine.
"""

from app.services.general_run_persistence import (
    execute_run_write as execute,
    fetch_one_run_write as fetch_one,
)

from copy import deepcopy
import uuid

from app.core.database import fetch_all, loads_json, dumps_json, get_conn, utc_now_iso
from app.services.check_items_contract import (
    PER_OBJECT_MARKER, MARKER, digest, validate_snapshot, validate_saved, render, ItemIdentityError,
)
from app.services.material_blocks.skill_input import config
from app.services import workflow_v2_iteration_store as store
from app.services.workflow_item_dispatch import ItemTask, dispatch_items, remaining_budget

PROFILE = 'record_per_object/v1'
NODE = 'check_medication_objects'
MAX_OBJECTS = 300
WAVE_SIZE = 50
CONCURRENCY = 3


def dispatch_concurrency(frozen):
    # Recovery honors the admitted run's policy, including old q=1 snapshots.
    return frozen['concurrency'] if frozen else CONCURRENCY


def object_waves(items):
    """Only a scheduling window; the frozen coverage denominator stays whole."""
    for offset in range(0, len(items), WAVE_SIZE):
        yield items[offset:offset + WAVE_SIZE]


def dispatch_object_waves(items, **kwargs):
    for wave in object_waves(items):
        dispatch_items(wave, **kwargs)


def admit_objects(object_ids, *, run_id=None):
    if len(object_ids) <= MAX_OBJECTS:
        return
    from app.services.runtime_limit_visibility import safe_hit as hit
    exc = ItemIdentityError('record_object_capacity_exceeded')
    exc.partial_trace = dict(limit_hits=[hit('record_object_capacity_exceeded',
        phase='admission', effective_value=MAX_OBJECTS, used=0, attempted=len(object_ids),
        measurement='actual', source='platform_default', effect='incomplete',
        owner=dict(run_id=run_id), unfinished=[dict(kind='not_started', known=True,
            expected=len(object_ids), delivered=0, remaining=len(object_ids),
            scope_ref=dict(object_ids=list(object_ids)))])])
    raise exc


def enabled(version):
    return config(version).get('record_reading_contract') == PER_OBJECT_MARKER


def child_scope(conn, run_id):
    if conn is None:
        return None
    row = fetch_one(conn, '''SELECT * FROM workflow_v2_iteration_items
        WHERE child_run_id=%s AND profile=%s AND iteration_node_id=%s''', (run_id, PROFILE, NODE))
    if row is None:
        return None
    frozen = loads_json(row['frozen_input_json'], {})
    validate_snapshot(frozen['snapshot'])
    child = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    parent = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (row['parent_run_id'],))
    if (not child or not parent or child['parent_run_id'] != parent['run_id']
            or row['item_key'] != frozen['object']['entry_id']
            or frozen['snapshot']['run_id'] != parent['run_id']
            or frozen['snapshot']['skill_version_id'] != parent['skill_version_id']
            or any(child[k] != parent[k] for k in ('skill_id', 'skill_version_id', 'user_id', 'run_purpose'))
            or child['inputs_json'] != parent['inputs_json']
            or child['skill_version_snapshot_json'] != parent['skill_version_snapshot_json']):
        raise ItemIdentityError('record_object_scope_invalid')
    from app.services.patient_record_run_context import start_run_context, SNAPSHOT_KEYS
    pc, _, _ = start_run_context(conn, parent['run_id'])
    cc, _, _ = start_run_context(conn, run_id)
    if any(pc.get(k) != cc.get(k) for k in SNAPSHOT_KEYS if k != 'general_run_id'):
        raise ItemIdentityError('record_object_context_invalid')
    obj = next((o for o in frozen['snapshot']['objects'] if o['object_id'] == row['item_key']), None)
    if (obj is None or obj['sources'] != frozen['object'].get('sources')
            or obj['name'] != frozen['object'].get('name')
            or obj['source_role'] != frozen['object'].get('source_role')):
        raise ItemIdentityError('record_object_snapshot_mismatch')
    return {**frozen, 'attempts': loads_json(row['attempts_json'], []), 'item': row}


def load_child(conn, run_id):
    scope = child_scope(conn, run_id)
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR NO KEY UPDATE', (run_id,))
    if row and row.get('cancel_requested_at'):
        from app.services.general_run_lifecycle_service import GeneralRunCancelled
        raise GeneralRunCancelled('record_object_child_cancelled')
    if not scope or not row or row['status'] != 'queued':
        raise ItemIdentityError('record_object_child_not_queued')
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s FOR SHARE',
                        (row['skill_id'], row['skill_version_id']))
    from app.services.patient_record_publish_service import version_fingerprint
    if not version or not enabled(version) or version_fingerprint(version) != scope['content_hash']:
        raise ItemIdentityError('record_object_skill_version_drift')
    return row, dict(version)


def clone_child(conn, parent, item):
    # Admission owns one transaction; partial child/binding/ledger writes must
    # roll back together without poisoning subsequent object admissions.
    conn.commit()
    try:
        return _clone_child(conn, parent, item)
    except BaseException:
        conn.rollback()
        raise


def _clone_child(conn, parent, item):
    """Clone the host freeze, including trial purpose, without rebinding live inputs."""
    live = fetch_one(conn, 'SELECT status,cancel_requested_at FROM general_runs WHERE run_id=%s FOR NO KEY UPDATE',
                     (parent['run_id'],))
    if not live or live['status'] in ('failed', 'cancelled') or live.get('cancel_requested_at'):
        raise InterruptedError('record_object_parent_stopped')
    identity = str(uuid.uuid4())
    columns = ('skill_id', 'skill_version_id', 'user_id', 'engine_profile', 'input_text',
        'input_files_json', 'inputs_json', 'options_json', 'skill_snapshot_json',
        'skill_version_snapshot_json', 'runtime_mode', 'execution_protocol',
        'bound_files_snapshot_json', 'caller_is_admin', 'file_role_context_snapshot',
        'department_id', 'visibility_scope', 'run_purpose')
    execute(conn, f'''INSERT INTO general_runs(run_id,status,created_at,parent_run_id,{','.join(columns)})
        SELECT %s,'queued',%s,run_id,{','.join(columns)} FROM general_runs WHERE run_id=%s''',
        (identity, utc_now_iso(), parent['run_id']))
    execute(conn, "UPDATE general_runs SET options_json=(COALESCE(options_json,'{}')::jsonb - '_cancel_source')::text WHERE run_id=%s", (identity,))
    binding = fetch_one(conn, 'SELECT * FROM encounter_run_bindings WHERE run_id=%s', (parent['run_id'],))
    context = loads_json(binding['context_json'], {})
    context['general_run_id'] = identity
    execute(conn, '''INSERT INTO encounter_run_bindings(run_id,encounter_id,version_id,context_json,created_at)
        VALUES(%s,%s,%s,%s,%s)''', (identity, binding['encounter_id'], binding['version_id'], dumps_json(context), utc_now_iso()))
    item = store.update_table(conn, item, status='running', retry=True, commit=False)
    execute(conn, '''UPDATE workflow_v2_iteration_items SET child_run_id=%s
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s AND attempt=%s''',
        (identity, item['parent_run_id'], NODE, item['item_index'], item['attempt']))
    # Attempt identity stays durable even after a retry replaces child_run_id.
    history = loads_json(item['attempts_json'], [])
    history[-1].update(child_run_id=identity, started_at=utc_now_iso())
    execute(conn, '''UPDATE workflow_v2_iteration_items SET attempts_json=%s
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s''',
        (dumps_json(history), item['parent_run_id'], NODE, item['item_index']))
    conn.commit()
    return fetch_one(conn, '''SELECT * FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s''', (parent['run_id'], NODE, item['item_index']))


def cancel_items(conn, run_id, *, reason):
    """Queued children have no terminal writer; live children keep theirs."""
    for item in store.items(conn, run_id):
        if item.get('profile') != PROFILE or item['status'] not in ('pending', 'running'):
            continue
        if item['child_run_id']:
            # Admission can commit after the cascade's descendant query. The
            # ledger is the second source of registered children to stop.
            execute(conn, '''UPDATE general_runs SET cancel_requested_at=COALESCE(cancel_requested_at,%s)
                WHERE run_id=%s AND status IN ('queued','running')''',
                (utc_now_iso(), item['child_run_id']))
            child = fetch_one(conn, '''UPDATE general_runs SET status='cancelled',
                cancel_requested_at=COALESCE(cancel_requested_at,%s),ended_at=%s,
                error_text=COALESCE(error_text,%s)
                WHERE run_id=%s AND status='queued' RETURNING run_id''',
                (utc_now_iso(), utc_now_iso(), reason, item['child_run_id']))
            if child:
                from app.services.general_run_event_service import append_general_run_event
                append_general_run_event(conn, child['run_id'], event_type='run_progress',
                    status='cancelled', label='已取消', detail=reason)
            child = fetch_one(conn, 'SELECT status FROM general_runs WHERE run_id=%s', (item['child_run_id'],))
            if child and child['status'] in ('queued', 'running'):
                continue
        # The shared ledger has pending/running/success/failed states. The
        # cancel reason distinguishes stopped work without a schema change.
        live = fetch_one(conn, '''SELECT * FROM workflow_v2_iteration_items
            WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s FOR UPDATE''',
            (item['parent_run_id'], NODE, item['item_index']))
        if (live and live['status'] in ('pending', 'running') and live['attempt'] == item['attempt']
                and live['child_run_id'] == item['child_run_id']):
            store.update_table(conn, live, status='failed', error_code=reason, commit=False)


def finish_terminal_run(conn, run_id):
    """Called by terminal writers, including a late cooperative child stop."""
    row = fetch_one(conn, 'SELECT status,parent_run_id,skill_version_snapshot_json FROM general_runs WHERE run_id=%s', (run_id,))
    if not row or row['status'] not in ('success', 'failed', 'cancelled'):
        return
    snapshot = loads_json(row.get('skill_version_snapshot_json'), {})
    if (snapshot.get('_material_plan_snapshot') or {}).get('record_reading_contract') != PER_OBJECT_MARKER:
        return
    from app.services.general_run_lifecycle_service import request_cancel_cascade
    if row['status'] in ('failed', 'cancelled'):
        request_cancel_cascade(conn, run_id, reason='record_object_parent_'+row['status'])
    if row.get('parent_run_id'):
        parent = fetch_one(conn, 'SELECT status,cancel_requested_at FROM general_runs WHERE run_id=%s', (row['parent_run_id'],))
        if parent and (parent['status'] in ('failed', 'cancelled') or parent.get('cancel_requested_at')):
            cancel_items(conn, row['parent_run_id'], reason='record_object_parent_stopped')


def execute_child(run_id):
    from app.services.general_task_service import run_skill_sync
    with get_conn() as conn, store.executor_lock(conn, run_id) as free:
        if not free:
            raise ItemIdentityError('record_object_child_already_running')
        from app.services.general_run_lifecycle_service import GeneralRunCancelled
        try:
            return run_skill_sync(conn, skill_id='', version={}, input_text='',
                lifecycle_enforcement='allow_non_active', run_purpose='studio_eval',
                frozen_record_object_run_id=run_id)
        except Exception as exc:
            # run_skill_sync can fail before claim, or its own failure writer
            # can fail on an aborted transaction. This executor is now exiting:
            # unlike a live timed-out worker, it must leave a durable terminal.
            conn.rollback()
            status = 'cancelled' if isinstance(exc, GeneralRunCancelled) else 'failed'
            stage = getattr(exc, 'error_stage', 'execution')
            execute(conn, '''UPDATE general_runs SET status=%s,ended_at=%s,error_text=%s,error_stage=%s
                WHERE run_id=%s AND status IN ('queued','running')''',
                (status,utc_now_iso(),str(exc)[:500],stage,run_id))
            conn.commit()
            finish_terminal_run(conn,run_id)
            conn.commit()
            if isinstance(exc, GeneralRunCancelled):
                return None
            raise


def adopt(conn, parent_snapshot, item):
    """Validate persisted ownership, exact version/input and the one-object denominator."""
    child = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (item['child_run_id'],))
    scope = child_scope(conn, item['child_run_id'])
    if scope is None or scope['snapshot'] != parent_snapshot or child['status'] != 'success':
        raise ItemIdentityError('record_object_child_not_adoptable')
    from app.services.common_result_exit_service import adopt_child_result
    result = adopt_child_result(dict(output=child['output'], output_object=loads_json(child['output_object_json'], None),
        trace=loads_json(child['agent_trace_json'], {})), run_id=child['run_id'],
        version_id=parent_snapshot['skill_version_id'], original_input=loads_json(child['inputs_json'], {}), check_input=True)
    report = result['output_object']
    expected = deepcopy(parent_snapshot)
    expected['object_ids'] = [item['item_key']]
    expected['objects'] = [o for o in expected['objects'] if o['object_id'] == item['item_key']]
    expected['run_id'] = child['run_id']
    expected['snapshot_hash'] = digest({k:v for k,v in expected.items() if k != 'snapshot_hash'})
    validate_saved(report, snapshot=expected)
    if any(b.get('origin_run_id') != child['run_id'] for i in report['items'] for b in i['basis']):
        raise ItemIdentityError('record_object_child_basis_owner_invalid')
    projected = reauthorize_child(conn, child, result)
    if projected is not None:
        result['reauthorized_report'] = projected
    return result


def reauthorize_child(conn, child, result):
    """Reuse source owners for current ACL/content; never re-match clinical prose."""
    from app.services.knowledge_source_projection_service import HostReceiptRegistry, SourceReceipt, SCOPE_SKILL_KB
    from app.services.tool_runtime.document_delivery import DocumentDelivery
    from app.services.patient_record_run_context import start_run_context
    from app.services.check_items_contract import authorize_source, authorize_saved_sources, CODES
    from app.services.material_blocks.supplements import PRIVATE_KEY
    trace = result['trace']
    registry = HostReceiptRegistry(request_id=child['run_id'],scope=SCOPE_SKILL_KB,run_id=child['run_id'])
    registry.windowed_delivery = True
    private = (loads_json(child.get('trace_json'), {}) or {}).get(PRIVATE_KEY, {})
    registry.restore_delivery_windows(private.get('document_delivery_snapshot') or trace['document_delivery_snapshot'])
    from app.services.skill_rule_basis_service import restore_rule_snapshot
    restore_rule_snapshot(registry, result['output_object'].get('coverage_snapshot', {}).get('local_rule_snapshot'))
    delivery = DocumentDelivery(registry,None,[])
    context, _, _ = start_run_context(conn,child['run_id'])
    public_keys = set(SourceReceipt(source_ref='x',registry_id='x',document_id='x',document_name='x',
        locator_kind='chunk',usage='citation',runtime_owner='tool_runtime',chunk_id='x').to_public())
    checked = {}
    for row in result['output_object']['items']:
        for basis in row['basis']:
            ref = basis['source_ref']
            if ref in checked:
                continue
            window = registry.delivery_windows.get(ref)
            if not window:
                raise ItemIdentityError('record_object_saved_window_missing')
            source = window['source']
            if source.get('source_kind') not in ('record','supplement','skill_rule'):
                keys = public_keys | ({'retrieval_tier','lifecycle_identity','lifecycle_hash'}
                                      if 'retrieval_tier' in source else set())
                if 'delivery_window' in source:
                    keys.add('delivery_window')
                # Window staging labels KB material as "reference"; the public
                # receipt's signed source_kind remains "kb".
                registry.restore_public({**{k:source[k] for k in keys}, 'source_kind':'kb'})
            checked[ref] = authorize_source(source,ref,registry=registry,run_id=child['run_id'],
                context=context,conn=conn,delivery=delivery)
    if not any(checked.values()):
        return None
    # Keep the historical child seal; project current eligibility for the parent.
    # Never overwrite or re-seal the child's persisted report.
    from types import SimpleNamespace
    report = deepcopy(result['output_object'])
    acc = SimpleNamespace(run_id=child['run_id'], registry=registry,
        item_input=SimpleNamespace(context=context,conn=conn,delivery=delivery),
        item_snapshot=report['coverage_snapshot'],
        item_rows={(i['object_id'],i['check_id']):i for i in report['items']},
        item_findings={(f['object_id'],f['check_id']):f for f in report['evidence_floor']['findings']})
    authorize_saved_sources(acc, checked=checked)
    report['items'] = list(acc.item_rows.values())
    report['evidence_floor'].update(findings=list(acc.item_findings.values()),
        needs_manual=any(i['gap_reasons'] for i in report['items']))
    resolved = sum(i['conclusion_code'] in ('issue','no_concern','not_applicable','out_of_scope')
                   and i['evidence_floor_verdict'] == '已核对依据' for i in report['items'])
    report['completion'].update(resolved_pairs=resolved,
        status='complete' if resolved == len(report['items']) else 'partial' if resolved else 'not_completed',
        counts={code:sum(i['conclusion_code']==code for i in report['items']) for code in CODES})
    validate_saved(report)
    return report


def aggregate(snapshot, results, gaps, *, called_objects=0, scope_decisions=None):
    """Adopt child floors verbatim; host missing rows cannot count as model work."""
    from app.services.evidence_floor_service import qualify_item
    validate_snapshot(snapshot)
    checks = {c['check_id']:c for c in snapshot['checks']}
    rows, findings, missing = [], [], []
    submitted = 0
    for obj in snapshot['objects']:
        oid = obj['object_id']
        scope = (scope_decisions or {}).get(oid)
        child = results.get(oid)
        if scope and scope['decision'] == 'out_of_scope':
            rows.extend(deepcopy(scope['items']))
            findings.extend(deepcopy(scope['findings']))
        elif child:
            report = validate_saved(child.get('reauthorized_report',child['output_object']))
            coverage = report['coverage_snapshot']
            if (coverage['object_ids'] != [oid] or coverage['check_ids'] != snapshot['check_ids']
                    or coverage['checks'] != snapshot['checks'] or coverage['skill_version_id'] != snapshot['skill_version_id']
                    or coverage['objects'] != [obj] or coverage['encounter_ref'] != snapshot['encounter_ref']
                    or coverage['object_generation'] != snapshot['object_generation']):
                raise ItemIdentityError('record_object_aggregate_scope_invalid')
            submitted += report['completion']['model_submitted_pairs']
            rows.extend(deepcopy(report['items']))
            findings.extend(deepcopy(report['evidence_floor']['findings']))
            missing.extend(deepcopy(report['completion']['missing_items']))
        else:
            for cid in snapshot['check_ids']:
                code = gaps.get(oid, 'object_not_started')
                from app.services.runtime_limits import stop_label
                draft = dict(object_id=oid, check_id=cid, conclusion_code='not_checked', conclusion='未检查',
                    reason='【未检查】'+stop_label(code)+'；该对象尚无可核对的保存结果', recommendation='核对缺口后重试该对象')
                row, finding = qualify_item(draft, checks[cid], [], extra_gaps=[code])
                row.update(origin='host_missing',object_name=obj.get('name') or oid,
                    object_source_role=obj.get('source_role'),check_label=checks[cid]['label'])
                rows.append(row); findings.append(finding); missing.append(dict(object_id=oid,check_id=cid))
    resolved = sum(i['conclusion_code'] in ('issue','no_concern','not_applicable','out_of_scope') and not i['gap_reasons'] for i in rows)
    for item in rows:
        item['completion_state'] = ('not_checked' if item['conclusion_code']=='not_checked' else
            'manual_required' if item['conclusion_code']=='manual_required' or item['gap_reasons'] else 'done')
    floor = dict(schema_version='evidence_floor/v1',findings=findings,needs_manual=any(i['gap_reasons'] for i in rows))
    completion = dict(status='complete' if resolved == len(rows) else 'partial' if resolved else 'not_completed',
        expected_pairs=len(rows),addressed_pairs=len(rows),resolved_pairs=resolved,model_submitted_pairs=submitted,
        host_missing_pairs=len(missing),missing_items=missing,stop_reason=None,rejected_rows=[],
        counts={code:sum(i['conclusion_code']==code for i in rows) for code in
            ('issue','no_concern','manual_required','not_checked','not_applicable','out_of_scope')},notice='无对象' if not rows else '')
    from app.services.result_display import display_for
    report = dict(schema_version='check_items/v1',display=display_for(snapshot),record_reading_contract=MARKER,
        execution_mode=PROFILE,encounter_ref=deepcopy(snapshot['encounter_ref']),coverage_snapshot=deepcopy(snapshot),
        items=rows,completion=completion,clinical_review_status='pending_pharmacist_review',evidence_floor=deepcopy(floor),
        object_execution=dict(expected_objects=len(snapshot['object_ids']),called_objects=called_objects,
            sealed_objects=len(results),gaps=deepcopy(gaps)))
    if scope_decisions is not None:
        report['object_scope'] = dict(mode='scope_first/v1', decisions=[deepcopy(scope_decisions[oid]) for oid in snapshot['object_ids']],
            excluded_objects=sum(d['decision']=='out_of_scope' for d in scope_decisions.values()))
        completion.update(scope_excluded_objects=sum(d['decision']=='out_of_scope' for d in scope_decisions.values()),
            uncertain_objects=sum(d['decision']=='uncertain' for d in scope_decisions.values()),host_scope_pairs=sum(i['origin']=='host_scope' for i in rows),
            assessed_pairs=sum(i['origin']=='model' and i['conclusion_code'] in ('issue','no_concern') for i in rows),
            scope_checked_pairs=sum(i['origin']=='host_scope' for i in rows))
        if rows and completion['host_scope_pairs']==len(rows):
            report['overall_verdict']='本技能无范围内对象'
    validate_saved(report, snapshot=snapshot)
    return dict(output=render(report),output_object=report,trace=dict(evidence_floor=floor,
        check_items_snapshot=deepcopy(snapshot),patient_record_report=dict(step='check_items_contract',status='success')),
        status='success',warnings=[],patient_record_report_active=True,evidence_floor_active=True,
        verification_status='needs_manual' if floor['needs_manual'] else 'verified')


def started_object_count(conn, items, *, return_ids=False):
    """Admission is not execution: count a durable start in any object attempt."""
    attempts = [[a['child_run_id'] for a in loads_json(item['attempts_json'], [])
                 if a.get('child_run_id')] for item in items]
    ids = list({child for children in attempts for child in children})
    if not ids:
        return [] if return_ids else 0
    started = {row['run_id'] for row in fetch_all(conn,
        'SELECT run_id FROM general_runs WHERE run_id=ANY(%s) AND started_at IS NOT NULL', (ids,))}
    indices = [index for index, children in enumerate(attempts) if any(child in started for child in children)]
    return [items[index]['item_key'] for index in indices] if return_ids else len(indices)


def run(record_input, accumulator, version, *, original_input, progress=lambda **kw:None, scope_call=None, scope_kwargs=None):
    conn, run_id = record_input.conn, record_input.run_id
    snapshot = accumulator.item_snapshot
    admit_objects(snapshot['object_ids'], run_id=run_id)
    from app.services.patient_record_publish_service import version_fingerprint
    from app.services.patient_record_run_context import revalidate
    from app.services.common_result_exit_service import seal_submission
    with store.executor_lock(conn, run_id) as free:
        if not free:
            raise ItemIdentityError('record_object_parent_already_running')
        parent = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
        content_hash = version_fingerprint(fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (parent['skill_version_id'],)))
        launch_snapshot = loads_json(parent['skill_version_snapshot_json'], {})
        if launch_snapshot.get('encounter_trial_content_hash') != content_hash:
            raise ItemIdentityError('record_object_launch_version_drift')
        rows = [r for r in store.items(conn, run_id) if r['profile'] == PROFILE]
        if not rows:
            for i, oid in enumerate(snapshot['object_ids']):
                obj = deepcopy(record_input.delivery.expected[oid])
                groups = set(obj.get('groups') or [])
                related = [s for other in record_input.delivery.expected.values()
                    if other['entry_id'] != oid and groups.intersection(other.get('groups') or [])
                    for s in other.get('sources', [])]
                frozen = dict(item_key=oid,object=obj,related_sources=deepcopy(related),
                    snapshot=deepcopy(snapshot),content_hash=content_hash,
                    parent_started_at=parent['started_at'] or utc_now_iso(),
                    runtime_limits=deepcopy(getattr(getattr(record_input, 'loop_budget', None), 'frozen_limits', None)))
                store.insert_table(conn,run_id,i,frozen,profile=PROFILE,iteration_node_id=NODE)
            conn.commit()
            rows = [r for r in store.items(conn, run_id) if r['profile'] == PROFILE]
        if [r['item_key'] for r in rows] != snapshot['object_ids'] or any(
                loads_json(r['frozen_input_json'], {})['snapshot'] != snapshot or
                loads_json(r['frozen_input_json'], {})['content_hash'] != content_hash for r in rows):
            raise ItemIdentityError('record_object_parent_snapshot_changed')
        first_frozen = loads_json(rows[0]['frozen_input_json'], {}) if rows else {}
        frozen_limits = first_frozen.get('runtime_limits')
        seconds = frozen_limits['item_seconds'] if frozen_limits else record_input.plan['limits']['max_run_seconds']
        started = loads_json(rows[0]['frozen_input_json'], {})['parent_started_at'] if rows else utc_now_iso()
        results, gaps, limit_hits = {}, {}, []
        def authority():
            revalidate(conn,record_input.context)
            from app.services.patient_record_run_context import load_user
            if parent['run_purpose'] == 'studio_eval' and load_user(conn,parent['user_id']).role != 'admin':
                raise ItemIdentityError('record_object_admin_trial_required')
            current = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (parent['skill_version_id'],))
            if not current or version_fingerprint(current) != content_hash:
                raise ItemIdentityError('record_object_skill_version_drift')
        def check():
            authority()
            live = fetch_one(conn, 'SELECT cancel_requested_at FROM general_runs WHERE run_id=%s', (run_id,))
            if live.get('cancel_requested_at'):
                raise InterruptedError('record_object_cancelled')
            parent_seconds = frozen_limits['T'] if frozen_limits else seconds * max(1,len(rows))
            parent_remaining = remaining_budget(parent_seconds, started)
            deadline = launch_snapshot.get('_runtime_limits', {}).get('parent_deadline_at')
            if deadline:
                from datetime import datetime, timezone
                parent_remaining = min(parent_remaining,(datetime.fromisoformat(deadline.replace('Z','+00:00'))-datetime.now(timezone.utc)).total_seconds())
            if parent_remaining <= 0:
                from app.services.runtime_limit_visibility import safe_hit as hit
                # Absolute parent deadlines can be tighter than the frozen T;
                # without a duration for that deadline the effective value is unknown.
                entry = hit('record_object_parent_budget_exhausted', phase='assess',
                    effective_value=None if deadline else parent_seconds,
                    source='unknown' if deadline else 'frozen' if frozen_limits else 'skill_declared',
                    origin='platform_default' if frozen_limits else 'unknown',
                    owner=dict(run_id=run_id), effect='incomplete' if len(results) < len(snapshot['object_ids']) else 'complete_before_stop',
                    constraints=[dict(key='T', value=parent_seconds,
                        source='frozen' if frozen_limits else 'skill_declared')],
                    unfinished=[dict(kind='unsubmitted', known=True,
                        scope_ref=dict(object_ids=[oid for oid in snapshot['object_ids'] if oid not in results]),
                        remaining=sum(oid not in results for oid in snapshot['object_ids']))])
                limit_hits.append(entry)
                raise TimeoutError('record_object_parent_budget_exhausted')
        def failed(item, exc, *, task=None):
            if task is not None and task.future is not None and not task.future.done():
                # Observation/control failed while an executor is still live.
                # It retains its terminal writer; fail the controller instead.
                raise exc
            # The parent owns its own authority checks. A child's stage/code is
            # never proof that the parent's frozen identity has been invalidated.
            conn.rollback()
            authority()
            live = fetch_one(conn, '''SELECT * FROM workflow_v2_iteration_items
                WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s''',
                (run_id, NODE, item['item_index']))
            # This callback is reached only after the executor has exited or an
            # admission/adoption failed, never for a live timed-out executor.
            code = getattr(exc, 'error_code', None) or getattr(exc, 'code', None) or 'workflow_item_failed'
            reason = '该对象检查失败，可核对后重试；其他对象继续检查。'
            if live['child_run_id']:
                if task is not None and task.future is None:
                    child = fetch_one(conn, 'SELECT status FROM general_runs WHERE run_id=%s', (live['child_run_id'],))
                    if child and child['status'] in ('queued','running'):
                        raise exc  # recovered live executor still owns termination
                execute(conn, '''UPDATE general_runs SET status='failed',ended_at=%s,
                    error_text=%s,error_stage='execution'
                    WHERE run_id=%s AND status IN ('queued','running')''',
                    (utc_now_iso(), str(exc)[:500], live['child_run_id']))
            store.update_table(conn, live, status='failed', error_code=code, safe_reason=reason)
            results.pop(live['item_key'], None)
            gaps[live['item_key']] = code
        scope_decisions = None
        if loads_json(parent.get('options_json'),{}).get('_object_scope') is not None:
            from app.services import per_object_scope_service as scopes
            if scope_call is None:
                raise ItemIdentityError('object_scope_executor_unavailable')
            scope_decisions = scopes.run(record_input,snapshot,parent,content_hash=content_hash,
                check=check,call_model=scope_call,kwargs=scope_kwargs or {})
        excluded={oid for oid,d in (scope_decisions or {}).items() if d['decision']=='out_of_scope'}
        # Recovery adopts successes even after budget expiry; corrupt children
        # remain local gaps and never lend their receipts to the parent.
        for item in rows:
            if item['child_run_id']:
                child = fetch_one(conn,'SELECT status FROM general_runs WHERE run_id=%s',(item['child_run_id'],))
                if child and child['status'] == 'success':
                    try:
                        results[item['item_key']] = adopt(conn,snapshot,item)
                    except Exception as exc:
                        failed(item, exc)
        def cancelled(task, timeout):
            execute(conn, '''UPDATE general_runs SET cancel_requested_at=COALESCE(cancel_requested_at,%s)
                WHERE run_id=%s AND status IN ('queued','running')''', (utc_now_iso(),task.data['child_run_id']))
            conn.commit()
            gaps[task.data['item_key']] = 'object_timeout' if timeout else 'object_cancelled'
        def start(item, pool):
            item = fetch_one(conn, '''SELECT * FROM workflow_v2_iteration_items
                WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s''',
                (run_id, NODE, item['item_index']))
            if item['child_run_id']:
                child = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (item['child_run_id'],))
                if child['status'] == 'success' and item['item_key'] in results:
                    if item['status'] != 'success':
                        store.update_table(conn,item,status='success',result=results[item['item_key']])
                    return None
                if child['status'] in ('queued','running'):
                    future = None
                    if child['status'] == 'queued' and not child.get('cancel_requested_at'):
                        with get_conn() as lc, store.executor_lock(lc,child['run_id']) as free_child:
                            if free_child:
                                future = pool.submit(execute_child,child['run_id'])
                    return ItemTask(item['item_key'],item,future)  # observe; never duplicate live children
                with get_conn() as lock_conn, store.executor_lock(lock_conn, item['child_run_id']) as stopped:
                    if not stopped:
                        gaps[item['item_key']] = 'object_child_still_running'
                        return None
            item = clone_child(conn,parent,item)
            progress(event_type='record_object_started',status='running',label='正在逐药检查',payload=dict(object_id=item['item_key'],child_run_id=item['child_run_id']))
            return ItemTask(item['item_key'],item,pool.submit(execute_child,item['child_run_id']))
        def observe(task, stopping):
            item = task.data
            current = fetch_one(conn, '''SELECT * FROM workflow_v2_iteration_items
                WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s''',
                (item['parent_run_id'], NODE, item['item_index']))
            if current['status'] != 'running':
                return True  # cancellation/another terminal writer already closed it
            child = fetch_one(conn,'SELECT * FROM general_runs WHERE run_id=%s',(item['child_run_id'],))
            if child['status'] in ('queued','running'):
                if task.future is not None and task.future.done():
                    # The shared dispatcher persists even an unknown preclaim
                    # executor failure as this object's failure.
                    task.future.result()
                return False
            if task.future is not None and not task.future.done():
                return False  # terminal write may precede release of the child executor lock
            if child['status'] == 'success':
                result = adopt(conn,snapshot,item)
                results[item['item_key']] = result
                store.update_table(conn,item,status='success',result=result)
            else:
                error = child.get('error_text') or 'object_'+child['status']
                gaps[item['item_key']] = error
                store.update_table(conn,item,status='failed',error_code=error,
                    safe_reason='该对象检查失败，可核对后重试；其他对象继续检查。')
            return True
        status = 'success'
        try:
            dispatch_object_waves([r for r in rows if r['item_key'] not in excluded],
                concurrency=dispatch_concurrency(frozen_limits),start=start,observe=observe,cancel=cancelled,check=check,
                timeout_seconds=seconds,grace_seconds=1,on_item_error=failed)
        except (InterruptedError,TimeoutError) as exc:
            status = 'cancelled' if isinstance(exc,InterruptedError) else 'success'
            for oid in snapshot['object_ids']:
                if oid not in results:
                    gaps.setdefault(oid,str(exc))
        authority()
        latest = [r for r in store.items(conn,run_id) if r['profile']==PROFILE]
        # Recheck all source owners at the final parent boundary after siblings finish.
        for item in latest:
            if item['item_key'] in results:
                try:
                    results[item['item_key']] = adopt(conn,snapshot,item)
                except Exception as exc:
                    failed(item, exc)
        latest = [r for r in store.items(conn,run_id) if r['profile']==PROFILE]
        started_ids = started_object_count(conn, latest, return_ids=True)
        called = len(started_ids)
        if scope_decisions is not None:
            # Completed ledger batches only: reauthorize actual parent sources after sibling execution.
            scope_decisions = scopes.run(record_input,snapshot,parent,content_hash=content_hash,
                check=check,call_model=scope_call,kwargs=scope_kwargs or {})
        result = aggregate(snapshot,results,gaps,called_objects=called,scope_decisions=scope_decisions)
        if limit_hits:
            result['trace']['limit_hits'] = limit_hits
        result['output_object']['object_execution']['not_started_objects'] = [
            oid for oid in snapshot['object_ids'] if oid not in started_ids and oid not in excluded]
        if scope_decisions is not None:
            result['trace']['document_delivery_snapshot'] = record_input.registry.export_delivery_windows()
            result['output_object']['object_scope']['delivery_snapshot_hash'] = digest(result['trace']['document_delivery_snapshot'])
            result['output_object']['object_scope']['call_usage'] = scopes.usage(conn,run_id)
            result['output'] = render(result['output_object'])
        final_version = fetch_one(conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(parent['skill_version_id'],))
        if not final_version or version_fingerprint(final_version) != content_hash:
            raise ItemIdentityError('record_object_skill_version_drift')
        final_parent = fetch_one(conn,'SELECT cancel_requested_at FROM general_runs WHERE run_id=%s',(run_id,))
        result['status'] = 'cancelled' if final_parent.get('cancel_requested_at') else status
        result['trace']['object_iteration'] = [dict(object_id=r['item_key'],child_run_id=r['child_run_id'],
            status=r['status'],attempt=r['attempt'],error_code=r['error_code'],safe_reason=r['safe_reason']) for r in latest]
        result['trace']['reference_revalidation'] = [dict(object_id=oid,
            rejected_citations=[r for i in child['reauthorized_report']['items'] for r in i['rejected_citations']])
            for oid,child in results.items() if 'reauthorized_report' in child]
        return seal_submission(result,run_id=run_id,version=version,original_input=original_input)


def real_trial_audits(conn, parent):
    """A model-free parent must prove real child calls, never mint a parent audit."""
    from app.services.patient_record_models import SKILL_RUN_TASK
    expected_model = (loads_json(parent.get('skill_version_snapshot_json'), {}) or {}).get('_runtime_limits', {}).get('model_name')
    report = loads_json(parent.get('output_object_json'), {})
    validate_saved(report)
    rows = [r for r in store.items(conn,parent['run_id']) if r['profile']==PROFILE]
    if not rows or [r['item_key'] for r in rows] != report['coverage_snapshot']['object_ids']:
        return False
    for item in rows:
        if any(i.get('origin')=='host_scope' for i in report['items'] if i['object_id']==item['item_key']):
            from app.services.per_object_scope_service import PROFILE as scope_profile, NODE as scope_node
            batches=store.profile_items(conn,parent['run_id'],profile=scope_profile,node=scope_node)
            from app.services.per_object_scope_service import saved_batch
            signed={b['item_key']:saved_batch(b) for b in batches if b['status']=='success'}
            batch=next((b for b in batches if b['status']=='success' and any(
                d.get('object_id')==item['item_key'] and d.get('decision')=='out_of_scope'
                for d in signed[b['item_key']]['submission']['output_object']['qualified_decisions'].values())),None)
            if batch is None:
                return False
            audit=fetch_one(conn,'''SELECT audit_call_id FROM llm_call_audit WHERE run_id=%s AND task_name=%s
                AND (%s::text IS NULL OR model_name=%s) AND source_kind='general_run' AND source_id=%s AND generation_params_json->'audit_metadata'->>'batch_id'=%s
                AND generation_params_json->'audit_metadata'->>'segment_index'=%s
                AND generation_params_json->'audit_metadata'->>'stage'='object_scope'
                AND status_code BETWEEN 200 AND 299 AND error_kind IS NULL AND request_hash IS NOT NULL LIMIT 1''',
                (parent['run_id'],SKILL_RUN_TASK,expected_model,expected_model,parent['run_id'],batch['item_key'],str(batch['item_index'])))
            if not audit:
                return False
            continue
        if not item['child_run_id'] or child_scope(conn,item['child_run_id'])['snapshot'] != report['coverage_snapshot']:
            return False
        audit = fetch_one(conn, '''SELECT audit_call_id FROM llm_call_audit
            WHERE run_id=%s AND task_name=%s AND (%s::text IS NULL OR model_name=%s)
            AND source_kind='general_run' AND source_id=%s
            AND status_code BETWEEN 200 AND 299 AND error_kind IS NULL
            AND request_hash IS NOT NULL LIMIT 1''',
            (item['child_run_id'],SKILL_RUN_TASK,expected_model,expected_model,item['child_run_id']))
        if not audit:
            return False
    return True


def is_parent(conn, run_id):
    row = fetch_one(conn,'SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(run_id,))
    snapshot = loads_json((row or {}).get('skill_version_snapshot_json'), {})
    return (snapshot.get('_material_plan_snapshot') or {}).get('record_reading_contract') == PER_OBJECT_MARKER


def continue_parent(conn, run_id, *, user_id):
    """Existing /continue surface queues the original parent without changing its freeze."""
    from fastapi import HTTPException
    from app.services import general_task_service as tasks
    from app.services.patient_record_run_context import load_user, start_run_context
    from app.services.patient_record_publish_service import version_fingerprint
    from app.services.batch_check_service import recently_active
    tasks._ensure_skill_runs_create_accept()
    actor = load_user(conn,user_id)
    row = fetch_one(conn,'SELECT * FROM general_runs WHERE run_id=%s',(run_id,))
    if not row or not is_parent(conn,run_id):
        raise HTTPException(404,'RECORD_OBJECT_PARENT_REQUIRED')
    if row['user_id'] != actor.user_id and actor.role != 'admin':
        raise HTTPException(403,'RECORD_OBJECT_PARENT_ACCESS_DENIED')
    original_actor = load_user(conn,row['user_id'])
    if row['run_purpose'] == 'studio_eval' and original_actor.role != 'admin':
        raise HTTPException(403,'RECORD_OBJECT_ADMIN_TRIAL_REQUIRED')
    start_run_context(conn,run_id)
    version = fetch_one(conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(row['skill_version_id'],))
    expected_hash = loads_json(row['skill_version_snapshot_json'], {}).get('encounter_trial_content_hash')
    if not version or not enabled(version) or not expected_hash or version_fingerprint(version) != expected_hash:
        raise HTTPException(409,'RECORD_OBJECT_FREEZE_DRIFT')
    conn.commit()
    with store.executor_lock(conn,run_id) as free:
        row = fetch_one(conn,'SELECT * FROM general_runs WHERE run_id=%s FOR NO KEY UPDATE',(run_id,))
        if not free or row['status'] == 'queued' or (row['status']=='running' and recently_active(row)):
            conn.commit()
            return dict(run_id=run_id,status=row['status'],executor_active=True)
        # Authority/freeze were revalidated above. Historical error_stage can
        # have been inherited from a child; it must not prohibit object retry.
        items = [r for r in store.items(conn,run_id) if r['profile']==PROFILE]
        if row['status']=='success' and items and all(r['status']=='success' for r in items):
            for item in items:
                adopt(conn,loads_json(item['frozen_input_json'], {})['snapshot'],item)
            conn.commit()
            return dict(run_id=run_id,status='success',executor_active=False)
        execute(conn,"""UPDATE general_runs SET status='queued',cancel_requested_at=NULL,
            ended_at=NULL,error_text=NULL,error_stage=NULL WHERE run_id=%s""",(run_id,))
        conn.commit()
        inputs = loads_json(row['inputs_json'], {})
        payload = dict(skill_id=row['skill_id'],input_text=inputs.get('input_text') or row['input_text'],
            input_files=loads_json(row['input_files_json'], []),options=loads_json(row['options_json'], {}))
    conn.commit()
    try:
        tasks._EXECUTOR.submit(tasks._run_task,run_id,payload,dict(version))
    except Exception:
        execute(conn,"UPDATE general_runs SET status='failed',error_text='executor submit failed' WHERE run_id=%s AND status='queued'",(run_id,))
        conn.commit()
        raise
    return dict(run_id=run_id,status='queued',executor_active=False)
