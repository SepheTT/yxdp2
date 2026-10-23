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
        rows.append(dict(block=obj['block_id'], read_ref=obj['object_id'],
            name=obj.get('name', ''), date=obj.get('date', ''),
            pages=list(dict.fromkeys(loc['page_no'] for loc in obj.get('locations', []) if loc.get('page_no') is not None)),
            source_kind='mda_medcase' if any(loc.get('locator') or loc.get('record_document_id') for loc in obj.get('locations',[])) else 'pdf'))
    token = OUTPUT_LIMITS.set({**OUTPUT_LIMITS.get(), 'prepare_record_materials': INDEX_CHARS})
    try:
        return dict(citation_eligible=False,
            instruction='目录仅导航，不能当证据。用 patient_record_read_original(read_ref) 补读定位原文，其他页可用 page_no 补读；'
                        'has_more=true 时用 prepare_record_materials 的 next_cursor 与相同 page_size 翻页。',
            total_count=len(rows), **paginate('prepare_record_materials', rows, {}, cursor, page_size))
    finally:
        OUTPUT_LIMITS.reset(token)
