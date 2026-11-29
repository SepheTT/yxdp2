"""Bound-document section reading in the ordinary Python tool loop.

Cursors are private to one run. Every call reauthorizes the frozen run scope
and active projection, and only served characters mint receipts/tokens.
"""
import json
import uuid
from copy import deepcopy
from dataclasses import asdict

from app.core.database import fetch_all, fetch_one
from app.services.document_retrieval_gateway import (
    AuthorizationContext, RequestedScope, resolve_retrieval_scope, open_canonical_children,
)
from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult, ToolSpec, Realm
from app.services.tool_runtime.kb_delivery import figure_text_notice
from app.services.tool_runtime.search_skill_kb_tool import (
    _resolve_bound_doc_ids, redact_search_skill_kb_trace_payload, remember_returned)


def redact_result(payload):
    if payload.get('source_kind') == 'record':
        from app.services.tool_runtime.patient_record_tool_catalog import redact_result as redact_record
        return redact_record(payload)
    return redact_search_skill_kb_trace_payload(payload)

NAME = 'read_skill_kb_section'
MAX_CHARS = 12000
# Ingested units are layout-sized (a line, a heading, one table row). A read that
# opens the container of a hit (its table, section or paragraph group) is bounded
# by characters; this only stops a pathological run of empty units.
CONTAINER_MAX_UNITS = 200
SPEC = ToolSpec(NAME, Realm.HOST_DB, 'read', False, True, required_context=('user_id', 'is_admin'))
SCHEMA = {'type': 'function', 'function': {'name': NAME,
    'description': ('读取绑定资料的原文。用检索返回的source_chunk_id定位：命中表格的某一行时交付整张表（表题与全部行），命中图中文字时交付该图全部文字；'
                    '命中正文时交付所在小节（一次读得完时）或所在段落组。需要整表或整段时直接读取，不要换词重复检索同一内容。'
                    '也可指定document_name与section_path读整节，或与page_no从该页读起；document_name须与绑定资料标题完全一致。'
                    '按原文顺序交付，continuation非空时续读；只有本次交付内容可引用，不能声称已读完整文档。'),
    'parameters': {'type': 'object', 'properties': {
        'source_chunk_id': {'type': 'string'}, 'document_name': {'type': 'string'},
        'page_no': {'type': 'integer', 'minimum': 1}, 'section_path': {'type': 'array', 'items': {'type': 'string'}},
        'supplemental': {'type':'boolean','description':'分段整理时显式补读边界/引用原文，仅作上下文，不扩展主提取范围。'},
        'continuation': {'type': 'string'}, 'max_chars': {'type': 'integer', 'minimum': 1, 'maximum': MAX_CHARS},
    }, 'additionalProperties': False}}}


def _list(value):
    return json.loads(value) if isinstance(value, str) else (value or [])


def container_read(units, paths, start):
    """What the hit at units[start] opens -> (scope, section_path, units): its whole
    table or figure; else its section when one read holds it; else its paragraph
    group; else the rest of its page."""
    ref = _ref(units[start])
    for key, scope in (('table_id', 'table'), ('figure_id', 'figure')):
        if ref.get(key):
            # Caption, header and every row (or every figure node), in original order.
            return scope, [], [u for u in units if _ref(u).get(key) == ref[key]]
    section = paths[start]
    if section:
        members = [u for u, path in zip(units, paths) if path[:len(section)] == section]
        if sum(u.get('chars') or 0 for u in members) <= MAX_CHARS:
            return 'section', section, members
    parent = units[start].get('semantic_parent_id')
    if parent:
        return 'paragraph_group', [], [u for u in units if u.get('semantic_parent_id') == parent]
    page = units[start]['page_no']
    return 'page', [], [u for u in units[start:] if u['page_no'] == page]


def _ref(unit):
    value = (unit or {}).get('source_ref_json')
    return (json.loads(value) if isinstance(value, str) else value) or {}


def ordered_children(conn, exact):
    # Blocks and tables have independent order_index sequences; figure text takes
    # its figure's block. Projection
    # page_order_index locates both within the original page; windows then
    # retain their deterministic order. Never sort by hash/id.
    return fetch_all(conn, '''SELECT c.kb_chunk_id,c.page_no,c.section_path_json,c.source_unit_id,c.semantic_parent_id,
          length(COALESCE(c.evidence_text,c.chunk_text,'')) AS chars,
          c.source_ref_json,COALESCE(b.order_index,t.order_index,fb.order_index) AS ir_order,c.page_order_index,c.window_index
        FROM kb_chunks c
        LEFT JOIN document_blocks b ON b.parse_run_id=c.parse_run_id
          AND b.block_id=(c.source_ref_json::jsonb->>'block_id')
        LEFT JOIN document_tables t ON t.parse_run_id=c.parse_run_id
          AND t.table_id=(c.source_ref_json::jsonb->>'table_id')
        LEFT JOIN document_figures f ON f.parse_run_id=c.parse_run_id
          AND f.figure_id=(c.source_ref_json::jsonb->>'figure_id')
        LEFT JOIN document_blocks fb ON fb.parse_run_id=c.parse_run_id AND fb.block_id=f.source_block_id
        WHERE c.doc_id=%s AND c.parse_run_id=%s AND c.projection_id=%s
        ORDER BY c.page_no,COALESCE(c.page_order_index,b.order_index,t.order_index,fb.order_index),
          ir_order,c.window_index,c.chunk_order''',
        (exact.doc_id, exact.active_parse_run_id, exact.active_projection_id))


def build_read_skill_kb_section_tool(conn, *, receipt_minter, record_reader=None, bound_document_id=None,
                                   max_units=8, ordinary_text=False, confirmed_reference_scope=None):
    # Host-owned frozen ranges, never an additional model tool argument.
    confirmed_reference_scope = deepcopy(confirmed_reference_scope)
    cursors = {}
    supplemental_admitted = set()
    schema = deepcopy(SCHEMA)
    if ordinary_text:
        from app.services.tool_runtime.general_skill_payload import CITATION_NOTICE
        schema['function']['description'] += ' ' + CITATION_NOTICE
    if record_reader is not None:
        schema['function']['description'] += (' 本版本也读取运行绑定病历：source_kind=record；'
            'operation=directory按level documents/sections/pages/units导航，cursor/page_size翻页；'
            'record_document_id选文书，page_no为物理页，unit_id选单元。目录不能引用；'
            '病历来源只作对象事实，不能作指南依据。continuation续读时只保留source_kind与max_chars。')
        schema['function']['parameters']['properties'].update({
            'source_kind': {'type':'string', 'enum':['record','reference']},
            'operation': {'type':'string', 'enum':['read','directory']},
            'level': {'type':'string', 'enum':['documents','sections','pages','units']},
            'document_id': {'type':'string'}, 'record_document_id': {'type':'string'},
            'unit_id': {'type':'string'}, 'cursor': {'type':'integer','minimum':0},
            'page_size': {'type':'integer','minimum':1,'maximum':200},
            'representation': {'type':'string','enum':['full_text','table_text']},
        })

    def execute(args, run_ctx, dispatch):
        if record_reader is not None and args.get('source_kind') == 'record':
            # Identity failures propagate to the encounter loop as fatal errors.
            payload = (record_reader.directory(args) if args.get('operation') == 'directory'
                       else record_reader.read(args))
            return ToolDispatchResult(payload)
        try:
            from app.services.document_section_organize import bound_item, check_identity
            section_item=bound_item(conn,run_ctx.run_id)
            if section_item:
                from app.services.document_version_scope_service import CanonicalDocumentScope
                check_identity(conn, section_item, CanonicalDocumentScope(**section_item['identity']['exact']))
            if section_item and not args.get('continuation') and not args.get('source_chunk_id'):
                metadata=fetch_one(conn,'SELECT doc_title FROM kb_documents WHERE doc_id=%s',(section_item['identity']['exact']['doc_id'],))
                args={**args,'document_name':metadata['doc_title']}
            from app.services.skill_reference_scope_service import candidate, resolve_run_doc_ids
            from app.services.workspace_material_binding import read_child_claim, saved_row
            saved = saved_row(conn, run_ctx.run_id) if section_item else None
            claim = read_child_claim(conn, saved, user_id=run_ctx.user_id) if saved else None
            if claim:
                # The persisted child claim has already rechecked the enclosing
                # author's file and the exact section object. The range reader
                # below still intersects every request with its frozen windows.
                docs = [section_item['identity']['exact']['doc_id']]
                auth = AuthorizationContext(kind='user_chat', actor_user_id=run_ctx.user_id)
            elif candidate(dispatch.version_meta) is not None:
                docs = resolve_run_doc_ids(conn, run_id=run_ctx.run_id, skill_id=dispatch.version_meta['skill_id'],
                    user_id=run_ctx.user_id, is_admin=run_ctx.is_admin, kb_scope=run_ctx.kb_scope, version=dispatch.version_meta)
            else:
                docs = _resolve_bound_doc_ids(conn, skill_id=dispatch.version_meta['skill_id'],
                    user_id=run_ctx.user_id, is_admin=run_ctx.is_admin, kb_scope=run_ctx.kb_scope)
            if not claim:
                auth = AuthorizationContext(kind='skill_run', actor_user_id=run_ctx.user_id, persisted_run_id=run_ctx.run_id)
            scope = resolve_retrieval_scope(conn, auth, RequestedScope(requested_doc_ids=tuple(docs)))
            if record_reader is not None and args.get('operation') == 'directory':
                level = args.get('level', 'documents')
                items = []
                matches = [e for e in scope.canonical_scopes if not args.get('document_id') or e.doc_id == args['document_id']]
                if args.get('document_id') and len(matches) != 1:
                    raise ValueError('section_document_ambiguous_or_unavailable')
                if level != 'documents' and len(matches) != 1:
                    raise ValueError('section_directory_document_required')
                for exact in matches:
                    metadata = fetch_one(conn, 'SELECT doc_title FROM kb_documents WHERE doc_id=%s', (exact.doc_id,))
                    if level == 'documents':
                        items.append(dict(document_id=exact.doc_id, document_name=metadata['doc_title'], source_role='reference'))
                        continue
                    units = ordered_children(conn, exact)
                    if level == 'sections':
                        paths = list(dict.fromkeys(tuple(_list(u['section_path_json'])) for u in units if _list(u['section_path_json'])))
                        items.extend(dict(section_path=list(p)) for p in paths)
                    elif level == 'pages':
                        items.extend(dict(page_no=p) for p in dict.fromkeys(u['page_no'] for u in units))
                    elif level == 'units' and args.get('page_no'):
                        items.extend(dict(page_no=u['page_no'], source_chunk_id=u['kb_chunk_id'], unit_id=u['source_unit_id'])
                            for u in units if u['page_no'] == args['page_no'])
                    else:
                        raise ValueError('section_directory_level_invalid')
                cursor, limit = int(args.get('cursor', 0)), int(args.get('page_size', 50))
                if cursor < 0 or cursor > len(items) or not 1 <= limit <= 200:
                    raise ValueError('section_directory_cursor_invalid')
                selected = items[cursor:cursor+limit]
                next_cursor = cursor+len(selected) if cursor+len(selected) < len(items) else None
                return ToolDispatchResult(dict(ok=True, source_kind='reference', source_role='reference', items=selected,
                    total=len(items), next_cursor=next_cursor, complete=next_cursor is None, citation_eligible=False))
            token = args.get('continuation')
            state = cursors.get(token) if token else None
            if token and state is None:
                raise ValueError('section_cursor_unknown')
            if confirmed_reference_scope is not None:
                from app.services.authoring_reference_scope import validate_current
                identity = confirmed_reference_scope['identity']['exact']
                exact = next((e for e in scope.canonical_scopes if asdict(e) == identity
                    and (not bound_document_id or e.doc_id == bound_document_id)), None)
                if exact is None or section_item:
                    raise ValueError('reference_scope_reconfirmation_required')
                confirmed_units = validate_current(conn, exact, confirmed_reference_scope, ordered_children(conn, exact))
            if state:
                exact = next((e for e in scope.canonical_scopes if asdict(e) == state['exact']), None)
                if exact is None:
                    raise ValueError('section_scope_changed')
                ids, index, offset = state['ids'], state['index'], state['offset']
                units = state['units']
                start_page = state['start_page']
                section = state['section']
                read_scope = state.get('read_scope')
            elif confirmed_reference_scope is not None:
                units = confirmed_units
                ids = [r['chunk_id'] for r in confirmed_reference_scope['ranges']]
                index, offset, start_page = 0, 0, units[0]['page_no']
                section, read_scope = [], 'confirmed_reference_scope'
            else:
                anchor = None
                if args.get('source_chunk_id'):
                    # Source slices may have NULL doc_id. file_id is resolved to
                    # its bound library owner; it never itself becomes a KB id.
                    anchor = fetch_one(conn, '''SELECT r.chunk_id,r.source_unit_id,r.source_ref_json,r.page_no,
                        COALESCE(r.doc_id,d.doc_id) AS doc_id
                        FROM retrieval_chunks r LEFT JOIN kb_documents d ON d.source_file_id=r.file_id
                        WHERE r.chunk_id=%s AND COALESCE(r.doc_id,d.doc_id)=ANY(%s)''', (args['source_chunk_id'], docs))
                    if not anchor:
                        raise ValueError('section_anchor_not_bound')
                matches = []
                for e in scope.canonical_scopes:
                    metadata = fetch_one(conn, 'SELECT doc_title FROM kb_documents WHERE doc_id=%s', (e.doc_id,))
                    if bound_document_id and e.doc_id != bound_document_id:
                        continue
                    if (anchor and e.doc_id == anchor['doc_id']) or (not anchor and metadata and
                            ((record_reader is not None and e.doc_id == args.get('document_id')) or metadata['doc_title'] == args.get('document_name'))):
                        matches.append(e)
                if len(matches) != 1:
                    raise ValueError('section_document_ambiguous_or_unavailable')
                exact = matches[0]
                units = ordered_children(conn, exact)
                if not units:
                    raise ValueError('section_order_unavailable')
                # Canonical table rows may have no section_path. Section
                # membership follows their position between annotated blocks,
                # so filtering on the table's empty path would omit originals.
                previous_path = []
                paths = []
                for unit in units:
                    previous_path = _list(unit['section_path_json']) or previous_path
                    paths.append(previous_path)
                section = args.get('section_path') or []
                start = None
                if anchor:
                    ref = anchor.get('source_ref_json') or {}
                    ref = json.loads(ref) if isinstance(ref, str) else ref
                    unit_matches = []
                    for i, u in enumerate(units):
                        uref = json.loads(u['source_ref_json']) if isinstance(u['source_ref_json'], str) else u['source_ref_json']
                        if (u['kb_chunk_id'] == anchor['chunk_id'] or (anchor.get('source_unit_id') and anchor['source_unit_id'] == u['source_unit_id'])
                                or any(ref.get(k) and ref[k] == uref.get(k) for k in ('block_id', 'table_id'))):
                            start = i
                            unit_matches.append(i)
                            section = section or paths[i]
                            if max_units != 1 or args.get('section_path'):
                                break
                    if max_units == 1 and not args.get('section_path'):
                        direct = next((i for i,u in enumerate(units) if u['kb_chunk_id'] == anchor['chunk_id']), None)
                        if direct is not None:
                            start = direct
                        elif len(unit_matches) == 1:
                            start = unit_matches[0]
                        elif unit_matches:
                            raise ValueError('section_anchor_ambiguous')
                    if start is None:
                        raise ValueError('section_anchor_stale')
                else:
                    start = next((i for i,u in enumerate(units) if
                        (not args.get('page_no') or u['page_no'] >= args['page_no'])
                        and (not section or paths[i][:len(section)] == section)), None)
                if start is None:
                    raise ValueError('section_not_found')
                anchor_unit=units[start] if anchor else None
                # A packet host asks for this matched unit, not a chapter read.
                # Do not spend its sole slot on an earlier heading. Explicit
                # section requests and the ordinary reader keep the old scope.
                if anchor and max_units == 1 and not args.get('section_path'):
                    section = []
                read_scope = None
                if anchor and not args.get('section_path') and max_units != 1:
                    read_scope, section, selected = container_read(units, paths, start)
                else:
                    # A named section starts at its first unit, including content
                    # before the searched child. Page-only navigation reads onward.
                    if section:
                        start = next((i for i,path in enumerate(paths) if path[:len(section)] == section), None)
                        if start is None:
                            raise ValueError('section_not_found')
                    selected = []
                    for i in range(start, len(units)):
                        if section and paths[i][:len(section)] != section:
                            break
                        selected.append(units[i])
                if any(u['ir_order'] is None for u in selected):
                    raise ValueError('section_order_unavailable')
                chosen = [u['kb_chunk_id'] for u in selected]
                ids, index, offset = chosen, 0, 0
                units = selected
                start_page = selected[0]['page_no']
            ranges=confirmed_reference_scope['ranges'] if confirmed_reference_scope is not None else None
            if section_item:
                if asdict(exact)!=section_item['identity']['exact']:
                    raise ValueError('document_section_scope_mismatch')
                check_identity(conn,section_item,exact)
                if state:
                    ranges=state['ranges']
                else:
                    primary=section_item['primary']
                    supplemental=section_item['supplemental']
                    requested=anchor_unit['kb_chunk_id'] if args.get('source_chunk_id') and anchor_unit else None
                    primary_ids={p['chunk_id'] for p in primary}
                    supplemental_ids={p['chunk_id'] for p in supplemental}
                    if requested and requested not in primary_ids|supplemental_ids:
                        if claim:
                            raise ValueError('document_section_scope_mismatch')
                        policy=section_item['supplement_policy']
                        if requested not in supplemental_admitted and len(supplemental_admitted)>=policy['max_chunks']:
                            raise ValueError('document_section_supplement_budget_exhausted')
                        extra=open_canonical_children(conn,resolved_scope=scope,exact_scope=exact,chunk_ids=[requested])
                        if len(extra)!=1: raise ValueError('document_section_supplement_unavailable')
                        ranges=[dict(chunk_id=requested,unit_id=anchor_unit['source_unit_id'],start=0,
                            end=min(len(extra[0]['text']),policy['max_chars_per_chunk']),page_no=anchor_unit['page_no'])]
                        supplemental_admitted.add(requested)
                    elif requested in supplemental_ids and (requested not in primary_ids or args.get('supplemental')):
                        ranges=deepcopy([p for p in supplemental if p['chunk_id']==requested])
                    elif requested in primary_ids and args.get('supplemental'):
                        ranges=deepcopy([p for p in primary if p['chunk_id']==requested])
                    elif args.get('supplemental') and not requested:
                        if not supplemental: raise ValueError('document_section_no_boundary_context')
                        ranges=deepcopy(supplemental)
                    else: ranges=deepcopy(section_item.get('repair_ranges') or primary)
                    if args.get('supplemental'):
                        policy=section_item['supplement_policy']
                        admitted={p['chunk_id'] for p in ranges}
                        if len(supplemental_admitted|admitted)>policy['max_chunks']:
                            raise ValueError('document_section_supplement_budget_exhausted')
                        for p in ranges: p['end']=min(p['end'],p['start']+policy['max_chars_per_chunk'])
                        supplemental_admitted.update(admitted)
                    ids=[p['chunk_id'] for p in ranges]
                    index=0;offset=ranges[0]['start']
                    all_units=ordered_children(conn,exact)
                    by_id={u['kb_chunk_id']:u for u in all_units}
                    units=[by_id[c] for c in ids]
                    start_page=units[0]['page_no']
            remaining = max(1, min(int(args.get('max_chars', MAX_CHARS)), MAX_CHARS))
            prefetch = bool(section_item and getattr(dispatch, 'document_section_prefetch', False))
            if prefetch and ranges == (section_item.get('repair_ranges') or section_item['primary']) and not state:
                remaining = sum(p['end']-p['start'] for p in ranges)
            metadata = fetch_one(conn, 'SELECT doc_title FROM kb_documents WHERE doc_id=%s', (exact.doc_id,))
            results, pending_hits = [], []
            ordinary_paging = bool(ordinary_text and max_units == 8 and not section_item and not read_scope
                and (state.get('ordinary_paging') if state else not args.get('source_chunk_id')))
            unit_cap = len(ids) if prefetch else CONTAINER_MAX_UNITS if read_scope or ordinary_paging else max_units
            visited_units = 0
            while (index < len(ids) and remaining > 0 and len(results) < unit_cap
                    and (not ordinary_paging or visited_units < CONTAINER_MAX_UNITS)):
                visited_units += 1
                hits = open_canonical_children(conn, resolved_scope=scope, exact_scope=exact, chunk_ids=[ids[index]])
                if len(hits) != 1:
                    raise ValueError('section_child_unavailable')
                hit = hits[0]
                text = hit['text']
                if confirmed_reference_scope is not None:
                    from app.services.authoring_reference_scope import text_hash
                    span = ranges[index]
                    if len(text) != span['end'] or text_hash(text) != span['text_hash']:
                        raise ValueError('reference_scope_reconfirmation_required')
                bound_end=ranges[index]['end'] if ranges else len(text)
                served = text[offset:min(offset+remaining,bound_end)]
                end = offset + len(served)
                if served:
                    item = dict(doc_title=metadata['doc_title'], page_no=hit['page_no'], content=served,
                        source_chunk_id=hit['chunk_id'], section_path=_list(hit.get('section_path_json')),
                        delivered_start=offset, delivered_end=end, **figure_text_notice(hit))
                    if ordinary_paging:
                        from app.services.tool_runtime.general_skill_payload import project_section_result, MODEL_RESULT_MAX_CHARS
                        # Reserve identifiers without minting them. These are longer
                        # than this runtime's real refs/tokens; originals and exact
                        # windows are fixed before any receipt is signed.
                        def fits(length):
                            candidate = {**item, 'content': served[:length], 'delivered_end': offset + length}
                            provisional = [{**r, 'source_ref': 'src' + '9'*10 + '-' + 'x'*32,
                                **({'evidence_token_id': 'evtk_' + 'x'*20} if dispatch.evidence_ledger is not None else {})}
                                for r in [*results, candidate]]
                            preview = dict(ok=True, results=provisional, total=len(provisional),
                                continuation='x'*32, complete=False,
                                delivered_chars=sum(len(r['content']) for r in provisional),
                                reading_progress=dict(document_id=exact.doc_id, document_name=metadata['doc_title'],
                                    start_page_no=start_page, last_delivered_page_no=hit['page_no'],
                                    next_page_no=hit['page_no'], next_offset=offset + length,
                                    complete=False, notice='x'*120, scope='section' if section else 'document_tail'))
                            projected = project_section_result(preview)
                            if len(json.dumps(projected, ensure_ascii=False)) + 512 > MODEL_RESULT_MAX_CHARS:
                                return False
                            request_fits = getattr(dispatch, 'ordinary_text_result_fits', None)
                            return request_fits is None or request_fits(projected)
                        if not fits(len(served)):
                            low, high = 0, len(served)
                            while low < high:
                                middle = (low + high + 1) // 2
                                if fits(middle):
                                    low = middle
                                else:
                                    high = middle - 1
                            if not low:
                                break
                            served, end = served[:low], offset + low
                            item.update(content=served, delivered_end=end)
                    results.append(item)
                    pending_hits.append({**hit, 'doc_title': metadata['doc_title'], 'text': served, 'chunk_text': served,
                                         'delivered_start':offset, 'delivered_end':end})
                    remaining -= len(served)
                if end >= bound_end:
                    index+=1
                    offset=ranges[index]['start'] if ranges and index<len(ids) else 0
                else:
                    offset = end
                    if ordinary_paging:
                        break  # This window hit a character/serialization/request cap.
            # Failed reads above cannot register a withheld partial result.
            for i, (item, hit) in enumerate(zip(results, pending_hits)):
                ref = receipt_minter(hit)
                if ref:
                    item['source_ref'] = ref
                ledger = dispatch.evidence_ledger
                if ledger is not None:
                    item['evidence_token_id'] = ledger.mint_search_result(tool_name=NAME, query='', result_index=i, result=item).token_id
            continuation = None
            if index < len(ids):
                continuation = uuid.uuid4().hex
                cursors[continuation] = dict(exact=asdict(exact), ids=ids, index=index, offset=offset, units=units, start_page=start_page, section=section,ranges=ranges,
                    read_scope=read_scope, ordinary_paging=ordinary_paging,
                    primary=state.get('primary') if state else not args.get('supplemental'))
            if token:
                cursors.pop(token, None)
            last_page = results[-1]['page_no'] if results else start_page
            next_page = units[index]['page_no'] if index < len(ids) else None
            complete = continuation is None
            notice = '已读完本次范围' if complete else (
                f'未读完：第{last_page}页之后（从第{next_page}页续读）' if next_page > last_page
                else f'未读完：第{next_page}页内仍有未交付原文')
            if ordinary_paging and not results and continuation:
                notice = '本次交付上限内未能交付原文；未读范围保留continuation，需继续读取或人工续查。'
            progress = dict(document_id=exact.doc_id, document_name=metadata['doc_title'],
                start_page_no=start_page, last_delivered_page_no=last_page,
                next_page_no=next_page, next_offset=offset, complete=complete, notice=notice)
            # Only this cursor chain's scope is complete, never infer whole-book
            # coverage from a later-page or named-section read.
            progress['scope'] = read_scope or ('section' if section else 'document_tail')
            if section_item:
                progress.update(scope='document_object',item_key=section_item['item_key'],
                    primary=bool(state.get('primary') if state else not args.get('supplemental'))
                    and (ranges==section_item['primary'] or ranges==section_item.get('repair_ranges')))
            dispatch.kb_read_progress[exact.doc_id + (':supplemental' if section_item and not progress['primary'] else '')] = progress
            remember_returned(dispatch, results)
            dispatch.kb_search_audit.append(dict(status='success' if results else 'empty', tool=NAME,
                results=[{'doc_title':r['doc_title'], 'page_no':r['page_no']} for r in results]))
            return ToolDispatchResult(dict(ok=True, results=results, total=len(results), continuation=continuation,
                complete=complete, reading_progress=progress, delivered_chars=sum(len(r['content']) for r in results)))
        except (ValueError, TypeError, KeyError) as exc:
            from app.services.document_section_organize import SectionIdentityError
            if isinstance(exc,SectionIdentityError): raise
            from app.services.document_retrieval_gateway import DocumentRetrievalGatewayError
            if 'section_item' in locals() and section_item and isinstance(exc,DocumentRetrievalGatewayError):
                raise SectionIdentityError(str(exc)) from exc
            if 'section_item' in locals() and section_item and str(exc) in ('section_scope_changed','document_section_scope_mismatch','section_document_ambiguous_or_unavailable'):
                raise SectionIdentityError(str(exc)) from exc
            if 'section_item' in locals() and section_item and (str(exc).startswith('document_section_supplement') or str(exc)=='document_section_no_boundary_context'):
                doc_id=section_item['identity']['exact']['doc_id']
                prior=dispatch.kb_read_progress.get(doc_id,{})
                dispatch.kb_read_progress[doc_id+':supplemental_gap']=dict(
                    document_id=doc_id,document_name=prior.get('document_name') or args.get('document_name') or doc_id,
                    start_page_no=None,last_delivered_page_no=None,next_page_no=None,next_offset=None,scope='document_object',
                    item_key=section_item['item_key'],primary=False,complete=False,reason='boundary_pending',
                    notice='边界补读未完成：'+str(exc)+'；本段须继续或人工对照。')
            payload=dict(ok=False,error=str(exc))
            if (str(exc)=='section_document_ambiguous_or_unavailable' and not locals().get('section_item')
                    and locals().get('scope') is not None):
                # Name the readable documents; otherwise a guessed name (often the checked object itself) is retried blindly.
                titles=[(fetch_one(conn,'SELECT doc_title FROM kb_documents WHERE doc_id=%s',(e.doc_id,)) or {}).get('doc_title')
                        for e in scope.canonical_scopes]
                payload.update(available_documents=[t for t in titles if t],
                    notice='document_name须为available_documents中的标题之一；检查对象本身不是绑定资料，其原文已随输入交付。')
            if 'section_item' in locals() and section_item:
                fixes=dict(section_cursor_unknown='continuation须复制工具实际返回的非空编号；主范围已全部给出，没有续读编号请直接提交整理行。',
                    section_anchor_not_bound='source_chunk_id须复制工具返回的source_chunk_id，不能填source_ref；补读相邻范围可仅传supplemental=true。')
                if str(exc) in fixes: payload['notice']=fixes[str(exc)]
            return ToolDispatchResult(payload)

    return ToolBuilder(schema=schema, build_executor=lambda run_ctx, dispatch: lambda args: execute(args,run_ctx,dispatch),
        redact_result=redact_result,
        display_projection=lambda *_: dict(display_title='读取资料章节', display_summary='按原文顺序读取绑定资料，必要时续读'))
