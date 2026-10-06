"""Deterministic candidates from one exact active projection; never confirms."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from app.core.database import fetch_all, fetch_one
from app.services.material_blocks.label_sections import assemble, catalog, same_drug, split_sections
from app.retrieval.linearrag.medical_ner import extract_entities

EXTRACTOR_VERSION = 'document_identity/v1'
PRODUCT_FIELDS = ('generic_name', 'brand_name', 'manufacturer', 'marketing_authorization_holder',
                  'ingredient_qualifier', 'dosage_form', 'specifications', 'approval_number', 'revision_date')


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def snapshot(row):
    return dict(file_sha256=row.get('file_sha256'), parse_run_id=row.get('active_parse_run_id'),
                projection_id=row.get('active_retrieval_projection_id'), projection_hash=row.get('active_projection_hash'))


def load_document(conn, doc_id, *, lock=False):
    row = fetch_one(conn, '''SELECT d.*, f.file_sha256 FROM kb_documents d
        LEFT JOIN files f ON f.file_id=d.source_file_id WHERE d.doc_id=%s''' + (' FOR UPDATE OF d' if lock else ''), (doc_id,))
    if not row:
        raise ValueError('IDENTITY_DOCUMENT_NOT_FOUND')
    if lock and row.get('source_file_id'):
        file = fetch_one(conn, 'SELECT file_sha256 FROM files WHERE file_id=%s FOR SHARE', (row['source_file_id'],))
        row['file_sha256'] = file['file_sha256'] if file else None
    return row


def anchors(spans, start, end, row):
    result = []
    for a, b, hit, overlap in spans:
        left, right = max(a, start), min(b, end)
        if right <= left:
            continue
        ref = hit.get('source_ref') or {}
        if isinstance(ref, str):
            try:
                ref = json.loads(ref)
            except (ValueError, TypeError):
                return []
        if not isinstance(ref, dict):
            return []
        base = ref.get('char_start')
        finish = ref.get('char_end')
        value = hit['text']
        if (type(base) is not int or type(finish) is not int or finish-base != len(value)
                or not hit.get('source_unit_id') or not hit.get('evidence_text_hash')
                or hashlib.sha256(value.encode()).hexdigest() != hit['evidence_text_hash']):
            return []
        result.append(dict(doc_id=row['doc_id'], parse_run_id=row['active_parse_run_id'],
            projection_id=row['active_retrieval_projection_id'], source_unit_id=hit['source_unit_id'],
            chunk_id=hit['chunk_id'], page_no=hit['page_no'], char_start=base+overlap+left-a,
            char_end=base+overlap+right-a, evidence_text_hash=hit['evidence_text_hash']))
    return result


def extract(row, chunks):
    card = dict(schema_version=1, extractor_version=EXTRACTOR_VERSION, source_snapshot=snapshot(row),
        proposed_changes=dict(doc_type=row['doc_type'], version_label=row.get('version_label'), effective_date=row.get('effective_date')),
        publication_year=None, publisher=None, authority_level='unknown', applicable_departments=[], diseases=[], drugs=[],
        product={k: [] if k == 'specifications' else None for k in PRODUCT_FIELDS},
        sections=[], provenance={}, issues=[])
    if not row.get('active_parse_run_id') or not row.get('active_retrieval_projection_id') or not chunks:
        card['issues'].append('canonical_source_unavailable')
        return card
    if any(not isinstance(h.get('text'), str) for h in chunks):
        card['issues'].append('projection_evidence_text_missing')
        return card
    try:
        text, spans = assemble(chunks)
    except ValueError as exc:
        card['issues'].append(str(exc))
        card['sections'] = [dict(section_name=n, state='unlocatable', fragments=[]) for n in ('用法用量', '儿童用药', '禁忌')]
        return card
    sections = split_sections(text)
    is_label = row['doc_type'] == 'drug_label' or bool(re.search(r'说明书|label|prescribing', row['doc_title'], re.I))
    if is_label:
        card['proposed_changes']['doc_type'] = 'drug_label'
        root = Path(__file__).resolve().parents[1] / 'retrieval/linearrag/resources'
        card['drug_catalog_ref'] = {name: hashlib.sha256((root/name).read_bytes()).hexdigest() for name in ('drug_names.txt', 'drug_aliases.txt')}
        aliases = catalog()
        from app.services.patient_record_result_contract import _compact
        identity = _compact(row['doc_title'] + '\n' + '\n'.join(s['content'] for s in sections if s['section_name'] == '药品名称'))[0]
        possible = {canonical for alias, canonical in aliases.items() if alias and alias in identity}
        candidates = sorted(c for c in possible if same_drug(c, row['doc_title'], sections, aliases))
        card['drug_name_candidates'] = candidates
        # Candidate names are advisory; exact salt/form/combination is kept verbatim below.
        for section in sections:
            fragments = anchors(spans, section['start'], section['end'], row)
            card['sections'].append(dict(section_name=section['section_name'], state='ready' if fragments else 'unlocatable', fragments=fragments))
        for name in ('用法用量', '儿童用药', '禁忌'):
            if not any(s['section_name'] == name for s in card['sections']):
                card['sections'].append(dict(section_name=name, state='missing', fragments=[]))
        # Label fields are deliberately bounded by explicit markers, not inferred from an indication.
        patterns = {
            'generic_name': r'通用名称\s*[:：]\s*([^\n【]+)',
            'brand_name': r'(?:商品名称|商品名)\s*[:：]\s*([^\n【]+)',
            'manufacturer': r'(?:企业名称|生产企业)\s*[:：]\s*([^\n【]+)',
            'marketing_authorization_holder': r'【上市许可持有人】\s*(?:名称\s*[:：]\s*)?([^\n【]+)',
            'approval_number': r'【批准文号】\s*([^\n【]+)',
            'revision_date': r'(?:修订日期|修改日期)\s*[】:：]?\s*(\d{4}[年./-]\s*\d{1,2}[月./-]\s*\d{1,2}日?)',
            'specifications': r'【规格】\s*([^【]+)',
            'ingredient_qualifier': r'【(?:成份|成分)】\s*([^\n【]+)',
        }
        for field, pattern in patterns.items():
            matches = list(re.finditer(pattern, text))
            values = list(dict.fromkeys(m[1].strip() for m in matches))
            if len(values) == 1:
                card['product'][field] = [v.strip() for v in re.split(r'[；;\n]', values[0]) if v.strip()] if field == 'specifications' else values[0]
                card['provenance']['product.'+field] = anchors(spans, matches[0].start(1), matches[0].end(1), row)
            elif values:
                card['issues'].append('ambiguous_'+field)
        name = card['product']['generic_name'] or ''
        form = re.search(r'(注射用浓溶液|肠溶胶囊|肠溶片|缓释片|注射液|滴眼液|胶囊|颗粒|片|软膏|乳膏)$', name)
        if form or name.startswith('注射用'):
            card['product']['dosage_form'] = form[1] if form else '注射用'
            card['provenance']['product.dosage_form'] = card['provenance'].get('product.generic_name', [])
        for field in ('generic_name', 'manufacturer', 'dosage_form', 'specifications'):
            if not card['product'][field]:
                card['issues'].append('missing_'+field)
    for ent in extract_entities(text, include_spacy=False):
        field = 'drugs' if ent.type == 'DRUG' else 'diseases' if ent.type == 'DISEASE' else None
        if field and ent.text not in card[field]:
            card[field].append(ent.text)
            card['provenance'][field+'.'+ent.text] = anchors(spans, ent.start, ent.end, row)
    # Only explicitly marked publication year/issuer; upload date is never a source.
    for field, pattern in {
        'publication_year': r'(?:出版年份|出版年|发表年份)\s*[:：]\s*((?:19|20)\d{2})',
        'publisher': r'(?:发布机构|发行者|发布单位|出版单位)\s*[:：]\s*([^\n【]+)',
    }.items():
        matches = list(re.finditer(pattern, text))
        if len({m[1].strip() for m in matches}) == 1:
            card[field] = int(matches[0][1]) if field == 'publication_year' else matches[0][1].strip()
            card['provenance'][field] = anchors(spans, matches[0].start(1), matches[0].end(1), row)
    return card


def generate_candidate(conn, doc_id):
    row = load_document(conn, doc_id)
    chunks = fetch_all(conn, '''SELECT kb_chunk_id AS chunk_id, evidence_text AS text,
        source_ref_json AS source_ref,source_unit_id,page_no,evidence_text_hash,chunk_order
        FROM kb_chunks WHERE doc_id=%s AND parse_run_id=%s AND projection_id=%s
        ORDER BY chunk_order''', (doc_id, row.get('active_parse_run_id'), row.get('active_retrieval_projection_id')))
    return extract(row, chunks)
