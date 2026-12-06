"""Literal comparison of already-authorized results and their original sources."""
from itertools import groupby

from app.services import authoring_review_facts as facts
from app.services.skill_reference_scope_service import digest


def writing_body(item):
    claims = item.get('claims') or ()
    if not claims:
        return item['value']
    return '\n'.join(''.join(claim.get('body', claim['text']) for claim in paragraph)
                     for _, paragraph in groupby(claims, key=lambda claim: claim['unit_id']))


def original_sources(basis):
    originals = set()
    for source in basis:
        quote = source.get('quote', '')
        if quote.strip():
            locator = source.get('locator') or {}
            page = source.get('page_no') or source.get('page') or locator.get('page_no') or locator.get('page')
            originals.add((str(page) if page is not None else None, quote))
    return frozenset(originals)


def result_signature(item):
    if item is None:
        return None
    value = writing_body(item) if item.get('writing') else item.get('_comparison_text', item['value'])
    return value.strip(), original_sources(item.get('_row_basis', item['basis']))


def _choice_key(item):
    # Compare what the author saw (text, page and original quote), not run-local reference numbers.
    signature = result_signature(item)
    return None if signature is None else [signature[0], sorted(signature[1], key=lambda pair: (pair[0] or '', pair[1]))]


def _choice_digest(key, origin, before, later, after_items, extra, extra_items):
    """Bind an author's choice to the results shown so far and to the latest comparable one.

    A repeat with the same result keeps the choice; a later run that goes back to an older result does not.
    """
    trials = sorted(zip((*later, *extra), (*after_items, *extra_items)), key=lambda pair: pair[0]['sequence'])
    seen = sorted({digest(_choice_key(result)) for _, result in trials})
    latest = _choice_key(trials[-1][1]) if trials else None
    return digest([key, origin['run_id'] if origin else None, _choice_key(before), seen, latest])


def _column(attempt, item, versions, anchor=None):
    result = facts.public_result(item)
    column = dict(run_id=attempt['run_id'], version_number=versions[attempt['version_id']],
                  trial_number=attempt['sequence'] + 1, trial_purpose=attempt['purpose'], result=result)
    if anchor and item and item.get('writing'):
        if attempt['run_id'] == anchor['run_id']:
            column['matched_unit_id'] = anchor['unit_id']
        else:
            matches = [part['unit_id'] for part in item['paragraphs'] if digest(writing_body(part)) == anchor['body_hash']]
            if anchor['unique'] and len(matches) == 1:
                column['matched_unit_id'] = matches[0]
            else:
                column['section_fallback'] = True
    return column


def compare_columns(key, scope, origin, later, extra, projected, versions, *, anchor=None):
    """Compare matched items. Keep different completed reruns even if the latest went back to the original."""
    def item(attempt):
        result = projected(attempt).get(scope)
        if result and result.get('delivered') is False and not result['value']:
            return None
        return result

    before = item(origin) if origin else None
    after_items, extra_items = [item(attempt) for attempt in later], [item(attempt) for attempt in extra]
    if before and not before.get('pairable', True):
        # Only rows paired across both trials can stand beside an otherwise unpairable item.
        after_items = [result if result and result.get('_aligned') else None for result in after_items]
        extra_items = [result if result and result.get('_aligned') else None for result in extra_items]
    old = result_signature(before)
    compared = [result_signature(result) for result in (*after_items, *extra_items)]
    paired = [signature for signature in compared if signature is not None]
    result_changed = bool(old is not None and any(value != old[0] for value, _ in paired))
    source_changed = bool(old is not None and any(sources != old[1] for _, sources in paired))
    pairing_changed = any((signature is None) != (old is None) for signature in compared)
    seen = {result_signature(result) for result in after_items}
    other_runs = []
    for attempt, result, signature in zip(extra, extra_items, compared[len(after_items):]):
        if signature not in seen:
            seen.add(signature)
            other_runs.append(_column(attempt, result, versions, anchor))
    runs = [_column(attempt, result, versions, anchor) for attempt, result in zip(later, after_items)]
    before_column = _column(origin, before, versions, anchor) if before else None
    evidence_columns = [*runs, *other_runs]
    evidence_columns.sort(key=lambda column: column['trial_number'])
    first = before or next((result for result in (*after_items, *extra_items) if result), {})
    row_key = first.get('_row_key')
    mixed = bool(row_key and any(result and result.get('basis_scope') == 'row'
                  for result in (before, *after_items, *extra_items)))
    row = dict(key=key, label=first.get('label', key), before=before_column, runs=runs, other_runs=other_runs,
               result_changed=result_changed, source_changed=source_changed, pairing_changed=pairing_changed,
               row_source_changed=bool(row_key and source_changed),
               row_sources_unbound=mixed,
               **({'paired_by_order': True} if any(result and result.get('paired_by_order')
                                                   for result in (*after_items, *extra_items)) else {}),
               evidence_digest=_choice_digest(key, origin, before, later, after_items, extra, extra_items))
    return row, row_key
