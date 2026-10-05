"""L7 label statistics: expected drug entries vs actual confirmed deliveries."""
from app.services.material_blocks.label_sections import DOSE


def summarize(expected, candidates, delivered, omissions, expected_complete=True):
    ids = set(expected)
    matched, dosage, budget_missing, no_label, unknown, partial = set(), set(), set(), set(), set(), set()
    for packet in candidates:
        entries = set(packet['entry_ids']) & ids
        if packet.get('matched_doc_ids'):
            matched.update(entries)
        elif 'label_not_found' in packet.get('reason_codes', []):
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
    return dict(status='checked', drug_total=len(ids), matched_label=len(matched), dosage_delivered=len(dosage),
        no_label=len(no_label - matched), budget_not_delivered=len(budget_missing),
        lookup_unknown=len(unknown - matched - no_label), dosage_partial=len(partial),
        expected_complete=expected_complete,
        count_unit='medication_entry', advisory_only=True)
