"""L7 host-owned per-drug lookups and fair, whole-excerpt input admission."""
from contextvars import ContextVar
from copy import deepcopy
import json
import re
from app.services.material_blocks.assembly import operational_failure
from app.services.material_blocks.run_budget import BudgetExceeded, estimate_tokens

# Not a tool argument: model calls cannot opt out of their search limit.
HOST_MEDICATION_LOOKUP = ContextVar('host_medication_lookup', default=False)
FIELDS = ('source_ref', 'doc_title', 'title', 'document_name', 'page_no', 'page',
          'doc_id', 'section_name', 'section_complete', 'formulation', 'selection_ambiguous', 'content', 'truncated', 'original_chars', 'delivered_start', 'delivered_end')


def lookup(materials, tool_set, budget, cancelled=lambda: False, label_reader=None):
    grouped = {}
    for m in materials:
        if m['block_id'] != 'record.medications':
            continue
        for row in m['items']:
            if row.get('classification') != 'drug':
                continue
            name = row.get('name') or row.get('name_raw')
            if name:
                grouped.setdefault((name, str(row.get('route') or row.get('route_raw') or ''), str(row.get('dosage_form') or '')), []).append(row)
    packets = []
    for (name, _, _), rows in grouped.items():
        ids = [r["entry_id"] for r in rows]
        if cancelled():
            break
        try:
            budget.remaining()
        except BudgetExceeded:
            break
        # Reuse the existing supplement stop budget to leave the report its
        # final 180 seconds; cardinality is deterministic, time is not.
        if budget.clock() - budget.started >= budget.limits['stop_supplement_seconds']:
            break
        before = budget.clock()
        labels = label_reader(rows[0]) if label_reader else dict(results=[], matched_doc_ids=[], reason_codes=['label_reader_unavailable'])
        if labels['results'] and not labels['reason_codes']:
            packets.append(dict(tool='search_skill_kb',entry_ids=ids,payload=dict(ok=True,results=labels['results']),
                matched_doc_ids=labels['matched_doc_ids'],reason_codes=[],elapsed_seconds=budget.clock()-before))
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
        def priority(hit):
            title = str(hit.get('doc_title') or hit.get('title') or hit.get('document_name') or '')
            return (name not in title, not any(k in title for k in ('说明书', '指南')), -float(hit.get('score') or 0))
        hits.sort(key=priority)
        unique = {}
        for hit in hits:
            unique.setdefault(hit['source_ref'], {k: hit[k] for k in FIELDS if k in hit})
        packets.append(dict(tool='search_skill_kb', entry_ids=ids, payload=dict(ok=payload.get('ok') is not False,
            results=labels['results'] + list(unique.values())[:2], **({'error_code': payload.get('error_code')} if payload.get('ok') is False else {})),
            matched_doc_ids=labels['matched_doc_ids'],reason_codes=labels['reason_codes'],elapsed_seconds=budget.clock() - before))
    searched = {i for p in packets for i in p['entry_ids']}
    for rows in grouped.values():
        ids = [r["entry_id"] for r in rows]
        if not set(ids) <= searched:
            packets.append(dict(tool='search_skill_kb', entry_ids=ids,
                payload=dict(ok=False, error_code='lookup_not_completed', results=[]), elapsed_seconds=0))
    return packets


def fit(packets, base_payload, budget):
    """One complete excerpt per drug before a second; never clip clinical text."""
    selected = [{**p, 'payload': {**p['payload'], 'results': []}} for p in deepcopy(packets)]
    def tokens():
        return estimate_tokens({**base_payload, 'messages': base_payload['messages'] + [
            {'role': 'user', 'content': json.dumps({'looked_up_guidelines': selected}, ensure_ascii=False)}]})
    # Allocate a first-pass share to every drug, with exact prefix delivery at
    # sentence boundaries. The original retrieval receipt is unchanged.
    for target, source in zip(selected, packets):
        if source['payload']['results']:
            target['payload']['results'] = [{**source['payload']['results'][0], 'content':'（已截断）',
                'truncated':True, 'original_chars':len(source['payload']['results'][0]['content']),
                'delivered_start':0, 'delivered_end':0}]
    available = max(0, budget.limits['max_prompt_tokens'] - 512 - tokens() - 64)
    for target in selected:
        target['payload']['results'] = []
    share_chars = int(available * 2 / max(1, len(packets)))
    candidates = deepcopy(packets)
    primary = {'用法用量','儿童用药','DOSAGE AND ADMINISTRATION','USE IN SPECIFIC POPULATIONS'}
    from app.services.tool_runtime.kb_delivery import delivered_text, TRUNCATION_NOTICE
    for packet in candidates:
        hits = packet['payload']['results']
        if not hits:
            continue
        label_hits = [h for h in hits if h.get('section_name') in primary]
        # Dose and pediatric sections share the drug's allocation. Other drugs
        # cannot spend it first; optional sections wait until every primary pass.
        to_shorten = label_hits or hits[:1]
        allowance = share_chars // max(1,len(to_shorten))
        for hit in to_shorten:
            value = delivered_text(hit)
            if len(value) <= allowance:
                continue
            boundaries = [m.end() for m in re.finditer(r'[。；;\n]',value[:allowance])]
            if boundaries:
                end = boundaries[-1]
                hit.update(content=value[:end]+TRUNCATION_NOTICE,truncated=True,
                    original_chars=hit.get('original_chars',len(value)),delivered_start=0,delivered_end=end)
            else:
                hits.remove(hit)  # One uncuttable dose sentence cannot hide pediatric text.
    phases = [True,False] if any(h.get('section_name') for p in candidates for h in p['payload']['results']) else [True]
    for primary_phase in phases:
        queues = [[h for h in p['payload']['results'] if
            (h.get('section_name') in primary or not h.get('section_name')) == primary_phase] for p in candidates]
        for n in range(max(map(len,queues),default=0)):
            for i,hits in enumerate(queues):
                if len(hits) <= n:
                    continue
                selected[i]['payload']['results'].append(deepcopy(hits[n]))
                if tokens() > budget.limits['max_prompt_tokens'] - 512:
                    selected[i]['payload']['results'].pop()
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
    needed = {fid for issue in draft['issues'] if isinstance(issue, dict) and isinstance(issue.get('fact_ids'),list)
              for fid in issue['fact_ids'] if isinstance(fid, str)}
    for fid in sorted(needed - included):
        if fid in delivery.facts:
            facts.append(deepcopy(delivery.facts[fid]))
    draft['facts'] = facts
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
