"""Compare same-material trials using explicit author checks and recorded evidence."""
from app.services.skill_reference_scope_service import digest

AUTO = {'no_concern', 'issue', 'out_of_scope'}
MANUAL = {'manual_required', 'not_checked'}
CHANGE_REASON = '结果或出处有变化，请核对。'
SHRINK_MIN_CHARS = 20
SHRINK_MIN_PERCENT = 25


def _location(source, name):
    locator = source.get('locator') or {}
    return source.get(name) or locator.get(name) or {
        'page': locator.get('page_no'), 'version_id': locator.get('document_version_id'),
        'section': locator.get('section_name') or locator.get('section_key'),
    }.get(name)


def _receipt_matches(source, entry):
    if not entry.get('ranges'):
        return False
    locator = source.get('locator') or {}
    ref = entry.get('ref')
    entry_locator = entry.get('locator') or {}
    unit = locator.get('unit_id')
    same_unit = bool(unit and unit == entry_locator.get('unit_id')
                     and _location(source, 'page') == _location(entry, 'page'))
    if not ref or not (same_unit or ref in (source.get('ref'), locator.get('unit_key'), unit)):
        return False
    for field in ('page', 'version_id', 'section'):
        left, right = _location(source, field), _location(entry, field)
        if left is not None and right is not None and left != right:
            return False
    start, end = locator.get('start'), locator.get('end')
    in_range = type(start) is int and type(end) is int and any(
        left <= start < end <= right for left, right in entry['ranges'])
    if (same_unit or start is not None or end is not None) and not in_range:
        return False
    if originals := entry.get('_originals'):
        return any(source['quote'] in original for original in originals)
    return in_range


def _verified_sources(item, basis):
    delivery = item.get('delivery') or {}
    if delivery.get('kind') == 'unavailable' or not item.get('evidence_ok'):
        return
    for source in basis:
        if source.get('quote'):
            for entry in delivery.get('entries') or ():
                if _receipt_matches(source, entry):
                    yield source, entry


def _source_check(item, allowed, location):
    entries = (item.get('delivery') or {}).get('entries') or []
    basis = item.get('basis') or []
    verified = list(_verified_sources(item, basis))
    if not verified:
        return None
    for original in allowed:
        cited = [(source, entry) for source, entry in verified if original in source['quote']]
        if not cited:
            # A missing citation is provable only when the requested original
            # was delivered and no published citation contains those words.
            delivered = any(any(original in text for text in entry.get('_originals', ()))
                            and all(_location(entry, name) == value for name, value in location.items())
                            for entry in entries)
            if delivered and not any(original in source['quote'] for source in basis if source.get('quote')):
                return False
            return None
        matches = [(source, entry) for source, entry in cited
                   if all(_location(entry, name) == value for name, value in location.items())]
        if not matches:
            return None
        # Multiple physical places for the same words require an author
        # locator or a unique, located citation to resolve the intended place.
        places = {digest([source.get('locator') or entry.get('locator'), entry.get('ref')])
                  for source, entry in matches}
        competing = [entry for entry in entries
                     if any(original in text for text in entry.get('_originals', ()))
                     and all(_location(entry, name) in (None, value) for name, value in location.items())]
        occurrences = {digest([entry.get('ref'), entry.get('locator'), ranges])
                       for entry in competing for ranges in entry['ranges']}
        repeated = any(text.count(original) > 1 for entry in competing for text in entry['_originals'])
        if len(places) != 1 or len(occurrences) > 1 or repeated:
            return None
    return True


def _content_check(item, expected):
    if not item or not item.get('delivered') or not item.get('stable', True):
        return None
    value = item['value']
    required = expected.get('contains') or []
    excluded = expected.get('excludes') or []
    if required or excluded:
        return all(text in value for text in required) and not any(text in value for text in excluded)
    return None


def _checks(item, expected):
    if not item or not item.get('delivered') or not item.get('stable', True):
        return None
    required = expected.get('contains') or []
    allowed = expected.get('allowed_sources') or []
    content = _content_check(item, expected)
    if content is None and not allowed:
        return None
    if content is False:
        return False
    if item.get('status') in MANUAL:
        return False
    delivery = item.get('delivery') or {}
    location = {key: value for key, value in (expected.get('source_location') or {}).items() if value is not None}
    if expected.get('coverage_reviewed') and not allowed:
        # Only the adapter can establish complete delivery.
        if content and delivery.get('complete') and delivery.get('kind') != 'unavailable' and any(
                entry.get('ranges') and all(_location(entry, name) == value for name, value in location.items())
                for entry in delivery.get('entries') or ()):
            return True
        return None
    if not allowed:
        return None
    verdict = _source_check(item, allowed, location)
    if verdict is not True:
        return verdict
    if required and item.get('claims'):
        for text in required:
            claims = [claim for claim in item['claims'] if text in claim['text']]
            if not claims:
                return None
            for claim in claims:
                checks = [_source_check(dict(item, basis=claim['basis']), [source], location)
                          for source in allowed]
                if True not in checks:
                    return False if all(check is False for check in checks) else None
    return True


def _confirmed_regression(before, after):
    if not before or not after or not before.get('delivered') or not after.get('delivered'):
        return None
    if not before.get('stable', True) or not after.get('stable', True):
        return None
    if before.get('status') in AUTO and after.get('status') in MANUAL:
        return '上次给出了自动结论，这次需要人工核对。'
    return None


def _signature(item):
    value = writing_body(item) if item.get('writing') else item['value']
    return (item.get('status'), value,
            {(source['key'], source['quote']) for source in item.get('basis', ())})


def _citation_roles(item):
    roles = []
    for source in item.get('basis') or ():
        matched = {entry.get('_fragment_role') for _, entry in _verified_sources(item, (source,))}
        roles.append(matched.pop() if len(matched) == 1 else None)
    return roles


def _heading_change(before, runs):
    old_roles = set(_citation_roles(before))
    if old_roles - {'heading'} and all(set(_citation_roles(item)) == {'heading'} for item in runs):
        return 'regression' if 'body' in old_roles else 'changed'
    return None


def writing_body(item):
    return ''.join(claim['body'] for claim in item['claims']) if item['claims'] else item['value']


def _compact_text(text):
    return ''.join(text.split())


def _writing_loss(before, runs):
    if len(runs) < 2 or not all(item.get('writing') for item in (before, *runs)):
        return None
    previous = _compact_text(writing_body(before))
    current = [_compact_text(writing_body(item)) for item in runs]
    shortened = all(
        (delta := len(previous) - len(text)) >= SHRINK_MIN_CHARS
        and 100 * delta >= SHRINK_MIN_PERCENT * len(previous) for text in current)
    lost = list(dict.fromkeys(claim['body'].strip() for claim in before['claims']
        if (sentence := _compact_text(claim['body']))
        and all(sentence not in text for text in current)
        and next(_verified_sources(before, claim['basis']), None)))
    if not shortened and not lost:
        return None
    reason = '两次试用都少了原先有出处的句子，请核对。' if lost else '两次试用的正文都明显缩短，请核对。'
    return dict(verdict='changed', reason=reason, lost_sentences=lost)


def compare_item(before, runs, *, expected=None, material_changed=False, complete=True):
    runs = list(runs)
    expected = expected or {}
    if material_changed or not runs:
        return dict(verdict='insufficient', reason='材料或试用记录对不上，无法核对。')
    checks = [_checks(after, expected) for after in runs]
    old = _checks(before, expected)
    aligned = all(item and item.get('delivered') and item.get('stable', True) for item in (before, *runs))
    loss = _writing_loss(before, runs) if aligned else None
    loss_detail = {'lost_sentences': loss['lost_sentences']} if loss else {}
    heading_change = _heading_change(before, runs) if aligned else None
    if heading_change == 'regression':
        return dict(verdict='regression', reason='出处从正文退到只挂标题。', manual=True,
                    citation_downgrade=True, **loss_detail)
    regression = next((reason for after in runs if (reason := _confirmed_regression(before, after))), None)
    if not regression and old is True and any(check is False for check in checks):
        regression = '上次符合已保存的期望和出处，这次的内容或出处退步。'
    missing = [index for index, after in enumerate(runs, 1) if after is not None and not after.get('delivered')]
    if regression:
        return dict(verdict='regression', reason=regression, manual=True, missing_runs=missing, **loss_detail)
    if missing:
        return dict(verdict='undelivered', reason='有一次没有交付这一项，证据不足。', missing_runs=missing,
                    manual=bool(expected.get('target')))
    if any(after is None for after in runs) or (before is None and expected.get('target')):
        return dict(verdict='insufficient', reason='有一次缺少可对齐的项，证据不足。',
                    manual=bool(expected.get('target')))
    if expected.get('target') and False in checks:
        return dict(verdict='unfixed', reason='复试结果仍未达到你写下的期望或出处要求。', manual=True, **loss_detail)
    if loss:
        return loss
    if len(runs) < 2 and (expected.get('target') or all(before and _signature(after) == _signature(before)
                                                      for after in runs)):
        return dict(verdict='insufficient', reason='请用同一份材料再试一次。')
    if heading_change == 'changed':
        return dict(verdict='changed', reason=CHANGE_REASON)
    if complete and old is False and expected.get('target') and all(check is True for check in checks):
        return dict(verdict='fixed', reason='两次结果都达到你保存的期望和出处要求。')
    if len(runs) >= 2 and all(check is True for check in checks) and old is True:
        return dict(verdict='kept', reason='两次都保住了已核对的结果和出处。')
    if expected.get('contains') or expected.get('allowed_sources') or expected.get('target'):
        return dict(verdict='insufficient', reason='现有记录不足以核对本项的内容或依据。',
                    manual=bool(expected.get('target')))
    if not before or not all(item.get('stable', True) and item.get('evidence_ok') for item in (before, *runs)):
        return dict(verdict='insufficient', reason='没有可对齐的结果或逐字出处。')
    if all(_signature(after) == _signature(before) for after in runs):
        return dict(verdict='kept', reason='结果与逐字出处都保持。')
    return dict(verdict='changed', reason=CHANGE_REASON)


def compare(before, runs, expected, *, complete, material_changed=False, other_runs=()):
    keys = dict.fromkeys([*expected, *before, *(key for run in runs for key in run)])
    all_keys = dict.fromkeys([*keys, *(key for run in other_runs for key in run)])
    rows = []
    additional_changes = {}
    for key in all_keys:
        left = before.get(key)
        right = [run.get(key) for run in runs]
        other = [run.get(key) for run in other_runs]
        entry = expected.get(key) or {}
        label = entry.get('label') or next((item['label'] for item in [*right, left, *other] if item), '漏项')
        evidence = dict(key=key, label=label, target=bool(entry.get('target')),
                        before=_public(left), runs=[_public(item) for item in right])
        outcome = {}
        if key in keys:
            outcome = compare_item(left, right, expected=entry, material_changed=material_changed, complete=complete)
            rows.append(dict(evidence, **outcome))
        if other_runs:
            signatures = [_signature(item) for item in right if item and item.get('delivered')]
            different = [_public(item) for item in other if item and item.get('delivered')
                         and item.get('stable', True) and _signature(item) not in signatures]
            if different:
                change = outcome if outcome.get('verdict') == 'changed' else dict(verdict='changed', reason=CHANGE_REASON)
                additional_changes[key] = dict(evidence, **change, runs=[*evidence['runs'], *different])
    return dict(rows=rows, complete=complete, run_count=len(runs), additional_changes=additional_changes)


def _public(item):
    if not item:
        return None
    internal = {'claims', 'unit_deliveries', 'paragraphs', 'scope', 'unit_ids', 'writing'}
    public = {key: value for key, value in item.items() if key not in internal and not key.startswith('_')}
    if '_display_basis' in item:
        public['basis'] = item['_display_basis']
    if item.get('writing'):
        basis = []
        for source in item['basis']:
            refs = {entry['ref'] for _, entry in _verified_sources(item, (source,))}
            basis.append(dict(source, material_ref=refs.pop()) if len(refs) == 1 else source)
        public['basis'] = basis
    if delivery := public.get('delivery'):
        public['delivery'] = dict(delivery, entries=[
            {key: value for key, value in entry.items() if not key.startswith('_')} for entry in delivery['entries']])
    return public


def _selected_paragraph(section, expectation, *, original):
    if not section.get('delivered'):
        return section
    paragraphs = section.get('paragraphs') or []
    selectors = expectation.get('match') or []
    anchor = expectation['paragraph']
    if original:
        matches = [part for part in paragraphs if part['unit_id'] == anchor['unit_id']]
    elif selectors:
        matches = [part for part in paragraphs if any(all(text in claim['text'] for text in selectors)
                   for claim in part['claims'])]
    elif 'body_hash' in anchor:
        matches = [part for part in paragraphs if digest(writing_body(part)) == anchor['body_hash']]
    else:
        matches = [part for part in paragraphs if digest(part['value']) == anchor['text_hash']]
    if len(matches) != 1:
        return None
    part = matches[0]
    if not selectors:
        return part if anchor.get('unique') else None
    claims = [claim for claim in part['claims'] if all(text in claim['text'] for text in selectors)]
    if len(claims) != 1:
        return None
    claim = claims[0]
    return dict(part, claims=claims, value=claim['text'], basis=claim['basis'],
                evidence_ok=bool(claim['basis']))


def with_expectations(items, expected, *, run_id=None):
    result = dict(items)
    for stable_key, expectation in expected.items():
        scope = expectation.get('scope') or stable_key
        if scope == stable_key or not (item := items.get(scope)):
            continue
        if 'paragraphs' in item and expectation.get('target') and not expectation.get('paragraph'):
            # Section-only feedback saved without a selected paragraph cannot
            # certify that any particular paragraph was repaired.
            result[stable_key] = item if not item.get('delivered') else None
        elif expectation.get('paragraph'):
            original = run_id is not None and run_id == expectation.get('run_id')
            result[stable_key] = _selected_paragraph(item, expectation, original=original)
        else:
            result[stable_key] = item
    return result


def expectation_key(scope, run_id, mark_id):
    return 'expected:' + digest([scope, run_id, mark_id])
