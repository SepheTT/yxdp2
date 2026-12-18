"""Literal and membership readback for signed cell edits, using current schemas."""
from app.core.database import fetch_all, fetch_one, loads_json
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
    validate_ir_literals(actual)


def validate_ir_literals(actual):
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


def validate_chunk_rows(projection, write_token, local, pg, *, state=None):
    expected_local, expected_pg = expected_chunk_rows(projection, write_token)
    _match_rows(expected_local, local, ('kb_chunk_id',))
    _match_rows(expected_pg, pg, ('chunk_id',))
    if state is not None:
        active = state == 'active'
        if (any(row.get('projection_status') != ('staged' if state == 'staged' else 'verified') for row in local)
                or any(row.get('is_searchable') is not active or row.get('lifecycle_status') != state
                       or row.get('retrieval_tier') != 'canonical' for row in pg)):
            reject('readback_search_state_changed')


def validate_point_members(projection, points, *, write_token=None):
    import hashlib
    import math

    if points is None:
        reject('vector_readback_unavailable')
    expected = {chunk['chunk_id']: chunk for chunk in projection['chunks']}
    seen = set()
    for point in points:
        if not isinstance(point, dict) or not isinstance(point.get('payload'), dict):
            reject('vector_readback_changed')
        payload = point['payload']
        chunk_id = payload.get('chunk_id')
        chunk = expected.get(chunk_id)
        if (chunk is None or chunk_id in seen or point.get('id') != int(hashlib.sha1(chunk_id.encode()).hexdigest()[:15], 16)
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


def read_pair(conn, doc_id, parse_run_id, projection_id, *, state, expected_projection=None):
    """Read the persisted artifacts, exact PG membership and actual vectors for one pair."""
    from app.retrieval.vector_qdrant import read_qdrant_projection_points
    from app.services import document_page_text_repair_service as page
    from app.services.document_ingest_contract import analyze_search_text

    pair = {'parse_run_id': parse_run_id, 'projection_id': projection_id}
    try:
        record = page._projection_record(conn, doc_id, pair, status=state)
        loaded = page._load_ir(conn, doc_id, parse_run_id)
        ir = loaded['document_ir']
        projection = page._load_projection(conn, record, ir)
    except page.PageTextRepairError as exc:
        reject(exc.code)
    if expected_projection is not None and projection != expected_projection:
        reject('projection_readback_changed')
    if (record.get('chunk_count') != len(projection['chunks'])
            or record.get('parent_count') != len(projection['semantic_parents'])):
        reject('readback_members_changed')
    # The artifact loader verifies the pinned IR hash and the signing guard
    # checks the complete regenerated IR before this read.
    validate_ir_literals(ir)
    validate_structure_rows(
        ir,
        fetch_all(conn, 'SELECT * FROM document_tables WHERE parse_run_id=%s', (parse_run_id,)),
        fetch_all(conn, 'SELECT * FROM document_table_cells WHERE parse_run_id=%s', (parse_run_id,)),
    )
    token = record.get('write_token')
    if not token:
        reject('readback_token_missing')
    local = fetch_all(conn, 'SELECT * FROM kb_chunks WHERE projection_id=%s', (projection_id,))
    pg = fetch_all(conn, 'SELECT * FROM retrieval_chunks WHERE projection_id=%s', (projection_id,))
    active = state == 'active'
    validate_chunk_rows(projection, token, local, pg, state='staged' if state == 'verified' else state)
    chunks = projection['chunks']
    lexical = fetch_all(conn, """SELECT r.chunk_id, r.chunk_tsv=to_tsvector('simple', e.lexical_document) AS matches
          FROM retrieval_chunks r JOIN unnest(%s::text[], %s::text[]) AS e(chunk_id, lexical_document)
            ON r.chunk_id=e.chunk_id WHERE r.projection_id=%s""",
        ([c['chunk_id'] for c in chunks], [analyze_search_text(c['search_text'][:12000]) for c in chunks], projection_id))
    if (len(lexical) != len(chunks) or {r['chunk_id'] for r in lexical} != {c['chunk_id'] for c in chunks}
            or any(r['matches'] is not True for r in lexical)):
        reject('readback_tsvector_changed')
    if active:
        document = fetch_one(conn, """SELECT active_parse_run_id, active_retrieval_projection_id,
                active_projection_hash, is_searchable FROM kb_documents WHERE doc_id=%s""", (doc_id,))
        if (not document or document['active_parse_run_id'] != parse_run_id
                or document['active_retrieval_projection_id'] != projection_id
                or document['active_projection_hash'] != projection['projection_hash']
                or document['is_searchable'] is not True):
            reject('readback_active_pair_changed')
    try:
        points = read_qdrant_projection_points(projection_id, expected_count=len(chunks))
    except (RuntimeError, KeyError, TypeError, ValueError, OSError):
        reject('vector_readback_unavailable')
    validate_point_members(projection, points, write_token=token)
    return {**pair, 'ir_hash': ir['ir_hash'], 'projection_hash': projection['projection_hash'],
            'raw_artifact_hash': loaded['raw_artifact_hash'],
            'write_token': token, 'chunk_count': len(chunks), 'table_count': len(ir['tables']),
            'cell_count': len(ir['table_cells'])}


def verify_retained_pair(conn, doc_id, receipt, *, state):
    actual = read_pair(conn, doc_id, receipt['parse_run_id'], receipt['projection_id'], state=state)
    if actual != receipt:
        reject('readback_pair_changed')
    return actual
