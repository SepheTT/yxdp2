"""Synthetic S3 input only; no model or external patient fixture."""
from app.services.patient_record_terminology import freeze
from app.services.terminology_vocabulary import load_seed


def context():
    return freeze(load_seed(), {'scope_id': 'public', 'selection_reason': 'synthetic-public'})


def orders(rows=None, pinned=True):
    from tests.unit.test_patient_record_facts import snapshot, unit
    rows = rows or [['09:00', '甲药 20mg 每日两次 ivgtt']]
    grid = [['年月日时分', '医嘱内容']] + rows
    u = unit('\n'.join(' '.join(r) for r in grid))
    u.update(unit_type='table', table_ref={'raw_structure': {'rows': grid}})
    s = snapshot([u]); s['documents'][0]['document_type'] = '医嘱单（临时）'
    if pinned:
        s['terminology_context'] = context()
    return s


def forbidden(*args):
    raise AssertionError('S3 deterministic fixture must not call a model')


def replay(s):
    from app.services import patient_record_facts as f
    work = f.build_work(s)
    results = [f.advance(w, {}, 'v', {}, forbidden) for w in work]
    return work, results, [x for r in results for x in r['facts']]
