"""Replay the real prepare path, stopping at the first receipt write boundary.
Adapted from the approved evidence probes; no executor/checkpoint writes/model.
"""
from readonly_probe import *
import app
from app.services import patient_record_sourceqa_reading as reading
from app.services import patient_record_sourceqa_facts as facts
from app.services import patient_record_medication_tool as med
from app.services import patient_record_qa_evidence as evidence
from app.services.material_blocks.assembly import Preparation
from app.services.document_source_reading_service import ReadingBudget

assert Path(app.__file__).resolve() == ROOT / 'backend/app/__init__.py'
class BeforeReceipt(Exception): pass

def replay(run_id, label, binding_id, *, lookup=False):
    row, ctx, state = load_run(run_id)
    assert row['binding_id'] == binding_id
    frozen = state['source_qa_context']
    from app.services.source_qa_contract import validate_frozen, parse_answer
    validate_frozen(frozen)
    requested = None
    if lookup:
        execution = state['source_qa_execution']
        payload = json.loads(execution['attempts'][0]['messages'][1]['content'])
        ids = {r['entry_id'] for r in payload['record_materials']['medication_index']}
        answer = parse_answer(execution['attempts'][0]['raw'], {}, transport_complete=True,
                              record_lookup_entry_ids=ids)
        requested = facts.lookup_entry_ids(answer['query'])
        assert len(requested) == 23 and len(answer['query']) == 583
    SQL.clear()
    stats = dict(pages=[], projection_loads=0, checkpoints=0, selected=0)
    original_prepare = facts.Preparation
    original_load = med.load_list
    original_page = med.SourceQAMedications.page
    original_select = med.SourceQAMedications.select
    original_register = evidence.register
    prepared = []
    def preparation(*a, **kw):
        p = original_prepare(*a, **kw); prepared.append(p); return p
    def load(*a, **kw):
        stats['projection_loads'] += 1
        return original_load(*a, **kw)
    def page(self, args, **kw):
        result = original_page(self, args, **kw)
        stats['pages'].append(dict(kind='navigation' if kw.get('navigation_only') else 'selected_details',
            page=result.get('page'), page_count=result.get('page_count'), chars=len(json.dumps(result, ensure_ascii=False)),
            items=len(result.get('items', []))))
        return result
    def select(self, ids):
        stats['enumerated'] = len(self.navigation)
        stats['selected'] = len(ids)
        return original_select(self, ids)
    def check():
        stats['checkpoints'] += 1
        with ro_conn() as c:
            reading.live(c, frozen)  # Original read-only ACL/binding/snapshot checks.
    def stop(*a, **kw):
        raise BeforeReceipt()
    facts.Preparation, med.load_list = preparation, load
    med.SourceQAMedications.page, med.SourceQAMedications.select = page, select
    evidence.register = stop
    started = time.perf_counter(); status = None; audit = None
    try:
        with ro_conn() as conn:
            _, version, run = reading.live(conn, frozen)
            try:
                _, audit = facts.prepare(conn, frozen, version, run, ReadingBudget(), check,
                    **({'entry_ids': requested} if requested is not None else {}))
                status = 'prepare_returned_no_receipt_needed'
            except BeforeReceipt:
                status = 'stopped_before_first_receipt_register'
        elapsed = time.perf_counter() - started
    finally:
        facts.Preparation, med.load_list = original_prepare, original_load
        med.SourceQAMedications.page, med.SourceQAMedications.select = original_page, original_select
        evidence.register = original_register
    budget = prepared[0].budget
    result = dict(label=label, binding_id=binding_id, app_file=app.__file__, elapsed_seconds=elapsed,
        prefetch_seconds=budget.clock()-budget.prefetch_started, status=status,
        scope='Actual prepare to receipt boundary; checkpoint read-only live only; no state/receipt writes, model or external retrieval. Not full-answer acceptance.',
        **stats, returned_pages=len(stats['pages']), returned_chars=sum(p['chars'] for p in stats['pages']),
        prefetch_responses=budget.responses, prepared_chars=budget.prepared_chars,
        requested_ids_count=len(requested) if requested is not None else None,
        limits={k:budget.limits[k] for k in ('max_prefetch_seconds','max_prefetch_responses','max_prepared_chars')},
        sql_count=len(SQL), sql_seconds=sum(q['seconds'] for q in SQL),
        audit_counts={k:audit[k] for k in ('facts','computed','medication_coverage') if audit and k in audit})
    write('after-' + label + '.json', result)
    print(json.dumps({k:v for k,v in result.items() if k not in ('pages',)}, ensure_ascii=False), flush=True)

if __name__ == '__main__':
    try:
        replay(RUNS[0], 'MC02321', '97020dfb-6d45-40e4-990d-0d170efa4122')
        replay(RUNS[2], 'MC00941', 'b84cbcf0-ad0a-44c3-b225-90d35e9a9aa4')
        replay(RUNS[2], 'MC00941-lookup', 'b84cbcf0-ad0a-44c3-b225-90d35e9a9aa4', lookup=True)
    except Exception as exc:
        import traceback
        print('PROBE_FAILED:' + type(exc).__name__)
        for frame in traceback.extract_tb(exc.__traceback__):
            print(f'{Path(frame.filename).name}:{frame.lineno}:{frame.name}')
        raise SystemExit(1)
