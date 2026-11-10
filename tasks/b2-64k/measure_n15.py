"""N1.5: read-only, zero-model capacity and exact historical replay proof.

Only counts, case codes and technical hashes leave memory. Each delta is the
incremental U saving in author -> narrative -> role order, including envelopes.
"""
from copy import deepcopy
import json
from pathlib import Path
import socket
from types import SimpleNamespace
from unittest.mock import patch

from readonly import configure, database
from measure_saved import counter, measure, SHA256
from measure_r0_continued import saved, prepare_original, deny_network

HERE = Path(__file__).resolve().parent
DIAG = Path('/Users/ryan/.yxdp2/ppi-small-model-exp/diag-nc')
BUDGET = 47616
REAL_RUN = '14e3fd9b-78ec-4ba5-8589-8abd5c759706'


def obj(value):
    return json.loads(value) if isinstance(value,str) else value


def restore(conn, run_id):
    r = conn.execute('SELECT options_json,agent_trace_json FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
    options, trace = obj(r['options_json']), obj(r['agent_trace_json'])
    prep = deepcopy(options['_packet_v2_preparation']['preparation'])
    if isinstance(prep['host_pairs'],list):
        prep['host_pairs'] = {(v['object_id'],v['check_id']):v['proof'] for v in prep['host_pairs']}
    return options['_packet_execution'],trace['check_items_snapshot'],prep


def verify(req):
    from app.services.packet_v2_input import validate_manifest
    assert validate_manifest(req['manifest']) == req['messages']


def evaluate(case, frozen, snap, prep, count, material):
    from app.services import packet_v2_input as owner
    from app.services.packet_v2_contract import INPUT_PROJECTION,CITATION_ROLE_POLICY
    from app.services.packet_v2_background import ENCODING
    from app.services.check_items_contract import digest
    baseline = deepcopy(frozen)
    baseline.pop('input_projection',None)
    baseline.pop('citation_role_policy',None)
    baseline['background_encoding'] = ENCODING
    baseline['capacity_contract']['input_budget'] = BUDGET
    result = dict(case=case,material=material,objects=len(snap['object_ids']),checks=len(snap['check_ids']),pages=[])
    result['baseline_background_encoding'] = ENCODING
    result['original_background_encoding'] = frozen.get('background_encoding')
    untouched = deepcopy(prep)
    for index,oid in enumerate(snap['object_ids']):
        pairs = [[oid,cid] for cid in snap['check_ids']]
        page = dict(object_index=index,pairs=len(pairs),stages={})
        original_f = deepcopy(baseline)
        original_f['background_encoding'] = frozen.get('background_encoding')
        original_req = owner.request(original_f,snap,prep,pairs)
        verify(original_req)
        page['original_encoding_U'] = original_req['capacity_receipt']['input_upper_tokens']
        for stage in ('baseline','author','narrative','roles'):
            f = deepcopy(baseline)
            if stage != 'baseline':
                f['input_projection'] = INPUT_PROJECTION
            if stage == 'roles':
                f['citation_role_policy'] = CITATION_ROLE_POLICY
            if stage == 'author':
                with patch.object(owner,'_project_narrative'),patch.object(owner,'_without_narrative_bookkeeping',side_effect=lambda v:v):
                    req = owner.request(f,snap,prep,pairs)
                # This ablation deliberately retains narrative fields. Its
                # message is measured, not claimed to be a valid final contract.
            else:
                req = owner.request(f,snap,prep,pairs)
                verify(req)
            measured = measure(req['messages'],count)
            assert measured['U'] == req['capacity_receipt']['input_upper_tokens']
            page['stages'][stage] = dict(L=measured['L'],U=measured['U'],
                messages_hash=digest(req['messages']),manifest_hash=req['manifest']['manifest_hash'],
                background_encoding=req['manifest'].get('background_encoding','original/v1'))
            if stage == 'roles':
                acc = SimpleNamespace(item_snapshot=dict(packet_v2=f),item_input=SimpleNamespace(scope_annotations=prep['scope']))
                from app.services.packet_layered_evidence import repair_targets
                repairs = repair_targets(acc,dict(rows=[],candidates=[],missing=pairs),req)
                follow = owner.request(f,snap,prep,pairs,round_index=1,repairs=repairs)
                verify(follow)
                page['followup_U'] = follow['capacity_receipt']['input_upper_tokens']
                page['final_manifest_valid'] = True
        if case == 'MC01674':
            # Explain a final-form switch without changing the production
            # original-first policy: compare only role projection on plain rows.
            plain = {}
            for host_roles in (False,True):
                f = dict(deepcopy(baseline),input_projection=INPUT_PROJECTION)
                if host_roles:
                    f['citation_role_policy'] = CITATION_ROLE_POLICY
                with patch.object(owner,'plain_fits',return_value=True):
                    req = owner.request(f,snap,prep,pairs)
                verify(req)
                plain[str(host_roles)] = req['capacity_receipt']['input_upper_tokens']
            page['fixed_plain_role_counterfactual_U'] = plain
        result['pages'].append(page)
    assert prep == untouched
    maximum = {stage:max(p['stages'][stage]['U'] for p in result['pages'])
        for stage in ('baseline','author','narrative','roles')}
    result.update(maximum_U=maximum,savings=dict(author=maximum['baseline']-maximum['author'],
        narrative=maximum['author']-maximum['narrative'],roles=maximum['narrative']-maximum['roles']),
        headroom=BUDGET-maximum['roles'],maximum_followup_U=max(p['followup_U'] for p in result['pages']))
    result['maximum_original_encoding_U'] = max(p['original_encoding_U'] for p in result['pages'])
    if case == 'MC01674':
        plain_max = {key:max(p['fixed_plain_role_counterfactual_U'][key] for p in result['pages']) for key in ('False','True')}
        result['fixed_plain_role_counterfactual'] = dict(maximum_U=plain_max,saving=plain_max['False']-plain_max['True'])
    return result


def main():
    configure()
    from app.services import packet_v2_input as owner
    from app.services.patient_record_snapshots import load_snapshot,snapshot_directory
    from app.services.check_items_contract import digest
    count = counter()
    result = dict(schema_version='n15-offline-counts/v1',model_calls=0,default_transaction_read_only='on',
        tokenizer_sha256=SHA256,W=64000,O=16384,input_budget=BUDGET,
        delta_method='incremental maximum U: baseline -> author (includes projection envelope) -> narrative -> roles',
        author_ablation_final_contract=False,cases=[],historical_replay=[])
    with patch.object(socket.socket,'connect',deny_network),patch.object(socket.socket,'connect_ex',deny_network),database() as conn:
        snap,pages = saved(conn,'PPI')
        for _,resource in pages:
            q = resource['request']
            replay = owner.request(resource['frozen'],snap,resource['preparation'],resource['target_pairs'],
                page_key=q['request_identity'].get('page_key'))
            assert replay['messages'] == q['messages'] and replay['manifest'] == q['manifest']
            verify(replay)
            result['historical_replay'].append(dict(messages_equal=True,manifest_equal=True,messages_hash=digest(replay['messages'])))
        template = pages[0][1]['frozen']
        references = [deepcopy(m) for m in pages[0][1]['preparation']['materials'] if m['kind']=='reference']
        history = json.loads((DIAG/'history.json').read_text())
        for case in ('MC00473','MC00413'):
            entry = next(h for h in history if h['case']==case)
            f,s,p = restore(conn,entry['runs'][0]['run_id'])
            result['cases'].append(evaluate(case,f,s,p,count,'batch-53c91d65 exact frozen preparation'))
        f,s,p = restore(conn,REAL_RUN)
        result['cases'].append(evaluate('MC00761',f,s,p,count,'actual-run exact frozen narrative; background v3'))
        locks = json.loads((HERE/'R0-input-lock.json').read_text())
        for case in ('MC01674','MC03844'):
            version = conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(locks['records'][case]['version_id'],)).fetchone()
            assert version['file_sha256'] == locks['records'][case]['file_sha256']
            source = load_snapshot(conn,version)
            directory = snapshot_directory(conn,version,source)
            s,p,_,meta = prepare_original(conn,template,source,directory,references)
            result['cases'].append(evaluate(case,template,s,p,count,meta['narrative_kind']))
    result['result_hash'] = digest(result)
    (HERE/'N15-counts.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps([dict(case=c['case'],maximum_U=c['maximum_U'],savings=c['savings'],headroom=c['headroom'],
        followup_U=c['maximum_followup_U']) for c in result['cases']],ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
