"""Exact old-fact retention, export agreement, new source revalidation; no scoring."""
import collections,json
from pathlib import Path
from offline import OUT,ROOT,read,f

def key(fact,keys=None):
    data={k:v for k,v in fact.items() if k!='occurrence_id' and (keys is None or k in keys)}
    if keys is not None:
        data.pop('sources',None)
    return json.dumps(data,sort_keys=True,ensure_ascii=False)
summary={}
for sample in ['s1','s4','s5']:
    before=read(f'/tmp/prp-fix13-before-{sample}.json');after=read(f'/tmp/prp-fix13-after-{sample}.json')
    old,new=before['facts'],after['facts']
    missing=collections.Counter(map(key,old))-collections.Counter(map(key,new))
    exported=read(ROOT/f'tasks/patient-record-platform/evaluation/system-facts-fix12/{sample}.json')
    # Export carries a public subset of fact fields. Compare that exact subset,
    # plus a separate source multiset check below.
    keys=set(exported[0])-{'occurrence_id'}
    export_diff=collections.Counter(key(z,keys) for z in exported)-collections.Counter(key(z,keys) for z in old)
    reverse=collections.Counter(key(z,keys) for z in old)-collections.Counter(key(z,keys) for z in exported)
    atoms={a['atom_id']:a for w in after['work'] for a in w['atoms']}
    # Source exports are a reduced view. Compare membership and multiplicity
    # separately from ordering at the persistence/export boundary.
    def source_key(fact):
        return json.dumps(sorted((json.dumps({k:s[k] for k in ('document_type','excerpt','page_no','unit_id','row_no')},sort_keys=True) for s in fact['sources'])))
    export_sources=collections.Counter((key(z,keys),source_key(z)) for z in exported)
    baseline_sources=collections.Counter((key(z,keys),source_key(z)) for z in old)
    source_diff=sum((export_sources-baseline_sources).values())
    errors=[]
    unmerged=[z for r in after['results'] for z in r['facts']]
    for fact in unmerged:
        try:f.revalidate_stored_fact(fact,atoms)
        except ValueError as exc:errors.append({'fact_id':fact['fact_id'],'error':str(exc)})
    old_ids={z['fact_id'] for z in old};added=[z for z in new if z['fact_id'] not in old_ids]
    old_assertions=[z for z in old if 'assertion' in z['fields']]
    calls_same=[(c['task'],c['request_hash'],c['prompt_hash']) for c in before['calls']]==[(c['task'],c['request_hash'],c['prompt_hash']) for c in after['calls']]
    summary[sample]={'before':len(old),'after':len(new),'old_facts_missing_or_changed':sum(missing.values()),
        'baseline_export_missing':sum(export_diff.values()),'baseline_export_extra':sum(reverse.values()),'baseline_export_source_set_difference':source_diff,
        'old_assertion_facts_preserved':len(old_assertions),'source_revalidation_count':len(unmerged),'source_revalidation_errors':errors,
        'recorded_request_sequence_unchanged':calls_same,'additions':[{'page':p,'dimension':d,'count':n} for (p,d),n in sorted(collections.Counter((z['page_no'],z['dimension']) for z in added).items())]}
    assert not missing and not export_diff and not reverse and not source_diff and not errors and calls_same,summary[sample]
(OUT/'comparison.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(summary,ensure_ascii=False,indent=2))
