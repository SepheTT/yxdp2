"""Expand round2's comparison to actual enum and numeric value distributions."""
import backend.tests
import json
from pathlib import Path
from backend.tests.unit.test_text_supplement_round5 import real, SAMPLES, shape
from app.services.document_evidence_status_service import block_snapshot
from app.services.document_source_limited_explanation_service import model_evidence_unit_view
out={}
for sample in SAMPLES:
    ir,_,p=real(sample,True); blocks={b['block_id']:b for b in ir['blocks']};groups={'ordinary':[],'supplement':[]}
    for c in p['chunks']:
        ref=c['source_ref'];receipt=ref.get('source_boundary_receipt',{})
        if ref.get('unit_kind')!='block' or receipt.get('contract_version')!='mineru_source_bound/v1':continue
        status=block_snapshot(c,receipt);model=model_evidence_unit_view(dict(unit_ref='S1',text=c['evidence_text'],source_type='paragraph',evidence_recognition=status))
        values={k:ref.get(k) for k in ('unit_kind','block_kind','role_hint','source_fragment_coverage_status')}
        values.update({'receipt.'+k:receipt.get(k) for k in ('status','reason','contract_version','bbox_space','source_fragment_coverage_status','verifier_engine','quality_issues')})
        values.update({'host.'+k:status.get(k) for k in ('schema_version','origin','human_review','text_layer_verified','issue_codes')})
        values.update({'chunk_kind':c['chunk_kind'],'retrieval_tier':c['retrieval_tier'], 'bbox_numeric_shape':['integer_float' if type(v) is float and v.is_integer() else type(v).__name__ for v in ref['bbox']]})
        groups['supplement' if blocks[ref['block_id']].get('text_supplement_segments') else 'ordinary'].append(dict(values=values,shape=shape(ref),model_shape=shape(model)))
    result={}
    for name,items in groups.items():
        result[name]={'count':len(items),'value_distributions':{k:sorted({json.dumps(x['values'][k],ensure_ascii=False,sort_keys=True) for x in items}) for k in items[0]['values']},'key_sets':sorted({json.dumps(x['shape'],sort_keys=True) for x in items})}
    result['supplement_enum_values_subset_of_ordinary']=all(set(v)<=set(result['ordinary']['value_distributions'][k]) for k,v in result['supplement']['value_distributions'].items())
    result['supplement_shapes_subset_of_ordinary']=set(result['supplement']['key_sets'])<=set(result['ordinary']['key_sets'])
    assert result['supplement_enum_values_subset_of_ordinary'] and result['supplement_shapes_subset_of_ordinary']
    out[sample]=result
Path(__file__).with_name('field-compare.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
print({s:{k:v[k]['count'] for k in ('ordinary','supplement')} for s,v in out.items()})
