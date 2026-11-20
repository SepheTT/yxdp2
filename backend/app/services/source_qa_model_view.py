"""Source QA-only projection. Verified/persisted authorities are never mutated."""
from copy import deepcopy

from app.services.document_evidence_status_service import POLICY

VERSION_V1 = "source-qa-model-view/v1"
# v2 also drops navigation handles the model never uses (unit_ref, locator) and
# states document/section/recognition context only where it changes, so a whole
# small document fits the model input instead of repeating ~650 bytes per unit.
VERSION_V2 = "source-qa-model-view/v2"
# v3 also states a table's captions, header context and relation status once
# per run of consecutive rows (a whole-document read delivers tables in order).
VERSION_V3 = "source-qa-model-view/v3"
# v4 only replaces whole-read tables; ordinary Top-K retains the v3 shape.
VERSION_V4 = "source-qa-model-view/v4"
# v5 presents hydrated physical columns for both whole reads and Top-K rows.
VERSION = "source-qa-model-view/v5"
VERSIONS = {VERSION_V1, VERSION_V2, VERSION_V3, VERSION_V4, VERSION}
CARRIED = ("document_title", "section", "evidence_role", "evidence_recognition")
LAYOUT_NOTE = "来源按阅读顺序排列；document_title、section、evidence_role、evidence_recognition 只在与上一条不同时给出，未给出的沿用上一条；为 null 表示从这一条起不再适用。"
TABLE_LAYOUT_NOTE = "同一张表连续的行，table_semantics 里只给出本行（target_row）时，表题、表头和关系说明沿用上一行。"


def without_internal_identity(value):
    if isinstance(value, list):
        return [without_internal_identity(v) for v in value]
    if not isinstance(value, dict):
        return deepcopy(value)
    return {k: without_internal_identity(v) for k, v in value.items()
            if not (k.endswith(('_id', '_ids', '_hash', '_sha256')) or k in {
                'document_version', 'schema_version', 'contract_version', 'review_receipts'})}


def compact_source(source):
    from app.services.document_source_public_view import source_view

    safe = source_view(source)
    result = without_internal_identity({k: v for k, v in safe.items() if k != "recognition_policy"})
    if (source.get('table_semantics') or {}).get('relation_status') == 'row_key_conflict':
        # Original text remains available to the user in the source panel.
        # A known fused row must not supply object/condition assertions to the
        # answer model, even with a disclaimer at the end of its answer.
        result = {k:v for k,v in result.items() if k in {'source_ref','citation','document_title','page_no',
            'source_type','evidence_role','reading_status','evidence_recognition','_whole_table_key','_whole_document_context'}}
        result['text'] = '该表格多个连续编号被合成一行，不能确认对象与条件的对应关系；请核对原件后重新整理。'
        result['table_semantics'] = dict(relation_status='row_key_conflict', display=dict(target_row=dict(cells=[])))
    recognition = result.get('evidence_recognition')
    if recognition is not None and (safe.get("evidence_recognition") or {}).get("empty_cell_ids"):
        recognition["empty_cell_count"] = len(safe["evidence_recognition"]["empty_cell_ids"])
    return result


def _table_context(semantics):
    """Everything about a table row except the row itself."""
    display = {k: v for k, v in (semantics.get('display') or {}).items() if k != 'target_row'}
    return {**{k: v for k, v in semantics.items() if k != 'display'}, 'display': display}


def carry_forward(sources, tables=False):
    """Omit per-source context equal to the previous source's (v2).

    Rows of one table arrive together; their captions, header context and
    relation status are stated on the first row and carried by the next ones.
    """
    result, previous, previous_table = [], {}, None
    for source in sources:
        item = {k: v for k, v in source.items() if k not in {'unit_ref', 'locator'}}
        semantics = item.get('table_semantics') if tables else None
        if isinstance(semantics, dict):
            context = _table_context(semantics)
            if context == previous_table:
                item['table_semantics'] = {'display': {'target_row': (semantics.get('display') or {}).get('target_row')}}
            previous_table = context
        else:
            previous_table = None
        for key in CARRIED:
            if key in item:
                if previous.get(key) == item[key]:
                    item.pop(key)
                else:
                    previous[key] = item[key]
            elif key in previous:
                # Stop carrying a value this source does not have.
                item[key] = None
                previous.pop(key)
        result.append(item)
    return result


def compact_payload(payload, system="", version=VERSION_V1):
    """Keep the exact common rule once, including when already in system."""
    result = dict(payload)
    policies = [s['recognition_policy'] for s in payload['sources'] if 'recognition_policy' in s]
    if any(p != POLICY for p in policies):
        raise ValueError('source_qa_recognition_policy_mismatch')
    sources = payload['sources']
    if version in {VERSION_V4, VERSION}:
        sources, tables, context = whole_document_tables(sources, positioned=version == VERSION)
        if tables:
            result['tables'] = tables
        if context:
            result['whole_document_context'] = without_internal_identity(context)
    result['sources'] = [compact_source(s) for s in sources]
    if version in {VERSION_V2, VERSION_V3, VERSION_V4, VERSION} and result['sources']:
        result['sources'] = carry_forward(result['sources'], tables=version in {VERSION_V3, VERSION_V4, VERSION})
        result['source_layout'] = LAYOUT_NOTE + (TABLE_LAYOUT_NOTE if version in {VERSION_V3, VERSION_V4, VERSION} else "")
        positioned = version == VERSION and any('column_paths' in t for t in result.get('tables', []))
        if version in {VERSION_V4, VERSION} and result.get('tables') and not positioned:
            result['source_layout'] += ("全文表格只表达一次：table 为 tables 中从1开始的编号；columns 是表头或无标签单元文本的去重字典，编号从1开始；"
                "cells 每项为[表头文本编号,原文值]，空表头表示无标签；unlabelled_cells 只引用原文值，不表示表头；relation 对应本表 relations。context_rows 是原表位置上下文，不证明医学归属；"
                "matrix_inheritance_not_semantically_validated 只证明合并单元继承。linked_footnotes/whole_table_footnotes 是本行可用的 notes 编号，未列出的表注不扩大本行引用范围。"
                "每行 citation 仍只引用该行的已核验原文及其绑定上下文。whole_document_context 不可独立引用。")
        if positioned:
            result['source_layout'] += (
                    "表格按 table 引用 tables 中从1开始的表号。带 column_paths 的表使用原列号：row.cells 每项为[原列号,原文值]；"
                    "blank_columns 对应的‘空’是系统空格占位，不代表否定；‘未识别’表示缺失槽位。"
                    "column_paths 每项为[原列号,完整多级表头路径]，只在本表有效；header_status 为 first_rows_candidate 时仅为首行候选，列归属不确定，禁止借用其他表头作确定结论。"
                    "header_rows 是不可独立引用的列名上下文；spans 每项为[本列号,来源行号,来源列号,跨行数,跨列数]，相同来源的重复值为同一合并格，不得相加。"
                    "无 column_paths 的旧表仍用 columns 字典：cells 为[表头编号,值]，unlabelled_cells 为无标签原文编号，均从1开始。"
                    "relation 引用本表 relations；context_rows 仅说明位置，合并继承不额外证明语义归属。表注仅按本行 linked_footnotes/whole_table_footnotes 引用 notes；"
                    "citation 范围仍是原行及已核验上下文；whole_document_context 不可独立引用。")
    result['reading_scope'] = without_internal_identity(payload['reading_scope'])
    if policies and POLICY not in system:
        result['recognition_policy'] = POLICY
    return result


def whole_document_tables(sources, *, positioned=False):
    """Deduplicate whole-read tables, plus hydrated Top-K tables in v5.

    Authority text/hash stay in the reader and publication map. This view uses
    the entire host-bound display, interning repeated labels/notes per table.
    """
    result, tables, contexts, by_table = [], [], [], {}
    row_citations = {(s.get('_model_table_key') if positioned and s.get('_table_model_view') else s.get('_whole_table_key'),
                      (s.get('table_semantics', {}).get('display', {}).get('target_row') or {}).get('row_id')): s
                     for s in sources if s.get('_whole_table_key') is not None or (positioned and s.get('_model_table_key') is not None)}
    for original in sources:
        source = deepcopy(original)
        key = source.pop('_whole_table_key', None)
        model = source.pop('_table_model_view', None)
        model_key = source.pop('_model_table_key', None)
        if positioned and (source.get('table_semantics') or {}).get('relation_status') == 'row_key_conflict':
            key = None
        # A known fused row must remain suppressed, including in v5 tables.
        if positioned and model and (source.get('table_semantics') or {}).get('relation_status') != 'row_key_conflict':
            key = model_key
            source['table_semantics']['display'] = model['display']
        else:
            model = None
        contexts.extend(source.pop('_whole_document_context', []))
        if key is None:
            result.append(source)
            continue
        if key not in by_table:
            by_table[key] = len(tables)
            tables.append({'columns': [], 'captions': [], 'notes': [], 'relations': []})
        index = by_table[key]
        table = tables[index]
        if model:
            table.pop('columns', None)
            table.update(deepcopy(model['columns']))
        semantics = source.pop('table_semantics')
        display = semantics['display']
        def intern(field, value):
            if value not in table[field]:
                table[field].append(value)
            return table[field].index(value) + 1
        def row_view(row):
            row = deepcopy(row)
            cells = row.pop('cells', [])
            if model:
                row['cells'] = cells
                return row
            row['cells'] = [[intern('columns', c.get('label', '')), c.get('value', '')] for c in cells]
            # A header's own source row refers to the same labels, never repeats them.
            if cells and all(not c.get('label') or c['label'] == c.get('value') for c in cells):
                row['unlabelled_cells'] = [intern('columns', c.get('value', '')) for c in cells]
                row.pop('cells')
            return row
        for caption in display.get('captions', []):
            intern('captions', caption)
        if display['target_row'].get('cells') and not (model and model.get('keep_raw_text')):
            source.pop('text')  # the row below is the ONLY delivery of its content
        # Empty display cells use the host's raw-row text fallback. Removing
        # that text would silently lose content not represented in the display.
        source['table'] = index + 1
        source['row'] = row_view(display['target_row'])
        relation = {k: v for k, v in semantics.items() if k != 'display'}
        relation['row_relationship'] = source['row'].pop('relationship', None)
        source['relation'] = intern('relations', relation)
        if display.get('context_rows'):
            source['context_rows'] = []
            for row in display['context_rows']:
                target = row_citations.get((key, row.get('row_id')))
                target_display = ((target.get('_table_model_view') or {}).get('display') if model else None) if target else None
                if target and ((target_display or target['table_semantics']['display'])['target_row']['cells'] == row['cells']):
                    source['context_rows'].append({'citation': target['citation'], 'relationship': row.get('relationship')})
                else:
                    source['context_rows'].append(row_view(row))
        for field in ('linked_footnotes', 'whole_table_footnotes'):
            if display.get(field):
                source[field] = [intern('notes', note) for note in display[field]]
        # Preserve future/unknown display fields rather than silently dropping them.
        extra = {k: v for k, v in display.items() if k not in {
            'schema_version', 'captions', 'target_row', 'context_rows', 'linked_footnotes', 'whole_table_footnotes'}}
        if extra:
            source['table_extra'] = extra
        result.append(source)
    # Unsupported canonical captions/notes are accounted for individually. Text
    # already present in a table is referenced, rather than sent a second time.
    for item in contexts:
        if "reference" in item:
            continue  # Targeted context has its own exact source and must not borrow another table.
        for i, table in enumerate(tables, 1):
            match = next(((field, table[field].index(item['text']) + 1)
                          for field in ('captions', 'notes') if item['text'] in table[field]), None)
            if match:
                item.pop('text')
                item.update(table=i, field=match[0], entry=match[1])
                break
    return result, tables, contexts
