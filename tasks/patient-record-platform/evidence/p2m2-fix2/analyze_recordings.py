"""Checkpoint replay: no model or database, no invented semantic verdicts.
Outputs hashes, counts and physical ranges, never patient narrative.
"""
import asyncio
from collections import Counter
import json
from pathlib import Path
from app.services.patient_record_qa_replay import sha
from app.services.patient_record_qa_service import QAService, encoded, search_assertion, input_bound
from app.services.patient_record_fact_assertions import MARKERS
from app.services.patient_record_qa_contract import QAFacts
from unittest.mock import patch

ROOT=Path(__file__).parent

async def analyze(prefix):
    path=next((Path.home()/'.yxdp2/prp-qa-recordings').glob(prefix+'-*.jsonl'))
    rows=[]
    for n,line in enumerate(path.read_text().splitlines(),1):
        row=json.loads(line);h=row.pop('hash');assert sha(row)==h
        row['line']=n;rows.append(row)
    snapshot=rows[0];final=next(r['result'] for r in rows if r['kind']=='final')
    models=[r for r in rows if r['kind']=='model']
    comp=next(r for r in models if r['task'].endswith('compose_v1'))
    supplement=[f for r in models if r['line']<comp['line'] and r['task'].endswith('extract_v1') for f in QAFacts.model_validate(r['result'][0]).model_dump(exclude_none=True)['facts']]
    omitted=[f for f in supplement if f not in comp['context']['supplement']]
    follow=[f for r in models if r['line']>comp['line'] and r['task'].endswith('extract_v1') for f in QAFacts.model_validate(r['result'][0]).model_dump(exclude_none=True)['facts']]
    drafts=QAFacts.model_validate(comp['result'][0]).model_dump(exclude_none=True)['facts']+omitted+follow
    obj=QAService(snapshot['context'],None,None,None,None);obj.question=snapshot['question']
    read_items=[i for r in rows if r['kind']=='tool' and r['name']=='read_original' for i in (r.get('result') or {}).get('items',[])]
    for i in read_items:
        for s in (i.get('source'),i.get('header_source')):
            if s:obj.sources[s['source_ref']]=s
    seen=set();checks=[]
    for f in drafts:
        key=encoded({'text':f['text'],'citations':f['citations']})
        if key in seen:continue
        seen.add(key);fid=f'f{len(seen)}'
        before=len(obj.gate_diagnostics)
        with patch('app.services.patient_record_qa_service.search_assertion',return_value=False):
            old=obj.gate(f)
        details=obj.gate_diagnostics[before:]
        new=obj.gate(f)
        if not old:
            literal=[]
            for c in f['citations']:
                s=obj.sources.get(c['source_ref']);excerpt=c['excerpt'];text=(s or {}).get('excerpt','')
                pos=text.find(excerpt)
                literal.append({'page':(s or {}).get('page_no'),'unit_id':(s or {}).get('unit_id'),
                    'claimed':[c.get('start'),c.get('end')], 'excerpt_length':len(excerpt),
                    'literal_range':[s['start']+pos,s['start']+pos+len(excerpt)] if s and pos>=0 else None,
                    'unique':pos>=0 and text.find(excerpt,pos+1)<0})
            missing=[]
            if details[-1]['reason']=='assertion_marker_missing':
                import re
                for c in f['citations']:
                    s=obj.sources[c['source_ref']];pos=s['excerpt'].find(c['excerpt'])
                    if pos<0:continue
                    clauses=[m.group() for m in re.finditer(r'[^。；;\n]+',s['excerpt']) if m.start()<pos+len(c['excerpt']) and m.end()>pos]
                    missing.extend(m.group() for clause in clauses for m in MARKERS.finditer(clause) if m.group() not in f['text'])
            checks.append({'fact_id':fid,'text_sha256':sha(f['text']),'candidate_ids':f.get('candidate_ids',[]),
                'missing_markers':list(dict.fromkeys(missing)),
                'reason':details[-1]['reason'],'citations':literal,'fix2_gate':bool(new)})
    retained=[f for f in final['facts'] if obj.gate(f)]
    removed=[{'id':f['id'],'reason':'search_process_or_absence_assertion'} for f in final['facts'] if not obj.gate(f)]
    classification=[f for r in rows if r['kind']=='tool' and r['name']=='list_records' for f in r['result']['items']]
    decisions={s['id']:s['decision'] for r in models if r['task'].endswith('select_v1') for s in r['result'][0]['selections']}
    selected=[f for f in classification if decisions.get(f['occurrence_id']) in ('relevant','uncertain')]
    direct=[];candidates=[]
    for f in selected:
        # Reconstruct the exact classification read phase (before first search).
        originals=[]
        locations={(s['page_no'],s['unit_id']) for s in f['sources']}
        first_search=min(r['line'] for r in rows if r['kind']=='tool' and r['name']=='search')
        for r in rows:
            if r['line']>=first_search:break
            if r['kind']=='tool' and r['name']=='read_original':
                originals.extend(i for i in r['result']['items'] if (i['source']['page_no'],i['source']['unit_id']) in locations)
        draft=obj.classified_draft(f,originals);sources=obj.gate(draft)
        direct.append({'id':f['occurrence_id'],'gate_pass':bool(sources),'pages':sorted({i['source']['page_no'] for i in originals})})
        if sources:candidates.append({**draft,'id':f['occurrence_id'],'sources':sources})
    batches=[b async for b in obj.verification_batches(candidates)]
    search_hits=Counter();read_counts=Counter();extract_counts=Counter()
    for r in rows:
        if r['kind']=='tool' and r['name']=='search':
            for i in r['result']['items']:
                for s in i.get('sources') or [i['source']]:search_hits[(s['page_no'],s['representation'])]+=1
        if r['kind']=='model' and r['task'].endswith('extract_v1'):
            for i in r['context']['originals']:
                s=obj.sources[i['source_ref']];extract_counts[(s['page_no'],s['representation'])]+=1
    for i in read_items:read_counts[(i['source']['page_no'],i['source']['representation'])]+=1
    def locations(counter):return [{'page':p,'representation':rep,'count':n} for (p,rep),n in sorted(counter.items())]
    return {'qa_run_id':snapshot['context']['qa_run_id'],'recording_sha256':__import__('hashlib').sha256(path.read_bytes()).hexdigest(),
        'baseline_exact_replay':json.loads((path.parent/(prefix+'-fix2-baseline.json')).read_text())['replay'],
        'model_calls':len(models),'elapsed_seconds':final['budget']['elapsed_seconds'],
        'pipeline':{'scanned':len(classification),'prefilter':final['checklist']['prefilter'],'select':dict(Counter(decisions.values())),
            'selected':len(selected),'compose_classified':len(comp['context']['classified']),'compose_classified_facts':sum(bool(f['candidate_ids']) for f in comp['result'][0]['facts']),
            'compose_supplement':len(comp['context']['supplement']),'compose_omitted_supplement':len(omitted),
            'final':final['checklist']['counts']},
        'expanded':[r['result'][0] for r in models if r['task'].endswith(('expand_v1','followup_v1'))],
        'search_hits':locations(search_hits),'read_items':locations(read_counts),'model_extract_pieces':locations(extract_counts),
        'rejected_drafts':checks,'rejection_counts':dict(Counter(c['reason'] for c in checks)),
        'checkpoint_replay':{'previously_published':len(final['facts']),'retained':len(retained),'removed':removed,
            'classification':sum(f['origin']=='classification' for f in retained),
            'note':'Same recorded semantic decisions; retained is not new clinical acceptance. No wrong offsets repaired.'},
        'direct_candidates':direct,'direct_gate_pass':len(candidates),'direct_verify_batches':len(batches),
        'direct_verify_input_bounds':[input_bound('verify',{**obj.verify_payload(b),'source_kind':'patient_record','source_id':obj.context['version_id']}) for b in batches],
        'new_candidate_semantic_verdicts':'not available; requires real rerun'}

async def main():
    result={q:await analyze(p) for q,p in [('Q03','8526f09a'),('Q06','e1caf6ef')]}
    (ROOT/'recording-analysis.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    for q,r in result.items():print(q,r['pipeline']['select'],r['rejection_counts'],r['checkpoint_replay'],r['direct_gate_pass'],r['direct_verify_input_bounds'])
if __name__=='__main__':asyncio.run(main())
