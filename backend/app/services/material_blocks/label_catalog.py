"""Host-only, frozen confirmed-label catalogue. No title or similar-product fallback."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from functools import lru_cache
import json
import re

from app.core.database import fetch_all, fetch_one
from app.services.label_approval import approval_numbers_match
from app.services.document_identity_extractor import digest, snapshot
from app.services.document_file_identity_service import confirmation_state, file_matches_sql, automatic_review_sql
from app.services.label_specification import specifications_match
from app.services.patient_record_medication_vocabulary import strip_name_notes, normalize_width
from app.services.terminology_vocabulary import load_seed, match_key, match_term
from app.services.text_variant_fold import fold_variants

_PURPOSE = ContextVar('host_confirmed_label_read', default=None)
_LEGACY_MATCHING = ContextVar('legacy_label_matching', default=False)
_FOLD_VARIANTS = ContextVar('fold_label_variants', default=False)
SCHEMA = 'confirmed_label_catalog/v1'
REASONS = {
    'label_unconfirmed': '说明书未确认',
    'needs_product_confirmation': '产品存在歧义，需确认剂型、规格或厂家',
    'no_exact_product_label': '无该药对应厂家、剂型或规格的说明书',
    'no_drug_label': '当前可用说明书目录无该药说明书',
    'label_catalog_identity_incomplete': '说明书目录身份尚不完整，未能确认可用说明书',
    'label_catalog_unavailable': '当前说明书目录没有可用确认卡',
    'label_superseded': '对应说明书已替代',
    'label_not_current': '对应说明书尚非当前版本',
    'label_source_changed': '说明书确认卡或源快照失效，需重新核对',
    'label_projection_incomplete': '说明书当前原文章节不可读取，请检查解析和切片',
    'label_access_denied': '对应说明书当前不可读',
    'source_default_excluded': '对应说明书已排除默认检索',
    'label_catalog_scope_unavailable': '本运行未冻结确认说明书目录',
    'label_dosage_missing': '对应说明书用法用量章未交付',
    'label_pediatric_missing': '对应说明书儿童用药章未交付',
    'section_heading_missing': '对应说明书缺章',
    'label_order_unreliable': '对应说明书章节顺序异常',
    'label_medication_not_frozen': '本次运行的说明书确认目录里没有为这个药选定说明书',
    'label_package_hash_mismatch': '说明书数据包校验未通过，已停用',
    'label_window_discontinuity': '说明书章节原文分段拼接不连续，未交付',
    'source_section_ocr_pages_excluded': '说明书章节跨过识别不可靠的页面，已保留可核实原文',
}


def obj(value):
    return json.loads(value) if isinstance(value, str) else value or {}


def _fold(value):
    # Frozen receipts replay with the matching policy they were made under.
    return fold_variants(value) if _FOLD_VARIANTS.get() else value


def norm(value):
    return re.sub(r'\s+', '', _fold(normalize_width(value))).casefold()


FORMS = ('注射用浓溶液', '口服溶液', '肠溶胶囊', '肠溶片', '缓释片', '分散片', '咀嚼片',
         '干混悬剂', '混悬液', '注射液', '注射剂', '口服液', '滴眼液', '胶囊', '颗粒', '散剂',
         '喷雾剂', '气雾剂', '乳膏', '软膏', '凝胶', '滴剂', '片', '散', '栓')
INHALATION_FORMS = {
    '雾化吸入用溶液': '吸入用溶液', '雾化吸入溶液': '吸入用溶液',
    '吸入溶液': '吸入用溶液', '吸入用溶液': '吸入用溶液',
    '雾化吸入混悬液': '吸入用混悬液', '吸入混悬液': '吸入用混悬液', '吸入用混悬液': '吸入用混悬液',
    '吸入气雾剂': '吸入气雾剂', '吸入用气雾剂': '吸入气雾剂',
    '吸入粉雾剂': '吸入粉雾剂', '吸入用粉雾剂': '吸入粉雾剂',
}
INHALATION_SUFFIXES = tuple(sorted(INHALATION_FORMS, key=len, reverse=True))
INHALATION_ROUTE = {'吸入', '吸入给药', '经口吸入', '雾化', '雾化吸入', '吸入用', 'inhalation', 'nebulization'}
_INJECTABLE_FORMS = {'注射用', '注射液', '注射剂', '注射用浓溶液'}


@contextmanager
def name_matching(*, legacy, fold):
    legacy_token = _LEGACY_MATCHING.set(legacy)
    fold_token = _FOLD_VARIANTS.set(fold)
    try:
        yield
    finally:
        _FOLD_VARIANTS.reset(fold_token)
        _LEGACY_MATCHING.reset(legacy_token)


def replay_legacy_matching():
    return name_matching(legacy=True, fold=False)


def name_matching_key():
    return _LEGACY_MATCHING.get(), _FOLD_VARIANTS.get()


def legacy_matching():
    return _LEGACY_MATCHING.get()


def canonical_form(value):
    return value if _LEGACY_MATCHING.get() else INHALATION_FORMS.get(norm(value), value)


def name_form(value):
    from app.services.material_blocks.label_sections import core_drug_name
    base, notes = strip_name_notes(str(value or ''))
    base = _fold(re.sub(r'\s+', '', base))
    # A terminal product qualifier follows the dosage form, e.g. 片(II).
    # Extract the form from the stem, then retain the qualifier in identity.
    terminal = re.search(r'(?:\([^()]+\))+$', base)
    qualifier = terminal.group() if terminal else ''
    if terminal:
        base = base[:terminal.start()]
    # The legacy helper strips arbitrary parentheses. Internal qualifiers may
    # identify a salt/combination and must survive exact-card comparison.
    core = norm(core_drug_name(base)) if not re.search(r'[()]', base) else None
    legacy = _LEGACY_MATCHING.get()
    form = next((f for f in (FORMS if legacy else INHALATION_SUFFIXES + FORMS) if base.endswith(f)), None)
    inhaled = None if legacy else re.fullmatch(r'(?:雾化)?吸入用(.+?)(溶液|混悬液)', base)
    if inhaled:
        base, form = inhaled[1], '吸入用' + inhaled[2]
        core = None
    elif form:
        base = base[:-len(form)]
        if not legacy and form in INHALATION_FORMS:
            core = None
    if base.startswith('注射用'):
        base, form = base[3:], form or '注射用'
    # Share the established affix normalization, retaining salts/combinations.
    return (core if core is not None else norm(base)) + norm(qualifier), canonical_form(form), notes


def name_family(name):
    """Diagnostic family only; a missing qualifier never resolves variants."""
    return re.sub(r'(?:\([^()]+\))+$', '', name)


# Only explicit concentrations/strengths; keep numeric drug names and qualifiers.
_AMOUNT = r'(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)'
_STRENGTH = _AMOUNT + r'(?:mg|μg|ug|mcg|g|ml|l|iu|毫克|微克|克|毫升|升|国际单位|单位)'
_COMPOUND_STRENGTH = _STRENGTH + r'(?:[:/]' + _STRENGTH + r')?'
_LEADING_STRENGTH = re.compile(
    r'^(?:' + _AMOUNT + r'%(?=[^\W\d_])|' + _COMPOUND_STRENGTH + r'(?=[\u3400-\u9fff])'
    + r'|\((?:' + _AMOUNT + r'%|' + _COMPOUND_STRENGTH + r')\)(?=[^\W\d_]))')
_INJECTION_VARIANTS = {'注射液': '注射用', '注射用': '注射液'}


def name_variants(base, form):
    """Ordered classification candidates. Never change the original identity."""
    stem = _LEADING_STRENGTH.sub('', base)
    if stem != base:
        if stem.startswith('注射用'):
            stem, inferred, _ = name_form(stem)
            if form and norm(form) != norm(inferred):
                return
            yield 'name_variant', stem, inferred
            if alternate := _INJECTION_VARIANTS.get(inferred):
                yield 'form_variant', stem, alternate
            return
        yield 'name_variant', stem, form
    if alternate := _INJECTION_VARIANTS.get(form):
        yield 'form_variant', base, alternate
        if stem != base:
            yield 'form_variant', stem, alternate


def route(value):
    key = norm(value)
    if not _LEGACY_MATCHING.get() and key in INHALATION_ROUTE:
        return 'inhalation'
    if key in {'po', 'oral', '口服'}:
        return 'oral'
    if key in {'iv', 'ivdrip', '静脉滴注', '静脉注射', '静滴', '静注', '静点'}:
        return 'iv'
    if key in {'im', '肌内注射'}:
        return 'im'
    if key in {'sc', '皮下注射'}:
        return 'sc'
    return key or None


def route_matches_form(form, requested_route):
    oral = form in {'片', '胶囊', '颗粒', '口服溶液', '口服液', '肠溶片', '肠溶胶囊', '缓释片', '分散片', '咀嚼片', '干混悬剂', '混悬液', '散剂', '散'}
    return (not requested_route or requested_route == 'oral' and oral
        or requested_route in {'iv', 'im', 'sc'} and form in _INJECTABLE_FORMS
        or not _LEGACY_MATCHING.get() and requested_route == 'inhalation' and norm(form) in INHALATION_FORMS)


@lru_cache(maxsize=1)
def _variant_route_seed():
    return load_seed()


def variant_form_matches(form, candidate_form, requested_route):
    candidate_form = norm(candidate_form)
    if not requested_route or not candidate_form or (form and norm(form) != candidate_form):
        return False
    key = match_key(str(requested_route))
    term = match_term(requested_route, 'route', _variant_route_seed())
    if candidate_form in _INJECTABLE_FORMS:
        # Both meanings of iv are compatible. Legacy record values outside the
        # seed permit injectable classification without claiming an IV route.
        return (term['status'] == 'matched' and term.get('is_injection', False)
                or term['status'] == 'ambiguous' and set(term.get('candidates', ())) == {'iv_drip', 'iv_injection'}
                or key in {'肌注', '皮下', '泵入', '封管', '管路冲洗'})
    if key in {'外用', '涂患处'}:
        return candidate_form in {'乳膏', '软膏', '凝胶'}
    if key in INHALATION_ROUTE:
        return candidate_form in INHALATION_FORMS
    return term['status'] == 'matched' and route_matches_form(candidate_form, term['concept_id'])


def unresolved_name_notes(notes):
    return [n for n in notes if not re.fullmatch(
        r'\((?:国采|集采|省集采|省采|非集采|非国采)\)', normalize_width(n))]


def product_input(row):
    # Keep every explicit field. A dose is NOT a product strength.
    # name is the host's parsed drug identity; name_raw is an evidence span and
    # may contain the entire order or narrative, including administration dose.
    base, inferred, notes = name_form(row.get('name') or row.get('name_raw'))
    return dict(generic_name=base, dosage_form=canonical_form(row.get('dosage_form') or inferred),
        route=route(row.get('route_raw') or row.get('route')),
        specifications=row.get('specifications') or row.get('specification') or row.get('specification_raw') or row.get('strength'),
        manufacturer=row.get('manufacturer'), marketing_authorization_holder=row.get('marketing_authorization_holder'),
        approval_number=row.get('approval_number'), ingredient_qualifier=row.get('ingredient_qualifier'),
        notes=unresolved_name_notes(notes))


def group_key(row):
    # The run's frozen selection is keyed by the original medication identity.
    # New matching rules can change the choice, while old keys remain addressable.
    with replay_legacy_matching():
        return digest([product_input(row), row.get('name'), row.get('name_raw')])


def related(row, card):
    p = card.get('product') or {}
    request = product_input(row)
    return (name_family(request['generic_name']) == name_family(name_form(p.get('generic_name'))[0]) and bool(request['generic_name'])) or (
        approval_numbers_match(request['approval_number'], p.get('approval_number')))


def qualifies(row, conn=None):
    card = row.get('identity_card_json') or {}
    if row.get('doc_type') != 'drug_label':
        return 'label_unconfirmed'
    if row.get('source_version_state') != 'current':
        return 'label_superseded' if row.get('source_version_state') == 'superseded' else 'label_not_current'
    if row.get('default_retrieval_excluded'):
        return 'source_default_excluded'
    state = confirmation_state(conn, row)
    if card and state == 'needs_review':
        return 'label_source_changed'
    if state != 'confirmed' or not card:
        return 'label_unconfirmed'
    return None


def select(row, documents, preferences=None, hospital_id=None, *, variant=None):
    """Select against one spelling; negative cards are diagnostic metadata, never evidence."""
    request = product_input(row)
    if variant:
        _, base, form = variant
        raw_route = row.get('route_raw') or row.get('route')
        request.update(generic_name=base, dosage_form=form)
        named = [d for d in documents if name_form(d['card']['product'].get('generic_name'))[0] == base]
    else:
        named = [d for d in documents if related(row, d['card'])]
    reasons = []
    exact = []
    for d in named:
        p = d['card']['product']
        card_name, card_form, notes = name_form(p.get('generic_name'))
        form = canonical_form(p.get('dosage_form') or card_form)
        if request['approval_number'] and not approval_numbers_match(request['approval_number'], p.get('approval_number')):
            continue
        if any(request.get(k) and norm(request[k]) != norm(p.get(k)) for k in
               ('manufacturer', 'marketing_authorization_holder', 'ingredient_qualifier')):
            continue
        if (request['generic_name'] != card_name and
                (request['generic_name'] != name_family(request['generic_name'])
                 or request['generic_name'] != name_family(card_name))):
            continue  # Approval number never erases a contradictory drug name.
        if variant:
            if (unresolved_name_notes(notes)
                    or not variant_form_matches(request['dosage_form'], form, raw_route)):
                continue
        elif ((request['dosage_form'] and norm(request['dosage_form']) != norm(form))
              or (request['route'] and not route_matches_form(form, request['route']))):
            continue
        specs = request['specifications']
        if not specifications_match(specs, p.get('specifications') or []):
            continue
        exact.append(d)
    if not exact:
        return dict(selected=None, candidates=[], reason_codes=['no_exact_product_label' if named else 'no_drug_label'], selection_reason=None)
    eligible = [d for d in exact if not d.get('reason')]
    if not eligible:
        reasons = list(dict.fromkeys(d['reason'] for d in exact))
        return dict(selected=None, candidates=[metadata(d) for d in exact], reason_codes=reasons, selection_reason=None)
    selection_reason = 'unique_exact_product'
    # A site preference cannot fill in an omitted formulation/model qualifier.
    if (request['generic_name'] == name_family(request['generic_name']) and
            len({name_form(d['card']['product'].get('generic_name'))[0] for d in eligible}) > 1):
        return dict(selected=None, candidates=[metadata(d) for d in eligible],
            reason_codes=['needs_product_confirmation'], selection_reason=None)
    if not request['manufacturer'] and not request['marketing_authorization_holder']:
        preferred = []
        for pref in (preferences or {}).get('products', {}).values():
            if not hospital_id or pref.get('hospital_id') != hospital_id:
                continue
            for d in eligible:
                # card_hash already pins the confirmed identity, whose file
                # eligibility was checked by inventory. The preference's live
                # slice snapshot is audit metadata, not a second identity gate.
                if pref.get('doc_id') == d['doc_id'] and pref.get('card_hash') == d['card_hash']:
                    preferred.append(d)
        preferred = list({d['doc_id']: d for d in preferred}.values())
        if len(preferred) == 1:
            eligible, selection_reason = preferred, 'hospital_preferred_product'
    p = eligible[0]['card']['product']
    missing_identity = (not p.get('generic_name') or not p.get('dosage_form') or not p.get('specifications')
        or not (p.get('manufacturer') or p.get('marketing_authorization_holder')))
    # Missing order strength/manufacturer does not contradict a unique card.
    # Its published strengths remain label metadata, never inferred order data.
    # An unknown dosage form still cannot be completed from inventory alone.
    input_incomplete = not request['dosage_form'] and not request['approval_number']
    if len(eligible) != 1 or missing_identity or input_incomplete or request['notes']:
        reasons = ['needs_product_confirmation']
        if not hospital_id and not request['manufacturer'] and (preferences or {}).get('products'):
            reasons.append('hospital_identity_missing')
        return dict(selected=None, candidates=[metadata(d) for d in eligible], reason_codes=reasons, selection_reason=None)
    return dict(selected=eligible[0], candidates=[metadata(eligible[0])], reason_codes=[], selection_reason=selection_reason)


def metadata(doc):
    return dict(**{k: deepcopy(doc.get(k)) for k in ('doc_id', 'card_revision', 'card_hash', 'source_version', 'source_snapshot')},
        product=deepcopy(doc.get('card', {}).get('product', {})), differences='not_compared')


def inventory(conn, actor):
    from app.services.patient_record_run_context import load_user
    from app.services.library_access_service import resolve_readable_doc_ids
    user = load_user(conn, actor)
    ids = resolve_readable_doc_ids(conn, user_id=actor, is_admin=user.role == 'admin')
    rows = fetch_all(conn, f'''SELECT d.*,f.file_sha256,
        {file_matches_sql("d.identity_card_json->'source_snapshot'")} AS _identity_file_matches,
        {automatic_review_sql()} AS _identity_automatic_review FROM kb_documents d
        LEFT JOIN files f ON f.file_id=d.source_file_id WHERE d.doc_id=ANY(%s)
        AND (d.doc_type='drug_label' OR d.identity_card_json->'product'->>'generic_name' IS NOT NULL
             OR d.identity_card_draft_json->'proposed_changes'->>'doc_type'='drug_label') ORDER BY d.doc_id''', (ids,))
    result = []
    for row in rows:
        card = row.get('identity_card_json') or row.get('identity_card_draft_json') or {}
        # Section anchors stay on the live card: a read re-checks card_hash first, so a frozen copy
        # adds nothing, and freezing every readable label's anchors made each run ~29 MB.
        thin_card = {k: deepcopy(card.get(k)) for k in ('product', 'source_snapshot') if k in card}
        result.append(dict(doc_id=row['doc_id'], card=thin_card, card_revision=row['identity_card_revision'],
            card_hash=digest(card), source_version=row.get('version_label'), source_snapshot=snapshot(row), reason=qualifies(row, conn)))
    return result


def setting(conn, key):
    row = fetch_one(conn, 'SELECT setting_value_json FROM system_settings WHERE setting_key=%s', (key,))
    return obj(row['setting_value_json']) if row else {}


def declaration(run):
    snap = obj(run.get('skill_version_snapshot_json'))
    frozen = snap.get('_material_plan_snapshot') or {}
    plan = frozen.get('plan') or {}
    # New readers expose on-demand identity reads even without the old
    # automatic lookup block. The frozen version marker owns this capability.
    if frozen.get('record_reading_contract') in ('skill_loop_v1', 'bound_document_v1', 'bound_document_items_v1', 'bound_document_items_per_object_v1'):
        return {**plan, 'medication_kb_lookup': True}
    if snap.get('_check_runner_contract') is not None:
        from app.services.check_runner.contract import validate_contract
        try:
            contract = validate_contract(snap['_check_runner_contract'])
        except ValueError:
            return plan
        if any('drug_label' in check['tools'] for check in contract['checks']):
            return {**plan, 'medication_kb_lookup': True}
    return plan


def incomplete_identities(conn, actor):
    """Freeze diagnostic product metadata, including as-yet unclassified files."""
    from app.services.patient_record_run_context import load_user
    from app.services.library_access_service import resolve_readable_doc_ids
    user = load_user(conn, actor)
    ids = resolve_readable_doc_ids(conn, user_id=actor, is_admin=user.role == 'admin')
    # Only possible labels: typed labels, drafts proposing a label, or files not
    # yet classified. A pending guideline card names no product and never could.
    from app.services.document_file_identity_service import confirmed_sql
    rows = fetch_all(conn, f'''SELECT d.identity_card_json,d.identity_card_draft_json FROM kb_documents d
        LEFT JOIN files f ON f.file_id=d.source_file_id
        WHERE d.doc_id=ANY(%s) AND NOT {confirmed_sql()}
        AND (d.doc_type='drug_label' OR d.identity_card_draft_json->'proposed_changes'->>'doc_type'='drug_label'
             OR (d.doc_type='other' AND d.identity_card_draft_json IS NULL))''', (ids,))
    return [dict(product=deepcopy((r.get('identity_card_draft_json') or
        r.get('identity_card_json') or {}).get('product') or {})) for r in rows]


def identities_complete(identities, row=None):
    return not any(row is None or related(row, card)
        or _LEGACY_MATCHING.get() and not name_form(card['product'].get('generic_name'))[0]
        for card in identities)


def catalog_complete(conn, actor, row=None):
    """Only related pending identities prevent an absence claim for a given product."""
    return identities_complete(incomplete_identities(conn, actor), row)


def catalog_choice(row, docs, prefs, hospital, complete):
    choice = select(row, docs, prefs, hospital)
    if choice['reason_codes'] in (['no_drug_label'], ['no_exact_product_label']):
        none_usable = not any(not d['reason'] for d in docs)
        if any(d['reason'] == 'label_unconfirmed' and related(row, d['card']) for d in docs):
            choice['reason_codes'] = ['label_unconfirmed']
        elif not complete:
            choice['reason_codes'] = ['label_catalog_identity_incomplete']
        elif (choice['reason_codes'] == ['no_drug_label'] and none_usable
              and any(d['reason'] != 'label_unconfirmed' for d in docs)):
            # Only superseded/excluded/unreadable cards: absence is not provable.
            choice['reason_codes'] = ['label_catalog_unavailable']
    return choice


def classification_variant(row, docs, prefs, hospital, incomplete=()):
    request = product_input(row)
    _, named_form, _ = name_form(row.get('name') or row.get('name_raw'))
    if (request['approval_number'] or request['notes'] or request['ingredient_qualifier'] or
            (named_form and norm(named_form) != norm(request['dosage_form']))):
        return None
    variants = tuple(name_variants(request['generic_name'], request['dosage_form']))
    if not variants:
        return None

    for variant in variants:
        choice = select(row, docs, prefs, hospital, variant=variant)
        if not choice['candidates']:
            continue
        level, _, _ = variant
        choice['variant_level'] = level
        if choice['selection_reason']:
            choice['selection_reason'] = level
        return choice

    bases = {name_family(base) for _, base, _ in variants}

    def related_variant(card):
        name, _, _ = name_form(card['product'].get('generic_name'))
        stem = _LEADING_STRENGTH.sub('', name)
        if stem != name:
            stem, _, _ = name_form(stem)
        return name_family(stem) in bases

    # With no hospital card selected, an incomplete product need only establish
    # the drug family to block package fallback.
    if any(d['reason'] == 'label_unconfirmed' and related_variant(d['card']) for d in docs):
        reason = 'label_unconfirmed'
    elif any(related_variant(card) for card in incomplete):
        reason = 'label_catalog_identity_incomplete'
    else:
        return None
    return dict(selected=None, candidates=[], reason_codes=[reason], selection_reason=None)


def freeze(conn, run_id, actor, rows):
    """One host freeze before batching. Never updates a terminal historical run."""
    # Serialize options updates without excluding FK KEY SHARE readers.
    # The caller still owns the freeze/receipt transaction and its commit.
    run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR NO KEY UPDATE', (run_id,))
    if not isinstance(run, dict) or not run:  # Synthetic unpersisted runtime: no catalogue authority.
        return
    options = obj(run.get('options_json'))
    if options.get('label_catalog_scope', {}).get('run_id') == run_id:
        return
    if run.get('user_id') != actor or run.get('status') != 'running' or declaration(run).get('medication_kb_lookup') is not True:
        return
    docs = inventory(conn, actor)
    identities = incomplete_identities(conn, actor)
    complete = identities_complete(identities)
    prefs = setting(conn, 'drug_label_preferences_v1')
    transition = setting(conn, 'drug_label_transition_v1')
    # Explicit preview is visible but NEVER authorizes draft original reads.
    preview = transition.get('unconfirmed_preview') is True
    hospital = transition.get('hospital_id') or None
    candidates = [d for d in docs if not d['reason'] and any(related(r, d['card']) for r in rows)]
    selections = {}
    for row in rows:
        choice = catalog_choice(row, docs, prefs, hospital, identities_complete(identities, row))
        choice.pop('selected')
        if not preview and 'label_unconfirmed' in choice['reason_codes']:
            choice['candidates'] = []
        selections[group_key(row)] = choice
    scope = dict(schema_version=SCHEMA, run_id=run_id, actor=actor, medication_keys=sorted(selections),
        documents=candidates, selections=selections, preferences_revision=prefs.get('revision', 0),
        hospital_id=hospital, transition=dict(mode='confirmed_only', unconfirmed_preview=preview),
        declaration_hash=digest(declaration(run)), catalog_complete=complete)
    # No body or patient name persisted: cards contain anchors and public product metadata.
    options['label_catalog_scope'] = scope
    conn.execute('UPDATE general_runs SET options_json=%s WHERE run_id=%s', (json.dumps(options, ensure_ascii=False), run_id))


def load_scope(conn, run_id, actor):
    run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    scope = obj((run or {}).get('options_json')).get('label_catalog_scope')
    if (not isinstance(run, dict) or not run or run.get('user_id') != actor or not isinstance(scope, dict)
            or scope.get('schema_version') != SCHEMA or scope.get('run_id') != run_id or scope.get('actor') != actor
            or declaration(run).get('medication_kb_lookup') is not True
            or scope.get('declaration_hash') != digest(declaration(run))):
        raise ValueError('label_catalog_scope_unavailable')
    return scope


TOOL_SCOPE_KEY = 'label_tool_catalog_scope'


def tool_declaration(conn, run):
    """The persisted run's exact version, never model-supplied capability flags."""
    from app.services.tool_runtime.tool_authority import load_tool_runtime_tools
    version = fetch_one(conn, '''SELECT execution_protocol,tool_runtime_tools_json FROM skill_versions
        WHERE skill_version_id=%s AND skill_id=%s''', (run.get('skill_version_id'), run.get('skill_id')))
    if not version or version.get('execution_protocol') != 'tool_runtime_v1':
        return None
    declaration = load_tool_runtime_tools(version.get('tool_runtime_tools_json')) or {}
    return declaration if 'read_drug_label' in declaration.get('enabled_tools', []) else None


def freeze_tool_scope(conn, run_id, actor):
    """Freeze readable card identities for on-demand tool queries, separately from record selections."""
    run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    if not run or run.get('user_id') != actor or run.get('status') != 'running':
        return
    from app.services.material_blocks.transaction import bounded_lock_wait
    with bounded_lock_wait(conn):
        _freeze_tool_scope(conn, run_id, actor)


def _freeze_tool_scope(conn, run_id, actor):
    run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR NO KEY UPDATE', (run_id,))
    if not run or run.get('user_id') != actor or run.get('status') != 'running':
        return
    declared = tool_declaration(conn, run)
    if declared is None:
        return
    options = obj(run.get('options_json'))
    if options.get(TOOL_SCOPE_KEY, {}).get('run_id') == run_id:
        return
    docs = inventory(conn, actor)
    prefs = setting(conn, 'drug_label_preferences_v1')
    transition = setting(conn, 'drug_label_transition_v1')
    identities = incomplete_identities(conn, actor)
    options[TOOL_SCOPE_KEY] = dict(schema_version=SCHEMA, run_id=run_id, actor=actor,
        documents=docs, preferences=prefs, preferences_revision=prefs.get('revision', 0),
        hospital_id=transition.get('hospital_id') or None, catalog_complete=identities_complete(identities),
        incomplete_identities=identities,
        transition=dict(mode='confirmed_only', unconfirmed_preview=False), declaration_hash=digest(declared))
    conn.execute('UPDATE general_runs SET options_json=%s WHERE run_id=%s', (json.dumps(options, ensure_ascii=False), run_id))


def load_tool_scope(conn, run_id, actor):
    run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    scope = obj((run or {}).get('options_json')).get(TOOL_SCOPE_KEY)
    declared = tool_declaration(conn, run) if run and isinstance(scope, dict) else None
    if (not run or run.get('user_id') != actor or not isinstance(scope, dict)
            or scope.get('schema_version') != SCHEMA or scope.get('run_id') != run_id or scope.get('actor') != actor
            or declared is None or scope.get('declaration_hash') != digest(declared)):
        raise ValueError('label_catalog_scope_unavailable')
    return scope


def tool_catalog_available(conn, run_id, actor):
    if conn is None or not hasattr(conn, 'execute') or not run_id or not actor:
        return False
    try:
        scope = load_tool_scope(conn, run_id, actor)
    except ValueError:
        return False
    live = {d['doc_id']: d for d in inventory(conn, actor)}
    return bool(_live_pins(conn, scope, live))


def same_file_pin(conn, frozen, row):
    from app.services.document_file_identity_service import file_matches
    return file_matches(conn, frozen.get('source_snapshot'), row)


def _live_pins(conn, scope, live):
    from app.services.document_file_identity_service import confirmation_revision_matches
    return {d['doc_id'] for d in scope['documents'] if not d['reason'] and d['doc_id'] in live
        and not live[d['doc_id']]['reason']
        and all(d.get(k) == live[d['doc_id']].get(k) for k in ('card_hash', 'source_version'))
        and confirmation_revision_matches(conn, d['doc_id'], d['card_revision'], live[d['doc_id']]['card_revision'])
        and _same_catalog_file(conn, d, live[d['doc_id']])}


def _same_catalog_file(conn, frozen, live):
    current = live['source_snapshot']
    return same_file_pin(conn, frozen, dict(doc_id=live['doc_id'], source_file_id=current.get('source_file_id'),
        file_sha256=current.get('file_sha256')))


@contextmanager
def _host_read(run_id, actor):
    token = _PURPOSE.set((run_id, actor))
    try:
        yield
    finally:
        _PURPOSE.reset(token)


def purpose_pins(conn, run_id, actor):
    if _PURPOSE.get() != (run_id, actor):
        return None
    scopes = []
    for loader in (load_scope, load_tool_scope):
        try:
            scopes.append(loader(conn, run_id, actor))
        except ValueError:
            pass
    if not scopes:
        raise ValueError('label_catalog_scope_unavailable')
    live = {d['doc_id']: d for d in inventory(conn, actor)}
    return set().union(*(_live_pins(conn, scope, live) for scope in scopes))
