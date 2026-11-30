"""The explicit v2 branch of check_items evidence qualification and rebuilding.

Identity failures reject only the affected item. Literal support remains a
warning, never a fabricated clinical decision. ACL/snapshot failures stay fatal.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import json

from app.services.check_items_contract import digest, ItemIdentityError
from app.services.packet_v2_contract import provenance, combinations_for, normalize_label
from app.services.packet_v2_input import validate_manifest, material_basis_roles
from app.services.packet_v2_codec import refs

LABELS = dict(issue='有问题', no_concern='正常', manual_required='待人工',
    not_applicable='不适用', out_of_scope='范围外', not_checked='未完成')
ROLES = ('object_original', 'background', 'reference_original', 'local_rule_original', 'calculation')
_READ_MANIFESTS = ContextVar('packet_read_manifests', default=None)


@contextmanager
def manifest_read_scope():
    """Give one packet's local processing a cache of verified source maps."""
    token = _READ_MANIFESTS.set({})
    try:
        yield
    finally:
        _READ_MANIFESTS.reset(token)


def _manifest_for_evidence(manifest):
    cache = _READ_MANIFESTS.get()
    if cache is None:
        validate_manifest(manifest)
        return manifest
    entry = cache.get(id(manifest))
    if entry is None:
        validate_manifest(manifest)
        # Read a private copy for this packet. External mutation of the input
        # cannot introduce citations into the already-verified map.
        snapshot = deepcopy({key: manifest[key] for key in
                             ('host_map', 'input_projection', 'citation_role_policy') if key in manifest})
        entry = cache[id(manifest)] = (manifest, snapshot)
    return entry[1]


def mark_sent(acc, request, actual_messages):
    if validate_manifest(request['manifest']) != actual_messages:
        raise ItemIdentityError('packet_transport_messages_changed')
    for material in request['manifest']['host_map'].values():
        source = material.get('source')
        if source:
            acc.registry.send_window(source['source_ref'], source['start'], material['text'])
    acc.item_input.packet_sent_requests.add(request['request_id'])


def evidence(acc, raw, oid, cid, request):
    from app.services.check_items_contract import authorize_source, item_quote_supported
    manifest = _manifest_for_evidence(request['manifest'])
    if request['request_id'] not in acc.item_input.packet_sent_requests:
        raise ItemIdentityError('packet_request_not_sent')
    mapping = manifest['host_map']
    from app.services.packet_v2_contract import CITATION_ROLE_POLICY
    frozen = acc.item_snapshot['packet_v2']
    for key in ('input_projection', 'citation_role_policy'):
        if frozen.get(key) != manifest.get(key):
            raise ItemIdentityError('packet_projection_contract_mismatch')
    host_roles = frozen.get('citation_role_policy') == CITATION_ROLE_POLICY
    basis, rejected, warnings = [], [], []
    if not isinstance(raw, list):
        return basis, [dict(code='basis_shape_invalid')], warnings
    from app.services.packet_v2_contract import OUTPUT_PARSE_POLICY
    tolerant = frozen.get('output_parse_policy') == OUTPUT_PARSE_POLICY
    for index, claim in enumerate(raw):
        if not isinstance(claim, dict):
            rejected.append(dict(code='invalid_basis_claim', claim=deepcopy(claim)))
            continue
        extra = set(claim) - {'ref', 'role', 'quote', 'start', 'end'}
        if extra:
            if not tolerant:
                rejected.append(dict(code='invalid_basis_claim', claim=deepcopy(claim)))
                continue
            warnings.append(dict(code='basis_extra_fields_ignored', basis_index=index, fields=sorted(extra)))
            claim = {k:v for k,v in claim.items() if k not in extra}
        role, value = claim.get('role'), claim.get('ref')
        quote = claim.get('quote', '')
        if (not host_roles and role not in ROLES) or not isinstance(quote, str):
            rejected.append(dict(code='invalid_basis_claim', claim=deepcopy(claim)))
            continue
        # Exact known rule names are moved out of an original role, never
        # guessed into evidence numbers. Unknown R-like strings remain hard.
        rules = [m for m in mapping.values() if m.get('rule_id') == value]
        if not host_roles and len(rules) == 1 and role == 'reference_original':
            warnings.append(dict(code='known_rule_name_removed_from_original_role', raw=deepcopy(claim)))
            continue
        numbers = refs(value, mapping)
        if numbers is None:
            rejected.append(dict(code='source_ref_unknown_or_unsent', claim=deepcopy(claim)))
            continue
        for number in numbers:
            material = mapping[number]
            kind, source = material['kind'], material.get('source')
            canonical_role = role
            if host_roles:
                from app.services.packet_v2_codec import host_role
                canonical_role = host_role(material, oid, cid)
            elif role in ('reference_original', 'local_rule_original'):
                if kind == 'reference':
                    canonical_role = 'reference_original'
                elif kind in ('local_rule', 'rule'):
                    canonical_role = 'local_rule_original'
            background = material['wire_kind'] in ('narrative', 'background_row')
            if not host_roles and background and role != 'object_original':
                canonical_role = 'background'
            allowed = (canonical_role in material_basis_roles(material['wire_kind'])
                and (canonical_role not in ('object_original', 'calculation') or oid in material['object_ids'])
                and not (kind == 'reference' and material['object_ids'] and oid not in material['object_ids']))
            other_check = bool(material['check_ids'] and cid not in material['check_ids'])
            # Check bindings describe relevance, not source identity, for
            # delivered standards/background. Object/calculation identity and
            # all sent-window/authority checks below remain mandatory.
            relevance_only = canonical_role in ('reference_original', 'local_rule_original', 'background')
            if not allowed or other_check and not relevance_only:
                rejected.append(dict(code='object_or_evidence_role_mismatch', ref=number, role=role))
                continue
            if 'start' in claim or 'end' in claim:
                lo, hi = claim.get('start'), claim.get('end')
                if (type(lo) is not int or type(hi) is not int or not source
                        or not source['start'] <= lo < hi <= source['end']):
                    rejected.append(dict(code='explicit_range_not_sent', ref=number, role=role))
                    continue
            if source:
                ref = source['source_ref']
                if not acc.registry.window_allows(ref, source['start'], source['end']):
                    rejected.append(dict(code='source_range_not_sent', ref=number, role=role))
                    continue
                error = authorize_source(source, ref, registry=acc.registry, run_id=acc.run_id,
                    context=acc.item_input.context, conn=acc.item_input.conn, delivery=acc.item_input.delivery,
                    require_package_pin=(material.get('reference_lookup') or {}).get('provider') == 'package')
                if error:
                    rejected.append(dict(code=error, ref=number, role=role))
                    continue
            if kind == 'calculation':
                from app.services.packet_fact_preparation import replay_calculation
                if not material.get('calculation'):
                    rejected.append(dict(code='unverified_calculation', ref=number, role=role))
                    continue
                replay_calculation(material['calculation'])
            if kind == 'fixed_calculation':
                from app.services.packet_fixed_calculation import validate_bound_material, witness_fragments
                fixed = acc.item_input.fixed_calculation_receipt
                try:
                    validate_bound_material(material, mapping, request['manifest']['target_pairs'],
                                            acc.item_snapshot['fixed_calculation']['receipt_hash'], fixed)
                    for evidence_ref in {ref for witness in material['fixed_witnesses']
                                         for ref in witness['evidence_refs']}:
                        original = mapping[evidence_ref]['source']
                        ref = original['source_ref']
                        if (not acc.registry.window_allows(ref, original['start'], original['end'])
                                or authorize_source(original, ref, registry=acc.registry, run_id=acc.run_id,
                                    context=acc.item_input.context, conn=acc.item_input.conn,
                                    delivery=acc.item_input.delivery)):
                            raise ItemIdentityError('packet_fixed_calculation_witness_not_delivered')
                except ItemIdentityError:
                    rejected.append(dict(code='unverified_calculation', ref=number, role=role))
                    continue
            if host_roles and 'role' in claim and canonical_role != role:
                warnings.append(dict(code='evidence_role_overridden', ref=number,
                    from_role=deepcopy(role), to_role=canonical_role))
            elif not host_roles and canonical_role != role:
                warnings.append(dict(code=('background_evidence_role_normalized' if background
                    else 'standard_evidence_role_normalized'), ref=number,
                    from_role=role, to_role=canonical_role))
            if other_check:
                warnings.append(dict(code='evidence_bound_to_other_check', ref=number,
                    check_id=cid, bound_check_ids=deepcopy(material['check_ids']),
                    notice='引用了绑定其他检查项的依据'))
            if not quote and kind != 'fixed_calculation':
                warnings.append(dict(code='quote_missing', ref=number))
            elif quote and not item_quote_supported(quote, material['text']):
                # Tiered policy: an unmatched literal is flagged, not treated as
                # fabrication; identity, delivery, scope and ACL stay hard gates.
                warnings.append(dict(code='literal_quote_unverified', ref=number))
            accepted = dict(role=canonical_role, source_ref=source['source_ref'] if source else number, quote=quote,
                wire_ref=number, request_id=request['request_id'], material_hash=digest(material),
                start=source['start'] if source else 0, end=source['end'] if source else len(material['text']),
                document_name=(source or {}).get('document_name', ''),
                **{k:deepcopy(source[k]) for k in ('page_no', 'unit_id', 'locator', 'record_document_id', 'row_no', 'representation') if source and k in source})
            if material.get('rule_id'):
                accepted.update(rule_id=material['rule_id'], skill_version_id=acc.item_snapshot['skill_version_id'])
            if material.get('reference_lookup'):
                accepted['reference_lookup'] = deepcopy(material['reference_lookup'])
            if kind == 'fixed_calculation':
                result = json.loads(material['text'])
                accepted['calculation_result'] = result['result']
                accepted['calculation_sources'] = result['evidence_refs']
                accepted['calculation_witnesses'] = witness_fragments(material, mapping)
                accepted['quote'] = ''
            basis.append(accepted)
    return basis, rejected, warnings


def qualify(acc, row, request):
    raw = deepcopy(row['packet_v2_raw'])
    # Tolerant parsing: null in an optional field means the field was omitted,
    # and a null or omitted recommendation means "nothing to recommend" (with
    # reason-first output the trailing field is sometimes dropped). Neither
    # changes the answer, so neither is a structural defect.
    for key in ('scenario', 'scope_code'):
        if key in raw and raw[key] is None:
            del raw[key]
    if raw.get('recommendation') is None:
        raw['recommendation'] = ''
    oid, cid = raw['object_id'], raw['check_id']
    snapshot = acc.item_snapshot
    frozen = snapshot['packet_v2']
    code = normalize_label(frozen['answer_contract'], raw.get('label'))
    modern = frozen.get('output_contract') == 'packet-answer/v2'
    hard, format_errors = [], []
    from app.services.packet_v2_contract import ANSWER_REASON_POLICY, OUTPUT_PARSE_POLICY
    diagnostics = deepcopy(row.get('packet_v2_parse', [])) if frozen.get('output_parse_policy') == OUTPUT_PARSE_POLICY else []
    if frozen.get('answer_reason_policy') == ANSWER_REASON_POLICY:
        # The signed response checkpoint retains the original wire text.
        # The analysis field has no effect on adoption or the reader's report.
        raw.pop('analysis', None)
        diagnostics = [d for d in diagnostics if d['path'][:1] != ['analysis']]
    if any(d['code'] == 'packet_duplicate_json_key_conflict' for d in diagnostics):
        format_errors.append('packet_duplicate_json_key_conflict')
    if code is None:
        hard.append('invalid_label')
    scope_proof = getattr(acc.item_input, 'scope_annotations', {}).get(oid)
    if scope_proof:
        validate_scope_proof(snapshot, oid, scope_proof)
    combinations = combinations_for(frozen['answer_contract'], cid, scope_proof['shape'] if scope_proof else 'undetermined')
    scope = answer_scope(frozen, raw, combinations)
    if not isinstance(scope, str) or scope not in combinations or code not in combinations.get(scope, []):
        hard.append('invalid_label_scope_combination')
    required = {'object_id', 'check_id', 'label', 'reason', 'recommendation', 'basis'}
    optional = {'scenario', 'scope_code'} if modern else set()
    if not modern:
        required.add('scope')
    if (not required <= set(raw) or set(raw)-required-optional
            or any(not isinstance(raw.get(k), str) for k in ('reason', 'recommendation'))
            or 'scenario' in raw and not isinstance(raw['scenario'], str)):
        format_errors.append('answer_structure_incomplete')
    if modern and len(combinations) == 1 and 'scope_code' in raw:
        format_errors.append('host_scope_field_not_requested')
    if not isinstance(raw.get('basis'), list):
        format_errors.append('basis_structure_incomplete')
    if code in ('issue', 'no_concern') and (not isinstance(raw.get('reason'), str) or not raw['reason'].strip()):
        format_errors.append('determinate_reason_missing')
    input_failures = [g for entry in getattr(acc.item_input, 'pair_input_gaps', [])
        if (entry['object_id'], entry['check_id']) == (oid, cid) for g in entry['gaps']]
    execution_errors = ['material_preparation_incomplete'] if input_failures else []
    basis, bad, warnings = evidence(acc, raw.get('basis'), oid, cid, request)
    warnings.extend(d for d in diagnostics if d['code'] == 'packet_duplicate_json_key_ignored')
    hard.extend(b['code'] for b in bad)
    roles = {b['role'] for b in basis}
    if 'object_original' not in roles:
        warnings.append(dict(code='object_original_basis_missing'))
    if not roles.intersection(('reference_original', 'local_rule_original')):
        warnings.append(dict(code='reference_original_basis_missing'))
    from app.services.check_items_contract import literal_gaps
    # The existing literal scanner stays diagnostic under v2.
    draft = dict(object_id=oid, check_id=cid, reason=raw['reason'] if isinstance(raw.get('reason'), str) else '',
        conclusion=LABELS.get(code, ''), conclusion_code=code or 'not_checked',
        recommendation=raw['recommendation'] if isinstance(raw.get('recommendation'), str) else '')
    mentions = literal_gaps(draft, basis)
    if mentions:
        warnings.append(dict(code='literal_claim_unverified', mentions=mentions))
    adopted = not hard and not format_errors and not execution_errors
    item = dict(draft, raw_answer=raw, normalized_label=code,
        adoption_status='adopted' if adopted else 'rejected' if hard else 'not_adopted',
        execution_status='completed' if not format_errors and not execution_errors else 'uncompleted',
        evidence_warnings=warnings, hard_failures=list(dict.fromkeys(hard)), format_errors=format_errors,
        execution_errors=execution_errors, input_failures=deepcopy(input_failures),
        basis=basis, rejected_citations=bad, unverified_mentions=mentions,
        basis_status={r:'verified' if r in roles else 'not_found' for r in ('object_original', 'reference_original', 'local_rule_original')},
        gap_reasons=list(dict.fromkeys([*hard, *format_errors, *execution_errors])), review_reasons=list(dict.fromkeys([*hard, *format_errors, *execution_errors])),
        evidence_floor_verdict='已核对依据' if adopted else '未采纳', origin='model',
        clinical_review_status='pending_pharmacist_review', clinical_result='manual_required' if adopted and code == 'manual_required' else None,
        request_id=request['request_id'], sent_manifest_hash=request['manifest']['manifest_hash'])
    if modern:
        item['resolved_scope_code'] = scope
    if diagnostics:
        item['parse_diagnostics'] = diagnostics
    if scope_proof:
        item['scope_annotation'] = deepcopy(scope_proof)
    if not adopted:
        # No technical rejection can masquerade as a model's clinical manual label.
        item.update(conclusion_code='not_checked', conclusion='未完成')
        if execution_errors:
            item['reason'] = '所需材料未完整读取，未完成'
    item.update(provenance(frozen, cid, basis, completed=adopted))
    return item, finding(item)


def answer_scope(frozen, raw, combinations):
    if frozen.get('output_contract') != 'packet-answer/v2':
        return raw.get('scope')
    # An unsolicited legacy scope is never interpreted as scenario or ignored.
    if 'scope' in raw:
        return None
    if len(combinations) == 1 and 'scope_code' not in raw:
        return next(iter(combinations))
    from app.services.packet_v2_contract import ANSWER_SCOPE_POLICY
    if frozen.get('answer_scope_policy') == ANSWER_SCOPE_POLICY and 'scope_code' not in raw:
        code = normalize_label(frozen['answer_contract'], raw.get('label'))
        matches = [scope for scope, labels in combinations.items() if code in labels]
        if len(matches) == 1:
            return matches[0]
    return raw.get('scope_code')


MENU_ERRORS = {'invalid_label', 'invalid_label_scope_combination'}
ITEM_FIELD_REPAIR_POLICY = 'required-fields/v1'
MISSING_BASIS = 'basis_required_field_missing'
MISSING_BASIS_REF = 'basis_ref_required_field_missing'
REPAIR_REASONS = dict(invalid_label='标签不在允许菜单',invalid_label_scope_combination='标签与范围码组合不在允许菜单',
    answer_structure_incomplete='字段缺失、类型错误或包含未要求字段',host_scope_field_not_requested='范围已由宿主确定，请省略范围字段',
    determinate_reason_missing='确定结论缺少说明',missing='缺答',duplicate_identity='同一对象与检查项重复作答',
    packet_duplicate_json_key_conflict='同一字段重复且值不一致，请只给出一个明确值')
REPAIR_REASONS.update({
    MISSING_BASIS: '缺少依据字段 basis，请按本次提供的资料补齐',
    MISSING_BASIS_REF: '依据项缺少出处编号 ref，请填写本次提供的相关出处编号',
})


def _item_repair_reasons(item, allowed_missing=()):
    if item['execution_errors']:
        return None
    allowed_errors = set(MENU_ERRORS)
    reasons = set(item['format_errors'])
    for rejection in item['rejected_citations']:
        code = rejection['code']
        claim = rejection.get('claim')
        if code == 'basis_shape_invalid' and item['raw_answer'].get('basis') is None:
            missing = MISSING_BASIS
        elif code == 'source_ref_unknown_or_unsent' and isinstance(claim, dict) and claim.get('ref') is None:
            missing = MISSING_BASIS_REF
        else:
            return None
        if missing not in allowed_missing:
            return None
        allowed_errors.add(code)
        reasons.add(missing)
    hard = set(item['hard_failures'])
    if hard - allowed_errors:
        return None
    return reasons | (hard & MENU_ERRORS)


def repair_targets(acc, parsed, request, *, item_field_repair_policy=None):
    """Select coverage or format repairs without bypassing evidence checks."""
    from app.services.packet_v2_codec import submission
    frozen = acc.item_snapshot['packet_v2']
    if frozen.get('output_contract') != 'packet-answer/v2':
        return [dict(object_id=o, check_id=c, kind='coverage', reasons=['missing_or_duplicate']) for o,c in parsed['missing']]
    allowed_missing = (MISSING_BASIS, MISSING_BASIS_REF) if item_field_repair_policy == ITEM_FIELD_REPAIR_POLICY else ()
    repairs = []
    for oid,cid in request['manifest']['target_pairs']:
        candidates = [r for r in parsed.get('candidates', parsed['rows']) if (r['object_id'],r['check_id']) == (oid,cid)]
        qualified = [qualify(acc, submission(r, start_row=0)['rows'][0], request)[0] for r in candidates]
        candidate_reasons = [_item_repair_reasons(q, allowed_missing) for q in qualified]
        if any(reasons is None for reasons in candidate_reasons):
            continue
        if len(candidates) == 1 and qualified[0]['adoption_status'] == 'adopted':
            continue
        reasons = sorted(set().union(*candidate_reasons))
        kind = 'format_menu' if len(candidates) == 1 else 'coverage'
        if kind == 'coverage':
            reasons.append('missing' if not candidates else 'duplicate_identity')
        proof = getattr(acc.item_input, 'scope_annotations', {}).get(oid) or {}
        combos = combinations_for(frozen['answer_contract'], cid, proof.get('shape','undetermined'))
        options = [dict(label=label, **({'scope_code':scope} if len(combos)>1 else {}))
            for scope,labels in sorted(combos.items()) for label in labels]
        from app.services.packet_v2_input import scope_owner
        repairs.append(dict(object_id=oid, check_id=cid, kind=kind, reasons=reasons, allowed_options=options,
            reason='；'.join(REPAIR_REASONS.get(e,e) for e in reasons),scope_owner=scope_owner(frozen, combos)))
    return repairs


def finding(item):
    return dict(object_id=item['object_id'], check_id=item['check_id'], conclusion=item['conclusion'],
        reason=item['reason'], verdict=item['evidence_floor_verdict'], require='layered_evidence/v1',
        require_roles=[], basis=deepcopy(item['basis']), gap_reasons=deepcopy(item['gap_reasons']),
        review_reasons=deepcopy(item['review_reasons']), rejected_citations=deepcopy(item['rejected_citations']),
        evidence_warnings=deepcopy(item['evidence_warnings']), adoption_status=item['adoption_status'],
        execution_status=item['execution_status'], clinical_review_status=item['clinical_review_status'])


def append(acc, args):
    """Called only by TableRowAccumulator._append_items, retaining that owner."""
    from app.services.check_items_contract import COLUMNS, validate_snapshot
    validate_snapshot(acc.item_snapshot)
    acc.item_revalidate()
    if (not isinstance(args, dict) or args.get('columns') != COLUMNS or args.get('start_row') != len(acc.item_rows)
            or not isinstance(args.get('rows'), list)):
        return dict(ok=False, error='packet_v2_submission_shape')
    accepted, rejected = [], []
    expected = {tuple(p) for p in acc.item_input.packet_request['manifest']['target_pairs']}
    for row in args['rows']:
        raw = row.get('packet_v2_raw') if isinstance(row, dict) else None
        key = (raw.get('object_id'), raw.get('check_id')) if isinstance(raw, dict) else None
        if key not in expected:
            rejected.append(dict(code='unknown_object_or_check'))
            continue
        if key in acc.item_rows:
            old = acc.item_rows[key]
            repair = next((r for r in acc.item_input.packet_request.get('repair_requests', [])
                if (r['object_id'], r['check_id']) == key), None)
            if (repair is None or old['adoption_status'] == 'adopted' or old.get('prior_answers')
                    or _item_repair_reasons(old, repair.get('reasons', ())) is None):
                rejected.append(dict(code='first_answer_already_saved', object_id=key[0], check_id=key[1]))
                continue
        item, record = qualify(acc, row, acc.item_input.packet_request)
        if key in acc.item_rows:
            old = acc.item_rows[key]
            item['prior_answers'] = [{k:deepcopy(old[k]) for k in ('raw_answer','request_id','adoption_status','hard_failures','format_errors')}]
            if old.get('parse_diagnostics'):
                item['prior_answers'][0]['parse_diagnostics'] = deepcopy(old['parse_diagnostics'])
        acc.item_rows[key], acc.item_findings[key] = item, record
        accepted.append(dict(object_id=key[0], check_id=key[1]))
    return dict(ok=True, accepted_pairs=accepted, rejected_rows=rejected, saved_rows=len(acc.item_rows), correction_rows=[])


def revalidate(acc):
    """Re-run the same policy; warnings never become v1 floor failures."""
    from app.services.packet_v2_codec import submission
    for key, item in list(acc.item_rows.items()):
        if item['origin'] != 'model':
            continue
        request = acc.item_input.packet_requests[item['request_id']]
        row = submission(item['raw_answer'], start_row=0, parse_diagnostics=item.get('parse_diagnostics'))['rows'][0]
        updated, record = qualify(acc, row, request)
        if item.get('prior_answers'):
            updated['prior_answers'] = deepcopy(item['prior_answers'])
        acc.item_rows[key], acc.item_findings[key] = updated, record


def validate_scope_proof(snapshot, oid, proof):
    if proof['proof_hash'] != digest({k:v for k,v in proof.items() if k != 'proof_hash'}):
        raise ItemIdentityError('packet_scope_proof_hash_invalid')
    if oid != proof['object_id']:
        raise ItemIdentityError('packet_scope_proof_pair_invalid')
    from app.services.packet_fact_preparation import event_shape
    spec = snapshot['packet_v2']['fact_preparation']
    annotation = spec.get('scope_annotation')
    if not annotation:
        raise ItemIdentityError('packet_scope_annotation_missing')
    obj = next(o for o in snapshot['objects'] if o['object_id'] == oid)
    replay = event_shape(dict(members=proof['member_evidence'], complete=proof['enumeration_complete']),
        obj, annotation, spec['value_sets'])
    if any(proof.get(k) != replay[k] for k in ('operation', 'shape', 'source_locator', 'excluded_check_ids',
            'date_role', 'source_dates', 'witness_rows', 'unresolved_peer', 'display_label')):
        raise ItemIdentityError('packet_scope_proof_replay_invalid')


def host_item(snapshot, key, proof):
    validate_scope_proof(snapshot, key[0], proof)
    if key[1] not in proof['excluded_check_ids'] or proof['shape'] == 'undetermined':
        raise ItemIdentityError('packet_scope_proof_pair_invalid')
    item = dict(object_id=key[0], check_id=key[1], conclusion_code='not_applicable', conclusion='不适用',
        reason=proof['display_label'], recommendation='', raw_answer=None, normalized_label='not_applicable',
        adoption_status='adopted', execution_status='host_completed', evidence_warnings=[], hard_failures=[], format_errors=[],
        execution_errors=[], input_failures=[],
        basis=[], rejected_citations=[], unverified_mentions=[], basis_status=dict(object_original='verified', reference_original='not_required'), gap_reasons=[], review_reasons=[],
        evidence_floor_verdict='已核对依据', origin='host_scope', clinical_review_status='pending_pharmacist_review',
        clinical_result=None, scope_proof=deepcopy(proof))
    item.update(provenance(snapshot['packet_v2'], key[1], [], origin='host_scope'))
    return item, finding(item)


def missing_item(snapshot, key, reason):
    from app.services import reference_lookup
    unbound = reason == reference_lookup.UNBOUND
    item = dict(object_id=key[0], check_id=key[1], conclusion_code='not_checked', conclusion='未完成',
        reason=(reference_lookup.UNBOUND_NOTICE if unbound else
            '预算到限，未完成' if reason in ('cumulative_input_cap', 'total_token_cap', 'budget_exhausted') else
            '必需材料超出本次容量，未完成' if reason in ('packet_single_object_capacity_blocked', 'input_cap') else
            '计算所需原文字段不完整，待核对' if reason == 'packet_fixed_calculation_incomplete' else
            reference_lookup.UNAVAILABLE_NOTICE if reason == reference_lookup.UNAVAILABLE else
            '资料无法在本次限额内完整发出，未完成' if reason == 'packet_fixed_preflight_capacity' else
            '已达到累计输入或调用次数上限，未完成' if reason == 'packet_fixed_attempt_capacity' else
            '所需材料尚未准备完成，未完成' if reason == 'material_preparation_incomplete' or reason.startswith('narrative_') else reason),
        recommendation=reference_lookup.UNBOUND_ADVICE if unbound else '',
        raw_answer=None, normalized_label=None, adoption_status='not_adopted',
        execution_status='uncompleted', evidence_warnings=[], hard_failures=[], format_errors=[], basis=[],
        execution_errors=[reason], input_failures=[],
        rejected_citations=[], unverified_mentions=[], basis_status=dict(object_original='not_found', reference_original='not_found'), gap_reasons=[reason], review_reasons=[reason],
        evidence_floor_verdict='未完成', origin='host_missing', clinical_review_status='pending_pharmacist_review', clinical_result=None)
    if unbound:
        item['conclusion'] = '未判断'
    item.update(provenance(snapshot['packet_v2'], key[1], [], completed=False))
    return item, finding(item)


def reference_review_item(snapshot, key, blocked):
    from app.services.reference_lookup import manual_review_gap

    review = manual_review_gap(blocked)
    if review is None:
        return None
    reason, advice = review
    item, _ = missing_item(snapshot, key, blocked['code'])
    item.update(conclusion_code='manual_required', conclusion=LABELS['manual_required'],
        reason=reason, recommendation=advice, normalized_label='manual_required',
        adoption_status='adopted', execution_status='host_completed', execution_errors=[],
        evidence_floor_verdict='需人工', origin='host_reference', clinical_result='manual_required')
    return item, finding(item)


def report_preparation_coverage(coverage):
    """Keep exact exceptions and commitments while dropping repeated read rows."""
    originals = coverage.get('originals') or {}
    source_sets = coverage.get('source_sets') or {}
    if (len(originals.get('expected_source_rows', [])) <= 1024
            and all(len(value.get('members', [])) <= 1024 for value in source_sets.values())):
        return deepcopy(coverage)
    from app.services.check_items_contract import digest
    compact = {k: deepcopy(v) for k, v in coverage.items() if k not in ('originals', 'source_sets')}
    if originals:
        compact['originals'] = {k: deepcopy(v) for k, v in originals.items()
            if k not in ('expected_source_rows', 'read_source_rows')}
        for name in ('expected', 'read'):
            rows = originals[f'{name}_source_rows']
            compact['originals'][f'{name}_source_rows_summary'] = dict(count=len(rows), ordered_sha256=digest(rows))
    if source_sets:
        compact['source_sets'] = {}
        for key, value in source_sets.items():
            members = value['members']
            exceptions = [row for row in members if row['selected'] == 'unknown' or not row['verified']]
            compact['source_sets'][key] = {k: deepcopy(v) for k, v in value.items() if k != 'members'}
            compact['source_sets'][key]['members_summary'] = dict(
                count=len(members), ordered_sha256=digest(members), unverified_or_unknown=deepcopy(exceptions))
    return compact


def report(snapshot, qualified, findings, missing_reasons=None, metadata=None):
    from app.services.check_items_contract import MARKER, validate_snapshot
    validate_snapshot(snapshot)
    missing_reasons, metadata = missing_reasons or {}, metadata or {}
    coverage = metadata.get('preparation_coverage')
    blocked = {(pair['object_id'], pair['check_id']): pair for pair in metadata.get('blocked_pairs', [])}
    from app.services.packet_narrative_preparation import check_quality_warnings
    warnings_by_check = check_quality_warnings((coverage or {}).get('columns',[]))
    items, floor, missing = [], [], []
    objects = {o['object_id']:o for o in snapshot['objects']}
    checks = {c['check_id']:c for c in snapshot['checks']}
    from app.services.packet_target_selection import SCHEMA, active_pairs
    selection = (coverage or {}).get('target_selection') or {}
    scope_unconfirmed = selection.get('schema_version') == SCHEMA and selection['counts']['unknown'] > 0
    for oid,cid in active_pairs(snapshot,selection or None):
        key = oid, cid
        if key in qualified:
            item, record = deepcopy(qualified[key]), deepcopy(findings[key])
        else:
            reason = missing_reasons.get(key, 'result_not_submitted')
            pair = blocked.get(key)
            review = reference_review_item(snapshot, key, pair) if pair and pair['code'] == reason else None
            if review is None:
                item, record = missing_item(snapshot, key, reason)
                missing.append(dict(object_id=oid, check_id=cid))
            else:
                item, record = review
        item.update(object_name=objects[oid].get('name') or oid, object_source_role=objects[oid].get('source_role'),
            check_label=checks[cid]['label'], completion_state='done' if item['adoption_status'] == 'adopted' else 'not_checked')
        if warnings_by_check:
            item['preparation_warnings'] = deepcopy(warnings_by_check.get(cid,[]))
        items.append(item)
        floor.append(record)
    completed = sum(i['adoption_status'] == 'adopted' for i in items)
    host = sum(i['origin'] == 'host_scope' for i in items)
    model = sum(i['origin'] == 'model' and i['adoption_status'] == 'adopted' for i in items)
    uncompleted = len(items)-completed
    manual = sum(i['clinical_result'] == 'manual_required' for i in items)
    issue = any(i['conclusion_code'] == 'issue' and i['adoption_status'] == 'adopted' for i in items)
    verdict = ('不适用' if items and host == len(items) else '发现问题' if issue else
        '部分未完成' if uncompleted else '需人工核对' if manual else '未见问题' if items else
        '范围未能确认' if scope_unconfirmed else '无对象')
    if issue and uncompleted:
        verdict += f'，另有{uncompleted}项未完成'
    completion = dict(status='complete' if not uncompleted else 'partial' if completed else 'not_completed',
        expected_pairs=len(items), addressed_pairs=len(items), resolved_pairs=completed, model_pairs=model, host_pairs=host,
        uncompleted_pairs=uncompleted, clinical_manual_pairs=manual, model_submitted_pairs=sum(i['origin'] == 'model' for i in items),
        rejected_pairs=sum(i['adoption_status'] == 'rejected' for i in items), host_missing_pairs=len(missing), missing_items=missing,
        automatic_pairs=sum(i['origin'] == 'model' and i['adoption_status'] == 'adopted' and i['conclusion_code'] in ('issue', 'no_concern') for i in items),
        stop_reason=metadata.get('stop_reason'), counts={code:sum(i['conclusion_code'] == code for i in items) for code in LABELS},
        evidence_warning_pairs=sum(bool(i['evidence_warnings']) for i in items), notice='', correction_counts={})
    evidence_floor = dict(schema_version='evidence_floor/v1', policy='layered_evidence/v1', findings=floor,
        needs_manual=bool(uncompleted or manual))
    result = dict(schema_version='check_items/v1', record_reading_contract=MARKER, evidence_policy='layered_evidence/v1',
        encounter_ref=deepcopy(snapshot['encounter_ref']), coverage_snapshot=deepcopy(snapshot), display=deepcopy(snapshot['display']),
        items=items, completion=completion, evidence_floor=evidence_floor, overall_verdict=verdict,
        clinical_review_status='pending_pharmacist_review')
    if coverage is not None:
        result['preparation_coverage'] = deepcopy(coverage)
    return result, evidence_floor


def validate_saved(saved, snapshot=None):
    from app.services.check_items_contract import validate_snapshot, verify_saved_snapshot
    if (saved.get('schema_version') != 'check_items/v1' or saved.get('record_reading_contract') != 'bound_document_items_v1'
            or saved.get('clinical_review_status') != 'pending_pharmacist_review'):
        raise ValueError('packet_saved_contract_invalid')
    coverage = saved['coverage_snapshot']
    validate_snapshot(coverage)
    preparation = saved.get('preparation_coverage') or {}
    if saved.get('classification_result') is not None:
        from app.services.packet_classification_preparation import validate_result
        validate_result(saved['classification_result'], declarations=[d for d in coverage['packet_v2']['fact_preparation']['classifications'] if d.get('purpose')!='target'])
    if preparation.get('background_selection'):
        from app.services.packet_material_selection import delivery_summary
        from app.services.packet_required_storage import restore_required_sources
        delivery = preparation.get('background_delivery') or {}
        required = restore_required_sources(preparation['background_required_sources'])
        if delivery_summary(preparation['background_selection'],coverage,required,
                delivery.get('delivered_by_object',{})) != delivery:
            raise ValueError('background_saved_delivery_invalid')
    verify_saved_snapshot(saved, snapshot)
    from app.services.packet_target_selection import active_pairs
    expected = active_pairs(coverage,preparation.get('target_selection'))
    if [(i['object_id'], i['check_id']) for i in saved['items']] != expected:
        raise ValueError('packet_saved_pairs_invalid')
    if 'fixed_calculation' in coverage:
        from app.services.packet_material_selection import pair_delivery_summary
        from app.services.packet_required_storage import restore_required_sources
        from app.services.packet_v2_required_sources import pair_bindings
        fixed = preparation.get('fixed_calculation') or {}
        snapshot_binding = coverage['fixed_calculation']
        if any(fixed.get(key) != snapshot_binding[key] for key in ('receipt_hash', 'plan_hash')):
            raise ValueError('packet_fixed_calculation_receipt_mismatch')
        required = restore_required_sources(fixed['required_sources'])
        if set(pair_bindings(required)) != set(expected):
            raise ValueError('packet_saved_pairs_invalid')
        delivered = {(oid, cid): row_ids for oid, checks in fixed['delivered_by_pair'].items()
                     for cid, row_ids in checks.items()}
        calculated = pair_delivery_summary(required, delivered)
        if any(fixed[key] != value for key, value in calculated.items()):
            raise ValueError('packet_fixed_calculation_delivery_invalid')
        pending = {(gap['object_id'], gap['check_id']) for gap in fixed['gaps']}
        if not pending <= set(expected) or any((item['object_id'], item['check_id']) in pending
                and item['conclusion_code'] != 'not_checked' for item in saved['items']):
            raise ValueError('packet_fixed_calculation_pair_invalid')
    for item in saved['items']:
        completed = item['adoption_status'] == 'adopted'
        policy = provenance(coverage['packet_v2'], item['check_id'], item['basis'], origin=item['origin'],
            completed=completed and item['origin'] != 'host_reference')
        if any(item.get(k) != v for k, v in policy.items()):
            raise ValueError('packet_saved_policy_invalid')
        if item['origin'] == 'host_scope':
            rebuilt, _ = host_item(coverage, (item['object_id'], item['check_id']), item['scope_proof'])
            if any(item.get(k) != v for k, v in rebuilt.items()):
                raise ValueError('packet_saved_host_proof_invalid')
        if item['clinical_review_status'] != 'pending_pharmacist_review':
            raise ValueError('packet_saved_review_invalid')
        if item['origin'] == 'model':
            cfg = coverage['packet_v2']['answer_contract']
            raw = item['raw_answer']
            code = normalize_label(cfg, raw.get('label'))
            proof = item.get('scope_annotation')
            if proof:
                validate_scope_proof(coverage, item['object_id'], proof)
            combinations = combinations_for(cfg, item['check_id'], proof['shape'] if proof else 'undetermined')
            if item['normalized_label'] != code or (completed and
                    (item['hard_failures'] or item['format_errors'] or item.get('execution_errors') or item['conclusion_code'] != code
                     or code not in combinations.get(answer_scope(coverage['packet_v2'], raw, combinations), []))):
                raise ValueError('packet_saved_label_invalid')
    generated = {'host_missing', 'host_reference'}
    qualified, findings, missing_reasons, reference_pairs = {}, {}, {}, set()
    for key, item, record in zip(expected, saved['items'], saved['evidence_floor']['findings']):
        if item['origin'] in generated:
            missing_reasons[key] = item['gap_reasons'][0]
            if item['origin'] == 'host_reference':
                reference_pairs.add(key)
        else:
            qualified[key], findings[key] = item, record
    # Rebuild host review rows only where the saved result actually took that decision.
    rebuilt, _ = report(coverage, qualified, findings, missing_reasons,
        dict(stop_reason=saved['completion'].get('stop_reason'), preparation_coverage=saved.get('preparation_coverage'),
             blocked_pairs=[b for b in saved.get('blocked_pairs', []) if (b['object_id'], b['check_id']) in reference_pairs]))
    if (rebuilt['completion'] != saved['completion'] or rebuilt['items'] != saved['items']
            or rebuilt['evidence_floor'] != saved['evidence_floor'] or rebuilt['overall_verdict'] != saved['overall_verdict']):
        raise ValueError('packet_saved_rebuild_invalid')
    return saved


def _general_notice_shown(item):
    """Display-only: the saved basis_mode comes from adopted citation roles, so an item that
    cited an author rule or bound reference is not called "general". Saved policy fields are
    untouched (validate_saved recomputes them); results saved without basis_mode keep the old rule."""
    return bool(item.get('policy_notice')) and item.get('basis_mode', 'model_general') == 'model_general'


def render(saved):
    c = saved['completion']
    lines = [saved['overall_verdict'], f"已完成 {c['resolved_pairs']}/{c['expected_pairs']} 项；"
        f"模型 {c['model_pairs']}，宿主不适用 {c['host_pairs']}，未完成 {c['uncompleted_pairs']}，待人工 {c['clinical_manual_pairs']}",
        '证据提示不等于临床判断已证实；临床结论待人工审核。']
    from app.services.packet_target_selection import SCHEMA
    selection = (saved.get('preparation_coverage') or {}).get('target_selection') or {}
    if selection.get('schema_version') == SCHEMA and selection['counts']['unknown']:
        objects = {obj['object_id']: obj for obj in saved['coverage_snapshot']['objects']}
        lines.append(f"范围未能确认 {selection['counts']['unknown']} 条，请人工核对。")
        for decision in selection['decisions']:
            if decision['state'] != 'unknown':
                continue
            obj = objects[decision['object_id']]
            for row in obj['members']:
                raw = row['raw_fields'].get('content')
                label = raw if isinstance(raw, str) and raw.strip() else obj['name']
                lines.append(f"原行 {label} · {decision['reason']}")
    preparation = (saved.get('preparation_coverage') or {}).get('narrative')
    background = (saved.get('preparation_coverage') or {}).get('background_delivery')
    if background:
        lines.append('这次没能完成挑选，背景记录已全部参考。' if background['all_retained_fallback'] and not background['unread_count'] else
            f"背景按你的要求参考了 {background['referenced_count']} 条，另有 {background['not_used_count']} 条没用上。")
        if background['unread_count']:
            lines.append(f"还有 {background['unread_count']} 条背景记录没看完，相关判断未完成。")
    if preparation:
        counts = preparation.get('counts') or {}
        incomplete = sum(s['status'] != 'completed' for s in preparation.get('segments',[]))
        lines.append(f"材料整理：已处理提议 {counts.get('proposed',0)}，精确片段 {counts.get('physical_spans',0)}，"
            f"去重 {counts.get('duplicates',0)}，丢弃 {counts.get('rejected',0)}；未完成 {incomplete} 段。")
    quality_pairs = sum(bool(i.get('preparation_warnings')) for i in saved['items'])
    if quality_pairs:
        lines.append(f'有整理质量提醒 {quality_pairs} 项，已丢弃的要点不作为原文未记载的证据；逐项台账保留提醒。')
    from app.services.result_display import partition_items
    shown, counts = partition_items(saved['items'], saved['display'])
    lines.append('；'.join(f'{LABELS.get(k, k)} {v} 项' for k, v in counts.items()))
    topics = sorted({i['check_label'] for i in saved['items'] if _general_notice_shown(i)})
    if topics:
        lines.append('涉及未定院内口径的检查方面：' + '、'.join(topics))
    warning_count = sum(bool(i['evidence_warnings']) for i in saved['items'])
    if warning_count:
        lines.append(f'有证据提示 {warning_count} 项，完整提示保留在逐项台账。')
    for item in shown:
        reason = ('该项未通过来源身份或输出合同核对，原回答保留在台账' if item['adoption_status'] == 'rejected'
            else item['reason'] or '未提供说明')
        lines.extend([f"{item['object_name']} · {item['check_label']}：{item['conclusion']}", reason])
        if _general_notice_shown(item):
            lines.append(item['policy_notice'])
        if item['evidence_warnings']:
            lines.append('证据提示：' + '、'.join(w['code'] for w in item['evidence_warnings']))
        if item.get('preparation_warnings'):
            lines.append('整理质量提醒：' + '；'.join(w['notice'] for w in item['preparation_warnings']))
    return '\n'.join(lines)
