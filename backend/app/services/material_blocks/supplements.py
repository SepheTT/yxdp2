"""Run-local role adapters. No OCR, KB binding or record-centre mutation."""
import base64
import csv
import hashlib
import hmac
import json
import secrets
from copy import deepcopy
from pathlib import Path
from fastapi import HTTPException
from app.core.database import fetch_one, fetch_all, loads_json
from app.core.storage import require_local_path
from app.schemas.skill_runs import SupplementaryFileInput
from app.services.patient_record_output_budget import ENVELOPE_RESERVE, budget_for, encoded, size
from app.services.patient_record_run_context import load_user, host_user
from app.services.patient_record_processing import file_hash

PRIVATE_KEY = '_supplement_materials'
MAX_CHARS = 8000
READ_TOOL = 'read_record_supplement'
_CURSOR_SECRET = secrets.token_bytes(32)
IDENTITY_HEADERS = frozenset(('姓名', '患者姓名', '病人姓名', '患者', '病人', '住院号', '患者编号',
    '病人编号', '病案号', '身份证号', 'patient_id', 'patient_name', 'patient'))


def public_projection(value):
    """Defence in depth for all generic trace/event projections, including fallback."""
    if isinstance(value, dict):
        # Old bound-document traces stored attachment windows beside record
        # windows. Do not expose their text, source metadata or storage seal.
        windows = value.get('windows')
        if has_supplement_windows(value):
            value = {**value, 'windows': [
                {k: w[k] for k in ('source_ref', 'start', 'end', 'sent_ranges') if k in w}
                if _supplement_window(w) else w for w in windows]}
            value.pop('seal', None)
        if value.get('step') == 'patient_record_result_contract' and value.get('supplement_file_ids'):
            return {k: public_projection(v) for k, v in value.items()
                    if k not in ('facts', 'issues', 'conflicts', 'ledger')}
        return {k: public_projection(v) for k, v in value.items() if k != PRIVATE_KEY}
    if isinstance(value, list):
        return [public_projection(v) for v in value]
    return value


def _supplement_window(window):
    return isinstance(window, dict) and (
        str(window.get('source_ref', '')).startswith('sup_') or
        (isinstance(window.get('source'), dict) and window['source'].get('source_kind') == 'supplement'))


def has_supplement_windows(snapshot):
    return (isinstance(snapshot, dict) and isinstance(snapshot.get('windows'), list)
            and any(_supplement_window(w) for w in snapshot['windows']))


def readable_file(conn, file_id, user, *, lock=False, verify_content=True):
    from app.services.library_file_service import _visibility_where
    sql, params = _visibility_where(conn, user_id=user.user_id, is_admin=user.role == 'admin')
    row = fetch_one(conn, f'''SELECT f.* FROM files f WHERE f.file_id=%s AND {sql}
        AND COALESCE(f.source_channel,'') NOT IN ('sentinel','external_facade','patient_record_snapshot')
        {'FOR SHARE OF f' if lock else ''}''', (file_id, *params))
    if not row:
        raise HTTPException(403, 'SUPPLEMENT_FILE_ACCESS_DENIED')
    if row.get('source_channel') == 'patient_record_upload':
        from app.services.patient_record_access import version
        v = fetch_one(conn, 'SELECT version_id FROM encounter_versions WHERE file_id=%s', (file_id,))
        if not v:
            raise HTTPException(403, 'SUPPLEMENT_FILE_ACCESS_DENIED')
        selected = version(conn, v['version_id'], user)
        if selected['status'] != 'active': raise ValueError('SUPPLEMENT_FILE_EXPIRED')
    if row.get('lifecycle_status') != 'active':
        raise ValueError('SUPPLEMENT_FILE_EXPIRED')
    if not verify_content:
        return dict(row), None
    try:
        path = require_local_path(row)
        if file_hash(path) != row['file_sha256']:
            raise ValueError('SUPPLEMENT_FILE_HASH_CHANGED')
    except OSError as exc:
        raise ValueError('SUPPLEMENT_FILE_UNAVAILABLE') from exc
    return dict(row), path


def table_rows(path):
    """Same deterministic readers as ingest, with physical coordinates retained."""
    suffix = path.suffix.lower()
    if suffix in ('.csv', '.tsv'):
        with path.open(encoding='utf-8-sig', newline='') as handle:
            for n, values in enumerate(csv.reader(handle, delimiter='\t' if suffix == '.tsv' else ','), 1):
                yield 'CSV', n, [str(v) for v in values]
    else:
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, data_only=False)
        try:
            for sheet in book:
                for n, values in enumerate(sheet.iter_rows(values_only=True), 1):
                    yield sheet.title, n, ['' if v is None else str(v) for v in values]
        finally:
            book.close()


def table_manifest(path, patient_data):
    sheets = {}; headers = {}; identities = {}
    for sheet, row, values in table_rows(path):
        if row > 100000 or len(values) > 1000:
            raise ValueError('SUPPLEMENT_TABLE_TOO_LARGE')
        sheets[sheet] = dict(sheet=sheet, rows=row, columns=max(len(values), sheets.get(sheet, {}).get('columns', 0)))
        if sheet not in headers and any(values):
            headers[sheet] = [(i, v.strip().lower()) for i,v in enumerate(values) if v.strip().lower() in IDENTITY_HEADERS]
            continue
        if patient_data:
            for i, header in headers.get(sheet, []):
                value = values[i].strip() if i < len(values) else ''
                if value:
                    seen = identities.setdefault(header, set()); seen.add(value)
                    if len(seen) > 1:
                        raise ValueError('SUPPLEMENT_MULTI_PATIENT_TABLE')
    return list(sheets.values())


def parse_location(conn, row):
    from app.services.document_ocr_quality import EXCLUDED_PAGES, unreliable_pages

    v = fetch_one(conn, 'SELECT document_id,parse_run_id FROM encounter_versions WHERE file_id=%s', (row['file_id'],))
    kb = fetch_one(conn, 'SELECT doc_id,active_parse_run_id FROM kb_documents WHERE source_file_id=%s', (row['file_id'],))
    parse_id = v.get('parse_run_id') if v else (kb or {}).get('active_parse_run_id')
    if not parse_id:
        return dict(parse_run_id=None, pages=[])
    run = fetch_one(conn, 'SELECT * FROM document_parse_runs WHERE parse_run_id=%s', (parse_id,))
    if not run or run['source_file_id'] != row['file_id'] or run['source_file_sha256'] != row['file_sha256']:
        raise ValueError('SUPPLEMENT_PARSE_IDENTITY_CHANGED')
    pages = fetch_all(conn, '''SELECT page_no,status,artifact_path,artifact_sha256 FROM document_parse_pages
        WHERE parse_run_id=%s ORDER BY page_no''', (parse_id,))
    excluded = unreliable_pages(loads_json(run.get('ocr_quality_json'), None))
    # Knowledge PDF uses the canonical immutable IR rather than page artifacts.
    return dict(parse_run_id=parse_id, document_ir_hash=run.get('document_ir_hash'),
                artifact_paths=loads_json(run.get('artifact_paths_json'), {}), pages=[dict(p) for p in pages],
                **({EXCLUDED_PAGES: excluded} if excluded else {}))


def freeze_files(conn, raw, *, user_id, encounter, lock=True):
    if not raw:
        return []
    if not encounter:
        raise ValueError('SUPPLEMENT_ENCOUNTER_REQUIRED')
    if not isinstance(raw, list) or len(raw) > 3:
        raise ValueError('SUPPLEMENT_MAX_THREE_FILES')
    user = load_user(conn, user_id); frozen = []; seen = set()
    for value in raw:
        item = SupplementaryFileInput.model_validate(value).model_dump(exclude_none=True)
        if item['file_id'] in seen:
            raise ValueError('SUPPLEMENT_DUPLICATE_FILE')
        seen.add(item['file_id'])
        row, path = readable_file(conn, item['file_id'], user, lock=lock)
        suffix = Path(row['original_name']).suffix.lower()
        if suffix not in ('.pdf', '.xlsx', '.csv', '.tsv'):
            raise ValueError('SUPPLEMENT_FILE_TYPE_UNSUPPORTED')
        location = (dict(kind='table', sheets=table_manifest(path, item['role'] == 'patient_data'))
                    if suffix != '.pdf' else dict(kind='pdf', **parse_location(conn, row)))
        frozen.append({**item, 'file_sha256':row['file_sha256'], 'original_name':row['original_name'],
                       'location':location})
    return frozen


def frozen_inputs(conn, run_id):
    if conn is None: return []
    row = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,))
    return (loads_json((row or {}).get('inputs_json'), {}) or {}).get('supplementary_files', [])


def revalidate(conn, frozen, user):
    row, path = readable_file(conn, frozen['file_id'], user)
    if row['file_sha256'] != frozen['file_sha256']:
        raise ValueError('SUPPLEMENT_FILE_HASH_CHANGED')
    if frozen['location']['kind'] == 'pdf' and parse_location(conn, row) != {k:v for k,v in frozen['location'].items() if k != 'kind'}:
        raise ValueError('SUPPLEMENT_PARSE_IDENTITY_CHANGED')
    if frozen['location']['kind'] == 'pdf':
        for page in frozen['location']['pages']:
            if page['artifact_path'] and file_hash(Path(page['artifact_path'])) != page['artifact_sha256']:
                raise ValueError('SUPPLEMENT_PAGE_HASH_CHANGED')
    return row, path


def pdf_units(conn, frozen):
    from app.services.document_ocr_quality import EXCLUDED_PAGES, filter_ir_for_ocr_quality

    location = frozen['location']
    excluded = location.get(EXCLUDED_PAGES, [])
    for page in location['pages']:
        if page['page_no'] in excluded or page['status'] not in ('success', 'low_confidence', 'suspected_blank') or not page['artifact_path']:
            continue
        path = Path(page['artifact_path'])
        if file_hash(path) != page['artifact_sha256']:
            raise ValueError('SUPPLEMENT_PAGE_HASH_CHANGED')
        payload = json.loads(path.read_text())
        for i, unit in enumerate(payload.get('blocks') or []):
            text = unit.get('text') or ''
            if text:
                yield dict(page_no=page['page_no'], unit_id=unit.get('unit_id') or str(i),
                           quality=unit.get('quality') or payload.get('quality_grade')), text
    if location['pages'] or not location.get('document_ir_hash'):
        return
    from app.services.document_ir_repository_service import load_document_ir
    loaded = load_document_ir(conn, location['parse_run_id'])
    ir = loaded['document_ir']
    if ir.get('ir_hash') != location['document_ir_hash']:
        raise ValueError('SUPPLEMENT_PAGE_HASH_CHANGED')
    ir = filter_ir_for_ocr_quality(ir, excluded)
    for block in ir.get('blocks', []):
        source = block.get('source_ref') or {}
        page = block.get('page_no') or source.get('page_no')
        text = block.get('text') or ''
        if type(page) is int and text:
            yield dict(page_no=page, unit_id=block['block_id'], quality=block.get('quality') or 'parsed'), text


def units(conn, frozen, path):
    if frozen['location']['kind'] == 'pdf':
        yield from pdf_units(conn, frozen)
        return
    from openpyxl.utils import get_column_letter
    headers = {}
    for sheet, row, values in table_rows(path):
        if sheet not in headers:
            if any(values):
                headers[sheet] = values
            continue
        cells, parts = [], []
        offset = 0
        for col, value in enumerate(values):
            header = headers[sheet][col].strip() if col < len(headers[sheet]) else ''
            if not value.strip() or header.lower() in IDENTITY_HEADERS:
                continue
            prefix = f'{header or get_column_letter(col + 1)}: '
            offset += (1 if parts else 0) + len(prefix)
            cells.append(dict(cell=f'{get_column_letter(col + 1)}{row}', start=offset, end=offset + len(value)))
            offset += len(value)
            parts.append(prefix + value)
        if parts:
            yield dict(sheet=sheet, row=row, cells=cells, quality='original_table'), '；'.join(parts)
        else:
            yield None, ''


def attachment_handle(run_id, frozen):
    return 'attachment_' + hashlib.sha256(encoded([run_id, frozen['file_id']]).encode()).hexdigest()[:24]


def navigation(run_id, files):
    if not files:
        return {}
    return dict(supplementary_attachments=[
        dict(attachment=attachment_handle(run_id, frozen), role=frozen['role'], kind=frozen['location']['kind'],
             start_args=dict(attachment=attachment_handle(run_id, frozen), cursor=0)) for frozen in files],
        supplement_read_instruction=(
            f'用 {READ_TOOL} 按 start_args 从头读，可加 keywords。续读用 next_cursor，附件及关键词保持一致。'
            '只引用已收到的 source_ref；参考附件仅进 basis_refs。'))


def cursor_at(run_id, frozen, keywords, index, offset):
    position = f'{index}:{offset}'
    scope = [run_id, frozen['file_id'], frozen['file_sha256'], frozen['role'], keywords, position]
    digest = hmac.new(_CURSOR_SECRET, encoded(scope).encode(), hashlib.sha256).hexdigest()[:32]
    return f'{position}:{digest}'


def _read_cursor(run_id, frozen, keywords, cursor):
    if type(cursor) is int and cursor == 0:
        return 0, 0
    if isinstance(cursor, str) and len(cursor) <= 100:
        parts = cursor.split(':')
        if len(parts) == 3 and all(part.isascii() and part.isdecimal() for part in parts[:2]):
            index, offset = map(int, parts[:2])
            if hmac.compare_digest(cursor, cursor_at(run_id, frozen, keywords, index, offset)):
                return index, offset
    raise ValueError('SUPPLEMENT_CURSOR_INVALID')


def _packet(run_id, frozen, cursor=0):
    return dict(block_id='supplementation.' + frozen['role'], block_version=1,
        attachment=attachment_handle(run_id, frozen), items=[], originals=[], status='partial',
        coverage=dict(expected_count=None, delivered_count=0, pending_count=None), gaps=[],
        has_more=False, next_cursor=None, source_refs=[],
        delivery=dict(material_id='sup_'+hashlib.sha256(encoded([run_id, frozen['file_id'], cursor]).encode()).hexdigest()[:24],
                      payload_hash='0'*64, chars=0))


def _model_item(source, text):
    location = source['location']
    locator = (f'{location["sheet"]}/{location["row"]}' if 'sheet' in location
               else f'页{location["page_no"]}/块{location["unit_id"]}')
    if source['start'] or source['end'] != source['unit_length']:
        locator += f' [{source["start"]},{source["end"]})'
    return dict(source_ref=source['source_ref'], text=text, location=locator)


def model_packet(packet):
    return {**packet, 'items': [_model_item(item['source'], item['text']) for item in packet['items']]}


def _source(run_id, frozen, locator, index, text, start, end):
    # A continuation has its own reference, but its range remains absolute in the row/block.
    digest = hashlib.sha256(encoded([run_id, frozen['file_id'], frozen['file_sha256'],
        index, start, end]).encode()).digest()
    ref = 'sup_' + base64.urlsafe_b64encode(digest[:12]).decode()
    excerpt = text[start:end]
    return dict(source_ref=ref, general_run_id=run_id, file_id=frozen['file_id'],
        file_sha256=frozen['file_sha256'], role=frozen['role'], location=locator, quality=locator.get('quality'),
        start=start, end=end, unit_index=index, unit_length=len(text),
        excerpt=excerpt, content_hash=hashlib.sha256(excerpt.encode()).hexdigest(),
        document_name=frozen['original_name'], page_no=locator.get('page_no'),
        channel='supplement_reference' if frozen['role']=='reference' else 'supplemental_patient_data',
        association_confirmed=frozen.get('association_confirmed', False),
        original_page_url=f'/api/v1/skill-runs/{run_id}/supplement-sources/{ref}')


def read_page(conn, run_id, frozen, *, cursor=0, keywords=(), max_chars=MAX_CHARS, deadline=None, clock=None):
    """Page over frozen rows or PDF blocks without changing the source coordinates."""
    keywords = sorted({word.casefold() for word in keywords})
    first_index, first_offset = _read_cursor(run_id, frozen, keywords, cursor)
    user = host_user(conn, run_id)
    _, path = revalidate(conn, frozen, user)
    packet = _packet(run_id, frozen, cursor)
    is_pdf = frozen['location']['kind'] == 'pdf'
    if is_pdf:
        from app.services.document_ocr_quality import EXCLUDED_PAGES, PARTIAL_CODE

        excluded = frozen['location'].get(EXCLUDED_PAGES, [])
        if excluded:
            packet['gaps'].append(dict(code=PARTIAL_CODE, pages=excluded[:30], page_count=len(excluded)))
        missing = [p['page_no'] for p in frozen['location']['pages']
                   if p['page_no'] not in excluded
                   and (p['status'] not in ('success','low_confidence','suspected_blank') or not p['artifact_path'])]
        if missing:
            packet['gaps'].append(dict(code='supplement_pages_not_ready', pages=missing[:30], page_count=len(missing)))
    projected_items = []
    next_position = None
    total, scanned = 0, True
    for index, (locator, text) in enumerate(units(conn, frozen, path)):
        if deadline is not None and clock() >= deadline:
            scanned = False
            packet['gaps'].append(dict(code='supplement_scan_scope_unknown'))
            if next_position is None and (index, 0) > (first_index, first_offset):
                next_position = index, 0
            break
        if locator is None:
            continue
        total += 1
        if index < first_index or next_position is not None:
            continue
        if keywords and not any(word in text.casefold() for word in keywords):
            continue
        start = first_offset if index == first_index else 0

        def candidate(end):
            source = _source(run_id, frozen, locator, index, text, start, end)
            return source, _model_item(source, source['excerpt'])

        def fits(item):
            return size({**packet, 'items': [*projected_items, item]}) <= max_chars - 120

        end = len(text)
        source, item = candidate(end)
        if not fits(item):
            if projected_items:
                next_position = index, start
                continue
            # Split only a unit too large to fit on an empty page. Size is
            # measured after JSON escaping, including the range locator.
            lo, hi = start + 1, end - 1
            while lo <= hi:
                mid = (lo + hi) // 2
                if fits(candidate(mid)[1]):
                    lo = mid + 1
                else:
                    hi = mid - 1
            if hi <= start:
                raise ValueError('SUPPLEMENT_READ_WINDOW_TOO_SMALL')
            end = hi
            source, item = candidate(end)
            next_position = index, end
        packet['items'].append(dict(source_ref=source['source_ref'], text=source['excerpt'], source=source))
        projected_items.append(item)
    complete_units = sum(i['source']['start'] == 0 and i['source']['end'] == i['source']['unit_length']
                         for i in packet['items'])
    packet['coverage'] = dict(expected_count=total if scanned else None, delivered_count=complete_units,
                              pending_count=total - complete_units if scanned else None)
    if next_position is not None:
        packet.update(has_more=True, next_cursor=cursor_at(run_id, frozen, keywords, *next_position))
    if is_pdf and not total and scanned:
        packet['gaps'].append(dict(code='supplement_parse_not_ready'))
    packet['status'] = 'partial' if packet['gaps'] or packet['coverage']['pending_count'] else 'complete'
    revalidate(conn, frozen, user)
    return packet


def prepare(conn, run_id, budget=None, *, files=None):
    from app.services.material_blocks.run_budget import BudgetExceeded
    packets = []
    files = frozen_inputs(conn, run_id) if files is None else files
    remaining = MAX_CHARS - size(navigation(run_id, files)) - 2
    for index, frozen in enumerate(files):
        limit = remaining - (len(files) - index - 1) * 650
        packet = _packet(run_id, frozen)
        if limit < 1000:
            gap = 'supplement_delivery_budget'
        else:
            gap = None
            if budget is not None:
                try:
                    budget.prefetch()
                except BudgetExceeded:
                    gap = 'supplement_prefetch_budget'
        if gap:
            packet.update(has_more=True, next_cursor=0, gaps=[dict(code=gap)])
        else:
            timing = (dict(deadline=budget.prefetch_started + budget.limits['max_prefetch_seconds'], clock=budget.clock)
                      if budget is not None else {})
            packet = read_page(conn, run_id, frozen, max_chars=limit, **timing)
        remaining -= size(model_packet(packet)) + 2
        packets.append(packet)
    return packets


def read_attachment(conn, run_id, files, delivery, loop_budget, args):
    frozen = next((f for f in files if attachment_handle(run_id, f) == args['attachment']), None)
    if frozen is None:
        return dict(ok=False, tool=READ_TOOL, error_code='SUPPLEMENT_ATTACHMENT_UNKNOWN')
    try:
        # Same response envelope as the bound record reader; the tool loop
        # accounts for calls, actual prompt tokens and cumulative runtime.
        limit = budget_for('patient_record_read_original') - ENVELOPE_RESERVE
        packet = read_page(conn, run_id, frozen, cursor=args['cursor'], keywords=args.get('keywords', ()),
            max_chars=limit, deadline=loop_budget.clock() + max(0, min(45, loop_budget.remaining())),
            clock=loop_budget.clock)
    except HTTPException:
        return dict(ok=False, tool=READ_TOOL, error_code='SUPPLEMENT_FILE_ACCESS_DENIED')
    except OSError:
        return dict(ok=False, tool=READ_TOOL, error_code='SUPPLEMENT_FILE_UNAVAILABLE')
    except ValueError as exc:
        code = str(exc)
        return dict(ok=False, tool=READ_TOOL,
            error_code=code if code.startswith('SUPPLEMENT_') else 'SUPPLEMENT_READ_FAILED')
    delivery.prepare(packet)
    model = model_packet(packet)
    return dict(ok=True, tool=READ_TOOL, **{k: model[k] for k in
        ('attachment', 'items', 'has_more', 'next_cursor', 'gaps')},
        coverage=delivery.coverage(run_id, [frozen])[model['attachment']])


def private_area(delivery, conn, run_id):
    return dict(run_id=run_id, frozen_files=frozen_inputs(conn,run_id),
                receipts=delivery.supplement_receipts, delivery={ref:ranges for ref,ranges in delivery.ranges.items()
                    if ref in delivery.supplement_receipts})


class SupplementDelivery:
    """Keep the original receipt off the wire and grant only observed text."""
    def __init__(self, ranges):
        self.ranges = ranges
        self.prepared = {}
        self.receipts = {}
        self.scans = {}

    def prepare(self, packet):
        self.scans[packet['attachment']] = (packet['coverage']['expected_count'], deepcopy(packet['gaps']))
        for item in packet['items']:
            source = item['source']
            self.prepared[source['source_ref']] = deepcopy(source)

    def sent(self, packet):
        observed = []
        for item in packet.get('items', []):
            ref, text = item.get('source_ref'), item.get('text')
            source = self.prepared.get(ref)
            if (not source or not isinstance(text, str) or
                    packet.get('attachment') != attachment_handle(source['general_run_id'], source)):
                continue
            # A transport preview may keep a prefix and append a notice.
            common = 0
            for actual, expected in zip(text, source['excerpt']):
                if actual != expected:
                    break
                common += 1
            if not common:
                continue
            self.receipts.setdefault(ref, deepcopy(source))
            start = source['start']
            interval = (start, start + common)
            ranges = self.ranges.setdefault(ref, [])
            if interval not in ranges:
                ranges.append(interval)
                observed.append(dict(source_ref=ref, start=interval[0], end=interval[1]))
        return observed

    def coverage(self, run_id, files):
        if not files:
            return {}
        units = {}
        for ref in self.prepared.keys() & self.receipts.keys():
            receipt = self.prepared[ref]
            key = receipt['file_id'], receipt['unit_index']
            length, ranges = units.setdefault(key, (receipt['unit_length'], []))
            ranges.extend(self.ranges[ref])
        completed = {}
        for (file_id, _), (length, ranges) in units.items():
            cursor = 0
            for start, end in sorted(ranges):
                if start > cursor:
                    break
                cursor = max(cursor, end)
            if cursor == length:
                completed[file_id] = completed.get(file_id, 0) + 1
        result = {}
        for frozen in files:
            handle = attachment_handle(run_id, frozen)
            expected, gaps = self.scans.get(handle, (None, []))
            delivered = completed.get(frozen['file_id'], 0)
            result[handle] = dict(expected_count=expected, delivered_count=delivered,
                pending_count=None if expected is None else max(0, expected - delivered), gaps=gaps)
        return result


def _receipt_has_excerpt(source, ref):
    if not isinstance(source, dict) or source.get('source_ref') != ref:
        return False
    location = source.get('location')
    if not isinstance(location, dict) or not location:
        return False
    cells = location.get('cells', [])
    if not isinstance(cells, list) or any(
            not isinstance(c, dict) or not isinstance(c.get('cell'), str)
            or type(c.get('start')) is not int or type(c.get('end')) is not int
            or not 0 <= c['start'] < c['end'] for c in cells):
        return False
    channels = {'reference': 'supplement_reference', 'patient_data': 'supplemental_patient_data'}
    return (
            all(isinstance(source.get(key), str) for key in
                ('general_run_id', 'file_id', 'file_sha256', 'role', 'excerpt', 'content_hash',
                 'channel', 'document_name', 'original_page_url')) and
            channels.get(source['role']) == source['channel'] and
            type(source.get('start')) is int and type(source.get('end')) is int and
            0 <= source['start'] < source['end'] and
            source['end'] - source['start'] == len(source['excerpt']))


def _delivered_prefix(source, ranges):
    start = source['start']
    end = max((b for a, b in ranges if a == start and a < b <= source['end']), default=start)
    return dict(start=start, end=end)


def _excerpt(source, limits):
    offset = source['start']
    start, end = limits['start'], limits['end']
    location = source['location']
    if cells := location.get('cells'):
        matched = [c['cell'] for c in cells if c['start'] < end and start < c['end']]
        if not matched:
            matched = [c['cell'] for c in cells]
        # The existing report presentation uses a cell label. A row-level
        # quote can span cells; a subrange narrows to the intersecting cells.
        location = {**location, 'cell': matched[0] if len(matched) == 1 else f'{matched[0]}:{matched[-1]}'}
    return {**source, **limits, 'location': location, 'excerpt': source['excerpt'][start - offset:end - offset]}


def resolve_ref(conn, run_id, claim, role, delivery):
    if not isinstance(claim, dict) or set(claim)-{'source_ref','subrange'} or not isinstance(claim.get('source_ref'), str):
        return None, 'supplement_ref_invalid'
    ref = claim['source_ref']
    receipts = delivery.supplement_receipts if delivery else {}
    if ref not in receipts: return None, 'supplement_ref_not_delivered'
    source = receipts[ref]
    if not _receipt_has_excerpt(source, ref):
        return None, 'supplement_receipt_invalid'
    if source['general_run_id'] != run_id: return None, 'supplement_cross_run'
    frozen = next((f for f in frozen_inputs(conn,run_id) if f['file_id']==source['file_id']), None)
    if not frozen or frozen['role'] != source['role']: return None, 'supplement_not_frozen'
    if source['file_sha256'] != frozen['file_sha256'] or hashlib.sha256(source['excerpt'].encode()).hexdigest() != source['content_hash']:
        return None, 'supplement_receipt_hash_changed'
    try:
        revalidate(conn, frozen, host_user(conn, run_id))
    except HTTPException:
        return None, 'supplement_file_access_denied'
    except (ValueError, OSError):
        return None, 'supplement_file_identity_changed'
    limits = claim.get('subrange', _delivered_prefix(source, delivery.ranges.get(ref, [])))
    if (not isinstance(limits,dict) or set(limits)!={'start','end'} or
            any(type(limits[k]) is not int for k in limits) or
            not source['start'] <= limits['start'] < limits['end'] <= source['end'] or
            not delivery.allows(ref, limits['start'], limits['end'])):
        return None, 'supplement_range_not_delivered'
    if source['role'] != role: return None, 'supplement_role_mismatch'
    return _excerpt(source, limits), None


def check_report_access(conn, run_id, user_id):
    """The report body embeds attachment text, so source-link ACL alone is insufficient."""
    return report_access_errors(conn, [run_id], user_id).get(run_id)


def report_access_errors(conn, run_ids, user_id):
    if not run_ids:
        return {}
    # Inspect only attachment identities. Reports can include hundreds of MB of
    # ordinary record text, which a permission check should never transfer.
    rows = fetch_all(conn, r"""
        WITH report AS MATERIALIZED (
            SELECT run_id,
                   CASE WHEN strpos(output_object_json, 'supplemental_patient_data') > 0
                              OR strpos(output_object_json, 'supplement_reference') > 0
                              OR strpos(output_object_json, chr(92) || 'u') > 0
                        THEN CASE WHEN output_object_json IS JSON OBJECT THEN output_object_json::json END
                   END AS doc,
                   CASE WHEN (strpos(inputs_json, 'supplementary_files') > 0
                              OR strpos(inputs_json, chr(92) || 'u') > 0)
                              AND inputs_json IS JSON OBJECT
                              AND output_object_json IS JSON OBJECT
                              AND output_object_json !~ '^\s*\{\s*\}\s*$'
                        THEN inputs_json::json -> 'supplementary_files' END AS frozen
              FROM general_runs WHERE run_id=ANY(%s)
        ), refs AS (
            SELECT run_id, json_array_elements(CASE WHEN json_typeof(frozen) = 'array' THEN frozen ELSE '[]'::json END) AS ref
              FROM report
            UNION ALL
            SELECT run_id, ref FROM report
              CROSS JOIN (VALUES ('facts','record_refs'), ('issues','basis_refs')) AS kinds(section, field)
              CROSS JOIN LATERAL json_array_elements(CASE WHEN json_typeof(doc -> section) = 'array'
                   THEN doc -> section ELSE '[]'::json END) AS item
              CROSS JOIN LATERAL json_array_elements(CASE WHEN json_typeof(item -> field) = 'array'
                   THEN item -> field ELSE '[]'::json END) AS ref
             WHERE ref->>'channel' IN ('supplemental_patient_data','supplement_reference')
        )
        SELECT DISTINCT run_id, ref->>'file_id' AS file_id FROM refs
    """, (list(run_ids),))
    files = {row['file_id'] for row in rows}
    denied = {file_id for file_id in files if not file_id or not file_id.strip()}
    if files - denied:
        user = load_user(conn, user_id)
        for file_id in files - denied:
            try:
                readable_file(conn, file_id, user, verify_content=False)
            except (HTTPException, ValueError, OSError):
                denied.add(file_id)
    reason = 'SUPPLEMENT_REPORT_ACCESS_DENIED: 您无权读取这份报告引用的补充资料，请联系资料上传人。'
    return {row['run_id']: reason for row in rows if row['file_id'] in denied}


def source_for_viewer(conn, run_id, source_ref, user_id):
    from app.services.object_access_policy import check_object_read_access
    user = load_user(conn,user_id)
    error = check_object_read_access(conn,table_name='general_runs',id_column='run_id',id_value=run_id,
                                     user_id=user_id,role=user.role,owner_column='user_id')
    if error: raise HTTPException(403,'SUPPLEMENT_REPORT_ACCESS_DENIED')
    row = fetch_one(conn,'SELECT trace_json FROM general_runs WHERE run_id=%s',(run_id,))
    area = (loads_json((row or {}).get('trace_json'),{}) or {}).get(PRIVATE_KEY,{})
    source = area.get('receipts',{}).get(source_ref)
    if area.get('run_id') != run_id or not _receipt_has_excerpt(source, source_ref) or source['general_run_id'] != run_id:
        raise HTTPException(404,'SUPPLEMENT_SOURCE_NOT_FOUND')
    frozen = next((f for f in area.get('frozen_files',[]) if f['file_id']==source['file_id']),None)
    if not frozen or source['role'] != frozen['role'] or source['file_sha256'] != frozen['file_sha256']:
        raise HTTPException(404,'SUPPLEMENT_SOURCE_NOT_FOUND')
    if hashlib.sha256(source['excerpt'].encode()).hexdigest() != source['content_hash']:
        raise HTTPException(404,'SUPPLEMENT_SOURCE_NOT_FOUND')
    _, path = revalidate(conn,frozen,user)
    limits = _delivered_prefix(source, area.get('delivery',{}).get(source_ref,[]))
    if limits['start'] >= limits['end']:
        raise HTTPException(404,'SUPPLEMENT_SOURCE_NOT_DELIVERED')
    return _excerpt(source, limits), path
