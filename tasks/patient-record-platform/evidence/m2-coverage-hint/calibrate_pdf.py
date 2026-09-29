"""Check the production render path with explicit local original PDFs; no DB."""
import argparse
import json
from pathlib import Path
from time import perf_counter
import fitz
from calibrate import PAGES, inputs
from app.services.patient_record_coverage import coverage_signal, render_coverage_image

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--s1',required=True,type=Path)
parser.add_argument('--s3',required=True,type=Path)
args=parser.parse_args()
results=[]
for sample,path in [('s1',args.s1),('s3',args.s3)]:
    with fitz.open(path) as pdf:
        for s,n,expected in PAGES:
            if s!=sample:continue
            _,transcript=inputs(s,n)
            times=[]
            for _ in range(3):
                start=perf_counter()
                signal=coverage_signal(render_coverage_image(pdf[n-1]),transcript)
                times.append((perf_counter()-start)*1000)
            results.append({'sample':s,'page':n,'expected':expected,'triggered':signal['triggered'],
                            'render_and_detect_ms':round(sorted(times)[1],2),**signal['value']})
Path(__file__).with_name('pdf-calibration.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
print('mismatches',[(r['sample'],r['page']) for r in results if r['expected'] is not None and r['expected']!=r['triggered']])
print('render+detect_ms',min(r['render_and_detect_ms'] for r in results),max(r['render_and_detect_ms'] for r in results))
