"""Pure header topology and declared field binding; no clinical interpretation.

Bindings are explicit paths, e.g. [['起始', '日期']] versus [['停止', '日期']].
No fixed column numbers, fuzzy matching, hospital branches or value repair.
"""
from __future__ import annotations

import unicodedata


def label(value):
    return ''.join(unicodedata.normalize('NFKC', value).split())


def bind_headers(table, mapping):
    bindings = mapping.get('field_bindings', {})
    paths = {field: [tuple(label(t) for t in path) for path in alternatives]
             for field, alternatives in bindings.items()}
    vocabulary = {t for alternatives in paths.values() for path in alternatives for t in path}
    vocabulary.update(label(t) for t in mapping.get('header_labels', []))
    header_rows, prefix = [], []
    for row in table['rows']:
        nonblank = [c for c in row['anchors'] if c['text'].strip()]
        # Whole-row equality prevents a title/substring in a data cell becoming a header.
        recognized = len(nonblank) >= 2 and all(label(c['text']) in vocabulary for c in nonblank)
        explicit = bool(nonblank) and all(c.get('header') for c in nonblank)
        if recognized or explicit:
            header_rows.append(row['row_no'])
            if len(prefix) == row['row_no']:
                prefix.append(row)
        elif not prefix and not nonblank:
            prefix.append(row)
        else:
            # Continue recognizing repeated headers for the decisions ledger,
            # but never extend the initial binding context through a data row.
            break
    for row in table['rows'][len(prefix):]:
        nonblank = [c for c in row['anchors'] if c['text'].strip()]
        if len(nonblank) >= 2 and all(label(c['text']) in vocabulary for c in nonblank):
            header_rows.append(row['row_no'])
    columns = []
    for col in range(table['width']):
        ancestors, seen = [], set()
        for row in prefix:
            cell = row['slots'][col]
            if cell is None or not cell['text'].strip():
                continue
            key = (cell['row_no'], cell['cell_no'])
            if key not in seen:
                seen.add(key)
                ancestors.append(cell)
        columns.append(ancestors)
    bound, unresolved = {}, {}
    for field, alternatives in paths.items():
        candidates = []
        for col, ancestors in enumerate(columns):
            tokens = tuple(label(c['text']) for c in ancestors)
            if not ancestors or ancestors[-1]['col_span'] != 1:
                continue  # A page title/group label is never a single value column.
            if any(path and tokens == path for path in alternatives):
                candidates.append(col)
        if len(candidates) == 1:
            col = candidates[0]
            bound[field] = dict(column=col, header_cells=columns[col])
        else:
            unresolved[field] = 'ambiguous_header' if candidates else 'header_not_found'
    return dict(header_rows=sorted(set(header_rows)), fields=bound, unresolved=unresolved,
                column_paths=[[c['text'] for c in cells] for cells in columns])


def row_fields(row, headers):
    """Return exact cell values and anchors. No fill-down or spec/dose parsing."""
    values, anchors, unresolved = {}, {}, dict(headers['unresolved'])
    for field, binding in headers['fields'].items():
        column = binding['column']
        cell = row['slots'][column] if column < len(row['slots']) else None
        if cell is None or cell['col_span'] != 1:
            unresolved[field] = 'cell_alignment_unknown'
        elif not cell['text'].strip():
            unresolved[field] = 'empty_cell'
        elif row['structure_issues']:
            unresolved[field] = 'row_topology_unverified'
        else:
            values[field] = cell['text']
            anchors[field] = cell
    return values, anchors, unresolved
