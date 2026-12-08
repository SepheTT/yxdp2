"""Bounded navigation for frozen record objects; never patient evidence."""
from app.services.patient_record_output_budget import paginate, OUTPUT_LIMITS

INDEX_CHARS = 24000
INDEX_PAGE_SIZE = 200


PAGE_BLOCK = 'record.original_pages'
LOCATOR_KEYS = ('page_no', 'unit_id', 'record_document_id')


def page_locator(obj):
    """The read_original arguments a page read_ref resolves to (same mapping as dispatch)."""
    locations = obj.get('locations') or []
    return {k: locations[0][k] for k in LOCATOR_KEYS if locations and locations[0].get(k) is not None}


def rows(objects, *, page_args=False):
    """page_args: original-page rows carry their locator as read_args and no
    read_ref, so the first request shows no hash that looks like a source_ref."""
    # Diagnoses/surgeries precede potentially large lab/page catalogues.
    priority = {'record.procedures': 0, 'record.diagnoses': 1,
                'record.basics': 2, PAGE_BLOCK: 3}
    out = []
    for obj in sorted(objects, key=lambda o: priority.get(o['block_id'], 4)):
        if obj['block_id'] == 'record.medications':
            continue  # The full medication ledger is already mandatory input.
        locations = obj.get('locations', [])
        document_ids = list(dict.fromkeys(identity for loc in locations
            for identity in [loc.get('record_document_id') or (loc.get('locator') or {}).get('record_document_id')]
            if identity))
        source_kind = obj.get('source_kind') or ('mda_medcase' if any(
            (loc.get('locator') or {}).get('kind') == 'snapshot_detail' for loc in locations) else 'pdf')
        locator = page_locator(obj) if page_args and obj['block_id'] == PAGE_BLOCK else None
        ref = dict(read_args=locator) if locator else dict(read_ref=obj['object_id'],
            read_args=dict(read_ref=obj['object_id']))
        out.append(dict(block=obj['block_id'], **ref,
            name=obj.get('name', ''), date=obj.get('date', ''),
            pages=list(dict.fromkeys(loc['page_no'] for loc in locations if loc.get('page_no') is not None)),
            source_kind=source_kind,
            **({'record_document_id':document_ids[0]} if len(document_ids) == 1 else {})))
    return out


def catalogue(objects, *, cursor=0, page_size=INDEX_PAGE_SIZE, page_args=False):
    items = rows(objects, page_args=page_args)
    token = OUTPUT_LIMITS.set({**OUTPUT_LIMITS.get(), 'prepare_record_materials': INDEX_CHARS})
    try:
        return dict(citation_eligible=False,
            instruction='目录仅导航，不能当证据。每项 read_args 可直接用于 patient_record_read_original(**read_args) 读取。'
                        '快照文书可用 record_document_id 读取，不使用页码；PDF 可用 page_no 按页读取'
                        + ('。' if page_args else '，也可用目录 read_ref 定位。') +
                        'has_more=true 时用 prepare_record_materials 的 next_cursor 与相同 page_size 翻页。',
            total_count=len(items), **paginate('prepare_record_materials', items, {}, cursor, page_size))
    finally:
        OUTPUT_LIMITS.reset(token)
