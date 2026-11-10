"""Read-only replay of sealed responses; emits counts/hashes, never source text.

Run from this worktree with its backend on PYTHONPATH and the project venv.
No API, model or write SQL is used. The database enforces read-only transactions.
"""
from collections import Counter
from copy import deepcopy
import hashlib
import json
import logging
import os
from pathlib import Path
import socket
from types import SimpleNamespace

from dotenv import load_dotenv
import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path('/Users/ryan/.yxdp2/ppi-small-model-exp/realrun3')
MAIN = Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
for path in (MAIN/'.env', MAIN/'backend/.env'):
    load_dotenv(path, override=False)
logging.disable(logging.CRITICAL)

# Even accidental transport use cannot reach an API/model endpoint.
original_connect = socket.socket.connect
def db_only(sock, address):
    if sock.family != socket.AF_UNIX and (not isinstance(address, tuple)
            or address[0] not in ('127.0.0.1', '::1') or address[1] != 5432):
        raise RuntimeError('replay_network_forbidden')
    return original_connect(sock, address)
socket.socket.connect = db_only

from app.core.config import get_settings
from app.services import packet_v2_codec as codec, packet_layered_evidence as evidence
from app.services import per_check_packet_service as packets
from app.services.check_items_contract import digest, validate_saved
from app.services.packet_v2_contract import OUTPUT_PARSE_POLICY
from app.services.packet_v2_input import validate_manifest

def loads(value):
    return json.loads(value) if isinstance(value, str) else value

def sha(value):
    data = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',',':'))
    return hashlib.sha256(data.encode()).hexdigest()

def main():
    batch = loads((SOURCE/'batch-results.json').read_text())
    case = next(c for c in batch['cases'] if c['case'] == 'MC03844')
    dsn = get_settings().pg_dsn
    parts = conninfo_to_dict(dsn)
    assert parts.get('host') in ('127.0.0.1','localhost') and parts.get('dbname') == 'pharmacy_review'
    output = dict(case=case['case'], run_id=case['run_id'], source_batch=batch['run_id'],
        model_calls=0, model_tokens=0, business_writes=0, pages=[])
    with psycopg.connect(dsn, row_factory=dict_row,
            options='-c default_transaction_read_only=on -c statement_timeout=30000 -c application_name=tolerant_parse_readonly_replay') as conn:
        assert conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'] == 'on'
        parent = conn.execute('SELECT agent_trace_json,output_object_json,skill_version_id FROM general_runs WHERE run_id=%s',
            (case['run_id'],)).fetchone()
        saved = loads(parent['output_object_json'])
        saved_bytes_hash = sha(parent['output_object_json'])
        snapshot = saved['coverage_snapshot']
        assert 'output_parse_policy' not in snapshot['packet_v2']
        before = sha(saved)
        validate_saved(saved)
        binding = conn.execute('SELECT context_json FROM encounter_run_bindings WHERE run_id=%s',(case['run_id'],)).fetchone()
        version = conn.execute('SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s',
            (parent['skill_version_id'],)).fetchone()
        host = SimpleNamespace(run_id=case['run_id'],item_snapshot=snapshot,
            item_contract=loads(version['output_schema_json'])['result_contract'],
            item_input=SimpleNamespace(context=loads(binding['context_json'])))
        pages = conn.execute("""SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s
            AND profile='per_check_packet/v2' AND item_index=ANY(%s) ORDER BY item_index""",(case['run_id'],[0,8])).fetchall()
        assert len(pages) == 2
        for page in pages:
            resource = loads(page['frozen_input_json'])
            history = loads(page['attempts_json'])[-1]['packet_responses']
            assert len(history) == 1
            checkpoint = history[0]['checkpoint']
            data = checkpoint['submission']['output_object']
            response, request = data['response'], data['request']
            assert response.get('finish_reason') == 'stop'
            assert validate_manifest(request['manifest']) == request['messages']
            old_rows,old_findings = packets._adopt_v2(conn,host,snapshot,page)
            sealed = loads(page['result_json']).get('submission',{}).get('output_object',{})
            original_rows = sealed.get('items',[])
            rebuilt_rows = [old_rows[i['object_id'],i['check_id']] for i in original_rows]
            assert json.dumps(rebuilt_rows,ensure_ascii=False) == json.dumps(original_rows,ensure_ascii=False)
            rebuilt_findings = [old_findings[i['object_id'],i['check_id']] for i in original_rows]
            assert json.dumps(rebuilt_findings,ensure_ascii=False) == json.dumps(sealed.get('findings',[]),ensure_ascii=False)
            assert len(old_rows) == len(original_rows)
            strict = codec.parse(response,resource['target_pairs'])
            updated_snapshot = deepcopy(snapshot)
            updated_snapshot['packet_v2']['output_parse_policy'] = OUTPUT_PARSE_POLICY
            updated_snapshot['snapshot_hash'] = digest({k:v for k,v in updated_snapshot.items() if k != 'snapshot_hash'})
            acc = packets._v2_accumulator(conn,host,updated_snapshot,resource,None,
                delivery=checkpoint['delivery'],requests={request['request_id']:request})
            acc.item_input.packet_request = request
            # All source ACL/delivery/identity checks remain real. Only the
            # parent lifecycle recheck is already exercised above for old data.
            acc.item_revalidate = lambda: None
            parsed = codec.parse(response,resource['target_pairs'],policy=OUTPUT_PARSE_POLICY)
            assert parsed['error'] is None
            for raw in parsed['rows']:
                receipt = acc._append_items(codec.submission(raw,start_row=len(acc.item_rows)))
                assert receipt['ok']
            evidence.revalidate(acc)
            targets = set(map(tuple,resource['target_pairs']))
            items = list(acc.item_rows.values())
            recovered = [i for i in items if i['adoption_status']=='adopted' and
                old_rows.get((i['object_id'],i['check_id']),{}).get('adoption_status') != 'adopted']
            result = dict(index=page['item_index'], target_count=len(targets),
                response_sha256=sha(response['content']),request_messages_sha256=sha(request['messages']),
                historical_parse_error=strict['error'], historical_adopted=sum(i['adoption_status']=='adopted' for i in old_rows.values()),
                historical_replay_bytes_unchanged=True, historical_items_sha256=sha(original_rows),
                parsed_items=len(parsed['rows']), adopted=sum(i['adoption_status']=='adopted' for i in items),
                recovered_items=len(recovered),
                recovered_automatic_items=sum(i['conclusion_code'] in ('issue','no_concern') for i in recovered),
                recovered_labels=dict(Counter(i['conclusion_code'] for i in recovered)),
                not_adopted=sum(i['adoption_status']!='adopted' for i in items),
                labels=dict(Counter(i['conclusion_code'] for i in items)),
                warning_codes=dict(Counter(w['code'] for i in items for w in i['evidence_warnings'])),
                hard_failures=dict(Counter(e for i in items for e in i['hard_failures'])),
                format_errors=dict(Counter(e for i in items for e in i['format_errors'])),
                repair_targets=len(evidence.repair_targets(acc,parsed,request)),
                items=[dict(object_id=i['object_id'],check_id=i['check_id'],adoption_status=i['adoption_status'],
                    conclusion_code=i['conclusion_code'],format_errors=i['format_errors'],
                    parse_diagnostics=i.get('parse_diagnostics',[]),
                    warning_codes=[w['code'] for w in i['evidence_warnings']]) for i in items])
            print(json.dumps({k:result[k] for k in ('index','target_count','adopted','not_adopted','hard_failures','format_errors','warning_codes','repair_targets')},ensure_ascii=False))
            output['pages'].append(result)
        assert sha(saved) == before
        reread = conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',(case['run_id'],)).fetchone()
        assert sha(reread['output_object_json']) == saved_bytes_hash
        output.update(historical_saved_report_sha256=before,historical_saved_report_unchanged=True,
            historical_saved_report_bytes_sha256=saved_bytes_hash,
            historical_saved_report_valid=True,transaction_read_only=True)
        conn.rollback()
    output['recovered_items'] = sum(p['recovered_items'] for p in output['pages'])
    output['recovered_automatic_items'] = sum(p['recovered_automatic_items'] for p in output['pages'])
    first, last = output['pages']
    assert (first['target_count'],first['historical_adopted'],first['adopted'],first['repair_targets']) == (8,0,6,2)
    assert first['format_errors'] == {'packet_duplicate_json_key_conflict':2}
    assert (last['target_count'],last['historical_adopted'],last['adopted'],last['repair_targets']) == (8,6,8,0)
    assert not first['hard_failures'] and not last['hard_failures']
    assert output['recovered_items'] == 8 and output['recovered_automatic_items'] == 5
    path = ROOT/'tasks/tolerant-parse/replay-results.json'
    path.write_text(json.dumps(output,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:output[k] for k in ('case','recovered_items','recovered_automatic_items','model_calls','business_writes')},ensure_ascii=False))

if __name__ == '__main__':
    main()
