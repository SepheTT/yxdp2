"""Static input-size projection on recorded data, NOT a new-model replay."""
import asyncio,builtins,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[4];sys.path.insert(0,str(ROOT/'backend'))
os.environ['YXDP2_TEST_MODE']='1';builtins._yxdp2_test_mode=True
from app.services.patient_record_qa_service import QAService,prefilter_records,input_bound,compose_input,GENERIC_TERMS
from app.services.patient_record_qa_evidence import match_window

async def measure(path):
    rows=[json.loads(x) for x in path.read_text().splitlines()];ctx=rows[0]['context'];q=rows[0]['question'];e=QAService(ctx,None,None,None,None)
    exp=next(x['result'][0] for x in rows if x['kind']=='model' and 'expand' in x['task']);words=exp['terms']
    fs=[f for x in rows if x['kind']=='tool' and x['name']=='list_records' for f in x['result']['items']];new,deferred=prefilter_records(fs,q,words,exp['categories'])
    base={'question':q,'terms':words}
    sb=[b async for b in e.batches('select','records',[{'id':f['occurrence_id'],'dimension':f['dimension'],'fields':f['fields']} for f in new],base)]
    sources={}
    for r in rows:
        if r['kind']=='tool' and r['name']=='read_original':
            for i in r['result']['items']:
                s=i['source'];sources.setdefault((s['unit_id'],s['representation']),[]).append(i)
    hits=[h for r in rows if r['kind']=='tool' and r['name']=='search' for h in r['result']['items']]
    def rank(hit):
        found=hit.get('keywords',[hit.get('keyword')]);specific=[w for w in found if w and w not in GENERIC_TERMS and w not in {'O2','分钟','小时'}]
        return (not bool(specific),min((words.index(w) for w in specific if w in words),default=len(words)))
    items=[];missing=0;clinical_refs=set()
    for hit in sorted(hits,key=rank):
        for s in hit.get('sources') or [hit['source']]:
            candidates=sources.get((s['unit_id'],s['representation']),[])
            match=next((i for i in candidates if i['source']['start']<=s['start'] and s['end']<=i['source']['end']),None)
            if not match:missing+=1;continue
            a,b=match_window(match['text'],s['start']-match['source']['start'],s['end']-match['source']['start'])
            item={**match,'text':match['text'][a:b],'source':{**match['source'],'start':a+match['source']['start'],'end':b+match['source']['start']}}
            items.append(item)
            if any(w in {'血氧','血氧饱和度','氧饱和度','SpO2'} for w in hit.get('keywords',[])):clinical_refs.add(match['source']['source_ref'])
    fr=e.fragments(items);eb=[b async for b in e.batches('extract','originals',fr,base)]
    compose=next(x['context'] for x in rows if x['kind']=='model' and 'compose' in x['task'])
    # Include the originally omitted supplemental drafts, too.
    all_supplement=[f for r in rows if r['kind']=='model' and 'extract' in r['task'] and r.get('result') for f in r['result'][0]['facts']]
    body,omitted=compose_input(q,compose['classified'],all_supplement,compose['gap_count'],ctx['version_id'])
    return {'run_id':path.stem,'classification_rows':len(fs),'prefilter_candidates':len(new),'deferred_count':len(deferred),
        'select_batch_sizes':list(map(len,sb)),
        'select_input_bounds':[input_bound('select',{**base,'records':b,'source_id':ctx['version_id'],'source_kind':'patient_record'}) for b in sb],
        'recorded_search_hits':len(hits),'window_projection_items':len(items),'projection_missing_original':missing,
        'extract_batch_sizes':list(map(len,eb)),'extract_first_four_refs':sorted({i['source_ref'] for b in eb[:4] for i in b}),
        'oxygen_refs_total':len(clinical_refs),'oxygen_refs_in_first_four':len(clinical_refs & {i['source_ref'] for b in eb[:4] for i in b}),
        'composition_input_bound':input_bound('compose',{**body,'source_id':ctx['version_id'],'source_kind':'patient_record'}),
        'composition_omitted':len(omitted),'omitted_supplement_carried_to_verification':sum(k=='supplement' for k,_ in omitted),
        'limitations':['only recorded search results; Q03 additional three terms lack recordings',
            'windows clipped to recorded returned envelopes; not a new tool run',
            'new selection/extraction/composition outputs and semantic verdicts unknown']}

async def main():
    out=[]
    for name in ('c438d641-3c29-4d11-8411-af0322953166','edeca293-271c-42f5-8ad3-03f044794aed'):
        out.append(await measure(Path.home()/'.yxdp2/prp-qa-recordings'/f'{name}.jsonl'))
    Path(__file__).with_name('budget-projection.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps([{k:v for k,v in x.items() if k not in ('extract_first_four_refs','limitations')} for x in out],ensure_ascii=False))
if __name__=='__main__':asyncio.run(main())
