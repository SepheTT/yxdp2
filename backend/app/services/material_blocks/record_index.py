"""Bounded navigation for frozen record objects; never patient evidence."""
from app.services.patient_record_output_budget import paginate, OUTPUT_LIMITS

INDEX_CHARS = 24000
INDEX_PAGE_SIZE = 200


def catalogue(objects, *, cursor=0, page_size=INDEX_PAGE_SIZE):
    # Diagnoses/surgeries precede potentially large lab/page catalogues.
    priority = {'record.procedures': 0, 'record.diagnoses': 1,
                'record.basics': 2, 'record.original_pages': 3}
    rows = []
    for obj in sorted(objects, key=lambda o: priority.get(o['block_id'], 4)):
        if obj['block_id'] == 'record.medications':
            continue  # The full medication ledger is already mandatory input.
        locations = obj.get('locations', [])
        document_ids = list(dict.fromkeys(identity for loc in locations
            for identity in [loc.get('record_document_id') or (loc.get('locator') or {}).get('record_document_id')]
            if identity))
        source_kind = obj.get('source_kind') or ('mda_medcase' if any(
            (loc.get('locator') or {}).get('kind') == 'snapshot_detail' for loc in locations) else 'pdf')
        rows.append(dict(block=obj['block_id'], read_ref=obj['object_id'],
            read_args=dict(read_ref=obj['object_id']),
            name=obj.get('name', ''), date=obj.get('date', ''),
            pages=list(dict.fromkeys(loc['page_no'] for loc in locations if loc.get('page_no') is not None)),
            source_kind=source_kind,
            **({'record_document_id':document_ids[0]} if len(document_ids) == 1 else {})))
    token = OUTPUT_LIMITS.set({**OUTPUT_LIMITS.get(), 'prepare_record_materials': INDEX_CHARS})
    try:
        return dict(citation_eligible=False,
            instruction='目录仅导航，不能当证据。每项 read_args 可直接用于 patient_record_read_original(**read_args) 读取。'
                        '快照文书可用 record_document_id 读取，不使用页码；PDF 可用 page_no 按页读取，也可用目录 read_ref 定位。'
                        'has_more=true 时用 prepare_record_materials 的 next_cursor 与相同 page_size 翻页。',
            total_count=len(rows), **paginate('prepare_record_materials', rows, {}, cursor, page_size))
    finally:
        OUTPUT_LIMITS.reset(token)
