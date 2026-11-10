"""Independent arithmetic/provenance checks, with no DB, network or models."""
import hashlib
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
data = json.loads((HERE/'R0-continued-counts.json').read_text())
locks = json.loads((HERE/'R0-input-lock.json').read_text())
old = json.loads((HERE/'R0-saved-counts.json').read_text())
assert data['W'] == 64000 and data['outputs'] == [16384,32768]
assert data['model_calls'] == 0 and data['default_transaction_read_only'] == 'on'
expected = {(s['kind'],s['mc']) for s in locks['proposed_slots']}
assert {(u['kind'],u['mc']) for u in data['units']} == expected and len(data['units']) == 9
fields = ('baseline','R1_lower','R1_upper','R1_R2_lower','R1_R2_upper',
          'R2_only_lower','R2_only_upper','R1_selective_R2_background_upper',
          'R1_whole_sections_R2_background_lower','zero_reference_zero_background')
blocks = ('reference','author_rules','background','narrative','target_and_contract')


def verify_count(value):
    assert sum(value[k] for k in blocks) == value['L']
    assert value['U'] == math.ceil(1.02*value['L'])+2048
    for o in data['outputs']:
        assert value[f'fits_O{o}'] == (value['U']+o <= data['W'])
        assert value[f'shortfall_O{o}'] == max(0,value['U']+o-data['W'])
        assert value[f'headroom_O{o}'] == data['W']-o-value['U']


for unit in data['units']:
    assert unit['source_sha256'] == locks['records'][unit['mc']]['file_sha256']
    assert unit['record_version_id'] == locks['records'][unit['mc']]['version_id']
    assert not unit['preparation_gaps']
    assert unit['page_count'] == len(unit['pages'])
    assert unit['coverage_pairs_counted'] == unit['objects']*unit['checks']
    assert sum(p['pairs'] for p in unit['pages']) == unit['coverage_pairs_counted']
    for page in unit['pages']:
        assert 0 < page['pairs'] <= 11 and page['pairs'] % unit['checks'] == 0
        for field in fields:
            verify_count(page[field])
            assert page[field]['targets'] == page['baseline']['targets']
            assert page[field]['author_rules'] == page['baseline']['author_rules']
            assert page[field]['narrative'] == page['baseline']['narrative']
        assert page['R1_R2_lower']['U'] <= page['R1_selective_R2_background_upper']['U']
        assert page['R2_only_lower']['U'] <= page['R2_only_upper']['U'] <= page['baseline']['U']
        assert page['R1_lower']['U'] <= page['R1_upper']['U']
    for field in fields:
        best = max(unit['pages'], key=lambda p:p[field]['L'])
        assert unit['maximum'][field] == dict(page=best['page'],**best[field])
    verify_count(unit['single_object_zero_reference_zero_background_floor'])
    assert unit['single_object_zero_reference_zero_background_floor']['targets'] == 1
    if unit['kind'] != 'PPI':
        assert unit['maximum']['R1_lower']['U'] == unit['maximum']['baseline']['U']
    else:
        assert unit['maximum']['R1_lower']['reference'] == data['reference_estimate']['lower_material_tokens']
        assert unit['maximum']['R1_upper']['reference'] == data['reference_estimate']['upper_material_tokens']

previous = {(u['run_id'],p['index']):(p['L'],p['U']) for u in old['units']
            if u.get('run_id') for p in u['pages']}
assert len(data['saved_controls']) == len(previous) == 7
for control in data['saved_controls']:
    assert control['replay_equal'] is True
    assert (control['L'],control['U']) == previous[control['run_id'],control['page']]
assert data['verification']['total_pages'] == sum(u['page_count'] for u in data['units']) == 170
assert data['verification']['total_pairs'] == sum(u['coverage_pairs_counted'] for u in data['units']) == 1636
assert data['verification']['measurement_script_sha256'] == hashlib.sha256(
    (HERE/'measure_r0_continued.py').read_bytes()).hexdigest()
print('PASS: 9 units / 170 pages / 1636 pairs; 7 exact saved controls; block sums, U, W=64000 boundaries, maxima and provenance.')
