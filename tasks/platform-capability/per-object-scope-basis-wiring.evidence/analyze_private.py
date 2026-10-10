"""Read-only private replay. Persist only hashes, counts, codes and field names.

ACL is stubbed ONLY to isolate the sent-window/row checks offline. This does
not certify current live source authorization or medical scope accuracy.
"""
from tests.support import test_env  # noqa: F401
from collections import Counter
import hashlib
import json
from pathlib import Path
from unittest.mock import patch
from app.services import per_object_scope_service as service
from app.services.check_items_contract import resolve_item_basis, object_basis_present, sent_ranges
from app.services.table_finding_evidence import _passage_text, _SUPERSCRIPT, _quote_supported
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.tool_runtime.document_delivery import DocumentDelivery


def decode(value):
    return json.loads(value) if isinstance(value, str) else value


def hashed(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:12]


def analyze():
    summaries, shapes = {}, {}
    for sample in ('s1', 's4'):
        data = decode((Path.home()/'.yxdp2/record-scope2a-20261010'/f'{sample}-evidence.json').read_text())
        parent = next(r for r in data['runs'] if not r['parent_run_id'])
        snapshot = decode(parent['agent_trace_json'])['check_items_snapshot']
        row = next(r for r in data['ledger'] if r['profile']==service.PROFILE and decode(r['frozen_input_json']).get('objects'))
        frozen = decode(row['frozen_input_json'])
        saved = decode(row['result_json'])
        body = saved['submission']['output_object']
        registry = HostReceiptRegistry(request_id=parent['run_id'],scope=SCOPE_SKILL_KB,run_id=parent['run_id'])
        registry.windowed_delivery = True
        registry.delivery_windows = {w['source_ref']:w for w in saved['delivery']['windows']}
        delivery = DocumentDelivery(registry,None,[])
        from types import SimpleNamespace
        ri = SimpleNamespace(registry=registry,delivery=delivery,run_id=parent['run_id'],context={},conn=None)
        refs = list(registry.delivery_windows)
        details = []
        quote_groups = {}
        shape_objects = []
        with patch('app.services.check_items_contract.authorize_source',return_value=None):
            current = service.validate_decisions(body['decisions'],frozen['objects'],frozen['scope']['declaration'],ri,snapshot)
            for decision in body['decisions']:
                oid = decision['object_id']
                basis,bad = resolve_item_basis(decision['basis'],registry=registry,run_id=ri.run_id,context={},conn=None,delivery=delivery)
                obj = next(o for o in frozen['objects'] if o['object_id']==oid)
                boundary_count=0
                for claim in decision['basis']:
                    window=registry.delivery_windows[claim['source_ref']]
                    q=_passage_text(claim['quote'].translate(_SUPERSCRIPT))
                    for lo,hi in sent_ranges(window):
                        excerpt=window['text'][lo-window['start']:hi-window['start']]
                        e=_passage_text(excerpt.translate(_SUPERSCRIPT));offset=e.find(q)
                        if offset<0 or not _quote_supported(claim['quote'],excerpt):continue
                        end=offset+len(q)
                        boundary_count+=int(bool((q[0].isascii() and q[0].isalnum() and offset and e[offset-1].isascii() and e[offset-1].isalnum())
                            or (q[-1].isascii() and q[-1].isalnum() and end<len(e) and e[end].isascii() and e[end].isalnum())))
                object_snapshot = next(o for o in snapshot['objects'] if o['object_id']==oid)
                details.append(dict(object_id_hash=hashed(oid),source_ref_hashes=[hashed(c['source_ref']) for c in decision['basis']],
                    ascii_boundary_rejection_count=boundary_count,prepared_count=sum(registry.delivery_windows[c['source_ref']]['prepared'] for c in decision['basis']),
                    registered_count=sum(c['source_ref'] in registry.delivery_windows for c in decision['basis']),
                    returned_count=sum(registry.delivery_windows[c['source_ref']]['returned'] for c in decision['basis']),
                    actually_sent_count=sum(registry.delivery_windows[c['source_ref']]['actually_sent'] for c in decision['basis']),
                    rejected_codes=[b['code'] for b in bad],object_basis_present_count=int(object_basis_present(snapshot,oid,basis,registry)),
                    proposed_code=decision['decision'],saved_code=body['qualified_decisions'][oid]['decision'],
                    saved_gap=body['qualified_decisions'][oid].get('gap'),replayed_code=current[oid]['decision'],replayed_gap=current[oid].get('gap')))
                shaped_rows=[]
                for original in obj['rows']:
                    if original.get('header'):continue
                    key=next(c['quote'] for c in decision['basis'] if c['source_ref']==original['source']['source_ref'] and c['quote'] in original['text'])
                    quote_groups.setdefault(key,len(quote_groups))
                    normalized=_passage_text(key)
                    shaped_rows.append(dict(source_index=refs.index(original['source']['source_ref']),
                        quote_group=quote_groups[key],ascii_start_count=int(normalized[0].isascii() and normalized[0].isalnum()),
                        ascii_end_count=int(normalized[-1].isascii() and normalized[-1].isalnum()),fields=sorted(original),source_fields=sorted(original['source'])))
                shape_objects.append(dict(rows=shaped_rows,source_count=len(object_snapshot['sources']),
                    source_fields=sorted(object_snapshot['sources'][0]),proposed_code=decision['decision']))
        summaries[sample]=dict(object_count=len(details),http_attempt_count=len(data['audits']),
            saved_codes=dict(Counter(d['saved_code'] for d in details)),replayed_codes=dict(Counter(d['replayed_code'] for d in details)),objects=details)
        shapes[sample]=dict(objects=shape_objects,windows=[dict(fields=sorted(w),source_fields=sorted(w['source']),
            table_row_count=len(w['source'].get('table_rows') or []),sent_range_count=len(w['sent_ranges'])) for w in saved['delivery']['windows']])
    destination=Path(__file__).parent
    (destination/'private-comparison.json').write_text(json.dumps(summaries,ensure_ascii=False,indent=2)+'\n')
    Path('backend/tests/fixtures/per_object_scope_basis_shape.json').write_text(json.dumps(shapes,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({s:{k:v for k,v in d.items() if k!='objects'} for s,d in summaries.items()}))


if __name__=='__main__':
    analyze()
