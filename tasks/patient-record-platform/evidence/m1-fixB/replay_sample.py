"""Replay the real electronic sample with external model/OCR calls prohibited."""
from tests.support import test_env  # noqa: F401
import hashlib
import json
from pathlib import Path
from unittest.mock import patch
from app.services import patient_record_identity as service

ROOT = Path(__file__).resolve().parents[4]
SAMPLE = ROOT / 'docs/病历导出/山东省_济南市儿童医院_1217263_20260301.pdf'
with patch('app.parsing.pdf_router.parse_pdf_routed', side_effect=AssertionError('unexpected OCR')), patch.object(
        service, 'model_candidates', side_effect=ValueError('MODEL_NOT_AUTHORIZED')):
    result = service.collect_candidates(SAMPLE, 'sample1-offline-regression', {})
output = {
    'sha256': hashlib.sha256(SAMPLE.read_bytes()).hexdigest(),
    'status': result['status'], 'warnings': result['warnings'],
    'pages': [{'page_no': p['page_no'], 'source': p['source'], 'geometry': p['geometry'],
               'raw_text_preserved': bool(p.get('raw_text'))} for p in result['pages']],
    'candidates': [{k: c[k] for k in ('field', 'value', 'snippet', 'page_no', 'method', 'source')}
                   | {'locations': [{k: b[k] for k in ('bbox', 'visual_bbox', 'coordinate_space')}
                                    for b in c['locations']],
                      'literal_grounding': c['value'] in c['snippet'] and c['snippet'] in result['pages'][c['page_no'] - 1]['text']}
                   for c in result['candidates'] if c['field'] not in {'name', 'source'}],
}
Path(__file__).with_name('sample1-result.json').write_text(json.dumps(output, ensure_ascii=False, indent=2) + '\n')
print(json.dumps(output, ensure_ascii=False, indent=2))
