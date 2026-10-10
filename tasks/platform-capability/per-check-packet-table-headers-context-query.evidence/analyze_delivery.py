"""Explicit row/header delivery whitelist, no body/cells/source names."""
import json

def obj(v):return json.loads(v) if isinstance(v,str) else v or {}
def project_delivery(evidence):
 out=[]
 from app.services.per_check_packet_retrieval import build_packet_query
 parent=next(r for r in evidence['runs'] if r['parent_run_id'] is None)
 frozen_parent=obj(parent['options_json'])['_packet_execution']
 for row in evidence['ledger']:
  if row['profile']!='per_check_packet/v1':continue
  frozen=obj(row['frozen_input_json']);saved=obj(row['result_json']);data=frozen['input']
  delivered=saved.get('delivery',{}).get('windows',[])
  headers=[r for r in data['originals'] if r.get('header')]
  sent_headers=[r for r in headers if any(w['source_ref']==r['source']['source_ref'] and w['actually_sent'] and any(lo<=r['source']['start']<r['source']['end']<=hi for lo,hi in w['sent_ranges']) for w in delivered)]
  context_fields=[]
  for selector in frozen['check']['input_scope'].get('fields',[]):
   meta=next((m for m in data.get('record_context',[]) if m['field_key']==selector['field_key']),None)
   if not meta or meta['gap']:continue
   originals=[r['text'] for ref in meta['source_refs'] for r in data['originals'] if r['source']['source_ref']==ref]
   if originals:context_fields.append(dict(selector=selector,values=[dict(originals=originals)]))
  query=build_packet_query(frozen['check'],[*data['fields'],*context_fields],[],object_scope=frozen_parent.get('object_scope'),object_name=frozen['object'].get('name'))
  context_complete=all(m['gap'] is None for m in data.get('record_context',[]))
  query_hash_matches=query['query_hash']==data.get('reference_preparation',{}).get('query_hash') if context_complete else None
  out.append(dict(prepared_context_field_count=len(context_fields),query_chars=len(query['query']),query_hash_matches_delivered_context=query_hash_matches,check_id=frozen['check']['check_id'],header_windows=len(headers),sent_header_windows=len(sent_headers),header_pages=sorted({w['source'].get('page_no') for w in delivered for r in sent_headers if w['source_ref']==r['source']['source_ref'] and w['source'].get('page_no') is not None}),table_rows=sum('table_header_available' in r for r in data['originals']),header_gap='packet_table_header_unavailable' in data['gaps']))
 return out
