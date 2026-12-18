"""Literal and membership readback for signed cell edits, using current schemas."""
from app.core.database import loads_json
from app.services.document_distillation_scope import canonical_hash, sha256_uri
from app.services.document_table_cell_text_repair import reject, validate_matrix


def _indexed(rows, keys):
    result = {tuple(row.get(key) for key in keys): row for row in rows}
    if len(result) != len(rows):
        reject('readback_duplicate')
    return result


def validate_ir(expected, actual):
    if actual != expected:
        reject('ir_readback_changed')
    for table in actual.get('tables', []):
        cells = [c for c in actual['table_cells'] if c['table_id'] == table['table_id']]
        if table.get('matrix_status') == 'matrix_safe':
            validate_matrix(table, cells)
        if table.get('structure_html_hash') != sha256_uri(table['structure_html']):
            reject('ir_readback_changed')
        if any(c['text_hash'] != sha256_uri(c['text']) for c in cells):
            reject('ir_readback_changed')


def expected_structure_rows(ir):
    tables, cells = [], []
    run = ir['parse_run_id']
    for table in ir['tables']:
        tables.append({
            'parse_run_id': run, 'table_id': table['table_id'], 'page_no': table['page_no'],
            'page_numbers_json': table.get('page_numbers') or [], 'order_index': int(table.get('order_index') or 0),
            'bbox_json': table.get('bbox'), 'caption_json': table.get('caption') or [],
            'footnote_json': table.get('footnote') or [], 'header_rows_json': table.get('header_rows_json') or [],
            'structure_status': str(table.get('structure_status') or 'needs_human_review'),
            'row_count': int(table.get('row_count') or 0) or None, 'column_count': int(table.get('column_count') or 0) or None,
            'matrix_status': table.get('matrix_status'), 'slot_map_hash': table.get('slot_map_hash'),
            'parser_backend': str(table.get('parser') or 'unknown'),
            'table_asset_hash': str(table.get('table_asset_hash') or canonical_hash(table)),
            'raw_artifact_hash': table.get('raw_artifact_hash') or None,
            'source_block_ids_json': table.get('source_block_ids') or [],
        })
    for cell in ir['table_cells']:
        cells.append({
            **{key: cell.get(key) for key in ('table_id', 'row_id', 'cell_id', 'page_no', 'text_hash', 'cell_value_state', 'locator')},
            'parse_run_id': run, 'row_index': int(cell.get('row_index') or 0), 'column_index': int(cell.get('column_index') or 0),
            'rowspan': int(cell.get('rowspan') or 1), 'colspan': int(cell.get('colspan') or 1), 'is_header': bool(cell.get('is_header')),
            'header_path_json': cell.get('header_path_json') or [], 'bbox_json': cell.get('bbox'),
        })
    return tables, cells


def _match_rows(expected, actual, keys):
    before, after = _indexed(expected, keys), _indexed(actual, keys)
    if before.keys() != after.keys():
        reject('readback_members_changed')
    for identity, row in before.items():
        for key, value in row.items():
            stored_row = after[identity]
            if key not in stored_row:
                reject('readback_field_missing')
            stored = stored_row[key]
            if isinstance(stored, str) and key.endswith('_json'):
                stored = loads_json(stored, None)
            if stored != value:
                reject('readback_literal_changed')


def validate_structure_rows(ir, table_rows, cell_rows):
    tables, cells = expected_structure_rows(ir)
    _match_rows(tables, table_rows, ('parse_run_id', 'table_id'))
    _match_rows(cells, cell_rows, ('parse_run_id', 'table_id', 'cell_id'))


def expected_chunk_rows(projection, write_token):
    local, pg = [], []
    for chunk in projection['chunks']:
        common = {key: chunk.get(key) for key in ('evidence_text', 'search_text', 'evidence_text_hash', 'search_text_hash',
                    'source_unit_id', 'semantic_parent_id', 'child_order_in_parent', 'window_index', 'window_count')}
        common.update(doc_id=projection['source_document_id'], projection_id=projection['projection_id'],
                      projection_write_token=write_token, text_hash=chunk['evidence_text_hash'],
                      source_ref_json=chunk['source_ref'])
        local.append({**common, 'kb_chunk_id': chunk['chunk_id'], 'parse_run_id': projection['parse_run_id'],
                      'chunk_text': chunk['evidence_text'], **{key: chunk.get(key) for key in ('chunk_order', 'page_order_index', 'unit_index')}})
        pg.append({**common, 'chunk_id': chunk['chunk_id'], 'run_id': projection['parse_run_id'], 'source_scope': 'kb',
                   'chunk_text': chunk['evidence_text'][:6000]})
    return local, pg


def validate_chunk_rows(projection, write_token, local, pg):
    expected_local, expected_pg = expected_chunk_rows(projection, write_token)
    _match_rows(expected_local, local, ('kb_chunk_id',))
    _match_rows(expected_pg, pg, ('chunk_id',))


def validate_point_members(projection, points, *, write_token=None):
    import hashlib
    import math

    if points is None:
        reject('vector_readback_unavailable')
    expected = {chunk['chunk_id']: chunk for chunk in projection['chunks']}
    seen = set()
    for point in points:
        payload = point['payload']
        chunk_id = payload.get('chunk_id')
        chunk = expected.get(chunk_id)
        if (chunk is None or chunk_id in seen or point['id'] != int(hashlib.sha1(chunk_id.encode()).hexdigest()[:15], 16)
                or payload.get('doc_id') != projection['source_document_id'] or payload.get('run_id') != projection['parse_run_id']
                or payload.get('projection_id') != projection['projection_id'] or payload.get('source_scope') != 'kb'
                or not isinstance(point.get('vector'), list) or not point['vector']
                or not all(isinstance(value, (int, float)) and math.isfinite(value) for value in point['vector'])):
            reject('vector_readback_changed')
        fields = ('source_unit_id', 'semantic_parent_id', 'child_order_in_parent', 'window_index',
                  'window_count', 'evidence_text_hash', 'search_text_hash', 'source_ref')
        if (any(payload.get(key) != chunk.get(key) for key in fields)
                or payload.get('text_hash') != chunk['evidence_text_hash']
                or (write_token is not None and payload.get('projection_write_token') != write_token)):
            reject('vector_readback_changed')
        seen.add(chunk_id)
    if seen != expected.keys():
        reject('vector_readback_changed')
