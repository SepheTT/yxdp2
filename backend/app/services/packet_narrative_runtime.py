"""Preparation phase of the packet executor, using its ledger/transport/budget.

One advisory lock per immutable preparation identity, with a unique PG index.
No provider client, retries, parallel pool, or alternate fee owner lives here.
"""
from contextlib import contextmanager
from copy import deepcopy
import time
from uuid import uuid4

from app.core.database import fetch_one, execute, loads_json, dumps_json, utc_now_iso
from app.services.check_items_contract import ItemIdentityError, digest
from app.services import workflow_v2_iteration_store as store
from app.services import packet_narrative_preparation as narrative
from app.services.packet_capacity import PacketBudget
from app.services.packet_v2_contract import extraction_snapshot
from app.services.common_result_exit_service import seal_submission, verify_submission
from app.services.tool_loop_budget import ToolLoopBudgetExceeded
from app.services.packet_v2_transport import PacketRunStopped, fatal_reason, latch_stop


def seal(value, *, run_id, version_id, original_input):
    submission = dict(output='',output_object=deepcopy(value),trace={})
    seal_submission(submission,run_id=run_id,version=dict(skill_version_id=version_id),original_input=original_input)
    return dict(submission=submission,run_id=run_id,version_id=version_id)


def unseal(saved, original_input, *, version_id):
    if not saved or saved.get('version_id') != version_id or not verify_submission(saved.get('submission',{}),
            run_id=saved.get('run_id'),version_id=version_id,original_input=original_input,check_input=True):
        raise ItemIdentityError('narrative_checkpoint_seal_invalid')
    return deepcopy(saved['submission']['output_object'])


def replay_checkpoint(segment, checkpoint, original_input, *, version_id):
    """Reprocess only a signed response to the identical delivered request."""
    raw = unseal(checkpoint,original_input,version_id=version_id)
    if raw['request'] != segment['request'] or raw.get('delivered_messages_hash') != digest(segment['request']['messages']):
        raise ItemIdentityError('narrative_response_request_changed')
    from app.services import packet_material_selection as selection
    adapter = selection if segment.get('preparation_kind') == selection.KIND else narrative
    return adapter.process(segment,raw['response'])


@contextmanager
def preparation_lock(conn, key, check):
    # Shared with the executor's session-lock mechanism; not an expiring lease.
    while True:
        check()
        with store.executor_lock(conn,'narrative:'+key) as free:
            conn.commit()
            if free:
                yield
                return
        time.sleep(.05)


def bind_source(record_input, fact, sources):
    """Revalidate current bytes; reissue a domain receipt only across read tails."""
    return source_binder(record_input,sources)(fact)


def source_binder(record_input, sources):
    """One authorized immutable input batch; current receipts, zero sent flags.

    Rechecking the same snapshot file for each recovered quote is unnecessary:
    the existing authority gate runs again before EVERY actual model send and
    at adoption. This closure grants no send/adoption authority on its own.
    """
    from app.services import patient_record_run_context as contexts
    contexts.revalidate(record_input.conn,record_input.context)
    grouped, physical = {}, {}
    for source in sources:
        grouped.setdefault(digest(narrative.source_identity(source['source'])),[]).append(source)
    for unit in narrative.coalesce(sources):
        physical.setdefault(digest(unit['source_identity']),[]).append(unit)
    return lambda fact:_bind_verified_source(record_input,fact,grouped,physical)


def _bind_verified_source(record_input, fact, grouped, physical):
    from app.services import patient_record_run_context as contexts, patient_record_qa_evidence as evidence
    context, conn = record_input.context, record_input.conn
    identity = fact['source_identity']
    key = digest(identity)
    current = grouped.get(key,[])
    # Prove the requested exact span from current authorized reader returns.
    valid = next((u for u in physical.get(key,[]) if u['start'] <= fact['start'] < fact['end'] <= u['end'] and
        u['text'][fact['start']-u['start']:fact['end']-u['start']] == fact['text']),None)
    if not valid:
        raise ItemIdentityError('narrative_cached_source_changed_or_revoked')
    for material in current:
        source = material['source']
        if source['start'] <= fact['start'] < fact['end'] <= source['end']:
            return dict(deepcopy(source), start=fact['start'],end=fact['end'])
    # A full sentence can cross the bound reader's 12K continuation boundary.
    # The existing record receipt owner verifies the live unit and exact span.
    qa, _, _ = contexts.new_qa_context(conn,context['general_run_id'])
    call_id = str(uuid4())
    source = evidence.register(conn,qa,call_id,unit_id=identity['unit_id'],page_no=current[0]['source'].get('page_no'),
        representation=identity.get('representation') or 'full_text',start=fact['start'],end=fact['end'],
        text=fact['text'],text_start=fact['start'],quality=current[0]['source'].get('quality'),
        citation_eligible=True,record_document_id=identity.get('record_document_id'))
    evidence.mark_returned(conn,qa,call_id,dict(items=[dict(source=source)]))
    source.update(source_kind='record',source_role='object')
    record_input.registry.prepare_window(source['source_ref'],start=fact['start'],end=fact['end'],text=fact['text'],source=source)
    record_input.registry.return_window(source['source_ref'])
    return source


def prepare(conn, host, frozen, snapshot, preparation, parent_budget, call_model, kwargs, check, *, kind=None):
    from app.services import packet_material_selection as selection
    from app.services.packet_v2_contract import selection_snapshot
    if kind not in (None, selection.KIND):
        raise ItemIdentityError('preparation_kind_invalid')
    selecting = kind == selection.KIND
    adapter = selection if selecting else narrative
    columns = preparation.get('narrative_columns',[])
    if not selecting and not columns:
        return preparation
    check()
    plan = (selection.plan(frozen,snapshot,preparation['source_sets']) if selecting else
        narrative.plan(frozen, preparation['narrative_sources'],columns,reading_coverage=preparation['coverage']['columns']))
    domain = {k:host.item_input.context.get(k) for k in ('user_id','tenant_id','organization_id')}
    ref = {k:host.item_input.context.get(k) for k in ('encounter_id','version_id','parse_run_id','structure_id','file_sha256','source_manifest')}
    key = adapter.preparation_key(frozen,plan,isolation_domain=domain,record_ref=ref)
    stage = selection_snapshot(frozen) if selecting else extraction_snapshot(frozen)
    version_id = frozen['skill_version_id']
    root_input = dict(preparation_key=key,plan_hash=plan['plan_hash'])
    if selecting:
        root_input['preparation_kind'] = kind
    def inject(result):
        if selecting:
            selection.validate_result(result)
            return dict(deepcopy(preparation),selection_result=deepcopy(result))
        return narrative.inject(preparation,result,snapshot,
            source_binder(host.item_input,preparation['narrative_sources']))
    def reference(result, reused, calls, stopped=None):
        value = dict(preparation_key=key,result_hash=result['result_hash'],reused_segments=reused,new_calls=calls)
        value['selection_profile' if selecting else 'extract_profile'] = deepcopy(frozen['selection_profile' if selecting else 'extract_profile'])
        if stopped is not None:
            value['stop_reason'] = stopped
        return value
    ref_field = 'selection_ref' if selecting else 'preparation_ref'
    reused, calls, results, stopped = 0, 0, [], None
    cache_recovery = None
    with preparation_lock(conn,key,check):
        now = utc_now_iso()
        execute(conn, '''INSERT INTO record_narrative_preparations(preparation_key,owner_run_id,plan_json,created_at,updated_at)
            VALUES(%s,%s,%s,%s,%s) ON CONFLICT(preparation_key) DO NOTHING''',
            (key,host.run_id,dumps_json(plan),now,now))
        saved = fetch_one(conn,'SELECT * FROM record_narrative_preparations WHERE preparation_key=%s',(key,))
        if loads_json(saved['plan_json'],{}) != plan:
            raise ItemIdentityError('narrative_plan_identity_conflict')
        if saved['result_json']:
            cached = loads_json(saved['result_json'],{})
            try:
                result = unseal(cached,root_input,version_id=version_id)
                cache_recovery = deepcopy(result.get('cache_recovery'))
            except ItemIdentityError:
                # An incomplete aggregate is never an execution authority.
                # Rebuild only from the immutable segment ledger below: signed
                # responses are verified, and uncertain sends remain blocked.
                # Preserve the rejected envelope in the replacement's seal.
                if cached.get('submission',{}).get('output_object',{}).get('complete') is not False:
                    raise
                cache_recovery = dict(code='invalid_incomplete_aggregate_rebuilt',
                    previous_hash=digest(cached), previous_cache=cached)
                result = dict(complete=False)
            if result['complete'] and result.get('result_policy') == adapter.RESULT_POLICY:
                check()
                injected = inject(result)
                injected[ref_field] = reference(result,len(plan['segments']),0)
                conn.commit()
                return injected
        rows = store.narrative_items(conn,key)
        if not rows:
            for index, segment in enumerate(plan['segments']):
                resource = dict(item_key=segment['segment_id'],preparation_key=key,plan_hash=plan['plan_hash'],segment=segment)
                store.insert_table(conn,host.run_id,index,resource,profile=store.NARRATIVE_PROFILE,iteration_node_id='prepare:'+key)
            conn.commit()
            rows = store.narrative_items(conn,key)
        if [r['item_key'] for r in rows] != [s['segment_id'] for s in plan['segments']]:
            raise ItemIdentityError('narrative_segment_ledger_drift')
        try:
            for item, segment in zip(rows,plan['segments']):
                check()
                resource = loads_json(item['frozen_input_json'],{})
                expected_resource = dict(item_key=segment['segment_id'],preparation_key=key,plan_hash=plan['plan_hash'],segment=segment)
                if resource != expected_resource:
                    raise ItemIdentityError('narrative_segment_input_drift')
                original = dict(**root_input,segment_id=segment['segment_id'],attempt=item['attempt'])
                history = loads_json(item['attempts_json'],[])
                checkpoint = history[-1].get('narrative_response') if history else None
                if item['result_json']:
                    result = unseal(loads_json(item['result_json'],{}),original,version_id=version_id)
                    if result.get('result_policy') == adapter.RESULT_POLICY or not result.get('response_processed'):
                        if selecting and result.get('preparation_kind') != kind:
                            raise ItemIdentityError('preparation_result_kind_invalid')
                        results.append(result);reused += 1
                        continue
                    if not checkpoint:
                        raise ItemIdentityError('narrative_reprocessing_checkpoint_missing')
                if checkpoint:
                    result = replay_checkpoint(segment,checkpoint,original,version_id=version_id)
                    signed = seal(result,run_id=item['parent_run_id'],version_id=version_id,original_input=original)
                    store.update_table(conn,item,status='success' if result['status']=='completed' else 'failed',result=signed,error_code=result['code'])
                    results.append(result);reused += 1
                    continue
                state = store.narrative_dispatch_state(conn,item)
                if item['attempt'] and state not in ('unclaimed','not_sent'):
                    # A crash before response persistence may have consumed the
                    # remote call. Never reissue it or release its reservation.
                    result = adapter.failed(segment,item['error_code'] or 'narrative_attempt_outcome_unknown')
                    signed = seal(result,run_id=item['parent_run_id'],version_id=version_id,original_input=original)
                    store.update_table(conn,item,status='failed',result=signed,error_code=result['code'])
                    results.append(result)
                    continue
                if item['parent_run_id'] != host.run_id or item['attempt']:
                    item = store.reclaim_narrative_item(conn,item,host.run_id)
                item = store.update_table(conn,item,status='running',retry=True)
                original['attempt'] = item['attempt']
                budget = PacketBudget(parent_budget)
                budget.max_total_input = None
                budget.max_input = stage['capacity_contract']['input_budget']
                budget.max_output = stage['runtime_config']['max_tokens']
                budget.packet_v2_snapshot = stage
                budget.packet_count_receipt = segment['request']['capacity_receipt']
                delivered = []
                def admit():
                    check();conn.commit()
                def sent(messages):
                    if messages != segment['request']['messages']:
                        raise ItemIdentityError('narrative_transport_messages_changed')
                    delivered.append(digest(messages))
                    store.narrative_transport_event(conn,item,dict(event='delivery_observed'))
                budget.admission_check = admit
                budget.input_observer = sent
                budget.packet_transport_observer = lambda event:store.narrative_transport_event(conn,item,event)
                store.begin_narrative_call(conn,item)
                try:
                    with budget.activate():
                        calls += 1
                        response = call_model(segment['request']['messages'],[],**{**kwargs,'force_tool':False,
                            'packet_v2_snapshot':stage,'packet_transport_check':admit,
                            'source_context':dict(kwargs.get('source_context') or {},stage=kind if selecting else store.NARRATIVE_PROFILE,
                                batch_id=segment['segment_id'],segment_index=item['item_index'],preparation_key=key),
                            'temperature':stage['runtime_config']['temperature'],'max_tokens':stage['runtime_config']['max_tokens'],
                            'model':stage['runtime_config']['model']})
                    if not delivered:
                        raise ItemIdentityError('narrative_delivery_not_observed')
                    checkpoint = seal(dict(response=response,request=segment['request'],delivered_messages_hash=delivered[-1]),
                        run_id=host.run_id,version_id=version_id,original_input=original)
                    store.save_narrative_response(conn,item,checkpoint)
                    result = adapter.process(segment,response)
                    signed = seal(result,run_id=host.run_id,version_id=version_id,original_input=original)
                    item = store.update_table(conn,item,status='success' if result['status']=='completed' else 'failed',result=signed,error_code=result['code'])
                    results.append(result)
                except Exception as exc:
                    conn.rollback()
                    if isinstance(exc,(InterruptedError,ToolLoopBudgetExceeded,PacketRunStopped,ItemIdentityError)):
                        raise
                    live = next(r for r in store.narrative_items(conn,key) if r['item_index'] == item['item_index'])
                    saved_history = loads_json(live['attempts_json'],[])
                    if saved_history and saved_history[-1].get('narrative_response'):
                        # Processing/control crash AFTER the raw-response commit:
                        # leave the checkpoint recoverable, rather than freezing
                        # a spurious failed result over a valid received answer.
                        raise
                    stop = fatal_reason(exc)
                    if stop:
                        latch_stop(conn,host.run_id,stop)
                        raise PacketRunStopped(stop)
                    if store.mark_narrative_not_sent(conn,live):
                        results.append(adapter.failed(segment,'narrative_not_started'))
                        continue
                    # Ordinary segment failure has only its declared dependencies.
                    result = adapter.failed(segment,'narrative_attempt_outcome_unknown')
                    store.update_table(conn,item,status='failed',result=seal(result,run_id=host.run_id,
                        version_id=version_id,original_input=original),error_code=result['code'])
                    results.append(result)
            check()
        except (InterruptedError, ToolLoopBudgetExceeded, PacketRunStopped) as exc:
            # Freeze a partial snapshot for this run; unattempted segments stay
            # resumable for another authorized run with its own budget.
            conn.rollback()
            stopped = 'cancelled' if isinstance(exc,InterruptedError) else exc.reason
            seen = {r['segment_id'] for r in results}
            live_rows = {r['item_key']:r for r in store.narrative_items(conn,key)}
            for segment in plan['segments']:
                if segment['segment_id'] in seen:
                    continue
                live = live_rows.get(segment['segment_id'])
                state = store.narrative_dispatch_state(conn,live) if live else 'unclaimed'
                if live and state == 'not_sent':
                    store.mark_narrative_not_sent(conn,live)
                results.append(adapter.failed(segment,'narrative_attempt_outcome_unknown' if state in ('sent_unknown','responded') else 'narrative_not_started'))
        result = adapter.finalize(plan,results)
        if cache_recovery:
            result['cache_recovery'] = cache_recovery
            result['result_hash'] = digest({k:v for k,v in result.items() if k != 'result_hash'})
        signed = seal(result,run_id=host.run_id,version_id=version_id,original_input=root_input)
        execute(conn,'''UPDATE record_narrative_preparations SET result_json=%s,updated_at=%s WHERE preparation_key=%s''',
            (dumps_json(signed),utc_now_iso(),key))
        conn.commit()
    injected = inject(result)
    injected[ref_field] = reference(result,reused,calls)
    injected[ref_field]['stop_reason'] = stopped
    if cache_recovery:
        injected[ref_field]['cache_recovery'] = {k:cache_recovery[k] for k in ('code','previous_hash')}
    conn.commit()
    return injected
