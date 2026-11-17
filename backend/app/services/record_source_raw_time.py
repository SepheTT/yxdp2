"""Bind declared record-title timestamps to exact same-detail intervals."""
from datetime import datetime
import re


_TITLE = re.compile(r'(?m)^[ \t#]*(?P<value>(?P<year>[0-9]{4})-'
    r'(?P<month>[0-9]{2})-(?P<day>[0-9]{2})[ \t]*'
    r'(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2}))(?P<title>[^\r\n]*)')


def validate_recorded_time(policy):
    """The finite source-layout declaration grants no cross-detail authority."""
    if not (isinstance(policy, dict) and set(policy) == {
            'mode', 'format', 'allow_empty_title', 'title_suffixes'}
            and policy['mode'] == 'same_detail_line_timestamp'
            and policy['format'] == 'iso_ymd_hm'
            and type(policy['allow_empty_title']) is bool
            and isinstance(policy['title_suffixes'], list)
            and all(isinstance(value, str) and value.strip() == value and value
                and '\n' not in value and '\r' not in value
                for value in policy['title_suffixes'])
            and len(policy['title_suffixes']) == len(set(policy['title_suffixes']))
            and (policy['allow_empty_title'] or policy['title_suffixes'])):
        raise ValueError('raw_source_recorded_time_invalid')
    return policy


def bind_recorded_time(text, physical_ranges, policy=None):
    """Return original time and its span only for one proved record interval.

    Invalid-calendar titles still close the preceding record. No visit date,
    directory category, adjacent detail, or body event date is consulted.
    """
    if policy is None:
        return None
    validate_recorded_time(policy)
    result = dict(value=None, role='recorded_time_raw', source_ranges=[],
        gap='raw_time_no_bound_owner')
    if not isinstance(text, str) or not isinstance(physical_ranges, (list, tuple)):
        raise ValueError('raw_source_recorded_time_ranges_invalid')
    for pair in physical_ranges:
        if not (isinstance(pair, (list, tuple)) and len(pair) == 2
                and all(type(value) is int for value in pair)
                and 0 <= pair[0] < pair[1] <= len(text)):
            raise ValueError('raw_source_recorded_time_ranges_invalid')
    titles = []
    for match in _TITLE.finditer(text):
        tail = match['title']
        if tail.strip():
            if not tail[0].isspace() or not any(
                    tail.rstrip().endswith(value) for value in policy['title_suffixes']):
                continue
        elif not policy['allow_empty_title']:
            continue
        valid = True
        try:
            datetime(*(int(match[key]) for key in ('year', 'month', 'day', 'hour', 'minute')))
        except ValueError:
            valid = False
        titles.append(dict(start=match.start(), span=list(match.span('value')),
            value=match['value'], valid=valid))
    if not physical_ranges or not titles:
        return result
    owner_indexes = set()
    for lo, hi in physical_ranges:
        prior = [index for index, title in enumerate(titles) if title['start'] <= lo]
        if not prior:
            owner_indexes.add(None)
            continue
        index = prior[-1]
        end = titles[index + 1]['start'] if index + 1 < len(titles) else len(text)
        if hi > end:
            result['gap'] = 'raw_time_crosses_record_boundaries'
            return result
        owner_indexes.add(index)
    if len(owner_indexes) > 1:
        result['gap'] = 'raw_time_crosses_record_boundaries'
    elif None in owner_indexes:
        result['gap'] = 'raw_time_before_first_record'
    else:
        title = titles[next(iter(owner_indexes))]
        if title['valid']:
            result.update(value=title['value'], source_ranges=[title['span']], gap=None)
        else:
            result['gap'] = 'raw_time_invalid_calendar'
    return result
