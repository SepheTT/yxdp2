"""Authoring source windows use user-chat ACLs and confirmed identity owners."""
from copy import deepcopy
import json

from app.services.check_items_contract import digest


def _window(text, physical, *, provider='hospital', package=None, complete=True, excluded_pages=None,
            variant_level=None):
    from app.services.packet_classification_sources import variant_provenance

    provenance = dict(provider=provider, section_name=physical['section_name'], physical_source=deepcopy(physical),
                      **variant_provenance(variant_level))
    if package is not None:
        provenance['package'] = package
    if excluded_pages:
        provenance['excluded_page_numbers'] = list(excluded_pages)
    value = dict(text=text,source=deepcopy(physical),material_kind='reference',complete=complete,provenance=provenance)
    from app.services.packet_target_selection import stable_window_key
    value['source_id'] = stable_window_key(value)
    return value


def read(conn, actor, rows, declaration, *, target_label_matching_policy=None, check=lambda:None):
    from app.services.packet_classification_preparation import NAME_INFERENCE_CONTRACT
    from app.services.material_blocks import label_catalog as cards
    from app.services.material_blocks.confirmed_label_windows import read as read_card
    from app.services.packet_classification_sources import (
        TARGET_LABEL_MATCHING_KEY, authority_hash, can_try_package, inventory, lookup_product, target_variants,
    )
    from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope, resolve_retrieval_scope
    from app.services.tool_runtime import reference_data_tools as tools
    from app.services.label_library import VARIANT_LEVELS, section_aliases, variant_sections
    from app.services.label_package_fallback import affected_sections, classification_catalog_choice, ocr_notices, package_query
    from app.services.material_blocks.transaction import bounded_lock_wait
    frozen = dict(fact_preparation=dict(classifications=[declaration],source_sets=[],value_sets={}),
        classification_request_contract=NAME_INFERENCE_CONTRACT,
        **{TARGET_LABEL_MATCHING_KEY: target_label_matching_policy})
    identities = inventory(frozen,rows,{r['row_id'] for r in rows},complete=True,purpose='target')
    documents = cards.inventory(conn,actor)
    preferences = cards.setting(conn,'drug_label_preferences_v1')
    transition = cards.setting(conn,'drug_label_transition_v1')
    incomplete = cards.incomplete_identities(conn,actor)
    for identity in identities:
        check()
        if identity['gap_codes']:
            continue
        lookup = identity['source_lookup']
        if lookup['tool_name']!='read_drug_label':
            raise ValueError('classification_source_adapter_unavailable')
        product = lookup_product(identity['rows'][0]['raw_fields'],lookup)
        variants = target_variants(identity)
        if variants:
            identity['label_variant_lookup'] = True
        choice = classification_catalog_choice(product,documents,preferences,transition.get('hospital_id'),
            cards.identities_complete(incomplete,product),allow_variants=variants,incomplete=incomplete)
        variant_level = choice.get('variant_level')
        sections = variant_sections(lookup['sections']) if variant_level else lookup['sections']
        choice.pop('selected',None)
        if 'label_unconfirmed' in choice['reason_codes']:
            choice['candidates']=[]
        identity['source_authority_hash']=authority_hash(choice)
        blocked = {'needs_product_confirmation','label_unconfirmed','label_catalog_identity_incomplete'}
        if blocked.intersection(choice['reason_codes']):
            identity['gap_codes'] = list(choice['reason_codes']);continue
        selected = choice['candidates']
        ocr_limits = {}
        affected = {}
        if choice.get('selection_reason') and len(selected)==1:
            doc = next(d for d in documents if d['doc_id']==selected[0]['doc_id'])
            def scope_now():
                check()
                return resolve_retrieval_scope(conn,AuthorizationContext(kind='user_chat',actor_user_id=actor),
                    RequestedScope(requested_doc_ids=(doc['doc_id'],)))
            with bounded_lock_wait(conn):
                windows,reasons = read_card(conn,doc,sections,scope_now,ocr_limits=ocr_limits)
            identity['sources'].extend(_window(w['text'],w['physical'],complete=w['section_complete'],
                excluded_pages=w.get('excluded_page_numbers'),variant_level=variant_level) for w in windows)
            identity['gap_codes'].extend(reasons)
            affected = affected_sections(ocr_limits, sections)
            remaining = [s for s in sections if s not in affected and not any(
                w['provenance']['section_name'] in section_aliases(s) for w in identity['sources'])]
            if remaining and (cards.legacy_matching() or can_try_package(identity['gap_codes'])):
                from app.services.packet_classification_reader import read_windows
                more,receipt = read_windows(conn,doc,remaining,scope_now)
                identity['sources'].extend(_window(w['text'],w['physical'],complete=w['section_complete'],
                    excluded_pages=w.get('excluded_page_numbers'),variant_level=variant_level) for w in more)
                identity['gap_codes'].extend(code for section in receipt['sections']
                    if section['state'] not in ('ready','missing') for code in section['reason_codes'])
        elif not cards.legacy_matching():
            identity['gap_codes'].extend(choice['reason_codes'])
        notices = ocr_notices(ocr_limits, sections)
        if notices:
            identity['ocr_notices'] = list(notices.values())
        query = package_query(dict(selection=choice, reason_codes=identity['gap_codes'], **ocr_limits),
            product, sections, allow_unmatched=can_try_package(identity['gap_codes']))
        if query:
            query_product, query_sections, exact = query
            package,reasons = tools.label_package()
            if package is not None:
                pin = dict(package_version=package.version,sqlite_sha256=package.sqlite_sha256,
                    manifest_hash=digest(json.loads(package._cache_key[1])))
                found = package.find(query_product, query_sections,
                    **({'exact_approval': True} if exact else {'allow_variants': True} if variants else {}))
                reasons = found['reason_codes']
                for hit in found['results']:
                    check()
                    if len(hit['text'])>tools.MAX_SECTION_CHARS:
                        identity['gap_codes'].append('source_window_incomplete');continue
                    label = hit['locator']['label_id']
                    physical = dict(document_id=f'label:{package.version}:{label}',chunk_id=f"{label}#{hit['section']}",
                        page_no=None,start=0,end=len(hit['text']),section_name=hit['section'],**pin)
                    level = hit['locator'].get('level')
                    identity['sources'].append(_window(hit['text'],physical,provider='package',package=pin,
                        excluded_pages=affected.get(hit['section']) if exact else None,
                        variant_level=level if level in VARIANT_LEVELS else variant_level))
            identity['gap_codes'].extend(reasons)
        if not identity['sources']:
            identity['gap_codes'].append('source_retrieval_no_hit')
        identity['gap_codes'] = list(dict.fromkeys(identity['gap_codes']))
    return identities
