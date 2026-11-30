"""Declared source capability adapter; classification policy stays in content."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import json

from app.services.check_items_contract import ItemIdentityError, digest

PACKAGE_LOOKUP_GAPS = {
    'no_drug_label', 'no_exact_product_label', 'section_heading_missing',
    'source_section_unlocatable', 'source_section_boundary_incomplete', 'source_window_incomplete',
}
TARGET_LABEL_MATCHING_KEY = 'target_label_matching_policy'
TARGET_LABEL_MATCHING_V1 = 'classification-label-variants/v1'
TARGET_LABEL_MATCHING_POLICY = 'classification-label-variants/v2'
TARGET_LABEL_MATCHING_POLICIES = (TARGET_LABEL_MATCHING_V1, TARGET_LABEL_MATCHING_POLICY)
_TARGET_VARIANTS_ENABLED = ContextVar('target_label_variants_enabled', default=False)
_REPLAY_MATCHING = ContextVar('replayed_classification_matching', default=None)


def can_try_package(gaps):
    return set(gaps) <= PACKAGE_LOOKUP_GAPS


@contextmanager
def matching_policy(frozen):
    from app.services.material_blocks import label_catalog
    from app.services.packet_classification_preparation import NAME_INFERENCE_CONTRACT
    legacy = frozen.get('classification_request_contract') != NAME_INFERENCE_CONTRACT
    marker = frozen.get(TARGET_LABEL_MATCHING_KEY)
    token = _TARGET_VARIANTS_ENABLED.set(marker in TARGET_LABEL_MATCHING_POLICIES)
    try:
        with label_catalog.name_matching(legacy=legacy, fold=not legacy and marker == TARGET_LABEL_MATCHING_POLICY):
            yield
    finally:
        _TARGET_VARIANTS_ENABLED.reset(token)


_FROZEN_VARIANT_IDENTITIES = ContextVar('frozen_label_variant_identities', default=None)


@contextmanager
def replay_target_matching(result):
    ids = frozenset(i['identity_id'] for i in result['identities'] if i.get('label_variant_lookup') is True)
    token = _FROZEN_VARIANT_IDENTITIES.set(ids)
    matching = _REPLAY_MATCHING.set(result)
    try:
        with matching_policy(result):
            yield
    finally:
        _REPLAY_MATCHING.reset(matching)
        _FROZEN_VARIANT_IDENTITIES.reset(token)


def target_variants(identity):
    from app.services.material_blocks.label_catalog import legacy_matching

    ids = _FROZEN_VARIANT_IDENTITIES.get()
    return (identity.get('purpose') == 'target' and not legacy_matching()
            and (_TARGET_VARIANTS_ENABLED.get() if ids is None else identity['identity_id'] in ids))


def variant_provenance(level):
    from app.services.label_library import LEVEL_LABEL

    return dict(variant_level=level, match_notice=LEVEL_LABEL[level]) if level else {}


def lookup_product(fields, lookup):
    # Keep all supplied facets: the existing owner knows their identity roles.
    product = deepcopy(fields)
    product.update({parameter: deepcopy(fields.get(field)) for parameter, field in lookup['field_bindings'].items()})
    if product.get('spec') is not None:
        product['specification'] = product['spec']
    return product


def normalize(fields, lookup):
    from app.services.material_blocks.label_catalog import product_input
    return product_input(lookup_product(fields, lookup))


def inventory(frozen, rows, row_ids, *, complete, purpose='background'):
    matching = _REPLAY_MATCHING.get() or frozen
    with matching_policy(matching):
        return _inventory(frozen, rows, row_ids, complete=complete, purpose=purpose, matching=matching)


def _inventory(frozen, rows, row_ids, *, complete, purpose, matching):
    from app.services.packet_fact_preparation import prepare_sets
    from app.services.packet_classification_preparation import NAME_INFERENCE_CONTRACT
    declarations = [d for d in frozen['fact_preparation'].get('classifications') or []
        if (d.get('purpose')=='target') == (purpose=='target')]
    sets = prepare_sets(rows, frozen['fact_preparation'], complete=complete)
    grouped = {}
    track_verification = matching.get('classification_request_contract') == NAME_INFERENCE_CONTRACT
    for declared in declarations:
        lookup = declared['source_lookup']
        eligible = (set(row_ids) if purpose=='target' else
            {r['row_id'] for key in declared['source_set_refs'] for r in sets[key]['members']})
        for row in rows:
            if row['row_id'] not in eligible or row['row_id'] not in row_ids:
                continue
            fields = row['raw_fields']
            identity = normalize(fields, lookup)
            missing = [field for field in declared['identity_fields'] if fields.get(field) in (None, '')]
            key = digest(dict(tool_name=lookup['tool_name'], identity=identity,
                unresolved_row=row['row_id'] if missing else None))
            value = grouped.setdefault(key, dict(identity_id=key, identity=identity, rows=[], sources=[], gap_codes=[],
                class_ids=[], source_lookup=deepcopy(lookup)))
            if purpose=='target':
                value['purpose']='target'
            if (value['source_lookup']['field_bindings'] != lookup['field_bindings']
                    or set(value['source_lookup']['sections']) != set(lookup['sections'])):
                raise ItemIdentityError('classification_source_lookup_conflict')
            if declared['id'] not in value['class_ids']:
                value['class_ids'].append(declared['id'])
            value['source_lookup']['sections'] = list(dict.fromkeys([*value['source_lookup']['sections'], *lookup['sections']]))
            if missing:
                value['gap_codes'] = ['identity_fields_missing']
            existing = next((r for r in value['rows'] if r['row_id'] == row['row_id']), None)
            context = list(dict.fromkeys([*lookup.get('context_fields', []), *declared['identity_fields']]))
            if existing:
                existing['context_fields'] = list(dict.fromkeys([*existing['context_fields'], *context]))
            else:
                member = dict(row_id=row['row_id'], raw_fields=deepcopy(fields), context_fields=context)
                if track_verification:
                    member['verified'] = row.get('verified') is True
                value['rows'].append(member)
    return list(grouped.values())


def _window(text, source, *, kind='reference', complete=True, provenance=None):
    pin = {k: deepcopy(v) for k, v in source.items() if k not in ('source_ref', 'registry_id', 'receipt_seal', 'receipt_seal_version')}
    return dict(source_id=digest(dict(text=text, source=pin, provenance=provenance)), text=text,
        source=deepcopy(source), complete=complete, material_kind=kind, provenance=deepcopy(provenance or {}))



def authority_hash(choice):
    # Selection semantics are stable across authoring/user-chat and run-local delivery.
    return digest({k:deepcopy(v) for k,v in choice.items()
        if k not in ('selected','transition','preferences_revision')})


def read(host, identity, preparation, check):
    """Use the version-declared capability and its real run/actor scope, not a guessed selector."""
    from app.services.material_blocks.label_sections import LabelReader
    from app.services.material_blocks import label_catalog
    from app.services.label_library import variant_sections
    from app.services.label_package_fallback import affected_sections, ocr_notices, package_query
    from app.services.tool_runtime import reference_data_tools as tools
    lookup = identity['source_lookup']
    if lookup['tool_name'] != tools.DRUG_LABEL_TOOL:
        raise ItemIdentityError('classification_source_adapter_unavailable')
    check()
    result = deepcopy(identity)
    row_ids = {r['row_id'] for r in identity['rows']}
    originals = [_window(m['text'], m['source'], kind='source_row') for m in preparation['materials']
        if m['kind'] == 'source_row' and row_ids.intersection(m['object_ids'])]
    if identity.get('purpose')=='target':
        originals=[]
    result['sources'] = list({w['source_id']: w for w in originals}.values())
    if identity['gap_codes']:
        return result
    product = lookup_product(identity['rows'][0]['raw_fields'], lookup)
    variants = target_variants(identity)
    if variants:
        result['label_variant_lookup'] = True
    record = host.item_input
    try:
        reader = LabelReader(record.conn, host.run_id, record.context['user_id'], record.registry, checkpoint=check)
        if identity.get('purpose')=='target':
            reader.include_physical=True
        found = reader.read_product(product, lookup['sections'], **({'allow_variants': True} if variants else {}))
    except (ValueError, OSError) as exc:
        result['gap_codes'] = ['source_read_failed', type(exc).__name__]
        return result
    if identity.get('purpose')=='target':
        result['source_authority_hash']=authority_hash(found.get('selection') or {})
    reasons = found.get('reason_codes', [])
    legacy = label_catalog.legacy_matching()
    blocked = {'needs_product_confirmation', 'label_access_denied', 'label_source_changed',
        'label_catalog_scope_unavailable', 'label_medication_not_frozen', 'label_unconfirmed',
        'label_catalog_identity_incomplete'}
    if legacy:
        blocked.add('no_exact_product_label')
    if set(reasons).intersection(blocked):
        result['gap_codes'] = list(dict.fromkeys(reasons))
        return result
    selected_variant = found.get('selection', {}).get('variant_level')
    sections = variant_sections(lookup['sections']) if selected_variant else lookup['sections']
    windows = list(found.get('results', []))
    affected = affected_sections(found, sections)
    notices = ocr_notices(found, sections)
    if notices:
        result['ocr_notices'] = list(notices.values())
    missing = [s for s in sections if not any(h.get('section_name') in _section_aliases(s)
        and (h.get('section_complete', True) or h.get('excluded_page_numbers')) for h in windows)]
    local_missing = [section for section in missing if section not in affected]
    package_pin = {}
    if local_missing and found.get('selection', {}).get('selection_reason') and (legacy or can_try_package(reasons)):
        from app.services import packet_classification_reader as local
        selected = found['selection'].get('candidates', [])
        doc = next((d for d in reader.documents if len(selected) == 1 and d['doc_id'] == selected[0]['doc_id']), None)
        if doc is None:
            result['gap_codes'].append('classification_selected_source_unavailable')
        else:
            try:
                more, receipt = local.read(reader, doc, local_missing)
                result['source_reader'] = receipt
                windows.extend(more)
                result['gap_codes'].extend(code for s in receipt['sections'] if s['state'] not in ('ready', 'missing')
                    for code in s['reason_codes'])
            except (ValueError, OSError) as exc:
                result['gap_codes'].extend(['source_read_failed', str(exc) if isinstance(exc, ValueError) else type(exc).__name__])
    elif missing and not (reasons and set(reasons) <= {'no_drug_label'}):
        result['gap_codes'].extend(reasons or ['source_section_unlocatable'])
    if not legacy:
        result['gap_codes'].extend(reasons)
    allow_unmatched = bool(missing) and (set(reasons) == {'no_drug_label'} if legacy
                                         else can_try_package(result['gap_codes']))
    query = package_query(found, product, sections, allow_unmatched=allow_unmatched)
    if query and not blocked.intersection(result['gap_codes']):
        query_product, query_sections, exact = query
        check()
        package, package_reasons = tools.label_package()
        if package is not None:
            # Shared owner enforces its bounded read. A truncated window cannot
            # authorize a negative; keep this identity unresolved instead.
            more, package_reasons = tools.package_sections(package, query_product, query_sections, record.registry,
                exact_approval=exact, **({'allow_variants': True} if variants and not exact else {}))
            windows.extend(more)
            package_pin = dict(package_version=package.version, sqlite_sha256=package.sqlite_sha256,
                manifest_hash=digest(json.loads(package._cache_key[1])))
        reasons = list(dict.fromkeys([*reasons, *package_reasons]))
        if exact:
            result['gap_codes'].extend(package_reasons)
    for hit in windows:
        check()
        complete = hit.get('section_complete') is not False
        excluded_pages = hit.get('excluded_page_numbers')
        if hit.get('truncated') or not complete and not excluded_pages:
            result['gap_codes'].append('source_window_incomplete')
            continue
        if not complete:
            result['gap_codes'].extend(['source_section_ocr_pages_excluded', 'source_window_incomplete'])
        ref = hit['source_ref']
        window = record.registry.delivery_windows.get(ref)
        if window is None or window['text'] != hit['content']:
            raise ItemIdentityError('classification_source_receipt_window_missing')
        record.registry.return_window(ref)
        source = dict(deepcopy(window['source']), start=window['start'], end=window['end'])
        provenance = dict(provider=hit.get('provider', 'hospital'), section_name=hit['section_name'],
            match_level=hit.get('match_level'), selection=deepcopy(found.get('selection', {})),
            **variant_provenance(hit.get('variant_level') or selected_variant))
        if excluded_pages:
            provenance['excluded_page_numbers'] = list(excluded_pages)
        if identity.get('purpose')=='target' and hit.get('physical_source'):
            provenance['physical_source']=deepcopy(hit['physical_source'])
        if hit.get('provider') == 'package':
            provenance['package'] = package_pin
            if pages := affected.get(hit['section_name']):
                provenance['excluded_page_numbers'] = pages
            if identity.get('purpose')=='target':
                provenance['physical_source'] = dict(document_id=source['document_id'],chunk_id=source['chunk_id'],
                    page_no=None,start=source['start'],end=source['end'],section_name=hit['section_name'],**package_pin)
        result['sources'].append(_window(hit['content'], source, complete=complete, provenance=provenance))
    result['sources'] = list({w['source_id']: w for w in result['sources']}.values())
    if not any(w['material_kind'] == 'reference' for w in result['sources']):
        result['gap_codes'] = list(dict.fromkeys([*result['gap_codes'], *reasons])) or ['source_retrieval_no_hit']
    # OCR-partial windows remain in the receipt. Only complete windows can support classification.
    result['gap_codes'] = list(dict.fromkeys(result['gap_codes']))
    return result


def _section_aliases(value):
    from app.services.label_library import section_aliases
    return section_aliases(value)


def restore_windows(registry, identities):
    from app.services.per_check_packet_input import staged_registry
    for identity in identities:
        for window in identity['sources']:
            if window['material_kind'] != 'reference' or not window['complete']:
                continue
            source = window['source']
            # Restore through the existing receipt parser before staging bytes.
            staged = staged_registry(registry.run_id, [dict(source_ref=source['source_ref'], source=source,
                start=source['start'], end=source['end'], text=window['text'])])
            receipt = staged.get(source['source_ref'])
            if list(receipt.delivery_window or ()) != [source['start'], source['end']]:
                raise ItemIdentityError('classification_source_window_boundary_invalid')
            # read() carries derived span fields; mint() stages the unchanged
            # receipt metadata. Keep the registry's exact identity comparison.
            delivery_source = {k: v for k, v in source.items() if k not in ('start', 'end')}
            registry.restore_public(receipt.to_public())
            registry.prepare_window(source['source_ref'], start=source['start'], end=source['end'], text=window['text'], source=delivery_source)
            registry.return_window(source['source_ref'])


def revalidate(host, identities):
    from app.services.check_items_contract import authorize_source
    record = host.item_input
    for identity in identities:
        for window in identity['sources']:
            if not window['complete']:
                continue
            source = window['source']
            error = authorize_source(source, source['source_ref'], registry=record.registry, run_id=host.run_id,
                context=record.context, conn=record.conn, delivery=getattr(record, 'delivery', None))
            if error:
                raise ItemIdentityError('classification_source_changed:' + error)
            package_pin = (window.get('provenance') or {}).get('package')
            if package_pin:
                from app.services.tool_runtime.reference_data_tools import label_package
                package, reasons = label_package()
                if (package is None or reasons or package.version != package_pin['package_version']
                        or package.sqlite_sha256 != package_pin['sqlite_sha256']
                        or digest(json.loads(package._cache_key[1])) != package_pin['manifest_hash']):
                    raise ItemIdentityError('classification_source_package_changed')


def materials(result, row_ids=None, *, check_ids=None, used_only=False):
    values = {}
    declarations = [d for d in result['declarations'] if check_ids is None or set(d['check_ids']).intersection(check_ids)]
    class_ids = {d['id'] for d in declarations}
    selected_ids = {i['identity_id'] for i in result['identities'] if row_ids is None
        or {r['row_id'] for r in i['rows']}.intersection(row_ids)}
    used = {b['source_id'] for cell in result['cells']
        if cell['class_id'] in class_ids and cell['identity_id'] in selected_ids for b in cell['basis']}
    for identity in result['identities']:
        if row_ids is not None and not {r['row_id'] for r in identity['rows']}.intersection(row_ids):
            continue
        checks = list(dict.fromkeys(c for d in declarations if d['id'] in identity['class_ids'] for c in d['check_ids']))
        for window in identity['sources']:
            if (window['material_kind'] != 'reference' or not window['complete']
                    or used_only and window['source_id'] not in used):
                continue
            value = dict(kind='reference', classification_source_id=window['source_id'], text=window['text'],
                source=deepcopy(window['source']), check_ids=checks, object_ids=[],
                classification_row_ids=[r['row_id'] for r in identity['rows']])
            old = values.get(window['source_id'])
            if old:
                old['classification_row_ids'] = list(dict.fromkeys([*old['classification_row_ids'], *value['classification_row_ids']]))
                old['check_ids'] = list(dict.fromkeys([*old['check_ids'], *checks]))
            else:
                values[window['source_id']] = value
    return list(values.values())
