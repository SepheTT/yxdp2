"""Explicit public whitelist: types, pages, booleans, codes, counts, hashes."""
import hashlib
import json
import re

TYPES={'手术记录','麻醉记录','体温单','入院记录','病案首页'}


def obj(value):
    return json.loads(value) if isinstance(value,str) else value or {}


def project_context(evidence,report):
    objects=report['coverage_snapshot']['objects']
    result=[]
    for no in range(1,len(objects)+1):
        oid=objects[no-1]['object_id']
        for row in evidence['ledger']:
            if row['profile']!='per_check_packet/v1':continue
            frozen=obj(row['frozen_input_json'])
            if frozen['object']['object_id']!=oid:continue
            check=frozen['check']['check_id']
            delivered=obj(row['result_json']).get('delivery',{}).get('windows',[])
            by_ref={w['source_ref']:w for w in delivered}
            fields=[]
            for meta in frozen['input'].get('record_context',[]):
                decl=next(f for f in frozen['check']['input_scope'].get('fields',[]) if f['field_key']==meta['field_key'] and f['scope']=='context')
                parts=[r for r in frozen['input']['originals'] if r['source']['source_ref'] in meta['source_refs']]
                sent=[r for r in parts if (w:=by_ref.get(r['source']['source_ref'])) and w['actually_sent']
                    and any(lo<=r['source']['start']<r['source']['end']<=hi for lo,hi in w['sent_ranges'])]
                text='\n'.join(r['text'] for r in sent)
                # Test-only information-shape checks. Never publish the matched
                # value, and never use these heuristics as clinical verdicts.
                patterns={
                    'actual_administration_time':r'(?:实际给药|给药时间|执行时间|输注时间|输液开始)[\s\S]{0,100}\d{1,2}\s*[:：]\s*\d{2}',
                    'incision_category':r'(?:切口[^\n]{0,30}[ⅠⅡⅢIV123一二三]|[ⅠⅡⅢIV123一二三]类切口)',
                    'procedure_name':r'手术名称\s*[:：]?\s*\S+',
                    'procedure_end':r'(?:手术结束|结束时间)[\s\S]{0,100}\d{1,2}\s*[:：]\s*\d{2}',
                    'incision_start':r'(?:切皮|开始时间|手术开始)[\s\S]{0,100}\d{1,2}\s*[:：]\s*\d{2}',
                    'anesthesia_start':r'(?:麻醉开始|开始时间|麻醉时间)[\s\S]{0,100}\d{1,2}\s*[:：]\s*\d{2}',
                    'age':r'\d{1,3}\s*岁',
                    'weight':r'(?:体重[\s\S]{0,40}\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:kg|公斤|千克))',
                }
                fields.append(dict(field_key=meta['field_key'],document_type=meta['document_type'] if meta['document_type'] in TYPES else None,
                    pages=sorted({by_ref[r['source']['source_ref']]['source'].get('page_no') for r in sent
                        if by_ref[r['source']['source_ref']]['source'].get('page_no') is not None}),
                    sent_windows=len(sent),sent_chars=sum(len(r['text']) for r in sent),
                    has_declared_label=any(k in text for k in decl['record_source']['keywords']),
                    has_information_shape=bool(re.search(patterns[meta['field_key']],text)),
                    gap=meta['gap'],logical_preparations=meta['logical_preparations'],
                    sent_text_hash=hashlib.sha256(text.encode()).hexdigest()))
            item=next(i for i in report['items'] if i['object_id']==oid and i['check_id']==check)
            result.append(dict(object_no=no,check_id=check,fields=fields,conclusion_code=item['conclusion_code'],
                basis=[dict(role=b.get('role'),page_no=b.get('page_no'),quote_hash=hashlib.sha256((b.get('quote') or '').encode()).hexdigest()) for b in item.get('basis',[])]))
    return result
