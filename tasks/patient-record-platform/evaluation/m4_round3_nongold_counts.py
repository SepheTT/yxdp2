#!/usr/bin/env python3
"""Read-only local non-gold deterministic comparison; output aggregate counts only."""
from collections import Counter
import argparse
import json
from pathlib import Path
import random
import re
import sys
from unittest.mock import patch

from regress_m4 import offline_guard


def record_numbers(snapshot):
    text=''.join(re.sub(r'\s','',u['full_text']) for u in snapshot['units'] if u['page_no']==1)
    return set(re.findall(r'(?:病案号|住院号)[:：]?([0-9]{4,})',text))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-counts',type=Path,required=True)
    args=parser.parse_args()
    import psycopg
    evidence=Path.home()/'.yxdp2/m4-closeout-20261004'
    protocol=Path(__file__).parent/'m4-content-acceptance-protocol.md'
    excluded=set(re.findall(r'`([a-f0-9]{8}-[a-f0-9-]{27,})`',protocol.read_text()))
    numbers=set();titles=set()
    for sample in ('s1','s4','s5'):
        snapshot=json.loads((evidence/f'real-round2/run-1/{sample}.snapshot.json').read_text())
        excluded.add(snapshot['version_id']);numbers.update(record_numbers(snapshot))
        for unit in [u for u in snapshot['units'] if u['page_no']==1][:8]:
            titles.update(re.sub(r'\s','',m[1]) for m in re.finditer(
                r'(?:^|\n)\s*([\u4e00-\u9fff]{2,30}医院)',unit['full_text']))
    # Credentials here are the explicitly supplied local development defaults.
    # Never load dotenv or application settings to discover a database.
    def connection(db):
        return psycopg.connect(host='127.0.0.1',port=5432,user='postgres',password='postgres',
            dbname=db,options='-c default_transaction_read_only=on')
    with connection('pharmacy_review_prp_dev') as conn:
        hashes={h for v,h in conn.execute('SELECT version_id,file_sha256 FROM encounter_versions') if v in excluded and h}
        for _,raw in conn.execute('SELECT version_id,snapshot_json FROM encounter_fact_generations WHERE version_id=ANY(%s)',(list(excluded),)):
            numbers.update(record_numbers(json.loads(raw)))
    snapshots=[];searched={};seen_hashes=set()
    for db in ('pharmacy_review_prp_dev','pharmacy_review'):
        with connection(db) as conn:
            assert conn.execute('SHOW transaction_read_only').fetchone()[0]=='on'
            rows=conn.execute("""SELECT DISTINCT ON (g.version_id) g.version_id,v.file_sha256,g.snapshot_json,e.hospital
                FROM encounter_fact_generations g JOIN encounter_versions v ON v.version_id=g.version_id
                JOIN encounters e ON e.encounter_id=v.encounter_id
                WHERE g.status IN ('published','superseded') ORDER BY g.version_id,g.created_at DESC""").fetchall()
        counts=Counter(available_versions=len(rows))
        for version,file_hash,raw,hospital in rows:
            if version in excluded or file_hash in hashes:
                counts['excluded_gold_version_or_pdf']+=1;continue
            snapshot=json.loads(raw)
            page='\n'.join(u['full_text'] for u in snapshot['units'] if u['page_no']==1)
            # Require matching institutional metadata AND a printed heading.
            if re.sub(r'\s','',hospital or '') not in titles or not any(t in re.sub(r'\s','',page) for t in titles):
                counts['hospital_not_verified']+=1;continue
            identifiers=record_numbers(snapshot)
            if not identifiers or identifiers&numbers:
                counts['identity_unknown_or_gold_case']+=1;continue
            counts['eligible_versions']+=1
            if file_hash in seen_hashes:counts['duplicate_pdf']+=1;continue
            seen_hashes.add(file_hash);snapshots.append(snapshot)
        searched[db]=dict(counts)
    # No more database or network access after the frozen in-memory read.
    offline_guard();sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'backend'))
    from app.services import patient_record_facts as f
    from app.services import patient_record_fact_literal_recovery as recovery
    from app.services.patient_record_models import MODEL
    # Fixture metadata passes the unmodified route gate, just like unit tests;
    # this callable is local and never invokes a provider.
    meta={'llm_mode':'remote_exact','model_name':MODEL}

    def stub(task,context,*args):
        if task==f.FACT_MAP_TASK:
            return {'series':[],'ignored_columns':[],'semantic_columns':list(range(len(context['header'])))},meta
        return {'facts':[],'no_fact':[u['ref'] for u in context['units']],'needs_review':[],'failed':[]},meta

    def deterministic(snapshot,enabled):
        work=f.build_work(snapshot);cache={};facts=[];lookup={}
        with patch.object(recovery,'recover',recovery.recover if enabled else lambda data,*args:data):
            for job in work:
                lookup.update({a['atom_id']:a for a in job['atoms']})
                result=f.advance(job,cache,snapshot.get('version_id','v'),{},stub)
                facts.extend(result['facts'])
        return facts,lookup

    details=[]
    for index,snapshot in enumerate(snapshots,1):
        before,_=deterministic(snapshot,False);after,lookup=deterministic(snapshot,True)
        old=Counter(f.encode([x['dimension'],x['fields'],x['sources']]) for x in before)
        new=[]
        for x in after:
            key=f.encode([x['dimension'],x['fields'],x['sources']])
            if old[key]:old[key]-=1
            else:new.append(x)
        # The current independent case has few additions. Audit every addition
        # instead of imposing an arbitrary sample cap; randomize only order.
        rng=random.Random(20261005);sample=rng.sample(new,len(new))
        audit=Counter()
        for fact in sample:
            try:
                f.revalidate_stored_fact(fact,lookup)
                text='\n'.join(lookup[s['atom_id']]['text'] for s in fact['sources'])
                compact=lambda v:re.sub(r'\s','',v)
                fields=fact['fields'];dim=fact['dimension']
                if dim=='lab_result':
                    # Independently check direct pairing or an explicit shared
                    # predicate. Never use this sample's missing-gold metric.
                    name=compact(fields['name']);value=compact(fields['result']);raw=compact(text)
                    direct=list(re.finditer(re.escape(name)+r'[:：]?'+re.escape(value),raw))
                    # Keep physical newlines as list boundaries. Removing all
                    # whitespace can attach a preceding heading to the first
                    # member and falsely reject an explicit shared predicate.
                    lines=re.sub(r'[^\S\n]+','',text)
                    shared=[m for m in re.finditer(
                        r'(?:^|[:：。；;\n])([^。\n；;:：]+、[^。\n；;:：]+?)(?:[:：]|均)'
                        +re.escape(value)+r'(?=[，,；;。\n]|$)',lines)
                        if name in m[1].split('、')]
                    # Repeated identical pairs in a cited paragraph are not
                    # evidence of mis-splitting. The fact still has to pass the
                    # unchanged publication validator and old-fact conservation.
                    valid=bool(direct or shared)
                    if len(direct)>1 or len(shared)>1:
                        audit['repeated_identical_pair']+=1
                    if fields.get('unit'):
                        valid=valid and any(raw[m.end():].startswith(compact(fields['unit'])) for m in direct)
                elif dim=='exam_report':
                    valid=all(compact(v) in compact(text) for k,v in fields.items() if k in {'name','time','findings','conclusion'})
                elif dim=='procedure':valid='已施手术' in text and compact(fields['name']) in compact(text)
                else:
                    valid=all(compact(v) in compact(text) for k,v in fields.items() if k!='category')
                    if dim=='diagnosis' and fields.get('category'):
                        heading='初步诊断|入院诊断' if fields['category']=='入院' else re.escape(fields['category'])+'诊断'
                        valid=valid and bool(re.search(heading,text))
                audit['structural_pass' if valid else 'possible_mis_split']+=1
            except ValueError:audit['evidence_failure']+=1
        details.append({'sample':f'non-gold-{index}','facts_before':len(before),'facts_after':len(after),
            'by_dimension_before':dict(Counter(x['dimension'] for x in before)),
            'by_dimension_after':dict(Counter(x['dimension'] for x in after)),
            'new_or_changed_facts':len(new),'old_exact_facts_not_retained':sum(old.values()),
            'sample_seed':20261005,'sample_count':len(sample),'sample_audit':dict(audit)})
    output={'mode':'deterministic-only-no-model','databases_read_only':True,'searched':searched,
            'independent_non_gold_pdf_count':len(snapshots),'samples':details,
            'limitation':'Structural sample only; no clinical adjudication, new hospital or gold accuracy proof.'}
    args.output_counts.write_text(json.dumps(output,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(output,ensure_ascii=False))


if __name__=='__main__':main()
