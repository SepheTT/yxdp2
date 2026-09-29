"""Run from repository root with the same isolated test environment as unittest."""
import hashlib
import json
from collections import Counter
from pathlib import Path
from tests.support.patient_record_real_fixture import resolve_real_fixture
from tests.unit.test_patient_record_facts_fix6 import tables, run
from app.services import patient_record_facts as f

out = {'ruleset': f.RULESET, 'model_calls': 0, 'scope': 'selected table units only', 'pages': {}}
root = resolve_real_fixture('patient_record_facts/eval_pages', required='s1/content_units.csv')
for sample, page in [('s1', 35), ('s3', 55)]:
    snap = tables(sample, page)
    works, results, facts = run(snap)
    assert all(r['status'] == 'complete' for r in results)
    for work, result in zip(works, results):
        atoms = {a['atom_id']: a for a in work['atoms']}
        for fact in result['facts']:
            assert f.revalidate_stored_fact(fact, atoms) == fact
    out['pages'][sample] = {
        'page': page,
        'input_sha256': {name: hashlib.sha256((root/sample/name).read_bytes()).hexdigest()
                         for name in ('content_units.csv', f'p{page:03d}_transcript.json')},
        'table_units': [u['unit_id'] for u in snap['units']],
        'row_count': sum(len(f.rows_for(u)) for u in snap['units']),
        'cell_count': sum(len(row) for u in snap['units'] for row in f.rows_for(u)),
        'coverage': f.coverage(works, results),
        'fact_count': len(facts),
        'by_name': dict(Counter(x['fields']['name'] for x in facts)),
        'quality': dict(Counter(x['quality'] for x in facts)),
        'publication_revalidation': 'passed',
        'facts': [{k: x[k] for k in ('fact_id', 'fields', 'quality', 'source')} for x in facts],
    }
Path('tasks/patient-record-platform/evidence/m4-fix6/replay.json').write_text(
    json.dumps(out, ensure_ascii=False, indent=2) + '\n')
print(json.dumps({s: {k: v[k] for k in ('fact_count', 'by_name', 'cell_count', 'coverage')} for s, v in out['pages'].items()}, ensure_ascii=False))
