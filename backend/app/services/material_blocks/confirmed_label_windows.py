"""One exact confirmed-card reader; the caller supplies an existing ACL context."""
from copy import deepcopy
from dataclasses import asdict
import json


def read(conn, doc, sections, scope_now, *, section_locations=None, ocr_limits=None):
    from app.core.database import loads_json
    from app.services.document_ocr_quality import unreliable_pages
    from app.services.material_blocks.label_sections import PRIORITY, DOSE, PEDIATRIC
    from app.services.label_library import section_aliases
    from app.services.label_package_fallback import ocr_location_limits
    from app.services.material_blocks import label_catalog as cards
    from app.services.document_retrieval_gateway import fetch_evidence
    from app.services.document_retrieval_projection_service import chunk_text_hash
    from app.services.document_identity_extractor import load_document, snapshot, digest, live_sections
    from app.services.document_file_identity_service import projection_matches, confirmation_revision_matches
    wanted = set(PRIORITY if sections is None else {alias for name in sections for alias in section_aliases(name)})
    for aliases in (DOSE, PEDIATRIC):
        if wanted & aliases:
            wanted.update(aliases)
    live = load_document(conn, doc['doc_id'], lock='share', include_active_ocr_quality=True)
    if (cards.qualifies(live,conn) or digest(live['identity_card_json'])!=doc['card_hash']
            or not confirmation_revision_matches(conn,doc['doc_id'],doc['card_revision'],live['identity_card_revision'])
            or not cards.same_file_pin(conn,doc,live)):
        raise ValueError('label_source_changed')
    scope = scope_now()
    identity = next((i for i in scope.canonical_scopes if i.doc_id==doc['doc_id']),None)
    if identity is None:
        raise ValueError('label_access_denied')
    source = snapshot(live)
    if identity.active_parse_run_id!=source['parse_run_id'] or identity.active_projection_id!=source['projection_id']:
        raise ValueError('label_source_changed')
    cache = section_locations if section_locations is not None else {}
    excluded = unreliable_pages(loads_json(live.get('_active_ocr_quality'), None))
    key = (doc['doc_id'],doc['card_hash'],digest(source),tuple(excluded))
    if key not in cache:
        cache[key] = (live['identity_card_json'].get('sections',[]) if not excluded and projection_matches(
            live['identity_card_json'].get('source_snapshot'),live) else live_sections(conn,live))
    ordered = sorted(cache[key],key=lambda s: PRIORITY.index(s['section_name']) if s['section_name'] in PRIORITY else len(PRIORITY))
    verified = []
    windows,reasons = [],[]
    for section in ordered:
        name = section['section_name']
        if name not in wanted:
            continue
        complete = section['state'] == 'ready'
        excluded_pages = section.get('excluded_page_numbers')
        if not complete or not section.get('fragments'):
            reasons.extend(section.get('reason_codes') or ['label_section_'+section['state']])
            if not (section['state'] == 'partial' and excluded_pages and section.get('fragments')):
                continue
        anchors = section['fragments']
        opened = fetch_evidence(conn,exact_chunk_ids=[a['chunk_id'] for a in anchors],exact_evidence_scope=identity)
        by_id = {h['kb_chunk_id']:{**h,'text':h.get('evidence_text',h.get('text'))} for h in opened}
        pending,previous = [],-1
        for anchor in anchors:
            hit = by_id.get(anchor['chunk_id'])
            if not hit:
                reasons.append('label_projection_incomplete');break
            ref = hit.get('source_ref') or {}
            ref = json.loads(ref) if isinstance(ref,str) else ref
            base,order = ref.get('char_start'),hit.get('chunk_order')
            if type(order) is not int or order<=previous:
                reasons.append('label_order_unreliable');break
            previous = order
            if (anchor['doc_id']!=doc['doc_id'] or anchor['parse_run_id']!=source['parse_run_id']
                    or anchor['projection_id']!=source['projection_id'] or anchor['source_unit_id']!=hit.get('source_unit_id')
                    or anchor['page_no']!=hit.get('page_no') or anchor['evidence_text_hash']!=chunk_text_hash(hit['text'])
                    or type(base) is not int or not base<=anchor['char_start']<anchor['char_end']<=base+len(hit['text'])):
                reasons.append('label_anchor_invalid');break
            start = anchor['char_start']-base
            excerpt = hit['text'][start:anchor['char_end']-base]
            physical = dict(document_id=doc['doc_id'],chunk_id=hit['kb_chunk_id'],unit_id=hit.get('source_unit_id'),
                page_no=hit.get('page_no'),start=start,end=start+len(excerpt),card_revision=doc['card_revision'],
                card_hash=doc['card_hash'],source_version=doc['source_version'],source_snapshot=deepcopy(source),
                parse_run_id=source['parse_run_id'],projection_id=source['projection_id'],section_name=name,
                exact_evidence_scope=asdict(identity))
            window = dict(text=excerpt,chunk_text=hit['text'],physical=physical,section_complete=complete,
                document_name=scope.authoritative_doc_title(doc['doc_id']),evidence_text_hash=hit.get('evidence_text_hash'))
            if excluded_pages:
                window['excluded_page_numbers'] = excluded_pages
            pending.append(window)
        else:
            if identity not in scope_now().canonical_scopes:
                raise ValueError('label_access_denied')
            if excluded_pages:
                verified.append(section)
            if not section.get('heading_only'):
                windows.extend(pending)
    if excluded and ocr_limits is not None:
        # Unrequested anchored sections account for their own pages. A failed
        # verification of a requested anchor cannot establish its attribution.
        other = [section for section in ordered if section['section_name'] not in wanted]
        _, unattributed = ocr_location_limits([*verified, *other], excluded)
        affected, _ = ocr_location_limits(verified, excluded)
        if affected:
            ocr_limits['ocr_excluded_sections'] = affected
        if unattributed:
            ocr_limits['ocr_unattributed_pages'] = unattributed
    return windows,reasons
