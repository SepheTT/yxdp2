"""Author-declared target authority, independent of run-specific receipt delivery."""
from copy import deepcopy

from app.services.check_items_contract import ItemIdentityError, digest

LEGACY_SCHEMA = 'target-selection/v1'
SCHEMA = 'target-selection/v2'
PHYSICAL_FIELDS = ('document_id', 'doc_id', 'source_file_id', 'file_sha256', 'parse_run_id',
    'projection_id', 'projection_hash', 'chunk_id', 'kb_chunk_id', 'unit_id', 'source_unit_id',
    'page_no', 'start', 'end', 'card_revision', 'card_hash', 'source_version', 'source_snapshot',
    'section_name', 'package_version', 'sqlite_sha256', 'manifest_hash', 'exact_evidence_scope')


def matching_policy(receipt):
    from app.services.packet_classification_sources import replay_target_matching
    return replay_target_matching(receipt['classification_result'])


def candidate_manifest(snapshot):
    """The exact ordered candidate content; execution run identity adds no candidate."""
    raw = snapshot['objects']
    objects = raw.items() if isinstance(raw, dict) else ((o['object_id'], o) for o in raw)
    identity = snapshot.get('identity') or snapshot.get('object_generation') or {}
    return digest(dict(input_identity={k:deepcopy(identity[k]) for k in
        ('kind','version_id','parse_run_id','snapshot_sha256','manifest_sha256') if k in identity},
        source_rows=deepcopy(snapshot.get('target_source_rows')),objects=[dict(object_id=oid,
            **{k:deepcopy(obj.get(k)) for k in ('name','source_role','sources','members','raw_fields','source_status','issues')})
            for oid,obj in objects]))


def stable_window_key(window):
    source = (window.get('provenance') or {}).get('physical_source') or window['source']
    return digest(dict(physical={k:deepcopy(source[k]) for k in PHYSICAL_FIELDS if k in source},
        provenance={k:deepcopy(v) for k,v in (window.get('provenance') or {}).items()
            if k in ('section_name','package','provider','variant_level')},
        material_kind=window['material_kind'], complete=window['complete'], text_hash=digest(window['text'])))


def target_declaration(frozen):
    values = [d for d in frozen['fact_preparation'].get('classifications') or [] if d.get('purpose')=='target']
    if len(values)>1:
        raise ItemIdentityError('target_class_count_invalid')
    return values[0] if values else None


def frozen_schema(frozen):
    # Older published versions instructed the runtime to check unknown objects.
    return frozen['fact_preparation'].get('target_selection_schema', LEGACY_SCHEMA)


def _unconfirmed_reason(verified, states, values):
    if not verified:
        return '原行或用于识别类别的字段未能核实。'
    if 'member' in states and 'non_member' in states:
        return '同一对象的原行给出了不同的类别判断。'
    gaps = {code for cell in values for code in cell['gap_codes']}
    if 'source_assertion_conflict' in gaps:
        return '可用来源对类别的记载相互冲突。'
    if 'classification_semantic_unknown' in gaps:
        return '可用原文或原始名称不足以确认是否属于本次检查的类别。'
    if 'classification_capacity_blocked' in gaps:
        return '本次可处理的材料量不足，未能完成类别核对。'
    return '本次未取得可核实的类别判断。'


def build_receipt(snapshot, declaration, result, *, schema_version=SCHEMA):
    from app.services.packet_classification_preparation import NAME_INFERENCE, validate_result
    binding = declaration.get('target_binding') or {}
    if (declaration.get('purpose') != 'target' or not binding.get('source_ids')
            or not binding.get('source_rows_hash') or not binding.get('author_quote')
            or binding['author_quote'] not in declaration['definition']):
        raise ItemIdentityError('target_class_authority_required')
    types = {t for values in (binding.get('source_data_types') or {}).values() for t in values}
    source_rows = snapshot.get('target_source_rows')
    if (not source_rows or binding['source_rows_hash']!=digest(source_rows)
            or set(binding['source_ids'])!=set(binding.get('source_data_types') or {})
            or types!={t for s in source_rows['selections'] for t in s['data_types']}
            or len([t for values in binding['source_data_types'].values() for t in values])!=len(types)):
        raise ItemIdentityError('target_class_source_rows_changed')
    frozen = snapshot.get('packet_v2')
    if frozen is not None and target_declaration(frozen)!=declaration:
        raise ItemIdentityError('target_class_declaration_changed')
    validate_result(result, declarations=[declaration])
    raw = snapshot['objects']
    objects = raw if isinstance(raw, dict) else {o['object_id']:o for o in raw}
    candidates = {m['row_id']:m for o in objects.values() for m in o['members']}
    if any(row['data_type'] not in types for row in candidates.values()):
        raise ItemIdentityError('target_class_candidate_source_changed')
    identities, source_keys, authority_keys, match_notices = {}, {}, {}, {}
    for identity in result['identities']:
        if 'source_authority_hash' in identity:
            authority_keys[identity['identity_id']]=identity['source_authority_hash']
        for window in identity['sources']:
            source_keys[window['source_id']] = stable_window_key(window)
            if notice := (window.get('provenance') or {}).get('match_notice'):
                match_notices[window['source_id']] = notice
        for row in identity['rows']:
            rid = row['row_id']
            if (rid not in candidates or candidates[rid]['raw_fields'] != row['raw_fields']
                    or rid in identities and identities[rid] != identity['identity_id']):
                raise ItemIdentityError('target_class_candidate_binding_invalid')
            identities[rid] = identity['identity_id']
    cells = {(c['identity_id'],c['class_id']):c for c in result['cells']}
    decisions = []
    for oid,obj in objects.items():
        values = [cells.get((identities.get(m['row_id']),declaration['id'])) for m in obj['members']]
        verified = bool(values and all(m.get('verified') for m in obj['members'])
            and all(c is not None for c in values))
        states = {c['state'] for c in values if c is not None}
        state = ('included' if verified and states=={'member'} else
            'excluded' if verified and states=={'non_member'} else 'unknown')
        reason = ('资料核实属于作者声明类别' if state=='included' else
            '资料核实不属于作者声明类别' if state=='excluded' else '类别尚未确定，保留检查')
        if state == 'unknown' and schema_version == SCHEMA:
            reason = _unconfirmed_reason(verified, states, values)
        basis = next((c['reason'] for c in values if c['method'] == NAME_INFERENCE), None) if state != 'unknown' else None
        if basis:
            reason = basis + ('，纳入检查' if state == 'included' else '，排除本次检查')
        elif state != 'unknown' and (notices := list(dict.fromkeys(
                match_notices[b['source_id']] for c in values for b in c['basis']
                if b['source_id'] in match_notices))):
            basis = '、'.join(notices)
            reason += '（' + basis + '）'
        decision = dict(object_id=oid,state=state,identity_ids=[identities.get(m['row_id']) for m in obj['members']],
            cells=deepcopy([c for c in values if c is not None]),reason=reason)
        if basis:
            decision['basis_label'] = basis
        decisions.append(decision)
    receipt = dict(schema_version=schema_version, candidate_manifest_hash=candidate_manifest(snapshot),
        declaration_hash=digest(declaration), declaration=deepcopy(declaration),
        classification_result=deepcopy(result), classification_result_hash=result['result_hash'],
        source_manifest_hash=digest(dict(windows=source_keys,authorities=authority_keys)), source_keys=source_keys,
        source_authorities=authority_keys, decisions=decisions,
        counts=dict(candidate=len(decisions),**{s:sum(d['state']==s for d in decisions) for s in ('included','excluded','unknown')}))
    receipt['receipt_hash'] = digest(receipt)
    return receipt


def validate_receipt(snapshot, receipt):
    if (receipt.get('schema_version') not in (SCHEMA, LEGACY_SCHEMA)
            or receipt.get('receipt_hash') != digest({k:v for k,v in receipt.items() if k!='receipt_hash'})
            or receipt.get('candidate_manifest_hash') != candidate_manifest(snapshot)):
        raise ItemIdentityError('target_selection_identity_invalid')
    rebuilt = build_receipt(snapshot, receipt['declaration'], receipt['classification_result'],
        schema_version=receipt['schema_version'])
    if rebuilt != receipt:
        raise ItemIdentityError('target_selection_ledger_invalid')
    return receipt


def active_pairs(snapshot, receipt=None):
    object_ids = list(snapshot.get('object_ids') or (snapshot['objects'] if isinstance(snapshot['objects'],dict)
        else [o['object_id'] for o in snapshot['objects']]))
    if receipt is None and target_declaration(snapshot.get('packet_v2') or {'fact_preparation':{}}):
        raise ItemIdentityError('target_selection_receipt_missing')
    if receipt is not None:
        validate_receipt(snapshot,receipt)
        allowed = {'included', 'unknown'} if receipt['schema_version'] == LEGACY_SCHEMA else {'included'}
        active = {d['object_id'] for d in receipt['decisions'] if d['state'] in allowed}
        object_ids = [oid for oid in object_ids if oid in active]
    return [(oid,cid) for oid in object_ids for cid in snapshot['check_ids']]


def bind_delivery(snapshot, receipt, identities):
    """New run-local references may wrap exactly the same immutable source bytes."""
    validate_receipt(snapshot,receipt)
    actual = {}
    authorities={i['identity_id']:i['source_authority_hash'] for i in identities if 'source_authority_hash' in i}
    if authorities!=receipt.get('source_authorities',{}):
        raise ItemIdentityError('target_selection_source_authority_changed')
    for identity in identities:
        for window in identity['sources']:
            key = stable_window_key(window)
            actual[key] = deepcopy(window)
    expected = set(receipt['source_keys'].values())
    if set(actual) != expected:
        raise ItemIdentityError('target_selection_source_changed')
    value = dict(schema_version='target-selection-delivery/v1', receipt_hash=receipt['receipt_hash'],
        candidate_snapshot_hash=snapshot['snapshot_hash'], windows=actual)
    value['delivery_hash'] = digest(value)
    return value


def unknown_receipt(frozen, snapshot, rows, *, run_id, reason, schema_version=None):
    """A stopped preparation preserves the full candidate range without reading or sending."""
    from app.services import packet_classification_preparation as classes, packet_classification_sources as sources
    declared=target_declaration(frozen)
    identities=sources.inventory(frozen,rows,{r['row_id'] for r in rows},complete=False,purpose='target')
    for identity in identities:
        identity['gap_codes']=[reason]
    plan=classes.plan(frozen,identities,[declared],run_id=run_id)
    return build_receipt(snapshot, declared, classes.finalize(plan, []),
                         schema_version=schema_version or frozen_schema(frozen))
