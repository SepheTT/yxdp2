"""Explicit item contract on frozen host inputs; no clinical scope rules."""
from copy import deepcopy
from contextlib import nullcontext
import hashlib
import json
import re
from difflib import SequenceMatcher

MARKER = 'bound_document_items_v1'
PER_OBJECT_MARKER = 'bound_document_items_per_object_v1'
ITEM_MARKERS = (MARKER, PER_OBJECT_MARKER)
TABLE_MARKER = 'frozen_table_items_v1'
SCHEMA = 'check_items/v1'
COLUMNS = ['object_id', 'check_id', 'conclusion_code', 'conclusion', 'reason', 'recommendation']
ROLES = ('object_original', 'reference_original')
CODES = ('issue', 'no_concern', 'manual_required', 'not_checked', 'not_applicable', 'out_of_scope')
LABELS = dict(issue='问题提示', no_concern='未见可疑', manual_required='需人工', not_checked='未检查',
              not_applicable='不适用', out_of_scope='范围外')

# A retry changes the submission, never the evidence validators or role policy.
CORRECTABLE_ITEM_GAPS = frozenset({
    'conclusion_reason_inconsistent', 'reference_original_basis_missing',
    'object_original_basis_missing', 'citation_rejected',
    'object_original_not_for_object', 'literal_claim_unverified',
    'normative_original_basis_missing', 'rule_inconsistent', 'reference_tool_basis_missing',
})

CITATION_CORRECTION_REASONS = {
    'quote_not_actually_sent': '引用不是本次实际交付原文中的连续片段；不可拼接或改变项号顺序',
    'source_ref_unknown': '引用编号未在本次运行实际交付，请复制读原文工具返回的编号',
    'source_page_mismatch': '引用页码与该编号原文页码不一致',
    'invalid_basis_claim': '引用格式不合格，须提供source_ref与非空逐字quote，page_no可选且一致',
    'basis_not_array': 'basis须为引用数组',
}


class ItemIdentityError(ValueError):
    """Fatal identity/lifecycle failure, never a local rejected row."""

    def __init__(self, code, **details):
        super().__init__(code)
        self.details = details


# Only citation shape/locator failures are local. Unknown owner errors remain fatal.
LOCAL_RECORD_ERRORS = frozenset({
    'invalid_record_ref', 'invalid_subrange', 'ref_not_delivered', 'locator_or_quality_missing',
    'candidate_not_citable', 'receipt_shape_invalid', 'missing_receipt_or_excerpt',
    'incorrect_explicit_range', 'excerpt_not_literal',
    'ambiguous_excerpt', 'resolved_range_invalid', 'PATIENT_RECORD_SOURCE_INVALID',
})

LOCAL_REFERENCE_ERRORS = frozenset({
    'supplement_ref_invalid', 'supplement_ref_not_delivered', 'supplement_range_not_delivered',
    'supplement_receipt_hash_changed', 'SUPPLEMENT_FILE_ACCESS_DENIED', 'SUPPLEMENT_FILE_EXPIRED',
    'SUPPLEMENT_FILE_HASH_CHANGED', 'SUPPLEMENT_FILE_UNAVAILABLE', 'SUPPLEMENT_PARSE_IDENTITY_CHANGED',
    'SUPPLEMENT_PAGE_HASH_CHANGED',
})


def item_prompt(contract, *, allow_cell_refs=True, one_shot=False):
    from app.services.per_check_packet_contract import CHECK_FIELDS
    # Stored packet content is pending metadata. The legacy v1 loop must not
    # consume a new policy/instruction merely because its DTO can preserve it.
    legacy_checks = [{k: v for k, v in c.items() if k not in CHECK_FIELDS} for c in contract['checks']]
    if contract.get('local_rules'):
        return local_rule_item_prompt(contract, legacy_checks, allow_cell_refs=allow_cell_refs,
                                      one_shot=one_shot)
    from app.services.result_display import display_instruction, display_for
    if not allow_cell_refs:
        basis = '对象原文使用实际送达的source_ref与逐字quote；资料原文使用返回编号与逐字quote。'
    elif one_shot:
        basis = ('对象单元格依据只写 {"cell_ref":"c编号"}，每个单元格一条basis。'
                 '资料原文依据写返回的source_ref和逐字quote。')
    elif contract['object_collection'] == 'table_objects':
        basis = '有cell_refs时，对象原文一律用 cell_ref：{"cell_ref":"c编号"}；不手抄原文，不拼接多个单元格；一个单元格一条basis。资料原文仍用返回编号+逐字quote。'
    else:
        basis = '有cell_refs时对象原文可用{cell_ref:列名或c编号}；仍可source_ref+quote，资料用返回编号+逐字quote。'
    return (display_instruction(display_for(contract)) + '\n[逐项检查合同] 每个对象ID×检查项ID必须交代。'
        + ('调用append_table_rows，只传字符串rows_jsonl。每个检查项写成一行完整JSON对象，'
           '各行用实际换行符LF分隔，字段值内的换行按JSON转义为\\n。不要套数组、加行间逗号或代码围栏。'
           '每行必填check_id、conclusion_code、conclusion、reason、recommendation、basis；'
           '前五个字段为字符串，无建议时recommendation填空串，basis为本项依据数组。单对象可省object_id。'
           if one_shot else '使用append_table_rows分批提交，columns固定为'
           + json.dumps(COLUMNS, ensure_ascii=False) + '（可省略）；单对象cells可省object_id，basis与cells并列。')
        + basis
        + 'quote逐字复制该编号实际交付原文，'
        + ('有据可核的资料页码才填整数page_no，页码不知道就省略page_no。'
           if one_shot else 'page_no可选且须一致。')
        + '只在reason写原文、导航或页码不能替代basis。'
        '判定标准可引用read_skill_rules返回的技能规则原文（作资料原文依据）；规则只说明标准，不证明对象事实。'
        'conclusion_code仅issue/no_concern/manual_required/not_checked/not_applicable/out_of_scope。'
        'reason必须以对应conclusion_code的中文标签开头：'+json.dumps({c:'【'+LABELS[c]+'】' for c in CODES},ensure_ascii=False)
        + ('。' if one_shot else '。缺标签或标签不一致降为需人工；每项每种缺口仅提供一次纠正，以回执correction_rows为准。')
        + '结论和原因非空，需人工、问题和未检查须有建议；不适用/范围外须说明理由，只需对象原文依据。'
        + ('表格有问题须对象原文与规范原文；未见问题按该项no_concern_basis_roles要求，默认仅对象原文，声明reference_original时还须资料原文。' if contract['object_collection'] == 'table_objects' else
         '依据角色由宿主确定。有问题和未见可疑都须对象原文与规范原文。')
        + ('使用已交付原文，一次提交本次清单中的全部检查项。原文可复用于多项。'
           if one_shot else
           '每批建议1至10项，start_row按saved_rows。逐项推进：某项依据取得后立即保存该项，再查下一项，不先查完全部检查项再提交；已交付原文可复用于多项，不为同一主题重复检索。')
        + '严格按技能写明的判定口径下结论：口径已给出结论的情形直接按口径判，不改判需人工；不增设技能未写的例外，不推测对象原文以外的情况。'
        + ('资料不齐时明确写出缺口和需人工核对的内容。提交后由宿主核验并收尾。'
           if one_shot else
           '单项依据或标签失败先保存待人工；仅correction_rows列出的项允许一次完整重交并重新核验全部依据。可补读并引用对应原文，或改判需人工；仅提交收尾禁止补读。start_row仍按saved_rows；最后仅输出{"complete":true}，不得整份报告JSON。')
        + json.dumps(legacy_checks, ensure_ascii=False))


def sent_ranges(window):
    """Merge only authenticated adjacent sent intervals; malformed intervals grant none."""
    ranges = []
    for span in window['sent_ranges']:
        if (not isinstance(span, (list, tuple)) or len(span) != 2
                or any(type(v) is not int for v in span)
                or not window['start'] <= span[0] < span[1] <= window['end']):
            return []
    for lo, hi in sorted(window['sent_ranges']):
        if ranges and lo <= ranges[-1][1]:
            ranges[-1][1] = max(ranges[-1][1], hi)
        else:
            ranges.append([lo, hi])
    return ranges


# A compact snapshot window carries no host provenance; the accepted basis
# takes it from the same receipt authorize_source just verified.
SNAPSHOT_PROVENANCE = ('locator', 'locators', 'original_source_url', 'original_source_urls', 'source_date', 'record_document_id')


def snapshot_provenance(conn, run_id, ref, delivery):
    from app.services.patient_record_result_contract import _record_ref
    record, error = _record_ref(conn, run_id, dict(source_ref=ref), model_delivery=delivery)
    if error or not record or record.get('source_kind') != 'mda_medcase':
        return {}
    return {k: deepcopy(record[k]) for k in SNAPSHOT_PROVENANCE if k in record}


def source_location(source):
    loc=source.get('locator') or {}
    if loc.get('kind')=='snapshot_detail':
        return tuple(loc.get(k) for k in ('kind','version_id','parse_run_id','snapshot_sha256','manifest_sha256','detail_id','unit_id','record_document_id'))
    return (source.get('page_no'),source.get('unit_id'))


def reason_object_claims(draft, snapshot, registry):
    """Recover complete literal quotes only from this frozen object's sent originals."""
    from app.services.table_finding_evidence import _passage_text
    obj = next(o for o in snapshot['objects'] if o['object_id'] == draft['object_id'])
    name = _passage_text(obj.get('name') or '')
    locations = {source_location(s) for s in obj.get('sources') or []}
    if not name or not locations:
        return []
    # Identical names at one locator cannot identify a unique occurrence.
    if any(o['object_id'] != obj['object_id'] and _passage_text(o.get('name') or '') == name
           and locations & {source_location(s) for s in o.get('sources') or []}
           for o in snapshot['objects']):
        return []
    quotes = [next(g for g in m.groups() if g is not None) for m in
              re.finditer(r'“([^”]+)”|「([^」]+)」|"([^"\n]+)"|\'([^\'\n]+)\'', draft['reason'])]
    claims = []
    for quote in dict.fromkeys(quotes):
        if name not in _passage_text(quote):
            continue
        for ref, window in registry.delivery_windows.items():
            source = window['source']
            if (source.get('source_kind') != 'record' or source.get('source_role') != 'object'
                    or source_location(source) not in locations):
                continue
            for lo, hi in sent_ranges(window):
                resolved, _ = registry.resolve_window(ref, start=lo, end=hi)
                # No fuzzy or fragment recovery of an explicitly quoted claim.
                if resolved and quote in resolved['excerpt'] and item_quote_supported(quote, resolved['excerpt']):
                    claims.append(dict(source_ref=ref, quote=quote))
                    break
            else:
                continue
            break
    if not quotes:
        for ref, window in registry.delivery_windows.items():
            source = window['source']
            if (source.get('source_kind') != 'record' or source.get('source_role') != 'object'
                    or source_location(source) not in locations):
                continue
            for lo, hi in sent_ranges(window):
                resolved, _ = registry.resolve_window(ref, start=lo, end=hi)
                text = resolved['excerpt'] if resolved else ''
                if (text and name in _passage_text(text) and text in draft['reason']
                        and item_quote_supported(text, draft['reason'])):
                    claims.append(dict(source_ref=ref, quote=text))
    return claims


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), default=str).encode()).hexdigest()


def declaration(version):
    from app.services.material_blocks.skill_input import config
    version = version or {}
    raw = version.get('output_schema') or version.get('output_schema_json') or {}
    raw = json.loads(raw) if isinstance(raw, str) else raw
    contract = raw.get('result_contract') or {}
    cfg = config(version)
    table_marker = cfg.get('table_review_contract')
    if table_marker is not None:
        if table_marker != TABLE_MARKER or contract.get('schema_version') != SCHEMA:
            raise ValueError('mismatched_check_items_contract')
        if cfg.get('record_reading_contract') in ITEM_MARKERS or contract.get('kind') != 'table_review_report':
            raise ValueError('mismatched_check_items_domain')
        if 'packet_execution' in cfg:
            return validate_declaration(contract)
        from app.services.skill_rule_basis_service import bind_rule_checks
        rules = cfg.get('local_rules', [])
        from app.services.skill_rule_basis_service import SKILL_RULE_BASES, BOUND_REFERENCES_KEY
        if contract.get('skill_rule_basis') in SKILL_RULE_BASES and version.get(BOUND_REFERENCES_KEY) is True:
            rules = []
        bound = bind_rule_checks(validate_declaration(contract), rules)
        if contract.get('skill_rule_basis') in SKILL_RULE_BASES and rules:
            for check in bound['checks']:
                check['_skill_rule_basis'] = True
        return bound
    marker = cfg.get('record_reading_contract')
    if marker not in (None, 'legacy', 'skill_loop_v1', 'bound_document_v1', *ITEM_MARKERS):
        raise ValueError('unsupported_record_reading_contract')
    if marker not in ITEM_MARKERS and contract.get('schema_version') != SCHEMA:
        return None
    if marker not in ITEM_MARKERS or contract.get('schema_version') != SCHEMA:
        raise ValueError('mismatched_check_items_contract')
    if contract.get('kind') != 'patient_record_report':
        raise ValueError('mismatched_check_items_domain')
    if 'packet_execution' in cfg:
        return validate_declaration(contract)
    from app.services.skill_rule_basis_service import bind_rule_checks
    return bind_rule_checks(validate_declaration(contract), cfg.get('local_rules', []))


def normalize_required_reference_tools(tools):
    from app.services.tool_runtime.reference_data_tools import REFERENCE_DATA_TOOLS
    if (not isinstance(tools, list) or not tools
            or any(not isinstance(t, str) or t not in REFERENCE_DATA_TOOLS for t in tools)):
        raise ValueError('no_concern_requires_tools_invalid')
    return list(dict.fromkeys(tools))


def validate_declaration(contract):
    table = contract.get('kind') == 'table_review_report' and contract.get('object_collection') == 'table_objects'
    if 'skill_rule_basis' in contract:
        from app.services.skill_rule_basis_service import SKILL_RULE_BASES
        if not table or contract['skill_rule_basis'] not in SKILL_RULE_BASES:
            raise ValueError('skill_rule_basis_invalid')
    if not table and (contract.get('kind') != 'patient_record_report' or contract.get('object_collection') not in ('medication_entries', 'record_source_rows')):
        raise ValueError('check_items_collection_invalid')
    if contract.get('object_collection') == 'record_source_rows':
        from app.services.packet_fact_preparation import SourceRows
        SourceRows.model_validate(contract.get('source_rows'))
    elif 'source_rows' in contract:
        raise ValueError('record_source_rows_collection_required')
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
        if 'no_concern_requires_tools' in check:
            normalize_required_reference_tools(check['no_concern_requires_tools'])
        if 'supplemental_source_quotes' in check:
            quotes = check['supplemental_source_quotes']
            if (not isinstance(quotes, list) or len(quotes) > 100
                    or any(not isinstance(q, str) or not q.strip() for q in quotes)
                    or len(quotes) != len(set(quotes))):
                raise ValueError('check_items_supplemental_sources_invalid')
        if 'no_concern_allows_local_rule' in check and type(check['no_concern_allows_local_rule']) is not bool:
            raise ValueError('no_concern_allows_local_rule_invalid')
        if contract.get('skill_rule_basis') and (not isinstance(check.get('source_quote'), str)
                or not check['source_quote'].strip() or check.get('no_concern_allows_local_rule') is True):
            raise ValueError('skill_rule_check_source_invalid')
        from app.services.per_check_packet_contract import validate_check_content
        validate_check_content(check)
        for key in ('assessed_basis_roles', 'scope_basis_roles'):
            roles = check.get(key)
            if (not isinstance(roles, list) or not roles or any(not isinstance(r,str) or r not in ROLES for r in roles)
                    or len(set(roles)) != len(roles) or 'object_original' not in roles):
                raise ValueError('check_items_roles_invalid')
        if not table and 'no_concern_basis_roles' in check:
            raise ValueError('check_items_clinical_roles_required')
        if table and check.get('no_concern_basis_roles') not in (['object_original'], ['object_original','reference_original']):
            raise ValueError('check_items_table_roles_invalid')
        if set(check['assessed_basis_roles']) != set(ROLES):
            raise ValueError('check_items_clinical_roles_required')
    from app.services.result_display import normalize_display
    normalized = normalize_display(deepcopy(contract))
    from app.services.per_check_packet_contract import CHECK_FIELDS, validate_check_content
    for check in normalized['checks']:
        check.pop('_local_rule_ids', None)
        check.pop('_skill_rule_basis', None)
        content = validate_check_content(check)
        for key in CHECK_FIELDS:
            check.pop(key, None)
        check.update(content)
        if 'no_concern_requires_tools' in check:
            check['no_concern_requires_tools'] = normalize_required_reference_tools(check['no_concern_requires_tools'])
    return normalized


def table_declaration(checks, *, description):
    """Table objects judged item by item; scope words stay in the rule text the model reads."""
    if not checks:
        raise ValueError('请先核对并确认逐项检查清单')
    return validate_declaration(dict(kind='table_review_report', schema_version=SCHEMA,
        object_collection='table_objects', description=description, export_formats=['xlsx'],
        checks=[dict({k: c[k] for k in ('check_id', 'label', 'instruction', 'source_quote', 'supplemental_source_quotes') if c.get(k)},
                     **({'no_concern_requires_tools': c['no_concern_requires_tools']} if 'no_concern_requires_tools' in c else {}),
                     assessed_basis_roles=list(ROLES), scope_basis_roles=['object_original'],
                     no_concern_basis_roles=c.get('no_concern_basis_roles') or ['object_original'])
                for c in checks]))


def freeze(contract, objects, *, complete, generation, context, version_id):
    if complete is not True or not isinstance(objects, dict) or any(not isinstance(k, str) or not k for k in objects):
        raise ValueError('check_items_objects_incomplete')
    if len(objects) * len(contract['checks']) > 10000:
        raise ValueError('check_items_capacity_exceeded')
    from app.services.result_display import display_for
    snapshot = dict(display=display_for(contract), object_collection=contract['object_collection'], object_ids=list(objects),
        check_ids=[c['check_id'] for c in contract['checks']], object_generation=deepcopy(generation),
        objects=[dict(object_id=k, **{n:deepcopy(v.get(n)) for n in ('name', 'source_role', 'sources')},
            **({n:deepcopy(v.get(n)) for n in ('members', 'raw_fields', 'source_status', 'issues')}
               if contract['object_collection']=='record_source_rows' else {}),
            **({n:deepcopy(v.get(n)) for n in ('field_sources', 'verification')}
               if any(m.get('data_type')=='PDF_TABLE_ROW' for m in v.get('members', [])) else {}))
                 for k,v in objects.items()], checks=deepcopy(contract['checks']),
        **({'table_ref':deepcopy(context['table_ref'])} if contract['object_collection'] == 'table_objects' else
           {'encounter_ref':{k:context[k] for k in ('encounter_id', 'version_id')}}),
        run_id=context['general_run_id'], skill_version_id=version_id)
    if contract.get('skill_rule_basis'):
        snapshot['skill_rule_basis'] = contract['skill_rule_basis']
    if context.get('material_gaps'):
        snapshot['material_gaps'] = deepcopy(context['material_gaps'])
    if contract.get('local_rules'):
        snapshot['local_rule_snapshot'] = dict(skill_version_id=version_id,rules=deepcopy(contract['local_rules']))
    snapshot['snapshot_hash'] = digest(snapshot)
    return snapshot


def validate_snapshot(snapshot):
    if digest({k:v for k,v in snapshot.items() if k != 'snapshot_hash'}) != snapshot.get('snapshot_hash'):
        raise ItemIdentityError('check_items_snapshot_invalid')


def closest_quote_hint(quote, excerpts):
    """Suggest only a continuous slice of an authorized, actually sent range.

    Similarity teaches copying; it never makes a rejected citation valid.
    """
    best = None
    for text in excerpts:
        blocks = SequenceMatcher(None, quote, text, autojunk=False).get_matching_blocks()
        # Anchor at matching blocks, rather than compare every possible window.
        anchors = sorted(blocks, key=lambda b: b.size, reverse=True)[:16]
        starts = {max(0, b.b - b.a + shift) for b in anchors if b.size
                  for shift in (-1, 0, 1)}
        for start in sorted(starts):
            for length in (len(quote), len(quote) - 1, len(quote) + 1):
                candidate = text[start:start + length]
                if not candidate:
                    continue
                matcher = SequenceMatcher(None, quote, candidate, autojunk=False)
                score = matcher.ratio()
                if score < 0.6 or sum(b.size for b in matcher.get_matching_blocks()) < 2:
                    continue
                rank = (score, -abs(len(quote) - len(candidate)))
                if best is None or rank > best[0]:
                    best = rank, candidate
    if best is None:
        return {}
    candidate = best[1]
    first = next((i for i, (a, b) in enumerate(zip(quote, candidate)) if a != b),
                 min(len(quote), len(candidate)))
    # Include the differing character even for a long citation. The displayed
    # slice remains independently citable at the same source_ref.
    start = max(0, min(first - 80, len(candidate) - 240))
    excerpt = candidate[start:start + 240]
    return dict(suggested_quote=excerpt, first_difference_position=first + 1,
        correction_hint=f'引文第{first + 1}字起与该编号已交付原文不同；'
            + '请照抄这段原文（连续片段）：' + json.dumps(excerpt, ensure_ascii=False))


def resolve_item_basis(claims, *, registry, run_id, context, conn, delivery, source_ranges=None, packet_scope=False, check_id=None, cell_locations=None):
    """Resolve sent intervals, optionally narrowed by host-owned original rows.

    Row boundaries must survive adjacent-send merging: typography normalization
    must not join two objects' numeric tokens or select a duplicate in another
    row. The restriction never grants bytes absent from actual transport.
    Domain owners remain authority for ACL; model offsets are not accepted.
    """
    from app.services.patient_record_result_contract import _record_ref
    accepted, rejected = [], []
    if registry is None or registry.run_id != run_id or not registry.windowed_delivery:
        raise ItemIdentityError('check_items_registry_identity_invalid')
    for index, claim in enumerate(claims if isinstance(claims, list) else []):
        reason, selected = None, None
        correction = {}
        if (not isinstance(claim, dict) or set(claim) - {'source_ref', 'quote', 'page_no'}
                or not isinstance(claim.get('source_ref'), str) or not isinstance(claim.get('quote'), str)
                or not claim['quote'].strip()):
            reason = 'invalid_basis_claim'
        else:
            ref, quote = claim['source_ref'], claim['quote']
            window = registry.delivery_windows.get(ref)
            if not window:
                # Domain lookup distinguishes invented from genuine foreign receipts.
                _, error = (None, None) if context.get('table_ref') else _record_ref(conn, run_id, dict(source_ref=ref), model_delivery=delivery)
                if error and error not in LOCAL_RECORD_ERRORS:
                    raise ItemIdentityError(error, source_ref=ref)
                reason = 'source_ref_unknown'
            else:
                source = window['source']
                if hashlib.sha256(window['text'].encode()).hexdigest()!=window['text_hash'] or len(window['text'])!=window['end']-window['start']:
                    raise ItemIdentityError('check_items_window_hash_invalid')
                if source.get('general_run_id', source.get('origin_run_id')) != run_id:
                    raise ItemIdentityError('check_items_source_run_invalid')
                role = {'object':'object_original', 'reference':'reference_original', 'local_rule':'local_rule_original'}.get(source.get('source_role'))
                if role is None:
                    raise ItemIdentityError('check_items_source_role_invalid')
                reason = authorize_source(source, ref, registry=registry,run_id=run_id,context=context,conn=conn,delivery=delivery)
                if role == 'local_rule_original' and check_id not in source.get('check_ids', []):
                    reason = 'local_rule_not_for_check'
                if reason:
                    pass
                elif not packet_scope and 'page_no' in claim and (type(claim['page_no']) is not int or claim['page_no'] != source.get('page_no')):
                    reason = 'source_page_mismatch'
                else:
                    # Adjacent sent ranges may merge; gaps never merge. No full-text fallback.
                    ranges = sent_ranges(window)
                    if source_ranges is not None:
                        ranges = [(max(lo,a),min(hi,b)) for a,b in source_ranges.get(ref,[])
                                  for lo,hi in ranges if max(lo,a)<min(hi,b)]
                    excerpts = []
                    for lo,hi in ranges:
                        resolved, error = registry.resolve_window(ref,start=lo,end=hi)
                        if resolved:
                            excerpts.append(resolved['excerpt'])
                        if resolved and (quote in resolved['excerpt'] if packet_scope or role == 'local_rule_original' else item_quote_supported(quote,resolved['excerpt'])):
                            # The matched physical window, not invented model offsets.
                            position=item_quote_offset(quote,resolved['excerpt'])
                            if position < 0:
                                position=resolved['excerpt'].find(quote)
                            if position >= 0:
                                resolved.update(start=lo+position,end=lo+position+len(quote))
                            selected = dict(resolved, quote=quote, role=role,
                                kind=('table_object' if source.get('source_kind') == 'table_object' else 'record') if role == 'object_original' else 'skill_rule' if role == 'local_rule_original' else 'kb', origin_run_id=run_id)
                            if selected['kind'] == 'record' and selected.get('page_no') is None and 'locator' not in selected:
                                selected.update(snapshot_provenance(conn, run_id, ref, delivery))
                            break
                    if selected is None:
                        reason = 'quote_not_actually_sent'
                        correction = closest_quote_hint(quote, excerpts)
        if reason:
            rejected.append(dict(index=index, code=reason, claim=deepcopy(claim), **correction, role=({'object':'object_original','reference':'reference_original','local_rule':'local_rule_original'}.get(
                registry.delivery_windows.get(claim.get('source_ref'),{}).get('source',{}).get('source_role')) if isinstance(claim,dict) and isinstance(claim.get('source_ref'),str) else None)))
        else:
            # Display metadata comes only from the host's frozen-cell expansion. Evidence
            # acceptance above still uses exactly the original source_ref + quote claim.
            selected.update(deepcopy((cell_locations or {}).get(index, {})))
            accepted.append(selected)
    if not isinstance(claims, list):
        rejected.append(dict(code='basis_not_array'))
    return accepted, rejected


def literal_gaps(draft, basis, computed=(), *, searches=()):
    from app.services.patient_record_result_contract import _drug_matcher, _check_prose
    records = [dict(excerpt=b['quote']) for b in basis if b['role'] == 'object_original']
    facts = [dict(raw_fields={}, dimension='medication', record_refs=records)]
    matcher, names = _drug_matcher(facts)
    issue = dict(problem=draft['conclusion'], trigger='', reasoning=draft['reason'], recommendation=draft['recommendation'])
    refs = [dict(excerpt=b['quote']) for b in basis if b['role'] == 'reference_original']
    # Rule words authorize standards only. Literal attributed rule originals
    # may carry thresholds; residual patient assertions still need object facts.
    local = [b.get('excerpt', b['quote']) for b in basis if b['role'] == 'local_rule_original']
    if local:
        issue = {k:v for k,v in issue.items()}
        for key in issue:
            for quote in sorted(local, key=len, reverse=True):
                for match in reversed(list(re.finditer(re.escape(quote), issue[key]))):
                    # A short rule like '3天' is also a possible patient claim.
                    # Only explicit normative attribution exempts its threshold.
                    attributed = re.match(r'^(?:本院(?:规则|规定)|规则原文)', quote.lstrip()) or re.search(
                        r'(?:本院(?:规则|规定)|规则原文)[:：\s]*$', issue[key][:match.start()])
                    if attributed:
                        issue[key] = issue[key][:match.start()] + issue[key][match.end():]
    _, gaps = _check_prose(issue, facts, refs, matcher, names, computed, searches=searches)
    return gaps


def render(report):
    if report.get('evidence_policy') == 'layered_evidence/v1':
        from app.services.packet_layered_evidence import render as render_layered
        return render_layered(report)
    c = report['completion']
    table = report.get('table_review_contract') == TABLE_MARKER
    from app.services.runtime_limits import completion_summary
    lines = [completion_summary(report), '表格逐项检查报告' if table else '病历逐项检查报告', '临床状态：待药师审核',
        '仅表示引文与原文一致，不代表数值计算和推理已核对。',
        f"已交代 {c['addressed_pairs']}/{c['expected_pairs']}；已核对 {c['resolved_pairs']}；宿主补缺 {c['host_missing_pairs']}"]
    if report.get('object_scope'):
        lines.append(report.get('overall_verdict') or f"范围已核对 {c.get('scope_checked_pairs',0)}；检查已执行 {c.get('assessed_pairs',0)}")
        usage=report['object_scope'].get('call_usage')
        if usage:
            lines.append(f"范围调用 {usage['http_attempts']} 次（真实审计）")
        # One count line; names stay so the pharmacist can verify what was excluded.
        excluded = [d for d in report['object_scope']['decisions'] if d['decision'] == 'out_of_scope']
        names = [d['items'][0]['object_name'] if d.get('items') else d['object_id'] for d in excluded]
        lines.append(f"范围外对象 {len(excluded)} 个（已核范围，未执行后续检查，待药师核对）" + ('：' + '、'.join(names) if names else ''))
    from app.services.result_display import partition_items
    shown, counts = partition_items(report['items'], report.get('display'))
    lines.append(' · '.join(f'{LABELS.get(k,k)} {v} 项' for k,v in counts.items()))
    if report['items'] and counts.get('no_concern') == len(report['items']):
        lines.append(f'未发现问题（共 {len(report["items"])} 项）')
    for item in shown:
        lines.extend([f"{item['object_name']} · {item['check_label']} · {LABELS[item['conclusion_code']]}",
            item['conclusion'], '原因：'+item['reason'], '建议：'+item['recommendation']])
        if item.get('evidence_floor_verdict'):
            lines.append('引文核对：' + ('引文已核对' if item['evidence_floor_verdict'] == '已核对依据' else item['evidence_floor_verdict']))
        if item.get('proposed_conclusion'):
            lines.append('待核原判断：'+item['proposed_conclusion'])
        for b in item['basis']:
            if b['role'] == 'local_rule_original':
                label = '技能规则原文' if b.get('rule_origin') == 'skill_check' else '本院规则原文'
                lines.append(f"{label}：{b['rule_id']} · 技能版本 {b['skill_version_id']} · {b.get('document_name','')}\n{b['quote']}")
                continue
            if report['coverage_snapshot'].get('local_rule_snapshot'):
                label = '对象原文' if b['role'] == 'object_original' else '指南·说明书原文'
                lines.append(f"{label}：{b.get('document_name','')} {__import__('app.services.patient_record_runtime_source',fromlist=['location_text']).location_text(b)}\n{b['quote']}")
                continue
            lines.append(f"{('表格对象原文' if table else '病历对象原文') if b['role']=='object_original' else '规范资料原文'}：{b.get('document_name','')} {__import__('app.services.patient_record_runtime_source',fromlist=['location_text']).location_text(b)}\n{b['quote']}")
    return '\n'.join(lines)


def verify_saved_snapshot(report, snapshot):
    if snapshot is not None and report['coverage_snapshot'] != snapshot:
        if report.get('evidence_policy') == 'layered_evidence/v1':
            raise ValueError('packet_saved_snapshot_mismatch')
        raise ValueError('check_items_saved_snapshot_mismatch')


def validate_saved(report, *, snapshot=None):
    if isinstance(report, dict) and report.get('evidence_policy') == 'layered_evidence/v1':
        from app.services.packet_layered_evidence import validate_saved as validate_layered
        return validate_layered(report, snapshot)
    if not isinstance(report, dict) or report.get('schema_version') != SCHEMA or not (report.get('record_reading_contract') == MARKER or report.get('table_review_contract') == TABLE_MARKER):
        raise ValueError('check_items_saved_contract_invalid')
    coverage = report['coverage_snapshot']
    table = report.get('table_review_contract') == TABLE_MARKER
    if table != (coverage.get('object_collection') == 'table_objects') or (table and report.get('table_ref') != coverage.get('table_ref')):
        raise ValueError('check_items_saved_domain_invalid')
    validate_snapshot(coverage)
    verify_saved_snapshot(report, snapshot)
    expected = [(o,c) for o in coverage['object_ids'] for c in coverage['check_ids']]
    items = report.get('items', [])
    if [(i['object_id'],i['check_id']) for i in items] != expected:
        raise ValueError('check_items_saved_pairs_invalid')
    floor = report.get('evidence_floor', {})
    if [(i['object_id'],i['check_id']) for i in floor.get('findings', [])] != expected:
        raise ValueError('check_items_saved_floor_invalid')
    if report.get('clinical_review_status') != 'pending_pharmacist_review' or any(i.get('clinical_review_status') != 'pending_pharmacist_review' for i in items):
        raise ValueError('check_items_saved_review_invalid')
    from app.services.evidence_floor_service import reference_tool_gaps, reference_review_reason, REFERENCE_TOOL_GAPS
    checks = {c['check_id']: c for c in coverage['checks']}
    for item, finding in zip(items, floor['findings']):
        check = checks[item['check_id']]
        proposed = item.get('proposed_conclusion_code', item['conclusion_code'])
        if check.get('no_concern_requires_tools') and proposed == 'no_concern':
            if set(item.get('host_reference_checks', {})) != set(check['no_concern_requires_tools']):
                raise ValueError('check_items_saved_reference_checks_missing')
        gaps = reference_tool_gaps(item, check, item['basis'])
        reasons = [reference_review_reason(g, item) for g in gaps]
        if any(set(entry['gap_reasons']) & REFERENCE_TOOL_GAPS != set(gaps)
               or any(r not in entry['review_reasons'] for r in reasons) for entry in (item, finding)):
            raise ValueError('check_items_saved_reference_gaps_invalid')
        if gaps and (item['conclusion_code'] != 'manual_required' or finding['verdict'] != '需人工'):
            raise ValueError('check_items_saved_reference_verdict_invalid')
    resolved = sum(i['conclusion_code'] in ('issue','no_concern','not_applicable','out_of_scope') and i['evidence_floor_verdict'] == '已核对依据' for i in items)
    completion = report['completion']
    if (completion['expected_pairs'] != len(expected) or completion['addressed_pairs'] != len(items)
            or completion['resolved_pairs'] != resolved
            or completion['status'] != ('complete' if resolved == len(expected) else 'partial' if resolved else 'not_completed')):
        raise ValueError('check_items_saved_completion_invalid')
    if report.get('object_scope') is not None:
        host = sum(i.get('origin')=='host_scope' for i in items)
        if completion.get('host_scope_pairs') != host or completion.get('scope_checked_pairs') != host:
            raise ValueError('check_items_scope_counts_invalid')
        excluded = [d for d in report['object_scope']['decisions'] if d['decision']=='out_of_scope']
        if (len({d['object_id'] for d in excluded}) != len(excluded)
                or [d['object_id'] for d in report['object_scope']['decisions']] != coverage['object_ids']
                or completion.get('scope_excluded_objects') != len(excluded)
                or report['object_scope'].get('excluded_objects') != len(excluded)
                or completion.get('uncertain_objects') != sum(d['decision']=='uncertain' for d in report['object_scope']['decisions'])
                or completion.get('assessed_pairs') != sum(i.get('origin')=='model' and i['conclusion_code'] in ('issue','no_concern') for i in items)
                or host != len(excluded)*len(coverage['check_ids'])
                or any(d.get('check_ids') != coverage['check_ids'] for d in excluded)):
            raise ValueError('check_items_scope_coverage_invalid')
        if len(excluded)==len(coverage['object_ids']) and report.get('overall_verdict')!='本技能无范围内对象':
            raise ValueError('check_items_scope_verdict_invalid')
    if table and report.get('overall_verdict') != table_item_verdict(items):
        raise ValueError('check_items_saved_verdict_invalid')
    return report


def authorize_source(source, ref, *, registry, run_id, context, conn, delivery, require_package_pin=False):
    from app.services.patient_record_result_contract import _record_ref
    kind=source.get('source_kind')
    if kind == 'skill_rule':
        from app.services.skill_rule_basis_service import authorize_rule_source
        return authorize_rule_source(source, ref, registry=registry, run_id=run_id)
    if kind == 'table_object':
        if not context.get('table_ref') or source.get('table_ref') != context['table_ref'] or source.get('source_role') != 'object':
            return 'table_object_identity_invalid'
        if source.get('runtime_owner') != 'tool_runtime':
            return 'table_object_identity_invalid'
    elif kind=='record':
        keys = ('encounter_id','version_id','parse_run_id')
        mismatched = [k for k in keys if source.get(k) is not None and source[k] != context.get(k)]
        if mismatched:
            raise ItemIdentityError('check_items_record_identity_invalid', source_ref=ref, mismatched_fields=mismatched)
        record,error=_record_ref(conn,run_id,dict(source_ref=ref),model_delivery=delivery)
        # The receipt is the authority; a compact window carries only some of
        # these fields, and each one it does carry must match the receipt.
        if not error and record and record.get('source_kind')=='mda_medcase' and (source.get('unit_id')!=record.get('unit_id') or any(
                k in source and source[k]!=record.get(k) for k in ('locator','locators','original_source_url','original_source_urls','page_no'))):
            raise ItemIdentityError('check_items_record_identity_invalid',source_ref=ref)
        if error:
            if error in LOCAL_RECORD_ERRORS:
                return error
            raise ItemIdentityError(error, source_ref=ref)
        if any(source.get(k) is None for k in keys):
            return 'record_identity_missing'
    elif kind=='supplement':
        from app.services.material_blocks.supplements import resolve_ref
        from fastapi import HTTPException
        try:
            _,error=resolve_ref(conn,run_id,dict(source_ref=ref),
                'reference' if source['source_role']=='reference' else 'patient_data',delivery)
        except (ValueError, HTTPException) as exc:
            error = str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
            if source['source_role']=='reference' and error in LOCAL_REFERENCE_ERRORS:
                return error
            raise ItemIdentityError(error, source_ref=ref) from exc
        if error:
            if source['source_role']=='reference' and error in LOCAL_REFERENCE_ERRORS:
                return error
            raise ItemIdentityError(error, source_ref=ref)
    else:
        receipt=registry.get(ref)
        if (receipt is None or receipt.origin_run_id!=run_id or receipt.registry_id!=registry.registry_id
                or source.get('runtime_owner')!='tool_runtime' or source.get('source_role')!='reference'):
            raise ItemIdentityError('check_items_reference_identity_invalid')
        from app.services.tool_runtime.reference_data_tools import REFERENCE_DATA_TOOLS, receipt_current
        if source.get('channel') in REFERENCE_DATA_TOOLS:
            # Declared lookup windows bind the package content, including same-version replacements.
            current = receipt_current(receipt, require_package_pin=True) if require_package_pin else receipt_current(receipt)
            return None if current else 'check_items_reference_access_or_content_changed'
        from app.services import reference_lookup
        if source.get('channel') == reference_lookup.CHANNEL:
            # Declared reference packages: the minting adapter owns currency.
            return None if reference_lookup.receipt_current(receipt) else 'check_items_reference_access_or_content_changed'
        if source.get('channel') == 'read_skill_rules':
            from app.services.skill_rule_basis_service import SKILL_RULE_BASES
            if context.get('skill_rule_basis') in SKILL_RULE_BASES:
                return 'skill_rule_reference_not_allowed'
            # The run's own frozen skill text: the receipt identity above already binds it to this run.
            return None
        from app.services.document_retrieval_gateway import (
            AuthorizationContext, RequestedScope, resolve_retrieval_scope, DocumentRetrievalGatewayError,
        )
        from app.services.material_blocks.label_catalog import _host_read
        # Ordinary KB search uses the child's frozen binding intersection.
        # Only confirmed-card reads use the separate frozen label catalogue.
        # The channel is host-owned and survives the sealed delivery snapshot.
        purpose = (_host_read(run_id,context['user_id'])
                   if source.get('channel') == 'confirmed_label' else nullcontext())
        try:
            with purpose:
                scope=resolve_retrieval_scope(conn,AuthorizationContext(kind='skill_run',actor_user_id=context['user_id'],
                    persisted_run_id=run_id),RequestedScope(requested_doc_ids=(receipt.document_id,)))
        except (DocumentRetrievalGatewayError, ValueError) as exc:
            if str(exc) in ('document_scope_unknown', 'projection_scope_missing',
                            'unclassified_evidence_tier', 'label_catalog_scope_unavailable'):
                return 'check_items_reference_access_or_content_changed'
            raise ItemIdentityError(str(exc), source_ref=ref) from exc
        exact=receipt.exact_evidence_scope
        allowed=[*scope.canonical_scopes,*scope.approved_derived_scopes,*scope.seed_scopes]
        if exact is None or exact not in allowed:
            return 'check_items_reference_access_or_content_changed'


def authorize_saved_sources(accumulator, *, checked=None):
    if accumulator.item_snapshot.get('packet_v2') is not None:
        from app.services.packet_layered_evidence import revalidate
        return revalidate(accumulator)
    from app.services.evidence_floor_service import qualify_item
    checked={} if checked is None else checked
    checks={c['check_id']:c for c in accumulator.item_snapshot['checks']}
    for key, item in list(accumulator.item_rows.items()):
        accepted, rejected = [], []
        for b in item['basis']:
            ref=b['source_ref']
            if ref not in checked:
                w=accumulator.registry.delivery_windows.get(ref)
                if not w or w['source'].get('general_run_id',w['source'].get('origin_run_id'))!=accumulator.run_id:
                    raise ItemIdentityError('check_items_registry_identity_invalid', source_ref=ref)
                checked[ref]=authorize_source(w['source'],ref,registry=accumulator.registry,run_id=accumulator.run_id,
                    context=accumulator.item_input.context,conn=accumulator.item_input.conn,delivery=accumulator.item_input.delivery)
            if checked[ref]:
                rejected.append(dict(code=checked[ref], role=b['role'], claim=dict(source_ref=ref,quote=b['quote'])))
            else:
                accepted.append(b)
        if rejected:
            draft={k:item[k] for k in COLUMNS}
            if 'host_reference_checks' in item:
                draft['host_reference_checks'] = deepcopy(item['host_reference_checks'])
            draft['conclusion_code']=item.get('proposed_conclusion_code',item['conclusion_code'])
            draft['conclusion']=item.get('proposed_conclusion',item['conclusion'])
            updated,finding=qualify_item(draft,checks[key[1]],accepted,
                [*item['rejected_citations'],*rejected],item['unverified_mentions'],item['gap_reasons'],
                object_collection=accumulator.item_snapshot['object_collection'])
            updated={**item, **updated, 'origin':item['origin']}
            accumulator.item_rows[key],accumulator.item_findings[key]=updated,finding


def item_quote_offset(quote, excerpt):
    """First literal occurrence that is a whole token and not negated, else -1.

    Every occurrence is tried: 2 quoted from 数量：2 must not fail because an
    earlier 2 sits inside 2026.
    """
    offset=excerpt.find(quote)
    while offset>=0:
        end=offset+len(quote)
        # Literal token boundaries: 10 cannot be an excerpt from 100.
        if not (quote[0].isascii() and quote[0].isalnum() and offset and excerpt[offset-1].isascii() and excerpt[offset-1].isalnum()
                or quote[-1].isascii() and quote[-1].isalnum() and end<len(excerpt) and excerpt[end].isascii() and excerpt[end].isalnum()
                or offset and excerpt[offset-1] in '未不无' and quote.startswith(('使用','给予','记录','发现','见','存在'))):
            return offset
        offset=excerpt.find(quote,offset+1)
    return -1


def item_quote_supported(quote, excerpt):
    from difflib import SequenceMatcher
    from app.services.table_finding_evidence import _quote_supported, _passage_text, _SUPERSCRIPT
    if not _quote_supported(quote,excerpt):
        return False
    # A line or tab separates source rows/cells, even after typography cleanup.
    # Removing it would turn "26\nRB001" into one ASCII token, rejecting a real
    # row quote, or make "10\n0" support the invented number "100".
    def normalized(text):
        text = re.sub(r'\r\n?', '\n', text.translate(_SUPERSCRIPT))
        return ''.join(part if part in ('\n', '\t') else _passage_text(part)
                       for part in re.split(r'([\n\t])', text))
    # _quote_parts strips outer whitespace too. Check the content's own token
    # boundary so a trailing line/tab cannot hide "10" being taken from "100".
    q=normalized(quote).strip('\n\t');e=normalized(excerpt)
    if q in e:
        return item_quote_offset(q,e) >= 0
    # Existing typography matcher is retained; deletion of a negation is not typography.
    for tag,a,b,c,d in SequenceMatcher(None,q,e,autojunk=False).get_opcodes():
        if tag!='equal' and any(char in '未不无否' for char in q[a:b]+e[c:d]):
            return False
        # The near-verbatim fallback must not silently delete a boundary inside
        # the claimed span. Source rows before/after that span are irrelevant.
        if tag!='equal' and (any(char in '\n\t' for char in q[a:b])
                or 0<a<len(q) and any(char in '\n\t' for char in e[c:d])):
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
            required=(check['no_concern_basis_roles'] if code=='no_concern' and 'no_concern_basis_roles' in check else
                check['scope_basis_roles'] if code in ('not_applicable','out_of_scope') else check['assessed_basis_roles'])
            missing=[r for r in required if item['basis_status'].get(r)!='verified']
            if missing:
                findings.append(dict(object_id=item['object_id'],check_id=item['check_id'],
                    conclusion='组合层需人工',reason='父流程声明要求本项补齐依据角色',verdict='需人工',
                    require='source_text' if 'reference_original' in required else 'record',require_roles=required,
                    basis=[],gap_reasons=['parent_basis_role_missing'],review_reasons=['父流程要求的依据角色未齐'],
                    rejected_citations=[],missing_roles=missing,derived_from='parent_explicit_requirements'))
    return dict(schema_version='evidence_floor/v1',findings=findings,needs_manual=bool(findings))


def object_basis_present(snapshot, object_id, basis, registry, *, parent_snapshot=None):
    """For opt-in children, context originals cannot replace this object's row."""
    obj = next(o for o in snapshot['objects'] if o['object_id'] == object_id)
    from app.services.table_finding_evidence import _passage_text
    for claim in basis:
        if claim['role'] != 'object_original':
            continue
        loc = source_location(claim)
        sources = [s for s in obj.get('sources') or [] if source_location(s) == loc]
        if not sources:
            continue
        window = registry.delivery_windows.get(claim['source_ref'], {})
        rows = window.get('source', {}).get('table_rows') or []
        row_ids = {s['row_no'] for s in sources if s.get('row_no') is not None}
        if rows and row_ids:
            if any(r['row_no'] in row_ids and r['start'] <= claim['start'] < claim['end'] <= r['end'] for r in rows):
                return True
        else:
            spans = [(s['char_start'],s['char_end']) for s in sources
                if type(s.get('char_start')) is int and type(s.get('char_end')) is int]
            if spans:
                if any(lo <= claim['start'] < claim['end'] <= hi for lo,hi in spans):
                    return True
            elif _passage_text(obj.get('name') or '') and _passage_text(obj['name']) in _passage_text(claim['quote']):
                ambiguous = any(other['object_id'] != object_id and _passage_text(other.get('name') or '') == _passage_text(obj['name'])
                    and any(source_location(s) == loc for s in other.get('sources') or [])
                    for other in (parent_snapshot or snapshot)['objects'])
                if not ambiguous:
                    return True
    return False


def table_host_input(conn, run_id, user_input, binding=None):
    """Read the parent's immutable table object, or freeze an entered-text object.

    A batch selector is host supplied, never a model identity claim. For a direct
    text run the input hash identifies an entered-text file; line numbers are
    text coordinates, not fabricated spreadsheet coordinates.
    """
    from app.core.database import fetch_one, loads_json
    from app.services.table_prescription_material import frozen_source_identity
    if binding is None:
        text = str(user_input or '')
        if not text.strip():
            raise ItemIdentityError('check_items_table_input_missing')
        identity = digest(text)
        return dict(item_key=identity, file_id='input:'+identity, file_hash=identity,
            sheet='输入文字', source_type='entered_text', row_indices=[1],
            rows=[dict(row=1, original_text=text)], gaps=[])
    if binding.get('kind') == 'workspace_trial':
        from app.services.authoring_workspace_table import frozen_run_source
        return frozen_run_source(conn, run_id, binding)[1]
    child = fetch_one(conn, 'SELECT parent_run_id,user_id FROM general_runs WHERE run_id=%s', (run_id,))
    if not child or child['parent_run_id'] != binding['parent_run_id']:
        raise ItemIdentityError('check_items_table_parent_invalid')
    from app.services.table_review_service import execution_access
    _, error = execution_access(conn, binding['parent_run_id'], child['user_id'])
    if error:
        raise ItemIdentityError('check_items_table_access_invalid')
    row = fetch_one(conn, """SELECT * FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND profile='user_table_review/v1' AND item_key=%s""",
        (binding['parent_run_id'], binding['item_key']))
    if not row:
        raise ItemIdentityError('check_items_table_object_missing')
    saved_child = loads_json(row.get('result_json'), {}).get('child_run') or {}
    if saved_child.get('run_id') != run_id:
        raise ItemIdentityError('check_items_table_child_invalid')
    obj = loads_json(row['frozen_input_json'], {})
    if obj.get('item_key') != binding['item_key']:
        raise ItemIdentityError('check_items_table_file_invalid')
    try:
        return dict(obj, **frozen_source_identity(obj))
    except (KeyError, TypeError, ValueError) as exc:
        raise ItemIdentityError('check_items_table_file_invalid') from exc


def bind_table_input(accumulator, obj, *, conn, user_id, budget, steps, version_id, revalidate=None,
                     compact=False):
    """Domain input adapter over the shared registry/delivery/accumulator."""
    from types import SimpleNamespace
    from app.services.tool_runtime.document_delivery import DocumentDelivery
    from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
    from app.services.table_submission_codec import cell_locators, table_row_original
    registry = accumulator.registry or HostReceiptRegistry(request_id=accumulator.run_id,
        scope=SCOPE_SKILL_KB, run_id=accumulator.run_id)
    registry.windowed_delivery = True
    table_ref = {k:deepcopy(obj[k]) for k in ('file_id','file_hash','sheet','item_key','row_indices','source_type')}
    delivery = DocumentDelivery(registry,budget,steps)
    context = dict(general_run_id=accumulator.run_id,user_id=user_id,table_ref=table_ref)
    if 'unreadable_cells' in obj:
        context['material_gaps'] = deepcopy(obj.get('gaps') or [])
    if accumulator.item_contract.get('skill_rule_basis'):
        context['skill_rule_basis'] = accumulator.item_contract['skill_rule_basis']
    originals, sources = [], []
    for row in obj['rows']:
        # Calculation receipts never masquerade as input originals.
        text = table_row_original(row)
        if not text:
            continue
        ref = 'table_'+digest([accumulator.run_id,table_ref,row['row'],text])
        source = dict(source_ref=ref,source_kind='table_object',source_role='object',
            runtime_owner='tool_runtime',origin_run_id=accumulator.run_id,general_run_id=accumulator.run_id,
            table_ref=deepcopy(table_ref),object_id=obj['item_key'],unit_id=ref,
            document_name=obj['sheet'],file_id=obj['file_id'],row=row['row'],
            column_name='对象原文',value=text,**({'fields': deepcopy(row['fields'])} if row.get('fields') else {}),
            location=dict(sheet=obj['sheet'],row=row['row']),start=0)
        registry.prepare_window(ref,start=0,end=len(text),text=text,source=source)
        registry.return_window(ref)
        originals.append(dict(source=source,text=text))
        sources.append(dict(unit_id=ref,page_no=None,char_start=0,char_end=len(text),row_no=row['row']))
    delivery.expected={obj['item_key']:dict(name=obj.get('group_key') or obj['item_key'],source_role='table',sources=sources)}
    delivery.expected_complete=True
    accumulator.item_input=SimpleNamespace(conn=conn,context=context,delivery=delivery,registry=registry,input_gaps=deepcopy(obj.get('gaps') or []),
        frozen_object=deepcopy(obj),table_binding=None)
    accumulator.registry=registry
    accumulator.item_snapshot=freeze(accumulator.item_contract,delivery.expected,complete=True,
        generation=dict(input_hash=digest(obj)),context=context,version_id=version_id)
    frozen=deepcopy(obj)
    def check_identity():
        if revalidate is not None and revalidate() != frozen:
            raise ItemIdentityError('check_items_table_input_changed')
    accumulator.item_revalidate=check_identity
    budget.bind_delivery(delivery)
    accumulator.bind_budget(budget,steps)
    cell_refs = cell_locators(obj)
    accumulator.allow_cell_refs = bool(cell_refs)
    snapshot = accumulator.item_snapshot
    if compact:
        # The first-judgment instructions carry check definitions. The full
        # immutable snapshot stays available to the host and the ledger.
        snapshot = {key: snapshot[key] for key in ('object_ids', 'check_ids')}
        originals = [dict(source_ref=entry['source']['source_ref'], row=entry['source']['row'],
                          text=entry['text']) for entry in originals]
    return dict(role='user',content=json.dumps(dict(coverage_snapshot=snapshot,
        cell_refs=cell_refs, table_originals=originals,notice='仅table_originals是审核对象原文；检查清单和任务要求不是依据。'),ensure_ascii=False))


def table_item_verdict(items):
    """Project sealed enum decisions. Evidence qualification has already finished."""
    if any(i['conclusion_code']=='issue' for i in items):
        return '不合理'
    if not items or any(i['conclusion_code'] in ('manual_required','not_checked') for i in items):
        return '需人工'
    return '合理'


def observed_reference_checks(check, *, reference_tools_called, reference_tools_unverified,
                              reference_tools_hit=frozenset()):
    """Snapshot only host observations available at the current submission/finalization."""
    return {tool: dict(called=tool in reference_tools_called,
        unverified=deepcopy(reference_tools_unverified.get(tool, [])), hit=tool in reference_tools_hit)
        for tool in check.get('no_concern_requires_tools', [])}


def qualify_no_concern_reference_checks(snapshot, qualified_items, qualified_findings, *,
                                       reference_tools_called, reference_tools_unverified, reference_tools_hit=frozenset()):
    """Attach host tool observations and update both pair-keyed item/finding maps."""
    if snapshot.get('packet_v2') is not None:
        # The same layered qualification already ran at receipt/re-authorization.
        # v1 reference-tool floors must not convert v2 warnings to clinical manual.
        return
    from app.services.evidence_floor_service import qualify_item, reference_tool_gaps
    checks = {c['check_id']: c for c in snapshot['checks']}
    for key, item in list(qualified_items.items()):
        check = checks[key[1]]
        if (not check.get('no_concern_requires_tools')
                or item.get('proposed_conclusion_code', item['conclusion_code']) != 'no_concern'):
            continue
        draft = deepcopy(item)
        draft['conclusion_code'] = item.get('proposed_conclusion_code', item['conclusion_code'])
        draft['conclusion'] = item.get('proposed_conclusion', item['conclusion'])
        draft['host_reference_checks'] = observed_reference_checks(check,
            reference_tools_called=reference_tools_called,
            reference_tools_unverified=reference_tools_unverified, reference_tools_hit=reference_tools_hit)
        updated, finding = qualify_item(draft, check, item['basis'], item['rejected_citations'],
            item['unverified_mentions'], extra_gaps=[*item['gap_reasons'], *reference_tool_gaps(draft, check, item['basis'])],
            object_collection=snapshot['object_collection'])
        qualified_items[key], qualified_findings[key] = updated, finding


def build_check_items_report(snapshot, qualified_items, qualified_findings, missing_reasons=None,
                             completion_metadata=None, *, missing_manual=None, input_gap_notes=None):
    """Pure matrix/report assembly; source qualification belongs to the executor."""
    if snapshot.get('packet_v2') is not None:
        from app.services.packet_layered_evidence import report
        return report(snapshot, qualified_items, qualified_findings, missing_reasons, completion_metadata)
    from app.services.evidence_floor_service import REFERENCE_TOOL_GAPS, qualify_item
    from app.services.check_items_contract import table_item_verdict
    validate_snapshot(snapshot)
    missing_reasons = missing_reasons or {}
    missing_manual = missing_manual or {}
    input_gap_notes = input_gap_notes or {}
    metadata = completion_metadata or {}
    reason = metadata.get("stop_reason")
    items,findings,missing = [],[],[]
    checks = {c['check_id']:c for c in snapshot['checks']}
    objects = {o['object_id']:o for o in snapshot['objects']}
    for o in snapshot['object_ids']:
        for c in snapshot['check_ids']:
            key = (o,c)
            if key in qualified_items:
                item,finding = deepcopy(qualified_items[key]),deepcopy(qualified_findings[key])
            else:
                missing.append(dict(object_id=o,check_id=c))
                why = missing_reasons.get(key, 'result_not_submitted')
                labels = dict(cancelled='用户取消前未提交该项', invalid_item_submission='该项提交格式不合格',
                    budget_exhausted='预算停止前未提交该项', object_original_not_delivered='该对象原文未实际交付',
                    result_not_submitted='模型未提交该项结果')
                from app.services.runtime_limits import stop_label
                if why == 'budget_exhausted':
                    labels[why] = stop_label(reason) + '，停止前没有提交该项'
                if (o,c) in missing_manual:
                    draft = dict(object_id=o,check_id=c,conclusion_code='manual_required',conclusion='需人工',
                        reason='【需人工】'+missing_manual[o,c],recommendation='核对本项材料并补充结论')
                else:
                    draft=dict(object_id=o,check_id=c,conclusion_code='not_checked',conclusion='未检查',
                        reason='【未检查】本次未形成该项结果：'+labels.get(why,'该小包未形成可保存的结果，需人工核对'),recommendation='继续读取并检查该项')
                item,finding=qualify_item(draft,checks[c],[],extra_gaps=[why],object_collection=snapshot['object_collection'])
                item['origin']='host_missing'
            if notes := input_gap_notes.get(c):
                depends_on_missing = item['origin'] == 'host_missing' or bool(
                    {'reference_original_basis_missing', 'normative_original_basis_missing',
                     'reference_tool_basis_missing', 'reference_tool_unverified'} & set(item['gap_reasons']))
                for entry in (item, finding):
                    entry['review_reasons'] = list(dict.fromkeys([*entry['review_reasons'], *notes.values()]))
                    if depends_on_missing:
                        entry['gap_reasons'] = list(dict.fromkeys([
                            *entry['gap_reasons'], *(code for code in notes if code not in REFERENCE_TOOL_GAPS)]))
                # Keep the conclusion and its citations intact. The existing
                # reason column also carries the notice for report/export users.
                note = '\n资料缺口：' + '；'.join(notes.values())
                item['reason'] += note
                finding['reason'] += note
            from app.services.result_display import object_label
            item.update(object_name=object_label(objects[o].get('name') or o, snapshot['object_ids'].index(o)+1),object_source_role=objects[o].get('source_role'),check_label=checks[c]['label'])
            item['completion_state'] = ('not_checked' if item['conclusion_code'] == 'not_checked' else
                'manual_required' if item['conclusion_code'] == 'manual_required' or item['gap_reasons'] else 'done')
            items.append(item); findings.append(finding)
    resolved=sum(i['conclusion_code'] in ('issue','no_concern','not_applicable','out_of_scope') and not i['gap_reasons'] for i in items)
    completion=dict(status='complete' if resolved==len(items) else 'partial' if resolved else 'not_completed',
        expected_pairs=len(items),addressed_pairs=len(items),resolved_pairs=resolved,
        model_submitted_pairs=sum(i.get('origin')=='model' for i in qualified_items.values()),host_missing_pairs=len(missing),missing_items=missing,
        stop_reason=reason,rejected_rows=deepcopy(metadata.get("rejected_rows", [])),
        correction_counts=deepcopy(metadata.get("correction_counts", {})),
        counts={code:sum(i['conclusion_code']==code for i in items) for code in
                ('issue','no_concern','manual_required','not_checked','not_applicable','out_of_scope')},
        notice='无对象' if not items else '')
    floor=dict(schema_version='evidence_floor/v1',findings=findings,needs_manual=any(i['gap_reasons'] for i in items))
    table_domain = snapshot['object_collection'] == 'table_objects'
    from app.services.check_items_contract import TABLE_MARKER, table_item_verdict
    from app.services.result_display import display_for
    report=dict(schema_version=SCHEMA, display=display_for(snapshot),
        **(dict(table_review_contract=TABLE_MARKER,table_ref=deepcopy(snapshot['table_ref']),overall_verdict=table_item_verdict(items)) if table_domain else
           dict(record_reading_contract=MARKER,encounter_ref=deepcopy(snapshot['encounter_ref']))),
        coverage_snapshot=deepcopy(snapshot),
        items=items,completion=completion,clinical_review_status='pending_pharmacist_review',evidence_floor=deepcopy(floor))
    return report, floor


def local_rule_item_prompt(contract, checks, *, allow_cell_refs=True, one_shot=False):
    # Keep the complete ordinary-loop instructions, replacing only role policy.
    legacy = deepcopy(contract)
    legacy.pop('local_rules', None)
    for c in legacy['checks']:
        c.pop('_local_rule_ids', None)
    prompt = item_prompt(legacy, allow_cell_refs=allow_cell_refs, one_shot=one_shot)
    old = ('表格有问题须对象原文与规范原文；未见问题按该项no_concern_basis_roles要求，默认仅对象原文，声明reference_original时还须资料原文。' if contract['object_collection'] == 'table_objects' else
           '依据角色由宿主确定。有问题和未见可疑都须对象原文与规范原文。')
    from app.services.skill_rule_basis_service import SKILL_RULE_BASES
    if contract.get('skill_rule_basis') in SKILL_RULE_BASES:
        policy = ('各项必须有表格对象原文；有问题还须显式引用本项关联的技能规则原文或规范资料原文。'
            '技能规则编号和原话复制首轮local_rule_originals，按check_ids适用，不能引用别项规则。'
            + ('技能规则也须放进rows_jsonl本项行的basis：' if one_shot else '技能规则也须放进rows[].basis：')
            + 'source_ref复制本项规则的source.source_ref，quote逐字复制同条text；理由正文写规则不算依据。'
            '未见问题保留该项no_concern_basis_roles要求，技能规则不能替代其资料原文要求。'
            '技能规则只证明判断标准，不能证明表格事实。范围外/不适用仍按scope_basis_roles。')
    else:
        policy = '依据角色由宿主确定。各项必须有对象原文；有关联本院规则的项，有问题须规范原文或本院规则原文至少一类。未见可疑保留该项原依据要求，仅no_concern_allows_local_rule=true的项可用关联本院规则替代规范。范围外/不适用仍按scope_basis_roles。未关联规则的项仍按原要求。本院规则仅证明判断标准，不能证明患者事实。'
    return prompt.replace(old, policy)
