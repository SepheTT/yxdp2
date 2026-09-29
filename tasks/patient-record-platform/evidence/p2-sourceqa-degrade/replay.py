"""Offline segmentation replay; stores counts and <=60-character excerpts only."""
import importlib.util
import json
import re
from pathlib import Path
from app.services.patient_record_sourceqa_enhanced import _candidate_from_answer_body
spec=importlib.util.spec_from_file_location('before', Path(__file__).with_name('baseline_segmenter.py'))
old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
out=Path(__file__).resolve().parent
root=out.parents[3]
rows=[]
def compare(label, body):
    if not body:
        rows.append(dict(input=label,input_chars=0,before_segments=0,before_chars=0,after_segments=0,after_chars=0,unavailable='saved body is empty; original generated draft is not in this record'))
        return
    try:
        before=old._candidate_from_answer_body(body)
        old_count=len(before['segments']);old_chars=sum(len(s['text']) for s in before['segments']);error=None
    except ValueError as exc:
        old_count=old_chars=0;error=str(exc)
    new=_candidate_from_answer_body(body)
    text=''.join(s['text'] for s in new['segments'])
    assert text==body
    rows.append(dict(input=label,input_chars=len(body),input_paragraphs=len([p for p in re.split(r'\n[ \t]*\n+',body) if p.strip()]),before_segments=old_count,before_chars=old_chars,
                     before_error=error,after_segments=len(new['segments']),after_chars=len(text),
                     excerpts=[s['text'][:60] for s in new['segments']]))
for q in ['Q08-r1','Q08-r2','Q11-r1','Q11-r2']:
    path=Path('/Users/ryan/.yxdp2/prp-sourceqa-replays')/(q+'.json')
    data=json.loads(path.read_text()); raw=json.loads(data['final_raw'])
    compare('external/'+q,raw['body'])
    path=root/'tasks/patient-record-platform/evidence/p2-sourceqa-final/results'/(q+'.json')
    data=json.loads(path.read_text())['result']['result']
    compare('saved_publication/'+q,data.get('answer_body',''))
compare('synthetic/Q08-five-refs', '事实[S1][S2][S3][S4][S5]')
compare('synthetic/Q08-long-sentences', '长句。'*600+'[S1]')
compare('synthetic/Q08-unsplittable', '字'*1300+'[S1]')
compare('synthetic/Q11-bold-19-items', '引导[S1]\n\n**项目**\n\n'+'\n'.join(f'- 项目{i}' for i in range(19)))
(out/'replay.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n')
for row in rows:
    print({k:v for k,v in row.items() if k!='excerpts'})
