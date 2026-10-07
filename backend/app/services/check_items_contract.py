"""Explicit item contract on frozen host inputs; no clinical scope rules."""
from copy import deepcopy
import hashlib
import json
import re

MARKER = 'bound_document_items_v1'
SCHEMA = 'check_items/v1'
COLUMNS = ['object_id', 'check_id', 'conclusion_code', 'conclusion', 'reason', 'recommendation']
ROLES = ('object_original', 'reference_original')
CODES = ('issue', 'no_concern', 'manual_required', 'not_checked', 'not_applicable', 'out_of_scope')
LABELS = dict(issue='问题提示', no_concern='未见可疑', manual_required='需人工', not_checked='未检查',
              not_applicable='不适用', out_of_scope='范围外')


class ItemIdentityError(ValueError):
    """Fatal identity/lifecycle failure, never a local rejected row."""


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), default=str).encode()).hexdigest()


def declaration(version):
    from app.services.material_blocks.skill_input import config
    version = version or {}
    raw = version.get('output_schema') or version.get('output_schema_json') or {}
    raw = json.loads(raw) if isinstance(raw, str) else raw
    contract = raw.get('result_contract') or {}
    marker = config(version).get('record_reading_contract')
    if marker not in (None, 'legacy', 'skill_loop_v1', 'bound_document_v1', MARKER):
        raise ValueError('unsupported_record_reading_contract')
    if marker != MARKER and contract.get('schema_version') != SCHEMA:
        return None
    if marker != MARKER or contract.get('schema_version') != SCHEMA:
        raise ValueError('mismatched_check_items_contract')
    return validate_declaration(contract)


def validate_declaration(contract):
    if contract.get('kind') != 'patient_record_report' or contract.get('object_collection') != 'medication_entries':
        raise ValueError('check_items_collection_invalid')
    checks = contract.get('checks')
    if not isinstance(checks, list) or not 1 <= len(checks) <= 100:
        raise ValueError('check_items_checks_invalid')
    ids = set()
    for check in checks:
        if (not isinstance(check, dict) or not isinstance(check.get('check_id'), str)
                or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]{0,99}', check['check_id'])
                or check['check_id'] in ids
                or any(not isinstance(check.get(k), str) or not check[k].strip() for k in ('label', 'instruction'))):
            raise ValueError('check_items_check_invalid')
        ids.add(check['check_id'])
        for key in ('assessed_basis_roles', 'scope_basis_roles'):
            roles = check.get(key)
            if (not isinstance(roles, list) or not roles or any(not isinstance(r,str) or r not in ROLES for r in roles)
                    or len(set(roles)) != len(roles) or 'object_original' not in roles):
                raise ValueError('check_items_roles_invalid')
        if set(check['assessed_basis_roles']) != set(ROLES):
            raise ValueError('check_items_clinical_roles_required')
    return deepcopy(contract)


def freeze(contract, objects, *, complete, generation, context, version_id):
    if complete is not True or not isinstance(objects, dict) or any(not isinstance(k, str) or not k for k in objects):
        raise ValueError('check_items_objects_incomplete')
    if len(objects) * len(contract['checks']) > 10000:
        raise ValueError('check_items_capacity_exceeded')
    snapshot = dict(object_collection=contract['object_collection'], object_ids=list(objects),
        check_ids=[c['check_id'] for c in contract['checks']], object_generation=deepcopy(generation),
        objects=[dict(object_id=k, **{n:deepcopy(v.get(n)) for n in ('name', 'source_role', 'sources')})
                 for k,v in objects.items()], checks=deepcopy(contract['checks']),
        encounter_ref={k:context[k] for k in ('encounter_id', 'version_id')},
        run_id=context['general_run_id'], skill_version_id=version_id)
    snapshot['snapshot_hash'] = digest(snapshot)
    return snapshot


def validate_snapshot(snapshot):
    if digest({k:v for k,v in snapshot.items() if k != 'snapshot_hash'}) != snapshot.get('snapshot_hash'):
        raise ItemIdentityError('check_items_snapshot_invalid')


def resolve_item_basis(claims, *, registry, run_id, context, conn, delivery):
    """Resolve exact sent intervals first; domain owners remain authority for ACL."""
    from app.services.table_finding_evidence import _quote_supported
    from app.services.patient_record_result_contract import _record_ref
    accepted, rejected = [], []
    if registry is None or registry.run_id != run_id or not registry.windowed_delivery:
        raise ItemIdentityError('check_items_registry_identity_invalid')
    for index, claim in enumerate(claims if isinstance(claims, list) else []):
        reason, selected = None, None
        if (not isinstance(claim, dict) or set(claim) - {'source_ref', 'quote', 'page_no'}
                or not isinstance(claim.get('source_ref'), str) or not isinstance(claim.get('quote'), str)
                or not claim['quote'].strip()):
            reason = 'invalid_basis_claim'
        else:
            ref, quote = claim['source_ref'], claim['quote']
            window = registry.delivery_windows.get(ref)
            if not window:
                # Domain lookup distinguishes invented from genuine foreign receipts.
                _, error = _record_ref(conn, run_id, dict(source_ref=ref), model_delivery=delivery)
                if error in ('frozen_identity_mismatch', 'PATIENT_RECORD_SCOPE_INVALID',
                             'PATIENT_RECORD_CONTENT_CHANGED_RETRY', 'PATIENT_RECORD_VERSION_VOIDED',
                             'PATIENT_RECORD_ACTOR_INACTIVE'):
                    raise ItemIdentityError(error)
                reason = 'source_ref_unknown'
            else:
                source = window['source']
                if hashlib.sha256(window['text'].encode()).hexdigest()!=window['text_hash'] or len(window['text'])!=window['end']-window['start']:
                    raise ItemIdentityError('check_items_window_hash_invalid')
                if source.get('general_run_id', source.get('origin_run_id')) != run_id:
                    raise ItemIdentityError('check_items_source_run_invalid')
                role = {'object':'object_original', 'reference':'reference_original'}.get(source.get('source_role'))
                if role is None:
                    raise ItemIdentityError('check_items_source_role_invalid')
                authorize_source(source, ref, registry=registry,run_id=run_id,context=context,conn=conn,delivery=delivery)
                if 'page_no' in claim and (type(claim['page_no']) is not int or claim['page_no'] != source.get('page_no')):
                    reason = 'source_page_mismatch'
                else:
                    # Adjacent sent ranges may merge; gaps never merge. No full-text fallback.
                    ranges = []
                    for lo, hi in sorted(window['sent_ranges']):
                        if ranges and lo <= ranges[-1][1]:
                            ranges[-1][1] = max(ranges[-1][1], hi)
                        else:
                            ranges.append([lo, hi])
                    for lo,hi in ranges:
                        resolved, error = registry.resolve_window(ref,start=lo,end=hi)
                        if resolved and item_quote_supported(quote,resolved['excerpt']):
                            # The matched physical window, not invented model offsets.
                            position=resolved['excerpt'].find(quote)
                            if position >= 0:
                                resolved.update(start=lo+position,end=lo+position+len(quote))
                            selected = dict(resolved, quote=quote, role=role,
                                kind='record' if role == 'object_original' else 'kb', origin_run_id=run_id)
                            break
                    if selected is None:
                        reason = 'quote_not_actually_sent'
        if reason:
            rejected.append(dict(index=index, code=reason, claim=deepcopy(claim), role=({'object':'object_original','reference':'reference_original'}.get(
                registry.delivery_windows.get(claim.get('source_ref'),{}).get('source',{}).get('source_role')) if isinstance(claim,dict) and isinstance(claim.get('source_ref'),str) else None)))
        else:
            accepted.append(selected)
    if not isinstance(claims, list):
        rejected.append(dict(code='basis_not_array'))
    return accepted, rejected


def literal_gaps(draft, basis, computed=()):
    from app.services.patient_record_result_contract import _drug_matcher, _check_prose
    records = [dict(excerpt=b['quote']) for b in basis if b['role'] == 'object_original']
    facts = [dict(raw_fields={}, dimension='medication', record_refs=records)]
    matcher, names = _drug_matcher(facts)
    issue = dict(problem=draft['conclusion'], trigger='', reasoning=draft['reason'], recommendation=draft['recommendation'])
    refs = [dict(excerpt=b['quote']) for b in basis if b['role'] == 'reference_original']
    _, gaps = _check_prose(issue, facts, refs, matcher, names, computed)
    return gaps


def render(report):
    c = report['completion']
    lines = ['病历逐项检查报告', '临床状态：待药师审核',
        f"检查完成：{c['status']}；已交代 {c['addressed_pairs']}/{c['expected_pairs']}；已核对 {c['resolved_pairs']}；宿主补缺 {c['host_missing_pairs']}"]
    for item in report['items']:
        lines.extend([f"{item['object_name']} · {item['check_label']} · {LABELS[item['conclusion_code']]}",
            item['conclusion'], '原因：'+item['reason'], '建议：'+item['recommendation']])
        if item.get('proposed_conclusion'):
            lines.append('待核原判断：'+item['proposed_conclusion'])
        for b in item['basis']:
            lines.append(f"{'病历对象原文' if b['role']=='object_original' else '规范资料原文'}：{b.get('document_name','')} 第{b.get('page_no','?')}页\n{b['quote']}")
    return '\n'.join(lines)


def validate_saved(report, *, snapshot=None):
    if not isinstance(report, dict) or report.get('schema_version') != SCHEMA or report.get('record_reading_contract') != MARKER:
        raise ValueError('check_items_saved_contract_invalid')
    coverage = report['coverage_snapshot']
    validate_snapshot(coverage)
    if snapshot is not None and coverage != snapshot:
        raise ValueError('check_items_saved_snapshot_mismatch')
    expected = [(o,c) for o in coverage['object_ids'] for c in coverage['check_ids']]
    items = report.get('items', [])
    if [(i['object_id'],i['check_id']) for i in items] != expected:
        raise ValueError('check_items_saved_pairs_invalid')
    floor = report.get('evidence_floor', {})
    if [(i['object_id'],i['check_id']) for i in floor.get('findings', [])] != expected:
        raise ValueError('check_items_saved_floor_invalid')
    if report.get('clinical_review_status') != 'pending_pharmacist_review' or any(i.get('clinical_review_status') != 'pending_pharmacist_review' for i in items):
        raise ValueError('check_items_saved_review_invalid')
    resolved = sum(i['conclusion_code'] in ('issue','no_concern','not_applicable','out_of_scope') and i['evidence_floor_verdict'] == '已核对依据' for i in items)
    completion = report['completion']
    if (completion['expected_pairs'] != len(expected) or completion['addressed_pairs'] != len(items)
            or completion['resolved_pairs'] != resolved
            or completion['status'] != ('complete' if resolved == len(expected) else 'partial' if resolved else 'not_completed')):
        raise ValueError('check_items_saved_completion_invalid')
    return report


def authorize_source(source, ref, *, registry, run_id, context, conn, delivery):
    from app.services.patient_record_result_contract import _record_ref
    kind=source.get('source_kind')
    if kind=='record':
        if any(source.get(k)!=context.get(k) for k in ('encounter_id','version_id','parse_run_id')):
            raise ItemIdentityError('check_items_record_identity_invalid')
        _,error=_record_ref(conn,run_id,dict(source_ref=ref),model_delivery=delivery)
        if error:
            raise ItemIdentityError(error)
    elif kind=='supplement':
        from app.services.material_blocks.supplements import resolve_ref
        _,error=resolve_ref(conn,run_id,dict(source_ref=ref),
            'reference' if source['source_role']=='reference' else 'patient_data',delivery)
        if error:
            raise ItemIdentityError(error)
    else:
        receipt=registry.get(ref)
        if (receipt is None or receipt.origin_run_id!=run_id or receipt.registry_id!=registry.registry_id
                or source.get('runtime_owner')!='tool_runtime' or source.get('source_role')!='reference'):
            raise ItemIdentityError('check_items_reference_identity_invalid')
        from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope, resolve_retrieval_scope
        from app.services.material_blocks.label_catalog import _host_read
        with _host_read(run_id,context['user_id']):
            scope=resolve_retrieval_scope(conn,AuthorizationContext(kind='skill_run',actor_user_id=context['user_id'],
                persisted_run_id=run_id),RequestedScope(requested_doc_ids=(receipt.document_id,)))
        exact=receipt.exact_evidence_scope
        allowed=[*scope.canonical_scopes,*scope.approved_derived_scopes,*scope.seed_scopes]
        if exact is None or exact not in allowed:
            raise ItemIdentityError('check_items_reference_access_or_content_changed')


def authorize_saved_sources(accumulator):
    seen=set()
    for item in accumulator.item_rows.values():
        for b in item['basis']:
            ref=b['source_ref']
            if ref in seen:
                continue
            seen.add(ref)
            w=accumulator.registry.delivery_windows.get(ref)
            if not w or w['source'].get('general_run_id',w['source'].get('origin_run_id'))!=accumulator.run_id:
                raise ItemIdentityError('check_items_registry_identity_invalid')
            authorize_source(w['source'],ref,registry=accumulator.registry,run_id=accumulator.run_id,
                context=accumulator.item_input.context,conn=accumulator.item_input.conn,delivery=accumulator.item_input.delivery)


def item_quote_supported(quote, excerpt):
    from difflib import SequenceMatcher
    from app.services.table_finding_evidence import _quote_supported, _passage_text, _SUPERSCRIPT
    if not _quote_supported(quote,excerpt):
        return False
    q=_passage_text(quote.translate(_SUPERSCRIPT));e=_passage_text(excerpt.translate(_SUPERSCRIPT))
    offset=e.find(q)
    if offset>=0:
        # Literal token boundaries: 10 cannot be an excerpt from 100.
        if q[0].isascii() and q[0].isalnum() and offset and e[offset-1].isascii() and e[offset-1].isalnum():
            return False
        end=offset+len(q)
        if q[-1].isascii() and q[-1].isalnum() and end<len(e) and e[end].isascii() and e[end].isalnum():
            return False
        if offset and e[offset-1] in '未不无' and q.startswith(('使用','给予','记录','发现','见','存在')):
            return False
        return True
    # Existing typography matcher is retained; deletion of a negation is not typography.
    for tag,a,b,c,d in SequenceMatcher(None,q,e,autojunk=False).get_opcodes():
        if tag!='equal' and any(char in '未不无否' for char in q[a:b]+e[c:d]):
            return False
    return True


def parent_item_gaps(report, parent_version):
    parent=declaration(parent_version)
    findings=[]
    if parent is not None:
        checks={c['check_id']:c for c in parent['checks']}
        for item in report['items']:
            check=checks.get(item['check_id'])
            if check is None:
                continue
            code=item.get('proposed_conclusion_code',item['conclusion_code'])
            required=check['scope_basis_roles'] if code in ('not_applicable','out_of_scope') else check['assessed_basis_roles']
            missing=[r for r in required if item['basis_status'].get(r)!='verified']
            if missing:
                findings.append(dict(object_id=item['object_id'],check_id=item['check_id'],
                    conclusion='组合层需人工',reason='父流程声明要求本项补齐依据角色',verdict='需人工',
                    require='source_text' if 'reference_original' in required else 'record',require_roles=required,
                    basis=[],gap_reasons=['parent_basis_role_missing'],review_reasons=['父流程要求的依据角色未齐'],
                    rejected_citations=[],missing_roles=missing,derived_from='parent_explicit_requirements'))
    return dict(schema_version='evidence_floor/v1',findings=findings,needs_manual=bool(findings))
