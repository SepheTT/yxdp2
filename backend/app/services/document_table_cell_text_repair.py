"""Cell-review evidence and deterministic in-place edits for local table repairs."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from io import BytesIO
import json
import math
import os
import re
import tempfile
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.database import execute
from app.services.document_distillation_scope import canonical_hash, canonical_json, sha256_uri
from app.services.document_page_repair_review import HASH, RENDER_DPI, ReviewError, box_valid, contains, overlaps
from app.services.document_page_repair_readings import VERSION as RECORD_VERSION, _load_record, _root, _save_record
from app.services.document_structure_contract import CELL_SOURCE_VALUE, apply_table_matrix_contract, expand_table_slot_map
from app.services.document_structure_repair_service import MAX_CELL_CHARS, MAX_COLUMNS, MAX_ROWS, DocumentStructureRepairError
from app.services.text_supplement_contract import page_image_bbox

EVIDENCE_VERSION = 'cell_text_review/v1'
CROP_VERSION = 'normalized_page_png_crop/v1'
OPERATION = 'correct_cell_text'
Index = Annotated[int, Field(ge=1)]
Text = Annotated[str, Field(min_length=1, max_length=MAX_CELL_CHARS)]
Hash = Annotated[str, Field(pattern=r'^sha256:[0-9a-f]{64}$')]
Box = Annotated[list[float], Field(min_length=4, max_length=4)]
PixelBox = Annotated[list[int], Field(min_length=4, max_length=4)]
Choices = Literal['qwen', 'custom', 'active', 'old', 'both_format', 'neither', 'unclear', 'wrong_mapping', 'revoked']


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


class Anchor(Strict):
    cell_id: Text
    row_index: Index
    column_index: Index
    rowspan: Index
    colspan: Index
    old_text: Text
    bbox: Box


class Grid(Strict):
    row_edges: list[float] = Field(min_length=2, max_length=MAX_ROWS + 1)
    column_edges: list[float] = Field(min_length=2, max_length=MAX_COLUMNS + 1)
    visible_boundaries: bool
    origin_box: Box
    row_index: Index
    column_index: Index
    rowspan: Index
    colspan: Index


class Ownership(Strict):
    row_anchors: list[Anchor] = Field(min_length=1, max_length=MAX_COLUMNS)
    column_anchors: list[Anchor] = Field(min_length=1, max_length=MAX_ROWS)
    observed_grid: Grid


class QwenRef(Strict):
    receipt_sha256: Hash
    input_image_sha256: Hash
    table_index: Index
    row_index: Index
    column_index: Index
    text: str
    bbox: Box


class RapidRef(Strict):
    receipt_sha256: Hash
    input_image_sha256: Hash
    location: Literal['located', 'unlocated']
    line_indices: list[Index]
    lines: list[dict]


class Adjudication(Strict):
    id: Text
    candidate_id: Text
    evidence_sha256: Hash
    reviewer: Text
    choice: Choices
    original_text: str | None
    table_id: Text
    cell_id: Text
    row_index: Index
    column_index: Index
    rowspan: Index
    colspan: Index
    cell_bbox: Box
    crop_sha256: Hash
    table_crop_sha256: Hash
    row_anchor_refs: list[Text]
    column_anchor_refs: list[Text]
    basis: Literal['image_complete', 'obscured', 'unlocated', 'other']
    reason: Text
    final_resolution_ref: Text
    supersedes: Text | None


class Candidate(Strict):
    cell_id: Text
    row_index: Index
    column_index: Index
    rowspan: Index
    colspan: Index
    candidate_id: Text
    evidence_sha256: Hash
    old_text: Text
    old_text_sha256: Hash
    cell_bbox: Box
    crop_pixel_box: PixelBox
    crop_sha256: Hash
    ownership: Ownership
    qwen_reading_ref: QwenRef
    rapidocr_reading_ref: RapidRef


class CellEdit(Candidate):
    new_text: Text
    adjudication: Adjudication


class TableCandidate(Strict):
    table_id: Text
    table_hash: Hash
    table_bbox: Box
    table_crop_pixel_box: PixelBox
    table_crop_sha256: Hash
    cells: list[Candidate] = Field(min_length=1, max_length=MAX_ROWS * MAX_COLUMNS)


class TableEdit(TableCandidate):
    cells: list[CellEdit] = Field(min_length=1, max_length=MAX_ROWS * MAX_COLUMNS)


class CandidatePage(Strict):
    page_no: Index
    render: dict
    crop_algorithm_version: Literal['normalized_page_png_crop/v1']
    qwen: dict
    rapidocr: dict
    tables: list[TableCandidate] = Field(min_length=1, max_length=MAX_ROWS)


class EditPage(CandidatePage):
    tables: list[TableEdit] = Field(min_length=1, max_length=MAX_ROWS)


class ManifestEntry(Strict):
    candidate_id: Text
    evidence_sha256: Hash


class Resolution(Strict):
    candidate_id: Text
    history: list[Adjudication] = Field(min_length=1)
    final_id: Text


class FinalResolution(Strict):
    review_batch_id: Text
    candidate_manifest: list[ManifestEntry] = Field(min_length=1)
    decisions: list[Resolution] = Field(min_length=1)


class CorrectCellText(Strict):
    operation: Literal['correct_cell_text']
    evidence_version: Literal['cell_text_review/v1']
    pages: list[EditPage] = Field(min_length=1, max_length=1)
    review_batch_id: Text
    candidate_manifest_sha256: Hash
    final_resolution_sha256: Hash
    final_resolution: FinalResolution
    proof_sha256: Hash | None = None
    sealed_record_sha256: Hash | None = None
    sealed_record: dict | None = None


def reject(reason):
    raise DocumentStructureRepairError('local_table_cell_' + reason, status=409)


def is_cell_edit(edit):
    return isinstance(edit, dict) and edit.get('operation') == OPERATION


def page_number(edit):
    return edit['pages'][0]['page_no'] if is_cell_edit(edit) else edit['page_no']


def normalize(edit):
    value = CorrectCellText.model_validate(edit).model_dump()
    for key in ('proof_sha256', 'sealed_record_sha256', 'sealed_record'):
        if value[key] is None:
            del value[key]
    for page in value['pages']:
        page['tables'].sort(key=lambda t: t['table_id'])
        for table in page['tables']:
            table['cells'].sort(key=lambda c: (c['row_index'], c['column_index'], c['cell_id']))
    return value


def members(pages):
    for page in pages:
        for table in page['tables']:
            for cell in table['cells']:
                yield page, table, cell


def evidence_digest(base, batch_id, page, table, cell):
    return canonical_hash({
        'evidence_version': EVIDENCE_VERSION, 'review_batch_id': batch_id, 'base': base,
        **{k: page[k] for k in ('page_no', 'render', 'crop_algorithm_version')},
        **{k: table[k] for k in ('table_id', 'table_hash', 'table_bbox', 'table_crop_pixel_box', 'table_crop_sha256')},
        **{k: cell[k] for k in Candidate.model_fields if k != 'evidence_sha256'},
    })


def crop_manifest(pages):
    return canonical_hash([{ 'page_no': page['page_no'], 'image_sha256': page['render']['image_sha256'],
                             'table_id': table['table_id'], 'table_crop_sha256': table['table_crop_sha256'],
                             'cell_id': cell['cell_id'], 'crop_sha256': cell['crop_sha256']}
                           for page, table, cell in members(pages)])


def manifest_entries(pages):
    return sorted(({k: cell[k] for k in ('candidate_id', 'evidence_sha256')}
                   for _, _, cell in members(pages)), key=lambda c: c['candidate_id'])


def _adjudication_matches(adjudication, table, cell, batch_id):
    expected = {k: cell[k] for k in ('candidate_id', 'evidence_sha256', 'cell_id', 'row_index', 'column_index',
                                    'rowspan', 'colspan', 'cell_bbox', 'crop_sha256')}
    expected.update(table_id=table['table_id'], table_crop_sha256=table['table_crop_sha256'],
                    row_anchor_refs=[a['cell_id'] for a in cell['ownership']['row_anchors']],
                    column_anchor_refs=[a['cell_id'] for a in cell['ownership']['column_anchors']],
                    final_resolution_ref=batch_id)
    if any(adjudication.get(k) != v for k, v in expected.items()):
        reject('adjudication_binding_changed')


def _final_index(resolution, batch_id, manifest_hash):
    entries = resolution['candidate_manifest']
    decisions = resolution['decisions']
    ids = [e['candidate_id'] for e in entries]
    if (resolution['review_batch_id'] != batch_id or ids != sorted(set(ids))
            or canonical_hash(entries) != manifest_hash or [d['candidate_id'] for d in decisions] != ids):
        reject('final_index_changed')
    expected = {e['candidate_id']: e['evidence_sha256'] for e in entries}
    result, seen = {}, set()
    for decision in decisions:
        candidate = decision['candidate_id']
        previous = None
        for item in decision['history']:
            if (item['id'] in seen or item['candidate_id'] != candidate
                    or item['evidence_sha256'] != expected[candidate] or item['supersedes'] != previous
                    or item['final_resolution_ref'] != batch_id or not item['reason'].strip() or not item['reviewer'].strip()):
                reject('adjudication_history_changed')
            previous = item['id']
            seen.add(previous)
        if previous != decision['final_id']:
            reject('adjudication_history_changed')
        result[candidate] = decision['history'][-1]
    return expected, result


def _literal_valid(text):
    return (isinstance(text, str) and bool(text.strip()) and not re.search(r'[\x00-\x1f\x7f]|�|【\s*\?\s*】|```|<!--|<[/!]?\w+[^>]*>', text)
            and text.strip().casefold() not in {'unknown', 'n/a?', '未知', '无法识别', '不清楚', '?'})


def _reader_tables(raw):
    from app.services.document_page_repair_whole_page import _table_line_cells, TABLE_DIVIDER

    tables, current = [], []
    for line in raw.splitlines():
        values = _table_line_cells(line)
        if values is None:
            if current:
                tables.append(current)
                current = []
        elif not TABLE_DIVIDER.fullmatch(line):
            current.append(values)
    if current:
        tables.append(current)
    return tables


def _readings(page):
    from app.services.document_page_repair_whole_page import checked_reader_output

    render = page['render']
    try:
        qwen = page['qwen']
        ocr = page['rapidocr']
        if (render['page_no'] != page['page_no'] or render['dpi'] != RENDER_DPI or render['channel'] != 'rgb'
                or not HASH.fullmatch(render['image_sha256']) or type(render['width']) is not int or render['width'] <= 0
                or type(render['height']) is not int or render['height'] <= 0
                or ocr['status'] != 'complete' or ocr['render'] != render
                or not isinstance(ocr['engine_version'], str) or not ocr['engine_version'].strip()
                or not isinstance(ocr['lines'], list) or not ocr['lines']
                or any(not box_valid(r['bbox']) or not isinstance(r['text'], str) or not r['text'].strip()
                       for r in ocr['lines'])):
            reject('readings_changed')
        return _reader_tables(checked_reader_output(qwen, render)), ocr['lines']
    except (KeyError, TypeError, ValueError, ReviewError, AttributeError):
        reject('readings_changed')


def _anchors_match(model_table, anchors, *, row_offset=0, column_offset=0, compact=True):
    for anchor in anchors:
        row = anchor['row_index'] - 1 + row_offset
        column = anchor['column_index'] - 1 + column_offset
        if row < 0 or row >= len(model_table) or column < 0 or column >= len(model_table[row]):
            return False
        reading, old = model_table[row][column], anchor['old_text']
        if compact:
            reading, old = reading.replace(' ', ''), old.replace(' ', '')
        else:
            reading, old = reading.strip(' '), old.strip(' ')
        if reading != old:
            return False
    return True


def _ambiguous_anchor_axis(model_table, anchors, position, count, axis):
    # Existing literal repetition is resolved by the frozen grid and positions.
    # A new equivalence must not introduce an alternative row or column mapping.
    literal = _anchors_match(model_table, anchors, compact=False)
    for alternative in range(1, count + 1):
        if alternative == position:
            continue
        offset = {axis + '_offset': alternative - position}
        if (_anchors_match(model_table, anchors, **offset)
                and (not literal or not _anchors_match(model_table, anchors, compact=False, **offset))):
            return True
    return False


def _validate_refs(page, cell, tables, lines):
    q, r = cell['qwen_reading_ref'], cell['rapidocr_reading_ref']
    render_hash = page['render']['image_sha256']
    try:
        if (q['receipt_sha256'] != canonical_hash(page['qwen']) or r['receipt_sha256'] != canonical_hash(page['rapidocr'])
                or q['input_image_sha256'] != render_hash or r['input_image_sha256'] != render_hash
                or (q['row_index'], q['column_index']) != (cell['row_index'], cell['column_index'])
                or tables[q['table_index'] - 1][q['row_index'] - 1][q['column_index'] - 1] != q['text']
                or q['bbox'] != cell['cell_bbox']):
            reject('reading_reference_changed')
        # A model table index is bound through unchanged row/column witnesses,
        # including repeated-string candidates. Do not infer mapping from the new text.
        row_anchors = cell['ownership']['row_anchors']
        column_anchors = cell['ownership']['column_anchors']
        anchors = row_anchors + column_anchors
        matching = [index for index, model_table in enumerate(tables, 1) if _anchors_match(model_table, anchors)]
        if matching != [q['table_index']]:
            reject('reading_table_ambiguous')
        model_table = tables[q['table_index'] - 1]
        if (_ambiguous_anchor_axis(model_table, row_anchors, q['row_index'], len(model_table), 'row')
                or _ambiguous_anchor_axis(model_table, column_anchors, q['column_index'], max(map(len, model_table)), 'column')):
            reject('reading_table_ambiguous')
        indices = r['line_indices']
        if (indices != sorted(set(indices)) or r['lines'] != [lines[i - 1] for i in indices]
                or (r['location'] == 'unlocated') != (not indices)
                or any(not contains(cell['ownership']['observed_grid']['origin_box'], line['bbox'])
                       or not overlaps(cell['cell_bbox'], line['bbox']) for line in r['lines'])):
            reject('reading_reference_changed')
    except (IndexError, KeyError, TypeError):
        reject('reading_reference_changed')


def _pixel_box(box, render):
    if not box_valid(box):
        reject('invalid_region')
    x, y = render['width'] / 1000, render['height'] / 1000
    return [math.floor(box[0] * x), math.floor(box[1] * y), math.ceil(box[2] * x), math.ceil(box[3] * y)]


def _check_crop(box, pixel_box, digest, render, image):
    if _pixel_box(box, render) != pixel_box:
        reject('crop_geometry_changed')
    if image is not None:
        stream = BytesIO()
        image.crop(tuple(pixel_box)).save(stream, format='PNG')
        if sha256_uri(stream.getvalue()) != digest:
            reject('crop_changed')


def validate_page(pages, base, batch_id, png=None):
    from PIL import Image

    if len(pages) != 1:
        reject('one_page_required')
    page = pages[0]
    render = page['render']
    if render.get('source_sha256') != base['source_file_sha256']:
        reject('source_changed')
    tables, lines = _readings(page)
    image = None
    if png is not None:
        try:
            image = Image.open(BytesIO(png))
            if (image.format != 'PNG' or image.size != (render['width'], render['height'])
                    or image.mode != 'RGB' or sha256_uri(png) != render['image_sha256']):
                reject('source_image_changed')
            image.load()
        except (OSError, ValueError):
            reject('source_image_changed')
    seen_tables, seen_cells, seen_candidates, mapped_tables, boxes = set(), set(), set(), set(), []
    for table in page['tables']:
        table_id = table['table_id']
        if table_id in seen_tables:
            reject('duplicate_target')
        seen_tables.add(table_id)
        _check_crop(table['table_bbox'], table['table_crop_pixel_box'], table['table_crop_sha256'], render, image)
        reader_tables = {cell['qwen_reading_ref']['table_index'] for cell in table['cells']}
        if len(reader_tables) != 1 or reader_tables & mapped_tables:
            reject('reading_table_ambiguous')
        mapped_tables.update(reader_tables)
        positions = set()
        for cell in table['cells']:
            position = (cell['row_index'], cell['column_index'])
            if (cell['cell_id'] in seen_cells or cell['candidate_id'] in seen_candidates or position in positions
                    or any(overlaps(cell['cell_bbox'], box) for box in boxes)):
                reject('duplicate_target')
            seen_cells.add(cell['cell_id'])
            seen_candidates.add(cell['candidate_id'])
            positions.add(position)
            boxes.append(cell['cell_bbox'])
            if not contains(table['table_bbox'], cell['cell_bbox']):
                reject('invalid_region')
            _check_crop(cell['cell_bbox'], cell['crop_pixel_box'], cell['crop_sha256'], render, image)
            _validate_refs(page, cell, tables, lines)
            if cell['evidence_sha256'] != evidence_digest(base, batch_id, page, table, cell):
                reject('candidate_evidence_changed')


def _proof(payload):
    edit = {k: v for k, v in payload['edit'].items() if k not in ('proof_sha256', 'sealed_record_sha256', 'sealed_record')}
    return canonical_hash({**payload, 'edit': edit})


def _record(kind, value):
    raw = canonical_json(value)
    return {'version': RECORD_VERSION, 'record_kind': kind, 'raw_output': raw, 'output_sha256': sha256_uri(raw)}


def _proof_body(edit):
    return _record('cell_text_proof', {k: edit[k] for k in ('proof_sha256', 'candidate_manifest_sha256', 'final_resolution_sha256')})


def validate_portable(payload, *, png=None, sealed=True):
    edit, base = payload['edit'], payload['base']
    validate_page(edit['pages'], base, edit['review_batch_id'], png)
    manifest, finals = _final_index(edit['final_resolution'], edit['review_batch_id'], edit['candidate_manifest_sha256'])
    if (canonical_hash(edit['final_resolution']) != edit['final_resolution_sha256']
            or crop_manifest(edit['pages']) != payload['crop_hash']):
        reject('proof_changed')
    for _, table, cell in members(edit['pages']):
        adjudication = cell['adjudication']
        candidate = cell['candidate_id']
        if (manifest.get(candidate) != cell['evidence_sha256'] or finals.get(candidate) != adjudication):
            reject('final_adjudication_changed')
        history = next(d['history'] for d in edit['final_resolution']['decisions'] if d['candidate_id'] == candidate)
        for decision in history:
            _adjudication_matches(decision, table, cell, edit['review_batch_id'])
        if (adjudication['choice'] not in ('qwen', 'custom') or adjudication['basis'] != 'image_complete'
                or adjudication['original_text'] != cell['new_text'] or not _literal_valid(cell['new_text'])
                or cell['new_text'] == cell['old_text'] or sha256_uri(cell['old_text']) != cell['old_text_sha256']
                or (adjudication['choice'] == 'qwen' and cell['new_text'] != cell['qwen_reading_ref']['text'])):
            reject('adjudication_not_approved')
    if sealed:
        record = edit.get('sealed_record') or {}
        if (edit.get('proof_sha256') != _proof(payload) or canonical_hash(record) != edit.get('sealed_record_sha256')
                or set(record) != set(_proof_body(edit)) | {'seal'}
                or {k: v for k, v in record.items() if k != 'seal'} != _proof_body(edit)
                or not isinstance(record.get('seal'), str) or not re.fullmatch(r'[0-9a-f]{64}', record['seal'])):
            reject('seal_changed')


def _batch_path(batch_id, kind):
    # The name is derived from content rather than accepting a caller-supplied path.
    root = _root() / 'cell-text-batches'
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    return root / (canonical_hash(batch_id)[7:] + '.' + kind)


def lock_batch(conn, batch_id):
    # Transaction scope includes the activation pointer update and its commit.
    execute(conn, 'SELECT pg_advisory_xact_lock(%s)', (int(canonical_hash(batch_id)[7:23], 16) - 2**63,))


def _save_pointer(path, digest, *, immutable=False):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as temp:
        try:
            temp.write(digest)
            temp.flush()
            os.fchmod(temp.fileno(), 0o400)
            os.fsync(temp.fileno())
            if immutable:
                try:
                    os.link(temp.name, path)
                except FileExistsError:
                    if path.read_text() != digest:
                        reject('candidate_manifest_changed')
            else:
                os.replace(temp.name, path)
        finally:
            if os.path.exists(temp.name):
                os.unlink(temp.name)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _load_pointer(batch_id, kind):
    path = _batch_path(batch_id, kind)
    try:
        if path.is_symlink():
            reject('review_record_unavailable')
        record = _load_record(path.read_text())
        if record['record_kind'] != kind:
            reject('review_record_unavailable')
        return json.loads(record['raw_output'])
    except (OSError, KeyError, ValueError, ReviewError):
        reject('review_record_unavailable')


def freeze_candidates(conn, base, batch_id, pages, ir, png):
    """Trusted local review import, before sending candidates to reviewers."""
    lock_batch(conn, batch_id)
    pages = deepcopy(pages)
    for _, _, cell in members(pages):
        cell['evidence_sha256'] = 'sha256:' + '0' * 64
    try:
        pages = [CandidatePage.model_validate(page).model_dump() for page in pages]
    except ValidationError:
        reject('candidate_manifest_invalid')
    pages.sort(key=lambda page: page['page_no'])
    for page in pages:
        page['tables'].sort(key=lambda table: table['table_id'])
        for table in page['tables']:
            table['cells'].sort(key=lambda cell: (cell['row_index'], cell['column_index'], cell['cell_id']))
    # Normalize the candidate representation before signing its digest.
    for page, table, cell in members(pages):
        cell['evidence_sha256'] = evidence_digest(base, batch_id, page, table, cell)
    validate_page(pages, base, batch_id, png)
    validate_targets(ir, pages)
    snapshot = {'base': base, 'pages': pages, 'review_batch_id': batch_id}
    digest = _save_record(_record('candidates', snapshot))
    _save_pointer(_batch_path(batch_id, 'candidates'), digest, immutable=True)
    return snapshot


def import_final_resolution(conn, batch_id, resolution):
    """Trusted main-session import. Every candidate's current decision is explicit."""
    lock_batch(conn, batch_id)
    snapshot = _load_pointer(batch_id, 'candidates')
    entries = manifest_entries(snapshot['pages'])
    try:
        resolution = FinalResolution.model_validate(resolution).model_dump()
    except ValidationError:
        reject('final_index_changed')
    _final_index(resolution, batch_id, canonical_hash(entries))
    by_candidate = {d['candidate_id']: d for d in resolution['decisions']}
    for _, table, cell in members(snapshot['pages']):
        for adjudication in by_candidate[cell['candidate_id']]['history']:
            _adjudication_matches(adjudication, table, cell, batch_id)
    path = _batch_path(batch_id, 'final_resolution')
    if path.exists():
        prior = _load_pointer(batch_id, 'final_resolution')
        for old, current in zip(prior['decisions'], resolution['decisions']):
            if current['history'][:len(old['history'])] != old['history']:
                reject('adjudication_history_changed')
    digest = _save_record(_record('final_resolution', resolution))
    _save_pointer(path, digest)
    return canonical_hash(resolution)


def check_current(conn, payload, *, sealed=True):
    edit = payload['edit']
    batch_id = edit['review_batch_id']
    lock_batch(conn, batch_id)
    snapshot = _load_pointer(batch_id, 'candidates')
    resolution = _load_pointer(batch_id, 'final_resolution')
    if snapshot['base'] != payload['base'] or resolution != edit['final_resolution']:
        reject('final_index_changed')
    frozen = {cell['candidate_id']: (page, table, cell) for page, table, cell in members(snapshot['pages'])}
    for page, table, cell in members(edit['pages']):
        item = frozen.get(cell['candidate_id'])
        if item is None:
            reject('candidate_evidence_changed')
        for current, old, ignored in zip((page, table, cell), item,
                                         (('tables',), ('cells',), ('new_text', 'adjudication'))):
            if ({k: v for k, v in current.items() if k not in ignored} !=
                    {k: v for k, v in old.items() if k not in ignored}):
                reject('candidate_evidence_changed')
    if sealed:
        try:
            record = _load_record(edit['sealed_record_sha256'])
        except ReviewError:
            reject('seal_changed')
        if record != _proof_body(edit):
            reject('seal_changed')


def seal_preview(conn, payload, png):
    validate_portable(payload, png=png, sealed=False)
    check_current(conn, payload, sealed=False)
    edit = payload['edit']
    edit['proof_sha256'] = _proof(payload)
    digest = _save_record(_proof_body(edit))
    edit['sealed_record_sha256'] = digest
    edit['sealed_record'] = json.loads((_root() / 'records' / (digest[7:] + '.json')).read_text())
    validate_portable(payload, png=png)


def validate_matrix(table, cells):
    from app.services.document_mineru_ir_service import assign_table_header_paths

    clone = deepcopy(cells)
    if assign_table_header_paths(clone) != table.get('header_rows_json') or clone != cells:
        reject('stale_header_path')
    matrix = expand_table_slot_map(table, cells)
    if (matrix['matrix_status'] != 'matrix_safe' or any(table.get(field) != matrix[key] for field, key in (
        ('matrix_status', 'matrix_status'), ('row_count', 'row_count'), ('column_count', 'column_count'),
        ('slot_map_unknown_reasons', 'unknown_reasons'), ('slot_map_hash', 'slot_map_hash'), ('slot_map', 'slots')))):
        reject('stale_slot_map')
    return matrix


def _render_frame(render):
    rect, rotation = render['page_rect'], render['rotation']
    size = [rect[2] - rect[0], rect[3] - rect[1]]
    return {'pdf_rotation': rotation, 'width_px': render['width'], 'height_px': render['height'],
            'render_spec': {'page_rect': rect, 'scale': render['zoom'],
                            'unrotated_page_size': size[::-1] if rotation in (90, 270) else size}}


def _member_bbox(member, render):
    # MinerU IR tables can omit the coordinate tag on their copied source box.
    value = member
    if not member.get('bbox_space') and member.get('parser') == 'mineru_structured_content':
        value = {**member, 'bbox_space': 'mineru_normalized_1000'}
    return page_image_bbox(value, _render_frame(render))[0]


def _span_box(grid, member):
    x, y = grid['column_edges'], grid['row_edges']
    r, c = member['row_index'] - 1, member['column_index'] - 1
    return [x[c], y[r], x[c + member['colspan']], y[r + member['rowspan']]]


def _positions(member):
    return tuple(member[k] for k in ('row_index', 'column_index', 'rowspan', 'colspan'))


def _verify_ownership(table, cells, target, evidence, render, table_bbox, edited):
    ownership = evidence['ownership']
    grid = ownership['observed_grid']
    x, y = grid['column_edges'], grid['row_edges']
    if (len(x) != table['column_count'] + 1 or len(y) != table['row_count'] + 1
            or x != sorted(set(x)) or y != sorted(set(y)) or not grid['visible_boundaries']
            or not contains(table_bbox, [x[0], y[0], x[-1], y[-1]])
            or _positions(grid) != _positions(target) or grid['origin_box'] != _span_box(grid, target)
            or not contains(grid['origin_box'], evidence['cell_bbox'])):
        reject('ownership_grid_changed')
    by_id = {c['cell_id']: c for c in cells}
    for member in cells:
        known = _member_bbox(member, render)
        if member.get('bbox') is not None and known is None:
            reject('ownership_grid_changed')
        if known is not None and not contains(_span_box(grid, member), known, tolerance=2):
            reject('ownership_grid_changed')
        if member is not target and known is not None and overlaps(known, evidence['cell_bbox']):
            reject('ownership_ambiguous')
    known = _member_bbox(target, render)
    if known is not None and not contains(known, evidence['cell_bbox']):
        reject('ownership_ambiguous')
    for axis, orthogonal in (('row', 'column'), ('column', 'row')):
        anchors = ownership[axis + '_anchors']
        if len({a['cell_id'] for a in anchors}) != len(anchors):
            reject('ownership_anchor_changed')
        axis_start, axis_span = axis + '_index', 'rowspan' if axis == 'row' else 'colspan'
        orth_start, orth_span = orthogonal + '_index', 'rowspan' if orthogonal == 'row' else 'colspan'
        for anchor in anchors:
            source = by_id.get(anchor['cell_id'])
            if (source is None or source['cell_id'] in edited or source['text'] != anchor['old_text']
                    or not source['text'].strip() or _positions(source) != _positions(anchor)
                    or not box_valid(anchor['bbox']) or not contains(_span_box(grid, source), anchor['bbox'])
                    or not (source[axis_start] < target[axis_start] + target[axis_span]
                            and target[axis_start] < source[axis_start] + source[axis_span])
                    or (source[orth_start] < target[orth_start] + target[orth_span]
                        and target[orth_start] < source[orth_start] + source[orth_span])):
                reject('ownership_anchor_changed')
            known = _member_bbox(source, render)
            if known is not None and not contains(known, anchor['bbox']):
                reject('ownership_anchor_changed')


def validate_targets(ir, pages):
    from app.services import document_local_table_repair as local
    from app.services.document_page_repair_v2 import supplement_dependencies

    ids = Counter(c['cell_id'] for c in ir['table_cells'])
    edited = {cell['cell_id'] for _, _, cell in members(pages)}
    dependencies = supplement_dependencies(ir)
    targets = []
    for page in pages:
        render = page['render']
        for evidence in page['tables']:
            matching = [t for t in ir['tables'] if t['table_id'] == evidence['table_id']]
            if len(matching) != 1:
                reject('target_table_changed')
            table = matching[0]
            cells = local.structure._cells(ir, table['table_id'])
            bbox = _member_bbox(table, render)
            if (table.get('matrix_status') != 'matrix_safe' or (table.get('page_numbers') or [table.get('page_no')]) != [page['page_no']]
                    or local.table_hash(ir, table) != evidence['table_hash'] or bbox is None or bbox != evidence['table_bbox']
                    or table['table_id'] in dependencies or table.get('source_item_id') in dependencies
                    or any(c['cell_id'] in dependencies or c.get('row_id') in dependencies for c in cells)):
                reject('target_table_changed')
            if any(other is not table and page['page_no'] in (other.get('page_numbers') or [other.get('page_no')])
                   and (other_box := _member_bbox(other, render)) is not None and overlaps(bbox, other_box)
                   for other in ir['tables']):
                reject('ownership_ambiguous')
            validate_matrix(table, cells)
            by_id = {c['cell_id']: c for c in cells}
            for cell in evidence['cells']:
                target = by_id.get(cell['cell_id'])
                if (target is None or ids[cell['cell_id']] != 1 or target['page_no'] != page['page_no']
                        or _positions(target) != _positions(cell) or target['cell_value_state'] != CELL_SOURCE_VALUE
                        or not target['text'].strip() or target['text'] != cell['old_text']
                        or target['text_hash'] != cell['old_text_sha256'] or sha256_uri(target['text']) != target['text_hash']):
                    reject('target_cell_changed')
                _verify_ownership(table, cells, target, cell, render, bbox, edited)
            targets.append((table, evidence))
    return targets


TABLE_HASH_FIELDS = ('table_id', 'source_item_id', 'page_no', 'page_numbers', 'order_index', 'page_order_index',
                     'page_order_index_by_page', 'bbox', 'fragment_bboxes', 'deduplicated_header_rows', 'caption',
                     'footnote', 'reviewed_table_notes', 'source_block_ids', 'caption_block_ids', 'footnote_block_ids',
                     'header_rows_json', 'row_count', 'column_count', 'structure_status', 'matrix_status',
                     'slot_map_unknown_reasons', 'slot_map_hash', 'parser', 'image_sources', 'html_hashes',
                     'raw_artifact_hash', 'repair_hash')
CELL_HASH_FIELDS = ('table_id', 'cell_id', 'page_no', 'row_index', 'column_index', 'rowspan', 'colspan', 'is_header',
                    'cell_value_state', 'bbox', 'locator', 'source', 'text_hash', 'header_path_json')


def asset_hash(table, cells):
    return canonical_hash({**{k: table.get(k) for k in TABLE_HASH_FIELDS}, 'cells': [
        {k: cell.get(k) for k in CELL_HASH_FIELDS}
        for cell in sorted(cells, key=lambda c: (c['row_index'], c['column_index'], c['cell_id']))]})


def derive(ir, payload, repair_hash):
    from app.services.document_page_repair_structure import _cell_markers, _marker
    from app.services.document_mineru_ir_service import assign_table_header_paths
    from app.services.document_retrieval_projection_service import _table_footnotes_for_row
    from app.services.document_distillation_ir_service import rebuild_document_ir_derived_fields
    from app.services.document_local_table_repair import structure

    validate_portable(payload)
    edit = payload['edit']
    targets = validate_targets(ir, edit['pages'])
    repaired = deepcopy(ir)
    by_table = {t['table_id']: t for t in repaired['tables']}
    for original, evidence in targets:
        table = by_table[original['table_id']]
        cells = structure._cells(repaired, table['table_id'])
        old_cells = structure._cells(ir, table['table_id'])
        changes = {c['cell_id']: c['new_text'] for c in evidence['cells']}
        for cell in cells:
            if cell['cell_id'] in changes:
                for note in (original.get('reviewed_table_notes') or {}).values():
                    marker = _marker(note.get('marker'))
                    if (marker and cell['cell_id'] in (note.get('cell_ids') or [])
                            and (marker in _cell_markers(cell['text'])) != (marker in _cell_markers(changes[cell['cell_id']]))):
                        reject('note_binding_changed')
                cell['text'] = changes[cell['cell_id']]
                cell['text_hash'] = sha256_uri(cell['text'])
        if assign_table_header_paths(cells) != original['header_rows_json']:
            reject('header_topology_changed')
        apply_table_matrix_contract(table, cells)
        validate_matrix(table, cells)
        for before, after in zip(original['slot_map'], table['slot_map']):
            if ({k: v for k, v in before.items() if k not in ('text', 'header_path_json')} !=
                    {k: v for k, v in after.items() if k not in ('text', 'header_path_json')}
                    or [{k: v for k, v in p.items() if k != 'text'} for p in before['header_path_json']] !=
                    [{k: v for k, v in p.items() if k != 'text'} for p in after['header_path_json']]):
                reject('slot_topology_changed')
        old_by_id = {c['cell_id']: c for c in old_cells}
        new_by_id = {c['cell_id']: c for c in cells}
        for row in ir.get('table_rows', []):
            if row['table_id'] == table['table_id'] and (_table_footnotes_for_row(original, row, old_by_id) !=
                                                          _table_footnotes_for_row(table, row, new_by_id)):
                reject('note_binding_changed')
        table['repair_hash'] = repair_hash
        table['table_asset_hash'] = asset_hash(table, cells)
    repaired['parser_sources'] = list(dict.fromkeys([*(repaired.get('parser_sources') or []), 'manual_structure_repair']))
    return rebuild_document_ir_derived_fields(repaired), {table['table_id'] for table, _ in targets}, set()
