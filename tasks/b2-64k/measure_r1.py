"""R1 cached semantic suggestion + zero-model reads and N1.5 capacity comparison.

Business PG is read-only; no run/session/receipt is persisted. Source rows and
patient messages remain in memory. Output contains counts, guide titles/pages
and technical hashes only. Confirmation follows Claude's explicit instruction: accept suggested selections unchanged.
"""
from copy import deepcopy
import json
from pathlib import Path
import socket
from types import SimpleNamespace
from unittest.mock import patch

from readonly import configure, database
from measure_saved import counter, measure, SHA256
from measure_r0_continued import saved, prepare_original, deny_network, obj
from measure_n15 import restore, REAL_RUN, BUDGET

HERE = Path(__file__).resolve().parent


def authoring(conn, frozen):
    version = conn.execute('SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',
        (frozen['skill_version_id'],)).fetchone()
    source = obj(version['authoring_meta_json'])['form_source']
    draft = conn.execute('SELECT owner_user_id,generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',
        (source['form_draft_id'],)).fetchone()
    generation = obj(draft['generation_json'])
    checkpoint = next(cp for cp in generation['authoring_checkpoints']
        if cp['checkpoint_id'] == source['runtime_bridge']['checkpoint_id'])
    return checkpoint, draft['owner_user_id']


def read_confirmed(conn, frozen, proposal):
    from app.services import authoring_reference_scope as owner
    from app.services.per_check_packet_retrieval import prepare_v2_references
    from app.services.packet_v2_input import deduplicate_materials
    from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
    from measure_r0_continued import RUNS
    run = conn.execute('SELECT run_id,user_id FROM general_runs WHERE run_id=%s',(RUNS['PPI'],)).fetchone()
    registry = HostReceiptRegistry(request_id='r1-offline',run_id=run['run_id'],scope=SCOPE_SKILL_KB,registry_token='r1-offline')
    registry.windowed_delivery = True
    host = SimpleNamespace(run_id=run['run_id'],item_input=SimpleNamespace(registry=registry,context=dict(user_id=run['user_id'])))
    from app.services.authoring_runtime_bridge import stable_id
    choices = owner.default_choices(proposal)
    by_check={stable_id('check',a['aspect_id']):a['aspect_id'] for a in proposal['aspects']}
    materials, checks, scopes = [], [], {}
    for original in frozen['checks']:
        check=deepcopy(original);aid=by_check[check['check_id']]
        selected=owner.resolve_choices(proposal,choices,required_files=[],aspect_id=aid)
        by_doc={scope['identity']['exact']['doc_id']:scope for scope in selected.values()}
        scopes.update({aid+':'+fid:scope for fid,scope in selected.items()})
        check['references']=[dict(doc_id=r['doc_id'],confirmed_scope=deepcopy(by_doc[r['doc_id']])) for r in check['references']]
        refs,gaps=prepare_v2_references(conn,host,frozen,check,lambda:None)
        assert not gaps,gaps
        expected={(doc,r['chunk_id']):r for doc,scope in by_doc.items() for r in scope['ranges']}
        actual={}
        for material in refs:
            key=(material['source']['document_id'],material['source']['chunk_id'])
            actual.setdefault(key,[]).append(material)
        assert set(expected)==set(actual)
        for key,span in expected.items():
            windows=sorted(actual[key],key=lambda m:m['source']['start'])
            position=span['start']
            for window in windows:
                assert window['source']['start']==position
                position=window['source']['end']
            assert position==span['end']
            assert owner.text_hash(''.join(m['text'] for m in windows))==span['text_hash']
        materials.extend(refs);checks.append(check)
    unique=deduplicate_materials(materials)
    return unique, checks, scopes


def evaluate(case, frozen, snapshot, preparation, count, references, checks, material):
    from app.services import packet_v2_input as owner
    from app.services.packet_v2_contract import INPUT_PROJECTION, CITATION_ROLE_POLICY
    from app.services.packet_v2_background import ENCODING
    from app.services.check_items_contract import digest
    original = deepcopy(preparation)
    base = deepcopy(frozen)
    base.update(background_encoding=ENCODING,input_projection=INPUT_PROJECTION,citation_role_policy=CITATION_ROLE_POLICY)
    base['capacity_contract']['input_budget'] = BUDGET
    updated = deepcopy(preparation)
    updated['materials'] = [m for m in updated['materials'] if m['kind'] != 'reference'] + deepcopy(references)
    selected = deepcopy(base)
    selectors = {c['check_id']:c['references'] for c in checks}
    assert set(selectors) == set(snapshot['check_ids'])
    for check in selected['checks']:
        check['references'] = deepcopy(selectors[check['check_id']])
    for value in (base,selected):
        value['packet_spec_hash']=digest({k:v for k,v in value.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
        value['snapshot_hash']=digest({k:v for k,v in value.items() if k!='snapshot_hash'})
    rows = []
    for index,oid in enumerate(snapshot['object_ids']):
        pairs = [[oid,cid] for cid in snapshot['check_ids']]
        baseline = owner.request(base,snapshot,preparation,pairs)
        request = owner.request(selected,snapshot,updated,pairs)
        # Keep the original denominator, all aspects of one object on one page.
        assert owner.validate_manifest(request['manifest']) == request['messages']
        measured = measure(request['messages'],count)
        assert measured['U'] == request['capacity_receipt']['input_upper_tokens']
        from app.services.packet_layered_evidence import repair_targets
        accumulator=SimpleNamespace(item_snapshot=dict(packet_v2=selected),
            item_input=SimpleNamespace(scope_annotations=updated['scope']))
        repairs=repair_targets(accumulator,dict(rows=[],candidates=[],missing=pairs),request)
        follow = owner.request(selected,snapshot,updated,pairs,round_index=1,repairs=repairs)
        assert owner.validate_manifest(follow['manifest']) == follow['messages']
        rows.append(dict(object_index=index,baseline_U=baseline['capacity_receipt']['input_upper_tokens'],
            U=measured['U'],reference_tokens=measured['reference'],reference_units=measured['reference_units'],
            followup_U=follow['capacity_receipt']['input_upper_tokens'],
            baseline_background_encoding=baseline['manifest'].get('background_encoding','original/v1'),
            background_encoding=request['manifest'].get('background_encoding','original/v1'),
            message_hash=digest(request['messages']),manifest_valid=True))
    assert original == preparation
    return dict(case=case,material=material,objects=len(snapshot['object_ids']),checks=len(snapshot['check_ids']),
        pairs=len(snapshot['object_ids'])*len(snapshot['check_ids']),pages=rows,
        baseline_maximum_U=max(r['baseline_U'] for r in rows),maximum_U=max(r['U'] for r in rows),
        maximum_followup_U=max(r['followup_U'] for r in rows),reference_tokens=max(r['reference_tokens'] for r in rows),
        headroom=BUDGET-max(r['U'] for r in rows))


def main():
    configure()
    from app.services import authoring_reference_scope as owner
    from app.services.patient_record_snapshots import load_snapshot,snapshot_directory
    count = counter()
    result = dict(schema_version='r1-offline-counts/v1',model_calls=0,default_transaction_read_only='on',
        tokenizer_sha256=SHA256,W=64000,O=16384,input_budget=BUDGET,author_confirmation='CLAUDE_AUTHORIZED_UNMODIFIED_SUGGESTIONS',cases=[])
    with patch.object(socket.socket,'connect',deny_network),patch.object(socket.socket,'connect_ex',deny_network), \
            patch('app.services.tool_runtime.search_skill_kb_tool.build_search_skill_kb_payload_executor',
                side_effect=AssertionError('R1 confirmed reads cannot search or embed')) as search, \
            database() as conn:
        assert conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'] == 'on'
        snapshot,pages = saved(conn,'PPI')
        from app.services import packet_v2_input as input_owner
        result['historical_replay'] = []
        for _,resource in pages:
            request=resource['request']
            replay=input_owner.request(resource['frozen'],snapshot,resource['preparation'],resource['target_pairs'],
                page_key=request['request_identity'].get('page_key'))
            assert replay['messages']==request['messages'] and replay['manifest']==request['manifest']
            result['historical_replay'].append(dict(messages_equal=True,manifest_equal=True))
        template = pages[0][1]['frozen']
        checkpoint,user_id = authoring(conn,template)
        catalog = owner.propose(conn,checkpoint,user_id=user_id)
        semantic=json.loads((HERE/'R1-semantic-suggestion.json').read_text())
        proposal=owner.with_suggestion(catalog,semantic)
        assert proposal['status']=='suggested'
        result['suggestion_model_calls']=semantic['model_calls']
        result['possible_related_count']=sum(len(a['possible']) for a in semantic['aspects'])
        result['aspect_suggestions']=semantic['aspects']
        result['suggestion_call_receipt']=dict(pages=semantic['pages'],route=semantic['route'],hash=semantic['hash'])
        references,checks,scopes = read_confirmed(conn,template,proposal)
        result.update(algorithm=proposal['algorithm'],proposal_hash=proposal['proposal_hash'],
            candidate_groups=len(proposal['entries']),suggested_groups=len(proposal['selected_ids']),
            selected_units=len({(s['identity']['exact']['doc_id'],r['chunk_id']) for s in scopes.values() for r in s['ranges']}),physical_materials=len(references),scopes=scopes,
            clauses=[{k:e[k] for k in ('id','title','pages','document_name')} for e in proposal['entries'] if e['id'] in proposal['selected_ids']],
            reader_verified_exact_ranges=True,reference_original_tokens=sum(count(m['text']) for m in references))
        frozen,snapshot,preparation = restore(conn,REAL_RUN)
        result['cases'].append(evaluate('MC00761',frozen,snapshot,preparation,count,references,checks,'actual saved narrative; background v3; N1.5 projection'))
        baseline_references = [deepcopy(m) for m in pages[0][1]['preparation']['materials'] if m['kind']=='reference']
        locks = json.loads((HERE/'R0-input-lock.json').read_text())
        for case in ('MC01674','MC03844'):
            version=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(locks['records'][case]['version_id'],)).fetchone()
            assert version['file_sha256']==locks['records'][case]['file_sha256']
            source=load_snapshot(conn,version);directory=snapshot_directory(conn,version,source)
            snapshot,preparation,_,metadata=prepare_original(conn,template,source,directory,baseline_references)
            result['cases'].append(evaluate(case,template,snapshot,preparation,count,references,checks,metadata['narrative_kind']))
        assert search.call_count == 0
        result['search_calls'] = search.call_count
        conn.rollback()
    result['result_hash'] = owner.digest(result)
    (HERE/'R1-offline-counts.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:result[k] for k in ('algorithm','suggested_groups','selected_units','reader_verified_exact_ranges','author_confirmation')},ensure_ascii=False))
    print(json.dumps([{k:c[k] for k in ('case','baseline_maximum_U','maximum_U','maximum_followup_U','reference_tokens','headroom')} for c in result['cases']],ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
