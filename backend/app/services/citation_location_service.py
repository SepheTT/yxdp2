"""Locate authorized immutable citation windows in their original PDF."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import threading
import time

from app.core.database import fetch_one, loads_json
from app.services.document_ir_repository_service import load_document_ir_view
from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
from app.services.document_retrieval_projection_service import (
    CONTINUATION_EVIDENCE_KINDS, build_table_row_context, rebuild_v3_evidence_text,
    resolve_table_continuations, row_cell_ids_with_merged_origins, table_row_context_view,
)
from app.services.general_run_knowledge_source_service import resolve_parse_original
from app.services.text_supplement_contract import page_image_bbox

_AUDIT_TTL = 120
_audited_pages = OrderedDict()
_audit_slot = threading.Lock()
_audit_cache_lock = threading.Lock()


@dataclass(frozen=True)
class Citation:
    document_id: str
    parse_run_id: str
    projection_id: str
    path: Path
    sha: str
    title: str
    text: str
    regions: tuple[dict, ...]
    recognition: bool = False
    original_name: str = ""


def _digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _hash_equal(expected, text):
    return str(expected or '').removeprefix('sha256:') == _digest(text)


def _one(items, key, value):
    hits = [item for item in items if item.get(key) == value]
    if len(hits) != 1:
        raise ValueError('citation source ambiguous')
    return hits[0]


def _table_pages(table):
    return table.get('page_numbers') or [table.get('page_no')]


def _table_regions(table, page, *, whole_page=False, role="citation", cell=None):
    pages = _table_pages(table)
    fragments = table.get('fragment_bboxes') or [table.get('bbox')]
    base = {**table, 'bbox_space': table.get('bbox_space') or (
        'mineru_normalized_1000' if table.get('parser') == 'mineru_structured_content' else None),
        'page_no': page, 'kind': 'table', 'role': role}
    if cell and cell.get('bbox') and cell.get('bbox_space'):
        return [{**base, **cell, 'page_no': page, 'kind': 'table', 'role': role}]
    indexes = [index for index, number in enumerate(pages) if number == page]
    if whole_page or len(pages) != len(fragments) or not indexes:
        return [{'page_no': page, 'kind': 'full_page', 'role': role}]
    if cell and len(indexes) > 1:
        locator = str(cell.get('locator') or '')
        found = [index for index in indexes if fragments[index] and
                 'bbox:' + ','.join(str(v) for v in fragments[index]) in locator.split(';')]
        if len(found) == 1:
            indexes = found
    return [{**base, 'bbox': fragments[index]} for index in indexes]


def _table_row_regions(ir, table, row, ref):
    # Replay the same frozen policy that supplied the caption and header paths
    # in rebuild_v3_evidence_text. Raw table ids alone lose inherited context.
    policy = CONTINUATION_EVIDENCE_KINDS.get(ref.get('serialized_evidence_kind'))
    view = resolve_table_continuations(ir, policy=policy) if policy else ir
    projected = {t['table_id']: t for t in view.get('tables', [])}
    raw_tables = {t['table_id']: t for t in ir.get('tables', [])}
    raw_cells = {c['cell_id']: c for c in ir.get('table_cells', [])}
    projected_cells = {c['cell_id']: c for c in view.get('table_cells', [])}
    rows = ir.get('table_rows', [])
    row_by_cell = {cid: r for r in rows for cid in r.get('cell_ids', [])}
    regions = []

    def add(source_table, page, *, whole_page=False, role="header", cell=None):
        if type(page) is not int or page < 1:
            regions.append({'kind': 'unavailable'})
        else:
            regions.extend(_table_regions(source_table, page, whole_page=whole_page, role=role, cell=cell))

    def add_cell(cell, role="header"):
        source_table = raw_tables.get(cell.get('table_id')) if cell else None
        if source_table is None:
            regions.append({'kind': 'unavailable'})
            return
        cell_row = row_by_cell.get(cell['cell_id'], {})
        page = cell.get('page_no') or cell_row.get('page_no')
        if page is not None:
            add(source_table, page, role=role, cell=cell)
        else:
            for page in _table_pages(source_table):
                add(source_table, page, whole_page=True, role=role)

    row_cells = [raw_cells[cid] for cid in row.get('cell_ids', []) if cid in raw_cells]
    if not row_cells:
        add(table, row['page_no'], role='citation')
    else:
        for cell in row_cells:
            add_cell(cell, role='citation')
    own_headers = [r for r in rows if r.get('table_id') == table['table_id']
                   and (r.get('is_header') or r.get('row_index') in (table.get('header_rows_json') or []))]
    for header in own_headers:
        header_cells = [raw_cells[cid] for cid in header.get('cell_ids', []) if cid in raw_cells]
        if not header_cells:
            add(table, header.get('page_no'))
        for cell in header_cells:
            add_cell(cell)

    # A caption inherited through several continuation tables belongs to its
    # original table, while inherited header cells retain their own identities.
    chain = [projected[table['table_id']]]
    while (source_id := chain[-1].get('_continuation_source_table_id')):
        source = projected.get(source_id)
        if not source or source in chain:
            regions.append({'kind': 'unavailable'})
            break
        chain.append(source)
    if len(chain) > 1:
        caption_table = raw_tables[chain[-1]['table_id']]
        add(caption_table, caption_table.get('page_no'))

    for cell_id in row_cell_ids_with_merged_origins(chain[0], row):
        cell = projected_cells.get(cell_id)
        if not cell or not str(cell.get('text') or '').strip():
            continue
        add_cell(raw_cells.get(cell_id), role="citation")
        for header in cell.get('header_path_json') or []:
            if isinstance(header, dict):
                if not str(header.get('text') or '').strip():
                    continue
                header_id = header.get('cell_id') or header.get('header_cell_id')
                if header_id:
                    add_cell(raw_cells.get(str(header_id)))
                    continue
            elif not str(header or '').strip():
                continue
            # The serialized header text has no cell identity. Its verified
            # table pages can still be shown in full, without inventing a box.
            for source in chain:
                for page in _table_pages(source):
                    add(raw_tables[source['table_id']], page, whole_page=True)

    # Different tables on the same page can have disjoint source rectangles.
    # Deduplicate by actual page and geometry, not by the citation's row page.
    unique = {}
    for region in regions:
        key = json.dumps({f: region.get(f) for f in ('kind', 'page_no', 'bbox', 'bbox_space',
                         'source_to_page_image_transform', 'source_page_size')}, sort_keys=True)
        existing = unique.setdefault(key, {**region, 'roles': []})
        role = region.get('role', 'citation')
        if role not in existing['roles']:
            existing['roles'].append(role)
    return tuple(unique.values())


def locate_regions(ir, chunk):
    """Only the verified projection and IR may supply geometry."""
    ref = chunk['source_ref']
    page = chunk['page_no']
    kind = ref.get('unit_kind')
    if kind == 'block':
        block = _one(ir.get('blocks', []), 'block_id', ref.get('block_id'))
        if block.get('page_no') != page:
            raise ValueError('citation page changed')
        receipt = ref.get('source_boundary_receipt') or {}
        if receipt.get('bbox') and receipt.get('page_no') == page:
            block = {**block, 'bbox': receipt['bbox'], 'bbox_space': receipt.get('bbox_space') or block.get('bbox_space')}
        return ({**block, 'page_no': page, 'kind': 'block'},)
    if kind in ('table_row', 'table_caption', 'table_footnote'):
        table = _one(ir.get('tables', []), 'table_id', ref.get('table_id'))
        if kind == 'table_row':
            row = _one(ir.get('table_rows', []), 'row_id', ref.get('row_id'))
            if row.get('table_id') != table.get('table_id') or row.get('page_no') != page:
                raise ValueError('citation table page changed')
            return _table_row_regions(ir, table, row, ref)
        return tuple(_table_regions(table, page))
    if kind in ('figure_text', 'figure_node', 'figure_edge'):
        figure = _one(ir.get('figures', []), 'figure_id', ref.get('figure_id'))
        if figure.get('page_no') != page:
            raise ValueError('citation figure page changed')
        return ({**figure, 'page_no': page, 'kind': 'figure'},)
    # Unknown structures have no proven local geometry.
    return ({'page_no': page, 'kind': 'full_page'},)


def _verify_rendered_table_row(ir, chunk, pointer):
    """Replay the host's materialized excerpt against its frozen projection row."""
    ref = chunk['source_ref']
    structural = pointer.get('structural_ref') or {}
    binding = structural.get('table_context_binding')
    if (pointer.get('source_type') != 'table_row' or ref.get('unit_kind') != 'table_row'
            or not isinstance(binding, dict) or not binding.get('component_cell_ids')
            or any(structural.get(key) != ref.get(key) for key in ('table_id', 'row_id'))):
        raise ValueError('citation evidence changed')
    view = table_row_context_view(ir, ref)
    table = _one(view.get('tables', []), 'table_id', ref['table_id'])
    rows = [row for row in view.get('table_rows', []) if row.get('table_id') == ref['table_id']]
    row = _one(rows, 'row_id', ref['row_id'])
    cells = {cell['cell_id']: cell for cell in view.get('table_cells', [])
             if cell.get('table_id') == ref['table_id']}
    context = build_table_row_context(table, row, rows, cells)
    text = context.pop('rendered_text')
    if (not text or context != binding or pointer.get('text') != text
            or pointer.get('content_hash') != context['rendered_text_hash']
            or not _hash_equal(pointer['content_hash'], text)):
        raise ValueError('citation rendered table evidence changed')
    return text


def prepare_citation(conn, pointer, *, user_id, role, resolved=None, structural_source=False):
    """Called after the owning entry's original text authorization/revalidation.

    No request parameters select a page, file or rectangle. Additional file ACL
    is required for the original PDF, independently of the original text permission.
    """
    from app.services.object_access_policy import check_object_read_access
    from app.services.library_access_service import resolve_readable_doc_ids

    doc = pointer.get('source_document_id') or pointer.get('doc_id') or pointer.get('document_id')
    parse = pointer.get('parse_run_id')
    projection = pointer.get('projection_id')
    page = pointer.get('page_no')
    chunk_id = pointer.get('chunk_id')
    if (pointer.get('source_type') == 'label_package' or str(doc or '').startswith('label:')
            or pointer.get('retrieval_tier') in ('approved_derived', 'seed')):
        return None
    structural = structural_source and pointer.get('unit_kind') in ('table_slot', 'figure_edge', 'figure_root') and not chunk_id
    if not all((doc, parse, projection)) or not (chunk_id or structural) or type(page) is not int or page < 1:
        return False if doc and page else None
    if doc not in resolve_readable_doc_ids(conn, user_id=user_id, is_admin=role == 'admin', requested_doc_ids=[doc]):
        raise ValueError('citation permission changed')
    if resolved is not None and resolved.document_id == doc and resolved.file_id and resolved.file_sha256:
        file_row = {'file_id': resolved.file_id, 'file_sha256': resolved.file_sha256,
                    'original_name': resolved.original_name}
        path = resolved.file_path
    else:
        file_row, path = resolve_parse_original(conn, document_id=doc, parse_run_id=parse)
    if path.suffix.lower() != '.pdf' and not str(file_row.get('original_name', '')).lower().endswith('.pdf'):
        return None
    if resolved is None and check_object_read_access(conn, table_name='files', id_column='file_id', id_value=file_row['file_id'],
                                user_id=user_id, role=role):
        raise ValueError('citation permission changed')
    if (pointer.get('source_file_id') and pointer['source_file_id'] != file_row['file_id']
            or pointer.get('source_file_sha256') and str(pointer['source_file_sha256']).removeprefix('sha256:') != str(file_row['file_sha256']).removeprefix('sha256:')):
        raise ValueError('citation original changed')
    if resolved and (file_row['file_id'], file_row['file_sha256']) != (resolved.file_id, resolved.file_sha256):
        raise ValueError('citation original changed')
    ir_view = load_document_ir_view(conn, parse)
    ir = ir_view['document_ir']
    sha = str(file_row['file_sha256']).removeprefix('sha256:')
    if (ir.get('page_semantics') != 'physical_page' or ir_view['source_document_id'] != doc or ir.get('source_id') != doc or ir.get('parse_run_id') != parse
            or str(ir.get('source_file_sha256')).removeprefix('sha256:') != sha):
        raise ValueError('citation IR changed')
    record = fetch_one(conn, 'SELECT * FROM document_retrieval_projections WHERE projection_id=%s', (projection,))
    if not record or record['source_document_id'] != doc or record['parse_run_id'] != parse:
        raise ValueError('citation projection changed')
    artifact = load_retrieval_projection(record)
    if artifact.get('document_ir_hash') != ir['ir_hash']:
        raise ValueError('citation projection changed')
    if structural:
        # The structural original-source validator already replayed the exact
        # signed slot/graph identity. Only its verified physical page and IR
        # may select a region, never a client-supplied locator.
        if pointer.get('document_ir_hash') != ir['ir_hash']:
            raise ValueError('citation structural IR changed')
        if pointer['unit_kind'] == 'table_slot':
            ref = {'unit_kind': 'table_caption', 'table_id': pointer.get('table_id')}
            regions = locate_regions(ir, {'page_no': page, 'source_ref': ref})
            table = _one(ir.get('tables', []), 'table_id', ref['table_id'])
            if len(table.get('page_numbers') or []) > 1:
                regions = ({'page_no': page, 'kind': 'full_page'},)
        else:
            regions = locate_regions(ir, {'page_no': page, 'source_ref': {
                'unit_kind': 'figure_edge', 'figure_id': pointer.get('figure_id')}})
        return Citation(doc, parse, projection, path, sha, str(pointer.get('document_title') or file_row['original_name']),
                        pointer['quote_text'], regions, True, file_row['original_name'])
    chunk = _one(artifact.get('chunks', []), 'chunk_id', chunk_id)
    text = chunk['evidence_text']
    if (chunk.get('page_no') != page or chunk.get('doc_id') != doc or chunk.get('parse_run_id') != parse
            or chunk.get('projection_id') != projection or chunk.get('file_id') != file_row['file_id']
            or not _hash_equal(chunk.get('evidence_text_hash'), text)):
        raise ValueError('citation unit changed')
    live = fetch_one(conn, '''SELECT evidence_text, evidence_text_hash, source_unit_id, page_no, source_ref_json
        FROM kb_chunks WHERE kb_chunk_id=%s AND doc_id=%s AND parse_run_id=%s AND projection_id=%s''',
                     (chunk_id, doc, parse, projection))
    if not live or any(live.get(k) != chunk.get(k) for k in ('evidence_text', 'evidence_text_hash', 'source_unit_id', 'page_no')):
        raise ValueError('citation live unit changed')
    if loads_json(live.get('source_ref_json'), {}) != chunk.get('source_ref'):
        raise ValueError('citation live geometry changed')
    if pointer.get('source_unit_id') and pointer['source_unit_id'] != chunk['source_unit_id']:
        raise ValueError('citation identity changed')
    if rebuild_v3_evidence_text(ir, chunk) != text:
        raise ValueError('citation IR text changed')
    fixed_hash = pointer.get('evidence_text_hash') or pointer.get('content_hash')
    if fixed_hash and fixed_hash != chunk['evidence_text_hash']:
        if fixed_hash != pointer.get('content_hash'):
            raise ValueError('citation evidence changed')
        text = _verify_rendered_table_row(ir, chunk, pointer)
    return Citation(doc, parse, projection, path, sha, str(pointer.get('document_name') or pointer.get('document_title') or pointer.get('doc_title') or file_row['original_name']),
                    text, locate_regions(ir, chunk), bool(pointer.get('evidence_recognition') or chunk.get('evidence_recognition')), file_row['original_name'])


def page_decision(audit):
    trusted = (audit.get('status') == 'success' and audit.get('visible_glyphs', 0) >= 24
               and all(audit.get(key) == 0 for key in ('hidden_glyphs', 'bad_glyphs', 'unresolved_spans', 'possible_occluded_glyphs'))
               and not any(audit.get(key) for key in ('unmappable_fonts', 'image_bboxes', 'duplicate_glyphs', 'reasons'))
               and audit.get('unknown_drawing') is False
               and all(audit.get(key) is True for key in ('unique_position', 'exact_text', 'table_provenance', 'same_file_page_geometry')))
    return trusted


def match_visible(audit, text, region):
    """Require one uniquely witnessed literal span with verified glyph layout."""
    box = region.get('bbox')
    if (region.get('kind') != 'block' or not audit.get('same_file_page_geometry')
            or region.get('bbox_space') not in ('mineru_normalized_1000', 'page_image_normalized_1000/v1')
            or not isinstance(box, list) or len(box) != 4
            or not all(isinstance(v, (float, int)) and math.isfinite(v) for v in box)
            or not (0 <= box[0] < box[2] <= 1000 and 0 <= box[1] < box[3] <= 1000)):
        return False, False
    literal = text.strip()
    if not literal:
        return False, False
    lines = audit.get('lines', [])
    # Never concatenate different spans or erase internal spaces to establish
    # equivalence. A script, distinct column or separate label may be another
    # span even when its normalized text is adjacent in extraction order.
    matches = [line for line in lines if line['text'].strip() == literal]
    if len(matches) != 1 or sum(line['text'].count(literal) for line in lines) != 1:
        return False, False
    if matches[0].get('layout_verified') is not True:
        return True, False
    line = matches[0]
    bounds = line['bbox']
    source_box = box
    box = padded_bbox(box)
    if not (box[0]-1 <= bounds[0] < bounds[2] <= box[2]+1
            and box[1]-1 <= bounds[1] < bounds[3] <= box[3]+1):
        return True, False
    # A separately extracted script or neighbouring glyph can change the
    # meaning even if the base span itself is an exact literal.
    for other in lines:
        if other is line:
            continue
        a = other['bbox']
        overlap = min(a[3], bounds[3]) - max(a[1], bounds[1])
        nearby = max(a[0]-bounds[2], bounds[0]-a[2]) <= 16
        same_line = overlap > .5 * min(a[3]-a[1], bounds[3]-bounds[1])
        # A dropped script can lie almost entirely above or below the base
        # span. Unmatched text inside the source window, or immediately at
        # either end of the span within the tolerance, is ambiguous.
        # Ordinary neighbouring lines may touch a block's approximate edge.
        # Require the unmatched span's vertical centre to lie inside it.
        in_window = (a[0] < source_box[2] and a[2] > source_box[0]
                     and source_box[1] < (a[1] + a[3]) / 2 < source_box[3])
        at_end = (min(abs(a[0]-bounds[2]), abs(a[2]-bounds[0])) <= 16
                  and a[1] < box[3] and a[3] > box[1])
        if nearby and (same_line or in_window or at_end) and a[0] < box[2] and a[2] > box[0]:
            return True, False
    return True, True


def padded_bbox(box):
    return [max(0, box[0]-16), max(0, box[1]-20), min(1000, box[2]+16), min(1000, box[3]+20)]


def prepare_for_view(conn, pointer, current_user, *, resolved=None, structural_source=False):
    try:
        citation = prepare_citation(conn, pointer, user_id=current_user.user_id,
                                    role=current_user.role, resolved=resolved, structural_source=structural_source)
        if citation is None and resolved is not None and resolved.preview_supported == 'pdf':
            return False
        return citation
    except (ValueError, KeyError, TypeError, OSError):
        return False


def _run_pdf_check(citation, pages, *, geometry_only=False):
    request = {'path': str(citation.path), 'sha': citation.sha, 'pages': pages,
               'geometry_only': geometry_only}
    result = subprocess.run([sys.executable, '-m', 'app.services.citation_text_audit'],
                            input=json.dumps(request).encode(), stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=4, check=True)
    return {int(page): value for page, value in json.loads(result.stdout).items()}


def _run_audit(citation, pages):
    return _run_pdf_check(citation, pages)


def _cached_audits(citation, pages):
    with _audit_cache_lock:
        now = time.monotonic()
        for key in list(_audited_pages):
            if now - _audited_pages[key][0] > _AUDIT_TTL:
                del _audited_pages[key]
        return {page: _audited_pages[(citation.sha, page)][1] for page in pages
                if (citation.sha, page) in _audited_pages}


def _get_audits(citation, pages):
    # The caller returns all DB connections before bounded native work.
    # A hot page remains available even when another page is being audited.
    cached = _cached_audits(citation, pages)
    if len(cached) == len(pages) or not _audit_slot.acquire(blocking=False):
        return cached
    try:
        cached = _cached_audits(citation, pages)
        missing = [page for page in pages if page not in cached]
        if missing:
            fresh = _run_audit(citation, missing[:12])
            with _audit_cache_lock:
                now = time.monotonic()
                for page, audit in fresh.items():
                    _audited_pages[(citation.sha, page)] = (now, audit)
                while len(_audited_pages) > 32:
                    _audited_pages.popitem(last=False)
            cached.update(fresh)
        return cached
    except (subprocess.SubprocessError, ValueError, OSError, KeyError, TypeError):
        return cached
    finally:
        _audit_slot.release()


def location_bbox(region, geometry):
    if not geometry:
        return None
    if (region.get('bbox_space') == 'mineru_normalized_1000'
            and any(abs(value) > .01 for value in geometry['cropbox'][:2])):
        return None
    width, height = geometry['width'], geometry['height']
    frame = {'width_px': width, 'height_px': height, 'pdf_rotation': geometry['rotation'],
             'render_spec': {'page_rect': [0, 0, width, height], 'scale': 1,
                             'unrotated_page_size': geometry['cropbox_size']}}
    return page_image_bbox(region, frame)[0]


def _display_bbox(region, geometry, audit):
    box = location_bbox(region, geometry)
    # On scanned blocks MinerU's line edges are approximate. Retain the same
    # verified anchor and include one line of vertical context on either side.
    if (box is not None and geometry.get('rotation') == 0 and region.get('kind') == 'block'
            and region.get('bbox_space') == 'mineru_normalized_1000'
            and any(image[0] <= box[0] and image[1] <= box[1]
                    and image[2] >= box[2] and image[3] >= box[3]
                    for image in audit.get('image_bboxes', []))):
        return [box[0], max(0, box[1] - 12), box[2], min(1000, box[3] + 12)]
    return box


def citation_location(citation, *, geometry_only=False):
    """Return display coordinates and a conservative warning."""
    if not citation:
        return {'suggest_review': citation is False, 'citation_location': None}
    page_numbers = list(dict.fromkeys(r['page_no'] for r in citation.regions if r.get('page_no')))
    audits = _cached_audits(citation, page_numbers) if geometry_only else _get_audits(citation, page_numbers)
    geometries = {page: audit.get('geometry') for page, audit in audits.items()}
    if geometry_only:
        # Interactive preview uses only the independently SHA-verified page
        # frame. It never waits for the glyph audit slot or requires a
        # successful text audit to display an authorized IR rectangle.
        missing = [page for page in page_numbers if not geometries.get(page)]
        if missing:
            try:
                fresh = _run_pdf_check(citation, missing[:12], geometry_only=True)
                geometries.update({page: value['geometry'] for page, value in fresh.items()})
                audits.update(fresh)
            except (subprocess.SubprocessError, ValueError, OSError, KeyError, TypeError):
                pass
    pages = {}
    complete = trusted = True
    for region in citation.regions:
        page_no = region.get('page_no')
        if not page_no:
            complete = trusted = False
            continue
        audit = audits.get(page_no, {})
        geometry = geometries.get(page_no)
        page = pages.setdefault(page_no, {'page_no': page_no, 'boxes': [], 'complete': True,
                                          'geometry': geometry, 'roles': []})
        role = region.get('role', 'citation')
        for contribution in region.get('roles', [role]):
            if contribution not in page['roles']:
                page['roles'].append(contribution)
        box = _display_bbox(region, geometry, audit)
        if box is None:
            complete = page['complete'] = False
        elif not any(b['bbox'] == box for b in page['boxes']):
            page['boxes'].append({'bbox': box, 'role': role})
        unique, exact = match_visible(audit, citation.text, region)
        safe = page_decision({**audit, 'unique_position': unique, 'exact_text': exact,
                              'table_provenance': region['kind'] == 'block' and not citation.recognition})
        trusted = trusted and safe and box is not None
    return {'suggest_review': not trusted or not pages, 'citation_location': {'pages': list(pages.values()),
            'complete': complete, 'source_file_sha256': citation.sha}}


def original_meta(citation):
    if not citation:
        from fastapi import HTTPException
        raise HTTPException(404, 'citation original unavailable')
    return {'source_kind': 'knowledge_source', 'source_id': citation.document_id,
            'original_name': citation.original_name or citation.title,
            'content_type': 'application/pdf', 'preview_supported': 'pdf',
            'etag': citation.sha, 'content_length': citation.path.stat().st_size,
            **citation_location(citation, geometry_only=True)}


def original_download(citation):
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    if not citation:
        raise HTTPException(404, 'citation original unavailable')
    return FileResponse(str(citation.path), media_type='application/pdf',
                        filename=citation.original_name or citation.title,
                        headers={'Cache-Control': 'private, no-store', 'ETag': citation.sha, 'X-Source-File-Sha256': citation.sha})
