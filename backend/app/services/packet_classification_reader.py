"""Private exact-window reader for the declared classification preparation only."""
from copy import deepcopy
from dataclasses import asdict
import json
import re

from app.services.check_items_contract import digest

POLICY = 'classification-local-sections/v1'


def locate(chunks, live, requested, *, document_ir):
    """Preserve projection order; each rejected continuity edge starts a segment."""
    from app.services.material_blocks.label_sections import assemble, split_at_ocr_gaps, split_sections
    from app.services.document_identity_extractor import _anchors
    from app.services.document_ocr_quality import EXCLUDED_PAGES
    from app.services.document_retrieval_projection_service import rebuild_v3_evidence_text
    from app.services.label_library import section_aliases
    excluded = document_ir.get(EXCLUDED_PAGES, [])
    segments, breaks = [], []
    page_segments = list(split_at_ocr_gaps(chunks, excluded))
    for index, (page_chunks, missing_after) in enumerate(page_segments):
        current = []
        for chunk in page_chunks:
            try:
                assemble([*current, chunk])
            except ValueError as exc:
                if current:
                    segments.append((current, []))
                breaks.append(dict(before_chunk_id=chunk['chunk_id'], reason=str(exc)))
                current = []
            current.append(chunk)
        segments.append((current, missing_after))
        if missing_after:
            next_chunk = page_segments[index+1][0][0]['chunk_id'] if index+1 < len(page_segments) else None
            breaks.append(dict(before_chunk_id=next_chunk, reason='source_section_ocr_pages_excluded',
                               excluded_page_numbers=missing_after))
    located, seen = [], set()
    for number, (segment, missing_after) in enumerate(segments):
        text, spans = assemble(segment)
        candidates = split_sections(text, include_empty=bool(missing_after))
        real = []
        for section in candidates:
            # A cut may remove the reference verb immediately before a bracket.
            # Recover only that original unit's prefix for heading context; it
            # is never delivered or joined into the returned evidence window.
            first = next((s for s in spans if s[0] <= section['start'] < s[1]), None)
            if first:
                a, _, hit, overlap = first
                offset = hit['source_ref']['char_start'] + overlap + section['start'] - a
                prefix_chunk = dict(hit, source_ref=dict(hit['source_ref'], char_start=0, char_end=offset))
                prefix = rebuild_v3_evidence_text(document_ir, prefix_chunk).rsplit('\n', 1)[-1].strip()
                if re.search(r'(?:见|详见|参见|参阅|参照|请参考|同)\s*$', prefix):
                    continue
            real.append(section)
        for section in real:
            if not section.get('has_body', True):
                continue
            names = [name for name in requested if section['section_name'] in section_aliases(name)]
            if not names:
                continue
            seen.update(names)
            # The next real heading in this same segment must close the body.
            following = next((s for s in real if s['start'] > section['start']), None)
            end = following['start'] if following else len(text)
            anchors = _anchors(spans, section['start'], end, live)
            complete = following is not None
            missing = missing_after if not complete else []
            located.append(dict(section_name=section['section_name'], requested_names=names,
                state='ready' if complete else 'partial', fragments=anchors, segment=number,
                **({'excluded_page_numbers': missing} if missing else {}),
                reason_codes=(['source_section_ocr_pages_excluded'] if missing else
                              [] if complete else ['source_section_boundary_incomplete'])))
    for name in requested:
        if name not in seen:
            located.append(dict(section_name=name, requested_names=[name], state='unknown' if breaks else 'missing',
                fragments=[], reason_codes=['source_section_unlocatable' if breaks else 'section_heading_missing']))
    # Duplicate headings of the same requested section are not a chosen variant.
    for name in requested:
        matches = [s for s in located if name in s['requested_names']]
        if len(matches) > 1:
            for section in matches:
                section.update(state='unknown', reason_codes=['source_section_ambiguous'])
    return located, breaks


def read_windows(conn, doc, requested, scope_now):
    """Read exact confirmed source bytes under a caller-owned existing ACL scope."""
    from app.core.database import fetch_one, loads_json
    from app.services.material_blocks import label_catalog as cards
    from app.services.material_blocks.transaction import bounded_lock_wait
    from app.services.document_identity_extractor import load_document, snapshot
    from app.services.document_file_identity_service import confirmation_revision_matches
    from app.services.document_ir_repository_service import load_document_ir_view
    from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
    from app.services.document_retrieval_projection_service import rebuild_v3_evidence_text, chunk_text_hash
    from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope, resolve_retrieval_scope, open_canonical_children
    with bounded_lock_wait(conn):
        # The normal selection is mandatory, and the fresh scope still has to
        # declare the capability; a stale selected doc_id is not authority.
        live = load_document(conn, doc['doc_id'], lock='share')
        if (cards.qualifies(live, conn) or digest(live['identity_card_json']) != doc['card_hash']
                or not confirmation_revision_matches(conn, doc['doc_id'], doc['card_revision'], live['identity_card_revision'])
                or not cards.same_file_pin(conn, doc, live)):
            raise ValueError('label_source_changed')
        scope = scope_now()
        exact = next((i for i in scope.canonical_scopes if i.doc_id == doc['doc_id']), None)
        source = snapshot(live)
        if exact is None:
            raise ValueError('label_access_denied')
        if exact.active_parse_run_id != source['parse_run_id'] or exact.active_projection_id != source['projection_id']:
            raise ValueError('label_source_changed')
        view = load_document_ir_view(conn, source['parse_run_id'])
        record = fetch_one(conn, 'SELECT * FROM document_retrieval_projections WHERE projection_id=%s AND source_document_id=%s AND parse_run_id=%s',
            (source['projection_id'], doc['doc_id'], source['parse_run_id']))
        if not record or record['projection_hash'] != source['projection_hash']:
            raise ValueError('label_source_changed')
        projection = load_retrieval_projection(record, document_ir=view['document_ir'])
        chunks = []
        for value in projection['chunks']:
            hit = deepcopy(value)
            hit['source_ref'] = loads_json(hit.get('source_ref'), {})
            hit['text'] = rebuild_v3_evidence_text(view['document_ir'], hit)
            if chunk_text_hash(hit['text']) != hit['evidence_text_hash']:
                raise ValueError('source_projection_hash_mismatch')
            chunks.append(hit)
        sections, breaks = locate(chunks, live, requested, document_ir=view['document_ir'])
        results = []
        for section in sections:
            complete = section['state'] == 'ready'
            if not complete and not (section['state'] == 'partial' and section.get('excluded_page_numbers')):
                continue
            anchors = section['fragments']
            opened = []
            for start in range(0, len(anchors), 8):
                opened.extend(open_canonical_children(conn, resolved_scope=scope, exact_scope=exact,
                    chunk_ids=list(dict.fromkeys(a['chunk_id'] for a in anchors[start:start+8]))))
            hits = {h['kb_chunk_id']: h for h in opened}
            pending, previous = [], -1
            for anchor in anchors:
                hit = hits.get(anchor['chunk_id'])
                if hit is None:
                    raise ValueError('label_projection_incomplete')
                text = hit.get('evidence_text', hit.get('text'))
                ref = loads_json(hit.get('source_ref'), {})
                base, order = ref.get('char_start'), hit.get('chunk_order')
                if (type(order) is not int or order <= previous or anchor['doc_id'] != doc['doc_id']
                        or anchor['parse_run_id'] != source['parse_run_id'] or anchor['projection_id'] != source['projection_id']
                        or anchor['source_unit_id'] != hit.get('source_unit_id') or anchor['page_no'] != hit.get('page_no')
                        or anchor['evidence_text_hash'] != chunk_text_hash(text) or type(base) is not int
                        or not base <= anchor['char_start'] < anchor['char_end'] <= base + len(text)):
                    raise ValueError('label_anchor_invalid')
                previous = order
                start = anchor['char_start'] - base
                pending.append((hit, text[start:anchor['char_end']-base], start))
            if exact not in scope_now().canonical_scopes:
                raise ValueError('label_access_denied')
            for hit, excerpt, start in pending:
                physical=dict(document_id=doc['doc_id'],chunk_id=hit['kb_chunk_id'],unit_id=hit.get('source_unit_id'),
                    page_no=hit['page_no'],start=start,end=start+len(excerpt),section_name=section['section_name'],
                    parse_run_id=source['parse_run_id'],projection_id=source['projection_id'],
                    card_hash=doc['card_hash'],card_revision=doc['card_revision'],source_version=doc['source_version'],
                    source_snapshot=deepcopy(source),exact_evidence_scope=asdict(exact))
                results.append(dict(text=excerpt,physical=physical,document_name=scope.authoritative_doc_title(doc['doc_id']),
                    evidence_text_hash=hit['evidence_text_hash'],section_complete=complete,
                    **({'excluded_page_numbers': section['excluded_page_numbers']} if not complete else {})))
        receipt = dict(reader_policy=POLICY, source_snapshot=source, card_hash=doc['card_hash'], card_revision=doc['card_revision'],
            ir_hash=view['document_ir']['ir_hash'], projection_hash=projection['projection_hash'], breaks=breaks,
            sections=sections)
        return results, receipt


def read(reader, doc, requested):
    """The ordinary run owner mints only its own freshly authorized windows."""
    from app.services.material_blocks import label_catalog as cards
    from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope, resolve_retrieval_scope
    conn,run_id,actor,registry=reader.conn,reader.run_id,reader.actor,reader.registry
    cards.load_tool_scope(conn,run_id,actor)
    def scope_now():
        with cards._host_read(run_id,actor):
            return resolve_retrieval_scope(conn,AuthorizationContext(kind='skill_run',actor_user_id=actor,
                persisted_run_id=run_id),RequestedScope(requested_doc_ids=(doc['doc_id'],)))
    windows,receipt=read_windows(conn,doc,requested,scope_now)
    results=[]
    for window in windows:
        physical=window['physical'];excerpt=window['text'];start=physical['start']
        minted=registry.mint(document_id=doc['doc_id'],document_name=window['document_name'],
            chunk_id=physical['chunk_id'],page_no=physical['page_no'],exact_evidence_scope=physical['exact_evidence_scope'],
            excerpt=excerpt,delivery_window=(start,physical['end']),runtime_owner='tool_runtime',origin_run_id=run_id,
            usage='citation',channel='confirmed_label',evidence_text_hash=window['evidence_text_hash'])
        if minted.excerpt!=excerpt:raise ValueError('label_fragment_uncitable')
        results.append(dict(source_ref=minted.source_ref,section_name=physical['section_name'],section_complete=window['section_complete'],
            content=excerpt,provider='hospital',doc_id=doc['doc_id']))
        if window.get('excluded_page_numbers'):
            results[-1]['excluded_page_numbers'] = window['excluded_page_numbers']
        if getattr(reader,'include_physical',False):results[-1]['physical_source']=physical
    receipt['windows']=[dict(source_ref=h['source_ref'],section_name=h['section_name'],text_hash=digest(h['content'])) for h in results]
    receipt['reader_hash']=digest(receipt)
    return results,receipt
