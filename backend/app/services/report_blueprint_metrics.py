"""Deterministic grouping of authorized ledger entries and source rows."""
from collections import defaultdict
from itertools import product

from app.services.result_display import STATUS_LABELS as LABELS, status_labels

LEDGER_FIELDS = {'check': '检查项', 'status': '结论'}
MISSING = '未记录'
UNLOCATED = '未定位'
MEASURE_LABELS = {'count': '数量', 'ratio': '占比', 'automatic': '自动结论率'}
OUTSIDE = {'out_of_scope', 'not_applicable'}
AUTOMATIC = {'issue', 'no_concern'}


def source_field(source, key):
    return f'{source}:{key}'


def relation(field):
    return field.partition(':')[0] if field not in LEDGER_FIELDS else None


def uses_ledger(query, fields, checks, statuses):
    return (query.unit == 'item' or 'ratio' in query.measures or 'automatic' in query.measures
            or bool(set(fields).intersection(LEDGER_FIELDS) or checks or statuses))


def validate_query(query, fields, checks, members=(), *, selected_checks=(), selected_statuses=(), choices=None):
    selections = [*query.group_by, *query.filters, *query.numerator, *query.denominator]
    names = {entry.field for entry in selections}
    if names - LEDGER_FIELDS.keys() - fields.keys():
        raise ValueError('有分组或筛选字段在本材料中不可用，请重新选择。')
    if len({relation(field) for field in names if relation(field)}) > 1:
        raise ValueError('选出的字段来自不同资料行，无法确认对应关系，请选择同一类资料的字段。')
    for entry in [*query.filters, *query.numerator, *query.denominator]:
        allowed = set(checks) if entry.field == 'check' else set(LABELS) if entry.field == 'status' else None
        if allowed is None and choices is not None:
            allowed = choices.get(entry.field, set())
        if allowed is not None and set(entry.values) - allowed:
            raise ValueError('筛选中有已移除的检查项或结论，请重新选择。')
    if any(group.split and group.field in LEDGER_FIELDS for group in query.group_by):
        raise ValueError('检查项和结论不能拆分。')
    origin = next((relation(field) for field in names if relation(field)), None)
    if origin and uses_ledger(query, names, selected_checks, selected_statuses):
        ledger_filters = [entry for entry in query.filters if entry.field in LEDGER_FIELDS]
        for member in members:
            rows = member['sources'].get(origin, [])
            for entry in member['entries']:
                if (selected_checks and entry['check'] not in selected_checks or
                        selected_statuses and entry['status'] not in selected_statuses or
                        not matches(entry, ledger_filters)):
                    continue
                if not linked_rows(entry, rows):
                    raise ValueError('有些检查结果无法对应到原始资料的某一行，请改选能对应的字段。')


def linked_rows(entry, rows):
    identity = None if entry.get('links_only') else entry.get('row')
    identities = {identity, *entry.get('links', ())} - {None}
    return [row for row in rows if row.get('scope') == 'member' or identities.intersection(row.get('identities', ()))]


def field_choices(snapshot):
    choices = [{'key': 'status', 'title': LEDGER_FIELDS['status'],
                'values': [{'key': key, 'title': title} for key, title in snapshot.labels.items()]},
               {'key': 'check', 'title': LEDGER_FIELDS['check'],
                'values': [{'key': key, 'title': title} for key, title in snapshot.checks.items()]}]
    observed = defaultdict(set)
    for member in snapshot.members:
        for rows in member['sources'].values():
            for row in rows:
                for key, value in row['fields'].items():
                    if len(observed[key]) < 100:
                        observed[key].add(value_text(value))
    for key, title in snapshot.fields.items():
        choices.append(dict(key=key, title=title,
                            values=[dict(key=value, title=value) for value in sorted(observed[key]) if len(value) <= 120]))
    return choices


def value_text(value):
    return str(value).strip() if isinstance(value, (str, int, float)) and str(value).strip() else MISSING


def matches(values, filters):
    return all(value_text(values.get(entry.field)) in entry.values for entry in filters)


def rows_for(member, origin, check_ids, statuses, *, object_unit):
    entries = [entry for entry in member['entries'] if
               (not check_ids or entry['check'] in check_ids) and (not statuses or entry['status'] in statuses)]
    if not entries and (check_ids or statuses):
        return
    rows = member['sources'].get(origin, [])
    if not origin:
        for entry in entries:
            yield entry, {}
    else:
        for entry in entries:
            for row in linked_rows(entry, rows) or [{}]:
                yield entry, row.get('fields')
    if object_unit and not entries:
        for row in rows or [{}]:
            yield {}, row.get('fields', {})


def automatic_rate(entries, unknown=0):
    entries = [entry for entry in entries if entry['status'] not in OUTSIDE]
    count = sum(entry['status'] in AUTOMATIC for entry in entries)
    value = percentage(count, len(entries))
    if unknown:
        value += f'（另有 {unknown} 份应查范围待核对）'
    return value


def percentage(count, denominator):
    return f'{count / denominator:.1%}（{count}/{denominator}）' if denominator else '—（分母为 0）'


def metric(part, members, fields, checks, *, labels=None):
    query = part.query
    names = [entry.field for entry in [*query.group_by, *query.filters, *query.numerator, *query.denominator]]
    origin = next((relation(field) for field in names if relation(field)), None)
    groups = defaultdict(list)
    object_unit = query.unit == 'object'
    source_objects = origin and not uses_ledger(query, names, part.check_ids, part.statuses)
    split = any(group.split for group in query.group_by)
    ledger_filters = [item for item in query.filters if not relation(item.field)]
    has_source_filter = len(ledger_filters) != len(query.filters)
    unlocated_filtered = set()

    for member in members:
        # Source-only counts may count the same member in different source groups.
        # Ledger statistics bind source fields through a proven row identity.
        candidates = rows_for(member, origin, part.check_ids, part.statuses, object_unit=object_unit)
        if source_objects:
            entries = member['entries'] or [{}]
            candidates = ((entry, row.get('fields', {})) for row in member['sources'].get(origin, []) or [{}] for entry in entries)
        for entry, source in candidates:
            unlocated = source is None
            values = {**(source or {}), **entry}
            # Without a proven row, there is no evidence for a source filter.
            if unlocated and has_source_filter:
                if matches(values, ledger_filters):
                    unlocated_filtered.add((member['id'], entry['id']))
                continue
            if not matches(values, query.filters):
                continue
            if unlocated:
                values.update({name: UNLOCATED for name in names if relation(name)})
            axes = []
            for group in query.group_by:
                value = value_text(values.get(group.field))
                pieces = value.split(group.split) if group.split else [value]
                axes.append(list(dict.fromkeys(value_text(piece) for piece in pieces)))
            for key in product(*axes):
                groups[key].append(((member['id'], entry.get('id')), values))

    if not query.group_by:
        groups.setdefault((), [])
    labels = status_labels(labels, part.labels)
    output = []
    eligible_objects = set()
    for key, joined in groups.items():
        eligible = [(pair, entry) for pair, entry in joined if entry.get('status')
                    and (matches(entry, query.denominator) if query.denominator
                         else entry['status'] not in OUTSIDE | {'not_checked'})]
        key_of = lambda pair: pair[0] if object_unit else pair
        denominator = {key_of(pair) for pair, _ in eligible}
        numerator = {key_of(pair) for pair, entry in eligible if matches(entry, query.numerator)}
        group_objects = {pair[0] for pair, _ in eligible}
        eligible_objects.update(group_objects)
        entries = {pair: entry for pair, entry in joined if entry.get('status')}.values()
        known = [entry for entry in entries if entry.get('status') not in OUTSIDE]
        auto = sum(entry.get('status') in AUTOMATIC for entry in known)
        count = len({key_of(pair) for pair, _ in joined})
        values = {'count': count, 'ratio': percentage(len(numerator), len(denominator)),
                  'automatic': automatic_rate(known)}
        orders = {'count': count, 'ratio': len(numerator) / len(denominator) if denominator else -1,
                  'automatic': auto / len(known) if known else -1}
        labels_key = [
            labels.get(value, value) if group.field == 'status' else
            checks.get(value, value) if group.field == 'check' else value
            for group, value in zip(query.group_by, key)
        ]
        output.append((key, labels_key + [values[measure] for measure in query.measures]
                       + ([len(group_objects)] if split else []), orders))
    output.sort(key=lambda row: row[0])
    if query.sort_by:
        output.sort(key=lambda row: row[2][query.sort_by], reverse=query.descending)
    columns = [LEDGER_FIELDS.get(entry.field) or fields.get(entry.field) or entry.field.partition(':')[2] or MISSING
               for entry in query.group_by]
    columns.extend(MEASURE_LABELS[measure] for measure in query.measures)
    if split:
        columns.append('对象数（去重）')
    note = []
    unknown = sum(bool(member['unknown']) for member in members)
    if unknown:
        note.append(f'另有 {unknown} 份应查范围待核对。')
    if unlocated_filtered:
        note.append(f'未定位 {len(unlocated_filtered)} 项，无法按原始资料筛选。')
    if 'ratio' in query.measures and not query.denominator:
        note.append('占比分母排除没检查、不适用和范围外。原状态见明细。')
    if split:
        unique = len(eligible_objects)
        note.append(f'分组内按对象去重。所有分组合计 {unique} 个不同对象，同一对象可进入多个分组。')
    if query.limit and len(output) > query.limit:
        note.append(f'全部 {len(output)} 组，按所选顺序显示前 {query.limit} 组。占比按截取前的数据计算。')
    return dict(columns=columns, rows=[row[1] for row in output[:query.limit]], note=' '.join(note),
                group_columns=len(query.group_by))
