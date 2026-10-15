"""Deliver deduplicated source text with a shared, check-balanced budget."""
from copy import deepcopy
from itertools import zip_longest

from app.services.check_runner.model import BasisItem
from app.services.check_runner.tools import REGISTRY

TARGET_PREFIX_CHARS = 80
INSTRUCTION_PREFIX_CHARS = 160
SEARCH_TOP_K = 4
MAX_CHARS = 20000
SUPPLEMENT_TOP_K = 3
SUPPLEMENT_MAX_CHARS = 8000


def identification_name(target_id, units, groups, check_items, tool_bindings):
    """Use only declared name inputs from the object's frozen column bindings."""
    unit_by_id = {unit.unit_id: unit for unit in units}
    group_by_id = {group.group_id: group for group in groups}
    unit = unit_by_id.get(target_id)
    members = [unit] if unit is not None else [
        unit_by_id[uid] for uid in group_by_id[target_id].unit_ids if uid in unit_by_id]
    enabled = dict.fromkeys(name for check in check_items for name in check.tools)
    names = []
    for member in members:
        for name in enabled:
            spec = REGISTRY.get(name)
            if spec is None or not any(key == 'name' for key, _, _ in spec.inputs):
                continue
            column = tool_bindings.get(name, {}).get('name')
            value = member.fields.get(column)
            if value is not None and str(value).strip():
                value = str(value).strip()
                if value not in names:
                    names.append(value)
    original = unit.text if unit is not None else (
        ' '.join(member.text for member in members) or group_by_id[target_id].label)
    return ' '.join(names) if names else original[:TARGET_PREFIX_CHARS]


def _source_row(row, kind):
    return dict(kind=kind, **deepcopy({key: row[key] for key in
        ('title', 'section', 'page_no', 'text', 'source_ref', 'locator')}))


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


def _modules_first(by_target, kinds):
    """Within one target, alternate module results (bound to that object's own fields)
    with search hits, module first, so a tight budget cannot crowd the object-specific
    source out behind generic search results."""
    merged = {}
    for key, refs in by_target.items():
        module = [ref for ref in refs if kinds[ref] != 'guideline']
        search = [ref for ref in refs if kinds[ref] == 'guideline']
        merged[key] = [ref for pair in zip_longest(module, search) for ref in pair if ref is not None]
    return merged


def _interleave_targets(by_target):
    by_check = {}
    for (check_id, _), refs in by_target.items():
        by_check.setdefault(check_id, []).append(refs)
    return {check_id: [ref for wave in zip_longest(*queues) for ref in wave if ref is not None]
            for check_id, queues in by_check.items()}


def collect(*, targets, units, groups, check_items, tool_bindings, tool_options,
            providers, kb_search, max_chars=MAX_CHARS) -> tuple[list[BasisItem], dict]:
    if type(max_chars) is not int or max_chars < 0:
        raise ValueError('basis_budget_invalid')
    unit_by_id = {unit.unit_id: unit for unit in units}
    check_by_id = {check.check_id: check for check in check_items}
    items, by_target, guideline_hits = {}, {}, set()
    gaps = dict(module_missing={}, no_guideline=[], truncated=[])

    def add(key, results, kind):
        for row in results:
            if not row.get('text') or not row.get('source_ref'):
                continue
            ref = row['source_ref']
            if ref not in items:
                items[ref] = _source_row(row, kind)
            if ref not in by_target[key]:
                by_target[key].append(ref)
            if kind == 'guideline':
                guideline_hits.add(key[0])

    for check_id, target_id in targets:
        check = check_by_id[check_id]
        unit = unit_by_id.get(target_id)
        name = identification_name(target_id, units, groups, check_items, tool_bindings)
        target_key = (check_id, target_id)
        by_target.setdefault(target_key, [])
        for query in (f'{check.label} {name}', f'{check.instruction[:INSTRUCTION_PREFIX_CHARS]} {name}'):
            add(target_key, kb_search(query, SEARCH_TOP_K), 'guideline')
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
            add(target_key, results, 'label')
            if not any(row.get('text') and row.get('source_ref') for row in results):
                # Keep the module's reasons so the report can say why nothing was delivered.
                reasons = gaps['module_missing'].setdefault(name, {}).setdefault(unit.unit_id, [])
                reasons.extend(code for code in answer.get('reason_codes') or [] if code not in reasons)

    by_check = _interleave_targets(_modules_first(by_target, {ref: row['kind'] for ref, row in items.items()}))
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


def supplement(queries, existing, kb_search, *, truncated_ids=()):
    """Deliver new retrieved sources once, under a separate object-wide budget."""
    from app.services.check_runner import _safe_call
    search = _safe_call(kb_search, [], 'kb_search', [])
    seen = {item.source_ref for item in existing if item.basis_id not in truncated_ids}
    items, by_target = {}, {}
    for check_id, target_id, query in queries:
        key = (check_id, target_id)
        by_target.setdefault(key, [])
        for row in search(query, SUPPLEMENT_TOP_K):
            ref = row.get('source_ref')
            if not ref or not row.get('text') or ref in seen:
                continue
            if ref not in items:
                items[ref] = _source_row(row, 'guideline')
            if ref not in by_target[key]:
                by_target[key].append(ref)
    delivered = _deliver(items, _interleave_targets(by_target), SUPPLEMENT_MAX_CHARS)
    last_id = max((int(item.basis_id[1:]) for item in existing), default=0)
    return [BasisItem(basis_id=f'b{last_id + i + 1}', **delivered[ref])
            for i, ref in enumerate(ref for ref in items if ref in delivered)]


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
