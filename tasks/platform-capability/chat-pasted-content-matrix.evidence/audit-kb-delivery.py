import json,hashlib,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
phase=sys.argv[1] if len(sys.argv)>1 else 'after'
root=ROOT/'.codex-out/matrix'/phase
captures=[json.loads(p.read_text()) for p in (root/'captures').glob('*.json')]
def strings(value):
    if isinstance(value,str):yield value
    elif isinstance(value,list):
        for item in value:yield from strings(item)
    elif isinstance(value,dict):
        for item in value.values():yield from strings(item)
results=[]
for path in sorted(root.glob('05-*.json')):
    if path.stem.count('-')!=1:continue
    data=json.loads(path.read_text());runs={t['runtime_run_id'] for t in data['turns']}
    texts=[t for c in captures if c.get('request',{}).get('run_id') in runs for t in strings(c.get('request',{}).get('messages',[]))]
    units={}
    for row in data['domain_tools']:
        result=row['result_json'];result=json.loads(result) if isinstance(result,str) else result
        for unit in result.get('units') or []:units[unit['unit_ref']]=unit
    delivered=[]
    for unit in units.values():
        body=unit['text'];visible=any(body in text or body in text.replace('\\n','\n').replace('\\"','"') for text in texts)
        delivered.append({k:unit[k] for k in ['unit_ref','document_id','document_title','page_no','source_type']}|{'text_sha256':hashlib.sha256(body.encode()).hexdigest(),'model_visible':visible,'contains_article19':'处方一般不得超过7日用量' in body})
    results.append({'case':path.stem,'units':delivered,'article19_visible':any(u['contains_article19'] and u['model_visible'] for u in delivered)})
(root/'kb-delivery-audit.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
print('cases',len(results),'article19 delivered',sum(r['article19_visible'] for r in results))
