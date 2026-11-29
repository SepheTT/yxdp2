"""Target-use lifecycle adapter over the existing source and classification owners."""
from copy import deepcopy

from app.services.check_items_contract import ItemIdentityError, digest
from app.services import packet_target_selection as ledger


def rows(snapshot):
    return [deepcopy(m) for obj in snapshot['objects'] for m in obj['members']]


def attach(snapshot, preparation, receipt, *, delivery=None, reference=None):
    ledger.validate_receipt(snapshot,receipt)
    result=deepcopy(preparation)
    result['target_selection']=deepcopy(receipt)
    result['coverage']['target_selection']=deepcopy(receipt)
    if delivery is not None:
        result['target_delivery']=deepcopy(delivery)
    if reference is not None:
        result['target_classification_ref']=deepcopy(reference)
    active=set(ledger.active_pairs(snapshot,receipt))
    result['host_pairs']={key:proof for key,proof in result['host_pairs'].items() if key in active}
    result['pair_input_gaps']=[p for p in result.get('pair_input_gaps',[]) if (p['object_id'],p['check_id']) in active]
    return result


def stopped(frozen, snapshot, preparation, *, run_id, reason, receipt=None):
    receipt=receipt or ledger.unknown_receipt(frozen,snapshot,rows(snapshot),run_id=run_id,reason=reason)
    result=attach(snapshot,preparation,receipt)
    result['host_pairs']={}
    result['target_delivery_pending']=reason
    result['pair_input_gaps']=[dict(object_id=o,check_id=c,gaps=[dict(code=reason)])
        for o,c in ledger.active_pairs(snapshot,receipt)]
    return result


def validate_cached(host, snapshot, preparation):
    fixed = snapshot.get('fixed_calculation')
    if fixed is not None:
        from app.services.packet_fixed_calculation import verify_receipt
        from app.services.packet_v2_required_sources import pair_bindings, select_pairs, validate_pair_index
        calculation = host.item_input.source_enumeration['fixed_calculation']
        verify_receipt(calculation['receipt'], preparation.get('fixed_calculation_receipt'))
        required = preparation['required_sources']
        validate_pair_index(required)
        expected = select_pairs(snapshot, calculation['source_rows'], calculation['by_pair'])
        if (required['rows'] != expected['rows'] or
                {key: {field: value[field] for field in ('row_ids', 'reasons')}
                 for key, value in pair_bindings(required).items()} != pair_bindings(expected)):
            raise ItemIdentityError('packet_fixed_calculation_required_sources_changed')
    receipt=preparation.get('target_selection')
    if receipt is None:
        if ledger.target_declaration(snapshot['packet_v2']):
            raise ItemIdentityError('target_selection_receipt_missing')
        return
    ledger.validate_receipt(snapshot,receipt)
    from app.core.database import fetch_one, loads_json
    run=fetch_one(host.item_input.conn,'SELECT options_json FROM general_runs WHERE run_id=%s',(host.run_id,))
    options=loads_json((run or {}).get('options_json'),{})
    semantic=validate_scope(snapshot,options.get(RUN_SCOPE_KEY))
    if semantic['state']=='pending':
        validate_pending_preparation(snapshot,host.item_input.version['_packet_snapshot'],semantic,preparation,run_id=host.run_id)
        return
    if receipt!=semantic['receipt']:
        raise ItemIdentityError('target_scope_final_changed')
    # Even an empty no-hit delivery carries the author's frozen source authority.
    verify_semantic_sources(host.item_input.conn,host.item_input.context['user_id'],snapshot,receipt)
    delivery=preparation.get('target_delivery')
    if delivery is None:
        if preparation.get('target_delivery_pending'):
            return
        if receipt['source_keys']:
            raise ItemIdentityError('target_selection_delivery_missing')
        return
    if (delivery.get('delivery_hash')!=digest({k:v for k,v in delivery.items() if k!='delivery_hash'})
            or delivery.get('receipt_hash')!=receipt['receipt_hash']
            or delivery.get('candidate_snapshot_hash')!=snapshot['snapshot_hash']):
        raise ItemIdentityError('target_selection_delivery_changed')
    from app.services import packet_classification_sources as sources
    if host.item_input.registry is None:
        from app.services.per_check_packet_input import staged_registry
        host.item_input.registry=staged_registry(host.run_id,[])
    identities=[dict(sources=list(delivery['windows'].values()))]
    sources.restore_windows(host.item_input.registry,identities)
    sources.revalidate(host,identities)


def prepare(conn, host, version, frozen, snapshot, preparation, budget, call_model, kwargs, check):
    declaration=ledger.target_declaration(frozen)
    if declaration is None:
        return preparation
    from app.services import packet_classification_sources as sources
    scope=freeze_scope(conn,host,version,snapshot)
    receipt=scope.get('receipt')
    if receipt is not None:
        with ledger.matching_policy(receipt):
            identities=sources.inventory(frozen,rows(snapshot),{m['row_id'] for m in rows(snapshot)},
                complete=host.item_input.source_enumeration['complete'],purpose='target')
            identities=[sources.read(host,identity,preparation,check) for identity in identities]
        sources.revalidate(host,identities)
        delivery=ledger.bind_delivery(snapshot,receipt,identities)
        return attach(snapshot,preparation,receipt,delivery=delivery)
    from app.services.packet_narrative_runtime import prepare_classifications
    row_ids={m['row_id'] for m in rows(snapshot)}
    if row_ids:
        classified=prepare_classifications(conn,host,frozen,snapshot,preparation,row_ids,
            budget,call_model,kwargs,check,purpose='target')
        result=classified['classification_result']
        reference=classified['classification_ref']
    else:
        from app.services import packet_classification_preparation as classes
        plan=classes.plan(frozen,[],[declaration],run_id=host.run_id)
        result=classes.finalize(plan,[])
        reference=dict(result_hash=result['result_hash'],run_id=host.run_id,preparation_refs=[])
    receipt=ledger.build_receipt(snapshot,declaration,result,schema_version=ledger.frozen_schema(frozen))
    delivery=ledger.bind_delivery(snapshot,receipt,result['identities'])
    freeze_scope(conn,host,version,snapshot,receipt=receipt)
    # Target-use cells are not background annotations and cannot enter its merge.
    return attach(snapshot,preparation,receipt,delivery=delivery,reference=reference)


RUN_SCOPE_KEY='_packet_v2_target_scope'


def validate_scope(snapshot, value):
    if (not isinstance(value,dict) or value.get('hash')!=digest({k:v for k,v in value.items() if k!='hash'})
            or value.get('candidate_snapshot_hash')!=snapshot['snapshot_hash']
            or value.get('state') not in ('pending','frozen')):
        raise ItemIdentityError('target_scope_run_binding_changed')
    if value['state']=='frozen':
        ledger.validate_receipt(snapshot,value['receipt'])
    elif 'receipt' in value:
        raise ItemIdentityError('target_scope_pending_has_result')
    return value


def freeze_scope(conn, host, version, snapshot, *, receipt=None):
    """The existing snapshot owner freezes semantic authority before cancellation gates."""
    if ledger.target_declaration(snapshot['packet_v2']) is None:
        return None
    from app.core.database import fetch_one, loads_json, execute, dumps_json
    from app.services.authoring_target_scope_receipts import load_generation_receipt
    run=fetch_one(conn,'SELECT inputs_json,options_json FROM general_runs WHERE run_id=%s FOR UPDATE',(host.run_id,))
    if run is None:
        raise ItemIdentityError('target_scope_run_missing')
    options=loads_json(run.get('options_json'),{})
    input_hash=digest(loads_json(run.get('inputs_json'),{}))
    if options.get('_packet_run_input_hash') not in (None,input_hash):
        raise ItemIdentityError('packet_run_input_drift')
    saved=options.get(RUN_SCOPE_KEY)
    if saved is not None:
        validate_scope(snapshot,saved)
        if saved['state']=='frozen' and receipt is not None and saved['receipt']!=receipt:
            raise ItemIdentityError('target_scope_final_changed')
        if saved['state']=='frozen' or receipt is None:
            # The lock only protects scope validation and publication. Label
            # reads and planning must leave the heartbeat row writable.
            conn.commit()
            return saved
    else:
        receipt=load_generation_receipt(conn,version,host.item_input.context,snapshot)
        schema = ledger.frozen_schema(snapshot['packet_v2'])
        if receipt is not None and receipt['schema_version'] != schema:
            receipt = ledger.build_receipt(snapshot, receipt['declaration'], receipt['classification_result'],
                                           schema_version=schema)
    value=dict(state='frozen' if receipt is not None else 'pending',candidate_snapshot_hash=snapshot['snapshot_hash'])
    if receipt is not None:
        ledger.validate_receipt(snapshot,receipt)
        value['receipt']=deepcopy(receipt)
    value['hash']=digest(value)
    execute(conn,"UPDATE general_runs SET options_json=(options_json::jsonb || jsonb_build_object(%s::text,%s::jsonb,'_packet_run_input_hash',%s::text))::text WHERE run_id=%s",
        (RUN_SCOPE_KEY,dumps_json(value),input_hash,host.run_id))
    conn.commit()
    return value


def validate_pending_preparation(snapshot, frozen, value, preparation, *, run_id):
    """Only the original pending scope's source-free stopped ledger may bypass reads."""
    validate_scope(snapshot,value)
    reason=preparation.get('target_delivery_pending')
    if (value['state']!='pending' or not isinstance(reason,str) or not reason
            or preparation.get('target_delivery') is not None):
        raise ItemIdentityError('target_scope_pending_preparation_changed')
    stored = preparation.get('target_selection') or {}
    ledger.validate_receipt(snapshot, stored)
    expected=ledger.unknown_receipt(frozen,snapshot,rows(snapshot),run_id=run_id,reason=reason,
        schema_version=stored['schema_version'])
    if (preparation.get('target_selection')!=expected
            or preparation.get('coverage',{}).get('target_selection')!=expected):
        raise ItemIdentityError('target_scope_pending_preparation_changed')


def terminal_preparation(snapshot, frozen, value, *, run_id, reason):
    """No-page terminal projection: no source read, classification, plan or write."""
    validate_scope(snapshot,value)
    base=dict(materials=[],scope={},host_pairs={},pair_input_gaps=[],coverage=dict(columns=[],gaps=[dict(code=reason)],preparation_complete=False))
    if value['state']=='frozen':
        return attach(snapshot,base,value['receipt'])
    return stopped(frozen,snapshot,base,run_id=run_id,reason=reason)


def verify_semantic_sources(conn, actor, snapshot, receipt):
    """Read-only ACL/physical refresh; semantic cells remain immutable."""
    from app.services.authoring_target_classification_sources import read
    ledger.validate_receipt(snapshot,receipt)
    with ledger.matching_policy(receipt):
        identities=read(conn,actor,rows(snapshot),receipt['declaration'])
    actual={ledger.stable_window_key(w) for i in identities for w in i['sources']}
    authorities={i['identity_id']:i['source_authority_hash'] for i in identities if 'source_authority_hash' in i}
    if actual!=set(receipt['source_keys'].values()) or authorities!=receipt.get('source_authorities',{}):
        raise ItemIdentityError('target_selection_source_changed')
