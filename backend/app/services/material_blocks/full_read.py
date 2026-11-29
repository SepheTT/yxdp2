"""Frozen physical source ranges; acquisition, transport and processing stay separate.

Text is obtained through the existing page reader to fingerprint PDF tables.
The manifest retains only metadata; this module owns no model or budget loop.
"""
from copy import deepcopy
from functools import cached_property
import hashlib
import json
from pathlib import Path

from app.core.database import fetch_all, fetch_one
from app.services.patient_record_output_budget import encoded

MODE = 'full_bound_source'
POLICY = 'full-bound-source/v1'
MISMATCH = 'full_read_source_manifest_mismatch'


def _source(conn, context):
    version = fetch_one(conn, '''SELECT v.version_id,v.document_id,v.file_id,v.file_sha256,
        v.parse_run_id,v.revision,v.status,v.source_kind,
        v.source_metadata_json::jsonb->'raw_sha256' AS raw_sha256,
        v.source_metadata_json::jsonb->'normalized_sha256' AS normalized_sha256,
        v.source_metadata_json::jsonb->'directory_types_version' AS directory_types_version,
        v.source_metadata_json::jsonb->'source'->'source_read_started_at' AS read_started,
        v.source_metadata_json::jsonb->'source'->'source_read_completed_at' AS read_completed,
        f.stored_path,f.storage_backend,f.storage_key
        FROM encounter_versions v JOIN files f ON f.file_id=v.file_id WHERE v.version_id=%s''',
        (context['version_id'],))
    run = fetch_one(conn, '''SELECT parse_run_id,source_document_id,source_file_id,
        source_file_sha256,parse_strategy,parse_status,artifact_paths_json
        FROM document_parse_runs WHERE parse_run_id=%s''', (context['parse_run_id'],))
    if (not version or not run or version['status'] != 'active'
            or any(version[k] != context.get(k) for k in ('version_id','document_id','file_id','file_sha256','parse_run_id'))
            or version['revision'] != context.get('version_revision')
            or (version.get('source_kind') or 'pdf') != (context.get('source_kind') or 'pdf')
            or any(run[k] != version[v] for k,v in (('source_document_id','document_id'),
                ('source_file_id','file_id'),('source_file_sha256','file_sha256')))
            or run['parse_strategy'] != ('snapshot_transcription/v1' if context.get('source_kind') == 'mda_medcase' else 'complete_transcription')):
        raise ValueError(MISMATCH)
    return version, run


def _snapshot_proof(version, run, context, entries):
    """Rebuild the import manifest from the original details, including empty ones.

    Reuse the source adapter's normalization/segmentation; no second import
    format and no database-text shortcut is introduced.
    """
    from app.services import patient_record_snapshots as snapshots
    from app.schemas.patient_record_snapshots import SourceLocator
    from app.services.patient_record_processing import file_hash
    version = dict(version, source_metadata_json=dict(raw_sha256=version['raw_sha256'],
        normalized_sha256=version['normalized_sha256'], directory_types_version=version['directory_types_version'],
        source=dict(source_read_started_at=version['read_started'], source_read_completed_at=version['read_completed'])))
    payload = snapshots.read_original(version)
    expected = snapshots.build_units(payload, version)
    rebuilt = snapshots.build_manifest(payload, version, expected)
    paths = json.loads(run['artifact_paths_json'] or '{}')
    artifacts = {}
    for name in ('normalized', 'manifest'):
        item = paths[name]
        path = Path(item['path'])
        if file_hash(path) != item['sha256']:
            raise ValueError(MISMATCH)
        artifacts[name] = json.loads(path.read_text())
    manifest_hash = paths['manifest']['sha256']
    if (artifacts['normalized'] != payload.model_dump() or artifacts['manifest'] != rebuilt
            or any(context.get(k) != manifest_hash for k in ('source_manifest','manifest_ref','page_manifest'))
            or context.get('expected_detail_count') != rebuilt['detail_count'] or len(expected) != len(entries)):
        raise ValueError(MISMATCH)
    descriptor = snapshots.authoring_bridge_sources(None, user_id=None, is_admin=False)
    described = snapshots.bridge_directory_supported(version, descriptor)
    types = {entry['data_type']:entry for entry in descriptor['entries']} if described else {}
    details = {detail['id']:detail for detail in payload.data}
    for stored, original in zip(entries, expected):
        locator = SourceLocator.model_validate(dict(original['source']['locator'], manifest_sha256=manifest_hash)).model_dump()
        if (stored['unit_id'] != original['unit_id'] or stored['order_index'] != original['order_index']
                or stored['page_no'] is not None or stored['chars'] != len(original['full_text'])
                or stored['content_version'] != hashlib.md5(original['full_text'].encode()).hexdigest()
                or stored.get('locator') != locator
                or any(stored.get(key) != original['content'][key] for key in ('data_type','data_source'))
                or stored.get('navigation_only') != (original['content']['data_source'] == 'SUMMARY'
                    or original['content']['data_type'] == 'SUMMARY')):
            raise ValueError(MISMATCH)
        content, detail = original['content'], details[locator['detail_id']]
        entry = types.get(content['data_type'])
        stored['representation'] = (entry['representation'] if entry
            and content['data_source'] in entry['data_sources'] else None)
        # The descriptor's row unit is one complete detail, not a continuation
        # or one nested result. Unverified/partial rows remain narrative reads.
        stored['row_complete'] = bool(stored['representation'] == 'structured_row'
            and locator['detail_start'] == 0 and locator['detail_end'] == len(detail['data_content'])
            and original['full_text'] == detail['data_content'])
    return dict(source_manifest=manifest_hash, detail_count=rebuilt['detail_count'],
        empty_detail_count=rebuilt['empty_count'], source_completeness=rebuilt['completeness'],
        source_description_version=descriptor['version'] if described else None,
        source_description_sha256=descriptor['description_sha256'] if described else None)


def build_manifest(conn, context):
    """Enumerate all stored units, then check that enumeration against its source.

    The directory is navigation, not the denominator. A successful parse or an
    importer-supplied ``complete`` flag cannot prove that the source is complete.
    """
    version, run = _source(conn, context)
    units = fetch_all(conn, '''SELECT unit_id,page_no,order_index,unit_type,
        char_length(coalesce(full_text,'')) AS chars,md5(coalesce(full_text,'')) AS content_version,
        source_json::jsonb->'locator' AS locator,
        content_json::jsonb->>'data_type' AS data_type,content_json::jsonb->>'data_source' AS data_source,
        (coalesce(content_json::jsonb->>'data_source','')='SUMMARY' OR
         coalesce(content_json::jsonb->>'data_type','')='SUMMARY') AS navigation_only
        FROM document_content_units
        WHERE parse_run_id=%s ORDER BY order_index,unit_id''', (context['parse_run_id'],))
    owners = {}
    for document in (context.get('directory') or {}).get('items') or []:
        for uid in document.get('unit_ids') or []:
            owners.setdefault(uid, []).append(document['document_id'])
    entries = [dict(u, document_ids=owners.get(u['unit_id'], []),
        classification='classified' if u['unit_id'] in owners else 'unclassified') for u in units]
    gaps, proof, pages = [], {}, []
    missing = sorted(set(owners) - {u['unit_id'] for u in entries})
    if missing:
        gaps.append(dict(code='directory_units_missing', unit_ids=missing))
    if not entries:
        gaps.append(dict(code='original_units_unavailable'))
    if run['parse_status'] != 'success':
        gaps.append(dict(code='parse_incomplete', status=run['parse_status']))
    source_verified = False
    try:
        if context.get('source_kind') == 'mda_medcase':
            proof = _snapshot_proof(version, run, context, entries)
            source_verified = True
        else:
            import fitz
            from app.core.storage import require_local_path
            from app.services.patient_record_processing import SUCCESS, file_hash
            path = require_local_path(version)
            if file_hash(path) != context['file_sha256']:
                raise ValueError(MISMATCH)
            with fitz.open(str(path)) as pdf:
                expected_pages = len(pdf)
            if file_hash(path) != context['file_sha256']:
                raise ValueError(MISMATCH)
            pages = fetch_all(conn, '''SELECT page_no,status,artifact_sha256,raw_response_sha256
                FROM document_parse_pages WHERE parse_run_id=%s ORDER BY page_no''', (context['parse_run_id'],))
            page_hash = hashlib.sha256(json.dumps(pages, sort_keys=True).encode()).hexdigest()
            if page_hash != context.get('page_manifest'):
                raise ValueError(MISMATCH)
            declared, present = set(range(1, expected_pages+1)), {p['page_no'] for p in pages}
            if not expected_pages or declared != present or len(pages) != len(present):
                gaps.append(dict(code='parse_page_list_mismatch', missing_pages=sorted(declared-present), unexpected_pages=sorted(present-declared)))
            from app.services.patient_record_access import page_content
            from app.services.patient_record_search import default_physical_text
            table_pages = sorted({u['page_no'] for u in entries if u.get('unit_type') == 'table'} & declared & present)
            for number in table_pages:
                content = page_content(conn, version, run, number, view='all')
                physical = {u['unit_id']:u for u in content['units']}
                if len(physical) != len(content['units']):
                    raise ValueError(MISMATCH)
                for entry in entries:
                    if entry['page_no'] != number or entry.get('unit_type') != 'table':
                        continue
                    unit = physical.get(entry['unit_id'])
                    if not unit or unit.get('page_no') != number or unit.get('unit_type') != 'table':
                        raise ValueError(MISMATCH)
                    representation, text = default_physical_text(unit)
                    if entry['chars'] and not text:
                        gaps.append(dict(code='table_original_unavailable',page_no=number,unit_id=entry['unit_id']))
                    entry.update(representation=representation, chars=len(text),
                        content_version=hashlib.md5(text.encode()).hexdigest())
            for page in pages:
                if page['status'] not in SUCCESS:
                    gaps.append(dict(code='parse_page_unavailable', page_no=page['page_no'], status=page['status']))
                if not any(u['page_no'] == page['page_no'] and u['chars'] for u in entries):
                    gaps.append(dict(code='parse_page_empty', page_no=page['page_no']))
            invalid = [u['unit_id'] for u in entries if u['page_no'] not in declared or u['page_no'] not in present]
            if invalid:
                gaps.append(dict(code='unit_page_unavailable', unit_ids=invalid))
            proof = dict(expected_page_count=expected_pages, page_manifest=page_hash)
            source_verified = bool(expected_pages and declared == present and len(pages) == len(present))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, ValueError) and str(exc) == MISMATCH:
            raise
        gaps.append(dict(code='original_source_unverifiable'))
    if _source(conn, context) != (version, run):
        raise ValueError(MISMATCH)
    identity = {k:context.get(k) for k in ('general_run_id','encounter_id','version_id','parse_run_id',
        'document_id','file_id','file_sha256','version_revision','source_kind','source_manifest','manifest_ref')}
    identity['source_kind'] = context.get('source_kind') or 'pdf'
    manifest = dict(identity=identity, units=entries, pages=pages, source_proof=proof, gaps=gaps,
        manifest_complete=source_verified, unit_count=len(entries), total_chars=sum(u['chars'] for u in entries),
        empty_unit_ids=[u['unit_id'] for u in entries if not u['chars']])
    manifest['manifest_id'] = hashlib.sha256(encoded(manifest).encode()).hexdigest()
    return manifest


def union(ranges):
    merged = []
    for a,b in sorted(ranges):
        if a >= b:
            continue
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(b, merged[-1][1])
        else:
            merged.append([a,b])
    return merged


def subtract(length, ranges):
    cursor, result = 0, []
    for a,b in union(ranges):
        a,b = min(length,max(0,a)), max(0,min(length,b))
        if a >= b:
            continue
        if a > cursor:
            result.append([cursor,a])
        cursor = max(cursor,b)
    if cursor < length:
        result.append([cursor,length])
    return result


def physical_parts(original):
    """Map a virtual reader fragment back to immutable physical-unit offsets."""
    source, text = original['source'], original['text']
    start, end = source['start'], source['end']
    if type(start) is not int or type(end) is not int or not 0 <= start <= end or end-start != len(text):
        raise ValueError('full_read_source_text_range_mismatch')
    spans = source.get('physical_spans')
    if not spans:
        if start < end:
            yield source['unit_id'], start, end, text
        return
    cursor = start
    for span in spans:
        a,b,lo,hi = (span[k] for k in ('start','end','chunk_start','chunk_end'))
        if (any(type(v) is not int for v in (a,b,lo,hi)) or not 0 <= a < b
                or not 0 <= lo < hi or b-a != hi-lo):
            raise ValueError(MISMATCH)
        left, right = max(start,lo), min(end,hi)
        if left >= right:
            continue
        if left < cursor or text[cursor-start:left-start].strip():
            raise ValueError(MISMATCH)
        yield span['unit_id'], a+left-lo, a+right-lo, text[left-start:right-start]
        cursor = right
    if text[cursor-start:].strip():
        raise ValueError(MISMATCH)


def _parts(manifest, originals, *, units=None):
    by_id = {u['unit_id']:u for u in manifest['units']} if units is None else units
    identity = manifest['identity']
    parts = []
    for original in originals:
        source = original['source']
        if any(source.get(k) != identity.get(k) for k in ('version_id','parse_run_id')) or any(
                k in source and source[k] != identity.get(k) for k in ('encounter_id','general_run_id','file_sha256','document_id')):
            raise ValueError(MISMATCH)
        if ('upload_document_id' in source and source['upload_document_id'] != identity.get('document_id')
                or source.get('source_kind') in ('pdf','mda_medcase')
                and source['source_kind'] != (identity.get('source_kind') or 'pdf')):
            raise ValueError(MISMATCH)
        for uid,start,end,text in physical_parts(original):
            unit = by_id.get(uid)
            if (not unit or not 0 <= start < end <= unit['chars']
                    or source.get('page_no') != unit.get('page_no')):
                raise ValueError(MISMATCH)
            if identity.get('source_kind') == 'mda_medcase':
                locator = source.get('locator') or {}
                expected = unit.get('locator') or {}
                if (not expected or any(locator.get(k) != v for k,v in expected.items() if k != 'record_document_id')
                        or locator.get('record_document_id') is not None and locator['record_document_id'] not in unit['document_ids']):
                    raise ValueError(MISMATCH)
            parts.append((uid,start,end,text))
    return parts


def _parts_by_unit(parts):
    by_id = {}
    for uid,start,end,text in parts:
        by_id.setdefault(uid, []).append((start,end,text))
    return by_id


def _verify_unit(unit, parts, allow_incomplete):
    cursor, block_start, assembled, missing = 0, 0, '', False
    for start,end,text in sorted(parts):
        if start > cursor:
            missing = True
            block_start, assembled, cursor = start, '', start
        overlap = min(end,cursor)-start
        if overlap > 0 and text[:overlap] != assembled[start-block_start:start-block_start+overlap]:
            raise ValueError(MISMATCH)
        assembled += text[max(0,cursor-start):]
        cursor = max(cursor,end)
    if not missing and cursor == unit['chars']:
        if hashlib.md5(assembled.encode()).hexdigest() != unit['content_version']:
            raise ValueError(MISMATCH)
    elif not allow_incomplete:
        raise ValueError('full_read_source_interval_missing')


def _verify_parts(manifest, parts, allow_incomplete):
    by_id = _parts_by_unit(parts)
    for unit in manifest['units']:
        _verify_unit(unit, by_id.get(unit['unit_id'], ()), allow_incomplete)


def verify_originals(manifest, originals, *, allow_incomplete=False):
    """Check reader identity, physical bounds, overlap bytes and complete hashes."""
    _verify_parts(manifest, _parts(manifest, originals), allow_incomplete)


def table_original_gaps(manifest):
    """Return display locations only for a verified PDF with exclusively missing table text."""
    gaps = manifest['gaps']
    if (not gaps or manifest['manifest_complete'] is not True
            or manifest['identity'].get('source_kind') != 'pdf'
            or any(gap.get('code') != 'table_original_unavailable' for gap in gaps)):
        return []
    pages = {page['page_no'] for page in manifest.get('pages', ())}
    units = {unit['unit_id']: unit for unit in manifest['units']}
    for gap in gaps:
        page = gap.get('page_no')
        unit = units.get(gap.get('unit_id')) or {}
        if (type(page) is not int or page <= 0 or page not in pages or unit.get('page_no') != page
                or unit.get('unit_type') != 'table' or unit.get('chars') != 0):
            return []
    locations = {(gap['page_no'], gap['unit_id']) for gap in gaps}
    return [dict(page_no=page, unit_id=unit_id, code='table_original_unavailable')
        for page, unit_id in sorted(locations)]


class Coverage:
    """Host-only ledger. Only a transport observer may observe ``delivered``.

    A valid extraction response allows ``processed``; neither a tool return nor
    an empty fact list proves that a business field was absent from the record.
    """
    def __init__(self, manifest, *, copy_manifest=True):
        self.manifest = deepcopy(manifest) if copy_manifest else manifest
        self.acquired, self.delivered, self.processed = {}, {}, {}
        self._units = {u['unit_id']:u for u in self.manifest['units']}
        if len(self._units) != len(self.manifest['units']):
            raise ValueError(MISMATCH)
        # Empty units have no observation of their own, but their hashes still
        # participate in the original completeness proof.
        for unit in self._units.values():
            if not unit['chars']:
                _verify_unit(unit, (), allow_incomplete=True)
        self._acquired_parts = {}

    def observe(self, originals, stage='acquired'):
        if stage not in ('acquired','delivered','processed'):
            raise ValueError('full_read_stage_invalid')
        parts = _parts(self.manifest, originals, units=self._units)
        verified = {}
        for uid, new in _parts_by_unit(parts).items():
            received = set(new).union(self._acquired_parts.get(uid, ()))
            _verify_unit(self._units[uid], received, allow_incomplete=True)
            verified[uid] = received
        prerequisite = self.acquired if stage == 'delivered' else self.delivered if stage == 'processed' else None
        if prerequisite is not None and any(any(max(start,a) < min(end,b)
                for a,b in subtract(end, prerequisite.get(uid, []))) for uid,start,end,_ in parts):
            raise ValueError('full_read_stage_out_of_order')
        ledger = getattr(self, stage)
        for uid,start,end,_ in parts:
            ledger[uid] = union([*ledger.get(uid, []), [start,end]])
        if stage == 'acquired':
            self._acquired_parts.update(verified)

    @cached_property
    def _offsets(self):
        offsets, offset = {}, 0
        for unit in self.manifest['units']:
            offsets[unit['unit_id']] = offset
            offset += unit['chars']
        return offsets

    def receipt_ranges(self, originals, *, flattened=False):
        """Physical coordinates for a request, using the same manifest as coverage."""
        parts = _parts(self.manifest, originals, units=self._units)
        if flattened:
            return union((self._offsets[uid] + start, self._offsets[uid] + end)
                for uid, start, end, _ in parts)
        return [dict(unit_id=uid, start=start, end=end)
            for uid, start, end, _ in parts]

    def compact_summary(self):
        """Merge intervals in frozen physical order. Pending positions are display-only."""
        manifest = self.manifest
        total = manifest['total_chars']
        known = manifest['manifest_complete'] and not manifest['gaps']
        units = manifest['units']
        reading = dict(mode=MODE, manifest_complete=manifest['manifest_complete'], total_chars=total)
        for stage in ('acquired', 'delivered', 'processed'):
            ranges = union((self._offsets[uid] + start, self._offsets[uid] + end)
                for uid, spans in getattr(self, stage).items() for start, end in spans)
            reading[stage] = ranges
            reading[stage + '_chars'] = sum(end - start for start, end in ranges)

        by_page = bool(units) and all(type(u.get('page_no')) is int for u in units)
        pending_read, pending_assessment = [], []
        for index, unit in enumerate(units, 1):
            uid = unit['unit_id']
            delivered, processed = self.delivered.get(uid, ()), self.processed.get(uid, ())
            position = unit['page_no'] if by_page else index
            delivered_chars = sum(end - start for start, end in delivered)
            processed_chars = sum(end - start for start, end in processed)
            if delivered_chars < unit['chars']:
                pending_read.append((position, position + 1))
            if processed_chars < delivered_chars:
                pending_assessment.append((position, position + 1))
        reading.update(manifest={k: manifest[k] for k in ('manifest_id', 'identity')},
            manifest_gaps=sorted({gap['code'] for gap in manifest['gaps']}),
            pending_read=union(pending_read), pending_assessment=union(pending_assessment),
            pending_position_kind='page' if by_page else 'unit',
            source_read_complete=bool(known and total and reading['processed_chars'] == total),
            delivered_percent=100 * reading['delivered_chars'] / total if manifest['manifest_complete'] and total else None)
        if gaps := table_original_gaps(manifest):
            reading['source_table_gaps'] = gaps
        return reading

    def summary(self):
        result = dict(mode=MODE, manifest=deepcopy(self.manifest), manifest_complete=self.manifest['manifest_complete'],
            total_chars=self.manifest['total_chars'], pending_acquisition=[], pending_read=[], pending_assessment=[])
        for stage in ('acquired','delivered','processed'):
            result[stage] = [dict(unit_id=u['unit_id'],start=a,end=b) for u in self.manifest['units']
                for a,b in union(getattr(self,stage).get(u['unit_id'], []))]
            result[stage+'_chars'] = sum(r['end']-r['start'] for r in result[stage])
        for unit in self.manifest['units']:
            uid = unit['unit_id']
            for key,ledger in (('pending_acquisition',self.acquired),('pending_read',self.delivered)):
                result[key].extend(dict(unit_id=uid,start=a,end=b) for a,b in subtract(unit['chars'], ledger.get(uid, [])))
            for start,end in self.delivered.get(uid, []):
                result['pending_assessment'].extend(dict(unit_id=uid,start=max(start,a),end=min(end,b))
                    for a,b in subtract(end, self.processed.get(uid, [])) if max(start,a) < min(end,b))
        result['source_read_complete'] = bool(self.manifest['manifest_complete'] and not self.manifest['gaps']
            and self.manifest['total_chars'] and not result['pending_read'] and not result['pending_assessment'])
        result['delivered_percent'] = (100 * result['delivered_chars'] / result['total_chars']
            if self.manifest['manifest_complete'] and result['total_chars'] else None)
        if gaps := table_original_gaps(self.manifest):
            result['source_table_gaps'] = gaps
        return result
