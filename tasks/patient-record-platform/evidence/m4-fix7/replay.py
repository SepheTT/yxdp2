"""Offline replay of persisted r14 fields, NOT raw-model replay or acceptance.

Input facts have already passed r14 gates, so omitted/rejected model candidates
cannot be reconstructed. Unknown table mappings use an empty mapping. No gold
value is supplied to extraction. Gold is read only AFTER extraction for scoring.
"""
import copy
import importlib.util
import json
import os
from pathlib import Path
from tests.support.patient_record_real_fixture import resolve_real_fixture
import runpy
os.environ['YXDP2_TEST_MODE']='1'
import sys
if '--baseline' in sys.argv:
    import subprocess
    import types
    import app.services
    for name in ('patient_record_fact_layout','patient_record_fact_table_rules','patient_record_facts'):
        module_name='app.services.'+name
        module=types.ModuleType(module_name)
        module.__file__='git:38a3b1efd:backend/app/services/'+name+'.py'
        sys.modules[module_name]=module
        setattr(app.services,name,module)
        code=subprocess.check_output(['git','show','38a3b1efd:backend/app/services/'+name+'.py'],text=True)
        exec(compile(code,module.__file__,'exec'),module.__dict__)

from app.services import patient_record_facts as f
from app.services.patient_record_fact_table_rules import literal_mapping
load=runpy.run_path('backend/tests/support/patient_record_eval_fixture.py')['load']
BASE=Path('tasks/patient-record-platform/evaluation')
EVIDENCE=Path(__file__).resolve().parent
OUT=EVIDENCE/('baseline' if '--baseline' in sys.argv else '.')
OUT.mkdir(exist_ok=True)
coverage=json.loads((BASE/'transcript-coverage.json').read_text())

def replay(sample, meta):
    pages=[int(p) for p,v in coverage[sample].items() if v['complete']]
    previous=json.loads((BASE/f'system-facts-r14/{sample}.json').read_text())
    work=f.build_work(load(sample,pages));results=[];skipped=set();seen=set()
    for w in work:
        def reply(task,context,*args):
            if task==f.FACT_MAP_TASK:
                # Frozen fixture for the observed 2-up report, no inferred schema.
                fixed=json.loads(resolve_real_fixture('patient_record_facts/structured_outputs.json').read_text())
                if context['header']==['NO','项目名称','结果','参考值','单位']*2:return fixed['lab_double'],meta
                return {'series':[],'ignored_columns':[],'semantic_columns':[]},meta
            available=list(w['atoms']);refs={}
            for u in context['units']:
                a=next((a for a in available if a['text']==u['text']),None)
                if a is not None:refs[u['ref']]=a;available.remove(a)
            def find(src):
                return next((ref for ref,a in refs.items() if a['page_no']==src['page_no'] and a['row_no']==src.get('row_no') and
                    src['unit_id'] in a.get('owned_unit_ids',[a['unit_id']])),None)
            candidates=[];used=set()
            for i,old in enumerate(previous):
                sources=old.get('sources') or []
                if not sources:continue
                mapped=[find(s) for s in sources]
                if not mapped[0]:continue
                if None in mapped:skipped.add(i);continue
                seen.add(i);ordered=list(dict.fromkeys(mapped));used.update(ordered)
                candidates.append({'ref':ordered[0],'dimension':old['dimension'],'fields':copy.deepcopy(old['fields']),
                    'additional_sources':[{'ref':r} for r in ordered[1:]],'uncertain':old['quality']=='needs_review'})
            return {'facts':candidates,'no_fact':[u['ref'] for u in context['units'] if u['ref'] not in used],
                    'needs_review':[],'failed':[]},meta
        results.append(f.advance(w,{},'offline',{},reply))
    facts=[x for r in results for x in r['facts']]
    atoms={a['atom_id']:a for w in work for a in w['atoms']}
    for fact in facts:f.revalidate_stored_fact(fact,atoms)
    facts=[fact for _,fact in f.merge_identity_facts(enumerate(facts))]
    for fact in facts:fact['page_no']=fact['source']['page_no']
    (OUT/f'replay-{sample}.json').write_text(json.dumps(facts,ensure_ascii=False,indent=2)+'\n')
    # Compare each pre-existing disagreement; each new fact may close only one
    # missed/mismatch entry, and no conclusion is drawn for extras here.
    spec=importlib.util.spec_from_file_location('score',BASE/'score_m4.py');sc=importlib.util.module_from_spec(spec);spec.loader.exec_module(sc)
    entries=json.loads((EVIDENCE/'complete-disagreements.json').read_text());used=set();closed=[];recalled=[]
    for d in entries:
        if d['sample']!=sample or d['type']=='extra':continue
        gold=d['gold']
        if d['type']=='field_mismatch' and not sc.different_fields(gold,d['system']): continue
        for i,x in enumerate(facts):
            if i in used or x['page_no']!=d['page'] or x['dimension']!=d['dimension']:continue
            g={**gold,'page':d['page']};sysfact={**x,'page':x['page_no']}
            if d['type']=='missed' and sc.match_kind(g,sysfact) and d['id'] not in recalled: recalled.append(d['id'])
            if sc.match_kind(g,sysfact) and not sc.different_fields(g,sysfact):
                closed.append(d['id']);used.add(i);break
    return {'facts':len(facts),'failed_work':sum(r['status']=='failed' for r in results),
            'archived_input_facts_seen':len(seen),'input_sources_outside_work':len(skipped),
            'closed_missed_or_mismatch':len(closed),'closed_ids':closed,'recalled_missed_ids':recalled,'coverage':f.coverage(work,results)}

if __name__=='__main__':
    # Pure constants from the existing test fixture; no test package imports.
    import ast
    module=ast.parse(Path('backend/tests/unit/test_patient_record_facts.py').read_text())
    meta=next(ast.literal_eval(n.value) for n in module.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='META' for t in n.targets))
    report={s:replay(s,meta) for s in coverage}
    (OUT/'replay-summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({s:{k:v for k,v in r.items() if k not in {'closed_ids','recalled_missed_ids','coverage'}} for s,r in report.items()},ensure_ascii=False,indent=2))
