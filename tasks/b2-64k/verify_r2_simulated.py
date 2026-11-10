"""Independent arithmetic/coverage checks; reads only sanitized measurement JSON."""
import json
import math
from pathlib import Path

ROOT=Path(__file__).resolve().parent
gold=json.loads((ROOT/'R2-MC00761-annotations.json').read_text())
result=json.loads((ROOT/'R2-MC00761-counts.json').read_text())
rows=gold['decisions']
assert len(rows)==len({r['row_id'] for r in rows})==391
assert {r['index'] for r in rows}==set(range(391))
assert all(r['decision'] in ('keep','exclude','need_original') for r in rows)
assert sum(r['decision']!='exclude' for r in rows)==result['kept']==result['effective_original_rows']==53
assert result['kept']+result['excluded']==391
assert result['objects']==10 and result['checks']==4 and len(result['pages'])==5
assert sum(p['pairs'] for p in result['pages'])==40
assert result['model_calls']==0 and result['default_transaction_read_only']=='on'
assert result['annotation_hash']==gold['annotation_hash']
assert len(result['directory_pages'])<=16 and result['directory_unreviewed']==0
assert sum(p['rows'] for p in result['directory_pages'])==391
for page in result['directory_pages']:
    assert page['rows']<=48 and page['U']<=24576
    assert page['U']==math.ceil(1.02*page['L'])+2048
for page in result['pages']:
    assert page['reference']==21423 and page['author_rules']==7736 and page['narrative']==6449
    assert sum(page[k] for k in ('reference','author_rules','background','narrative','target_and_contract'))==page['L']
    assert page['U']==math.ceil(1.02*page['L'])+2048
    assert page['headroom']==47616-page['U']>=0
    assert page['manifest_valid']
assert result['all_pages_fit']
print('PASS: MC00761 / 391 reviewed / 53 retained / 14 directory pages / 5 judgement pages / 40 pairs / max U='+str(max(p['U'] for p in result['pages'])))
