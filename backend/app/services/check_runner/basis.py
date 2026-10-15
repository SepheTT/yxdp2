"""Deliver deduplicated source text with a shared, check-balanced budget."""
from copy import deepcopy

from app.services.check_runner.model import BasisItem
from app.services.check_runner.tools import REGISTRY


def _deliver(items, by_check, max_chars):
    if sum(len(row['text']) for row in items.values()) <= max_chars:
        return items
    queues = [list(refs) for refs in by_check.values()]
    seen, delivered = set(), {}
    remaining = max_chars
    while remaining > 0:
        wave = []
        for queue in queues:
            while queue and queue[0] in seen:
                queue.pop(0)
            if queue:
                ref = queue.pop(0)
                seen.add(ref)
                wave.append(ref)
        if not wave:
            break
        for index, ref in enumerate(wave):
            allowance = remaining // (len(wave) - index)
            if allowance <= 0:
                continue
            row = items[ref]
            text = row['text'][:allowance]
            delivered[ref] = {**row, 'text': text}
            remaining -= len(text)
    return delivered


def collect(*, targets, units, groups, check_items, tool_bindings, tool_options,
            providers, kb_search, max_chars=12000) -> tuple[list[BasisItem], dict]:
    if type(max_chars) is not int or max_chars < 0:
        raise ValueError('basis_budget_invalid')
    unit_by_id = {unit.unit_id: unit for unit in units}
    group_by_id = {group.group_id: group for group in groups}
    check_by_id = {check.check_id: check for check in check_items}
    items, by_check, guideline_hits = {}, {}, set()
    gaps = dict(module_missing={}, no_guideline=[], truncated=[])

    def add(check_id, results, kind):
        for row in results:
            if not row.get('text') or not row.get('source_ref'):
                continue
            ref = row['source_ref']
            if ref not in items:
                items[ref] = dict(kind=kind, **deepcopy({key: row[key] for key in
                    ('title', 'section', 'page_no', 'text', 'source_ref', 'locator')}))
            if ref not in by_check[check_id]:
                by_check[check_id].append(ref)
            if kind == 'guideline':
                guideline_hits.add(check_id)

    for check_id, target_id in targets:
        check = check_by_id[check_id]
        unit = unit_by_id.get(target_id)
        target_text = unit.text if unit is not None else group_by_id[target_id].label
        by_check.setdefault(check_id, [])
        add(check_id, kb_search(f'{check.label} {target_text}', 2), 'guideline')
        if unit is None:
            continue
        for name in check.tools:
            if name not in providers:
                continue
            spec = REGISTRY[name]
            bindings = tool_bindings.get(name, {})
            inputs = {}
            for key, _, _ in spec.inputs:
                value = unit.fields.get(bindings.get(key))
                if value is not None and str(value).strip():
                    inputs[key] = str(value)
            options = deepcopy({**spec.default_options, **tool_options.get(name, {})})
            answer = providers[name](inputs, options)
            results = answer['results']
            add(check_id, results, 'label')
            if not any(row.get('text') and row.get('source_ref') for row in results):
                # Keep the module's reasons so the report can say why nothing was delivered.
                reasons = gaps['module_missing'].setdefault(name, {}).setdefault(unit.unit_id, [])
                reasons.extend(code for code in answer.get('reason_codes') or [] if code not in reasons)

    gaps['no_guideline'] = [check_id for check_id in by_check if check_id not in guideline_hits]
    delivered = _deliver(items, by_check, max_chars)
    basis = []
    # IDs follow first appearance, including when fair selection skips an item.
    for ref, original in items.items():
        if ref not in delivered:
            continue
        item = BasisItem(basis_id=f'b{len(basis) + 1}', **delivered[ref])
        basis.append(item)
        if item.text != original['text']:
            gaps['truncated'].append(item.basis_id)
    return basis, gaps


def build_kb_search(host_conn, *, run_id, actor, skill_id, bound_doc_ids, registry):
    from app.services.tool_runtime.kb_delivery import delivered_text
    from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_payload_executor

    sources = {}

    def mint(hit):
        doc_id, title = hit.get('doc_id'), hit.get('doc_title')
        chunk_id = hit.get('source_chunk_id') or hit.get('chunk_id')
        identity = hit.get('exact_evidence_scope')
        if not doc_id or not title or not chunk_id or not isinstance(identity, dict):
            return None
        try:
            receipt = registry.mint(document_id=doc_id, document_name=title, chunk_id=chunk_id,
                page_no=hit.get('page_no'), exact_evidence_scope=identity,
                excerpt=hit.get('text') or hit.get('chunk_text'),
                evidence_text_hash=hit.get('evidence_text_hash') or (hit.get('source_identity') or {}).get('evidence_text_hash'),
                usage='citation', runtime_owner='tool_runtime', channel='search_skill_kb', origin_run_id=run_id)
        except ValueError:
            return None
        sources[receipt.source_ref] = dict(section=hit.get('section_name'),
            locator=dict(provider='skill_kb', doc_id=doc_id, chunk_id=chunk_id,
                         exact_evidence_scope=deepcopy(identity)))
        return receipt.source_ref

    execute = build_search_skill_kb_payload_executor(host_conn, skill_id=skill_id,
        bound_doc_ids=list(bound_doc_ids), linearrag_trace=[], receipt_minter=mint, actor_user_id=actor)

    def search(query, top_k):
        payload = execute(dict(query=query, top_k=top_k, _runtime_general_run_id=run_id))
        if payload.get('error'):
            raise ValueError(payload['error'])
        return [dict(title=row['doc_title'], page_no=row.get('page_no'), text=delivered_text(row),
                     source_ref=row['source_ref'], **deepcopy(sources[row['source_ref']]))
                for row in payload.get('results', []) if row.get('source_ref') in sources]

    return search
