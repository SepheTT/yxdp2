"""L7 host-owned per-drug lookups and fair, whole-excerpt input admission."""
from contextvars import ContextVar
from copy import deepcopy
import json
import re
from app.services.material_blocks.assembly import operational_failure
from app.services.material_blocks.run_budget import CAL3_ESTIMATE, BudgetExceeded, input_fragment_chars

# Not a tool argument: model calls cannot opt out of their search limit.
HOST_MEDICATION_LOOKUP = ContextVar('host_medication_lookup', default=False)
FIELDS = ('source_ref', 'doc_title', 'title', 'document_name', 'page_no', 'page',
          'doc_id', 'card_revision', 'source_version', 'reference_kind', 'section_name', 'section_complete', 'formulation', 'selection_ambiguous', 'formulation_mismatch', 'applicability_note', 'content', 'truncated', 'original_chars', 'delivered_start', 'delivered_end')
PRIMARY = frozenset(('用法用量','儿童用药','DOSAGE AND ADMINISTRATION','USE IN SPECIFIC POPULATIONS'))


def fragment_key(hit):
    # A chunk can contain distinct sections; source_ref alone loses valid slices.
    return (hit.get('source_ref'), hit.get('doc_id'), hit.get('section_name'), hit.get('content'))


def unique_fragments(hits):
    unique = {}
    for hit in hits:
        unique.setdefault(fragment_key(hit), hit)
    return list(unique.values())


def lookup(materials, tool_set, budget, cancelled=lambda: False, label_reader=None):
    from app.services.material_blocks.label_catalog import group_key
    grouped = {}
    for m in materials:
        if m['block_id'] != 'record.medications':
            continue
        for row in m['items']:
            if row.get('classification') != 'drug':
                continue
            name = row.get('name') or row.get('name_raw')
            if name:
                grouped.setdefault(group_key(row), []).append(row)
    packets = []
    stop_reason = 'lookup_not_completed'
    for rows in grouped.values():
        name = rows[0].get('name') or rows[0].get('name_raw')
        ids = [r["entry_id"] for r in rows]
        if cancelled():
            stop_reason = 'lookup_cancelled'
            break
        try:
            budget.remaining()
        except BudgetExceeded:
            stop_reason = 'lookup_budget_exceeded'
            break
        # Reuse the existing supplement stop budget to leave the report its
        # final 180 seconds; cardinality is deterministic, time is not.
        if budget.clock() - budget.started >= budget.limits['stop_supplement_seconds']:
            stop_reason = 'lookup_budget_exceeded'
            break
        before = budget.clock()
        labels = label_reader(rows[0]) if label_reader else dict(results=[], matched_doc_ids=[], reason_codes=['label_reader_unavailable'])
        if labels['results'] and not labels['reason_codes']:
            packets.append(dict(tool='search_skill_kb',entry_ids=ids,payload=dict(ok=True,results=labels['results']),
                matched_doc_ids=labels['matched_doc_ids'],selection=labels.get('selection',{}),reason_codes=[],elapsed_seconds=budget.clock()-before))
            continue
        if isinstance(getattr(tool_set, 'executors', None), (dict, set)) and 'search_skill_kb' not in tool_set.executors:
            packets.append(dict(tool='search_skill_kb', entry_ids=ids, payload=dict(ok=True, results=labels['results']),
                matched_doc_ids=labels['matched_doc_ids'], reason_codes=labels['reason_codes'], selection=labels.get('selection',{}),
                elapsed_seconds=budget.clock()-before))
            continue
        token = HOST_MEDICATION_LOOKUP.set(True)
        try:
            payload = tool_set.dispatch('search_skill_kb', dict(
                query=name + ' 儿童 用法用量 说明书 指南', top_k=8)).payload
        finally:
            HOST_MEDICATION_LOOKUP.reset(token)
        budget.host_kb_queries += 1
        if payload.get('ok') is False and not operational_failure(payload):
            raise ValueError('MATERIAL_SUPPLEMENT_REJECTED:search_skill_kb:' + str(
                payload.get('error_code') or 'invalid'))
        hits = [h for h in payload.get('results', []) if isinstance(h, dict)
                and h.get('source_ref') and isinstance(h.get('content'), str) and h['content'].strip()]
        from app.services.material_blocks.label_sections import LabelReader
        if isinstance(LabelReader, type) and isinstance(label_reader, LabelReader):
            hits = label_reader.general_references(hits)
        hits = [h for h in hits if not h.get('section_name') and h.get('doc_type') != 'drug_label' and not re.search(
            r'说明书|label|prescribing', str(h.get('doc_title') or h.get('title') or h.get('document_name') or ''), re.I)]
        for h in hits:
            h['reference_kind'] = 'general_reference'
        def priority(hit):
            title = str(hit.get('doc_title') or hit.get('title') or hit.get('document_name') or '')
            return (name not in title, not any(k in title for k in ('说明书', '指南')), -float(hit.get('score') or 0))
        hits.sort(key=priority)
        unique = {}
        for hit in hits:
            unique.setdefault(hit['source_ref'], {k: hit[k] for k in FIELDS if k in hit})
        packets.append(dict(tool='search_skill_kb', entry_ids=ids, payload=dict(ok=payload.get('ok') is not False,
            results=labels['results'] + list(unique.values())[:2], **({'error_code': payload.get('error_code')} if payload.get('ok') is False else {})),
            matched_doc_ids=labels['matched_doc_ids'],selection=labels.get('selection',{}),reason_codes=labels['reason_codes'],elapsed_seconds=budget.clock() - before))
    searched = {i for p in packets for i in p['entry_ids']}
    for rows in grouped.values():
        ids = [r["entry_id"] for r in rows]
        if not set(ids) <= searched:
            packets.append(dict(tool='search_skill_kb', entry_ids=ids,
                payload=dict(ok=False, error_code=stop_reason, results=[]), elapsed_seconds=0))
    return packets


def fit(packets, base_payload, budget, admitted=None):
    """Fair section prefixes at sentence boundaries; keep admitted dose evidence."""
    packets = deepcopy(packets)
    for packet in packets:
        packet['payload']['results'] = unique_fragments(packet['payload']['results'])
        notes = dict(packet['payload'].get('label_applicability') or {})
        for hit in packet['payload']['results']:
            if hit.get('applicability_note'):
                notes[hit['doc_id']] = hit.pop('applicability_note')
        if notes:
            # One explicit warning per document/medication packet. Repeating it
            # for every short canonical unit must not displace the dose text.
            packet['payload']['label_applicability'] = notes
    selected = deepcopy(admitted) if admitted is not None else [{**p, 'payload': {**p['payload'], 'results': []}} for p in packets]
    def tokens():
        messages = [*base_payload['messages'],
            {'role': 'user', 'content': json.dumps({'looked_up_guidelines': selected}, ensure_ascii=False)}]
        payload = (budget.payload(messages, base_payload.get('tools', []), base_payload)
                   if budget.estimate_policy == CAL3_ESTIMATE else {**base_payload, 'messages': messages})
        return budget.estimate_tokens(payload)
    # Allocate a first-pass share to every drug, with exact prefix delivery at
    # sentence boundaries. The original retrieval receipt is unchanged.
    for target, source in zip(selected, packets) if admitted is None else ():
        if source['payload']['results']:
            target['payload']['results'] = [{**source['payload']['results'][0], 'content':'（已截断）',
                'truncated':True, 'original_chars':len(source['payload']['results'][0]['content']),
                'delivered_start':0, 'delivered_end':0}]
    available = max(0, budget.limits['max_prompt_tokens'] - 512 - tokens() - 64)
    if admitted is None:
        for target in selected:
            target['payload']['results'] = []
    active = sum(bool(p['payload']['results']) for p in packets)
    share_chars = input_fragment_chars(available, budget.estimate_policy) // max(1, active)
    candidates = deepcopy(packets)
    deferred = [[] for _ in candidates]
    primary = PRIMARY
    from app.services.tool_runtime.kb_delivery import delivered_text, TRUNCATION_NOTICE
    for packet_index, packet in enumerate(candidates):
        hits = packet['payload']['results']
        if not hits:
            continue
        if admitted is not None:
            # Already fitted primary slices are frozen; optional inputs cannot
            # replace them with a shorter prefix or a duplicate full fragment.
            packet['payload']['results'] = [h for h in hits if h.get('section_name') not in primary]
            continue
        label_hits = [h for h in hits if h.get('section_name') in primary]
        # Dose and pediatric sections share the drug's allocation. Other drugs
        # cannot spend it first; optional sections wait until every primary pass.
        to_shorten = label_hits or hits[:1]
        sections = {h.get('section_name') for h in to_shorten}
        allowances = {s:share_chars // max(1,len(sections)) for s in sections}
        closed = set()
        for hit in to_shorten:
            key = (hit.get('doc_id'), hit.get('section_name'))
            if key in closed:
                hits.remove(hit)
                continue
            allowance = allowances[hit.get('section_name')]
            value = delivered_text(hit)
            if len(value) <= allowance:
                allowances[hit.get('section_name')] -= len(value)
                continue
            boundaries = sentence_ends(value, allowance)
            if boundaries:
                end = boundaries[-1]
                hit.update(content=value[:end]+TRUNCATION_NOTICE,truncated=True,
                    original_chars=hit.get('original_chars',len(value)),delivered_start=0,delivered_end=end)
                allowances[hit.get('section_name')] -= end
            else:
                hits.remove(hit)
                # A fair share is a scheduling preference, not a new hard
                # sentence limit. Try the first complete sentence (or the
                # indivisible fragment) after the other drugs' primary pass.
                ends = sentence_ends(value, len(value))
                end = ends[0] if ends else len(value)
                prefix = deepcopy(hit)
                if end < len(value):
                    prefix.update(content=value[:end]+TRUNCATION_NOTICE,truncated=True,
                        original_chars=hit.get('original_chars',len(value)),delivered_start=0,delivered_end=end)
                deferred[packet_index].append(prefix)
            closed.add(key)  # No later dose fragment after a missing/truncated prefix.
    phases = [True,'deferred',False] if any(h.get('section_name') for p in packets for h in p['payload']['results']) else [True,'deferred']
    closed = [set() for _ in candidates]
    for primary_phase in phases:
        queues = deferred if primary_phase == 'deferred' else [[h for h in p['payload']['results'] if
            (h.get('section_name') in primary or not h.get('section_name')) == primary_phase] for p in candidates]
        for n in range(max(map(len,queues),default=0)):
            for i,hits in enumerate(queues):
                if len(hits) <= n:
                    continue
                key = (hits[n].get('doc_id'), hits[n].get('section_name'))
                if hits[n].get('section_name') and key in closed[i]:
                    continue
                selected[i]['payload']['results'].append(deepcopy(hits[n]))
                if tokens() > budget.limits['max_prompt_tokens'] - 512:
                    selected[i]['payload']['results'].pop()
                    closed[i].add(key)
    # Completeness describes the actually delivered section, not merely retrieval.
    for source, target in zip(packets, selected):
        for hit in target['payload']['results']:
            if hit.get('section_name'):
                peers = [h for h in source['payload']['results'] if (h.get('doc_id'),h.get('section_name')) == (hit.get('doc_id'),hit['section_name'])]
                sent = [h for h in target['payload']['results'] if (h.get('doc_id'),h.get('section_name')) == (hit.get('doc_id'),hit['section_name'])]
                hit['section_complete'] = len(peers) == len(sent) and all(h.get('section_complete') is not False for h in peers) and not any(h.get('truncated') for h in sent)
    omitted = []
    for source, target in zip(packets, selected):
        count = len(target['payload']['results'])
        truncated = sum(h.get('truncated') is True for h in target['payload']['results'])
        if count < len(source['payload']['results']) or not count or truncated:
            shortened = any(h.get('delivered_end') != old.get('delivered_end') for h, old in zip(
                target['payload']['results'], source['payload']['results']))
            reason = source['payload'].get('error_code') or ('basis_not_found' if not source['payload']['results'] else
                'input_budget' if count < len(source['payload']['results']) or shortened else 'retrieval_excerpt_truncated')
            omitted.append(dict(entry_ids=source['entry_ids'], reason=reason,
                                delivered_count=count, pending_count=len(source['payload']['results'])-count,
                                truncated_count=truncated))
    return selected, omitted


def sentence_ends(value, allowance):
    # Decimal points are not sentence boundaries. Do not cut a dose mid-clause.
    return [m.end() for m in re.finditer(r'[。；;\n]|\.(?=\s|$)', value)
            if m.end() <= allowance]


def bind_delivered_facts(draft, delivery):
    """Expand exact delivered IDs only; explicit claims still face the original gate."""
    draft = deepcopy(draft)
    if not isinstance(draft, dict) or not isinstance(draft.get('facts'), list) or not isinstance(draft.get('issues'), list):
        return draft
    facts = []
    for f in draft['facts']:
        if isinstance(f, dict) and set(f) == {'fact_id'} and f.get('fact_id') in delivery.facts:
            f = deepcopy(delivery.facts[f['fact_id']])
        facts.append(f)
    included = {f.get('fact_id') for f in facts if isinstance(f, dict)}
    notes = draft.get('notes') if isinstance(draft.get('notes'), list) else []
    needed = {fid for issue in [*draft['issues'], *notes] if isinstance(issue, dict) and isinstance(issue.get('fact_ids'),list)
              for fid in issue['fact_ids'] if isinstance(fid, str)}
    for fid in sorted(needed - included):
        if fid in delivery.facts:
            facts.append(deepcopy(delivery.facts[fid]))
    draft['facts'] = facts
    return draft


def guard_label_dimensions(draft, candidates, delivered):
    """A checked dose requires complete delivery from the selected product.

    Suspected issues and independent checks remain subject to validate_report.
    This host gate never asserts clinical correctness from a card match.
    """
    draft = deepcopy(draft)
    if not any(p.get('selection') for p in candidates):
        return draft
    # Match the existing local report repair's wrapper/whitespace semantics,
    # so presentation repair cannot resurrect an ungrounded checked dose.
    from app.services.material_blocks import report_json
    if isinstance(draft, str):
        from app.services.material_blocks.l7_report import _parse
        draft = _parse(draft, [])
    draft = report_json.unwrap_single(draft)
    while isinstance(draft, dict) and len(draft) == 1 and isinstance(next(iter(draft.values())), dict):
        draft = next(iter(draft.values()))
    if not isinstance(draft, dict) or not isinstance(draft.get('ledger'), list):
        return draft
    for packet in candidates:
        if not packet.get('selection'):
            continue  # Historical/unpersisted paths retain their old contract.
        doses = [h for p in delivered if set(p['entry_ids']) & set(packet['entry_ids'])
                 for h in p['payload']['results'] if h.get('section_name') in ('用法用量', 'DOSAGE AND ADMINISTRATION')
                 and h.get('doc_id') in packet.get('matched_doc_ids', [])]
        if doses and all(h.get('section_complete') is True and not h.get('truncated') for h in doses):
            continue
        from app.services.material_blocks.label_catalog import REASONS
        reason = '、'.join(REASONS.get(c, c) for c in (packet.get('reason_codes') or ['label_dosage_not_completely_delivered']))
        for row in draft['ledger']:
            if not isinstance(row, dict) or row.get('entry_id') not in packet['entry_ids']:
                continue
            dims = row.get('dimensions') if isinstance(row.get('dimensions'), dict) else {}
            dose = dims.get('dose')
            state = dose.get('verdict') if isinstance(dose, dict) else dose
            if isinstance(state, str) and state.strip() == 'checked':
                if not isinstance(dose, dict):
                    dose = dims['dose'] = {}
                dose.update(verdict='not_checked', reason='精确产品说明书剂量章未完整交付：' + reason, basis_not_found=reason)
            elif isinstance(row.get('verdict'), str) and row['verdict'].strip() == 'no_concern' and not row.get('dimensions'):
                row.update(verdict='not_checked', reason='精确产品说明书剂量章未完整交付：' + reason)
    return draft


def binding_summary(draft, delivery):
    """ID set membership/counts for future replay, without raw model text."""
    if not isinstance(draft, dict):
        return {}
    issues = draft.get('issues') if isinstance(draft.get('issues'),list) else []
    facts = draft.get('facts') if isinstance(draft.get('facts'),list) else []
    ids = {fid for i in issues if isinstance(i,dict) and isinstance(i.get('fact_ids'),list)
           for fid in i['fact_ids'] if isinstance(fid,str)}
    # Unknown model strings are hashed: an ID field may contain patient text.
    import hashlib
    opaque = lambda value: value if value in delivery.facts or value in delivery.ranges else 'unknown_sha256_' + hashlib.sha256(value.encode()).hexdigest()
    refs = {r['source_ref'] for f in facts if isinstance(f,dict) and isinstance(f.get('record_refs'),list)
            for r in f['record_refs'] if isinstance(r,dict) and isinstance(r.get('source_ref'),str)}
    return dict(referenced_fact_ids=sorted(opaque(x) for x in ids),
        missing_delivered_fact_ids=sorted(opaque(x) for x in ids - delivery.facts.keys()),
        referenced_record_refs=sorted(opaque(x) for x in refs),
        missing_delivered_record_refs=sorted(opaque(x) for x in refs - delivery.ranges.keys()),
        submitted_fact_count=len(facts))
