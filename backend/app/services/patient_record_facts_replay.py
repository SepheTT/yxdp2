"""Fact-call JSONL capture and fail-closed, database-free replay."""
from __future__ import annotations
import argparse
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
from app.llm.prompt_loader import load_prompt


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def sha(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def prompt_hash(task,schema):
    # Separate context from prompt. Include schema, system and JSON instructions
    # so changes to any model-visible contract invalidate old recordings.
    return sha({'system':load_prompt('system','base'),'task':load_prompt('tasks',task),
                'template':load_prompt('templates','json_output'),'schema':schema.model_json_schema()})


def request_key(task,context,schema,version):
    return {'task':task,'request_hash':sha({**context,'source_kind':'patient_record','source_id':version}),
            'prompt_hash':prompt_hash(task,schema)}


META_KEYS=('llm_mode','model_name','fallback_used','schema_fallback','fallback','schema_fallback_used',
           'finish_reason','completion_tokens','max_tokens')


class Recorder:
    def __init__(self,path,call,work_index=None):
        self.path=Path(path); self.call=call; self.work_index=work_index

    def __call__(self,task,context,schema,version,policy):
        row={'format':1,**request_key(task,context,schema,version),'work_index':self.work_index}
        try:
            result,meta=self.call(task,context,schema,version,policy)
        except Exception as exc:
            from app.services.patient_record_facts import safe_error
            from pydantic import ValidationError
            row.update(error='MODEL_OUTPUT_TRUNCATED' if isinstance(exc,json.JSONDecodeError) else
                       'MODEL_OUTPUT_MALFORMED' if isinstance(exc,ValidationError) else safe_error(exc))
            self.write(row)
            raise
        row.update(result=result,meta={k:meta[k] for k in META_KEYS if k in meta})
        self.write(row)
        return result,meta

    def write(self,row):
        row={**row,'record_hash':sha(row)}
        self.path.parent.mkdir(parents=True,exist_ok=True)
        fd=os.open(self.path,os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600)
        with os.fdopen(fd,'a',encoding='utf-8') as stream:
            fcntl.flock(stream,fcntl.LOCK_EX)
            stream.write(canonical(row)+'\n'); stream.flush(); os.fsync(stream.fileno())
            fcntl.flock(stream,fcntl.LOCK_UN)


class Replay:
    def __init__(self,path,*,recorded_responses=False):
        self.records={}; self.positions={}; self.missing=[]; self.work_index=None; self.used=0
        self.recorded_responses=recorded_responses; self.contract_drift=[]
        for line in Path(path).read_text(encoding='utf-8').splitlines():
            try:
                row=json.loads(line); expected=row.pop('record_hash')
                if row.get('format')!=1 or sha(row)!=expected: raise ValueError()
                key=tuple(row[k] for k in ('task','request_hash','prompt_hash'))
                payload={k:row[k] for k in ('result','meta','error') if k in row}
                if 'error' not in payload and not {'result','meta'}<=payload.keys(): raise ValueError()
                self.records.setdefault(key,[]).append(payload)
            except (ValueError,KeyError,TypeError) as exc:
                raise ValueError('RECORDING_CORRUPT') from exc

    def __call__(self,task,context,schema,version,policy):
        key=request_key(task,context,schema,version)
        lookup=tuple(key.values())
        if self.recorded_responses and lookup not in self.records:
            # Explicit diagnostic mode only: replay the original answers with
            # identical source inputs, ignoring new inventory hints/task prose.
            # Strict Replay remains the default and still checks both hashes.
            matches=[k for k in self.records if k[:2]==(task,key['request_hash'])]
            original={**context}
            if not matches and 'source_groups' in original:
                # Diagnostic reuse only: the new views contain the same
                # physical text/refs. This cannot validate new model behaviour.
                original.pop('source_groups')
                original_hash=sha({**original,'source_kind':'patient_record','source_id':version})
                matches=[k for k in self.records if k[:2]==(task,original_hash)]
            if not matches and 'units' in original:
                original['units']=[{k:v for k,v in u.items() if k!='source_items'} for u in original['units']]
                original_hash=sha({**original,'source_kind':'patient_record','source_id':version})
                matches=[k for k in self.records if k[:2]==(task,original_hash)]
            if len(matches)==1:
                lookup=matches[0]
                self.contract_drift.append({'work_index':self.work_index,'current':key,
                    'recorded_request_hash':lookup[1],'recorded_prompt_hash':lookup[2]})
        sequence=self.records.get(lookup,[])
        position=self.positions.get(lookup,0)
        if position>=len(sequence):
            reason=('recording_exhausted' if sequence else 'prompt_mismatch'
                    if any(k[:2]==(task,key['request_hash']) for k in self.records) else 'not_recorded')
            self.missing.append({**key,'work_index':self.work_index,'reason':reason})
            raise ValueError('REPLAY_MISSING')
        payload=sequence[position]
        self.positions[lookup]=position+1
        self.used+=1
        if 'error' in payload: raise ValueError(payload['error'])
        return copy.deepcopy(payload['result']),copy.deepcopy(payload['meta'])


def replay(snapshot,recording,*,recorded_responses=False):
    from app.services import patient_record_facts as facts
    if 'snapshot_json' in snapshot:
        snapshot=snapshot['snapshot_json']
        if isinstance(snapshot,str): snapshot=json.loads(snapshot)
    engine=Replay(recording,recorded_responses=recorded_responses); work=facts.build_work(copy.deepcopy(snapshot)); cache={}; results=[]; entries=[]
    for w in work:
        # Workers consume persisted canonical JSON, not build_work's in-memory
        # dictionaries. Include that boundary so replay catches ordering bugs.
        w=json.loads(facts.encode(w))
        engine.work_index=w['work_index']
        missing_before=len(engine.missing)
        for _ in range(3):  # Same bounded work attempts as the generation worker.
            result=facts.advance(w,cache,snapshot.get('version_id','v'),{},engine)
            if not result.get('retryable') or len(engine.missing)>missing_before: break
        results.append(result)
        atoms={a['atom_id']:a for a in w['atoms']}
        entries.extend((f"{w['work_index']}:{i}",facts.revalidate_stored_fact(f,atoms)) for i,f in enumerate(result['facts']))
    output=[{**f,'occurrence_id':occurrence,'page_no':f['source']['page_no']}
            for occurrence,f in facts.merge_identity_facts(entries)]
    unreplayed=[]
    for w,r in zip(work,results):
        for outcome in r['outcomes']:
            gaps=[g for g in outcome.get('dimension_gaps',[]) if g['reason_code']=='REPLAY_MISSING']
            if outcome['reason_code']=='REPLAY_MISSING' or gaps:
                atom=next(a for a in w['atoms'] if a['atom_id']==outcome['atom_id'])
                unreplayed.append({**outcome,'work_index':w['work_index'],'status':'unreplayed',
                    'unit_ids':atom.get('owned_unit_ids',[atom['unit_id']]),
                    'dimensions':sorted({d for g in gaps for d in g['dimensions']}) if gaps else list(facts.SCHEMAS)})
    return {'facts':output,'stats':{'ruleset':facts.RULESET,'matched_calls':engine.used,
        'mode':'recorded-responses-diagnostic' if recorded_responses else 'strict',
        'contract_drift_count':len(engine.contract_drift),'contract_drift':engine.contract_drift,
        'missing_request_count':len(engine.missing),'missing_requests':engine.missing,
        'unreplayed_units':unreplayed,'unreplayed_unit_count':len(unreplayed),
        'coverage':facts.coverage(work,results)},'results':results}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot',type=Path,required=True)
    parser.add_argument('--recording',type=Path,required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    parser.add_argument('--sample',choices=['s1','s2','s3'],required=True)
    args=parser.parse_args()
    result=replay(json.loads(args.snapshot.read_text()),args.recording)
    args.output_dir.mkdir(parents=True,exist_ok=True)
    for suffix,value in (('',result['facts']),('.replay',result['stats'])):
        (args.output_dir/f'{args.sample}{suffix}.json').write_text(canonical(value)+'\n',encoding='utf-8')
    print(canonical({k:result['stats'][k] for k in ('matched_calls','missing_request_count','unreplayed_unit_count')}))


if __name__=='__main__': main()
