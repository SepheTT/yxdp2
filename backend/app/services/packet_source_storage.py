"""Lossless storage for exact HIS windows and their packet material slices."""
from collections import defaultdict
import hashlib

from app.core.database import dumps_json, fetch_all, loads_json


BATCH_SIZE = 1024
WINDOW_FIELDS = ('source_ref', 'start', 'end', 'text', 'text_hash', 'source',
                 'prepared', 'returned', 'actually_sent', 'sent_ranges')
RECORD_KIND = 'his_receipt'
MATERIAL_REF = '$packet_material_window_v1'


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _batches(values):
    for start in range(0, len(values), BATCH_SIZE):
        yield values[start:start + BATCH_SIZE]


def _eligible(window, run_id):
    source = window['source']
    return (tuple(window) == WINDOW_FIELDS and source.get('source_kind') == 'record'
        and source.get('representation') == 'full_text' and source.get('page_no') is None
        and source.get('general_run_id') == run_id and source.get('qa_run_id')
        and (source.get('locator') or {}).get('kind') == 'snapshot_detail'
        and not source.get('locators') and source.get('citation_eligible') is True
        and window['returned'] is True)


def _receipts(conn, run_id, refs_by_qa, check=None):
    for qa_id, refs in refs_by_qa.items():
        for batch in _batches(refs):
            if check is not None:
                check()
            for row in fetch_all(conn, '''SELECT r.source_ref,r.payload_json
                    FROM patient_record_returned_sources r
                    JOIN patient_record_qa_runs q ON q.qa_run_id=r.qa_run_id
                    WHERE q.general_run_id=%s AND r.qa_run_id=%s AND r.source_ref=ANY(%s)''',
                    (run_id, qa_id, batch)):
                yield row['source_ref'], loads_json(row['payload_json'], {})


def _validate_owner(receipt, source, *, run_id, qa_id):
    if (receipt.get('general_run_id') != run_id or receipt.get('qa_run_id') != qa_id
            or receipt.get('returned') is not True or receipt.get('citation_eligible') is not True
            or receipt.get('source_kind') != 'mda_medcase' or receipt.get('representation') != 'full_text'
            or any(receipt.get(k) != source.get(k) for k in ('source_ref', 'unit_id', 'start', 'end',
                'version_id', 'parse_run_id', 'encounter_id', 'upload_document_id', 'returned_to', 'locator'))):
        raise ValueError('packet_physical_receipt_invalid')


def pack_windows(conn, windows, *, check=None):
    from app.services.packet_storage import _key_order, wire_hash

    run_id = windows['run_id']
    originals = windows['windows']
    by_ref = {w['source_ref']: i for i, w in enumerate(originals) if _eligible(w, run_id)}
    if not by_ref:
        return None
    refs_by_qa = defaultdict(list)
    for ref, index in by_ref.items():
        refs_by_qa[originals[index]['source']['qa_run_id']].append(ref)
    qas = {qa_id: i for i, qa_id in enumerate(refs_by_qa)}
    layouts, layout_ids = [], {}
    packed = list(originals)
    for ref, canonical in _receipts(conn, run_id, refs_by_qa, check):
        index = by_ref[ref]
        window = originals[index]
        source = window['source']
        _validate_owner(canonical, source, run_id=run_id, qa_id=source['qa_run_id'])
        if (canonical.get('excerpt') != window['text'] or canonical.get('content_hash') != window['text_hash']
                or source.get('excerpt') != window['text'] or (window['start'], window['end']) !=
                    (canonical['start'], canonical['end'])):
            raise ValueError('packet_physical_receipt_text_drift')
        layout = _key_order(source)
        key = dumps_json(layout)
        if key not in layout_ids:
            layout_ids[key] = len(layouts)
            layouts.append(layout)
        changes = {field: value for field, value in source.items()
                   if field not in canonical or value != canonical[field]}
        packed[index] = {RECORD_KIND: [ref, qas[source['qa_run_id']], layout_ids[key], changes,
            window['prepared'], window['returned'], window['actually_sent'], window['sent_ranges']]}
    if any(RECORD_KIND not in packed[index] for index in by_ref.values()):
        raise ValueError('packet_physical_receipt_missing')
    return dict(records=packed, qas=list(qas), layouts=layouts, wire_hash=wire_hash(windows))


def _physical_texts(conn, context, receipts):
    by_ref = {r['source_ref']: r for r in receipts}
    for batch in _batches(list(by_ref)):
        wanted = [by_ref[ref] for ref in batch]
        for row in fetch_all(conn, '''SELECT req.ref, substr(u.full_text,req.lo+1,req.hi-req.lo) AS text,
                   u.source_json::jsonb->'locator' AS locator
            FROM unnest(%s::text[],%s::text[],%s::int[],%s::int[]) AS req(ref,uid,lo,hi)
            JOIN document_content_units u ON u.parse_run_id=%s AND u.unit_id=req.uid''',
                (batch, [r['unit_id'] for r in wanted], [r['start'] for r in wanted],
                 [r['end'] for r in wanted], context['parse_run_id'])):
            receipt = by_ref[row['ref']]
            locator, text = row['locator'], row['text']
            if (not isinstance(locator, dict) or any(locator.get(k) != receipt['locator'].get(k)
                    for k in ('kind', 'detail_id', 'unit_id', 'version_id', 'parse_run_id',
                              'detail_start', 'detail_end', 'snapshot_sha256', 'manifest_sha256'))
                    or locator.get('snapshot_sha256') != context['file_sha256']
                    or locator.get('manifest_sha256') != context['manifest_ref']
                    or not isinstance(text, str) or len(text) != receipt['end'] - receipt['start']
                    or _sha(text) != receipt['content_hash'] or text != receipt.get('excerpt')):
                raise ValueError('packet_physical_source_drift')
            yield row['ref'], text


def restore_windows(conn, envelope, packed, *, run_id):
    from app.services.knowledge_source_projection_service import validate_delivery_snapshot
    from app.services.packet_storage import _ordered, wire_hash
    from app.services.patient_record_run_context import start_run_context

    if conn is None or not run_id or envelope.get('run_id') != run_id:
        raise ValueError('packet_physical_owner_missing')
    records = packed['records']
    refs_by_qa = defaultdict(list)
    for record in records:
        if RECORD_KIND in record:
            ref, qa_index, *_ = record[RECORD_KIND]
            refs_by_qa[packed['qas'][qa_index]].append(ref)
    canonical, texts = {}, {}
    for qa, refs in refs_by_qa.items():
        context, _, _ = start_run_context(conn, run_id, qa)
        if context.get('source_kind') != 'mda_medcase':
            raise ValueError('packet_physical_owner_invalid')
        canonical.update(_receipts(conn, run_id, {qa: refs}))
        wanted = []
        for ref in refs:
            receipt = canonical.get(ref)
            if (not receipt or receipt.get('source_ref') != ref or receipt.get('qa_run_id') != qa
                    or receipt.get('general_run_id') != run_id or receipt.get('returned_to') != context['user_id']
                    or any(receipt.get(k) != context[k] for k in ('encounter_id', 'version_id', 'parse_run_id'))
                    or receipt.get('upload_document_id') != context['document_id']
                    or not 0 <= receipt['start'] < receipt['end'] <= 2_147_483_647):
                raise ValueError('packet_physical_owner_invalid')
            wanted.append(receipt)
        texts.update(_physical_texts(conn, context, wanted))

    restored = []
    for record in records:
        if RECORD_KIND not in record:
            restored.append(record)
            continue
        ref, qa_index, layout_index, changes, prepared, returned, sent, ranges = record[RECORD_KIND]
        if ref not in texts:
            raise ValueError('packet_physical_source_missing')
        receipt = canonical[ref]
        layout = packed['layouts'][layout_index]
        values = {**receipt, 'excerpt':texts[ref], **changes}
        source = _ordered({key:values[key] for key, _ in layout['dict']}, layout)
        _validate_owner(receipt, source, run_id=run_id, qa_id=packed['qas'][qa_index])
        restored.append(dict(source_ref=ref, start=receipt['start'], end=receipt['end'], text=texts[ref],
            text_hash=receipt['content_hash'], source=source, prepared=prepared, returned=returned,
            actually_sent=sent, sent_ranges=ranges))
    result = {**envelope, 'windows':restored}
    if wire_hash(result) != packed['wire_hash']:
        raise ValueError('packet_physical_window_drift')
    validate_delivery_snapshot(result, run_id)
    return result


def map_materials(preparation, windows, *, packing):
    """Replace exact packet copies with a window ordinal, slice and sparse metadata."""
    fields = ('materials', 'narrative_sources')
    if packing:
        positions = {w['source_ref']:i for i, w in enumerate(windows)}

        def convert(material):
            source = material.get('source') or {}
            index = positions.get(source.get('source_ref'))
            if index is None or source.get('source_kind') != 'record':
                return material
            window = windows[index]
            start, end = source['start'], source['end']
            if not window['start'] <= start < end <= window['end'] or material.get('text') != (
                    window['text'][start - window['start']:end - window['start']]):
                return material
            base = {**window['source'], 'start':start, 'end':end}
            changes = {key:value for key,value in source.items() if key not in base or value != base[key]}
            if dumps_json({**base, **changes}) != dumps_json(source):
                return material
            return {key: {MATERIAL_REF:[index, start, end, changes]} if key == 'source' else
                    None if key == 'text' else value for key,value in material.items()}
    else:
        def convert(material):
            reference = (material.get('source') or {}).get(MATERIAL_REF)
            if reference is None:
                return material
            index, start, end, changes = reference
            window = windows[index]
            if not window['start'] <= start < end <= window['end']:
                raise ValueError('packet_physical_material_range_invalid')
            return {**material, 'source':{**window['source'], 'start':start, 'end':end, **changes},
                'text':window['text'][start - window['start']:end - window['start']]}
    return {key:[convert(m) for m in value] if key in fields else value for key,value in preparation.items()}
