"""Character budgets for model-facing catalog responses (Chat keeps its view).

Measure the same ensure_ascii=False JSON used by the tool runtime. Reserve room
for its small transport envelope. Oversize individual values are losslessly
split into explicitly labelled JSON fragments, never clipped.
"""
import json
from contextvars import ContextVar

BUDGETS = {'patient_record_overview': 4000, 'prepare_record_materials': 8000, **{name: 8000 for name in (
    'patient_record_list_records', 'patient_record_medication_list',
    'patient_record_search', 'patient_record_read_original', 'patient_record_qa')}}
ENVELOPE_RESERVE = 700
REPEATED_RESULT_NOTICE = (' 本调用与本次运行此前的一次调用完全相同，结果没有变化；直接使用已返回的结果继续或提交报告，'
                          '不要重复同一调用。')
OUTPUT_LIMITS = ContextVar('patient_record_output_limits', default={})


def budget_for(name):
    return OUTPUT_LIMITS.get().get(name, BUDGETS[name])


def encoded(value):
    return json.dumps(value, ensure_ascii=False)


def size(value):
    return len(encoded(value))


def fragments(value, index, limit):
    raw = encoded(value)
    # Quotes, newlines and backslashes can double in the enclosing JSON string.
    width = max(1, (limit - 250) // 2)
    pieces = [raw[i:i + width] for i in range(0, len(raw), width)]
    return [dict(kind='json_fragment', item_index=index, fragment_index=i,
                 fragment_count=len(pieces), json_fragment=piece)
            for i, piece in enumerate(pieces)]


def paginate(name, items, metadata, cursor=0, page_size=200):
    limit = budget_for(name) - ENVELOPE_RESERVE
    metadata = dict(metadata)
    stream = []
    if size(metadata) > limit // 2:
        stream.extend(dict(part, kind='metadata_fragment')
                      for part in fragments(metadata, -1, limit // 2))
        metadata = {'metadata_paged': True}
    overhead = size(metadata) + 250
    for index, item in enumerate(items):
        stream.extend([item] if size(item) + overhead < limit else
                      fragments(item, index, limit - overhead))
    pages = []; start = 0
    while start < len(stream):
        end = start
        while end < len(stream) and end - start < page_size:
            if size({**metadata, 'items': stream[start:end + 1]}) + 250 > limit:
                break
            end += 1
        if end == start:
            raise ValueError('PATIENT_RECORD_OUTPUT_ITEM_TOO_LARGE')
        pages.append((start, end)); start = end
    pages = pages or [(0, 0)]
    if cursor not in {start for start, _ in pages}:
        raise ValueError('PATIENT_RECORD_CURSOR_INVALID_KEEP_FILTERS_AND_PAGE_SIZE')
    number = next(i for i, (start, _) in enumerate(pages) if start == cursor)
    start, end = pages[number]; more = number + 1 < len(pages)
    result = {**metadata, 'items': stream[start:end], 'next_cursor': end if more else None,
              'page': number + 1, 'page_count': len(pages), 'has_more': more,
              'paging_notice': f'第 {number + 1}/{len(pages)} 页，' + ('还有更多' if more else '没有更多'),
              'output_budget': budget_for(name)}
    assert size(result) <= limit
    return result


def check(name, result):
    # Also covers the outer ToolDispatchResult ok flag.
    if size({'ok': True, **result}) > budget_for(name):
        raise ValueError('PATIENT_RECORD_OUTPUT_ENVELOPE_TOO_LARGE')
    return result
