"""Bounded identity proposals. Nothing in this module implicitly attaches an upload."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import hashlib
import html
import json
from pathlib import Path
import re
import tempfile
import uuid

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso
from app.core.config import get_settings
from app.core.storage import require_local_path
from app.services.knowledge_ocr_policy_service import ocr_transmission_authorized

FIELDS = Literal['hospital', 'source', 'name', 'medical_record_no', 'inpatient_no',
                 'admission_count', 'outpatient_no', 'national_id', 'admission_date', 'manual_no']
NUMBER_FIELDS = {'medical_record_no', 'inpatient_no', 'outpatient_no', 'national_id', 'manual_no'}
DEFAULT_CONFIG = {'version': 'patient_identity_v1',
                  'priority': ['medical_record_no+admission_count', 'inpatient_no', 'manual_no']}
TASK_NAME = 'patient_record_identity_v1'


class IdentityValue(BaseModel):
    model_config = ConfigDict(extra='forbid')
    field: FIELDS
    value: str = Field(min_length=1, max_length=200)
    candidate_id: str | None = None


class ConfirmationBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(ge=1)
    action: Literal['new', 'append']
    values: list[IdentityValue] = Field(min_length=1, max_length=50)
    modification_basis: str | None = Field(default=None, max_length=2000)
    encounter_id: str | None = None
    encounter_revision: int | None = Field(default=None, ge=1)


class ModelValue(BaseModel):
    field: FIELDS
    value: str
    snippet: str


class ModelCandidates(BaseModel):
    candidates: list[ModelValue]


def _setting(conn, key: str, default: dict) -> dict:
    row = fetch_one(conn, 'SELECT setting_value_json FROM system_settings WHERE setting_key=%s', (key,))
    if not row:
        return default.copy()
    value = json.loads(row['setting_value_json'])
    if not isinstance(value, dict):
        raise ValueError('INVALID_IDENTITY_CONFIG')
    return value


def identity_config(conn) -> dict:
    value = _setting(conn, 'patient_record_identity_config', DEFAULT_CONFIG)
    if (not value.get('version') or not isinstance(value.get('priority'), list)
            or sorted(value['priority']) != sorted(DEFAULT_CONFIG['priority'])):
        raise ValueError('INVALID_IDENTITY_CONFIG')
    # The digest prevents an edited rule set from reusing an indistinguishable version.
    digest = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]
    return {**value, 'config_version': f"{value['version']}:{digest}"}


def _authorize_transmission(policy: dict, kind: str, endpoint: str):
    item = policy.get(kind) or {}
    if (not item.get('configured') or not ocr_transmission_authorized(item)
            or item.get('endpoint', '').rstrip('/') != endpoint.rstrip('/')):
        raise ValueError(f'{kind.upper()}_NOT_AUTHORIZED')


def normalize(field: str, value: str) -> str:
    # Preserve leading zeros and all identifier punctuation; avoid fuzzy identity joins.
    value = value.strip()
    if field == 'admission_count' and re.fullmatch(r'[0-9]+', value):
        return str(int(value))
    return value


def ground_candidates(page: dict, proposals: list[dict], *, method: str) -> list[dict]:
    text = page['text']
    result = []
    for proposal in proposals:
        try:
            item = ModelValue.model_validate(proposal)
        except ValueError:
            continue
        if (not item.value.strip() or not item.snippet.strip() or item.value not in item.snippet
                or item.snippet not in text):
            continue
        if not _valid_value(item.field, item.value):
            continue
        if item.field == 'hospital' and not any(
                line.strip() == item.value and _hospital_heading(line) for line in text.splitlines()):
            continue
        # Coordinates are never accepted from a model; only parser-owned blocks.
        refs = [b for b in page.get('blocks', []) if item.snippet in b.get('text', '') and b.get('bbox')]
        data = {'field': item.field, 'value': item.value, 'snippet': item.snippet,
                'page_no': page['page_no'], 'method': method, 'source': page.get('source', 'text'),
                'locations': refs, 'page_geometry': page.get('geometry')}
        data['candidate_id'] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:24]
        if data not in result:
            result.append(data)
    return result


# Horizontal whitespace only: OCR text rules must never jump to another line.
ADMISSION_DATE_PATTERN = r'([0-9]{4})[ \t]*(?:年|[-/.])[ \t]*([0-9]{1,2})[ \t]*(?:月|[-/.])[ \t]*([0-9]{1,2})[ \t]*日?'
VALUE_PATTERNS = {
    'medical_record_no': r'[A-Za-z0-9][A-Za-z0-9._/-]*(?![^\s\u4e00-\u9fff])',
    'inpatient_no': r'[A-Za-z0-9][A-Za-z0-9._/-]*(?![^\s\u4e00-\u9fff])',
    'outpatient_no': r'[A-Za-z0-9][A-Za-z0-9._/-]*(?![^\s\u4e00-\u9fff])',
    'national_id': r'(?:[0-9]{17}[0-9Xx]|[0-9]{15})(?![A-Za-z0-9])',
    'admission_date': ADMISSION_DATE_PATTERN,
}
LABELS = {
    'medical_record_no': r'病案号', 'inpatient_no': r'住院号',
    'outpatient_no': r'门(?:\(急\)|（急）)?诊号',
    'national_id': r'身份证(?:件)?号(?:码)?',
    'admission_date': r'入院(?:日期|时间)',
}


def _hospital_heading(line: str) -> bool:
    # Match the entire heading, never a substring in a sentence.
    return bool(re.fullmatch(r'[\u4e00-\u9fff]{2,35}医院', line.strip()))


def parse_admission_date(value: str) -> date | None:
    match = re.fullmatch(ADMISSION_DATE_PATTERN, value)
    if not match:
        return None
    try:
        return date(*map(int, match.groups()))
    except ValueError:
        return None


def _valid_value(field: str, value: str) -> bool:
    if field == 'admission_date':
        return parse_admission_date(value) is not None
    if field in {'medical_record_no', 'inpatient_no', 'outpatient_no'}:
        return bool(re.fullmatch(VALUE_PATTERNS[field], value)) and len(re.findall(r'[0-9]', value)) >= 4
    if field in VALUE_PATTERNS:
        return bool(re.fullmatch(VALUE_PATTERNS[field], value))
    if field == 'admission_count':
        return bool(re.fullmatch(r'[0-9]+|[零〇一二两三四五六七八九十百千]+', value))
    return True


def extract_rules(page: dict) -> list[dict]:
    patterns = {field: label + r'[ \t]*[:：]?[ \t]*(' + VALUE_PATTERNS[field] + ')'
                for field, label in LABELS.items()}
    patterns.update({
        'admission_count': r'第[ \t]*([0-9]+|[零〇一二两三四五六七八九十百千]+)[ \t]*次[ \t]*(?:住院|入院)',
        'name': r'(?:^|[ \t])姓名[ \t]*[:：][ \t]*([^\s:：_]{2,20})(?=[ \t]|$)',
        'source': r'(?:来源|来源机构)[ \t]*[:：][ \t]*([^\s:：]{2,80})',
    })
    proposals = []
    for line in page['text'].splitlines():
        if _hospital_heading(line):
            proposals.append({'field': 'hospital', 'value': line.strip(), 'snippet': line})
        for field, pattern in patterns.items():
            for match in re.finditer(pattern, line):
                proposals.append({'field': field, 'value': match.group(1), 'snippet': match.group(0)})
    result = ground_candidates(page, proposals, method='rule')
    # Same-row matches above already choose the immediately adjacent value. Only
    # labels with no value before the next label may search a bounded row below.
    for block in page.get('blocks', []):
        if block.get('coordinate_space') != 'pymupdf_points' or not block.get('char_boxes'):
            continue
        for field, label in LABELS.items():
            for match in re.finditer(label + r'[ \t]*[:：]?[ \t]*', block['text']):
                remainder = block['text'][match.end():].strip()
                if remainder and not any(re.match(label, remainder) for label in LABELS.values()):
                    continue
                # Layout whitespace up to the next column is not label width.
                label_end = match.start() + len(match.group().rstrip())
                boxes = block['char_boxes'][match.start():label_end]
                x0 = min(b[0] for b in boxes)
                x1 = max(b[2] for b in boxes)
                y1 = max(b[3] for b in boxes)
                height = max(b[3] - b[1] for b in boxes)
                below = []
                for other in page['blocks']:
                    if other is block or not other.get('char_boxes'):
                        continue
                    # Inspect tokens at this column, not just the first token of
                    # the whole row (a row may contain several form columns).
                    for value in re.finditer(VALUE_PATTERNS[field], other['text']):
                        if value.start() and not other['text'][value.start() - 1].isspace():
                            continue
                        ox0, oy0, _, _ = other['char_boxes'][value.start()]
                        if not (0 <= oy0 - y1 <= height * 1.5 and x0 - height <= ox0 <= x1):
                            continue
                        if _valid_value(field, value.group()):
                            below.append((oy0 - y1, abs(ox0 - x0), other, value.group()))
                if below:
                    _, _, other, value = min(below, key=lambda b: b[:2])
                    result.extend(ground_candidates({**page, 'blocks': [other]}, [
                        {'field': field, 'value': value, 'snippet': value}], method='rule'))
    return result


def validate_model_meta(meta: dict):
    if (meta.get('llm_mode') not in {'remote', 'remote_exact'} or meta.get('remote_error')
            or meta.get('validation_error') or any(
                'fallback' in str(t.get('name', '')) or 'mock' in str(t.get('source', ''))
                for t in meta.get('tool_calls', []))):
        raise ValueError('MODEL_FALLBACK_REJECTED')


def model_candidates(page: dict, version_id: str, policy: dict) -> tuple[list[dict], dict]:
    from app.services.patient_record_models import call_model
    data, meta = call_model(TASK_NAME, {'page_no': page['page_no'], 'text': page['text']},
                            ModelCandidates, version_id, policy)
    return ground_candidates(page, data.get('candidates', []), method='model'), {
        k: meta.get(k) for k in ('llm_mode', 'model_id', 'provider_id', 'config_version', 'prompt_hash')}


def _visual_text_blocks(page) -> list[dict]:
    """Reorder exact parser glyphs geometrically, inserting layout whitespace.

    PyMuPDF returns unrotated coordinates. Pair in that reading frame, and keep
    rotated display boxes plus both transforms for consumers of page locations.
    """
    import fitz
    chars = [c for b in page.get_text('rawdict')['blocks'] for line in b.get('lines', [])
             for span in line['spans'] for c in span['chars'] if not c['c'].isspace()]
    rows = []
    for char in sorted(chars, key=lambda c: (c['bbox'][1], c['bbox'][0])):
        x0, y0, x1, y1 = char['bbox']
        matching = []
        for row in rows:
            # Compare against the row's first glyph, avoiding chained overlap
            # across adjacent lines. Mixed font sizes may share a baseline.
            _, ry0, _, ry1 = row[0]['bbox']
            overlap = min(y1, ry1) - max(y0, ry0)
            if overlap >= .5 * min(y1 - y0, ry1 - ry0):
                matching.append((abs(y1 - ry1), row))
        if matching:
            min(matching, key=lambda r: r[0])[1].append(char)
        else:
            rows.append([char])
    blocks = []
    for row in rows:
        row.sort(key=lambda c: c['bbox'][0])
        text, boxes = '', []
        previous = None
        for char in row:
            bbox = list(char['bbox'])
            if previous and bbox[0] - previous[2] > .45 * min(bbox[3] - bbox[1], previous[3] - previous[1]):
                text += ' '
                boxes.append([previous[2], bbox[1], bbox[0], bbox[3]])
            text += char['c']
            boxes.extend([bbox] * len(char['c']))
            previous = bbox
        rect = fitz.Rect(min(c['bbox'][0] for c in row), min(c['bbox'][1] for c in row),
                         max(c['bbox'][2] for c in row), max(c['bbox'][3] for c in row))
        blocks.append({'text': text, 'bbox': list(rect), 'visual_bbox': list(rect * page.rotation_matrix),
                       'char_boxes': boxes, 'coordinate_space': 'pymupdf_points'})
    return sorted(blocks, key=lambda b: (b['bbox'][1], b['bbox'][0]))


def _read_page(pdf, index: int, policy: dict, version_id: str) -> dict:
    from app.parsing.pdf_router import parse_pdf_routed
    from app.parsing.vlm_ocr_parser import _is_confirmed_blank_page
    page = pdf[index]
    raw = page.get_text('text')
    blocks = _visual_text_blocks(page)
    result = {'page_no': index + 1, 'text': '\n'.join(b['text'] for b in blocks),
              'raw_text': raw, 'source': 'pymupdf', 'blocks': blocks,
              'geometry': {'width': page.rect.width, 'height': page.rect.height,
                           'rotation': page.rotation, 'rotation_matrix': list(page.rotation_matrix),
                           'derotation_matrix': list(page.derotation_matrix),
                           'transformation_matrix': list(page.transformation_matrix)}}
    # A large raster plus sparse/irrelevant text is a scan even when its watermark
    # exceeds the generic parser's character threshold.
    raster_area = max((r.width * r.height for img in page.get_images(full=True)
                       for r in page.get_image_rects(img[0])), default=0)
    text_body = len(re.sub(r'\s', '', raw)) >= 200 and bool(re.search(r'病案号|住院号|入院|姓名', raw))
    needs_ocr = (raster_area > page.rect.width * page.rect.height * .35 and not text_body) or not raw.strip()
    if not needs_ocr or _is_confirmed_blank_page(page, raw):
        return result
    _authorize_transmission(policy, 'ocr', get_settings().vlm_ocr_api_base)
    import fitz
    with tempfile.TemporaryDirectory(prefix='patient-identity-') as directory:
        path = Path(directory) / 'page.pdf'
        with fitz.open() as single:
            single.insert_pdf(pdf, from_page=index, to_page=index)
            single.save(str(path))
        parsed = parse_pdf_routed(path, parse_strategy='force_vlm_ocr', vlm_page_limit_mode='fail',
                                  trace_context={'source_kind': 'patient_record_identity', 'source_id': version_id})
    if parsed.parse_status != 'success' or len(parsed.pages) != 1 or parsed.parse_failed_pages:
        raise ValueError('OCR_FAILED')
    if parsed.pages[0].get('page_no') != 1:
        raise ValueError('OCR_PAGE_MAPPING_FAILED')
    result.update(text=parsed.pages[0].get('text', ''), source='ocr', blocks=[])
    structured = (parsed.metadata or {}).get('structured_content') or {}
    for p in structured.get('pages', []):
        if p.get('page_idx') != 0:
            raise ValueError('OCR_PAGE_MAPPING_FAILED')
        for b in p.get('items', []):
            content = b.get('content') or {}
            block_text = content.get('text') or html.unescape(re.sub(r'<[^>]+>', ' ', content.get('html', '')))
            if block_text and b.get('bbox'):
                result['blocks'].append({'text': block_text, 'bbox': b['bbox'],
                                         'coordinate_space': 'mineru_normalized_1000'})
    return result


def collect_candidates(path: Path, version_id: str, policy: dict) -> dict:
    import fitz
    candidates, pages, errors, audits = [], [], [], []
    with fitz.open(str(path)) as pdf:
        for index in range(min(len(pdf), 5)):
            try:
                page = _read_page(pdf, index, policy, version_id)
                pages.append(page)
                rules = extract_rules(page)
                candidates.extend(rules)
                # Missing key identity or unresolved labelled fields merits semantic help.
                fields = {v['field'] for v in rules}
                labels = {'姓名': 'name', '病案号': 'medical_record_no', '住院号': 'inpatient_no',
                          '门诊号': 'outpatient_no', '身份证号': 'national_id', '入院时间': 'admission_date'}
                uncertain = any(label in page['text'] and field not in fields for label, field in labels.items())
                if page['text'].strip() and (not (fields & NUMBER_FIELDS) or uncertain):
                    try:
                        model, audit = model_candidates(page, version_id, policy)
                        candidates.extend(model)
                        audits.append(audit)
                    except Exception as exc:
                        errors.append({'page_no': index + 1, 'code': safe_error(exc, 'MODEL_FAILED')})
            except Exception as exc:
                errors.append({'page_no': index + 1, 'code': safe_error(exc, 'PAGE_FAILED')})
            if index >= 1 and any(v['field'] in NUMBER_FIELDS for v in candidates):
                break
    status = 'found' if any(v['field'] in NUMBER_FIELDS for v in candidates) else ('failed' if errors else 'not_found')
    return {'status': status, 'candidates': candidates, 'pages': pages, 'warnings': errors, 'model_audits': audits}


def safe_error(exc: Exception, default: str) -> str:
    # Never persist provider errors containing patient text, URLs or credentials.
    code = str(exc)
    allowed = {'MODEL_FALLBACK_REJECTED', 'MODEL_MOCK_REJECTED', 'MODEL_NOT_AUTHORIZED',
               'OCR_NOT_AUTHORIZED', 'OCR_FAILED', 'OCR_PAGE_MAPPING_FAILED',
               'PATIENT_RECORD_QWEN_NOT_REGISTERED', 'PATIENT_RECORD_QWEN_AMBIGUOUS',
               'PATIENT_RECORD_MODEL_MISMATCH'}
    from app.core.forbidden_models import ForbiddenModelError
    if isinstance(exc, ForbiddenModelError):
        return 'FORBIDDEN_MODEL_CONFIGURATION'
    return code if code in allowed else default


def schedule_identity(conn, version_id: str):
    execute(conn, """INSERT INTO encounter_identity_tasks(version_id,status,result_json,updated_at)
        VALUES(%s,'not_started','{}',%s) ON CONFLICT(version_id) DO NOTHING""", (version_id, utc_now_iso()))


def identity_state(conn, version_id: str) -> dict:
    row = fetch_one(conn, 'SELECT * FROM encounter_identity_tasks WHERE version_id=%s', (version_id,))
    payload = json.loads(row['result_json']) if row else {}
    return {'status': row['status'] if row else 'not_started', 'error_code': row['error_code'] if row else None,
            'candidates': payload.get('candidates', []), 'warnings': payload.get('warnings', []),
            'processed_pages': [p['page_no'] for p in payload.get('pages', [])]}


def process_identity(version_id: str):
    with get_conn() as conn:
        claimed = fetch_one(conn, """UPDATE encounter_identity_tasks SET status='running',updated_at=%s
            WHERE version_id=%s AND status='not_started' RETURNING version_id""", (utc_now_iso(), version_id))
        conn.commit()
        if not claimed:
            return
        row = fetch_one(conn, """SELECT f.* FROM encounter_versions v JOIN files f ON f.file_id=v.file_id
            JOIN documents d ON d.document_id=v.document_id
            WHERE v.version_id=%s AND f.source_channel='patient_record_upload' AND d.owner_kind='encounter'""", (version_id,))
        try:
            policy = _setting(conn, 'patient_record_processing_policy', {})
            path = require_local_path(row)
            conn.commit()
            result = collect_candidates(path, version_id, policy)
            error = result['warnings'][0]['code'] if result['status'] == 'failed' else None
        except Exception as exc:
            conn.rollback()
            result, error = {'status': 'failed'}, safe_error(exc, 'IDENTITY_EXTRACTION_FAILED')
        execute(conn, """UPDATE encounter_identity_tasks SET status=%s,result_json=%s,error_code=%s,updated_at=%s
            WHERE version_id=%s AND status='running'""",
            (result['status'], json.dumps(result, ensure_ascii=False), error, utc_now_iso(), version_id))
        conn.commit()


async def run_patient_record_identity(ctx, version_id: str):
    from app.services.patient_record_job_process import run_child
    await run_child(process_identity,(version_id,),seconds=ctx.get('record_job_seconds',1800))


async def dispatch_patient_record_identities(ctx):
    # Durable outbox: no network or parsing is performed by the upload request.
    def pending():
        with get_conn() as conn:
            cutoff = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
            execute(conn, """UPDATE encounter_identity_tasks SET status='failed',error_code='WORKER_INTERRUPTED',updated_at=%s
                WHERE status='running' AND updated_at < %s""", (utc_now_iso(), cutoff))
            rows = fetch_all(conn, """SELECT version_id FROM encounter_identity_tasks WHERE status='not_started'
                ORDER BY updated_at LIMIT 20""")
            conn.commit()
            return rows
    for row in await asyncio.to_thread(pending):
        await ctx['redis'].enqueue_job('run_patient_record_identity', row['version_id'],
                                      _queue_name='arq:queue', _job_id='patient-identity:' + row['version_id'])


def identifier_summary(conn, *, version_id=None, encounter_id=None) -> list[dict]:
    return fetch_all(conn, """SELECT identifier_type,raw_value FROM encounter_identifiers
        WHERE (%s::text IS NULL OR source_version_id=%s) AND (%s::text IS NULL OR encounter_id=%s)
        ORDER BY confirmed_at,identifier_id""", (version_id, version_id, encounter_id, encounter_id))


def namespace_match(left: dict[str, set], right: dict[str, set]) -> tuple[bool, bool]:
    """Return eligibility and whether the hospital still needs human confirmation."""
    for key in ('hospital', 'source'):
        if left.get(key) and right.get(key) and not left[key] & right[key]:
            return False, False
    hospital_confirmed = bool(left.get('hospital') and right.get('hospital'))
    return True, not hospital_confirmed


def admission_date_match(left: dict[str, set], right: dict[str, set]) -> bool:
    """A chart number and date identify a visit only when known counts do not disagree."""
    return bool(left.get('medical_record_no', set()) & right.get('medical_record_no', set())
                and left.get('admission_date', set()) & right.get('admission_date', set())
                and not (left.get('admission_count') and right.get('admission_count')
                         and left['admission_count'] != right['admission_count']))


def matching_encounters(conn, owner: str, values: list[IdentityValue], config: dict) -> list[dict]:
    fields: dict[str, set] = {}
    for value in values:
        fields.setdefault(value.field, set()).add(normalize(value.field, value.value))
    rows = fetch_all(conn, """SELECT e.*,i.identifier_type,i.normalized_value,i.source_version_id,c.confirmed_values_json FROM encounters e
        JOIN encounter_identifiers i ON i.encounter_id=e.encounter_id
        JOIN encounter_versions v ON v.version_id=i.source_version_id AND v.encounter_id=e.encounter_id
        JOIN encounter_identity_confirmations c ON c.version_id=v.version_id
        WHERE e.uploaded_by=%s AND v.uploaded_by=%s AND v.status='active'""", (owner, owner))
    groups = {}
    for row in rows:
        namespace = {}
        for value in json.loads(row['confirmed_values_json']):
            if value['field'] in {'hospital', 'source'}:
                namespace.setdefault(value['field'], set()).add(normalize(value['field'], value['value']))
        eligible, unconfirmed = namespace_match(fields, namespace)
        if not eligible:
            continue
        # Keep chart number + admission count in the same confirmation. Combining
        # fields from different uploads would manufacture an identity match.
        entry = groups.setdefault((row['encounter_id'], row['source_version_id']),
                                  {'row': row, 'fields': {}, 'unconfirmed': unconfirmed})
        entry['fields'].setdefault(row['identifier_type'], set()).add(row['normalized_value'])
    matches = []
    for (eid, _version_id), entry in groups.items():
        stored = entry['fields']
        for rank, rule in enumerate(config['priority']):
            keys = rule.split('+')
            if all(fields.get(k, set()) & stored.get(k, set()) for k in keys):
                conflicts = [k for k in ('admission_count', 'admission_date')
                             if fields.get(k) and stored.get(k) and fields[k] != stored[k]]
                matches.append({'encounter_id': eid, 'revision': entry['row']['revision'],
                                'matched_by': rule, 'priority': rank, 'conflicts': conflicts,
                                'warnings': ['hospital_unconfirmed'] if entry['unconfirmed'] else []})
                break
        else:
            if admission_date_match(fields, stored):
                matches.append({'encounter_id': eid, 'revision': entry['row']['revision'],
                                'matched_by': 'medical_record_no+admission_date',
                                'priority': len(config['priority']), 'conflicts': [],
                                'warnings': (['hospital_unconfirmed'] if entry['unconfirmed'] else [])
                                            + ['admission_count_missing']})
                continue
            # Same chart number with another admission is a conflict hint, never an attach.
            if fields.get('medical_record_no', set()) & stored.get('medical_record_no', set()):
                conflicts = [key for key in ('admission_count', 'admission_date')
                             if fields.get(key) and stored.get(key) and fields[key] != stored[key]]
                matches.append({'encounter_id': eid, 'revision': entry['row']['revision'],
                                'matched_by': 'medical_record_no_only', 'priority': len(config['priority']) + 1,
                                'conflicts': conflicts or ['admission_not_established'],
                                'warnings': ['hospital_unconfirmed'] if entry['unconfirmed'] else []})
    # M5 aliases keep original identifier rows; suggestions must name a writable
    # canonical encounter and its current revision, not a merged-away source.
    from app.services import patient_record_versions as versioning
    resolved = {}
    for match in matches:
        eid = match['encounter_id']
        if eid not in resolved:
            root = versioning.resolve(conn, eid)
            resolved[eid] = fetch_one(conn, 'SELECT encounter_id,revision FROM encounters WHERE encounter_id=%s AND uploaded_by=%s', (root, owner))
        target = resolved[eid]
        match.update(encounter_id=target['encounter_id'], revision=target['revision'])
    best = {}
    for match in sorted(matches, key=lambda m: (m['priority'], bool(m['conflicts']),
                                                bool(m['warnings']), m['encounter_id'])):
        best.setdefault(match['encounter_id'], match)
    return list(best.values())


def snapshot_candidates(payload, version_id, snapshot_hash):
    """Source rows propose identity; visit_date is not a verified admission date."""
    raw=payload.raw['info']; candidates=[]
    mapping={'patient_name':'name','mc_code':'medical_record_no','instid':'source'}
    if raw.get('visit_type') in (1,2):
        mapping['visit_number']='inpatient_no' if raw['visit_type']==2 else 'outpatient_no'
    for column,field in mapping.items():
        value=raw.get(column)
        if value is None or not str(value).strip(): continue
        item={'field':field,'value':str(value),'snippet':str(value),'page_no':None,
              'method':'snapshot_field','source':'mda_medcase',
              'locator':{'kind':'snapshot_field','version_id':version_id,'snapshot_sha256':snapshot_hash,
                         'json_pointer':'/info/'+column},'locations':[]}
        item['candidate_id']=hashlib.sha256(json.dumps(item,sort_keys=True).encode()).hexdigest()[:24]
        candidates.append(item)
    return {'status':'found' if any(c['field'] in NUMBER_FIELDS for c in candidates) else 'not_found',
            'candidates':candidates,'pages':[],'warnings':[],'model_audits':[]}


def persist_confirmation(conn, row, user, body, candidates, confirmed, config, matches, target=None, *, audit=None):
    """Persist a validated confirmation in the caller's owner-locked transaction.

    Public API and the narrowly scoped HIS automation validate separately; writes
    and version pointers use this one path. No commits or implicit identity joins.
    """
    version_id = row['version_id']
    values = {v.field: v.value for v in body.values}
    now = utc_now_iso()
    if target:
        eid = target['encounter_id']
        sequence = fetch_one(conn, 'SELECT COALESCE(MAX(upload_sequence),0)+1 AS n FROM encounter_versions WHERE encounter_id=%s', (eid,))['n']
    else:
        eid, sequence = str(uuid.uuid4()), 1
        execute(conn, """INSERT INTO encounters(encounter_id,uploaded_by,hospital,source,display_summary,encounter_time,created_at)
            VALUES(%s,%s,%s,%s,%s,%s,%s)""", (eid, row['uploaded_by'], values.get('hospital'), values.get('source'),
                                            values.get('name'), values.get('admission_date'), now))
    execute(conn, """UPDATE encounter_versions SET encounter_id=%s,upload_sequence=%s,revision=revision+1
        WHERE version_id=%s""", (eid, sequence, version_id))
    for value in confirmed:
        if value['field'] not in NUMBER_FIELDS | {'admission_count', 'admission_date'}:
            continue
        execute(conn, """INSERT INTO encounter_identifiers(identifier_id,encounter_id,identifier_type,raw_value,
            normalized_value,source,source_version_id,source_ref_json,confirmed_by,confirmed_at)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (str(uuid.uuid4()), eid, value['field'], value['value'], normalize(value['field'], value['value']),
             'manual' if value['manual'] else 'candidate', version_id, json.dumps(value['source_ref'], ensure_ascii=False), user.user_id, now))
    execute(conn, """INSERT INTO encounter_identity_confirmations(confirmation_id,version_id,candidates_json,
        confirmed_values_json,modification_basis,config_version,match_result_json,confirmed_by,confirmed_at)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (str(uuid.uuid4()), version_id, json.dumps(candidates, ensure_ascii=False), json.dumps(confirmed, ensure_ascii=False),
         body.modification_basis, config['config_version'], json.dumps({'action': body.action, 'selected_encounter_id': eid,
         'suggestions': matches, 'config': config, **(audit or {})}), user.user_id, now))
    from app.services import patient_record_versions as versions
    versions.refresh_local(conn, eid)
    root = versions.resolve(conn, eid)
    if root != eid:
        execute(conn, 'UPDATE encounters SET revision=revision+1 WHERE encounter_id=%s', (root,))
    return eid
