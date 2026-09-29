"""Offline M2 artifact replay; emits counts and ranges, not patient text."""
from tests.support import test_env  # noqa: F401

import json
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from app.services import patient_record_pages as pages
from app.services import patient_record_processing as processing
from app.services import patient_record_structure as structure
from tests.unit.test_patient_record_structure_fix1 import strong_signal_double

ROOT = Path(__file__).resolve().parents[4]
OUT = Path(__file__).resolve().parent


def source(number):
    data = json.loads((ROOT / f'tasks/patient-record-platform/evidence/m2a-real/s{number}.json').read_text())
    result = []
    for item in data['pages']:
        page = pages.PageResult(**{
            **item,
            'geometry': pages.Geometry(**item['geometry']),
            'blocks': [pages.Block(**value) for value in item['blocks']],
            'tables': [pages.Table(**value) for value in item['tables']],
            'image_regions': [pages.Region(**value) for value in item['image_regions']],
            'unrecognized_regions': [pages.Region(**value) for value in item['unrecognized_regions']],
            'quality_signals': [pages.QualitySignal(**value) for value in item['quality_signals']],
        })
        result.append((asdict(page), processing.content_units(page)))
    return result


summary = []
with patch('httpx.Client.post', side_effect=AssertionError('remote forbidden')):
    for number in (1, 2, 3):
        raw = source(number)
        units, roles = structure.reading_input(raw)
        state = structure.initial_state(units, roles)
        while not state.get('complete'):
            state = structure.advance(state, units, 'offline', {}, strong_signal_double)
        nodes = state['nodes']
        summary.append({
            'sample': number,
            'ruleset': state['ruleset'],
            'pages': len(raw),
            'boundary_calls': len(state['jobs']),
            'type_calls': len(state['audits']) - len(state['jobs']),
            'total_calls': len(state['audits']),
            'candidates': sum(len(job['targets']) for job in state['jobs']),
            'coverage': state['coverage'],
            'blank_pages': sorted({role['page_no'] for role in roles.values()
                                   if role['role'] == 'blank_page'}),
            'pages_19_to_25': [
                {'start_page': node['start_page'], 'end_page': node['end_page'],
                 'document_type': node['document_type']}
                for node in nodes if number == 3 and node['start_page'] <= 25
                and node['end_page'] >= 19],
        })
(OUT / 'replay-summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')
print(json.dumps(summary, ensure_ascii=False, indent=2))
