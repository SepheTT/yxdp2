#!/usr/bin/env python3
"""Offline replay + frozen scorer, writing only into a new evidence directory."""
import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys


def write(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2)+'\n',encoding='utf-8')


def compare(evaluation,current,baseline,stats):
    spec=importlib.util.spec_from_file_location('m4_score',evaluation/'score_m4.py')
    scorer=importlib.util.module_from_spec(spec); spec.loader.exec_module(scorer)
    coverage=json.loads((evaluation/'transcript-coverage.json').read_text())
    report={}
    for sample in scorer.PAGES:
        gold,covered,_=scorer.load_gold(evaluation,sample)
        decisions_path=evaluation/'adjudication'/f'{sample}.json'
        decisions=json.loads(decisions_path.read_text()) if decisions_path.exists() else {}
        excluded={(u['page_no'],dim) for u in stats[sample]['unreplayed_units'] for dim in u['dimensions']}
        values={}
        for label,folder in [('baseline',baseline),('current',current)]:
            scorer.SYSTEM_DIR=str(folder.resolve())
            system=scorer.load_system(evaluation,sample,covered)
            disagreements,agreements=scorer.initial_comparison(sample,gold,system)
            adjusted_g,adjusted_s,_,_=scorer.apply_adjudications(sample,gold,system,disagreements,scorer.agreement_sample(agreements),decisions)
            metrics={}
            for group,flag in [('complete',True),('incomplete',False)]:
                pages={int(p) for p,v in coverage[sample].items() if v['complete'] is flag}
                for dim in ('all',*scorer.DIMENSIONS):
                    def selected(x):
                        return x['page'] in pages and (x['page'],x['dimension']) not in excluded and (dim=='all' or x['dimension']==dim)
                    metrics[group+':'+dim]=scorer.metric([x for x in adjusted_g if selected(x)], [x for x in adjusted_s if selected(x)])
            values[label]=metrics
        delta={}
        for key,m in values['current'].items():
            old=values['baseline'][key]
            delta[key]={}
            for name,n,d in [('recall','recall_n','recall_d'),('field_accuracy','field_n','field_d')]:
                delta[key][name+'_pp']=100*(m[n]/m[d]-old[n]/old[d]) if m[d] and old[d] else None
        report[sample]={**values,'delta':delta,'missing_request_count':stats[sample]['missing_request_count'],
                        'excluded_page_dimensions':[list(x) for x in sorted(excluded)]}
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',type=Path,required=True,help='JSON: {s1:{snapshot:path,recording:path},s2:...,s3:...}')
    parser.add_argument('--output-dir',type=Path,required=True,help='Must not already exist')
    parser.add_argument('--baseline-dir',type=Path,default=Path(__file__).parent/'system-facts-r16')
    args=parser.parse_args()
    from app.services.patient_record_facts_replay import replay
    evaluation=Path(__file__).resolve().parent
    output=args.output_dir.resolve()
    if output==evaluation or evaluation in output.parents: raise ValueError('output must be outside evaluation/')
    manifest=json.loads(args.manifest.read_text())
    if set(manifest)!={'s1','s2','s3'}: raise ValueError('all three samples required')
    output.mkdir(parents=True,exist_ok=False)
    system=output/'system-facts'; system.mkdir(); stats={}
    for sample,inputs in sorted(manifest.items()):
        def source(key):
            p=Path(inputs[key]); return p if p.is_absolute() else args.manifest.resolve().parent/p
        result=replay(json.loads(source('snapshot').read_text()),source('recording'))
        stats[sample]=result['stats']
        write(system/f'{sample}.json',result['facts']); write(system/f'{sample}.replay.json',result['stats'])
    # score_m4 writes disagreements/report. Give it private copies, never the
    # frozen evaluation directory. Full reports are diagnostic if replay has gaps.
    for label,folder in [('current',system),('baseline',args.baseline_dir)]:
        target=output/label; target.mkdir()
        for name in ('gold-candidates','adjudication'): shutil.copytree(evaluation/name,target/name)
        shutil.copy2(evaluation/'transcript-coverage.json',target/'transcript-coverage.json')
        subprocess.run([sys.executable,str(evaluation/'score_m4.py'),'--evaluation-dir',str(target),
                        '--system-dir',str(folder.resolve())],check=True)
    write(output/'comparison.json',compare(evaluation,system,args.baseline_dir,stats))
    (output/'README.txt').write_text('comparison.json 为同范围比较：排除未重放单元影响的整页对应维度（标准答案无单元 ID）。\n'
        'current/report-m4.md 为未排除缺失的诊断报告，存在未重放时不能作为验收指标。\n'
        '指标仍为候选及已有判定下的暂定指标；真实模型、Claude 复核及用户抽查另行完成。\n')
    print(output/'comparison.json')


if __name__=='__main__': main()
