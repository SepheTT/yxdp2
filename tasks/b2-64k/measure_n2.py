"""Zero-model N2 capacity/replay proof. Persist only counts and hashes.

Business PostgreSQL is transaction-read-only; originals stay in memory. The
R1 column is arithmetic using the saved 15,290-token scenario, not an authored
reference selection or an actual sent request. No runtime/receipt is created.
"""
from copy import deepcopy
import json
import math
from pathlib import Path
import socket
from types import SimpleNamespace
from unittest.mock import patch

from readonly import configure, database
from measure_saved import counter, measure, SHA256
from measure_r0_continued import saved, prepare_original, deny_network

HERE = Path(__file__).resolve().parent
BUDGET = 47616
R1_ESTIMATE = 15290
REAL_RUN = '14e3fd9b-78ec-4ba5-8589-8abd5c759706'


def obj(value):
    return json.loads(value) if isinstance(value, str) else value


def verify(request):
    from app.services.packet_v2_background import publics
    from app.services.packet_v2_input import validate_manifest
    assert validate_manifest(request['manifest']) == request['messages']
    decoded = {p['ref']: p for p, _ in publics(json.loads(request['messages'][1]['content']))}
    mapping = request['manifest']['host_map']
    assert len(decoded) == len(mapping)
    assert set(decoded) == set(mapping)
    assert all(decoded[ref]['text'] == material['text'] for ref, material in mapping.items())
    return len(mapping)


def offline_frozen(frozen, encoding):
    f = deepcopy(frozen)
    f['background_encoding'] = encoding
    # Pure admission scenario. Do not mint/modify administrator route approval.
    f['capacity_contract']['input_budget'] = min(f['capacity_contract']['input_budget'], BUDGET)
    return f


def page_counts(frozen, snapshot, prep, pairs, count, index):
    from app.services.packet_v2_background import ENCODING, LEGACY_ENCODING, publics
    from app.services.packet_v2_input import request
    from app.services.check_items_contract import digest
    results, baseline = {}, None
    for name, encoding in (('current', LEGACY_ENCODING), ('grouped', ENCODING)):
        f = offline_frozen(frozen, encoding)
        req = request(f, snapshot, prep, pairs)
        refs = verify(req)
        decoded = {p['ref']: p for p, _ in publics(json.loads(req['messages'][1]['content']))}
        if baseline is None:
            baseline = decoded
        else:
            assert decoded == baseline, 'N2 changed an E number, text or public attribute'
        m = measure(req['messages'], count)
        assert m['U'] == req['capacity_receipt']['input_upper_tokens']
        results[name] = {k: m[k] for k in ('L','U','background','reference','narrative','targets')}
        results[name].update(headroom=BUDGET-m['U'], manifest_valid=True, e_equal=True,
            evidence_count=refs, messages_hash=digest(req['messages']), manifest_hash=req['manifest']['manifest_hash'])
        if name == 'grouped':
            # Exercise the existing missing-all-pairs follow-up owner, rather
            # than understating its payload as an empty repair_requests list.
            from app.services.packet_layered_evidence import repair_targets
            acc = SimpleNamespace(item_snapshot=dict(packet_v2=f),
                item_input=SimpleNamespace(scope_annotations=prep['scope']))
            repairs = repair_targets(acc,dict(rows=[],candidates=[],missing=pairs),req)
            assert len(repairs) == len(pairs)
            follow = request(f, snapshot, prep, pairs, round_index=1, repairs=repairs)
            verify(follow)
            fm = measure(follow['messages'], count)
            results[name]['followup_U'] = fm['U']
            results[name]['followup_pairs'] = len(repairs)
            results[name]['followup_manifest_valid'] = True
            results[name]['followup_R1_estimate_U'] = math.ceil(1.02*(fm['L']-fm['reference']+R1_ESTIMATE))+2048
            estimate_l = m['L']-m['reference']+R1_ESTIMATE
            estimate_u = math.ceil(1.02*estimate_l)+2048
            results['grouped_R1_estimate'] = dict(L=estimate_l, U=estimate_u,
                headroom=BUDGET-estimate_u, reference=R1_ESTIMATE, actual_sent_request=False)
    return dict(index=index, pairs=len(pairs), **results)


def evaluate(label, frozen, snapshot, prep, groups, count, **metadata):
    unit = dict(case=label, objects=len(snapshot['object_ids']), checks=len(snapshot['check_ids']),
        expected_pairs=len(snapshot['object_ids'])*len(snapshot['check_ids']), **metadata)
    for name, shapes in (('original_groups',groups), ('single_objects',[
            [[oid,cid] for cid in snapshot['check_ids']] for oid in snapshot['object_ids']])):
        seen = [tuple(p) for pairs in shapes for p in pairs]
        assert len(seen) == len(set(seen)) == unit['expected_pairs']
        pages = [page_counts(frozen,snapshot,prep,pairs,count,index) for index,pairs in enumerate(shapes)]
        unit[name] = dict(pages=pages, maximum_U={scenario:max(p[scenario]['U'] for p in pages)
            for scenario in ('current','grouped','grouped_R1_estimate')},
            maximum_followup_U=max(p['grouped']['followup_U'] for p in pages),
            maximum_followup_R1_estimate_U=max(p['grouped']['followup_R1_estimate_U'] for p in pages))
    return unit


def main():
    configure()
    from app.services import packet_v2_input as owner
    from app.services.patient_record_snapshots import load_snapshot, snapshot_directory
    from app.services.check_items_contract import digest
    locks = json.loads((HERE/'R0-input-lock.json').read_text())
    count = counter()
    result = dict(schema_version='n2-offline-counts/v1', model_calls=0,
        default_transaction_read_only='on', tokenizer_sha256=SHA256, W=64000, O=16384,
        input_budget=BUDGET, R1_estimated_reference_tokens=R1_ESTIMATE,
        prototype_available=Path('/private/tmp/b2_64k_redesign_measure.py').exists(),
        R1_method='L_estimate=L_grouped-actual_reference_fragment_tokens+15290; U=ceil(1.02*L)+2048',
        R1_author_confirmed=False, replay_controls=[], cases=[])
    result['followup_scenario'] = 'existing repair_targets: every pair missing; full allowed options and reasons'
    with patch.object(socket.socket,'connect',deny_network), patch.object(socket.socket,'connect_ex',deny_network), database() as conn:
        snapshot, pages = saved(conn, 'PPI')
        for _, p in pages:
            old = owner.request(p['frozen'],snapshot,p['preparation'],p['target_pairs'],
                page_key=p['request']['request_identity'].get('page_key'))
            assert old['messages'] == p['request']['messages']
            assert old['manifest'] == p['request']['manifest']
            result['replay_controls'].append(dict(messages_equal=True,manifest_equal=True,
                messages_hash=digest(old['messages'])))
        template = pages[0][1]['frozen']
        references = [deepcopy(m) for m in pages[0][1]['preparation']['materials'] if m['kind']=='reference']
        groups = [p['target_pairs'] for _,p in pages]
        result['cases'].append(evaluate('MC00761-R0',template,snapshot,pages[0][1]['preparation'],groups,count,
            narrative='exact_saved_narrative'))
        for code in ('MC01674','MC03844'):
            version = conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',
                (locks['records'][code]['version_id'],)).fetchone()
            assert version['file_sha256'] == locks['records'][code]['file_sha256']
            source = load_snapshot(conn, version)
            directory = snapshot_directory(conn, version, source)
            assert directory['document_structure']['status'] == 'complete'
            snap, prep, _, meta = prepare_original(conn,template,source,directory,references)
            n = owner.MAX_PAIRS//len(snap['check_ids'])
            shapes = [[[oid,cid] for oid in snap['object_ids'][start:start+n] for cid in snap['check_ids']]
                for start in range(0,len(snap['object_ids']),n)]
            result['cases'].append(evaluate(code,template,snap,prep,shapes,count,narrative=meta['narrative_kind']))
        run = conn.execute('SELECT options_json,agent_trace_json FROM general_runs WHERE run_id=%s',(REAL_RUN,)).fetchone()
        opt, trace = obj(run['options_json']), obj(run['agent_trace_json'])
        real_f, snap = opt['_packet_execution'], trace['check_items_snapshot']
        prep = deepcopy(opt['_packet_v2_preparation']['preparation'])
        shapes = [[[oid,cid] for oid in snap['object_ids'][start:start+2] for cid in snap['check_ids']]
            for start in range(0,len(snap['object_ids']),2)]
        result['cases'].append(evaluate('MC00761-real-frozen',real_f,snap,prep,shapes,count,
            narrative='exact_real_run_frozen_narrative', run_id=REAL_RUN, requests_sent=False))
    result['result_hash'] = digest(result)
    (HERE/'N2-counts.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(dict(model_calls=0,replayed=len(result['replay_controls']), cases=[dict(
        case=c['case'],original=c['original_groups']['maximum_U'],single=c['single_objects']['maximum_U'],
        followup_single=c['single_objects']['maximum_followup_R1_estimate_U']) for c in result['cases']]),ensure_ascii=False))


if __name__ == '__main__':
    main()
