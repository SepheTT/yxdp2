"""Five bounded local-gateway calls; no business writes or raw clinical output.

--verify performs all loading/rebuild/qualification checks without model calls.
--run additionally sends exactly the five named pages, once each except the
two identical repeats. A durable attempt ledger forbids accidental reruns.
"""
from copy import deepcopy
from collections import Counter
import argparse
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import time
import types
from types import SimpleNamespace
from urllib.parse import urlsplit
from unittest.mock import patch

from readonly import configure, database
from measure_saved import counter

HERE = Path(__file__).resolve().parent
BASE = Path('/Users/ryan/.yxdp2/ppi-small-model-exp')
PLAN = [('MC00075','7d2bcfd1-60fc-4a15-b114-4e9d4bc03361',0,1),
        ('MC00040','0049590e-5b63-41da-9ec8-4af23cf0315e',0,2),
        ('MC00463','60594e4a-4434-4e8f-9e50-36c87cf272b0',0,1),
        ('MC00590','59b307ff-29f5-4c38-ba01-70ee34d200da',0,1)]


def obj(v):
    return json.loads(v) if isinstance(v,str) else v


def legacy_hash(v):
    return hashlib.sha256(json.dumps(v,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def rewrite(v, replacements, paragraph=False):
    mapping = {}
    for a,b in replacements:
        mapping[a] = b
        mapping[json.dumps(a,ensure_ascii=False)[1:-1]] = json.dumps(b,ensure_ascii=False)[1:-1]
    pattern = re.compile('|'.join(re.escape(k) for k in sorted(mapping,key=len,reverse=True)))
    if isinstance(v,dict):
        return {k:rewrite(x,replacements,paragraph) for k,x in v.items()}
    if isinstance(v,list):
        return [rewrite(x,replacements,paragraph) for x in v]
    if isinstance(v,str) and paragraph:
        for a,b in replacements:
            v = v.replace(a,b).replace(json.dumps(a,ensure_ascii=False)[1:-1],b)
        return v
    return pattern.sub(lambda m:mapping[m.group()],v) if isinstance(v,str) else v


def fourth_round(resource):
    """Reuse the already approved fourth-round author text, without editing a skill."""
    plans = [obj((BASE/p).read_text()) for p in ('wording2/rewrite-plan.json',
        'wording2/round3/rewrite-plan.json','round4/rewrite-plan.json')]
    sequences = [plans[0]['replacements'],[(plans[1]['before_method'],plans[1]['after_method'])],
        [(plans[2]['before_method'],plans[2]['after_method'])]]
    originals = deepcopy(resource['preparation']['materials'])
    shared = resource['frozen']['shared_instructions']
    for index,replacements in enumerate(sequences):
        f = resource['frozen']
        for key in ('checks','local_rules','shared_instructions'):
            f[key] = rewrite(f[key],replacements,paragraph=index>0)
        for material in resource['preparation']['materials']:
            if material['kind'] in ('rule','local_rule'):
                material['text'] = rewrite(material['text'],replacements,paragraph=index>0)
    rewritten = deepcopy(resource['request']['messages'])
    # Round two replaced within the serialized message string in one pass;
    # later rounds replaced within decoded author leaves. Preserve that exact
    # historical escaping behavior instead of treating the two as equivalent.
    rewritten = rewrite(rewritten,sequences[0])
    from app.services.packet_v2_background import dumps,publics
    for replacements in sequences[1:]:
        rewritten[1]['content'] = dumps(rewrite(obj(rewritten[1]['content']),replacements,paragraph=True))
    body = obj(rewritten[1]['content'])
    sent = {p['ref']:p for p,_ in publics(body)}
    for ref,material in resource['request']['manifest']['host_map'].items():
        if material['kind'] not in ('rule','local_rule'):
            continue
        original = {k:v for k,v in material.items() if k not in ('wire_kind','text_hash')}
        for index,value in enumerate(originals):
            if value == original:
                resource['preparation']['materials'][index]['text'] = sent[ref]['text']
        if material['text'] == shared:
            resource['frozen']['shared_instructions'] = sent[ref]['text']
        for rule in resource['frozen']['local_rules']:
            if rule['rule_id'] == material.get('rule_id'):
                rule['text'] = sent[ref]['text']
    instructions = {c['check_id']:c['instruction'] for t in body['targets'] for c in t['checks']}
    for check in resource['frozen']['checks']:
        check['instruction'] = instructions[check['check_id']]
    return rewritten


def guard(conn):
    from app.services.check_items_contract import digest
    results = {}
    for _,rid,_,_ in PLAN:
        for table,key in (('general_runs','run_id'),('workflow_v2_iteration_items','parent_run_id'),('llm_call_audit','run_id')):
            rows = conn.execute('SELECT row_to_json(t) AS row FROM '+table+' t WHERE '+key+'=%s',(rid,)).fetchall()
            results[rid+'/'+table] = digest(sorted(digest(r['row']) for r in rows))
    for table in ('llm_model_registry','llm_task_routing','llm_config_version','llm_provider'):
        rows = conn.execute('SELECT row_to_json(t) AS row FROM '+table+' t').fetchall()
        results[table] = digest(sorted(digest(r['row']) for r in rows))
    return results


def qualify(conn, page, response, *, qualifier=None):
    from app.services.packet_v2_codec import parse,submission
    from app.services.packet_layered_evidence import mark_sent,qualify as qualify_item
    from app.services.per_check_packet_service import _v2_accumulator
    from app.services.check_items_contract import validate_snapshot
    resource, snapshot, run = page['resource'],page['snapshot'],page['run']
    q = resource['request']
    parsed = parse(response,resource['target_pairs'])
    result = dict(parse_success=not parsed['error'],parse_error=parsed['error'],
        missing=len(parsed['missing']),extras=len(parsed['extras']),expected=len(resource['target_pairs']),adopted=0,
        hard_failures={},warning_codes={},items=[])
    if parsed['error']:
        return result
    context = dict(user_id=run['user_id'])
    for window in resource['windows']['windows']:
        source = window['source']
        if source.get('source_kind') == 'record':
            context.update({k:source[k] for k in ('encounter_id','version_id','parse_run_id') if k in source})
            break
    host = SimpleNamespace(run_id=run['run_id'],item_contract=None,item_input=SimpleNamespace(context=context))
    acc = _v2_accumulator(conn,host,snapshot,resource,None)
    acc.item_revalidate = lambda:validate_snapshot(snapshot)
    acc.item_input.packet_request = q
    acc.item_input.packet_requests[q['request_id']] = q
    mark_sent(acc,q,q['messages'])
    hard,warnings = Counter(),Counter()
    for index,raw in enumerate(parsed['rows']):
        item,_ = (qualifier or qualify_item)(acc,submission(raw,start_row=0)['rows'][0],q)
        hard.update(item['hard_failures'])
        warnings.update(w['code'] for w in item['evidence_warnings'])
        result['adopted'] += item['adoption_status'] == 'adopted'
        result['items'].append(dict(index=index,adoption_status=item['adoption_status'],
            hard_failures=item['hard_failures'],format_errors=item['format_errors'],
            execution_errors=item['execution_errors'],warning_codes=[w['code'] for w in item['evidence_warnings']]))
    result.update(hard_failures=dict(hard),warning_codes=dict(warnings),
        role_rejections=sum(v for k,v in hard.items() if k in ('object_or_evidence_role_mismatch','invalid_basis_claim')))
    return result


def load(conn):
    from app.services.packet_v2_input import request,validate_manifest
    from app.services.packet_v2_contract import INPUT_PROJECTION,CITATION_ROLE_POLICY,bound_content
    from app.services.packet_v2_background import ENCODING
    from app.services.packet_v2_capacity import freeze_capacity
    from app.services.check_items_contract import digest,validate_snapshot
    from app.core.forbidden_models import assert_model_allowed,assert_api_base_allowed
    fourth = obj((BASE/'round4/frozen-inputs.json').read_text())
    fourth_calls = obj((BASE/'round4/replay-results.json').read_text())['calls']
    pages = []
    for case,rid,index,repeats in PLAN:
        run = conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
        snapshot = obj(run['agent_trace_json'])['check_items_snapshot']
        validate_snapshot(snapshot)
        items = conn.execute('SELECT frozen_input_json,attempts_json FROM workflow_v2_iteration_items '
            'WHERE parent_run_id=%s AND item_index=%s',(rid,index)).fetchall()
        item = next(i for i in items if (obj(i['frozen_input_json']).get('request') or {}).get('messages'))
        resource = deepcopy(obj(item['frozen_input_json']))
        q = resource['request']
        replay = request(resource['frozen'],snapshot,resource['preparation'],resource['target_pairs'],
            page_key=q['request_identity'].get('page_key'))
        assert replay == q
        assert validate_manifest(q['manifest']) == q['messages']
        rounds = [r for a in obj(item['attempts_json']) for r in a.get('packet_responses',[]) if r['round']==0]
        old_response = rounds[0]['response']
        baseline = dict(case=case,index=index,resource=resource,snapshot=snapshot,run=run)
        old = qualify(conn,baseline,old_response)
        fourth_equal = None
        if case != 'MC00075':
            rewritten = fourth_round(resource)
            expected = next(p for p in fourth['pages'] if p['case']==case and p['index']==index)
            assert legacy_hash(rewritten) == expected['arms']['after']['messages_hash']
            old_f = deepcopy(resource['frozen'])
            author_rebuild = request(old_f,snapshot,resource['preparation'],resource['target_pairs'],
                page_key=q['request_identity'].get('page_key'))
            assert author_rebuild['messages'] == rewritten
            fourth_equal = True
        f = resource['frozen']
        assert_model_allowed(f['runtime_config']['model'],where='n15-local-sample')
        assert f['runtime_config']['model'] == 'qwen3.6-35b-a3b'
        provider = conn.execute('SELECT api_base FROM llm_provider WHERE provider_id=%s',(f['route_identity']['provider_id'],)).fetchone()
        assert_api_base_allowed(provider['api_base'],where='n15-local-sample')
        assert provider['api_base'].rstrip('/') == os.environ['LLM_API_BASE'].rstrip('/')
        cap = f['capacity_contract']
        f['runtime_config'].update(thinking='disabled',max_tokens=16384,output_reserve_tokens=16384)
        f['runtime_config'].pop('thinking_budget',None)
        route = conn.execute('SELECT provider_id,model_name,model_capacity FROM llm_model_registry WHERE model_id=%s',
            (f['route_identity']['model_id'],)).fetchone()
        assert route['provider_id'] == f['route_identity']['provider_id'] and route['model_name'] == f['runtime_config']['model']
        capacity = obj(route['model_capacity'])
        f['capacity_contract'] = freeze_capacity(SimpleNamespace(model_capacity=capacity),f['runtime_config'])
        assert f['capacity_contract']['input_budget'] == 47616
        assert f['capacity_contract']['context_window_tokens'] == 64000
        f.update(input_projection=INPUT_PROJECTION,citation_role_policy=CITATION_ROLE_POLICY,background_encoding=ENCODING)
        f['packet_spec_hash'] = digest({k:v for k,v in f.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
        f['snapshot_hash'] = digest({k:v for k,v in f.items() if k != 'snapshot_hash'})
        snapshot = deepcopy(snapshot)
        snapshot['packet_v2'] = bound_content(f)
        snapshot['snapshot_hash'] = digest({k:v for k,v in snapshot.items() if k != 'snapshot_hash'})
        resource['request'] = request(f,snapshot,resource['preparation'],resource['target_pairs'])
        assert validate_manifest(resource['request']['manifest']) == resource['request']['messages']
        assert resource['request']['capacity_receipt']['input_upper_tokens'] <= 47616
        pages.append(dict(case=case,index=index,repeats=repeats,resource=resource,snapshot=snapshot,run=run,
            old_response=old_response,old_summary=old,fourth_round_author_bytes_equal=fourth_equal,
            historical_fourth_round=[dict(mode=c['mode'],expected=len(c['items']),
                adopted=sum(i['adoption_status']=='adopted' for i in c['items']),
                hard_failures=dict(Counter(k for i in c['items'] for k in i.get('hard_failures',[]))),
                warning_codes=dict(Counter(k for i in c['items'] for k in i.get('warning_codes',[]))))
                for c in fourth_calls if c['case']==case and c['index']==index and c['mode'] in ('after1','after2')]))
    return pages


def warning_counterfactual():
    """Evaluate the pending choice on the SAME response, without another call.

    This in-memory module differs by exactly the three-line promotion gate;
    no production module or persisted policy is patched or replaced.
    """
    source = (HERE.parents[1]/'backend/app/services/packet_layered_evidence.py').read_text()
    gate = ("                if host_roles:\n"
        "                    rejected.append(dict(code='literal_quote_unverified', ref=number, role=canonical_role))\n"
        "                    continue\n")
    assert source.count(gate) == 1
    alternative = source.replace(gate,'')
    module = types.ModuleType('n15_quote_warning_counterfactual')
    exec(compile(alternative,'<n15_quote_warning_counterfactual>','exec'),module.__dict__)
    return module.qualify,hashlib.sha256(alternative.encode()).hexdigest()


def main(run_calls, final_pass=False):
    configure()
    logging.disable(logging.CRITICAL)
    import httpx
    from app.services.packet_v2_capacity import payload_for,response_thinking_metadata
    from app.services.check_items_contract import digest
    url = os.environ['LLM_API_BASE'].rstrip('/')
    assert urlsplit(url).scheme in ('http','https') and urlsplit(url).hostname
    assert os.environ.get('LLM_API_KEY')
    url += '/chat/completions' if url.endswith('/v1') else '/v1/chat/completions'
    with database() as conn:
        before = guard(conn)
        pages = load(conn)
        verification = dict(business_readonly=True,model_calls=0,planned_calls=sum(p['repeats'] for p in pages),pages=[
            dict(case=p['case'],index=p['index'],repeats=p['repeats'],old_summary=p['old_summary'],
                historical_fourth_round=p['historical_fourth_round'],
                fourth_round_author_bytes_equal=p['fourth_round_author_bytes_equal'],
                input_U=p['resource']['request']['capacity_receipt']['input_upper_tokens'],
                messages_hash=digest(p['resource']['request']['messages'])) for p in pages])
        (HERE/'N15-real-verification.json').write_text(json.dumps(verification,ensure_ascii=False,indent=2)+'\n')
        if not run_calls:
            assert before == guard(conn)
            print(json.dumps(dict(verified_pages=len(pages),planned_calls=verification['planned_calls'],model_calls=0)))
            return
        offset = 0
        counterfactual,alternative_hash = None,None
        if final_pass:
            prior = obj((HERE/'N15-real-results.json').read_text())
            prior_events = [obj(line) for line in (HERE/'N15-real-calls.jsonl').read_text().splitlines()]
            assert prior['model_calls'] == 5
            assert sum(e['event']=='attempt' for e in prior_events) == 5
            assert sum(e['event']=='result' for e in prior_events) == 5
            offset = 5
            counterfactual,alternative_hash = warning_counterfactual()
        ledger = HERE/('N15-real-final-calls.jsonl' if final_pass else 'N15-real-calls.jsonl')
        with ledger.open('x'):
            pass
        results = []
        with httpx.Client(follow_redirects=False,trust_env=False) as client:
            for page in pages:
                q = page['resource']['request']
                payload = payload_for(page['resource']['frozen'],q['messages'])
                assert payload.get('enable_thinking') is False
                for repeat in range(page['repeats']):
                    assert len(results) < 5 and offset+len(results) < 10
                    meta = dict(call_number=offset+len(results)+1,case=page['case'],page=page['index'],repeat=repeat+1,
                        request_hash=digest(payload),messages_hash=digest(q['messages']),input_U=q['capacity_receipt']['input_upper_tokens'])
                    with ledger.open('a') as file:
                        file.write(json.dumps(dict(event='attempt',**meta))+'\n')
                    start = time.monotonic()
                    try:
                        response = client.post(url,json=payload,headers={'Authorization':'Bearer '+os.environ['LLM_API_KEY']},
                            timeout=httpx.Timeout(300,connect=15))
                        meta['http_status'] = response.status_code
                        if response.status_code != 200:
                            raise RuntimeError('http_failure')
                        body = response.json()
                        assert body['model'] == payload['model']
                        choice = body['choices'][0]
                        thinking = response_thinking_metadata(body)
                        assert thinking['returned_reasoning_absent']
                        message = choice['message']
                        raw = dict(content=message.get('content'),tool_calls=message.get('tool_calls') or [],finish_reason=choice['finish_reason'])
                        meta.update(qualify(conn,page,raw),finish_reason=choice['finish_reason'],thinking=thinking,
                            response_hash=digest(body),usage={k:v for k,v in (body.get('usage') or {}).items()
                                if k in ('prompt_tokens','completion_tokens','total_tokens') and type(v) is int})
                        if counterfactual:
                            meta['warning_policy_counterfactual'] = qualify(conn,page,raw,qualifier=counterfactual)
                    except Exception as exc:
                        meta['error_type'] = type(exc).__name__
                    meta['elapsed_seconds'] = round(time.monotonic()-start,3)
                    results.append(meta)
                    with ledger.open('a') as file:
                        file.write(json.dumps(dict(event='result',**meta),ensure_ascii=False)+'\n')
                    print(json.dumps({k:meta.get(k) for k in ('call_number','case','repeat','http_status','parse_success',
                        'expected','adopted','role_rejections','hard_failures','error_type')},ensure_ascii=False),flush=True)
        after = guard(conn)
        result = dict(model_calls=offset+len(results),calls_this_pass=len(results),prior_model_calls=offset,
            hard_limit=10,planned_calls=5,calls=results,counterfactual_source_sha256=alternative_hash,
            business_rows_registry_routing_unchanged=before==after,before_hash=digest(before),after_hash=digest(after))
        result_path = HERE/('N15-real-final-results.json' if final_pass else 'N15-real-results.json')
        result_path.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        assert before == after


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--run',action='store_true')
    parser.add_argument('--final-pass',action='store_true')
    args = parser.parse_args()
    try:
        assert not args.final_pass or args.run
        main(args.run,args.final_pass)
    except Exception as exc:
        import traceback
        print(json.dumps(dict(error_type=type(exc).__name__,stack=[dict(file=Path(t.filename).name,line=t.lineno)
            for t in traceback.extract_tb(exc.__traceback__)])))
        raise SystemExit(1)
