import hashlib,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
phase=sys.argv[1] if len(sys.argv)>1 else 'before'
out=ROOT/'.codex-out/matrix'/phase
captures=[json.loads(p.read_text()) for p in (out/'captures').glob('*.json')]
def strings(value):
    if isinstance(value,str):yield value
    elif isinstance(value,list):
        for v in value:yield from strings(v)
    elif isinstance(value,dict):
        for k,v in value.items():
            if k not in {'api_base','authorization','token','api_key','dsn'}:yield from strings(v)
results=[]
for p in sorted(out.glob('[0-9][0-9]-*.json')):
    if p.stem.count('-')!=1:continue
    d=json.loads(p.read_text());case=d['case'];g=case['genre'];suffix='-injection' if case.get('injection') else '-long' if case.get('long') else ''
    body=(ROOT/'.codex-out/corpus'/(g+suffix+'.txt')).read_text()
    runids={v['runtime_run_id'] for v in d['turns']}|{v['run_id'] for v in d['children']}
    cs=[c for c in captures if c.get('request',{}).get('run_id') in runids]
    generated=[];reviews=[]
    for c in cs:
        ms=c.get('request',{}).get('messages') or [];texts=list(strings(ms))
        is_review=any('conversation_user_messages' in t and 'candidate_text' in t for t in texts)
        found=any(body in t or body in t.replace('\\n','\n').replace('\\"','"') for t in texts)
        (reviews if is_review else generated).append(found)
    results.append({'case':case['id'],'answer_sha256':hashlib.sha256(d['answer'].encode()).hexdigest(),'audited_calls':d['model_calls'],'capture_calls':len(cs),'generator_full_body_visible':generated,'review_full_body_visible':reviews,'turns':len(d['turns'])})
(out/'visibility-audit.json').write_text(json.dumps(results,indent=2))
print(json.dumps(results,indent=2))
