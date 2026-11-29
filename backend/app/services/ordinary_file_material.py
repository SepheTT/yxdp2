"""Exact material inventory for one ordinary attachment.

This layer never grants a citation. Transport and the result reader consume
the inventory separately, after binding it to the persisted run.
"""
from dataclasses import dataclass
import hashlib
from io import BytesIO
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

from app.core.database import fetch_all, fetch_one, loads_json
from app.services import document_material_quality as quality
from app.services.skill_brief import digest

SUFFIXES = ('.pdf', '.docx', '.txt', '.md')
MAX_SOURCE_BYTES = 20 * 1024 * 1024
MAX_DOCX_EXPANDED_BYTES = 40 * 1024 * 1024
MAX_UNIT_CHARS = 4000
MAX_UNITS = 5000
PARSER_REVISION = 'ordinary-file/v1'
_MD_HEADING = re.compile(r'^ {0,3}#{1,6}[ \t]+(?P<title>.+?)\s*#*\s*$')
_PARAGRAPH_BREAK = re.compile(r'\n[ \t]*\n')


def _sha(value):
    return hashlib.sha256(value).hexdigest()


@dataclass(frozen=True)
class MaterialUnit:
    key: str
    ordinal: int
    locator: dict
    text: str

    def manifest(self):
        return dict(unit_key=self.key, ordinal=self.ordinal, locator=self.locator,
                    length=len(self.text), hash=_sha(self.text.encode()))


@dataclass(frozen=True)
class Material:
    file_id: str
    file_sha256: str
    name: str
    path: Path
    identity: dict
    units: tuple[MaterialUnit, ...]
    gaps: tuple[dict, ...]

    def manifest(self):
        payload = dict(file_id=self.file_id, file_sha256=self.file_sha256, parser_revision=PARSER_REVISION,
            source_identity=self.identity, units=[unit.manifest() for unit in self.units], gaps=list(self.gaps))
        return dict(payload, material_revision=digest(payload))

    def slice(self, ordinal, start):
        """One bounded, half-open window; only a caller-bound cursor selects it."""
        if type(ordinal) is not int or type(start) is not int or not 1 <= ordinal <= len(self.units):
            raise ValueError('ordinary_file_cursor_invalid')
        unit = self.units[ordinal - 1]
        if not 0 <= start < len(unit.text):
            raise ValueError('ordinary_file_cursor_invalid')
        end = min(start + MAX_UNIT_CHARS, len(unit.text))
        next_position = ((ordinal, end) if end < len(unit.text)
                         else (ordinal + 1, 0) if ordinal < len(self.units) else None)
        return unit, start, end, next_position


def _text_units(raw, *, markdown):
    decoded = raw.decode('utf-8-sig', errors='strict').replace('\r\n', '\n').replace('\r', '\n')
    if '\x00' in decoded:
        raise ValueError('ordinary_file_text_encoding_invalid')
    title = None
    fence = None
    for text in _PARAGRAPH_BREAK.split(decoded):
        if not text.strip():
            continue
        if not markdown:
            yield {'kind': 'paragraph'}, text
            continue
        body = []
        for line in text.split('\n'):
            delimiter = re.match(r'^ {0,3}(\x60{3,}|~{3,})', line)
            if delimiter and fence is None:
                fence = delimiter[1]
            elif delimiter and delimiter[1].startswith(fence) and not line[delimiter.end():].strip():
                fence = None
            heading = _MD_HEADING.match(line) if not fence else None
            if heading:
                if any(line.strip() for line in body):
                    yield {'kind': 'paragraph', 'title': title}, '\n'.join(body)
                title = heading['title'][:160]
                yield {'kind': 'heading', 'title': title}, line
                body = []
            else:
                body.append(line)
        if any(line.strip() for line in body):
            yield {'kind': 'paragraph', 'title': title}, '\n'.join(body)


def _docx_units(raw):
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    with ZipFile(BytesIO(raw)) as archive:
        if sum(item.file_size for item in archive.infolist()) > MAX_DOCX_EXPANDED_BYTES:
            raise ValueError('ordinary_file_archive_limit')
    document = Document(BytesIO(raw))
    title = None
    for index, child in enumerate(document.element.body, 1):
        if child.tag == qn('w:p'):
            paragraph = Paragraph(child, document)
            text = paragraph.text
            style = paragraph.style.name if paragraph.style else ''
            kind = 'heading' if style.startswith('Heading ') else 'paragraph'
            if text.strip():
                if kind == 'heading':
                    title = text.strip()[:160]
                yield {'kind': kind, 'title': title, 'block': index}, text
        elif child.tag == qn('w:tbl'):
            table = Table(child, document)
            seen = set()
            for row_index, row in enumerate(table.rows, 1):
                for cell_index, cell in enumerate(row.cells, 1 + getattr(row, 'grid_cols_before', 0)):
                    # Word repeats a merged cell at each covered grid position.
                    if cell._tc in seen:
                        continue
                    seen.add(cell._tc)
                    text = '\n'.join(paragraph.text for paragraph in cell.paragraphs)
                    if text.strip():
                        yield {'kind': 'table_cell', 'title': title, 'block': index,
                               'row': row_index, 'column': cell_index}, text
        if child.tag not in (qn('w:p'), qn('w:tbl'), qn('w:sectPr')) or child.xpath(
                './/w:drawing | .//w:object | .//w:pict | .//w:ins | .//w:del | .//w:sdt | .//w:tc/w:tbl | '
                './/w:footnoteReference | .//w:endnoteReference'):
            yield {'kind': 'unrepresented_docx_content', 'block': index}, None
    if document.element.body.xpath('.//w:headerReference | .//w:footerReference'):
        yield {'kind': 'unrepresented_docx_margin_content'}, None


def _local_units(path, suffix, file_sha256):
    from lxml.etree import XMLSyntaxError

    with path.open('rb') as file:
        raw = file.read(MAX_SOURCE_BYTES + 1)
    if len(raw) > MAX_SOURCE_BYTES:
        return [], [dict(kind='file_extraction_limit')]
    if _sha(raw) != file_sha256:
        raise ValueError('ordinary_file_source_changed')
    units, gaps = [], []
    try:
        parts = _docx_units(raw) if suffix == '.docx' else _text_units(raw, markdown=suffix == '.md')
        for index, (locator, text) in enumerate(parts, 1):
            if index > MAX_UNITS:
                gaps.append(dict(kind='file_extraction_limit', from_unit=index))
                break
            if text is None:
                gaps.append(locator)
            else:
                units.append(MaterialUnit(f'part-{index}', len(units) + 1, locator, text))
    except (UnicodeError, BadZipFile, KeyError, XMLSyntaxError) as exc:
        raise ValueError('ordinary_file_extraction_failed') from exc
    return units, gaps


def _pdf_units(conn, *, file_id, user_id, is_admin):
    from app.services.document_retrieval_gateway import (
        AuthorizationContext, DocumentRetrievalGatewayError, RequestedScope, open_canonical_children,
        resolve_retrieval_scope,
    )
    from app.services.tool_runtime.read_skill_kb_section_tool import ordered_children

    rows = fetch_all(conn, 'SELECT doc_id FROM kb_documents WHERE source_file_id=%s', (file_id,))
    if len(rows) != 1:
        raise ValueError('ordinary_file_pdf_projection_required')
    doc_id = rows[0]['doc_id']
    context = AuthorizationContext(kind='user_chat', actor_user_id=user_id)
    try:
        scope = resolve_retrieval_scope(conn, context, RequestedScope(requested_doc_ids=(doc_id,)))
    except DocumentRetrievalGatewayError:
        scope = None
    exact = next((source for source in scope.canonical_scopes if source.doc_id == doc_id), None) if scope else None
    if exact is None:
        gaps = quality.unavailable_page_gaps(conn, user_id=user_id, is_admin=is_admin, file_id=file_id, doc_id=doc_id)
        if not gaps:
            raise ValueError('ordinary_file_pdf_projection_required')
        return gaps[0]['identity'], [], gaps
    identity = quality.identity(conn, exact)
    excluded = quality.excluded_document_pages(conn, exact)
    expected = [row for row in ordered_children(conn, exact) if row['page_no'] not in excluded]
    gaps = [dict(kind='ocr_page_unreliable', page_no=page) for page in sorted(excluded)]
    if len(expected) > MAX_UNITS:
        gaps.append(dict(kind='file_extraction_limit', from_unit=MAX_UNITS + 1))
    units = []
    for offset in range(0, min(len(expected), MAX_UNITS), 8):
        selected = expected[offset:min(offset + 8, MAX_UNITS)]
        ids = [row['kb_chunk_id'] for row in selected]
        payload = open_canonical_children(conn, resolved_scope=scope, exact_scope=exact, chunk_ids=ids)
        by_id = {hit['chunk_id']: hit for hit in payload}
        for row in selected:
            key = row['kb_chunk_id']
            hit = by_id.get(key) or {}
            if not hit.get('text'):
                gaps.append(dict(kind='source_window_unavailable', page_no=row['page_no'], unit_key=key))
                continue
            evidence_hash = hit.get('evidence_text_hash') or (hit.get('source_identity') or {}).get('evidence_text_hash')
            units.append(MaterialUnit(key, len(units) + 1,
                dict(kind='chunk', page_no=row['page_no'], evidence_text_hash=evidence_hash), hit['text']))
    originals = fetch_all(conn, '''SELECT block_id AS unit_id,'block' AS unit_kind,page_no,role_hint FROM document_blocks
        WHERE parse_run_id=%s UNION ALL SELECT table_id AS unit_id,'table' AS unit_kind,page_no,NULL AS role_hint
        FROM document_tables WHERE parse_run_id=%s''', (exact.active_parse_run_id, exact.active_parse_run_id))
    available = {unit.key for unit in units}
    missing, _ = quality.original_unit_coverage([row for row in originals if row['page_no'] not in excluded],
        [row for row in expected if row['kb_chunk_id'] in available])
    gaps.extend(dict(kind='unmapped_original_unit', page_no=row['page_no'], unit_key=row['unit_id']) for row in missing)
    return identity, units, gaps


def open_material(conn, *, file_id, user_id):
    from app.services.material_blocks.supplements import readable_file
    from app.services.patient_record_run_context import load_user

    actor = load_user(conn, user_id)
    file, path = readable_file(conn, file_id, actor)
    if file.get('source_channel') not in ('library_upload', 'kb_submission', 'document_distillation',
                                         'legacy', 'kb_upload', 'system_kb_upload'):
        raise ValueError('ordinary_file_library_selection_required')
    name = file['original_name']
    suffix = Path(name).suffix.lower()
    if suffix not in SUFFIXES:
        raise ValueError('ordinary_file_type_unsupported')
    if suffix == '.pdf':
        identity, units, gaps = _pdf_units(conn, file_id=file_id, user_id=user_id, is_admin=actor.role == 'admin')
    else:
        identity = dict(kind='extracted_file', format=suffix[1:])
        units, gaps = _local_units(path, suffix, file['file_sha256'])
    if not units and not gaps:
        gaps = [dict(kind='no_readable_units')]
    return Material(file_id, file['file_sha256'], name, path, identity, tuple(units), tuple(gaps))


def read_persisted_file_unit(conn, *, run_id, user_id, source):
    from app.services.workspace_material_binding import KEY

    row = fetch_one(conn, '''SELECT run_id, user_id, skill_id, skill_version_id, run_purpose, options_json
                           FROM general_runs WHERE run_id=%s''', (run_id,))
    locator = source['file_locator']
    binding = (loads_json((row or {}).get('options_json'), {}) or {}).get(KEY) or {}
    expected = (binding.get('private') or {}).get('manifest') or {}
    if (not row or source['origin_run_id'] != run_id or binding.get('schema_version') != 'workspace_material_binding/v1'
            or binding.get('run_id') != row['run_id'] or binding.get('actor_id') != row['user_id']
            or binding.get('skill_id') != row['skill_id'] or binding.get('version_id') != row['skill_version_id']
            or binding.get('purpose') != row['run_purpose']
            or any(expected.get(k) != locator[k] for k in ('file_id', 'file_sha256', 'material_revision', 'parser_revision'))):
        raise ValueError('ordinary_file_saved_source_unavailable')
    material = open_material(conn, file_id=locator['file_id'], user_id=user_id)
    if material.manifest() != expected or not 1 <= locator['ordinal'] <= len(material.units):
        raise ValueError('ordinary_file_saved_source_unavailable')
    unit = material.units[locator['ordinal'] - 1]
    if (locator['unit_key'] != unit.key or not 0 <= locator['start'] < locator['end'] <= len(unit.text)
            or source['excerpt'] != unit.text[locator['start']:locator['end']]):
        raise ValueError('ordinary_file_saved_source_unavailable')
    return material
