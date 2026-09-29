"""Offline calibration, no database / OCR / model requests. Run from repo root."""
import csv
import json
from pathlib import Path
from tests.support.patient_record_real_fixture import resolve_real_fixture
from time import perf_counter

import cv2
from app.services.patient_record_coverage import coverage_signal

ROOT = Path(__file__).resolve().parents[4]
FIXTURE = resolve_real_fixture('patient_record_facts/eval_pages', required='s1/content_units.csv')
PAGES = [('s1', n, False) for n in range(1,50)] + [
    ('s3', n, None if n == 38 else n in (55,62)) for n in [*range(25,39),*range(40,47),55,62]]


def inputs(sample, number):
    transcript = json.loads((FIXTURE/sample/f'p{number:03}_transcript.json').read_text())
    # Use the persisted content-unit coordinates/selected source, not evaluation labels.
    with (FIXTURE/sample/'content_units.csv').open() as handle:
        units = [row for row in csv.DictReader(handle) if int(row['page_no']) == number]
    transcript['blocks'] = [json.loads(u['content_json']) for u in units
                            if json.loads(u['source_json'])['collection'] == 'blocks']
    transcript['tables'] = [json.loads(u['content_json']) for u in units
                            if json.loads(u['source_json'])['collection'] == 'tables']
    image = cv2.imread(str(Path.home()/f'.yxdp2/prp-gold/pages/{sample}/p{number:03}.png'))
    if image is None:
        raise FileNotFoundError(f'Missing real page: {sample}/{number}')
    return image, transcript


def main():
    results = []
    for sample, n, expected in PAGES:
        image, transcript = inputs(sample,n)
        times=[]
        for _ in range(3):
            start=perf_counter(); signal=coverage_signal(image,transcript); times.append((perf_counter()-start)*1000)
        results.append({'sample':sample,'page':n,'expected':expected,'triggered':signal['triggered'],
                        'detector_ms':round(sorted(times)[1],2),**signal['value']})
    report={'pages':results,'false_positives':sum(p['triggered'] and p['expected'] is False for p in results),
            'false_negatives':sum(not p['triggered'] and p['expected'] is True for p in results),
            'p38_limitation':'Known transcript omission inside existing rectangles; geometric heuristic does not detect it.',
            'known_incomplete_recall':f"{sum(p['triggered'] for p in results if p['sample']=='s3' and p['page'] in (38,55,62))}/3"}
    Path(__file__).with_name('calibration.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k!='pages'},ensure_ascii=False))
    print([(p['sample'],p['page'],p['triggered'],p['detector_ms']) for p in results])

if __name__=='__main__':main()
