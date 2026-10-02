"""Offline catalog replay: SELECT-only main DB, in-memory receipts, no models.

Writes only aggregate sizes/IDs, never patient text. QA uses already persisted
answers where available; an absent answer is reported, never regenerated.
Run: PYTHONPATH=backend backend/.venv/bin/python <this file>
"""
import json
import os
import uuid
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack
import psycopg
from psycopg.rows import dict_row

# Suppress .env loading; this replay imports no test bootstrap or model client.
os.environ['YXDP2_TEST_MODE'] = '1'
from app.services import patient_record_tools as old, patient_record_reading as reading
from app.services import patient_record_run_context as contexts, patient_record_qa_evidence as evidence
from app.services import patient_record_medication_tool as med
from app.services.patient_record_medication_service import medication_list_for_scope
from app.services.patient_record_medication_contract import MedicationScope
from app.services.patient_record_medication_projection import catalog_from_text
from app.services.patient_record_output_budget import size, BUDGETS
from app.services.patient_record_qa_contract import ToolInput, DIMENSIONS
from app.services.tool_runtime import patient_record_tool_catalog as catalog

SAMPLES = {1: '6ea3cfa0-8ce0-48b3-a92b-de17d1631d59',
           4: '3ee31eea-2c07-4795-ab39-1b12b2ecb8c2', 5: 'f5214368-dce2-46af-8822-84da1a5ef67a'}
OUT = Path(__file__).parent / 'replay-sizes.json'


def replay(conn, number, vid):
    version = conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s', (vid,)).fetchone()
    generation = conn.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',
                              (version['current_fact_generation_id'],)).fetchone()
    frozen = json.loads(generation['snapshot_json'])
    pages = old.processing.page_rows(conn, version['parse_run_id'])
    page_by_no = {p['page_no']: p for p in pages}
    run = {'parse_run_id': version['parse_run_id']}
    ctx = {**{k: version[k] for k in ('encounter_id', 'version_id', 'document_id', 'file_sha256', 'parse_run_id')},
           'general_run_id': str(uuid.uuid4()), 'qa_run_id': str(uuid.uuid4()), 'user_id': str(uuid.uuid4()),
           'generation_id': generation['generation_id'], 'structure_id': generation['structure_id'],
           'directory': {'items': frozen['documents']}}
    structure = conn.execute('SELECT result_json FROM patient_record_structures WHERE structure_id=%s',
                             (generation['structure_id'],)).fetchone()
    if structure:
        ctx['directory'] = json.loads(structure['result_json'])
    if number == 1:
        binding = conn.execute('SELECT context_json FROM encounter_run_bindings WHERE run_id=%s',
            ('78d2c404-24fa-4c2d-991d-99c2207d310f',)).fetchone()
        if binding:
            bound = json.loads(binding['context_json'])
            assert bound['generation_id'] == ctx['generation_id']
            ctx['directory'] = bound['directory']
    scope = MedicationScope(**{k: ctx[k] for k in ('encounter_id', 'version_id', 'parse_run_id',
        'generation_id', 'structure_id', 'file_sha256')}, expected_page_count=len(pages))
    resources = Path(med.__file__).resolve().parents[1] / 'retrieval/linearrag/resources'
    drugs = catalog_from_text((resources / 'drug_names.txt').read_text(), (resources / 'drug_aliases.txt').read_text())
    medications = medication_list_for_scope(conn, scope, drugs)
    receipts = {}

    def write(_conn, sql, params):
        if 'INSERT' in sql:
            receipts[params[0]] = json.loads(params[2])
        else:
            for ref in params[1]:
                receipts[ref]['returned'] = True

    def fetch(_conn, sql, params):
        r = receipts.get(params[0])
        return {'payload_json': json.dumps(r)} if r and r['qa_run_id'] == params[1] else None

    def page_content(_conn, _version, _run, page_no, view='reading'):
        units = sorted([u for u in frozen['units'] if u['page_no'] == page_no],
                       key=lambda u: (u['order_index'], u['unit_id']))
        # Canonical selected-source projection, from immutable DB transcription.
        transcript = {'selected_source': frozen['selected_sources'][str(page_no)], 'quality_signals': []}
        return {'page': page_by_no[page_no], **reading.page_reading_view(transcript, units, view=view)}

    def tool(name, args):
        result = catalog.execute_general_tool(conn, ctx['general_run_id'], name, args)
        assert size({'ok': True, **result}) <= BUDGETS[name]
        return result

    def drain(name, args):
        sizes = []; params = dict(args); n = 0
        while True:
            result = tool(name, params); sizes.append(size({'ok': True, **result})); n += len(result['items'])
            if not result['has_more']:
                break
            params = {'continuation': result['continuation']} if name == 'patient_record_read_original' else {
                **args, 'cursor': result['next_cursor']}
        return {'characters': sizes, 'sum': sum(sizes), 'responses': len(sizes), 'stream_items': n}

    result = {'version_id': vid, 'generation_id': ctx['generation_id'], 'parse_run_id': ctx['parse_run_id'],
              'page_count': len(pages), 'budgets': BUDGETS, 'after': {}, 'before_default': {}}
    with ExitStack() as stack:
        stack.enter_context(patch.object(contexts, 'new_qa_context', return_value=(ctx, version, run)))
        stack.enter_context(patch.object(contexts, 'receipt_context', return_value=(ctx, version, run)))
        stack.enter_context(patch.object(contexts, 'revalidate', return_value=(ctx, version, run)))
        stack.enter_context(patch.object(contexts, 'context_view', return_value={'version_id': vid}))
        stack.enter_context(patch.object(evidence, 'execute', side_effect=write))
        stack.enter_context(patch.object(evidence, 'fetch_one', side_effect=fetch))
        stack.enter_context(patch.object(old.access, 'page_content', side_effect=page_content))
        stack.enter_context(patch.object(med, 'load_list', return_value=medications))
        for name, args in [('patient_record_overview', {}), ('patient_record_medication_list', {})]:
            result['after'][name] = drain(name, args)
        result['before_default']['patient_record_overview'] = size(old.execute_context_tool(conn, ctx, version, run,
            ToolInput(tool='patient_record_overview', binding_revision=1), str(uuid.uuid4())))
        result['before_default']['patient_record_medication_list'] = size(med.slim_list(medications, med.MedicationInput()))
        for dimension in DIMENSIONS:
            key = 'category:' + dimension
            result['after'][key] = drain('patient_record_list_records', {'category': dimension})
            old_result = old.execute_context_tool(conn, ctx, version, run,
                ToolInput(tool='patient_record_list_records', binding_revision=1, category=dimension, page_size=200), str(uuid.uuid4()))
            result['before_default'][key] = size(old_result)
        result['after']['patient_record_search'] = drain('patient_record_search', {'keywords': ['诊断', '检验', '医嘱']})
        result['before_default']['patient_record_search'] = size(old.execute_context_tool(conn, ctx, version, run,
            ToolInput(tool='patient_record_search', binding_revision=1, keywords=['诊断', '检验', '医嘱']), str(uuid.uuid4())))
        target_pages = [10, 11, 28, 29, 30] if number == 1 else [59, 60, 61] if number == 4 else [15, 26, 27]
        for page_no in target_pages:
            result['after'][f'original:page:{page_no}'] = drain('patient_record_read_original', {'page_no': page_no})
            result['before_default'][f'original:page:{page_no}'] = size(old.execute_context_tool(conn, ctx, version, run,
                ToolInput(tool='patient_record_read_original', binding_revision=1, page_no=page_no), str(uuid.uuid4())))
        # Genuine saved QA outputs only. No new question or model invocation.
        qa = conn.execute("SELECT state_json FROM patient_record_qa_runs WHERE context_json::jsonb->>'version_id'=%s "
                          "AND state_json::jsonb ? 'result' ORDER BY created_at DESC LIMIT 1", (vid,)).fetchone()
        if qa:
            saved = json.loads(qa['state_json'])['result']; sizes = []; args = catalog.QAInput(question='离线回放')
            while True:
                part = catalog.page_qa(saved, args); sizes.append(size({'ok': True, **part}))
                assert sizes[-1] <= BUDGETS['patient_record_qa']
                if not part['has_more']: break
                args = catalog.QAInput(continuation=part['continuation'], cursor=part['next_cursor'])
            result['after']['patient_record_qa'] = {'characters': sizes, 'sum': sum(sizes), 'responses': len(sizes),
                                                   'mode': 'persisted_answer_projection_only'}
            result['before_default']['patient_record_qa'] = size(saved)
        else:
            result['after']['patient_record_qa'] = {'mode': 'unavailable_no_persisted_answer_no_model_called'}
        if number == 1:
            original_rows = conn.execute('''SELECT s.payload_json FROM patient_record_returned_sources s
                JOIN patient_record_qa_runs q ON q.qa_run_id=s.qa_run_id WHERE q.general_run_id=%s
                ORDER BY q.created_at,s.source_ref''', ('78d2c404-24fa-4c2d-991d-99c2207d310f',)).fetchall()
            unique = {}
            for row in original_rows:
                source = json.loads(row['payload_json'])
                if source.get('citation_eligible') and source.get('returned'):
                    unique[(source['page_no'], source['unit_id'], source['representation'], source['start'], source['end'])] = source
            # Preserve exactly the historical units/representations (no guessed tool names).
            historical_sizes = []
            for page_no, uid, representation, lo, hi in unique:
                replayed = drain('patient_record_read_original', {'page_no': page_no, 'unit_id': uid,
                                                                  'representation': representation})
                historical_sizes.extend(replayed['characters'])
            navigation = sum(result['after'][k]['sum'] for k in ('patient_record_overview',
                'patient_record_medication_list', 'category:basic_info', 'category:diagnosis'))
            first_responses = sum(result['after'][k]['characters'][0] for k in ('patient_record_overview',
                'patient_record_medication_list', 'category:basic_info', 'category:diagnosis'))
            page_reads = sum(result['after'][f'original:page:{n}']['sum'] for n in target_pages)
            result['run_78d2c404_estimate'] = dict(before_third_call_approx=800000,
                first_four_responses=first_responses, all_navigation_pages=navigation,
                historical_unique_original_ranges=len(unique), replay_original_unit_responses=len(historical_sizes),
                original_unit_sum=sum(historical_sizes), historical_units_with_navigation=navigation + sum(historical_sizes),
                page_original_sum=page_reads, page_reads_with_navigation=navigation + page_reads,
                page_original_responses=sum(result['after'][f'original:page:{n}']['responses'] for n in target_pages),
                assumptions='首轮概况/用药为推定；全部导航翻页。整页方案读10/11/28/29/30页完整选定正文，范围较历史小块更广。工具历史总量，不含系统提示/模型输出，也不是每轮重复输入的token和。')
    return result


def main():
    with psycopg.connect(dbname='pharmacy_review', user='postgres',
                        options='-c default_transaction_read_only=on', row_factory=dict_row) as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        assert conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'] == 'on'
        results = {str(n): replay(conn, n, vid) for n, vid in SAMPLES.items()}
    OUT.write_text(json.dumps({'database_access': 'SELECT-only repeatable-read; receipts/context memory substitutes',
        'model_calls': 0, 'count_encoding': 'len(json.dumps({ok: true, **response}, ensure_ascii=False))',
        'samples': results}, ensure_ascii=False, indent=2))
    print(json.dumps({n: {'maximum': max(max(v.get('characters', [0])) for v in r['after'].values()),
                         'run_estimate': r.get('run_78d2c404_estimate')} for n, r in results.items()}, ensure_ascii=False))


if __name__ == '__main__':
    main()
