"""Offline structural replay, not model-content acceptance. No DB or network calls.

Run from the checkout root with PYTHONPATH=backend and YXDP2_TEST_MODE=1.
Only aggregate counts / hashes are written; candidate gold is deliberately unused.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from tests.support.patient_record_real_fixture import resolve_real_fixture
import subprocess
import sys
import types
from collections import Counter

os.environ['YXDP2_TEST_MODE']='1'
ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT/'backend'))
from app.services import patient_record_facts as f
from app.services import patient_record_fact_layout as layout
spec=importlib.util.spec_from_file_location('fixture',ROOT/'backend/tests/support/patient_record_eval_fixture.py')
fixture=importlib.util.module_from_spec(spec); spec.loader.exec_module(fixture)
META={'llm_mode':'remote_exact','model_name':'qwen3.8-27b'}

def recorded(task,context,*args):
    if task==f.FACT_MAP_TASK:
        header=context['header']; columns={}
        for i,h in enumerate(header):
            for key,labels in {'name':['项目','检测项目'],'result':['结果','检测结果'],
                               'unit':['单位','测量单位'],'reference_range':['参考范围','参考区间']}.items():
                if h in labels: columns[key]=i
        return {'series':[{'dimension':'lab_result','columns':columns}],
                'ignored_columns':[i for i in range(len(header)) if i not in columns.values()]},META
    # No semantic extraction in this replay. Mark it explicitly pending review.
    return {'facts':[],'no_fact':[],'needs_review':[a['ref'] for a in context['units']],'failed':[]},META

def run(snap):
    work=f.build_work(snap); cache={}; results=[f.advance(w,cache,'offline',{},recorded) for w in work]
    facts=[x for r in results for x in r['facts']]
    for w,r in zip(work,results):
        for fact in r['facts']: f.revalidate_stored_fact(fact,{a['atom_id']:a for a in w['atoms']})
    return work,results,facts

def baseline_rows(snap):
    # Pin baseline to the unmodified /12 implementation in this branch's HEAD.
    old=types.ModuleType('old_layout')
    exec(subprocess.check_output(['git','show','HEAD:backend/app/services/patient_record_fact_layout.py'],cwd=ROOT,text=True),old.__dict__)
    owners={uid:d for d in snap['documents'] for uid in d['unit_ids']}
    units=old.reconstruct(snap['units'],snap['selected_sources'],owners)
    return sum(len(u['layout_rows'])-1 for u in units if u.get('layout_rows'))

result={'ruleset':f.RULESET,'semantic_extraction':False,'real_model_requests':0,'database_connections':0,
        'baseline_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        'labs':{},'orders':{},'nursing':{},'identity_r12_projection':{},'input_sha256':{}}
for page in [24,25,26,27]:
    snap=fixture.load('s1',[page]); work,results,facts=run(snap)
    result['labs'][page]={'r12_reconstructed_rows':baseline_rows(snap),
        'r13_reconstructed_rows':sum(bool(a.get('cell_sources')) and not a['header_no_fact'] for w in work for a in w['atoms']),
        'validated_lab_facts':sum(x['dimension']=='lab_result' for x in facts),
        'source_units':len(snap['units']),'covered_units':len(f.coverage(work,results)['units'])}
for section,pages in [('orders',list(range(40,47))),('nursing',[60,62,63,67,69,74,82,85,86,91,108,110])]:
    snap=fixture.load('s3',pages); work,results,facts=run(snap)
    for page in pages:
        fs=[x for x in facts if x['source']['page_no']==page]
        result[section][page]={'validated_facts':len(fs),'dimensions':dict(Counter(x['dimension'] for x in fs)),
            'names':dict(Counter(x['fields']['name'] for x in fs)) if section=='nursing' else {},
            'needs_review':sum(x['quality']=='needs_review' for x in fs),
            'source_unreadable':sum(o['page_no']==page and o['reason_code']=='SOURCE_UNREADABLE' for r in results for o in r['outcomes'])}
    result[section]['coverage']=f.coverage(work,results)['uncovered']
for sample in ['s1','s2','s3']:
    p=ROOT/f'tasks/patient-record-platform/evaluation/system-facts-r12/{sample}.json'
    raw=json.loads(p.read_text())
    # Exported /12 fields/sources can demonstrate only merge cardinality, not a
    # /13 rerun or fresh source validation of historical facts.
    if sample=='s3':
        for page,row in result['nursing'].items():
            if page=='coverage': continue
            row['r12_published_vital_signs']=sum(x['dimension']=='vital_sign' and x['page_no']==int(page) for x in raw)
    merged=f.merge_identity_facts([(str(i),x) for i,x in enumerate(raw)])
    result['identity_r12_projection'][sample]={'before':len(raw),'after':len(merged),
        'removed_repeated_identity_facts':len(raw)-len(merged),
        'sources_before':sum(len(x['sources']) for x in raw),
        'sources_after':sum(len(x['sources']) for _,x in merged)}
    result['input_sha256'][str(p.relative_to(ROOT))]=hashlib.sha256(p.read_bytes()).hexdigest()
for p in sorted((resolve_real_fixture('patient_record_facts/eval_pages', required='s1/content_units.csv')).rglob('*')):
    if p.is_file(): result['input_sha256'][str(p.relative_to(ROOT))]=hashlib.sha256(p.read_bytes()).hexdigest()
output=Path(__file__).with_name('offline-results.json');output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({k:v for k,v in result.items() if k!='input_sha256'},ensure_ascii=False,indent=2))
