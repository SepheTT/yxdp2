"""Derived images of already-authorized immutable canonical citation windows."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import io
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
from app.services.document_retrieval_projection_service import rebuild_v3_evidence_text
from app.services.general_run_knowledge_source_service import resolve_parse_original
from app.services.text_supplement_contract import page_image_bbox

POLICY = 'citation-image/v1'
_CACHE_TTL = 120
_CACHE_BYTES = 32 * 1024 * 1024
_cache = OrderedDict()
_slot = threading.Lock()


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
    full_page: bool
    recognition: bool = False


def _digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _hash_equal(expected, text):
    return str(expected or '').removeprefix('sha256:') == _digest(text)


def _one(items, key, value):
    hits = [item for item in items if item.get(key) == value]
    if len(hits) != 1:
        raise ValueError('citation source ambiguous')
    return hits[0]


def locate_regions(ir, chunk):
    """Only the verified projection and IR may supply geometry."""
    ref = chunk['source_ref']
    page = chunk['page_no']
    kind = ref.get('unit_kind')
    if kind == 'block':
        block = _one(ir.get('blocks', []), 'block_id', ref.get('block_id'))
        if block.get('page_no') != page:
            raise ValueError('citation page changed')
        return ({**block, 'page_no': page, 'kind': 'crop'},)
    if kind in ('table_row', 'table_caption', 'table_footnote'):
        table = _one(ir.get('tables', []), 'table_id', ref.get('table_id'))
        pages = table.get('page_numbers') or [table.get('page_no')]
        fragments = table.get('fragment_bboxes') or [table.get('bbox')]
        if len(pages) != len(fragments) or len(set(pages)) != len(pages) or page not in pages:
            return ({'page_no': page, 'kind': 'full_page'},)
        relevant = {page}
        if kind == 'table_row':
            row = _one(ir.get('table_rows', []), 'row_id', ref.get('row_id'))
            if row.get('table_id') != table.get('table_id') or row.get('page_no') != page:
                raise ValueError('citation table page changed')
            # A continued row can depend on a header on a different physical page.
            headers = [r for r in ir.get('table_rows', []) if r.get('table_id') == table['table_id'] and r.get('is_header')]
            if len(pages) > 1 and not headers:
                return ({'page_no': page, 'kind': 'full_page'},)
            relevant.update(r.get('page_no') for r in headers)
        if not relevant.issubset(pages):
            return ({'page_no': page, 'kind': 'full_page'},)
        return tuple({**table, 'bbox_space': table.get('bbox_space') or ('mineru_normalized_1000' if table.get('parser') == 'mineru_structured_content' else None), 'bbox': fragments[pages.index(p)], 'page_no': p, 'kind': 'table'}
                     for p in pages if p in relevant)
    if kind in ('figure_text', 'figure_node', 'figure_edge'):
        figure = _one(ir.get('figures', []), 'figure_id', ref.get('figure_id'))
        if figure.get('page_no') != page:
            raise ValueError('citation figure page changed')
        return ({**figure, 'page_no': page, 'kind': 'figure'},)
    # Unknown structures have no proven local geometry.
    return ({'page_no': page, 'kind': 'full_page'},)


def prepare_citation(conn, pointer, *, user_id, role, resolved=None, structural_source=False):
    """Called after the owning entry's original text authorization/revalidation.

    No request parameters select a page, file or rectangle. Additional file ACL
    is required for every image, independently of the original text permission.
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
    file_row, path = resolve_parse_original(conn, document_id=doc, parse_run_id=parse)
    if path.suffix.lower() != '.pdf' and not str(file_row.get('original_name', '')).lower().endswith('.pdf'):
        return None
    if check_object_read_access(conn, table_name='files', id_column='file_id', id_value=file_row['file_id'],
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
        # may select an image, never a client-supplied locator.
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
                        pointer['quote_text'], regions, True, True)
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
    fixed_hash = pointer.get('evidence_text_hash') or pointer.get('content_hash')
    if fixed_hash and fixed_hash != chunk['evidence_text_hash']:
        raise ValueError('citation evidence changed')
    if pointer.get('source_unit_id') and pointer['source_unit_id'] != chunk['source_unit_id']:
        raise ValueError('citation identity changed')
    if rebuild_v3_evidence_text(ir, chunk) != text:
        raise ValueError('citation IR text changed')
    return Citation(doc, parse, projection, path, sha, str(pointer.get('document_name') or pointer.get('document_title') or pointer.get('doc_title') or file_row['original_name']),
                    text, locate_regions(ir, chunk), True, bool(pointer.get('evidence_recognition') or chunk.get('evidence_recognition')))


def page_decision(audit):
    trusted = (audit.get('status') == 'success' and audit.get('visible_glyphs', 0) >= 24
               and all(audit.get(key) == 0 for key in ('hidden_glyphs', 'bad_glyphs', 'unresolved_spans', 'possible_occluded_glyphs'))
               and not any(audit.get(key) for key in ('unmappable_fonts', 'image_bboxes', 'duplicate_glyphs', 'reasons'))
               and audit.get('unknown_drawing') is False
               and all(audit.get(key) is True for key in ('unique_position', 'exact_text', 'table_provenance', 'same_file_page_geometry')))
    return ('omit', True) if trusted else ('attach', False)


def match_visible(audit, text, region):
    """Literal contiguous span sequence witnessed uniquely at the IR position."""
    box = region.get('bbox')
    if (region.get('kind') != 'crop' or not audit.get('same_file_page_geometry')
            or region.get('bbox_space') not in ('mineru_normalized_1000', 'page_image_normalized_1000/v1')
            or not isinstance(box, list) or len(box) != 4
            or not all(isinstance(v, (float, int)) and math.isfinite(v) for v in box)
            or not (0 <= box[0] < box[2] <= 1000 and 0 <= box[1] < box[3] <= 1000)):
        return False, False
    literal = ''.join(text.split())
    if not literal:
        return False, False
    lines = audit.get('lines', [])
    compact = ''.join(''.join(line['text'].split()) for line in lines)
    start = compact.find(literal)
    if start < 0 or compact.find(literal, start+1) >= 0:
        return False, False
    end = start + len(literal)
    box = padded_bbox(box)
    offset = 0
    for line in lines:
        next_offset = offset + len(''.join(line['text'].split()))
        if offset < end and next_offset > start:
            bounds = line['bbox']
            if not (box[0]-1 <= bounds[0] < bounds[2] <= box[2]+1
                    and box[1]-1 <= bounds[1] < bounds[3] <= box[3]+1):
                return True, False
        offset = next_offset
    return True, True


def _run(citation, page, operation, timeout):
    request = {'path': str(citation.path), 'sha': citation.sha, 'page_no': page, 'operation': operation}
    result = subprocess.run([sys.executable, '-m', 'app.services.citation_visual_worker'],
                            input=json.dumps(request).encode(), stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=timeout, check=True)
    if operation == 'audit':
        return json.loads(result.stdout)
    metadata, png = result.stdout.split(b'\n', 1)
    return json.loads(metadata), png


def _cached(key, load):
    now = time.monotonic()
    for old in list(_cache):
        if now - _cache[old][0] > _CACHE_TTL:
            del _cache[old]
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key][1]
    value = load()
    if isinstance(value, list):
        size = sum(len(part[2]) for part in value)
    elif isinstance(value, tuple):
        size = len(value[1])
    else:
        size = len(json.dumps(value))
    if size <= _CACHE_BYTES:
        _cache[key] = (now, value, size)
        while sum(entry[2] for entry in _cache.values()) > _CACHE_BYTES:
            _cache.popitem(last=False)
    return value


def padded_bbox(box):
    return [max(0, box[0]-16), max(0, box[1]-20), min(1000, box[2]+16), min(1000, box[3]+20)]


def crop_parts(metadata, png, region, full_page):
    from PIL import Image
    frame = {'width_px': metadata['width'], 'height_px': metadata['height'], 'pdf_rotation': metadata['rotation'],
             'render_spec': {'page_rect': metadata['page_rect'], 'scale': metadata['zoom'],
                             'unrotated_page_size': metadata.get('unrotated_page_size')}}
    box, _ = page_image_bbox(region, frame)
    # A source-frame origin different from the rendered crop needs explicit
    # page-image geometry. MinerU's normalized original box alone is insufficient.
    if (region.get('bbox_space') == 'mineru_normalized_1000'
            and any(abs(coordinate) > .01 for coordinate in metadata.get('cropbox', [0, 0])[:2])):
        box = None
    kind = region['kind']
    if box is None:
        if not full_page:
            return []
        kind, box = 'full_page', [0, 0, 1000, 1000]
    else:
        box = padded_bbox(box)
    with Image.open(io.BytesIO(png)) as image:
        w, h = image.size
        x0, y0, x1, y1 = [math.floor(box[0]*w/1000), math.floor(box[1]*h/1000),
                          math.ceil(box[2]*w/1000), math.ceil(box[3]*h/1000)]
        # Preserve each part at original pixel density; long regions use
        # consecutive overlapping strips rather than silently dropping pixels.
        height = y1-y0 if kind == 'full_page' else 1600
        parts = []
        top = y0
        while top < y1:
            bottom = min(y1, top+height)
            crop = image.crop((x0, top, x1, bottom))
            output = io.BytesIO()
            crop.save(output, format='PNG')
            data = output.getvalue()
            parts.append((kind, [x0, top, x1, bottom], data, crop.width, crop.height))
            if bottom == y1:
                break
            top = bottom-60
    return parts


def citation_images(citation):
    if citation is None:
        return {'state': 'not_required', 'pages': []}, {}
    if not _slot.acquire(timeout=10):
        return {'state': 'unavailable', 'pages': []}, {}
    pages, images = [], {}
    unavailable = False
    try:
        for region in citation.regions:
            page = region['page_no']
            key = (POLICY, citation.sha, page)
            try:
                audit = _cached(('audit', *key), lambda: _run(citation, page, 'audit', 3))
            except (subprocess.SubprocessError, ValueError, OSError, KeyError, TypeError):
                audit = {'status': 'error'}
            unique, exact = match_visible(audit, citation.text, region)
            if page_decision({**audit, 'unique_position': unique, 'exact_text': exact,
                              'table_provenance': region['kind'] == 'crop' and not citation.recognition})[0] == 'omit':
                continue
            try:
                metadata, png = _cached(('render', *key), lambda: _run(citation, page, 'render', 8))
                geometry = {field: region.get(field) for field in
                            ('bbox', 'bbox_space', 'source_to_page_image_transform', 'source_page_size')}
                crop_key = ('crop', *key, region['kind'], json.dumps(geometry, sort_keys=True), citation.full_page)
                parts = _cached(crop_key, lambda: crop_parts(metadata, png, region, citation.full_page))
                full_sha = hashlib.sha256(png).hexdigest()
                if not parts:
                    unavailable = True
                for kind, pixels, data, width, height in parts:
                    digest = hashlib.sha256(data).hexdigest()
                    image_id = _digest(json.dumps([POLICY, citation.document_id, citation.parse_run_id,
                                                  citation.projection_id, citation.sha, page, pixels, kind]))
                    pages.append({'page_no': page, 'kind': kind, 'image_id': image_id, 'sha256': digest,
                                  'width': width, 'height': height, 'full_page_allowed': citation.full_page,
                                  'full_page_sha256': full_sha if citation.full_page else None})
                    images[image_id] = data
            except (subprocess.SubprocessError, ValueError, OSError, KeyError, TypeError):
                unavailable = True
        return {'state': 'unavailable' if unavailable else 'required' if pages else 'not_required',
                'pages': pages, 'title': citation.title, 'text': citation.text}, images
    finally:
        _slot.release()


def prepare_for_view(conn, pointer, current_user, *, resolved=None, structural_source=False):
    """Image-only failure leaves the already-revalidated text response intact."""
    try:
        return prepare_citation(conn, pointer, user_id=current_user.user_id,
                                role=current_user.role, resolved=resolved, structural_source=structural_source)
    except (ValueError, KeyError, TypeError, OSError):
        return False


def visual_response(citation, image_id=None, full_page=False):
    from fastapi import HTTPException, Response
    from fastapi.responses import JSONResponse

    headers = {'Cache-Control': 'private, no-store'}
    if citation is False:
        if image_id is not None:
            raise HTTPException(404, 'citation image unavailable')
        return JSONResponse({'state': 'unavailable', 'pages': []}, headers=headers)
    # Recompute eligible images from the authorized pointer, including on cache hits.
    metadata, images = citation_images(citation)
    if image_id is None:
        return JSONResponse(metadata, headers=headers)
    if image_id not in images:
        raise HTTPException(404, 'citation image unavailable')
    data = images[image_id]
    if full_page:
        page = next(item for item in metadata['pages'] if item['image_id'] == image_id)
        if not page['full_page_allowed'] or not _slot.acquire(timeout=10):
            raise HTTPException(404, 'citation image unavailable')
        try:
            _, data = _cached(('render', POLICY, citation.sha, page['page_no']),
                              lambda: _run(citation, page['page_no'], 'render', 8))
        except (subprocess.SubprocessError, ValueError, OSError, KeyError, TypeError) as exc:
            raise HTTPException(404, 'citation image unavailable') from exc
        finally:
            _slot.release()
    return Response(data, media_type='image/png', headers=headers)
