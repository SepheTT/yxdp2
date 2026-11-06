"""Lossless model presentation from hydrated IR, outside citation authorities.

Never use these candidate headers to rewrite projection text, hashes or source
bindings. In particular, physical proximity is not proof of a continuation.
"""
from copy import deepcopy


def _positioned(value, *keys):
    return all(isinstance(value.get(key), int) and not isinstance(value.get(key), bool) for key in keys)


def table_view(table, row, rows, cells, context):
    """Return None when geometry is incomplete; callers keep the existing display."""
    rows = [r for r in rows if r.get('table_id') == table.get('table_id')]
    members = [c for c in cells.values() if c.get('table_id') == table.get('table_id')]
    if not (rows and _positioned(row, 'row_index') and all(_positioned(r, 'row_index') for r in rows)
            and all(_positioned(c, 'row_index', 'column_index') for c in members)):
        return None
    rows = sorted(rows, key=lambda r: r['row_index'])
    width = max([table.get('column_count') or 0] + [
        c['column_index'] + (c.get('colspan') or 1) - 1 for c in members])
    # Expand only recorded spans, never compact nonempty values to the left.
    positions = {}
    for cell in members:
        for ri in range(cell['row_index'], cell['row_index'] + (cell.get('rowspan') or 1)):
            for ci in range(cell['column_index'], cell['column_index'] + (cell.get('colspan') or 1)):
                positions[ri, ci] = cell

    def row_view(source_row):
        ri = source_row['row_index']
        result = {'row_id': source_row['row_id'], 'row_index': ri, 'cells': []}
        blanks, spans = [], []
        for ci in range(1, width + 1):
            cell = positions.get((ri, ci))
            if cell is None:
                result['cells'].append([ci, '未识别'])
                continue
            value = str(cell.get('text') or '')
            if not value.strip():
                if cell.get('cell_value_state') == 'parse_unknown':
                    value = '未识别'
                else:
                    value = '空'
                    blanks.append(ci)
            result['cells'].append([ci, value])
            rowspan, colspan = cell.get('rowspan') or 1, cell.get('colspan') or 1
            if rowspan > 1 or colspan > 1:
                spans.append([ci, cell['row_index'], cell['column_index'], rowspan, colspan])
        if blanks:
            result['blank_columns'] = blanks
        if spans:
            result['spans'] = spans
        return result

    explicit = set(table.get('header_rows_json') or []) | {
        r['row_index'] for r in rows if r.get('is_header')}
    if not explicit:
        # A row-key <th> among body values is not a column-header row.
        for source_row in rows:
            nonempty = [c for c in members if c['row_index'] == source_row['row_index']
                        and str(c.get('text') or '').strip()]
            if not nonempty or not all(c.get('is_header') for c in nonempty):
                break
            explicit.add(source_row['row_index'])
    first = rows[0]['row_index']
    # When OCR did not mark headers, expose the first row and the rows under
    # its vertical merges as candidates. This is geometry, not header detection.
    end = max([first] + [c['row_index'] + (c.get('rowspan') or 1) - 1
                        for c in members if c['row_index'] == first])
    header_rows = explicit or set(range(first, end + 1))
    has_bound_headers = any(
        (h.get('text') and h.get('axis', 'column') == 'column') if isinstance(h, dict) else bool(h)
        for cell in members for h in cell.get('header_path_json') or [])
    paths = []
    bound_paths = False
    for ci in range(1, width + 1):
        path = []
        # Existing IR header paths may include row keys; those are not columns.
        for cell in members:
            if not cell['column_index'] <= ci < cell['column_index'] + (cell.get('colspan') or 1):
                continue
            labels = [h.get('text', '') if isinstance(h, dict) else str(h)
                      for h in cell.get('header_path_json') or []
                      if not isinstance(h, dict) or h.get('axis', 'column') == 'column']
            # Header cells themselves often carry only their parent path.
            # Prefer the complete path on a data cell over that partial path.
            if labels and len(labels) > len(path):
                path = labels
                bound_paths = True
        if not path and (explicit or not has_bound_headers):
            seen = set()
            for ri in sorted(header_rows):
                cell = positions.get((ri, ci))
                origin = (cell['row_index'], cell['column_index']) if cell else None
                if cell and origin not in seen:
                    seen.add(origin)
                    if str(cell.get('text') or '').strip():
                        path.append(cell['text'])
        paths.append([ci, path])
    known = bool(explicit or bound_paths)
    columns = {
        'column_count': width,
        'column_paths': paths,
        'header_status': 'bound_headers' if known else 'first_rows_candidate',
        'header_notice': ('列名来自本表已绑定的表头路径。' if known else
                          '列名未知；列名候选来自同表第一行及其合并覆盖行。列归属不确定，不得借用其他表头作确定结论。'),
        'header_rows': [{k: v for k, v in row_view(r).items() if k != 'row_id'}
                        for r in rows if r['row_index'] in header_rows],
        'header_context_citable': False,
        'continuation': ('projection_bound' if table.get('_continuation_source_table_id')
                         else 'unconfirmed_do_not_borrow_headers'),
    }
    if any(not path for _, path in paths):
        columns['header_notice'] += ' 未给出路径的列名未知。'
    by_id = {r['row_id']: r for r in rows}
    display = deepcopy(context['display'])
    display['target_row'] = {**row_view(row),
        'relationship': display['target_row'].get('relationship')}
    display['context_rows'] = [{**row_view(by_id[r['row_id']]),
        'relationship': r.get('relationship')} for r in display.get('context_rows', [])]
    return {'columns': columns, 'display': display,
            'keep_raw_text': not context['display']['target_row'].get('cells')}
