"""Bounded catalog projections; no changes to Chat or citation validation."""
import hashlib
from contextvars import ContextVar
from fastapi import HTTPException
from app.services import patient_record_tools as old, patient_record_qa_evidence as evidence
from app.services import patient_record_search as search
from app.services.patient_record_fact_schema import SCHEMAS
from app.services.patient_record_line_groups import TextWindow, group_native_lines, joined_fragment, native_page_bounds
from app.services.patient_record_output_budget import paginate, size, BUDGETS, ENVELOPE_RESERVE

COMPACT_FIELDS = dict(
    basic_info=('name', 'value', 'date'),
    diagnosis=('name', 'category', 'assertion'),
    lab_result=('name', 'result', 'unit', 'sampling_time', 'report_time', 'abnormal_flag'),
    medication_order=('name', 'dose', 'unit', 'route', 'frequency', 'start_time', 'stop_time', 'order_type', 'assertion'),
    exam_report=('name', 'conclusion', 'time'), vital_sign=('name', 'value', 'unit', 'time'),
    procedure=('name', 'date', 'assertion'), billing=('name', 'quantity', 'unit', 'amount', 'date'))
NAVIGATION_NOTICE = '仅供导航，不能引用；返回有上限、可翻页。翻页保持筛选参数和 page_size。'
# Optional in-process observer. Never put the unpaged set into the search result.
SEARCH_FIRST_PAGE_OBSERVER = ContextVar('patient_record_search_first_page_observer', default=None)


def navigation_notice(ctx):
    reading = ('快照原文用 patient_record_read_original 的 record_document_id 参数读取目录文书，不使用页码。'
               if ctx.get('source_kind') == 'mda_medcase' else
               'PDF 原文用 patient_record_read_original 的 page_no 参数按页读。')
    return NAVIGATION_NOTICE + reading


def navigation_page(args, ctx, items, metadata, filters):
    from app.services.patient_record_output_budget import encoded
    fingerprint = hashlib.sha256(encoded([ctx['version_id'], ctx['parse_run_id'],
        args.tool, args.page_size, filters]).encode()).hexdigest()[:24]
    cursor = args.cursor
    if cursor != 0:
        prefix, separator, offset = str(cursor).partition(':')
        if prefix != fingerprint or not separator or not offset.isdecimal():
            raise ValueError('PATIENT_RECORD_CURSOR_INVALID_KEEP_FILTERS_AND_PAGE_SIZE')
        cursor = int(offset)
    page = paginate(args.tool, items, metadata, cursor, args.page_size)
    if page['has_more']:
        page['next_cursor'] = fingerprint + ':' + str(page['next_cursor'])
    return page


def overview(conn, ctx, version, run, args, call_id):
    counts = {}
    documents = []
    for d in ctx['directory']['items']:
        kind = d.get('document_type')
        if args.document_type and kind != args.document_type:
            continue
        counts[kind] = counts.get(kind, 0) + 1
        documents.append(dict(document_id=d.get('document_id'), record_document_id=d.get('document_id'), type=kind,
            title=d.get('title'), start_page=d.get('start_page'), end_page=d.get('end_page'),
            count=len(d.get('unit_ids', [])),
            **({k:d[k] for k in ('detail_count',) if k in d}),
            **({k:d[k] for k in ('date_raw', 'date') if d.get(k)}),
            **({'source_kind':'mda_medcase'} if ctx.get('source_kind')=='mda_medcase' else {})))
    return navigation_page(args, ctx, documents, {**old.metadata(conn, ctx),
        'total':len(documents), 'document_type_counts':counts,
        'notice':(ctx.get('facts_availability') or {}).get('notice','')+'计数不证明完整。' + navigation_notice(ctx)}, dict(document_type=args.document_type))


def records(conn, ctx, version, run, args, call_id):
    if args.category not in SCHEMAS:
        raise HTTPException(422, 'PATIENT_RECORD_CATEGORY_REQUIRED')
    allowed = SCHEMAS[args.category].model_fields
    if any(field not in allowed for field in args.fields):
        raise HTTPException(422, 'PATIENT_RECORD_FIELDS_INVALID')
    meta = dict(status='complete' if ctx['generation_id'] else 'classification_unavailable',
                category=args.category, generation_id=ctx['generation_id'], notice=navigation_notice(ctx))
    all_items = []; page = 1
    if ctx['generation_id']:
        while True:
            batch = old.facts.list_facts(conn, version, run, args.category, page=page, page_size=200,
                                         generation_id=ctx['generation_id'])
            all_items.extend(batch['items'])
            if len(all_items) >= batch['total']:
                break
            if not batch['items']:
                raise HTTPException(409, 'PATIENT_RECORD_INCOMPLETE_CLASSIFICATION')
            page += 1
    items = []
    selected_fields = args.fields or (tuple(allowed) if args.detail else COMPACT_FIELDS[args.category])
    terms = [t.casefold() for t in ([args.query] if isinstance(args.query, str) else args.query or []) if t]
    for fact in all_items:
        fields = fact.get('fields', {})
        # A query searches requested fields, or the item name by default; any listed term matches.
        if terms and not any(t in str(fields.get(k) or '').casefold()
                             for t in terms for k in (args.fields or ['name'])):
            continue
        for source in fact['sources']:
            if source.get('version_id') != ctx['version_id'] or source.get('parse_run_id') != ctx['parse_run_id']:
                raise HTTPException(409, 'PATIENT_RECORD_SOURCE_SCOPE_INVALID')
        row = dict(fact_id=fact.get('occurrence_id'), quality=fact.get('quality'),
                   pages=sorted({s['page_no'] for s in fact['sources'] if s['page_no'] is not None}),
                   fields={k: fields[k] for k in selected_fields if k in fields}, citation_eligible=False)
        if args.detail:
            from app.services.material_blocks.assembly import MATERIAL_FETCH
            source_fields = ('page_no','unit_id','row_no','start','end') if MATERIAL_FETCH.get() else ('page_no','unit_id','row_no','excerpt','field_spans')
            source_fields=(*source_fields,'version_id','parse_run_id','locator','char_start','char_end','start','end') if ctx.get('source_kind')=='mda_medcase' else source_fields
            row['sources'] = [{k:s.get(k) for k in source_fields} for s in fact['sources']]
            if not MATERIAL_FETCH.get(): row['normalized'] = fact.get('normalized', {})
        items.append(row)
    return paginate(args.tool, items, {**meta, 'total': len(items) if ctx['generation_id'] else None,
        'notice':((ctx.get('facts_availability') or {}).get('notice') or '') + meta['notice']}, args.cursor, args.page_size)


def snapshot_search(conn, version, keywords, allowed):
    """Merge real overlapping positions before projecting their unit intersections."""
    from app.services.patient_record_runtime_source import snapshot_material
    snap, directory = snapshot_material(conn, version)
    units = [u for u in snap['units'] if u['unit_id'] in allowed]
    details = {}
    for unit in units:
        details.setdefault(unit['source']['locator']['detail_id'], []).append(unit)
    identity = snap['units'][0]['source']['locator'] if snap['units'] else {}
    shared_keys = ('version_id','parse_run_id','snapshot_sha256','manifest_sha256')
    items = []; match_count = 0
    for selected in details.values():
        selected.sort(key=lambda u:u['source']['locator']['detail_start'])
        text = ''.join(u['full_text'] for u in selected)
        positions = sorted((m['detail_match_start'], m['detail_match_end'])
            for word in keywords for m in search.find_snapshot_matches(selected, word))
        ranges = []
        for start, end in positions:
            if ranges and start < ranges[-1]['end']:
                ranges[-1]['end'] = max(end, ranges[-1]['end'])
            else:
                ranges.append(dict(start=start, end=end))
        groups = {}
        for interval in ranges:
            lo, hi = interval['start'], interval['end']
            locators = []
            for unit in selected:
                loc = unit['source']['locator']
                a, b = max(lo,loc['detail_start']), min(hi,loc['detail_end'])
                if a >= b:
                    continue
                locators.append({k:v for k,v in loc.items() if k not in (*shared_keys,'start','end')}
                    | dict(start=a-loc['detail_start'], end=b-loc['detail_start']))
            if not locators:
                continue
            key = locators[0]['unit_id']
            if key not in groups:
                groups[key] = dict(page_no=None, unit_id=key, representation='full_text',
                    source_kind='mda_medcase', hit_count=0, ranges=[], locators=[],
                    snippet=dict(before=text[max(0,lo-35):lo], match=text[lo:hi], after=text[hi:hi+35]))
            group = groups[key]
            group['hit_count'] += 1
            group['ranges'].append(interval)
            group['locators'].extend(locators)
            match_count += 1
        items.extend(groups.values())
    # Same completeness rule as the shared snapshot scanner.
    return dict(items=items, match_count=match_count, unsearched_pages=[],
        completeness=search.completeness([], directory['document_structure'], manifest=snap['manifest']),
        source_identity={k:identity[k] for k in ('snapshot_sha256','manifest_sha256') if k in identity})


def search_records(conn, ctx, version, run, args, call_id):
    if not args.keywords or any(not w.strip() or len(w) > 100 for w in args.keywords):
        raise HTTPException(422, 'PATIENT_RECORD_KEYWORDS_INVALID')
    all_documents = ctx['directory']['items']
    known = {d['document_id'] for d in all_documents}
    if set(args.record_document_ids) - known:
        raise HTTPException(422, 'PATIENT_RECORD_DOCUMENT_INVALID')
    selected = [d for d in all_documents if
        (not args.document_types or d.get('document_type') in args.document_types) and
        (not args.record_document_ids or d['document_id'] in args.record_document_ids)]
    documents = {uid:doc for doc in selected for uid in doc['unit_ids']}
    limited = bool(args.document_types or args.record_document_ids)
    scope = dict(kind='documents' if limited else 'whole_record',
        document_types=sorted(set(args.document_types)), record_document_ids=sorted(set(args.record_document_ids)))
    words = list(dict.fromkeys(args.keywords))
    if ctx.get('source_kind') == 'mda_medcase':
        scanned = snapshot_search(conn, version, words, set(documents))
        items = scanned['items']
    else:
        rows = old.processing.page_rows(conn, run['parse_run_id'])
        if limited:
            rows = [row for row in rows if any((doc.get('start_page') or 0) <= row['page_no'] <=
                (doc.get('end_page') or 0) for doc in selected)]
        scanned = old.access.scan_search(conn, version, run, rows,
            words, include_other_text=args.include_other_text, document_by_unit=documents,
            physical=True, merge_windows=True, allowed_unit_ids=set(documents) if limited else None)
        items = [{k:m.get(k) for k in ('page_no','unit_id','representation','snippet','quality_grade',
            'recognition','scan_origin','page_handwriting_signal')} for m in scanned['items']]
    unfinished = bool(scanned['unsearched_pages']) or scanned.get('completeness',{}).get('status') not in (None,'complete')
    result = navigation_page(args, ctx, items, dict(
        status='partial' if unfinished else 'complete', total=len(items),
        match_count=scanned['match_count'], unsearched_pages=scanned['unsearched_pages'], search_scope=scope,
        **({'source_identity':scanned['source_identity']} if 'source_identity' in scanned else {}),
        citation_eligible=False, notice=(('限定范围内' if limited else '整份病历范围') +
            ('检索尚未完成。' if unfinished else '完成检索。')) + navigation_notice(ctx)),
        dict(**scope, keywords=words, include_other_text=args.include_other_text))
    observer = SEARCH_FIRST_PAGE_OBSERVER.get()
    if observer is not None and result['page'] == 1 and result['has_more']:
        observer(scanned['match_count'], items, unfinished)
    return result


# Stated once per read_original response instead of on every unit.
SHARED_SOURCE_FIELDS = ('qa_run_id', 'general_run_id', 'tool_call_id', 'encounter_id', 'version_id', 'parse_run_id',
                        'page_no', 'citation_eligible')


def full_source(payload, source):
    """Host-side view of one compact source: the response's shared identity, the
    defaults compact_source omits, then the unit's own fields. Authority stays the
    server receipt: citation checks resolve source_ref against it, never this view."""
    if not (isinstance(payload, dict) and payload.get('tool') == 'patient_record_read_original'):
        return source
    shared = {k: payload[k] for k in SHARED_SOURCE_FIELDS if k in payload}
    if payload.get('source_kind') == 'mda_medcase':
        shared.update({k: payload[k] for k in ('source_kind', 'quality') if k in payload}, page_no=None)
    # Omitted unit_length means the whole unit was delivered from offset 0.
    whole = {'unit_length': source['end']} if 'unit_length' not in source and source.get('start') == 0 \
        and type(source.get('end')) is int else {}
    return {**shared, 'representation': 'full_text', **whole, **source}


def compact_source(source_ref, unit_id, representation, lo, end, length, unit_flags):
    """Per-unit model view. Call identity, page and quality are stated once on
    the response; the full receipt stays server-side for citation checks."""
    return dict(source_ref=source_ref, unit_id=unit_id, start=lo, end=end,
                **({'unit_length': length} if lo or end < length else {}),
                **({'representation': representation} if representation != 'full_text' else {}), **unit_flags)


def snapshot_read_original(conn, ctx, version, run, args, call_id):
    """Pack snapshot ranges by actual serialized size; receipts keep their old
    snapshot_continuation state and are minted only after the range fits."""
    from app.services.patient_record_runtime_source import snapshot_material
    from app.services.patient_record_output_budget import budget_for
    first, last = args.start_unit_id, args.end_unit_id
    if (first or last) and (args.unit_id or args.continuation or args.source_ref):
        raise HTTPException(422, 'PATIENT_RECORD_UNIT_RANGE_INVALID')
    if args.page_no is not None or args.representation != 'full_text':
        raise HTTPException(422, 'PATIENT_RECORD_SOURCE_UNSUPPORTED')
    snap, directory = snapshot_material(conn, version)
    units = snap['units']; by_id = {u['unit_id']:u for u in units}
    unit_ids = getattr(args, 'unit_ids', [])
    offset = 0; window_end = None
    if args.continuation or args.source_ref:
        receipt = evidence.lookup(conn, ctx, args.continuation or args.source_ref)
        if not receipt:
            raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
        if args.continuation:
            state = receipt.get('snapshot_continuation')
            if not state:
                raise HTTPException(422, 'PATIENT_RECORD_CONTINUATION_INVALID')
            selected, index, offset, window_end = state
        else:
            selected = [receipt['unit_id']]; index = 0
        if args.unit_id and args.unit_id != selected[index]:
            raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
        if args.match_context and not args.continuation:
            offset, window_end = evidence.match_window(by_id[selected[0]]['full_text'], receipt['match_start'], receipt['match_end'])
    elif first or last:
        endpoints = {uid for uid in (first, last) if uid}
        if endpoints - by_id.keys():
            raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
        document = next((d for d in directory['items'] if (first or last) in d['unit_ids']), None)
        if not document or (args.record_document_id and args.record_document_id != document['document_id']):
            raise HTTPException(422, 'PATIENT_RECORD_UNIT_RANGE_INVALID')
        ids = document['unit_ids']
        if not endpoints.issubset(ids):
            raise HTTPException(422, 'PATIENT_RECORD_UNIT_RANGE_INVALID')
        start = ids.index(first) if first else 0
        end = ids.index(last) if last else len(ids) - 1
        if start > end:
            raise HTTPException(422, 'PATIENT_RECORD_UNIT_RANGE_INVALID')
        selected, index = ids[start:end + 1], 0
    else:
        selected = list(dict.fromkeys(unit_ids)) if unit_ids else [u['unit_id'] for u in units if
            (not args.unit_id or u['unit_id'] == args.unit_id) and
            (not args.record_document_id or any(d['document_id'] == args.record_document_id and u['unit_id'] in d['unit_ids'] for d in directory['items']))]
        if not args.unit_id and not unit_ids and not args.record_document_id:
            raise HTTPException(422, 'PATIENT_RECORD_LOCATION_REQUIRED')
        index = 0
    if not selected or any(uid not in by_id for uid in selected):
        raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
    document_id = next((d['document_id'] for d in directory['items'] if set(selected) <= set(d['unit_ids'])), None)
    result = dict(status='complete', items=[], continuation=None, has_more=False, next_cursor=None,
        source_kind='mda_medcase', quality='snapshot_original', citation_eligible=True,
        **({'record_document_id':document_id} if document_id else {}),
        notice='静态院内快照；不证明院内资料完整。每个 source_ref 仅证明对应 unit 的已交付区间。')
    limit = budget_for(args.tool) - ENVELOPE_RESERVE
    while index < len(selected) and len(result['items']) < args.page_size:
        unit = by_id[selected[index]]; text = unit['full_text']
        stop = min(len(text), window_end) if window_end is not None else len(text)
        if offset >= stop:
            index += 1; offset = 0
            continue
        end = min(stop, old.chunk_end(text, offset, budget_for(args.tool)))
        date = (unit.get('content') or {}).get('visit_date')
        def item_at(hi):
            return dict(text=text[offset:hi], source=compact_source('0'*36, unit['unit_id'], 'full_text',
                offset, hi, len(text), {'source_date':date} if date else {}))
        # Include the continuation's worst-case width. The catalog's identity
        # and ToolDispatchResult fields fit in the same envelope reserve as PDF.
        def fits(hi):
            return size({**result, 'items':[*result['items'], item_at(hi)],
                         'continuation':'0'*36, 'has_more':True}) <= limit
        if not fits(end):
            left, right = offset+1, end
            while left <= right:
                middle = (left+right)//2
                if fits(middle): left = middle+1
                else: right = middle-1
            if right <= offset:
                if result['items']: break
                raise ValueError('PATIENT_RECORD_ORIGINAL_METADATA_TOO_LARGE')
            end = right
        next_index, next_offset = (index+1, 0) if end == stop else (index, end)
        state = [selected, next_index, next_offset, window_end] if next_index < len(selected) else None
        source = evidence.register(conn, ctx, call_id, unit_id=unit['unit_id'], page_no=None,
            representation='full_text', start=offset, end=end, text=text, quality='snapshot_original',
            citation_eligible=True, snapshot_continuation=state, unit_length=len(text))
        item = item_at(end)
        item['source']['source_ref'] = source['source_ref']
        # Provenance owns dates too; the planning value above only sizes JSON.
        if source.get('source_date'): item['source']['source_date'] = source['source_date']
        result['items'].append(item)
        result['continuation'] = source['source_ref'] if state else None
        index, offset = next_index, next_offset
    result['has_more'] = bool(result['continuation'])
    assert size(result) <= limit
    return result


def _pdf_original_plan(conn, ctx, version, run, args):
    """Merge actual unit ranges into one bounded page response.

    Only delivered ranges are registered, preserving original offsets and
    physical representations. Continuations recover the exact selection and
    cursor from the server receipt, including legacy per-unit continuations.
    """
    page = args.page_no; uid = args.unit_id; start = 0; rep = args.representation
    cursor = args.cursor; first = args.start_unit_id; last = args.end_unit_id; page_size = args.page_size
    window_end = None; provenance = {}; source = None; fragment_spans = []
    if args.source_ref or args.continuation:
        source = evidence.lookup(conn, ctx, args.continuation or args.source_ref)
        if not source:
            raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
        page, uid = source['page_no'], source['unit_id']
        rep = source['representation'] if source['representation'] in ('full_text', 'table_text') else 'full_text'
        provenance = {k: source.get(k) for k in ('generation_id', 'occurrence_id', 'atom_id', 'row_no', 'cell_index', 'record_document_id')}
        if args.page_no is not None and args.page_no != page or args.unit_id and args.unit_id != uid:
            raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
        if args.continuation:
            if source.get('slim_read'):
                saved = source['slim_read']
                uid, start, rep = saved['unit_id'], saved['start'], saved['representation']
                first, last, cursor = saved['first'], saved['last'], saved['cursor']
                page_size = saved['page_size']
                window_end = saved['window_end']
                fragment_spans = saved.get('physical_spans', [])
            else:
                location = source.get('next_location')
                if not location:
                    raise HTTPException(422, 'PATIENT_RECORD_CONTINUATION_INVALID')
                page, uid, rep, start, page_mode = location
                if page_mode:
                    first, uid = uid, None
                window_end = source.get('window_end')
        elif source.get('physical_spans'):
            # Fragment IDs are receipt identities, never stored unit IDs.
            fragment_spans = source['physical_spans']
            first, last = fragment_spans[0]['unit_id'], fragment_spans[-1]['unit_id']
            uid, start = None, fragment_spans[0]['start']
    if not page:
        raise HTTPException(422, 'PATIENT_RECORD_LOCATION_REQUIRED')
    # Keep stored physical unit identities/offsets; a UI reading projection may
    # merge blocks into a table and change its text without changing its ID.
    try:
        content = old.access.page_content(conn, version, run, page, view='all')
    except HTTPException as exc:
        if exc.status_code == 404 and exc.detail == 'PAGE_NOT_FOUND':
            raise HTTPException(422, 'PATIENT_RECORD_PAGE_ARGUMENT_INVALID') from exc
        raise
    if content['page']['status'] not in old.processing.SUCCESS:
        raise HTTPException(409, 'PATIENT_RECORD_PAGE_UNAVAILABLE')
    units = content['units']
    page_bounds = native_page_bounds(units)
    ids = [u['unit_id'] for u in units]
    directory = ctx.get('directory') or {}
    owners = {u: d['document_id'] for d in directory.get('items', []) for u in d['unit_ids']} \
        if directory.get('document_structure', {}).get('status') == 'complete' else {}
    positions = {u: i for i, u in enumerate(ids)}
    if uid or first or last:
        if any(value not in ids for value in (uid, first, last) if value):
            raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
        a = ids.index(uid or first) if uid or first else 0
        b = ids.index(uid or last) if uid or last else len(ids) - 1
        if a > b:
            raise HTTPException(422, 'PATIENT_RECORD_UNIT_RANGE_INVALID')
        if uid and not args.match_context and not start and window_end is None:
            # A single-line locator extends forward only to finish its wrapped
            # sentence, within the same 2400-character item limit as page reads.
            candidates = [TextWindow(page, u, search.physical_text(u, rep), rep, 0,
                len(search.physical_text(u, rep)), owners.get(u['unit_id']), positions[u['unit_id']], page_bounds=page_bounds)
                for u in units[a:]]
            b = group_native_lines(candidates, max_chars=2400)[0][-1].position
        units = units[a:b + 1]
    plans = []
    for index, unit in enumerate(units):
        representation = rep if uid or index == 0 else 'full_text'
        if representation == 'table_text' and unit.get('unit_type') != 'table':
            raise HTTPException(422, 'PATIENT_RECORD_REPRESENTATION_INVALID')
        text = search.physical_text(unit, representation)
        if unit.get('unit_type') == 'table' and not text:
            representation = 'table_text'; text = search.physical_text(unit, representation)
        lo = start if index == 0 else 0
        hi = min(len(text), window_end) if window_end is not None else len(text)
        if fragment_spans:
            span = next(s for s in fragment_spans if s['unit_id'] == unit['unit_id'])
            lo, hi = max(lo, span['start']), min(hi, span['end'])
        if args.match_context and source and not args.continuation:
            if source.get('match_start') is None or source.get('match_end') is None:
                raise HTTPException(422, 'PATIENT_RECORD_MATCH_REQUIRED')
            lo, hi = evidence.match_window(text, source['match_start'], source['match_end'])
            window_end = hi
        # Small units stay whole. Long units use lossless contiguous text ranges.
        while lo < hi:
            end = min(hi, lo + 2400)
            placeholder = lambda stop: compact_source('0' * 36, unit['unit_id'], representation, lo, stop, len(text), flags)
            flags = {**({'recognition': 'ocr'} if old.unit_recognition(unit, content['page'], representation, physical=True) == 'ocr' else {}),
                     **({'scan_origin': True} if old.unit_scan_origin(unit, content['page'], representation, physical=True) else {})}
            item = dict(text=text[lo:end],
                        **({'usage_restrictions': unit['usage_restrictions']} if unit.get('usage_restrictions') else {}),
                        **({'structure_defect': unit['structure_defect']} if unit.get('structure_defect') is not None else {}),
                        source=placeholder(end))
            # Count JSON escaping too (e.g. control characters cost six chars).
            limit = BUDGETS[args.tool] - ENVELOPE_RESERVE - 1000
            if size(item) > limit:
                left, right = lo + 1, end
                while left <= right:
                    middle = (left + right) // 2
                    item['text'] = text[lo:middle]
                    item['source'] = placeholder(middle)
                    if size(item) <= limit:
                        left = middle + 1
                    else:
                        right = middle - 1
                if right <= lo:
                    raise ValueError('PATIENT_RECORD_ORIGINAL_METADATA_TOO_LARGE')
                end = right; item['text'] = text[lo:end]
                item['source'] = placeholder(end)
            plans.append((item, unit, text, lo, end, representation, flags)); lo = end
    # Group before pagination: one wrapped sentence is one item and receipt.
    # Keep single-unit plans byte-for-byte, including their existing size splits.
    windows = [TextWindow(page, unit, text, representation, lo, end,
        owners.get(unit['unit_id']), positions[unit['unit_id']], page_bounds=page_bounds)
        for _, unit, text, lo, end, representation, _ in plans]
    original_plans = {id(w): p for w, p in zip(windows, plans)}
    groups = [[w] for w in windows] if args.match_context else group_native_lines(windows, max_chars=2400)
    plans = []
    def plan_group(group):
        if len(group) == 1:
            plans.append((*original_plans[id(group[0])], group[-1]))
            return
        unit, text, representation, lo, end, physical = joined_fragment(group)
        flags = {**original_plans[id(group[0])][-1], **physical}
        item = dict(text=text,
            **({'usage_restrictions':unit['usage_restrictions']} if unit.get('usage_restrictions') else {}),
            **({'structure_defect':unit['structure_defect']} if unit.get('structure_defect') is not None else {}),
            source=compact_source('0'*36, unit['unit_id'], representation, lo, end, len(text), flags))
        if size(item) > BUDGETS[args.tool] - ENVELOPE_RESERVE - 1000:
            # Many tiny lines can exhaust metadata before text. Split at a
            # physical boundary, never truncate spans or raise the size limit.
            middle = len(group)//2
            plan_group(group[:middle]); plan_group(group[middle:])
            return
        plans.append((item, unit, text, lo, end, representation, flags, group[-1]))
    for group in groups:
        plan_group(group)
    if args.continuation and source.get('slim_read') and source.get('next_location'):
        location = source['next_location'][:4]
        def physical_end(window):
            return [page, window.unit['unit_id'], window.representation, window.end]
        if not (0 < cursor <= len(plans) and physical_end(plans[cursor-1][-1]) == location):
            # Persisted pre-grouping slim cursors count line items. Resolve
            # their physical boundary instead of treating that count as groups.
            boundary = next((i for i,w in enumerate(windows) if physical_end(w) == location), None)
            if boundary is None:
                raise HTTPException(422, 'PATIENT_RECORD_CONTINUATION_INVALID')
            windows = windows[boundary+1:]
            plans = []
            for group in group_native_lines(windows, max_chars=2400):
                plan_group(group)
            cursor = 0
            if windows:
                start = windows[0].start
                if uid:
                    uid = windows[0].unit['unit_id']
                else:
                    first = windows[0].unit['unit_id']
    meta = dict(status='complete' if plans else 'empty_page', page_no=page, quality=content['page']['quality_grade'],
                citation_eligible=True, **({'page_handwriting_signal': True} if old.page_handwriting_signal(content['page']) else {}),
                notice='每个 source_ref 仅证明对应 unit 的已交付区间；请核对原页，扫描/手写可能漏字，表格结构有风险时不可猜测错位含义。')
    saved = dict(unit_id=uid, start=start, representation=rep, first=first, last=last,
                 window_end=window_end, page_size=page_size,
                 **({'physical_spans':fragment_spans} if fragment_spans else {}))
    return meta, plans, cursor, saved, provenance


def _mint_pdf_original(conn, ctx, call_id, plan, meta, provenance, continuation):
    item, unit, text, lo, end, representation, flags, tail = plan
    receipt = evidence.register(conn, ctx, call_id, unit_id=unit['unit_id'], page_no=meta['page_no'],
        representation=representation, start=lo, end=end, text=text,
        quality=unit.get('quality') or meta['quality'], citation_eligible=True,
        **provenance, **flags,
        **({'page_handwriting_signal':True} if meta.get('page_handwriting_signal') else {}),
        **continuation)
    item['source']['source_ref'] = receipt['source_ref']
    if ctx.get('_full_source_transport'):
        item['source'] = receipt


def read_original(conn, ctx, version, run, args, call_id):
    unit_ids = getattr(args, 'unit_ids', [])
    if unit_ids and (args.unit_id or args.source_ref or args.continuation or args.record_document_id
            or args.start_unit_id or args.end_unit_id or args.cursor or args.match_context):
        raise HTTPException(422, 'PATIENT_RECORD_UNIT_IDS_EXCLUSIVE')
    if ctx.get('source_kind') == 'mda_medcase':
        return snapshot_read_original(conn, ctx, version, run, args, call_id)
    receipt = evidence.lookup(conn, ctx, args.continuation) if args.continuation else None
    batch = (receipt or {}).get('batch_read')
    if args.record_document_id and not args.continuation:
        if args.unit_id or args.page_no is not None or args.source_ref or args.start_unit_id or args.end_unit_id:
            raise HTTPException(422, 'PATIENT_RECORD_DOCUMENT_ID_EXCLUSIVE')
        directory = ctx.get('directory') or {}
        if directory.get('document_structure', {}).get('status') != 'complete':
            raise HTTPException(409, 'PATIENT_RECORD_STRUCTURE_NOT_READY')
        document = next((d for d in directory.get('items', []) if d['document_id'] == args.record_document_id), None)
        if not document:
            raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
        # Resolve this frozen directory's IDs to physical page ranges. Never
        # infer a page from the ID spelling or read beyond the document ends.
        wanted = set(document['unit_ids'])
        locations = []
        found = set()
        for page in range(document['start_page'], document['end_page'] + 1):
            content = old.access.page_content(conn, version, run, page, view='all')
            group = None
            for unit in content['units']:
                uid = unit['unit_id']
                if uid not in wanted:
                    group = None
                    continue
                found.add(uid)
                if group is None:
                    group = [page, None, uid, uid]
                    locations.append(group)
                else:
                    group[-1] = uid
        if found != wanted or not locations:
            raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
        batch = dict(locations=locations, cursor=args.cursor, page_size=args.page_size, representation=args.representation)
        args = args.model_copy(update={'record_document_id': None})
    if unit_ids or batch:
        return _pdf_original_batch(conn, ctx, version, run, args, call_id, batch)
    meta, plans, cursor, saved, provenance = _pdf_original_plan(conn, ctx, version, run, args)
    result = paginate(args.tool, [p[0] for p in plans], meta, cursor, saved['page_size'])
    if any(item.get('kind') for item in result['items']):
        raise ValueError('PATIENT_RECORD_ORIGINAL_METADATA_TOO_LARGE')
    selected = plans[cursor:cursor + len(result['items'])]
    saved['cursor'] = result['next_cursor']
    for plan in selected:
        tail = plan[-1]
        continuation = ({'slim_read':saved,
            'next_location':[meta['page_no'], tail.unit['unit_id'], tail.representation, tail.end, saved['unit_id'] is None]}
            if result['has_more'] and plan is selected[-1] else {})
        _mint_pdf_original(conn, ctx, call_id, plan, meta, provenance, continuation)
    result['continuation'] = result['items'][-1]['source']['source_ref'] if result['has_more'] else None
    return result


def _pdf_original_batch(conn, ctx, version, run, args, call_id, saved):
    # Build the same single-unit plans, then paginate once. Mint only what fits.
    # The continuation is host state on the last delivered receipt, never a
    # client-controlled list or a widened version binding.
    if saved:
        if args.unit_id or args.page_no is not None or args.source_ref or args.record_document_id:
            raise HTTPException(422, 'PATIENT_RECORD_UNIT_IDS_EXCLUSIVE')
        locations, cursor, page_size, representation = (saved[k] for k in ('locations','cursor','page_size','representation'))
    else:
        locations = []
        for uid in dict.fromkeys(args.unit_ids):
            page = args.page_no
            if page is None:
                content = old.access.unit_content(conn, version, run, uid)
                if not content['units']:
                    raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
                page = content['units'][0]['page_no']
            locations.append([page, uid])
        cursor, page_size, representation = 0, args.page_size, args.representation
    plans = []
    for location in locations:
        page, uid = location[:2]
        first, last = location[2:] if len(location) == 4 else (None, None)
        single = args.model_copy(update=dict(page_no=page, unit_id=uid, unit_ids=[], continuation=None,
            cursor=0, representation=representation, start_unit_id=first, end_unit_id=last))
        meta, unit_plans, _, _, provenance = _pdf_original_plan(conn, ctx, version, run, single)
        for plan in unit_plans:
            plan[0]['source'].update(page_no=page, quality=meta['quality'],
                **({'page_handwriting_signal':True} if meta.get('page_handwriting_signal') else {}))
            plans.append((plan, meta, provenance))
    meta = dict(status='complete' if plans else 'empty_page', citation_eligible=True,
        notice='同版批量原文；每个source_ref仅证明该单元的已交付区间；has_more时用continuation续读。')
    result = paginate(args.tool, [p[0][0] for p in plans], meta, cursor, page_size)
    if any(item.get('kind') for item in result['items']):
        raise ValueError('PATIENT_RECORD_ORIGINAL_METADATA_TOO_LARGE')
    selected = plans[cursor:cursor + len(result['items'])]
    state = dict(locations=locations, cursor=result['next_cursor'], page_size=page_size, representation=representation)
    for entry in selected:
        plan, unit_meta, provenance = entry
        continuation = {'batch_read':state} if result['has_more'] and entry is selected[-1] else {}
        _mint_pdf_original(conn, ctx, call_id, plan, unit_meta, provenance, continuation)
    result['continuation'] = result['items'][-1]['source']['source_ref'] if result['has_more'] else None
    return result


EXECUTORS = dict(patient_record_overview=overview, patient_record_list_records=records,
                 patient_record_search=search_records, patient_record_read_original=read_original)
