"""L7 label statistics: expected drug entries vs actual confirmed deliveries."""
from app.services.material_blocks.label_sections import DOSE


def summarize(expected, candidates, delivered, omissions, expected_complete=True):
    ids = set(expected)
    matched, dosage, budget_missing, no_label, unknown, partial = set(), set(), set(), set(), set(), set()
    for packet in candidates:
        entries = set(packet['entry_ids']) & ids
        if packet.get('matched_doc_ids'):
            matched.update(entries)
        elif set(packet.get('reason_codes', [])) & {'label_not_found', 'no_drug_label', 'no_exact_product_label'}:
            no_label.update(entries)
        else:
            unknown.update(entries)
    for packet in delivered:
        for hit in packet['payload']['results']:
            # Only a matched canonical label section counts; general guideline
            # hits or an admitted-but-unsent packet cannot inflate this metric.
            matches = {doc for p in candidates if set(p['entry_ids']) & set(packet['entry_ids'])
                       for doc in p.get('matched_doc_ids', [])}
            if hit.get('section_name') in DOSE and hit.get('doc_id') in matches and hit.get('content', '').strip():
                entries = set(packet['entry_ids']) & ids
                dosage.update(entries)
                if hit.get('section_complete') is False or hit.get('truncated'):
                    partial.update(entries)
    for omission in omissions:
        if omission['reason'] in ('input_budget', 'round_input_budget'):
            budget_missing.update(set(omission['entry_ids']) & matched - dosage)
    for packet in candidates:
        if packet.get('payload', {}).get('error_code') == 'lookup_budget_exceeded':
            budget_missing.update(set(packet['entry_ids']) & ids)
    unknown.update(ids - matched - no_label)
    selections = []
    reason_counts = {}
    for packet in candidates:
        sent = [h for p in delivered if set(p['entry_ids']) & set(packet['entry_ids']) for h in p['payload']['results']
                if h.get('section_name') and h.get('doc_id') in packet.get('matched_doc_ids', [])]
        pending = [o['reason'] for o in omissions if set(o['entry_ids']) & set(packet['entry_ids'])]
        reasons = list(dict.fromkeys(packet.get('reason_codes', []) + pending))
        for code in reasons:
            reason_counts[code] = reason_counts.get(code, 0) + len(set(packet['entry_ids']) & ids)
        selections.append(dict(entry_ids=packet['entry_ids'], selection=packet.get('selection', {}),
            matched_doc_ids=packet.get('matched_doc_ids', []), reason_codes=reasons,
            delivered_sections=[dict(doc_id=h['doc_id'], section_name=h['section_name'], page_no=h.get('page_no'),
                card_revision=h.get('card_revision'), source_version=h.get('source_version'),
                complete=h.get('section_complete', False)) for h in sent]))
    return dict(status='checked', drug_total=len(ids), matched_label=len(matched), dosage_delivered=len(dosage),
        no_label=len(no_label - matched), budget_not_delivered=len(budget_missing),
        lookup_unknown=len(unknown - matched - no_label), dosage_partial=len(partial),
        expected_complete=expected_complete,
        count_unit='medication_entry', advisory_only=True, product_selections=selections, reason_counts=reason_counts)
