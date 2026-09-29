"""Read-only check of the 60 named transcription errors against frozen fixtures."""
import json
import re
from collections import Counter
from pathlib import Path
from tests.support.patient_record_real_fixture import resolve_real_fixture

ROOT = Path(__file__).resolve().parents[4]
REVIEW = ROOT / 'tasks/patient-record-platform/evidence/phase1-closeout/review/critical-errors.json'
FIXTURES = resolve_real_fixture('patient_record_facts/eval_pages', required='s1/content_units.csv')
OUTPUT = Path(__file__).with_name('critical-error-audit.json')


def audit():
    result = []
    for ordinal, error in enumerate(json.loads(REVIEW.read_text()), 1):
        sample, page = error['sample'], error['page']
        transcript = json.loads((FIXTURES / sample / f'p{page:03d}_transcript.json').read_text())
        collection, position = error['location'].split(':')
        indices = [int(value) for value in re.findall(r'\d+', position)]
        if len(indices) == 2 and '–' in position:
            indices = list(range(indices[0], indices[1] + 1))
        layout = next((signal.get('value') or {} for signal in transcript['quality_signals']
                       if signal['code'] == 'native_layout'), {})
        coverage = layout.get('image_coverage')
        units = [transcript[collection][index] for index in indices]
        methods = [unit['source'] for unit in units]
        overlay = (transcript['recognition_method'] == 'text_layer+ocr' and
                   isinstance(coverage, (int, float)) and coverage >= .95)
        hinted = all(method == 'ocr' or method == 'text_layer' and overlay for method in methods)
        handwriting = any(signal['code'] == 'suspected_handwriting' and signal['triggered']
                          for signal in transcript['quality_signals'])
        result.append({'ordinal': ordinal, 'sample': sample, 'page': page,
                       'location': error['location'], 'unit_methods': methods,
                       'page_recognition_method': transcript['recognition_method'],
                       'page_image_coverage': coverage, 'scan_origin': hinted,
                       'page_handwriting_signal': handwriting,
                       'origin_basis': 'ocr_unit' if all(method == 'ocr' for method in methods)
                           else 'image_dominated_pdf_text_layer' if hinted else 'not_covered'})
    return {'total': len(result), 'hinted': sum(item['scan_origin'] for item in result),
            'page_handwriting_signal': sum(item['page_handwriting_signal'] for item in result),
            'by_basis': dict(Counter(item['origin_basis'] for item in result)),
            'items': result}


if __name__ == '__main__':
    OUTPUT.write_text(json.dumps(audit(), ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({key: value for key, value in audit().items() if key != 'items'}, ensure_ascii=False))
