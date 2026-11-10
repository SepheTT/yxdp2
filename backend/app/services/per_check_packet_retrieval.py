"""One host-owned reference preparation; no medical inference or model search."""
from copy import deepcopy
from dataclasses import asdict
import time
from types import SimpleNamespace
import unicodedata

from app.core.database import fetch_all
from app.services.per_check_packet_contract import digest
from app.services.per_check_packet_input import staged_registry
from app.services.document_version_scope_service import resolve_document_version_scope
from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope, resolve_retrieval_scope

TOP_K = 3
MAX_READS = 3
MAX_QUERY_CHARS = 16000


def freeze_references(conn, doc_ids):
    """Binding/ACL ids come from the launch owner; freeze current exact versions."""
    ids = list(dict.fromkeys(doc_ids))
    if not ids:
        return []
    if conn is None:
        raise ValueError('packet_reference_connection_required')
    scope = resolve_document_version_scope(conn, ids)
    exact = {s.doc_id: asdict(s) for s in scope.canonical_scopes}
    titles = {r['doc_id']: r['doc_title'] for r in fetch_all(conn,
        'SELECT doc_id,doc_title FROM kb_documents WHERE doc_id=ANY(%s)', (ids,))}
    return [dict(doc_id=d, document_name=titles.get(d), exact=exact.get(d),
        gap=None if d in exact and titles.get(d) else 'packet_reference_unavailable') for d in ids]


def select_references(check, manifest):
    by_id = {r['doc_id']: r for r in manifest}
    selected = check.get('references')
    if selected is None:
        selected = [dict(doc_id=r['doc_id']) for r in manifest]
    result, gaps = [], []
    for selector in selected:
        reference = by_id.get(selector['doc_id'])
        if not reference:
            gaps.append('packet_reference_outside_scope')
        elif reference.get('gap') or not reference.get('exact') or not reference.get('document_name'):
            gaps.append('packet_reference_unavailable')
        elif selector.get('confirmed_scope') and selector['confirmed_scope']['identity']['exact'] != reference['exact']:
            gaps.append('packet_reference_scope_reconfirmation_required')
        else:
            row = dict(reference, section_path=selector.get('section_path'))
            if selector.get('confirmed_scope') is not None:
                row['confirmed_scope'] = deepcopy(selector['confirmed_scope'])
            if row not in result:
                result.append(row)
    if selected != [] and not result and not gaps:
        gaps.append('packet_reference_unavailable')
    if check.get('references') is None and not manifest:
        gaps.append('packet_reference_unavailable')
    return result, list(dict.fromkeys(gaps))


def build_packet_query(check, object_fields, reference_manifest, field_catalog=None, *, object_scope=None, object_name=None):
    """Plain original data in declaration order; no workflow or locator metadata."""
    def normalize(value):
        return ' '.join(unicodedata.normalize('NFKC', value).split())

    def original_values(value):
        if isinstance(value, dict):
            # Record input wraps original text with object identity and derived value.
            values = value['originals'] if 'originals' in value else value.values()
            for part in values:
                yield from original_values(part)
        elif isinstance(value, (list, tuple)):
            for part in value:
                yield from original_values(part)
        elif value is not None:
            yield normalize(str(value))

    quote = normalize(check.get('source_quote') or '')
    parts = [quote or normalize(check.get('label') or '')]
    if object_scope is not None:
        parts.append(normalize(object_scope['text']))
    gaps = []
    selectors = list(check.get('focus_fields') or [])
    for selector in (check.get('input_scope') or {}).get('fields') or []:
        if selector['scope'] == 'context' and selector not in selectors:
            selectors.append(selector)
    for selector in selectors:
        if (not selector.get('record_source') and field_catalog is not None
                and selector['field_key'] not in field_catalog.get(selector['scope'], ())):
            raise ValueError('packet_selector_unknown')
        source = next((f for f in object_fields if f['selector'] == selector), None)
        values = []
        for value in (source or {}).get('values', []):
            if value not in values:
                values.append(deepcopy(value))
        if not values and not selector.get('record_source'):
            gaps.append('packet_field_unavailable')
        for value in values:
            parts.extend(original_values(value))
    if object_name:
        parts.append(normalize(object_name))
    # Retrieval receives data only; this text never becomes a model instruction.
    query = ' '.join(part for part in parts if part)
    if len(query) > MAX_QUERY_CHARS:
        raise ValueError('packet_query_input_cap')
    return dict(query=query, query_hash=digest(query), gaps=gaps)


def reference_scope(conn, host, refs):
    scope = resolve_retrieval_scope(conn,
        AuthorizationContext(kind='skill_run', actor_user_id=host.item_input.context['user_id'],
                             persisted_run_id=host.run_id),
        RequestedScope(requested_doc_ids=tuple(r['doc_id'] for r in refs)))
    current = {s.doc_id: asdict(s) for s in scope.canonical_scopes}
    if any(current.get(r['doc_id']) != r['exact'] for r in refs):
        raise ValueError('packet_reference_version_changed')
    return scope


def prepare_references(conn, host, frozen, resource, budget, kwargs, check_authority, *, context_fields=()):
    """Read once before persistence; same frozen data serve both submission rounds."""
    from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_payload_executor
    from app.services.tool_runtime.read_skill_kb_section_tool import build_read_skill_kb_section_tool, MAX_CHARS
    from app.services.deep_agent_tool_runtime_service import _build_generic_kb_receipt_minter
    from app.services.per_check_packet_service import messages, submission_tool
    from app.services.material_blocks.run_budget import estimate_tokens
    from app.services.tool_loop_budget import ToolLoopBudgetExceeded
    started = time.monotonic()
    data = resource['input']
    refs, gaps = select_references(resource['check'], frozen['references'])
    meta = dict(logical_preparations=1 if refs else 0, searches=0, reads=0,
                delivered_chars=0, stop_reason=None, incomplete_section=False)
    registry = staged_registry(host.run_id, data['windows']['windows'])
    originals = []
    def size():
        return estimate_tokens(budget.payload(messages(resource), [submission_tool(resource)], kwargs))
    # Leave bounded room for the request options and one correction feedback.
    ceiling = max(0, budget.max_input - 1024)
    if size() > budget.max_input:
        raise ToolLoopBudgetExceeded('input_cap')
    try:
        if refs and size() > ceiling:
            gaps.append('packet_reference_input_cap');meta['stop_reason']='input_cap'
        elif refs:
            check_authority()
            reference_scope(conn, host, refs)
            built = build_packet_query(resource['check'], [*data['fields'], *context_fields], refs, frozen['field_catalog'],
                object_scope=frozen.get('object_scope'), object_name=resource['object'].get('name'))
            meta['query_hash'] = built['query_hash']
            gaps.extend(built['gaps'])
            minter = _build_generic_kb_receipt_minter(registry, channel='packet_reference')
            from app.services.patient_record_run_context import load_user
            actor = load_user(conn, host.item_input.context['user_id'])
            run_ctx = SimpleNamespace(run_id=host.run_id, user_id=host.item_input.context['user_id'],
                is_admin=actor.role == 'admin',
                kb_scope=dict(doc_ids=[r['doc_id'] for r in refs]))
            dispatch = SimpleNamespace(version_meta=dict(skill_id=frozen.get('skill_id') or
                host.item_input.context.get('skill_id')), evidence_ledger=None, kb_search_audit=[], kb_read_progress={})
            # Exact paths and search are mutually exclusive; never a fallback loop.
            if all(r.get('section_path') for r in refs):
                tasks = [(r['doc_id'], dict(document_name=r['document_name'], section_path=r['section_path'])) for r in refs]
            else:
                execute = build_search_skill_kb_payload_executor(conn, skill_id=dispatch.version_meta['skill_id'],
                    bound_doc_ids=[r['doc_id'] for r in refs], linearrag_trace=[],
                    actor_user_id=run_ctx.user_id, query_title_context=True)
                meta['searches'] = 1
                found = execute(dict(query=built['query'], top_k=TOP_K, _runtime_general_run_id=host.run_id))
                if found.get('error') or found.get('ok') is False:
                    gaps.append('packet_reference_search_failed')
                    tasks = []
                else:
                    by_id = {r['doc_id']:r for r in refs}
                    tasks = [(h.get('document_id'), dict(source_chunk_id=h['source_chunk_id'],
                        **({'section_path':by_id[h['document_id']]['section_path']}
                           if h.get('document_id') in by_id and by_id[h['document_id']].get('section_path') else {})))
                        for h in found.get('results', [])]
                    missing = set(by_id) - {h.get('document_id') for h in found.get('results', [])}
                    if missing:
                        gaps.append('packet_reference_unavailable')
                    if not tasks:
                        gaps.append('packet_reference_unavailable')
            if len(tasks) > MAX_READS:
                gaps.append('packet_reference_locator_limit')
                meta['stop_reason'] = 'locator_limit'
            for doc_id, args in tasks[:MAX_READS]:
                check_authority()
                reference_scope(conn, host, refs)
                remaining = max(0, ceiling-size())
                if remaining < 256:
                    gaps.append('packet_reference_input_cap');meta['stop_reason']='input_cap';break
                tool = build_read_skill_kb_section_tool(conn, receipt_minter=minter, bound_document_id=doc_id,
                    max_units=1 if args.get('source_chunk_id') and not args.get('section_path') else 8)
                meta['reads'] += 1
                result = tool.build_executor(run_ctx, dispatch)({**args, 'max_chars':min(MAX_CHARS, remaining)}).payload
                reference_scope(conn, host, refs)
                if result.get('ok') is False:
                    error = result.get('error')
                    gaps.append({'section_not_found':'packet_reference_section_missing',
                        'section_anchor_ambiguous':'packet_reference_anchor_ambiguous',
                        'section_document_ambiguous_or_unavailable':'packet_reference_document_ambiguous',
                        'section_scope_changed':'packet_reference_version_changed'}.get(error,'packet_reference_read_failed'))
                    continue
                if not result.get('complete', True):
                    meta['incomplete_section'] = True
                    gaps.append('packet_reference_incomplete_section')
                    meta['stop_reason'] = 'read_limit'
                    progress = result.get('reading_progress') or {}
                    meta.setdefault('unread', []).append({k:progress.get(k) for k in
                        ('document_id','next_page_no','next_offset')})
                for hit in result.get('results', []):
                    ref = hit.get('source_ref')
                    if not ref or ref not in registry.delivery_windows:
                        gaps.append('packet_reference_uncitable');continue
                    window = registry.delivery_windows[ref]
                    row = dict(text=hit['content'], source=dict(deepcopy(window['source']),
                        start=window['start'],end=window['end']),
                        section_path=hit.get('section_path') or [], role='reference_original')
                    if row in originals:
                        continue
                    data['originals'].append(row)
                    if size() > ceiling:
                        # Only complete units are retained, in anchor-first order.
                        data['originals'].pop()
                        gaps.append('packet_reference_input_cap');meta['stop_reason']='input_cap';break
                    registry.return_window(ref)
                    originals.append(row)
    except ValueError as exc:
        from app.services.check_items_contract import ItemIdentityError
        if isinstance(exc, ItemIdentityError):
            raise
        code = str(exc)
        gaps.append(code if code in ('packet_reference_version_changed','packet_query_input_cap',
            'packet_selector_unknown') else 'packet_reference_access_or_content_changed')
        # Identity drift invalidates every prepared reference, not only the last read.
        data['originals'] = [r for r in data['originals'] if r not in originals]
        originals = []
    # Only actually retained units get sealed windows. Preparation is not delivery.
    used = {r['source']['source_ref'] for r in data['originals']}
    registry = staged_registry(host.run_id, [w for ref,w in registry.delivery_windows.items() if ref in used])
    data['windows'] = registry.export_delivery_windows()
    data['gaps'] = list(dict.fromkeys([*data['gaps'], *gaps]))
    meta['delivered_chars'] = sum(len(r['text']) for r in originals)
    meta['seconds'] = round(time.monotonic()-started, 3)
    data['reference_preparation'] = meta
    resource['packet_hash'] = digest({k:v for k,v in resource.items() if k!='packet_hash'})
    return resource


def prepare_v2_references(conn, host, frozen, check, authority):
    """Same authorized KB owners, complete selected sections and continuations.

    Preparation never crops to fit a page. The page preflight owns capacity.
    A search is only a locator; its top-k does not establish absence.
    """
    from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_payload_executor
    from app.services.tool_runtime.read_skill_kb_section_tool import build_read_skill_kb_section_tool, MAX_CHARS
    from app.services.deep_agent_tool_runtime_service import _build_generic_kb_receipt_minter
    from app.services.patient_record_run_context import load_user
    from app.services.check_items_contract import ItemIdentityError
    refs, gaps = select_references(check, frozen['references'])
    if not refs:
        return [], gaps
    confirmed = any(r.get('confirmed_scope') is not None for r in refs)
    def current_scope():
        try:
            reference_scope(conn, host, refs)
            return True
        except ValueError as exc:
            if not confirmed or isinstance(exc, ItemIdentityError):
                raise
            return False
    def reconfirm():
        return [], list(dict.fromkeys([*gaps, 'packet_reference_scope_reconfirmation_required']))
    authority()
    if not current_scope():
        return reconfirm()
    registry = host.item_input.registry
    minter = _build_generic_kb_receipt_minter(registry, channel='packet_reference')
    actor = load_user(conn, host.item_input.context['user_id'])
    ctx = SimpleNamespace(run_id=host.run_id, user_id=actor.user_id, is_admin=actor.role == 'admin',
        kb_scope=dict(doc_ids=[r['doc_id'] for r in refs]))
    dispatch = SimpleNamespace(version_meta=dict(skill_id=frozen['skill_id']), evidence_ledger=None,
        kb_search_audit=[], kb_read_progress={})
    tasks = []
    for r in refs:
        if r.get('confirmed_scope') is not None:
            tasks.append((r['doc_id'], dict(document_name=r['document_name']), r['confirmed_scope']))
        elif r.get('section_path'):
            tasks.append((r['doc_id'], dict(document_name=r['document_name'], section_path=r['section_path']), None))
        else:
            execute = build_search_skill_kb_payload_executor(conn, skill_id=frozen['skill_id'],
                bound_doc_ids=[r['doc_id']], linearrag_trace=[], actor_user_id=actor.user_id, query_title_context=True)
            query = build_packet_query(check, [], [r], frozen['field_catalog'])['query']
            found = execute(dict(query=query, top_k=TOP_K, _runtime_general_run_id=host.run_id))
            tasks.extend((r['doc_id'], dict(source_chunk_id=h['source_chunk_id']), None) for h in found.get('results', [])
                if h.get('document_id') == r['doc_id'])
            if not found.get('results'):
                gaps.append('packet_reference_unavailable')
    materials = []
    for doc_id, args, confirmed_scope in tasks:
        options = dict(confirmed_reference_scope=confirmed_scope) if confirmed_scope is not None else {}
        tool = build_read_skill_kb_section_tool(conn, receipt_minter=minter, bound_document_id=doc_id, **options)
        executor = tool.build_executor(ctx, dispatch)
        seen = set()
        while True:
            authority()
            if not current_scope():
                return reconfirm()
            result = executor(dict(args, max_chars=MAX_CHARS)).payload
            if result.get('ok') is False:
                if confirmed_scope is not None:
                    # No partial confirmed set may escape after identity/hash/
                    # permission drift, and there is no retrieval fallback.
                    return reconfirm()
                gaps.append('packet_reference_read_failed')
                break
            for hit in result.get('results', []):
                ref = hit.get('source_ref')
                if ref not in registry.delivery_windows:
                    raise ItemIdentityError('packet_reference_window_missing')
                w = registry.delivery_windows[ref]
                registry.return_window(ref)
                materials.append(dict(kind='reference', text=hit['content'], source=dict(deepcopy(w['source']),
                    start=w['start'], end=w['end']), check_ids=[check['check_id']], object_ids=[]))
            token = result.get('continuation')
            if not token:
                if not result.get('complete', True):
                    gaps.append('packet_reference_incomplete_section')
                break
            if token in seen:
                raise ItemIdentityError('packet_reference_continuation_stalled')
            seen.add(token)
            args = dict(continuation=token)
    if not current_scope():
        return reconfirm()
    return materials, list(dict.fromkeys(gaps))
